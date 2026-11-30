"""Presentation mode: Rich Messages wherever Telegram accepts them, classic HTML otherwise.

There is no customer choice. A customer whose stored preference says classic (an earlier
release's «بازگشت به حالت کلاسیک», a rejected first-login preview or /classic) has a known
incompatibility and stays classic. A Rich request Telegram rejects is not retried for that chat
for an hour; an unknown method disables Rich for the whole process. The bot process is the only
writer, so a bounded in-process cache (with a TTL as a safety net) keeps the lookup off the hot
path.
"""

import asyncio
import time
from collections import OrderedDict
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn.models import TelegramPresentationPreference

CACHE_SECONDS = 300.0
REJECTION_SECONDS = 3600.0


def known_classic(engine: Engine, user_id: UUID) -> bool:
    with Session(engine) as session:
        return (
            session.scalar(
                select(TelegramPresentationPreference.rich_messages).where(
                    TelegramPresentationPreference.user_id == user_id
                )
            )
            is False
        )


class Modes:
    def __init__(self, capacity: int = 20_000) -> None:
        self._capacity = capacity
        self._cache: OrderedDict[int, tuple[bool, float]] = OrderedDict()
        self._rejected: OrderedDict[int, float] = OrderedDict()
        self._disabled_until = 0.0

    def _remember(self, telegram_id: int, rich: bool) -> None:
        self._cache[telegram_id] = (rich, time.monotonic())
        self._cache.move_to_end(telegram_id)
        while len(self._cache) > self._capacity:
            self._cache.popitem(last=False)

    def blocked(self, telegram_id: int) -> bool:
        now = time.monotonic()
        if now < self._disabled_until:
            return True
        until = self._rejected.get(telegram_id)
        return until is not None and now < until

    async def rich(self, engine: Engine, user_id: object, telegram_id: int) -> bool:
        if not isinstance(user_id, UUID) or self.blocked(telegram_id):
            return False
        cached = self._cache.get(telegram_id)
        if cached is not None and time.monotonic() - cached[1] < CACHE_SECONDS:
            return cached[0]
        value = not await asyncio.to_thread(known_classic, engine, user_id)
        self._remember(telegram_id, value)
        return value

    def reject(self, telegram_id: int | None, *, everywhere: bool = False) -> None:
        until = time.monotonic() + REJECTION_SECONDS
        if everywhere:
            self._disabled_until = until
        if telegram_id is not None:
            self._rejected[telegram_id] = until
            self._rejected.move_to_end(telegram_id)
            while len(self._rejected) > self._capacity:
                self._rejected.popitem(last=False)

    def clear(self) -> None:
        self._cache.clear()
        self._rejected.clear()
        self._disabled_until = 0.0


modes = Modes()
