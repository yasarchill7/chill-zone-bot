import asyncio, hashlib, hmac, json, os, re, secrets, sys, time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional
import discord
from discord import app_commands

DEFAULT_HOME_GUILD_ID = 1540099489262600242   # CHILL ZONE
CONFIG_FILE = "security_config.json"
BACKUP_DIR = "security_backups"
LOCKDOWN_FILE = "lockdown_state.json"
DEFAULTS = {
    "anti_nuke": True, "anti_raid": True, "anti_spam": True,
    "anti_webhook": True, "anti_permission": True,"anti_bot": True,
    "raid_mode": False, "auto_lockdown": True,
    "auto_quarantine": True, "trusted_ids": [],
    "attacker_action": "ban", "attacker_timeout_minutes": 60, "revert_role_grants": True,
    "raid_action": "lockdown",          # alert | lockdown | kick  (what /antiraid does on a raid)
    "raid_whitelist": [],               # never counted as raid joins
    "raid_blacklist": [],               # banned the moment they join
    "thresholds": {"Channel/Role Deletion": 3, "Mass Bans": 3,
                   "Mass Kicks": 3, "Suspicious Joins": 8,
                   "Dangerous Permission Changes": 2, "Spam": 5,
                   "Channel Creation": 4, "Role Creation": 4, "Webhook Creation": 2,
                   "Emoji/Sticker Deletion": 3, "Member Prune": 1, "Server Update": 2,
                   "Mass Timeouts": 3, "Mass Unbans": 3, "Integrations": 2,
                   "Voice Moves": 5, "Admin Edits": 3},
    "window_seconds": 10, "raid_window_seconds": 20, "alert_cooldown": 30,
    # added for the Security Center panel (every server has its own copy)
    "trusted_role_ids": [],             # roles security never punishes
    "log_channel_id": None,             # where alerts go (None = no alerts outside the main server)
    "raid_new_account_days": 0,         # accounts younger than this get raid_new_account_action (0 = off)
    "raid_new_account_action": "alert", # alert | kick | ban
    "spam_action": "alert",             # alert | delete | timeout | kick | ban
    "spam_timeout_minutes": 10,
    "spam_mentions": 8,                 # this many mentions in one message counts as spam
    "bot_action": "kick",               # kick | ban  (unauthorized bots)
    "bot_quarantine_inviter": False,    # old switch (kept so old settings still load)
    "bot_inviter_action": None,         # none | quarantine | timeout | kick | ban  (whoever added the bot)
    "spam_flood": 8,                    # this many messages in 5 seconds (0 = off)
    "spam_files": 5,                    # this many attachments in 10 seconds (0 = off)
    "spam_emojis": 15,                  # this many emojis in one message (0 = off)
    "spam_invites": True,               # invite links from members without Manage Server
    "nuke_watch": {},                   # anti-nuke detector -> on/off (missing = on)
    "nuke_punish": {},                  # anti-nuke detector -> own punishment (missing = main punishment)
    "role_lock": True,                  # take back ANY role given by a non-trusted member (even admins)
    # Admin Guard: limits for admins who are NOT the owner and NOT on the Whitelist
    "admin_guard": False,               # master switch
    "guard_vc": True,                   # moving / disconnecting members from voice counts toward a limit
    "guard_edits": True,                # channel and role edits are put back
    "owner_lock": False,                # only owner + whitelist can open the bot's setting panels
    "panic": None,                      # Panic Mode state (what to restore when it ends)
    "skip": {},                         # /whitelist: module -> [user ids] trusted only for that module
    # Protection Tools (in /security -> Settings & Tools)
    "server_guard": False,              # undo name / icon / banner / vanity changes by non-whitelisted members
    "name_filter": {"on": False, "action": "kick", "words": [
        "free nitro", "nitro gift", "discord staff", "discord support", "discord mod", "steam gift",
        "crypto airdrop", "giveaway bot"]},
    "verify": {"on": False, "role": None, "channel": None, "math": False, "prev_everyone": None},
    "auto_backup": True,                # one backup every 24 hours (last 7 kept)
    "weekly_report": True,              # weekly summary card in the log channel
    "report": {"since": None, "counts": {}},
    "scam_guard": {"on": True, "action": "timeout"},   # fake nitro / steam / discord look-alike links
    "stripped": {},                     # Strip Roles: member id -> role ids taken (for Revert)
    "password": None,                   # {"salt", "hash"}: settings password for everyone but the owner
    "strict": {"approval": False, "protect": False, "night": False,   # Strict Rules for admins
               "night_start": 1, "night_end": 7, "tz": 5.5},
    "frozen": [],                       # Freeze staff: member ids whose powers are frozen
    "pending_bans": {},                 # Ban approval: target id -> {"by", "reason", "at"}
}

# Anti-Nuke detectors: key, label, subtitle, threshold name
NUKE_WATCH = [
    ("channel_delete", "Channel deletes", "Someone deleting many channels fast", "Channel/Role Deletion"),
    ("role_delete", "Role deletes", "Someone deleting many roles fast", "Channel/Role Deletion"),
    ("ban", "Mass bans", "Many bans by one member", "Mass Bans"),
    ("kick", "Mass kicks", "Many kicks by one member", "Mass Kicks"),
    ("perms", "Admin grabs", "Giving roles admin / ban / manage powers", "Dangerous Permission Changes"),
    ("channel_create", "Channel spam", "Many channels created fast", "Channel Creation"),
    ("role_create", "Role spam", "Many roles created fast", "Role Creation"),
    ("webhook", "Webhooks", "Webhooks by non-trusted members (deleted at once)", "Webhook Creation"),
    ("emoji", "Emoji & sticker deletes", "Mass deleting the server's emojis or stickers", "Emoji/Sticker Deletion"),
    ("prune", "Member prune", "Kicking inactive members in bulk", "Member Prune"),
    ("server", "Server settings", "Name, vanity, verification or owner changes", "Server Update"),
    ("timeout", "Mass timeouts", "Many members timed out by one member", "Mass Timeouts"),
    ("unban", "Mass unbans", "Clearing the ban list fast", "Mass Unbans"),
    ("integration", "Integrations", "Apps / integrations added by non-trusted members (removed)", "Integrations"),
]
WATCH_ICONS = {   # detector -> neon emoji, fallback
    "channel_delete": ("cz_trash", "🗑️"), "role_delete": ("cz_name", "🏷️"), "ban": ("cz_gavel", "🔨"),
    "kick": ("cz_leave", "👢"), "perms": ("cz_crown", "👑"), "channel_create": ("cz_hash", "#️⃣"),
    "role_create": ("cz_name", "🏷️"), "webhook": ("cz_link", "🔗"), "emoji": ("cz_smile", "😀"),
    "prune": ("cz_people", "👥"), "server": ("cz_server", "🖥️"),
    "timeout": ("cz_timer", "⏱️"), "unban": ("cz_unlock", "🔓"), "integration": ("cz_robot", "🔌"),
}
# Per-detector punishment choices: value, label, subtitle, neon emoji, fallback
DETECTOR_PUNISH = [
    ("main", "Use main punishment", "Same as the Punishment menu", "cz_gear", "⚙️"),
    ("ban", "Ban", "Removes the attacker for good", "cz_gavel", "🔨"),
    ("kick", "Kick", "Removes the attacker, they can join again", "cz_leave", "👢"),
    ("timeout", "Timeout", "Mutes the attacker (main timeout length)", "cz_timer", "⏱️"),
    ("quarantine", "Quarantine only", "Only strips their admin roles", "cz_shield", "🛡️"),
    ("alert", "Alert only", "Only warns your log channel", "cz_info", "ℹ️"),
]

# Raid protection levels: joins, seconds, minimum account age, raid action, new-account action
RAID_LEVELS = {
    "low":    (15, 10, 0, "alert", "alert"),
    "medium": (10, 20, 3, "lockdown", "alert"),
    "high":   (6, 30, 7, "ban", "kick"),
}

def setup_security(bot, audit_channel_id, home_guild_id=None):
    if getattr(bot, "_chill_security_loaded", False):
        print("CHILL ZONE security already loaded.")
        return
    bot._chill_security_loaded = True

    # Security now protects EVERY server the bot is in. Each server has its own
    # settings (set them with /security). The old commands stay on the main server.
    TARGET_GUILD_ID = home_guild_id or DEFAULT_HOME_GUILD_ID
    home = discord.Object(id=TARGET_GUILD_ID)

    def is_chill_zone(guild):          # name kept from the old code: "is this a server?"
        return guild is not None
    cfg_path = os.path.join(os.getcwd(), CONFIG_FILE)
    backup_dir = os.path.join(os.getcwd(), BACKUP_DIR)
    os.makedirs(backup_dir, exist_ok=True)

    def fresh(saved=None):
        c = json.loads(json.dumps(DEFAULTS))
        for k, v in (saved or {}).items():
            if k == "thresholds" and isinstance(v, dict): c[k].update(v)
            elif k in c: c[k] = v
        return c

    store = {"guilds": {}}
    try:
        with open(cfg_path, encoding="utf-8") as f:
            saved = json.load(f)
        if isinstance(saved.get("guilds"), dict):
            store["guilds"] = {gid: fresh(c) for gid, c in saved["guilds"].items()}
        else:                                   # old single-server file -> the main server's settings
            old = fresh(saved)
            if old.get("log_channel_id") is None:
                old["log_channel_id"] = audit_channel_id
            store["guilds"][str(TARGET_GUILD_ID)] = old
    except FileNotFoundError: pass
    except (OSError, ValueError) as e: print("Security config load:", e)

    def C(guild):
        """This server's security settings (created with the defaults the first time)."""
        gid = str(guild.id if hasattr(guild, "id") else guild)
        if gid not in store["guilds"]:
            store["guilds"][gid] = fresh({"log_channel_id": audit_channel_id} if gid == str(TARGET_GUILD_ID) else None)
        return store["guilds"][gid]

    config = C(TARGET_GUILD_ID)                 # only used by code that has no server at hand
    bot._chill_security_state = {"config": config, "store": store, "C": C}

    def save():
        tmp = cfg_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f: json.dump(store, f, indent=2)
        os.replace(tmp, cfg_path)

    events = defaultdict(deque)
    joins = defaultdict(deque)
    spam = defaultdict(deque)
    cooldowns = {}
    processed = {}
    history = defaultdict(lambda: deque(maxlen=25))
    lockdowns = {}

    lockdown_path = os.path.join(os.getcwd(), LOCKDOWN_FILE)

    try:
        with open(lockdown_path, "r", encoding="utf-8") as f:
            saved_lockdowns = json.load(f)

        lockdowns = {
            int(guild_id): {
                int(channel_id): value
                for channel_id, value in channels.items()
            }
            for guild_id, channels in saved_lockdowns.items()
        }

        print("🔒 Previous lockdown states restored.")

    except FileNotFoundError:
        pass
    except (OSError, ValueError, TypeError) as e:
        print("Lockdown recovery load error:", e)

    def save_lockdowns():
        temp_file = lockdown_path + ".tmp"

        with open(temp_file, "w", encoding="utf-8") as f:
            json.dump(lockdowns, f, indent=2)

        os.replace(temp_file, lockdown_path)

    def watching(guild, key):
        return C(guild).get("nuke_watch", {}).get(key, True)

    def skipped(guild, user, module):
        """Whitelisted for just this module with /whitelist (nuke | spam | bot)."""
        return getattr(user, "id", None) in C(guild).get("skip", {}).get(module, [])

    def trusted(guild, user):
        config = C(guild)
        if user.id == guild.owner_id or user.id in config["trusted_ids"]:
            return True
        roles = {r.id for r in getattr(user, "roles", [])}
        return bool(roles & set(config.get("trusted_role_ids", [])))

    async def alert(guild, title, body, color=discord.Color.red()):
        if not is_chill_zone(guild):
            return

        log_id = C(guild).get("log_channel_id")
        channel = guild.get_channel(log_id) if log_id else None

        if channel is not None and channel.guild.id != guild.id:
            channel = None
        embed = discord.Embed(title="🛡️ " + title, description=body[:3900],
                              color=color, timestamp=discord.utils.utcnow())
        if channel:
            try: await channel.send(embed=embed)
            except (discord.Forbidden, discord.HTTPException) as e: print("Security alert failed:", e)
        else: print("SECURITY ALERT:", title, body)
        history[guild.id].appendleft(datetime.now(timezone.utc).strftime("%H:%M:%S") + " " + title + ": " + body[:150])
        try:
            tally(guild, title)
        except Exception as exc:
            print("Report tally error:", exc)

    async def find_actor(guild, action, target_id):
        # Audit-log entries can arrive late, so look up to 2 times.
        for attempt in range(2):
            await asyncio.sleep(1 if attempt == 0 else 2)
            now = time.monotonic()
            for eid, stamp in list(processed.items()):
                if now - stamp > 120: processed.pop(eid, None)
            try:
                async for entry in guild.audit_logs(limit=12, action=action):
                    if entry.id in processed or getattr(entry.target, "id", None) != target_id: continue
                    age = (discord.utils.utcnow() - entry.created_at).total_seconds()
                    if 0 <= age <= 20:
                        processed[entry.id] = now
                        return entry.user
            except discord.Forbidden:
                print("Security needs View Audit Log permission.")
                return None
            except discord.HTTPException as e: print("Audit log error:", e)
        return None

    async def lockdown(guild, reason):
        if not is_chill_zone(guild):
            return False
        if guild.id in lockdowns: return False
        if not guild.me or not guild.me.guild_permissions.manage_channels:
            await alert(guild, "LOCKDOWN FAILED", "Bot needs Manage Channels permission.")
            return False
        snapshot, changed = {}, 0
        for ch in guild.text_channels:
            if ch.id in (audit_channel_id, C(guild).get("log_channel_id")): continue
            try:
                ow = ch.overwrites_for(guild.default_role)
                snapshot[ch.id] = ow.send_messages
                if ow.send_messages is not False:
                    ow.send_messages = False
                    await ch.set_permissions(guild.default_role, overwrite=ow,
                                             reason="CHILL ZONE lockdown: " + reason)
                    changed += 1
            except (discord.Forbidden, discord.HTTPException) as e: print("Lockdown channel error:", e)
        lockdowns[guild.id] = snapshot
        save_lockdowns()
        await alert(guild, "🔒 AUTOMATIC LOCKDOWN ENABLED",
                    f"Reason: {reason}\nText channels updated: {changed}\nAudit channel remains open. Use /unlockdown after review.",
                    discord.Color.dark_red())
        return True
    async def quarantine_actor(guild, actor, reason):
        if not is_chill_zone(guild):
            return

        if actor is None or actor.id == guild.owner_id or trusted(guild, actor):
            return

        member = guild.get_member(actor.id)
        if member is None:
            try:
                member = await guild.fetch_member(actor.id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                await alert(guild, "QUARANTINE FAILED",
                            f"Could not fetch suspected attacker: {actor.id}")
                return

        me = guild.me
        if not me or not me.guild_permissions.manage_roles:
            await alert(guild, "QUARANTINE FAILED",
                        "Bot needs Manage Roles permission.")
            return

        dangerous = (
            "administrator", "manage_guild", "manage_roles",
            "manage_channels", "ban_members", "kick_members",
            "manage_webhooks", "manage_permissions"
        )

        removed = []

        for role in member.roles:
            if role.is_default() or role.managed or role >= me.top_role:
                continue

            if any(getattr(role.permissions, p, False) for p in dangerous):
                try:
                    await member.remove_roles(
                        role,
                        reason=f"CHILL ZONE security quarantine: {reason}"
                    )
                    removed.append(role.name)
                except (discord.Forbidden, discord.HTTPException):
                    continue

        if removed:
            await alert(
                guild, "🚨 ATTACKER QUARANTINED",
                f"Member: {member.mention} (`{member.id}`)\n"
                f"Reason: {reason}\n"
                f"Removed roles: {', '.join(removed)}",
                discord.Color.dark_red()
            )
        else:
            await alert(
                guild, "QUARANTINE INCOMPLETE",
                f"Suspected attacker: {member} (`{member.id}`)\n"
                "No removable dangerous roles were found. Check role hierarchy and permissions."
            )
    async def record(guild, actor, category, detail, watch_key=None):
        if not is_chill_zone(guild):
            return

        if actor is None or actor.id == guild.owner_id:
            return
        # Never act on ourselves or on explicitly trusted users/bots.
        # Other bots are NOT exempt: a compromised bot with admin is a classic nuke vector.
        if (bot.user and actor.id == bot.user.id) or trusted(guild, actor) or skipped(guild, actor, "nuke"):
            return
        config = C(guild)

        now = time.monotonic()
        key = (guild.id, actor.id, category)
        q = events[key]
        q.append(now)
    
        window = int(config["window_seconds"])
    
        while q and now - q[0] > window:
            q.popleft()
    
        if len(q) < int(config["thresholds"].get(category, 3)):
            return
    
        if now - cooldowns.get(key, float("-inf")) < int(config["alert_cooldown"]):
            return
    
        cooldowns[key] = now
        reason = f"{category}: {detail}"
    
        await alert(
            guild,
            "🚨 ANTI-NUKE ATTACK DETECTED",
            f"Actor: {actor.mention} (`{actor.id}`)\n"
            f"Actions: {len(q)} in {window}s\n"
            f"Activity: {detail}"
        )
    
        own = config.get("nuke_punish", {}).get(
            watch_key or "", "quarantine" if watch_key in ("voice", "edits") else "main")
        if own == "alert":
            await alert(guild, "ℹ️ ALERT ONLY", f"No action taken for {actor} (`{actor.id}`) - this detector is set to Alert only.",
                        discord.Color.orange())
            return
        if own == "quarantine":
            await quarantine_actor(guild, actor, reason)
            return

        # 1) Strip dangerous roles immediately (fast) so the attacker loses power
        if config.get("auto_quarantine", True):
            await quarantine_actor(guild, actor, reason)

        # 2) Punish the attacker. Main mode comes from the Punishment menu, a detector can have its own
        if actor.id != guild.owner_id:
            mode = own if own in ("ban", "kick", "timeout") else config.get("attacker_action", "ban")
            if mode not in ("ban", "kick", "timeout"):
                mode = "ban"
            minutes = max(1, min(int(config.get("attacker_timeout_minutes", 60)), 40320))
            if mode == "timeout" and actor.bot:
                mode = "kick"  # a timeout means nothing to a rogue bot
            why = f"CHILL ZONE Anti-Nuke: {reason}"

            async def get_member():
                return guild.get_member(actor.id) or await guild.fetch_member(actor.id)

            try:
                if mode == "ban":
                    await guild.ban(discord.Object(id=actor.id), reason=why, delete_message_seconds=0)
                    done = "BANNED"
                elif mode == "kick":
                    member = await get_member()
                    await member.kick(reason=why)
                    done = "KICKED"
                else:
                    member = await get_member()
                    try:
                        await member.timeout(timedelta(minutes=minutes), reason=why)
                        done = f"TIMED OUT ({minutes} min)"
                    except (discord.Forbidden, discord.HTTPException) as e:
                        # A failed timeout would leave the attacker free, so kick instead.
                        await alert(guild, "TIMEOUT FAILED - KICKING INSTEAD",
                                    f"Actor: {actor} (`{actor.id}`)\nError: {e}")
                        await member.kick(reason=why)
                        done = "KICKED (timeout failed)"

                await alert(
                    guild,
                    f"⚠️ ATTACKER {done}",
                    f"Member: {actor} (`{actor.id}`)\n"
                    f"Reason: {reason}",
                    discord.Color.dark_red()
                )

            except discord.NotFound:
                await alert(guild, "ATTACKER NOT IN SERVER",
                            f"Actor: {actor} (`{actor.id}`)")

            except (discord.Forbidden, discord.HTTPException) as e:
                await alert(guild, f"ATTACKER {mode.upper()} FAILED",
                            f"Actor: {actor} (`{actor.id}`)\nError: {e}\n"
                            "Check that the bot's role is above the attacker's top role.")

        # 3) Lock down the server (slow: one API call per channel)
        if config["auto_lockdown"] and config["anti_nuke"]:
            await lockdown(guild, f"{category} by {actor} ({actor.id})")

    async def check(guild, action, target_id, category, detail, key=None):
        if not is_chill_zone(guild):
            return

        await record(guild, await find_actor(guild, action, target_id), category, detail, key)

    def allowed(inter):
        return (
            inter.guild is not None
            and is_chill_zone(inter.guild)
            and (
                inter.user.id == inter.guild.owner_id
                or inter.user.guild_permissions.manage_guild
            )
        )

    def owner_only(inter):
        return (
            inter.guild is not None
            and is_chill_zone(inter.guild)
            and inter.user.id == inter.guild.owner_id
        )

    async def denied_owner(inter):
        await inter.response.send_message(embed=ui.error_card("Only the server owner can use this command."), ephemeral=True)

    async def denied(inter):
        await inter.response.send_message(embed=ui.error_card("Only the server owner or members with Manage Server can use this command."), ephemeral=True)

    # Audit-log-based detections
    @bot.listen("on_guild_channel_delete")
    async def sec_channel_delete(ch):
        if C(ch.guild)["anti_nuke"] and watching(ch.guild, "channel_delete"):
            await check(ch.guild, discord.AuditLogAction.channel_delete, ch.id, "Channel/Role Deletion", f"Deleted channel: {ch.name}", "channel_delete")

    @bot.listen("on_guild_role_delete")
    async def sec_role_delete(role):
        if C(role.guild)["anti_nuke"] and watching(role.guild, "role_delete"):
            await check(role.guild, discord.AuditLogAction.role_delete, role.id, "Channel/Role Deletion", f"Deleted role: {role.name}", "role_delete")

    @bot.listen("on_member_ban")
    async def sec_ban(guild, user):
        if C(guild)["anti_nuke"] and watching(guild, "ban"):
            await check(guild, discord.AuditLogAction.ban, user.id, "Mass Bans", f"Banned: {user}", "ban")

    @bot.listen("on_member_remove")
    async def sec_kick(member):
        if C(member.guild)["anti_nuke"] and watching(member.guild, "kick"):
            await check(member.guild, discord.AuditLogAction.kick, member.id, "Mass Kicks", f"Removed: {member}", "kick")

    @bot.listen("on_member_join")
    async def sec_join(member):
        if not is_chill_zone(member.guild):
            return
        guild = member.guild
        config = C(guild)

        # Blacklisted users are banned the moment they join
        if member.id in config.get("raid_blacklist", []):
            try:
                await guild.ban(member, reason="CHILL ZONE Anti-Raid: blacklisted user joined",
                                delete_message_seconds=0)
                await alert(guild, "⛔ BLACKLISTED USER BANNED", f"{member} (`{member.id}`) tried to join.")
            except (discord.Forbidden, discord.HTTPException) as e:
                await alert(guild, "BLACKLIST BAN FAILED", f"{member} (`{member.id}`): {e}")
            return

        if not config["anti_raid"]:
            return
        # Whitelisted members (friends) never count toward a raid
        if trusted(guild, member) or member.id in config.get("raid_whitelist", []):
            return

        now = time.monotonic()
        q = joins[guild.id]
        q.append((now, member.id))
        window = int(config["raid_window_seconds"])
        while q and now - q[0][0] > window:
            q.popleft()

        age = (discord.utils.utcnow() - member.created_at).total_seconds() / 86400
        threshold = int(config["thresholds"]["Suspicious Joins"])

        if len(q) >= threshold:
            action = config.get("raid_action", "lockdown")
            raiders = [uid for _, uid in q]
            q.clear()
            await alert(guild, "🚨 POSSIBLE JOIN RAID",
                        f"{len(raiders)} members joined in {window} seconds. "
                        f"Latest: {member} (`{member.id}`), account age: {age:.1f} days.\n"
                        f"Action: **{action}**")
            if action == "lockdown":
                await lockdown(guild, f"Automatic lockdown: possible join raid ({len(raiders)} joins in {window}s).")
            elif action == "jail":
                jail = getattr(bot, "_cz_jail", None)
                done = 0
                for uid in raiders:
                    m = guild.get_member(uid)
                    if m is None or m.bot or trusted(guild, m) or jail is None:
                        continue
                    if await jail(m, "Anti-Raid: join raid"):
                        done += 1
                await alert(guild, "🔥 RAIDERS SENT TO CONTROVERSY",
                            f"Sent {done} of {len(raiders)} new members to Controversy."
                            + ("" if done else "\nSet up /controversy first (role + channels)."))
            elif action in ("kick", "ban"):
                done = 0
                for uid in raiders:
                    m = guild.get_member(uid)
                    if m is None or m.bot or trusted(guild, m):
                        continue
                    try:
                        if action == "ban":
                            await guild.ban(m, reason="CHILL ZONE Anti-Raid: join raid", delete_message_seconds=0)
                        else:
                            await m.kick(reason="CHILL ZONE Anti-Raid: join raid")
                        done += 1
                    except (discord.Forbidden, discord.HTTPException):
                        pass
                word = "BANNED" if action == "ban" else "KICKED"
                await alert(guild, f"👢 RAID ACCOUNTS {word}", f"{word.title()} {done} of {len(raiders)} new members.")
        elif config.get("raid_new_account_days", 0) and age < config["raid_new_account_days"]:
            act = config.get("raid_new_account_action", "alert")
            why = f"CHILL ZONE Anti-Raid: account younger than {config['raid_new_account_days']} days"
            try:
                if act == "ban":
                    await guild.ban(member, reason=why, delete_message_seconds=0)
                elif act == "kick":
                    await member.kick(reason=why)
                elif act == "jail":
                    jail = getattr(bot, "_cz_jail", None)
                    if not (jail and await jail(member, "Anti-Raid: new account")):
                        act = "alert"
                await alert(guild, "⚠️ NEW ACCOUNT " + {"ban": "BANNED", "kick": "KICKED",
                                                        "jail": "SENT TO CONTROVERSY"}.get(act, "JOINED"),
                            f"{member} (`{member.id}`) account age: {age:.1f} days.", discord.Color.orange())
            except (discord.Forbidden, discord.HTTPException) as e:
                await alert(guild, "NEW ACCOUNT ACTION FAILED", f"{member} (`{member.id}`): {e}")
        elif age < 1:
            await alert(guild, "⚠️ VERY NEW ACCOUNT JOINED",
                        f"{member} (`{member.id}`) account age: {age:.1f} days.", discord.Color.orange())

        # Anti-Bot: only the server owner may add bots
    @bot.listen("on_member_join")
    async def sec_anti_bot(member):
        if not is_chill_zone(member.guild):
            return

        guild = member.guild
        config = C(guild)
        if not member.bot or not config.get("anti_bot", True):
            return

        actor = None

        # Retry audit-log lookup to reduce false kicks from delays
        for attempt in range(5):
            try:
                async for entry in guild.audit_logs(
                    limit=15,
                    action=discord.AuditLogAction.bot_add
                ):
                    target_id = getattr(entry.target, "id", None)
                    age = (discord.utils.utcnow() - entry.created_at).total_seconds()

                    if target_id == member.id and 0 <= age <= 30:
                        actor = entry.user
                        break

            except discord.Forbidden:
                print("Anti-Bot needs View Audit Log permission.")
                break
            except discord.HTTPException as e:
                print("Anti-Bot audit-log error:", e)

            if actor is not None:
                break

            if attempt < 4:
                await asyncio.sleep(2)

        # Owner-added bots are allowed
        if actor is not None and (actor.id == guild.owner_id or trusted(guild, actor) or skipped(guild, actor, "bot")):
            await alert(
                guild,
                "APPROVED BOT",
                f"Bot: {member} (`{member.id}`)\n"
                f"Added by {actor} (owner or whitelisted member).",
                discord.Color.green()
            )
            return

        # Unknown inviter: do not kick without confirmation
        if actor is None:
            await alert(
                guild,
                "⚠️ BOT INVITER UNKNOWN",
                f"Bot: {member} (`{member.id}`)\n"
                "Could not confirm who added this bot. Manual review required.",
                discord.Color.orange()
            )

            if config.get("auto_lockdown") and config.get("anti_nuke"):
                await lockdown(guild, f"Unverified bot addition: {member} ({member.id})")
            return

        # Confirmed non-owner inviter: remove the bot (kick or ban, set in /security)
        try:
            why = f"CHILL ZONE Anti-Bot: Added by non-owner {actor} ({actor.id})."
            if config.get("bot_action", "kick") == "ban":
                await guild.ban(member, reason=why, delete_message_seconds=0)
            else:
                await member.kick(reason=why)
            inviter_done = await punish_inviter(guild, actor, member, config)

            await alert(
                guild,
                "UNAUTHORIZED BOT REMOVED",
                f"Bot: {member} (`{member.id}`)\n"
                f"Confirmed inviter: {actor} (`{actor.id}`)\nInviter: {inviter_done}",
                discord.Color.dark_red()
            )

        except (discord.Forbidden, discord.HTTPException) as e:
            await alert(
                guild,
                "ANTI-BOT KICK FAILED",
                f"Bot: {member} (`{member.id}`)\n"
                f"Confirmed inviter: {actor} (`{actor.id}`)\nError: {e}",
                discord.Color.orange()
            )
    def inviter_mode(config):
        mode = config.get("bot_inviter_action")
        if mode is None:
            mode = "quarantine" if config.get("bot_quarantine_inviter") else "none"
        return mode

    async def punish_inviter(guild, actor, bot_member, config):
        """What happens to whoever added a bot that wasn't allowed."""
        mode = inviter_mode(config)
        if mode == "none" or actor.id == guild.owner_id:
            return "no action"
        why = f"CHILL ZONE Anti-Bot: added an unauthorized bot ({bot_member})"
        try:
            if mode == "quarantine":
                await quarantine_actor(guild, actor, why)
                return "admin roles removed"
            if mode == "ban":
                await guild.ban(discord.Object(id=actor.id), reason=why, delete_message_seconds=0)
                return "banned"
            member = guild.get_member(actor.id) or await guild.fetch_member(actor.id)
            if mode == "kick":
                await member.kick(reason=why)
                return "kicked"
            mins = max(1, min(int(config.get("attacker_timeout_minutes", 60)), 40320))
            await quarantine_actor(guild, actor, why)
            await member.timeout(timedelta(minutes=mins), reason=why)
            return f"timed out {mins} min"
        except (discord.Forbidden, discord.HTTPException) as e:
            return f"{mode} failed: {e}"

    EMOJI_RE = re.compile(r"<a?:\w{2,32}:\d{15,21}>|[\U0001F300-\U0001FAFF\u2600-\u27BF]")

    @bot.listen("on_message")
    async def sec_message(msg):
        if not is_chill_zone(msg.guild):
            return

        if (msg.guild is None or msg.author.bot or trusted(msg.guild, msg.author)
                or skipped(msg.guild, msg.author, "spam")): return
        config = C(msg.guild)
        if not config["anti_spam"]: return
        now = time.monotonic(); q = spam[(msg.guild.id, msg.author.id)]
        q.append((now, msg.content, len(msg.attachments)))
        while q and now-q[0][0] > 10: q.popleft()
        repeated = sum(1 for t, s, _ in q if s and s == msg.content and now - t <= 8)
        flood = sum(1 for t, *_ in q if now - t <= 5)
        files = sum(n for _, _, n in q)
        mentions = len(msg.mentions)+len(msg.role_mentions)
        emojis = len(EMOJI_RE.findall(msg.content or ""))
        invite = "discord.gg/" in msg.content.lower() or "discord.com/invite/" in msg.content.lower()
        reasons = []
        flood_at, files_at, emoji_at = (int(config.get(k, d) or 0) for k, d in
                                        (("spam_flood", 8), ("spam_files", 5), ("spam_emojis", 15)))
        if repeated >= int(config["thresholds"].get("Spam", 5)): reasons.append(f"repeated {repeated} times")
        if mentions >= int(config.get("spam_mentions", 8)): reasons.append(f"{mentions} mentions")
        if flood_at and flood >= flood_at: reasons.append(f"{flood} messages in 5s")
        if files_at and msg.attachments and files >= files_at: reasons.append(f"{files} files in 10s")
        if emoji_at and emojis >= emoji_at: reasons.append(f"{emojis} emojis")
        if (invite and config.get("spam_invites", True)
                and not msg.author.guild_permissions.manage_guild): reasons.append("invite link")
        if reasons:
            act = config.get("spam_action", "alert")
            key = (msg.guild.id, msg.author.id, "spam-punished")
            done = "alert only"
            if act != "alert":
                try:
                    await msg.delete()
                except (discord.Forbidden, discord.NotFound, discord.HTTPException):
                    pass
                done = "message deleted"
            fresh_burst = time.monotonic() - cooldowns.get(key, float("-inf")) > 15
            if act in ("timeout", "kick", "ban") and fresh_burst:
                cooldowns[key] = time.monotonic()
                why = "CHILL ZONE Anti-Spam: " + ", ".join(reasons)
                try:
                    if act == "timeout":
                        mins = max(1, min(int(config.get("spam_timeout_minutes", 10)), 40320))
                        await msg.author.timeout(timedelta(minutes=mins), reason=why)
                        done = f"timed out {mins} min"
                    elif act == "kick":
                        await msg.author.kick(reason=why); done = "kicked"
                    else:
                        await msg.guild.ban(msg.author, reason=why, delete_message_seconds=3600); done = "banned"
                except (discord.Forbidden, discord.HTTPException) as e:
                    done = f"{act} failed: {e}"
            elif act in ("timeout", "kick", "ban"):
                return                           # already punished for this burst
            await alert(msg.guild, "POSSIBLE SPAM",
                        f"Member: {msg.author.mention} (`{msg.author.id}`)\nChannel: {msg.channel.mention}\n"
                        f"Reason: {', '.join(reasons)}\nAction: {done}",
                        discord.Color.orange())

    @bot.listen("on_guild_role_update")
    async def sec_role_update(before, after):
        guild = after.guild
        if guild is None:
            return
        config = C(guild)
        risky = ("administrator", "manage_guild", "manage_roles",
                 "manage_channels", "ban_members", "kick_members", "manage_webhooks")
        added = [p for p in risky if not getattr(before.permissions, p) and getattr(after.permissions, p)]
        changed = (before.name != after.name or before.permissions != after.permissions
                   or before.colour != after.colour or before.hoist != after.hoist
                   or before.mentionable != after.mentionable)
        guard = config.get("admin_guard") and config.get("guard_edits", True) and changed
        if not (guard or (added and config["anti_permission"])):
            return
        actor = await find_actor(guild, discord.AuditLogAction.role_update, after.id)
        if actor is None or actor.id == guild.owner_id or (bot.user and actor.id == bot.user.id):
            return
        if guard and not trusted(guild, actor):
            try:
                await after.edit(name=before.name, permissions=before.permissions, colour=before.colour,
                                 hoist=before.hoist, mentionable=before.mentionable,
                                 reason=f"CHILL ZONE Admin Guard: role edited by non-whitelisted {actor}")
                done = "put back"
            except (discord.Forbidden, discord.HTTPException) as e:
                done = f"could not put back ({e})"
            await alert(guild, "👑 ADMIN GUARD - ROLE EDIT UNDONE",
                        f"Role: {after.mention} (`{after.id}`)\nEdited by: {actor.mention} (`{actor.id}`)\n"
                        f"Result: {done}\nOnly the owner and whitelisted members can edit roles.",
                        discord.Color.orange())
            await record(guild, actor, "Admin Edits", f"Edited role {before.name}", "edits")
        if added and config["anti_permission"] and watching(guild, "perms"):
            await record(guild, actor, "Dangerous Permission Changes",
                         f"Role {after.name} gained permissions: {', '.join(added)}", "perms")

    DANGEROUS_PERMS = (
        "administrator", "manage_guild", "manage_roles",
        "manage_channels", "ban_members", "kick_members", "manage_webhooks"
    )

    @bot.listen("on_member_update")
    async def sec_member_role_grant(before, after):
        if not is_chill_zone(after.guild):
            return

        # Someone was given a role with dangerous permissions (classic takeover step)
        guild = after.guild
        config = C(guild)
        if not config["anti_permission"] or before.roles == after.roles or config.get("role_lock", True):
            return   # Role Lock (below) handles every role, dangerous ones included

        if after.id == guild.owner_id:
            return

        added = [
            r for r in set(after.roles) - set(before.roles)
            if not r.is_default() and not r.managed
            and any(getattr(r.permissions, p, False) for p in DANGEROUS_PERMS)
        ]
        if not added:
            return

        actor = await find_actor(guild, discord.AuditLogAction.member_role_update, after.id)
        names = ", ".join(r.name for r in added)

        if actor is None:
            await alert(guild, "⚠️ DANGEROUS ROLE GRANTED (ACTOR UNKNOWN)",
                        f"Member: {after.mention} (`{after.id}`)\nRoles: {names}\n"
                        "Could not read the audit log. Review manually.",
                        discord.Color.orange())
            return

        # Owner, this bot and trusted members may grant roles freely
        if actor.id == guild.owner_id or (bot.user and actor.id == bot.user.id) or trusted(guild, actor):
            return

        reverted, failed = [], []
        if config.get("revert_role_grants", True):
            for r in added:
                try:
                    await after.remove_roles(r, reason=f"CHILL ZONE: unauthorized dangerous role grant by {actor} ({actor.id})")
                    reverted.append(r.name)
                except (discord.Forbidden, discord.HTTPException):
                    failed.append(r.name)

        await alert(
            guild, "🚨 UNAUTHORIZED DANGEROUS ROLE GRANT",
            f"Granted by: {actor.mention} (`{actor.id}`)\n"
            f"To: {after.mention} (`{after.id}`)\nRoles: {names}\n"
            f"Reverted: {', '.join(reverted) or 'none'}"
            + (f"\nCould not revert: {', '.join(failed)} (check role hierarchy)" if failed else ""),
            discord.Color.dark_red()
        )

        # Repeated grants count toward the anti-nuke threshold
        await record(guild, actor, "Dangerous Permission Changes",
                     f"Gave {after} dangerous roles: {names}", "perms")

    @bot.listen("on_webhooks_update")
    async def sec_webhook(channel):
        if not is_chill_zone(channel.guild):
            return

        if C(channel.guild)["anti_webhook"]:
            await alert(channel.guild, "WEBHOOK CHANGE",
                        f"Webhook configuration changed in {channel.mention}. Review Server Settings → Integrations and the audit log.",
                        discord.Color.orange())

    # ---------- more anti-nuke detectors, read straight from the audit log (actor is verified)
    A = discord.AuditLogAction
    AUDIT_DETECTORS = {
        A.channel_create: ("channel_create", "Channel Creation", "Created channel"),
        A.role_create: ("role_create", "Role Creation", "Created role"),
        A.webhook_create: ("webhook", "Webhook Creation", "Created webhook"),
        A.emoji_delete: ("emoji", "Emoji/Sticker Deletion", "Deleted emoji"),
        A.sticker_delete: ("emoji", "Emoji/Sticker Deletion", "Deleted sticker"),
        A.member_prune: ("prune", "Member Prune", "Pruned inactive members"),
        A.guild_update: ("server", "Server Update", "Changed server settings"),
        A.unban: ("unban", "Mass Unbans", "Unbanned"),
        A.integration_create: ("integration", "Integrations", "Added integration"),
        A.member_update: ("timeout", "Mass Timeouts", "Timed out"),
    }

    @bot.listen("on_audit_log_entry_create")
    async def sec_audit(entry):
        spec = AUDIT_DETECTORS.get(entry.action)
        guild = entry.guild
        if spec is None or guild is None:
            return
        if entry.action == A.member_update and not getattr(entry.changes.after, "timed_out_until", None):
            return   # member_update is only counted when it is a timeout
        c = C(guild)
        if not c["anti_nuke"] or not watching(guild, spec[0]):
            return
        actor = entry.user or guild.get_member(entry.user_id or 0) or bot.get_user(entry.user_id or 0)
        if actor is None:
            return
        name = (getattr(entry.target, "name", None) or getattr(entry.changes.before, "name", None)
                or getattr(entry.changes.after, "name", None) or getattr(entry.target, "id", "?"))
        detail = f"{spec[2]}: {name}"
        if entry.action == A.member_prune:
            detail = f"Pruned {getattr(entry.extra, 'members_removed', '?')} members"
        unsafe = actor.id != guild.owner_id and not (bot.user and actor.id == bot.user.id) and not trusted(guild, actor)
        if entry.action == A.webhook_create and c["anti_webhook"] and unsafe:
            try:
                for hook in await guild.webhooks():
                    if hook.id == getattr(entry.target, "id", None):
                        await hook.delete(reason=f"CHILL ZONE Anti-Webhook: made by non-trusted {actor}")
                        await alert(guild, "🔗 UNAUTHORIZED WEBHOOK DELETED",
                                    f"Webhook: {hook.name}\nMade by: {actor.mention} (`{actor.id}`)", discord.Color.orange())
                        break
            except (discord.Forbidden, discord.HTTPException) as e:
                await alert(guild, "WEBHOOK DELETE FAILED", f"Made by {actor} (`{actor.id}`): {e}")
        if entry.action == A.integration_create and unsafe:
            try:
                target_id = getattr(entry.target, "id", None)
                for integ in await guild.integrations():
                    if integ.id == target_id:
                        await integ.delete(reason=f"CHILL ZONE Anti-Nuke: integration added by non-trusted {actor}")
                        await alert(guild, "🔌 UNAUTHORIZED INTEGRATION REMOVED",
                                    f"Integration: {integ.name}\nAdded by: {actor.mention} (`{actor.id}`)", discord.Color.orange())
                        break
            except (discord.Forbidden, discord.HTTPException) as e:
                await alert(guild, "INTEGRATION REMOVE FAILED", f"Added by {actor} (`{actor.id}`): {e}")
        await record(guild, actor, spec[1], detail, spec[0])

    # ---------- Admin Guard: channel edits are put back, voice moves count toward a limit
    async def find_actor_any(guild, actions, target_id):
        """Who did one of these audit-log actions to target_id (newest first)."""
        for attempt in range(2):
            await asyncio.sleep(1 if attempt == 0 else 2)
            now = time.monotonic()
            try:
                async for entry in guild.audit_logs(limit=20):
                    if entry.action not in actions or entry.id in processed:
                        continue
                    if getattr(entry.target, "id", None) != target_id:
                        continue
                    age = (discord.utils.utcnow() - entry.created_at).total_seconds()
                    if 0 <= age <= 20:
                        processed[entry.id] = now
                        return entry.user
            except discord.Forbidden:
                return None
            except discord.HTTPException as e:
                print("Audit log error:", e)
        return None

    def temp_voice_channel(channel_id):
        tv = sys.modules.get("tempvoice")
        try:
            return str(channel_id) in tv.data["channels"]
        except Exception:
            return False

    def channel_state(ch):
        keys = ("name", "topic", "nsfw", "slowmode_delay", "bitrate", "user_limit", "category_id")
        state = {k: getattr(ch, k, None) for k in keys}
        state["overwrites"] = {(type(t).__name__, t.id): o.pair() for t, o in ch.overwrites.items()}
        return state

    @bot.listen("on_guild_channel_update")
    async def guard_channel_edit(before, after):
        guild = after.guild
        config = C(guild)
        if not (config.get("admin_guard") and config.get("guard_edits", True)):
            return
        if temp_voice_channel(after.id) or channel_state(before) == channel_state(after):
            return                      # only a position change, or a member's own temp VC
        A_ = discord.AuditLogAction
        actor = await find_actor_any(guild, (A_.channel_update, A_.overwrite_create,
                                             A_.overwrite_update, A_.overwrite_delete), after.id)
        if actor is None or actor.id == guild.owner_id or (bot.user and actor.id == bot.user.id) or trusted(guild, actor):
            return
        undo = {"name": before.name, "overwrites": before.overwrites}
        for k in ("topic", "nsfw", "slowmode_delay", "bitrate", "user_limit"):
            if hasattr(before, k) and getattr(before, k) != getattr(after, k, None):
                undo[k] = getattr(before, k)
        if before.category_id != after.category_id and not isinstance(after, discord.CategoryChannel):
            undo["category"] = before.category
        try:
            await after.edit(**undo, reason=f"CHILL ZONE Admin Guard: channel edited by non-whitelisted {actor}")
            done = "put back"
        except (discord.Forbidden, discord.HTTPException, TypeError) as e:
            done = f"could not put back ({e})"
        await alert(guild, "👑 ADMIN GUARD - CHANNEL EDIT UNDONE",
                    f"Channel: {after.mention} (`{after.id}`)\nEdited by: {actor.mention} (`{actor.id}`)\n"
                    f"Result: {done}\nOnly the owner and whitelisted members can edit channels.",
                    discord.Color.orange())
        await record(guild, actor, "Admin Edits", f"Edited channel {before.name}", "edits")

    @bot.listen("on_audit_log_entry_create")
    async def guard_voice(entry):
        guild = entry.guild
        if guild is None or entry.action not in (discord.AuditLogAction.member_move,
                                                 discord.AuditLogAction.member_disconnect):
            return
        config = C(guild)
        if not (config.get("admin_guard") and config.get("guard_vc", True)):
            return
        actor = entry.user or guild.get_member(entry.user_id or 0)
        if actor is None or actor.id == guild.owner_id or (bot.user and actor.id == bot.user.id) or trusted(guild, actor):
            return
        if temp_voice_channel(getattr(getattr(entry.extra, "channel", None), "id", 0)):
            return                      # members managing their own temp VC
        count = int(getattr(entry.extra, "count", 1) or 1)
        word = "Moved" if entry.action == discord.AuditLogAction.member_move else "Disconnected"
        for _ in range(min(count, 10)):
            await record(guild, actor, "Voice Moves", f"{word} members in voice", "voice")

    def config_lock(guild, user):
        c = C(guild)
        return bool(c.get("owner_lock")) and not (user.id == guild.owner_id or trusted(guild, user))

    def security_lock(guild, user):
        """With Admin Guard on, only the owner and Whitelist may change security (else an admin just turns it off)."""
        c = C(guild)
        return bool(c.get("owner_lock") or c.get("admin_guard")) and not (user.id == guild.owner_id or trusted(guild, user))
    bot._cz_config_lock = config_lock

    # ---------- Role Lock: any role given by a non-trusted member is taken back (admins included)
    @bot.listen("on_member_update")
    async def sec_role_lock(before, after):
        guild = after.guild
        if guild is None or before.roles == after.roles:
            return
        config = C(guild)
        if not config.get("role_lock", True):
            return
        added = [r for r in set(after.roles) - set(before.roles)
                 if not r.is_default() and not r.managed]
        if not added:
            return
        actor = await find_actor(guild, A.member_role_update, after.id)
        dangerous = [r for r in added if any(getattr(r.permissions, p, False) for p in DANGEROUS_PERMS)]
        names = ", ".join(r.name for r in added)
        if actor is None:
            if dangerous:
                await alert(guild, "⚠️ ROLE GIVEN (WHO DID IT IS UNKNOWN)",
                            f"Member: {after.mention} (`{after.id}`)\nRoles: {names}\n"
                            "Could not read the audit log. Review manually.", discord.Color.orange())
            return
        # Owner, this bot and whitelisted members/roles may give roles freely
        if actor.id == guild.owner_id or (bot.user and actor.id == bot.user.id) or trusted(guild, actor):
            return
        # Members picking their own normal roles (Onboarding, self-roles) are fine
        if actor.id == after.id and not dangerous:
            return
        reverted, failed = [], []
        try:
            await after.remove_roles(*added, reason=f"CHILL ZONE Role Lock: role given by non-trusted {actor} ({actor.id})")
            reverted = [r.name for r in added]
        except (discord.Forbidden, discord.HTTPException):
            for r in added:
                try:
                    await after.remove_roles(r, reason=f"CHILL ZONE Role Lock: role given by non-trusted {actor} ({actor.id})")
                    reverted.append(r.name)
                except (discord.Forbidden, discord.HTTPException):
                    failed.append(r.name)
        await alert(
            guild, "🔒 ROLE LOCK - ROLE TAKEN BACK",
            f"Given by: {actor.mention} (`{actor.id}`)\nTo: {after.mention} (`{after.id}`)\nRoles: {names}\n"
            f"Taken back: {', '.join(reverted) or 'none'}"
            + (f"\nCould not take back: {', '.join(failed)} (move the bot's role higher)" if failed else "")
            + "\nOnly the owner and whitelisted members can give roles.",
            discord.Color.dark_red() if dangerous else discord.Color.orange())
        if dangerous and watching(guild, "perms") and config["anti_nuke"]:
            await record(guild, actor, "Dangerous Permission Changes",
                         f"Gave {after} dangerous roles: {', '.join(r.name for r in dangerous)}", "perms")

    # ---------- Panic Mode: one tap to lock everything down
    async def panic_on(guild, by):
        c = C(guild)
        if c.get("panic"):
            return None
        c["panic"] = {"since": time.time(), "by": by.id, "invites": False,
                      "prev": {k: c.get(k) for k in ("anti_raid", "raid_action", "raid_new_account_days",
                                                      "raid_new_account_action")}}
        c.update(anti_raid=True, raid_action="ban", raid_new_account_action="kick",
                 raid_new_account_days=max(7, int(c.get("raid_new_account_days") or 0)))
        save()
        locked = await lockdown(guild, f"PANIC MODE by {by}") or guild.id in lockdowns
        invites = False
        try:
            await guild.edit(invites_disabled=True, reason=f"CHILL ZONE Panic Mode by {by}")
            invites = c["panic"]["invites"] = True
        except (discord.Forbidden, discord.HTTPException, TypeError) as e:
            print("Panic: couldn't pause invites:", e)
        save()
        await alert(guild, "🚨 PANIC MODE ON",
                    f"Started by {by.mention}\nChannels locked: {'yes' if locked else 'no'}\n"
                    f"Invites paused: {'yes' if invites else 'no'}\nNew accounts (<7 days) are kicked, raiders banned.",
                    discord.Color.dark_red())
        return locked, invites

    async def panic_off(guild, by):
        c = C(guild)
        state = c.get("panic")
        if not state:
            return None
        c.update(state.get("prev", {}))
        c["panic"] = None
        save()
        if state.get("invites"):
            try:
                await guild.edit(invites_disabled=False, reason=f"CHILL ZONE Panic Mode ended by {by}")
            except (discord.Forbidden, discord.HTTPException, TypeError) as e:
                print("Panic: couldn't resume invites:", e)
        restored = await end_lockdown(guild, by) if guild.id in lockdowns else 0
        await alert(guild, "✅ PANIC MODE OFF", f"Ended by {by.mention}\nChannels restored: {restored or 0}",
                    discord.Color.green())
        return restored or 0

    bot._cz_sec = {"trusted": trusted, "panic_on": panic_on, "panic_off": panic_off,
                   "panic_state": lambda guild: C(guild).get("panic")}   # used by guardian.py

    # Slash commands. Existing bot on_ready guild sync should sync these.
    async def end_lockdown(guild, by):
        snap = lockdowns.get(guild.id)
        if snap is None:
            return None
        restored = 0
        for cid, old_value in snap.items():
            ch = guild.get_channel(cid)
            if ch is None:
                continue
            try:
                ow = ch.overwrites_for(guild.default_role)
                ow.send_messages = old_value
                await ch.set_permissions(guild.default_role, overwrite=ow, reason=f"Unlockdown by {by}")
                restored += 1
            except (discord.Forbidden, discord.HTTPException) as e:
                print("Restore error:", e)
        lockdowns.pop(guild.id, None)
        save_lockdowns()
        await alert(guild, "LOCKDOWN DISABLED", f"Restored {restored} text channels.", discord.Color.green())
        return restored

    # ---------------- premium reply cards for the classic commands (same settings as /security)
    def sw(on):
        return ui.state(on)

    def card(inter, e, f, title, lines, color=None):
        return ui.done_card(e, f, title, [*lines, "-# Also shown in /security setup"], inter.user, color)

    def status_card(e, f, title, rows_, foot="Change everything in one place with /security"):
        body = [f"{ui.icon(e, f)}  **{ui.fancy(title)}**", ""]
        body += [f"{ui.icon(ie, ifb)}  {label}  ›  {val}" for ie, ifb, label, val in rows_]
        body += ["", f"-# {foot}"]
        return ui.footer(discord.Embed(description="\n".join(body), color=ui.BLUE), "CHILL ZONE  •  Security")

    def oops(text):
        return ui.error_card(text)

    @bot.tree.command(name="lockdown", description="Lock every text channel, or end the lockdown")
    @app_commands.describe(action="on = lock all text channels, off = restore them")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    async def lockdown_cmd(inter, action: Optional[Literal["on", "off"]] = None):
        if not allowed(inter): return await denied(inter)
        if action is None:
            return await open_security_page(inter, "settings")
        await inter.response.defer(ephemeral=True)
        if action == "on":
            ok = await lockdown(inter.guild, f"manual request by {inter.user}")
            await inter.followup.send(embed=card(inter, "cz_lock", "🔒", "Lockdown On", [
                f"{ui.icon('cz_lock', '🔒')}  Every text channel is locked", "-# End it with `/lockdown off`"], ui.RED)
                if ok else oops("Lockdown is already on, or I'm missing Manage Channels."), ephemeral=True)
        else:
            restored = await end_lockdown(inter.guild, inter.user)
            if restored is None:
                await inter.followup.send(embed=oops("No lockdown is active. If the bot restarted during one, "
                                                     "check the channel permissions by hand."), ephemeral=True)
            else:
                await inter.followup.send(embed=card(inter, "cz_unlock", "🔓", "Lockdown Ended", [
                    f"{ui.icon('cz_ok', '✅')}  `{restored}` channels opened again"], ui.GREEN), ephemeral=True)

    def id_list_text(ids):
        return "\n".join(f"{ui.icon('cz_user', '👤')}  <@{i}>  ·  `{i}`" for i in ids[:40]) or "-# Nobody yet"

    # ---------------- /antiraid
    antiraid = app_commands.Group(name="antiraid", description="Protection against join raids",
                                  guild_only=True, default_permissions=discord.Permissions(manage_guild=True))

    @antiraid.command(name="toggle", description="Turn anti-raid on or off")
    async def ar_toggle(inter, state: Optional[Literal["enable", "disable"]] = None):
        config = C(inter.guild or TARGET_GUILD_ID)
        if not allowed(inter): return await denied(inter)
        if state is None:
            return await open_security_page(inter, "raid")
        config["anti_raid"] = state == "enable"; save()
        on = config["anti_raid"]
        await inter.response.send_message(embed=card(inter, "cz_raid", "🚨", f"Anti-Raid {'On' if on else 'Off'}", [
            f"{ui.icon('cz_raid', '🚨')}  Anti-Raid  ›  {sw(on)}"], ui.GREEN if on else ui.RED), ephemeral=True)

    @antiraid.command(name="status", description="Show the anti-raid settings")
    async def ar_status(inter):
        config = C(inter.guild or TARGET_GUILD_ID)
        if not allowed(inter): return await denied(inter)
        return await open_security_page(inter, "raid")
        days = int(config.get("raid_new_account_days") or 0)
        await inter.response.send_message(embed=status_card("cz_raid", "🚨", "Anti-Raid", [
            ("cz_on", "🟢", "Status", sw(config["anti_raid"])),
            ("cz_join", "📥", "Raid", f"**`{config['thresholds']['Suspicious Joins']} joins`** in **`{config['raid_window_seconds']}s`**"),
            ("cz_gavel", "🔨", "Raid punishment", f"**`{label_of(RAID_PUNISH, config.get('raid_action', 'lockdown'))}`**"),
            ("cz_people", "👥", "Minimum account age", f"**`{days} days`**" if days else "**`off`**"),
            ("cz_list", "✅", "Whitelisted", f"**`{len(config.get('raid_whitelist', []))}`**"),
            ("cz_block", "⛔", "Blacklisted", f"**`{len(config.get('raid_blacklist', []))}`**"),
            ("cz_lock", "🔒", "Lockdown", "**`ACTIVE`**" if inter.guild.id in lockdowns else "**`Inactive`**"),
        ]), ephemeral=True)

    @antiraid.command(name="threshold", description="How many joins in how many seconds counts as a raid")
    async def ar_threshold(inter, joins: Optional[app_commands.Range[int, 3, 100]] = None,
                           seconds: Optional[app_commands.Range[int, 5, 600]] = None):
        config = C(inter.guild or TARGET_GUILD_ID)
        if not allowed(inter): return await denied(inter)
        if joins is None or seconds is None:
            return await open_security_page(inter, "raid")
        config["thresholds"]["Suspicious Joins"] = joins
        config["raid_window_seconds"] = seconds; save()
        await inter.response.send_message(embed=card(inter, "cz_gauge", "📊", "Raid Limit Set", [
            f"{ui.icon('cz_join', '📥')}  Joins  ›  **`{joins}`**",
            f"{ui.icon('cz_timer', '⏱️')}  Within  ›  **`{seconds} seconds`**"]), ephemeral=True)

    @antiraid.command(name="action", description="What to do when a raid is detected")
    @app_commands.describe(action="alert = warn the mods, lockdown = lock channels, kick/ban = remove the raiders, "
                                  "jail = send them to Controversy")
    async def ar_action(inter, action: Optional[Literal["alert", "lockdown", "kick", "ban", "jail"]] = None):
        config = C(inter.guild or TARGET_GUILD_ID)
        if not allowed(inter): return await denied(inter)
        if action is None:
            return await open_security_page(inter, "raid")
        config["raid_action"] = action; save()
        await inter.response.send_message(embed=card(inter, "cz_gavel", "🔨", "Raid Punishment Set", [
            f"{ui.icon('cz_gavel', '🔨')}  On a raid  ›  **`{label_of(RAID_PUNISH, action)}`**",
            "-# " + next(o[2] for o in RAID_PUNISH if o[0] == action)]), ephemeral=True)

    @antiraid.command(name="whitelist", description="Members who never count as raid joins")
    async def ar_whitelist(inter, action: Literal["add", "remove", "list"], user: Optional[discord.User] = None):
        config = C(inter.guild or TARGET_GUILD_ID)
        if not allowed(inter): return await denied(inter)
        ids = config.setdefault("raid_whitelist", [])
        if action == "list":
            return await inter.response.send_message(embed=status_card("cz_list", "✅", "Raid Whitelist", [],
                foot=f"{len(ids)} members never count as raid joins").copy().add_field(
                name="\u200b", value=id_list_text(ids)[:1024]), ephemeral=True)
        if user is None:
            return await inter.response.send_message(embed=oops("Pick a user."), ephemeral=True)
        if action == "add" and user.id not in ids: ids.append(user.id)
        if action == "remove" and user.id in ids: ids.remove(user.id)
        save()
        await inter.response.send_message(embed=card(inter, "cz_list", "✅", "Raid Whitelist Updated", [
            f"{ui.icon('cz_ok' if action == 'add' else 'cz_error', '✅')}  {'Added' if action == 'add' else 'Removed'}  ›  {user.mention}",
            f"-# {len(ids)} members on the raid whitelist"]), ephemeral=True)

    @antiraid.command(name="blacklist", description="Users who get banned the moment they join (user ID works)")
    async def ar_blacklist(inter, action: Literal["add", "remove", "list"], user_id: Optional[str] = None):
        config = C(inter.guild or TARGET_GUILD_ID)
        if not allowed(inter): return await denied(inter)
        ids = config.setdefault("raid_blacklist", [])
        if action == "list":
            return await inter.response.send_message(embed=status_card("cz_block", "⛔", "Raid Blacklist", [],
                foot=f"{len(ids)} users are banned the moment they join").add_field(
                name="\u200b", value=id_list_text(ids)[:1024]), ephemeral=True)
        if not user_id or not user_id.strip().isdigit():
            return await inter.response.send_message(embed=oops("Give the numeric user ID (right-click → Copy User ID)."),
                                                     ephemeral=True)
        uid = int(user_id.strip())
        if uid == inter.guild.owner_id:
            return await inter.response.send_message(embed=oops("You can't blacklist the owner."), ephemeral=True)
        if action == "add" and uid not in ids: ids.append(uid)
        if action == "remove" and uid in ids: ids.remove(uid)
        save()
        await inter.response.send_message(embed=card(inter, "cz_block", "⛔", "Raid Blacklist Updated", [
            f"{ui.icon('cz_ok' if action == 'add' else 'cz_error', '✅')}  {'Added' if action == 'add' else 'Removed'}  ›  <@{uid}>",
            f"-# {len(ids)} users on the blacklist"]), ephemeral=True)

    @antiraid.command(name="lockdown", description="Emergency: lock every text channel right now")
    async def ar_lockdown(inter):
        if not allowed(inter): return await denied(inter)
        await inter.response.defer(ephemeral=True)
        ok = await lockdown(inter.guild, f"emergency anti-raid lockdown by {inter.user}")
        await inter.followup.send(embed=card(inter, "cz_lock", "🔒", "Emergency Lockdown", [
            f"{ui.icon('cz_lock', '🔒')}  Every text channel is locked", "-# End it with `/lockdown off`"], ui.RED)
            if ok else oops("Lockdown is already on, or I'm missing Manage Channels."), ephemeral=True)

    # ---------------- /antinuke
    antinuke = app_commands.Group(name="antinuke", description="Protection against server nukes",
                                  guild_only=True, default_permissions=discord.Permissions(manage_guild=True))

    @antinuke.command(name="toggle", description="Turn anti-nuke on or off (owner only)")
    async def an_toggle(inter, state: Optional[Literal["enable", "disable"]] = None):
        config = C(inter.guild or TARGET_GUILD_ID)
        if not owner_only(inter): return await denied_owner(inter)
        if state is None:
            return await open_security_page(inter, "nuke")
        config["anti_nuke"] = state == "enable"; save()
        on = config["anti_nuke"]
        await inter.response.send_message(embed=card(inter, "cz_nuke", "💣", f"Anti-Nuke {'On' if on else 'Off'}", [
            f"{ui.icon('cz_nuke', '💣')}  Anti-Nuke  ›  {sw(on)}"], ui.GREEN if on else ui.RED), ephemeral=True)

    @antinuke.command(name="status", description="Show the anti-nuke settings")
    async def an_status(inter):
        config = C(inter.guild or TARGET_GUILD_ID)
        if not allowed(inter): return await denied(inter)
        return await open_security_page(inter, "nuke")
        t, w = config["thresholds"], config["window_seconds"]
        mode = config.get("attacker_action", "ban")
        watch = config.get("nuke_watch", {})
        on_now = sum(1 for k, *_ in NUKE_WATCH if watch.get(k, True))
        e = status_card("cz_nuke", "💣", "Anti-Nuke", [
            ("cz_on", "🟢", "Status", sw(config["anti_nuke"])),
            ("cz_shield", "🛡️", "Auto-Quarantine", sw(config.get("auto_quarantine", True))),
            ("cz_lock", "🔒", "Auto-Lockdown", sw(config["auto_lockdown"])),
            ("cz_lock", "🔐", "Role Lock", sw(config.get("role_lock", True))),
            ("cz_gavel", "🔨", "Punishment", f"**`{label_of(NUKE_PUNISH, mode)}`**"
             + (f"  ·  `{config.get('attacker_timeout_minutes', 60)} min`" if mode == "timeout" else "")),
            ("cz_list", "✅", "Whitelisted", f"**`{len(config['trusted_ids'])}`** members"),
            ("cz_gauge", "📊", "Detectors", f"**`{on_now}/{len(NUKE_WATCH)}`** on  ·  all within **`{w}s`**"),
        ])
        limits = "\n".join(f"{ui.icon(*WATCH_ICONS.get(k, ('cz_shield', '🛡️')))}  {label}  ›  "
                           + (f"**`{t.get(lim, 3)}`**" if watch.get(k, True) else "`off`")
                           for k, label, _sub, lim in NUKE_WATCH)
        e.add_field(name="Limits", value=limits[:1024], inline=False)
        await inter.response.send_message(embed=e, ephemeral=True)

    @antinuke.command(name="whitelist", description="Trusted members security never punishes (owner only)")
    async def an_whitelist(inter, action: Literal["add", "remove", "list"], member: Optional[discord.Member] = None):
        config = C(inter.guild or TARGET_GUILD_ID)
        if action == "list":
            if not allowed(inter): return await denied(inter)
            ids = config["trusted_ids"]
            return await inter.response.send_message(embed=status_card("cz_list", "✅", "Whitelist", [],
                foot=f"{len(ids)} members are never punished by security").add_field(
                name="\u200b", value=id_list_text(ids)[:1024]), ephemeral=True)
        if not owner_only(inter): return await denied_owner(inter)
        if member is None:
            return await inter.response.send_message(embed=oops("Pick a member."), ephemeral=True)
        if action == "add" and member.id not in config["trusted_ids"]:
            config["trusted_ids"].append(member.id)
        if action == "remove":
            config["trusted_ids"] = [x for x in config["trusted_ids"] if x != member.id]
        save()
        await inter.response.send_message(embed=card(inter, "cz_list", "✅", "Whitelist Updated", [
            f"{ui.icon('cz_ok' if action == 'add' else 'cz_error', '✅')}  {'Added' if action == 'add' else 'Removed'}  ›  {member.mention}",
            f"-# {len(config['trusted_ids'])} members on the whitelist"]), ephemeral=True)

    for _dup in ("whitelist", "blacklist", "lockdown"):        # same as /whitelist, /blacklist, /lockdown
        antiraid.remove_command(_dup)
    antinuke.remove_command("whitelist")
    bot.tree.add_command(antiraid)
    bot.tree.add_command(antinuke)

    @bot.tree.command(name="anti_spam", description="Enable or disable anti-spam detection")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    async def anti_spam(inter, enabled: Optional[bool] = None):
        config = C(inter.guild or TARGET_GUILD_ID)
        if not allowed(inter): return await denied(inter)
        if enabled is None:
            return await open_security_page(inter, "spam")
        config["anti_spam"] = enabled; save()
        lines = [f"{ui.icon('cz_spam', '💬')}  Security Center › Anti-Spam  ›  {sw(enabled)}"]
        mod_cfg, mod_save = getattr(bot, "_cz_mod_cfg", None), getattr(bot, "_cz_mod_save", None)
        if mod_cfg and mod_save:
            am = mod_cfg(inter.guild.id)["automod"]
            am.setdefault("antispam", {})["on"] = enabled
            await mod_save(inter.guild.id)
            lines.append(f"{ui.icon('cz_robot', '🤖')}  AutoMod › Anti Spam  ›  {sw(enabled)}")
            if enabled and not am.get("enabled"):
                lines.append("-# AutoMod itself is off: turn it on in /automod setup")
        await inter.response.send_message(embed=ui.done_card("cz_spam", "💬", f"Anti-Spam {'On' if enabled else 'Off'}",
                                          lines, inter.user, ui.GREEN if enabled else ui.RED), ephemeral=True)

    @bot.tree.command(name="anti_bot", description="Enable or disable Anti-Bot protection")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    async def anti_bot(inter, enabled: Optional[bool] = None):
        config = C(inter.guild or TARGET_GUILD_ID)
        if not owner_only(inter): return await denied_owner(inter)
        if enabled is None:
            return await open_security_page(inter, "bot")
        config["anti_bot"] = enabled
        save()
        await inter.response.send_message(embed=card(inter, "cz_robot", "🤖", f"Anti-Bot {'On' if enabled else 'Off'}", [
            f"{ui.icon('cz_robot', '🤖')}  Anti-Bot  ›  {sw(enabled)}",
            f"-# Bot punishment  ›  `{label_of(BOT_PUNISH, config.get('bot_action', 'kick'))}`"],
            ui.GREEN if enabled else ui.RED), ephemeral=True)

    @bot.tree.command(name="punishment", description="Choose what happens to attackers: ban, kick or timeout")
    @app_commands.describe(action="What to do to a confirmed attacker",
                           minutes="Timeout length in minutes (only used for timeout)")
    @app_commands.choices(action=[
        app_commands.Choice(name="Ban (strongest, recommended)", value="ban"),
        app_commands.Choice(name="Kick", value="kick"),
        app_commands.Choice(name="Timeout", value="timeout"),
    ])
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    async def punishment(inter, action: Optional[app_commands.Choice[str]] = None,
                         minutes: app_commands.Range[int, 1, 40320] = 60):
        config = C(inter.guild or TARGET_GUILD_ID)
        if not owner_only(inter): return await denied_owner(inter)
        if action is None:
            return await open_security_page(inter, "nuke")
        config["attacker_action"] = action.value
        config["attacker_timeout_minutes"] = int(minutes)
        save()
        lines = [f"{ui.icon('cz_gavel', '🔨')}  Attackers  ›  **`{label_of(NUKE_PUNISH, action.value)}`**"
                 + (f"  ·  `{minutes} min`" if action.value == "timeout" else ""),
                 "-# Their admin roles are removed first"]
        if action.value == "timeout":
            lines.append("-# If a timeout fails they are kicked, rogue bots are always kicked")
        await inter.response.send_message(embed=card(inter, "cz_gavel", "🔨", "Anti-Nuke Punishment Set", lines),
                                          ephemeral=True)

    @bot.tree.command(name="backup_server", description="Save channels, roles and permission overwrites to JSON")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    async def backup_server(inter):
        if not allowed(inter): return await denied(inter)
        await inter.response.defer(ephemeral=True); g = inter.guild
        filename, data = make_backup(g, await backup_extras(g))
        await inter.followup.send(embed=ui.done_card("cz_server", "💾", "Backup Saved", [
            f"{ui.icon('cz_name', '🏷️')}  Roles  ›  **`{len(data['roles'])}`**",
            f"{ui.icon('cz_hash', '#️⃣')}  Channels  ›  **`{len(data['channels'])}`**",
            f"-# `{os.path.basename(filename)}`  ·  no messages or member data"], inter.user), ephemeral=True)

    # ================= /security : premium Security Center (works in every server) =================
    import cz_ui as ui
    ui.bind(bot)

    # ================= Protection Tools: scan, verification, recovery, server guard, name filter, report =========
    import glob as _glob
    import random as _random

    DANGER_NAMES = {
        "administrator": "Administrator", "manage_guild": "Manage Server", "manage_roles": "Manage Roles",
        "manage_channels": "Manage Channels", "ban_members": "Ban", "kick_members": "Kick",
        "manage_webhooks": "Manage Webhooks", "mention_everyone": "Mention @everyone",
    }

    # ---------- backups
    async def backup_extras(g):
        """Emojis and the ban list (these need Discord calls, so they are read before make_backup)."""
        extra = {"emojis": [{"name": e.name, "url": str(e.url), "animated": e.animated} for e in g.emojis],
                 "bans": []}
        if g.me and g.me.guild_permissions.ban_members:
            try:
                async for entry in g.bans(limit=2000):
                    extra["bans"].append({"id": entry.user.id, "name": str(entry.user),
                                          "reason": (entry.reason or "")[:200]})
            except (discord.Forbidden, discord.HTTPException):
                pass
        return extra

    def make_backup(g, extra=None):
        data = {"guild_id": g.id, "guild_name": g.name, "created_at": discord.utils.utcnow().isoformat(),
                "roles": [{"id": r.id, "name": r.name, "permissions": r.permissions.value, "color": r.color.value,
                           "hoist": r.hoist, "mentionable": r.mentionable, "position": r.position}
                          for r in g.roles if not r.is_default() and not r.managed],
                "channels": []}
        for ch in g.channels:
            if temp_voice_channel(ch.id):
                continue                      # members' own temp VCs are not worth restoring
            data["channels"].append({
                "id": ch.id, "name": ch.name, "type": str(ch.type), "category_id": ch.category_id,
                "position": ch.position, "topic": getattr(ch, "topic", None), "nsfw": getattr(ch, "nsfw", False),
                "slowmode_delay": getattr(ch, "slowmode_delay", 0), "bitrate": getattr(ch, "bitrate", None),
                "user_limit": getattr(ch, "user_limit", 0),
                "overwrites": [{"target_id": t.id, "target_type": "role" if isinstance(t, discord.Role) else "member",
                                "allow": ow.pair()[0].value, "deny": ow.pair()[1].value}
                               for t, ow in ch.overwrites.items()]})
        data.update(extra or {})
        filename = os.path.join(backup_dir, f"guild_{g.id}_{int(time.time())}.json")
        with open(filename, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        old = backups_of(g.id)[7:]           # keep the newest 7
        for path in old:
            try:
                os.remove(path)
            except OSError:
                pass
        return filename, data

    def backups_of(guild_id):
        """Backup files of one server, newest first."""
        files = _glob.glob(os.path.join(backup_dir, f"guild_{guild_id}_*.json"))
        def stamp(p):
            try:
                return int(os.path.basename(p).rsplit("_", 1)[1].split(".")[0])
            except (IndexError, ValueError):
                return 0
        return sorted(files, key=stamp, reverse=True)

    def latest_backup(guild_id):
        files = backups_of(guild_id)
        if not files:
            return None, None
        try:
            with open(files[0], encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return files[0], None
        return files[0], data

    def backup_time(path):
        try:
            return int(os.path.basename(path).rsplit("_", 1)[1].split(".")[0])
        except (IndexError, ValueError, AttributeError):
            return None

    async def restore_missing(guild, by, progress=None, source_id=None):
        """Re-create roles and channels from the newest backup that no longer exist. Nothing else is touched.
        With source_id, the newest backup of ANOTHER server is copied into this one (server clone)."""
        path, data = latest_backup(source_id or guild.id)
        if not data:
            return None
        why = f"CHILL ZONE {'Clone' if source_id else 'Recovery'} by {by}"
        role_map = {guild.id: guild.default_role.id, data.get("guild_id", guild.id): guild.default_role.id}
        roles_made, chans_made, failed = 0, 0, []
        have_roles = {r.id for r in guild.roles}
        for r in sorted(data.get("roles", []), key=lambda r: r.get("position", 0)):
            if r["id"] in have_roles:
                role_map[r["id"]] = r["id"]
                continue
            try:
                new = await guild.create_role(name=r["name"], permissions=discord.Permissions(r["permissions"]),
                                              colour=discord.Colour(r.get("color", 0)), hoist=r.get("hoist", False),
                                              mentionable=r.get("mentionable", False), reason=why)
                role_map[r["id"]] = new.id
                roles_made += 1
            except (discord.Forbidden, discord.HTTPException):
                failed.append(f"role {r['name']}")
            await asyncio.sleep(0.4)

        def overwrites(ch):
            out = {}
            for o in ch.get("overwrites", []):
                if o["target_type"] == "role":
                    target = guild.get_role(role_map.get(o["target_id"], o["target_id"]))
                else:
                    target = guild.get_member(o["target_id"])
                if target is not None:
                    out[target] = discord.PermissionOverwrite.from_pair(discord.Permissions(o["allow"]),
                                                                        discord.Permissions(o["deny"]))
            return out

        have = {c.id for c in guild.channels}
        cat_map = {}
        chans = data.get("channels", [])
        for ch in sorted([c for c in chans if c["type"] == "category"], key=lambda c: c.get("position", 0)):
            if ch["id"] in have:
                cat_map[ch["id"]] = ch["id"]
                continue
            try:
                new = await guild.create_category(ch["name"], overwrites=overwrites(ch), reason=why)
                cat_map[ch["id"]] = new.id
                chans_made += 1
            except (discord.Forbidden, discord.HTTPException):
                failed.append(f"category {ch['name']}")
            await asyncio.sleep(0.5)
        for ch in sorted([c for c in chans if c["type"] != "category"], key=lambda c: c.get("position", 0)):
            if ch["id"] in have:
                continue
            cat_id = cat_map.get(ch.get("category_id"), ch.get("category_id"))
            cat = guild.get_channel(cat_id) if cat_id else None
            kw = {"name": ch["name"], "overwrites": overwrites(ch), "reason": why}
            if isinstance(cat, discord.CategoryChannel):
                kw["category"] = cat
            try:
                kind = ch["type"]
                if kind in ("text", "news"):
                    await guild.create_text_channel(topic=ch.get("topic"), nsfw=bool(ch.get("nsfw")),
                                                    slowmode_delay=int(ch.get("slowmode_delay") or 0), **kw)
                elif kind == "voice":
                    await guild.create_voice_channel(bitrate=min(int(ch.get("bitrate") or 64000), guild.bitrate_limit),
                                                     user_limit=int(ch.get("user_limit") or 0), **kw)
                elif kind == "stage_voice":
                    await guild.create_stage_channel(**kw)
                elif kind == "forum":
                    await guild.create_forum(**kw)
                else:
                    continue
                chans_made += 1
                if progress and chans_made % 5 == 0:
                    await progress(roles_made, chans_made)
            except (discord.Forbidden, discord.HTTPException, TypeError):
                failed.append(f"#{ch['name']}")
            await asyncio.sleep(0.6)
        have_emojis = {e.name for e in guild.emojis}
        emojis_made = 0
        for e in data.get("emojis", []):
            if e["name"] in have_emojis or len(guild.emojis) >= guild.emoji_limit:
                continue
            try:
                image = await bot.http.get_from_cdn(e["url"])
                await guild.create_custom_emoji(name=e["name"], image=image, reason=why)
                emojis_made += 1
            except (discord.Forbidden, discord.HTTPException, discord.NotFound):
                failed.append(f":{e['name']}:")
            await asyncio.sleep(1)
        await alert(guild, "♻️ RECOVERY FINISHED",
                    f"Started by {by.mention}\nRoles re-created: {roles_made}\nChannels re-created: {chans_made}"
                    f"\nEmojis re-created: {emojis_made}"
                    + (f"\nCould not make: {', '.join(failed[:10])}" if failed else ""), discord.Color.green())
        return roles_made, chans_made, failed, backup_time(path)

    # ---------- weekly report
    REPORT_KINDS = [   # key, words in the alert title, neon emoji, fallback, label
        ("scam", ("SCAM",), "cz_hook", "🎣", "Scam links blocked"),
        ("names", ("NAME FILTER",), "cz_block", "🚫", "Scam names blocked"),
        ("server", ("SERVER GUARD",), "cz_server", "🖥️", "Server changes undone"),
        ("verify", ("VERIF",), "cz_ok", "✅", "Verification events"),
        ("nuke", ("NUKE", "ATTACKER", "ADMIN GUARD"), "cz_nuke", "💣", "Nuke attempts stopped"),
        ("raid", ("RAID", "NEW ACCOUNT", "BLACKLIST"), "cz_raid", "🚨", "Raid alerts"),
        ("spam", ("SPAM",), "cz_spam", "💬", "Spam caught"),
        ("bot", ("BOT",), "cz_robot", "🤖", "Bots checked"),
        ("roles", ("ROLE",), "cz_lock", "🔐", "Roles taken back"),
        ("hooks", ("WEBHOOK", "INTEGRATION"), "cz_link", "🔗", "Webhooks / apps removed"),
        ("lock", ("LOCKDOWN", "PANIC"), "cz_lock", "🔒", "Lockdowns"),
    ]

    def tally(guild, title):
        t = title.upper()
        if "REPORT" in t:
            return
        kind = next((k for k, words, *_ in REPORT_KINDS if any(w in t for w in words)), "other")
        rep = C(guild).setdefault("report", {"since": None, "counts": {}})
        if not rep.get("since"):
            rep["since"] = time.time()
        counts = rep.setdefault("counts", {})
        counts[kind] = counts.get(kind, 0) + 1
        save()

    def report_embed(guild):
        c = C(guild)
        rep = c.get("report") or {}
        counts = rep.get("counts") or {}
        since = int(rep.get("since") or time.time())
        lines = [f"{ui.icon(e, f)}  {label}  ›  **`{counts[k]}`**"
                 for k, _w, e, f, label in REPORT_KINDS if counts.get(k)]
        if counts.get("other"):
            lines.append(f"{ui.icon('cz_info', 'ℹ️')}  Other alerts  ›  **`{counts['other']}`**")
        total = sum(counts.values())
        mods = [("Anti-Nuke", c["anti_nuke"]), ("Anti-Raid", c["anti_raid"]), ("Anti-Spam", c["anti_spam"]),
                ("Anti-Bot", c.get("anti_bot", True)), ("Server Guard", c.get("server_guard")),
                ("Verification", (c.get("verify") or {}).get("on"))]
        body = [f"{ui.icon('cz_scroll', '📜')}  **{ui.fancy('Weekly Security Report')}**",
                f"-# {guild.name}  ·  since <t:{since}:D>", "",
                *(lines or [f"{ui.icon('cz_ok', '✅')}  All quiet  ·  nothing happened this week"]),
                "", f"{ui.icon('cz_shield', '🛡️')}  **{total}** alert(s) in total",
                "-# " + "  ·  ".join(f"{name} {'🟢' if on else '🔴'}" for name, on in mods),
                "-# Run **Security Scan** in /security setup → Settings & Tools to check for weak spots"]
        return ui.footer(discord.Embed(description="\n".join(body)[:4000], color=ui.BLUE), "CHILL ZONE  •  Security")

    # ---------- security scan
    def scan_embed(guild):
        me, c = guild.me, C(guild)
        problems, good = [], []          # (level 3 = serious, 2 = medium, 1 = tip, text)
        ev = guild.default_role.permissions
        bad = [DANGER_NAMES[p] for p in DANGER_NAMES if getattr(ev, p, False)]
        if bad:
            problems.append((3, f"@everyone can use **{', '.join(bad)}**"))
        else:
            good.append("@everyone has no dangerous powers")
        admin_humans = {m.id for m in guild.members if not m.bot and m.guild_permissions.administrator}
        if len(admin_humans) > 5:
            problems.append((2, f"**{len(admin_humans)}** members have Administrator  ·  fewer is safer"))
        else:
            good.append(f"Only {len(admin_humans)} member(s) with Administrator")
        admin_bots = [m.display_name for m in guild.members
                      if m.bot and m != me and m.guild_permissions.administrator]
        if admin_bots:
            problems.append((2, f"Other bots with Administrator: **{', '.join(admin_bots[:5])}**"
                                + (f" +{len(admin_bots) - 5}" if len(admin_bots) > 5 else "")))
        if me is not None:
            risky_above = [r for r in guild.roles if r > me.top_role and not r.managed
                           and any(getattr(r.permissions, p, False) for p in DANGER_NAMES if p != "mention_everyone")]
            if risky_above:
                problems.append((3, f"**{len(risky_above)}** powerful role(s) are above my role, so I can't stop "
                                    "members who have them  ·  drag **CHILL ZONE BOT** higher"))
            else:
                good.append("My role is above every powerful role")
            need = {"view_audit_log": "View Audit Log", "manage_roles": "Manage Roles",
                    "manage_channels": "Manage Channels", "ban_members": "Ban", "kick_members": "Kick",
                    "moderate_members": "Timeout", "manage_webhooks": "Manage Webhooks", "manage_guild": "Manage Server"}
            missing = [label for p, label in need.items() if not getattr(me.guild_permissions, p, False)]
            if missing:
                problems.append((3 if "View Audit Log" in missing else 2,
                                 f"I'm missing **{', '.join(missing)}**  ·  some protection can't work"))
            else:
                good.append("I have every permission I need")
        for name, on in (("Anti-Nuke", c["anti_nuke"]), ("Anti-Raid", c["anti_raid"]),
                         ("Anti-Spam", c["anti_spam"]), ("Anti-Bot", c.get("anti_bot", True))):
            if not on:
                problems.append((2, f"**{name}** is off"))
        if all((c["anti_nuke"], c["anti_raid"], c["anti_spam"], c.get("anti_bot", True))):
            good.append("Anti-Nuke, Anti-Raid, Anti-Spam and Anti-Bot are on")
        if not c.get("log_channel_id"):
            problems.append((2, "No security log channel  ·  you won't see alerts"))
        if getattr(guild.mfa_level, "value", guild.mfa_level) == 0:
            problems.append((1, "2FA for moderators is off  ·  Server Settings → Safety Setup"))
        if getattr(guild.verification_level, "value", 0) <= 1:
            problems.append((1, "Discord verification level is low  ·  Server Settings → Safety Setup"))
        if getattr(guild.explicit_content_filter, "value", 1) == 0:
            problems.append((1, "Explicit media filter is off"))
        if not backups_of(guild.id):
            problems.append((1, "No server backup yet  ·  press **Backup now** in Recovery"))
        if not c.get("server_guard"):
            problems.append((1, "Server Guard is off  ·  name / icon changes aren't undone"))

        score = max(0, 100 - sum({3: 15, 2: 8, 1: 3}[lvl] for lvl, _ in problems))
        grade, color = ((("Excellent", ui.GREEN) if score >= 90 else ("Good", ui.BLUE) if score >= 70
                         else ("Risky", discord.Color.orange()) if score >= 50 else ("Danger", ui.RED)))
        bar = "▰" * round(score / 10) + "▱" * (10 - round(score / 10))
        marks = {3: "🔴", 2: "🟠", 1: "🟡"}
        body = [f"{ui.icon('cz_shield', '🛡️')}  **{ui.fancy('Security Scan')}**", f"-# {guild.name}", "",
                f"**{score}/100**  ·  {grade}\n{bar}", ""]
        if problems:
            body.append(f"{ui.icon('cz_warn', '⚠️')}  **Fix these**")
            body += [f"{marks[lvl]}  {text}" for lvl, text in sorted(problems, key=lambda p: -p[0])[:12]]
            body.append("")
        if good:
            body.append(f"{ui.icon('cz_ok', '✅')}  **Looking good**")
            body += [f"-# ✓ {g}" for g in good[:6]]
        body.append("-# 🔴 serious  ·  🟠 should fix  ·  🟡 tip")
        return ui.footer(discord.Embed(description="\n".join(body)[:4000], color=color), "CHILL ZONE  •  Security Scan")

    # ---------- server guard: undo name / icon / banner / vanity changes by non-whitelisted members
    @bot.listen("on_guild_update")
    async def guard_server(before, after):
        c = C(after)
        if not c.get("server_guard"):
            return
        undo, changed = {}, []
        if before.name != after.name:
            undo["name"], _ = before.name, changed.append("name")
        if before.description != after.description:
            undo["description"], _ = before.description, changed.append("description")
        if before.verification_level != after.verification_level:
            undo["verification_level"], _ = before.verification_level, changed.append("verification level")
        for key in ("icon", "banner", "splash"):
            old, new = getattr(before, key), getattr(after, key)
            if old != new:
                changed.append(key)
                try:
                    undo[key] = await old.read() if old else None
                except (discord.HTTPException, discord.NotFound):
                    pass
        if before.vanity_url_code != after.vanity_url_code and before.vanity_url_code:
            changed.append("vanity link")
            undo["vanity_code"] = before.vanity_url_code
        if not changed:
            return
        actor = await find_actor(after, discord.AuditLogAction.guild_update, after.id)
        if actor is None or actor.id == after.owner_id or (bot.user and actor.id == bot.user.id) or trusted(after, actor):
            return
        why = f"CHILL ZONE Server Guard: changed by non-whitelisted {actor}"
        done, failed = [], []
        try:
            await after.edit(**undo, reason=why)
            done = changed
        except (discord.Forbidden, discord.HTTPException, TypeError, ValueError):
            for key, value in undo.items():           # one by one, so one failure doesn't block the rest
                try:
                    await after.edit(**{key: value}, reason=why)
                    done.append(key)
                except (discord.Forbidden, discord.HTTPException, TypeError, ValueError):
                    failed.append(key)
        await alert(after, "🖥️ SERVER GUARD - CHANGE UNDONE",
                    f"Changed by: {actor.mention} (`{actor.id}`)\nWhat: {', '.join(changed)}\n"
                    f"Put back: {', '.join(done) or 'nothing'}"
                    + (f"\nCould not put back: {', '.join(failed)}" if failed else "")
                    + "\nOnly the owner and whitelisted members can change the server.", discord.Color.orange())
        await record(after, actor, "Server Update", f"Changed {', '.join(changed)}", "server")

    # ---------- name filter: scam names on join
    def name_hit(member, words):
        names = " ".join(n for n in (member.name, getattr(member, "global_name", None), member.display_name) if n).lower()
        squashed = re.sub(r"[^a-z0-9]", "", names)
        for w in words:
            w = (w or "").strip().lower()
            if not w:
                continue
            if w in names or (len(w) > 5 and re.sub(r"[^a-z0-9]", "", w) in squashed):
                return w
        return None

    @bot.listen("on_member_join")
    async def name_filter_join(member):
        guild = member.guild
        nf = C(guild).get("name_filter") or {}
        if not nf.get("on") or member.bot or trusted(guild, member) or member.id in C(guild).get("raid_whitelist", []):
            return
        word = name_hit(member, nf.get("words", []))
        if not word:
            return
        act = nf.get("action", "kick")
        why = f"CHILL ZONE Name Filter: name contains '{word}'"
        result = "alert only"
        try:
            if act == "ban":
                await guild.ban(member, reason=why, delete_message_seconds=0); result = "banned"
            elif act == "kick":
                await member.kick(reason=why); result = "kicked"
            elif act == "jail":
                jail = getattr(bot, "_cz_jail", None)
                result = "sent to Controversy" if jail and await jail(member, "Name Filter") else "alert only"
        except (discord.Forbidden, discord.HTTPException) as e:
            result = f"{act} failed: {e}"
        await alert(guild, "🚫 NAME FILTER - " + result.split(" ")[0].upper(),
                    f"Member: {member} (`{member.id}`)\nMatched: `{word}`\nAction: {result}", discord.Color.orange())

    # ---------- verification
    class VerifyMath(discord.ui.Modal):
        def __init__(self, role):
            super().__init__(title="Quick check", timeout=300)
            self.role = role
            self.a, self.b = _random.randint(2, 9), _random.randint(2, 9)
            self.box = discord.ui.TextInput(max_length=3, placeholder="Your answer")
            self.add_item(discord.ui.Label(text=f"What is {self.a} + {self.b} ?",
                                           description="Answer to unlock the server", component=self.box))

        async def on_submit(self, inter):
            if (self.box.value or "").strip() != str(self.a + self.b):
                return await inter.response.send_message(embed=ui.error_card(
                    "Wrong answer. Press **Verify** and try again."), ephemeral=True)
            await give_verified(inter, self.role)

    def make_captcha():
        """A 5-character picture code with noise (no look-alike letters)."""
        from io import BytesIO
        from PIL import Image, ImageDraw, ImageFont, ImageFilter
        code = "".join(_random.choice("ABCDEFGHJKMNPQRSTUVWXYZ23456789") for _ in range(5))
        W, H = 320, 110
        img = Image.new("RGB", (W, H), (14, 18, 40))
        d = ImageDraw.Draw(img)
        for _ in range(9):                                   # background lines
            d.line([(_random.randint(0, W), _random.randint(0, H)), (_random.randint(0, W), _random.randint(0, H))],
                   fill=(_random.randint(40, 90), _random.randint(60, 120), _random.randint(140, 220)), width=2)
        font = None
        for path in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "C:/Windows/Fonts/arialbd.ttf"):
            try:
                font = ImageFont.truetype(path, 54)
                break
            except OSError:
                continue
        font = font or ImageFont.load_default()
        x = 22
        for ch in code:
            tile = Image.new("RGBA", (64, 80), (0, 0, 0, 0))
            ImageDraw.Draw(tile).text((6, 4), ch, font=font,
                                      fill=(_random.randint(120, 200), _random.randint(200, 255), 255))
            tile = tile.rotate(_random.randint(-28, 28), resample=Image.BICUBIC, expand=False)
            img.paste(tile, (x, _random.randint(6, 26)), tile)
            x += 56
        for _ in range(350):                                 # dots
            d.point((_random.randint(0, W - 1), _random.randint(0, H - 1)),
                    fill=(_random.randint(80, 255), _random.randint(80, 255), _random.randint(80, 255)))
        d.arc([(-40, 20), (W + 40, H + 60)], 200, 340, fill=(120, 200, 255), width=3)
        img = img.filter(ImageFilter.SMOOTH)
        buf = BytesIO()
        img.save(buf, "PNG")
        buf.seek(0)
        return code, buf

    _captcha_tries = {}

    class CaptchaModal(discord.ui.Modal):
        def __init__(self, role, code):
            super().__init__(title="Type the code", timeout=300)
            self.role, self.code = role, code
            self.box = discord.ui.TextInput(min_length=5, max_length=5, placeholder="5 letters/numbers from the picture")
            self.add_item(discord.ui.Label(text="Code from the picture", description="Not case sensitive",
                                           component=self.box))

        async def on_submit(self, inter):
            if (self.box.value or "").strip().upper().replace("0", "O") != self.code.replace("0", "O"):
                key = (inter.guild.id, inter.user.id)
                _captcha_tries[key] = _captcha_tries.get(key, 0) + 1
                return await inter.response.send_message(embed=ui.error_card(
                    "Wrong code. Press **Verify** again for a new picture."), ephemeral=True)
            _captcha_tries.pop((inter.guild.id, inter.user.id), None)
            await give_verified(inter, self.role)

    class CaptchaAnswer(discord.ui.View):
        def __init__(self, role, code, user_id):
            super().__init__(timeout=300)
            self.role, self.code, self.user_id = role, code, user_id

        @discord.ui.button(label="Enter code", style=discord.ButtonStyle.success, emoji="⌨️")
        async def enter(self, inter, button):
            await inter.response.send_modal(CaptchaModal(self.role, self.code))

    async def send_captcha(inter, role):
        key = (inter.guild.id, inter.user.id)
        if _captcha_tries.get(key, 0) >= 5:
            return await inter.response.send_message(embed=ui.error_card(
                "Too many wrong codes. Please wait a bit or ask a moderator."), ephemeral=True)
        code, buf = await asyncio.to_thread(make_captcha)
        e = discord.Embed(description=f"{ui.icon('cz_shield', '🛡️')}  **{ui.fancy('Captcha')}**\n"
                                      "Read the code in the picture, then press **Enter code**.", color=ui.BLUE)
        e.set_image(url="attachment://captcha.png")
        await inter.response.send_message(embed=e, file=discord.File(buf, "captcha.png"),
                                          view=CaptchaAnswer(role, code, inter.user.id), ephemeral=True)

    async def give_verified(inter, role):
        try:
            await inter.user.add_roles(role, reason="CHILL ZONE Verification")
        except (discord.Forbidden, discord.HTTPException):
            return await inter.response.send_message(embed=ui.error_card(
                "I couldn't give you the role. Please tell a moderator."), ephemeral=True)
        await inter.response.send_message(embed=ui.done_card("cz_ok", "✅", "Verified", [
            f"{ui.icon('cz_unlock', '🔓')}  Welcome to **{inter.guild.name}**!", "-# The whole server is open for you now"],
            inter.user, ui.GREEN), ephemeral=True)

    class VerifyGate(discord.ui.View):
        """The button under the verify message. Works forever, also after restarts."""
        def __init__(self):
            super().__init__(timeout=None)

        @discord.ui.button(label="Verify", style=discord.ButtonStyle.success, custom_id="cz:verify:go",
                           emoji=ui.emoji("cz_ok", "✅"))
        async def go(self, inter, button):
            v = C(inter.guild).get("verify") or {}
            role = inter.guild.get_role(v.get("role") or 0)
            if not v.get("on") or role is None:
                return await inter.response.send_message(embed=ui.error_card(
                    "Verification is off right now. You can already use the server."), ephemeral=True)
            if role in inter.user.roles:
                return await inter.response.send_message(embed=ui.done_card("cz_ok", "✅", "Already Verified", [
                    "-# You're all set"], inter.user, ui.GREEN), ephemeral=True)
            if v.get("captcha"):
                return await send_captcha(inter, role)
            if v.get("math"):
                return await inter.response.send_modal(VerifyMath(role))
            await give_verified(inter, role)

    def verify_embed(guild):
        body = [f"{ui.icon('cz_shield', '🛡️')}  **{ui.fancy('Verification')}**", "",
                f"Welcome to **{guild.name}**! 👋", "Press **Verify** below to unlock the server.",
                "-# This keeps bots and raiders out"]
        e = discord.Embed(description="\n".join(body), color=ui.BLUE)
        if guild.icon:
            e.set_thumbnail(url=guild.icon.url)
        return ui.footer(e, "CHILL ZONE  •  Verification")

    async def verify_setup(guild, by, status):
        """Verified role + verify channel, give the role to everyone already here, then hide the
        server from @everyone. Turning Verification off puts @everyone back exactly as it was."""
        c = C(guild)
        v = c.setdefault("verify", {})
        why = f"CHILL ZONE Verification setup by {by}"
        role = guild.get_role(v.get("role") or 0)
        if role is None:
            role = await guild.create_role(name="✅ Verified", permissions=guild.default_role.permissions, reason=why)
            v["role"] = role.id
            save()
        channel = guild.get_channel(v.get("channel") or 0)
        if channel is None:
            channel = await guild.create_text_channel("✅・verify", position=0, reason=why, overwrites={
                guild.default_role: discord.PermissionOverwrite(view_channel=True, send_messages=False,
                                                                add_reactions=False, read_message_history=True),
                role: discord.PermissionOverwrite(view_channel=False),
                guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, embed_links=True)})
            v["channel"] = channel.id
            save()
        todo = [m for m in guild.members if role not in m.roles and not m.bot]
        for i, m in enumerate(todo, 1):
            try:
                await m.add_roles(role, reason=why)
            except (discord.Forbidden, discord.HTTPException):
                pass
            if i % 25 == 0:
                await status(f"Giving the Verified role to members…  `{i}/{len(todo)}`")
            await asyncio.sleep(0.25)
        everyone = guild.default_role
        if v.get("prev_everyone") is None:
            v["prev_everyone"] = everyone.permissions.value
        perms = discord.Permissions(everyone.permissions.value)
        perms.view_channel = False
        await everyone.edit(permissions=perms, reason=why)
        await channel.send(embed=verify_embed(guild), view=VerifyGate())
        v["on"] = True
        save()
        await alert(guild, "✅ VERIFICATION ON", f"Set up by {by.mention}\nRole: {role.mention}\nChannel: {channel.mention}\n"
                                                f"Members given the role: {len(todo)}", discord.Color.green())
        return role, channel, len(todo)

    async def verify_off(guild, by):
        c = C(guild)
        v = c.setdefault("verify", {})
        prev = v.get("prev_everyone")
        if prev is not None:
            await guild.default_role.edit(permissions=discord.Permissions(prev),
                                          reason=f"CHILL ZONE Verification turned off by {by}")
        v["on"], v["prev_everyone"] = False, None
        save()
        await alert(guild, "VERIFICATION OFF", f"Turned off by {by.mention}\n@everyone can see the server again.",
                    discord.Color.orange())

    # ---------- background: daily backups + weekly report
    tools_started = {"done": False}

    async def tools_loop():
        await bot.wait_until_ready()
        while not bot.is_closed():
            now = time.time()
            for guild in list(bot.guilds):
                c = C(guild)
                try:
                    if c.get("auto_backup", True):
                        last = backup_time(backups_of(guild.id)[0]) if backups_of(guild.id) else None
                        if last is None or now - last >= 24 * 3600:
                            await asyncio.to_thread(make_backup, guild, await backup_extras(guild))
                    rep = c.setdefault("report", {"since": None, "counts": {}})
                    if not rep.get("since"):
                        rep["since"] = now
                        save()
                    elif c.get("weekly_report", True) and now - rep["since"] >= 7 * 86400:
                        channel = guild.get_channel(c.get("log_channel_id") or 0)
                        if channel is not None:
                            try:
                                await channel.send(embed=report_embed(guild))
                            except (discord.Forbidden, discord.HTTPException) as e:
                                print("Weekly report failed:", e)
                        c["report"] = {"since": now, "counts": {}}
                        save()
                except Exception as exc:
                    print(f"Security tools loop ({guild.name}):", exc)
            await asyncio.sleep(1800)

    @bot.listen("on_ready")
    async def tools_ready():
        if tools_started["done"]:
            return
        tools_started["done"] = True
        bot.add_view(VerifyGate())
        bot.loop.create_task(tools_loop())

    # ---------- popups + confirmations for the tools pages
    class NameWordsModal(discord.ui.Modal):
        def __init__(self, panel, guild):
            super().__init__(title="Name Filter words", timeout=600)
            self.panel = panel
            words = (C(guild).get("name_filter") or {}).get("words", [])
            self.box = discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=1500, required=False,
                                            default=", ".join(words)[:1500] or None,
                                            placeholder="free nitro, discord staff, steam gift")
            self.add_item(discord.ui.Label(text="Blocked words in names", description="Comma separated  ·  "
                                           "members whose name has one of these get the Name Filter action",
                                           component=self.box))

        async def on_submit(self, inter):
            nf = C(inter.guild).setdefault("name_filter", {})
            nf["words"] = [w.strip().lower() for w in re.split(r"[,\n]", self.box.value or "") if w.strip()][:100]
            save()
            await self.panel.redraw(inter)
            await inter.followup.send(embed=ui.done_card("cz_block", "🚫", "Name Filter Words Saved", [
                f"{ui.icon('cz_ok', '✅')}  `{len(nf['words'])}` words"], inter.user), ephemeral=True)

    class ConfirmTool(discord.ui.View):
        """Yes / Cancel for the tools that change a lot at once."""
        def __init__(self, panel, run, yes_label):
            super().__init__(timeout=60)
            self.panel, self.run = panel, run
            self.yes.label = yes_label

        @discord.ui.button(label="Yes", style=discord.ButtonStyle.danger)
        async def yes(self, inter, button):
            await self.run(inter)

        @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
        async def no(self, inter, button):
            await inter.response.edit_message(embed=ui.done_card("cz_info", "ℹ️", "Cancelled", ["Nothing changed."],
                                                                 inter.user), view=None)

    # ---------- Anti-Scam links: fake nitro / steam / discord look-alike sites
    SAFE_DOMAINS = ("discord.com", "discord.gg", "discord.gift", "discordapp.com", "discordapp.net", "discord.media",
                    "discord.new", "discordstatus.com", "discord.dev", "steamcommunity.com", "steampowered.com",
                    "steamstatic.com", "steamgames.com", "tenor.com", "giphy.com", "youtube.com", "youtu.be",
                    "spotify.com", "google.com", "instagram.com", "x.com", "twitter.com", "github.com")
    LOOKALIKE = re.compile(r"d[i1l!|]+[s5]+[ck]+[o0]+r+[cdl]+|d[i1l]sc[o0]?rd|dlsc|disc[o0]?r[cl]|dicsord|nitr[o0]|"
                           r"st[e3]a?[mn]{1,2}c[o0]m{1,2}un|steamcomm?unity|stea[mn]-|steamgift|"
                           r"free-?gift|gift-?nitro|airdrop|claim-?gift")
    SCAM_WORDS = re.compile(r"free\s*(discord\s*)?nitro|nitro\s*(for\s*)?free|steam\s*gift|\$\s*50\s*(steam|gift)|"
                            r"gift\s*for\s*you.*nitro|nitro\s*giveaway|airdrop", re.I)
    URL_RE = re.compile(r"https?://([^\s/<>]+)", re.I)

    def scam_reason(text):
        text = text or ""
        domains = [d.lower().split("@")[-1].split(":")[0].rstrip(".") for d in URL_RE.findall(text)]
        for d in domains:
            d = d[4:] if d.startswith("www.") else d
            if any(d == ok or d.endswith("." + ok) for ok in SAFE_DOMAINS):
                continue
            if LOOKALIKE.search(d):
                return f"look-alike site `{d[:60]}`"
        if domains and SCAM_WORDS.search(text):
            return "free nitro / gift bait with a link"
        return None

    SCAM_PUNISH = [
        ("delete", "Delete only", "Removes the scam message", "cz_trash", "🗑️"),
        ("timeout", "Delete + Timeout 1h", "Removes it and mutes them (hacked accounts)", "cz_timer", "⏱️"),
        ("kick", "Delete + Kick", "Removes it and kicks them", "cz_leave", "👢"),
        ("ban", "Delete + Ban", "Removes it and bans them", "cz_gavel", "🔨"),
    ]

    @bot.listen("on_message")
    async def sec_scam(msg):
        if msg.guild is None or msg.author.bot or not isinstance(msg.author, discord.Member):
            return
        if not is_chill_zone(msg.guild) or trusted(msg.guild, msg.author):
            return
        sg = C(msg.guild).get("scam_guard") or {}
        if not sg.get("on", True):
            return
        why = scam_reason(msg.content)
        if why is None:
            return
        try:
            await msg.delete()
        except (discord.Forbidden, discord.NotFound, discord.HTTPException):
            pass
        act, done = sg.get("action", "timeout"), "message deleted"
        key = (msg.guild.id, msg.author.id, "scam")
        if act != "delete" and time.monotonic() - cooldowns.get(key, float("-inf")) > 30:
            cooldowns[key] = time.monotonic()
            reason = f"CHILL ZONE Anti-Scam: {why}"
            try:
                if act == "timeout":
                    await msg.author.timeout(timedelta(hours=1), reason=reason); done = "deleted + timed out 1h"
                elif act == "kick":
                    await msg.author.kick(reason=reason); done = "deleted + kicked"
                elif act == "ban":
                    await msg.guild.ban(msg.author, reason=reason, delete_message_seconds=3600); done = "deleted + banned"
            except (discord.Forbidden, discord.HTTPException) as e:
                done = f"deleted, {act} failed: {e}"
        await alert(msg.guild, "🎣 SCAM LINK BLOCKED",
                    f"Member: {msg.author.mention} (`{msg.author.id}`)\nChannel: {msg.channel.mention}\n"
                    f"Why: {why}\nAction: {done}\n-# Their account may be hacked", discord.Color.orange())

    # ---------- Strip Roles / Revert: take every powerful role from a member in one click
    STRIP_PERMS = tuple(DANGER_NAMES) + ("manage_messages", "moderate_members", "manage_nicknames",
                                         "manage_emojis", "manage_events", "manage_threads", "move_members")

    async def strip_member(guild, member, by, quiet=False):
        me = guild.me
        take = [r for r in member.roles if not r.is_default() and not r.managed and me and r < me.top_role
                and any(getattr(r.permissions, p, False) for p in STRIP_PERMS)]
        if not take:
            return None
        await member.remove_roles(*take, reason=f"CHILL ZONE Strip Roles by {by}")
        c = C(guild)
        old = c.setdefault("stripped", {}).get(str(member.id), [])
        c["stripped"][str(member.id)] = sorted(set(old) | {r.id for r in take})
        save()
        if quiet:
            return take
        await alert(guild, "🔻 ROLES STRIPPED", f"Member: {member.mention} (`{member.id}`)\nBy: {by.mention}\n"
                    f"Roles: {', '.join(r.name for r in take)[:900]}", discord.Color.orange())
        return take

    async def revert_member(guild, user_id, by, quiet=False):
        c = C(guild)
        ids = c.setdefault("stripped", {}).pop(str(user_id), None)
        save()
        member = guild.get_member(user_id)
        if not ids or member is None:
            return None
        back = [r for r in (guild.get_role(i) for i in ids) if r is not None and guild.me and r < guild.me.top_role]
        if back:
            await member.add_roles(*back, reason=f"CHILL ZONE Revert Strip Roles by {by}")
        if quiet:
            return back
        await alert(guild, "🔺 ROLES GIVEN BACK", f"Member: {member.mention}\nBy: {by.mention}\n"
                    f"Roles: {', '.join(r.name for r in back)[:900] or 'none left'}", discord.Color.green())
        return back

    # ---------- Settings password: everyone except the server owner types it before changing security
    PW_MINUTES = 30
    pw_open, pw_fails = {}, {}           # (guild, user) -> unlocked until · (guild, user) -> [count, first fail]

    def pw_hash(password, salt):
        return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), 200_000).hex()

    def pw_needed(guild, user):
        pw = C(guild).get("password")
        return bool(pw) and user.id != guild.owner_id and pw_open.get((guild.id, user.id), 0) < time.time()

    class PasswordModal(discord.ui.Modal):
        def __init__(self):
            super().__init__(title="Security password", timeout=300)
            self.box = discord.ui.TextInput(max_length=64, placeholder="The password the server owner set")
            self.add_item(discord.ui.Label(text="Password", description=f"Unlocks security settings for {PW_MINUTES} minutes",
                                           component=self.box))

        async def on_submit(self, inter):
            g, u = inter.guild, inter.user
            key = (g.id, u.id)
            n, first = pw_fails.get(key, (0, time.time()))
            if n >= 5 and time.time() - first < 600:
                return await inter.response.send_message(embed=ui.error_card(
                    "Too many wrong tries. Wait 10 minutes."), ephemeral=True)
            pw = C(g).get("password") or {}
            if pw and hmac.compare_digest(pw_hash(self.box.value or "", pw["salt"]), pw["hash"]):
                pw_fails.pop(key, None)
                pw_open[key] = time.time() + PW_MINUTES * 60
                return await inter.response.send_message(embed=ui.done_card("cz_unlock", "🔓", "Security Unlocked", [
                    f"-# For {PW_MINUTES} minutes  ·  press the button again"], u, ui.GREEN), ephemeral=True)
            pw_fails[key] = (n + 1 if time.time() - first < 600 else 1, first if time.time() - first < 600 else time.time())
            await alert(g, "🔑 WRONG SECURITY PASSWORD", f"Member: {u.mention} (`{u.id}`) typed a wrong password",
                        discord.Color.orange())
            await inter.response.send_message(embed=ui.error_card("Wrong password."), ephemeral=True)

    class SetPasswordModal(discord.ui.Modal):
        def __init__(self, panel):
            super().__init__(title="Set the security password", timeout=600)
            self.panel = panel
            self.new = discord.ui.TextInput(max_length=64, required=False, placeholder="At least 6 characters")
            self.again = discord.ui.TextInput(max_length=64, required=False, placeholder="Same again")
            self.add_item(discord.ui.Label(text="New password", description="Leave both empty to remove the password",
                                           component=self.new))
            self.add_item(discord.ui.Label(text="Type it again", component=self.again))

        async def on_submit(self, inter):
            new, again = (self.new.value or ""), (self.again.value or "")
            c = C(inter.guild)
            if not new and not again:
                c["password"] = None
                save()
                await self.panel.redraw(inter)
                return await inter.followup.send(embed=ui.done_card("cz_unlock", "🔓", "Password Removed", [],
                                                                    inter.user, ui.RED), ephemeral=True)
            if new != again:
                return await inter.response.send_message(embed=ui.error_card("The two passwords are different."),
                                                         ephemeral=True)
            if len(new) < 6:
                return await inter.response.send_message(embed=ui.error_card("Use at least 6 characters."), ephemeral=True)
            salt = secrets.token_hex(16)
            c["password"] = {"salt": salt, "hash": pw_hash(new, salt)}
            pw_open.clear()
            save()
            await self.panel.redraw(inter)
            await inter.followup.send(embed=ui.done_card("cz_lock", "🔑", "Password Set", [
                "-# Admins must type it before changing security  ·  you (the owner) never do",
                "-# Don't share it in a channel"], inter.user, ui.GREEN), ephemeral=True)

    # ================= Strict Rules: ban approval, protected members, night lock, freeze staff =================
    def strict_cfg(guild):
        st = C(guild).setdefault("strict", {})
        for k, v in DEFAULTS["strict"].items():
            st.setdefault(k, v)
        return st

    def is_protected(guild, user_id):
        c = C(guild)
        if user_id == guild.owner_id or user_id in c["trusted_ids"]:
            return True
        m = guild.get_member(user_id)
        return bool(m and {r.id for r in m.roles} & set(c.get("trusted_role_ids", [])))

    def tz_text(tz):
        sign = "+" if tz >= 0 else "-"
        h, m = divmod(int(round(abs(tz) * 60)), 60)
        return f"UTC{sign}{h}" + (f":{m:02d}" if m else "")

    def night_now(st):
        local = datetime.now(timezone.utc) + timedelta(hours=float(st.get("tz", 5.5)))
        h, a, b = local.hour + local.minute / 60, int(st.get("night_start", 1)), int(st.get("night_end", 7))
        return a <= h < b if a < b else (h >= a or h < b)

    NIGHT_ACTIONS = {A.ban, A.kick, A.channel_delete, A.channel_create, A.role_delete, A.role_create, A.role_update,
                     A.webhook_create, A.emoji_delete, A.sticker_delete, A.guild_update, A.member_prune}

    async def undo_ban(guild, target_id, why):
        try:
            await guild.unban(discord.Object(id=target_id), reason=why)
            return True
        except (discord.Forbidden, discord.HTTPException, discord.NotFound):
            return False

    def approval_embed(guild, target_id, info, result=None):
        lines = [f"{ui.icon('cz_gavel', '⚖️')}  **{ui.fancy('Ban Needs Approval')}**", "",
                 f"{ui.icon('cz_user', '👤')}  Member  ›  <@{target_id}>  `{target_id}`",
                 f"{ui.icon('cz_gavel', '🔨')}  Banned by  ›  <@{info.get('by')}>",
                 f"{ui.icon('cz_bio', '📝')}  Reason  ›  {(info.get('reason') or 'none')[:300]}"]
        lines += ["", result] if result else ["", "-# I unbanned them until the owner or the Whitelist decides"]
        colour = ui.GREEN if result and "Approved" in result else ui.RED if result else ui.BLUE
        return ui.footer(discord.Embed(description="\n".join(lines), color=colour), f"CHILL ZONE  •  {guild.name}")

    class ApproveBan(discord.ui.DynamicItem[discord.ui.Button],
                     template=r"cz:apr:(?P<ok>[01]):(?P<g>[0-9]+):(?P<t>[0-9]+)"):
        def __init__(self, ok, guild_id, target_id):
            super().__init__(discord.ui.Button(
                label="Approve ban" if ok else "Keep unbanned",
                style=discord.ButtonStyle.danger if ok else discord.ButtonStyle.secondary,
                emoji=ui.emoji("cz_gavel", "🔨") if ok else ui.emoji("cz_unlock", "🔓"),
                custom_id=f"cz:apr:{int(ok)}:{guild_id}:{target_id}"))
            self.ok, self.guild_id, self.target_id = bool(ok), guild_id, target_id

        @classmethod
        async def from_custom_id(cls, interaction, item, match):
            return cls(match["ok"] == "1", int(match["g"]), int(match["t"]))

        async def callback(self, inter):
            guild = bot.get_guild(self.guild_id)
            if guild is None:
                return await inter.response.send_message(embed=ui.error_card("I'm not in that server anymore."), ephemeral=True)
            who = guild.get_member(inter.user.id)
            if who is None or not (who.id == guild.owner_id or trusted(guild, who)):
                return await inter.response.send_message(embed=ui.error_card(
                    "Only the server owner or the Whitelist can decide this."), ephemeral=True)
            info = C(guild).setdefault("pending_bans", {}).pop(str(self.target_id), None)
            save()
            if info is None:
                return await inter.response.edit_message(view=None)
            if self.ok:
                try:
                    await guild.ban(discord.Object(id=self.target_id), delete_message_seconds=0,
                                    reason=f"Approved by {who} · banned by {info.get('by')}: {info.get('reason') or ''}"[:500])
                    result = f"{ui.icon('cz_ok', '✅')}  **Approved** by {who.mention}  ·  banned again"
                except (discord.Forbidden, discord.HTTPException) as e:
                    result = f"{ui.icon('cz_error', '❌')}  Approved, but the ban failed: {e}"
            else:
                result = f"{ui.icon('cz_unlock', '🔓')}  **Kept unbanned** by {who.mention}"
            await inter.response.edit_message(embed=approval_embed(guild, self.target_id, info, result), view=None)

    bot.add_dynamic_items(ApproveBan)

    async def ask_approval(guild, target_id, actor, reason):
        C(guild).setdefault("pending_bans", {})[str(target_id)] = {"by": actor.id, "reason": (reason or "")[:300],
                                                                   "at": time.time()}
        save()
        info = C(guild)["pending_bans"][str(target_id)]
        view = discord.ui.View(timeout=None)
        view.add_item(ApproveBan(True, guild.id, target_id))
        view.add_item(ApproveBan(False, guild.id, target_id))
        log = guild.get_channel(C(guild).get("log_channel_id") or 0)
        try:
            if log is not None:
                await log.send(embed=approval_embed(guild, target_id, info), view=view,
                               allowed_mentions=discord.AllowedMentions.none())
            elif guild.owner is not None:
                await guild.owner.send(embed=approval_embed(guild, target_id, info), view=view)
        except (discord.Forbidden, discord.HTTPException) as e:
            print("Ban approval card failed:", e)

    @bot.listen("on_audit_log_entry_create")
    async def strict_audit(entry):
        guild = entry.guild
        if guild is None or not is_chill_zone(guild):
            return
        st = strict_cfg(guild)
        if not (st["approval"] or st["protect"] or st["night"]):
            return
        uid = entry.user_id or getattr(entry.user, "id", None)
        if not uid or uid == guild.owner_id or (bot.user and uid == bot.user.id):
            return
        actor = guild.get_member(uid) or entry.user
        if actor is None or trusted(guild, actor):
            return
        act, target_id = entry.action, getattr(entry.target, "id", None)
        human = not getattr(actor, "bot", False)
        member = guild.get_member(uid)

        # 1) Protected members: owner + Whitelist can't be banned, kicked, timed out or muted
        if st["protect"] and target_id and is_protected(guild, target_id):
            hit = None
            if act == A.ban:
                hit = "banned"
                await undo_ban(guild, target_id, "CHILL ZONE Protected member")
            elif act == A.kick:
                hit = "kicked"
            elif act == A.member_update:
                after, victim = entry.changes.after, guild.get_member(target_id)
                try:
                    if getattr(after, "timed_out_until", None):
                        hit = "timed out"
                        if victim: await victim.timeout(None, reason="CHILL ZONE Protected member")
                    elif getattr(after, "mute", None) or getattr(after, "deaf", None):
                        hit = "server-muted"
                        if victim: await victim.edit(mute=False, deafen=False, reason="CHILL ZONE Protected member")
                except (discord.Forbidden, discord.HTTPException):
                    pass
            if hit:
                taken = await strip_member(guild, member, bot.user, quiet=True) if member else None
                await alert(guild, "🛡️ PROTECTED MEMBER", f"{actor.mention} (`{uid}`) {hit} <@{target_id}>\n"
                            f"Undone where Discord allows  ·  their powerful roles were taken: "
                            f"{len(taken or [])}", discord.Color.dark_red())
                return

        # 2) Night lock: no bans, deletes or server edits by admins at night
        if st["night"] and human and act in NIGHT_ACTIONS and night_now(st):
            if act == A.ban and target_id:
                await undo_ban(guild, target_id, "CHILL ZONE Night lock")
            taken = await strip_member(guild, member, bot.user, quiet=True) if member else None
            await alert(guild, "🌙 NIGHT LOCK", f"{actor.mention} (`{uid}`) tried **{str(act).split('.')[-1].replace('_', ' ')}** "
                        f"at night ({st['night_start']:02d}:00–{st['night_end']:02d}:00 {tz_text(st['tz'])})\n"
                        f"Bans are undone  ·  powerful roles taken: {len(taken or [])}  ·  give them back in Strip Roles",
                        discord.Color.dark_red())
            return

        # 3) Ban approval: bans by non-whitelisted admins wait for the owner's OK
        if st["approval"] and human and act == A.ban and target_id:
            if await undo_ban(guild, target_id, f"CHILL ZONE Ban approval: banned by {actor}"):
                await ask_approval(guild, target_id, actor, entry.reason)

    async def freeze_staff(guild, by):
        """Strip every powerful role from everyone except the owner, the Whitelist and bots."""
        c = C(guild)
        frozen = set(c.get("frozen") or [])
        done = 0
        for m in list(guild.members):
            if m.bot or m.id == guild.owner_id or m.id == by.id or trusted(guild, m):
                continue
            try:
                if await strip_member(guild, m, by, quiet=True):
                    frozen.add(m.id)
                    done += 1
                    await asyncio.sleep(0.4)
            except (discord.Forbidden, discord.HTTPException):
                pass
        c["frozen"] = sorted(frozen)
        save()
        await alert(guild, "🧊 STAFF FROZEN", f"By {by.mention}\nMembers frozen: {done}", discord.Color.dark_red())
        return done

    async def unfreeze_staff(guild, by):
        c = C(guild)
        done = 0
        for uid in list(c.get("frozen") or []):
            try:
                if await revert_member(guild, uid, by, quiet=True):
                    done += 1
                    await asyncio.sleep(0.4)
            except (discord.Forbidden, discord.HTTPException):
                pass
        c["frozen"] = []
        save()
        await alert(guild, "🔥 STAFF UNFROZEN", f"By {by.mention}\nRoles given back: {done}", discord.Color.green())
        return done

    class NightModal(discord.ui.Modal):
        def __init__(self, panel, st):
            super().__init__(title="Night lock hours", timeout=600)
            self.panel = panel
            self.start = discord.ui.TextInput(default=str(st["night_start"]), max_length=2, placeholder="1")
            self.end = discord.ui.TextInput(default=str(st["night_end"]), max_length=2, placeholder="7")
            self.tz = discord.ui.TextInput(default=str(st["tz"]), max_length=5, placeholder="5.5")
            self.add_item(discord.ui.Label(text="Starts at (hour 0-23)", component=self.start))
            self.add_item(discord.ui.Label(text="Ends at (hour 0-23)", component=self.end))
            self.add_item(discord.ui.Label(text="Time zone (UTC offset)", description="India = 5.5", component=self.tz))

        async def on_submit(self, inter):
            try:
                a = ui.parse_int(self.start.value, 0, 23, "Start hour")
                b = ui.parse_int(self.end.value, 0, 23, "End hour")
                tz = float(str(self.tz.value).strip().replace("+", ""))
                if not -12 <= tz <= 14 or a == b:
                    raise ValueError("Use a time zone from -12 to 14, and different start / end hours")
            except ValueError as e:
                return await inter.response.send_message(embed=ui.error_card(str(e)), ephemeral=True)
            st = strict_cfg(inter.guild)
            st.update(night_start=a, night_end=b, tz=tz)
            save()
            await self.panel.redraw(inter)

    MODULES = {   # key -> neon emoji, fallback, name, subtitle
        "nuke":      ("cz_nuke",  "💣", "Anti-Nuke", "Stops mass deletes, bans, kicks and admin grabs"),
        "raid":      ("cz_raid",  "🚨", "Anti-Raid", "Catches join floods, new accounts and blacklisted users"),
        "spam":      ("cz_spam",  "💬", "Anti-Spam", "Stops repeated messages, mass mentions and invite spam"),
        "bot":       ("cz_robot", "🤖", "Anti-Bot",  "Removes bots that a non-trusted member adds"),
        "whitelist": ("cz_list",  "✅", "Whitelist", "Trusted members and roles security never punishes"),
        "guards":    ("cz_shield", "🛡️", "Auto Guards", "Instant actions that stop an attack while it happens"),
        "admin":     ("cz_crown", "👑", "Admin Guard", "Limits for admins who are not the owner or on the Whitelist"),
        "settings":  ("cz_gear",  "⚙️", "Settings & Tools", "Log channel, lockdown and protection tools"),
        "tools":     ("cz_spark", "🧰", "Protection Tools", "Scan, verification, backups, server guard, name filter, report"),
        "verify":    ("cz_ok",    "✅", "Verification", "New members press a button before they see the server"),
        "recovery":  ("cz_reset", "♻️", "Recovery", "Daily backups and one-tap restore of roles, channels, emojis, bans"),
        "strict":    ("cz_crown", "⚖️", "Strict Rules", "Extra limits for admins who are not the owner or on the Whitelist"),
        "strip":     ("cz_lock",  "🔻", "Strip Roles", "Take every powerful role from a member in one click, give it back later"),
        "names":     ("cz_block", "🚫", "Name Filter", "Kick scam names like 'free nitro' the moment they join"),
        "logs":      ("cz_timer", "📜", "Alert Log", "Recent security alerts since the bot started"),
    }
    # value, label, subtitle, neon emoji, fallback
    NUKE_PUNISH = [
        ("ban", "Ban", "Removes the attacker for good (recommended)", "cz_gavel", "🔨"),
        ("kick", "Kick", "Removes the attacker, they can join again", "cz_error", "👢"),
        ("timeout", "Timeout", "Mutes the attacker for a while", "cz_timer", "⏱️"),
    ]
    RAID_PUNISH = [
        ("alert", "Alert only", "Only warns your log channel", "cz_info", "ℹ️"),
        ("lockdown", "Lockdown", "Locks every text channel until you end it", "cz_lock", "🔒"),
        ("kick", "Kick raiders", "Kicks every account from the raid", "cz_error", "👢"),
        ("ban", "Ban raiders", "Bans every account from the raid", "cz_gavel", "🔨"),
        ("jail", "Send to Controversy", "Raiders only see your Controversy channels", "cz_lock", "🔥"),
    ]
    NEWACC_PUNISH = [
        ("alert", "Alert only", "Warns the log channel about the new account", "cz_info", "ℹ️"),
        ("kick", "Kick", "Kicks accounts that are too new", "cz_error", "👢"),
        ("ban", "Ban", "Bans accounts that are too new", "cz_gavel", "🔨"),
        ("jail", "Send to Controversy", "They only see your Controversy channels", "cz_lock", "🔥"),
    ]
    SPAM_PUNISH = [
        ("alert", "Alert only", "Only warns your log channel", "cz_info", "ℹ️"),
        ("delete", "Delete message", "Removes the spam message", "cz_error", "🗑️"),
        ("timeout", "Delete + Timeout", "Removes it and mutes the spammer", "cz_timer", "⏱️"),
        ("kick", "Delete + Kick", "Removes it and kicks the spammer", "cz_people", "👢"),
        ("ban", "Delete + Ban", "Removes it and bans the spammer", "cz_gavel", "🔨"),
    ]
    INVITER_PUNISH = [
        ("none", "No action", "Only the bot is removed", "cz_info", "ℹ️"),
        ("quarantine", "Quarantine", "Strips their admin roles", "cz_shield", "🛡️"),
        ("timeout", "Quarantine + Timeout", "Strips admin roles and mutes them", "cz_timer", "⏱️"),
        ("kick", "Kick", "Removes whoever added the bot", "cz_leave", "👢"),
        ("ban", "Ban", "Bans whoever added the bot", "cz_gavel", "🔨"),
    ]
    NAME_PUNISH = [
        ("alert", "Alert only", "Only warns your log channel", "cz_info", "ℹ️"),
        ("kick", "Kick", "Removes them, they can rejoin with a new name", "cz_leave", "👢"),
        ("ban", "Ban", "Removes them for good", "cz_gavel", "🔨"),
        ("jail", "Send to Controversy", "They only see your Controversy channels", "cz_lock", "🔥"),
    ]
    BOT_PUNISH = [
        ("kick", "Kick the bot", "Removes the bot, it can be added again", "cz_error", "👢"),
        ("ban", "Ban the bot", "Removes the bot and blocks it for good", "cz_gavel", "🔨"),
    ]

    def label_of(options, value):
        return next((o[1] for o in options if o[0] == value), value)

    def can_manage(member, guild):
        p = getattr(member, "guild_permissions", None)
        return member.id == guild.owner_id or bool(p and (p.manage_guild or p.administrator))

    def can_strong(member, guild):
        p = getattr(member, "guild_permissions", None)
        return member.id == guild.owner_id or bool(p and p.administrator)

    # ---------- Components V2 building blocks (labels above menus, buttons beside text)
    NO_PINGS = discord.AllowedMentions.none()

    def T(text):
        return discord.ui.TextDisplay(text)

    def gap(big=False):
        return discord.ui.Separator(spacing=discord.SeparatorSpacing.large if big else discord.SeparatorSpacing.small)

    def space():
        """Empty breathing room (no line)."""
        return discord.ui.Separator(visible=False, spacing=discord.SeparatorSpacing.small)

    def rows(lines):
        """Neat value rows:  icon  Label  ›  `value`"""
        return "\n".join(f"{ui.icon(e, f)}  {label}  ›  **`{val}`**" for e, f, label, val in lines)

    def make_button(label, style, callback, emoji=None):
        b = discord.ui.Button(label=label, style=style, emoji=emoji)
        b.callback = callback
        return b

    def toggle(on, callback):
        return make_button("ON" if on else "OFF", discord.ButtonStyle.success if on else discord.ButtonStyle.secondary,
                           callback, ui.emoji("cz_on" if on else "cz_off", "🟢" if on else "🔴"))

    def manage(callback, label="Manage"):
        return make_button(label, discord.ButtonStyle.secondary, callback, ui.emoji("cz_gear", "⚙️"))

    def onoff(on):
        return f"{ui.icon('cz_on', '🟢')} **ON**" if on else f"{ui.icon('cz_off', '🔴')} **OFF**"

    def item(icon_name, fallback, name, *lines):
        return "\n".join([f"{ui.icon(icon_name, fallback)}  **{ui.fancy(name)}**", *[l for l in lines if l]])

    def menu(options, current, placeholder):
        return discord.ui.Select(placeholder=placeholder, options=[
            discord.SelectOption(label=label, value=value, description=sub, emoji=ui.emoji(e, f),
                                 default=(value == current))
            for value, label, sub, e, f in options])

    paused_cache = {}

    def invites_paused(guild):
        if guild.id in paused_cache:
            return paused_cache[guild.id]
        return "INVITES_DISABLED" in getattr(guild, "features", [])

    def lock_text(guild):
        return "🔒 **ACTIVE**" if guild.id in lockdowns else "Inactive"

    class NumbersModal(discord.ui.Modal):
        """Generic 'edit numbers' popup: fields = [(key, label, hint, current, low, high)]."""
        def __init__(self, panel, title, fields, apply, done_title):
            super().__init__(title=title, timeout=600)
            self.panel, self.fields, self.apply, self.done_title = panel, fields, apply, done_title
            self.boxes = []
            for key, label, hint, current, low, high in fields:
                box = discord.ui.TextInput(default=str(current), max_length=6, placeholder=f"{low} - {high}")
                self.boxes.append(box)
                self.add_item(discord.ui.Label(text=label, description=hint, component=box))

        async def on_submit(self, inter):
            values = {}
            try:
                for (key, label, hint, current, low, high), box in zip(self.fields, self.boxes):
                    values[key] = ui.parse_int(box.value, low, high, label)
            except ValueError as exc:
                return await inter.response.send_message(embed=ui.error_card(str(exc)), ephemeral=True)
            lines = self.apply(C(inter.guild), values)
            save()
            await self.panel.redraw(inter)
            await inter.followup.send(embed=ui.done_card("cz_gauge", "📊", self.done_title, lines, inter.user),
                                      ephemeral=True)

    class BlacklistModal(discord.ui.Modal):
        def __init__(self, panel):
            super().__init__(title="Anti-Raid Blacklist", timeout=600)
            self.panel = panel
            self.add_box = discord.ui.TextInput(required=False, style=discord.TextStyle.paragraph, max_length=1000,
                                                placeholder="123456789012345678, 987654321098765432")
            self.del_box = discord.ui.TextInput(required=False, style=discord.TextStyle.paragraph, max_length=1000,
                                                placeholder="IDs to take off the blacklist")
            self.add_item(discord.ui.Label(text="Add user IDs", description="Banned the moment they join  •  comma or space separated",
                                           component=self.add_box))
            self.add_item(discord.ui.Label(text="Remove user IDs", description="Leave empty if nothing to remove",
                                           component=self.del_box))

        async def on_submit(self, inter):
            import re as _re
            c = C(inter.guild)
            ids = c.setdefault("raid_blacklist", [])
            added = [int(x) for x in _re.findall(r"\d{15,21}", self.add_box.value or "")
                     if int(x) != inter.guild.owner_id]
            removed = [int(x) for x in _re.findall(r"\d{15,21}", self.del_box.value or "")]
            for uid in added:
                if uid not in ids:
                    ids.append(uid)
            c["raid_blacklist"] = [i for i in ids if i not in removed]
            save()
            await self.panel.redraw(inter)
            await inter.followup.send(embed=ui.done_card("cz_block", "⛔", "Blacklist Updated", [
                f"{ui.icon('cz_ok', '✅')}  Added  `{len(added)}`  ┃  {ui.icon('cz_error', '❌')}  Removed  `{len(removed)}`",
                f"-# {len(c['raid_blacklist'])} users on the blacklist now"], inter.user), ephemeral=True)

    class DetectorPunishModal(discord.ui.Modal):
        def __init__(self, panel, guild):
            super().__init__(title="Per-detector punishment", timeout=600)
            self.panel = panel
            own = C(guild).get("nuke_punish", {})
            self.which = discord.ui.Select(placeholder="Pick a detector…", options=[
                discord.SelectOption(label=label, value=key, emoji=ui.emoji(*WATCH_ICONS.get(key, ("cz_shield", "🛡️"))),
                                     description=f"Now: {label_of(DETECTOR_PUNISH, own.get(key, 'main'))}"[:100])
                for key, label, *_ in NUKE_WATCH])
            self.what = discord.ui.Select(placeholder="Pick a punishment…", options=[
                discord.SelectOption(label=label, value=value, description=sub, emoji=ui.emoji(e, f))
                for value, label, sub, e, f in DETECTOR_PUNISH])
            self.add_item(discord.ui.Label(text="Detector", description="Which attack this is for", component=self.which))
            self.add_item(discord.ui.Label(text="Punishment", description="What happens to whoever does it",
                                           component=self.what))

        async def on_submit(self, inter):
            key, value = self.which.values[0], self.what.values[0]
            c = C(inter.guild)
            own = c.setdefault("nuke_punish", {})
            if value == "main":
                own.pop(key, None)
            else:
                own[key] = value
            save()
            await self.panel.redraw(inter)
            label = next(l for k, l, *_ in NUKE_WATCH if k == key)
            await inter.followup.send(embed=ui.done_card("cz_gavel", "⚖️", "Detector Punishment Set", [
                f"{ui.icon(*WATCH_ICONS.get(key, ('cz_shield', '🛡️')))}  {label}  ┃  `{label_of(DETECTOR_PUNISH, value)}`",
                "-# " + next(o[2] for o in DETECTOR_PUNISH if o[0] == value)], inter.user), ephemeral=True)

    class MinutesModal(discord.ui.Modal):
        def __init__(self, panel, key, current, done_title, after):
            super().__init__(title="Timeout length", timeout=600)
            self.panel, self.key, self.done_title, self.after = panel, key, done_title, after
            self.box = discord.ui.TextInput(default=str(current), max_length=5, placeholder="1 - 40320")
            self.add_item(discord.ui.Label(text="Minutes", description="How long they stay muted  •  max 28 days (40320)",
                                           component=self.box))

        async def on_submit(self, inter):
            try:
                mins = ui.parse_int(self.box.value, 1, 40320, "Minutes")
            except ValueError as exc:
                return await inter.response.send_message(embed=ui.error_card(str(exc)), ephemeral=True)
            c = C(inter.guild)
            self.after(c)
            c[self.key] = mins
            save()
            await self.panel.redraw(inter)
            await inter.followup.send(embed=ui.done_card("cz_timer", "⏱️", self.done_title,
                                                         [f"{ui.icon('cz_gavel', '🔨')}  Timeout  ┃  `{mins} min`"],
                                                         inter.user), ephemeral=True)

    class ConfirmLockdown(discord.ui.View):
        def __init__(self, panel):
            super().__init__(timeout=60)
            self.panel = panel

        @discord.ui.button(label="Yes, lock everything", style=discord.ButtonStyle.danger)
        async def yes(self, inter, button):
            await inter.response.edit_message(embed=ui.done_card("cz_lock", "🔒", "Locking Down", [
                "-# " + ui.tiny("locking every text channel, please wait")], inter.user), view=None)
            ok = await lockdown(inter.guild, f"Security Center lockdown by {inter.user}")
            text = "Every text channel is locked. End it from the panel." if ok else "Already locked, or I'm missing Manage Channels."
            await inter.edit_original_response(embed=ui.done_card("cz_lock", "🔒",
                                                                  "Lockdown Enabled" if ok else "Lockdown Not Started",
                                                                  [text], inter.user))
            await self.panel.refresh()

        @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
        async def no(self, inter, button):
            await inter.response.edit_message(embed=ui.done_card("cz_info", "ℹ️", "Cancelled", ["Nothing changed."],
                                                                 inter.user), view=None)

    class ConfirmPanic(discord.ui.View):
        def __init__(self, panel):
            super().__init__(timeout=60)
            self.panel = panel

        @discord.ui.button(label="Yes, PANIC", style=discord.ButtonStyle.danger)
        async def yes(self, inter, button):
            await inter.response.edit_message(embed=ui.done_card("cz_panic", "🚨", "Panic Mode Starting", [
                "-# " + ui.tiny("locking the server, please wait")], inter.user, ui.RED), view=None)
            result = await panic_on(inter.guild, inter.user)
            if result is None:
                lines = ["Panic Mode is already on."]
            else:
                locked, invites = result
                lines = [f"{ui.icon('cz_lock', '🔒')}  Channels locked  ┃  `{'yes' if locked else 'no (check Manage Channels)'}`",
                         f"{ui.icon('cz_invite', '📨')}  Invites paused  ┃  `{'yes' if invites else 'no (check Manage Server)'}`",
                         f"{ui.icon('cz_people', '👥')}  New accounts  ┃  `kicked (under 7 days)`"]
            await inter.edit_original_response(embed=ui.done_card("cz_panic", "🚨", "Panic Mode On", lines,
                                                                  inter.user, ui.RED))
            await self.panel.refresh()

        @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
        async def no(self, inter, button):
            await inter.response.edit_message(embed=ui.done_card("cz_info", "ℹ️", "Cancelled", ["Nothing changed."],
                                                                 inter.user), view=None)

    class SecurityPanel(discord.ui.LayoutView):
        def __init__(self, guild):
            super().__init__(timeout=900)
            self.guild, self.page, self.message = guild, "home", None
            self.build()

        # ---------- drawing
        def header(self, key, on=None, flip_cb=None):
            e, f, name, sub = MODULES[key]
            text = f"## {ui.icon(e, f)}  {ui.fancy(name.upper())}\n-# {ui.tiny(sub)}"
            if flip_cb is None:
                return T(text)
            return discord.ui.Section(T(text), accessory=toggle(on, flip_cb))

        def build(self):
            self.clear_items()
            g, c, p = self.guild, C(self.guild), self.page
            t = c["thresholds"]
            box = discord.ui.Container(accent_colour=ui.BLUE)

            if p == "home":
                title = T(f"## {ui.icon('cz_shield', '🛡️')}  {ui.fancy('SECURITY CENTER')}\n"
                          f"-# {ui.tiny('protection settings for')} {g.name}")
                pic = g.icon.url if g.icon else (bot.user.display_avatar.url if bot.user else None)
                box.add_item(discord.ui.Section(title, accessory=discord.ui.Thumbnail(pic)) if pic else title)
                box.add_item(gap(True))
                action = {
                    "nuke": label_of(NUKE_PUNISH, c.get('attacker_action', 'ban')),
                    "raid": label_of(RAID_PUNISH, c.get('raid_action', 'lockdown')),
                    "spam": label_of(SPAM_PUNISH, c.get('spam_action', 'alert')),
                    "bot": label_of(BOT_PUNISH, c.get('bot_action', 'kick')),
                }
                switch = {"nuke": c["anti_nuke"], "raid": c["anti_raid"], "spam": c["anti_spam"],
                          "bot": c.get("anti_bot", True)}
                for i, key in enumerate(("nuke", "raid", "spam", "bot")):     # Discord allows 40 parts per panel
                    e, f, name, sub = MODULES[key]
                    box.add_item(discord.ui.Section(
                        T(item(e, f, name, onoff(switch[key]), f"-# Action  ›  `{action[key]}`")),
                        accessory=manage(self.opener(key))))
                box.add_item(gap(True))
                guards = [c.get("auto_quarantine", True), c["auto_lockdown"], c.get("role_lock", True),
                          c["anti_webhook"], c["anti_permission"]]
                box.add_item(discord.ui.Section(T(item("cz_shield", "🛡️", "Auto Guards",
                    f"`{sum(guards)}/{len(guards)}` on")),
                    accessory=manage(self.opener("guards"))))
                box.add_item(space())
                ag = c.get("admin_guard")
                box.add_item(discord.ui.Section(T(item("cz_crown", "👑", "Admin Guard",
                    f"{onoff(ag)}  ·  Owner Lock `{'on' if c.get('owner_lock') else 'off'}`")),
                    accessory=manage(self.opener("admin"))))
                box.add_item(space())
                box.add_item(discord.ui.Section(T(item("cz_list", "✅", "Whitelist",
                    f"`{len(c['trusted_ids'])}` members  ·  `{len(c.get('trusted_role_ids', []))}` roles")),
                    accessory=manage(self.opener("whitelist"))))
                box.add_item(space())
                log = c.get("log_channel_id")
                box.add_item(discord.ui.Section(T(item("cz_gear", "⚙️", "Settings & Tools",
                    f"Log  ›  {f'<#{log}>' if log else '`not set`'}",
                    f"Lockdown  ›  {lock_text(g)}")),
                    accessory=manage(self.opener("settings"))))
                box.add_item(gap(True))
                panic = c.get("panic")
                box.add_item(discord.ui.Section(T(item("cz_panic", "🚨", "Panic Mode",
                    (f"{ui.icon('cz_on', '🟢')} **ACTIVE** since <t:{int(panic['since'])}:R>" if panic else
                     "-# One tap: lock every channel, pause invites, kick new accounts, ban raiders"))),
                    accessory=make_button("Calm down" if panic else "Activate",
                                          discord.ButtonStyle.success if panic else discord.ButtonStyle.danger,
                                          self.panic_click, ui.emoji("cz_panic", "🚨"))))

            elif p == "nuke":
                box.add_item(self.header("nuke", c["anti_nuke"], self.flip("anti_nuke", "Anti-Nuke", strong=True)))
                box.add_item(gap(True))
                box.add_item(discord.ui.Section(T(item("cz_gauge", "📊", "Limits",
                    "-# One member going over these counts as an attack")),
                    accessory=manage(self.nuke_limits, "Edit")))
                box.add_item(T(rows([
                    ("cz_trash", "🗑️", "Channel / role deletes", t['Channel/Role Deletion']),
                    ("cz_gavel", "🔨", "Bans", t['Mass Bans']),
                    ("cz_leave", "👢", "Kicks", t['Mass Kicks']),
                    ("cz_crown", "👑", "Admin grabs", t['Dangerous Permission Changes']),
                    ("cz_timer", "⏱️", "All within", f"{c['window_seconds']} seconds"),
                ])))
                box.add_item(gap(True))
                mode = c.get("attacker_action", "ban")
                extra = f"  ·  `{c.get('attacker_timeout_minutes', 60)} min`" if mode == "timeout" else ""
                box.add_item(T(item("cz_gavel", "🔨", "Punishment", f"-# What happens to the attacker{extra}")))
                box.add_item(discord.ui.ActionRow(self.choice(NUKE_PUNISH, mode, "Choose a punishment…", "attacker_action",
                                                              "Nuke Punishment Set", strong=True,
                                                              minutes_key="attacker_timeout_minutes")))
                box.add_item(gap(True))
                own = {k: v for k, v in c.get("nuke_punish", {}).items() if v != "main"}
                names = {k: label for k, label, *_ in NUKE_WATCH}
                own_lines = [f"{ui.icon(*WATCH_ICONS.get(k, ('cz_shield', '🛡️')))}  {names[k]}  ›  `{label_of(DETECTOR_PUNISH, v)}`"
                             for k, v in own.items() if k in names]
                box.add_item(discord.ui.Section(T(item("cz_gavel", "⚖️", "Per-detector punishment",
                    "-# Give a detector its own punishment", *(own_lines or ["-# All detectors use the main punishment"]))),
                    accessory=manage(self.detector_punish, "Set")))
                box.add_item(gap(True))
                watch = c.get("nuke_watch", {})
                on_keys = [k for k, *_ in NUKE_WATCH if watch.get(k, True)]
                box.add_item(T(item("cz_list", "✅", "What Anti-Nuke watches",
                                    f"-# `{len(on_keys)}/{len(NUKE_WATCH)}` on  ·  tick or untick in the menu")))
                pick = discord.ui.Select(placeholder="Pick what Anti-Nuke watches…", min_values=0,
                                         max_values=len(NUKE_WATCH), options=[
                    discord.SelectOption(label=label, value=key, description=f"{sub} · limit {t.get(lim, 3)}"[:100],
                                         emoji=ui.emoji(*WATCH_ICONS.get(key, ("cz_shield", "🛡️"))),
                                         default=key in on_keys)
                    for key, label, sub, lim in NUKE_WATCH])
                pick.callback = self.set_watch
                box.add_item(discord.ui.ActionRow(pick))
                box.add_item(T("-# Auto-Quarantine, Auto-Lockdown and Role Lock are in **Auto Guards** on the home page"))

            elif p == "guards":
                box.add_item(self.header("guards"))
                box.add_item(gap(True))
                guard_rows = [
                    ("cz_shield", "🛡️", "Auto-Quarantine", "Strips the attacker's admin roles instantly",
                     "auto_quarantine", c.get("auto_quarantine", True)),
                    ("cz_lock", "🔒", "Auto-Lockdown", "Locks every text channel after an attack",
                     "auto_lockdown", c["auto_lockdown"]),
                    ("cz_lock", "🔐", "Role Lock", "Takes back any role given by someone not on the Whitelist, even admins",
                     "role_lock", c.get("role_lock", True)),
                    ("cz_crown", "👑", "Role-grant guard", "Takes back admin roles given by non-trusted members",
                     "anti_permission", c["anti_permission"]),
                    ("cz_link", "🔗", "Webhook watch", "Alerts when webhooks are created or changed",
                     "anti_webhook", c["anti_webhook"]),
                ]
                for i, (e, f, name, sub, key, on) in enumerate(guard_rows):
                    if i:
                        box.add_item(space())
                    box.add_item(discord.ui.Section(T(item(e, f, name, f"-# {sub}")),
                                                    accessory=toggle(on, self.flip(key, name, strong=True))))

            elif p == "raid":
                box.add_item(self.header("raid", c["anti_raid"], self.flip("anti_raid", "Anti-Raid")))
                box.add_item(gap(True))
                days = int(c.get("raid_new_account_days", 0))
                level = next((k for k, v in RAID_LEVELS.items()
                              if v == (t["Suspicious Joins"], c["raid_window_seconds"], days,
                                       c.get("raid_action"), c.get("raid_new_account_action"))), "custom")
                box.add_item(T(item("cz_raid", "🚨", "Protection level",
                                    "-# A quick preset  ·  everything below can still be changed")))
                lv = discord.ui.Select(placeholder="Pick a protection level…", options=[
                    discord.SelectOption(label="Low", value="low", default=level == "low", emoji="🟢",
                                         description="15 joins/10s → alert only  ·  for small friendly servers"),
                    discord.SelectOption(label="Medium", value="medium", default=level == "medium", emoji="🟡",
                                         description="10 joins/20s → lockdown  ·  accounts under 3 days flagged"),
                    discord.SelectOption(label="High", value="high", default=level == "high", emoji="🔴",
                                         description="6 joins/30s → ban raiders  ·  accounts under 7 days kicked"),
                    discord.SelectOption(label="Custom", value="custom", default=level == "custom", emoji="⚙️",
                                         description="Your own numbers from Limits and the menus below"),
                ])
                lv.callback = self.set_level
                box.add_item(discord.ui.ActionRow(lv))
                box.add_item(gap(True))
                box.add_item(discord.ui.Section(T(item("cz_gauge", "📊", "Limits",
                    "-# This many joins that fast counts as a raid")),
                    accessory=manage(self.raid_limits, "Edit")))
                box.add_item(T(rows([
                    ("cz_join", "📥", "Joins", t['Suspicious Joins']),
                    ("cz_timer", "⏱️", "Within", f"{c['raid_window_seconds']} seconds"),
                    ("cz_people", "👥", "Minimum account age", f"{days} days" if days else "off"),
                ])))
                box.add_item(gap(True))
                box.add_item(T(item("cz_gavel", "🔨", "Raid punishment", "-# What happens when a raid is caught")))
                box.add_item(discord.ui.ActionRow(self.choice(RAID_PUNISH, c.get("raid_action", "lockdown"),
                                                              "Choose a raid punishment…", "raid_action", "Raid Action Set")))
                box.add_item(space())
                box.add_item(T(item("cz_people", "👥", "New account punishment",
                    f"-# For accounts younger than {days} days" if days else
                    "-# Set a minimum account age in Limits to use this")))
                box.add_item(discord.ui.ActionRow(self.choice(NEWACC_PUNISH, c.get("raid_new_account_action", "alert"),
                                                              "Choose a new-account punishment…", "raid_new_account_action",
                                                              "New Account Action Set")))
                box.add_item(gap(True))
                box.add_item(discord.ui.Section(T(item("cz_block", "⛔", "Blacklist",
                    f"-# {len(c.get('raid_blacklist', []))} users  ·  banned the moment they join")),
                    accessory=manage(self.blacklist, "Edit")))
                box.add_item(space())
                box.add_item(discord.ui.Section(T(item("cz_lock", "🔒", "Lockdown", f"-# Now: {lock_text(g)}")),
                                                accessory=self.lockdown_button()))

            elif p == "spam":
                box.add_item(self.header("spam", c["anti_spam"], self.flip("anti_spam", "Anti-Spam")))
                box.add_item(gap(True))
                off = lambda v, text: text if int(v or 0) else "off"
                box.add_item(discord.ui.Section(T(item("cz_gauge", "📊", "Limits",
                    "-# Going over any of these counts as spam  ·  0 turns one off")),
                    accessory=manage(self.spam_limits, "Edit")))
                box.add_item(T(rows([
                    ("cz_copy", "🔁", "Same message", f"{t.get('Spam', 5)} times in 8s"),
                    ("cz_mention", "📣", "Mentions", f"{c.get('spam_mentions', 8)} in one message"),
                    ("cz_spam", "🌊", "Message flood", off(c.get("spam_flood", 8), f"{c.get('spam_flood', 8)} messages in 5s")),
                    ("cz_clip", "📎", "Attachment spam", off(c.get("spam_files", 5), f"{c.get('spam_files', 5)} files in 10s")),
                    ("cz_smile", "😀", "Emoji spam", off(c.get("spam_emojis", 15), f"{c.get('spam_emojis', 15)} in one message")),
                ])))
                box.add_item(space())
                box.add_item(discord.ui.Section(T(item("cz_invite", "🔗", "Invite links",
                    "-# Discord invites from members without Manage Server")),
                    accessory=toggle(c.get("spam_invites", True), self.flip("spam_invites", "Invite Link Guard"))))
                box.add_item(gap(True))
                act = c.get("spam_action", "alert")
                extra = f"  ·  `{c.get('spam_timeout_minutes', 10)} min`" if act == "timeout" else ""
                box.add_item(T(item("cz_gavel", "🔨", "Punishment", f"-# What happens to the spammer{extra}")))
                box.add_item(discord.ui.ActionRow(self.choice(SPAM_PUNISH, act, "Choose a punishment…", "spam_action",
                                                              "Spam Action Set", minutes_key="spam_timeout_minutes")))
                sg = c.get("scam_guard") or {}
                box.add_item(gap(True))
                box.add_item(discord.ui.Section(T(item("cz_hook", "🎣", "Scam links",
                    "-# Fake nitro / steam / discord look-alike sites  ·  works even when Anti-Spam is off")),
                    accessory=toggle(sg.get("on", True), self.scam_flip)))
                sp = menu(SCAM_PUNISH, sg.get("action", "timeout"), "What happens to the sender…")
                sp.callback = self.scam_action
                box.add_item(discord.ui.ActionRow(sp))

            elif p == "bot":
                box.add_item(self.header("bot", c.get("anti_bot", True), self.flip("anti_bot", "Anti-Bot", strong=True)))
                box.add_item(gap(True))
                box.add_item(T(item("cz_robot", "🤖", "Bot punishment",
                                    "-# What happens to a bot added by a non-trusted member")))
                box.add_item(discord.ui.ActionRow(self.choice(BOT_PUNISH, c.get("bot_action", "kick"),
                                                              "Choose what happens to the bot…", "bot_action",
                                                              "Anti-Bot Action Set", strong=True)))
                box.add_item(gap(True))
                box.add_item(T(item("cz_user", "👤", "Inviter punishment",
                                    "-# What happens to whoever added that bot")))
                box.add_item(discord.ui.ActionRow(self.choice(INVITER_PUNISH, inviter_mode(c),
                                                              "Choose what happens to the inviter…", "bot_inviter_action",
                                                              "Inviter Punishment Set", strong=True)))
                box.add_item(gap(True))
                box.add_item(T("-# Bots added by the owner or whitelisted members are always allowed"))

            elif p == "whitelist":
                box.add_item(self.header("whitelist"))
                box.add_item(gap(True))
                users = discord.ui.UserSelect(placeholder="Pick trusted members…", min_values=0, max_values=25,
                                              default_values=[discord.Object(id=i) for i in c["trusted_ids"][:25]])
                users.callback = self.set_users
                roles = discord.ui.RoleSelect(placeholder="Pick trusted roles…", min_values=0, max_values=25,
                                              default_values=[discord.Object(id=i) for i in c.get("trusted_role_ids", [])[:25]])
                roles.callback = self.set_roles
                box.add_item(T(item("cz_user", "👤", "Trusted members", f"-# {len(c['trusted_ids'])} selected  ·  up to 25")))
                box.add_item(discord.ui.ActionRow(users))
                box.add_item(space())
                box.add_item(T(item("cz_list", "✅", "Trusted roles",
                                    f"-# {len(c.get('trusted_role_ids', []))} selected  ·  everyone with these roles is trusted")))
                box.add_item(discord.ui.ActionRow(roles))
                box.add_item(gap(True))
                box.add_item(discord.ui.Section(T("-# Trusted members are never punished by Anti-Nuke, Anti-Raid, "
                                                  "Anti-Spam or Anti-Bot. What you pick in the menus becomes the whitelist."),
                                                accessory=make_button("Clear all", discord.ButtonStyle.danger,
                                                                      self.clear_whitelist, ui.emoji("cz_reset", "🔄"))))

            elif p == "settings":
                box.add_item(self.header("settings"))
                box.add_item(gap(True))
                log = discord.ui.ChannelSelect(placeholder="Pick the log channel…",
                                               channel_types=[discord.ChannelType.text], min_values=0, max_values=1,
                                               default_values=[discord.Object(id=c["log_channel_id"])] if c.get("log_channel_id") else [])
                log.callback = self.set_log
                box.add_item(T(item("cz_hash", "#️⃣", "Log channel", "-# Every security alert is posted here")))
                box.add_item(discord.ui.ActionRow(log))
                box.add_item(gap(True))
                box.add_item(discord.ui.Section(T(item("cz_lock", "🔒", "Lockdown", f"-# Now: {lock_text(g)}")),
                                                accessory=self.lockdown_button()))
                box.add_item(space())
                alerts = len(history[g.id])
                box.add_item(discord.ui.Section(T(item("cz_timer", "📜", "Alert Log",
                    f"-# {alerts} recent alert{'s' if alerts != 1 else ''} since the bot started")),
                    accessory=manage(self.opener("logs"), "View")))
                box.add_item(gap(True))
                box.add_item(discord.ui.Section(T(item("cz_spark", "🧰", "Protection Tools",
                    "-# Security Scan · Verification · Backups & Recovery · Server Guard · Name Filter · Weekly Report")),
                    accessory=make_button("Open", discord.ButtonStyle.primary, self.opener("tools"),
                                          ui.emoji("cz_spark", "🧰"))))
                box.add_item(gap(True))
                paused = invites_paused(g)
                box.add_item(discord.ui.Section(T(item("cz_invite", "📨", "Pause invites",
                    f"-# Now: {'⏸️ **paused** · nobody can join' if paused else 'open'}  ·  use it during a raid")),
                    accessory=make_button("Resume" if paused else "Pause",
                                          discord.ButtonStyle.success if paused else discord.ButtonStyle.danger,
                                          self.invites_click, ui.emoji("cz_invite", "📨"))))
                box.add_item(space())
                has_pw = bool(c.get("password"))
                box.add_item(discord.ui.Section(T(item("cz_lock", "🔑", "Security password",
                    f"{onoff(has_pw)}  ·  admins type it before changing security (owner never)")),
                    accessory=make_button("Change" if has_pw else "Set", discord.ButtonStyle.secondary,
                                          self.password_click, ui.emoji("cz_lock", "🔑"))))

            elif p == "admin":
                ag = c.get("admin_guard", False)
                box.add_item(self.header("admin", ag, self.guard_master))
                box.add_item(gap(True))
                box.add_item(T("-# The owner and Whitelist are never limited. Everyone else, admins included, is."))
                box.add_item(gap(True))
                box.add_item(discord.ui.Section(T(item("cz_lock", "🔐", "Role Lock",
                    "-# Roles they give are taken back")),
                    accessory=toggle(c.get("role_lock", True), self.guard_flip("role_lock", "Role Lock"))))
                box.add_item(space())
                box.add_item(discord.ui.Section(T(item("cz_pencil", "✏️", "Edit guard",
                    "-# Channel and role edits (names, permissions) are put back")),
                    accessory=toggle(c.get("guard_edits", True), self.guard_flip("guard_edits", "Edit Guard"))))
                box.add_item(space())
                box.add_item(discord.ui.Section(T(item("cz_headset", "🎧", "Voice guard",
                    "-# Moving or disconnecting members counts toward a limit")),
                    accessory=toggle(c.get("guard_vc", True), self.guard_flip("guard_vc", "Voice Guard"))))
                box.add_item(space())
                box.add_item(discord.ui.Section(T(item("cz_shield", "🛡️", "Owner Lock",
                    "-# Only the owner and Whitelist can open the bot's setting panels")),
                    accessory=toggle(c.get("owner_lock", False), self.guard_flip("owner_lock", "Owner Lock"))))
                box.add_item(gap(True))
                box.add_item(discord.ui.Section(T(item("cz_gauge", "📊", "Limits",
                    "-# Going over these inside the time window gets punished")),
                    accessory=manage(self.admin_limits, "Edit")))
                box.add_item(T(rows([
                    ("cz_headset", "🎧", "Voice moves / disconnects", t.get("Voice Moves", 5)),
                    ("cz_pencil", "✏️", "Undone edits", t.get("Admin Edits", 3)),
                    ("cz_timer", "⏱️", "Within", f"{c['window_seconds']} seconds"),
                ])))
                box.add_item(gap(True))
                current = c.get("nuke_punish", {}).get("voice", "quarantine")
                box.add_item(T(item("cz_gavel", "🔨", "Punishment", "-# For an admin who goes over a limit")))
                pun = menu([o for o in DETECTOR_PUNISH if o[0] != "main"], current, "Choose a punishment…")
                pun.callback = self.admin_punish
                box.add_item(discord.ui.ActionRow(pun))
                if ag and not c["trusted_ids"] and not c.get("trusted_role_ids"):
                    box.add_item(T("⚠️  Whitelist is empty: add your trusted admins so they aren't limited."))

            elif p == "tools":
                box.add_item(self.header("tools"))
                box.add_item(gap(True))
                v = c.get("verify") or {}
                nf = c.get("name_filter") or {}
                path, data = latest_backup(g.id)
                when = backup_time(path)
                box.add_item(discord.ui.Section(T(item("cz_shield", "🔍", "Security Scan",
                    "-# Checks roles, permissions and settings for weak spots  ·  gives a score")),
                    accessory=make_button("Scan", discord.ButtonStyle.primary, self.run_scan, ui.emoji("cz_shield", "🛡️"))))
                box.add_item(space())
                box.add_item(discord.ui.Section(T(item("cz_ok", "✅", "Verification",
                    f"{onoff(v.get('on'))}  ·  members press a button to get in")),
                    accessory=manage(self.opener("verify"))))
                box.add_item(space())
                box.add_item(discord.ui.Section(T(item("cz_reset", "♻️", "Backups & Recovery",
                    f"-# Last backup: {f'<t:{when}:R>' if when else 'none yet'}  ·  "
                    f"auto daily {'on' if c.get('auto_backup', True) else 'off'}")),
                    accessory=manage(self.opener("recovery"))))
                box.add_item(space())
                box.add_item(discord.ui.Section(T(item("cz_server", "🖥️", "Server Guard",
                    "-# Name, icon, banner, vanity changes by non-whitelisted members are undone")),
                    accessory=toggle(c.get("server_guard", False), self.flip("server_guard", "Server Guard", strong=True))))
                box.add_item(space())
                box.add_item(discord.ui.Section(T(item("cz_block", "🚫", "Name Filter",
                    f"{onoff(nf.get('on'))}  ·  `{len(nf.get('words', []))}` words  ·  "
                    f"{label_of(NAME_PUNISH, nf.get('action', 'kick'))}")),
                    accessory=manage(self.opener("names"))))
                box.add_item(space())
                box.add_item(discord.ui.Section(T(item("cz_scroll", "📜", "Weekly Report",
                    "-# A summary card in your log channel every 7 days")),
                    accessory=toggle(c.get("weekly_report", True), self.flip("weekly_report", "Weekly Report"))))
                box.add_item(discord.ui.ActionRow(
                    make_button("Preview report", discord.ButtonStyle.secondary, self.preview_report,
                                ui.emoji("cz_scroll", "📜"))))
                box.add_item(space())
                box.add_item(discord.ui.Section(T(item("cz_lock", "🔻", "Strip Roles",
                    f"-# Take all powerful roles from a member  ·  `{len(c.get('stripped') or {})}` stripped now")),
                    accessory=manage(self.opener("strip"))))

            elif p == "strict":
                st = strict_cfg(g)
                frozen = len(c.get("frozen") or [])
                box.add_item(self.header("strict"))
                box.add_item(gap(True))
                box.add_item(discord.ui.Section(T(item("cz_gavel", "⚖️", "Ban approval",
                    "-# Their bans are undone until you press Approve")),
                    accessory=toggle(st["approval"], self.strict_flip("approval", "Ban Approval"))))
                box.add_item(space())
                box.add_item(discord.ui.Section(T(item("cz_shield", "🛡️", "Protected members",
                    "-# Nobody can ban, kick, timeout or mute the owner and Whitelist")),
                    accessory=toggle(st["protect"], self.strict_flip("protect", "Protected Members"))))
                box.add_item(space())
                box.add_item(discord.ui.Section(T(item("cz_timer", "🌙", "Night lock",
                    f"-# `{st['night_start']:02d}:00 – {st['night_end']:02d}:00`  {tz_text(st['tz'])}  ·  "
                    "no bans, deletes or server edits")),
                    accessory=toggle(st["night"], self.strict_flip("night", "Night Lock"))))
                box.add_item(space())
                box.add_item(discord.ui.Section(T(item("cz_lock", "🧊", "Freeze staff",
                    f"-# Take every admin's powers at once  ·  `{frozen}` frozen now" if frozen
                    else "-# Take every admin's powers at once, give them back later")),
                    accessory=make_button("Unfreeze" if frozen else "Freeze",
                                          discord.ButtonStyle.success if frozen else discord.ButtonStyle.danger,
                                          self.freeze_click, ui.emoji("cz_lock", "🧊"))))
                box.add_item(gap(True))
                box.add_item(discord.ui.ActionRow(
                    make_button("Night hours", discord.ButtonStyle.secondary, self.night_edit, ui.emoji("cz_timer", "🕒"))))
                box.add_item(T("-# The owner and Whitelist are never limited  ·  breaking a rule takes their powerful roles"))

            elif p == "strip":
                box.add_item(self.header("strip"))
                box.add_item(gap(True))
                box.add_item(T(item("cz_lock", "🔻", "Strip a member",
                    "-# Removes every role with admin / mod powers. Normal roles stay. Saved so you can give them back.")))
                pick = discord.ui.UserSelect(placeholder="Strip roles from…", min_values=1, max_values=5)
                pick.callback = self.strip_pick
                box.add_item(discord.ui.ActionRow(pick))
                box.add_item(gap(True))
                stripped = c.get("stripped") or {}
                box.add_item(T(item("cz_unlock", "🔺", f"Stripped  ·  {len(stripped)}",
                    "\n".join(f"> <@{uid}>  ·  `{len(ids)}` roles" for uid, ids in list(stripped.items())[:10])
                    or "-# Nobody right now")))
                if stripped:
                    back = discord.ui.Select(placeholder="Give roles back to…", min_values=1,
                                             max_values=min(25, len(stripped)), options=[
                        discord.SelectOption(label=(g.get_member(int(uid)).display_name if g.get_member(int(uid))
                                                    else uid)[:100], value=uid, emoji="🔺")
                        for uid in list(stripped)[:25]])
                    back.callback = self.revert_pick
                    box.add_item(discord.ui.ActionRow(back))
                box.add_item(T("-# The owner and you can't be stripped  ·  my role must be above their roles"))

            elif p == "verify":
                v = c.get("verify") or {}
                box.add_item(self.header("verify", v.get("on"), self.verify_flip))
                box.add_item(gap(True))
                role, ch = g.get_role(v.get("role") or 0), g.get_channel(v.get("channel") or 0)
                box.add_item(discord.ui.Section(T(item("cz_spark", "✨", "Auto setup",
                    "-# Makes a ✅ Verified role and a verify channel, gives the role to everyone already here, "
                    "then hides the server from new members until they press Verify")),
                    accessory=make_button("Auto setup", discord.ButtonStyle.primary, self.verify_auto,
                                          ui.emoji("cz_spark", "✨"))))
                box.add_item(gap(True))
                box.add_item(T(rows([
                    ("cz_crown", "🎭", "Verified role", role.name if role else "not set"),
                    ("cz_hash", "#️⃣", "Verify channel", f"#{ch.name}" if ch else "not set"),
                ])))
                box.add_item(space())
                box.add_item(discord.ui.Section(T(item("cz_gauge", "➕", "Math question",
                    "-# They answer a small sum like 4 + 7 too  ·  stops simple bots")),
                    accessory=toggle(v.get("math", False), self.verify_math)))
                box.add_item(space())
                box.add_item(discord.ui.Section(T(item("cz_shield", "🖼️", "Picture captcha",
                    "-# They read a 5-letter code from a picture  ·  strongest, stops raid bots")),
                    accessory=toggle(v.get("captcha", False), self.verify_captcha)))
                box.add_item(space())
                box.add_item(discord.ui.Section(T(item("cz_mail", "📨", "Verify message",
                    f"-# Post the Verify button {f'in {ch.mention}' if ch else 'after Auto setup'}")),
                    accessory=make_button("Post", discord.ButtonStyle.secondary, self.verify_post,
                                          ui.emoji("cz_mail", "📨"))))
                box.add_item(T("-# Turning it **OFF** gives @everyone their old permissions back"))

            elif p == "recovery":
                box.add_item(self.header("recovery"))
                box.add_item(gap(True))
                path, data = latest_backup(g.id)
                when = backup_time(path)
                if data:
                    box.add_item(T(rows([
                        ("cz_timer", "🕒", "Newest backup", f"{datetime.fromtimestamp(when, timezone.utc):%d %b %Y, %H:%M} UTC" if when else "?"),
                        ("cz_name", "🏷️", "Roles saved", len(data.get("roles", []))),
                        ("cz_hash", "#️⃣", "Channels saved", len(data.get("channels", []))),
                        ("cz_smile", "😀", "Emojis saved", len(data.get("emojis", []))),
                        ("cz_gavel", "🔨", "Bans saved", len(data.get("bans", []))),
                        ("cz_server", "💾", "Backups kept", f"{len(backups_of(g.id))} / 7"),
                    ])))
                else:
                    box.add_item(T(f"{ui.icon('cz_warn', '⚠️')}  No backup yet  ·  press **Backup now**"))
                box.add_item(space())
                box.add_item(discord.ui.Section(T(item("cz_reset", "🔄", "Auto backup",
                    "-# One backup every 24 hours  ·  the newest 7 are kept")),
                    accessory=toggle(c.get("auto_backup", True), self.flip("auto_backup", "Auto Backup"))))
                box.add_item(gap(True))
                box.add_item(discord.ui.ActionRow(
                    make_button("Backup now", discord.ButtonStyle.primary, self.backup_now, ui.emoji("cz_server", "💾")),
                    make_button("Restore missing", discord.ButtonStyle.danger, self.restore_click,
                                ui.emoji("cz_reset", "♻️")),
                    make_button("Restore bans", discord.ButtonStyle.danger, self.restore_bans,
                                ui.emoji("cz_gavel", "🔨")),
                    make_button("Copy to server", discord.ButtonStyle.secondary, self.clone_click,
                                ui.emoji("cz_copy", "📋"))))
                box.add_item(T("-# **Restore missing** re-creates roles and channels from the newest backup that were "
                               "deleted, plus missing emojis. **Restore bans** bans again everyone in the backup who was unbanned. "
                               "**Copy to server** builds this server's roles and channels in another server you own. "
                               "Nothing that still exists is touched. Messages can't be restored."))

            elif p == "names":
                nf = c.get("name_filter") or {}
                box.add_item(self.header("names", nf.get("on"), self.names_flip))
                box.add_item(gap(True))
                words = nf.get("words", [])
                box.add_item(discord.ui.Section(T(item("cz_badword", "🤬", f"Blocked words  ·  {len(words)}",
                    "-# " + ("  ".join(f"`{w}`" for w in words[:20]) or "none yet")
                    + (f"  … +{len(words) - 20}" if len(words) > 20 else ""))),
                    accessory=manage(self.names_edit, "Edit")))
                box.add_item(gap(True))
                box.add_item(T(item("cz_gavel", "🔨", "Action", "-# What happens to someone with a blocked name")))
                pick = menu(NAME_PUNISH, nf.get("action", "kick"), "Choose an action…")
                pick.callback = self.names_action
                box.add_item(discord.ui.ActionRow(pick))
                box.add_item(T("-# The owner and whitelisted members are never checked"))

            elif p == "logs":
                box.add_item(self.header("logs"))
                box.add_item(gap(True))
                logs = list(history[g.id])[:12]
                if logs:
                    text = "\n".join(f"`{l[:8]}`  {l[9:][:160]}" for l in logs)
                else:
                    text = f"{ui.icon('cz_ok', '✅')}  No alerts since the bot started. All quiet."
                box.add_item(T(text[:3500]))
                box.add_item(T("-# Newest first  ·  times are UTC  ·  older alerts are in your log channel"))

            if p != "home":
                box.add_item(gap(True))
                nav = [make_button("Back", discord.ButtonStyle.secondary, self.go_home, ui.emoji("cz_previous", "⬅️")),
                       make_button("Refresh", discord.ButtonStyle.secondary, self.reload, ui.emoji("cz_reset", "🔄"))]
                if p == "admin":
                    nav.append(make_button("Strict rules", discord.ButtonStyle.primary, self.opener("strict"),
                                           ui.emoji("cz_crown", "⚖️")))
                box.add_item(discord.ui.ActionRow(*nav))
            self.add_item(box)
            return self

        def lockdown_button(self):
            active = self.guild.id in lockdowns
            return make_button("End" if active else "Lock now",
                               discord.ButtonStyle.success if active else discord.ButtonStyle.danger,
                               self.lockdown_click, ui.emoji("cz_lock", "🔒"))

        def choice(self, options, current, placeholder, key, done_title, strong=False, minutes_key=None):
            m = menu(options, current, placeholder)

            async def picked(inter):
                if strong and not can_strong(inter.user, inter.guild):
                    return await self.need_strong(inter)
                value = m.values[0]
                if value == "timeout" and minutes_key:
                    def after(c):
                        c[key] = "timeout"
                    return await inter.response.send_modal(
                        MinutesModal(self, minutes_key, C(inter.guild).get(minutes_key, 10), done_title, after))
                C(inter.guild)[key] = value
                save()
                await self.redraw(inter)
                await inter.followup.send(embed=ui.done_card("cz_gavel", "🔨", done_title, [
                    f"{ui.icon('cz_ok', '✅')}  Now  ┃  `{label_of(options, value)}`",
                    "-# " + next(o[2] for o in options if o[0] == value)], inter.user), ephemeral=True)
            m.callback = picked
            return m

        # ---------- protection tools
        async def run_scan(self, inter):
            await inter.response.send_message(embed=scan_embed(inter.guild), ephemeral=True)

        async def preview_report(self, inter):
            await inter.response.send_message(embed=report_embed(inter.guild), ephemeral=True)

        async def names_flip(self, inter):
            nf = C(inter.guild).setdefault("name_filter", {})
            nf["on"] = not nf.get("on", False)
            save()
            await self.redraw(inter)

        async def names_edit(self, inter):
            await inter.response.send_modal(NameWordsModal(self, inter.guild))

        async def names_action(self, inter):
            nf = C(inter.guild).setdefault("name_filter", {})
            nf["action"] = inter.data.get("values", ["kick"])[0]
            save()
            await self.redraw(inter)

        async def verify_math(self, inter):
            v = C(inter.guild).setdefault("verify", {})
            v["math"] = not v.get("math", False)
            save()
            await self.redraw(inter)

        async def verify_captcha(self, inter):
            v = C(inter.guild).setdefault("verify", {})
            v["captcha"] = not v.get("captcha", False)
            save()
            await self.redraw(inter)

        async def verify_post(self, inter):
            v = C(inter.guild).get("verify") or {}
            ch = inter.guild.get_channel(v.get("channel") or 0)
            if ch is None:
                return await inter.response.send_message(embed=ui.error_card("Run **Auto setup** first."), ephemeral=True)
            try:
                await ch.send(embed=verify_embed(inter.guild), view=VerifyGate())
            except (discord.Forbidden, discord.HTTPException) as e:
                return await inter.response.send_message(embed=ui.error_card(f"I can't post there: {e}"), ephemeral=True)
            await inter.response.send_message(embed=ui.done_card("cz_mail", "📨", "Verify Message Posted", [
                f"{ui.icon('cz_ok', '✅')}  {ch.mention}"], inter.user), ephemeral=True)

        async def verify_auto(self, inter):
            if not can_strong(inter.user, inter.guild):
                return await self.need_strong(inter)
            panel = self

            async def run(i):
                await i.response.edit_message(embed=ui.done_card("cz_spark", "✨", "Setting Up Verification", [
                    "-# " + ui.tiny("this can take a few minutes on big servers")], i.user), view=None)

                async def status(text):
                    try:
                        await i.edit_original_response(embed=ui.done_card("cz_spark", "✨", "Setting Up Verification",
                                                                          [text], i.user))
                    except discord.HTTPException:
                        pass
                try:
                    role, ch, n = await verify_setup(i.guild, i.user, status)
                except (discord.Forbidden, discord.HTTPException) as e:
                    return await status(f"{ui.icon('cz_error', '❌')}  Stopped: {e}\n-# I need Manage Roles and Manage Channels")
                await i.edit_original_response(embed=ui.done_card("cz_ok", "✅", "Verification On", [
                    f"{ui.icon('cz_crown', '🎭')}  Role  ┃  {role.mention}",
                    f"{ui.icon('cz_hash', '#️⃣')}  Channel  ┃  {ch.mention}",
                    f"{ui.icon('cz_people', '👥')}  Given to  ┃  `{n}` members already here",
                    "-# New members only see the verify channel until they press Verify"], i.user, ui.GREEN))
                await panel.refresh()
            await inter.response.send_message(embed=discord.Embed(description=
                f"{ui.icon('cz_warn', '⚠️')}  **{ui.fancy('Set up Verification?')}**\n\n"
                f"{ui.icon('cz_crown', '🎭')}  A **✅ Verified** role is made and given to everyone already here\n"
                f"{ui.icon('cz_hash', '#️⃣')}  A **✅・verify** channel is made at the top\n"
                f"{ui.icon('cz_lock', '🔒')}  @everyone stops seeing channels, so new members must press Verify\n"
                "-# Turning Verification off later gives @everyone their old permissions back", color=ui.BLUE),
                view=ConfirmTool(self, run, "Yes, set it up"), ephemeral=True)

        async def verify_flip(self, inter):
            if not can_strong(inter.user, inter.guild):
                return await self.need_strong(inter)
            g = inter.guild
            v = C(g).setdefault("verify", {})
            if v.get("on"):
                await inter.response.defer()
                try:
                    await verify_off(g, inter.user)
                except (discord.Forbidden, discord.HTTPException) as e:
                    return await inter.followup.send(embed=ui.error_card(f"Couldn't restore @everyone: {e}"), ephemeral=True)
                await self.refresh()
                return await inter.followup.send(embed=ui.done_card("cz_off", "🔴", "Verification Off", [
                    "-# @everyone can see the server again"], inter.user, ui.RED), ephemeral=True)
            if g.get_role(v.get("role") or 0) is None:
                return await inter.response.send_message(embed=ui.error_card("Press **Auto setup** first."), ephemeral=True)
            await self.verify_auto(inter)

        async def backup_now(self, inter):
            await inter.response.defer()
            path, data = await asyncio.to_thread(make_backup, inter.guild, await backup_extras(inter.guild))
            await self.refresh()
            await inter.followup.send(embed=ui.done_card("cz_server", "💾", "Backup Saved", [
                f"{ui.icon('cz_name', '🏷️')}  Roles  ›  **`{len(data['roles'])}`**",
                f"{ui.icon('cz_hash', '#️⃣')}  Channels  ›  **`{len(data['channels'])}`**",
                f"{ui.icon('cz_smile', '😀')}  Emojis  ›  **`{len(data.get('emojis', []))}`**  ·  "
                f"{ui.icon('cz_gavel', '🔨')}  Bans  ›  **`{len(data.get('bans', []))}`**",
                "-# No messages or member data"], inter.user), ephemeral=True)

        async def restore_click(self, inter):
            if not can_strong(inter.user, inter.guild):
                return await self.need_strong(inter)
            path, data = latest_backup(inter.guild.id)
            if not data:
                return await inter.response.send_message(embed=ui.error_card("No backup yet. Press **Backup now** first."),
                                                         ephemeral=True)
            have_r, have_c = {r.id for r in inter.guild.roles}, {c.id for c in inter.guild.channels}
            miss_r = [r for r in data.get("roles", []) if r["id"] not in have_r]
            miss_c = [c for c in data.get("channels", []) if c["id"] not in have_c]
            have_e = {e.name for e in inter.guild.emojis}
            miss_e = [e for e in data.get("emojis", []) if e["name"] not in have_e]
            if not miss_r and not miss_c and not miss_e:
                return await inter.response.send_message(embed=ui.done_card("cz_ok", "✅", "Nothing Missing", [
                    "-# Every role and channel from the newest backup still exists"], inter.user, ui.GREEN), ephemeral=True)
            panel = self

            async def run(i):
                await i.response.edit_message(embed=ui.done_card("cz_reset", "♻️", "Restoring", [
                    "-# " + ui.tiny("re-creating roles and channels, please wait")], i.user), view=None)

                async def progress(r, c_):
                    try:
                        await i.edit_original_response(embed=ui.done_card("cz_reset", "♻️", "Restoring", [
                            f"{ui.icon('cz_name', '🏷️')}  Roles  `{r}`  ·  {ui.icon('cz_hash', '#️⃣')}  Channels  `{c_}`"], i.user))
                    except discord.HTTPException:
                        pass
                roles_made, chans_made, failed, when = await restore_missing(i.guild, i.user, progress)
                await i.edit_original_response(embed=ui.done_card("cz_ok", "✅", "Recovery Finished", [
                    f"{ui.icon('cz_name', '🏷️')}  Roles re-created  ┃  `{roles_made}`",
                    f"{ui.icon('cz_hash', '#️⃣')}  Channels re-created  ┃  `{chans_made}`",
                    *([f"{ui.icon('cz_warn', '⚠️')}  Couldn't make  ┃  {', '.join(failed[:8])}"] if failed else []),
                    "-# Members need their roles given back by hand"], i.user, ui.GREEN))
                await panel.refresh()
            names = ", ".join([f"@{r['name']}" for r in miss_r[:5]] + [f"#{c['name']}" for c in miss_c[:5]])
            await inter.response.send_message(embed=discord.Embed(description=
                f"{ui.icon('cz_reset', '♻️')}  **{ui.fancy('Restore from backup?')}**\n\n"
                f"{ui.icon('cz_name', '🏷️')}  Missing roles  ›  **`{len(miss_r)}`**\n"
                f"{ui.icon('cz_hash', '#️⃣')}  Missing channels  ›  **`{len(miss_c)}`**\n"
                f"{ui.icon('cz_smile', '😀')}  Missing emojis  ›  **`{len(miss_e)}`**\n"
                f"-# {names[:300]}\n-# If you use Wick, whitelist CHILL ZONE BOT first or it may stop me", color=ui.BLUE),
                view=ConfirmTool(self, run, "Yes, restore"), ephemeral=True)

        # ---------- Strict Rules
        def strict_flip(self, key, name):
            async def callback(inter):
                if not (inter.user.id == inter.guild.owner_id or trusted(inter.guild, inter.user)):
                    return await inter.response.send_message(embed=ui.error_card(
                        "Only the server owner or the Whitelist can change Strict Rules."), ephemeral=True)
                st = strict_cfg(inter.guild)
                st[key] = not st[key]
                save()
                await self.redraw(inter)
                await inter.followup.send(embed=ui.done_card("cz_on" if st[key] else "cz_off", "🟢" if st[key] else "🔴",
                                                             f"{name} {'On' if st[key] else 'Off'}", [], inter.user,
                                                             ui.GREEN if st[key] else ui.RED), ephemeral=True)
            return callback

        async def night_edit(self, inter):
            if not (inter.user.id == inter.guild.owner_id or trusted(inter.guild, inter.user)):
                return await inter.response.send_message(embed=ui.error_card(
                    "Only the server owner or the Whitelist can change Strict Rules."), ephemeral=True)
            await inter.response.send_modal(NightModal(self, strict_cfg(inter.guild)))

        async def freeze_click(self, inter):
            g = inter.guild
            if not (inter.user.id == g.owner_id or trusted(g, inter.user)):
                return await inter.response.send_message(embed=ui.error_card(
                    "Only the server owner or the Whitelist can freeze staff."), ephemeral=True)
            panel, frozen = self, bool(C(g).get("frozen"))

            async def run(i):
                await i.response.edit_message(embed=ui.done_card("cz_lock", "🧊", "Unfreezing…" if frozen else "Freezing…",
                                                                 ["-# " + ui.tiny("this can take a minute")], i.user), view=None)
                n = await (unfreeze_staff(i.guild, i.user) if frozen else freeze_staff(i.guild, i.user))
                await i.edit_original_response(embed=ui.done_card(
                    "cz_unlock" if frozen else "cz_lock", "🔥" if frozen else "🧊",
                    "Staff Unfrozen" if frozen else "Staff Frozen",
                    [f"{ui.icon('cz_ok', '✅')}  `{n}` members " + ("got their roles back" if frozen else "lost their powers")],
                    i.user, ui.GREEN if frozen else ui.RED))
                await panel.refresh()
            text = ("Every frozen member gets their roles back." if frozen else
                    "Every member with admin / mod roles loses them, except you, the owner and the Whitelist.")
            await inter.response.send_message(embed=discord.Embed(description=
                f"{ui.icon('cz_warn', '⚠️')}  **{ui.fancy('Unfreeze staff?' if frozen else 'Freeze all staff?')}**\n\n"
                f"{text}\n-# Their normal roles stay", color=ui.BLUE if frozen else ui.RED),
                view=ConfirmTool(self, run, "Yes, unfreeze" if frozen else "Yes, freeze"), ephemeral=True)

        # ---------- Batch A tools
        async def scam_flip(self, inter):
            sg = C(inter.guild).setdefault("scam_guard", {"on": True, "action": "timeout"})
            sg["on"] = not sg.get("on", True)
            save()
            await self.redraw(inter)

        async def scam_action(self, inter):
            sg = C(inter.guild).setdefault("scam_guard", {"on": True, "action": "timeout"})
            sg["action"] = inter.data.get("values", ["timeout"])[0]
            save()
            await self.redraw(inter)

        async def invites_click(self, inter):
            if not can_strong(inter.user, inter.guild):
                return await self.need_strong(inter)
            g = inter.guild
            if not g.me.guild_permissions.manage_guild:
                return await inter.response.send_message(embed=ui.error_card("I need Manage Server for this."), ephemeral=True)
            want = not invites_paused(g)
            await inter.response.defer()
            try:
                await g.edit(invites_disabled=want, reason=f"CHILL ZONE: invites {'paused' if want else 'resumed'} by {inter.user}")
            except (discord.Forbidden, discord.HTTPException, TypeError) as e:
                return await inter.followup.send(embed=ui.error_card(f"Couldn't change invites: {e}"), ephemeral=True)
            paused_cache[g.id] = want
            await self.refresh()
            await alert(g, "⏸️ INVITES PAUSED" if want else "▶️ INVITES RESUMED", f"By {inter.user.mention}",
                        discord.Color.orange() if want else discord.Color.green())
            await inter.followup.send(embed=ui.done_card("cz_invite", "📨", "Invites Paused" if want else "Invites Resumed", [
                "-# Nobody can join with an invite until you resume" if want else "-# People can join again"],
                inter.user, ui.RED if want else ui.GREEN), ephemeral=True)

        async def password_click(self, inter):
            if inter.user.id != inter.guild.owner_id:
                return await inter.response.send_message(embed=ui.error_card(
                    "Only the server owner can set the security password."), ephemeral=True)
            await inter.response.send_modal(SetPasswordModal(self))

        async def strip_pick(self, inter):
            if not can_strong(inter.user, inter.guild):
                return await self.need_strong(inter)
            await inter.response.defer()
            done, skipped = [], []
            for v in inter.data.get("values", []):
                m = inter.guild.get_member(int(v))
                if m is None or m.bot or m.id in (inter.guild.owner_id, inter.user.id):
                    skipped.append(f"<@{v}>")
                    continue
                try:
                    taken = await strip_member(inter.guild, m, inter.user)
                except (discord.Forbidden, discord.HTTPException):
                    taken = None
                (done if taken else skipped).append(m.mention + (f" `{len(taken)}`" if taken else ""))
            await self.refresh()
            await inter.followup.send(embed=ui.done_card("cz_lock", "🔻", "Roles Stripped", [
                f"{ui.icon('cz_ok', '✅')}  " + (", ".join(done) or "nobody"),
                f"-# Skipped: {', '.join(skipped)} (owner, you, bots, no powerful roles, or above my role)" if skipped else ""],
                inter.user, ui.RED), ephemeral=True)

        async def revert_pick(self, inter):
            if not can_strong(inter.user, inter.guild):
                return await self.need_strong(inter)
            await inter.response.defer()
            names = []
            for uid in inter.data.get("values", []):
                try:
                    back = await revert_member(inter.guild, int(uid), inter.user)
                except (discord.Forbidden, discord.HTTPException):
                    back = None
                names.append(f"<@{uid}>" + (f" `{len(back)}`" if back else " (not here)"))
            await self.refresh()
            await inter.followup.send(embed=ui.done_card("cz_unlock", "🔺", "Roles Given Back", [
                f"{ui.icon('cz_ok', '✅')}  " + ", ".join(names)], inter.user, ui.GREEN), ephemeral=True)

        async def clone_click(self, inter):
            src = inter.guild
            if inter.user.id != src.owner_id:
                return await inter.response.send_message(embed=ui.error_card(
                    "Only the server owner can copy this server."), ephemeral=True)
            targets = [g for g in bot.guilds if g.id != src.id and g.owner_id == inter.user.id]
            if not targets:
                return await inter.response.send_message(embed=ui.error_card(
                    "You need to own another server that I'm in. Add me there first."), ephemeral=True)
            pick = discord.ui.Select(placeholder="Copy into which server?", options=[
                discord.SelectOption(label=g.name[:100], value=str(g.id), description=f"{g.member_count} members")
                for g in targets[:25]])

            async def chosen(i):
                target = bot.get_guild(int(pick.values[0]))
                if target is None or target.owner_id != i.user.id:
                    return await i.response.edit_message(embed=ui.error_card("I can't use that server."), view=None)
                me = target.me
                if not (me.guild_permissions.manage_roles and me.guild_permissions.manage_channels):
                    return await i.response.edit_message(embed=ui.error_card(
                        f"I need Manage Roles and Manage Channels in {target.name}."), view=None)

                async def run(j):
                    await j.response.edit_message(embed=ui.done_card("cz_copy", "📋", "Copying…", [
                        "-# " + ui.tiny("saving a fresh backup first")], j.user), view=None)
                    await asyncio.to_thread(make_backup, src, await backup_extras(src))

                    async def progress(r, c_):
                        try:
                            await j.edit_original_response(embed=ui.done_card("cz_copy", "📋", "Copying…", [
                                f"{ui.icon('cz_name', '🏷️')}  Roles  `{r}`  ·  {ui.icon('cz_hash', '#️⃣')}  Channels  `{c_}`"], j.user))
                        except discord.HTTPException:
                            pass
                    roles_made, chans_made, failed, _ = await restore_missing(target, j.user, progress, source_id=src.id)
                    await j.edit_original_response(embed=ui.done_card("cz_ok", "✅", "Server Copied", [
                        f"{ui.icon('cz_server', '🖥️')}  **{src.name}**  →  **{target.name}**",
                        f"{ui.icon('cz_name', '🏷️')}  Roles made  ┃  `{roles_made}`",
                        f"{ui.icon('cz_hash', '#️⃣')}  Channels made  ┃  `{chans_made}`",
                        *([f"{ui.icon('cz_warn', '⚠️')}  Couldn't make  ┃  {', '.join(failed[:8])}"] if failed else []),
                        "-# Messages, members and bans are not copied"], j.user, ui.GREEN))
                await i.response.edit_message(embed=discord.Embed(description=
                    f"{ui.icon('cz_copy', '📋')}  **{ui.fancy('Copy this server?')}**\n\n"
                    f"{ui.icon('cz_server', '🖥️')}  **{src.name}**  →  **{target.name}**\n"
                    "Every role, category, channel (with permissions) and emoji is made in the other server.\n"
                    "-# Nothing there is deleted  ·  messages and members are not copied  ·  takes a few minutes",
                    color=ui.BLUE), view=ConfirmTool(self, run, "Yes, copy"))
            pick.callback = chosen
            v = discord.ui.View(timeout=120)
            v.add_item(pick)
            await inter.response.send_message(embed=discord.Embed(description=
                f"{ui.icon('cz_copy', '📋')}  **{ui.fancy('Copy to another server')}**\n"
                "-# Only servers you own and I'm in are listed", color=ui.BLUE), view=v, ephemeral=True)

        async def restore_bans(self, inter):
            if not can_strong(inter.user, inter.guild):
                return await self.need_strong(inter)
            path, data = latest_backup(inter.guild.id)
            saved = (data or {}).get("bans", [])
            if not saved:
                return await inter.response.send_message(embed=ui.error_card(
                    "The newest backup has no ban list. Press **Backup now** first."), ephemeral=True)
            await inter.response.defer(ephemeral=True)
            now = set()
            try:
                async for entry in inter.guild.bans(limit=2000):
                    now.add(entry.user.id)
            except (discord.Forbidden, discord.HTTPException):
                return await inter.followup.send(embed=ui.error_card("I need Ban Members for this."), ephemeral=True)
            missing = [b for b in saved if b["id"] not in now and b["id"] != inter.guild.owner_id]
            if not missing:
                return await inter.followup.send(embed=ui.done_card("cz_ok", "✅", "Ban List Complete", [
                    "-# Everyone in the backup is still banned"], inter.user, ui.GREEN), ephemeral=True)

            async def run(i):
                await i.response.edit_message(embed=ui.done_card("cz_gavel", "🔨", "Banning Again", [
                    f"-# {len(missing)} accounts"], i.user), view=None)
                done = 0
                for b in missing:
                    try:
                        await i.guild.ban(discord.Object(id=b["id"]), reason=f"CHILL ZONE Restore bans by {i.user}: "
                                          f"{b.get('reason') or 'from backup'}"[:500], delete_message_seconds=0)
                        done += 1
                    except (discord.Forbidden, discord.HTTPException):
                        pass
                    await asyncio.sleep(0.5)
                await alert(i.guild, "♻️ BANS RESTORED", f"By {i.user.mention}\nBanned again: {done}/{len(missing)}",
                            discord.Color.green())
                await i.edit_original_response(embed=ui.done_card("cz_gavel", "🔨", "Bans Restored", [
                    f"{ui.icon('cz_ok', '✅')}  `{done}` / `{len(missing)}`"], i.user, ui.GREEN))
            names = ", ".join(b.get("name", str(b["id"])) for b in missing[:8])
            await inter.followup.send(embed=discord.Embed(description=
                f"{ui.icon('cz_gavel', '🔨')}  **{ui.fancy('Ban them again?')}**\n\n"
                f"`{len(missing)}` accounts from the backup are not banned now\n-# {names[:300]}\n"
                "-# Use this after a mass-unban attack. Someone you unbanned on purpose would be banned again.",
                color=ui.RED), view=ConfirmTool(self, run, "Yes, ban again"), ephemeral=True)

        # ---------- shared
        async def interaction_check(self, inter):
            if security_lock(inter.guild, inter.user):
                await inter.response.send_message(embed=ui.error_card(
                    "Admin Guard is on: only the server owner and whitelisted members can change security."), ephemeral=True)
                return False
            if can_manage(inter.user, inter.guild) and pw_needed(inter.guild, inter.user):
                await inter.response.send_modal(PasswordModal())
                return False
            if can_manage(inter.user, inter.guild):
                return True
            await inter.response.send_message(embed=ui.error_card("You need Manage Server to use the Security Center."),
                                              ephemeral=True)
            return False

        async def need_strong(self, inter):
            await inter.response.send_message(embed=ui.error_card(
                "Only the server owner or an Administrator can change this."), ephemeral=True)

        async def redraw(self, inter):
            self.build()
            await inter.response.edit_message(view=self, allowed_mentions=NO_PINGS)

        async def refresh(self):
            if self.message is None:
                return
            self.build()
            try:
                await self.message.edit(view=self, allowed_mentions=NO_PINGS)
            except discord.HTTPException:
                pass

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

        # ---------- navigation
        def opener(self, page):
            async def callback(inter):
                self.page = page
                await self.redraw(inter)
            return callback

        async def go_home(self, inter):
            self.page = ("admin" if self.page == "strict" else
                         "tools" if self.page in ("verify", "recovery", "names", "strip")
                         else "settings" if self.page == "tools" else "home")
            await self.redraw(inter)

        async def reload(self, inter):
            await self.redraw(inter)

        # ---------- actions
        def flip(self, key, name, strong=False):
            async def callback(inter):
                if strong and not can_strong(inter.user, inter.guild):
                    return await self.need_strong(inter)
                c = C(inter.guild)
                c[key] = not c.get(key, True)
                save()
                await self.redraw(inter)
                on = c[key]
                await inter.followup.send(embed=ui.done_card(
                    "cz_on" if on else "cz_off", "🟢" if on else "🔴", f"{name} {'Enabled' if on else 'Disabled'}",
                    ["-# " + ui.tiny("now protecting ") + inter.guild.name if on else "-# " + ui.tiny("turned off for ") + inter.guild.name],
                    inter.user, ui.GREEN if on else ui.RED), ephemeral=True)
            return callback

        async def nuke_limits(self, inter):
            if not can_strong(inter.user, inter.guild):
                return await self.need_strong(inter)
            c = C(inter.guild); t = c["thresholds"]

            def apply(c, v):
                t = c["thresholds"]
                t["Channel/Role Deletion"], t["Mass Bans"], t["Mass Kicks"] = v["del"], v["ban"], v["kick"]
                t["Dangerous Permission Changes"], c["window_seconds"] = v["perm"], v["window"]
                return [f"{ui.icon('cz_ok', '✅')}  `{v['del']}` deletes · `{v['ban']}` bans · `{v['kick']}` kicks · "
                        f"`{v['perm']}` admin grabs in `{v['window']}s`"]
            await inter.response.send_modal(NumbersModal(self, "Anti-Nuke Limits", [
                ("del", "Channel / role deletes", "Deletes by one member before it counts as an attack",
                 t["Channel/Role Deletion"], 1, 50),
                ("ban", "Bans", "Bans by one member before it counts", t["Mass Bans"], 1, 50),
                ("kick", "Kicks", "Kicks by one member before it counts", t["Mass Kicks"], 1, 50),
                ("perm", "Admin grabs", "Times one member hands out admin powers", t["Dangerous Permission Changes"], 1, 20),
                ("window", "Time window (seconds)", "All of the above are counted inside this time", c["window_seconds"], 3, 300),
            ], apply, "Nuke Limits Updated"))

        async def raid_limits(self, inter):
            c = C(inter.guild)

            def apply(c, v):
                c["thresholds"]["Suspicious Joins"], c["raid_window_seconds"] = v["joins"], v["secs"]
                c["raid_new_account_days"] = v["days"]
                return [f"{ui.icon('cz_ok', '✅')}  Raid  ┃  `{v['joins']} joins in {v['secs']}s`",
                        f"{ui.icon('cz_people', '👥')}  New accounts  ┃  " +
                        (f"`younger than {v['days']} days`" if v["days"] else "`Off`")]
            await inter.response.send_modal(NumbersModal(self, "Anti-Raid Limits", [
                ("joins", "Joins", "How many joins count as a raid", c["thresholds"]["Suspicious Joins"], 3, 100),
                ("secs", "Time window (seconds)", "...inside this many seconds", c["raid_window_seconds"], 5, 600),
                ("days", "Minimum account age (days)", "Younger accounts get the new-account action  •  0 = off",
                 c.get("raid_new_account_days", 0), 0, 365),
            ], apply, "Raid Limits Updated"))

        async def spam_limits(self, inter):
            c = C(inter.guild)

            def apply(c, v):
                c["thresholds"]["Spam"], c["spam_mentions"] = v["rep"], v["men"]
                c["spam_flood"], c["spam_files"], c["spam_emojis"] = v["flood"], v["files"], v["emo"]
                show = lambda n, text: text if n else "off"
                return [rows([
                    ("cz_copy", "🔁", "Same message", f"{v['rep']} times"),
                    ("cz_mention", "📣", "Mentions", v["men"]),
                    ("cz_spam", "🌊", "Message flood", show(v["flood"], f"{v['flood']} in 5s")),
                    ("cz_clip", "📎", "Attachments", show(v["files"], f"{v['files']} in 10s")),
                    ("cz_smile", "😀", "Emojis", show(v["emo"], v["emo"])),
                ])]
            await inter.response.send_modal(NumbersModal(self, "Anti-Spam Limits", [
                ("rep", "Same message repeats", "The same text this many times within 8 seconds",
                 c["thresholds"].get("Spam", 5), 2, 20),
                ("men", "Mentions in one message", "This many @mentions in one message",
                 c.get("spam_mentions", 8), 2, 50),
                ("flood", "Message flood", "Messages from one member within 5 seconds  •  0 = off",
                 c.get("spam_flood", 8), 0, 30),
                ("files", "Attachment spam", "Files from one member within 10 seconds  •  0 = off",
                 c.get("spam_files", 5), 0, 30),
                ("emo", "Emoji spam", "Emojis in one message  •  0 = off", c.get("spam_emojis", 15), 0, 100),
            ], apply, "Spam Limits Updated"))

        async def blacklist(self, inter):
            await inter.response.send_modal(BlacklistModal(self))

        async def lockdown_click(self, inter):
            if inter.guild.id in lockdowns:
                await inter.response.defer()
                restored = await end_lockdown(inter.guild, inter.user)
                await self.refresh()
                return await inter.followup.send(embed=ui.done_card("cz_lock", "🔓", "Lockdown Ended", [
                    f"{ui.icon('cz_ok', '✅')}  Restored  `{restored or 0}`  text channels"], inter.user, ui.GREEN),
                    ephemeral=True)
            await inter.response.send_message(embed=discord.Embed(description=
                f"{ui.icon('cz_warn', '⚠️')}  **{ui.fancy('Lock every text channel?')}**\n"
                "-# Members won't be able to type anywhere until you end it.", color=ui.RED),
                view=ConfirmLockdown(self), ephemeral=True)

        async def set_users(self, inter):
            if not can_strong(inter.user, inter.guild):
                return await self.need_strong(inter)
            c = C(inter.guild)
            c["trusted_ids"] = [int(v) for v in inter.data.get("values", [])]
            save()
            await self.redraw(inter)
            await inter.followup.send(embed=ui.done_card("cz_list", "✅", "Whitelist Updated",
                                                         [f"{ui.icon('cz_user', '👤')}  `{len(c['trusted_ids'])}` trusted members"],
                                                         inter.user), ephemeral=True)

        async def set_roles(self, inter):
            if not can_strong(inter.user, inter.guild):
                return await self.need_strong(inter)
            c = C(inter.guild)
            c["trusted_role_ids"] = [int(v) for v in inter.data.get("values", [])]
            save()
            await self.redraw(inter)
            await inter.followup.send(embed=ui.done_card("cz_list", "✅", "Whitelist Updated",
                                                         [f"{ui.icon('cz_list', '✅')}  `{len(c['trusted_role_ids'])}` trusted roles"],
                                                         inter.user), ephemeral=True)

        async def clear_whitelist(self, inter):
            if not can_strong(inter.user, inter.guild):
                return await self.need_strong(inter)
            c = C(inter.guild)
            c["trusted_ids"], c["trusted_role_ids"] = [], []
            save()
            await self.redraw(inter)
            await inter.followup.send(embed=ui.done_card("cz_reset", "🔄", "Whitelist Cleared",
                                                         ["-# Only the server owner is trusted now"], inter.user),
                                      ephemeral=True)

        def can_guard(self, inter):
            g = inter.guild
            return inter.user.id == g.owner_id or trusted(g, inter.user)

        async def need_guard(self, inter):
            await inter.response.send_message(embed=ui.error_card(
                "Only the server owner or a whitelisted member can change Admin Guard."), ephemeral=True)

        async def guard_master(self, inter):
            if not self.can_guard(inter):
                return await inter.response.send_message(embed=ui.error_card(
                    "Only the server owner or a whitelisted member can change Admin Guard. "
                    "Ask the owner to add you to the Whitelist first."), ephemeral=True)
            await self.flip("admin_guard", "Admin Guard")(inter)

        def guard_flip(self, key, name):
            async def callback(inter):
                if not self.can_guard(inter):
                    return await self.need_guard(inter)
                await self.flip(key, name)(inter)
            return callback

        async def admin_punish(self, inter):
            if not self.can_guard(inter):
                return await self.need_guard(inter)
            value = inter.data.get("values", ["quarantine"])[0]
            own = C(inter.guild).setdefault("nuke_punish", {})
            own["voice"] = own["edits"] = value
            save()
            await self.redraw(inter)
            await inter.followup.send(embed=ui.done_card("cz_gavel", "🔨", "Admin Guard Punishment Set", [
                f"{ui.icon('cz_ok', '✅')}  Now  ┃  `{label_of(DETECTOR_PUNISH, value)}`"], inter.user), ephemeral=True)

        async def admin_limits(self, inter):
            if not self.can_guard(inter):
                return await self.need_guard(inter)
            c = C(inter.guild); t = c["thresholds"]

            def apply(c, v):
                c["thresholds"]["Voice Moves"], c["thresholds"]["Admin Edits"] = v["vc"], v["edit"]
                return [rows([("cz_headset", "🎧", "Voice moves", v["vc"]), ("cz_pencil", "✏️", "Edits", v["edit"])])]
            await inter.response.send_modal(NumbersModal(self, "Admin Guard Limits", [
                ("vc", "Voice moves / disconnects", "By one admin inside the time window", t.get("Voice Moves", 5), 1, 50),
                ("edit", "Undone channel / role edits", "By one admin inside the time window", t.get("Admin Edits", 3), 1, 50),
            ], apply, "Admin Guard Limits Updated"))

        async def detector_punish(self, inter):
            if not can_strong(inter.user, inter.guild):
                return await self.need_strong(inter)
            await inter.response.send_modal(DetectorPunishModal(self, inter.guild))

        async def set_watch(self, inter):
            if not can_strong(inter.user, inter.guild):
                return await self.need_strong(inter)
            c = C(inter.guild)
            chosen = set(inter.data.get("values", []))
            c["nuke_watch"] = {k: k in chosen for k, *_ in NUKE_WATCH}
            save()
            await self.redraw(inter)
            await inter.followup.send(embed=ui.done_card("cz_list", "✅", "Anti-Nuke Watch List Updated", [
                f"{ui.icon('cz_ok', '✅')}  `{len(chosen)}` of `{len(NUKE_WATCH)}` detectors on"], inter.user), ephemeral=True)

        async def set_level(self, inter):
            value = inter.data.get("values", ["custom"])[0]
            if value not in RAID_LEVELS:
                return await self.redraw(inter)
            c = C(inter.guild)
            joins, secs, days, action, newacc = RAID_LEVELS[value]
            c["thresholds"]["Suspicious Joins"], c["raid_window_seconds"] = joins, secs
            c.update(raid_new_account_days=days, raid_action=action, raid_new_account_action=newacc, anti_raid=True)
            save()
            await self.redraw(inter)
            await inter.followup.send(embed=ui.done_card("cz_raid", "🚨", f"Raid Level: {value.title()}", [
                f"{ui.icon('cz_gauge', '📊')}  `{joins} joins in {secs}s`  →  `{label_of(RAID_PUNISH, action)}`",
                f"{ui.icon('cz_people', '👥')}  New accounts  ┃  " +
                (f"`under {days} days → {label_of(NEWACC_PUNISH, newacc)}`" if days else "`Off`")], inter.user), ephemeral=True)

        async def panic_click(self, inter):
            if not can_strong(inter.user, inter.guild):
                return await self.need_strong(inter)
            if C(inter.guild).get("panic"):
                await inter.response.defer()
                restored = await panic_off(inter.guild, inter.user)
                await self.refresh()
                return await inter.followup.send(embed=ui.done_card("cz_ok", "✅", "Panic Mode Off", [
                    f"{ui.icon('cz_unlock', '🔓')}  Channels restored  ┃  `{restored or 0}`",
                    f"{ui.icon('cz_invite', '📨')}  Invites  ┃  `back on`",
                    "-# Raid settings went back to what they were before"], inter.user, ui.GREEN), ephemeral=True)
            await inter.response.send_message(embed=discord.Embed(description=
                f"{ui.icon('cz_panic', '🚨')}  **{ui.fancy('Start Panic Mode?')}**\n\n"
                f"{ui.icon('cz_lock', '🔒')}  Every text channel gets locked\n"
                f"{ui.icon('cz_invite', '📨')}  Invite links are paused\n"
                f"{ui.icon('cz_people', '👥')}  Accounts under 7 days old are kicked when they join\n"
                f"{ui.icon('cz_gavel', '🔨')}  Raid waves are banned\n"
                "-# Tap Calm down on the panel to undo all of it", color=ui.RED),
                view=ConfirmPanic(self), ephemeral=True)

        async def set_log(self, inter):
            c = C(inter.guild)
            values = inter.data.get("values", [])
            c["log_channel_id"] = int(values[0]) if values else None
            save()
            await self.redraw(inter)
            text = f"<#{c['log_channel_id']}>" if c["log_channel_id"] else "`Not set`"
            await inter.followup.send(embed=ui.done_card("cz_hash", "#️⃣", "Log Channel Set",
                                                         [f"{ui.icon('cz_ok', '✅')}  Alerts go to  ┃  {text}"],
                                                         inter.user), ephemeral=True)

    # ================= /whitelist : one member, tick what they are trusted for =================
    WL_PARTS = [   # key, label, subtitle, neon emoji, fallback
        ("full", "Full trust", "Never punished by any security  ·  can give roles and edit freely", "cz_crown", "⭐"),
        ("nuke", "Anti-Nuke", "Mass deletes, bans, kicks, admin grabs aren't counted", "cz_nuke", "💣"),
        ("raid", "Anti-Raid", "Never counted as a raid join", "cz_raid", "🚨"),
        ("spam", "Anti-Spam", "Security's spam checks skip them", "cz_spam", "💬"),
        ("bot", "Anti-Bot", "Bots they add are allowed", "cz_robot", "🤖"),
        ("automod", "AutoMod", "AutoMod filters ignore their messages", "cz_shield", "🛡️"),
    ]

    def automod_cfg(guild):
        get = getattr(bot, "_cz_mod_cfg", None)
        return get(guild.id)["automod"] if get else None

    def wl_lists(guild):
        """key -> the list of user ids for that tick (created when missing)."""
        c = C(guild)
        skip = c.setdefault("skip", {})
        lists = {"full": c["trusted_ids"], "raid": c.setdefault("raid_whitelist", []),
                 "nuke": skip.setdefault("nuke", []), "spam": skip.setdefault("spam", []),
                 "bot": skip.setdefault("bot", [])}
        am = automod_cfg(guild)
        if am is not None:
            lists["automod"] = am.setdefault("whitelist_users", [])
        return lists

    def wl_ticks(guild, uid):
        return {k for k, ids in wl_lists(guild).items() if uid in ids}

    def wl_icons(keys):
        return " ".join(ui.icon(e, f) for k, _, _, e, f in WL_PARTS if k in keys)

    async def wl_save(guild):
        save()
        saver = getattr(bot, "_cz_mod_save", None)
        if saver:
            await saver(guild.id)

    class WhitelistIdModal(discord.ui.Modal):
        def __init__(self, panel):
            super().__init__(title="Whitelist by user ID", timeout=600)
            self.panel = panel
            self.box = discord.ui.TextInput(max_length=25, placeholder="123456789012345678")
            self.add_item(discord.ui.Label(text="User ID", description="Right-click them → Copy User ID  ·  "
                                           "works even if they aren't in the server", component=self.box))

        async def on_submit(self, inter):
            found = re.search(r"\d{15,21}", self.box.value or "")
            if not found:
                return await inter.response.send_message(embed=ui.error_card(
                    "That isn't a user ID. Right-click the member → Copy User ID."), ephemeral=True)
            self.panel.target = int(found.group())
            await self.panel.redraw(inter)

    class WhitelistHub(discord.ui.LayoutView):
        def __init__(self, guild, owner_id):
            super().__init__(timeout=900)
            self.guild, self.owner_id, self.target, self.message = guild, owner_id, None, None
            self.build()

        def build(self):
            self.clear_items()
            g = self.guild
            lists = wl_lists(g)
            box = discord.ui.Container(accent_colour=ui.BLUE)
            box.add_item(T(f"## {ui.icon('cz_list', '✅')}  {ui.fancy('WHITELIST')}\n"
                           f"-# {ui.tiny('one member, tick what they are trusted for')}"))
            box.add_item(gap(True))

            pick = discord.ui.UserSelect(placeholder="👤 Pick a member to whitelist…", min_values=1, max_values=1)
            pick.callback = self.picked
            box.add_item(discord.ui.Section(T(item("cz_user", "👤", "Member",
                f"<@{self.target}>\n-# ID {self.target}" if self.target else "Pick from the menu, or use an ID")),
                accessory=make_button("Enter ID", discord.ButtonStyle.secondary, self.by_id,
                                      ui.emoji("cz_pencil", "✏️"))))
            box.add_item(discord.ui.ActionRow(pick))

            if self.target:
                ticks = wl_ticks(g, self.target)
                parts = [p for p in WL_PARTS if p[0] in lists]
                box.add_item(space())
                box.add_item(T(item("cz_ok", "✅", f"Trusted for  ·  {len(ticks)}/{len(parts)}",
                                    "  ".join(f"{ui.icon(e, f)} {label}" for k, label, _, e, f in parts if k in ticks)
                                    if ticks else "Nothing yet  ·  tick below")))
                menu_ = discord.ui.Select(placeholder="Tick what they are trusted for…", min_values=0,
                                          max_values=len(parts), options=[
                    discord.SelectOption(label=label, value=key, description=sub_[:100],
                                         emoji=ui.emoji(e, f), default=key in ticks)
                    for key, label, sub_, e, f in parts])
                menu_.callback = self.ticked
                box.add_item(discord.ui.ActionRow(menu_))
                box.add_item(discord.ui.ActionRow(
                    make_button("Tick all", discord.ButtonStyle.success, self.tick_all, ui.emoji("cz_ok", "✅")),
                    make_button("Remove from all", discord.ButtonStyle.danger, self.untick_all,
                                ui.emoji("cz_trash", "🗑️"))))

            box.add_item(gap(True))
            everyone = []
            for ids in lists.values():
                for uid in ids:
                    if uid not in everyone:
                        everyone.append(uid)
            lines = [f"{ui.icon('cz_user', '👤')}  <@{uid}>  ›  {wl_icons(wl_ticks(g, uid))}" for uid in everyone[:15]]
            more = f"\n-# …and {len(everyone) - 15} more" if len(everyone) > 15 else ""
            box.add_item(T(item("cz_list", "📋", f"On the whitelist  ·  {len(everyone)}",
                                "\n".join(lines) + more if lines else "-# Nobody yet  ·  the server owner is always trusted")))
            if everyone:
                edit = discord.ui.Select(placeholder="✏️ Edit someone on the list…", options=[
                    discord.SelectOption(label=(g.get_member(uid).display_name if g.get_member(uid) else str(uid))[:100],
                                         value=str(uid), description=f"ID {uid}")
                    for uid in everyone[:25]])
                edit.callback = self.edit_one
                box.add_item(discord.ui.ActionRow(edit))
            box.add_item(T("-# " + "  ·  ".join(f"{ui.icon(e, f)} {label}" for _, label, _, e, f in WL_PARTS)))
            self.add_item(box)
            return self

        async def interaction_check(self, inter):
            if security_lock(inter.guild, inter.user):
                await inter.response.send_message(embed=ui.error_card(
                    "Admin Guard is on: only the server owner and whitelisted members can change the whitelist."),
                    ephemeral=True)
                return False
            if can_strong(inter.user, inter.guild) and pw_needed(inter.guild, inter.user):
                await inter.response.send_modal(PasswordModal())
                return False
            if can_strong(inter.user, inter.guild):
                return True
            await inter.response.send_message(embed=ui.error_card(
                "Only the server owner or an Administrator can change the whitelist."), ephemeral=True)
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

        async def picked(self, inter):
            values = inter.data.get("values", [])
            if values:
                self.target = int(values[0])
            await self.redraw(inter)

        async def edit_one(self, inter):
            self.target = int(inter.data.get("values", ["0"])[0]) or None
            await self.redraw(inter)

        async def by_id(self, inter):
            await inter.response.send_modal(WhitelistIdModal(self))

        async def apply(self, inter, chosen):
            g, uid = inter.guild, self.target
            if uid == g.owner_id:
                return await inter.response.send_message(embed=ui.error_card(
                    "The server owner is always trusted already."), ephemeral=True)
            if bot.user and uid == bot.user.id:
                return await inter.response.send_message(embed=ui.error_card("That's me. I'm always trusted."),
                                                         ephemeral=True)
            if uid in C(g).get("raid_blacklist", []) and chosen:
                C(g)["raid_blacklist"].remove(uid)          # can't be on both lists
            before = wl_ticks(g, uid)
            for key, ids in wl_lists(g).items():
                if key in chosen and uid not in ids:
                    ids.append(uid)
                elif key not in chosen and uid in ids:
                    ids.remove(uid)
            await wl_save(g)
            await self.redraw(inter)
            added, removed = chosen - before, before - chosen
            lines = [f"{ui.icon('cz_user', '👤')}  <@{uid}>"]
            if added:
                lines.append(f"{ui.icon('cz_ok', '✅')}  Trusted for  ›  {wl_icons(added)}")
            if removed:
                lines.append(f"{ui.icon('cz_error', '❌')}  Not anymore  ›  {wl_icons(removed)}")
            if not added and not removed:
                lines.append("-# Nothing changed")
            await inter.followup.send(embed=ui.done_card("cz_list", "✅", "Whitelist Updated", lines, inter.user),
                                      ephemeral=True)

        async def ticked(self, inter):
            await self.apply(inter, set(inter.data.get("values", [])))

        async def tick_all(self, inter):
            await self.apply(inter, set(wl_lists(inter.guild)))

        async def untick_all(self, inter):
            await self.apply(inter, set())
    # ---------------- member blacklist (same feel as the whitelist)
    BL_PARTS = [   # key, label, what happens, neon emoji, fallback
        ("join", "Ban on join", "Banned the moment they join (or now, if they're here)", "cz_gavel", "🔨"),
        ("chat", "Chat", "Every message they send is deleted", "cz_spam", "💬"),
        ("voice", "Voice", "Disconnected whenever they join a voice channel", "cz_speakerx", "🔇"),
        ("commands", "Bot commands", "Can't use any of my commands", "cz_robot", "🤖"),
    ]

    def bl_store(guild):
        return C(guild).setdefault("member_blacklist", {})

    def bl_ticks(guild, uid):
        t = set(bl_store(guild).get(str(uid), []))
        if uid in C(guild).get("raid_blacklist", []):
            t.add("join")
        return t

    def bl_icons(keys):
        return " ".join(ui.icon(e, f) for k, _, _, e, f in BL_PARTS if k in keys)

    def bl_everyone(guild):
        ids = [int(u) for u, t in bl_store(guild).items() if t]
        for u in C(guild).get("raid_blacklist", []):
            if u not in ids:
                ids.append(u)
        return ids

    def bl_has(guild, uid, part):
        return guild is not None and part in bl_ticks(guild, uid)

    bot._cz_blacklisted = bl_has

    class BlacklistIdModal(WhitelistIdModal):
        def __init__(self, panel):
            super().__init__(panel)
            self.title = "Blacklist by user ID"

    class BlacklistHub(discord.ui.LayoutView):
        def __init__(self, guild, owner_id):
            super().__init__(timeout=900)
            self.guild, self.owner_id, self.target, self.message = guild, owner_id, None, None
            self.build()

        def build(self):
            self.clear_items()
            g = self.guild
            box = discord.ui.Container(accent_colour=ui.RED)
            box.add_item(T(f"## {ui.icon('cz_block', '⛔')}  {ui.fancy('BLACKLIST')}\n"
                           f"-# {ui.tiny('one member, tick what they are blocked from')}"))
            box.add_item(gap(True))
            pick = discord.ui.UserSelect(placeholder="👤 Pick a member to blacklist…", min_values=1, max_values=1)
            pick.callback = self.picked
            box.add_item(discord.ui.Section(T(item("cz_user", "👤", "Member",
                f"<@{self.target}>\n-# ID {self.target}" if self.target else "Pick from the menu, or use an ID")),
                accessory=make_button("Enter ID", discord.ButtonStyle.secondary, self.by_id, ui.emoji("cz_pencil", "✏️"))))
            box.add_item(discord.ui.ActionRow(pick))
            if self.target:
                ticks = bl_ticks(g, self.target)
                box.add_item(space())
                box.add_item(T(item("cz_block", "⛔", f"Blocked from  ·  {len(ticks)}/{len(BL_PARTS)}",
                                    "  ".join(f"{ui.icon(e, f)} {label}" for k, label, _, e, f in BL_PARTS if k in ticks)
                                    if ticks else "Nothing yet  ·  tick below")))
                menu_ = discord.ui.Select(placeholder="Tick what they are blocked from…", min_values=0,
                                          max_values=len(BL_PARTS), options=[
                    discord.SelectOption(label=label, value=key, description=sub_[:100], emoji=ui.emoji(e, f),
                                         default=key in ticks) for key, label, sub_, e, f in BL_PARTS])
                menu_.callback = self.ticked
                box.add_item(discord.ui.ActionRow(menu_))
                box.add_item(discord.ui.ActionRow(
                    make_button("Block all", discord.ButtonStyle.danger, self.tick_all, ui.emoji("cz_block", "⛔")),
                    make_button("Remove from all", discord.ButtonStyle.secondary, self.untick_all, ui.emoji("cz_trash", "🗑️"))))
            box.add_item(gap(True))
            everyone = bl_everyone(g)
            lines = [f"{ui.icon('cz_user', '👤')}  <@{uid}>  ›  {bl_icons(bl_ticks(g, uid))}" for uid in everyone[:15]]
            more = f"\n-# …and {len(everyone) - 15} more" if len(everyone) > 15 else ""
            box.add_item(T(item("cz_list", "📋", f"On the blacklist  ·  {len(everyone)}",
                                "\n".join(lines) + more if lines else "-# Nobody yet")))
            if everyone:
                edit = discord.ui.Select(placeholder="✏️ Edit someone on the list…", options=[
                    discord.SelectOption(label=(g.get_member(uid).display_name if g.get_member(uid) else str(uid))[:100],
                                         value=str(uid), description=f"ID {uid}") for uid in everyone[:25]])
                edit.callback = self.edit_one
                box.add_item(discord.ui.ActionRow(edit))
            box.add_item(gap(True))
            box.add_item(discord.ui.Section(T(item("cz_badword", "🤬", "Blocked words & websites",
                                                   "-# AutoMod deletes messages that contain them")),
                accessory=make_button("Open", discord.ButtonStyle.primary, self.words, ui.emoji("cz_link", "🔗"))))
            box.add_item(T("-# " + "  ·  ".join(f"{ui.icon(e, f)} {label}" for _, label, _, e, f in BL_PARTS)))
            self.add_item(box)
            return self

        async def interaction_check(self, inter):
            if security_lock(inter.guild, inter.user):
                await inter.response.send_message(embed=ui.error_card(
                    "Admin Guard is on: only the server owner and whitelisted members can change the blacklist."),
                    ephemeral=True)
                return False
            if can_strong(inter.user, inter.guild):
                return True
            await inter.response.send_message(embed=ui.error_card(
                "Only the server owner or an Administrator can change the blacklist."), ephemeral=True)
            return False

        async def redraw(self, inter):
            self.build()
            await inter.response.edit_message(view=self, allowed_mentions=NO_PINGS)

        async def picked(self, inter):
            values = inter.data.get("values", [])
            if values:
                self.target = int(values[0])
            await self.redraw(inter)

        async def edit_one(self, inter):
            self.target = int(inter.data.get("values", ["0"])[0]) or None
            await self.redraw(inter)

        async def by_id(self, inter):
            await inter.response.send_modal(BlacklistIdModal(self))

        async def words(self, inter):
            opener = getattr(bot, "_cz_open_word_blacklist", None)
            if opener is None:
                return await inter.response.send_message(embed=ui.error_card("AutoMod isn't loaded."), ephemeral=True)
            await opener(inter)

        async def apply(self, inter, chosen):
            g, uid = inter.guild, self.target
            if uid == g.owner_id or (bot.user and uid == bot.user.id):
                return await inter.response.send_message(embed=ui.error_card("You can't blacklist the owner or me."),
                                                         ephemeral=True)
            member = g.get_member(uid)
            if member is not None and member.top_role >= g.me.top_role:
                return await inter.response.send_message(embed=ui.error_card(
                    "Their role is above mine, so I can't block them. Move my role higher first."), ephemeral=True)
            before = bl_ticks(g, uid)
            raid = C(g).setdefault("raid_blacklist", [])
            if "join" in chosen and uid not in raid:
                raid.append(uid)
            elif "join" not in chosen and uid in raid:
                raid.remove(uid)
            rest = sorted(chosen - {"join"})
            if rest:
                bl_store(g)[str(uid)] = rest
            else:
                bl_store(g).pop(str(uid), None)
            if chosen:                                    # can't be trusted and blocked at once
                for ids in wl_lists(g).values():
                    if uid in ids:
                        ids.remove(uid)
            save()
            await self.redraw(inter)
            added, removed = chosen - before, before - chosen
            if "join" in added and member is not None:
                try:
                    await g.ban(member, reason=f"Blacklisted by {inter.user}", delete_message_seconds=0)
                except discord.HTTPException:
                    pass
            if "voice" in added and member is not None and member.voice:
                try:
                    await member.move_to(None, reason=f"Blacklisted from voice by {inter.user}")
                except discord.HTTPException:
                    pass
            lines = [f"{ui.icon('cz_user', '👤')}  <@{uid}>"]
            if added:
                lines.append(f"{ui.icon('cz_block', '⛔')}  Blocked from  ›  {bl_icons(added)}")
            if removed:
                lines.append(f"{ui.icon('cz_ok', '✅')}  Allowed again  ›  {bl_icons(removed)}")
            if not added and not removed:
                lines.append("-# Nothing changed")
            await inter.followup.send(embed=ui.done_card("cz_block", "⛔", "Blacklist Updated", lines, inter.user,
                                                         ui.RED), ephemeral=True)

        async def ticked(self, inter):
            await self.apply(inter, set(inter.data.get("values", [])))

        async def tick_all(self, inter):
            await self.apply(inter, {p[0] for p in BL_PARTS})

        async def untick_all(self, inter):
            await self.apply(inter, set())

    @bot.tree.command(name="blacklist", description="Block a member: ban on join, chat, voice, bot commands  ·  plus blocked words")
    @app_commands.describe(member="Open the panel with this member already picked")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    async def blacklist_hub(inter: discord.Interaction, member: Optional[discord.User] = None):
        if not can_strong(inter.user, inter.guild):
            return await inter.response.send_message(embed=ui.error_card(
                "Only the server owner or an Administrator can change the blacklist."), ephemeral=True)
        panel = BlacklistHub(inter.guild, inter.user.id)
        panel.target = member.id if member else None
        panel.build()
        await inter.response.send_message(view=panel, ephemeral=True, allowed_mentions=NO_PINGS)
        panel.message = await inter.original_response()

    @bot.listen("on_message")
    async def bl_chat(message):
        if message.guild is None or message.author.bot or message.author.id == message.guild.owner_id:
            return
        if bl_has(message.guild, message.author.id, "chat"):
            try:
                await message.delete()
            except discord.HTTPException:
                pass

    @bot.listen("on_voice_state_update")
    async def bl_voice(member, before, after):
        if after.channel is None or before.channel == after.channel or member.bot:
            return
        if bl_has(member.guild, member.id, "voice"):
            try:
                await member.move_to(None, reason="Blacklisted from voice")
            except discord.HTTPException:
                pass

    _prev_check = bot.tree.interaction_check

    async def bl_commands(inter):
        if inter.guild and inter.user.id != inter.guild.owner_id and bl_has(inter.guild, inter.user.id, "commands"):
            try:
                await inter.response.send_message(embed=ui.error_card("You are blocked from using my commands here."),
                                                  ephemeral=True)
            except discord.HTTPException:
                pass
            return False
        return await _prev_check(inter)
    bot.tree.interaction_check = bl_commands


    @bot.tree.command(name="whitelist", description="Whitelist a member: tick Anti-Nuke, Anti-Raid, Anti-Spam, Anti-Bot, AutoMod")
    @app_commands.describe(member="Open the panel with this member already picked")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    async def whitelist_hub(inter: discord.Interaction, member: Optional[discord.User] = None):
        if not can_strong(inter.user, inter.guild):
            return await inter.response.send_message(embed=ui.error_card(
                "Only the server owner or an Administrator can change the whitelist."), ephemeral=True)
        if security_lock(inter.guild, inter.user):
            return await inter.response.send_message(embed=ui.error_card(
                "Admin Guard is on: only the server owner and whitelisted members can change the whitelist."),
                ephemeral=True)
        panel = WhitelistHub(inter.guild, inter.user.id)
        panel.target = member.id if member else None
        panel.build()
        await inter.response.send_message(view=panel, ephemeral=True, allowed_mentions=NO_PINGS)
        panel.message = await inter.original_response()

    security_g = app_commands.Group(name="security", description="Security Center: anti-nuke, anti-raid, anti-spam, anti-bot",
                                    guild_only=True, default_permissions=discord.Permissions(manage_guild=True))

    @security_g.command(name="setup", description="Open the Security Center: anti-nuke, anti-raid, anti-spam, anti-bot")
    async def security_center(inter: discord.Interaction):
        if not can_manage(inter.user, inter.guild):
            return await inter.response.send_message(embed=ui.error_card("You need Manage Server to use this."),
                                                     ephemeral=True)
        if security_lock(inter.guild, inter.user):
            return await inter.response.send_message(embed=ui.error_card(
                "Admin Guard is on: only the server owner and whitelisted members can open the Security Center."),
                ephemeral=True)
        panel = SecurityPanel(inter.guild)
        sent = await inter.response.send_message(view=panel, allowed_mentions=NO_PINGS)
        panel.message = sent if isinstance(sent, discord.Message) else await inter.original_response()

    bot.tree.add_command(security_g)

    verification_g = app_commands.Group(name="verification", description="Member verification: button, math or picture captcha",
                                        guild_only=True, default_permissions=discord.Permissions(manage_guild=True))

    @verification_g.command(name="setup", description="Turn verification on/off and pick button, math or picture captcha")
    async def verification_setup(inter: discord.Interaction):
        if not can_manage(inter.user, inter.guild):
            return await inter.response.send_message(embed=ui.error_card("You need Manage Server to use this."),
                                                     ephemeral=True)
        if security_lock(inter.guild, inter.user):
            return await inter.response.send_message(embed=ui.error_card(
                "Admin Guard is on: only the server owner and whitelisted members can change verification."),
                ephemeral=True)
        panel = SecurityPanel(inter.guild)
        panel.page = "verify"
        panel.build()
        sent = await inter.response.send_message(view=panel, allowed_mentions=NO_PINGS)
        panel.message = sent if isinstance(sent, discord.Message) else await inter.original_response()

    bot.tree.add_command(verification_g)

    async def open_security_page(inter, page):
        """A security slash command used without options opens its page of the Security Center."""
        panel = SecurityPanel(inter.guild)
        panel.page = page
        panel.build()
        await inter.response.send_message(view=panel, ephemeral=True, allowed_mentions=NO_PINGS)
        panel.message = await inter.original_response()

    print("SECURITY COMMAND REGISTERED:", [
        cmd.name for cmd in bot.tree.get_commands()
    ])

    print("🛡️ CHILL ZONE Advanced Security loaded.")
    print("Commands: /security setup (panel) /whitelist | home: /lockdown /antiraid /antinuke /anti_spam /anti_bot "
          "/punishment /backup_server")