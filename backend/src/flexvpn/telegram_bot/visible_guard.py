"""Issue #93: the last line of defence before Telegram.

Every Bot API call this process makes (screens, edits, captions, notifications from the outbox,
callback popups, inline/reply button labels, input placeholders, file names, commands and the
bot profile) passes this request middleware. Visible text that still spells the project's
internal name, for example in an older custom text, plan, TestOffer, label, support reply or
broadcast, is sent with the configured brand instead (`brand_guard.scrub`). Links, e-mail
addresses, @usernames, HTML tags, code blocks, callback data and copied values are never
changed, so every button and link keeps working. Rich messages (`rich_message` blocks, whose
`text` is a list of spans) are cleaned the same way; their code spans stay exact.

Sources are fixed where they are rendered; this guard only catches what a source missed, and
logs (without content) every replacement so the source can be found.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from typing import Any

from aiogram import Bot
from aiogram.client.default import Default
from aiogram.client.session.middlewares.base import (
    BaseRequestMiddleware,
    NextRequestMiddlewareType,
)
from aiogram.methods import TelegramMethod
from aiogram.methods.base import TelegramType
from aiogram.types import InputFile, RichTextCode
from pydantic import BaseModel

from flexvpn import brand_guard

logger = logging.getLogger("flexvpn.bot.visible_guard")

# Field names that Telegram shows to a person.
VISIBLE = frozenset(
    {
        "text",
        "caption",
        "title",
        "description",
        "short_description",
        "name",
        "question",
        "explanation",
        "input_field_placeholder",
        "label",
        "quote",
        "message_text",
    }
)
# Never changed: routing data, links, copied values and identifiers. (`media`/`thumbnail` are
# walked: a string there is a file reference and never visible text, an InputMedia carries a
# caption and an uploaded file a name.)
OPAQUE = frozenset(
    {
        "callback_data",
        "url",
        "login_url",
        "web_app",
        "copy_text",
        "switch_inline_query",
        "switch_inline_query_current_chat",
        "switch_inline_query_chosen_chat",
        "callback_game",
        "pay",
        "custom_emoji_id",
        "file_id",
        "entities",
        "caption_entities",
        "parse_mode",
        "chat_id",
        "message_id",
        "reply_parameters",
        "link_preview_options",
    }
)
_HTML_FIELDS = frozenset({"text", "caption", "message_text", "quote"})


def _html(owner: object, bot: Bot | None) -> bool:
    mode = getattr(owner, "parse_mode", None)
    if isinstance(mode, Default):
        mode = bot.default[mode.name] if bot is not None else "HTML"
    return str(mode or "").upper() == "HTML"


class _Pass:
    def __init__(self, replacement: str, bot: Bot | None) -> None:
        self.replacement = replacement
        self.bot = bot
        self.changed: list[str] = []

    def text(self, value: str, *, html: bool, where: str) -> str:
        cleaned = brand_guard.scrub(value, self.replacement, html=html)
        if cleaned != value:
            self.changed.append(where)
        return cleaned

    def value(self, value: Any, where: str, name: str = "", html: bool = False) -> Any:
        if isinstance(value, str):
            # A visible field may hold a list of text spans (Rich messages: blocks' `text`).
            return self.text(value, html=html, where=where) if name in VISIBLE else value
        if isinstance(value, list):
            items = [self.value(item, f"{where}[]", name, html) for item in value]
            return items if any(a is not b for a, b in zip(items, value, strict=True)) else value
        if isinstance(value, InputFile):
            if value.filename and brand_guard.contains_internal(value.filename, strict=True):
                value.filename = "file" + (
                    "." + value.filename.rsplit(".", 1)[1] if "." in value.filename else ""
                )
                self.changed.append(f"{where}.filename")
            return value
        if isinstance(value, RichTextCode):
            return value  # like <code>: links, usernames and copied values stay exact
        if isinstance(value, BaseModel):
            updates = self.fields(value, where)
            return value.model_copy(update=updates) if updates else value
        return value

    def fields(self, model: BaseModel, where: str) -> dict[str, Any]:
        updates: dict[str, Any] = {}
        names = list(type(model).model_fields) + list(model.model_extra or {})
        for name in names:
            if name in OPAQUE:
                continue
            current = getattr(model, name, None)
            if current is None:
                continue
            html = name in _HTML_FIELDS and _html(model, self.bot)
            cleaned = self.value(current, f"{where}.{name}", name, html)
            if cleaned is not current and cleaned != current:
                updates[name] = cleaned
        return updates


def guard_method(
    method: TelegramMethod[Any], replacement: str, bot: Bot | None = None
) -> list[str]:
    """Clean `method` in place; returns the changed field paths (for logging and tests)."""
    run = _Pass(brand_guard.display_brand(replacement), bot)
    updates = run.fields(method, type(method).__name__)
    for name, value in updates.items():
        setattr(method, name, value)
    if updates:
        # Offsets of explicit entities no longer match a changed text; this codebase sends
        # HTML or plain text only, so dropping them never loses content.
        for field in ("entities", "caption_entities"):
            if getattr(method, field, None):
                setattr(method, field, None)
    return run.changed


class VisibleTextGuard(BaseRequestMiddleware):
    """Bot session middleware; `brand` loads the display brand (blocking, run in a thread)."""

    def __init__(self, brand: Callable[[], str], *, ttl: float = 30.0) -> None:
        self._load = brand
        self._ttl = ttl
        self._value = brand_guard.NEUTRAL_BRAND
        self._loaded_at = float("-inf")
        self._lock = asyncio.Lock()

    async def brand(self) -> str:
        if time.monotonic() - self._loaded_at < self._ttl:
            return self._value
        async with self._lock:
            if time.monotonic() - self._loaded_at >= self._ttl:
                try:
                    self._value = brand_guard.display_brand(await asyncio.to_thread(self._load))
                except Exception:  # noqa: BLE001 - never block a message over the brand
                    logger.warning("Brand unavailable; the neutral label is used")
                self._loaded_at = time.monotonic()
        return self._value

    async def __call__(
        self,
        make_request: NextRequestMiddlewareType[TelegramType],
        bot: Bot,
        method: TelegramMethod[TelegramType],
    ) -> Any:
        changed = guard_method(method, await self.brand(), bot)
        if changed:
            logger.warning(
                "Internal project name replaced before Telegram in %s", ", ".join(changed)
            )
        return await make_request(bot, method)


def database_brand(engine: Any) -> Callable[[], str]:
    def load() -> str:
        from sqlalchemy.orm import Session

        from flexvpn.branding import current_brand

        with Session(engine) as session:
            return current_brand(session).name

    return load


def install(bot: Bot, brand: Callable[[], str]) -> VisibleTextGuard:
    """Register the guard on `bot`'s session (every request of this bot passes it)."""
    guard = VisibleTextGuard(brand)
    bot.session.middleware(guard)
    return guard
