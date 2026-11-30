"""End-to-end Telegram harness: the real Dispatcher, routers, middleware chain and Redis FSM,
with a fake Bot API session that records every call and returns plausible objects.

Updates go through aiogram's own routing (filters, states, middleware order), so a handler
that is unreachable in production (P5-X01) is unreachable here too. No network is used.
"""

import asyncio
import itertools
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import pytest
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.base import BaseSession
from aiogram.enums import ParseMode
from aiogram.methods import TelegramMethod
from aiogram.types import (
    CallbackQuery,
    Chat,
    ChatMemberMember,
    Message,
    MessageOriginHiddenUser,
    PhotoSize,
    Update,
    User,
)

from flexvpn.telegram_bot import ui
from flexvpn.telegram_bot.fsm import redis_storage
from flexvpn.telegram_bot.middleware import (
    MaintenanceMiddleware,
    NavigationStateMiddleware,
    TrustedIdentityMiddleware,
)
from flexvpn.telegram_bot.presentation import PresentationMiddleware

REDIS_URL = os.environ.get("TEST_REDIS_URL", "redis://127.0.0.1:6379/15")
BOT_USER = User(id=42, is_bot=True, first_name="Shop")


ROUTER_MODULES = (
    "start",
    "commerce",
    "services",
    "support",
    "wallet",
    "history",
    "customer",
    "admin_quick",
    "admin_emoji",
    "fallback",
)


def detach_routers() -> None:
    """Module-level child routers belong to one parent at a time; tests rebuild the tree."""
    from flexvpn.telegram_bot import routers as package

    for name in ROUTER_MODULES:
        module = __import__(f"{package.__name__}.{name}", fromlist=["router"])
        module.router._parent_router = None
        if hasattr(module, "keys"):  # the admin reply-keyboard router
            module.keys._parent_router = None


@pytest.fixture(autouse=True)
def detached_routers():
    yield
    detach_routers()
    ui.reset_state()


def _rich_text(params: dict[str, Any]) -> str | None:
    """The plain text of a Rich message (its blocks' strings, in order)."""
    rich = params.get("rich_message")
    if rich is None:
        return None
    parts: list[str] = []

    def walk(value: Any) -> None:
        if isinstance(value, str):
            parts.append(value)
        elif isinstance(value, dict):
            for key, item in value.items():
                if key in ("text", "blocks", "items", "cells", "rows"):
                    walk(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                walk(item)
        elif hasattr(value, "model_dump"):
            walk(value.model_dump())

    walk(rich)
    return "".join(parts)


@dataclass
class Call:
    method: str
    params: dict[str, Any]


class FakeSession(BaseSession):
    """Answers Bot API methods locally; `fail` maps a method name to an exception to raise."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[Call] = []
        self.fail: dict[str, Exception] = {}
        self._ids = itertools.count(5000)

    async def close(self) -> None:
        return None

    async def stream_content(self, *_args: Any, **_kwargs: Any):  # type: ignore[override]
        raise NotImplementedError
        yield b""

    def _message(self, chat_id: int, *, photo: bool = False, text: str | None = None) -> Message:
        return Message(
            message_id=next(self._ids),
            date=datetime.now(UTC),
            chat=Chat(id=chat_id, type="private"),
            from_user=BOT_USER,
            text=None if photo else (text or "screen"),
            photo=[PhotoSize(file_id="photo-id", file_unique_id="u", width=1, height=1)]
            if photo
            else None,
        )

    async def make_request(
        self, bot: Bot, method: TelegramMethod[Any], timeout: int | None = None
    ) -> Any:
        name = type(method).__name__
        params = method.model_dump(exclude_none=True)
        self.calls.append(Call(name, params))
        await asyncio.sleep(0)
        if name in self.fail:
            raise self.fail.pop(name)
        chat_id = int(params.get("chat_id") or 0)
        if name in ("SendMessage", "SendRichMessage"):
            return self._message(chat_id, text=params.get("text"))
        if name in ("SendPhoto",):
            return self._message(chat_id, photo=True)
        if name == "EditMessageText":
            message = self._message(chat_id, text=params.get("text"))
            return message.model_copy(update={"message_id": params["message_id"]})
        if name == "EditMessageMedia":
            message = self._message(chat_id, photo=True)
            return message.model_copy(update={"message_id": params["message_id"]})
        if name == "GetChatMember":
            return ChatMemberMember(user=User(id=params["user_id"], is_bot=False, first_name="c"))
        if name == "GetMe":
            return BOT_USER
        return True

    def named(self, method: str) -> list[Call]:
        return [call for call in self.calls if call.method == method]

    def texts(self) -> list[str]:
        """Every visible text: sent/edited screens, captions and callback toasts/alerts."""
        out = []
        for call in self.calls:
            for key in ("text", "caption"):
                if isinstance(call.params.get(key), str):
                    out.append(call.params[key])
        return out


@dataclass
class Harness:
    """Create inside the scenario's event loop (the Redis pool binds to it)."""

    engine: Any
    domain: Any
    storage: Any = None
    session: FakeSession = field(default_factory=FakeSession)
    _ids: itertools.count = field(default_factory=lambda: itertools.count(1))

    def __post_init__(self) -> None:
        from flexvpn.telegram_bot.routers import build_router

        if self.storage is None:
            self.storage = redis_storage(REDIS_URL)
        self.bot = Bot(
            token="42:TEST-ONLY",
            session=self.session,
            default=DefaultBotProperties(parse_mode=ParseMode.HTML),
        )
        self.dispatcher = self._dispatcher(build_router)

    def _dispatcher(self, build_router: Any) -> Dispatcher:
        detach_routers()
        dispatcher = Dispatcher(storage=self.storage)
        router = build_router()
        identity = TrustedIdentityMiddleware(self.engine)
        presentation = PresentationMiddleware(self.engine)
        maintenance = MaintenanceMiddleware()
        for observer in (router.message, router.callback_query):
            observer.outer_middleware(identity)
            observer.outer_middleware(presentation)
            observer.outer_middleware(maintenance)
        router.callback_query.middleware(NavigationStateMiddleware())
        dispatcher.include_router(router)
        return dispatcher

    async def restart(self) -> None:
        """A new bot process: fresh in-memory UI state, same Redis conversation store."""
        from flexvpn.telegram_bot.routers import build_router

        await self.storage.close()
        ui.reset_state()
        self.storage = redis_storage(REDIS_URL)
        self.dispatcher = self._dispatcher(build_router)

    async def _feed(self, update: Update) -> None:
        await self.dispatcher.feed_update(self.bot, update, bot_domain=self.domain)
        await ui.settle()

    def _user(self, telegram_id: int) -> User:
        return User(id=telegram_id, is_bot=False, first_name="c", username=f"u{telegram_id}")

    async def text(self, telegram_id: int, value: str, *, hidden_forward: bool = False) -> Message:
        origin = (
            MessageOriginHiddenUser(date=datetime.now(UTC), sender_user_name="hidden")
            if hidden_forward
            else None
        )
        message = Message(
            message_id=next(self._ids),
            date=datetime.now(UTC),
            chat=Chat(id=telegram_id, type="private"),
            from_user=self._user(telegram_id),
            text=value,
            forward_origin=origin,
        )
        await self._feed(Update(update_id=next(self._ids), message=message))
        return message

    async def press(self, telegram_id: int, data: str, *, message_id: int = 900) -> None:
        screen = Message(
            message_id=message_id,
            date=datetime.now(UTC),
            chat=Chat(id=telegram_id, type="private"),
            from_user=BOT_USER,
            text="screen",
        )
        query = CallbackQuery(
            id=f"cb-{next(self._ids)}",
            from_user=self._user(telegram_id),
            chat_instance="ci",
            message=screen,
            data=data,
        )
        await self._feed(Update(update_id=next(self._ids), callback_query=query))

    def answers(self) -> list[dict[str, Any]]:
        return [call.params for call in self.session.named("AnswerCallbackQuery")]

    def last_text(self) -> str:
        texts = [
            # A Rich screen (automatic since Rich has no customer opt-in) carries its blocks.
            call.params.get("text") or call.params.get("caption") or _rich_text(call.params)
            for call in self.session.calls
            if call.method in ("SendMessage", "EditMessageText", "SendPhoto")
        ]
        return str(texts[-1]) if texts else ""

    def buttons(self) -> list[str]:
        for call in reversed(self.session.calls):
            markup = call.params.get("reply_markup")
            if call.method in ("SendMessage", "EditMessageText", "SendPhoto") and markup:
                return [
                    item.get("callback_data") or ""
                    for row in markup.get("inline_keyboard", [])
                    for item in row
                ]
        return []


@pytest.fixture
def fsm_storage():
    import redis

    client = redis.Redis.from_url(REDIS_URL, socket_connect_timeout=1)
    try:
        client.ping()
    except redis.exceptions.RedisError:
        if os.environ.get("CI"):
            raise
        pytest.skip("Redis unavailable for FSM tests")
    for key in client.scan_iter("flexvpn:fsm:*"):
        client.delete(key)
    yield REDIS_URL
    for key in client.scan_iter("flexvpn:fsm:*"):
        client.delete(key)
    client.close()
