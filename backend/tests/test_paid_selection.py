# ruff: noqa: F811
import asyncio

import pytest
from catalog_fixtures import publish_version as publish_mapped_version
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_orders_wallet import data  # noqa: F401
from test_paid_checkout import configured, fund  # noqa: F401

from flexvpn import catalog, paid_fulfillment, provisioning, subscriptions
from flexvpn.models import (
    OrderProviderSelection,
    OrderSettlement,
    OutboxEvent,
    PaidFulfillment,
    ProductProviderMapping,
    ProviderConnection,
    ProviderGroup,
    ProviderOperation,
    ProvisioningProfile,
    ServiceOrder,
)


def change_selection(engine, oid, change):
    with Session(engine) as s, s.begin():
        selection = s.get(OrderProviderSelection, oid)
        if change == "mapping":
            s.get(ProductProviderMapping, selection.mapping_id).enabled = False
        elif change == "profile":
            s.get(ProvisioningProfile, selection.profile_id).enabled = False
        elif change == "group":
            s.get(ProviderGroup, selection.provider_group_id).enabled = False
        else:
            connection = s.get(ProviderConnection, selection.provider_connection_id)
            if change == "connection":
                connection.enabled = False
            elif change == "origin":
                connection.endpoint = "https://changed.example.test"
            else:
                connection.secret_ref = "secret://synthetic/changed"


@pytest.mark.parametrize(
    "change", ["mapping", "profile", "group", "connection", "origin", "secret_ref"]
)
def test_frozen_selection_drift_requires_one_manual_review(engine, data, configured, change):
    panel, oid = configured
    fund(engine, data, configured, wallet=True)
    change_selection(engine, oid, change)
    for _ in range(2):
        paid_fulfillment.maintenance(engine, panel.factory)
    assert panel.posts == panel.writes == 0
    with Session(engine) as s:
        assert s.get(ServiceOrder, oid).status == "paid"
        assert s.get(PaidFulfillment, oid).state == "manual_review"
        assert s.scalar(select(func.count()).select_from(OrderSettlement)) == 1
        assert (
            s.scalar(
                select(func.count())
                .select_from(OutboxEvent)
                .where(OutboxEvent.event_type == "provider.fulfillment_manual_review")
            )
            == 1
        )


def test_configuration_change_during_provider_read_blocks_direct_executor(engine, data, configured):
    panel, oid = configured
    fund(engine, data, configured, wallet=True)
    with Session(engine) as s, s.begin():
        subscriptions.prepare_paid_subscription(
            s, user_id=data.actor.user_id, product_id=data.product_id, source_ref=oid
        )
        operation = s.scalar(select(ProviderOperation))
        provisioning.bind_operation(s, operation)
        operation_id = operation.id

    def factory(endpoint, reference):
        adapter = panel.factory(endpoint, reference)
        original = adapter.health

        async def health():
            result = await original()
            change_selection(engine, oid, "profile")
            return result

        adapter.health = health
        return adapter

    asyncio.run(provisioning.execute_operation(engine, operation_id, factory))
    asyncio.run(provisioning.execute_operation(engine, operation_id, panel.factory))
    assert panel.posts == 0
    with Session(engine) as s:
        assert s.get(PaidFulfillment, oid).state == "manual_review"


def test_new_catalog_version_cannot_change_accepted_terms(engine, data, configured, phase2_owner):
    panel, oid = configured
    fund(engine, data, configured, wallet=True)
    with Session(engine) as s, s.begin():
        order = s.get(ServiceOrder, oid)
        expected_bytes, expected_duration = order.traffic_bytes, order.duration_days * 86400
        original_version = order.product_version_id
        publish_mapped_version(
            s,
            phase2_owner.principal,
            data.product_id,
            catalog.VersionInput(
                traffic_bytes=12345,
                duration_days=90,
                selling_price_rials=999000,
                cost_per_gb_rials=0,
            ),
        )
    paid_fulfillment.maintenance(engine, panel.factory)
    user = next(iter(panel.users.values()))
    assert user["data_limit"] == expected_bytes
    assert user["on_hold_expire_duration"] == expected_duration
    with Session(engine) as s:
        assert s.get(OrderProviderSelection, oid).product_version_id == original_version
        assert s.get(PaidFulfillment, oid).state == "delivered"
