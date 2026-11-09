"""Per-customer presentation mode: classic HTML unless the customer is in Rich mode.

Existing customers keep their stored choice (no row: classic). Stage 5.5 (#86): when the
operator's rollout switch is on, a genuinely new customer starts in Rich mode with a one-time
first-login preview; the claim, its message ids and the customer's decision are durable.

The bot process is the only writer, so a bounded in-process cache (with a TTL as a safety
net) keeps the preference off the hot path. A Rich request Telegram rejects is not retried
for that chat for a while; an unknown method disables Rich for the whole process.
"""

import asyncio
import time
from collections import OrderedDict
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn.models import TelegramPresentationPreference

CACHE_SECONDS = 300.0
REJECTION_SECONDS = 3600.0


def read_rich(engine: Engine, user_id: UUID) -> bool:
    with Session(engine) as session:
        return bool(
            session.scalar(
                select(TelegramPresentationPreference.rich_messages).where(
                    TelegramPresentationPreference.user_id == user_id
                )
            )
        )


def write_rich(engine: Engine, user_id: UUID, rich: bool) -> None:
    with Session(engine) as session, session.begin():
        statement = insert(TelegramPresentationPreference).values(
            user_id=user_id, rich_messages=rich
        )
        session.execute(
            statement.on_conflict_do_update(
                index_elements=[TelegramPresentationPreference.user_id],
                set_={"rich_messages": statement.excluded.rich_messages},
            )
        )


@dataclass(frozen=True)
class PreviewMessages:
    chat_id: int
    message_ids: tuple[int, ...]


def claim_preview(engine: Engine, user_id: UUID) -> bool:
    """Start Rich mode and claim the one-time preview, only when the customer has no stored
    preference at all. Atomic and durable: a repeated /start, a second worker or a restart
    never claims it twice, and an existing customer's choice is never overwritten."""
    with Session(engine) as session, session.begin():
        claimed = session.execute(
            insert(TelegramPresentationPreference)
            .values(user_id=user_id, rich_messages=True, rich_preview_sent_at=func.now())
            .on_conflict_do_nothing(index_elements=[TelegramPresentationPreference.user_id])
            .returning(TelegramPresentationPreference.user_id)
        ).first()
        return claimed is not None


def record_preview(
    engine: Engine, user_id: UUID, chat_id: int, preview_id: int, question_id: int
) -> None:
    """Keep both preview messages so they can be removed after the customer decides."""
    with Session(engine) as session, session.begin():
        session.execute(
            update(TelegramPresentationPreference)
            .where(
                TelegramPresentationPreference.user_id == user_id,
                TelegramPresentationPreference.rich_preview_choice.is_(None),
            )
            .values(
                rich_preview_chat_id=chat_id,
                rich_preview_message_id=preview_id,
                rich_question_message_id=question_id,
            )
        )


def decide_preview(engine: Engine, user_id: UUID, choice: str) -> PreviewMessages | None:
    """Store the decision ('confirmed', 'classic' or 'rejected') and the matching mode.

    Returns the preview messages still to clean up, once: they are forgotten in the same
    transaction. Works without a preview too (an old or forwarded keyboard): the explicit
    choice is still applied, so «بازگشت به حالت کلاسیک» always works.
    """
    if choice not in ("confirmed", "classic", "rejected"):
        raise ValueError("Unknown preview choice")
    rich = choice == "confirmed"
    with Session(engine) as session, session.begin():
        session.execute(
            insert(TelegramPresentationPreference)
            .values(user_id=user_id, rich_messages=rich)
            .on_conflict_do_update(
                index_elements=[TelegramPresentationPreference.user_id],
                set_={"rich_messages": rich},
            )
        )
        row = session.scalar(
            select(TelegramPresentationPreference)
            .where(TelegramPresentationPreference.user_id == user_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        assert row is not None
        if row.rich_preview_sent_at is None:
            return None
        row.rich_preview_choice = choice
        row.rich_preview_answered_at = func.now()
        ids = tuple(
            value
            for value in (row.rich_preview_message_id, row.rich_question_message_id)
            if value is not None
        )
        chat_id = row.rich_preview_chat_id
        row.rich_preview_message_id = row.rich_question_message_id = None
        return PreviewMessages(chat_id, ids) if chat_id is not None and ids else None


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
        value = await asyncio.to_thread(read_rich, engine, user_id)
        self._remember(telegram_id, value)
        return value

    def remember(self, telegram_id: int, rich: bool) -> None:
        """Cache a value the caller has just stored durably (a rejection stays in force)."""
        self._remember(telegram_id, rich)

    async def set(self, engine: Engine, user_id: UUID, telegram_id: int, rich: bool) -> None:
        await asyncio.to_thread(write_rich, engine, user_id, rich)
        self._remember(telegram_id, rich)
        self._rejected.pop(telegram_id, None)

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
