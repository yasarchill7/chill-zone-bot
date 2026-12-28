"""Tells the creator by DM when the bot comes back after a crash or restart, and why.

    ♻️ Restarted  ·  reason: new version deployed (host restart)
    💥 Crashed    ·  reason: RuntimeError: …  ·  down for 42 s
    📶 Connection lost for 3 min, back now

How it knows: a small file in the data folder. While running, the bot writes a heartbeat every
minute. A clean stop (host restart/deploy, data restore) writes the reason first. If the bot comes
back and the file still says "running", it crashed or was killed, and the last error is reported.
Never writes tokens or secrets: error text is cleaned before it is saved.
"""
import asyncio
import json
import os
import re
import signal
import sys
import time
import traceback

import discord

CREATOR_ID = 796999898120585227
FILE = ".lifecycle.json"
_bot = None
_state = {"down_at": None, "alerted_boot": False}

_SECRET = re.compile(r"[A-Za-z0-9_\-]{23,28}\.[A-Za-z0-9_\-]{6,7}\.[A-Za-z0-9_\-]{27,40}"   # bot tokens
                     r"|(?i:(token|password|secret|cookie|authorization)\S*\s*[=:]\s*)\S+")


def _clean(text):
    return _SECRET.sub("[hidden]", str(text))[-900:]


def _read():
    try:
        with open(FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _write(**fields):
    data = _read()
    data.update(fields)
    try:
        with open(FILE + ".tmp", "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(FILE + ".tmp", FILE)
    except OSError:
        pass


def mark_stop(reason):
    """Call right before the bot stops on purpose."""
    _write(state="stopped", reason=reason, stopped_at=time.time())


def record_error(text):
    _write(last_error=_clean(text), error_at=time.time())


# ---- catch the reasons ------------------------------------------------------------------------
def _on_sigterm(signum, frame):
    mark_stop("The host restarted the bot (new version deployed, or a restart from Railway)")
    raise SystemExit(0)


def _excepthook(exc_type, exc, tb):
    record_error("".join(traceback.format_exception_only(exc_type, exc)).strip())
    sys.__excepthook__(exc_type, exc, tb)


def install_early():
    """From run.py, before the bot starts."""
    try:
        signal.signal(signal.SIGTERM, _on_sigterm)
    except (ValueError, OSError, AttributeError):
        pass                                    # not on the main thread / Windows
    sys.excepthook = _excepthook


def _fmt_secs(s):
    s = int(max(0, s))
    if s < 90:
        return f"{s} s"
    if s < 5400:
        return f"{s // 60} min"
    return f"{s // 3600} h {s % 3600 // 60} min"


async def _dm(title, lines, color):
    try:
        user = _bot.get_user(CREATOR_ID) or await _bot.fetch_user(CREATOR_ID)
        e = discord.Embed(title=title, description="\n".join(lines), color=color)
        e.set_footer(text="CHILL ZONE  •  Uptime alerts")
        e.timestamp = discord.utils.utcnow()
        await user.send(embed=e)
    except Exception as exc:
        print(f"[uptime] could not DM the creator: {type(exc).__name__}")


async def _boot_report():
    prev = _read()
    now = time.time()
    last_beat = prev.get("last_beat")
    state = prev.get("state")
    servers = len(_bot.guilds)
    common = [f"🟢 Online again  ·  **{servers}** servers  ·  ping `{round(_bot.latency * 1000)} ms`"]
    if not prev:
        lines = ["First start with uptime alerts on. From now on I'll DM you after every crash or restart."] + common
        await _dm("✅ Uptime alerts are on", lines, 0x3BA55D)
    elif state == "stopped":
        down = now - (prev.get("stopped_at") or now)
        lines = [f"**Reason:** {prev.get('reason') or 'stopped on purpose'}", f"**Down for:** {_fmt_secs(down)}"] + common
        await _dm("♻️ Bot restarted", lines, 0x5865F2)
    else:
        down = now - (last_beat or now)
        err = prev.get("last_error")
        recent = err and prev.get("error_at") and (last_beat is None or prev["error_at"] >= last_beat - 120)
        if recent:
            reason = f"It crashed with this error:\n```{err[-700:]}```"
        else:
            reason = ("It stopped without an error message. Usually the host killed it: out of memory, "
                      "or a problem on Railway's side.")
        lines = [f"**Reason:** {reason}", f"**Down for:** about {_fmt_secs(down)}"] + common
        lines.append("-# If this keeps happening, check Railway → chill-zone-bot → Logs, or tell Claude.")
        await _dm("💥 Bot crashed and came back", lines, 0xED4245)
    _write(state="running", started_at=now, last_beat=now, reason=None)


async def _heartbeat():
    while not _bot.is_closed():
        _write(state="running", last_beat=time.time())
        await asyncio.sleep(60)


async def on_ready():
    if not _state["alerted_boot"]:
        _state["alerted_boot"] = True
        await _boot_report()
        _bot.loop.create_task(_heartbeat())
        loop = asyncio.get_running_loop()
        old = loop.get_exception_handler()

        def handler(lp, ctx):
            exc = ctx.get("exception")
            if exc is not None and not isinstance(exc, (asyncio.CancelledError, discord.HTTPException)):
                record_error(f"{type(exc).__name__}: {exc}")
            if old is not None:
                old(lp, ctx)
            else:
                lp.default_exception_handler(ctx)
        loop.set_exception_handler(handler)
        return
    if _state["down_at"]:                      # reconnected after a long drop
        gone = time.time() - _state["down_at"]
        _state["down_at"] = None
        if gone >= 120:
            await _dm("📶 Connection to Discord was lost", [
                f"Back now after **{_fmt_secs(gone)}**.",
                "-# Usually a Discord or network hiccup; nothing to do unless it keeps happening."], 0xF5A524)


async def on_disconnect():
    if _state["down_at"] is None:
        _state["down_at"] = time.time()


async def on_resumed():
    await on_ready()


def setup(bot):
    global _bot
    if getattr(bot, "_chill_uptime", False):
        return
    bot._chill_uptime = True
    _bot = bot
    bot.add_listener(on_ready, "on_ready")
    bot.add_listener(on_disconnect, "on_disconnect")
    bot.add_listener(on_resumed, "on_resumed")
    print("📟 Uptime alerts ready (DM on crash / restart).")
