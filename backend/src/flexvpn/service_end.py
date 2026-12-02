"""Issue #102: services whose traffic or validity ended — reminders, then automatic removal.

Policy (owner decision, renewal_settings.ServiceEndConfiguration, editable in Flex OS): a
service that is provider-verified as out of traffic or past its validity, and is not renewed
or reactivated, receives up to three reminders and is permanently removed after
`retention_days` (default 7: messages at the end, after 3 days and after 6 days).

- `ended` records an end once per service and entitlement cycle (service_end_cycles, primary
  key) and sends the first message right away when it is due. The first message keeps the
  established end notices (`subscription.traffic_exhausted`, `subscription.expired`,
  `subscription.test_expired`) and their deduplication keys, so it is still one message per
  cycle; when traffic and validity end in the same cycle the second end adds nothing.
- An end found more than `LATE` after it happened (services that ended before this policy,
  or after a long outage) gets no first message and its grace counts from when it was found,
  spread over a day, so enabling the policy never sends a burst of old notices or removes
  every old service at once.
- `run` (worker maintenance) cancels cycles that were renewed or reactivated (a new confirmed
  term, or traffic or time available again), sends only the latest due reminder (older due
  ones are skipped, and nothing is sent more than `STALE` late or after the removal time),
  backfills ends nobody recorded, and requests at most `REMOVALS_PER_RUN` removals.
- A removal re-checks everything first under the payment pipeline lock and the service row:
  the same cycle is still confirmed and still ended per a provider read from the last
  `FRESH_READ` (otherwise a fresh read is requested and the removal waits), and there is no
  open or paid-but-undelivered order, refund case, auto-renew decision, unresolved provider
  operation, restriction or sync problem. It then reuses the customer deletion path: a
  `service_revocations` tombstone (marked automatic) that `flexvpn.ops` reconciles with the
  provider (read first, delete only the owned account, absence is success, ambiguity is
  retried and never reported as removed), and an `ENDED_REMOVED` restriction. A provider read
  showing the service usable again (renewed on the panel) cancels the cycle; at the removal
  itself it withdraws the tombstone and restriction (`withdraw_removal`). Orders,
  payments, ledger, terms, trial grants and the subscription row stay; polls stop when the
  provider confirms, and data_retention then drops the service's non-evidence history.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from flexvpn.models import (
    AutoRenewAttempt,
    OutboxEvent,
    PaidFulfillment,
    ProviderObservation,
    ProviderOperation,
    ProviderPoll,
    RefundCase,
    ServiceEndCycle,
    ServiceOrder,
    ServiceRevocation,
    Subscription,
    SubscriptionEvent,
    SubscriptionRestriction,
    SubscriptionTerm,
    UsageSnapshot,
)
from flexvpn.outbox import enqueue

logger = logging.getLogger(__name__)

LATE = timedelta(hours=24)  # an end found later than this is a backlog end
SPREAD = timedelta(hours=24)  # backlog ends are spread over this long
STALE = timedelta(hours=24)  # a reminder this late is skipped, not sent
FRESH_READ = timedelta(hours=1)  # a removal needs a provider read this recent
REMOVALS_PER_RUN = 20
BATCH = 200
CAUSES = {"traffic": "اتمام حجم", "expiry": "پایان اعتبار"}


def config(session: Session) -> Any:
    from flexvpn.renewal_settings import current

    return current(session)[1].service_end


def _now(session: Session) -> datetime:
    value = session.scalar(select(func.clock_timestamp()))
    assert isinstance(value, datetime)
    return value


def _spread(subscription_id: UUID) -> timedelta:
    return timedelta(seconds=subscription_id.int % int(SPREAD.total_seconds()))


def removal_at(row: ServiceEndCycle, settings: Any) -> datetime | None:
    if not settings.auto_delete_enabled:
        return None
    return row.grace_from + timedelta(days=settings.retention_days)


def _first_event(sub: Subscription, cause: str) -> tuple[str, str]:
    if cause == "traffic":
        return "subscription.traffic_exhausted", "notice.traffic_exhausted."
    if sub.kind == "trial":
        return "subscription.test_expired", "notice.test_expired."
    return "subscription.expired", "notice.expired."


def _send(
    session: Session, sub: Subscription, row: ServiceEndCycle, slot: int, due: datetime
) -> None:
    payload = {
        "subscription_id": str(sub.id),
        "cycle_id": str(row.cycle_id),
        "slot": slot,
        "due_at": due.isoformat(),
        "generation": row.generation,
    }
    if slot == 0:
        event_type, prefix = _first_event(sub, row.cause)
        key = f"{prefix}{row.cycle_id}"
    else:
        event_type, key = "subscription.service_end_reminder", f"service_end.{row.cycle_id}.{slot}"
    if row.generation:
        key += f".g{row.generation}"  # ended again after a renewal on the panel: new messages
    session.execute(
        insert(OutboxEvent)
        .values(
            event_type=event_type,
            aggregate_type="subscription",
            aggregate_id=sub.id,
            payload=payload,
            deduplication_key=key,
        )
        .on_conflict_do_nothing(index_elements=["deduplication_key"])
    )


def _remind(
    session: Session, sub: Subscription, row: ServiceEndCycle, settings: Any, at: datetime
) -> bool:
    """Send the latest due reminder slot (earlier due ones are skipped); True if one was."""
    slots = settings.slots
    due = [
        (index, row.grace_from + timedelta(hours=hours))
        for index, hours in enumerate(slots)
        if index >= row.reminders_done and row.grace_from + timedelta(hours=hours) <= at
    ]
    if not due:
        return False
    index, when = due[-1]
    row.reminders_done = index + 1
    removal = removal_at(row, settings)
    if at - when > STALE or (removal is not None and at >= removal):
        return False  # too late to be useful: recorded as done, never sent
    _send(session, sub, row, index, when)
    return True


def ended(
    session: Session,
    sub: Subscription,
    cycle_id: UUID,
    cause: str,
    ended_at: datetime,
    *,
    at: datetime | None = None,
) -> bool:
    """Record a provider-verified end of this cycle once; True if it was new. `at` is the
    caller's clock (the alert evaluation's), else the database clock."""
    at = at or _now(session)
    late = at - ended_at > LATE
    grace_from = at + _spread(sub.id) if late else ended_at
    created = session.execute(
        insert(ServiceEndCycle)
        .values(
            subscription_id=sub.id,
            cycle_id=cycle_id,
            cause=cause,
            ended_at=ended_at,
            grace_from=max(grace_from, ended_at),
            reminders_done=1 if late else 0,  # a backlog end gets no first message
        )
        .on_conflict_do_nothing(index_elements=["subscription_id", "cycle_id"])
        .returning(ServiceEndCycle.subscription_id)
    ).scalar()
    if created is None:
        return False
    row = session.get(ServiceEndCycle, (sub.id, cycle_id))
    assert row is not None
    _remind(session, sub, row, config(session), at)
    return True


# ---------------------------------------------------------------------------- the checks


def _latest_read(session: Session, sub: Subscription) -> ProviderObservation | None:
    return session.scalar(
        select(ProviderObservation)
        .where(ProviderObservation.subscription_id == sub.id)
        .order_by(ProviderObservation.observed_at.desc(), ProviderObservation.id.desc())
        .limit(1)
    )


def still_ended(session: Session, sub: Subscription, row: ServiceEndCycle, at: datetime) -> bool:
    """The recorded cycle is still the confirmed one and still has no traffic or time."""
    if sub.confirmed_term_id != row.cycle_id or sub.state not in ("active", "expired"):
        return False
    from flexvpn.subscriptions import latest_usage

    usage = latest_usage(session, sub.id)
    out_of_time = sub.expiry_at is not None and sub.expiry_at <= at
    out_of_traffic = usage is not None and usage.remaining_bytes == 0
    if row.cause == "expiry":
        return out_of_time
    return out_of_traffic or out_of_time


def _blocked(session: Session, sub: Subscription) -> str | None:
    """Why the service must not be removed now (None: nothing open)."""
    if session.get(SubscriptionRestriction, sub.id) is not None:
        return "restricted"
    if session.get(ServiceRevocation, sub.id) is not None:
        return "revocation_exists"
    if session.scalar(
        select(ProviderOperation.id).where(
            ProviderOperation.subscription_id == sub.id,
            ProviderOperation.status.in_(("pending", "running", "uncertain")),
        )
    ):
        return "provider_operation"
    for order in session.scalars(
        select(ServiceOrder).where(ServiceOrder.target_subscription_id == sub.id)
    ):
        if order.status in ("pending", "reserved"):
            return "open_order"
        if order.status == "paid":
            delivery = session.get(PaidFulfillment, order.id)
            if delivery is None or delivery.state not in ("delivered", "manual_review"):
                return "fulfillment"
    if session.scalar(
        select(RefundCase.id).where(
            RefundCase.subscription_id == sub.id,
            RefundCase.state.in_(("PENDING_REVIEW", "BANK_PAYOUT_PENDING")),
        )
    ):
        return "refund"
    if session.scalar(
        select(AutoRenewAttempt.id).where(
            AutoRenewAttempt.subscription_id == sub.id,
            AutoRenewAttempt.state.in_(("eligible", "confirmation")),
        )
    ):
        return "auto_renew"
    if sub.sync_status not in ("fresh", "stale") or sub.last_error_code == "provider_divergence":
        return "sync_problem"
    return None


def available(
    state: str, used: int, limit: int | None, expires_at: datetime | None, at: datetime
) -> bool:
    """A provider read shows the service usable again (renewed or extended on the panel):
    active or waiting, with traffic left and validity left."""
    return (
        state in ("active", "on_hold")
        and (limit is None or used < limit)
        and (expires_at is None or expires_at > at)
    )


def _fresh_read(session: Session, sub: Subscription, at: datetime) -> ProviderObservation | None:
    read = _latest_read(session, sub)
    return None if read is None or at - read.observed_at > FRESH_READ else read


def _available_on_panel(session: Session, sub: Subscription, at: datetime) -> bool:
    read = _fresh_read(session, sub, at)
    return read is not None and available(
        read.state, read.used_bytes, read.limit_bytes, read.expires_at, at
    )


def _provider_confirms(
    session: Session, sub: Subscription, row: ServiceEndCycle, at: datetime
) -> bool:
    read = _fresh_read(session, sub, at)
    if read is None:
        return False
    if row.cause == "expiry":
        return read.state == "expired" or (read.expires_at is not None and read.expires_at <= at)
    return read.state in ("limited", "expired") or (
        read.limit_bytes is not None and read.used_bytes >= read.limit_bytes
    )


def _request_read(session: Session, sub: Subscription, at: datetime) -> None:
    poll = session.get(ProviderPoll, sub.id)
    if poll is not None and (poll.refresh_requested_at is None or poll.refresh_requested_at < at):
        poll.refresh_requested_at = at
        poll.next_poll_at = min(poll.next_poll_at, at)


def remove(session: Session, subscription_id: UUID, cycle_id: UUID) -> str:
    """One removal decision in the caller's transaction; returns what happened."""
    from flexvpn.service_labels import release_label
    from flexvpn.sms_config import pipeline_lock

    pipeline_lock(session)
    sub = session.get(Subscription, subscription_id, with_for_update=True, populate_existing=True)
    row = session.get(ServiceEndCycle, (subscription_id, cycle_id), with_for_update=True)
    if sub is None or row is None or row.cancelled_at or row.removal_requested_at:
        return "gone"
    at = _now(session)
    settings = config(session)
    due = removal_at(row, settings)
    if due is None or at < due:
        return "not_due"
    if not still_ended(session, sub, row, at):
        row.cancelled_at, row.cancel_reason = at, "available_again"
        return "cancelled"
    if _available_on_panel(session, sub, at):
        # renewed or extended directly on the panel: never removed
        row.cancelled_at, row.cancel_reason = at, "available_on_panel"
        return "cancelled"
    if (reason := _blocked(session, sub)) is not None:
        return f"blocked:{reason}"
    if not _provider_confirms(session, sub, row, at):
        _request_read(session, sub, at)
        return "awaiting_provider_read"
    from flexvpn.subscriptions import latest_usage

    usage = latest_usage(session, sub.id)
    session.add(
        ServiceRevocation(
            subscription_id=sub.id,
            user_id=sub.user_id,
            term_id=sub.confirmed_term_id,
            state_at_request=sub.state,
            last_remaining_bytes=usage.remaining_bytes if usage else None,
            last_expiry_at=sub.expiry_at,
            automatic=True,
        )
    )
    session.add(SubscriptionRestriction(subscription_id=sub.id, reason="ENDED_REMOVED"))
    session.add(
        SubscriptionEvent(
            subscription_id=sub.id,
            state=sub.state,
            effective_at=at,
            evidence_ref=f"service_end_removal:{row.cause}",
        )
    )
    release_label(session, sub.id)
    row.removal_requested_at = at
    enqueue(
        session,
        event_type="subscription.ended_removal",
        aggregate_type="subscription",
        aggregate_id=sub.id,
        payload={"subscription_id": str(sub.id), "cycle_id": str(cycle_id)},
        # per cycle: a removal withdrawn below never blocks a later deletion of the service
        deduplication_key=f"subscription.ended_removal.{sub.id}.{cycle_id}.g{row.generation}",
    )
    session.flush()
    return "requested"


def withdraw_removal(session: Session, subscription_id: UUID, at: datetime) -> bool:
    """The provider read right before an automatic removal shows the service usable again
    (renewed on the panel): the removal is withdrawn and the same service is the customer's
    again. Nothing financial is written; the cycle stays recorded as cancelled."""
    revocation = session.get(ServiceRevocation, subscription_id, with_for_update=True)
    if revocation is None or not revocation.automatic or revocation.status != "pending":
        return False
    sub = session.get(Subscription, subscription_id, with_for_update=True)
    assert sub is not None
    session.delete(revocation)
    session.flush()
    restriction = session.get(SubscriptionRestriction, subscription_id)
    if restriction is not None and restriction.reason == "ENDED_REMOVED":
        session.delete(restriction)
    for row in session.scalars(
        select(ServiceEndCycle).where(
            ServiceEndCycle.subscription_id == subscription_id,
            ServiceEndCycle.removal_requested_at.is_not(None),
            ServiceEndCycle.cancelled_at.is_(None),
        )
    ):
        row.removal_requested_at = None
        row.cancelled_at, row.cancel_reason = at, "available_on_panel"
    session.add(
        SubscriptionEvent(
            subscription_id=sub.id,
            state=sub.state,
            effective_at=at,
            evidence_ref="service_end_removal_withdrawn",
        )
    )
    session.flush()
    logger.info("Automatic removal of %s withdrawn: in use again on the panel", sub.id)
    return True


# ------------------------------------------------------------------------------ the round


@dataclass
class Round:
    cancelled: int = 0
    reminders: int = 0
    backfilled: int = 0
    removals: int = 0
    held: int = 0


def _open_cycles(session: Session, limit: int) -> list[ServiceEndCycle]:
    """A bounded batch of open cycles, least recently checked first (never checked first):
    every cycle gets its turn, and one that must wait (a blocked removal) never hides the
    reminders or removals of the others."""
    return list(
        session.scalars(
            select(ServiceEndCycle)
            .where(
                ServiceEndCycle.cancelled_at.is_(None),
                ServiceEndCycle.removal_requested_at.is_(None),
            )
            .order_by(ServiceEndCycle.checked_at.asc().nullsfirst(), ServiceEndCycle.grace_from)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
    )


def _ended_on_panel(read: ProviderObservation, at: datetime) -> str | None:
    """Why a provider read shows the service ended (`traffic`, `expiry`), else None."""
    if read.state == "limited" or (
        read.limit_bytes is not None and read.used_bytes >= read.limit_bytes
    ):
        return "traffic"
    if read.state == "expired" or (read.expires_at is not None and read.expires_at <= at):
        return "expiry"
    return None


def _reopen(session: Session, at: datetime, limit: int) -> int:
    """A cycle cancelled because the panel had renewed it (`available_on_panel`) that a fresh
    read now shows ended again starts a new end: the same policy, its own messages (a new
    generation) and, after the retention, its own removal."""
    count = 0
    for row in session.scalars(
        select(ServiceEndCycle)
        .join(
            Subscription,
            and_(
                Subscription.id == ServiceEndCycle.subscription_id,
                Subscription.confirmed_term_id == ServiceEndCycle.cycle_id,
            ),
        )
        .where(
            ServiceEndCycle.cancel_reason == "available_on_panel",
            ServiceEndCycle.cancelled_at.is_not(None),
            Subscription.state.in_(("active", "expired")),
            ~exists().where(SubscriptionRestriction.subscription_id == Subscription.id),
            ~exists().where(ServiceRevocation.subscription_id == Subscription.id),
        )
        .order_by(ServiceEndCycle.cancelled_at)
        .limit(limit)
        .with_for_update(of=ServiceEndCycle, skip_locked=True)
    ):
        sub = session.get(Subscription, row.subscription_id)
        assert sub is not None
        read = _fresh_read(session, sub, at)
        cause = _ended_on_panel(read, at) if read is not None else None
        cancelled = row.cancelled_at
        if read is None or cause is None or cancelled is None or read.observed_at <= cancelled:
            continue
        row.generation += 1
        row.cause, row.ended_at, row.grace_from = cause, read.observed_at, read.observed_at
        row.reminders_done, row.cancelled_at, row.cancel_reason = 0, None, None
        row.checked_at = None
        session.flush()
        _remind(session, sub, row, config(session), at)
        count += 1
    return count


def _backfill(session: Session, at: datetime, limit: int) -> int:
    """Ends no live path recorded: expired services, and fresh out-of-traffic reads."""
    from flexvpn.subscriptions import latest_usage

    recorded = (
        select(ServiceEndCycle.subscription_id)
        .where(
            ServiceEndCycle.subscription_id == Subscription.id,
            ServiceEndCycle.cycle_id == Subscription.confirmed_term_id,
        )
        .exists()
    )
    unavailable = or_(
        exists().where(
            SubscriptionRestriction.subscription_id == Subscription.id,
            SubscriptionRestriction.reason != "ROLLBACK",
        ),
        exists().where(ServiceRevocation.subscription_id == Subscription.id),
    )
    base = and_(
        Subscription.confirmed_term_id.is_not(None),
        Subscription.state.in_(("active", "expired")),
        ~recorded,
        ~unavailable,
    )
    count = 0
    for sub in session.scalars(
        select(Subscription)
        .where(base, Subscription.expiry_at <= at)
        .order_by(Subscription.expiry_at, Subscription.id)
        .limit(limit)
    ):
        assert sub.confirmed_term_id is not None and sub.expiry_at is not None
        count += ended(session, sub, sub.confirmed_term_id, "expiry", sub.expiry_at, at=at)
    # Only services whose current cycle has a verified zero-remaining read: services with
    # traffic left never fill the batch and hide the exhausted ones.
    zero_read = (
        select(UsageSnapshot.id)
        .join(SubscriptionTerm, SubscriptionTerm.id == Subscription.confirmed_term_id)
        .where(
            UsageSnapshot.subscription_id == Subscription.id,
            UsageSnapshot.remaining_bytes == 0,
            UsageSnapshot.observed_at >= SubscriptionTerm.effective_at,
        )
        .exists()
    )
    exhausted = (
        select(Subscription)
        .where(base, Subscription.sync_status == "fresh", Subscription.expiry_at > at, zero_read)
        .order_by(Subscription.id)
        .limit(limit)
    )
    for sub in session.scalars(exhausted):
        usage = latest_usage(session, sub.id)
        term = session.get(SubscriptionTerm, sub.confirmed_term_id)
        if (
            usage is not None
            and term is not None
            and usage.remaining_bytes == 0
            and usage.observed_at >= term.effective_at
        ):
            assert sub.confirmed_term_id is not None
            count += ended(session, sub, sub.confirmed_term_id, "traffic", usage.observed_at, at=at)
    return count


def run(engine: Any, *, limit: int = BATCH) -> Round:
    result = Round()
    candidates: list[tuple[UUID, UUID]] = []
    with Session(engine) as session, session.begin():
        at = _now(session)
        settings = config(session)
        result.backfilled = _backfill(session, at, limit) + _reopen(session, at, limit)
        for row in _open_cycles(session, limit):
            row.checked_at = at
            sub = session.get(Subscription, row.subscription_id)
            if sub is None:
                continue
            if sub.confirmed_term_id != row.cycle_id or not still_ended(session, sub, row, at):
                # renewed, reactivated or given traffic/time again: the old reminders and the
                # removal of this cycle are cancelled (queued ones are dropped at send time)
                row.cancelled_at, row.cancel_reason = at, "renewed_or_available"
                result.cancelled += 1
                continue
            if _available_on_panel(session, sub, at):
                row.cancelled_at, row.cancel_reason = at, "available_on_panel"
                result.cancelled += 1
                continue
            result.reminders += _remind(session, sub, row, settings, at)
            due = removal_at(row, settings)
            if due is not None and at >= due:
                candidates.append((row.subscription_id, row.cycle_id))
    for subscription_id, cycle_id in candidates:
        if result.removals >= REMOVALS_PER_RUN:
            break  # the rest are due again on the next round
        with Session(engine) as session, session.begin():
            outcome = remove(session, subscription_id, cycle_id)
        if outcome == "requested":
            result.removals += 1
        elif outcome.startswith("blocked") or outcome == "awaiting_provider_read":
            result.held += 1
            logger.info("Ended service %s kept for now: %s", subscription_id, outcome)
    return result


def reminder_still_valid(
    session: Session, sub: Subscription, payload: dict[str, Any]
) -> ServiceEndCycle | None:
    """At send time: the cycle is still open and current and the message is not stale."""
    try:
        cycle_id = UUID(str(payload.get("cycle_id")))
        due = datetime.fromisoformat(str(payload.get("due_at")))
    except ValueError:
        return None
    row = session.get(ServiceEndCycle, (sub.id, cycle_id))
    if row is None or row.cancelled_at is not None or row.removal_requested_at is not None:
        return None
    if sub.confirmed_term_id != cycle_id or payload.get("generation", 0) != row.generation:
        return None  # (a message of an earlier end of this cycle, before a panel renewal)
    at = _now(session)
    removal = removal_at(row, config(session))
    if at - due > STALE or (removal is not None and at >= removal):
        return None
    return row
