"""CHILL ZONE Welcome Setup: /welcome setup panel for every server.

Each server picks its own welcome channel, message, picture or GIF, and the
"Read the Rules" / "Announcements" buttons under the message.
Settings live in welcome.json, uploaded pictures in the welcome_media folder.
"""
import io, json, os, re
from typing import Literal, Optional

import discord
from discord import app_commands

import cz_ui as ui

CFG_PATH = os.path.join(os.getcwd(), "welcome.json")
MEDIA_DIR = os.path.join(os.getcwd(), "welcome_media")
MAX_MEDIA_BYTES = 10 * 1024 * 1024
MEDIA_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".mp4")

DEFAULTS = {
    "enabled": False,
    "channel": None,
    "title": "🎉 Welcome to {server}!",
    "message": ("Hey {user}! 👋\n"
                "You're our member **#{count}**.\n\n"
                "We're happy to have you here! 💖\n"
                "Read the rules, say hi and enjoy your stay!"),
    "footer": "{server} • Vanakkam 🙏",
    "color": "#ff3355",
    "media_mode": "none",          # none | custom | card
    "media_url": None,             # link to a picture / GIF
    "media_file": None,            # uploaded picture / GIF saved on the PC
    "rules_channel": None,
    "announce_channel": None,
    "rules_label": "Read the Rules",
    "announce_label": "Announcements",
    "avatar": True,                # member's avatar beside the text
    "ping": True,                  # ping the new member
    # leave + boost messages, invite tracker (Greetings → More)
    "leave_on": False,
    "leave_channel": None,
    "leave_text": "**{name}** just left {server}. We're **{count}** members now.",
    "boost_on": False,
    "boost_channel": None,
    "boost_text": "{user} just boosted **{server}**! 💎 Thank you so much 💖\nWe have **{boosts}** boosts now.",
    "invites_on": False,
    "invites_channel": None,
}
INVITES_PATH = os.path.join(os.getcwd(), "invites.json")

PLACEHOLDERS = "`{user}` `{name}` `{server}` `{count}` `{rules}` `{announcements}`"

MEDIA_MODES = [
    # value, label, subtitle, neon emoji, fallback
    ("none", "No picture", "Only the message and buttons", "cz_off", "🚫"),
    ("upload", "Upload a picture / GIF", "PNG, JPG, WEBP, GIF or MP4 from your device", "cz_image", "🖼️"),
    ("link", "Paste a GIF / picture link", "A direct link (ends in .gif, .png, .jpg …)", "cz_link", "🔗"),
    ("card", "CHILL ZONE welcome card", "The card with the new member's avatar and name", "cz_avatar", "🪪"),
]


def setup_welcome(bot, card_maker=None):
    """card_maker(member) -> discord.File  (the existing CHILL ZONE welcome card)."""
    if getattr(bot, "_cz_welcome_loaded", False):
        return
    bot._cz_welcome_loaded = True
    ui.bind(bot)
    os.makedirs(MEDIA_DIR, exist_ok=True)

    store = {}
    try:
        with open(CFG_PATH, encoding="utf-8") as f:
            store = json.load(f)
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:
        print("Welcome config load:", exc)

    def C(guild_id):
        gid = str(guild_id)
        c = store.setdefault(gid, {})
        for k, v in DEFAULTS.items():
            c.setdefault(k, v)
        return c

    def save():
        tmp = CFG_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(store, f, indent=2, ensure_ascii=False)
        os.replace(tmp, CFG_PATH)

    # bot.py asks this so the old home-only welcome stays quiet once this one is on
    def active(guild):
        if guild is None:
            return False
        c = store.get(str(guild.id))
        return bool(c and c.get("enabled") and c.get("channel"))
    bot._cz_welcome_on = active

    NO_PINGS = discord.AllowedMentions.none()

    def T(text):
        return discord.ui.TextDisplay(text)

    def gap(big=False):
        return discord.ui.Separator(spacing=discord.SeparatorSpacing.large if big else discord.SeparatorSpacing.small)

    def make_button(label, style, callback, emoji=None):
        b = discord.ui.Button(label=label, style=style, emoji=emoji)
        b.callback = callback
        return b

    def toggle(on, callback):
        return make_button("ON" if on else "OFF", discord.ButtonStyle.success if on else discord.ButtonStyle.secondary,
                           callback, ui.emoji("cz_on" if on else "cz_off", "🟢" if on else "🔴"))

    def item(icon_name, fallback, name, *lines):
        return "\n".join([f"{ui.icon(icon_name, fallback)}  **{ui.fancy(name)}**", *[l for l in lines if l]])

    def colour_of(c):
        try:
            return discord.Colour(int(str(c.get("color") or "#ff3355").lstrip("#"), 16))
        except ValueError:
            return discord.Colour.from_rgb(255, 51, 85)

    def fill(text, member, c, extra=None):
        g = member.guild
        for k, v in (extra or {}).items():
            text = text.replace(k, v)
        rules = f"<#{c['rules_channel']}>" if c.get("rules_channel") else "#rules"
        news = f"<#{c['announce_channel']}>" if c.get("announce_channel") else "#announcements"
        swaps = {"{user}": member.mention, "{mention}": member.mention, "{name}": member.name,
                 "{display}": member.display_name, "{server}": g.name,
                 "{count}": str(g.member_count or len(getattr(g, "members", []))),
                 "{rules}": rules, "{announcements}": news}
        for k, v in swaps.items():
            text = text.replace(k, v)
        return text

    def media_path(c):
        path = c.get("media_file")
        if path and os.path.exists(path):
            return path
        if path:                                   # moved PC -> server: same file name in welcome_media
            name = path.replace("\\", "/").rsplit("/", 1)[-1]
            here = os.path.join(MEDIA_DIR, name)
            if os.path.exists(here):
                return here
        return None

    async def build_message(member, c, with_media=True, inviter=None):
        """The welcome message as a Components V2 view + the files it needs."""
        files = []
        view = discord.ui.LayoutView(timeout=None)
        box = discord.ui.Container(accent_colour=colour_of(c))
        extra = {"{inviter}": inviter.mention if inviter else "someone",
                 "{invites}": str(real_invites(member.guild.id, inviter.id)) if inviter else "0"}
        text = f"## {fill(c['title'], member, c, extra)}\n{fill(c['message'], member, c, extra)}"[:3900]
        if c.get("avatar", True):
            box.add_item(discord.ui.Section(T(text), accessory=discord.ui.Thumbnail(member.display_avatar.url)))
        else:
            box.add_item(T(text))

        mode = c.get("media_mode", "none")
        if with_media and mode == "custom":
            path = media_path(c)
            if path:
                name = "welcome" + os.path.splitext(path)[1].lower()
                files.append(discord.File(path, filename=name))
                box.add_item(discord.ui.MediaGallery(discord.MediaGalleryItem(f"attachment://{name}")))
            elif c.get("media_url"):
                box.add_item(discord.ui.MediaGallery(discord.MediaGalleryItem(c["media_url"])))
        elif with_media and mode == "card" and card_maker:
            try:
                card = await card_maker(member)
                files.append(card)
                box.add_item(discord.ui.MediaGallery(discord.MediaGalleryItem(f"attachment://{card.filename}")))
            except Exception as exc:
                print(f"Welcome card error: {type(exc).__name__}: {exc}")

        links = []
        for key, label_key, e, f in (("rules_channel", "rules_label", "cz_scroll", "📜"),
                                     ("announce_channel", "announce_label", "cz_megaphone", "📢")):
            cid = c.get(key)
            if cid and member.guild.get_channel(cid):
                links.append(discord.ui.Button(style=discord.ButtonStyle.link, label=c[label_key][:80],
                                               url=f"https://discord.com/channels/{member.guild.id}/{cid}",
                                               emoji=ui.emoji(e, f)))
        if links:
            box.add_item(gap())
            box.add_item(discord.ui.ActionRow(*links))
        if c.get("footer"):
            box.add_item(T(f"-# {fill(c['footer'], member, c)}"[:500]))
        view.add_item(box)
        return view, files

    async def send_welcome(channel, member, c, ping=None, inviter=None):
        ping = c.get("ping", True) if ping is None else ping
        mentions = discord.AllowedMentions(users=[member], roles=False, everyone=False) if ping else NO_PINGS
        view, files = await build_message(member, c, inviter=inviter)
        try:
            return await channel.send(view=view, files=files, allowed_mentions=mentions)
        except discord.HTTPException as exc:
            # A bad GIF link makes Discord refuse the whole message: send it without the picture
            print(f"Welcome send error ({exc}); sending without the picture")
            view, _ = await build_message(member, c, with_media=False)
            return await channel.send(view=view, allowed_mentions=mentions)

    # ---------------------------------------------------------------- invite tracker
    invite_cache = {}              # guild id -> {code: uses}
    inv = {}
    try:
        with open(INVITES_PATH, encoding="utf-8") as f:
            inv = json.load(f)
    except (OSError, ValueError):
        inv = {}

    def inv_save():
        tmp = INVITES_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(inv, f, indent=2)
        os.replace(tmp, INVITES_PATH)

    def inv_guild(gid):
        g = inv.setdefault(str(gid), {})
        g.setdefault("by", {})         # member id -> inviter id
        g.setdefault("count", {})      # inviter id -> {"joins": n, "left": n}
        return g

    def real_invites(gid, uid):
        n = inv_guild(gid)["count"].get(str(uid), {})
        return max(0, n.get("joins", 0) - n.get("left", 0) + n.get("bonus", 0))

    async def cache_invites(guild):
        if not guild.me or not guild.me.guild_permissions.manage_guild:
            return
        try:
            invite_cache[guild.id] = {i.code: i.uses or 0 for i in await guild.invites()}
        except (discord.Forbidden, discord.HTTPException):
            pass

    @bot.listen("on_ready")
    async def invites_ready():
        for guild in bot.guilds:
            if C(guild.id).get("invites_on"):
                await cache_invites(guild)

    @bot.listen("on_invite_create")
    async def invites_created(invite):
        if invite.guild is not None:
            invite_cache.setdefault(invite.guild.id, {})[invite.code] = invite.uses or 0

    @bot.listen("on_invite_delete")
    async def invites_deleted(invite):
        if invite.guild is not None:
            invite_cache.get(invite.guild.id, {}).pop(invite.code, None)

    async def track_join(member):
        """Who invited this member (None if we can't tell, e.g. the vanity link)."""
        guild = member.guild
        before = invite_cache.get(guild.id)
        await cache_invites(guild)
        after = invite_cache.get(guild.id, {})
        if before is None:
            return None
        used = [code for code, uses in after.items() if uses > before.get(code, 0)]
        if len(used) != 1:
            return None
        try:
            invite = next(i for i in await guild.invites() if i.code == used[0])
        except (StopIteration, discord.Forbidden, discord.HTTPException):
            return None
        inviter = invite.inviter
        if inviter is None:
            return None
        g = inv_guild(guild.id)
        g["by"][str(member.id)] = inviter.id
        n = g["count"].setdefault(str(inviter.id), {"joins": 0, "left": 0})
        n["joins"] += 1
        inv_save()
        return inviter

    @bot.listen("on_member_remove")
    async def greet_leave(member):
        guild = member.guild
        c = C(guild.id)
        if c.get("invites_on"):
            g = inv_guild(guild.id)
            who = g["by"].get(str(member.id))
            if who:
                g["count"].setdefault(str(who), {"joins": 0, "left": 0})["left"] += 1
                inv_save()
        if member.bot or not c.get("leave_on"):
            return
        channel = guild.get_channel(c.get("leave_channel") or c.get("channel") or 0)
        if channel is None:
            return
        text = fill(c["leave_text"], member, c, {"{user}": f"**{member.name}**"})
        e = discord.Embed(description=f"{ui.icon('cz_leave', '👋')}  **{ui.fancy('Goodbye')}**\n{text}"[:4000],
                          color=ui.RED)
        e.set_thumbnail(url=member.display_avatar.url)
        try:
            await channel.send(embed=ui.footer(e, guild.name), allowed_mentions=NO_PINGS)
        except (discord.Forbidden, discord.HTTPException) as exc:
            print(f"Leave message failed in {guild.name}: {exc}")

    @bot.listen("on_member_update")
    async def greet_boost(before, after):
        if before.premium_since is not None or after.premium_since is None:
            return
        guild = after.guild
        c = C(guild.id)
        if not c.get("boost_on"):
            return
        channel = guild.get_channel(c.get("boost_channel") or c.get("channel") or 0)
        if channel is None:
            return
        text = fill(c["boost_text"], after, c, {"{boosts}": str(guild.premium_subscription_count or 0)})
        e = discord.Embed(description=f"{ui.icon('cz_boost', '💎')}  **{ui.fancy('New Boost')}**\n{text}"[:4000],
                          color=discord.Colour.from_rgb(255, 115, 250))
        e.set_thumbnail(url=after.display_avatar.url)
        try:
            await channel.send(embed=ui.footer(e, guild.name),
                               allowed_mentions=discord.AllowedMentions(users=[after]))
        except (discord.Forbidden, discord.HTTPException) as exc:
            print(f"Boost message failed in {guild.name}: {exc}")

    @bot.listen("on_member_join")
    async def welcome_join(member):
        guild = member.guild
        c = C(guild.id)
        inviter = None
        if c.get("invites_on") and not member.bot:
            try:
                inviter = await track_join(member)
            except Exception as exc:
                print(f"Invite tracker error: {exc}")
            log = guild.get_channel(c.get("invites_channel") or 0)
            if log is not None:
                who = (f"{inviter.mention}  ·  `{real_invites(guild.id, inviter.id)}` invites" if inviter
                       else "unknown (vanity link or an expired invite)")
                try:
                    await log.send(embed=ui.footer(discord.Embed(description=
                        f"{ui.icon('cz_join', '📥')}  {member.mention} joined\n{ui.icon('cz_mail', '📨')}  Invited by  ›  {who}",
                        color=ui.GREEN), "CHILL ZONE  •  Invite Tracker"), allowed_mentions=NO_PINGS)
                except (discord.Forbidden, discord.HTTPException):
                    pass
        if member.bot or not active(guild):
            return
        channel = guild.get_channel(c["channel"])
        if channel is None:
            return
        try:
            await send_welcome(channel, member, c, inviter=inviter)
        except (discord.Forbidden, discord.HTTPException) as exc:
            print(f"Welcome message failed in {guild.name}: {exc}")

    # ---------- popups
    class MessageModal(discord.ui.Modal):
        def __init__(self, panel, c):
            super().__init__(title="Welcome message", timeout=900)
            self.panel = panel
            self.title_box = discord.ui.TextInput(default=c["title"], max_length=120, placeholder="🎉 Welcome to {server}!")
            self.msg_box = discord.ui.TextInput(style=discord.TextStyle.paragraph, default=c["message"], max_length=2000,
                                                placeholder="Hey {user}! You're member #{count} ...")
            self.foot_box = discord.ui.TextInput(default=c.get("footer") or "", required=False, max_length=200,
                                                 placeholder="{server} • Vanakkam 🙏")
            self.col_box = discord.ui.TextInput(default=c.get("color") or "", required=False, max_length=7,
                                                placeholder="#ff3355")
            self.add_item(discord.ui.Label(text="Title", description="Big text at the top  •  {server} works here",
                                           component=self.title_box))
            self.add_item(discord.ui.Label(text="Message", description="Tags: {user} {name} {server} {count} {rules} {inviter} {invites}",
                                           component=self.msg_box))
            self.add_item(discord.ui.Label(text="Small text at the bottom", description="Leave empty for none",
                                           component=self.foot_box))
            self.add_item(discord.ui.Label(text="Side colour", description="A hex colour like #ff3355",
                                           component=self.col_box))

        async def on_submit(self, inter):
            col = (self.col_box.value or "").strip()
            if col and not re.fullmatch(r"#?[0-9a-fA-F]{6}", col):
                return await inter.response.send_message(embed=ui.error_card("Colour must look like #ff3355"), ephemeral=True)
            c = C(inter.guild.id)
            c["title"] = self.title_box.value.strip() or DEFAULTS["title"]
            c["message"] = self.msg_box.value.strip() or DEFAULTS["message"]
            c["footer"] = (self.foot_box.value or "").strip() or None
            c["color"] = ("#" + col.lstrip("#").lower()) if col else DEFAULTS["color"]
            save()
            await self.panel.done(inter, "cz_pencil", "✏️", "Welcome Message Saved", [
                f"{ui.icon('cz_ok', '✅')}  Title  ┃  {c['title'][:80]}",
                "-# Press Preview to see how it looks"])

    class ButtonsModal(discord.ui.Modal):
        def __init__(self, panel, c):
            super().__init__(title="Button names", timeout=600)
            self.panel = panel
            self.rules = discord.ui.TextInput(default=c["rules_label"], max_length=80)
            self.news = discord.ui.TextInput(default=c["announce_label"], max_length=80)
            self.add_item(discord.ui.Label(text="Rules button", description="Opens your rules channel", component=self.rules))
            self.add_item(discord.ui.Label(text="Announcements button", description="Opens your announcements channel",
                                           component=self.news))

        async def on_submit(self, inter):
            c = C(inter.guild.id)
            c["rules_label"] = self.rules.value.strip() or DEFAULTS["rules_label"]
            c["announce_label"] = self.news.value.strip() or DEFAULTS["announce_label"]
            save()
            await self.panel.done(inter, "cz_pencil", "✏️", "Button Names Saved", [
                f"{ui.icon('cz_scroll', '📜')}  {c['rules_label']}  ┃  {ui.icon('cz_megaphone', '📢')}  {c['announce_label']}"])

    class UploadModal(discord.ui.Modal):
        def __init__(self, panel):
            super().__init__(title="Welcome picture / GIF", timeout=900)
            self.panel = panel
            self.upload = discord.ui.FileUpload(required=True, min_values=1, max_values=1)
            self.add_item(discord.ui.Label(text="Upload a picture or GIF",
                                           description="Shows under the welcome message  •  PNG, JPG, WEBP, GIF or MP4  •  10 MB max",
                                           component=self.upload))

        async def on_submit(self, inter):
            file = self.upload.values[0]
            ext = os.path.splitext(file.filename or "")[1].lower()
            kind = (file.content_type or "")
            if ext not in MEDIA_EXT or not (kind.startswith("image/") or kind.startswith("video/")):
                return await inter.response.send_message(
                    embed=ui.error_card("Please upload a PNG, JPG, WEBP, GIF or MP4 file."), ephemeral=True)
            if file.size > MAX_MEDIA_BYTES:
                return await inter.response.send_message(embed=ui.error_card("That file is too big (10 MB max)."),
                                                         ephemeral=True)
            data = await file.read()
            c = C(inter.guild.id)
            old = media_path(c)
            path = os.path.join(MEDIA_DIR, f"{inter.guild.id}{'.jpg' if ext == '.jpeg' else ext}")
            with open(path, "wb") as f:
                f.write(data)
            if old and old != path:
                try:
                    os.remove(old)
                except OSError:
                    pass
            c.update(media_mode="custom", media_file=path, media_url=None)
            save()
            await self.panel.done(inter, "cz_image", "🖼️", "Welcome Picture Saved", [
                f"{ui.icon('cz_ok', '✅')}  `{file.filename}`  ·  {round(file.size / 1024)} KB",
                "-# Saved on the bot's PC, so it never expires"])

    class LinkModal(discord.ui.Modal):
        def __init__(self, panel, c):
            super().__init__(title="Welcome GIF / picture link", timeout=600)
            self.panel = panel
            self.box = discord.ui.TextInput(default=c.get("media_url") or "", max_length=500,
                                            placeholder="https://media.tenor.com/....gif")
            self.add_item(discord.ui.Label(
                text="Direct link",
                description="On Tenor/Giphy: right-click the GIF → Copy image address (not the page link)",
                component=self.box))

        async def on_submit(self, inter):
            url = self.box.value.strip()
            if not re.match(r"https?://\S+$", url):
                return await inter.response.send_message(embed=ui.error_card("That doesn't look like a link."), ephemeral=True)
            if re.match(r"https?://(www\.)?(tenor\.com/view|giphy\.com/gifs)/", url):
                return await inter.response.send_message(embed=ui.error_card(
                    "That's the page link. Right-click the GIF → Copy image address, then paste that."), ephemeral=True)
            c = C(inter.guild.id)
            c.update(media_mode="custom", media_url=url, media_file=None)
            save()
            await self.panel.done(inter, "cz_link", "🔗", "Welcome GIF Saved", [
                f"{ui.icon('cz_ok', '✅')}  {url[:120]}",
                "-# Press Preview to check that it shows"])

    # ---------- the panel
    class WelcomePanel(discord.ui.LayoutView):
        def __init__(self, guild):
            super().__init__(timeout=900)
            self.guild, self.message = guild, None
            self.build()

        def build(self):
            self.clear_items()
            g, c = self.guild, C(self.guild.id)

            HEAD_ICONS = {"Welcome channel": ("cz_hash", "#️⃣"), "Picture / GIF": ("cz_image", "🖼️"),
                          "Buttons": ("cz_link", "🔗"), "Member's avatar": ("cz_avatar", "🖼️"),
                          "Ping the new member": ("cz_mention", "🔔")}

            def head(name, sub):
                e, f = HEAD_ICONS.get(name, ("cz_spark", "✨"))
                return f"{ui.icon(e, f)}  **{ui.fancy(name)}**\n{sub}"

            def sample(text):
                """The saved text with the tags filled in, so the panel reads like the real message."""
                swaps = {"{user}": "@new-member", "{mention}": "@new-member", "{name}": "new-member",
                         "{display}": "New Member", "{server}": g.name, "{count}": str(g.member_count or 0),
                         "{rules}": f"<#{c['rules_channel']}>" if c.get("rules_channel") else "#rules",
                         "{announcements}": f"<#{c['announce_channel']}>" if c.get("announce_channel") else "#announcements"}
                for k, v in swaps.items():
                    text = text.replace(k, v)
                return text

            box = discord.ui.Container(accent_colour=colour_of(c))
            box.add_item(discord.ui.Section(
                T(f"## {ui.icon('cz_join', '👋')}  {ui.fancy('WELCOME SETUP')}\n-# {ui.tiny('greet every new member')}"),
                accessory=toggle(c["enabled"], self.flip("enabled", "Welcome Messages"))))
            box.add_item(gap(True))

            # channel
            ch = discord.ui.ChannelSelect(placeholder="Pick the welcome channel…", channel_types=[discord.ChannelType.text,
                                          discord.ChannelType.news], min_values=0, max_values=1,
                                          default_values=[discord.Object(id=c["channel"])] if c.get("channel") else [])
            ch.callback = self.pick("channel", "Welcome Channel Set")
            box.add_item(T(head("Welcome channel", "Where new members are greeted")))
            box.add_item(discord.ui.ActionRow(ch))
            box.add_item(gap(True))

            # message
            body = sample(c["message"]).strip()
            lines = body.splitlines()[:4]
            body = "\n".join(f"> {l}" if l.strip() else ">" for l in lines)
            if len(body) > 300:
                body = body[:300] + "…"
            box.add_item(discord.ui.Section(
                T(f"{ui.icon('cz_pencil', '✏️')}  **{ui.fancy('Message')}**\nWhat the new member sees\n\n**{sample(c['title'])[:90]}**\n{body}"),
                accessory=make_button("Edit", discord.ButtonStyle.secondary, self.edit_message, ui.emoji("cz_pencil", "✏️"))))
            box.add_item(gap(True))

            # picture / gif
            mode = c.get("media_mode", "none")
            current = "upload" if mode == "custom" and media_path(c) else "link" if mode == "custom" else "none"
            pic = discord.ui.Select(placeholder="Choose a picture or GIF…", options=[
                discord.SelectOption(label=label, value=value, description=sub, emoji=f,
                                     default=(value == current))
                for value, label, sub, e, f in MEDIA_MODES if value != "card" or card_maker])
            pic.callback = self.pick_media
            box.add_item(T(head("Picture / GIF", "Shows under the welcome message")))
            box.add_item(discord.ui.ActionRow(pic))
            box.add_item(gap(True))

            # buttons
            box.add_item(discord.ui.Section(
                T(head("Buttons", f"{ui.icon('cz_scroll', '📜')} {c['rules_label']}   ·   {ui.icon('cz_megaphone', '📢')} {c['announce_label']}\n"
                                  "-# Empty channel = button hidden")),
                accessory=make_button("Rename", discord.ButtonStyle.secondary, self.edit_buttons, ui.emoji("cz_pencil", "✏️"))))
            for key, holder, title in (("rules_channel", "📜  Rules channel…", "Rules Button Set"),
                                       ("announce_channel", "📢  Announcements channel…", "Announcements Button Set")):
                sel = discord.ui.ChannelSelect(placeholder=holder, min_values=0, max_values=1,
                                               channel_types=[discord.ChannelType.text, discord.ChannelType.news,
                                                              discord.ChannelType.forum],
                                               default_values=[discord.Object(id=c[key])] if c.get(key) else [])
                sel.callback = self.pick(key, title)
                box.add_item(discord.ui.ActionRow(sel))
            box.add_item(gap(True))

            # extras
            box.add_item(discord.ui.Section(T(head("Member's avatar", "Small picture beside the text")),
                                            accessory=toggle(c.get("avatar", True), self.flip("avatar", "Avatar"))))
            box.add_item(discord.ui.Section(T(head("Ping the new member", "They get a notification")),
                                            accessory=toggle(c.get("ping", True), self.flip("ping", "Member Ping"))))
            box.add_item(gap(True))
            if c["enabled"] and not c.get("channel"):
                box.add_item(T("⚠️  Pick a welcome channel, or nothing is sent."))
            box.add_item(discord.ui.ActionRow(
                make_button("Preview", discord.ButtonStyle.primary, self.preview, ui.emoji("cz_spark", "✨")),
                make_button("Send test", discord.ButtonStyle.secondary, self.test, ui.emoji("cz_mail", "📨")),
                make_button("Goodbye · Boost · Invites", discord.ButtonStyle.secondary, self.extras,
                            ui.emoji("cz_boost", "💎")),
                make_button("Reset", discord.ButtonStyle.danger, self.reset, ui.emoji("cz_reset", "🔄"))))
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

        async def done(self, inter, e, f, title, lines, colour=None):
            """After a modal: update the panel, then a small confirmation card."""
            await inter.response.send_message(embed=ui.done_card(e, f, title, lines, inter.user, colour or ui.GREEN),
                                              ephemeral=True)
            await self.refresh()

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

        def flip(self, key, name):
            async def callback(inter):
                c = C(inter.guild.id)
                c[key] = not c.get(key, True)
                save()
                await self.redraw(inter)
                on = c[key]
                await inter.followup.send(embed=ui.done_card(
                    "cz_on" if on else "cz_off", "🟢" if on else "🔴", f"{name} {'On' if on else 'Off'}", [],
                    inter.user, ui.GREEN if on else ui.RED), ephemeral=True)
            return callback

        def pick(self, key, title):
            async def callback(inter):
                values = inter.data.get("values", [])
                c = C(inter.guild.id)
                c[key] = int(values[0]) if values else None
                save()
                await self.redraw(inter)
                await inter.followup.send(embed=ui.done_card("cz_hash", "#️⃣", title, [
                    f"{ui.icon('cz_ok', '✅')}  <#{c[key]}>" if c[key] else f"{ui.icon('cz_off', '🔴')}  Removed"],
                    inter.user), ephemeral=True)
            return callback

        # ---------- actions
        async def extras(self, inter):
            panel = ExtrasPanel(inter.guild)
            await inter.response.send_message(view=panel, ephemeral=True, allowed_mentions=NO_PINGS)

        async def edit_message(self, inter):
            await inter.response.send_modal(MessageModal(self, C(inter.guild.id)))

        async def edit_buttons(self, inter):
            await inter.response.send_modal(ButtonsModal(self, C(inter.guild.id)))

        async def pick_media(self, inter):
            value = inter.data.get("values", ["none"])[0]
            c = C(inter.guild.id)
            if value == "upload":
                return await inter.response.send_modal(UploadModal(self))
            if value == "link":
                return await inter.response.send_modal(LinkModal(self, c))
            c["media_mode"] = "card" if value == "card" else "none"
            save()
            await self.redraw(inter)
            label = next(m[1] for m in MEDIA_MODES if m[0] == value)
            await inter.followup.send(embed=ui.done_card("cz_image", "🖼️", "Welcome Picture Set", [
                f"{ui.icon('cz_ok', '✅')}  `{label}`"], inter.user), ephemeral=True)

        async def preview(self, inter):
            await inter.response.defer(ephemeral=True, thinking=True)
            view, files = await build_message(inter.user, C(inter.guild.id))
            try:
                await inter.followup.send(view=view, files=files, ephemeral=True, allowed_mentions=NO_PINGS)
            except discord.HTTPException:
                view, _ = await build_message(inter.user, C(inter.guild.id), with_media=False)
                await inter.followup.send(view=view, ephemeral=True, allowed_mentions=NO_PINGS)
                await inter.followup.send(embed=ui.error_card(
                    "Discord couldn't load the picture/GIF. Use a direct link or upload the file."), ephemeral=True)

        async def test(self, inter):
            c = C(inter.guild.id)
            channel = inter.guild.get_channel(c.get("channel") or 0)
            if channel is None:
                return await inter.response.send_message(embed=ui.error_card("Pick a welcome channel first."), ephemeral=True)
            await inter.response.defer(ephemeral=True, thinking=True)
            try:
                msg = await send_welcome(channel, inter.user, c, ping=False)
            except (discord.Forbidden, discord.HTTPException) as exc:
                return await inter.followup.send(embed=ui.error_card(f"I can't post in {channel.name}: {exc}"),
                                                 ephemeral=True)
            await inter.followup.send(embed=ui.done_card("cz_mail", "📨", "Test Sent", [
                f"{ui.icon('cz_ok', '✅')}  {msg.jump_url}", "-# Sent with you as the new member"], inter.user),
                ephemeral=True)

        async def reset(self, inter):
            c = C(inter.guild.id)
            keep = {"enabled": c["enabled"], "channel": c["channel"], "rules_channel": c["rules_channel"],
                    "announce_channel": c["announce_channel"]}
            path = media_path(c)
            if path:
                try:
                    os.remove(path)
                except OSError:
                    pass
            c.clear()
            c.update(json.loads(json.dumps(DEFAULTS)))
            c.update(keep)
            save()
            await self.redraw(inter)
            await inter.followup.send(embed=ui.done_card("cz_reset", "🔄", "Welcome Reset", [
                "-# Message, picture and button names are back to default  ·  channels kept"], inter.user),
                ephemeral=True)

    # ---------- leave / boost / invites panel
    class ExtraTextModal(discord.ui.Modal):
        def __init__(self, panel, key, title, tags):
            super().__init__(title=title, timeout=600)
            self.panel, self.key = panel, key
            self.box = discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=1000,
                                            default=C(panel.guild.id)[key])
            self.add_item(discord.ui.Label(text="Message", description=f"Tags: {tags}", component=self.box))

        async def on_submit(self, inter):
            C(inter.guild.id)[self.key] = self.box.value.strip() or DEFAULTS[self.key]
            save()
            await self.panel.redraw(inter)

    class BonusModal(discord.ui.Modal):
        def __init__(self, user_id):
            super().__init__(title="Bonus invites", timeout=300)
            self.user_id = user_id
            self.box = discord.ui.TextInput(max_length=5, placeholder="5  or  -2")
            self.add_item(discord.ui.Label(text="How many?", description="Added to their real invites  ·  minus takes away",
                                           component=self.box))

        async def on_submit(self, inter):
            try:
                n = int(str(self.box.value).strip())
                if not -1000 <= n <= 1000:
                    raise ValueError
            except ValueError:
                return await inter.response.send_message(embed=ui.error_card("Type a number from -1000 to 1000."),
                                                         ephemeral=True)
            c = inv_guild(inter.guild.id)["count"].setdefault(str(self.user_id), {"joins": 0, "left": 0})
            c["bonus"] = c.get("bonus", 0) + n
            inv_save()
            await inter.response.send_message(embed=ui.done_card("cz_mail", "📨", "Bonus Invites", [
                f"{ui.icon('cz_ok', '✅')}  <@{self.user_id}>  {'+' if n >= 0 else ''}{n}  ·  now "
                f"**`{real_invites(inter.guild.id, self.user_id)}`**"], inter.user, ui.GREEN),
                ephemeral=True, allowed_mentions=NO_PINGS)

    EXTRA_HEAD = {None: ("cz_boost", "💎", "GOODBYE · BOOST · INVITES", "more greetings"),
                  "leave": ("cz_leave", "📤", "GOODBYE SETUP", "a message when someone leaves"),
                  "boost": ("cz_boost", "💎", "BOOST SETUP", "a thank-you when someone boosts"),
                  "invites": ("cz_mail", "📨", "INVITE TRACKER", "who invited who")}

    class ExtrasPanel(discord.ui.LayoutView):
        def __init__(self, guild, only=None):
            super().__init__(timeout=900)
            self.guild, self.only = guild, only
            self.build()

        def build(self):
            self.clear_items()
            c = C(self.guild.id)
            box = discord.ui.Container(accent_colour=ui.accent(self.guild) if hasattr(ui, "accent") else ui.BLUE)
            he, hf, ht, hs = EXTRA_HEAD[self.only]
            box.add_item(T(f"## {ui.icon(he, hf)}  {ui.fancy(ht)}\n-# {ui.tiny(hs)}"))
            for key, icon, fb, name, sub_, tags in (
                    ("leave", "cz_leave", "📤", "Goodbye message", "When someone leaves", "{name} {server} {count}"),
                    ("boost", "cz_boost", "💎", "Boost message", "When someone boosts", "{user} {server} {boosts}")):
                if self.only not in (None, key):
                    continue
                box.add_item(gap(True))
                text = c[f"{key}_text"].replace("\n", " ")
                box.add_item(discord.ui.Section(
                    T(f"{ui.icon(icon, fb)}  **{ui.fancy(name)}**\n{sub_}\n> {text[:150]}"),
                    accessory=toggle(c.get(f"{key}_on"), self.flipper(f"{key}_on", name))))
                pick = discord.ui.ChannelSelect(placeholder=f"Channel (empty = welcome channel)…", min_values=0,
                                                max_values=1, channel_types=[discord.ChannelType.text,
                                                                             discord.ChannelType.news],
                                                default_values=[discord.Object(id=c[f"{key}_channel"])]
                                                if c.get(f"{key}_channel") else [])
                pick.callback = self.setter(f"{key}_channel")
                box.add_item(discord.ui.ActionRow(pick))
                box.add_item(discord.ui.ActionRow(make_button(f"Edit {name.lower()}", discord.ButtonStyle.secondary,
                                                              self.editor(f"{key}_text", name, tags),
                                                              ui.emoji("cz_pencil", "✏️"))))
            if self.only not in (None, "invites"):
                self.add_item(box)
                return self
            box.add_item(gap(True))
            box.add_item(discord.ui.Section(
                T(f"{ui.icon('cz_mail', '📨')}  **{ui.fancy('Invite tracker')}**\n"
                  "Remembers who invited who\n"
                  "-# `{inviter}` and `{invites}` work in the welcome message  ·  `/invites` shows the board"),
                accessory=toggle(c.get("invites_on"), self.flipper("invites_on", "Invite Tracker"))))
            log = discord.ui.ChannelSelect(placeholder="Invite log channel (optional)…", min_values=0, max_values=1,
                                           channel_types=[discord.ChannelType.text],
                                           default_values=[discord.Object(id=c["invites_channel"])]
                                           if c.get("invites_channel") else [])
            log.callback = self.setter("invites_channel")
            box.add_item(discord.ui.ActionRow(log))
            bonus = discord.ui.UserSelect(placeholder="➕ Give bonus invites to…", min_values=1, max_values=1)
            bonus.callback = self.bonus_pick
            box.add_item(discord.ui.ActionRow(bonus))
            box.add_item(discord.ui.ActionRow(make_button("Reset all invites", discord.ButtonStyle.danger, self.reset_invites,
                                                          ui.emoji("cz_reset", "🔄"))))
            box.add_item(gap(True))
            box.add_item(T("-# I need **Manage Server** to read invites  ·  a negative bonus takes invites away"))
            self.add_item(box)
            return self

        async def interaction_check(self, inter):
            p = inter.user.guild_permissions
            if inter.user.id == inter.guild.owner_id or p.manage_guild or p.administrator:
                return True
            await inter.response.send_message(embed=ui.error_card("You need Manage Server to use this."), ephemeral=True)
            return False

        async def redraw(self, inter):
            self.build()
            await inter.response.edit_message(view=self, allowed_mentions=NO_PINGS)

        def flipper(self, key, name):
            async def callback(inter):
                c = C(inter.guild.id)
                c[key] = not c.get(key, False)
                save()
                if key == "invites_on" and c[key]:
                    await cache_invites(inter.guild)
                await self.redraw(inter)
            return callback

        def setter(self, key):
            async def callback(inter):
                values = inter.data.get("values", [])
                C(inter.guild.id)[key] = int(values[0]) if values else None
                save()
                await self.redraw(inter)
            return callback

        async def bonus_pick(self, inter):
            values = inter.data.get("values", [])
            if not values:
                return await self.redraw(inter)
            await inter.response.send_modal(BonusModal(int(values[0])))

        async def reset_invites(self, inter):
            g = inv_guild(inter.guild.id)
            g["count"], g["by"] = {}, {}
            inv_save()
            await inter.response.send_message(embed=ui.done_card("cz_reset", "🔄", "Invites Reset", [
                "-# Everyone starts again from 0"], inter.user, ui.RED), ephemeral=True)

        def editor(self, key, name, tags):
            async def callback(inter):
                await inter.response.send_modal(ExtraTextModal(self, key, name, tags))
            return callback

    @app_commands.command(name="invites", description="Who invited the most members (or how many someone invited)")
    @app_commands.describe(member="See one member's invites")
    @app_commands.guild_only()
    async def invites_cmd(inter: discord.Interaction, member: Optional[discord.Member] = None):
        g = inv_guild(inter.guild.id)
        if member is not None:
            n = g["count"].get(str(member.id), {"joins": 0, "left": 0})
            by = g["by"].get(str(member.id))
            lines = [f"{ui.icon('cz_mail', '📨')}  **{ui.fancy(member.display_name[:40])}**", "",
                     f"{ui.icon('cz_ok', '✅')}  Real invites  ›  **`{real_invites(inter.guild.id, member.id)}`**",
                     f"{ui.icon('cz_join', '📥')}  Joined  ›  `{n.get('joins', 0)}`  ·  "
                     f"{ui.icon('cz_leave', '📤')}  Left  ›  `{n.get('left', 0)}`"
                     + (f"  ·  {ui.icon('cz_spark', '✨')}  Bonus  ›  `{n['bonus']}`" if n.get("bonus") else ""),
                     f"{ui.icon('cz_user', '👤')}  Invited by  ›  " + (f"<@{by}>" if by else "unknown")]
            e = discord.Embed(description="\n".join(lines), color=ui.BLUE)
            e.set_thumbnail(url=member.display_avatar.url)
            return await inter.response.send_message(embed=ui.footer(e, "CHILL ZONE  •  Invites"),
                                                     allowed_mentions=NO_PINGS)
        ranked = sorted(((int(uid), real_invites(inter.guild.id, int(uid))) for uid in g["count"]),
                        key=lambda kv: kv[1], reverse=True)
        ranked = [r for r in ranked if r[1] > 0][:10]
        medals = ["🥇", "🥈", "🥉"]
        lines = [f"{medals[i] if i < 3 else f'`{i + 1:>2}.`'}  <@{uid}>  ›  **`{n}`** invites"
                 for i, (uid, n) in enumerate(ranked)]
        body = [f"{ui.icon('cz_crown', '🏆')}  **{ui.fancy('Invite Leaderboard')}**", f"-# {inter.guild.name}", "",
                *(lines or ["-# No tracked invites yet"]),
                "", "-# Real invites = joined minus left"
                + ("" if C(inter.guild.id).get("invites_on") else "  ·  turn the tracker on in /welcome setup")]
        await inter.response.send_message(embed=ui.footer(discord.Embed(description="\n".join(body), color=ui.BLUE),
                                                          "CHILL ZONE  •  Invites"), allowed_mentions=NO_PINGS)

    bot._cz_invites = {"guild": inv_guild, "real": real_invites}   # /stats invites reads these

    welcome_group = app_commands.Group(name="welcome", description="Welcome messages for new members",
                                       guild_only=True, default_permissions=discord.Permissions(manage_guild=True))

    @welcome_group.command(name="setup", description="Open the Welcome Setup panel: message, GIF, rules & announcement buttons")
    async def welcome_setup(inter: discord.Interaction):
        if ui.config_locked(inter):
            return await inter.response.send_message(embed=ui.error_card(ui.LOCKED_TEXT), ephemeral=True)
        p = inter.user.guild_permissions
        if not (inter.user.id == inter.guild.owner_id or p.manage_guild or p.administrator):
            return await inter.response.send_message(embed=ui.error_card("You need Manage Server to use this."), ephemeral=True)
        panel = WelcomePanel(inter.guild)
        sent = await inter.response.send_message(view=panel, allowed_mentions=NO_PINGS)
        panel.message = sent if isinstance(sent, discord.Message) else await inter.original_response()

    # ---------- quick commands (the /welcome setup panel does all of this too)
    def can_set(inter):
        p = inter.user.guild_permissions
        return inter.user.id == inter.guild.owner_id or p.manage_guild or p.administrator

    async def guard(inter):
        if ui.config_locked(inter):
            await inter.response.send_message(embed=ui.error_card(ui.LOCKED_TEXT), ephemeral=True)
            return False
        if not can_set(inter):
            await inter.response.send_message(embed=ui.error_card("You need Manage Server to use this."), ephemeral=True)
            return False
        return True

    async def quick_done(inter, e, f, title, lines, on=True):
        await inter.response.send_message(embed=ui.done_card(e, f, title, lines, inter.user, ui.GREEN if on else ui.RED,
                                                             "CHILL ZONE  •  Greetings"), ephemeral=True,
                                          allowed_mentions=NO_PINGS)

    @welcome_group.command(name="channel", description="Welcome messages: pick the channel and turn them on")
    @app_commands.describe(channel="Where new members are greeted")
    async def w_channel(inter: discord.Interaction, channel: discord.TextChannel):
        if not await guard(inter):
            return
        c = C(inter.guild.id)
        c["channel"], c["enabled"] = channel.id, True
        save()
        await quick_done(inter, "cz_join", "👋", "Welcome On", [f"{ui.icon('cz_ok', '✅')}  New members are greeted in {channel.mention}",
                                                                "-# Edit the message, picture and buttons in `/welcome setup`"])

    @welcome_group.command(name="toggle", description="Turn welcome messages on or off")
    @app_commands.describe(state="on or off")
    async def w_toggle(inter: discord.Interaction, state: Literal["on", "off"]):
        if not await guard(inter):
            return
        c = C(inter.guild.id)
        c["enabled"] = state == "on"
        save()
        note = "" if not c["enabled"] or c.get("channel") else "-# ⚠️ Pick a channel with `/welcome channel`"
        await quick_done(inter, "cz_on" if c["enabled"] else "cz_off", "🟢", f"Welcome {state.title()}", [note], c["enabled"])

    @welcome_group.command(name="test", description="Send a test welcome message with you as the new member")
    async def w_test(inter: discord.Interaction):
        if not await guard(inter):
            return
        c = C(inter.guild.id)
        channel = inter.guild.get_channel(c.get("channel") or 0)
        if channel is None:
            return await inter.response.send_message(embed=ui.error_card("Pick a channel first: `/welcome channel`"), ephemeral=True)
        await inter.response.defer(ephemeral=True)
        msg = await send_welcome(channel, inter.user, c, ping=False)
        await inter.followup.send(embed=ui.done_card("cz_mail", "📨", "Test Sent", [f"{ui.icon('cz_ok', '✅')}  {msg.jump_url}"],
                                                     inter.user), ephemeral=True)

    @welcome_group.command(name="leave", description="Goodbye message when someone leaves")
    @app_commands.describe(state="on or off", channel="Where to post it (default: the welcome channel)")
    async def w_leave(inter: discord.Interaction, state: Literal["on", "off"], channel: Optional[discord.TextChannel] = None):
        if not await guard(inter):
            return
        c = C(inter.guild.id)
        c["leave_on"] = state == "on"
        if channel:
            c["leave_channel"] = channel.id
        save()
        where = inter.guild.get_channel(c.get("leave_channel") or c.get("channel") or 0)
        await quick_done(inter, "cz_leave", "👋", f"Leave Message {state.title()}",
                         [f"{ui.icon('cz_hash', '#️⃣')}  {where.mention if where else 'no channel yet'}",
                          f"-# {c['leave_text'][:150]}"], c["leave_on"])

    @welcome_group.command(name="boost", description="Thank-you message when someone boosts")
    @app_commands.describe(state="on or off", channel="Where to post it (default: the welcome channel)")
    async def w_boost(inter: discord.Interaction, state: Literal["on", "off"], channel: Optional[discord.TextChannel] = None):
        if not await guard(inter):
            return
        c = C(inter.guild.id)
        c["boost_on"] = state == "on"
        if channel:
            c["boost_channel"] = channel.id
        save()
        where = inter.guild.get_channel(c.get("boost_channel") or c.get("channel") or 0)
        await quick_done(inter, "cz_boost", "💎", f"Boost Message {state.title()}",
                         [f"{ui.icon('cz_hash', '#️⃣')}  {where.mention if where else 'no channel yet'}",
                          f"-# {c['boost_text'][:150]}"], c["boost_on"])

    @welcome_group.command(name="invitetracker", description="Track who invited who ({inviter} in the welcome message)")
    @app_commands.describe(state="on or off", log="Channel that shows who invited each new member (optional)")
    async def w_invites(inter: discord.Interaction, state: Literal["on", "off"], log: Optional[discord.TextChannel] = None):
        if not await guard(inter):
            return
        c = C(inter.guild.id)
        c["invites_on"] = state == "on"
        if log:
            c["invites_channel"] = log.id
        save()
        if c["invites_on"]:
            await cache_invites(inter.guild)
        await quick_done(inter, "cz_mail", "📨", f"Invite Tracker {state.title()}",
                         [f"{ui.icon('cz_hash', '#️⃣')}  Log  ›  {log.mention if log else 'none'}",
                          "-# Leaderboard: `/stats invites`  ·  needs my Manage Server permission"], c["invites_on"])

    @welcome_group.command(name="status", description="All greetings at a glance")
    async def w_status(inter: discord.Interaction):
        c = C(inter.guild.id)
        ch = lambda key: (inter.guild.get_channel(c.get(key) or 0) or inter.guild.get_channel(c.get("channel") or 0))
        rows = [("cz_join", "👋", "Welcome", c["enabled"], inter.guild.get_channel(c.get("channel") or 0)),
                ("cz_leave", "📤", "Leave", c.get("leave_on"), ch("leave_channel")),
                ("cz_boost", "💎", "Boost", c.get("boost_on"), ch("boost_channel")),
                ("cz_mail", "📨", "Invite tracker", c.get("invites_on"), inter.guild.get_channel(c.get("invites_channel") or 0))]
        lines = [f"{ui.icon('cz_join', '👋')}  **{ui.fancy('Greetings')}**", ""]
        lines += [f"{ui.icon(e, f)}  **{name}**  ›  {'🟢 ON' if on else '🔴 OFF'}" + (f"  ·  {where.mention}" if where else "")
                  for e, f, name, on, where in rows]
        lines += ["", "-# Full editor: `/welcome setup`  ·  bump reminder: `/bump setup`"]
        await inter.response.send_message(embed=ui.footer(discord.Embed(description="\n".join(lines), color=ui.BLUE),
                                                          "CHILL ZONE  •  Greetings"), ephemeral=True, allowed_mentions=NO_PINGS)

    async def open_extra(inter, only):
        if not await guard(inter):
            return
        await inter.response.send_message(view=ExtrasPanel(inter.guild, only), allowed_mentions=NO_PINGS)

    goodbye_group = app_commands.Group(name="goodbye", description="Goodbye message when someone leaves", guild_only=True,
                                       default_permissions=discord.Permissions(manage_guild=True))

    @goodbye_group.command(name="setup", description="Goodbye message: on/off, channel and text")
    async def goodbye_setup(inter: discord.Interaction):
        await open_extra(inter, "leave")

    boost_group = app_commands.Group(name="boost", description="Thank-you message when someone boosts", guild_only=True,
                                     default_permissions=discord.Permissions(manage_guild=True))

    @boost_group.command(name="setup", description="Boost message: on/off, channel and text")
    async def boost_setup(inter: discord.Interaction):
        await open_extra(inter, "boost")

    @app_commands.command(name="invitetracker", description="Invite tracker: on/off, invite log, bonus invites")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    async def invitetracker(inter: discord.Interaction):
        await open_extra(inter, "invites")

    bot.tree.add_command(welcome_group)
    bot.tree.add_command(goodbye_group)
    bot.tree.add_command(boost_group)
    bot.tree.add_command(invitetracker)
    print("👋 CHILL ZONE Welcome Setup loaded.")
