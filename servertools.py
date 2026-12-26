"""CHILL ZONE Server Tools: announcements, sticky messages, scheduled messages, stats channels,
staff applications, YouTube alerts and an auto-responder. One panel: /servertools.

bot.py loads it with:
    import servertools
    servertools.setup_servertools(bot)

Settings live in servertools.json. The Apply / Accept / Reject buttons keep working after a restart.
"""
import asyncio
import io
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone

import aiohttp
import discord
from discord import app_commands

import cz_ui as ui

DATA_FILE = "servertools.json"
NO_PINGS = discord.AllowedMentions.none()
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

_bot = None
data = {}
_sticky_tasks = {}
_auto_cool = {}


# ---------------------------------------------------------------- storage ----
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
            json.dump(data, f, indent=2, ensure_ascii=False)
        os.replace(tmp, DATA_FILE)
    except OSError as exc:
        print(f"[servertools] couldn't save: {exc}")


DEFAULTS = {
    "announce": {"channel": None, "role": None, "title": "📢 Announcement", "text": "Write your announcement here.",
                 "image": "", "color": "#408cff"},
    "rules": {"channel": None, "message": None, "title": "Server Rules", "text": ""},
    "sticky": {"items": {}},                       # channel id -> {"text", "last"}
    "schedule": {"channel": None, "tz": 5.5, "items": [], "next_id": 1},
    "stats": {"on": False, "category": None, "channels": {}},   # kind -> voice channel id
    "apply": {"on": False, "review": None, "role": None, "count": 0,
              "questions": ["How old are you?", "Why do you want to join the staff?",
                            "How active are you each day?", "Any experience moderating?"]},
    "youtube": {"channel": None, "role": None, "items": []},   # social alerts: [{"kind", "url", "name", "last", "msg"}]
    "auto": {"on": True, "items": []},             # [{"trigger", "reply", "react", "exact"}]
    "cmds": {"rules": {}},                         # command name -> {"block": [channel ids], "roles": [role ids]}
}


def gcfg(guild_id):
    g = data.setdefault(str(guild_id), {})
    for part, values in DEFAULTS.items():
        sub = g.setdefault(part, {})
        for k, v in values.items():
            sub.setdefault(k, json.loads(json.dumps(v)))
    return g


def can_admin(member):
    p = getattr(member, "guild_permissions", None)
    return member.id == member.guild.owner_id or bool(p and (p.manage_guild or p.administrator))


def tz_text(tz):
    sign = "+" if tz >= 0 else "-"
    h, m = divmod(int(round(abs(tz) * 60)), 60)
    return f"UTC{sign}{h}" + (f":{m:02d}" if m else "")


def colour(text):
    try:
        return discord.Colour(int(str(text or "#408cff").lstrip("#"), 16))
    except ValueError:
        return ui.BLUE


def card(icon_name, fallback, title, lines, user, color=None):
    return ui.done_card(icon_name, fallback, title, lines, user, color, "CHILL ZONE  •  Server Tools")


async def fail(inter, text):
    kwargs = {"embed": ui.error_card(text), "ephemeral": True}
    if inter.response.is_done():
        await inter.followup.send(**kwargs)
    else:
        await inter.response.send_message(**kwargs)


# ============================================================ ANNOUNCEMENT ===
def announce_embed(guild, a):
    e = discord.Embed(title=a["title"][:250] or None, description=a["text"][:4000], color=colour(a["color"]))
    if a.get("image"):
        e.set_image(url=a["image"])
    if guild.icon:
        e.set_thumbnail(url=guild.icon.url)
    return ui.footer(e, guild.name)


class AnnounceModal(discord.ui.Modal):
    def __init__(self, panel, a):
        super().__init__(title="Write the announcement", timeout=900)
        self.panel = panel
        self.t = discord.ui.TextInput(default=a["title"], max_length=200, required=False)
        self.x = discord.ui.TextInput(style=discord.TextStyle.paragraph, default=a["text"], max_length=3500)
        self.i = discord.ui.TextInput(default=a.get("image") or "", max_length=400, required=False,
                                      placeholder="https://…png / .gif  (optional)")
        self.c = discord.ui.TextInput(default=a["color"], max_length=7, required=False, placeholder="#408cff")
        self.add_item(discord.ui.Label(text="Title", component=self.t))
        self.add_item(discord.ui.Label(text="Message", description="Markdown works: **bold**, lists, links",
                                       component=self.x))
        self.add_item(discord.ui.Label(text="Picture link", description="Optional big picture at the bottom",
                                       component=self.i))
        self.add_item(discord.ui.Label(text="Side colour", description="Hex like #408cff", component=self.c))

    async def on_submit(self, inter):
        col = (self.c.value or "").strip() or "#408cff"
        if not re.fullmatch(r"#?[0-9a-fA-F]{6}", col):
            return await fail(inter, "Colour must look like #408cff")
        img = (self.i.value or "").strip()
        if img and not re.match(r"https?://\S+$", img):
            return await fail(inter, "The picture link must start with https://")
        a = gcfg(inter.guild.id)["announce"]
        a.update(title=(self.t.value or "").strip(), text=self.x.value.strip(), image=img,
                 color="#" + col.lstrip("#").lower())
        _save()
        await self.panel.redraw(inter)


# ================================================================= STICKY ====
async def on_sticky(message):
    if message.guild is None or (_bot.user and message.author.id == _bot.user.id):
        return
    item = gcfg(message.guild.id)["sticky"]["items"].get(str(message.channel.id))
    if not item:
        return
    old = _sticky_tasks.get(message.channel.id)
    if old and not old.done():
        old.cancel()
    _sticky_tasks[message.channel.id] = asyncio.create_task(_repost_sticky(message.channel, item))


async def _repost_sticky(channel, item):
    try:
        await asyncio.sleep(4)                          # wait until the chat calms down a little
    except asyncio.CancelledError:
        return
    if item.get("last"):
        try:
            await channel.get_partial_message(item["last"]).delete()
        except discord.HTTPException:
            pass
    e = discord.Embed(description=f"{ui.icon('cz_scroll', '📌')}  **{ui.fancy('Sticky')}**\n{item['text'][:3500]}",
                      color=ui.BLUE)
    try:
        msg = await channel.send(embed=e, allowed_mentions=NO_PINGS)
        item["last"] = msg.id
        _save()
    except discord.HTTPException:
        pass


class StickyModal(discord.ui.Modal):
    def __init__(self, panel, channel):
        super().__init__(title=f"Sticky for #{channel.name}"[:45], timeout=600)
        self.panel, self.channel = panel, channel
        old = gcfg(channel.guild.id)["sticky"]["items"].get(str(channel.id), {}).get("text", "")
        self.box = discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=1500, default=old or None,
                                        placeholder="Read the rules before posting 📜")
        self.add_item(discord.ui.Label(text="Sticky message", description="Always stays as the last message",
                                       component=self.box))

    async def on_submit(self, inter):
        items = gcfg(inter.guild.id)["sticky"]["items"]
        items[str(self.channel.id)] = {"text": self.box.value.strip(), "last": items.get(str(self.channel.id), {}).get("last")}
        _save()
        await self.panel.redraw(inter)
        await _repost_sticky(self.channel, items[str(self.channel.id)])


# ============================================================== SCHEDULED ====
class ScheduleModal(discord.ui.Modal):
    def __init__(self, panel):
        super().__init__(title="Schedule a message", timeout=900)
        self.panel = panel
        self.text = discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=1800)
        self.at = discord.ui.TextInput(max_length=5, placeholder="21:30")
        self.repeat = discord.ui.TextInput(max_length=10, default="daily", placeholder="once / daily / mon…sun")
        self.add_item(discord.ui.Label(text="Message", component=self.text))
        self.add_item(discord.ui.Label(text="Time (24h)", description="HH:MM, like 21:30", component=self.at))
        self.add_item(discord.ui.Label(text="Repeat", description="once, daily, or a weekday (mon, tue … sun)",
                                       component=self.repeat))

    async def on_submit(self, inter):
        s = gcfg(inter.guild.id)["schedule"]
        m = re.fullmatch(r"\s*(\d{1,2})[:.](\d{2})\s*", self.at.value or "")
        rep = (self.repeat.value or "daily").strip().lower()[:3]
        rep = {"onc": "once", "dai": "daily"}.get(rep, rep)
        if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
            return await fail(inter, "Write the time like 21:30")
        if rep not in ("once", "daily", *DAYS):
            return await fail(inter, "Repeat must be once, daily, or a weekday like mon")
        if not s.get("channel"):
            return await fail(inter, "Pick the channel first.")
        if len(s["items"]) >= 25:
            return await fail(inter, "You can keep up to 25 scheduled messages.")
        s["items"].append({"id": s["next_id"], "channel": s["channel"], "text": self.text.value.strip(),
                           "h": int(m.group(1)), "m": int(m.group(2)), "repeat": rep, "last": None})
        s["next_id"] += 1
        _save()
        await self.panel.redraw(inter)


async def schedule_tick(guild):
    s = gcfg(guild.id)["schedule"]
    if not s["items"]:
        return
    now = datetime.now(timezone.utc) + timedelta(hours=float(s["tz"]))
    stamp = now.strftime("%Y-%m-%d")
    changed = False
    for it in list(s["items"]):
        if (now.hour, now.minute) < (it["h"], it["m"]) or it.get("last") == stamp:
            continue
        if now.hour * 60 + now.minute - (it["h"] * 60 + it["m"]) > 10:     # missed by more than 10 min (bot was off)
            it["last"] = stamp
            changed = True
            continue
        if it["repeat"] in DAYS and DAYS[now.weekday()] != it["repeat"]:
            continue
        channel = guild.get_channel(it["channel"])
        if channel is not None:
            try:
                await channel.send(it["text"], allowed_mentions=discord.AllowedMentions(everyone=False, roles=True,
                                                                                         users=True))
            except discord.HTTPException as exc:
                print(f"[servertools] scheduled message failed: {exc}")
        it["last"] = stamp
        if it["repeat"] == "once":
            s["items"].remove(it)
        changed = True
    if changed:
        _save()


# ========================================================== STATS CHANNELS ===
STAT_KINDS = [("members", "👥 Members: {n}"), ("humans", "🙂 Humans: {n}"), ("bots", "🤖 Bots: {n}"),
              ("invc", "🔊 In Voice: {n}"), ("boosts", "💎 Boosts: {n}")]


def stat_value(guild, kind):
    if kind == "members":
        return guild.member_count or len(guild.members)
    if kind == "humans":
        return sum(1 for m in guild.members if not m.bot)
    if kind == "bots":
        return sum(1 for m in guild.members if m.bot)
    if kind == "invc":
        return sum(1 for ch in guild.voice_channels + guild.stage_channels for m in ch.members if not m.bot)
    return guild.premium_subscription_count or 0


async def stats_tick(guild):
    st = gcfg(guild.id)["stats"]
    if not st["on"]:
        return
    for kind, pattern in STAT_KINDS:
        ch = guild.get_channel(st["channels"].get(kind) or 0)
        if ch is None:
            continue
        name = pattern.format(n=stat_value(guild, kind))
        if ch.name != name:
            try:
                await asyncio.wait_for(ch.edit(name=name, reason="CHILL ZONE stats"), 8)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass                                   # Discord allows 2 renames per 10 min, try again later


async def stats_setup(guild, by):
    st = gcfg(guild.id)["stats"]
    lock = {guild.default_role: discord.PermissionOverwrite(connect=False, view_channel=True),
            guild.me: discord.PermissionOverwrite(connect=True, manage_channels=True, view_channel=True)}
    cat = guild.get_channel(st.get("category") or 0)
    if cat is None:
        cat = await guild.create_category("📊 Server Stats", overwrites=lock, position=0,
                                          reason=f"CHILL ZONE stats by {by}")
        st["category"] = cat.id
    for kind, pattern in STAT_KINDS:
        if kind in ("humans", "bots") or guild.get_channel(st["channels"].get(kind) or 0):
            continue
        ch = await guild.create_voice_channel(pattern.format(n=stat_value(guild, kind)), category=cat,
                                              overwrites=lock, reason=f"CHILL ZONE stats by {by}")
        st["channels"][kind] = ch.id
        await asyncio.sleep(0.5)
    st["on"] = True
    _save()


# ======================================================= STAFF APPLICATIONS ==
class ApplyModal(discord.ui.Modal):
    def __init__(self, guild):
        super().__init__(title=f"Staff application"[:45], timeout=900)
        self.qs = gcfg(guild.id)["apply"]["questions"][:5]
        self.boxes = []
        for q in self.qs:
            box = discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=500)
            self.boxes.append(box)
            self.add_item(discord.ui.Label(text=q[:45], description=q[45:100] or None, component=box))

    async def on_submit(self, inter):
        a = gcfg(inter.guild.id)["apply"]
        review = inter.guild.get_channel(a.get("review") or 0)
        if not a["on"] or review is None:
            return await fail(inter, "Applications are closed right now.")
        a["count"] += 1
        num = a["count"]
        _save()
        lines = [f"{ui.icon('cz_mail', '📝')}  **{ui.fancy(f'Application #{num}')}**", "",
                 f"{ui.icon('cz_user', '👤')}  {inter.user.mention}  `{inter.user.id}`  ·  joined "
                 f"<t:{int(inter.user.joined_at.timestamp()) if inter.user.joined_at else int(time.time())}:R>", ""]
        for q, box in zip(self.qs, self.boxes):
            answer = box.value.strip()[:500].replace("\n", "\n> ")
            lines += [f"**{q[:100]}**", f"> {answer}", ""]
        e = discord.Embed(description="\n".join(lines)[:4000], color=ui.BLUE)
        e.set_thumbnail(url=inter.user.display_avatar.url)
        view = discord.ui.View(timeout=None)
        view.add_item(ApplyDecide("ok", inter.user.id))
        view.add_item(ApplyDecide("no", inter.user.id))
        try:
            await review.send(embed=ui.footer(e, "CHILL ZONE  •  Applications"), view=view, allowed_mentions=NO_PINGS)
        except discord.HTTPException as exc:
            return await fail(inter, f"I couldn't send it to the staff: {exc}")
        await inter.response.send_message(embed=card("cz_ok", "📝", "Application Sent", [
            "-# The staff will check it soon  ·  I'll DM you the answer"], inter.user, ui.GREEN), ephemeral=True)


class ApplyDecide(discord.ui.DynamicItem[discord.ui.Button], template=r"cz:ap:(?P<a>ok|no):(?P<u>[0-9]+)"):
    def __init__(self, action, user_id):
        super().__init__(discord.ui.Button(
            label="Accept" if action == "ok" else "Reject",
            style=discord.ButtonStyle.success if action == "ok" else discord.ButtonStyle.danger,
            emoji=ui.emoji("cz_ok", "✅") if action == "ok" else ui.emoji("cz_error", "⛔"),
            custom_id=f"cz:ap:{action}:{user_id}"))
        self.action, self.user_id = action, user_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["a"], int(match["u"]))

    async def callback(self, inter):
        if not can_admin(inter.user):
            return await fail(inter, "Only admins (Manage Server) can decide applications.")
        guild = inter.guild
        member = guild.get_member(self.user_id)
        a = gcfg(guild.id)["apply"]
        note = ""
        if self.action == "ok" and member is not None:
            role = guild.get_role(a.get("role") or 0)
            if role and guild.me and role < guild.me.top_role and not role.managed:
                try:
                    await member.add_roles(role, reason=f"Application accepted by {inter.user}")
                    note = f"  ·  got {role.mention}"
                except discord.HTTPException:
                    note = "  ·  I couldn't give the role"
        if member is not None:
            try:
                await member.send(embed=ui.footer(discord.Embed(description=
                    (f"{ui.icon('cz_ok', '✅')}  **{ui.fancy('Application Accepted')}**\nWelcome to the staff of **{guild.name}**! 🎉"
                     if self.action == "ok" else
                     f"{ui.icon('cz_error', '⛔')}  **{ui.fancy('Application Not Accepted')}**\n"
                     f"Thanks for applying to **{guild.name}**. You can try again later."),
                    color=ui.GREEN if self.action == "ok" else ui.RED), guild.name))
            except discord.HTTPException:
                note += "  ·  their DMs are closed"
        e = inter.message.embeds[0] if inter.message.embeds else discord.Embed()
        e.colour = ui.GREEN if self.action == "ok" else ui.RED
        e.description = (e.description or "") + (
            f"\n{ui.icon('cz_ok', '✅') if self.action == 'ok' else ui.icon('cz_error', '⛔')}  "
            f"**{'Accepted' if self.action == 'ok' else 'Rejected'}** by {inter.user.mention}{note}")
        await inter.response.edit_message(embed=e, view=None)


class ApplyButton(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Apply", style=discord.ButtonStyle.primary, emoji="📝", custom_id="cz:ap:new")
    async def apply(self, inter, button):
        a = gcfg(inter.guild.id)["apply"]
        if not a["on"] or not inter.guild.get_channel(a.get("review") or 0):
            return await fail(inter, "Applications are closed right now.")
        await inter.response.send_modal(ApplyModal(inter.guild))


class QuestionsModal(discord.ui.Modal):
    def __init__(self, panel, a):
        super().__init__(title="Application questions", timeout=900)
        self.panel = panel
        self.box = discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=1000,
                                        default="\n".join(a["questions"]))
        self.add_item(discord.ui.Label(text="Questions", description="One per line  ·  up to 5  ·  short is best",
                                       component=self.box))

    async def on_submit(self, inter):
        qs = [q.strip() for q in (self.box.value or "").splitlines() if q.strip()][:5]
        if not qs:
            return await fail(inter, "Write at least one question.")
        gcfg(inter.guild.id)["apply"]["questions"] = qs
        _save()
        await self.panel.redraw(inter)


# ========================================================== SOCIAL ALERTS ===
import html as _html

PLATFORMS = {   # key: label, emoji, what to type, example
    "youtube": ("YouTube", "▶️", "Channel @handle, link or ID", "@MrBeast"),
    "reddit": ("Reddit", "👽", "Subreddit (r/name) or user (u/name)", "r/TamilMemes"),
    "bluesky": ("Bluesky", "🦋", "Handle", "name.bsky.social"),
    "rss": ("Any RSS feed", "📰", "Feed link (blogs, podcasts, news, RSS bridges for Instagram / X / TikTok)",
            "https://example.com/feed.xml"),
}
YT_ID = re.compile(r"(UC[\w-]{22})")


async def http_text(url):
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20),
                                     headers={"User-Agent": "Mozilla/5.0 (CHILL ZONE BOT)", "Accept-Language": "en"}) as s:
        async with s.get(url) as r:
            if r.status >= 400:
                raise ValueError(f"HTTP {r.status}")
            return await r.text()


def parse_feed(xml):
    """(feed title, [(id, title, link)]) newest first, for RSS 2.0 and Atom."""
    title = re.search(r"<title[^>]*>(.*?)</title>", xml, re.S)
    name = _html.unescape(re.sub(r"<!\[CDATA\[|\]\]>", "", title.group(1)).strip()) if title else "Feed"
    out = []
    for block in re.findall(r"<(?:entry|item)\b.*?</(?:entry|item)>", xml, re.S)[:20]:
        def tag(t):
            m = re.search(rf"<{t}[^>]*>(.*?)</{t}>", block, re.S)
            return _html.unescape(re.sub(r"<!\[CDATA\[|\]\]>", "", m.group(1)).strip()) if m else ""
        link = tag("link") or (re.search(r'<link[^>]*href="([^"]+)"', block) or [None, ""])[1]
        ident = tag("yt:videoId") or tag("guid") or tag("id") or link
        out.append((ident, tag("title") or "New post", _html.unescape(link)))
    return name, out


async def feed_url(kind, text):
    text = (text or "").strip()
    if kind == "youtube":
        m = YT_ID.search(text)
        if not m:
            page_url = text if text.startswith("http") else "https://www.youtube.com/@" + text.lstrip("@")
            page = await http_text(page_url)
            m = re.search(r'"externalId":"(UC[\w-]{22})"', page) or re.search(r'channel_id=(UC[\w-]{22})', page) \
                or re.search(r'"channelId":"(UC[\w-]{22})"', page)
        return f"https://www.youtube.com/feeds/videos.xml?channel_id={m.group(1)}" if m else None
    if kind == "reddit":
        m = re.search(r"(?:reddit\.com/)?(r|u|user)/([A-Za-z0-9_-]{2,30})", text)
        if not m and re.fullmatch(r"[A-Za-z0-9_]{2,30}", text):
            return f"https://www.reddit.com/r/{text}/new/.rss"
        if not m:
            return None
        return (f"https://www.reddit.com/r/{m.group(2)}/new/.rss" if m.group(1) == "r"
                else f"https://www.reddit.com/user/{m.group(2)}/submitted/.rss")
    if kind == "bluesky":
        handle = text.split("/profile/")[-1].strip("/ @")
        return f"https://bsky.app/profile/{handle}/rss" if handle else None
    return text if text.startswith("http") else None


def social_items(guild_id):
    y = gcfg(guild_id)["youtube"]
    for it in y["items"]:                              # old YouTube-only entries -> new format
        if "url" not in it and it.get("id"):
            it.update(kind="youtube", url=f"https://www.youtube.com/feeds/videos.xml?channel_id={it['id']}")
    return y["items"]


async def youtube_tick(guild):
    y = gcfg(guild.id)["youtube"]
    channel = guild.get_channel(y.get("channel") or 0)
    if channel is None or not y["items"]:
        return
    role = guild.get_role(y.get("role") or 0)
    for it in social_items(guild.id):
        try:
            name, entries = parse_feed(await http_text(it["url"]))
        except Exception:
            continue
        if not entries:
            continue
        if it.get("last") is None or it["last"] not in [e[0] for e in entries]:
            if it.get("last") is not None:             # the old post vanished: just post the newest one
                entries = entries[:1]
            else:                                      # first check: remember, don't post old stuff
                it["last"] = entries[0][0]
                _save()
                continue
        fresh = []
        for ident, title, link in entries:
            if ident == it["last"]:
                break
            fresh.append((ident, title, link))
        if not fresh:
            continue
        it["last"] = fresh[0][0]
        _save()
        emo = PLATFORMS.get(it.get("kind", "rss"), ("", "📰"))[1]
        for ident, title, link in reversed(fresh[:3]):
            text = (it.get("msg") or "{emoji} **{name}** posted something new!\n{link}")
            text = text.replace("{emoji}", emo).replace("{name}", it.get("name", name)).replace("{title}", title) \
                       .replace("{link}", link or it["url"])
            try:
                await channel.send((f"{role.mention} " if role else "") + text[:1900],
                                   allowed_mentions=discord.AllowedMentions(roles=[role] if role else [], everyone=False))
            except discord.HTTPException:
                pass
            await asyncio.sleep(1)


class SocialModal(discord.ui.Modal):
    def __init__(self, panel, kind):
        label, emo, hint, example = PLATFORMS[kind]
        super().__init__(title=f"Add {label}"[:45], timeout=600)
        self.panel, self.kind = panel, kind
        self.box = discord.ui.TextInput(max_length=300, placeholder=example)
        self.msg = discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=500, required=False,
                                        placeholder="{emoji} **{name}** posted something new!\n{link}")
        self.add_item(discord.ui.Label(text=label, description=hint[:100], component=self.box))
        self.add_item(discord.ui.Label(text="Message (optional)", description="Tags: {name} {title} {link} {emoji}",
                                       component=self.msg))

    async def on_submit(self, inter):
        items = social_items(inter.guild.id)
        if len(items) >= 15:
            return await fail(inter, "You can follow up to 15 accounts and feeds.")
        await inter.response.defer()
        try:
            url = await feed_url(self.kind, self.box.value)
            name, entries = parse_feed(await http_text(url)) if url else (None, [])
        except Exception:
            url, name, entries = None, None, []
        if not url or name is None or not entries:
            return await inter.followup.send(embed=ui.error_card(
                "I couldn't read that. Check the name / link (the account must be public)."), ephemeral=True)
        if any(it.get("url") == url for it in items):
            return await inter.followup.send(embed=ui.error_card("That one is already followed."), ephemeral=True)
        nice = self.box.value.strip() if self.kind in ("reddit", "bluesky") else name
        items.append({"kind": self.kind, "url": url, "name": nice[:80], "last": entries[0][0],
                      "msg": (self.msg.value or "").strip() or None})
        _save()
        await self.panel.refresh()
        label, emo = PLATFORMS[self.kind][:2]
        await inter.followup.send(embed=card("cz_ok", emo, f"{label} Added", [
            f"{ui.icon('cz_ok', '✅')}  **{nice[:80]}**", "-# New posts show up within ~10 minutes  ·  old posts are skipped"],
            inter.user, ui.GREEN), ephemeral=True)


# ========================================================== AUTO-RESPONDER ===
async def on_auto(message):
    if message.guild is None or message.author.bot or not message.content:
        return
    au = gcfg(message.guild.id)["auto"]
    if not au["on"] or not au["items"]:
        return
    text = message.content.lower().strip()
    for i, it in enumerate(au["items"]):
        trig = it["trigger"].lower()
        hit = text == trig if it.get("exact") else re.search(rf"(?<!\w){re.escape(trig)}(?!\w)", text)
        if not hit:
            continue
        key = (message.channel.id, i)
        if time.monotonic() - _auto_cool.get(key, 0) < 8:
            return
        _auto_cool[key] = time.monotonic()
        try:
            if it.get("react"):
                await message.add_reaction(it["react"])
            if it.get("reply"):
                reply = it["reply"].replace("{user}", message.author.mention).replace("{server}", message.guild.name)
                await message.reply(reply[:1900], mention_author=False,
                                    allowed_mentions=discord.AllowedMentions(users=[message.author]))
        except discord.HTTPException:
            pass
        return


class AutoModal(discord.ui.Modal):
    def __init__(self, panel):
        super().__init__(title="New auto-reply", timeout=600)
        self.panel = panel
        self.trig = discord.ui.TextInput(max_length=80, placeholder="good morning")
        self.reply = discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=1500, required=False,
                                          placeholder="Good morning {user}! ☀️")
        self.react = discord.ui.TextInput(max_length=60, required=False, placeholder="☀️  (optional)")
        self.exact = discord.ui.TextInput(max_length=8, required=False, default="contains",
                                          placeholder="contains / exact")
        self.add_item(discord.ui.Label(text="When someone says", component=self.trig))
        self.add_item(discord.ui.Label(text="Reply with", description="Tags: {user} {server}  ·  empty = only react",
                                       component=self.reply))
        self.add_item(discord.ui.Label(text="React with an emoji", component=self.react))
        self.add_item(discord.ui.Label(text="Match", description="contains = anywhere in the message  ·  exact = the whole message",
                                       component=self.exact))

    async def on_submit(self, inter):
        au = gcfg(inter.guild.id)["auto"]
        reply, react = (self.reply.value or "").strip(), (self.react.value or "").strip()
        if not reply and not react:
            return await fail(inter, "Give a reply, an emoji, or both.")
        if len(au["items"]) >= 25:
            return await fail(inter, "You can keep up to 25 auto-replies.")
        au["items"].append({"trigger": self.trig.value.strip()[:80], "reply": reply, "react": react,
                            "exact": (self.exact.value or "").strip().lower().startswith("ex")})
        _save()
        await self.panel.redraw(inter)


# ========================================================= COMMAND RULES ====
def command_names():
    names = set()
    for c in _bot.tree.get_commands():
        names.add(c.name.lower())
    for c in _bot.tree.get_commands(type=discord.AppCommandType.message):
        names.add(c.name.lower())
    for c in _bot.tree.get_commands(type=discord.AppCommandType.user):
        names.add(c.name.lower())
    return names


class CommandPickModal(discord.ui.Modal):
    def __init__(self, panel):
        super().__init__(title="Which command?", timeout=300)
        self.panel = panel
        self.box = discord.ui.TextInput(max_length=40, placeholder="play")
        self.add_item(discord.ui.Label(text="Command name", description="Without the /  ·  for a group like /ticket, type ticket",
                                       component=self.box))

    async def on_submit(self, inter):
        name = (self.box.value or "").strip().lstrip("/").split()[0].lower() if (self.box.value or "").strip() else ""
        if name not in command_names():
            return await fail(inter, f"I don't have a command called /{name}.")
        self.panel.cmd = name
        await self.panel.redraw(inter)


async def command_gate(inter):
    """Runs before every slash command / app: applies the Command Rules. Admins are never blocked."""
    cmd = inter.command
    if inter.guild is None or cmd is None or not isinstance(inter.user, discord.Member):
        return True
    root = cmd
    while getattr(root, "parent", None) is not None:
        root = root.parent
    rule = data.get(str(inter.guild.id), {}).get("cmds", {}).get("rules", {}).get(root.name.lower())
    if not rule or can_admin(inter.user):
        return True
    channel_id = getattr(inter.channel, "parent_id", None) if isinstance(inter.channel, discord.Thread) else None
    if inter.channel_id in rule.get("block", []) or (channel_id and channel_id in rule.get("block", [])):
        why = f"/{root.name} can't be used in this channel."
    elif rule.get("roles") and not ({r.id for r in inter.user.roles} & set(rule["roles"])):
        why = f"/{root.name} is only for: " + ", ".join(f"<@&{r}>" for r in rule["roles"][:5])
    else:
        return True
    try:
        await inter.response.send_message(embed=ui.error_card(why), ephemeral=True, allowed_mentions=NO_PINGS)
    except discord.HTTPException:
        pass
    return False


# ================================================================= PANEL =====
def T(text):
    return discord.ui.TextDisplay(text)


def gap(big=False):
    return discord.ui.Separator(spacing=discord.SeparatorSpacing.large if big else discord.SeparatorSpacing.small)


def space():
    return discord.ui.Separator(visible=False, spacing=discord.SeparatorSpacing.small)


def item(icon_name, fallback, name, *lines):
    return "\n".join([f"{ui.icon(icon_name, fallback)}  **{ui.fancy(name)}**", *[l for l in lines if l]])


def onoff(on):
    return f"{ui.icon('cz_on', '🟢')} **ON**" if on else f"{ui.icon('cz_off', '🔴')} **OFF**"


PAGES = {
    "announce": ("cz_megaphone", "📢", "Announcement", "Write a neat announcement and post it anywhere"),
    "sticky": ("cz_scroll", "📌", "Sticky Messages", "A message that always stays at the bottom of a channel"),
    "schedule": ("cz_timer", "⏰", "Scheduled Messages", "Post a message at a set time, once or every day"),
    "stats": ("cz_gauge", "📊", "Stats Channels", "Member and voice counts shown as channel names"),
    "apply": ("cz_mail", "📝", "Staff Applications", "Members apply with a form, admins accept or reject"),
    "youtube": ("cz_camera", "📣", "Social Alerts", "YouTube, Reddit, Bluesky and any RSS feed: new posts in a channel"),
    "auto": ("cz_bio", "💬", "Auto-Responder", "Reply or react when someone says a word"),
    "cmds": ("cz_lock", "🔐", "Command Rules", "Block a command in some channels, or allow it only for some roles"),
}


class ToolsPanel(discord.ui.LayoutView):
    def __init__(self, guild):
        super().__init__(timeout=900)
        self.guild, self.page, self.message, self.cmd = guild, "home", None, None
        self.build()

    def button(self, label, style, callback, emoji=None, disabled=False):
        b = discord.ui.Button(label=label, style=style, emoji=emoji, disabled=disabled)
        b.callback = callback
        return b

    def toggle(self, on, callback):
        return self.button("ON" if on else "OFF", discord.ButtonStyle.success if on else discord.ButtonStyle.secondary,
                           callback, ui.emoji("cz_on" if on else "cz_off", "🟢" if on else "🔴"))

    def header(self, key, flip=None, on=False):
        e, f, name, sub = PAGES[key]
        text = T(f"## {ui.icon(e, f)}  {ui.fancy(name.upper())}\n-# {ui.tiny(sub)}")
        return discord.ui.Section(text, accessory=self.toggle(on, flip)) if flip else text

    def channel_pick(self, part, key, placeholder, kinds=None):
        current = gcfg(self.guild.id)[part].get(key)
        sel = discord.ui.ChannelSelect(placeholder=placeholder, min_values=0, max_values=1,
                                       channel_types=kinds or [discord.ChannelType.text, discord.ChannelType.news],
                                       default_values=[discord.Object(id=current)] if current else [])
        sel.callback = self.setter(part, key)
        return discord.ui.ActionRow(sel)

    def build(self):
        self.clear_items()
        g = gcfg(self.guild.id)
        p = self.page
        box = discord.ui.Container(accent_colour=ui.BLUE)
        nav = [self.button("Back", discord.ButtonStyle.secondary, self.go_home, ui.emoji("cz_previous", "⬅️"))]

        if p == "home":
            box.add_item(T(f"## {ui.icon('cz_gear', '🛠️')}  {ui.fancy('SERVER TOOLS')}\n"
                           f"-# {ui.tiny('handy tools for')} {self.guild.name}"))
            box.add_item(gap(True))
            status = {
                "announce": "-# Write  ·  preview  ·  post",
                "sticky": f"-# `{len(g['sticky']['items'])}` sticky channel(s)",
                "schedule": f"-# `{len(g['schedule']['items'])}` scheduled",
                "stats": f"{onoff(g['stats']['on'])}  ·  updates every 10 min",
                "apply": f"{onoff(g['apply']['on'])}  ·  `{g['apply']['count']}` received",
                "youtube": f"-# `{len(g['youtube']['items'])}` account(s) followed",
                "auto": f"{onoff(g['auto']['on'])}  ·  `{len(g['auto']['items'])}` replies",
                "cmds": f"-# `{len(g['cmds']['rules'])}` rule(s)  ·  admins are never blocked",
            }
            for i, (key, (e, f, name, sub)) in enumerate(PAGES.items()):
                if i:
                    box.add_item(space())
                box.add_item(discord.ui.Section(T(item(e, f, name, status[key])),
                    accessory=self.button("Open", discord.ButtonStyle.secondary, self.opener(key),
                                          ui.emoji("cz_gear", "⚙️"))))
            self.add_item(box)
            return self

        if p == "announce":
            a = g["announce"]
            box.add_item(self.header("announce"))
            box.add_item(gap(True))
            preview = a["text"].replace("\n", " ")
            box.add_item(discord.ui.Section(T(item("cz_pencil", "✏️", a["title"][:60] or "No title",
                f"-# {preview[:140]}{'…' if len(preview) > 140 else ''}" + ("  ·  🖼️ picture" if a.get("image") else ""))),
                accessory=self.button("Write", discord.ButtonStyle.secondary, self.ann_write, ui.emoji("cz_pencil", "✏️"))))
            box.add_item(T(item("cz_hash", "#️⃣", "Post in", "")))
            box.add_item(self.channel_pick("announce", "channel", "Pick the channel…"))
            rs = discord.ui.RoleSelect(placeholder="Ping a role (optional)…", min_values=0, max_values=1,
                                       default_values=[discord.Object(id=a["role"])] if a.get("role") else [])
            rs.callback = self.setter("announce", "role")
            box.add_item(discord.ui.ActionRow(rs))
            nav += [self.button("Preview", discord.ButtonStyle.secondary, self.ann_preview, ui.emoji("cz_spark", "✨")),
                    self.button("Post", discord.ButtonStyle.primary, self.ann_post, ui.emoji("cz_megaphone", "📢"))]

        elif p == "sticky":
            items = g["sticky"]["items"]
            box.add_item(self.header("sticky"))
            box.add_item(gap(True))
            box.add_item(T(item("cz_join", "➕", "Add or edit", "-# Pick a channel, then type its sticky message")))
            add = discord.ui.ChannelSelect(placeholder="Pick a channel…", min_values=1, max_values=1,
                                           channel_types=[discord.ChannelType.text])
            add.callback = self.sticky_add
            box.add_item(discord.ui.ActionRow(add))
            lines = [f"> <#{cid}>  ·  {it['text'][:60].replace(chr(10), ' ')}" for cid, it in list(items.items())[:10]]
            box.add_item(T("\n".join(lines) or "-# No sticky messages yet"))
            if items:
                rm = discord.ui.Select(placeholder="🗑️ Remove a sticky…", options=[
                    discord.SelectOption(label=f"#{(self.guild.get_channel(int(cid)).name if self.guild.get_channel(int(cid)) else cid)}"[:100],
                                         value=cid) for cid in list(items)[:25]])
                rm.callback = self.sticky_remove
                box.add_item(discord.ui.ActionRow(rm))

        elif p == "schedule":
            s = g["schedule"]
            box.add_item(self.header("schedule"))
            box.add_item(gap(True))
            box.add_item(T(item("cz_hash", "#️⃣", "Channel", f"-# New messages go here  ·  times are {tz_text(s['tz'])}")))
            box.add_item(self.channel_pick("schedule", "channel", "Pick the channel…"))
            lines = []
            for it in s["items"][:10]:
                when = "every day" if it["repeat"] == "daily" else "once" if it["repeat"] == "once" else f"every {it['repeat']}"
                lines.append(f"> `#{it['id']}`  `{it['h']:02d}:{it['m']:02d}`  {when}  ·  <#{it['channel']}>  ·  "
                             f"{it['text'][:40].replace(chr(10), ' ')}")
            box.add_item(T("\n".join(lines) or "-# Nothing scheduled yet"))
            if s["items"]:
                rm = discord.ui.Select(placeholder="🗑️ Remove a scheduled message…", options=[
                    discord.SelectOption(label=f"#{it['id']}  {it['h']:02d}:{it['m']:02d}  {it['text'][:60]}"[:100],
                                         value=str(it["id"])) for it in s["items"][:25]])
                rm.callback = self.sched_remove
                box.add_item(discord.ui.ActionRow(rm))
            nav.append(self.button("Add message", discord.ButtonStyle.primary, self.sched_add, ui.emoji("cz_timer", "⏰")))

        elif p == "stats":
            st = g["stats"]
            box.add_item(self.header("stats", self.stats_flip, st["on"]))
            box.add_item(gap(True))
            made = [f"> <#{cid}>" for cid in st["channels"].values() if self.guild.get_channel(cid)]
            box.add_item(T(item("cz_gauge", "📊", "Channels", "\n".join(made) or "-# None yet  ·  press Auto setup")))
            box.add_item(T("-# Locked voice channels at the top: 👥 Members · 🔊 In Voice · 💎 Boosts\n"
                           "-# Discord lets a channel be renamed 2 times in 10 minutes, so numbers update every ~10 min"))
            nav.append(self.button("Auto setup", discord.ButtonStyle.primary, self.stats_auto, ui.emoji("cz_spark", "✨")))

        elif p == "apply":
            a = g["apply"]
            role = self.guild.get_role(a.get("role") or 0)
            box.add_item(self.header("apply", self.apply_flip, a["on"]))
            box.add_item(gap(True))
            box.add_item(T(item("cz_shield", "🛡️", "Review channel", "-# Applications arrive here  ·  keep it staff-only")))
            box.add_item(self.channel_pick("apply", "review", "Pick the review channel…"))
            box.add_item(T(item("cz_crown", "🎁", "Role on accept", f"-# {role.mention if role else 'none'}")))
            rs = discord.ui.RoleSelect(placeholder="Role to give when accepted (optional)…", min_values=0, max_values=1,
                                       default_values=[discord.Object(id=role.id)] if role else [])
            rs.callback = self.setter("apply", "role")
            box.add_item(discord.ui.ActionRow(rs))
            box.add_item(discord.ui.Section(T(item("cz_bio", "❓", f"Questions  ·  {len(a['questions'])}",
                "-# " + "  ·  ".join(q[:30] for q in a["questions"]))),
                accessory=self.button("Edit", discord.ButtonStyle.secondary, self.apply_questions, ui.emoji("cz_pencil", "✏️"))))
            box.add_item(T(item("cz_hash", "#️⃣", "Post the Apply button in", "")))
            post = discord.ui.ChannelSelect(placeholder="Pick a channel to post the Apply button…", min_values=1,
                                            max_values=1, channel_types=[discord.ChannelType.text])
            post.callback = self.apply_post
            box.add_item(discord.ui.ActionRow(post))

        elif p == "youtube":
            y = g["youtube"]
            items = social_items(self.guild.id)
            box.add_item(self.header("youtube"))
            box.add_item(gap(True))
            box.add_item(T(item("cz_hash", "#️⃣", "Alert channel", "-# New posts are posted here")))
            box.add_item(self.channel_pick("youtube", "channel", "Pick the alert channel…"))
            rs = discord.ui.RoleSelect(placeholder="Ping a role for new posts (optional)…", min_values=0, max_values=1,
                                       default_values=[discord.Object(id=y["role"])] if y.get("role") else [])
            rs.callback = self.setter("youtube", "role")
            box.add_item(discord.ui.ActionRow(rs))
            box.add_item(T(f"{ui.icon('cz_link', '🔗')}  **{ui.fancy(f'Following  ·  {len(items)}/15')}**\n" +
                           ("\n".join(f"> {PLATFORMS.get(it.get('kind', 'rss'), ('', '📰'))[1]}  **{it.get('name', '?')[:60]}**"
                                      for it in items) or "-# Nothing yet  ·  add one below")))
            add = discord.ui.Select(placeholder="➕ Add an account or feed…", options=[
                discord.SelectOption(label=label, value=key, description=hint[:100], emoji=emo)
                for key, (label, emo, hint, ex) in PLATFORMS.items()])
            add.callback = self.yt_add
            box.add_item(discord.ui.ActionRow(add))
            if items:
                rm = discord.ui.Select(placeholder="🗑️ Stop following…", options=[
                    discord.SelectOption(label=it.get("name", "?")[:100], value=str(i),
                                         emoji=PLATFORMS.get(it.get("kind", "rss"), ("", "📰"))[1])
                    for i, it in enumerate(items[:25])])
                rm.callback = self.yt_remove
                box.add_item(discord.ui.ActionRow(rm))
            box.add_item(T("-# Instagram, X and TikTok have no free public feed: paste an RSS link for them "
                           "(from an RSS bridge site) as **Any RSS feed**"))

        elif p == "auto":
            au = g["auto"]
            box.add_item(self.header("auto", self.auto_flip, au["on"]))
            box.add_item(gap(True))
            lines = [f"> `{it['trigger'][:30]}`  →  {(it['reply'][:50] or '').replace(chr(10), ' ')} {it.get('react') or ''}"
                     + ("  ·  exact" if it.get("exact") else "") for it in au["items"][:12]]
            box.add_item(T(item("cz_bio", "💬", f"Replies  ·  {len(au['items'])}/25", "\n".join(lines) or "-# None yet")))
            if au["items"]:
                rm = discord.ui.Select(placeholder="🗑️ Remove an auto-reply…", options=[
                    discord.SelectOption(label=it["trigger"][:100], value=str(i), description=(it["reply"] or it.get("react") or "")[:100])
                    for i, it in enumerate(au["items"][:25])])
                rm.callback = self.auto_remove
                box.add_item(discord.ui.ActionRow(rm))
            nav.append(self.button("Add reply", discord.ButtonStyle.primary, self.auto_add, ui.emoji("cz_bio", "💬")))

        elif p == "cmds":
            rules = g["cmds"]["rules"]
            cmd = getattr(self, "cmd", None)
            box.add_item(self.header("cmds"))
            box.add_item(gap(True))
            box.add_item(discord.ui.Section(T(item("cz_bio", "⌨️", "Command",
                f"-# Editing **/{cmd}**" if cmd else "-# Choose which command to set rules for")),
                accessory=self.button("Choose", discord.ButtonStyle.secondary, self.cmd_choose, ui.emoji("cz_pencil", "✏️"))))
            if cmd:
                r = rules.get(cmd, {})
                box.add_item(T(item("cz_block", "⛔", "Blocked in", "-# It can't be used in these channels")))
                ch = discord.ui.ChannelSelect(placeholder="Pick channels (empty = nowhere blocked)…", min_values=0,
                                              max_values=25, default_values=[discord.Object(id=c) for c in r.get("block", [])[:25]])
                ch.callback = self.cmd_rule("block")
                box.add_item(discord.ui.ActionRow(ch))
                box.add_item(T(item("cz_crown", "🎭", "Only for roles", "-# Empty = everyone can use it")))
                rs = discord.ui.RoleSelect(placeholder="Pick roles (empty = everyone)…", min_values=0, max_values=25,
                                           default_values=[discord.Object(id=x) for x in r.get("roles", [])[:25]])
                rs.callback = self.cmd_rule("roles")
                box.add_item(discord.ui.ActionRow(rs))
                nav.append(self.button("Clear rule", discord.ButtonStyle.danger, self.cmd_clear, ui.emoji("cz_reset", "🔄")))
            lines = [f"> **/{name}**" + (f"  ·  ⛔ {len(r.get('block', []))} channel(s)" if r.get("block") else "")
                     + (f"  ·  🎭 {len(r['roles'])} role(s)" if r.get("roles") else "") for name, r in list(rules.items())[:12]]
            box.add_item(T("\n".join(lines) or "-# No rules yet"))

        box.add_item(gap(True))
        box.add_item(discord.ui.ActionRow(*nav))
        self.add_item(box)
        return self

    # ---------- command rules
    async def cmd_choose(self, inter):
        await inter.response.send_modal(CommandPickModal(self))

    def cmd_rule(self, key):
        async def callback(inter):
            rules = gcfg(inter.guild.id)["cmds"]["rules"]
            r = rules.setdefault(self.cmd, {"block": [], "roles": []})
            r[key] = [int(v) for v in inter.data.get("values", [])]
            if not r.get("block") and not r.get("roles"):
                rules.pop(self.cmd, None)
            _save()
            await self.redraw(inter)
        return callback

    async def cmd_clear(self, inter):
        gcfg(inter.guild.id)["cmds"]["rules"].pop(self.cmd, None)
        _save()
        await self.redraw(inter)

    # ---------- shared
    async def interaction_check(self, inter):
        if ui.config_locked(inter):
            await inter.response.send_message(embed=ui.error_card(ui.LOCKED_TEXT), ephemeral=True)
            return False
        if can_admin(inter.user):
            return True
        await inter.response.send_message(embed=ui.error_card("You need Manage Server to use this."), ephemeral=True)
        return False

    async def redraw(self, inter):
        self.build()
        if inter.response.is_done():
            if self.message is not None:
                await self.message.edit(view=self, allowed_mentions=NO_PINGS)
        else:
            await inter.response.edit_message(view=self, allowed_mentions=NO_PINGS)

    async def refresh(self):
        if self.message is not None:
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

    async def go_home(self, inter):
        self.page = "home"
        await self.redraw(inter)

    def setter(self, part, key):
        async def callback(inter):
            values = inter.data.get("values", [])
            gcfg(inter.guild.id)[part][key] = int(values[0]) if values else None
            _save()
            await self.redraw(inter)
        return callback

    # ---------- announcement
    async def ann_write(self, inter):
        await inter.response.send_modal(AnnounceModal(self, gcfg(inter.guild.id)["announce"]))

    async def ann_preview(self, inter):
        a = gcfg(inter.guild.id)["announce"]
        await inter.response.send_message(content="-# Preview · only you see this", embed=announce_embed(inter.guild, a),
                                          ephemeral=True)

    async def ann_post(self, inter):
        a = gcfg(inter.guild.id)["announce"]
        channel = inter.guild.get_channel(a.get("channel") or 0)
        if channel is None:
            return await fail(inter, "Pick the channel first.")
        role = inter.guild.get_role(a.get("role") or 0)
        try:
            msg = await channel.send(content=role.mention if role else None, embed=announce_embed(inter.guild, a),
                                     allowed_mentions=discord.AllowedMentions(roles=[role] if role else [], everyone=False))
        except discord.HTTPException as exc:
            return await fail(inter, f"I can't post in {channel.mention}: {exc}")
        await inter.response.send_message(embed=card("cz_megaphone", "📢", "Announcement Posted", [
            f"{ui.icon('cz_ok', '✅')}  {msg.jump_url}"], inter.user, ui.GREEN), ephemeral=True)

    # ---------- sticky
    async def sticky_add(self, inter):
        values = inter.data.get("values", [])
        channel = inter.guild.get_channel(int(values[0])) if values else None
        if channel is None:
            return await fail(inter, "Pick a text channel.")
        await inter.response.send_modal(StickyModal(self, channel))

    async def sticky_remove(self, inter):
        cid = inter.data.get("values", [""])[0]
        item = gcfg(inter.guild.id)["sticky"]["items"].pop(cid, None)
        _save()
        if item and item.get("last"):
            ch = inter.guild.get_channel(int(cid))
            if ch:
                try:
                    await ch.get_partial_message(item["last"]).delete()
                except discord.HTTPException:
                    pass
        await self.redraw(inter)

    # ---------- schedule
    async def sched_add(self, inter):
        if not gcfg(inter.guild.id)["schedule"].get("channel"):
            return await fail(inter, "Pick the channel first.")
        await inter.response.send_modal(ScheduleModal(self))

    async def sched_remove(self, inter):
        sid = int(inter.data.get("values", ["0"])[0])
        s = gcfg(inter.guild.id)["schedule"]
        s["items"] = [it for it in s["items"] if it["id"] != sid]
        _save()
        await self.redraw(inter)

    # ---------- stats
    async def stats_flip(self, inter):
        st = gcfg(inter.guild.id)["stats"]
        st["on"] = not st["on"]
        _save()
        await self.redraw(inter)

    async def stats_auto(self, inter):
        if not inter.guild.me.guild_permissions.manage_channels:
            return await fail(inter, "I need Manage Channels for this.")
        await inter.response.defer()
        try:
            await stats_setup(inter.guild, inter.user)
        except discord.HTTPException as exc:
            return await fail(inter, f"Couldn't make the channels: {exc}")
        await self.refresh()
        await inter.followup.send(embed=card("cz_gauge", "📊", "Stats Channels Ready", [
            "-# They're at the top of your channel list"], inter.user, ui.GREEN), ephemeral=True)

    # ---------- applications
    async def apply_flip(self, inter):
        a = gcfg(inter.guild.id)["apply"]
        a["on"] = not a["on"]
        _save()
        await self.redraw(inter)

    async def apply_questions(self, inter):
        await inter.response.send_modal(QuestionsModal(self, gcfg(inter.guild.id)["apply"]))

    async def apply_post(self, inter):
        values = inter.data.get("values", [])
        channel = inter.guild.get_channel(int(values[0])) if values else None
        if channel is None:
            return await fail(inter, "Pick a text channel.")
        e = discord.Embed(description=f"{ui.icon('cz_mail', '📝')}  **{ui.fancy('Staff Applications')}**\n"
                                      f"Want to help run **{inter.guild.name}**? Press **Apply** and answer a few questions.",
                          color=ui.BLUE)
        try:
            await channel.send(embed=ui.footer(e, "CHILL ZONE  •  Applications"), view=ApplyButton())
        except discord.HTTPException as exc:
            return await fail(inter, f"I can't post in {channel.mention}: {exc}")
        await inter.response.send_message(embed=card("cz_ok", "📝", "Apply Button Posted", [channel.mention],
                                                     inter.user, ui.GREEN), ephemeral=True)

    # ---------- youtube
    async def yt_add(self, inter):
        await inter.response.send_modal(SocialModal(self, inter.data.get("values", ["rss"])[0]))

    async def yt_remove(self, inter):
        i = int(inter.data.get("values", ["-1"])[0])
        items = social_items(inter.guild.id)
        if 0 <= i < len(items):
            items.pop(i)
            _save()
        await self.redraw(inter)

    # ---------- auto-responder
    async def auto_flip(self, inter):
        au = gcfg(inter.guild.id)["auto"]
        au["on"] = not au["on"]
        _save()
        await self.redraw(inter)

    async def auto_add(self, inter):
        await inter.response.send_modal(AutoModal(self))

    async def auto_remove(self, inter):
        i = int(inter.data.get("values", ["-1"])[0])
        au = gcfg(inter.guild.id)["auto"]
        if 0 <= i < len(au["items"]):
            au["items"].pop(i)
            _save()
        await self.redraw(inter)


# ============================================================ /announce =====
ANN_TYPES = {   # key: (icon, fallback, heading, colour)
    "announcement": ("cz_megaphone", "📢", "ANNOUNCEMENT", (64, 140, 255)),
    "update": ("cz_spark", "🆕", "SERVER UPDATE", (0, 210, 255)),
    "event": ("cz_boost", "🎉", "EVENT", (255, 90, 220)),
    "birthday": ("cz_spark", "🎂", "HAPPY BIRTHDAY", (255, 120, 200)),
    "important": ("cz_warn", "⚠️", "IMPORTANT", (255, 80, 90)),
    "maintenance": ("cz_gear", "🛠️", "MAINTENANCE", (255, 170, 60)),
    "giveaway": ("cz_crown", "🎁", "GIVEAWAY NEWS", (255, 215, 90)),
}


def _ping(guild, user, role):
    """(text, AllowedMentions) for the optional ping."""
    if role is None:
        return None, discord.AllowedMentions.none()
    if role.is_default():
        if not user.guild_permissions.mention_everyone:
            return None, discord.AllowedMentions.none()
        return "@everyone", discord.AllowedMentions(everyone=True, users=False, roles=False)
    return role.mention, discord.AllowedMentions(roles=[role], users=False, everyone=False)


def announce_view(guild, kind, title, text, author, ping=None, image=None):
    icon, fb, head, rgb = ANN_TYPES[kind]
    view = discord.ui.LayoutView(timeout=None)
    if ping:
        view.add_item(discord.ui.TextDisplay(ping))
    box = discord.ui.Container(accent_colour=discord.Colour.from_rgb(*rgb))
    top = discord.ui.TextDisplay(f"## {ui.icon(icon, fb)}  {ui.fancy(head)}\n"
                                 f"-# {guild.name}  ·  <t:{int(time.time())}:D>")
    if guild.icon:
        box.add_item(discord.ui.Section(top, accessory=discord.ui.Thumbnail(guild.icon.url)))
    else:
        box.add_item(top)
    box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.large))
    body = (f"### {title.strip()}\n" if (title or "").strip() else "") + text.strip()
    box.add_item(discord.ui.TextDisplay(body[:3600]))
    if image:
        box.add_item(discord.ui.MediaGallery(discord.MediaGalleryItem(f"attachment://{image}")))
    box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
    box.add_item(discord.ui.TextDisplay(f"-# {ui.icon('cz_crown', '👑')}  Posted by {author.mention}  ·  CHILL ZONE"))
    view.add_item(box)
    return view


def rules_text(raw):
    """Plain lines become neat numbered rules; lines starting with # - > or a number stay as they are."""
    out, n = [], 0
    for line in raw.strip().splitlines():
        t = line.strip()
        if not t:
            out.append("")
        elif re.match(r"^(#|-|>|\*|\d+[.)])", t):
            out.append(t)
        else:
            n += 1
            out.append(f"**`{n:02d}`**  {t}")
    return "\n".join(out)


def rules_view(guild, title, raw, author):
    view = discord.ui.LayoutView(timeout=None)
    box = discord.ui.Container(accent_colour=discord.Colour.from_rgb(150, 110, 255))
    top = discord.ui.TextDisplay(f"## {ui.icon('cz_book', '📜')}  {ui.fancy((title or 'Server Rules').upper())}\n"
                                 f"-# {guild.name}  ·  read these before you chat")
    if guild.icon:
        box.add_item(discord.ui.Section(top, accessory=discord.ui.Thumbnail(guild.icon.url)))
    else:
        box.add_item(top)
    box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.large))
    box.add_item(discord.ui.TextDisplay(rules_text(raw)[:3600]))
    box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
    box.add_item(discord.ui.TextDisplay(f"-# {ui.icon('cz_pencil', '✏️')}  Last updated <t:{int(time.time())}:R> by "
                                        f"{author.mention}  ·  breaking a rule can mean a warn, mute or ban"))
    view.add_item(box)
    return view


class AnnounceWriteModal(discord.ui.Modal):
    def __init__(self, kind, channel, role, image):
        super().__init__(title=f"{ANN_TYPES[kind][1]}  {ANN_TYPES[kind][2].title()}", timeout=900)
        self.kind, self.channel, self.role, self.image = kind, channel, role, image
        self.t = discord.ui.TextInput(max_length=150, required=False, placeholder="e.g. New music bot features!")
        self.x = discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=3400,
                                      placeholder="Write it here. Markdown works: **bold**, - lists, links")
        self.add_item(discord.ui.Label(text="Title", description="Optional big line on top", component=self.t))
        self.add_item(discord.ui.Label(text="Message", component=self.x))

    async def on_submit(self, inter):
        await inter.response.defer(ephemeral=True, thinking=True)
        ping, allowed = _ping(inter.guild, inter.user, self.role)
        kwargs = {}
        name = None
        if self.image is not None:
            ext = (self.image.filename.rsplit(".", 1)[-1] or "png").lower()[:4]
            name = f"announce.{ext}"
            try:
                kwargs["file"] = discord.File(io.BytesIO(await self.image.read()), name)
            except discord.HTTPException:
                name = None
        view = announce_view(inter.guild, self.kind, self.t.value, self.x.value, inter.user, ping, name)
        try:
            msg = await self.channel.send(view=view, allowed_mentions=allowed, **kwargs)
        except discord.HTTPException as exc:
            return await inter.followup.send(embed=ui.error_card(f"I can't post in {self.channel.mention}: {exc}"),
                                             ephemeral=True)
        if self.channel.type == discord.ChannelType.news:
            try:
                await msg.publish()                 # followers in other servers get it too
            except discord.HTTPException:
                pass
        await inter.followup.send(embed=card("cz_megaphone", "📢", "Announcement Posted",
                                             [f"{ui.icon('cz_ok', '✅')}  {msg.jump_url}"], inter.user, ui.GREEN),
                                  ephemeral=True)


class RulesModal(discord.ui.Modal):
    def __init__(self, channel, notify):
        super().__init__(title="📜  Server Rules", timeout=1800)
        self.channel, self.notify = channel, notify
        r = gcfg(channel.guild.id)["rules"]
        self.t = discord.ui.TextInput(default=r["title"] or "Server Rules", max_length=80)
        self.x = discord.ui.TextInput(style=discord.TextStyle.paragraph, default=r["text"] or None, max_length=3400,
                                      placeholder="One rule per line, I number them for you.\nBe respectful\nNo spam")
        self.w = discord.ui.TextInput(max_length=300, required=False, placeholder="e.g. Added rule 7: no self promo")
        self.add_item(discord.ui.Label(text="Title", component=self.t))
        self.add_item(discord.ui.Label(text="Rules", description="One rule per line  ·  # headings and - lists work",
                                       component=self.x))
        self.add_item(discord.ui.Label(text="What changed?", description="Shown in the 'Rules Updated' announcement",
                                       component=self.w))

    async def on_submit(self, inter):
        await inter.response.defer(ephemeral=True, thinking=True)
        g = gcfg(inter.guild.id)
        r = g["rules"]
        r["title"], r["text"] = self.t.value.strip(), self.x.value
        view = rules_view(inter.guild, r["title"], r["text"], inter.user)
        msg, edited = None, False
        if r.get("message") and r.get("channel") == self.channel.id:
            try:
                msg = await self.channel.fetch_message(r["message"])
                await msg.edit(view=view, allowed_mentions=NO_PINGS)
                edited = True
            except discord.HTTPException:
                msg = None
        if msg is None:
            try:
                msg = await self.channel.send(view=view, allowed_mentions=NO_PINGS)
            except discord.HTTPException as exc:
                return await inter.followup.send(embed=ui.error_card(f"I can't post in {self.channel.mention}: {exc}"),
                                                 ephemeral=True)
        r["channel"], r["message"] = self.channel.id, msg.id
        _save()
        lines = [f"{ui.icon('cz_ok', '✅')}  {'Updated' if edited else 'Posted'}  ›  {msg.jump_url}"]
        ann = inter.guild.get_channel(g["announce"].get("channel") or 0)
        if self.notify and edited and ann is not None and ann.id != self.channel.id:
            what = (self.w.value or "").strip() or "The server rules were updated."
            note = f"{what}\n\n{ui.icon('cz_book', '📜')}  Read them here  ›  {msg.jump_url}"
            try:
                await ann.send(view=announce_view(inter.guild, "update", "📜 Rules Updated", note, inter.user),
                               allowed_mentions=NO_PINGS)
                lines.append(f"{ui.icon('cz_megaphone', '📢')}  Told everyone in {ann.mention}")
            except discord.HTTPException:
                pass
        elif self.notify and edited and ann is None:
            lines.append("-# Pick an announcement channel in `/servertools` → Announcement to auto-post 'Rules Updated'")
        await inter.followup.send(embed=card("cz_book", "📜", "Rules Saved", lines, inter.user, ui.GREEN), ephemeral=True)


announce_g = app_commands.Group(name="announce", description="Post neat announcements and keep the rules message updated",
                                guild_only=True, default_permissions=discord.Permissions(manage_guild=True))


def _ann_check(inter):
    if ui.config_locked(inter):
        return ui.LOCKED_TEXT
    if not can_admin(inter.user):
        return "You need Manage Server to post announcements."
    return None


@announce_g.command(name="post", description="Post an announcement from the bot: pick a style, then write it")
@app_commands.describe(style="How it looks", channel="Where (empty = your announcement channel, or here)",
                       ping="Role to ping (pick @everyone to ping everyone)", image="Optional picture at the bottom")
@app_commands.choices(style=[app_commands.Choice(name=f"{v[1]} {v[2].title()}", value=k) for k, v in ANN_TYPES.items()])
async def announce_post(inter: discord.Interaction, style: app_commands.Choice[str],
                        channel: discord.TextChannel = None, ping: discord.Role = None,
                        image: discord.Attachment = None):
    err = _ann_check(inter)
    if err:
        return await fail(inter, err)
    target = channel or inter.guild.get_channel(gcfg(inter.guild.id)["announce"].get("channel") or 0) or inter.channel
    if image is not None and not (image.content_type or "").startswith("image/"):
        return await fail(inter, "The picture must be an image (PNG / JPG / GIF).")
    await inter.response.send_modal(AnnounceWriteModal(style.value, target, ping, image))


@announce_g.command(name="rules", description="Write or update the rules message (edits the same message every time)")
@app_commands.describe(channel="Rules channel (empty = the one used last time, or here)",
                       notify="Post a 'Rules Updated' note in the announcement channel")
async def announce_rules(inter: discord.Interaction, channel: discord.TextChannel = None, notify: bool = True):
    err = _ann_check(inter)
    if err:
        return await fail(inter, err)
    target = channel or inter.guild.get_channel(gcfg(inter.guild.id)["rules"].get("channel") or 0) or inter.channel
    await inter.response.send_modal(RulesModal(target, notify))


@announce_g.command(name="channel", description="Set the default announcement channel")
@app_commands.describe(channel="Announcements go here when you don't pick one")
async def announce_channel(inter: discord.Interaction, channel: discord.TextChannel):
    err = _ann_check(inter)
    if err:
        return await fail(inter, err)
    gcfg(inter.guild.id)["announce"]["channel"] = channel.id
    _save()
    await inter.response.send_message(embed=card("cz_ok", "✅", "Announcement Channel", [channel.mention], inter.user,
                                                 ui.GREEN), ephemeral=True)


@app_commands.command(name="servertools", description="Announcements, sticky & scheduled messages, stats, applications, YouTube, auto-replies")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def servertools_cmd(inter: discord.Interaction):
    if ui.config_locked(inter):
        return await inter.response.send_message(embed=ui.error_card(ui.LOCKED_TEXT), ephemeral=True)
    if not can_admin(inter.user):
        return await fail(inter, "You need Manage Server to use this.")
    panel = ToolsPanel(inter.guild)
    await inter.response.send_message(view=panel, allowed_mentions=NO_PINGS)
    panel.message = await inter.original_response()


async def tools_loop():
    await _bot.wait_until_ready()
    tick = 0
    while not _bot.is_closed():
        for guild in list(_bot.guilds):
            try:
                await schedule_tick(guild)
                if tick % 10 == 0:
                    await stats_tick(guild)
                    await youtube_tick(guild)
            except Exception as exc:
                print(f"[servertools] loop error ({guild.name}): {exc}")
        tick += 1
        await asyncio.sleep(60)


def setup_servertools(bot):
    global _bot
    if getattr(bot, "_chill_servertools", False):
        return
    bot._chill_servertools = True
    _bot = bot
    ui.bind(bot)
    _load()
    bot.tree.add_command(servertools_cmd)
    bot.tree.add_command(announce_g)
    bot.add_dynamic_items(ApplyDecide)
    original_check = bot.tree.interaction_check

    async def gated(inter):
        if not await command_gate(inter):
            return False
        return await original_check(inter)
    bot.tree.interaction_check = gated
    bot.add_listener(on_sticky, "on_message")
    bot.add_listener(on_auto, "on_message")
    started = {"done": False}

    async def ready():
        if not started["done"]:
            started["done"] = True
            bot.add_view(ApplyButton())
            asyncio.create_task(tools_loop())
    bot.add_listener(ready, "on_ready")
    print("🛠️ CHILL ZONE Server Tools loaded.")
