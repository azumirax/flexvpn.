"""Trusted cycle observations and bounded durable warning generation."""

import asyncio
import logging
from datetime import timedelta
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn.models import (
    AlertDelivery,
    AutoRenewPreference,
    Subscription,
    SubscriptionEvaluation,
    SubscriptionRestriction,
    SubscriptionTerm,
    UsageSnapshot,
)
from flexvpn.outbox import enqueue
from flexvpn.paid_mutations import resulting_bytes
from flexvpn.renewal_settings import current
from flexvpn.sms_config import now, pipeline_lock
from flexvpn.subscriptions import latest_usage

if TYPE_CHECKING:
    from flexvpn.provisioning import AdapterFactory

logger = logging.getLogger(__name__)


def trusted_usage(
    session: Session, sub: Subscription, term: SubscriptionTerm
) -> UsageSnapshot | None:
    usage = latest_usage(session, sub.id)
    at = now(session)
    if (
        usage is None
        or sub.sync_status != "fresh"
        or sub.expiry_at is None
        # An added service (Issue #110) may have no known activation: its term starts the trust.
        or usage.observed_at < max(term.effective_at, sub.activation_at or term.effective_at)
        or not usage.observed_at <= at <= usage.fresh_until
        or not 0 <= usage.remaining_bytes <= resulting_bytes(session, term)
    ):
        return None
    return usage


def evaluate_alerts(session: Session, subscription_id: UUID) -> int:
    from flexvpn.auto_renew import _subscription, in_valid_cycle

    sub = _subscription(session, subscription_id)
    # Warnings never depend on automatic renewal (X-UI has none yet, Issue #113).
    if not in_valid_cycle(session, sub):
        return 0
    term = session.get(SubscriptionTerm, sub.confirmed_term_id)
    assert term is not None and sub.expiry_at is not None
    config = current(session)[1].alerts
    usage = trusted_usage(session, sub, term)
    history = list(session.scalars(select(AlertDelivery).where(AlertDelivery.cycle_id == term.id)))
    used_thresholds = [d.threshold for d in history if d.kind == "usage"]
    time_thresholds = [d.threshold for d in history if d.kind == "time"]
    chosen: list[tuple[str, int]] = []
    silent: list[tuple[str, int]] = []
    if usage:
        entitlement = resulting_bytes(session, term)
        crossed = [
            t.percentage
            for t in config.usage
            if t.enabled
            and (entitlement - usage.remaining_bytes) * 100 >= t.percentage * entitlement
        ]
        if crossed and max(crossed) > max(used_thresholds, default=0):
            # Exhaustion is the most urgent notice; record the threshold without a warning.
            (silent if usage.remaining_bytes == 0 else chosen).append(("usage", max(crossed)))
        if usage.remaining_bytes == 0:
            # Issue #102: the end notice is the first message of the service-end policy (same
            # event and deduplication key as before), recorded once per cycle
            from flexvpn import service_end

            service_end.ended(session, sub, term.id, "traffic", usage.observed_at, at=now(session))
    seconds = (sub.expiry_at - now(session)).total_seconds()
    crossed_time = [t.seconds for t in config.time if t.enabled and seconds <= t.seconds]
    if crossed_time and (not time_thresholds or min(crossed_time) < min(time_thresholds)):
        chosen.append(("time", min(crossed_time)))
    for kind, threshold in silent:
        session.add(
            AlertDelivery(subscription_id=sub.id, cycle_id=term.id, kind=kind, threshold=threshold)
        )
        session.flush()
    for kind, threshold in chosen:
        delivery = AlertDelivery(
            subscription_id=sub.id, cycle_id=term.id, kind=kind, threshold=threshold
        )
        session.add(delivery)
        session.flush()
        enqueue(
            session,
            event_type=f"subscription.{kind}_warning",
            aggregate_type="subscription",
            aggregate_id=sub.id,
            payload={
                "user_id": str(sub.user_id),
                "subscription_id": str(sub.id),
                "cycle_id": str(term.id),
                "threshold": threshold,
            },
            deduplication_key=f"alert.{term.id}.{kind}.{threshold}",
        )
    return len(chosen)


def expiry_notices(session: Session, *, limit: int = 200) -> int:
    """Expired paid services and TestOffers, bounded to recently elapsed validity."""
    from flexvpn import service_end
    from flexvpn.models import ServiceEndCycle

    at = now(session)
    # Issue #102: one end per cycle (service_end_cycles); traffic that ran out earlier in the
    # same cycle already sent its notice, so the expiry adds no second one
    pending = (
        select(ServiceEndCycle.subscription_id)
        .where(
            ServiceEndCycle.subscription_id == Subscription.id,
            ServiceEndCycle.cycle_id == Subscription.confirmed_term_id,
        )
        .exists()
    )
    restricted = (
        select(SubscriptionRestriction.subscription_id)
        .where(
            SubscriptionRestriction.subscription_id == Subscription.id,
            SubscriptionRestriction.reason != "ROLLBACK",
        )
        .exists()
    )
    rows = list(
        session.scalars(
            select(Subscription)
            .where(
                Subscription.confirmed_term_id.is_not(None),
                Subscription.state.in_(("active", "expired")),
                Subscription.expiry_at <= at,
                Subscription.expiry_at > at - timedelta(days=7),
                ~pending,
                ~restricted,
            )
            .order_by(Subscription.expiry_at, Subscription.id)
            .limit(limit)
        )
    )
    for sub in rows:
        assert sub.confirmed_term_id is not None and sub.expiry_at is not None
        service_end.ended(session, sub, sub.confirmed_term_id, "expiry", sub.expiry_at, at=at)
    return len(rows)


def _evaluate_one(session: Session, subscription_id: UUID) -> bool:
    """Alerts plus the evaluation marker; True when an auto-renew preference exists.

    Without a preference auto-renew has nothing to evaluate, so its own global-lock
    transaction is skipped (P5-X08)."""
    pipeline_lock(session)
    marker = session.get(SubscriptionEvaluation, subscription_id)
    if marker is None:
        marker = SubscriptionEvaluation(subscription_id=subscription_id)
        session.add(marker)
    evaluate_alerts(session, subscription_id)
    marker.evaluated_at = now(session)
    return session.get(AutoRenewPreference, subscription_id) is not None


async def evaluate_fresh(engine: Engine, subscription_id: UUID, factory: "AdapterFactory") -> None:
    """Right after a verified poll: usage alerts and auto-renew traffic triggers accept only
    observations inside the unchanged 120-second freshness window, so evaluate now."""
    from flexvpn.auto_renew import process

    def evaluate() -> bool:
        with Session(engine) as session, session.begin():
            sub = session.get(Subscription, subscription_id)
            if sub is None or sub.kind != "paid" or sub.state != "active":
                return False
            return _evaluate_one(session, subscription_id)

    if await asyncio.to_thread(evaluate):
        await process(engine, subscription_id, factory)


def maintenance(engine: Engine, *, limit: int = 100) -> int:
    """Oldest evaluated first prevents a fixed first-page starvation on later runs.

    Only active services can raise alerts; other states matter only for an auto-renew
    preference, so services with neither are skipped instead of taking the global lock."""
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("Batch size must be between 1 and 500")
    preference = (
        select(AutoRenewPreference.subscription_id)
        .where(AutoRenewPreference.subscription_id == Subscription.id)
        .exists()
    )
    with Session(engine) as session:
        ids = list(
            session.scalars(
                select(Subscription.id)
                .outerjoin(
                    SubscriptionEvaluation,
                    SubscriptionEvaluation.subscription_id == Subscription.id,
                )
                .where(Subscription.kind == "paid", (Subscription.state == "active") | preference)
                .order_by(SubscriptionEvaluation.evaluated_at.asc().nullsfirst(), Subscription.id)
                .limit(limit)
            )
        )
    from flexvpn import service_end

    # Each step and each service fails on its own: one fault never stops the others' notices.
    try:
        with Session(engine) as session, session.begin():
            expiry_notices(session)
    except Exception:
        logger.exception("Expiry notices failed")
    try:
        # Issue #102: reminders, cancellations after a renewal, backlog ends and removals
        service_end.run(engine)
    except Exception:
        logger.exception("Service end round failed")
    from flexvpn.auto_renew import process
    from flexvpn.provisioning import runtime_adapter

    for subscription_id in ids:
        try:
            with Session(engine) as session, session.begin():
                renewable = _evaluate_one(session, subscription_id)
            if renewable:
                asyncio.run(process(engine, subscription_id, runtime_adapter))
        except Exception:
            logger.exception("Subscription %s evaluation failed", subscription_id)
            _mark_evaluated(engine, subscription_id)
    return len(ids)


def _mark_evaluated(engine: Engine, subscription_id: UUID) -> None:
    """A service whose evaluation failed moves to the back of the queue (retried next time
    round), so it never takes the first place of every run."""
    try:
        with Session(engine) as session, session.begin():
            marker = session.get(SubscriptionEvaluation, subscription_id)
            if marker is None:
                marker = SubscriptionEvaluation(subscription_id=subscription_id)
                session.add(marker)
            marker.evaluated_at = now(session)
    except Exception:
        logger.exception("Subscription %s evaluation marker failed", subscription_id)
