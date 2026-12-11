#!/usr/bin/env python3
"""One Image: The Fridge at 3 A.M. -- make.fun entry.

A standard-library-only Python program that draws, pixel by pixel, one
1024x1024 PNG of the inside of a fridge at 3 a.m.: the leftovers holding a
secret meeting around a tiny table, the milk carton standing guard with a
flashlight, and the cake -- one big bite already taken out of it -- wearing
sunglasses and pretending it was never touched. A wall clock reads 3:00,
the eggs sleep below, and the pickles play cards on the top shelf.

No text anywhere: the joke is told by the food itself, so it lands at
thumbnail size. No randomness, no network, no wall clock: two runs write
byte-identical output.

Writes exactly one file: /output/entry.png (mode 0644, dirs 0755).
Exit codes: 0 ok, 1 usage/internal error, 2 output could not be written,
3 gate check failed (size/dimensions).
"""

import math
import os
import struct
import sys
import zlib

W = 1024
H = 1024
OUTPUT_DIR = os.environ.get("FRIDGE_OUTPUT_DIR", "/output")
OUTPUT_PATH = os.path.join(OUTPUT_DIR, "entry.png")
MAX_BYTES = 1_048_576


def _clamp(v):
    return 0 if v < 0 else 255 if v > 255 else int(v)


def _mix(a, b, t):
    """Linear mix of two RGB colours, t in [0, 1]."""
    return (_clamp(a[0] + (b[0] - a[0]) * t),
            _clamp(a[1] + (b[1] - a[1]) * t),
            _clamp(a[2] + (b[2] - a[2]) * t))


class Canvas(object):
    """An RGB pixel buffer with small vector-drawing primitives."""

    def __init__(self, w, h):
        self.w = w
        self.h = h
        self.px = bytearray(w * h * 3)

    # -- low level -----------------------------------------------------
    def _off(self, x, y):
        return (y * self.w + x) * 3

    def set(self, x, y, c):
        if 0 <= x < self.w and 0 <= y < self.h:
            o = self._off(x, y)
            self.px[o] = c[0]
            self.px[o + 1] = c[1]
            self.px[o + 2] = c[2]

    def blend(self, x, y, c, alpha):
        """Blend colour c over pixel (x, y); alpha 0..1."""
        if alpha <= 0.0 or not (0 <= x < self.w and 0 <= y < self.h):
            return
        if alpha >= 1.0:
            self.set(x, y, c)
            return
        o = self._off(x, y)
        self.px[o] = _clamp(self.px[o] + (c[0] - self.px[o]) * alpha)
        self.px[o + 1] = _clamp(self.px[o + 1] + (c[1] - self.px[o + 1]) * alpha)
        self.px[o + 2] = _clamp(self.px[o + 2] + (c[2] - self.px[o + 2]) * alpha)

    def fill(self, c):
        row = bytes(c) * self.w
        for y in range(self.h):
            o = y * self.w * 3
            self.px[o:o + self.w * 3] = row

    def vgrad(self, y0, y1, c_top, c_bot):
        """Vertical gradient between two rows (inclusive)."""
        if y1 <= y0:
            return
        for y in range(max(0, y0), min(self.h, y1 + 1)):
            t = (y - y0) / float(y1 - y0)
            row = bytes(_mix(c_top, c_bot, t)) * self.w
            o = y * self.w * 3
            self.px[o:o + self.w * 3] = row

    # -- filled shapes ---------------------------------------------------
    def _fill_row(self, y, x0, x1, c, alpha=1.0):
        if y < 0 or y >= self.h:
            return
        x0 = max(0, int(math.ceil(x0)))
        x1 = min(self.w - 1, int(math.floor(x1)))
        if x1 < x0:
            return
        if alpha >= 1.0:
            o = self._off(x0, y)
            self.px[o:o + (x1 - x0 + 1) * 3] = bytes(c) * (x1 - x0 + 1)
        else:
            for x in range(x0, x1 + 1):
                self.blend(x, y, c, alpha)

    def rect(self, x0, y0, x1, y1, c, alpha=1.0):
        for y in range(max(0, y0), min(self.h, y1 + 1)):
            self._fill_row(y, x0, x1, c, alpha)

    def ellipse(self, cx, cy, rx, ry, c, alpha=1.0):
        if rx <= 0 or ry <= 0:
            return
        for y in range(max(0, int(cy - ry)), min(self.h, int(cy + ry) + 1)):
            dy = (y - cy) / float(ry)
            if abs(dy) > 1.0:
                continue
            dx = rx * math.sqrt(1.0 - dy * dy)
            self._fill_row(y, cx - dx, cx + dx, c, alpha)

    def circle(self, cx, cy, r, c, alpha=1.0):
        self.ellipse(cx, cy, r, r, c, alpha)

    def rrect(self, x0, y0, x1, y1, r, c, alpha=1.0):
        """Filled rectangle with rounded corners of radius r."""
        self.rect(x0 + r, y0, x1 - r, y1, c, alpha)
        self.rect(x0, y0 + r, x1, y1 - r, c, alpha)
        for cx, cy in ((x0 + r, y0 + r), (x1 - r, y0 + r),
                       (x0 + r, y1 - r), (x1 - r, y1 - r)):
            self.circle(cx, cy, r, c, alpha)

    def poly(self, pts, c, alpha=1.0):
        """Scanline fill of a simple polygon (even-odd rule)."""
        if len(pts) < 3:
            return
        ymin = max(0, int(min(p[1] for p in pts)))
        ymax = min(self.h - 1, int(max(p[1] for p in pts)))
        n = len(pts)
        for y in range(ymin, ymax + 1):
            xs = []
            for i in range(n):
                x0, y0 = pts[i]
                x1, y1 = pts[(i + 1) % n]
                if (y0 <= y < y1) or (y1 <= y < y0):
                    if y1 != y0:
                        xs.append(x0 + (y - y0) * (x1 - x0) / float(y1 - y0))
            xs.sort()
            for i in range(0, len(xs) - 1, 2):
                self._fill_row(y, xs[i], xs[i + 1], c, alpha)

    def line(self, x0, y0, x1, y1, w, c, alpha=1.0):
        """Thick line drawn as a chain of discs."""
        dx = x1 - x0
        dy = y1 - y0
        length = math.hypot(dx, dy)
        steps = max(1, int(length / max(1.0, w * 0.4)) + 1)
        r = w / 2.0
        for i in range(steps + 1):
            t = i / float(steps)
            self.circle(int(round(x0 + dx * t)), int(round(y0 + dy * t)),
                        r, c, alpha)

    def arc(self, cx, cy, r, a0, a1, w, c, alpha=1.0):
        """Arc (angles in radians, 0 = east, positive = clockwise/down)."""
        steps = max(4, int(abs(a1 - a0) * r / 3.0) + 1)
        prev = None
        for i in range(steps + 1):
            a = a0 + (a1 - a0) * i / float(steps)
            p = (cx + r * math.cos(a), cy + r * math.sin(a))
            if prev is not None:
                self.line(int(round(prev[0])), int(round(prev[1])),
                          int(round(p[0])), int(round(p[1])), w, c, alpha)
            prev = p

    def glow(self, cx, cy, rx, ry, c, peak=0.55, steps=14):
        """Soft radial glow: concentric ellipses fading outwards."""
        for i in range(steps, 0, -1):
            t = i / float(steps)
            self.ellipse(cx, cy, rx * t, ry * t, c,
                         alpha=peak * (1.0 - t) * (1.0 - t) * 4.0 / steps)


# ---------------------------------------------------------------------------
# PNG writer (stdlib only): 8-bit RGB, filter None, one zlib stream.
# ---------------------------------------------------------------------------
_SIG = b"\x89PNG\r\n\x1a\n"


def _chunk(tag, data):
    return (struct.pack(">I", len(data)) + tag + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))


def write_png(path, canvas):
    ihdr = struct.pack(">IIBBBBB", canvas.w, canvas.h, 8, 2, 0, 0, 0)
    raw = bytearray()
    stride = canvas.w * 3
    for y in range(canvas.h):
        raw.append(0)  # filter: None
        raw += canvas.px[y * stride:(y + 1) * stride]
    payload = (_chunk(b"IHDR", ihdr)
               + _chunk(b"IDAT", zlib.compress(bytes(raw), 9))
               + _chunk(b"IEND", b""))
    with open(path, "wb") as fh:
        fh.write(_SIG + payload)
    os.chmod(path, 0o644)


# ---------------------------------------------------------------------------
# Colours
# ---------------------------------------------------------------------------
NAVY_TOP = (8, 22, 48)
NAVY_BOT = (22, 50, 92)
WALL_DARK = (10, 26, 54)
LIGHT = (234, 246, 255)
SHELF_GLASS = (168, 205, 238)
WOOD = (122, 74, 34)
WOOD_DARK = (93, 55, 23)
CREAM = (245, 240, 220)
INK = (24, 28, 36)

# ---------------------------------------------------------------------------
# Little face helpers (no text anywhere in the picture)
# ---------------------------------------------------------------------------

def eye(cv, x, y, r=9, look=(0, 0), lid=None):
    """A googly eye: white, dark pupil, optional raised lid line."""
    cv.ellipse(x, y, r, int(r * 1.15), (255, 255, 255))
    cv.circle(x + look[0], y + look[1], max(2, r // 2), INK)
    cv.circle(x + look[0] - 1, y + look[1] - 1, max(1, r // 5), (255, 255, 255))
    if lid is not None:
        cv.line(x - r, y - r - 2, x + r, y - r - 2 + lid, 3, INK)


def sleepy_eye(cv, x, y, r=9):
    """A closed, sleeping eye: a downward curve."""
    cv.arc(x, y - 1, r, math.pi * 0.15, math.pi * 0.85, 3, INK)


def smile(cv, x, y, r=10, a0=math.pi * 0.15, a1=math.pi * 0.85):
    cv.arc(x, y, r, a0, a1, 3, INK)


def frown(cv, x, y, r=9):
    cv.arc(x, y + r, r, math.pi * 1.15, math.pi * 1.85, 3, INK)


def brow(cv, x, y, dx, dy, angry=False):
    """One eyebrow: a short slanted line. angry=True slants it down inward."""
    if angry:
        cv.line(x - 9, y - 6, x + 9, y + 2, 4, INK)
    else:
        cv.line(x - 9, y - 2, x + 9, y - 6, 4, INK)


# ---------------------------------------------------------------------------
# The fridge itself: walls, cold light, clock, shelves
# ---------------------------------------------------------------------------

def draw_fridge(cv):
    # Back wall: cold navy gradient, lighter toward the light at the top.
    cv.vgrad(0, H - 1, NAVY_TOP, NAVY_BOT)
    # Side walls fall into shadow.
    for x in range(0, 84):
        t = (84 - x) / 84.0
        cv.rect(x, 0, x, H - 1, WALL_DARK, alpha=0.42 * t)
    for x in range(W - 84, W):
        t = (x - (W - 84)) / 84.0
        cv.rect(x, 0, x, H - 1, WALL_DARK, alpha=0.42 * t)
    # Faint vertical seams of the fridge liner.
    cv.rect(84, 0, 86, H - 1, (140, 180, 220), alpha=0.10)
    cv.rect(W - 87, 0, W - 85, H - 1, (140, 180, 220), alpha=0.10)

    # Ceiling light bar + glow + cone of cold light.
    cv.glow(512, 62, 430, 150, (190, 220, 255), peak=0.4, steps=36)
    cv.rrect(352, 38, 672, 74, 16, LIGHT)
    cv.rect(368, 44, 656, 48, (255, 255, 255), alpha=0.8)
    cv.poly([(380, 78), (644, 78), (760, 330), (264, 330)],
            (200, 225, 255), alpha=0.07)

    # Wall clock: hands at 3:00 -- it is 3 a.m.
    cx, cy, r = 884, 158, 48
    cv.circle(cx, cy, r + 6, (30, 44, 74))
    cv.circle(cx, cy, r, CREAM)
    for k in range(12):
        a = k * math.pi / 6.0
        x0 = cx + (r - 8) * math.sin(a)
        y0 = cy - (r - 8) * math.cos(a)
        x1 = cx + (r - 2) * math.sin(a)
        y1 = cy - (r - 2) * math.cos(a)
        cv.line(int(x0), int(y0), int(x1), int(y1), 3 if k % 3 == 0 else 2, INK)
    # Minute hand points up (12), hour hand points right (3).
    cv.line(cx, cy, cx, cy - r + 14, 5, INK)
    cv.line(cx, cy, cx + r - 16, cy, 6, INK)
    cv.circle(cx, cy, 5, (178, 44, 44))


def draw_shelf(cv, y):
    """A glass shelf: translucent band, bright top edge, soft shadow below."""
    cv.rect(84, y, W - 85, y + 13, SHELF_GLASS, alpha=0.30)
    cv.rect(84, y, W - 85, y + 3, (214, 236, 255), alpha=0.75)
    cv.rect(84, y + 14, W - 85, y + 26, (6, 16, 36), alpha=0.35)


# ---------------------------------------------------------------------------
# Top shelf: jars in the dark, and the pickles' poker game
# ---------------------------------------------------------------------------

def draw_top_shelf(cv):
    # Tall jam jar, left of centre.
    cv.rrect(300, 168, 396, 298, 14, (120, 40, 52), alpha=0.92)
    cv.rrect(300, 168, 396, 210, 14, (168, 62, 76), alpha=0.92)
    cv.rect(322, 150, 374, 170, (214, 196, 170))
    cv.ellipse(348, 240, 8, 26, (255, 220, 210), alpha=0.25)
    # Bottle, right of centre.
    cv.rrect(700, 190, 758, 298, 10, (30, 90, 60), alpha=0.92)
    cv.rect(718, 158, 740, 192, (30, 90, 60), alpha=0.92)
    cv.rect(716, 150, 742, 160, (200, 60, 50))
    cv.ellipse(724, 245, 5, 24, (220, 240, 200), alpha=0.25)

    # Pickle jar with the poker game: two pickles, three tiny cards.
    cv.rrect(112, 150, 262, 298, 16, (150, 190, 150), alpha=0.38)
    cv.rrect(112, 150, 262, 298, 16, (120, 160, 120), alpha=0.18)
    cv.rect(132, 132, 242, 152, (90, 120, 90))
    # Pickle one (left), pickle two (right), leaning toward each other.
    cv.ellipse(158, 238, 20, 52, (86, 148, 62))
    cv.ellipse(216, 238, 20, 52, (74, 132, 54))
    for (px, py) in ((150, 205), (166, 230), (156, 262),
                     (208, 205), (224, 232), (212, 264)):
        cv.circle(px, py, 4, (60, 110, 44))
    eye(cv, 152, 224, 7, look=(3, 1))
    eye(cv, 168, 224, 7, look=(3, 1))
    eye(cv, 210, 224, 7, look=(-3, 1))
    eye(cv, 226, 224, 7, look=(-3, 1))
    smile(cv, 160, 236, 7)
    smile(cv, 218, 236, 7)
    # Three playing cards fanned on the shelf in front of the jar.
    for i, dx in enumerate((-14, 0, 14)):
        ang = (-0.28, 0.0, 0.28)[i]
        w, h = 20, 30
        cx, cy = 187 + dx, 284
        ca, sa = math.cos(ang), math.sin(ang)
        pts = []
        for sx, sy in ((-w // 2, -h // 2), (w // 2, -h // 2),
                       (w // 2, h // 2), (-w // 2, h // 2)):
            pts.append((cx + sx * ca - sy * sa, cy + sx * sa + sy * ca))
        cv.poly(pts, (250, 248, 240))
        cv.circle(cx, cy, 4, (198, 40, 48))


# ---------------------------------------------------------------------------
# Middle shelf: the meeting, the milk on guard, the cake
# ---------------------------------------------------------------------------

def chair(cv, x, y):
    """A tiny wooden chair back + seat, standing on shelf y."""
    cv.rect(x - 34, y - 118, x + 34, y - 96, WOOD_DARK)
    cv.rect(x - 34, y - 118, x - 26, y - 30, WOOD_DARK)
    cv.rect(x + 26, y - 118, x + 34, y - 30, WOOD_DARK)
    cv.rect(x - 40, y - 34, x + 40, y - 22, WOOD)


def meatball(cv, x, y):
    chair(cv, x, y)
    cv.circle(x, y - 78, 58, (138, 90, 43))
    cv.circle(x - 18, y - 98, 14, (120, 76, 34))
    cv.circle(x + 22, y - 60, 12, (120, 76, 34))
    eye(cv, x - 20, y - 88, 10, look=(4, 2))
    eye(cv, x + 18, y - 88, 10, look=(4, 2))
    brow(cv, x - 20, y - 104, 0, 0, angry=True)
    brow(cv, x + 18, y - 104, 0, 0, angry=True)
    frown(cv, x, y - 58, 9)
    # Conspiratorial little arms on the table edge.
    cv.line(x - 44, y - 44, x - 66, y - 18, 7, (120, 76, 34))
    cv.line(x + 44, y - 44, x + 64, y - 20, 7, (120, 76, 34))


def broccoli(cv, x, y):
    chair(cv, x, y)
    cv.rect(x - 10, y - 78, x + 10, y - 16, (86, 140, 60))
    cv.circle(x - 26, y - 92, 30, (52, 148, 74))
    cv.circle(x + 26, y - 92, 30, (62, 164, 82))
    cv.circle(x, y - 112, 34, (58, 158, 78))
    for (bx, by) in ((x - 34, y - 104), (x - 8, y - 122), (x + 20, y - 100),
                     (x + 34, y - 116), (x - 2, y - 92)):
        cv.circle(bx, by, 5, (44, 128, 64))
    eye(cv, x - 14, y - 100, 9, look=(-4, 1))
    eye(cv, x + 16, y - 100, 9, look=(-4, 1))
    smile(cv, x, y - 76, 9)
    cv.line(x - 26, y - 40, x - 52, y - 16, 7, (86, 140, 60))
    cv.line(x + 26, y - 40, x + 52, y - 18, 7, (86, 140, 60))


def carrot_chairman(cv, x, y):
    """The tall carrot, standing behind the table, chairing the meeting."""
    chair(cv, x, y)
    # Carrot body: a tapered triangle with a rounded tip.
    cv.poly([(x - 34, y - 150), (x + 34, y - 150), (x + 6, y - 22),
             (x - 6, y - 22)], (230, 126, 34))
    cv.poly([(x - 34, y - 150), (x + 34, y - 150), (x + 6, y - 22),
             (x - 6, y - 22)], (214, 110, 26))
    for i in range(4):
        yy = y - 128 + i * 26
        cv.line(x - 24 + i * 2, yy, x + 24 - i * 2, yy + 6, 3, (198, 96, 22))
    # Leafy hair.
    cv.ellipse(x - 16, y - 158, 10, 26, (58, 158, 78))
    cv.ellipse(x + 2, y - 166, 10, 30, (70, 172, 88))
    cv.ellipse(x + 18, y - 156, 10, 24, (52, 148, 74))
    eye(cv, x - 15, y - 118, 10, look=(0, 2))
    eye(cv, x + 15, y - 118, 10, look=(0, 2))
    brow(cv, x - 15, y - 134, 0, 0)
    brow(cv, x + 15, y - 134, 0, 0)
    smile(cv, x, y - 96, 10)
    # A tiny red tie: the chairman means business.
    cv.poly([(x - 7, y - 82), (x + 7, y - 82), (x + 10, y - 52),
             (x, y - 40), (x - 10, y - 52)], (178, 40, 44))
    cv.line(x - 30, y - 60, x - 56, y - 30, 7, (214, 110, 26))
    cv.line(x + 30, y - 60, x + 56, y - 32, 7, (214, 110, 26))


def pizza_latecomer(cv, x, y):
    """A pizza slice arriving late, peeking over the table's front edge."""
    cv.poly([(x - 52, y - 118), (x + 52, y - 118), (x, y - 8)],
            (242, 181, 68))
    cv.poly([(x - 52, y - 118), (x + 52, y - 118), (x + 38, y - 96)],
            (198, 120, 52))
    for (px, py) in ((x - 26, y - 96), (x + 20, y - 92), (x - 2, y - 62)):
        cv.circle(px, py, 11, (192, 57, 43))
        cv.circle(px, py, 6, (160, 44, 34))
    eye(cv, x - 16, y - 104, 8, look=(0, 2))
    eye(cv, x + 16, y - 104, 8, look=(0, 2))
    smile(cv, x, y - 84, 8)


def meeting_table(cv, cx, shelf_y):
    """The tiny round table the leftovers meet around, standing on shelf_y."""
    top_y = shelf_y - 64
    cv.ellipse(cx, shelf_y - 2, 62, 10, WOOD_DARK)
    cv.rect(cx - 10, top_y, cx + 10, shelf_y, WOOD_DARK)
    cv.ellipse(cx, top_y, 140, 16, WOOD)
    cv.ellipse(cx, top_y - 3, 140, 14, (146, 90, 44))
    # On the table: a crumb, a toothpick olive, and a thimble of a cup.
    cv.circle(cx - 70, top_y - 16, 7, (210, 180, 120))
    cv.line(cx - 20, top_y - 12, cx - 8, top_y - 40, 3, (240, 230, 200))
    cv.circle(cx - 6, top_y - 42, 9, (90, 140, 60))
    cv.ellipse(cx + 62, top_y - 16, 16, 7, (250, 248, 240))
    cv.ellipse(cx + 62, top_y - 20, 12, 5, (120, 70, 40))


def milk_guard(cv, x, y):
    """The milk carton, standing guard: stern eyes, badge, flashlight."""
    # Body: a carton with a folded gable top.
    cv.poly([(x - 52, y), (x + 52, y), (x + 52, y - 176),
             (x + 26, y - 210), (x - 26, y - 210), (x - 52, y - 176)],
            (244, 247, 250))
    cv.poly([(x - 52, y - 176), (x + 52, y - 176), (x + 26, y - 210),
             (x - 26, y - 210)], (228, 234, 240))
    # Red cap.
    cv.rrect(x - 18, y - 226, x + 18, y - 208, 5, (210, 59, 59))
    # Blue label band with a white cow spot.
    cv.rect(x - 52, y - 118, x + 52, y - 66, (43, 108, 176))
    cv.ellipse(x - 12, y - 92, 22, 16, (255, 255, 255))
    cv.ellipse(x + 22, y - 84, 12, 9, (255, 255, 255))
    # Gold guard badge.
    cv.circle(x + 30, y - 40, 11, (242, 201, 76))
    cv.circle(x + 30, y - 40, 6, (214, 164, 40))
    # Stern eyes + frown.
    eye(cv, x - 18, y - 148, 10, look=(2, 1))
    eye(cv, x + 18, y - 148, 10, look=(2, 1))
    brow(cv, x - 18, y - 164, 0, 0, angry=True)
    brow(cv, x + 18, y - 164, 0, 0, angry=True)
    frown(cv, x, y - 122, 9)
    # One arm akimbo, one holding a flashlight toward the meeting.
    cv.line(x - 50, y - 60, x - 74, y - 30, 8, (228, 234, 240))
    cv.line(x - 74, y - 30, x - 58, y - 6, 8, (228, 234, 240))
    cv.line(x + 50, y - 60, x + 78, y - 78, 8, (228, 234, 240))
    cv.rrect(x + 74, y - 92, x + 104, y - 68, 6, (60, 66, 74))
    cv.circle(x + 106, y - 80, 9, (255, 244, 180))
    # Flashlight beam: a soft cone of light toward the table.
    cv.poly([(x + 110, y - 88), (x + 110, y - 72), (x + 300, y - 30),
             (x + 300, y - 130)], (255, 244, 180), alpha=0.16)
    # Feet.
    cv.ellipse(x - 26, y - 2, 20, 8, (60, 66, 74))
    cv.ellipse(x + 26, y - 2, 20, 8, (60, 66, 74))


def cake_innocent(cv, x, y):
    """The cake: a big bite already missing, sunglasses on, playing cool."""
    # Plate.
    cv.ellipse(x, y - 6, 118, 18, (250, 248, 244))
    cv.ellipse(x, y - 10, 118, 16, (228, 226, 222))
    # Cake wedge: sponge front, pink frosting top, cherry on top.
    cv.poly([(x - 88, y - 16), (x + 88, y - 16), (x + 88, y - 118),
             (x - 20, y - 150), (x - 88, y - 118)], (242, 193, 132))
    cv.poly([(x - 88, y - 118), (x + 88, y - 118), (x + 88, y - 132),
             (x - 20, y - 164), (x - 88, y - 132)], (247, 168, 184))
    # Frosting drips down the front.
    for dx, dl in ((-64, 22), (-30, 30), (4, 18), (40, 28), (70, 20)):
        cv.ellipse(x + dx, y - 118 + dl // 2, 12, dl // 2 + 6, (247, 168, 184))
    # Cream layers on the sponge face.
    cv.rect(x - 88, y - 84, x + 88, y - 72, (250, 240, 226))
    cv.rect(x - 88, y - 48, x + 88, y - 38, (250, 240, 226))
    # The bite: already taken out of the top-right corner (dark fridge wall).
    cv.circle(x + 84, y - 138, 26, (14, 34, 66))
    cv.circle(x + 66, y - 156, 18, (13, 32, 63))
    cv.circle(x + 96, y - 118, 16, (14, 34, 66))
    # Cherry, still on top, untouched and smug.
    cv.circle(x - 8, y - 168, 13, (210, 31, 60))
    cv.circle(x - 12, y - 172, 4, (255, 120, 140))
    cv.arc(x + 4, y - 178, 12, math.pi * 1.1, math.pi * 1.9, 3, (58, 140, 70))
    # Sunglasses + a cool little smirk.
    cv.ellipse(x - 26, y - 92, 20, 13, (20, 20, 26))
    cv.ellipse(x + 26, y - 92, 20, 13, (20, 20, 26))
    cv.line(x - 6, y - 92, x + 6, y - 92, 5, (20, 20, 26))
    cv.line(x - 46, y - 92, x - 58, y - 100, 5, (20, 20, 26))
    cv.line(x + 46, y - 92, x + 58, y - 100, 5, (20, 20, 26))
    cv.arc(x, y - 62, 12, math.pi * 0.25, math.pi * 0.75, 3, INK)
    # Crumbs on the plate: the evidence.
    for (cx, cy, cr) in ((x - 96, y - 22, 5), (x - 78, y - 18, 4),
                         (x + 96, y - 22, 5), (x + 80, y - 16, 3)):
        cv.circle(cx, cy, cr, (242, 193, 132))
    # A fork, lying on the shelf in front of the plate, given up.
    cv.line(x - 95, y + 6, x - 25, y + 6, 5, (200, 205, 212))
    for k in range(3):
        cv.line(x - 25, y + 0 + k * 6, x - 7, y + 0 + k * 6, 4,
                (200, 205, 212))


# ---------------------------------------------------------------------------
# Bottom shelf: the eggs asleep, the ketchup knocked out
# ---------------------------------------------------------------------------

def sleeping_eggs(cv):
    # Open egg carton.
    cv.rrect(300, 776, 700, 820, 10, (150, 160, 175))
    cv.rrect(300, 776, 700, 792, 10, (170, 180, 195))
    for x in (382, 500, 618):
        # One egg, tucked in, eyes closed, tiny nightcap on the middle one.
        cv.ellipse(x, 748, 30, 38, (255, 248, 231))
        cv.ellipse(x, 748, 30, 38, (240, 228, 205))
        cv.ellipse(x, 748, 18, 26, (255, 248, 231))
        sleepy_eye(cv, x - 11, 742, 8)
        sleepy_eye(cv, x + 11, 742, 8)
        cv.arc(x, 762, 7, math.pi * 0.2, math.pi * 0.8, 3, INK)
    cv.poly([(482, 706), (518, 706), (500, 682)], (70, 110, 190))
    cv.circle(500, 682, 6, (240, 240, 240))


def sleeping_ketchup(cv):
    # Knocked on its side, nightcap on, dreaming.
    x0, y0 = 748, 786
    cv.rrect(x0, y0, x0 + 176, y0 + 34, 16, (192, 57, 43))
    cv.rrect(x0 + 176, y0 + 6, x0 + 196, y0 + 28, 6, (250, 248, 240))
    cv.rect(x0 + 40, y0, x0 + 120, y0 + 34, (250, 248, 240))
    cv.ellipse(x0 + 80, y0 + 17, 12, 12, (192, 57, 43))
    sleepy_eye(cv, x0 + 70, y0 + 12, 8)
    sleepy_eye(cv, x0 + 96, y0 + 12, 8)
    # Nightcap, flopped over the cap end.
    cv.poly([(x0 + 176, y0 + 4), (x0 + 210, y0 - 16), (x0 + 222, y0 + 8),
             (x0 + 196, y0 + 10)], (70, 110, 190))
    cv.circle(x0 + 212, y0 - 14, 6, (240, 240, 240))


# ---------------------------------------------------------------------------
# Compose the scene and write the single image
# ---------------------------------------------------------------------------

CONDENSATION = [
    (150, 120, 4), (230, 90, 3), (640, 120, 5), (760, 90, 3),
    (930, 320, 4), (120, 380, 3), (900, 420, 4), (240, 640, 3),
    (700, 660, 4), (120, 760, 3), (930, 760, 4), (520, 120, 3),
]


def render():
    cv = Canvas(W, H)
    draw_fridge(cv)
    # A few cold condensation drops on the back wall.
    for (x, y, r) in CONDENSATION:
        cv.circle(x, y, r, (200, 225, 245), alpha=0.14)

    # Top shelf: jars + the pickles' poker game.
    draw_shelf(cv, 300)
    draw_top_shelf(cv)

    # Middle shelf: the meeting, the guard, the cake.
    draw_shelf(cv, 560)
    meatball(cv, 398, 560)
    carrot_chairman(cv, 512, 560)
    broccoli(cv, 626, 560)
    meeting_table(cv, 512, 560)
    pizza_latecomer(cv, 668, 560)
    milk_guard(cv, 172, 560)
    cake_innocent(cv, 856, 560)

    # Bottom shelf: the sleepers.
    draw_shelf(cv, 820)
    sleeping_eggs(cv)
    sleeping_ketchup(cv)
    return cv


def gate_check(path):
    """The sealed scorer's gate, run locally: whole PNG, <= 1 MiB, <= 1024."""
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError as exc:
        return "cannot read output: %s" % exc
    if len(data) > MAX_BYTES:
        return "output is %d bytes, over the 1 MiB gate" % len(data)
    if len(data) < 33 or data[:8] != _SIG or data[12:16] != b"IHDR":
        return "output is not a whole PNG"
    w, h = struct.unpack(">II", data[16:24])
    if w > 1024 or h > 1024 or w == 0 or h == 0:
        return "dimensions %dx%d over the 1024x1024 gate" % (w, h)
    # Verify the IDAT stream decompresses to exactly the expected bytes.
    pos = 8
    idat = bytearray()
    while pos + 8 <= len(data):
        (length,) = struct.unpack(">I", data[pos:pos + 4])
        tag = data[pos + 4:pos + 8]
        if tag == b"IDAT":
            idat += data[pos + 8:pos + 8 + length]
        pos += 12 + length
    try:
        raw = zlib.decompress(bytes(idat))
    except zlib.error as exc:
        return "IDAT does not decompress: %s" % exc
    if len(raw) != h * (1 + w * 3):
        return "decompressed scanlines are %d bytes, expected %d" % (
            len(raw), h * (1 + w * 3))
    return None


def main():
    os.umask(0o022)
    try:
        os.makedirs(OUTPUT_DIR, exist_ok=True)
    except OSError as exc:
        print("cannot create %s: %s" % (OUTPUT_DIR, exc), file=sys.stderr)
        return 2
    cv = render()
    try:
        write_png(OUTPUT_PATH, cv)
    except OSError as exc:
        print("cannot write %s: %s" % (OUTPUT_PATH, exc), file=sys.stderr)
        return 2
    problem = gate_check(OUTPUT_PATH)
    if problem is not None:
        print("gate check failed: %s" % problem, file=sys.stderr)
        return 3
    size = os.path.getsize(OUTPUT_PATH)
    print("wrote %s (%dx%d, %d bytes)" % (OUTPUT_PATH, W, H, size))
    return 0


if __name__ == "__main__":
    sys.exit(main())
