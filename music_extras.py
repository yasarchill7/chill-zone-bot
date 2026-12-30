"""Extra music commands for CHILL ZONE BOT.

This file only ADDS commands. It never changes how songs are looked up, streamed,
skipped or shown on the player card - it just uses bot.py's existing helpers
(get_queue, start_next, can_control, extract_tracks ...), the same way the
Previous button already does.

bot.py loads it with:   music_extras.setup_music_extras(bot, globals())
"""
import asyncio
import json
import math
import os
import random
import time
from collections import Counter
from typing import Optional

import discord
from discord import app_commands

G = {}              # bot.py's globals (live dict, filled in by setup_music_extras)
_bot = None
START_TIME = time.time()

PLAYLISTS_FILE = "playlists.json"
STATS_FILE = "music_stats.json"
SETTINGS_FILE = "music_settings.json"
VC_FILE = "vc_time.json"

MAX_PLAYLISTS = 10          # per member
MAX_PLAYLIST_SONGS = 100    # per playlist

playlists = {}      # user_id -> {key: {"name": str, "tracks": [{title, url, duration}]}}
stats = {}          # guild_id -> {user_id: play requests}
settings = {}       # guild_id -> {"default_volume": 0-100}
vc_time = {}        # guild_id -> {"since": epoch, "users": {user_id: seconds in voice}}
_vc_live = {}       # (guild_id, user_id) -> time.time() when they joined voice

RADIO_STATIONS = [
    app_commands.Choice(name="Lofi Chill", value="lofi hip hop radio beats to relax study live"),
    app_commands.Choice(name="Synthwave Night", value="synthwave radio live 24/7"),
    app_commands.Choice(name="Jazz Cafe", value="jazz cafe radio live 24/7"),
    app_commands.Choice(name="Tamil Hits", value="tamil songs live radio 24/7"),
    app_commands.Choice(name="Chill Vibes", value="chill vibes music live radio 24/7"),
]

COMMANDS_TEXT = (
    "**🎶 MORE MUSIC COMMANDS**\n"
    "`/jump` — Skip straight to a queue position\n"
    "`/movesong` — Move a song inside the queue\n"
    "`/replay` — Restart the current song\n"
    "`/removedupes` — Remove duplicate songs from the queue\n"
    "`/songinfo` — Details of the current song\n"
    "`/radio` — Start a live radio station\n\n"
    "**📊 STATS**\n"
    "`/stats music` — Server stats, leaderboard, top tracks, history (one panel)\n\n"
    "**💿 PLAYLISTS (yours)**\n"
    "`/playlist create` / `delete` / `rename` — Manage playlists\n"
    "`/playlist add` / `remove` — Edit songs\n"
    "`/playlist list` / `play` — View or play a playlist\n\n"
    "**❤️ FAVORITES**\n"
    "`/favorite add` / `remove` / `list` / `play`\n\n"
    "**🔊 VOICE**\n"
    "`/join` / `/move` — Bring the bot to your channel\n"
    "`/vcstatus` — Voice channel & player status\n"
    "`/vc lock` / `/vc unlock` — Hide your VC from others; people inside keep stream & chat\n\n"
    "**⚙️ ADMIN**\n"
    "`/music defaultvolume` / `/music settings` — Server music settings (Manage Server)"
)


# ---------------------------------------------------------------- storage ----
def _load(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(path, data):
    temp = path + ".tmp"
    with open(temp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(temp, path)


def _save_liked():
    temp = G["LIKED_FILE"] + ".tmp"
    with open(temp, "w", encoding="utf-8") as f:
        json.dump(G["liked_songs"], f, indent=2)
    os.replace(temp, G["LIKED_FILE"])


# ------------------------------------------------------- premium text cards ---
def _icon(name, fallback):
    return G["neon_text"](name, fallback)


def _neon_emoji(name, fallback):
    """Neon emoji object for menus/buttons (normal emoji until the neon ones are loaded)."""
    return G["neon"](name, fallback) if "neon" in G else fallback


def card(headline, *lines, ok=True, user=None, icon_name=None, fallback=None, thumb=None):
    """Same look as the player's status cards: neon icon, bold headline, details, 'Action by'."""
    if ok:
        icon = _icon(icon_name or "cz_ok", fallback or "✅")
    else:
        icon = _icon("cz_error", "❌")

    body = [f"{icon}  **{headline}**"]
    body.extend(line for line in lines if line)
    if user is not None:
        body.append("-# ⠀")
        body.append(f"{_icon('cz_user', '👤')}  Action by  **{user.name}**")

    embed = discord.Embed(
        description="\n".join(body),
        color=G["BRAND_RED"] if ok else discord.Color.dark_grey(),
    )
    footer = "👑 Chill Zone Music"
    if _bot and _bot.user:
        embed.set_footer(text=footer, icon_url=_bot.user.display_avatar.url)
    else:
        embed.set_footer(text=footer)
    if thumb:
        embed.set_thumbnail(url=thumb)
    return embed


async def reply(interaction, embed, ephemeral=False):
    if interaction.response.is_done():
        await interaction.followup.send(embed=embed, ephemeral=ephemeral)
    else:
        await interaction.response.send_message(embed=embed, ephemeral=ephemeral)


async def fail(interaction, text):
    await reply(interaction, card(text, ok=False), ephemeral=True)


def _short(title, limit=58):
    title = G["md_safe"](title)
    return title if len(title) <= limit else title[: limit - 1] + "…"


def _slim(track):
    """Only what a saved song needs (everything else is looked up again when it plays)."""
    url = track.get("url")
    if not url:
        return None
    return {
        "title": track.get("title") or "Unknown title",
        "url": url,
        "duration": track.get("duration"),
    }


def _total_time(tracks):
    total = sum(int(t.get("duration") or 0) for t in tracks)
    return G["fmt_clock"](total) if total else "—"


async def guard(interaction):
    """Same rule as the player buttons. Sends the error card itself when not allowed."""
    if interaction.guild is None:
        await fail(interaction, "Use this inside the server.")
        return False
    allowed, why = G["can_control"](interaction)
    if not allowed:
        await fail(interaction, why)
        return False
    return True


async def _advance(interaction):
    """Make the player move on to whatever is first in the queue."""
    voice = interaction.guild.voice_client
    if voice and (voice.is_playing() or voice.is_paused()):
        voice.stop()          # after_track() starts the next song, exactly like /skip
    else:
        await G["start_next"](G["SlashContextAdapter"](interaction))


async def play_tracks(interaction, source, headline, note=""):
    """Put songs in the queue and start playing, like /play does. `source` is a list of
    tracks or an async function that returns one (looked up after the reply is deferred)."""
    if interaction.guild is None:
        await fail(interaction, "Use this command inside the server.")
        return
    if not interaction.user.voice:
        await fail(interaction, "Join a voice channel first, bro! 🎧")
        return

    channel = interaction.user.voice.channel
    await interaction.response.defer(thinking=True)

    try:
        tracks = await source() if callable(source) else source
        if not tracks:
            await reply(interaction, card("No playable songs found.", ok=False), ephemeral=True)
            return

        guild = interaction.guild
        voice = guild.voice_client
        if voice is None:
            await channel.connect()
        elif voice.channel != channel:
            await voice.move_to(channel)

        items = []
        for track in tracks:
            item = dict(track)
            item.pop("_task", None)
            item["requested_by"] = interaction.user.id
            items.append(item)

        G["get_queue"](guild.id).extend(items)

        voice = guild.voice_client
        busy = bool(voice and (voice.is_playing() or voice.is_paused()))
        state = "added to the queue" if busy else "loaded and starting"
        await interaction.followup.send(embed=card(
            headline, note, f"`{len(items)}` song(s) {state}.",
            icon_name="cz_headset", fallback="🎧", user=interaction.user,
        ))

        if not busy:
            await G["start_next"](G["SlashContextAdapter"](interaction))

    except Exception as exc:
        print(f"[music_extras] play error: {type(exc).__name__}: {exc}")
        await interaction.followup.send(embed=card("Couldn't play that right now.", ok=False), ephemeral=True)


async def _lookup(query):
    if G["is_spotify_url"](query):
        return await G["spotify_to_youtube_tracks"](query)
    return await G["extract_tracks"](query)


# =========================================================== QUEUE TOOLS =====
@app_commands.command(name="jump", description="Skip straight to a song in the queue")
@app_commands.describe(position="Queue position (see /queue)")
@app_commands.guild_only()
async def jump(interaction: discord.Interaction, position: app_commands.Range[int, 1, 1000]):
    if not await guard(interaction):
        return
    gid = interaction.guild.id
    queue = G["get_queue"](gid)
    if position > len(queue):
        await fail(interaction, f"There is no song at position {position}.")
        return

    track = queue.pop(position - 1)
    queue.insert(0, track)
    G["loop_song"][gid] = False

    await reply(interaction, card(
        "Jumping to the song", f"*{_short(track.get('title'))}*",
        icon_name="cz_skip", fallback="⏭️", user=interaction.user,
    ))
    await _advance(interaction)


@app_commands.command(name="movesong", description="Move a song to a new spot in the queue")
@app_commands.describe(from_position="Where the song is now", to_position="Where it should go")
@app_commands.guild_only()
async def movesong(
    interaction: discord.Interaction,
    from_position: app_commands.Range[int, 1, 1000],
    to_position: app_commands.Range[int, 1, 1000],
):
    if not await guard(interaction):
        return
    queue = G["get_queue"](interaction.guild.id)
    if from_position > len(queue):
        await fail(interaction, f"There is no song at position {from_position}.")
        return

    to_position = min(to_position, len(queue))
    track = queue.pop(from_position - 1)
    queue.insert(to_position - 1, track)

    await reply(interaction, card(
        "Song moved",
        f"*{_short(track.get('title'))}*",
        f"`#{from_position}`  →  `#{to_position}`",
        user=interaction.user,
    ))


@app_commands.command(name="replay", description="Restart the current song from the beginning")
@app_commands.guild_only()
async def replay(interaction: discord.Interaction):
    if not await guard(interaction):
        return
    gid = interaction.guild.id
    voice = interaction.guild.voice_client
    current = G["now_playing"].get(gid)
    if not current or not voice or not (voice.is_playing() or voice.is_paused()):
        await fail(interaction, "Nothing is playing right now.")
        return

    again = dict(current)
    again.pop("_task", None)
    G["get_queue"](gid).insert(0, again)
    G["loop_song"][gid] = False
    G["suppress_history"][gid] = True       # don't log the restart as a finished song

    await reply(interaction, card(
        "Restarting the song", f"*{_short(current.get('title'))}*",
        icon_name="cz_previous", fallback="⏮️", user=interaction.user,
    ))
    voice.stop()


@app_commands.command(name="removedupes", description="Remove duplicate songs from the queue")
@app_commands.guild_only()
async def removedupes(interaction: discord.Interaction):
    if not await guard(interaction):
        return
    gid = interaction.guild.id
    queue = G["get_queue"](gid)
    current = G["now_playing"].get(gid) or {}

    seen = {current.get("url")}
    kept = []
    for track in queue:
        url = track.get("url")
        if url in seen:
            continue
        seen.add(url)
        kept.append(track)

    removed = len(queue) - len(kept)
    queue[:] = kept

    if removed:
        await reply(interaction, card(
            "Duplicates removed", f"Cleaned `{removed}` repeated song(s) from the queue.",
            user=interaction.user,
        ))
    else:
        await reply(interaction, card("The queue has no duplicates.", ok=False), ephemeral=True)


# =========================================================== VOICE ===========
@app_commands.command(name="join", description="Bring the bot into your voice channel")
@app_commands.guild_only()
async def join(interaction: discord.Interaction):
    if not interaction.user.voice:
        await fail(interaction, "Join a voice channel first, bro! 🎧")
        return

    channel = interaction.user.voice.channel
    if not channel.permissions_for(interaction.guild.me).connect:
        await fail(interaction, "I don't have permission to join that voice channel.")
        return

    voice = interaction.guild.voice_client
    if voice and voice.channel == channel:
        await fail(interaction, "I'm already in your voice channel.")
        return

    await interaction.response.defer()
    try:
        if voice is None:
            await channel.connect()
        else:
            await voice.move_to(channel)
    except Exception as exc:
        print(f"[music_extras] join error: {type(exc).__name__}: {exc}")
        await interaction.followup.send(embed=card("Couldn't join the voice channel.", ok=False), ephemeral=True)
        return

    await interaction.followup.send(embed=card(
        "Joined the voice channel", f"{channel.mention}",
        icon_name="cz_headset", fallback="🎧", user=interaction.user,
    ))


@app_commands.command(name="move", description="Move the bot to your voice channel (music keeps playing)")
@app_commands.guild_only()
async def move(interaction: discord.Interaction):
    voice = interaction.guild.voice_client
    if not voice:
        await fail(interaction, "I'm not in a voice channel. Use `/join` first.")
        return
    if not interaction.user.voice:
        await fail(interaction, "Join a voice channel first, bro! 🎧")
        return

    channel = interaction.user.voice.channel
    if voice.channel == channel:
        await fail(interaction, "I'm already in your voice channel.")
        return
    if not channel.permissions_for(interaction.guild.me).connect:
        await fail(interaction, "I don't have permission to join that voice channel.")
        return

    await interaction.response.defer()
    try:
        await voice.move_to(channel)
    except Exception as exc:
        print(f"[music_extras] move error: {type(exc).__name__}: {exc}")
        await interaction.followup.send(embed=card("Couldn't move to that channel.", ok=False), ephemeral=True)
        return

    await interaction.followup.send(embed=card(
        "Moved to your voice channel", f"{channel.mention}",
        icon_name="cz_headset", fallback="🎧", user=interaction.user,
    ))


@app_commands.command(name="vcstatus", description="Show the bot's voice channel and player status")
@app_commands.guild_only()
async def vcstatus(interaction: discord.Interaction):
    guild = interaction.guild
    voice = guild.voice_client
    if not voice:
        await fail(interaction, "I'm not in a voice channel.")
        return

    channel = voice.channel
    listeners = sum(1 for m in channel.members if not m.bot)

    if voice.is_paused():
        state = "Paused"
    elif voice.is_playing():
        state = "Playing"
    else:
        state = "Idle"

    latency = voice.latency
    ping = f"`{round(latency * 1000)} ms`" if math.isfinite(latency) else "`—`"
    volume = int(round(G["volumes"].get(guild.id, 0.5) * 100))
    stay = "On" if G["stay_connected"].get(guild.id) else "Off"
    bitrate = f"`{(getattr(channel, 'bitrate', 0) or 0) // 1000} kbps`"

    import cz_ui as _cu
    state_icon = {"Playing": ("cz_play", "▶️"), "Paused": ("cz_pause", "⏸️")}.get(state, ("cz_stop", "⏹️"))
    await _cu.send_view(interaction, _cu.neon_view(guild, "cz_headset", "🎧", "Voice Status", "where I am and how it sounds", [
        f"{_icon('cz_speaker', '🔊')}  **Channel**  ›  {channel.mention}",
        _cu.row("cz_people", "👥", "Listeners", listeners),
        None,
        _cu.row(state_icon[0], state_icon[1], "Player", state),
        _cu.row("cz_list", "📃", "Queue", f"{len(G['get_queue'](guild.id))} song(s)"),
        _cu.row("cz_volume", "🔊", "Volume", f"{volume}%"),
        _cu.onoff_row("cz_timer", "🕒", "24/7", stay == "On"),
        None,
        _cu.row("cz_gauge", "📶", "Latency", ping.strip("`")),
        _cu.row("cz_headset", "🎧", "Bitrate", bitrate.strip("`")),
    ]))


# ========================================================= INFO / STATS ======
def _who(track):
    requester = track.get("requested_by")
    if requester and _bot.user and requester == _bot.user.id:
        return "Autoplay"
    return f"<@{requester}>" if requester else "Unknown"


@app_commands.command(name="songinfo", description="Details about the song that's playing")
@app_commands.guild_only()
async def songinfo(interaction: discord.Interaction):
    gid = interaction.guild.id
    track = G["now_playing"].get(gid)
    if not track:
        await fail(interaction, "Nothing is playing right now.")
        return

    duration = track.get("duration")
    length = G["fmt_clock"](duration) if duration else "Live"
    position = G["fmt_clock"](G["play_position"](gid))
    upcoming = G["get_queue"](gid)
    up_next = _short(upcoming[0].get("title")) if upcoming else "Nothing queued"

    lines = [
        f"[{_short(track.get('title'), 80)}]({track.get('url')})",
        "-# ⠀",
        f"{_icon('cz_timer', '⏱')}  **Length**  `{length}`   ┃   **Now at**  `{position}`",
        f"{_icon('cz_headset', '🎧')}  **Requested by**  {_who(track)}",
        f"{_icon('cz_volume', '🔊')}  **Volume**  `{int(round(G['volumes'].get(gid, 0.5) * 100))}%`",
        f"⏭️  **Up next**  {up_next}",
    ]
    if track.get("uploader"):
        lines.insert(2, f"🎤  **Channel**  {G['md_safe'](track['uploader'])}")

    await reply(interaction, card(
        "Song Info", *lines, icon_name="cz_headset", fallback="🎧", thumb=track.get("thumbnail"),
    ))


# ---- /stats : one command, four pages (Server, Leaderboard, Top Tracks, History) ----
STATS_PAGES = {   # key: (title, neon icon, fallback, menu description)
    "server": ("Server Stats", "cz_timer", "📊", "Requests, songs played, queue, uptime"),
    "leaderboard": ("Leaderboard", "cz_crown", "🏆", "Top music requesters in this server"),
    "toptracks": ("Top Tracks", "cz_like", "❤️", "Most liked songs among members"),
    "history": ("Recently Played", "cz_headset", "⏱", "The last 10 songs that played"),
}


def _stats_server(guild, user):
    gid = guild.id
    counts = stats.get(str(gid), {})
    uid = str(user.id)
    seconds = int(time.time() - START_TIME)
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    uptime = (f"{days}d " if days else "") + f"{hours}h {minutes}m"
    return card(
        "Music Stats",
        f"{_icon('cz_play', '▶️')}  **Play requests**  ›  **{sum(counts.values())}**",
        f"{_icon('cz_people', '👥')}  **People who requested**  ›  **{len(counts)}**",
        f"{_icon('cz_ok', '✅')}  **Finished songs**  ›  **{len(G['history'].get(gid, []))}**",
        f"{_icon('cz_list', '📃')}  **In queue**  ›  **{len(G['get_queue'](gid))}**",
        "-# ⠀",
        f"{_icon('cz_like', '❤️')}  **Your liked songs**  ›  **{len(G['liked_songs'].get(uid, []))}**",
        f"{_icon('cz_list', '💿')}  **Your playlists**  ›  **{len(playlists.get(uid, {}))}**",
        "-# ⠀",
        f"{_icon('cz_timer', '🕒')}  **Bot uptime**  ›  **{uptime}**",
        f"{_icon('cz_gauge', '📶')}  **Ping**  ›  **{round(_bot.latency * 1000)} ms**",
        icon_name="cz_timer", fallback="📊",
    )


def _stats_leaderboard(guild, user):
    counts = stats.get(str(guild.id), {})
    if not counts:
        return card("Music Leaderboard", "-# No song requests yet. Use `/play` to get on the board!",
                    icon_name="cz_crown", fallback="🏆")
    medals = [_icon("cz_gold", "🥇"), _icon("cz_silver", "🥈"), _icon("cz_bronze", "🥉")]
    top = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:10]
    lines = [f"{medals[i] if i < 3 else f'`{i + 1}.`'}  <@{user_id}>  ›  **{count}** song{'s' if count != 1 else ''}"
             for i, (user_id, count) in enumerate(top)]
    return card("Music Leaderboard", "-# Most song requests in this server", *lines,
                icon_name="cz_crown", fallback="🏆")


def _stats_toptracks(guild, user):
    votes, titles = Counter(), {}
    for user_id, songs in G["liked_songs"].items():
        try:
            member = guild.get_member(int(user_id))
        except ValueError:
            continue
        if member is None:
            continue
        for song in songs:
            url = song.get("url")
            if url:
                votes[url] += 1
                titles[url] = song.get("title", "Unknown title")
    if not votes:
        return card("Top Tracks", "-# No liked songs yet. Press **Like** on the player to add some!",
                    icon_name="cz_like", fallback="❤️")
    lines = [f"`{i}.`  [{_short(titles[url], 45)}]({url})  ›  **{count}** {_icon('cz_like', '❤️')}"
             for i, (url, count) in enumerate(votes.most_common(10), start=1)]
    return card("Top Tracks", "-# Most liked by this server's members", *lines,
                icon_name="cz_like", fallback="❤️")


def _stats_history(guild, user):
    past = list(G["history"].get(guild.id, []))
    if not past:
        return card("Recently Played", "-# No songs have finished playing yet.",
                    icon_name="cz_headset", fallback="⏱")
    lines = [f"`{i}.`  {_icon('cz_play', '▶️')}  {_short(t.get('title'), 50)}" for i, t in enumerate(past[-10:][::-1], start=1)]
    return card("Recently Played", "-# Newest first", *lines, icon_name="cz_headset", fallback="⏱")


_STATS_BUILDERS = {"server": _stats_server, "leaderboard": _stats_leaderboard,
                   "toptracks": _stats_toptracks, "history": _stats_history}


class StatsView(discord.ui.View):
    def __init__(self, user, page):
        super().__init__(timeout=None)   # stays working after restarts (registered with add_view)
        self.user, self.message = user, None
        options = [discord.SelectOption(label=title, value=key, description=desc,
                                        emoji=_neon_emoji(icon, fb), default=key == page)
                   for key, (title, icon, fb, desc) in STATS_PAGES.items()]
        self.menu = discord.ui.Select(placeholder="Choose a stats page", options=options, custom_id="cz_music_stats_page")
        self.menu.callback = self.picked
        self.add_item(self.menu)

    async def picked(self, interaction):
        page = (interaction.data.get("values") or ["server"])[0]
        try:
            embed = _STATS_BUILDERS.get(page, _stats_server)(interaction.guild, interaction.user)
        except Exception as error:  # never leave the menu hanging
            print(f"[music stats] {page} failed: {error!r}")
            embed = card("Couldn't load that page right now. Try again.", ok=False)
        fresh = StatsView(interaction.user, page)
        if interaction.message is not None and interaction.message.flags.ephemeral is False \
                and interaction.message.interaction_metadata is not None \
                and interaction.message.interaction_metadata.user.id != interaction.user.id:
            # someone else's card: show them their own copy instead of changing it
            return await interaction.response.send_message(embed=embed, view=fresh, ephemeral=True,
                                                           allowed_mentions=discord.AllowedMentions.none())
        await interaction.response.edit_message(embed=embed, view=fresh, allowed_mentions=discord.AllowedMentions.none())


@app_commands.command(name="stats", description="Music stats: server, leaderboard, top tracks, history")
@app_commands.describe(page="Which page to open first (you can switch with the menu)")
@app_commands.choices(page=[app_commands.Choice(name=v[0], value=k) for k, v in STATS_PAGES.items()])
@app_commands.guild_only()
async def stats_command(interaction: discord.Interaction, page: Optional[app_commands.Choice[str]] = None):
    key = page.value if page else "server"
    view = StatsView(interaction.user, key)
    await interaction.response.send_message(embed=_STATS_BUILDERS[key](interaction.guild, interaction.user),
                                            view=view, allowed_mentions=discord.AllowedMentions.none())
    view.message = await interaction.original_response()


FILTER_CHOICES = [
    app_commands.Choice(name="🔊 Bass Boost", value="bass"),
    app_commands.Choice(name="🌙 Nightcore", value="nightcore"),
    app_commands.Choice(name="🌧️ Slowed + Reverb", value="slowed"),
    app_commands.Choice(name="🎧 8D Audio", value="8d"),
    app_commands.Choice(name="🌴 Vaporwave", value="vaporwave"),
    app_commands.Choice(name="🎤 Clear Vocals", value="treble"),
    app_commands.Choice(name="⏹️ Normal (no filter)", value="off"),
]


@app_commands.command(name="filter", description="Bass boost, nightcore, slowed + reverb, 8D and more")
@app_commands.describe(effect="The sound effect (Normal turns it off)")
@app_commands.choices(effect=FILTER_CHOICES)
@app_commands.guild_only()
async def filter_cmd(interaction: discord.Interaction, effect: app_commands.Choice[str]):
    if not await guard(interaction):
        return
    gid = interaction.guild.id
    G["audio_filters"][gid] = effect.value
    label = G["AUDIO_FILTERS"][effect.value][0]
    voice = interaction.guild.voice_client
    current = G["now_playing"].get(gid)
    playing = bool(current and voice and (voice.is_playing() or voice.is_paused()))
    await reply(interaction, card(
        f"Filter: {label}" if effect.value != "off" else "Filter off",
        "-# Applying it to this song now…" if playing else "-# It starts with the next song",
        "-# Same filter stays on for every song until you change it" if effect.value != "off" else None,
        icon_name="cz_volume", fallback="🎚️", user=interaction.user,
    ))
    if playing:
        position = int(G["play_position"](gid))
        current["_seek"] = position
        if not G["loop_song"].get(gid):
            again = dict(current)
            again.pop("_task", None)
            G["get_queue"](gid).insert(0, again)
            G["suppress_history"][gid] = True
        voice.stop()


# ============================================================== RADIO ========
# Live FM stations from radio-browser.info (free, 50,000+ stations): Suryan FM, Hello FM, Radio Mirchi,
# Radio City, Big FM, AIR, BBC… Search by name, pick from the list, or paste a stream link.
RADIO_API = ["https://de1.api.radio-browser.info", "https://fi1.api.radio-browser.info",
             "https://de2.api.radio-browser.info", "https://nl1.api.radio-browser.info"]
RADIO_HEADERS = {"User-Agent": "ChillZoneBot/1.0 (Discord music bot)"}
_radio_cache = {}


async def radio_api(path, params=None):
    import aiohttp
    key = (path, tuple(sorted((params or {}).items())))
    hit = _radio_cache.get(key)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    for base in RADIO_API:
        try:
            async with aiohttp.ClientSession(headers=RADIO_HEADERS, timeout=aiohttp.ClientTimeout(total=8)) as s:
                async with s.get(base + path, params=params) as r:
                    if r.status == 200:
                        data = await r.json(content_type=None)
                        _radio_cache[key] = (time.time(), data)
                        if len(_radio_cache) > 200:
                            _radio_cache.clear()
                        return data
        except Exception as exc:
            print(f"[radio] {base} failed: {type(exc).__name__}: {exc}")
    return []


def _good(st):
    return st.get("url_resolved") or st.get("url")


async def radio_search(text, limit=20):
    """Stations matching a name ('suryan', 'hello fm', 'mirchi tamil'), most popular first."""
    text = (text or "").strip()
    common = {"hidebroken": "true", "order": "clickcount", "reverse": "true", "limit": str(limit)}
    if not text:
        return await radio_api("/json/stations/search", {**common, "language": "tamil"})
    found = await radio_api("/json/stations/search", {**common, "name": text})
    if len(found) < 3:                                   # "suryan fm" -> also try each word / tags
        words = [w for w in text.lower().replace("fm", " ").split() if len(w) > 2]
        for w in words[:2]:
            found += await radio_api("/json/stations/search", {**common, "name": w})
        found += await radio_api("/json/stations/search", {**common, "tag": text.lower()})
    seen, out = set(), []
    for st in found:
        if st.get("stationuuid") in seen or not _good(st):
            continue
        seen.add(st.get("stationuuid"))
        out.append(st)
    return out[:limit]


def radio_track(st):
    where = ", ".join(x for x in (st.get("state"), st.get("country")) if x)
    return {"title": (st.get("name") or "Live radio").strip()[:100], "url": st.get("homepage") or _good(st),
            "stream_url": _good(st), "stream_time": time.time() + 10 ** 9, "duration": 0,
            "uploader": f"📻 Live radio · {where or st.get('language') or 'FM'}"[:80],
            "thumbnail": st.get("favicon") or None, "radio": True}


def link_track(url):
    return {"title": "Live radio stream", "url": url, "stream_url": url, "stream_time": time.time() + 10 ** 9,
            "duration": 0, "uploader": "📻 Live radio", "radio": True}


async def radio_pick(value):
    """Autocomplete value (station id), a pasted stream link, or a typed name -> track or None."""
    value = (value or "").strip()
    if value.startswith(("http://", "https://")):
        return link_track(value)
    if len(value) == 36 and value.count("-") == 4:
        found = await radio_api(f"/json/stations/byuuid/{value}")
        if found:
            return radio_track(found[0])
    found = await radio_search(value, 1)
    return radio_track(found[0]) if found else None


async def radio_autocomplete(interaction, current):
    try:
        found = await radio_search(current, 25)
    except Exception:
        found = []
    out = []
    for st in found[:25]:
        where = st.get("state") or st.get("country") or ""
        lang = (st.get("language") or "").split(",")[0]
        label = f"📻 {st.get('name', '').strip()}"[:60] + (f"  ·  {where}" if where else "") + (f"  ·  {lang}" if lang else "")
        out.append(app_commands.Choice(name=label[:100], value=st["stationuuid"]))
    return out


class RadioMenu(discord.ui.View):
    def __init__(self, user, stations):
        super().__init__(timeout=300)
        self.user, self.stations = user, {s["stationuuid"]: s for s in stations}
        sel = discord.ui.Select(placeholder="📻 Pick a station…", options=[
            discord.SelectOption(label=(s.get("name") or "?").strip()[:100], value=s["stationuuid"],
                                 description=", ".join(x for x in (s.get("state"), s.get("country"),
                                                                   (s.get("language") or "").split(",")[0]) if x)[:100],
                                 emoji="📻") for s in stations[:25]])
        sel.callback = self.picked
        self.add_item(sel)

    async def interaction_check(self, interaction):
        if interaction.user.id == self.user.id:
            return True
        await fail(interaction, "Type /radio to open your own list.")
        return False

    async def picked(self, interaction):
        st = self.stations.get(interaction.data["values"][0])
        if st is None:
            return await fail(interaction, "That station is gone, try again.")
        await play_tracks(interaction, [radio_track(st)], f"Tuning into {st.get('name', 'radio').strip()}",
                          "📻  Live radio")


@app_commands.command(name="radio", description="Live FM radio: Suryan FM, Hello FM, Mirchi, Radio City… or paste a stream link")
@app_commands.describe(station="Type a name (suryan, hello fm, mirchi…) or paste a stream link. Empty = top Tamil stations")
@app_commands.autocomplete(station=radio_autocomplete)
@app_commands.guild_only()
async def radio(interaction: discord.Interaction, station: str = None):
    if not station:
        found = await radio_search("", 25)
        if not found:
            return await fail(interaction, "The radio list didn't load. Try again in a moment.")
        body = [f"{_icon('cz_headset', '📻')}  **Tamil FM Radio**",
                "-# Most popular first  ·  `/radio suryan` or `/radio hello fm` to search any station in the world",
                "", *[f"`{i + 1:>2}`  **{(s.get('name') or '').strip()[:50]}**  ·  {s.get('state') or s.get('country') or ''}"
                      for i, s in enumerate(found[:12])]]
        e = discord.Embed(description="\n".join(body), color=discord.Color.from_rgb(64, 140, 255))
        return await interaction.response.send_message(embed=e, view=RadioMenu(interaction.user, found))

    async def source():
        track = await radio_pick(station)
        return [track] if track else []

    await play_tracks(interaction, source, "Tuning into the radio", "📻  Live radio")


async def quick_radio(message, query):
    """Typed 'radio suryan fm' (quick commands)."""
    track = await radio_pick(query)
    if track is None:
        return card("No station found with that name.", ok=False)
    fake = type("M", (), {})()
    fake.guild, fake.author, fake.channel = message.guild, message.author, message.channel
    fake.reply = message.reply
    member, guild = message.author, message.guild
    channel = member.voice.channel
    voice = guild.voice_client
    if voice is None:
        await channel.connect()
    elif voice.channel != channel and not (voice.is_playing() or voice.is_paused()):
        await voice.move_to(channel)
    item = dict(track)
    item["requested_by"] = member.id
    G["get_queue"](guild.id).append(item)
    voice = guild.voice_client
    busy = bool(voice and (voice.is_playing() or voice.is_paused()))
    if not busy:
        await G["start_next"](_ChannelCtx(message.channel))
    return card("Added to the queue" if busy else "Tuning in", f"📻 *{track['title']}*", user=member,
                icon_name="cz_headset", fallback="📻")


# =========================================================== PLAYLISTS =======
playlist = app_commands.Group(
    name="playlist", description="Your personal playlists", guild_only=True
)


def _lists(user_id):
    return playlists.setdefault(str(user_id), {})


def _key(name):
    return name.strip().lower()


async def _playlist_names(interaction: discord.Interaction, current: str):
    current = current.lower()
    names = [p["name"] for p in _lists(interaction.user.id).values()]
    return [app_commands.Choice(name=n, value=n) for n in names if current in n.lower()][:25]


async def _need_playlist(interaction, name):
    found = _lists(interaction.user.id).get(_key(name))
    if found is None:
        await fail(interaction, f"You don't have a playlist called **{name.strip()}**.")
    return found


@playlist.command(name="create", description="Create an empty playlist")
@app_commands.describe(name="Playlist name (up to 32 characters)")
async def playlist_create(interaction: discord.Interaction, name: app_commands.Range[str, 1, 32]):
    mine = _lists(interaction.user.id)
    if _key(name) in mine:
        await fail(interaction, f"You already have a playlist called **{name.strip()}**.")
        return
    if len(mine) >= MAX_PLAYLISTS:
        await fail(interaction, f"You can keep up to {MAX_PLAYLISTS} playlists. Delete one first.")
        return

    mine[_key(name)] = {"name": name.strip(), "tracks": []}
    _save(PLAYLISTS_FILE, playlists)
    await reply(interaction, card(
        "Playlist created", f"💿  **{name.strip()}**",
        "Add songs with `/playlist add`.", user=interaction.user,
    ))


@playlist.command(name="delete", description="Delete one of your playlists")
@app_commands.describe(name="Playlist to delete")
async def playlist_delete(interaction: discord.Interaction, name: str):
    found = await _need_playlist(interaction, name)
    if found is None:
        return
    _lists(interaction.user.id).pop(_key(name))
    _save(PLAYLISTS_FILE, playlists)
    await reply(interaction, card(
        "Playlist deleted", f"💿  **{found['name']}**", user=interaction.user,
    ))


@playlist.command(name="rename", description="Rename one of your playlists")
@app_commands.describe(name="Current name", new_name="New name (up to 32 characters)")
async def playlist_rename(
    interaction: discord.Interaction, name: str, new_name: app_commands.Range[str, 1, 32]
):
    found = await _need_playlist(interaction, name)
    if found is None:
        return
    mine = _lists(interaction.user.id)
    if _key(new_name) != _key(name) and _key(new_name) in mine:
        await fail(interaction, f"You already have a playlist called **{new_name.strip()}**.")
        return

    mine.pop(_key(name))
    found["name"] = new_name.strip()
    mine[_key(new_name)] = found
    _save(PLAYLISTS_FILE, playlists)
    await reply(interaction, card(
        "Playlist renamed", f"💿  **{new_name.strip()}**", user=interaction.user,
    ))


@playlist.command(name="add", description="Add the current song, or a song/link, to a playlist")
@app_commands.describe(name="Playlist", query="Song name or link (leave empty to add the current song)")
async def playlist_add(interaction: discord.Interaction, name: str, query: Optional[str] = None):
    found = await _need_playlist(interaction, name)
    if found is None:
        return

    await interaction.response.defer(thinking=True)

    if query:
        try:
            tracks = await _lookup(query)
        except Exception as exc:
            print(f"[music_extras] playlist add lookup error: {type(exc).__name__}: {exc}")
            tracks = []
    else:
        current = G["now_playing"].get(interaction.guild.id)
        tracks = [current] if current else []

    if not tracks:
        await interaction.followup.send(
            embed=card("No song found. Play something or give a song name/link.", ok=False), ephemeral=True
        )
        return

    have = {t["url"] for t in found["tracks"]}
    added = []
    for track in tracks:
        slim = _slim(track)
        if not slim or slim["url"] in have:
            continue
        if len(found["tracks"]) >= MAX_PLAYLIST_SONGS:
            break
        found["tracks"].append(slim)
        have.add(slim["url"])
        added.append(slim)

    if not added:
        await interaction.followup.send(
            embed=card("Nothing new to add (already there, or the playlist is full).", ok=False),
            ephemeral=True,
        )
        return

    _save(PLAYLISTS_FILE, playlists)
    detail = f"*{_short(added[0]['title'])}*" if len(added) == 1 else f"`{len(added)}` songs added"
    await interaction.followup.send(embed=card(
        f"Added to {found['name']}", detail,
        f"💿  `{len(found['tracks'])}` / {MAX_PLAYLIST_SONGS} songs", user=interaction.user,
    ))


@playlist.command(name="remove", description="Remove a song from a playlist by its number")
@app_commands.describe(name="Playlist", position="Song number (see /playlist list)")
async def playlist_remove(
    interaction: discord.Interaction, name: str, position: app_commands.Range[int, 1, 100]
):
    found = await _need_playlist(interaction, name)
    if found is None:
        return
    if position > len(found["tracks"]):
        await fail(interaction, f"**{found['name']}** has no song at position {position}.")
        return

    removed = found["tracks"].pop(position - 1)
    _save(PLAYLISTS_FILE, playlists)
    await reply(interaction, card(
        f"Removed from {found['name']}", f"*{_short(removed['title'])}*", user=interaction.user,
    ))


@playlist.command(name="list", description="Show your playlists, or the songs inside one")
@app_commands.describe(name="Playlist to open (leave empty to see all)")
async def playlist_list(interaction: discord.Interaction, name: Optional[str] = None):
    mine = _lists(interaction.user.id)

    if name:
        found = await _need_playlist(interaction, name)
        if found is None:
            return
        tracks = found["tracks"]
        if not tracks:
            await reply(interaction, card(
                found["name"], "This playlist is empty. Add songs with `/playlist add`.",
                icon_name="cz_headset", fallback="💿",
            ), ephemeral=True)
            return
        lines = [f"`{i}.`  {_short(t['title'])}" for i, t in enumerate(tracks[:20], start=1)]
        if len(tracks) > 20:
            lines.append(f"-# …and {len(tracks) - 20} more")
        await reply(interaction, card(
            f"💿 {found['name']}",
            f"-# {len(tracks)} song(s)  •  {_total_time(tracks)}",
            *lines, icon_name="cz_headset", fallback="💿",
        ), ephemeral=True)
        return

    if not mine:
        await reply(interaction, card(
            "You have no playlists yet", "Create one with `/playlist create`.",
            icon_name="cz_headset", fallback="💿",
        ), ephemeral=True)
        return

    lines = [
        f"💿  **{p['name']}**  —  `{len(p['tracks'])}` song(s)  •  {_total_time(p['tracks'])}"
        for p in mine.values()
    ]
    await reply(interaction, card(
        "Your Playlists", *lines, icon_name="cz_headset", fallback="💿",
    ), ephemeral=True)


@playlist.command(name="play", description="Play one of your playlists")
@app_commands.describe(name="Playlist to play", shuffle="Shuffle the songs first")
async def playlist_play(interaction: discord.Interaction, name: str, shuffle: bool = False):
    found = await _need_playlist(interaction, name)
    if found is None:
        return
    if not found["tracks"]:
        await fail(interaction, f"**{found['name']}** is empty. Add songs with `/playlist add`.")
        return

    tracks = [dict(t) for t in found["tracks"]]
    if shuffle:
        random.shuffle(tracks)
    await play_tracks(
        interaction, tracks, f"Playing {found['name']}",
        "🔀  Shuffled" if shuffle else "💿  Your playlist",
    )


for _cmd in (playlist_delete, playlist_rename, playlist_add, playlist_remove, playlist_list, playlist_play):
    _cmd.autocomplete("name")(_playlist_names)


# ============================================================ FAVORITES ======
favorite = app_commands.Group(
    name="favorite", description="Your favorite (liked) songs", guild_only=True
)


def _favorites(user_id):
    return G["liked_songs"].get(str(user_id), [])


@favorite.command(name="add", description="Add the current song to your favorites")
async def favorite_add(interaction: discord.Interaction):
    track = G["now_playing"].get(interaction.guild.id)
    if not track:
        await fail(interaction, "Nothing is playing right now.")
        return
    if G["like_track"](interaction.user.id, track):
        await reply(interaction, card(
            "Added to your favorites", f"*{_short(track.get('title'))}*",
            icon_name="cz_like", fallback="❤️", user=interaction.user,
        ))
    else:
        await fail(interaction, "That song is already in your favorites.")


@favorite.command(name="remove", description="Remove a song from your favorites by its number")
@app_commands.describe(position="Song number (see /favorite list)")
async def favorite_remove(interaction: discord.Interaction, position: app_commands.Range[int, 1, 100]):
    songs = _favorites(interaction.user.id)
    if position > len(songs):
        await fail(interaction, f"You have no favorite at position {position}.")
        return
    removed = songs.pop(position - 1)
    _save_liked()
    await reply(interaction, card(
        "Removed from your favorites", f"*{_short(removed.get('title'))}*",
        icon_name="cz_like", fallback="💔", user=interaction.user,
    ))


@favorite.command(name="list", description="Show your favorite songs")
async def favorite_list(interaction: discord.Interaction):
    songs = _favorites(interaction.user.id)
    if not songs:
        await reply(interaction, card(
            "No favorites yet", "Press **Like** on the player or use `/favorite add`.",
            icon_name="cz_like", fallback="❤️",
        ), ephemeral=True)
        return
    lines = [f"`{i}.`  [{_short(s.get('title'), 50)}]({s.get('url')})" for i, s in enumerate(songs[:25], start=1)]
    if len(songs) > 25:
        lines.append(f"-# …and {len(songs) - 25} more")
    await reply(interaction, card(
        "Your Favorites", f"-# {len(songs)} song(s)", *lines,
        icon_name="cz_like", fallback="❤️",
    ), ephemeral=True)


@favorite.command(name="play", description="Play your favorite songs")
@app_commands.describe(shuffle="Shuffle the songs first")
async def favorite_play(interaction: discord.Interaction, shuffle: bool = False):
    songs = _favorites(interaction.user.id)
    if not songs:
        await fail(interaction, "You have no favorites yet. Press **Like** on the player!")
        return
    tracks = [dict(s) for s in songs]
    if shuffle:
        random.shuffle(tracks)
    await play_tracks(
        interaction, tracks, "Playing your favorites",
        "🔀  Shuffled" if shuffle else "❤️  Liked songs",
    )


# =========================================================== ADMIN ===========
music = app_commands.Group(
    name="music",
    description="Server music settings",
    default_permissions=discord.Permissions(manage_guild=True),
    guild_only=True,
)


def _is_admin(interaction):
    return interaction.guild is not None and interaction.user.guild_permissions.manage_guild


@music.command(name="defaultvolume", description="Volume the bot starts at whenever it joins voice")
@app_commands.describe(level="0 to 100")
async def music_defaultvolume(interaction: discord.Interaction, level: app_commands.Range[int, 0, 100]):
    if not _is_admin(interaction):
        await fail(interaction, "You need the **Manage Server** permission for this.")
        return

    settings.setdefault(str(interaction.guild.id), {})["default_volume"] = level
    _save(SETTINGS_FILE, settings)

    voice = interaction.guild.voice_client
    idle = not (voice and (voice.is_playing() or voice.is_paused()))
    if idle:
        G["volumes"][interaction.guild.id] = level / 100

    await reply(interaction, card(
        "Default volume saved",
        f"{_icon('cz_volume', '🔊')}  Starts at  `{level}%`  every time I join voice",
        None if idle else "-# The current song keeps its volume. Use `/volume` to change it now.",
        icon_name="cz_volume", fallback="🔊", user=interaction.user,
    ))


@music.command(name="settings", description="Show this server's music settings")
async def music_settings(interaction: discord.Interaction):
    if not _is_admin(interaction):
        await fail(interaction, "You need the **Manage Server** permission for this.")
        return

    guild = interaction.guild
    conf = settings.get(str(guild.id), {})
    default = conf.get("default_volume")
    stay = "On" if G["stay_connected"].get(guild.id) else "Off"

    import cz_ui as _cu
    req = conf.get("request_channel")
    await _cu.send_view(interaction, _cu.neon_view(guild, "cz_gear", "⚙️", "Music Settings", "how music works in this server", [
        _cu.row("cz_volume", "🔊", "Default volume", f"{default}%" if default is not None else "not set (50%)"),
        _cu.row("cz_vol_up", "🔊", "Current volume", f"{int(round(G['volumes'].get(guild.id, 0.5) * 100))}%"),
        None,
        _cu.onoff_row("cz_autoplay", "♾️", "Autoplay", bool(G["autoplay"].get(guild.id))),
        _cu.onoff_row("cz_loop", "🔁", "Loop", bool(G["loop_song"].get(guild.id))),
        _cu.onoff_row("cz_timer", "🕒", "24/7 mode", stay == "On"),
        None,
        f"{_icon('cz_hash', '#️⃣')}  **Song request channel**  ›  {f'<#{req}>' if req else '`off`'}",
    ], footer="Change with /music defaultvolume · /music requestchannel · /247 · /autoplay · /loop"), ephemeral=True)


@music.command(name="requestchannel", description="A channel where typing a song name plays it (empty = turn off)")
@app_commands.describe(channel="The song request channel (leave empty to turn it off)")
async def music_requestchannel(interaction: discord.Interaction, channel: Optional[discord.TextChannel] = None):
    if not _is_admin(interaction):
        await fail(interaction, "You need the **Manage Server** permission for this.")
        return
    conf = settings.setdefault(str(interaction.guild.id), {})
    conf["request_channel"] = channel.id if channel else None
    _save(SETTINGS_FILE, settings)
    if channel is None:
        await reply(interaction, card("Song request channel off", user=interaction.user,
                                      icon_name="cz_headset", fallback="🎧"))
        return
    try:
        await channel.send(embed=card(
            "Song Requests",
            "Join a voice channel and **type a song name or link here**. I'll play it. 🎧",
            "-# Your message is cleaned up after I add the song  ·  the player shows up here",
            icon_name="cz_headset", fallback="🎧"))
    except discord.HTTPException:
        pass
    await reply(interaction, card("Song request channel set", f"{channel.mention}",
                                  "-# Typing a song name there plays it", user=interaction.user,
                                  icon_name="cz_headset", fallback="🎧"))


class _ChannelCtx:
    """start_next() only needs .guild, .channel and .send()."""
    def __init__(self, channel):
        self.guild, self.channel = channel.guild, channel

    async def send(self, *args, **kwargs):
        return await self.channel.send(*args, **kwargs)


async def _tidy(message, delay=8):
    await asyncio.sleep(delay)
    try:
        await message.delete()
    except discord.HTTPException:
        pass


async def _on_request(message):
    """Song request channel: a typed song name / link is played."""
    if message.guild is None or message.author.bot or not message.content:
        return
    conf = settings.get(str(message.guild.id), {})
    if message.channel.id != conf.get("request_channel"):
        return
    query = message.content.strip()
    asyncio.create_task(_tidy(message, 3))
    if query.startswith(("/", "?", "!")) or len(query) > 300:
        return
    await play_from_message(message, query, tidy=True)


async def play_from_message(message, query, tidy=False):
    """Play a typed song name / link for message.author (request channel and quick 'play' command)."""
    guild, member = message.guild, message.author

    async def say(embed):
        try:
            if tidy:
                sent = await message.channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
                asyncio.create_task(_tidy(sent, 10))
            else:
                await message.reply(embed=embed, mention_author=False, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            pass

    if not member.voice or not member.voice.channel:
        return await say(card("Join a voice channel first, bro! 🎧", ok=False))
    channel = member.voice.channel
    voice = guild.voice_client
    busy = bool(voice and (voice.is_playing() or voice.is_paused()))
    if voice and busy and voice.channel != channel and not member.guild_permissions.manage_guild:
        return await say(card(f"I'm playing in {voice.channel.name}. Join that channel to add songs.", ok=False))
    try:
        tracks = await _lookup(query)
    except Exception as exc:
        print(f"[music_extras] request lookup error: {type(exc).__name__}: {exc}")
        tracks = []
    if not tracks:
        return await say(card("No playable songs found.", ok=False))
    if not query.startswith("http"):
        tracks = tracks[:1]                        # a search gives one song, a playlist link gives all
    try:
        voice = guild.voice_client
        if voice is None:
            await channel.connect()
        elif voice.channel != channel and not busy:
            await voice.move_to(channel)
    except Exception as exc:
        print(f"[music_extras] request connect error: {exc}")
        return await say(card("I couldn't join your voice channel.", ok=False))
    items = []
    for track in tracks:
        item = dict(track)
        item.pop("_task", None)
        item["requested_by"] = member.id
        items.append(item)
    G["get_queue"](guild.id).extend(items)
    per_server = stats.setdefault(str(guild.id), {})
    per_server[str(member.id)] = per_server.get(str(member.id), 0) + 1
    voice = guild.voice_client
    busy = bool(voice and (voice.is_playing() or voice.is_paused()))
    title = _short(items[0].get("title")) if len(items) == 1 else f"{len(items)} songs"
    await say(card("Added to the queue" if busy else "Starting", f"*{title}*", user=member,
                   icon_name="cz_headset", fallback="🎧"))
    if not busy:
        await G["start_next"](_ChannelCtx(message.channel))


MUSIC_WORDS = {"radio", "fm", "join", "leave", "play", "skip", "previous", "pause", "resume", "stop", "shuffle", "loop",
               "autoplay", "volume", "queue", "nowplaying", "247", "clearqueue", "remove"}
MUSIC_ALIASES = {"p": "play", "s": "skip", "next": "skip", "back": "previous", "prev": "previous",
                 "ap": "autoplay", "vol": "volume", "q": "queue", "np": "nowplaying", "24/7": "247", "24_7": "247",
                 "cq": "clearqueue", "disconnect": "leave", "fuckoff": "leave", "summon": "join", "repeat": "loop",
                 "rm": "remove", "unpause": "resume"}


async def quick_music(message, word, args):
    """Typed music commands (owner / admins, checked by quickcmds).
    Returns an embed to reply with, False when it already answered, or None for normal chat."""
    guild, member = message.guild, message.author
    voice = guild.voice_client
    you_vc = member.voice.channel if member.voice else None
    with_bot = bool(voice and you_vc and voice.channel == you_vc)
    ok = lambda text, *lines: card(text, *lines, user=member, icon_name="cz_headset", fallback="🎧")
    no = lambda text: card(text, ok=False)

    if word == "play":
        query = " ".join(args).strip()
        if not query:
            return None
        if you_vc is None:
            return no("Join a voice channel first, then type `play song name`.")
        await play_from_message(message, query)
        return False
    if word in ("radio", "fm"):
        query = " ".join(args).strip()
        if not query:
            return None
        if you_vc is None:
            return no("Join a voice channel first, then type `radio suryan fm`.")
        return await quick_radio(message, query + (" fm" if word == "fm" else ""))
    if word == "volume":
        if len(args) != 1 or not args[0].rstrip("%").isdigit() or voice is None:
            return None
        amount = max(0, min(100, int(args[0].rstrip("%"))))
        G["volumes"][guild.id] = amount / 100
        if voice.source and isinstance(voice.source, discord.PCMVolumeTransformer):
            voice.source.volume = amount / 100
        return ok(f"Volume set to {amount}% 🔊")
    if word == "remove":
        if len(args) != 1 or not args[0].isdigit() or voice is None:
            return None
        items = G["get_queue"](guild.id)
        n = int(args[0])
        if not 1 <= n <= len(items):
            return no("That queue position doesn't exist.")
        gone = items.pop(n - 1)
        return ok(f"Removed **{_short(gone.get('title'))}**")
    if args:
        return None                                     # "join us later": normal chat

    if word == "join":
        if you_vc is None:
            return None
        if voice and voice.channel == you_vc:
            return no("I'm already in your voice channel.")
        if not you_vc.permissions_for(guild.me).connect:
            return no("I don't have permission to join that voice channel.")
        if voice is None:
            await you_vc.connect()
        else:
            await voice.move_to(you_vc)
        return ok("Joined the voice channel", you_vc.mention)
    if word == "leave":
        if voice is None:
            return None
        gid = guild.id
        G["get_queue"](gid).clear()
        G["now_playing"].pop(gid, None)
        G["loop_song"][gid] = False
        G["autoplay"][gid] = False
        G["history"].pop(gid, None)
        try:
            await G["remove_player_controls"](gid)
        except Exception:
            pass
        await voice.disconnect()
        return ok("Left the voice channel 👋")
    if word == "247":
        if voice is None and you_vc is None:
            return None
        sc = G["stay_connected"]
        sc[guild.id] = not sc.get(guild.id, False)
        return ok("24/7 mode **ON** · I'll stay in voice" if sc[guild.id] else "24/7 mode **OFF** · I'll leave when music ends")
    if word in ("queue", "nowplaying"):
        if voice is None:
            return None
        current = G["now_playing"].get(guild.id)
        if word == "nowplaying":
            if not current:
                return no("Nothing is playing right now.")
            return ok("Now playing", f"*{_short(current.get('title'))}*")
        items = G["get_queue"](guild.id)
        lines = [f"`{i:>2}`  {_short(t.get('title'), 60)}" for i, t in enumerate(items[:15], 1)]
        if len(items) > 15:
            lines.append(f"-# …and {len(items) - 15} more")
        head = f"▶️  {_short(current.get('title'))}" if current else ""
        return card("Music Queue", head, *(lines or ["-# No upcoming songs  ·  type `play song name`"]),
                    icon_name="cz_list", fallback="📋")
    if not with_bot:
        return None                                     # skip / pause / stop…: only when you're with the bot
    if word == "clearqueue":
        G["get_queue"](guild.id).clear()
        return ok("Cleared the upcoming songs")
    func = G.get({"loop": "music_toggle_loop", "autoplay": "music_toggle_autoplay"}.get(word, f"music_{word}"))
    if func is None:
        return None
    done, text = await func(guild)
    return ok(text) if done else no(text)


async def quick_control(message, op):
    """Quick text command: skip / pause / resume / stop."""
    func = G.get(f"music_{op}")
    if func is None:
        return
    ok, text = await func(message.guild)
    try:
        await message.reply(embed=card(text, ok=ok, user=message.author if ok else None,
                                       icon_name="cz_headset", fallback="🎧") if ok else card(text, ok=False),
                            mention_author=False, allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        pass


# ====================================================== /leaderboard (VC) ====
def _long_time(seconds):
    """3y 2mo 5d · 4h 12m style, only the parts that matter."""
    seconds = int(seconds)
    parts = []
    for size, unit in ((365 * 86400, "y"), (30 * 86400, "mo"), (86400, "d"), (3600, "h"), (60, "m")):
        if seconds >= size:
            parts.append(f"{seconds // size}{unit}")
            seconds %= size
    return " ".join(parts[:3]) or "< 1m"


def _vc_totals(guild_id):
    """Saved seconds plus the time of everyone sitting in voice right now."""
    g = vc_time.get(str(guild_id), {})
    totals = {int(k): v for k, v in g.get("users", {}).items()}
    now = time.time()
    for (gid, uid), start in _vc_live.items():
        if gid == guild_id:
            totals[uid] = totals.get(uid, 0) + (now - start)
    return totals


def _bar(value, best, width=8):
    filled = max(1, round(width * value / best)) if best else 0
    return "▰" * filled + "▱" * (width - filled)


@app_commands.command(name="leaderboard", description="Who spent the most time in voice channels")
@app_commands.guild_only()
async def leaderboard(interaction: discord.Interaction):
    guild = interaction.guild
    totals = _vc_totals(guild.id)
    ranked = [(uid, secs) for uid, secs in sorted(totals.items(), key=lambda kv: kv[1], reverse=True)
              if secs >= 60 and guild.get_member(uid) is not None]
    since = vc_time.get(str(guild.id), {}).get("since") or time.time()
    if not ranked:
        await reply(interaction, card(
            "VC Leaderboard", "-# Nobody has spent a minute in voice yet. Hop in a VC to get on the board!",
            f"-# Counting since <t:{int(since)}:D>", icon_name="cz_crown", fallback="🏆"), ephemeral=True)
        return
    best = ranked[0][1]
    medals = [_icon("cz_gold", "🥇"), _icon("cz_silver", "🥈"), _icon("cz_bronze", "🥉")]
    lines = []
    for i, (uid, secs) in enumerate(ranked[:10]):
        place = medals[i] if i < 3 else f"`{i + 1:>2}.`"
        live = "  🔴" if (guild.id, uid) in _vc_live else ""
        lines.append(f"{place}  <@{uid}>{live}\n-# {_bar(secs, best)}  **{_long_time(secs)}**")
    mine = next(((i, s) for i, (u, s) in enumerate(ranked) if u == interaction.user.id), None)
    you = (f"{_icon('cz_user', '👤')}  **You**  ┃  #{mine[0] + 1}  ·  `{_long_time(mine[1])}`" if mine
           else f"{_icon('cz_user', '👤')}  **You**  ┃  not on the board yet")
    total = sum(s for _, s in ranked)
    await reply(interaction, card(
        "VC Leaderboard", f"-# Most time in voice  ·  {guild.name}", "-# ⠀", *lines, "-# ⠀", you,
        f"{_icon('cz_headset', '🎧')}  **Server total**  ┃  `{_long_time(total)}`  ·  {len(ranked)} members",
        f"-# 🔴 = in voice right now  ·  counting since <t:{int(since)}:D>",
        icon_name="cz_crown", fallback="🏆", thumb=guild.icon.url if guild.icon else None,
    ), ephemeral=False)


def _vc_stop(guild_id, user_id):
    start = _vc_live.pop((guild_id, user_id), None)
    if start is None:
        return
    g = vc_time.setdefault(str(guild_id), {"since": time.time(), "users": {}})
    users = g.setdefault("users", {})
    users[str(user_id)] = int(users.get(str(user_id), 0) + (time.time() - start))
    try:
        _save(VC_FILE, vc_time)
    except OSError as exc:
        print(f"[music_extras] couldn't save VC time: {exc}")


def _counts(state):
    """In a voice channel that counts (not the AFK channel)."""
    ch = state.channel
    return ch is not None and ch != getattr(ch.guild, "afk_channel", None)


async def _track_vc(member, before, after):
    if member.bot:
        return
    key = (member.guild.id, member.id)
    if _counts(after) and key not in _vc_live:
        vc_time.setdefault(str(member.guild.id), {"since": time.time(), "users": {}})
        _vc_live[key] = time.time()
    elif not _counts(after):
        _vc_stop(*key)


async def _vc_ready():
    """After a (re)start: start counting for everyone already sitting in voice."""
    for guild in _bot.guilds:
        for channel in guild.voice_channels + guild.stage_channels:
            if channel == guild.afk_channel:
                continue
            for m in channel.members:
                if not m.bot and (guild.id, m.id) not in _vc_live:
                    vc_time.setdefault(str(guild.id), {"since": time.time(), "users": {}})
                    _vc_live[(guild.id, m.id)] = time.time()


# ======================================================== event listeners ====
async def _on_voice_state_update(member, before, after):
    """Apply the server's default volume when the bot joins a voice channel."""
    if _bot.user is None or member.id != _bot.user.id:
        return
    if before.channel is None and after.channel is not None:
        level = settings.get(str(member.guild.id), {}).get("default_volume")
        if level is not None:
            G["volumes"][member.guild.id] = level / 100


COUNTED = {"play", "radio", "playlist play", "favorite play"}


async def _on_command_completion(interaction, command):
    """Counts play requests for /stats and /leaderboard."""
    if interaction.guild is None or command.qualified_name not in COUNTED:
        return
    per_server = stats.setdefault(str(interaction.guild.id), {})
    key = str(interaction.user.id)
    per_server[key] = per_server.get(key, 0) + 1
    try:
        _save(STATS_FILE, stats)
    except OSError as exc:
        print(f"[music_extras] couldn't save stats: {exc}")


# ================================================================ setup ======
def setup_music_extras(bot, bot_globals):
    global G, _bot, playlists, stats, settings, vc_time
    if getattr(bot, "_chill_music_extras", False):
        return
    bot._chill_music_extras = True
    try:
        bot.add_view(StatsView(None, "server"))   # music stats menu keeps working after a restart
    except Exception as error:
        print(f"[music stats] persistent view not added: {error!r}")

    G = bot_globals
    _bot = bot
    playlists = _load(PLAYLISTS_FILE)
    stats = _load(STATS_FILE)
    settings = _load(SETTINGS_FILE)
    vc_time = _load(VC_FILE)

    for command in (
        jump, movesong, replay, removedupes,
        join, move, vcstatus,
        songinfo, radio, filter_cmd,
        playlist, favorite, music,
    ):
        bot.tree.add_command(command)

    bot.add_listener(_on_voice_state_update, "on_voice_state_update")
    bot.add_listener(_on_command_completion, "on_app_command_completion")
    bot.add_listener(_track_vc, "on_voice_state_update")
    bot.add_listener(_vc_ready, "on_ready")
    bot.add_listener(_on_request, "on_message")
    print("[music_extras] extra music commands loaded")
