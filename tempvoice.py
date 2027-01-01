"""
CHILL ZONE Temp Voice (Join to Create), free, nothing locked behind premium.

bot.py loads it with:
    import tempvoice
    tempvoice.setup_tempvoice(bot)

How it works
  * An admin runs /tempvoice setup and presses "Auto setup" (or picks their own channels).
    That makes a category with a "➕ Join to Create" voice channel and a "vc-interface"
    text channel holding the control panel.
  * Anyone who joins "Join to Create" gets their own voice channel and is moved into it.
    They are its owner. When the last person leaves, the channel is deleted.
  * The interface panel (buttons that work forever, also after a restart) lets the owner:
    rename · user limit · lock/unlock · hide/show · permit · kick & block · claim ·
    transfer · bitrate · region · info · delete.

One global command: /tempvoice (setup). Settings live in tempvoice.json.
"""
import asyncio
import json
import os
import time

import discord
from discord import app_commands

import cz_ui as ui

DATA_FILE = "tempvoice.json"
DEFAULT_NAME = "{user}'s VC"
CREATE_COOLDOWN = 10          # seconds between two channels for the same member
REGIONS = [                   # value, label
    ("auto", "Automatic"), ("india", "India"), ("singapore", "Singapore"), ("hongkong", "Hong Kong"),
    ("japan", "Japan"), ("sydney", "Sydney"), ("rotterdam", "Europe (Rotterdam)"), ("russia", "Russia"),
    ("us-east", "US East"), ("us-central", "US Central"), ("us-west", "US West"), ("us-south", "US South"),
    ("brazil", "Brazil"), ("southafrica", "South Africa"),
]
NO_PINGS = discord.AllowedMentions.none()

_bot = None
data = {"guilds": {}, "channels": {}, "marks": {}}   # marks: panel mute/deafen, kept to that one VC · guilds: settings per server · channels: temp VC id -> info
_last_create = {}


# --------------------------------------------------------------------- storage --
def _load():
    global data
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            loaded = json.load(f)
        data = {"guilds": loaded.get("guilds", {}), "channels": loaded.get("channels", {}),
                "marks": loaded.get("marks", {})}
    except (OSError, ValueError):
        data = {"guilds": {}, "channels": {}, "marks": {}}


def _save():
    tmp = DATA_FILE + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, DATA_FILE)
    except OSError as exc:
        print(f"[tempvoice] couldn't save: {exc}")


def gcfg(guild_id):
    g = data["guilds"].setdefault(str(guild_id), {})
    g.setdefault("enabled", True)
    g.setdefault("hub_id", None)
    g.setdefault("interface_id", None)
    g.setdefault("category_id", None)
    g.setdefault("name", DEFAULT_NAME)
    g.setdefault("limit", 0)
    g.setdefault("vc_role", None)      # role members have while they sit in any voice channel
    return g


VC_ROLE_DANGER = ("administrator", "manage_guild", "manage_roles", "manage_channels", "ban_members",
                  "kick_members", "manage_webhooks", "manage_messages", "moderate_members", "mention_everyone")


def vc_role_ok(guild, role):
    return (role is not None and not role.managed and not role.is_default() and guild.me is not None
            and role < guild.me.top_role and not any(getattr(role.permissions, p, False) for p in VC_ROLE_DANGER))


async def sync_vc_role(member, in_voice):
    role = member.guild.get_role(gcfg(member.guild.id).get("vc_role") or 0)
    if member.bot or not vc_role_ok(member.guild, role):
        return
    try:
        if in_voice and role not in member.roles:
            await member.add_roles(role, reason="VC role: joined voice")
        elif not in_voice and role in member.roles:
            await member.remove_roles(role, reason="VC role: left voice")
    except discord.HTTPException:
        pass


def temp_info(channel_id):
    return data["channels"].get(str(channel_id))


# --------------------------------------------------------------------- helpers --
def T(text):
    return discord.ui.TextDisplay(text)


def gap(big=False):
    return discord.ui.Separator(spacing=discord.SeparatorSpacing.large if big else discord.SeparatorSpacing.small)


def can_admin(member):
    p = getattr(member, "guild_permissions", None)
    return bool(p and (p.manage_channels or p.administrator)) or member.id == member.guild.owner_id


def card(icon_name, fallback, title, lines, user, color=None):
    return ui.done_card(icon_name, fallback, title, lines, user, color, "CHILL ZONE  •  Temp Voice")


async def say(inter, embed, view=None):
    kwargs = {"embed": embed, "ephemeral": True, "allowed_mentions": NO_PINGS}
    if view is not None:
        kwargs["view"] = view
    if inter.response.is_done():
        await inter.followup.send(**kwargs)
    else:
        await inter.response.send_message(**kwargs)


async def fail(inter, text):
    await say(inter, ui.error_card(text))


def is_locked(channel):
    return channel.overwrites_for(channel.guild.default_role).connect is False


def is_hidden(channel):
    return channel.overwrites_for(channel.guild.default_role).view_channel is False


async def my_channel(inter, need_owner=True):
    """The temp VC the clicker is in (and owns). Sends the error and returns None if not."""
    voice = getattr(inter.user, "voice", None)
    channel = voice.channel if voice else None
    info = temp_info(channel.id) if channel else None
    if channel is None or info is None:
        await fail(inter, "Join your temp voice channel first, then use the panel.")
        return None
    if need_owner and info["owner"] != inter.user.id:
        owner = inter.guild.get_member(info["owner"])
        await fail(inter, f"Only the owner of this channel ({owner.display_name if owner else 'someone else'}) "
                          "can use the panel. If the owner left, press **Claim** to become the owner.")
        return None
    return channel


async def set_overwrite(channel, target, reason, **perms):
    ow = channel.overwrites_for(target)
    ow.update(**perms)
    await channel.set_permissions(target, overwrite=ow, reason=reason)


# ------------------------------------------------------------- create / delete --
async def create_for(member, hub):
    guild = member.guild
    g = gcfg(guild.id)
    now = time.monotonic()
    if now - _last_create.get(member.id, 0) < CREATE_COOLDOWN:
        try:
            await member.move_to(None, reason="Temp Voice: creating too fast")
        except discord.HTTPException:
            pass
        return
    _last_create[member.id] = now

    category = hub.category
    overwrites = dict(category.overwrites) if category else {}
    owner_ow = overwrites.get(member, discord.PermissionOverwrite())
    owner_ow.update(view_channel=True, connect=True, speak=True, stream=True, move_members=True)
    overwrites[member] = owner_ow
    me_ow = overwrites.get(guild.me, discord.PermissionOverwrite())
    me_ow.update(view_channel=True, connect=True, manage_channels=True, move_members=True)
    overwrites[guild.me] = me_ow

    name = (g.get("name") or DEFAULT_NAME).replace("{user}", member.display_name)[:100]
    try:
        channel = await guild.create_voice_channel(
            name, category=category, overwrites=overwrites, user_limit=int(g.get("limit") or 0),
            bitrate=min(hub.bitrate, guild.bitrate_limit), reason=f"Temp Voice for {member}")
    except discord.HTTPException as exc:
        me = guild.me
        perms = (hub.category or hub).permissions_for(me)
        need = [n for n in ("manage_channels", "manage_roles", "move_members", "connect", "view_channel")
                if not getattr(perms, n)]
        print(f"[tempvoice] create failed in {guild.name}: {exc} | my roles: "
              f"{', '.join(r.name for r in me.roles[1:]) or 'none'} | missing here: {', '.join(need) or 'none'}")
        try:
            await member.move_to(None, reason="Temp Voice: couldn't create the channel")
        except discord.HTTPException:
            pass
        if isinstance(exc, discord.Forbidden):
            try:
                import creator_dm
                await creator_dm.permission_problem(guild, f"Creating a Temp Voice channel for {member.display_name}",
                                                    hub.category or hub, exc)
            except Exception:
                pass
        return
    data["channels"][str(channel.id)] = {"guild": guild.id, "owner": member.id, "created": time.time()}
    _save()
    try:
        await member.move_to(channel, reason="Temp Voice")
    except discord.HTTPException:
        await delete_temp(channel, "owner left before moving")


def _marks(guild_id):
    return data.setdefault("marks", {}).setdefault(str(guild_id), {})


def set_mark(member, channel, flag, value):
    """Remember a panel mute/deafen so it only applies inside that one temp VC."""
    marks = _marks(member.guild.id)
    m = marks.get(str(member.id))
    if value:
        if m is None or m.get("ch") != channel.id:
            m = {"ch": channel.id, "mute": False, "deaf": False}
        m[flag] = True
        marks[str(member.id)] = m
    elif m and m.get("ch") == channel.id:
        m[flag] = False
        if not m["mute"] and not m["deaf"]:
            marks.pop(str(member.id), None)
    _save()


async def apply_marks(member, channel):
    """In the VC where they were muted: keep them muted. Anywhere else: undo it."""
    m = _marks(member.guild.id).get(str(member.id))
    if not m or channel is None or member.voice is None:
        return                                      # not connected: undo when they join somewhere
    inside = channel.id == m["ch"]
    change = {}
    if m["mute"] and member.voice.mute != inside:
        change["mute"] = inside
    if m["deaf"] and member.voice.deaf != inside:
        change["deafen"] = inside
    if not temp_info(m["ch"]):                      # that channel is gone: undo for good
        _marks(member.guild.id).pop(str(member.id), None)
        _save()
        change = {k: False for k in ("mute", "deafen") if getattr(member.voice, "mute" if k == "mute" else "deaf")
                  and m["mute" if k == "mute" else "deaf"]}
    if change:
        try:
            await member.edit(**change, reason="Temp Voice: panel mute/deafen only counts in that channel")
        except discord.HTTPException:
            pass


async def delete_temp(channel, why):
    data["channels"].pop(str(channel.id), None)
    _save()
    try:
        await channel.delete(reason=f"Temp Voice: {why}")
    except discord.NotFound:
        pass
    except discord.HTTPException as exc:
        print(f"[tempvoice] delete failed: {exc}")


async def on_voice(member, before, after):
    afk_ch = member.guild.afk_channel
    was = before.channel is not None and before.channel != afk_ch
    now = after.channel is not None and after.channel != afk_ch
    guild = member.guild
    g = gcfg(guild.id)
    creating = after.channel and after.channel.id == g.get("hub_id") and g.get("enabled") and not member.bot
    if creating:
        await create_for(member, after.channel)          # first: the channel (the role can wait a moment)
    if was != now:
        asyncio.create_task(sync_vc_role(member, now))
    if not member.bot and not creating:
        await apply_marks(member, after.channel)
    if member.bot and not (before.channel and temp_info(before.channel.id)):
        return
    if before.channel and before.channel != after.channel and temp_info(before.channel.id):
        humans = [m for m in before.channel.members if not m.bot]
        if not humans:
            await delete_temp(before.channel, "empty")


async def cleanup():
    """After a restart: forget deleted temp channels and remove empty ones."""
    for cid, info in list(data["channels"].items()):
        guild = _bot.get_guild(info.get("guild", 0))
        channel = guild.get_channel(int(cid)) if guild else None
        if channel is None:
            data["channels"].pop(cid, None)
        elif not [m for m in channel.members if not m.bot]:
            await delete_temp(channel, "empty after restart")
    _save()
    for guild in _bot.guilds:                       # VC role: fix anyone who left while I was offline
        role = guild.get_role(gcfg(guild.id).get("vc_role") or 0)
        if not vc_role_ok(guild, role):
            continue
        for m in list(role.members):
            if not (m.voice and m.voice.channel and m.voice.channel != guild.afk_channel):
                await sync_vc_role(m, False)
        for ch in guild.voice_channels:
            if ch == guild.afk_channel:
                continue
            for m in ch.members:
                await sync_vc_role(m, True)


# ------------------------------------------------------------- small popups ----
class TextModal(discord.ui.Modal):
    def __init__(self, title, label, hint, default, max_length, on_done, placeholder=None):
        super().__init__(title=title, timeout=300)
        self.on_done = on_done
        self.box = discord.ui.TextInput(default=default, max_length=max_length, placeholder=placeholder)
        self.add_item(discord.ui.Label(text=label, description=hint, component=self.box))

    async def on_submit(self, inter):
        await self.on_done(inter, (self.box.value or "").strip())


class PickView(discord.ui.View):
    """One menu (users / bitrate / region) shown privately after a panel button."""
    def __init__(self, item):
        super().__init__(timeout=120)
        self.add_item(item)


# ------------------------------------------------------- the interface panel ---
BUTTONS = [   # custom_id, label, neon icon, fallback  ·  3 short labels per row so phones never wrap
    [("tv:rename", "Rename", "cz_pencil", "✏️"), ("tv:limit", "Limit", "cz_people", "👥"),
     ("tv:lock", "Lock", "cz_lock", "🔒")],
    [("tv:unlock", "Unlock", "cz_unlock", "🔓"), ("tv:hide", "Hide", "cz_speakerx", "🙈"),
     ("tv:show", "Show", "cz_speaker", "👀")],
    [("tv:permit", "Permit", "cz_join", "✅"), ("tv:kick", "Kick", "cz_leave", "👢"),
     ("tv:claim", "Claim", "cz_crown", "👑")],
    [("tv:mute", "Mute", "cz_speakerx", "🔇"), ("tv:unmute", "Unmute", "cz_speaker", "🔊"),
     ("tv:region", "Region", "cz_server", "🌍")],
    [("tv:deafen", "Deaf", "cz_headset", "🙉"), ("tv:undeafen", "Undeaf", "cz_headset", "👂"),
     ("tv:transfer", "Owner", "cz_move", "🔁")],
    [("tv:bitrate", "Bitrate", "cz_gauge", "🎚️"), ("tv:info", "Info", "cz_info", "ℹ️"),
     ("tv:delete", "Delete", "cz_trash", "🗑️")],
]


class InterfacePanel(discord.ui.LayoutView):
    """The control panel in the vc-interface channel. Works for whichever temp VC the clicker is in.
    Shows the server's banner on top (the server icon if it has no banner)."""

    def __init__(self, guild=None):
        super().__init__(timeout=None)
        box = discord.ui.Container(accent_colour=ui.BLUE)
        head = T(f"## {ui.icon('cza_voice', '🎙️')}  {ui.fancy('TEMP VOICE')}\n"
                 f"-# {ui.tiny('join ➕ join to create, then control your channel here')}")
        banner = getattr(guild, "banner", None) if guild else None
        icon = getattr(guild, "icon", None) if guild else None
        if icon is not None and banner is None:
            box.add_item(discord.ui.Section(head, accessory=discord.ui.Thumbnail(icon.url)))
        else:
            box.add_item(head)
        if banner is not None:
            box.add_item(discord.ui.MediaGallery(discord.MediaGalleryItem(banner.with_size(1024).url)))
        box.add_item(gap(True))
        for row in BUTTONS:
            items = []
            for cid, label, icon_name, fallback in row:
                style = discord.ButtonStyle.danger if cid == "tv:delete" else discord.ButtonStyle.secondary
                b = discord.ui.Button(label=label, style=style, custom_id=cid, emoji=ui.emoji(icon_name, fallback))
                b.callback = self.handler(cid)
                items.append(b)
            box.add_item(discord.ui.ActionRow(*items))
        box.add_item(gap())
        box.add_item(T("-# CHILL ZONE  •  Temp Voice  •  everything free, nothing locked"))
        self.add_item(box)

    def handler(self, cid):
        async def callback(inter):
            await ACTIONS[cid](inter)
        return callback


# ------------------------------------------------------------- button actions --
async def act_rename(inter):
    channel = await my_channel(inter)
    if channel is None:
        return

    async def done(i, name):
        if not name:
            return await fail(i, "The name can't be empty.")
        await i.response.defer(ephemeral=True)
        try:
            await asyncio.wait_for(channel.edit(name=name[:100], reason=f"Temp Voice rename by {i.user}"), 8)
        except asyncio.TimeoutError:
            return await fail(i, "Discord only allows 2 renames every 10 minutes. Try again in a few minutes.")
        except discord.HTTPException as exc:
            return await fail(i, f"Couldn't rename: {exc}")
        await say(i, card("cz_pencil", "✏️", "Channel Renamed", [f"{ui.icon('cz_ok', '✅')}  `{name[:100]}`"], i.user))
    await inter.response.send_modal(TextModal("Rename your channel", "New name", "Up to 100 characters",
                                              channel.name, 100, done))


async def act_limit(inter):
    channel = await my_channel(inter)
    if channel is None:
        return

    async def done(i, text):
        try:
            n = ui.parse_int(text, 0, 99, "Limit")
        except ValueError as exc:
            return await fail(i, str(exc))
        await channel.edit(user_limit=n, reason=f"Temp Voice limit by {i.user}")
        await say(i, card("cz_people", "👥", "User Limit Set",
                          [f"{ui.icon('cz_ok', '✅')}  `{n if n else 'No limit'}`"], i.user))
    await inter.response.send_modal(TextModal("User limit", "Max members", "0 = no limit  •  up to 99",
                                              str(channel.user_limit), 2, done, "0 - 99"))


async def act_privacy(inter, key, value, title, icon_name, fallback, text):
    channel = await my_channel(inter)
    if channel is None:
        return
    await inter.response.defer(ephemeral=True)
    try:
        await set_overwrite(channel, inter.guild.default_role, f"Temp Voice {title} by {inter.user}", **{key: value})
        info = temp_info(channel.id)
        owner = inter.guild.get_member(info["owner"]) if info else None
        if owner is not None:                       # the owner always keeps access
            await set_overwrite(channel, owner, "Temp Voice owner", view_channel=True, connect=True)
    except discord.HTTPException as exc:
        return await fail(inter, f"Couldn't change the channel: {exc}")
    await say(inter, card(icon_name, fallback, title, ["-# " + text], inter.user))


async def act_lock(inter):
    await act_privacy(inter, "connect", False, "Channel Locked", "cz_lock", "🔒",
                      "Nobody new can join. Use Permit to let someone in.")


async def act_unlock(inter):
    await act_privacy(inter, "connect", True, "Channel Unlocked", "cz_unlock", "🔓", "Everyone can join again.")


async def act_hide(inter):
    await act_privacy(inter, "view_channel", False, "Channel Hidden", "cz_speakerx", "🙈",
                      "Only you and permitted members can see it.")


async def act_show(inter):
    await act_privacy(inter, "view_channel", True, "Channel Visible", "cz_speaker", "👀", "Everyone can see it again.")


async def act_permit(inter):
    channel = await my_channel(inter)
    if channel is None:
        return
    pick = discord.ui.UserSelect(placeholder="Who can join and see your channel?", min_values=1, max_values=10)

    async def chosen(i):
        names = []
        for user in pick.values:
            member = i.guild.get_member(user.id)
            if member is None or member.bot:
                continue
            await set_overwrite(channel, member, f"Temp Voice permit by {i.user}", view_channel=True, connect=True)
            names.append(member.display_name)
        await i.response.edit_message(embed=card("cz_join", "✅", "Members Permitted",
                                                 [f"{ui.icon('cz_ok', '✅')}  {', '.join(names) or 'nobody'}"], i.user),
                                      view=None)
    pick.callback = chosen
    await say(inter, discord.Embed(description=f"{ui.icon('cz_join', '✅')}  **{ui.fancy('Permit members')}**\n"
                                               "-# They can join even when the channel is locked or hidden",
                                   color=ui.BLUE), PickView(pick))


async def act_kick(inter):
    channel = await my_channel(inter)
    if channel is None:
        return
    pick = discord.ui.UserSelect(placeholder="Who should be kicked and blocked?", min_values=1, max_values=10)

    async def chosen(i):
        names = []
        for user in pick.values:
            member = i.guild.get_member(user.id)
            if member is None or member.id == i.user.id or member.id == i.guild.owner_id:
                continue
            if member.guild_permissions.administrator and not can_admin(i.user):
                continue
            await set_overwrite(channel, member, f"Temp Voice block by {i.user}", connect=False)
            if member.voice and member.voice.channel == channel:
                try:
                    await member.move_to(None, reason=f"Temp Voice kick by {i.user}")
                except discord.HTTPException:
                    pass
            names.append(member.display_name)
        await i.response.edit_message(embed=card("cz_leave", "👢", "Kicked & Blocked",
                                                 [f"{ui.icon('cz_block', '⛔')}  {', '.join(names) or 'nobody'}",
                                                  "-# They can't join your channel again until you Permit them"],
                                                 i.user, ui.RED), view=None)
    pick.callback = chosen
    await say(inter, discord.Embed(description=f"{ui.icon('cz_leave', '👢')}  **{ui.fancy('Kick & block')}**\n"
                                               "-# Disconnects them and stops them joining again",
                                   color=ui.RED), PickView(pick))


def voice_set(key, value, word, icon_name, fallback, perm):
    edit_key = "deafen" if key == "deaf" else key
    """Mute / Unmute / Deafen / Undeafen: pick members in your channel."""
    async def action(inter):
        channel = await my_channel(inter)
        if channel is None:
            return
        if not getattr(inter.guild.me.guild_permissions, perm):
            return await fail(inter, f"I need the {perm.replace('_', ' ').title()} permission for this.")
        inside = [m for m in channel.members if not m.bot and m.id != inter.user.id
                  and bool(getattr(m.voice, key, False)) != value]
        if not inside:
            return await fail(inter, f"Nobody in your channel to {word.lower()}.")
        pick = discord.ui.Select(placeholder=f"Who should be {word.lower()}d?" if word.endswith("e") else
                                 f"Who should be {word.lower()}ed?", min_values=1, max_values=min(len(inside), 25),
                                 options=[discord.SelectOption(label=m.display_name[:100], value=str(m.id))
                                          for m in inside[:25]])

        async def chosen(i):
            done = []
            for v in pick.values:
                m = i.guild.get_member(int(v))
                if m is None or not (m.voice and m.voice.channel == channel):
                    continue
                if value and (m.id == i.guild.owner_id or (m.guild_permissions.administrator and not can_admin(i.user))):
                    continue
                try:
                    await m.edit(**{edit_key: value}, reason=f"Temp Voice {word.lower()} by {i.user}")
                    set_mark(m, channel, key, value)
                    done.append(m.display_name)
                except discord.HTTPException:
                    pass
            await i.response.edit_message(embed=card(icon_name, fallback, f"{word} Done",
                                                     [f"{ui.icon('cz_ok', '✅')}  {', '.join(done) or 'nobody'}"], i.user),
                                          view=None)
        pick.callback = chosen
        await say(inter, discord.Embed(description=f"{ui.icon(icon_name, fallback)}  **{ui.fancy(word)}**\n"
                                                   "-# Pick members in your channel", color=ui.BLUE), PickView(pick))
    return action


act_mute = voice_set("mute", True, "Mute", "cz_speakerx", "🔇", "mute_members")
act_unmute = voice_set("mute", False, "Unmute", "cz_speaker", "🔊", "mute_members")
act_deafen = voice_set("deaf", True, "Deafen", "cz_headset", "🙉", "deafen_members")
act_undeafen = voice_set("deaf", False, "Undeafen", "cz_headset", "👂", "deafen_members")


async def act_claim(inter):
    channel = await my_channel(inter, need_owner=False)
    if channel is None:
        return
    info = temp_info(channel.id)
    owner = inter.guild.get_member(info["owner"])
    if info["owner"] == inter.user.id:
        return await fail(inter, "You already own this channel.")
    if owner is not None and owner.voice and owner.voice.channel == channel:
        return await fail(inter, f"{owner.display_name} is still here. Only an empty owner seat can be claimed.")
    info["owner"] = inter.user.id
    _save()
    await set_overwrite(channel, inter.user, "Temp Voice claim", view_channel=True, connect=True, move_members=True)
    await say(inter, card("cz_crown", "👑", "Channel Claimed", [f"{ui.icon('cz_ok', '✅')}  You own **{channel.name}** now"],
                          inter.user, ui.GREEN))


async def act_transfer(inter):
    channel = await my_channel(inter)
    if channel is None:
        return
    pick = discord.ui.UserSelect(placeholder="Who should own the channel?", min_values=1, max_values=1)

    async def chosen(i):
        member = i.guild.get_member(pick.values[0].id)
        if member is None or member.bot or not (member.voice and member.voice.channel == channel):
            return await i.response.edit_message(embed=ui.error_card("Pick someone who is in your channel."), view=None)
        info = temp_info(channel.id)
        old = i.guild.get_member(info["owner"])
        info["owner"] = member.id
        _save()
        await set_overwrite(channel, member, "Temp Voice transfer", view_channel=True, connect=True, move_members=True)
        if old is not None and old != member:
            await set_overwrite(channel, old, "Temp Voice transfer", move_members=None)
        await i.response.edit_message(embed=card("cz_move", "🔁", "Ownership Transferred",
                                                 [f"{ui.icon('cz_crown', '👑')}  New owner  ┃  **{member.display_name}**"],
                                                 i.user), view=None)
    pick.callback = chosen
    await say(inter, discord.Embed(description=f"{ui.icon('cz_move', '🔁')}  **{ui.fancy('Transfer ownership')}**\n"
                                               "-# They must be in your channel", color=ui.BLUE), PickView(pick))


async def act_bitrate(inter):
    channel = await my_channel(inter)
    if channel is None:
        return
    top = inter.guild.bitrate_limit // 1000
    choices = sorted({8, 32, 64, 96, 128, 256, 384, top} & set(range(8, top + 1)))
    pick = discord.ui.Select(placeholder="Choose the sound quality…", options=[
        discord.SelectOption(label=f"{k} kbps", value=str(k), default=k * 1000 == channel.bitrate,
                             description="Best quality this server allows" if k == top else None)
        for k in choices])

    async def chosen(i):
        k = int(pick.values[0])
        await channel.edit(bitrate=k * 1000, reason=f"Temp Voice bitrate by {i.user}")
        await i.response.edit_message(embed=card("cz_gauge", "🎚️", "Bitrate Set", [f"{ui.icon('cz_ok', '✅')}  `{k} kbps`"],
                                                 i.user), view=None)
    pick.callback = chosen
    await say(inter, discord.Embed(description=f"{ui.icon('cz_gauge', '🎚️')}  **{ui.fancy('Bitrate')}**\n"
                                               f"-# Now `{channel.bitrate // 1000} kbps`", color=ui.BLUE), PickView(pick))


async def act_region(inter):
    channel = await my_channel(inter)
    if channel is None:
        return
    now = channel.rtc_region or "auto"
    pick = discord.ui.Select(placeholder="Choose a voice region…", options=[
        discord.SelectOption(label=label, value=value, default=value == now) for value, label in REGIONS])

    async def chosen(i):
        value = pick.values[0]
        await channel.edit(rtc_region=None if value == "auto" else value, reason=f"Temp Voice region by {i.user}")
        label = dict(REGIONS)[value]
        await i.response.edit_message(embed=card("cz_server", "🌍", "Region Set", [f"{ui.icon('cz_ok', '✅')}  `{label}`"],
                                                 i.user), view=None)
    pick.callback = chosen
    await say(inter, discord.Embed(description=f"{ui.icon('cz_server', '🌍')}  **{ui.fancy('Voice region')}**\n"
                                               "-# Pick the closest one if voice lags (India for us 🇮🇳)",
                                   color=ui.BLUE), PickView(pick))


async def act_info(inter):
    channel = await my_channel(inter, need_owner=False)
    if channel is None:
        return
    info = temp_info(channel.id)
    owner = inter.guild.get_member(info["owner"])
    lines = [
        f"{ui.icon('cz_crown', '👑')}  **Owner**  ┃  {owner.mention if owner else 'left (press Claim)'}",
        f"{ui.icon('cz_people', '👥')}  **Members**  ┃  `{len(channel.members)}` / `{channel.user_limit or '∞'}`",
        f"{ui.icon('cz_lock', '🔒')}  **Locked**  ┃  `{'Yes' if is_locked(channel) else 'No'}`   "
        f"{ui.icon('cz_speakerx', '🙈')}  **Hidden**  ┃  `{'Yes' if is_hidden(channel) else 'No'}`",
        f"{ui.icon('cz_gauge', '🎚️')}  **Bitrate**  ┃  `{channel.bitrate // 1000} kbps`   "
        f"{ui.icon('cz_server', '🌍')}  **Region**  ┃  `{dict(REGIONS).get(channel.rtc_region or 'auto', channel.rtc_region)}`",
        f"{ui.icon('cz_timer', '⏱️')}  **Created**  ┃  <t:{int(info.get('created', time.time()))}:R>",
    ]
    await say(inter, discord.Embed(description=f"{ui.icon('cz_info', 'ℹ️')}  **{ui.fancy(channel.name)}**\n" + "\n".join(lines),
                                   color=ui.BLUE))


async def act_delete(inter):
    channel = await my_channel(inter)
    if channel is None:
        return
    await say(inter, card("cz_trash", "🗑️", "Channel Deleted", [f"-# {channel.name}"], inter.user, ui.RED))
    await delete_temp(channel, f"deleted by {inter.user}")


ACTIONS = {
    "tv:rename": act_rename, "tv:limit": act_limit, "tv:lock": act_lock, "tv:unlock": act_unlock,
    "tv:hide": act_hide, "tv:show": act_show, "tv:permit": act_permit, "tv:kick": act_kick,
    "tv:claim": act_claim, "tv:transfer": act_transfer, "tv:bitrate": act_bitrate, "tv:region": act_region,
    "tv:info": act_info, "tv:delete": act_delete, "tv:mute": act_mute, "tv:deafen": act_deafen,
    "tv:unmute": act_unmute, "tv:undeafen": act_undeafen,
}


# ------------------------------------------------------------ the setup panel --
class SetupPanel(discord.ui.LayoutView):
    def __init__(self, guild):
        super().__init__(timeout=900)
        self.guild, self.message = guild, None
        self.build()

    def build(self):
        self.clear_items()
        g = gcfg(self.guild.id)
        on = g["enabled"]
        box = discord.ui.Container(accent_colour=ui.accent(self.guild) if hasattr(ui, "accent") else ui.BLUE)
        box.add_item(discord.ui.Section(
            T(f"## {ui.icon('cza_voice', '🎙️')}  {ui.fancy('TEMP VOICE')}\n"
              f"-# {ui.tiny('join to create voice channels')}"),
            accessory=self.button("ON" if on else "OFF", discord.ButtonStyle.success if on else discord.ButtonStyle.secondary,
                                  self.toggle, ui.emoji("cz_on" if on else "cz_off", "🟢" if on else "🔴"))))
        box.add_item(gap(True))

        hub, iface = g.get("hub_id"), g.get("interface_id")
        box.add_item(discord.ui.Section(
            T(f"{ui.icon('cz_spark', '✨')}  **{ui.fancy('Auto setup')}**\nEverything in one click"),
            accessory=self.button("Run", discord.ButtonStyle.primary, self.auto, ui.emoji("cz_spark", "✨"))))
        box.add_item(gap(True))

        box.add_item(T(f"{ui.icon('cz_join', '➕')}  **{ui.fancy('Join to Create')}**\n"
                       "Joining this voice channel makes a new one"))
        hub_pick = discord.ui.ChannelSelect(placeholder="Pick the Join to Create voice channel…", min_values=0,
                                            max_values=1, channel_types=[discord.ChannelType.voice],
                                            default_values=[discord.Object(id=hub)] if hub else [])
        hub_pick.callback = self.set_hub
        box.add_item(discord.ui.ActionRow(hub_pick))

        box.add_item(T(f"{ui.icon('cz_hash', '#️⃣')}  **{ui.fancy('Panel channel')}**\n"
                       "Where members control their voice channel"))
        iface_pick = discord.ui.ChannelSelect(placeholder="Pick the panel text channel…", min_values=0, max_values=1,
                                              channel_types=[discord.ChannelType.text],
                                              default_values=[discord.Object(id=iface)] if iface else [])
        iface_pick.callback = self.set_interface
        box.add_item(discord.ui.ActionRow(iface_pick))
        box.add_item(gap(True))

        limit = g.get("limit") or 0
        box.add_item(discord.ui.Section(
            T(f"{ui.icon('cz_pencil', '✏️')}  **{ui.fancy('New channels')}**\n"
              f"{ui.icon('cz_name', '🏷️')}  Name  ›  **`{g.get('name')}`**\n"
              f"{ui.icon('cz_people', '👥')}  Limit  ›  **`{limit or 'none'}`**"),
            accessory=self.button("Edit", discord.ButtonStyle.secondary, self.edit_style, ui.emoji("cz_gear", "⚙️"))))
        box.add_item(gap(True))

        vc_role = self.guild.get_role(g.get("vc_role") or 0)
        box.add_item(T(f"{ui.icon('cz_headset', '🎧')}  **{ui.fancy('VC role')}**\n"
                       "Given while in voice, removed when they leave"))
        role_pick = discord.ui.RoleSelect(placeholder="Pick the VC role (empty = off)…", min_values=0, max_values=1,
                                          default_values=[discord.Object(id=vc_role.id)] if vc_role else [])
        role_pick.callback = self.set_vc_role
        box.add_item(discord.ui.ActionRow(role_pick))
        box.add_item(gap(True))

        active = sum(1 for v in data["channels"].values() if v.get("guild") == self.guild.id)
        box.add_item(T(f"-# {active} temp channel{'s' if active != 1 else ''} open now  ·  "
                       f"panel is owner-only  ·  Manage Channels to change this"))
        self.add_item(box)
        return self

    def button(self, label, style, callback, emoji=None):
        b = discord.ui.Button(label=label, style=style, emoji=emoji)
        b.callback = callback
        return b

    async def interaction_check(self, inter):
        if can_admin(inter.user):
            return True
        await inter.response.send_message(embed=ui.error_card("You need Manage Channels to set up Temp Voice."),
                                          ephemeral=True)
        return False

    async def redraw(self, inter):
        self.build()
        if inter.response.is_done():
            if self.message is not None:
                await self.message.edit(view=self, allowed_mentions=NO_PINGS)
        else:
            await inter.response.edit_message(view=self, allowed_mentions=NO_PINGS)

    async def on_timeout(self):
        if self.message is None:
            return
        for child in self.walk_children():
            if hasattr(child, "disabled"):
                child.disabled = True
        try:
            await self.message.edit(view=self, allowed_mentions=NO_PINGS)
        except discord.HTTPException:
            pass

    async def toggle(self, inter):
        g = gcfg(inter.guild.id)
        g["enabled"] = not g["enabled"]
        _save()
        await self.redraw(inter)

    async def auto(self, inter):
        await inter.response.defer()
        guild = inter.guild
        try:
            why = f"Temp Voice setup by {inter.user}"
            mine = guild.me.guild_permissions          # can only hand myself powers I already have
            me_all = discord.PermissionOverwrite(**{k: True for k in (
                "view_channel", "connect", "speak", "move_members", "manage_channels", "send_messages",
                "embed_links", "read_message_history") if mine.administrator or getattr(mine, k, False)})
            # everyone sees the category and can join Join to Create
            category = await guild.create_category("🎙️ Temp Voice", reason=why, overwrites={
                guild.default_role: discord.PermissionOverwrite(view_channel=True, connect=True, speak=True),
                guild.me: me_all})
            hub = await guild.create_voice_channel("➕ Join to Create", category=category, reason=why, overwrites={
                guild.default_role: discord.PermissionOverwrite(view_channel=True, connect=True, speak=True),
                guild.me: me_all})
            # everyone sees the panel and presses its buttons, but nobody can type there
            iface = await guild.create_text_channel("🎛️・vc-interface", category=category, reason=why, overwrites={
                guild.default_role: discord.PermissionOverwrite(view_channel=True, read_message_history=True,
                                                                send_messages=False, add_reactions=False,
                                                                create_public_threads=False,
                                                                create_private_threads=False,
                                                                send_messages_in_threads=False),
                guild.me: me_all})
        except discord.HTTPException as exc:
            return await fail(inter, f"Couldn't create the channels (I need Manage Channels): {exc}")
        g = gcfg(guild.id)
        g.update(hub_id=hub.id, interface_id=iface.id, category_id=category.id, enabled=True)
        asyncio.create_task(ensure_visible(guild))            # Community servers: add to Onboarding defaults
        _save()
        await post_interface(iface)
        await self.redraw(inter)
        await say(inter, card("cz_spark", "✨", "Temp Voice Ready", [
            f"{ui.icon('cz_join', '➕')}  Join {hub.mention} to make your own channel",
            f"{ui.icon('cz_hash', '#️⃣')}  Control panel posted in {iface.mention}"], inter.user, ui.GREEN))

    async def set_hub(self, inter):
        values = inter.data.get("values", [])
        g = gcfg(inter.guild.id)
        g["hub_id"] = int(values[0]) if values else None
        _save()
        await self.redraw(inter)

    async def set_vc_role(self, inter):
        values = inter.data.get("values", [])
        role = inter.guild.get_role(int(values[0])) if values else None
        if role is not None and not vc_role_ok(inter.guild, role):
            return await fail(inter, "That role can't be the VC role: it must be below my role and have no mod powers.")
        gcfg(inter.guild.id)["vc_role"] = role.id if role else None
        _save()
        await self.redraw(inter)
        if role is not None:
            for ch in inter.guild.voice_channels:
                if ch != inter.guild.afk_channel:
                    for m in ch.members:
                        await sync_vc_role(m, True)

    async def set_interface(self, inter):
        values = inter.data.get("values", [])
        g = gcfg(inter.guild.id)
        g["interface_id"] = int(values[0]) if values else None
        _save()
        await self.redraw(inter)
        channel = inter.guild.get_channel(g["interface_id"]) if g["interface_id"] else None
        if channel is not None:
            try:
                await post_interface(channel)
                await say(inter, card("cz_hash", "#️⃣", "Panel Posted", [f"{ui.icon('cz_ok', '✅')}  {channel.mention}"],
                                      inter.user))
            except discord.HTTPException as exc:
                await fail(inter, f"Couldn't post the panel there: {exc}")

    async def edit_style(self, inter):
        g = gcfg(inter.guild.id)
        panel = self

        class StyleModal(discord.ui.Modal):
            def __init__(self):
                super().__init__(title="New channel style", timeout=300)
                self.name = discord.ui.TextInput(default=g.get("name") or DEFAULT_NAME, max_length=90)
                self.limit = discord.ui.TextInput(default=str(g.get("limit") or 0), max_length=2, placeholder="0 - 99")
                self.add_item(discord.ui.Label(text="Channel name", description="{user} becomes the member's name",
                                               component=self.name))
                self.add_item(discord.ui.Label(text="Default user limit", description="0 = no limit",
                                               component=self.limit))

            async def on_submit(self, i):
                try:
                    limit = ui.parse_int(self.limit.value, 0, 99, "Limit")
                except ValueError as exc:
                    return await fail(i, str(exc))
                g["name"] = (self.name.value or DEFAULT_NAME).strip()[:90]
                g["limit"] = limit
                _save()
                await panel.redraw(i)
        await inter.response.send_modal(StyleModal())


async def post_interface(channel):
    await channel.send(view=InterfacePanel(channel.guild), allowed_mentions=NO_PINGS)


# ------------------------------------------------------------------- command ---
tempvoice_g = app_commands.Group(name="tempvoice", description="Join to Create temporary voice channels",
                                 guild_only=True, default_permissions=discord.Permissions(manage_channels=True))


@tempvoice_g.command(name="setup", description="Open Temp Voice setup: Join to Create channel, panel, name, limit")
async def tv_setup(inter: discord.Interaction):
    if not can_admin(inter.user):
        return await fail(inter, "You need Manage Channels to set up Temp Voice.")
    panel = SetupPanel(inter.guild)
    await inter.response.send_message(view=panel, allowed_mentions=NO_PINGS)
    panel.message = await inter.original_response()


@tempvoice_g.command(name="panel", description="Post the Temp Voice control panel in this channel")
async def tv_panel(inter: discord.Interaction):
    if not can_admin(inter.user):
        return await fail(inter, "You need Manage Channels for this.")
    await inter.response.defer(ephemeral=True)          # posting the big panel can take > 3 s
    try:
        await post_interface(inter.channel)
    except discord.HTTPException as exc:
        return await fail(inter, f"Couldn't post here: {exc}")
    await say(inter, card("cz_hash", "#️⃣", "Panel Posted", [f"{ui.icon('cz_ok', '✅')}  {inter.channel.mention}"],
                          inter.user))


# ------------------------------------------------------------- visibility ---
def _regular_member(guild):
    """Someone with no staff powers: what they see is what normal members see."""
    for m in guild.members:
        p = m.guild_permissions
        if not m.bot and not (p.administrator or p.manage_channels or p.manage_guild or p.manage_roles):
            return m
    return None


def _merge(ow, values):
    ow = discord.PermissionOverwrite.from_pair(*ow.pair())
    ow.update(**values)
    return ow


async def ensure_visible(guild, tell=False):
    """Make sure normal members can see Join to Create (and the panel channel).
    Community servers with Onboarding only show members their *default channels*, and channels made
    later aren't in that list - so Join to Create is invisible to them. This adds them to the list.
    Permission problems are reported, never changed silently."""
    g = data["guilds"].get(str(guild.id)) or {}
    hub = guild.get_channel(g.get("hub_id") or 0)
    iface = guild.get_channel(g.get("interface_id") or 0)
    chans = [c for c in (hub, iface) if c is not None]
    if not chans:
        return []
    notes = []
    m = _regular_member(guild)
    if m is not None:
        for c in chans:
            if not c.permissions_for(m).view_channel:
                where = "its category" if c.category and not c.category.permissions_for(m).view_channel else "the channel"
                notes.append(f"{c.mention} is hidden for normal members by the permissions of {where} "
                             f"(check @everyone / member roles → View Channel)")
    everyone = guild.default_role
    for c in chans:                                   # our own channels must be open to @everyone
        need = {"view_channel": True} if isinstance(c, discord.TextChannel) else {"view_channel": True, "connect": True}
        if any(not getattr(c.permissions_for(everyone), k) for k in need):
            try:
                await c.set_permissions(everyone, overwrite=_merge(c.overwrites_for(everyone), need),
                                        reason="Temp Voice: every member must see Join to Create")
                notes.append(f"opened {c.mention} to @everyone (view{' + connect' if len(need) > 1 else ''})")
            except discord.HTTPException as exc:
                notes.append(f"couldn't open {c.mention} to @everyone: {exc.text or exc.status}")
        if c.category and not c.category.permissions_for(everyone).view_channel:
            try:
                await c.category.set_permissions(everyone, overwrite=_merge(c.category.overwrites_for(everyone),
                                                                           {"view_channel": True}),
                                                 reason="Temp Voice: every member must see the category")
                notes.append(f"opened the {c.category.name} category to @everyone")
            except discord.HTTPException:
                pass
    try:
        ob = await guild.onboarding()
        if ob.enabled:
            have = {getattr(d, "id", None) for d in ob.default_channels}
            missing = [c for c in chans if c.id not in have]
            if missing:
                perms = guild.me.guild_permissions
                if perms.manage_guild and perms.manage_roles:
                    # Discord replaces the whole Onboarding setup, so send the existing questions back unchanged
                    # old default channels that became private make Discord refuse the whole list: leave those out
                    keep = []
                    for d in ob.default_channels:
                        ch = guild.get_channel(getattr(d, "id", 0))
                        if ch is not None and ch.permissions_for(everyone).view_channel:
                            keep.append(ch)
                    dropped = len(ob.default_channels) - len(keep)
                    if dropped:
                        notes.append(f"left out {dropped} old default channel(s) that @everyone can't see any more")
                    await guild.edit_onboarding(prompts=list(ob.prompts), enabled=ob.enabled, mode=ob.mode,
                                                default_channels=keep + missing,
                                                reason="Temp Voice: show Join to Create to every member")
                    notes.append("added " + ", ".join(c.mention for c in missing) +
                                 " to Onboarding default channels, so every member sees them now")
                else:
                    notes.append(", ".join(c.mention for c in missing) + " aren't in Onboarding default channels "
                                 "(Server Settings → Onboarding → Default Channels) · I need Manage Server to add them")
    except discord.HTTPException as exc:
        notes.append("couldn't add them to Onboarding automatically: " + str(exc.text or exc.status).replace("\n", " · ")[:300]
                     + " → Server Settings → Onboarding → Default Channels → add Join to Create")
    except AttributeError:
        pass
    for n in notes:
        print(f"[tempvoice] {guild.name}: {n}")
    if notes and tell:
        try:
            import creator_dm as cdm
            await cdm.send("cz_speaker", "🔊", "Join to Create visibility", guild.name,
                           [("cz_info", "ℹ️", "Found", n) for n in notes], None, cdm.NEON_BLUE, "Temp Voice",
                           cooldown_key=f"tv-visible-{guild.id}", cooldown=24 * 3600)
        except Exception:
            pass
    return notes


# --------------------------------------------------------------------- setup ---
def setup_tempvoice(bot):
    global _bot
    if getattr(bot, "_chill_tempvoice", False):
        return
    bot._chill_tempvoice = True
    _bot = bot
    ui.bind(bot)
    _load()
    bot.tree.add_command(tempvoice_g)
    bot.add_listener(on_voice, "on_voice_state_update")
    started = {"done": False}

    async def ready():
        if not started["done"]:
            started["done"] = True
            bot.add_view(InterfacePanel())          # panel buttons keep working after restarts
            await cleanup()
            for guild in bot.guilds:
                try:
                    await ensure_visible(guild, tell=True)
                except Exception as exc:
                    print(f"[tempvoice] visibility check failed in {guild.name}: {exc!r}")
    bot.add_listener(ready, "on_ready")
    print("🎙️ CHILL ZONE Temp Voice loaded.")
