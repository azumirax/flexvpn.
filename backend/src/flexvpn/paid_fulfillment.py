"""Paid-order delivery; provider trouble never changes accepted financial history."""

import asyncio
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn import subscriptions
from flexvpn.models import (
    OrderProviderSelection,
    PaidFulfillment,
    PaidMutationResult,
    PaidProviderIntent,
    ProviderBinding,
    ProviderConnection,
    ProviderObservation,
    ProviderOperation,
    RenewalRollback,
    ServiceOrder,
    Subscription,
    SubscriptionTerm,
)
from flexvpn.outbox import Claim, claim_events, settle
from flexvpn.paid_provider_contract import RenewalIntent, plan_renewal
from flexvpn.payment_matching import notify
from flexvpn.providers.base import (
    AccountReading,
    ProviderAccountSnapshot,
    ProviderError,
    VerifiedUsageObservation,
    account_reading,
)
from flexvpn.provisioning import (
    AdapterFactory,
    OperationBusy,
    _execute_operation,
    _observation,
    _owned,
    runtime_adapter,
    same_panel,
)
from flexvpn.sms_config import pipeline_lock

logger = logging.getLogger(__name__)

DELAYED_MESSAGE = (
    "پرداختت با موفقیت ثبت شده، اما آماده‌سازی سرویس کمی بیشتر طول کشیده. "
    "نیازی به پرداخت دوباره نیست؛ سرویس در حال پیگیریه."
)
ON_HOLD_WARNING = (
    "دورهٔ جدید این سرویس هنوز شروع نشده. اگر الان تمدیدش کنی، "
    "فقط حجم بیشتری اضافه میشه و زمان سرویس تغییری نمی‌کنه."
)
DISABLED_WARNING = (
    "تمدید با موفقیت ثبت شد، اما سرویس هنوز غیرفعاله. "
    "برای بررسی و فعال‌سازی لطفاً با پشتیبانی در ارتباط باش."
)


def _accepted(session: Session, order_id: UUID) -> ServiceOrder:
    order = session.get(ServiceOrder, order_id, with_for_update=True, populate_existing=True)
    if order is None or order.status != "paid":
        raise ValueError("Accepted paid order required")
    return order


def _delivery(session: Session, order_id: UUID) -> PaidFulfillment:
    pipeline_lock(session)
    _accepted(session, order_id)
    row = session.get(PaidFulfillment, order_id, with_for_update=True, populate_existing=True)
    if row is None:
        row = PaidFulfillment(order_id=order_id)
        session.add(row)
        session.flush()
    return row


def _admin_notice(session: Session, order_id: UUID, kind: str) -> None:
    notify(
        session,
        f"provider.fulfillment_{kind}",
        order_id,
        f"paid.provider:{order_id}:{kind}",
        order_id=str(order_id),
        audience="owner_or_service_provider_managers",
        permission_any="subscriptions.manage,providers.manage",
    )


def record_problem(
    session: Session, order_id: UUID, *, definitive: bool = False, at: datetime | None = None
) -> bool:
    """Return True when normal retry processing has ended; retain all money and evidence."""
    row = _delivery(session, order_id)
    if row.state in ("delivered", "manual_review"):
        return True
    current = at or datetime.now(UTC)
    if row.first_problem_at is None:
        row.first_problem_at = current
        order = session.get(ServiceOrder, order_id)
        assert order is not None
        notify(
            session,
            "customer.fulfillment_delayed",
            order_id,
            f"paid.provider:{order_id}:customer_delayed",
            recipient_user_id=str(order.purchaser_user_id),
            text=DELAYED_MESSAGE,
        )
    elapsed = current - row.first_problem_at
    if elapsed >= timedelta(minutes=2):
        _admin_notice(session, order_id, "delayed")
    if definitive or elapsed >= timedelta(hours=1):
        row.state = "manual_review"
        _admin_notice(session, order_id, "manual_review")
        return True
    return False


def _prepare_renewal(
    session: Session,
    order: ServiceOrder,
    snapshot: ProviderAccountSnapshot | AccountReading,
    plan: Callable[..., RenewalIntent] = plan_renewal,
) -> ProviderOperation:
    """Term, rollback, operation and the absolute intent, committed BEFORE any write. `plan`
    is the panel's planner over the one shared policy (`paid_provider_contract`)."""
    assert order.target_subscription_id is not None
    reading = account_reading(snapshot)
    sub = subscriptions._subscription(session, order.target_subscription_id)
    subscriptions._unresolved(session, sub.id)
    subscriptions._business_key(session, order.id)
    current = session.get(SubscriptionTerm, sub.confirmed_term_id)
    if (
        current is None
        or sub.kind != "paid"
        or sub.state not in ("active", "on_hold", "expired", "disabled")
    ):
        raise ValueError("Confirmed paid service required")
    if (sub.state == "disabled") != (reading.state == "disabled"):
        raise ValueError("Disabled state must be reconciled first")
    version, mapping, group = subscriptions._order_mapping(
        session,
        order.id,
        order.product_id,
        user_id=sub.user_id,
        target_subscription_id=sub.id,
    )
    if group.id != sub.provider_group_id:
        raise ValueError("Paid renewal Group differs from the retained service")
    baseline = None
    if sub.state == "on_hold" and current.validity_start == "first_connection":
        baseline = session.scalar(
            select(ProviderObservation)
            .join(PaidMutationResult, PaidMutationResult.observation_id == ProviderObservation.id)
            .where(
                PaidMutationResult.term_id == current.id,
                PaidMutationResult.state == "on_hold",
                ProviderObservation.subscription_id == sub.id,
            )
        )
    at = datetime.now(UTC)
    intent = plan(
        snapshot,
        purchased_bytes=order.traffic_bytes,
        duration_seconds=order.duration_days * 86400,
        waiting_duration_seconds=current.duration_seconds,
        now=at,
        waiting_usage_baseline=(baseline.used_bytes, baseline.lifetime_bytes)
        if baseline is not None
        else None,
    )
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
    term = SubscriptionTerm(
        subscription_id=sub.id,
        grant_kind="renewal",
        source_ref=order.id,
        product_version_id=version.id,
        mapping_id=mapping.id,
        usage_snapshot_id=usage.id,
        traffic_bytes=order.traffic_bytes,
        duration_seconds=intent.duration_seconds,
        validity_start=intent.validity_start,
        carried_bytes=intent.carried_bytes,
        resulting_bytes=intent.resulting_bytes,
        effective_at=at,
        intended_expiry_at=intent.expires_at,
    )
    session.add(term)
    session.flush()
    session.add(
        RenewalRollback(
            term_id=term.id,
            previous_term_id=current.id,
            previous_expiry_at=sub.expiry_at,
            previous_activation_at=sub.activation_at,
            previous_state=sub.state,
            remaining_bytes=intent.carried_bytes,
            usage_snapshot_id=usage.id,
        )
    )
    operation = ProviderOperation(
        business_key=order.id,
        subscription_id=sub.id,
        term_id=term.id,
        operation_type="renew",
        status="pending",
    )
    session.add(operation)
    session.flush()
    subscriptions._operation_event(session, operation)
    session.add(
        PaidProviderIntent(
            operation_id=operation.id,
            term_id=term.id,
            kind="renew",
            payload=intent.model_dump(mode="json"),
        )
    )
    session.flush()
    return operation


def hold_for_cutover(
    session: Session, order: ServiceOrder, selection: OrderProviderSelection, row: PaidFulfillment
) -> bool:
    """Issue #78 Operation B: a paid order frozen on a connection that no longer takes new
    services (it predates the cutover) is never provisioned automatically — not on the old panel
    and not silently on the new one. It joins the separate cutover review queue with one
    actionable notice; payment, price and the frozen selection stay as they were.

    A same-panel address change (Operation A) never changes `new_services`, so it never holds.
    """
    from flexvpn.models import CutoverFulfillmentHold, ProviderCutover

    connection = session.get(ProviderConnection, selection.provider_connection_id)
    if connection is None or connection.new_services:
        return False
    if session.get(CutoverFulfillmentHold, order.id) is None:
        cutover = session.scalar(
            select(ProviderCutover.id)
            .where(
                ProviderCutover.from_connection_id == connection.id,
                ProviderCutover.created_at >= order.created_at,
            )
            .order_by(ProviderCutover.created_at)
            .limit(1)
        )
        session.add(
            CutoverFulfillmentHold(
                order_id=order.id, cutover_id=cutover, connection_id=connection.id
            )
        )
        session.flush()
        # The existing "delayed, no need to pay again" notice, once per order.
        notify(
            session,
            "customer.fulfillment_delayed",
            order.id,
            f"paid.provider:{order.id}:customer_delayed",
            recipient_user_id=str(order.purchaser_user_id),
            text=DELAYED_MESSAGE,
        )
    row.state = "manual_review"
    _admin_notice(session, order.id, "cutover_review")
    return True


async def execute_paid_order(
    engine: Engine, order_id: UUID, factory: AdapterFactory = runtime_adapter
) -> None:
    with Session(engine, expire_on_commit=False) as session, session.begin():
        order = _accepted(session, order_id)
        mutex_id = order.target_subscription_id or order.id
    key = int.from_bytes(mutex_id.bytes[:8], "big", signed=True)
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as mutex:
        if not mutex.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": key}):
            raise OperationBusy("Paid fulfillment is already in progress")
        try:
            await _execute_paid_order(engine, order_id, factory)
        finally:
            mutex.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})


async def _execute_paid_order(engine: Engine, order_id: UUID, factory: AdapterFactory) -> None:
    with Session(engine, expire_on_commit=False) as session, session.begin():
        row = _delivery(session, order_id)
        if row.state != "pending":
            return
        if row.first_problem_at and datetime.now(UTC) - row.first_problem_at >= timedelta(hours=1):
            record_problem(session, order_id)
            return
        order = _accepted(session, order_id)
        operation = session.scalar(
            select(ProviderOperation).where(ProviderOperation.business_key == order_id)
        )
        if operation is None or operation.status == "pending":
            from flexvpn.subscriptions import assert_fulfillable

            try:
                assert_fulfillable(session, order_id)
            except ValueError:
                record_problem(session, order_id, definitive=True)
                return
        selection = session.get(OrderProviderSelection, order_id)
        if selection is None:
            record_problem(session, order_id, definitive=True)
            return
        if operation is None and hold_for_cutover(session, order, selection, row):
            return
        from flexvpn.paid_checkout import SelectionChanged, selected

        try:
            selected(session, order, lock=True)
        except SelectionChanged:
            record_problem(session, order_id, definitive=True)
            return
        operation_id = operation.id if operation else None
        if operation is None and order.kind == "purchase":
            subscriptions.prepare_paid_subscription(
                session,
                user_id=order.beneficiary_user_id,
                product_id=order.product_id,
                source_ref=order.id,
            )
            operation = session.scalar(
                select(ProviderOperation).where(ProviderOperation.business_key == order_id)
            )
            assert operation is not None
            row.operation_id = operation_id = operation.id
        elif operation is None:
            assert order.target_subscription_id is not None
            sub = session.get(Subscription, order.target_subscription_id)
            binding = session.get(ProviderBinding, order.target_subscription_id)
            if sub is None or binding is None or sub.provider_account_id is None:
                record_problem(session, order_id, definitive=True)
                return
            connection = session.get(ProviderConnection, binding.provider_connection_id)
            if (
                connection is None
                or not connection.enabled
                or not same_panel(session, connection, binding.endpoint)
            ):
                raise ValueError("Provider configuration requires review")
            endpoint, secret_ref = connection.endpoint, connection.secret_ref
            provider_type = connection.provider_type
    if operation_id is None:
        assert sub is not None and sub.provider_account_id is not None and binding is not None
        if provider_type == "xui":
            from flexvpn import xui_service

            # Ownership (marker) and destination identity are proven before planning money.
            reading = await xui_service.read_owned(endpoint, secret_ref, binding)
            with Session(engine) as session, session.begin():
                row = _delivery(session, order_id)
                order = _accepted(session, order_id)
                operation = _prepare_renewal(session, order, reading, xui_service.plan_renewal)
                row.operation_id = operation_id = operation.id
        else:
            adapter = factory(endpoint, secret_ref)
            await adapter.health()
            snapshot = await adapter.read_account(sub.provider_account_id)
            _owned(snapshot, binding, sub.provider_account_id)
            with Session(engine) as session, session.begin():
                row = _delivery(session, order_id)
                order = _accepted(session, order_id)
                operation = _prepare_renewal(session, order, snapshot)
                row.operation_id = operation_id = operation.id
    await _execute_operation(engine, operation_id, factory)
    with Session(engine) as session, session.begin():
        row = _delivery(session, order_id)
        operation = session.get(ProviderOperation, operation_id)
        assert operation is not None
        if operation.status == "failed":
            record_problem(session, order_id, definitive=True)
        elif operation.status == "succeeded":
            row.state = "delivered"
            notify(
                session,
                "customer.service_ready",
                order_id,
                f"customer.ready.{order_id}",
                order_id=str(order_id),
            )
            if row.first_problem_at is not None:
                _admin_notice(session, order_id, "resolved")
            term = session.get(SubscriptionTerm, operation.term_id)
            if term is not None and term.validity_start == "re_enable":
                order = _accepted(session, order_id)
                notify(
                    session,
                    "customer.renewed_disabled",
                    order_id,
                    f"paid.provider:{order_id}:disabled",
                    recipient_user_id=str(order.beneficiary_user_id),
                    text=DISABLED_WARNING,
                )


PAID_LEASE = timedelta(minutes=5)


async def handle_claim(engine: Engine, claim: Claim, factory: AdapterFactory) -> None:
    """One accepted paid order; an unexpected fault is isolated to this claim (P5-X06)."""
    try:
        await execute_paid_order(engine, claim.aggregate_id, factory)
    except Exception as error:
        if not isinstance(error, ProviderError | ValueError):
            logger.exception("Paid fulfillment %s failed unexpectedly", claim.aggregate_id)
        with Session(engine) as session, session.begin():
            operation = session.scalar(
                select(ProviderOperation).where(
                    ProviderOperation.business_key == claim.aggregate_id
                )
            )
            finished = record_problem(
                session,
                claim.aggregate_id,
                definitive=operation is not None and operation.status == "failed",
            )
        if not finished:
            delay = 3 if isinstance(error, OperationBusy) else 60
            settle(
                engine,
                claim,
                failure="provider_pending",
                retry_at=datetime.now(UTC) + timedelta(seconds=delay),
            )
            return
    settle(engine, claim)


def maintenance(engine: Engine, factory: AdapterFactory = runtime_adapter) -> None:
    """One synchronous sweep for tests and the live harness; production runs `flexvpn.ops`."""
    for claim in claim_events(
        engine,
        limit=20,
        lease=PAID_LEASE,
        event_types=("order.fulfillment_requested",),
        ordinary_paid_orders=True,
    ):
        asyncio.run(handle_claim(engine, claim, factory))
