# ruff: noqa: F811
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_orders_wallet import data  # noqa: F401

from flexvpn.customer_controls import WalletAdjustmentInput, adjust_wallet
from flexvpn.ledger import LineInput, create_entry, post_entry
from flexvpn.models import PromotionalAllocation, PromotionalGrant
from flexvpn.schema import migration_heads


def test_presale_incident_history_blocks_downgrade(engine, data):
    from datetime import UTC, datetime

    from flexvpn.models import OutboxEvent, ProviderSaleHealth
    from flexvpn.paid_checkout import _sale_health

    _sale_health(engine, data.product_id, datetime.now(UTC), healthy=False)
    with Session(engine) as s:
        incident_id = s.get(ProviderSaleHealth, data.product_id).incident_id
        assert s.get(OutboxEvent, incident_id).event_type == "provider.presale_unavailable"
    with pytest.raises(DBAPIError, match="Paid provider history prevents downgrade"):
        command.downgrade(config(), "0015_live_provisioning")
    with Session(engine) as s:
        assert s.get(ProviderSaleHealth, data.product_id).incident_id == incident_id
        assert s.get(OutboxEvent, incident_id) is not None
        assert (
            s.scalar(text("SELECT version_num FROM alembic_version"))
            == "0018_notify_support_lifecycle"
        )


def config():
    return Config(str(Path(__file__).parents[1] / "alembic.ini"))


def test_empty_migration_upgrade_downgrade_and_drift(engine):
    command.downgrade(config(), "base")
    command.upgrade(config(), "0009_sms_settlement")
    command.upgrade(config(), "head")
    command.check(config())
    assert migration_heads() == frozenset({"0018_notify_support_lifecycle"})
    assert {"discount_redemptions", "promotional_allocations", "referral_commissions"} <= set(
        inspect(engine).get_table_names()
    )


def test_phase3c_legacy_promo_balance_and_active_hold_backfill(engine, data):
    command.downgrade(config(), "0009_sms_settlement")
    order_id, hold_id = uuid4(), uuid4()
    with Session(engine) as s, s.begin():
        entry = create_entry(
            s,
            description="Synthetic Phase 3-C credit",
            lines=[
                LineInput(account_id=data.asset, side="debit", amount_rials=600000),
                LineInput(account_id=data.promotional, side="credit", amount_rials=600000),
            ],
        )
        post_entry(s, entry.id)
        s.execute(
            text(
                "INSERT INTO "
                "service_orders(id,purchaser_user_id,beneficiary_user_id,kind,"
                "product_id,product_version_id,traffic_bytes,duration_days,"
                "selling_price_rial,cost_per_gb_rial,service_amount_rial) "
                "SELECT "
                ":oid,:uid,:uid,'purchase',product_id,id,traffic_bytes,"
                "duration_days,selling_price_rials,cost_per_gb_rials,selling_price_rials "
                "FROM product_versions WHERE id=:vid"
            ),
            {"oid": order_id, "uid": data.actor.user_id, "vid": data.version_id},
        )
        s.execute(
            text(
                "INSERT INTO "
                "order_funding(order_id,mode,service_amount_rial,"
                "cash_contribution_rial,promotional_contribution_rial,bank_base_remainder_rial) "
                "VALUES (:oid,'bonus',500001,0,500001,0)"
            ),
            {"oid": order_id},
        )
        s.execute(
            text(
                "INSERT INTO wallet_holds(id,order_id,user_id,source,amount_rial) VALUES "
                "(:hid,:oid,:uid,'promotional',500001)"
            ),
            {"hid": hold_id, "oid": order_id, "uid": data.actor.user_id},
        )
        s.execute(
            text("UPDATE service_orders SET status='reserved' WHERE id=:oid"), {"oid": order_id}
        )
    command.upgrade(config(), "head")
    command.check(config())
    with Session(engine) as s:
        grant = s.scalar(select(PromotionalGrant))
        assert (
            grant.source == "legacy"
            and grant.amount_rial == 600000
            and grant.journal_entry_id is None
        )
        allocation = s.scalar(select(PromotionalAllocation))
        assert allocation.hold_id == hold_id and allocation.amount_rial == 500001
    with pytest.raises(DBAPIError, match="history requires"):
        command.downgrade(config(), "0009_sms_settlement")


def test_downgrade_refuses_new_grant_financial_history(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        adjust_wallet(
            s,
            phase2_owner.principal,
            key="grant",
            data=WalletAdjustmentInput(
                user_id=data.actor.user_id,
                action="promotional_grant",
                amount_rial=100,
                reason="Synthetic",
            ),
        )
    with pytest.raises(DBAPIError, match="history requires"):
        command.downgrade(config(), "0009_sms_settlement")
    with Session(engine) as s:
        assert s.scalar(select(PromotionalGrant.amount_rial)) == 100
