"""Shared Persian customer-facing value formatting for bot screens and notifications."""

from datetime import datetime
from typing import cast
from zoneinfo import ZoneInfo

import jdatetime

TEHRAN = ZoneInfo("Asia/Tehran")


def bytes_text(value: int | None) -> str:
    if value is None:
        return "اطلاعات تازه در دسترس نیست"
    return f"{value / 1_000_000_000:.2f}".rstrip("0").rstrip(".") + " گیگابایت"


def jalali(value: datetime) -> str:
    local = value.astimezone(TEHRAN)
    return cast(str, jdatetime.datetime.fromgregorian(datetime=local).strftime("%Y/%m/%d - %H:%M"))


def expiry_text(value: object | None) -> str:
    if not isinstance(value, datetime):
        return "پس از اولین اتصال"
    return jalali(value)


def toman(rial: int) -> str:
    whole, remainder = divmod(rial, 10)
    return f"{whole:,}" + (f"٫{remainder}" if remainder else "")


def hours_text(seconds: int) -> str:
    if seconds % 86400 == 0:
        return f"{seconds // 86400} روز"
    if seconds >= 3600:
        return f"{seconds // 3600} ساعت"
    return f"{max(1, seconds // 60)} دقیقه"
