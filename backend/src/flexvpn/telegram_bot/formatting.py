"""Shared Persian customer-facing value formatting for bot screens and notifications.

Numbers use Latin digits everywhere (text and images) for one consistent, legible style.
Left-to-right values such as dates are wrapped in Unicode isolates so the bidi algorithm
cannot reorder their parts inside a Persian line; copyable values are never wrapped.
"""

from datetime import datetime
from typing import cast
from zoneinfo import ZoneInfo

import jdatetime

from flexvpn.traffic_units import GIB, gib_text, mib_text

TEHRAN = ZoneInfo("Asia/Tehran")
LRI, PDI = "⁦", "⁩"


def ltr(value: object) -> str:
    return f"{LRI}{value}{PDI}"


def bytes_text(value: int | None) -> str:
    """Binary units, as PasarGuard and VPN clients show them: 1 گیگ = 1 GiB (P5-U01).

    A legacy decimal 30 GB entitlement is shown truthfully as 27.94 گیگ, never as 30.
    """
    if value is None:
        return "اطلاعات تازه در دسترس نیست"
    if value == 0 or value >= GIB:
        return f"{gib_text(value)} گیگ"
    return f"{mib_text(value)} مگ"


def _jalali(value: datetime, pattern: str) -> str:
    local = value.astimezone(TEHRAN)
    return cast(str, jdatetime.datetime.fromgregorian(datetime=local).strftime(pattern))


def jalali(value: datetime) -> str:
    """Tehran date and time, e.g. 1405/07/22 · 14:30, safe inside Persian text."""
    return ltr(_jalali(value, "%Y/%m/%d · %H:%M"))


def clock(value: datetime) -> str:
    """Tehran time with seconds, for "last checked" lines."""
    return ltr(_jalali(value, "%H:%M:%S"))


def hour_minute(value: datetime) -> str:
    """Tehran time as HH:MM (Latin digits), for short notices."""
    return ltr(_jalali(value, "%H:%M"))


def jalali_date(value: datetime) -> str:
    return ltr(_jalali(value, "%Y/%m/%d"))


def expiry_text(value: object | None) -> str:
    if not isinstance(value, datetime):
        return "پس از اولین اتصال"
    return jalali(value)


def toman(rial: int) -> str:
    """Exact toman amount: a rial remainder stays as one decimal place, never rounded."""
    whole, remainder = divmod(rial, 10)
    return f"{whole:,}" + (f".{remainder}" if remainder else "")


def hours_text(seconds: int) -> str:
    if seconds % 86400 == 0:
        return f"{seconds // 86400} روز"
    if seconds >= 3600:
        return f"{seconds // 3600} ساعت"
    return f"{max(1, seconds // 60)} دقیقه"
