"""CHILL ZONE Engage: fun features that keep a server active.

bot.py loads it with:
    import engage
    engage.setup_engage(bot)

/engage            -> one panel for everything below (Manage Server)
/birthday set | remove | list   -> members save their birthday

  💡 Suggestions   members press "Suggest", the idea is posted with 👍 / 👎, staff press Approve / Deny
  ⭐ Starboard     messages that get enough ⭐ are copied to a starboard channel
  🎂 Birthdays     a wish (and a birthday role for the day) on everyone's birthday
  🔢 Counting      count up together in one channel, a wrong number starts again from 1
  📜 Daily post    a Thirukkural or a question of the day, every day at the time you pick
  🤫 Confessions   members post without their name (staff can still see who in the log channel)
Settings live in engage.json. Buttons keep working after a restart.
"""
import asyncio
import io
import json
import os
import random
import re
import time
from datetime import datetime, timedelta, timezone

import aiohttp
import discord
from discord import app_commands

import cz_ui as ui

DATA_FILE = "engage.json"
KURAL_FILE = "thirukkural.json"
KURAL_URL = "https://raw.githubusercontent.com/tk120404/thirukkural/master/thirukkural.json"
NO_PINGS = discord.AllowedMentions.none()
DANGER = ("administrator", "manage_guild", "manage_roles", "manage_channels", "ban_members", "kick_members",
          "manage_webhooks", "manage_messages", "moderate_members", "mention_everyone")
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December"]

QUESTIONS = [
    "What song have you had on repeat this week?",
    "If you could live in any movie for a day, which one would it be?",
    "What's one small thing that always makes your day better?",
    "Tea or coffee, and how do you take it?",
    "What's the best thing you ate this month?",
    "Which place in Tamil Nadu should everyone visit at least once?",
    "If you could learn any skill overnight, what would it be?",
    "What's a game you'll never get bored of?",
    "Beach, mountains or city: where would you go this weekend?",
    "What's the funniest thing that happened to you this year?",
    "Which actor's dialogue do you quote the most?",
    "What would you do with a free day and no phone?",
    "Night owl or early bird?",
    "What's a movie you can watch again and again?",
    "If you started a YouTube channel, what would it be about?",
    "What's the best advice anyone ever gave you?",
    "Which festival do you enjoy the most, and why?",
    "What's your go-to song for a long drive?",
    "If you could have dinner with anyone, who would it be?",
    "What's one app you can't live without?",
    "Biryani or parotta? Defend your answer.",
    "What's a hobby you'd like to start this year?",
    "What was your favourite cartoon as a kid?",
    "If you won a lottery today, what's the first thing you'd buy?",
    "Which music director's songs never get old for you?",
    "What's the most useless talent you have?",
    "Rain or summer?",
    "What's something you're proud of this month?",
    "Which superpower would you pick: flying, invisibility or teleporting?",
    "What's the best series you've watched recently?",
    "What's your comfort food after a long day?",
    "If you could visit any country tomorrow, where would you go?",
    "What's one thing people always get wrong about you?",
    "Cricket, football or something else?",
    "What's the last thing that made you laugh out loud?",
    "Which year of school or college was your best?",
    "What's a word or phrase you say way too often?",
    "If your life had a theme song, what would it be?",
    "What's a goal you want to finish before this year ends?",
    "Which emoji do you use the most?",
    "What's the most beautiful place you've ever seen?",
    "Would you rather read the book or watch the movie?",
    "What's a food you hated as a kid but love now?",
    "If you could master one instrument, which one?",
    "What's the best gift you've ever received?",
    "Which old song deserves to be popular again?",
    "What does your perfect Sunday look like?",
    "What's one thing you want to tell your younger self?",
    "Pick one: no music for a year, or no movies for a year?",
    "What made you join this server?",
]

_bot = None
data = {}
_kurals = []
_star_locks = {}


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
        print(f"[engage] couldn't save: {exc}")


DEFAULTS = {
    "suggest": {"on": False, "channel": None, "count": 0, "items": {}},
    "star": {"on": False, "channel": None, "emoji": "⭐", "need": 3, "posts": {}},
    "bday": {"on": False, "channel": None, "role": None, "tz": 5.5,
             "text": "Happy birthday {user}! 🎂\nHave an amazing day 💖", "users": {}, "given": {}},
    "count": {"on": False, "channel": None, "now": 0, "last": None, "best": 0},
    "daily": {"on": False, "channel": None, "mode": "kural", "hour": 8, "tz": 5.5, "last": None, "kural": 0, "q": 0},
    "confess": {"on": False, "channel": None, "log": None, "count": 0},
}


def gcfg(guild_id):
    g = data.setdefault(str(guild_id), {})
    for part, values in DEFAULTS.items():
        sub = g.setdefault(part, {})
        for k, v in values.items():
            sub.setdefault(k, json.loads(json.dumps(v)))
    return g


def local_now(tz):
    return datetime.now(timezone.utc) + timedelta(hours=float(tz))


def tz_text(tz):
    sign = "+" if tz >= 0 else "-"
    h, m = divmod(int(round(abs(tz) * 60)), 60)
    return f"UTC{sign}{h}" + (f":{m:02d}" if m else "")


def can_admin(member):
    p = getattr(member, "guild_permissions", None)
    return member.id == member.guild.owner_id or bool(p and (p.manage_guild or p.administrator))


def is_staff(member):
    p = getattr(member, "guild_permissions", None)
    return member.id == member.guild.owner_id or bool(p and (p.manage_messages or p.manage_guild or p.administrator))


def safe_role(guild, role):
    return (role is not None and not role.managed and not role.is_default() and guild.me is not None
            and role < guild.me.top_role and not any(getattr(role.permissions, p, False) for p in DANGER))


def card(icon_name, fallback, title, lines, user, color=None, foot="CHILL ZONE  •  Engage"):
    return ui.done_card(icon_name, fallback, title, lines, user, color, foot)


async def fail(inter, text):
    kwargs = {"embed": ui.error_card(text), "ephemeral": True}
    if inter.response.is_done():
        await inter.followup.send(**kwargs)
    else:
        await inter.response.send_message(**kwargs)


def footer(e, text):
    return ui.footer(e, f"CHILL ZONE  •  {text}")


# ============================================================ SUGGESTIONS ====
STATUS = {"open": ("🟡", "Open  ·  vote with 👍 or 👎", ui.BLUE),
          "ok": ("✅", "Approved", ui.GREEN),
          "no": ("⛔", "Denied", ui.RED)}


def suggestion_embed(guild, num, item):
    mark, text, colour = STATUS[item.get("status", "open")]
    lines = [f"{ui.icon('cz_spark', '💡')}  **{ui.fancy(f'Suggestion #{num}')}**", "",
             item["text"][:1500], "",
             f"{ui.icon('cz_user', '👤')}  <@{item['author']}>"]
    if item.get("status", "open") == "open":
        lines.append(f"-# {mark}  {text}")
    else:
        votes = f"  ·  👍 `{item.get('up', 0)}`  👎 `{item.get('down', 0)}`"
        lines.append(f"{mark}  **{text}** by <@{item.get('by')}>{votes}")
        if item.get("note"):
            lines.append(f"-# {item['note'][:300]}")
    e = discord.Embed(description="\n".join(lines), color=colour)
    return footer(e, "Suggestions")


class SuggestModal(discord.ui.Modal):
    def __init__(self):
        super().__init__(title="Your suggestion", timeout=600)
        self.box = discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=1000,
                                        placeholder="What should we add or change?")
        self.add_item(discord.ui.Label(text="Suggestion", description="Everyone can vote on it", component=self.box))

    async def on_submit(self, inter):
        s = gcfg(inter.guild.id)["suggest"]
        channel = inter.guild.get_channel(s.get("channel") or 0)
        if not s["on"] or channel is None:
            return await fail(inter, "Suggestions are turned off right now.")
        s["count"] += 1
        num = s["count"]
        item = {"author": inter.user.id, "text": self.box.value.strip(), "status": "open"}
        view = discord.ui.View(timeout=None)
        view.add_item(SuggestDecide("ok", num))
        view.add_item(SuggestDecide("no", num))
        try:
            msg = await channel.send(embed=suggestion_embed(inter.guild, num, item), view=view, allowed_mentions=NO_PINGS)
            for emoji in ("👍", "👎"):
                await msg.add_reaction(emoji)
        except discord.HTTPException as exc:
            s["count"] -= 1
            return await fail(inter, f"I couldn't post it: {exc}")
        item["msg"], item["channel"] = msg.id, channel.id
        s["items"][str(num)] = item
        _save()
        await inter.response.send_message(embed=card("cz_spark", "💡", "Suggestion Posted", [
            f"{ui.icon('cz_ok', '✅')}  {msg.jump_url}"], inter.user, ui.GREEN, "CHILL ZONE  •  Suggestions"),
            ephemeral=True)


class NoteModal(discord.ui.Modal):
    def __init__(self, action, num, message):
        super().__init__(title="Approve suggestion" if action == "ok" else "Deny suggestion", timeout=600)
        self.action, self.num, self.message = action, num, message
        self.box = discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=300, required=False,
                                        placeholder="Optional: a short reason")
        self.add_item(discord.ui.Label(text="Reason", description="Shown under the suggestion", component=self.box))

    async def on_submit(self, inter):
        s = gcfg(inter.guild.id)["suggest"]
        item = s["items"].get(str(self.num))
        if item is None:
            return await fail(inter, "I can't find that suggestion anymore.")
        up = down = 0
        for r in getattr(self.message, "reactions", []):
            if str(r.emoji) == "👍":
                up = max(0, r.count - (1 if r.me else 0))
            elif str(r.emoji) == "👎":
                down = max(0, r.count - (1 if r.me else 0))
        item.update(status=self.action, by=inter.user.id, note=(self.box.value or "").strip(), up=up, down=down)
        _save()
        await inter.response.edit_message(embed=suggestion_embed(inter.guild, self.num, item), view=None)


class SuggestDecide(discord.ui.DynamicItem[discord.ui.Button], template=r"cz:sg:(?P<a>ok|no):(?P<n>[0-9]+)"):
    def __init__(self, action, num):
        super().__init__(discord.ui.Button(
            label="Approve" if action == "ok" else "Deny",
            style=discord.ButtonStyle.success if action == "ok" else discord.ButtonStyle.danger,
            emoji=ui.emoji("cz_ok", "✅") if action == "ok" else ui.emoji("cz_error", "⛔"),
            custom_id=f"cz:sg:{action}:{num}"))
        self.action, self.num = action, num

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["a"], int(match["n"]))

    async def callback(self, inter):
        if not is_staff(inter.user):
            return await fail(inter, "Only the staff can approve or deny suggestions.")
        await inter.response.send_modal(NoteModal(self.action, self.num, inter.message))


class SuggestButton(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Suggest", style=discord.ButtonStyle.primary, emoji="💡", custom_id="cz:sg:new")
    async def new(self, inter, button):
        s = gcfg(inter.guild.id)["suggest"]
        if not s["on"] or not inter.guild.get_channel(s.get("channel") or 0):
            return await fail(inter, "Suggestions are turned off right now.")
        await inter.response.send_modal(SuggestModal())


# ============================================================== STARBOARD ====
async def on_star(payload):
    if payload.guild_id is None:
        return
    guild = _bot.get_guild(payload.guild_id)
    if guild is None:
        return
    st = gcfg(guild.id)["star"]
    if not st["on"] or str(payload.emoji) != st["emoji"] or payload.channel_id == st.get("channel"):
        return
    board = guild.get_channel(st.get("channel") or 0)
    source = guild.get_channel(payload.channel_id) or guild.get_thread(payload.channel_id)
    if board is None or source is None:
        return
    lock = _star_locks.setdefault(payload.message_id, asyncio.Lock())
    async with lock:
        try:
            msg = await source.fetch_message(payload.message_id)
        except discord.HTTPException:
            return
        if msg.author.bot:
            return
        count = next((r.count for r in msg.reactions if str(r.emoji) == st["emoji"]), 0)
        posted = st["posts"].get(str(msg.id))
        head = f"{st['emoji']}  **{count}**  ·  {source.mention}"
        if posted:
            try:
                star_msg = await board.fetch_message(posted)
                await star_msg.edit(content=head, allowed_mentions=NO_PINGS)
            except discord.HTTPException:
                pass
            return
        if count < int(st["need"]):
            return
        e = discord.Embed(description=(msg.content or "")[:3500], color=discord.Colour.from_rgb(255, 200, 0),
                          timestamp=msg.created_at)
        e.set_author(name=msg.author.display_name, icon_url=msg.author.display_avatar.url)
        image = next((a.url for a in msg.attachments if (a.content_type or "").startswith("image/")), None)
        if image:
            e.set_image(url=image)
        elif msg.attachments:
            e.add_field(name="Attachment", value=f"[{msg.attachments[0].filename}]({msg.attachments[0].url})")
        view = discord.ui.View()
        view.add_item(discord.ui.Button(style=discord.ButtonStyle.link, label="Jump to message", url=msg.jump_url))
        try:
            star_msg = await board.send(content=head, embed=footer(e, "Starboard"), view=view, allowed_mentions=NO_PINGS)
        except discord.HTTPException:
            return
        st["posts"][str(msg.id)] = star_msg.id
        if len(st["posts"]) > 2000:
            for k in list(st["posts"])[:500]:
                st["posts"].pop(k, None)
        _save()
    if not lock.locked():
        _star_locks.pop(payload.message_id, None)


# ============================================================== BIRTHDAYS ====
def today_key(dt):
    return f"{dt.day:02d}-{dt.month:02d}"


def is_their_day(saved, now):
    if saved == today_key(now):
        return True
    leap = now.year % 4 == 0 and (now.year % 100 != 0 or now.year % 400 == 0)
    return saved == "29-02" and not leap and today_key(now) == "28-02"


async def birthday_tick(guild):
    b = gcfg(guild.id)["bday"]
    if not b["on"]:
        return
    now = local_now(b["tz"])
    today = now.strftime("%Y-%m-%d")
    role = guild.get_role(b.get("role") or 0)
    changed = False
    for uid, date in list(b["given"].items()):          # yesterday's birthday role comes off
        if date != today:
            member = guild.get_member(int(uid))
            if member and role and role in member.roles:
                try:
                    await member.remove_roles(role, reason="Birthday is over")
                except discord.HTTPException:
                    pass
            b["given"].pop(uid, None)
            changed = True
    channel = guild.get_channel(b.get("channel") or 0)
    for uid, saved in b["users"].items():
        if not is_their_day(saved, now) or b["given"].get(uid) == today:
            continue
        member = guild.get_member(int(uid))
        if member is None:
            continue
        b["given"][uid] = today
        changed = True
        if role and safe_role(guild, role):
            try:
                await member.add_roles(role, reason="Happy birthday")
            except discord.HTTPException:
                pass
        if channel is not None:
            try:
                await send_bday_wish(guild, channel, member)
            except Exception as exc:
                print(f"[engage] birthday wish failed in {guild.name}: {exc}")
    if changed:
        _save()

# ============================================================ BIRTHDAY BANNER ===
BDAY_DIR = "birthday_media"


def bday_bg_path(guild_id):
    return os.path.join(BDAY_DIR, f"{guild_id}.png")


def render_bday_banner(name, avatar_bytes, server, bg_path=None, note=""):
    """1200x480 neon birthday banner (PNG bytes). Optional custom background picture."""
    import io
    from PIL import Image, ImageDraw, ImageFilter, ImageOps
    import player_card as pc

    W, H = 1200, 480
    rnd = random.Random(name)
    # ---- background
    img = None
    if bg_path and os.path.exists(bg_path):
        try:
            img = ImageOps.fit(Image.open(bg_path).convert("RGB"), (W, H), Image.LANCZOS).convert("RGBA")
            shade = Image.new("RGBA", (W, H), (8, 4, 24, 0))
            sd = ImageDraw.Draw(shade)
            for x in range(W):                      # darker on the text side so words stay readable
                a = int(70 + 120 * min(1, max(0, (x - 300) / 500)))
                sd.line([(x, 0), (x, H)], fill=(8, 4, 24, a))
            img = Image.alpha_composite(img, shade)
        except Exception:
            img = None
    if img is None:
        img = Image.new("RGBA", (W, H))
        d = ImageDraw.Draw(img)
        for y in range(H):
            t = y / H
            d.line([(0, y), (W, y)], fill=(int(30 + 10 * t), int(8 + 10 * t), int(62 + 30 * t), 255))
        glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        g = ImageDraw.Draw(glow)
        g.ellipse((-160, -200, 520, 420), fill=(255, 60, 200, 120))
        g.ellipse((760, 180, 1360, 700), fill=(40, 190, 255, 110))
        g.ellipse((520, -260, 980, 160), fill=(150, 80, 255, 90))
        img = Image.alpha_composite(img, glow.filter(ImageFilter.GaussianBlur(110)))
    # ---- confetti + sparkles
    fx = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    f = ImageDraw.Draw(fx)
    colours = [(255, 90, 210), (0, 220, 255), (255, 215, 90), (160, 110, 255), (90, 255, 170)]
    for _ in range(110):
        x, y = rnd.randint(0, W), rnd.randint(0, H)
        if (60 < x < 420 and 60 < y < 420) or (440 < x < 1130 and 40 < y < 400):   # keep photo + words clean
            continue
        c = rnd.choice(colours) + (rnd.randint(140, 230),)
        s = rnd.randint(4, 10)
        if rnd.random() < 0.5:
            f.ellipse((x, y, x + s, y + s), fill=c)
        else:
            f.rounded_rectangle((x, y, x + s * 2, y + s), radius=2, fill=c)
    for _ in range(12):
        x, y, s = rnd.randint(440, W - 30), rnd.choice((rnd.randint(22, 36), rnd.randint(410, H - 28))), rnd.randint(5, 11)
        c = (255, 255, 255, 220)
        f.polygon([(x, y - s), (x + s // 3, y - s // 3), (x + s, y), (x + s // 3, y + s // 3),
                   (x, y + s), (x - s // 3, y + s // 3), (x - s, y), (x - s // 3, y - s // 3)], fill=c)
    img = Image.alpha_composite(img, fx)
    # ---- neon frame
    frame = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    fr = ImageDraw.Draw(frame)
    fr.rounded_rectangle((14, 14, W - 15, H - 15), radius=34, outline=(255, 90, 220, 255), width=4)
    img = Image.alpha_composite(img, frame.filter(ImageFilter.GaussianBlur(9)))
    img = Image.alpha_composite(img, frame)
    # ---- avatar with glowing ring
    AV, ax, ay = 290, 95, (H - 290) // 2
    try:
        av = Image.open(io.BytesIO(avatar_bytes)).convert("RGBA").resize((AV, AV), Image.LANCZOS)
    except Exception:
        av = Image.new("RGBA", (AV, AV), (60, 70, 120, 255))
    mask = Image.new("L", (AV * 3, AV * 3), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, AV * 3 - 1, AV * 3 - 1), fill=255)
    mask = mask.resize((AV, AV), Image.LANCZOS)
    ring = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    r = ImageDraw.Draw(ring)
    for i, col in enumerate(((0, 220, 255), (150, 110, 255), (255, 90, 220))):
        pad = 8 + i * 4
        r.arc((ax - pad, ay - pad, ax + AV + pad, ay + AV + pad), start=120 * i - 90, end=120 * i + 30,
              fill=col + (255,), width=8)
    img = Image.alpha_composite(img, ring.filter(ImageFilter.GaussianBlur(10)))
    img = Image.alpha_composite(img, ring)
    img.paste(av, (ax, ay), mask)
    # ---- words
    tx, max_w = 450, W - 450 - 60
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    pc.draw_text(gd, (tx, 92), "BIRTHDAY", 118, True, (255, 80, 220, 255))
    img = Image.alpha_composite(img, glow.filter(ImageFilter.GaussianBlur(14)))
    d = ImageDraw.Draw(img)
    x = tx + 4
    for ch in "HAPPY":                              # wide letter spacing
        pc.draw_text(d, (x, 52), ch, 44, True, (0, 225, 255))
        x += pc.text_w(d, ch, 44, True) + 16
    pc.draw_text(d, (tx, 92), "BIRTHDAY", 118, True, (255, 255, 255))
    d.rounded_rectangle((tx + 4, 238, tx + 150, 244), radius=3, fill=(255, 90, 220))
    d.rounded_rectangle((tx + 160, 238, tx + 200, 244), radius=3, fill=(0, 220, 255))
    size = 62
    while size > 34 and pc.text_w(d, name, size, True) > max_w:
        size -= 4
    pc.draw_text(d, (tx, 266), pc.fit(d, name, size, True, max_w), size, True, (255, 222, 110))
    line = note or f"Wishing you a wonderful day  ·  {server}"
    pc.draw_text(d, (tx, 362), pc.fit(d, line, 28, False, max_w), 28, False, (225, 230, 255))
    out = io.BytesIO()
    img.convert("RGB").save(out, "PNG")
    return out.getvalue()


async def send_bday_wish(guild, channel, member, text=None, by=None, image=None):
    """Post the birthday wish: your own picture (image = (bytes, filename)) or the neon banner."""
    b = gcfg(guild.id)["bday"]
    if image:
        png, fname = image
    else:
        try:
            avatar = await member.display_avatar.replace(size=512, static_format="png").read()
        except Exception:
            avatar = b""
        png = await asyncio.to_thread(render_bday_banner, member.display_name, avatar, guild.name,
                                      bday_bg_path(guild.id))
        fname = "birthday.png"
    wish = (text or b["text"]).replace("{user}", member.mention).replace("{name}", member.display_name) \
                              .replace("{server}", guild.name)
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.TextDisplay(f"{member.mention}  🎉"))
    box = discord.ui.Container(accent_colour=discord.Colour.from_rgb(255, 90, 220))
    box.add_item(discord.ui.TextDisplay(f"## {ui.icon('cz_spark', '🎂')}  {ui.fancy('HAPPY BIRTHDAY')}\n"
                                        f"-# {ui.tiny('today is a special day for')} **{member.display_name}**"))
    box.add_item(discord.ui.MediaGallery(discord.MediaGalleryItem(f"attachment://{fname}")))
    box.add_item(discord.ui.TextDisplay(wish[:1800]))
    box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
    box.add_item(discord.ui.TextDisplay(f"-# {ui.icon('cz_crown', '💖')}  "
                                        + (f"Wished by {by.mention}  ·  " if by else "")
                                        + f"{guild.name}  ·  `/birthday set` to get yours"))
    view.add_item(box)
    return await channel.send(view=view, file=discord.File(io.BytesIO(png), fname),
                              allowed_mentions=discord.AllowedMentions(users=[member], roles=False, everyone=False))


birthday_g = app_commands.Group(name="birthday", description="Save your birthday and get a wish on the day",
                                guild_only=True)


@birthday_g.command(name="set", description="Save your birthday (day and month)")
@app_commands.describe(day="Day of the month", month="Month")
@app_commands.choices(month=[app_commands.Choice(name=m, value=i + 1) for i, m in enumerate(MONTHS)])
async def birthday_set(inter: discord.Interaction, day: app_commands.Range[int, 1, 31], month: app_commands.Choice[int]):
    try:
        datetime(2024, month.value, day)
    except ValueError:
        return await fail(inter, f"{MONTHS[month.value - 1]} doesn't have {day} days.")
    b = gcfg(inter.guild.id)["bday"]
    b["users"][str(inter.user.id)] = f"{day:02d}-{month.value:02d}"
    _save()
    lines = [f"{ui.icon('cz_spark', '🎂')}  **{day} {MONTHS[month.value - 1]}**"]
    if not b["on"]:
        lines.append("-# Birthdays are off in this server right now, an admin can turn them on in /engage")
    await inter.response.send_message(embed=card("cz_ok", "✅", "Birthday Saved", lines, inter.user, ui.GREEN,
                                                 "CHILL ZONE  •  Birthdays"), ephemeral=True)


@birthday_g.command(name="remove", description="Forget your birthday")
async def birthday_remove(inter: discord.Interaction):
    b = gcfg(inter.guild.id)["bday"]
    gone = b["users"].pop(str(inter.user.id), None)
    _save()
    if gone is None:
        return await fail(inter, "You haven't saved a birthday here.")
    await inter.response.send_message(embed=card("cz_trash", "🗑️", "Birthday Removed", [], inter.user, ui.RED,
                                                 "CHILL ZONE  •  Birthdays"), ephemeral=True)


@birthday_g.command(name="list", description="The next 10 birthdays in this server")
async def birthday_list(inter: discord.Interaction):
    b = gcfg(inter.guild.id)["bday"]
    now = local_now(b["tz"])
    upcoming = []
    for uid, saved in b["users"].items():
        if inter.guild.get_member(int(uid)) is None:
            continue
        d, m = (int(x) for x in saved.split("-"))
        year = now.year
        try:
            when = datetime(year, m, d)
        except ValueError:
            when = datetime(year, 2, 28)
        if (when.month, when.day) < (now.month, now.day):
            try:
                when = datetime(year + 1, m, d)
            except ValueError:
                when = datetime(year + 1, 2, 28)
        upcoming.append(((when - now.replace(tzinfo=None, hour=0, minute=0, second=0, microsecond=0)).days, uid, d, m))
    upcoming.sort()
    lines = [f"{'🎉' if days == 0 else '🎂'}  <@{uid}>  ›  **{d} {MONTHS[m - 1][:3]}**  ·  "
             f"{'today!' if days == 0 else f'in {days} day' + ('s' if days != 1 else '')}"
             for days, uid, d, m in upcoming[:10]]
    body = [f"{ui.icon('cz_spark', '🎂')}  **{ui.fancy('Upcoming Birthdays')}**", f"-# {inter.guild.name}", "",
            *(lines or ["-# Nobody saved a birthday yet  ·  `/birthday set`"])]
    await inter.response.send_message(embed=footer(discord.Embed(description="\n".join(body), color=ui.BLUE),
                                                   "Birthdays"), allowed_mentions=NO_PINGS)


def _can_wish(member):
    p = member.guild_permissions
    return member.id == member.guild.owner_id or p.manage_guild or p.manage_messages or p.administrator


@birthday_g.command(name="wish", description="Wish a member happy birthday with the neon banner")
@app_commands.describe(member="Who has the birthday", message="Your own wish (empty = the server's birthday message)",
                       channel="Where to post (empty = the birthday channel, or here)",
                       image="Your own birthday picture (empty = the neon banner)")
async def birthday_wish(inter: discord.Interaction, member: discord.Member, message: str = None,
                        channel: discord.TextChannel = None, image: discord.Attachment = None):
    if not _can_wish(inter.user):
        return await fail(inter, "Only staff (Manage Messages) can post birthday wishes.")
    if member.bot:
        return await fail(inter, "Bots don't have birthdays 🙂")
    b = gcfg(inter.guild.id)["bday"]
    target = channel or inter.guild.get_channel(b.get("channel") or 0) or inter.channel
    perms = target.permissions_for(inter.guild.me)
    if not (perms.send_messages and perms.attach_files):
        return await fail(inter, f"I need Send Messages + Attach Files in {target.mention}.")
    if image is not None and (not (image.content_type or "").startswith("image/") or image.size > 10_000_000):
        return await fail(inter, "The picture must be an image (PNG / JPG / GIF) under 10 MB.")
    await inter.response.defer(ephemeral=True, thinking=True)
    pic = None
    if image is not None:
        ext = (image.filename.rsplit(".", 1)[-1] or "png").lower()[:4]
        pic = (await image.read(), f"birthday.{ext}")
    try:
        msg = await send_bday_wish(inter.guild, target, member, (message or "").strip() or None, inter.user, pic)
    except Exception as exc:
        return await inter.followup.send(embed=ui.error_card(f"Couldn't post the wish: {exc}"), ephemeral=True)
    await inter.followup.send(embed=card("cz_ok", "🎂", "Birthday Wish Posted", [msg.jump_url], inter.user, ui.GREEN,
                                         "CHILL ZONE  •  Birthdays"), ephemeral=True)


@birthday_g.command(name="banner", description="Staff: set the birthday banner background (or reset it)")
@app_commands.describe(image="A wide picture (PNG / JPG), 1200x480 looks best", reset="Go back to the neon background")
async def birthday_banner(inter: discord.Interaction, image: discord.Attachment = None, reset: bool = False):
    p = inter.user.guild_permissions
    if not (inter.user.id == inter.guild.owner_id or p.manage_guild or p.administrator):
        return await fail(inter, "You need Manage Server to change the banner.")
    path = bday_bg_path(inter.guild.id)
    if reset:
        try:
            os.remove(path)
        except OSError:
            pass
    elif image is not None:
        if not (image.content_type or "").startswith("image/") or image.size > 8_000_000:
            return await fail(inter, "Send a picture (PNG / JPG) under 8 MB.")
        await inter.response.defer(ephemeral=True, thinking=True)
        try:
            from PIL import Image
            pic = Image.open(io.BytesIO(await image.read())).convert("RGB")
            pic.thumbnail((2400, 2400))
            os.makedirs(BDAY_DIR, exist_ok=True)
            pic.save(path, "PNG")
        except Exception as exc:
            return await inter.followup.send(embed=ui.error_card(f"That picture didn't work: {exc}"), ephemeral=True)
    if not inter.response.is_done():
        await inter.response.defer(ephemeral=True, thinking=True)
    try:
        avatar = await inter.user.display_avatar.replace(size=512, static_format="png").read()
    except Exception:
        avatar = b""
    png = await asyncio.to_thread(render_bday_banner, inter.user.display_name, avatar, inter.guild.name, path)
    state = "Neon background" if not os.path.exists(path) else "Your picture"
    await inter.followup.send(content=f"-# {ui.icon('cz_ok', '✅')}  Banner: **{state}**  ·  preview with your name",
                              file=discord.File(io.BytesIO(png), "preview.png"), ephemeral=True)


# =============================================================== COUNTING ====
NUMBER_RE = re.compile(r"^\s*(\d{1,9})\b")


async def on_count(message):
    if message.guild is None or message.author.bot:
        return
    c = gcfg(message.guild.id)["count"]
    if not c["on"] or message.channel.id != c.get("channel"):
        return
    m = NUMBER_RE.match(message.content or "")
    if not m:
        return
    n = int(m.group(1))
    if message.author.id == c.get("last"):
        reason = "you can't count twice in a row"
    elif n != c["now"] + 1:
        reason = f"the next number was **{c['now'] + 1}**"
    else:
        c["now"], c["last"] = n, message.author.id
        c["best"] = max(c["best"], n)
        _save()
        try:
            await message.add_reaction("🎉" if n % 100 == 0 else "✅")
        except discord.HTTPException:
            pass
        return
    ruined_at = c["now"]
    c["now"], c["last"] = 0, None
    _save()
    try:
        await message.add_reaction("❌")
        e = discord.Embed(description=f"{ui.icon('cz_error', '❌')}  **{ui.fancy('Count Ruined')}**\n"
                                      f"{message.author.mention} broke it at **{ruined_at}**: {reason}\n\n"
                                      f"Start again from **1**  ·  best so far **{c['best']}**", color=ui.RED)
        await message.channel.send(embed=footer(e, "Counting"), allowed_mentions=NO_PINGS)
    except discord.HTTPException:
        pass


# ============================================================= DAILY POST ====
async def load_kurals():
    global _kurals
    if _kurals:
        return _kurals
    try:
        with open(KURAL_FILE, encoding="utf-8") as f:
            _kurals = json.load(f).get("kural", [])
    except (OSError, ValueError):
        _kurals = []
    if not _kurals:
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
                async with session.get(KURAL_URL) as resp:
                    raw = await resp.read()
            loaded = json.loads(raw.decode("utf-8"))
            _kurals = loaded.get("kural", [])
            with open(KURAL_FILE, "w", encoding="utf-8") as f:
                json.dump({"kural": _kurals}, f, ensure_ascii=False)
        except Exception as exc:
            print(f"[engage] couldn't download Thirukkural: {exc}")
            _kurals = []
    return _kurals


async def daily_embed(guild, kind):
    d = gcfg(guild.id)["daily"]
    if kind == "kural":
        kurals = await load_kurals()
        if kurals:
            d["kural"] = d["kural"] % len(kurals) + 1
            k = next((x for x in kurals if int(x.get("Number", 0)) == d["kural"]), kurals[d["kural"] - 1])
            lines = [f"{ui.icon('cz_scroll', '📜')}  **{ui.fancy('Thirukkural')}**  ·  `#{k.get('Number')}`", "",
                     f"> **{k.get('Line1', '')}**", f"> **{k.get('Line2', '')}**"]
            if k.get("couplet"):
                lines += ["", f"-# {str(k['couplet']).replace(chr(10), ' ')[:400]}"]
            e = discord.Embed(description="\n".join(lines), color=discord.Colour.from_rgb(255, 170, 40))
            return footer(e, "Daily Thirukkural")
        kind = "qotd"                                          # no internet for the kurals: ask a question instead
    d["q"] = d["q"] % len(QUESTIONS) + 1
    q = QUESTIONS[d["q"] - 1]
    e = discord.Embed(description=f"{ui.icon('cz_bio', '💬')}  **{ui.fancy('Question of the Day')}**\n\n### {q}\n"
                                  f"-# Answer below 👇", color=ui.BLUE)
    return footer(e, "Question of the Day")


async def daily_post(guild, force=False):
    d = gcfg(guild.id)["daily"]
    channel = guild.get_channel(d.get("channel") or 0)
    if channel is None:
        return False
    now = local_now(d["tz"])
    mode = d["mode"]
    kind = ("kural" if now.toordinal() % 2 == 0 else "qotd") if mode == "both" else mode
    try:
        await channel.send(embed=await daily_embed(guild, kind))
    except discord.HTTPException as exc:
        print(f"[engage] daily post failed in {guild.name}: {exc}")
        return False
    if not force:
        d["last"] = now.strftime("%Y-%m-%d")
    _save()
    return True


async def engage_loop():
    await _bot.wait_until_ready()
    while not _bot.is_closed():
        for guild in list(_bot.guilds):
            try:
                await birthday_tick(guild)
                d = gcfg(guild.id)["daily"]
                if d["on"] and d.get("channel"):
                    now = local_now(d["tz"])
                    if now.hour == int(d["hour"]) and d.get("last") != now.strftime("%Y-%m-%d"):
                        await daily_post(guild)
            except Exception as exc:
                print(f"[engage] loop error ({guild.name}): {exc}")
        await asyncio.sleep(60)


# ============================================================ CONFESSIONS ====
class ConfessModal(discord.ui.Modal):
    def __init__(self):
        super().__init__(title="Anonymous confession", timeout=600)
        self.box = discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=1500,
                                        placeholder="Nobody sees your name here")
        self.add_item(discord.ui.Label(text="Your confession",
                                       description="Be kind  ·  the staff can see who sent it if there's a problem",
                                       component=self.box))

    async def on_submit(self, inter):
        cf = gcfg(inter.guild.id)["confess"]
        channel = inter.guild.get_channel(cf.get("channel") or 0)
        if not cf["on"] or channel is None:
            return await fail(inter, "Confessions are turned off right now.")
        text = self.box.value.strip()
        cf["count"] += 1
        num = cf["count"]
        e = discord.Embed(description=f"{ui.icon('cz_bio', '🤫')}  **{ui.fancy(f'Confession #{num}')}**\n\n{text}",
                          color=discord.Colour.from_rgb(150, 110, 255))
        try:
            msg = await channel.send(embed=footer(e, "Confessions  ·  anonymous"), view=ConfessButton(),
                                     allowed_mentions=NO_PINGS)
        except discord.HTTPException as exc:
            cf["count"] -= 1
            return await fail(inter, f"I couldn't post it: {exc}")
        _save()
        log = inter.guild.get_channel(cf.get("log") or 0)
        if log is not None:
            try:
                await log.send(embed=footer(discord.Embed(description=
                    f"{ui.icon('cz_bio', '🤫')}  **Confession #{num}**  ·  {msg.jump_url}\n"
                    f"{ui.icon('cz_user', '👤')}  Sent by  ›  {inter.user.mention}  `{inter.user.id}`\n>>> {text[:900]}",
                    color=ui.BLUE), "Confession log  ·  staff only"), allowed_mentions=NO_PINGS)
            except discord.HTTPException:
                pass
        await inter.response.send_message(embed=card("cz_ok", "🤫", "Confession Posted", [
            f"{ui.icon('cz_ok', '✅')}  {msg.jump_url}", "-# Your name isn't shown"], inter.user, ui.GREEN,
            "CHILL ZONE  •  Confessions"), ephemeral=True)


class ConfessButton(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Confess", style=discord.ButtonStyle.secondary, emoji="🤫", custom_id="cz:cf:new")
    async def new(self, inter, button):
        cf = gcfg(inter.guild.id)["confess"]
        if not cf["on"] or not inter.guild.get_channel(cf.get("channel") or 0):
            return await fail(inter, "Confessions are turned off right now.")
        await inter.response.send_modal(ConfessModal())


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


PAGES = {   # key -> icon, fallback, name, subtitle
    "suggest": ("cz_spark", "💡", "Suggestions", "Members suggest ideas, everyone votes, staff decide"),
    "star": ("cz_crown", "⭐", "Starboard", "The best messages, picked by stars"),
    "bday": ("cz_boost", "🎂", "Birthdays", "A wish and a birthday role on their day"),
    "count": ("cz_gauge", "🔢", "Counting", "Count up together, one wrong number starts again"),
    "daily": ("cz_scroll", "📜", "Daily Post", "A Thirukkural or a question every day"),
    "confess": ("cz_bio", "🤫", "Confessions", "Members post without their name"),
}
DAILY_MODES = [("kural", "Thirukkural", "One kural a day, in order 1 → 1330", "📜"),
               ("qotd", "Question of the day", "A fun question people answer", "💬"),
               ("both", "Both, one each day", "Thirukkural and question take turns", "🔁")]


class NumbersModal(discord.ui.Modal):
    """Small settings popup: fields = [(key, label, hint, value, low, high, is_float)]."""
    def __init__(self, panel, part, title, fields):
        super().__init__(title=title, timeout=600)
        self.panel, self.part, self.fields, self.boxes = panel, part, fields, []
        for key, label, hint, value, low, high, flt in fields:
            box = discord.ui.TextInput(default=str(value), max_length=6)
            self.boxes.append(box)
            self.add_item(discord.ui.Label(text=label, description=hint, component=box))

    async def on_submit(self, inter):
        sub = gcfg(inter.guild.id)[self.part]
        try:
            for (key, label, hint, value, low, high, flt), box in zip(self.fields, self.boxes):
                raw = str(box.value).strip().replace("+", "")
                if flt:
                    try:
                        v = float(raw)
                    except ValueError:
                        raise ValueError(f"{label} must be a number")
                else:
                    v = ui.parse_int(raw, low, high, label)
                if flt and not low <= v <= high:
                    raise ValueError(f"{label} must be between {low} and {high}")
                sub[key] = v
        except ValueError as exc:
            return await fail(inter, str(exc) if str(exc) else "Please type a number.")
        _save()
        await self.panel.redraw(inter)


class TextModal(discord.ui.Modal):
    def __init__(self, panel, part, key, title, label, hint, max_length=1000, extra=None):
        super().__init__(title=title, timeout=600)
        self.panel, self.part, self.key, self.extra = panel, part, key, extra
        self.box = discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=max_length,
                                        default=gcfg(panel.guild.id)[part][key])
        self.add_item(discord.ui.Label(text=label, description=hint, component=self.box))
        if extra:
            ekey, elabel, ehint = extra
            self.ebox = discord.ui.TextInput(max_length=6, default=str(gcfg(panel.guild.id)[part][ekey]))
            self.add_item(discord.ui.Label(text=elabel, description=ehint, component=self.ebox))

    async def on_submit(self, inter):
        sub = gcfg(inter.guild.id)[self.part]
        if self.extra:
            try:
                tz = float(str(self.ebox.value).strip().replace("+", ""))
                if not -12 <= tz <= 14:
                    raise ValueError
            except ValueError:
                return await fail(inter, "Time zone must be a number from -12 to 14 (India = 5.5).")
            sub[self.extra[0]] = tz
        sub[self.key] = self.box.value.strip() or DEFAULTS[self.part][self.key]
        _save()
        await self.panel.redraw(inter)


class StarModal(discord.ui.Modal):
    def __init__(self, panel, st):
        super().__init__(title="Starboard", timeout=600)
        self.panel = panel
        self.need = discord.ui.TextInput(default=str(st["need"]), max_length=3)
        self.emoji = discord.ui.TextInput(default=st["emoji"], max_length=60)
        self.add_item(discord.ui.Label(text="Stars needed", description="1 to 100", component=self.need))
        self.add_item(discord.ui.Label(text="Emoji", description="⭐ or any emoji people react with", component=self.emoji))

    async def on_submit(self, inter):
        try:
            need = ui.parse_int(self.need.value, 1, 100, "Stars needed")
        except ValueError as exc:
            return await fail(inter, str(exc))
        st = gcfg(inter.guild.id)["star"]
        st["need"], st["emoji"] = need, (self.emoji.value.strip() or "⭐")
        _save()
        await self.panel.redraw(inter)


class EngagePanel(discord.ui.LayoutView):
    def __init__(self, guild):
        super().__init__(timeout=900)
        self.guild, self.page, self.message = guild, "home", None
        self.build()

    def button(self, label, style, callback, emoji=None, disabled=False):
        b = discord.ui.Button(label=label, style=style, emoji=emoji, disabled=disabled)
        b.callback = callback
        return b

    def toggle(self, on, callback):
        return self.button("ON" if on else "OFF", discord.ButtonStyle.success if on else discord.ButtonStyle.secondary,
                           callback, ui.emoji("cz_on" if on else "cz_off", "🟢" if on else "🔴"))

    def header(self, key):
        e, f, name, sub = PAGES[key]
        on = gcfg(self.guild.id)[key]["on"]
        return discord.ui.Section(T(f"## {ui.icon(e, f)}  {ui.fancy(name.upper())}\n-# {ui.tiny(sub)}"),
                                  accessory=self.toggle(on, self.flip(key)))

    def channel_pick(self, part, key, placeholder):
        current = gcfg(self.guild.id)[part].get(key)
        sel = discord.ui.ChannelSelect(placeholder=placeholder, min_values=0, max_values=1,
                                       channel_types=[discord.ChannelType.text, discord.ChannelType.news],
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
            box.add_item(T(f"## {ui.icon('cza_spark', '🎉')}  {ui.fancy('ENGAGE')}\n"
                           f"-# {ui.tiny('fun features that keep')} {self.guild.name} {ui.tiny('active')}"))
            box.add_item(gap(True))
            status = {
                "suggest": f"{onoff(g['suggest']['on'])}  ·  `{g['suggest']['count']}` posted",
                "star": f"{onoff(g['star']['on'])}  ·  {g['star']['emoji']} `{g['star']['need']}` needed",
                "bday": f"{onoff(g['bday']['on'])}  ·  `{len(g['bday']['users'])}` saved",
                "count": f"{onoff(g['count']['on'])}  ·  now `{g['count']['now']}`  ·  best `{g['count']['best']}`",
                "daily": f"{onoff(g['daily']['on'])}  ·  `{g['daily']['hour']:02d}:00`  "
                         f"{next(m[1] for m in DAILY_MODES if m[0] == g['daily']['mode'])}",
                "confess": f"{onoff(g['confess']['on'])}  ·  `{g['confess']['count']}` posted",
            }
            for i, (key, (e, f, name, sub)) in enumerate(PAGES.items()):
                if i:
                    box.add_item(space())
                box.add_item(discord.ui.Section(T(item(e, f, name, status[key])),
                    accessory=self.button("Manage", discord.ButtonStyle.secondary, self.opener(key),
                                          ui.emoji("cz_gear", "⚙️"))))
            box.add_item(gap(True))
            box.add_item(T("-# Members use `/birthday set`  ·  Suggest and Confess are buttons you post below"))
            self.add_item(box)
            return self

        box.add_item(self.header(p))
        box.add_item(gap(True))

        if p == "suggest":
            s = g["suggest"]
            box.add_item(T(item("cz_hash", "#️⃣", "Suggestion channel", "-# Ideas are posted here with 👍 👎")))
            box.add_item(self.channel_pick("suggest", "channel", "Pick the suggestion channel…"))
            box.add_item(T(f"-# `{s['count']}` suggestions so far  ·  staff = Manage Messages"))
            nav.append(self.button("Post Suggest button", discord.ButtonStyle.primary, self.post_suggest,
                                   ui.emoji("cz_spark", "💡")))

        elif p == "star":
            st = g["star"]
            box.add_item(T(item("cz_hash", "#️⃣", "Starboard channel", "-# Starred messages are copied here")))
            box.add_item(self.channel_pick("star", "channel", "Pick the starboard channel…"))
            box.add_item(discord.ui.Section(T(item("cz_gauge", "⭐", "Rule",
                f"-# {st['emoji']} reacted by **{st['need']}** people")),
                accessory=self.button("Edit", discord.ButtonStyle.secondary, self.star_edit, ui.emoji("cz_pencil", "✏️"))))

        elif p == "bday":
            b = g["bday"]
            role = self.guild.get_role(b.get("role") or 0)
            box.add_item(T(item("cz_hash", "#️⃣", "Wish channel", "-# The birthday wish is posted here")))
            box.add_item(self.channel_pick("bday", "channel", "Pick the wish channel…"))
            box.add_item(T(item("cz_crown", "🎁", "Birthday role", "-# Given for the day  ·  optional")))
            rs = discord.ui.RoleSelect(placeholder="Pick a birthday role (empty = none)…", min_values=0, max_values=1,
                                       default_values=[discord.Object(id=role.id)] if role else [])
            rs.callback = self.bday_role
            box.add_item(discord.ui.ActionRow(rs))
            box.add_item(discord.ui.Section(T(item("cz_pencil", "✏️", "Message",
                f"-# {b['text'][:90]}  ·  {tz_text(b['tz'])}")),
                accessory=self.button("Edit", discord.ButtonStyle.secondary, self.bday_text, ui.emoji("cz_pencil", "✏️"))))
            box.add_item(T(f"-# `{len(b['users'])}` birthdays saved  ·  members use `/birthday set`"))

        elif p == "count":
            c = g["count"]
            box.add_item(T(item("cz_hash", "#️⃣", "Counting channel", "-# Make a channel just for this")))
            box.add_item(self.channel_pick("count", "channel", "Pick the counting channel…"))
            box.add_item(T(f"{ui.icon('cz_gauge', '🔢')}  Now  ›  **`{c['now']}`**   ·   "
                           f"{ui.icon('cz_crown', '🏆')}  Best  ›  **`{c['best']}`**\n"
                           "-# Same person can't count twice in a row  ·  text messages are ignored"))
            nav.append(self.button("Reset count", discord.ButtonStyle.danger, self.count_reset, ui.emoji("cz_reset", "🔄")))

        elif p == "daily":
            d = g["daily"]
            box.add_item(T(item("cz_hash", "#️⃣", "Channel", "-# The daily post goes here")))
            box.add_item(self.channel_pick("daily", "channel", "Pick the channel…"))
            mode = discord.ui.Select(placeholder="What to post…", options=[
                discord.SelectOption(label=label, value=value, description=sub, emoji=emo, default=value == d["mode"])
                for value, label, sub, emo in DAILY_MODES])
            mode.callback = self.daily_mode
            box.add_item(discord.ui.ActionRow(mode))
            box.add_item(discord.ui.Section(T(item("cz_timer", "🕒", "Time",
                f"-# Every day at `{d['hour']:02d}:00`  {tz_text(d['tz'])}  ·  next kural `#{d['kural'] % 1330 + 1}`")),
                accessory=self.button("Edit", discord.ButtonStyle.secondary, self.daily_time, ui.emoji("cz_pencil", "✏️"))))
            nav.append(self.button("Post one now", discord.ButtonStyle.primary, self.daily_now, ui.emoji("cz_mail", "📨")))

        elif p == "confess":
            box.add_item(T(item("cz_hash", "#️⃣", "Confession channel", "-# Confessions are posted here")))
            box.add_item(self.channel_pick("confess", "channel", "Pick the confession channel…"))
            box.add_item(T(item("cz_shield", "🛡️", "Staff log", "-# Who sent each confession  ·  keep it private")))
            box.add_item(self.channel_pick("confess", "log", "Pick a staff-only log channel…"))
            nav.append(self.button("Post Confess button", discord.ButtonStyle.primary, self.post_confess,
                                   ui.emoji("cz_bio", "🤫")))

        box.add_item(gap(True))
        box.add_item(discord.ui.ActionRow(*nav))
        self.add_item(box)
        return self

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

    def flip(self, part):
        async def callback(inter):
            sub = gcfg(inter.guild.id)[part]
            sub["on"] = not sub["on"]
            _save()
            await self.redraw(inter)
        return callback

    def setter(self, part, key):
        async def callback(inter):
            values = inter.data.get("values", [])
            gcfg(inter.guild.id)[part][key] = int(values[0]) if values else None
            _save()
            await self.redraw(inter)
        return callback

    # ---------- actions
    async def post_suggest(self, inter):
        s = gcfg(inter.guild.id)["suggest"]
        channel = inter.guild.get_channel(s.get("channel") or 0)
        if channel is None:
            return await fail(inter, "Pick the suggestion channel first.")
        e = discord.Embed(description=f"{ui.icon('cz_spark', '💡')}  **{ui.fancy('Got an idea?')}**\n"
                                      "Press **Suggest** and tell us. Everyone can vote with 👍 / 👎.",
                          color=ui.BLUE)
        try:
            await channel.send(embed=footer(e, "Suggestions"), view=SuggestButton())
        except discord.HTTPException as exc:
            return await fail(inter, f"I can't post in {channel.mention}: {exc}")
        await inter.response.send_message(embed=card("cz_ok", "✅", "Suggest Button Posted", [channel.mention],
                                                     inter.user, ui.GREEN), ephemeral=True)

    async def post_confess(self, inter):
        cf = gcfg(inter.guild.id)["confess"]
        channel = inter.guild.get_channel(cf.get("channel") or 0)
        if channel is None:
            return await fail(inter, "Pick the confession channel first.")
        e = discord.Embed(description=f"{ui.icon('cz_bio', '🤫')}  **{ui.fancy('Confessions')}**\n"
                                      "Press **Confess** to post something without your name.\n-# Be kind",
                          color=discord.Colour.from_rgb(150, 110, 255))
        try:
            await channel.send(embed=footer(e, "Confessions"), view=ConfessButton())
        except discord.HTTPException as exc:
            return await fail(inter, f"I can't post in {channel.mention}: {exc}")
        await inter.response.send_message(embed=card("cz_ok", "✅", "Confess Button Posted", [channel.mention],
                                                     inter.user, ui.GREEN), ephemeral=True)

    async def star_edit(self, inter):
        await inter.response.send_modal(StarModal(self, gcfg(inter.guild.id)["star"]))

    async def bday_role(self, inter):
        values = inter.data.get("values", [])
        role = inter.guild.get_role(int(values[0])) if values else None
        if role is not None and not safe_role(inter.guild, role):
            return await fail(inter, "That role can't be the birthday role: it must be below my role and have no mod powers.")
        gcfg(inter.guild.id)["bday"]["role"] = role.id if role else None
        _save()
        await self.redraw(inter)

    async def bday_text(self, inter):
        await inter.response.send_modal(TextModal(self, "bday", "text", "Birthday message", "Message",
                                                  "Tags: {user} {name} {server}", 600,
                                                  ("tz", "Time zone (UTC offset)", "India = 5.5")))

    async def count_reset(self, inter):
        c = gcfg(inter.guild.id)["count"]
        c["now"], c["last"] = 0, None
        _save()
        await self.redraw(inter)

    async def daily_mode(self, inter):
        gcfg(inter.guild.id)["daily"]["mode"] = inter.data.get("values", ["kural"])[0]
        _save()
        await self.redraw(inter)

    async def daily_time(self, inter):
        d = gcfg(inter.guild.id)["daily"]
        await inter.response.send_modal(NumbersModal(self, "daily", "Daily post time", [
            ("hour", "Hour (0-23)", "8 = 8 in the morning", d["hour"], 0, 23, False),
            ("tz", "Time zone (UTC offset)", "India = 5.5", d["tz"], -12, 14, True)]))

    async def daily_now(self, inter):
        d = gcfg(inter.guild.id)["daily"]
        channel = inter.guild.get_channel(d.get("channel") or 0)
        if channel is None:
            return await fail(inter, "Pick the channel first.")
        await inter.response.defer(ephemeral=True)
        ok = await daily_post(inter.guild, force=True)
        await inter.followup.send(embed=card("cz_mail", "📨", "Posted" if ok else "Couldn't Post", [channel.mention],
                                             inter.user, ui.GREEN if ok else ui.RED), ephemeral=True)
        await self.redraw(inter)


@app_commands.command(name="engage", description="Suggestions, starboard, birthdays, counting, daily kural, confessions")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def engage_cmd(inter: discord.Interaction):
    if ui.config_locked(inter):
        return await inter.response.send_message(embed=ui.error_card(ui.LOCKED_TEXT), ephemeral=True)
    if not can_admin(inter.user):
        return await fail(inter, "You need Manage Server to use this.")
    panel = EngagePanel(inter.guild)
    await inter.response.send_message(view=panel, allowed_mentions=NO_PINGS)
    panel.message = await inter.original_response()


def setup_engage(bot):
    global _bot
    if getattr(bot, "_chill_engage", False):
        return
    bot._chill_engage = True
    _bot = bot
    ui.bind(bot)
    _load()
    bot.tree.add_command(engage_cmd)
    bot.tree.add_command(birthday_g)
    bot.add_dynamic_items(SuggestDecide)
    bot.add_listener(on_star, "on_raw_reaction_add")
    bot.add_listener(on_star, "on_raw_reaction_remove")
    bot.add_listener(on_count, "on_message")
    started = {"done": False}

    async def ready():
        if not started["done"]:
            started["done"] = True
            bot.add_view(SuggestButton())
            bot.add_view(ConfessButton())
            asyncio.create_task(engage_loop())
    bot.add_listener(ready, "on_ready")
    print("🎉 CHILL ZONE Engage loaded.")
