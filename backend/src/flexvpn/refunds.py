"""Atomic refund events; trusted bot ingress and authenticated management only."""

import unicodedata
from datetime import datetime, timedelta
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from flexvpn.access import PermissionCode
from flexvpn.admin_sessions import AuthenticatedAdmin, require_admin_permission
from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.customer_controls import require_membership
from flexvpn.idempotency import Outcome, execute_once
from flexvpn.identity import VerifiedCustomerPrincipal, require_customer
from flexvpn.ledger import LineInput, create_entry, post_entry
from flexvpn.models import (
    AcceptedPayment,
    JournalEntry,
    JournalLine,
    OrderFunding,
    OrderSettlement,
    PromotionalAllocation,
    PromotionalGrant,
    ProviderOperation,
    ReferralCommission,
    RefundCard,
    RefundCase,
    RefundEffect,
    RefundPayout,
    RefundPolicy,
    ServiceOrder,
    Subscription,
    SubscriptionEvent,
    SubscriptionRestriction,
    SubscriptionTerm,
    WalletHold,
)
from flexvpn.outbox import enqueue
from flexvpn.payment_settlement import accounting_account, lock_order
from flexvpn.sms_config import now, pipeline_lock
from flexvpn.subscriptions import latest_usage
from flexvpn.wallet import balance, lock_wallets


class PolicyInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    enabled: bool = Field(default=False, strict=True)
    time_seconds: int = Field(default=86400, strict=True, ge=0, le=2**31 - 1)
    traffic_bytes: int = Field(default=200000000, strict=True, ge=0, le=2**63 - 1)
    policy_text: str = Field(default="", max_length=2000)


def normalize_card(value: SecretStr) -> str:
    if not isinstance(value, SecretStr):
        raise TypeError("Sensitive card input required")
    raw = value.get_secret_value()
    if len(raw) > 64:
        raise ValueError("Invalid claimed card")
    digits = ""
    for char in raw:
        if char in " -\t\n\r":
            continue
        if char not in "0123456789۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩":
            raise ValueError("Invalid claimed card")
        digits += str(unicodedata.decimal(char))
    if len(digits) != 16:
        raise ValueError("Invalid claimed card")
    return digits


def current_policy(session: Session) -> RefundPolicy:
    pipeline_lock(session)
    policy = session.scalar(
        select(RefundPolicy)
        .order_by(RefundPolicy.created_at.desc(), RefundPolicy.id.desc())
        .limit(1)
    )
    if policy is None:
        policy = RefundPolicy()
        session.add(policy)
        session.flush()
    return policy


def publish_policy(
    session: Session, actor: AuthenticatedAdmin, *, key: str, data: PolicyInput
) -> UUID:
    require_admin_permission(session, actor, PermissionCode.REFUNDS_POLICY_MANAGE)

    def effect() -> Outcome:
        pipeline_lock(session)
        policy = RefundPolicy(**data.model_dump(), actor_admin_id=actor.admin_id)
        session.add(policy)
        session.flush()
        record_admin_action(
            session,
            actor_admin_id=actor.admin_id,
            action=AuditAction.REFUND_CONFIGURED,
            target_type=AuditTarget.REFUND_POLICY,
            target_id=policy.id,
        )
        return Outcome("refund_policy", policy.id)

    return execute_once(
        session,
        scope=f"refund.policy.{actor.admin_id}",
        key=key,
        request=data.model_dump(),
        effect=effect,
    ).result_id


def assert_service_available(session: Session, subscription_id: UUID) -> None:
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
    """Call before intent creation, dispatch and accepting provider success."""
    pipeline_lock(session)
    case = session.scalar(select(RefundCase).where(RefundCase.order_id == source_ref))
    if case and case.state != "REJECTED":
        raise ValueError("Refund fences fulfillment")
    order = session.get(ServiceOrder, source_ref)
    if check_beneficiary and order and order.purchaser_user_id != order.beneficiary_user_id:
        from flexvpn.gifts import recipient_available

        if not recipient_available(session, order.beneficiary_user_id):
            raise ValueError("Gift delivery unavailable; non-delivery review required")


def _target(
    session: Session, order: ServiceOrder
) -> tuple[Subscription | None, SubscriptionTerm | None]:
    term = session.scalar(select(SubscriptionTerm).where(SubscriptionTerm.source_ref == order.id))
    subscription_id = term.subscription_id if term else order.target_subscription_id
    subscription = (
        session.get(Subscription, subscription_id, with_for_update=True, populate_existing=True)
        if subscription_id
        else None
    )
    return subscription, term


def _eligibility(
    session: Session, order: ServiceOrder, policy: RefundPolicy, category: str
) -> dict[str, object]:
    settlement = session.get(OrderSettlement, order.id)
    if settlement is None:
        return {"eligible": False, "reason": "UNSETTLED"}
    at = now(session)
    sub, term = _target(session, order)
    evidence: dict[str, object] = {
        "evaluated_at": at.isoformat(),
        "settled_at": settlement.created_at.isoformat(),
        "time_seconds": policy.time_seconds,
        "traffic_limit_bytes": policy.traffic_bytes,
        "policy_id": str(policy.id),
        "category": category,
    }
    reason = None
    restriction = session.get(SubscriptionRestriction, sub.id) if sub else None
    if sub and sub.kind != "paid":
        reason = "TRIAL"
    elif restriction and restriction.reason in {
        "VOLUNTARY_DELETE",
        "REFUNDED",
        "REFUND_PENDING",
        "ENDED_REMOVED",
    }:
        reason = restriction.reason
    elif sub and term and sub.confirmed_term_id not in {None, term.id} and order.kind == "purchase":
        reason = "LATER_ENTITLEMENT"
    elif category == "SERVICE_NOT_DELIVERED":
        operation = session.scalar(
            select(ProviderOperation).where(ProviderOperation.business_key == order.id)
        )
        if operation and operation.status in {"running", "uncertain", "succeeded"}:
            reason = "DELIVERY_NOT_PROVEN_FAILED"
    else:
        usage = latest_usage(session, sub.id) if sub else None
        if (
            sub is None
            or term is None
            or usage is None
            or sub.sync_status != "fresh"
            or usage.fresh_until < at
            or usage.observed_at < max(settlement.created_at, term.effective_at)
        ):
            reason = "USAGE_UNVERIFIABLE"
        elif sub.confirmed_term_id != term.id:
            reason = "LATER_ENTITLEMENT"
        else:
            # The trusted observation describes remaining bytes for the confirmed term.
            # Renewal resulting_bytes includes carryover, so lifetime counters are never used.
            from flexvpn.paid_mutations import resulting_bytes

            consumed = resulting_bytes(session, term) - usage.remaining_bytes
            evidence.update(
                {
                    "usage_id": str(usage.id),
                    "consumed_bytes": consumed,
                    "observed_at": usage.observed_at.isoformat(),
                    "fresh_until": usage.fresh_until.isoformat(),
                }
            )
            if consumed < 0:
                reason = "USAGE_UNVERIFIABLE"
            elif at < settlement.created_at or at - settlement.created_at > timedelta(
                seconds=policy.time_seconds
            ):
                reason = "TIME_LIMIT"
            elif consumed > policy.traffic_bytes:
                reason = "TRAFFIC_LIMIT"
    if order.kind == "renewal" and term:
        from flexvpn.paid_mutations import renewal_rollback

        snapshot = renewal_rollback(session, term.id)
        if snapshot is None:
            reason = "ROLLBACK_UNVERIFIABLE"
        elif sub and sub.confirmed_term_id not in {term.id, snapshot.previous_term_id}:
            reason = "LATER_ENTITLEMENT"
    if sub and session.scalar(
        select(ServiceOrder.id)
        .join(OrderSettlement, OrderSettlement.order_id == ServiceOrder.id)
        .where(
            ServiceOrder.target_subscription_id == sub.id,
            ServiceOrder.id != order.id,
            OrderSettlement.created_at > settlement.created_at,
            ServiceOrder.status == "paid",
            ~ServiceOrder.id.in_(
                select(RefundCase.order_id).where(
                    RefundCase.state.in_(["COMPLETED", "BANK_PAYOUT_PENDING"])
                )
            ),
        )
        .limit(1)
    ):
        reason = "LATER_ENTITLEMENT"
    # Do not invent legacy grant provenance. Expiry at consumed hold closure is immutable.
    allocations = session.execute(
        select(PromotionalAllocation, PromotionalGrant, WalletHold)
        .join(PromotionalGrant, PromotionalGrant.id == PromotionalAllocation.grant_id)
        .join(WalletHold, WalletHold.id == PromotionalAllocation.hold_id)
        .where(WalletHold.order_id == order.id)
    ).all()
    funding = session.get(OrderFunding, order.id)
    assert funding is not None
    if sum(
        a.amount_rial for a, g, h in allocations
    ) != funding.promotional_contribution_rial or any(
        g.source == "legacy" or h.closed_at is None for a, g, h in allocations
    ):
        reason = "PROMO_PROVENANCE_UNVERIFIABLE"
    evidence.update(
        {
            "eligible": reason is None,
            "reason": reason or "ELIGIBLE",
            "subscription_state": sub.state if sub else None,
            "expiry_at": sub.expiry_at.isoformat() if sub and sub.expiry_at else None,
        }
    )
    return evidence


REASONS = {
    "DISABLED": "درخواست بازپرداخت در دسترس نیست.",
    "TIME_LIMIT": "مهلت درخواست بازپرداخت گذشته است.",
    "TRAFFIC_LIMIT": "مصرف سرویس از حد مجاز بازپرداخت بیشتر است.",
    "VOLUNTARY_DELETE": "با حذف سرویس، حق بازپرداخت از بین رفته است.",
    "ENDED_REMOVED": "این سرویس پس از پایان حجم یا اعتبار حذف شده است.",
    "USAGE_UNVERIFIABLE": "اطلاعات مصرف قابل تأیید نیست؛ با پشتیبانی تماس بگیرید.",
}


def customer_eligibility(
    session: Session, actor: VerifiedCustomerPrincipal, order_id: UUID
) -> dict[str, object]:
    user = require_customer(session, actor)
    require_membership(session, user)
    order = lock_order(session, order_id)
    if order.purchaser_user_id != user:
        raise LookupError("Order not found")
    policy = current_policy(session)
    if not policy.enabled:
        result: dict[str, object] = {"eligible": False, "reason": "DISABLED"}
    elif session.scalar(select(RefundCase.id).where(RefundCase.order_id == order_id)):
        result = {"eligible": False, "reason": "EXISTING_REFUND"}
    else:
        result = _eligibility(session, order, policy, "ORDINARY")
    result["message"] = REASONS.get(
        str(result["reason"]),
        "درخواست بازپرداخت در دسترس نیست."
        if not result["eligible"]
        else "امکان درخواست بازپرداخت وجود دارد.",
    )
    return result


def _notify(session: Session, case: RefundCase, event: str) -> None:
    from flexvpn.gifts import notify_gift

    notify_gift(session, case.order_id, f"refund_{event}")
    enqueue(
        session,
        event_type=f"refund.{event}",
        aggregate_type="user",
        aggregate_id=case.user_id,
        payload={"refund_id": str(case.id), "template": f"refund_{event}"},
        deduplication_key=f"refund.{event}.{case.id}",
    )


def _provider_intent(session: Session, case: RefundCase, action: str) -> None:
    if case.subscription_id:
        from flexvpn.models import ProviderConnection

        sub = session.get(Subscription, case.subscription_id)
        connection = session.get(ProviderConnection, sub.provider_connection_id) if sub else None
        xui = connection is not None and connection.provider_type == "xui"
        enqueue(
            session,
            # Issue #101: an X-UI refund is applied to the panel by the ops executor.
            event_type="xui.refund_reconcile" if xui else "refund.provider_reconcile",
            aggregate_type="subscription",
            aggregate_id=case.subscription_id,
            payload={"refund_id": str(case.id), "action": action},
            deduplication_key=f"refund.provider.{action}.{case.id}",
        )


def request_refund(
    session: Session,
    actor: VerifiedCustomerPrincipal | AuthenticatedAdmin,
    order_id: UUID,
    *,
    key: str,
    card: SecretStr | None = None,
    category: str = "ORDINARY",
) -> UUID:
    if isinstance(actor, VerifiedCustomerPrincipal):
        user = require_customer(session, actor)
        require_membership(session, user)
        if category != "ORDINARY":
            raise ValueError("Correction requires management")
        admin_id = None
    elif isinstance(actor, AuthenticatedAdmin):
        require_admin_permission(session, actor, PermissionCode.REFUNDS_REVIEW)
        user, admin_id = None, actor.admin_id
    else:
        raise TypeError("Verified principal required")
    if category not in {"ORDINARY", "SERVICE_NOT_DELIVERED"}:
        raise ValueError("Invalid refund category")
    normalized = normalize_card(card) if card else None

    # Fingerprints are retained; do not include sensitive card data, even as a digest.
    def effect() -> Outcome:
        order = lock_order(session, order_id)
        if user and order.purchaser_user_id != user:
            raise LookupError("Order not found")
        existing = session.scalar(select(RefundCase).where(RefundCase.order_id == order_id))
        if existing:
            return Outcome("refund", existing.id)
        policy = current_policy(session)
        if user and not policy.enabled:
            raise ValueError("Self-service refund disabled")
        evidence = _eligibility(session, order, policy, category)
        if not evidence["eligible"]:
            raise ValueError(str(evidence["reason"]))
        funding = session.get(OrderFunding, order_id)
        assert funding is not None
        if funding.bank_base_remainder_rial and not normalized:
            raise ValueError("Claimed source card required")
        sub, term = _target(session, order)
        # An in-flight mutation must reconcile first; it cannot be silently refunded.
        if sub and session.scalar(
            select(ProviderOperation.id).where(
                ProviderOperation.subscription_id == sub.id,
                ProviderOperation.status.in_(["running", "uncertain"]),
            )
        ):
            raise ValueError("Provider operation requires reconciliation")
        case = RefundCase(
            order_id=order_id,
            user_id=order.purchaser_user_id,
            subscription_id=sub.id if sub else None,
            policy_id=policy.id,
            category=category,
            state="PENDING_REVIEW",
            evidence=evidence,
            cash_rial=funding.cash_contribution_rial,
            promo_rial=funding.promotional_contribution_rial,
            bank_rial=funding.bank_base_remainder_rial,
            actor_admin_id=admin_id,
        )
        session.add(case)
        session.flush()
        if normalized and case.bank_rial:
            session.add(RefundCard(refund_id=case.id, card_number=normalized))
        if sub:
            restriction = session.get(SubscriptionRestriction, sub.id)
            if restriction is None:
                restriction = SubscriptionRestriction(
                    subscription_id=sub.id, reason="REFUND_PENDING", refund_id=case.id
                )
                session.add(restriction)
            else:
                restriction.reason, restriction.refund_id = "REFUND_PENDING", case.id
        _notify(session, case, "submitted")
        if admin_id:
            record_admin_action(
                session,
                actor_admin_id=admin_id,
                action=AuditAction.REFUND_CREATED,
                target_type=AuditTarget.REFUND,
                target_id=case.id,
            )
        if case.bank_rial:
            _provider_intent(session, case, "suspend")
        else:
            _finalize(session, case, order)
        session.flush()
        return Outcome("refund", case.id)

    return execute_once(
        session,
        scope=f"refund.request.{user or admin_id}",
        key=key,
        request={"order": str(order_id), "category": category},
        effect=effect,
    ).result_id


def _posting(
    session: Session,
    case: RefundCase,
    kind: str,
    amount: int,
    debit: UUID,
    credit: UUID,
    *,
    source_key: str | None = None,
    grant: PromotionalGrant | None = None,
    expires_at: datetime | None = None,
) -> None:
    if amount == 0:
        return
    source_key = source_key or kind
    entry = create_entry(
        session,
        description=f"Refund {kind}",
        business_reference=f"refund.{case.id}.{source_key}",
        lines=[
            LineInput(account_id=debit, side="debit", amount_rials=amount),
            LineInput(account_id=credit, side="credit", amount_rials=amount),
        ],
    )
    restored = None
    if grant:
        restored = PromotionalGrant(
            user_id=case.user_id,
            amount_rial=amount,
            source=grant.source,
            reason=grant.reason,
            actor_admin_id=grant.actor_admin_id,
            journal_entry_id=entry.id,
            expires_at=expires_at,
        )
        session.add(restored)
        session.flush()
    post_entry(session, entry.id)
    session.add(
        RefundEffect(
            refund_id=case.id,
            kind=kind,
            source_key=source_key,
            amount_rial=amount,
            journal_entry_id=entry.id,
            restored_grant_id=restored.id if restored else None,
        )
    )


def _referral(session: Session, case: RefundCase) -> None:
    commission = session.get(ReferralCommission, case.order_id)
    if commission is None or commission.amount_rial == 0:
        return
    cash = next(w for w in lock_wallets(session, commission.referrer_id) if w.source == "cash")
    original = session.get(JournalEntry, commission.journal_entry_id)
    assert original is not None and original.posted_at is not None
    # All cash debits since this credit might have spent it. Never infer lots from a
    # later balance increase. Active holds are also unavailable for recovery.
    debits = int(
        session.scalar(
            select(func.coalesce(func.sum(JournalLine.amount_rials), 0))
            .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
            .where(
                JournalLine.account_id == cash.account_id,
                JournalLine.side == "debit",
                JournalEntry.status == "posted",
                JournalEntry.posted_at >= original.posted_at,
            )
        )
        or 0
    )
    available = balance(session, cash)
    recovered = min(
        available.available_balance_rial,
        max(0, commission.amount_rial - debits - available.held_amount_rial),
    )
    expense = accounting_account(session, "referrals.commission", "expense")
    _posting(session, case, "referral_recovered", recovered, cash.account_id, expense)
    _posting(
        session,
        case,
        "referral_unrecovered",
        commission.amount_rial - recovered,
        accounting_account(session, "refunds.unrecovered_commission", "expense"),
        expense,
    )


def _finalize(
    session: Session,
    case: RefundCase,
    order: ServiceOrder,
    *,
    reviewer_admin_id: UUID | None = None,
) -> None:
    wallets = {w.source: w for w in lock_wallets(session, case.user_id)}
    liability = accounting_account(session, "orders.awaiting_fulfillment", "liability")
    _posting(session, case, "cash", case.cash_rial, liability, wallets["cash"].account_id)
    at = now(session)
    allocations = session.execute(
        select(PromotionalAllocation, PromotionalGrant, WalletHold)
        .join(PromotionalGrant, PromotionalGrant.id == PromotionalAllocation.grant_id)
        .join(WalletHold, WalletHold.id == PromotionalAllocation.hold_id)
        .where(WalletHold.order_id == order.id)
    ).all()
    for allocation, grant, hold in allocations:
        assert hold.closed_at is not None
        expiry = (
            at + max(timedelta(0), grant.expires_at - hold.closed_at) if grant.expires_at else None
        )
        _posting(
            session,
            case,
            "promo",
            allocation.amount_rial,
            liability,
            wallets["promotional"].account_id,
            source_key=f"promo.{grant.id}",
            grant=grant,
            expires_at=expiry,
        )
    _posting(
        session,
        case,
        "bank",
        case.bank_rial,
        liability,
        accounting_account(session, "refunds.bank_payable", "liability"),
    )
    # Remove the gross unsettled liability without refunding the consumed discount.
    _posting(
        session,
        case,
        "discount",
        order.discount_amount_rial,
        liability,
        accounting_account(session, "orders.discounts", "expense"),
    )
    _referral(session, case)
    case.reviewer_admin_id = reviewer_admin_id
    case.state = "BANK_PAYOUT_PENDING" if case.bank_rial else "COMPLETED"
    case.decided_at = at
    session.flush()
    operation = session.scalar(
        select(ProviderOperation).where(ProviderOperation.business_key == order.id)
    )
    if operation and operation.status == "pending":
        from flexvpn.subscriptions import _operation_event

        operation.status, operation.started_at, operation.completed_at = "refunded", at, at
        operation.evidence_ref = str(case.id)
        _operation_event(session, operation)
    session.flush()
    sub, term = _target(session, order)
    if sub:
        restriction = session.get(SubscriptionRestriction, sub.id)
        assert restriction is not None
        if order.kind == "renewal":
            from flexvpn.paid_mutations import renewal_rollback

            snapshot = renewal_rollback(session, term.id) if term else None
            if snapshot:
                sub.confirmed_term_id, sub.expiry_at = (
                    snapshot.previous_term_id,
                    snapshot.previous_expiry_at,
                )
                sub.activation_at = snapshot.previous_activation_at
                sub.state = (
                    "expired"
                    if snapshot.previous_state in ("active", "expired")
                    and (
                        (
                            snapshot.previous_expiry_at is not None
                            and snapshot.previous_expiry_at <= at
                        )
                        or snapshot.remaining_bytes == 0
                    )
                    else snapshot.previous_state
                )
                restriction.remaining_bytes = snapshot.remaining_bytes
            if snapshot or restriction.remaining_bytes is not None:
                restriction.reason = "ROLLBACK"
                sub.sync_status = "stale"
            else:
                session.delete(restriction)
            _provider_intent(session, case, "rollback")
        else:
            restriction.reason = "REFUNDED"
            from flexvpn.service_labels import release_label

            release_label(session, sub.id)
            _provider_intent(session, case, "revoke")
        _end_unusable_work(session, sub, case, at)
    _notify(session, case, "bank_pending" if case.bank_rial else "wallet_completed")


def _end_unusable_work(session: Session, sub: Subscription, case: RefundCase, at: datetime) -> None:
    """Service work queued before the refund (a link change, an admin's enable or disable) that
    can never run now: the refund left the service unusable (a refunded purchase, or a refunded
    renewal whose earlier rights are used up or elapsed). It fails here instead of retrying
    forever and holding the refund's panel effect, the service's polls and its removal."""
    from flexvpn.subscriptions import _operation_event

    session.flush()
    try:
        assert_service_available(session, sub.id)
        return  # still usable: the work runs once the refund's panel effect is applied
    except ValueError:
        pass
    for operation in session.scalars(
        select(ProviderOperation).where(
            ProviderOperation.subscription_id == sub.id,
            ProviderOperation.status == "pending",
            ProviderOperation.operation_type.in_(("disable", "enable", "rotate_link")),
        )
    ):
        # never started: it fails at the refund's time, exactly like a refunded operation
        operation.status, operation.started_at, operation.completed_at = "failed", at, at
        operation.evidence_ref, operation.error_code = str(case.id), "service_refunded"
        _operation_event(session, operation)
    session.flush()


def _case(session: Session, refund_id: UUID) -> tuple[RefundCase, ServiceOrder]:
    pipeline_lock(session)
    case = session.get(RefundCase, refund_id, with_for_update=True, populate_existing=True)
    if case is None:
        raise LookupError("Refund not found")
    return case, lock_order(session, case.order_id)


def review_refund(
    session: Session,
    actor: AuthenticatedAdmin,
    refund_id: UUID,
    *,
    key: str,
    approve: bool,
    reason: str | None = None,
) -> UUID:
    require_admin_permission(session, actor, PermissionCode.REFUNDS_REVIEW)
    if (
        type(approve) is not bool
        or (not approve and (not reason or not reason.strip()))
        or (reason and len(reason) > 1000)
    ):
        raise ValueError("Reject requires a reason")

    def effect() -> Outcome:
        case, order = _case(session, refund_id)
        if case.state != "PENDING_REVIEW":
            raise ValueError("Refund already decided")
        if approve:
            _finalize(session, case, order, reviewer_admin_id=actor.admin_id)
        else:
            case.state, case.rejection_reason, case.decided_at = "REJECTED", reason, now(session)
            case.reviewer_admin_id = actor.admin_id
            if case.subscription_id:
                restriction = session.get(SubscriptionRestriction, case.subscription_id)
                if restriction and restriction.remaining_bytes is not None:
                    restriction.reason, restriction.refund_id = "ROLLBACK", None
                elif restriction:
                    session.delete(restriction)
            _provider_intent(session, case, "resume")
            _notify(session, case, "rejected")
        record_admin_action(
            session,
            actor_admin_id=actor.admin_id,
            action=AuditAction.REFUND_REVIEWED,
            target_type=AuditTarget.REFUND,
            target_id=case.id,
        )
        return Outcome("refund", case.id)

    return execute_once(
        session,
        scope=f"refund.review.{actor.admin_id}",
        key=key,
        request={"id": str(refund_id), "approve": approve, "reason": reason},
        effect=effect,
    ).result_id


def mark_payout_paid(
    session: Session,
    actor: AuthenticatedAdmin,
    refund_id: UUID,
    *,
    key: str,
    reference: str | None = None,
    note: str | None = None,
) -> UUID:
    require_admin_permission(session, actor, PermissionCode.REFUNDS_PAYOUT)
    if reference and len(reference) > 200 or note and len(note) > 1000:
        raise ValueError("Payout metadata too long")

    def effect() -> Outcome:
        case, order = _case(session, refund_id)
        if session.get(RefundPayout, refund_id):
            return Outcome("refund", refund_id)
        if case.state != "BANK_PAYOUT_PENDING":
            raise ValueError("Bank payout not pending")
        settlement = session.get(OrderSettlement, order.id)
        payment = session.get(AcceptedPayment, settlement.payment_id) if settlement else None
        assert payment is not None
        entry = create_entry(
            session,
            description="Manual refund bank payout",
            business_reference=f"refund.payout.{case.id}",
            lines=[
                LineInput(
                    account_id=accounting_account(session, "refunds.bank_payable", "liability"),
                    side="debit",
                    amount_rials=case.bank_rial,
                ),
                LineInput(
                    account_id=accounting_account(
                        session, f"bank.{payment.destination_id.hex}", "asset"
                    ),
                    side="credit",
                    amount_rials=case.bank_rial,
                ),
            ],
        )
        post_entry(session, entry.id)
        session.add(
            RefundPayout(
                refund_id=case.id,
                actor_admin_id=actor.admin_id,
                journal_entry_id=entry.id,
                reference=reference,
                note=note,
            )
        )
        case.state = "COMPLETED"
        _notify(session, case, "bank_completed")
        record_admin_action(
            session,
            actor_admin_id=actor.admin_id,
            action=AuditAction.REFUND_PAID,
            target_type=AuditTarget.REFUND,
            target_id=case.id,
        )
        return Outcome("refund", case.id)

    return execute_once(
        session,
        scope=f"refund.payout.{actor.admin_id}",
        key=key,
        request={"id": str(refund_id), "reference": reference, "note": note},
        effect=effect,
    ).result_id


def claimed_card(session: Session, actor: AuthenticatedAdmin, refund_id: UUID) -> SecretStr:
    require_admin_permission(session, actor, PermissionCode.REFUNDS_REVIEW)
    value = session.get(RefundCard, refund_id)
    if value is None:
        raise LookupError("Card not found")
    record_admin_action(
        session,
        actor_admin_id=actor.admin_id,
        action=AuditAction.REFUND_CARD_READ,
        target_type=AuditTarget.REFUND,
        target_id=refund_id,
    )
    return SecretStr(value.card_number)


def voluntarily_delete(
    session: Session, actor: VerifiedCustomerPrincipal, subscription_id: UUID
) -> None:
    user = require_customer(session, actor)
    require_membership(session, user)
    pipeline_lock(session)
    sub = session.get(Subscription, subscription_id, with_for_update=True)
    if sub is None or sub.user_id != user:
        raise LookupError("Service not found")
    restriction = session.get(SubscriptionRestriction, sub.id)
    if restriction and restriction.reason == "VOLUNTARY_DELETE":
        return
    assert_service_available(session, sub.id)
    if restriction:
        restriction.reason, restriction.refund_id = "VOLUNTARY_DELETE", None
    else:
        session.add(SubscriptionRestriction(subscription_id=sub.id, reason="VOLUNTARY_DELETE"))
    from flexvpn.service_labels import release_label

    release_label(session, sub.id)
    session.add(
        SubscriptionEvent(
            subscription_id=sub.id,
            state=sub.state,
            effective_at=now(session),
            evidence_ref="customer_voluntary_delete_refund_forfeited",
        )
    )
    enqueue(
        session,
        event_type="subscription.voluntary_delete",
        aggregate_type="subscription",
        aggregate_id=sub.id,
        payload={"subscription_id": str(sub.id)},
        deduplication_key=f"subscription.delete.{sub.id}",
    )
    session.flush()
