# ruff: noqa: F811
"""Focused E.3B coverage using the existing E.3A fulfillment pipeline."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from gift_helpers import renewal_confirmation
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_orders_wallet import credit, data  # noqa: F401
from test_paid_reenable import RenewalPanel

from flexvpn import (
    auto_renew,
    gifts,
    orders,
    paid_checkout,
    paid_fulfillment,
    provider_config,
    provisioning,
)
from flexvpn.models import (
    AutoRenewAttempt,
    AutoRenewPreference,
    OrderSettlement,
    PaidFulfillment,
    PaymentAttempt,
    ProductProviderMapping,
    ProviderConnection,
    ProviderGroup,
    ProviderOperation,
    ProviderPoll,
    ProvisioningProfile,
    ServiceOrder,
    Subscription,
    SubscriptionTerm,
    WalletHold,
)


@pytest.fixture
def e3b_panel(engine, data, phase2_owner):
    panel = RenewalPanel()
    with Session(engine) as session, session.begin():
        connection = session.scalar(
            select(ProviderConnection).where(ProviderConnection.enabled)
        ) or provider_config.create_connection(
            session,
            phase2_owner.principal,
            provider_config.ConnectionInput(
                name="Synthetic E.3B panel",
                endpoint="https://vpn.example.test",
                secret_ref="secret://synthetic/e3b",
            ),
        )
        asyncio.run(
            provisioning.refresh_groups(
                session, phase2_owner.principal, connection.id, panel.factory
            )
        )
        group = session.scalar(
            select(ProviderGroup).where(ProviderGroup.provider_connection_id == connection.id)
        )
        profile = ProvisioningProfile(
            label="Synthetic E.3B profile",
            provider_connection_id=connection.id,
            provider_group_id=group.id,
        )
        session.add(profile)
        session.flush()
        old = session.scalar(
            select(ProductProviderMapping).where(
                ProductProviderMapping.product_version_id == data.version_id,
                ProductProviderMapping.enabled,
            )
        )
        if old is not None:
            old.enabled = False
            session.flush()
        provider_config.create_mapping(
            session,
            phase2_owner.principal,
            data.version_id,
            group.id,
            profile_id=profile.id,
        )
    return panel


def _gift_order(session, data):
    confirmation = gifts.ConfirmedGift(gifts.resolve_recipient(session, data.actor, "222"))
    return gifts.create_gift_order(
        session,
        data.actor,
        key="gift-purchase",
        product_id=data.product_id,
        confirmation=confirmation,
    )


def test_gift_purchase_and_renewal_use_beneficiary_service_and_one_pipeline(
    engine, data, e3b_panel
):
    panel = e3b_panel
    with Session(engine) as session, session.begin():
        gift = _gift_order(session, data)
        credit(session, data, cash=1_000_002)
    asyncio.run(
        paid_checkout.fund_order(
            engine,
            data.actor,
            gift.order_id,
            key="gift-fund",
            mode=orders.FundingMode.CASH,
            factory=panel.factory,
        )
    )
    paid_fulfillment.maintenance(engine, panel.factory)

    with Session(engine) as session, session.begin():
        purchase_term = session.scalar(
            select(SubscriptionTerm).where(SubscriptionTerm.source_ref == gift.order_id)
        )
        subscription = session.get(Subscription, purchase_term.subscription_id)
        assert subscription.user_id == data.recipient.user_id
        assert subscription.state == "on_hold" and subscription.expiry_at is None
        renewal = gifts.create_gift_order(
            session,
            data.actor,
            key="gift-renewal",
            product_id=data.product_id,
            confirmation=renewal_confirmation(session, data.actor, subscription),
        )
        subscription_id = subscription.id
        original_duration = purchase_term.duration_seconds
        original_resulting_bytes = purchase_term.resulting_bytes

    asyncio.run(
        paid_checkout.fund_order(
            engine,
            data.actor,
            renewal.order_id,
            key="gift-renewal-fund",
            mode=orders.FundingMode.CASH,
            factory=panel.factory,
        )
    )
    paid_fulfillment.maintenance(engine, panel.factory)
    paid_fulfillment.maintenance(engine, panel.factory)

    with Session(engine) as session:
        subscription = session.get(Subscription, subscription_id)
        term = session.get(SubscriptionTerm, subscription.confirmed_term_id)
        assert term.source_ref == renewal.order_id
        assert subscription.user_id == data.recipient.user_id
        assert subscription.state == "on_hold" and subscription.expiry_at is None
        assert term.duration_seconds == original_duration
        assert term.resulting_bytes == original_resulting_bytes + renewal.traffic_bytes
        assert session.get(PaidFulfillment, gift.order_id).state == "delivered"
        assert session.get(PaidFulfillment, renewal.order_id).state == "delivered"
        assert panel.posts == 1 and panel.writes == 1 and len(panel.users) == 1


def test_auto_renew_verifies_before_charge_then_fulfills_without_second_payment(
    engine, data, e3b_panel
):
    panel = e3b_panel
    with Session(engine) as session, session.begin():
        order = orders.create_order(
            session,
            data.actor,
            key="initial-order",
            data=orders.OrderInput(
                product_id=data.product_id,
                beneficiary_user_id=data.actor.user_id,
            ),
        )
        credit(session, data, cash=1_000_002)
    asyncio.run(
        paid_checkout.fund_order(
            engine,
            data.actor,
            order.id,
            key="initial-fund",
            mode=orders.FundingMode.CASH,
            factory=panel.factory,
        )
    )
    paid_fulfillment.maintenance(engine, panel.factory)

    with Session(engine) as session, session.begin():
        subscription = session.scalar(
            select(Subscription)
            .join(SubscriptionTerm, SubscriptionTerm.subscription_id == Subscription.id)
            .where(SubscriptionTerm.source_ref == order.id)
        )
        subscription_id = subscription.id
        user = next(iter(panel.users.values()))
        observed = datetime.now(UTC)
        user.update(
            status="active",
            used_traffic=9_500_000_002,
            lifetime_used_traffic=9_500_000_002,
            online_at=observed.isoformat(),
            on_hold_expire_duration=None,
            expire=(observed + timedelta(days=30)).isoformat(),
        )
        session.get(ProviderPoll, subscription_id).next_poll_at = observed - timedelta(seconds=1)
    asyncio.run(provisioning.poll_subscription(engine, subscription_id, panel.factory))

    with Session(engine) as session, session.begin():
        auto_renew.set_preference(
            session, data.actor, subscription_id, enabled=True, key="enable-auto"
        )
    panel.offline = True
    asyncio.run(auto_renew.process(engine, subscription_id, panel.factory))
    with Session(engine) as session:
        attempt = session.scalar(
            select(AutoRenewAttempt).where(AutoRenewAttempt.subscription_id == subscription_id)
        )
        renewal_order = session.get(ServiceOrder, attempt.order_id)
        assert renewal_order.status == "pending"
        assert session.get(AutoRenewPreference, subscription_id).operational_state == (
            "SERVICE_UNAVAILABLE"
        )
        assert session.scalar(select(func.count()).select_from(OrderSettlement)) == 1
        assert session.scalar(select(func.count()).select_from(WalletHold)) == 1

    panel.offline = False
    asyncio.run(auto_renew.process(engine, subscription_id, panel.factory))
    paid_fulfillment.maintenance(engine, panel.factory)
    paid_fulfillment.maintenance(engine, panel.factory)

    with Session(engine) as session:
        attempt = session.scalar(
            select(AutoRenewAttempt).where(AutoRenewAttempt.subscription_id == subscription_id)
        )
        renewal_order = session.get(ServiceOrder, attempt.order_id)
        operation = session.scalar(
            select(ProviderOperation).where(ProviderOperation.business_key == renewal_order.id)
        )
        subscription = session.get(Subscription, subscription_id)
        assert attempt.state == "accepted" and renewal_order.status == "paid"
        assert operation.status == "succeeded"
        assert subscription.confirmed_term_id == operation.term_id
        assert session.get(PaidFulfillment, renewal_order.id).state == "delivered"
        assert session.scalar(select(func.count()).select_from(OrderSettlement)) == 2
        assert session.scalar(select(func.count()).select_from(PaymentAttempt)) == 0
        assert panel.posts == 1 and panel.writes == 1 and len(panel.users) == 1
