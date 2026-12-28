"""Server stats channels: locked voice channels whose names show live numbers.

    📊 SERVER STATS
      👥 Members: 120
      🟢 Online: 34
      🎙️ In Voice: 8
      🚀 Boosts: 3

/counters setup → turn on/off, pick which counters. OFF by default in every server.
Names update every 10 minutes (Discord allows only 2 renames per channel per 10 minutes).
"""
import asyncio
import json
import os
import time

import discord
from discord import app_commands

import cz_ui as ui

DATA_FILE = "counters.json"
UPDATE_EVERY = 600
KINDS = {   # key: (label, emoji, default on)
    "members": ("Members", "👥", True),
    "online": ("Online", "🟢", True),
    "voice": ("In Voice", "🎙️", True),
    "boosts": ("Boosts", "🚀", False),
    "bots": ("Bots", "🤖", False),
    "total": ("All Members", "📈", False),
}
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
    try:
        with open(DATA_FILE + ".tmp", "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(DATA_FILE + ".tmp", DATA_FILE)
    except OSError as exc:
        print(f"[counters] couldn't save: {exc}")


def cfg(guild_id):
    c = data.setdefault(str(guild_id), {})
    c.setdefault("on", False)
    c.setdefault("kinds", [k for k, v in KINDS.items() if v[2]])
    c.setdefault("category", None)
    c.setdefault("channels", {})
    return c


async def numbers(guild):
    humans = sum(1 for m in guild.members if not m.bot)
    bots = sum(1 for m in guild.members if m.bot)
    online = None
    try:
        full = await _bot.fetch_guild(guild.id, with_counts=True)      # works without the presence intent
        online = full.approximate_presence_count
    except discord.HTTPException:
        pass
    in_vc = sum(1 for vc in guild.voice_channels for m in vc.members if not m.bot)
    return {"members": humans, "bots": bots, "total": guild.member_count or humans + bots,
            "online": online if online is not None else "?", "voice": in_vc,
            "boosts": guild.premium_subscription_count or 0}


def name_for(kind, value):
    label, emo, _ = KINDS[kind]
    return f"{emo} {label}: {value}"


async def ensure_channels(guild, why):
    c = cfg(guild.id)
    cat = guild.get_channel(c.get("category") or 0)
    if cat is None:
        cat = await guild.create_category("📊 SERVER STATS", position=0, reason=why, overwrites={
            guild.default_role: discord.PermissionOverwrite(view_channel=True, connect=False),
            guild.me: discord.PermissionOverwrite(view_channel=True, connect=True, manage_channels=True)})
        c["category"] = cat.id
    nums = await numbers(guild)
    for kind in KINDS:
        ch = guild.get_channel(int(c["channels"].get(kind) or 0))
        if kind in c["kinds"] and ch is None:
            ch = await guild.create_voice_channel(name_for(kind, nums[kind]), category=cat, reason=why)
            c["channels"][kind] = ch.id
        elif kind not in c["kinds"] and ch is not None:
            try:
                await ch.delete(reason=why)
            except discord.HTTPException:
                pass
            c["channels"].pop(kind, None)
    _save()


async def remove_channels(guild, why):
    c = cfg(guild.id)
    for kind, cid in list(c["channels"].items()):
        ch = guild.get_channel(int(cid))
        if ch is not None:
            try:
                await ch.delete(reason=why)
            except discord.HTTPException:
                pass
    cat = guild.get_channel(c.get("category") or 0)
    if cat is not None and not cat.channels:
        try:
            await cat.delete(reason=why)
        except discord.HTTPException:
            pass
    c["channels"], c["category"] = {}, None
    _save()


async def update(guild):
    c = cfg(guild.id)
    if not c["on"]:
        return
    nums = await numbers(guild)
    for kind, cid in list(c["channels"].items()):
        ch = guild.get_channel(int(cid))
        if ch is None or kind not in KINDS:
            continue
        new = name_for(kind, nums[kind])
        if ch.name != new:
            try:
                await ch.edit(name=new, reason="Server stats update")
            except discord.HTTPException:
                pass


async def loop():
    await _bot.wait_until_ready()
    while not _bot.is_closed():
        for guild in list(_bot.guilds):
            if cfg(guild.id)["on"]:
                try:
                    await update(guild)
                except Exception as exc:
                    print(f"[counters] {guild.name}: {exc}")
                await asyncio.sleep(1)
        await asyncio.sleep(UPDATE_EVERY)


# ------------------------------------------------------------------------------------------- panel
NEON = {   # counter -> neon icon name, fallback emoji, short note
    "members": ("cz_people", "👥", "people in the server, bots not counted"),
    "online": ("cz_on", "🟢", "members online right now"),
    "voice": ("cz_headset", "🎙️", "people in voice channels"),
    "boosts": ("cz_boost", "🚀", "server boosts"),
    "bots": ("cz_robot", "🤖", "bots in the server"),
    "total": ("cz_server", "📈", "everyone, bots included"),
}


def _btn(label, style, callback, emoji=None):
    b = discord.ui.Button(label=label, style=style, emoji=emoji)
    b.callback = callback
    return b


def _toggle(on, callback):
    return _btn("ON" if on else "OFF", discord.ButtonStyle.success if on else discord.ButtonStyle.secondary,
                callback, ui.emoji("cz_on" if on else "cz_off", "🟢" if on else "🔴"))


class CounterPanel(discord.ui.LayoutView):
    def __init__(self, guild, user_id, nums=None):
        super().__init__(timeout=600)
        self.guild, self.user_id, self.nums, self.message = guild, user_id, nums or {}, None
        self.build()

    def build(self):
        self.clear_items()
        c = cfg(self.guild.id)
        on = c["on"]
        color = ui.accent(self.guild) if hasattr(ui, "accent") else ui.BLUE
        box = discord.ui.Container(accent_colour=color)
        head = discord.ui.TextDisplay(f"## {ui.icon('cz_gauge', '📊')}  {ui.fancy('SERVER STATS')}\n"
                                      f"-# {ui.tiny('live numbers as locked voice channels')}")
        if _bot and _bot.user:
            box.add_item(discord.ui.Section(head, accessory=discord.ui.Thumbnail(_bot.user.display_avatar.url)))
        else:
            box.add_item(head)
        box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.large))
        state = f"{ui.icon('cz_on', '🟢')} **ON**" if on else f"{ui.icon('cz_off', '🔴')} **OFF**"
        box.add_item(discord.ui.Section(discord.ui.TextDisplay(
            f"{ui.icon('cz_spark', '⚡')}  **{ui.fancy('Stats channels')}**  ┃  {state}\n"
            f"-# {'Shown in 📊 SERVER STATS  ·  updates every 10 minutes' if on else 'Turn on to create the stats channels'}"),
            accessory=_toggle(on, self.flip)))
        box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
        box.add_item(discord.ui.TextDisplay(f"{ui.icon('cz_list', '📋')}  **{ui.fancy('Counters')}**  "
                                            f"-# {ui.tiny('pick what to show')}"))
        for kind, (label, emo, _) in KINDS.items():
            ic, fb, note = NEON[kind]
            value = self.nums.get(kind)
            shown = f"  ›  **`{value}`**" if value is not None else ""
            box.add_item(discord.ui.Section(discord.ui.TextDisplay(
                f"{ui.icon(ic, fb)}  **{label}**{shown}\n-# {note}"),
                accessory=_toggle(kind in c["kinds"], self.pick(kind))))
        box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.large))
        row = discord.ui.ActionRow(
            _btn("Update now", discord.ButtonStyle.primary, self.refresh, ui.emoji("cz_reset", "🔄")))
        box.add_item(row)
        box.add_item(discord.ui.TextDisplay(
            f"-# {ui.icon('cz_info', 'ℹ️')} Turning it OFF deletes the stats channels  ·  "
            f"Discord allows a rename every 10 minutes"))
        self.add_item(box)

    async def interaction_check(self, inter):
        if inter.user.id != self.user_id:
            await inter.response.send_message(embed=ui.error_card("Only the person who opened this panel can use it."),
                                              ephemeral=True)
            return False
        return True

    async def redraw(self, inter):
        try:
            self.nums = await numbers(inter.guild)
        except Exception:
            pass
        self.build()
        await inter.edit_original_response(view=self)

    def pick(self, kind):
        async def callback(inter):
            c = cfg(inter.guild.id)
            if kind in c["kinds"]:
                if len(c["kinds"]) == 1:
                    return await inter.response.send_message(embed=ui.error_card("Keep at least one counter."),
                                                             ephemeral=True)
                c["kinds"].remove(kind)
            else:
                c["kinds"] = [k for k in KINDS if k in c["kinds"] or k == kind]
            _save()
            await inter.response.defer()
            if c["on"]:
                try:
                    await ensure_channels(inter.guild, f"Server stats changed by {inter.user}")
                except discord.Forbidden:
                    return await inter.followup.send(embed=ui.error_card("I need **Manage Channels** for this."),
                                                     ephemeral=True)
            await self.redraw(inter)
        return callback

    async def flip(self, inter):
        c = cfg(inter.guild.id)
        await inter.response.defer()
        why = f"Server stats turned {'off' if c['on'] else 'on'} by {inter.user}"
        try:
            if c["on"]:
                c["on"] = False
                _save()
                await remove_channels(inter.guild, why)
            else:
                c["on"] = True
                _save()
                await ensure_channels(inter.guild, why)
        except discord.Forbidden:
            c["on"] = False
            _save()
            return await inter.followup.send(embed=ui.error_card("I need **Manage Channels** for this."), ephemeral=True)
        await self.redraw(inter)

    async def refresh(self, inter):
        await inter.response.defer()
        if cfg(inter.guild.id)["on"]:
            await update(inter.guild)
        await self.redraw(inter)


counters_g = app_commands.Group(name="counters", description="Server stats channels (members, online, in voice…)",
                                guild_only=True, default_permissions=discord.Permissions(manage_guild=True))


@counters_g.command(name="setup", description="Turn server stats channels on/off and pick what they show")
async def counters_setup(inter: discord.Interaction):
    perms = inter.user.guild_permissions
    if not (perms.manage_guild or perms.administrator or inter.user.id == inter.guild.owner_id):
        return await inter.response.send_message(embed=ui.error_card("You need Manage Server to use this."), ephemeral=True)
    await inter.response.defer()
    panel = CounterPanel(inter.guild, inter.user.id, await numbers(inter.guild))
    panel.message = await inter.followup.send(view=panel, wait=True)


def setup(bot):
    global _bot
    if getattr(bot, "_chill_counters", False):
        return
    bot._chill_counters = True
    _bot = bot
    _load()
    bot.tree.add_command(counters_g)
    started = {"done": False}

    async def ready():
        if not started["done"]:
            started["done"] = True
            bot.loop.create_task(loop())
    bot.add_listener(ready, "on_ready")
    print("📊 Server stats channels loaded (off until /counters setup).")
