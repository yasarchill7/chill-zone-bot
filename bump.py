"""CHILL ZONE Bump Reminder for DISBOARD.

bot.py loads it with:
    import bump
    bump.setup_bump(bot)

Bots can't run another bot's /bump, so members still type DISBOARD's /bump themselves.
This module:
  * sees DISBOARD's "Bump done" reply and posts our own thank-you card (+ counts bumps per member)
  * 2 hours later posts "It's time to bump!" in the bump channel and pings the bump role
  * /bump setup -> ON/OFF, bump channel, ping role, thank-you + reminder text, leaderboard
Settings live in bump.json.
"""
import asyncio
import json
import re
import os
import time

import discord
from discord import app_commands

import cz_ui as ui

DATA_FILE = "bump.json"
DISBOARD_ID = 302050872383242240
COOLDOWN = 2 * 3600           # DISBOARD lets a server bump once every 2 hours
NO_PINGS = discord.AllowedMentions.none()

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
            json.dump(data, f, indent=2, ensure_ascii=False)
        os.replace(tmp, DATA_FILE)
    except OSError as exc:
        print(f"[bump] couldn't save: {exc}")


def gcfg(guild_id):
    g = data.setdefault(str(guild_id), {})
    g.setdefault("enabled", True)
    g.setdefault("channel", None)          # None = the channel DISBOARD replied in
    g.setdefault("role", None)             # pinged when it's time to bump
    g.setdefault("thanks", "Thanks for bumping {user}! 💖\nYou've bumped **{count}** times. Next bump {next}.")
    g.setdefault("remind", "It's time to bump! ⏰\nType **/bump** to push **{server}** up on DISBOARD.")
    g.setdefault("last_bump", None)
    g.setdefault("last_channel", None)
    g.setdefault("reminded", True)
    g.setdefault("counts", {})
    return g


BUMP_CMD = "</bump:947088344167366698>"      # DISBOARD's /bump command, shown as a clickable command


def fill(text, guild, member=None, g=None):
    g = g or gcfg(guild.id)
    nxt = int((g.get("last_bump") or time.time()) + COOLDOWN)
    swaps = {"{user}": member.mention if member else "someone", "{name}": member.display_name if member else "",
             "{server}": guild.name, "{next}": f"<t:{nxt}:R>",
             "{count}": str(g["counts"].get(str(member.id), 0)) if member else "0"}
    for k, v in swaps.items():
        text = text.replace(k, v)
    # make DISBOARD's /bump a blue clickable command (tap it to bump)
    text = text.replace("**/bump**", BUMP_CMD).replace("`/bump`", BUMP_CMD)
    return re.sub(r"(?<![<:\w])/bump\b(?!:)", BUMP_CMD, text)


def bump_channel(guild, g):
    return guild.get_channel(g.get("channel") or 0) or guild.get_channel(g.get("last_channel") or 0)


def reminder_embed(guild, g):
    e = discord.Embed(description=f"{ui.icon('cz_timer', '⏰')}  **{ui.fancy('Bump Time')}**\n{fill(g['remind'], guild, g=g)}",
                      color=ui.BLUE)
    if guild.icon:
        e.set_thumbnail(url=guild.icon.url)
    return ui.footer(e, "CHILL ZONE  •  Bump Reminder")


async def send_reminder(guild, g):
    channel = bump_channel(guild, g)
    if channel is None:
        return False
    role = guild.get_role(g.get("role") or 0)
    try:
        await channel.send(content=role.mention if role else None, embed=reminder_embed(guild, g),
                           allowed_mentions=discord.AllowedMentions(roles=[role] if role else []))
    except (discord.Forbidden, discord.HTTPException) as exc:
        print(f"[bump] reminder failed in {guild.name}: {exc}")
        return False
    return True


# ------------------------------------------------------- DISBOARD watcher --
def is_bump_done(message):
    if message.author.id != DISBOARD_ID:
        return False
    for e in message.embeds:
        text = f"{e.title or ''} {e.description or ''}".lower()
        if "bump done" in text:
            return True
    return False


def bumper_of(message):
    meta = getattr(message, "interaction_metadata", None)
    if meta is not None and getattr(meta, "user", None) is not None:
        return meta.user
    old = getattr(message, "interaction", None)
    return getattr(old, "user", None)


async def on_message(message):
    if message.guild is None or not is_bump_done(message):
        return
    guild = message.guild
    g = gcfg(guild.id)
    if not g.get("enabled", True):
        return
    who = bumper_of(message)
    member = guild.get_member(who.id) if who else None
    g["last_bump"], g["last_channel"], g["reminded"] = time.time(), message.channel.id, False
    if member is not None:
        g["counts"][str(member.id)] = g["counts"].get(str(member.id), 0) + 1
    _save()
    e = discord.Embed(description=f"{ui.icon('cz_spark', '✨')}  **{ui.fancy('Bumped')}**\n"
                                  f"{fill(g['thanks'], guild, member, g)}", color=ui.GREEN)
    if member is not None:
        e.set_thumbnail(url=member.display_avatar.url)
    try:
        await message.channel.send(embed=ui.footer(e, "CHILL ZONE  •  Bump Reminder"), allowed_mentions=NO_PINGS)
    except (discord.Forbidden, discord.HTTPException):
        pass


async def remind_loop():
    await _bot.wait_until_ready()
    while not _bot.is_closed():
        now = time.time()
        for guild in list(_bot.guilds):
            g = data.get(str(guild.id))
            if not g or not g.get("enabled", True) or g.get("reminded", True) or not g.get("last_bump"):
                continue
            if now - g["last_bump"] >= COOLDOWN:
                g["reminded"] = True
                _save()
                await send_reminder(guild, g)
        await asyncio.sleep(30)


# --------------------------------------------------------------- settings ----
def T(text):
    return discord.ui.TextDisplay(text)


def gap(big=False):
    return discord.ui.Separator(spacing=discord.SeparatorSpacing.large if big else discord.SeparatorSpacing.small)


def can_admin(member):
    p = getattr(member, "guild_permissions", None)
    return member.id == member.guild.owner_id or bool(p and (p.manage_guild or p.administrator))


class TextModal(discord.ui.Modal):
    def __init__(self, panel, g):
        super().__init__(title="Bump messages", timeout=600)
        self.panel = panel
        self.thanks = discord.ui.TextInput(style=discord.TextStyle.paragraph, default=g["thanks"], max_length=600)
        self.remind = discord.ui.TextInput(style=discord.TextStyle.paragraph, default=g["remind"], max_length=600)
        self.add_item(discord.ui.Label(text="Thank-you message", description="Tags: {user} {name} {count} {next} {server}",
                                       component=self.thanks))
        self.add_item(discord.ui.Label(text="Reminder message", description="Tags: {server}  ·  the role is pinged above it",
                                       component=self.remind))

    async def on_submit(self, inter):
        g = gcfg(inter.guild.id)
        g["thanks"] = self.thanks.value.strip() or g["thanks"]
        g["remind"] = self.remind.value.strip() or g["remind"]
        _save()
        await self.panel.redraw(inter)


class SettingsPanel(discord.ui.LayoutView):
    def __init__(self, guild):
        super().__init__(timeout=900)
        self.guild, self.message = guild, None
        self.build()

    def button(self, label, style, callback, emoji=None):
        b = discord.ui.Button(label=label, style=style, emoji=emoji)
        b.callback = callback
        return b

    def build(self):
        self.clear_items()
        g = gcfg(self.guild.id)
        on = g["enabled"]
        box = discord.ui.Container(accent_colour=ui.BLUE)
        box.add_item(discord.ui.Section(
            T(f"## {ui.icon('cz_timer', '⏰')}  {ui.fancy('BUMP REMINDER')}\n-# {ui.tiny('disboard thank-you + reminder every 2 hours')}"),
            accessory=self.button("ON" if on else "OFF", discord.ButtonStyle.success if on else discord.ButtonStyle.secondary,
                                  self.toggle, ui.emoji("cz_on" if on else "cz_off", "🟢" if on else "🔴"))))
        box.add_item(gap(True))
        last = g.get("last_bump")
        status = (f"Last bump <t:{int(last)}:R>  ·  next <t:{int(last + COOLDOWN)}:R>" if last
                  else "No bump seen yet  ·  type DISBOARD's **/bump** once to start the timer")
        box.add_item(T(f"{ui.icon('cz_timer', '🕒')}  **Status**  ›  {status}"))
        box.add_item(gap(True))
        box.add_item(T(f"{ui.icon('cz_hash', '#️⃣')}  **{ui.fancy('Bump channel')}**\nWhere reminders go  ·  empty = where /bump was used"))
        ch = discord.ui.ChannelSelect(placeholder="Pick the bump channel…", min_values=0, max_values=1,
                                      channel_types=[discord.ChannelType.text],
                                      default_values=[discord.Object(id=g["channel"])] if g.get("channel") else [])
        ch.callback = self.setter("channel")
        box.add_item(discord.ui.ActionRow(ch))
        box.add_item(gap(True))
        box.add_item(T(f"{ui.icon('cz_mention', '🔔')}  **{ui.fancy('Ping role')}**\nPinged when it's time to bump"))
        role = discord.ui.RoleSelect(placeholder="Pick a role to ping (empty = no ping)…", min_values=0, max_values=1,
                                     default_values=[discord.Object(id=g["role"])] if g.get("role") else [])
        role.callback = self.setter("role")
        box.add_item(discord.ui.ActionRow(role))
        box.add_item(gap(True))
        box.add_item(discord.ui.Section(
            T(f"{ui.icon('cz_pencil', '✏️')}  **{ui.fancy('Messages')}**\n"
              f"{ui.icon('cz_like', '💖')}  Thank-you  ›  {g['thanks'].splitlines()[0][:40]}\n"
              f"{ui.icon('cz_timer', '⏰')}  Reminder  ›  {g['remind'].splitlines()[0][:40]}"),
            accessory=self.button("Edit", discord.ButtonStyle.secondary, self.edit, ui.emoji("cz_pencil", "✏️"))))
        top = sorted(g["counts"].items(), key=lambda kv: kv[1], reverse=True)[:5]
        medals = [ui.icon("cz_gold", "🥇"), ui.icon("cz_silver", "🥈"), ui.icon("cz_bronze", "🥉"), "4.", "5."]
        board = "\n".join(f"{medals[i]}  <@{uid}>  ›  `{n}`" for i, (uid, n) in enumerate(top)) or "Nobody yet"
        box.add_item(gap(True))
        box.add_item(T(f"{ui.icon('cz_crown', '🏆')}  **{ui.fancy('Top bumpers')}**\n{board}"))
        box.add_item(gap(True))
        box.add_item(discord.ui.ActionRow(
            self.button("Remind now", discord.ButtonStyle.primary, self.test, ui.emoji("cz_timer", "⏰")),
            self.button("Reset", discord.ButtonStyle.danger, self.reset, ui.emoji("cz_reset", "🔄"))))
        box.add_item(T("-# Bots can't run DISBOARD's /bump  ·  a member types it, I do the rest"))
        self.add_item(box)
        return self

    async def interaction_check(self, inter):
        if ui.config_locked(inter):
            await inter.response.send_message(embed=ui.error_card(ui.LOCKED_TEXT), ephemeral=True)
            return False
        if can_admin(inter.user):
            return True
        await inter.response.send_message(embed=ui.error_card("You need Manage Server for this."), ephemeral=True)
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

    async def toggle(self, inter):
        g = gcfg(inter.guild.id)
        g["enabled"] = not g["enabled"]
        _save()
        await self.redraw(inter)

    def setter(self, key):
        async def callback(inter):
            values = inter.data.get("values", [])
            gcfg(inter.guild.id)[key] = int(values[0]) if values else None
            _save()
            await self.redraw(inter)
        return callback

    async def edit(self, inter):
        await inter.response.send_modal(TextModal(self, gcfg(inter.guild.id)))

    async def test(self, inter):
        g = gcfg(inter.guild.id)
        if bump_channel(inter.guild, g) is None:
            return await inter.response.send_message(embed=ui.error_card("Pick a bump channel first."), ephemeral=True)
        ok = await send_reminder(inter.guild, g)
        await inter.response.send_message(embed=ui.done_card("cz_timer", "⏰", "Reminder Sent" if ok else "Couldn't Send",
                                                             [f"-# In {bump_channel(inter.guild, g).mention}"], inter.user,
                                                             ui.GREEN if ok else ui.RED, "CHILL ZONE  •  Bump Reminder"),
                                          ephemeral=True)

    async def reset(self, inter):
        gcfg(inter.guild.id)["counts"] = {}
        _save()
        await self.redraw(inter)


bump_g = app_commands.Group(name="bump", description="DISBOARD bump reminder and leaderboard", guild_only=True)


@bump_g.command(name="leaderboard", description="Top bumpers of this server")
async def bump_board(inter: discord.Interaction):
    g = gcfg(inter.guild.id)
    top = sorted(g["counts"].items(), key=lambda kv: kv[1], reverse=True)[:10]
    medals = [ui.icon("cz_gold", "🥇"), ui.icon("cz_silver", "🥈"), ui.icon("cz_bronze", "🥉")] + [f"`{i}.`" for i in range(4, 11)]
    rows = [f"{medals[i]}  <@{uid}>  ›  `{n}` bump{'s' if n != 1 else ''}" for i, (uid, n) in enumerate(top)]
    mine = g["counts"].get(str(inter.user.id), 0)
    last = g.get("last_bump")
    view = ui.neon_view(inter.guild, "cz_crown", "🏆", "Bump Leaderboard", "who keeps the server on top", [
        "\n".join(rows) if rows else "Nobody has bumped yet  ·  type DISBOARD's **/bump** to start",
        None,
        f"{ui.icon('cz_user', '👤')}  **You**  ›  `{mine}`\n"
        f"{ui.icon('cz_list', '📋')}  **Total**  ›  `{sum(g['counts'].values())}`"
        + (f"\n{ui.icon('cz_timer', '⏰')}  **Next bump**  ›  <t:{int(last + COOLDOWN)}:R>" if last else ""),
    ])
    await inter.response.send_message(view=view, allowed_mentions=NO_PINGS)


@bump_g.command(name="setup", description="DISBOARD bump reminder: channel, ping role, thank-you message")
async def bump_settings(inter: discord.Interaction):
    if ui.config_locked(inter):
        return await inter.response.send_message(embed=ui.error_card(ui.LOCKED_TEXT), ephemeral=True)
    if not can_admin(inter.user):
        return await inter.response.send_message(embed=ui.error_card("You need Manage Server for this."), ephemeral=True)
    panel = SettingsPanel(inter.guild)
    await inter.response.send_message(view=panel, allowed_mentions=NO_PINGS)
    panel.message = await inter.original_response()


def setup_bump(bot):
    global _bot
    if getattr(bot, "_chill_bump", False):
        return
    bot._chill_bump = True
    _bot = bot
    ui.bind(bot)
    _load()
    bot.tree.add_command(bump_g)
    bot.add_listener(on_message, "on_message")
    started = {"done": False}

    async def ready():
        if not started["done"]:
            started["done"] = True
            asyncio.create_task(remind_loop())
    bot.add_listener(ready, "on_ready")
    print("⏰ CHILL ZONE Bump Reminder loaded.")
