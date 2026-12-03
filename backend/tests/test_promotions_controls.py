# ruff: noqa: F811
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from threading import Barrier
from uuid import uuid4

import pytest
from paid_fixtures import availability, create_order
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_orders_wallet import credit, data, make_order  # noqa: F401
from test_payments import setup, submit  # noqa: F401

from flexvpn import customer_controls as controls
from flexvpn import orders, payments, promotions, referrals
from flexvpn.access import PermissionDenied
from flexvpn.identity import VerifiedCustomerPrincipal, link_telegram_identity, require_customer
from flexvpn.models import (
    AdminAuditLog,
    CustomerControlEvent,
    DiscountPolicy,
    DiscountRedemption,
    DiscountSnapshot,
    JournalEntry,
    OrderFunding,
    OutboxEvent,
    PaymentAttempt,
    PaymentReview,
    PromotionalAdjustment,
    PromotionalAllocation,
    PromotionalGrant,
    ReferralCommission,
    ReferralRelationship,
    ServiceOrder,
    WalletHold,
)
from flexvpn.payment_matching import reevaluate_attempt
from flexvpn.payment_review import DecisionInput, decide_review
from flexvpn.payment_settlement import settle_wallet_order
from flexvpn.wallet import read_wallets


def discount(session, owner, **values):
    return promotions.save_discount(
        session,
        owner.principal,
        key=str(uuid4()),
        data=promotions.DiscountInput(code="SAVE", kind="percentage", value=1000, **values),
    )


def grant(session, owner, user, amount=1000000, **values):
    return controls.adjust_wallet(
        session,
        owner.principal,
        key=str(uuid4()),
        data=controls.WalletAdjustmentInput(
            user_id=user,
            action="promotional_grant",
            amount_rial=amount,
            reason="Synthetic test grant",
            **values,
        ),
    )


def fund(session, data, order_id):
    return orders.reserve_funding(
        session,
        data.actor,
        order_id,
        key=str(uuid4()),
        mode="combined",
        verification=availability(session, order_id),
    )


def apply(session, data, order_id, code="SAVE"):
    return promotions.apply_discount(session, data.actor, order_id, key=str(uuid4()), code=code)


def settle(session, data, order_id):
    return settle_wallet_order(
        session,
        data.actor,
        order_id,
        key=str(uuid4()),
        verification=availability(session, order_id),
    )


@pytest.mark.parametrize(
    "kind,value,expected",
    [
        ("percentage", 1000, 50000),
        ("percentage", 3333, 166650),
        ("fixed", 123456, 123456),
        ("fixed", 900000, 500001),
        ("percentage", 10000, 500001),
    ],
)
def test_discount_net_before_funding_and_settlement(
    engine, data, phase2_owner, kind, value, expected
):
    with Session(engine) as s, s.begin():
        promotions.save_discount(
            s,
            phase2_owner.principal,
            key="create",
            data=promotions.DiscountInput(code="SAVE", kind=kind, value=value),
        )
        credit(s, data, cash=1000000, promotional=100000)
        order = make_order(s, data, gift=True)
        apply(s, data, order.id)
        assert s.scalar(select(func.count()).select_from(DiscountRedemption)) == 0
        funded = fund(s, data, order.id)
        assert funded.service_amount_rial == 500001 - expected
        assert funded.funding.promotional_contribution_rial == 0
        settle(s, data, order.id)
        settle(s, data, order.id)
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(DiscountRedemption)) == 1
        red = s.get(DiscountRedemption, order.id)
        assert red.user_id == data.actor.user_id
        snap = s.get(DiscountSnapshot, red.snapshot_id)
        assert snap.amount_rial == expected
        assert s.get(ServiceOrder, order.id).status == "paid"


@pytest.mark.parametrize("rule", ["plan", "renewal", "future", "expired"])
def test_ineligible_discount_replace_remove_without_corruption(engine, data, phase2_owner, rule):
    with Session(engine) as s, s.begin():
        values = (
            {"product_ids": [uuid4()]}
            if rule == "plan"
            else {"order_kind": "renewal"}
            if rule == "renewal"
            else {"starts_at": datetime.now(UTC) + timedelta(days=1)}
            if rule == "future"
            else {"ends_at": datetime.now(UTC) - timedelta(days=1)}
        )
        discount(s, phase2_owner, **values)
        order = make_order(s, data)
        with pytest.raises(ValueError):
            apply(s, data, order.id)
        assert orders.read_order(s, data.actor, order.id).service_amount_rial == 500001
        discount(s, phase2_owner)
        apply(s, data, order.id)
        assert orders.read_order(s, data.actor, order.id).service_amount_rial == 450001
        with pytest.raises(ValueError):
            apply(s, data, order.id, "MISSING")
        assert orders.read_order(s, data.actor, order.id).service_amount_rial == 450001
        apply(s, data, order.id, None)
        assert orders.read_order(s, data.actor, order.id).service_amount_rial == 500001


@pytest.mark.parametrize("rule", ["total", "personal", "new_user"])
def test_discount_uses_only_successful_purchaser_history(engine, data, phase2_owner, rule):
    """A cancelled order returns its share; the share is taken when the amount is issued
    (owner decision 2026-12-02), so the second order is refused there, not after payment."""
    with Session(engine) as s, s.begin():
        values = (
            {"max_total_uses": 1}
            if rule == "total"
            else {"max_uses_per_user": 1}
            if rule == "personal"
            else {"new_user_only": True}
        )
        discount(s, phase2_owner, **values)
        credit(s, data, cash=2000000)
        cancelled = make_order(s, data)
        apply(s, data, cancelled.id)
        fund(s, data, cancelled.id)
        orders.close_order(s, data.actor, cancelled.id, key="cancel")
        first, second = make_order(s, data, gift=True), make_order(s, data)
        apply(s, data, first.id)
        apply(s, data, second.id)
        fund(s, data, first.id)
        with pytest.raises(ValueError):
            fund(s, data, second.id)
        assert s.get(ServiceOrder, second.id).status == "pending"
        settle(s, data, first.id)
        assert s.get(ServiceOrder, first.id).status == "paid"


def test_discount_last_use_real_postgres_race(engine, data, phase2_owner):
    """Owner decision 2026-12-02: the last share is taken when the amount is issued (funding
    reservation), not at settlement; the order that got it always settles."""
    with Session(engine) as s, s.begin():
        discount(s, phase2_owner, max_total_uses=1)
        credit(s, data, cash=2000000)
        ids = []
        for _ in range(2):
            order = make_order(s, data)
            apply(s, data, order.id)
            ids.append(order.id)
    barrier = Barrier(2)

    def run(oid):
        barrier.wait()
        try:
            with Session(engine) as s, s.begin():
                fund(s, data, oid)
            return "reserved"
        except ValueError:
            return "exhausted"

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(run, ids))
    assert sorted(results) == ["exhausted", "reserved"]
    with Session(engine) as s, s.begin():
        settle(s, data, ids[results.index("reserved")])


def test_discount_snapshot_immutable_after_config_change(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        policy = discount(s, phase2_owner)
        credit(s, data, cash=1000000)
        order = make_order(s, data)
        apply(s, data, order.id)
        fund(s, data, order.id)
        settle(s, data, order.id)
    with Session(engine) as s, s.begin():
        promotions.save_discount(
            s,
            phase2_owner.principal,
            key="new",
            data=promotions.DiscountInput(code="SAVE", kind="fixed", value=1),
        )
        assert s.get(DiscountPolicy, policy).settings["value"] == 1000
        assert s.get(ServiceOrder, order.id).discount_amount_rial == 50000
    for sql in [
        "UPDATE discount_snapshots SET amount_rial=1",
        "DELETE FROM discount_redemptions",
        "UPDATE discount_policies SET settings='{}'",
        "UPDATE service_orders SET discount_amount_rial=0, service_amount_rial=selling_price_rial",
    ]:
        with pytest.raises(DBAPIError), engine.begin() as c:
            c.execute(text(sql))


@pytest.mark.parametrize("source", ["manual", "campaign", "compensation"])
def test_promotional_sources_and_idempotent_grants(engine, data, phase2_owner, source):
    with Session(engine) as s, s.begin():
        params = controls.WalletAdjustmentInput(
            user_id=data.actor.user_id,
            action="promotional_grant",
            amount_rial=500000,
            reason="Care",
            source=source,
        )
        first = controls.adjust_wallet(s, phase2_owner.principal, key="grant", data=params)
        assert controls.adjust_wallet(s, phase2_owner.principal, key="grant", data=params) == first
        assert [(w.source, w.available_balance_rial) for w in read_wallets(s, data.actor)] == [
            ("cash", 0),
            ("promotional", 500000),
        ]
        g = s.scalar(select(PromotionalGrant))
        assert g.source == source and g.journal_entry_id and g.actor_admin_id
        assert s.get(JournalEntry, g.journal_entry_id).status == "posted"


def test_promotional_fifo_partial_and_release(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        expiry = datetime.now(UTC) + timedelta(days=1)
        grant(s, phase2_owner, data.actor.user_id, 200000)
        grant(s, phase2_owner, data.actor.user_id, 200000, expires_at=expiry)
        grant(s, phase2_owner, data.actor.user_id, 200000, expires_at=expiry)
        grant(s, phase2_owner, data.actor.user_id, 200000, expires_at=expiry + timedelta(days=1))
        grants = list(s.scalars(select(PromotionalGrant).order_by(PromotionalGrant.created_at)))
        order = make_order(s, data)
        fund(s, data, order.id)
        allocated = {a.grant_id: a.amount_rial for a in s.scalars(select(PromotionalAllocation))}
        assert allocated == {grants[1].id: 200000, grants[2].id: 200000, grants[3].id: 100001}
        orders.close_order(s, data.actor, order.id, key="close")
        assert read_wallets(s, data.actor)[1].available_balance_rial == 800000
        assert s.scalar(select(func.count()).select_from(PromotionalAllocation)) == 3


def test_expired_credit_unavailable_and_expiry_preserves_history(
    engine, data, phase2_owner, monkeypatch
):
    with Session(engine) as s, s.begin():
        expiry = datetime.now(UTC) + timedelta(seconds=30)
        grant(s, phase2_owner, data.actor.user_id, 600000, expires_at=expiry)
        grant(s, phase2_owner, data.actor.user_id, 100000)
    monkeypatch.setattr(promotions, "now", lambda session: expiry + timedelta(seconds=1))
    with Session(engine) as s, s.begin():
        assert read_wallets(s, data.actor)[1].available_balance_rial == 100000
        assert promotions.expire_promotional_batch(s) == 1
        assert promotions.expire_promotional_batch(s) == 0
        assert s.scalar(select(func.sum(PromotionalAdjustment.amount_rial))) == 600000
        assert read_wallets(s, data.actor)[1].posted_balance_rial == 100000


def test_promotional_concurrent_reservations(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        grant(s, phase2_owner, data.actor.user_id, 600000)
        ids = [make_order(s, data).id for _ in range(2)]
    barrier = Barrier(2)

    def run(oid):
        barrier.wait()
        with Session(engine) as s, s.begin():
            return fund(s, data, oid).funding.promotional_contribution_rial

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(run, ids)) == [99999, 500001]
    with Session(engine) as s:
        assert s.scalar(select(func.sum(PromotionalAllocation.amount_rial))) == 600000


def test_referral_assignment_self_cycle_and_immutable(engine, data):
    with Session(engine) as s, s.begin():
        a = referrals.invitation(s, data.actor)
        b = referrals.invitation(s, data.recipient)
        with pytest.raises(ValueError):
            referrals.assign_referrer(s, data.actor, a)
        referrals.assign_referrer(s, data.recipient, a)
        referrals.assign_referrer(s, data.recipient, a)
        with pytest.raises(ValueError):
            referrals.assign_referrer(s, data.actor, b)
        with pytest.raises(ValueError):
            referrals.assign_referrer(s, data.recipient, b)
        assert s.scalar(select(func.count()).select_from(ReferralRelationship)) == 1
    with pytest.raises(DBAPIError), engine.begin() as c:
        c.execute(text("DELETE FROM referral_relationships"))


def test_referral_assignment_race(engine, data):
    with Session(engine) as s, s.begin():
        token = referrals.invitation(s, data.actor)
    barrier = Barrier(2)

    def run(_):
        barrier.wait()
        with Session(engine) as s, s.begin():
            referrals.assign_referrer(s, data.recipient, token)

    with ThreadPoolExecutor(2) as pool:
        list(pool.map(run, range(2)))
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(ReferralRelationship)) == 1


def accept_bank(engine, data, setup, owner, view):
    submit(
        engine,
        setup,
        data,
        view,
        key=str(uuid4()),
        content=b"\x89PNG\r\n\x1a\n" + str(uuid4()).encode(),
    )
    with Session(engine) as s, s.begin():
        attempt = (
            s.scalar(select(PaymentAttempt).where(PaymentAttempt.public_token == view.public_token))
            if hasattr(view, "public_token")
            else s.scalar(
                select(PaymentAttempt).order_by(PaymentAttempt.created_at.desc()).limit(1)
            )
        )
        reevaluate_attempt(s, attempt.id)
        review = s.scalar(select(PaymentReview).where(PaymentReview.attempt_id == attempt.id))
        decide_review(
            s,
            owner.principal,
            review.id,
            DecisionInput(
                action="ACCEPT",
                note="Synthetic independent verification",
                actual_amount_rial=view.expected_amount_rial,
            ),
            key=str(uuid4()),
        )


def mapped_renewal_seed(session, owner, data):
    """Build a subscription target on the catalog fixture's authoritative mapping."""
    from test_subscriptions import seed

    from flexvpn.models import ProductProviderMapping, ProviderGroup

    mapping = session.scalar(
        select(ProductProviderMapping).where(
            ProductProviderMapping.product_version_id == data.version_id,
            ProductProviderMapping.enabled,
        )
    )
    assert mapping is not None
    group = session.get(ProviderGroup, mapping.provider_group_id)
    assert group is not None
    return replace(
        seed(session, owner),
        user=data.actor.user_id,
        product=data.product_id,
        version=data.version_id,
        connection=group.provider_connection_id,
        group=group.id,
        mapping=mapping.id,
    )


@pytest.mark.parametrize("repeat", [1, 2])
@pytest.mark.parametrize("order_kind", ["purchase", "renewal"])
def test_referral_immediate_real_money_discount_promo_uplift_exclusion(
    engine, data, setup, phase2_owner, repeat, order_kind
):
    with Session(engine) as s, s.begin():
        token = referrals.invitation(s, data.recipient)
        referrals.assign_referrer(s, data.actor, token)
        ancestor = VerifiedCustomerPrincipal(link_telegram_identity(s, telegram_id=333).user_id)
        referrals.assign_referrer(s, data.recipient, referrals.invitation(s, ancestor))
        referrals.publish_rate(
            s, phase2_owner.principal, key="rate", data=referrals.ReferralRateInput(rate_bps=1000)
        )
        discount(s, phase2_owner)
        renewal_target = None
        if order_kind == "renewal":
            from test_subscriptions import activate

            seeded = mapped_renewal_seed(s, phase2_owner, data)
            renewal_target = activate(s, seeded).id
            beneficiary = data.actor.user_id
    for _ in range(repeat):
        with Session(engine) as s, s.begin():
            grant(s, phase2_owner, data.actor.user_id, 100000)
            order = (
                make_order(s, data)
                if order_kind == "purchase"
                else create_order(
                    s,
                    data.actor,
                    key=str(uuid4()),
                    data=orders.OrderInput(
                        product_id=data.product_id,
                        beneficiary_user_id=beneficiary,
                        kind="renewal",
                        target_subscription_id=renewal_target,
                    ),
                )
            )
            apply(s, data, order.id)
            fund(s, data, order.id)
            view = payments.create_attempt(
                s, data.actor, order.id, key=str(uuid4()), verification=availability(s, order.id)
            )
        accept_bank(engine, data, setup, phase2_owner, view)
        if order_kind == "renewal":
            from order_helpers import observe

            from flexvpn import subscriptions
            from flexvpn.models import Subscription
            from flexvpn.providers.base import VerifiedOperationSuccess

            # Confirm delivery before paying for the next entitlement cycle.
            with Session(engine) as s, s.begin():
                sub = s.get(Subscription, renewal_target)
                observe(s, sub)
                op = subscriptions.prepare_renewal(
                    s,
                    subscription_id=sub.id,
                    product_id=data.product_id,
                    source_ref=order.id,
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
                        str(uuid4()),
                    ),
                )
    with Session(engine) as s, s.begin():
        rows = list(s.scalars(select(ReferralCommission)))
        assert len(rows) == repeat
        assert all(c.base_rial == 350001 and c.amount_rial == 35000 for c in rows)
        assert read_wallets(s, data.recipient)[0].available_balance_rial == 35000 * repeat
        assert read_wallets(s, ancestor)[0].available_balance_rial == 0
        events = list(
            s.scalars(select(OutboxEvent).where(OutboxEvent.event_type == "referral.earned"))
        )
        assert len(events) == repeat
        for event in events:
            assert set(event.payload) == {"rate_bps", "amount_rial", "template"}
            assert str(data.actor.user_id) not in str(event.payload)
            assert event.payload["template"] == "referral_earned"
        referrals.publish_rate(
            s,
            phase2_owner.principal,
            key="rate-change",
            data=referrals.ReferralRateInput(rate_bps=2000),
        )
        assert all(c.amount_rial == 35000 for c in s.scalars(select(ReferralCommission)))


def test_unknown_wallet_cash_never_fabricates_real_money(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        referrals.assign_referrer(s, data.actor, referrals.invitation(s, data.recipient))
        referrals.publish_rate(
            s, phase2_owner.principal, key="rate", data=referrals.ReferralRateInput(rate_bps=1000)
        )
        credit(s, data, cash=600000)
        order = make_order(s, data)
        fund(s, data, order.id)
        settle(s, data, order.id)
        commission = s.get(ReferralCommission, order.id)
        assert commission.base_rial == commission.amount_rial == 0
        assert commission.journal_entry_id is None


@pytest.mark.parametrize(
    "action,expected",
    [("zero_cash", (0, 600000)), ("zero_promotional", (600000, 0)), ("zero_all", (0, 0))],
)
def test_admin_zero_balances_explicit_ledger_audit_idempotency(
    engine, data, phase2_owner, action, expected
):
    with Session(engine) as s, s.begin():
        credit(s, data, cash=600000)
        grant(s, phase2_owner, data.actor.user_id, 600000)
        original = set(s.scalars(select(JournalEntry.id)))
        params = controls.WalletAdjustmentInput(
            user_id=data.actor.user_id, action=action, reason="Operator confirmation"
        )
        first = controls.adjust_wallet(s, phase2_owner.principal, key="zero", data=params)
        assert controls.adjust_wallet(s, phase2_owner.principal, key="zero", data=params) == first
        assert tuple(w.available_balance_rial for w in read_wallets(s, data.actor)) == expected
        assert original.issubset(set(s.scalars(select(JournalEntry.id))))
        event = s.get(CustomerControlEvent, first)
        assert event.actor_admin_id == phase2_owner.principal.admin_id
        assert s.scalar(select(AdminAuditLog.id).where(AdminAuditLog.target_id == first))


def test_zero_respects_active_holds_and_spend_race(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        credit(s, data, cash=600000)
        order = make_order(s, data)
    barrier = Barrier(2)

    def run(zero):
        barrier.wait()
        with Session(engine) as s, s.begin():
            if zero:
                controls.adjust_wallet(
                    s,
                    phase2_owner.principal,
                    key="zero",
                    data=controls.WalletAdjustmentInput(
                        user_id=data.actor.user_id, action="zero_all", reason="Confirmed"
                    ),
                )
            else:
                fund(s, data, order.id)

    with ThreadPoolExecutor(2) as pool:
        list(pool.map(run, [True, False]))
    with Session(engine) as s:
        cash = read_wallets(s, data.actor)[0]
        assert cash.available_balance_rial == 0
        assert cash.posted_balance_rial == cash.held_amount_rial


@pytest.mark.parametrize(
    "operation", ["order", "wallet", "checkout", "discount", "referral", "content"]
)
def test_silent_block_unblock_across_customer_boundary(
    engine, data, setup, phase2_owner, operation
):
    with Session(engine) as s, s.begin():
        order = make_order(s, data)
        controls.set_block(
            s,
            phase2_owner.principal,
            key="block",
            user_id=data.actor.user_id,
            blocked=True,
            reason="Private operational reason",
        )
    with Session(engine) as s, s.begin():
        calls = {
            "order": lambda: make_order(s, data),
            "wallet": lambda: read_wallets(s, data.actor),
            "checkout": lambda: payments.create_attempt(
                s, data.actor, order.id, key="attempt", verification=availability(s, order.id)
            ),
            "discount": lambda: apply(s, data, order.id),
            "referral": lambda: referrals.invitation(s, data.actor),
            "content": lambda: controls.customer_content(s, data.actor, "support"),
        }
        with pytest.raises(PermissionError, match="^Customer access unavailable$"):
            calls[operation]()
        controls.set_block(
            s,
            phase2_owner.principal,
            key="unblock",
            user_id=data.actor.user_id,
            blocked=False,
            reason="Resolved",
        )
        assert require_customer(s, data.actor) == data.actor.user_id
        assert s.get(ServiceOrder, order.id)


def test_wrong_customer_discount_ownership(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        order = make_order(s, data)
        with pytest.raises(LookupError):
            promotions.apply_discount(s, data.recipient, order.id, key="wrong", code=None)


def test_admin_controls_deny_read_only_principal(engine, data, phase2_owner):
    from test_admin_sessions import issue_test_admin

    limited = issue_test_admin(engine).principal
    with Session(engine) as s, s.begin():
        with pytest.raises(PermissionDenied):
            controls.set_block(
                s, limited, key="x", user_id=data.actor.user_id, blocked=True, reason="x"
            )
        with pytest.raises(PermissionDenied):
            controls.adjust_wallet(
                s,
                limited,
                key="x",
                data=controls.WalletAdjustmentInput(
                    user_id=data.actor.user_id, action="cash_grant", amount_rial=1, reason="x"
                ),
            )
        with pytest.raises(PermissionDenied):
            promotions.save_discount(
                s, limited, key="x", data=promotions.DiscountInput(code="X", kind="fixed", value=1)
            )
        with pytest.raises(PermissionDenied):
            controls.save_configuration(s, limited, key="x", data=controls.ChannelConfiguration())


def channel_config():
    return controls.ChannelConfiguration(
        enabled=True,
        channels=[
            controls.Channel(chat_id=-1001, title="News", join_url="https://t.me/example1"),
            controls.Channel(chat_id=-1002, title="Deals", join_url="https://t.me/example2"),
        ],
    )


def test_multi_channel_server_recheck_leave_and_config_invalidation(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        controls.save_configuration(s, phase2_owner.principal, key="config", data=channel_config())
        with pytest.raises(PermissionError):
            make_order(s, data)
    calls = []

    def check(chat, user):
        calls.append((chat, user))
        return True

    assert controls.verify_membership(engine, data.actor, check)
    assert calls == [(-1002, 111), (-1001, 111)]
    with Session(engine) as s, s.begin():
        make_order(s, data)
    assert not controls.verify_membership(engine, data.actor, lambda chat, user: chat == -1001)
    with Session(engine) as s, s.begin():
        with pytest.raises(PermissionError):
            make_order(s, data)
    assert controls.verify_membership(engine, data.actor, check)
    with Session(engine) as s, s.begin():
        controls.save_configuration(s, phase2_owner.principal, key="config2", data=channel_config())
        with pytest.raises(PermissionError):
            make_order(s, data)


def test_membership_failures_fail_closed_deduplicated_and_no_db_locks(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        controls.save_configuration(s, phase2_owner.principal, key="config", data=channel_config())

    def failed(chat, user):
        with engine.begin() as c:
            c.execute(text("SET LOCAL lock_timeout='100ms'"))
            c.execute(text("SELECT id FROM users FOR UPDATE"))
        raise RuntimeError("Synthetic transport failure")

    assert not controls.verify_membership(engine, data.actor, failed)
    assert not controls.verify_membership(engine, data.actor, failed)
    with Session(engine) as s:
        assert (
            s.scalar(
                select(func.count())
                .select_from(OutboxEvent)
                .where(OutboxEvent.event_type == "membership.operational_error")
            )
            == 1
        )


@pytest.mark.parametrize("audience,expected", [("all", 3), ("buyers", 1)])
def test_broadcast_historical_audience_batches_and_retry(
    engine, data, phase2_owner, audience, expected
):
    with Session(engine) as s, s.begin():
        credit(s, data, cash=600000)
        order = make_order(s, data)
        fund(s, data, order.id)
        settle(s, data, order.id)
        job = controls.create_broadcast(
            s,
            phase2_owner.principal,
            key="broadcast",
            audience=audience,
            message="Synthetic announcement",
        )
    for _ in range(5):
        with Session(engine) as s, s.begin():
            controls.expand_broadcast(s, job, limit=1)
    with Session(engine) as s:
        assert (
            s.scalar(
                select(func.count())
                .select_from(OutboxEvent)
                .where(OutboxEvent.event_type == "broadcast.deliver")
            )
            == expected
        )


def test_guides_support_configuration_and_api_session_csrf(
    engine, data, phase2_owner, phase2_browser
):
    headers = {
        "Origin": "https://admin.example.test",
        "X-FlexVPN-CSRF": "1",
        "Idempotency-Key": "support",
    }
    url = "/admin/customer-controls/support"
    assert phase2_browser.post(url, json={"message": "Reach support"}).status_code == 403
    assert (
        phase2_browser.post(url, json={"message": "Reach support"}, headers=headers).status_code
        == 200
    )
    with Session(engine) as s, s.begin():
        assert controls.customer_content(s, data.actor, "support")["message"] == "Reach support"
        config = controls.GuideConfiguration(
            platforms=[
                controls.PlatformGuide(
                    platform=p,
                    recommended=controls.GuideApp(
                        name="Editable client",
                        download_url="https://example.test/download",
                        instructions="Import securely",
                    ),
                )
                for p in ["android", "ios", "windows", "macos"]
            ]
        )
        controls.save_configuration(s, phase2_owner.principal, key="guides", data=config)
        assert len(controls.customer_content(s, data.actor, "guides")["platforms"]) == 4


def test_proven_bank_cash_wallet_commission_and_concurrent_settlement(
    engine, data, setup, phase2_owner
):
    with Session(engine) as s, s.begin():
        referrals.assign_referrer(s, data.actor, referrals.invitation(s, data.recipient))
        referrals.publish_rate(
            s, phase2_owner.principal, key="rate", data=referrals.ReferralRateInput(rate_bps=3333)
        )
        old = make_order(s, data)
        fund(s, data, old.id)
        view = payments.create_attempt(
            s, data.actor, old.id, key="attempt", verification=availability(s, old.id)
        )
    submit(engine, setup, data, view)
    with Session(engine) as s, s.begin():
        attempt = s.scalar(select(PaymentAttempt))
        reevaluate_attempt(s, attempt.id)
        review = s.scalar(select(PaymentReview))
        decide_review(
            s,
            phase2_owner.principal,
            review.id,
            DecisionInput(
                action="CASH_CREDIT", note="Verified bank credit", actual_amount_toman=60000
            ),
            key="credit",
        )
        order = make_order(s, data)
        fund(s, data, order.id)
        assert s.get(OrderFunding, order.id).cash_real_money_rial == 500001
    barrier = Barrier(2)

    def run(_):
        barrier.wait()
        with Session(engine) as s, s.begin():
            return settle(s, data, order.id)

    with ThreadPoolExecutor(2) as pool:
        assert len(set(pool.map(run, range(2)))) == 1
    with Session(engine) as s:
        assert s.get(ReferralCommission, order.id).amount_rial == 166650
        assert s.scalar(select(func.count()).select_from(ReferralCommission)) == 1
        assert read_wallets(s, data.recipient)[0].available_balance_rial == 166650
        assert (
            s.scalar(
                select(func.count())
                .select_from(OutboxEvent)
                .where(OutboxEvent.event_type == "referral.earned")
            )
            == 1
        )


def test_settlement_failure_rolls_back_all_promotion_effects(
    engine, data, phase2_owner, monkeypatch
):
    with Session(engine) as s, s.begin():
        discount(s, phase2_owner)
        grant(s, phase2_owner, data.actor.user_id, 600000)
        order = make_order(s, data)
        apply(s, data, order.id)
        fund(s, data, order.id)

    def fail(*args):
        raise RuntimeError("Synthetic after-discount failure")

    monkeypatch.setattr(referrals, "commission_at_settlement", fail)
    with Session(engine) as s, s.begin():
        with pytest.raises(RuntimeError):
            settle(s, data, order.id)
        assert s.get(ServiceOrder, order.id).status == "reserved"
        assert s.scalar(select(func.count()).select_from(DiscountRedemption)) == 0
        assert (
            s.scalar(select(WalletHold.status).where(WalletHold.order_id == order.id)) == "active"
        )
        assert (
            s.scalar(
                select(func.count())
                .select_from(OutboxEvent)
                .where(OutboxEvent.event_type == "order.fulfillment_requested")
            )
            == 0
        )


@pytest.mark.parametrize("kind", ["purchase", "renewal"])
def test_discount_purchase_renewal_eligibility_and_commission_snapshot(
    engine, data, phase2_owner, kind
):
    from test_subscriptions import provision

    with Session(engine) as s, s.begin():
        seeded = mapped_renewal_seed(s, phase2_owner, data)
        sub = provision(s, seeded)
        assert seeded.group == sub.provider_group_id
        s.flush()
        recipient = VerifiedCustomerPrincipal(seeded.user)
        discount(s, phase2_owner, order_kind=kind)
        credit(s, data, cash=600000)
        order = create_order(
            s,
            data.actor,
            key=str(uuid4()),
            data=orders.OrderInput(
                product_id=data.product_id,
                beneficiary_user_id=recipient.user_id,
                kind="renewal",
                target_subscription_id=sub.id,
            ),
        )
        if kind == "purchase":
            with pytest.raises(ValueError):
                apply(s, data, order.id)
        else:
            apply(s, data, order.id)
            fund(s, data, order.id)
            settle(s, data, order.id)
            assert s.get(DiscountRedemption, order.id).user_id == data.actor.user_id


@pytest.mark.parametrize("boundary,allowed", [("start", True), ("end", False)])
def test_discount_time_boundaries(engine, data, phase2_owner, monkeypatch, boundary, allowed):
    timestamp = datetime.now(UTC)
    with Session(engine) as s, s.begin():
        discount(s, phase2_owner, starts_at=timestamp, ends_at=timestamp + timedelta(hours=1))
        order = make_order(s, data)
        monkeypatch.setattr(
            promotions,
            "now",
            lambda session: timestamp if boundary == "start" else timestamp + timedelta(hours=1),
        )
        if allowed:
            apply(s, data, order.id)
        else:
            with pytest.raises(ValueError):
                apply(s, data, order.id)


def test_membership_expiry_and_disabled_configuration(engine, data, phase2_owner, monkeypatch):
    with Session(engine) as s, s.begin():
        controls.save_configuration(
            s, phase2_owner.principal, key="channels", data=channel_config()
        )
    assert controls.verify_membership(engine, data.actor, lambda chat, user: True)
    monkeypatch.setattr(controls, "now", lambda session: datetime.now(UTC) + timedelta(minutes=3))
    with Session(engine) as s, s.begin():
        with pytest.raises(PermissionError):
            make_order(s, data)
        controls.save_configuration(
            s,
            phase2_owner.principal,
            key="disabled",
            data=controls.ChannelConfiguration(enabled=False),
        )
        make_order(s, data)


def test_raw_sql_cannot_forge_grant_provenance_or_cash_base(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        grant(s, phase2_owner, data.actor.user_id, 600000)
        credit(s, data, cash=600000)
        order = make_order(s, data)
    with pytest.raises(DBAPIError), engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO "
                "promotional_grants(id,user_id,amount_rial,source,reason,journal_entry_id) SELECT "
                "gen_random_uuid(),user_id,amount_rial,source,reason,journal_entry_id FROM "
                "promotional_grants"
            )
        )
    with pytest.raises(DBAPIError), engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO "
                "order_funding(order_id,mode,service_amount_rial,"
                "cash_contribution_rial,promotional_contribution_rial,"
                "bank_base_remainder_rial,cash_real_money_rial) "
                "VALUES (:oid,'cash',500001,500001,0,0,500001)"
            ),
            {"oid": order.id},
        )


def test_cash_grant_search_and_balance_inspection(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        event = controls.adjust_wallet(
            s,
            phase2_owner.principal,
            key="cash",
            data=controls.WalletAdjustmentInput(
                user_id=data.actor.user_id,
                action="cash_grant",
                amount_rial=12345,
                reason="Approved adjustment",
            ),
        )
        found = controls.list_balances(s, phase2_owner.principal, search="111")
        assert len(found) == 1 and found[0].cash_rial == 12345 and found[0].promotional_rial == 0
        assert s.get(CustomerControlEvent, event).details["amount_rial"] == 12345


def test_broadcast_outbox_partial_failure_does_not_repeat_financial_effects(
    engine, data, phase2_owner
):
    from flexvpn.outbox import acknowledge, claim_events

    with Session(engine) as s, s.begin():
        job = controls.create_broadcast(
            s, phase2_owner.principal, key="broadcast", audience="all", message="Synthetic"
        )
        controls.expand_broadcast(s, job)
    claims = claim_events(
        engine, limit=10, lease=timedelta(minutes=1), event_types=("broadcast.deliver",)
    )
    assert len(claims) == 3
    acknowledge(engine, claims[0])
    acknowledge(
        engine,
        claims[1],
        failure="telegram.rate_limit",
        retry_at=datetime.now(UTC) - timedelta(seconds=1),
    )
    acknowledge(engine, claims[2])
    retry = claim_events(
        engine, limit=10, lease=timedelta(minutes=1), event_types=("broadcast.deliver",)
    )
    assert (
        len(retry) == 1 and retry[0].event_id == claims[1].event_id and retry[0].attempt_count == 2
    )
    acknowledge(engine, retry[0])


def test_referral_notification_exact_toman_rate_and_no_customer_context():
    message = referrals.notification_text(rate_bps=1250, amount_rial=12345)
    assert "12.5%" in message and "1234.5 تومان" in message
    assert "یکی از زیرمجموعه‌های شما" in message


def test_read_discount_returns_historical_policy_and_delivery_respects_block(
    engine, data, phase2_owner
):
    with Session(engine) as s, s.begin():
        policy = discount(s, phase2_owner)
        order = make_order(s, data)
        apply(s, data, order.id)
        view = orders.read_order(s, data.actor, order.id)
        assert view.discount.code == "SAVE" and view.discount.configured_value == 1000
        assert view.discount.policy_version == policy and view.discount.amount_rial == 50000
        assert controls.delivery_allowed(s, data.actor.user_id)
        controls.set_block(
            s,
            phase2_owner.principal,
            key="block",
            user_id=data.actor.user_id,
            blocked=True,
            reason="Private",
        )
        assert not controls.delivery_allowed(s, data.actor.user_id)


@pytest.mark.parametrize(
    "status,allowed",
    [
        ("member", True),
        ("administrator", True),
        ("creator", True),
        ("restricted_member", True),
        ("restricted_left", False),
        ("left", False),
        ("kicked", False),
        ("failure", False),
    ],
)
def test_telegram_membership_adapter(engine, data, phase2_owner, monkeypatch, status, allowed):
    import asyncio
    from unittest.mock import AsyncMock

    from aiogram import Bot
    from aiogram.types import ChatMemberLeft, ChatMemberRestricted, User

    from flexvpn.channel_membership import verify_telegram_membership

    with Session(engine) as s, s.begin():
        controls.save_configuration(
            s, phase2_owner.principal, key="channels", data=channel_config()
        )
    bot = Bot("123456:" + "synthetic_test_token_" * 2)
    member = ChatMemberLeft(user=User(id=111, is_bot=False, first_name="Synthetic"))
    if status.startswith("restricted"):
        member = ChatMemberRestricted.model_construct(
            user=member.user, is_member=status == "restricted_member"
        )
    elif status != "failure":
        member = member.model_copy(update={"status": status})

    async def response(**kwargs):
        # A second connection can acquire these rows while the SDK awaits a response.
        with engine.begin() as connection:
            connection.execute(text("SET LOCAL lock_timeout='100ms'"))
            connection.execute(text("SELECT id FROM users FOR UPDATE"))
        assert kwargs["user_id"] == 111 and kwargs["request_timeout"] == 10
        if status == "failure":
            raise RuntimeError("Synthetic Telegram permissions failure")
        return member

    transport = AsyncMock(side_effect=response)
    monkeypatch.setattr(bot, "get_chat_member", transport)
    assert asyncio.run(verify_telegram_membership(engine, data.actor, bot)) is allowed
    assert transport.await_count == (2 if allowed else 1)
    with Session(engine) as s:
        if allowed:
            controls.require_membership(s, data.actor.user_id)
        else:
            with pytest.raises(PermissionError):
                controls.require_membership(s, data.actor.user_id)
        if status == "failure":
            assert s.scalar(
                select(OutboxEvent.id).where(
                    OutboxEvent.event_type == "membership.operational_error"
                )
            )
