"""CHILL ZONE Tickets: members open a private help channel with one button.

bot.py loads it with:
    import tickets
    tickets.setup_tickets(bot)

  * /ticket setup  -> panel: ON/OFF, ticket category, staff role, transcript channel,
                      panel text, post the "Open ticket" message.
  * Open ticket    -> a short reason popup, then a private channel only the member and staff see.
  * Inside         -> Claim (staff) and Close. Closing saves a transcript (.txt) to the
                      transcript channel and deletes the ticket channel.
Buttons keep working after a restart. Settings live in tickets.json.
"""
import asyncio
import io
import json
import os
import time

import discord
from discord import app_commands

import cz_ui as ui

DATA_FILE = "tickets.json"
NO_PINGS = discord.AllowedMentions.none()

_bot = None
data = {"guilds": {}, "open": {}}      # guilds: settings · open: ticket channel id -> info


def _load():
    global data
    try:
        with open(DATA_FILE, encoding="utf-8") as f:
            loaded = json.load(f)
        data = {"guilds": loaded.get("guilds", {}), "open": loaded.get("open", {})}
    except (OSError, ValueError):
        data = {"guilds": {}, "open": {}}


def _save():
    tmp = DATA_FILE + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        os.replace(tmp, DATA_FILE)
    except OSError as exc:
        print(f"[tickets] couldn't save: {exc}")


def gcfg(guild_id):
    g = data["guilds"].setdefault(str(guild_id), {})
    g.setdefault("enabled", True)
    g.setdefault("category", None)
    g.setdefault("staff_role", None)
    g.setdefault("transcripts", None)
    g.setdefault("panel_channel", None)
    g.setdefault("title", "Need help?")
    g.setdefault("text", "Press **Open ticket** and tell us what's wrong.\nOnly you and the staff can see your ticket.")
    g.setdefault("counter", 0)
    return g


def T(text):
    return discord.ui.TextDisplay(text)


def gap(big=False):
    return discord.ui.Separator(spacing=discord.SeparatorSpacing.large if big else discord.SeparatorSpacing.small)


def can_admin(member):
    p = getattr(member, "guild_permissions", None)
    return member.id == member.guild.owner_id or bool(p and (p.manage_guild or p.administrator))


def staff_role(guild):
    """Ticket staff role, else the moderation staff role from /mod setup."""
    rid = gcfg(guild.id).get("staff_role")
    if not rid:
        mod_cfg = getattr(_bot, "_cz_mod_cfg", None)
        if mod_cfg:
            try:
                rid = mod_cfg(guild.id).get("staff_role")
            except Exception:
                rid = None
    return guild.get_role(rid) if rid else None


def is_staff(member):
    role = staff_role(member.guild)
    p = member.guild_permissions
    return (member.id == member.guild.owner_id or p.manage_channels or p.manage_guild
            or bool(role and role in member.roles))


def card(icon_name, fallback, title, lines, user, color=None):
    return ui.done_card(icon_name, fallback, title, lines, user, color, "CHILL ZONE  •  Tickets")


async def fail(inter, text):
    kwargs = {"embed": ui.error_card(text), "ephemeral": True}
    if inter.response.is_done():
        await inter.followup.send(**kwargs)
    else:
        await inter.response.send_message(**kwargs)


# ------------------------------------------------------------ open / close --
def panel_embed(guild):
    g = gcfg(guild.id)
    e = discord.Embed(description=f"{ui.icon('cz_mail', '🎫')}  **{ui.fancy(g['title'][:60])}**\n\n{g['text'][:1500]}\n"
                                  f"-# One open ticket per member", color=ui.BLUE)
    if guild.icon:
        e.set_thumbnail(url=guild.icon.url)
    return ui.footer(e, "CHILL ZONE  •  Tickets")


class OpenModal(discord.ui.Modal):
    def __init__(self):
        super().__init__(title="Open a ticket", timeout=600)
        self.box = discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=800,
                                        placeholder="Tell us what you need help with…")
        self.add_item(discord.ui.Label(text="What's wrong?", description="The staff see this first", component=self.box))

    async def on_submit(self, inter):
        await open_ticket(inter, (self.box.value or "").strip())


async def open_ticket(inter, reason):
    guild, member = inter.guild, inter.user
    g = gcfg(guild.id)
    for cid, info in data["open"].items():
        if info.get("guild") == guild.id and info.get("owner") == member.id and guild.get_channel(int(cid)):
            return await fail(inter, f"You already have an open ticket: <#{cid}>")
    await inter.response.defer(ephemeral=True, thinking=True)
    category = guild.get_channel(g.get("category") or 0)
    if not isinstance(category, discord.CategoryChannel):
        category = None
    role = staff_role(guild)
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        member: discord.PermissionOverwrite(view_channel=True, send_messages=True, attach_files=True,
                                            embed_links=True, read_message_history=True),
        guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True,
                                              read_message_history=True, embed_links=True, attach_files=True),
    }
    if role:
        overwrites[role] = discord.PermissionOverwrite(view_channel=True, send_messages=True, attach_files=True,
                                                       read_message_history=True)
    g["counter"] = int(g.get("counter", 0)) + 1
    number = g["counter"]
    name = f"ticket-{number:04d}-{member.name}"[:90]
    try:
        channel = await guild.create_text_channel(name, category=category, overwrites=overwrites,
                                                  topic=f"Ticket #{number} · {member} · {reason[:200]}",
                                                  reason=f"Ticket opened by {member}")
    except discord.HTTPException as exc:
        g["counter"] -= 1
        _save()
        return await fail(inter, f"I couldn't make the ticket channel (I need Manage Channels): {exc}")
    data["open"][str(channel.id)] = {"guild": guild.id, "owner": member.id, "number": number,
                                     "opened": time.time(), "reason": reason[:800], "claimed": None}
    _save()
    body = [f"{ui.icon('cz_mail', '🎫')}  **{ui.fancy(f'Ticket #{number}')}**", "",
            f"{ui.icon('cz_user', '👤')}  Opened by  ›  {member.mention}",
            f"{ui.icon('cz_bio', '📝')}  Reason\n>>> {reason[:800] or 'No reason given'}"]
    pings = member.mention + (f" {role.mention}" if role else "")
    await channel.send(content=pings, embed=ui.footer(discord.Embed(description="\n".join(body), color=ui.BLUE),
                                                      "CHILL ZONE  •  Tickets  ·  staff will reply soon"),
                       view=TicketControls(),
                       allowed_mentions=discord.AllowedMentions(users=[member], roles=[role] if role else []))
    await inter.followup.send(embed=card("cz_mail", "🎫", "Ticket Opened", [
        f"{ui.icon('cz_ok', '✅')}  {channel.mention}", "-# Only you and the staff can see it"], member, ui.GREEN),
        ephemeral=True)


async def transcript_file(channel):
    lines = []
    async for m in channel.history(limit=1000, oldest_first=True):
        stamp = m.created_at.strftime("%Y-%m-%d %H:%M")
        text = m.content or ""
        for e in m.embeds:
            if e.description:
                text += ("\n" if text else "") + f"[embed] {e.description}"
        for a in m.attachments:
            text += ("\n" if text else "") + f"[file] {a.url}"
        lines.append(f"[{stamp}] {m.author} : {text}")
    raw = "\n".join(lines) or "(empty)"
    return discord.File(io.BytesIO(raw.encode("utf-8")), filename=f"{channel.name}.txt"), len(lines)


async def close_ticket(inter, reason=""):
    channel = inter.channel
    info = data["open"].get(str(channel.id))
    if info is None:
        return await fail(inter, "This isn't an open ticket.")
    if inter.user.id != info["owner"] and not is_staff(inter.user):
        return await fail(inter, "Only the member who opened it or the staff can close this ticket.")
    await inter.response.send_message(embed=card("cz_lock", "🔒", "Closing Ticket", [
        "-# Saving the transcript, this channel is deleted in a few seconds"], inter.user, ui.RED))
    file, count = await transcript_file(channel)
    guild = inter.guild
    g = gcfg(guild.id)
    log = guild.get_channel(g.get("transcripts") or 0)
    opened = int(info.get("opened", time.time()))
    closed_title = ui.fancy(f"Ticket #{info.get('number', 0)} Closed")
    summary = [f"{ui.icon('cz_mail', '🎫')}  **{closed_title}**", "",
               f"{ui.icon('cz_user', '👤')}  Opened by  ›  <@{info['owner']}>",
               f"{ui.icon('cz_lock', '🔒')}  Closed by  ›  {inter.user.mention}",
               f"{ui.icon('cz_crown', '👑')}  Claimed by  ›  " + (f"<@{info['claimed']}>" if info.get("claimed") else "nobody"),
               f"{ui.icon('cz_timer', '🕒')}  Open for  ›  <t:{opened}:R>",
               f"{ui.icon('cz_scroll', '📜')}  Messages  ›  `{count}`",
               f"{ui.icon('cz_bio', '📝')}  Reason  ›  {(info.get('reason') or 'none')[:300]}"]
    if log is not None:
        try:
            await log.send(embed=ui.footer(discord.Embed(description="\n".join(summary), color=ui.BLUE),
                                           "CHILL ZONE  •  Tickets"), file=file, allowed_mentions=NO_PINGS)
        except (discord.Forbidden, discord.HTTPException) as exc:
            print(f"[tickets] transcript failed: {exc}")
    data["open"].pop(str(channel.id), None)
    _save()
    await asyncio.sleep(4)
    try:
        await channel.delete(reason=f"Ticket closed by {inter.user}")
    except discord.HTTPException:
        pass


class OpenButton(discord.ui.View):
    """The "Open ticket" button under the panel message (works forever)."""
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Open ticket", style=discord.ButtonStyle.primary, custom_id="cz:ticket:open",
                       emoji="🎫")
    async def open(self, inter, button):
        g = gcfg(inter.guild.id)
        if not g.get("enabled", True):
            return await fail(inter, "Tickets are turned off right now.")
        await inter.response.send_modal(OpenModal())


class TicketControls(discord.ui.View):
    """Claim / Close inside a ticket channel (works forever)."""
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Claim", style=discord.ButtonStyle.secondary, custom_id="cz:ticket:claim", emoji="👑")
    async def claim(self, inter, button):
        info = data["open"].get(str(inter.channel.id))
        if info is None:
            return await fail(inter, "This isn't an open ticket.")
        if not is_staff(inter.user):
            return await fail(inter, "Only the staff can claim tickets.")
        if info.get("claimed"):
            return await fail(inter, f"<@{info['claimed']}> already claimed this ticket.")
        info["claimed"] = inter.user.id
        _save()
        await inter.response.send_message(embed=card("cz_crown", "👑", "Ticket Claimed", [
            f"{ui.icon('cz_user', '👤')}  {inter.user.mention} will help you"], inter.user, ui.GREEN))

    @discord.ui.button(label="Close", style=discord.ButtonStyle.danger, custom_id="cz:ticket:close", emoji="🔒")
    async def close(self, inter, button):
        await close_ticket(inter)


# --------------------------------------------------------------- setup panel --
class TextModal(discord.ui.Modal):
    def __init__(self, panel, g):
        super().__init__(title="Ticket panel text", timeout=600)
        self.panel = panel
        self.title_box = discord.ui.TextInput(default=g["title"], max_length=60)
        self.text_box = discord.ui.TextInput(style=discord.TextStyle.paragraph, default=g["text"], max_length=1500)
        self.add_item(discord.ui.Label(text="Title", component=self.title_box))
        self.add_item(discord.ui.Label(text="Message", description="Shown above the Open ticket button",
                                       component=self.text_box))

    async def on_submit(self, inter):
        g = gcfg(inter.guild.id)
        g["title"] = self.title_box.value.strip() or "Need help?"
        g["text"] = self.text_box.value.strip() or g["text"]
        _save()
        await self.panel.redraw(inter)


class SetupPanel(discord.ui.LayoutView):
    def __init__(self, guild):
        super().__init__(timeout=900)
        self.guild, self.message = guild, None
        self.build()

    def button(self, label, style, callback, emoji=None):
        b = discord.ui.Button(label=label, style=style, emoji=emoji)
        b.callback = callback
        return b

    def build(self):
        self.clear_items()
        g = gcfg(self.guild.id)
        on = g["enabled"]
        box = discord.ui.Container(accent_colour=ui.BLUE)
        box.add_item(discord.ui.Section(
            T(f"## {ui.icon('cz_mail', '🎫')}  {ui.fancy('TICKETS')}\n-# {ui.tiny('private help channels for')} {self.guild.name}"),
            accessory=self.button("ON" if on else "OFF", discord.ButtonStyle.success if on else discord.ButtonStyle.secondary,
                                  self.toggle, ui.emoji("cz_on" if on else "cz_off", "🟢" if on else "🔴"))))
        box.add_item(gap(True))

        def pick(placeholder, kind, key, current):
            types = {"category": [discord.ChannelType.category], "text": [discord.ChannelType.text]}
            if kind == "role":
                sel = discord.ui.RoleSelect(placeholder=placeholder, min_values=0, max_values=1,
                                            default_values=[discord.Object(id=current)] if current else [])
            else:
                sel = discord.ui.ChannelSelect(placeholder=placeholder, min_values=0, max_values=1,
                                               channel_types=types[kind],
                                               default_values=[discord.Object(id=current)] if current else [])
            sel.callback = self.setter(key)
            return discord.ui.ActionRow(sel)

        role = staff_role(self.guild)
        box.add_item(T(f"{ui.icon('cz_server', '📁')}  **{ui.fancy('Ticket category')}**\n-# New tickets are made here"))
        box.add_item(pick("Pick a category…", "category", "category", g.get("category")))
        box.add_item(T(f"{ui.icon('cz_shield', '🛡️')}  **{ui.fancy('Staff role')}**\n-# Sees every ticket  ·  "
                       + (f"now {role.mention}" if role else "empty = staff role from /mod setup")))
        box.add_item(pick("Pick the staff role…", "role", "staff_role", g.get("staff_role")))
        box.add_item(T(f"{ui.icon('cz_scroll', '📜')}  **{ui.fancy('Transcript channel')}**\n-# A .txt copy of every closed ticket"))
        box.add_item(pick("Pick a transcript channel…", "text", "transcripts", g.get("transcripts")))
        box.add_item(gap(True))
        box.add_item(discord.ui.Section(
            T(f"{ui.icon('cz_pencil', '✏️')}  **{ui.fancy('Panel message')}**\n-# **{g['title'][:60]}**  ·  {g['text'][:90]}…"),
            accessory=self.button("Edit", discord.ButtonStyle.secondary, self.edit_text, ui.emoji("cz_pencil", "✏️"))))
        box.add_item(T(f"{ui.icon('cz_hash', '#️⃣')}  **{ui.fancy('Post the Open ticket button')}**\n-# Pick a channel, it's posted there"))
        post = discord.ui.ChannelSelect(placeholder="Post the panel in…", min_values=1, max_values=1,
                                        channel_types=[discord.ChannelType.text])
        post.callback = self.post_panel
        box.add_item(discord.ui.ActionRow(post))
        open_now = sum(1 for v in data["open"].values() if v.get("guild") == self.guild.id)
        box.add_item(gap())
        box.add_item(T(f"-# {ui.icon('cz_mail', '🎫')} {open_now} open ticket{'s' if open_now != 1 else ''}  ·  "
                       f"{g.get('counter', 0)} made so far  ·  Manage Server only"))
        self.add_item(box)
        return self

    async def interaction_check(self, inter):
        if ui.config_locked(inter):
            await inter.response.send_message(embed=ui.error_card(ui.LOCKED_TEXT), ephemeral=True)
            return False
        if can_admin(inter.user):
            return True
        await inter.response.send_message(embed=ui.error_card("You need Manage Server to set up tickets."), ephemeral=True)
        return False

    async def redraw(self, inter):
        self.build()
        if inter.response.is_done():
            if self.message is not None:
                await self.message.edit(view=self, allowed_mentions=NO_PINGS)
        else:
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

    async def toggle(self, inter):
        g = gcfg(inter.guild.id)
        g["enabled"] = not g["enabled"]
        _save()
        await self.redraw(inter)

    def setter(self, key):
        async def callback(inter):
            values = inter.data.get("values", [])
            gcfg(inter.guild.id)[key] = int(values[0]) if values else None
            _save()
            await self.redraw(inter)
        return callback

    async def edit_text(self, inter):
        await inter.response.send_modal(TextModal(self, gcfg(inter.guild.id)))

    async def post_panel(self, inter):
        values = inter.data.get("values", [])
        channel = inter.guild.get_channel(int(values[0])) if values else None
        if channel is None:
            return await fail(inter, "Pick a text channel.")
        try:
            await channel.send(embed=panel_embed(inter.guild), view=OpenButton())
        except discord.HTTPException as exc:
            return await fail(inter, f"I can't post in {channel.mention}: {exc}")
        g = gcfg(inter.guild.id)
        g["panel_channel"] = channel.id
        _save()
        await self.redraw(inter)
        await inter.followup.send(embed=card("cz_mail", "🎫", "Ticket Panel Posted", [
            f"{ui.icon('cz_ok', '✅')}  {channel.mention}"], inter.user, ui.GREEN), ephemeral=True)


ticket_g = app_commands.Group(name="ticket", description="Private help tickets",
                              guild_only=True, default_permissions=discord.Permissions(manage_guild=True))


@ticket_g.command(name="setup", description="Set up tickets: category, staff role, transcripts, Open ticket button")
async def ticket_setup(inter: discord.Interaction):
    if ui.config_locked(inter):
        return await inter.response.send_message(embed=ui.error_card(ui.LOCKED_TEXT), ephemeral=True)
    if not can_admin(inter.user):
        return await fail(inter, "You need Manage Server to set up tickets.")
    panel = SetupPanel(inter.guild)
    await inter.response.send_message(view=panel, allowed_mentions=NO_PINGS)
    panel.message = await inter.original_response()


async def _cleanup():
    """After a restart: forget tickets whose channel was deleted by hand."""
    for cid, info in list(data["open"].items()):
        guild = _bot.get_guild(info.get("guild", 0))
        if guild is not None and guild.get_channel(int(cid)) is None:
            data["open"].pop(cid, None)
    _save()


def setup_tickets(bot):
    global _bot
    if getattr(bot, "_chill_tickets", False):
        return
    bot._chill_tickets = True
    _bot = bot
    ui.bind(bot)
    _load()
    bot.tree.add_command(ticket_g)
    started = {"done": False}

    async def ready():
        if not started["done"]:
            started["done"] = True
            bot.add_view(OpenButton())
            bot.add_view(TicketControls())
            await _cleanup()
    bot.add_listener(ready, "on_ready")
    print("🎫 CHILL ZONE Tickets loaded.")
