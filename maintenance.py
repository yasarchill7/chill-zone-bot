"""/maintenance: put the whole server into maintenance mode (server owner only).

/maintenance mode:On  [reason] [announce]
  * every text channel: nobody can send messages, react, make threads
  * every voice channel: nobody can join or talk
  * channels stay visible, so everyone can read the announcement
  * a neon "SERVER UNDER MAINTENANCE" card is posted in the announcement channel
/maintenance mode:Off
  * every channel's permissions go back exactly as they were before
  * the card turns into "MAINTENANCE COMPLETE"

Only the person who owns the server can run it (not admins, not the bot creator).
Admins with Administrator can still type (Discord always lets them), so staff can work.
The old permissions are saved in maintenance.json in the data folder, so a restart mid-way is safe.
"""
import json
import os
import time
from pathlib import Path

import discord
from discord import app_commands

import cz_ui as ui

_bot = None
FILE = (Path(os.environ["DATA_DIR"]) if os.environ.get("DATA_DIR") else Path(".")) / "maintenance.json"
state = {}      # guild id (str) -> {"saved": {channel id: {target id: [kind, allow, deny]}}, "msg": [ch, msg], "at", "reason"}

TEXT_OFF = dict(send_messages=False, add_reactions=False, create_public_threads=False,
                create_private_threads=False, send_messages_in_threads=False)
VOICE_OFF = dict(connect=False, speak=False, stream=False, send_messages=False)


def _load():
    global state
    try:
        state = json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}


def _save():
    try:
        FILE.write_text(json.dumps(state), encoding="utf-8")
    except OSError as e:
        print(f"[maintenance] couldn't save: {e}")


def is_on(guild):
    return str(guild.id) in state


def _snapshot(channel):
    out = {}
    for target, ow in channel.overwrites.items():
        allow, deny = ow.pair()
        out[str(target.id)] = ["role" if isinstance(target, discord.Role) else "member", allow.value, deny.value]
    return out


def _find_announce(guild):
    for c in guild.text_channels:
        if "announce" in c.name.lower() and c.permissions_for(guild.me).send_messages:
            return c
    if guild.system_channel and guild.system_channel.permissions_for(guild.me).send_messages:
        return guild.system_channel
    return next((c for c in guild.text_channels if c.permissions_for(guild.me).send_messages), None)


def _card(guild, on, reason, started):
    view = discord.ui.LayoutView(timeout=None)
    box = discord.ui.Container(accent_colour=discord.Colour.from_rgb(255, 150, 0) if on else
                               discord.Colour.from_rgb(57, 255, 20))
    icon = guild.icon.url if guild.icon else None
    if on:
        head = (f"## {ui.icon('cz_gear', '⚙️')}  {ui.fancy('SERVER UNDER MAINTENANCE')}\n"
                f"-# {ui.tiny('we are upgrading things for you')}")
        body = (f"{ui.icon('cz_lock', '🔒')}  **Chat**  ›  paused in every channel\n"
                f"{ui.icon('cz_speakerx', '🔇')}  **Voice**  ›  paused in every channel\n"
                f"{ui.icon('cz_timer', '⏱️')}  **Started**  ›  <t:{int(started)}:R>\n"
                + (f"{ui.icon('cz_info', 'ℹ️')}  **Why**  ›  {reason}\n" if reason else ""))
        foot = f"{ui.icon('cz_spark', '✨')}  **We'll be back soon**  ·  thanks for waiting 💙"
    else:
        head = (f"## {ui.icon('cz_ok', '✅')}  {ui.fancy('MAINTENANCE COMPLETE')}\n"
                f"-# {ui.tiny('everything is open again')}")
        body = (f"{ui.icon('cz_unlock', '🔓')}  **Chat**  ›  open again\n"
                f"{ui.icon('cz_speaker', '🔊')}  **Voice**  ›  open again\n"
                f"{ui.icon('cz_timer', '⏱️')}  **Took**  ›  {_took(started)}")
        foot = f"{ui.icon('cz_spark', '✨')}  **Welcome back**  ·  enjoy the server 💙"
    top = discord.ui.TextDisplay(head)
    box.add_item(discord.ui.Section(top, accessory=discord.ui.Thumbnail(icon)) if icon else top)
    box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.large))
    box.add_item(discord.ui.TextDisplay(body))
    box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
    box.add_item(discord.ui.TextDisplay(foot))
    box.add_item(discord.ui.TextDisplay(f"-# {ui.icon('cz_crown', '👑')} {guild.name}  •  <t:{int(time.time())}:f>"))
    view.add_item(box)
    return view


def _took(started):
    s = int(time.time() - started)
    h, m = divmod(s // 60, 60)
    return f"{h}h {m}m" if h else f"{max(m, 1)}m"


async def turn_on(guild, actor, reason, announce):
    key = str(guild.id)
    if key in state:
        return False, "Maintenance is already **on**. Use `/maintenance mode:Off` to end it."
    me = guild.me
    if not (me.guild_permissions.manage_channels and me.guild_permissions.manage_roles):
        return False, "I need **Manage Channels** and **Manage Roles** to lock the server."
    why = f"Maintenance on by {actor}"
    saved, failed = {}, 0
    channels = [c for c in guild.channels if not isinstance(c, discord.CategoryChannel)] + list(guild.categories)
    entry = {"saved": saved, "msg": None, "at": time.time(), "reason": reason or ""}
    state[key] = entry                                      # saved as we go: a crash mid-way can still be undone
    for ch in channels:
        snap = _snapshot(ch)
        new = {}
        for target, ow in ch.overwrites.items():
            new[target] = discord.PermissionOverwrite.from_pair(*ow.pair())
        off = {}
        if isinstance(ch, (discord.TextChannel, discord.ForumChannel, discord.CategoryChannel)):
            off.update(TEXT_OFF)
        if isinstance(ch, (discord.VoiceChannel, discord.StageChannel, discord.CategoryChannel)):
            off.update(VOICE_OFF)
        targets = [guild.default_role] + [t for t in new if isinstance(t, discord.Role)
                                          and t != guild.default_role and t not in me.roles]
        for t in targets:
            ow = new.get(t, discord.PermissionOverwrite())
            ow.update(**off)
            new[t] = ow
        mine = new.get(me, discord.PermissionOverwrite())
        mine.update(view_channel=True, send_messages=True, connect=True, speak=True)
        new[me] = mine
        try:
            await ch.edit(overwrites=new, reason=why)
            saved[str(ch.id)] = snap
            _save()
        except discord.HTTPException:
            failed += 1
    target_ch = announce or _find_announce(guild)
    if target_ch is not None:
        try:
            msg = await target_ch.send(view=_card(guild, True, reason, entry["at"]))
            entry["msg"] = [target_ch.id, msg.id]
        except discord.HTTPException:
            pass
    _save()
    lines = [f"{ui.icon('cz_lock', '🔒')}  **Locked**  ›  {len(saved)} channels",
             f"{ui.icon('cz_megaphone', '📣')}  **Announced in**  ›  " + (target_ch.mention if target_ch else "nowhere")]
    if failed:
        lines.append(f"-# {failed} channel(s) couldn't be changed (my role must be above them)")
    lines.append("-# Admins can still type  ·  `/maintenance mode:Off` opens everything again")
    return True, lines


async def turn_off(guild, actor):
    key = str(guild.id)
    entry = state.get(key)
    if entry is None:
        return False, "Maintenance is already **off**."
    why = f"Maintenance off by {actor}"
    restored, failed = 0, 0
    for cid, snap in list(entry["saved"].items()):
        ch = guild.get_channel(int(cid))
        if ch is None:
            continue
        ows = {}
        for tid, (kind, allow, deny) in snap.items():
            t = guild.get_role(int(tid)) if kind == "role" else guild.get_member(int(tid))
            if t is not None:
                ows[t] = discord.PermissionOverwrite.from_pair(discord.Permissions(allow), discord.Permissions(deny))
        try:
            await ch.edit(overwrites=ows, reason=why)
            restored += 1
        except discord.HTTPException:
            failed += 1
    if entry.get("msg"):
        ch = guild.get_channel(entry["msg"][0])
        try:
            msg = await ch.fetch_message(entry["msg"][1])
            await msg.edit(view=_card(guild, False, entry.get("reason"), entry["at"]))
        except (discord.HTTPException, AttributeError):
            pass
    took = _took(entry["at"])
    state.pop(key, None)
    _save()
    lines = [f"{ui.icon('cz_unlock', '🔓')}  **Opened**  ›  {restored} channels, permissions back as before",
             f"{ui.icon('cz_timer', '⏱️')}  **Maintenance took**  ›  {took}"]
    if failed:
        lines.append(f"-# {failed} channel(s) couldn't be restored, check them by hand")
    return True, lines


@app_commands.command(name="maintenance", description="Server owner: lock every channel for maintenance, or open it again")
@app_commands.describe(mode="On = lock everything and announce · Off = open everything again",
                       reason="Optional: what you're working on (shown in the announcement)",
                       announce="Where to post the notice (empty = your announcement channel)")
@app_commands.choices(mode=[app_commands.Choice(name="On", value="on"), app_commands.Choice(name="Off", value="off")])
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
async def maintenance_cmd(inter: discord.Interaction, mode: app_commands.Choice[str],
                          reason: app_commands.Range[str, 1, 200] = None,
                          announce: discord.TextChannel = None):
    if inter.user.id != inter.guild.owner_id:
        return await inter.response.send_message(embed=ui.error_card(
            "Only the **server owner** can use maintenance mode."), ephemeral=True)
    await inter.response.defer(ephemeral=True, thinking=True)
    if mode.value == "on":
        ok, result = await turn_on(inter.guild, inter.user, reason, announce)
    else:
        ok, result = await turn_off(inter.guild, inter.user)
    if not ok:
        return await inter.followup.send(embed=ui.error_card(result), ephemeral=True)
    title = "Maintenance On" if mode.value == "on" else "Maintenance Off"
    await inter.followup.send(embed=ui.done_card("cz_gear" if mode.value == "on" else "cz_ok",
                                                 "⚙️" if mode.value == "on" else "✅", title, result, inter.user),
                              ephemeral=True)


def setup(bot):
    global _bot
    if getattr(bot, "_chill_maintenance", False):
        return
    bot._chill_maintenance = True
    _bot = bot
    _load()
    bot.tree.add_command(maintenance_cmd)
    print(f"🛠️ Maintenance mode ready ({len(state)} on).")
