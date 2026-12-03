# ruff: noqa: F811
import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from catalog_fixtures import publish_version as publish_mapped_version
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_orders_wallet import data  # noqa: F401
from test_paid_checkout import configured  # noqa: F401
from test_paid_renewal_recovery import prepared_renewal

from flexvpn import paid_fulfillment, provisioning
from flexvpn.models import (
    OutboxEvent,
    PaidFulfillment,
    ProviderOperation,
    ProviderPoll,
    Subscription,
)


def poll(engine, sid, panel):
    with Session(engine) as s, s.begin():
        s.get(ProviderPoll, sid).next_poll_at = datetime.now(UTC)
    asyncio.run(provisioning.poll_subscription(engine, sid, panel.factory))


@pytest.mark.parametrize("counter", ["historical", "reset", "new_usage"])
def test_expired_renewal_activates_only_from_its_confirmed_cycle_baseline(
    engine, data, configured, monkeypatch, counter
):
    panel, oid, op, _ = prepared_renewal(engine, data, configured, monkeypatch, expired=True)
    paid_fulfillment.maintenance(engine, panel.factory)
    with Session(engine) as s:
        sid = s.get(ProviderOperation, op).subscription_id
        assert s.get(Subscription, sid).state == "on_hold"
        assert s.get(PaidFulfillment, oid).state == "delivered"
    user = next(iter(panel.users.values()))
    user.update(
        status="active",
        online_at=datetime.now(UTC).isoformat(),
        expire=(datetime.now(UTC) + timedelta(days=30)).isoformat(),
    )
    if counter == "reset":
        user.update(used_traffic=1, lifetime_used_traffic=501)
    elif counter == "new_usage":
        user.update(used_traffic=301, lifetime_used_traffic=501)
    for _ in range(2):
        poll(engine, sid, panel)
    with Session(engine) as s:
        sub = s.get(Subscription, sid)
        assert sub.state == ("active" if counter == "new_usage" else "on_hold")
        assert (sub.expiry_at is not None) == (counter == "new_usage")
        assert s.scalar(
            select(func.count())
            .select_from(OutboxEvent)
            .where(
                OutboxEvent.event_type == "subscription.activated",
            )
        ) == (2 if counter == "new_usage" else 1)


@pytest.mark.parametrize("concurrent", [False, True])
def test_additional_waiting_renewals(
    engine, data, configured, monkeypatch, phase2_owner, concurrent
):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from paid_fixtures import create_order
    from test_orders_wallet import credit

    from flexvpn import catalog, orders, paid_checkout
    from flexvpn.models import OrderSettlement, ProductProviderMapping, SubscriptionTerm

    panel, _, op, _ = prepared_renewal(engine, data, configured, monkeypatch, expired=True)
    paid_fulfillment.maintenance(engine, panel.factory)
    user = next(iter(panel.users.values()))
    duration, limit = user["on_hold_expire_duration"], user["data_limit"]
    new_duration = 90 * 86400
    with Session(engine) as s, s.begin():
        sid = s.get(ProviderOperation, op).subscription_id
        first_term = s.get(Subscription, sid).confirmed_term_id
        mapping = s.get(ProductProviderMapping, s.get(SubscriptionTerm, first_term).mapping_id)
        version = publish_mapped_version(
            s,
            phase2_owner.principal,
            data.product_id,
            catalog.VersionInput(
                traffic_bytes=12345,
                duration_days=90,
                selling_price_rials=100000,
                cost_per_gb_rials=0,
            ),
        )
        assert (
            s.scalar(
                select(ProductProviderMapping).where(
                    ProductProviderMapping.product_version_id == version.id
                )
            ).profile_id
            == mapping.profile_id
        )
    for index in range(3):
        with Session(engine) as s, s.begin():
            credit(s, data, cash=500001)
            order = create_order(
                s,
                data.actor,
                key=f"extra-{index}",
                data=orders.OrderInput(
                    product_id=data.product_id,
                    beneficiary_user_id=data.actor.user_id,
                    kind="renewal",
                    target_subscription_id=sid,
                ),
            )
            assert order.renewal_warning == paid_fulfillment.ON_HOLD_WARNING
            oid = order.id
        asyncio.run(
            paid_checkout.fund_order(
                engine,
                data.actor,
                oid,
                key=f"extra-fund-{index}",
                mode=orders.FundingMode.CASH,
                factory=panel.factory,
            )
        )
        if concurrent:
            barrier = Barrier(3)

            def recover(_, barrier=barrier, oid=oid):
                barrier.wait(timeout=10)
                try:
                    asyncio.run(paid_fulfillment.execute_paid_order(engine, oid, panel.factory))
                except ValueError as error:
                    assert "already in progress" in str(error)

            with ThreadPoolExecutor(max_workers=3) as pool:
                list(pool.map(recover, range(3)))
        else:
            asyncio.run(paid_fulfillment.execute_paid_order(engine, oid, panel.factory))
        asyncio.run(paid_fulfillment.execute_paid_order(engine, oid, panel.factory))
        poll(engine, sid, panel)
        assert user["data_limit"] == limit + (index + 1) * 12345
        # Spec §6.7 (owner decision 2026-12-02): an unused On Hold service waits with the new
        # plan's duration; unused traffic still carries forward.
        assert user["on_hold_expire_duration"] == new_duration
        assert user["expire"] is None
        with Session(engine) as s:
            sub = s.get(Subscription, sid)
            term = s.get(SubscriptionTerm, sub.confirmed_term_id)
            assert sub.state == "on_hold" and sub.activation_at is None
            assert term.duration_seconds == new_duration != duration
            assert term.validity_start == "first_connection"
            assert s.get(PaidFulfillment, oid).state == "delivered"
    expiry = datetime.now(UTC) + timedelta(seconds=new_duration)
    user.update(status="active", online_at=datetime.now(UTC).isoformat(), expire=expiry.isoformat())
    poll(engine, sid, panel)
    with Session(engine) as s:
        assert s.get(Subscription, sid).state == "on_hold"
    user.update(
        used_traffic=301, lifetime_used_traffic=501, online_at=datetime.now(UTC).isoformat()
    )
    poll(engine, sid, panel)
    poll(engine, sid, panel)
    with Session(engine) as s:
        sub = s.get(Subscription, sid)
        assert sub.state == "active" and sub.expiry_at == expiry
        assert s.get(SubscriptionTerm, first_term).duration_seconds == duration
        assert s.scalar(select(func.count()).select_from(SubscriptionTerm)) == 5
        assert s.scalar(select(func.count()).select_from(OrderSettlement)) == 5
        assert (
            s.scalar(
                select(func.count())
                .select_from(OutboxEvent)
                .where(OutboxEvent.event_type == "subscription.activated")
            )
            == 2
        )
    assert panel.writes == 4
