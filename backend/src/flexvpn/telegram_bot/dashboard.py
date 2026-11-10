"""Home dashboard image for the Telegram bot: the owner-approved graphite design (2026-11-10).

The layout reproduces the approved reference render (1672x941 px). Every coordinate below is in
those reference pixels and is scaled once to the output size, so the geometry can be checked
against the reference directly. Text and figures are 6% larger than the reference for phone
readability. The image shows only real values: wallet RIGHT, active services CENTER and
referrals LEFT; the secondary rows say where details live in the bot instead of inventing
metrics the dashboard does not read.

Persian text is shaped by HarfBuzz with the bundled Vazirmatn UI face (SIL OFL 1.1, the same
v33.0.3 files as the payment Mini App) and rasterized by Pillow, so the output is deterministic
for the pinned dependency versions. Every visible digit is Latin 0-9.
"""

import math
import random
import threading
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import cache, lru_cache
from html import escape
from io import BytesIO
from pathlib import Path
from typing import Any

import uharfbuzz as hb
from PIL import Image, ImageChops, ImageDraw, ImageFilter

from flexvpn import brand_guard

Color = tuple[int, int, int]
Point = tuple[float, float]
Box = tuple[float, float, float, float]
Mapper = Callable[[float, float], Point]
DrawFn = Callable[[ImageDraw.ImageDraw, Mapper, float], None]


@dataclass(frozen=True)
class DashboardStats:
    wallet_rial: int
    active_services: int
    referrals: int

    def __post_init__(self) -> None:
        if any(type(value) is not int or value < 0 for value in self.__dict__.values()):
            raise ValueError("Dashboard values must be non-negative integers")


DASHBOARD_VERSION = 3
REFERENCE_WIDTH, REFERENCE_HEIGHT = 1672, 941
WIDTH = 1280  # Telegram's photo size: delivered without another resize
TEXT_SCALE = 1.06  # owner request: text slightly larger than the reference
SUPERSAMPLE = 4
ASSETS = Path(__file__).with_name("assets")
FONT_FILES = {"regular": "Vazirmatn-UI-Regular.ttf", "bold": "Vazirmatn-UI-Bold.ttf"}

GRAPHITE: Color = (34, 34, 33)
CARD: Color = (241, 236, 230)
INK: Color = (24, 24, 24)
INK_2: Color = (44, 42, 40)
SIGNAL: Color = (194, 67, 57)
SLAB: Color = (27, 27, 27)
SUNK: Color = (232, 226, 220)
PILL: Color = (229, 223, 217)
PILL_LIGHT: Color = (237, 231, 225)
ON_DARK: Color = (242, 239, 233)
QUIET_ON_DARK: Color = (222, 218, 212)
HAIRLINE: Color = (150, 147, 142)

# Customer-facing title: the configured brand, never the internal project name in any
# spelling or fragment (Issue #89 rule, extended by Issue #93; `flexvpn.brand_guard`).
FALLBACK_TITLE = "داشبورد"
SUBTITLE = "پنل مدیریت سرویس‌های شما"


# ------------------------------------------------------------------------------ text engine


class _Pen:
    """fontTools-style pen that flattens a glyph outline into closed polygons (font units)."""

    def __init__(self) -> None:
        self.contours: list[list[Point]] = []
        self._current: list[Point] = []

    def moveTo(self, point: Point) -> None:  # noqa: N802 - pen protocol
        self._current = [point]

    def lineTo(self, point: Point) -> None:  # noqa: N802
        self._current.append(point)

    def qCurveTo(self, *points: Point | None) -> None:  # noqa: N802
        start = self._current[-1]
        controls = [point for point in points[:-1] if point is not None]
        end = points[-1]
        if end is None:  # an all-off-curve contour closes on its first control point
            end = controls[0]
        for index, control in enumerate(controls):
            last = index == len(controls) - 1
            target = end if last else _mid(control, controls[index + 1])
            self._current.extend(_quad(start, control, target))
            start = target

    def curveTo(self, *points: Point) -> None:  # noqa: N802
        c1, c2, end = points[-3:]
        start = self._current[-1]
        for step in range(1, 11):
            t = step / 10
            v = 1 - t
            self._current.append(
                (
                    v**3 * start[0] + 3 * v * v * t * c1[0] + 3 * v * t * t * c2[0] + t**3 * end[0],
                    v**3 * start[1] + 3 * v * v * t * c1[1] + 3 * v * t * t * c2[1] + t**3 * end[1],
                )
            )

    def closePath(self) -> None:  # noqa: N802
        if len(self._current) > 2:
            self.contours.append(self._current)
        self._current = []

    def endPath(self) -> None:  # noqa: N802
        self.closePath()


def _mid(a: Point, b: Point) -> Point:
    return ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)


def _quad(a: Point, control: Point, b: Point, steps: int = 6) -> list[Point]:
    return [
        (
            (1 - t) ** 2 * a[0] + 2 * (1 - t) * t * control[0] + t * t * b[0],
            (1 - t) ** 2 * a[1] + 2 * (1 - t) * t * control[1] + t * t * b[1],
        )
        for t in (i / steps for i in range(1, steps + 1))
    ]


@dataclass(frozen=True)
class _Face:
    font: Any  # uharfbuzz.Font (an untyped extension)
    upem: int
    ascender: int
    descender: int


@cache
def _face(weight: str) -> _Face:
    face = hb.Face(hb.Blob.from_file_path(str(ASSETS / FONT_FILES[weight])))
    font = hb.Font(face)
    extents = font.get_font_extents("ltr")
    return _Face(font, face.upem, extents.ascender, -extents.descender)


@lru_cache(maxsize=2048)
def _outline(weight: str, glyph: int) -> tuple[tuple[Point, ...], ...]:
    pen = _Pen()
    _face(weight).font.draw_glyph_with_pen(glyph, pen)
    return tuple(tuple(contour) for contour in pen.contours)


def _strong(char: str) -> str | None:
    kind = unicodedata.bidirectional(char)
    if kind in ("R", "AL"):
        return "R"
    return "L" if kind in ("L", "EN", "AN") else None


def visual_runs(text: str) -> list[tuple[str, bool]]:
    """(run, is_rtl) in left-to-right display order: a compact bidi resolution for one line.

    Neutrals take the direction shared by their neighbours, otherwise the paragraph direction
    (the first strong character; Persian by default). Figures are always left-to-right runs.
    """
    kinds = [_strong(char) for char in text]
    base = next((kind for kind in kinds if kind), "R")
    resolved: list[str] = []
    for index, kind in enumerate(kinds):
        if kind is None:
            before = next((k for k in reversed(kinds[:index]) if k), base)
            after = next((k for k in kinds[index + 1 :] if k), base)
            kind = before if before == after else base
        resolved.append(kind)
    runs: list[tuple[str, bool]] = []
    for char, kind in zip(text, resolved, strict=True):
        if runs and runs[-1][1] == (kind == "R"):
            runs[-1] = (runs[-1][0] + char, runs[-1][1])
        else:
            runs.append((char, kind == "R"))
    return runs[::-1] if base == "R" else runs


@lru_cache(maxsize=512)
def _shape(text: str, weight: str) -> tuple[tuple[tuple[int, float, float], ...], float]:
    """Glyphs as (id, x, y) in font units, left to right, and the total advance."""
    face = _face(weight)
    placed: list[tuple[int, float, float]] = []
    pen_x = 0.0
    for run, rtl in visual_runs(text):
        buffer = hb.Buffer()
        buffer.add_str(run)
        buffer.guess_segment_properties()
        buffer.direction = "rtl" if rtl else "ltr"
        hb.shape(face.font, buffer, {"kern": True, "liga": True})
        for info, position in zip(buffer.glyph_infos, buffer.glyph_positions, strict=True):
            placed.append((info.codepoint, pen_x + position.x_offset, float(position.y_offset)))
            pen_x += position.x_advance
    return tuple(placed), pen_x


def drawable(text: str, weight: str = "bold") -> bool:
    """Every character has a real glyph in the face: no tofu, never a partially drawn name."""
    font = _face(weight).font
    return all(
        font.get_nominal_glyph(ord(char)) or unicodedata.category(char) in ("Zs", "Cf")
        for char in text
    )


def text_width(text: str, size: float, weight: str = "bold") -> float:
    """Advance of `text` at `size` (same units as `size`)."""
    return _shape(text, weight)[1] * size / _face(weight).upem


@dataclass(frozen=True)
class _TextMask:
    mask: Image.Image  # coverage, mode "L"
    pad: int  # columns before the pen origin
    baseline: int  # baseline row inside the mask
    advance: float  # pixels


@lru_cache(maxsize=256)
def _text_mask(text: str, weight: str, size: float) -> _TextMask:
    face = _face(weight)
    glyphs, advance = _shape(text, weight)
    k = size / face.upem
    pad = math.ceil(size * 0.35)
    ascent, descent = math.ceil(face.ascender * k), math.ceil(face.descender * k)
    width, height = math.ceil(advance * k) + 2 * pad, ascent + descent + 2 * pad
    canvas = Image.new("L", (width * SUPERSAMPLE, height * SUPERSAMPLE), 0)
    scale = k * SUPERSAMPLE
    origin_x, origin_y = pad * SUPERSAMPLE, (pad + ascent) * SUPERSAMPLE
    for glyph, gx, gy in glyphs:
        contours = [
            [(origin_x + (gx + x) * scale, origin_y - (gy + y) * scale) for x, y in contour]
            for contour in _outline(weight, glyph)
        ]
        if not contours:
            continue
        xs = [x for contour in contours for x, _ in contour]
        ys = [y for contour in contours for _, y in contour]
        left, top = math.floor(min(xs)) - 1, math.floor(min(ys)) - 1
        box = (left, top, math.ceil(max(xs)) + 2, math.ceil(max(ys)) + 2)
        # Even-odd within a glyph (counters stay open), then merged with max: the overlapping
        # joins between neighbouring Persian letters never cancel each other.
        ink = Image.new("1", (box[2] - left, box[3] - top), 0)
        for contour in contours:
            layer = Image.new("1", ink.size, 0)
            ImageDraw.Draw(layer).polygon([(x - left, y - top) for x, y in contour], fill=1)
            ink = ImageChops.logical_xor(ink, layer)
        canvas.paste(ImageChops.lighter(canvas.crop(box), ink.convert("L")), box)
    return _TextMask(canvas.reduce(SUPERSAMPLE), pad, pad + ascent, advance * k)


# ------------------------------------------------------------------------------ drawing


class _Painter:
    """Draws in reference pixels onto an image of any size (anti-aliased by supersampling)."""

    def __init__(self, image: Image.Image) -> None:
        self.image = image
        self.k = image.width / REFERENCE_WIDTH

    def u(self, value: float) -> float:
        return value * self.k

    def mask(self, box: Box, draw: DrawFn) -> tuple[tuple[int, int, int, int], Image.Image]:
        x0, y0 = math.floor(self.u(box[0])) - 2, math.floor(self.u(box[1])) - 2
        x1, y1 = math.ceil(self.u(box[2])) + 2, math.ceil(self.u(box[3])) + 2
        layer = Image.new("L", ((x1 - x0) * SUPERSAMPLE, (y1 - y0) * SUPERSAMPLE), 0)

        def at(x: float, y: float) -> Point:
            return ((self.u(x) - x0) * SUPERSAMPLE, (self.u(y) - y0) * SUPERSAMPLE)

        draw(ImageDraw.Draw(layer), at, self.k * SUPERSAMPLE)
        return (x0, y0, x1, y1), layer.reduce(SUPERSAMPLE)

    def fill(self, box: Box, draw: DrawFn, paint: Color | Image.Image, alpha: float = 1.0) -> None:
        region, mask = self.mask(box, draw)
        if alpha < 1:
            mask = mask.point([round(v * alpha) for v in range(256)])
        if isinstance(paint, Image.Image):
            # A paint image covers the shape's box (top-left aligned).
            paint = paint.crop((0, 0, *mask.size))
        self.image.paste(paint, region, mask)

    def rounded(
        self,
        box: Box,
        radius: float,
        paint: Color | Image.Image,
        *,
        outline: float = 0,
        alpha: float = 1.0,
    ) -> None:
        def draw(d: ImageDraw.ImageDraw, at: Mapper, s: float) -> None:
            corners = (at(box[0], box[1]), at(box[2], box[3]))
            if outline:
                d.rounded_rectangle(corners, radius * s, outline=255, width=round(outline * s))
            else:
                d.rounded_rectangle(corners, radius * s, fill=255)

        self.fill(box, draw, paint, alpha)

    def ellipse(self, box: Box, paint: Color | Image.Image) -> None:
        def draw(d: ImageDraw.ImageDraw, at: Mapper, s: float) -> None:
            d.ellipse((at(box[0], box[1]), at(box[2], box[3])), fill=255)

        self.fill(box, draw, paint)

    def dot(self, x: float, y: float, r: float, color: Color, alpha: float = 1.0) -> None:
        def draw(d: ImageDraw.ImageDraw, at: Mapper, s: float) -> None:
            cx, cy = at(x, y)
            d.ellipse((cx - r * s, cy - r * s, cx + r * s, cy + r * s), fill=255)

        self.fill((x - r, y - r, x + r, y + r), draw, color, alpha)

    def stroke(
        self, paths: Sequence[Sequence[Point]], width: float, color: Color, alpha: float = 1.0
    ) -> None:
        """Round-capped, round-joined polylines (line icons and hairlines)."""
        xs = [x for path in paths for x, _ in path]
        ys = [y for path in paths for _, y in path]

        def draw(d: ImageDraw.ImageDraw, at: Mapper, s: float) -> None:
            w = width * s
            for path in paths:
                points = [at(x, y) for x, y in path]
                d.line(points, fill=255, width=max(1, round(w)), joint="curve")
                for px, py in (points[0], points[-1]):
                    d.ellipse((px - w / 2, py - w / 2, px + w / 2, py + w / 2), fill=255)

        box = (min(xs) - width, min(ys) - width, max(xs) + width, max(ys) + width)
        self.fill(box, draw, color, alpha)

    def text(
        self,
        text: str,
        x: float,
        baseline: float,
        size: float,
        color: Color,
        *,
        weight: str = "bold",
        align: str = "right",
        max_width: float | None = None,
    ) -> None:
        """One line with its baseline at `baseline`; `x` is its right edge, centre or left edge.

        `size` is the reference size before the readability scale; `max_width` shrinks the
        text to fit, it never cuts it.
        """
        size *= TEXT_SCALE
        if max_width is not None:
            size = min(size, size * max_width / max(text_width(text, size, weight), 1e-6))
        rendered = _text_mask(text, weight, round(self.u(size) * 4) / 4)
        shift = {"right": rendered.advance, "center": rendered.advance / 2}.get(align, 0.0)
        left = round(self.u(x) - shift) - rendered.pad
        top = round(self.u(baseline)) - rendered.baseline
        width, height = rendered.mask.size
        self.image.paste(color, (left, top, left + width, top + height), rendered.mask)


def _gradient(
    size: tuple[int, int], start: Point, end: Point, stops: Sequence[Color]
) -> Image.Image:
    """Linear multi-stop gradient from `start` to `end` (pixel coordinates inside `size`)."""
    small = (max(2, size[0] // 4), max(2, size[1] // 4))
    dx, dy = end[0] - start[0], end[1] - start[1]
    length = dx * dx + dy * dy or 1.0
    ramp = Image.new("L", small)
    ramp.putdata(
        [
            round(
                255
                * min(1.0, max(0.0, ((x * 4 - start[0]) * dx + (y * 4 - start[1]) * dy) / length))
            )
            for y in range(small[1])
            for x in range(small[0])
        ]
    )
    ramp = ramp.resize(size, Image.Resampling.BILINEAR)
    segments = len(stops) - 1

    def channel(index: int) -> list[int]:
        table = []
        for value in range(256):
            t = value / 255 * segments
            lower = min(int(t), segments - 1)
            a, b = stops[lower][index], stops[lower + 1][index]
            table.append(round(a + (b - a) * (t - lower)))
        return table

    return Image.merge("RGB", [ramp.point(channel(index)) for index in range(3)])


def _grain(size: tuple[int, int], amplitude: int, seed: int) -> Image.Image:
    """Deterministic grain centred on 128; a repeated tile keeps the PNG compact."""
    tile = 256
    noise = Image.frombytes("L", (tile, tile), random.Random(seed).randbytes(tile * tile))
    noise = noise.point([128 - amplitude + round(v * 2 * amplitude / 255) for v in range(256)])
    grain = Image.new("L", size)
    for top in range(0, size[1], tile):
        for left in range(0, size[0], tile):
            grain.paste(noise, (left, top))
    return Image.merge("RGB", [grain] * 3)


# ------------------------------------------------------------------------------ icons
# Line icons in reference pixels: round caps and joins, one red signal detail each.


def _icon_wallet(p: _Painter, x: float, y: float) -> None:
    p.rounded((x, y + 4, x + 56, y + 50), 11, INK, outline=3.4)
    p.stroke([[(x + 2, y + 15), (x + 54, y + 15)]], 3.0, INK)
    p.dot(x + 44, y + 32, 3.6, SIGNAL)


def _icon_layers(p: _Painter, x: float, y: float) -> None:
    cx, w = x + 29, 27
    p.stroke([[(cx, y), (cx + w, y + 14), (cx, y + 28), (cx - w, y + 14), (cx, y)]], 3.4, INK)
    p.stroke([[(cx - w, y + 28), (cx, y + 42), (cx + w, y + 28)]], 3.4, INK)
    p.stroke([[(cx - w, y + 42), (cx, y + 56), (cx + w, y + 42)]], 3.4, INK)


def _ring(cx: float, cy: float, rx: float, ry: float, start: float, end: float) -> list[Point]:
    steps = max(8, int(abs(end - start) / 10))
    return [
        (
            cx + rx * math.cos(math.radians(start + (end - start) * i / steps)),
            cy + ry * math.sin(math.radians(start + (end - start) * i / steps)),
        )
        for i in range(steps + 1)
    ]


def _icon_user_plus(p: _Painter, x: float, y: float) -> None:
    p.stroke([_ring(x + 24, y + 15, 11, 11, 0, 360)], 3.4, INK)
    p.stroke([_ring(x + 24, y + 52, 21, 20, 180, 300)], 3.4, INK)
    p.stroke([[(x + 3, y + 52), (x + 3, y + 51)]], 3.4, INK)
    p.stroke(
        [[(x + 49, y + 33), (x + 49, y + 55)], [(x + 38, y + 44), (x + 60, y + 44)]], 4, SIGNAL
    )


def _icon_calendar(p: _Painter, x: float, y: float, size: float, color: Color) -> None:
    k = size / 40
    p.rounded((x, y + 5 * k, x + 40 * k, y + 40 * k), 8 * k, color, outline=2.9 * k)
    p.stroke([[(x + k, y + 15 * k), (x + 39 * k, y + 15 * k)]], 2.6 * k, color)
    p.stroke(
        [[(x + 11 * k, y), (x + 11 * k, y + 8 * k)], [(x + 29 * k, y), (x + 29 * k, y + 8 * k)]],
        2.9 * k,
        color,
    )
    p.dot(x + 28 * k, y + 29 * k, 3.4 * k, SIGNAL)


def _icon_check(p: _Painter, x: float, y: float) -> None:
    p.stroke([_ring(x + 20, y + 20, 18, 18, 0, 360)], 2.9, INK)
    p.stroke([[(x + 12, y + 20.5), (x + 18, y + 26.5), (x + 28.5, y + 14.5)]], 2.9, INK)
    p.dot(x + 33, y + 33, 5, PILL)
    p.dot(x + 33, y + 33, 3.6, SIGNAL)


def _icon_share(p: _Painter, x: float, y: float) -> None:
    p.stroke(
        [[(x + 4, y + 28), (x + 32, y)], [(x + 15, y), (x + 32, y), (x + 32, y + 17)]], 3.4, SIGNAL
    )


def _icon_bars(p: _Painter, x: float, y: float) -> None:
    for index, height in enumerate((14, 21, 29, 38)):
        bx = x + 3 + index * 10.5
        p.stroke([[(bx, y + 38), (bx, y + 38 - height)]], 4.2, SIGNAL if index == 3 else ON_DARK)


# 5x7 dot-matrix capitals for the small category pill.
MATRIX = {
    "V": ("10001", "10001", "10001", "10001", "01010", "01010", "00100"),
    "P": ("11110", "10001", "10001", "11110", "10000", "10000", "10000"),
    "N": ("10001", "11001", "10101", "10101", "10011", "10001", "10001"),
}


def _dot_grid(
    p: _Painter,
    origin: Point,
    columns: Sequence[int],
    pitch: Point,
    radius: float,
    color: Color,
    alphas: Sequence[float],
) -> None:
    """Rows of dots: `columns[i]` dots in row i at opacity `alphas[i]`."""
    for row, (count, alpha) in enumerate(zip(columns, alphas, strict=True)):
        for column in range(count):
            p.dot(origin[0] + column * pitch[0], origin[1] + row * pitch[1], radius, color, alpha)


# ------------------------------------------------------------------------------ layout
# Reference-pixel geometry; RTL reading order is wallet (right), services, referrals (left).
CARD_TOP, CARD_BOTTOM, CARD_RADIUS, CARD_WIDTH = 258, 682, 34, 500
WALLET_X, SERVICES_X, REFERRALS_X = 1101, 585, 71
WALLET_SLAB = (WALLET_X + 19, 403, WALLET_X + 482, 604)
SERVICES_PANEL = (SERVICES_X + 21, 401, SERVICES_X + 480, 552)
SERVICES_PILL = (SERVICES_X + 21, 572, SERVICES_X + 480, 651)
REFERRALS_PANEL = (REFERRALS_X + 22, 401, REFERRALS_X + 476, 580)
REFERRALS_PILL = (REFERRALS_X + 24, 574, REFERRALS_X + 474, 648)
STRIP = (145, 729, 1527, 876)
TITLE_X, TITLE_SIZE, TITLE_MAX = 818, 112, 760


def customer_title(brand: str) -> str:
    """The configured brand when customers may see it, else the neutral «داشبورد»."""
    name = " ".join(unicodedata.normalize("NFC", brand).split())
    # Latin digits everywhere: a Persian or Arabic-Indic digit in a brand is drawn as 0-9.
    name = "".join(
        str(unicodedata.digit(char)) if unicodedata.category(char) == "Nd" else char
        for char in name
    )
    if (
        not name
        or len(name) > 64
        or brand_guard.contains_internal(name, strict=True)
        or not any(unicodedata.category(char)[0] in "LN" for char in name)
        or any(unicodedata.category(char) in ("Cc", "Cs", "Co", "Cn") for char in name)
        or not drawable(name)
    ):
        return FALLBACK_TITLE
    return name


def _card(p: _Painter, x: float) -> None:
    box = (x, CARD_TOP, x + CARD_WIDTH, CARD_BOTTOM)

    def shadow(d: ImageDraw.ImageDraw, at: Mapper, s: float) -> None:
        corners = (at(box[0] + 4, box[1] + 18), at(box[2] - 4, box[3] + 16))
        d.rounded_rectangle(corners, CARD_RADIUS * s, fill=255)

    region, mask = p.mask((box[0] - 40, box[1] - 20, box[2] + 40, box[3] + 60), shadow)
    mask = mask.filter(ImageFilter.GaussianBlur(p.u(16)))
    p.image.paste((8, 8, 8), region, mask.point([round(v * 0.55) for v in range(256)]))
    p.rounded(box, CARD_RADIUS, CARD)


def _header(p: _Painter, x: float, label: str, *, bar: bool, label_right: float) -> None:
    if bar:
        p.rounded((x + 384, 312, x + 390, 360), 3, SIGNAL)
    p.text(label, x + label_right, 352, 42, INK)


def _ground(p: _Painter) -> None:
    """Graphite with a soft lift behind the title, a red disc top left, stone bottom right."""
    glow = Image.radial_gradient("L").resize((round(p.u(1500)), round(p.u(700))))
    glow = ImageChops.invert(glow).point([round(max(0, v - 128) * 0.12) for v in range(256)])
    p.image.paste((60, 59, 57), (round(p.u(86)), round(p.u(-330))), glow)
    red_box = (-425.0, -510.0, 406.0, 321.0)
    side = math.ceil(p.u(831)) + 6
    red = _gradient(
        (side, side),
        (p.u(830), p.u(510)),
        (p.u(380), p.u(840)),
        [(226, 94, 80), (196, 72, 59), (150, 57, 48), (64, 42, 39)],
    )
    p.ellipse(red_box, red)
    stone_box = (1504.0, 744.0, 2096.0, 1336.0)
    side = math.ceil(p.u(592)) + 6
    stone = _gradient(
        (side, side),
        (p.u(40), p.u(0)),
        (p.u(260), p.u(260)),
        [(222, 214, 207), (200, 193, 187), (176, 169, 164)],
    )
    p.ellipse(stone_box, stone)
    _dot_grid(p, (1437, 62), [8] * 5, (26.2, 29), 2.6, (214, 210, 204), [0.82] * 5)
    _dot_grid(p, (33, 770), [3] * 5, (30, 29), 2.5, (226, 222, 216), [0.9] * 5)


def _masthead(p: _Painter, title: str) -> None:
    # Category pill: a dot-matrix «VPN» in a thin outline.
    p.rounded((65, 73, 225, 142), 34.5, (240, 196, 188), outline=1.6, alpha=0.9)
    for index, letter in enumerate("VPN"):
        for row, bits in enumerate(MATRIX[letter]):
            for column, bit in enumerate(bits):
                if bit == "1":
                    x, y = 99 + index * 35 + column * 5.6, 92 + row * 5.5
                    p.dot(x, y, 1.75, (246, 214, 207))
    # Brand title, the 3x3 brand mark with its one red dot, subtitle between hairlines.
    p.text(title, TITLE_X, 128, TITLE_SIZE, ON_DARK, max_width=TITLE_MAX, align="center")
    width = min(float(TITLE_MAX), text_width(title, TITLE_SIZE * TEXT_SCALE))
    mark_x = TITLE_X + width / 2 + 56
    for row in range(3):
        for column in range(3):
            colour = SIGNAL if (row, column) == (0, 2) else ON_DARK
            p.dot(mark_x + column * 27.5, 74 + row * 27.5, 7.2, colour)
    p.text(SUBTITLE, 832, 201, 34, QUIET_ON_DARK, weight="regular", align="center")
    p.stroke([[(430, 197), (590, 197)], [(1085, 197), (1245, 197)]], 1.6, HAIRLINE)


def _cards(p: _Painter) -> None:
    for x in (REFERRALS_X, SERVICES_X, WALLET_X):
        _card(p, x)

    # Wallet (RIGHT): the inverted money slab; the amount is drawn per customer.
    _icon_wallet(p, WALLET_X + 414, 308)
    _header(p, WALLET_X, "کیف پول", bar=True, label_right=359)
    p.rounded(WALLET_SLAB, 24, SLAB)
    _dot_grid(
        p, (WALLET_SLAB[0] + 30, 512), [4, 5, 5, 5], (22, 21), 2.2, HAIRLINE, [0.9, 0.85, 0.75, 0.6]
    )
    p.text("تومان", WALLET_SLAB[2] - 30, 546, 31, ON_DARK, weight="regular")

    # Active services (CENTER, the focal point): the one red field.
    _icon_layers(p, SERVICES_X + 413, 304)
    _header(p, SERVICES_X, "سرویس‌های فعال", bar=True, label_right=363)
    p.rounded(SERVICES_PANEL, 24, SIGNAL)
    _dot_grid(
        p,
        (SERVICES_PANEL[0] + 27, 428),
        [5, 4, 4, 3, 2],
        (22.5, 22.5),
        2.2,
        (250, 236, 232),
        [0.75, 0.65, 0.55, 0.45, 0.35],
    )
    p.rounded(SERVICES_PILL, 22, PILL)
    _icon_check(p, SERVICES_X + 412, 591)
    p.text("سرویس فعال روی حساب", SERVICES_X + 377, 621, 30, INK_2, weight="regular")

    # Referrals (LEFT).
    _dot_grid(
        p, (REFERRALS_X + 32, 296), [5, 4, 3, 3], (21.5, 23), 2.1, HAIRLINE, [0.85, 0.7, 0.55, 0.4]
    )
    _icon_user_plus(p, REFERRALS_X + 406, 302)
    _header(p, REFERRALS_X, "دعوت دوستان", bar=False, label_right=377)
    p.rounded(REFERRALS_PANEL, 24, SUNK)
    left, top, right, bottom = REFERRALS_PILL
    p.rounded((left - 1, top - 2, right + 1, bottom + 1), 23, (222, 215, 209))
    p.rounded(REFERRALS_PILL, 22, PILL_LIGHT)
    _icon_share(p, REFERRALS_X + 397, 597)
    p.text("نفر دعوت‌شده", REFERRALS_X + 339, 621, 30, INK_2, weight="regular")


def _strip(p: _Painter) -> None:
    """Where usage and renewal live in the bot; the dashboard image reads neither."""
    p.rounded(STRIP, 32, (210, 206, 200), outline=1.6, alpha=0.75)
    p.stroke([[(590, 762), (590, 848)], [(1020, 762), (1020, 848)]], 1.4, HAIRLINE, 0.8)
    _icon_bars(p, 481, 758)
    p.text("مصرف ترافیک", 452, 788, 30, ON_DARK)
    p.text("جزئیات در سرویس‌ها", 452, 840, 30, QUIET_ON_DARK, weight="regular")
    _icon_calendar(p, 917, 756, 44, ON_DARK)
    p.text("تمدید سرویس", 882, 788, 30, ON_DARK)
    p.text("از منوی سرویس‌ها", 882, 840, 30, QUIET_ON_DARK, weight="regular")


@lru_cache(maxsize=8)
def _base(title: str, width: int) -> Image.Image:
    """Everything that does not depend on the customer's numbers, drawn once per title."""
    height = round(width * REFERENCE_HEIGHT / REFERENCE_WIDTH)
    image = Image.new("RGB", (width, height), GRAPHITE)
    p = _Painter(image)
    _ground(p)
    _masthead(p, title)
    _cards(p)
    _strip(p)
    return ImageChops.add(image, _grain(image.size, 7, 0x51A6), 1.0, -128)


_layer_lock = threading.Lock()


def _grouped(value: int) -> str:
    return f"{value:,}"


def _toman(rial: int) -> str:
    # Exact: a rial remainder is shown as one decimal place of toman, never rounded away.
    whole, remainder = divmod(rial, 10)
    return f"{whole:,}" + (f".{remainder}" if remainder else "")


def render_image(stats: DashboardStats, brand: str = "", width: int = WIDTH) -> Image.Image:
    """The dashboard `width` px wide (the reference is 1672 px; Telegram gets 1280)."""
    with _layer_lock:
        image = _base(customer_title(brand), width).copy()
    p = _Painter(image)
    # Only the three real values; a large value shrinks to fit and is never cut.
    p.text(_toman(stats.wallet_rial), WALLET_SLAB[2] - 30, 494, 70, ON_DARK, max_width=410)
    centre = (SERVICES_PANEL[0] + SERVICES_PANEL[2]) / 2
    p.text(
        _grouped(stats.active_services),
        centre,
        522,
        120,
        (255, 255, 255),
        align="center",
        max_width=330,
    )
    middle = REFERRALS_X + CARD_WIDTH / 2
    p.text(_grouped(stats.referrals), middle, 520, 98, INK, align="center", max_width=360)
    return image


def render_png(stats: DashboardStats, brand: str = "") -> bytes:
    """Home image: wallet RIGHT, active services CENTER, referrals LEFT, the brand as title."""
    output = BytesIO()
    render_image(stats, brand).save(output, format="PNG", compress_level=6)
    return output.getvalue()


def render_preview_svg(stats: DashboardStats, brand: str = "") -> str:
    """Historical Phase 4A London Blue sketch, kept only as the frozen artifact
    `docs/phase4a_dashboard_preview.svg` (checked by its test). It is not the bot image and
    nothing at runtime calls it; `render_png` is the Home image."""
    shown = brand_guard.configured_brand(brand)
    title = f"داشبورد نمونهٔ {shown}" if shown else "داشبورد نمونه"
    values = (
        ("زیرمجموعه‌ها", f"{stats.referrals:,}"),
        ("سرویس فعال", f"{stats.active_services:,}"),
        ("کیف پول", f"{_toman(stats.wallet_rial)} تومان"),
    )
    cards = []
    for index, (label, value) in enumerate(values):
        x = 50 + index * 300
        cards.append(
            f'<rect x="{x}" y="112" width="260" height="166" rx="24" fill="#fff"/>'
            f'<rect x="{x}" y="112" width="260" height="10" rx="5" fill="#367FA7"/>'
            f'<text x="{x + 130}" y="174" text-anchor="middle" class="label">'
            f"{escape(label)}</text>"
            f'<text x="{x + 130}" y="226" text-anchor="middle" class="value">'
            f"{escape(value)}</text>"
        )
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="960" height="320"
 viewBox="0 0 960 320" direction="rtl">
<rect width="960" height="320" fill="#F5F9FC"/><rect width="960" height="16" fill="#164B69"/>
<rect x="48" y="42" width="864" height="44" rx="22" fill="#D7E9F4"/>
<text x="480" y="71" text-anchor="middle" class="title">{escape(title)}</text>
{"".join(cards)}
<style>
.title{{font:700 19px sans-serif;fill:#164B69}}
.label{{font:600 18px sans-serif;fill:#367FA7}}
.value{{font:700 26px sans-serif;fill:#164B69}}
</style>
</svg>"""


def write_preview(path: Path) -> Path:
    path.write_text(
        render_preview_svg(DashboardStats(wallet_rial=12_500_000, active_services=3, referrals=12)),
        encoding="utf-8",
    )
    return path
