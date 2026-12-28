"""Start CHILL ZONE BOT on a server (Railway / any Linux host) without Jupyter.

Code lives next to this file. Settings and data live in DATA_DIR (a Railway Volume, e.g. /data),
so they survive every redeploy. The first time, your current data files (json, db, media)
are copied into DATA_DIR. After that the files in DATA_DIR are used and never overwritten.
The token comes ONLY from the DISCORD_BOT_TOKEN variable (Railway -> Variables), never from a file.
"""
import asyncio
import logging
import os
import runpy
import shutil
import sys

APP = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("DATA_DIR") or APP
SKIP = {".py", ".ipynb", ".md", ".txt.bak"}
SKIP_NAMES = {"run.py", "Dockerfile", "requirements.txt", ".railwayignore", ".dockerignore", "railway.json",
              ".env", ".cache", "errors.log"}
SKIP_DIRS = {"__pycache__", ".ipynb_checkpoints", "packages_old_310", "ffmpeg-8.1.2-essentials_build", ".git"}


def seed_data():
    """Copy data files from the code folder into DATA_DIR, only the ones that aren't there yet."""
    if os.path.abspath(DATA) == APP:
        return
    os.makedirs(DATA, exist_ok=True)
    copied = 0
    for root, dirs, files in os.walk(APP):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        rel = os.path.relpath(root, APP)
        for name in files:
            if name in SKIP_NAMES or os.path.splitext(name)[1] in SKIP:
                continue
            dst = os.path.join(DATA, rel, name)
            if not os.path.exists(dst):
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(os.path.join(root, name), dst)
                copied += 1
    print(f"[run] data folder: {DATA}  ·  {copied} new file(s) copied in")


def load_env_file():
    """Panel hosts without a Variables page: read DISCORD_BOT_TOKEN (and others) from a private .env file
    next to run.py. Never commit that file."""
    path = os.path.join(APP, ".env")
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


async def main():
    token = os.environ.get("DISCORD_BOT_TOKEN", "").strip()
    if not token:
        sys.exit("DISCORD_BOT_TOKEN is not set: add it in your host's Variables, or put DISCORD_BOT_TOKEN=... "
                 "in a .env file next to run.py.")
    ns = runpy.run_path(os.path.join(APP, "bot.py"), run_name="chill_zone_bot")
    bot = ns["bot"]
    print("[run] local global commands:", len(bot.tree.get_commands()))
    async with bot:
        await bot.start(token)


def write_cookies():
    """YouTube blocks cloud servers ('Sign in to confirm you're not a bot'). Cookies of a SPARE Google account,
    pasted into the YOUTUBE_COOKIES variable on Railway, are written to youtube_cookies.txt for yt-dlp."""
    text = os.environ.get("YOUTUBE_COOKIES", "").strip()
    if not text:
        return
    marker = os.path.join(DATA, ".cookies_from_dm")
    if os.path.exists(marker):
        # Newer cookies were sent to the bot by DM. Keep them unless the Railway variable changed since.
        import hashlib
        with open(marker) as f:
            if f.read().strip() == hashlib.sha256(text.encode()).hexdigest():
                print("[run] using the YouTube cookies sent by DM")
                return
        os.remove(marker)
    if not text.startswith("#"):
        text = "# Netscape HTTP Cookie File\n" + text
    with open(os.path.join(DATA, "youtube_cookies.txt"), "w", encoding="utf-8") as f:
        f.write(text.replace("\r\n", "\n") + "\n")
    print("[run] YouTube cookies loaded from YOUTUBE_COOKIES")


if __name__ == "__main__":
    load_env_file()
    seed_data()
    write_cookies()
    sys.path.insert(0, APP)
    os.chdir(DATA)
    import discord
    discord.utils.setup_logging(level=logging.INFO, root=False)
    try:                                           # voice check: Discord needs DAVE end-to-end encryption
        import davey
        print(f"[voice] discord.py {discord.__version__} · davey {getattr(davey, '__version__', '?')} · "
              f"opus loaded: {discord.opus.is_loaded()}")
    except Exception as exc:
        print(f"[voice] davey NOT available: {type(exc).__name__}: {exc}")
    try:
        loaded = discord.opus._load_default()
        print(f"[voice] opus library loaded at start: {loaded}")
    except Exception as exc:
        print(f"[voice] opus FAILED to load: {type(exc).__name__}: {exc}")
    if os.environ.get("VOICE_DEBUG", "0") == "1":       # set VOICE_DEBUG=1 on the host for detailed voice logs
        for name in ("discord.voice_state", "discord.voice_client", "discord.player", "discord.gateway"):
            logging.getLogger(name).setLevel(logging.DEBUG)
    try:
        import nacl
        print(f"[voice] PyNaCl {nacl.__version__}")
    except Exception as exc:
        print(f"[voice] PyNaCl NOT available: {exc}")
    import uptime
    uptime.install_early()
    try:
        asyncio.run(main())
    except (SystemExit, KeyboardInterrupt):
        raise
    except BaseException as exc:
        uptime.record_error(f"{type(exc).__name__}: {exc}")
        raise
