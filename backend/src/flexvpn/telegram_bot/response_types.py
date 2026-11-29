"""Keep aiogram's parametrized `Response[...]` models alive for the whole bot process.

aiogram validates every Bot API reply with `Response[method.__returning__]`. Pydantic caches a
parametrized generic model only weakly, so between two calls the model is often collected and
then rebuilt from its core schema: measured at ~0.2 ms per call and ~14% of the bot's CPU under
load (docs/performance/LOAD_AND_STABILITY_2026-11.md). Building each one once and holding a
strong reference makes every later lookup a cache hit; replies are validated exactly as before.
"""

from __future__ import annotations

import inspect
import logging
from typing import Any

from aiogram import methods
from aiogram.methods.base import Response, TelegramMethod

logger = logging.getLogger(__name__)
_PINNED: dict[Any, type[Any]] = {}


def pin_response_types() -> int:
    """Build `Response[T]` for every Bot API method once; returns the number pinned."""
    for name in dir(methods):
        method = getattr(methods, name)
        if not (inspect.isclass(method) and issubclass(method, TelegramMethod)):
            continue
        returning = getattr(method, "__returning__", None)
        if returning is None or returning in _PINNED:
            continue
        try:
            _PINNED[returning] = Response[returning]  # type: ignore[valid-type]
        except Exception:  # noqa: BLE001 - an unusual return type only stays unpinned
            logger.debug("Response type for %s not pinned", name)
    return len(_PINNED)
