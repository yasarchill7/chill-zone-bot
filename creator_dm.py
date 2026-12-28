"""Every DM the bot sends to its creator, in one neon style.

    ┃ <neon icon>  𝗧𝗜𝗧𝗟𝗘                         [bot avatar]
    ┃ -# subtitle
    ┃ ──────────────
    ┃ <icon>  **Label**  ┃  value
    ┃ ──────────────
    ┃ -# note · CHILL ZONE • <time>

Use send(...) for any new creator DM so they all look the same.
"""
import time

import discord

import cz_ui as ui

CREATOR_ID = 796999898120585227
NEON_BLUE = 0x3DA9FF
NEON_GREEN = 0x39DC78
NEON_PINK = 0xFF3D9A
NEON_ORANGE = 0xFFA63D
NEON_RED = 0xFF3D5A
NEON_PURPLE = 0x9B5CFF

_bot = None
_last = {}


def bind(bot):
    global _bot
    _bot = bot
    ui.bind(bot)


def _view(icon_name, fallback, title, subtitle, rows, note, color, kind):
    view = discord.ui.LayoutView(timeout=None)
    box = discord.ui.Container(accent_colour=discord.Colour(color))
    head = discord.ui.TextDisplay(f"## {ui.icon(icon_name, fallback)}  {ui.fancy(title.upper())}\n"
                                  f"-# {ui.tiny(subtitle)}" if subtitle else
                                  f"## {ui.icon(icon_name, fallback)}  {ui.fancy(title.upper())}")
    avatar = _bot.user.display_avatar.url if _bot and _bot.user else None
    box.add_item(discord.ui.Section(head, accessory=discord.ui.Thumbnail(avatar)) if avatar else head)
    box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
    lines = []
    for r in rows:
        if isinstance(r, str):
            lines.append(r)
        else:
            ic, fb, label, value = r
            lines.append(f"{ui.icon(ic, fb)}  **{label}**  ┃  {value}")
    if lines:
        box.add_item(discord.ui.TextDisplay("\n".join(lines)))
    box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
    foot = f"-# {ui.icon('cz_spark', '✨')} CHILL ZONE  •  {kind}  •  <t:{int(time.time())}:f>"
    box.add_item(discord.ui.TextDisplay((f"{note}\n" if note else "") + foot))
    view.add_item(box)
    return view


async def send(icon_name, fallback, title, subtitle=None, rows=(), note=None, color=NEON_BLUE, kind="Alert",
               cooldown_key=None, cooldown=0):
    """Neon DM to the creator. With cooldown_key, at most once per `cooldown` seconds."""
    if _bot is None:
        return False
    if cooldown_key is not None:
        if time.time() - _last.get(cooldown_key, 0) < cooldown:
            return False
        _last[cooldown_key] = time.time()
    try:
        user = _bot.get_user(CREATOR_ID) or await _bot.fetch_user(CREATOR_ID)
        await user.send(view=_view(icon_name, fallback, title, subtitle, list(rows), note, color, kind))
        return True
    except Exception as exc:
        print(f"[creator_dm] couldn't DM the creator: {type(exc).__name__}: {exc}")
        return False


PERM_NAMES = ("administrator", "manage_channels", "manage_roles", "move_members", "mute_members",
              "deafen_members", "send_messages", "embed_links", "view_channel", "connect", "speak",
              "moderate_members", "ban_members", "kick_members", "manage_messages")


async def permission_problem(guild, what, channel=None, error=None):
    """Something failed with Missing Permissions: tell the creator what and why (max every 30 min per server)."""
    me = guild.me
    where = channel or guild
    try:
        perms = where.permissions_for(me) if channel is not None else me.guild_permissions
    except Exception:
        perms = me.guild_permissions
    missing = [n.replace("_", " ").title() for n in PERM_NAMES[1:] if not getattr(perms, n, True)]
    roles = [r for r in me.roles[1:]]
    quarantined = any("quarantine" in r.name.lower() for r in roles)
    stripped = len(roles) == 0 or (len(roles) == 1 and quarantined)
    if quarantined:
        why = "My roles were taken: I have a **Quarantine** role (most likely **Wick**). Unquarantine me and whitelist me in Wick."
    elif stripped:
        why = "I have **no roles** in this server any more. Someone (or a security bot) removed them."
    elif missing:
        why = "My role is missing some permissions, or a channel blocks me."
    else:
        why = "Discord said Missing Permissions. Check that my role is above the roles/channels I manage."
    rows = [("cz_server", "🏠", "Server", f"{guild.name}"),
            ("cz_warn", "⚠️", "What failed", what),
            ("cz_crown", "🎭", "My roles", ", ".join(r.name for r in roles)[:300] or "none")]
    if channel is not None:
        rows.append(("cz_hash", "#️⃣", "Where", getattr(channel, "mention", str(channel))))
    if missing:
        rows.append(("cz_lock", "🔒", "Missing", ", ".join(missing)[:400]))
    rows.append(("cz_info", "ℹ️", "Why", why))
    await send("cz_shield", "🛡️", "Permission problem", "something didn't work in a server",
               rows, "-# I'll tell you at most once every 30 minutes per server.", NEON_ORANGE,
               "Permission alerts", cooldown_key=("perm", guild.id), cooldown=1800)
