"""
CHILL ZONE moderation module (v2).

bot.py loads it with:
    import moderation
    moderation.setup_moderation(bot, AUDIT_CHANNEL_ID, GUILD_ID)

Everything is grouped so the bot stays far below Discord's 100 global command
limit. Each line below is ONE command (a group or a single command):

  /warn         add · list · remove · clear
  /ban          user · temp · soft · remove (unban)
  /kick  /timeout  /untimeout
  /mute /unmute /deafen /undeafen     member · role · all   (voice server-mute/deafen)
  /purge        all · user · bots · links · embeds · attachments · contains · after · before · between
  /lock  /slowmode  /hide             one command each, with an on/off style choice
  /case         view · history
  /note         add · list · remove
  /nickname     set · reset
  /role         add · remove · list
  /voice        move · disconnect · lock · unlock
  /quarantine  /unquarantine
  /automod      setup (panel) · toggle · status · antispam · antilink · antiinvite · antimention · anticaps
                badwords · duplicate · emoji · attachments · zalgo · massjoin · action
  /whitelist  /blacklist                      (what AutoMod ignores / blocks)
  /warnrules    one panel: rules list + Edit + Reset
  /mod          setup (panel) · logchannel · staffrole · adminrole · appealchannel
                dm · enable · disable · reset
  /modstats  /appeal  /userinfo

Data lives in moderation.db (next to this file): cases, notes, jailed members and
per-server settings. Existing cases from v1 are kept as they are.
"""

import asyncio
import json
import os
import re
import sqlite3
import threading
import time
import types
import unicodedata
from collections import defaultdict, deque
from datetime import timedelta
from pathlib import Path
from typing import Literal, Optional, Union

import discord
from discord import app_commands

DB_PATH = (Path(os.environ["DATA_DIR"]) / "moderation.db") if os.environ.get("DATA_DIR") else Path(__file__).with_name("moderation.db")

# ---- Defaults (every server can change these with /warnrules and /mod) --------
DEFAULT_WARN_EXPIRY_DAYS = 30
DEFAULT_WARN_RULES = {           # active-warning count -> [action, seconds]
    "3": ["timeout", 60 * 60],          # 3 warnings -> 1 hour timeout
    "5": ["timeout", 24 * 60 * 60],     # 5 warnings -> 1 day timeout
    "7": ["kick", 0],                   # 7 warnings -> kick
}
DEFAULT_AUTOMOD = {
    "enabled": False,
    "antispam": {"on": False, "messages": 6, "seconds": 5},
    "antilink": {"on": False},
    "antiinvite": {"on": False},
    "antimention": {"on": False, "limit": 5},
    "anticaps": {"on": False, "percent": 70},
    "badwords": {"on": False},
    "duplicate": {"on": False, "count": 3},
    "emoji": {"on": False, "limit": 8},
    "attachments": {"on": False, "blocked": [".exe", ".bat", ".cmd", ".scr", ".msi", ".vbs", ".ps1"]},
    "zalgo": {"on": False},
    "massjoin": {"on": False, "joins": 8, "seconds": 20},
    "scam": {"on": True},             # phishing, fake Nitro, IP grabbers, token stealers
    "everyone": {"on": False},        # @everyone / @here from members who can't ping
    "charspam": {"on": False, "limit": 15},
    "allowed_domains": [],            # websites Anti Link lets through
    "action": "delete",               # delete | warn | timeout | kick
    "timeout_minutes": 10,
    "words": [],
    "domains": [],
    "whitelist_roles": [],
    "whitelist_channels": [],
    "whitelist_users": [],            # members AutoMod ignores (set in /automod setup)
}
DEFAULT_SETTINGS = {
    "enabled": True,
    "log_channel": None,
    "staff_role": None,
    "admin_role": None,
    "jail_channel": None,
    "quarantine_role": None,
    "jail_role": None,
    "appeal_channel": None,
    "dm": True,
    "appeal_button": True,          # DM an "Appeal" button with bans, timeouts and warnings
    "warn_expiry_days": DEFAULT_WARN_EXPIRY_DAYS,
    "warn_rules": DEFAULT_WARN_RULES,
    "automod": DEFAULT_AUTOMOD,
}

MAX_KICKS_BANS = 5             # per moderator ...
RATE_WINDOW = 60               # ... per this many seconds (server owner exempt)
MAX_TIMEOUT = 28 * 24 * 3600   # Discord's limit
MAX_TEMPBAN = 365 * 24 * 3600
PURGE_SCAN = 500               # messages looked at when filtering (/purge user, links ...)

# Roles with these permissions can only be handed out by the server owner (via /role),
# so a moderator can't use the bot to make someone an admin.
DANGEROUS_PERMS = (
    "administrator", "manage_guild", "manage_roles", "manage_channels",
    "ban_members", "kick_members", "manage_webhooks",
)
# Permissions a configured staff role (/mod staffrole) is treated as having.
STAFF_PERMS = {
    "moderate_members", "manage_messages", "mute_members", "deafen_members",
    "move_members", "kick_members", "manage_nicknames",
}

COLORS = {
    "warn": discord.Color.orange(), "timeout": discord.Color.gold(),
    "untimeout": discord.Color.green(), "kick": discord.Color.dark_orange(),
    "ban": discord.Color.dark_red(), "tempban": discord.Color.dark_red(),
    "softban": discord.Color.dark_red(), "unban": discord.Color.green(),
    "mute": discord.Color.gold(), "unmute": discord.Color.green(),
    "jail": discord.Color.dark_red(), "unjail": discord.Color.green(),
    "quarantine": discord.Color.dark_red(), "unquarantine": discord.Color.green(),
    "note": discord.Color.blurple(), "automod": discord.Color.orange(),
    "temprole": discord.Color.blurple(), "untemprole": discord.Color.green(),
}
EMOJI = {
    "warn": "⚠️", "timeout": "⏳", "untimeout": "✅", "kick": "👢",
    "ban": "🔨", "tempban": "⏱️🔨", "softban": "🧹🔨", "unban": "🕊️",
    "mute": "🔇", "unmute": "🔊", "jail": "⛓️", "unjail": "🔓", "automod": "🤖",
    "quarantine": "☣️", "unquarantine": "✅", "temprole": "⏳", "untemprole": "🕊️",
}

COMMANDS_TEXT = (
    "**🛡️ MODERATION COMMANDS**\n"
    "`/warn add` · `list` · `remove` · `clear` — Warnings (auto punishments)\n"
    "`/ban user` · `temp` · `soft` · `/unban` — Ban, tempban, softban, unban\n"
    "`/kick` · `/timeout` · `/untimeout` — Member actions\n"
    "`/mute` · `/unmute` · `/deafen` · `/undeafen` → one member, a role or a whole VC\n"
    "`/purge all` · `user` · `bots` · `links` · `embeds` · `attachments` · `contains` · `after` · `before` · `between`\n"
    "`/lock` · `/slowmode` · `/hide` — Channel controls (on/off inside)\n"
    "`/case view` · `history` — Cases & mod logs\n"
    "`/note add` · `list` · `remove` — Private mod notes\n"
    "`/nickname set` · `reset` · `tag`  •  `/role add` · `remove` · `temp` · `list`\n"
    "Right-click: **Report message** · **Warn member** · **User info**\n"
    "`/vc lock` · `unlock` · `move` · `drag` · `disconnect`\n"
    "`/quarantine` · `/unquarantine`\n"

    "`/automod toggle` · `status` · `antispam` · `antilink` · ... — Auto moderation\n"
    "`/whitelist` — one whitelist for security + AutoMod  •  `/blacklist` — blocked words\n"
    "`/warnrules` — Auto-punishments  •  `/mod setup` — Settings\n"
    "`/modstats` · `/appeal` · `/userinfo`"
)


# ---- Storage ----------------------------------------------------------------
class Store:
    def __init__(self, path):
        self.lock = threading.Lock()
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        with self.lock:
            self.db.execute(
                """CREATE TABLE IF NOT EXISTS cases (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    guild_id INTEGER NOT NULL,
                    case_no INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    mod_id INTEGER NOT NULL,
                    action TEXT NOT NULL,
                    reason TEXT,
                    created_at REAL NOT NULL,
                    expires_at REAL,
                    active INTEGER NOT NULL DEFAULT 1
                )"""
            )
            self.db.execute("CREATE INDEX IF NOT EXISTS idx_cases_user ON cases (guild_id, user_id)")
            self.db.execute(
                """CREATE TABLE IF NOT EXISTS notes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    guild_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    mod_id INTEGER NOT NULL,
                    text TEXT NOT NULL,
                    created_at REAL NOT NULL
                )"""
            )
            self.db.execute(
                """CREATE TABLE IF NOT EXISTS jailed (
                    guild_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    roles TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    PRIMARY KEY (guild_id, user_id)
                )"""
            )
            self.db.execute(
                """CREATE TABLE IF NOT EXISTS quarantined (
                    guild_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    roles TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    PRIMARY KEY (guild_id, user_id)
                )"""
            )
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS settings (guild_id INTEGER PRIMARY KEY, data TEXT NOT NULL)"
            )
            self.db.commit()

    def _q(self, sql, args=(), one=False, write=False):
        with self.lock:
            cur = self.db.execute(sql, args)
            if write:
                self.db.commit()
                return cur
            rows = cur.fetchall()
        rows = [dict(r) for r in rows]
        return (rows[0] if rows else None) if one else rows

    # -- cases
    def add(self, guild_id, user_id, mod_id, action, reason, expires_at=None):
        with self.lock:
            case_no = self.db.execute(
                "SELECT COALESCE(MAX(case_no), 0) + 1 FROM cases WHERE guild_id = ?", (guild_id,)
            ).fetchone()[0]
            self.db.execute(
                "INSERT INTO cases (guild_id, case_no, user_id, mod_id, action, reason,"
                " created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (guild_id, case_no, user_id, mod_id, action, reason, time.time(), expires_at),
            )
            self.db.commit()
            return case_no

    def active_warns(self, guild_id, user_id, expiry_days):
        cutoff = time.time() - expiry_days * 86400
        return self._q(
            "SELECT * FROM cases WHERE guild_id = ? AND user_id = ? AND action = 'warn'"
            " AND active = 1 AND created_at >= ? ORDER BY case_no",
            (guild_id, user_id, cutoff),
        )

    def history(self, guild_id, user_id, limit=10):
        return self._q(
            "SELECT * FROM cases WHERE guild_id = ? AND user_id = ? ORDER BY case_no DESC LIMIT ?",
            (guild_id, user_id, limit),
        )

    def get(self, guild_id, case_no):
        return self._q("SELECT * FROM cases WHERE guild_id = ? AND case_no = ?", (guild_id, case_no), one=True)

    def set_reason(self, guild_id, case_no, reason):
        return self._q("UPDATE cases SET reason = ? WHERE guild_id = ? AND case_no = ?",
                       (reason, guild_id, case_no), write=True).rowcount > 0

    def deactivate(self, guild_id, case_no):
        return self._q("UPDATE cases SET active = 0 WHERE guild_id = ? AND case_no = ? AND active = 1",
                       (guild_id, case_no), write=True).rowcount > 0

    def clear_warns(self, guild_id, user_id):
        return self._q("UPDATE cases SET active = 0 WHERE guild_id = ? AND user_id = ?"
                       " AND action = 'warn' AND active = 1", (guild_id, user_id), write=True).rowcount

    def close_timed(self, guild_id, user_id, action):
        self._q("UPDATE cases SET active = 0 WHERE guild_id = ? AND user_id = ? AND action = ?"
                " AND active = 1 AND expires_at IS NOT NULL", (guild_id, user_id, action), write=True)

    def pop_due(self, now):
        """Timed tempbans, jails and quarantines whose time is up (marked closed)."""
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM cases WHERE action IN ('tempban', 'jail', 'quarantine', 'temprole') AND active = 1"
                " AND expires_at IS NOT NULL AND expires_at <= ?", (now,),
            ).fetchall()
            due = [dict(r) for r in rows]
            for r in due:
                self.db.execute("UPDATE cases SET active = 0 WHERE id = ?", (r["id"],))
            self.db.commit()
        return due

    def mod_counts(self, guild_id, since, mod_id=None):
        sql = "SELECT mod_id, action, COUNT(*) AS n FROM cases WHERE guild_id = ? AND created_at >= ?"
        args = [guild_id, since]
        if mod_id:
            sql += " AND mod_id = ?"
            args.append(mod_id)
        return self._q(sql + " GROUP BY mod_id, action", tuple(args))

    # -- notes
    def add_note(self, guild_id, user_id, mod_id, text):
        cur = self._q("INSERT INTO notes (guild_id, user_id, mod_id, text, created_at) VALUES (?, ?, ?, ?, ?)",
                      (guild_id, user_id, mod_id, text, time.time()), write=True)
        return cur.lastrowid

    def notes(self, guild_id, user_id):
        return self._q("SELECT * FROM notes WHERE guild_id = ? AND user_id = ? ORDER BY id DESC LIMIT 15",
                       (guild_id, user_id))

    def del_note(self, guild_id, note_id):
        return self._q("DELETE FROM notes WHERE guild_id = ? AND id = ?", (guild_id, note_id),
                       write=True).rowcount > 0

    # -- jail / quarantine (kind is "jailed" or "quarantined": the table name)
    def save_locked(self, kind, guild_id, user_id, role_ids):
        assert kind in ("jailed", "quarantined")
        self._q(f"INSERT OR REPLACE INTO {kind} (guild_id, user_id, roles, created_at) VALUES (?, ?, ?, ?)",
                (guild_id, user_id, json.dumps(role_ids), time.time()), write=True)

    def pop_locked(self, kind, guild_id, user_id):
        assert kind in ("jailed", "quarantined")
        row = self._q(f"SELECT * FROM {kind} WHERE guild_id = ? AND user_id = ?", (guild_id, user_id), one=True)
        if row:
            self._q(f"DELETE FROM {kind} WHERE guild_id = ? AND user_id = ?", (guild_id, user_id), write=True)
            return json.loads(row["roles"])
        return None

    def is_locked(self, kind, guild_id, user_id):
        assert kind in ("jailed", "quarantined")
        return self._q(f"SELECT 1 FROM {kind} WHERE guild_id = ? AND user_id = ?", (guild_id, user_id),
                       one=True) is not None

    # -- settings
    def load_settings(self, guild_id):
        row = self._q("SELECT data FROM settings WHERE guild_id = ?", (guild_id,), one=True)
        return json.loads(row["data"]) if row else {}

    def save_settings(self, guild_id, data):
        self._q("INSERT OR REPLACE INTO settings (guild_id, data) VALUES (?, ?)",
                (guild_id, json.dumps(data)), write=True)

    def delete_settings(self, guild_id):
        self._q("DELETE FROM settings WHERE guild_id = ?", (guild_id,), write=True)


# ---- Helpers ----------------------------------------------------------------
_DUR = re.compile(r"^\s*(\d+)\s*([smhdw])\s*$", re.I)
_UNIT = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
ID_RE = re.compile(r"\d{15,21}")
LINK_RE = re.compile(r"(?:https?://|www\.)([^\s/<>]+)", re.I)
INVITE_RE = re.compile(r"(discord\.gg/|discord(?:app)?\.com/invite/)", re.I)

# ---- scam / phishing detection (AutoMod "Anti Scam") ------------------------
OFFICIAL_SITES = {
    "discord.com", "discord.gg", "discordapp.com", "discordapp.net", "discord.gift", "discord.new",
    "discord.media", "discord.dev", "discordstatus.com", "discord.co", "discord.design", "discord.store",
    "discord.me", "discordbotlist.com", "discordservers.com", "discordlist.gg", "discord.js.org",
    "steamcommunity.com", "steampowered.com", "steamstatic.com", "nitrotype.com",
}
SCAM_SITES = {          # IP grabbers and well-known scam hosts
    "grabify.link", "iplogger.org", "iplogger.com", "iplogger.co", "iplogger.info", "iplogger.ru",
    "2no.co", "yip.su", "blasze.com", "blasze.tk", "ps3cfw.com", "bmwforum.co", "leancoding.co",
    "spottyfly.com", "stopify.co", "curiouscat.club", "catsnthings.fun", "catsnthing.com", "joinmy.site",
    "partpicker.shop", "sportshub.bar", "locations.quest", "lovebird.guru", "trulove.guru", "dateing.club",
    "otherhalf.life", "shrekis.life", "datasig.io", "datauth.io", "headshot.monster", "gamingfun.me",
    "ipgrabber.ru", "ipgraber.ru", "iplis.ru", "02ip.ru", "ezstat.ru", "grabify.org", "iplog.co",
}
LOOKALIKE_RE = re.compile(r"d[il1|][s5z]?c[o0]+r+[cd]+|discrod|dicsord|dscord|"
                          r"(gift|free|claim|drop).{0,8}nitro|nitro.{0,8}(gift|free|claim|drop)|"
                          r"st[e3]a?m.{0,2}c[o0](rn|m)+[uv1l]n|steamcomunity|stearn|steancommunity|steamgift")
SCAM_TEXT_RE = re.compile(r"(free|claim|gift(ed)?|giveaway|get)\W{0,4}(discord\W{0,3})?nitro|nitro\W{0,4}(for\W{0,3})?free|"
                          r"steam\W{0,3}(gift|wallet)|airdrop|scan\W{0,3}(this|the)\W{0,3}qr", re.I)


def is_scam(text, hosts, allowed=()):
    for host in hosts:
        base = host.split(":")[0].strip(".")
        if any(base == d or base.endswith("." + d) for d in allowed):
            continue
        if any(base == d or base.endswith("." + d) for d in OFFICIAL_SITES):
            continue
        if any(base == d or base.endswith("." + d) for d in SCAM_SITES):
            return True
        if LOOKALIKE_RE.search(base):
            return True
    return bool(hosts) and bool(SCAM_TEXT_RE.search(text))
CUSTOM_EMOJI_RE = re.compile(r"<a?:\w+:\d+>")
UNICODE_EMOJI_RE = re.compile("[\U0001F300-\U0001FAFF☀-➿\U0001F1E6-\U0001F1FF]")


def parse_duration(text):
    """'30m' -> 1800. Returns None if invalid or zero."""
    m = _DUR.match(text or "")
    if not m:
        return None
    return int(m.group(1)) * _UNIT[m.group(2).lower()] or None


def fmt_duration(seconds):
    seconds = int(seconds)
    parts = []
    for name, size in (("d", 86400), ("h", 3600), ("m", 60), ("s", 1)):
        if seconds >= size:
            parts.append(f"{seconds // size}{name}")
            seconds %= size
    return " ".join(parts) or "0s"


def ts(epoch):
    return f"<t:{int(epoch)}:R>"


def merged(defaults, saved):
    """Defaults with saved values on top (nested dicts merged one level deep)."""
    out = json.loads(json.dumps(defaults))
    for k, v in (saved or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict) and k != "warn_rules":
            out[k] = merged(out[k], v)
        else:
            out[k] = v
    return out


def setup_moderation(bot, log_channel_id, home_guild_id=None):
    if getattr(bot, "_chill_moderation_loaded", False):
        return
    bot._chill_moderation_loaded = True

    import cz_ui as ui
    ui.bind(bot)
    store = Store(DB_PATH)
    tree = bot.tree
    recent_actions = defaultdict(deque)
    settings_cache = {}

    async def run(fn, *args):
        return await asyncio.to_thread(fn, *args)

    # ---- settings -------------------------------------------------------------
    def cfg(guild_id):
        if guild_id not in settings_cache:
            settings_cache[guild_id] = merged(DEFAULT_SETTINGS, store.load_settings(guild_id))
        return settings_cache[guild_id]

    async def save_cfg(guild_id):
        await run(store.save_settings, guild_id, cfg(guild_id))

    bot._cz_mod_cfg, bot._cz_mod_save = cfg, save_cfg    # so /anti_spam can switch AutoMod's spam filter too

    def warn_expiry(guild_id):
        return int(cfg(guild_id).get("warn_expiry_days") or DEFAULT_WARN_EXPIRY_DAYS)

    # ---- generic helpers ------------------------------------------------------
    # Every plain text reply becomes a premium neon card (same look as the music cards):
    #   <neon icon>  **headline**  /  details  /  Action by <name>  /  CHILL ZONE footer
    LEAD_ICONS = {
        "✅": "cz_ok", "🗑️": "cz_trash", "🧹": "cz_trash", "🔒": "cz_lock", "🔓": "cz_unlock",
        "🙈": "cz_speakerx", "👀": "cz_speaker", "📝": "cz_pencil", "✏️": "cz_pencil", "⏳": "cz_timer",
        "♻️": "cz_reset", "👑": "cz_crown", "🛡️": "cz_shield", "📨": "cz_mail", "✉️": "cz_mail",
        "📜": "cz_scroll", "🐢": "cz_timer", "⚡": "cz_spark", "🤖": "cz_robot", "➕": "cz_join",
        "➖": "cz_leave", "🔀": "cz_move", "📴": "cz_speakerx", "🔇": "cz_speakerx", "🔊": "cz_speaker",
        "🙉": "cz_speakerx", "👂": "cz_speaker", "⚖️": "cz_warn", "⚠️": "cz_warn", "🚫": "cz_block",
        "🏷️": "cz_name", "📋": "cz_scroll", "ℹ️": "cz_info", "⏱️": "cz_timer", "🕊️": "cz_unlock",
    }
    ERROR_LEADS = ("❌", "⛔")
    LEAD_RE = re.compile(r"^\s*([^\w\s<@#*`>\-\[(\"“']+)\s+")

    def styled(text, user=None, foot="CHILL ZONE  •  Moderation"):
        text = str(text).strip()
        lead = ""
        m = LEAD_RE.match(text)
        if m:
            lead, text = m.group(1).strip(), text[m.end():]
        lines = text.split("\n")
        first = lines[0].replace("**", "").strip()
        ticked = first.endswith("✅")
        if ticked:
            first = first[:-1].rstrip()
        if lead in ERROR_LEADS:
            icon, color = ui.icon("cz_error", "❌"), ui.RED
        else:
            name = LEAD_ICONS.get(lead) or ("cz_ok" if ticked else "cz_info")
            icon, color = ui.icon(name, lead or "ℹ️"), ui.BLUE
        body = [f"{icon}  **{first}**"] + [line for line in lines[1:] if line.strip()]
        if user is not None and lead not in ERROR_LEADS:
            body += ["-# ⠀", f"{ui.icon('cz_user', '👤')}  Action by  **{user.name}**"]
        return ui.footer(discord.Embed(description="\n".join(body)[:4000], color=color), foot)

    async def reply(inter, content=None, *, embed=None, ephemeral=False):
        if content is not None and embed is None:
            embed, content = styled(content, inter.user), None
        kwargs = {"ephemeral": ephemeral, "allowed_mentions": discord.AllowedMentions.none()}
        if content is not None:
            kwargs["content"] = content
        if embed is not None:
            kwargs["embed"] = embed
        if inter.response.is_done():
            await inter.followup.send(**kwargs)
        else:
            await inter.response.send_message(**kwargs)

    def ok_embed(text, color=None):
        return styled(text)

    def choice(name, value):
        return app_commands.Choice(name=name, value=value)

    SWITCH = [choice("🟢 Turn ON", "on"), choice("🔴 Turn OFF", "off")]

    def role_ids(member):
        return {r.id for r in getattr(member, "roles", [])}

    def has(inter, **perms):
        if inter.guild is None:
            return False
        if inter.user.id == inter.guild.owner_id:
            return True
        conf = cfg(inter.guild.id)
        mine = role_ids(inter.user)
        if conf.get("admin_role") and conf["admin_role"] in mine:
            return True
        if conf.get("staff_role") and conf["staff_role"] in mine and set(perms) <= STAFF_PERMS:
            return True
        gp = inter.user.guild_permissions
        return gp.administrator or all(getattr(gp, p, False) for p in perms)

    async def need(inter, **perms):
        if inter.guild is None:
            await reply(inter, "❌ Use this inside a server.", ephemeral=True)
            return False
        if not cfg(inter.guild.id).get("enabled", True):
            await reply(inter, "⛔ Moderation is turned off in this server. An admin can use `/mod enable`.",
                        ephemeral=True)
            return False
        if has(inter, **perms):
            return True
        names = ", ".join(p.replace("_", " ") for p in perms)
        await reply(inter, f"❌ You need the **{names}** permission.", ephemeral=True)
        return False

    async def need_admin(inter):
        """/mod, /automod, /warnrules: Manage Server (works even when moderation is off)."""
        if inter.guild is None:
            await reply(inter, "❌ Use this inside a server.", ephemeral=True)
            return False
        if has(inter, manage_guild=True):
            return True
        await reply(inter, "❌ You need the **Manage Server** permission.", ephemeral=True)
        return False

    def hierarchy_error(inter, target):
        """Return a message if inter.user may not act on target, else None."""
        guild = inter.guild
        if target.id == inter.user.id:
            return "You can't do that to yourself."
        if target.id == guild.owner_id:
            return "You can't do that to the server owner."
        if bot.user and target.id == bot.user.id:
            return "Nice try, but not me. 😄"
        if inter.user.id != guild.owner_id and target.top_role >= inter.user.top_role:
            return "That member's top role is equal to or higher than yours."
        if target.top_role >= guild.me.top_role:
            return "That member's top role is equal to or higher than mine, so I can't act on them."
        return None

    def role_error(inter, role):
        guild = inter.guild
        if role.is_default() or role.managed:
            return "That role can't be given or taken by hand."
        if role >= guild.me.top_role:
            return "That role is equal to or higher than my top role."
        if inter.user.id != guild.owner_id and role >= inter.user.top_role:
            return "That role is equal to or higher than your top role."
        if inter.user.id != guild.owner_id and any(getattr(role.permissions, p, False) for p in DANGEROUS_PERMS):
            return "Only the server owner can hand out roles with admin/moderation powers."
        return None

    def rate_ok(inter):
        if inter.user.id == inter.guild.owner_id:
            return True
        q = recent_actions[(inter.guild.id, inter.user.id)]
        now = time.monotonic()
        while q and now - q[0] > RATE_WINDOW:
            q.popleft()
        if len(q) >= MAX_KICKS_BANS:
            return False
        q.append(now)
        return True

    async def log_embed(guild, embed):
        if guild is None:
            return
        channel_id = cfg(guild.id).get("log_channel")
        if not channel_id and home_guild_id is not None and guild.id == home_guild_id:
            channel_id = log_channel_id          # home server: the existing audit channel
        if not channel_id:
            return
        channel = bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await bot.fetch_channel(channel_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                return
        if getattr(channel, "guild", None) is None or channel.guild.id != guild.id:
            return                               # never post one server's logs in another
        try:
            await channel.send(embed=embed)
        except (discord.Forbidden, discord.HTTPException):
            pass

    def case_embed(action, case_no, target, mod, reason, extra=None):
        e = discord.Embed(
            title=f"{EMOJI.get(action, '🛡️')} Case #{case_no} · {action.upper()}",
            color=COLORS.get(action, discord.Color.blurple()),
            timestamp=discord.utils.utcnow(),
        )
        e.add_field(name="Member", value=f"{target.mention}\n`{target.id}`", inline=True)
        e.add_field(name="Moderator", value=getattr(mod, "mention", None) or str(mod), inline=True)
        if extra:
            e.add_field(name="Details", value=extra, inline=True)
        e.add_field(name="Reason", value=(reason or "No reason given")[:1000], inline=False)
        return e

    async def dm_user(user, guild, action, case_no, reason, extra=None):
        if not cfg(guild.id).get("dm", True):
            return False
        e = discord.Embed(
            title=f"{EMOJI.get(action, '🛡️')} You received a {action} in {guild.name}",
            color=COLORS.get(action, discord.Color.blurple()),
        )
        e.add_field(name="Reason", value=(reason or "No reason given")[:1000], inline=False)
        if extra:
            e.add_field(name="Details", value=extra, inline=False)
        appeal = cfg(guild.id).get("appeal_channel")
        if appeal and action in ("ban", "tempban", "kick", "jail", "quarantine", "timeout"):
            e.add_field(name="Appeal", value=f"You can appeal in <#{appeal}>.", inline=False)
        e.set_footer(text=f"Case #{case_no}")
        view = None
        if appeal and cfg(guild.id).get("appeal_button", True) and action in APPEALABLE:
            view = discord.ui.View(timeout=None)
            view.add_item(AppealOpen(guild.id, case_no))
        try:
            await user.send(embed=e, view=view) if view else await user.send(embed=e)
            return True
        except (discord.Forbidden, discord.HTTPException):
            return False

    def audit_reason(inter, reason):
        return f"{inter.user} ({inter.user.id}): {reason}"[:480]

    async def rate_blocked(inter, what):
        await reply(inter, f"⛔ Slow down: you've used {what} {MAX_KICKS_BANS} times in the last "
                           f"{RATE_WINDOW}s. The owner has been notified in the mod-log.", ephemeral=True)
        await log_embed(inter.guild, discord.Embed(
            title="🚨 Moderator rate limit hit",
            description=f"{inter.user.mention} tried to use `{what}` too many times in {RATE_WINDOW}s.",
            color=discord.Color.red()))

    async def record(inter, action, target, reason, extra=None, expires=None, dm=True, public=True):
        """Save a case, DM the member, reply and log. Returns the case number."""
        case_no = await run(store.add, inter.guild.id, target.id, inter.user.id, action, reason, expires)
        dm_ok = await dm_user(target, inter.guild, action, case_no, reason, extra) if dm else True
        embed = case_embed(action, case_no, target, inter.user, reason, extra)
        if not dm_ok and cfg(inter.guild.id).get("dm", True):
            embed.set_footer(text="Couldn't DM this member (DMs closed).")
        await reply(inter, embed=embed, ephemeral=not public)
        await log_embed(inter.guild, embed)
        return case_no

    def get_role(guild, key):
        role_id = cfg(guild.id).get(key)
        return guild.get_role(role_id) if role_id else None

    # ---- warning rules / escalation -------------------------------------------
    async def apply_warn_rules(guild, member, count):
        rule = cfg(guild.id).get("warn_rules", {}).get(str(count))
        if not rule:
            return
        kind, seconds = rule[0], int(rule[1] or 0)
        reason = f"Automatic: reached {count} active warnings"
        try:
            if kind == "timeout":
                seconds = min(seconds or 3600, MAX_TIMEOUT)
                await member.timeout(timedelta(seconds=seconds), reason=reason)
                case_no = await run(store.add, guild.id, member.id, bot.user.id, "timeout", reason,
                                    time.time() + seconds)
                extra = f"Duration: {fmt_duration(seconds)}"
            elif kind == "kick":
                await dm_user(member, guild, "kick", 0, reason)
                await member.kick(reason=reason)
                case_no = await run(store.add, guild.id, member.id, bot.user.id, "kick", reason)
                extra = None
            elif kind == "ban":
                await dm_user(member, guild, "ban", 0, reason)
                await guild.ban(member, reason=reason, delete_message_seconds=0)
                case_no = await run(store.add, guild.id, member.id, bot.user.id, "ban", reason)
                extra = None
            else:
                return
            await log_embed(guild, case_embed(kind, case_no, member, bot.user, reason, extra))
        except (discord.Forbidden, discord.HTTPException) as exc:
            await log_embed(guild, discord.Embed(
                title="⚠️ Auto-punishment failed",
                description=f"{member.mention} reached {count} warnings but I couldn't {kind} them: {exc}",
                color=discord.Color.red()))

    # =================================================================== groups ==
    def group(name, description, **perm):
        return app_commands.Group(
            name=name, description=description, guild_only=True,
            default_permissions=discord.Permissions(**perm) if perm else None,
        )

    warn_g = group("warn", "Warn members and manage their warnings", moderate_members=True)
    ban_g = group("ban", "Ban, tempban, softban or unban", ban_members=True)
    purge_g = group("purge", "Delete messages in bulk", manage_messages=True)
    case_g = group("case", "Look up and edit moderation cases", moderate_members=True)
    note_g = group("note", "Private moderator notes about members", moderate_members=True)
    nick_g = group("nickname", "Change or reset a member's nickname", manage_nicknames=True)
    role_g = group("role", "Give, take or list a member's roles", manage_roles=True)
    voice_g = group("vc", "Lock / unlock a VC, move, drag or disconnect members", move_members=True)
    automod_g = group("automod", "Automatic moderation of messages", manage_guild=True)
    mod_g = group("mod", "Moderation setup for this server", manage_guild=True)

    # ================================================================== /warn ====
    @warn_g.command(name="add", description="Warn a member (automatic punishments follow /warnrules)")
    @app_commands.describe(member="Who to warn", reason="Why")
    async def warn_add(inter: discord.Interaction, member: discord.Member,
                       reason: app_commands.Range[str, 1, 400]):
        await do_warn(inter, member, reason)

    async def do_warn(inter, member, reason):
        if not await need(inter, moderate_members=True):
            return
        if member.bot:
            return await reply(inter, "❌ You can't warn a bot.", ephemeral=True)
        err = hierarchy_error(inter, member)
        if err:
            return await reply(inter, f"❌ {err}", ephemeral=True)
        await inter.response.defer()
        case_no = await run(store.add, inter.guild.id, member.id, inter.user.id, "warn", reason)
        count = len(await run(store.active_warns, inter.guild.id, member.id, warn_expiry(inter.guild.id)))
        dm_ok = await dm_user(member, inter.guild, "warn", case_no, reason, f"Active warnings: {count}")
        embed = case_embed("warn", case_no, member, inter.user, reason, f"Active warnings: **{count}**")
        if not dm_ok and cfg(inter.guild.id).get("dm", True):
            embed.set_footer(text="Couldn't DM this member (DMs closed).")
        await reply(inter, embed=embed)
        await log_embed(inter.guild, embed)
        await apply_warn_rules(inter.guild, member, count)

    async def quick_warn(guild, mod, member, reason):
        """Typed 'warn @user reason' (quickcmds). Same as /warn add."""
        case_no = await run(store.add, guild.id, member.id, mod.id, "warn", reason)
        count = len(await run(store.active_warns, guild.id, member.id, warn_expiry(guild.id)))
        await dm_user(member, guild, "warn", case_no, reason, f"Active warnings: {count}")
        embed = case_embed("warn", case_no, member, mod, reason, f"Active warnings: **{count}**")
        await log_embed(guild, embed)
        await apply_warn_rules(guild, member, count)
        return embed

    async def quick_warns(guild, member):
        return await run(store.active_warns, guild.id, member.id, warn_expiry(guild.id))

    async def quick_clearwarns(guild, member):
        await run(store.clear_warns, guild.id, member.id)

    async def quick_case(guild, mod, member, action, reason, extra=None):
        """Save a case + post it in the mod log for typed ban / kick / timeout."""
        case_no = await run(store.add, guild.id, member.id, mod.id, action, reason or "No reason given")
        embed = case_embed(action, case_no, member, mod, reason or "No reason given", extra)
        await log_embed(guild, embed)

    async def quick_history(guild, member, limit=50):
        return await run(store.history, guild.id, member.id, limit)

    bot._cz_mod_quick = {"warn": quick_warn, "warns": quick_warns, "clearwarns": quick_clearwarns,
                         "case": quick_case, "history": quick_history}

    @warn_g.command(name="list", description="Show a member's active warnings")
    async def warn_list(inter: discord.Interaction, member: discord.Member):
        if not await need(inter, moderate_members=True):
            return
        days = warn_expiry(inter.guild.id)
        warns = await run(store.active_warns, inter.guild.id, member.id, days)
        if not warns:
            return await reply(inter, f"{member.mention} has no active warnings ✅\n-# Warnings older than {days} days stop counting", ephemeral=True)
        lines = [f"**#{w['case_no']}** {ts(w['created_at'])} by <@{w['mod_id']}> — {w['reason']}"
                 for w in warns[-15:]]
        e = discord.Embed(title=f"⚠️ Active warnings for {member}", description="\n".join(lines),
                          color=COLORS["warn"])
        e.set_footer(text=f"{len(warns)} active · warnings expire after {days} days")
        await reply(inter, embed=e, ephemeral=True)

    @warn_g.command(name="remove", description="Remove one warning by its case number")
    async def warn_remove(inter: discord.Interaction, case: int):
        if not await need(inter, moderate_members=True):
            return
        row = await run(store.get, inter.guild.id, case)
        if not row or row["action"] != "warn":
            return await reply(inter, "❌ That case number isn't a warning.", ephemeral=True)
        if await run(store.deactivate, inter.guild.id, case):
            await reply(inter, f"🗑️ Removed warning **#{case}**.", ephemeral=True)
            await log_embed(inter.guild, discord.Embed(
                title="🗑️ Warning removed",
                description=f"Case #{case} for <@{row['user_id']}> removed by {inter.user.mention}.",
                color=COLORS["note"]))
        else:
            await reply(inter, "❌ That warning was already removed.", ephemeral=True)

    @warn_g.command(name="clear", description="Clear all active warnings for a member")
    async def warn_clear(inter: discord.Interaction, member: discord.Member):
        if not await need(inter, moderate_members=True):
            return
        n = await run(store.clear_warns, inter.guild.id, member.id)
        await reply(inter, f"🧹 Cleared {n} warning(s) for {member.mention}\n" +
                    ("-# Their record is clean again" if n else "-# They had no active warnings"), ephemeral=True)
        if n:
            await log_embed(inter.guild, discord.Embed(
                title="🧹 Warnings cleared",
                description=f"{n} warning(s) for {member.mention} cleared by {inter.user.mention}.",
                color=COLORS["note"]))

    # ======================================================== timeout / kick ====
    WHO_TIMEOUT = [choice("👤 One member", "member"), choice("🎭 Everyone with a role", "role")]

    async def timeout_role(inter, role, seconds, reason):
        """Time out / un-time-out every member of a role. seconds=None removes timeouts."""
        members = [m for m in role.members if not m.bot and not hierarchy_error(inter, m)
                   and (seconds is not None or m.is_timed_out())][:100]
        if not members:
            return await reply(inter, f"❌ Nobody to change in {role.mention}\n"
                                      "-# Everyone there is a bot, above you / me, or not timed out", ephemeral=True)
        await inter.response.defer()
        done = 0
        for m in members:
            try:
                await m.timeout(timedelta(seconds=seconds) if seconds else None,
                                reason=audit_reason(inter, reason))
                await run(store.add, inter.guild.id, m.id, inter.user.id, "timeout" if seconds else "untimeout",
                          reason, time.time() + seconds if seconds else None)
                done += 1
            except (discord.Forbidden, discord.HTTPException):
                pass
            await asyncio.sleep(0.3)
        if seconds:
            text = (f"⏳ Timed out {done} member(s) with {role.mention}\n"
                    f"`{fmt_duration(seconds)}`  ┃  {reason[:200]}")
        else:
            text = f"✅ Removed the timeout from {done} member(s) with {role.mention}"
        await reply(inter, text)
        await log_embed(inter.guild, styled(text + f"\n-# By {inter.user.mention}"))

    @tree.command(name="timeout", description="Time out one member or everyone with a role (e.g. 10m, 2h, 1d)")
    @app_commands.describe(who="One member or everyone with a role", duration="Like 30m, 2h, 1d (max 28d)",
                           member="For 'One member'", role="For 'Everyone with a role'")
    @app_commands.choices(who=WHO_TIMEOUT)
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    async def timeout(inter: discord.Interaction, who: app_commands.Choice[str], duration: str,
                      member: Optional[discord.Member] = None, role: Optional[discord.Role] = None,
                      reason: app_commands.Range[str, 1, 400] = "No reason given"):
        if not await need(inter, moderate_members=True):
            return
        if not await pick_target(inter, who.value, member, role):
            return
        seconds = parse_duration(duration)
        if seconds is None or seconds > MAX_TIMEOUT:
            return await reply(inter, "❌ That time doesn't work\n-# Write it like `30m`, `2h` or `1d` (max `28d`)",
                               ephemeral=True)
        if who.value == "role":
            return await timeout_role(inter, role, seconds, reason)
        err = hierarchy_error(inter, member)
        if err:
            return await reply(inter, f"❌ {err}", ephemeral=True)
        await inter.response.defer()
        try:
            await member.timeout(timedelta(seconds=seconds), reason=audit_reason(inter, reason))
        except (discord.Forbidden, discord.HTTPException) as exc:
            return await reply(inter, f"❌ Couldn't time out that member: {exc}", ephemeral=True)
        await record(inter, "timeout", member, reason, f"Duration: **{fmt_duration(seconds)}**",
                     time.time() + seconds)

    @tree.command(name="untimeout", description="Remove the timeout from one member or everyone with a role")
    @app_commands.describe(who="One member or everyone with a role", member="For 'One member'",
                           role="For 'Everyone with a role'")
    @app_commands.choices(who=WHO_TIMEOUT)
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    async def untimeout(inter: discord.Interaction, who: app_commands.Choice[str],
                        member: Optional[discord.Member] = None, role: Optional[discord.Role] = None):
        if not await need(inter, moderate_members=True):
            return
        if not await pick_target(inter, who.value, member, role):
            return
        if who.value == "role":
            return await timeout_role(inter, role, None, "Timeout removed")
        if not member.is_timed_out():
            return await reply(inter, f"❌ {member.mention} isn't timed out\n-# Nothing to remove", ephemeral=True)
        err = hierarchy_error(inter, member)
        if err:
            return await reply(inter, f"❌ {err}", ephemeral=True)
        try:
            await member.timeout(None, reason=audit_reason(inter, "timeout removed"))
        except (discord.Forbidden, discord.HTTPException) as exc:
            return await reply(inter, f"❌ Couldn't remove the timeout: {exc}", ephemeral=True)
        await record(inter, "untimeout", member, "Timeout removed", dm=False)

    @tree.command(name="kick", description="Kick a member")
    @app_commands.guild_only()
    @app_commands.default_permissions(kick_members=True)
    async def kick(inter: discord.Interaction, member: discord.Member,
                   reason: app_commands.Range[str, 1, 400] = "No reason given"):
        if not await need(inter, kick_members=True):
            return
        err = hierarchy_error(inter, member)
        if err:
            return await reply(inter, f"❌ {err}", ephemeral=True)
        if not rate_ok(inter):
            return await rate_blocked(inter, "/kick or /ban")
        await inter.response.defer()
        case_no = await run(store.add, inter.guild.id, member.id, inter.user.id, "kick", reason)
        await dm_user(member, inter.guild, "kick", case_no, reason)
        try:
            await member.kick(reason=audit_reason(inter, reason))
        except (discord.Forbidden, discord.HTTPException) as exc:
            await run(store.deactivate, inter.guild.id, case_no)
            return await reply(inter, f"❌ Couldn't kick that member: {exc}", ephemeral=True)
        embed = case_embed("kick", case_no, member, inter.user, reason)
        await reply(inter, embed=embed)
        await log_embed(inter.guild, embed)

    # =================================================================== /ban ====
    async def do_ban(inter, user, reason, delete_days, seconds=None, soft=False):
        guild = inter.guild
        member = guild.get_member(user.id)
        if member is not None:
            err = hierarchy_error(inter, member)
            if err:
                return await reply(inter, f"❌ {err}", ephemeral=True)
        elif user.id in (guild.owner_id, inter.user.id) or (bot.user and user.id == bot.user.id):
            return await reply(inter, "❌ You can't ban that user.", ephemeral=True)
        if not rate_ok(inter):
            return await rate_blocked(inter, "/kick or /ban")

        await inter.response.defer()
        action = "softban" if soft else ("tempban" if seconds else "ban")
        expires = time.time() + seconds if seconds else None
        case_no = await run(store.add, guild.id, user.id, inter.user.id, action, reason, expires)
        extra = f"Duration: **{fmt_duration(seconds)}**" if seconds else (
            f"Deleted {delete_days} day(s) of messages, then unbanned" if soft else None)
        if member is not None:
            await dm_user(user, guild, action, case_no, reason, extra)
        try:
            await guild.ban(user, reason=audit_reason(inter, reason),
                            delete_message_seconds=delete_days * 86400)
            if soft:
                await guild.unban(user, reason=audit_reason(inter, "softban: unban"))
        except (discord.Forbidden, discord.HTTPException) as exc:
            await run(store.deactivate, guild.id, case_no)
            return await reply(inter, f"❌ Couldn't ban that user: {exc}", ephemeral=True)
        embed = case_embed(action, case_no, user, inter.user, reason, extra)
        await reply(inter, embed=embed)
        await log_embed(guild, embed)

    @ban_g.command(name="user", description="Ban a user permanently (works even if they already left)")
    @app_commands.describe(delete_days="Days of their messages to delete (0-7)")
    async def ban_user(inter: discord.Interaction, user: discord.User,
                       reason: app_commands.Range[str, 1, 400] = "No reason given",
                       delete_days: app_commands.Range[int, 0, 7] = 0):
        if await need(inter, ban_members=True):
            await do_ban(inter, user, reason, delete_days)

    @ban_g.command(name="temp", description="Ban a user for a set time (e.g. 3d, 1w)")
    @app_commands.describe(duration="Like 12h, 3d, 2w (max 365d)")
    async def ban_temp(inter: discord.Interaction, user: discord.User, duration: str,
                       reason: app_commands.Range[str, 1, 400] = "No reason given"):
        if not await need(inter, ban_members=True):
            return
        seconds = parse_duration(duration)
        if seconds is None or seconds > MAX_TEMPBAN:
            return await reply(inter, "❌ Use a duration like `12h`, `3d` or `2w` (max `365d`).", ephemeral=True)
        await do_ban(inter, user, reason, 0, seconds)

    @ban_g.command(name="soft", description="Ban and instantly unban to wipe their recent messages")
    @app_commands.describe(delete_days="Days of their messages to delete (1-7)")
    async def ban_soft(inter: discord.Interaction, member: discord.Member,
                       reason: app_commands.Range[str, 1, 400] = "No reason given",
                       delete_days: app_commands.Range[int, 1, 7] = 1):
        if await need(inter, ban_members=True):
            await do_ban(inter, member, reason, delete_days, soft=True)

    @tree.command(name="unban", description="Unban someone (paste their user ID or pick them)")
    @app_commands.describe(user="The banned user: paste their ID if they don't show up")
    @app_commands.guild_only()
    @app_commands.default_permissions(ban_members=True)
    async def unban(inter: discord.Interaction, user: discord.User,
                    reason: app_commands.Range[str, 1, 400] = "No reason given"):
        if not await need(inter, ban_members=True):
            return
        uid = user.id
        try:
            await inter.guild.unban(discord.Object(id=uid), reason=audit_reason(inter, reason))
        except discord.NotFound:
            return await reply(inter, f"❌ {user.mention} isn't banned here\n-# Nothing to remove", ephemeral=True)
        except (discord.Forbidden, discord.HTTPException) as exc:
            return await reply(inter, f"❌ Couldn't unban: {exc}", ephemeral=True)
        await run(store.close_timed, inter.guild.id, uid, "tempban")
        case_no = await run(store.add, inter.guild.id, uid, inter.user.id, "unban", reason)
        embed = case_embed("unban", case_no, types.SimpleNamespace(id=uid, mention=f"<@{uid}>"),
                           inter.user, reason)
        await reply(inter, embed=embed)
        await log_embed(inter.guild, embed)

    # ================================================ /mute /unmute /deafen /undeafen ==
    # Voice server-mute / server-deafen. Discord only allows this for members who are
    # in a voice channel right now; the mute then stays until someone removes it.
    def voice_targets(inter, member=None, role=None, channel=None):
        """Members to act on, plus a list of skipped ones with why."""
        guild = inter.guild
        if member is not None:
            pool = [member]
        elif role is not None:
            pool = [m for m in role.members if m.voice and m.voice.channel]
        else:
            channel = channel or (inter.user.voice.channel if inter.user.voice else None)
            if channel is None:
                return None, "Join a voice channel or pick one in the command."
            pool = list(channel.members)
        targets, skipped = [], 0
        for m in pool:
            if m.bot or (member is None and m.id == inter.user.id) or not (m.voice and m.voice.channel):
                continue
            if m.id == guild.owner_id or hierarchy_error(inter, m):
                skipped += 1
                continue
            targets.append(m)
        return targets, skipped

    async def voice_bulk(inter, perm, title, member=None, role=None, channel=None, **changes):
        if not await need(inter, **{perm: True}):
            return
        targets, info = voice_targets(inter, member, role, channel)
        if targets is None:
            return await reply(inter, f"❌ {info}", ephemeral=True)
        if member is not None and not targets:
            if not (member.voice and member.voice.channel):
                return await reply(inter, f"❌ {member.mention} isn't in a voice channel.", ephemeral=True)
            err = hierarchy_error(inter, member) or "I can't do that to this member."
            return await reply(inter, f"❌ {err}", ephemeral=True)
        if not targets:
            return await reply(inter, "❌ Nobody to change\n-# Nobody is in voice there, or they are above you / me.",
                               ephemeral=True)
        await inter.response.defer()
        done = 0
        for m in targets:
            try:
                await m.edit(**changes, reason=audit_reason(inter, title))
                done += 1
            except (discord.Forbidden, discord.HTTPException):
                pass
            if len(targets) > 1:
                await asyncio.sleep(0.25)
        who = (member.mention if member is not None else
               f"**{done}** member(s)" + (f" with {role.mention}" if role is not None else " in voice"))
        text = f"{title} {who}" + (f"\n-# Skipped {info} (above you / me)" if info else "")
        await reply(inter, text)
        await log_embed(inter.guild, ok_embed(f"{title} {who}\nBy {inter.user.mention}", COLORS["note"]))

    VoiceCh = Optional[Union[discord.VoiceChannel, discord.StageChannel]]

    WHO = [choice("👤 One member", "member"), choice("🎭 Everyone with a role", "role"),
           choice("🔊 Everyone in a voice channel", "all")]

    async def pick_target(inter, target, member, role):
        """Checks the member / role option matches the 'who' choice. False (and an error card) if not."""
        if target == "member" and member is None:
            await reply(inter, "❌ Pick the member too\n-# Fill the **member** option", ephemeral=True)
            return False
        if target == "role" and role is None:
            await reply(inter, "❌ Pick the role too\n-# Fill the **role** option", ephemeral=True)
            return False
        return True

    def voice_command(name, description, perm, title, **changes):
        @app_commands.command(name=name, description=description)
        @app_commands.describe(who="One member, everyone with a role, or a whole voice channel",
                               member="For 'One member'", role="For 'Everyone with a role'",
                               channel="For 'voice channel' (empty = the one you are in)")
        @app_commands.choices(who=WHO)
        @app_commands.guild_only()
        @app_commands.default_permissions(**{perm: True})
        async def _cmd(inter: discord.Interaction, who: app_commands.Choice[str],
                       member: Optional[discord.Member] = None, role: Optional[discord.Role] = None,
                       channel: VoiceCh = None):
            if not await pick_target(inter, who.value, member, role):
                return
            await voice_bulk(inter, perm, title,
                             member=member if who.value == "member" else None,
                             role=role if who.value == "role" else None,
                             channel=channel if who.value == "all" else None, **changes)
        tree.add_command(_cmd)

    voice_command("mute", "Server-mute in voice: one member, a role, or a whole VC", "mute_members",
                  "🔇 Server-muted", mute=True)
    voice_command("unmute", "Remove server-mute: one member, a role, or a whole VC", "mute_members",
                  "🔊 Unmuted", mute=False)
    voice_command("deafen", "Server-deafen in voice: one member, a role, or a whole VC", "deafen_members",
                  "🙉 Server-deafened", deafen=True)
    voice_command("undeafen", "Remove server-deafen: one member, a role, or a whole VC", "deafen_members",
                  "👂 Undeafened", deafen=False)

    def role_error_bot(guild, role):
        if role >= guild.me.top_role:
            return f"{role.mention} is above my top role. Move my role higher in Server Settings → Roles."
        return None

    # ================================================================= /purge ====
    async def do_purge(inter, amount, check=None, before=None, after=None, label="message(s)"):
        if not await need(inter, manage_messages=True):
            return
        if not hasattr(inter.channel, "purge"):
            return await reply(inter, "❌ I can't delete messages in this kind of channel.", ephemeral=True)
        await inter.response.defer(ephemeral=True)
        counter = {"n": 0}

        def wanted(message):
            if message.pinned:
                return False
            if counter["n"] >= amount:
                return False
            if check is not None and not check(message):
                return False
            counter["n"] += 1
            return True

        scan = amount if check is None and before is None and after is None else PURGE_SCAN
        try:
            deleted = await inter.channel.purge(limit=scan, check=wanted, before=before, after=after,
                                                reason=audit_reason(inter, "purge"))
        except (discord.Forbidden, discord.HTTPException) as exc:
            return await reply(inter, f"❌ Couldn't delete messages: {exc}", ephemeral=True)
        await reply(inter, f"🧹 Deleted {len(deleted)} {label}\n-# In {inter.channel.mention}  ·  pinned messages are never deleted", ephemeral=True)
        await log_embed(inter.guild, discord.Embed(
            title="🧹 Messages purged",
            description=f"{inter.user.mention} deleted {len(deleted)} {label} in {inter.channel.mention}",
            color=COLORS["note"]))

    def msg_ref(text):
        m = ID_RE.search(text or "")
        return discord.Object(id=int(m.group(0))) if m else None

    Amount = app_commands.Range[int, 1, 100]

    @purge_g.command(name="all", description="Delete the last messages in this channel")
    async def purge_all(inter: discord.Interaction, amount: Amount):
        await do_purge(inter, amount)

    @purge_g.command(name="user", description="Delete a member's recent messages")
    async def purge_user(inter: discord.Interaction, member: discord.User, amount: Amount = 50):
        await do_purge(inter, amount, lambda m: m.author.id == member.id, label=f"message(s) from {member}")

    @purge_g.command(name="bots", description="Delete messages sent by bots")
    async def purge_bots(inter: discord.Interaction, amount: Amount = 50):
        await do_purge(inter, amount, lambda m: m.author.bot, label="bot message(s)")

    @purge_g.command(name="links", description="Delete messages that contain links")
    async def purge_links(inter: discord.Interaction, amount: Amount = 50):
        await do_purge(inter, amount, lambda m: bool(LINK_RE.search(m.content or "")),
                       label="message(s) with links")

    @purge_g.command(name="embeds", description="Delete messages that contain embeds")
    async def purge_embeds(inter: discord.Interaction, amount: Amount = 50):
        await do_purge(inter, amount, lambda m: bool(m.embeds), label="message(s) with embeds")

    @purge_g.command(name="attachments", description="Delete messages that contain files or images")
    async def purge_attachments(inter: discord.Interaction, amount: Amount = 50):
        await do_purge(inter, amount, lambda m: bool(m.attachments), label="message(s) with files")

    @purge_g.command(name="contains", description="Delete messages containing some text")
    async def purge_contains(inter: discord.Interaction, text: app_commands.Range[str, 1, 100],
                             amount: Amount = 50):
        needle = text.lower()
        await do_purge(inter, amount, lambda m: needle in (m.content or "").lower(),
                       label=f"message(s) containing “{text}”")

    @purge_g.command(name="after", description="Delete messages sent after a message (message ID or link)")
    async def purge_after(inter: discord.Interaction, message: str, amount: Amount = 100):
        ref = msg_ref(message)
        if ref is None:
            return await reply(inter, "❌ Give a message ID or message link.", ephemeral=True)
        await do_purge(inter, amount, after=ref)

    @purge_g.command(name="before", description="Delete messages sent before a message (message ID or link)")
    async def purge_before(inter: discord.Interaction, message: str, amount: Amount = 50):
        ref = msg_ref(message)
        if ref is None:
            return await reply(inter, "❌ Give a message ID or message link.", ephemeral=True)
        await do_purge(inter, amount, before=ref)

    @purge_g.command(name="between", description="Delete messages between two messages (IDs or links)")
    async def purge_between(inter: discord.Interaction, first: str, last: str, amount: Amount = 100):
        a, b = msg_ref(first), msg_ref(last)
        if a is None or b is None:
            return await reply(inter, "❌ Give two message IDs or message links.", ephemeral=True)
        if a.id > b.id:
            a, b = b, a
        await do_purge(inter, amount, after=a, before=b)

    # =============================================================== /channel ====
    AnyChannel = Union[discord.TextChannel, discord.VoiceChannel, discord.StageChannel,
                       discord.ForumChannel, discord.CategoryChannel]

    async def edit_overwrite(inter, channel, target, why, **perms):
        overwrite = channel.overwrites_for(target)
        overwrite.update(**perms)
        try:
            await channel.set_permissions(target, overwrite=overwrite, reason=audit_reason(inter, why))
            return None
        except (discord.Forbidden, discord.HTTPException) as exc:
            return str(exc)

    async def channel_action(inter, channel, target, title, why, **perms):
        if not await need(inter, manage_channels=True):
            return
        channel = channel or inter.channel
        target = target or inter.guild.default_role
        err = await edit_overwrite(inter, channel, target, why, **perms)
        if err:
            return await reply(inter, f"❌ Couldn't change the channel: {err}", ephemeral=True)
        who = "@everyone" if target == inter.guild.default_role else target.mention
        await reply(inter, f"{title} {channel.mention}\n-# For {who}")
        await log_embed(inter.guild, discord.Embed(
            title=title, description=f"{channel.mention} for {who} by {inter.user.mention}",
            color=COLORS["note"]))

    @tree.command(name="lock", description="Lock or unlock a text or voice channel for @everyone")
    @app_commands.describe(action="Lock = nobody can send / join, Unlock = back to normal",
                           channel="Text or voice channel (empty = this channel)")
    @app_commands.choices(action=[choice("🔒 Lock", "lock"), choice("🔓 Unlock", "unlock")])
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_channels=True)
    async def lock_cmd(inter: discord.Interaction, action: app_commands.Choice[str],
                       channel: Optional[Union[discord.TextChannel, discord.VoiceChannel,
                                               discord.StageChannel]] = None):
        action = action.value
        if isinstance(channel, (discord.VoiceChannel, discord.StageChannel)):
            return await vc_lock(inter, channel, action == "lock")
        if action == "lock":
            await channel_action(inter, channel, None, "🔒 Locked", "lock", send_messages=False)
        else:
            await channel_action(inter, channel, None, "🔓 Unlocked", "unlock", send_messages=None)

    @tree.command(name="slowmode", description="Turn slowmode on or off in a channel")
    @app_commands.describe(action="On or off", seconds="Delay between messages (for on), up to 21600")
    @app_commands.choices(action=[choice("🐢 Slowmode ON", "on"), choice("⚡ Slowmode OFF", "off")])
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_channels=True)
    async def slowmode_cmd(inter: discord.Interaction, action: app_commands.Choice[str],
                           seconds: app_commands.Range[int, 1, 21600] = 5,
                           channel: Optional[discord.TextChannel] = None):
        if not await need(inter, manage_channels=True):
            return
        channel = channel or inter.channel
        if not isinstance(channel, discord.TextChannel):
            return await reply(inter, "❌ Slowmode only works in text channels.", ephemeral=True)
        delay = seconds if action.value == "on" else 0
        try:
            await channel.edit(slowmode_delay=delay, reason=audit_reason(inter, "slowmode"))
        except (discord.Forbidden, discord.HTTPException) as exc:
            return await reply(inter, f"❌ Couldn't change slowmode: {exc}", ephemeral=True)
        await reply(inter, (f"🐢 Slowmode on in {channel.mention}\n-# Members can send one message every "
                            f"`{delay}s`") if delay else f"⚡ Slowmode off in {channel.mention}\n"
                           "-# Members can chat freely again")

    @tree.command(name="hide", description="Hide or unhide a channel (for @everyone, a role or a member)")
    @app_commands.describe(action="Hide or unhide", target="Role or member (default: @everyone)")
    @app_commands.choices(action=[choice("🙈 Hide", "hide"), choice("👀 Unhide", "unhide")])
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_channels=True)
    async def hide_cmd(inter: discord.Interaction, action: app_commands.Choice[str],
                       channel: Optional[AnyChannel] = None,
                       target: Optional[Union[discord.Role, discord.Member]] = None):
        if action.value == "hide":
            await channel_action(inter, channel, target, "🙈 Hidden", "hide", view_channel=False)
        else:
            await channel_action(inter, channel, target, "👀 Visible again", "unhide", view_channel=None)

    # ================================================================== /case ====
    @case_g.command(name="view", description="Show one moderation case")
    async def case_view(inter: discord.Interaction, number: int):
        if not await need(inter, moderate_members=True):
            return
        row = await run(store.get, inter.guild.id, number)
        if not row:
            return await reply(inter, "❌ No such case.", ephemeral=True)
        e = discord.Embed(
            title=f"{EMOJI.get(row['action'], '🛡️')} Case #{row['case_no']} · {row['action'].upper()}",
            color=COLORS.get(row["action"], COLORS["note"]))
        e.add_field(name="Member", value=f"<@{row['user_id']}>\n`{row['user_id']}`")
        e.add_field(name="Moderator", value=f"<@{row['mod_id']}>")
        e.add_field(name="When", value=ts(row["created_at"]))
        if row["expires_at"]:
            e.add_field(name="Expires", value=ts(row["expires_at"]))
        e.add_field(name="Status", value="active" if row["active"] else "closed")
        e.add_field(name="Reason", value=row["reason"] or "None", inline=False)
        await reply(inter, embed=e, ephemeral=True)

    @case_g.command(name="history", description="Show a user's moderation history (mod logs)")
    async def case_history(inter: discord.Interaction, user: discord.User):
        if not await need(inter, moderate_members=True):
            return
        rows = await run(store.history, inter.guild.id, user.id, 15)
        if not rows:
            return await reply(inter, f"{user.mention} has a clean record ✅\n-# No warns, mutes, kicks or bans", ephemeral=True)
        lines = [f"**#{r['case_no']}** {EMOJI.get(r['action'], '🛡️')} `{r['action']}` "
                 f"{ts(r['created_at'])} — {(r['reason'] or '')[:80]}" for r in rows]
        e = discord.Embed(title=f"📋 Mod history for {user}", description="\n".join(lines),
                          color=COLORS["note"])
        e.set_footer(text="Showing the 15 most recent cases")
        await reply(inter, embed=e, ephemeral=True)

    # ================================================================== /note ====
    @note_g.command(name="add", description="Add a private note about a member (they never see it)")
    async def note_add(inter: discord.Interaction, member: discord.User, text: app_commands.Range[str, 1, 500]):
        if not await need(inter, moderate_members=True):
            return
        note_id = await run(store.add_note, inter.guild.id, member.id, inter.user.id, text)
        await reply(inter, f"📝 Note #{note_id} saved for {member.mention}\n-# Only staff can see it  ·  `/note list` shows all notes", ephemeral=True)

    @note_g.command(name="list", description="Show the notes about a member")
    async def note_list(inter: discord.Interaction, member: discord.User):
        if not await need(inter, moderate_members=True):
            return
        rows = await run(store.notes, inter.guild.id, member.id)
        if not rows:
            return await reply(inter, f"📝 No notes about {member.mention} yet", ephemeral=True)
        lines = [f"**#{n['id']}** {ts(n['created_at'])} by <@{n['mod_id']}> — {n['text'][:200]}" for n in rows]
        await reply(inter, embed=discord.Embed(title=f"📝 Notes about {member}", description="\n".join(lines),
                                               color=COLORS["note"]), ephemeral=True)

    @note_g.command(name="remove", description="Delete a note by its number")
    async def note_remove(inter: discord.Interaction, note: int):
        if not await need(inter, moderate_members=True):
            return
        if await run(store.del_note, inter.guild.id, note):
            await reply(inter, f"🗑️ Note **#{note}** deleted.", ephemeral=True)
        else:
            await reply(inter, "❌ No note with that number here.", ephemeral=True)

    # ================================================================== /nick ====
    async def set_nick(inter, member, nick):
        if not await need(inter, manage_nicknames=True):
            return
        if member.id != inter.user.id:
            err = hierarchy_error(inter, member)
            if err:
                return await reply(inter, f"❌ {err}", ephemeral=True)
        old = member.display_name
        try:
            await member.edit(nick=nick, reason=audit_reason(inter, "nickname"))
        except (discord.Forbidden, discord.HTTPException) as exc:
            return await reply(inter, f"❌ Couldn't change the nickname: {exc}", ephemeral=True)
        await reply(inter, f"✏️ Nickname changed\n`{old}`  →  `{nick or member.name}`\n-# {member.mention}")

    @nick_g.command(name="set", description="Change a member's nickname")
    async def nick_set(inter: discord.Interaction, member: discord.Member,
                       nickname: app_commands.Range[str, 1, 32]):
        await set_nick(inter, member, nickname)

    @nick_g.command(name="reset", description="Reset a member's nickname")
    async def nick_reset(inter: discord.Interaction, member: discord.Member):
        await set_nick(inter, member, None)

    @nick_g.command(name="tag", description="Add or remove a name tag (like CZ・) for everyone or for one role")
    @app_commands.describe(action="Add or remove the tag", tag="The tag, e.g. CZ・ (put the space/dot you want)",
                           role="Only members with this role (empty = everyone)")
    @app_commands.choices(action=[choice("➕ Add the tag", "add"), choice("➖ Remove the tag", "remove")])
    async def nick_tag(inter: discord.Interaction, action: app_commands.Choice[str],
                       tag: app_commands.Range[str, 1, 12], role: Optional[discord.Role] = None):
        if not await need(inter, manage_nicknames=True):
            return
        members = [m for m in (role.members if role else inter.guild.members)
                   if not m.bot and m.id != inter.guild.owner_id and not hierarchy_error(inter, m)
                   and m.id != inter.user.id][:1000]
        add = action.value == "add"
        todo = []
        for m in members:
            name = m.display_name
            if add and not name.startswith(tag):
                todo.append((m, (tag + name)[:32]))
            elif not add and name.startswith(tag):
                left = name[len(tag):].strip() or None
                todo.append((m, None if left == m.name else left))
        if not todo:
            return await reply(inter, "❌ Nobody to change\n-# Everyone already has it, or they are above you / me",
                               ephemeral=True)
        await inter.response.defer(ephemeral=True)
        await inter.followup.send(embed=styled(f"🏷️ Working on {len(todo)} nickname(s)…\n"
                                                f"-# About {max(1, len(todo) * 7 // 10 // 60)} min  ·  "
                                                "Discord only lets bots rename slowly"), ephemeral=True)
        done = 0
        for m, nick in todo:
            try:
                await m.edit(nick=nick, reason=audit_reason(inter, f"name tag {action.value}"))
                done += 1
            except (discord.Forbidden, discord.HTTPException):
                pass
            await asyncio.sleep(0.7)
        where = role.mention if role else "everyone"
        await inter.followup.send(embed=styled(
            f"🏷️ Name tag {'added' if add else 'removed'}\n`{tag}`  ┃  {done} member(s) · {where}", inter.user),
            ephemeral=True)

    # ================================================================== /role ====
    async def role_change(inter, member, role, add):
        if not await need(inter, manage_roles=True):
            return
        err = role_error(inter, role)
        if not err and member.id != inter.user.id and member.top_role >= inter.user.top_role \
                and inter.user.id != inter.guild.owner_id:
            err = "That member's top role is equal to or higher than yours."
        if err:
            return await reply(inter, f"❌ {err}", ephemeral=True)
        if (role in member.roles) == add:
            return await reply(inter, f"{member.mention} {'already has' if add else 'does not have'} "
                                      f"{role.mention}.", ephemeral=True)
        try:
            if add:
                await member.add_roles(role, reason=audit_reason(inter, "role add"))
            else:
                await member.remove_roles(role, reason=audit_reason(inter, "role remove"))
        except (discord.Forbidden, discord.HTTPException) as exc:
            return await reply(inter, f"❌ Couldn't change roles: {exc}", ephemeral=True)
        text = f"{'➕ Gave' if add else '➖ Removed'} {role.mention} {'to' if add else 'from'} {member.mention}"
        await reply(inter, text)
        await log_embed(inter.guild, ok_embed(text + f"\nBy {inter.user.mention}", COLORS["note"]))

    @role_g.command(name="add", description="Give a role to a member")
    async def role_add(inter: discord.Interaction, member: discord.Member, role: discord.Role):
        await role_change(inter, member, role, True)

    @role_g.command(name="remove", description="Take a role from a member")
    async def role_remove(inter: discord.Interaction, member: discord.Member, role: discord.Role):
        await role_change(inter, member, role, False)

    @role_g.command(name="temp", description="Give a role for a set time (e.g. 2h, 7d)")
    @app_commands.describe(member="Who gets the role", role="The role", duration="Like 30m, 2h, 7d (max 365d)")
    async def role_temp(inter: discord.Interaction, member: discord.Member, role: discord.Role, duration: str):
        if not await need(inter, manage_roles=True):
            return
        seconds = parse_duration(duration)
        if not seconds or seconds > 365 * 86400:
            return await reply(inter, "❌ That time doesn't work\n-# Write it like `30m`, `2h` or `7d` (max `365d`)",
                               ephemeral=True)
        err = role_error(inter, role)
        if err:
            return await reply(inter, f"❌ {err}", ephemeral=True)
        if role not in member.roles:
            try:
                await member.add_roles(role, reason=audit_reason(inter, f"temp role for {fmt_duration(seconds)}"))
            except (discord.Forbidden, discord.HTTPException) as exc:
                return await reply(inter, f"❌ Couldn't give the role: {exc}", ephemeral=True)
        until = time.time() + seconds
        case_no = await run(store.add, inter.guild.id, member.id, inter.user.id, "temprole",
                            f"Temp role @{role.name} (id {role.id}) for {fmt_duration(seconds)}", until)
        text = (f"⏳ Temp role given\n{role.mention}  →  {member.mention}\n"
                f"-# Taken back <t:{int(until)}:R>  ·  case #{case_no}")
        await reply(inter, text)
        await log_embed(inter.guild, styled(text + f"\n-# By {inter.user.mention}"))

    @role_g.command(name="list", description="Show a member's roles")
    async def role_list(inter: discord.Interaction, member: discord.Member):
        roles = [r.mention for r in reversed(member.roles) if not r.is_default()]
        await reply(inter, embed=discord.Embed(
            title=f"🎭 Roles of {member}", description=" ".join(roles)[:4000] or "No roles.",
            color=member.color), ephemeral=True)

    # ================================================================= /voice ====
    async def voice_edit(inter, member, perm, title, **changes):
        if not await need(inter, **{perm: True}):
            return
        if not member.voice or not member.voice.channel:
            return await reply(inter, f"❌ {member.mention} isn't in a voice channel.", ephemeral=True)
        err = hierarchy_error(inter, member) if member.id != inter.user.id else None
        if err:
            return await reply(inter, f"❌ {err}", ephemeral=True)
        try:
            await member.edit(**changes, reason=audit_reason(inter, title))
        except (discord.Forbidden, discord.HTTPException) as exc:
            return await reply(inter, f"❌ Couldn't do that: {exc}", ephemeral=True)
        await reply(inter, f"{title} {member.mention}")

    @voice_g.command(name="move", description="Move a member to another voice channel")
    async def v_move(inter: discord.Interaction, member: discord.Member,
                     channel: Union[discord.VoiceChannel, discord.StageChannel]):
        await voice_edit(inter, member, "move_members", f"🔀 Moved to {channel.mention}:", voice_channel=channel)

    @voice_g.command(name="drag", description="Pull a member into your voice channel (or the one you pick)")
    @app_commands.describe(member="Who to pull in", channel="Empty = the voice channel you are in")
    async def v_drag(inter: discord.Interaction, member: discord.Member,
                     channel: Optional[Union[discord.VoiceChannel, discord.StageChannel]] = None):
        to = channel or (inter.user.voice.channel if inter.user.voice else None)
        if to is None:
            return await reply(inter, "❌ Join a voice channel first, or pick one.", ephemeral=True)
        await voice_edit(inter, member, "move_members", f"🧲 Dragged to {to.mention}:", voice_channel=to)

    @voice_g.command(name="dragall", description="Pull everyone in voice into your VC (or the one you pick)")
    @app_commands.describe(channel="Where to bring them (empty = the VC you're in)")
    async def v_dragall(inter: discord.Interaction,
                        channel: Optional[Union[discord.VoiceChannel, discord.StageChannel]] = None):
        import quickcmds
        if not await need(inter, move_members=True):
            return
        to = channel or (inter.user.voice.channel if inter.user.voice else None)
        if to is None:
            return await reply(inter, "❌ Join a voice channel first, or pick one.", ephemeral=True)
        await inter.response.defer()
        moved, failed = await quickcmds.drag_all(inter.guild, to, audit_reason(inter, "drag all"))
        if not moved and not failed:
            return await inter.followup.send(embed=ui.error_card(f"Nobody else is in voice (everyone is in {to.mention})."))
        lines = [f"{ui.icon('cz_people', '👥')}  **{moved}** people  ›  {to.mention}"]
        if failed:
            lines.append(f"-# {failed} couldn't be moved (missing permission)")
        await inter.followup.send(embed=ui.done_card("cz_move", "🧲", "Dragged Everyone", lines, inter.user),
                                  allowed_mentions=discord.AllowedMentions.none())

    @voice_g.command(name="disconnect", description="Disconnect a member from voice")
    async def v_disconnect(inter: discord.Interaction, member: discord.Member):
        await voice_edit(inter, member, "move_members", "📴 Disconnected", voice_channel=None)

    async def vc_lock(inter, channel, lock):
        """Lock = hide the VC from everyone else; the people inside get a temporary role that can
        talk, stream, watch and chat. Unlock = old permissions back, role deleted. (vclock.py)"""
        import vclock
        if not await need(inter, manage_channels=True):
            return
        if channel is None and inter.user.voice:
            channel = inter.user.voice.channel
        if channel is None:
            return await reply(inter, "❌ Join a voice channel or pick one in the command.", ephemeral=True)
        await inter.response.defer()
        ok, result = await (vclock.lock(channel, inter.user) if lock else vclock.unlock(channel, inter.user))
        await inter.followup.send(embed=vclock.card(ok, result, inter.user, locking=lock),
                                  allowed_mentions=discord.AllowedMentions.none())
        if ok:
            await log_embed(inter.guild, discord.Embed(
                title="VC locked" if lock else "VC unlocked",
                description=f"{channel.mention} by {inter.user.mention}", color=COLORS["note"]))

    @voice_g.command(name="lock", description="Lock your VC: hidden from everyone else, people inside keep full access")
    @app_commands.describe(channel="Voice channel (empty = the one you're in)")
    async def v_lock(inter: discord.Interaction,
                     channel: Optional[Union[discord.VoiceChannel, discord.StageChannel]] = None):
        await vc_lock(inter, channel, True)

    @voice_g.command(name="unlock", description="Unlock a VC: everyone can see and join again")
    @app_commands.describe(channel="Voice channel (empty = the one you're in)")
    async def v_unlock(inter: discord.Interaction,
                       channel: Optional[Union[discord.VoiceChannel, discord.StageChannel]] = None):
        await vc_lock(inter, channel, False)

    # ===================================================== /jail and /quarantine ====
    # jail       = member only sees the jail channel (set with /mod jailchannel)
    # quarantine = member sees NO channel at all (role is created automatically)
    # In both cases their roles are saved and given back on release.
    LOCKS = {
        "jailed": {"role_key": "jail_role", "action": "jail", "undo": "unjail", "word": "jailed"},
        "quarantined": {"role_key": "quarantine_role", "action": "quarantine", "undo": "unquarantine",
                        "word": "quarantined"},
    }

    async def ensure_quarantine_role(inter):
        guild = inter.guild
        role = get_role(guild, "quarantine_role")
        if role is not None:
            return role
        role = await guild.create_role(name="Quarantined", permissions=discord.Permissions.none(),
                                       reason=audit_reason(inter, "quarantine role"))
        for ch in guild.channels:
            if isinstance(ch, discord.CategoryChannel) or ch.category is None or not ch.permissions_synced:
                try:
                    await ch.set_permissions(role, view_channel=False, reason="quarantine setup")
                except (discord.Forbidden, discord.HTTPException):
                    pass
        cfg(guild.id)["quarantine_role"] = role.id
        await save_cfg(guild.id)
        return role

    async def release(guild, member, kind, reason):
        info = LOCKS[kind]
        role = get_role(guild, info["role_key"])
        saved = await run(store.pop_locked, kind, guild.id, member.id)
        if role and role in member.roles:
            await member.remove_roles(role, reason=reason)
        give = [guild.get_role(r) for r in (saved or [])]
        give = [r for r in give if r and r < guild.me.top_role and not r.managed]
        if give:
            await member.add_roles(*give, reason=reason)
        await run(store.close_timed, guild.id, member.id, info["action"])

    async def lock_up(inter, member, kind, duration, reason):
        info = LOCKS[kind]
        if not await need(inter, moderate_members=True):
            return
        seconds = None
        if duration:
            seconds = parse_duration(duration)
            if seconds is None:
                return await reply(inter, "❌ Use a duration like `1h` or `1d`.", ephemeral=True)
        err = hierarchy_error(inter, member)
        if err:
            return await reply(inter, f"❌ {err}", ephemeral=True)
        if await run(store.is_locked, kind, inter.guild.id, member.id):
            return await reply(inter, f"❌ {member.mention} is already {info['word']}.", ephemeral=True)
        await inter.response.defer()
        try:
            if kind == "quarantined":
                role = await ensure_quarantine_role(inter)
            else:
                role = get_role(inter.guild, "jail_role")
                if role is None:
                    return await reply(inter, "❌ No jail set up yet. An admin can run `/mod jailchannel`.",
                                       ephemeral=True)
        except (discord.Forbidden, discord.HTTPException) as exc:
            return await reply(inter, f"❌ Couldn't create the role: {exc}", ephemeral=True)
        err = role_error_bot(inter.guild, role)
        if err:
            return await reply(inter, f"❌ {err}", ephemeral=True)
        me_top = inter.guild.me.top_role
        removable = [r for r in member.roles if not r.is_default() and not r.managed and r < me_top]
        try:
            await run(store.save_locked, kind, inter.guild.id, member.id, [r.id for r in removable])
            if removable:
                await member.remove_roles(*removable, reason=audit_reason(inter, info["action"]))
            await member.add_roles(role, reason=audit_reason(inter, info["action"]))
            if member.voice and member.voice.channel:
                await member.move_to(None, reason=info["word"])
        except (discord.Forbidden, discord.HTTPException) as exc:
            await run(store.pop_locked, kind, inter.guild.id, member.id)
            return await reply(inter, f"❌ Couldn't do that: {exc}", ephemeral=True)
        await record(inter, info["action"], member, reason,
                     f"Duration: **{fmt_duration(seconds)}**" if seconds else "Until released",
                     time.time() + seconds if seconds else None)

    async def unlock_member(inter, member, kind):
        info = LOCKS[kind]
        if not await need(inter, moderate_members=True):
            return
        if not await run(store.is_locked, kind, inter.guild.id, member.id):
            return await reply(inter, f"❌ {member.mention} isn't {info['word']}\n-# Nothing to release.", ephemeral=True)
        await inter.response.defer()
        try:
            await release(inter.guild, member, kind, audit_reason(inter, info["undo"]))
        except (discord.Forbidden, discord.HTTPException) as exc:
            return await reply(inter, f"❌ Couldn't release: {exc}", ephemeral=True)
        await record(inter, info["undo"], member, f"Released ({info['undo']})", dm=False)

    @tree.command(name="quarantine", description="Quarantine a member: they can't see any channel")
    @app_commands.describe(duration="Optional, like 1h or 1d. Empty = until /unquarantine")
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    async def quarantine(inter: discord.Interaction, member: discord.Member, duration: Optional[str] = None,
                         reason: app_commands.Range[str, 1, 400] = "No reason given"):
        await lock_up(inter, member, "quarantined", duration, reason)

    @tree.command(name="unquarantine", description="Release a member from quarantine (their roles come back)")
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    async def unquarantine(inter: discord.Interaction, member: discord.Member):
        await unlock_member(inter, member, "quarantined")

    # ============================================================= /warnrules ====
    # One command: shows the rules (same neon look as /mod setup) with Edit and Reset buttons.
    class WarnRulesPanel(discord.ui.View):
        def __init__(self, owner):
            super().__init__(timeout=600)
            self.owner = owner
            edit = discord.ui.Button(label="Edit rules", style=discord.ButtonStyle.primary,
                                     emoji=ui.emoji("cz_pencil", "✏️"))
            edit.callback = self.edit
            reset = discord.ui.Button(label="Reset to default", style=discord.ButtonStyle.danger,
                                      emoji=ui.emoji("cz_reset", "♻️"))
            reset.callback = self.reset
            self.add_item(edit)
            self.add_item(reset)

        def embed(self, guild):
            c = cfg(guild.id)
            body = [f"{ui.icon('cz_warn', '⚖️')}  **{ui.fancy('Warn Rules')}**",
                    f"-# {ui.tiny('automatic punishment when warnings add up')}", "",
                    rules_text(c), "",
                    f"{ui.icon('cz_timer', '⏳')}  Warnings expire after  `{c['warn_expiry_days']}` days",
                    "-# Press **Edit rules** to change them  ·  write one rule per line like `3 timeout 1h`"]
            return ui.footer(discord.Embed(description="\n".join(body), color=ui.BLUE), "CHILL ZONE  •  Warn Rules")

        async def interaction_check(self, inter):
            if inter.user.id == self.owner:
                return True
            await inter.response.send_message(embed=ui.error_card("Run /warnrules to open your own panel."),
                                              ephemeral=True)
            return False

        async def redraw(self, inter):
            await inter.response.edit_message(embed=self.embed(inter.guild), view=self)

        async def edit(self, inter):
            await inter.response.send_modal(WarnRulesModal(self, cfg(inter.guild.id)))

        async def reset(self, inter):
            conf = cfg(inter.guild.id)
            conf["warn_rules"] = json.loads(json.dumps(DEFAULT_WARN_RULES))
            conf["warn_expiry_days"] = DEFAULT_WARN_EXPIRY_DAYS
            await save_cfg(inter.guild.id)
            await self.redraw(inter)
            await inter.followup.send(embed=ui.done_card("cz_reset", "♻️", "Warn Rules Reset", [
                "-# Back to 3 → timeout 1h  ·  5 → timeout 1d  ·  7 → kick"], inter.user,
                foot="CHILL ZONE  •  Warn Rules"), ephemeral=True)

    @tree.command(name="warnrules", description="See and edit what happens automatically after X warnings")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    async def warnrules(inter: discord.Interaction):
        if not await need_admin(inter):
            return
        panel = WarnRulesPanel(inter.user.id)
        await inter.response.send_message(embed=panel.embed(inter.guild), view=panel, ephemeral=True)

    # =================================================================== /mod ====
    async def set_value(inter, key, value, text):
        if not await need_admin(inter):
            return
        cfg(inter.guild.id)[key] = value
        await save_cfg(inter.guild.id)
        await reply(inter, text, ephemeral=True)

    @mod_g.command(name="logchannel", description="Channel for moderation logs")
    async def mod_logchannel(inter: discord.Interaction, channel: discord.TextChannel):
        await set_value(inter, "log_channel", channel.id, f"📜 Mod log channel set\n{channel.mention}\n-# Every warn, ban, timeout and AutoMod action is posted there")

    @mod_g.command(name="staffrole", description="Role that can warn, mute, timeout, kick and purge")
    async def mod_staffrole(inter: discord.Interaction, role: discord.Role):
        await set_value(inter, "staff_role", role.id,
                        f"🛡️ Staff role set\n{role.mention}\n-# Can warn, mute, timeout, kick and purge  ·  "
                        "Server Settings → Integrations lets this role see the mod commands")

    @mod_g.command(name="adminrole", description="Role that can use every moderation command")
    async def mod_adminrole(inter: discord.Interaction, role: discord.Role):
        if inter.guild and inter.user.id != inter.guild.owner_id:
            return await reply(inter, "❌ Only the server owner can set the admin role.", ephemeral=True)
        await set_value(inter, "admin_role", role.id, f"👑 Admin role set\n{role.mention}\n-# Can use every moderation command")

    @mod_g.command(name="appealchannel", description="Where punished members can appeal")
    async def mod_appealchannel(inter: discord.Interaction, channel: discord.TextChannel):
        await set_value(inter, "appeal_channel", channel.id, f"📨 Appeal channel set\n{channel.mention}\n-# Punished members appeal there  ·  staff press Approve or Reject")

    @mod_g.command(name="dm", description="DM members when they are punished")
    @app_commands.choices(state=SWITCH)
    async def mod_dm(inter: discord.Interaction, state: app_commands.Choice[str]):
        on = state.value == "on"
        await set_value(inter, "dm", on, f"✉️ Punishment DMs {'ON' if on else 'OFF'}\n" +
                        ("-# Punished members get a DM with the reason, case number and appeal button" if on else
                         "-# Members are punished without a DM"))

    @mod_g.command(name="enable", description="Turn the moderation commands on")
    async def mod_enable(inter: discord.Interaction):
        await set_value(inter, "enabled", True, "✅ Moderation is ON\n-# All moderation commands work again")

    @mod_g.command(name="disable", description="Turn the moderation commands off")
    async def mod_disable(inter: discord.Interaction):
        await set_value(inter, "enabled", False, "🚫 Moderation is OFF\n-# Mod commands are paused  ·  `/mod enable` turns them back on")

    @mod_g.command(name="reset", description="Reset all moderation settings (cases are kept)")
    async def mod_reset(inter: discord.Interaction):
        if inter.guild and inter.user.id != inter.guild.owner_id:
            return await reply(inter, "❌ Only the server owner can reset settings.", ephemeral=True)
        await run(store.delete_settings, inter.guild.id)
        settings_cache.pop(inter.guild.id, None)
        await reply(inter, "♻️ Moderation settings reset\n-# Cases, notes and warnings are kept", ephemeral=True)

    # =============================================================== /automod ====
    def am(guild_id):
        return cfg(guild_id)["automod"]

    def am_info(key):
        if key == "massjoin":
            return AM_FILTERS["massjoin"]
        return AM_FILTERS.get(key, ("cz_robot", "🤖", key.title(), "", []))

    async def am_set(inter, key, on, **updates):
        """Switch one AutoMod filter (or a setting) and answer with a neon card.
        It's the same switch as in /automod setup, so both always match."""
        if not await need_admin(inter):
            return
        a = am(inter.guild.id)
        for k, value in updates.items():
            if isinstance(value, dict):
                a[k].update({kk: v for kk, v in value.items() if v is not None})
            else:
                a[k] = value
        await save_cfg(inter.guild.id)
        await inter_send_card(inter, FilterCard(inter.guild, key, inter.user.id))

    def onoff(v):
        return "ON" if v else "OFF"

    @automod_g.command(name="toggle", description="Turn AutoMod on or off")
    @app_commands.choices(state=SWITCH)
    async def am_toggle(inter: discord.Interaction, state: app_commands.Choice[str]):
        if not await need_admin(inter):
            return
        on = state.value == "on"
        a = am(inter.guild.id)
        a["enabled"] = on
        await save_cfg(inter.guild.id)
        active = sum(1 for k in AM_FILTERS if a[k].get("on"))
        await ui.send_view(inter, ui.neon_view(inter.guild, "cz_robot", "🤖", "AutoMod",
            "checking messages" if on else "paused, nothing is checked", [
                ui.onoff_row("cz_robot", "🤖", "AutoMod", on) + "\n" +
                ui.row("cz_list", "📋", "Filters on", f"{active} / {len(AM_FILTERS)}") + "\n" +
                ui.row("cz_gavel", "🔨", "Action", am_action_text(a))],
            footer=f"Changed by {inter.user.name}  ·  /automod status shows every filter",
            color=ui.GREEN if on else ui.RED), ephemeral=True)

    @automod_g.command(name="status", description="Show the AutoMod setup")
    async def am_status(inter: discord.Interaction):
        if not await need_admin(inter):
            return
        a = am(inter.guild.id)
        act = next((o for o in AM_ACTIONS if o[0] == a["action"]), None)
        act_text = f"{ui.icon(act[3], act[4])} {act[1]}" if act else f"`{a['action']}`"
        if a["action"] == "timeout":
            act_text += f" · `{a['timeout_minutes']} min`"
        on_rows, off_names = [], []
        for key, (icon, fb, name, _, _) in AM_FILTERS.items():
            if a[key].get("on"):
                detail = _am_detail(key, a)
                on_rows.append(f"{ui.icon(icon, fb)}  **{name}**" + (f"  ›  `{detail}`" if detail else ""))
            else:
                off_names.append(f"{ui.icon(icon, fb)} {name}")
        ign = ([f"<@&{r}>" for r in a["whitelist_roles"]] + [f"<#{c}>" for c in a["whitelist_channels"]] +
               [f"<@{u}>" for u in a.get("whitelist_users", [])])
        blocks = [ui.onoff_row("cz_robot", "🤖", "AutoMod", a["enabled"]),
                  f"{ui.icon('cz_gavel', '🔨')}  **Action**  ›  {act_text}",
                  None,
                  f"{ui.icon('cz_on', '🟢')}  **{ui.fancy('On')}**  ·  `{len(on_rows)}`\n" + ("\n".join(on_rows) or "-# nothing yet"),
                  None,
                  f"{ui.icon('cz_off', '🔴')}  **{ui.fancy('Off')}**  ·  `{len(off_names)}`\n" + ("-# " + "  ·  ".join(off_names) if off_names else "-# none"),
                  None,
                  ui.row("cz_badword", "🤬", "Blocked words", len(a["words"])) + "\n" +
                  ui.row("cz_link", "🔗", "Blocked sites", len(a["domains"])) + "\n" +
                  f"{ui.icon('cz_list', '✅')}  **Ignored**  ›  " + (" ".join(ign)[:300] if ign else "`nobody`")]
        await ui.send_view(inter, ui.neon_view(inter.guild, "cz_robot", "🤖", "AutoMod Status", "every filter at a glance",
                                               blocks, footer="Tap a filter command like /automod antispam to change it  ·  or /automod setup"),
                           ephemeral=True)

    @automod_g.command(name="antispam", description="Too many messages too fast")
    @app_commands.choices(state=SWITCH)
    async def am_antispam(inter: discord.Interaction, state: app_commands.Choice[str],
                          messages: Optional[app_commands.Range[int, 3, 30]] = None,
                          seconds: Optional[app_commands.Range[int, 2, 60]] = None):
        on = state.value == "on"
        await am_set(inter, "antispam", on, antispam={"on": on, "messages": messages, "seconds": seconds})

    @automod_g.command(name="antilink", description="Delete messages with links")
    @app_commands.choices(state=SWITCH)
    async def am_antilink(inter: discord.Interaction, state: app_commands.Choice[str]):
        on = state.value == "on"
        await am_set(inter, "antilink", on, antilink={"on": on})

    @automod_g.command(name="antiinvite", description="Delete Discord invite links")
    @app_commands.choices(state=SWITCH)
    async def am_antiinvite(inter: discord.Interaction, state: app_commands.Choice[str]):
        on = state.value == "on"
        await am_set(inter, "antiinvite", on, antiinvite={"on": on})

    @automod_g.command(name="antimention", description="Too many mentions in one message")
    @app_commands.choices(state=SWITCH)
    async def am_antimention(inter: discord.Interaction, state: app_commands.Choice[str],
                             limit: Optional[app_commands.Range[int, 2, 50]] = None):
        on = state.value == "on"
        await am_set(inter, "antimention", on, antimention={"on": on, "limit": limit})

    @automod_g.command(name="anticaps", description="Messages that are mostly CAPITAL LETTERS")
    @app_commands.choices(state=SWITCH)
    async def am_anticaps(inter: discord.Interaction, state: app_commands.Choice[str],
                          percent: Optional[app_commands.Range[int, 50, 100]] = None):
        on = state.value == "on"
        await am_set(inter, "anticaps", on, anticaps={"on": on, "percent": percent})

    @automod_g.command(name="badwords", description="Turn the bad-word filter on or off (words: /blacklist)")
    @app_commands.choices(state=SWITCH)
    async def am_badwords(inter: discord.Interaction, state: app_commands.Choice[str]):
        on = state.value == "on"
        await am_set(inter, "badwords", on, badwords={"on": on})

    @automod_g.command(name="duplicate", description="The same message sent again and again")
    @app_commands.choices(state=SWITCH)
    async def am_duplicate(inter: discord.Interaction, state: app_commands.Choice[str],
                           count: Optional[app_commands.Range[int, 2, 10]] = None):
        on = state.value == "on"
        await am_set(inter, "duplicate", on, duplicate={"on": on, "count": count})

    @automod_g.command(name="emoji", description="Too many emojis in one message")
    @app_commands.choices(state=SWITCH)
    async def am_emoji(inter: discord.Interaction, state: app_commands.Choice[str],
                       limit: Optional[app_commands.Range[int, 3, 50]] = None):
        on = state.value == "on"
        await am_set(inter, "emoji", on, emoji={"on": on, "limit": limit})

    @automod_g.command(name="attachments", description="Block risky file types (.exe, .bat ...)")
    @app_commands.describe(blocked="Comma-separated extensions, e.g. .exe,.bat,.apk (empty = keep current)")
    @app_commands.choices(state=SWITCH)
    async def am_attachments(inter: discord.Interaction, state: app_commands.Choice[str],
                             blocked: Optional[str] = None):
        on = state.value == "on"
        exts = None
        if blocked:
            exts = ["." + e.strip().lstrip(".").lower() for e in blocked.split(",") if e.strip()]
        await am_set(inter, "attachments", on, attachments={"on": on, "blocked": exts})

    @automod_g.command(name="zalgo", description="Glitchy / distorted (zalgo) text")
    @app_commands.choices(state=SWITCH)
    async def am_zalgo(inter: discord.Interaction, state: app_commands.Choice[str]):
        on = state.value == "on"
        await am_set(inter, "zalgo", on, zalgo={"on": on})

    @automod_g.command(name="massjoin", description="Alert the mod-log when many members join quickly")
    @app_commands.choices(state=SWITCH)
    async def am_massjoin(inter: discord.Interaction, state: app_commands.Choice[str],
                          joins: Optional[app_commands.Range[int, 3, 100]] = None,
                          seconds: Optional[app_commands.Range[int, 5, 600]] = None):
        on = state.value == "on"
        await am_set(inter, "massjoin", on, massjoin={"on": on, "joins": joins, "seconds": seconds})

    @automod_g.command(name="action", description="What happens to someone who breaks a filter")
    @app_commands.describe(action="The message is always deleted, then this happens",
                           minutes="Timeout length in minutes (only for timeout)")
    @app_commands.choices(action=[choice("🗑️ Delete only", "delete"), choice("⚠️ Delete + Warn", "warn"),
                                  choice("⏱️ Delete + Timeout", "timeout"), choice("👢 Delete + Kick", "kick")])
    async def am_action(inter: discord.Interaction, action: app_commands.Choice[str],
                        minutes: Optional[app_commands.Range[int, 1, 40320]] = None):
        if not await need_admin(inter):
            return
        a = am(inter.guild.id)
        a["action"] = action.value
        if minutes:
            a["timeout_minutes"] = minutes
        await save_cfg(inter.guild.id)
        act = next(o for o in AM_ACTIONS if o[0] == action.value)
        rows = [f"{ui.icon(act[3], act[4])}  **Action**  ›  `{act[1]}`"]
        if action.value == "timeout":
            rows.append(ui.row("cz_timer", "⏱️", "Timeout", f"{a['timeout_minutes']} min"))
        rows.append(ui.onoff_row("cz_robot", "🤖", "AutoMod", a["enabled"]))
        await ui.send_view(inter, ui.neon_view(inter.guild, "cz_gavel", "🔨", "AutoMod Action", act[2],
                                               ["\n".join(rows)], footer=f"Changed by {inter.user.name}  ·  filters can have their own punishment in Edit settings"),
                           ephemeral=True)

    # ---------------------------------------- /whitelist and /blacklist (panels) --
    class WhitelistPanel(discord.ui.View):
        """Pick the roles, channels and members AutoMod ignores. Saved the moment you pick."""
        def __init__(self, guild, owner):
            super().__init__(timeout=600)
            self.owner = owner
            a = am(guild.id)
            roles = discord.ui.RoleSelect(placeholder="🎭 Roles AutoMod ignores…", min_values=0, max_values=25,
                                          default_values=[discord.Object(id=i) for i in a["whitelist_roles"][:25]])
            chans = discord.ui.ChannelSelect(placeholder="#️⃣ Channels AutoMod ignores…", min_values=0,
                                             max_values=25, channel_types=[discord.ChannelType.text,
                                                                           discord.ChannelType.news],
                                             default_values=[discord.Object(id=i)
                                                             for i in a["whitelist_channels"][:25]])
            users = discord.ui.UserSelect(placeholder="👤 Members AutoMod ignores…", min_values=0, max_values=25,
                                          default_values=[discord.Object(id=i)
                                                          for i in a.get("whitelist_users", [])[:25]])
            for sel, key in ((roles, "whitelist_roles"), (chans, "whitelist_channels"), (users, "whitelist_users")):
                sel.callback = self.saver(key)
                self.add_item(sel)

        @staticmethod
        def embed(guild):
            a = am(guild.id)
            def show(items, fmt):
                return " ".join(fmt.format(i) for i in items) if items else "`none`"
            body = [f"{ui.icon('cz_list', '✅')}  **{ui.fancy('AutoMod Whitelist')}**",
                    f"-# {ui.tiny('automod never touches these')}", "",
                    f"{ui.icon('cz_crown', '🎭')}  **Roles**\n{show(a['whitelist_roles'], '<@&{}>')}",
                    f"{ui.icon('cz_hash', '#️⃣')}  **Channels**\n{show(a['whitelist_channels'], '<#{}>')}",
                    f"{ui.icon('cz_user', '👤')}  **Members**\n{show(a.get('whitelist_users', []), '<@{}>')}",
                    "", "-# Pick from the menus below  ·  saved instantly"]
            return ui.footer(discord.Embed(description="\n".join(body)[:4000], color=ui.BLUE),
                             "CHILL ZONE  •  AutoMod")

        async def interaction_check(self, inter):
            if inter.user.id == self.owner:
                return True
            await inter.response.send_message(embed=ui.error_card("Run /whitelist to open your own panel."),
                                              ephemeral=True)
            return False

        def saver(self, key):
            async def callback(inter):
                values = [int(v) for v in inter.data.get("values", [])]
                a = am(inter.guild.id)
                a.setdefault(key, [])
                a[key] = values
                await save_cfg(inter.guild.id)
                await inter.response.edit_message(embed=self.embed(inter.guild), view=self)
            return callback

    # /whitelist lives in security.py now: one member, tick Anti-Nuke / Raid / Spam / Bot / AutoMod.
    # AutoMod's ignored roles and channels are set in /automod setup.

    def clean_value(key, value):
        value = value.strip().lower()
        if key == "domains":
            value = re.sub(r"^https?://", "", value).split("/")[0].removeprefix("www.")
        return value

    class WordsModal(discord.ui.Modal):
        def __init__(self, panel, key):
            word = key == "words"
            super().__init__(title="Block words" if word else "Block websites", timeout=600)
            self.panel, self.key = panel, key
            self.box = discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=1000,
                                            placeholder="word1, word2, word3" if word else "badsite.com, scam.xyz")
            self.add_item(discord.ui.Label(
                text="Words to block" if word else "Websites to block",
                description="Separate them with commas or new lines", component=self.box))

        async def on_submit(self, inter):
            items = am(inter.guild.id)[self.key]
            added = []
            for raw in re.split(r"[,\n]", self.box.value or ""):
                value = clean_value(self.key, raw)
                if value and value not in items and len(items) < 500:
                    items.append(value)
                    added.append(value)
            await save_cfg(inter.guild.id)
            await inter.response.edit_message(embed=self.panel.embed(inter.guild), view=self.panel.rebuild(inter.guild))
            label = "word(s)" if self.key == "words" else "website(s)"
            await inter.followup.send(embed=ui.done_card("cz_block", "🚫", "Blacklist Updated", [
                f"{ui.icon('cz_ok', '✅')}  Blocked {len(added)} new {label}",
                "-# " + ", ".join(f"`{v}`" for v in added[:20]) if added else "-# They were already blocked"],
                inter.user, ui.GREEN, "CHILL ZONE  •  AutoMod"), ephemeral=True)

    class BlacklistPanel(discord.ui.View):
        """Blocked words and websites, with add / remove and the Bad Words switch."""
        def __init__(self, guild, owner):
            super().__init__(timeout=600)
            self.owner = owner
            self.rebuild(guild)

        def rebuild(self, guild):
            self.clear_items()
            a = am(guild.id)
            on = a["badwords"]["on"]
            for label, style, emoji, cb, row in (
                    ("Add words", discord.ButtonStyle.primary, ui.emoji("cz_badword", "🤬"), self.add_words, 0),
                    ("Add websites", discord.ButtonStyle.primary, ui.emoji("cz_link", "🔗"), self.add_sites, 0),
                    ("Bad Words filter " + ("ON" if on else "OFF"),
                     discord.ButtonStyle.success if on else discord.ButtonStyle.secondary,
                     ui.emoji("cz_on" if on else "cz_off", "🟢" if on else "🔴"), self.flip, 0)):
                b = discord.ui.Button(label=label, style=style, emoji=emoji, row=row)
                b.callback = cb
                self.add_item(b)
            for key, holder, row in (("words", "🗑️ Unblock words…", 1), ("domains", "🗑️ Unblock websites…", 2)):
                items = a[key][:25]
                if not items:
                    continue
                sel = discord.ui.Select(placeholder=holder, min_values=1, max_values=len(items), row=row,
                                        options=[discord.SelectOption(label=v[:100], value=v[:100]) for v in items])
                sel.callback = self.remover(key, sel)
                self.add_item(sel)
            return self

        @staticmethod
        def embed(guild):
            a = am(guild.id)
            def show(items):
                if not items:
                    return "`none yet`"
                text = "  ".join(f"`{v}`" for v in items[:60])
                return text + (f"  … +{len(items) - 60} more" if len(items) > 60 else "")
            body = [f"{ui.icon('cz_block', '🚫')}  **{ui.fancy('AutoMod Blacklist')}**",
                    f"-# {ui.tiny('messages with these are deleted')}", "",
                    f"{ui.icon('cz_badword', '🤬')}  **Blocked words** · `{len(a['words'])}`  ┃  filter "
                    f"{ui.state(a['badwords']['on'])}\n{show(a['words'])}", "",
                    f"{ui.icon('cz_link', '🔗')}  **Blocked websites** · `{len(a['domains'])}`\n{show(a['domains'])}",
                    "", f"{ui.icon('cz_robot', '🤖')}  AutoMod  ┃  {ui.state(a['enabled'])}"]
            if not a["enabled"]:
                body.append("-# AutoMod itself is OFF  ·  turn it on with `/automod toggle`")
            return ui.footer(discord.Embed(description="\n".join(body)[:4000], color=ui.BLUE),
                             "CHILL ZONE  •  AutoMod")

        async def interaction_check(self, inter):
            if inter.user.id == self.owner:
                return True
            await inter.response.send_message(embed=ui.error_card("Run /blacklist to open your own panel."),
                                              ephemeral=True)
            return False

        async def add_words(self, inter):
            await inter.response.send_modal(WordsModal(self, "words"))

        async def add_sites(self, inter):
            await inter.response.send_modal(WordsModal(self, "domains"))

        async def flip(self, inter):
            a = am(inter.guild.id)
            a["badwords"]["on"] = not a["badwords"]["on"]
            await save_cfg(inter.guild.id)
            await inter.response.edit_message(embed=self.embed(inter.guild), view=self.rebuild(inter.guild))

        def remover(self, key, sel):
            async def callback(inter):
                items = am(inter.guild.id)[key]
                for v in sel.values:
                    if v in items:
                        items.remove(v)
                await save_cfg(inter.guild.id)
                await inter.response.edit_message(embed=self.embed(inter.guild), view=self.rebuild(inter.guild))
            return callback

    @tree.command(name="blockedwords", description="Blocked words and websites (AutoMod): add, remove, switch on")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    async def am_blacklist(inter: discord.Interaction):
        if not await need_admin(inter):
            return
        panel = BlacklistPanel(inter.guild, inter.user.id)
        await inter.response.send_message(embed=panel.embed(inter.guild), view=panel, ephemeral=True)

    bot._cz_open_word_blacklist = am_blacklist.callback

    # ================== /automod setup : premium AutoMod Center panel ==================
    import cz_ui as ui
    ui.bind(bot)

    # key -> neon emoji, fallback, name, subtitle, number fields [(field, label, hint, low, high)]
    AM_FILTERS = {
        "anticaps":    ("cz_caps", "🔠", "Anti Caps", "Messages that are mostly CAPITAL LETTERS",
                        [("percent", "Caps percent", "Message is removed when this % of letters are capitals", 50, 100)]),
        "antiinvite":  ("cz_invite", "📨", "Anti Invite", "Deletes Discord server invite links", []),
        "scam":        ("cz_hook", "🎣", "Anti Scam", "Phishing, fake Nitro, IP grabbers, token stealers", []),
        "antilink":    ("cz_link", "🔗", "Anti Link", "Deletes messages with website links", []),
        "antimention": ("cz_mention", "📢", "Anti Mention", "Too many @mentions in one message",
                        [("limit", "Max mentions", "This many mentions in one message is removed", 2, 50)]),
        "everyone":    ("cz_megaphone", "📣", "Anti Everyone", "@everyone / @here from members who can't ping", []),
        "antispam":    ("cz_spam", "💬", "Anti Spam", "Too many messages too fast",
                        [("messages", "Messages", "How many messages...", 3, 30),
                         ("seconds", "Seconds", "...inside this many seconds counts as spam", 2, 60)]),
        "attachments": ("cz_clip", "📎", "Attachments", "Blocks risky file types (.exe, .bat ...)", []),
        "badwords":    ("cz_badword", "🤬", "Bad Words", "Deletes messages with your blocked words", []),
        "duplicate":   ("cz_copy", "📑", "Duplicate", "The same message sent again and again",
                        [("count", "Repeats", "Same message this many times in a row is removed", 2, 10)]),
        "emoji":       ("cz_smile", "😀", "Emoji Spam", "Too many emojis in one message",
                        [("limit", "Max emojis", "This many emojis in one message is removed", 3, 50)]),
        "massjoin":    ("cz_people", "👥", "Mass Join", "Alerts the mod-log when many members join fast",
                        [("joins", "Joins", "How many joins...", 3, 100),
                         ("seconds", "Seconds", "...inside this many seconds sends the alert", 5, 600)]),
        "charspam":    ("cz_chars", "🔤", "Char Spam", "The same letter over and over (aaaaaaa)",
                        [("limit", "Repeat limit", "This many of the same character in a row is removed", 5, 50)]),
        "zalgo":       ("cz_zalgo", "👾", "Zalgo", "Glitchy, distorted text", []),
    }
    AM_ACTIONS = [   # value, label, subtitle, neon emoji, fallback
        ("delete", "Delete only", "Just removes the message", "cz_error", "🗑️"),
        ("warn", "Delete + Warn", "Removes it and gives a warning (warn rules apply)", "cz_warn", "⚠️"),
        ("timeout", "Delete + Timeout", "Removes it and mutes the member", "cz_timer", "⏱️"),
        ("kick", "Delete + Kick", "Removes it and kicks the member", "cz_people", "👢"),
        ("ban", "Delete + Ban", "Removes it and bans the member", "cz_gavel", "🔨"),
    ]

    def am_detail(key, a):
        base = _am_detail(key, a)
        own = a[key].get("action") if key != "massjoin" else None
        if own:
            label = next((o[1] for o in AM_ACTIONS if o[0] == own), own)
            return (base + " · " if base else "") + label
        return base

    def _am_detail(key, a):
        f = a[key]
        if key == "charspam":
            return f"{f['limit']}x"
        if key == "anticaps":
            return f"{f['percent']}% caps"
        if key == "antimention":
            return f"max {f['limit']}"
        if key == "antispam":
            return f"{f['messages']} msgs / {f['seconds']}s"
        if key == "duplicate":
            return f"{f['count']} in a row"
        if key == "emoji":
            return f"max {f['limit']}"
        if key == "massjoin":
            return f"{f['joins']} joins / {f['seconds']}s"
        if key == "badwords":
            return f"{len(a['words'])} words"
        if key == "attachments":
            return f"{len(f['blocked'])} file types"
        if key == "antilink":
            bits = []
            if a["domains"]:
                bits.append(f"+{len(a['domains'])} blocked")
            if a.get("allowed_domains"):
                bits.append(f"{len(a['allowed_domains'])} allowed")
            return " · ".join(bits)
        return ""

    def am_action_text(a):
        label = next((o[1] for o in AM_ACTIONS if o[0] == a["action"]), a["action"])
        return label + (f" · {a['timeout_minutes']} min" if a["action"] == "timeout" else "")

    class FilterModal(discord.ui.Modal):
        def __init__(self, panel, key, guild_id):
            e, f, name, sub, fields = AM_FILTERS[key]
            super().__init__(title=name, timeout=600)
            self.panel, self.key, self.fields = panel, key, fields
            a = am(guild_id)
            self.status = discord.ui.RadioGroup(options=[
                discord.RadioGroupOption(label="On", value="on", description="Filter is active", default=a[key]["on"]),
                discord.RadioGroupOption(label="Off", value="off", description="Filter is paused", default=not a[key]["on"]),
            ])
            self.add_item(discord.ui.Label(text="Status", description=sub, component=self.status))
            self.boxes = []
            for field, label, hint, low, high in fields:
                box = discord.ui.TextInput(default=str(a[key][field]), max_length=4, placeholder=f"{low} - {high}")
                self.boxes.append(box)
                self.add_item(discord.ui.Label(text=label, description=hint, component=box))
            self.text = None
            if key == "badwords":
                self.text = discord.ui.TextInput(style=discord.TextStyle.paragraph, required=False, max_length=3000,
                                                 default=", ".join(a["words"]) or None, placeholder="word1, word2, word3")
                self.add_item(discord.ui.Label(text="Blocked words", description="Comma separated  •  this replaces the whole list",
                                               component=self.text))
            elif key == "attachments":
                self.text = discord.ui.TextInput(required=False, max_length=400,
                                                 default=", ".join(a["attachments"]["blocked"]) or None,
                                                 placeholder=".exe, .bat, .apk")
                self.add_item(discord.ui.Label(text="Blocked file types", description="Comma separated extensions",
                                               component=self.text))
            elif key == "antilink":
                self.text = discord.ui.TextInput(style=discord.TextStyle.paragraph, required=False, max_length=2000,
                                                 default=", ".join(a["domains"]) or None, placeholder="badsite.com, scam.gg")
                self.add_item(discord.ui.Label(text="Always-blocked websites",
                                               description="Removed even when Anti Link is off  •  comma separated",
                                               component=self.text))
            self.allowed = None
            if key in ("antilink", "scam"):
                self.allowed = discord.ui.TextInput(style=discord.TextStyle.paragraph, required=False, max_length=2000,
                                                    default=", ".join(a.get("allowed_domains", [])) or None,
                                                    placeholder="youtube.com, spotify.com, tenor.com")
                self.add_item(discord.ui.Label(text="Allowed websites",
                                               description="Never removed by Anti Link or Anti Scam  •  comma separated",
                                               component=self.allowed))
            self.punish = None
            if key != "massjoin":
                own = a[key].get("action")
                self.punish = discord.ui.Select(options=[
                    discord.SelectOption(label="Use the main punishment", value="main", default=not own,
                                         description=f"Now: {am_action_text(a)}"[:100])] + [
                    discord.SelectOption(label=label, value=value, description=sub, default=own == value)
                    for value, label, sub, _, _ in AM_ACTIONS])
                self.add_item(discord.ui.Label(text="Punishment for this filter",
                                               description="Pick a stronger or softer punishment just for this filter",
                                               component=self.punish))

        async def on_submit(self, inter):
            a = am(inter.guild.id)
            new = {}
            try:
                for (field, label, hint, low, high), box in zip(self.fields, self.boxes):
                    new[field] = ui.parse_int(box.value, low, high, label)
            except ValueError as exc:
                return await inter.response.send_message(embed=ui.error_card(str(exc)), ephemeral=True)
            on = (self.status.value or "off") == "on"
            a[self.key]["on"] = on
            a[self.key].update(new)
            if self.text is not None:
                parts = [p.strip().lower() for p in re.split(r"[,\n]", self.text.value or "") if p.strip()]
                if self.key == "badwords":
                    a["words"] = list(dict.fromkeys(parts))[:500]
                elif self.key == "attachments":
                    a["attachments"]["blocked"] = list(dict.fromkeys("." + p.lstrip(".") for p in parts))[:50]
                else:
                    a["domains"] = list(dict.fromkeys(
                        re.sub(r"^https?://", "", p).split("/")[0].removeprefix("www.") for p in parts))[:200]
            if self.allowed is not None:
                parts = [p.strip().lower() for p in re.split(r"[,\n\s]", self.allowed.value or "") if p.strip()]
                a["allowed_domains"] = list(dict.fromkeys(
                    re.sub(r"^https?://", "", p).split("/")[0].removeprefix("www.") for p in parts))[:200]
            if self.punish is not None and self.punish.values:
                choice = self.punish.values[0]
                a[self.key]["action"] = None if choice == "main" else choice
            await save_cfg(inter.guild.id)
            await self.panel.redraw(inter)
            e, f, name, sub, _ = AM_FILTERS[self.key]
            detail = am_detail(self.key, a)
            await inter.followup.send(embed=ui.done_card(e, f, f"{name} {'Enabled' if on else 'Disabled'}", [
                f"{ui.state(on)}" + (f"  ┃  `{detail}`" if detail else ""), "-# " + sub,
                (f"{ui.icon('cz_warn', '⚠️')}  AutoMod itself is OFF: turn it on in the panel." if not a["enabled"] else None)],
                inter.user, ui.GREEN if on else ui.RED, "CHILL ZONE  •  AutoMod Center"), ephemeral=True)

    class AmMinutesModal(discord.ui.Modal):
        def __init__(self, panel, current):
            super().__init__(title="Timeout length", timeout=600)
            self.panel = panel
            self.box = discord.ui.TextInput(default=str(current), max_length=5, placeholder="1 - 40320")
            self.add_item(discord.ui.Label(text="Minutes", description="How long rule breakers stay muted  •  max 40320",
                                           component=self.box))

        async def on_submit(self, inter):
            try:
                mins = ui.parse_int(self.box.value, 1, 40320, "Minutes")
            except ValueError as exc:
                return await inter.response.send_message(embed=ui.error_card(str(exc)), ephemeral=True)
            a = am(inter.guild.id)
            a["action"], a["timeout_minutes"] = "timeout", mins
            await save_cfg(inter.guild.id)
            await self.panel.redraw(inter)
            await inter.followup.send(embed=ui.done_card("cz_timer", "⏱️", "AutoMod Action Set",
                                                         [f"{ui.icon('cz_gavel', '🔨')}  `Delete + Timeout · {mins} min`"],
                                                         inter.user, foot="CHILL ZONE  •  AutoMod Center"), ephemeral=True)

    class FilterCard(discord.ui.LayoutView):
        """One AutoMod filter: status, its setting, punishment. ON/OFF and Edit right here."""
        def __init__(self, guild, key, user_id):
            super().__init__(timeout=600)
            self.guild, self.key, self.user_id = guild, key, user_id
            self.build()

        def build(self):
            self.clear_items()
            a = am(self.guild.id)
            e, f, name, sub, fields = am_info(self.key)
            on = bool(a[self.key].get("on"))
            box = discord.ui.Container(accent_colour=ui.GREEN if on else ui.RED)
            tog = make_button("ON" if on else "OFF", discord.ButtonStyle.success if on else discord.ButtonStyle.secondary,
                              self.flip, ui.emoji("cz_on" if on else "cz_off", "🟢" if on else "🔴"))
            box.add_item(discord.ui.Section(discord.ui.TextDisplay(
                f"## {ui.icon(e, f)}  {ui.fancy(name)}\n-# {ui.tiny(sub)}"), accessory=tog))
            box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.large))
            rows = []
            detail = _am_detail(self.key, a) if self.key in AM_FILTERS else ""
            if detail:
                rows.append(ui.row("cz_gauge", "⚙️", "Setting", detail))
            if self.key != "massjoin":
                own = a[self.key].get("action")
                rows.append(ui.row("cz_gavel", "🔨", "Punishment",
                                   next((o[1] for o in AM_ACTIONS if o[0] == own), own) if own else am_action_text(a)))
            rows.append(ui.onoff_row("cz_robot", "🤖", "AutoMod", a["enabled"]))
            box.add_item(discord.ui.TextDisplay("\n".join(rows)))
            if not a["enabled"]:
                box.add_item(discord.ui.TextDisplay(f"-# {ui.icon('cz_warn', '⚠️')} AutoMod itself is OFF, so nothing is checked yet"))
            box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
            btns = [make_button("Edit settings", discord.ButtonStyle.primary, self.edit, ui.emoji("cz_pencil", "✏️"))]
            if not a["enabled"]:
                btns.append(make_button("Turn AutoMod on", discord.ButtonStyle.success, self.master, ui.emoji("cz_on", "🟢")))
            box.add_item(discord.ui.ActionRow(*btns))
            box.add_item(discord.ui.TextDisplay("-# Same switch as in `/automod setup`"))
            self.add_item(box)

        async def interaction_check(self, inter):
            if inter.user.id == self.user_id or has(inter, manage_guild=True):
                return True
            await inter.response.send_message(embed=ui.error_card("You need Manage Server for this."), ephemeral=True)
            return False

        async def redraw(self, inter):
            self.build()
            if inter.response.is_done():
                await inter.edit_original_response(view=self)
            else:
                await inter.response.edit_message(view=self)

        async def flip(self, inter):
            a = am(inter.guild.id)
            a[self.key]["on"] = not a[self.key].get("on")
            await save_cfg(inter.guild.id)
            await self.redraw(inter)

        async def master(self, inter):
            am(inter.guild.id)["enabled"] = True
            await save_cfg(inter.guild.id)
            await self.redraw(inter)

        async def edit(self, inter):
            await inter.response.send_modal(FilterModal(self, self.key, inter.guild.id))

    async def inter_send_card(inter, view):
        if inter.response.is_done():
            await inter.followup.send(view=view, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
        else:
            await inter.response.send_message(view=view, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    NO_PINGS = discord.AllowedMentions.none()

    def T(text):
        return discord.ui.TextDisplay(text)

    def gap(big=False):
        return discord.ui.Separator(spacing=discord.SeparatorSpacing.large if big else discord.SeparatorSpacing.small)

    def make_button(label, style, callback, emoji=None):
        b = discord.ui.Button(label=label, style=style, emoji=emoji)
        b.callback = callback
        return b

    class AutoModPanel(discord.ui.LayoutView):
        def __init__(self, guild):
            super().__init__(timeout=900)
            self.guild, self.page, self.message = guild, "home", None
            self.build()

        def build(self):
            self.clear_items()
            a = am(self.guild.id)
            a.setdefault("whitelist_users", [])
            box = discord.ui.Container(accent_colour=ui.BLUE)
            if self.page == "ignore":
                box.add_item(T(f"## {ui.icon('cz_list', '✅')}  {ui.fancy('IGNORE LIST')}\n"
                               f"-# {ui.tiny('automod never touches these')}"))
                box.add_item(gap(True))
                users = discord.ui.UserSelect(placeholder="Pick members to ignore…", min_values=0, max_values=25,
                                              default_values=[discord.Object(id=i) for i in a["whitelist_users"][:25]])
                users.callback = self.setter("whitelist_users", "Ignored Members Updated", "members")
                roles = discord.ui.RoleSelect(placeholder="Pick roles to ignore…", min_values=0, max_values=25,
                                              default_values=[discord.Object(id=i) for i in a["whitelist_roles"][:25]])
                roles.callback = self.setter("whitelist_roles", "Ignored Roles Updated", "roles")
                chans = discord.ui.ChannelSelect(placeholder="Pick channels to ignore…", min_values=0, max_values=25,
                                                 channel_types=[discord.ChannelType.text, discord.ChannelType.news,
                                                                discord.ChannelType.forum],
                                                 default_values=[discord.Object(id=i) for i in a["whitelist_channels"][:25]])
                chans.callback = self.setter("whitelist_channels", "Ignored Channels Updated", "channels")
                box.add_item(T(f"{ui.icon('cz_user', '👤')}  **{ui.fancy('Members')}**\n-# {len(a['whitelist_users'])} selected"))
                box.add_item(discord.ui.ActionRow(users))
                box.add_item(T(f"{ui.icon('cz_list', '✅')}  **{ui.fancy('Roles')}**\n-# {len(a['whitelist_roles'])} selected"))
                box.add_item(discord.ui.ActionRow(roles))
                box.add_item(T(f"{ui.icon('cz_hash', '#️⃣')}  **{ui.fancy('Channels')}**\n-# {len(a['whitelist_channels'])} selected"))
                box.add_item(discord.ui.ActionRow(chans))
                box.add_item(T("-# Owner, admins, staff and members with Manage Messages are always ignored."))
                box.add_item(gap(True))
                box.add_item(discord.ui.ActionRow(
                    make_button("Back", discord.ButtonStyle.secondary, self.go_home, ui.emoji("cz_previous", "⬅️"))))
                self.add_item(box)
                return self

            on = a["enabled"]
            box.add_item(discord.ui.Section(
                T(f"## {ui.icon('cz_gear', '⚙️')}  {ui.fancy('AUTOMOD CENTER')}\n"
                  f"-# {ui.tiny('automatic moderation for')} {self.guild.name}"),
                accessory=make_button("ON" if on else "OFF", discord.ButtonStyle.success if on else discord.ButtonStyle.secondary,
                                      self.toggle, ui.emoji("cz_on" if on else "cz_off", "🟢" if on else "🔴"))))
            if not on:
                box.add_item(T(f"{ui.icon('cz_warn', '⚠️')}  AutoMod is **OFF**. Tap **OFF** above to turn it on."))
            box.add_item(gap(True))
            box.add_item(T(f"{ui.icon('cz_gavel', '🔨')}  **{ui.fancy('Punishment')}**\n-# What happens to rule breakers"
                           + (f"  ·  `{a['timeout_minutes']} min`" if a["action"] == "timeout" else "")))
            act = discord.ui.Select(placeholder="Choose a punishment…", options=[
                discord.SelectOption(label=label, value=value, description=sub, emoji=ui.emoji(e, f),
                                     default=value == a["action"])
                for value, label, sub, e, f in AM_ACTIONS])
            act.callback = self.set_action
            box.add_item(discord.ui.ActionRow(act))
            box.add_item(gap())
            rows = []
            for key, (e, f, name, sub, _) in AM_FILTERS.items():
                state = a[key]["on"]
                detail = am_detail(key, a)
                rows.append(f"{ui.icon(e, f)}  {name}  {ui.icon('cz_on', '🟢') if state else ui.icon('cz_off', '🔴')}"
                            + (f"  `{detail}`" if detail and state else ""))
            active = sum(1 for k in AM_FILTERS if a[k]["on"])
            box.add_item(T(f"{ui.icon('cz_shield', '🛡️')}  **{ui.fancy('Filters')}**\n-# {active} of {len(AM_FILTERS)} switched on\n\n"
                           + "\n".join(rows)))
            options = []
            for key, (e, f, name, sub, _) in AM_FILTERS.items():
                detail = am_detail(key, a)
                desc = ("ON" if a[key]["on"] else "OFF") + (f" · {detail}" if detail else "") + " — " + sub
                options.append(discord.SelectOption(label=name, value=key, description=desc[:100], emoji=ui.emoji(e, f)))
            pick = discord.ui.Select(placeholder="Choose a filter to set up…", options=options)
            pick.callback = self.open_filter
            box.add_item(discord.ui.ActionRow(pick))
            box.add_item(gap())
            box.add_item(discord.ui.Section(
                T(f"{ui.icon('cz_list', '✅')}  **{ui.fancy('Ignore list')}**\n-# {len(a['whitelist_users'])} members  ·  "
                  f"{len(a['whitelist_roles'])} roles  ·  {len(a['whitelist_channels'])} channels"),
                accessory=make_button("Manage", discord.ButtonStyle.secondary, self.go_ignore, ui.emoji("cz_gear", "⚙️"))))
            if not cfg(self.guild.id).get("log_channel"):
                box.add_item(T(f"-# {ui.icon('cz_info', 'ℹ️')} Tip: set a mod-log with `/mod logchannel` to see what AutoMod removes."))
            box.add_item(gap(True))
            box.add_item(T("-# CHILL ZONE  •  AutoMod Center  •  Manage Server only"))
            self.add_item(box)
            return self

        async def interaction_check(self, inter):
            if ui.config_locked(inter):
                await inter.response.send_message(embed=ui.error_card(ui.LOCKED_TEXT), ephemeral=True)
                return False
            if has(inter, manage_guild=True):
                return True
            await inter.response.send_message(embed=ui.error_card("You need Manage Server to use the AutoMod Center."),
                                              ephemeral=True)
            return False

        async def redraw(self, inter):
            self.build()
            await inter.response.edit_message(view=self, allowed_mentions=NO_PINGS)

        async def on_timeout(self):
            if self.message is None:
                return
            for child in self.walk_children():
                if hasattr(child, "disabled"):
                    child.disabled = True
            try:
                await self.message.edit(view=self, allowed_mentions=NO_PINGS)
            except discord.HTTPException:
                pass

        async def go_home(self, inter):
            self.page = "home"
            await self.redraw(inter)

        async def go_ignore(self, inter):
            self.page = "ignore"
            await self.redraw(inter)

        async def open_filter(self, inter):
            await inter.response.send_modal(FilterModal(self, inter.data["values"][0], inter.guild.id))
            self.build()                                   # clear the menu choice
            if self.message is not None:
                try:
                    await self.message.edit(view=self, allowed_mentions=NO_PINGS)
                except discord.HTTPException:
                    pass

        async def set_action(self, inter):
            value = inter.data["values"][0]
            a = am(inter.guild.id)
            if value == "timeout":
                return await inter.response.send_modal(AmMinutesModal(self, a.get("timeout_minutes", 10)))
            a["action"] = value
            await save_cfg(inter.guild.id)
            await self.redraw(inter)
            sub = next(o[2] for o in AM_ACTIONS if o[0] == value)
            await inter.followup.send(embed=ui.done_card("cz_gavel", "🔨", "AutoMod Punishment Set",
                                                         [f"{ui.icon('cz_ok', '✅')}  `{am_action_text(a)}`", "-# " + sub],
                                                         inter.user, foot="CHILL ZONE  •  AutoMod Center"), ephemeral=True)

        async def toggle(self, inter):
            a = am(inter.guild.id)
            a["enabled"] = not a["enabled"]
            await save_cfg(inter.guild.id)
            await self.redraw(inter)
            on = a["enabled"]
            active = sum(1 for k in AM_FILTERS if a[k]["on"])
            await inter.followup.send(embed=ui.done_card(
                "cz_on" if on else "cz_off", "🟢" if on else "🔴", f"AutoMod {'Enabled' if on else 'Disabled'}",
                [f"{ui.icon('cz_gear', '⚙️')}  `{active}` of `{len(AM_FILTERS)}` filters switched on"
                 if on else "-# " + ui.tiny("no messages will be filtered")],
                inter.user, ui.GREEN if on else ui.RED, "CHILL ZONE  •  AutoMod Center"), ephemeral=True)

        def setter(self, key, title, word):
            async def callback(inter):
                a = am(inter.guild.id)
                a[key] = [int(v) for v in inter.data.get("values", [])]
                await save_cfg(inter.guild.id)
                await self.redraw(inter)
                await inter.followup.send(embed=ui.done_card("cz_list", "✅", title,
                                                             [f"{ui.icon('cz_ok', '✅')}  `{len(a[key])}` {word} ignored"],
                                                             inter.user, foot="CHILL ZONE  •  AutoMod Center"), ephemeral=True)
            return callback

    @automod_g.command(name="setup", description="Open the AutoMod Center: every filter, action and ignore list in one panel")
    async def am_setup(inter: discord.Interaction):
        if ui.config_locked(inter):
            return await inter.response.send_message(embed=ui.error_card(ui.LOCKED_TEXT), ephemeral=True)
        if not await need_admin(inter):
            return
        panel = AutoModPanel(inter.guild)
        sent = await inter.response.send_message(view=panel, allowed_mentions=NO_PINGS)
        panel.message = sent if isinstance(sent, discord.Message) else await inter.original_response()

    # ===================== /mod setup : Mod Setup panel (channels, roles, switches) =====================
    def rules_text(c):
        rules = sorted(c["warn_rules"].items(), key=lambda kv: int(kv[0]))
        lines = [f"`{n}` warns  →  **{act}**" + (f" · {fmt_duration(sec)}" if act == "timeout" else "")
                 for n, (act, sec) in rules]
        return "\n".join(lines) or "No rules: warnings never punish automatically."

    class WarnRulesModal(discord.ui.Modal):
        def __init__(self, panel, c):
            super().__init__(title="Warn rules", timeout=600)
            self.panel = panel
            lines = [f"{n} {act}" + (f" {fmt_duration(sec).replace(' ', '')}" if act == "timeout" else "")
                     for n, (act, sec) in sorted(c["warn_rules"].items(), key=lambda kv: int(kv[0]))]
            self.rules = discord.ui.TextInput(style=discord.TextStyle.paragraph, required=False, max_length=500,
                                              default="\n".join(lines) or None,
                                              placeholder="3 timeout 1h\n5 timeout 1d\n7 kick\n10 ban")
            self.expiry = discord.ui.TextInput(default=str(c["warn_expiry_days"]), max_length=3, placeholder="1 - 365")
            self.add_item(discord.ui.Label(text="Rules (one per line)",
                                           description="warnings  action  [time]  ·  actions: timeout, kick, ban",
                                           component=self.rules))
            self.add_item(discord.ui.Label(text="Warnings expire after (days)",
                                           description="Older warnings stop counting", component=self.expiry))

        async def on_submit(self, inter):
            try:
                days = ui.parse_int(self.expiry.value, 1, 365, "Expiry days")
            except ValueError as exc:
                return await inter.response.send_message(embed=ui.error_card(str(exc)), ephemeral=True)
            rules = {}
            for line in (self.rules.value or "").splitlines():
                parts = line.lower().replace("→", " ").replace("->", " ").split()
                parts = [p for p in parts if p not in ("warns", "warn", "warnings", "=")]
                if not parts:
                    continue
                if len(parts) < 2 or not parts[0].isdigit() or parts[1] not in ("timeout", "kick", "ban"):
                    return await inter.response.send_message(embed=ui.error_card(
                        f"Can't read: `{line.strip()}` · write it like `3 timeout 1h` or `7 kick`"), ephemeral=True)
                seconds = 0
                if parts[1] == "timeout":
                    seconds = parse_duration(parts[2] if len(parts) > 2 else "")
                    if not seconds or seconds > MAX_TIMEOUT:
                        return await inter.response.send_message(embed=ui.error_card(
                            f"Timeout needs a time like 10m, 1h, 1d (max 28d): `{line.strip()}`"), ephemeral=True)
                rules[str(int(parts[0]))] = [parts[1], seconds]
            c = cfg(inter.guild.id)
            c["warn_rules"], c["warn_expiry_days"] = rules, days
            await save_cfg(inter.guild.id)
            await self.panel.redraw(inter)
            await inter.followup.send(embed=ui.done_card("cz_warn", "⚖️", "Warn Rules Saved",
                                                         [rules_text(c), f"-# Warnings expire after {days} days"],
                                                         inter.user, foot="CHILL ZONE  •  Mod Setup"), ephemeral=True)

    # ------------------------------------------------ appeals (buttons survive restarts) --
    APPEALABLE = ("ban", "tempban", "timeout", "warn")
    appeals_open = set()

    async def appeal_fail(inter, text):
        await inter.response.send_message(embed=ui.error_card(text), ephemeral=True)

    class AppealOpen(discord.ui.DynamicItem[discord.ui.Button], template=r"cz:ap:(?P<g>[0-9]+):(?P<c>[0-9]+)"):
        def __init__(self, guild_id, case_no):
            super().__init__(discord.ui.Button(label="Appeal this", style=discord.ButtonStyle.primary,
                                               emoji=ui.emoji("cz_mail", "📨"),
                                               custom_id=f"cz:ap:{guild_id}:{case_no}"))
            self.guild_id, self.case_no = guild_id, case_no

        @classmethod
        async def from_custom_id(cls, interaction, item, match):
            return cls(int(match["g"]), int(match["c"]))

        async def callback(self, inter):
            guild = bot.get_guild(self.guild_id)
            row = await run(store.get, self.guild_id, self.case_no) if guild else None
            if guild is None or row is None:
                return await appeal_fail(inter, "I can't find that case any more.")
            if row["user_id"] != inter.user.id:
                return await appeal_fail(inter, "This appeal button isn't yours.")
            if not row["active"]:
                return await appeal_fail(inter, "This punishment is already over or removed.")
            if (self.guild_id, self.case_no) in appeals_open:
                return await appeal_fail(inter, "You already appealed this. Staff will answer soon.")
            channel = guild.get_channel(cfg(self.guild_id).get("appeal_channel") or 0)
            if channel is None:
                return await appeal_fail(inter, "This server has no appeal channel right now.")
            await inter.response.send_modal(AppealModal(guild, channel, row, inter.message))

    class AppealModal(discord.ui.Modal):
        def __init__(self, guild, channel, row, dm_message):
            super().__init__(title=f"Appeal · case #{row['case_no']}", timeout=900)
            self.guild, self.channel, self.row, self.dm_message = guild, channel, row, dm_message
            self.why = discord.ui.TextInput(style=discord.TextStyle.paragraph, min_length=10, max_length=1000,
                                            placeholder="What happened, and why should staff remove it?")
            self.more = discord.ui.TextInput(style=discord.TextStyle.paragraph, required=False, max_length=500,
                                             placeholder="Anything else staff should know (optional)")
            self.add_item(discord.ui.Label(text="Why should this be removed?",
                                           description="Be honest and polite: staff read every appeal", component=self.why))
            self.add_item(discord.ui.Label(text="Anything else?", description="Optional", component=self.more))

        async def on_submit(self, inter):
            row = self.row
            e = discord.Embed(description=(
                f"### {ui.icon('cz_mail', '📨')}  {ui.fancy('New Appeal')}\n"
                f"{inter.user.mention} wants case **#{row['case_no']}** removed\n⠀"), color=ui.BLUE,
                timestamp=discord.utils.utcnow())
            e.set_author(name=inter.user.name, icon_url=inter.user.display_avatar.url)
            e.add_field(name="Punishment", value=f"`{row['action']}`", inline=True)
            e.add_field(name="Given by", value=f"<@{row['mod_id']}>", inline=True)
            e.add_field(name="When", value=f"<t:{int(row['created_at'])}:R>", inline=True)
            e.add_field(name="Reason given", value=(row["reason"] or "No reason")[:1000], inline=False)
            e.add_field(name="Their appeal", value=self.why.value[:1024], inline=False)
            if self.more.value:
                e.add_field(name="More", value=self.more.value[:1024], inline=False)
            e.set_footer(text=f"User ID: {inter.user.id}  •  Case #{row['case_no']}")
            view = discord.ui.View(timeout=None)
            view.add_item(AppealDecide("y", self.guild.id, row["case_no"]))
            view.add_item(AppealDecide("n", self.guild.id, row["case_no"]))
            try:
                await self.channel.send(embed=e, view=view, allowed_mentions=NO_PINGS)
            except discord.HTTPException:
                return await appeal_fail(inter, "I couldn't post your appeal. Please contact the staff.")
            appeals_open.add((self.guild.id, row["case_no"]))
            await inter.response.send_message(embed=ui.done_card(
                "cz_mail", "📨", "Appeal Sent", [f"-# {self.guild.name} staff will review case #{row['case_no']}",
                                                 "You'll get a DM with their answer."], inter.user,
                foot=f"{self.guild.name}  •  Appeals"))
            try:
                if self.dm_message is not None:
                    await self.dm_message.edit(view=None)
            except discord.HTTPException:
                pass

    class AppealDecide(discord.ui.DynamicItem[discord.ui.Button],
                       template=r"cz:apd:(?P<v>[yn]):(?P<g>[0-9]+):(?P<c>[0-9]+)"):
        def __init__(self, verdict, guild_id, case_no):
            yes = verdict == "y"
            super().__init__(discord.ui.Button(
                label="Approve" if yes else "Reject",
                style=discord.ButtonStyle.success if yes else discord.ButtonStyle.danger,
                emoji=ui.emoji("cz_ok", "✅") if yes else ui.emoji("cz_error", "❌"),
                custom_id=f"cz:apd:{verdict}:{guild_id}:{case_no}"))
            self.verdict, self.guild_id, self.case_no = verdict, guild_id, case_no

        @classmethod
        async def from_custom_id(cls, interaction, item, match):
            return cls(match["v"], int(match["g"]), int(match["c"]))

        async def callback(self, inter):
            guild = inter.guild
            row = await run(store.get, self.guild_id, self.case_no) if guild else None
            if row is None:
                return await appeal_fail(inter, "I can't find that case any more.")
            perm = "ban_members" if row["action"] in ("ban", "tempban") else "moderate_members"
            if not has(inter, **{perm: True}):
                return await appeal_fail(inter, f"You need {perm.replace('_', ' ').title()} to decide this appeal.")
            uid, approved = row["user_id"], self.verdict == "y"
            note = ""
            if approved:
                try:
                    if row["action"] in ("ban", "tempban"):
                        await guild.unban(discord.Object(id=uid), reason=f"Appeal approved by {inter.user}")
                        note = "Unbanned"
                    elif row["action"] == "timeout":
                        member = guild.get_member(uid)
                        if member is not None:
                            await member.timeout(None, reason=f"Appeal approved by {inter.user}")
                        note = "Timeout removed"
                    else:
                        note = "Warning removed"
                except discord.NotFound:
                    note = "Already lifted"
                except (discord.Forbidden, discord.HTTPException) as exc:
                    return await appeal_fail(inter, f"I couldn't lift it: {exc}")
                await run(store.deactivate, self.guild_id, self.case_no)
            appeals_open.discard((self.guild_id, self.case_no))
            embed = inter.message.embeds[0] if inter.message.embeds else discord.Embed()
            embed.color = ui.GREEN if approved else ui.RED
            embed.add_field(name="Decision", value=(f"{ui.icon('cz_ok', '✅')} **Approved** by {inter.user.mention}"
                                                    + (f"  ·  {note}" if note else "")) if approved else
                            f"{ui.icon('cz_error', '❌')} **Rejected** by {inter.user.mention}", inline=False)
            await inter.response.edit_message(embed=embed, view=None)
            try:
                user = bot.get_user(uid) or await bot.fetch_user(uid)
                await user.send(embed=discord.Embed(description=(
                    f"### {ui.icon('cz_ok', '✅') if approved else ui.icon('cz_error', '❌')}  "
                    f"{ui.fancy('Appeal Approved' if approved else 'Appeal Rejected')}\n"
                    f"Your appeal for case **#{self.case_no}** in **{guild.name}** was "
                    f"{'approved' if approved else 'rejected'}." + (f"\n-# {note}" if note else "")),
                    color=ui.GREEN if approved else ui.RED))
            except discord.HTTPException:
                pass
            await log_embed(guild, discord.Embed(
                title=f"{'✅' if approved else '❌'} Appeal {'approved' if approved else 'rejected'}",
                description=f"Case #{self.case_no} for <@{uid}> · decided by {inter.user.mention}"
                            + (f" · {note}" if note else ""),
                color=ui.GREEN if approved else ui.RED))

    bot.add_dynamic_items(AppealOpen, AppealDecide)

    class ModSetupPanel(discord.ui.LayoutView):
        def __init__(self, guild):
            super().__init__(timeout=900)
            self.guild, self.message = guild, None
            self.build()

        def build(self):
            self.clear_items()
            c = cfg(self.guild.id)
            on = c.get("enabled", True)
            box = discord.ui.Container(accent_colour=ui.BLUE)
            box.add_item(discord.ui.Section(
                T(f"## {ui.icon('cz_gear', '⚙️')}  {ui.fancy('MOD SETUP')}\n"
                  f"-# {ui.tiny('moderation settings')}"),
                accessory=make_button("ON" if on else "OFF",
                                      discord.ButtonStyle.success if on else discord.ButtonStyle.secondary,
                                      self.toggle_module, ui.emoji("cz_on" if on else "cz_off", "🟢" if on else "🔴"))))
            if not on:
                box.add_item(T(f"{ui.icon('cz_warn', '⚠️')}  Moderation commands are **OFF**. Tap **OFF** above to turn them on."))
            box.add_item(gap(True))

            def channel_row(key, title, sub, icon_name, fallback, placeholder):
                current = c.get(key)
                note = f"<#{current}>" if current else ("audit channel (default)"
                                                         if key == "log_channel" and self.guild.id == home_guild_id
                                                         else "not set")
                box.add_item(T(f"{ui.icon(icon_name, fallback)}  **{ui.fancy(title)}**\n{sub}"
                               + ("" if current else f"  ·  `{note}`")))
                pick = discord.ui.ChannelSelect(placeholder=placeholder, min_values=0, max_values=1,
                                                channel_types=[discord.ChannelType.text],
                                                default_values=[discord.Object(id=current)] if current else [])
                pick.callback = self.setter(key, title, "channel")
                box.add_item(discord.ui.ActionRow(pick))

            def role_row(key, title, sub, icon_name, fallback, placeholder):
                current = c.get(key)
                box.add_item(T(f"{ui.icon(icon_name, fallback)}  **{ui.fancy(title)}**\n{sub}"))
                pick = discord.ui.RoleSelect(placeholder=placeholder, min_values=0, max_values=1,
                                             default_values=[discord.Object(id=current)] if current else [])
                pick.callback = self.setter(key, title, "role")
                box.add_item(discord.ui.ActionRow(pick))

            channel_row("log_channel", "Mod log", "Every warn, ban, timeout and AutoMod action",
                        "cz_list", "📜", "Choose the mod-log channel…")
            box.add_item(gap(True))
            role_row("staff_role", "Staff role", "Can warn, mute, timeout, kick and purge",
                     "cz_shield", "🛡️", "Choose the staff role…")
            role_row("admin_role", "Admin role", "Every moderation command  ·  owner sets this",
                     "cz_crown", "👑", "Choose the admin role…")
            box.add_item(gap(True))
            channel_row("appeal_channel", "Appeal channel", "Where punished members ask to be forgiven",
                        "cz_mail", "📨", "Choose the appeal channel…")
            box.add_item(gap(True))

            dm = c.get("dm", True)
            box.add_item(discord.ui.Section(
                T(f"{ui.icon('cz_user', '✉️')}  **{ui.fancy('DM punished members')}**\n"
                  "Reason and case number by DM"),
                accessory=make_button("ON" if dm else "OFF",
                                      discord.ButtonStyle.success if dm else discord.ButtonStyle.secondary,
                                      self.toggle_dm, ui.emoji("cz_on" if dm else "cz_off", "🟢" if dm else "🔴"))))
            ab = c.get("appeal_button", True)
            box.add_item(discord.ui.Section(
                T(f"{ui.icon('cz_mail', '📨')}  **{ui.fancy('Appeal button')}**\n"
                  "In that DM  ·  appeals go to the appeal channel"),
                accessory=make_button("ON" if ab else "OFF",
                                      discord.ButtonStyle.success if ab else discord.ButtonStyle.secondary,
                                      self.toggle_appeal, ui.emoji("cz_on" if ab else "cz_off", "🟢" if ab else "🔴"))))
            box.add_item(gap(True))
            box.add_item(discord.ui.Section(
                T(f"{ui.icon('cz_warn', '⚖️')}  **{ui.fancy('Warn rules')}**\n{rules_text(c)}\n"
                  f"{ui.icon('cz_timer', '⏱️')}  Expire after  ›  `{c['warn_expiry_days']} days`"),
                accessory=make_button("Edit", discord.ButtonStyle.secondary, self.edit_rules, ui.emoji("cz_gear", "⚙️"))))
            box.add_item(gap(True))
            box.add_item(T("-# Manage Server only"))
            self.add_item(box)
            return self

        async def interaction_check(self, inter):
            if ui.config_locked(inter):
                await inter.response.send_message(embed=ui.error_card(ui.LOCKED_TEXT), ephemeral=True)
                return False
            if has(inter, manage_guild=True):
                return True
            await inter.response.send_message(embed=ui.error_card("You need Manage Server to use Mod Setup."),
                                              ephemeral=True)
            return False

        async def redraw(self, inter):
            self.build()
            await inter.response.edit_message(view=self, allowed_mentions=NO_PINGS)

        async def on_timeout(self):
            if self.message is None:
                return
            for child in self.walk_children():
                if hasattr(child, "disabled"):
                    child.disabled = True
            try:
                await self.message.edit(view=self, allowed_mentions=NO_PINGS)
            except discord.HTTPException:
                pass

        def setter(self, key, title, kind):
            async def callback(inter):
                if key == "admin_role" and inter.user.id != inter.guild.owner_id:
                    return await inter.response.send_message(
                        embed=ui.error_card("Only the server owner can set the admin role."), ephemeral=True)
                values = inter.data.get("values", [])
                c = cfg(inter.guild.id)
                c[key] = int(values[0]) if values else None
                await save_cfg(inter.guild.id)
                await self.redraw(inter)
                shown = (f"<#{c[key]}>" if kind == "channel" else f"<@&{c[key]}>") if c[key] else "`cleared`"
                await inter.followup.send(embed=ui.done_card("cz_ok", "✅", f"{title} updated",
                                                             [f"{ui.icon('cz_gear', '⚙️')}  {shown}"],
                                                             inter.user, foot="CHILL ZONE  •  Mod Setup"),
                                          ephemeral=True, allowed_mentions=NO_PINGS)
            return callback

        async def toggle_module(self, inter):
            c = cfg(inter.guild.id)
            c["enabled"] = not c.get("enabled", True)
            await save_cfg(inter.guild.id)
            await self.redraw(inter)
            on = c["enabled"]
            await inter.followup.send(embed=ui.done_card("cz_on" if on else "cz_off", "🟢" if on else "🔴",
                                                         f"Moderation {'Enabled' if on else 'Disabled'}", [],
                                                         inter.user, ui.GREEN if on else ui.RED,
                                                         "CHILL ZONE  •  Mod Setup"), ephemeral=True)

        async def toggle_appeal(self, inter):
            c = cfg(inter.guild.id)
            c["appeal_button"] = not c.get("appeal_button", True)
            await save_cfg(inter.guild.id)
            await self.redraw(inter)
            on = c["appeal_button"]
            lines = [] if c.get("appeal_channel") or not on else [
                f"{ui.icon('cz_warn', '⚠️')}  Pick an appeal channel too, or the button won't show"]
            await inter.followup.send(embed=ui.done_card("cz_mail", "📨", f"Appeal Button {'ON' if on else 'OFF'}",
                                                         lines, inter.user, ui.GREEN if on else ui.RED,
                                                         "CHILL ZONE  •  Mod Setup"), ephemeral=True)

        async def edit_rules(self, inter):
            await inter.response.send_modal(WarnRulesModal(self, cfg(inter.guild.id)))

        async def toggle_dm(self, inter):
            c = cfg(inter.guild.id)
            c["dm"] = not c.get("dm", True)
            await save_cfg(inter.guild.id)
            await self.redraw(inter)
            on = c["dm"]
            await inter.followup.send(embed=ui.done_card("cz_on" if on else "cz_off", "🟢" if on else "🔴",
                                                         f"Punishment DMs {'ON' if on else 'OFF'}", [],
                                                         inter.user, ui.GREEN if on else ui.RED,
                                                         "CHILL ZONE  •  Mod Setup"), ephemeral=True)

    @mod_g.command(name="setup", description="Open Mod Setup: log channel, staff/admin roles, appeals, DMs, warn rules")
    async def mod_setup(inter: discord.Interaction):
        if ui.config_locked(inter):
            return await inter.response.send_message(embed=ui.error_card(ui.LOCKED_TEXT), ephemeral=True)
        if not await need_admin(inter):
            return
        panel = ModSetupPanel(inter.guild)
        sent = await inter.response.send_message(view=panel, allowed_mentions=NO_PINGS)
        panel.message = sent if isinstance(sent, discord.Message) else await inter.original_response()

    # ---------------------------------------------------- AutoMod: the filter --
    spam_times = defaultdict(deque)
    last_msgs = defaultdict(deque)
    punished = {}
    join_times = defaultdict(deque)
    join_alerted = {}

    def violation(message, a):
        """(filter key, reason) for the first filter the message breaks, or None."""
        content = message.content or ""
        low = content.lower()
        key = (message.guild.id, message.author.id)
        now = time.monotonic()
        hosts = [h.lower().removeprefix("www.") for h in LINK_RE.findall(content)]
        allowed = a.get("allowed_domains", [])

        if a.get("scam", {}).get("on") and is_scam(low, hosts, allowed):
            return "scam", "posting a scam / phishing link"
        if a["antispam"]["on"]:
            q = spam_times[key]
            q.append(now)
            while q and now - q[0] > a["antispam"]["seconds"]:
                q.popleft()
            if len(q) >= a["antispam"]["messages"]:
                return "antispam", "sending messages too fast"
        if a["duplicate"]["on"] and content:
            q = last_msgs[key]
            q.append((now, low))
            while q and (now - q[0][0] > 60 or len(q) > 10):
                q.popleft()
            same = 0
            for _, text in reversed(q):
                if text != low:
                    break
                same += 1
            if same >= a["duplicate"]["count"]:
                return "duplicate", "repeating the same message"
        if a["antiinvite"]["on"] and INVITE_RE.search(content):
            return "antiinvite", "posting invite links"
        if hosts and a["domains"]:
            for h in hosts:
                if any(h == d or h.endswith("." + d) for d in a["domains"]):
                    return "antilink", "posting a blocked website"
        if a["antilink"]["on"] and hosts:
            outside = [h for h in hosts if not any(h == d or h.endswith("." + d) for d in allowed)]
            if outside:
                return "antilink", "posting links"
        if a.get("everyone", {}).get("on") and ("@everyone" in content or "@here" in content):
            if not message.author.guild_permissions.mention_everyone:
                return "everyone", "trying to ping @everyone / @here"
        if a["badwords"]["on"] and a["words"]:
            for w in a["words"]:
                if re.search(r"(?<!\w)" + re.escape(w) + r"(?!\w)", low):
                    return "badwords", "using a blocked word"
        if a["antimention"]["on"]:
            count = len(message.mentions) + len(message.role_mentions) + (5 if message.mention_everyone else 0)
            if count >= a["antimention"]["limit"]:
                return "antimention", "mass mentioning"
        if a["anticaps"]["on"]:
            letters = [ch for ch in content if ch.isalpha()]
            if len(letters) >= 10 and sum(ch.isupper() for ch in letters) * 100 / len(letters) >= a["anticaps"]["percent"]:
                return "anticaps", "too many capital letters"
        if a["emoji"]["on"]:
            n = len(CUSTOM_EMOJI_RE.findall(content)) + len(UNICODE_EMOJI_RE.findall(content))
            if n >= a["emoji"]["limit"]:
                return "emoji", "too many emojis"
        if a.get("charspam", {}).get("on") and content:
            limit = max(3, int(a["charspam"].get("limit", 15)))
            if re.search(r"(\S)\1{%d,}" % (limit - 1), content):
                return "charspam", "spamming the same character"
        if a["zalgo"]["on"] and content:
            marks = sum(1 for ch in content if unicodedata.combining(ch))
            if marks >= 10 and marks > len(content) * 0.3:
                return "zalgo", "glitchy (zalgo) text"
        if a["attachments"]["on"] and message.attachments:
            for att in message.attachments:
                if any(att.filename.lower().endswith(ext) for ext in a["attachments"]["blocked"]):
                    return "attachments", f"uploading a blocked file type ({att.filename})"
        return None

    def exempt(message, c):
        member = message.author
        guild = message.guild
        if member.id == guild.owner_id or not isinstance(member, discord.Member):
            return True
        perms = member.guild_permissions
        if perms.administrator or perms.manage_messages or perms.manage_guild:
            return True
        mine = role_ids(member)
        a = c["automod"]
        if c.get("staff_role") in mine or c.get("admin_role") in mine:
            return True
        if mine & set(a["whitelist_roles"]):
            return True
        if member.id in a.get("whitelist_users", []):
            return True
        channel_id = getattr(message.channel, "parent_id", None) or message.channel.id
        return message.channel.id in a["whitelist_channels"] or channel_id in a["whitelist_channels"]

    async def automod_on_message(message):
        if message.guild is None or message.author.bot:
            return
        c = cfg(message.guild.id)
        a = c["automod"]
        if not a["enabled"] or not c.get("enabled", True) or exempt(message, c):
            return
        hit = violation(message, a)
        if not hit:
            return
        rule, why = hit
        member = message.author
        try:
            await message.delete()
        except (discord.Forbidden, discord.NotFound, discord.HTTPException):
            pass

        key = (message.guild.id, member.id)
        now = time.monotonic()
        if now - punished.get(key, 0) < 10:      # one punishment per burst
            return
        punished[key] = now
        try:
            await message.channel.send(
                content=member.mention,
                embed=discord.Embed(description=f"{ui.icon('cz_robot', '🤖')}  **{ui.fancy('Message Removed')}**\n"
                                                f"-# {why}", color=ui.RED),
                delete_after=6, allowed_mentions=discord.AllowedMentions(users=[member]))
        except (discord.Forbidden, discord.HTTPException):
            pass

        action = a.get(rule, {}).get("action") or a["action"]      # filter's own punishment, or the main one
        reason = f"AutoMod: {why}"
        guild = message.guild
        try:
            if action == "warn":
                case_no = await run(store.add, guild.id, member.id, bot.user.id, "warn", reason)
                count = len(await run(store.active_warns, guild.id, member.id, warn_expiry(guild.id)))
                await dm_user(member, guild, "warn", case_no, reason, f"Active warnings: {count}")
                await log_embed(guild, case_embed("warn", case_no, member, bot.user, reason,
                                                  f"Active warnings: **{count}**"))
                await apply_warn_rules(guild, member, count)
                return
            if action == "timeout":
                seconds = int(a["timeout_minutes"]) * 60
                await member.timeout(timedelta(seconds=seconds), reason=reason)
                case_no = await run(store.add, guild.id, member.id, bot.user.id, "timeout", reason,
                                    time.time() + seconds)
                await log_embed(guild, case_embed("timeout", case_no, member, bot.user, reason,
                                                  f"Duration: {fmt_duration(seconds)}"))
                return
            if action == "kick":
                case_no = await run(store.add, guild.id, member.id, bot.user.id, "kick", reason)
                await dm_user(member, guild, "kick", case_no, reason)
                await member.kick(reason=reason)
                await log_embed(guild, case_embed("kick", case_no, member, bot.user, reason))
                return
            if action == "ban":
                case_no = await run(store.add, guild.id, member.id, bot.user.id, "ban", reason)
                await dm_user(member, guild, "ban", case_no, reason)
                await guild.ban(member, reason=reason, delete_message_seconds=3600)
                await log_embed(guild, case_embed("ban", case_no, member, bot.user, reason))
                return
        except (discord.Forbidden, discord.HTTPException) as exc:
            await log_embed(guild, discord.Embed(title="⚠️ AutoMod action failed",
                                                 description=f"{member.mention}: {exc}", color=discord.Color.red()))
            return
        await log_embed(guild, discord.Embed(
            title="🤖 AutoMod removed a message",
            description=f"**Member:** {member.mention}\n**Channel:** {message.channel.mention}\n**Why:** {why}\n"
                        f"**Content:** {(message.content or '*no text*')[:500]}",
            color=COLORS["automod"]))

    async def automod_on_join(member):
        a = cfg(member.guild.id)["automod"]
        if not a["enabled"] or not a["massjoin"]["on"]:
            return
        now = time.monotonic()
        q = join_times[member.guild.id]
        q.append(now)
        while q and now - q[0] > a["massjoin"]["seconds"]:
            q.popleft()
        if len(q) >= a["massjoin"]["joins"] and now - join_alerted.get(member.guild.id, 0) > 120:
            join_alerted[member.guild.id] = now
            await log_embed(member.guild, discord.Embed(
                title="🚨 Mass join detected",
                description=f"**{len(q)}** members joined in {a['massjoin']['seconds']}s. "
                            f"Latest: {member.mention}. Consider `/lock` or `/lockdown`.",
                color=discord.Color.red()))

    bot.add_listener(automod_on_message, "on_message")
    bot.add_listener(automod_on_join, "on_member_join")

    # ============================================================ single ones ====
    @tree.command(name="modstats", description="How many actions each moderator took")
    @app_commands.describe(days="Look back this many days (default 30)", moderator="Only this moderator")
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    async def modstats(inter: discord.Interaction, days: app_commands.Range[int, 1, 365] = 30,
                       moderator: Optional[discord.Member] = None):
        if not await need(inter, moderate_members=True):
            return
        rows = await run(store.mod_counts, inter.guild.id, time.time() - days * 86400,
                         moderator.id if moderator else None)
        if not rows:
            return await reply(inter, f"📋 No moderation actions in the last {days} days\n-# Warns, timeouts, kicks and bans show up here", ephemeral=True)
        per = defaultdict(dict)
        for r in rows:
            per[r["mod_id"]][r["action"]] = r["n"]
        ranked = sorted(per.items(), key=lambda kv: sum(kv[1].values()), reverse=True)[:15]
        lines = []
        for mod_id, acts in ranked:
            label = "🤖 Auto" if bot.user and mod_id == bot.user.id else f"<@{mod_id}>"
            detail = " · ".join(f"{EMOJI.get(k, '')}{v}" for k, v in sorted(acts.items()))
            lines.append(f"{label} — **{sum(acts.values())}**  ({detail})")
        await reply(inter, embed=discord.Embed(title=f"📊 Mod stats · last {days} days",
                                               description="\n".join(lines), color=COLORS["note"]),
                    ephemeral=True)

    @tree.command(name="appeal", description="How to appeal a punishment in this server")
    @app_commands.guild_only()
    async def appeal(inter: discord.Interaction):
        channel = cfg(inter.guild.id).get("appeal_channel")
        if channel:
            text = (f"📨 To appeal a warning, mute, timeout or ban, write in <#{channel}>.\n"
                    "Include your **case number** (from the DM you got) and explain calmly. A moderator will reply.")
        else:
            text = "This server hasn't set an appeal channel yet. Please message a moderator."
        await reply(inter, embed=discord.Embed(title="📨 Appeals", description=text, color=COLORS["note"]),
                    ephemeral=True)

    @tree.command(name="userinfo", description="Show info about a member")
    @app_commands.guild_only()
    async def userinfo(inter: discord.Interaction, member: Optional[discord.Member] = None):
        await userinfo_card(inter, member or inter.user)

    async def userinfo_card(inter, member):
        roles = [r.mention for r in reversed(member.roles) if not r.is_default()]
        lines = [f"{ui.icon('cz_user', '👤')}  **{ui.fancy(member.display_name[:40])}**",
                 f"-# @{member.name}" + ("  ·  🤖 bot" if member.bot else ""), "",
                 f"{ui.icon('cz_info', '🆔')}  ID  ›  `{member.id}`",
                 f"{ui.icon('cz_timer', '🕒')}  Account made  ›  <t:{int(member.created_at.timestamp())}:D> "
                 f"(<t:{int(member.created_at.timestamp())}:R>)"]
        if getattr(member, "joined_at", None):
            lines.append(f"{ui.icon('cz_join', '📥')}  Joined  ›  <t:{int(member.joined_at.timestamp())}:D> "
                         f"(<t:{int(member.joined_at.timestamp())}:R>)")
        if getattr(member, "premium_since", None):
            lines.append(f"{ui.icon('cz_boost', '💎')}  Boosting since  ›  <t:{int(member.premium_since.timestamp())}:D>")
        if isinstance(member, discord.Member):
            lines.append(f"{ui.icon('cz_crown', '👑')}  Top role  ›  {member.top_role.mention}")
            if roles:
                shown = " ".join(roles[:12]) + (f" +{len(roles) - 12}" if len(roles) > 12 else "")
                lines.append(f"{ui.icon('cz_name', '🏷️')}  Roles · `{len(roles)}`\n{shown}")
            if member.is_timed_out():
                lines.append(f"{ui.icon('cz_timer', '⏳')}  Timed out until  ›  "
                             f"<t:{int(member.timed_out_until.timestamp())}:R>")
            if has(inter, moderate_members=True):
                n = len(await run(store.active_warns, inter.guild.id, member.id, warn_expiry(inter.guild.id)))
                lines.append(f"{ui.icon('cz_warn', '⚠️')}  Active warnings  ›  `{n}`")
        e = discord.Embed(description="\n".join(lines)[:4000],
                          color=member.color if member.color.value else ui.BLUE)
        e.set_thumbnail(url=member.display_avatar.url)
        await reply(inter, embed=ui.footer(e, "CHILL ZONE  •  User Info"), ephemeral=True)

    # ============================================== right-click apps (not slash commands) ====
    class ReportModal(discord.ui.Modal):
        def __init__(self, message):
            super().__init__(title="Report message", timeout=600)
            self.message = message
            self.box = discord.ui.TextInput(style=discord.TextStyle.paragraph, required=False, max_length=500,
                                            placeholder="Why is this message a problem?")
            self.add_item(discord.ui.Label(text="Reason", description="Only the staff will see this",
                                           component=self.box))

        async def on_submit(self, inter):
            channel = inter.guild.get_channel(cfg(inter.guild.id).get("log_channel") or 0)
            if channel is None:
                return await reply(inter, "❌ The staff haven't set a mod log channel yet\n"
                                          "-# Ask a moderator to run `/mod setup`", ephemeral=True)
            m = self.message
            reason = (self.box.value or "").strip() or "No reason given"
            files = f"\n-# 📎 {len(m.attachments)} attachment(s)" if m.attachments else ""
            body = [f"{ui.icon('cz_warn', '🚩')}  **{ui.fancy('Message Reported')}**", "",
                    f"{ui.icon('cz_user', '👤')}  Reported by  ›  {inter.user.mention}",
                    f"{ui.icon('cz_mention', '🎯')}  Author  ›  {m.author.mention} (`{m.author.id}`)",
                    f"{ui.icon('cz_hash', '#️⃣')}  Channel  ›  {m.channel.mention}",
                    f"{ui.icon('cz_bio', '📝')}  Reason  ›  {reason[:300]}", "",
                    f"{ui.icon('cz_bio', '💬')}  **Message**{files}",
                    ">>> " + ((m.content or "*no text*")[:1200])]
            view = discord.ui.View()
            view.add_item(discord.ui.Button(label="Jump to message", url=m.jump_url, emoji="🔗"))
            try:
                await channel.send(embed=ui.footer(discord.Embed(description="\n".join(body)[:4000],
                                                                 color=ui.RED), "CHILL ZONE  •  Reports"),
                                   view=view, allowed_mentions=discord.AllowedMentions.none())
            except (discord.Forbidden, discord.HTTPException):
                return await reply(inter, "❌ I couldn't post the report\n-# Tell a moderator", ephemeral=True)
            await reply(inter, "✅ Report sent\n-# The staff will take a look. Thanks for keeping the server safe!",
                        ephemeral=True)

    class WarnModal(discord.ui.Modal):
        def __init__(self, member):
            super().__init__(title=f"Warn {member.display_name}"[:45], timeout=600)
            self.member = member
            self.box = discord.ui.TextInput(max_length=400, placeholder="Why are they warned?")
            self.add_item(discord.ui.Label(text="Reason", description="Warn rules apply automatically",
                                           component=self.box))

        async def on_submit(self, inter):
            await do_warn(inter, self.member, self.box.value.strip())

    @app_commands.guild_only()
    async def ctx_report(inter: discord.Interaction, message: discord.Message):
        if message.author.id == inter.user.id:
            return await reply(inter, "❌ You can't report your own message", ephemeral=True)
        await inter.response.send_modal(ReportModal(message))

    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    async def ctx_warn(inter: discord.Interaction, member: discord.Member):
        if not await need(inter, moderate_members=True):
            return
        await inter.response.send_modal(WarnModal(member))

    @app_commands.guild_only()
    async def ctx_userinfo(inter: discord.Interaction, member: discord.Member):
        await userinfo_card(inter, member)

    tree.add_command(app_commands.ContextMenu(name="Report message", callback=ctx_report))
    tree.add_command(app_commands.ContextMenu(name="Warn member", callback=ctx_warn))
    tree.add_command(app_commands.ContextMenu(name="User info", callback=ctx_userinfo))

    for g in (warn_g, ban_g, purge_g, case_g, note_g, nick_g, role_g, voice_g, automod_g, mod_g):
        tree.add_command(g)

    # ------------------------- background: end tempbans, timed mutes and jails --
    started = {"loop": False}

    async def expiry_loop():
        while not bot.is_closed():
            try:
                for row in await run(store.pop_due, time.time()):
                    guild = bot.get_guild(row["guild_id"])
                    if guild is None:
                        continue
                    uid, why = row["user_id"], f"Case #{row['case_no']} expired"
                    try:
                        if row["action"] == "tempban":
                            try:
                                await guild.unban(discord.Object(id=uid), reason=why)
                            except discord.NotFound:
                                pass
                            done, title = "unban", "TEMPBAN EXPIRED"
                        else:
                            member = guild.get_member(uid)
                            if member is None:
                                continue
                            if row["action"] == "temprole":
                                found = re.search(r"\(id (\d+)\)", row.get("reason") or "")
                                role = guild.get_role(int(found.group(1))) if found else None
                                if role is not None and role in member.roles:
                                    await member.remove_roles(role, reason=why)
                                done, title = "untemprole", "TEMP ROLE ENDED"
                                why = f"{role.name if role else 'Temp role'} taken back ({why})"
                            elif row["action"] == "quarantine":
                                await release(guild, member, "quarantined", why)
                                done, title = "unquarantine", "QUARANTINE TIME OVER"
                            else:
                                await release(guild, member, "jailed", why)
                                done, title = "unjail", "JAIL TIME OVER"
                    except (discord.Forbidden, discord.HTTPException) as exc:
                        print("Expiry action failed:", exc)
                        continue
                    n = await run(store.add, guild.id, uid, bot.user.id, done, why)
                    await log_embed(guild, discord.Embed(
                        title=f"{EMOJI.get(done, '🕊️')} Case #{n} · {title}",
                        description=f"<@{uid}> (`{uid}`) — {why}.", color=COLORS.get(done)))
            except Exception as exc:  # keep the loop alive no matter what
                print("Moderation expiry loop error:", type(exc).__name__, exc)
            await asyncio.sleep(30)

    @bot.listen("on_ready")
    async def moderation_ready():
        if not started["loop"]:
            started["loop"] = True
            asyncio.create_task(expiry_loop())

    print("🔨 CHILL ZONE Moderation v2 loaded.")
