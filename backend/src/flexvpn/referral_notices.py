"""Stage 5.5 (#86): referral notices aggregated into one edited message per 60-minute window.

Two independent kinds per referrer: `invite` (unique valid new referrals) and `commission`
(commission-paying purchases with the total actually credited to the cash wallet). A window
starts with its first counted event and ends exactly `WINDOW` later; it is never extended. The
next event after it opens a new window, which sends a new message.

Counting is part of the delivery start transaction (`telegram_delivery._start`): the outbox
intent is recorded in `referral_notice_items` (primary key = event id) together with the window
totals, so a retry, a second worker or a restart never counts an event twice. The window row is
claimed by the delivery row (`claim_token`) while Telegram is called, outside any transaction;
a concurrent event for the same window waits (`busy`) and then edits the same message with the
newer totals. A crash mid-send leaves the totals committed; the claim expires and the next event
or retry shows them. An edit Telegram refuses because the message is gone is replaced by one new
message. Money stays integer rial; this module never touches wallets, ledger or commissions.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from flexvpn.models import ReferralNotice, ReferralNoticeItem
from flexvpn.notifications import Message, referral_window_message

WINDOW = timedelta(minutes=60)


@dataclass(frozen=True)
class Planned:
    """What to transmit: the window's current text, and the message to edit (None: send)."""

    item: Message
    edit_id: int | None


def claim(
    session: Session,
    *,
    delivery_id: UUID,
    event_id: UUID,
    recipient: UUID,
    chat_id: int,
    message: Message,
    at: datetime,
    lease: timedelta,
) -> Planned | str:
    """Count this intent once and lock the window message: a plan, 'busy' or 'skip'."""
    batch = message.referral
    assert batch is not None
    session.execute(
        insert(ReferralNotice)
        .values(referrer_user_id=recipient, kind=batch.kind)
        .on_conflict_do_nothing(constraint="uq_referral_notice")
    )
    notice = session.scalar(
        select(ReferralNotice)
        .where(ReferralNotice.referrer_user_id == recipient, ReferralNotice.kind == batch.kind)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    assert notice is not None
    if notice.status == "sending":
        if notice.claim_until is not None and notice.claim_until > at:
            return "busy"
        # The previous sender outlived its lease (crash): its totals are already counted; the
        # message, if one was confirmed, is simply edited again.
        notice.status = "sent" if notice.telegram_message_id is not None else "idle"
        notice.claim_token = notice.claim_until = None
    item = session.get(ReferralNoticeItem, event_id)
    if item is None:
        if notice.window_ends_at is None or at >= notice.window_ends_at:
            # A fixed window: the first event opens it and nothing extends it.
            notice.window_started_at, notice.window_ends_at = at, at + WINDOW
            notice.item_count, notice.total_rial = 0, 0
            notice.chat_id = notice.telegram_message_id = None
            notice.status = "idle"
        assert notice.window_started_at is not None
        notice.item_count += 1
        notice.total_rial += batch.amount_rial
        session.add(
            ReferralNoticeItem(
                event_id=event_id,
                notice_id=notice.id,
                kind=batch.kind,
                window_started_at=notice.window_started_at,
                amount_rial=batch.amount_rial,
            )
        )
    elif item.window_started_at != notice.window_started_at:
        return "skip"  # a retry from a closed window: its count lives in that window's message
    rendered = referral_window_message(
        session,
        recipient,
        batch,
        count=notice.item_count,
        total_rial=notice.total_rial,
    )
    if rendered is None:
        return "skip"  # the template was disabled; the count is kept for the window
    edit_id = notice.telegram_message_id if notice.chat_id == chat_id else None
    notice.status, notice.claim_token = "sending", delivery_id
    notice.claim_until, notice.updated_at = at + lease, at
    session.flush()
    return Planned(rendered, edit_id)


def settle(
    session: Session,
    *,
    delivery_id: UUID,
    recipient: UUID,
    kind: str,
    chat_id: int,
    message_id: int | None,
    at: datetime,
) -> None:
    """Release this delivery's claim; remember the message Telegram confirmed."""
    notice = session.scalar(
        select(ReferralNotice)
        .where(ReferralNotice.referrer_user_id == recipient, ReferralNotice.kind == kind)
        .with_for_update()
    )
    if notice is None or notice.claim_token != delivery_id:
        return
    notice.claim_token = notice.claim_until = None
    notice.updated_at = at
    if message_id is None:
        notice.status = "sent" if notice.telegram_message_id is not None else "idle"
        return
    notice.status, notice.chat_id, notice.telegram_message_id = "sent", chat_id, message_id
