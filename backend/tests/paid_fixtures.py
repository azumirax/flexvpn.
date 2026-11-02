"""Explicit verified selections for synchronous financial domain tests.

Provider I/O and transaction separation are exercised by test_paid_checkout. These
fixtures supply the trusted domain handoff, as existing provider-success fixtures do.
"""

from datetime import UTC, datetime

import pytest
from sqlalchemy import func, inspect, select
from sqlalchemy.orm import Session

from flexvpn.models import (
    ProductProviderMapping,
    ProductVersion,
    ProviderConnection,
    ProviderGroup,
    ProvisioningProfile,
    ServiceOrder,
)
from flexvpn.paid_checkout import VerifiedAvailability, selected


def prepare_version(session, version_id):
    if "order_provider_selections" not in inspect(session.connection()).get_table_names():
        return None
    mapping = session.scalar(
        select(ProductProviderMapping).where(
            ProductProviderMapping.product_version_id == version_id,
            ProductProviderMapping.enabled.is_(True),
        )
    )
    if mapping is None:
        connection = session.scalar(select(ProviderConnection).where(ProviderConnection.enabled))
        if connection is None:
            connection = ProviderConnection(
                provider_type="pasarguard",
                name="Synthetic financial fixture",
                endpoint="https://vpn.example.test",
                secret_ref="secret://synthetic/paid",
            )
            session.add(connection)
            session.flush()
        group = session.scalar(
            select(ProviderGroup).where(
                ProviderGroup.provider_connection_id == connection.id,
                ProviderGroup.external_id == "fixture-financial-group",
            )
        )
        if group is None:
            group = ProviderGroup(
                provider_connection_id=connection.id,
                name="Synthetic financial Group",
                external_id="fixture-financial-group",
            )
            session.add(group)
            session.flush()
    else:
        group = session.get(ProviderGroup, mapping.provider_group_id)
        connection = session.get(ProviderConnection, group.provider_connection_id)
    if group.verified_at is None:
        group.verified_at = datetime.now(UTC)
        group.verified_origin = connection.endpoint
    if mapping is None or mapping.profile_id is None:
        profile = ProvisioningProfile(
            label="Synthetic financial Profile",
            provider_connection_id=connection.id,
            provider_group_id=group.id,
        )
        session.add(profile)
        if mapping is not None:
            mapping.enabled = False
        session.flush()
        mapping = ProductProviderMapping(
            product_version_id=version_id,
            provider_group_id=group.id,
            profile_id=profile.id,
        )
        session.add(mapping)
    session.flush()


def create_order(session, actor, **kwargs):
    from flexvpn import orders

    data = kwargs["data"]
    if isinstance(data, orders.OrderInput):
        version = session.scalar(
            select(ProductVersion).where(
                ProductVersion.product_id == data.product_id, ProductVersion.is_current
            )
        )
        if version is not None:
            prepare_version(session, version.id)
    return orders.create_order(session, actor, **kwargs)


def availability(session, order_id):
    order = session.get(ServiceOrder, order_id)
    if order is None:
        return None
    if "order_provider_selections" not in inspect(session.connection()).get_table_names():
        return None
    # Database time, like require_verification itself (and the db_clock fixture when used).
    return VerifiedAvailability(
        selected(session, order), session.scalar(select(func.clock_timestamp()))
    )


@pytest.fixture
def no_provider_io(monkeypatch):
    """Bot payment flows without a panel: presale verification returns the order's frozen
    selection at database time (the provider check itself is covered by test_paid_checkout)."""
    from flexvpn import paid_checkout

    async def verify(engine, actor, order_id, factory=None):
        with Session(engine) as session:
            return availability(session, order_id)

    monkeypatch.setattr(paid_checkout, "verify", verify)
