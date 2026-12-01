"""Reconciled paid mutations, including at-most-once next-plan activation dispatch."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn.models import (
    PaidMutationDispatch,
    PaidMutationResult,
    PaidProviderIntent,
    PaidRenewalReplan,
    ProviderBinding,
    ProviderConnection,
    ProviderObservation,
    ProviderOperation,
    ProviderPoll,
    RenewalRollback,
    ServiceOrder,
    Subscription,
    SubscriptionTerm,
)
from flexvpn.paid_provider_contract import (
    ReenableIntent,
    RenewalIntent,
    plan_reenable,
    plan_renewal,
    staged_reenable_matches,
    verify_reenable,
    verify_renewal,
)
from flexvpn.provider_compatibility import require_writable
from flexvpn.providers.base import (
    AccountReading,
    ProviderAccountSnapshot,
    ProviderError,
    VerifiedUsageObservation,
    account_reading,
)
from flexvpn.providers.base import ProviderErrorCode as Code
from flexvpn.providers.pasarguard import PasarGuardAdapter


def pending_reenable(session: Session, sub: Subscription) -> bool:
    term = session.get(SubscriptionTerm, sub.confirmed_term_id)
    return bool(
        term is not None
        and term.validity_start == "re_enable"
        and session.scalar(
            select(PaidMutationResult.operation_id)
            .join(PaidProviderIntent)
            .where(PaidProviderIntent.term_id == term.id, PaidProviderIntent.kind == "re_enable")
        )
        is None
    )


def affected_later_reenable(session: Session, sub: Subscription) -> bool:
    """Durable proof of the approved affected chain; provider fields alone never opt in."""
    if sub.state != "disabled":
        return False
    rows = session.execute(
        select(PaidProviderIntent, PaidMutationResult, ProviderOperation)
        .join(PaidMutationResult)
        .join(ProviderOperation, ProviderOperation.id == PaidProviderIntent.operation_id)
        .join(RenewalRollback, RenewalRollback.term_id == PaidProviderIntent.term_id)
        .where(
            ProviderOperation.subscription_id == sub.id,
            ProviderOperation.operation_type == "enable",
            ProviderOperation.status == "succeeded",
            PaidProviderIntent.kind == "re_enable",
            PaidMutationResult.state == "active",
            RenewalRollback.previous_state == "disabled",
            RenewalRollback.previous_activation_at.is_(None),
            RenewalRollback.previous_expiry_at.is_(None),
        )
    )
    for intent_row, result, operation in rows:
        intent = ReenableIntent.model_validate(intent_row.payload)
        if intent.retained_on_hold_duration is None or result.activation_at is None:
            continue
        never_used = session.scalar(
            select(ProviderObservation.id).where(
                ProviderObservation.subscription_id == sub.id,
                ProviderObservation.state == "on_hold",
                ProviderObservation.used_bytes == 0,
                ProviderObservation.lifetime_bytes == 0,
                ProviderObservation.observed_traffic_at.is_(None),
                ProviderObservation.expires_at.is_(None),
                ProviderObservation.observed_at < intent.observed_at,
            )
        )
        later_disable = session.scalar(
            select(ProviderOperation.id).where(
                ProviderOperation.subscription_id == sub.id,
                ProviderOperation.operation_type == "disable",
                ProviderOperation.status == "succeeded",
                ProviderOperation.started_at > operation.completed_at,
            )
        )
        if never_used is not None and later_disable is not None:
            return True
    return False


def _dispatch(engine: Engine, operation: ProviderOperation, action: str) -> datetime:
    from flexvpn.subscriptions import _locked_operation

    with Session(engine) as session, session.begin():
        _locked_operation(session, operation.id)
        existing = session.get(PaidMutationDispatch, (operation.id, action))
        if existing is not None:
            return existing.dispatched_at
        row = PaidMutationDispatch(operation_id=operation.id, action=action)
        session.add(row)
        session.flush()
        return row.dispatched_at


def renewal_intent(session: Session, operation_id: UUID) -> RenewalIntent:
    revision = session.get(PaidRenewalReplan, operation_id)
    original = session.get(PaidProviderIntent, operation_id)
    if original is None or original.kind != "renew":
        raise ProviderError(Code.UNSUPPORTED)
    return RenewalIntent.model_validate(revision.payload if revision else original.payload)


def renewal_rollback(session: Session, term_id: UUID) -> PaidRenewalReplan | RenewalRollback | None:
    return session.scalar(
        select(PaidRenewalReplan).where(PaidRenewalReplan.term_id == term_id)
    ) or session.get(RenewalRollback, term_id)


def resulting_bytes(session: Session, term: SubscriptionTerm) -> int:
    revision = session.scalar(select(PaidRenewalReplan).where(PaidRenewalReplan.term_id == term.id))
    return (
        RenewalIntent.model_validate(revision.payload).resulting_bytes
        if revision is not None
        else term.resulting_bytes
    )


def _active_dispatch(
    engine: Engine,
    operation: ProviderOperation,
    binding: ProviderBinding,
    snapshot: ProviderAccountSnapshot | AccountReading,
    *,
    owned: Callable[[], None] | None = None,
    plan: Callable[..., RenewalIntent] | None = None,
) -> RenewalIntent:
    """Final pre-dispatch revision of an active renewal and its dispatch marker, committed
    together BEFORE the write. `owned`/`plan` default to the PasarGuard snapshot checks; the
    X-UI path passes its own ownership proof (already read) and planner on a neutral reading."""
    from flexvpn import subscriptions
    from flexvpn.paid_checkout import selected
    from flexvpn.provisioning import _observation, _owned, same_panel

    reading = account_reading(snapshot)
    with Session(engine) as session, session.begin():
        sub, current = subscriptions._locked_operation(session, operation.id)
        if session.get(PaidMutationDispatch, (operation.id, "renew")) is not None:
            raise ProviderError(Code.UNCERTAIN_MUTATION)
        original = renewal_intent(session, operation.id)
        order = session.get(ServiceOrder, current.business_key)
        term = session.get(SubscriptionTerm, current.term_id)
        rollback = session.get(RenewalRollback, current.term_id)
        try:
            if order is None or term is None or rollback is None:
                raise ValueError("Missing paid renewal evidence")
            selection = selected(session, order, lock=True)
            if owned is not None:
                owned()
            else:
                assert isinstance(snapshot, ProviderAccountSnapshot)
                _owned(snapshot, binding, sub.provider_account_id)
            if (
                not same_panel(
                    session,
                    session.get(ProviderConnection, selection.provider_connection_id),
                    binding.endpoint,
                )
                or selection.provider_connection_id != binding.provider_connection_id
                or selection.group_external_id != binding.group_external_id
                or reading.external_id != sub.provider_account_id
                or sub.state != "active"
                or reading.state != "active"
                or sub.confirmed_term_id != rollback.previous_term_id
                or reading.limit_bytes != original.previous_limit
                or reading.used_bytes < original.previous_used
                or reading.lifetime_used_bytes - reading.used_bytes
                != original.previous_lifetime - original.previous_used
                or original.purchased_bytes != order.traffic_bytes
                or original.duration_seconds != order.duration_days * 86400
            ):
                raise ValueError("Changed renewal evidence")
            planner: Callable[..., RenewalIntent] = plan if plan is not None else plan_renewal
            intent = planner(
                snapshot,
                purchased_bytes=order.traffic_bytes,
                duration_seconds=order.duration_days * 86400,
                waiting_duration_seconds=term.duration_seconds,
                now=datetime.now(UTC),
            )
        except (ValueError, ProviderError):
            raise ProviderError(Code.RENEWAL_MANUAL_REVIEW) from None
        observation = _observation(session, sub, reading)
        usage = subscriptions.append_verified_usage(
            session,
            VerifiedUsageObservation(
                sub.id,
                sub.provider_connection_id,
                reading.external_id,
                intent.carried_bytes,
                reading.observed_at,
                reading.observed_at + timedelta(seconds=120),
                str(observation.id),
                reading.used_bytes,
            ),
        )
        assert reading.expires_at is not None
        session.add(
            PaidRenewalReplan(
                operation_id=operation.id,
                term_id=term.id,
                observation_id=observation.id,
                usage_snapshot_id=usage.id,
                previous_term_id=rollback.previous_term_id,
                previous_expiry_at=reading.expires_at,
                previous_activation_at=sub.activation_at,
                previous_state="active",
                remaining_bytes=intent.carried_bytes,
                payload=intent.model_dump(mode="json"),
            )
        )
        session.flush()
        session.add(PaidMutationDispatch(operation_id=operation.id, action="renew"))
        session.flush()
        return intent


async def renew(
    engine: Engine,
    operation: ProviderOperation,
    binding: ProviderBinding,
    adapter: PasarGuardAdapter,
    snapshot: ProviderAccountSnapshot,
) -> ProviderAccountSnapshot:
    from flexvpn.provisioning import _fresh_group, _owned

    with Session(engine) as session:
        row = session.get(PaidProviderIntent, operation.id)
        if row is None or row.kind != "renew":
            raise ProviderError(Code.UNSUPPORTED)
        intent = renewal_intent(session, operation.id)
        dispatched = session.get(PaidMutationDispatch, (operation.id, "renew")) is not None
    if dispatched:
        # No additive recalculation: reconcile the exact frozen absolute limit and expiry.
        verify_renewal(intent, snapshot)
        return snapshot
    if intent.state == "active":
        await _fresh_group(adapter, binding)
        # Issue #83: only a capability with a recorded real failure on this connection is
        # refused, before any dispatch is recorded (nothing sent).
        require_writable(engine, binding.provider_connection_id, "modify")
        intent = _active_dispatch(engine, operation, binding, snapshot)
        await adapter.renew_account(
            snapshot.external_id,
            limit_bytes=intent.limit_bytes,
            state=intent.state,
            expires_at=intent.expires_at,
            duration_seconds=None,
        )
        result = await adapter.read_account(snapshot.external_id)
        _owned(result, binding, snapshot.external_id)
        verify_renewal(intent, result)
        return result
    if (
        snapshot.state != intent.previous_state
        or (
            intent.previous_state == "on_hold" and snapshot.usage.used_bytes != intent.previous_used
        )
        or snapshot.expires_at != intent.previous_expiry
        or snapshot.on_hold_duration_seconds != intent.previous_on_hold_duration
        or snapshot.usage.limit_bytes != intent.previous_limit
        or snapshot.usage.used_bytes < intent.previous_used
        or snapshot.usage.lifetime_used_bytes - snapshot.usage.used_bytes
        != intent.previous_lifetime - intent.previous_used
        or snapshot.next_plan is not None
        or not snapshot.next_plan_observed
    ):
        raise ProviderError(Code.CONFLICT)
    await _fresh_group(adapter, binding)
    require_writable(engine, binding.provider_connection_id, "modify")
    _dispatch(engine, operation, "renew")
    await adapter.renew_account(
        snapshot.external_id,
        limit_bytes=intent.limit_bytes,
        state=intent.state,
        expires_at=intent.expires_at,
        duration_seconds=intent.duration_seconds if intent.state == "on_hold" else None,
    )
    result = await adapter.read_account(snapshot.external_id)
    _owned(result, binding, snapshot.external_id)
    verify_renewal(intent, result)
    return result


async def reenable(
    engine: Engine,
    operation: ProviderOperation,
    binding: ProviderBinding,
    adapter: PasarGuardAdapter,
    snapshot: ProviderAccountSnapshot,
) -> ProviderAccountSnapshot:
    from flexvpn.provisioning import _fresh_group, _observation, _owned
    from flexvpn.subscriptions import _locked_operation

    with Session(engine) as session, session.begin():
        sub, _ = _locked_operation(session, operation.id)
        if sub.state != "disabled" or not pending_reenable(session, sub):
            raise ProviderError(Code.CONFLICT)
        row = session.get(PaidProviderIntent, operation.id)
        if row is None:
            term = session.get(SubscriptionTerm, sub.confirmed_term_id)
            if term is None or term.duration_seconds is None:
                raise ProviderError(Code.CONFLICT)  # an added term has no plan duration
            intent = plan_reenable(
                snapshot, duration_seconds=term.duration_seconds, now=datetime.now(UTC)
            )
            _observation(session, sub, snapshot)
            row = PaidProviderIntent(
                operation_id=operation.id,
                term_id=term.id,
                kind="re_enable",
                payload=intent.model_dump(mode="json"),
            )
            session.add(row)
            session.flush()
        intent = ReenableIntent.model_validate(row.payload)
        activation = session.get(PaidMutationDispatch, (operation.id, "activate"))
        staged = session.get(PaidMutationDispatch, (operation.id, "stage")) is not None
        dispatched_at = activation.dispatched_at if activation is not None else None
    if dispatched_at is not None:
        # A crash before the HTTP call is also uncertain: never repeat a reset to guess.
        verify_reenable(intent, snapshot, dispatched_at=dispatched_at)
        return snapshot
    if not staged:
        await _fresh_group(adapter, binding)
        require_writable(engine, binding.provider_connection_id, "next_plan", "activate_next")
        _dispatch(engine, operation, "stage")
        await adapter.stage_disabled_renewal_activation(
            snapshot.external_id,
            remaining_bytes=intent.remaining_bytes,
            duration_seconds=intent.duration_seconds,
        )
        snapshot = await adapter.read_account(snapshot.external_id)
        _owned(snapshot, binding)
    if not staged_reenable_matches(intent, snapshot):
        raise ProviderError(Code.UNCERTAIN_MUTATION)
    await _fresh_group(adapter, binding)
    require_writable(engine, binding.provider_connection_id, "activate_next")
    dispatched_at = _dispatch(engine, operation, "activate")
    await adapter.activate_disabled_renewal(snapshot.external_id)
    result = await adapter.read_account(snapshot.external_id)
    _owned(result, binding, snapshot.external_id)
    verify_reenable(intent, result, dispatched_at=dispatched_at)
    return result


def retain_result(
    session: Session,
    sub: Subscription,
    operation: ProviderOperation,
    snapshot: ProviderAccountSnapshot,
    observation: ProviderObservation,
) -> None:
    row = session.get(PaidProviderIntent, operation.id)
    if row is None:
        return
    if row.kind == "renew":
        intent = renewal_intent(session, operation.id)
        verify_renewal(intent, snapshot)
        activation = sub.activation_at if intent.state == "active" else None
    else:
        activation_intent = ReenableIntent.model_validate(row.payload)
        dispatch = session.get(PaidMutationDispatch, (operation.id, "activate"))
        if dispatch is None:
            raise ProviderError(Code.CONFLICT)
        activation = verify_reenable(
            activation_intent, snapshot, dispatched_at=dispatch.dispatched_at
        )
    session.add(
        PaidMutationResult(
            operation_id=operation.id,
            observation_id=observation.id,
            term_id=row.term_id,
            state=snapshot.state,
            activation_at=activation,
            expiry_at=snapshot.expires_at,
        )
    )
    poll = session.get(ProviderPoll, sub.id)
    if poll is not None and snapshot.state == "on_hold":
        poll.observed_activation_at = None
        poll.last_observed_at = snapshot.observed_at
    session.flush()


def confirmed_limit(session: Session, sub: Subscription) -> int:
    row = session.scalar(
        select(PaidProviderIntent)
        .join(PaidMutationResult)
        .join(ProviderOperation, ProviderOperation.id == PaidProviderIntent.operation_id)
        .where(PaidProviderIntent.term_id == sub.confirmed_term_id)
        .order_by(ProviderOperation.started_at.desc())
        .limit(1)
    )
    if row is not None:
        return (
            renewal_intent(session, row.operation_id).limit_bytes
            if row.kind == "renew"
            else ReenableIntent.model_validate(row.payload).remaining_bytes
        )
    term = session.get(SubscriptionTerm, sub.confirmed_term_id)
    if term is None:
        raise ProviderError(Code.CONFLICT)
    return term.resulting_bytes


def qualifying_cycle_usage(
    session: Session, sub: Subscription, snapshot: ProviderAccountSnapshot | AccountReading
) -> bool:
    """Renewed first use requires an increase beyond the confirmed new-cycle baseline."""
    reading = account_reading(snapshot)
    baseline = session.scalar(
        select(ProviderObservation)
        .join(PaidMutationResult, PaidMutationResult.observation_id == ProviderObservation.id)
        .where(PaidMutationResult.term_id == sub.confirmed_term_id)
        .order_by(ProviderObservation.observed_at.desc())
        .limit(1)
    )
    if baseline is None:
        term = session.get(SubscriptionTerm, sub.confirmed_term_id)
        return term is not None and term.grant_kind != "renewal" and reading.used_bytes > 0
    return bool(
        reading.used_bytes > baseline.used_bytes
        and reading.lifetime_used_bytes - reading.used_bytes
        == baseline.lifetime_bytes - baseline.used_bytes
        and reading.latest_traffic_at is not None
        and reading.latest_traffic_at >= baseline.observed_at
    )
