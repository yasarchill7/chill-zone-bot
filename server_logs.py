"""CHILL ZONE server logs, set up with /logs setup.

Seven log channels (member, message, voice, role, channel, server, mod) with
"who did it" taken from the audit log, invite tracking and reaction logs.
Every server has its own settings in server_logs.json.
"""
import asyncio
import io
import json
import os
import time
from collections import OrderedDict
from typing import Literal, Optional

import discord
from discord import app_commands

import cz_ui as ui

BASE_DIR = os.environ.get("DATA_DIR") or os.path.dirname(os.path.abspath(__file__))   # host: the data volume
CFG_PATH = os.path.join(BASE_DIR, "server_logs.json")

# key -> neon emoji, fallback, name, subtitle, channel name, channel emoji
CATEGORIES = OrderedDict([
    ("member",  ("cz_people",  "👥", "Member logs",  "Joins, leaves, nicknames, avatars and boosts", "member-logs", "👥")),
    ("message", ("cz_bio",     "💬", "Message logs", "Deleted, edited and purged messages, reactions", "message-logs", "💬")),
    ("voice",   ("cz_speaker", "🔊", "Voice logs",   "Joins, leaves, moves, disconnects, mutes, camera", "voice-logs", "🔊")),
    ("role",    ("cz_name",    "🏷️", "Role logs",    "Roles created, changed, given and taken", "role-logs", "🏷️")),
    ("channel", ("cz_hash",    "#️⃣", "Channel logs", "Channels, threads and permissions", "channel-logs", "📺")),
    ("server",  ("cz_server",  "🖥️", "Server logs",  "Server settings, emojis, invites, webhooks, bots", "server-logs", "🖥️")),
    ("mod",     ("cz_gavel",   "🔨", "Mod logs",     "Bans, unbans, kicks and timeouts, even manual ones", "mod-logs", "⚙️")),
])

# event -> category, label, subtitle
EVENTS = OrderedDict([
    ("member_join",      ("member",  "Member joined",      "Account age, invite used, member count")),
    ("member_leave",     ("member",  "Member left",        "How long they stayed and their roles")),
    ("member_nick",      ("member",  "Nickname changed",   "Old and new nickname, and who changed it")),
    ("member_avatar",    ("member",  "Server avatar",      "When a member changes their server avatar")),
    ("member_boost",     ("member",  "Server boost",       "Started or stopped boosting")),
    ("msg_delete",       ("message", "Message deleted",    "Content, files and who deleted it")),
    ("msg_edit",         ("message", "Message edited",     "Before and after")),
    ("msg_bulk",         ("message", "Messages purged",    "Count, who purged and a transcript file")),
    ("reaction_add",     ("message", "Reaction added",     "Who reacted with which emoji")),
    ("reaction_remove",  ("message", "Reaction removed",   "Who removed which reaction")),
    ("voice_join",       ("voice",   "Joined voice",       "Channel and who else is there")),
    ("voice_leave",      ("voice",   "Left voice",         "How long they stayed")),
    ("voice_move",       ("voice",   "Switched / moved",   "From → to, and who moved them")),
    ("voice_disconnect", ("voice",   "Disconnected",       "Kicked out of voice by a moderator")),
    ("voice_mute",       ("voice",   "Server mute / deafen", "Muted or deafened by a moderator")),
    ("voice_stream",     ("voice",   "Camera / Go Live",   "Camera or screen share on and off")),
    ("role_create",      ("role",    "Role created",       "Name, colour and who made it")),
    ("role_delete",      ("role",    "Role deleted",       "Which role and who deleted it")),
    ("role_update",      ("role",    "Role changed",       "Name, colour and permission changes")),
    ("role_member",      ("role",    "Role given / taken", "Roles added to or removed from a member")),
    ("channel_create",   ("channel", "Channel created",    "Name, type, category and who made it")),
    ("channel_delete",   ("channel", "Channel deleted",    "Which channel and who deleted it")),
    ("channel_update",   ("channel", "Channel changed",    "Name, topic, slowmode, limits")),
    ("channel_perms",    ("channel", "Permissions changed", "Allowed and denied permissions, before → after")),
    ("thread",           ("channel", "Threads",            "Threads created, changed and deleted")),
    ("server_update",    ("server",  "Server settings",    "Name, icon, banner, verification and more")),
    ("server_emoji",     ("server",  "Emojis & stickers",  "Added, renamed and removed")),
    ("server_invite",    ("server",  "Invites",            "Invite links created and deleted")),
    ("server_webhook",   ("server",  "Webhooks",           "Webhooks created, changed and deleted")),
    ("server_bot",       ("server",  "Bots added",         "Which bot and who added it")),
    ("mod_ban",          ("mod",     "Ban",                "Who was banned, by whom and why")),
    ("mod_unban",        ("mod",     "Unban",              "Who was unbanned and by whom")),
    ("mod_kick",         ("mod",     "Kick",               "Who was kicked, by whom and why")),
    ("mod_timeout",      ("mod",     "Timeout",            "Timeouts given and removed, with length")),
])

GREEN = discord.Color.from_rgb(57, 220, 120)
RED = discord.Color.from_rgb(235, 60, 80)
ORANGE = discord.Color.from_rgb(255, 150, 40)
BLUE = discord.Color.from_rgb(64, 140, 255)
PURPLE = discord.Color.from_rgb(170, 90, 255)
PINK = discord.Color.from_rgb(255, 115, 250)
NO_PINGS = discord.AllowedMentions.none()
A = discord.AuditLogAction


def fresh_cfg():
    return {"enabled": True, "channels": {}, "events": {e: True for e in EVENTS},
            "ignore_channels": [], "ignore_users": [], "ignore_bots": True}


# ---------------------------------------------------------------- formatting
def ts(dt, style="F"):
    return f"<t:{int(dt.timestamp())}:{style}>" if dt else "—"


def human(seconds):
    seconds = int(max(0, seconds))
    parts = []
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60), ("s", 1)):
        if seconds >= size or (unit == "s" and not parts):
            parts.append(f"{seconds // size}{unit}")
            seconds %= size
    return " ".join(parts[:2])


def cut(text, limit=1000):
    text = str(text or "")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def pretty(name):
    return str(name).replace("_", " ").title().replace("Tts", "TTS").replace("Vad", "VAD")


def perm_names(perms):
    return [pretty(name) for name, value in perms if value]


def show(value):
    """Readable value for an audit-log change."""
    if value is None:
        return "`none`"
    if isinstance(value, bool):
        return "`Yes`" if value else "`No`"
    if isinstance(value, discord.Colour):
        return f"`{value}`"
    if isinstance(value, discord.Asset):
        return f"[view]({value.url})"
    if isinstance(value, (discord.abc.GuildChannel, discord.Role, discord.Member, discord.User)):
        return value.mention
    if isinstance(value, discord.Object):
        return f"`{value.id}`"
    if isinstance(value, (list, tuple)):
        return ", ".join(show(v) for v in value) or "`none`"
    if hasattr(value, "name") and hasattr(value, "value") and not isinstance(value, (int, str)):
        return f"`{pretty(value.name)}`"
    if isinstance(value, int) and not isinstance(value, bool):
        return f"`{value}`"
    return f"`{cut(value, 300)}`"


SKIP_CHANGES = {"position", "id", "type", "flags", "available_tags", "applied_tags", "icon_hash",
                "permissions", "allow", "deny", "overwrites", "unicode_emoji"}


def change_lines(entry):
    """'Name: old → new' lines for an audit-log entry, permissions shown as added / removed."""
    lines = []
    before, after = entry.changes.before, entry.changes.after
    for attr, new in after:
        if attr in SKIP_CHANGES:
            continue
        old = getattr(before, attr, None)
        if old == new:
            continue
        lines.append(f"**{pretty(attr)}**:  {show(old)}  ➜  {show(new)}")
    for attr, old in before:
        if attr in SKIP_CHANGES or hasattr(after, attr) and getattr(after, attr, None) is not None:
            continue
        if any(a == attr for a, _ in after):
            continue
        lines.append(f"**{pretty(attr)}**:  {show(old)}  ➜  `none`")
    old_p, new_p = getattr(before, "permissions", None), getattr(after, "permissions", None)
    if isinstance(old_p, discord.Permissions) and isinstance(new_p, discord.Permissions) and old_p != new_p:
        added = [pretty(n) for n, v in new_p if v and not getattr(old_p, n)]
        removed = [pretty(n) for n, v in old_p if v and not getattr(new_p, n)]
        if added:
            lines.append(f"{ui.icon('cz_ok', '✅')} **Permissions added**\n" + cut(", ".join(added), 900))
        if removed:
            lines.append(f"{ui.icon('cz_error', '❌')} **Permissions removed**\n" + cut(", ".join(removed), 900))
    return lines


def overwrite_lines(entry):
    """Allowed / denied permission changes for a channel permission overwrite."""
    b, a = entry.changes.before, entry.changes.after
    old_allow = getattr(b, "allow", None) or discord.Permissions.none()
    old_deny = getattr(b, "deny", None) or discord.Permissions.none()
    new_allow = getattr(a, "allow", None) or discord.Permissions.none()
    new_deny = getattr(a, "deny", None) or discord.Permissions.none()
    groups = []
    allowed = [pretty(n) for n, v in new_allow if v and not getattr(old_allow, n)]
    denied = [pretty(n) for n, v in new_deny if v and not getattr(old_deny, n)]
    neutral = [pretty(n) for n, v in (old_allow | old_deny) if v and not getattr(new_allow | new_deny, n)]
    if allowed:
        groups.append(f"{ui.icon('cz_ok', '✅')} **Allowed**\n" + cut(", ".join(allowed), 900))
    if denied:
        groups.append(f"{ui.icon('cz_error', '❌')} **Denied**\n" + cut(", ".join(denied), 900))
    if neutral:
        groups.append(f"➖ **Reset to default**\n" + cut(", ".join(neutral), 900))
    return groups


def card(title, icon_name, fallback, color, *, who=None, text=None, fields=(), footer=None, thumb=None):
    """A log message: user on top, big neon title, a line about what happened, then spaced fields."""
    desc = f"### {ui.icon(icon_name, fallback)}  {ui.fancy(title)}"
    if text:
        desc += "\n" + text
    embed = discord.Embed(description=desc, color=color, timestamp=discord.utils.utcnow())
    if who is not None:
        embed.set_author(name=getattr(who, "name", str(who)),
                         icon_url=getattr(getattr(who, "display_avatar", None), "url", None))
    for name, value, inline in fields:
        if value:
            embed.add_field(name=name, value=cut(value, 1024), inline=inline)
    if thumb:
        embed.set_thumbnail(url=thumb)
    if footer:
        embed.set_footer(text=footer)
    return embed


# ---------------------------------------------------------------- setup
def setup_server_logs(bot):
    if getattr(bot, "_cz_logs_loaded", False):
        return
    bot._cz_logs_loaded = True
    ui.bind(bot)

    store = {}
    try:
        with open(CFG_PATH, encoding="utf-8") as f:
            store = json.load(f)
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:
        print("Server logs config load:", exc)

    def C(guild_id):
        gid = str(guild_id)
        if gid not in store:
            store[gid] = fresh_cfg()
        c = store[gid]
        base = fresh_cfg()
        for k, v in base.items():
            c.setdefault(k, v)
        for e in EVENTS:
            c["events"].setdefault(e, True)
        return c

    def save():
        tmp = CFG_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(store, f, indent=2)
        os.replace(tmp, CFG_PATH)

    def active(guild_id):
        c = store.get(str(guild_id))
        return bool(c and c.get("enabled") and any(c.get("channels", {}).values()))

    bot._cz_logs_active = active          # bot.py's old audit log stays quiet when these logs are on

    # ---------- sending
    def target(guild, event):
        if guild is None or event not in EVENTS:
            return None
        c = store.get(str(guild.id))
        if not c or not c.get("enabled") or not c["events"].get(event, True):
            return None
        ch_id = c["channels"].get(EVENTS[event][0])
        channel = guild.get_channel(ch_id) if ch_id else None
        if channel is None:
            return None
        perms = channel.permissions_for(guild.me)
        if not (perms.view_channel and perms.send_messages and perms.embed_links):
            try:
                import creator_dm
                bot.loop.create_task(creator_dm.permission_problem(
                    guild, f"Posting {EVENTS[event][1]} logs (I can't send messages there)", channel))
            except Exception:
                pass
            return None
        return channel

    async def post(guild, event, embed, file=None):
        channel = target(guild, event)
        if channel is None:
            return
        try:
            await channel.send(embed=embed, file=file, allowed_mentions=NO_PINGS)
        except discord.HTTPException as exc:
            print(f"[logs] send failed in {guild.name}: {exc}")

    def ignored(guild, user=None, channel=None):
        c = store.get(str(guild.id)) if guild else None
        if not c:
            return True
        if user is not None:
            if user.id in c["ignore_users"] or (c["ignore_bots"] and getattr(user, "bot", False)):
                return True
            if bot.user and user.id == bot.user.id:
                return True
        if channel is not None:
            parent = getattr(channel, "parent_id", None) or getattr(channel, "category_id", None)
            if channel.id in c["ignore_channels"] or parent in c["ignore_channels"]:
                return True
        return False

    # ---------- "who did it" for actions Discord groups together in the audit log
    seen_counts = {}

    async def who_did(guild, action, match, wait=1.3):
        await asyncio.sleep(wait)
        if not guild.me.guild_permissions.view_audit_log:
            return None
        now = discord.utils.utcnow()
        try:
            async for entry in guild.audit_logs(limit=8, action=action):
                count = getattr(entry.extra, "count", None) or 1
                prev = seen_counts.get(entry.id)
                seen_counts[entry.id] = count
                if not match(entry):
                    continue
                age = (now - entry.created_at).total_seconds()
                if (prev is None and age < 20) or (prev is not None and count > prev):
                    return entry.user
        except (discord.Forbidden, discord.HTTPException):
            return None
        return None

    async def prime(guild):
        if not guild.me.guild_permissions.view_audit_log:
            return
        for action in (A.message_delete, A.member_move, A.member_disconnect, A.message_bulk_delete):
            try:
                async for entry in guild.audit_logs(limit=15, action=action):
                    seen_counts[entry.id] = getattr(entry.extra, "count", None) or 1
            except discord.HTTPException:
                pass

    # ---------- invite tracking
    invite_uses = {}

    async def cache_invites(guild):
        if not guild.me.guild_permissions.manage_guild:
            return
        try:
            invites = await guild.invites()
        except discord.HTTPException:
            return
        data = {i.code: (i.uses or 0, i.inviter) for i in invites}
        try:
            vanity = await guild.vanity_invite()
            if vanity:
                data["__vanity__"] = (vanity.uses or 0, None)
        except discord.HTTPException:
            pass
        invite_uses[guild.id] = data

    async def used_invite(guild):
        old = invite_uses.get(guild.id)
        await cache_invites(guild)
        new = invite_uses.get(guild.id)
        if old is None or new is None:
            return None
        for code, (uses, inviter) in new.items():
            if uses > old.get(code, (0, None))[0]:
                if code == "__vanity__":
                    return f"Vanity link (`{guild.vanity_url_code}`)"
                who = f" by {inviter.mention}" if inviter else ""
                return f"`discord.gg/{code}`{who}  ·  `{uses}` uses"
        gone = [code for code in old if code not in new and code != "__vanity__"]
        if gone:
            code = gone[0]
            inviter = old[code][1]
            return f"`discord.gg/{code}`" + (f" by {inviter.mention}" if inviter else "") + "  ·  one-time / expired"
        return None

    # ---------- message cache (so deleted and edited messages still show their text)
    messages = OrderedDict()
    voice_since = {}

    @bot.listen("on_ready")
    async def logs_ready():
        for guild in bot.guilds:
            c = store.get(str(guild.id))
            if c:
                chans = {k: guild.get_channel(v) for k, v in c.get("channels", {}).items() if v}
                bad = [k for k, ch in chans.items() if ch is None or not (ch.permissions_for(guild.me).send_messages
                                                                         and ch.permissions_for(guild.me).embed_links)]
                print(f"[logs] {guild.name}: enabled={c.get('enabled')} channels={sorted(chans)} "
                      f"unusable={bad} audit_log_perm={guild.me.guild_permissions.view_audit_log}")
            else:
                print(f"[logs] {guild.name}: not set up")
        for guild in bot.guilds:
            if active(guild.id):
                await cache_invites(guild)
                await prime(guild)

    @bot.listen("on_message")
    async def logs_cache(message):
        if message.guild is None or not active(message.guild.id):
            return
        messages[message.id] = {
            "author": message.author.id, "channel": message.channel.id, "content": message.content,
            "files": [a.filename for a in message.attachments], "created": message.created_at,
        }
        while len(messages) > 20000:
            messages.popitem(last=False)

    # ================================================================ member logs
    @bot.listen("on_member_join")
    async def log_join(member):
        guild = member.guild
        if not active(guild.id):
            return
        invite = await used_invite(guild) if guild.id in invite_uses else None
        age = (discord.utils.utcnow() - member.created_at).total_seconds()
        fields = [
            ("Account created", f"{ts(member.created_at)}\n`{human(age)} old`", False),
            ("Member count", f"`#{guild.member_count}`", True),
        ]
        if invite:
            fields.append(("Invite used", invite, True))
        if member.bot:
            fields.append(("Type", "`Bot`", True))
        await post(guild, "member_join", card(
            "Member Joined", "cz_join", "📥", GREEN, who=member,
            text=f"{member.mention} joined the server\n⠀", fields=fields,
            footer=f"Members: {guild.member_count}  •  ID: {member.id}", thumb=member.display_avatar.url))

    @bot.listen("on_member_remove")
    async def log_leave(member):
        guild = member.guild
        if not active(guild.id):
            return
        roles = [r.mention for r in reversed(member.roles) if not r.is_default()]
        stayed = (discord.utils.utcnow() - member.joined_at).total_seconds() if member.joined_at else None
        fields = [("Joined", f"{ts(member.joined_at)}\n`stayed {human(stayed)}`" if stayed is not None else "unknown", False),
                  ("Roles", cut(", ".join(roles), 1000) or "`none`", False)]
        await post(guild, "member_leave", card(
            "Member Left", "cz_leave", "📤", RED, who=member, text=f"{member.mention} left the server\n⠀",
            fields=fields, footer=f"Members: {guild.member_count}  •  ID: {member.id}",
            thumb=member.display_avatar.url))

    @bot.listen("on_member_update")
    async def log_member_update(before, after):
        guild = after.guild
        if not active(guild.id):
            return
        if before.guild_avatar != after.guild_avatar:
            await post(guild, "member_avatar", card(
                "Server Avatar Changed", "cz_avatar", "🖼️", BLUE, who=after,
                text=f"{after.mention} changed their server avatar\n⠀",
                fields=[("Now", f"[open]({after.display_avatar.url})" if after.guild_avatar else "`back to main avatar`", True)],
                footer=f"ID: {after.id}", thumb=after.display_avatar.url))
        if before.premium_since != after.premium_since:
            started = after.premium_since is not None
            await post(guild, "member_boost", card(
                "Server Boosted" if started else "Boost Ended", "cz_boost", "💎", PINK, who=after,
                text=f"{after.mention} {'boosted the server 💖' if started else 'stopped boosting'}\n⠀",
                fields=[("Boosts now", f"`{guild.premium_subscription_count}`  ·  level `{guild.premium_tier}`", True)],
                footer=f"ID: {after.id}"))

    # ================================================================ message logs
    @bot.listen("on_raw_message_delete")
    async def log_delete(payload):
        guild = bot.get_guild(payload.guild_id) if payload.guild_id else None
        if guild is None or not active(guild.id):
            return
        saved = messages.pop(payload.message_id, None)
        cached = payload.cached_message
        channel = guild.get_channel_or_thread(payload.channel_id)
        if cached is not None:
            author = cached.author
            content, files, created = cached.content, [a.filename for a in cached.attachments], cached.created_at
        elif saved:
            author = guild.get_member(saved["author"]) or discord.Object(id=saved["author"])
            content, files, created = saved["content"], saved["files"], saved["created"]
        else:
            if target(guild, "msg_delete") is None or (channel and ignored(guild, channel=channel)):
                return
            await post(guild, "msg_delete", card(
                "Message Deleted", "cz_trash", "🗑️", RED,
                text=f"A message in {channel.mention if channel else '`unknown channel`'} was deleted\n"
                     "-# It was sent before I started, so I don't have its text.",
                footer=f"Message ID: {payload.message_id}"))
            return
        if target(guild, "msg_delete") is None or ignored(guild, user=author if hasattr(author, "bot") else None,
                                                           channel=channel):
            return
        by = await who_did(guild, A.message_delete,
                           lambda e: e.target and e.target.id == author.id and
                           getattr(getattr(e.extra, "channel", None), "id", None) == payload.channel_id)
        body = cut(content, 3500) if content else "*no text*"
        fields = [("Author", getattr(author, "mention", f"<@{author.id}>"), True),
                  ("Channel", channel.mention if channel else "`?`", True),
                  ("Deleted by", by.mention if by else "-# the author (or a bot)", True),
                  ("Sent", ts(created, "R"), True)]
        if files:
            fields.append(("Files", "\n".join(f"📎 `{f}`" for f in files[:10]), False))
        if channel:
            fields.append(("⠀", f"[Jump to context](https://discord.com/channels/{guild.id}/{channel.id}/{payload.message_id})", False))
        await post(guild, "msg_delete", card(
            "Message Deleted", "cz_trash", "🗑️", RED, who=author if hasattr(author, "name") else None,
            text=body + "\n⠀", fields=fields, footer=f"Author ID: {author.id}  •  Message ID: {payload.message_id}"))

    @bot.listen("on_raw_message_edit")
    async def log_edit(payload):
        guild = bot.get_guild(payload.guild_id) if payload.guild_id else None
        if guild is None or not active(guild.id) or "content" not in payload.data:
            return
        new = payload.data.get("content") or ""
        saved = messages.get(payload.message_id)
        old = payload.cached_message.content if payload.cached_message else (saved["content"] if saved else None)
        if old == new:
            return
        if saved:
            saved["content"] = new
        author_data = payload.data.get("author") or {}
        author = guild.get_member(int(author_data["id"])) if author_data.get("id") else None
        channel = guild.get_channel_or_thread(payload.channel_id)
        if author is None or ignored(guild, user=author, channel=channel):
            return
        link = f"https://discord.com/channels/{guild.id}/{payload.channel_id}/{payload.message_id}"
        await post(guild, "msg_edit", card(
            "Message Edited", "cz_pencil", "✏️", ORANGE, who=author,
            text=f"{author.mention} edited a message in {channel.mention if channel else '`?`'}\n⠀",
            fields=[("Before", cut(old, 1000) if old is not None else "-# not saved (sent before I started)", False),
                    ("After", cut(new, 1000) or "*no text*", False),
                    ("⠀", f"[Jump to message]({link})", False)],
            footer=f"Author ID: {author.id}  •  Message ID: {payload.message_id}"))

    @bot.listen("on_raw_bulk_message_delete")
    async def log_bulk(payload):
        guild = bot.get_guild(payload.guild_id) if payload.guild_id else None
        if guild is None or target(guild, "msg_bulk") is None:
            return
        channel = guild.get_channel_or_thread(payload.channel_id)
        by = await who_did(guild, A.message_bulk_delete,
                           lambda e: getattr(e.target, "id", None) == payload.channel_id, wait=1.5)
        lines = []
        for mid in sorted(payload.message_ids):
            m = next((c for c in payload.cached_messages if c.id == mid), None)
            s = messages.pop(mid, None)
            if m is not None:
                lines.append(f"[{m.created_at:%Y-%m-%d %H:%M}] {m.author} ({m.author.id}): {m.content}"
                             + "".join(f"  [file: {a.filename}]" for a in m.attachments))
            elif s:
                lines.append(f"[{s['created']:%Y-%m-%d %H:%M}] {s['author']}: {s['content']}"
                             + "".join(f"  [file: {f}]" for f in s["files"]))
        file = None
        if lines:
            data = f"Purged in #{getattr(channel, 'name', payload.channel_id)} — {len(payload.message_ids)} messages\n\n" + "\n".join(lines)
            file = discord.File(io.BytesIO(data.encode("utf-8")), filename="purged-messages.txt")
        await post(guild, "msg_bulk", card(
            "Messages Purged", "cz_trash", "🧹", RED,
            text=f"`{len(payload.message_ids)}` messages were deleted in {channel.mention if channel else '`?`'}\n⠀",
            fields=[("Purged by", by.mention if by else "-# unknown", True),
                    ("Saved text", f"`{len(lines)}` of `{len(payload.message_ids)}` messages  ·  see file", True)],
            footer=f"Channel ID: {payload.channel_id}"), file=file)

    async def log_reaction(payload, added):
        guild = bot.get_guild(payload.guild_id) if payload.guild_id else None
        event = "reaction_add" if added else "reaction_remove"
        if guild is None or target(guild, event) is None:
            return
        member = payload.member or guild.get_member(payload.user_id)
        channel = guild.get_channel_or_thread(payload.channel_id)
        if member is None or ignored(guild, user=member, channel=channel):
            return
        link = f"https://discord.com/channels/{guild.id}/{payload.channel_id}/{payload.message_id}"
        await post(guild, event, card(
            "Reaction Added" if added else "Reaction Removed", "cz_smile", "😀", GREEN if added else ORANGE, who=member,
            text=f"{member.mention} {'reacted to' if added else 'removed a reaction from'} a message\n⠀",
            fields=[("Emoji", str(payload.emoji), True), ("Channel", channel.mention if channel else "`?`", True),
                    ("⠀", f"[Jump to message]({link})", False)],
            footer=f"ID: {member.id}"))

    @bot.listen("on_raw_reaction_add")
    async def log_reaction_add(payload):
        await log_reaction(payload, True)

    @bot.listen("on_raw_reaction_remove")
    async def log_reaction_remove(payload):
        await log_reaction(payload, False)

    # ================================================================ voice logs
    @bot.listen("on_voice_state_update")
    async def log_voice(member, before, after):
        guild = member.guild
        if not active(guild.id) or ignored(guild, user=member):
            return
        key = (guild.id, member.id)
        now = time.time()

        def icons(state):
            mic = "🔇" if (state.self_mute or state.mute) else "🎙️"
            ear = "🔕" if (state.self_deaf or state.deaf) else "🎧"
            return f"{mic}{ear}"

        if before.channel is None and after.channel is not None:
            voice_since[key] = now
            others = len([m for m in after.channel.members if m.id != member.id])
            await post(guild, "voice_join", card(
                "Joined Voice", "cz_speaker", "🔊", GREEN, who=member,
                text=f"{member.mention} joined {after.channel.mention}  {icons(after)}\n⠀",
                fields=[("With", f"`{others}` others in the channel", True)],
                footer=f"ID: {member.id}"))
        elif before.channel is not None and after.channel is None:
            stayed = now - voice_since.pop(key, now)
            by = await who_did(guild, A.member_disconnect, lambda e: True)
            if by and by.id != member.id:
                await post(guild, "voice_disconnect", card(
                    "Disconnected From Voice", "cz_speakerx", "🔇", RED, who=member,
                    text=f"{member.mention} was disconnected from {before.channel.mention}\n⠀",
                    fields=[("By", by.mention, True), ("Was there for", f"`{human(stayed)}`", True)],
                    footer=f"ID: {member.id}"))
            else:
                await post(guild, "voice_leave", card(
                    "Left Voice", "cz_speakerx", "🔈", RED, who=member,
                    text=f"{member.mention} left {before.channel.mention}  {icons(before)}\n⠀",
                    fields=[("Stayed", f"`{human(stayed)}`", True)],
                    footer=f"ID: {member.id}"))
        elif before.channel != after.channel:
            old_ch, new_ch = before.channel, after.channel      # keep them: the state can change while we wait
            by = await who_did(guild, A.member_move,
                               lambda e: getattr(getattr(e.extra, "channel", None), "id", None) == new_ch.id)
            moved = by is not None and by.id != member.id
            await post(guild, "voice_move", card(
                "Moved To Another Channel" if moved else "Switched Channel", "cz_move", "🔀", BLUE, who=member,
                text=f"{member.mention}  {old_ch.mention}  ➜  {new_ch.mention}\n⠀",
                fields=[("Moved by", by.mention, True)] if moved else [("By", "-# themselves", True)],
                footer=f"ID: {member.id}"))
        if before.channel is not None and after.channel is not None:
            for attr, on_text, off_text, icon_name in (
                    ("self_video", "turned their camera on", "turned their camera off", "cz_camera"),
                    ("self_stream", "started streaming (Go Live)", "stopped streaming", "cz_camera")):
                if getattr(before, attr) != getattr(after, attr):
                    on = getattr(after, attr)
                    await post(guild, "voice_stream", card(
                        "Camera" if attr == "self_video" else "Go Live", icon_name, "📹", PURPLE, who=member,
                        text=f"{member.mention} {on_text if on else off_text} in {after.channel.mention}",
                        footer=f"ID: {member.id}"))

    # ================================================================ audit-log based logs
    @bot.listen("on_audit_log_entry_create")
    async def log_audit(entry):
        guild = entry.guild
        if not active(guild.id):
            return
        actor = entry.user or (guild.get_member(entry.user_id) if entry.user_id else None)
        by = actor.mention if actor else "`unknown`"
        reason = entry.reason
        act = entry.action
        tgt = entry.target
        foot = f"By ID: {entry.user_id}" if entry.user_id else None

        def mention(obj, fallback="`deleted`"):
            return getattr(obj, "mention", None) or (f"`{obj.id}`" if obj is not None and hasattr(obj, "id") else fallback)

        # ---------- mod
        if act in (A.ban, A.unban, A.kick):
            ev = {A.ban: "mod_ban", A.unban: "mod_unban", A.kick: "mod_kick"}[act]
            title = {A.ban: "Member Banned", A.unban: "Member Unbanned", A.kick: "Member Kicked"}[act]
            icon = {A.ban: ("cz_gavel", "🔨"), A.unban: ("cz_unlock", "🔓"), A.kick: ("cz_leave", "👢")}[act]
            user = tgt if isinstance(tgt, (discord.User, discord.Member)) else None
            await post(guild, ev, card(
                title, icon[0], icon[1], GREEN if act == A.unban else RED, who=user,
                text=f"{mention(tgt)} was {title.split()[-1].lower()}\n⠀",
                fields=[("User", f"{mention(tgt)}\n`{getattr(tgt, 'id', '?')}`", True), ("Moderator", by, True),
                        ("Reason", reason or "-# no reason given", False)],
                footer=f"User ID: {getattr(tgt, 'id', '?')}"))
            return

        if act == A.member_update:
            changes = dict(iter(entry.changes.after))
            olds = dict(iter(entry.changes.before))
            if "timed_out_until" in changes or "timed_out_until" in olds:
                until = changes.get("timed_out_until")
                given = until is not None
                fields = [("User", mention(tgt), True), ("Moderator", by, True)]
                if given:
                    fields.append(("Until", f"{ts(until)}\n`{human((until - discord.utils.utcnow()).total_seconds())}`", False))
                fields.append(("Reason", reason or "-# no reason given", False))
                await post(guild, "mod_timeout", card(
                    "Timeout Given" if given else "Timeout Removed", "cz_timer", "⏱️", ORANGE if given else GREEN,
                    who=tgt if hasattr(tgt, "name") else None,
                    text=f"{mention(tgt)} {'was timed out' if given else 'can talk again'}\n⠀",
                    fields=fields, footer=f"User ID: {getattr(tgt, 'id', '?')}"))
            if "nick" in changes or "nick" in olds:
                self_change = actor is not None and getattr(tgt, "id", None) == actor.id
                await post(guild, "member_nick", card(
                    "Nickname Changed", "cz_name", "🏷️", BLUE, who=tgt if hasattr(tgt, "name") else None,
                    text=f"{mention(tgt)}'s nickname was changed\n⠀",
                    fields=[("Before", f"`{olds.get('nick') or 'none'}`", True), ("After", f"`{changes.get('nick') or 'none'}`", True),
                            ("Changed by", "-# themselves" if self_change else by, True)],
                    footer=f"User ID: {getattr(tgt, 'id', '?')}"))
            for key, word, icon in (("mute", "muted", "🔇"), ("deaf", "deafened", "🔕")):
                if key in changes:
                    on = bool(changes[key])
                    await post(guild, "voice_mute", card(
                        f"Server {'Mute' if key == 'mute' else 'Deafen'} {'On' if on else 'Off'}", "cz_speakerx" if on else "cz_speaker",
                        icon, RED if on else GREEN, who=tgt if hasattr(tgt, "name") else None,
                        text=f"{mention(tgt)} was {'' if on else 'un'}{word} in voice\n⠀",
                        fields=[("Moderator", by, True)], footer=f"User ID: {getattr(tgt, 'id', '?')}"))
            return

        # ---------- roles
        if act == A.member_role_update:
            added = getattr(entry.changes.after, "roles", None) or []
            removed = getattr(entry.changes.before, "roles", None) or []
            fields = []
            if added:
                fields.append((f"{ui.icon('cz_ok', '✅')} Given", ", ".join(mention(r) for r in added), False))
            if removed:
                fields.append((f"{ui.icon('cz_error', '❌')} Taken", ", ".join(mention(r) for r in removed), False))
            fields.append(("By", by, True))
            await post(guild, "role_member", card(
                "Member Roles Updated", "cz_name", "🏷️", BLUE, who=tgt if hasattr(tgt, "name") else None,
                text=f"{mention(tgt)}'s roles changed\n⠀", fields=fields, footer=f"User ID: {getattr(tgt, 'id', '?')}"))
            return
        if act in (A.role_create, A.role_delete, A.role_update):
            ev = {A.role_create: "role_create", A.role_delete: "role_delete", A.role_update: "role_update"}[act]
            name = getattr(tgt, "name", None) or getattr(entry.changes.before, "name", None) or getattr(entry.changes.after, "name", "?")
            if act == A.role_update:
                lines = change_lines(entry)
                if not lines:
                    return
                body = "\n\n".join(lines)
            elif act == A.role_create:
                body = f"**Name**:  `{name}`\n**Colour**:  {show(getattr(entry.changes.after, 'colour', None))}"
            else:
                body = f"**Name**:  `{name}`"
            words = {A.role_create: ("Role Created", GREEN), A.role_delete: ("Role Deleted", RED), A.role_update: ("Role Changed", ORANGE)}[act]
            await post(guild, ev, card(
                words[0], "cz_name", "🏷️", words[1],
                text=f"{mention(tgt, '`' + str(name) + '`') if act != A.role_delete else '`@' + str(name) + '`'} was {words[0].split()[-1].lower()} by {by}\n⠀\n" + cut(body, 3500),
                footer=foot))
            return

        # ---------- channels
        if act in (A.channel_create, A.channel_delete, A.channel_update):
            ev = {A.channel_create: "channel_create", A.channel_delete: "channel_delete", A.channel_update: "channel_update"}[act]
            name = getattr(tgt, "name", None) or getattr(entry.changes.before, "name", None) or getattr(entry.changes.after, "name", "?")
            kind = str(getattr(tgt, "type", getattr(entry.changes.after, "type", getattr(entry.changes.before, "type", "channel")))).split(".")[-1].replace("_", " ").title()
            words = {A.channel_create: ("Created", GREEN), A.channel_delete: ("Deleted", RED), A.channel_update: ("Changed", ORANGE)}[act]
            lines = change_lines(entry) if act == A.channel_update else []
            if act == A.channel_update and not lines:
                return
            where = mention(tgt) if act != A.channel_delete else f"`#{name}`"
            fields = [("By", by, True), ("Type", f"`{kind}`", True)]
            category = getattr(tgt, "category", None)
            if category:
                fields.append(("Category", f"`{category.name}`", True))
            await post(guild, ev, card(
                f"{kind} Channel {words[0]}" if "Channel" not in kind else f"{kind} {words[0]}", "cz_hash", "#️⃣", words[1],
                text=f"{where} was {words[0].lower()}\n⠀" + ("\n" + cut("\n".join(lines), 3000) if lines else ""),
                fields=fields, footer=foot))
            return
        if act in (A.overwrite_create, A.overwrite_update, A.overwrite_delete):
            groups = overwrite_lines(entry)
            if not groups:
                return
            whose = entry.extra
            who_text = mention(whose) if whose is not None and hasattr(whose, "mention") else f"`{getattr(whose, 'name', whose)}`"
            await post(guild, "channel_perms", card(
                "Channel Permissions Changed", "cz_lock", "🔐", ORANGE,
                text=f"Permissions for {who_text} in {mention(tgt)} were changed\n⠀\n" + cut("\n\n".join(groups), 3500),
                fields=[("By", by, True)], footer=foot))
            return
        if act in (A.thread_create, A.thread_delete, A.thread_update):
            name = getattr(tgt, "name", None) or getattr(entry.changes.before, "name", None) or getattr(entry.changes.after, "name", "?")
            words = {A.thread_create: ("Thread Created", GREEN), A.thread_delete: ("Thread Deleted", RED), A.thread_update: ("Thread Changed", ORANGE)}[act]
            lines = change_lines(entry) if act == A.thread_update else []
            if act == A.thread_update and not lines:
                return
            await post(guild, "thread", card(
                words[0], "cz_hash", "🧵", words[1],
                text=f"{mention(tgt) if act != A.thread_delete else '`' + str(name) + '`'} by {by}\n⠀" + ("\n" + cut("\n".join(lines), 3000) if lines else ""),
                footer=foot))
            return

        # ---------- server
        if act == A.guild_update:
            lines = change_lines(entry)
            if lines:
                await post(guild, "server_update", card(
                    "Server Settings Changed", "cz_server", "🖥️", ORANGE,
                    text=f"Changed by {by}\n⠀\n" + cut("\n".join(lines), 3500), footer=foot,
                    thumb=guild.icon.url if guild.icon else None))
            return
        if act in (A.emoji_create, A.emoji_delete, A.emoji_update, A.sticker_create, A.sticker_delete, A.sticker_update):
            is_emoji = act in (A.emoji_create, A.emoji_delete, A.emoji_update)
            name = getattr(tgt, "name", None) or getattr(entry.changes.before, "name", None) or getattr(entry.changes.after, "name", "?")
            verb = "Added" if act in (A.emoji_create, A.sticker_create) else "Removed" if act in (A.emoji_delete, A.sticker_delete) else "Renamed"
            shown = str(tgt) if is_emoji and isinstance(tgt, discord.Emoji) else f"`{name}`"
            lines = change_lines(entry) if verb == "Renamed" else []
            await post(guild, "server_emoji", card(
                f"{'Emoji' if is_emoji else 'Sticker'} {verb}", "cz_smile", "😀", GREEN if verb == "Added" else RED if verb == "Removed" else ORANGE,
                text=f"{shown} by {by}\n⠀" + ("\n" + "\n".join(lines) if lines else ""),
                thumb=getattr(tgt, "url", None), footer=foot))
            return
        if act in (A.webhook_create, A.webhook_delete, A.webhook_update):
            name = getattr(tgt, "name", None) or getattr(entry.changes.before, "name", None) or getattr(entry.changes.after, "name", "?")
            verb = {A.webhook_create: "Created", A.webhook_delete: "Deleted", A.webhook_update: "Changed"}[act]
            lines = change_lines(entry) if act == A.webhook_update else []
            await post(guild, "server_webhook", card(
                f"Webhook {verb}", "cz_link", "🔗", ORANGE if verb == "Changed" else (GREEN if verb == "Created" else RED),
                text=f"`{name}` by {by}\n⠀" + ("\n" + "\n".join(lines) if lines else ""), footer=foot))
            return
        if act == A.bot_add:
            await post(guild, "server_bot", card(
                "Bot Added", "cz_robot", "🤖", PURPLE, who=tgt if hasattr(tgt, "name") else None,
                text=f"{mention(tgt)} was added to the server\n⠀", fields=[("Added by", by, True)],
                footer=f"Bot ID: {getattr(tgt, 'id', '?')}"))
            return

    @bot.listen("on_invite_create")
    async def log_invite_create(invite):
        guild = invite.guild
        if guild is None or not active(guild.id):
            return
        if guild.id in invite_uses:
            invite_uses[guild.id][invite.code] = (invite.uses or 0, invite.inviter)
        expires = f"{ts(invite.expires_at, 'R')}" if invite.expires_at else "`never`"
        await post(guild, "server_invite", card(
            "Invite Created", "cz_invite", "📨", GREEN, who=invite.inviter,
            text=f"`discord.gg/{invite.code}` for {invite.channel.mention if hasattr(invite.channel, 'mention') else '`?`'}\n⠀",
            fields=[("Created by", invite.inviter.mention if invite.inviter else "`?`", True),
                    ("Max uses", f"`{invite.max_uses or '∞'}`", True), ("Expires", expires, True)],
            footer=f"Code: {invite.code}"))

    @bot.listen("on_invite_delete")
    async def log_invite_delete(invite):
        guild = invite.guild
        if guild is None or not active(guild.id):
            return
        await post(guild, "server_invite", card(
            "Invite Deleted", "cz_invite", "📨", RED,
            text=f"`discord.gg/{invite.code}` was deleted or expired", footer=f"Code: {invite.code}"))

    @bot.listen("on_guild_join")
    async def logs_new_guild(guild):
        if active(guild.id):
            await cache_invites(guild)

    # ================================================================ /logs setup panel
    def T(text):
        return discord.ui.TextDisplay(text)

    def gap(big=False):
        return discord.ui.Separator(spacing=discord.SeparatorSpacing.large if big else discord.SeparatorSpacing.small)

    def make_button(label, style, callback, emoji=None):
        b = discord.ui.Button(label=label, style=style, emoji=emoji)
        b.callback = callback
        return b

    def missing_perms(guild):
        p = guild.me.guild_permissions
        need = [("View Audit Log", p.view_audit_log), ("Manage Server", p.manage_guild),
                ("Manage Channels", p.manage_channels)]
        return [name for name, ok in need if not ok]

    class LogsPanel(discord.ui.LayoutView):
        def __init__(self, guild):
            super().__init__(timeout=900)
            self.guild, self.page, self.message = guild, "home", None
            self.build()

        def build(self):
            self.clear_items()
            g, c = self.guild, C(self.guild.id)
            box = discord.ui.Container(accent_colour=ui.BLUE)
            if self.page == "home":
                on = c["enabled"]
                box.add_item(discord.ui.Section(
                    T(f"## {ui.icon('cz_scroll', '📜')}  {ui.fancy('SERVER LOGS')}\n-# {ui.tiny('every move in')} {g.name}, {ui.tiny('logged')}"),
                    accessory=make_button("ON" if on else "OFF", discord.ButtonStyle.success if on else discord.ButtonStyle.secondary,
                                          self.toggle_all, ui.emoji("cz_on" if on else "cz_off", "🟢" if on else "🔴"))))
                box.add_item(gap(True))
                for key, (e, f, name, sub, _, _) in CATEGORIES.items():
                    ch = c["channels"].get(key)
                    evs = [ev for ev, (cat, _, _) in EVENTS.items() if cat == key]
                    count = sum(1 for ev in evs if c["events"].get(ev, True))
                    where = f"<#{ch}>" if ch else f"{ui.icon('cz_warn', '⚠️')} no channel"
                    box.add_item(discord.ui.Section(
                        T(f"{ui.icon(e, f)}  **{ui.fancy(name)}**\n-# {where}  ·  {count} of {len(evs)} events on"),
                        accessory=make_button("Manage", discord.ButtonStyle.secondary, self.opener(key), ui.emoji("cz_gear", "⚙️"))))
                box.add_item(gap(True))
                box.add_item(discord.ui.Section(
                    T(f"{ui.icon('cz_spark', '✨')}  **{ui.fancy('Quick setup')}**\n"
                      "-# Makes a private SERVER LOGS category with all 7 channels. Channels you already have "
                      "with the same names (like member-logs) are reused."),
                    accessory=make_button("Auto create", discord.ButtonStyle.primary, self.auto_create, ui.emoji("cz_spark", "✨"))))
                box.add_item(discord.ui.Section(
                    T(f"{ui.icon('cz_block', '⛔')}  **{ui.fancy('Ignore list')}**\n-# {len(c['ignore_channels'])} channels  ·  "
                      f"{len(c['ignore_users'])} members  ·  bots {'ignored' if c['ignore_bots'] else 'logged'}"),
                    accessory=make_button("Manage", discord.ButtonStyle.secondary, self.opener("ignore"), ui.emoji("cz_gear", "⚙️"))))
                missing = missing_perms(g)
                if missing:
                    box.add_item(T(f"{ui.icon('cz_warn', '⚠️')}  I need **{', '.join(missing)}** to log who did what, "
                                   "which invite was used and to create channels."))
                box.add_item(gap(True))
                box.add_item(T("-# CHILL ZONE  •  Server Logs  •  Manage Server only"))
            elif self.page == "ignore":
                box.add_item(T(f"## {ui.icon('cz_block', '⛔')}  {ui.fancy('IGNORE LIST')}\n-# {ui.tiny('nothing here gets logged')}"))
                box.add_item(gap(True))
                chans = discord.ui.ChannelSelect(placeholder="Pick channels or categories to ignore…", min_values=0, max_values=25,
                                                 default_values=[discord.Object(id=i) for i in c["ignore_channels"][:25]])
                chans.callback = self.setter("ignore_channels", "Ignored Channels Updated", "channels")
                users = discord.ui.UserSelect(placeholder="Pick members to ignore…", min_values=0, max_values=25,
                                              default_values=[discord.Object(id=i) for i in c["ignore_users"][:25]])
                users.callback = self.setter("ignore_users", "Ignored Members Updated", "members")
                box.add_item(T(f"{ui.icon('cz_hash', '#️⃣')}  **{ui.fancy('Channels')}**\n-# Messages, reactions and voice here aren't logged"))
                box.add_item(discord.ui.ActionRow(chans))
                box.add_item(T(f"{ui.icon('cz_user', '👤')}  **{ui.fancy('Members')}**\n-# Their messages, reactions and voice aren't logged"))
                box.add_item(discord.ui.ActionRow(users))
                box.add_item(gap())
                box.add_item(discord.ui.Section(
                    T(f"{ui.icon('cz_robot', '🤖')}  **{ui.fancy('Ignore bots')}**\n-# Skip messages, reactions and voice from bots"),
                    accessory=make_button("ON" if c["ignore_bots"] else "OFF",
                                          discord.ButtonStyle.success if c["ignore_bots"] else discord.ButtonStyle.secondary,
                                          self.toggle_bots, ui.emoji("cz_on" if c["ignore_bots"] else "cz_off", "🟢"))))
                box.add_item(gap(True))
                box.add_item(discord.ui.ActionRow(
                    make_button("Back", discord.ButtonStyle.secondary, self.opener("home"), ui.emoji("cz_previous", "⬅️"))))
            else:
                key = self.page
                e, f, name, sub, _, _ = CATEGORIES[key]
                box.add_item(discord.ui.Section(
                    T(f"## {ui.icon(e, f)}  {ui.fancy(name.upper())}\n-# {ui.tiny(sub)}"),
                    accessory=make_button("Send test", discord.ButtonStyle.secondary, self.test, ui.emoji("cz_spark", "✨"))))
                box.add_item(gap(True))
                ch = c["channels"].get(key)
                pick = discord.ui.ChannelSelect(placeholder="Pick the log channel…", min_values=0, max_values=1,
                                                channel_types=[discord.ChannelType.text],
                                                default_values=[discord.Object(id=ch)] if ch else [])
                pick.callback = self.set_channel
                box.add_item(T(f"{ui.icon('cz_hash', '#️⃣')}  **{ui.fancy('Log channel')}**\n-# Where these logs are posted"))
                box.add_item(discord.ui.ActionRow(pick))
                box.add_item(gap())
                evs = [(ev, label, s) for ev, (cat, label, s) in EVENTS.items() if cat == key]
                on = [ev for ev, _, _ in evs if c["events"].get(ev, True)]
                choose = discord.ui.Select(placeholder="Pick which events to log…", min_values=0, max_values=len(evs), options=[
                    discord.SelectOption(label=label, value=ev, description=s, default=ev in on) for ev, label, s in evs])
                choose.callback = self.set_events
                box.add_item(T(f"{ui.icon('cz_list', '✅')}  **{ui.fancy('Events')}**\n-# {len(on)} of {len(evs)} on  ·  "
                               "ticked events are logged, untick to stop them\n"
                               + "\n".join(f"{ui.icon('cz_on', '🟢') if ev in on else ui.icon('cz_off', '🔴')}  {label}" for ev, label, _ in evs)))
                box.add_item(discord.ui.ActionRow(choose))
                box.add_item(gap(True))
                box.add_item(discord.ui.ActionRow(
                    make_button("Back", discord.ButtonStyle.secondary, self.opener("home"), ui.emoji("cz_previous", "⬅️")),
                    make_button("Refresh", discord.ButtonStyle.secondary, self.refresh_click, ui.emoji("cz_reset", "🔄"))))
            self.add_item(box)
            return self

        async def interaction_check(self, inter):
            if ui.config_locked(inter):
                await inter.response.send_message(embed=ui.error_card(ui.LOCKED_TEXT), ephemeral=True)
                return False
            p = inter.user.guild_permissions
            if inter.user.id == inter.guild.owner_id or p.manage_guild or p.administrator:
                return True
            await inter.response.send_message(embed=ui.error_card("You need Manage Server to set up the logs."), ephemeral=True)
            return False

        async def redraw(self, inter):
            self.build()
            await inter.response.edit_message(view=self, allowed_mentions=NO_PINGS)

        async def refresh(self):
            if self.message is None:
                return
            self.build()
            try:
                await self.message.edit(view=self, allowed_mentions=NO_PINGS)
            except discord.HTTPException:
                pass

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

        def opener(self, page):
            async def callback(inter):
                self.page = page
                await self.redraw(inter)
            return callback

        async def refresh_click(self, inter):
            await self.redraw(inter)

        def done(self, inter, icon_name, fallback, title, lines, color=None):
            return inter.followup.send(embed=ui.done_card(icon_name, fallback, title, lines, inter.user, color,
                                                          "CHILL ZONE  •  Server Logs"), ephemeral=True)

        async def toggle_all(self, inter):
            c = C(inter.guild.id)
            c["enabled"] = not c["enabled"]
            save()
            if c["enabled"]:
                await cache_invites(inter.guild)
            await self.redraw(inter)
            on = c["enabled"]
            await self.done(inter, "cz_on" if on else "cz_off", "🟢", f"Server Logs {'Enabled' if on else 'Paused'}",
                            ["-# " + ui.tiny("logging every move again") if on else "-# " + ui.tiny("nothing is logged until you turn it on")],
                            ui.GREEN if on else ui.RED)

        async def toggle_bots(self, inter):
            c = C(inter.guild.id)
            c["ignore_bots"] = not c["ignore_bots"]
            save()
            await self.redraw(inter)
            await self.done(inter, "cz_robot", "🤖", "Bots " + ("Ignored" if c["ignore_bots"] else "Logged"),
                            ["-# Bot messages, reactions and voice " + ("are skipped" if c["ignore_bots"] else "are logged too")])

        def setter(self, key, title, word):
            async def callback(inter):
                c = C(inter.guild.id)
                c[key] = [int(v) for v in inter.data.get("values", [])]
                save()
                await self.redraw(inter)
                await self.done(inter, "cz_block", "⛔", title, [f"{ui.icon('cz_ok', '✅')}  `{len(c[key])}` {word} ignored"])
            return callback

        async def set_channel(self, inter):
            c = C(inter.guild.id)
            values = inter.data.get("values", [])
            key = self.page
            if values:
                c["channels"][key] = int(values[0])
            else:
                c["channels"].pop(key, None)
            save()
            await cache_invites(inter.guild)
            await self.redraw(inter)
            name = CATEGORIES[key][2]
            await self.done(inter, "cz_hash", "#️⃣", f"{name} Channel Set",
                            [f"{ui.icon('cz_ok', '✅')}  Posting to  ┃  " + (f"<#{values[0]}>" if values else "`nowhere`")])

        async def set_events(self, inter):
            c = C(inter.guild.id)
            chosen = set(inter.data.get("values", []))
            key = self.page
            for ev, (cat, _, _) in EVENTS.items():
                if cat == key:
                    c["events"][ev] = ev in chosen
            save()
            await self.redraw(inter)
            total = sum(1 for ev, (cat, _, _) in EVENTS.items() if cat == key)
            await self.done(inter, "cz_list", "✅", f"{CATEGORIES[key][2]} Updated",
                            [f"{ui.icon('cz_ok', '✅')}  `{len(chosen)}` of `{total}` events on"])

        async def test(self, inter):
            key = self.page
            c = C(inter.guild.id)
            ch = inter.guild.get_channel(c["channels"].get(key) or 0)
            if ch is None:
                return await inter.response.send_message(embed=ui.error_card("Pick a log channel first."), ephemeral=True)
            e, f, name, sub, _, _ = CATEGORIES[key]
            try:
                await ch.send(embed=card(f"{name} Test", e, f, ui.BLUE, who=inter.user,
                                         text=f"{inter.user.mention} sent a test log\n⠀",
                                         fields=[("Logs here", sub, False)], footer=f"ID: {inter.user.id}"),
                              allowed_mentions=NO_PINGS)
            except discord.HTTPException as exc:
                return await inter.response.send_message(embed=ui.error_card(f"I can't post in {ch.mention}: {exc}"), ephemeral=True)
            await inter.response.send_message(embed=ui.done_card("cz_spark", "✨", "Test Log Sent",
                                                                 [f"{ui.icon('cz_ok', '✅')}  Check {ch.mention}"],
                                                                 inter.user, foot="CHILL ZONE  •  Server Logs"), ephemeral=True)

        async def auto_create(self, inter):
            g = inter.guild
            if not g.me.guild_permissions.manage_channels:
                return await inter.response.send_message(embed=ui.error_card("I need the Manage Channels permission."), ephemeral=True)
            await inter.response.defer()
            c = C(g.id)
            made, reused = [], []
            category = discord.utils.find(lambda cat: "server logs" in cat.name.lower(), g.categories)
            for key, (_, _, name, _, base, emoji) in CATEGORIES.items():
                existing = g.get_channel(c["channels"].get(key) or 0) or discord.utils.find(
                    lambda ch: ch.name.endswith(base), g.text_channels)
                if existing:
                    c["channels"][key] = existing.id
                    reused.append(existing)
                    continue
                if category is None:
                    overwrites = {g.default_role: discord.PermissionOverwrite(view_channel=False),
                                  g.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, embed_links=True,
                                                                    attach_files=True, read_message_history=True)}
                    try:
                        category = await g.create_category("📜 SERVER LOGS", overwrites=overwrites,
                                                           reason=f"Server logs set up by {inter.user}")
                    except discord.HTTPException as exc:
                        return await inter.followup.send(embed=ui.error_card(f"Couldn't make the category: {exc}"), ephemeral=True)
                try:
                    ch = await g.create_text_channel(f"{emoji}・{base}", category=category,
                                                     reason=f"Server logs set up by {inter.user}")
                except discord.HTTPException as exc:
                    await inter.followup.send(embed=ui.error_card(f"Couldn't make {base}: {exc}"), ephemeral=True)
                    continue
                c["channels"][key] = ch.id
                made.append(ch)
            c["enabled"] = True
            save()
            await cache_invites(g)
            await prime(g)
            await self.refresh()
            lines = []
            if made:
                lines.append(f"{ui.icon('cz_spark', '✨')}  **Created**\n" + "  ".join(ch.mention for ch in made))
            if reused:
                lines.append(f"{ui.icon('cz_reset', '🔄')}  **Reused**\n" + "  ".join(ch.mention for ch in reused))
            lines.append("-# New channels are private: only admins and the bot can see them.")
            await self.done(inter, "cz_scroll", "📜", "Server Logs Ready", lines, ui.GREEN)

    logs_group = app_commands.Group(name="logs", description="Server logs: members, messages, voice, roles, channels, mod",
                                    guild_only=True, default_permissions=discord.Permissions(manage_guild=True))

    @logs_group.command(name="setup", description="Open the Server Logs panel: channels, events and ignore list")
    async def logs_setup(inter: discord.Interaction):
        if ui.config_locked(inter):
            return await inter.response.send_message(embed=ui.error_card(ui.LOCKED_TEXT), ephemeral=True)
        p = inter.user.guild_permissions
        if not (inter.user.id == inter.guild.owner_id or p.manage_guild or p.administrator):
            return await inter.response.send_message(embed=ui.error_card("You need Manage Server to use this."), ephemeral=True)
        panel = LogsPanel(inter.guild)
        sent = await inter.response.send_message(view=panel, allowed_mentions=NO_PINGS)
        panel.message = sent if isinstance(sent, discord.Message) else await inter.original_response()

    # ---------- quick commands: one per log type (the panel above does all of this too)
    def can_set(inter):
        p = inter.user.guild_permissions
        return inter.user.id == inter.guild.owner_id or p.manage_guild or p.administrator

    async def quick_set(inter, key, channel):
        if ui.config_locked(inter):
            return await inter.response.send_message(embed=ui.error_card(ui.LOCKED_TEXT), ephemeral=True)
        if not can_set(inter):
            return await inter.response.send_message(embed=ui.error_card("You need Manage Server to use this."), ephemeral=True)
        c = C(inter.guild.id)
        e, f, name, sub, _, _ = CATEGORIES[key]
        if channel is None:
            c["channels"].pop(key, None)
        else:
            if not channel.permissions_for(inter.guild.me).send_messages:
                return await inter.response.send_message(embed=ui.error_card(f"I can't send messages in {channel.mention}."),
                                                         ephemeral=True)
            c["channels"][key] = channel.id
        save()
        lines = ([f"{ui.icon('cz_ok', '✅')}  Now logged in {channel.mention}", f"-# {sub}"] if channel else
                 [f"{ui.icon('cz_off', '🔴')}  Turned off", "-# Pick a channel again to turn it back on"])
        await inter.response.send_message(embed=ui.done_card(e, f, name, lines, inter.user,
                                                             ui.GREEN if channel else ui.RED, "CHILL ZONE  •  Logs"),
                                          ephemeral=True)

    def make_quick(key):
        e, f, name, sub, _, _ = CATEGORIES[key]

        async def cb(inter: discord.Interaction, channel: Optional[discord.TextChannel] = None):
            await quick_set(inter, key, channel)
        cb = app_commands.describe(channel="Where to send them (leave empty to turn them off)")(cb)
        return app_commands.Command(name=key, description=f"{name}: {sub}"[:100], callback=cb)

    for _key in CATEGORIES:
        logs_group.add_command(make_quick(_key))

    @logs_group.command(name="status", description="Which log goes where, at a glance")
    async def logs_status(inter: discord.Interaction):
        c = C(inter.guild.id)
        lines = [f"{ui.icon('cza_logs', '📜')}  **{ui.fancy('Server Logs')}**  ·  {'🟢 ON' if c['enabled'] else '🔴 OFF'}", ""]
        for key, (e, f, name, sub, _, _) in CATEGORIES.items():
            ch = inter.guild.get_channel(c["channels"].get(key) or 0)
            lines.append(f"{ui.icon(e, f)}  **{name}**  ›  {ch.mention if ch else '`off`'}")
        on = sum(1 for v in c["events"].values() if v)
        lines += ["", f"-# {on}/{len(c['events'])} events on  ·  {len(c['ignore_channels'])} channels and "
                      f"{len(c['ignore_users'])} members ignored  ·  change everything in `/logs setup`"]
        await inter.response.send_message(embed=ui.footer(discord.Embed(description="\n".join(lines), color=ui.BLUE),
                                                          "CHILL ZONE  •  Logs"), ephemeral=True)

    @logs_group.command(name="toggle", description="Turn all server logs on or off")
    @app_commands.describe(state="on or off")
    async def logs_toggle(inter: discord.Interaction, state: Literal["on", "off"]):
        if ui.config_locked(inter) or not can_set(inter):
            return await inter.response.send_message(embed=ui.error_card("You need Manage Server to use this."), ephemeral=True)
        C(inter.guild.id)["enabled"] = state == "on"
        save()
        await inter.response.send_message(embed=ui.done_card("cz_on" if state == "on" else "cz_off", "🟢",
                                                             f"Server Logs {state.title()}", [], inter.user,
                                                             ui.GREEN if state == "on" else ui.RED, "CHILL ZONE  •  Logs"),
                                          ephemeral=True)

    @logs_group.command(name="ignore", description="Stop (or start again) logging a channel or a member")
    @app_commands.describe(channel="A channel to ignore / un-ignore", member="A member to ignore / un-ignore")
    async def logs_ignore(inter: discord.Interaction, channel: Optional[discord.abc.GuildChannel] = None,
                          member: Optional[discord.Member] = None):
        if ui.config_locked(inter) or not can_set(inter):
            return await inter.response.send_message(embed=ui.error_card("You need Manage Server to use this."), ephemeral=True)
        if channel is None and member is None:
            return await inter.response.send_message(embed=ui.error_card("Pick a channel or a member."), ephemeral=True)
        c, lines = C(inter.guild.id), []
        for target, key in ((channel, "ignore_channels"), (member, "ignore_users")):
            if target is None:
                continue
            if target.id in c[key]:
                c[key].remove(target.id)
                lines.append(f"{ui.icon('cz_on', '🟢')}  {target.mention} is logged again")
            else:
                c[key].append(target.id)
                lines.append(f"{ui.icon('cz_off', '🔴')}  {target.mention} is ignored now")
        save()
        await inter.response.send_message(embed=ui.done_card("cz_scroll", "📜", "Log Ignore List", lines, inter.user,
                                                             None, "CHILL ZONE  •  Logs"), ephemeral=True,
                                          allowed_mentions=NO_PINGS)

    bot.tree.add_command(logs_group)
    print("📜 CHILL ZONE Server Logs loaded.")
