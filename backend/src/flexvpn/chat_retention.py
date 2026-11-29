"""P5 Part 3 chat hygiene: which Telegram messages may leave a private chat, and when.

Delivery and retention are separate. A mandatory notice is always delivered; only its *chat
copy* may be removed later, and only when its outcome stays visible elsewhere (Services,
orders, tickets). Everything not classified here is kept: receipts and uploaded evidence,
payment results, money movements, refunds, support, security notices, usage/time warnings,
expiry, failures and every Admin action-required notice.

Only message IDs and a category are stored, never content. Deletion runs in the bot process
(it owns the token): claimed rows are committed as `deleting` before any Telegram call, no
database transaction is held across the network, deletes are idempotent, and a claim that
outlives a crash is simply retried. Telegram only deletes messages younger than 48 hours;
older ones are disarmed (keyboard removed) or left, and recorded as such — never reported as
deleted. Telegram offers no way to enumerate or wipe a chat's history, so nothing untracked
(including everything sent before this feature) is touched.
"""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Protocol
from uuid import UUID

from sqlalchemy import DateTime, and_, case, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn.models import BotMessage

logger = logging.getLogger(__name__)


class Retention(StrEnum):
    KEEP = "keep"  # protected: never tracked, never deleted
    SHORT = "short"  # routine acknowledgement of something the customer just did
    STATUS = "status"  # outcome that remains visible in Services/orders
    REJECTION = "rejection"  # #50A: payment rejection; reason stays in history and the page
    REPLACED = "replaced"  # a navigation screen: removed when a newer screen appears
    NOW = "now"  # a processed transient input


# Notification template (or Admin event) → retention. Anything absent is KEEP.
NOTICE_RETENTION: dict[str, Retention] = {
    "service_deleted": Retention.SHORT,
    "test_ready": Retention.STATUS,
    "service_ready": Retention.STATUS,
    "service_activated": Retention.STATUS,
    "link_rotated": Retention.STATUS,
    # #50A (owner D-09): the notice stays mandatory; only its chat copy goes, one hour after
    # successful delivery. Reason and support stay in the order history and payment page.
    "payment_rejected": Retention.REJECTION,
    # Admin "resolved/recovered" follow-ups; the original problem notices are kept.
    "sms.device_recovered": Retention.STATUS,
    "provider.fulfillment_resolved": Retention.STATUS,
    "provider.presale_resolved": Retention.STATUS,
}
# Bot-sent message categories.
SCREEN = "screen"
INPUT = "input"
INPUT_ERROR = "input_error"
QR = "qr"
ADMIN_TRANSIENT = "admin_transient"
CATEGORY_RETENTION: dict[str, Retention] = {
    SCREEN: Retention.REPLACED,
    INPUT: Retention.NOW,
    INPUT_ERROR: Retention.SHORT,
    QR: Retention.SHORT,
    ADMIN_TRANSIENT: Retention.SHORT,
}
# Pending rows of these categories go as soon as a newer screen is shown in the chat.
REPLACED_BY_SCREEN = (SCREEN, INPUT_ERROR, ADMIN_TRANSIENT)

# Telegram: "A message can only be deleted if it was sent less than 48 hours ago." Keep a margin
# for clock skew and queueing; past it only the keyboard is removed.
DELETE_WINDOW = timedelta(hours=47, minutes=30)
CLAIM = timedelta(seconds=60)
BATCH = 100  # deleteMessages accepts 1-100 identifiers
MAX_ATTEMPTS = 5
KEEP_HISTORY = timedelta(days=7)
TERMINAL = ("deleted", "disarmed", "expired", "failed")


@dataclass(frozen=True)
class Policy:
    """Defaults equal `Settings` (owner decision 2026-11-02: STATUS 3 h, rejection 1 h).

    A configured value always wins; rows already tracked keep the `delete_after` they were
    given, so a changed setting applies only to messages delivered afterwards.
    """

    short_seconds: int = 600
    status_seconds: int = 10_800
    rejection_seconds: int = 3_600

    @classmethod
    def from_settings(cls, settings: Any) -> Policy:
        return cls(
            settings.chat_short_retention_seconds,
            settings.chat_status_retention_seconds,
            settings.chat_rejection_retention_seconds,
        )

    def delay(self, retention: Retention) -> timedelta | None:
        """Time before deletion; None = keep (KEEP) or until replaced (REPLACED)."""
        if retention is Retention.SHORT:
            return timedelta(seconds=self.short_seconds)
        if retention is Retention.STATUS:
            return timedelta(seconds=self.status_seconds)
        if retention is Retention.REJECTION:
            return timedelta(seconds=self.rejection_seconds)
        if retention is Retention.NOW:
            return timedelta(0)
        return None


class RetentionPolicy(Protocol):
    def delay(self, retention: Retention) -> timedelta | None: ...


# Panel field -> environment setting (stage 5E, spec §6.3).
SETTING_FIELDS = {
    "short_seconds": "chat_short_retention_seconds",
    "status_seconds": "chat_status_retention_seconds",
    "rejection_seconds": "chat_rejection_retention_seconds",
}


def effective_policy(session: Session, settings: Any) -> tuple[Policy, dict[str, str]]:
    """The retention in force and where each value comes from (spec §6.3).

    Precedence per value: an explicitly set environment variable, then the latest published
    panel configuration, then the default. Changes apply only to messages delivered afterwards.
    """
    from flexvpn.customer_controls import latest_configuration

    row = latest_configuration(session, "chat_retention")
    panel = row.settings if row else {}
    default = Policy()
    explicit: set[str] = set(getattr(settings, "model_fields_set", set()))
    values: dict[str, int] = {}
    sources: dict[str, str] = {}
    for name, setting in SETTING_FIELDS.items():
        if setting in explicit:
            values[name], sources[name] = int(getattr(settings, setting)), "environment"
        elif name in panel:
            values[name], sources[name] = int(str(panel[name])), "panel"
        else:
            values[name], sources[name] = int(getattr(default, name)), "default"
    return Policy(**values), sources


class LivePolicy:
    """The bot process's retention, refreshed from the database without a restart (5E).

    `delay` never does I/O: it reads the last refreshed policy. Until the first refresh it uses
    the environment and the defaults, as before.
    """

    def __init__(self, engine: Engine, settings: Any, *, interval: float = 60.0) -> None:
        self.engine, self.settings, self.interval = engine, settings, interval
        self.current = Policy.from_settings(settings)

    def delay(self, retention: Retention) -> timedelta | None:
        return self.current.delay(retention)

    def refresh(self) -> Policy:
        with Session(self.engine) as session:
            self.current = effective_policy(session, self.settings)[0]
        return self.current

    async def run_forever(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self.refresh)
            except Exception:  # noqa: BLE001 - keep the last known policy
                logger.warning("Chat retention policy refresh failed", exc_info=True)
            await asyncio.sleep(self.interval)


def notice_retention(key: str | None) -> Retention:
    return NOTICE_RETENTION.get(key or "", Retention.KEEP)


def _now(session: Session) -> datetime:
    value = session.scalar(select(func.clock_timestamp()))
    assert isinstance(value, datetime)
    return value


def _clock() -> Any:
    """The database clock evaluated inside the statement that uses it (no extra round trip);
    for bookkeeping that only needs "now", not one value shared by several statements."""
    return func.clock_timestamp(type_=DateTime(timezone=True))


def track(
    session: Session,
    *,
    bot_id: int,
    chat_id: int,
    message_id: int,
    category: str,
    delay: timedelta | None,
    outgoing: bool = True,
    delivery_id: UUID | None = None,
    sent_at: datetime | None = None,
) -> None:
    """Record a removable message in the caller's transaction (idempotent per message).

    `delay` counts from now; `sent_at` (default now) is when Telegram accepted the message,
    which bounds the 48-hour delete limit — an edited message keeps its original time.
    """
    at = _clock()
    session.execute(
        insert(BotMessage)
        .values(
            bot_id=bot_id,
            chat_id=chat_id,
            message_id=message_id,
            category=category,
            outgoing=outgoing,
            sent_at=sent_at if sent_at is not None else at,
            delete_after=None if delay is None else at + delay,
            notification_delivery_id=delivery_id,
        )
        .on_conflict_do_nothing(constraint="uq_bot_message")
    )


def _due_now(session: Session, bot_id: int, chat_id: int, message_id: int, at: Any) -> None:
    """Mark one screen due now, whether or not it was tracked before (pending rows only)."""
    session.execute(
        insert(BotMessage)
        .values(
            bot_id=bot_id,
            chat_id=chat_id,
            message_id=message_id,
            category=SCREEN,
            sent_at=at,
            delete_after=at,
        )
        .on_conflict_do_update(
            constraint="uq_bot_message",
            set_={"delete_after": at},
            where=BotMessage.status == "pending",
        )
    )


def screen_shown(
    engine: Engine, bot_id: int, chat_id: int, message_id: int, retire: tuple[int, ...] = ()
) -> None:
    """A new screen is the chat's current one: earlier screens and transient errors go now.

    This bookkeeping runs in background threads, so its commits can arrive in any order.
    Telegram message IDs only grow within a chat; they — not commit order — decide which
    screen is current, so a late registration of an older screen never removes a newer one.
    """
    with Session(engine) as session, session.begin():
        # Serialize registrations per chat so the "newer screen?" check and the updates agree.
        session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(f"chat:{bot_id}:{chat_id}", 0)))
        )
        at = _clock()
        superseded = session.scalar(
            select(BotMessage.id)
            .where(
                BotMessage.bot_id == bot_id,
                BotMessage.chat_id == chat_id,
                BotMessage.category == SCREEN,
                BotMessage.message_id > message_id,
            )
            .limit(1)
        )
        session.execute(
            update(BotMessage)
            .where(
                BotMessage.bot_id == bot_id,
                BotMessage.chat_id == chat_id,
                BotMessage.status == "pending",
                BotMessage.category.in_(REPLACED_BY_SCREEN),
                BotMessage.message_id < message_id,
            )
            .values(delete_after=at)
        )
        for old in retire:
            if old < message_id:
                _due_now(session, bot_id, chat_id, old, at)
        if superseded is not None:
            # A newer screen is already registered: this one was replaced before it got here.
            _due_now(session, bot_id, chat_id, message_id, at)
            return
        track(
            session,
            bot_id=bot_id,
            chat_id=chat_id,
            message_id=message_id,
            category=SCREEN,
            delay=None,
        )


def retire(engine: Engine, bot_id: int, chat_id: int, message_id: int) -> None:
    """A screen this process just replaced: due now, whether or not it was tracked before."""
    with Session(engine) as session, session.begin():
        _due_now(session, bot_id, chat_id, message_id, _clock())


def schedule(
    engine: Engine,
    bot_id: int,
    chat_id: int,
    message_id: int,
    category: str,
    delay: timedelta | None,
    *,
    outgoing: bool = True,
) -> None:
    with Session(engine) as session, session.begin():
        track(
            session,
            bot_id=bot_id,
            chat_id=chat_id,
            message_id=message_id,
            category=category,
            delay=delay,
            outgoing=outgoing,
        )


@dataclass(frozen=True)
class Due:
    id: UUID
    chat_id: int
    message_id: int
    sent_at: datetime
    outgoing: bool


def claim_due(engine: Engine, bot_id: int, limit: int = 500) -> tuple[datetime, list[Due]]:
    """Commit `deleting` claims (skip-locked, fair by due time) before any Telegram call."""
    with Session(engine) as session, session.begin():
        at = _now(session)
        # A claim that outlived a crash returns to the queue; the delete is idempotent.
        session.execute(
            update(BotMessage)
            .where(
                BotMessage.bot_id == bot_id,
                BotMessage.status == "deleting",
                BotMessage.claim_until <= at,
            )
            .values(status="pending", claim_until=None)
        )
        ids = list(
            session.scalars(
                select(BotMessage.id)
                .where(
                    BotMessage.bot_id == bot_id,
                    BotMessage.status == "pending",
                    BotMessage.delete_after <= at,
                    BotMessage.next_attempt_at <= at,
                )
                .order_by(BotMessage.delete_after, BotMessage.id)
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
        )
        if not ids:
            return at, []
        rows = session.execute(
            update(BotMessage)
            .where(BotMessage.id.in_(ids))
            .values(
                status="deleting",
                claim_until=at + CLAIM,
                attempt_count=BotMessage.attempt_count + 1,
            )
            .returning(
                BotMessage.id,
                BotMessage.chat_id,
                BotMessage.message_id,
                BotMessage.sent_at,
                BotMessage.outgoing,
            )
        ).all()
        return at, [Due(*row) for row in rows]


def finish(
    engine: Engine,
    outcomes: dict[UUID, tuple[str, str | None]],
    *,
    retry_after: float | None = None,
) -> None:
    """Record outcomes; 'retry' returns a claim with backoff (failed after MAX_ATTEMPTS)."""
    if not outcomes:
        return
    with Session(engine) as session, session.begin():
        at = _now(session)
        for row_id, (status, code) in outcomes.items():
            row = session.get(BotMessage, row_id, with_for_update=True)
            if row is None or row.status != "deleting":
                continue  # another claim already settled it
            row.claim_until = None
            row.error_code = code
            if status == "retry":
                if row.attempt_count >= MAX_ATTEMPTS:
                    row.status, row.completed_at = "failed", at
                    row.error_code = code or "telegram.retry_exhausted"
                    continue
                delay = retry_after or min(1800, 30 * 2 ** (row.attempt_count - 1))
                row.status = "pending"
                row.next_attempt_at = at + timedelta(seconds=delay)
            else:
                row.status, row.completed_at = status, at


def prune(engine: Engine) -> int:
    """Bounded state: settled rows are kept a week for diagnostics, then removed."""
    with Session(engine) as session, session.begin():
        result = session.execute(
            delete(BotMessage).where(
                BotMessage.status.in_(TERMINAL),
                BotMessage.completed_at < _now(session) - KEEP_HISTORY,
            )
        )
        return int(getattr(result, "rowcount", 0) or 0)


def diagnostics(session: Session) -> dict[str, object]:
    """Admin-only counts by category and status; no chat IDs, message IDs or contents."""
    at = _now(session)
    rows = session.execute(
        select(
            BotMessage.category,
            BotMessage.status,
            func.count(),
            func.sum(
                case(
                    (
                        and_(
                            BotMessage.status == "pending",
                            or_(BotMessage.delete_after <= at),
                        ),
                        1,
                    ),
                    else_=0,
                )
            ),
        ).group_by(BotMessage.category, BotMessage.status)
    ).all()
    categories: dict[str, dict[str, int]] = defaultdict(dict)
    overdue = 0
    for category, status, count, due in rows:
        categories[category][status] = int(count)
        overdue += int(due or 0)
    errors: dict[str, int] = {
        str(code): int(count)
        for code, count in session.execute(
            select(BotMessage.error_code, func.count())
            .where(BotMessage.status == "failed", BotMessage.error_code.is_not(None))
            .group_by(BotMessage.error_code)
        ).all()
    }
    return {
        "categories": {key: dict(value) for key, value in sorted(categories.items())},
        "due_now": overdue,
        "failures": errors,
    }


# ------------------------------------------------------------------ Telegram executor


class Cleaner:
    """Deletes due tracked messages for one bot; one instance runs in the bot process."""

    def __init__(
        self,
        engine: Engine,
        bot: Any,
        *,
        policy: RetentionPolicy | None = None,
        idle: float = 15.0,
        coalesce: float = 0.25,
        limits: Any = None,
        notify: Any = None,
    ) -> None:
        self.engine, self.bot = engine, bot
        self.bot_id = int(bot.id)
        self.policy = policy or Policy()
        self.idle = idle
        # Every shown screen wakes the cleaner; a short pause after a wakeup lets the screens
        # of the same moment share one claim round instead of one round (and connection) each.
        self.coalesce = coalesce
        # Shared Telegram flood wait (telegram_bot.rate_limits): cleanup is background work and
        # waits while any process of this bot is rate-limited.
        self.limits = limits
        # Multi-process bot (Issue #102): hooks run in worker processes and the executor in the
        # supervisor; `notify` carries the wakeup there.
        self.notify = notify
        self.wake = asyncio.Event()
        self._background: set[asyncio.Task[None]] = set()

    # Hooks used by the UI layer; each is fire-and-forget and never delays a visible reply.

    def _spawn(self, function: Any, *args: Any, wake: bool = False) -> None:
        async def run() -> None:
            try:
                await asyncio.to_thread(function, self.engine, self.bot_id, *args)
                if wake:
                    self.wake.set()
                    if self.notify is not None:
                        await self.notify()
            except Exception:  # noqa: BLE001 - cleanup bookkeeping never fails a reply
                logger.warning("Chat cleanup bookkeeping failed", exc_info=True)

        task = asyncio.create_task(run())
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    def shown(self, chat_id: int, message_id: int, retire: tuple[int, ...] = ()) -> None:
        self._spawn(screen_shown, chat_id, message_id, retire, wake=True)

    def retire(self, chat_id: int, message_id: int) -> None:
        self._spawn(retire, chat_id, message_id, wake=True)

    def later(self, chat_id: int, message_id: int, category: str) -> None:
        retention = CATEGORY_RETENTION.get(category, Retention.KEEP)
        if retention is Retention.KEEP:
            return
        delay = self.policy.delay(retention)
        self._spawn(
            schedule,
            chat_id,
            message_id,
            category,
            delay,
            wake=delay is not None and delay <= timedelta(0),
        )

    def discard_input(self, chat_id: int, message_id: int) -> None:
        self._spawn(
            lambda engine, bot_id, chat, message: schedule(
                engine, bot_id, chat, message, INPUT, timedelta(0), outgoing=False
            ),
            chat_id,
            message_id,
            wake=True,
        )

    async def settle(self) -> None:
        while pending := [task for task in self._background if not task.done()]:
            await asyncio.gather(*pending, return_exceptions=True)

    # The executor.

    async def _disarm(self, chat_id: int, message_id: int) -> str:
        from aiogram.exceptions import TelegramBadRequest

        try:
            await self.bot.edit_message_reply_markup(chat_id=chat_id, message_id=message_id)
        except TelegramBadRequest:
            return "expired"  # no keyboard, or already gone: nothing live remains
        return "disarmed"

    async def _one(self, item: Due, old: bool) -> tuple[str, str | None]:
        from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError

        if old:
            # Past the deletion window: only an outgoing keyboard can still be removed.
            status = (
                await self._disarm(item.chat_id, item.message_id) if item.outgoing else "expired"
            )
            return status, "telegram.too_old"
        try:
            await self.bot.delete_message(item.chat_id, item.message_id)
            return "deleted", None
        except TelegramForbiddenError:
            return "failed", "telegram.forbidden"
        except TelegramBadRequest as error:
            text = str(error).casefold()
            if "not found" in text:
                return "deleted", "telegram.already_gone"
            if item.outgoing:
                return await self._disarm(item.chat_id, item.message_id), "telegram.not_deletable"
            return "failed", "telegram.not_deletable"

    async def _chat(self, chat_id: int, items: list[Due], at: datetime) -> dict[UUID, Any]:
        from aiogram.exceptions import TelegramBadRequest

        outcomes: dict[UUID, tuple[str, str | None]] = {}
        fresh = [item for item in items if at - item.sent_at < DELETE_WINDOW]
        for item in items:
            if item not in fresh:
                outcomes[item.id] = await self._one(item, old=True)
        for start in range(0, len(fresh), BATCH):
            chunk = fresh[start : start + BATCH]
            try:
                # Telegram skips identifiers it cannot find; success covers them all.
                await self.bot.delete_messages(chat_id, [item.message_id for item in chunk])
                outcomes.update({item.id: ("deleted", None) for item in chunk})
            except TelegramBadRequest:
                # One undeletable message fails the batch: classify each individually.
                for item in chunk:
                    outcomes[item.id] = await self._one(item, old=False)
        return outcomes

    async def run_once(self) -> int:
        from aiogram.exceptions import (
            TelegramForbiddenError,
            TelegramNetworkError,
            TelegramRetryAfter,
            TelegramServerError,
        )

        if self.limits is not None and await self.limits.global_pause() > 0:
            return 0  # claims stay pending; the next round runs after the wait
        at, due = await asyncio.to_thread(claim_due, self.engine, self.bot_id)
        chats: dict[int, list[Due]] = defaultdict(list)
        for item in due:
            chats[item.chat_id].append(item)
        settled = 0
        pending = list(chats.items())
        while pending:
            chat_id, items = pending.pop(0)
            try:
                outcomes = await self._chat(chat_id, items, at)
            except TelegramRetryAfter as error:
                # Flood control: return this chat's and every later chat's claims unchanged.
                left = items + [item for _, rest in pending for item in rest]
                await asyncio.to_thread(
                    finish,
                    self.engine,
                    {item.id: ("retry", "telegram.flood") for item in left},
                    retry_after=float(error.retry_after),
                )
                return settled
            except TelegramForbiddenError:
                outcomes = {item.id: ("failed", "telegram.forbidden") for item in items}
            except (TelegramNetworkError, TelegramServerError, TimeoutError, OSError):
                outcomes = {item.id: ("retry", "telegram.transient") for item in items}
            await asyncio.to_thread(finish, self.engine, outcomes)
            settled += sum(1 for status, _ in outcomes.values() if status != "retry")
        return settled

    async def run_forever(self) -> None:
        from flexvpn.pg_wakeup import wait

        last_prune: float = 0.0
        loop = asyncio.get_running_loop()
        while True:
            self.wake.clear()
            try:
                await self.run_once()
                if loop.time() - last_prune > 3600:
                    last_prune = loop.time()
                    await asyncio.to_thread(prune, self.engine)
            except Exception:  # noqa: BLE001 - never stop the bot over cosmetic cleanup
                logger.warning("Chat cleanup round failed", exc_info=True)
                await asyncio.sleep(30)
                continue
            await wait(self.wake, self.idle)
            if self.wake.is_set() and self.coalesce > 0:
                await asyncio.sleep(self.coalesce)
