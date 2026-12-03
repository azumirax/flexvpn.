"""Transaction-bound domain intent/history. No provider I/O or public activation path."""

import re
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from flexvpn.access import PermissionCode
from flexvpn.admin_sessions import AdminActor, require_admin_scope
from flexvpn.audit import AuditAction, AuditTarget
from flexvpn.models import (
    ManualService,
    ProductProviderMapping,
    ProductVersion,
    ProviderBinding,
    ProviderGroup,
    ProviderOperation,
    ProviderOperationEvent,
    RenewalRollback,
    Subscription,
    SubscriptionEvent,
    SubscriptionRestriction,
    SubscriptionTerm,
    UsageSnapshot,
    User,
)
from flexvpn.provider_config import audit, enabled_group, resolve_mapping
from flexvpn.providers.base import (
    VerifiedFirstConnection,
    VerifiedOperationSuccess,
    VerifiedUsageObservation,
)


class SubscriptionKind(StrEnum):
    PAID = "paid"
    TRIAL = "trial"


class SubscriptionState(StrEnum):
    PROVISIONING = "provisioning"
    ON_HOLD = "on_hold"
    ACTIVE = "active"
    EXPIRED = "expired"
    DISABLED = "disabled"
    ERROR = "error"


class OperationStatus(StrEnum):
    REFUNDED = "refunded"
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    UNCERTAIN = "uncertain"


def _transaction(session: Session) -> None:
    if not session.in_transaction():
        raise ValueError("Subscription work requires a caller-owned transaction")


def _time(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timezone-aware timestamp required")
    value = value.astimezone(UTC)
    if value > datetime.now(UTC):
        raise ValueError("Observation/effective time cannot be in the future")
    return value


def _ref(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 200:
        raise ValueError("Opaque evidence reference required")
    return value


def assert_service_available(session: Session, subscription_id: UUID) -> None:
    """A restricted service (deleted, removed, or refunded before refunds were withdrawn) takes
    no new work; a kept earlier entitlement (`ROLLBACK`, historical) only while it lasts."""
    from flexvpn.sms_config import now

    restriction = session.get(SubscriptionRestriction, subscription_id, populate_existing=True)
    if restriction and (restriction.reason != "ROLLBACK" or restriction.remaining_bytes == 0):
        raise ValueError("Service unavailable")
    if restriction and restriction.reason == "ROLLBACK":
        sub = session.get(Subscription, subscription_id, populate_existing=True)
        if (
            sub is None
            or sub.state != "active"
            or sub.expiry_at is None
            or sub.expiry_at <= now(session)
        ):
            raise ValueError("Restored entitlement expired")


def assert_fulfillable(
    session: Session, source_ref: UUID, *, check_beneficiary: bool = True
) -> None:
    """Call before intent creation, dispatch and accepting provider success. An order refunded
    before refunds were withdrawn (historical record) is never delivered."""
    from flexvpn.models import RefundCase, ServiceOrder
    from flexvpn.sms_config import pipeline_lock

    pipeline_lock(session)
    case = session.scalar(select(RefundCase).where(RefundCase.order_id == source_ref))
    if case and case.state != "REJECTED":
        raise ValueError("Refund fences fulfillment")
    order = session.get(ServiceOrder, source_ref)
    if check_beneficiary and order and order.purchaser_user_id != order.beneficiary_user_id:
        from flexvpn.gifts import recipient_available

        if not recipient_available(session, order.beneficiary_user_id):
            raise ValueError("Gift delivery unavailable; non-delivery review required")


def _bytes(value: int, *, positive: bool = False) -> int:
    if type(value) is not int or not (1 if positive else 0) <= value <= 2**63 - 1:
        raise ValueError("Invalid traffic entitlement")
    return value


def _subscription(session: Session, subscription_id: UUID) -> Subscription:
    _transaction(session)
    from flexvpn.sms_config import pipeline_lock

    pipeline_lock(session)
    assert_service_available(session, subscription_id)
    subscription = session.scalar(
        select(Subscription)
        .where(Subscription.id == subscription_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if subscription is None:
        raise LookupError("Subscription not found")
    return subscription


def _user(session: Session, user_id: UUID) -> None:
    from flexvpn.sms_config import pipeline_lock

    pipeline_lock(session)
    user = session.scalar(
        select(User)
        .where(User.id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if user is None or not user.is_active:
        raise ValueError("Active user required")


def _unresolved(session: Session, subscription_id: UUID) -> None:
    from flexvpn.models import RefundCase

    if (
        session.scalar(
            select(ProviderOperation.id).where(
                ~ProviderOperation.business_key.in_(
                    select(RefundCase.order_id).where(
                        RefundCase.state.in_(["COMPLETED", "BANK_PAYOUT_PENDING"])
                    )
                ),
                ProviderOperation.subscription_id == subscription_id,
                ProviderOperation.status.in_(
                    [OperationStatus.PENDING, OperationStatus.RUNNING, OperationStatus.UNCERTAIN]
                ),
            )
        )
        is not None
    ):
        raise ValueError("Unresolved provider operation; reconcile before new work")


def _business_key(session: Session, key: UUID) -> None:
    if not isinstance(key, UUID):
        raise TypeError("Durable business operation UUID required")
    if session.scalar(select(ProviderOperation.id).where(ProviderOperation.business_key == key)):
        raise ValueError("Business operation identity already used")


def validate_transition(current: SubscriptionState | str, target: SubscriptionState | str) -> None:
    allowed = {
        SubscriptionState.PROVISIONING: {SubscriptionState.ON_HOLD, SubscriptionState.ERROR},
        SubscriptionState.ON_HOLD: {SubscriptionState.ACTIVE, SubscriptionState.DISABLED},
        SubscriptionState.ACTIVE: {SubscriptionState.EXPIRED, SubscriptionState.DISABLED},
        SubscriptionState.EXPIRED: {SubscriptionState.DISABLED},
        SubscriptionState.ERROR: {SubscriptionState.DISABLED},
        SubscriptionState.DISABLED: {
            SubscriptionState.ON_HOLD,
            SubscriptionState.ACTIVE,
            SubscriptionState.EXPIRED,
        },
    }
    if target not in allowed[SubscriptionState(current)]:
        raise ValueError("Invalid subscription state transition")


def _transition(
    session: Session,
    subscription: Subscription,
    target: SubscriptionState,
    effective_at: datetime,
    evidence_ref: str,
) -> None:
    validate_transition(subscription.state, target)
    subscription.state = target.value
    session.add(
        SubscriptionEvent(
            subscription_id=subscription.id,
            state=target.value,
            effective_at=effective_at,
            evidence_ref=_ref(evidence_ref),
        )
    )


def _operation_event(session: Session, operation: ProviderOperation) -> None:
    session.add(
        ProviderOperationEvent(
            operation_id=operation.id,
            status=operation.status,
            evidence_ref=operation.evidence_ref,
            error_code=operation.error_code,
        )
    )


def _create_grant(
    session: Session,
    *,
    user_id: UUID,
    kind: SubscriptionKind,
    group_id: UUID,
    traffic_bytes: int,
    duration_days: int | None = None,
    duration_seconds: int | None = None,
    grant_kind: str | None = None,
    source_ref: UUID,
    product_version_id: UUID | None = None,
    mapping_id: UUID | None = None,
) -> Subscription:
    assert_fulfillable(session, source_ref)
    _business_key(session, source_ref)
    group = enabled_group(session, group_id)
    now = datetime.now(UTC)
    subscription = Subscription(
        user_id=user_id,
        kind=kind.value,
        state=SubscriptionState.PROVISIONING.value,
        provider_connection_id=group.provider_connection_id,
        provider_group_id=group.id,
    )
    session.add(subscription)
    session.flush()
    if (duration_days is None) == (duration_seconds is None):
        raise ValueError("Exactly one duration input required")
    seconds = duration_seconds if duration_seconds is not None else duration_days * 86400  # type: ignore[operator]
    term = SubscriptionTerm(
        subscription_id=subscription.id,
        grant_kind=grant_kind or ("trial" if kind == SubscriptionKind.TRIAL else "initial"),
        source_ref=source_ref,
        product_version_id=product_version_id,
        mapping_id=mapping_id,
        traffic_bytes=traffic_bytes,
        duration_seconds=seconds,
        carried_bytes=0,
        resulting_bytes=traffic_bytes,
        effective_at=now,
    )
    session.add(term)
    session.flush()
    operation = ProviderOperation(
        business_key=source_ref,
        subscription_id=subscription.id,
        operation_type="provision",
        term_id=term.id,
        status=OperationStatus.PENDING.value,
    )
    session.add(operation)
    session.flush()
    _operation_event(session, operation)
    session.add(
        SubscriptionEvent(
            subscription_id=subscription.id,
            state=subscription.state,
            effective_at=now,
            evidence_ref=str(source_ref),
        )
    )
    session.flush()
    return subscription


def prepare_paid_subscription(
    session: Session, *, user_id: UUID, product_id: UUID, source_ref: UUID
) -> Subscription:
    """Internal future fulfillment primitive; it does not provision or activate."""
    _transaction(session)
    assert_fulfillable(session, source_ref)
    _user(session, user_id)
    version, mapping, group = _order_mapping(session, source_ref, product_id, user_id=user_id)
    return _create_grant(
        session,
        user_id=user_id,
        kind=SubscriptionKind.PAID,
        group_id=group.id,
        traffic_bytes=version.traffic_bytes,
        duration_days=version.duration_days,
        source_ref=source_ref,
        product_version_id=version.id,
        mapping_id=mapping.id,
    )


def calculate_renewal(
    *, remaining_bytes: int, traffic_bytes: int, duration_days: int, effective_at: datetime
) -> tuple[int, datetime]:
    remaining_bytes, traffic_bytes = _bytes(remaining_bytes), _bytes(traffic_bytes, positive=True)
    if type(duration_days) is not int or not 0 < duration_days < 2**31:
        raise ValueError("Invalid duration entitlement")
    effective_at = _time(effective_at)
    try:
        expiry_at = effective_at + timedelta(days=duration_days)
    except OverflowError:
        raise ValueError("Duration exceeds supported timestamp range") from None
    return _bytes(remaining_bytes + traffic_bytes, positive=True), expiry_at


def latest_usage(session: Session, subscription_id: UUID) -> UsageSnapshot | None:
    return session.scalar(
        select(UsageSnapshot)
        .where(UsageSnapshot.subscription_id == subscription_id)
        .order_by(
            UsageSnapshot.observed_at.desc(),
            UsageSnapshot.recorded_at.desc(),
            UsageSnapshot.id.desc(),
        )
        .limit(1)
    )


def prepare_renewal(
    session: Session,
    *,
    subscription_id: UUID,
    product_id: UUID,
    source_ref: UUID,
    effective_at: datetime,
) -> ProviderOperation:
    """Freeze an intent based on confirmed usage; adapter must reconcile usage races.

    No confirmation/expiry change occurs here. on_hold/expired provider-backed renewal
    and counter translation are deliberately pending.
    """
    assert_fulfillable(session, source_ref)
    subscription = _subscription(session, subscription_id)
    effective_at = _time(effective_at)
    if (
        subscription.state != SubscriptionState.ACTIVE
        or subscription.activation_at is None
        or subscription.expiry_at is None
        or subscription.expiry_at <= effective_at
        or subscription.expiry_at <= datetime.now(UTC)
    ):
        raise ValueError("Only currently active renewal intent is supported; other cases pending")
    _unresolved(session, subscription_id)
    _business_key(session, source_ref)
    snapshot = latest_usage(session, subscription_id)
    term = session.get(SubscriptionTerm, subscription.confirmed_term_id)
    if (
        snapshot is None
        or subscription.sync_status != "fresh"
        or term is None
        or snapshot.observed_at > effective_at
        or snapshot.fresh_until < effective_at
        or snapshot.observed_at < max(term.effective_at, subscription.activation_at)
    ):
        raise ValueError("Fresh confirmed usage since the current grant/activation required")
    restriction = session.get(SubscriptionRestriction, subscription_id)
    if (
        restriction
        and restriction.reason == "ROLLBACK"
        and (
            restriction.remaining_bytes is None
            or snapshot.remaining_bytes > restriction.remaining_bytes
        )
    ):
        raise ValueError("Provider must reconcile restored entitlement first")
    version, mapping, group = _order_mapping(
        session,
        source_ref,
        product_id,
        user_id=subscription.user_id,
        target_subscription_id=subscription.id,
    )
    if group.id != subscription.provider_group_id:
        raise ValueError("Provider/group migration during renewal is pending")
    total, expiry = calculate_renewal(
        remaining_bytes=snapshot.remaining_bytes,
        traffic_bytes=version.traffic_bytes,
        duration_days=version.duration_days,
        effective_at=effective_at,
    )
    renewal = SubscriptionTerm(
        subscription_id=subscription.id,
        grant_kind="renewal",
        source_ref=source_ref,
        product_version_id=version.id,
        mapping_id=mapping.id,
        usage_snapshot_id=snapshot.id,
        traffic_bytes=version.traffic_bytes,
        duration_days=version.duration_days,
        validity_start="renewal",
        carried_bytes=snapshot.remaining_bytes,
        resulting_bytes=total,
        effective_at=effective_at,
        intended_expiry_at=expiry,
    )
    session.add(renewal)
    session.flush()
    assert subscription.confirmed_term_id is not None and subscription.expiry_at is not None
    session.add(
        RenewalRollback(
            term_id=renewal.id,
            previous_term_id=subscription.confirmed_term_id,
            previous_expiry_at=subscription.expiry_at,
            previous_activation_at=subscription.activation_at,
            previous_state=subscription.state,
            remaining_bytes=snapshot.remaining_bytes,
            usage_snapshot_id=snapshot.id,
        )
    )
    operation = ProviderOperation(
        business_key=source_ref,
        subscription_id=subscription_id,
        operation_type="renew",
        term_id=renewal.id,
        status="pending",
    )
    session.add(operation)
    session.flush()
    _operation_event(session, operation)
    session.flush()
    return operation


def apply_verified_first_connection(
    session: Session, evidence: VerifiedFirstConnection
) -> Subscription:
    if not isinstance(evidence, VerifiedFirstConnection):
        raise TypeError("Verified internal VPN-use evidence required")
    when, reference = _time(evidence.connected_at), _ref(evidence.evidence_ref)
    subscription = _subscription(session, evidence.subscription_id)
    if (
        subscription.provider_connection_id != evidence.provider_connection_id
        or subscription.provider_account_id != evidence.external_id
    ):
        raise ValueError("Provider observation does not match subscription account")
    if subscription.state != SubscriptionState.ON_HOLD:
        raise ValueError("Invalid subscription state transition: first activation requires On Hold")
    validate_transition(subscription.state, SubscriptionState.ACTIVE)
    term = session.get(SubscriptionTerm, subscription.confirmed_term_id)
    if term is None or when < term.effective_at:
        raise ValueError("Confirmed applicable duration entitlement required")
    if session.get(ProviderBinding, subscription.id) is not None:
        expiry = evidence.provider_expires_at
        if expiry is None or expiry.tzinfo is None or expiry <= when:
            raise ValueError(
                "Reliable provider-confirmed expiry required; owner clarification needed"
            )
    else:
        # Historical trusted domain integrations retain their established calculation.
        if term.duration_seconds is None:
            raise ValueError("Confirmed applicable duration entitlement required")
        expiry = when + timedelta(seconds=term.duration_seconds)
    subscription.activation_at, subscription.expiry_at = when, expiry
    _transition(session, subscription, SubscriptionState.ACTIVE, when, reference)
    session.flush()
    return subscription


def append_verified_usage(session: Session, evidence: VerifiedUsageObservation) -> UsageSnapshot:
    if not isinstance(evidence, VerifiedUsageObservation):
        raise TypeError("Verified internal usage evidence required")
    observed_at, reference = _time(evidence.observed_at), _ref(evidence.evidence_ref)
    if evidence.fresh_until.tzinfo is None or evidence.fresh_until < observed_at:
        raise ValueError("Invalid observation freshness")
    subscription = _subscription(session, evidence.subscription_id)
    if (
        subscription.provider_connection_id != evidence.provider_connection_id
        or subscription.provider_account_id != evidence.external_id
    ):
        raise ValueError("Provider observation does not match subscription account")
    snapshot = UsageSnapshot(
        subscription_id=subscription.id,
        remaining_bytes=_bytes(evidence.remaining_bytes),
        used_bytes=None if evidence.used_bytes is None else _bytes(evidence.used_bytes),
        observed_at=observed_at,
        recorded_at=datetime.now(UTC),
        fresh_until=evidence.fresh_until,
        observation_ref=reference,
    )
    session.add(snapshot)
    session.flush()
    if subscription.last_synced_at is None or observed_at > subscription.last_synced_at:
        subscription.last_synced_at = observed_at
        subscription.sync_status = "fresh" if evidence.fresh_until >= datetime.now(UTC) else "stale"
        subscription.last_error_code = None
    session.flush()
    return snapshot


def mark_sync_problem(
    session: Session, subscription_id: UUID, *, error_code: str | None = None
) -> None:
    subscription = _subscription(session, subscription_id)
    if error_code is not None and re.fullmatch(r"[a-z][a-z0-9_.-]{0,63}", error_code) is None:
        raise ValueError("Sanitized error code required")
    subscription.sync_status = "error" if error_code else "stale"
    subscription.last_error_code = error_code
    session.flush()


def _locked_operation(
    session: Session, operation_id: UUID, *, check_beneficiary: bool = True
) -> tuple[Subscription, ProviderOperation]:
    _transaction(session)
    reference = session.get(ProviderOperation, operation_id)
    if reference is None:
        raise LookupError("Provider operation not found")
    assert_fulfillable(session, reference.business_key, check_beneficiary=check_beneficiary)
    subscription = _subscription(session, reference.subscription_id)
    operation = session.scalar(
        select(ProviderOperation)
        .where(ProviderOperation.id == operation_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    assert operation is not None
    return subscription, operation


def start_operation(session: Session, operation_id: UUID) -> ProviderOperation:
    subscription, operation = _locked_operation(session, operation_id)
    if operation.status != OperationStatus.PENDING:
        raise ValueError("Only pending work can start; uncertain work must reconcile")
    enabled_group(session, subscription.provider_group_id)
    operation.status, operation.started_at = OperationStatus.RUNNING.value, datetime.now(UTC)
    _operation_event(session, operation)
    session.flush()
    return operation


def record_operation_problem(
    session: Session,
    operation_id: UUID,
    *,
    status: OperationStatus,
    evidence_ref: str,
    error_code: str,
    reconciled: bool = False,
) -> None:
    subscription, operation = _locked_operation(session, operation_id, check_beneficiary=False)
    if status not in {OperationStatus.FAILED, OperationStatus.UNCERTAIN}:
        raise ValueError("Only confirmed failure or uncertain outcome accepted here")
    if operation.status != OperationStatus.RUNNING and not (
        operation.status == OperationStatus.UNCERTAIN
        and status == OperationStatus.FAILED
        and reconciled
    ):
        raise ValueError("Outcome requires running work or explicit reconciliation")
    if re.fullmatch(r"[a-z][a-z0-9_.-]{0,63}", error_code) is None:
        raise ValueError("Sanitized error code required")
    operation.evidence_ref, operation.error_code = _ref(evidence_ref), error_code
    if operation.operation_type == "provision" and status == OperationStatus.FAILED:
        _transition(session, subscription, SubscriptionState.ERROR, datetime.now(UTC), evidence_ref)
    operation.status = status.value
    operation.completed_at = datetime.now(UTC) if status == OperationStatus.FAILED else None
    _operation_event(session, operation)
    session.flush()


def apply_verified_operation_success(session: Session, evidence: VerifiedOperationSuccess) -> None:
    if not isinstance(evidence, VerifiedOperationSuccess):
        raise TypeError("Verified internal operation evidence required")
    when, reference = _time(evidence.observed_at), _ref(evidence.evidence_ref)
    subscription, operation = _locked_operation(session, evidence.operation_id)
    if operation.status != OperationStatus.RUNNING and not (
        operation.status == OperationStatus.UNCERTAIN and evidence.reconciled
    ):
        raise ValueError("Success requires running work or explicit reconciliation")
    if (
        subscription.provider_connection_id != evidence.provider_connection_id
        or operation.started_at is None
        or when < operation.started_at
    ):
        raise ValueError("Observation does not match provider operation")
    external_id = _ref(evidence.external_id)
    if (
        subscription.provider_account_id is not None
        and subscription.provider_account_id != external_id
    ):
        raise ValueError("Provider account is immutable once confirmed")
    term = session.get(SubscriptionTerm, operation.term_id) if operation.term_id else None
    from flexvpn.models import PaidMutationResult

    paid_result = session.get(PaidMutationResult, operation.id)
    if paid_result is not None:
        if (
            operation.operation_type not in ("renew", "enable")
            or str(paid_result.observation_id) != reference
        ):
            raise ValueError("Paid mutation requires matching read-back evidence")
        subscription.confirmed_term_id = paid_result.term_id
        subscription.state = paid_result.state
        subscription.activation_at = paid_result.activation_at
        subscription.expiry_at = paid_result.expiry_at
        subscription.sync_status = "stale"
        session.add(
            SubscriptionEvent(
                subscription_id=subscription.id,
                state=subscription.state,
                effective_at=when,
                evidence_ref=reference,
            )
        )
        # The database guard verifies the retained result while the operation is running.
        session.flush()
    elif operation.operation_type == "provision":
        validate_transition(subscription.state, SubscriptionState.ON_HOLD)
        if term is None:
            raise ValueError("Provisioning entitlement required")
        subscription.provider_account_id, subscription.confirmed_term_id = external_id, term.id
        _transition(session, subscription, SubscriptionState.ON_HOLD, when, reference)
        from flexvpn.outbox import enqueue

        if subscription.kind == SubscriptionKind.TRIAL:
            enqueue(
                session,
                event_type="customer.test_ready",
                aggregate_type="subscription",
                aggregate_id=subscription.id,
                payload={},
                deduplication_key=f"customer.test_ready.{subscription.id}",
            )
        elif (
            session.scalar(
                select(ManualService.id).where(ManualService.subscription_id == subscription.id)
            )
            is not None
        ):
            # Issue #95: an admin-granted service tells its customer once the panel confirmed it.
            enqueue(
                session,
                event_type="customer.manual_ready",
                aggregate_type="subscription",
                aggregate_id=subscription.id,
                payload={},
                deduplication_key=f"customer.manual_ready.{subscription.id}",
            )
    elif operation.operation_type == "renew":
        if (
            subscription.state != SubscriptionState.ACTIVE
            or term is None
            or term.intended_expiry_at is None
        ):
            raise ValueError("Only active renewal confirmation is supported")
        subscription.confirmed_term_id, subscription.expiry_at = term.id, term.intended_expiry_at
        # Old usage remains readable but cannot be reused for another additive intent.
        subscription.sync_status = "stale"
        restriction = session.get(SubscriptionRestriction, subscription.id)
        if restriction and restriction.reason == "ROLLBACK":
            session.delete(restriction)
        session.add(
            SubscriptionEvent(
                subscription_id=subscription.id,
                state=subscription.state,
                effective_at=term.effective_at,
                evidence_ref=reference,
            )
        )
    elif operation.operation_type == "rotate_link":
        # Credential-only change: state, term, traffic and validity are untouched.
        pass
    elif operation.operation_type == "enable":
        target = (
            SubscriptionState.ON_HOLD
            if subscription.expiry_at is None  # never activated; an added service may lack it
            else (
                SubscriptionState.EXPIRED
                if subscription.expiry_at and subscription.expiry_at <= when
                else SubscriptionState.ACTIVE
            )
        )
        _transition(session, subscription, target, when, reference)
    else:
        _transition(session, subscription, SubscriptionState.DISABLED, when, reference)
    from flexvpn.gifts import notify_gift

    notify_gift(session, operation.business_key, "delivered")
    operation.status, operation.completed_at = OperationStatus.SUCCEEDED.value, datetime.now(UTC)
    operation.evidence_ref, operation.error_code = reference, None
    _operation_event(session, operation)
    session.flush()


def request_disable(
    session: Session, actor: AdminActor, subscription_id: UUID, business_key: UUID
) -> ProviderOperation:
    """Audited intent only; the last confirmed state survives until verified success."""
    scope = require_admin_scope(session, actor, PermissionCode.SUBSCRIPTIONS_MANAGE)
    subscription = _subscription(session, subscription_id)
    scope.ensure(session, subscription.user_id)
    existing = session.scalar(
        select(ProviderOperation).where(ProviderOperation.business_key == business_key)
    )
    if existing:
        if existing.subscription_id != subscription_id or existing.operation_type != "disable":
            raise ValueError("Operation identity conflict")
        return existing
    validate_transition(subscription.state, SubscriptionState.DISABLED)
    _unresolved(session, subscription_id)
    _business_key(session, business_key)
    operation = ProviderOperation(
        subscription_id=subscription_id,
        business_key=business_key,
        operation_type="disable",
        status="pending",
    )
    session.add(operation)
    session.flush()
    _operation_event(session, operation)
    audit(
        session,
        actor,
        AuditAction.SUBSCRIPTION_DISABLE_REQUESTED,
        AuditTarget.SUBSCRIPTION,
        subscription_id,
    )
    from flexvpn.provisioning import queue_operation

    queue_operation(session, operation)
    return operation


def request_enable(
    session: Session, actor: AdminActor, subscription_id: UUID, business_key: UUID
) -> ProviderOperation:
    scope = require_admin_scope(session, actor, PermissionCode.SUBSCRIPTIONS_MANAGE)
    subscription = _subscription(session, subscription_id)
    scope.ensure(session, subscription.user_id)
    existing = session.scalar(
        select(ProviderOperation).where(ProviderOperation.business_key == business_key)
    )
    if existing:
        if existing.subscription_id != subscription_id or existing.operation_type != "enable":
            raise ValueError("Operation identity conflict")
        return existing
    if subscription.state != SubscriptionState.DISABLED:
        raise ValueError("Only disabled services can be re-enabled")
    _unresolved(session, subscription_id)
    operation = ProviderOperation(
        subscription_id=subscription_id,
        business_key=business_key,
        operation_type="enable",
        status="pending",
    )
    session.add(operation)
    session.flush()
    _operation_event(session, operation)
    audit(
        session,
        actor,
        AuditAction.SUBSCRIPTION_ENABLE_REQUESTED,
        AuditTarget.SUBSCRIPTION,
        subscription_id,
    )
    from flexvpn.provisioning import queue_operation

    queue_operation(session, operation)
    return operation


def expire_subscription(session: Session, subscription_id: UUID, *, effective_at: datetime) -> None:
    subscription = _subscription(session, subscription_id)
    when = _time(effective_at)
    _unresolved(session, subscription_id)
    if subscription.expiry_at is None or when < subscription.expiry_at:
        raise ValueError("Confirmed expiry has not elapsed")
    _transition(session, subscription, SubscriptionState.EXPIRED, when, "confirmed_expiry")
    session.flush()


def _order_mapping(
    session: Session,
    source_ref: UUID,
    product_id: UUID,
    *,
    user_id: UUID,
    target_subscription_id: UUID | None = None,
) -> tuple[ProductVersion, ProductProviderMapping, ProviderGroup]:
    """Use the paid order's immutable quote; a newer catalog price cannot change delivery."""
    from flexvpn.models import OrderProviderSelection, ServiceOrder

    order = session.get(ServiceOrder, source_ref)
    if order is None:
        return resolve_mapping(session, product_id)
    if (
        order.status != "paid"
        or order.beneficiary_user_id != user_id
        or order.product_id != product_id
        or order.target_subscription_id != target_subscription_id
    ):
        raise ValueError("Fulfillment must match paid order beneficiary and target")
    version = session.get(ProductVersion, order.product_version_id)
    selection = session.get(OrderProviderSelection, order.id)
    mapping = (
        session.get(ProductProviderMapping, selection.mapping_id)
        if selection
        else session.scalar(
            select(ProductProviderMapping)
            .where(
                ProductProviderMapping.product_version_id == order.product_version_id,
                ProductProviderMapping.enabled.is_(True),
            )
            .with_for_update()
        )
    )
    if version is None or mapping is None:
        raise ValueError("Frozen order provider mapping unavailable")
    if selection and (
        mapping.product_version_id != version.id
        or mapping.provider_group_id != selection.provider_group_id
        or mapping.profile_id != selection.profile_id
    ):
        raise ValueError("Frozen order provider selection conflict")
    return version, mapping, enabled_group(session, mapping.provider_group_id)
