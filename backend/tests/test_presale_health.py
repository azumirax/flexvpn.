# ruff: noqa: F811
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, inspect, select
from sqlalchemy.orm import Session
from test_orders_wallet import data  # noqa: F401
from test_paid_checkout import configured, fund  # noqa: F401

from flexvpn import orders, paid_checkout, paid_fulfillment
from flexvpn.models import (
    OrderFunding,
    OrderProviderSelection,
    OrderSettlement,
    OutboxEvent,
    ProviderSaleHealth,
    ProvisioningProfile,
    Subscription,
)


def events(s, kind):
    return s.scalar(
        select(func.count())
        .select_from(OutboxEvent)
        .where(OutboxEvent.event_type == f"provider.presale_{kind}")
    )


@pytest.mark.parametrize("failure", ["offline", "inactive_group", "wrong_group", "profile"])
def test_presale_outage_recovery_preserves_existing_services(engine, data, configured, failure):
    panel, original = configured
    fund(engine, data, configured, wallet=True)
    paid_fulfillment.maintenance(engine, panel.factory)
    with Session(engine) as s, s.begin():
        sub = s.scalar(select(Subscription))
        before = {column.key: getattr(sub, column.key) for column in inspect(Subscription).columns}
        order = orders.create_order(
            s,
            data.actor,
            key="new-sale",
            data=orders.OrderInput(
                product_id=data.product_id, beneficiary_user_id=data.actor.user_id
            ),
        )
        oid = order.id
        selected = s.get(OrderProviderSelection, oid)
        frozen = (selected.mapping_id, selected.profile_id, selected.provider_group_id)
        if failure == "profile":
            s.get(ProvisioningProfile, selected.profile_id).enabled = False
    panel.offline = failure == "offline"
    panel.disabled = failure == "inactive_group"
    panel.group_id = 77 if failure == "wrong_group" else 9
    for _ in range(3):
        with pytest.raises(paid_checkout.ProviderUnavailable):
            asyncio.run(
                paid_checkout.fund_order(
                    engine,
                    data.actor,
                    oid,
                    key="new-fund",
                    mode=orders.FundingMode.CASH,
                    factory=panel.factory,
                )
            )
    with Session(engine) as s, s.begin():
        assert events(s, "unavailable") == 1 and events(s, "resolved") == 0
        assert s.get(OrderFunding, oid) is None
        assert s.scalar(select(func.count()).select_from(OrderSettlement)) == 1
        assert s.get(ProviderSaleHealth, data.product_id).incident_id is not None
        s.get(ProvisioningProfile, frozen[1]).enabled = True
    panel.offline = panel.disabled = False
    panel.group_id = 9
    for _ in range(2):
        asyncio.run(paid_checkout.verify(engine, data.actor, oid, panel.factory))
    with Session(engine) as s:
        assert events(s, "unavailable") == events(s, "resolved") == 1
        assert s.get(ProviderSaleHealth, data.product_id).incident_id is None
        sub = s.scalar(select(Subscription))
        assert {
            column.key: getattr(sub, column.key) for column in inspect(Subscription).columns
        } == before
        selected = s.get(OrderProviderSelection, oid)
        assert (selected.mapping_id, selected.profile_id, selected.provider_group_id) == frozen
    panel.offline = True
    with pytest.raises(paid_checkout.ProviderUnavailable):
        asyncio.run(paid_checkout.verify(engine, data.actor, oid, panel.factory))
    with Session(engine) as s:
        assert events(s, "unavailable") == 2 and events(s, "resolved") == 1
    assert panel.posts == 1 and panel.writes == 0


def test_concurrent_outage_and_stale_recovery_do_not_duplicate_or_resolve(engine, data, configured):
    panel, oid = configured
    panel.offline = True

    def verify(_):
        with pytest.raises(paid_checkout.ProviderUnavailable):
            asyncio.run(paid_checkout.verify(engine, data.actor, oid, panel.factory))

    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(verify, range(3)))
    paid_checkout._sale_health(
        engine, data.product_id, datetime.now(UTC) - timedelta(days=1), healthy=True
    )
    with Session(engine) as s:
        assert events(s, "unavailable") == 1 and events(s, "resolved") == 0
        assert s.get(ProviderSaleHealth, data.product_id).incident_id is not None
