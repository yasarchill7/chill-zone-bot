"""CHILL ZONE Stats: one /stats command with every leaderboard and number of the server.

bot.py loads it with:
    import stats
    stats.setup_stats(bot)

It counts messages, voice time, joins / leaves, channels, hours and emojis per day (kept 60 days) in
server_stats.json, and reads what the other modules already save: invites (welcome), all-time voice time and
music (music_extras), levels, game points (fun) and bumps.

/stats server · me · messages · voice · vcnow · invites · inviter · whoinvited · invitecodes · joins
       channels · activity · emojis · levels · games · music · bumps · roles · boosters · members
"""
import asyncio
import json
import os
import re
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Optional

import discord
from discord import app_commands

import cz_ui as ui

DATA_FILE = "server_stats.json"
KEEP_DAYS = 60
TZ = 5.5                                   # days start at midnight India time
NO_PINGS = discord.AllowedMentions.none()
TEAL = discord.Colour.from_rgb(0, 200, 210)
EMOJI_RE = re.compile(r"<a?:\w{2,32}:\d{15,22}>|[\U0001F300-\U0001FAFF\u2600-\u27BF]")
class _Medals:                 # neon medals, looked up when used (icons load after start)
    def __getitem__(self, i):
        return [ui.icon("cz_gold", "🥇"), ui.icon("cz_silver", "🥈"), ui.icon("cz_bronze", "🥉")][i]

    def __len__(self):
        return 3


MEDALS = _Medals()

_bot = None
data = {}
_voice_live = {}                           # (guild, user) -> start time
_dirty = {"v": False}


# ================================================================ storage =====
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
            json.dump(data, f, separators=(",", ":"), ensure_ascii=False)
        os.replace(tmp, DATA_FILE)
        _dirty["v"] = False
    except OSError as exc:
        print(f"[stats] couldn't save: {exc}")


def today(offset=0):
    return (datetime.now(timezone.utc) + timedelta(hours=TZ) - timedelta(days=offset)).strftime("%Y-%m-%d")


def gd(guild_id):
    g = data.setdefault(str(guild_id), {})
    g.setdefault("since", time.time())
    g.setdefault("days", {})
    g.setdefault("msgs", {})               # all-time messages per member
    g.setdefault("emojis", {})
    return g


def day(guild_id, key=None):
    d = gd(guild_id)["days"].setdefault(key or today(), {})
    for k in ("m", "c", "v", "h"):
        d.setdefault(k, {})
    d.setdefault("j", 0)
    d.setdefault("l", 0)
    return d


def prune():
    cutoff = today(KEEP_DAYS)
    for g in data.values():
        for k in [k for k in g.get("days", {}) if k < cutoff]:
            g["days"].pop(k, None)


def period_days(period):
    return {"today": 1, "week": 7, "month": 30}.get(period)


def sum_days(guild_id, field, period):
    """Counter of `field` (m = messages per member, c = per channel, v = voice seconds, h = per hour) over a period."""
    out = Counter()
    n = period_days(period) or KEEP_DAYS
    for i in range(n):
        d = gd(guild_id)["days"].get(today(i))
        if d:
            out.update({k: v for k, v in d.get(field, {}).items()})
    return out


# =============================================================== tracking =====
async def on_message(message):
    if message.guild is None or message.author.bot:
        return
    g = gd(message.guild.id)
    d = day(message.guild.id)
    uid, cid = str(message.author.id), str(getattr(message.channel, "parent_id", None) or message.channel.id)
    d["m"][uid] = d["m"].get(uid, 0) + 1
    d["c"][cid] = d["c"].get(cid, 0) + 1
    hour = str((datetime.now(timezone.utc) + timedelta(hours=TZ)).hour)
    d["h"][hour] = d["h"].get(hour, 0) + 1
    g["msgs"][uid] = g["msgs"].get(uid, 0) + 1
    for e in EMOJI_RE.findall(message.content or "")[:10]:
        g["emojis"][e] = g["emojis"].get(e, 0) + 1
    _dirty["v"] = True


def _voice_stop(guild_id, user_id):
    start = _voice_live.pop((guild_id, user_id), None)
    if start is None:
        return
    d = day(guild_id)
    uid = str(user_id)
    d["v"][uid] = d["v"].get(uid, 0) + int(time.time() - start)
    _dirty["v"] = True


def counts(state):
    return state.channel is not None and state.channel != state.channel.guild.afk_channel


async def on_voice(member, before, after):
    if member.bot:
        return
    key = (member.guild.id, member.id)
    if counts(after) and key not in _voice_live:
        _voice_live[key] = time.time()
    elif not counts(after):
        _voice_stop(*key)


async def on_join(member):
    if not member.bot:
        day(member.guild.id)["j"] += 1
        _dirty["v"] = True


async def on_leave(member):
    if not member.bot:
        day(member.guild.id)["l"] += 1
        _dirty["v"] = True


async def tick():
    await _bot.wait_until_ready()
    for guild in _bot.guilds:                          # count people already in voice after a restart
        for ch in guild.voice_channels + guild.stage_channels:
            if ch != guild.afk_channel:
                for m in ch.members:
                    if not m.bot:
                        _voice_live.setdefault((guild.id, m.id), time.time())
    last_day = today()
    while not _bot.is_closed():
        await asyncio.sleep(60)
        if today() != last_day:                        # midnight: close today's voice time, start a new day
            now = time.time()
            for (gid, uid), start in list(_voice_live.items()):
                d = gd(gid)["days"].setdefault(last_day, {"m": {}, "c": {}, "v": {}, "h": {}, "j": 0, "l": 0})
                d["v"][str(uid)] = d["v"].get(str(uid), 0) + int(now - start)
                _voice_live[(gid, uid)] = now
            last_day = today()
            prune()
            _dirty["v"] = True
        if _dirty["v"]:
            await asyncio.to_thread(_save)


def live_voice(guild_id):
    now = time.time()
    return Counter({str(uid): int(now - start) for (gid, uid), start in _voice_live.items() if gid == guild_id})


# ================================================================ helpers =====
def ago(seconds):
    seconds = int(seconds)
    parts = []
    for size, unit in ((86400, "d"), (3600, "h"), (60, "m")):
        if seconds >= size:
            parts.append(f"{seconds // size}{unit}")
            seconds %= size
    return " ".join(parts[:2]) or "< 1m"


def bar(value, best, width=10):
    full = max(1, round(width * value / best)) if best and value else 0
    return "▰" * full + "▱" * (width - full)


def card(icon_name, fallback, head, sub, lines, colour=TEAL, thumb=None, foot="Stats"):
    body = [f"{ui.icon(icon_name, fallback)}  **{ui.fancy(head.upper())}**", f"-# {sub}" if sub else None, "", *lines]
    e = discord.Embed(description="\n".join(l for l in body if l is not None)[:4000], color=colour)
    if thumb:
        e.set_thumbnail(url=thumb)
    return ui.footer(e, f"CHILL ZONE  •  {foot}")


def board(guild, counter, fmt, you=None, limit=10, need_member=True):
    """Ranked lines with medals and bars. counter: {id: value}."""
    items = [(int(k), v) for k, v in counter.items() if v and (not need_member or guild.get_member(int(k)))]
    items.sort(key=lambda kv: kv[1], reverse=True)
    best = items[0][1] if items else 0
    lines = []
    for i, (uid, v) in enumerate(items[:limit]):
        place = MEDALS[i] if i < 3 else f"`{i + 1:>2}.`"
        lines.append(f"{place}  <@{uid}>  ›  **{fmt(v)}**\n-# {bar(v, best)}")
    if you is not None:
        pos = next((i for i, (uid, _) in enumerate(items) if uid == you), None)
        val = counter.get(str(you), counter.get(you, 0))
        lines += ["", f"{ui.icon('cz_user', '👤')}  **You**  ›  " + (f"#{pos + 1}  ·  **{fmt(val)}**" if pos is not None
                                                                      else "not on the board yet")]
    return lines


PERIODS = [app_commands.Choice(name="Today", value="today"), app_commands.Choice(name="Last 7 days", value="week"),
           app_commands.Choice(name="Last 30 days", value="month"), app_commands.Choice(name="All time", value="all")]
PERIOD_NAME = {"today": "today", "week": "last 7 days", "month": "last 30 days", "all": "all time"}


def invites_api():
    return getattr(_bot, "_cz_invites", None)


def tracked_since(guild_id):
    return f"<t:{int(gd(guild_id)['since'])}:D>"


# ================================================================ /stats =====
stats_g = app_commands.Group(name="stats", description="Server stats & leaderboards: invites, voice, messages…",
                             guild_only=True)


@stats_g.command(name="server", description="Everything about this server in one card")
async def s_server(inter: discord.Interaction):
    g = inter.guild
    humans = sum(1 for m in g.members if not m.bot)
    in_vc = sum(1 for ch in g.voice_channels + g.stage_channels for m in ch.members if not m.bot)
    t, w = day(g.id), [gd(g.id)["days"].get(today(i), {}) for i in range(7)]
    msgs_t, msgs_w = sum(t["m"].values()), sum(sum(d.get("m", {}).values()) for d in w)
    voice_t = sum(t["v"].values()) + sum(live_voice(g.id).values())
    joins_w, leaves_w = sum(d.get("j", 0) for d in w), sum(d.get("l", 0) for d in w)
    lines = [
        f"{ui.icon('cz_people', '👥')}  **Members**  ›  **{g.member_count:,}**  ·  {humans:,} people  ·  {g.member_count - humans:,} bots",
        f"{ui.icon('cz_boost', '💎')}  **Boosts**  ›  **{g.premium_subscription_count}**  ·  level {g.premium_tier}",
        f"{ui.icon('cz_hash', '#️⃣')}  **Channels**  ›  **{len(g.text_channels)}** text  ·  {len(g.voice_channels)} voice",
        f"{ui.icon('cz_name', '🏷️')}  **Roles**  ›  **{len(g.roles) - 1}**",
        f"{ui.icon('cz_smile', '😀')}  **Emojis**  ›  **{len(g.emojis)}**",
        "",
        f"{ui.icon('cz_bio', '💬')}  **Messages today**  ›  **{msgs_t:,}**",
        f"{ui.icon('cz_list', '📋')}  **Messages 7 days**  ›  **{msgs_w:,}**",
        f"{ui.icon('cz_headset', '🎧')}  **Voice today**  ›  **{ago(voice_t)}**",
        f"{ui.icon('cz_speaker', '🔊')}  **In VC now**  ›  **{in_vc}**",
        f"{ui.icon('cz_join', '📥')}  **Joined 7 days**  ›  **{joins_w}**",
        f"{ui.icon('cz_leave', '📤')}  **Left 7 days**  ›  **{leaves_w}**",
        "",
        f"{ui.icon('cz_crown', '👑')}  **Owner**  ›  <@{g.owner_id}>",
        f"{ui.icon('cz_timer', '⏱️')}  **Created**  ›  <t:{int(g.created_at.timestamp())}:D>",
        f"-# Counting since {tracked_since(g.id)}",
    ]
    await inter.response.send_message(embed=card("cz_server", "📊", g.name[:40], "server overview", lines,
                                                 thumb=g.icon.url if g.icon else None), allowed_mentions=NO_PINGS)


@stats_g.command(name="me", description="Your stats (or someone's): messages, voice, invites, level, games…")
@app_commands.describe(member="Whose stats (default: you)")
async def s_me(inter: discord.Interaction, member: Optional[discord.Member] = None):
    m = member or inter.user
    g, uid = inter.guild, str(m.id)
    msgs_t = day(g.id)["m"].get(uid, 0)
    msgs_w = sum_days(g.id, "m", "week").get(uid, 0)
    msgs_all = gd(g.id)["msgs"].get(uid, 0)
    rank_msgs = sorted(gd(g.id)["msgs"].values(), reverse=True).index(msgs_all) + 1 if msgs_all else None
    vc_week = sum_days(g.id, "v", "week").get(uid, 0) + live_voice(g.id).get(uid, 0)
    vc_all = 0
    try:
        import music_extras
        vc_all = int(music_extras._vc_totals(g.id).get(m.id, 0))
    except Exception:
        pass
    lines = [f"{ui.icon('cz_bio', '💬')}  **Messages**  ›  **{msgs_all:,}**" + (f"  ·  rank #{rank_msgs}" if rank_msgs else ""),
             f"-# today {msgs_t:,}  ·  7 days {msgs_w:,}",
             f"{ui.icon('cz_headset', '🎧')}  **Voice**  ›  **{ago(vc_all)}**"
             + ("  ·  in VC now" if (g.id, m.id) in _voice_live else ""),
             f"-# 7 days {ago(vc_week)}"]
    api = invites_api()
    if api:
        n = api["guild"](g.id)["count"].get(uid, {})
        by = api["guild"](g.id)["by"].get(uid)
        lines.append(f"{ui.icon('cz_mail', '📨')}  **Invites**  ›  **{api['real'](g.id, m.id)}**")
        lines.append(f"-# joined {n.get('joins', 0)}  ·  left {n.get('left', 0)}"
                     + (f"  ·  bonus {n['bonus']}" if n.get("bonus") else "") + (f"  ·  invited by <@{by}>" if by else ""))
    try:
        import levels
        u = levels.gdata(g.id)["users"].get(uid)
        if u and u.get("xp"):
            lvl = levels.level_of(u["xp"])[0]
            lines.append(f"{ui.icon('cz_spark', '📈')}  **Level**  ›  **{lvl}**  ·  {u['xp']:,} XP")
    except Exception:
        pass
    try:
        import fun
        p = fun.gdata(g.id)["points"].get(uid)
        if p:
            lines.append(f"{ui.icon('cz_crown', '🎮')}  **Games**  ›  **{p['pts']}** points  ·  {p.get('wins', 0)} wins")
        r = fun.gdata(g.id)["rel"].get(uid)
        if r:
            lines.append(f"{ui.icon('cz_like', '💞')}  **{'Married to' if r['type'] == 'married' else 'Dating'}**  ›  <@{r['with']}>")
    except Exception:
        pass
    try:
        import music_extras
        req = music_extras.stats.get(str(g.id), {}).get(uid, 0)
        if req:
            lines.append(f"{ui.icon('cz_play', '🎵')}  **Songs requested**  ›  **{req}**")
    except Exception:
        pass
    try:
        import bump
        b = bump.data.get(str(g.id), {}).get("counts", {}).get(uid, 0)
        if b:
            lines.append(f"{ui.icon('cz_timer', '⏰')}  **Bumps**  ›  **{b}**")
    except Exception:
        pass
    lines += ["", f"{ui.icon('cz_join', '📅')}  **Joined**  ›  <t:{int(m.joined_at.timestamp())}:R>" if m.joined_at else None,
              f"{ui.icon('cz_user', '👤')}  **Account made**  ›  <t:{int(m.created_at.timestamp())}:R>",
              f"{ui.icon('cz_name', '🏷️')}  **Top role**  ›  {m.top_role.mention if not m.top_role.is_default() else 'none'}"]
    await inter.response.send_message(embed=card("cz_user", "👤", m.display_name[:40], "member stats",
                                                 [l for l in lines if l is not None], thumb=m.display_avatar.url),
                                      allowed_mentions=NO_PINGS)


@stats_g.command(name="messages", description="Top chatters")
@app_commands.describe(period="Which time")
@app_commands.choices(period=PERIODS)
async def s_messages(inter: discord.Interaction, period: Optional[app_commands.Choice[str]] = None):
    p = period.value if period else "week"
    counter = Counter(gd(inter.guild.id)["msgs"]) if p == "all" else sum_days(inter.guild.id, "m", p)
    lines = board(inter.guild, counter, lambda v: f"{v:,} msgs", inter.user.id)
    await inter.response.send_message(embed=card("cz_bio", "💬", "Top Chatters", f"{PERIOD_NAME[p]}  ·  {sum(counter.values()):,} messages",
                                                 lines or ["-# No messages counted yet"]), allowed_mentions=NO_PINGS)


@stats_g.command(name="voice", description="Most time in voice channels")
@app_commands.describe(period="Which time")
@app_commands.choices(period=PERIODS)
async def s_voice(inter: discord.Interaction, period: Optional[app_commands.Choice[str]] = None):
    p = period.value if period else "week"
    if p == "all":
        try:
            import music_extras
            counter = Counter({str(k): int(v) for k, v in music_extras._vc_totals(inter.guild.id).items()})
        except Exception:
            counter = Counter()
    else:
        counter = sum_days(inter.guild.id, "v", p) + live_voice(inter.guild.id)
    lines = board(inter.guild, counter, ago, inter.user.id)
    await inter.response.send_message(embed=card("cz_headset", "🎧", "Voice Leaderboard",
                                                 f"{PERIOD_NAME[p]}  ·  {ago(sum(counter.values()))} in total",
                                                 lines or ["-# Nobody in voice yet"]), allowed_mentions=NO_PINGS)


@stats_g.command(name="vcnow", description="Who is in voice right now")
async def s_vcnow(inter: discord.Interaction):
    lines, total = [], 0
    now = time.time()
    for ch in sorted(inter.guild.voice_channels + inter.guild.stage_channels, key=lambda c: -len(c.members)):
        people = [m for m in ch.members if not m.bot]
        if not people:
            continue
        total += len(people)
        lines.append(f"{ui.icon('cz_speaker', '🔊')}  **{ch.name}**  ·  {len(people)}")
        for m in people[:12]:
            muted = m.voice and (m.voice.self_mute or m.voice.mute)
            t = f"  ·  {ago(now - _voice_live[(inter.guild.id, m.id)])}" if (inter.guild.id, m.id) in _voice_live else ""
            lines.append(f"-# {ui.icon('cz_speakerx' if muted else 'cz_headset', '🔇' if muted else '🎧')} {m.mention}{t}")
        lines.append("")
    await inter.response.send_message(embed=card("cz_speaker", "🔊", "In Voice Now", f"{total} people in voice",
                                                 lines or ["Voice is empty right now"]), allowed_mentions=NO_PINGS)


@stats_g.command(name="invites", description="Invite leaderboard")
async def s_invites(inter: discord.Interaction):
    api = invites_api()
    if not api:
        return await inter.response.send_message(embed=ui.error_card("The invite tracker isn't loaded."), ephemeral=True)
    g = api["guild"](inter.guild.id)
    counter = {uid: api["real"](inter.guild.id, int(uid)) for uid in g["count"]}
    lines = board(inter.guild, counter, lambda v: f"{v} invites", inter.user.id, need_member=False)
    await inter.response.send_message(embed=card("cz_mail", "📨", "Invite Leaderboard", "real invites = joined − left + bonus",
                                                 lines or ["-# No tracked invites yet  ·  turn the tracker on in /welcome setup"]),
                                      allowed_mentions=NO_PINGS)


@stats_g.command(name="inviter", description="How many someone invited, and who")
@app_commands.describe(member="Whose invites (default: you)")
async def s_inviter(inter: discord.Interaction, member: Optional[discord.Member] = None):
    api = invites_api()
    if not api:
        return await inter.response.send_message(embed=ui.error_card("The invite tracker isn't loaded."), ephemeral=True)
    m = member or inter.user
    g = api["guild"](inter.guild.id)
    n = g["count"].get(str(m.id), {})
    invited = [int(u) for u, who in g["by"].items() if who == m.id]
    here = [u for u in invited if inter.guild.get_member(u)]
    lines = [f"{ui.icon('cz_ok', '✅')}  **Real invites**  ›  **{api['real'](inter.guild.id, m.id)}**",
             f"{ui.icon('cz_join', '📥')}  **Joined**  ›  {n.get('joins', 0)}",
             f"{ui.icon('cz_leave', '📤')}  **Left**  ›  {n.get('left', 0)}"]
    if n.get("bonus"):
        lines.append(f"{ui.icon('cz_spark', '✨')}  **Bonus**  ›  {n['bonus']}")
    lines += ["", f"{ui.icon('cz_people', '👥')}  **Still here**  ›  {len(here)}",
              ("  ".join(f"<@{u}>" for u in here[-25:])) or "-# nobody yet"]
    await inter.response.send_message(embed=card("cz_mail", "📨", m.display_name[:40], "invites", lines,
                                                 thumb=m.display_avatar.url), allowed_mentions=NO_PINGS)


@stats_g.command(name="whoinvited", description="Who invited a member")
@app_commands.describe(member="The member")
async def s_whoinvited(inter: discord.Interaction, member: discord.Member):
    api = invites_api()
    by = api["guild"](inter.guild.id)["by"].get(str(member.id)) if api else None
    lines = [f"{ui.icon('cz_user', '👤')}  **Member**  ›  {member.mention}",
             f"{ui.icon('cz_mail', '📨')}  **Invited by**  ›  " + (f"<@{by}>" if by else "unknown")]
    if not by:
        lines.append("-# Vanity link, or they joined before the invite tracker was on")
    await inter.response.send_message(embed=card("cz_mail", "🔎", "Who Invited", None, lines, thumb=member.display_avatar.url),
                                      allowed_mentions=NO_PINGS)


@stats_g.command(name="invitecodes", description="Every invite link of this server and how often it was used")
async def s_codes(inter: discord.Interaction):
    try:
        invites = await inter.guild.invites()
    except discord.Forbidden:
        return await inter.response.send_message(embed=ui.error_card("I need the Manage Server permission to see invites."),
                                                 ephemeral=True)
    invites.sort(key=lambda i: i.uses or 0, reverse=True)
    lines = []
    for i in invites[:15]:
        lines.append(f"{ui.icon('cz_link', '🔗')}  **{i.code}**  ›  **{i.uses or 0}** uses")
        lines.append(f"-# by {i.inviter.mention if i.inviter else 'unknown'}  ·  "
                     f"{i.channel.mention if i.channel else '?'}"
                     + (f"  ·  ends <t:{int(i.expires_at.timestamp())}:R>" if i.expires_at else "  ·  never ends"))
    await inter.response.send_message(embed=card("cz_link", "🔗", "Invite Links", f"{len(invites)} links", lines or ["-# No invite links"]),
                                      allowed_mentions=NO_PINGS)


@stats_g.command(name="joins", description="Joins and leaves for the last 14 days")
async def s_joins(inter: discord.Interaction):
    rows, best = [], 1
    for i in range(13, -1, -1):
        d = gd(inter.guild.id)["days"].get(today(i), {})
        rows.append((today(i)[5:], d.get("j", 0), d.get("l", 0)))
        best = max(best, d.get("j", 0), d.get("l", 0))
    tj, tl = sum(r[1] for r in rows), sum(r[2] for r in rows)
    lines = [f"{ui.icon('cz_join', '📥')}  **Joined**  ›  **{tj}**",
             f"{ui.icon('cz_leave', '📤')}  **Left**  ›  **{tl}**",
             f"{ui.icon('cz_gauge', '📈')}  **Growth**  ›  **{tj - tl:+}**", ""]
    busy = [(d, j, l) for d, j, l in rows if j or l]
    lines += ([f"`{d}`  ›  {ui.icon('cz_join', '📥')} {j}   {ui.icon('cz_leave', '📤')} {l}" for d, j, l in busy]
              or ["-# Nobody joined or left in the last 14 days"])
    recent = sorted((m for m in inter.guild.members if m.joined_at and not m.bot), key=lambda m: m.joined_at)[-5:]
    if recent:
        lines += ["", f"{ui.icon('cz_spark', '✨')}  **Newest members**"]
        lines += [f"-# {m.mention}  ·  <t:{int(m.joined_at.timestamp())}:R>" for m in reversed(recent)]
    await inter.response.send_message(embed=card("cz_join", "📈", "Joins & Leaves", "last 14 days", lines),
                                      allowed_mentions=NO_PINGS)


@stats_g.command(name="channels", description="Most active channels")
@app_commands.describe(period="Which time")
@app_commands.choices(period=PERIODS[:3])
async def s_channels(inter: discord.Interaction, period: Optional[app_commands.Choice[str]] = None):
    p = period.value if period else "week"
    counter = sum_days(inter.guild.id, "c", p)
    items = [(int(k), v) for k, v in counter.most_common(10) if inter.guild.get_channel(int(k))]
    best = items[0][1] if items else 0
    lines = [f"{MEDALS[i] if i < 3 else f'`{i + 1:>2}.`'}  <#{cid}>  ›  **{v:,}** msgs\n-# {bar(v, best)}"
             for i, (cid, v) in enumerate(items)]
    await inter.response.send_message(embed=card("cz_hash", "#️⃣", "Active Channels", PERIOD_NAME[p],
                                                 lines or ["-# No messages counted yet"]))


@stats_g.command(name="activity", description="Which hours the server is most active")
async def s_activity(inter: discord.Interaction):
    counter = sum_days(inter.guild.id, "h", "week")
    best = max(counter.values()) if counter else 0
    lines = []
    for h in range(24):
        v = counter.get(str(h), 0)
        label = f"{(h % 12) or 12:>2} {'AM' if h < 12 else 'PM'}"
        lines.append(f"`{label}`  {bar(v, best, 12)}  `{v}`")
    peak = max(range(24), key=lambda h: counter.get(str(h), 0)) if counter else None
    if peak is not None and best:
        lines += ["", f"{ui.icon('cz_spark', '🔥')}  **Busiest hour**  ›  {(peak % 12) or 12} {'AM' if peak < 12 else 'PM'}  ·  India time"]
    await inter.response.send_message(embed=card("cz_timer", "⏰", "Activity by Hour", "messages, last 7 days", lines))


@stats_g.command(name="emojis", description="Most used emojis")
async def s_emojis(inter: discord.Interaction):
    counter = Counter(gd(inter.guild.id)["emojis"]).most_common(15)
    best = counter[0][1] if counter else 0
    lines = [f"{MEDALS[i] if i < 3 else f'`{i + 1:>2}.`'}  {e}  ›  **{n}** uses\n-# {bar(n, best)}" for i, (e, n) in enumerate(counter)]
    await inter.response.send_message(embed=card("cz_smile", "😀", "Top Emojis", f"since {tracked_since(inter.guild.id)}",
                                                 lines or ["-# No emojis counted yet"]))


@stats_g.command(name="games", description="Game points leaderboard")
async def s_games(inter: discord.Interaction):
    try:
        import fun
        counter = {u: p.get("pts", 0) for u, p in fun.gdata(inter.guild.id)["points"].items()}
    except Exception:
        counter = {}
    lines = board(inter.guild, counter, lambda v: f"{v} pts", inter.user.id)
    await inter.response.send_message(embed=card("cz_crown", "🎮", "Game Leaderboard", "points from /game",
                                                 lines or ["-# No points yet  ·  play /game"]), allowed_mentions=NO_PINGS)


@stats_g.command(name="music", description="Music stats: server, top requesters, top tracks, history")
@app_commands.describe(page="Which page to open first")
@app_commands.choices(page=[app_commands.Choice(name=n, value=k) for k, n in
                            (("server", "Server Stats"), ("leaderboard", "Leaderboard"), ("toptracks", "Top Tracks"),
                             ("history", "Recently Played"))])
async def s_music(inter: discord.Interaction, page: Optional[app_commands.Choice[str]] = None):
    import music_extras
    key = page.value if page else "server"
    view = music_extras.StatsView(inter.user, key)
    await inter.response.send_message(embed=music_extras._STATS_BUILDERS[key](inter.guild, inter.user), view=view,
                                      allowed_mentions=NO_PINGS)
    view.message = await inter.original_response()


@stats_g.command(name="roles", description="Roles with the most members")
async def s_roles(inter: discord.Interaction):
    roles = sorted((r for r in inter.guild.roles if not r.is_default() and not r.managed), key=lambda r: -len(r.members))[:15]
    best = len(roles[0].members) if roles else 0
    lines = [f"{MEDALS[i] if i < 3 else f'`{i + 1:>2}.`'}  {r.mention}  ›  **{len(r.members)}** members\n-# {bar(len(r.members), best)}"
             for i, r in enumerate(roles)]
    await inter.response.send_message(embed=card("cz_name", "🏷️", "Biggest Roles", f"{len(inter.guild.roles) - 1} roles",
                                                 lines or ["-# No roles"]), allowed_mentions=NO_PINGS)


@stats_g.command(name="boosters", description="Everyone boosting this server")
async def s_boosters(inter: discord.Interaction):
    boosters = sorted(inter.guild.premium_subscribers, key=lambda m: m.premium_since or discord.utils.utcnow())
    lines = [f"{ui.icon('cz_boost', '💎')}  {m.mention}  ›  since <t:{int(m.premium_since.timestamp())}:R>" for m in boosters[:25] if m.premium_since]
    await inter.response.send_message(embed=card("cz_boost", "💎", "Boosters",
                                                 f"{inter.guild.premium_subscription_count} boosts  ·  level {inter.guild.premium_tier}",
                                                 lines or ["No boosters yet"], colour=discord.Colour.from_rgb(255, 115, 250)),
                                      allowed_mentions=NO_PINGS)


@stats_g.command(name="members", description="Newest and oldest members")
async def s_members(inter: discord.Interaction):
    people = [m for m in inter.guild.members if not m.bot and m.joined_at]
    people.sort(key=lambda m: m.joined_at)
    old = [f"`{i + 1}.`  {m.mention}  ›  <t:{int(m.joined_at.timestamp())}:R>" for i, m in enumerate(people[:5])]
    new = [f"`{i + 1}.`  {m.mention}  ›  <t:{int(m.joined_at.timestamp())}:R>" for i, m in enumerate(reversed(people[-5:]))]
    await inter.response.send_message(embed=card("cz_people", "👥", "Members", f"{len(people)} people",
                                                 [f"{ui.icon('cz_spark', '✨')}  **Newest**", *new, "",
                                                  f"{ui.icon('cz_crown', '👑')}  **First to join**", *old]),
                                      allowed_mentions=NO_PINGS)


def setup_stats(bot):
    global _bot
    if getattr(bot, "_chill_stats", False):
        return
    bot._chill_stats = True
    _bot = bot
    ui.bind(bot)
    _load()
    bot.tree.add_command(stats_g)
    bot.add_listener(on_message, "on_message")
    bot.add_listener(on_voice, "on_voice_state_update")
    bot.add_listener(on_join, "on_member_join")
    bot.add_listener(on_leave, "on_member_remove")
    started = {"done": False}

    async def ready():
        if not started["done"]:
            started["done"] = True
            asyncio.create_task(tick())
    bot.add_listener(ready, "on_ready")
    print("📊 CHILL ZONE Stats loaded.")
