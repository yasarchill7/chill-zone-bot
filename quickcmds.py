"""CHILL ZONE Quick Commands: the server owner and admins type commands in chat, no slash and no prefix.

bot.py loads it with:
    import quickcmds
    quickcmds.setup_quickcmds(bot)

Only the server owner and members with Administrator can use them (admins limited in /admin setup are
blocked from the matching action). A leading ! or . also works ("!ban @user").
    timeout @user 10m reason      untimeout @user
    ban @user reason              unban <id>          kick @user reason
    clear 20  (or clear 20 @user) lock / unlock [#ch]  hide / unhide [#ch]
    slowmode 10s | off            nick @user name | reset
    role @user @role (add or remove)
    mute / unmute @user (server mute)   df / undf @user (server deafen)   mute here / df here      vckick @user      drag @user [#vc]
    warn @user reason             warnings @user      clearwarns @user
    join · leave · play <song> · skip · previous · pause · resume · stop · loop · autoplay
    queue · np · volume 50 · shuffle · clearqueue · remove 3 · 247
    quick on | off (owner)        quick  (shows this list)
"""
import json
import os
import re
from datetime import timedelta

import discord

import cz_ui as ui

DATA_FILE = "quickcmds.json"
NO_PINGS = discord.AllowedMentions.none()
CREATOR_ID = 796999898120585227
_bot = None
data = {}
RULE_FOR = {"timeout": "timeouts", "untimeout": "timeouts", "ban": "bans", "unban": "bans", "kick": "kicks",
            "clear": "delete_messages", "lock": "edit_channels", "unlock": "edit_channels", "hide": "edit_channels",
            "unhide": "edit_channels", "slowmode": "edit_channels", "nick": "nicknames", "role": "give_roles",
            "vcmute": "server_mutes", "vcunmute": "server_mutes", "vcdeafen": "server_mutes",
            "vcundeafen": "server_mutes", "vckick": "move_members", "drag": "move_members",
            "warn": "timeouts", "warnings": None, "invite": None, "clearwarns": "timeouts",
            "vc": "edit_channels", "vclock": "edit_channels", "vcunlock": "edit_channels"}
ALIASES = {"mute": "vcmute", "unmute": "vcunmute", "df": "vcdeafen", "deaf": "vcdeafen", "deafen": "vcdeafen", "vcdf": "vcdeafen",
           "undf": "vcundeafen", "undeaf": "vcundeafen", "undeafen": "vcundeafen", "vcundf": "vcundeafen",
           "to": "timeout", "untimeout": "untimeout", "uto": "untimeout", "purge": "clear", "nickname": "nick",
           "dc": "vckick", "disconnect": "vckick", "sm": "slowmode", "pull": "drag", "move": "drag", "warns": "warnings", "unwarn": "clearwarns",
           "b": "ban", "k": "kick", "t": "timeout"}
HELP = [
    ("cz_gauge", "📡", "ping", "help  ·  bot speed and the full command menu"),
    ("cz_timer", "⏱️", "timeout @user 10m reason", "untimeout @user"),
    ("cz_gavel", "🔨", "ban @user reason", "unban 1234…  ·  kick @user reason"),
    ("cz_trash", "🧹", "clear 20", "clear 20 @user"),
    ("cz_lock", "🔒", "lock  ·  unlock", "hide  ·  unhide  ·  add #channel to pick one"),
    ("cz_gauge", "🐢", "slowmode 10s", "slowmode off"),
    ("cz_name", "🏷️", "nick @user New Name", "nick @user reset"),
    ("cz_join", "🎭", "role @user @role", "adds it, or removes it if they have it"),
    ("cz_headset", "🎧", "mute @user  ·  unmute @user", "server mute  ·  `mute here` = everyone in your VC  ·  tag many: `mute @a @b`"),
    ("cz_speaker", "🔇", "df @user  ·  undf @user", "server deafen (also deaf / deafen / undeaf / undeafen)  ·  `df here`  ·  vckick @user"),
    ("cz_move", "🧲", "drag @user", "pulls them into your voice channel  ·  drag @user #vc  ·  drag all (everyone)  ·  drag all #vc"),
    ("cz_lock", "🔒", "vc lock  ·  vc unlock", "hide your VC from others · people inside keep stream & chat"),
    ("cz_warn", "⚠️", "warn @user reason", "warnings @user  ·  clearwarns @user"),
    ("cza_music", "🎵", "join  ·  leave  ·  play song name", "skip · previous · pause · resume · stop · loop · autoplay"),
    ("cz_list", "📋", "queue  ·  np  ·  volume 50", "shuffle · clearqueue · remove 3 · 247"),
    ("cz_heart", "🤗", "hug · slap · kiss · pat · bonk @user", "cry · dance · blush · laugh · wink (just the word)  ·  roast @user · ship @a @b · 8ball question"),
    ("cz_user", "👤", "avatar · userinfo · rank @user", "lb · invites · serverstats · meme · joke · truth · dare · flip · roll"),
    ("cz_shield", "🛡️", "whitelist @user · antibot on/off · antispam on/off", "security · antiraid · antinuke · punishment · backup · automod · logs"),
    ("cz_gear", "⚙️", "announce · tickets · selfroles · tempvoice", "levels · modsetup · adminsetup · staffsetup · tools · birthdays"),
]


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
            json.dump(data, f)
        os.replace(DATA_FILE + ".tmp", DATA_FILE)
    except OSError as exc:
        print(f"[quickcmds] couldn't save: {exc}")


def enabled(guild_id):
    return data.get(str(guild_id), True)


def allowed(member):
    return member.id == member.guild.owner_id or member.guild_permissions.administrator


def blocked_by_admin_guard(guild, member, action):
    try:
        import adminguard
    except Exception:
        return False
    rule = RULE_FOR.get(action)          # None for music: never blocked
    if not rule or adminguard.who_for(guild, member) != "admin":
        return False
    return adminguard.rule_on(guild, "admin", rule)


def parse_time(text, default=600):
    if not text:
        return default
    m = re.fullmatch(r"(\d+)\s*(s|sec|m|min|h|hr|d|day|w)?s?", text.lower())
    if not m:
        return None
    n, unit = int(m.group(1)), (m.group(2) or "m")[0]
    return n * {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}[unit]


def nice_time(seconds):
    for size, name in ((86400, "d"), (3600, "h"), (60, "m")):
        if seconds >= size and seconds % size == 0:
            return f"{seconds // size}{name}"
    return f"{seconds}s"


def card(icon, fallback, title, lines, user, color=None):
    return ui.done_card(icon, fallback, title, lines, user, color or ui.GREEN, "CHILL ZONE  •  Quick Commands")


async def get_member(guild, token):
    m = re.fullmatch(r"<@!?(\d+)>|(\d{15,21})", token or "")
    if not m:
        return None
    uid = int(m.group(1) or m.group(2))
    member = guild.get_member(uid)
    if member is None:
        try:
            member = await guild.fetch_member(uid)
        except discord.HTTPException:
            return None
    return member


def can_touch(actor, target):
    """None if OK, else why not."""
    guild = actor.guild
    if target.id == guild.owner_id:
        return "I can't do that to the server owner."
    if target.id == actor.id:
        return "You can't do that to yourself."
    if actor.id != guild.owner_id and target.top_role >= actor.top_role:
        return f"{target.display_name} has a role as high as yours."
    if guild.me and target.top_role >= guild.me.top_role:
        return f"My role must be above {target.display_name}'s role."
    return None


async def log_case(guild, mod, member, action, reason, extra=None):
    """Save the case and post it in the mod log, same as the slash commands (if moderation is loaded)."""
    fn = (getattr(_bot, "_cz_mod_quick", None) or {}).get("case")
    if fn:
        try:
            await fn(guild, mod, member, action, reason, extra)
        except Exception as exc:
            print(f"[quickcmds] case log failed: {exc}")


def help_embed(guild):
    lines = [f"{ui.icon('cza_spark', '⚡')}  **{ui.fancy('QUICK COMMANDS')}**",
             f"-# {ui.tiny('owner and admins: just type these in chat, no slash needed')}", ""]
    for i, f, a, b in HELP:
        lines.append(f"{ui.icon(i, f)}  `{a}`\n-# {b}")
    lines += ["", f"-# {'On' if enabled(guild.id) else 'Off'} here  ·  owner: `quick off` / `quick on`"]
    return ui.footer(discord.Embed(description="\n".join(lines), color=ui.BLUE), "CHILL ZONE  •  Quick Commands")


QUICK_SECTIONS = {   # key: (icon, fallback, title, short line, [(command, what it does)])
    "mod": ("cza_mod", "🔨", "Moderation", "timeout, ban, warn, clear, lock", [
        ("timeout @user 10m", "timeout  ·  short: `to`"), ("untimeout @user", "remove it  ·  short: `uto`"),
        ("ban @user reason", "ban"), ("unban 1234…", "unban by ID"), ("kick @user", "kick"),
        ("warn @user reason", "warn"), ("warnings @user", "see warnings"), ("clearwarns @user", "clear warnings"),
        ("clear 20", "delete messages  ·  add @user for one person"), ("lock  ·  unlock", "this channel  ·  add #channel"),
        ("hide  ·  unhide", "this channel  ·  add #channel"), ("slowmode 10s", "slowmode  ·  `slowmode off`"),
        ("nick @user Name", "nickname  ·  `nick @user reset`"), ("role @user @role", "give, or take if they have it")]),
    "voice": ("cza_voice", "🎙️", "Voice", "server mute, deafen, drag", [
        ("mute @user", "server mute"), ("unmute @user", "server unmute"),
        ("df @user", "server deafen  ·  also `deaf`"), ("undf @user", "undeafen  ·  also `undeaf`"),
        ("mute here", "everyone in your VC  ·  `unmute` `df` `undf here`"), ("mute @a @b", "several people at once"),
        ("drag @user", "pull into your VC  ·  add #vc to pick"), ("drag all", "everyone in voice → your VC  ·  `drag all #vc`"),
        ("vckick @user", "disconnect from VC"), ("vcstatus", "bot's voice status"),
        ("vc lock  ·  vc unlock", "hide your VC · people inside keep stream & chat")]),
    "music": ("cza_music", "🎵", "Music", "play, skip, queue, volume", [
        ("play song name", "play, or add to the queue"), ("join  ·  leave", "bot joins / leaves"),
        ("skip  ·  previous", "next / last song"), ("pause  ·  resume  ·  stop", "playback"),
        ("loop  ·  autoplay", "repeat / auto next song"), ("queue  ·  np", "queue / now playing"),
        ("volume 50", "set the volume"), ("shuffle  ·  clearqueue", "mix / empty the queue"),
        ("remove 3", "remove song number 3"), ("247", "stay in VC 24/7"), ("radio name", "play a radio station"),
        ("jump 4  ·  movesong 5 1", "jump to / move a song"), ("removedupes", "remove repeated songs"),
        ("filter  ·  replay", "sound filter / play again"), ("songinfo  ·  liked", "about this song / your likes"),
        ("musicsettings", "music settings panel")]),
    "fun": ("cz_smile", "😂", "Fun", "hugs, roast, ship, 8ball", [
        ("hug @user", "also slap · kiss · pat · bonk · poke"), ("cry  ·  dance  ·  blush", "just the word  ·  laugh · wink"),
        ("roast @user", "roast someone"), ("ship @a @b", "love match"), ("8ball question", "ask the magic ball"),
        ("meme  ·  joke", "something random"), ("truth  ·  dare", "truth or dare"), ("flip  ·  roll", "coin / dice"),
        ("wyr  ·  tod  ·  nhie", "would you rather · truth or dare · never have I ever"),
        ("mostlikely  ·  fortune", "vote / fortune cookie")]),
    "love": ("cz_heart", "💞", "Love", "propose, marry, kiss, cuddle", [
        ("propose @user  ·  marry @user", "ask someone"), ("divorce  ·  breakup", "end it"),
        ("date  ·  anniversary", "with your partner"), ("crush @user", "secret crush"),
        ("flirt @user  ·  compliment @user", "say something sweet"), ("gift @user", "a virtual gift"),
        ("kiss · cuddle · handhold @user", "also blowkiss · carry · feed · peck"), ("lovecard @user", "relationship card")]),
    "games": ("cz_game", "🎮", "Games", "tic tac toe, trivia, blackjack", [
        ("ttt @user  ·  c4 @user", "tic tac toe / connect 4  ·  no tag = vs me"), ("rps @user", "rock paper scissors"),
        ("memory  ·  snakeladder  ·  quizbattle", "add @user to play a friend"),
        ("trivia  ·  hangman  ·  scramble", "everyone can play"), ("typerace  ·  wordchain", "fastest wins"),
        ("guessnumber  ·  hilo", "number games"), ("blackjack  ·  slots", "card / slot machine"),
        ("2048  ·  minesweeper  ·  battleship", "solo puzzles"), ("reaction", "fastest finger"),
        ("gamelb", "game leaderboard")]),
    "info": ("cz_info", "ℹ️", "Info", "ping, help, avatar, rank", [
        ("ping", "bot speed"), ("help", "the full command menu"), ("avatar @user", "profile picture"),
        ("userinfo @user", "about a member"), ("rank @user", "level card"), ("lb", "level leaderboard"),
        ("invites @user", "invite count"), ("serverstats", "server stats"), ("mystats @user", "someone's stats"),
        ("topchat  ·  topvc", "top chatters / voice"), ("vcnow", "who's in voice now"), ("joins  ·  boosters", "joins / boosters"),
        ("topemojis  ·  musicstats", "emoji / music stats"), ("whoinvited @user", "who invited them"),
        ("invitecodes", "invite links"), ("modstats", "staff actions"), ("bumplb", "bump leaderboard"), ("invite", "bot invite link"),
        ("afk reason", "set yourself AFK")]),
    "setup": ("cza_security", "🛡️", "Security & Panels", "whitelist, antibot, settings", [
        ("whitelist @user", "trusted members"), ("antibot on/off", "block bots joining"),
        ("antispam on/off", "spam guard"), ("security", "Security Center"), ("antiraid  ·  antinuke", "status"),
        ("automod", "AutoMod panel"), ("logs", "server logs setup"), ("announce", "post an announcement"),
        ("tickets  ·  selfroles", "panels"), ("tempvoice", "temp voice panel"), ("counters", "stats channels"),
        ("verification", "verification setup"), ("blacklist  ·  blockedwords", "blocked members / words"),
        ("punishment  ·  backup", "anti-nuke punishment / server backup"), ("lockdown on/off", "lock the whole server"),
        ("modsetup · adminsetup · staffsetup", "staff panels"), ("levels  ·  bumpsetup", "levels / bump panels"),
        ("welcome panels", "`goodbye` · `boostsetup` · `invitetracker`"), ("botprofile", "Bot Profile Studio"),
        ("servertools  ·  birthdays", "tools / birthday list"), ("template gaming", "build a server preset")]),
}


class QuickPanel(discord.ui.LayoutView):
    def __init__(self, guild, user_id, page="home"):
        super().__init__(timeout=600)
        self.guild, self.user_id, self.page = guild, user_id, page
        self.build()

    def build(self):
        self.clear_items()
        box = discord.ui.Container(accent_colour=ui.accent(self.guild) if hasattr(ui, "accent") else ui.BLUE)
        on = enabled(self.guild.id)
        head = discord.ui.TextDisplay(f"## {ui.icon('cza_spark', '⚡')}  {ui.fancy('QUICK COMMANDS')}\n"
                                      f"-# {ui.tiny('type them in chat, no slash needed')}")
        if _bot and _bot.user:
            box.add_item(discord.ui.Section(head, accessory=discord.ui.Thumbnail(_bot.user.display_avatar.url)))
        else:
            box.add_item(head)
        box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.large))
        if self.page == "home":
            blocks = [f"> {ui.icon(i, f)}  **{title}**  ·  `{len(cmds)}`\n> -# {short}"
                      for i, f, title, short, cmds in QUICK_SECTIONS.values()]
            box.add_item(discord.ui.TextDisplay("\n> \n".join(blocks)))
        else:
            i, f, title, short, cmds = QUICK_SECTIONS[self.page]
            box.add_item(discord.ui.TextDisplay(f"### {ui.icon(i, f)}  {ui.fancy(title)}"))
            box.add_item(discord.ui.TextDisplay("\n".join(f"`{c}`  ›  {d}" for c, d in cmds)))
        box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.large))
        menu = discord.ui.Select(placeholder="Open a section", options=[
            discord.SelectOption(label="Home", value="home", emoji=ui.emoji("cza_home", "👑"), default=self.page == "home")] + [
            discord.SelectOption(label=t, value=k, description=sh, emoji=ui.emoji(i, f), default=self.page == k)
            for k, (i, f, t, sh, _) in QUICK_SECTIONS.items()])
        menu.callback = self.open
        box.add_item(discord.ui.ActionRow(menu))
        state = f"{ui.icon('cz_on', '🟢')} **On** here" if on else f"{ui.icon('cz_off', '🔴')} **Off** here"
        box.add_item(discord.ui.TextDisplay(f"-# {state}  ·  owner & admins only  ·  owner: `quick off` / `quick on`"))
        self.add_item(box)

    async def interaction_check(self, inter):
        if inter.user.id != self.user_id:
            await inter.response.send_message(embed=ui.error_card("Type `quick` to open your own menu."), ephemeral=True)
            return False
        return True

    async def open(self, inter):
        self.page = inter.data["values"][0]
        self.build()
        await inter.response.edit_message(view=self)


async def on_message(message):
    if message.guild is None or message.author.bot or not isinstance(message.author, discord.Member):
        return
    raw = message.content.strip()
    if not raw or len(raw) > 600:
        return
    if raw[0] in "!.":
        raw = raw[1:]
    parts = raw.split()
    if not parts:
        return
    word = parts[0].lower()
    try:
        import music_extras as _mx
        music_words, music_alias = _mx.MUSIC_WORDS, _mx.MUSIC_ALIASES
    except Exception:
        music_words, music_alias = set(), {}
    is_music = word in music_words or word in music_alias
    word = music_alias.get(word, word) if is_music else ALIASES.get(word, word)
    if not is_music and word not in RULE_FOR and word != "quick":
        return
    author, guild = message.author, message.guild
    if not allowed(author) and not (is_music and author.id == CREATOR_ID):
        return                                          # the bot's creator may use music quick words anywhere
    try:
        import music_extras as _mx
        if _mx.settings.get(str(guild.id), {}).get("request_channel") == message.channel.id:
            return                                      # the song request channel handles its own messages
    except Exception:
        pass
    args = parts[1:]
    if word == "quick":
        if args and args[0].lower() in ("on", "off") and author.id == guild.owner_id:
            data[str(guild.id)] = args[0].lower() == "on"
            _save()
        elif args:
            return
        return await message.reply(view=QuickPanel(guild, author.id), mention_author=False, allowed_mentions=NO_PINGS)
    if not enabled(guild.id):
        return
    try:
        if is_music:
            import music_extras as _mx
            result = await _mx.quick_music(message, word, args)
        else:
            result = await run(word, args, message)
    except discord.Forbidden:
        result = ui.error_card("I don't have permission for that (check my role and its permissions).")
    except discord.HTTPException as exc:
        result = ui.error_card(f"Discord said no: {exc.text or exc}")
    if result is not None and not is_music:
        try:
            import guardian
            await guardian.record(guild, author, word)  # staff tracker
        except Exception:
            pass
    if not result:
        return                                          # None: normal chat, stay quiet  ·  False: already answered
    try:
        await message.reply(embed=result, mention_author=False, allowed_mentions=NO_PINGS)
    except discord.HTTPException:
        pass


VOICE_MULTI = {"vcmute": ("mute", True, "Server Muted", "🔇"), "vcunmute": ("mute", False, "Unmuted", "🎙️"),
               "vcdeafen": ("deafen", True, "Deafened", "🔕"), "vcundeafen": ("deafen", False, "Undeafened", "🔔")}


async def voice_many(word, args, message):
    """mute / unmute / df / undf for `here` (everyone in your VC) or several tagged members."""
    guild, author = message.guild, message.author
    key, value, title, emoji = VOICE_MULTI[word]
    why = f"{author} (quick command)"[:500]
    if args[0].lower() in ("here", "all", "vc"):
        if author.voice is None or author.voice.channel is None:
            return ui.error_card("Join a voice channel first, then use `" + args[0] + "` for everyone in it.")
        vc = author.voice.channel
        targets = [m for m in vc.members if m.id != author.id and not m.bot]
        where = vc.mention
    else:
        targets, seen = [], set()
        for tok in args:
            m = await get_member(guild, tok)
            if m is not None and m.id not in seen:
                seen.add(m.id)
                targets.append(m)
        where = None
    if blocked_by_admin_guard(guild, author, word):
        return ui.error_card("The server owner has blocked this for you in /admin setup.")
    done, skipped = [], []
    for m in targets:
        state = getattr(m.voice, "mute" if key == "mute" else "deaf", None) if m.voice else None
        if m.voice is None or m.voice.channel is None:
            skipped.append(f"{m.display_name} (not in VC)")
            continue
        if can_touch(author, m):
            skipped.append(f"{m.display_name} (higher role)")
            continue
        if state == value:
            continue
        try:
            await m.edit(**{key: value}, reason=why)
            done.append(m.mention)
        except discord.HTTPException:
            skipped.append(f"{m.display_name} (failed)")
    if not done and not skipped:
        return ui.error_card("Nobody to change: everyone is already " + title.lower() + ".")
    lines = [f"**{len(done)}** member(s)" + (f" in {where}" if where else ""), " ".join(done)[:900] if done else ""]
    if skipped:
        lines.append("-# Skipped: " + ", ".join(skipped)[:300])
    return card("cz_headset", emoji, title, lines, author)


async def drag_all(guild, to, reason):
    """Move everyone in any voice channel of this server (not bots) into `to`."""
    moved = failed = 0
    for vc in list(guild.voice_channels) + list(guild.stage_channels):
        if vc == to:
            continue
        for m in list(vc.members):
            if m.bot:
                continue
            try:
                await m.move_to(to, reason=reason)
                moved += 1
            except discord.HTTPException:
                failed += 1
    return moved, failed


async def run(word, args, message):
    guild, author, ch = message.guild, message.author, message.channel
    why = lambda extra="": f"{author} (quick command){': ' + extra if extra else ''}"[:500]
    if word == "invite" and not args:                   # the bot's invite link (was /invite)
        url = discord.utils.oauth_url(guild.me.id, permissions=discord.Permissions(1376909651030),
                                      scopes=("bot", "applications.commands"))
        return card("cz_link", "🔗", "Invite CHILL ZONE BOT",
                    [f"{ui.icon('cz_spark', '✨')}  [**Add me to your server**]({url})",
                     "-# Put my role above the roles I should moderate"], author)
    if word == "vc":                                    # "vc lock" / "vc unlock"
        if not args or args[0].lower() not in ("lock", "unlock"):
            return None
        word, args = ("vclock" if args[0].lower() == "lock" else "vcunlock"), args[1:]
    if word in ("lock", "unlock") and len(args) == 1 and re.fullmatch(r"<#\d+>", args[0]):
        picked = guild.get_channel(int(re.sub(r"\D", "", args[0])))
        if isinstance(picked, (discord.VoiceChannel, discord.StageChannel)):
            word = "vc" + word                          # "lock #vc" = the same VC lock
    if word in ("vclock", "vcunlock"):
        if len(args) > 1 or (args and not re.fullmatch(r"<#\d+>", args[0])):
            return None
        vc = guild.get_channel(int(re.sub(r"\D", "", args[0]))) if args else \
            (author.voice.channel if author.voice else None)
        if not isinstance(vc, (discord.VoiceChannel, discord.StageChannel)):
            return ui.error_card("Join a voice channel first, or add the VC: `vc lock #vc`.")
        import vclock
        ok, result = await (vclock.lock(vc, author) if word == "vclock" else vclock.unlock(vc, author))
        return vclock.card(ok, result, author, locking=word == "vclock")
    if word in VOICE_MULTI and args and (args[0].lower() in ("here", "all", "vc")
                                         or sum(1 for a in args if re.fullmatch(r"<@!?\d+>", a)) > 1):
        return await voice_many(word, args, message)
    if word == "drag" and args and args[0].lower() in ("all", "everyone"):
        if len(args) > 2 or (len(args) == 2 and not re.fullmatch(r"<#\d+>", args[1])):
            return None
        to = guild.get_channel(int(re.sub(r"\D", "", args[1]))) if len(args) == 2 else \
            (author.voice.channel if author.voice else None)
        if not isinstance(to, (discord.VoiceChannel, discord.StageChannel)):
            return ui.error_card("Join a voice channel first, or pick one: `drag all #vc`.")
        moved, failed = await drag_all(guild, to, why())
        if not moved and not failed:
            return ui.error_card(f"Nobody else is in voice right now (everyone is already in {to.mention}).")
        return card("cz_move", "🧲", "Dragged Everyone",
                    [f"{ui.icon('cz_people', '👥')}  **{moved}** people  ›  {to.mention}"]
                    + ([f"-# {failed} couldn't be moved (missing permission)"] if failed else []), author)
    member_first = word in ("drag", "warn", "warnings", "clearwarns", "timeout", "untimeout", "ban", "kick", "nick", "role", "vcmute", "vcunmute",
                            "vcdeafen", "vcundeafen", "vckick")
    target = None
    if member_first:
        if not args:
            return None
        target = await get_member(guild, args[0])
        if target is None:
            if word == "ban" and re.fullmatch(r"<@!?(\d+)>|\d{15,21}", args[0]):
                target = None                           # ban by ID of someone not in the server
            else:
                return None if not args[0].startswith("<@") else ui.error_card("I can't find that member.")
    if blocked_by_admin_guard(guild, author, word):
        return ui.error_card("The server owner has blocked this for you in /admin setup.")
    if target is not None:
        err = can_touch(author, target)
        if err:
            return ui.error_card(err)

    if word == "timeout":
        secs = parse_time(args[1] if len(args) > 1 else None)
        rest = args[2:] if secs is not None else args[1:]
        secs = secs or 600
        secs = min(secs, 28 * 86400)
        await target.timeout(timedelta(seconds=secs), reason=why(" ".join(rest)))
        await log_case(guild, author, target, "timeout", " ".join(rest), f"Duration: **{nice_time(secs)}**")
        return card("cz_timer", "⏱️", "Timed Out", [f"{target.mention}  ·  **{nice_time(secs)}**",
                    f"-# {' '.join(rest)[:200]}" if rest else ""], author)
    if word == "untimeout":
        await target.timeout(None, reason=why())
        return card("cz_ok", "✅", "Timeout Removed", [target.mention], author)
    if word == "ban":
        reason = " ".join(args[1:])
        uid = target.id if target else int(re.sub(r"\D", "", args[0]))
        await guild.ban(discord.Object(id=uid), reason=why(reason), delete_message_seconds=0)
        if target is not None:
            await log_case(guild, author, target, "ban", reason)
        return card("cz_gavel", "🔨", "Banned", [f"<@{uid}>  `{uid}`", f"-# {reason[:200]}" if reason else ""],
                    author, ui.RED)
    if word == "unban":
        if not args or not re.fullmatch(r"<@!?\d+>|\d{15,21}", args[0]):
            return None
        uid = int(re.sub(r"\D", "", args[0]))
        await guild.unban(discord.Object(id=uid), reason=why())
        return card("cz_ok", "✅", "Unbanned", [f"<@{uid}>  `{uid}`"], author)
    if word == "kick":
        reason = " ".join(args[1:])
        await target.kick(reason=why(reason))
        await log_case(guild, author, target, "kick", reason)
        return card("cz_leave", "👢", "Kicked", [f"{target.mention}", f"-# {reason[:200]}" if reason else ""],
                    author, ui.RED)
    if word == "clear":
        if not args or not args[0].isdigit():
            return None
        n = max(1, min(int(args[0]), 500))
        who = await get_member(guild, args[1]) if len(args) > 1 else None
        try:
            await message.delete()
        except discord.HTTPException:
            pass
        if who is None:
            gone = await ch.purge(limit=n, reason=why())
        else:
            count = 0

            def theirs(m):
                nonlocal count
                if m.author.id == who.id and count < n:
                    count += 1
                    return True
                return False
            gone = await ch.purge(limit=500, check=theirs, reason=why())
        e = card("cz_trash", "🧹", "Cleared", [f"**{len(gone)}** messages" + (f" from {who.mention}" if who else "")],
                 author)
        try:
            await ch.send(embed=e, delete_after=6, allowed_mentions=NO_PINGS)
        except discord.HTTPException:
            pass
        return False
    if word in ("lock", "unlock", "hide", "unhide"):
        if len(args) > 1 or (args and not re.fullmatch(r"<#\d+>", args[0])):
            return None                                 # "lock the door lol": not a command
        target_ch = guild.get_channel(int(re.sub(r"\D", "", args[0]))) if args else ch
        if target_ch is None:
            return ui.error_card("I can't find that channel.")
        ow = target_ch.overwrites_for(guild.default_role)
        if word in ("lock", "unlock"):
            setattr(ow, "connect" if isinstance(target_ch, discord.VoiceChannel) else "send_messages",
                    False if word == "lock" else None)
        else:
            ow.view_channel = False if word == "hide" else None
        await target_ch.set_permissions(guild.default_role, overwrite=ow, reason=why())
        icon = {"lock": ("cz_lock", "🔒", "Locked"), "unlock": ("cz_ok", "🔓", "Unlocked"),
                "hide": ("cz_block", "🙈", "Hidden"), "unhide": ("cz_ok", "👀", "Visible Again")}[word]
        return card(icon[0], icon[1], icon[2], [target_ch.mention], author)
    if word == "slowmode":
        if len(args) != 1:
            return None
        secs = 0 if args[0].lower() in ("off", "0", "none") else parse_time(args[0], None)
        if secs is None or secs > 21600:
            return ui.error_card("Slowmode is 0s to 6h, e.g. `slowmode 10s` or `slowmode off`.")
        await ch.edit(slowmode_delay=secs, reason=why())
        return card("cz_gauge", "🐢", "Slowmode", [f"{ch.mention}  ·  **{nice_time(secs) if secs else 'off'}**"], author)
    if word == "nick":
        name = " ".join(args[1:]).strip()
        if not name:
            return None
        new = None if name.lower() in ("reset", "off", "none") else name[:32]
        await target.edit(nick=new, reason=why())
        return card("cz_name", "🏷️", "Nickname", [f"{target.mention}  ›  **{new or 'reset'}**"], author)
    if word == "role":
        if len(args) < 2:
            return None
        m = re.fullmatch(r"<@&(\d+)>|(\d{15,21})", args[1])
        role = guild.get_role(int(m.group(1) or m.group(2))) if m else \
            discord.utils.find(lambda r: r.name.lower() == " ".join(args[1:]).lower(), guild.roles)
        if role is None:
            return ui.error_card("I can't find that role.")
        if role.managed or role.is_default() or (guild.me and role >= guild.me.top_role) or \
                (author.id != guild.owner_id and role >= author.top_role):
            return ui.error_card(f"I can't give {role.name}: it is managed or higher than you / me.")
        if role in target.roles:
            await target.remove_roles(role, reason=why())
            return card("cz_leave", "➖", "Role Removed", [f"{role.mention}  ›  {target.mention}"], author)
        await target.add_roles(role, reason=why())
        return card("cz_join", "➕", "Role Given", [f"{role.mention}  ›  {target.mention}"], author)
    mq = getattr(_bot, "_cz_mod_quick", None) or {}
    if word == "warn":
        reason = " ".join(args[1:]).strip()
        if not reason:
            return ui.error_card("Add a reason: `warn @user spamming`")
        if target.bot or not mq.get("warn"):
            return ui.error_card("I can't warn that member.")
        return await mq["warn"](guild, author, target, reason[:400])
    if word == "warnings":
        if not mq.get("warns"):
            return None
        rows = await mq["warns"](guild, target)
        lines = [f"`#{r['case_no']}`  {str(r['reason'])[:90]}" if hasattr(r, "keys") else f"• {str(r)[:90]}"
                 for r in rows[:10]]
        return card("cz_warn", "⚠️", f"Warnings  ·  {len(rows)}", [target.mention, *(lines or ["-# No active warnings"])],
                    author, ui.BLUE)
    if word == "clearwarns":
        if not mq.get("clearwarns"):
            return None
        await mq["clearwarns"](guild, target)
        return card("cz_ok", "✅", "Warnings Cleared", [target.mention], author)
    if word == "drag":
        if len(args) > 2:
            return None
        if len(args) == 2:
            to = guild.get_channel(int(re.sub(r"\D", "", args[1]) or 0))
            if not isinstance(to, (discord.VoiceChannel, discord.StageChannel)):
                return ui.error_card("Pick a voice channel, e.g. `drag @user #Music`.")
        else:
            to = author.voice.channel if author.voice else None
            if to is None:
                return ui.error_card("Join a voice channel first (or add one: `drag @user #vc`).")
        if target.voice is None or target.voice.channel is None:
            return ui.error_card(f"{target.display_name} isn't in a voice channel, so I can't pull them.")
        if target.voice.channel == to:
            return ui.error_card(f"{target.display_name} is already in {to.mention}.")
        await target.move_to(to, reason=why())
        return card("cz_move", "🧲", "Dragged", [f"{target.mention}  ›  {to.mention}"], author)
    if word in ("vcmute", "vcunmute", "vcdeafen", "vcundeafen", "vckick"):
        if target.voice is None or target.voice.channel is None:
            return ui.error_card(f"{target.display_name} isn't in a voice channel.")
        if word == "vckick":
            await target.move_to(None, reason=why())
        else:
            key = "mute" if "mute" in word else "deafen"
            await target.edit(**{key: not word.startswith("vcun")}, reason=why())
        title = {"vcmute": "Server Muted", "vcunmute": "Unmuted", "vcdeafen": "Deafened",
                 "vcundeafen": "Undeafened", "vckick": "Disconnected"}[word]
        return card("cz_headset", "🎧", title, [target.mention], author)
    return None


def setup_quickcmds(bot):
    global _bot
    if getattr(bot, "_chill_quickcmds", False):
        return
    bot._chill_quickcmds = True
    _bot = bot
    ui.bind(bot)
    _load()
    bot.add_listener(on_message, "on_message")
    print("⚡ CHILL ZONE Quick Commands loaded (owner + admins, no prefix).")
