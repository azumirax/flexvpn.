"""Dependency-free deterministic London Blue graphics: main dashboard and service card.

Everything is drawn from real backend values with anti-aliased vector primitives (no fonts,
no image libraries). Persian digits are vector strokes; labels stay in the Telegram caption,
which Telegram shapes correctly for Persian RTL text.
"""

import math
import struct
import threading
import zlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import cache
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


WIDTH, HEIGHT = 960, 320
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


def _ellipse(cx: float, cy: float, rx: float, ry: float, steps: int = 28) -> list[Point]:
    return [
        (cx + rx * math.sin(2 * math.pi * i / steps), cy - ry * math.cos(2 * math.pi * i / steps))
        for i in range(steps + 1)
    ]


# Persian (Extended Arabic-Indic) digits as strokes in a 0..1 box, advance 0.62 of height.
GLYPHS: dict[str, list[list[Point]]] = {
    "0": [_ellipse(0.31, 0.58, 0.05, 0.06, 12)],
    "1": [[(0.24, 0.1), (0.3, 0.2), (0.31, 0.92)]],
    "2": [[(0.22, 0.92), (0.24, 0.4), (0.2, 0.1)], [(0.24, 0.38), (0.4, 0.36), (0.5, 0.12)]],
    "3": [
        [(0.18, 0.92), (0.2, 0.4), (0.16, 0.1)],
        [(0.2, 0.38), (0.31, 0.34), (0.35, 0.14), (0.4, 0.34), (0.52, 0.32), (0.56, 0.1)],
    ],
    "4": [
        [(0.42, 0.92), (0.42, 0.08)],
        [(0.42, 0.12), (0.2, 0.18), (0.24, 0.3), (0.42, 0.32)],
        [(0.42, 0.36), (0.16, 0.44), (0.22, 0.58), (0.42, 0.6)],
    ],
    "5": [
        [(0.31, 0.24), (0.12, 0.62), (0.18, 0.86), (0.31, 0.92)]
        + [(0.44, 0.86), (0.5, 0.62), (0.31, 0.24)]
    ],
    "6": [
        [(0.5, 0.1), (0.24, 0.12), (0.16, 0.26), (0.28, 0.38)]
        + [(0.46, 0.4), (0.36, 0.64), (0.18, 0.92)]
    ],
    "7": [[(0.1, 0.1), (0.31, 0.92), (0.52, 0.1)]],
    "8": [[(0.1, 0.92), (0.31, 0.1), (0.52, 0.92)]],
    "9": [_ellipse(0.28, 0.3, 0.15, 0.17, 20), [(0.43, 0.3), (0.42, 0.92)]],
    ",": [[(0.16, 0.84), (0.11, 0.98)]],
    ".": [_ellipse(0.13, 0.9, 0.03, 0.03, 8)],
}
ADVANCE = {",": 0.3, ".": 0.3}
GAP = 0.06


def _text_width(text: str, size: float) -> float:
    advance = sum(ADVANCE.get(char, 0.62) * size for char in text)
    return advance + max(0, len(text) - 1) * GAP * size


def draw_number(
    canvas: Canvas, text: str, center_x: float, top: float, size: float, color: Color
) -> None:
    x = center_x - _text_width(text, size) / 2
    weight = max(2.5, size * 0.11)
    for char in text:
        for path in GLYPHS.get(char, []):
            canvas.stroke([(x + px * size, top + py * size) for px, py in path], weight, color)
        x += ADVANCE.get(char, 0.62) * size + GAP * size


def fit_number(text: str, maximum: float, width: float) -> float:
    return min(maximum, width / max(1.0, _text_width(text, 1.0)))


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
        (cx - 14, cy - 7),
        (cx, cy - 14),
        (cx + 14, cy - 7),
        (cx, cy),
        (cx - 14, cy - 7),
        (cx - 14, cy + 9),
        (cx, cy + 16),
        (cx + 14, cy + 9),
        (cx + 14, cy - 7),
    ]
    canvas.stroke(outline, 3, WHITE)
    canvas.stroke([(cx, cy), (cx, cy + 16)], 3, WHITE)


def icon_hourglass(canvas: Canvas, cx: float, cy: float) -> None:
    canvas.stroke([(cx - 11, cy - 15), (cx + 11, cy - 15)], 3.5, WHITE)
    canvas.stroke([(cx - 11, cy + 15), (cx + 11, cy + 15)], 3.5, WHITE)
    canvas.stroke([(cx - 8, cy - 15), (cx + 8, cy + 15)], 3, WHITE)
    canvas.stroke([(cx + 8, cy - 15), (cx - 8, cy + 15)], 3, WHITE)


def _grouped(value: int) -> str:
    return f"{value:,}"


def _toman(rial: int) -> str:
    whole, remainder = divmod(rial, 10)
    return f"{whole:,}" + (f".{remainder}" if remainder else "")


def _backdrop(canvas: Canvas, band: int) -> None:
    canvas.gradient((236, 245, 251), (247, 251, 253))
    canvas.rect(0, 0, canvas.width, band, PRIMARY)
    # Restrained glass highlights on the London Blue band.
    canvas.circle(canvas.width - 90, -10, 70, ACCENT, 0.35)
    canvas.circle(120, band - 6, 46, ACCENT, 0.22)
    canvas.rounded(canvas.width // 2 - 60, 22, 120, 10, 5, WHITE, 0.55)


DASHBOARD_CARDS: tuple[tuple[int, Icon], ...] = (
    (40, icon_people),
    (350, icon_shield),
    (660, icon_wallet),
)
SERVICE_RINGS: tuple[tuple[int, Icon], ...] = ((520, icon_box), (200, icon_hourglass))
_layer_lock = threading.Lock()


@cache
def _dashboard_layer() -> bytes:
    """Value-independent pixels, drawn once per process; numbers never overlap them."""
    canvas = Canvas(WIDTH, HEIGHT, BACKGROUND)
    _backdrop(canvas, 72)
    for left, icon in DASHBOARD_CARDS:
        canvas.shadow(left, 92, 260, 196, 26)
        canvas.rounded(left, 92, 260, 196, 26, WHITE)
        canvas.circle(left + 130, 132, 30, ACCENT)
        icon(canvas, left + 130, 132)
        canvas.rounded(left + 100, 268, 60, 6, 3, SOFT)
    return bytes(canvas.pixels)


@cache
def _service_layer() -> bytes:
    canvas = Canvas(720, 300, BACKGROUND)
    _backdrop(canvas, 62)
    canvas.shadow(30, 72, 660, 208, 26)
    canvas.rounded(30, 72, 660, 208, 26, WHITE)
    for cx, icon in SERVICE_RINGS:
        canvas.arc(cx, 176, 74, 14, 0, 2 * math.pi, SOFT)
        canvas.circle(cx, 148, 22, ACCENT)
        icon(canvas, cx, 148)
    return bytes(canvas.pixels)


def _layer(build: Callable[[], bytes]) -> bytes:
    with _layer_lock:
        return build()


def render_png(stats: DashboardStats) -> bytes:
    """Three RTL indicators: wallet RIGHT, active services CENTER, referrals LEFT."""
    canvas = Canvas.from_pixels(WIDTH, HEIGHT, _layer(_dashboard_layer))
    values = (_grouped(stats.referrals), _grouped(stats.active_services), _toman(stats.wallet_rial))
    for (left, _), value in zip(DASHBOARD_CARDS, values, strict=True):
        size = fit_number(value, 62, 220)
        draw_number(canvas, value, left + 130, 188 + (62 - size) / 2, size, PRIMARY)
    return canvas.png()


def render_service_card(stats: ServiceCardStats) -> bytes:
    """One concise card: remaining traffic ring (right) and remaining time ring (left)."""
    canvas = Canvas.from_pixels(720, 300, _layer(_service_layer))
    rings: tuple[tuple[int, int | None, int | None, str], ...] = (
        (520, stats.remaining_bytes, stats.total_bytes, _gb_text(stats.remaining_bytes)),
        (200, stats.remaining_seconds, stats.total_seconds, _days_text(stats.remaining_seconds)),
    )
    inactive = stats.state not in ("active", "on_hold")
    for cx, remaining, total, label in rings:
        cy = 176
        if remaining is not None and total:
            share = max(0.0, min(1.0, remaining / total))
            color = WARNING if share < 0.15 or inactive else ACCENT
            canvas.arc(cx, cy, 74, 14, 0, 2 * math.pi * share, color)
        if label:
            size = fit_number(label, 40, 104)
            draw_number(canvas, label, cx, cy + 6 + (40 - size) / 2, size, PRIMARY)
        else:
            canvas.rounded(cx - 22, cy + 20, 44, 8, 4, MUTED)
    return canvas.png()


def _gb_text(value: int | None) -> str:
    if value is None:
        return ""
    gigabytes = value / 1_000_000_000
    if gigabytes >= 10:
        return _grouped(int(gigabytes))
    return f"{int(gigabytes * 10) / 10:.1f}".rstrip("0").rstrip(".").replace(".", ",") or "0"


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
