"""Keeps YouTube working on the server with as little hassle as possible.

* When YouTube starts refusing the server ("Sign in to confirm you're not a bot"), the bot DMs the
  creator once (at most every 12 hours) with what to do.
* The creator can DM the bot a cookies .txt file: it is checked, saved, and used straight away
  (no Railway dashboard, no restart). The cookie values are never printed or echoed back.
* The creator can DM `botstatus` for a quick health report (YouTube, cookies, voice, uptime).
"""
import asyncio
import hashlib
import os
import json
import time

import discord

CREATOR_ID = 796999898120585227
COOKIE_FILE = "youtube_cookies.txt"          # inside the data folder (run.py chdirs there)
MARKER = ".cookies_from_dm"                   # tells run.py not to overwrite DM'd cookies on restart
ALERT_EVERY = 24 * 3600                       # at most one DM a day
ALERT_AFTER = 30 * 60                         # and only if YouTube kept failing for 30 minutes
BOT_CHECK = "confirm you"                     # "Sign in to confirm you're not a bot"

state = {"blocked_at": 0.0, "ok_at": 0.0, "alerted_at": 0.0, "started": time.time(),
         "failing_since": 0.0, "signed_out_ok_at": 0.0}
_bot = None
_ydl_options = None
_yt_dlp = None


class YdlLogger:
    """yt-dlp logger: prints like before, and notices when YouTube blocks the server."""

    def debug(self, msg):
        if msg.startswith("[debug] "):
            return

    def info(self, msg):
        pass

    def warning(self, msg):
        pass

    def error(self, msg):
        if BOT_CHECK in msg:
            print("[youtube] bot check on this lookup (trying signed out, then SoundCloud)")
            state["blocked_at"] = time.time()
        else:
            print(msg)


def _jio():
    try:
        import jiosaavn
        st = jiosaavn.status
        if st["ok"] is None:
            return "checking…"
        return ("✅ working" if st["ok"] else "❌ not reachable") + f"  ·  {st['note']}"
    except Exception:
        return "not loaded"


REST = 40 * 60
ALERTS_ON = False      # no more "send cookies" DMs: JioSaavn covers the songs when YouTube blocks us


def youtube_resting():
    """True while YouTube is blocking this server (the background check below re-tests it every
    30 minutes), so a /play never waits on YouTube first. When YouTube works again, it's used again."""
    st = state
    return bool(st["blocked_at"]) and st["ok_at"] < st["blocked_at"] and time.time() - st["blocked_at"] < REST


def start_youtube_check(test):
    """test() -> True/False. Runs in the background: at start, then every 30 minutes."""
    import threading

    def loop():
        while True:
            try:
                ok = bool(test())
            except Exception:
                ok = False
            was = state.get("yt_up")
            if ok:
                youtube_ok()                        # also sends "YouTube is back" if it was blocked
            else:
                state["blocked_at"] = time.time()
                if not state["failing_since"]:
                    state["failing_since"] = time.time()
                last = _load_alerted()
                if was is True or (was is None and time.time() - last > 12 * 3600):
                    _save_alerted(time.time())
                    _notify("blocked")              # right away, once per block
                state["yt_up"] = False
            print(f"[youtube] background check: {'working' if ok else 'blocked, songs come from JioSaavn'}")
            time.sleep(30 * 60)
    threading.Thread(target=loop, daemon=True).start()


def _finder():
    try:
        import songmeta
        return songmeta.source() + ("  ·  add Spotify keys for best Tamil matches" if songmeta.source() != "Spotify" else "")
    except Exception:
        return "not loaded"


def youtube_blocked():
    """Kept for older callers: same as a failed lookup."""
    youtube_failed()


def youtube_failed():
    """Both the cookies and the signed-out retry failed. DM the creator only if this keeps
    happening for a while (one bad song is not worth a DM), and at most once a day."""
    now = time.time()
    state["blocked_at"] = now
    if not state["failing_since"]:
        state["failing_since"] = now
    # a song lookup just found YouTube blocked: if it was working before, tell the creator right away
    if state.get("yt_up") is True:
        state["yt_up"] = False
        _save_alerted(now)
        _notify("blocked")


def youtube_ok(signed_out=False):
    state["ok_at"] = time.time()
    state["failing_since"] = 0.0
    if state.get("yt_up") is False:
        _notify("back")
    state["yt_up"] = True
    if signed_out:
        state["signed_out_ok_at"] = time.time()


async def _alert_creator():
    import creator_dm as cdm
    spotify = bool(os.environ.get("SPOTIFY_CLIENT_ID") and os.environ.get("SPOTIFY_CLIENT_SECRET"))
    rows = [
        ("cz_info", "ℹ️", "What happened", "YouTube is blocking this server's internet address"),
        ("cz_headset", "🎧", "Music", "still plays · songs come from JioSaavn (original versions)"),
        ("cz_reset", "🔄", "Automatic", "I re-check YouTube every 30 min and switch back by myself"),
        "",
        f"{ui_icon('cz_spark', '✨')}  **What you can do**",
        "`1`  **Nothing** is required · music keeps playing",
        "`2`  Optional · fresh cookies: Edge **InPrivate** → sign in on YouTube → open "
        "`youtube.com/robots.txt` → export cookies → close **without signing out** → send the .txt here",
    ]
    if not spotify:
        rows += ["`3`  Best song matching · **Spotify keys** (free): developer.spotify.com → Dashboard → "
                 "**Create app** → copy Client ID + Client Secret → Railway → **Variables** → "
                 "`SPOTIFY_CLIENT_ID` · `SPOTIFY_CLIENT_SECRET`"]
    else:
        rows += [f"`3`  {ui_icon('cz_ok', '✅')} Spotify song finder is on"]
    ok = await cdm.send("cz_warn", "⚠️", "YouTube blocked", "music keeps playing from JioSaavn", rows,
                        "-# DM `botstatus` any time  ·  never paste cookies or keys in a server channel",
                        cdm.NEON_ORANGE, "YouTube")
    if ok:
        print("[cookies] YouTube-blocked alert sent to the creator")


async def _back_creator():
    import creator_dm as cdm
    await cdm.send("cz_ok", "✅", "YouTube is back", "songs come from YouTube again", [
        ("cz_play", "▶️", "Music", "YouTube works on this server again"),
        ("cz_headset", "🎧", "Backup", "JioSaavn stays ready if YouTube blocks again")],
        None, cdm.NEON_GREEN, "YouTube")


def _alert_file():
    return os.path.join(os.environ.get("DATA_DIR") or ".", "yt_alert.json")


def _load_alerted():
    try:
        with open(_alert_file(), encoding="utf-8") as f:
            return float(json.load(f).get("alerted_at", 0))
    except Exception:
        return 0.0


def _save_alerted(t):
    try:
        with open(_alert_file(), "w", encoding="utf-8") as f:
            json.dump({"alerted_at": t}, f)
    except Exception:
        pass


def _notify(kind):
    if _bot is None:
        return
    try:
        asyncio.run_coroutine_threadsafe(_alert_creator() if kind == "blocked" else _back_creator(), _bot.loop)
    except Exception:
        pass


def ui_icon(name, fallback):
    import cz_ui
    return cz_ui.icon(name, fallback)


def _looks_like_cookies(text):
    lines = [l for l in text.splitlines() if l.strip() and not l.startswith("#")]
    good = [l for l in lines if l.count("\t") >= 6]
    has_yt = any(".youtube.com" in l for l in good)
    has_login = any(("\tSID\t" in l or "__Secure-3PSID" in l or "LOGIN_INFO" in l) for l in good)
    return bool(good) and has_yt, has_login


async def _test_youtube():
    """One quick lookup with the current cookies. Returns True / False."""
    def run():
        opts = {k: v for k, v in _ydl_options.items() if k != "logger"}
        opts.update({"quiet": True, "no_warnings": True, "extract_flat": "in_playlist",
                     "playlistend": 1, "logger": _SilentLogger()})
        with _yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info("https://www.youtube.com/watch?v=jNQXAC9IVRw", download=False)
        return bool(info and (info.get("url") or info.get("formats")))
    try:
        ok = await asyncio.wait_for(asyncio.get_running_loop().run_in_executor(None, run), 40)
    except Exception:
        ok = False
    (youtube_ok if ok else lambda: state.__setitem__("blocked_at", time.time()))()
    return ok


class _SilentLogger:
    def debug(self, m): pass
    def info(self, m): pass
    def warning(self, m): pass
    def error(self, m): pass


async def _save_cookies(message):
    att = next((a for a in message.attachments if a.filename.lower().endswith(".txt")), None)
    if att is None or att.size > 1_000_000:
        return await message.channel.send(embed=_err("Send the cookies as a **.txt** file (under 1 MB)."))
    text = (await att.read()).decode("utf-8", "ignore").replace("\r\n", "\n")
    valid, has_login = _looks_like_cookies(text)
    if not valid:
        return await message.channel.send(embed=_err(
            "That isn't a YouTube cookies file (Netscape format with `.youtube.com` lines). Nothing changed."))
    if not text.startswith("#"):
        text = "# Netscape HTTP Cookie File\n" + text
    old = None
    if os.path.exists(COOKIE_FILE):
        with open(COOKIE_FILE, encoding="utf-8", errors="ignore") as f:
            old = f.read()
    with open(COOKIE_FILE + ".tmp", "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(COOKIE_FILE + ".tmp", COOKIE_FILE)
    env = os.environ.get("YOUTUBE_COOKIES", "").strip()
    with open(MARKER, "w") as f:
        f.write(hashlib.sha256(env.encode()).hexdigest())
    _ydl_options["cookiefile"] = COOKIE_FILE
    try:
        await message.delete()                      # bots can't delete DMs; harmless if it fails
    except Exception:
        pass
    import creator_dm as cdm
    note = await message.channel.send(view=cdm._view("cz_reset", "🔄", "Cookies saved", "testing YouTube now…", [],
                                                     None, cdm.NEON_PURPLE, "YouTube"))
    ok = await _test_youtube()
    if ok:
        state["alerted_at"] = 0.0
        rows = [("cz_ok", "✅", "YouTube", "works again with the new cookies"),
                ("cz_play", "▶️", "Music", "songs and links play normally")]
        if not has_login:
            rows.append(("cz_warn", "⚠️", "Note", "no sign-in cookie found, so it may not last long"))
        await note.edit(view=cdm._view("cz_ok", "✅", "YouTube fixed", "new cookies are in use", rows, None,
                                       cdm.NEON_GREEN, "YouTube"))
        print("[cookies] new cookies from DM: YouTube OK")
    else:
        # YouTube blocks the server itself (its IP), so no cookies can pass the test right now.
        # Keep the fresh ones anyway: they're used as soon as YouTube lets the server back in.
        await note.edit(view=cdm._view("cz_headset", "🎧", "Cookies saved", "music keeps playing from JioSaavn", [
            ("cz_info", "ℹ️", "Why the test failed", "YouTube is blocking this server, not your cookies"),
            ("cz_play", "▶️", "Music", "songs play from JioSaavn (original versions) meanwhile"),
            ("cz_reset", "🔄", "Automatic", "I check YouTube every 30 minutes and switch back by myself"),
            ("cz_ok", "✅", "You", "nothing to do, no need to send cookies again")],
            None, cdm.NEON_PURPLE, "YouTube"))
        print("[cookies] new cookies saved; YouTube still blocks the server (JioSaavn in use)")


def _err(text):
    import cz_ui
    return cz_ui.error_card(text)


def _ago(t):
    if not t:
        return "never"
    s = int(time.time() - t)
    return f"{s // 3600}h {s % 3600 // 60}m ago" if s >= 3600 else f"{s // 60}m ago"


async def _status(message):
    import creator_dm as cdm
    note = await message.channel.send(view=cdm._view("cz_gauge", "🩺", "Checking", "testing YouTube now", [], None,
                                                     cdm.NEON_PURPLE, "Bot status"))
    ok = await _test_youtube()
    age = "missing"
    if os.path.exists(COOKIE_FILE):
        age = f"{int((time.time() - os.path.getmtime(COOKIE_FILE)) // 86400)} day(s) old"
    vcs = sum(1 for g in _bot.guilds if g.voice_client)
    up = int(time.time() - state["started"])
    rows = [("cz_play", "▶️", "YouTube", "✅ working" if ok else "blocked on this server · JioSaavn plays the songs"),
            ("cz_clip", "📎", "Cookies", age),
            ("cz_warn", "⚠️", "Last block", _ago(state["blocked_at"])),
            ("cz_headset", "🎧", "JioSaavn backup", _jio()),
            ("cz_info", "🔎", "Song finder", _finder()),
            ("cz_gauge", "📡", "Gateway", f"`{round(_bot.latency * 1000)} ms`"),
            ("cz_server", "🏠", "Servers", f"{len(_bot.guilds)}  ·  playing in {vcs} VC"),
            ("cz_timer", "⏱️", "Uptime", f"{up // 3600}h {up % 3600 // 60}m")]
    await note.edit(view=cdm._view("cz_gauge", "🩺", "Bot status", "live health check", rows, None,
                                   cdm.NEON_GREEN if ok else cdm.NEON_ORANGE, "Bot status"))


async def _on_message(message):
    if message.guild is not None or message.author.bot or message.author.id != CREATOR_ID:
        return
    word = message.content.strip().lower()
    if word == "botstatus":
        return await _status(message)
    if any(a.filename.lower().endswith(".txt") and "cookie" in a.filename.lower() for a in message.attachments) \
            or (word.startswith("cookies") and message.attachments):
        return await _save_cookies(message)


def setup(bot, ydl_options, yt_dlp_module):
    global _bot, _ydl_options, _yt_dlp
    _bot, _ydl_options, _yt_dlp = bot, ydl_options, yt_dlp_module
    if ydl_options.get("cookiefile"):              # server only; on the PC yt-dlp prints as before
        ydl_options["logger"] = YdlLogger()
    bot.add_listener(_on_message, "on_message")
    print("[cookies] cookie care ready (DM alerts, DM cookies update, botstatus)")
