# ruff: noqa: F811
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from threading import Barrier
from uuid import uuid4

import pytest
from gift_helpers import CurrentLinkFixture, renewal_confirmation
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_orders_wallet import credit, data  # noqa: F401
from test_payments import setup, submit  # noqa: F401
from test_refunds import CARD, deliver, observe, policy

from flexvpn import gifts, orders, payments, promotions, refunds, subscriptions
from flexvpn.customer_controls import buyer_predicate, set_block
from flexvpn.identity import link_telegram_identity
from flexvpn.models import (
    AcceptedPayment,
    AdminAuditLog,
    GiftConfirmation,
    OrderFunding,
    OrderSettlement,
    OutboxEvent,
    PaymentAttempt,
    PaymentReview,
    PromotionalAllocation,
    RefundCase,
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
    orders.reserve_funding(s, data.actor, gift.order_id, key=str(uuid4()), mode="cash")
    settle_wallet_order(s, data.actor, gift.order_id, key=str(uuid4()))
    return gift.order_id


def delivered(s, owner, data):
    oid = paid(s, data)
    sub = deliver(s, owner, replace(data, actor=data.recipient), oid)
    return oid, sub


def bank_gift(engine, setup, data, owner, cash=0):
    with Session(engine) as s, s.begin():
        credit(s, data, cash=cash, promotional=999999)
        gift = confirm(s, data)
        orders.reserve_funding(s, data.actor, gift.order_id, key="fund", mode="combined")
        attempt = payments.create_attempt(s, data.actor, gift.order_id, key="attempt")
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
            s, data.actor, gift.order_id, key="fund", mode=mode, use_wallet=wallet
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
                s, data.actor, gift.order_id, key="fund", mode="bonus", use_wallet=wallet
            )
        assert s.get(OrderFunding, gift.order_id) is None


def test_raw_ids_cannot_bypass_confirmation(engine, data):
    with Session(engine) as s, s.begin():
        with pytest.raises(PermissionError, match="confirmation"):
            orders.create_order(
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
        settle_wallet_order(s, data.actor, oid, key="retry")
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
        orders.reserve_funding(s, data.actor, gift.order_id, key="fund", mode="combined")
        settle_wallet_order(s, data.actor, gift.order_id, key="settle")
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
        [lambda s: orders.reserve_funding(s, data.actor, oid, key="fund", mode="combined").id] * 4,
    )
    assert results == [oid] * 4
    results = race(engine, [lambda s: settle_wallet_order(s, data.actor, oid, key="settle")] * 4)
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
        orders.reserve_funding(s, data.actor, oid, key="fund", mode="cash")
    race(
        engine,
        [
            lambda s: settle_wallet_order(s, data.actor, oid, key="settle"),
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
