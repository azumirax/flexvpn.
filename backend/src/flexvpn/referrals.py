"""One-level attribution and settlement-time cash commission; no external delivery."""

import secrets
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from flexvpn.access import PermissionCode
from flexvpn.admin_sessions import AuthenticatedAdmin, require_admin_permission
from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.idempotency import Outcome, execute_once
from flexvpn.identity import VerifiedCustomerPrincipal, require_customer
from flexvpn.ledger import LineInput, create_entry, post_entry
from flexvpn.models import (
    OrderFunding,
    ReferralCommission,
    ReferralInvite,
    ReferralPolicy,
    ReferralRelationship,
    ServiceOrder,
    User,
)
from flexvpn.outbox import enqueue
from flexvpn.payment_settlement import accounting_account
from flexvpn.promotions import has_paid_purchase, percentage
from flexvpn.sms_config import pipeline_lock
from flexvpn.wallet import lock_wallets


class ReferralRateInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    rate_bps: int = Field(strict=True, ge=0, le=10000)


def publish_rate(
    session: Session, actor: AuthenticatedAdmin, *, key: str, data: ReferralRateInput
) -> UUID:
    require_admin_permission(session, actor, PermissionCode.REFERRAL_MANAGE)

    def effect() -> Outcome:
        pipeline_lock(session)
        policy = ReferralPolicy(rate_bps=data.rate_bps, actor_admin_id=actor.admin_id)
        session.add(policy)
        session.flush()
        record_admin_action(
            session,
            actor_admin_id=actor.admin_id,
            action=AuditAction.PROMOTION_CONFIGURED,
            target_type=AuditTarget.REFERRAL_POLICY,
            target_id=policy.id,
        )
        return Outcome("referral_policy", policy.id)

    return execute_once(
        session,
        scope=f"referral.policy.{actor.admin_id}",
        key=key,
        request=data.model_dump(),
        effect=effect,
    ).result_id


def invitation(session: Session, actor: VerifiedCustomerPrincipal) -> str:
    user = require_customer(session, actor)
    # Invitations are never changed once created, so an existing one needs no row lock.
    existing = session.get(ReferralInvite, user)
    if existing is not None:
        return existing.token
    session.execute(select(User.id).where(User.id == user).with_for_update())
    invite = session.get(ReferralInvite, user)
    if invite is None:
        invite = ReferralInvite(user_id=user, token=secrets.token_urlsafe(24))
        session.add(invite)
        session.flush()
    return invite.token


def assign_referrer(session: Session, actor: VerifiedCustomerPrincipal, token: str) -> None:
    user = require_customer(session, actor)
    with session.begin_nested():
        pipeline_lock(session)
        invite = session.scalar(select(ReferralInvite).where(ReferralInvite.token == token))
        if invite is None:
            raise ValueError("Invalid referral invitation")
        existing = session.get(ReferralRelationship, user)
        if existing:
            if existing.referrer_id != invite.user_id:
                raise ValueError("Referral attribution is already assigned")
            return
        if has_paid_purchase(session, user):
            raise ValueError("Referral attribution requires onboarding before a paid purchase")
        cursor: UUID | None = invite.user_id
        seen = {user}
        while cursor is not None:
            if cursor in seen:
                raise ValueError("Circular or self referral is not permitted")
            seen.add(cursor)
            cursor = session.scalar(
                select(ReferralRelationship.referrer_id).where(
                    ReferralRelationship.user_id == cursor
                )
            )
        session.add(ReferralRelationship(user_id=user, referrer_id=invite.user_id))
        session.flush()


def commission_at_settlement(session: Session, order: ServiceOrder, funding: OrderFunding) -> None:
    relationship = session.get(ReferralRelationship, order.purchaser_user_id)
    if relationship is None:
        return
    policy = session.scalar(
        select(ReferralPolicy)
        .order_by(ReferralPolicy.created_at.desc(), ReferralPolicy.id.desc())
        .limit(1)
    )
    if policy is None:
        return
    base = funding.bank_base_remainder_rial + funding.cash_real_money_rial
    amount = percentage(base, policy.rate_bps)
    entry_id = None
    if amount:
        wallets = lock_wallets(session, relationship.referrer_id)
        cash = next(w for w in wallets if w.source == "cash")
        entry = create_entry(
            session,
            description="Direct referral commission",
            business_reference=f"referral.commission.{order.id}",
            lines=[
                LineInput(
                    account_id=accounting_account(session, "referrals.commission", "expense"),
                    side="debit",
                    amount_rials=amount,
                ),
                LineInput(account_id=cash.account_id, side="credit", amount_rials=amount),
            ],
        )
        post_entry(session, entry.id)
        entry_id = entry.id
        enqueue(
            session,
            event_type="referral.earned",
            aggregate_type="user",
            aggregate_id=relationship.referrer_id,
            payload={
                "rate_bps": policy.rate_bps,
                "amount_rial": amount,
                "template": "referral_earned",
            },
            deduplication_key=f"referral.earned.{order.id}",
        )
    session.add(
        ReferralCommission(
            order_id=order.id,
            referrer_id=relationship.referrer_id,
            policy_id=policy.id,
            base_rial=base,
            amount_rial=amount,
            journal_entry_id=entry_id,
        )
    )
    session.flush()


def joined_notice(session: Session, user_id: UUID) -> None:
    """Stage 5.5 (#86): one `referral.joined` intent when an attributed customer completes
    first onboarding (after the membership gate). Attribution itself is unchanged; a repeated
    /start, a second link or a rejected attribution never reaches here twice."""
    from flexvpn.models import OutboxEvent

    relationship = session.get(ReferralRelationship, user_id)
    if relationship is None:
        return
    key = f"referral.joined.{user_id}"
    if session.scalar(select(OutboxEvent.id).where(OutboxEvent.deduplication_key == key)):
        return
    enqueue(
        session,
        event_type="referral.joined",
        aggregate_type="user",
        aggregate_id=relationship.referrer_id,
        payload={"referee_id": str(user_id), "template": "referral_joined"},
        deduplication_key=key,
    )


def invite_detail(count: int) -> str:
    """Privacy-safe Persian copy for a window of unique valid invitations; no identities."""
    if count <= 1:
        return "دعوت موفق: یک کاربر جدید با لینک دعوت شما عضو شد."
    return f"دعوت‌های موفق: {count} کاربر جدید در یک ساعت اخیر با لینک دعوت شما عضو شدند."


def commission_detail(*, count: int, total_rial: int, rate_bps: int | None = None) -> str:
    """Credited commission of one window: exact toman (a rial remainder kept), never a balance."""
    if count <= 1 and rate_bps is not None:
        return notification_text(rate_bps=rate_bps, amount_rial=total_rial)
    whole, fraction = divmod(total_rial, 10)
    toman = f"{whole:,}" + (f".{fraction}" if fraction else "")
    if count <= 1:
        return (
            "یکی از زیرمجموعه‌های شما خرید یا تمدید انجام داد. "
            f"{toman} تومان پورسانت به کیف پول نقدی شما واریز شد."
        )
    return (
        f"{count} خرید یا تمدید زیرمجموعه‌ها در یک ساعت اخیر پورسانت داشت. "
        f"جمع پورسانت واریزشده به کیف پول نقدی شما: {toman} تومان."
    )


def notification_text(*, rate_bps: int, amount_rial: int) -> str:
    """Privacy-safe Persian copy, with exact percentage and toman strings; no identities."""
    percentage(amount_rial, rate_bps)  # Validate canonical types and bounds.
    whole_rate, fraction_rate = divmod(rate_bps, 100)
    rate = str(whole_rate)
    if fraction_rate:
        rate += "." + f"{fraction_rate:02d}".rstrip("0")
    whole_toman, fraction_toman = divmod(amount_rial, 10)
    toman = str(whole_toman) + (f".{fraction_toman}" if fraction_toman else "")
    return (
        "یکی از زیرمجموعه‌های شما خرید یا تمدید انجام داد. "
        f"کمیسیون {rate}% برابر با {toman} تومان به کیف پول نقدی شما افزوده شد."
    )
