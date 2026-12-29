"""Neon glow icons for the music player buttons.

bot.py uploads these to your bot as *application emojis* the first time it starts
(they are then usable in every server). Needs only Pillow.
"""
import math
from io import BytesIO

from PIL import Image, ImageDraw, ImageFilter

S = 512          # draw big, then shrink for smooth edges
OUT = 128        # emoji size Discord likes


# ---------- shapes (each draws onto a 512x512 canvas in the given colour) ----------
def _rr(d, box, r, c):
    d.rounded_rectangle(box, radius=r, fill=c)


def _previous(d, c):
    d.polygon([(382, 130), (382, 382), (192, 256)], fill=c)
    _rr(d, (117, 130, 167, 382), 14, c)


def _skip(d, c):
    d.polygon([(130, 130), (130, 382), (320, 256)], fill=c)
    _rr(d, (345, 130, 395, 382), 14, c)


def _pause(d, c):
    _rr(d, (150, 120, 225, 392), 22, c)
    _rr(d, (287, 120, 362, 392), 22, c)


def _play(d, c):
    d.polygon([(170, 112), (170, 400), (404, 256)], fill=c)


def _stop(d, c):
    _rr(d, (130, 130, 382, 382), 44, c)


def _speaker(d, c):
    d.polygon([(80, 205), (155, 205), (240, 125), (240, 387), (155, 307), (80, 307)], fill=c)


def _waves(d, c, count):
    d.arc([180, 170, 330, 342], -52, 52, fill=c, width=30)
    if count > 1:
        d.arc([150, 110, 400, 402], -52, 52, fill=c, width=30)


def _vol_down(d, c):
    _speaker(d, c)
    _waves(d, c, 1)


def _vol_up(d, c):
    _speaker(d, c)
    _waves(d, c, 2)


def _autoplay(d, c):          # infinity symbol
    a, r = 170, 19
    for i in range(361):
        t = math.radians(i)
        k = 1 + math.sin(t) ** 2
        x, y = 256 + a * math.cos(t) / k * 1.15, 256 + a * math.sin(t) * math.cos(t) / k * 1.15
        d.ellipse([x - r, y - r, x + r, y + r], fill=c)


def _arrow_head(d, c, deg):
    th = math.radians(deg)
    p = (256 + 146 * math.cos(th), 256 + 146 * math.sin(th))
    n = (math.cos(th), math.sin(th))             # outward
    t = (-math.sin(th), math.cos(th))            # clockwise direction
    d.polygon([
        (p[0] + n[0] * 52, p[1] + n[1] * 52),
        (p[0] - n[0] * 52, p[1] - n[1] * 52),
        (p[0] + t[0] * 66, p[1] + t[1] * 66),
    ], fill=c)


def _loop(d, c):
    box = [110, 110, 402, 402]
    d.arc(box, 205, 335, fill=c, width=30)
    d.arc(box, 25, 155, fill=c, width=30)
    _arrow_head(d, c, 335)
    _arrow_head(d, c, 155)


def _like(d, c):
    pts = []
    for i in range(361):
        t = math.radians(i)
        x = 16 * math.sin(t) ** 3
        y = 13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)
        pts.append((256 + x * 11.5, 252 - y * 11.5))
    d.polygon(pts, fill=c)


def _timer(d, c):             # stopwatch / clock
    d.ellipse([112, 140, 400, 428], outline=c, width=34)
    _rr(d, (226, 78, 286, 118), 12, c)
    d.line([(256, 284), (256, 205)], fill=c, width=32)
    d.line([(256, 284), (320, 318)], fill=c, width=32)
    for x, y in ((256, 205), (320, 318)):
        d.ellipse([x - 16, y - 16, x + 16, y + 16], fill=c)


def _headset(d, c):
    d.arc([118, 96, 394, 372], 180, 360, fill=c, width=34)
    _rr(d, (98, 236, 174, 392), 30, c)
    _rr(d, (338, 236, 414, 392), 30, c)


def _dot(d, c):               # small glowing knob for the progress bar
    d.ellipse([176, 176, 336, 336], fill=c)


def _thick_line(d, pts, c, w):
    w = int(w)
    d.line(pts, fill=c, width=w, joint="curve")
    for x, y in pts:
        d.ellipse([x - w / 2, y - w / 2, x + w / 2, y + w / 2], fill=c)


def _ok(d, c):                # tick
    _thick_line(d, [(112, 276), (212, 372), (402, 150)], c, 54)


def _error(d, c):             # cross
    _thick_line(d, [(138, 138), (374, 374)], c, 52)
    _thick_line(d, [(374, 138), (138, 374)], c, 52)


def _user(d, c):              # person
    d.ellipse([188, 92, 324, 228], fill=c)
    d.chord([120, 250, 392, 522], 180, 360, fill=c)


# ---------- bot-profile studio + general card icons ----------
def _masked(shape_fn, mask_fn, c):
    """Draw shape_fn on its own layer and keep only the part inside mask_fn."""
    layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    shape_fn(ImageDraw.Draw(layer), c)
    mask = Image.new("L", (S, S), 0)
    mask_fn(ImageDraw.Draw(mask))
    layer.putalpha(Image.composite(layer.getchannel("A"), Image.new("L", (S, S), 0), mask))
    return layer


def _avatar(d, c):            # person inside a ring
    d.ellipse([70, 70, 442, 442], outline=c, width=30)
    d.ellipse([196, 136, 316, 256], fill=c)
    body = _masked(lambda dd, cc: dd.chord([126, 282, 386, 542], 180, 360, fill=cc),
                   lambda m: m.ellipse([100, 100, 412, 412], fill=255), c)
    d._image.alpha_composite(body)


def _banner(d, c):            # wide picture: frame, sun and hills
    d.rounded_rectangle([58, 128, 454, 384], radius=40, outline=c, width=28)
    d.ellipse([330, 168, 394, 232], fill=c)
    d.polygon([(96, 352), (196, 230), (266, 312), (306, 270), (416, 352)], fill=c)


def _bio(d, c):               # speech bubble with text lines
    d.rounded_rectangle([64, 88, 448, 346], radius=56, outline=c, width=28)
    d.polygon([(138, 330), (138, 430), (240, 330)], fill=c)
    for y, x2 in ((168, 372), (216, 372), (264, 290)):
        _rr(d, (140, y - 13, x2, y + 13), 13, c)


def _name(d, c):              # name tag
    pts = [(92, 256), (196, 136), (430, 136), (430, 376), (196, 376)]
    d.polygon(pts, outline=c, width=28)
    d.line(pts + [pts[0]], fill=c, width=28, joint="curve")
    d.ellipse([168, 230, 220, 282], fill=c)
    _rr(d, (262, 228, 382, 256), 14, c)
    _rr(d, (262, 288, 344, 316), 14, c)


def _reset(d, c):             # circular arrow, anticlockwise
    d.arc([106, 106, 406, 406], 60, 350, fill=c, width=34)
    th = math.radians(350)
    p = (256 + 150 * math.cos(th), 256 + 150 * math.sin(th))
    d.polygon([(p[0] - 62, p[1] - 4), (p[0] + 62, p[1] - 4), (p[0] + 6, p[1] + 74)], fill=c)


def _star4(d, c, cx, cy, r, k=0.26):
    pts = []
    for i in range(8):
        a = math.radians(i * 45 - 90)
        rr = r if i % 2 == 0 else r * k
        pts.append((cx + rr * math.cos(a), cy + rr * math.sin(a)))
    d.polygon(pts, fill=c)


def _spark(d, c):             # big + small sparkle
    _star4(d, c, 226, 280, 170)
    _star4(d, c, 384, 128, 74)


def _crown(d, c):
    d.polygon([(84, 372), (66, 156), (176, 252), (256, 112), (336, 252), (446, 156), (428, 372)], fill=c)
    _rr(d, (84, 394, 428, 436), 18, c)
    for x, y in ((66, 156), (256, 112), (446, 156)):
        d.ellipse([x - 26, y - 26, x + 26, y + 26], fill=c)


def _shield(d, c):
    pts = [(256, 64), (424, 124), (412, 284), (256, 452), (100, 284), (88, 124)]
    d.line(pts + [pts[0]], fill=c, width=30, joint="curve")
    _thick_line(d, [(176, 262), (236, 320), (342, 200)], c, 36)


def _info(d, c):
    d.ellipse([70, 70, 442, 442], outline=c, width=30)
    d.ellipse([228, 132, 284, 188], fill=c)
    _rr(d, (230, 222, 282, 382), 24, c)


def _warn(d, c):
    pts = [(256, 72), (450, 418), (62, 418)]
    d.line(pts + [pts[0]], fill=c, width=32, joint="curve")
    for x, y in pts:
        d.ellipse([x - 16, y - 16, x + 16, y + 16], fill=c)
    _rr(d, (234, 182, 278, 320), 20, c)
    d.ellipse([230, 344, 282, 396], fill=c)


def _server(d, c):            # two stacked server boxes
    for y in (96, 280):
        d.rounded_rectangle([82, y, 430, y + 136], radius=30, outline=c, width=26)
        d.ellipse([136, y + 48, 176, y + 88], fill=c)
        _rr(d, (226, y + 56, 370, y + 80), 12, c)


def _image(d, c):             # photo with a little mountain
    d.rounded_rectangle([78, 92, 434, 420], radius=46, outline=c, width=28)
    d.ellipse([290, 148, 360, 218], fill=c)
    d.polygon([(118, 382), (220, 252), (290, 330), (330, 290), (394, 382)], fill=c)


# ---------- security center + automod center icons ----------
def _switch_on(d, c):
    d.rounded_rectangle([56, 156, 456, 356], radius=100, outline=c, width=28)
    d.ellipse([290, 190, 422, 322], fill=c)


def _switch_off(d, c):
    d.rounded_rectangle([56, 156, 456, 356], radius=100, outline=c, width=28)
    d.ellipse([90, 190, 222, 322], outline=c, width=26)


def _bomb(d, c):
    d.ellipse([84, 150, 368, 434], fill=c)
    _rr(d, (250, 120, 330, 186), 14, c)
    d.arc([290, 40, 440, 190], 180, 290, fill=c, width=22)
    _star4(d, c, 416, 92, 54)


def _siren(d, c):
    d.chord([126, 120, 386, 380], 180, 360, fill=c)
    _rr(d, (126, 250, 386, 330), 10, c)
    _rr(d, (86, 350, 426, 410), 22, c)
    for a in (200, 270, 340):
        t = math.radians(a)
        p1 = (256 + 170 * math.cos(t), 230 + 170 * math.sin(t))
        p2 = (256 + 225 * math.cos(t), 230 + 225 * math.sin(t))
        _thick_line(d, [p1, p2], c, 26)


def _robot(d, c):
    d.rounded_rectangle([96, 160, 416, 420], radius=60, outline=c, width=28)
    d.ellipse([170, 240, 230, 300], fill=c)
    d.ellipse([282, 240, 342, 300], fill=c)
    _rr(d, (196, 344, 316, 370), 12, c)
    _thick_line(d, [(256, 160), (256, 96)], c, 24)
    d.ellipse([228, 60, 284, 116], fill=c)
    _rr(d, (52, 250, 96, 330), 14, c)
    _rr(d, (416, 250, 460, 330), 14, c)


def _spam(d, c):              # stacked speech bubbles
    d.rounded_rectangle([170, 70, 450, 250], radius=46, outline=c, width=24)
    d.rounded_rectangle([62, 210, 342, 390], radius=46, fill=c)
    d.polygon([(110, 380), (110, 450), (190, 380)], fill=c)


def _letter_a(d, c, x, y, h, w):
    _thick_line(d, [(x, y + h), (x + w / 2, y), (x + w, y + h)], c, h * 0.16)
    _thick_line(d, [(x + w * 0.24, y + h * 0.64), (x + w * 0.76, y + h * 0.64)], c, h * 0.14)


def _caps(d, c):              # big A small a
    _letter_a(d, c, 50, 100, 300, 240)
    d.ellipse([310, 250, 440, 380], outline=c, width=30)
    _rr(d, (412, 250, 444, 392), 14, c)


def _invite(d, c):            # envelope
    d.rounded_rectangle([60, 120, 452, 392], radius=40, outline=c, width=28)
    _thick_line(d, [(90, 150), (256, 280), (422, 150)], c, 28)


def _link(d, c):              # two chain links
    for box in ([60, 190, 290, 322], [222, 190, 452, 322]):
        d.rounded_rectangle(box, radius=66, outline=c, width=34)


def _mention(d, c):           # @
    d.ellipse([180, 180, 324, 324], outline=c, width=30)
    d.arc([70, 70, 442, 442], 40, 360, fill=c, width=32)
    _thick_line(d, [(324, 200), (324, 268)], c, 30)
    d.arc([324, 196, 440, 316], 0, 180, fill=c, width=30)


def _clip(d, c):              # paperclip
    d.arc([150, 60, 330, 240], 180, 360, fill=c, width=30)
    _thick_line(d, [(150, 150), (150, 360)], c, 30)
    _thick_line(d, [(330, 150), (330, 380)], c, 30)
    d.arc([150, 300, 330, 470], 0, 180, fill=c, width=30)
    _thick_line(d, [(240, 160), (240, 360)], c, 28)


def _badword(d, c):           # bubble with !
    d.rounded_rectangle([64, 88, 448, 346], radius=56, outline=c, width=28)
    d.polygon([(138, 330), (138, 430), (240, 330)], fill=c)
    _rr(d, (234, 140, 278, 250), 20, c)
    d.ellipse([230, 268, 282, 320], fill=c)


def _copy(d, c):              # duplicate
    d.rounded_rectangle([70, 70, 330, 330], radius=40, outline=c, width=28)
    d.rounded_rectangle([182, 182, 442, 442], radius=40, fill=c)


def _smile(d, c):
    d.ellipse([70, 70, 442, 442], outline=c, width=30)
    d.ellipse([178, 178, 222, 222], fill=c)
    d.ellipse([290, 178, 334, 222], fill=c)
    d.arc([160, 200, 352, 360], 20, 160, fill=c, width=30)


def _people(d, c):            # mass join
    for x, y, r in ((256, 150, 62), (130, 200, 48), (382, 200, 48)):
        d.ellipse([x - r, y - r, x + r, y + r], fill=c)
    d.chord([150, 230, 362, 470], 180, 360, fill=c)
    d.chord([40, 260, 220, 440], 180, 360, fill=c)
    d.chord([292, 260, 472, 440], 180, 360, fill=c)


def _zalgo(d, c):             # glitchy Z
    _thick_line(d, [(120, 130), (392, 130), (120, 382), (392, 382)], c, 40)
    for x, y in ((90, 70), (230, 60), (410, 70), (160, 440), (300, 450), (430, 430)):
        _rr(d, (x - 22, y - 9, x + 22, y + 9), 6, c)


def _lock(d, c):
    d.arc([160, 70, 352, 262], 180, 360, fill=c, width=34)
    _thick_line(d, [(160, 166), (160, 232)], c, 34)
    _thick_line(d, [(352, 166), (352, 232)], c, 34)
    d.rounded_rectangle([110, 220, 402, 440], radius=40, fill=c)


def _gavel(d, c):
    head = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    hd = ImageDraw.Draw(head)
    _rr(hd, (176, 110, 400, 190), 22, c)
    _rr(hd, (268, 190, 308, 380), 16, c)
    head = head.rotate(40, center=(288, 220), resample=Image.BICUBIC)
    d._image.alpha_composite(head)
    _rr(d, (70, 400, 300, 444), 18, c)


def _checklist(d, c):         # whitelist
    for i, y in enumerate((120, 256, 392)):
        _thick_line(d, [(70, y), (102, y + 30), (152, y - 30)], c, 26)
        _rr(d, (200, y - 18, 440, y + 18), 18, c)


def _block(d, c):             # blacklist: no-entry
    d.ellipse([70, 70, 442, 442], outline=c, width=34)
    _thick_line(d, [(140, 372), (372, 140)], c, 34)


def _hash(d, c):              # log channel
    for x in (200, 312):
        _thick_line(d, [(x + 24, 80), (x - 24, 432)], c, 30)
    for y in (196, 316):
        _thick_line(d, [(90, y), (430, y)], c, 30)


def _gear(d, c):
    for i in range(8):
        a = math.radians(i * 45)
        x, y = 256 + 170 * math.cos(a), 256 + 170 * math.sin(a)
        _thick_line(d, [(256 + 110 * math.cos(a), 256 + 110 * math.sin(a)), (x, y)], c, 64)
    d.ellipse([110, 110, 402, 402], fill=c)
    d.ellipse([196, 196, 316, 316], fill=(0, 0, 0, 0))


def _gauge(d, c):             # threshold meter
    d.arc([70, 110, 442, 482], 180, 360, fill=c, width=34)
    _thick_line(d, [(256, 296), (360, 190)], c, 30)
    d.ellipse([222, 262, 290, 330], fill=c)


# ---------- server logs icons ----------
def _person(d, c, cx=210):
    d.ellipse([cx - 70, 96, cx + 70, 236], fill=c)
    d.chord([cx - 140, 262, cx + 140, 542], 180, 360, fill=c)


def _join(d, c):              # person with +
    _person(d, c)
    _rr(d, (360, 236, 392, 380), 14, c)
    _rr(d, (304, 292, 448, 324), 14, c)


def _leave(d, c):             # person with -
    _person(d, c)
    _rr(d, (304, 292, 448, 324), 14, c)


def _trash(d, c):
    _rr(d, (96, 118, 416, 154), 16, c)
    _rr(d, (206, 76, 306, 118), 14, c)
    d.polygon([(128, 176), (384, 176), (360, 440), (152, 440)], outline=c, width=26)
    d.line([(128, 176), (384, 176), (360, 440), (152, 440), (128, 176)], fill=c, width=26, joint="curve")
    for x in (210, 256, 302):
        _rr(d, (x - 10, 220, x + 10, 396), 10, c)


def _pencil(d, c):
    body = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    bd = ImageDraw.Draw(body)
    _rr(bd, (196, 70, 316, 370), 24, c)
    bd.polygon([(196, 380), (316, 380), (256, 468)], fill=c)
    _rr(bd, (196, 112, 316, 132), 6, (0, 0, 0, 0))
    body = body.rotate(-45, center=(256, 270), resample=Image.BICUBIC)
    d._image.alpha_composite(body)


def _speaker_body(d, c):
    d.polygon([(70, 196), (150, 196), (250, 110), (250, 402), (150, 316), (70, 316)], fill=c)


def _speaker(d, c):
    _speaker_body(d, c)
    d.arc([200, 166, 340, 346], -50, 50, fill=c, width=26)
    d.arc([200, 106, 420, 406], -50, 50, fill=c, width=26)


def _speaker_x(d, c):
    _speaker_body(d, c)
    _thick_line(d, [(304, 196), (424, 316)], c, 30)
    _thick_line(d, [(424, 196), (304, 316)], c, 30)


def _move(d, c):              # two arrows
    _thick_line(d, [(92, 176), (400, 176)], c, 30)
    d.polygon([(380, 120), (452, 176), (380, 232)], fill=c)
    _thick_line(d, [(112, 336), (420, 336)], c, 30)
    d.polygon([(132, 280), (60, 336), (132, 392)], fill=c)


def _unlock(d, c):
    d.arc([200, 60, 392, 252], 180, 360, fill=c, width=34)
    _thick_line(d, [(392, 156), (392, 200)], c, 34)
    d.rounded_rectangle([110, 220, 402, 440], radius=40, fill=c)


def _camera(d, c):
    d.rounded_rectangle([56, 150, 350, 362], radius=44, outline=c, width=28)
    d.polygon([(360, 230), (456, 164), (456, 348), (360, 282)], fill=c)


def _boost(d, c):             # diamond gem
    pts = [(256, 64), (416, 220), (256, 448), (96, 220)]
    d.line(pts + [pts[0]], fill=c, width=30, joint="curve")
    _thick_line(d, [(96, 220), (416, 220)], c, 24)
    _thick_line(d, [(176, 142), (256, 448), (336, 142)], c, 20)


def _scroll(d, c):            # log book
    d.rounded_rectangle([96, 64, 416, 448], radius=40, outline=c, width=28)
    for y, x2 in ((150, 340), (220, 340), (290, 340), (360, 270)):
        _rr(d, (160, y - 13, x2, y + 13), 13, c)


# ---------- extra security / automod / appeals icons ----------
def _hook(d, c):              # fishing hook (phishing)
    _thick_line(d, [(300, 70), (300, 300)], c, 30)
    d.arc([150, 210, 330, 390], 0, 180, fill=c, width=30)
    d.polygon([(150, 300), (196, 250), (120, 236)], fill=c)
    d.ellipse([276, 52, 324, 100], outline=c, width=18)


def _megaphone(d, c):
    d.polygon([(110, 200), (330, 100), (330, 412), (110, 312)], fill=c)
    _rr(d, (70, 200, 120, 312), 14, c)
    _rr(d, (150, 300, 210, 430), 18, c)
    d.arc([300, 180, 450, 332], -60, 60, fill=c, width=26)


def _chars(d, c):             # aaa repeated letters
    for i, x in enumerate((70, 200, 330)):
        d.ellipse([x, 230, x + 110, 340], outline=c, width=26)
        _rr(d, (x + 88, 222, x + 114, 352), 12, c)
    _rr(d, (70, 390, 444, 416), 13, c)


def _panic(d, c):             # siren light with !
    d.ellipse([70, 70, 442, 442], outline=c, width=34)
    _rr(d, (230, 140, 282, 320), 24, c)
    d.ellipse([228, 348, 284, 404], fill=c)


# name -> (shape, neon colour)
# ---------- fun, love and games ----------
def _trophy(d, c):
    d.chord([136, 60, 376, 330], 0, 180, fill=c)
    _rr(d, (136, 60, 376, 200), 10, c)
    d.arc([70, 90, 190, 230], 90, 270, fill=c, width=26)
    d.arc([322, 90, 442, 230], 270, 90, fill=c, width=26)
    _rr(d, (230, 320, 282, 392), 8, c)
    _rr(d, (160, 392, 352, 444), 16, c)


def _medal(d, c):
    d.polygon([(170, 50), (236, 50), (276, 210), (210, 210)], fill=c)
    d.polygon([(342, 50), (276, 50), (236, 210), (302, 210)], fill=c)
    d.ellipse([136, 200, 376, 440], fill=c)


def _ring_o(d, c):            # tic tac toe O
    d.ellipse([110, 110, 402, 402], outline=c, width=58)


def _disc(d, c):              # board counter
    d.ellipse([70, 70, 442, 442], fill=c)


def _tile(d, c):              # board square
    _rr(d, (84, 84, 428, 428), 60, c)


def _dice(d, c):
    _rr(d, (90, 90, 422, 422), 70, c)
    hole = (0, 0, 0, 0)
    for x, y in ((170, 170), (342, 342), (256, 256), (342, 170), (170, 342)):
        d.ellipse([x - 34, y - 34, x + 34, y + 34], fill=hole)


def _heartbreak(d, c):
    _like(d, c)
    _thick_line(d, [(262, 120), (226, 220), (290, 290), (240, 420)], (0, 0, 0, 0), 30)


def _gem_ring(d, c):
    d.ellipse([120, 190, 392, 462], outline=c, width=40)
    d.polygon([(196, 120), (316, 120), (346, 160), (256, 236), (166, 160)], fill=c)


def _gift(d, c):
    _rr(d, (96, 220, 416, 448), 18, c)
    _rr(d, (76, 160, 436, 230), 18, c)
    hole = (0, 0, 0, 0)
    d.rectangle([236, 160, 276, 448], fill=hole)
    d.ellipse([150, 70, 256, 170], outline=c, width=28)
    d.ellipse([256, 70, 362, 170], outline=c, width=28)


def _star5(d, c):
    pts = []
    for i in range(10):
        r = 200 if i % 2 == 0 else 84
        t = math.radians(-90 + i * 36)
        pts.append((256 + r * math.cos(t), 270 + r * math.sin(t)))
    d.polygon(pts, fill=c)


def _fire(d, c):
    d.polygon([(256, 46), (330, 170), (392, 250), (412, 330), (256, 460), (100, 330), (130, 220), (190, 270), (200, 150)],
              fill=c)
    d.ellipse([100, 236, 412, 462], fill=c)
    d.polygon([(256, 250), (316, 340), (256, 420), (196, 340)], fill=(255, 255, 255, 120))


def _game(d, c):
    _rr(d, (60, 160, 452, 360), 100, c)
    hole = (0, 0, 0, 0)
    _rr(d, (126, 244, 226, 276), 8, hole)
    _rr(d, (160, 210, 192, 310), 8, hole)
    d.ellipse([310, 210, 350, 250], fill=hole)
    d.ellipse([350, 270, 390, 310], fill=hole)


def _target(d, c):
    d.ellipse([70, 70, 442, 442], outline=c, width=34)
    d.ellipse([160, 160, 352, 352], outline=c, width=34)
    d.ellipse([226, 226, 286, 286], fill=c)


def _bolt(d, c):
    d.polygon([(300, 50), (130, 290), (240, 290), (200, 462), (382, 210), (270, 210)], fill=c)


def _coin(d, c):
    d.ellipse([80, 80, 432, 432], outline=c, width=34)
    d.ellipse([150, 150, 362, 362], fill=c)


def _bomb(d, c):
    d.ellipse([86, 150, 386, 450], fill=c)
    d.line([(320, 170), (380, 100)], fill=c, width=34)
    _star4(d, c, 404, 78, 60)


def _flag(d, c):
    _rr(d, (110, 60, 146, 460), 12, c)
    d.polygon([(146, 70), (420, 150), (146, 250)], fill=c)


def _question(d, c):
    d.arc([140, 70, 372, 280], 180, 90, fill=c, width=50)
    d.line([(256, 262), (256, 330)], fill=c, width=50)
    d.ellipse([226, 370, 286, 430], fill=c)


def _rose(d, c):
    d.ellipse([150, 60, 362, 272], fill=c)
    d.line([(256, 250), (256, 460)], fill=c, width=26)
    d.ellipse([150, 300, 256, 360], fill=c)
    d.ellipse([256, 340, 362, 400], fill=c)


def _arrow(d, c, ang):
    pts = [(256, 70), (420, 250), (310, 250), (310, 440), (202, 440), (202, 250), (92, 250)]
    t = math.radians(ang)
    rot = [(256 + (x - 256) * math.cos(t) - (y - 256) * math.sin(t),
            256 + (x - 256) * math.sin(t) + (y - 256) * math.cos(t)) for x, y in pts]
    d.polygon(rot, fill=c)


def _boom(d, c):
    pts = []
    for i in range(16):
        r = 210 if i % 2 == 0 else 110
        t = math.radians(i * 22.5)
        pts.append((256 + r * math.cos(t), 256 + r * math.sin(t)))
    d.polygon(pts, fill=c)


def _wave(d, c):
    for y in (170, 270, 370):
        pts = [(x, y + 34 * math.sin((x - 60) / 62)) for x in range(60, 453, 6)]
        d.line(pts, fill=c, width=34, joint="curve")


def _ship(d, c):
    d.polygon([(60, 300), (452, 300), (380, 420), (132, 420)], fill=c)
    _rr(d, (170, 200, 360, 300), 14, c)
    _rr(d, (236, 110, 290, 200), 10, c)


def _snake(d, c):
    d.arc([120, 60, 360, 260], 90, 360, fill=c, width=48)
    d.arc([152, 236, 392, 436], 270, 180, fill=c, width=48)
    d.ellipse([318, 110, 410, 202], fill=c)


def _ladder(d, c):
    _rr(d, (140, 60, 180, 452), 10, c)
    _rr(d, (332, 60, 372, 452), 10, c)
    for y in (120, 210, 300, 390):
        _rr(d, (160, y, 352, y + 34), 8, c)


def _cards(d, c):
    _rr(d, (150, 70, 410, 430), 40, c)
    hole = (0, 0, 0, 0)
    _rr(d, (172, 92, 388, 408), 26, hole)
    _like_small = [(280 + 7 * 16 * math.sin(math.radians(i)) ** 3 / 1.6,
                    250 - 7 * (13 * math.cos(math.radians(i)) - 5 * math.cos(2 * math.radians(i))
                               - 2 * math.cos(3 * math.radians(i)) - math.cos(4 * math.radians(i))) / 1.6)
                   for i in range(361)]
    d.polygon(_like_small, fill=c)


def _cherry(d, c):
    d.ellipse([90, 250, 250, 410], fill=c)
    d.ellipse([262, 270, 422, 430], fill=c)
    d.line([(170, 260), (300, 90), (342, 280)], fill=c, width=24, joint="curve")


def _sword(d, c):
    d.polygon([(400, 60), (452, 60), (452, 112), (200, 364), (148, 312)], fill=c)
    _thick_line(d, [(110, 280), (232, 402)], c, 36)
    _thick_line(d, [(170, 342), (80, 432)], c, 40)


def _rock(d, c):
    d.polygon([(130, 200), (210, 110), (330, 120), (410, 210), (420, 330), (330, 420), (180, 420), (96, 320)], fill=c)


def _scissors(d, c):
    d.ellipse([86, 300, 206, 420], outline=c, width=30)
    d.ellipse([86, 92, 206, 212], outline=c, width=30)
    _thick_line(d, [(190, 210), (430, 360)], c, 34)
    _thick_line(d, [(190, 302), (430, 152)], c, 34)


ICONS = {
    "cz_previous": (_previous, (0, 240, 255)),
    "cz_pause":    (_pause,    (255, 230, 0)),
    "cz_play":     (_play,     (57, 255, 20)),
    "cz_skip":     (_skip,     (0, 240, 255)),
    "cz_vol_down": (_vol_down, (255, 145, 0)),
    "cz_vol_up":   (_vol_up,   (57, 255, 20)),
    "cz_stop":     (_stop,     (255, 23, 68)),
    "cz_autoplay": (_autoplay, (255, 43, 214)),
    "cz_loop":     (_loop,     (0, 229, 255)),
    "cz_like":     (_like,     (255, 45, 117)),
    # small icons used inside the player card text
    "cz_timer":    (_timer,    (255, 230, 0)),
    "cz_volume":   (_vol_up,   (57, 255, 20)),
    "cz_headset":  (_headset,  (255, 145, 0)),
    "cz_dot":      (_dot,      (255, 23, 68)),
    # status-card icons
    "cz_ok":       (_ok,       (57, 255, 20)),
    "cz_error":    (_error,    (255, 23, 68)),
    "cz_user":     (_user,     (0, 240, 255)),
    # bot profile studio
    "cz_avatar":   (_avatar,   (0, 229, 255)),
    "cz_banner":   (_banner,   (190, 70, 255)),
    "cz_bio":      (_bio,      (255, 214, 0)),
    "cz_name":     (_name,     (57, 255, 20)),
    "cz_reset":    (_reset,    (255, 120, 0)),
    "cz_spark":    (_spark,    (90, 170, 255)),
    "cz_image":    (_image,    (255, 45, 170)),
    # general cards
    "cz_crown":    (_crown,    (255, 200, 0)),
    "cz_shield":   (_shield,   (40, 140, 255)),
    "cz_info":     (_info,     (0, 229, 255)),
    "cz_warn":     (_warn,     (255, 170, 0)),
    "cz_server":   (_server,   (150, 110, 255)),
    # security center + automod center
    "cz_on":       (_switch_on,  (57, 255, 20)),
    "cz_off":      (_switch_off, (255, 23, 68)),
    "cz_nuke":     (_bomb,       (255, 60, 60)),
    "cz_raid":     (_siren,      (255, 130, 0)),
    "cz_robot":    (_robot,      (0, 229, 255)),
    "cz_spam":     (_spam,       (255, 214, 0)),
    "cz_caps":     (_caps,       (255, 90, 200)),
    "cz_invite":   (_invite,     (90, 170, 255)),
    "cz_link":     (_link,       (0, 229, 255)),
    "cz_mention":  (_mention,    (190, 70, 255)),
    "cz_clip":     (_clip,       (255, 160, 40)),
    "cz_badword":  (_badword,    (255, 45, 85)),
    "cz_copy":     (_copy,       (120, 200, 255)),
    "cz_smile":    (_smile,      (255, 214, 0)),
    "cz_people":   (_people,     (57, 255, 20)),
    "cz_zalgo":    (_zalgo,      (200, 90, 255)),
    "cz_lock":     (_lock,       (255, 190, 0)),
    "cz_gavel":    (_gavel,      (255, 120, 0)),
    "cz_list":     (_checklist,  (57, 255, 20)),
    "cz_block":    (_block,      (255, 23, 68)),
    "cz_hash":     (_hash,       (90, 170, 255)),
    "cz_gear":     (_gear,       (160, 180, 255)),
    "cz_gauge":    (_gauge,      (0, 229, 255)),
    # server logs
    "cz_join":     (_join,       (57, 255, 20)),
    "cz_leave":    (_leave,      (255, 45, 85)),
    "cz_trash":    (_trash,      (255, 60, 60)),
    "cz_pencil":   (_pencil,     (255, 170, 0)),
    "cz_speaker":  (_speaker,    (57, 255, 20)),
    "cz_speakerx": (_speaker_x,  (255, 45, 85)),
    "cz_move":     (_move,       (0, 229, 255)),
    "cz_unlock":   (_unlock,     (57, 255, 20)),
    "cz_camera":   (_camera,     (190, 70, 255)),
    "cz_boost":    (_boost,      (255, 115, 250)),
    "cz_scroll":   (_scroll,     (90, 170, 255)),
    # extra security / automod / appeals
    "cz_hook":     (_hook,       (255, 90, 60)),
    "cz_megaphone": (_megaphone, (255, 200, 0)),
    "cz_chars":    (_chars,      (0, 229, 255)),
    "cz_panic":    (_panic,      (255, 23, 68)),
    "cz_mail":     (_invite,     (190, 70, 255)),
    # fun, love and games
    "cz_trophy":   (_trophy,     (255, 200, 0)),
    "cz_gold":     (_medal,      (255, 200, 0)),
    "cz_silver":   (_medal,      (200, 215, 235)),
    "cz_bronze":   (_medal,      (230, 130, 60)),
    "cz_o":        (_ring_o,     (0, 229, 255)),
    "cz_x":        (_error,      (255, 45, 120)),
    "cz_dice":     (_dice,       (190, 70, 255)),
    "cz_heart":    (_like,       (255, 70, 160)),
    "cz_heartbreak": (_heartbreak, (255, 45, 85)),
    "cz_ring":     (_gem_ring,   (120, 220, 255)),
    "cz_gift":     (_gift,       (255, 90, 200)),
    "cz_star":     (_star5,      (255, 214, 0)),
    "cz_fire":     (_fire,       (255, 120, 0)),
    "cz_game":     (_game,       (190, 70, 255)),
    "cz_target":   (_target,     (255, 45, 85)),
    "cz_bolt":     (_bolt,       (255, 214, 0)),
    "cz_coin":     (_coin,       (255, 190, 0)),
    "cz_bomb":     (_bomb,       (255, 60, 60)),
    "cz_flag":     (_flag,       (57, 255, 20)),
    "cz_question": (_question,   (0, 229, 255)),
    "cz_rose":     (_rose,       (255, 45, 85)),
    "cz_up":       ((lambda d, c: _arrow(d, c, 0)),   (57, 255, 20)),
    "cz_down":     ((lambda d, c: _arrow(d, c, 180)), (255, 45, 85)),
    "cz_left":     ((lambda d, c: _arrow(d, c, 270)), (0, 229, 255)),
    "cz_right":    ((lambda d, c: _arrow(d, c, 90)),  (0, 229, 255)),
    "cz_boom":     (_boom,       (255, 120, 0)),
    "cz_wave":     (_wave,       (0, 140, 255)),
    "cz_ship":     (_ship,       (160, 180, 255)),
    "cz_snake":    (_snake,      (57, 255, 20)),
    "cz_ladder":   (_ladder,     (255, 170, 0)),
    "cz_cards":    (_cards,      (255, 45, 85)),
    "cz_cherry":   (_cherry,     (255, 45, 85)),
    "cz_sword":    (_sword,      (160, 200, 255)),
    "cz_rock":     (_rock,       (255, 150, 60)),
    "cz_paper":    (_scroll,     (120, 200, 255)),
    "cz_scissors": (_scissors,   (255, 70, 160)),
    # short names: game boards repeat these many times, so a short name keeps the board under Discord's size limit
    "zr":          (_disc,       (255, 45, 85)),
    "zy":          (_disc,       (255, 214, 0)),
    "zu":          (_disc,       (0, 140, 255)),
    "zg":          (_disc,       (57, 255, 20)),
    "zp":          (_disc,       (190, 70, 255)),
    "ze":          (_disc,       (70, 74, 90)),
    "zd":          (_tile,       (60, 64, 80)),
    "zl":          (_tile,       (88, 94, 118)),
}
ICON_NAMES = list(ICONS)


def _neon(shape, color):
    base = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    shape(ImageDraw.Draw(base), color + (255,))

    # bright tube core: the shape shrunk a little and mixed with white
    alpha = base.getchannel("A").filter(ImageFilter.MinFilter(15))
    mix = 0.65 if sum(color) > 300 else 0.0       # dark board tiles stay dark
    core_color = tuple(int(v + (255 - v) * mix) for v in color)
    core = Image.new("RGBA", (S, S), core_color + (255,))
    core.putalpha(alpha)

    wide = base.filter(ImageFilter.GaussianBlur(26))
    mid = base.filter(ImageFilter.GaussianBlur(11))
    out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    for layer in (wide, wide, mid, base, core):
        out = Image.alpha_composite(out, layer)
    return out.resize((OUT, OUT), Image.LANCZOS)


def build_icons(names=None):
    """Return {emoji_name: png_bytes}."""
    result = {}
    for name in names or ICON_NAMES:
        shape, color = ICONS[name]
        buf = BytesIO()
        _neon(shape, color).save(buf, "PNG", optimize=True)
        result[name] = buf.getvalue()
    return result


# ---------- animated (pulsing) icons for the /help panel ----------
# name: (shape, colour). Saved as GIF emojis that slowly "breathe" (glow up and down).
ANIMATED = {
    "cza_home":     (_crown,   (255, 200, 0)),
    "cza_music":    (_headset, (0, 229, 255)),
    "cza_mod":      (_gavel,   (255, 120, 0)),
    "cza_security": (_shield,  (40, 140, 255)),
    "cza_logs":     (_scroll,  (90, 170, 255)),
    "cza_profile":  (_avatar,  (190, 70, 255)),
    "cza_general":  (_robot,   (57, 255, 20)),
    "cza_spark":    (_spark,   (90, 170, 255)),
    "cza_voice":    (_speaker, (0, 229, 255)),
}
ANIMATED_NAMES = list(ANIMATED)
_MATTE = (43, 45, 49)          # Discord dark background, so the glow edges blend in a GIF


def _pulse_frames(shape, color, count=12):
    base = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    shape(ImageDraw.Draw(base), color + (255,))
    alpha = base.getchannel("A").filter(ImageFilter.MinFilter(15))
    wide = base.filter(ImageFilter.GaussianBlur(26))
    mid = base.filter(ImageFilter.GaussianBlur(11))
    frames = []
    for i in range(count):
        t = (1 - math.cos(2 * math.pi * i / count)) / 2          # 0 -> 1 -> 0
        core_color = tuple(int(v + (255 - v) * (0.45 + 0.45 * t)) for v in color)
        core = Image.new("RGBA", (S, S), core_color + (255,))
        core.putalpha(alpha)
        glow = wide.copy()
        glow.putalpha(glow.getchannel("A").point(lambda a, k=0.55 + 0.75 * t: min(255, int(a * k))))
        out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        for layer in (glow, glow, mid, base, core):
            out = Image.alpha_composite(out, layer)
        frames.append(out.resize((OUT, OUT), Image.LANCZOS))
    return frames


def _gif(frames, ms=90):
    out = []
    for f in frames:
        a = f.getchannel("A")
        flat = Image.new("RGB", f.size, _MATTE)
        flat.paste(f, mask=a)
        p = flat.quantize(colors=255, method=Image.Quantize.MEDIANCUT)
        p.paste(255, mask=a.point(lambda v: 255 if v < 40 else 0))
        out.append(p)
    buf = BytesIO()
    out[0].save(buf, "GIF", save_all=True, append_images=out[1:], duration=ms, loop=0,
                transparency=255, disposal=2)
    return buf.getvalue()


def build_animated(names=None):
    """Return {emoji_name: gif_bytes} (animated, pulsing)."""
    return {name: _gif(_pulse_frames(*ANIMATED[name])) for name in names or ANIMATED_NAMES}


if __name__ == "__main__":      # python neon_icons.py  -> writes a preview sheet
    per_row = 7
    rows = (len(ICONS) + per_row - 1) // per_row
    sheet = Image.new("RGBA", (per_row * 140, rows * 150 + 10), (54, 57, 63, 255))
    for i, (name, data) in enumerate(build_icons().items()):
        sheet.alpha_composite(Image.open(BytesIO(data)).convert("RGBA"), ((i % per_row) * 140 + 6, (i // per_row) * 150 + 16))
    sheet.save("neon_preview.png")
    print("saved neon_preview.png")
