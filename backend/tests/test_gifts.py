# ruff: noqa: F811
from paid_fixtures import create_order
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from threading import Barrier
from uuid import uuid4

import pytest
from gift_helpers import CurrentLinkFixture, renewal_confirmation
from paid_fixtures import availability
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_orders_wallet import credit, data  # noqa: F401
from test_payments import setup, submit  # noqa: F401
from test_refunds import CARD, deliver, observe, policy

from flexvpn import gifts, orders, payments, promotions, referrals, refunds, subscriptions
from flexvpn.customer_controls import buyer_predicate, set_block
from flexvpn.identity import VerifiedCustomerPrincipal, link_telegram_identity
from flexvpn.models import (
    AcceptedPayment,
    AdminAuditLog,
    DiscountRedemption,
    GiftConfirmation,
    OrderFunding,
    OrderSettlement,
    OutboxEvent,
    PaymentAttempt,
    PaymentReview,
    PromotionalAllocation,
    ProviderOperation,
    RefundCase,
    ServiceOrder,
    SubscriptionTerm,
    User,
    WalletHold,
)
from flexvpn.payment_matching import reevaluate_attempt
from flexvpn.payment_review import DecisionInput, decide_review
from flexvpn.payment_settlement import settle_wallet_order
from flexvpn.providers.base import VerifiedOperationSuccess
from flexvpn.wallet import read_wallets


def confirm(s, data, key=None):
    return gifts.create_gift_order(
        s,
        data.actor,
        key=key or str(uuid4()),
        product_id=data.product_id,
        confirmation=gifts.ConfirmedGift(gifts.resolve_recipient(s, data.actor, "222")),
    )


def paid(s, data, cash=500001):
    credit(s, data, cash=cash)
    gift = confirm(s, data)
    orders.reserve_funding(
        s,
        data.actor,
        gift.order_id,
        key=str(uuid4()),
        mode="cash",
        verification=availability(s, gift.order_id),
    )
    settle_wallet_order(
        s, data.actor, gift.order_id, key=str(uuid4()), verification=availability(s, gift.order_id)
    )
    return gift.order_id


def delivered(s, owner, data):
    oid = paid(s, data)
    sub = deliver(s, owner, replace(data, actor=data.recipient), oid)
    return oid, sub


def bank_gift(engine, setup, data, owner, cash=0):
    with Session(engine) as s, s.begin():
        credit(s, data, cash=cash, promotional=999999)
        gift = confirm(s, data)
        orders.reserve_funding(
            s,
            data.actor,
            gift.order_id,
            key="fund",
            mode="combined",
            verification=availability(s, gift.order_id),
        )
        attempt = payments.create_attempt(
            s, data.actor, gift.order_id, key="attempt", verification=availability(s, gift.order_id)
        )
    submit(engine, setup, data, attempt)
    with Session(engine) as s, s.begin():
        aid = s.scalar(select(PaymentAttempt.id).where(PaymentAttempt.order_id == gift.order_id))
        reevaluate_attempt(s, aid)
        review = s.scalar(select(PaymentReview).where(PaymentReview.attempt_id == aid))
        decide_review(
            s,
            owner.principal,
            review.id,
            key="accept",
            data=DecisionInput(
                action="ACCEPT",
                note="Synthetic verified transfer",
                actual_amount_rial=attempt.expected_amount_rial,
            ),
        )
    return gift.order_id


@pytest.mark.parametrize("lookup", ["222", "۲۲۲", "٢٢٢", "recipient", "@Recipient", "RECIPIENT"])
def test_exact_recipient_lookup(engine, data, lookup):
    with Session(engine) as s, s.begin():
        link_telegram_identity(s, telegram_id=222, username="Recipient")
        value = gifts.resolve_recipient(s, data.actor, lookup)
        assert value.beneficiary_user_id == data.recipient.user_id
        assert value.identity.model_dump() == {"telegram_id": 222, "username": "Recipient"}


@pytest.mark.parametrize(
    "lookup", ["999", "111", "@buyer", "reci", "@none", "-222", "0", str(2**63), "", "%"]
)
def test_missing_self_and_fuzzy_lookup_generic(engine, data, lookup):
    with Session(engine) as s, s.begin():
        link_telegram_identity(s, telegram_id=111, username="buyer")
        link_telegram_identity(s, telegram_id=222, username="recipient")
        with pytest.raises(PermissionError, match=gifts.UNAVAILABLE):
            gifts.resolve_recipient(s, data.actor, lookup)


@pytest.mark.parametrize(
    "reason", ["ambiguous", "stale", "missing_timestamp", "inactive", "blocked"]
)
def test_unavailable_username_generic(engine, data, phase2_owner, reason):
    with Session(engine) as s, s.begin():
        ident = link_telegram_identity(s, telegram_id=222, username="recipient")
        if reason == "ambiguous":
            link_telegram_identity(s, telegram_id=333, username="RECIPIENT")
        elif reason == "stale":
            ident.username_verified_at = datetime.now(UTC) - timedelta(days=2)
        elif reason == "missing_timestamp":
            ident.username_verified_at = None
        elif reason == "inactive":
            s.get(User, data.recipient.user_id).is_active = False
        else:
            set_block(
                s,
                phase2_owner.principal,
                key="block",
                user_id=data.recipient.user_id,
                blocked=True,
                reason="synthetic",
            )
        s.flush()
        with pytest.raises(PermissionError, match=gifts.UNAVAILABLE):
            gifts.resolve_recipient(s, data.actor, "@recipient")


def test_channel_gate_applies_only_to_purchaser(engine, data, phase2_owner):
    from flexvpn.customer_controls import ChannelConfiguration, save_configuration
    from flexvpn.models import MembershipCheck

    with Session(engine) as s, s.begin():
        config_id = save_configuration(
            s,
            phase2_owner.principal,
            key="channels",
            data=ChannelConfiguration.model_validate(
                {
                    "enabled": True,
                    "channels": [
                        {"chat_id": -100123, "title": "Fixture", "join_url": "https://t.me/fixture"}
                    ],
                }
            ),
        )
        with pytest.raises(PermissionError):
            gifts.resolve_recipient(s, data.actor, "222")
        s.add(
            MembershipCheck(
                user_id=data.actor.user_id,
                configuration_id=config_id,
                verified=True,
                checked_at=datetime.now(UTC),
                valid_until=datetime.now(UTC) + timedelta(minutes=5),
            )
        )
        s.flush()
        assert confirm(s, data).recipient.telegram_id == 222


def test_snapshot_retry_and_identity_change(engine, data):
    with Session(engine) as s, s.begin():
        link_telegram_identity(s, telegram_id=222, username="recipient")
        context = gifts.ConfirmedGift(gifts.resolve_recipient(s, data.actor, "@recipient"))
        gift = gifts.create_gift_order(
            s, data.actor, key="confirm", product_id=data.product_id, confirmation=context
        )
        link_telegram_identity(s, telegram_id=222, username="new_name")
        assert (
            gifts.create_gift_order(
                s, data.actor, key="confirm", product_id=data.product_id, confirmation=context
            )
            == gift
        )
        assert s.get(GiftConfirmation, gift.order_id).recipient_username == "recipient"
        with pytest.raises(PermissionError):
            gifts.create_gift_order(
                s, data.actor, key="new_confirm", product_id=data.product_id, confirmation=context
            )
        assert s.scalar(select(func.count()).select_from(GiftConfirmation)) == 1
        assert (
            s.scalar(
                select(func.count())
                .select_from(AdminAuditLog)
                .where(AdminAuditLog.action == "gift.confirmed")
            )
            == 1
        )


@pytest.mark.parametrize(
    "mode,wallet,cash",
    [
        ("cash", True, 500001),
        ("cash", True, 100000),
        ("cash", False, 500001),
        ("combined", True, 100000),
        ("combined", False, 0),
    ],
)
def test_gift_cash_and_bank_never_promotional(engine, data, mode, wallet, cash):
    with Session(engine) as s, s.begin():
        credit(s, data, cash=cash, promotional=999999)
        gift = confirm(s, data)
        view = orders.reserve_funding(
            s,
            data.actor,
            gift.order_id,
            key="fund",
            mode=mode,
            use_wallet=wallet,
            verification=availability(s, gift.order_id),
        )
        assert view.funding.promotional_contribution_rial == 0
        assert view.funding.cash_contribution_rial == (cash if wallet else 0)
        assert view.funding.bank_base_remainder_rial == 500001 - (cash if wallet else 0)
        assert s.scalar(select(func.count()).select_from(PromotionalAllocation)) == 0
        assert (
            next(
                w for w in read_wallets(s, data.actor) if w.source == "promotional"
            ).available_balance_rial
            == 999999
        )


@pytest.mark.parametrize("wallet", [True, False])
def test_bonus_rejected_even_bank_only(engine, data, wallet):
    with Session(engine) as s, s.begin():
        gift = confirm(s, data)
        with pytest.raises(ValueError, match="cash or bank"):
            orders.reserve_funding(
                s,
                data.actor,
                gift.order_id,
                key="fund",
                mode="bonus",
                use_wallet=wallet,
                verification=availability(s, gift.order_id),
            )
        assert s.get(OrderFunding, gift.order_id) is None


def test_raw_ids_cannot_bypass_confirmation(engine, data):
    with Session(engine) as s, s.begin():
        with pytest.raises(PermissionError, match="confirmation"):
            create_order(
                s,
                data.actor,
                key="raw",
                data=orders.OrderInput(
                    product_id=data.product_id, beneficiary_user_id=data.recipient.user_id
                ),
            )
        with pytest.raises(ValidationError):
            orders.OrderInput.model_validate(
                {
                    "product_id": data.product_id,
                    "beneficiary_user_id": data.recipient.user_id,
                    "confirmation": {},
                }
            )
        with pytest.raises(TypeError):
            gifts.resolve_renewal_target(s, data.actor, uuid4(), CurrentLinkFixture(None))


def test_paid_gift_buyer_privacy_ownership_outbox_and_refund(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        policy(s, phase2_owner)
        oid, sub = delivered(s, phase2_owner, data)
        assert sub.user_id == data.recipient.user_id
        assert promotions.has_paid_purchase(s, data.actor.user_id)
        assert not promotions.has_paid_purchase(s, data.recipient.user_id)
        assert list(s.scalars(select(User.id).where(buyer_predicate()))) == [data.actor.user_id]
        with pytest.raises(LookupError):
            gifts.require_subscription_owner(s, data.actor, sub.id)
        assert gifts.require_subscription_owner(s, data.recipient, sub.id) == sub.id
        with pytest.raises(LookupError):
            orders.read_order(s, data.recipient, oid)
        with pytest.raises(LookupError):
            refunds.request_refund(s, data.recipient, oid, key="wrong")
        safe = gifts.read_gift(s, data.actor, oid).model_dump_json()
        assert sub.provider_account_id not in safe and str(sub.id) not in safe
        received = gifts.read_received_gift(s, data.recipient, oid).model_dump()
        assert set(received) == {
            "sender",
            "kind",
            "traffic_bytes",
            "duration_days",
            "fulfillment_status",
        }
        settle_wallet_order(s, data.actor, oid, key="retry", verification=availability(s, oid))
        events = list(s.scalars(select(OutboxEvent).where(OutboxEvent.event_type.like("gift.%"))))
        assert len(events) == 4
        assert all(
            not {"amount_rial", "provider_account_id", "subscription_url", "qr", "usage"}
            & e.payload.keys()
            for e in events
        )
        rid = refunds.request_refund(s, data.actor, oid, key="refund")
        assert refunds.request_refund(s, data.actor, oid, key="retry-refund") == rid
        case = s.get(RefundCase, rid)
        assert (
            case.user_id == data.actor.user_id and case.cash_rial == 500001 and case.promo_rial == 0
        )
        assert (
            next(
                w for w in read_wallets(s, data.actor) if w.source == "cash"
            ).available_balance_rial
            == 500001
        )
        with pytest.raises(ValueError, match="Refund"):
            subscriptions.prepare_paid_subscription(
                s, user_id=data.recipient.user_id, product_id=data.product_id, source_ref=oid
            )


@pytest.mark.parametrize("cash", [0, 100000])
def test_bank_gift_payment_and_refund_purchaser(engine, setup, data, phase2_owner, cash):
    oid = bank_gift(engine, setup, data, phase2_owner, cash)
    with Session(engine) as s, s.begin():
        settlement = s.get(OrderSettlement, oid)
        assert s.get(AcceptedPayment, settlement.payment_id).user_id == data.actor.user_id
        rid = refunds.request_refund(
            s,
            phase2_owner.principal,
            oid,
            key="refund",
            category="SERVICE_NOT_DELIVERED",
            card=CARD,
        )
        case = s.get(RefundCase, rid)
        assert (
            case.user_id == data.actor.user_id
            and case.cash_rial == cash
            and case.bank_rial == 500001 - cash
        )
        assert case.promo_rial == 0
        refunds.review_refund(s, phase2_owner.principal, rid, key="approve", approve=True)
        assert case.state == "BANK_PAYOUT_PENDING"


def test_deletion_forfeits_purchaser_refund(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        policy(s, phase2_owner)
        oid, sub = delivered(s, phase2_owner, data)
        refunds.voluntarily_delete(s, data.recipient, sub.id)
        with pytest.raises(ValueError, match="DELET"):
            refunds.request_refund(s, data.actor, oid, key="refund")
        assert gifts.read_gift(s, data.actor, oid).fulfillment_status == "deleted"


def test_recipient_block_after_payment_fences_delivery_and_preserves_refund(
    engine, data, phase2_owner
):
    with Session(engine) as s, s.begin():
        oid = paid(s, data)
        set_block(
            s,
            phase2_owner.principal,
            key="block",
            user_id=data.recipient.user_id,
            blocked=True,
            reason="synthetic",
        )
        assert gifts.read_gift(s, data.actor, oid).fulfillment_status == "delivery_unavailable"
        with pytest.raises(ValueError, match="delivery unavailable"):
            refunds.assert_fulfillable(s, oid)
        rid = refunds.request_refund(
            s, phase2_owner.principal, oid, key="refund", category="SERVICE_NOT_DELIVERED"
        )
        assert s.get(RefundCase, rid).state == "COMPLETED"


def test_renewal_trusted_target_rotation_and_owner(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        _, sub = delivered(s, phase2_owner, data)
        context = renewal_confirmation(s, data.actor, sub)
        context.current_link.current = False
        with pytest.raises(PermissionError):
            gifts.create_gift_order(
                s, data.actor, key="stale", product_id=data.product_id, confirmation=context
            )
        target = gifts.VerifiedGiftRenewalTarget(sub.id, data.actor.user_id, uuid4())
        with pytest.raises(PermissionError):
            gifts.resolve_renewal_target(s, data.actor, target, CurrentLinkFixture(target))


def test_gift_renewal_entitlement_rollback_and_fence(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        policy(s, phase2_owner)
        _, sub = delivered(s, phase2_owner, data)
        observe(s, sub, remaining=2000000000)
        previous, expiry = sub.confirmed_term_id, sub.expiry_at
        context = renewal_confirmation(s, data.actor, sub)
        gift = gifts.create_gift_order(
            s, data.actor, key="renew", product_id=data.product_id, confirmation=context
        )
        credit(s, data, cash=500001)
        orders.reserve_funding(
            s,
            data.actor,
            gift.order_id,
            key="fund",
            mode="combined",
            verification=availability(s, gift.order_id),
        )
        settle_wallet_order(
            s, data.actor, gift.order_id, key="settle", verification=availability(s, gift.order_id)
        )
        effective = datetime.now(UTC)
        op = subscriptions.prepare_renewal(
            s,
            subscription_id=sub.id,
            product_id=data.product_id,
            source_ref=gift.order_id,
            effective_at=effective,
        )
        term = s.get(SubscriptionTerm, op.term_id)
        assert (
            term.resulting_bytes == 12000000001
            and term.intended_expiry_at == effective + timedelta(days=30)
        )
        subscriptions.start_operation(s, op.id)
        subscriptions.apply_verified_operation_success(
            s,
            VerifiedOperationSuccess(
                op.id,
                sub.provider_connection_id,
                sub.provider_account_id,
                datetime.now(UTC),
                "fixture:renew",
            ),
        )
        observe(s, sub)
        refunds.request_refund(s, data.actor, gift.order_id, key="refund")
        assert (
            sub.user_id == data.recipient.user_id
            and sub.confirmed_term_id == previous
            and sub.expiry_at == expiry
        )
        with pytest.raises(ValueError, match="Refund"):
            subscriptions.start_operation(s, op.id)


def race(engine, actions):
    barrier = Barrier(len(actions))

    def run(action):
        barrier.wait()
        try:
            with Session(engine) as s, s.begin():
                return action(s)
        except (ValueError, PermissionError, LookupError) as error:
            return type(error).__name__

    with ThreadPoolExecutor(max_workers=len(actions)) as pool:
        return list(pool.map(run, actions))


def test_concurrent_duplicate_confirmation_funding_settlement(engine, data):
    results = race(engine, [lambda s: confirm(s, data, "same").order_id] * 4)
    assert len(set(results)) == 1
    oid = results[0]
    with Session(engine) as s, s.begin():
        credit(s, data, cash=500001)
    results = race(
        engine,
        [
            lambda s: (
                orders.reserve_funding(
                    s,
                    data.actor,
                    oid,
                    key="fund",
                    mode="combined",
                    verification=availability(s, oid),
                ).id
            )
        ]
        * 4,
    )
    assert results == [oid] * 4
    results = race(
        engine,
        [
            lambda s: settle_wallet_order(
                s, data.actor, oid, key="settle", verification=availability(s, oid)
            )
        ]
        * 4,
    )
    assert results == [oid] * 4
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(GiftConfirmation)) == 1
        assert s.scalar(select(func.count()).select_from(OrderSettlement)) == 1
        assert s.scalar(select(func.count()).select_from(WalletHold)) == 1
        assert (
            s.scalar(
                select(func.count())
                .select_from(OutboxEvent)
                .where(OutboxEvent.event_type == "gift.settled")
            )
            == 2
        )


def test_concurrent_refund_delete(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        policy(s, phase2_owner)
        oid, sub = delivered(s, phase2_owner, data)
        sid = sub.id
    results = race(
        engine,
        [
            lambda s: refunds.request_refund(s, data.actor, oid, key="refund"),
            lambda s: refunds.voluntarily_delete(s, data.recipient, sid),
        ],
    )
    assert results.count("ValueError") == 1


def test_concurrent_settlement_block(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        credit(s, data, cash=500001)
        oid = confirm(s, data).order_id
        orders.reserve_funding(
            s, data.actor, oid, key="fund", mode="cash", verification=availability(s, oid)
        )
    race(
        engine,
        [
            lambda s: settle_wallet_order(
                s, data.actor, oid, key="settle", verification=availability(s, oid)
            ),
            lambda s: set_block(
                s,
                phase2_owner.principal,
                key="block",
                user_id=data.recipient.user_id,
                blocked=True,
                reason="synthetic",
            ),
        ],
    )
    with Session(engine) as s, s.begin():
        assert s.get(OrderSettlement, oid) is not None
        with pytest.raises(ValueError, match="delivery unavailable"):
            refunds.assert_fulfillable(s, oid)


def test_admin_safe_gift_view(engine, data, phase2_browser):
    with Session(engine) as s, s.begin():
        oid = confirm(s, data).order_id
    response = phase2_browser.get(f"/admin/gifts/{oid}")
    assert response.status_code == 200
    assert response.json()["beneficiary_user_id"] == str(data.recipient.user_id)
    assert (
        not {"provider_account_id", "subscription_url", "qr", "cost_per_gb_rial"}
        & response.json().keys()
    )
    assert phase2_browser.get("/admin/gifts").json()[0]["order_id"] == str(oid)


@pytest.mark.parametrize("spent", [False, True])
def test_gift_discount_referral_purchaser_only_and_refund(engine, setup, data, phase2_owner, spent):
    from flexvpn.customer_controls import WalletAdjustmentInput, adjust_wallet
    from flexvpn.models import ReferralCommission

    with Session(engine) as s, s.begin():
        buyer_ref = VerifiedCustomerPrincipal(link_telegram_identity(s, telegram_id=333).user_id)
        recipient_ref = VerifiedCustomerPrincipal(
            link_telegram_identity(s, telegram_id=444).user_id
        )
        referrals.assign_referrer(s, data.actor, referrals.invitation(s, buyer_ref))
        referrals.assign_referrer(s, data.recipient, referrals.invitation(s, recipient_ref))
        referrals.publish_rate(
            s, phase2_owner.principal, key="rate", data=referrals.ReferralRateInput(rate_bps=1000)
        )
        promotions.save_discount(
            s,
            phase2_owner.principal,
            key="code",
            data=promotions.DiscountInput(
                code="GIFT", kind="fixed", value=50001, new_user_only=True, max_uses_per_user=1
            ),
        )
        oid = confirm(s, data).order_id
        promotions.apply_discount(s, data.actor, oid, key="discount", code="GIFT")
        orders.reserve_funding(
            s, data.actor, oid, key="fund", mode="cash", verification=availability(s, oid)
        )
        attempt = payments.create_attempt(
            s, data.actor, oid, key="attempt", verification=availability(s, oid)
        )
    from test_promotions_controls import accept_bank

    accept_bank(engine, data, setup, phase2_owner, attempt)
    with Session(engine) as s, s.begin():
        commission = s.get(ReferralCommission, oid)
        assert commission.referrer_id == buyer_ref.user_id
        assert commission.base_rial == 450000 and commission.amount_rial == 45000
        assert s.scalar(select(func.count()).select_from(ReferralCommission)) == 1
        assert s.get(DiscountRedemption, oid).user_id == data.actor.user_id
        assert (
            next(
                w for w in read_wallets(s, recipient_ref) if w.source == "cash"
            ).available_balance_rial
            == 0
        )
        if spent:
            adjust_wallet(
                s,
                phase2_owner.principal,
                key="spent",
                data=WalletAdjustmentInput(
                    user_id=buyer_ref.user_id,
                    action="zero_cash",
                    reason="Synthetic spent commission",
                ),
            )
        rid = refunds.request_refund(
            s,
            phase2_owner.principal,
            oid,
            key="refund",
            category="SERVICE_NOT_DELIVERED",
            card=CARD,
        )
        refunds.review_refund(s, phase2_owner.principal, rid, key="approve", approve=True)
        from flexvpn.models import RefundEffect

        effect = s.scalar(
            select(RefundEffect).where(
                RefundEffect.refund_id == rid,
                RefundEffect.kind == ("referral_unrecovered" if spent else "referral_recovered"),
            )
        )
        assert effect.amount_rial == 45000
        assert s.get(DiscountRedemption, oid) is not None
        assert promotions.has_paid_purchase(s, data.actor.user_id)
        assert not promotions.has_paid_purchase(s, data.recipient.user_id)
        assert (
            next(w for w in read_wallets(s, buyer_ref) if w.source == "cash").available_balance_rial
            == 0
        )


@pytest.mark.parametrize("blocked", [False, True])
def test_refund_renewal_restores_prior_gift_even_when_blocked(engine, data, phase2_owner, blocked):
    with Session(engine) as s, s.begin():
        policy(s, phase2_owner)
        _, sub = delivered(s, phase2_owner, data)
        observe(s, sub, remaining=2000000000)
        previous, expiry = sub.confirmed_term_id, sub.expiry_at
        context = renewal_confirmation(s, data.actor, sub)
        gift = gifts.create_gift_order(
            s, data.actor, key="renew", product_id=data.product_id, confirmation=context
        )
        credit(s, data, cash=500001)
        orders.reserve_funding(
            s,
            data.actor,
            gift.order_id,
            key="fund",
            mode="cash",
            verification=availability(s, gift.order_id),
        )
        settle_wallet_order(
            s, data.actor, gift.order_id, key="settle", verification=availability(s, gift.order_id)
        )
        op = subscriptions.prepare_renewal(
            s,
            subscription_id=sub.id,
            product_id=data.product_id,
            source_ref=gift.order_id,
            effective_at=datetime.now(UTC),
        )
        subscriptions.start_operation(s, op.id)
        subscriptions.apply_verified_operation_success(
            s,
            VerifiedOperationSuccess(
                op.id,
                sub.provider_connection_id,
                sub.provider_account_id,
                datetime.now(UTC),
                "fixture:renew",
            ),
        )
        observe(s, sub)
        if blocked:
            set_block(
                s,
                phase2_owner.principal,
                key="block",
                user_id=sub.user_id,
                blocked=True,
                reason="synthetic",
            )
        refunds.request_refund(s, data.actor, gift.order_id, key="refund")
        assert (sub.confirmed_term_id, sub.expiry_at) == (previous, expiry)


@pytest.mark.parametrize("other_gift", [True, False])
def test_concurrent_gift_renewal_vs_gift_or_normal(engine, data, phase2_owner, other_gift):
    with Session(engine) as s, s.begin():
        _, sub = delivered(s, phase2_owner, data)
        observe(s, sub)
        gift = gifts.create_gift_order(
            s,
            data.actor,
            key="renew",
            product_id=data.product_id,
            confirmation=renewal_confirmation(s, data.actor, sub),
        )
        credit(s, data, cash=500001)
        orders.reserve_funding(
            s,
            data.actor,
            gift.order_id,
            key="fund",
            mode="cash",
            verification=availability(s, gift.order_id),
        )
        settle_wallet_order(
            s, data.actor, gift.order_id, key="settle", verification=availability(s, gift.order_id)
        )
        if other_gift:
            other = VerifiedCustomerPrincipal(link_telegram_identity(s, telegram_id=555).user_id)
            view = gifts.create_gift_order(
                s,
                other,
                key="renew",
                product_id=data.product_id,
                confirmation=renewal_confirmation(s, other, sub),
            )
            second_id = view.order_id
        else:
            other = data.recipient
            second_id = create_order(
                s,
                other,
                key="renew",
                data=orders.OrderInput(
                    product_id=data.product_id,
                    beneficiary_user_id=other.user_id,
                    kind="renewal",
                    target_subscription_id=sub.id,
                ),
            ).id
        from flexvpn.customer_controls import WalletAdjustmentInput, adjust_wallet

        adjust_wallet(
            s,
            phase2_owner.principal,
            key="other_cash",
            data=WalletAdjustmentInput(
                user_id=other.user_id, action="cash_grant", amount_rial=500001, reason="synthetic"
            ),
        )
        orders.reserve_funding(
            s, other, second_id, key="fund", mode="cash", verification=availability(s, second_id)
        )
        with pytest.raises(ValueError, match="already accepted"):
            settle_wallet_order(
                s, other, second_id, key="settle", verification=availability(s, second_id)
            )
        assert s.get(ServiceOrder, second_id).status == "reserved"
        sid = sub.id
    results = race(
        engine,
        [
            lambda s: (
                subscriptions.prepare_renewal(
                    s,
                    subscription_id=sid,
                    product_id=data.product_id,
                    source_ref=gift.order_id,
                    effective_at=datetime.now(UTC),
                ).id
            ),
            lambda s: (
                subscriptions.prepare_renewal(
                    s,
                    subscription_id=sid,
                    product_id=data.product_id,
                    source_ref=second_id,
                    effective_at=datetime.now(UTC),
                ).id
            ),
        ],
    )
    assert results.count("ValueError") == 1
    with Session(engine) as s:
        assert (
            s.scalar(
                select(func.count())
                .select_from(SubscriptionTerm)
                .where(
                    SubscriptionTerm.subscription_id == sid,
                    SubscriptionTerm.grant_kind == "renewal",
                )
            )
            == 1
        )


def test_concurrent_gift_payment_cancellation(engine, data):
    with Session(engine) as s, s.begin():
        credit(s, data, cash=500001)
        oid = confirm(s, data).order_id
        orders.reserve_funding(
            s, data.actor, oid, key="fund", mode="cash", verification=availability(s, oid)
        )
    results = race(
        engine,
        [
            lambda s: settle_wallet_order(
                s, data.actor, oid, key="settle", verification=availability(s, oid)
            ),
            lambda s: orders.close_order(s, data.actor, oid, key="cancel").id,
        ],
    )
    assert results.count("ValueError") == 1
    with Session(engine) as s:
        status = s.get(ServiceOrder, oid).status
        assert status in {"paid", "cancelled"}
        assert (s.get(OrderSettlement, oid) is not None) == (status == "paid")


def test_recipient_deletion_during_bank_review_denied(engine, setup, data, phase2_owner):
    oid = bank_gift(engine, setup, data, phase2_owner)
    with Session(engine) as s, s.begin():
        policy(s, phase2_owner)
        sub = deliver(s, phase2_owner, replace(data, actor=data.recipient), oid)
        rid = refunds.request_refund(s, data.actor, oid, key="refund", card=CARD)
        with pytest.raises(ValueError, match="unavailable"):
            refunds.voluntarily_delete(s, data.recipient, sub.id)
        expiry = sub.expiry_at
        refunds.review_refund(
            s,
            phase2_owner.principal,
            rid,
            key="reject",
            approve=False,
            reason="Synthetic reviewed evidence",
        )
        assert sub.expiry_at == expiry
        refunds.voluntarily_delete(s, data.recipient, sub.id)


def test_blocked_running_gift_can_reconcile_failure(engine, data, phase2_owner):
    from test_subscriptions import CONNECTION

    from flexvpn import provider_config

    with Session(engine) as s, s.begin():
        oid = paid(s, data)
        connection = provider_config.create_connection(
            s, phase2_owner.principal, provider_config.ConnectionInput(**CONNECTION)
        )
        group = provider_config.create_group(
            s,
            phase2_owner.principal,
            connection.id,
            provider_config.GroupInput(name="all", external_id="fixture"),
        )
        provider_config.create_mapping(s, phase2_owner.principal, data.version_id, group.id)
        subscriptions.prepare_paid_subscription(
            s, user_id=data.recipient.user_id, product_id=data.product_id, source_ref=oid
        )
        op = s.scalar(select(ProviderOperation).where(ProviderOperation.business_key == oid))
        subscriptions.start_operation(s, op.id)
        set_block(
            s,
            phase2_owner.principal,
            key="block",
            user_id=data.recipient.user_id,
            blocked=True,
            reason="synthetic",
        )
        with pytest.raises(ValueError, match="delivery unavailable"):
            subscriptions.apply_verified_operation_success(
                s,
                VerifiedOperationSuccess(
                    op.id, connection.id, "fixture", datetime.now(UTC), "fixture:late"
                ),
            )
        subscriptions.record_operation_problem(
            s,
            op.id,
            status=subscriptions.OperationStatus.FAILED,
            evidence_ref="fixture:failure",
            error_code="not_delivered",
        )
        rid = refunds.request_refund(
            s, phase2_owner.principal, oid, key="refund", category="SERVICE_NOT_DELIVERED"
        )
        assert s.get(RefundCase, rid).state == "COMPLETED"


def test_frozen_gift_quote_and_wrong_owner_fulfillment(engine, data, phase2_owner):
    from test_subscriptions import CONNECTION

    from flexvpn import catalog, provider_config

    with Session(engine) as s, s.begin():
        oid = paid(s, data)
        connection = provider_config.create_connection(
            s, phase2_owner.principal, provider_config.ConnectionInput(**CONNECTION)
        )
        group = provider_config.create_group(
            s,
            phase2_owner.principal,
            connection.id,
            provider_config.GroupInput(name="all", external_id="fixture"),
        )
        provider_config.create_mapping(s, phase2_owner.principal, data.version_id, group.id)
        catalog.publish_version(
            s,
            phase2_owner.principal,
            data.product_id,
            catalog.VersionInput(
                traffic_bytes=999, duration_days=1, selling_price_rials=123, cost_per_gb_rials=2
            ),
        )
        with pytest.raises(ValueError, match="beneficiary"):
            subscriptions.prepare_paid_subscription(
                s, user_id=data.actor.user_id, product_id=data.product_id, source_ref=oid
            )
        sub = subscriptions.prepare_paid_subscription(
            s, user_id=data.recipient.user_id, product_id=data.product_id, source_ref=oid
        )
        term = s.scalar(select(SubscriptionTerm).where(SubscriptionTerm.subscription_id == sub.id))
        assert (
            term.product_version_id == data.version_id
            and term.traffic_bytes == 10000000001
            and term.duration_days == 30
        )


def test_renewal_current_plan_and_compatible_group(engine, data, phase2_owner):
    from flexvpn import catalog

    with Session(engine) as s, s.begin():
        _, sub = delivered(s, phase2_owner, data)
        context = renewal_confirmation(s, data.actor, sub)
        catalog.set_product_state(
            s, phase2_owner.principal, data.product_id, catalog.Availability.DISABLED
        )
        with pytest.raises(ValueError, match="unavailable"):
            gifts.create_gift_order(
                s, data.actor, key="renew", product_id=data.product_id, confirmation=context
            )


def test_gift_admin_permission_revocation(engine, data, phase2_owner, phase2_browser):
    from flexvpn.models import Admin

    with Session(engine) as s, s.begin():
        oid = confirm(s, data).order_id
        s.get(Admin, phase2_owner.principal.admin_id).is_active = False
    assert phase2_browser.get(f"/admin/gifts/{oid}").status_code in {401, 403}


@pytest.mark.parametrize("change", ["username", "block"])
def test_confirmation_vs_identity_or_block_change(engine, data, phase2_owner, change):
    with Session(engine) as s, s.begin():
        link_telegram_identity(s, telegram_id=222, username="recipient")
        context = gifts.ConfirmedGift(gifts.resolve_recipient(s, data.actor, "@recipient"))

    def mutate(s):
        if change == "username":
            link_telegram_identity(s, telegram_id=222, username="changed")
        else:
            set_block(
                s,
                phase2_owner.principal,
                key="block",
                user_id=data.recipient.user_id,
                blocked=True,
                reason="synthetic",
            )

    results = race(
        engine,
        [
            lambda s: (
                gifts.create_gift_order(
                    s, data.actor, key="confirm", product_id=data.product_id, confirmation=context
                ).order_id
            ),
            mutate,
        ],
    )
    with Session(engine) as s:
        values = list(s.scalars(select(GiftConfirmation)))
        assert len(values) == (0 if results[0] == "PermissionError" else 1)
        if values:
            assert (
                values[0].recipient_telegram_id == 222
                and values[0].recipient_username == "recipient"
            )


def test_current_alternative_regular_plan_allowed(engine, data, phase2_owner):
    from test_catalog import seed

    from flexvpn import provider_config

    with Session(engine) as s, s.begin():
        _, sub = delivered(s, phase2_owner, data)
        _, product, version = seed(s, phase2_owner)
        provider_config.create_mapping(s, phase2_owner.principal, version.id, sub.provider_group_id)
        gift = gifts.create_gift_order(
            s,
            data.actor,
            key="other_plan",
            product_id=product.id,
            confirmation=renewal_confirmation(s, data.actor, sub),
        )
        assert gift.product_version_id == version.id and product.id != data.product_id


def test_refund_vs_gift_renewal_fulfillment(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        policy(s, phase2_owner)
        oid, sub = delivered(s, phase2_owner, data)
        observe(s, sub)
        gift = gifts.create_gift_order(
            s,
            data.actor,
            key="renew",
            product_id=data.product_id,
            confirmation=renewal_confirmation(s, data.actor, sub),
        )
        credit(s, data, cash=500001)
        orders.reserve_funding(
            s,
            data.actor,
            gift.order_id,
            key="fund",
            mode="cash",
            verification=availability(s, gift.order_id),
        )
        sid = sub.id
    # If the original is refunded first, settlement is rejected by its service restriction.
    # If renewal settlement wins, D.2 denies refunding the earlier entitlement.
    results = race(
        engine,
        [
            lambda s: refunds.request_refund(s, data.actor, oid, key="refund"),
            lambda s: settle_wallet_order(
                s,
                data.actor,
                gift.order_id,
                key="settle",
                verification=availability(s, gift.order_id),
            ),
        ],
    )
    assert results.count("ValueError") == 1
    with Session(engine) as s, s.begin():
        case = s.scalar(select(RefundCase).where(RefundCase.order_id == oid))
        if case:
            with pytest.raises(ValueError):
                subscriptions.prepare_renewal(
                    s,
                    subscription_id=sid,
                    product_id=data.product_id,
                    source_ref=gift.order_id,
                    effective_at=datetime.now(UTC),
                )


def test_admin_gifts_requires_specific_read_permission(engine, data, phase2_owner, phase2_browser):
    from flexvpn.models import AdminRole

    with Session(engine) as s, s.begin():
        oid = confirm(s, data).order_id
        s.query(AdminRole).filter(AdminRole.admin_id == phase2_owner.principal.admin_id).delete()
    assert phase2_browser.get(f"/admin/gifts/{oid}").status_code == 403
    assert phase2_browser.get("/admin/gifts").status_code == 403


def test_same_transaction_quotes_cannot_hide_later_paid_renewal(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        policy(s, phase2_owner)
        oid, sub = delivered(s, phase2_owner, data)
        later = gifts.create_gift_order(
            s,
            data.actor,
            key="renew",
            product_id=data.product_id,
            confirmation=renewal_confirmation(s, data.actor, sub),
        )
        assert s.get(ServiceOrder, oid).created_at == s.get(ServiceOrder, later.order_id).created_at
        credit(s, data, cash=500001)
        orders.reserve_funding(
            s,
            data.actor,
            later.order_id,
            key="fund",
            mode="cash",
            verification=availability(s, later.order_id),
        )
        settle_wallet_order(
            s,
            data.actor,
            later.order_id,
            key="settle",
            verification=availability(s, later.order_id),
        )
        with pytest.raises(ValueError, match="LATER_ENTITLEMENT"):
            refunds.request_refund(s, data.actor, oid, key="refund")
        assert s.scalar(select(RefundCase)) is None
