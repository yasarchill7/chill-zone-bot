"""CHILL ZONE Extras: giveaways, modmail, a friendly error card for every command, and daily data backups.

bot.py loads it with:
    import extras
    extras.setup_extras(bot)

/giveaway   -> start a giveaway (prize, time, winners). Members press Join. Admins: End now / Reroll.
/modmail    -> members DM the bot, staff answer in a private thread (Manage Server sets it up)
Every slash command error now shows a neat card instead of "The application did not respond",
and the full error goes to errors.log. Every 24 hours all the bot's .json/.db data is zipped into
data_backups/ (the newest 7 are kept). Settings live in extras.json.
"""
import asyncio
import glob
import json
import os
import random
import time
import traceback
import zipfile
from datetime import datetime

import discord
from discord import app_commands

import cz_ui as ui

DATA_FILE = "extras.json"
ERROR_LOG = "errors.log"
BACKUP_DIR = "data_backups"
NO_PINGS = discord.AllowedMentions.none()
GOLD = discord.Colour.from_rgb(255, 190, 40)

_bot = None
data = {"giveaways": {}, "modmail": {}, "open": {}, "next_gw": 1, "last_backup": 0}
_picking = set()


def _load():
    global data
    try:
        with open(DATA_FILE, encoding="utf-8") as f:
            loaded = json.load(f)
        data.update(loaded)
    except (OSError, ValueError):
        pass


def _save():
    tmp = DATA_FILE + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        os.replace(tmp, DATA_FILE)
    except OSError as exc:
        print(f"[extras] couldn't save: {exc}")


def can_admin(member):
    p = getattr(member, "guild_permissions", None)
    return member.id == member.guild.owner_id or bool(p and (p.manage_guild or p.administrator))


async def fail(inter, text):
    kwargs = {"embed": ui.error_card(text), "ephemeral": True}
    try:
        if inter.response.is_done():
            await inter.followup.send(**kwargs)
        else:
            await inter.response.send_message(**kwargs)
    except discord.HTTPException:
        pass


def parse_time(text):
    import re
    text = (text or "").strip().lower().replace(" ", "")
    if text.isdigit():
        return int(text) * 60
    total = 0
    for amount, unit in re.findall(r"(\d+)(w|d|h|m|s)", text):
        total += int(amount) * {"w": 604800, "d": 86400, "h": 3600, "m": 60, "s": 1}[unit]
    return total or None


# ============================================================== GIVEAWAYS ====
def gw_embed(gw, ended=False):
    entries = len(gw["entries"])
    lines = [f"{ui.icon('cz_spark', '🎉')}  **{ui.fancy('GIVEAWAY')}**", "", f"## {gw['prize'][:200]}", ""]
    if gw.get("note"):
        lines += [gw["note"][:500], ""]
    if ended:
        winners = gw.get("winners") or []
        lines += [f"{ui.icon('cz_crown', '🏆')}  Winner{'s' if len(winners) != 1 else ''}  ›  "
                  + (" ".join(f"<@{w}>" for w in winners) or "nobody joined 😢"),
                  f"{ui.icon('cz_people', '👥')}  `{entries}` joined  ·  ended <t:{int(gw['end'])}:R>"]
    else:
        lines += [f"{ui.icon('cz_timer', '⏰')}  Ends  ›  <t:{int(gw['end'])}:R>  ·  <t:{int(gw['end'])}:f>",
                  f"{ui.icon('cz_crown', '🏆')}  Winners  ›  `{gw['count']}`",
                  f"{ui.icon('cz_user', '👤')}  Hosted by  ›  <@{gw['host']}>"]
        if gw.get("role"):
            lines.append(f"{ui.icon('cz_lock', '🔐')}  Only for  ›  <@&{gw['role']}>")
    e = discord.Embed(description="\n".join(lines), color=ui.RED if ended else GOLD)
    return ui.footer(e, "CHILL ZONE  •  Giveaway" + ("  ·  ended" if ended else "  ·  press Join"))


def gw_view(gid, gw, ended=False):
    v = discord.ui.View(timeout=None)
    if ended:
        v.add_item(GiveawayButton("reroll", gid))
    else:
        v.add_item(GiveawayButton("join", gid, len(gw["entries"])))
        v.add_item(GiveawayButton("end", gid))
    return v


class GiveawayButton(discord.ui.DynamicItem[discord.ui.Button],
                     template=r"cz:gw:(?P<a>join|end|reroll):(?P<id>[0-9]+)"):
    def __init__(self, action, gid, entries=0):
        label = {"join": f"Join  ·  {entries}", "end": "End now", "reroll": "Reroll"}[action]
        style = {"join": discord.ButtonStyle.success, "end": discord.ButtonStyle.secondary,
                 "reroll": discord.ButtonStyle.secondary}[action]
        emoji = {"join": "🎉", "end": ui.emoji("cz_stop", "⏹️"), "reroll": ui.emoji("cz_reset", "🔄")}[action]
        super().__init__(discord.ui.Button(label=label, style=style, emoji=emoji, custom_id=f"cz:gw:{action}:{gid}"))
        self.action, self.gid = action, int(gid)

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["a"], int(match["id"]))

    async def callback(self, inter):
        gw = data["giveaways"].get(str(self.gid))
        if gw is None:
            return await fail(inter, "This giveaway is gone.")
        if self.action == "join":
            if gw.get("ended"):
                return await fail(inter, "This giveaway has ended.")
            if gw.get("role") and gw["role"] not in {r.id for r in inter.user.roles}:
                return await fail(inter, f"Only members with <@&{gw['role']}> can join.")
            uid = inter.user.id
            if uid in gw["entries"]:
                gw["entries"].remove(uid)
                text = "You left the giveaway."
            else:
                gw["entries"].append(uid)
                text = "You're in! Good luck 🍀"
            _save()
            await inter.response.edit_message(embed=gw_embed(gw), view=gw_view(self.gid, gw))
            await inter.followup.send(embed=discord.Embed(description=f"🎉  {text}", color=GOLD), ephemeral=True)
            return
        if not can_admin(inter.user) and inter.user.id != gw["host"]:
            return await fail(inter, "Only the host or an admin can do that.")
        if self.action == "end":
            await inter.response.defer()
            await end_giveaway(self.gid)
        else:
            pool = [u for u in gw["entries"] if u not in (gw.get("winners") or [])] or gw["entries"]
            if not pool:
                return await fail(inter, "Nobody joined, so there's nobody to pick.")
            new = random.choice(pool)
            gw.setdefault("winners", []).append(new)
            _save()
            await inter.response.edit_message(embed=gw_embed(gw, ended=True), view=gw_view(self.gid, gw, ended=True))
            await inter.channel.send(f"🔄 New winner: <@{new}>! Congratulations on **{gw['prize'][:100]}** 🎉",
                                     allowed_mentions=discord.AllowedMentions(users=[discord.Object(id=new)]))


async def end_giveaway(gid):
    gw = data["giveaways"].get(str(gid))
    if gw is None or gw.get("ended") or gid in _picking:
        return
    _picking.add(gid)
    try:
        gw["ended"] = True
        gw["end"] = min(gw["end"], time.time())
        guild = _bot.get_guild(gw["guild"])
        alive = [u for u in gw["entries"] if guild is None or guild.get_member(u)]
        gw["winners"] = random.sample(alive, min(gw["count"], len(alive))) if alive else []
        _save()
        channel = _bot.get_channel(gw["channel"])
        if channel is None:
            return
        try:
            msg = await channel.fetch_message(gw["message"])
            await msg.edit(embed=gw_embed(gw, ended=True), view=gw_view(gid, gw, ended=True))
        except discord.HTTPException:
            msg = None
        if gw["winners"]:
            text = (f"🎉 Congratulations {' '.join(f'<@{w}>' for w in gw['winners'])}! "
                    f"You won **{gw['prize'][:150]}**")
            await channel.send(text, reference=msg, mention_author=False,
                               allowed_mentions=discord.AllowedMentions(users=[discord.Object(id=w) for w in gw["winners"]]))
        else:
            await channel.send(f"😢 Nobody joined the giveaway for **{gw['prize'][:150]}**.", reference=msg,
                               mention_author=False)
    except discord.HTTPException as exc:
        print(f"[extras] giveaway end failed: {exc}")
    finally:
        _picking.discard(gid)


class GiveawayModal(discord.ui.Modal):
    def __init__(self, channel, role):
        super().__init__(title="Start a giveaway", timeout=900)
        self.channel, self.role = channel, role
        self.prize = discord.ui.TextInput(max_length=200, placeholder="Discord Nitro 1 month")
        self.time = discord.ui.TextInput(max_length=20, placeholder="1d  ·  12h  ·  30m")
        self.count = discord.ui.TextInput(max_length=2, default="1")
        self.note = discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=500, required=False,
                                         placeholder="Optional: rules or a short note")
        self.add_item(discord.ui.Label(text="Prize", component=self.prize))
        self.add_item(discord.ui.Label(text="How long", description="Like 30m, 12h, 1d, 1d 6h  (1 minute to 30 days)",
                                       component=self.time))
        self.add_item(discord.ui.Label(text="Winners", description="1 to 20", component=self.count))
        self.add_item(discord.ui.Label(text="Note", component=self.note))

    async def on_submit(self, inter):
        seconds = parse_time(self.time.value)
        try:
            count = ui.parse_int(self.count.value, 1, 20, "Winners")
        except ValueError as exc:
            return await fail(inter, str(exc))
        if not seconds or not 60 <= seconds <= 30 * 86400:
            return await fail(inter, "Time must be between 1 minute and 30 days, like 1d or 12h.")
        gid = data["next_gw"]
        data["next_gw"] += 1
        gw = {"guild": inter.guild.id, "channel": self.channel.id, "message": None, "prize": self.prize.value.strip(),
              "note": (self.note.value or "").strip(), "count": count, "end": time.time() + seconds,
              "host": inter.user.id, "entries": [], "role": self.role.id if self.role else None, "ended": False}
        try:
            msg = await self.channel.send(embed=gw_embed(gw), view=gw_view(gid, gw), allowed_mentions=NO_PINGS)
        except discord.HTTPException as exc:
            return await fail(inter, f"I can't post in {self.channel.mention}: {exc}")
        gw["message"] = msg.id
        data["giveaways"][str(gid)] = gw
        _save()
        await inter.response.send_message(embed=ui.done_card("cz_spark", "🎉", "Giveaway Started", [
            f"{ui.icon('cz_ok', '✅')}  {msg.jump_url}", f"-# Ends <t:{int(gw['end'])}:R>"], inter.user, ui.GREEN,
            "CHILL ZONE  •  Giveaway"), ephemeral=True)


@app_commands.command(name="giveaway", description="Start a giveaway: prize, time and winners, members press Join")
@app_commands.describe(channel="Where to post it (default: here)", only_role="Only members with this role can join")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def giveaway_cmd(inter: discord.Interaction, channel: discord.TextChannel = None, only_role: discord.Role = None):
    if not can_admin(inter.user):
        return await fail(inter, "You need Manage Server to start a giveaway.")
    await inter.response.send_modal(GiveawayModal(channel or inter.channel, only_role))


# ================================================================ MODMAIL ====
def mm_cfg(guild_id):
    c = data["modmail"].setdefault(str(guild_id), {})
    c.setdefault("on", False)
    c.setdefault("channel", None)
    c.setdefault("role", None)
    return c


def mm_guilds(user):
    out = []
    for g in _bot.guilds:
        c = data["modmail"].get(str(g.id))
        if c and c.get("on") and g.get_channel(c.get("channel") or 0) and g.get_member(user.id):
            out.append(g)
    return out


class CloseModmail(discord.ui.DynamicItem[discord.ui.Button], template=r"cz:mm:close:(?P<u>[0-9]+)"):
    def __init__(self, user_id):
        super().__init__(discord.ui.Button(label="Close", style=discord.ButtonStyle.danger,
                                           emoji=ui.emoji("cz_lock", "🔒"), custom_id=f"cz:mm:close:{user_id}"))
        self.user_id = int(user_id)

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["u"]))

    async def callback(self, inter):
        await inter.response.send_message(embed=ui.done_card("cz_lock", "🔒", "Modmail Closed", [
            f"-# <@{self.user_id}> was told"], inter.user, ui.RED, "CHILL ZONE  •  Modmail"))
        await close_modmail(self.user_id, inter.user)


async def close_modmail(user_id, by):
    info = data["open"].pop(str(user_id), None)
    _save()
    if info is None:
        return
    user = _bot.get_user(user_id)
    guild = _bot.get_guild(info["guild"])
    if user is not None:
        try:
            await user.send(embed=ui.footer(discord.Embed(description=
                f"{ui.icon('cz_lock', '🔒')}  **{ui.fancy('Conversation Closed')}**\n"
                f"The staff of **{guild.name if guild else 'the server'}** closed this chat.\n"
                "-# Send a new message any time to open another one", color=ui.RED), "CHILL ZONE  •  Modmail"))
        except discord.HTTPException:
            pass
    thread = _bot.get_channel(info.get("thread") or 0)
    if isinstance(thread, discord.Thread):
        try:
            await thread.edit(archived=True, locked=True, reason=f"Modmail closed by {by}")
        except discord.HTTPException:
            pass


async def open_thread(guild, user):
    c = mm_cfg(guild.id)
    channel = guild.get_channel(c["channel"])
    member = guild.get_member(user.id)
    e = discord.Embed(description=f"{ui.icon('cz_mail', '📨')}  **{ui.fancy('New Modmail')}**\n\n"
                                  f"{ui.icon('cz_user', '👤')}  {user.mention}  `{user.id}`\n"
                                  f"{ui.icon('cz_timer', '🕒')}  Account made <t:{int(user.created_at.timestamp())}:R>"
                                  + (f"  ·  joined <t:{int(member.joined_at.timestamp())}:R>" if member and member.joined_at else "")
                                  + "\n\n-# Type in this thread to answer  ·  start a message with `//` for a staff-only note",
                      color=ui.BLUE)
    e.set_thumbnail(url=user.display_avatar.url)
    view = discord.ui.View(timeout=None)
    view.add_item(CloseModmail(user.id))
    role = guild.get_role(c.get("role") or 0)
    start = await channel.send(content=role.mention if role else None, embed=ui.footer(e, "CHILL ZONE  •  Modmail"),
                               view=view, allowed_mentions=discord.AllowedMentions(roles=[role] if role else []))
    thread = await start.create_thread(name=f"📨 {user.name}"[:90], auto_archive_duration=1440)
    data["open"][str(user.id)] = {"guild": guild.id, "thread": thread.id, "since": time.time()}
    _save()
    return thread


class PickServer(discord.ui.View):
    def __init__(self, user, guilds, message):
        super().__init__(timeout=180)
        self.message = message
        sel = discord.ui.Select(placeholder="Which server do you want to talk to?", options=[
            discord.SelectOption(label=g.name[:100], value=str(g.id)) for g in guilds[:25]])

        async def chosen(inter):
            guild = _bot.get_guild(int(sel.values[0]))
            if guild is None:
                return
            await inter.response.edit_message(content=f"📨 Sending to **{guild.name}**…", view=None, embed=None)
            await relay_in(guild, user, self.message)
        sel.callback = chosen
        self.add_item(sel)


async def relay_in(guild, user, message):
    info = data["open"].get(str(user.id))
    thread = _bot.get_channel(info["thread"]) if info and info.get("guild") == guild.id else None
    new = False
    try:
        if not isinstance(thread, discord.Thread) or thread.locked:
            thread = await open_thread(guild, user)
            new = True
        elif thread.archived:
            await thread.edit(archived=False)
        e = discord.Embed(description=(message.content or "")[:4000] or "-# (no text)", color=ui.BLUE,
                          timestamp=message.created_at)
        e.set_author(name=user.display_name, icon_url=user.display_avatar.url)
        files = [await a.to_file() for a in message.attachments[:5] if a.size < 8_000_000]
        await thread.send(embed=e, files=files, allowed_mentions=NO_PINGS)
        await message.add_reaction("✅")
        if new:
            await user.send(embed=ui.footer(discord.Embed(description=
                f"{ui.icon('cz_mail', '📨')}  **{ui.fancy('Message Sent')}**\n"
                f"The staff of **{guild.name}** got your message and will answer here.\n"
                "-# Everything you send in this DM goes to them", color=ui.GREEN), "CHILL ZONE  •  Modmail"))
    except discord.HTTPException as exc:
        print(f"[extras] modmail relay failed: {exc}")
        try:
            await message.add_reaction("❌")
        except discord.HTTPException:
            pass


async def on_dm(message):
    if message.author.bot:
        return
    if message.guild is None:
        user = message.author
        info = data["open"].get(str(user.id))
        guild = _bot.get_guild(info["guild"]) if info else None
        if guild is not None and mm_cfg(guild.id).get("on"):
            return await relay_in(guild, user, message)
        guilds = mm_guilds(user)
        if not guilds:
            return
        if len(guilds) == 1:
            return await relay_in(guilds[0], user, message)
        await message.channel.send("📨 You're in more than one server with modmail. Pick one:",
                                   view=PickServer(user, guilds, message))
        return
    # staff answering inside a modmail thread
    if not isinstance(message.channel, discord.Thread):
        return
    uid = next((int(u) for u, i in data["open"].items() if i.get("thread") == message.channel.id), None)
    if uid is None or (message.content or "").startswith("//"):
        return
    user = _bot.get_user(uid)
    if user is None:
        try:
            user = await _bot.fetch_user(uid)
        except discord.HTTPException:
            return
    e = discord.Embed(description=(message.content or "")[:4000] or "-# (attachment)", color=ui.GREEN,
                      timestamp=message.created_at)
    e.set_author(name=f"Staff  ·  {message.guild.name}", icon_url=message.guild.icon.url if message.guild.icon else None)
    try:
        files = [await a.to_file() for a in message.attachments[:5] if a.size < 8_000_000]
        await user.send(embed=e, files=files)
        await message.add_reaction("✅")
    except discord.HTTPException:
        try:
            await message.add_reaction("❌")
            await message.channel.send("-# ❌ I couldn't DM them (their DMs are closed or they left).")
        except discord.HTTPException:
            pass


class ModmailPanel(discord.ui.LayoutView):
    def __init__(self, guild):
        super().__init__(timeout=900)
        self.guild, self.message = guild, None
        self.build()

    def build(self):
        self.clear_items()
        c = mm_cfg(self.guild.id)
        on = c["on"]
        box = discord.ui.Container(accent_colour=ui.BLUE)
        b = discord.ui.Button(label="ON" if on else "OFF",
                              style=discord.ButtonStyle.success if on else discord.ButtonStyle.secondary,
                              emoji=ui.emoji("cz_on" if on else "cz_off", "🟢" if on else "🔴"))
        b.callback = self.flip
        box.add_item(discord.ui.Section(discord.ui.TextDisplay(
            f"## {ui.icon('cz_mail', '📨')}  {ui.fancy('MODMAIL')}\n-# {ui.tiny('members dm me, staff reply in a thread')}"),
            accessory=b))
        box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.large))
        box.add_item(discord.ui.TextDisplay(f"{ui.icon('cz_hash', '#️⃣')}  **{ui.fancy('Staff channel')}**\n"
                                            "Each conversation opens a thread here"))
        ch = discord.ui.ChannelSelect(placeholder="Pick the staff channel…", min_values=0, max_values=1,
                                      channel_types=[discord.ChannelType.text],
                                      default_values=[discord.Object(id=c["channel"])] if c.get("channel") else [])
        ch.callback = self.setter("channel")
        box.add_item(discord.ui.ActionRow(ch))
        box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.large))
        box.add_item(discord.ui.TextDisplay(f"{ui.icon('cz_mention', '🔔')}  **{ui.fancy('Ping role')}**\n"
                                            "Pinged when a new one starts  ·  optional"))
        rs = discord.ui.RoleSelect(placeholder="Pick a role to ping…", min_values=0, max_values=1,
                                   default_values=[discord.Object(id=c["role"])] if c.get("role") else [])
        rs.callback = self.setter("role")
        box.add_item(discord.ui.ActionRow(rs))
        open_now = sum(1 for i in data["open"].values() if i.get("guild") == self.guild.id)
        box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.large))
        box.add_item(discord.ui.TextDisplay(
            f"{ui.icon('cz_mail', '📨')}  **Open now**  ›  `{open_now}`\n"
            f"{ui.icon('cz_pencil', '✏️')}  **Staff note**  ›  start a message with `//note`\n"
            f"{ui.icon('cz_lock', '🔒')}  **Close**  ›  button on the first message"))
        self.add_item(box)
        return self

    async def interaction_check(self, inter):
        if ui.config_locked(inter):
            await inter.response.send_message(embed=ui.error_card(ui.LOCKED_TEXT), ephemeral=True)
            return False
        if can_admin(inter.user):
            return True
        await fail(inter, "You need Manage Server to set up modmail.")
        return False

    async def redraw(self, inter):
        self.build()
        await inter.response.edit_message(view=self, allowed_mentions=NO_PINGS)

    async def flip(self, inter):
        c = mm_cfg(inter.guild.id)
        if not c["on"] and not inter.guild.get_channel(c.get("channel") or 0):
            return await fail(inter, "Pick the staff channel first.")
        c["on"] = not c["on"]
        _save()
        await self.redraw(inter)

    def setter(self, key):
        async def callback(inter):
            values = inter.data.get("values", [])
            mm_cfg(inter.guild.id)[key] = int(values[0]) if values else None
            _save()
            await self.redraw(inter)
        return callback


@app_commands.command(name="modmail", description="Set up modmail: members DM the bot, staff answer in a thread")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def modmail_cmd(inter: discord.Interaction):
    if ui.config_locked(inter):
        return await inter.response.send_message(embed=ui.error_card(ui.LOCKED_TEXT), ephemeral=True)
    if not can_admin(inter.user):
        return await fail(inter, "You need Manage Server to set up modmail.")
    panel = ModmailPanel(inter.guild)
    await inter.response.send_message(view=panel, allowed_mentions=NO_PINGS)
    panel.message = await inter.original_response()


# ========================================================= ERROR HANDLER =====
FRIENDLY = [
    (app_commands.MissingPermissions, "You don't have permission to use this command."),
    (app_commands.BotMissingPermissions, "I'm missing a permission for this. Ask an admin to check my role."),
    (app_commands.NoPrivateMessage, "Use this command inside a server."),
    (app_commands.CommandOnCooldown, "Slow down a little, try again in a few seconds."),
    (app_commands.CheckFailure, "You can't use this command here."),
]


async def on_tree_error(inter, error):
    original = getattr(error, "original", error)
    for kind, text in FRIENDLY:
        if isinstance(error, kind):
            return await fail(inter, text)
    if isinstance(original, discord.Forbidden):
        return await fail(inter, "Discord didn't let me do that. My role may be too low, or I'm missing a permission.")
    if isinstance(original, discord.NotFound) and getattr(original, "code", 0) == 10062:
        return                                             # the interaction expired (bot was slow), nothing to answer
    name = getattr(inter.command, "qualified_name", "?")
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        with open(ERROR_LOG, "a", encoding="utf-8") as f:
            f.write(f"\n[{stamp}] /{name} by {inter.user} in {getattr(inter.guild, 'name', 'DM')}\n")
            f.write("".join(traceback.format_exception(type(original), original, original.__traceback__)))
    except OSError:
        pass
    print(f"[error] /{name}: {type(original).__name__}: {original}")
    await fail(inter, f"Something went wrong with /{name}. It's saved in errors.log so it can be fixed.")


# ========================================================== DATA BACKUPS =====
SKIP = (".env", ".cache", "token")


def backup_data():
    os.makedirs(BACKUP_DIR, exist_ok=True)
    name = os.path.join(BACKUP_DIR, f"data_{datetime.now():%Y-%m-%d_%H%M}.zip")
    files = [f for f in glob.glob("*.json") + glob.glob("*.db") if not any(s in f.lower() for s in SKIP)]
    with zipfile.ZipFile(name, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            try:
                z.write(f)
            except OSError:
                pass
    old = sorted(glob.glob(os.path.join(BACKUP_DIR, "data_*.zip")))[:-7]
    for f in old:
        try:
            os.remove(f)
        except OSError:
            pass
    return name, len(files)


async def extras_loop():
    await _bot.wait_until_ready()
    while not _bot.is_closed():
        now = time.time()
        for gid, gw in list(data["giveaways"].items()):
            if not gw.get("ended") and gw["end"] <= now:
                await end_giveaway(int(gid))
            elif gw.get("ended") and now - gw["end"] > 30 * 86400:       # forget giveaways older than 30 days
                data["giveaways"].pop(gid, None)
                _save()
        if now - data.get("last_backup", 0) >= 24 * 3600:
            try:
                name, n = await asyncio.to_thread(backup_data)
                data["last_backup"] = now
                _save()
                print(f"[extras] data backup saved: {name} ({n} files)")
            except Exception as exc:
                print(f"[extras] data backup failed: {exc}")
        await asyncio.sleep(15)


def setup_extras(bot):
    global _bot
    if getattr(bot, "_chill_extras", False):
        return
    bot._chill_extras = True
    _bot = bot
    ui.bind(bot)
    _load()
    bot.tree.add_command(giveaway_cmd)
    bot.tree.add_command(modmail_cmd)
    bot.tree.on_error = on_tree_error
    bot.add_dynamic_items(GiveawayButton, CloseModmail)
    bot.add_listener(on_dm, "on_message")
    started = {"done": False}

    async def ready():
        if not started["done"]:
            started["done"] = True
            asyncio.create_task(extras_loop())
    bot.add_listener(ready, "on_ready")
    print("🎁 CHILL ZONE Extras loaded (giveaways, modmail, error cards, data backups).")
