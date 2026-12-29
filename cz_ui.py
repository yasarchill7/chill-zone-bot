"""Shared look for the CHILL ZONE control panels (Security Center, AutoMod Center).

Premium text helpers and neon emoji lookups. bot.py sets bot._cz_neon to the dict of
uploaded neon emojis, so icons appear as soon as they are ready and fall back to
normal emojis before that.
"""
import discord

BLUE = discord.Color.from_rgb(64, 140, 255)
GREEN = discord.Color.from_rgb(57, 220, 120)
RED = discord.Color.from_rgb(235, 60, 80)

_bot = None


def bind(bot):
    global _bot
    _bot = bot


def _neon():
    return getattr(_bot, "_cz_neon", None) or {}


def icon(name, fallback):
    """Neon emoji as text (for embeds)."""
    emoji = _neon().get(name)
    return str(emoji) if emoji else fallback


def emoji(name, fallback):
    """Neon emoji object (for buttons and menus)."""
    return _neon().get(name) or fallback


def _shift(text, upper, lower, digit):
    out = []
    for ch in text:
        if "A" <= ch <= "Z":
            out.append(chr(upper + ord(ch) - 65))
        elif "a" <= ch <= "z":
            out.append(chr(lower + ord(ch) - 97))
        elif "0" <= ch <= "9":
            out.append(chr(digit + ord(ch) - 48))
        else:
            out.append(ch)
    return "".join(out)


def fancy(text):                      # 𝗕𝗢𝗟𝗗 𝗦𝗔𝗡𝗦
    return _shift(text, 0x1D5D4, 0x1D5EE, 0x1D7EC)


_SMALL = dict(zip("abcdefghijklmnopqrstuvwxyz", "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡxʏᴢ"))


def tiny(text):                       # ꜱᴍᴀʟʟ ᴄᴀᴘꜱ
    return "".join(_SMALL.get(ch, ch) for ch in text.lower())


def state(on):
    """Neon switch + ON/OFF."""
    return f"{icon('cz_on', '🟢')} `ON`" if on else f"{icon('cz_off', '🔴')} `OFF`"


def footer(embed, text):
    if _bot is not None and _bot.user:
        embed.set_footer(text=text, icon_url=_bot.user.display_avatar.url)
    else:
        embed.set_footer(text=text)
    return embed


def done_card(icon_name, fallback, title, lines, user, color=None, foot="CHILL ZONE"):
    """Small premium confirmation card:  <icon> 𝗧𝗜𝗧𝗟𝗘 / details / Changed by."""
    body = [f"{icon(icon_name, fallback)}  **{fancy(title)}**"]
    body += [line for line in lines if line]
    body += ["-# ⠀", f"{icon('cz_user', '👤')}  Changed by  **{user.name}**"]
    return footer(discord.Embed(description="\n".join(body), color=color or BLUE), foot)


def error_card(text):
    return discord.Embed(description=f"{icon('cz_error', '❌')}  **{text}**", color=RED)


def parse_int(text, low, high, name):
    """Number from a modal box, or raise ValueError with a friendly message."""
    try:
        value = int(str(text).strip())
    except ValueError:
        raise ValueError(f"{name} must be a number")
    if not low <= value <= high:
        raise ValueError(f"{name} must be between {low} and {high}")
    return value


def config_locked(inter):
    """True when Owner Lock is on in this server and this member is not the owner or whitelisted.
    Security sets bot._cz_config_lock; before it loads nothing is locked."""
    check = getattr(_bot, "_cz_config_lock", None)
    try:
        return bool(check and inter.guild and check(inter.guild, inter.user))
    except Exception:
        return False


LOCKED_TEXT = "Owner Lock is on: only the server owner and whitelisted members can change the bot's settings."


ACCENTS = {}                            # guild id -> Colour (theme colour set in /botprofile)


def accent(guild_or_id, default=None):
    """This server's theme colour (falls back to CHILL ZONE blue)."""
    gid = getattr(guild_or_id, "id", guild_or_id)
    return ACCENTS.get(gid) or default or BLUE


# ------------------------------------------------------------------ one clean card style for everything
def row(icon_name, fallback, label, value):
    """One neat line:  <icon>  **Label**  ›  `value`"""
    return f"{icon(icon_name, fallback)}  **{label}**  ›  `{value}`"


def onoff_row(icon_name, fallback, label, on):
    return f"{icon(icon_name, fallback)}  **{label}**  ›  " + (
        f"{icon('cz_on', '🟢')} `ON`" if on else f"{icon('cz_off', '🔴')} `OFF`")


def neon_view(guild, icon_name, fallback, title, subtitle=None, blocks=(), footer=None, accessory=None,
              color=None, timeout=300):
    """Components V2 card in the CHILL ZONE panel style.

    blocks: text (str), None for a divider, or any discord.ui item (ActionRow, Section…).
    accessory: a Button for the top right (default: the bot's avatar).
    """
    view = discord.ui.LayoutView(timeout=timeout)
    box = discord.ui.Container(accent_colour=color or accent(guild))
    head = discord.ui.TextDisplay(f"## {icon(icon_name, fallback)}  {fancy(title)}"
                                  + (f"\n-# {tiny(subtitle)}" if subtitle else ""))
    if accessory is not None:
        box.add_item(discord.ui.Section(head, accessory=accessory))
    elif _bot is not None and _bot.user:
        box.add_item(discord.ui.Section(head, accessory=discord.ui.Thumbnail(_bot.user.display_avatar.url)))
    else:
        box.add_item(head)
    box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.large))
    for b in blocks:
        if b is None:
            box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
        elif isinstance(b, str):
            if b.strip():
                box.add_item(discord.ui.TextDisplay(b))
        else:
            box.add_item(b)
    if footer:
        box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
        box.add_item(discord.ui.TextDisplay(f"-# {footer}"))
    view.add_item(box)
    return view


async def send_view(interaction, view, ephemeral=False):
    if interaction.response.is_done():
        return await interaction.followup.send(view=view, ephemeral=ephemeral)
    return await interaction.response.send_message(view=view, ephemeral=ephemeral)
