"""Trusted cycle observations and bounded durable warning generation."""

import asyncio
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn.models import (
    AlertDelivery,
    Subscription,
    SubscriptionEvaluation,
    SubscriptionTerm,
    UsageSnapshot,
)
from flexvpn.outbox import enqueue
from flexvpn.paid_mutations import resulting_bytes
from flexvpn.renewal_settings import current
from flexvpn.sms_config import now, pipeline_lock
from flexvpn.subscriptions import latest_usage


def trusted_usage(
    session: Session, sub: Subscription, term: SubscriptionTerm
) -> UsageSnapshot | None:
    usage = latest_usage(session, sub.id)
    at = now(session)
    if (
        usage is None
        or sub.sync_status != "fresh"
        or sub.activation_at is None
        or usage.observed_at < max(term.effective_at, sub.activation_at)
        or not usage.observed_at <= at <= usage.fresh_until
        or not 0 <= usage.remaining_bytes <= resulting_bytes(session, term)
    ):
        return None
    return usage


def evaluate_alerts(session: Session, subscription_id: UUID) -> int:
    from flexvpn.auto_renew import _eligible, _subscription

    sub = _subscription(session, subscription_id)
    if not _eligible(session, sub):
        return 0
    term = session.get(SubscriptionTerm, sub.confirmed_term_id)
    assert term is not None and sub.expiry_at is not None
    config = current(session)[1].alerts
    usage = trusted_usage(session, sub, term)
    history = list(session.scalars(select(AlertDelivery).where(AlertDelivery.cycle_id == term.id)))
    used_thresholds = [d.threshold for d in history if d.kind == "usage"]
    time_thresholds = [d.threshold for d in history if d.kind == "time"]
    chosen: list[tuple[str, int]] = []
    if usage:
        entitlement = resulting_bytes(session, term)
        crossed = [
            t.percentage
            for t in config.usage
            if t.enabled
            and (entitlement - usage.remaining_bytes) * 100 >= t.percentage * entitlement
        ]
        if crossed and max(crossed) > max(used_thresholds, default=0):
            chosen.append(("usage", max(crossed)))
    seconds = (sub.expiry_at - now(session)).total_seconds()
    crossed_time = [t.seconds for t in config.time if t.enabled and seconds <= t.seconds]
    if crossed_time and (not time_thresholds or min(crossed_time) < min(time_thresholds)):
        chosen.append(("time", min(crossed_time)))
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


def maintenance(engine: Engine, *, limit: int = 100) -> int:
    """Oldest evaluated first prevents a fixed first-page starvation on later runs."""
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("Batch size must be between 1 and 500")
    with Session(engine) as session:
        ids = list(
            session.scalars(
                select(Subscription.id)
                .outerjoin(
                    SubscriptionEvaluation,
                    SubscriptionEvaluation.subscription_id == Subscription.id,
                )
                .where(Subscription.kind == "paid")
                .order_by(SubscriptionEvaluation.evaluated_at.asc().nullsfirst(), Subscription.id)
                .limit(limit)
            )
        )
    from flexvpn.auto_renew import process
    from flexvpn.provisioning import runtime_adapter

    for subscription_id in ids:
        with Session(engine) as session, session.begin():
            pipeline_lock(session)
            marker = session.get(SubscriptionEvaluation, subscription_id)
            if marker is None:
                marker = SubscriptionEvaluation(subscription_id=subscription_id)
                session.add(marker)
            evaluate_alerts(session, subscription_id)
            marker.evaluated_at = now(session)
        asyncio.run(process(engine, subscription_id, runtime_adapter))
    return len(ids)
