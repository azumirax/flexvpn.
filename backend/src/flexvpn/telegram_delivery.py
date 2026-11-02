"""Durable Telegram delivery consumer for notification and broadcast outbox intents.

Claim/ack uses the existing outbox. Transactional notices (service ready, rotation result,
payment review, provider problems) and bulk broadcasts run in separate lanes, so thousands
of queued broadcast intents never hold an urgent notice behind them; bulk sends are paced
below Telegram's per-bot ceiling. A Telegram flood wait pauses both lanes.

Each recipient has one ledger row; a row moves to `sending` in a committed transaction
before the network call and to `sent` only after Telegram returns a message ID. A crash
between those points leaves an expired `sending` row that becomes `uncertain` and is never
resent, so redelivery cannot duplicate a message. No database transaction or lock is held
across a Telegram request.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Protocol
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn.chat_retention import Policy, notice_retention, track
from flexvpn.models import NotificationDelivery, TelegramIdentity
from flexvpn.notifications import (
    DELIVERABLE_EVENTS,
    Button,
    Content,
    Copy,
    Message,
    Receipt,
    StyledButton,
    content,
    recipients,
)
from flexvpn.outbox import Claim, acknowledge, claim_events, settle
from flexvpn.sms_connectivity import NOTICE_EVENT as CONNECTIVITY_NOTICE

if TYPE_CHECKING:
    from aiogram.types import BufferedInputFile, InlineKeyboardMarkup

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 5
SEND_LEASE = timedelta(seconds=90)
EVENT_LEASE = timedelta(minutes=5)
TERMINAL = ("sent", "failed", "skipped", "uncertain")
BULK_EVENTS = ("broadcast.deliver", "broadcast.expand")
# Not messages: after a decision every admin copy of a review notice shows the outcome without
# buttons; after a later receipt every copy shows the new receipt (Stage 3B).
REVIEW_NOTICE_CLOSED = "payment.review_notice_closed"
REVIEW_NOTICE_REFRESH = "payment.review_notice_refresh"
URGENT_EVENTS = (
    *(event for event in DELIVERABLE_EVENTS if event not in BULK_EVENTS),
    REVIEW_NOTICE_CLOSED,
    REVIEW_NOTICE_REFRESH,
    CONNECTIVITY_NOTICE,
)
# Telegram allows about 30 messages/second per bot; bulk keeps headroom for urgent notices.
BULK_PER_SECOND = 20


class DeliveryError(Exception):
    """Classified Telegram failure; `retry_after` is set only for flood control."""

    def __init__(self, code: str, *, retryable: bool, retry_after: float | None = None):
        self.code, self.retryable, self.retry_after = code, retryable, retry_after
        super().__init__(code)


class Sender(Protocol):
    async def send(self, chat_id: int, item: Content) -> int: ...

    async def edit(self, chat_id: int, message_id: int, text: str) -> None: ...


def _bot_id(sender: object) -> int | None:
    """Telegram ID of the sending bot; chat cleanup is only scheduled when it is known."""
    value = getattr(sender, "bot_id", None)
    return value if isinstance(value, int) and value > 0 else None


def classify(error: Exception) -> DeliveryError:
    from aiogram.exceptions import (
        TelegramBadRequest,
        TelegramForbiddenError,
        TelegramNetworkError,
        TelegramNotFound,
        TelegramRetryAfter,
        TelegramServerError,
        TelegramUnauthorizedError,
    )

    if isinstance(error, DeliveryError):
        return error
    if isinstance(error, TelegramRetryAfter):
        return DeliveryError("telegram.flood", retryable=True, retry_after=error.retry_after)
    if isinstance(error, TelegramForbiddenError):
        # Blocked bot, deactivated account or kicked chat: never retried.
        return DeliveryError("telegram.forbidden", retryable=False)
    if isinstance(error, TelegramBadRequest | TelegramNotFound):
        text = str(error).casefold()
        if "message is not modified" in text:
            return DeliveryError("telegram.not_modified", retryable=False)
        if "message to edit not found" in text or "message can't be edited" in text:
            return DeliveryError("telegram.edit_target_missing", retryable=False)
        if "chat not found" in text or "user not found" in text:
            return DeliveryError("telegram.chat_not_found", retryable=False)
        if "too long" in text:
            return DeliveryError("telegram.message_too_long", retryable=False)
        if "message to copy not found" in text or "message to forward not found" in text:
            return DeliveryError("telegram.source_missing", retryable=False)
        if "can't be copied" in text or "can't be forwarded" in text or "protected" in text:
            return DeliveryError("telegram.unsupported_source", retryable=False)
        return DeliveryError("telegram.bad_request", retryable=False)
    if isinstance(error, TelegramUnauthorizedError):
        return DeliveryError("telegram.unauthorized", retryable=True)
    if isinstance(error, TelegramNetworkError | TelegramServerError | TimeoutError | OSError):
        return DeliveryError("telegram.transient", retryable=True)
    return DeliveryError("telegram.unexpected", retryable=True)


def _markup(
    buttons: tuple[tuple[Button | StyledButton, ...], ...],
) -> InlineKeyboardMarkup | None:
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

    if not buttons:
        return None
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                # Notification actions open the related screen: primary unless the notice asks
                # for success/danger (the review decisions).
                InlineKeyboardButton(
                    text=label, callback_data=value, style=style[0] if style else "primary"
                )
                if kind == "callback"
                else InlineKeyboardButton(text=label, url=value)
                for label, value, kind, *style in row
            ]
            for row in buttons
        ]
    )


class AiogramSender:
    def __init__(self, bot: object, files: object = None):
        self.bot = bot
        self.bot_id = getattr(bot, "id", None)
        # Private storage for receipt photos; a receipt is uploaded once per process and then
        # reused by its Telegram file id.
        self.files = files
        self._uploaded: dict[tuple[UUID, str], str] = {}

    def _upload(self, item: Receipt) -> BufferedInputFile:
        from aiogram.types import BufferedInputFile

        if self.files is None:
            raise DeliveryError("receipt.storage_unavailable", retryable=True)
        with self.files.open(item.file_id) as stream:  # type: ignore[attr-defined]
            data = stream.read()
        extension = {"image/jpeg": "jpg", "image/png": "png"}.get(item.content_type, "pdf")
        return BufferedInputFile(data, filename=f"receipt.{extension}")

    def _media(self, item: Receipt, kind: str | None = None) -> tuple[str, str | BufferedInputFile]:
        """('photo' | 'document', the cached Telegram file id or the private bytes)."""
        if kind is None:
            kind = "photo" if item.content_type in ("image/jpeg", "image/png") else "document"
        cached = self._uploaded.get((item.file_id, kind))
        return kind, cached if cached is not None else self._upload(item)

    def _remember(self, item: Receipt, kind: str, message: object) -> None:
        photo = getattr(message, "photo", None)
        document = getattr(message, "document", None)
        file_id = (
            photo[-1].file_id if kind == "photo" and photo else getattr(document, "file_id", None)
        )
        if isinstance(file_id, str):
            self._uploaded[(item.file_id, kind)] = file_id

    async def _send_receipt(self, chat_id: int, item: Receipt) -> int:
        from aiogram import Bot
        from aiogram.exceptions import TelegramBadRequest

        bot = self.bot
        assert isinstance(bot, Bot)
        markup = _markup(item.buttons)
        kind, media = self._media(item)
        if kind == "photo":
            try:
                sent = await bot.send_photo(
                    chat_id,
                    media,
                    caption=item.caption,
                    parse_mode=None,
                    reply_markup=markup,
                    protect_content=True,
                )
            except TelegramBadRequest as error:
                text = str(error).casefold()
                if "photo" not in text and "image" not in text and "dimension" not in text:
                    raise
                # Telegram refused the image as a photo: the same bytes as a protected file.
                kind, media = self._media(item, "document")
            else:
                self._remember(item, kind, sent)
                return sent.message_id
        sent = await bot.send_document(
            chat_id,
            media,
            caption=item.caption,
            parse_mode=None,
            reply_markup=markup,
            protect_content=True,
        )
        self._remember(item, "document", sent)
        return sent.message_id

    async def edit_receipt(self, chat_id: int, message_id: int, item: Receipt) -> None:
        """A later receipt replaces the photo and caption of a sent copy in place."""
        from aiogram import Bot
        from aiogram.types import InputMediaDocument, InputMediaPhoto

        bot = self.bot
        assert isinstance(bot, Bot)
        kind, media = self._media(item)
        wrapped: InputMediaPhoto | InputMediaDocument = (
            InputMediaPhoto(media=media, caption=item.caption, parse_mode=None)
            if kind == "photo"
            else InputMediaDocument(media=media, caption=item.caption, parse_mode=None)
        )
        edited = await bot.edit_message_media(
            media=wrapped,
            chat_id=chat_id,
            message_id=message_id,
            reply_markup=_markup(item.buttons),
        )
        if not isinstance(edited, bool):
            self._remember(item, kind, edited)

    async def close_notice(self, chat_id: int, message_id: int, text: str) -> None:
        """The decided outcome in place of a sent copy, without buttons: the caption of a
        receipt photo, or the text of a notice sent before receipt photos existed."""
        from aiogram import Bot
        from aiogram.exceptions import TelegramBadRequest

        bot = self.bot
        assert isinstance(bot, Bot)
        try:
            await bot.edit_message_caption(
                chat_id=chat_id, message_id=message_id, caption=text, parse_mode=None
            )
            return
        except TelegramBadRequest as error:
            message = str(error).casefold()
            if "not modified" in message:
                return
            if "caption" not in message:
                raise
        await bot.edit_message_text(
            text, chat_id=chat_id, message_id=message_id, parse_mode=None, reply_markup=None
        )

    async def send(self, chat_id: int, item: Content) -> int:
        from aiogram import Bot

        bot = self.bot
        assert isinstance(bot, Bot)
        if isinstance(item, Receipt):
            return await self._send_receipt(chat_id, item)
        if isinstance(item, Copy):
            if item.forward:
                sent = await bot.forward_message(chat_id, item.from_chat_id, item.message_id)
                return sent.message_id
            copied = await bot.copy_message(chat_id, item.from_chat_id, item.message_id)
            return copied.message_id
        from aiogram.exceptions import TelegramBadRequest

        from flexvpn.telegram_bot.presentation import (
            appearance,
            custom_emoji_error,
            premium_plain,
        )

        markup = _markup(item.buttons)
        # Template values are never interpreted as Telegram markup: the text is sent plain, or
        # fully escaped with only mapped Premium emoji added.
        premium = premium_plain(item.text)
        if premium is not None:
            try:
                message = await bot.send_message(
                    chat_id, premium, parse_mode="HTML", reply_markup=markup
                )
                return message.message_id
            except TelegramBadRequest as error:
                if custom_emoji_error(error):
                    appearance.premium_rejected()
                elif "can't parse entities" not in str(error).casefold():
                    raise  # unrelated to the HTML form: classified by the outbox as usual
        message = await bot.send_message(chat_id, item.text, parse_mode=None, reply_markup=markup)
        return message.message_id

    async def edit(self, chat_id: int, message_id: int, text: str) -> None:
        """Plain text in place of a sent message (connectivity incidents)."""
        from aiogram import Bot

        bot = self.bot
        assert isinstance(bot, Bot)
        await bot.edit_message_text(text, chat_id=chat_id, message_id=message_id, parse_mode=None)

    async def clear_buttons(self, chat_id: int, message_id: int) -> None:
        from aiogram import Bot
        from aiogram.exceptions import TelegramBadRequest

        bot = self.bot
        assert isinstance(bot, Bot)
        try:
            await bot.edit_message_reply_markup(
                chat_id=chat_id, message_id=message_id, reply_markup=None
            )
        except TelegramBadRequest as error:
            if "not modified" not in str(error).casefold():
                raise


@dataclass
class BatchResult:
    sent: int = 0
    failed: int = 0
    skipped: int = 0
    pause_until: datetime | None = None


def _now(session: Session) -> datetime:
    value = session.scalar(select(func.clock_timestamp()))
    assert isinstance(value, datetime)
    return value


def plan(engine: Engine, claim: Claim) -> None:
    from flexvpn.models import BroadcastJob

    with Session(engine) as session, session.begin():
        if session.scalar(
            select(NotificationDelivery.id).where(NotificationDelivery.event_id == claim.event_id)
        ):
            return
        broadcast_id = None
        if claim.event_type == "broadcast.deliver":
            job = session.get(BroadcastJob, UUID(str(claim.payload.get("job_id"))))
            broadcast_id = job.id if job else None
        users = recipients(session, claim)
        if users:
            session.execute(
                insert(NotificationDelivery)
                .values(
                    [
                        {
                            "event_id": claim.event_id,
                            "recipient_user_id": user,
                            "broadcast_id": broadcast_id,
                        }
                        for user in dict.fromkeys(users)
                    ]
                )
                .on_conflict_do_nothing(constraint="uq_notification_recipient")
            )


def _expire_uncertain(session: Session, event_id: UUID) -> None:
    at = _now(session)
    session.execute(
        update(NotificationDelivery)
        .where(
            NotificationDelivery.event_id == event_id,
            NotificationDelivery.status == "sending",
            NotificationDelivery.claim_until <= at,
        )
        .values(
            status="uncertain", claim_until=None, completed_at=at, error_code="telegram.uncertain"
        )
    )


def _start(
    engine: Engine, claim: Claim, delivery_id: UUID, files: object = None
) -> tuple[int, Content] | None:
    """Fresh authorization/render, then commit `sending`; None means nothing to send now."""
    with Session(engine) as session, session.begin():
        row = session.scalar(
            select(NotificationDelivery)
            .where(NotificationDelivery.id == delivery_id)
            .with_for_update(skip_locked=True)
        )
        at = _now(session)
        if row is None or row.status != "pending" or row.next_attempt_at > at:
            return None
        chat_id = session.scalar(
            select(TelegramIdentity.telegram_id).where(
                TelegramIdentity.user_id == row.recipient_user_id
            )
        )
        item = content(session, claim, row.recipient_user_id, files=files) if chat_id else None
        if chat_id is None or item is None or (isinstance(item, Message) and not item.text.strip()):
            row.status, row.completed_at, row.error_code = "skipped", at, "notification.skipped"
            return None
        row.status, row.claim_until = "sending", at + SEND_LEASE
        row.attempt_count += 1
        return chat_id, item


def _return_unsent(engine: Engine, delivery_id: UUID, retry_at: datetime) -> None:
    """A flood gate closed while a DB preparation was running; no network send happened."""
    with Session(engine) as session, session.begin():
        row = session.get(NotificationDelivery, delivery_id, with_for_update=True)
        if row is not None and row.status == "sending":
            row.status, row.claim_until = "pending", None
            row.next_attempt_at = max(row.next_attempt_at, retry_at)
            row.attempt_count -= 1  # _start reserved an attempt that was never sent


@dataclass(frozen=True)
class Cleanup:
    """Where a sent notice lives and when its chat copy may go (P5 chat hygiene)."""

    bot_id: int
    chat_id: int
    category: str
    delay: timedelta


def cleanup_for(sender: object, chat_id: int, item: Content, policy: Policy) -> Cleanup | None:
    bot_id = _bot_id(sender)
    if bot_id is None or not isinstance(item, Message):
        return None  # broadcasts (copies) and unknown bots are never tracked
    delay = policy.delay(notice_retention(item.key))
    if delay is None:
        return None
    return Cleanup(bot_id, chat_id, f"notice.{item.key}", delay)


def _finish(
    engine: Engine,
    delivery_id: UUID,
    *,
    message_id: int | None,
    error: DeliveryError | None,
    cleanup: Cleanup | None = None,
) -> str:
    with Session(engine) as session, session.begin():
        row = session.scalar(
            select(NotificationDelivery)
            .where(NotificationDelivery.id == delivery_id)
            .with_for_update()
        )
        at = _now(session)
        if row is None or row.status != "sending":
            # The lease expired and another worker already classified it uncertain.
            return row.status if row else "missing"
        row.claim_until = None
        if error is None:
            assert message_id is not None
            row.status, row.completed_at = "sent", at
            row.telegram_message_id, row.error_code = message_id, None
            if cleanup is not None:
                # Same transaction as `sent`: a delivered routine notice is always scheduled.
                track(
                    session,
                    bot_id=cleanup.bot_id,
                    chat_id=cleanup.chat_id,
                    message_id=message_id,
                    category=cleanup.category,
                    delay=cleanup.delay,
                    delivery_id=row.id,
                )
        elif error.retryable and row.attempt_count < MAX_ATTEMPTS:
            delay = error.retry_after or min(1800, 30 * 2 ** (row.attempt_count - 1))
            row.status, row.error_code = "pending", error.code
            row.next_attempt_at = at + timedelta(seconds=delay)
        else:
            code = error.code if not error.retryable else "telegram.retry_exhausted"
            row.status, row.completed_at, row.error_code = "failed", at, code
        return row.status


def _settle_event(engine: Engine, claim: Claim, pause_until: datetime | None) -> None:
    with Session(engine) as session:
        open_rows = list(
            session.scalars(
                select(NotificationDelivery.next_attempt_at).where(
                    NotificationDelivery.event_id == claim.event_id,
                    NotificationDelivery.status.not_in(TERMINAL),
                )
            )
        )
        at = _now(session)
    try:
        if not open_rows:
            acknowledge(engine, claim)
        else:
            retry_at = max(min(open_rows), at + timedelta(seconds=5))
            if pause_until is not None:
                retry_at = max(retry_at, pause_until)
            acknowledge(engine, claim, failure="telegram.pending", retry_at=retry_at)
    except ValueError:
        # Lease expired while sending; the ledger still prevents duplicate sends.
        logger.warning("Telegram delivery claim %s expired before acknowledgement", claim.event_id)


async def deliver(
    engine: Engine,
    sender: Sender,
    claim: Claim,
    result: BatchResult,
    *,
    pace: float = 0.0,
    gate: FloodGate | None = None,
    policy: Policy | None = None,
) -> None:
    await asyncio.to_thread(plan, engine, claim)
    policy = policy or Policy()

    def pending() -> list[UUID]:
        with Session(engine) as session, session.begin():
            _expire_uncertain(session, claim.event_id)
            return list(
                session.scalars(
                    select(NotificationDelivery.id)
                    .where(
                        NotificationDelivery.event_id == claim.event_id,
                        NotificationDelivery.status == "pending",
                        NotificationDelivery.next_attempt_at <= func.clock_timestamp(),
                    )
                    .order_by(NotificationDelivery.created_at, NotificationDelivery.id)
                )
            )

    for delivery_id in await asyncio.to_thread(pending):
        if gate is not None and gate.remaining() > 0:
            result.pause_until = gate.until
        if result.pause_until is not None:
            break
        if pace:
            await asyncio.sleep(pace)
        # Both lanes inspect the gate per recipient, not just once at batch entry.
        if gate is not None and gate.remaining() > 0:
            result.pause_until = gate.until
            break
        started = await asyncio.to_thread(
            _start, engine, claim, delivery_id, getattr(sender, "files", None)
        )
        if started is None:
            result.skipped += 1
            continue
        # _start performs database work in a thread. Another lane might have received
        # RetryAfter during that interval; undo the unsent reservation, preserving retry.
        if gate is not None and gate.remaining() > 0:
            assert gate.until is not None
            await asyncio.to_thread(_return_unsent, engine, delivery_id, gate.until)
            result.pause_until = gate.until
            break
        chat_id, item = started
        try:
            message_id = await sender.send(chat_id, item)
        except Exception as raw:  # noqa: BLE001 - classified and retained without content
            error = classify(raw)
            pause = (
                (error.retry_after or 60.0)
                if error.retry_after is not None or error.code == "telegram.unauthorized"
                else None
            )
            if pause is not None and gate is not None:
                # Close the shared gate immediately, before any database round trip.
                gate.extend(datetime.now().astimezone() + timedelta(seconds=pause))
            status = await asyncio.to_thread(
                _finish, engine, delivery_id, message_id=None, error=error
            )
            logger.info("Telegram delivery %s: %s (%s)", delivery_id, status, error.code)
            result.failed += status == "failed"
            if pause is not None:
                result.pause_until = await asyncio.to_thread(_pause_until, engine, pause)
                if gate is not None:
                    gate.extend(result.pause_until)
            continue
        await asyncio.to_thread(
            _finish,
            engine,
            delivery_id,
            message_id=message_id,
            error=None,
            cleanup=cleanup_for(sender, chat_id, item, policy),
        )
        result.sent += 1
    await asyncio.to_thread(_settle_event, engine, claim, result.pause_until)


def _defer(engine: Engine, claim: Claim, until: datetime) -> None:
    try:
        acknowledge(engine, claim, failure="telegram.flood_wait", retry_at=until)
    except ValueError:
        logger.warning("Telegram delivery claim %s expired before deferral", claim.event_id)


def _retry_event(engine: Engine, claim: Claim) -> None:
    # Unexpected planning/rendering faults back off; a persistent fault slows to hours.
    delay = 60 if claim.attempt_count < 20 else 6 * 3600
    try:
        acknowledge(
            engine,
            claim,
            failure="telegram.processing_failed",
            retry_at=_pause_until(engine, delay),
        )
    except ValueError:
        logger.warning("Telegram delivery claim %s expired before retry", claim.event_id)


def _pause_until(engine: Engine, seconds: float) -> datetime:
    with Session(engine) as session:
        return _now(session) + timedelta(seconds=seconds)


def _expand(engine: Engine, claim: Claim) -> None:
    from flexvpn.customer_controls import expand_broadcast

    try:
        with Session(engine) as session, session.begin():
            expand_broadcast(session, claim.aggregate_id)
    except Exception:
        logger.exception("Broadcast expansion %s failed", claim.aggregate_id)
        acknowledge(
            engine,
            claim,
            failure="broadcast.expansion_failed",
            retry_at=_pause_until(engine, 60),
        )
    else:
        acknowledge(engine, claim)


def _notice_targets(engine: Engine, review_id: UUID) -> list[tuple[int, int, UUID]]:
    """(chat, message, recipient) of every sent admin copy of one review's notice."""
    from flexvpn.models import OutboxEvent

    with Session(engine) as session:
        return [
            (chat_id, message_id, user_id)
            for chat_id, message_id, user_id in session.execute(
                select(
                    TelegramIdentity.telegram_id,
                    NotificationDelivery.telegram_message_id,
                    NotificationDelivery.recipient_user_id,
                )
                .join(OutboxEvent, OutboxEvent.id == NotificationDelivery.event_id)
                .join(
                    TelegramIdentity,
                    TelegramIdentity.user_id == NotificationDelivery.recipient_user_id,
                )
                .where(
                    OutboxEvent.deduplication_key == f"review.required.{review_id}",
                    NotificationDelivery.status == "sent",
                    NotificationDelivery.telegram_message_id.is_not(None),
                )
                .order_by(NotificationDelivery.created_at, NotificationDelivery.id)
            )
            if message_id is not None
        ]


def _notice_copies(engine: Engine, review_id: UUID) -> list[tuple[int, int]]:
    """(chat, message) of every sent admin copy of one review's payment.review_required."""
    return [(chat, message) for chat, message, _ in _notice_targets(engine, review_id)]


def _outcome(engine: Engine, review_id: UUID, files: object) -> str | None:
    """The decided caption: the receipt facts plus outcome, deciding admin and Tehran time."""
    from flexvpn.models import PaymentReview
    from flexvpn.notifications import review_caption

    with Session(engine) as session:
        review = session.get(PaymentReview, review_id)
        if review is None or review.decision is None:
            return None
        return review_caption(session, review, files=files, outcome=True)


async def _flood(
    engine: Engine, claim: Claim, error: DeliveryError, gate: FloodGate | None
) -> bool:
    if error.retry_after is None:
        return False
    until = await asyncio.to_thread(_pause_until, engine, error.retry_after)
    if gate is not None:
        gate.extend(until)
    await asyncio.to_thread(_defer, engine, claim, until)
    return True


async def _disarm(engine: Engine, sender: Sender, claim: Claim, gate: FloodGate | None) -> None:
    """Best effort, never financial: every copy shows the outcome, the deciding admin and the
    time, without buttons. A failed edit leaves a stale keyboard whose taps the domain refuses;
    only a flood wait retries, and nothing here can repeat or reverse a decision."""
    close = getattr(sender, "close_notice", None)
    clear = getattr(sender, "clear_buttons", None)
    text = (
        await asyncio.to_thread(
            _outcome, engine, claim.aggregate_id, getattr(sender, "files", None)
        )
        if close is not None
        else None
    )
    for chat_id, message_id in await asyncio.to_thread(_notice_copies, engine, claim.aggregate_id):
        # The outcome caption first; if Telegram refuses it, at least remove the buttons.
        for action in ("close", "clear"):
            try:
                if action == "close" and close is not None and text is not None:
                    await close(chat_id, message_id, text)
                elif action == "clear" and clear is not None:
                    await clear(chat_id, message_id)
                else:
                    continue
            except Exception as raw:  # noqa: BLE001 - classified, never retried except flood
                error = classify(raw)
                if await _flood(engine, claim, error, gate):
                    return
                logger.info("Review notice close %s skipped (%s)", claim.aggregate_id, error.code)
                continue
            break
    try:
        await asyncio.to_thread(acknowledge, engine, claim)
    except ValueError:
        logger.warning("Review notice disarm claim %s expired", claim.event_id)


def _refreshed(engine: Engine, claim: Claim, user_id: UUID, files: object) -> Receipt | None:
    """The current receipt notice for one recipient; None once decided or not permitted."""
    from dataclasses import replace

    with Session(engine) as session:
        item = content(
            session, replace(claim, event_type="payment.review_required"), user_id, files=files
        )
    return item if isinstance(item, Receipt) else None


async def _refresh(engine: Engine, sender: Sender, claim: Claim, gate: FloodGate | None) -> None:
    """A later receipt replaces the photo of every sent copy in place (no new message).
    Best effort: a copy that cannot be edited keeps its earlier receipt and live buttons."""
    edit = getattr(sender, "edit_receipt", None)
    files = getattr(sender, "files", None)
    if edit is not None:
        for chat_id, message_id, user_id in await asyncio.to_thread(
            _notice_targets, engine, claim.aggregate_id
        ):
            item = await asyncio.to_thread(_refreshed, engine, claim, user_id, files)
            if item is None:
                continue
            try:
                await edit(chat_id, message_id, item)
            except Exception as raw:  # noqa: BLE001 - classified, never retried except flood
                error = classify(raw)
                if await _flood(engine, claim, error, gate):
                    return
                logger.info("Review notice refresh %s skipped (%s)", claim.aggregate_id, error.code)
    try:
        await asyncio.to_thread(acknowledge, engine, claim)
    except ValueError:
        logger.warning("Review notice refresh claim %s expired", claim.event_id)


async def _connectivity(
    engine: Engine, sender: Sender, claim: Claim, result: BatchResult, gate: FloodGate | None
) -> None:
    """Each admin copy of one phone incident: sent once, then edited to the latest revision.
    The copy ledger is sms_incident_notices; the outbox event only wakes this handler."""
    from flexvpn import sms_connectivity as connectivity

    queue = await asyncio.to_thread(connectivity.due_notices, engine, claim.aggregate_id)
    while queue:
        notice_id = queue.pop(0)
        if gate is not None and gate.remaining() > 0:
            result.pause_until = gate.until
            break
        work = await asyncio.to_thread(connectivity.start_notice, engine, notice_id)
        if work is None:
            result.skipped += 1
            continue
        message_id = work.message_id
        try:
            if work.message_id is not None:
                await sender.edit(work.chat_id, work.message_id, work.text)
            else:
                message_id = await sender.send(
                    work.chat_id, Message(work.text, key=connectivity.NOTICE_EVENT)
                )
        except Exception as raw:  # noqa: BLE001 - classified and retained without content
            error = classify(raw)
            if error.retry_after is not None and gate is not None:
                gate.extend(datetime.now().astimezone() + timedelta(seconds=error.retry_after))
            status = await asyncio.to_thread(
                connectivity.finish_notice,
                engine,
                work,
                error_code=error.code,
                retryable=error.retryable,
                retry_after=error.retry_after,
            )
            logger.info("Connectivity notice %s: %s (%s)", notice_id, status, error.code)
            result.failed += status == "failed"
            if status == "pending" and error.code == "telegram.edit_target_missing":
                queue.append(notice_id)  # its one replacement message, now
            if error.retry_after is not None:
                result.pause_until = await asyncio.to_thread(
                    _pause_until, engine, error.retry_after
                )
                break
            continue
        await asyncio.to_thread(connectivity.finish_notice, engine, work, message_id=message_id)
        result.sent += 1
    retry = result.pause_until or await asyncio.to_thread(
        connectivity.next_due, engine, claim.aggregate_id
    )
    if retry is None:
        settled = await asyncio.to_thread(settle, engine, claim)
    else:
        floor = await asyncio.to_thread(_pause_until, engine, 2)
        settled = await asyncio.to_thread(
            settle, engine, claim, failure="telegram.notice_pending", retry_at=max(retry, floor)
        )
    if not settled:
        logger.warning("Connectivity notice claim %s expired", claim.event_id)


async def process_batch(
    engine: Engine,
    sender: Sender,
    *,
    limit: int = 50,
    event_types: tuple[str, ...] = (
        *DELIVERABLE_EVENTS,
        "broadcast.expand",
        REVIEW_NOTICE_CLOSED,
        REVIEW_NOTICE_REFRESH,
        CONNECTIVITY_NOTICE,
    ),
    pace: float = 0.0,
    gate: FloodGate | None = None,
    policy: Policy | None = None,
) -> BatchResult:
    result = BatchResult()
    claims = await asyncio.to_thread(
        claim_events,
        engine,
        limit=limit,
        lease=EVENT_LEASE,
        event_types=event_types,
    )
    for index, claim in enumerate(claims):
        if gate is not None and gate.remaining() > 0:
            result.pause_until = gate.until
        if result.pause_until is not None:
            # Flood control: return unprocessed claims for a later attempt.
            for remaining in claims[index:]:
                await asyncio.to_thread(_defer, engine, remaining, result.pause_until)
            break
        if claim.event_type == "broadcast.expand":
            await asyncio.to_thread(_expand, engine, claim)
            continue
        if claim.event_type == REVIEW_NOTICE_CLOSED:
            await _disarm(engine, sender, claim, gate)
            continue
        if claim.event_type == REVIEW_NOTICE_REFRESH:
            await _refresh(engine, sender, claim, gate)
            continue
        if claim.event_type == CONNECTIVITY_NOTICE:
            try:
                await _connectivity(engine, sender, claim, result, gate)
            except Exception:
                logger.exception("Connectivity notice event %s failed", claim.event_id)
                await asyncio.to_thread(_retry_event, engine, claim)
            continue
        try:
            await deliver(engine, sender, claim, result, pace=pace, gate=gate, policy=policy)
        except Exception:
            logger.exception("Telegram delivery event %s failed", claim.event_id)
            await asyncio.to_thread(_retry_event, engine, claim)
    return result


class FloodGate:
    """Shared Telegram flood wait: a RetryAfter seen by either lane pauses both."""

    def __init__(self) -> None:
        self.until: datetime | None = None

    def extend(self, until: datetime) -> None:
        if self.until is None or until > self.until:
            self.until = until

    def remaining(self) -> float:
        if self.until is None:
            return 0.0
        return max(0.0, (self.until - datetime.now(self.until.tzinfo)).total_seconds())


async def _lane(
    engine: Engine,
    sender: Sender,
    gate: FloodGate,
    wake: asyncio.Event,
    *,
    event_types: tuple[str, ...],
    idle_seconds: float,
    limit: int,
    pace: float = 0.0,
    policy: Policy | None = None,
) -> None:
    from flexvpn.pg_wakeup import wait

    while True:
        if (pause := gate.remaining()) > 0:
            await asyncio.sleep(pause)
            continue
        wake.clear()
        try:
            result = await process_batch(
                engine,
                sender,
                limit=limit,
                event_types=event_types,
                pace=pace,
                gate=gate,
                policy=policy,
            )
        except Exception:
            logger.exception("Telegram delivery batch failed")
            await asyncio.sleep(30)
            continue
        if result.pause_until is not None:
            gate.until = max(gate.until or result.pause_until, result.pause_until)
        elif not (result.sent or result.failed or result.skipped):
            await wait(wake, idle_seconds)


async def run_forever(
    engine: Engine, sender: Sender, *, idle_seconds: float = 5.0, policy: Policy | None = None
) -> None:
    from flexvpn.pg_wakeup import listen_forever

    gate = FloodGate()
    urgent, bulk = asyncio.Event(), asyncio.Event()
    await asyncio.gather(
        listen_forever(engine, "flexvpn_delivery", urgent, bulk),
        _lane(
            engine,
            sender,
            gate,
            urgent,
            event_types=URGENT_EVENTS,
            idle_seconds=idle_seconds,
            limit=50,
            policy=policy,
        ),
        _lane(
            engine,
            sender,
            gate,
            bulk,
            event_types=BULK_EVENTS,
            idle_seconds=idle_seconds,
            limit=20,
            pace=1 / BULK_PER_SECOND,
        ),
    )
