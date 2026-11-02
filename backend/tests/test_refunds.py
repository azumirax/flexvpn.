# ruff: noqa: F811
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from uuid import uuid4

import pytest
from paid_fixtures import availability, create_order, prepare_version
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_orders_wallet import credit, data, make_order  # noqa: F401
from test_payments import setup, submit  # noqa: F401
from test_promotions_controls import grant

from flexvpn import orders, payments, promotions, provider_config, referrals, refunds, subscriptions
from flexvpn.customer_controls import set_block
from flexvpn.models import (
    DiscountRedemption,
    JournalEntry,
    OrderProviderSelection,
    OrderSettlement,
    PaymentAttempt,
    PaymentReview,
    PromotionalGrant,
    ProviderConnection,
    ProviderOperation,
    RefundCase,
    RefundEffect,
    RefundPayout,
    ServiceOrder,
    Subscription,
    SubscriptionRestriction,
    SubscriptionTerm,
)
from flexvpn.payment_matching import reevaluate_attempt
from flexvpn.payment_review import DecisionInput, decide_review
from flexvpn.payment_settlement import settle_wallet_order
from flexvpn.providers.base import (
    VerifiedFirstConnection,
    VerifiedOperationSuccess,
    VerifiedUsageObservation,
)
from flexvpn.wallet import read_wallets

CARD = SecretStr("0000 0000 0000 0001")


def policy(s, owner, **kwargs):
    return refunds.publish_policy(
        s, owner.principal, key=str(uuid4()), data=refunds.PolicyInput(enabled=True, **kwargs)
    )


def wallet_order(s, data, cash=500001, promo=0):
    credit(s, data, cash=cash, promotional=promo)
    order = make_order(s, data)
    orders.reserve_funding(
        s,
        data.actor,
        order.id,
        key=str(uuid4()),
        mode="combined",
        verification=availability(s, order.id),
    )
    settle_wallet_order(
        s, data.actor, order.id, key=str(uuid4()), verification=availability(s, order.id)
    )
    return order.id


def deliver(s, owner, data, order_id):
    selection = s.get(OrderProviderSelection, order_id)
    if selection is None:
        # Retained historical migration fixtures predate frozen provider selections.
        order = s.get(ServiceOrder, order_id)
        assert order.purchaser_user_id != order.beneficiary_user_id
        prepare_version(s, order.product_version_id)
        _, _, group = provider_config.resolve_mapping(s, order.product_id)
        connection = s.get(ProviderConnection, group.provider_connection_id)
    else:
        connection = s.get(ProviderConnection, selection.provider_connection_id)
    sub = subscriptions.prepare_paid_subscription(
        s, user_id=data.actor.user_id, product_id=data.product_id, source_ref=order_id
    )
    op = s.scalar(select(ProviderOperation).where(ProviderOperation.business_key == order_id))
    subscriptions.start_operation(s, op.id)
    subscriptions.apply_verified_operation_success(
        s,
        VerifiedOperationSuccess(
            op.id, connection.id, "fixture", datetime.now(UTC), "fixture:success"
        ),
    )
    subscriptions.apply_verified_first_connection(
        s,
        VerifiedFirstConnection(
            sub.id, connection.id, "fixture", datetime.now(UTC), "fixture:first"
        ),
    )
    observe(s, sub, used=0)
    return sub


def observe(s, sub, used=0, fresh=True, remaining=None):
    term = s.get(SubscriptionTerm, sub.confirmed_term_id)
    at = datetime.now(UTC)
    return subscriptions.append_verified_usage(
        s,
        VerifiedUsageObservation(
            sub.id,
            sub.provider_connection_id,
            sub.provider_account_id,
            term.resulting_bytes - used if remaining is None else remaining,
            at,
            at + timedelta(days=3) if fresh else at,
            str(uuid4()),
            used,
        ),
    )


def bank_order(engine, setup, data, owner, *, cash=0, promo=0, target=None):
    with Session(engine) as s, s.begin():
        credit(s, data, cash=cash, promotional=promo)
        order = (
            make_order(s, data)
            if target is None
            else create_order(
                s,
                data.actor,
                key=str(uuid4()),
                data=orders.OrderInput(
                    product_id=data.product_id,
                    beneficiary_user_id=data.actor.user_id,
                    kind="renewal",
                    target_subscription_id=target,
                ),
            )
        )
        orders.reserve_funding(
            s,
            data.actor,
            order.id,
            key=str(uuid4()),
            mode="combined",
            verification=availability(s, order.id),
        )
        attempt = payments.create_attempt(
            s, data.actor, order.id, key=str(uuid4()), verification=availability(s, order.id)
        )
    submit(engine, setup, data, attempt)
    with Session(engine) as s, s.begin():
        attempt_id = s.scalar(select(PaymentAttempt.id).where(PaymentAttempt.order_id == order.id))
        reevaluate_attempt(s, attempt_id)
        review = s.scalar(select(PaymentReview).where(PaymentReview.attempt_id == attempt_id))
        decide_review(
            s,
            owner.principal,
            review.id,
            key=str(uuid4()),
            data=DecisionInput(
                action="ACCEPT",
                note="Synthetic verified transfer",
                actual_amount_rial=attempt.expected_amount_rial,
            ),
        )
    return order.id


@pytest.mark.parametrize("cash,promo", [(500001, 0), (0, 500001), (250000, 250001)])
def test_wallet_automatic_exact_sources_retry_history_and_fence(
    engine, data, phase2_owner, cash, promo
):
    with Session(engine) as s, s.begin():
        oid = wallet_order(s, data, cash, promo)
        rid = refunds.request_refund(
            s, phase2_owner.principal, oid, key="refund", category="SERVICE_NOT_DELIVERED"
        )
        assert (
            refunds.request_refund(
                s, phase2_owner.principal, oid, key="different", category="SERVICE_NOT_DELIVERED"
            )
            == rid
        )
        assert s.get(RefundCase, rid).state == "COMPLETED"
        assert s.get(ServiceOrder, oid).status == "paid"
        assert {w.source: w.available_balance_rial for w in read_wallets(s, data.actor)} == {
            "cash": cash,
            "promotional": promo,
        }
        with pytest.raises(ValueError, match="fences"):
            refunds.assert_fulfillable(s, oid)
    with Session(engine) as s:
        effects = list(s.scalars(select(RefundEffect)))
        assert sum(e.amount_rial for e in effects) == 500001
        assert all(s.get(JournalEntry, e.journal_entry_id).status == "posted" for e in effects)
    with pytest.raises(DBAPIError), engine.begin() as c:
        c.execute(text("UPDATE order_settlements SET created_at=now()"))


@pytest.mark.parametrize(
    "seconds,used,eligible",
    [
        (86399, 199999999, True),
        (86400, 200000000, True),
        (86401, 0, False),
        (0, 200000001, False),
        (86401, 200000001, False),
    ],
)
def test_both_inclusive_eligibility_boundaries(
    engine, data, phase2_owner, monkeypatch, seconds, used, eligible
):
    with Session(engine) as s, s.begin():
        policy(s, phase2_owner)
        oid = wallet_order(s, data)
        sub = deliver(s, phase2_owner, data, oid)
        observe(s, sub, used=used)
        settled = s.get(OrderSettlement, oid).created_at
        monkeypatch.setattr(refunds, "now", lambda _: settled + timedelta(seconds=seconds))
        result = refunds.customer_eligibility(s, data.actor, oid)
        assert result["eligible"] == eligible
        if eligible:
            rid = refunds.request_refund(s, data.actor, oid, key="refund")
            assert s.get(RefundCase, rid).evidence["traffic_limit_bytes"] == 200000000
            assert s.get(SubscriptionRestriction, sub.id).reason == "REFUNDED"


@pytest.mark.parametrize("mode", ["disabled", "missing", "stale", "block", "identity", "forfeit"])
def test_customer_security_and_unverifiable_usage(engine, data, phase2_owner, mode):
    with Session(engine) as s, s.begin():
        oid = wallet_order(s, data)
        if mode != "disabled":
            policy(s, phase2_owner)
        if mode in {"stale", "forfeit"}:
            sub = deliver(s, phase2_owner, data, oid)
            if mode == "stale":
                subscriptions.mark_sync_problem(s, sub.id)
            else:
                refunds.voluntarily_delete(s, data.actor, sub.id)
        if mode == "block":
            set_block(
                s,
                phase2_owner.principal,
                key="block",
                user_id=data.actor.user_id,
                blocked=True,
                reason="fixture",
            )
        with pytest.raises((ValueError, LookupError, PermissionError)):
            refunds.request_refund(
                s, data.recipient if mode == "identity" else data.actor, oid, key="refund"
            )
        assert s.scalar(select(func.count()).select_from(RefundCase)) == 0


@pytest.mark.parametrize("card", ["۰۰۰۰-۰۰۰۰-۰۰۰۰-۰۰۰۱", "٠٠٠٠ ٠٠٠٠ ٠٠٠٠ ٠٠٠١", "0000000000000001"])
def test_card_normalization(card):
    assert refunds.normalize_card(SecretStr(card)) == "0000000000000001"


@pytest.mark.parametrize("card", ["", "1234", "1" * 17, "a" * 16, "０" * 16, "00000000/00000001"])
def test_invalid_card_private_errors(card):
    with pytest.raises(ValueError, match="Invalid claimed card"):
        refunds.normalize_card(SecretStr(card))


@pytest.mark.parametrize("cash,promo", [(0, 0), (100000, 100000)])
@pytest.mark.parametrize("reference", [None, "synthetic-reference"])
def test_bank_mixed_immediate_restoration_payout_no_uplift(
    engine, setup, data, phase2_owner, cash, promo, reference
):
    oid = bank_order(engine, setup, data, phase2_owner, cash=cash, promo=promo)
    with Session(engine) as s, s.begin():
        with pytest.raises(ValueError, match="card required"):
            refunds.request_refund(
                s, phase2_owner.principal, oid, key="missing", category="SERVICE_NOT_DELIVERED"
            )
        rid = refunds.request_refund(
            s,
            phase2_owner.principal,
            oid,
            key="request",
            card=CARD,
            category="SERVICE_NOT_DELIVERED",
        )
        assert s.get(RefundCase, rid).state == "PENDING_REVIEW"
        refunds.review_refund(s, phase2_owner.principal, rid, key="approve", approve=True)
        case = s.get(RefundCase, rid)
        assert case.state == "BANK_PAYOUT_PENDING" and case.bank_rial == 500001 - cash - promo
        assert {w.source: w.available_balance_rial for w in read_wallets(s, data.actor)} == {
            "cash": cash,
            "promotional": promo,
        }
        refunds.mark_payout_paid(s, phase2_owner.principal, rid, key="paid", reference=reference)
        refunds.mark_payout_paid(s, phase2_owner.principal, rid, key="retry")
        assert s.get(RefundCase, rid).state == "COMPLETED"
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(RefundPayout)) == 1
        assert sum(s.scalars(select(RefundEffect.amount_rial))) == 500001


def test_rejection_resume_original_expiry_and_snapshot(engine, setup, data, phase2_owner):
    oid = bank_order(engine, setup, data, phase2_owner)
    with Session(engine) as s, s.begin():
        policy(s, phase2_owner)
        sub = deliver(s, phase2_owner, data, oid)
        expiry = sub.expiry_at
        rid = refunds.request_refund(s, data.actor, oid, key="request", card=CARD)
        with pytest.raises(ValueError):
            refunds.assert_service_available(s, sub.id)
        policy(s, phase2_owner, time_seconds=1, traffic_bytes=1)
        assert s.get(RefundCase, rid).evidence["time_seconds"] == 86400
        with pytest.raises(ValueError):
            refunds.review_refund(s, phase2_owner.principal, rid, key="bad", approve=False)
        refunds.review_refund(
            s,
            phase2_owner.principal,
            rid,
            key="reject",
            approve=False,
            reason="Source card not confirmed manually",
        )
        refunds.assert_service_available(s, sub.id)
        assert sub.expiry_at == expiry
        assert s.scalar(select(func.count()).select_from(RefundEffect)) == 0
        with pytest.raises(ValueError):
            refunds.review_refund(s, phase2_owner.principal, rid, key="late", approve=True)


def test_promo_separate_remaining_lifetimes(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        for amount, days in [(100000, 5), (200000, 3), (200001, None)]:
            grant(
                s,
                phase2_owner,
                data.actor.user_id,
                amount,
                expires_at=datetime.now(UTC) + timedelta(days=days) if days else None,
            )
        oid = wallet_order(s, data, cash=0)
        original = list(s.scalars(select(PromotionalGrant)))
        rid = refunds.request_refund(
            s, phase2_owner.principal, oid, key="refund", category="SERVICE_NOT_DELIVERED"
        )
        effects = list(s.scalars(select(RefundEffect).where(RefundEffect.refund_id == rid)))
        assert len(effects) == 3
        for e in effects:
            restored = s.get(PromotionalGrant, e.restored_grant_id)
            source = next(g for g in original if e.source_key == f"promo.{g.id}")
            assert restored.source == source.source and restored.reason == source.reason
            if source.expires_at:
                assert (
                    abs(
                        (restored.expires_at - restored.created_at).total_seconds()
                        - (source.expires_at - source.created_at).total_seconds()
                    )
                    < 2
                )
            else:
                assert restored.expires_at is None


def test_discount_stays_consumed_buyer_history(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        promotions.save_discount(
            s,
            phase2_owner.principal,
            key="discount",
            data=promotions.DiscountInput(
                code="TEST", kind="fixed", value=100001, max_uses_per_user=1
            ),
        )
        credit(s, data, cash=400000)
        order = make_order(s, data)
        promotions.apply_discount(s, data.actor, order.id, key="apply", code="TEST")
        orders.reserve_funding(
            s, data.actor, order.id, key="fund", mode="cash", verification=availability(s, order.id)
        )
        settle_wallet_order(
            s, data.actor, order.id, key="settle", verification=availability(s, order.id)
        )
        refunds.request_refund(
            s, phase2_owner.principal, order.id, key="refund", category="SERVICE_NOT_DELIVERED"
        )
        assert promotions.has_paid_purchase(s, data.actor.user_id)
        assert s.get(DiscountRedemption, order.id)
        assert read_wallets(s, data.actor)[0].available_balance_rial == 400000


@pytest.mark.parametrize("spent", [False, True])
def test_referral_recovery_no_future_cash_capture(engine, setup, data, phase2_owner, spent):
    with Session(engine) as s, s.begin():
        token = referrals.invitation(s, data.recipient)
        referrals.assign_referrer(s, data.actor, token)
        referrals.publish_rate(
            s, phase2_owner.principal, key="rate", data=referrals.ReferralRateInput(rate_bps=1000)
        )
    oid = bank_order(engine, setup, data, phase2_owner)
    if spent:
        from flexvpn.customer_controls import WalletAdjustmentInput, adjust_wallet

        with Session(engine) as s, s.begin():
            adjust_wallet(
                s,
                phase2_owner.principal,
                key="spend",
                data=WalletAdjustmentInput(
                    user_id=data.recipient.user_id, action="zero_cash", reason="fixture"
                ),
            )
            adjust_wallet(
                s,
                phase2_owner.principal,
                key="later",
                data=WalletAdjustmentInput(
                    user_id=data.recipient.user_id,
                    action="cash_grant",
                    amount_rial=100000,
                    reason="unrelated future cash",
                ),
            )
    with Session(engine) as s, s.begin():
        rid = refunds.request_refund(
            s,
            phase2_owner.principal,
            oid,
            key="request",
            category="SERVICE_NOT_DELIVERED",
            card=CARD,
        )
        refunds.review_refund(s, phase2_owner.principal, rid, key="approve", approve=True)
    with Session(engine) as s:
        kind = "referral_unrecovered" if spent else "referral_recovered"
        assert s.scalar(select(RefundEffect.amount_rial).where(RefundEffect.kind == kind)) == 50000
        assert read_wallets(s, data.recipient)[0].available_balance_rial == (100000 if spent else 0)


def test_pending_provision_permanently_fenced(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        oid = wallet_order(s, data)
        sub = subscriptions.prepare_paid_subscription(
            s, user_id=data.actor.user_id, product_id=data.product_id, source_ref=oid
        )
        op = s.scalar(select(ProviderOperation).where(ProviderOperation.business_key == oid))
        refunds.request_refund(
            s, phase2_owner.principal, oid, key="refund", category="SERVICE_NOT_DELIVERED"
        )
        op_id, sub_id = op.id, sub.id
    with Session(engine) as s, s.begin():
        with pytest.raises(ValueError, match="fences"):
            subscriptions.start_operation(s, op_id)
        assert s.get(Subscription, sub_id).provider_account_id is None
        assert s.get(ProviderOperation, op_id).status == "refunded"


@pytest.mark.parametrize("action", ["request", "approve", "decision", "payout"])
def test_concurrent_refund_actions(engine, setup, data, phase2_owner, action):
    oid = bank_order(engine, setup, data, phase2_owner)
    with Session(engine) as s, s.begin():
        rid = (
            None
            if action == "request"
            else refunds.request_refund(
                s,
                phase2_owner.principal,
                oid,
                key="request",
                category="SERVICE_NOT_DELIVERED",
                card=CARD,
            )
        )
        if action == "payout":
            refunds.review_refund(s, phase2_owner.principal, rid, key="approve", approve=True)
    barrier = Barrier(2)

    def run(i):
        barrier.wait()
        try:
            with Session(engine) as s, s.begin():
                if action == "request":
                    return refunds.request_refund(
                        s,
                        phase2_owner.principal,
                        oid,
                        key=f"request-{i}",
                        category="SERVICE_NOT_DELIVERED",
                        card=CARD,
                    )
                if action == "payout":
                    return refunds.mark_payout_paid(s, phase2_owner.principal, rid, key=f"paid-{i}")
                return refunds.review_refund(
                    s,
                    phase2_owner.principal,
                    rid,
                    key=f"decision-{i}",
                    approve=not (action == "decision" and i == 1),
                    reason="fixture",
                )
        except ValueError:
            return None

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(run, range(2)))
    assert any(results)
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(RefundCase)) == 1
        assert s.scalar(select(func.count()).select_from(RefundPayout)) == (
            1 if action == "payout" else 0
        )


def renewal(s, data, sub):
    order = create_order(
        s,
        data.actor,
        key=str(uuid4()),
        data=orders.OrderInput(
            product_id=data.product_id,
            beneficiary_user_id=data.actor.user_id,
            kind="renewal",
            target_subscription_id=sub.id,
        ),
    )
    orders.reserve_funding(
        s,
        data.actor,
        order.id,
        key=str(uuid4()),
        mode="cash",
        verification=availability(s, order.id),
    )
    settle_wallet_order(
        s, data.actor, order.id, key=str(uuid4()), verification=availability(s, order.id)
    )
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
    observe(s, sub)
    return order.id, op.id


@pytest.mark.parametrize("previous_remaining", [0, 2000000000])
def test_renewal_exact_rollback_prior_entitlement_and_future_renewal(
    engine, data, phase2_owner, previous_remaining
):
    with Session(engine) as s, s.begin():
        policy(s, phase2_owner)
        oid = wallet_order(s, data, cash=2500005)
        sub = deliver(s, phase2_owner, data, oid)
        observe(s, sub, remaining=previous_remaining)
        old_term, old_expiry = sub.confirmed_term_id, sub.expiry_at
        renewal_id, op_id = renewal(s, data, sub)
        assert (
            s.get(SubscriptionTerm, sub.confirmed_term_id).resulting_bytes
            == previous_remaining + 10000000001
        )
        refunds.request_refund(s, data.actor, renewal_id, key="refund")
        assert sub.confirmed_term_id == old_term and sub.expiry_at == old_expiry
        assert sub.state == ("active" if previous_remaining else "expired")
        assert s.get(SubscriptionRestriction, sub.id).remaining_bytes == previous_remaining
        with pytest.raises(ValueError, match="fences"):
            subscriptions.start_operation(s, op_id)
        if previous_remaining:
            refunds.assert_service_available(s, sub.id)
            observe(s, sub, remaining=previous_remaining)
            future_id, _ = renewal(s, data, sub)
            assert future_id != renewal_id
            assert s.get(SubscriptionRestriction, sub.id) is None


def test_multiple_renewals_only_latest_undo(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        policy(s, phase2_owner)
        oid = wallet_order(s, data, cash=2000004)
        sub = deliver(s, phase2_owner, data, oid)
        a, _ = renewal(s, data, sub)
        observe(s, sub, remaining=2000000000)
        prior_term, prior_expiry = sub.confirmed_term_id, sub.expiry_at
        b, _ = renewal(s, data, sub)
        with pytest.raises(ValueError, match="LATER_ENTITLEMENT"):
            refunds.request_refund(s, data.actor, a, key="old")
        refunds.request_refund(s, data.actor, b, key="latest")
        assert sub.confirmed_term_id == prior_term and sub.expiry_at == prior_expiry
        assert s.get(SubscriptionRestriction, sub.id).remaining_bytes == 2000000000


def test_management_api_privacy_csrf_and_server_actor(
    engine, setup, data, phase2_owner, phase2_browser, caplog
):
    oid = bank_order(engine, setup, data, phase2_owner)
    from test_subscriptions import CSRF

    with phase2_browser as client:
        body = {
            "order_id": str(oid),
            "category": "SERVICE_NOT_DELIVERED",
            "card": CARD.get_secret_value(),
        }
        assert client.post("/admin/refunds", json=body).status_code == 403
        response = client.post(
            "/admin/refunds", json=body, headers={**CSRF, "Idempotency-Key": "create"}
        )
        assert response.status_code == 200, response.text
        rid = response.json()["id"]
        response = client.get(f"/admin/refunds/{rid}")
        assert response.status_code == 200, response.text
        assert "0000000000000001" not in response.text
        assert response.json()["claimed_card_masked"] == "************0001"
        assert response.headers["cache-control"] == "no-store"
        assert client.get("/admin/refunds?search=111").status_code == 200
        private = client.post(f"/admin/refunds/{rid}/claimed-card", headers=CSRF)
        assert private.json()["claimed_card"] == "0000000000000001"
        forged = client.post(
            f"/admin/refunds/{rid}/review",
            json={"approve": True, "actor_admin_id": str(uuid4())},
            headers={**CSRF, "Idempotency-Key": "fake"},
        )
        assert forged.status_code == 422
    assert "0000000000000001" not in caplog.text


@pytest.mark.parametrize("competitor", ["delete", "renewal", "wallet_spend", "promo_zero"])
def test_refund_competing_customer_and_wallet_actions(engine, data, phase2_owner, competitor):
    from flexvpn.customer_controls import WalletAdjustmentInput, adjust_wallet

    with Session(engine) as s, s.begin():
        policy(s, phase2_owner)
        oid = wallet_order(
            s,
            data,
            cash=1000002
            if competitor == "renewal"
            else 0
            if competitor == "promo_zero"
            else 500001,
            promo=500001 if competitor == "promo_zero" else 0,
        )
        sub = deliver(s, phase2_owner, data, oid)
        sid = sub.id
    barrier = Barrier(2)

    def run(i):
        barrier.wait()
        try:
            with Session(engine) as s, s.begin():
                if i == 0:
                    refunds.request_refund(s, data.actor, oid, key="refund")
                elif competitor == "delete":
                    refunds.voluntarily_delete(s, data.actor, sid)
                elif competitor == "renewal":
                    renewal(s, data, s.get(Subscription, sid))
                elif competitor == "promo_zero":
                    adjust_wallet(
                        s,
                        phase2_owner.principal,
                        key="zero",
                        data=WalletAdjustmentInput(
                            user_id=data.actor.user_id, action="zero_promotional", reason="fixture"
                        ),
                    )
                else:
                    spend = make_order(s, data)
                    orders.reserve_funding(
                        s,
                        data.actor,
                        spend.id,
                        key="spend",
                        mode="cash",
                        verification=availability(s, spend.id),
                    )
                return True
        except ValueError:
            return False

    with ThreadPoolExecutor(2) as pool:
        result = list(pool.map(run, range(2)))
    assert any(result)
    if competitor in {"delete", "renewal"}:
        assert sum(result) == 1
    with Session(engine) as s:
        assert all(w.available_balance_rial >= 0 for w in read_wallets(s, data.actor))
        assert s.scalar(select(func.count()).select_from(RefundCase)) <= 1


@pytest.mark.parametrize("stage", ["creation", "dispatch", "late_success"])
def test_refund_vs_fulfillment_fence(engine, data, phase2_owner, stage):
    with Session(engine) as s, s.begin():
        oid = wallet_order(s, data)
        selection = s.get(OrderProviderSelection, oid)
        op_id = None
        if stage != "creation":
            subscriptions.prepare_paid_subscription(
                s, user_id=data.actor.user_id, product_id=data.product_id, source_ref=oid
            )
            op_id = s.scalar(
                select(ProviderOperation.id).where(ProviderOperation.business_key == oid)
            )
        connection_id = selection.provider_connection_id
    barrier = Barrier(2)

    def run(i):
        barrier.wait()
        try:
            with Session(engine) as s, s.begin():
                if i == 0:
                    refunds.request_refund(
                        s,
                        phase2_owner.principal,
                        oid,
                        key="refund",
                        category="SERVICE_NOT_DELIVERED",
                    )
                elif stage == "creation":
                    subscriptions.prepare_paid_subscription(
                        s, user_id=data.actor.user_id, product_id=data.product_id, source_ref=oid
                    )
                elif stage == "dispatch":
                    subscriptions.start_operation(s, op_id)
                else:
                    subscriptions.apply_verified_operation_success(
                        s,
                        VerifiedOperationSuccess(
                            op_id, connection_id, "fixture", datetime.now(UTC), "late"
                        ),
                    )
                return True
        except ValueError:
            return False

    with ThreadPoolExecutor(2) as pool:
        assert any(pool.map(run, range(2)))
    with Session(engine) as s, s.begin():
        case = s.scalar(select(RefundCase).where(RefundCase.order_id == oid))
        if case:
            assert case.state == "COMPLETED"
            op = s.scalar(select(ProviderOperation).where(ProviderOperation.business_key == oid))
            if op:
                assert op.status == "refunded"
                assert s.get(Subscription, op.subscription_id).provider_account_id is None
                with pytest.raises(ValueError, match="fences"):
                    subscriptions.apply_verified_operation_success(
                        s,
                        VerifiedOperationSuccess(
                            op.id, connection_id, "fixture", datetime.now(UTC), "late"
                        ),
                    )


def test_referral_refund_vs_referrer_spend(engine, setup, data, phase2_owner):
    from flexvpn.customer_controls import WalletAdjustmentInput, adjust_wallet

    with Session(engine) as s, s.begin():
        referrals.assign_referrer(s, data.actor, referrals.invitation(s, data.recipient))
        referrals.publish_rate(
            s, phase2_owner.principal, key="rate", data=referrals.ReferralRateInput(rate_bps=1000)
        )
    oid = bank_order(engine, setup, data, phase2_owner)
    with Session(engine) as s, s.begin():
        rid = refunds.request_refund(
            s,
            phase2_owner.principal,
            oid,
            key="request",
            card=CARD,
            category="SERVICE_NOT_DELIVERED",
        )
    barrier = Barrier(2)

    def run(i):
        barrier.wait()
        with Session(engine) as s, s.begin():
            if i == 0:
                refunds.review_refund(s, phase2_owner.principal, rid, key="approve", approve=True)
            else:
                adjust_wallet(
                    s,
                    phase2_owner.principal,
                    key="spend",
                    data=WalletAdjustmentInput(
                        user_id=data.recipient.user_id, action="zero_cash", reason="fixture"
                    ),
                )

    with ThreadPoolExecutor(2) as pool:
        list(pool.map(run, range(2)))
    with Session(engine) as s:
        assert read_wallets(s, data.recipient)[0].available_balance_rial == 0
        assert (
            sum(
                s.scalars(
                    select(RefundEffect.amount_rial).where(
                        RefundEffect.kind.in_(["referral_recovered", "referral_unrecovered"])
                    )
                )
            )
            == 50000
        )


def test_expired_prior_entitlement_and_failure_exception(engine, data, phase2_owner, monkeypatch):
    with Session(engine) as s, s.begin():
        policy(s, phase2_owner, time_seconds=90 * 86400)
        oid = wallet_order(s, data, cash=1000002)
        sub = deliver(s, phase2_owner, data, oid)
        observe(s, sub, remaining=2000000000)
        previous = sub.expiry_at
        renewed, _ = renewal(s, data, sub)
        # Evidence remains fresh at review time in this deterministic clock fixture.
        with monkeypatch.context() as clock:
            clock.setattr(refunds, "now", lambda _: previous + timedelta(seconds=1))
            # Ordinary stale evidence must fail; approved prior evidence governs later approval.
            assert (
                refunds.customer_eligibility(s, data.actor, renewed)["reason"]
                == "USAGE_UNVERIFIABLE"
            )
        rid = refunds.request_refund(s, data.actor, renewed, key="refund")
        assert s.get(RefundCase, rid).state == "COMPLETED"
    # Undelivered service has no traffic evidence and can be corrected after the normal window.
    with Session(engine) as s, s.begin():
        oid = wallet_order(s, data)
        settled = s.get(OrderSettlement, oid).created_at
        monkeypatch.setattr(refunds, "now", lambda _: settled + timedelta(days=100))
        rid = refunds.request_refund(
            s, phase2_owner.principal, oid, key="failure", category="SERVICE_NOT_DELIVERED"
        )
        assert s.get(RefundCase, rid).state == "COMPLETED"


def test_refund_permissions_revoked_session(engine, setup, data, phase2_owner):
    from flexvpn.access import PermissionDenied
    from flexvpn.models import AdminRole

    oid = bank_order(engine, setup, data, phase2_owner)
    with Session(engine) as s, s.begin():
        rid = refunds.request_refund(
            s,
            phase2_owner.principal,
            oid,
            key="request",
            card=CARD,
            category="SERVICE_NOT_DELIVERED",
        )
        s.query(AdminRole).filter(AdminRole.admin_id == phase2_owner.principal.admin_id).delete()
    with Session(engine) as s, s.begin():
        for action in [
            lambda: refunds.claimed_card(s, phase2_owner.principal, rid),
            lambda: refunds.review_refund(
                s, phase2_owner.principal, rid, key="approve", approve=True
            ),
            lambda: refunds.mark_payout_paid(s, phase2_owner.principal, rid, key="paid"),
            lambda: refunds.publish_policy(
                s, phase2_owner.principal, key="policy", data=refunds.PolicyInput()
            ),
        ]:
            with pytest.raises(PermissionDenied):
                action()


def test_bank_renewal_restores_expired_previous_entitlement(
    engine, setup, data, phase2_owner, monkeypatch
):
    with Session(engine) as s, s.begin():
        policy(s, phase2_owner)
        oid = wallet_order(s, data)
        sub = deliver(s, phase2_owner, data, oid)
        observe(s, sub, remaining=2000000000)
        sid, expiry, old_term = sub.id, sub.expiry_at, sub.confirmed_term_id
    oid = bank_order(engine, setup, data, phase2_owner, target=sid)
    with Session(engine) as s, s.begin():
        sub = s.get(Subscription, sid)
        op = subscriptions.prepare_renewal(
            s,
            subscription_id=sid,
            product_id=data.product_id,
            source_ref=oid,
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
                "renewed",
            ),
        )
        observe(s, sub)
        rid = refunds.request_refund(s, data.actor, oid, key="request", card=CARD)
    with Session(engine) as s, s.begin():
        monkeypatch.setattr(refunds, "now", lambda _: expiry + timedelta(seconds=1))
        refunds.review_refund(s, phase2_owner.principal, rid, key="approve", approve=True)
        sub = s.get(Subscription, sid)
        assert (
            sub.state == "expired" and sub.expiry_at == expiry and sub.confirmed_term_id == old_term
        )
        assert s.get(SubscriptionRestriction, sid).remaining_bytes == 2000000000
        with pytest.raises(ValueError, match="expired"):
            refunds.assert_service_available(s, sid)


def test_partial_referral_recovery(engine, setup, data, phase2_owner):
    from flexvpn.ledger import LineInput, create_entry, post_entry
    from flexvpn.wallet import lock_wallets

    with Session(engine) as s, s.begin():
        referrals.assign_referrer(s, data.actor, referrals.invitation(s, data.recipient))
        referrals.publish_rate(
            s, phase2_owner.principal, key="rate", data=referrals.ReferralRateInput(rate_bps=1000)
        )
    oid = bank_order(engine, setup, data, phase2_owner)
    with Session(engine) as s, s.begin():
        cash = next(w for w in lock_wallets(s, data.recipient.user_id) if w.source == "cash")
        entry = create_entry(
            s,
            description="Synthetic partial spend",
            lines=[
                LineInput(account_id=cash.account_id, side="debit", amount_rials=10000),
                LineInput(account_id=data.asset, side="credit", amount_rials=10000),
            ],
        )
        post_entry(s, entry.id)
        rid = refunds.request_refund(
            s,
            phase2_owner.principal,
            oid,
            key="request",
            card=CARD,
            category="SERVICE_NOT_DELIVERED",
        )
        refunds.review_refund(s, phase2_owner.principal, rid, key="approve", approve=True)
    with Session(engine) as s:
        amounts = {
            e.kind: e.amount_rial
            for e in s.scalars(select(RefundEffect).where(RefundEffect.refund_id == rid))
        }
        assert amounts["referral_recovered"] == 40000
        assert amounts["referral_unrecovered"] == 10000
        assert read_wallets(s, data.recipient)[0].available_balance_rial == 0


def test_trial_target_has_no_refund(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        from flexvpn.models import ProductProviderMapping, ProviderGroup

        mapping = s.scalar(
            select(ProductProviderMapping).where(
                ProductProviderMapping.product_version_id == data.version_id,
                ProductProviderMapping.enabled,
            )
        )
        group = s.get(ProviderGroup, mapping.provider_group_id)
        trial_policy = provider_config.create_trial_policy(
            s,
            phase2_owner.principal,
            provider_config.TrialPolicyInput(
                name="historical trial", traffic_bytes=1000000000, duration_days=1, max_per_user=1
            ),
        )
        trial = subscriptions.issue_trial(
            s,
            phase2_owner.principal,
            user_id=data.actor.user_id,
            policy_id=trial_policy.id,
            group_id=group.id,
            source_ref=uuid4(),
        )
        credit(s, data, cash=500001)
        order = create_order(
            s,
            data.actor,
            key="renewal",
            data=orders.OrderInput(
                product_id=data.product_id,
                beneficiary_user_id=data.actor.user_id,
                kind="renewal",
                target_subscription_id=trial.subscription_id,
            ),
        )
        orders.reserve_funding(
            s, data.actor, order.id, key="fund", mode="cash", verification=availability(s, order.id)
        )
        settle_wallet_order(
            s, data.actor, order.id, key="settle", verification=availability(s, order.id)
        )
        with pytest.raises(ValueError, match="TRIAL"):
            refunds.request_refund(
                s, phase2_owner.principal, order.id, key="refund", category="SERVICE_NOT_DELIVERED"
            )


def test_refund_vs_promo_expiry(engine, data, phase2_owner, monkeypatch):
    with Session(engine) as s, s.begin():
        grant(
            s,
            phase2_owner,
            data.actor.user_id,
            600000,
            expires_at=datetime.now(UTC) + timedelta(days=3),
        )
        oid = wallet_order(s, data, cash=0)
    # Exercise expiry selection deterministically without sleeping or rewriting grants.
    real_now = promotions.now
    monkeypatch.setattr(promotions, "now", lambda s: real_now(s) + timedelta(days=4))
    barrier = Barrier(2)

    def run(i):
        barrier.wait()
        with Session(engine) as s, s.begin():
            if i == 0:
                refunds.request_refund(
                    s, phase2_owner.principal, oid, key="refund", category="SERVICE_NOT_DELIVERED"
                )
            else:
                promotions.expire_promotional_batch(s)

    with ThreadPoolExecutor(2) as pool:
        list(pool.map(run, range(2)))
    with Session(engine) as s:
        assert all(w.posted_balance_rial >= 0 for w in read_wallets(s, data.actor))
        assert s.scalar(select(func.count()).select_from(RefundEffect)) == 1


def test_refund_receipts_are_listed_and_served_only_for_the_refunded_order(
    engine, setup, data, phase2_owner, monkeypatch
):
    """G12 (spec §6.3): refund receipt ids and files, with the review relay's protections."""
    from fastapi.testclient import TestClient
    from test_admin_core import as_admin, make_admin
    from test_payments import RECEIPT
    from test_subscriptions import CSRF

    from flexvpn.access import PermissionCode as P
    from flexvpn.api import create_app
    from flexvpn.models import PaymentReceipt

    oid = bank_order(engine, setup, data, phase2_owner)
    # A second paid order with its own receipt (each receipt submission needs its own key).
    original_submit = submit
    monkeypatch.setitem(
        globals(),
        "submit",
        lambda *args, **kw: original_submit(
            *args, key="receipt-2", content=RECEIPT + b"second", **kw
        ),
    )
    other = bank_order(engine, setup, data, phase2_owner)
    monkeypatch.setenv("FLEXVPN_ADMIN_SESSION_ORIGINS", '["https://admin.example.test"]')
    monkeypatch.setenv("FLEXVPN_PRIVATE_STORAGE_ROOT", str(setup.files.storage.root))
    with TestClient(create_app(), base_url="https://api.example.test") as client:
        as_admin(client, phase2_owner)
        body = {
            "order_id": str(oid),
            "category": "SERVICE_NOT_DELIVERED",
            "card": CARD.get_secret_value(),
        }
        rid = client.post(
            "/admin/refunds", json=body, headers={**CSRF, "Idempotency-Key": "refund-g12"}
        ).json()["id"]
        with Session(engine) as s:
            own = s.scalars(
                select(PaymentReceipt.id)
                .join(PaymentAttempt, PaymentAttempt.id == PaymentReceipt.attempt_id)
                .where(PaymentAttempt.order_id == oid)
            ).all()
            foreign = s.scalar(
                select(PaymentReceipt.id)
                .join(PaymentAttempt, PaymentAttempt.id == PaymentReceipt.attempt_id)
                .where(PaymentAttempt.order_id == other)
            )
        assert own and foreign
        assert client.get(f"/admin/refunds/{rid}/receipts").json() == sorted(str(r) for r in own)
        image = client.get(f"/admin/refunds/{rid}/receipts/{own[0]}")
        assert image.status_code == 200
        assert image.headers["cache-control"] == "no-store"
        assert image.headers["x-content-type-options"] == "nosniff"
        assert image.headers["content-type"] in {"image/jpeg", "image/png"}
        assert client.get(f"/admin/refunds/{rid}/receipts/{foreign}").status_code == 404
        assert client.get(f"/admin/refunds/{uuid4()}/receipts/{own[0]}").status_code == 404
        refunds_only, _ = make_admin(engine, [(P.REFUNDS_READ, "global")])
        as_admin(client, refunds_only)
        assert client.get(f"/admin/refunds/{rid}/receipts/{own[0]}").status_code == 403
