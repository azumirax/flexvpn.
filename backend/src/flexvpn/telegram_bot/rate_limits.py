"""Telegram rate limits shared by every process that uses the bot token (Issue #102).

Bot API guidance (https://core.telegram.org/bots/faq#my-bot-is-hitting-limits-how-do-i-avoid-this):
avoid more than about one message per second in one chat, more than 20 messages per minute in
one group, and more than about 30 messages per second in bulk. Here:

- per chat, only methods that post a message (`send*`, `copy*`, `forward*`; never a chat
  action) share a token bucket: a private chat refills one message per second with a burst of
  three (a reply and a notice of the same moment are not delayed), a group, supergroup or
  channel one message every three seconds without a burst (20 per minute). Edits, deletions,
  callback answers and reads are not limited: the guidance names none for them;
- the bulk ceiling stays where it is enforced today, in the single delivery process
  (`telegram_delivery.BULK_PER_SECOND`); it is not applied to interactive replies;
- a 429 (`retry_after`) seen by any process pauses that chat for every process, and pauses the
  background senders (outbox delivery, chat cleanup) of every process through the shared
  `FloodGate`. Interactive replies wait only for their own chat.

An interactive reply that receives a 429 repeats the same Bot API request once, and only when
`retry_after` is at most `INTERACTIVE_RETRY_SECONDS`, the screen it edits was not re-rendered
meanwhile and no newer update of that chat has arrived. Only the request is repeated: the
handler, and any order, payment or wallet operation it already performed, never runs again.

State lives in Redis (the same instance as the conversation store) and uses Redis' own clock,
so processes agree without synchronised clocks. When Redis is unavailable each process falls
back to the same limits in memory and logs it once; nothing waits on Redis to recover, and a
Redis that stops answering counts as unavailable after `REDIS_SECONDS`.
"""

from __future__ import annotations

import asyncio
import contextvars
import logging
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aiogram import BaseMiddleware
from aiogram.client.session.middlewares.base import (
    BaseRequestMiddleware,
    NextRequestMiddlewareType,
)
from aiogram.exceptions import TelegramRetryAfter

if TYPE_CHECKING:
    from aiogram import Bot
    from aiogram.methods.base import TelegramMethod, TelegramType

logger = logging.getLogger(__name__)

INTERACTIVE_RETRY_SECONDS = 5.0
REDIS_SECONDS = 2.0
PRIVATE_RATE, PRIVATE_BURST = 1.0, 3  # messages per second, bucket size
GROUP_RATE, GROUP_BURST = 20 / 60, 1  # 20 per minute
PREFIX = "flexvpn:tg"
_IDLE_MS = 120_000  # an untouched bucket expires (it is full again by then)

# One token per message; the bucket may go negative, which reserves the next slots in order
# (no thundering herd), and the reply is how long this caller waits for its slot.
_TAKE = """
local now = redis.call('TIME')
local ms = tonumber(now[1]) * 1000 + math.floor(tonumber(now[2]) / 1000)
local rate, cap = tonumber(ARGV[1]) / 1000, tonumber(ARGV[2])
local state = redis.call('HMGET', KEYS[1], 't', 'v')
local t, v = tonumber(state[1]) or ms, tonumber(state[2]) or cap
v = math.min(cap, v + (ms - t) * rate) - 1
redis.call('HSET', KEYS[1], 't', ms, 'v', v)
redis.call('PEXPIRE', KEYS[1], tonumber(ARGV[3]))
if v >= 0 then return 0 end
return math.ceil(-v / rate)
"""
# Keeps the later of the stored and the new end of a flood wait; returns the remaining ms.
_FLOOD = """
local now = redis.call('TIME')
local ms = tonumber(now[1]) * 1000 + math.floor(tonumber(now[2]) / 1000)
local untils = {}
for i, key in ipairs(KEYS) do
  local stored = tonumber(redis.call('GET', key) or '0')
  local target = ms + tonumber(ARGV[1])
  if target > stored then
    redis.call('SET', key, target, 'PX', tonumber(ARGV[1]) + 1000)
    stored = target
  end
  untils[i] = stored - ms
end
return untils[1]
"""
_REMAINING = """
local now = redis.call('TIME')
local ms = tonumber(now[1]) * 1000 + math.floor(tonumber(now[2]) / 1000)
local stored = tonumber(redis.call('GET', KEYS[1]) or '0')
if stored > ms then return stored - ms end
return 0
"""


def posts_message(method: object) -> bool:
    name = type(method).__name__
    if name == "SendChatAction":
        return False
    return name.startswith(("Send", "Copy", "Forward"))


def _limits(chat_id: object) -> tuple[float, int]:
    if isinstance(chat_id, int) and chat_id > 0:
        return PRIVATE_RATE, PRIVATE_BURST
    return GROUP_RATE, GROUP_BURST  # groups, supergroups, channels and @usernames


class _Bucket:
    __slots__ = ("t", "v")

    def __init__(self, t: float, v: float) -> None:
        self.t, self.v = t, v


class _LocalLimits:
    """The same rules in memory: the fallback when Redis is unavailable."""

    def __init__(self, capacity: int = 20_000) -> None:
        self._buckets: OrderedDict[str, _Bucket] = OrderedDict()
        self._floods: dict[str, float] = {}
        self._capacity = capacity

    def take(self, key: str, rate: float, cap: int) -> float:
        now = time.monotonic()
        bucket = self._buckets.pop(key, None) or _Bucket(now, cap)
        bucket.v = min(cap, bucket.v + (now - bucket.t) * rate) - 1
        bucket.t = now
        self._buckets[key] = bucket
        while len(self._buckets) > self._capacity:
            self._buckets.popitem(last=False)
        return 0.0 if bucket.v >= 0 else -bucket.v / rate

    def flood(self, keys: list[str], seconds: float) -> None:
        until = time.monotonic() + seconds
        for key in keys:
            self._floods[key] = max(self._floods.get(key, 0.0), until)
        if len(self._floods) > self._capacity:
            now = time.monotonic()
            self._floods = {k: v for k, v in self._floods.items() if v > now}

    def remaining(self, key: str) -> float:
        return max(0.0, self._floods.get(key, 0.0) - time.monotonic())


class SharedLimits:
    """Per-chat buckets and flood waits for every process of this bot token."""

    def __init__(self, redis: Any | None, bot_id: int) -> None:
        self.redis = redis
        self.bot_id = bot_id
        self.local = _LocalLimits()
        self._warned = False
        self._take = self._flood = self._remaining = None
        if redis is not None:
            self._take = redis.register_script(_TAKE)
            self._flood = redis.register_script(_FLOOD)
            self._remaining = redis.register_script(_REMAINING)

    def _key(self, *parts: object) -> str:
        return ":".join((PREFIX, str(self.bot_id), *map(str, parts)))

    def _fallback(self) -> None:
        if not self._warned:
            self._warned = True
            logger.warning("Shared Telegram limits unavailable; this process limits itself")

    async def _script(self, script: Any, keys: list[str], args: list[Any]) -> Any:
        if script is None:
            return None
        try:
            result = await asyncio.wait_for(script(keys=keys, args=args), REDIS_SECONDS)
        except Exception:  # noqa: BLE001 - Redis down: fall back to in-process limits
            self._fallback()
            return None
        self._warned = False
        return result

    async def wait_for_slot(self, chat_id: object) -> float:
        """Take one message slot for `chat_id`, sleeping until it is due; returns the wait."""
        rate, cap = _limits(chat_id)
        key = self._key("chat", chat_id)
        waited = await self._script(self._take, [key], [rate, cap, _IDLE_MS])
        seconds = float(waited) / 1000 if waited is not None else self.local.take(key, rate, cap)
        if seconds > 0:
            await asyncio.sleep(seconds)
        return seconds

    async def flood(self, chat_id: object, retry_after: float) -> None:
        """A 429 for `chat_id` (or for the whole bot when None)."""
        keys = [self._key("flood", "chat", chat_id)] if chat_id is not None else []
        keys.append(self._key("flood"))
        ms = int(max(0.0, retry_after) * 1000)
        if await self._script(self._flood, keys, [ms]) is None:
            self.local.flood(keys, retry_after)

    async def _left(self, key: str) -> float:
        left = await self._script(self._remaining, [key], [])
        return float(left) / 1000 if left is not None else self.local.remaining(key)

    async def chat_pause(self, chat_id: object) -> float:
        return await self._left(self._key("flood", "chat", chat_id))

    async def global_pause(self) -> float:
        return await self._left(self._key("flood"))

    # Latest update per chat (Issue #102: an interactive retry needs "no newer update"). The
    # multi-process receiver writes it atomically with each queued update (bot_queue).

    def _last_key(self, chat_id: int) -> str:
        return f"flexvpn:bot:{self.bot_id}:last:{chat_id}"

    async def latest_update(self, chat_id: int) -> int | None:
        if self.redis is None:
            return None
        try:
            value = await asyncio.wait_for(self.redis.get(self._last_key(chat_id)), REDIS_SECONDS)
        except Exception:  # noqa: BLE001 - only a retry hint
            self._fallback()
            return None
        return int(value) if value is not None else None


@dataclass(frozen=True)
class Interactive:
    """The update a handler is answering (set for the handler's duration)."""

    chat_id: int
    update_id: int


current_update: contextvars.ContextVar[Interactive | None] = contextvars.ContextVar(
    "flexvpn_interactive_update", default=None
)
_local_latest: OrderedDict[int, int] = OrderedDict()


def note_local_update(chat_id: int, update_id: int) -> None:
    """In-process record of the newest update seen per chat (every process mode)."""
    if _local_latest.get(chat_id, -1) < update_id:
        _local_latest[chat_id] = update_id
        _local_latest.move_to_end(chat_id)
        while len(_local_latest) > 20_000:
            _local_latest.popitem(last=False)


def reset_state() -> None:
    _local_latest.clear()


class TelegramLimits(BaseRequestMiddleware):
    """Bot session middleware applying the shared limits to every request of this bot."""

    def __init__(self, limits: SharedLimits, *, screen_version: Any = None) -> None:
        self.limits = limits
        # (chat_id, message_id) -> render count of that screen (telegram_bot.ui)
        self.screen_version = screen_version

    async def _newer_update(self, context: Interactive) -> bool:
        if _local_latest.get(context.chat_id, -1) > context.update_id:
            return True
        latest = await self.limits.latest_update(context.chat_id)
        return latest is not None and latest > context.update_id

    def _version(self, method: object) -> object:
        chat, message = getattr(method, "chat_id", None), getattr(method, "message_id", None)
        if self.screen_version is None or chat is None or message is None:
            return None
        return self.screen_version(chat, message)

    async def __call__(
        self,
        make_request: NextRequestMiddlewareType[TelegramType],
        bot: Bot,
        method: TelegramMethod[TelegramType],
    ) -> Any:
        chat_id = getattr(method, "chat_id", None)
        context = current_update.get()
        if chat_id is not None:
            if context is not None:
                # An interactive reply waits only for its own chat's flood wait (bounded).
                pause = await self.limits.chat_pause(chat_id)
                if 0 < pause <= INTERACTIVE_RETRY_SECONDS:
                    await asyncio.sleep(pause)
            if posts_message(method):
                await self.limits.wait_for_slot(chat_id)
        try:
            return await make_request(bot, method)
        except TelegramRetryAfter as error:
            await self.limits.flood(chat_id, float(error.retry_after))
            if context is None or error.retry_after > INTERACTIVE_RETRY_SECONDS:
                raise
            version = self._version(method)
            if await self._newer_update(context):
                raise
            await asyncio.sleep(error.retry_after)
            if version != self._version(method) or await self._newer_update(context):
                raise  # the screen moved on meanwhile: a late copy would be wrong
            logger.info("Interactive reply repeated once after a %ss flood wait", error.retry_after)
            return await make_request(bot, method)


class InteractiveUpdates(BaseMiddleware):
    """Dispatcher `update` outer middleware: marks the handler's requests as interactive."""

    def __init__(self, limits: SharedLimits | None = None) -> None:
        self.limits = limits

    async def __call__(self, handler: Any, event: Any, data: dict[str, Any]) -> Any:
        chat = data.get("event_chat")
        update_id = getattr(event, "update_id", None)
        if chat is None or not isinstance(update_id, int):
            return await handler(event, data)
        note_local_update(chat.id, update_id)
        token = current_update.set(Interactive(chat.id, update_id))
        try:
            return await handler(event, data)
        finally:
            current_update.reset(token)


def install(bot: Bot, limits: SharedLimits, *, screen_version: Any = None) -> TelegramLimits:
    middleware = TelegramLimits(limits, screen_version=screen_version)
    bot.session.middleware(middleware)
    return middleware
