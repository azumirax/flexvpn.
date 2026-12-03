"""Cycle-scoped financial renewal, provider readiness, and recovery."""

import asyncio
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn import orders
from flexvpn.catalog import resolve_current_version
from flexvpn.idempotency import Outcome, execute_once
from flexvpn.identity import VerifiedCustomerPrincipal, require_customer
from flexvpn.models import (
    AutoRenewAttempt,
    AutoRenewEvent,
    AutoRenewPreference,
    OutboxEvent,
    ProductVersion,
    ProviderOperation,
    RefundCase,
    RenewalCycleOrder,
    ServiceOrder,
    Subscription,
    SubscriptionTerm,
)
from flexvpn.outbox import enqueue
from flexvpn.renewal_settings import current
from flexvpn.sms_config import now, pipeline_lock

if TYPE_CHECKING:
    from flexvpn.paid_checkout import VerifiedAvailability
    from flexvpn.provisioning import AdapterFactory


def bind_order_cycle(session: Session, order: ServiceOrder) -> None:
    sub = session.get(Subscription, order.target_subscription_id, populate_existing=True)
    if sub and sub.confirmed_term_id:
        session.add(
            RenewalCycleOrder(
                order_id=order.id, subscription_id=sub.id, cycle_id=sub.confirmed_term_id
            )
        )
        session.flush()


def accept_order_cycle(session: Session, order: ServiceOrder) -> None:
    """Financial acceptance fences both queued automatic work and concurrent manual orders."""
    if not order.target_subscription_id:
        return
    pipeline_lock(session)
    binding = session.get(RenewalCycleOrder, order.id)
    # Retain pre-D.4 orders; bind their cycle at first authoritative settlement.
    if binding is None:
        bind_order_cycle(session, order)
        binding = session.get(RenewalCycleOrder, order.id)
    if binding is None:
        return
    sub = session.get(Subscription, binding.subscription_id, populate_existing=True)
    if sub is None or sub.confirmed_term_id != binding.cycle_id:
        raise ValueError("Renewal cycle is stale")
    previous = session.scalar(
        select(RenewalCycleOrder).where(
            RenewalCycleOrder.cycle_id == binding.cycle_id,
            RenewalCycleOrder.accepted,
            RenewalCycleOrder.order_id != order.id,
        )
    )
    if previous:
        refund = session.scalar(select(RefundCase).where(RefundCase.order_id == previous.order_id))
        if refund is None or refund.state not in {"COMPLETED", "BANK_PAYOUT_PENDING"}:
            raise ValueError("Renewal already accepted for this cycle")
        previous.accepted = False
        session.flush()
    binding.accepted = True
    attempt = session.scalar(
        select(AutoRenewAttempt).where(AutoRenewAttempt.cycle_id == binding.cycle_id)
    )
    if attempt and attempt.order_id != order.id and attempt.state not in {"declined", "stale"}:
        attempt.state = "stale"
        pref = session.get(AutoRenewPreference, sub.id)
        if pref:
            _state(session, sub, pref, "CYCLE_COMPLETED", "manual_renewal", attempt)
    session.flush()


def _subscription(session: Session, subscription_id: UUID) -> Subscription:
    pipeline_lock(session)
    sub = session.scalar(
        select(Subscription)
        .where(Subscription.id == subscription_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if sub is None:
        raise LookupError("Subscription not found")
    return sub


def _preference(session: Session, sub: Subscription) -> AutoRenewPreference:
    pref = session.get(AutoRenewPreference, sub.id, populate_existing=True)
    if pref is None:
        pref = AutoRenewPreference(subscription_id=sub.id)
        session.add(pref)
        session.flush()
    return pref


def _eligible(session: Session, sub: Subscription) -> bool:
    return in_valid_cycle(session, sub) and not xui_service_only(session, sub)


def in_valid_cycle(session: Session, sub: Subscription) -> bool:
    """An available paid service inside its confirmed, still valid cycle (both panels). Usage
    and validity warnings need only this; automatic renewal also needs `_eligible`."""
    from flexvpn.subscriptions import assert_service_available

    try:
        require_customer(session, VerifiedCustomerPrincipal(sub.user_id))
        assert_service_available(session, sub.id)
    except (ValueError, PermissionError):
        return False
    # Only lifecycle states with an authoritative active renewal contract are supported.
    return bool(
        sub.kind == "paid"
        and sub.state == "active"
        and sub.confirmed_term_id
        and sub.expiry_at
        and sub.expiry_at > now(session)
    )


def xui_service_only(session: Session, sub: Subscription) -> bool:
    """Issue #101 §20: FlexVPN's automatic renewal stays off for X-UI services (and is not
    offered) until its own financial, retry and reconciliation tests for X-UI are done; manual
    renewal works. PasarGuard services are unchanged."""
    from flexvpn.models import ProviderConnection

    connection = session.get(ProviderConnection, sub.provider_connection_id)
    return connection is not None and connection.provider_type == "xui"


def _state(
    session: Session,
    sub: Subscription,
    pref: AutoRenewPreference,
    state: str,
    reason: str,
    attempt: AutoRenewAttempt | None = None,
) -> None:
    if (pref.operational_state, pref.reason) != (state, reason):
        session.add(
            AutoRenewEvent(
                subscription_id=sub.id,
                cycle_id=sub.confirmed_term_id,
                attempt_id=attempt.id if attempt else None,
                state=state,
                reason=reason,
            )
        )
    if (
        state == "ADMIN_PAUSED"
        and pref.operational_state != state
        and pref.desired_enabled
        and sub.confirmed_term_id
    ):
        key = f"auto.{sub.confirmed_term_id}.admin_paused"
        if not session.scalar(select(OutboxEvent.id).where(OutboxEvent.deduplication_key == key)):
            enqueue(
                session,
                event_type="auto_renew.admin_paused",
                aggregate_type="subscription",
                aggregate_id=sub.id,
                payload={"subscription_id": str(sub.id), "cycle_id": str(sub.confirmed_term_id)},
                deduplication_key=key,
            )
    pref.operational_state, pref.reason = state, reason
    session.flush()


def _notify(
    session: Session,
    sub: Subscription,
    attempt: AutoRenewAttempt,
    reason: str,
    **payload: str | int | None,
) -> None:
    key = f"auto.{attempt.cycle_id}.{reason}"
    if session.scalar(select(OutboxEvent.id).where(OutboxEvent.deduplication_key == key)):
        return
    enqueue(
        session,
        event_type=f"auto_renew.{reason}",
        aggregate_type="subscription",
        aggregate_id=sub.id,
        payload={
            "user_id": str(sub.user_id),
            "subscription_id": str(sub.id),
            "cycle_id": str(attempt.cycle_id),
            "request_id": str(attempt.id),
            **payload,
        },
        deduplication_key=key,
    )


def set_preference(
    session: Session,
    actor: VerifiedCustomerPrincipal,
    subscription_id: UUID,
    *,
    enabled: bool,
    key: str,
) -> AutoRenewPreference:
    sub = _subscription(session, subscription_id)
    if require_customer(session, actor) != sub.user_id:
        raise LookupError("Subscription not found")
    from flexvpn.customer_controls import require_membership

    require_membership(session, sub.user_id)
    if type(enabled) is not bool:
        raise ValueError("Boolean preference required")
    if enabled and not _eligible(session, sub):
        raise ValueError("Service unavailable for automatic renewal")

    def effect() -> Outcome:
        pref = _preference(session, sub)
        pref.desired_enabled = enabled
        if not enabled:
            attempt = session.scalar(
                select(AutoRenewAttempt).where(
                    AutoRenewAttempt.subscription_id == sub.id,
                    AutoRenewAttempt.cycle_id == sub.confirmed_term_id,
                )
            )
            if attempt and attempt.state not in {"accepted", "declined", "stale"}:
                attempt.state = "stale"
        _state(session, sub, pref, "ACTIVE" if enabled else "DISABLED_BY_USER", "user_preference")
        return Outcome("auto_renew_preference", sub.id)

    execute_once(
        session,
        scope=f"auto.preference.{sub.user_id}",
        key=key,
        request={"subscription_id": str(sub.id), "enabled": enabled},
        effect=effect,
    )
    return _preference(session, sub)


def _funds(session: Session, user_id: UUID) -> int:
    from flexvpn.promotions import promotional_available
    from flexvpn.wallet import lock_wallets, spendable

    wallets = {w.source: w for w in lock_wallets(session, user_id)}
    return spendable(session, wallets["cash"]) + min(
        spendable(session, wallets["promotional"]), promotional_available(session, user_id)
    )


def evaluate(
    session: Session,
    subscription_id: UUID,
    *,
    confirmation_id: UUID | None = None,
    verification: "VerifiedAvailability | None" = None,
) -> AutoRenewPreference | None:
    with session.begin_nested():
        return _evaluate(
            session,
            subscription_id,
            confirmation_id=confirmation_id,
            verification=verification,
        )


def _evaluate(
    session: Session,
    subscription_id: UUID,
    *,
    confirmation_id: UUID | None = None,
    verification: "VerifiedAvailability | None" = None,
) -> AutoRenewPreference | None:
    sub = _subscription(session, subscription_id)
    pref = session.get(AutoRenewPreference, sub.id, populate_existing=True)
    if pref is None:
        return None
    pref.last_evaluated_at = now(session)
    if not pref.desired_enabled:
        _state(session, sub, pref, "DISABLED_BY_USER", "user_disabled")
        return pref
    config = current(session)[1].auto
    from flexvpn.bot_content import maintenance_active

    # Maintenance pauses charging only; the customer's desired preference is preserved.
    if (
        pref.admin_paused
        or not config.engine_enabled
        or not config.user_bot_enabled
        or maintenance_active(session)
    ):
        _state(session, sub, pref, "ADMIN_PAUSED", "engine_or_bot_paused")
        return pref
    if not _eligible(session, sub):
        _state(session, sub, pref, "SERVICE_UNAVAILABLE", "service_unavailable")
        return pref
    term = session.get(SubscriptionTerm, sub.confirmed_term_id)
    assert term is not None
    attempt = session.scalar(select(AutoRenewAttempt).where(AutoRenewAttempt.cycle_id == term.id))
    if attempt and attempt.state in {"accepted", "declined", "stale"}:
        unavailable = session.scalar(
            select(OutboxEvent.id).where(
                OutboxEvent.deduplication_key == f"auto.{term.id}.plan_unavailable"
            )
        )
        _state(
            session,
            sub,
            pref,
            "PLAN_UNAVAILABLE"
            if unavailable
            else ("AWAITING_FULFILLMENT" if attempt.state == "accepted" else "CYCLE_COMPLETED"),
            attempt.state,
            attempt,
        )
        return pref
    if session.scalar(
        select(RenewalCycleOrder.order_id).where(
            RenewalCycleOrder.cycle_id == term.id, RenewalCycleOrder.accepted
        )
    ):
        if attempt:
            attempt.state = "stale"
        _state(session, sub, pref, "CYCLE_COMPLETED", "renewal_already_accepted", attempt)
        return pref
    if session.scalar(
        select(ProviderOperation.id).where(
            ProviderOperation.subscription_id == sub.id,
            ProviderOperation.status.in_(["pending", "running", "uncertain"]),
        )
    ):
        _state(session, sub, pref, "SERVICE_UNAVAILABLE", "unresolved_provider_operation", attempt)
        return pref
    from flexvpn.subscription_alerts import trusted_usage

    snapshot = trusted_usage(session, sub, term)
    at = now(session)
    time_trigger = bool(
        config.time_enabled
        and sub.expiry_at
        and (sub.expiry_at - at).total_seconds() < config.remaining_time_threshold_seconds
    )
    traffic_trigger = bool(
        config.traffic_enabled
        and snapshot
        and snapshot.remaining_bytes < config.remaining_traffic_threshold_bytes
    )
    if attempt is None and not (time_trigger or traffic_trigger):
        _state(session, sub, pref, "ACTIVE", "threshold_not_reached")
        return pref
    if (
        attempt is not None
        and attempt.state == "eligible"
        and not (time_trigger or traffic_trigger)
    ):
        _state(session, sub, pref, "ACTIVE", "current_trigger_unavailable", attempt)
        return pref
    if attempt is None:
        attempt = AutoRenewAttempt(subscription_id=sub.id, cycle_id=term.id)
        session.add(attempt)
        session.flush()
    historical = session.get(ProductVersion, term.product_version_id)
    version = resolve_current_version(session, historical.product_id) if historical else None
    if version is None:
        attempt.state = "stale"
        _state(session, sub, pref, "PLAN_UNAVAILABLE", "plan_unavailable", attempt)
        _notify(session, sub, attempt, "plan_unavailable")
        return pref
    try:
        orders.require_renewal_group(session, version_id=version.id, subscription_id=sub.id)
    except orders.LegacyRenewalClosed:
        # Issue #78: a service of a legacy connection is never renewed after a cutover; nothing
        # is charged, the cycle stops here and the customer is told once to buy a new plan.
        attempt.state = "stale"
        _state(session, sub, pref, "PLAN_UNAVAILABLE", "legacy_connection", attempt)
        _notify(session, sub, attempt, "legacy_renewal_closed")
        return pref
    except orders.RenewalGroupUnavailable:
        attempt.state = "stale"
        _state(session, sub, pref, "PLAN_UNAVAILABLE", "incompatible_provider_group", attempt)
        _notify(session, sub, attempt, "plan_unavailable")
        return pref
    from flexvpn.inventory import locked_inventory

    stock = locked_inventory(session, version.product_id)
    if stock.enabled and stock.count_renewals and stock.available == 0:
        _state(session, sub, pref, "SOLD_OUT", "sold_out", attempt)
        _notify(session, sub, attempt, "sold_out")
        return pref
    from flexvpn.reseller_pricing import quote

    if _funds(session, sub.user_id) < quote(session, sub.user_id, version).price_rial:
        # Once prompted, never issue another recovery request for this cycle.
        if attempt.state != "confirmation":
            attempt.state = "waiting_balance"
        _state(session, sub, pref, "WAITING_BALANCE", "insufficient_balance", attempt)
        _notify(session, sub, attempt, "insufficient_balance", action="top_up")
        return pref
    if attempt.state in {"waiting_balance", "confirmation"} and confirmation_id != attempt.id:
        attempt.state = "confirmation"
        _state(session, sub, pref, "WAITING_TOPUP_CONFIRMATION", "confirmation_required", attempt)
        _notify(session, sub, attempt, "topup_confirmation_required", action="renew_previous_plan")
        return pref
    actor = VerifiedCustomerPrincipal(sub.user_id)
    order = session.get(ServiceOrder, attempt.order_id) if attempt.order_id else None
    if order is not None and (
        order.product_version_id != version.id or order.status in {"cancelled", "invalidated"}
    ):
        if order.status not in {"pending", "cancelled", "invalidated"}:
            raise ValueError("Automatic renewal order requires review")
        if order.status == "pending":
            orders.close_order(
                session,
                actor,
                order.id,
                key=f"auto.replace.{version.id}",
                invalidate=True,
            )
        attempt.order_id = None
        session.flush()
        order = None
    if order is None:
        order_view = orders.create_order(
            session,
            actor,
            key=f"auto.{attempt.id}.{version.id}",
            data=orders.OrderInput(
                product_id=version.product_id,
                beneficiary_user_id=sub.user_id,
                kind=orders.OrderKind.RENEWAL,
                target_subscription_id=sub.id,
            ),
            _automatic=True,
        )
        attempt.order_id = order_view.id
        session.flush()
        order = session.get(ServiceOrder, order_view.id)
        assert order is not None
    if verification is None:
        return pref
    orders.reserve_funding(
        session,
        actor,
        order.id,
        key=f"auto.{attempt.id}",
        mode=orders.FundingMode.COMBINED,
        _automatic=True,
        verification=verification,
    )
    from flexvpn.models import OrderFunding
    from flexvpn.payment_settlement import settle_order

    funding = session.get(OrderFunding, order.id)
    if funding is None or funding.bank_base_remainder_rial:
        raise ValueError("Automatic renewal requires complete wallet funding")
    settle_order(session, order.id, verification=verification)
    attempt.state = "accepted"
    _state(session, sub, pref, "AWAITING_FULFILLMENT", "financially_accepted", attempt)
    _notify(
        session,
        sub,
        attempt,
        "financially_accepted",
        order_id=str(order.id),
        amount_rial=order.service_amount_rial,
    )
    return pref


def _provider_unavailable(session: Session, subscription_id: UUID) -> None:
    sub = _subscription(session, subscription_id)
    pref = session.get(AutoRenewPreference, sub.id, populate_existing=True)
    if pref is None or not pref.desired_enabled:
        return
    attempt = session.scalar(
        select(AutoRenewAttempt).where(AutoRenewAttempt.cycle_id == sub.confirmed_term_id)
    )
    _state(session, sub, pref, "SERVICE_UNAVAILABLE", "provider_unavailable", attempt)


async def process(
    engine: Engine,
    subscription_id: UUID,
    factory: "AdapterFactory",
) -> None:
    """Evaluate, verify provider readiness without locks, then atomically charge."""
    from flexvpn.paid_checkout import ProviderUnavailable, verify

    try:
        with Session(engine) as session, session.begin():
            evaluate(session, subscription_id)
            sub = session.get(Subscription, subscription_id)
            attempt = (
                session.scalar(
                    select(AutoRenewAttempt).where(
                        AutoRenewAttempt.cycle_id == sub.confirmed_term_id
                    )
                )
                if sub is not None and sub.confirmed_term_id is not None
                else None
            )
            order_id = (
                attempt.order_id if attempt is not None and attempt.state == "eligible" else None
            )
    except ProviderUnavailable:
        with Session(engine) as session, session.begin():
            _provider_unavailable(session, subscription_id)
        return
    if order_id is None:
        return
    with Session(engine) as session:
        sub = session.get(Subscription, subscription_id)
        if sub is None:
            return
        actor = VerifiedCustomerPrincipal(sub.user_id)
    from flexvpn.paid_checkout import VerificationExpired

    for _ in range(3):
        try:
            evidence = await verify(engine, actor, order_id, factory)
            with Session(engine) as session, session.begin():
                evaluate(session, subscription_id, verification=evidence)
            return
        except VerificationExpired:
            continue
        except ProviderUnavailable:
            with Session(engine) as session, session.begin():
                _provider_unavailable(session, subscription_id)
            return
    with Session(engine) as session, session.begin():
        _provider_unavailable(session, subscription_id)


def confirm_recovery(
    session: Session,
    actor: VerifiedCustomerPrincipal,
    subscription_id: UUID,
    *,
    cycle_id: UUID,
    request_id: UUID,
    accept: bool,
    key: str,
    verification: "VerifiedAvailability | None" = None,
) -> AutoRenewAttempt:
    sub = _subscription(session, subscription_id)
    if require_customer(session, actor) != sub.user_id:
        raise LookupError("Subscription not found")
    from flexvpn.customer_controls import require_membership

    require_membership(session, sub.user_id)
    attempt = session.get(AutoRenewAttempt, request_id, populate_existing=True)
    pref = session.get(AutoRenewPreference, sub.id)
    if (
        type(accept) is not bool
        or attempt is None
        or attempt.subscription_id != sub.id
        or attempt.cycle_id != cycle_id
        or sub.confirmed_term_id != cycle_id
        or not _eligible(session, sub)
        or pref is None
        or not pref.desired_enabled
        or attempt.state not in {"confirmation", "accepted", "declined"}
    ):
        raise ValueError("Recovery request is stale or unavailable")
    if attempt.state in {"accepted", "declined"}:
        if accept != (attempt.state == "accepted"):
            raise ValueError("Recovery request already completed")
        return attempt

    if accept and verification is None:
        evaluate(session, sub.id, confirmation_id=attempt.id)
        if attempt.order_id is None:
            raise ValueError("Recovery conditions changed; no charge")
        return attempt

    def effect() -> Outcome:
        if accept:
            evaluate(
                session,
                sub.id,
                confirmation_id=attempt.id,
                verification=verification,
            )
            if attempt.state != "accepted":
                raise ValueError("Recovery conditions changed; no charge")
        else:
            attempt.state = "declined"
            _state(session, sub, pref, "CYCLE_COMPLETED", "recovery_declined", attempt)
        return Outcome("auto_renew_attempt", attempt.id)

    execute_once(
        session,
        scope=f"auto.recovery.{sub.user_id}",
        key=key,
        request={
            "subscription_id": str(sub.id),
            "cycle_id": str(cycle_id),
            "request_id": str(request_id),
            "accept": accept,
        },
        effect=effect,
    )
    return attempt


async def confirm_recovery_ready(
    engine: Engine,
    actor: VerifiedCustomerPrincipal,
    subscription_id: UUID,
    *,
    cycle_id: UUID,
    request_id: UUID,
    accept: bool,
    key: str,
    factory: "AdapterFactory",
) -> None:
    """Interactive recovery with the same out-of-transaction provider handoff."""
    from flexvpn.paid_checkout import ProviderUnavailable, VerificationExpired, verify

    # Each transaction may wait on the payment pipeline lock, so it runs in a worker thread
    # that owns its session; provider verification is awaited with no transaction open.
    def confirm(verification: "VerifiedAvailability | None" = None) -> tuple[UUID | None, str]:
        with Session(engine) as session, session.begin():
            attempt = confirm_recovery(
                session,
                actor,
                subscription_id,
                cycle_id=cycle_id,
                request_id=request_id,
                accept=accept,
                key=key,
                verification=verification,
            )
            return attempt.order_id, attempt.state

    def unavailable() -> None:
        with Session(engine) as session, session.begin():
            _provider_unavailable(session, subscription_id)

    order_id, state = await asyncio.to_thread(confirm)
    if not accept or state in {"accepted", "declined"}:
        return
    assert order_id is not None
    for _ in range(3):
        try:
            evidence = await verify(engine, actor, order_id, factory)
            await asyncio.to_thread(confirm, evidence)
            return
        except VerificationExpired:
            continue
        except ProviderUnavailable:
            await asyncio.to_thread(unavailable)
            raise
    await asyncio.to_thread(unavailable)
    raise VerificationExpired()
