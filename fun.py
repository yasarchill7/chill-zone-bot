"""CHILL ZONE Fun & Games: games, love & marriage, and action GIFs. Three commands, everything inside.

bot.py loads it with:
    import fun
    fun.setup_fun(bot)

/game  tictactoe · connect4 · rps · memory · battleship · snakeladder · quizbattle · trivia · guess · scramble ·
       hangman · wordchain · typerace · minesweeper · 2048 · blackjack · higherlower · reaction · slots · leaderboard
/fun   tod · truth · dare · nhie · mostlikely · wyr · roast · fortune · 8ball · coinflip · dice · ship · rate · joke · avatar
/meme  Tamil memes, with an auto-post timer
/love  propose · marry · divorce · breakup · date · crush · flirt · compliment · gift · anniversary · profile · kiss · cuddle · handhold · blowkiss · carry · feed · peck
/act   hug · pat · poke · slap · highfive · wave · bite · tickle · bonk · punch · kick · yeet · cry · dance · laugh ·
       blush · sleep · smile · wink · facepalm · shrug · thumbsup · salute · tableflip · run
Game points, relationships and action counts are saved per server in fun.json.
Action GIFs come from nekos.best (free, no key). If it can't be reached, the card is sent without a GIF.
"""
import asyncio
import hashlib
import io
import json
import os
import random
import re
import time
from typing import Optional

import aiohttp
import discord
from discord import app_commands

import cz_ui
import fun_neon

ui = fun_neon.UI()          # same as cz_ui, but every card it builds comes out neon

DATA_FILE = "fun.json"
NO_PINGS = discord.AllowedMentions.none()
PINK = discord.Colour.from_rgb(255, 92, 170)
PURPLE = discord.Colour.from_rgb(150, 100, 255)
GOLD = discord.Colour.from_rgb(255, 190, 40)
GIF_API = "https://nekos.best/api/v2/{}"

_bot = None
data = {}
_session = None
_busy_channels = set()          # one word game (guess / scramble / hangman / typerace / trivia) per channel


# ================================================================ storage =====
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
            json.dump(data, f, indent=1, ensure_ascii=False)
        os.replace(tmp, DATA_FILE)
    except OSError as exc:
        print(f"[fun] couldn't save: {exc}")


def gdata(guild_id):
    g = data.setdefault(str(guild_id), {})
    g.setdefault("points", {})          # user -> {"pts", "wins", "played"}
    g.setdefault("rel", {})             # user -> {"with", "type": dating|married, "since", "dates"}
    g.setdefault("acts", {})            # user -> {action: count given}
    return g


def add_points(guild_id, user_id, pts, win=True):
    p = gdata(guild_id)["points"].setdefault(str(user_id), {"pts": 0, "wins": 0, "played": 0})
    p["pts"] += pts
    p["played"] += 1
    if win:
        p["wins"] += 1
    _save()
    return p["pts"]


def played(guild_id, *user_ids):
    for uid in user_ids:
        gdata(guild_id)["points"].setdefault(str(uid), {"pts": 0, "wins": 0, "played": 0})["played"] += 1
    _save()


# ================================================================ helpers =====
def title(icon_name, fallback, text):
    return f"{ui.icon(icon_name, fallback)}  **{ui.fancy(text.upper())}**"


def make_embed(lines, colour=PURPLE, foot="Fun & Games"):
    e = fun_neon.NeonEmbed(description="\n".join(l for l in lines if l is not None)[:4000], color=colour)
    return ui.footer(e, f"CHILL ZONE  •  {foot}")


async def fail(inter, text):
    kwargs = {"embed": ui.error_card(text), "ephemeral": True}
    try:
        if inter.response.is_done():
            await inter.followup.send(**kwargs)
        else:
            await inter.response.send_message(**kwargs)
    except discord.HTTPException:
        pass


def stable_number(*parts, mod=101):
    raw = "|".join(str(p) for p in parts).lower().encode("utf-8")
    return int(hashlib.sha256(raw).hexdigest(), 16) % mod


def bar(percent, width=10):
    full = round(width * percent / 100)
    return "█" * full + "░" * (width - full)


async def http_json(url):
    global _session
    if _session is None or _session.closed:
        _session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6))
    async with _session.get(url) as r:
        return await r.json(content_type=None)


async def gif(kind):
    try:
        js = await http_json(GIF_API.format(kind))
        return js["results"][0]["url"]
    except Exception:
        return None


def check_opponent(inter, member):
    if member is None:
        return None
    if member.id == inter.user.id:
        return "You can't play against yourself 😅"
    if member.bot and member.id != _bot.user.id:
        return "Pick a real member, or me!"
    return None


# ================================================================ INVITES =====
class Invite(discord.ui.View):
    """Ask the opponent first. start(inter) is called with the accepting interaction."""
    def __init__(self, host, guest, game_name, start):
        super().__init__(timeout=60)
        self.host, self.guest, self.game_name, self.start, self.message = host, guest, game_name, start, None

    @discord.ui.button(label="Accept", style=discord.ButtonStyle.success, emoji="✅")
    async def accept(self, inter, button):
        if inter.user.id != self.guest.id:
            return await fail(inter, f"Only {self.guest.display_name} can accept this.")
        self.stop()
        await self.start(inter)

    @discord.ui.button(label="Decline", style=discord.ButtonStyle.danger, emoji="❌")
    async def decline(self, inter, button):
        if inter.user.id not in (self.guest.id, self.host.id):
            return await fail(inter, "This invite isn't for you.")
        self.stop()
        who = "cancelled" if inter.user.id == self.host.id else "declined"
        await inter.response.edit_message(content=None, embed=make_embed([title("cz_x", "❌", self.game_name), "",
                                                            f"{ui.icon('cz_x', '❌')}  **{inter.user.display_name}** {who} the game"], ui.RED),
                                          view=None)

    async def on_timeout(self):
        if self.message:
            try:
                await self.message.edit(content=None, embed=make_embed([title("cz_timer", "⏰", self.game_name), "",
                                                          f"{ui.icon('cz_timer', '⏰')}  **{self.guest.display_name}** didn't answer in time"], ui.RED),
                                        view=None)
            except discord.HTTPException:
                pass


async def challenge(inter, opponent, game_name, icon, start):
    """Invite a member, or start right away against the bot."""
    if opponent.id == _bot.user.id:
        return await start(inter)
    view = Invite(inter.user, opponent, game_name, start)
    await inter.response.send_message(
        content=opponent.mention,
        embed=make_embed([title(icon[0], icon[1], game_name), "-# New challenge", "",
                          f"{ui.icon('cz_sword', '⚔️')}  **Challenger**  ›  {inter.user.mention}",
                          f"{ui.icon('cz_target', '🎯')}  **Opponent**  ›  {opponent.mention}",
                          f"{ui.icon('cz_timer', '⏰')}  **Answer within**  ›  60 seconds", "",
                          f"-# {opponent.display_name}, press Accept to play"]),
        view=view, allowed_mentions=discord.AllowedMentions(users=[opponent]))
    view.message = await inter.original_response()


async def show(inter, embed, view):
    """Edit the invite into the game, or send a fresh message when playing the bot."""
    if isinstance(inter.message, discord.Message) and not inter.response.is_done() and inter.type == discord.InteractionType.component:
        await inter.response.edit_message(content=None, embed=embed, view=view)
        view.message = inter.message
    else:
        await inter.response.send_message(embed=embed, view=view)
        view.message = await inter.original_response()


# ============================================================ TIC TAC TOE =====
LINES = [(0, 1, 2), (3, 4, 5), (6, 7, 8), (0, 3, 6), (1, 4, 7), (2, 5, 8), (0, 4, 8), (2, 4, 6)]


def ttt_winner(b):
    for a, c, d in LINES:
        if b[a] and b[a] == b[c] == b[d]:
            return b[a], (a, c, d)
    return (None, None) if "" in b else ("draw", None)


def ttt_best(b, me, you):
    """Perfect-play move for the bot (minimax)."""
    def score(board, turn):
        w, _ = ttt_winner(board)
        if w == me:
            return 1
        if w == you:
            return -1
        if w == "draw":
            return 0
        vals = []
        for i in range(9):
            if not board[i]:
                board[i] = turn
                vals.append(score(board, you if turn == me else me))
                board[i] = ""
        return max(vals) if turn == me else min(vals)
    best, moves = -2, []
    for i in range(9):
        if not b[i]:
            b[i] = me
            s = score(b, you)
            b[i] = ""
            if s > best:
                best, moves = s, [i]
            elif s == best:
                moves.append(i)
    return random.choice(moves)


class TicTacToe(discord.ui.View):
    MARK = {"X": "❌", "O": "⭕"}

    def __init__(self, guild_id, p1, p2):
        super().__init__(timeout=300)
        self.guild_id, self.players, self.turn = guild_id, [p1, p2], 0
        self.board, self.message, self.done, self.win_line = [""] * 9, None, False, None
        for i in range(9):
            b = discord.ui.Button(label="\u200b", style=discord.ButtonStyle.secondary, row=i // 3)
            b.callback = self.press(i)
            self.add_item(b)

    @property
    def vs_bot(self):
        return self.players[1].id == _bot.user.id

    def embed(self, status):
        p1, p2 = self.players
        return make_embed([title("cz_spark", "🎮", "Tic Tac Toe"), "",
                           f"❌  **{p1.display_name}**   vs   ⭕  **{p2.display_name}**", "", status])

    def refresh(self):
        for i, b in enumerate(self.children):
            mark = self.board[i]
            b.label = "\u200b" if not mark else None
            b.emoji = self.MARK[mark] if mark else None
            b.disabled = bool(mark) or self.done
            b.style = (discord.ButtonStyle.success if self.win_line and i in self.win_line
                       else discord.ButtonStyle.primary if mark == "X" else
                       discord.ButtonStyle.danger if mark == "O" else discord.ButtonStyle.secondary)

    def status(self):
        w, line = ttt_winner(self.board)
        if w is None:
            p = self.players[self.turn]
            return f"{ui.icon('cz_timer', '🎯')}  Turn  ›  **{p.display_name}**  {'❌' if self.turn == 0 else '⭕'}"
        self.done, self.win_line = True, line
        self.stop()
        if w == "draw":
            played(self.guild_id, *[p.id for p in self.players if not p.bot])
            return f"{ui.icon('cz_info', '🤝')}  **It's a draw!**"
        winner = self.players[0 if w == "X" else 1]
        loser = self.players[1 if w == "X" else 0]
        if not winner.bot:
            pts = add_points(self.guild_id, winner.id, 5 if self.vs_bot else 15)
            if not loser.bot:
                played(self.guild_id, loser.id)
            return f"{ui.icon('cz_crown', '🏆')}  **{winner.display_name} wins!**  ·  `+{5 if self.vs_bot else 15}` points  ·  total `{pts}`"
        played(self.guild_id, loser.id)
        return f"{ui.icon('cz_robot', '🤖')}  **I win!** Better luck next time, {loser.display_name} 😎"

    def press(self, i):
        async def callback(inter):
            if inter.user.id != self.players[self.turn].id:
                who = self.players[self.turn].display_name
                return await fail(inter, f"It's {who}'s turn." if inter.user in self.players else "You're not in this game.")
            self.board[i] = "X" if self.turn == 0 else "O"
            self.turn ^= 1
            text = self.status()
            if not self.done and self.vs_bot:
                self.board[ttt_best(self.board, "O", "X")] = "O"
                self.turn = 0
                text = self.status()
            self.refresh()
            await inter.response.edit_message(embed=self.embed(text), view=self)
        return callback

    async def on_timeout(self):
        if not self.done and self.message:
            self.done = True
            self.refresh()
            try:
                await self.message.edit(embed=self.embed(f"{ui.icon('cz_timer', '⏰')}  Game over: nobody moved for 5 minutes"),
                                        view=self)
            except discord.HTTPException:
                pass


# ============================================================== CONNECT 4 =====
ROWS, COLS = 6, 7
DISC = {0: "⚫", 1: "🔴", 2: "🟡"}
NUMS = "1️⃣2️⃣3️⃣4️⃣5️⃣6️⃣7️⃣"


def c4_drop(board, col, who):
    for r in range(ROWS - 1, -1, -1):
        if board[r][col] == 0:
            board[r][col] = who
            return r
    return None


def c4_win(board, who):
    for r in range(ROWS):
        for c in range(COLS):
            for dr, dc in ((0, 1), (1, 0), (1, 1), (1, -1)):
                cells = [(r + dr * k, c + dc * k) for k in range(4)]
                if all(0 <= rr < ROWS and 0 <= cc < COLS and board[rr][cc] == who for rr, cc in cells):
                    return cells
    return None


def c4_bot(board):
    free = [c for c in range(COLS) if board[0][c] == 0]
    for who in (2, 1):                         # win if I can, else block
        for c in free:
            test = [row[:] for row in board]
            c4_drop(test, c, who)
            if c4_win(test, who):
                return c
    safe = []
    for c in free:                             # don't give the player a winning spot on top
        test = [row[:] for row in board]
        c4_drop(test, c, 2)
        if not any(c4_win(_after(test, c2, 1), 1) for c2 in range(COLS) if test[0][c2] == 0):
            safe.append(c)
    pool = safe or free
    return min(pool, key=lambda c: (abs(3 - c), random.random()))


def _after(board, col, who):
    test = [row[:] for row in board]
    c4_drop(test, col, who)
    return test


class ConnectFour(discord.ui.View):
    def __init__(self, guild_id, p1, p2):
        super().__init__(timeout=600)
        self.guild_id, self.players, self.turn = guild_id, [p1, p2], 0
        self.board = [[0] * COLS for _ in range(ROWS)]
        self.message, self.done, self.win_cells = None, False, None
        for c in range(COLS):
            b = discord.ui.Button(label=str(c + 1), style=discord.ButtonStyle.secondary, row=0 if c < 4 else 1)
            b.callback = self.press(c)
            self.add_item(b)

    @property
    def vs_bot(self):
        return self.players[1].id == _bot.user.id

    def grid(self):
        rows = []
        for r in range(ROWS):
            rows.append("".join("🟢" if self.win_cells and (r, c) in self.win_cells else DISC[self.board[r][c]]
                                for c in range(COLS)))
        return "\n".join(rows)

    def embed(self, status):
        p1, p2 = self.players
        return make_embed([title("cz_spark", "🎮", "Connect Four"), "",
                           f"🔴  **{p1.display_name}**   vs   🟡  **{p2.display_name}**", "", self.grid(), "", status])

    def refresh(self):
        for c, b in enumerate(self.children):
            b.disabled = self.done or self.board[0][c] != 0

    def after_move(self, who):
        cells = c4_win(self.board, who)
        if cells:
            self.done, self.win_cells = True, cells
            self.stop()
            winner, loser = self.players[who - 1], self.players[2 - who]
            if winner.bot:
                played(self.guild_id, loser.id)
                return f"{ui.icon('cz_robot', '🤖')}  **I win!** Four in a row 😎"
            pts = add_points(self.guild_id, winner.id, 5 if self.vs_bot else 15)
            if not loser.bot:
                played(self.guild_id, loser.id)
            return f"{ui.icon('cz_crown', '🏆')}  **{winner.display_name} wins!**  ·  `+{5 if self.vs_bot else 15}` points  ·  total `{pts}`"
        if all(self.board[0][c] for c in range(COLS)):
            self.done = True
            self.stop()
            played(self.guild_id, *[p.id for p in self.players if not p.bot])
            return f"{ui.icon('cz_info', '🤝')}  **Board full: it's a draw!**"
        return None

    def press(self, col):
        async def callback(inter):
            if inter.user.id != self.players[self.turn].id:
                who = self.players[self.turn].display_name
                return await fail(inter, f"It's {who}'s turn." if inter.user in self.players else "You're not in this game.")
            c4_drop(self.board, col, self.turn + 1)
            text = self.after_move(self.turn + 1)
            self.turn ^= 1
            if text is None and self.vs_bot:
                c4_drop(self.board, c4_bot(self.board), 2)
                text = self.after_move(2)
                self.turn = 0
            if text is None:
                p = self.players[self.turn]
                text = f"{ui.icon('cz_timer', '🎯')}  Turn  ›  **{p.display_name}**  {'🔴' if self.turn == 0 else '🟡'}"
            self.refresh()
            await inter.response.edit_message(embed=self.embed(text), view=self)
        return callback

    async def on_timeout(self):
        if not self.done and self.message:
            self.done = True
            self.refresh()
            try:
                await self.message.edit(embed=self.embed(f"{ui.icon('cz_timer', '⏰')}  Game over: nobody moved for 10 minutes"),
                                        view=self)
            except discord.HTTPException:
                pass


# ==================================================== ROCK PAPER SCISSORS =====
RPS = {"rock": ("✊", "Rock"), "paper": ("✋", "Paper"), "scissors": ("✌️", "Scissors")}
BEATS = {"rock": "scissors", "paper": "rock", "scissors": "paper"}


class RockPaperScissors(discord.ui.View):
    def __init__(self, guild_id, p1, p2):
        super().__init__(timeout=120)
        self.guild_id, self.players, self.picks, self.message, self.done = guild_id, [p1, p2], {}, None, False
        if p2.id == _bot.user.id:
            self.picks[p2.id] = random.choice(list(RPS))
        for key, (emo, name) in RPS.items():
            b = discord.ui.Button(label=name, emoji=emo, style=discord.ButtonStyle.secondary)
            b.callback = self.pick(key)
            self.add_item(b)

    def embed(self, status):
        p1, p2 = self.players
        marks = [("✅ ready" if p.id in self.picks else "⏳ choosing") for p in self.players]
        return make_embed([title("cz_spark", "✊", "Rock Paper Scissors"), "",
                           f"**{p1.display_name}**  ·  {marks[0]}", f"**{p2.display_name}**  ·  {marks[1]}", "", status])

    def pick(self, key):
        async def callback(inter):
            if inter.user not in self.players:
                return await fail(inter, "You're not in this game.")
            if inter.user.id in self.picks:
                return await fail(inter, "You already picked. Wait for the other player.")
            self.picks[inter.user.id] = key
            if len(self.picks) < 2:
                await inter.response.edit_message(embed=self.embed("-# Picks are secret until both choose"), view=self)
                return await inter.followup.send(fun_neon.neon(f"You picked {RPS[key][0]} **{RPS[key][1]}** 🤫"), ephemeral=True)
            self.done = True
            self.stop()
            p1, p2 = self.players
            a, b = self.picks[p1.id], self.picks[p2.id]
            reveal = f"{RPS[a][0]}  **{RPS[a][1]}**   vs   {RPS[b][0]}  **{RPS[b][1]}**"
            if a == b:
                played(self.guild_id, *[p.id for p in self.players if not p.bot])
                result = f"{ui.icon('cz_info', '🤝')}  **Draw!**"
            else:
                winner, loser = (p1, p2) if BEATS[a] == b else (p2, p1)
                if winner.bot:
                    played(self.guild_id, loser.id)
                    result = f"{ui.icon('cz_robot', '🤖')}  **I win!** 😎"
                else:
                    vs_bot = p2.id == _bot.user.id
                    pts = add_points(self.guild_id, winner.id, 3 if vs_bot else 10)
                    if not loser.bot:
                        played(self.guild_id, loser.id)
                    result = f"{ui.icon('cz_crown', '🏆')}  **{winner.display_name} wins!**  ·  `+{3 if vs_bot else 10}`  ·  total `{pts}`"
            for item in self.children:
                item.disabled = True
            await inter.response.edit_message(embed=self.embed(reveal + "\n\n" + result), view=self)
        return callback


# ================================================================= TRIVIA =====
TRIVIA = [   # question, options, correct index, topic
    ("Who composed the music for the film *Roja* (1992)?", ["Ilaiyaraaja", "A. R. Rahman", "Harris Jayaraj", "Yuvan Shankar Raja"], 1, "Cinema"),
    ("Which actor is called **Ulaganayagan**?", ["Rajinikanth", "Kamal Haasan", "Vijay", "Ajith Kumar"], 1, "Cinema"),
    ("Which actor is known as **Thalapathy**?", ["Suriya", "Vijay", "Dhanush", "Vikram"], 1, "Cinema"),
    ("Who directed *Vikram* (2022)?", ["Atlee", "Lokesh Kanagaraj", "Nelson", "Vetrimaaran"], 1, "Cinema"),
    ("Who sang *Why This Kolaveri Di*?", ["Anirudh", "Dhanush", "Sid Sriram", "Benny Dayal"], 1, "Cinema"),
    ("Anirudh Ravichander made his debut as a composer with which film?", ["3", "Kaththi", "Maari", "Vedalam"], 0, "Cinema"),
    ("Which composer is called **Isaignani**?", ["M. S. Viswanathan", "A. R. Rahman", "Ilaiyaraaja", "Deva"], 2, "Cinema"),
    ("A. R. Rahman won his two Oscars for which film?", ["Lagaan", "Slumdog Millionaire", "Roja", "127 Hours"], 1, "Cinema"),
    ("*Naatu Naatu* won the Oscar for Best Original Song. Which film is it from?", ["Baahubali 2", "Pushpa", "RRR", "KGF 2"], 2, "Cinema"),
    ("Who directed the *Baahubali* films?", ["S. S. Rajamouli", "Shankar", "Prashanth Neel", "Mani Ratnam"], 0, "Cinema"),
    ("Who directed the *Ponniyin Selvan* films?", ["Shankar", "Mani Ratnam", "Gautham Menon", "Bala"], 1, "Cinema"),
    ("Who wrote the novel *Ponniyin Selvan*?", ["Kalki Krishnamurthy", "Sujatha", "Jayakanthan", "Bharathiyar"], 0, "Tamil"),
    ("Who wrote the **Thirukkural**?", ["Kambar", "Thiruvalluvar", "Avvaiyar", "Ilango Adigal"], 1, "Tamil"),
    ("How many kurals are in the Thirukkural?", ["1000", "1330", "1200", "1500"], 1, "Tamil"),
    ("The Meenakshi Amman Temple is in which city?", ["Thanjavur", "Madurai", "Trichy", "Kanchipuram"], 1, "Tamil"),
    ("Marina Beach is in which city?", ["Chennai", "Puducherry", "Kanyakumari", "Rameswaram"], 0, "Tamil"),
    ("Dr. A. P. J. Abdul Kalam was born in which town?", ["Madurai", "Rameswaram", "Thoothukudi", "Nagercoil"], 1, "Tamil"),
    ("Who is called the **Missile Man of India**?", ["Vikram Sarabhai", "Homi Bhabha", "A. P. J. Abdul Kalam", "C. V. Raman"], 2, "India"),
    ("Who was the first Indian to travel to space?", ["Kalpana Chawla", "Rakesh Sharma", "Sunita Williams", "Ravish Malhotra"], 1, "India"),
    ("What is India's national animal?", ["Lion", "Elephant", "Bengal Tiger", "Peacock"], 2, "India"),
    ("In which year did India win its first Cricket World Cup?", ["1975", "1983", "1987", "2011"], 1, "Cricket"),
    ("Where was the 2011 Cricket World Cup final played?", ["Eden Gardens", "Chepauk", "Wankhede Stadium", "Feroz Shah Kotla"], 2, "Cricket"),
    ("Which cricketer is called **Captain Cool**?", ["Virat Kohli", "MS Dhoni", "Rohit Sharma", "Sourav Ganguly"], 1, "Cricket"),
    ("How many international centuries did Sachin Tendulkar score?", ["99", "100", "101", "89"], 1, "Cricket"),
    ("How many IPL titles have Chennai Super Kings won (up to 2023)?", ["3", "4", "5", "6"], 2, "Cricket"),
    ("Viswanathan Anand is a world champion in which sport?", ["Carrom", "Chess", "Tennis", "Badminton"], 1, "Sports"),
    ("Which is the largest planet in our solar system?", ["Saturn", "Jupiter", "Neptune", "Earth"], 1, "Science"),
    ("Which is the hottest planet in our solar system?", ["Mercury", "Venus", "Mars", "Jupiter"], 1, "Science"),
    ("What is the chemical symbol for gold?", ["Ag", "Go", "Au", "Gd"], 2, "Science"),
    ("How many bones does an adult human have?", ["206", "212", "198", "250"], 0, "Science"),
    ("Which gas do plants take in from the air?", ["Oxygen", "Nitrogen", "Carbon dioxide", "Hydrogen"], 2, "Science"),
    ("What is the fastest land animal?", ["Lion", "Cheetah", "Horse", "Leopard"], 1, "Science"),
    ("What is the smallest prime number?", ["0", "1", "2", "3"], 2, "Maths"),
    ("How many days are in a leap year?", ["364", "365", "366", "367"], 2, "General"),
    ("How many continents are there?", ["5", "6", "7", "8"], 2, "General"),
    ("Who painted the *Mona Lisa*?", ["Picasso", "Van Gogh", "Leonardo da Vinci", "Michelangelo"], 2, "General"),
    ("Which river is the longest in India?", ["Godavari", "Ganga", "Kaveri", "Yamuna"], 1, "India"),
    ("The Kaveri river flows into which sea?", ["Arabian Sea", "Bay of Bengal", "Indian Ocean", "Red Sea"], 1, "Tamil"),
    ("What is the capital of Tamil Nadu?", ["Coimbatore", "Madurai", "Chennai", "Salem"], 2, "Tamil"),
    ("Water's chemical formula is…", ["CO2", "H2O", "O2", "NaCl"], 1, "Science"),
]
LETTERS = "ABCD"


class TriviaView(discord.ui.View):
    def __init__(self, guild_id, q):
        super().__init__(timeout=None)
        self.guild_id, self.q, self.answers, self.message = guild_id, q, {}, None
        for i, opt in enumerate(q[1]):
            b = discord.ui.Button(label=f"{LETTERS[i]}  ·  {opt}"[:80], style=discord.ButtonStyle.secondary, row=i // 2)
            b.callback = self.answer(i)
            self.add_item(b)

    def answer(self, i):
        async def callback(inter):
            if inter.user.id in self.answers:
                return await fail(inter, "You already answered.")
            self.answers[inter.user.id] = (i, time.monotonic())
            await inter.response.send_message(fun_neon.neon(f"Locked in **{LETTERS[i]}** 🔒"), ephemeral=True)
        return callback


async def run_trivia(inter):
    q = random.choice(TRIVIA)
    view = TriviaView(inter.guild.id, q)
    end = int(time.time()) + 20
    lines = [title("cz_bio", "🧠", f"Trivia  ·  {q[3]}"), "", f"### {q[0]}", ""]
    lines += [f"**{LETTERS[i]}**  ›  {opt}" for i, opt in enumerate(q[1])]
    lines += ["", f"{ui.icon('cz_timer', '⏰')}  Answer <t:{end}:R>  ·  everyone can play  ·  `+10` points"]
    await inter.response.send_message(embed=make_embed(lines, GOLD), view=view)
    msg = await inter.original_response()
    await asyncio.sleep(20)
    view.stop()
    right = [uid for uid, (a, _) in sorted(view.answers.items(), key=lambda kv: kv[1][1]) if a == q[2]]
    for item in view.children:
        item.disabled = True
        idx = LETTERS.index(item.label[0])
        item.style = discord.ButtonStyle.success if idx == q[2] else discord.ButtonStyle.secondary
    for uid in view.answers:
        if uid in right:
            add_points(inter.guild.id, uid, 10)
        else:
            played(inter.guild.id, uid)
    first = f"  ·  ⚡ fastest: <@{right[0]}>" if right else ""
    result = lines[:-1] + [f"{ui.icon('cz_ok', '✅')}  Answer  ›  **{LETTERS[q[2]]}  ·  {q[1][q[2]]}**",
                           f"{ui.icon('cz_crown', '🏆')}  Correct  ›  " + (" ".join(f"<@{u}>" for u in right[:15]) or "nobody 😅") + first,
                           f"-# {len(view.answers)} answered"]
    try:
        await msg.edit(embed=make_embed(result, ui.GREEN), view=view, allowed_mentions=NO_PINGS)
    except discord.HTTPException:
        pass


# ======================================================== WORD GAME BASE =====
WORDS = ["apple", "banana", "guitar", "planet", "rocket", "pillow", "candle", "dragon", "jungle", "laptop", "monkey",
         "orange", "pencil", "rabbit", "silver", "spider", "tomato", "window", "garden", "island", "mirror", "puzzle",
         "camera", "bottle", "butter", "castle", "cheese", "cookie", "doctor", "engine", "finger", "forest", "hammer",
         "helmet", "jacket", "kitten", "ladder", "lemon", "magnet", "market", "needle", "number", "parrot", "pepper",
         "pirate", "pocket", "police", "rainbow", "school", "shadow", "summer", "ticket", "tunnel", "turtle", "wallet",
         "winter", "biryani", "cricket", "coffee", "temple", "elephant", "chennai", "madurai", "mango", "coconut",
         "festival", "monsoon", "peacock", "diamond", "thunder", "volcano", "penguin", "chocolate", "football",
         "keyboard", "dolphin", "sunflower", "airport", "blanket", "teacher"]
SENTENCES = [
    "the quick brown fox jumps over the lazy dog",
    "chill zone is the best place to hang out",
    "a cup of filter coffee makes every morning better",
    "practice every day and you will get faster",
    "the rain started just as the movie ended",
    "never stop learning new things in life",
    "my friends and i played cricket until sunset",
    "music sounds better with good friends around",
    "keep calm and type as fast as you can",
    "the stars look brighter from the beach at night",
    "hot biryani on a cold rainy evening is perfect",
    "small steps every day lead to big results",
    "the train was late but the view was worth it",
    "good things take time so be patient",
    "she found the old photo hidden inside the book",
]


class AnswerModal(discord.ui.Modal):
    def __init__(self, game, label, max_length=40):
        super().__init__(title=game.name, timeout=120)
        self.game = game
        self.box = discord.ui.TextInput(max_length=max_length)
        self.add_item(discord.ui.Label(text=label, component=self.box))

    async def on_submit(self, inter):
        await self.game.submit(inter, (self.box.value or "").strip())


class WordGame(discord.ui.View):
    name = "Game"
    seconds = 120

    def __init__(self, inter):
        super().__init__(timeout=self.seconds)
        self.guild_id, self.channel_id, self.host = inter.guild.id, inter.channel.id, inter.user
        self.message, self.done = None, False

    async def finish(self, inter=None):
        self.done = True
        self.stop()
        _busy_channels.discard(self.channel_id)
        for item in self.children:
            item.disabled = True
        if inter is not None:
            await inter.response.edit_message(embed=self.embed(), view=self)
        elif self.message:
            try:
                await self.message.edit(embed=self.embed(), view=self)
            except discord.HTTPException:
                pass

    async def on_timeout(self):
        if not self.done:
            self.timed_out = True
            await self.finish()


# ============================================================ GUESS NUMBER =====
class GuessNumber(WordGame):
    name, seconds = "Guess the Number", 180

    def __init__(self, inter):
        super().__init__(inter)
        self.number, self.tries, self.history, self.winner = random.randint(1, 100), 8, [], None
        b = discord.ui.Button(label="Guess", emoji="🔢", style=discord.ButtonStyle.primary)

        async def open_box(i):
            await i.response.send_modal(AnswerModal(self, "Your number (1-100)", 3))
        b.callback = open_box
        self.add_item(b)

    def embed(self):
        lines = [title("cz_gauge", "🔢", "Guess the Number"), "", "I picked a number from **1** to **100**.", ""]
        if self.history:
            lines.append("  ".join(self.history[-8:]))
            lines.append("")
        if self.winner:
            lines.append(f"{ui.icon('cz_crown', '🏆')}  **{self.winner.display_name}** got it: **{self.number}**  ·  `+10` points")
        elif self.done:
            lines.append(f"{ui.icon('cz_error', '❌')}  Nobody got it. It was **{self.number}**")
        else:
            lines.append(f"{ui.icon('cz_like', '❤️')}  Tries left  ›  **{self.tries}**  ·  anyone can guess")
        return make_embed(lines, GOLD)

    async def submit(self, inter, text):
        if self.done:
            return await fail(inter, "This game is over.")
        if not text.isdigit() or not 1 <= int(text) <= 100:
            return await fail(inter, "Type a number from 1 to 100.")
        n = int(text)
        self.tries -= 1
        if n == self.number:
            self.history.append(f"`{n}` ✅")
            self.winner = inter.user
            add_points(self.guild_id, inter.user.id, 10)
            return await self.finish(inter)
        self.history.append(f"`{n}` {'⬆️' if n < self.number else '⬇️'}")
        if self.tries <= 0:
            return await self.finish(inter)
        await inter.response.edit_message(embed=self.embed(), view=self)


# =============================================================== SCRAMBLE =====
class Scramble(WordGame):
    name, seconds = "Word Scramble", 90

    def __init__(self, inter):
        super().__init__(inter)
        self.word = random.choice(WORDS)
        letters = list(self.word)
        while "".join(letters) == self.word:
            random.shuffle(letters)
        self.mixed, self.hints, self.winner, self.wrong = "".join(letters), 0, None, 0
        b = discord.ui.Button(label="Answer", emoji="✍️", style=discord.ButtonStyle.primary)

        async def open_box(i):
            await i.response.send_modal(AnswerModal(self, "The word is…", 20))
        b.callback = open_box
        h = discord.ui.Button(label="Hint", emoji="💡", style=discord.ButtonStyle.secondary)
        h.callback = self.hint
        self.add_item(b)
        self.add_item(h)

    def embed(self):
        shown = "  ".join(self.mixed.upper())
        lines = [title("cz_bio", "🔤", "Word Scramble"), "", f"## `{shown}`", ""]
        if self.hints:
            lines.append(f"{ui.icon('cz_spark', '💡')}  Starts with  ›  **{self.word[:self.hints].upper()}**")
        if self.winner:
            lines.append(f"{ui.icon('cz_crown', '🏆')}  **{self.winner.display_name}** solved it: **{self.word.upper()}**  ·  `+10` points")
        elif self.done:
            lines.append(f"{ui.icon('cz_timer', '⏰')}  Time's up! The word was **{self.word.upper()}**")
        else:
            lines.append(f"-# {len(self.word)} letters  ·  anyone can answer  ·  `{self.wrong}` wrong tries")
        return make_embed(lines, GOLD)

    async def hint(self, inter):
        if self.hints >= len(self.word) - 2:
            return await fail(inter, "No more hints!")
        self.hints += 1
        await inter.response.edit_message(embed=self.embed(), view=self)

    async def submit(self, inter, text):
        if self.done:
            return await fail(inter, "This game is over.")
        if text.lower() == self.word:
            self.winner = inter.user
            add_points(self.guild_id, inter.user.id, max(4, 10 - self.hints * 2))
            return await self.finish(inter)
        self.wrong += 1
        await inter.response.edit_message(embed=self.embed(), view=self)
        await inter.followup.send(fun_neon.neon(f"❌ **{text[:20]}** isn't it. Try again!"), ephemeral=True)


# ================================================================ HANGMAN =====
HANG = ["😃", "🙂", "😐", "😟", "😨", "😱", "💀"]


class Hangman(WordGame):
    name, seconds = "Hangman", 300

    def __init__(self, inter):
        super().__init__(inter)
        self.word, self.guessed, self.misses, self.winner = random.choice(WORDS), set(), 0, None
        b = discord.ui.Button(label="Guess a letter", emoji="🔤", style=discord.ButtonStyle.primary)

        async def open_box(i):
            await i.response.send_modal(AnswerModal(self, "One letter (or the whole word)", 20))
        b.callback = open_box
        self.add_item(b)

    def shown(self):
        return " ".join(ch.upper() if ch in self.guessed else "＿" for ch in self.word)

    def embed(self):
        lives = 6 - self.misses
        wrong = sorted(l.upper() for l in self.guessed if l not in self.word)
        lines = [title("cz_bio", "🪢", "Hangman"), "", f"## {HANG[self.misses]}   `{self.shown()}`", "",
                 f"{ui.icon('cz_like', '❤️')}  Lives  ›  {'❤️' * lives}{'🖤' * self.misses}",
                 f"{ui.icon('cz_error', '❌')}  Wrong  ›  {' '.join(wrong) or '—'}", ""]
        if self.winner:
            lines.append(f"{ui.icon('cz_crown', '🏆')}  **{self.winner.display_name}** finished it: **{self.word.upper()}**  ·  `+10` points")
        elif self.done:
            lines.append(f"{ui.icon('cz_error', '💀')}  Game over! The word was **{self.word.upper()}**")
        else:
            lines.append(f"-# {len(self.word)} letters  ·  anyone can guess")
        return make_embed(lines, GOLD)

    async def submit(self, inter, text):
        if self.done:
            return await fail(inter, "This game is over.")
        text = text.lower()
        if not text.isalpha():
            return await fail(inter, "Letters only.")
        if len(text) > 1:
            if text == self.word:
                self.guessed |= set(self.word)
            else:
                self.misses += 1
        else:
            if text in self.guessed:
                return await fail(inter, f"**{text.upper()}** was already tried.")
            self.guessed.add(text)
            if text not in self.word:
                self.misses += 1
        if all(ch in self.guessed for ch in self.word):
            self.winner = inter.user
            add_points(self.guild_id, inter.user.id, 10)
            return await self.finish(inter)
        if self.misses >= 6:
            return await self.finish(inter)
        await inter.response.edit_message(embed=self.embed(), view=self)


# =============================================================== TYPERACE =====
def render_sentence(text):
    """The sentence as a picture, so it can't be copy-pasted."""
    from PIL import Image, ImageDraw
    import player_card as pc
    W, S = 1000, 2
    words, lines, cur = text.split(), [], ""
    probe = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    for w in words:
        test = (cur + " " + w).strip()
        if pc.text_w(probe, test, 40 * S, True) > (W - 120) * S:
            lines.append(cur)
            cur = w
        else:
            cur = test
    lines.append(cur)
    H = 110 + 62 * len(lines)
    img = Image.new("RGB", (W * S, H * S), (10, 14, 32))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([3, 3, W * S - 4, H * S - 4], radius=26 * S, outline=pc.NEON, width=3 * S)
    pc.draw_text(d, (60 * S, 28 * S), "TYPE THIS", 22 * S, True, pc.CYAN)
    for i, line in enumerate(lines):
        pc.draw_text(d, (60 * S, (70 + 62 * i) * S), line, 40 * S, True, pc.WHITE)
    img = img.resize((W, H), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


async def run_typerace(inter):
    sentence = random.choice(SENTENCES)
    png = await asyncio.to_thread(render_sentence, sentence)
    end = int(time.time()) + 60
    await inter.response.send_message(
        embed=make_embed([title("cz_pencil", "⌨️", "Type Race"), "",
                          "Type the sentence in the picture **in this channel**, as fast as you can!",
                          f"{ui.icon('cz_timer', '⏰')}  Ends <t:{end}:R>  ·  first correct wins `+15`"], GOLD)
        .set_image(url="attachment://typerace.png"),
        file=discord.File(io.BytesIO(png), filename="typerace.png"))
    start = time.monotonic()
    want = " ".join(sentence.lower().split())

    def check(m):
        return (m.channel.id == inter.channel.id and not m.author.bot
                and " ".join(m.content.lower().strip().rstrip(".!").split()) == want)
    try:
        msg = await _bot.wait_for("message", check=check, timeout=60)
    except asyncio.TimeoutError:
        await inter.channel.send(embed=make_embed([title("cz_timer", "⏰", "Type Race"), "", "Nobody finished in time 😅"], ui.RED))
        return
    secs = time.monotonic() - start
    wpm = round(len(sentence.split()) / (secs / 60))
    pts = add_points(inter.guild.id, msg.author.id, 15)
    try:
        await msg.add_reaction(fun_neon.emoji_for("🏆"))
    except discord.HTTPException:
        pass
    await inter.channel.send(embed=make_embed([title("cz_crown", "🏆", "Type Race Winner"), "",
                                               f"**{msg.author.display_name}** finished first!",
                                               f"{ui.icon('cz_timer', '⏱️')}  `{secs:.1f}s`  ·  ⚡ **{wpm} WPM**  ·  `+15`  ·  total `{pts}`"],
                                              ui.GREEN), allowed_mentions=NO_PINGS)


# ========================================================= SMALL FUN LISTS =====
EIGHT_BALL = ["It is certain ✨", "Without a doubt 💯", "Yes, definitely ✅", "You can count on it 🙌", "Most likely 👍",
              "Looks good 😎", "Signs point to yes ➡️", "Ask again later ⏳", "Can't say right now 🤐",
              "Better not tell you now 🙊", "Think hard and ask again 🤔", "Don't count on it 🙅", "My answer is no ❌",
              "Very doubtful 😬", "Nope, not happening 🚫", "Hmm… maybe? 🤷"]
TRUTHS = ["What's the most embarrassing thing you've done in public?", "Who was your first crush?",
          "What's a secret talent nobody here knows about?", "What's the last lie you told?",
          "Which song do you secretly love but never admit?", "What's the weirdest food you actually like?",
          "Have you ever pretended to be sick to skip something?", "What's your most used emoji and why?",
          "Who in this server would you call at 3 AM?", "What's the funniest reason you cried?",
          "What's a habit you're trying to quit?", "What's the longest you've gone without your phone?",
          "Which movie made you cry the most?", "What's your biggest fear?", "Who do you stalk the most on Instagram?"]
DARES = ["Change your nickname to something the group picks for 1 hour", "Send the 5th photo in your gallery (if it's safe!)",
         "Type with your elbows for your next message", "Sing a line of your favourite song in VC",
         "Talk only in emojis for the next 5 minutes", "Compliment every person in VC right now",
         "Send a voice note saying 'I love biryani' dramatically", "Use a Tamil movie dialogue as your status for 1 hour",
         "Do 10 push-ups and tell us honestly if you did", "Write a 2-line poem about the person above you",
         "Speak in a different accent for the next 3 minutes in VC", "Post your screen time for today"]
WYR = [("Never use Instagram again", "Never use YouTube again"), ("Always be 10 minutes late", "Always be 20 minutes early"),
       ("Eat biryani every day", "Eat dosa every day"), ("Have unlimited money", "Have unlimited free time"),
       ("Be able to fly", "Be able to read minds"), ("Live without music", "Live without movies"),
       ("Watch the first day first show", "Watch it alone at home"), ("Be famous", "Be rich but unknown"),
       ("Only text", "Only call"), ("Live in Chennai heat forever", "Live in Ooty cold forever"),
       ("Know the future", "Change the past"), ("Never sleep", "Never eat"),
       ("Have a pet dragon", "Have a pet dinosaur"), ("Always win at games", "Always win arguments")]
JOKES = ["Why don't skeletons fight each other? They don't have the guts. 💀",
         "I told my computer I needed a break, and it said 'No problem, I'll go to sleep.' 💻",
         "Why did the scarecrow win an award? He was outstanding in his field. 🌾",
         "Why can't a bicycle stand on its own? It's two tired. 🚲",
         "What do you call fake spaghetti? An impasta. 🍝",
         "Why did the math book look sad? It had too many problems. 📘",
         "I'm reading a book about anti-gravity. It's impossible to put down. 📖",
         "Why do cows wear bells? Because their horns don't work. 🐄",
         "What do you call a fish without eyes? A fsh. 🐟",
         "Why did the phone wear glasses? It lost its contacts. 📱",
         "Parallel lines have so much in common. It's a shame they'll never meet. 📏",
         "Why was the broom late? It overswept. 🧹",
         "What did the ocean say to the beach? Nothing, it just waved. 🌊",
         "Why don't eggs tell jokes? They'd crack each other up. 🥚"]


class WyrView(discord.ui.View):
    def __init__(self, a, b):
        super().__init__(timeout=300)
        self.opts, self.votes, self.message = (a, b), {}, None
        for i, emo in enumerate(("🅰️", "🅱️")):
            btn = discord.ui.Button(label=self.opts[i][:70], emoji=emo,
                                    style=discord.ButtonStyle.primary if i == 0 else discord.ButtonStyle.danger)
            btn.callback = self.vote(i)
            self.add_item(btn)

    def embed(self):
        total = len(self.votes) or 1
        lines = [title("cz_spark", "🤔", "Would You Rather"), ""]
        for i, emo in enumerate(("🅰️", "🅱️")):
            n = sum(1 for v in self.votes.values() if v == i)
            pct = round(100 * n / total) if self.votes else 0
            lines += [f"{emo}  **{self.opts[i]}**", f"`{bar(pct)}`  **{pct}%**  ·  {n} vote{'s' if n != 1 else ''}", ""]
        lines.append(f"-# {len(self.votes)} voted  ·  tap to vote or change")
        return make_embed(lines)

    def vote(self, i):
        async def callback(inter):
            self.votes[inter.user.id] = i
            await inter.response.edit_message(embed=self.embed(), view=self)
        return callback


# ========================================================= MEMORY MATCH =====
MEMORY_EMOJI = ["🔥", "⭐", "🎲", "🎧", "🎁", "💍", "🌹", "🍒", "👑", "⚡", "🪙", "🎯", "🏆", "🎮", "❤️", "💎"]


class MemoryMatch(discord.ui.View):
    def __init__(self, guild_id, p1, p2=None):
        super().__init__(timeout=600)
        picks = random.sample(MEMORY_EMOJI, 8) * 2
        random.shuffle(picks)
        self.guild_id, self.cards, self.players = guild_id, picks, [p1] + ([p2] if p2 else [])
        self.matched, self.open, self.turn, self.scores, self.moves = set(), [], 0, [0, 0], 0
        self.lock, self.done, self.message = False, False, None
        for i in range(16):
            b = discord.ui.Button(label="\u200b", style=discord.ButtonStyle.secondary, row=i // 4)
            b.callback = self.flip(i)
            self.add_item(b)

    @property
    def solo(self):
        return len(self.players) == 1

    def refresh(self):
        for i, b in enumerate(self.children):
            up = i in self.matched or i in self.open
            b.emoji = self.cards[i] if up else None
            b.label = None if up else "\u200b"
            b.style = (discord.ButtonStyle.success if i in self.matched else
                       discord.ButtonStyle.primary if i in self.open else discord.ButtonStyle.secondary)
            b.disabled = self.done or i in self.matched

    def embed(self, note=""):
        lines = [title("cz_spark", "🧠", "Memory Match"), ""]
        if self.solo:
            lines.append(f"**{self.players[0].display_name}**  ·  pairs `{len(self.matched) // 2}/8`  ·  moves `{self.moves}`")
        else:
            a, b = self.players
            lines.append(f"🔵  **{a.display_name}**  `{self.scores[0]}`   vs   🔴  **{b.display_name}**  `{self.scores[1]}`")
        lines.append("")
        if note:
            lines.append(note)
        elif not self.done:
            who = self.players[self.turn]
            lines.append(f"{ui.icon('cz_timer', '🎯')}  " + ("Find all 8 pairs!" if self.solo else f"Turn  ›  **{who.display_name}**"))
        return make_embed(lines)

    def finish_text(self):
        self.done = True
        self.stop()
        if self.solo:
            pts = 10 if self.moves <= 14 else 6 if self.moves <= 20 else 3
            total = add_points(self.guild_id, self.players[0].id, pts)
            return f"{ui.icon('cz_crown', '🏆')}  **Done in {self.moves} moves!**  ·  `+{pts}` points  ·  total `{total}`"
        a, b = self.scores
        if a == b:
            played(self.guild_id, *[p.id for p in self.players])
            return f"{ui.icon('cz_info', '🤝')}  **Draw!**  ·  {a} pairs each"
        win, lose = (self.players[0], self.players[1]) if a > b else (self.players[1], self.players[0])
        total = add_points(self.guild_id, win.id, 15)
        played(self.guild_id, lose.id)
        return f"{ui.icon('cz_crown', '🏆')}  **{win.display_name} wins!**  ·  `+15`  ·  total `{total}`"

    def flip(self, i):
        async def callback(inter):
            if inter.user.id != self.players[self.turn].id:
                return await fail(inter, "Wait for your turn." if inter.user in self.players else "You're not in this game.")
            if self.lock or i in self.matched or i in self.open:
                return await inter.response.defer()
            self.open.append(i)
            if len(self.open) == 1:
                self.refresh()
                return await inter.response.edit_message(embed=self.embed(), view=self)
            self.moves += 1
            a, b = self.open
            if self.cards[a] == self.cards[b]:
                self.matched |= {a, b}
                self.scores[self.turn] += 1
                self.open = []
                note = self.finish_text() if len(self.matched) == 16 else f"✨  **Match!** {self.cards[a]}  ·  go again"
                self.refresh()
                return await inter.response.edit_message(embed=self.embed(note), view=self)
            self.lock = True
            self.refresh()
            await inter.response.edit_message(embed=self.embed("❌  No match…"), view=self)
            await asyncio.sleep(1.4)
            self.open, self.lock = [], False
            if not self.solo:
                self.turn ^= 1
            self.refresh()
            try:
                await inter.edit_original_response(embed=self.embed(), view=self)
            except discord.HTTPException:
                pass
        return callback

    async def on_timeout(self):
        if not self.done and self.message:
            self.done = True
            self.refresh()
            try:
                await self.message.edit(embed=self.embed(f"{ui.icon('cz_timer', '⏰')}  Time's up"), view=self)
            except discord.HTTPException:
                pass


# ============================================================ BATTLESHIP =====
class Battleship(discord.ui.View):
    SIZE, SHOTS = 5, 15

    def __init__(self, guild_id, player):
        super().__init__(timeout=600)
        self.guild_id, self.player, self.shots, self.done, self.message = guild_id, player, set(), False, None
        self.ships = self.place([3, 2, 2])
        for i in range(25):
            b = discord.ui.Button(label="\u200b", style=discord.ButtonStyle.secondary, row=i // 5)
            b.callback = self.fire(i)
            self.add_item(b)

    def place(self, sizes):
        while True:
            taken, ships = set(), []
            for n in sizes:
                for _ in range(100):
                    horiz = random.random() < 0.5
                    r = random.randrange(self.SIZE if horiz else self.SIZE - n + 1)
                    c = random.randrange(self.SIZE - n + 1 if horiz else self.SIZE)
                    cells = {(r * self.SIZE + c + k) if horiz else ((r + k) * self.SIZE + c) for k in range(n)}
                    if not cells & taken:
                        taken |= cells
                        ships.append(cells)
                        break
            if len(ships) == len(sizes):
                return ships

    def sunk(self, ship):
        return ship <= self.shots

    def refresh(self):
        all_ship = set().union(*self.ships)
        for i, b in enumerate(self.children):
            ship = next((s for s in self.ships if i in s), None)
            if i in self.shots and ship is not None:
                b.emoji, b.label = ("🚢" if self.sunk(ship) else "💥"), None
                b.style = discord.ButtonStyle.success if self.sunk(ship) else discord.ButtonStyle.danger
            elif i in self.shots:
                b.emoji, b.label, b.style = "🌊", None, discord.ButtonStyle.primary
            elif self.done and i in all_ship:
                b.emoji, b.label, b.style = "⚓", None, discord.ButtonStyle.secondary
            else:
                b.emoji, b.label, b.style = None, "\u200b", discord.ButtonStyle.secondary
            b.disabled = self.done or i in self.shots

    def embed(self, note=""):
        left = self.SHOTS - len(self.shots)
        fleet = "  ".join(("~~🚢~~" if self.sunk(s) else "🚢") + f"`{len(s)}`" for s in self.ships)
        lines = [title("cz_spark", "🚢", "Battleship"), "",
                 f"Sink my 3 hidden ships on the 5×5 sea, **{self.player.display_name}**!", "",
                 f"{ui.icon('cz_gauge', '🎯')}  Shots left  ›  **{left}**   ·   Fleet  ›  {fleet}",
                 "-# 💥 hit  ·  🌊 miss  ·  🚢 sunk"]
        if note:
            lines += ["", note]
        return make_embed(lines)

    def fire(self, i):
        async def callback(inter):
            if inter.user.id != self.player.id:
                return await fail(inter, "This isn't your game. Start your own with /game battleship")
            self.shots.add(i)
            hit = any(i in s for s in self.ships)
            just_sunk = next((s for s in self.ships if i in s and self.sunk(s)), None)
            note = (f"🚢  **Sunk a ship of {len(just_sunk)}!**" if just_sunk else "💥  **Hit!**" if hit else "🌊  Miss")
            if all(self.sunk(s) for s in self.ships):
                self.done = True
                self.stop()
                pts = 10 + (self.SHOTS - len(self.shots))
                total = add_points(self.guild_id, self.player.id, pts)
                note = f"{ui.icon('cz_crown', '🏆')}  **Fleet destroyed!**  ·  `+{pts}` points  ·  total `{total}`"
            elif len(self.shots) >= self.SHOTS:
                self.done = True
                self.stop()
                played(self.guild_id, self.player.id)
                note = f"{ui.icon('cz_error', '⚓')}  **Out of shots!** My ships are shown with ⚓"
            self.refresh()
            await inter.response.edit_message(embed=self.embed(note), view=self)
        return callback


# ====================================================== SNAKE & LADDER =====
LADDERS = {4: 14, 9: 31, 21: 42, 28: 84, 51: 67, 72: 91, 80: 99}
SNAKES = {17: 7, 54: 34, 62: 19, 64: 60, 87: 36, 93: 73, 95: 75, 98: 79}
TOKENS = ["🔵", "🔴"]


class SnakeLadder(discord.ui.View):
    def __init__(self, guild_id, p1, p2):
        super().__init__(timeout=900)
        self.guild_id, self.players, self.pos, self.turn = guild_id, [p1, p2], [0, 0], 0
        self.log, self.done, self.message = [], False, None
        b = discord.ui.Button(label="Roll", emoji="🎲", style=discord.ButtonStyle.primary)
        b.callback = self.roll
        self.add_item(b)

    @property
    def vs_bot(self):
        return self.players[1].id == _bot.user.id

    def board(self):
        rows = []
        for r in range(9, -1, -1):
            cells = [r * 10 + c + 1 for c in range(10)]
            if r % 2:
                cells.reverse()
            line = ""
            for col, n in enumerate(cells):
                here = [i for i in range(2) if self.pos[i] == n]
                line += ("🟣" if len(here) == 2 else TOKENS[here[0]] if here else "🏁" if n == 100 else
                         "🪜" if n in LADDERS else "🐍" if n in SNAKES else "⬛" if (r + col) % 2 else "⬜")
            rows.append(line)
        return "\n".join(rows)

    def embed(self, note=""):
        a, b = self.players
        lines = [title("cz_spark", "🎲", "Snake & Ladder"), "",
                 f"🔵  **{a.display_name}**  ›  `{self.pos[0]}`     🔴  **{b.display_name}**  ›  `{self.pos[1]}`", "",
                 self.board(), "-# 🪜 ladder up  ·  🐍 snake down  ·  land exactly on 🏁 100", ""]
        lines += self.log[-3:]
        if note:
            lines.append(note)
        elif not self.done:
            lines.append(f"{ui.icon('cz_timer', '🎯')}  Turn  ›  **{self.players[self.turn].display_name}**  {TOKENS[self.turn]}")
        return make_embed(lines)

    def move(self, who):
        dice = random.randint(1, 6)
        name = self.players[who].display_name
        start = self.pos[who]
        to = start + dice
        if to > 100:
            self.log.append(f"{TOKENS[who]} {name} rolled **{dice}**: needs exactly {100 - start}, stays at `{start}`")
            return False
        if to in LADDERS:
            self.log.append(f"{TOKENS[who]} {name} rolled **{dice}** → `{to}` 🪜 climbed to `{LADDERS[to]}`!")
            to = LADDERS[to]
        elif to in SNAKES:
            self.log.append(f"{TOKENS[who]} {name} rolled **{dice}** → `{to}` 🐍 slid down to `{SNAKES[to]}`")
            to = SNAKES[to]
        else:
            self.log.append(f"{TOKENS[who]} {name} rolled **{dice}** → `{to}`")
        self.pos[who] = to
        return to == 100

    def win_text(self, who):
        self.done = True
        self.stop()
        self.children[0].disabled = True
        winner, loser = self.players[who], self.players[1 - who]
        if winner.bot:
            played(self.guild_id, loser.id)
            return f"{ui.icon('cz_robot', '🤖')}  **I reached 100 first!** 😎"
        pts = 5 if self.vs_bot else 15
        total = add_points(self.guild_id, winner.id, pts)
        if not loser.bot:
            played(self.guild_id, loser.id)
        return f"{ui.icon('cz_crown', '🏆')}  **{winner.display_name} wins!**  ·  `+{pts}`  ·  total `{total}`"

    async def roll(self, inter):
        if inter.user.id != self.players[self.turn].id:
            return await fail(inter, "Wait for your turn." if inter.user in self.players else "You're not in this game.")
        note = ""
        if self.move(self.turn):
            note = self.win_text(self.turn)
        else:
            self.turn ^= 1
            if self.vs_bot and self.turn == 1:
                if self.move(1):
                    note = self.win_text(1)
                self.turn = 0
        await inter.response.edit_message(embed=self.embed(note), view=self)


# =========================================================== QUIZ BATTLE =====
class QuizRound(discord.ui.View):
    def __init__(self, players, q):
        super().__init__(timeout=None)
        self.players, self.q, self.answers, self.all_in = players, q, {}, asyncio.Event()
        for i, opt in enumerate(q[1]):
            b = discord.ui.Button(label=f"{LETTERS[i]}  ·  {opt}"[:80], style=discord.ButtonStyle.secondary, row=i // 2)
            b.callback = self.answer(i)
            self.add_item(b)

    def answer(self, i):
        async def callback(inter):
            if inter.user not in self.players:
                return await fail(inter, "Only the two players can answer.")
            if inter.user.id in self.answers:
                return await fail(inter, "You already answered.")
            self.answers[inter.user.id] = (i, time.monotonic())
            await inter.response.send_message(fun_neon.neon(f"Locked in **{LETTERS[i]}** 🔒"), ephemeral=True)
            if all(p.id in self.answers for p in self.players if not p.bot):
                self.all_in.set()
        return callback


async def run_quiz_battle(message, guild_id, players, rounds=5):
    scores = {p.id: 0 for p in players}
    a, b = players
    head = f"🔵  **{a.display_name}**   vs   🔴  **{b.display_name}**"
    for n, q in enumerate(random.sample(TRIVIA, rounds), 1):
        view = QuizRound(players, q)
        start = time.monotonic()
        lines = [title("cz_bio", "⚔️", f"Quiz Battle  ·  {n}/{rounds}"), head,
                 f"-# Score  ›  {a.display_name} `{scores[a.id]}`  ·  {b.display_name} `{scores[b.id]}`", "",
                 f"### {q[0]}", ""] + [f"**{LETTERS[i]}**  ›  {opt}" for i, opt in enumerate(q[1])] + \
                ["", f"{ui.icon('cz_timer', '⏰')}  15 seconds  ·  correct = 1 point, fastest correct = +1"]
        await message.edit(content=None, embed=make_embed(lines, GOLD), view=view)
        bot_player = next((p for p in players if p.bot), None)
        if bot_player:
            async def bot_answer():
                await asyncio.sleep(random.uniform(3, 9))
                pick = q[2] if random.random() < 0.6 else random.choice([i for i in range(4) if i != q[2]])
                view.answers[bot_player.id] = (pick, time.monotonic())
            asyncio.create_task(bot_answer())
        try:
            await asyncio.wait_for(view.all_in.wait(), 15)
            await asyncio.sleep(0.3 if not bot_player else 0)
        except asyncio.TimeoutError:
            pass
        while bot_player and bot_player.id not in view.answers and time.monotonic() - start < 15:
            await asyncio.sleep(0.5)
        right = sorted((t, uid) for uid, (i, t) in view.answers.items() if i == q[2])
        for _, uid in right:
            scores[uid] += 1
        if right:
            scores[right[0][1]] += 1
        for item in view.children:
            item.disabled = True
            item.style = discord.ButtonStyle.success if LETTERS.index(item.label[0]) == q[2] else discord.ButtonStyle.secondary
        def mark(p):
            if p.id not in view.answers:
                return "⏳ no answer"
            return "✅" + (" ⚡" if right and right[0][1] == p.id else "") if view.answers[p.id][0] == q[2] else "❌"
        lines[-1] = (f"{ui.icon('cz_ok', '✅')}  **{LETTERS[q[2]]}  ·  {q[1][q[2]]}**   ·   "
                     f"{a.display_name} {mark(a)}   ·   {b.display_name} {mark(b)}")
        await message.edit(embed=make_embed(lines, GOLD), view=view)
        await asyncio.sleep(3.5)
    sa, sb = scores[a.id], scores[b.id]
    if sa == sb:
        played(guild_id, *[p.id for p in players if not p.bot])
        result = f"{ui.icon('cz_info', '🤝')}  **Draw!**  ·  `{sa}` – `{sb}`"
    else:
        win, lose = (a, b) if sa > sb else (b, a)
        if win.bot:
            played(guild_id, lose.id)
            result = f"{ui.icon('cz_robot', '🤖')}  **I win {max(sa, sb)} – {min(sa, sb)}!** 😎"
        else:
            pts = 8 if lose.bot else 20
            total = add_points(guild_id, win.id, pts)
            if not lose.bot:
                played(guild_id, lose.id)
            result = f"{ui.icon('cz_crown', '🏆')}  **{win.display_name} wins {max(sa, sb)} – {min(sa, sb)}!**  ·  `+{pts}`  ·  total `{total}`"
    await message.edit(embed=make_embed([title("cz_crown", "⚔️", "Quiz Battle Result"), "", head, "",
                                         f"🔵 `{sa}`   ·   🔴 `{sb}`", "", result], ui.GREEN), view=None)


class _Holder(discord.ui.View):
    """Placeholder view so show() can hand back the message."""
    def __init__(self):
        super().__init__(timeout=1)
        self.message = None


# ============================================================ WORD CHAIN =====
DICT_FILE = "words_alpha.txt"
DICT_URL = "https://raw.githubusercontent.com/dwyl/english-words/master/words_alpha.txt"
_dictionary = None


async def load_dictionary():
    global _dictionary
    if _dictionary is not None:
        return _dictionary or None
    try:
        if not os.path.exists(DICT_FILE):
            global _session
            if _session is None or _session.closed:
                _session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6))
            async with _session.get(DICT_URL, timeout=aiohttp.ClientTimeout(total=60)) as r:
                raw = await r.read()
            with open(DICT_FILE, "wb") as f:
                f.write(raw)
        with open(DICT_FILE, encoding="utf-8") as f:
            _dictionary = {w.strip() for w in f if len(w.strip()) >= 3}
    except Exception as exc:
        print(f"[fun] word list not available: {exc}")
        _dictionary = set()
    return _dictionary or None


async def run_word_chain(inter):
    words = await load_dictionary()
    first = random.choice(WORDS)
    used, chain, last_author, letter = {first}, [first], None, first[-1]
    await inter.followup.send(embed=make_embed([
        title("cz_bio", "🔗", "Word Chain"), "",
        f"Start word  ›  **{first.upper()}**",
        f"### Next word must start with **{letter.upper()}**", "",
        "Type words **in this channel**. Each word starts with the last letter of the one before.",
        "-# 3+ letters  ·  no repeats  ·  not twice in a row  ·  30 seconds per word  ·  the last good word wins"
        + ("" if words else "  ·  (no dictionary: any word counts)")], GOLD))
    scores = {}
    while len(chain) < 80:
        def check(m):
            return m.channel.id == inter.channel.id and not m.author.bot and re.fullmatch(r"[A-Za-z]{2,30}", m.content.strip() or "")
        try:
            msg = await _bot.wait_for("message", check=check, timeout=30)
        except asyncio.TimeoutError:
            break
        w = msg.content.strip().lower()
        problem = ("starts with the wrong letter" if w[0] != letter else "is too short" if len(w) < 3 else
                   "was already used" if w in used else "— wait for someone else to go" if msg.author.id == last_author else
                   "isn't in my dictionary" if words and w not in words else None)
        try:
            if problem:
                await msg.add_reaction(fun_neon.emoji_for("❌"))
                await msg.reply(fun_neon.neon(f"**{w}** {problem}. Still need **{letter.upper()}**…"), mention_author=False, delete_after=6)
                continue
            await msg.add_reaction(fun_neon.emoji_for("✅"))
        except discord.HTTPException:
            pass
        used.add(w)
        chain.append(w)
        last_author, letter = msg.author.id, w[-1]
        scores[msg.author.id] = scores.get(msg.author.id, 0) + 1
    if last_author is None:
        return await inter.channel.send(embed=make_embed([title("cz_timer", "🔗", "Word Chain"), "", "Nobody played 😅"], ui.RED))
    pts = 10 + min(10, len(chain) // 5)
    total = add_points(inter.guild.id, last_author, pts)
    for uid in scores:
        if uid != last_author:
            played(inter.guild.id, uid)
    top = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)[:5]
    await inter.channel.send(embed=make_embed([
        title("cz_crown", "🔗", "Word Chain Over"), "",
        f"{ui.icon('cz_crown', '🏆')}  Last word by <@{last_author}>  ·  `+{pts}`  ·  total `{total}`",
        f"{ui.icon('cz_link', '🔗')}  Chain length  ›  **{len(chain)}** words", "",
        "  ·  ".join(f"<@{u}> `{n}`" for u, n in top),
        f"-# {' → '.join(chain[-12:])}"], ui.GREEN), allowed_mentions=NO_PINGS)


# ======================================================= MORE FUN LISTS =====
TRUTHS += ["What's the most childish thing you still do?", "Who here would survive a zombie apocalypse the longest?",
           "What's a rumour you believed for way too long?", "What's the worst haircut you've ever had?",
           "What's something you've never told your parents?", "Which friend's chat do you mute?",
           "What's your guilty-pleasure TV show?", "What's the biggest mistake you made this year?",
           "If you could swap lives with someone here for a day, who?", "What's the cringiest message you've sent?",
           "What's the most money you've wasted on something useless?", "Have you ever ghosted someone?",
           "What's your worst habit in a group chat?", "What do you do when nobody is watching?",
           "What's one thing you'd change about yourself?", "What's the weirdest dream you remember?",
           "Who was the last person you searched on social media?", "What's the most trouble you got into at school?",
           "What app do you waste the most time on?", "What's a lie you tell often?"]
DARES += ["Send a selfie with a funny face (only if you're comfortable!)", "Let the group change your nickname for 30 minutes",
          "Type your next 3 messages without the letter E", "Say something nice about the last person who texted",
          "Do your best villain laugh in VC", "Send a GIF that describes your mood right now",
          "Speak only in questions for the next 3 minutes", "Tell a joke, and if nobody laughs, tell another",
          "Narrate what you're doing right now like a sports commentator", "Send your most used sticker",
          "Rate everyone in VC's voice out of 10", "Change your status to 'I love CHILL ZONE' for 1 hour",
          "Sing happy birthday to the person above you", "Describe your crush using only emojis",
          "Pretend to be a news reader and announce today's weather", "Say the alphabet backwards as fast as you can"]
NHIE = ["Never have I ever stayed up all night watching a series", "Never have I ever lied to get out of plans",
        "Never have I ever cried at a movie", "Never have I ever sent a text to the wrong person",
        "Never have I ever fallen asleep in class", "Never have I ever eaten food that fell on the floor",
        "Never have I ever pretended to know a song", "Never have I ever stalked an ex on social media",
        "Never have I ever laughed so hard I cried", "Never have I ever forgotten a friend's birthday",
        "Never have I ever broken something and hidden it", "Never have I ever talked to myself out loud",
        "Never have I ever skipped school or college", "Never have I ever had a crush on a teacher",
        "Never have I ever gone a whole day without my phone", "Never have I ever sung in the shower",
        "Never have I ever been on a road trip", "Never have I ever cooked a full meal by myself",
        "Never have I ever fake-laughed at a joke", "Never have I ever binge-eaten biryani at midnight",
        "Never have I ever ignored a call and texted 'busy'", "Never have I ever lost my phone in my own hand"]
MOST_LIKELY = ["become famous", "forget their own birthday", "sleep through an exam", "become a millionaire",
               "get lost in their own city", "eat the last slice without asking", "cry at a cartoon",
               "start a YouTube channel", "become a politician", "be late to their own wedding",
               "survive a horror movie", "text their ex at 2 AM", "win a dance battle", "adopt 10 cats",
               "spend all their money on food", "become a meme", "laugh at the wrong moment", "go viral",
               "fall in love first", "become the next superstar", "talk the most in VC", "never reply to messages"]
ROASTS = ["You're like a cloud: when you disappear, it's a beautiful day ☀️",
          "Your WiFi signal has more personality than you 📶", "You bring everyone so much joy… when you leave 😌",
          "You're the reason the shampoo bottle has instructions 🧴", "Your secrets are safe with me, I never listen anyway 🙉",
          "You're not stupid, you just have bad luck thinking 🤔", "If laziness was a sport, you'd come fourth 🥉",
          "You have something on your face… oh wait, that's just your face 😂", "You're proof that evolution can go backwards 🦕",
          "Your cooking is so bad the smoke alarm cheers you on 🔥", "You're like Monday mornings: nobody likes you 📅",
          "Even Google can't find what you're talking about 🔍", "You'd lose a staring contest with a goldfish 🐟",
          "Your playlist is the reason the aux cord was invented to be taken away 🎵"]
FORTUNES = ["A pleasant surprise is waiting for you this week 🎁", "Someone is thinking about you right now 💭",
            "Your hard work will pay off sooner than you think 💪", "A new friendship will bring you joy 🤝",
            "Good news will come from far away ✈️", "Today is a great day to try something new ✨",
            "Biryani is in your near future 🍗", "You will laugh until your stomach hurts this week 😂",
            "An old friend will message you soon 📱", "Your next exam/test will go better than expected 📚",
            "Luck is on your side today 🍀", "Something you lost will be found 🔍", "A small risk will bring a big reward 🎯",
            "You'll hear a song today that makes your day 🎶", "Someone admires you more than you know 🌟"]
PICKUP = ["Are you WiFi? Because I'm feeling a connection 📶", "Are you a keyboard? Because you're just my type ⌨️",
          "Do you have a map? I keep getting lost in your eyes 🗺️", "Are you filter coffee? Because you're brewing up my feelings ☕",
          "If you were a vegetable, you'd be a cute-cumber 🥒", "Are you a parking ticket? You've got FINE written all over you 🎫",
          "Is your name Google? You have everything I've been searching for 🔍", "Are you biryani? Because I can't stop thinking about you 🍗",
          "Do you believe in love at first sight, or should I walk by again? 🚶", "You must be a magician, everyone else disappears when I see you 🎩",
          "Are you a charger? Because I'm dying without you 🔋", "Are you made of copper and tellurium? Because you're Cu-Te 🧪",
          "Are you a camera? Every time I look at you, I smile 📸", "Is it hot in here or is it just you? 🔥"]
COMPLIMENTS = ["You light up every chat you join ✨", "Your vibe is unmatched 💯", "You're the friend everyone wishes they had 🤗",
               "Your laugh is contagious 😂", "You make this server 100x better 🏆", "You have the best taste in music 🎶",
               "You're smarter than you give yourself credit for 🧠", "Talking to you always makes my day better ☀️",
               "You're one of a kind 💎", "Your kindness is a superpower 🦸", "You're cooler than the other side of the pillow 😎",
               "You're proof that good people still exist 💖", "Your energy is everything ⚡", "You'd survive any plot twist 🎬"]
GIFTS = [("a red rose", "🌹"), ("a box of chocolates", "🍫"), ("a teddy bear", "🧸"), ("a diamond ring", "💍"),
         ("a bouquet of flowers", "💐"), ("a plate of hot biryani", "🍗"), ("a handwritten love letter", "💌"),
         ("a cute kitten", "🐱"), ("concert tickets", "🎟️"), ("a filter coffee", "☕"), ("a birthday cake", "🎂"),
         ("a shiny crown", "👑"), ("a starry night sky", "🌌"), ("a gaming headset", "🎧")]


class TodView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=1800)

    async def give(self, inter, kind):
        if kind == "random":
            kind = random.choice(["truth", "dare"])
        text = random.choice(TRUTHS if kind == "truth" else DARES)
        e = make_embed([title("cz_bio", "😇" if kind == "truth" else "😈", "Truth" if kind == "truth" else "Dare"), "",
                        f"### {text}", f"-# for **{inter.user.display_name}**  ·  pick again below"],
                       PURPLE if kind == "truth" else ui.RED)
        await inter.response.send_message(embed=e, view=TodView())

    @discord.ui.button(label="Truth", emoji="😇", style=discord.ButtonStyle.success)
    async def truth(self, inter, button):
        await self.give(inter, "truth")

    @discord.ui.button(label="Dare", emoji="😈", style=discord.ButtonStyle.danger)
    async def dare(self, inter, button):
        await self.give(inter, "dare")

    @discord.ui.button(label="Random", emoji="🎲", style=discord.ButtonStyle.secondary)
    async def rand(self, inter, button):
        await self.give(inter, "random")


class NhieView(discord.ui.View):
    def __init__(self, text):
        super().__init__(timeout=900)
        self.text, self.votes = text, {}

    def embed(self):
        have = [u for u, v in self.votes.items() if v]
        never = [u for u, v in self.votes.items() if not v]
        return make_embed([title("cz_bio", "🙊", "Never Have I Ever"), "", f"### {self.text}", "",
                           f"🙋  **I have**  ·  `{len(have)}`  " + " ".join(f"<@{u}>" for u in have[:12]),
                           f"🙅  **Never**  ·  `{len(never)}`  " + " ".join(f"<@{u}>" for u in never[:12])])

    async def vote(self, inter, v):
        self.votes[inter.user.id] = v
        await inter.response.edit_message(embed=self.embed(), view=self, allowed_mentions=NO_PINGS)

    @discord.ui.button(label="I have", emoji="🙋", style=discord.ButtonStyle.danger)
    async def have(self, inter, button):
        await self.vote(inter, True)

    @discord.ui.button(label="Never", emoji="🙅", style=discord.ButtonStyle.success)
    async def never(self, inter, button):
        await self.vote(inter, False)

    @discord.ui.button(label="Next", emoji="➡️", style=discord.ButtonStyle.secondary)
    async def nxt(self, inter, button):
        view = NhieView(random.choice([x for x in NHIE if x != self.text]))
        await inter.response.send_message(embed=view.embed(), view=view, allowed_mentions=NO_PINGS)


class MostLikelyView(discord.ui.View):
    def __init__(self, prompt):
        super().__init__(timeout=900)
        self.prompt, self.votes = prompt, {}
        pick = discord.ui.UserSelect(placeholder="Vote for someone…", min_values=1, max_values=1)
        pick.callback = self.vote
        self.add_item(pick)
        self.pick = pick

    def embed(self):
        tally = {}
        for target in self.votes.values():
            tally[target] = tally.get(target, 0) + 1
        top = sorted(tally.items(), key=lambda kv: kv[1], reverse=True)[:5]
        medals = ["🥇", "🥈", "🥉", "4.", "5."]
        return make_embed([title("cz_crown", "👀", "Who's Most Likely To"), "", f"### …{self.prompt}?", "",
                           *([f"{medals[i]}  <@{u}>  ·  `{n}` vote{'s' if n != 1 else ''}" for i, (u, n) in enumerate(top)]
                             or ["-# No votes yet  ·  pick someone below"]),
                           f"-# {len(self.votes)} voted  ·  you can change your vote"], GOLD)

    async def vote(self, inter):
        self.votes[inter.user.id] = self.pick.values[0].id
        await inter.response.edit_message(embed=self.embed(), view=self, allowed_mentions=NO_PINGS)


# ============================================================ MINESWEEPER =====
class Minesweeper(discord.ui.View):
    N, MINES = 5, 4

    def __init__(self, guild_id, player):
        super().__init__(timeout=600)
        self.guild_id, self.player, self.mines, self.open = guild_id, player, set(), set()
        self.done, self.lost, self.message = False, None, None
        for i in range(25):
            b = discord.ui.Button(label="\u200b", style=discord.ButtonStyle.secondary, row=i // 5)
            b.callback = self.click(i)
            self.add_item(b)

    def around(self, i):
        r, c = divmod(i, self.N)
        return [rr * self.N + cc for rr in range(r - 1, r + 2) for cc in range(c - 1, c + 2)
                if 0 <= rr < self.N and 0 <= cc < self.N and (rr, cc) != (r, c)]

    def count(self, i):
        return sum(1 for j in self.around(i) if j in self.mines)

    def reveal(self, i):
        stack = [i]
        while stack:
            k = stack.pop()
            if k in self.open:
                continue
            self.open.add(k)
            if self.count(k) == 0:
                stack += [j for j in self.around(k) if j not in self.open and j not in self.mines]

    def refresh(self):
        for i, b in enumerate(self.children):
            if i in self.open:
                n = self.count(i)
                b.label, b.emoji = (str(n) if n else "·"), None
                b.style = discord.ButtonStyle.primary if n else discord.ButtonStyle.secondary
                b.disabled = True
            elif self.done and i in self.mines:
                b.label, b.emoji = None, ("💥" if i == self.lost else "💣")
                b.style = discord.ButtonStyle.danger if i == self.lost else discord.ButtonStyle.secondary
                b.disabled = True
            else:
                b.label, b.emoji, b.style = "\u200b", None, discord.ButtonStyle.secondary
                b.disabled = self.done

    def embed(self, note=""):
        safe_left = self.N * self.N - self.MINES - len(self.open)
        lines = [title("cz_spark", "💣", "Minesweeper"), "",
                 f"**{self.player.display_name}**, open every safe square without hitting one of the **{self.MINES}** mines!",
                 f"{ui.icon('cz_gauge', '🟦')}  Safe squares left  ›  **{safe_left}**",
                 "-# The number shows how many mines touch that square"]
        if note:
            lines += ["", note]
        return make_embed(lines)

    def click(self, i):
        async def callback(inter):
            if inter.user.id != self.player.id:
                return await fail(inter, "Start your own with /game minesweeper")
            if not self.mines:                                    # first click is always safe
                spots = [k for k in range(25) if k != i and k not in self.around(i)]
                self.mines = set(random.sample(spots, self.MINES))
            note = ""
            if i in self.mines:
                self.done, self.lost = True, i
                self.stop()
                played(self.guild_id, self.player.id)
                note = f"💥  **Boom!** You hit a mine."
            else:
                self.reveal(i)
                if len(self.open) == 25 - self.MINES:
                    self.done = True
                    self.stop()
                    total = add_points(self.guild_id, self.player.id, 12)
                    note = f"{ui.icon('cz_crown', '🏆')}  **Cleared!**  ·  `+12` points  ·  total `{total}`"
            self.refresh()
            await inter.response.edit_message(embed=self.embed(note), view=self)
        return callback


# ================================================================== 2048 =====
class Game2048(discord.ui.View):
    def __init__(self, guild_id, player):
        super().__init__(timeout=900)
        self.guild_id, self.player, self.score, self.done, self.won, self.message = guild_id, player, 0, False, False, None
        self.grid = [[0] * 4 for _ in range(4)]
        self.spawn()
        self.spawn()
        for label, emo, d, row in (("", "⬅️", "left", 0), ("", "⬆️", "up", 0), ("", "⬇️", "down", 0),
                                   ("", "➡️", "right", 0)):
            b = discord.ui.Button(emoji=emo, style=discord.ButtonStyle.primary, row=row)
            b.callback = self.move(d)
            self.add_item(b)
        stop = discord.ui.Button(label="End", style=discord.ButtonStyle.danger, row=0)
        stop.callback = self.end
        self.add_item(stop)

    def spawn(self):
        empty = [(r, c) for r in range(4) for c in range(4) if self.grid[r][c] == 0]
        if empty:
            r, c = random.choice(empty)
            self.grid[r][c] = 4 if random.random() < 0.1 else 2

    @staticmethod
    def slide(row):
        nums = [n for n in row if n]
        out, gained, i = [], 0, 0
        while i < len(nums):
            if i + 1 < len(nums) and nums[i] == nums[i + 1]:
                out.append(nums[i] * 2)
                gained += nums[i] * 2
                i += 2
            else:
                out.append(nums[i])
                i += 1
        return out + [0] * (4 - len(out)), gained

    def shifted(self, d):
        g = [row[:] for row in self.grid]
        gained = 0
        if d in ("left", "right"):
            for r in range(4):
                row = g[r] if d == "left" else g[r][::-1]
                new, pts = self.slide(row)
                g[r] = new if d == "left" else new[::-1]
                gained += pts
        else:
            for c in range(4):
                col = [g[r][c] for r in range(4)]
                col = col if d == "up" else col[::-1]
                new, pts = self.slide(col)
                new = new if d == "up" else new[::-1]
                for r in range(4):
                    g[r][c] = new[r]
                gained += pts
        return g, gained

    def can_move(self):
        return any(self.shifted(d)[0] != self.grid for d in ("left", "right", "up", "down"))

    def embed(self, note=""):
        cells = []
        for row in self.grid:
            cells.append(" ".join(f"{n:>4}" if n else "   ·" for n in row))
        best = max(max(r) for r in self.grid)
        lines = [title("cz_spark", "🔢", "2048"), "",
                 f"```\n" + "\n".join(cells) + "\n```",
                 f"{ui.icon('cz_gauge', '⭐')}  Score  ›  **{self.score:,}**   ·   Best tile  ›  **{best}**",
                 "-# Slide with the arrows  ·  same numbers join  ·  reach 2048!"]
        if note:
            lines += ["", note]
        return make_embed(lines, GOLD)

    def finish(self, why):
        self.done = True
        self.stop()
        for b in self.children:
            b.disabled = True
        best = max(max(r) for r in self.grid)
        pts = 20 if best >= 2048 else 10 if best >= 1024 else 6 if best >= 512 else 3 if best >= 256 else 1
        total = add_points(self.guild_id, self.player.id, pts, win=best >= 2048)
        return f"{why}  ·  best tile **{best}**  ·  `+{pts}` points  ·  total `{total}`"

    def move(self, d):
        async def callback(inter):
            if inter.user.id != self.player.id:
                return await fail(inter, "Start your own with /game 2048")
            g, gained = self.shifted(d)
            if g == self.grid:
                return await inter.response.defer()
            self.grid, self.score = g, self.score + gained
            self.spawn()
            note = ""
            if not self.won and max(max(r) for r in self.grid) >= 2048:
                self.won = True
                note = "🎉  **2048!** You did it. Keep going for a high score!"
            if not self.can_move():
                note = self.finish(f"{ui.icon('cz_info', '🧱')}  **No moves left**")
            await inter.response.edit_message(embed=self.embed(note), view=self)
        return callback

    async def end(self, inter):
        if inter.user.id != self.player.id:
            return await fail(inter, "Only the player can end this game.")
        await inter.response.edit_message(embed=self.embed(self.finish(f"{ui.icon('cz_stop', '⏹️')}  **Game ended**")), view=self)


# ============================================================= BLACKJACK =====
SUITS, RANKS = "♠♥♦♣", ["A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K"]


def hand_value(cards):
    total = sum(10 if r in "JQK" else 11 if r == "A" else int(r) for r, _ in cards)
    aces = sum(1 for r, _ in cards if r == "A")
    while total > 21 and aces:
        total, aces = total - 10, aces - 1
    return total


def show_cards(cards, hide_second=False):
    return "  ".join("🂠" if hide_second and i == 1 else f"`{r}{s}`" for i, (r, s) in enumerate(cards))


class Blackjack(discord.ui.View):
    def __init__(self, guild_id, player):
        super().__init__(timeout=300)
        self.guild_id, self.player, self.done, self.message = guild_id, player, False, None
        self.deck = [(r, s) for r in RANKS for s in SUITS]
        random.shuffle(self.deck)
        self.me = [self.deck.pop(), self.deck.pop()]
        self.dealer = [self.deck.pop(), self.deck.pop()]

    def embed(self, note=""):
        lines = [title("cz_spark", "🃏", "Blackjack"), "",
                 f"{ui.icon('cz_robot', '🤖')}  **Dealer**  ›  {show_cards(self.dealer, not self.done)}"
                 + (f"  ·  **{hand_value(self.dealer)}**" if self.done else ""),
                 f"{ui.icon('cz_user', '👤')}  **{self.player.display_name}**  ›  {show_cards(self.me)}  ·  **{hand_value(self.me)}**",
                 "", note or "-# Get closer to 21 than the dealer without going over"]
        return make_embed(lines, ui.GREEN if "win" in note.lower() else ui.RED if note and "lose" in note.lower() else PURPLE)

    def settle(self):
        self.done = True
        self.stop()
        for b in self.children:
            b.disabled = True
        me, dealer = hand_value(self.me), hand_value(self.dealer)
        if me > 21:
            played(self.guild_id, self.player.id)
            return "💥  **Bust! You lose.**"
        while hand_value(self.dealer) < 17:
            self.dealer.append(self.deck.pop())
        dealer = hand_value(self.dealer)
        if dealer > 21 or me > dealer:
            bj = me == 21 and len(self.me) == 2
            pts = 12 if bj else 8
            total = add_points(self.guild_id, self.player.id, pts)
            return f"{ui.icon('cz_crown', '🏆')}  **{'Blackjack! ' if bj else ''}You win!**  ·  `+{pts}`  ·  total `{total}`"
        if me == dealer:
            played(self.guild_id, self.player.id)
            return f"{ui.icon('cz_info', '🤝')}  **Push** (a tie)"
        played(self.guild_id, self.player.id)
        return "🤖  **Dealer wins. You lose.**"

    @discord.ui.button(label="Hit", emoji="➕", style=discord.ButtonStyle.primary)
    async def hit(self, inter, button):
        if inter.user.id != self.player.id:
            return await fail(inter, "Start your own with /game blackjack")
        self.me.append(self.deck.pop())
        note = self.settle() if hand_value(self.me) >= 21 else ""
        await inter.response.edit_message(embed=self.embed(note), view=self)

    @discord.ui.button(label="Stand", emoji="✋", style=discord.ButtonStyle.secondary)
    async def stand(self, inter, button):
        if inter.user.id != self.player.id:
            return await fail(inter, "Start your own with /game blackjack")
        await inter.response.edit_message(embed=self.embed(self.settle()), view=self)


# ========================================================= HIGHER / LOWER =====
class HigherLower(discord.ui.View):
    def __init__(self, guild_id, player):
        super().__init__(timeout=300)
        self.guild_id, self.player, self.now, self.streak, self.done = guild_id, player, random.randint(20, 80), 0, False
        self.message, self.history = None, []

    def embed(self, note=""):
        lines = [title("cz_gauge", "📈", "Higher or Lower"), "",
                 f"## Number  ›  `{self.now}`", "Is the next number (1–100) **higher** or **lower**?", "",
                 f"{ui.icon('cz_spark', '🔥')}  Streak  ›  **{self.streak}**",
                 ("-# " + "  ".join(self.history[-10:])) if self.history else None]
        if note:
            lines += ["", note]
        return make_embed(lines, GOLD)

    async def guess(self, inter, higher):
        if inter.user.id != self.player.id:
            return await fail(inter, "Start your own with /game higherlower")
        nxt = random.randint(1, 100)
        while nxt == self.now:
            nxt = random.randint(1, 100)
        right = (nxt > self.now) == higher
        self.history.append(f"{self.now}→{nxt} {'✅' if right else '❌'}")
        self.now = nxt
        if right:
            self.streak += 1
            return await inter.response.edit_message(embed=self.embed("✅  **Correct!** Keep going…"), view=self)
        self.done = True
        self.stop()
        for b in self.children:
            b.disabled = True
        if self.streak:
            total = add_points(self.guild_id, self.player.id, self.streak, win=self.streak >= 5)
            note = f"❌  **Wrong!** Final streak **{self.streak}**  ·  `+{self.streak}` points  ·  total `{total}`"
        else:
            played(self.guild_id, self.player.id)
            note = "❌  **Wrong on the first one!** Try again 😅"
        await inter.response.edit_message(embed=self.embed(note), view=self)

    @discord.ui.button(label="Higher", emoji="⬆️", style=discord.ButtonStyle.success)
    async def up(self, inter, button):
        await self.guess(inter, True)

    @discord.ui.button(label="Lower", emoji="⬇️", style=discord.ButtonStyle.danger)
    async def down(self, inter, button):
        await self.guess(inter, False)


# ============================================================== REACTION =====
class ReactionView(discord.ui.View):
    def __init__(self, guild_id):
        super().__init__(timeout=30)
        self.guild_id, self.go_time, self.winner, self.early = guild_id, None, None, set()
        self.button = discord.ui.Button(label="Wait for green…", style=discord.ButtonStyle.secondary, emoji="⏳")
        self.button.callback = self.press
        self.add_item(self.button)

    async def press(self, inter):
        if self.winner:
            return await inter.response.defer()
        if self.go_time is None:
            self.early.add(inter.user.id)
            return await inter.response.send_message(fun_neon.neon("🚫 Too early! You're out of this round."), ephemeral=True)
        if inter.user.id in self.early:
            return await inter.response.send_message(fun_neon.neon("🚫 You jumped the gun this round."), ephemeral=True)
        self.winner = (inter.user, (time.monotonic() - self.go_time) * 1000)
        self.stop()
        self.button.disabled, self.button.label, self.button.emoji = True, "Done", "🏁"
        total = add_points(self.guild_id, inter.user.id, 5)
        await inter.response.edit_message(embed=make_embed([title("cz_crown", "⚡", "Reaction Test"), "",
            f"🏆  **{inter.user.display_name}** was fastest!", f"⚡  **{self.winner[1]:.0f} ms**  ·  `+5`  ·  total `{total}`"],
            ui.GREEN), view=self)


async def run_reaction(inter):
    view = ReactionView(inter.guild.id)
    await inter.response.send_message(embed=make_embed([title("cz_timer", "⚡", "Reaction Test"), "",
        "When the button turns **green**, press it as fast as you can!", "-# Press too early and you're out"]), view=view)
    msg = await inter.original_response()
    await asyncio.sleep(random.uniform(2.5, 6.5))
    if view.winner:
        return
    view.go_time = time.monotonic()
    view.button.style, view.button.label, view.button.emoji = discord.ButtonStyle.success, "PRESS NOW!", "⚡"
    try:
        await msg.edit(embed=make_embed([title("cz_timer", "⚡", "Reaction Test"), "", "## 🟢  GO GO GO!"], ui.GREEN), view=view)
    except discord.HTTPException:
        return
    view.go_time = time.monotonic()
    await asyncio.sleep(10)
    if not view.winner:
        view.stop()
        view.button.disabled = True
        try:
            await msg.edit(embed=make_embed([title("cz_timer", "⚡", "Reaction Test"), "", "Nobody pressed in time 😴"], ui.RED),
                           view=view)
        except discord.HTTPException:
            pass


# ================================================================= SLOTS =====
REELS = ["🍒", "🍋", "🍇", "🔔", "⭐", "💎", "7️⃣"]
_slot_cool = {}


async def run_slots(inter):
    key = (inter.guild.id, inter.user.id)
    if time.monotonic() - _slot_cool.get(key, 0) < 8:
        return await fail(inter, "The machine is cooling down, try again in a few seconds 🎰")
    _slot_cool[key] = time.monotonic()
    weights = [30, 25, 20, 12, 8, 3, 2]
    final = random.choices(REELS, weights=weights, k=3)

    def card(reels, note="-# Spinning…"):
        return make_embed([title("cz_spark", "🎰", "Slots"), "", f"# {' │ '.join(reels)}", "", note], GOLD)
    await inter.response.send_message(embed=card(random.choices(REELS, k=3)))
    for _ in range(2):
        await asyncio.sleep(0.8)
        await inter.edit_original_response(embed=card(random.choices(REELS, k=3)))
    await asyncio.sleep(0.8)
    a, b, c = final
    if a == b == c:
        pts = 40 if a in ("💎", "7️⃣") else 20 if a in ("⭐", "🔔") else 12
        total = add_points(inter.guild.id, inter.user.id, pts)
        note = f"{ui.icon('cz_crown', '🎉')}  **JACKPOT!** `+{pts}` points  ·  total `{total}`"
    elif a == b or b == c or a == c:
        total = add_points(inter.guild.id, inter.user.id, 3, win=False)
        note = f"✨  **Two of a kind!** `+3` points  ·  total `{total}`"
    else:
        played(inter.guild.id, inter.user.id)
        note = "😅  No match. Spin again!"
    await inter.edit_original_response(embed=card(final, f"**{inter.user.display_name}**  ·  {note}"))


# ================================================================ /fun =====
fun_g = app_commands.Group(name="fun", description="Fun: 8ball, ship, truth or dare, would you rather, jokes…", guild_only=True)
game_g = app_commands.Group(name="game", description="Games: tic tac toe, battleship, snake & ladder, quiz battle…", guild_only=True)


@game_g.command(name="tictactoe", description="Tic Tac Toe against a friend (or me)")
@app_commands.describe(opponent="Who to play (leave empty to play me)")
async def f_ttt(inter: discord.Interaction, opponent: Optional[discord.Member] = None):
    opponent = opponent or inter.guild.me
    if err := check_opponent(inter, opponent):
        return await fail(inter, err)
    host = inter.user

    async def start(i):
        view = TicTacToe(i.guild.id, host, opponent)
        await show(i, view.embed(view.status()), view)
    await challenge(inter, opponent, "Tic Tac Toe", ("cz_spark", "🎮"), start)


@game_g.command(name="connect4", description="Connect Four against a friend (or me)")
@app_commands.describe(opponent="Who to play (leave empty to play me)")
async def f_c4(inter: discord.Interaction, opponent: Optional[discord.Member] = None):
    opponent = opponent or inter.guild.me
    if err := check_opponent(inter, opponent):
        return await fail(inter, err)
    host = inter.user

    async def start(i):
        view = ConnectFour(i.guild.id, host, opponent)
        await show(i, view.embed(f"{ui.icon('cz_timer', '🎯')}  Turn  ›  **{host.display_name}**  🔴"), view)
    await challenge(inter, opponent, "Connect Four", ("cz_spark", "🎮"), start)


@game_g.command(name="rps", description="Rock Paper Scissors against a friend (or me)")
@app_commands.describe(opponent="Who to play (leave empty to play me)")
async def f_rps(inter: discord.Interaction, opponent: Optional[discord.Member] = None):
    opponent = opponent or inter.guild.me
    if err := check_opponent(inter, opponent):
        return await fail(inter, err)
    host = inter.user

    async def start(i):
        view = RockPaperScissors(i.guild.id, host, opponent)
        await show(i, view.embed("-# Pick one: your choice stays secret until both choose"), view)
    await challenge(inter, opponent, "Rock Paper Scissors", ("cz_spark", "✊"), start)


def busy_check(inter):
    if inter.channel.id in _busy_channels:
        return "A game is already running in this channel. Finish it first!"
    return None


@game_g.command(name="trivia", description="A quick quiz question, everyone can answer")
async def f_trivia(inter: discord.Interaction):
    if err := busy_check(inter):
        return await fail(inter, err)
    _busy_channels.add(inter.channel.id)
    try:
        await run_trivia(inter)
    finally:
        _busy_channels.discard(inter.channel.id)


async def start_word_game(inter, cls):
    if err := busy_check(inter):
        return await fail(inter, err)
    _busy_channels.add(inter.channel.id)
    view = cls(inter)
    await inter.response.send_message(embed=view.embed(), view=view)
    view.message = await inter.original_response()


@game_g.command(name="guess", description="Guess the number from 1 to 100")
async def f_guess(inter: discord.Interaction):
    await start_word_game(inter, GuessNumber)


@game_g.command(name="scramble", description="Unscramble the word")
async def f_scramble(inter: discord.Interaction):
    await start_word_game(inter, Scramble)


@game_g.command(name="hangman", description="Classic hangman, everyone can guess")
async def f_hangman(inter: discord.Interaction):
    await start_word_game(inter, Hangman)


@game_g.command(name="typerace", description="Who types the sentence fastest?")
async def f_typerace(inter: discord.Interaction):
    if err := busy_check(inter):
        return await fail(inter, err)
    _busy_channels.add(inter.channel.id)
    try:
        await run_typerace(inter)
    finally:
        _busy_channels.discard(inter.channel.id)


@game_g.command(name="leaderboard", description="Top game players in this server")
async def f_board(inter: discord.Interaction):
    pts = gdata(inter.guild.id)["points"]
    ranked = sorted(((int(u), p) for u, p in pts.items() if p.get("pts", 0) > 0 and inter.guild.get_member(int(u))),
                    key=lambda kv: kv[1]["pts"], reverse=True)[:10]
    medals = ["🥇", "🥈", "🥉"]
    lines = [f"{medals[i] if i < 3 else f'`{i + 1:>2}.`'}  <@{uid}>  ›  **{p['pts']}** pts  ·  {p.get('wins', 0)} wins"
             for i, (uid, p) in enumerate(ranked)]
    me = pts.get(str(inter.user.id), {"pts": 0, "wins": 0, "played": 0})
    await inter.response.send_message(embed=make_embed(
        [title("cz_crown", "🏆", "Game Leaderboard"), f"-# {inter.guild.name}", "",
         *(lines or ["-# No points yet  ·  play `/game tictactoe` or `/game trivia`!"]), "",
         f"{ui.icon('cz_user', '👤')}  **You**  ›  **{me['pts']}** pts  ·  {me.get('wins', 0)} wins  ·  {me.get('played', 0)} played"],
        GOLD), allowed_mentions=NO_PINGS)


@game_g.command(name="memory", description="Memory match: find the pairs (alone or vs a friend)")
@app_commands.describe(opponent="Play against a friend (leave empty to play alone)")
async def g_memory(inter: discord.Interaction, opponent: Optional[discord.Member] = None):
    if opponent is not None and (opponent.bot or opponent.id == inter.user.id):
        opponent = None
    host = inter.user
    if opponent is None:
        view = MemoryMatch(inter.guild.id, host)
        await inter.response.send_message(embed=view.embed(), view=view)
        view.message = await inter.original_response()
        return

    async def start(i):
        view = MemoryMatch(i.guild.id, host, opponent)
        await show(i, view.embed(), view)
    await challenge(inter, opponent, "Memory Match", ("cz_spark", "🧠"), start)


@game_g.command(name="battleship", description="Battleship: sink my 3 hidden ships in 15 shots")
async def g_battleship(inter: discord.Interaction):
    view = Battleship(inter.guild.id, inter.user)
    await inter.response.send_message(embed=view.embed(), view=view)
    view.message = await inter.original_response()


@game_g.command(name="snakeladder", description="Snake & Ladder against a friend (or me)")
@app_commands.describe(opponent="Who to play (leave empty to play me)")
async def g_snake(inter: discord.Interaction, opponent: Optional[discord.Member] = None):
    opponent = opponent or inter.guild.me
    if err := check_opponent(inter, opponent):
        return await fail(inter, err)
    host = inter.user

    async def start(i):
        view = SnakeLadder(i.guild.id, host, opponent)
        await show(i, view.embed(), view)
    await challenge(inter, opponent, "Snake & Ladder", ("cz_spark", "🎲"), start)


@game_g.command(name="quizbattle", description="5-question quiz duel against a friend (or me)")
@app_commands.describe(opponent="Who to battle (leave empty to battle me)")
async def g_quizbattle(inter: discord.Interaction, opponent: Optional[discord.Member] = None):
    opponent = opponent or inter.guild.me
    if err := check_opponent(inter, opponent):
        return await fail(inter, err)
    host = inter.user

    async def start(i):
        holder = _Holder()
        await show(i, make_embed([title("cz_bio", "⚔️", "Quiz Battle"), "", "Get ready… first question in 3 seconds"], GOLD),
                   holder)
        await asyncio.sleep(3)
        asyncio.create_task(run_quiz_battle(holder.message, i.guild.id, [host, opponent]))
    await challenge(inter, opponent, "Quiz Battle", ("cz_bio", "⚔️"), start)


@game_g.command(name="wordchain", description="Word chain: each word starts with the last letter of the one before")
async def g_wordchain(inter: discord.Interaction):
    if err := busy_check(inter):
        return await fail(inter, err)
    _busy_channels.add(inter.channel.id)
    await inter.response.defer()
    try:
        await run_word_chain(inter)
    finally:
        _busy_channels.discard(inter.channel.id)


@game_g.command(name="minesweeper", description="Minesweeper: open every safe square, avoid 4 mines")
async def g_mines(inter: discord.Interaction):
    view = Minesweeper(inter.guild.id, inter.user)
    await inter.response.send_message(embed=view.embed(), view=view)


@game_g.command(name="2048", description="Slide and merge the numbers to reach 2048")
async def g_2048(inter: discord.Interaction):
    view = Game2048(inter.guild.id, inter.user)
    await inter.response.send_message(embed=view.embed(), view=view)


@game_g.command(name="blackjack", description="Blackjack against the dealer: get close to 21")
async def g_blackjack(inter: discord.Interaction):
    view = Blackjack(inter.guild.id, inter.user)
    note = view.settle() if hand_value(view.me) == 21 else ""
    await inter.response.send_message(embed=view.embed(note), view=view)


@game_g.command(name="higherlower", description="Is the next number higher or lower? Build a streak")
async def g_hilo(inter: discord.Interaction):
    view = HigherLower(inter.guild.id, inter.user)
    await inter.response.send_message(embed=view.embed(), view=view)


@game_g.command(name="reaction", description="Fastest finger: press when it turns green")
async def g_reaction(inter: discord.Interaction):
    if err := busy_check(inter):
        return await fail(inter, err)
    _busy_channels.add(inter.channel.id)
    try:
        await run_reaction(inter)
    finally:
        _busy_channels.discard(inter.channel.id)


@game_g.command(name="slots", description="Spin the slot machine for points")
async def g_slots(inter: discord.Interaction):
    await run_slots(inter)


@fun_g.command(name="tod", description="Truth or Dare with buttons: everyone can play")
async def f_tod(inter: discord.Interaction):
    await inter.response.send_message(embed=make_embed([title("cz_bio", "🎭", "Truth or Dare"), "",
        "Press **Truth**, **Dare** or **Random**. Each press gives a new one for whoever pressed it!"]), view=TodView())


@fun_g.command(name="nhie", description="Never have I ever: everyone answers")
async def f_nhie(inter: discord.Interaction):
    view = NhieView(random.choice(NHIE))
    await inter.response.send_message(embed=view.embed(), view=view)


@fun_g.command(name="mostlikely", description="Who's most likely to…? Everyone votes")
async def f_mostlikely(inter: discord.Interaction):
    view = MostLikelyView(random.choice(MOST_LIKELY))
    await inter.response.send_message(embed=view.embed(), view=view)


@fun_g.command(name="roast", description="A friendly roast (all in good fun)")
@app_commands.describe(member="Who to roast")
async def f_roast(inter: discord.Interaction, member: discord.Member):
    if member.id == _bot.user.id:
        return await inter.response.send_message(embed=make_embed([title("cz_smile", "🔥", "Roast"), "",
                                                                   "Nice try. I'm unroastable 😎"]))
    await inter.response.send_message(content=member.mention, embed=make_embed([title("cz_smile", "🔥", "Roast"), "",
        f"**{member.display_name}**, {random.choice(ROASTS)}", "-# Just for fun, no hard feelings 🤝"], ui.RED),
        allowed_mentions=discord.AllowedMentions(users=[member]))


@fun_g.command(name="fortune", description="Open a fortune cookie")
async def f_fortune(inter: discord.Interaction):
    await inter.response.send_message(embed=make_embed([title("cz_spark", "🥠", "Fortune Cookie"), "",
        f"### {random.choice(FORTUNES)}", f"-# for **{inter.user.display_name}**"], GOLD))


@fun_g.command(name="8ball", description="Ask the magic 8-ball a question")
@app_commands.describe(question="Your yes/no question")
async def f_8ball(inter: discord.Interaction, question: app_commands.Range[str, 1, 200]):
    await inter.response.send_message(embed=make_embed([title("cz_spark", "🎱", "Magic 8-Ball"), "",
                                                        f"❓  {question}", f"🎱  **{random.choice(EIGHT_BALL)}**"]))


@fun_g.command(name="coinflip", description="Heads or tails")
async def f_coin(inter: discord.Interaction):
    side = random.choice(["HEADS", "TAILS"])
    await inter.response.send_message(embed=make_embed([title("cz_spark", "🪙", "Coin Flip"), "", f"## 🪙  {side}"], GOLD))


@fun_g.command(name="dice", description="Roll dice")
@app_commands.describe(count="How many dice (1-6)", sides="Sides on each die (default 6)")
async def f_dice(inter: discord.Interaction, count: app_commands.Range[int, 1, 6] = 1,
                 sides: app_commands.Range[int, 2, 100] = 6):
    rolls = [random.randint(1, sides) for _ in range(count)]
    await inter.response.send_message(embed=make_embed([title("cz_spark", "🎲", "Dice Roll"), "",
                                                        "## " + "   ".join(f"🎲 {r}" for r in rolls),
                                                        f"-# {count}d{sides}  ·  total **{sum(rolls)}**"], GOLD))


@fun_g.command(name="ship", description="How well do two people match?")
@app_commands.describe(first="First person", second="Second person (default: you)")
async def f_ship(inter: discord.Interaction, first: discord.Member, second: Optional[discord.Member] = None):
    second = second or inter.user
    a, b = sorted([first.id, second.id])
    pct = 100 if a == b else stable_number("ship", a, b)
    name = (first.display_name[:len(first.display_name) // 2 + 1] + second.display_name[len(second.display_name) // 2:])
    verdict = ("Soulmates 💍" if pct >= 90 else "Perfect match 💖" if pct >= 75 else "Cute couple 💕" if pct >= 55
               else "Could work 🙂" if pct >= 35 else "Just friends 🤝" if pct >= 15 else "Run! 🏃")
    await inter.response.send_message(embed=make_embed(
        [title("cz_like", "💞", "Love Meter"), "", f"**{first.display_name}**  💗  **{second.display_name}**", "",
         f"`{bar(pct, 12)}`  **{pct}%**", f"### {verdict}", f"-# Ship name: **{name}**"], PINK), allowed_mentions=NO_PINGS)


@fun_g.command(name="rate", description="I rate anything from 0 to 10")
@app_commands.describe(thing="What should I rate?")
async def f_rate(inter: discord.Interaction, thing: app_commands.Range[str, 1, 100]):
    n = stable_number("rate", thing, mod=11)
    await inter.response.send_message(embed=make_embed([title("cz_spark", "⭐", "Rating"), "", f"**{thing}**",
                                                        f"{'⭐' * n}{'☆' * (10 - n)}  **{n}/10**"], GOLD),
                                      allowed_mentions=NO_PINGS)


@fun_g.command(name="truth", description="A truth question")
async def f_truth(inter: discord.Interaction):
    await inter.response.send_message(embed=make_embed([title("cz_bio", "😇", "Truth"), "", f"### {random.choice(TRUTHS)}"]))


@fun_g.command(name="dare", description="A dare")
async def f_dare(inter: discord.Interaction):
    await inter.response.send_message(embed=make_embed([title("cz_bio", "😈", "Dare"), "", f"### {random.choice(DARES)}"], ui.RED))


@fun_g.command(name="wyr", description="Would you rather… everyone votes")
async def f_wyr(inter: discord.Interaction):
    a, b = random.choice(WYR)
    view = WyrView(a, b)
    await inter.response.send_message(embed=view.embed(), view=view)


@fun_g.command(name="joke", description="A clean joke")
async def f_joke(inter: discord.Interaction):
    await inter.response.send_message(embed=make_embed([title("cz_smile", "😂", "Joke"), "", random.choice(JOKES)], GOLD))


@fun_g.command(name="avatar", description="Someone's profile picture, big")
@app_commands.describe(member="Whose avatar (default: you)")
async def f_avatar(inter: discord.Interaction, member: Optional[discord.Member] = None):
    member = member or inter.user
    e = make_embed([title("cz_avatar", "🖼️", member.display_name[:40]),
                    f"-# [Open full size]({member.display_avatar.with_size(1024).url})"])
    e.set_image(url=member.display_avatar.with_size(1024).url)
    await inter.response.send_message(embed=e)


# ================================================================= /love =====
DATES = [("a walk on Marina Beach at sunset", "🌊"), ("filter coffee and long talks", "☕"),
         ("midnight biryani hunt", "🍗"), ("first day first show at the theatre", "🎬"),
         ("a bike ride on ECR", "🏍️"), ("rain, tea kadai and bajji", "☔"), ("stargazing on the terrace", "✨"),
         ("a day trip to Pondicherry", "🏖️"), ("ice cream at the mall", "🍦"), ("a temple festival and jigarthanda", "🍧"),
         ("cooking dinner together", "🍳"), ("a long drive with your playlist", "🚗"), ("a picnic in the park", "🧺"),
         ("gaming all night together", "🎮"), ("watching the sunrise at the beach", "🌅")]


def rel(guild_id, user_id):
    return gdata(guild_id)["rel"].get(str(user_id))


def set_rel(guild_id, a, b, kind):
    r = gdata(guild_id)["rel"]
    since = time.time()
    dates = (r.get(str(a)) or {}).get("dates", 0)
    r[str(a)] = {"with": b, "type": kind, "since": since, "dates": dates}
    r[str(b)] = {"with": a, "type": kind, "since": since, "dates": dates}
    _save()


def clear_rel(guild_id, a):
    r = gdata(guild_id)["rel"]
    info = r.pop(str(a), None)
    if info:
        r.pop(str(info["with"]), None)
    _save()
    return info


class Proposal(discord.ui.View):
    def __init__(self, guild_id, asker, target, kind):
        super().__init__(timeout=300)
        self.guild_id, self.asker, self.target, self.kind, self.message = guild_id, asker, target, kind, None

    @discord.ui.button(label="Accept", style=discord.ButtonStyle.success, emoji="💖")
    async def yes(self, inter, button):
        if inter.user.id != self.target.id:
            return await fail(inter, f"Only {self.target.display_name} can answer 👀")
        for uid in (self.asker.id, self.target.id):
            mine = rel(self.guild_id, uid)
            if mine and not (mine["with"] in (self.asker.id, self.target.id)):
                self.stop()
                return await inter.response.edit_message(embed=make_embed([title("cz_error", "💔", "Too Late"), "",
                    "One of you is already with someone else."], ui.RED), view=None)
        set_rel(self.guild_id, self.asker.id, self.target.id, self.kind)
        self.stop()
        if self.kind == "married":
            lines = [title("cz_crown", "💍", "Just Married"), "",
                     f"## 💒  {self.asker.display_name}  ❤️  {self.target.display_name}",
                     "They said **YES**! 🎉 Congratulations to the newly married couple 🥳💐"]
        else:
            lines = [title("cz_like", "💖", "It's a Yes"), "",
                     f"## {self.asker.display_name}  💕  {self.target.display_name}",
                     "They're officially together now 🥰 Take them on a date with `/love date`!"]
        await inter.response.edit_message(content=None, embed=make_embed(lines, PINK), view=None)

    @discord.ui.button(label="Decline", style=discord.ButtonStyle.danger, emoji="💔")
    async def no(self, inter, button):
        if inter.user.id != self.target.id:
            return await fail(inter, f"Only {self.target.display_name} can answer 👀")
        self.stop()
        await inter.response.edit_message(content=None, embed=make_embed([title("cz_error", "💔", "Rejected"), "",
            f"**{self.target.display_name}** said no to **{self.asker.display_name}** 😢",
            "-# Stay strong, king/queen. Plenty of fish in the sea 🐟"], ui.RED), view=None)

    async def on_timeout(self):
        if self.message:
            try:
                await self.message.edit(content=None, embed=make_embed([title("cz_timer", "⏰", "No Answer"), "",
                    f"**{self.target.display_name}** left **{self.asker.display_name}** on read 💀"], ui.RED), view=None)
            except discord.HTTPException:
                pass


async def ask(inter, member, kind):
    if member.bot or member.id == inter.user.id:
        return await fail(inter, "Pick another real member 😅")
    mine, theirs = rel(inter.guild.id, inter.user.id), rel(inter.guild.id, member.id)
    if kind == "married":
        if mine and mine["type"] == "married":
            return await fail(inter, "You're already married! Use `/love divorce` first 👀")
        if mine and mine["with"] != member.id:
            return await fail(inter, "You're dating someone else. `/love breakup` first 👀")
        if theirs and theirs["with"] != inter.user.id:
            return await fail(inter, f"{member.display_name} is already taken 💔")
    else:
        if mine:
            return await fail(inter, "You're already in a relationship 👀")
        if theirs:
            return await fail(inter, f"{member.display_name} is already taken 💔")
    view = Proposal(inter.guild.id, inter.user, member, kind)
    if kind == "married":
        lines = [title("cz_ring", "💍", "Marriage Proposal"), "",
                 f"{ui.icon('cz_ring', '💍')}  {inter.user.mention} gets down on one knee…",
                 f"### {member.display_name}, will you marry me?", "",
                 f"{ui.icon('cz_timer', '⏰')}  **Answer within**  ›  5 minutes"]
    else:
        lines = [title("cz_heart", "💌", "Love Proposal"), "",
                 f"{ui.icon('cz_rose', '🌹')}  {inter.user.mention} has something to say…",
                 f"### {member.display_name}, will you be mine?", "",
                 f"{ui.icon('cz_timer', '⏰')}  **Answer within**  ›  5 minutes"]
    await inter.response.send_message(content=member.mention, embed=make_embed(lines, PINK), view=view,
                                      allowed_mentions=discord.AllowedMentions(users=[member]))
    view.message = await inter.original_response()


love_g = app_commands.Group(name="love", description="Love, dating and marriage", guild_only=True)


@love_g.command(name="propose", description="Ask someone to be your love")
@app_commands.describe(member="Who you love")
async def l_propose(inter: discord.Interaction, member: discord.Member):
    await ask(inter, member, "dating")


@love_g.command(name="marry", description="Ask someone to marry you")
@app_commands.describe(member="Who you want to marry")
async def l_marry(inter: discord.Interaction, member: discord.Member):
    await ask(inter, member, "married")


@love_g.command(name="divorce", description="End your marriage")
async def l_divorce(inter: discord.Interaction):
    mine = rel(inter.guild.id, inter.user.id)
    if not mine or mine["type"] != "married":
        return await fail(inter, "You're not married.")
    clear_rel(inter.guild.id, inter.user.id)
    await inter.response.send_message(embed=make_embed([title("cz_error", "💔", "Divorced"), "",
        f"**{inter.user.display_name}** and <@{mine['with']}> are no longer married.",
        f"-# Married for {nice_since(mine['since'])}"], ui.RED), allowed_mentions=NO_PINGS)


@love_g.command(name="breakup", description="Break up with your partner")
async def l_breakup(inter: discord.Interaction):
    mine = rel(inter.guild.id, inter.user.id)
    if not mine or mine["type"] != "dating":
        return await fail(inter, "You're not dating anyone.")
    clear_rel(inter.guild.id, inter.user.id)
    await inter.response.send_message(embed=make_embed([title("cz_error", "💔", "Breakup"), "",
        f"**{inter.user.display_name}** broke up with <@{mine['with']}> 🥀",
        f"-# Together for {nice_since(mine['since'])}"], ui.RED), allowed_mentions=NO_PINGS)


def nice_since(ts):
    days = int((time.time() - ts) // 86400)
    return f"{days} day{'s' if days != 1 else ''}" if days else "less than a day"


@love_g.command(name="date", description="Take your partner on a date")
async def l_date(inter: discord.Interaction):
    mine = rel(inter.guild.id, inter.user.id)
    if not mine:
        return await fail(inter, "You need a partner first! Try `/love propose` 💌")
    place, emo = random.choice(DATES)
    vibe = random.randint(60, 100)
    r = gdata(inter.guild.id)["rel"]
    for uid in (str(inter.user.id), str(mine["with"])):
        if uid in r:
            r[uid]["dates"] = r[uid].get("dates", 0) + 1
    _save()
    n = r[str(inter.user.id)]["dates"]
    partner = inter.guild.get_member(mine["with"])
    url = await gif("handhold")
    e = make_embed([title("cz_like", "🌹", "Date Night"), "",
                    f"**{inter.user.display_name}** took **{partner.display_name if partner else 'their partner'}** on",
                    f"### {emo}  {place}", f"💗 Romance  `{bar(vibe)}`  **{vibe}%**", f"-# Date number **{n}**"], PINK)
    if url:
        e.set_image(url=url)
    await inter.response.send_message(embed=e, allowed_mentions=NO_PINGS)


@love_g.command(name="crush", description="Tell me your secret crush (if they like you too, I'll tell you both)")
@app_commands.describe(member="Your crush (only you see this)")
async def l_crush(inter: discord.Interaction, member: discord.Member):
    if member.bot or member.id == inter.user.id:
        return await fail(inter, "Pick another real member 😅")
    crushes = gdata(inter.guild.id).setdefault("crush", {})
    crushes[str(inter.user.id)] = member.id
    _save()
    if crushes.get(str(member.id)) == inter.user.id:
        crushes.pop(str(member.id), None)
        crushes.pop(str(inter.user.id), None)
        _save()
        await inter.response.send_message(fun_neon.neon("💘 It's mutual! I'm telling both of you 👀"), ephemeral=True)
        return await inter.channel.send(content=f"{inter.user.mention} {member.mention}", embed=make_embed([
            title("cz_like", "💘", "It's a Match"), "", f"## {inter.user.display_name}  💞  {member.display_name}",
            "You both have a secret crush on each other! 🥰", "-# Maybe it's time for `/love propose` 💌"], PINK),
            allowed_mentions=discord.AllowedMentions(users=[inter.user, member]))
    await inter.response.send_message(embed=make_embed([title("cz_like", "🤫", "Secret Saved"), "",
        f"Your crush is **{member.display_name}** 💗", "Nobody else knows. If they pick you too, I'll tell you both!"], PINK),
        ephemeral=True)


@love_g.command(name="flirt", description="Send someone a cheesy pickup line")
@app_commands.describe(member="Who to flirt with")
async def l_flirt(inter: discord.Interaction, member: discord.Member):
    await inter.response.send_message(content=member.mention, embed=make_embed([title("cz_like", "😏", "Flirt"), "",
        f"**{inter.user.display_name}** → **{member.display_name}**", f"### {random.choice(PICKUP)}"], PINK),
        allowed_mentions=discord.AllowedMentions(users=[member]))


@love_g.command(name="compliment", description="Say something nice to someone")
@app_commands.describe(member="Who to compliment")
async def l_compliment(inter: discord.Interaction, member: discord.Member):
    await inter.response.send_message(content=member.mention, embed=make_embed([title("cz_like", "💖", "Compliment"), "",
        f"**{inter.user.display_name}** says to **{member.display_name}**:", f"### {random.choice(COMPLIMENTS)}"], PINK),
        allowed_mentions=discord.AllowedMentions(users=[member]))


@love_g.command(name="gift", description="Give someone a virtual gift")
@app_commands.describe(member="Who gets the gift")
async def l_gift(inter: discord.Interaction, member: discord.Member):
    name, emo = random.choice(GIFTS)
    g = gdata(inter.guild.id).setdefault("gifts", {})
    g[str(member.id)] = g.get(str(member.id), 0) + 1
    _save()
    await inter.response.send_message(content=member.mention, embed=make_embed([title("cz_like", "🎁", "Gift"), "",
        f"**{inter.user.display_name}** gave **{member.display_name}** {name}!", f"# {emo}",
        f"-# {member.display_name} has received **{g[str(member.id)]}** gift{'s' if g[str(member.id)] != 1 else ''}"], PINK),
        allowed_mentions=discord.AllowedMentions(users=[member]))


@love_g.command(name="anniversary", description="How long you and your partner have been together")
async def l_anniversary(inter: discord.Interaction):
    mine = rel(inter.guild.id, inter.user.id)
    if not mine:
        return await fail(inter, "You need a partner first! Try `/love propose` 💌")
    days = int((time.time() - mine["since"]) // 86400)
    kind = "married" if mine["type"] == "married" else "together"
    milestone = ("🎉 **Happy 1 year!**" if days >= 365 else "🥳 **Happy 100 days!**" if days >= 100 else
                 "🎂 **One month strong!**" if days >= 30 else "🌱 **A brand new love!**")
    await inter.response.send_message(embed=make_embed([title("cz_like", "💞", "Anniversary"), "",
        f"## {inter.user.display_name}  {'💍' if kind == 'married' else '💕'}  <@{mine['with']}>",
        f"**{days}** day{'s' if days != 1 else ''} {kind}  ·  since <t:{int(mine['since'])}:D>",
        f"🌹 **{mine.get('dates', 0)}** dates so far", "", milestone], PINK), allowed_mentions=NO_PINGS)


@love_g.command(name="profile", description="Relationship card for you or someone")
@app_commands.describe(member="Whose card (default: you)")
async def l_profile(inter: discord.Interaction, member: Optional[discord.Member] = None):
    member = member or inter.user
    mine = rel(inter.guild.id, member.id)
    acts = gdata(inter.guild.id)["acts"].get(str(member.id), {})
    top = sorted(acts.items(), key=lambda kv: kv[1], reverse=True)[:4]
    status = ("💍 **Married** to" if mine and mine["type"] == "married" else "💕 **Dating**" if mine else "🕊️ **Single**")
    lines = [title("cz_like", "💞", member.display_name[:40]), "",
             f"{status}" + (f"  <@{mine['with']}>" if mine else ""),
             (f"{ui.icon('cz_timer', '🕒')}  Together for **{nice_since(mine['since'])}**  ·  🌹 **{mine.get('dates', 0)}** dates"
              if mine else "-# Try `/love propose` 💌")]
    if top:
        lines += ["", "  ·  ".join(f"{ACTIONS.get(k, ('', '✨'))[1]} {k} **{v}**" for k, v in top)]
    e = make_embed(lines, PINK)
    e.set_thumbnail(url=member.display_avatar.url)
    await inter.response.send_message(embed=e, allowed_mentions=NO_PINGS)


# ============================================================= ACTIONS =====
ACTIONS = {   # name: (text with {a} {b}, emoji, needs a target)
    "kiss": ("{a} kisses {b}", "💋", True), "cuddle": ("{a} cuddles {b}", "🫂", True),
    "handhold": ("{a} holds {b}'s hand", "🤝", True), "blowkiss": ("{a} blows a kiss to {b}", "😘", True),
    "carry": ("{a} carries {b}", "🏋️", True), "feed": ("{a} feeds {b}", "🍰", True), "peck": ("{a} gives {b} a little peck", "😚", True),
    "hug": ("{a} hugs {b}", "🤗", True), "pat": ("{a} pats {b}", "🫳", True), "poke": ("{a} pokes {b}", "👉", True),
    "slap": ("{a} slaps {b}", "👋", True), "highfive": ("{a} high-fives {b}", "🙌", True), "wave": ("{a} waves at {b}", "👋", False),
    "bite": ("{a} bites {b}", "😬", True), "tickle": ("{a} tickles {b}", "🤭", True), "bonk": ("{a} bonks {b}", "🔨", True),
    "punch": ("{a} punches {b}", "👊", True), "kick": ("{a} kicks {b}", "🦵", True), "yeet": ("{a} yeets {b}", "🚀", True),
    "cry": ("{a} is crying", "😭", False), "dance": ("{a} is dancing", "💃", False), "laugh": ("{a} is laughing", "😂", False),
    "blush": ("{a} is blushing", "😳", False), "sleep": ("{a} is sleeping", "😴", False), "smile": ("{a} smiles", "😊", False),
    "wink": ("{a} winks", "😉", False), "facepalm": ("{a} facepalms", "🤦", False), "shrug": ("{a} shrugs", "🤷", False),
    "thumbsup": ("{a} gives a thumbs up", "👍", False), "salute": ("{a} salutes", "🫡", False),
    "tableflip": ("{a} flips the table", "😤", False), "run": ("{a} runs away", "🏃", False),
}
LOVE_ACTIONS = ["kiss", "cuddle", "handhold", "blowkiss", "carry", "feed", "peck"]
ACT_ACTIONS = ["hug", "pat", "poke", "slap", "highfive", "wave", "bite", "tickle", "bonk", "punch", "kick", "yeet",
               "cry", "dance", "laugh", "blush", "sleep", "smile", "wink", "facepalm", "shrug", "thumbsup", "salute",
               "tableflip", "run"]


async def do_action(inter, kind, member):
    text, emo, needs = ACTIONS[kind]
    if needs and member is None:
        return await fail(inter, "Pick someone for this one!")
    if member is not None and member.id == inter.user.id:
        return await fail(inter, "Pick someone else 😅")
    await inter.response.defer()
    acts = gdata(inter.guild.id)["acts"].setdefault(str(inter.user.id), {})
    acts[kind] = acts.get(kind, 0) + 1
    _save()
    a = f"**{inter.user.display_name}**"
    b = f"**{member.display_name}**" if member else ""
    if "{b}" in text:
        if member:
            line = text.format(a=a, b=b)
        else:
            base = text.split(" {b}")[0]
            line = (base[:-3] if base.endswith((" at", " to")) else base).format(a=a)
    else:
        line = text.format(a=a) + (f" with {b}" if member else "")
    e = make_embed([f"{emo}  {line}!", f"-# {inter.user.display_name} has done this **{acts[kind]}** time{'s' if acts[kind] != 1 else ''}"],
                   PINK if kind in LOVE_ACTIONS else PURPLE)
    url = await gif(kind)
    if url:
        e.set_image(url=url)
    await inter.followup.send(content=member.mention if member else None, embed=e,
                              allowed_mentions=discord.AllowedMentions(users=[member]) if member else NO_PINGS)


def _register(group, kinds):
    for kind in kinds:
        text, emo, needs = ACTIONS[kind]
        desc = (text.replace("{a} ", "").replace(" {b}", " someone").replace("{b}", "someone")).capitalize()

        def make(k):
            async def cb(inter: discord.Interaction, member: Optional[discord.Member] = None):
                await do_action(inter, k, member)
            return cb
        cb = app_commands.describe(member="Who" if needs else "Who (optional)")(make(kind))
        group.add_command(app_commands.Command(name=kind, description=desc[:100], callback=cb))


act_g = app_commands.Group(name="act", description="Hug, pat, slap, high-five and more, with GIFs", guild_only=True)
_register(love_g, LOVE_ACTIONS)
_register(act_g, ACT_ACTIONS)


# ================================================================== MEMES =====
MEME_API = "https://meme-api.com/gimme/{}/15"
INTERVALS = [5, 10, 15, 30, 60, 120, 180, 360, 720, 1440]


def meme_cfg(guild_id):
    m = gdata(guild_id).setdefault("memes", {})
    m.setdefault("on", False)
    m.setdefault("channel", None)
    m.setdefault("every", 30)               # minutes
    m.setdefault("subs", ["TamilMemes"])
    m.setdefault("last", 0)
    m.setdefault("seen", [])
    return m


def every_text(minutes):
    return f"{minutes} min" if minutes < 60 else f"{minutes // 60} hour{'s' if minutes >= 120 else ''}"


async def fetch_meme(guild_id):
    m = meme_cfg(guild_id)
    subs = list(m["subs"]) or ["TamilMemes"]
    random.shuffle(subs)
    for sub in subs[:3]:
        try:
            js = await http_json(MEME_API.format(sub))
        except Exception:
            continue
        pool = [x for x in js.get("memes", []) if not x.get("nsfw") and not x.get("spoiler")
                and re.search(r"\.(png|jpe?g|gif|webp)$", x.get("url", ""), re.I) and x["url"] not in m["seen"]]
        if pool:
            meme = random.choice(pool)
            m["seen"] = (m["seen"] + [meme["url"]])[-300:]
            _save()
            return meme
    return None


def meme_embed(meme):
    e = fun_neon.NeonEmbed(description=f"### {meme.get('title', '')[:240]}", color=GOLD)
    e.set_image(url=meme["url"])
    return ui.footer(e, f"r/{meme.get('subreddit', '?')}  ·  {meme.get('ups', 0):,} upvotes  ·  CHILL ZONE Memes")


def meme_buttons(meme, guild_id):
    v = MemeView(guild_id)
    if meme.get("postLink"):
        v.add_item(discord.ui.Button(style=discord.ButtonStyle.link, label="Reddit", url=meme["postLink"], emoji="🔗"))
    return v


class MemeView(discord.ui.View):
    def __init__(self, guild_id):
        super().__init__(timeout=600)
        self.guild_id = guild_id

    @discord.ui.button(label="Next meme", emoji="🔄", style=discord.ButtonStyle.primary)
    async def next_meme(self, inter, button):
        await inter.response.defer()
        meme = await fetch_meme(inter.guild.id)
        if meme is None:
            return await fail(inter, "Couldn't get a meme right now. Try again in a bit.")
        await inter.edit_original_response(embed=meme_embed(meme), view=meme_buttons(meme, inter.guild.id))

    @discord.ui.button(label="Auto-post", emoji="⚙️", style=discord.ButtonStyle.secondary)
    async def setup(self, inter, button):
        await open_meme_setup(inter)


def can_admin(member):
    p = getattr(member, "guild_permissions", None)
    return member.id == member.guild.owner_id or bool(p and (p.manage_guild or p.administrator))


async def open_meme_setup(inter):
    if ui.config_locked(inter):
        return await fail(inter, ui.LOCKED_TEXT)
    if not can_admin(inter.user):
        return await fail(inter, "Only admins (Manage Server) can set up auto memes.")
    panel = MemePanel(inter.guild)
    await inter.response.send_message(view=panel, ephemeral=True, allowed_mentions=NO_PINGS)


class SubsModal(discord.ui.Modal):
    def __init__(self, panel):
        super().__init__(title="Meme sources", timeout=600)
        self.panel = panel
        self.box = discord.ui.TextInput(default=", ".join(meme_cfg(panel.guild.id)["subs"]), max_length=200,
                                        placeholder="TamilMemes, Chennai")
        self.add_item(discord.ui.Label(text="Subreddits", description="Comma separated · only safe-for-work memes are posted",
                                       component=self.box))

    async def on_submit(self, inter):
        names = [re.sub(r"^(r/|/r/)", "", n.strip(), flags=re.I) for n in (self.box.value or "").split(",")]
        names = [n for n in names if re.fullmatch(r"[A-Za-z0-9_]{2,30}", n)][:6]
        if not names:
            return await fail(inter, "Write at least one subreddit name, like TamilMemes")
        await inter.response.defer()
        good, bad = [], []
        for n in names:
            try:
                js = await http_json(MEME_API.format(n))
                (good if js.get("memes") else bad).append(n)
            except Exception:
                bad.append(n)
        if not good:
            return await fail(inter, "None of those subreddits worked: " + ", ".join(bad))
        meme_cfg(inter.guild.id)["subs"] = good
        _save()
        await self.panel.refresh(inter)
        if bad:
            await fail(inter, "Skipped (not found or no images): " + ", ".join(bad))


class MemePanel(discord.ui.LayoutView):
    def __init__(self, guild):
        super().__init__(timeout=600)
        self.guild = guild
        self.build()

    def build(self):
        self.clear_items()
        m = meme_cfg(self.guild.id)
        box = discord.ui.Container(accent_colour=GOLD)
        on = m["on"]
        tog = discord.ui.Button(label="ON" if on else "OFF",
                                style=discord.ButtonStyle.success if on else discord.ButtonStyle.secondary,
                                emoji=ui.emoji("cz_on" if on else "cz_off", "🟢" if on else "🔴"))
        tog.callback = self.flip
        box.add_item(discord.ui.Section(discord.ui.TextDisplay(
            f"## {ui.icon('cz_smile', '😂')}  {ui.fancy('AUTO MEMES')}\n-# Fresh Tamil memes on a timer"),
            accessory=tog))
        box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.large))
        chan = self.guild.get_channel(m.get("channel") or 0)
        box.add_item(discord.ui.TextDisplay(f"{ui.icon('cz_hash', '#️⃣')}  **Channel**  ›  {chan.mention if chan else 'not set'}"))
        ch = discord.ui.ChannelSelect(placeholder="Pick the meme channel…", min_values=0, max_values=1,
                                      channel_types=[discord.ChannelType.text],
                                      default_values=[discord.Object(id=m["channel"])] if m.get("channel") else [])
        ch.callback = self.set_channel
        box.add_item(discord.ui.ActionRow(ch))
        box.add_item(discord.ui.Separator(visible=False, spacing=discord.SeparatorSpacing.small))
        box.add_item(discord.ui.TextDisplay(f"{ui.icon('cz_timer', '⏰')}  **Every**  ›  {every_text(m['every'])}"))
        sel = discord.ui.Select(placeholder="Post a meme every…", options=[
            discord.SelectOption(label=f"Every {every_text(n)}", value=str(n), default=n == m["every"], emoji="⏰")
            for n in INTERVALS])
        sel.callback = self.set_every
        box.add_item(discord.ui.ActionRow(sel))
        edit = discord.ui.Button(label="Edit", style=discord.ButtonStyle.secondary, emoji=ui.emoji("cz_pencil", "✏️"))
        edit.callback = self.edit_subs
        box.add_item(discord.ui.Section(discord.ui.TextDisplay(
            f"{ui.icon('cz_link', '🔗')}  **Sources**  ›  " + "  ·  ".join(f"r/{s}" for s in m["subs"])),
            accessory=edit))
        box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
        now = discord.ui.Button(label="Post one now", style=discord.ButtonStyle.primary, emoji=ui.emoji("cz_play", "▶️"))
        now.callback = self.post_now
        box.add_item(discord.ui.ActionRow(now))
        nxt = (f"next <t:{int(m['last'] + m['every'] * 60)}:R>" if on and m.get("last") else
               "starts within a minute" if on and m.get("channel") else "turn it ON and pick a channel")
        box.add_item(discord.ui.TextDisplay(f"-# {nxt}  ·  only safe-for-work memes  ·  no repeats"))
        self.add_item(box)

    async def refresh(self, inter):
        self.build()
        if inter.response.is_done():
            await inter.edit_original_response(view=self)
        else:
            await inter.response.edit_message(view=self)

    async def flip(self, inter):
        m = meme_cfg(inter.guild.id)
        if not m["on"] and not inter.guild.get_channel(m.get("channel") or 0):
            return await fail(inter, "Pick the meme channel first.")
        m["on"] = not m["on"]
        m["last"] = 0
        _save()
        await self.refresh(inter)

    async def set_channel(self, inter):
        values = inter.data.get("values", [])
        meme_cfg(inter.guild.id)["channel"] = int(values[0]) if values else None
        _save()
        await self.refresh(inter)

    async def set_every(self, inter):
        meme_cfg(inter.guild.id)["every"] = int(inter.data.get("values", ["30"])[0])
        _save()
        await self.refresh(inter)

    async def edit_subs(self, inter):
        await inter.response.send_modal(SubsModal(self))

    async def post_now(self, inter):
        m = meme_cfg(inter.guild.id)
        channel = inter.guild.get_channel(m.get("channel") or 0)
        if channel is None:
            return await fail(inter, "Pick the meme channel first.")
        await inter.response.defer()
        ok = await post_meme(inter.guild)
        if not ok:
            await fail(inter, "Couldn't post a meme right now (no new memes, or I can't post there).")


async def post_meme(guild):
    m = meme_cfg(guild.id)
    channel = guild.get_channel(m.get("channel") or 0)
    if channel is None:
        return False
    meme = await fetch_meme(guild.id)
    if meme is None:
        return False
    try:
        await channel.send(embed=meme_embed(meme), view=meme_buttons(meme, guild.id))
    except discord.HTTPException as exc:
        print(f"[fun] meme post failed in {guild.name}: {exc}")
        return False
    return True


async def meme_loop():
    await _bot.wait_until_ready()
    while not _bot.is_closed():
        now = time.time()
        for guild in list(_bot.guilds):
            m = gdata(guild.id).get("memes")
            if not m or not m.get("on") or not m.get("channel"):
                continue
            if now - m.get("last", 0) >= int(m.get("every", 30)) * 60:
                m["last"] = now
                _save()
                try:
                    await post_meme(guild)
                except Exception as exc:
                    print(f"[fun] meme loop error ({guild.name}): {exc}")
        await asyncio.sleep(60)


@app_commands.command(name="meme", description="A fresh Tamil meme (admins: Auto-post sets a meme timer)")
@app_commands.guild_only()
async def meme_cmd(inter: discord.Interaction):
    await inter.response.defer()
    meme = await fetch_meme(inter.guild.id)
    if meme is None:
        return await inter.followup.send(embed=ui.error_card("Couldn't get a meme right now. Try again in a bit."))
    await inter.followup.send(embed=meme_embed(meme), view=meme_buttons(meme, inter.guild.id))


fun_neon.patch_views(globals())      # every game, love and meme panel gets neon buttons and text


# ================================================================= setup =====
def setup_fun(bot):
    global _bot
    if getattr(bot, "_chill_fun", False):
        return
    bot._chill_fun = True
    _bot = bot
    ui.bind(bot)
    _load()
    bot.tree.add_command(game_g)
    bot.tree.add_command(fun_g)
    bot.tree.add_command(love_g)
    bot.tree.add_command(act_g)
    bot.tree.add_command(meme_cmd)
    started = {"done": False}

    async def ready():
        if not started["done"]:
            started["done"] = True
            asyncio.create_task(meme_loop())
    bot.add_listener(ready, "on_ready")
    print("🎮 CHILL ZONE Fun & Games loaded.")
