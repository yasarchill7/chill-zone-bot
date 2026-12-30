"""CHILL ZONE server templates: build a server's roles, categories and channels in one go.

/template link    a Discord server template link (discord.new/... or discord.com/template/...)
/template preset  a ready-made layout (10 styles: gaming, community, Tamil, esports, music, anime, creator…)
/template text    type or paste a layout:  # CATEGORY  ·  channel  ·  🔊 Voice | 4  ·  @Role
/template copy    copy the layout of another server you manage (the bot must be in it)
/template save    turn this server into a Discord template link you can share

Every source shows a preview first. Two ways to build:
  * Add what's missing  - creates the roles / categories / channels this server doesn't have yet
  * Rebuild layout      - also moves the channels you already have into the template's order
Nothing is ever deleted: old channels that aren't in the template are kept, below the new layout.
"""
import re

import discord
from discord import app_commands

import cz_ui as ui

_bot = None
MAX_CHANNELS = 150
NO_PINGS = discord.AllowedMentions.none()

# Layout text: "# CATEGORY", a channel per line, "v: name | limit" for voice, "@Role" lines for roles.
# Voice lines use "v:" so the emoji stays part of the channel name.
PRESETS = {
    "gaming": ("Gaming squad", """
@👑 Owner
@🛡️ Admin
@⚔️ Moderator
@🎮 Gamer
@🤖 Bots
# ╭── 📌 INFO ──╮
📜・rules
📢・announcements
👋・welcome
🎭・roles
# ╭── 💬 CHAT ──╮
💬・general
📸・media
😂・memes
🎬・clips
🤖・bot-commands
# ╭── 🎮 GAMES ──╮
🔫・valorant
🪖・bgmi
⛏️・minecraft
🔎・looking-for-group
# ╭── 🔊 VOICE ──╮
v: 🎧・General
v: 🔒・Private | 2
v: 👥・Duo | 2
v: 👥・Trio | 3
v: 👥・Squad | 4
v: 🎵・Music
v: 💤・AFK
"""),
    "community": ("Community", """
@👑 Owner
@🛡️ Admin
@🔨 Moderator
@💎 Booster
@🌟 Member
# ⋆｡˚ START HERE ˚｡⋆
📜︱rules
📢︱announcements
🎭︱self-roles
👋︱introductions
# ⋆｡˚ COMMUNITY ˚｡⋆
💬︱general
📸︱media
😂︱memes
💡︱suggestions
🎉︱events
🎁︱giveaways
# ⋆｡˚ VOICE ˚｡⋆
v: 🛋️︱Lounge
v: 🎮︱Gaming
v: 🎵︱Music
v: 🎤︱Stage | 25
"""),
    "chill": ("Chill hangout", """
@👑 Owner
@🛡️ Admin
@😎 Chill Crew
# ✦ WELCOME ✦
📜・rules
👋・welcome
# ✦ HANGOUT ✦
💬・chat
😂・tamil-memes
🎶・songs
📷・photos
🌙・late-night
# ✦ VOICE ✦
v: 😌・Chill Zone
v: 👥・Duo | 2
v: 👥・Trio | 3
v: 👥・Squad | 4
v: 🎵・Music
"""),
    "study": ("Study group", """
@👑 Owner
@📚 Mentor
@✏️ Student
# 📌 ─ INFO
📜┃rules
📢┃announcements
📚┃resources
# 📖 ─ STUDY
💬┃general
❓┃doubts
📝┃notes
📂┃assignments
⏰┃study-goals
# 🎧 ─ FOCUS ROOMS
v: 📚┃Library
v: 👥┃Group Study | 6
v: ✌️┃Duo Study | 2
v: ☕┃Break Room
"""),
    "tamil": ("Tamil community", """
@👑 Thalaivar
@🛡️ Admin
@⚔️ Moderator
@🔥 Thala Fans
@🌟 Thalapathy Fans
@🎵 Music Lovers
@💛 Member
# 🙏 ─ VANAKKAM ─ 🙏
📜・rules
👋・vanakkam
📢・announcements
🎭・pick-roles
# 💬 ─ ARATTAI ─ 💬
💬・general-chat
😂・tamil-memes
🎬・kollywood-talk
🏏・cricket-adda
🎶・song-requests
📸・photos
# 🎉 ─ FUN ─ 🎉
🎮・games
🎤・karaoke-talk
🎂・birthdays
# 🔊 ─ VOICE ─ 🔊
v: ☕・Tea Kadai
v: 🎵・Music Room
v: 🎮・Gaming
v: 👥・Duo | 2
v: 👥・Squad | 4
v: 🌙・Late Night Talks
"""),
    "esports": ("Esports & tournaments", """
@👑 Owner
@🏆 Organizer
@🛡️ Staff
@🎯 Team Captain
@⚔️ Player
@👀 Spectator
# ═══ 📌 HQ ═══
📜│rules
📢│announcements
🗓️│schedule
🏆│results
# ═══ ⚔️ SCRIMS ═══
🎯│scrim-requests
🔎│lfg
🤝│team-recruitment
📊│leaderboard
# ═══ 🏆 TOURNAMENT ═══
📝│registrations
🎟️│match-rooms
🎥│highlights
❓│help-desk
# ═══ 🎙️ TEAM VOICE ═══
v: 🎙️│Casters | 3
v: 🔴│Team Red | 5
v: 🔵│Team Blue | 5
v: 🟢│Team Green | 5
v: 🟡│Team Yellow | 5
v: 🏟️│Waiting Lobby
"""),
    "music": ("Music & radio", """
@👑 Owner
@🛡️ Admin
@🎧 DJ
@🎤 Singer
@🎵 Listener
# 🎶 ─ WELCOME ─ 🎶
📜・rules
📢・announcements
👋・welcome
# 🎧 ─ MUSIC ─ 🎧
🎶・song-requests
💿・now-playing
❤️・favourite-songs
📻・tamil-fm
🎼・playlists
# 🎤 ─ TALENT ─ 🎤
🎤・covers
🎹・producers
🗳️・song-battles
# 🔊 ─ LISTEN ─ 🔊
v: 📻・Radio 24/7
v: 🎧・Music Lounge
v: 🎤・Karaoke Stage
v: 🌙・Lo-fi Night
v: 👥・Duo | 2
"""),
    "anime": ("Anime club", """
@👑 Owner
@🛡️ Admin
@🗡️ Hashira
@🍥 Otaku
@🌸 Member
# ⛩️ ・ INFO ・ ⛩️
📜︰rules
📢︰announcements
🎭︰roles
# 🍥 ・ OTAKU ZONE ・ 🍥
💬︰general
📺︰currently-watching
📖︰manga-talk
🖼️︰fan-art
😂︰anime-memes
🏆︰top-10-debates
⚠️︰spoilers
# 🎮 ・ GAMES ・ 🎮
🎴︰anime-quiz
🎲︰waifu-husbando
# 🔊 ・ VOICE ・ 🔊
v: 🍜︰Ramen Shop
v: 📺︰Watch Party
v: 🎵︰Anime OST
v: 👥︰Duo | 2
"""),
    "creator": ("Creator & streamer", """
@👑 Creator
@🛡️ Moderator
@💎 Supporter
@🔔 Notify Squad
@👋 Fan
# 📌 ┊ INFO
📜┊rules
📢┊announcements
🔴┊going-live
🗓️┊stream-schedule
# 💬 ┊ COMMUNITY
💬┊chat
🎬┊clips
🖼️┊fan-art
💡┊video-ideas
🎁┊giveaways
# 💎 ┊ SUPPORTERS
💎┊supporter-chat
🎥┊behind-the-scenes
# 🔊 ┊ VOICE
v: 🔴┊Live Hangout
v: 🎮┊Play With Creator | 4
v: 🛋️┊Chill Room
v: 🎵┊Music
"""),
    "aesthetic": ("Aesthetic lounge", """
@🌙 Owner
@☁️ Admin
@🌸 Soft Mod
@🦋 Member
# ˚ ༘♡ ⋆｡˚ welcome ˚｡⋆ ♡ ༘ ˚
🌷・rules
🕊️・welcome
💌・announcements
# ˚ ༘♡ ⋆｡˚ lounge ˚｡⋆ ♡ ༘ ˚
☁️・chat
📷・pics
🎀・selfies
🎧・vibes
📝・journal
🌙・late-night
# ˚ ༘♡ ⋆｡˚ calls ˚｡⋆ ♡ ༘ ˚
v: ☕・cafe
v: 🌙・night sky
v: 🎧・music
v: 🦋・duo | 2
"""),
}


# ================================================================= layout =====
def norm(name):
    return "".join(ch for ch in (name or "").lower() if ch.isalnum())


def slug(name):
    out = re.sub(r"\s+", "-", name.strip().lower())
    return out[:100] or "channel"


def _ch(name, kind="text", limit=0, topic=None, nsfw=False, slowmode=0, bitrate=0, overwrites=None):
    return {"name": name[:100], "type": kind, "limit": int(limit or 0), "topic": topic, "nsfw": bool(nsfw),
            "slowmode": int(slowmode or 0), "bitrate": int(bitrate or 0), "overwrites": overwrites or []}


def parse_text(text, title="Typed layout"):
    """Layout text -> layout. # CATEGORY · channel · 🔊 Voice | 4 (or v: Voice | 4) · @Role"""
    layout = {"name": title, "roles": [], "cats": [], "loose": []}
    current = None
    for raw in (text or "").splitlines():
        line = raw.strip().lstrip("-•*>").strip()
        if not line:
            continue
        if line.startswith("@"):
            for part in line.split(","):
                part = part.strip().lstrip("@").strip()
                if part and part.lower() not in ("everyone", "here"):
                    layout["roles"].append({"tid": f"r{len(layout['roles']) + 1}", "name": part[:100], "color": 0,
                                            "hoist": False, "mentionable": False, "permissions": None})
            continue
        if line.startswith("#") and not line.startswith("#-"):
            name = line.lstrip("#").strip()
            if name:
                current = {"name": name[:100], "overwrites": [], "channels": []}
                layout["cats"].append(current)
            continue
        kind, limit = "text", 0
        low = line.lower()
        if line.startswith(("🔊", "🔈", "🔉")) or low.startswith(("v:", "voice:", "vc:")):
            kind = "voice"
            line = re.sub(r"^(🔊|🔈|🔉|v:|voice:|vc:)\s*", "", line, flags=re.I)
            m = re.search(r"[|·(]\s*(\d{1,2})\s*\)?\s*$", line)
            if m:
                limit = min(99, int(m.group(1)))
                line = line[:m.start()].strip()
        if line:
            (current["channels"] if current else layout["loose"]).append(_ch(line, kind, limit))
    return layout


_TYPES = {0: "text", 2: "voice", 5: "news", 13: "stage", 15: "forum", 16: "forum"}


def parse_template(data):
    """Discord template API data -> layout."""
    src = data.get("serialized_source_guild") or {}
    layout = {"name": data.get("name") or src.get("name") or "Template", "roles": [], "cats": [], "loose": []}
    for r in src.get("roles", []):
        if int(r.get("id", 0)) == 0 or r.get("name") == "@everyone":
            continue
        layout["roles"].append({"tid": int(r["id"]), "name": r.get("name", "role")[:100], "color": int(r.get("color") or 0),
                                "hoist": bool(r.get("hoist")), "mentionable": bool(r.get("mentionable")),
                                "permissions": int(r.get("permissions") or 0)})

    def ows(ch):
        return [{"tid": int(o["id"]), "type": int(o.get("type", 0)), "allow": int(o.get("allow") or 0),
                 "deny": int(o.get("deny") or 0)} for o in ch.get("permission_overwrites") or []]

    chans = sorted(src.get("channels", []), key=lambda c: (c.get("position") or 0, c.get("id") or 0))
    cats = {}
    for c in chans:
        if c.get("type") == 4:
            cats[c["id"]] = {"name": c.get("name", "category")[:100], "overwrites": ows(c), "channels": []}
            layout["cats"].append(cats[c["id"]])
    for c in chans:
        kind = _TYPES.get(c.get("type"))
        if kind is None:
            continue
        item = _ch(c.get("name", "channel"), kind, c.get("user_limit"), c.get("topic"), c.get("nsfw"),
                   c.get("rate_limit_per_user"), c.get("bitrate"), ows(c))
        parent = cats.get(c.get("parent_id"))
        (parent["channels"] if parent else layout["loose"]).append(item)
    return layout


def from_guild(guild):
    """A server the bot is in -> layout (roles, categories, channels, permission overwrites)."""
    layout = {"name": guild.name, "roles": [], "cats": [], "loose": []}
    for r in reversed(guild.roles):
        if r.is_default() or r.managed:
            continue
        layout["roles"].append({"tid": r.id, "name": r.name, "color": r.colour.value, "hoist": r.hoist,
                                "mentionable": r.mentionable, "permissions": r.permissions.value})

    def ows(ch):
        out = []
        for target, ow in ch.overwrites.items():
            if isinstance(target, discord.Role) and not target.managed:
                allow, deny = ow.pair()
                out.append({"tid": 0 if target.is_default() else target.id, "type": 0,
                            "allow": allow.value, "deny": deny.value})
        return out

    def item(ch):
        if isinstance(ch, discord.StageChannel):
            return _ch(ch.name, "stage", ch.user_limit, None, False, 0, ch.bitrate, ows(ch))
        if isinstance(ch, discord.VoiceChannel):
            return _ch(ch.name, "voice", ch.user_limit, None, False, 0, ch.bitrate, ows(ch))
        if isinstance(ch, discord.ForumChannel):
            return _ch(ch.name, "forum", 0, ch.topic, ch.nsfw, 0, 0, ows(ch))
        if isinstance(ch, discord.TextChannel):
            return _ch(ch.name, "news" if ch.is_news() else "text", 0, ch.topic, ch.nsfw, ch.slowmode_delay, 0, ows(ch))
        return None

    for cat, chans in guild.by_category():
        items = [x for x in (item(c) for c in chans) if x]
        if cat is None:
            layout["loose"] += items
        else:
            layout["cats"].append({"name": cat.name, "overwrites": ows(cat), "channels": items})
    return layout


def counts(layout):
    chans = layout["loose"] + [c for cat in layout["cats"] for c in cat["channels"]]
    voice = sum(1 for c in chans if c["type"] in ("voice", "stage"))
    return len(layout["roles"]), len(layout["cats"]), len(chans) - voice, voice


# ================================================================= build =====
def _voiceish(kind):
    return kind in ("voice", "stage")


def _find(guild, ch):
    want = norm(ch["name"])
    for c in guild.channels:
        if isinstance(c, discord.CategoryChannel):
            continue
        is_voice = isinstance(c, (discord.VoiceChannel, discord.StageChannel))
        if norm(c.name) == want and is_voice == _voiceish(ch["type"]):
            return c
    return None


async def build(guild, layout, rebuild, progress):
    me = guild.me
    perms = me.guild_permissions
    mask = discord.Permissions.all().value if perms.administrator else perms.value
    mask &= ~discord.Permissions(administrator=True).value          # never hand out Administrator from a template
    stats = {"roles_new": 0, "roles_kept": 0, "cats_new": 0, "ch_new": 0, "ch_moved": 0, "failed": [], "stripped": 0}
    reason = "CHILL ZONE template"
    done, total = 0, sum(counts(layout)[:2]) + sum(counts(layout)[2:])

    async def tick(force=False):
        nonlocal done
        done += 1
        if force or done % 4 == 0:
            await progress(done, total)

    # roles
    rolemap = {0: guild.default_role}
    have = {norm(r.name): r for r in guild.roles}
    for r in layout["roles"]:
        found = have.get(norm(r["name"]))
        if found:
            rolemap[r["tid"]] = found
            stats["roles_kept"] += 1
        else:
            wanted = r["permissions"]
            kw = {"name": r["name"], "colour": discord.Colour(r["color"] or 0), "hoist": r["hoist"],
                  "mentionable": r["mentionable"], "reason": reason}
            if wanted is not None:
                if wanted & ~mask:
                    stats["stripped"] += 1
                kw["permissions"] = discord.Permissions(wanted & mask)
            try:
                role = await guild.create_role(**kw)
                rolemap[r["tid"]] = have[norm(r["name"])] = role
                stats["roles_new"] += 1
            except discord.HTTPException as e:
                stats["failed"].append(f"role {r['name']}: {e.text or e.status}"[:90])
        await tick()

    def overwrites(items):
        out = {}
        for o in items:
            target = rolemap.get(o["tid"])
            if target is None or o["type"] != 0:
                continue
            out[target] = discord.PermissionOverwrite.from_pair(discord.Permissions(o["allow"] & mask),
                                                                discord.Permissions(o["deny"] & mask))
        return out

    async def make(ch, category):
        ows = overwrites(ch["overwrites"])
        kind = ch["type"]
        common = {"category": category, "reason": reason}
        try:
            for attempt in (ows, None):            # if the permissions can't be set, make it without them
                try:
                    if kind in ("voice", "stage"):
                        if kind == "stage" and "COMMUNITY" in guild.features:
                            return await guild.create_stage_channel(ch["name"], overwrites=attempt or {}, **common)
                        kw = {"user_limit": min(99, ch["limit"])}
                        if ch["bitrate"]:
                            kw["bitrate"] = max(8000, min(int(guild.bitrate_limit), ch["bitrate"]))
                        return await guild.create_voice_channel(ch["name"], overwrites=attempt or {}, **common, **kw)
                    if kind == "forum":
                        try:
                            return await guild.create_forum(ch["name"], overwrites=attempt or {}, topic=ch["topic"] or None,
                                                            **common)
                        except discord.HTTPException:
                            pass
                    return await guild.create_text_channel(slug(ch["name"]), overwrites=attempt or {},
                                                           topic=(ch["topic"] or None), nsfw=ch["nsfw"],
                                                           slowmode_delay=min(21600, ch["slowmode"]), **common)
                except discord.Forbidden:
                    if attempt is None:
                        raise
        except discord.HTTPException as e:
            stats["failed"].append(f"#{ch['name']}: {e.text or e.status}"[:90])
        return None

    order = []                                   # (category or None, [channels]) in template order
    cats_have = {norm(c.name): c for c in guild.categories}
    budget = MAX_CHANNELS
    plan = [(None, layout["loose"])] + [(cat, cat["channels"]) for cat in layout["cats"]]
    for cat, chans in plan:
        cat_obj = None
        if cat is not None:
            cat_obj = cats_have.get(norm(cat["name"]))
            if cat_obj is None and budget > 0:
                try:
                    try:
                        cat_obj = await guild.create_category(cat["name"], overwrites=overwrites(cat["overwrites"]),
                                                              reason=reason)
                    except discord.Forbidden:
                        cat_obj = await guild.create_category(cat["name"], reason=reason)
                except discord.HTTPException as e:
                    stats["failed"].append(f"category {cat['name']}: {e.text or e.status}"[:90])
                if cat_obj:
                    cats_have[norm(cat["name"])] = cat_obj
                    stats["cats_new"] += 1
                    budget -= 1
            await tick()
        placed = []
        for ch in chans:
            existing = _find(guild, ch)
            if existing is not None:
                placed.append(existing)
                if rebuild and existing.category != cat_obj:
                    stats["ch_moved"] += 1
            elif budget > 0:
                made = await make(ch, cat_obj)
                if made:
                    placed.append(made)
                    stats["ch_new"] += 1
                    budget -= 1
            await tick()
        order.append((cat_obj, placed))

    if rebuild:                                  # one call puts everything in the template's order
        payload, seen = [], set()
        for cat_obj, _ in order:
            if cat_obj is not None and cat_obj.id not in seen:
                seen.add(cat_obj.id)
                payload.append({"id": cat_obj.id, "position": len(payload)})
        for cat_obj, placed in order:
            for j, ch in enumerate(placed):
                if ch.id in seen:
                    continue
                seen.add(ch.id)
                payload.append({"id": ch.id, "position": j, "parent_id": cat_obj.id if cat_obj else None,
                                "lock_permissions": False})
        try:
            await guild._state.http.bulk_channel_update(guild.id, payload, reason=reason)
        except discord.HTTPException as e:
            stats["failed"].append(f"reorder: {e.text or e.status}"[:90])
    await progress(total, total)
    return stats


# ================================================================= panel =====
def _icon_for(kind):
    return {"voice": ("cz_speaker", "🔊"), "stage": ("cz_megaphone", "📣"), "forum": ("cz_list", "📋"),
            "news": ("cz_megaphone", "📣")}.get(kind, ("cz_hash", "#️⃣"))


def preview_lines(layout):
    out = []
    shown = 0

    def chan_text(c):
        lim = f" ({c['limit']})" if c["limit"] and _voiceish(c["type"]) else ""
        return f"{ui.icon(*_icon_for(c['type']))} {c['name']}{lim}"
    if layout["loose"]:
        out.append("-# " + "  ·  ".join(chan_text(c) for c in layout["loose"][:8]))
    for cat in layout["cats"]:
        if shown >= 12:
            out.append(f"-# …and {len(layout['cats']) - shown} more categories")
            break
        shown += 1
        names = cat["channels"][:8]
        more = f"  ·  +{len(cat['channels']) - 8}" if len(cat["channels"]) > 8 else ""
        out.append(f"**{cat['name'][:60]}**")
        out.append("-# " + ("  ·  ".join(chan_text(c) for c in names) + more if names else "empty"))
    return out


class TemplatePanel(discord.ui.LayoutView):
    def __init__(self, guild, user, layout, source):
        super().__init__(timeout=900)
        self.guild, self.user, self.layout, self.source = guild, user, layout, source
        self.rebuild, self.busy, self.result, self.message = False, False, None, None
        self.build_view()

    def head(self, sub):
        return discord.ui.TextDisplay(f"## {ui.icon('cz_server', '🏗️')}  {ui.fancy('SERVER TEMPLATE')}\n-# {sub}")

    def build_view(self, status=None):
        self.clear_items()
        roles, cats, text, voice = counts(self.layout)
        box = discord.ui.Container(accent_colour=ui.accent(self.guild))
        box.add_item(self.head(self.source))
        box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.large))
        box.add_item(discord.ui.TextDisplay(
            f"{ui.icon('cz_name', '🏷️')}  **Template**  ›  {self.layout['name'][:80]}\n"
            f"{ui.icon('cz_crown', '👑')}  **Roles**  ›  {roles}\n"
            f"{ui.icon('cz_list', '📁')}  **Categories**  ›  {cats}\n"
            f"{ui.icon('cz_hash', '#️⃣')}  **Text channels**  ›  {text}\n"
            f"{ui.icon('cz_speaker', '🔊')}  **Voice channels**  ›  {voice}"))
        box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
        box.add_item(discord.ui.TextDisplay("\n".join(preview_lines(self.layout)) or "-# Nothing in this template"))
        box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
        if self.result is not None:
            box.add_item(discord.ui.TextDisplay(self.result))
            self.add_item(box)
            return
        if status:
            box.add_item(discord.ui.TextDisplay(status))
            self.add_item(box)
            return
        mode = discord.ui.Select(options=[
            discord.SelectOption(label="Add what's missing", value="add", default=not self.rebuild,
                                 description="Create only what this server doesn't have", emoji=ui.emoji("cz_join", "➕")),
            discord.SelectOption(label="Rebuild layout", value="rebuild", default=self.rebuild,
                                 description="Also move your channels into the template's order",
                                 emoji=ui.emoji("cz_reset", "🔄"))])
        mode.callback = self.set_mode
        box.add_item(discord.ui.ActionRow(mode))
        go = discord.ui.Button(label="Build", style=discord.ButtonStyle.success, emoji=ui.emoji("cz_ok", "✅"))
        go.callback = self.go
        stop = discord.ui.Button(label="Cancel", style=discord.ButtonStyle.secondary, emoji=ui.emoji("cz_x", "❌"))
        stop.callback = self.cancel
        box.add_item(discord.ui.ActionRow(go, stop))
        box.add_item(discord.ui.TextDisplay("-# Nothing is deleted  ·  channels you already have are kept"))
        self.add_item(box)

    async def interaction_check(self, inter):
        if inter.user.id == self.user.id:
            return True
        await inter.response.send_message(embed=ui.error_card("Only the person who opened this can use it."), ephemeral=True)
        return False

    async def set_mode(self, inter):
        self.rebuild = inter.data.get("values", ["add"])[0] == "rebuild"
        self.build_view()
        await inter.response.edit_message(view=self)

    async def cancel(self, inter):
        self.result = f"{ui.icon('cz_x', '❌')}  **Cancelled**  ›  nothing changed"
        self.build_view()
        self.stop()
        await inter.response.edit_message(view=self)

    async def go(self, inter):
        if self.busy:
            return await inter.response.defer()
        missing = [n for n, ok in (("Manage Channels", self.guild.me.guild_permissions.manage_channels),
                                   ("Manage Roles", self.guild.me.guild_permissions.manage_roles)) if not ok]
        if missing:
            return await inter.response.send_message(embed=ui.error_card(
                "I need **" + "** and **".join(missing) + "** to build. Give my role those permissions and try again."),
                ephemeral=True)
        self.busy = True
        self.build_view(f"{ui.icon('cz_timer', '⏳')}  **Building**  ›  starting…")
        await inter.response.edit_message(view=self)
        message = await inter.original_response()

        async def progress(done, total):
            self.build_view(f"{ui.icon('cz_timer', '⏳')}  **Building**  ›  {min(done, total)}/{total}")
            try:
                await message.edit(view=self)
            except discord.HTTPException:
                pass
        try:
            stats = await build(self.guild, self.layout, self.rebuild, progress)
        except Exception as error:
            print(f"[template] build failed in {self.guild.name}: {error!r}")
            stats = None
        if stats is None:
            self.result = (f"{ui.icon('cz_error', '❌')}  **Build stopped**  ›  something went wrong\n"
                           "-# Check my permissions (and that no security bot quarantined me), then try again")
        else:
            lines = [f"{ui.icon('cz_ok', '✅')}  **Done**  ›  {'layout rebuilt' if self.rebuild else 'missing parts added'}",
                     f"{ui.icon('cz_crown', '👑')}  **Roles made**  ›  {stats['roles_new']}"
                     + (f"  ·  {stats['roles_kept']} already here" if stats["roles_kept"] else ""),
                     f"{ui.icon('cz_list', '📁')}  **Categories made**  ›  {stats['cats_new']}",
                     f"{ui.icon('cz_hash', '#️⃣')}  **Channels made**  ›  {stats['ch_new']}"]
            if self.rebuild:
                lines.append(f"{ui.icon('cz_move', '↔️')}  **Channels moved**  ›  {stats['ch_moved']}")
            if stats["stripped"]:
                lines.append(f"-# {stats['stripped']} role(s) got fewer permissions: I can't give powers I don't have, "
                             "and never Administrator")
            if stats["failed"]:
                lines.append(f"{ui.icon('cz_warn', '⚠️')}  **Skipped**  ›  {len(stats['failed'])}")
                lines += [f"-# {f}" for f in stats["failed"][:5]]
            lines.append("-# Old channels that aren't in the template are still here, below the new layout")
            self.result = "\n".join(lines)
        self.build_view()
        self.stop()
        try:
            await message.edit(view=self)
        except discord.HTTPException:
            pass


async def open_panel(inter, layout, source):
    total = sum(counts(layout)[1:])
    if total == 0 and not layout["roles"]:
        return await _fail(inter, "That template is empty.")
    if total > MAX_CHANNELS:
        source += f"  ·  only the first {MAX_CHANNELS} will be made"
    panel = TemplatePanel(inter.guild, inter.user, layout, source)
    if inter.response.is_done():
        panel.message = await inter.followup.send(view=panel, wait=True, allowed_mentions=NO_PINGS)
    else:
        await inter.response.send_message(view=panel, allowed_mentions=NO_PINGS)


async def _fail(inter, text):
    kw = {"embed": ui.error_card(text), "ephemeral": True}
    if inter.response.is_done():
        await inter.followup.send(**kw)
    else:
        await inter.response.send_message(**kw)


def _allowed(inter):
    p = inter.user.guild_permissions
    return inter.user.id == inter.guild.owner_id or p.administrator


# ================================================================ commands =====
template_g = app_commands.Group(name="template", description="Build this server from a template, preset, layout or another server",
                                guild_only=True, default_permissions=discord.Permissions(administrator=True))


@template_g.command(name="link", description="Build from a Discord server template link (discord.new/…)")
@app_commands.describe(link="The template link or code")
async def t_link(inter: discord.Interaction, link: str):
    if not _allowed(inter):
        return await _fail(inter, "Only the server owner or an Administrator can build from a template.")
    m = re.search(r"(?:discord\.new/|discord(?:app)?\.com/template/)?([A-Za-z0-9]{6,32})\s*/?$", link.strip())
    if not m:
        return await _fail(inter, "That doesn't look like a template link. It looks like **discord.new/AbCd1234**.")
    await inter.response.defer()
    try:
        data = await _bot.http.get_template(m.group(1))
    except discord.NotFound:
        return await _fail(inter, "I couldn't find that template. Check the link (old templates can expire).")
    except discord.HTTPException as e:
        return await _fail(inter, f"Discord didn't give me that template ({e.status}). Try again in a bit.")
    await open_panel(inter, parse_template(data), "From a Discord template link")


@template_g.command(name="preset", description="Build from a ready-made layout")
@app_commands.describe(style="Which layout")
@app_commands.choices(style=[app_commands.Choice(name=v[0], value=k) for k, v in PRESETS.items()])
async def t_preset(inter: discord.Interaction, style: app_commands.Choice[str]):
    if not _allowed(inter):
        return await _fail(inter, "Only the server owner or an Administrator can build from a template.")
    name, text = PRESETS[style.value]
    await open_panel(inter, parse_text(text, name), "Ready-made preset")


class LayoutModal(discord.ui.Modal):
    def __init__(self):
        super().__init__(title="Type your server layout", timeout=900)
        self.box = discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=4000,
                                        placeholder="@Admin\n# INFO\n📜・rules\n# CHAT\n💬・general\n# VOICE\nv: 👥・Duo | 2\nv: 👥・Squad | 4")
        self.add_item(discord.ui.Label(text="Layout", description="# category  ·  channel  ·  v: voice | limit  ·  @role",
                                       component=self.box))

    async def on_submit(self, inter):
        layout = parse_text(self.box.value)
        await open_panel(inter, layout, "From your typed layout")


@template_g.command(name="text", description="Type a layout: # category, channel, v: voice | limit, @role")
async def t_text(inter: discord.Interaction):
    if not _allowed(inter):
        return await _fail(inter, "Only the server owner or an Administrator can build from a template.")
    await inter.response.send_modal(LayoutModal())


async def _servers(inter: discord.Interaction, current: str):
    out = []
    for g in _bot.guilds:
        if g.id == inter.guild_id:
            continue
        m = g.get_member(inter.user.id)
        if m and (m.guild_permissions.manage_guild or g.owner_id == m.id) and current.lower() in g.name.lower():
            out.append(app_commands.Choice(name=g.name[:100], value=str(g.id)))
    return out[:25]


@template_g.command(name="copy", description="Copy the layout of another server you manage")
@app_commands.describe(server="A server you manage (I must be in it)")
@app_commands.autocomplete(server=_servers)
async def t_copy(inter: discord.Interaction, server: str):
    if not _allowed(inter):
        return await _fail(inter, "Only the server owner or an Administrator can build from a template.")
    g = _bot.get_guild(int(server)) if server.isdigit() else None
    m = g.get_member(inter.user.id) if g else None
    if g is None or m is None or not (m.guild_permissions.manage_guild or g.owner_id == m.id):
        return await _fail(inter, "Pick a server from the list: one I'm in where you have Manage Server.")
    if g.id == inter.guild_id:
        return await _fail(inter, "That's this server. Pick another one.")
    await open_panel(inter, from_guild(g), f"Copied from {g.name}")


@template_g.command(name="save", description="Turn this server into a Discord template link you can share")
async def t_save(inter: discord.Interaction):
    if not _allowed(inter):
        return await _fail(inter, "Only the server owner or an Administrator can save a template.")
    if not inter.guild.me.guild_permissions.manage_guild:
        return await _fail(inter, "I need **Manage Server** to make a template.")
    await inter.response.defer()
    try:
        existing = await inter.guild.templates()
        if existing:
            tpl = await existing[0].sync()
            made = "updated"
        else:
            tpl = await inter.guild.create_template(name=inter.guild.name[:100], description="Made with CHILL ZONE BOT")
            made = "made"
    except discord.HTTPException as e:
        return await _fail(inter, f"Discord didn't let me make the template ({e.status}).")
    url = f"https://discord.new/{tpl.code}"
    link = discord.ui.Button(style=discord.ButtonStyle.link, label="Open template", url=url, emoji=ui.emoji("cz_link", "🔗"))
    view = ui.neon_view(inter.guild, "cz_server", "🏗️", "Template saved", f"Template {made}", [
        f"{ui.icon('cz_link', '🔗')}  **Link**  ›  {url}",
        f"{ui.icon('cz_copy', '📋')}  **Use it**  ›  `/template link` in any server",
        "-# Copies roles, categories, channels and permissions  ·  not messages or members",
        discord.ui.ActionRow(link)])
    await inter.followup.send(view=view)


def setup(bot):
    global _bot
    if getattr(bot, "_chill_templates", False):
        return
    bot._chill_templates = True
    _bot = bot
    bot.tree.add_command(template_g)
    print("🏗️ Server templates loaded (/template).")
