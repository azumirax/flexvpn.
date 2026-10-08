from datetime import UTC, datetime
from uuid import uuid4

import pytest
from paid_fixtures import availability, create_order
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_subscriptions import provision, seed

from flexvpn import orders, payments, provider_config
from flexvpn.identity import VerifiedCustomerPrincipal
from flexvpn.models import (
    JournalEntry,
    OrderFunding,
    PaymentAttempt,
    ProductProviderMapping,
    ProvisioningProfile,
    ServiceOrder,
    TelegramIdentity,
    WalletHold,
)
from flexvpn.wallet import ensure_wallets


@pytest.mark.parametrize("boundary", ["quote", "funding", "payment"])
def test_cross_group_renewal_blocked_before_new_financial_effects(engine, phase2_owner, boundary):
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
        session.add(TelegramIdentity(user_id=data.user, telegram_id=111))
        ensure_wallets(session, data.user)
        sub = provision(session, data)
        actor = VerifiedCustomerPrincipal(data.user)
        request = orders.OrderInput(
            product_id=data.product,
            beneficiary_user_id=data.user,
            kind=orders.OrderKind.RENEWAL,
            target_subscription_id=sub.id,
        )
        order = None
        if boundary != "quote":
            order = create_order(session, actor, key="quote", data=request)
        if boundary == "payment":
            orders.reserve_funding(
                session,
                actor,
                order.id,
                key="fund",
                mode=orders.FundingMode.CASH,
                verification=availability(session, order.id),
            )
        old = session.scalar(
            select(ProductProviderMapping).where(
                ProductProviderMapping.product_version_id == data.version,
                ProductProviderMapping.enabled.is_(True),
            )
        )
        old.enabled = False
        session.flush()
        other = provider_config.create_group(
            session,
            phase2_owner.principal,
            data.connection,
            provider_config.GroupInput(external_id="another-group", name="Other"),
        )
        other.verified_at = datetime.now(UTC)
        other.verified_origin = "https://vpn.example.test"
        profile = ProvisioningProfile(
            label="Other target", provider_group_id=other.id, provider_connection_id=data.connection
        )
        session.add(profile)
        session.flush()
        provider_config.create_mapping(
            session, phase2_owner.principal, data.version, other.id, profile_id=profile.id
        )
        with pytest.raises(orders.RenewalGroupUnavailable) as error, session.begin_nested():
            if boundary == "quote":
                create_order(session, actor, key=str(uuid4()), data=request)
            elif boundary == "funding":
                orders.reserve_funding(
                    session,
                    actor,
                    order.id,
                    key="fund",
                    mode=orders.FundingMode.CASH,
                )
            else:
                payments.create_attempt(
                    session,
                    actor,
                    order.id,
                    key="attempt",
                )
        assert error.value.code == "renewal_group_unavailable"
        assert "این طرح برای تمدید سرویس فعلی قابل استفاده نیست" in str(error.value)
        assert sub.provider_group_id == data.group
        for model in (WalletHold, JournalEntry, PaymentAttempt):
            assert session.scalar(select(func.count()).select_from(model)) == 0
        assert session.scalar(select(func.count()).select_from(OrderFunding)) == (
            1 if boundary == "payment" else 0
        )
        assert session.scalar(select(func.count()).select_from(ServiceOrder)) == (
            0 if boundary == "quote" else 1
        )


def test_same_group_renewal_keeps_frozen_version(engine, phase2_owner):
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
        session.add(TelegramIdentity(user_id=data.user, telegram_id=111))
        ensure_wallets(session, data.user)
        sub = provision(session, data)
        actor = VerifiedCustomerPrincipal(data.user)
        order = create_order(
            session,
            actor,
            key="quote",
            data=orders.OrderInput(
                product_id=data.product,
                beneficiary_user_id=data.user,
                kind=orders.OrderKind.RENEWAL,
                target_subscription_id=sub.id,
            ),
        )
        result = orders.reserve_funding(
            session,
            actor,
            order.id,
            key="fund",
            mode=orders.FundingMode.CASH,
            verification=availability(session, order.id),
        )
        assert result.product_version_id == data.version
        assert result.target_subscription_id == sub.id
