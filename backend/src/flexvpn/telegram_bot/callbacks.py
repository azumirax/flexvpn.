"""Bounded non-secret Telegram callback identifiers."""

import base64
import re
import secrets
from uuid import UUID


def pack_uuid(value: UUID) -> str:
    return base64.urlsafe_b64encode(value.bytes).decode("ascii").rstrip("=")


def unpack_uuid(value: str) -> UUID:
    if len(value) != 22:
        raise ValueError("Malformed callback identifier")
    try:
        return UUID(bytes=base64.urlsafe_b64decode(value + "=="))
    except (ValueError, TypeError) as exc:
        raise ValueError("Malformed callback identifier") from exc


def callback(prefix: str, *values: UUID | str | int) -> str:
    parts = [prefix]
    for value in values:
        parts.append(pack_uuid(value) if isinstance(value, UUID) else str(value))
    result = ":".join(parts)
    if len(result.encode("utf-8")) > 64:
        raise ValueError("Telegram callback data exceeds 64 bytes")
    return result


_NONCE = re.compile(r"[A-Za-z0-9_-]{6}")


def new_nonce() -> str:
    """Per-render intent token: a double tap replays one intent, a re-rendered screen is new."""
    return secrets.token_urlsafe(4)


def valid_nonce(value: str) -> str:
    if not _NONCE.fullmatch(value):
        raise ValueError("Malformed callback identifier")
    return value
