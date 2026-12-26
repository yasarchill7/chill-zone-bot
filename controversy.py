"""CHILL ZONE Controversy: a raid jail for every server.

You make your own controversy text channel and voice channel. /controversy picks them,
creates the Controversy role and hides every other channel from that role. Raiders,
new accounts (from Anti-Raid) and anyone you send there can only talk and join voice in
your controversy channels. Their old roles are kept and given back when they are released.
Settings live in controversy.json.
"""
import asyncio, json, os, time

import discord
from discord import app_commands

import cz_ui as ui

CFG_PATH = os.path.join(os.getcwd(), "controversy.json")
ROLE_NAME = "🔥 Controversy"
DEFAULTS = {"enabled": True, "role": None, "text": None, "voice": None, "jailed": {}}

JAIL_DENY = discord.PermissionOverwrite(view_channel=False)
TEXT_ALLOW = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True,
                                         add_reactions=True, attach_files=True, embed_links=True)
VOICE_ALLOW = discord.PermissionOverwrite(view_channel=True, connect=True, speak=True, stream=True,
                                          use_voice_activation=True, send_messages=True)


def setup_controversy(bot):
    if getattr(bot, "_cz_controversy_loaded", False):
        return
    bot._cz_controversy_loaded = True
    ui.bind(bot)

    store = {}
    try:
        with open(CFG_PATH, encoding="utf-8") as f:
            store = json.load(f)
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:
        print("Controversy config load:", exc)

    def C(guild_id):
        c = store.setdefault(str(guild_id), {})
        for k, v in DEFAULTS.items():
            c.setdefault(k, json.loads(json.dumps(v)))
        return c

    def save():
        tmp = CFG_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(store, f, indent=2)
        os.replace(tmp, CFG_PATH)

    NO_PINGS = discord.AllowedMentions.none()

    def T(text):
        return discord.ui.TextDisplay(text)

    def gap(big=False):
        return discord.ui.Separator(spacing=discord.SeparatorSpacing.large if big else discord.SeparatorSpacing.small)

    def space():
        return discord.ui.Separator(visible=False, spacing=discord.SeparatorSpacing.small)

    def make_button(label, style, callback, emoji=None, disabled=False):
        b = discord.ui.Button(label=label, style=style, emoji=emoji, disabled=disabled)
        b.callback = callback
        return b

    def head(name, sub):
        return f"**{name}**\n-# {sub}"

    def role_of(guild, c):
        return guild.get_role(c.get("role") or 0)

    def jail_channels(c):
        return {c.get("text"), c.get("voice")} - {None}

    def ready(guild, c):
        return bool(c.get("enabled") and role_of(guild, c) and jail_channels(c))

    # ---------- locks
    async def lock_channel(channel, role, c):
        """Hide one channel from the Controversy role (or open it, if it's a controversy channel)."""
        if channel.id == c.get("text"):
            want = TEXT_ALLOW
        elif channel.id == c.get("voice"):
            want = VOICE_ALLOW
        else:
            want = JAIL_DENY
        if channel.overwrites_for(role) == want:
            return False
        await channel.set_permissions(role, overwrite=want, reason="CHILL ZONE Controversy: raid jail")
        return True

    async def setup_locks(guild):
        """Make the role if needed and lock every channel. Returns (role, changed, failed)."""
        c = C(guild.id)
        role = role_of(guild, c)
        if role is None:
            role = await guild.create_role(name=ROLE_NAME, colour=discord.Colour.from_rgb(255, 110, 40),
                                           permissions=discord.Permissions.none(), hoist=True,
                                           reason="CHILL ZONE Controversy: raid jail role")
            c["role"] = role.id
            save()
        changed = failed = 0
        for channel in guild.channels:
            try:
                if await lock_channel(channel, role, c):
                    changed += 1
                    await asyncio.sleep(0.35)
            except (discord.Forbidden, discord.HTTPException):
                failed += 1
        return role, changed, failed

    def locked_count(guild, c):
        role = role_of(guild, c)
        if role is None:
            return 0
        return sum(1 for ch in guild.channels
                   if ch.overwrites_for(role).view_channel is not None)

    # ---------- jail / release
    async def jail(member, reason, by=None):
        """Send a member to Controversy. Returns True if it worked."""
        guild = member.guild
        c = C(guild.id)
        role = role_of(guild, c)
        if not ready(guild, c) or member.bot or member.id == guild.owner_id:
            return False
        me = guild.me
        keep = [r for r in member.roles if not r.is_default() and not r.managed and r != role
                and me and r < me.top_role]
        try:
            if keep:
                await member.remove_roles(*keep, reason=f"CHILL ZONE Controversy: {reason}")
            await member.add_roles(role, reason=f"CHILL ZONE Controversy: {reason}")
        except (discord.Forbidden, discord.HTTPException) as exc:
            print(f"Controversy jail failed for {member}: {exc}")
            return False
        old = c["jailed"].get(str(member.id), {})
        c["jailed"][str(member.id)] = {"since": old.get("since", time.time()), "reason": reason[:200],
                                      "roles": old.get("roles") or [r.id for r in keep],
                                      "by": getattr(by, "id", None), "name": str(member)}
        save()
        voice = guild.get_channel(c.get("voice") or 0)
        if member.voice and member.voice.channel and voice and member.voice.channel.id != voice.id:
            try:
                await member.move_to(voice, reason="CHILL ZONE Controversy")
            except (discord.Forbidden, discord.HTTPException):
                pass
        text = guild.get_channel(c.get("text") or 0)
        if text:
            try:
                await text.send(f"🔥 {member.mention} **welcome to Controversy.**\n"
                                f"-# {reason}  ·  wait here until a mod checks you",
                                allowed_mentions=discord.AllowedMentions(users=[member]))
            except (discord.Forbidden, discord.HTTPException):
                pass
        return True
    bot._cz_jail = jail

    async def release(guild, user_id, reason="Released"):
        """Take the role away and give the old roles back. Returns True if they were jailed."""
        c = C(guild.id)
        info = c["jailed"].pop(str(user_id), None)
        save()
        member = guild.get_member(user_id)
        if member is None:
            return info is not None
        role = role_of(guild, c)
        back = [r for r in (guild.get_role(i) for i in (info or {}).get("roles", [])) if r is not None]
        try:
            if role and role in member.roles:
                await member.remove_roles(role, reason=f"CHILL ZONE Controversy: {reason}")
            if back:
                await member.add_roles(*back, reason=f"CHILL ZONE Controversy: {reason} (roles given back)")
        except (discord.Forbidden, discord.HTTPException) as exc:
            print(f"Controversy release failed for {member}: {exc}")
        return info is not None

    # ---------- listeners
    @bot.listen("on_member_join")
    async def controversy_rejoin(member):
        c = C(member.guild.id)
        if str(member.id) in c["jailed"] and ready(member.guild, c):
            await jail(member, "Left and joined again while in Controversy")

    @bot.listen("on_guild_channel_create")
    async def controversy_new_channel(channel):
        c = C(channel.guild.id)
        role = role_of(channel.guild, c)
        if c.get("enabled") and role:
            try:
                await lock_channel(channel, role, c)
            except (discord.Forbidden, discord.HTTPException):
                pass

    @bot.listen("on_guild_role_delete")
    async def controversy_role_gone(role):
        c = C(role.guild.id)
        if c.get("role") == role.id:
            c["role"] = None
            save()

    # ---------- confirm for Ban all
    class ConfirmBan(discord.ui.View):
        def __init__(self, panel, ids):
            super().__init__(timeout=60)
            self.panel, self.ids = panel, ids

        @discord.ui.button(label="Yes, ban them all", style=discord.ButtonStyle.danger, emoji="🔨")
        async def yes(self, inter, button):
            await inter.response.edit_message(embed=ui.done_card("cz_gavel", "🔨", "Banning…",
                                              [f"-# {len(self.ids)} members"], inter.user, ui.RED), view=None)
            c, done = C(inter.guild.id), 0
            for uid in self.ids:
                try:
                    await inter.guild.ban(discord.Object(id=uid), reason=f"CHILL ZONE Controversy: banned by {inter.user}",
                                          delete_message_seconds=3600)
                    c["jailed"].pop(str(uid), None)
                    done += 1
                except (discord.Forbidden, discord.HTTPException):
                    pass
            save()
            await inter.edit_original_response(embed=ui.done_card("cz_gavel", "🔨", "Controversy Cleared", [
                f"{ui.icon('cz_ok', '✅')}  Banned `{done}` of `{len(self.ids)}`"], inter.user, ui.RED))
            await self.panel.refresh()

        @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
        async def no(self, inter, button):
            await inter.response.edit_message(embed=ui.done_card("cz_info", "ℹ️", "Cancelled", ["Nothing changed."],
                                                                 inter.user), view=None)

    # ---------- the panel
    class ControversyPanel(discord.ui.LayoutView):
        def __init__(self, guild):
            super().__init__(timeout=900)
            self.guild, self.message = guild, None
            self.build()

        def build(self):
            self.clear_items()
            g, c = self.guild, C(self.guild.id)
            role = role_of(g, c)
            box = discord.ui.Container(accent_colour=discord.Colour.from_rgb(255, 110, 40))
            on = c.get("enabled", True)
            box.add_item(discord.ui.Section(
                T(f"## 🔥  Controversy\n-# Raiders and troublemakers only see your controversy channels"),
                accessory=make_button("ON" if on else "OFF", discord.ButtonStyle.success if on else discord.ButtonStyle.secondary,
                                      self.toggle, ui.emoji("cz_on" if on else "cz_off", "🟢" if on else "🔴"))))
            box.add_item(gap(True))

            # channels
            box.add_item(T(head("Controversy channels", "Make them yourself, then pick them here")))
            for key, kinds, holder in (("text", [discord.ChannelType.text], "💬  Controversy text channel…"),
                                       ("voice", [discord.ChannelType.voice, discord.ChannelType.stage_voice],
                                        "🔊  Controversy voice channel…")):
                sel = discord.ui.ChannelSelect(placeholder=holder, channel_types=kinds, min_values=0, max_values=1,
                                               default_values=[discord.Object(id=c[key])] if c.get(key) else [])
                sel.callback = self.pick(key)
                box.add_item(discord.ui.ActionRow(sel))
            box.add_item(gap(True))

            # role + locks
            total = len(g.channels)
            locked = locked_count(g, c)
            state = (f"Role {role.mention}  ·  `{locked}/{total}` channels set" if role
                     else "No role yet  ·  press **Set up** to make it")
            box.add_item(discord.ui.Section(T(head("Role & locks", state)),
                accessory=make_button("Set up" if not role else "Re-lock", discord.ButtonStyle.primary,
                                      self.setup, ui.emoji("cz_lock", "🔒"))))
            box.add_item(T("-# New channels are locked by themselves. Anti-Raid can send raiders here: "
                           "pick **Send to Controversy** in /security setup → Anti-Raid."))
            box.add_item(gap(True))

            # send someone
            send = discord.ui.UserSelect(placeholder="Send members to Controversy…", min_values=1, max_values=10)
            send.callback = self.send_people
            box.add_item(T(head("Send someone", "Their roles are saved and given back when released")))
            box.add_item(discord.ui.ActionRow(send))
            box.add_item(gap(True))

            # who is inside
            jailed = c["jailed"]
            box.add_item(T(head(f"Inside now  ·  {len(jailed)}", "Newest first")))
            if jailed:
                newest = sorted(jailed.items(), key=lambda kv: -kv[1].get("since", 0))
                lines = [f"> <@{uid}>  ·  <t:{int(info.get('since', 0))}:R>  ·  -# {info.get('reason', '')[:60]}"
                         for uid, info in newest[:8]]
                if len(newest) > 8:
                    lines.append(f"-# …and {len(newest) - 8} more")
                box.add_item(T("\n".join(lines)))
                out = discord.ui.Select(placeholder="Release members…", min_values=1,
                                        max_values=min(25, len(newest)), options=[
                    discord.SelectOption(label=(info.get("name") or uid)[:100], value=uid,
                                         description=(info.get("reason") or "")[:100], emoji="🔓")
                    for uid, info in newest[:25]])
                out.callback = self.release_some
                box.add_item(discord.ui.ActionRow(out))
            else:
                box.add_item(T("-# Nobody is in Controversy. All quiet."))
            box.add_item(gap(True))
            box.add_item(discord.ui.ActionRow(
                make_button("Release all", discord.ButtonStyle.success, self.release_all, ui.emoji("cz_unlock", "🔓"),
                            disabled=not jailed),
                make_button("Ban all", discord.ButtonStyle.danger, self.ban_all, ui.emoji("cz_gavel", "🔨"),
                            disabled=not jailed),
                make_button("Refresh", discord.ButtonStyle.secondary, self.reload, ui.emoji("cz_reset", "🔄"))))
            if c.get("enabled") and not ready(g, c):
                box.add_item(T("⚠️  Pick both channels and press **Set up**, or nobody can be sent here."))
            self.add_item(box)

        # ---------- helpers
        async def interaction_check(self, inter):
            if ui.config_locked(inter):
                await inter.response.send_message(embed=ui.error_card(ui.LOCKED_TEXT), ephemeral=True)
                return False
            p = inter.user.guild_permissions
            if inter.user.id == inter.guild.owner_id or p.manage_guild or p.administrator:
                return True
            await inter.response.send_message(embed=ui.error_card("You need Manage Server to use this."), ephemeral=True)
            return False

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

        async def card(self, inter, e, f, title, lines, colour=None):
            await inter.followup.send(embed=ui.done_card(e, f, title, lines, inter.user, colour or ui.GREEN),
                                      ephemeral=True)

        # ---------- actions
        async def toggle(self, inter):
            c = C(inter.guild.id)
            c["enabled"] = not c.get("enabled", True)
            save()
            await self.redraw(inter)
            await self.card(inter, "cz_on" if c["enabled"] else "cz_off", "🟢", f"Controversy {'On' if c['enabled'] else 'Off'}",
                            ["-# Off: nobody new is sent there (people inside stay until released)"])

        def pick(self, key):
            async def callback(inter):
                values = inter.data.get("values", [])
                c = C(inter.guild.id)
                c[key] = int(values[0]) if values else None
                save()
                await self.redraw(inter)
                lines = [f"{ui.icon('cz_ok', '✅')}  <#{c[key]}>" if c[key] else "Removed"]
                if role_of(inter.guild, c) and c[key]:
                    ch = inter.guild.get_channel(c[key])
                    try:
                        await lock_channel(ch, role_of(inter.guild, c), c)
                        lines.append("-# Opened for the Controversy role")
                    except (discord.Forbidden, discord.HTTPException):
                        lines.append("-# Couldn't open it for the role: press Re-lock")
                await self.card(inter, "cz_hash", "#️⃣", "Controversy Channel Set", lines)
            return callback

        async def setup(self, inter):
            c = C(inter.guild.id)
            if not jail_channels(c):
                return await inter.response.send_message(embed=ui.error_card("Pick the controversy channels first."),
                                                         ephemeral=True)
            me = inter.guild.me
            if not (me.guild_permissions.manage_roles and me.guild_permissions.manage_channels):
                return await inter.response.send_message(embed=ui.error_card(
                    "I need Manage Roles and Manage Channels for this."), ephemeral=True)
            await inter.response.defer()
            try:
                role, changed, failed = await setup_locks(inter.guild)
            except (discord.Forbidden, discord.HTTPException) as exc:
                return await inter.followup.send(embed=ui.error_card(f"Setup failed: {exc}"), ephemeral=True)
            await self.refresh()
            await self.card(inter, "cz_lock", "🔒", "Controversy Ready", [
                f"{ui.icon('cz_ok', '✅')}  Role {role.mention}",
                f"{ui.icon('cz_lock', '🔒')}  `{changed}` channels updated" + (f"  ·  `{failed}` failed" if failed else ""),
                "-# Keep the bot's role above the Controversy role"])

        async def send_people(self, inter):
            c = C(inter.guild.id)
            if not ready(inter.guild, c):
                return await inter.response.send_message(embed=ui.error_card(
                    "Controversy isn't ready: pick the channels and press Set up."), ephemeral=True)
            await inter.response.defer()
            ids = [int(v) for v in inter.data.get("values", [])]
            done, skipped = [], []
            for uid in ids:
                m = inter.guild.get_member(uid)
                if m and m.id != inter.user.id and await jail(m, f"Sent by {inter.user}", inter.user):
                    done.append(m.mention)
                else:
                    skipped.append(f"<@{uid}>")
            await self.refresh()
            await self.card(inter, "cz_lock", "🔥", "Sent to Controversy", [
                f"{ui.icon('cz_ok', '✅')}  " + (", ".join(done) or "nobody"),
                (f"-# Skipped: {', '.join(skipped)} (bots, the owner, you, or above my role)" if skipped else "")])

        async def release_some(self, inter):
            await inter.response.defer()
            ids = [int(v) for v in inter.data.get("values", [])]
            for uid in ids:
                await release(inter.guild, uid, f"Released by {inter.user}")
            await self.refresh()
            await self.card(inter, "cz_unlock", "🔓", "Released", [
                f"{ui.icon('cz_ok', '✅')}  " + ", ".join(f"<@{u}>" for u in ids), "-# Their old roles are back"])

        async def release_all(self, inter):
            await inter.response.defer()
            ids = [int(u) for u in C(inter.guild.id)["jailed"]]
            for uid in ids:
                await release(inter.guild, uid, f"Released by {inter.user}")
            await self.refresh()
            await self.card(inter, "cz_unlock", "🔓", "Everyone Released", [f"{ui.icon('cz_ok', '✅')}  `{len(ids)}` members"])

        async def ban_all(self, inter):
            p = inter.user.guild_permissions
            if not (inter.user.id == inter.guild.owner_id or p.ban_members or p.administrator):
                return await inter.response.send_message(embed=ui.error_card("You need Ban Members for this."),
                                                         ephemeral=True)
            ids = [int(u) for u in C(inter.guild.id)["jailed"]]
            await inter.response.send_message(embed=ui.done_card("cz_warn", "⚠️", "Ban Everyone In Controversy?", [
                f"`{len(ids)}` members will be banned.", "-# This can't be undone from here."], inter.user, ui.RED),
                view=ConfirmBan(self, ids), ephemeral=True)

        async def reload(self, inter):
            await self.redraw(inter)

    @bot.tree.command(name="controversy", description="Raid jail: raiders only see your controversy text & voice channel")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    async def controversy_cmd(inter: discord.Interaction):
        p = inter.user.guild_permissions
        if not (inter.user.id == inter.guild.owner_id or p.manage_guild or p.administrator):
            return await inter.response.send_message(embed=ui.error_card("You need Manage Server to use this."), ephemeral=True)
        if ui.config_locked(inter):
            return await inter.response.send_message(embed=ui.error_card(ui.LOCKED_TEXT), ephemeral=True)
        panel = ControversyPanel(inter.guild)
        sent = await inter.response.send_message(view=panel, allowed_mentions=NO_PINGS)
        panel.message = sent if isinstance(sent, discord.Message) else await inter.original_response()

    print("🔥 CHILL ZONE Controversy loaded.")
