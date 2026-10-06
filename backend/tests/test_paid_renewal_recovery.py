# ruff: noqa: F811
"""Crash recovery uses real PostgreSQL history and synthetic provider transport."""

import asyncio
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from threading import Barrier

import pytest
from paid_fixtures import create_order
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_orders_wallet import credit, data  # noqa: F401
from test_paid_checkout import configured, fund  # noqa: F401
from test_paid_reenable import RenewalPanel
from test_refunds import observe, policy

from flexvpn import (
    orders,
    paid_checkout,
    paid_fulfillment,
    paid_mutations,
    provisioning,
    refunds,
    subscriptions,
)
from flexvpn.models import (
    OrderSettlement,
    PaidFulfillment,
    PaidMutationDispatch,
    PaidMutationResult,
    PaidProviderIntent,
    PaidRenewalReplan,
    ProviderOperation,
    ProviderPoll,
    RefundCase,
    ServiceOrder,
    Subscription,
    SubscriptionRestriction,
    SubscriptionTerm,
)
from flexvpn.paid_provider_contract import RenewalIntent


def prepared_renewal(engine, data, configured, monkeypatch, delay=0, *, expired=False):
    original_panel, purchase_id = configured
    fund(engine, data, configured, wallet=True)
    paid_fulfillment.maintenance(engine, original_panel.factory)
    panel = RenewalPanel()
    panel.users = original_panel.users
    user = next(iter(panel.users.values()))
    now = datetime.now(UTC)
    user.update(
        status="active",
        used_traffic=300,
        lifetime_used_traffic=500,
        online_at=now.isoformat(),
        next_plan=None,
        on_hold_expire_duration=None,
        expire=(now + (timedelta(seconds=1) if expired else timedelta(days=10))).isoformat(),
    )
    with Session(engine) as s, s.begin():
        sub = s.scalar(select(Subscription))
        sid = sub.id
        s.get(ProviderPoll, sid).next_poll_at = now
    asyncio.run(provisioning.poll_subscription(engine, sid, panel.factory))
    if expired:
        time.sleep(1.05)
        user["status"] = "expired"
        with Session(engine) as s, s.begin():
            subscriptions.expire_subscription(s, sid, effective_at=datetime.now(UTC))
    with Session(engine) as s, s.begin():
        credit(s, data, cash=500001)
        order = create_order(
            s,
            data.actor,
            key="renew",
            data=orders.OrderInput(
                product_id=data.product_id,
                beneficiary_user_id=data.actor.user_id,
                kind="renewal",
                target_subscription_id=sid,
            ),
        )
        oid = order.id
    asyncio.run(
        paid_checkout.fund_order(
            engine,
            data.actor,
            oid,
            key="renew-fund",
            mode=orders.FundingMode.CASH,
            factory=panel.factory,
        )
    )
    snapshot = asyncio.run(
        panel.factory("https://vpn.example.test", "secret://synthetic/paid").read_account("1")
    )
    # Retain a historical preparation to emulate a process stopped before dispatch.
    prepared_at = snapshot.observed_at - timedelta(seconds=delay)
    historical = replace(snapshot, observed_at=prepared_at)

    class PreparedClock:
        @classmethod
        def now(cls, tz=None):
            return prepared_at

    with monkeypatch.context() as patch:
        patch.setattr(paid_fulfillment, "datetime", PreparedClock)
        with Session(engine) as s, s.begin():
            operation = paid_fulfillment._prepare_renewal(s, s.get(ServiceOrder, oid), historical)
            operation_id = operation.id
            old_payload = dict(s.get(PaidProviderIntent, operation_id).payload)
    return panel, oid, operation_id, old_payload


@pytest.mark.parametrize("delay", [0, 1800, 7200])
def test_undispatched_recovery_supersedes_once_and_preserves_full_duration(
    engine, data, configured, monkeypatch, delay
):
    panel, oid, op, original = prepared_renewal(engine, data, configured, monkeypatch, delay)
    before = datetime.now(UTC)
    paid_fulfillment.maintenance(engine, panel.factory)
    paid_fulfillment.maintenance(engine, panel.factory)
    with Session(engine) as s:
        assert s.get(PaidFulfillment, oid).state == "delivered"
        assert s.get(PaidProviderIntent, op).payload == original
        revision = s.get(PaidRenewalReplan, op)
        intent = RenewalIntent.model_validate(revision.payload)
        assert intent.expires_at >= before + timedelta(seconds=original["duration_seconds"])
        assert intent.purchased_bytes == original["purchased_bytes"]
        assert intent.limit_bytes == original["limit_bytes"]
        assert s.scalar(select(func.count()).select_from(PaidRenewalReplan)) == 1
        assert s.scalar(select(func.count()).select_from(PaidMutationDispatch)) == 1
        assert s.scalar(select(func.count()).select_from(OrderSettlement)) == 2
        assert s.scalar(select(func.count()).select_from(SubscriptionTerm)) == 2
    assert panel.writes == 1


def test_concurrent_recovery_has_one_supersession(engine, data, configured, monkeypatch):
    panel, oid, op, _ = prepared_renewal(engine, data, configured, monkeypatch, 600)
    barrier = Barrier(3)

    def recover(_):
        barrier.wait(timeout=10)
        try:
            asyncio.run(paid_fulfillment.execute_paid_order(engine, oid, panel.factory))
        except ValueError as error:
            assert "already in progress" in str(error)

    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(recover, range(3)))
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(PaidRenewalReplan)) == 1
        assert s.get(ProviderOperation, op).status == "succeeded"
    assert panel.writes == 1


@pytest.mark.parametrize("change", ["expired", "disabled", "on_hold", "counter_reset", "identity"])
def test_changed_lifecycle_or_untrusted_identity_never_writes(
    engine, data, configured, monkeypatch, change
):
    panel, oid, op, original = prepared_renewal(engine, data, configured, monkeypatch)
    user = next(iter(panel.users.values()))
    if change == "counter_reset":
        user["used_traffic"] = 0
    elif change == "identity":
        user["note"] = "unowned"
    else:
        user["status"] = change
        if change == "expired":
            user["expire"] = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    paid_fulfillment.maintenance(engine, panel.factory)
    assert panel.writes == 0
    with Session(engine) as s:
        assert s.get(PaidRenewalReplan, op) is None
        assert s.get(PaidProviderIntent, op).payload == original
        assert s.get(ServiceOrder, oid).status == "paid"
        if change != "identity":
            assert s.get(PaidFulfillment, oid).state == "manual_review"


@pytest.mark.parametrize("write_completed", [False, True])
def test_dispatch_without_result_reconciles_without_replan_or_duplicate(
    engine, data, configured, monkeypatch, write_completed
):
    panel, oid, op, original = prepared_renewal(engine, data, configured, monkeypatch)
    original_factory = panel.factory

    def factory(endpoint, reference):
        adapter = original_factory(endpoint, reference)
        original_write = adapter.renew_account

        async def crash(*args, **kwargs):
            # A separate connection sees both durable records before HTTP is attempted.
            with Session(engine) as s:
                assert s.get(PaidMutationDispatch, (op, "renew")) is not None
                assert s.get(PaidRenewalReplan, op) is not None
            if write_completed:
                await original_write(*args, **kwargs)
            raise RuntimeError("synthetic process crash")

        adapter.renew_account = crash
        return adapter

    with pytest.raises(RuntimeError, match="synthetic process crash"):
        asyncio.run(paid_fulfillment.execute_paid_order(engine, oid, factory))
    paid_fulfillment.maintenance(engine, original_factory)
    paid_fulfillment.maintenance(engine, original_factory)
    with Session(engine) as s:
        assert s.get(PaidProviderIntent, op).payload == original
        assert s.scalar(select(func.count()).select_from(PaidRenewalReplan)) == 1
        assert (s.get(PaidMutationResult, op) is not None) == write_completed
        assert s.get(PaidFulfillment, oid).state == ("delivered" if write_completed else "pending")
    assert panel.writes == int(write_completed)


def test_new_expiry_and_usage_are_retained_for_refund_and_history(
    engine, data, configured, monkeypatch, phase2_owner
):
    panel, oid, op, original = prepared_renewal(engine, data, configured, monkeypatch)
    user = next(iter(panel.users.values()))
    expiry = datetime.now(UTC) + timedelta(days=15)
    user.update(expire=expiry.isoformat(), used_traffic=400, lifetime_used_traffic=600)
    paid_fulfillment.maintenance(engine, panel.factory)
    with Session(engine) as s:
        revision = s.get(PaidRenewalReplan, op)
        assert revision.previous_expiry_at == expiry
        assert revision.remaining_bytes == original["carried_bytes"] - 100
        assert paid_mutations.renewal_rollback(s, revision.term_id).operation_id == op
        assert s.get(PaidProviderIntent, op).payload == original
        assert s.get(PaidFulfillment, oid).state == "delivered"
    with Session(engine) as s, s.begin():
        policy(s, phase2_owner)
        operation = s.get(ProviderOperation, op)
        sub = s.get(Subscription, operation.subscription_id)
        revision = s.get(PaidRenewalReplan, op)
        intent = RenewalIntent.model_validate(revision.payload)
        observe(s, sub, remaining=intent.resulting_bytes)
        result = refunds.request_refund(s, data.actor, oid, key="replanned-refund")
        assert s.get(RefundCase, result).state == "COMPLETED"
        assert sub.expiry_at == expiry
        assert sub.confirmed_term_id == revision.previous_term_id
        assert s.get(SubscriptionRestriction, sub.id).remaining_bytes == revision.remaining_bytes
    for table in ("paid_provider_intents", "paid_renewal_replans"):
        for verb in ("UPDATE", "DELETE FROM"):
            query = f"{verb} {table}" + (" SET payload='{}'::jsonb" if verb == "UPDATE" else "")
            with pytest.raises(DBAPIError), engine.begin() as connection:
                connection.execute(text(query))


def test_crash_during_dispatch_transaction_rolls_back_supersession(
    engine, data, configured, monkeypatch
):
    from sqlalchemy import event

    panel, oid, op, original = prepared_renewal(engine, data, configured, monkeypatch)

    def crash(*args):
        raise RuntimeError("crash before dispatch commit")

    event.listen(PaidMutationDispatch, "before_insert", crash)
    try:
        with pytest.raises(RuntimeError, match="crash before dispatch commit"):
            asyncio.run(paid_fulfillment.execute_paid_order(engine, oid, panel.factory))
    finally:
        event.remove(PaidMutationDispatch, "before_insert", crash)
    with Session(engine) as s:
        assert s.get(PaidRenewalReplan, op) is None
        assert s.get(PaidMutationDispatch, (op, "renew")) is None
        assert s.get(PaidProviderIntent, op).payload == original
    assert panel.writes == 0
    paid_fulfillment.maintenance(engine, panel.factory)
    with Session(engine) as s:
        assert s.get(PaidRenewalReplan, op) is not None
        assert s.get(PaidFulfillment, oid).state == "delivered"
    assert panel.writes == 1
