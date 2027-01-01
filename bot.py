
import os
import asyncio
import discord
from discord.ext import commands, tasks
import yt_dlp
import requests
from bs4 import BeautifulSoup
from PIL import Image, ImageDraw, ImageFont, ImageOps
from io import BytesIO

FFMPEG_PATH = r"D:\chill_zone_bot\ffmpeg-8.1.2-essentials_build\bin\ffmpeg.exe"
if not os.path.exists(FFMPEG_PATH):                 # Linux host: ffmpeg from the system, else from pip
    import shutil as _shutil
    FFMPEG_PATH = _shutil.which("ffmpeg")
    if not FFMPEG_PATH:
        try:
            import imageio_ffmpeg                      # panel hosts (bot-hosting.net): pip install imageio-ffmpeg
            FFMPEG_PATH = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            FFMPEG_PATH = "ffmpeg"
print(f"[ffmpeg] using {FFMPEG_PATH}")

intents = discord.Intents.default()
intents.members = True
intents.message_content = True

bot = commands.Bot(command_prefix=commands.when_mentioned, intents=intents)

import re
import json
import random
import time

BRAND_RED = discord.Color.from_rgb(220, 20, 40)
LIKED_FILE = "liked_songs.json"

# Per-server player state (the queue/now_playing/loop/autoplay dicts live further down)
history = {}            # guild_id -> finished tracks, newest last (for "Previous")
last_played = {}        # guild_id -> last track that started (autoplay uses it)
suppress_history = {}   # guild_id -> True while "Previous" swaps tracks
audio_filters = {}      # guild_id -> filter key from AUDIO_FILTERS (/filter)
AUDIO_FILTERS = {       # key: (label, FFmpeg audio filter)  · everything is resampled to 48 kHz first
    "off": ("Normal", None),
    "bass": ("Bass Boost", "bass=g=10:f=110,dynaudnorm=f=200"),
    "nightcore": ("Nightcore", "aresample=48000,asetrate=48000*1.25,aresample=48000"),
    "slowed": ("Slowed + Reverb", "aresample=48000,asetrate=48000*0.88,aresample=48000,aecho=0.8:0.88:60:0.35"),
    "8d": ("8D Audio", "apulsator=hz=0.08"),
    "vaporwave": ("Vaporwave", "aresample=48000,asetrate=48000*0.8,aresample=48000"),
    "treble": ("Clear Vocals", "treble=g=5,highpass=f=80"),
}
music_ctx = {}          # guild_id -> context used to post player messages
player_messages = {}    # guild_id -> the one message that currently has controls
play_clock = {}         # guild_id -> {start, paused_at, paused_total} for the progress bar
played_ids = {}         # guild_id -> recent YouTube ids (stops autoplay repeating)


def fmt_track_duration(seconds):
    if not seconds:
        return "Live / Unknown"
    seconds = int(seconds)
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h {minutes:02d}m {secs:02d}s"
    return f"{minutes:02d}m {secs:02d}s"


def youtube_id(url):
    match = re.search(r"(?:v=|youtu\.be/)([A-Za-z0-9_-]{11})", url or "")
    return match.group(1) if match else None


def md_safe(text):
    return (text or "Unknown title").replace("[", "(").replace("]", ")")


ACTION_ICONS = (            # keyword in the message -> neon icon (+ plain fallback)
    ("paused", "cz_pause", "⏸️"),
    ("resumed", "cz_play", "▶️"),
    ("skipped", "cz_skip", "⏭️"),
    ("going back", "cz_previous", "⏮️"),
    ("stopped", "cz_stop", "⏹️"),
    ("autoplay", "cz_autoplay", "♾️"),
    ("loop", "cz_loop", "🔁"),
    ("volume", "cz_volume", "🔊"),
    ("liked", "cz_like", "❤️"),
)


def action_embed(text, user=None, ok=True):
    """Status card:  <neon icon> Successfully paused the player  /  <icon> Action by name"""
    clean = text.replace("**", "").strip()      # no bold-inside-bold, Discord would mangle it
    lowered = clean.lower()

    icon = neon_text("cz_ok", "✅") if ok else neon_text("cz_error", "❌")
    if ok:
        for keyword, name, fallback in ACTION_ICONS:
            if keyword in lowered:
                icon = neon_text(name, fallback)
                break

    # "Successfully skipped <song>" -> headline + the song title on its own line
    head, detail = clean, ""
    for prefix in ("Successfully skipped ", "Going back to "):
        if clean.startswith(prefix) and len(clean) > len(prefix):
            head, detail = prefix.strip(), clean[len(prefix):].rstrip(".")
            break

    lines = [f"{icon}  **{head}**"]
    if detail:
        lines.append(f"*{detail}*")
    if user is not None:
        lines.append("-# ⠀")
        lines.append(f"{neon_text('cz_user', '👤')}  Action by  **{user.name}**")

    embed = discord.Embed(
        description="\n".join(lines),
        color=BRAND_RED if ok else discord.Color.dark_grey()
    )
    footer = "👑 Chill Zone Music"
    if bot.user:
        embed.set_footer(text=footer, icon_url=bot.user.display_avatar.url)
    else:
        embed.set_footer(text=footer)
    return embed


def fmt_clock(seconds):
    seconds = max(0, int(seconds or 0))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


PROGRESS_WIDTH = 14


def play_position(guild_id):
    """Seconds into the current song (stops counting while paused)."""
    clock = play_clock.get(guild_id)
    if not clock:
        return 0.0
    end = clock["paused_at"] if clock["paused_at"] is not None else time.monotonic()
    return max(0.0, end - clock["start"] - clock["paused_total"])


def progress_bar(position, duration):
    dot = neon_text("cz_dot", "🔴")
    if not duration:
        return dot + " `LIVE / unknown length`"
    knob = min(PROGRESS_WIDTH - 1, int(min(1.0, position / duration) * PROGRESS_WIDTH))
    bar = "▬" * knob + dot + "▬" * (PROGRESS_WIDTH - 1 - knob)
    return f"`{fmt_clock(position)}` {bar} `{fmt_clock(duration)}`"


def build_now_playing_embed(guild_id, track):
    requester = track.get("requested_by")
    if requester and bot.user and requester == bot.user.id:
        who = "Autoplay"
    elif requester:
        who = f"<@{requester}>"
    else:
        who = "Unknown"

    guild = bot.get_guild(guild_id)
    voice = guild.voice_client if guild else None
    paused = bool(voice and voice.is_paused())
    duration = track.get("duration")

    gap = "-# ⠀"      # a small blank line (half height of a normal one)
    lines = [progress_bar(play_position(guild_id), duration), gap]
    lines.append(
        f"{neon_text('cz_timer', '⏱')} `{fmt_clock(duration) if duration else 'Live'}`  ┃  "
        f"{neon_text('cz_volume', '🔊')} `{int(volumes.get(guild_id, 0.5) * 100)}%`  ┃  "
        f"{neon_text('cz_loop', '🔁')} `{'On' if loop_song.get(guild_id) else 'Off'}`  ┃  "
        f"{neon_text('cz_autoplay', '♾️')} `{'On' if autoplay.get(guild_id) else 'Off'}`"
    )
    lines.append(gap)
    lines.append(f"{neon_text('cz_headset', '🎧')} Requested by {who}")

    embed = discord.Embed(
        title=(track.get("title") or "Unknown title")[:250],
        url=track.get("url"),
        description="\n".join(lines),
        color=BRAND_RED,
    )
    embed.set_author(name="⏸  PAUSED" if paused else "▶  NOW PLAYING")

    if track.get("thumbnail"):
        embed.set_image(url=track["thumbnail"])

    footer = f"👑 Chill Zone Music  •  {len(get_queue(guild_id))} in queue"
    if bot.user:
        embed.set_footer(text=footer, icon_url=bot.user.display_avatar.url)
    else:
        embed.set_footer(text=footer)
    return embed


# ---- picture player card (player_card.py) ----------------------------------
# Layout (like Beatrice): text lines -> big song thumbnail -> blue player card -> buttons,
# all inside one Components V2 container. If Discord refuses it, the old embed is used.
import player_card

PLAYER_BLUE = discord.Color.from_rgb(64, 140, 255)
PLAYER_UPDATE_SECONDS = 20     # new animated card every 20 s (the GIF itself moves every second)
player_last_edit = {}          # guild_id -> time.monotonic() of the last card upload
player_mode = {}               # guild_id -> "v2" or "embed" (what the live player message is)


def player_text(guild_id, track):
    title = md_safe(track.get("title"))[:200]
    url = track.get("url")
    note = neon_text("cz_play", "🎶")
    short = title if len(title) <= 60 else title[:59].rstrip() + "…"
    lines = [f"### {note} [{short}]({url})" if url else f"### {note} {short}"]

    requester = track.get("requested_by")
    if requester and bot.user and requester == bot.user.id:
        who = "Autoplay"
    elif requester:
        who = f"<@{requester}>"
    else:
        who = "Unknown"
    lines.append(f"{neon_text('cz_headset', '🎧')} **Requested by** {who}")

    return "\n".join(lines)                   # "Up next" is shown inside the player card


def _requester_name(guild_id, track):
    guild = bot.get_guild(guild_id)
    requester = track.get("requested_by")
    if requester and bot.user and requester == bot.user.id:
        return "Autoplay"
    if requester:
        member = guild.get_member(requester) if guild else None
        user = member or bot.get_user(requester)
        if user:
            return user.display_name
    return "Unknown"


import concurrent.futures
import functools

_card_pool = None


def _card_executor():
    """A separate Python process draws the cards, so drawing never freezes the bot
    (buttons, heartbeat and the music keep running while a GIF is made)."""
    global _card_pool
    if _card_pool is None:
        _card_pool = concurrent.futures.ProcessPoolExecutor(max_workers=1)
    return _card_pool


async def _draw_card(**kwargs):
    global _card_pool
    loop = asyncio.get_running_loop()
    try:
        return await loop.run_in_executor(_card_executor(), functools.partial(player_card.render, **kwargs))
    except Exception as exc:
        print(f"[player] card process failed, drawing in a thread instead: {type(exc).__name__}: {exc}")
        _card_pool = None
        return await asyncio.to_thread(player_card.render, **kwargs)


async def render_player_card(guild_id, track, still=False):
    """discord.File with the blue card, or None if drawing failed.
    still=True: one quick frame now; the animated card follows a few seconds later."""
    try:
        guild = bot.get_guild(guild_id)
        voice = guild.voice_client if guild else None
        queue = get_queue(guild_id)
        data = await _draw_card(
            title=track.get("title"),
            artist=track.get("uploader") or track.get("artist"),
            position=play_position(guild_id) + (0 if still else 1.0),   # ~1 s for upload + loading
            duration=track.get("duration"),
            paused=bool(voice and voice.is_paused()),
            volume=int(volumes.get(guild_id, 0.5) * 100),
            loop=loop_song.get(guild_id),
            autoplay=autoplay.get(guild_id),
            requester=_requester_name(guild_id, track),
            up_next=(queue[0].get("title") or queue[0].get("query")) if queue else None,
            still=still,
        )
        now = time.monotonic()
        player_last_edit[guild_id] = (now - PLAYER_UPDATE_SECONDS + 3) if still else now
        return discord.File(BytesIO(data), filename="player.gif")
    except Exception as exc:
        print(f"Player card error: {type(exc).__name__}: {exc}")
        return None


class PlayerLayout(discord.ui.LayoutView):
    """The whole player message. Buttons are copies of MusicPlayerView's buttons
    (same labels, emojis and actions), so the controls work exactly as before."""

    def __init__(self, guild_id, track, has_card, buttons=True):
        super().__init__(timeout=None)
        box = discord.ui.Container(accent_colour=PLAYER_BLUE)
        box.add_item(discord.ui.TextDisplay(player_text(guild_id, track)))
        if track.get("thumbnail"):
            box.add_item(discord.ui.MediaGallery(discord.MediaGalleryItem(track["thumbnail"])))
        if has_card:
            box.add_item(discord.ui.MediaGallery(discord.MediaGalleryItem("attachment://player.gif")))
        if buttons:                          # sound effects menu inside the card, right under the player
            box.add_item(discord.ui.ActionRow(filter_menu(guild_id)))
        self.add_item(box)
        if buttons:                          # buttons sit under the box (full width: 3 per row on phones too)
            rows = {}
            for child in MusicPlayerView(guild_id).children:
                copy = discord.ui.Button(label=child.label, emoji=child.emoji, style=child.style)
                copy.callback = child.callback
                rows.setdefault(child.row or 0, []).append(copy)
            for r in sorted(rows):
                self.add_item(discord.ui.ActionRow(*rows[r]))


FILTER_EMOJI = {   # neon emoji name, normal emoji if the neon one didn't load
    "off": ("cza_music", "🎵"), "bass": ("cz_volume", "🔊"), "nightcore": ("cza_spark", "⚡"),
    "slowed": ("cz_timer", "🌙"), "8d": ("cz_headset", "🎧"), "vaporwave": ("cz_loop", "🌊"),
    "treble": ("cz_speaker", "🎤")}
FILTER_SUB = {"off": "No effect, the song as it is", "bass": "Deep, punchy bass", "nightcore": "Faster + higher pitch",
              "slowed": "Slow, dreamy, with echo", "8d": "Sound moves around your head (use headphones)",
              "vaporwave": "Slow, low and retro", "treble": "Sharper voice, less mud"}


def filter_menu(guild_id):
    """Drop-down under the player: pick a sound effect, it applies to the song right away."""
    now = audio_filters.get(guild_id, "off")
    menu = discord.ui.Select(
        placeholder=f"✦ Sound effect: {AUDIO_FILTERS.get(now, ('Normal', None))[0]}  ·  tap to change",
        options=[discord.SelectOption(label=label, value=key, description=FILTER_SUB.get(key, "")[:100],
                                      emoji=neon(*FILTER_EMOJI.get(key, ("cza_music", "🎵"))), default=key == now)
                 for key, (label, _) in AUDIO_FILTERS.items()])

    async def picked(interaction):
        allowed, why = can_control(interaction)
        if not allowed:
            return await interaction.response.send_message(embed=action_embed(why, ok=False), ephemeral=True)
        key = menu.values[0]
        gid = interaction.guild.id
        audio_filters[gid] = key
        label = AUDIO_FILTERS[key][0]
        await interaction.response.send_message(embed=action_embed(
            f"🎚️ Sound effect: **{label}**" + ("" if key == "off" else "  ·  stays on for every song")), ephemeral=True)
        voice = interaction.guild.voice_client
        current = now_playing.get(gid)
        if current and voice and (voice.is_playing() or voice.is_paused()) and not current.get("radio"):
            current["_seek"] = int(play_position(gid))          # restart this song where it was, with the effect
            if not loop_song.get(gid):
                again = dict(current)
                again.pop("_task", None)
                get_queue(gid).insert(0, again)
                suppress_history[gid] = True
            voice.stop()
        elif current and voice and current.get("radio"):
            current["_seek"] = 0
            again = dict(current)
            get_queue(gid).insert(0, again)
            suppress_history[gid] = True
            voice.stop()
    menu.callback = picked
    return menu


async def player_edit_kwargs(guild_id, track, still=False):
    """Arguments for message.edit / response.edit_message, matching the message's style."""
    if player_mode.get(guild_id) == "embed":
        return {"embed": build_now_playing_embed(guild_id, track), "view": MusicPlayerView(guild_id)}
    file = await render_player_card(guild_id, track, still=still)
    return {"view": PlayerLayout(guild_id, track, file is not None),
            "attachments": [file] if file else [],
            "allowed_mentions": discord.AllowedMentions.none()}


async def send_player(ctx, guild_id, track):
    file = await render_player_card(guild_id, track, still=True)    # fast first card
    extra = {"file": file} if file else {}
    try:
        message = await ctx.send(view=PlayerLayout(guild_id, track, file is not None),
                                 allowed_mentions=discord.AllowedMentions.none(), **extra)
        player_mode[guild_id] = "v2"
    except Exception as exc:
        print(f"New player layout failed, using the old one: {type(exc).__name__}: {exc}")
        message = await ctx.send(embed=build_now_playing_embed(guild_id, track), view=MusicPlayerView(guild_id))
        player_mode[guild_id] = "embed"
    return message


async def edit_player(message, guild_id, track, view=None, still=False):
    await message.edit(**(await player_edit_kwargs(guild_id, track, still=still)))


@tasks.loop(seconds=5)
async def progress_updater():
    """Sends a fresh animated card every PLAYER_UPDATE_SECONDS while a song plays."""
    for gid, message in list(player_messages.items()):
        track = now_playing.get(gid)
        guild = bot.get_guild(gid)
        voice = guild.voice_client if guild else None
        if not track or not track.get("duration") or not voice or not voice.is_playing():
            continue
        if time.monotonic() - player_last_edit.get(gid, 0) < PLAYER_UPDATE_SECONDS:
            continue
        try:
            await edit_player(message, gid, track)
        except Exception:
            pass
        await asyncio.sleep(0.3)


def can_control(interaction):
    """Only people in the bot's voice channel (or with Manage Server) may control playback."""
    guild = interaction.guild
    voice = guild.voice_client if guild else None
    if voice is None:
        return False, "I'm not in a voice channel."

    member = interaction.user
    perms = getattr(member, "guild_permissions", None)
    if perms is not None and perms.manage_guild:
        return True, ""

    if getattr(member, "voice", None) and member.voice.channel == voice.channel:
        return True, ""

    return False, "Join my voice channel to use the music controls. 🎧"


async def remove_player_controls(guild_id):
    """Delete the previous player card so only the newest one is ever on screen."""
    message = player_messages.pop(guild_id, None)
    if message is None:
        return
    try:
        await message.delete()
    except (discord.HTTPException, AttributeError):
        try:                                  # couldn't delete: at least switch the buttons off
            await message.edit(view=None)
        except (discord.HTTPException, AttributeError):
            pass


async def refresh_player_message(guild_id):
    message = player_messages.get(guild_id)
    track = now_playing.get(guild_id)
    if message is None or not track:
        return
    try:
        await edit_player(message, guild_id, track, still=True)
    except (discord.HTTPException, AttributeError):
        pass


# ---- playback actions (shared by the buttons and the slash commands) --------
async def music_pause(guild):
    voice = guild.voice_client
    if voice and voice.is_playing():
        voice.pause()
        clock = play_clock.get(guild.id)
        if clock and clock["paused_at"] is None:
            clock["paused_at"] = time.monotonic()
        return True, "Successfully paused the player."
    return False, "Nothing is playing right now."


async def music_resume(guild):
    voice = guild.voice_client
    if voice and voice.is_paused():
        voice.resume()
        clock = play_clock.get(guild.id)
        if clock and clock["paused_at"] is not None:
            clock["paused_total"] += time.monotonic() - clock["paused_at"]
            clock["paused_at"] = None
        return True, "Successfully resumed the player."
    return False, "The player isn't paused."


async def music_skip(guild):
    voice = guild.voice_client
    if voice and (voice.is_playing() or voice.is_paused()):
        current = now_playing.get(guild.id) or {}
        loop_song[guild.id] = False
        voice.stop()
        return True, f"Successfully skipped **{md_safe(current.get('title', 'the song'))}**."
    return False, "Nothing is playing right now."


async def music_stop(guild):
    voice = guild.voice_client
    get_queue(guild.id).clear()
    loop_song[guild.id] = False
    autoplay[guild.id] = False
    now_playing.pop(guild.id, None)

    if voice and (voice.is_playing() or voice.is_paused()):
        voice.stop()

    await remove_player_controls(guild.id)
    return True, "Successfully stopped the player and cleared the queue."


async def music_previous(guild):
    gid = guild.id
    voice = guild.voice_client
    past = history.get(gid)

    if not past:
        return False, "There is no previous song yet."
    if not voice or not voice.is_connected():
        return False, "I'm not in a voice channel."

    previous = past.pop()
    current = now_playing.get(gid)
    queue = get_queue(gid)

    if current:
        queue.insert(0, current)      # the current song plays again after the previous one
    queue.insert(0, previous)
    loop_song[gid] = False

    if voice.is_playing() or voice.is_paused():
        suppress_history[gid] = True  # don't record the swap as a finished song
        voice.stop()
    else:
        ctx = music_ctx.get(gid)
        if ctx:
            await start_next(ctx)

    return True, f"Going back to **{md_safe(previous.get('title'))}**."


async def music_shuffle(guild):
    items = get_queue(guild.id)
    if len(items) < 2:
        return False, "Add at least two upcoming songs first."
    random.shuffle(items)
    return True, "Successfully shuffled the upcoming songs."


async def music_toggle_loop(guild):
    loop_song[guild.id] = not loop_song.get(guild.id, False)
    return True, f"Loop is now **{'ON' if loop_song[guild.id] else 'OFF'}**."


async def music_toggle_autoplay(guild):
    autoplay[guild.id] = not autoplay.get(guild.id, False)
    if not autoplay[guild.id] and bot.user:
        queue = get_queue(guild.id)
        queue[:] = [t for t in queue if t.get("requested_by") != bot.user.id]
    if autoplay[guild.id]:
        return True, "Autoplay is now **ON**. I'll queue related songs when the queue ends."
    return True, "Autoplay is now **OFF**."


VOLUME_STEP = 10    # each Vol - / Vol + press changes the volume by 10%


async def change_volume(interaction, delta):
    """Vol - / Vol + buttons. Updates the player card quietly (no spam message)."""
    if interaction.guild is None:
        await interaction.response.send_message(embed=action_embed("Use this inside the server.", ok=False), ephemeral=True)
        return

    allowed_to_control, why = can_control(interaction)
    if not allowed_to_control:
        await interaction.response.send_message(embed=action_embed(why, ok=False), ephemeral=True)
        return

    gid = interaction.guild.id
    current = int(round(volumes.get(gid, 0.5) * 100))
    new = max(0, min(100, current + delta))

    if new == current:
        edge = "maximum" if delta > 0 else "minimum"
        await interaction.response.send_message(
            embed=action_embed(f"Volume is already at the {edge} ({current}%).", ok=False), ephemeral=True
        )
        return

    volumes[gid] = new / 100
    voice = interaction.guild.voice_client
    if voice and isinstance(voice.source, discord.PCMVolumeTransformer):
        voice.source.volume = new / 100

    track = now_playing.get(gid)
    if track:
        # answer Discord at once (3-second limit), then redraw the card in place
        await interaction.response.defer()
        try:
            await interaction.message.edit(**(await player_edit_kwargs(gid, track, still=True)))
        except (discord.HTTPException, AttributeError):
            pass
    else:
        await interaction.response.send_message(
            embed=action_embed(f"Volume set to {new}%."), ephemeral=True
        )


async def run_control(interaction, op, refresh=True):
    """Check the user, run one playback action, and post 'Action by' like a status card."""
    if interaction.guild is None:
        await interaction.response.send_message(embed=action_embed("Use this inside the server.", ok=False), ephemeral=True)
        return

    allowed_to_control, why = can_control(interaction)
    if not allowed_to_control:
        await interaction.response.send_message(embed=action_embed(why, ok=False), ephemeral=True)
        return

    ok, text = await op(interaction.guild)
    if not ok:
        await interaction.response.send_message(embed=action_embed(text, ok=False), ephemeral=True)
        return

    await interaction.response.send_message(embed=action_embed(text, interaction.user))
    if refresh:
        await refresh_player_message(interaction.guild.id)


# ---- autoplay: find a related song -----------------------------------------
def pick_related(entries, exclude_ids):
    for entry in entries or []:
        if not entry:
            continue
        vid = entry.get("id")
        if not vid or vid in exclude_ids:
            continue
        duration = entry.get("duration")
        if duration and duration > 900:      # skip very long mixes / compilations
            continue
        return {
            "title": entry.get("title") or "Unknown title",
            "url": f"https://www.youtube.com/watch?v={vid}",
            "duration": duration,
            "thumbnail": None,
        }
    return None


async def find_related_track(last, played):
    loop = asyncio.get_running_loop()

    def fetch():
        vid = youtube_id(last.get("url", ""))
        exclude = set(played)
        if vid:
            exclude.add(vid)

        sources = []
        if vid:
            sources.append(f"https://www.youtube.com/watch?v={vid}&list=RD{vid}")
        base = re.sub(r"\(.*?\)|\[.*?\]", "", last.get("title", "")).strip()
        if base:
            sources.append(f"ytsearch10:{base}")

        options = {
            **YDL_OPTIONS,
            "extract_flat": "in_playlist",
            "playlistend": 20,
            "noplaylist": False,
        }

        for source in sources:
            try:
                with yt_dlp.YoutubeDL(options) as ydl:
                    info = ydl.extract_info(source, download=False)
            except Exception as exc:
                print(f"Autoplay lookup error: {type(exc).__name__}: {exc}")
                continue

            picked = pick_related(info.get("entries") if info else None, exclude)
            if picked:
                return picked
        return None

    return await loop.run_in_executor(None, fetch)



# ---- fast start: look a song up ONCE, then reuse the result -----------------
STREAM_TTL = 20 * 60    # seconds a looked-up audio URL is trusted before refreshing


def stream_is_fresh(track):
    return bool(
        track.get("stream_url")
        and time.time() - track.get("stream_time", 0) < STREAM_TTL
    )


async def resolve_stream(track):
    """Make sure the track has a fresh direct audio URL. At most ONE yt-dlp lookup,
    and none at all if the song was already looked up recently (search results and
    prefetched songs). Concurrent callers share the same lookup."""
    if stream_is_fresh(track):
        return

    task = track.get("_task")
    if task is None or task.done():
        loop = asyncio.get_running_loop()
        task = loop.create_task(_resolve_stream(track))
        track["_task"] = task

    try:
        await task
    finally:
        if track.get("_task") is task and task.done():
            track.pop("_task", None)


async def _resolve_stream(track):
    query = track.get("url") or track.get("query")
    if not query:
        raise ValueError("Track has no URL or search text")

    loop = asyncio.get_running_loop()

    def fetch():
        info = ydl_extract(query, {**YDL_OPTIONS, "noplaylist": True})
        if not _usable(info):
            info = soundcloud_lookup(track.get("title") or query) or info
        if info and "entries" in info:
            info = next((e for e in info["entries"] if e), None)
        if not info or not info.get("url"):
            raise ValueError("No audio stream found")
        return info

    info = await loop.run_in_executor(None, fetch)

    track["_signed_out"] = bool(info.get("_cz_signed_out"))
    track["_direct"] = _direct_ok(info)
    track["_info_json"] = await loop.run_in_executor(None, info_json, info)
    track["stream_url"] = info["url"]
    track["stream_headers"] = info.get("http_headers") or {}
    track["stream_time"] = time.time()
    track["url"] = info.get("webpage_url") or track.get("url") or query
    track.setdefault("title", info.get("title", "Unknown title"))
    track["duration"] = info.get("duration") or track.get("duration")
    track["thumbnail"] = info.get("thumbnail") or track.get("thumbnail")
    track["uploader"] = (info.get("artist") or info.get("creator") or info.get("uploader")
                         or info.get("channel") or track.get("uploader"))


async def prefetch_next(guild_id):
    """While a song plays, get the next one ready so it starts instantly."""
    try:
        queue = get_queue(guild_id)

        # Autoplay: line up a related song before the queue runs dry
        if not queue and autoplay.get(guild_id) and guild_id in last_played:
            related = await find_related_track(
                last_played[guild_id], played_ids.get(guild_id, [])
            )
            queue = get_queue(guild_id)
            if related and not queue and autoplay.get(guild_id):
                related["requested_by"] = bot.user.id if bot.user else None
                seen = played_ids.setdefault(guild_id, [])
                rid = youtube_id(related["url"])
                if rid:
                    seen.append(rid)
                    del seen[:-50]
                queue.append(related)

        if queue:
            await resolve_stream(queue[0])
    except Exception as exc:
        print(f"Prefetch skipped: {type(exc).__name__}: {exc}")


# ---- liked songs ------------------------------------------------------------
def load_liked():
    try:
        with open(LIKED_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


liked_songs = load_liked()


def like_track(user_id, track):
    songs = liked_songs.setdefault(str(user_id), [])
    if any(s.get("url") == track.get("url") for s in songs):
        return False
    songs.append({"title": track.get("title", "Unknown title"), "url": track["url"]})
    del songs[:-100]
    temp = LIKED_FILE + ".tmp"
    with open(temp, "w", encoding="utf-8") as f:
        json.dump(liked_songs, f, indent=2)
    os.replace(temp, LIKED_FILE)
    return True


# ---- neon button icons (uploaded once as application emojis, usable in every server) ----
try:
    import neon_icons
except ImportError:
    neon_icons = None

NEON_EMOJI = {}
bot._cz_neon = NEON_EMOJI          # the Security / AutoMod panels read neon emojis from here


def neon(name, fallback):
    """The neon emoji if it loaded, otherwise a normal emoji so buttons never break."""
    return NEON_EMOJI.get(name) or fallback


def neon_text(name, fallback):
    """Same as neon() but as text, for use inside embed descriptions."""
    emoji = NEON_EMOJI.get(name)
    return str(emoji) if emoji else fallback


async def load_neon_emojis():
    if NEON_EMOJI:
        return
    try:
        existing = {e.name: e for e in await bot.fetch_application_emojis()}
        if neon_icons is not None:
            missing = [n for n in neon_icons.ICON_NAMES if n not in existing]
            if missing:
                images = await asyncio.to_thread(neon_icons.build_icons, missing)
                for name, data in images.items():
                    existing[name] = await bot.create_application_emoji(name=name, image=data)
            animated = [n for n in getattr(neon_icons, "ANIMATED_NAMES", []) if n not in existing]
            if animated:                       # pulsing icons for the /help panel
                gifs = await asyncio.to_thread(neon_icons.build_animated, animated)
                for name, data in gifs.items():
                    existing[name] = await bot.create_application_emoji(name=name, image=data)
        for name, emoji in existing.items():
            if name.startswith(("cz_", "cza_")) or (neon_icons is not None and name in neon_icons.ICONS):
                NEON_EMOJI[name] = emoji     # short board names (zr, zy…) are neon icons too
        print("[emoji] neon button emojis ready: " + str(len(NEON_EMOJI)))
    except Exception as exc:
        print("[emoji] could not load neon emojis (using normal ones): " + type(exc).__name__ + ": " + str(exc))


class MusicPlayerView(discord.ui.View):
    """Row 1: Previous  Pause  Skip
    Row 2: Volume -  Stop  Volume +
    Row 3: Autoplay  Loop  Like"""

    def __init__(self, guild_id):
        super().__init__(timeout=None)
        self.guild_id = guild_id

        guild = bot.get_guild(guild_id)
        voice = guild.voice_client if guild else None
        paused = bool(voice and voice.is_paused())

        self.previous_button.emoji = neon("cz_previous", "⏮️")
        self.skip_button.emoji = neon("cz_skip", "⏭️")
        self.volume_up_button.emoji = neon("cz_vol_up", "🔊")
        self.stop_button.emoji = neon("cz_stop", "⏹️")
        self.volume_down_button.emoji = neon("cz_vol_down", "🔉")
        self.autoplay_button.emoji = neon("cz_autoplay", "♾️")
        self.loop_button.emoji = neon("cz_loop", "🔁")
        self.like_button.emoji = neon("cz_like", "❤️")

        if paused:
            self.pause_button.label = "Resume"
            self.pause_button.emoji = neon("cz_play", "▶️")
        else:
            self.pause_button.label = "Pause"
            self.pause_button.emoji = neon("cz_pause", "⏸️")

        self.autoplay_button.label = "Autoplay: " + ("On" if autoplay.get(guild_id) else "Off")
        self.loop_button.label = "Loop: " + ("On" if loop_song.get(guild_id) else "Off")

    # ---- row 1: Previous  Pause  Skip ----
    @discord.ui.button(label="Previous", style=discord.ButtonStyle.secondary, row=0)
    async def previous_button(self, interaction, button):
        await run_control(interaction, music_previous, refresh=False)

    @discord.ui.button(label="Pause", style=discord.ButtonStyle.secondary, row=0)
    async def pause_button(self, interaction, button):
        voice = interaction.guild.voice_client if interaction.guild else None
        op = music_resume if voice and voice.is_paused() else music_pause
        await run_control(interaction, op)

    @discord.ui.button(label="Skip", style=discord.ButtonStyle.secondary, row=0)
    async def skip_button(self, interaction, button):
        await run_control(interaction, music_skip, refresh=False)

    # ---- row 2: Volume -  Stop  Volume + ----
    @discord.ui.button(label="Volume -", style=discord.ButtonStyle.secondary, row=1)
    async def volume_down_button(self, interaction, button):
        await change_volume(interaction, -VOLUME_STEP)

    @discord.ui.button(label="Stop", style=discord.ButtonStyle.secondary, row=1)
    async def stop_button(self, interaction, button):
        await run_control(interaction, music_stop, refresh=False)

    @discord.ui.button(label="Volume +", style=discord.ButtonStyle.secondary, row=1)
    async def volume_up_button(self, interaction, button):
        await change_volume(interaction, VOLUME_STEP)

    # ---- row 3: Autoplay  Loop  Like ----
    @discord.ui.button(label="Autoplay: Off", style=discord.ButtonStyle.secondary, row=2)
    async def autoplay_button(self, interaction, button):
        await run_control(interaction, music_toggle_autoplay)

    @discord.ui.button(label="Loop: Off", style=discord.ButtonStyle.secondary, row=2)
    async def loop_button(self, interaction, button):
        await run_control(interaction, music_toggle_loop)

    @discord.ui.button(label="Like", style=discord.ButtonStyle.secondary, row=2)
    async def like_button(self, interaction, button):
        track = now_playing.get(self.guild_id)
        if not track:
            await interaction.response.send_message(
                embed=action_embed("Nothing is playing right now.", ok=False), ephemeral=True
            )
            return
        if like_track(interaction.user.id, track):
            message = f"Added **{md_safe(track.get('title'))}** to your liked songs. See them with `/liked`."
        else:
            message = "That song is already in your liked songs."
        await interaction.response.send_message(embed=action_embed(message), ephemeral=True)


GUILD_ID = 1540099489262600242
WELCOME_CHANNEL_ID = 1540099490130825318
async def create_welcome_card(member):
    template_path = os.path.join(os.getcwd(), "welcome_template.png")

    card = Image.open(template_path).convert("RGBA")

    # Get joining member's profile picture
    avatar_bytes = await member.display_avatar.read()
    avatar = Image.open(BytesIO(avatar_bytes)).convert("RGBA")

    # Resize and crop avatar
    avatar_size = 400
    avatar = ImageOps.fit(avatar, (avatar_size, avatar_size))

    # Make avatar circular
    mask = Image.new("L", (avatar_size, avatar_size), 0)
    ImageDraw.Draw(mask).ellipse(
        (0, 0, avatar_size, avatar_size),
        fill=255
    )
    avatar.putalpha(mask)

    # Place avatar in centre circle
    avatar_x = 545 - avatar_size // 2
    avatar_y = 610 - avatar_size // 2

    card.alpha_composite(avatar, (avatar_x, avatar_y))

    # Replace @user with member username
    draw = ImageDraw.Draw(card)

    draw.rectangle(
    (430, 1205, 660, 1260),
    fill=(11, 10, 10, 255)
    )

    username = f"@{member.name}"
    font_size = 42
    font_path = next((p for p in (r"C:\Windows\Fonts\arialbd.ttf",
                                  "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf") if os.path.exists(p)),
                     r"C:\Windows\Fonts\arialbd.ttf")

    while font_size > 18:
        font = ImageFont.truetype(font_path, font_size)
        text_width = draw.textbbox(
            (0, 0), username, font=font
        )[2]

        if text_width <= 300:
            break

        font_size -= 2

    draw.text(
        (545, 1233),
        username,
        font=font,
        fill="white",
        anchor="mm"
    )

    output = BytesIO()
    card.save(output, format="PNG")
    output.seek(0)

    return discord.File(output, filename="cz_welcome.png")
    
class SlashContextAdapter:
    def __init__(self, interaction):
        self.guild = interaction.guild
        self.channel = interaction.channel

    async def send(self, *args, **kwargs):
        return await self.channel.send(*args, **kwargs)
        
YDL_OPTIONS = {
    "format": "bestaudio[acodec=opus]/bestaudio/best",
    "noplaylist": False,
    "quiet": True,
    "no_warnings": True,
    "default_search": "ytsearch",
    "ignoreerrors": True,
    "skip_download": True,
    "socket_timeout": 10,      # don't hang on a slow connection
    "retries": 2,
    "extractor_retries": 1,
    "check_formats": False,    # don't test-download formats before picking one
}

if os.path.exists("youtube_cookies.txt"):          # optional: spare Google account cookies if YouTube blocks the host
    YDL_OPTIONS["cookiefile"] = "youtube_cookies.txt"

FFMPEG_OPTIONS = {
    "before_options": "-nostdin -reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5",
    "options": "-vn",
}


def ffmpeg_options_for(track):
    """FFmpeg must send the same headers yt-dlp used (User-Agent etc.), otherwise
    YouTube can refuse the audio link and the song stops after a second."""
    import shlex
    if not SEND_STREAM_HEADERS:
        return dict(FFMPEG_OPTIONS)
    headers = dict(track.get("stream_headers") or {})
    before = FFMPEG_OPTIONS["before_options"]
    agent = headers.pop("User-Agent", None)
    if agent:
        before += " -user_agent " + shlex.quote(agent)
    extra = "".join(f"{k}: {v}\r\n" for k, v in headers.items() if v)
    if extra:
        before += " -headers " + shlex.quote(extra)
    return {"before_options": before, "options": FFMPEG_OPTIONS["options"]}

# ---- YouTube needs a JavaScript runtime (Deno or Node) + yt-dlp-ejs to be fast ----
import shutil
from yt_dlp.version import __version__ as YTDLP_VERSION

JS_RUNTIME = next((n for n in ("deno", "node") if shutil.which(n)), None)
if JS_RUNTIME == "node":
    YDL_OPTIONS["js_runtimes"] = {"node": {}}     # yt-dlp only auto-uses Deno
if JS_RUNTIME is None:                            # panel hosts: Deno installed by pip ("deno" package)
    import glob as _glob, sys as _sys2
    _cands = [os.path.join(os.path.dirname(_sys2.executable), "deno"),
              os.path.expanduser("~/.local/bin/deno")] + _glob.glob(os.path.join(_sys2.prefix, "lib", "python*",
                                                                                  "site-packages", "deno", "bin", "deno*"))
    _deno = next((c for c in _cands if os.path.isfile(c)), None)
    if _deno:
        try:
            os.chmod(_deno, 0o755)
        except OSError:
            pass
        YDL_OPTIONS["js_runtimes"] = {"deno": {"path": _deno}}
        JS_RUNTIME = "deno (pip)"

try:
    import yt_dlp_ejs  # noqa: F401
    EJS_STATUS = "ok"
except ImportError:
    EJS_STATUS = 'MISSING -> run: pip install -U "yt-dlp[default]"'
RUNTIME_STATUS = JS_RUNTIME or "NOT FOUND -> install Deno (YouTube lookups are slow without it)"
print("[youtube] yt-dlp " + YTDLP_VERSION + " | JS runtime: " + RUNTIME_STATUS + " | yt-dlp-ejs: " + EJS_STATUS)
try:
    import importlib.metadata as _md
    _pot = _md.version("bgutil-ytdlp-pot-provider")
    _pot_home = os.path.isdir(os.path.expanduser("~/bgutil-ytdlp-pot-provider/server/node_modules"))
    POT_STATUS = f"{_pot} ({'ready' if _pot_home else 'plugin only, helper not built'})"
except Exception:
    POT_STATUS = "not installed"
print("[youtube] PO-token helper: " + POT_STATUS)
try:
    import jiosaavn as _js
    _js.self_test(YDL_OPTIONS, yt_dlp)
except Exception as _e:
    print(f"[jiosaavn] self-test not started: {_e!r}")

# ---- fast YouTube client ----------------------------------------------------
# speedtest.py showed "android_vr" finds the audio in ~2s (default clients ~6s).
# If it ever fails for a song (age-restricted, region-locked ...), ydl_extract()
# quietly retries with YouTube's default clients, so songs still play.
#
# Two switches (set by fftest.py results). Both False = the old, proven behaviour.
USE_FAST_CLIENT = False      # True = look songs up with YouTube's "android_vr" client
SEND_STREAM_HEADERS = False  # True = FFmpeg sends yt-dlp's headers (User-Agent ...)
ytdlp_pipes = {}             # guild_id -> yt-dlp process feeding FFmpeg (server only)
PIPE_VIA_YTDLP = bool(YDL_OPTIONS.get("cookiefile"))
if YDL_OPTIONS.get("cookiefile"):
    # On the server (cookies in use) YouTube refuses the audio link (403) unless FFmpeg sends the
    # same User-Agent / headers that yt-dlp used to find it.
    SEND_STREAM_HEADERS = True

FAST_CLIENT_ARGS = {"youtube": {"player_client": ["android_vr"]}}
if USE_FAST_CLIENT:
    YDL_OPTIONS["extractor_args"] = FAST_CLIENT_ARGS
print(f"[youtube] fast client: {USE_FAST_CLIENT} | ffmpeg headers: {SEND_STREAM_HEADERS}")


def _has_audio(info, flat=False):
    if not info:
        return False
    entries = info.get("entries")
    if entries is not None:
        first = next((e for e in entries if e), None)
        return bool(first) and (flat or bool(first.get("url")))
    return flat or bool(info.get("url"))


def ydl_extract(query, options):
    """yt-dlp lookup: fast client first, default clients as a fallback.
    If YouTube refuses the cookies, try once more signed out (the PO-token helper vouches for us)
    before anyone falls back to SoundCloud."""
    flat = bool(options.get("extract_flat"))
    q = str(query)
    youtube_kind = q.startswith("ytsearch") or "youtu" in q or not q.startswith("http")
    if youtube_kind and cookiecare.youtube_resting():
        return None                      # YouTube blocked us a moment ago: go straight to JioSaavn (faster)
    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(query, download=False)
    if not _has_audio(info, flat) and options.get("cookiefile") and "scsearch" not in str(query):
        signed_out = {k: v for k, v in options.items() if k != "cookiefile"}
        with yt_dlp.YoutubeDL(signed_out) as ydl:
            retry = ydl.extract_info(query, download=False)
        if _has_audio(retry, flat):
            print("[youtube] cookies refused, but it worked signed out (PO token)")
            cookiecare.youtube_ok(signed_out=True)
            if isinstance(retry, dict):
                retry["_cz_signed_out"] = True
            return retry
        cookiecare.youtube_failed()          # both ways failed: now the creator may get a DM
    elif _has_audio(info, flat):
        cookiecare.youtube_ok()
    if _has_audio(info, flat) or "extractor_args" not in options:
        return info

    print("[youtube] fast client couldn't get this one, retrying with default clients")
    slow = {k: v for k, v in options.items() if k != "extractor_args"}
    with yt_dlp.YoutubeDL(slow) as ydl:
        return ydl.extract_info(query, download=False)

def info_json(info):
    """The lookup result as JSON (server only), so the audio pipe can reuse it instead of
    asking YouTube again. That second lookup was most of the delay on play and skip."""
    if not PIPE_VIA_YTDLP or not info:
        return None
    try:
        return json.dumps(yt_dlp.YoutubeDL.sanitize_info(info))
    except Exception:
        return None


class PipedFFmpeg(discord.FFmpegPCMAudio):
    """FFmpeg fed by a yt-dlp download. On stop/skip the download is killed FIRST, so FFmpeg
    exits at once instead of the player waiting for it."""

    def __init__(self, feeder, **kwargs):
        self._feeder = feeder
        super().__init__(feeder.stdout, pipe=True, **kwargs)

    def cleanup(self):
        try:
            if self._feeder.poll() is None:
                self._feeder.kill()
        except Exception:
            pass
        super().cleanup()


def _direct_ok(info):
    """JioSaavn (and SoundCloud) audio links can be read by FFmpeg directly: skipping the
    yt-dlp download pipe saves 1-2 seconds at the start of every song."""
    ex = str((info or {}).get("extractor_key") or (info or {}).get("extractor") or "").lower()
    return "saavn" in ex


def _usable(info):
    if not info:
        return False
    if "entries" in info:
        return any(e for e in (info.get("entries") or []))
    return bool(info.get("url"))


def youtube_title(url):
    """Song title of a YouTube link without signing in (oEmbed), for the backup search."""
    try:
        r = requests.get("https://www.youtube.com/oembed",
                         params={"url": url, "format": "json"}, timeout=6)
        if r.ok:
            return r.json().get("title")
    except Exception as exc:
        print(f"[fallback] title lookup error: {type(exc).__name__}")
    return None


def soundcloud_lookup(text):
    """Backup source: when YouTube blocks the server ("confirm you're not a bot"),
    search the same song on SoundCloud instead of giving up."""
    text = re.sub(r"^ytsearch\d*:", "", (text or "").strip())
    if text.startswith("http") and youtube_id(text):
        text = youtube_title(text) or ""
    if not text or text.startswith("http"):
        return None
    # 0) what song is this really? (Spotify / Apple Music catalogue: exact title, singers, film, length)
    meta = None
    try:
        import songmeta
        meta = songmeta.find(text)
    except Exception as exc:
        print(f"[fallback] song name lookup error: {type(exc).__name__}: {exc}")
    # 1) JioSaavn: original songs (Tamil and other Indian languages), no cookies needed
    try:
        import jiosaavn
        found = jiosaavn.lookup(text, YDL_OPTIONS, yt_dlp, meta=meta)
        if found and _usable(found):
            return found
    except Exception as exc:
        print(f"[fallback] JioSaavn error: {type(exc).__name__}: {exc}")
    # 2) SoundCloud, only when JioSaavn has nothing close - searched with the real name
    if meta:
        text = f"{meta['title']} {meta['artist'].split(',')[0]}"
    print(f"[fallback] YouTube failed, trying SoundCloud: {text[:60]}")
    opts = {k: v for k, v in YDL_OPTIONS.items() if k not in ("default_search", "cookiefile")}
    opts["noplaylist"] = True
    opts["format"] = "bestaudio/best"
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(f"scsearch1:{text}", download=False)
    except Exception as exc:
        print(f"[fallback] SoundCloud error: {type(exc).__name__}: {exc}")
        return None
    return info if _usable(info) else None


# Remember recent single-song lookups so replaying/re-queueing the same song is instant
SEARCH_CACHE = {}
SEARCH_CACHE_TTL = 20 * 60   # same as STREAM_TTL: audio links expire, so keep it short

queues = {}
now_playing = {}
loop_song = {}
volumes = {}
autoplay = {}
stay_connected = {}
# RECENT MESSAGE CACHE
message_cache = {}
MESSAGE_CACHE_LIMIT = 5000


@bot.listen("on_message")
async def cache_recent_messages(message):
    
    if message.guild is None:
        return

    # Only cache (and print) messages from YOUR server, never from other servers
    if message.guild.id != GUILD_ID:
        return

    message_cache[message.id] = {
        "author": str(message.author),
        "author_id": message.author.id,
        "content": message.content,
        "channel_id": message.channel.id,
        "attachments": [a.filename for a in message.attachments],
    }
 

    # Keep only the latest 5000 messages
    while len(message_cache) > MESSAGE_CACHE_LIMIT:
        oldest_id = next(iter(message_cache))
        message_cache.pop(oldest_id, None)
AUDIT_CHANNEL_ID = 1566562821104205965

import security

print("SECURITY MODULE:", security.__file__)
print("FLAG BEFORE SETUP:", getattr(bot, "_chill_security_loaded", False))

security.setup_security(bot, AUDIT_CHANNEL_ID, GUILD_ID)

print("FLAG AFTER SETUP:", getattr(bot, "_chill_security_loaded", False))
print("SECURITY COMMANDS:", [
    cmd.name for cmd in bot.tree.get_commands()
    if cmd.name in [
        "security_status", "security_logs", "lockdown",
        "unlockdown", "raid_mode", "anti_spam",
        "anti_nuke", "security_config", "trust",
        "untrust", "backup_server"
    ]
])

import moderation

moderation.setup_moderation(bot, AUDIT_CHANNEL_ID, GUILD_ID)

import server_logs

server_logs.setup_server_logs(bot)

import music_extras

music_extras.setup_music_extras(bot, globals())

import tempvoice

tempvoice.setup_tempvoice(bot)

import welcome

welcome.setup_welcome(bot)

import controversy

controversy.setup_controversy(bot)

import tickets

tickets.setup_tickets(bot)

import selfroles

selfroles.setup_selfroles(bot)

import utility

utility.setup_utility(bot)

import levels

levels.setup_levels(bot)

import bump

bump.setup_bump(bot)

import sys as _sys
_sys.modules.pop("engage", None)           # always load the newest engage.py, even if the start code doesn't list it
import engage

engage.setup_engage(bot)

_sys.modules.pop("servertools", None)
import servertools

servertools.setup_servertools(bot)

_sys.modules.pop("extras", None)
import extras

extras.setup_extras(bot)

_sys.modules.pop("fun", None)
import fun

fun.setup_fun(bot)

_sys.modules.pop("adminguard", None)
import adminguard

adminguard.setup_adminguard(bot)

_sys.modules.pop("stats", None)
import stats

stats.setup_stats(bot)

_sys.modules.pop("quickcmds", None)
import quickcmds

quickcmds.setup_quickcmds(bot)

_sys.modules.pop("guardian", None)
import guardian

guardian.setup_guardian(bot)

_sys.modules.pop("voicetest", None)
import voicetest

voicetest.setup_voicetest(bot, FFMPEG_PATH)
import creator_dm as _creator_dm
_creator_dm.bind(bot)
if os.environ.get("DATA_DIR"):                      # on the host only (not when testing on the PC)
    import uptime as _uptime
    _uptime.setup(bot)
_sys.modules.pop("counters", None)
import counters
counters.setup(bot)
_sys.modules.pop("servertemplate", None)
import servertemplate
servertemplate.setup(bot)
_sys.modules.pop("quickbridge", None)
import quickbridge
quickbridge.setup(bot)
_sys.modules.pop("maintenance", None)
import maintenance
maintenance.setup(bot)
_sys.modules.pop("vclock", None)
import vclock
vclock.setup(bot)
_sys.modules.pop("cookiecare", None)
import cookiecare
cookiecare.setup(bot, YDL_OPTIONS, yt_dlp)


def _youtube_test():
    """Background check: can this server get a YouTube song right now?"""
    with yt_dlp.YoutubeDL({**YDL_OPTIONS, "noplaylist": True}) as ydl:
        info = ydl.extract_info("ytsearch1:Kannaana Kanne Viswasam", download=False)
    if info and "entries" in info:
        info = next((e for e in info["entries"] if e), None)
    return bool(info and info.get("url"))


cookiecare.start_youtube_check(_youtube_test)

def in_home_guild(obj):
    """True only for events from YOUR server (GUILD_ID). Keeps other servers'
    activity out of your audit/welcome channels."""
    g = obj if isinstance(obj, discord.Guild) else getattr(obj, "guild", None)
    return g is not None and g.id == GUILD_ID


async def send_audit_log(title, description, color=discord.Color.blue()):
    # The new /logs setup system replaces these old audit-zone logs once it is on in this server
    if getattr(bot, "_cz_logs_active", lambda guild_id: False)(GUILD_ID):
        return
    if getattr(bot, "_cz_audit_gone", False):
        return                                    # audit channel was deleted: stay quiet
    channel = bot.get_channel(AUDIT_CHANNEL_ID)

    if channel is None:
        try:
            channel = await bot.fetch_channel(AUDIT_CHANNEL_ID)
        except discord.NotFound:
            bot._cz_audit_gone = True
            print("Audit channel was deleted: old audit logs are off (use /logs setup).")
            return
        except discord.HTTPException as exc:
            print(f"Audit channel error: {exc}")
            return

    embed = discord.Embed(
        title=title,
        description=description,
        color=color,
        timestamp=discord.utils.utcnow()
    )

    try:
        await channel.send(embed=embed)
    except discord.HTTPException as exc:
        print(f"Audit log send error: {exc}")


async def find_message_deleter(guild, author_id, channel_id):
    await asyncio.sleep(1)

    matches = []

    try:
        async for entry in guild.audit_logs(
            limit=10,
            action=discord.AuditLogAction.message_delete
        ):
            target = entry.target
            extra = getattr(entry, "extra", None)
            audit_channel = getattr(extra, "channel", None)

            if target is None or target.id != author_id:
                continue

            if audit_channel is None or audit_channel.id != channel_id:
                continue

            age = (discord.utils.utcnow() - entry.created_at).total_seconds()

            if 0 <= age <= 10:
                matches.append(entry)

    except discord.Forbidden:
        print("Missing View Audit Log permission")

    except discord.HTTPException as exc:
        print(f"Audit lookup error: {exc}")

    if len(matches) == 1:
        return matches[0].user

    return None

# MEMBER JOIN + WELCOME CARD

@bot.event
async def on_member_join(member):
    if not in_home_guild(member):
        return


    # Existing audit log
    await send_audit_log(
        "📥 Member Joined",
        f"**Member:** {member.mention}\n"
        f"**Username:** {member}\n"
        f"**Member ID:** `{member.id}`",
        discord.Color.green()
    )

    # Welcome messages now come only from /welcome setup (welcome.py)

# MEMBER LEAVE
@bot.event
async def on_member_remove(member):
    if not in_home_guild(member):
        return

    await send_audit_log(
        "📤 Member Left",
        f"**Member:** {member}\n"
        f"**Member ID:** `{member.id}`",
        discord.Color.orange()
    )


# MEMBER BANNED
@bot.event
async def on_member_ban(guild, user):
    if not in_home_guild(guild):
        return

    await send_audit_log(
        "🔨 Member Banned",
        f"**User:** {user}\n"
        f"**User ID:** `{user.id}`",
        discord.Color.red()
    )



# MESSAGE DELETED
@bot.event
async def on_raw_message_delete(payload):
    if payload.guild_id != GUILD_ID:
        return

    if payload.guild_id is None:
        return

    # First check our own message cache
    saved = message_cache.pop(payload.message_id, None)
    message = payload.cached_message

    if saved:
        author_name = saved["author"]
        author_id = saved["author_id"]
        content = saved["content"] or "*No text content*"
        attachments = saved["attachments"]

    elif message is not None:
        author_name = str(message.author)
        author_id = message.author.id
        content = message.content or "*No text content*"
        attachments = [a.filename for a in message.attachments]

    else:
        author_name = "Unknown (message not cached)"
        author_id = None
        content = "*Message content unavailable*"
        attachments = []

    # Ignore messages sent by this bot
    if bot.user and author_id == bot.user.id:
        return

    guild = bot.get_guild(payload.guild_id)
    deleter = None

    if guild and author_id is not None:
        deleter = await find_message_deleter(
            guild,
            author_id,
            payload.channel_id
        )

    deleted_by = (
        deleter.mention
        if deleter
        else "Unknown (actor could not be matched)"
    )

    attachment_text = "\n".join(attachments) if attachments else "None"

    description = (
        f"**Message Author:** {author_name}\n"
        f"**Deleted By:** {deleted_by}\n"
        f"**Channel:** <#{payload.channel_id}>\n"
        f"**Deleted Content:**\n{content[:1000]}\n"
        f"**Attachments:** {attachment_text}\n"
        f"**Message ID:** `{payload.message_id}`"
    )

    await send_audit_log(
        "🗑️ Message Deleted",
        description,
        discord.Color.red()
    )


# MESSAGE EDITED
@bot.event
async def on_message_edit(before, after):
    if not in_home_guild(before):
        return

    if before.guild is None:
        return

    if before.content == after.content:
        return

    await send_audit_log(
        "✏️ Message Edited",
        f"**Author:** {before.author.mention}\n"
        f"**Channel:** {before.channel.mention}\n"
        f"**Before:** {before.content[:700] or '*Empty*'}\n"
        f"**After:** {after.content[:700] or '*Empty*'}",
        discord.Color.gold()
    )
async def find_voice_moderator(member, destination_channel):
    await asyncio.sleep(1)

    matches = []

    try:
        async for entry in member.guild.audit_logs(
            limit=10,
            action=discord.AuditLogAction.member_move
        ):
            extra = getattr(entry, "extra", None)
            channel = getattr(extra, "channel", None)

            if (
                entry.target
                and entry.target.id == member.id
                and channel
                and channel.id == destination_channel.id
            ):
                age = (
                    discord.utils.utcnow() - entry.created_at
                ).total_seconds()

                if 0 <= age <= 10:
                    matches.append(entry)

    except discord.Forbidden:
        print("Missing View Audit Log permission")
    except discord.HTTPException as exc:
        print(f"Voice audit lookup error: {exc}")

    if len(matches) == 1:
        return matches[0].user

    return None


# VOICE CHANNEL ACTIVITY
@bot.event
async def on_voice_state_update(member, before, after):
    if not in_home_guild(member):
        return


    if before.channel != after.channel:

        if before.channel is None and after.channel is not None:
            description = (
                f"**Member:** {member.mention}\n"
                f"**Joined:** {after.channel.mention}"
            )
            title = "🎙️ Joined Voice Channel"
            color = discord.Color.green()

        elif after.channel is None and before.channel is not None:
            description = (
                f"**Member:** {member.mention}\n"
                f"**Left:** {before.channel.mention}"
            )
            title = "🎙️ Left Voice Channel"
            color = discord.Color.orange()

        else:
            moderator = await find_voice_moderator(
                member,
                after.channel
            )

            dragged_by = (
                moderator.mention
                if moderator
                else "Unknown (actor unavailable)"
            )

            description = (
                f"**Dragged By:** {dragged_by}\n"
                f"**Dragged Member:** {member.mention}\n"
                f"**From:** {getattr(before.channel, 'mention', '(deleted channel)')}\n"
                f"**To:** {getattr(after.channel, 'mention', '(deleted channel)')}"
            )

            title = "🔀 Member Dragged"
            color = discord.Color.orange()

        await send_audit_log(title, description, color)

    if before.mute != after.mute:
        await send_audit_log(
            "🎤 Server Mute Changed",
            f"**Member:** {member.mention}\n"
            f"**Server Muted:** {after.mute}"
        )

# CHANNEL CREATED
@bot.event
async def on_guild_channel_create(channel):
    if not in_home_guild(channel):
        return

    await send_audit_log(
        "➕ Channel Created",
        f"**Channel:** {channel.mention}\n"
        f"**Name:** {channel.name}",
        discord.Color.green()
    )


# CHANNEL DELETED
@bot.event
async def on_guild_channel_delete(channel):
    if not in_home_guild(channel):
        return

    await send_audit_log(
        "➖ Channel Deleted",
        f"**Name:** {channel.name}\n"
        f"**Channel ID:** `{channel.id}`",
        discord.Color.red()
    )


# ROLE CREATED
@bot.event
async def on_guild_role_create(role):
    if not in_home_guild(role):
        return

    await send_audit_log(
        "🆕 Role Created",
        f"**Role:** {role.mention}\n"
        f"**Name:** {role.name}",
        discord.Color.green()
    )


# ROLE DELETED
@bot.event
async def on_guild_role_delete(role):
    if not in_home_guild(role):
        return

    await send_audit_log(
        "🗑️ Role Deleted",
        f"**Role:** {role.name}\n"
        f"**Role ID:** `{role.id}`",
        discord.Color.red()
    )

def get_queue(guild_id):
    return queues.setdefault(guild_id, [])

def is_playlist_query(query):
    q = query.lower()
    return "list=" in q or "/playlist" in q or "/sets/" in q


async def extract_tracks(query):
    loop = asyncio.get_running_loop()

    cache_key = query.strip().lower()
    cached = SEARCH_CACHE.get(cache_key)
    if cached and time.time() - cached[0] < SEARCH_CACHE_TTL:
        return [dict(t) for t in cached[1]]

    def fetch():
        # Playlists: just list the songs (fast). Each one is looked up when its turn
        # comes (and the next one is prepared in the background).
        options = {**YDL_OPTIONS}
        if is_playlist_query(query):
            options["extract_flat"] = "in_playlist"

        info = ydl_extract(query, options)
        if not _usable(info) and not is_playlist_query(query):
            info = soundcloud_lookup(query) or info
        if not info:
            return []

        entries = info.get("entries")
        if entries is not None:
            tracks = []
            for entry in entries:
                if not entry:
                    continue
                url = entry.get("webpage_url") or entry.get("url")
                if url and not str(url).startswith("http") and entry.get("id"):
                    url = f"https://www.youtube.com/watch?v={entry['id']}"
                if not url:
                    continue
                track = {
                    "title": entry.get("title", "Unknown title"),
                    "url": url,
                    "duration": entry.get("duration"),
                    "thumbnail": entry.get("thumbnail"),
                    "uploader": entry.get("artist") or entry.get("creator") or entry.get("uploader") or entry.get("channel"),
                }
                # Full lookups (e.g. a search) already contain the audio URL: keep it
                if entry.get("url") and str(entry["url"]) != url:
                    track["stream_url"] = entry["url"]
                    track["stream_headers"] = entry.get("http_headers") or {}
                    track["_direct"] = _direct_ok(entry)
                    track["stream_time"] = time.time()
                    track["_info_json"] = info_json(entry)
                tracks.append(track)
            return tracks

        track = {
            "title": info.get("title", "Unknown title"),
            "url": info.get("webpage_url", query),
            "duration": info.get("duration"),
            "thumbnail": info.get("thumbnail"),
            "uploader": info.get("artist") or info.get("creator") or info.get("uploader") or info.get("channel"),
        }
        if info.get("url"):
            track["stream_url"] = info["url"]
            track["stream_headers"] = info.get("http_headers") or {}
            track["_direct"] = _direct_ok(info)
            track["stream_time"] = time.time()
            track["_info_json"] = info_json(info)
        return [track]

    tracks = await loop.run_in_executor(None, fetch)

    # Cache single songs only (playlists are long and change)
    if len(tracks) == 1 and tracks[0].get("stream_url"):
        if len(SEARCH_CACHE) >= 100:
            SEARCH_CACHE.pop(next(iter(SEARCH_CACHE)))
        SEARCH_CACHE[cache_key] = (time.time(), tracks)

    return [dict(t) for t in tracks]
SPOTIFY_URL_RE = re.compile(
    r"open\.spotify\.com/(?:intl-[a-z-]+/)?(track|playlist|album)/([A-Za-z0-9]+)", re.I
)
SPOTIFY_URI_RE = re.compile(r"^spotify:(track|playlist|album):([A-Za-z0-9]+)$", re.I)
SPOTIFY_HEADERS = {"User-Agent": "Mozilla/5.0"}


def parse_spotify(query):
    """Return (kind, id) for open.spotify.com links (incl. /intl-xx/ ones) and spotify: URIs."""
    q = (query or "").strip()
    match = SPOTIFY_URI_RE.match(q) or SPOTIFY_URL_RE.search(q)
    return (match.group(1).lower(), match.group(2)) if match else None


def is_spotify_short_link(query):
    q = (query or "").lower()
    return "spotify.link/" in q or "spotify.app.link/" in q


def resolve_spotify_short_link(url):
    """spotify.link/xxxx -> the real open.spotify.com link."""
    try:
        response = requests.get(url.strip(), headers=SPOTIFY_HEADERS, timeout=15, allow_redirects=True)
        found = parse_spotify(response.url) or parse_spotify(response.text)
        if found:
            return f"https://open.spotify.com/{found[0]}/{found[1]}"
    except Exception as exc:
        print(f"Spotify short link error: {type(exc).__name__}: {exc}")
    return url


def _find_track_list(node):
    if isinstance(node, dict):
        items = node.get("trackList")
        if isinstance(items, list) and items:
            return items
        children = node.values()
    elif isinstance(node, list):
        children = node
    else:
        return None
    for child in children:
        found = _find_track_list(child)
        if found:
            return found
    return None


def spotify_embed_tracks(kind, spotify_id):
    """Playlists/albums: the embed page lists up to ~100 songs (the normal page only 30)."""
    try:
        response = requests.get(
            f"https://open.spotify.com/embed/{kind}/{spotify_id}",
            headers=SPOTIFY_HEADERS, timeout=15,
        )
        response.raise_for_status()
        tag = BeautifulSoup(response.text, "html.parser").find("script", id="__NEXT_DATA__")
        if not tag:
            return []
        data = json.loads(tag.get_text())
    except Exception as exc:
        print(f"Spotify embed lookup failed: {type(exc).__name__}: {exc}")
        return []

    tracks = []
    for item in _find_track_list(data) or []:
        if not isinstance(item, dict):
            continue
        title = (item.get("title") or "").replace("\u00a0", " ").strip()
        artist = (item.get("subtitle") or "").replace("\u00a0", " ").strip()
        if title:
            tracks.append({"title": title, "artists": [artist] if artist else []})
    return tracks[:100]


def get_spotify_metadata(url):
    """Read public Spotify track, playlist, or album metadata."""
    if is_spotify_short_link(url):
        url = resolve_spotify_short_link(url)

    parsed = parse_spotify(url)
    if parsed:
        kind, spotify_id = parsed
        url = f"https://open.spotify.com/{kind}/{spotify_id}"     # drops ?si=... and /intl-xx/
        if kind in ("playlist", "album"):
            embedded = spotify_embed_tracks(kind, spotify_id)
            if embedded:
                return embedded

    response = requests.get(
        url,
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=20
    )
    response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")

    if not soup.title:
        return []

    page_title = soup.title.get_text(strip=True)

    # Single Spotify track
    if "/track/" in url:
        title_tag = soup.find("meta", property="og:title")
        description_tag = soup.find(
            "meta", property="og:description"
        )

        if not title_tag or not description_tag:
            return []

        title = title_tag.get("content", "").strip()
        description = description_tag.get("content", "")
        artist = description.split(" · ")[0].strip()

        if title and artist:
            return [{"title": title, "artists": [artist]}]

        return []

    # Spotify playlist or album
    spotify_tracks = []

    for row in soup.select('[data-testid="track-row"]'):
        title = row.get("aria-label")

        artist_elements = row.select(
            '[data-testid="internal-artist-link"] a'
        )

        artists = [
            artist.get_text(strip=True)
            for artist in artist_elements
            if artist.get_text(strip=True)
        ]

        if title:
            spotify_tracks.append({
                "title": title.strip(),
                "artists": artists
            })

    return spotify_tracks[:30]


async def spotify_to_youtube_tracks(url):
    """Read Spotify metadata and queue the songs right away. Each song is matched
    on YouTube only when it is about to play (the next one is prepared early)."""
    loop = asyncio.get_running_loop()

    spotify_tracks = await loop.run_in_executor(
        None, get_spotify_metadata, url
    )

    if not spotify_tracks:
        return []

    return [
        {
            "title": f"{t['title']} - {', '.join(t['artists'])}",
            "url": None,
            "query": f"ytsearch1:{t['title']} {' '.join(t['artists'])}",
        }
        for t in spotify_tracks
    ]


def is_spotify_url(url):
    return parse_spotify(url) is not None or is_spotify_short_link(url)
    
async def start_next(ctx):
    guild_id = ctx.guild.id
    voice = ctx.guild.voice_client
    music_ctx[guild_id] = ctx

    if not voice or not voice.is_connected():
        return

    if voice.is_playing() or voice.is_paused():
        return

    queue = get_queue(guild_id)
    is_repeat = False

    if loop_song.get(guild_id) and guild_id in now_playing:
        track = now_playing[guild_id]
        is_repeat = True
    elif queue:
        track = queue.pop(0)
        now_playing[guild_id] = track
    else:
        # Queue finished. With autoplay on, queue a related song.
        related = None
        if autoplay.get(guild_id) and guild_id in last_played:
            related = await find_related_track(
                last_played[guild_id], played_ids.get(guild_id, [])
            )

        if related:
            related["requested_by"] = bot.user.id if bot.user else None
            seen = played_ids.setdefault(guild_id, [])
            rid = youtube_id(related["url"])
            if rid:
                seen.append(rid)
                del seen[:-50]
            queue.append(related)
            await start_next(ctx)
            return

        await remove_player_controls(guild_id)
        if autoplay.get(guild_id):
            await ctx.send(embed=action_embed(
                "Autoplay couldn't find a related song. Add one with `/play`.",
                ok=False
            ))
        return

    last_played[guild_id] = track

    if not is_repeat:
        await remove_player_controls(guild_id)

    try:
        # One lookup at most (none if the song was already looked up or prefetched)
        await resolve_stream(track)
        audio_url = track["stream_url"]

        vid = youtube_id(track["url"])
        if vid:
            seen = played_ids.setdefault(guild_id, [])
            if vid not in seen:
                seen.append(vid)
            del seen[:-50]

        opts = ffmpeg_options_for(track)
        seek = int(track.pop("_seek", 0) or 0)          # /filter restarts the song where it was
        if seek > 0:
            opts["before_options"] = f"-ss {seek} " + opts["before_options"]
        chain = AUDIO_FILTERS.get(audio_filters.get(guild_id, "off"), (None, None))[1]
        if chain:
            opts["options"] = opts["options"] + f' -af "{chain}"'
        if PIPE_VIA_YTDLP and not track.get("radio") and not track.get("_direct"):
            # Server: YouTube refuses FFmpeg's direct request (403), so yt-dlp downloads the audio
            # (with the cookies) and pipes it into FFmpeg.
            import subprocess
            old = ytdlp_pipes.pop(guild_id, None)
            if old and old.poll() is None:
                old.kill()
            source_args = [track.get("url") or audio_url]
            if track.get("_info_json") and stream_is_fresh(track):
                import tempfile
                fd, info_path = tempfile.mkstemp(suffix=".info.json")
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(track["_info_json"])
                source_args = ["--load-info-json", info_path]    # no second YouTube lookup
                import threading
                threading.Timer(60, lambda p=info_path: os.path.exists(p) and os.remove(p)).start()
            proc = subprocess.Popen(
                [_sys.executable, "-m", "yt_dlp", "-q", "--no-warnings", "--no-playlist",
                 "-f", "bestaudio/best" if "soundcloud.com" in str(track.get("url")) else YDL_OPTIONS["format"],
                 *([] if track.get("_signed_out") else ["--cookies", YDL_OPTIONS["cookiefile"]]),
                 "-o", "-", *source_args],
                stdout=subprocess.PIPE, stderr=None)
            ytdlp_pipes[guild_id] = proc
            pipe_opts = {"before_options": f"-ss {seek}" if seek > 0 else "", "options": opts["options"]}
            raw = PipedFFmpeg(proc, executable=FFMPEG_PATH, **pipe_opts)
        else:
            raw = discord.FFmpegPCMAudio(audio_url, executable=FFMPEG_PATH, **opts)
        source = discord.PCMVolumeTransformer(raw, volume=volumes.get(guild_id, 0.5))

        def after_play(error):
            if error:
                print(f"Playback error: {error}")
            pipe = ytdlp_pipes.pop(guild_id, None)
            if pipe is not None:
                print(f"[pipe] yt-dlp exit code: {pipe.poll()}")
                if pipe.poll() is None:
                    pipe.kill()

            future = asyncio.run_coroutine_threadsafe(
                after_track(ctx), bot.loop
            )

        # Encode at the voice channel's bitrate (not discord.py's default of 128 kbps)
        channel_kbps = (getattr(voice.channel, "bitrate", None) or 64000) // 1000
        voice.play(
            source,
            after=after_play,
            bitrate=max(64, min(channel_kbps, 384)),
            fec=True,
            expected_packet_loss=0.05,
        )

        play_clock[guild_id] = {"start": time.monotonic() - seek, "paused_at": None, "paused_total": 0.0}
        if not progress_updater.is_running():
            progress_updater.start()

        # Get the next song ready while this one plays
        asyncio.create_task(prefetch_next(guild_id))

        # One live player message: the old one loses its buttons. A looping song
        # keeps its message instead of reposting every repeat.
        if not (is_repeat and guild_id in player_messages):
            await remove_player_controls(guild_id)
            message = await send_player(ctx, guild_id, track)
            player_messages[guild_id] = message

    except Exception as exc:
        print(f"Playback error: {type(exc).__name__}: {exc}")
        await ctx.send(embed=action_embed("Couldn't play that song. Trying the next one...", ok=False))
        now_playing.pop(guild_id, None)
        await start_next(ctx)

async def after_track(ctx):
    guild_id = ctx.guild.id
    finished = now_playing.get(guild_id)

    if loop_song.get(guild_id):
        # Repeat the same track after it ends.
        loop_song[guild_id] = True
    else:
        skip_history = suppress_history.pop(guild_id, False)
        if finished and not skip_history:
            past = history.setdefault(guild_id, [])
            past.append(finished)
            del past[:-25]
        now_playing.pop(guild_id, None)

    await start_next(ctx)

INVITE_PERMISSIONS = discord.Permissions(
    view_channel=True, send_messages=True, embed_links=True, attach_files=True,
    read_message_history=True, add_reactions=True, use_external_emojis=True,
    connect=True, speak=True, use_voice_activation=True,
    kick_members=True, ban_members=True, moderate_members=True,
    manage_messages=True, manage_channels=True, manage_roles=True, use_application_commands=True,
    change_nickname=True, send_messages_in_threads=True,
)


def build_invite_url():
    return discord.utils.oauth_url(
        bot.user.id,
        permissions=INVITE_PERMISSIONS,
        scopes=("bot", "applications.commands"),
    )


@bot.event
async def on_ready():
    print(f"\nCHILL ZONE BOT online as {bot.user}")
    await load_neon_emojis()

    if not getattr(bot, "_commands_synced", False):
        bot._commands_synced = True
        home = discord.Object(id=GUILD_ID)

        # Global commands appear in EVERY server the bot is in (music, moderation, fun).
        try:
            global_synced = await bot.tree.sync()
            # Home-only commands are synced to your server alone. This also removes old per-server copies.
            home_synced = await bot.tree.sync(guild=home)
            _help_ids.clear()          # /help fetches the fresh command IDs (clickable commands)
        except discord.HTTPException as exc:
            bot._commands_synced = False
            print("\n" + "!" * 70)
            print(f"SLASH COMMAND SYNC FAILED: {exc}")
            if getattr(exc, "code", 0) == 30034:
                print("Discord's limit: a bot can create at most 200 commands a day. New / changed commands")
                print("will appear after the limit resets (within 24 hours). Old commands keep working.")
            print("!" * 70 + "\n")
            global_synced, home_synced = [], []

        print(f"Global slash commands synced: {len(global_synced)}")
        if home_synced:
            print(f"Home-server-only commands synced: {len(home_synced)} -> {[c.name for c in home_synced]}")

    print(f"\nBUILD: every command and panel works in every server, each with its own settings")
    for g in bot.guilds:
        tag = "HOME (also gets the old audit-channel logs)" if g.id == GUILD_ID else "own settings"
        print(f"  - {g.name} ({g.id}): {tag}")

    print("\nInvite link for other servers (includes slash commands):")
    print(build_invite_url())


# /invite was folded into /help (its "Invite Me" button) to make room for /maintenance (Discord allows 100 commands).
async def slash_invite(interaction: discord.Interaction):
    embed = discord.Embed(
        title="🛡️ Add CHILL ZONE BOT to your server",
        description=f"[**Click here to invite the bot**]({build_invite_url()})\n\n"
                    "Slash commands appear after the bot joins. Put the bot's role "
                    "above the roles it should moderate.",
        color=discord.Color.from_rgb(220, 20, 40),
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


PING_TITLE = "🛡️ 𝗖𝗛𝗜𝗟𝗟 𝗭𝗢𝗡𝗘 | 𝗢𝗙𝗙𝗜𝗖𝗜𝗔𝗟 𝗕𝗢𝗧"

PING_TEXT = """
𝖬𝖾𝖾𝗍 𝗒𝗈𝗎𝗋 𝖺𝗅𝗅-𝗂𝗇-𝗈𝗇𝖾 𝗌𝖾𝗋𝗏𝖾𝗋 𝖼𝗈𝗆𝗉𝖺𝗇𝗂𝗈𝗇 — 𝖽𝖾𝗌𝗂𝗀𝗇𝖾𝖽 𝗍𝗈 𝖽𝖾𝗅𝗂𝗏𝖾𝗋 𝖺 𝗌𝗆𝖺𝗋𝗍𝖾𝗋, 𝗌𝖺𝖿𝖾𝗋 𝖺𝗇𝖽 𝗆𝗈𝗋𝖾 𝖾𝗇𝗍𝖾𝗋𝗍𝖺𝗂𝗇𝗂𝗇𝗀 𝖣𝗂𝗌𝖼𝗈𝗋𝖽 𝖾𝗑𝗉𝖾𝗋𝗂𝖾𝗇𝖼𝖾.

𝖥𝗋𝗈𝗆 𝗉𝗋𝗈𝗍𝖾𝖼𝗍𝗂𝗇𝗀 𝗒𝗈𝗎𝗋 𝖼𝗈𝗆𝗆𝗎𝗇𝗂𝗍𝗒 𝗍𝗈 𝗆𝖺𝗇𝖺𝗀𝗂𝗇𝗀 𝗒𝗈𝗎𝗋 𝗌𝖾𝗋𝗏𝖾𝗋 𝖺𝗇𝖽 𝗄𝖾𝖾𝗉𝗂𝗇𝗀 𝗍𝗁𝖾 𝖾𝗇𝗍𝖾𝗋𝗍𝖺𝗂𝗇𝗆𝖾𝗇𝗍 𝖺𝗅𝗂𝗏𝖾, 𝖾𝗏𝖾𝗋𝗒𝗍𝗁𝗂𝗇𝗀 𝖼𝗈𝗆𝖾𝗌 𝗍𝗈𝗀𝖾𝗍𝗁𝖾𝗋 𝗂𝗇 𝗈𝗇𝖾 𝗉𝗈𝗐𝖾𝗋𝖿𝗎𝗅 𝖻𝗈𝗍.


█▓▒▒░░░✦ CORE SYSTEMS░░░▒▒▓█
🛡️ 𝚂𝙴𝙲𝚄𝚁𝙸𝚃𝚈  •  ⚖️ 𝙼𝙾𝙳𝙴𝚁𝙰𝚃𝙸𝙾𝙽 🎵 𝙼𝚄𝚂𝙸𝙲  •  ⚙️ 𝙰𝚄𝚃𝙾𝙼𝙰𝚃𝙸𝙾𝙽 🎮 𝙴𝙽𝚃𝙴𝚁𝚃𝙰𝙸𝙽𝙼𝙴𝙽𝚃

ᴏɴᴇ ᴘʟᴀᴛꜰᴏʀᴍ. ꜰɪᴠᴇ ᴘᴏᴡᴇʀꜰᴜʟ ꜱʏꜱᴛᴇᴍꜱ. ᴜɴʟɪᴍɪᴛᴇᴅ ᴘᴏꜱꜱɪʙɪʟɪᴛɪᴇꜱ.

━━━━━━━━━━━━━━━━━━━━
✦ LIVE SYSTEM STATUS
🟢 Status: Online & Operational
📡 Latency: `{latency} ms`

━━━━━━━━━━━━━━━━━━━━
💡 𝖭𝖾𝖾𝖽 𝗆𝗈𝗋𝖾 𝖿𝖾𝖺𝗍𝗎𝗋𝖾𝗌?

𝖴𝗌𝖾 /help 𝗍𝗈 𝖾𝗑𝗉𝗅𝗈𝗋𝖾 𝖺𝗅𝗅 𝖺𝗏𝖺𝗂𝗅𝖺𝖻𝗅𝖾 𝖼𝗈𝗆𝗆𝖺𝗇𝖽𝗌 𝖺𝗇𝖽 𝖽𝗂𝗌𝖼𝗈𝗏𝖾𝗋 𝗐𝗁𝖺𝗍 𝖨 𝖼𝖺𝗇 𝖽𝗈!
━━━━━━━━━━━━━━━━━━━━

█▓▒▒░░░🛡️ BUILT & SECURED BY YASAR░░░▒▒▓█
"""


_BOOTED_AT = time.time()


def _ping_view(lines, foot=None):
    """Neon speed card: CHILL ZONE BOT + speed lines, bot logo (animated if the avatar is) on the side."""
    view = discord.ui.LayoutView(timeout=None)
    box = discord.ui.Container(accent_colour=PLAYER_BLUE)
    head = discord.ui.TextDisplay(f"## {_ui.icon('cza_home', '👑')}  {_ui.fancy('CHILL ZONE BOT')}\n"
                                  f"-# {_ui.tiny('speed check')}  ·  {len(bot.guilds)} {_ui.tiny('servers')}")
    if bot.user:
        box.add_item(discord.ui.Section(head, accessory=discord.ui.Thumbnail(bot.user.display_avatar.url)))
    else:
        box.add_item(head)
    box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.large))
    box.add_item(discord.ui.TextDisplay("\n".join(lines)))
    if foot:
        box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
        box.add_item(discord.ui.TextDisplay(foot))
    view.add_item(box)
    return view


def _speed_tag(ms):
    """Neon dot after a speed: green fast · warning okay · red slow."""
    if ms is None:
        return ""
    if ms < 150:
        return f"  {_ui.icon('cz_on', '🟢')}"
    if ms < 350:
        return f"  {_ui.icon('cz_warn', '🟡')}"
    return f"  {_ui.icon('cz_off', '🔴')}"


def _speed_bar(ms):
    """▰▰▰▰▰ style bar: more blocks = faster."""
    if ms is None:
        return ""
    full = 5 if ms < 80 else 4 if ms < 150 else 3 if ms < 250 else 2 if ms < 400 else 1
    return "▰" * full + "▱" * (5 - full)


@bot.tree.command(name="ping", description="Check CHILL ZONE BOT's speed")
async def slash_ping(interaction: discord.Interaction):
    started = time.perf_counter()
    await interaction.response.send_message(
        view=_ping_view([f"-# {_ui.tiny('measuring speed…')}"]))
    api = round((time.perf_counter() - started) * 1000)
    lines, foot = _ping_result(interaction.guild, api)
    try:
        await interaction.edit_original_response(view=_ping_view(lines, foot))
    except discord.HTTPException:
        pass


async def quick_ping(message):
    """`ping` typed in chat (quick command)."""
    started = time.perf_counter()
    msg = await message.reply(view=_ping_view([f"-# {_ui.tiny('measuring speed…')}"]), mention_author=False)
    api = round((time.perf_counter() - started) * 1000)
    lines, foot = _ping_result(message.guild, api)
    try:
        await msg.edit(view=_ping_view(lines, foot))
    except discord.HTTPException:
        pass


def _ping_result(guild, api):
    gateway = round(bot.latency * 1000) if bot.latency == bot.latency else None
    voice = guild.voice_client if guild else None
    voice_ms = None
    if voice is not None and voice.is_connected():
        try:
            voice_ms = round(voice.latency * 1000) if voice.latency == voice.latency and voice.latency < 60 else None
        except Exception:
            voice_ms = None
    worst = max(v for v in (gateway, api) if v is not None) if (gateway or api) else 0
    status = "Excellent" if worst < 150 else "Good" if worst < 450 else "Slow"
    lines = [
        f"{_ui.icon('cz_gauge', '📡')}  **Gateway**  ›  `{gateway if gateway is not None else '—'} ms`  "
        f"{_speed_bar(gateway)}{_speed_tag(gateway)}",
        f"{_ui.icon('cz_server', '⚡')}  **API**  ›  `{api} ms`  {_speed_bar(api)}{_speed_tag(api)}",
        f"{_ui.icon('cz_speaker', '🔊')}  **Voice**  ›  " + (f"`{voice_ms} ms`  {_speed_bar(voice_ms)}{_speed_tag(voice_ms)}"
                                                           if voice_ms is not None else "-# not in a voice channel"),
    ]
    mood = {"Excellent": ("cz_on", "🟢"), "Good": ("cz_warn", "🟡"), "Slow": ("cz_off", "🔴")}[status]
    foot = (f"{_ui.icon(*mood)}  **{_ui.fancy(status.upper())}**  ·  "
            f"{_ui.icon('cz_timer', '⏱️')} online since <t:{int(_BOOTED_AT)}:R>")
    return lines, foot


async def handle_music_request(interaction, query, expected_type=None):
    if interaction.guild is None or interaction.channel is None:
        await interaction.response.send_message(
            embed=action_embed("Use this command inside the server.", ok=False),
            ephemeral=True
        )
        return

    if not interaction.user.voice:
        await interaction.response.send_message(
            embed=action_embed("Join a voice channel first, bro! 🎧", ok=False),
            ephemeral=True
        )
        return

    parsed_link = parse_spotify(query)
    wrong_link = (
        expected_type
        and not is_spotify_short_link(query)
        and (parsed_link is None or parsed_link[0] != expected_type)
    )
    if wrong_link:
        await interaction.response.send_message(
            embed=action_embed(f"Please provide a Spotify {expected_type} link.", ok=False),
            ephemeral=True
        )
        return

    await interaction.response.defer(thinking=True)

    ctx = SlashContextAdapter(interaction)
    channel = interaction.user.voice.channel

    try:
        voice = interaction.guild.voice_client
        connect_task = None

        if voice is None:
            connect_task = asyncio.create_task(channel.connect())
        elif voice.channel != channel:
            await voice.move_to(channel)

        async def find_tracks():
            if is_spotify_url(query):
                return await spotify_to_youtube_tracks(query)
            return await extract_tracks(query)

        # Connecting to voice and searching run at the same time
        lookup_task = asyncio.create_task(find_tracks())

        t0 = time.perf_counter()

        def timing_note(label):
            def callback(_task):
                print("[timing] " + label + " finished after " + format(time.perf_counter() - t0, ".1f") + "s")
            return callback

        lookup_task.add_done_callback(timing_note("song lookup"))
        if connect_task is not None:
            connect_task.add_done_callback(timing_note("voice connect"))

        try:
            tracks = await lookup_task
        finally:
            if connect_task is not None:
                await connect_task

        if not tracks:
            await interaction.followup.send(embed=action_embed("No playable songs found.", ok=False))
            return

        for track in tracks:
            track["requested_by"] = interaction.user.id

        queue = get_queue(interaction.guild.id)
        queue.extend(tracks)

        voice = interaction.guild.voice_client

        if voice and (voice.is_playing() or voice.is_paused()):
            await interaction.followup.send(embed=action_embed(
                f"Added **{len(tracks)}** song(s) to the queue.", interaction.user
            ))
        else:
            await start_next(ctx)

            if len(tracks) > 1:
                await interaction.followup.send(embed=action_embed(
                    f"Added **{len(tracks)}** songs to the queue.", interaction.user
                ))
            else:
                # The player card is the answer: remove the "bot is thinking..." line
                try:
                    await interaction.delete_original_response()
                except discord.HTTPException:
                    pass

    except Exception as exc:
        print(f"Music command error: {type(exc).__name__}: {exc}")
        await interaction.followup.send(
            embed=action_embed("Couldn't play that music. Check the console for details.", ok=False)
        )


@bot.tree.command(
    name="play",
    description="Play a song, playlist, album or Spotify link"
)
async def slash_play(interaction: discord.Interaction, query: str):
    await handle_music_request(interaction, query)


@bot.tree.command(name="skip", description="Skip the current song")
async def slash_skip(interaction: discord.Interaction):
    await run_control(interaction, music_skip, refresh=False)


@bot.tree.command(name="previous", description="Go back to the previous song")
async def slash_previous(interaction: discord.Interaction):
    await run_control(interaction, music_previous, refresh=False)


@bot.tree.command(name="pause", description="Pause music playback")
async def slash_pause(interaction: discord.Interaction):
    await run_control(interaction, music_pause)


@bot.tree.command(name="resume", description="Resume music playback")
async def slash_resume(interaction: discord.Interaction):
    await run_control(interaction, music_resume)


@bot.tree.command(name="queue", description="Show the music queue")
async def slash_queue(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message(embed=action_embed("Use this inside the server.", ok=False), ephemeral=True)
        return

    items = get_queue(interaction.guild.id)
    current = now_playing.get(interaction.guild.id)
    body = [f"{neon_text('cz_list', '📋')}  **{_ui.fancy('Music Queue')}**", ""]
    if current:
        body.append(f"{neon_text('cz_play', '▶️')}  **Now**  ›  {current['title'][:80]}")
        body.append("")
    if items:
        for i, item in enumerate(items[:15], start=1):
            body.append(f"`{i:>2}`  {item['title'][:70]}")
        if len(items) > 15:
            body.append(f"-# …and {len(items) - 15} more")
    else:
        body.append("-# No upcoming songs. Add some with /play")
    body += ["", f"-# {len(items)} song{'s' if len(items) != 1 else ''} up next"]
    await interaction.response.send_message(embed=discord.Embed(description="\n".join(body)[:4000], color=PLAYER_BLUE))


@bot.tree.command(name="nowplaying", description="Show the current song")
async def slash_nowplaying(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message(embed=action_embed("Use this inside the server.", ok=False), ephemeral=True)
        return

    current = now_playing.get(interaction.guild.id)
    if current:
        gid = interaction.guild.id
        await interaction.response.defer()
        file = await render_player_card(gid, current)
        extra = {"file": file} if file else {}
        try:
            await interaction.followup.send(view=PlayerLayout(gid, current, file is not None, buttons=False),
                                            allowed_mentions=discord.AllowedMentions.none(), **extra)
        except Exception:
            await interaction.followup.send(embed=build_now_playing_embed(gid, current))
    else:
        await interaction.response.send_message(
            embed=action_embed("Nothing is playing right now.", ok=False), ephemeral=True
        )


@bot.tree.command(name="shuffle", description="Shuffle upcoming songs")
async def slash_shuffle(interaction: discord.Interaction):
    await run_control(interaction, music_shuffle)


@bot.tree.command(name="liked", description="Show the songs you liked")
async def slash_liked(interaction: discord.Interaction):
    songs = liked_songs.get(str(interaction.user.id), [])
    if not songs:
        await interaction.response.send_message(
            embed=action_embed("You haven't liked any songs yet. Press ❤️ **Like** on the player.", ok=False),
            ephemeral=True
        )
        return

    lines = [
        f"`{i:>2}.`  [{md_safe(s['title'])[:55]}]({s['url']})"
        for i, s in enumerate(reversed(songs[-20:]), start=1)
    ]
    view = _ui.neon_view(interaction.guild, "cz_like", "❤️", "Your Liked Songs", f"{len(songs)} saved  ·  newest first",
                         ["\n".join(lines)], footer="Press Like on the player to add more  ·  /play a song to hear it again")
    await interaction.response.send_message(view=view, ephemeral=True)


@bot.tree.command(name="remove", description="Remove a song by queue position")
async def slash_remove(
    interaction: discord.Interaction,
    position: discord.app_commands.Range[int, 1, 1000]
):
    if interaction.guild is None:
        await interaction.response.send_message(
            embed=action_embed("Use this inside the server.", ok=False), ephemeral=True
        )
        return

    items = get_queue(interaction.guild.id)
    if position > len(items):
        await interaction.response.send_message(
            embed=action_embed("That queue position doesn't exist.", ok=False), ephemeral=True
        )
        return

    removed = items.pop(position - 1)
    await interaction.response.send_message(
        embed=action_embed(f"Removed **{removed['title']}** from the queue.")
    )


@bot.tree.command(name="volume", description="Set music volume from 0 to 100")
async def slash_volume(
    interaction: discord.Interaction,
    amount: discord.app_commands.Range[int, 0, 100]
):
    if interaction.guild is None:
        await interaction.response.send_message(
            embed=action_embed("Use this inside the server.", ok=False), ephemeral=True
        )
        return

    guild_id = interaction.guild.id
    volumes[guild_id] = amount / 100
    voice = interaction.guild.voice_client

    if voice and voice.source and isinstance(
        voice.source, discord.PCMVolumeTransformer
    ):
        voice.source.volume = amount / 100

    await interaction.response.send_message(
        embed=action_embed(f"Volume set to {amount}% 🔊")
    )


@bot.tree.command(name="loop", description="Toggle repeating the current song")
async def slash_loop(interaction: discord.Interaction):
    await run_control(interaction, music_toggle_loop)


@bot.tree.command(name="24_7", description="Toggle 24/7 voice connection mode")
async def slash_247(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message(
            embed=action_embed("Use this inside the server.", ok=False), ephemeral=True
        )
        return

    guild_id = interaction.guild.id
    stay_connected[guild_id] = not stay_connected.get(guild_id, False)

    if stay_connected[guild_id]:
        message = "24/7 mode on. I'll stay in voice while the bot is running"
    else:
        message = "24/7 mode off. I'll leave when the music ends"
            
    await interaction.response.send_message(embed=action_embed(message))


# STOP MUSIC
@bot.tree.command(name="stop", description="Stop playback and clear the queue")
async def slash_stop(interaction: discord.Interaction):
    await run_control(interaction, music_stop, refresh=False)


# LEAVE VOICE CHANNEL
@bot.tree.command(name="leave", description="Disconnect the bot from voice chat")
async def slash_leave(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message(
            embed=action_embed("Use this inside the server.", ok=False), ephemeral=True
        )
        return

    voice = interaction.guild.voice_client
    guild_id = interaction.guild.id

    if voice:
        get_queue(guild_id).clear()
        now_playing.pop(guild_id, None)
        loop_song[guild_id] = False
        autoplay[guild_id] = False
        history.pop(guild_id, None)
        await remove_player_controls(guild_id)
        await voice.disconnect()
        await interaction.response.send_message(
            embed=action_embed("Left the voice channel. 👋")
        )
    else:
        await interaction.response.send_message(
            embed=action_embed("I'm not in a voice channel.", ok=False), ephemeral=True
        )


# CLEAR UPCOMING SONGS
@bot.tree.command(name="clearqueue", description="Clear all upcoming songs")
async def slash_clearqueue(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message(
            embed=action_embed("Use this inside the server.", ok=False), ephemeral=True
        )
        return

    get_queue(interaction.guild.id).clear()

    await interaction.response.send_message(
        embed=action_embed("Upcoming songs cleared. 🗑️")
    )


# AUTOPLAY
@bot.tree.command(name="autoplay", description="Auto-queue related songs when the queue ends")
async def slash_autoplay(interaction: discord.Interaction):
    await run_control(interaction, music_toggle_autoplay)


# ---- per-server bot profile: server admins customise the bot's look in THEIR server only ----
import base64
from typing import Literal
from discord.http import Route

PROFILE_COOLDOWN = {}              # guild_id -> time of last change (Discord rate-limits profile edits)
PROFILE_COOLDOWN_SECONDS = 20
MAX_PROFILE_IMAGE_BYTES = 8 * 1024 * 1024


def image_to_data_uri(raw, square=False):
    """Check the picture, tidy it up, and return it as a data: URI for Discord."""
    img = Image.open(BytesIO(raw))
    img.load()

    # Animated GIFs are sent untouched so the animation survives
    if (img.format or "").upper() == "GIF" and getattr(img, "is_animated", False):
        return "data:image/gif;base64," + base64.b64encode(raw).decode()

    img = img.convert("RGBA")
    if square:
        img = ImageOps.fit(img, (512, 512))     # centre-crop to a square avatar
    else:
        img.thumbnail((1920, 1920))             # banners: keep the shape, cap the size
    out = BytesIO()
    img.save(out, "PNG")
    return "data:image/png;base64," + base64.b64encode(out.getvalue()).decode()


async def edit_bot_profile(guild, **fields):
    """Change THIS bot's profile in ONE server (avatar, banner, bio, nick)."""
    route = Route("PATCH", "/guilds/{guild_id}/members/@me", guild_id=guild.id)
    return await bot.http.request(route, json=fields, reason="Bot profile changed by a server admin")


async def profile_gate(interaction):
    """Only members with Manage Server may restyle the bot, and not too often."""
    if interaction.guild is None:
        await interaction.response.send_message(embed=action_embed("Use this inside a server.", ok=False), ephemeral=True)
        return False

    perms = interaction.user.guild_permissions
    if not (perms.manage_guild or perms.administrator):
        await interaction.response.send_message(
            embed=action_embed("You need the **Manage Server** permission to change how the bot looks here.", ok=False),
            ephemeral=True,
        )
        return False

    wait = PROFILE_COOLDOWN_SECONDS - (time.time() - PROFILE_COOLDOWN.get(interaction.guild.id, 0))
    if wait > 0:
        await interaction.response.send_message(
            embed=action_embed("Slow down a little - try again in " + str(int(wait) + 1) + " seconds.", ok=False), ephemeral=True
        )
        return False

    PROFILE_COOLDOWN[interaction.guild.id] = time.time()
    return True


# ---- /botprofile : one premium "studio" panel with neon options and subtitles ----
STUDIO_COLOR = discord.Color.from_rgb(64, 140, 255)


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


# key -> (neon emoji, fallback, label, subtitle under the option)
STUDIO_PARTS = {
    "avatar": ("cz_avatar", "🖼️", "Avatar", "Changes the bot's avatar in this server"),
    "banner": ("cz_banner", "🌄", "Banner", "Changes the wide banner on the bot's profile"),
    "bio":    ("cz_bio",    "💬", "Bio",    "Changes the About Me text on the profile"),
    "name":   ("cz_name",   "🏷️", "Name",   "Changes the bot's nickname in this server"),
    "match":  ("cz_server", "🏠", "Match this server", "Use this server's icon and banner as my avatar and banner"),
    "theme":  ("cz_gear",   "🎨", "Theme colour", "Neon colour of /help and Guardian panels in this server"),
    "status": ("cza_spark", "✨", "Bot Status", "Creator: status rotator + festival themes (every server)"),
    "reset":  ("cz_reset",  "🔄", "Reset",  "Brings back the default CHILL ZONE look"),
}
RESET_PARTS = {
    "avatar": ("Avatar", "Back to the main CHILL ZONE avatar"),
    "banner": ("Banner", "Removes this server's custom banner"),
    "bio":    ("Bio",    "Clears this server's About Me text"),
    "name":   ("Name",   "Back to the bot's real name, no nickname"),
}


def studio_footer(embed, text):
    if bot.user:
        embed.set_footer(text=text, icon_url=bot.user.display_avatar.url)
    else:
        embed.set_footer(text=text)
    return embed


def studio_embed(guild):
    me = guild.me
    custom = lambda on: f"{neon_text('cz_spark', '✨')} Custom" if on else "Default"
    lines = [
        f"## {neon_text('cza_profile', '🎨')}  {fancy('BOT PROFILE STUDIO')}",
        "-# " + tiny("my look in this server only"),
        "",
        f"{neon_text('cz_avatar', '🖼️')}  **Avatar**  ›  {custom(me.guild_avatar)}",
        f"{neon_text('cz_banner', '🌄')}  **Banner**  ›  {custom(getattr(me, 'guild_banner', None))}",
        f"{neon_text('cz_name', '🏷️')}  **Name**  ›  {me.display_name}",
        f"{neon_text('cz_bio', '💬')}  **Bio**  ›  server About Me",
        "",
        f"-# Pick what to change in the menu below  ·  or `/bot avatar`, `/bot name`, `/bot match`…",
    ]
    embed = discord.Embed(description="\n".join(lines), color=STUDIO_COLOR)
    embed.set_thumbnail(url=me.display_avatar.url)
    banner = getattr(me, "guild_banner", None)
    if banner:
        embed.set_image(url=banner.url)
    return studio_footer(embed, "Manage Server only")


def result_embed(kind, user, guild, *, detail=None, image_url=None, parts=None):
    titles = {"avatar": "Avatar Updated", "banner": "Banner Updated", "bio": "Bio Updated",
              "name": "Name Updated", "reset": "Profile Reset", "match": "Matched This Server"}
    emoji, fallback = STUDIO_PARTS[kind][:2]
    lines = [
        f"{neon_text(emoji, fallback)}  **{fancy(titles[kind])}**",
        "-# " + tiny("the new look is live in ") + guild.name,
        "",
    ]
    if kind == "bio":
        lines += ["> " + line if line.strip() else "> ⠀" for line in detail.splitlines()]
    elif kind == "name":
        lines.append(f"{neon_text('cz_spark', '✨')}  Now showing as  **{detail}**")
    elif kind == "match":
        lines.append(f"{neon_text('cz_server', '🏠')}  Avatar and banner now follow **{guild.name}**")
    elif kind == "reset":
        for key in parts:
            e, f = STUDIO_PARTS[key][:2]
            lines.append(f"{neon_text(e, f)}  {fancy(RESET_PARTS[key][0])}  ➜  `Default`")
    else:
        lines.append(f"{neon_text('cz_image', '🖼️')}  New {kind} applied for this server")
    lines += ["-# ⠀", f"{neon_text('cz_user', '👤')}  Changed by  **{user.name}**"]

    embed = discord.Embed(description="\n".join(lines), color=STUDIO_COLOR)
    if image_url and kind == "avatar":
        embed.set_thumbnail(url=image_url)
    elif image_url:
        embed.set_image(url=image_url)
    return studio_footer(embed, "CHILL ZONE  •  Bot Profile Studio")


def can_restyle(member):
    perms = getattr(member, "guild_permissions", None)
    return bool(perms and (perms.manage_guild or perms.administrator))


async def studio_apply(interaction, studio, kind, fields, **card):
    """Send the change to Discord, post the premium result card, refresh the panel."""
    try:
        await edit_bot_profile(interaction.guild, **fields)
    except discord.HTTPException as exc:
        PROFILE_COOLDOWN.pop(interaction.guild.id, None)
        await interaction.followup.send(embed=action_embed(
            "Discord refused that change: " + str(exc.text or exc), ok=False), ephemeral=True)
        return
    await interaction.followup.send(embed=result_embed(kind, interaction.user, interaction.guild, **card))
    if studio is not None:
        await studio.refresh()


class StudioImageModal(discord.ui.Modal):
    def __init__(self, studio, kind):
        super().__init__(title="Bot " + STUDIO_PARTS[kind][2], timeout=600)
        self.studio, self.kind = studio, kind
        self.upload = discord.ui.FileUpload(required=True, min_values=1, max_values=1)
        hint = ("Square pictures look best  •  PNG, JPG, WEBP or GIF  •  8 MB max" if kind == "avatar"
                else "Wide pictures look best (about 3:1)  •  PNG, JPG, WEBP or GIF  •  8 MB max")
        self.add_item(discord.ui.Label(text="Upload the new " + kind, description=hint, component=self.upload))

    async def on_submit(self, interaction):
        image = self.upload.values[0]
        if not await profile_gate(interaction):
            return
        if not (image.content_type or "").startswith("image/"):
            PROFILE_COOLDOWN.pop(interaction.guild.id, None)
            return await interaction.response.send_message(
                embed=action_embed("Please upload a PNG, JPG, WEBP or GIF image.", ok=False), ephemeral=True)
        if image.size > MAX_PROFILE_IMAGE_BYTES:
            PROFILE_COOLDOWN.pop(interaction.guild.id, None)
            return await interaction.response.send_message(
                embed=action_embed("That image is too big (8 MB max).", ok=False), ephemeral=True)

        await interaction.response.defer(thinking=True)
        try:
            raw = await image.read()
            data_uri = await asyncio.to_thread(image_to_data_uri, raw, self.kind == "avatar")
        except Exception as exc:
            PROFILE_COOLDOWN.pop(interaction.guild.id, None)
            print("Profile image error: " + type(exc).__name__ + ": " + str(exc))
            return await interaction.followup.send(
                embed=action_embed("I couldn't read that image. Try a different file.", ok=False), ephemeral=True)
        await studio_apply(interaction, self.studio, self.kind, {self.kind: data_uri}, image_url=image.url)


class StudioTextModal(discord.ui.Modal):
    def __init__(self, studio, kind, current=None):
        super().__init__(title="Bot " + STUDIO_PARTS[kind][2], timeout=600)
        self.studio, self.kind = studio, kind
        if kind == "bio":
            self.box = discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=190,
                                            placeholder="Your vibe, your words ✨")
            label, hint = "New bio", "Shows in the bot's About Me in this server  •  190 characters max"
        else:
            self.box = discord.ui.TextInput(max_length=32, default=current, placeholder="CHILL ZONE BOT")
            label, hint = "New name", "The nickname members see in this server  •  32 characters max"
        self.add_item(discord.ui.Label(text=label, description=hint, component=self.box))

    async def on_submit(self, interaction):
        text = self.box.value.strip()
        if not text:
            return await interaction.response.send_message(
                embed=action_embed("That was empty. Nothing changed.", ok=False), ephemeral=True)
        if not await profile_gate(interaction):
            return
        await interaction.response.defer(thinking=True)
        field = "bio" if self.kind == "bio" else "nick"
        await studio_apply(interaction, self.studio, self.kind, {field: text}, detail=text)


class StudioResetModal(discord.ui.Modal):
    def __init__(self, studio):
        super().__init__(title="Reset Bot Profile", timeout=600)
        self.studio = studio
        self.pick = discord.ui.CheckboxGroup(min_values=1, max_values=len(RESET_PARTS), options=[
            discord.CheckboxGroupOption(label=label, value=key, description=sub)
            for key, (label, sub) in RESET_PARTS.items()
        ])
        self.add_item(discord.ui.Label(text="What should go back to default?",
                                       description="Tick one or more  •  only this server changes",
                                       component=self.pick))

    async def on_submit(self, interaction):
        parts = [key for key in RESET_PARTS if key in self.pick.values]
        if not await profile_gate(interaction):
            return
        await interaction.response.defer(thinking=True)
        fields = {("nick" if key == "name" else key): None for key in parts}
        await studio_apply(interaction, self.studio, "reset", fields, parts=parts)


class StudioView(discord.ui.View):
    def __init__(self, guild):
        super().__init__(timeout=600)
        self.guild, self.message = guild, None
        self.menu = discord.ui.Select(
            placeholder="✦ Choose what to restyle…",
            options=[discord.SelectOption(label=label, value=key, description=sub, emoji=neon(e, f))
                     for key, (e, f, label, sub) in STUDIO_PARTS.items()],
        )
        self.menu.callback = self.picked
        self.add_item(self.menu)

    async def interaction_check(self, interaction):
        if can_restyle(interaction.user):
            return True
        await interaction.response.send_message(
            embed=action_embed("You need the Manage Server permission to restyle the bot here.", ok=False),
            ephemeral=True)
        return False

    async def picked(self, interaction):
        kind = self.menu.values[0]
        if kind == "match":
            await studio_match(interaction, self)
            await self.refresh()
            return
        if kind in ("theme", "status"):
            await guardian.studio_open(interaction, kind)
            await self.refresh()
            return
        if kind in ("avatar", "banner"):
            modal = StudioImageModal(self, kind)
        elif kind == "reset":
            modal = StudioResetModal(self)
        else:
            modal = StudioTextModal(self, kind, current=interaction.guild.me.nick)
        await interaction.response.send_modal(modal)
        await self.refresh()                   # clears the menu so the same option can be picked again

    async def refresh(self):
        if self.message is None:
            return
        try:
            await self.message.edit(embed=studio_embed(self.guild), view=self)
        except discord.HTTPException:
            pass

    async def on_timeout(self):
        self.menu.disabled = True
        self.menu.placeholder = "Studio closed  •  use /bot studio again"
        await self.refresh()


async def botprofile(interaction: discord.Interaction):
    if interaction.guild is None:
        return await interaction.response.send_message(embed=action_embed("Use this inside a server.", ok=False), ephemeral=True)
    if not can_restyle(interaction.user):
        return await interaction.response.send_message(
            embed=action_embed("You need the Manage Server permission to restyle the bot here.", ok=False),
            ephemeral=True)
    view = StudioView(interaction.guild)
    sent = await interaction.response.send_message(embed=studio_embed(interaction.guild), view=view)
    if isinstance(sent, discord.Message):              # the # prefix version returns the message
        view.message = sent
    else:
        try:
            view.message = await interaction.original_response()
        except Exception:
            view.message = None


async def studio_match(interaction, studio=None):
    """Use the server's own icon and banner as the bot's avatar and banner here."""
    g = interaction.guild
    if g.icon is None and g.banner is None:
        return await interaction.response.send_message(
            embed=action_embed("This server has no icon or banner to copy yet.", ok=False), ephemeral=True)
    if not await profile_gate(interaction):
        return
    await interaction.response.defer(thinking=True)
    fields = {}
    try:
        if g.icon is not None:
            fields["avatar"] = await asyncio.to_thread(image_to_data_uri, await g.icon.read(), True)
        if g.banner is not None:
            fields["banner"] = await asyncio.to_thread(image_to_data_uri, await g.banner.read(), False)
    except Exception as exc:
        PROFILE_COOLDOWN.pop(g.id, None)
        return await interaction.followup.send(embed=action_embed(f"I couldn't copy the server pictures: {exc}", ok=False),
                                               ephemeral=True)
    await studio_apply(interaction, studio, "match", fields,
                       image_url=g.icon.url if g.icon else (g.banner.url if g.banner else None))


bot_group = discord.app_commands.Group(name="bot", description="My look in this server: avatar, banner, name, bio, theme",
                                       guild_only=True, default_permissions=discord.Permissions(manage_guild=True))


async def _bot_gate(interaction):
    if not can_restyle(interaction.user):
        await interaction.response.send_message(
            embed=action_embed("You need the Manage Server permission to restyle the bot here.", ok=False), ephemeral=True)
        return False
    return True


@bot_group.command(name="avatar", description="Upload a new avatar for me in this server")
async def bot_avatar(interaction: discord.Interaction):
    if await _bot_gate(interaction):
        await interaction.response.send_modal(StudioImageModal(None, "avatar"))


@bot_group.command(name="banner", description="Upload a new profile banner for me in this server")
async def bot_banner(interaction: discord.Interaction):
    if await _bot_gate(interaction):
        await interaction.response.send_modal(StudioImageModal(None, "banner"))


@bot_group.command(name="name", description="Change my nickname in this server")
async def bot_name(interaction: discord.Interaction):
    if await _bot_gate(interaction):
        await interaction.response.send_modal(StudioTextModal(None, "name", current=interaction.guild.me.nick))


@bot_group.command(name="bio", description="Change my About Me in this server")
async def bot_bio(interaction: discord.Interaction):
    if await _bot_gate(interaction):
        await interaction.response.send_modal(StudioTextModal(None, "bio"))


@bot_group.command(name="match", description="Use this server's icon and banner as my avatar and banner")
async def bot_match(interaction: discord.Interaction):
    if await _bot_gate(interaction):
        await studio_match(interaction)


@bot_group.command(name="theme", description="Neon colour of my panels in this server")
async def bot_theme(interaction: discord.Interaction):
    if await _bot_gate(interaction):
        await guardian.studio_open(interaction, "theme")


@bot_group.command(name="status", description="Creator: status rotator and festival themes")
async def bot_status(interaction: discord.Interaction):
    if await _bot_gate(interaction):
        await guardian.studio_open(interaction, "status")


@bot_group.command(name="reset", description="Bring back my default look in this server")
async def bot_reset(interaction: discord.Interaction):
    if await _bot_gate(interaction):
        await interaction.response.send_modal(StudioResetModal(None))


@bot_group.command(name="studio", description="Open the Bot Profile Studio: avatar, banner, bio, name, match, theme")
async def bot_studio(interaction: discord.Interaction):
    await botprofile(interaction)


bot.tree.add_command(bot_group)


# ---- /help : CHILL ZONE help centre --------------------------------------------
# Home page (greeting, live stats, creator) + a menu of modules. Each module lists its
# commands with what they do. The list is read from the bot's real commands, so new
# commands show up by themselves. Icons are the pulsing neon emojis (cza_*).
import cz_ui as _ui
_ui.bind(bot)

BOT_CREATOR_ID = 796999898120585227
BOT_CREATOR_NAME = "Yasar"
SUPPORT_URL = "https://discord.gg/aMxyq8QHP"
HELP_CATEGORIES = {   # key: (animated icon, fallback, title, one-line description)
    "music": ("cza_music", "🎵", "Music Hub", "Play songs, queue, player, playlists, radio"),
    "voice": ("cza_voice", "🎙️", "Voice", "Join, 24/7, VC status and Join to Create channels"),
    "moderation": ("cza_mod", "🔨", "Moderation", "Ban, timeout, warn, mute, lock, roles, cases"),
    "automod": ("cz_robot", "🤖", "AutoMod", "Filters, spam guards and warn rules"),
    "security": ("cza_security", "🛡️", "Security & Authority", "Security Center, Controversy, lockdown, backups"),
    "staff": ("cz_crown", "👑", "Staff Control", "Admin & staff limits, staff roles and mod setup"),
    "logs": ("cza_logs", "📜", "Activity Logging", "Logs and audit trails for every move"),
    "greetings": ("cz_join", "👋", "Greetings", "Welcome messages with GIFs and buttons"),
    "profile": ("cza_profile", "🎨", "Bot Profile Studio", "The bot's avatar, banner, bio and name"),
    "games": ("cza_spark", "🎮", "Games", "Tic tac toe, connect 4, trivia, type race, hangman"),
    "fun": ("cz_smile", "😂", "Fun", "Memes, love & marriage, hugs, ship, truth or dare"),
    "stats": ("cz_gauge", "📊", "Stats", "Invites, voice, messages, levels and every leaderboard"),
    "general": ("cza_general", "🧰", "Utility Hub", "Server templates, stats channels, ping, user info"),
}
HELP_HOME_SHORT = {   # short one-liners for the Home page (fit one line on a phone)
    "music": "Songs, queue, player, radio",
    "voice": "24/7, VC status, Join to Create",
    "moderation": "Ban, timeout, warn, lock, cases",
    "automod": "Filters and spam guards",
    "security": "Security Center, lockdown, backups",
    "staff": "Staff limits, roles, mod setup",
    "logs": "Audit trail for every move",
    "greetings": "Welcome with GIFs and buttons",
    "profile": "Avatar, banner, bio, name",
    "games": "Tic tac toe, trivia, hangman",
    "fun": "Memes, hugs, ship, truth or dare",
    "stats": "Invites, voice, levels, leaderboards",
    "general": "Templates, ping, user info",
}
HELP_BY_NAME = {   # command name -> category (wins over the file it comes from)
    "vc": "voice", "join": "voice", "move": "voice", "leaderboard": "voice", "leave": "voice", "24_7": "voice", "vcstatus": "voice", "tempvoice": "voice",
    "mute": "voice", "unmute": "voice", "deafen": "voice", "undeafen": "voice",
    "automod": "automod", "warnrules": "automod", "blockedwords": "automod",
    "welcome": "greetings", "invites": "greetings", "ticket": "moderation",
    "roles": "general", "afk": "general", "remind": "general", "bump": "greetings", "staff": "staff", "mod": "staff",
    "engage": "general", "birthday": "general", "servertools": "general", "announce": "general",
    "giveaway": "general", "modmail": "moderation", "admin": "staff", "stats": "stats", "rank": "stats", "level": "stats", "game": "games", "fun": "fun", "love": "fun", "act": "fun", "meme": "fun",
    "controversy": "security",
    "botprofile": "profile", "bot": "profile",
    "ping": "general", "help": "general", "userinfo": "general", "maintenance": "security",
    "template": "general", "counters": "general",
}
HELP_GENERAL = {"ping", "help"}
HELP_PER_PAGE = 3000          # characters per page (Discord allows 4000 in one panel)
HELP_ITEMS_PER_PAGE = 10      # commands per page
HELP_MAIN_PANELS = {          # category -> (command, what the big panel does), shown on top, highlighted
    "security": ("security setup", "Security Center · anti-nuke, anti-raid, anti-spam, anti-bot, backups"),
    "staff": [("admin setup", "Owner only · what your admins can not do  ·  restricted + ignore list"),
              ("staff setup", "Admins · what your mods / staff can not do  ·  undo their actions, take their roles"),
              ("mod setup", "Staff & admin roles, mod log channel, appeals, DMs and warn rules")],
    "automod": ("automod setup", "Quick panel · every filter, action and ignore list in one place"),
    "logs": ("logs setup", "Quick panel · auto-create every log channel, pick events and the ignore list"),
    "greetings": [("welcome setup", "Welcome message, GIF, buttons, avatar and ping"),
                  ("welcome leave", "Goodbye message when someone leaves"),
                  ("welcome invitetracker", "Who invited who, invite log, bonus invites"),
                  ("bump setup", "DISBOARD bump reminder · channel, ping role, thank-you message")],
    "profile": ("bot studio", "Bot Profile Studio · avatar, banner, name, bio, match this server, theme"),
    "general": [("template preset", "Build a whole server · roles, categories, channels in one go"),
                ("counters setup", "Server stats channels · members, online, in voice")],
}
_help_ids = {}                # guild id (0 = global) -> {command name: id}, for clickable commands
COMMAND_STATS_FILE = "command_stats.json"


def _load_command_stats():
    try:
        with open(COMMAND_STATS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"total": 0, "days": {}}


command_stats = _load_command_stats()


@bot.listen("on_app_command_completion")
async def count_command_use(interaction, command):
    today = time.strftime("%Y-%m-%d")
    command_stats["total"] = command_stats.get("total", 0) + 1
    days = command_stats.setdefault("days", {})
    days[today] = days.get(today, 0) + 1
    for old in sorted(days)[:-30]:             # keep the last 30 days only
        days.pop(old, None)
    try:
        with open(COMMAND_STATS_FILE, "w", encoding="utf-8") as f:
            json.dump(command_stats, f)
    except OSError:
        pass


def _help_module(cmd):
    """Which file a command (or a group's first sub-command) comes from."""
    if isinstance(cmd, discord.app_commands.Group):
        for sub in cmd.walk_commands():
            if isinstance(sub, discord.app_commands.Command):
                return getattr(sub.callback, "__module__", "") or ""
        return ""
    return getattr(getattr(cmd, "callback", None), "__module__", "") or ""


def _help_category(cmd):
    if cmd.name in HELP_BY_NAME:
        return HELP_BY_NAME[cmd.name]
    module = _help_module(cmd)
    for key, prefix in (("moderation", "moderation"), ("security", "security"),
                        ("logs", "server_logs"), ("music", "music_extras"), ("voice", "tempvoice")):
        if module.startswith(prefix):
            return key
    if cmd.name == "botprofile":
        return "profile"
    if cmd.name in HELP_GENERAL:
        return "general"
    return "music"


async def _help_command_ids(guild):
    """Command IDs from Discord (fetched once), so commands in the panel can be clicked."""
    ids = {}
    for key, target in ((0, None), (guild.id if guild else None, guild)):
        if key is None:
            continue
        if key not in _help_ids:
            try:
                fetched = await bot.tree.fetch_commands(guild=target) if target else await bot.tree.fetch_commands()
                _help_ids[key] = {c.name: c.id for c in fetched}
            except Exception:
                pass                   # try again next time instead of caching nothing
        ids.update(_help_ids.get(key, {}))
    return ids


def _help_entries(cmd, ids, parent=""):
    """[(clickable command, description)] for a command or every sub-command of a group."""
    full = f"{parent}{cmd.name}"
    if isinstance(cmd, discord.app_commands.Group):
        out = []
        for sub in cmd.commands:
            out += _help_entries(sub, ids, full + " ")
        return out
    top = full.split(" ")[0]
    shown = f"</{full}:{ids[top]}>" if top in ids else f"`/{full}`"
    return [(full, shown, (cmd.description or "").strip())]


def _help_data(guild, ids):
    """{category: [(command, description)]} from global commands + this server's commands."""
    seen, data = set(), {key: [] for key in HELP_CATEGORIES}
    commands_now = list(bot.tree.get_commands())
    if guild:
        commands_now += list(bot.tree.get_commands(guild=guild))
    for cmd in sorted(commands_now, key=lambda c: c.name):
        if cmd.name in seen or not isinstance(cmd, (discord.app_commands.Command, discord.app_commands.Group)):
            continue
        seen.add(cmd.name)
        data[_help_category(cmd)] += _help_entries(cmd, ids)
    return data


HELP_SHORT = {   # one short line per command in /help (anything not here is shortened automatically)
    "leave": "Disconnect the bot from voice", "move": "Move the bot to your VC", "join": "Bring the bot to your VC",
    "24_7": "Keep the bot in voice 24/7", "vcstatus": "Bot's voice and player status",
    "leaderboard": "Top members by time in voice",
    "mute": "Server-mute members", "unmute": "Remove server-mute", "deafen": "Server-deafen members",
    "undeafen": "Remove server-deafen", "timeout": "Time out members", "untimeout": "Remove a timeout",
    "tempvoice setup": "Set up Join to Create", "tempvoice panel": "Post the Temp Voice panel",
    "ban user": "Ban a user", "ban temp": "Ban for a set time", "ban soft": "Ban + unban to clear messages",
    "unban": "Unban a user", "kick": "Kick a member", "lock": "Lock or unlock a channel",
    "hide": "Hide or unhide a channel", "slowmode": "Set channel slowmode", "blacklist": "Blocked words and websites",
    "whitelist": "One whitelist: security + AutoMod", "warnrules": "Auto-punishments for warnings",
    "automod setup": "AutoMod Center", "automod badwords": "Bad-word filter on/off",
    "nickname tag": "Add/remove a name tag for many members",
    "ticket setup": "Set up help tickets", "roles setup": "Set up self roles", "afk": "Set yourself AFK",
    "remind set": "Remind me later", "remind list": "Your reminders", "remind cancel": "Cancel a reminder",
    "invites": "Invite leaderboard", "filter": "Bass boost, nightcore, 8D…", "rank": "Your level card", "bump setup": "DISBOARD bump reminder",
    "engage": "Suggestions, starboard, birthdays, counting…", "birthday set": "Save your birthday",
    "birthday remove": "Forget your birthday", "birthday list": "Upcoming birthdays",
    "vc drag": "Pull a member into your voice channel",
    "vc lock": "Hide your VC · people inside keep stream & chat", "vc dragall": "Pull everyone in voice into your VC", "vc unlock": "Open the VC for everyone again",
    "security shield": "Guardian: Bot Shield, Owner Approval, Panic", "mod profile": "A member's full record card",
    "mod note": "Private staff note on a member", "mod staffstats": "Staff activity + inactive staff",
    "birthday wish": "Neon birthday banner for a member", "birthday banner": "Set the birthday banner picture",
    "announce post": "Post an announcement from the bot", "announce rules": "Write / update the rules message",
    "announce channel": "Default announcement channel",
    "servertools": "Announce, sticky, schedule, stats, YouTube…",
    "music requestchannel": "Type a song name in a channel to play it",
    "giveaway": "Start a giveaway", "modmail": "Members DM the bot, staff answer",
    "meme": "Tamil memes · auto-post timer",
    "template link": "Build from a Discord template link", "template preset": "Ready-made server layouts",
    "template text": "Type a layout and build it", "template copy": "Copy another server's layout",
    "template save": "Make a template link of this server", "counters setup": "Server stats channels",
    "admin setup": "Owner: limit what your admins can do", "staff setup": "Limit what your mods / staff can do",
    "security setup": "Security Center",
    "lockdown": "Lock or unlock every text channel", "antiraid": "Anti-Raid quick settings",
    "antinuke": "Anti-Nuke quick settings", "anti_spam": "Anti-Spam on/off", "anti_bot": "Anti-Bot on/off",
    "punishment": "What happens to attackers", "backup_server": "Save a server backup now",
    "level setup": "Set up levels & role rewards", "level leaderboard": "Top members by XP", "role temp": "Give a role for a set time",
    "playlist add": "Add a song to a playlist", "playlist list": "Show your playlists",
    "maintenance": "Owner: lock every channel + neon notice · Off opens all", "help": "All commands, by module", "mod staffrole": "Set the staff role",
    "mod adminrole": "Set the admin role", "ban soft": "Ban + unban to clear messages",
    "play": "Play a song or link", "skip": "Skip the song", "stop": "Stop and clear the queue",
}


def _help_short(full, desc):
    """One short line: the curated text, else the description cut at the first ':' '(' or ' — '."""
    if full in HELP_SHORT:
        return HELP_SHORT[full]
    text = (desc or "No description").strip()
    for cut in (":", " (", " — ", " · ", "; ", ", e.g."):
        if cut in text:
            text = text.split(cut)[0]
    text = text.rstrip(". ")
    if len(text) > 48:
        text = text[:48].rsplit(" ", 1)[0] + "…"
    return text


def _help_pages(entries):
    pages, cur, count = [], "", 0
    for full, shown, desc in entries:
        block = f"▸ {shown}\n-# {_help_short(full, desc)}\n-# ⠀\n"
        if cur and (len(cur) + len(block) > HELP_PER_PAGE or count >= HELP_ITEMS_PER_PAGE):
            pages.append(cur)
            cur, count = "", 0
        cur += block
        count += 1
    if cur:
        pages.append(cur)
    return pages or ["Nothing here yet."]


def _creator_link():
    return f"[**{BOT_CREATOR_NAME}**](https://discord.com/users/{BOT_CREATOR_ID})"


def _cmd(ids, full):
    top = full.split(" ")[0]
    return f"</{full}:{ids[top]}>" if top in ids else f"`/{full}`"


def _thanks_view(guild, ids):
    """Neon 'thanks for adding me' card, sent when the bot joins a new server."""
    view = discord.ui.LayoutView(timeout=None)
    box = discord.ui.Container(accent_colour=PLAYER_BLUE)
    top = discord.ui.TextDisplay(
        f"## {_ui.icon('cza_spark', '✨')}  {_ui.fancy('THANKS FOR ADDING ME')}\n"
        f"-# {_ui.tiny('chill zone bot is now in')} **{guild.name}**")
    if bot.user and bot.user.display_avatar:
        box.add_item(discord.ui.Section(top, accessory=discord.ui.Thumbnail(bot.user.display_avatar.url)))
    else:
        box.add_item(top)
    box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.large))
    box.add_item(discord.ui.TextDisplay(
        f"> {_ui.icon('cz_list', '📋')}  **Explore every command**  ›  {_cmd(ids, 'help')}\n"
        f"> -# {_ui.tiny('music, security, moderation, games, fun, stats and more')}"))
    box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
    box.add_item(discord.ui.TextDisplay("\n".join([
        f"**{_ui.fancy('Quick start')}**",
        f"{_ui.icon('cza_security', '🛡️')}  {_cmd(ids, 'security setup')}  ·  protect the server",
        f"{_ui.icon('cz_robot', '🤖')}  {_cmd(ids, 'automod setup')}  ·  spam and bad-word filters",
        f"{_ui.icon('cza_logs', '📜')}  {_cmd(ids, 'logs setup')}  ·  log channels in one click",
        f"{_ui.icon('cz_join', '👋')}  {_cmd(ids, 'welcome setup')}  ·  welcome, leave and boost messages",
        f"{_ui.icon('cza_music', '🎵')}  {_cmd(ids, 'play')}  ·  music in your voice channel",
        f"{_ui.icon('cza_spark', '🎮')}  {_cmd(ids, 'game tictactoe')}  ·  games and fun with friends",
    ])))
    box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
    box.add_item(discord.ui.TextDisplay(
        f"-# {_ui.icon('cz_shield', '🛡️')}  Made by {_creator_link()}  {_ui.icon('cz_crown', '👑')}"))
    row = discord.ui.ActionRow(
        discord.ui.Button(label="Invite me", style=discord.ButtonStyle.link, url=build_invite_url(),
                          emoji=_ui.emoji("cza_spark", "✨")),
        discord.ui.Button(label="Support Server", style=discord.ButtonStyle.link, url=SUPPORT_URL,
                          emoji=_ui.emoji("cz_shield", "🛟")),
        discord.ui.Button(label=f"Made by {BOT_CREATOR_NAME}", style=discord.ButtonStyle.link,
                          url=f"https://discord.com/users/{BOT_CREATOR_ID}", emoji=_ui.emoji("cz_crown", "👑")))
    box.add_item(row)
    view.add_item(box)
    return view


@bot.listen("on_guild_join")
async def thanks_for_adding(guild):
    me = guild.me
    def ok(ch):
        p = ch.permissions_for(me)
        return p.view_channel and p.send_messages and p.embed_links
    channel = guild.system_channel if guild.system_channel and ok(guild.system_channel) else None
    if channel is None:
        texts = [c for c in guild.text_channels if ok(c)]
        channel = next((c for c in texts if any(w in c.name.lower() for w in ("general", "chat", "welcome", "lounge"))),
                       texts[0] if texts else None)
    try:
        ids = await _help_command_ids(guild)
    except Exception:
        ids = {}
    view = _thanks_view(guild, ids)
    if channel is not None:
        try:
            await channel.send(view=view, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException as exc:
            print(f"[join] couldn't post the thanks card in {guild.name}: {exc}")
    try:                                       # also DM whoever added the bot (needs View Audit Log)
        async for entry in guild.audit_logs(limit=5, action=discord.AuditLogAction.bot_add):
            if entry.target and bot.user and entry.target.id == bot.user.id and entry.user and not entry.user.bot:
                await entry.user.send(view=_thanks_view(guild, ids))
                break
    except (discord.HTTPException, AttributeError):
        pass


class HelpPanel(discord.ui.LayoutView):
    def __init__(self, user, data):
        super().__init__(timeout=900)
        self.user, self.data = user, data
        self.cat, self.page, self.message, self.closed = "home", 0, None, False
        self.build()

    # ---- pages ----
    def _home(self, box):
        total = sum(len(v) for v in self.data.values())
        servers = len(bot.guilds)
        members = sum(g.member_count or 0 for g in bot.guilds)
        today = command_stats.get("days", {}).get(time.strftime("%Y-%m-%d"), 0)
        lifetime = command_stats.get("total", 0)
        head = (f"## {_ui.icon('cza_home', '👑')}  {_ui.fancy('CHILL ZONE BOT')}\n"
                f"-# {_ui.tiny('music • moderation • security • logs — all in one')}")
        if bot.user:
            box.add_item(discord.ui.Section(discord.ui.TextDisplay(head),
                                            accessory=discord.ui.Thumbnail(bot.user.display_avatar.url)))
        else:
            box.add_item(discord.ui.TextDisplay(head))
        box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.large))
        box.add_item(discord.ui.TextDisplay(
            f"> {_ui.icon('cza_spark', '✨')}  Hey {self.user.mention}, **thanks for checking me out!**"))
        box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
        box.add_item(discord.ui.TextDisplay(
            f"> {_ui.icon('cz_info', 'ℹ️')}  **{_ui.fancy('Live stats')}**\n"
            f"> **{total:,}** commands  ·  **{servers:,}** servers  ·  **{members:,}** members\n"
            f"> **{today:,}** commands used today  ·  **{lifetime:,}** all-time"))
        box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
        modules = sum(1 for key in HELP_CATEGORIES if self.data[key])
        box.add_item(discord.ui.TextDisplay(                                  # short "why me" instead of the long module list
            f"> {_ui.icon('cza_spark', '✨')}  **{_ui.fancy('Why CHILL ZONE')}**\n"
            f"> {_ui.icon('cz_headset', '🎧')}  Music & Tamil FM that keeps playing  ·  `/play`\n"
            f"> {_ui.icon('cz_shield', '🛡️')}  Anti-nuke & anti-raid on guard 24/7  ·  `/security`\n"
            f"> {_ui.icon('cz_game', '🎮')}  Games, love & memes for everyone  ·  `/game`\n"
            f"> -# {modules} modules  ·  open any of them from the menu below"))
        box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.large))
        box.add_item(discord.ui.TextDisplay(
            f"> {_ui.icon('cza_spark', '⚡')}  **{_ui.fancy('Quick commands')}**\n"
            f"> -# Owner & admins: type **`quick`** in chat for no-slash commands"))
        box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
        box.add_item(discord.ui.TextDisplay(
            f"> {_ui.icon('cz_list', '📋')}  Open a module from the menu below\n"
            f"> -# Every command shows what it does  ·  click a blue command to use it"))
        box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.large))
        box.add_item(discord.ui.TextDisplay(
            f"### {_ui.icon('cz_shield', '🛡️')}  Built & secured by {_creator_link()}  {_ui.icon('cz_crown', '👑')}"))
        return [None]

    def _category(self, box):
        e, f, title, sub = HELP_CATEGORIES[self.cat]
        entries = self.data[self.cat]
        mains = HELP_MAIN_PANELS.get(self.cat) or []
        if isinstance(mains, tuple):
            mains = [mains]
        by_name = {x[0]: x for x in entries}
        featured = [(by_name[name], what) for name, what in mains if name in by_name]
        top = {id(x) for x, _ in featured}
        pages = _help_pages([x for x in entries if id(x) not in top])
        self.page = max(0, min(self.page, len(pages) - 1))
        part = f"  •  {_ui.tiny('page')} {self.page + 1}/{len(pages)}" if len(pages) > 1 else ""
        box.add_item(discord.ui.TextDisplay(
            f"## {_ui.icon(e, f)}  {_ui.fancy(title.upper())}\n"
            f"-# {_ui.tiny(sub)}  •  {len(self.data[self.cat])} {_ui.tiny('commands')}{part}"))
        box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.large))
        if featured:
            head = "MAIN PANEL" if len(featured) == 1 else "MAIN PANELS"
            body = "\n".join(f"> ### {x[1]}\n> -# {what}" for x, what in featured)
            box.add_item(discord.ui.TextDisplay(
                f"> {_ui.icon('cza_spark', '✨')}  **{_ui.fancy(head)}**\n{body}\n"
                f"> -# {_ui.tiny('the commands below are quick shortcuts for the same settings')}"))
            box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.large))
        box.add_item(discord.ui.TextDisplay(pages[self.page].rstrip()))
        return pages

    def build(self):
        self.clear_items()
        box = discord.ui.Container(accent_colour=_ui.accent(getattr(self.user, 'guild', None), PLAYER_BLUE))
        pages = self._home(box) if self.cat == "home" else self._category(box)
        box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.large))

        options = [discord.SelectOption(label="Home", value="home", description="Stats, creator and all modules",
                                        emoji=_ui.emoji("cza_home", "🏠"), default=self.cat == "home")]
        for key, (e, f, title, sub) in HELP_CATEGORIES.items():
            if self.data[key]:
                options.append(discord.SelectOption(
                    label=title, value=key, description=f"{len(self.data[key])} commands · {sub}"[:100],
                    emoji=_ui.emoji(e, f), default=self.cat == key))
        self.menu = discord.ui.Select(
            placeholder="Help closed • type /help again" if self.closed else "✦ Explore command modules & features",
            options=options, disabled=self.closed)
        self.menu.callback = self.picked
        box.add_item(discord.ui.ActionRow(self.menu))

        if self.cat != "home":
            back = discord.ui.Button(label="Previous", style=discord.ButtonStyle.secondary,
                                     emoji=_ui.emoji("cz_previous", "⬅️"), disabled=self.closed or self.page == 0)
            home = discord.ui.Button(label="Home", style=discord.ButtonStyle.primary,
                                     emoji=_ui.emoji("cza_home", "🏠"), disabled=self.closed)
            nxt = discord.ui.Button(label="Next", style=discord.ButtonStyle.secondary,
                                    emoji=_ui.emoji("cz_skip", "➡️"),
                                    disabled=self.closed or self.page >= len(pages) - 1)
            back.callback, nxt.callback, home.callback = self.turner(-1), self.turner(1), self.go_home
            box.add_item(discord.ui.ActionRow(back, home, nxt) if len(pages) > 1 else discord.ui.ActionRow(home))
        box.add_item(discord.ui.ActionRow(
            discord.ui.Button(label="Support Server", style=discord.ButtonStyle.link, url=SUPPORT_URL,
                              emoji=_ui.emoji("cz_shield", "🛟")),
            discord.ui.Button(label="Invite Me", style=discord.ButtonStyle.link, url=build_invite_url(),
                              emoji=_ui.emoji("cza_spark", "✨"))))
        box.add_item(discord.ui.TextDisplay(f"-# 👑 {_ui.tiny('powered by chill zone development')}"))
        self.add_item(box)

    # ---- clicks ----
    async def interaction_check(self, interaction):
        if interaction.user.id == self.user.id:
            return True
        await interaction.response.send_message(
            embed=_ui.error_card("This menu belongs to someone else. Type /help to open your own."), ephemeral=True)
        return False

    async def picked(self, interaction):
        self.cat, self.page = self.menu.values[0], 0
        self.build()
        await interaction.response.edit_message(view=self)

    async def go_home(self, interaction):
        self.cat, self.page = "home", 0
        self.build()
        await interaction.response.edit_message(view=self)

    def turner(self, step):
        async def turn(interaction):
            self.page += step
            self.build()
            await interaction.response.edit_message(view=self)
        return turn

    async def on_timeout(self):
        self.closed = True
        self.build()
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


async def quick_help(message):
    """`help` typed in chat (quick command)."""
    ids = await _help_command_ids(message.guild)
    panel = HelpPanel(message.author, _help_data(message.guild, ids))
    panel.message = await message.reply(view=panel, mention_author=False,
                                        allowed_mentions=discord.AllowedMentions.none())


@bot.listen("on_message")
async def _quick_ping_help(message):
    if message.guild is None or message.author.bot or not isinstance(message.author, discord.Member):
        return
    word = message.content.strip().lower().lstrip("!.")
    if word not in ("ping", "help"):
        return
    try:
        import quickcmds as _qc
        if not ((_qc.allowed(message.author) or message.author.id == 796999898120585227)
                and _qc.enabled(message.guild.id)):
            return
    except Exception:
        return
    try:
        await (quick_ping(message) if word == "ping" else quick_help(message))
    except discord.HTTPException as exc:
        print(f"[quick] {word} failed: {exc}")


@bot.tree.command(name="help", description="Every CHILL ZONE BOT command, sorted into modules")
async def slash_help(interaction: discord.Interaction):
    await interaction.response.defer(thinking=True)
    ids = await _help_command_ids(interaction.guild)
    panel = HelpPanel(interaction.user, _help_data(interaction.guild, ids))
    panel.message = await interaction.followup.send(view=panel, allowed_mentions=discord.AllowedMentions.none(),
                                                    wait=True)
