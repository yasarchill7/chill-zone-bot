"""Neon look for every Fun & Games card.

fun.py has hundreds of normal emojis inside its texts (games, love, actions, memes).
Instead of rewriting each line, everything that leaves fun.py goes through here:

  * embed text   -> each normal emoji becomes its neon icon (or is dropped when there is no good match)
  * buttons      -> the button's emoji becomes the neon one, emojis inside labels are removed
  * menus        -> option emojis become neon, labels and placeholders are cleaned
  * titles, footers, modal titles -> emojis removed (Discord can't show custom emojis there)

Card suits (♠ ♥ ♦ ♣) and text stars (★ ☆) are kept: they are text, not emoji pictures.
"""
import re

import discord

import cz_ui

# emoji (without the FE0F variation mark or skin tone) -> neon icon name.  None = drop it.
_MAP = {
    # results
    "🏆": "cz_trophy", "🥇": "cz_gold", "🥈": "cz_silver", "🥉": "cz_bronze", "👑": "cz_crown",
    "✅": "cz_ok", "✔": "cz_ok", "👍": "cz_ok", "☑": "cz_ok",
    "❌": "cz_x", "✖": "cz_x", "🚫": "cz_block", "🙅": "cz_x", "⛔": "cz_block",
    "⭕": "cz_o",
    "⏰": "cz_timer", "⏳": "cz_timer", "⏱": "cz_timer", "🕒": "cz_timer", "⌛": "cz_timer",
    "🤝": "cz_people", "👥": "cz_people", "👤": "cz_user", "🙋": "cz_user", "🤖": "cz_robot",
    "🎉": "cz_spark", "🥳": "cz_spark", "🎊": "cz_spark", "✨": "cz_spark", "💫": "cz_spark",
    "⭐": "cz_star", "🌟": "cz_star", "💯": "cz_star", "🥠": "cz_star",
    "🔥": "cz_fire", "⚡": "cz_bolt", "💥": "cz_boom", "💣": "cz_bomb", "⚔": "cz_sword", "🗡": "cz_sword",
    "🎯": "cz_target", "🎮": "cz_game", "🕹": "cz_game", "🎲": "cz_dice", "🎰": "cz_coin", "🪙": "cz_coin",
    "🎱": "cz_question", "❓": "cz_question", "❔": "cz_question", "🤔": "cz_question", "💭": "cz_question",
    "🧠": "cz_question", "💡": "cz_info", "ℹ": "cz_info", "🔍": "cz_question", "🔎": "cz_question",
    "🏁": "cz_flag", "🚩": "cz_flag", "🪜": "cz_ladder", "🐍": "cz_snake",
    "🚢": "cz_ship", "⚓": "cz_ship", "🌊": "cz_wave",
    "🃏": "cz_cards", "🂠": "cz_cards", "🎴": "cz_cards",
    "🔢": "cz_hash", "🔤": "cz_chars", "⌨": "cz_chars", "✍": "cz_pencil", "✏": "cz_pencil",
    "📝": "cz_pencil", "🔗": "cz_link", "🔒": "cz_lock", "🔓": "cz_unlock", "⚙": "cz_gear", "🔄": "cz_reset",
    "🔁": "cz_loop", "🔔": "cz_bolt", "📣": "cz_megaphone", "📢": "cz_megaphone", "🎧": "cz_headset",
    "🎵": "cz_headset", "🎶": "cz_headset", "📈": "cz_gauge", "📊": "cz_gauge", "🖼": "cz_image",
    "📸": "cz_camera", "🧱": "cz_block", "⏹": "cz_stop", "▶": "cz_play", "⏸": "cz_pause",
    "⬅": "cz_left", "➡": "cz_right", "⬆": "cz_up", "⬇": "cz_down", "↩": "cz_left",
    "📅": "cz_timer", "🗓": "cz_timer", "📘": "cz_scroll", "📖": "cz_scroll", "📚": "cz_scroll",
    "📜": "cz_scroll", "📄": "cz_scroll", "💎": "cz_boost", "😂": "cz_smile", "🤣": "cz_smile",
    "🎭": "cz_smile", "🙂": "cz_smile", "😄": "cz_smile", "😃": "cz_smile", "😁": "cz_smile",
    # love
    "❤": "cz_heart", "💖": "cz_heart", "💕": "cz_heart", "💗": "cz_heart", "💞": "cz_heart",
    "💓": "cz_heart", "💘": "cz_heart", "💝": "cz_heart", "💌": "cz_heart", "😍": "cz_heart",
    "🥰": "cz_heart", "😘": "cz_heart", "😚": "cz_heart", "💋": "cz_heart", "🫂": "cz_heart",
    "🤗": "cz_heart", "💑": "cz_heart", "💏": "cz_heart", "💒": "cz_ring", "💍": "cz_ring",
    "💔": "cz_heartbreak", "🥀": "cz_heartbreak", "🌹": "cz_rose", "💐": "cz_rose", "🌸": "cz_rose",
    "🌷": "cz_rose", "🎁": "cz_gift", "🎂": "cz_gift", "🍰": "cz_gift",
    # actions
    "🫳": "cz_heart", "👉": "cz_spark", "👋": "cz_spark", "🙌": "cz_spark", "😬": "cz_bolt",
    "🤭": "cz_smile", "🔨": "cz_gavel", "👊": "cz_bolt", "🦵": "cz_bolt", "🚀": "cz_bolt",
    "😭": "cz_heartbreak", "😢": "cz_heartbreak", "💃": "cz_spark", "😳": "cz_heart", "😴": "cz_timer",
    "😊": "cz_smile", "😉": "cz_smile", "🤦": "cz_x", "🤷": "cz_question", "🫡": "cz_star",
    "😤": "cz_fire", "🏃": "cz_right", "🏋": "cz_bolt", "😏": "cz_heart",
    # board pieces (short names keep long boards under Discord's size limit)
    "🔴": "zr", "🟡": "zy", "🔵": "zu", "🟢": "zg", "🟣": "zp", "⚫": "ze", "⚪": "ze",
    "⬛": "zd", "⬜": "zl", "🟦": "zu", "🟥": "zr", "🟩": "zg", "🟨": "zy",
    # slots
    "🍒": "cz_cherry", "🍋": "cz_coin", "🍇": "cz_heart", "7️⃣": "cz_crown",
    # truth or dare, would you rather, blackjack
    "😇": "cz_question", "😈": "cz_fire", "🅰": "zu", "🅱": "zr", "➕": "cz_cards", "😎": "cz_star",
    # rock paper scissors
    "✊": "cz_rock", "✋": "cz_paper", "✌": "cz_scissors",
}
_KEEP = set("♠♥♦♣★☆✓✦✧❯❮➜")

_EMOJI = re.compile(
    "(?:[0-9#*]\ufe0f?\u20e3)"                                       # keycaps 1️⃣
    "|(?:[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\u2300-\u23FF\u2139\u2122\u3030\u303D]"
    "(?:\ufe0f|[\U0001F3FB-\U0001F3FF])*"
    "(?:\u200d[\U0001F000-\U0001FAFF\u2600-\u27BF\u2640\u2642](?:\ufe0f|[\U0001F3FB-\U0001F3FF])*)*)"
)


def _key(raw):
    if "\u20e3" in raw:
        return raw.replace("\ufe0f", "").replace("\u20e3", "") + "\ufe0f\u20e3"
    base = re.sub("[\ufe0f\U0001F3FB-\U0001F3FF]", "", raw.split("\u200d")[0])
    return base


def _target(raw):
    return _MAP.get(_key(raw))


def _keep(raw):
    return raw in _KEEP      # plain suit / star with no emoji mark


def neon(text):
    """Normal emojis -> neon icons (for embed descriptions, fields and text displays). Code blocks stay as they are."""
    if not text:
        return text
    if "```" in text:
        parts = text.split("```")
        return "```".join(p if i % 2 else _neon_part(p) for i, p in enumerate(parts))
    return _neon_part(text)


def _neon_part(text):
    if not text:
        return text

    def swap(m):
        raw = m.group(0)
        if _keep(raw):
            return raw
        name = _target(raw)
        return cz_ui.icon(name, "") if name else ""
    out = _EMOJI.sub(swap, text)
    out = re.sub(r"(^|\n)[ \t]+(?=\S)", r"\1", out)                 # line started with a dropped emoji
    out = re.sub(r"(?<=\S)[ \t]{3,}(?=\S)", "  ", out)              # double gap left in the middle
    out = re.sub(r"[ \t]+(?=\n|$)", "", out)
    out = re.sub(r"\(\s*\)", "", out)
    return out


def strip(text):
    """Remove emojis completely. Can return an empty string."""
    if not text:
        return text
    out = _EMOJI.sub(lambda m: m.group(0) if _keep(m.group(0)) else "", text)
    return re.sub(r"[ \t]{2,}", " ", out).strip()


def plain(text):
    """Remove emojis (titles, footers, labels: custom emojis can't show there). Never returns empty."""
    return strip(text) or (text.strip() if text else text)


def emoji_for(raw):
    """Neon emoji object for a normal emoji (buttons, menus, reactions). Falls back to a sparkle."""
    name = _target(raw) if isinstance(raw, str) else None
    return cz_ui.emoji(name or "cz_spark", raw)


# ---------------------------------------------------------------- embeds -----
class NeonEmbed(discord.Embed):
    __slots__ = ()

    def to_dict(self):
        d = super().to_dict()
        if d.get("description"):
            d["description"] = neon(d["description"])[:4096]
        if d.get("title"):
            d["title"] = plain(d["title"])
        for f in d.get("fields", []):
            f["name"] = neon(f.get("name", "")) or "\u200b"
            f["value"] = neon(f.get("value", "")) or "\u200b"
        if d.get("footer", {}).get("text"):
            d["footer"]["text"] = plain(d["footer"]["text"])
        if d.get("author", {}).get("name"):
            d["author"]["name"] = plain(d["author"]["name"])
        return d


def as_neon(obj):
    if isinstance(obj, discord.Embed) and not isinstance(obj, NeonEmbed):
        obj.__class__ = NeonEmbed
    return obj


class UI:
    """Stand-in for cz_ui inside fun.py: same functions, but any card it builds comes out neon."""
    def __getattr__(self, name):
        value = getattr(cz_ui, name)
        if not callable(value) or isinstance(value, type):
            return value

        def wrapped(*args, **kwargs):
            return as_neon(value(*args, **kwargs))
        return wrapped


# ---------------------------------------------------------------- views ------
def _fix_partial(e):
    """Return a neon emoji for a unicode PartialEmoji / str, or the same thing if it's already custom."""
    if e is None:
        return None
    if isinstance(e, str):
        return emoji_for(e)
    if isinstance(e, discord.PartialEmoji) and e.id is None and e.name:
        return emoji_for(e.name)
    return e


def fix_item(item):
    if isinstance(item, discord.ui.Button):
        label = item.label
        if label and _EMOJI.search(label):
            first = next((m.group(0) for m in _EMOJI.finditer(label) if not _keep(m.group(0))), None)
            item.label = strip(label) or None
            if item.emoji is None and first:
                item.emoji = emoji_for(first)
            if not item.label and item.emoji is None:
                item.label = "\u200b"
        if item.emoji is not None:
            item.emoji = _fix_partial(item.emoji)
    elif isinstance(item, discord.ui.Select):
        if getattr(item, "placeholder", None):
            item.placeholder = plain(item.placeholder)
        for opt in getattr(item, "options", []) or []:
            if opt.label and _EMOJI.search(opt.label):
                first = next((m.group(0) for m in _EMOJI.finditer(opt.label) if not _keep(m.group(0))), None)
                opt.label = (strip(opt.label) or "Option")[:100]
                if opt.emoji is None and first:
                    opt.emoji = emoji_for(first)
            if opt.description:
                opt.description = plain(opt.description)[:100]
            if opt.emoji is not None:
                opt.emoji = _fix_partial(opt.emoji)
    elif isinstance(item, discord.ui.TextDisplay):
        item.content = neon(item.content)


def _patch(cls):
    if getattr(cls, "_cz_neon", False) or "to_components" not in dir(cls):
        return
    original = cls.to_components

    def to_components(self, *args, **kwargs):
        try:
            walk = self.walk_children() if hasattr(self, "walk_children") else self.children
            for child in list(walk):
                fix_item(child)
        except Exception as error:      # never block a game because of looks
            print(f"[fun neon] {type(self).__name__}: {error!r}")
        return original(self, *args, **kwargs)
    cls.to_components = to_components
    cls._cz_neon = True


def patch_views(namespace):
    """Give every View / LayoutView class defined in a module the neon look."""
    for value in list(namespace.values()):
        if isinstance(value, type) and issubclass(value, (discord.ui.View, discord.ui.LayoutView)) \
                and value not in (discord.ui.View, discord.ui.LayoutView):
            _patch(value)
    for value in list(namespace.values()):
        if isinstance(value, type) and issubclass(value, discord.ui.Modal) and value is not discord.ui.Modal:
            _patch_modal(value)


def _patch_modal(cls):
    if getattr(cls, "_cz_neon", False):
        return
    original = cls.__init__

    def __init__(self, *args, **kwargs):
        original(self, *args, **kwargs)
        try:
            self.title = plain(self.title)
        except Exception:
            pass
    cls.__init__ = __init__
    cls._cz_neon = True


class View(discord.ui.View):
    """Plain view with the neon look (for views built inline)."""


_patch(View)
