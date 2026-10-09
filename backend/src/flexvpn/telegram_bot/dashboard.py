"""Dependency-free deterministic London Blue dashboard graphic."""

import struct
import zlib
from dataclasses import dataclass
from html import escape
from pathlib import Path


@dataclass(frozen=True)
class DashboardStats:
    wallet_rial: int
    active_services: int
    referrals: int

    def __post_init__(self) -> None:
        if any(type(value) is not int or value < 0 for value in self.__dict__.values()):
            raise ValueError("Dashboard values must be non-negative integers")


WIDTH, HEIGHT = 960, 320
BACKGROUND = (245, 249, 252)
PRIMARY = (22, 75, 105)
ACCENT = (54, 127, 167)
SOFT = (215, 233, 244)
WHITE = (255, 255, 255)


SEGMENTS = {
    "0": "abcedf",
    "1": "bc",
    "2": "abdeg",
    "3": "abcdg",
    "4": "bcfg",
    "5": "acdfg",
    "6": "acdefg",
    "7": "abc",
    "8": "abcdefg",
    "9": "abcdfg",
    ",": "h",
    ".": "h",
}


def _rect(
    pixels: bytearray, x: int, y: int, width: int, height: int, color: tuple[int, int, int]
) -> None:
    for row in range(max(0, y), min(HEIGHT, y + height)):
        start = (row * WIDTH + max(0, x)) * 3
        end = (row * WIDTH + min(WIDTH, x + width)) * 3
        pixels[start:end] = bytes(color) * ((end - start) // 3)


def _digit(
    pixels: bytearray, character: str, x: int, y: int, scale: int, color: tuple[int, int, int]
) -> int:
    if character in {",", "."}:
        _rect(pixels, x, y + 8 * scale, scale, scale, color)
        return 2 * scale
    active = SEGMENTS.get(character, "")
    horizontal = {
        "a": (x + scale, y, 4 * scale, scale),
        "g": (x + scale, y + 5 * scale, 4 * scale, scale),
        "d": (x + scale, y + 10 * scale, 4 * scale, scale),
    }
    vertical = {
        "f": (x, y + scale, scale, 4 * scale),
        "b": (x + 5 * scale, y + scale, scale, 4 * scale),
        "e": (x, y + 6 * scale, scale, 4 * scale),
        "c": (x + 5 * scale, y + 6 * scale, scale, 4 * scale),
    }
    for segment in active:
        if segment in horizontal:
            _rect(pixels, *horizontal[segment], color)
        elif segment in vertical:
            _rect(pixels, *vertical[segment], color)
    return 7 * scale


def _number(pixels: bytearray, text: str, center_x: int, y: int, *, scale: int = 4) -> None:
    widths = [2 * scale if char in {",", "."} else 7 * scale for char in text]
    total = sum(widths)
    x = center_x - total // 2
    for character, width in zip(text, widths, strict=True):
        _digit(pixels, character, x, y, scale, PRIMARY)
        x += width


def _toman(rial: int) -> str:
    whole, remainder = divmod(rial, 10)
    return f"{whole:,}" + (f".{remainder}" if remainder else "")


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def render_png(stats: DashboardStats) -> bytes:
    pixels = bytearray(bytes(BACKGROUND) * WIDTH * HEIGHT)
    _rect(pixels, 0, 0, WIDTH, 16, PRIMARY)
    _rect(pixels, 48, 42, WIDTH - 96, 44, SOFT)
    for left in (50, 350, 650):
        _rect(pixels, left, 112, 260, 166, WHITE)
        _rect(pixels, left, 112, 260, 10, ACCENT)
        _rect(pixels, left + 98, 140, 64, 14, SOFT)
    # RTL order: referrals left, active services center, wallet right.
    _number(pixels, f"{stats.referrals:,}", 180, 188)
    _number(pixels, f"{stats.active_services:,}", 480, 188)
    _number(pixels, _toman(stats.wallet_rial), 780, 188, scale=3)
    raw = b"".join(
        b"\x00" + pixels[row * WIDTH * 3 : (row + 1) * WIDTH * 3] for row in range(HEIGHT)
    )
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", struct.pack(">IIBBBBB", WIDTH, HEIGHT, 8, 2, 0, 0, 0))
        + _chunk(b"IDAT", zlib.compress(raw, 9))
        + _chunk(b"IEND", b"")
    )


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
