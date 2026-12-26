"""CHILL ZONE Self Roles: members pick their own roles with buttons or a menu.

bot.py loads it with:
    import selfroles
    selfroles.setup_selfroles(bot)

/roles setup -> panel: ON/OFF, title + text, pick up to 20 roles, buttons or menu, post to a channel.
Members press a button (or pick in the menu) to get the role, press again to remove it.
Buttons keep working after restarts. Only roles chosen in the panel can be self-assigned,
and roles with admin / moderation powers can never be picked.
"""
import json
import os

import discord
from discord import app_commands

import cz_ui as ui

DATA_FILE = "selfroles.json"
NO_PINGS = discord.AllowedMentions.none()
DANGEROUS = ("administrator", "manage_guild", "manage_roles", "manage_channels", "ban_members",
             "kick_members", "manage_webhooks", "manage_messages", "moderate_members", "mention_everyone")
MAX_ROLES = 20

_bot = None
data = {}      # guild id -> settings


def _load():
    global data
    try:
        with open(DATA_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}


def _save():
    tmp = DATA_FILE + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        os.replace(tmp, DATA_FILE)
    except OSError as exc:
        print(f"[selfroles] couldn't save: {exc}")


def gcfg(guild_id):
    g = data.setdefault(str(guild_id), {})
    g.setdefault("enabled", True)
    g.setdefault("title", "Pick your roles")
    g.setdefault("text", "Press a button to get a role, press it again to remove it.")
    g.setdefault("roles", [])          # role ids
    g.setdefault("style", "buttons")   # buttons | menu
    g.setdefault("allowed", [])        # every role ever posted (still self-assignable)
    return g


def T(text):
    return discord.ui.TextDisplay(text)


def gap(big=False):
    return discord.ui.Separator(spacing=discord.SeparatorSpacing.large if big else discord.SeparatorSpacing.small)


def can_admin(member):
    p = getattr(member, "guild_permissions", None)
    return member.id == member.guild.owner_id or bool(p and (p.manage_roles or p.manage_guild or p.administrator))


def safe_role(guild, role):
    """None if this role may be self-assigned, else the reason it can't."""
    if role is None:
        return "That role no longer exists."
    if role.is_default() or role.managed:
        return f"{role.name} can't be given by hand."
    if any(getattr(role.permissions, p, False) for p in DANGEROUS):
        return f"{role.name} has moderation powers, so it can't be a self role."
    if guild.me is None or role >= guild.me.top_role:
        return f"{role.name} is above my role. Move CHILL ZONE BOT's role higher."
    return None


async def toggle_role(inter, role_id):
    guild, member = inter.guild, inter.user
    g = gcfg(guild.id)
    if not g.get("enabled", True):
        return await inter.response.send_message(embed=ui.error_card("Self roles are turned off right now."),
                                                 ephemeral=True)
    if role_id not in g.get("allowed", []):
        return await inter.response.send_message(embed=ui.error_card("That role isn't a self role anymore."),
                                                 ephemeral=True)
    role = guild.get_role(role_id)
    err = safe_role(guild, role)
    if err:
        return await inter.response.send_message(embed=ui.error_card(err), ephemeral=True)
    try:
        if role in member.roles:
            await member.remove_roles(role, reason="Self role removed")
            text, icon, fb, colour = "Role Removed", "cz_leave", "➖", ui.RED
        else:
            await member.add_roles(role, reason="Self role picked")
            text, icon, fb, colour = "Role Added", "cz_join", "➕", ui.GREEN
    except (discord.Forbidden, discord.HTTPException):
        return await inter.response.send_message(embed=ui.error_card("I couldn't change your roles."), ephemeral=True)
    await inter.response.send_message(embed=ui.done_card(icon, fb, text, [f"{role.mention}"], member, colour,
                                                         "CHILL ZONE  •  Self Roles"), ephemeral=True)


class RoleButton(discord.ui.DynamicItem[discord.ui.Button], template=r"cz:sr:(?P<r>[0-9]+)"):
    def __init__(self, role_id, label="Role", emoji=None):
        super().__init__(discord.ui.Button(label=label[:80], style=discord.ButtonStyle.secondary, emoji=emoji,
                                           custom_id=f"cz:sr:{role_id}"))
        self.role_id = role_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["r"]))

    async def callback(self, interaction):
        await toggle_role(interaction, self.role_id)


class RoleMenu(discord.ui.DynamicItem[discord.ui.Select], template=r"cz:srm:(?P<g>[0-9]+)"):
    """One menu: picking a role toggles it."""
    def __init__(self, guild_id, options=None):
        super().__init__(discord.ui.Select(placeholder="✨ Pick a role to get or remove…", min_values=1, max_values=1,
                                           options=options or [discord.SelectOption(label="-", value="0")],
                                           custom_id=f"cz:srm:{guild_id}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["g"]))

    async def callback(self, interaction):
        values = interaction.data.get("values", ["0"])
        await toggle_role(interaction, int(values[0]))


def public_message(guild):
    g = gcfg(guild.id)
    roles = [guild.get_role(r) for r in g["roles"]]
    roles = [r for r in roles if r is not None and not safe_role(guild, r)]
    body = [f"{ui.icon('cz_spark', '✨')}  **{ui.fancy(g['title'][:60])}**", "", g["text"][:1500], ""]
    body += [f"{ui.icon('cz_dot', '▸')}  {r.mention}" for r in roles]
    e = ui.footer(discord.Embed(description="\n".join(body)[:4000], color=ui.BLUE), "CHILL ZONE  •  Self Roles")
    view = discord.ui.View(timeout=None)
    if g["style"] == "menu":
        view.add_item(RoleMenu(guild.id, [discord.SelectOption(label=r.name[:100], value=str(r.id)) for r in roles]))
    else:
        for r in roles:
            view.add_item(RoleButton(r.id, r.name))
    return e, view, roles


class TextModal(discord.ui.Modal):
    def __init__(self, panel, g):
        super().__init__(title="Self roles message", timeout=600)
        self.panel = panel
        self.title_box = discord.ui.TextInput(default=g["title"], max_length=60)
        self.text_box = discord.ui.TextInput(style=discord.TextStyle.paragraph, default=g["text"], max_length=1500)
        self.add_item(discord.ui.Label(text="Title", component=self.title_box))
        self.add_item(discord.ui.Label(text="Message", description="Shown above the role buttons", component=self.text_box))

    async def on_submit(self, inter):
        g = gcfg(inter.guild.id)
        g["title"] = self.title_box.value.strip() or "Pick your roles"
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
            T(f"## {ui.icon('cz_spark', '✨')}  {ui.fancy('SELF ROLES')}\n-# {ui.tiny('members pick their own roles in')} "
              f"{self.guild.name}"),
            accessory=self.button("ON" if on else "OFF", discord.ButtonStyle.success if on else discord.ButtonStyle.secondary,
                                  self.toggle, ui.emoji("cz_on" if on else "cz_off", "🟢" if on else "🔴"))))
        box.add_item(gap(True))
        roles = [self.guild.get_role(r) for r in g["roles"]]
        bad = [f"{r.name if r else '?'}: {safe_role(self.guild, r)}" for r in roles if safe_role(self.guild, r)]
        good = [r for r in roles if r is not None and not safe_role(self.guild, r)]
        box.add_item(T(f"{ui.icon('cz_name', '🏷️')}  **{ui.fancy('Roles')}**  ·  `{len(good)}/{MAX_ROLES}`\n"
                       + (" ".join(r.mention for r in good) or "-# None yet  ·  pick them below")
                       + ("\n" + "\n".join(f"-# ⚠️ {b}" for b in bad[:5]) if bad else "")))
        pick = discord.ui.RoleSelect(placeholder="Pick the self roles…", min_values=0, max_values=MAX_ROLES,
                                     default_values=[discord.Object(id=r) for r in g["roles"][:MAX_ROLES]])
        pick.callback = self.set_roles
        box.add_item(discord.ui.ActionRow(pick))
        style = discord.ui.Select(placeholder="Buttons or menu…", options=[
            discord.SelectOption(label="Buttons", value="buttons", emoji="🔘", default=g["style"] == "buttons",
                                 description="One button per role"),
            discord.SelectOption(label="Menu", value="menu", emoji="📋", default=g["style"] == "menu",
                                 description="One dropdown with every role")])
        style.callback = self.set_style
        box.add_item(discord.ui.ActionRow(style))
        box.add_item(gap(True))
        box.add_item(discord.ui.Section(
            T(f"{ui.icon('cz_pencil', '✏️')}  **{ui.fancy('Message')}**\n-# **{g['title'][:60]}**  ·  {g['text'][:90]}"),
            accessory=self.button("Edit", discord.ButtonStyle.secondary, self.edit_text, ui.emoji("cz_pencil", "✏️"))))
        box.add_item(T(f"{ui.icon('cz_hash', '#️⃣')}  **{ui.fancy('Post it')}**\n-# Pick a channel and the role message is posted there"))
        post = discord.ui.ChannelSelect(placeholder="Post the self roles in…", min_values=1, max_values=1,
                                        channel_types=[discord.ChannelType.text])
        post.callback = self.post
        box.add_item(discord.ui.ActionRow(post))
        box.add_item(gap())
        box.add_item(T("-# Roles with admin / moderation powers can never be self roles  ·  Manage Roles only"))
        self.add_item(box)
        return self

    async def interaction_check(self, inter):
        if ui.config_locked(inter):
            await inter.response.send_message(embed=ui.error_card(ui.LOCKED_TEXT), ephemeral=True)
            return False
        if can_admin(inter.user):
            return True
        await inter.response.send_message(embed=ui.error_card("You need Manage Roles to set up self roles."),
                                          ephemeral=True)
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

    async def set_roles(self, inter):
        g = gcfg(inter.guild.id)
        g["roles"] = [int(v) for v in inter.data.get("values", [])][:MAX_ROLES]
        _save()
        await self.redraw(inter)

    async def set_style(self, inter):
        gcfg(inter.guild.id)["style"] = inter.data.get("values", ["buttons"])[0]
        _save()
        await self.redraw(inter)

    async def edit_text(self, inter):
        await inter.response.send_modal(TextModal(self, gcfg(inter.guild.id)))

    async def post(self, inter):
        values = inter.data.get("values", [])
        channel = inter.guild.get_channel(int(values[0])) if values else None
        embed, view, roles = public_message(inter.guild)
        if channel is None or not roles:
            return await inter.response.send_message(embed=ui.error_card(
                "Pick at least one role that I can give (below my role, no mod powers)."), ephemeral=True)
        try:
            await channel.send(embed=embed, view=view, allowed_mentions=NO_PINGS)
        except discord.HTTPException as exc:
            return await inter.response.send_message(embed=ui.error_card(f"I can't post in {channel.mention}: {exc}"),
                                                     ephemeral=True)
        g = gcfg(inter.guild.id)
        g["allowed"] = sorted(set(g.get("allowed", [])) | {r.id for r in roles})
        _save()
        await inter.response.send_message(embed=ui.done_card("cz_spark", "✨", "Self Roles Posted", [
            f"{ui.icon('cz_ok', '✅')}  {channel.mention}  ·  `{len(roles)}` roles"], inter.user, ui.GREEN,
            "CHILL ZONE  •  Self Roles"), ephemeral=True)


roles_g = app_commands.Group(name="roles", description="Self roles: members pick their own roles",
                             guild_only=True, default_permissions=discord.Permissions(manage_roles=True))


@roles_g.command(name="setup", description="Set up self roles: pick roles, buttons or menu, post the message")
async def roles_setup(inter: discord.Interaction):
    if ui.config_locked(inter):
        return await inter.response.send_message(embed=ui.error_card(ui.LOCKED_TEXT), ephemeral=True)
    if not can_admin(inter.user):
        return await inter.response.send_message(embed=ui.error_card("You need Manage Roles to set up self roles."),
                                                 ephemeral=True)
    panel = SetupPanel(inter.guild)
    await inter.response.send_message(view=panel, allowed_mentions=NO_PINGS)
    panel.message = await inter.original_response()


def setup_selfroles(bot):
    global _bot
    if getattr(bot, "_chill_selfroles", False):
        return
    bot._chill_selfroles = True
    _bot = bot
    ui.bind(bot)
    _load()
    bot.tree.add_command(roles_g)
    bot.add_dynamic_items(RoleButton, RoleMenu)
    print("✨ CHILL ZONE Self Roles loaded.")
