"""CHILL ZONE now-playing card: an animated GIF shown under the song thumbnail.

Like Beatrice's card, one GIF covers the next ~24 seconds: the progress bar moves
smoothly inside the GIF, so Discord only needs one message edit every 20 seconds.
A blue lightning ring (from the CHILL ZONE logo) spins around the play button
while the song plays. Only Pillow is needed.
"""
import math
import os
import random
import re
from io import BytesIO

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

W, H = 1000, 600             # card size
SS = 2                       # shapes drawn 2x then shrunk for smooth edges
FPS = 3                      # frames per second inside the GIF (ring spin)
OUT_SCALE = 0.8              # GIF is saved at 800x480 (smaller upload, still sharp in Discord)
SECONDS = 24                 # how long one GIF runs (bot edits every 20 s)

NEON = (64, 140, 255)
CYAN = (0, 210, 255)
WHITE = (240, 246, 255)
SOFT = (150, 172, 210)
DIM = (92, 110, 150)
TRACK_BG = (28, 40, 72, 255)

PAD = 54
BAR_Y, BAR_H = 196, 12                  # progress bar (1x coordinates)
PROG_BOX = (0, 172, W, 256)             # area redrawn every frame for the bar + times
CTRL_X, CTRL_Y, BTN_R = W // 2, 306, 54  # big play/pause button
RING_R = 74
EQ_BOX = (W - PAD - 70, 26, W - PAD + 6, 64)

# ---------------------------------------------------------------- fonts -----
# Several fonts in a row: each letter uses the first font that has it, so Tamil,
# fancy names and symbols show up instead of empty boxes.
_DIRS = [r"C:\Windows\Fonts", "/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/opentype/noto",
         "/usr/share/fonts/truetype/noto"]
_CHAIN_REGULAR = ["NotoSans-Regular.ttf", "NotoSansTamil-Regular.ttf", "Nirmala.ttf", "Nirmala.ttc", "NirmalaUI.ttf", "latha.ttf", "segoeui.ttf", "seguisym.ttf", "cambria.ttc",
                  "msyh.ttc", "arial.ttf", "DejaVuSans.ttf", "NotoSansCJK-Regular.ttc"]
_CHAIN_BOLD = ["NotoSans-Bold.ttf", "NotoSansTamil-Bold.ttf", "NirmalaB.ttf", "NirmalaB.ttc", "NirmalaUI-Bold.ttf", "lathab.ttf", "Nirmala.ttc", "segoeuib.ttf", "seguisym.ttf", "cambriab.ttf",
               "msyhbd.ttc", "arialbd.ttf", "DejaVuSans-Bold.ttf", "NotoSansCJK-Bold.ttc"]

try:
    from PIL import features as _features
    _LAYOUT = ImageFont.Layout.RAQM if _features.check("raqm") else ImageFont.Layout.BASIC
except Exception:
    _LAYOUT = None


def _paths(names):
    found = []
    for name in names:
        for folder in _DIRS:
            path = os.path.join(folder, name)
            if os.path.exists(path):
                found.append(path)
                break
    return found


_PATHS = {False: _paths(_CHAIN_REGULAR), True: _paths(_CHAIN_BOLD)}
_font_cache, _glyph_cache, _notdef = {}, {}, {}


def _load(path, size):
    key = (path, size)
    if key not in _font_cache:
        kwargs = {"layout_engine": _LAYOUT} if _LAYOUT is not None else {}
        try:
            _font_cache[key] = ImageFont.truetype(path, size, **kwargs)
        except OSError:
            _font_cache[key] = None
    return _font_cache[key]


def font(size, bold=False):
    for path in _PATHS[bold]:
        f = _load(path, size)
        if f:
            return f
    return ImageFont.load_default(size)


def _has(path, ch):
    """True if the font file has a real glyph for ch (not the empty box)."""
    key = (path, ch)
    if key not in _glyph_cache:
        try:                        # plain layout: no shaping tricks (dotted circles) while testing
            f = ImageFont.truetype(path, 24, layout_engine=ImageFont.Layout.BASIC)
        except OSError:
            f = None
        if f is None:
            _glyph_cache[key] = False
        else:
            if path not in _notdef:
                _notdef[path] = bytes(f.getmask("\U000F0000"))
            mask = f.getmask(ch)
            _glyph_cache[key] = bool(mask.getbbox()) and bytes(mask) != _notdef[path]
    return _glyph_cache[key]


def _plain(ch):
    """Fancy letters (𝐘𝐀𝐒𝐀𝐑, ｙａｓａｒ…) -> normal letters, used when no font has the fancy one."""
    import unicodedata
    return unicodedata.normalize("NFKC", ch)


def _runs(text, size, bold):
    """Split text into (font, piece) runs; letters no font has are dropped."""
    paths = _PATHS[bold] or []
    runs, cur_path, buf = [], None, ""
    import unicodedata
    dropped = False                                           # was the previous letter dropped?
    for ch in text:
        mark = unicodedata.category(ch).startswith("M")          # vowel signs, accents…
        if mark and dropped:
            continue                                          # its letter was dropped: drop the sign too
        if ch.isspace() or ch in "\u200c\u200d" or (mark and cur_path and _has(cur_path, ch)):
            path = cur_path or (paths[0] if paths else None)      # stay in the current run
        elif mark:
            continue
        else:
            path = next((p for p in paths if _has(p, ch)), None)
            if path is None:
                plain = _plain(ch)
                if plain != ch and plain.strip():
                    path = next((p for p in paths if all(_has(p, c) for c in plain)), None)
                    ch = plain if path else ch
                if path is None:
                    dropped = True
                    continue
        dropped = False
        if path != cur_path and buf:
            runs.append((cur_path, buf))
            buf = ""
        cur_path = path
        buf += ch
    if buf:
        runs.append((cur_path, buf))
    return [(_load(p, size) if p else font(size, bold), piece) for p, piece in runs]


def text_w(d, text, size, bold=False):
    return sum(d.textlength(piece, font=f) for f, piece in _runs(text, size, bold))


def draw_text(d, xy, text, size, bold=False, fill=WHITE):
    x, y = xy
    base = font(size, bold)
    ascent = base.getmetrics()[0]
    for f, piece in _runs(text, size, bold):
        d.text((x, y + ascent), piece, font=f, fill=fill, anchor="ls")
        x += d.textlength(piece, font=f)


def fit(d, text, size, bold, max_w):
    text = re.sub(r"\s+", " ", (text or "").strip())
    if text_w(d, text, size, bold) <= max_w:
        return text
    lo, hi = 0, len(text)
    while lo < hi:                                   # longest prefix that fits with …
        mid = (lo + hi + 1) // 2
        if text_w(d, text[:mid].rstrip() + "…", size, bold) <= max_w:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + "…"


def clock(seconds):
    seconds = max(0, int(seconds or 0))
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


# ------------------------------------------------------- drawn once ---------
# Soft "glass" look: pastel blue background with glowing bokeh, a frosted inner panel,
# deep-blue text, and sparkles + a breathing halo that glow while the song plays.
NAVY = (18, 40, 108)
INK = (58, 88, 160)
BLUE = (40, 110, 255)
SKY = (70, 175, 255)
GLASS = (255, 255, 255)
PANEL = (28, 26, W - 28, H - 26)


def _rounded_mask(size, radius):
    mask = Image.new("L", (size[0] * SS, size[1] * SS), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, size[0] * SS - 1, size[1] * SS - 1], radius=radius * SS, fill=255)
    return mask.resize(size, Image.LANCZOS)


def _card_background():
    q = 4
    small = Image.new("RGB", (W // q, H // q))
    sp = small.load()
    for y in range(H // q):
        for x in range(W // q):
            t = (x / (W // q) * 0.6 + y / (H // q) * 0.4)
            sp[x, y] = tuple(int(a + (b - a) * t) for a, b in zip((182, 220, 255), (118, 150, 248)))
    body = small.resize((W, H), Image.BICUBIC).convert("RGBA")
    rnd = random.Random(11)
    bokeh = Image.new("RGBA", (W // q, H // q), (0, 0, 0, 0))
    bd = ImageDraw.Draw(bokeh)
    for _ in range(26):                                   # soft light circles
        x, y, r = rnd.randint(0, W // q), rnd.randint(0, H // q), rnd.randint(4, 16)
        bd.ellipse([x - r, y - r, x + r, y + r], fill=(255, 255, 255, rnd.randint(40, 90)))
    for x, y, r, c in ((30, 10, 60, (120, 200, 255, 90)), (220, 140, 70, (90, 120, 255, 80)), (150, 40, 40, (255, 255, 255, 70))):
        bd.ellipse([x - r, y - r, x + r, y + r], fill=c)
    body = Image.alpha_composite(body, bokeh.filter(ImageFilter.GaussianBlur(3)).resize((W, H), Image.BICUBIC))
    card = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    card.paste(body, (0, 0), _rounded_mask((W, H), 30))
    # frosted inner panel with a glowing white edge
    x0, y0, x1, y1 = PANEL
    panel = Image.new("RGBA", (W * SS, H * SS), (0, 0, 0, 0))
    pd = ImageDraw.Draw(panel)
    pd.rounded_rectangle([x0 * SS, y0 * SS, x1 * SS, y1 * SS], radius=34 * SS, fill=GLASS + (78,))
    pd.rounded_rectangle([x0 * SS, y0 * SS, x1 * SS, y1 * SS], radius=34 * SS, outline=GLASS + (200,), width=3 * SS)
    panel = panel.resize((W, H), Image.LANCZOS)
    glow = panel.getchannel("A").filter(ImageFilter.GaussianBlur(10))
    card = Image.alpha_composite(card, Image.merge("RGBA", (*Image.new("RGB", (W, H), (150, 200, 255)).split(),
                                                            glow.point(lambda v: v // 2))))
    return Image.alpha_composite(card, panel)


_GRAD = None


def _gradient(width, height):
    """Sky -> blue strip, cut from one wide strip made once."""
    global _GRAD
    if _GRAD is None:
        row = Image.new("RGBA", (W * SS, 1))
        for x in range(W * SS):
            t = x / (W * SS - 1)
            row.putpixel((x, 0), tuple(int(a + (b - a) * t) for a, b in zip(SKY, BLUE)) + (255,))
        _GRAD = row
    return _GRAD.resize((max(1, int(width)), int(height)))


def _pill(layer, x0, y, x1, h, radius):
    strip = _gradient(x1 - x0, h)
    mask = Image.new("L", strip.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, strip.width - 1, h - 1], radius=radius, fill=255)
    layer.paste(strip, (int(x0), int(y)), mask)


def _star(d, x, y, s, fill):
    k = s / 3.2
    d.polygon([(x, y - s), (x + k, y - k), (x + s, y), (x + k, y + k), (x, y + s), (x - k, y + k), (x - s, y),
               (x - k, y - k)], fill=fill)


_GLOW = None
SPARKS = [(150, 70), (470, 52), (820, 160), (900, 70), (260, 250), (600, 268), (760, 300), (120, 470),
          (520, 470), (880, 440), (380, 140), (700, 40)]


def _glow_frames(count=12):
    """Breathing blue halo behind the play button + twinkling sparkles (made once)."""
    global _GLOW
    if _GLOW is not None:
        return _GLOW
    frames = []
    for k in range(count):
        t = (1 - math.cos(2 * math.pi * k / count)) / 2      # 0 -> 1 -> 0
        q = 4
        halo = Image.new("RGBA", (W // q, H // q), (0, 0, 0, 0))
        r = (BTN_R + 26 + 16 * t) / q
        cx, cy = CTRL_X / q, CTRL_Y / q
        ImageDraw.Draw(halo).ellipse([cx - r, cy - r, cx + r, cy + r], fill=(80, 160, 255, int(70 + 80 * t)))
        layer = halo.filter(ImageFilter.GaussianBlur(5)).resize((W, H), Image.BICUBIC)
        sl = Image.new("RGBA", (W * SS, H * SS), (0, 0, 0, 0))
        sd = ImageDraw.Draw(sl)
        for n, (x, y) in enumerate(SPARKS):
            phase = (1 - math.cos(2 * math.pi * (k / count + n * 0.37))) / 2
            size = (4 + 7 * phase) * SS
            _star(sd, x * SS, y * SS, size, (255, 255, 255, int(90 + 165 * phase)))
        sl = sl.resize((W, H), Image.LANCZOS)
        sglow = sl.getchannel("A").filter(ImageFilter.GaussianBlur(4))
        layer = Image.alpha_composite(layer, Image.merge("RGBA", (*Image.new("RGB", (W, H), (190, 225, 255)).split(),
                                                                   sglow)))
        frames.append(Image.alpha_composite(layer, sl))
    _GLOW = frames
    return frames


# ------------------------------------------------ drawn once per update -----
def _icon_prev(d, cx, cy, s, c):
    d.polygon([(cx + s * 0.55, cy - s * 0.6), (cx + s * 0.55, cy + s * 0.6), (cx - s * 0.35, cy)], fill=c)
    d.rounded_rectangle([cx - s * 0.65, cy - s * 0.6, cx - s * 0.42, cy + s * 0.6], radius=s * 0.08, fill=c)


def _icon_next(d, cx, cy, s, c):
    d.polygon([(cx - s * 0.55, cy - s * 0.6), (cx - s * 0.55, cy + s * 0.6), (cx + s * 0.35, cy)], fill=c)
    d.rounded_rectangle([cx + s * 0.42, cy - s * 0.6, cx + s * 0.65, cy + s * 0.6], radius=s * 0.08, fill=c)


def _speaker(d, x, cy, s, c, waves):
    d.polygon([(x, cy - s * 0.3), (x + s * 0.35, cy - s * 0.3), (x + s * 0.8, cy - s * 0.7),
               (x + s * 0.8, cy + s * 0.7), (x + s * 0.35, cy + s * 0.3), (x, cy + s * 0.3)], fill=c)
    for i in range(waves):
        r = s * (0.55 + 0.4 * i)
        d.arc([x + s * 0.8 - r, cy - r, x + s * 0.8 + r, cy + r], -45, 45, fill=c, width=max(2, int(s * 0.14)))


def _static_layer(info):
    """Title, artist, controls, volume, chips, bottom strip (everything that doesn't tick)."""
    S = SS
    lw = W * S
    layer = Image.new("RGBA", (lw, H * S), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    pad = PAD * S

    tag = "PAUSED" if info["paused"] else "NOW PLAYING"
    draw_text(d, (pad, 46 * S), tag, 18 * S, True, BLUE)
    draw_text(d, (pad, 72 * S), fit(d, info["title"], 44 * S, True, lw - pad * 2 - 110 * S), 44 * S, True, NAVY)
    draw_text(d, (pad, 128 * S), fit(d, info["artist"] or "Unknown artist", 26 * S, False, lw - pad * 2),
              26 * S, False, INK)

    # controls: prev · big play / pause · next  (solid blue, no circle frame)
    cx, cy = CTRL_X * S, CTRL_Y * S
    _icon_prev(d, cx - 165 * S, cy, 34 * S, BLUE + (255,))
    _icon_next(d, cx + 165 * S, cy, 34 * S, BLUE + (255,))
    ring = BTN_R * S
    disc = _gradient(ring * 2, ring * 2).rotate(-50, resample=Image.BICUBIC)
    m = Image.new("L", disc.size, 0)
    ImageDraw.Draw(m).ellipse([0, 0, disc.width - 1, disc.height - 1], fill=255)
    layer.paste(disc, (cx - ring, cy - ring), m)
    d.ellipse([cx - ring, cy - ring, cx + ring, cy + ring], outline=GLASS + (230,), width=3 * S)
    s = 36 * S
    if info["paused"]:
        px = cx + 7 * S
        d.polygon([(px - s * 0.4, cy - s * 0.62), (px - s * 0.4, cy + s * 0.62), (px + s * 0.62, cy)], fill=GLASS)
    else:
        for x in (cx - s * 0.44, cx + s * 0.14):
            d.rounded_rectangle([x, cy - s * 0.62, x + s * 0.3, cy + s * 0.62], radius=s * 0.12, fill=GLASS)

    # volume: a standing slider on the left, with the speaker on top and the % under it
    vx = (PAD + 30) * S
    vol = max(0, min(100, info["volume"]))
    _speaker(d, vx - 12 * S, 286 * S, 21 * S, BLUE + (255,), 0 if vol == 0 else 1 if vol < 40 else 2)
    top, bottom = 312 * S, 392 * S
    d.rounded_rectangle([vx - 7 * S, top, vx + 7 * S, bottom], radius=7 * S, fill=GLASS + (160,), outline=GLASS + (230,), width=S)
    level = bottom - int((bottom - top) * vol / 100)
    if level < bottom:
        strip = _gradient(bottom - level, 14 * S).rotate(90, expand=True)
        mask = Image.new("L", strip.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, strip.width - 1, strip.height - 1], radius=7 * S, fill=255)
        layer.paste(strip, (vx - 7 * S, level), mask)
    d.ellipse([vx - 13 * S, level - 13 * S, vx + 13 * S, level + 13 * S], fill=GLASS + (255,), outline=BLUE + (255,),
              width=3 * S)
    vt = f"{vol}%"
    draw_text(d, (vx - text_w(d, vt, 18 * S, True) / 2, 404 * S), vt, 18 * S, True, NAVY)

    # chips: volume · loop · autoplay
    chips = [(f"VOLUME {vol}%", True), ("LOOP " + ("ON" if info["loop"] else "OFF"), info["loop"]),
             ("AUTOPLAY " + ("ON" if info["autoplay"] else "OFF"), info["autoplay"])]
    widths = [text_w(d, t, 18 * S, True) + 40 * S for t, _ in chips]
    gap = 14 * S
    x = int((lw - (sum(widths) + gap * (len(chips) - 1))) // 2)
    for (text, on), cw in zip(chips, widths):
        cw = int(cw)
        if on:
            _pill(layer, x, 418 * S, x + cw, 42 * S, 21 * S)
        else:
            d.rounded_rectangle([x, 418 * S, x + cw, 460 * S], radius=21 * S, fill=GLASS + (150,))
        d.rounded_rectangle([x, 418 * S, x + cw, 460 * S], radius=21 * S, outline=GLASS + (230,), width=2 * S)
        draw_text(d, (x + 20 * S, 427 * S), text, 18 * S, True, GLASS if on else INK)
        x += cw + gap

    # bottom strip: requested by · up next
    sy0, sy1 = 484 * S, 534 * S
    d.rounded_rectangle([pad - 14 * S, sy0, lw - pad + 14 * S, sy1], radius=20 * S, fill=GLASS + (150,),
                        outline=GLASS + (230,), width=2 * S)
    ty, fs = sy0 + 12 * S, 20 * S
    label = "Requested by "
    draw_text(d, (pad + 6 * S, ty), label, fs, False, INK)
    lx = pad + 6 * S + text_w(d, label, fs)
    draw_text(d, (lx, ty), fit(d, info["requester"], fs, True, lw // 2 - lx - 24 * S), fs, True, NAVY)
    nl = "Up next: "
    nxt = fit(d, info["up_next"] or "nothing", fs, True, lw // 2 - pad - 130 * S)
    nx = lw - pad - 6 * S - text_w(d, nl, fs) - text_w(d, nxt, fs, True)
    draw_text(d, (nx, ty), nl, fs, False, INK)
    draw_text(d, (nx + text_w(d, nl, fs), ty), nxt, fs, True, NAVY)
    d.ellipse([lw // 2 - 5 * S, sy0 + 20 * S, lw // 2 + 5 * S, sy0 + 30 * S], fill=BLUE + (255,))
    return layer.resize((W, H), Image.LANCZOS)


# ------------------------------------------------------ drawn every frame ---
def _progress(position, duration):
    """The progress bar + times, for the PROG_BOX area."""
    S = SS
    x0b, y0b, x1b, y1b = PROG_BOX
    layer = Image.new("RGBA", ((x1b - x0b) * S, (y1b - y0b) * S), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    by, bh = (BAR_Y - y0b) * S, BAR_H * S
    bx0, bx1 = PAD * S, (W - PAD) * S
    d.rounded_rectangle([bx0, by, bx1, by + bh], radius=bh // 2, fill=GLASS + (150,))
    frac = min(1.0, position / duration) if duration else 1.0
    fill_w = int((bx1 - bx0) * frac)
    if fill_w > 0:
        _pill(layer, bx0, by, bx0 + fill_w, bh, bh // 2)
    kx, ky, kr = bx0 + fill_w, by + bh // 2, 13 * S
    d.ellipse([kx - kr, ky - kr, kx + kr, ky + kr], fill=GLASS + (255,), outline=BLUE + (255,), width=3 * S)
    fs = 21 * S
    draw_text(d, (bx0, by + 26 * S), clock(position), fs, True, INK)
    right = ("-" + clock(duration - position)) if duration else "LIVE"
    draw_text(d, (bx1 - text_w(d, right, fs, True), by + 26 * S), right, fs, True, INK)
    return layer.resize((x1b - x0b, y1b - y0b), Image.LANCZOS)


def _equalizer(step):
    x0, y0, x1, y1 = EQ_BOX
    layer = Image.new("RGBA", ((x1 - x0) * SS, (y1 - y0) * SS), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    s = (y1 - y0) * SS
    for i in range(7):
        h = 0.3 + 0.7 * abs(math.sin(step * 0.9 + i * 1.3))
        bx = i * 10 * SS + 2 * SS
        d.rounded_rectangle([bx, s * (1 - h) / 2 + s * 0.0, bx + 6 * SS, s * (1 + h) / 2], radius=3 * SS,
                            fill=BLUE + (255,))
    return layer.resize((x1 - x0, y1 - y0), Image.LANCZOS)


_bg = None
_prog_cache = {}


def _frame(base, position, duration, step, playing):
    bg, top = base
    frame = bg.copy()
    sec = int(position)                    # bar + clock move once a second, like a real player
    key = (sec, duration)
    if key not in _prog_cache:
        if len(_prog_cache) > 64:
            _prog_cache.clear()
        _prog_cache[key] = _progress(sec, duration)
    if playing:
        frame.alpha_composite(_glow_frames()[step % len(_glow_frames())])
    frame.alpha_composite(top)
    frame.alpha_composite(_prog_cache[key], PROG_BOX[:2])
    if OUT_SCALE != 1:
        frame = frame.resize((int(W * OUT_SCALE), int(H * OUT_SCALE)), Image.BILINEAR)
    return frame


def _to_gif(frames, ms):
    """RGBA frames -> GIF bytes (one shared palette, transparent rounded corners)."""
    first = frames[0]
    flat = Image.new("RGB", first.size, (0, 0, 0))
    flat.paste(first, mask=first.getchannel("A"))
    palette = flat.quantize(colors=255, method=Image.Quantize.FASTOCTREE)
    clear = first.getchannel("A").point(lambda a: 255 if a < 128 else 0)
    out, prev = [], None
    for f in frames:
        flat = Image.new("RGB", f.size, (0, 0, 0))
        flat.paste(f, mask=f.getchannel("A"))
        p = flat.quantize(palette=palette, dither=Image.Dither.NONE)
        p.paste(255, mask=clear)
        if prev is None:
            out.append(p)
        else:                                  # unchanged pixels -> transparent (tiny file)
            a = Image.frombytes("L", p.size, p.tobytes())
            b = Image.frombytes("L", p.size, prev.tobytes())
            changed = ImageChops.difference(a, b).point(lambda v: 255 if v else 0)
            delta = Image.new("P", p.size, 255)
            delta.putpalette(p.getpalette())
            delta.paste(p, mask=changed)
            out.append(delta)
        prev = p
    buf = BytesIO()
    out[0].save(buf, "GIF", save_all=True, append_images=out[1:], duration=ms, transparency=255,
                disposal=1, optimize=False)          # no 'loop': plays once, stops on the last frame
    return buf.getvalue()


def render(*, title, artist, position, duration, paused, volume, loop, autoplay, requester, up_next,
           seconds=SECONDS, still=False, **_):
    """Animated GIF bytes. While playing it runs `seconds` seconds ahead from `position`.
    still=True gives one quick frame (used for instant feedback; the animated one follows)."""
    global _bg
    if _bg is None:
        _bg = _card_background()
    info = {"title": title or "Unknown title", "artist": artist, "paused": bool(paused),
            "volume": int(volume), "loop": bool(loop), "autoplay": bool(autoplay),
            "requester": requester or "Unknown", "up_next": up_next}
    top = _static_layer(info)
    top.alpha_composite(_equalizer(0 if paused else 1), EQ_BOX[:2])
    base = (_bg, top)                       # glow goes between the background and the buttons

    position = float(position or 0)
    duration = float(duration or 0)
    if paused:
        return _to_gif([_frame(base, position, duration, 0, False)], 1000)
    if still:
        return _to_gif([_frame(base, position, duration, 0, True)], 1000)

    count = int(seconds * FPS)
    if duration:
        count = max(1, min(count, int((duration - position) * FPS) + 1))
    frames = [_frame(base, min(duration, position + i / FPS) if duration else position + i / FPS,
                     duration, i, True) for i in range(count)]
    return _to_gif(frames, int(1000 / FPS))


if __name__ == "__main__":            # python player_card.py  -> writes player_preview.gif
    import time
    t = time.time()
    data = render(title="Ala Bolelo - Lyric Video | Jailer 2 | Superstar Rajinikanth", artist="Sun TV",
                  position=19, duration=260, paused=False, volume=50, loop=False, autoplay=False,
                  requester="\u2726 \U0001D418\U0001D400\U0001D412\U0001D400\U0001D411 \u2726", up_next="Hukum")
    open("player_preview.gif", "wb").write(data)
    print("saved player_preview.gif", len(data) // 1024, "KB in", round(time.time() - t, 2), "s")
