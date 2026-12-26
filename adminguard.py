"""CHILL ZONE Admin Restrictions: the server owner limits what chosen admins can do.

bot.py loads it with:
    import adminguard
    adminguard.setup_adminguard(bot)

/admin setup -> owner-only panel. Pick the admins (members or roles) to restrict, then tick what they can't do.
/staff setup -> the same rules for moderators / staff (owner or a free admin sets it). Admins are left to /admin.
Each panel:
  giving roles (taken back) · creating roles / channels (deleted) · deleting channels / roles (powers taken)
  banning / kicking (bans undone) · timeouts & server mutes (removed) · joining voice (disconnected)
  chatting (messages deleted, in every channel or only the ones you pick)
What happens on top: "Undo only" or "Undo + take their admin roles". Alerts go to the channel you pick.
The server owner is never restricted. Settings live in admin_restrict.json.
"""
import json
import os
import time

import discord
from discord import app_commands

import cz_ui as ui

DATA_FILE = "admin_restrict.json"
NO_PINGS = discord.AllowedMentions.none()
DANGER = ("administrator", "manage_guild", "manage_roles", "manage_channels", "ban_members", "kick_members",
          "manage_webhooks", "manage_messages", "moderate_members", "manage_nicknames", "manage_emojis",
          "move_members", "mute_members", "deafen_members", "manage_events", "manage_threads")
RULES = [   # key, label, what happens, neon icon, fallback
    ("give_roles", "Giving roles", "Any role they give is taken back", "cz_name", "🎭"),
    ("take_roles", "Removing roles", "Roles they remove are given back", "cz_leave", "➖"),
    ("create_roles", "Creating roles", "Roles they make are deleted", "cz_join", "➕"),
    ("edit_roles", "Editing roles", "Name, colour and permissions are changed back", "cz_pencil", "✏️"),
    ("delete_roles", "Deleting roles", "Can't be undone, so their admin roles are taken", "cz_trash", "🗑️"),
    ("create_channels", "Creating channels", "Channels they make are deleted", "cz_hash", "#️⃣"),
    ("edit_channels", "Editing channels", "Name, topic and settings are changed back", "cz_gear", "⚙️"),
    ("delete_channels", "Deleting channels", "Can't be undone, so their admin roles are taken", "cz_block", "⛔"),
    ("bans", "Banning", "Bans are undone", "cz_gavel", "🔨"),
    ("kicks", "Kicking", "Reported, and their admin roles are taken", "cz_leave", "👢"),
    ("timeouts", "Timeouts", "Removed straight away", "cz_timer", "⏱️"),
    ("server_mutes", "Server mute / deafen", "Undone straight away", "cz_speakerx", "🔇"),
    ("move_members", "Moving / disconnecting in VC", "Reported, and their admin roles are taken", "cz_move", "🔀"),
    ("nicknames", "Changing others' nicknames", "Changed back", "cz_name", "🏷️"),
    ("edit_server", "Editing the server", "Name and settings are changed back", "cz_server", "🖥️"),
    ("webhooks", "Creating webhooks", "Deleted straight away", "cz_hook", "🪝"),
    ("emojis", "Adding / deleting emojis & stickers", "New ones are deleted, deletions reported", "cz_smile", "😀"),
    ("invites", "Creating invites", "Invite links they make are deleted", "cz_invite", "📨"),
    ("delete_messages", "Deleting others' messages", "Reported, and their admin roles are taken", "cz_trash", "🧹"),
    ("everyone", "Pinging @everyone / @here", "The message is deleted", "cz_mention", "📢"),
    ("voice", "Joining voice", "Disconnected (every VC, or the ones you pick)", "cz_headset", "🎧"),
    ("chat", "Chatting", "Messages deleted (every channel, or the ones you pick)", "cz_bio", "💬"),
]
OLD_RULES = {"delete_stuff": ["delete_roles", "delete_channels"], "bans": ["bans", "kicks"],
             "timeouts": ["timeouts", "server_mutes"]}
PUNISH = [("undo", "Undo only", "Just undo it and send an alert", "cz_reset", "↩️"),
          ("strip", "Undo + take their {word} roles", "Their powerful roles are removed too", "cz_lock", "🔻")]
KINDS = {   # profile -> how it looks and what it starts with
    "admin": {"word": "admin", "title": "ADMIN RESTRICTIONS", "card": "Admin Restriction", "cmd": "/admin setup",
              "icon": ("cz_crown", "👑"), "sub": "you are the owner: choose what your admins can not do",
              "who": "Put your Admin role here, or single members",
              "rules": ["give_roles", "create_roles", "create_channels", "delete_roles", "delete_channels",
                        "bans", "kicks", "timeouts", "server_mutes"]},
    "staff": {"word": "staff", "title": "STAFF RESTRICTIONS", "card": "Staff Restriction", "cmd": "/staff setup",
              "icon": ("cz_shield", "🛡️"), "sub": "choose what your moderators and staff can not do",
              "who": "Put your Mod / Staff / Helper roles here, or single members  ·  admins are in /admin setup",
              "rules": ["give_roles", "create_roles", "edit_roles", "delete_roles", "create_channels", "delete_channels",
                        "bans", "kicks", "edit_server", "webhooks", "everyone"]},
}
ALWAYS_STRIP = ("deleted", "kicked", "moved", "disconnected", "deleted messages")

_bot = None
data = {}


def _load():
    global data
    try:
        with open(DATA_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}


def _save():
    tmp = DATA_FILE + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, DATA_FILE)
    except OSError as exc:
        print(f"[adminguard] couldn't save: {exc}")


def _key(guild_id, kind):
    return str(guild_id) if kind == "admin" else f"{guild_id}:{kind}"


def cfg(guild_id, kind="admin"):
    c = data.setdefault(_key(guild_id, kind), {})
    c.setdefault("on", False)
    c.setdefault("users", [])
    c.setdefault("roles", [])
    if "rules" not in c:
        c["rules"], c["_v2"] = list(KINDS[kind]["rules"]), True
    if not c.get("_v2"):                               # old rule names -> new ones
        new = []
        for r in c["rules"]:
            new += OLD_RULES.get(r, [r])
        keys = [k[0] for k in RULES]
        c["rules"], c["_v2"] = [k for k in keys if k in new], True
    c.setdefault("ignore", [])
    c.setdefault("voice_channels", [])
    c.setdefault("chat_channels", [])
    c.setdefault("punish", "undo")
    c.setdefault("alert", None)
    c.setdefault("hits", 0)
    return c


def restricted(guild, member, kind="admin"):
    if member is None or guild is None or member.id == guild.owner_id or (_bot.user and member.id == _bot.user.id):
        return False
    if kind == "staff" and getattr(getattr(member, "guild_permissions", None), "administrator", False):
        return False                                   # admins are handled by /admin setup
    c = data.get(_key(guild.id, kind))
    if not c or not c.get("on"):
        return False
    if member.id in c.get("ignore", []):
        return False
    if member.id in c["users"]:
        return True
    roles = {r.id for r in getattr(member, "roles", [])}
    return bool(roles & set(c["roles"]))


def who_for(guild, member):
    """Which restriction profile applies to this member (admin first), or None."""
    for kind in KINDS:
        if restricted(guild, member, kind):
            return kind
    return None


def rule_on(guild, kind, key):
    return key in cfg(guild.id, kind)["rules"]


async def alert(kind, guild, member, what, done):
    K = KINDS[kind]
    done = done.replace("admin roles", f"{K['word']} roles")
    c = cfg(guild.id, kind)
    c["hits"] += 1
    _save()
    stripped = ""
    if c["punish"] == "strip" or what.startswith(ALWAYS_STRIP):
        stripped = await strip(guild, member)
    ch = guild.get_channel(c.get("alert") or 0)
    if ch is None:
        return
    lines = [f"{ui.icon(*K['icon'])}  **{ui.fancy(K['card'])}**", "",
             f"{ui.icon('cz_user', '👤')}  {member.mention}  `{member.id}`",
             f"{ui.icon('cz_warn', '⚠️')}  Tried  ›  **{what}**",
             f"{ui.icon('cz_ok', '✅')}  Done  ›  {done}"]
    if stripped:
        lines.append(f"{ui.icon('cz_lock', '🔻')}  Roles taken  ›  {stripped}")
    e = discord.Embed(description="\n".join(lines), color=ui.RED, timestamp=discord.utils.utcnow())
    try:
        await ch.send(embed=ui.footer(e, f"CHILL ZONE  •  {K['cmd']}"), allowed_mentions=NO_PINGS)
    except discord.HTTPException:
        pass


async def strip(guild, member):
    member = guild.get_member(member.id) if member else None
    me = guild.me
    if member is None or me is None:
        return ""
    take = [r for r in member.roles if not r.is_default() and not r.managed and r < me.top_role
            and any(getattr(r.permissions, p, False) for p in DANGER)]
    if not take:
        return ""
    try:
        await member.remove_roles(*take, reason="CHILL ZONE restriction")
    except discord.HTTPException:
        return ""
    return ", ".join(r.name for r in take)[:300]


# ============================================================ watching =====
async def on_audit(entry):
    guild = entry.guild
    if guild is None:
        return
    uid = entry.user_id or getattr(entry.user, "id", None)
    member = guild.get_member(uid) if uid else None
    kind = who_for(guild, member)
    if kind is None:
        return
    A = discord.AuditLogAction
    act, target = entry.action, entry.target
    tid = getattr(target, "id", None)
    why = f"CHILL ZONE {KINDS[kind]['cmd']}: {member} is restricted"
    before, after = entry.changes.before, entry.changes.after
    try:
        if act == A.member_role_update:
            victim = guild.get_member(tid) if tid else None
            added = [guild.get_role(r.id) for r in (getattr(after, "roles", None) or [])]
            removed = [guild.get_role(r.id) for r in (getattr(before, "roles", None) or [])]
            ok = lambda r: r is not None and guild.me and r < guild.me.top_role and not r.managed
            if victim and rule_on(guild, kind, "give_roles") and [r for r in added if ok(r)]:
                roles = [r for r in added if ok(r)]
                await victim.remove_roles(*roles, reason=why)
                await alert(kind, guild, member, f"gave {', '.join(r.name for r in roles)[:150]} to {victim}", "role taken back")
            if victim and rule_on(guild, kind, "take_roles") and [r for r in removed if ok(r)]:
                roles = [r for r in removed if ok(r)]
                await victim.add_roles(*roles, reason=why)
                await alert(kind, guild, member, f"removed {', '.join(r.name for r in roles)[:150]} from {victim}", "role given back")
        elif act == A.role_create and rule_on(guild, kind, "create_roles"):
            role = guild.get_role(tid) if tid else None
            if role:
                await role.delete(reason=why)
                await alert(kind, guild, member, f"created role {role.name}", "role deleted")
        elif act == A.role_update and rule_on(guild, kind, "edit_roles"):
            role = guild.get_role(tid) if tid else None
            back = {k: getattr(before, k) for k in ("name", "permissions", "colour", "hoist", "mentionable")
                    if hasattr(before, k)}
            if role and back:
                await role.edit(**back, reason=why)
                await alert(kind, guild, member, f"edited role {role.name}", "changed back")
        elif act == A.role_delete and rule_on(guild, kind, "delete_roles"):
            await alert(kind, guild, member, f"deleted role {getattr(before, 'name', tid)}",
                        "their admin roles are taken · restore it from /security setup → Recovery")
        elif act == A.channel_create and rule_on(guild, kind, "create_channels"):
            ch = guild.get_channel(tid) if tid else None
            if ch:
                await ch.delete(reason=why)
                await alert(kind, guild, member, f"created channel #{ch.name}", "channel deleted")
        elif act == A.channel_update and rule_on(guild, kind, "edit_channels"):
            ch = guild.get_channel(tid) if tid else None
            back = {k: getattr(before, k) for k in ("name", "topic", "nsfw", "slowmode_delay", "user_limit", "bitrate")
                    if hasattr(before, k) and hasattr(ch, k)}
            if ch and back:
                await ch.edit(**back, reason=why)
                await alert(kind, guild, member, f"edited #{ch.name}", "changed back")
        elif act in (A.overwrite_create, A.overwrite_update, A.overwrite_delete) and rule_on(guild, kind, "edit_channels"):
            ch = guild.get_channel(tid) if tid else None
            await alert(kind, guild, member, f"changed permissions in #{getattr(ch, 'name', tid)}", "reported")
        elif act == A.channel_delete and rule_on(guild, kind, "delete_channels"):
            await alert(kind, guild, member, f"deleted channel #{getattr(before, 'name', tid)}",
                        "their admin roles are taken · restore it from /security setup → Recovery")
        elif act == A.ban and rule_on(guild, kind, "bans") and tid:
            await guild.unban(discord.Object(id=tid), reason=why)
            await alert(kind, guild, member, f"banned <@{tid}>", "unbanned")
        elif act == A.kick and rule_on(guild, kind, "kicks") and tid:
            await alert(kind, guild, member, f"kicked <@{tid}>", "Discord can't undo a kick, so their admin roles are taken")
        elif act == A.member_update and tid:
            victim = guild.get_member(tid)
            if victim and rule_on(guild, kind, "timeouts") and getattr(after, "timed_out_until", None):
                await victim.timeout(None, reason=why)
                await alert(kind, guild, member, f"timed out {victim}", "timeout removed")
            elif victim and rule_on(guild, kind, "server_mutes") and (getattr(after, "mute", None) or getattr(after, "deaf", None)):
                await victim.edit(mute=False, deafen=False, reason=why)
                await alert(kind, guild, member, f"server-muted {victim}", "unmuted")
            elif victim and rule_on(guild, kind, "nicknames") and hasattr(after, "nick") and tid != uid:
                await victim.edit(nick=getattr(before, "nick", None), reason=why)
                await alert(kind, guild, member, f"changed {victim}'s nickname", "changed back")
        elif act in (A.member_move, A.member_disconnect) and rule_on(guild, kind, "move_members"):
            await alert(kind, guild, member, "moved / disconnected members in voice", "their admin roles are taken")
        elif act == A.guild_update and rule_on(guild, kind, "edit_server"):
            back = {k: getattr(before, k) for k in ("name", "description", "verification_level", "explicit_content_filter",
                                                     "default_notifications", "afk_timeout") if hasattr(before, k)}
            if back:
                await guild.edit(**back, reason=why)
            await alert(kind, guild, member, "edited the server settings", "changed back" if back else "reported")
        elif act == A.webhook_create and rule_on(guild, kind, "webhooks"):
            for wh in await guild.webhooks():
                if wh.id == tid:
                    await wh.delete(reason=why)
            await alert(kind, guild, member, "created a webhook", "webhook deleted")
        elif act in (A.emoji_create, A.sticker_create) and rule_on(guild, kind, "emojis"):
            if act == A.emoji_create:
                emoji = guild.get_emoji(tid) if tid else None
                if emoji:
                    await emoji.delete(reason=why)
            else:
                for st in guild.stickers:
                    if st.id == tid:
                        await st.delete(reason=why)
            await alert(kind, guild, member, "added an emoji / sticker", "deleted")
        elif act in (A.emoji_delete, A.sticker_delete) and rule_on(guild, kind, "emojis"):
            await alert(kind, guild, member, "deleted an emoji / sticker", "reported")
        elif act == A.invite_create and rule_on(guild, kind, "invites"):
            code = getattr(after, "code", None)
            for inv in await guild.invites():
                if inv.code == code:
                    await inv.delete(reason=why)
            await alert(kind, guild, member, "created an invite link", "invite deleted")
        elif act in (A.message_delete, A.message_bulk_delete) and rule_on(guild, kind, "delete_messages") and tid != uid:
            await alert(kind, guild, member, "deleted messages of other members", "their admin roles are taken")
    except (discord.Forbidden, discord.HTTPException, discord.NotFound) as exc:
        print(f"[adminguard] couldn't undo in {guild.name}: {exc}")


async def on_voice(member, before, after):
    if after.channel is None or before.channel == after.channel:
        return
    kind = who_for(member.guild, member)
    if kind is None or not rule_on(member.guild, kind, "voice"):
        return
    only = cfg(member.guild.id, kind)["voice_channels"]
    if only and after.channel.id not in only:
        return
    try:
        await member.move_to(None, reason="CHILL ZONE: not allowed in voice")
    except discord.HTTPException:
        return
    c = cfg(member.guild.id, kind)
    if time.time() - c.get("_last_voice_alert", 0) > 60:
        c["_last_voice_alert"] = time.time()
        await alert(kind, member.guild, member, f"joined voice ({after.channel.name})", "disconnected")


async def on_message(message):
    if message.guild is None or message.author.bot or not isinstance(message.author, discord.Member):
        return
    kind = who_for(message.guild, message.author)
    if kind is None:
        return
    if rule_on(message.guild, kind, "everyone") and message.mention_everyone:
        try:
            await message.delete()
        except discord.HTTPException:
            pass
        return await alert(kind, message.guild, message.author, f"pinged @everyone in #{message.channel.name}", "message deleted")
    if not rule_on(message.guild, kind, "chat"):
        return
    chans = cfg(message.guild.id, kind)["chat_channels"]
    if chans and message.channel.id not in chans and getattr(message.channel, "parent_id", None) not in chans:
        return
    try:
        await message.delete()
    except discord.HTTPException:
        pass


# ================================================================ panel =====
class AdminPanel(discord.ui.LayoutView):
    def __init__(self, guild, kind="admin"):
        super().__init__(timeout=900)
        self.guild, self.kind, self.message = guild, kind, None
        self.build()

    def build(self):
        self.clear_items()
        K = KINDS[self.kind]
        c = cfg(self.guild.id, self.kind)
        on = c["on"]
        T = discord.ui.TextDisplay
        gap = lambda big=True: discord.ui.Separator(spacing=discord.SeparatorSpacing.large if big else discord.SeparatorSpacing.small)
        box = discord.ui.Container(accent_colour=ui.RED if on else ui.BLUE)
        tog = discord.ui.Button(label="ON" if on else "OFF",
                                style=discord.ButtonStyle.success if on else discord.ButtonStyle.secondary,
                                emoji=ui.emoji("cz_on" if on else "cz_off", "🟢" if on else "🔴"))
        tog.callback = self.flip
        box.add_item(discord.ui.Section(T(
            f"## {ui.icon(*K['icon'])}  {ui.fancy(K['title'])}\n"
            f"-# {ui.tiny(K['sub'])}"), accessory=tog))
        box.add_item(gap())

        # who
        box.add_item(T(f"{ui.icon('cz_lock', '🔒')}  **{ui.fancy('Restricted')}**\n"
                       f"-# {K['who']}"))
        rs = discord.ui.RoleSelect(placeholder="Restricted roles…", min_values=0, max_values=10,
                                   default_values=[discord.Object(id=r) for r in c["roles"][:10]])
        rs.callback = self.set_roles
        box.add_item(discord.ui.ActionRow(rs))
        us = discord.ui.UserSelect(placeholder="Restricted members…", min_values=0, max_values=25,
                                   default_values=[discord.Object(id=u) for u in c["users"][:25]])
        us.callback = self.set_users
        box.add_item(discord.ui.ActionRow(us))
        box.add_item(T(f"{ui.icon('cz_list', '✅')}  **{ui.fancy('Ignore')}**\n"
                       "-# These members are never restricted, even with a restricted role"))
        ig = discord.ui.UserSelect(placeholder="Ignored members…", min_values=0, max_values=25,
                                   default_values=[discord.Object(id=u) for u in c["ignore"][:25]])
        ig.callback = self.set_ignore
        box.add_item(discord.ui.ActionRow(ig))
        box.add_item(gap())

        # what
        on_rules = [r for r in RULES if r[0] in c["rules"]]
        shown = "\n".join(f"{ui.icon(i, f)}  **{label}**" for key, label, what, i, f in on_rules)
        box.add_item(T(f"{ui.icon('cz_block', '🚫')}  **{ui.fancy(f'They can not  ·  {len(on_rules)}/{len(RULES)}')}**\n"
                       + (shown or "-# Nothing ticked yet  ·  pick below")))
        rules = discord.ui.Select(placeholder="Tick what they can't do…", min_values=0, max_values=len(RULES), options=[
            discord.SelectOption(label=label, value=key, description=what[:100], emoji=ui.emoji(i, f), default=key in c["rules"])
            for key, label, what, i, f in RULES])
        rules.callback = self.set_rules
        box.add_item(discord.ui.ActionRow(rules))
        if "voice" in c["rules"]:
            box.add_item(T(f"-# {ui.icon('cz_headset', '🎧')} Voice blocked in: "
                           + ("**the channels below**" if c["voice_channels"] else "**every voice channel**  ·  pick some to limit it")))
            vs = discord.ui.ChannelSelect(placeholder="Only these voice channels (empty = all)…", min_values=0,
                                          max_values=25, channel_types=[discord.ChannelType.voice, discord.ChannelType.stage_voice],
                                          default_values=[discord.Object(id=x) for x in c["voice_channels"][:25]])
            vs.callback = self.set_voice
            box.add_item(discord.ui.ActionRow(vs))
        if "chat" in c["rules"]:
            box.add_item(T(f"-# {ui.icon('cz_bio', '💬')} Chat blocked in: "
                           + ("**the channels below**" if c["chat_channels"] else "**every channel**  ·  pick some to limit it")))
            cs = discord.ui.ChannelSelect(placeholder="Only these channels (empty = all)…", min_values=0, max_values=25,
                                          channel_types=[discord.ChannelType.text, discord.ChannelType.news],
                                          default_values=[discord.Object(id=x) for x in c["chat_channels"][:25]])
            cs.callback = self.set_chat
            box.add_item(discord.ui.ActionRow(cs))
        box.add_item(gap())

        # then
        box.add_item(T(f"{ui.icon('cz_gavel', '⚖️')}  **{ui.fancy('When they break a rule')}**"))
        pun = discord.ui.Select(placeholder="And then…", options=[
            discord.SelectOption(label=label.format(word=K["word"]), value=key, description=what, emoji=ui.emoji(i, f),
                                 default=key == c["punish"])
            for key, label, what, i, f in PUNISH])
        pun.callback = self.set_punish
        box.add_item(discord.ui.ActionRow(pun))
        al = discord.ui.ChannelSelect(placeholder="Alert channel (owner / staff only)…", min_values=0, max_values=1,
                                      channel_types=[discord.ChannelType.text],
                                      default_values=[discord.Object(id=c["alert"])] if c.get("alert") else [])
        al.callback = self.set_alert
        box.add_item(discord.ui.ActionRow(al))
        box.add_item(gap(False))
        who = len(c["users"]) + len(c["roles"])
        box.add_item(T(f"-# {who} restricted  ·  {len(c['ignore'])} ignored  ·  {c['hits']} blocked so far  ·  "
                       "my role must be above theirs"))
        self.add_item(box)

    async def interaction_check(self, inter):
        if can_open(inter, self.kind):
            return True
        await inter.response.send_message(embed=ui.error_card(DENY[self.kind]), ephemeral=True)
        return False

    async def redraw(self, inter):
        self.build()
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

    async def flip(self, inter):
        c = cfg(inter.guild.id, self.kind)
        if not c["on"] and not (c["users"] or c["roles"]):
            return await inter.response.send_message(embed=ui.error_card("Pick who is restricted first."), ephemeral=True)
        c["on"] = not c["on"]
        _save()
        await self.redraw(inter)

    async def set_users(self, inter):
        cfg(inter.guild.id, self.kind)["users"] = [int(v) for v in inter.data.get("values", []) if int(v) != inter.guild.owner_id]
        _save()
        await self.redraw(inter)

    async def set_roles(self, inter):
        cfg(inter.guild.id, self.kind)["roles"] = [int(v) for v in inter.data.get("values", [])]
        _save()
        await self.redraw(inter)

    async def set_ignore(self, inter):
        cfg(inter.guild.id, self.kind)["ignore"] = [int(v) for v in inter.data.get("values", [])]
        _save()
        await self.redraw(inter)

    async def set_voice(self, inter):
        cfg(inter.guild.id, self.kind)["voice_channels"] = [int(v) for v in inter.data.get("values", [])]
        _save()
        await self.redraw(inter)

    async def set_rules(self, inter):
        cfg(inter.guild.id, self.kind)["rules"] = list(inter.data.get("values", []))
        _save()
        await self.redraw(inter)

    async def set_chat(self, inter):
        cfg(inter.guild.id, self.kind)["chat_channels"] = [int(v) for v in inter.data.get("values", [])]
        _save()
        await self.redraw(inter)

    async def set_punish(self, inter):
        cfg(inter.guild.id, self.kind)["punish"] = inter.data.get("values", ["undo"])[0]
        _save()
        await self.redraw(inter)

    async def set_alert(self, inter):
        values = inter.data.get("values", [])
        cfg(inter.guild.id, self.kind)["alert"] = int(values[0]) if values else None
        _save()
        await self.redraw(inter)


DENY = {"admin": "Only the server owner can change admin restrictions.",
        "staff": "Only the server owner, or an admin who is not restricted, can change staff restrictions."}


def can_open(inter, kind):
    user, guild = inter.user, inter.guild
    if user.id == guild.owner_id:
        return True
    if kind == "staff":
        return getattr(user.guild_permissions, "administrator", False) and not restricted(guild, user, "admin")
    return False


async def open_panel(inter, kind):
    if not can_open(inter, kind):
        return await inter.response.send_message(embed=ui.error_card(DENY[kind]), ephemeral=True)
    panel = AdminPanel(inter.guild, kind)
    await inter.response.send_message(view=panel, ephemeral=True, allowed_mentions=NO_PINGS)
    panel.message = await inter.original_response()


admin_g = app_commands.Group(name="admin", description="Owner only: limit what your admins can do",
                             guild_only=True, default_permissions=discord.Permissions(administrator=True))
staff_g = app_commands.Group(name="staff", description="Limit what your moderators and staff can do",
                             guild_only=True, default_permissions=discord.Permissions(administrator=True))


@admin_g.command(name="setup", description="Owner only: limit what your admins can do (roles, channels, bans, voice, chat)")
async def admin_setup(inter: discord.Interaction):
    await open_panel(inter, "admin")


@staff_g.command(name="setup", description="Limit what your mods / staff can do: undo their actions, take their roles")
async def staff_setup(inter: discord.Interaction):
    await open_panel(inter, "staff")


def setup_adminguard(bot):
    global _bot
    if getattr(bot, "_chill_adminguard", False):
        return
    bot._chill_adminguard = True
    _bot = bot
    ui.bind(bot)
    _load()
    bot.tree.add_command(admin_g)
    bot.tree.add_command(staff_g)
    bot.add_listener(on_audit, "on_audit_log_entry_create")
    bot.add_listener(on_voice, "on_voice_state_update")
    bot.add_listener(on_message, "on_message")
    print("👑 CHILL ZONE Admin + Staff Restrictions loaded.")
