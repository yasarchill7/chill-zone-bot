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
def panel_embed(guild):
    c = cfg(guild.id)
    on = c["on"]
    lines = [f"## 📊  {ui.fancy('SERVER STATS CHANNELS')}",
             f"-# {ui.tiny('live numbers as locked voice channels')}", "",
             f"**Status**  ┃  {'🟢 ON' if on else '🔴 OFF'}",
             "**Counters**  ┃  " + "  ·  ".join(f"{KINDS[k][1]} {KINDS[k][0]}" for k in c["kinds"] if k in KINDS) or "none",
             "", "-# Updates every 10 minutes  ·  Turning it OFF deletes the stats channels"]
    return discord.Embed(description="\n".join(lines), color=ui.accent(guild) if hasattr(ui, "accent") else ui.BLUE)


class CounterPanel(discord.ui.View):
    def __init__(self, guild, user_id):
        super().__init__(timeout=600)
        self.guild, self.user_id, self.message = guild, user_id, None
        c = cfg(guild.id)
        self.toggle.label = "Turn OFF" if c["on"] else "Turn ON"
        self.toggle.style = discord.ButtonStyle.danger if c["on"] else discord.ButtonStyle.success
        self.pick.options = [discord.SelectOption(label=v[0], value=k, emoji=v[1], default=k in c["kinds"])
                             for k, v in KINDS.items()]
        self.pick.max_values = len(KINDS)

    async def interaction_check(self, inter):
        if inter.user.id != self.user_id:
            await inter.response.send_message(embed=ui.error_card("Only the person who opened this panel can use it."),
                                              ephemeral=True)
            return False
        return True

    async def redraw(self, inter):
        new = CounterPanel(self.guild, self.user_id)
        new.message = self.message
        await inter.edit_original_response(embed=panel_embed(self.guild), view=new)

    @discord.ui.select(placeholder="Pick the counters to show", min_values=1, max_values=6, options=[
        discord.SelectOption(label="x", value="x")])
    async def pick(self, inter, select):
        c = cfg(inter.guild.id)
        c["kinds"] = [k for k in KINDS if k in select.values]
        _save()
        await inter.response.defer()
        if c["on"]:
            try:
                await ensure_channels(inter.guild, f"Server stats changed by {inter.user}")
                await update(inter.guild)
            except discord.Forbidden:
                return await inter.followup.send(embed=ui.error_card("I need **Manage Channels** for this."), ephemeral=True)
        await self.redraw(inter)

    @discord.ui.button(label="Turn ON", style=discord.ButtonStyle.success, emoji="⚡")
    async def toggle(self, inter, button):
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

    @discord.ui.button(label="Update now", style=discord.ButtonStyle.secondary, emoji="🔄")
    async def refresh(self, inter, button):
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
    panel = CounterPanel(inter.guild, inter.user.id)
    await inter.response.send_message(embed=panel_embed(inter.guild), view=panel)
    panel.message = await inter.original_response()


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
