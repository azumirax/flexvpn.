"""Customer access-link rotation through the durable provider-operation pipeline.

PasarGuard v5.4.1 `POST /api/user/by-id/{id}/revoke_sub` sets `sub_revoked_at` and
regenerates every proxy credential; subscription tokens minted before `sub_revoked_at`
(at whole-second resolution, rounded up) stop resolving. FlexVPN persists only SHA-256
digests of the pre-dispatch credentials. The single dispatch is committed before the
call; any recovery reads the account and decides from credential digests plus unchanged
entitlement, never from a changed subscription URL and never by calling revoke_sub again.
"""

from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from flexvpn.idempotency import Outcome, execute_once
from flexvpn.identity import VerifiedCustomerPrincipal
from flexvpn.models import (
    LinkRotation,
    ProviderBinding,
    ProviderOperation,
    Subscription,
)
from flexvpn.outbox import enqueue
from flexvpn.providers.base import ProviderAccountSnapshot

CORE_CREDENTIALS = frozenset({"vmess", "vless", "trojan", "shadowsocks"})
DAILY_LIMIT = 3
REVIEW_AFTER = 5
UNRESOLVED = ("pending", "running", "uncertain")

Verdict = Literal["rotated", "unchanged", "ambiguous"]


class RotationUnavailable(ValueError):
    """Another provider operation is in progress or the daily limit was reached."""


def entitlement(snapshot: ProviderAccountSnapshot) -> dict[str, object]:
    return {
        "username": snapshot.username,
        "state": snapshot.state,
        "limit_bytes": snapshot.usage.limit_bytes,
        "expires_at": snapshot.expires_at.isoformat() if snapshot.expires_at else None,
        "group_ids": list(snapshot.group_ids),
        "on_hold_duration_seconds": snapshot.on_hold_duration_seconds,
        "reset_strategy": snapshot.usage.reset_strategy,
    }


def _same_entitlement(before: dict[str, object], after: dict[str, object]) -> bool:
    fixed = ("username", "limit_bytes", "group_ids", "on_hold_duration_seconds", "reset_strategy")
    if any(before.get(key) != after.get(key) for key in fixed):
        return False
    if before.get("expires_at") == after.get("expires_at"):
        return True
    # Real first use during the rotation window may start validity; nothing else may move it.
    return (
        before.get("state") == "on_hold"
        and before.get("expires_at") is None
        and after.get("state") == "active"
    )


def verdict(
    before_credentials: dict[str, str],
    before_entitlement: dict[str, object],
    after: ProviderAccountSnapshot,
) -> Verdict:
    """All core credentials replaced with entitlement intact is the only proof of rotation."""
    core = CORE_CREDENTIALS & before_credentials.keys()
    current = dict(after.credentials)
    if not core or not core <= current.keys():
        return "ambiguous"
    if not _same_entitlement(before_entitlement, entitlement(after)):
        return "ambiguous"
    changed = {name for name in core if current[name] != before_credentials[name]}
    if changed == core:
        return "rotated"
    if not changed:
        return "unchanged"
    return "ambiguous"


def request_rotation(
    session: Session, actor: VerifiedCustomerPrincipal, subscription_id: UUID, *, key: str
) -> UUID:
    """Owner-only durable intent; replays and concurrent requests resolve to one operation."""
    from flexvpn import subscriptions
    from flexvpn.provisioning import queue_operation
    from flexvpn.service_lifecycle import link_target

    target = link_target(session, actor, subscription_id)

    def effect() -> Outcome:
        sub = subscriptions._subscription(session, target.subscription_id)
        if sub.user_id != actor.user_id:
            raise LookupError("Service not found")
        unresolved = session.scalar(
            select(ProviderOperation).where(
                ProviderOperation.subscription_id == sub.id,
                ProviderOperation.status.in_(UNRESOLVED),
            )
        )
        if unresolved is not None:
            if unresolved.operation_type == "rotate_link":
                return Outcome("provider_operation", unresolved.id)
            raise RotationUnavailable("Provider operation in progress")
        recent = session.scalar(
            select(func.count())
            .select_from(LinkRotation)
            .where(
                LinkRotation.subscription_id == sub.id,
                LinkRotation.created_at > func.clock_timestamp() - timedelta(days=1),
            )
        )
        if (recent or 0) >= DAILY_LIMIT:
            raise RotationUnavailable("Daily rotation limit reached")
        if session.get(ProviderBinding, sub.id) is None:
            raise LookupError("Access link unavailable")
        operation = ProviderOperation(
            subscription_id=sub.id,
            business_key=uuid4(),
            operation_type="rotate_link",
            status="pending",
        )
        session.add(operation)
        session.flush()
        subscriptions._operation_event(session, operation)
        session.add(
            LinkRotation(operation_id=operation.id, subscription_id=sub.id, user_id=sub.user_id)
        )
        session.flush()
        queue_operation(session, operation)
        return Outcome("provider_operation", operation.id)

    return execute_once(
        session,
        scope=f"link.rotate.{actor.user_id}",
        key=key,
        request={"subscription_id": str(subscription_id)},
        effect=effect,
    ).result_id


def latest(session: Session, actor: VerifiedCustomerPrincipal, subscription_id: UUID) -> str | None:
    """Customer-visible status of the newest rotation for an owned service."""
    from flexvpn.identity import require_customer

    user_id = require_customer(session, actor)
    sub = session.get(Subscription, subscription_id)
    if sub is None or sub.user_id != user_id:
        raise LookupError("Service not found")
    return session.scalar(
        select(ProviderOperation.status)
        .join(LinkRotation, LinkRotation.operation_id == ProviderOperation.id)
        .where(LinkRotation.subscription_id == sub.id)
        .order_by(LinkRotation.created_at.desc())
        .limit(1)
    )


def record_baseline(
    session: Session, operation_id: UUID, snapshot: ProviderAccountSnapshot, at: datetime
) -> tuple[bool, tuple[dict[str, str], dict[str, object]]]:
    """Returns (dispatch_allowed, baseline). Dispatch is allowed only if no write was ever
    committed as sent; the baseline commit itself precedes the single provider call."""
    row = session.get(LinkRotation, operation_id, with_for_update=True, populate_existing=True)
    if row is None:
        raise LookupError("Link rotation not found")
    dispatch = row.dispatched_at is None
    if dispatch:
        row.before_credentials = dict(snapshot.credentials)
        row.before_entitlement = entitlement(snapshot)
        row.dispatched_at = at
        session.flush()
    assert row.before_credentials is not None and row.before_entitlement is not None
    return dispatch, (dict(row.before_credentials), dict(row.before_entitlement))


def note_ambiguous(session: Session, operation_id: UUID) -> None:
    row = session.get(LinkRotation, operation_id, with_for_update=True, populate_existing=True)
    if row is None:
        return
    row.reconcile_attempts += 1
    if row.reconcile_attempts >= REVIEW_AFTER and not row.review_notified:
        row.review_notified = True
        enqueue(
            session,
            event_type="provider.rotation_manual_review",
            aggregate_type="subscription",
            aggregate_id=row.subscription_id,
            payload={"subscription_id": str(row.subscription_id)},
            deduplication_key=f"rotation.review.{operation_id}",
        )


def notify(session: Session, operation: ProviderOperation, succeeded: bool) -> None:
    kind = "link_rotated" if succeeded else "link_rotation_failed"
    enqueue(
        session,
        event_type=f"subscription.{kind}",
        aggregate_type="subscription",
        aggregate_id=operation.subscription_id,
        payload={"operation_id": str(operation.id)},
        deduplication_key=f"subscription.{kind}.{operation.id}",
    )
