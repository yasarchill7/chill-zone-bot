"""Quick commands for slash commands: type the word in chat, the slash command runs.

    hug @user · slap @user · kiss @user · cry · dance · blush · roast @user · 8ball question
    whitelist · antibot on · antispam off · security · logs · announce · avatar @user …

Who: the server owner, admins, and the bot's creator. Every command still checks the same
permissions as its slash version, so the creator gets fun / music / info everywhere, while
moderation and settings in a server still need real permissions there.

Plain chat stays safe: a word only fires when it is typed alone, or followed by the kind of thing
the command needs (a @mention, on/off, a number). "dance pannalama" is just chat.
"""
import asyncio
import inspect
import re
import time

import discord
from discord import app_commands

CREATOR_ID = 796999898120585227
NO_PINGS = discord.AllowedMentions.none()
_bot = None

# word -> (slash path, mode)
#   exact  : only the word alone            target : needs a @mention
#   either : alone or with @mentions        text   : anything may follow
QUICK = {}


def _add(words, path, mode):
    for w in words.split():
        QUICK[w] = (path, mode)


# ---- fun: actions with GIFs (need someone) ----
for _w in ("hug pat poke slap highfive bite tickle bonk punch yeet").split():
    _add(_w, ("act", _w), "target")
for _w in ("kiss cuddle handhold blowkiss carry feed peck").split():
    _add(_w, ("love", _w), "target")
# ---- fun: actions alone (only the word by itself) ----
for _w in ("cry dance laugh blush wink facepalm shrug thumbsup salute tableflip").split():
    _add(_w, ("act", _w), "either")
_add("wave", ("act", "wave"), "either")
# ---- fun ----
_add("roast", ("fun", "roast"), "target")
_add("ship", ("fun", "ship"), "target")
_add("8ball", ("fun", "8ball"), "text")
_add("coinflip flip", ("fun", "coinflip"), "exact")
_add("dice roll", ("fun", "dice"), "exact")
_add("joke", ("fun", "joke"), "exact")
_add("truth", ("fun", "truth"), "exact")
_add("dare", ("fun", "dare"), "exact")
_add("wyr", ("fun", "wyr"), "exact")
_add("tod", ("fun", "tod"), "exact")
_add("nhie", ("fun", "nhie"), "exact")
_add("fortune", ("fun", "fortune"), "exact")
_add("mostlikely", ("fun", "mostlikely"), "exact")
_add("meme", ("meme",), "exact")
_add("avatar av pfp", ("fun", "avatar"), "either")
_add("flirt", ("love", "flirt"), "target")
_add("compliment", ("love", "compliment"), "target")
_add("propose", ("love", "propose"), "target")
_add("lovecard", ("love", "profile"), "either")
# ---- info ----
_add("userinfo ui whois", ("userinfo",), "either")
_add("rank", ("rank",), "either")
_add("lb", ("level", "leaderboard"), "exact")
_add("serverstats", ("stats", "server"), "exact")
_add("mystats", ("stats", "me"), "either")
_add("vcnow", ("stats", "vcnow"), "exact")
_add("invites", ("stats", "invites"), "either")
_add("invite", ("invite",), "exact")
_add("modstats", ("modstats",), "either")
# ---- music extras ----
_add("radio fm", ("radio",), "text")
_add("filter", ("filter",), "exact")
_add("replay", ("replay",), "exact")
_add("songinfo", ("songinfo",), "exact")
_add("liked", ("liked",), "exact")
# ---- panels and settings ----
_add("whitelist wl", ("whitelist",), "either")
_add("antibot", ("anti_bot",), "text")
_add("blacklist bl", ("blacklist",), "either")
_add("blockedwords", ("blockedwords",), "exact")
_add("antispam", ("anti_spam",), "text")
_add("antiraid", ("antiraid", "status"), "exact")
_add("antinuke", ("antinuke", "status"), "exact")
_add("punishment", ("punishment",), "exact")
_add("backup", ("backup_server",), "exact")
_add("security", ("security", "setup"), "exact")
_add("logs", ("logs", "setup"), "exact")
_add("announce", ("announce", "post"), "either")
_add("automod", ("automod", "setup"), "exact")
_add("modsetup", ("mod", "setup"), "exact")
_add("adminsetup", ("admin", "setup"), "exact")
_add("staffsetup", ("staff", "setup"), "exact")
_add("tickets ticket", ("ticket", "setup"), "exact")
_add("selfroles", ("roles", "setup"), "exact")
_add("tempvoice", ("tempvoice", "panel"), "exact")
_add("levels", ("level", "setup"), "exact")
_add("bumpsetup", ("bump", "setup"), "exact")
_add("bumplb", ("bump", "leaderboard"), "exact")
_add("goodbye", ("welcome", "leave"), "exact")
_add("boostsetup", ("welcome", "boost"), "exact")
_add("invitetracker", ("welcome", "invitetracker"), "exact")
_add("botprofile studio", ("bot", "studio"), "exact")
_add("servertools tools", ("servertools",), "exact")
_add("musicsettings", ("music", "settings"), "exact")
_add("birthdays", ("birthday", "list"), "exact")
_add("verification verify", ("verification", "setup"), "exact")
_add("counters statschannels", ("counters", "setup"), "exact")
_add("lockdown", ("lockdown",), "text")
_add("template templates", ("template", "preset"), "text")
_add("afk", ("afk",), "text")
_add("vcstatus", ("vcstatus",), "exact")
# ---- more music ----
_add("jump", ("jump",), "text")
_add("movesong", ("movesong",), "text")
_add("removedupes dedupe", ("removedupes",), "exact")
# ---- games ----
for _w, _g in (("ttt", "tictactoe"), ("tictactoe", "tictactoe"), ("connect4", "connect4"), ("c4", "connect4"),
               ("rps", "rps"), ("memory", "memory"), ("snakeladder", "snakeladder"), ("quizbattle", "quizbattle")):
    _add(_w, ("game", _g), "either")
for _w, _g in (("trivia", "trivia"), ("hangman", "hangman"), ("typerace", "typerace"), ("scramble", "scramble"),
               ("guessnumber", "guess"), ("battleship", "battleship"), ("wordchain", "wordchain"),
               ("minesweeper", "minesweeper"), ("2048", "2048"), ("blackjack", "blackjack"), ("bj", "blackjack"),
               ("higherlower", "higherlower"), ("hilo", "higherlower"), ("reaction", "reaction"), ("slots", "slots"),
               ("gamelb", "leaderboard")):
    _add(_w, ("game", _g), "exact")
# ---- more love ----
_add("marry", ("love", "marry"), "target")
_add("crush", ("love", "crush"), "target")
_add("gift", ("love", "gift"), "target")
_add("divorce", ("love", "divorce"), "exact")
_add("breakup", ("love", "breakup"), "exact")
_add("date", ("love", "date"), "exact")
_add("anniversary", ("love", "anniversary"), "exact")
# ---- more stats ----
_add("topchat", ("stats", "messages"), "exact")
_add("topvc", ("stats", "voice"), "exact")
_add("joins", ("stats", "joins"), "exact")
_add("boosters", ("stats", "boosters"), "exact")
_add("topemojis", ("stats", "emojis"), "exact")
_add("musicstats", ("stats", "music"), "exact")
_add("whoinvited", ("stats", "whoinvited"), "target")
_add("invitecodes", ("stats", "invitecodes"), "exact")


# --------------------------------------------------------------------------- interaction stand-in
class _Response:
    def __init__(self, shim):
        self._s = shim
        self._done = False

    def is_done(self):
        return self._done

    async def defer(self, *, ephemeral=False, thinking=False, **_):
        self._done = True
        try:
            await self._s.channel.typing()
        except Exception:
            pass

    async def send_message(self, content=None, **kw):
        self._done = True
        return await self._s._send(content, **kw)

    async def edit_message(self, **kw):
        self._done = True
        return await self._s.edit_original_response(**kw)

    async def send_modal(self, modal):
        """A form can only open from a real click: post a button that opens it."""
        self._done = True
        shim = self._s
        view = discord.ui.View(timeout=300)
        btn = discord.ui.Button(label="Open the form", style=discord.ButtonStyle.primary, emoji="✍️")

        async def open_it(inter):
            if inter.user.id != shim.user.id:
                return await inter.response.send_message("This form is for the person who asked.", ephemeral=True)
            await inter.response.send_modal(modal)
        btn.callback = open_it
        view.add_item(btn)
        msg = await shim._send("-# Tap to fill it in:", view=view)
        return msg

    async def pong(self):
        self._done = True


class _Followup:
    def __init__(self, shim):
        self._s = shim

    async def send(self, content=None, *, wait=False, **kw):
        return await self._s._send(content, **kw)


class QuickInteraction:
    """Enough of discord.Interaction for slash command callbacks, driven by a chat message."""

    type = discord.InteractionType.application_command

    def __init__(self, message, command):
        self.message_source = message
        self.user = message.author
        self.guild = message.guild
        self.channel = message.channel
        self.client = self._client = _bot
        self.guild_id = message.guild.id if message.guild else None
        self.channel_id = message.channel.id
        self.id = message.id
        self.created_at = message.created_at
        self.locale = self.guild_locale = discord.Locale.american_english
        self.message = None
        self.data = {}
        self.extras = {}
        self.command = command
        self.namespace = app_commands.Namespace.__new__(app_commands.Namespace)
        self.permissions = message.channel.permissions_for(message.author)
        self.app_permissions = message.channel.permissions_for(message.guild.me) if message.guild else discord.Permissions.none()
        self.response = _Response(self)
        self.followup = _Followup(self)
        self._original = None
        self.token = ""
        self.application_id = _bot.application_id if _bot else None

    def is_expired(self):
        return False

    async def _send(self, content=None, *, ephemeral=False, delete_after=None, thinking=None, wait=None,
                    username=None, avatar_url=None, **kw):
        kw.setdefault("allowed_mentions", NO_PINGS)
        kw.pop("suppress_embeds", None)
        if kw.get("view") is None:
            kw.pop("view", None)
        if kw.get("file") is None:
            kw.pop("file", None)
        if not kw.get("files"):
            kw.pop("files", None)
        if kw.get("embed") is None:
            kw.pop("embed", None)
        if not kw.get("embeds"):
            kw.pop("embeds", None)
        if ephemeral and delete_after is None and "view" not in kw:
            delete_after = 30                        # private replies become short-lived in chat
        if self._original is None:
            try:
                msg = await self.message_source.reply(content, mention_author=False, delete_after=delete_after, **kw)
            except discord.HTTPException:
                msg = await self.channel.send(content, delete_after=delete_after, **kw)
            self._original = msg
            return msg
        return await self.channel.send(content, delete_after=delete_after, **kw)

    async def original_response(self):
        return self._original

    async def edit_original_response(self, **kw):
        kw.pop("ephemeral", None)
        if self._original is None:
            return await self._send(kw.pop("content", None), **{k: v for k, v in kw.items() if k != "attachments"})
        if kw.get("view") is None and "view" in kw and isinstance(self._original, discord.Message):
            pass
        return await self._original.edit(**kw)

    async def delete_original_response(self):
        if self._original is not None:
            try:
                await self._original.delete()
            except discord.HTTPException:
                pass


# --------------------------------------------------------------------------- finding and filling commands
def find_command(path):
    cmd = _bot.tree.get_command(path[0])
    for part in path[1:]:
        if not isinstance(cmd, app_commands.Group):
            return None
        cmd = cmd.get_command(part)
    return cmd if isinstance(cmd, app_commands.Command) else None


USER_RE = re.compile(r"^<@!?(\d{15,21})>$|^(\d{15,21})$")
CHANNEL_RE = re.compile(r"^<#(\d{15,21})>$")
ROLE_RE = re.compile(r"^<@&(\d{15,21})>$")
BOOL = {"on": True, "yes": True, "true": True, "enable": True, "1": True,
        "off": False, "no": False, "false": False, "disable": False, "0": False}
T = discord.AppCommandOptionType


def _wants_choice_object(cmd, name):
    try:
        ann = inspect.signature(cmd.callback).parameters[name].annotation
    except (KeyError, ValueError, TypeError):
        return False
    return "Choice" in str(ann)


async def fill_args(cmd, message, tokens):
    guild = message.guild
    tokens = list(tokens)
    kwargs, missing = {}, []
    params = list(cmd.parameters)
    string_params = [p for p in params if p.type == T.string and not p.choices]
    for p in params:
        value = None
        if p.type in (T.user, T.mentionable):
            for i, tok in enumerate(tokens):
                m = USER_RE.match(tok)
                if m:
                    uid = int(m.group(1) or m.group(2))
                    value = guild.get_member(uid)
                    if value is None:
                        try:
                            value = await guild.fetch_member(uid)
                        except discord.HTTPException:
                            value = None
                    tokens.pop(i)
                    break
        elif p.type == T.channel:
            for i, tok in enumerate(tokens):
                m = CHANNEL_RE.match(tok)
                if m:
                    value = guild.get_channel(int(m.group(1)))
                    tokens.pop(i)
                    break
        elif p.type == T.role:
            for i, tok in enumerate(tokens):
                m = ROLE_RE.match(tok)
                if m:
                    value = guild.get_role(int(m.group(1)))
                    tokens.pop(i)
                    break
        elif p.type in (T.integer, T.number):
            for i, tok in enumerate(tokens):
                if re.fullmatch(r"-?\d+(\.\d+)?", tok):
                    value = int(float(tok)) if p.type == T.integer else float(tok)
                    tokens.pop(i)
                    break
        elif p.type == T.boolean:
            for i, tok in enumerate(tokens):
                if tok.lower() in BOOL:
                    value = BOOL[tok.lower()]
                    tokens.pop(i)
                    break
        elif p.type == T.attachment:
            value = message.attachments[0] if message.attachments else None
        elif p.type == T.string and p.choices:
            pick = None
            for i, tok in enumerate(tokens):
                for c in p.choices:
                    if tok.lower() in (str(c.value).lower(), c.name.lower()):
                        pick = c
                        tokens.pop(i)
                        break
                if pick:
                    break
            if pick is None and p.required:
                pick = p.choices[0]                 # e.g. announce style: start with the first one
            if pick is not None:
                value = pick if _wants_choice_object(cmd, p.name) else pick.value
        elif p.type == T.string:
            if string_params and p is string_params[-1]:
                text = " ".join(tokens).strip()
                tokens = []
            else:
                text = tokens.pop(0) if tokens else ""
            value = text or None
        if value is None:
            if p.required:
                missing.append(p)
            continue
        kwargs[p.name] = value
    return kwargs, missing


def usage(word, cmd, missing):
    bits = []
    for p in missing:
        bits.append({T.user: "@user", T.mentionable: "@user", T.boolean: "on/off", T.channel: "#channel",
                     T.role: "@role", T.integer: "number", T.number: "number"}.get(p.type, p.name))
    slash = "/" + cmd.qualified_name
    return f"Use: `{word} {' '.join(bits)}`  ·  or `{slash}`"


async def can_run(cmd, inter):
    """Same rules as the slash command: its default permissions and its checks."""
    member = inter.user
    perms = inter.permissions
    node, needed = cmd, discord.Permissions.none()
    while node is not None:
        dp = getattr(node, "default_permissions", None)
        if dp is not None:
            needed |= dp
        node = getattr(node, "parent", None)
    if needed.value and not (member.id == inter.guild.owner_id or perms.administrator or perms >= needed):
        return "You need the same permissions as the slash command for this one."
    for check in list(cmd.checks) + list(getattr(cmd.parent, "checks", []) if cmd.parent else []):
        try:
            ok = await discord.utils.maybe_coroutine(check, inter)
        except app_commands.CheckFailure as exc:
            return str(exc) or "You can't use this one here."
        except Exception:
            return "You can't use this one here."
        if not ok:
            return "You can't use this one here."
    return None


def allowed(member):
    return (member.id == member.guild.owner_id or member.guild_permissions.administrator
            or member.id == CREATOR_ID)


def _quick_on(guild_id):
    try:
        import quickcmds
        return quickcmds.enabled(guild_id)
    except Exception:
        return True


def _taken(word):
    """Words quickcmds / music already handle stay theirs."""
    try:
        import quickcmds
        if word in quickcmds.RULE_FOR or word in quickcmds.ALIASES or word == "quick":
            return True
        import music_extras as mx
        return word in mx.MUSIC_WORDS or word in mx.MUSIC_ALIASES
    except Exception:
        return False


_cool = {}


async def on_message(message):
    if message.guild is None or message.author.bot or not isinstance(message.author, discord.Member):
        return
    raw = message.content.strip()
    if not raw or len(raw) > 500:
        return
    if raw[0] in "!.":
        raw = raw[1:]
    parts = raw.split()
    if not parts:
        return
    word = parts[0].lower()
    entry = QUICK.get(word)
    if entry is None or _taken(word):
        return
    path, mode = entry
    args = parts[1:]
    has_mention = any(USER_RE.match(a) and a.startswith("<@") for a in args)
    if mode == "exact" and args:
        return
    if mode == "target" and not has_mention:
        return
    if mode == "either" and args and not has_mention:
        return
    if mode == "text" and word in ("antibot", "antispam") and args and args[0].lower() not in BOOL:
        return
    if not allowed(message.author) or not _quick_on(message.guild.id):
        return
    key = (message.author.id, word)
    if time.time() - _cool.get(key, 0) < 2:
        return
    _cool[key] = time.time()
    cmd = find_command(path)
    if cmd is None:
        return
    inter = QuickInteraction(message, cmd)
    why_not = await can_run(cmd, inter)
    if why_not:
        return await message.reply(f"🚫 {why_not}", mention_author=False, delete_after=15, allowed_mentions=NO_PINGS)
    kwargs, missing = await fill_args(cmd, message, args)
    if missing:
        return await message.reply(f"ℹ️ {usage(word, cmd, missing)}", mention_author=False, delete_after=20,
                                   allowed_mentions=NO_PINGS)
    try:
        if cmd.binding is not None:
            await cmd.callback(cmd.binding, inter, **kwargs)
        else:
            await cmd.callback(inter, **kwargs)
    except app_commands.CheckFailure as exc:
        await message.reply(f"🚫 {exc or 'You cannot use this here.'}", mention_author=False, delete_after=15)
    except discord.Forbidden:
        try:
            await message.reply("🚫 I don't have permission for that here.", mention_author=False, delete_after=15)
        except discord.HTTPException:
            pass
        try:
            import creator_dm
            await creator_dm.permission_problem(message.guild, f"Quick command `{word}` by {message.author.display_name}",
                                                message.channel)
        except Exception:
            pass
    except Exception as exc:
        print(f"[quickbridge] {word} -> /{cmd.qualified_name} failed: {type(exc).__name__}: {exc}")
        try:
            await message.reply(f"⚠️ That one didn't work as a quick command, use `/{cmd.qualified_name}`.",
                                mention_author=False, delete_after=20)
        except discord.HTTPException:
            pass


def setup(bot):
    global _bot
    if getattr(bot, "_chill_quickbridge", False):
        return
    bot._chill_quickbridge = True
    _bot = bot
    bot.add_listener(on_message, "on_message")
    print(f"⚡ Quick bridge loaded: {len(QUICK)} slash commands as chat words.")
