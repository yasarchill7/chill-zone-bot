"""CHILL ZONE Levels: XP for chatting and for time in voice, neon rank cards, role rewards.

bot.py loads it with:
    import levels
    levels.setup_levels(bot)

  /rank [member]       -> neon rank card (picture)
  /level leaderboard   -> top members by XP
  /level setup         -> ON/OFF, level-up message + channel, role rewards, no-XP channels, reset
XP: 15-25 per message (once a minute), 10 per minute in voice (with at least one other person,
not deafened). Level n -> n+1 needs 5n² + 50n + 100 XP. Saved in levels.json.
"""
import asyncio
import json
import math
import os
import random
import time
from io import BytesIO
from typing import Optional

import discord
from discord import app_commands

import cz_ui as ui

DATA_FILE = "levels.json"
NO_PINGS = discord.AllowedMentions.none()
MSG_XP = (15, 25)
MSG_COOLDOWN = 60
VOICE_XP = 10
DANGER = ("administrator", "manage_guild", "manage_roles", "manage_channels", "ban_members", "kick_members",
          "manage_webhooks", "manage_messages", "moderate_members", "mention_everyone")

_bot = None
data = {}             # guild id -> {"settings": {...}, "users": {uid: {"xp", "msgs", "vc"}}}
_last_msg = {}        # (guild, user) -> time of the last message that gave XP
_dirty = {"v": False}


# ------------------------------------------------------------------ storage --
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
            json.dump(data, f)
        os.replace(tmp, DATA_FILE)
        _dirty["v"] = False
    except OSError as exc:
        print(f"[levels] couldn't save: {exc}")


def gdata(guild_id):
    g = data.setdefault(str(guild_id), {})
    s = g.setdefault("settings", {})
    s.setdefault("enabled", False)
    s.setdefault("announce", True)
    s.setdefault("channel", None)          # None = the channel they leveled up in
    s.setdefault("text", "{user} just reached **level {level}**! 🎉")
    s.setdefault("rewards", {})            # "level" -> role id
    s.setdefault("no_xp", [])              # channel ids
    s.setdefault("voice_xp", True)
    g.setdefault("users", {})
    return g


def user(guild_id, user_id):
    return gdata(guild_id)["users"].setdefault(str(user_id), {"xp": 0, "msgs": 0, "vc": 0})


# -------------------------------------------------------------------- math ---
def need(level):
    """XP to go from `level` to `level + 1`."""
    return 5 * level * level + 50 * level + 100


def level_of(xp):
    """(level, xp into this level, xp this level needs)."""
    level = 0
    while xp >= need(level):
        xp -= need(level)
        level += 1
    return level, xp, need(level)


def rank_of(guild_id, user_id):
    users = gdata(guild_id)["users"]
    ordered = sorted(users.items(), key=lambda kv: kv[1].get("xp", 0), reverse=True)
    for i, (uid, _) in enumerate(ordered, 1):
        if uid == str(user_id):
            return i, len(ordered)
    return len(ordered) + 1, len(ordered)


def hours(minutes):
    minutes = int(minutes)
    return f"{minutes // 60}h {minutes % 60}m" if minutes >= 60 else f"{minutes}m"


# --------------------------------------------------------------- giving XP ---
async def add_xp(member, amount, channel=None):
    g = gdata(member.guild.id)
    if not g["settings"]["enabled"] or member.bot:
        return
    u = user(member.guild.id, member.id)
    before = level_of(u["xp"])[0]
    u["xp"] += amount
    _dirty["v"] = True
    after = level_of(u["xp"])[0]
    if after > before:
        await level_up(member, after, channel)


async def level_up(member, level, channel):
    s = gdata(member.guild.id)["settings"]
    given = []
    for lvl, rid in sorted(s["rewards"].items(), key=lambda kv: int(kv[0])):
        if int(lvl) <= level:
            role = member.guild.get_role(rid)
            if role is not None and role not in member.roles and reward_ok(member.guild, role):
                try:
                    await member.add_roles(role, reason=f"Level {lvl} reward")
                    given.append(role)
                except discord.HTTPException:
                    pass
    if not s.get("announce", True):
        return
    target = member.guild.get_channel(s.get("channel") or 0) or channel or member.guild.system_channel
    if target is None:
        return
    text = s["text"].replace("{user}", member.mention).replace("{level}", str(level)) \
                    .replace("{name}", member.display_name).replace("{server}", member.guild.name)
    lines = [f"{ui.icon('cz_spark', '✨')}  **{ui.fancy(f'Level {level}')}**", text[:1500]]
    if given:
        lines.append(f"{ui.icon('cz_crown', '🎁')}  Reward  ›  " + " ".join(r.mention for r in given))
    e = discord.Embed(description="\n".join(lines), color=ui.BLUE)
    e.set_thumbnail(url=member.display_avatar.url)
    try:
        await target.send(embed=ui.footer(e, "CHILL ZONE  •  Levels"),
                          allowed_mentions=discord.AllowedMentions(users=[member]))
    except (discord.Forbidden, discord.HTTPException):
        pass


def reward_ok(guild, role):
    return (role is not None and not role.managed and not role.is_default() and guild.me is not None
            and role < guild.me.top_role and not any(getattr(role.permissions, p, False) for p in DANGER))


async def on_message(message):
    if message.guild is None or message.author.bot or not isinstance(message.author, discord.Member):
        return
    g = gdata(message.guild.id)
    if not g["settings"]["enabled"] or message.channel.id in g["settings"]["no_xp"]:
        return
    key = (message.guild.id, message.author.id)
    now = time.time()
    u = user(message.guild.id, message.author.id)
    u["msgs"] = u.get("msgs", 0) + 1
    _dirty["v"] = True
    if now - _last_msg.get(key, 0) < MSG_COOLDOWN:
        return
    _last_msg[key] = now
    await add_xp(message.author, random.randint(*MSG_XP), message.channel)


async def voice_loop():
    await _bot.wait_until_ready()
    while not _bot.is_closed():
        await asyncio.sleep(60)
        try:
            for guild in _bot.guilds:
                s = gdata(guild.id)["settings"]
                if not s["enabled"] or not s.get("voice_xp", True):
                    continue
                for vc in guild.voice_channels + guild.stage_channels:
                    if vc == guild.afk_channel:
                        continue
                    humans = [m for m in vc.members if not m.bot]
                    if len(humans) < 2:
                        continue
                    for m in humans:
                        if m.voice and (m.voice.self_deaf or m.voice.deaf):
                            continue
                        u = user(guild.id, m.id)
                        u["vc"] = u.get("vc", 0) + 1
                        await add_xp(m, VOICE_XP)
            if _dirty["v"]:
                await asyncio.to_thread(_save)
        except Exception as exc:
            print(f"[levels] voice loop error: {exc}")


# --------------------------------------------------------------- rank card ---
def render_rank(avatar_bytes, name, level, rank, total, xp_in, xp_need, total_xp, msgs, vc_minutes):
    from PIL import Image, ImageDraw, ImageFilter
    import player_card as pc
    W, H, S = 900, 270, 2
    img = Image.new("RGBA", (W * S, H * S), (0, 0, 0, 0))
    bg = Image.new("RGB", (1, H * S))
    for y in range(H * S):
        t = y / (H * S - 1)
        bg.putpixel((0, y), tuple(int(a + (b - a) * t) for a, b in zip((10, 16, 38), (5, 8, 20))))
    bg = bg.resize((W * S, H * S)).convert("RGBA")
    mask = Image.new("L", (W * S, H * S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, W * S - 1, H * S - 1], radius=28 * S, fill=255)
    img.paste(bg, (0, 0), mask)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([2, 2, W * S - 3, H * S - 3], radius=28 * S, outline=pc.NEON + (230,), width=3 * S)

    # avatar with a glowing ring
    size, ax, ay = 190 * S, 40 * S, 40 * S
    try:
        av = Image.open(BytesIO(avatar_bytes)).convert("RGBA").resize((size, size))
    except Exception:
        av = Image.new("RGBA", (size, size), (40, 60, 110, 255))
    circle = Image.new("L", (size, size), 0)
    ImageDraw.Draw(circle).ellipse([0, 0, size - 1, size - 1], fill=255)
    glow = Image.new("RGBA", (W * S, H * S), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse([ax - 10 * S, ay - 10 * S, ax + size + 10 * S, ay + size + 10 * S],
                                 outline=pc.CYAN + (255,), width=6 * S)
    img.alpha_composite(glow.filter(ImageFilter.GaussianBlur(8 * S)))
    img.paste(av, (ax, ay), circle)
    d.ellipse([ax - 4 * S, ay - 4 * S, ax + size + 4 * S, ay + size + 4 * S], outline=pc.NEON + (255,), width=4 * S)

    x0, right = 270 * S, (W - 40) * S
    pc.draw_text(d, (x0, 40 * S), pc.fit(d, name, 40 * S, True, 330 * S), 40 * S, True, pc.WHITE)
    lv = f"LEVEL {level}"
    pc.draw_text(d, (right - pc.text_w(d, lv, 44 * S, True), 34 * S), lv, 44 * S, True, pc.CYAN)
    rk = f"RANK #{rank}"
    pc.draw_text(d, (right - pc.text_w(d, rk, 24 * S, True), 92 * S), rk, 24 * S, True, pc.SOFT)
    pc.draw_text(d, (x0, 96 * S), f"{total_xp:,} XP total", 22 * S, False, pc.SOFT)

    by, bh = 150 * S, 30 * S
    d.rounded_rectangle([x0, by, right, by + bh], radius=bh // 2, fill=pc.TRACK_BG)
    frac = max(0.0, min(1.0, xp_in / xp_need if xp_need else 0))
    fill = int((right - x0) * frac)
    if fill > bh:
        strip = pc._gradient(fill, bh)
        m2 = Image.new("L", strip.size, 0)
        ImageDraw.Draw(m2).rounded_rectangle([0, 0, fill - 1, bh - 1], radius=bh // 2, fill=255)
        img.paste(strip, (x0, by), m2)
    prog = f"{xp_in:,} / {xp_need:,} XP"
    pc.draw_text(d, (right - pc.text_w(d, prog, 20 * S, True), by + bh + 10 * S), prog, 20 * S, True, pc.WHITE)
    pc.draw_text(d, (x0, by + bh + 10 * S), f"{msgs:,} messages  ·  {hours(vc_minutes)} in voice", 20 * S, False, pc.DIM)
    out = img.resize((W, H), Image.LANCZOS)
    buf = BytesIO()
    out.save(buf, "PNG")
    return buf.getvalue()


@app_commands.command(name="rank", description="Your level card (or someone else's)")
@app_commands.describe(member="Whose card to show")
@app_commands.guild_only()
async def rank_cmd(inter: discord.Interaction, member: Optional[discord.Member] = None):
    member = member or inter.user
    g = gdata(inter.guild.id)
    if not g["settings"]["enabled"]:
        return await inter.response.send_message(embed=ui.error_card(
            "Levels are off in this server. An admin can turn them on in `/level setup`."), ephemeral=True)
    if member.bot:
        return await inter.response.send_message(embed=ui.error_card("Bots don't earn XP."), ephemeral=True)
    await inter.response.defer()
    u = user(inter.guild.id, member.id)
    level, xp_in, xp_need = level_of(u["xp"])
    rank, total = rank_of(inter.guild.id, member.id)
    try:
        avatar = await member.display_avatar.replace(size=256, static_format="png").read()
    except discord.HTTPException:
        avatar = b""
    png = await asyncio.to_thread(render_rank, avatar, member.display_name, level, rank, total, xp_in, xp_need,
                                  u["xp"], u.get("msgs", 0), u.get("vc", 0))
    await inter.followup.send(file=discord.File(BytesIO(png), filename="rank.png"))


level_g = app_commands.Group(name="level", description="Levels: XP for chatting and voice", guild_only=True)


@level_g.command(name="leaderboard", description="Top members by XP")
async def level_board(inter: discord.Interaction):
    g = gdata(inter.guild.id)
    ranked = sorted(((int(uid), u) for uid, u in g["users"].items()
                     if u.get("xp", 0) > 0 and inter.guild.get_member(int(uid))),
                    key=lambda kv: kv[1]["xp"], reverse=True)[:10]
    medals = [ui.icon("cz_gold", "🥇"), ui.icon("cz_silver", "🥈"), ui.icon("cz_bronze", "🥉")]
    lines = []
    for i, (uid, u) in enumerate(ranked):
        lvl = level_of(u["xp"])[0]
        place = medals[i] if i < 3 else f"`{i + 1:>2}.`"
        lines.append(f"{place}  <@{uid}>  ›  **Level {lvl}**  ·  `{u['xp']:,} XP`")
    mine = rank_of(inter.guild.id, inter.user.id)[0]
    me = user(inter.guild.id, inter.user.id)
    body = [f"{ui.icon('cz_crown', '🏆')}  **{ui.fancy('Level Leaderboard')}**", f"-# {inter.guild.name}", "",
            *(lines or ["-# Nobody has XP yet  ·  start chatting!"]), "",
            f"{ui.icon('cz_user', '👤')}  **You**  ›  #{mine}  ·  Level {level_of(me['xp'])[0]}  ·  `{me['xp']:,} XP`"]
    if not g["settings"]["enabled"]:
        body.append("-# Levels are off  ·  `/level setup` turns them on")
    await inter.response.send_message(embed=ui.footer(discord.Embed(description="\n".join(body), color=ui.BLUE),
                                                      "CHILL ZONE  •  Levels"), allowed_mentions=NO_PINGS)


# --------------------------------------------------------------- setup panel --
def T(text):
    return discord.ui.TextDisplay(text)


def gap(big=False):
    return discord.ui.Separator(spacing=discord.SeparatorSpacing.large if big else discord.SeparatorSpacing.small)


def can_admin(member):
    p = getattr(member, "guild_permissions", None)
    return member.id == member.guild.owner_id or bool(p and (p.manage_guild or p.administrator))


class TextModal(discord.ui.Modal):
    def __init__(self, panel, s):
        super().__init__(title="Level-up message", timeout=600)
        self.panel = panel
        self.box = discord.ui.TextInput(style=discord.TextStyle.paragraph, default=s["text"], max_length=500)
        self.add_item(discord.ui.Label(text="Message", description="Tags: {user} {name} {level} {server}",
                                       component=self.box))

    async def on_submit(self, inter):
        gdata(inter.guild.id)["settings"]["text"] = self.box.value.strip() or "{user} just reached **level {level}**! 🎉"
        _save()
        await self.panel.redraw(inter)


class RewardModal(discord.ui.Modal):
    def __init__(self, panel, role):
        super().__init__(title=f"Reward: {role.name}"[:45], timeout=600)
        self.panel, self.role = panel, role
        self.box = discord.ui.TextInput(max_length=3, placeholder="5")
        self.add_item(discord.ui.Label(text="At which level?", description=f"{role.name} is given at this level",
                                       component=self.box))

    async def on_submit(self, inter):
        try:
            lvl = ui.parse_int(self.box.value, 1, 500, "Level")
        except ValueError as exc:
            return await inter.response.send_message(embed=ui.error_card(str(exc)), ephemeral=True)
        rewards = gdata(inter.guild.id)["settings"]["rewards"]
        for k in [k for k, v in rewards.items() if v == self.role.id]:
            rewards.pop(k)
        rewards[str(lvl)] = self.role.id
        _save()
        await self.panel.redraw(inter)


class ConfirmReset(discord.ui.View):
    def __init__(self, panel):
        super().__init__(timeout=60)
        self.panel = panel

    @discord.ui.button(label="Yes, reset everyone's XP", style=discord.ButtonStyle.danger)
    async def yes(self, inter, button):
        gdata(inter.guild.id)["users"] = {}
        _save()
        await inter.response.edit_message(embed=ui.done_card("cz_reset", "🔄", "XP Reset", [
            "-# Everyone starts again from level 0"], inter.user, ui.RED, "CHILL ZONE  •  Levels"), view=None)
        await self.panel.refresh()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def no(self, inter, button):
        await inter.response.edit_message(embed=ui.done_card("cz_info", "ℹ️", "Cancelled", ["Nothing changed."],
                                                             inter.user), view=None)


class SetupPanel(discord.ui.LayoutView):
    def __init__(self, guild):
        super().__init__(timeout=900)
        self.guild, self.message = guild, None
        self.build()

    def button(self, label, style, callback, emoji=None):
        b = discord.ui.Button(label=label, style=style, emoji=emoji)
        b.callback = callback
        return b

    def toggle(self, on, callback):
        return self.button("ON" if on else "OFF", discord.ButtonStyle.success if on else discord.ButtonStyle.secondary,
                           callback, ui.emoji("cz_on" if on else "cz_off", "🟢" if on else "🔴"))

    def build(self):
        self.clear_items()
        g = gdata(self.guild.id)
        s = g["settings"]
        box = discord.ui.Container(accent_colour=ui.BLUE)
        box.add_item(discord.ui.Section(
            T(f"## {ui.icon('cz_spark', '📈')}  {ui.fancy('LEVELS')}\n-# XP for chatting and voice"),
            accessory=self.toggle(s["enabled"], self.flipper("enabled"))))
        box.add_item(gap(True))
        box.add_item(T(f"{ui.icon('cz_people', '👥')}  **Members ranked**  ›  {len(g['users'])}\n"
                       f"{ui.icon('cz_bio', '💬')}  **Message XP**  ›  {MSG_XP[0]}–{MSG_XP[1]}  ·  once a minute\n"
                       f"{ui.icon('cz_headset', '🎧')}  **Voice XP**  ›  {VOICE_XP} a minute"))
        box.add_item(gap(True))
        box.add_item(discord.ui.Section(
            T(f"{ui.icon('cz_mail', '📣')}  **Level-up message**\n-# {s['text'][:120]}"),
            accessory=self.toggle(s.get("announce", True), self.flipper("announce"))))
        ch = discord.ui.ChannelSelect(placeholder="Level-up channel  ·  empty = same chat", min_values=0,
                                      max_values=1, channel_types=[discord.ChannelType.text],
                                      default_values=[discord.Object(id=s["channel"])] if s.get("channel") else [])
        ch.callback = self.setter("channel")
        box.add_item(discord.ui.ActionRow(ch))
        box.add_item(discord.ui.ActionRow(self.button("Edit message", discord.ButtonStyle.secondary, self.edit_text,
                                                      ui.emoji("cz_pencil", "✏️"))))
        box.add_item(gap(True))
        rewards = sorted(s["rewards"].items(), key=lambda kv: int(kv[0]))
        lines = [f"-# {ui.icon('cz_spark', '✨')}  Level {lvl}  ›  <@&{rid}>" for lvl, rid in rewards]
        box.add_item(T(f"{ui.icon('cz_crown', '🎁')}  **Role rewards**  ›  {len(rewards)}\n"
                       + ("\n".join(lines[:15]) if lines else "-# None yet  ·  pick a role below, then type the level")))
        add = discord.ui.RoleSelect(placeholder="Add a reward role…", min_values=1, max_values=1)
        add.callback = self.add_reward
        box.add_item(discord.ui.ActionRow(add))
        if rewards:
            rm = discord.ui.Select(placeholder="Remove a reward…", options=[
                discord.SelectOption(label=f"Level {lvl}  ·  {(self.guild.get_role(rid).name if self.guild.get_role(rid) else 'deleted role')}"[:100],
                                     value=str(lvl)) for lvl, rid in rewards[:25]])
            rm.callback = self.remove_reward
            box.add_item(discord.ui.ActionRow(rm))
        box.add_item(gap(True))
        box.add_item(discord.ui.Section(
            T(f"{ui.icon('cz_headset', '🎧')}  **Voice XP**\n-# Needs one other person  ·  not when deafened"),
            accessory=self.toggle(s.get("voice_xp", True), self.flipper("voice_xp"))))
        nox = discord.ui.ChannelSelect(placeholder="No-XP channels (spam, bots…)", min_values=0, max_values=25,
                                       channel_types=[discord.ChannelType.text],
                                       default_values=[discord.Object(id=c) for c in s["no_xp"][:25]])
        nox.callback = self.set_no_xp
        box.add_item(discord.ui.ActionRow(nox))
        box.add_item(gap())
        box.add_item(discord.ui.Section(T("-# `/rank` your card  ·  `/level leaderboard` top 10"),
                                        accessory=self.button("Reset XP", discord.ButtonStyle.danger, self.reset,
                                                              ui.emoji("cz_reset", "🔄"))))
        self.add_item(box)
        return self

    async def interaction_check(self, inter):
        if ui.config_locked(inter):
            await inter.response.send_message(embed=ui.error_card(ui.LOCKED_TEXT), ephemeral=True)
            return False
        if can_admin(inter.user):
            return True
        await inter.response.send_message(embed=ui.error_card("You need Manage Server to set up levels."), ephemeral=True)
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

    def flipper(self, key):
        async def callback(inter):
            s = gdata(inter.guild.id)["settings"]
            s[key] = not s.get(key, True)
            _save()
            await self.redraw(inter)
        return callback

    def setter(self, key):
        async def callback(inter):
            values = inter.data.get("values", [])
            gdata(inter.guild.id)["settings"][key] = int(values[0]) if values else None
            _save()
            await self.redraw(inter)
        return callback

    async def set_no_xp(self, inter):
        gdata(inter.guild.id)["settings"]["no_xp"] = [int(v) for v in inter.data.get("values", [])]
        _save()
        await self.redraw(inter)

    async def edit_text(self, inter):
        await inter.response.send_modal(TextModal(self, gdata(inter.guild.id)["settings"]))

    async def add_reward(self, inter):
        values = inter.data.get("values", [])
        role = inter.guild.get_role(int(values[0])) if values else None
        if not reward_ok(inter.guild, role):
            return await inter.response.send_message(embed=ui.error_card(
                "That role can't be a reward: it must be below my role and have no mod powers."), ephemeral=True)
        await inter.response.send_modal(RewardModal(self, role))

    async def remove_reward(self, inter):
        lvl = inter.data.get("values", [""])[0]
        gdata(inter.guild.id)["settings"]["rewards"].pop(lvl, None)
        _save()
        await self.redraw(inter)

    async def reset(self, inter):
        await inter.response.send_message(embed=discord.Embed(description=
            f"{ui.icon('cz_warn', '⚠️')}  **{ui.fancy('Reset all XP?')}**\n-# Everyone goes back to level 0. "
            "Role rewards they already have stay.", color=ui.RED), view=ConfirmReset(self), ephemeral=True)


@level_g.command(name="setup", description="Set up levels: on/off, level-up message, role rewards, no-XP channels")
@app_commands.default_permissions(manage_guild=True)
async def level_setup(inter: discord.Interaction):
    if ui.config_locked(inter):
        return await inter.response.send_message(embed=ui.error_card(ui.LOCKED_TEXT), ephemeral=True)
    if not can_admin(inter.user):
        return await inter.response.send_message(embed=ui.error_card("You need Manage Server to set up levels."),
                                                 ephemeral=True)
    panel = SetupPanel(inter.guild)
    await inter.response.send_message(view=panel, allowed_mentions=NO_PINGS)
    panel.message = await inter.original_response()


def setup_levels(bot):
    global _bot
    if getattr(bot, "_chill_levels", False):
        return
    bot._chill_levels = True
    _bot = bot
    ui.bind(bot)
    _load()
    bot.tree.add_command(rank_cmd)
    bot.tree.add_command(level_g)
    bot.add_listener(on_message, "on_message")
    started = {"done": False}

    async def ready():
        if not started["done"]:
            started["done"] = True
            asyncio.create_task(voice_loop())
    bot.add_listener(ready, "on_ready")
    print("📈 CHILL ZONE Levels loaded.")
