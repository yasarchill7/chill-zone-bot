"""CHILL ZONE Guardian: next-level security, moderation and bot-studio extras.

bot.py loads it (after security + moderation) with:
    import guardian
    guardian.setup_guardian(bot)

Security   /security shield  ->  Bot Shield · Owner Approval · Permission Watch · Raid Pattern filter · Panic (+DM)
Moderation /mod profile · /mod note · /mod staffstats  ·  Evidence Locker · Two-Mod Ban · Tamil / Tanglish filter
Studio     Status rotator · Festival themes (creator only) · Theme colour per server (in /botprofile)
Settings live in guardian.json.
"""
import asyncio
import io
import json
import os
import random
import re
import time
import unicodedata
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

import discord
from discord import app_commands

import cz_ui as ui

DATA_FILE = "guardian.json"
FEST_DIR = "festival_media"
NO_PINGS = discord.AllowedMentions.none()
CREATOR_ID = 796999898120585227
IST = timezone(timedelta(hours=5, minutes=30))

DANGER = ("administrator", "manage_guild", "manage_roles", "manage_channels", "ban_members", "kick_members",
          "manage_webhooks", "moderate_members", "mention_everyone")
ADMIN_LIKE = ("administrator", "manage_guild", "manage_roles", "ban_members")
STAFF_PERMS = ("manage_messages", "kick_members", "ban_members", "moderate_members", "administrator")
MOD_COMMANDS = {"ban", "kick", "timeout", "untimeout", "warn", "purge", "softban", "tempban", "unban", "mute",
                "jail", "quarantine", "lock", "hide", "slowmode", "role", "nickname", "voice", "clear"}

DEFAULT = {
    "shield": True, "approve": True, "permwatch": True, "permundo": True,
    "pattern": False, "pattern_action": "timeout", "noavatar_days": 0,
    "evidence": True, "twomod": False, "tamil": False, "tamil_action": "delete", "tamil_words": [],
    "alert": None, "trusted": [],
}
FESTIVALS = {   # MM-DD (IST) -> status text. Add your own in /botprofile -> Bot Status
    "01-01": "🎉 Happy New Year!", "01-14": "🌾 Happy Pongal!", "01-26": "🇮🇳 Happy Republic Day",
    "04-14": "🌸 இனிய தமிழ் புத்தாண்டு!", "08-15": "🇮🇳 Happy Independence Day", "12-25": "🎄 Merry Christmas!",
}
DEFAULT_STATUSES = ["Listening to /help", "Watching {servers} servers", "Playing music in {vcs} VCs",
                    "Watching {members} members"]

# Tamil / Tanglish bad words (matched as whole words after cleaning: 0->o, 1->i, @->a, repeated letters…)
TANGLISH = {"otha", "oththa", "ommala", "omala", "ommalaa", "thevidiya", "thevdiya", "thevudiya", "dhevidiya",
            "thevidiyapaiya", "punda", "pundai", "pundamavane", "sunni", "koothi", "koodhi", "mairu", "myru", "myre",
            "mayiru", "ootha", "thayoli", "thaayoli", "kenapunda", "lavadebal", "oombu"}
TAMIL_SCRIPT = ["ஓத்தா", "ஒத்தா", "ஓம்மால", "ஒம்மால", "தேவிடியா", "தேவுடியா", "புண்ட", "சுன்னி", "கூதி",
                "மயிறு", "தாயோளி", "ஊம்பு"]
LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s", "!": "i"})

_bot = None
data = {}
buffer = defaultdict(lambda: deque(maxlen=20))      # (guild, user) -> last messages, for the Evidence Locker
recent_joins = defaultdict(lambda: deque(maxlen=40))
_last_rogue = {}
_rotate_i = 0


# ================================================================ storage =====
def _load():
    global data
    try:
        with open(DATA_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    for k in ("guilds", "notes", "evidence", "staff", "theme"):
        data.setdefault(k, {})
    b = data.setdefault("bot", {})
    b.setdefault("rotate", True)
    b.setdefault("every", 60)
    b.setdefault("statuses", list(DEFAULT_STATUSES))
    b.setdefault("festival", True)
    b.setdefault("festivals", dict(FESTIVALS))
    b.setdefault("fest_day", None)
    for gid, hexcol in data["theme"].items():
        _set_accent(gid, hexcol)


_save_task = None


def _save():
    global _save_task
    if _save_task and not _save_task.done():
        return
    try:
        _save_task = asyncio.get_running_loop().create_task(_save_later())
    except RuntimeError:
        _write()


async def _save_later():
    await asyncio.sleep(2)
    _write()


def _write():
    try:
        with open(DATA_FILE + ".tmp", "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(DATA_FILE + ".tmp", DATA_FILE)
    except OSError as exc:
        print(f"[guardian] couldn't save: {exc}")


def gc(gid):
    c = data["guilds"].setdefault(str(gid), {})
    for k, v in DEFAULT.items():
        c.setdefault(k, json.loads(json.dumps(v)))
    return c


def _set_accent(gid, hexcol):
    try:
        ui.ACCENTS[int(gid)] = discord.Colour(int(hexcol.lstrip("#"), 16))
    except (AttributeError, ValueError):
        pass


# ================================================================ helpers =====
def sec():
    return getattr(_bot, "_cz_sec", None) or {}


def trusted(guild, user):
    """Owner, the bot, members trusted here, or on the Security whitelist."""
    if user is None:
        return False
    if user.id in (guild.owner_id, getattr(_bot.user, "id", 0)):
        return True
    if user.id in gc(guild.id)["trusted"]:
        return True
    fn = sec().get("trusted")
    try:
        return bool(fn and fn(guild, user))
    except Exception:
        return False


def is_staff(member):
    p = getattr(member, "guild_permissions", None)
    return bool(p and any(getattr(p, x, False) for x in STAFF_PERMS))


def danger_roles(member):
    me = member.guild.me
    return [r for r in member.roles if not r.is_default() and not r.managed and me and r < me.top_role
            and any(getattr(r.permissions, p, False) for p in DANGER)]


async def strip(member, why):
    roles = danger_roles(member)
    if not roles:
        return ""
    try:
        await member.remove_roles(*roles, reason=why[:480])
    except discord.HTTPException:
        return ""
    return ", ".join(r.name for r in roles)[:300]


def card(icon, fallback, title, lines, color=None, foot="Guardian"):
    body = [f"{ui.icon(icon, fallback)}  **{ui.fancy(title)}**", *[x for x in lines if x]]
    e = discord.Embed(description="\n".join(body)[:4000], color=color or ui.BLUE, timestamp=discord.utils.utcnow())
    return ui.footer(e, f"CHILL ZONE  •  {foot}")


async def owner(guild):
    if guild.owner:
        return guild.owner
    try:
        return await _bot.fetch_user(guild.owner_id)
    except discord.HTTPException:
        return None


async def alert(guild, embed, dm=False, view=None, file=None):
    """Post in the Guardian alert channel and/or DM the owner."""
    ch = guild.get_channel(gc(guild.id).get("alert") or 0)
    sent = None
    if ch is not None:
        try:
            kw = {"file": file} if file else {}
            sent = await ch.send(embed=embed, view=view, allowed_mentions=NO_PINGS, **kw)
        except discord.HTTPException:
            pass
    if dm or ch is None:
        u = await owner(guild)
        if u:
            try:
                await u.send(embed=embed, view=view if sent is None else None)
            except discord.HTTPException:
                pass
    return sent


def member_of(guild, uid):
    return guild.get_member(uid) if uid else None


# ======================================================= persistent buttons ====
class Approve(discord.ui.DynamicItem[discord.ui.Button],
              template=r"cz:ga:(?P<yes>[yn]):(?P<kind>[gr]):(?P<gid>\d+):(?P<a>\d+):(?P<b>\d+)"):
    """Owner approval in DM. g = role given (a=member, b=role)  ·  r = role got admin (a=role, b=permissions)."""
    def __init__(self, yes, kind, gid, a, b):
        label, style, em = ("Approve", discord.ButtonStyle.success, "✅") if yes == "y" else \
                           ("Deny", discord.ButtonStyle.danger, "⛔")
        super().__init__(discord.ui.Button(label=label, style=style, emoji=em,
                                           custom_id=f"cz:ga:{yes}:{kind}:{gid}:{a}:{b}"))
        self.yes, self.kind, self.gid, self.a, self.b = yes, kind, int(gid), int(a), int(b)

    @classmethod
    async def from_custom_id(cls, inter, item, match):
        m = match
        return cls(m["yes"], m["kind"], m["gid"], m["a"], m["b"])

    async def callback(self, inter):
        guild = _bot.get_guild(self.gid)
        if guild is None or inter.user.id != guild.owner_id:
            return await inter.response.send_message(embed=ui.error_card("Only the server owner can decide this."),
                                                     ephemeral=True)
        done = "Denied: it stays removed."
        if self.yes == "y":
            try:
                if self.kind == "g":
                    m, role = member_of(guild, self.a), guild.get_role(self.b)
                    if m and role:
                        await m.add_roles(role, reason="CHILL ZONE: owner approved")
                        done = f"Approved: {role.name} given back to {m}."
                else:
                    role = guild.get_role(self.a)
                    if role:
                        await role.edit(permissions=discord.Permissions(self.b), reason="CHILL ZONE: owner approved")
                        done = f"Approved: {role.name} keeps its new permissions."
            except discord.HTTPException as exc:
                done = f"Couldn't do it: {exc}"
        await inter.response.edit_message(embed=card("cz_ok" if self.yes == "y" else "cz_block", "✅",
                                                     "Decision Saved", [done]), view=None)


class TwoMod(discord.ui.DynamicItem[discord.ui.Button],
             template=r"cz:g2:(?P<yes>[yn]):(?P<gid>\d+):(?P<t>\d+):(?P<m>\d+)"):
    """Two-Mod Ban: a second mod confirms (or cancels) a ban."""
    def __init__(self, yes, gid, t, m):
        label, style, em = ("Confirm ban", discord.ButtonStyle.danger, "🔨") if yes == "y" else \
                           ("Cancel", discord.ButtonStyle.secondary, "✖️")
        super().__init__(discord.ui.Button(label=label, style=style, emoji=em, custom_id=f"cz:g2:{yes}:{gid}:{t}:{m}"))
        self.yes, self.gid, self.t, self.m = yes, int(gid), int(t), int(m)

    @classmethod
    async def from_custom_id(cls, inter, item, match):
        return cls(match["yes"], match["gid"], match["t"], match["m"])

    async def callback(self, inter):
        guild, u = inter.guild, inter.user
        if guild is None or not (u.id == guild.owner_id or u.guild_permissions.ban_members):
            return await inter.response.send_message(embed=ui.error_card("You need Ban Members for this."),
                                                     ephemeral=True)
        if self.yes == "y" and u.id == self.m and u.id != guild.owner_id:
            return await inter.response.send_message(embed=ui.error_card("A different mod must confirm your ban."),
                                                     ephemeral=True)
        if self.yes == "y":
            try:
                await guild.ban(discord.Object(id=self.t), reason=f"Two-Mod Ban: asked by {self.m}, confirmed by {u}")
                text = f"🔨 <@{self.t}> banned  ·  asked by <@{self.m}>  ·  confirmed by {u.mention}"
            except discord.HTTPException as exc:
                text = f"Couldn't ban: {exc}"
        else:
            text = f"✖️ Ban of <@{self.t}> cancelled by {u.mention}"
        await inter.response.edit_message(embed=card("cz_gavel", "🔨", "Two-Mod Ban", [text]), view=None)


class LetIn(discord.ui.DynamicItem[discord.ui.Button], template=r"cz:gin:(?P<gid>\d+):(?P<uid>\d+)"):
    """Raid Pattern filter: staff let a held member in."""
    def __init__(self, gid, uid):
        super().__init__(discord.ui.Button(label="Let them in", style=discord.ButtonStyle.success, emoji="✅",
                                           custom_id=f"cz:gin:{gid}:{uid}"))
        self.gid, self.uid = int(gid), int(uid)

    @classmethod
    async def from_custom_id(cls, inter, item, match):
        return cls(match["gid"], match["uid"])

    async def callback(self, inter):
        if not (inter.user.guild_permissions.moderate_members or inter.user.id == inter.guild.owner_id):
            return await inter.response.send_message(embed=ui.error_card("You need Timeout Members."), ephemeral=True)
        m = member_of(inter.guild, self.uid)
        if m:
            try:
                await m.timeout(None, reason=f"Let in by {inter.user}")
            except discord.HTTPException:
                pass
        await inter.response.edit_message(embed=card("cz_ok", "✅", "Let In", [f"<@{self.uid}> by {inter.user.mention}"]),
                                          view=None)


def buttons(*items):
    v = discord.ui.View(timeout=None)
    for it in items:
        v.add_item(it)
    return v


# ============================================================ audit watcher ====
async def on_audit(entry):
    guild = entry.guild
    if guild is None or _bot.user is None:
        return
    A = discord.AuditLogAction
    uid = entry.user_id or getattr(entry.user, "id", None)
    actor = member_of(guild, uid)
    try:
        target = entry.target
    except (TypeError, ValueError, AttributeError):          # some audit entries have no usable target
        target = None
    act, tid = entry.action, getattr(target, "id", None)
    before, after = entry.changes.before, entry.changes.after
    c = gc(guild.id)
    me = guild.me

    if uid and uid != _bot.user.id and actor and not actor.bot:          # staff tracker (Discord's own menus)
        kind = {A.ban: "ban", A.kick: "kick", A.unban: "unban", A.message_delete: "delete",
                A.message_bulk_delete: "delete", A.member_role_update: "roles", A.member_move: "voice",
                A.member_disconnect: "voice"}.get(act)
        if act == A.member_update and getattr(after, "timed_out_until", None):
            kind = "timeout"
        if kind:
            await record(guild, actor, kind)

    # ---- Evidence Locker: ban / kick / timeout by anyone
    if c["evidence"] and tid and (act in (A.ban, A.kick) or
                                  (act == A.member_update and getattr(after, "timed_out_until", None))):
        action = "ban" if act == A.ban else "kick" if act == A.kick else "timeout"
        await save_evidence(guild, tid, action, uid, entry.reason)

    if actor is None or uid == _bot.user.id or uid == guild.owner_id:
        return
    try:
        # ---- A1 Bot Shield
        if c["shield"] and act == A.member_role_update and tid == _bot.user.id:
            removed = [guild.get_role(r.id) for r in (getattr(before, "roles", None) or [])]
            removed = [r for r in removed if r]
            if removed and not trusted(guild, actor):
                back = [r for r in removed if me and r < me.top_role]
                if back:
                    try:
                        await me.add_roles(*back, reason="CHILL ZONE Bot Shield")
                    except discord.HTTPException:
                        back = []
                taken = await strip(actor, f"CHILL ZONE Bot Shield: {actor} removed the bot's roles")
                await alert(guild, card("cz_shield", "🛡️", "Bot Shield", [
                    f"{actor.mention} removed my roles: **{', '.join(r.name for r in removed)}**",
                    f"Given back: {', '.join(r.name for r in back) or 'no (role is above me)'}",
                    f"Their powers taken: {taken or 'none'}"], ui.RED), dm=True)
            return
        if c["shield"] and act == A.role_update and me and tid in {r.id for r in me.roles}:
            bp, ap = getattr(before, "permissions", None), getattr(after, "permissions", None)
            lowered = getattr(after, "position", None) is not None and getattr(before, "position", 0) > after.position
            lost = bp is not None and ap is not None and (bp.value & ~ap.value)
            if (lowered or lost) and not trusted(guild, actor):
                role = guild.get_role(tid)
                fixed = False
                if lost and role and role < me.top_role:
                    try:
                        await role.edit(permissions=bp, reason="CHILL ZONE Bot Shield")
                        fixed = True
                    except discord.HTTPException:
                        pass
                taken = await strip(actor, f"CHILL ZONE Bot Shield: {actor} weakened the bot's role")
                await alert(guild, card("cz_shield", "🛡️", "Bot Shield", [
                    f"{actor.mention} {'moved my role down' if lowered else 'took permissions from my role'}"
                    f" (**{getattr(role, 'name', tid)}**)",
                    "Permissions given back" if fixed else "-# Move my role back up in Server Settings → Roles",
                    f"Their powers taken: {taken or 'none'}"], ui.RED), dm=True)
            return
        if c["shield"] and act == A.member_update and tid == _bot.user.id and getattr(after, "timed_out_until", None):
            taken = await strip(actor, f"CHILL ZONE Bot Shield: {actor} timed out the bot")
            await alert(guild, card("cz_shield", "🛡️", "Bot Shield", [f"{actor.mention} timed me out",
                                    f"Their powers taken: {taken or 'none'}"], ui.RED), dm=True)
            return

        # ---- A2 Owner Approval: admin-like roles given / roles turned admin
        if c["approve"] and act == A.member_role_update and tid:
            victim = member_of(guild, tid)
            added = [guild.get_role(r.id) for r in (getattr(after, "roles", None) or [])]
            big = [r for r in added if r and not r.managed and me and r < me.top_role
                   and any(getattr(r.permissions, p, False) for p in ADMIN_LIKE)]
            if victim and big:
                try:
                    await victim.remove_roles(*big, reason=f"CHILL ZONE: waiting for owner approval ({actor})")
                except discord.HTTPException:
                    return
                for r in big:
                    await alert(guild, card("cz_crown", "👑", "Owner Approval Needed", [
                        f"{actor.mention} gave **{r.name}** to {victim.mention}",
                        "-# It has strong permissions, so I removed it until you decide."], ui.BLUE), dm=True,
                        view=buttons(Approve("y", "g", guild.id, victim.id, r.id),
                                     Approve("n", "g", guild.id, victim.id, r.id)))
                return
        if act == A.role_update and tid:
            bp, ap = getattr(before, "permissions", None), getattr(after, "permissions", None)
            role = guild.get_role(tid)
            if bp is not None and ap is not None and role and me and role < me.top_role:
                gained = [p for p in DANGER if getattr(ap, p) and not getattr(bp, p)]
                if c["approve"] and "administrator" in gained:
                    await role.edit(permissions=bp, reason=f"CHILL ZONE: waiting for owner approval ({actor})")
                    await alert(guild, card("cz_crown", "👑", "Owner Approval Needed", [
                        f"{actor.mention} gave **Administrator** to the role **{role.name}**",
                        "-# I changed it back until you decide."], ui.BLUE), dm=True,
                        view=buttons(Approve("y", "r", guild.id, role.id, ap.value),
                                     Approve("n", "r", guild.id, role.id, ap.value)))
                    return
                # ---- A4 Permission Watch
                if c["permwatch"] and gained and not trusted(guild, actor):
                    undone = False
                    if c["permundo"]:
                        await role.edit(permissions=bp, reason=f"CHILL ZONE Permission Watch ({actor})")
                        undone = True
                    await alert(guild, card("cz_warn", "⚠️", "Permission Watch", [
                        f"{actor.mention} gave **{', '.join(p.replace('_', ' ') for p in gained)}** to **{role.name}**",
                        "Changed back ✅" if undone else "-# Not changed back (Undo is off)"], ui.RED))
        if c["permwatch"] and act == A.role_create and tid and not trusted(guild, actor):
            role = guild.get_role(tid)
            if role and me and role < me.top_role and any(getattr(role.permissions, p) for p in DANGER):
                if c["permundo"]:
                    perms = discord.Permissions(role.permissions.value)
                    for p in DANGER:
                        setattr(perms, p, False)
                    await role.edit(permissions=perms, reason=f"CHILL ZONE Permission Watch ({actor})")
                await alert(guild, card("cz_warn", "⚠️", "Permission Watch", [
                    f"{actor.mention} made the role **{role.name}** with strong permissions",
                    "Strong permissions removed ✅" if c["permundo"] else "-# Not changed (Undo is off)"], ui.RED))

        # ---- B4 Two-Mod Ban (bans from Discord's own menu)
        if c["twomod"] and act == A.ban and tid and not actor.guild_permissions.administrator \
                and not trusted(guild, actor):
            await hold_ban(guild, tid, actor)
    except (discord.Forbidden, discord.HTTPException) as exc:
        print(f"[guardian] audit action failed in {guild.name}: {exc}")


async def hold_ban(guild, target_id, mod):
    try:
        await guild.unban(discord.Object(id=target_id), reason=f"Two-Mod Ban: waiting for a second mod ({mod})")
    except discord.HTTPException:
        return
    await alert(guild, card("cz_gavel", "🔨", "Two-Mod Ban", [
        f"{mod.mention} wants to ban <@{target_id}> `{target_id}`",
        "-# Another mod must confirm. Until then they are not banned."], ui.RED),
        view=buttons(TwoMod("y", guild.id, target_id, mod.id), TwoMod("n", guild.id, target_id, mod.id)))


async def on_command_done(inter, command):
    """Bot slash commands: staff tracker + Two-Mod Ban for /ban."""
    if inter.guild is None or not isinstance(inter.user, discord.Member):
        return
    name = command.qualified_name
    top = name.split(" ")[0]
    if top in MOD_COMMANDS or name.startswith(("warn", "purge", "voice")):
        await record(inter.guild, inter.user, top)
    c = gc(inter.guild.id)
    if c["twomod"] and top in ("ban", "softban", "tempban") and not inter.user.guild_permissions.administrator \
            and not trusted(inter.guild, inter.user):
        target = getattr(inter.namespace, "member", None) or getattr(inter.namespace, "user", None)
        if target is not None and top == "ban":
            await hold_ban(inter.guild, target.id, inter.user)


# =========================================================== staff tracker ====
async def record(guild, member, kind):
    s = data["staff"].setdefault(str(guild.id), {}).setdefault(str(member.id), {"n": {}, "log": [], "seen": 0})
    now = time.time()
    s["n"][kind] = s["n"].get(kind, 0) + 1
    s["log"] = [t for t in s["log"] if now - t[0] < 30 * 86400][-300:] + [[now, kind]]
    s["seen"] = now
    _save()
    hits = [t for t in s["log"] if t[1] in ("ban", "kick") and now - t[0] < 600]
    key = (guild.id, member.id)
    if len(hits) >= 5 and now - _last_rogue.get(key, 0) > 1800 and member.id != guild.owner_id:
        _last_rogue[key] = now
        await alert(guild, card("cz_warn", "🚨", "Rogue Mod Alert", [
            f"{member.mention} did **{len(hits)}** bans / kicks in 10 minutes",
            "-# Check /mod staffstats  ·  Anti-Nuke may also act"], ui.RED), dm=True)


def seen(guild, member):
    s = data["staff"].setdefault(str(guild.id), {}).get(str(member.id))
    if s is not None:
        s["seen"] = time.time()


# ========================================================== Evidence Locker ====
async def save_evidence(guild, uid, action, by, reason):
    msgs = list(buffer.get((guild.id, uid), []))
    ev = data["evidence"].setdefault(str(guild.id), {})
    lst = ev.setdefault(str(uid), [])
    lst.append({"a": action, "by": by, "t": time.time(), "why": (reason or "")[:300], "m": msgs})
    ev[str(uid)] = lst[-5:]
    if len(ev) > 300:
        for k in sorted(ev, key=lambda k: ev[k][-1]["t"])[:50]:
            ev.pop(k, None)
    _save()
    if not msgs:
        return
    user = guild.get_member(uid) or await _safe_user(uid)
    name = str(user) if user else str(uid)
    await alert(guild, card("cz_book", "🗂️", "Evidence Saved", [
        f"**{action.upper()}**  ›  <@{uid}> `{uid}`  ·  by <@{by}>" if by else f"**{action.upper()}**  ›  <@{uid}>",
        f"-# Their last {len(msgs)} messages are in the file  ·  `/mod profile` shows it later"]),
        file=discord.File(io.BytesIO(transcript(name, action, msgs).encode()), f"evidence_{uid}.txt"))


async def _safe_user(uid):
    try:
        return await _bot.fetch_user(uid)
    except discord.HTTPException:
        return None


def transcript(name, action, msgs):
    lines = [f"CHILL ZONE Evidence Locker · {name} · {action}", "=" * 60]
    for t, ch, text, files in msgs:
        stamp = datetime.fromtimestamp(t, IST).strftime("%d %b %H:%M:%S")
        lines.append(f"[{stamp}] #{ch}: {text}")
        lines += [f"        file: {u}" for u in files]
    return "\n".join(lines)


# ================================================================ messages =====
def clean(text):
    text = unicodedata.normalize("NFKC", text.lower()).translate(LEET)
    text = re.sub(r"[^a-z\u0b80-\u0bff\s]", " ", text)
    return re.sub(r"([a-z])\1{2,}", r"\1\1", text)


def bad_word(guild, text):
    c = gc(guild.id)
    t = clean(text)
    words = set(t.split())
    joined = t.replace(" ", "")
    custom = {w.lower() for w in c["tamil_words"]}
    for w in words:
        w2 = re.sub(r"([a-z])\1+", r"\1", w)                 # oththaaa -> otha
        if w in TANGLISH or w2 in TANGLISH or w in custom or w2 in custom:
            return w
    for w in TAMIL_SCRIPT:
        if w in joined:
            return w
    return None


async def on_message(message):
    if message.guild is None or message.author.bot or not isinstance(message.author, discord.Member):
        return
    guild, m = message.guild, message.author
    files = [a.url for a in message.attachments][:3]
    buffer[(guild.id, m.id)].append((time.time(), getattr(message.channel, "name", "?"), message.content[:400], files))
    if is_staff(m):
        seen(guild, m)
    c = gc(guild.id)
    if c["tamil"] and message.content and not is_staff(m):
        hit = bad_word(guild, message.content)
        if hit:
            try:
                await message.delete()
            except discord.HTTPException:
                pass
            if c["tamil_action"] == "timeout":
                try:
                    await m.timeout(timedelta(minutes=5), reason="CHILL ZONE bad-word filter")
                except discord.HTTPException:
                    pass
            try:
                await message.channel.send(f"{m.mention} ⚠️ mind your words here 🙏", delete_after=6,
                                           allowed_mentions=discord.AllowedMentions(users=[m]))
            except discord.HTTPException:
                pass
            return


RESTORE_OK = re.compile(r"^(?:[\w.-]+\.(?:json|db)|(?:welcome_media|birthday_media|festival_media)/[\w.-]+)$")


async def restore_data(message):
    """Creator only: DM 'restoredata' with a .zip of the bot's data files (json, db, media) from the PC.
    The files are written into the data folder (the Railway volume) and the bot restarts to load them."""
    import zipfile
    att = next((a for a in message.attachments if a.filename.lower().endswith(".zip")), None)
    if att is None or att.size > 25_000_000:
        return await message.channel.send(embed=ui.error_card("Attach a .zip of the data files (under 25 MB)."))
    raw = await att.read()
    done, skipped = [], []
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            for info in z.infolist():
                name = info.filename.replace("\\", "/").lstrip("/")
                if info.is_dir():
                    continue
                if not RESTORE_OK.match(name) or ".." in name or info.file_size > 20_000_000:
                    skipped.append(name)
                    continue
                os.makedirs(os.path.dirname(name) or ".", exist_ok=True)
                with z.open(info) as src, open(name + ".tmp", "wb") as dst:
                    dst.write(src.read())
                os.replace(name + ".tmp", name)
                done.append(name)
    except zipfile.BadZipFile:
        return await message.channel.send(embed=ui.error_card("That isn't a valid .zip file."))
    await message.channel.send(embed=card("cz_ok", "✅", "Data Restored", [
        f"**{len(done)}** files: " + ", ".join(f"`{n}`" for n in done[:25]) + (" …" if len(done) > 25 else ""),
        f"-# Skipped: {', '.join(skipped[:10])}" if skipped else "",
        "-# Restarting in 3 seconds to load them…"], ui.GREEN))
    print(f"[guardian] data restored from DM by {message.author}: {len(done)} files, restarting")
    await asyncio.sleep(3)
    try:
        import uptime
        uptime.mark_stop("Data restore from your DM (restoredata)")
    except Exception:
        pass
    os._exit(1)                                   # the host restarts the bot with the restored files


async def on_dm(message):
    """Owner DMs the bot 'panic' or 'calm' -> Panic Mode in every server they own."""
    if message.guild is not None or message.author.bot:
        return
    if message.content.strip().lower().startswith("restoredata") and is_creator(message.author):
        return await restore_data(message)
    word = message.content.strip().lower()
    if word not in ("panic", "calm"):
        return
    owned = [g for g in _bot.guilds if g.owner_id == message.author.id]
    if not owned:
        return
    lines = []
    for g in owned:
        done = await panic(g, message.author, word == "panic")
        lines.append(f"**{g.name}**  ›  {done}")
    title = "PANIC MODE ON" if word == "panic" else "PANIC MODE OFF"
    await message.channel.send(embed=card("cz_panic", "🚨", title, lines + [
        "-# DM `calm` to end it" if word == "panic" else ""], ui.RED if word == "panic" else ui.GREEN))


async def panic(guild, by, on):
    """Security Panic Mode (lock + pause invites + strict raid) and, on top, strong roles taken from
    everyone not trusted. 'calm' gives the roles back."""
    s = sec()
    st = data.setdefault("panic", {})
    if on:
        res = None
        if s.get("panic_on"):
            try:
                res = await s["panic_on"](guild, by)
            except Exception as exc:
                print(f"[guardian] panic_on: {exc}")
        took = {}
        for m in guild.members:
            if m.bot or trusted(guild, m):
                continue
            roles = danger_roles(m)
            if roles:
                try:
                    await m.remove_roles(*roles, reason=f"CHILL ZONE PANIC by {by}")
                    took[str(m.id)] = [r.id for r in roles]
                except discord.HTTPException:
                    pass
        st[str(guild.id)] = took
        _save()
        locked = "channels locked" if res else "already in panic" if res is None and s.get("panic_on") else "locked"
        return f"{locked}  ·  powers taken from **{len(took)}** members"
    took = st.pop(str(guild.id), {}) or {}
    back = 0
    for uid, rids in took.items():
        m = member_of(guild, int(uid))
        roles = [guild.get_role(r) for r in rids]
        roles = [r for r in roles if r]
        if m and roles:
            try:
                await m.add_roles(*roles, reason=f"CHILL ZONE panic ended by {by}")
                back += 1
            except discord.HTTPException:
                pass
    _save()
    if s.get("panic_off"):
        try:
            await s["panic_off"](guild, by)
        except Exception as exc:
            print(f"[guardian] panic_off: {exc}")
    return f"channels unlocked  ·  roles given back to **{back}** members"


# ======================================================== Raid Pattern filter ====
def name_key(name):
    t = re.sub(r"[^a-z]", "", unicodedata.normalize("NFKC", name.lower()))
    return t[:4]


async def on_join(member):
    guild = member.guild
    c = gc(guild.id)
    if member.bot or not (c["pattern"] or c["noavatar_days"]):
        return
    now = time.time()
    age_days = (discord.utils.utcnow() - member.created_at).total_seconds() / 86400
    recent = recent_joins[guild.id]
    recent.append((now, member.id, name_key(member.name), member.avatar is None))
    why = None
    if c["noavatar_days"] and member.avatar is None and age_days < c["noavatar_days"]:
        why = f"no avatar and the account is only {age_days:.0f} days old"
    if c["pattern"] and not why:
        same = [x for x in recent if now - x[0] < 120 and x[2] and x[2] == name_key(member.name)]
        if len(same) >= 3:
            why = f"{len(same)} accounts with names like **{member.name[:12]}** joined in 2 minutes"
    if not why:
        return
    action = c["pattern_action"]
    try:
        if action == "kick":
            await member.kick(reason=f"CHILL ZONE Raid Pattern: {why}")
        elif action == "timeout":
            await member.timeout(timedelta(days=1), reason=f"CHILL ZONE Raid Pattern: {why}")
    except discord.HTTPException:
        pass
    view = buttons(LetIn(guild.id, member.id)) if action == "timeout" else None
    await alert(guild, card("cz_robot", "🤖", "Raid Pattern", [
        f"{member.mention} `{member.id}`  ·  {why}",
        {"kick": "Kicked", "timeout": "Held for 1 day (timeout)", "alert": "Only reported"}[action]], ui.RED), view=view)


# =========================================================== /security shield ====
SEC_ROWS = [
    ("shield", "cz_shield", "🛡️", "Bot Shield", "Anyone who removes my roles, weakens my role or times me out loses their powers"),
    ("approve", "cz_crown", "👑", "Owner Approval", "Admin-like roles given by anyone but you wait for your ✅ in DM"),
    ("permwatch", "cz_warn", "⚠️", "Permission Watch", "Strong permissions added to roles by non-trusted members"),
    ("pattern", "cz_robot", "🤖", "Raid Pattern Filter", "3+ look-alike accounts joining together are held"),
]
MOD_ROWS = [
    ("evidence", "cz_book", "🗂️", "Evidence Locker", "Saves the last 20 messages of anyone banned, kicked or timed out"),
    ("twomod", "cz_gavel", "🔨", "Two-Mod Ban", "Staff bans need a second mod's ✅ (admins skip this)"),
    ("tamil", "cz_bio", "🤬", "Tamil / Tanglish Filter", "Deletes Tamil + Tanglish bad words, even with 0/@/1 tricks"),
]


class ShieldPanel(discord.ui.LayoutView):
    def __init__(self, guild, page="sec"):
        super().__init__(timeout=900)
        self.guild, self.page, self.message = guild, page, None
        self.build()

    def tog(self, key):
        on = gc(self.guild.id)[key]
        b = discord.ui.Button(label="ON" if on else "OFF", style=discord.ButtonStyle.success if on else
                              discord.ButtonStyle.secondary, emoji=ui.emoji("cz_on" if on else "cz_off", "🟢" if on else "🔴"))

        async def flip(inter):
            c = gc(inter.guild.id)
            c[key] = not c[key]
            _save()
            await self.redraw(inter)
        b.callback = flip
        return b

    def build(self):
        self.clear_items()
        c = gc(self.guild.id)
        T = discord.ui.TextDisplay
        gap = lambda big=False: discord.ui.Separator(spacing=discord.SeparatorSpacing.large if big else
                                                     discord.SeparatorSpacing.small)
        box = discord.ui.Container(accent_colour=ui.accent(self.guild))
        title = "GUARDIAN · SECURITY" if self.page == "sec" else "GUARDIAN · MODERATION"
        box.add_item(T(f"## {ui.icon('cza_security', '🛡️')}  {ui.fancy(title)}\n"
                       f"-# {ui.tiny('next-level protection on top of the security center')}"))
        box.add_item(gap(True))
        rows = SEC_ROWS if self.page == "sec" else MOD_ROWS
        for key, i, f, name, sub in rows:
            box.add_item(discord.ui.Section(T(f"{ui.icon(i, f)}  **{name}**\n-# {sub}"), accessory=self.tog(key)))
        if self.page == "sec":
            if c["permwatch"]:
                b = discord.ui.Button(label=f"Undo changes: {'ON' if c['permundo'] else 'OFF'}",
                                      style=discord.ButtonStyle.secondary, emoji=ui.emoji("cz_reset", "↩️"))
                b.callback = self.flip_undo
                box.add_item(discord.ui.ActionRow(b))
            sel = discord.ui.Select(placeholder="Raid Pattern: what to do…", options=[
                discord.SelectOption(label=l, value=v, emoji=e, default=c["pattern_action"] == v) for v, l, e in
                (("timeout", "Hold them (1 day timeout + Let in button)", "⏸️"), ("kick", "Kick them", "👢"),
                 ("alert", "Only report", "📣"))])
            sel.callback = self.set_action
            box.add_item(discord.ui.ActionRow(sel))
            na = discord.ui.Select(placeholder="Also hold: no-avatar accounts younger than…", options=[
                discord.SelectOption(label=l, value=str(v), default=c["noavatar_days"] == v) for v, l in
                ((0, "Off"), (3, "3 days"), (7, "7 days"), (14, "14 days"), (30, "30 days"))])
            na.callback = self.set_noavatar
            box.add_item(discord.ui.ActionRow(na))
            box.add_item(gap(True))
            state = (sec().get("panic_state") or (lambda g: None))(self.guild)
            box.add_item(T(f"{ui.icon('cz_panic', '🚨')}  **{ui.fancy('Panic Mode')}**  ·  "
                           + ("**ACTIVE**" if state else "off")
                           + "\n-# Locks every channel, pauses invites, takes strong roles from everyone not trusted"
                             "\n-# Owner: DM me `panic` / `calm` from anywhere"))
            p = discord.ui.Button(label="Calm down" if state else "PANIC", style=discord.ButtonStyle.success if state
                                  else discord.ButtonStyle.danger, emoji=ui.emoji("cz_panic", "🚨"))
            p.callback = self.panic_click
            box.add_item(discord.ui.ActionRow(p))
        else:
            sel = discord.ui.Select(placeholder="Bad word: what to do…", options=[
                discord.SelectOption(label="Delete the message", value="delete", emoji="🧹",
                                     default=c["tamil_action"] == "delete"),
                discord.SelectOption(label="Delete + 5 min timeout", value="timeout", emoji="⏱️",
                                     default=c["tamil_action"] == "timeout")])
            sel.callback = self.set_tamil
            box.add_item(discord.ui.ActionRow(sel))
            w = discord.ui.Button(label=f"Extra words ({len(c['tamil_words'])})", style=discord.ButtonStyle.secondary,
                                  emoji=ui.emoji("cz_pencil", "✏️"))
            w.callback = self.words
            box.add_item(discord.ui.ActionRow(w))
            box.add_item(T("-# Staff never trip the filter  ·  member tools: `/mod profile` · `/mod note` · "
                           "`/mod staffstats`"))
        box.add_item(gap(True))
        box.add_item(T(f"{ui.icon('cz_list', '✅')}  **{ui.fancy('Trusted')}**  "
                       "-# never touched by Guardian (you are always trusted)"))
        us = discord.ui.UserSelect(placeholder="Trusted members…", min_values=0, max_values=25,
                                   default_values=[discord.Object(id=u) for u in c["trusted"][:25]])
        us.callback = self.set_trusted
        box.add_item(discord.ui.ActionRow(us))
        al = discord.ui.ChannelSelect(placeholder="Alert channel (staff only)…", min_values=0, max_values=1,
                                      channel_types=[discord.ChannelType.text],
                                      default_values=[discord.Object(id=c["alert"])] if c.get("alert") else [])
        al.callback = self.set_alert
        box.add_item(discord.ui.ActionRow(al))
        nav = discord.ui.Button(label="Moderation page" if self.page == "sec" else "Security page",
                                style=discord.ButtonStyle.primary, emoji=ui.emoji("cz_skip", "➡️"))
        nav.callback = self.flip_page
        box.add_item(discord.ui.ActionRow(nav))
        self.add_item(box)

    async def interaction_check(self, inter):
        if inter.user.id == inter.guild.owner_id or inter.user.id in gc(inter.guild.id)["trusted"]:
            return True
        await inter.response.send_message(embed=ui.error_card("Only the owner and Guardian-trusted members."),
                                          ephemeral=True)
        return False

    async def redraw(self, inter):
        self.build()
        await inter.response.edit_message(view=self, allowed_mentions=NO_PINGS)

    async def on_timeout(self):
        if self.message is None:
            return
        for ch in self.walk_children():
            if hasattr(ch, "disabled"):
                ch.disabled = True
        try:
            await self.message.edit(view=self)
        except discord.HTTPException:
            pass

    async def flip_page(self, inter):
        self.page = "mod" if self.page == "sec" else "sec"
        await self.redraw(inter)

    async def flip_undo(self, inter):
        c = gc(inter.guild.id)
        c["permundo"] = not c["permundo"]
        _save()
        await self.redraw(inter)

    async def set_action(self, inter):
        gc(inter.guild.id)["pattern_action"] = inter.data["values"][0]
        _save()
        await self.redraw(inter)

    async def set_noavatar(self, inter):
        gc(inter.guild.id)["noavatar_days"] = int(inter.data["values"][0])
        _save()
        await self.redraw(inter)

    async def set_tamil(self, inter):
        gc(inter.guild.id)["tamil_action"] = inter.data["values"][0]
        _save()
        await self.redraw(inter)

    async def set_trusted(self, inter):
        gc(inter.guild.id)["trusted"] = [int(v) for v in inter.data.get("values", [])]
        _save()
        await self.redraw(inter)

    async def set_alert(self, inter):
        v = inter.data.get("values", [])
        gc(inter.guild.id)["alert"] = int(v[0]) if v else None
        _save()
        await self.redraw(inter)

    async def words(self, inter):
        await inter.response.send_modal(WordsModal(self))

    async def panic_click(self, inter):
        state = (sec().get("panic_state") or (lambda g: None))(inter.guild)
        if not state and inter.user.id != inter.guild.owner_id and inter.user.id not in gc(inter.guild.id)["trusted"]:
            return
        await inter.response.defer()
        done = await panic(inter.guild, inter.user, not state)
        self.build()
        await inter.edit_original_response(view=self)
        await inter.followup.send(embed=card("cz_panic", "🚨", "Panic Mode " + ("Off" if state else "On"), [done],
                                             ui.GREEN if state else ui.RED), ephemeral=True)


class WordsModal(discord.ui.Modal):
    def __init__(self, panel):
        super().__init__(title="Extra bad words", timeout=600)
        self.panel = panel
        self.w = discord.ui.TextInput(style=discord.TextStyle.paragraph, required=False, max_length=2000,
                                      default=", ".join(gc(panel.guild.id)["tamil_words"]) or None,
                                      placeholder="word1, word2, word3")
        self.add_item(discord.ui.Label(text="Words (comma separated)", description="Added to the built-in list",
                                       component=self.w))

    async def on_submit(self, inter):
        gc(inter.guild.id)["tamil_words"] = [x.strip().lower() for x in re.split(r"[,\n]", self.w.value or "")
                                             if x.strip()][:200]
        _save()
        await self.panel.redraw(inter)


async def shield_cmd(inter: discord.Interaction):
    if inter.user.id != inter.guild.owner_id and inter.user.id not in gc(inter.guild.id)["trusted"]:
        return await inter.response.send_message(embed=ui.error_card("Only the server owner (and members they trust "
                                                                     "in Guardian) can open this."), ephemeral=True)
    panel = ShieldPanel(inter.guild)
    await inter.response.send_message(view=panel, ephemeral=True, allowed_mentions=NO_PINGS)
    panel.message = await inter.original_response()


# ============================================================== /mod profile ====
def can_mod(member):
    p = member.guild_permissions
    return member.id == member.guild.owner_id or p.moderate_members or p.kick_members or p.ban_members


class NoteModal(discord.ui.Modal):
    def __init__(self, target, view=None):
        super().__init__(title=f"Note on {target.display_name}"[:45], timeout=600)
        self.target, self.view = target, view
        self.t = discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=400)
        self.add_item(discord.ui.Label(text="Private note (staff only)", component=self.t))

    async def on_submit(self, inter):
        add_note(inter.guild, self.target, inter.user, self.t.value)
        if self.view:
            await inter.response.edit_message(view=await self.view.rebuild())
        else:
            await inter.response.send_message(embed=card("cz_pencil", "📝", "Note Saved", [self.target.mention]),
                                              ephemeral=True)


def add_note(guild, target, by, text):
    lst = data["notes"].setdefault(str(guild.id), {}).setdefault(str(target.id), [])
    lst.append({"by": by.id, "t": time.time(), "text": text[:400]})
    data["notes"][str(guild.id)][str(target.id)] = lst[-20:]
    _save()


class ProfileView(discord.ui.LayoutView):
    def __init__(self, guild, target):
        super().__init__(timeout=600)
        self.guild, self.target = guild, target

    async def rebuild(self):
        self.clear_items()
        g, m = self.guild, self.target
        T = discord.ui.TextDisplay
        box = discord.ui.Container(accent_colour=ui.accent(g))
        top = T(f"## {ui.icon('cz_user', '👤')}  {ui.fancy(m.display_name[:30])}\n"
                f"-# {m} · `{m.id}`" + ("  ·  🤖 bot" if m.bot else ""))
        box.add_item(discord.ui.Section(top, accessory=discord.ui.Thumbnail(m.display_avatar.url)))
        box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.large))
        age = (discord.utils.utcnow() - m.created_at).days
        inv = getattr(_bot, "_cz_invites", None)
        inviter = None
        try:
            inviter = inv["guild"](g.id)["by"].get(str(m.id)) if inv else None
        except Exception:
            pass
        mq = getattr(_bot, "_cz_mod_quick", None) or {}
        warns, cases = [], []
        try:
            warns = await mq["warns"](g, m) if mq.get("warns") else []
            cases = await mq["history"](g, m, 50) if mq.get("history") else []
        except Exception:
            pass
        kinds = defaultdict(int)
        for cs in cases:
            kinds[cs.get("action", "?")] += 1
        roles = [r.mention for r in reversed(m.roles) if not r.is_default()][:6]
        timed = m.timed_out_until and m.timed_out_until > discord.utils.utcnow()
        box.add_item(T("\n".join([
            f"{ui.icon('cz_join', '📅')}  Joined  ›  <t:{int(m.joined_at.timestamp())}:R>" if m.joined_at else "",
            f"{ui.icon('cz_timer', '🎂')}  Account  ›  <t:{int(m.created_at.timestamp())}:D>  ·  **{age}** days old"
            + ("  ⚠️ new" if age < 14 else ""),
            f"{ui.icon('cz_invite', '📨')}  Invited by  ›  " + (f"<@{inviter}>" if inviter else "unknown"),
            f"{ui.icon('cz_name', '🎭')}  Roles  ›  " + (" ".join(roles) or "none"),
            f"{ui.icon('cz_timer', '⏱️')}  **Timed out** until <t:{int(m.timed_out_until.timestamp())}:R>" if timed else "",
        ]).replace("\n\n", "\n").strip()))
        box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
        rec = "  ·  ".join(f"{k} **{v}**" for k, v in sorted(kinds.items())) or "clean record ✨"
        box.add_item(T(f"{ui.icon('cz_warn', '⚠️')}  **{ui.fancy('Record')}**  ·  active warns **{len(warns)}**\n-# {rec}"))
        notes = data["notes"].get(str(g.id), {}).get(str(m.id), [])
        if notes:
            box.add_item(T(f"{ui.icon('cz_pencil', '📝')}  **{ui.fancy('Staff notes')}**\n" + "\n".join(
                f"-# <t:{int(n['t'])}:d> <@{n['by']}>  ›  {n['text'][:150]}" for n in notes[-5:])))
        ev = data["evidence"].get(str(g.id), {}).get(str(m.id), [])
        if ev:
            box.add_item(T(f"{ui.icon('cz_book', '🗂️')}  **{ui.fancy('Evidence')}**  ·  " + "  ·  ".join(
                f"{e['a']} <t:{int(e['t'])}:d>" for e in ev[-3:])))
        st = data["staff"].get(str(g.id), {}).get(str(m.id))
        if st and is_staff(m):
            box.add_item(T(f"{ui.icon('cz_crown', '🛠️')}  **{ui.fancy('Staff')}**  ·  "
                           f"**{sum(st['n'].values())}** actions  ·  last <t:{int(st['seen'])}:R>"))
        row = []
        for label, em, cb in (("Add note", "📝", self.note), ("Clear notes", "🗑️", self.clear_notes),
                              ("Evidence file", "🗂️", self.evidence)):
            b = discord.ui.Button(label=label, emoji=em, style=discord.ButtonStyle.secondary,
                                  disabled=(cb == self.clear_notes and not notes) or (cb == self.evidence and not ev))
            b.callback = cb
            row.append(b)
        box.add_item(discord.ui.ActionRow(*row))
        self.add_item(box)
        return self

    async def interaction_check(self, inter):
        if can_mod(inter.user):
            return True
        await inter.response.send_message(embed=ui.error_card("Staff only."), ephemeral=True)
        return False

    async def note(self, inter):
        await inter.response.send_modal(NoteModal(self.target, self))

    async def clear_notes(self, inter):
        data["notes"].get(str(inter.guild.id), {}).pop(str(self.target.id), None)
        _save()
        await inter.response.edit_message(view=await self.rebuild())

    async def evidence(self, inter):
        ev = data["evidence"].get(str(inter.guild.id), {}).get(str(self.target.id), [])
        if not ev:
            return await inter.response.send_message(embed=ui.error_card("No evidence saved."), ephemeral=True)
        text = "\n\n".join(transcript(str(self.target), f"{e['a']} by {e['by']} · {e['why']}", e["m"]) for e in ev)
        await inter.response.send_message(file=discord.File(io.BytesIO(text.encode()), f"evidence_{self.target.id}.txt"),
                                          ephemeral=True)


async def profile_cmd(inter: discord.Interaction, member: discord.Member):
    if not can_mod(inter.user):
        return await inter.response.send_message(embed=ui.error_card("Staff only (Timeout / Kick / Ban Members)."),
                                                 ephemeral=True)
    await inter.response.defer(ephemeral=True, thinking=True)
    view = await ProfileView(inter.guild, member).rebuild()
    await inter.followup.send(view=view, ephemeral=True, allowed_mentions=NO_PINGS)


async def note_cmd(inter: discord.Interaction, member: discord.Member, text: str):
    if not can_mod(inter.user):
        return await inter.response.send_message(embed=ui.error_card("Staff only."), ephemeral=True)
    add_note(inter.guild, member, inter.user, text)
    await inter.response.send_message(embed=card("cz_pencil", "📝", "Note Saved", [
        member.mention, f"-# {text[:300]}", "-# Only staff see it in `/mod profile`"]), ephemeral=True)


async def staffstats_cmd(inter: discord.Interaction, period: str = "week"):
    if not can_mod(inter.user):
        return await inter.response.send_message(embed=ui.error_card("Staff only."), ephemeral=True)
    g = inter.guild
    days = {"week": 7, "month": 30}.get(period)
    now = time.time()
    rows = []
    for uid, st in data["staff"].get(str(g.id), {}).items():
        if days:
            log = [k for t, k in st["log"] if now - t < days * 86400]
            n, kinds = len(log), defaultdict(int)
            for k in log:
                kinds[k] += 1
        else:
            kinds = st["n"]
            n = sum(kinds.values())
        if n:
            rows.append((n, uid, kinds, st.get("seen", 0)))
    rows.sort(reverse=True)
    medal = ["🥇", "🥈", "🥉"]
    lines = [f"{medal[i] if i < 3 else f'`{i + 1:>2}`'}  <@{uid}>  ›  **{n}**  -# "
             + " · ".join(f"{k} {v}" for k, v in sorted(kinds.items(), key=lambda x: -x[1])[:3])
             for i, (n, uid, kinds, s) in enumerate(rows[:10])]
    staff = [m for m in g.members if not m.bot and is_staff(m) and m.id != g.owner_id]
    idle = []
    for m in staff:
        s = data["staff"].get(str(g.id), {}).get(str(m.id), {}).get("seen", 0)
        if now - s > 7 * 86400:
            idle.append(f"<@{m.id}> " + (f"<t:{int(s)}:R>" if s else "no activity seen"))
    body = [f"{ui.icon('cz_crown', '🛠️')}  **{ui.fancy('Staff Activity')}**",
            f"-# {g.name}  ·  {'last ' + str(days) + ' days' if days else 'all time'}  ·  "
            "counts bans, kicks, timeouts, warns, deletes, role and voice actions", "",
            *(lines or ["-# No staff actions recorded yet"])]
    if idle:
        body += ["", f"{ui.icon('cz_timer', '💤')}  **Inactive 7+ days**  ·  {len(idle)}", *idle[:8]]
    e = discord.Embed(description="\n".join(body)[:4000], color=ui.accent(g))
    await inter.response.send_message(embed=ui.footer(e, "CHILL ZONE  •  Staff Tracker"), allowed_mentions=NO_PINGS,
                                      ephemeral=True)


# =========================================================== Studio extras ====
def is_creator(user):
    return user.id == CREATOR_ID or (_bot.application and _bot.application.owner and
                                     user.id == getattr(_bot.application.owner, "id", 0))


def fill(text):
    vcs = sum(1 for g in _bot.guilds if g.voice_client)
    members = sum(g.member_count or 0 for g in _bot.guilds)
    return (text.replace("{servers}", str(len(_bot.guilds))).replace("{members}", f"{members:,}")
            .replace("{vcs}", str(vcs)))


def activity_for(text):
    text = fill(text)
    for prefix, kind in (("listening to ", discord.ActivityType.listening), ("watching ", discord.ActivityType.watching),
                         ("playing ", discord.ActivityType.playing), ("competing in ", discord.ActivityType.competing)):
        if text.lower().startswith(prefix):
            return discord.Activity(type=kind, name=text[len(prefix):])
    return discord.CustomActivity(name=text)


async def status_loop():
    global _rotate_i
    await _bot.wait_until_ready()
    while not _bot.is_closed():
        b = data["bot"]
        try:
            today = datetime.now(IST).strftime("%m-%d")
            fest = b["festivals"].get(today) if b["festival"] else None
            await festival_avatar(today if fest else None)
            if fest:
                await _bot.change_presence(activity=discord.CustomActivity(name=fest))
            elif b["rotate"] and b["statuses"]:
                text = b["statuses"][_rotate_i % len(b["statuses"])]
                _rotate_i += 1
                await _bot.change_presence(activity=activity_for(text))
        except Exception as exc:
            print(f"[guardian] status loop: {exc}")
        await asyncio.sleep(max(30, int(b.get("every", 60))))


async def festival_avatar(day):
    """On a festival day with festival_media/MM-DD.png, wear it; the next day put the normal avatar back."""
    b = data["bot"]
    if day == b.get("fest_day"):
        return
    pic = os.path.join(FEST_DIR, f"{day}.png") if day else None
    normal = os.path.join(FEST_DIR, "_normal.png")
    try:
        if day and os.path.exists(pic):
            if not os.path.exists(normal) and _bot.user.avatar:
                os.makedirs(FEST_DIR, exist_ok=True)
                with open(normal, "wb") as f:
                    f.write(await _bot.user.avatar.read())
            with open(pic, "rb") as f:
                await _bot.user.edit(avatar=f.read())
        elif not day and b.get("fest_day") and os.path.exists(normal):
            with open(normal, "rb") as f:
                await _bot.user.edit(avatar=f.read())
    except (OSError, discord.HTTPException) as exc:
        print(f"[guardian] festival avatar: {exc}")
    b["fest_day"] = day
    _save()


class StatusPanel(discord.ui.LayoutView):
    def __init__(self):
        super().__init__(timeout=900)
        self.build()

    def build(self):
        self.clear_items()
        b = data["bot"]
        T = discord.ui.TextDisplay
        box = discord.ui.Container(accent_colour=ui.BLUE)
        box.add_item(T(f"## {ui.icon('cza_profile', '🎨')}  {ui.fancy('BOT STATUS')}\n"
                       f"-# {ui.tiny('creator only · works in every server')}"))
        box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.large))

        def tog(key, label, sub):
            on = b[key]
            btn = discord.ui.Button(label="ON" if on else "OFF", style=discord.ButtonStyle.success if on
                                    else discord.ButtonStyle.secondary,
                                    emoji=ui.emoji("cz_on" if on else "cz_off", "🟢" if on else "🔴"))

            async def cb(inter):
                b[key] = not b[key]
                _save()
                self.build()
                await inter.response.edit_message(view=self)
            btn.callback = cb
            return discord.ui.Section(T(f"{label}\n{sub}"), accessory=btn)
        box.add_item(tog("rotate", f"{ui.icon('cz_reset', '🔁')}  **{ui.fancy('Status rotator')}**",
                         f"Changes every `{b['every']}s`"))
        box.add_item(T("\n".join(f"{ui.icon('cz_dot', '•')}  {fill(s)[:80]}" for s in b["statuses"][:10])
                       or "-# No statuses"))
        box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.large))
        box.add_item(tog("festival", f"{ui.icon('cz_spark', '🎉')}  **{ui.fancy('Festival themes')}**",
                         "The status changes on these days"))
        box.add_item(T("\n".join(f"`{d}`  ›  {t}" for d, t in sorted(b["festivals"].items())[:12])))
        box.add_item(T("-# Put festival_media/MM-DD.png to change the avatar too  ·  "
                       "start a status with Listening to / Watching / Playing"))
        box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
        e1 = discord.ui.Button(label="Edit statuses", emoji=ui.emoji("cz_pencil", "✏️"), style=discord.ButtonStyle.primary)
        e2 = discord.ui.Button(label="Edit festivals", emoji=ui.emoji("cz_spark", "🎉"), style=discord.ButtonStyle.secondary)
        e1.callback = lambda i: i.response.send_modal(StatusModal(self, "statuses"))
        e2.callback = lambda i: i.response.send_modal(StatusModal(self, "festivals"))
        box.add_item(discord.ui.ActionRow(e1, e2))
        self.add_item(box)

    async def interaction_check(self, inter):
        if is_creator(inter.user):
            return True
        await inter.response.send_message(embed=ui.error_card("Only the bot's creator can change this."), ephemeral=True)
        return False


class StatusModal(discord.ui.Modal):
    def __init__(self, panel, what):
        super().__init__(title="Bot statuses" if what == "statuses" else "Festival days", timeout=900)
        self.panel, self.what = panel, what
        b = data["bot"]
        if what == "statuses":
            cur = "\n".join(b["statuses"])
            hint = "One per line · {servers} {members} {vcs} work"
        else:
            cur = "\n".join(f"{d} | {t}" for d, t in sorted(b["festivals"].items()))
            hint = "MM-DD | text  (Diwali: 11-08 | 🪔 Happy Diwali)"
        self.t = discord.ui.TextInput(style=discord.TextStyle.paragraph, default=cur[:3900] or None, max_length=3900)
        self.add_item(discord.ui.Label(text="Lines", description=hint, component=self.t))
        if what == "statuses":
            self.n = discord.ui.TextInput(default=str(b["every"]), max_length=4)
            self.add_item(discord.ui.Label(text="Seconds between changes", description="30 or more", component=self.n))

    async def on_submit(self, inter):
        b = data["bot"]
        lines = [x.strip() for x in (self.t.value or "").splitlines() if x.strip()]
        if self.what == "statuses":
            b["statuses"] = [x[:120] for x in lines][:20]
            try:
                b["every"] = max(30, int(self.n.value))
            except ValueError:
                pass
        else:
            fest = {}
            for x in lines:
                m = re.match(r"(\d{2})-(\d{2})\s*\|\s*(.+)", x)
                if m:
                    fest[f"{m.group(1)}-{m.group(2)}"] = m.group(3)[:120]
            b["festivals"] = fest
        _save()
        self.panel.build()
        await inter.response.edit_message(view=self.panel)


class ThemeModal(discord.ui.Modal):
    def __init__(self, guild):
        super().__init__(title="Theme colour", timeout=600)
        self.c = discord.ui.TextInput(default=data["theme"].get(str(guild.id), "#408cff"), max_length=7)
        self.add_item(discord.ui.Label(text="Neon colour (hex)", description="#408cff blue · #ff5adc pink · "
                                       "#00e0ff cyan · #9b6bff purple", component=self.c))

    async def on_submit(self, inter):
        v = self.c.value.strip()
        if not re.fullmatch(r"#?[0-9a-fA-F]{6}", v):
            return await inter.response.send_message(embed=ui.error_card("Use a hex colour like #ff5adc"), ephemeral=True)
        v = "#" + v.lstrip("#").lower()
        data["theme"][str(inter.guild.id)] = v
        _set_accent(inter.guild.id, v)
        _save()
        await inter.response.send_message(embed=discord.Embed(
            description=f"{ui.icon('cz_ok', '✅')}  **{ui.fancy('Theme colour saved')}**  ·  `{v}`\n"
                        "-# /help, Guardian panels and new cards use it in this server", color=ui.accent(inter.guild)),
            ephemeral=True)


async def studio_open(inter, kind):
    """Called from /botprofile (Bot Profile Studio)."""
    if kind == "status":
        if not is_creator(inter.user):
            return await inter.response.send_message(embed=ui.error_card("Only the bot's creator can change the "
                                                                         "status for every server."), ephemeral=True)
        return await inter.response.send_message(view=StatusPanel(), ephemeral=True)
    await inter.response.send_modal(ThemeModal(inter.guild))


async def on_removed(guild):
    """Kicked from a server: tell its owner (if I still can) and the creator."""
    text = f"I was removed from **{guild.name}** (`{guild.id}`). If you didn't do it, check Audit Log in that server."
    for uid in {guild.owner_id, CREATOR_ID}:
        try:
            u = await _bot.fetch_user(uid)
            await u.send(embed=card("cz_shield", "🛡️", "Bot Removed", [text], ui.RED))
        except discord.HTTPException:
            pass


# ================================================================== setup =====
def setup_guardian(bot):
    global _bot
    if getattr(bot, "_chill_guardian", False):
        return
    bot._chill_guardian = True
    _bot = bot
    ui.bind(bot)
    _load()
    bot.add_dynamic_items(Approve, TwoMod, LetIn)
    bot.add_listener(on_audit, "on_audit_log_entry_create")
    bot.add_listener(on_message, "on_message")
    bot.add_listener(on_dm, "on_message")
    bot.add_listener(on_join, "on_member_join")
    bot.add_listener(on_command_done, "on_app_command_completion")
    bot.add_listener(on_removed, "on_guild_remove")

    secg = bot.tree.get_command("security")
    if isinstance(secg, app_commands.Group):
        secg.add_command(app_commands.Command(
            name="shield", description="Guardian: Bot Shield, Owner Approval, Permission Watch, Panic, filters",
            callback=shield_cmd))
    modg = bot.tree.get_command("mod")
    if isinstance(modg, app_commands.Group):
        modg.add_command(app_commands.Command(
            name="profile", description="Staff: a member's record, notes, evidence and invites in one card",
            callback=profile_cmd))
        modg.add_command(app_commands.Command(
            name="note", description="Staff: add a private note to a member",
            callback=app_commands.describe(member="Who", text="The note (only staff see it)")(note_cmd)))
        modg.add_command(app_commands.Command(
            name="staffstats", description="Staff activity leaderboard + inactive staff",
            callback=app_commands.choices(period=[app_commands.Choice(name="Last 7 days", value="week"),
                                                  app_commands.Choice(name="Last 30 days", value="month"),
                                                  app_commands.Choice(name="All time", value="all")])(staffstats_cmd)))

    async def start_loop():
        if not getattr(bot, "_cz_status_loop", None) or bot._cz_status_loop.done():
            bot._cz_status_loop = asyncio.create_task(status_loop())
    bot.add_listener(start_loop, "on_ready")
    print("🛡️ CHILL ZONE Guardian loaded (shield, approval, panic, evidence, staff tracker, filters, status).")
