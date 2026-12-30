"""VC Lock: lock a voice channel for the people already inside it.

/vc lock   (or the quick words `vc lock` / `vclock`)
  * the channel is hidden from everyone else, so nobody new can see or join it
  * everybody inside gets a temporary role, and that role can do everything people
    normally do in a VC: talk, stream (Go Live), watch streams, use the VC text chat,
    reactions, soundboard and activities
  * anyone a moderator drags in while it's locked gets the role too
/vc unlock (or `vc unlock` / `vcunlock`)
  * the channel's permissions go back exactly as they were, and the temporary role is deleted
  * it also unlocks by itself two minutes after the last person leaves

Nothing is lost on a restart: the old permissions are saved in vc_locks.json in the data folder.
"""
import asyncio
import json
import os
from pathlib import Path

import discord

import cz_ui as ui

_bot = None
FILE = (Path(os.environ["DATA_DIR"]) if os.environ.get("DATA_DIR") else Path(".")) / "vc_locks.json"
EMPTY_UNLOCK = 120                       # seconds after the last person leaves
locks = {}                               # channel id (str) -> {guild, role, saved, by}
_empty_tasks = {}

# everything a person normally does in a voice channel
INSIDE = dict(view_channel=True, connect=True, speak=True, stream=True, use_voice_activation=True,
              send_messages=True, read_message_history=True, embed_links=True, attach_files=True,
              add_reactions=True, use_external_emojis=True, use_soundboard=True, use_embedded_activities=True,
              use_application_commands=True)


def _load():
    global locks
    try:
        locks = json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        locks = {}


def _save():
    try:
        FILE.write_text(json.dumps(locks), encoding="utf-8")
    except OSError as e:
        print(f"[vclock] couldn't save: {e}")


def is_locked(channel):
    return channel is not None and str(channel.id) in locks


def _humans(channel):
    return [m for m in channel.members if not m.bot]


def _role(guild, entry):
    return guild.get_role(entry.get("role") or 0)


async def lock(channel, actor):
    """Lock. Returns (ok, lines or error text)."""
    guild = channel.guild
    me = guild.me
    if not me.guild_permissions.manage_channels or not me.guild_permissions.manage_roles:
        return False, "I need **Manage Channels** and **Manage Roles** to lock a VC."
    if is_locked(channel):
        return False, f"{channel.mention} is already locked. Use `/vc unlock` to open it."
    people = _humans(channel)
    if not people:
        return False, "Nobody is in that VC. Join it first, then lock it."
    reason = f"VC lock by {actor} ({actor.id})"

    # save the channel's permissions exactly as they are now
    saved = {}
    for target, ow in channel.overwrites.items():
        allow, deny = ow.pair()
        saved[str(target.id)] = ["role" if isinstance(target, discord.Role) else "member", allow.value, deny.value]

    try:
        role = await guild.create_role(name=f"🔒 {channel.name}"[:100], permissions=discord.Permissions.none(),
                                       colour=discord.Colour.from_rgb(0, 140, 255), reason=reason)
    except discord.HTTPException as e:
        return False, f"I couldn't make the VC role: {e.text or e.status}"

    mine = me.guild_permissions
    inside = {k: v for k, v in INSIDE.items() if mine.administrator or getattr(mine, k, False)}
    new = {}
    for target, ow in channel.overwrites.items():
        ow = discord.PermissionOverwrite.from_pair(*ow.pair())
        if isinstance(target, discord.Role) and target not in me.roles:
            ow.update(view_channel=False, connect=False)         # hidden for every other role
        new[target] = ow
    everyone = new.get(guild.default_role, discord.PermissionOverwrite())
    everyone.update(view_channel=False, connect=False)
    new[guild.default_role] = everyone
    new[role] = discord.PermissionOverwrite(**inside)
    bot_ow = new.get(me, discord.PermissionOverwrite())
    bot_ow.update(view_channel=True, connect=True, speak=True)     # music keeps working
    new[me] = bot_ow
    try:
        await channel.edit(overwrites=new, reason=reason)
    except discord.HTTPException as e:
        try:
            await role.delete(reason="VC lock failed")
        except discord.HTTPException:
            pass
        return False, f"I couldn't change {channel.mention}: {e.text or e.status}"

    locks[str(channel.id)] = {"guild": guild.id, "role": role.id, "saved": saved, "by": actor.id}
    _save()
    given = 0
    for m in people:
        try:
            await m.add_roles(role, reason=reason)
            given += 1
        except discord.HTTPException:
            pass
    return True, [f"{ui.icon('cz_lock', '🔒')}  **Channel**  ›  {channel.mention}",
                  f"{ui.icon('cz_people', '👥')}  **Inside**  ›  {given} got the VC role",
                  f"{ui.icon('cz_block', '🙈')}  **Everyone else**  ›  can't see or join",
                  "-# Inside: talk, stream, watch, chat as normal  ·  `/vc unlock` opens it",
                  f"-# Unlocks by itself {EMPTY_UNLOCK // 60} minutes after everyone leaves"]


async def unlock(channel, actor=None):
    """Unlock. Returns (ok, lines or error text)."""
    key = str(channel.id)
    entry = locks.get(key)
    if entry is None:
        return False, f"{channel.mention} isn't locked."
    guild = channel.guild
    reason = f"VC unlock by {actor} ({actor.id})" if actor else "VC unlock: everyone left"
    restored = {}
    for tid, (kind, allow, deny) in entry["saved"].items():
        target = guild.get_role(int(tid)) if kind == "role" else guild.get_member(int(tid))
        if target is not None:
            restored[target] = discord.PermissionOverwrite.from_pair(discord.Permissions(allow),
                                                                     discord.Permissions(deny))
    try:
        await channel.edit(overwrites=restored, reason=reason)
    except discord.HTTPException as e:
        return False, f"I couldn't restore {channel.mention}: {e.text or e.status}"
    role = _role(guild, entry)
    if role is not None:
        try:
            await role.delete(reason=reason)
        except discord.HTTPException:
            pass
    locks.pop(key, None)
    _save()
    task = _empty_tasks.pop(key, None)
    if task:
        task.cancel()
    return True, [f"{ui.icon('cz_unlock', '🔓')}  **Channel**  ›  {channel.mention}",
                  f"{ui.icon('cz_people', '👥')}  **Everyone**  ›  can see and join again",
                  "-# The VC role was removed and the old permissions are back"]


async def _cleanup_gone(key):
    entry = locks.pop(key, None)
    _save()
    if entry and _bot:
        g = _bot.get_guild(entry["guild"])
        role = _role(g, entry) if g else None
        if role:
            try:
                await role.delete(reason="VC lock: channel was deleted")
            except discord.HTTPException:
                pass


async def _unlock_if_still_empty(channel):
    try:
        await asyncio.sleep(EMPTY_UNLOCK)
        if is_locked(channel) and not _humans(channel):
            ok, _ = await unlock(channel)
            print(f"[vclock] {channel.guild.name} #{channel.name}: unlocked, everyone left ({ok})")
    except asyncio.CancelledError:
        pass
    finally:
        _empty_tasks.pop(str(channel.id), None)


async def on_voice(member, before, after):
    if member.bot:
        return
    # someone a moderator dragged in (or an admin who walked in) gets the role too
    if after.channel and is_locked(after.channel) and after.channel != before.channel:
        task = _empty_tasks.pop(str(after.channel.id), None)
        if task:
            task.cancel()
        role = _role(member.guild, locks[str(after.channel.id)])
        if role and role not in member.roles:
            try:
                await member.add_roles(role, reason="Joined a locked VC")
            except discord.HTTPException:
                pass
    # last person left: unlock after a short wait
    if before.channel and before.channel != after.channel and is_locked(before.channel) \
            and not _humans(before.channel) and str(before.channel.id) not in _empty_tasks:
        _empty_tasks[str(before.channel.id)] = asyncio.create_task(_unlock_if_still_empty(before.channel))


async def on_channel_delete(channel):
    if str(channel.id) in locks:
        await _cleanup_gone(str(channel.id))


async def on_ready():
    """After a restart: forget locks whose channel is gone, and unlock empty ones."""
    for key, entry in list(locks.items()):
        g = _bot.get_guild(entry["guild"])
        ch = g.get_channel(int(key)) if g else None
        if g is None:
            continue
        if ch is None:
            await _cleanup_gone(key)
        elif not _humans(ch) and key not in _empty_tasks:
            _empty_tasks[key] = asyncio.create_task(_unlock_if_still_empty(ch))


def card(ok, result, actor, title_on="VC Locked", title_off="VC Unlocked", locking=True):
    if not ok:
        return ui.error_card(result)
    return ui.done_card("cz_lock" if locking else "cz_unlock", "🔒" if locking else "🔓",
                        title_on if locking else title_off, result, actor)


def setup(bot):
    global _bot
    if getattr(bot, "_chill_vclock", False):
        return
    bot._chill_vclock = True
    _bot = bot
    _load()
    bot.add_listener(on_voice, "on_voice_state_update")
    bot.add_listener(on_channel_delete, "on_guild_channel_delete")
    bot.add_listener(on_ready, "on_ready")
    print(f"🔒 VC lock ready ({len(locks)} locked).")
