"""Dependency-free deterministic London Blue graphics: main dashboard and service card.

Everything is drawn from real backend values with anti-aliased vector primitives (no fonts,
no image libraries). Numbers use a small built-in stroke face with clear Latin digits 0-9;
Persian labels stay in the Telegram caption, which Telegram shapes correctly for RTL text.
"""

import math
import struct
import threading
import zlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import cache, lru_cache
from html import escape
from pathlib import Path

Color = tuple[int, int, int]
Point = tuple[float, float]


@dataclass(frozen=True)
class DashboardStats:
    wallet_rial: int
    active_services: int
    referrals: int

    def __post_init__(self) -> None:
        if any(type(value) is not int or value < 0 for value in self.__dict__.values()):
            raise ValueError("Dashboard values must be non-negative integers")


@dataclass(frozen=True)
class ServiceCardStats:
    """Remaining traffic and time for one service; None means not known (never guessed)."""

    remaining_bytes: int | None
    total_bytes: int | None
    remaining_seconds: int | None
    total_seconds: int | None
    state: str

    def __post_init__(self) -> None:
        for value in (
            self.remaining_bytes,
            self.total_bytes,
            self.remaining_seconds,
            self.total_seconds,
        ):
            if value is not None and (type(value) is not int or value < 0):
                raise ValueError("Service card values must be non-negative integers")


WIDTH, HEIGHT = 960, 360
SERVICE_WIDTH, SERVICE_HEIGHT = 720, 330
BACKGROUND = (245, 249, 252)
PRIMARY = (22, 75, 105)
ACCENT = (54, 127, 167)
SOFT = (215, 233, 244)
WHITE = (255, 255, 255)
MUTED = (120, 152, 172)
WARNING = (196, 120, 40)


class Canvas:
    def __init__(self, width: int, height: int, color: Color) -> None:
        self.width, self.height = width, height
        self.pixels = bytearray(bytes(color) * width * height)

    @classmethod
    def from_pixels(cls, width: int, height: int, pixels: bytes) -> "Canvas":
        canvas = cls.__new__(cls)
        canvas.width, canvas.height, canvas.pixels = width, height, bytearray(pixels)
        return canvas

    def blend(self, x: int, y: int, color: Color, alpha: float) -> None:
        if alpha <= 0 or not (0 <= x < self.width and 0 <= y < self.height):
            return
        index = (y * self.width + x) * 3
        if alpha >= 1:
            self.pixels[index : index + 3] = bytes(color)
            return
        for channel in range(3):
            old = self.pixels[index + channel]
            self.pixels[index + channel] = int(old + (color[channel] - old) * alpha + 0.5)

    def mask(self, x: int, y: int, width: int, alpha: bytes, color: Color) -> None:
        """Blend a coverage mask (row-major, `width` columns) with its top-left at (x, y)."""
        solid = bytes(color)
        for index, value in enumerate(alpha):
            if not value:
                continue
            row, column = divmod(index, width)
            px, py = x + column, y + row
            if not (0 <= px < self.width and 0 <= py < self.height):
                continue
            offset = (py * self.width + px) * 3
            if value == 255:
                self.pixels[offset : offset + 3] = solid
                continue
            share = value / 255
            for channel in range(3):
                old = self.pixels[offset + channel]
                self.pixels[offset + channel] = int(old + (color[channel] - old) * share + 0.5)

    def gradient(self, top: Color, bottom: Color) -> None:
        for row in range(self.height):
            t = row / max(1, self.height - 1)
            color = bytes(int(a + (b - a) * t + 0.5) for a, b in zip(top, bottom, strict=True))
            start = row * self.width * 3
            self.pixels[start : start + self.width * 3] = color * self.width

    def rect(self, x: int, y: int, width: int, height: int, color: Color) -> None:
        for row in range(max(0, y), min(self.height, y + height)):
            start = (row * self.width + max(0, x)) * 3
            end = (row * self.width + min(self.width, x + width)) * 3
            if end > start:
                self.pixels[start:end] = bytes(color) * ((end - start) // 3)

    def rounded(
        self,
        x: int,
        y: int,
        width: int,
        height: int,
        radius: int,
        color: Color,
        alpha: float = 1,
    ) -> None:
        """Anti-aliased rounded rectangle; only the corner rows need coverage math."""
        for row in range(max(0, y), min(self.height, y + height)):
            dy = 0.0
            if row < y + radius:
                dy = y + radius - row - 0.5
            elif row >= y + height - radius:
                dy = row + 0.5 - (y + height - radius)
            if dy <= 0:
                if alpha >= 1:
                    self.rect(x, row, width, 1, color)
                else:
                    for column in range(max(0, x), min(self.width, x + width)):
                        self.blend(column, row, color, alpha)
                continue
            inset = radius - math.sqrt(max(0.0, radius * radius - dy * dy))
            left, right = x + inset, x + width - inset
            for column in range(max(0, int(left) - 1), min(self.width, int(right) + 2)):
                coverage = min(column + 1, right) - max(column, left)
                if coverage > 0:
                    self.blend(column, row, color, min(1.0, coverage) * alpha)

    def shadow(self, x: int, y: int, width: int, height: int, radius: int) -> None:
        for spread, alpha in ((9, 0.03), (5, 0.045), (2, 0.06)):
            self.rounded(
                x - spread,
                y - spread + 7,
                width + 2 * spread,
                height + 2 * spread,
                radius + spread,
                PRIMARY,
                alpha,
            )

    def circle(self, cx: float, cy: float, radius: float, color: Color, alpha: float = 1) -> None:
        for row in range(int(cy - radius) - 1, int(cy + radius) + 2):
            for column in range(int(cx - radius) - 1, int(cx + radius) + 2):
                distance = math.hypot(column + 0.5 - cx, row + 0.5 - cy)
                self.blend(column, row, color, max(0.0, min(1.0, radius - distance + 0.5)) * alpha)

    def stroke(self, points: Sequence[Point], width: float, color: Color) -> None:
        """Round-capped polyline with per-pixel distance coverage inside its bounding box."""
        half = width / 2
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        segments = list(zip(points, points[1:], strict=False)) or [(points[0], points[0])]
        for row in range(int(min(ys) - half) - 1, int(max(ys) + half) + 2):
            for column in range(int(min(xs) - half) - 1, int(max(xs) + half) + 2):
                px, py = column + 0.5, row + 0.5
                distance = min(_segment_distance(px, py, a, b) for a, b in segments)
                self.blend(column, row, color, max(0.0, min(1.0, half - distance + 0.5)))

    def arc(
        self,
        cx: float,
        cy: float,
        radius: float,
        width: float,
        start: float,
        sweep: float,
        color: Color,
    ) -> None:
        """Ring segment clockwise from `start` (radians, 0 = top) covering `sweep` radians."""
        if sweep <= 0:
            return
        outer, inner = radius + width / 2, radius - width / 2
        reach, hole = (outer + 0.5) ** 2, max(0.0, inner - 0.5)
        for row in range(int(cy - outer) - 1, int(cy + outer) + 2):
            dy = row + 0.5 - cy
            # Only the annulus can have coverage; skipped pixels would contribute nothing.
            span = math.sqrt(max(0.0, reach - dy * dy))
            gap = math.sqrt(max(0.0, hole * hole - dy * dy)) if abs(dy) < hole else 0.0
            first, last = int(cx - span) - 1, int(cx + span) + 2
            inner_first, inner_last = int(cx - gap) + 1, int(cx + gap) - 1
            for column in range(first, last):
                if inner_first < column < inner_last:
                    continue
                dx = column + 0.5 - cx
                distance = math.hypot(dx, dy)
                coverage = min(outer - distance + 0.5, distance - inner + 0.5)
                if coverage <= 0:
                    continue
                angle = (math.atan2(dx, -dy) - start) % (2 * math.pi)
                if angle <= sweep:
                    self.blend(column, row, color, min(1.0, coverage))

    def png(self) -> bytes:
        raw = b"".join(
            b"\x00" + bytes(self.pixels[row * self.width * 3 : (row + 1) * self.width * 3])
            for row in range(self.height)
        )
        header = struct.pack(">IIBBBBB", self.width, self.height, 8, 2, 0, 0, 0)
        return (
            b"\x89PNG\r\n\x1a\n"
            + _chunk(b"IHDR", header)
            + _chunk(b"IDAT", zlib.compress(raw, 9))
            + _chunk(b"IEND", b"")
        )


def _segment_distance(px: float, py: float, a: Point, b: Point) -> float:
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    length = dx * dx + dy * dy
    t = 0.0 if length == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def _arc(
    cx: float, cy: float, rx: float, ry: float, start: float, end: float, steps: int = 0
) -> list[Point]:
    """Elliptic arc in degrees (0 = right, 90 = down) from `start` to `end`, either direction."""
    steps = steps or max(6, int(abs(end - start) / 7.5))
    return [
        (
            cx + rx * math.cos(math.radians(start + (end - start) * i / steps)),
            cy + ry * math.sin(math.radians(start + (end - start) * i / steps)),
        )
        for i in range(steps + 1)
    ]


def _quad(a: Point, control: Point, b: Point, steps: int = 14) -> list[Point]:
    return [
        (
            (1 - t) ** 2 * a[0] + 2 * (1 - t) * t * control[0] + t * t * b[0],
            (1 - t) ** 2 * a[1] + 2 * (1 - t) * t * control[1] + t * t * b[1],
        )
        for t in (i / steps for i in range(steps + 1))
    ]


Glyph = tuple[float, list[list[Point]]]
# A rounded geometric stroke face: Latin digits 0-9 (tabular, zero is a full oval so it can
# never read as a dot) and the few capitals used for units and the wordmark. Coordinates are
# in em units: y 0 = cap height, 1 = baseline; the first value is the advance width.
GLYPHS: dict[str, Glyph] = {
    "0": (0.64, [_arc(0.32, 0.5, 0.25, 0.5, 0, 360, 56)]),
    "1": (0.64, [[(0.15, 0.2), (0.36, 0.0), (0.36, 1.0)]]),
    "2": (
        0.64,
        [
            _arc(0.31, 0.27, 0.24, 0.27, 200, 385)
            + _quad((0.527, 0.384), (0.4, 0.62), (0.08, 1.0))
            + [(0.57, 1.0)]
        ],
    ),
    "3": (
        0.64,
        [
            _arc(0.3, 0.25, 0.22, 0.25, 205, 450),
            _arc(0.3, 0.735, 0.25, 0.265, 270, 510),
            [(0.21, 0.49), (0.3, 0.49)],
        ],
    ),
    "4": (0.64, [[(0.45, 1.0), (0.45, 0.0), (0.06, 0.66), (0.59, 0.66)]]),
    "5": (
        0.64,
        [[(0.54, 0.0), (0.15, 0.0), (0.13, 0.45)] + _arc(0.31, 0.67, 0.25, 0.31, 225, 510)],
    ),
    "6": (
        0.64,
        [_arc(0.32, 0.68, 0.25, 0.31, 0, 360, 48), _quad((0.07, 0.66), (0.08, 0.06), (0.48, 0.02))],
    ),
    "7": (0.64, [[(0.07, 0.0), (0.57, 0.0), (0.23, 1.0)]]),
    "8": (
        0.64,
        [_arc(0.32, 0.255, 0.21, 0.245, 0, 360, 44), _arc(0.32, 0.735, 0.25, 0.265, 0, 360, 48)],
    ),
    "9": (
        0.64,
        [_arc(0.32, 0.32, 0.25, 0.31, 0, 360, 48), _quad((0.57, 0.34), (0.56, 0.95), (0.16, 0.98))],
    ),
    ",": (0.26, [[(0.13, 0.88), (0.07, 1.12)]]),
    ".": (0.26, [[(0.12, 0.95)]]),
    "-": (0.5, [[(0.1, 0.56), (0.4, 0.56)]]),
    " ": (0.3, []),
    "A": (0.66, [[(0.05, 1.0), (0.33, 0.0), (0.61, 1.0)], [(0.15, 0.66), (0.51, 0.66)]]),
    "B": (
        0.64,
        [
            [(0.08, 0.48), (0.08, 0.0), (0.3, 0.0)] + _arc(0.3, 0.24, 0.21, 0.24, 270, 450),
            [(0.08, 0.48), (0.32, 0.48)] + _arc(0.32, 0.74, 0.24, 0.26, 270, 450),
            [(0.32, 1.0), (0.08, 1.0), (0.08, 0.48)],
        ],
    ),
    "C": (0.66, [_arc(0.35, 0.5, 0.28, 0.5, 40, 320)]),
    "D": (
        0.68,
        [
            [(0.26, 0.0), (0.08, 0.0), (0.08, 1.0), (0.26, 1.0)]
            + _arc(0.26, 0.5, 0.33, 0.5, 90, -90)
        ],
    ),
    "E": (
        0.6,
        [[(0.52, 0.0), (0.08, 0.0), (0.08, 1.0), (0.52, 1.0)], [(0.08, 0.48), (0.45, 0.48)]],
    ),
    "F": (0.58, [[(0.52, 0.0), (0.08, 0.0), (0.08, 1.0)], [(0.08, 0.48), (0.44, 0.48)]]),
    "G": (
        0.7,
        [_arc(0.35, 0.5, 0.28, 0.5, 35, 320), [(0.62, 0.8), (0.62, 0.56), (0.4, 0.56)]],
    ),
    "I": (0.28, [[(0.1, 0.0), (0.1, 1.0)]]),
    "L": (0.56, [[(0.08, 0.0), (0.08, 1.0), (0.5, 1.0)]]),
    "M": (0.78, [[(0.08, 1.0), (0.08, 0.0), (0.39, 0.62), (0.7, 0.0), (0.7, 1.0)]]),
    "N": (0.66, [[(0.08, 1.0), (0.08, 0.0), (0.57, 1.0), (0.57, 0.0)]]),
    "O": (0.72, [_arc(0.36, 0.5, 0.29, 0.5, 0, 360, 56)]),
    "P": (
        0.62,
        [
            [(0.08, 1.0), (0.08, 0.0), (0.3, 0.0)]
            + _arc(0.3, 0.26, 0.24, 0.26, 270, 450)
            + [(0.08, 0.52)]
        ],
    ),
    "S": (
        0.62,
        [_arc(0.31, 0.26, 0.23, 0.26, -20, -270) + _arc(0.31, 0.75, 0.25, 0.25, -90, 160)],
    ),
    "T": (0.62, [[(0.04, 0.0), (0.58, 0.0)], [(0.31, 0.0), (0.31, 1.0)]]),
    "V": (0.66, [[(0.05, 0.0), (0.33, 1.0), (0.61, 0.0)]]),
    "X": (0.64, [[(0.07, 0.0), (0.57, 1.0)], [(0.57, 0.0), (0.07, 1.0)]]),
    "Y": (0.64, [[(0.05, 0.0), (0.32, 0.52), (0.59, 0.0)], [(0.32, 0.52), (0.32, 1.0)]]),
}


@lru_cache(maxsize=512)
def _glyph_mask(char: str, size: int, weight: float) -> tuple[int, int, int, bytes]:
    """Anti-aliased coverage of one glyph, rasterized once per size: (left, top, width, alpha).

    Each segment only visits its own padded bounding box and coverage is merged with max, so
    cost grows with the ink, not with ink x segments as a whole-glyph distance field would.
    """
    _, paths = GLYPHS[char]
    half, pad = weight / 2, int(weight / 2) + 2
    points = [(x * size, y * size) for path in paths for x, y in path] or [(0.0, 0.0)]
    left = int(min(x for x, _ in points)) - pad
    top = int(min(y for _, y in points)) - pad
    width = int(max(x for x, _ in points)) + pad - left + 1
    height = int(max(y for _, y in points)) + pad - top + 1
    alpha = bytearray(width * height)
    for path in paths:
        scaled = [(x * size - left, y * size - top) for x, y in path]
        for a, b in (
            zip(scaled, scaled[1:], strict=False) if len(scaled) > 1 else [(scaled[0],) * 2]
        ):
            x0 = max(0, int(min(a[0], b[0]) - half) - 1)
            x1 = min(width, int(max(a[0], b[0]) + half) + 2)
            y0 = max(0, int(min(a[1], b[1]) - half) - 1)
            y1 = min(height, int(max(a[1], b[1]) + half) + 2)
            for row in range(y0, y1):
                base = row * width
                for column in range(x0, x1):
                    coverage = half - _segment_distance(column + 0.5, row + 0.5, a, b) + 0.5
                    if coverage > 0:
                        value = 255 if coverage >= 1 else int(coverage * 255 + 0.5)
                        if value > alpha[base + column]:
                            alpha[base + column] = value
    return left, top, width, bytes(alpha)


def _text_width(text: str, size: float, tracking: float = 0.0) -> float:
    advance = sum(GLYPHS[char][0] for char in text if char in GLYPHS) * size
    return advance + max(0, len(text) - 1) * tracking * size


def draw_text(
    canvas: Canvas,
    text: str,
    center_x: float,
    top: float,
    size: float,
    color: Color,
    *,
    weight_ratio: float = 0.125,
    tracking: float = 0.0,
) -> None:
    """Centered single-line text; glyph masks are cached per (character, pixel size)."""
    pixels = max(6, round(size))
    weight = round(max(2.2, pixels * weight_ratio), 1)
    x = center_x - _text_width(text, pixels, tracking) / 2
    for char in text:
        if char not in GLYPHS:
            continue
        left, top_offset, width, alpha = _glyph_mask(char, pixels, weight)
        canvas.mask(round(x) + left, round(top) + top_offset, width, alpha, color)
        x += (GLYPHS[char][0] + tracking) * pixels


def fit_size(text: str, maximum: float, width: float, tracking: float = 0.0) -> float:
    """Largest size up to `maximum` that fits `width`; the value itself is never shortened."""
    return min(maximum, width / max(0.01, _text_width(text, 1.0, tracking)))


Icon = Callable[[Canvas, float, float], None]


def icon_wallet(canvas: Canvas, cx: float, cy: float) -> None:
    canvas.stroke([(cx - 12, cy - 13), (cx + 8, cy - 18), (cx + 10, cy - 12)], 3, WHITE)
    canvas.rounded(int(cx - 16), int(cy - 11), 32, 23, 5, WHITE)
    canvas.rounded(int(cx + 3), int(cy - 4), 13, 9, 3, ACCENT)
    canvas.circle(cx + 8, cy + 0.5, 2, WHITE)


def icon_shield(canvas: Canvas, cx: float, cy: float) -> None:
    outline = [
        (cx, cy - 17),
        (cx + 14, cy - 11),
        (cx + 12, cy + 4),
        (cx, cy + 17),
        (cx - 12, cy + 4),
        (cx - 14, cy - 11),
        (cx, cy - 17),
    ]
    canvas.stroke(outline, 4, WHITE)
    canvas.stroke([(cx - 6, cy), (cx - 1, cy + 5), (cx + 7, cy - 5)], 4, WHITE)


def icon_people(canvas: Canvas, cx: float, cy: float) -> None:
    canvas.circle(cx - 6, cy - 7, 6, WHITE)
    canvas.circle(cx + 9, cy - 4, 5, WHITE)
    canvas.arc(cx - 6, cy + 13, 11, 4, -math.pi / 2, math.pi, WHITE)
    canvas.arc(cx + 9, cy + 13, 8, 3.5, -math.pi / 2, math.pi, WHITE)


def icon_box(canvas: Canvas, cx: float, cy: float) -> None:
    outline = [
        (cx - 12, cy - 6),
        (cx, cy - 12),
        (cx + 12, cy - 6),
        (cx, cy),
        (cx - 12, cy - 6),
        (cx - 12, cy + 8),
        (cx, cy + 14),
        (cx + 12, cy + 8),
        (cx + 12, cy - 6),
    ]
    canvas.stroke(outline, 2.6, WHITE)
    canvas.stroke([(cx, cy), (cx, cy + 14)], 2.6, WHITE)


def icon_hourglass(canvas: Canvas, cx: float, cy: float) -> None:
    canvas.stroke([(cx - 9, cy - 13), (cx + 9, cy - 13)], 3, WHITE)
    canvas.stroke([(cx - 9, cy + 13), (cx + 9, cy + 13)], 3, WHITE)
    canvas.stroke([(cx - 7, cy - 13), (cx + 7, cy + 13)], 2.6, WHITE)
    canvas.stroke([(cx + 7, cy - 13), (cx - 7, cy + 13)], 2.6, WHITE)


def _grouped(value: int) -> str:
    return f"{value:,}"


def _toman(rial: int) -> str:
    # Exact: a rial remainder is shown as one decimal place of toman, never rounded away.
    whole, remainder = divmod(rial, 10)
    return f"{whole:,}" + (f".{remainder}" if remainder else "")


def _backdrop(canvas: Canvas, band: int, wordmark: float) -> None:
    canvas.gradient((232, 241, 248), (247, 250, 253))
    canvas.rect(0, 0, canvas.width, band, PRIMARY)
    # Restrained glass highlights on the London Blue band.
    canvas.circle(canvas.width - 70, -30, band + 4, ACCENT, 0.4)
    canvas.circle(canvas.width - 170, band - 18, 14, ACCENT, 0.3)
    canvas.circle(70, 6, band * 0.55, ACCENT, 0.22)
    canvas.rect(0, band - 3, canvas.width, 3, ACCENT)
    top = (band - wordmark) / 2
    draw_text(
        canvas, "FLEXVPN", canvas.width / 2, top, wordmark, WHITE, weight_ratio=0.15, tracking=0.2
    )


# Card left edges and icons in the image's left-to-right order: the RTL reading order is
# wallet (right), active services (center), invited users (left).
DASHBOARD_VERSION = 2
DASHBOARD_CARDS: tuple[tuple[int, Icon, str], ...] = (
    (30, icon_people, "INVITED"),
    (340, icon_shield, "ACTIVE"),
    (650, icon_wallet, "TOMAN"),
)
CARD_TOP, CARD_WIDTH, CARD_HEIGHT = 94, 280, 236
SERVICE_RINGS: tuple[tuple[int, Icon], ...] = ((520, icon_box), (200, icon_hourglass))
RING_Y, RING_RADIUS = 186, 80
_layer_lock = threading.Lock()


@cache
def _dashboard_layer() -> bytes:
    """Value-independent pixels, drawn once per process; numbers never overlap them."""
    canvas = Canvas(WIDTH, HEIGHT, BACKGROUND)
    _backdrop(canvas, 66, 22)
    for left, icon, label in DASHBOARD_CARDS:
        cx = left + CARD_WIDTH / 2
        canvas.shadow(left, CARD_TOP, CARD_WIDTH, CARD_HEIGHT, 28)
        canvas.rounded(left, CARD_TOP, CARD_WIDTH, CARD_HEIGHT, 28, WHITE)
        canvas.circle(cx, CARD_TOP + 50, 28, ACCENT)
        icon(canvas, cx, CARD_TOP + 50)
        canvas.rounded(int(cx - 58), CARD_TOP + 192, 116, 26, 13, SOFT)
        draw_text(canvas, label, cx, CARD_TOP + 199, 12, ACCENT, weight_ratio=0.17, tracking=0.16)
    return bytes(canvas.pixels)


@cache
def _service_layer() -> bytes:
    canvas = Canvas(SERVICE_WIDTH, SERVICE_HEIGHT, BACKGROUND)
    _backdrop(canvas, 56, 18)
    canvas.shadow(30, 76, SERVICE_WIDTH - 60, 228, 28)
    canvas.rounded(30, 76, SERVICE_WIDTH - 60, 228, 28, WHITE)
    for cx, icon in SERVICE_RINGS:
        canvas.arc(cx, RING_Y, RING_RADIUS, 12, 0, 2 * math.pi, SOFT)
        canvas.circle(cx, RING_Y - 48, 18, ACCENT)
        icon(canvas, cx, RING_Y - 48)
    return bytes(canvas.pixels)


def _layer(build: Callable[[], bytes]) -> bytes:
    with _layer_lock:
        return build()


def render_png(stats: DashboardStats) -> bytes:
    """Three RTL indicators: wallet RIGHT, active services CENTER, referrals LEFT."""
    canvas = Canvas.from_pixels(WIDTH, HEIGHT, _layer(_dashboard_layer))
    values = (_grouped(stats.referrals), _grouped(stats.active_services), _toman(stats.wallet_rial))
    for (left, _, _), value in zip(DASHBOARD_CARDS, values, strict=True):
        size = fit_size(value, 66, CARD_WIDTH - 44)
        # Vertically centered in the band between the icon and the unit pill.
        draw_text(canvas, value, left + CARD_WIDTH / 2, CARD_TOP + 134 - size / 2, size, PRIMARY)
    return canvas.png()


def render_service_card(stats: ServiceCardStats) -> bytes:
    """One concise card: remaining traffic ring (right) and remaining time ring (left)."""
    canvas = Canvas.from_pixels(SERVICE_WIDTH, SERVICE_HEIGHT, _layer(_service_layer))
    days = _days_text(stats.remaining_seconds)
    rings = (
        (stats.remaining_bytes, stats.total_bytes, _gb_text(stats.remaining_bytes), "GB"),
        (stats.remaining_seconds, stats.total_seconds, days, "DAY" if days == "1" else "DAYS"),
    )
    inactive = stats.state not in ("active", "on_hold")
    for (cx, _), (remaining, total, label, unit) in zip(SERVICE_RINGS, rings, strict=True):
        if remaining is not None and total:
            share = max(0.0, min(1.0, remaining / total))
            color = WARNING if share < 0.15 or inactive else ACCENT
            canvas.arc(cx, RING_Y, RING_RADIUS, 12, 0, 2 * math.pi * share, color)
        if label:
            size = fit_size(label, 38, 108)
            draw_text(canvas, label, cx, RING_Y + 8 - size / 2, size, PRIMARY)
            draw_text(canvas, unit, cx, RING_Y + 37, 11, MUTED, weight_ratio=0.17, tracking=0.16)
        else:
            canvas.rounded(cx - 22, RING_Y, 44, 8, 4, MUTED)
    return canvas.png()


def _gb_text(value: int | None) -> str:
    if value is None:
        return ""
    gigabytes = value / 1_000_000_000
    if gigabytes >= 10:
        return _grouped(int(gigabytes))
    # Truncated, never rounded up: the card must not promise traffic that is not there.
    return f"{int(gigabytes * 10) / 10:.1f}".removesuffix(".0")


def _days_text(seconds: int | None) -> str:
    if seconds is None:
        return ""
    return _grouped(max(0, math.ceil(seconds / 86400)))


def render_preview_svg(stats: DashboardStats) -> str:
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
<text x="480" y="71" text-anchor="middle" class="title">داشبورد نمونهٔ FlexVPN</text>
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
