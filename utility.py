"""CHILL ZONE Utility: /afk and /remind.

bot.py loads it with:
    import utility
    utility.setup_utility(bot)

/afk [reason]       -> you're AFK. Anyone who pings you gets your reason; your next message ends it.
/remind set         -> "in 2h: drink water" (posted here, or sent to your DMs)
/remind list        -> your reminders
/remind cancel      -> remove one
Saved in afk.json and reminders.json, so a restart forgets nothing.
"""
import asyncio
import json
import os
import re
import time
from typing import Optional

import discord
from discord import app_commands

import cz_ui as ui

AFK_FILE = "afk.json"
REMIND_FILE = "reminders.json"
MAX_REMINDERS = 15             # per member
NO_PINGS = discord.AllowedMentions.none()

_bot = None
afk = {}          # "guild:user" -> {"reason", "since", "nick"}
reminders = []    # [{"id", "user", "guild", "channel", "dm", "text", "due", "made"}]


def _load(path, empty):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return empty


def _save(path, value):
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(value, f, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError as exc:
        print(f"[utility] couldn't save {path}: {exc}")


def parse_time(text):
    """'10m', '2h', '1d 3h', '90' (minutes) -> seconds, or None."""
    text = (text or "").strip().lower().replace(" ", "")
    if text.isdigit():
        return int(text) * 60
    total, found = 0, False
    for amount, unit in re.findall(r"(\d+)\s*(w|d|h|m|s)", text):
        total += int(amount) * {"w": 604800, "d": 86400, "h": 3600, "m": 60, "s": 1}[unit]
        found = True
    return total if found and total > 0 else None


def nice_time(seconds):
    seconds = int(seconds)
    parts = []
    for size, unit in ((86400, "d"), (3600, "h"), (60, "m")):
        if seconds >= size:
            parts.append(f"{seconds // size}{unit}")
            seconds %= size
    return " ".join(parts) or f"{seconds}s"


def card(icon_name, fallback, title, lines, user, color=None):
    return ui.done_card(icon_name, fallback, title, lines, user, color, "CHILL ZONE  •  Utility")


# -------------------------------------------------------------------- AFK ----
@app_commands.command(name="afk", description="Set yourself AFK: people who ping you see your reason")
@app_commands.describe(reason="Why you're away (shown to anyone who pings you)")
@app_commands.guild_only()
async def afk_cmd(inter: discord.Interaction, reason: Optional[app_commands.Range[str, 1, 150]] = None):
    member = inter.user
    key = f"{inter.guild.id}:{member.id}"
    reason = (reason or "AFK").strip()
    old_nick, changed = member.nick, False
    if not member.display_name.startswith("[AFK]") and inter.guild.me.guild_permissions.manage_nicknames \
            and member.top_role < inter.guild.me.top_role and member.id != inter.guild.owner_id:
        try:
            await member.edit(nick=f"[AFK] {member.display_name}"[:32], reason="AFK")
            changed = True
        except (discord.Forbidden, discord.HTTPException):
            pass
    afk[key] = {"reason": reason, "since": time.time(), "nick": old_nick, "nicked": changed}
    _save(AFK_FILE, afk)
    await inter.response.send_message(embed=card("cz_timer", "💤", "You're AFK", [
        f"{ui.icon('cz_bio', '💬')}  {reason}", "-# Send any message to come back"], member, ui.BLUE),
        allowed_mentions=NO_PINGS)


async def end_afk(member, channel):
    key = f"{member.guild.id}:{member.id}"
    info = afk.pop(key, None)
    if info is None:
        return
    _save(AFK_FILE, afk)
    if info.get("nicked") and member.display_name.startswith("[AFK]"):
        try:
            await member.edit(nick=info.get("nick"), reason="Back from AFK")
        except (discord.Forbidden, discord.HTTPException):
            pass
    away = nice_time(time.time() - info.get("since", time.time()))
    try:
        await channel.send(embed=card("cz_ok", "👋", "Welcome Back", [f"-# You were away for {away}"], member, ui.GREEN),
                           delete_after=8, allowed_mentions=NO_PINGS)
    except (discord.Forbidden, discord.HTTPException):
        pass


async def on_message(message):
    if message.guild is None or message.author.bot:
        return
    if f"{message.guild.id}:{message.author.id}" in afk and not message.content.startswith("/"):
        await end_afk(message.author, message.channel)
    told = []
    for user in message.mentions[:5]:
        info = afk.get(f"{message.guild.id}:{user.id}")
        if info and user.id != message.author.id:
            told.append(f"{ui.icon('cz_timer', '💤')}  **{user.display_name}** is AFK  ·  "
                        f"<t:{int(info.get('since', time.time()))}:R>\n-# {info.get('reason', 'AFK')}")
    if told:
        try:
            await message.reply(embed=discord.Embed(description="\n".join(told)[:4000], color=ui.BLUE),
                                delete_after=15, mention_author=False, allowed_mentions=NO_PINGS)
        except (discord.Forbidden, discord.HTTPException):
            pass


# --------------------------------------------------------------- reminders ---
remind_g = app_commands.Group(name="remind", description="Reminders", guild_only=True)


@remind_g.command(name="set", description="Remind me later (e.g. in 10m, 2h, 1d)")
@app_commands.describe(when="How long from now: 10m, 2h, 1d 3h …", what="What to remind you about",
                       dm="Send it to your DMs instead of this channel")
async def remind_set(inter: discord.Interaction, when: str, what: app_commands.Range[str, 1, 300], dm: bool = False):
    seconds = parse_time(when)
    if not seconds or seconds < 60 or seconds > 365 * 86400:
        return await inter.response.send_message(embed=ui.error_card(
            "Write the time like `10m`, `2h`, `1d 3h` (1 minute to 365 days)."), ephemeral=True)
    mine = [r for r in reminders if r["user"] == inter.user.id]
    if len(mine) >= MAX_REMINDERS:
        return await inter.response.send_message(embed=ui.error_card(
            f"You already have {MAX_REMINDERS} reminders. Cancel one with `/remind cancel`."), ephemeral=True)
    due = time.time() + seconds
    rid = max([r["id"] for r in reminders] + [0]) + 1
    reminders.append({"id": rid, "user": inter.user.id, "guild": inter.guild.id, "channel": inter.channel.id,
                      "dm": dm, "text": what, "due": due, "made": time.time()})
    _save(REMIND_FILE, reminders)
    await inter.response.send_message(embed=card("cz_timer", "⏰", "Reminder Set", [
        f"{ui.icon('cz_bio', '📝')}  {what}",
        f"{ui.icon('cz_timer', '🕒')}  <t:{int(due)}:R>  ·  " + ("in your DMs" if dm else "in this channel"),
        f"-# Reminder #{rid}"], inter.user, ui.GREEN), ephemeral=True)


@remind_g.command(name="list", description="Your reminders")
async def remind_list(inter: discord.Interaction):
    mine = sorted((r for r in reminders if r["user"] == inter.user.id), key=lambda r: r["due"])
    lines = [f"`#{r['id']}`  <t:{int(r['due'])}:R>  ·  {r['text'][:80]}" for r in mine]
    await inter.response.send_message(embed=card("cz_timer", "⏰", "Your Reminders",
                                                 lines or ["-# None yet  ·  `/remind set` makes one"], inter.user),
                                      ephemeral=True)


@remind_g.command(name="cancel", description="Cancel one of your reminders")
@app_commands.describe(number="The reminder number (see /remind list)")
async def remind_cancel(inter: discord.Interaction, number: int):
    found = next((r for r in reminders if r["id"] == number and r["user"] == inter.user.id), None)
    if found is None:
        return await inter.response.send_message(embed=ui.error_card("You have no reminder with that number."),
                                                 ephemeral=True)
    reminders.remove(found)
    _save(REMIND_FILE, reminders)
    await inter.response.send_message(embed=card("cz_trash", "🗑️", "Reminder Cancelled", [
        f"-# #{number}  ·  {found['text'][:80]}"], inter.user, ui.RED), ephemeral=True)


async def remind_loop():
    await _bot.wait_until_ready()
    while not _bot.is_closed():
        now = time.time()
        due = [r for r in reminders if r["due"] <= now]
        for r in due:
            reminders.remove(r)
            user = _bot.get_user(r["user"])
            ago = nice_time(now - r.get("made", now))
            embed = discord.Embed(description=f"{ui.icon('cz_timer', '⏰')}  **{ui.fancy('Reminder')}**\n"
                                              f"{r['text']}\n-# You asked {ago} ago", color=ui.BLUE)
            try:
                if r.get("dm") and user is not None:
                    await user.send(embed=embed)
                else:
                    channel = _bot.get_channel(r["channel"])
                    if channel is not None:
                        await channel.send(content=f"<@{r['user']}>", embed=embed,
                                           allowed_mentions=discord.AllowedMentions(users=True))
                    elif user is not None:
                        await user.send(embed=embed)
            except (discord.Forbidden, discord.HTTPException) as exc:
                print(f"[utility] reminder #{r['id']} failed: {exc}")
        if due:
            _save(REMIND_FILE, reminders)
        await asyncio.sleep(20)


def setup_utility(bot):
    global _bot, afk, reminders
    if getattr(bot, "_chill_utility", False):
        return
    bot._chill_utility = True
    _bot = bot
    ui.bind(bot)
    afk = _load(AFK_FILE, {})
    reminders = _load(REMIND_FILE, [])
    bot.tree.add_command(afk_cmd)
    bot.tree.add_command(remind_g)
    bot.add_listener(on_message, "on_message")
    started = {"done": False}

    async def ready():
        if not started["done"]:
            started["done"] = True
            asyncio.create_task(remind_loop())
    bot.add_listener(ready, "on_ready")
    print("🧰 CHILL ZONE Utility (AFK + reminders) loaded.")
