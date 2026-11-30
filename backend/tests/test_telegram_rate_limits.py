"""Issue #102: Telegram limits shared by every process, and one bounded interactive retry."""

import asyncio
import os
from typing import Any

import pytest
from aiogram.exceptions import TelegramRetryAfter
from aiogram.methods import (
    AnswerCallbackQuery,
    CopyMessage,
    EditMessageText,
    SendChatAction,
    SendMessage,
    SendPhoto,
)
from redis.asyncio import Redis

from flexvpn.telegram_bot import rate_limits as rl
from flexvpn.telegram_delivery import FloodGate

REDIS_URL = os.environ.get("TEST_REDIS_URL", "redis://127.0.0.1:6379/15")


def run(coroutine: Any) -> Any:
    return asyncio.run(coroutine)


async def _redis() -> Redis:
    client = Redis.from_url(REDIS_URL, socket_connect_timeout=1)
    try:
        await client.ping()
    except Exception:  # noqa: BLE001
        await client.aclose()
        if os.environ.get("CI"):
            raise
        pytest.skip("Redis unavailable for rate limit tests")
    async for key in client.scan_iter(f"{rl.PREFIX}:*"):
        await client.delete(key)
    return client


@pytest.fixture(autouse=True)
def clean() -> None:
    rl.reset_state()


class Sleeps:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.calls: list[float] = []
        real = asyncio.sleep

        async def fake(seconds: float, *args: Any) -> None:
            self.calls.append(seconds)
            await real(0)

        monkeypatch.setattr(rl.asyncio, "sleep", fake)


def test_only_methods_that_post_a_message_are_limited() -> None:
    assert rl.posts_message(SendMessage(chat_id=1, text="x"))
    assert rl.posts_message(SendPhoto(chat_id=1, photo="p"))
    assert rl.posts_message(CopyMessage(chat_id=1, from_chat_id=2, message_id=3))
    assert not rl.posts_message(SendChatAction(chat_id=1, action="typing"))
    assert not rl.posts_message(EditMessageText(chat_id=1, message_id=2, text="x"))
    assert not rl.posts_message(AnswerCallbackQuery(callback_query_id="q"))


def test_private_and_group_buckets_are_shared_by_processes(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    sleeps = Sleeps(monkeypatch)

    async def scenario() -> tuple[list[float], list[float]]:
        first_redis, second_redis = await _redis(), await _redis()
        first, second = rl.SharedLimits(first_redis, 42), rl.SharedLimits(second_redis, 42)
        try:
            # a private chat: a burst of three, then about one per second, whichever process
            private = [await first.wait_for_slot(7) for _ in range(2)]
            private += [await second.wait_for_slot(7) for _ in range(2)]
            group = [await first.wait_for_slot(-100), await second.wait_for_slot(-100)]
            return private, group
        finally:
            await first_redis.aclose()
            await second_redis.aclose()

    private, group = run(scenario())
    assert private[:3] == [0, 0, 0]
    assert 0.9 <= private[3] <= 1.0
    assert group[0] == 0 and 2.9 <= group[1] <= 3.0  # 20 per minute
    assert sleeps.calls == [private[3], group[1]]


def test_without_redis_each_process_limits_itself(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    Sleeps(monkeypatch)

    async def scenario() -> list[float]:
        down = Redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.2)
        limits = rl.SharedLimits(down, 42)
        try:
            waits = [await limits.wait_for_slot(7) for _ in range(4)]
            await limits.flood(7, 2)
            waits.append(await limits.chat_pause(7))
            waits.append(await limits.global_pause())
            return waits
        finally:
            await down.aclose()

    waits = run(scenario())
    assert waits[:3] == [0, 0, 0] and 0.9 <= waits[3] <= 1.0
    assert 1.5 < waits[4] <= 2 and 1.5 < waits[5] <= 2


def test_a_flood_wait_reaches_background_senders_of_every_process() -> None:
    async def scenario() -> tuple[float, float, float]:
        first_redis, second_redis = await _redis(), await _redis()
        first, second = rl.SharedLimits(first_redis, 42), rl.SharedLimits(second_redis, 42)
        try:
            await first.flood(7, 3)
            gate = FloodGate(second)
            return await second.chat_pause(7), await gate.pause(), await second.chat_pause(8)
        finally:
            await first_redis.aclose()
            await second_redis.aclose()

    chat, gate, other = run(scenario())
    assert 2.5 < chat <= 3 and 2.5 < gate <= 3
    assert other == 0  # another customer's interactive replies are not held


class Api:
    """make_request stand-in: raises the queued 429s, then answers."""

    def __init__(self, *floods: int) -> None:
        self.floods = list(floods)
        self.calls = 0

    async def __call__(self, bot: Any, method: Any) -> str:
        self.calls += 1
        if self.floods:
            raise TelegramRetryAfter(method, "Flood control exceeded", self.floods.pop(0))
        return "sent"


def _middleware(versions: dict[tuple[int, int], int] | None = None) -> rl.TelegramLimits:
    limits = rl.SharedLimits(None, 42)
    table = versions if versions is not None else {}
    return rl.TelegramLimits(limits, screen_version=lambda c, m: table.get((c, m), 0))


async def _call(
    middleware: rl.TelegramLimits, api: Api, method: Any, context: rl.Interactive | None
) -> Any:
    token = rl.current_update.set(context)
    try:
        return await middleware(api, None, method)  # type: ignore[arg-type]
    finally:
        rl.current_update.reset(token)


def test_an_interactive_reply_is_repeated_once_after_a_short_flood(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    sleeps = Sleeps(monkeypatch)
    edit = EditMessageText(chat_id=7, message_id=5, text="x")
    api = Api(3)
    assert run(_call(_middleware(), api, edit, rl.Interactive(7, 100))) == "sent"
    assert api.calls == 2 and 3 in sleeps.calls
    # a second 429 is not retried again
    api = Api(2, 2)
    with pytest.raises(TelegramRetryAfter):
        run(_call(_middleware(), api, edit, rl.Interactive(7, 101)))
    assert api.calls == 2


@pytest.mark.parametrize("case", ["background", "long", "newer", "rerendered"])
def test_a_flood_is_not_retried_when_the_reply_is_stale_or_not_interactive(
    monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    Sleeps(monkeypatch)
    versions = {(7, 5): 1}
    middleware = _middleware(versions)
    edit = EditMessageText(chat_id=7, message_id=5, text="x")
    api = Api(6 if case == "long" else 2)
    context = None if case == "background" else rl.Interactive(7, 100)
    if case == "newer":
        rl.note_local_update(7, 101)
    if case == "rerendered":
        real = rl.asyncio.sleep

        async def rerender(seconds: float, *args: Any) -> None:
            versions[(7, 5)] = 2  # a newer render of the same screen while waiting
            await real(0)

        monkeypatch.setattr(rl.asyncio, "sleep", rerender)
    with pytest.raises(TelegramRetryAfter):
        run(_call(middleware, api, edit, context))
    assert api.calls == 1


def test_the_update_middleware_marks_only_the_handler_as_interactive() -> None:
    seen: list[rl.Interactive | None] = []

    class Chat:
        id = 7

    class Update:
        update_id = 55

    async def handler(event: Any, data: Any) -> None:
        seen.append(rl.current_update.get())

    middleware = rl.InteractiveUpdates()
    run(middleware(handler, Update(), {"event_chat": Chat()}))
    assert seen == [rl.Interactive(7, 55)] and rl.current_update.get() is None
