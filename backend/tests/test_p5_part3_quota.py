# ruff: noqa: F811
"""P5-U01: new plans/TestOffers sell full GiB; every historic byte, price and cost is unchanged."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from catalog_fixtures import profile as catalog_profile
from order_helpers import deliver, observe, renewal, wallet_order
from paid_fixtures import availability
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_orders_wallet import credit, data, make_order  # noqa: F401

from flexvpn import catalog, orders
from flexvpn.business_reports import GB_BYTES, order_cogs, profit_totals
from flexvpn.models import (
    ProductProviderMapping,
    ProductVersion,
    ServiceOrder,
    SubscriptionTerm,
)
from flexvpn.payment_settlement import settle_wallet_order
from flexvpn.telegram_bot.formatting import bytes_text
from flexvpn.traffic_units import DECIMAL_GB, GIB, cost_rial, gib_text

LEGACY_30 = 30 * DECIMAL_GB
NEW_30 = 30 * GIB


def test_one_five_and_thirty_gig_are_exact_binary_bytes():
    assert (1 * GIB, 5 * GIB, NEW_30) == (1_073_741_824, 5_368_709_120, 32_212_254_720)
    assert gib_text(NEW_30) == "30" and gib_text(5 * GIB) == "5"
    # What the owner saw: a decimal "1 GB" is 953.67 MiB in PasarGuard; shown truthfully now.
    assert bytes_text(DECIMAL_GB) == "954 مگ"
    assert bytes_text(LEGACY_30) == "27.94 گیگ"
    assert bytes_text(NEW_30) == "30 گیگ"
    assert bytes_text(0) == "0 گیگ"


def test_cost_per_unit_rounds_half_up_with_exact_integers():
    assert cost_rial(NEW_30, 15_000, GIB) == 450_000  # 30 GiB at 15 000 rial per GiB
    assert cost_rial(LEGACY_30, 15_000, DECIMAL_GB) == 450_000  # legacy decimal basis
    assert cost_rial(GIB // 2, 1, GIB) == 1  # exactly half rounds up
    assert cost_rial(GIB // 2 - 1, 1, GIB) == 0
    assert cost_rial(10**15, 10**7, GIB) == (10**22 + GIB // 2) // GIB
    assert order_cogs(10_000_000_001, 15_000) == 150_000  # legacy default unchanged
    with pytest.raises(ValueError):
        cost_rial(1, 1, 1024)


def _legacy_version(s, owner, product_id, *, traffic=LEGACY_30, select_it=True):
    """A version exactly as pre-P5-Part-3 code stored it (no unit column → decimal default)."""
    number = s.scalar(
        select(func.max(ProductVersion.version_number)).where(
            ProductVersion.product_id == product_id
        )
    )
    s.execute(
        text(
            "INSERT INTO product_versions (id, product_id, version_number, duration_days, "
            "traffic_bytes, selling_price_rials, cost_per_gb_rials, availability, is_current) "
            "VALUES (:id, :product, :number, 30, :traffic, 500001, 15000, 'available', false)"
        ),
        {"id": (vid := uuid4()), "product": product_id, "number": number + 1, "traffic": traffic},
    )
    profile = catalog_profile(s)
    s.add(
        ProductProviderMapping(
            product_version_id=vid,
            provider_group_id=profile.provider_group_id,
            profile_id=profile.id,
        )
    )
    s.flush()
    if select_it:
        catalog.select_version(s, owner.principal, product_id, vid)
    return s.get(ProductVersion, vid, populate_existing=True)


@pytest.mark.integration
def test_new_publication_is_gib_and_old_rows_keep_decimal_unit(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        current = s.get(ProductVersion, data.version_id)
        assert current.traffic_unit_bytes == GIB  # published by today's catalog code
        legacy = _legacy_version(s, phase2_owner, data.product_id, select_it=False)
        assert legacy.traffic_unit_bytes == DECIMAL_GB and legacy.traffic_bytes == LEGACY_30
        legacy_id = legacy.id
    # Published terms, including the unit, stay immutable.
    with Session(engine) as s, s.begin(), pytest.raises(DBAPIError, match="immutable"):
        s.execute(
            text("UPDATE product_versions SET traffic_unit_bytes = :gib WHERE id = :id"),
            {"gib": GIB, "id": legacy_id},
        )
    with Session(engine) as s, s.begin(), pytest.raises(DBAPIError):
        s.execute(
            text("UPDATE product_versions SET traffic_unit_bytes = 1024 WHERE id = :id"),
            {"id": data.version_id},
        )


@pytest.mark.integration
def test_thirty_gig_plan_orders_exactly_32212254720_bytes(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        version = catalog.publish_version(
            s,
            phase2_owner.principal,
            data.product_id,
            catalog.VersionInput(
                traffic_bytes=NEW_30,
                duration_days=30,
                selling_price_rials=500_001,
                cost_per_gb_rials=15_000,
                profile_id=catalog_profile(s).id,
            ),
        )
        order = make_order(s, data)
        row = s.get(ServiceOrder, order.id, populate_existing=True)
        assert row.product_version_id == version.id
        assert (row.traffic_bytes, row.traffic_unit_bytes) == (32_212_254_720, GIB)


@pytest.mark.integration
def test_order_unit_is_snapshotted_by_the_database_even_from_an_older_image(
    engine, data, phase2_owner
):
    with Session(engine) as s, s.begin():
        legacy = _legacy_version(s, phase2_owner, data.product_id)
        order = make_order(s, data)
        order_id = order.id
        assert s.get(ServiceOrder, order.id, populate_existing=True).traffic_unit_bytes == (
            DECIMAL_GB
        )
        # An old image never sets the column; a wrong value is corrected to the version's unit.
        for value in (None, GIB):
            payload = {c: getattr(order, c) for c in ("purchaser_user_id", "beneficiary_user_id")}
            raw = ServiceOrder(
                **payload,
                kind="purchase",
                product_id=data.product_id,
                product_version_id=legacy.id,
                traffic_bytes=legacy.traffic_bytes,
                duration_days=30,
                selling_price_rial=500_001,
                cost_per_gb_rial=15_000,
                service_amount_rial=500_001,
                traffic_unit_bytes=value,
            )
            s.add(raw)
            s.flush()
            s.refresh(raw)
            assert raw.traffic_unit_bytes == DECIMAL_GB
    # The snapshot is part of the immutable quote.
    with Session(engine) as s, s.begin(), pytest.raises(DBAPIError, match="immutable"):
        s.execute(
            text("UPDATE service_orders SET traffic_unit_bytes = :gib WHERE id = :id"),
            {"gib": GIB, "id": order_id},
        )


@pytest.mark.integration
def test_cogs_uses_each_orders_own_unit_and_legacy_history_is_unchanged(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        _legacy_version(s, phase2_owner, data.product_id, traffic=LEGACY_30)
        legacy_order = wallet_order(s, data)
        catalog.publish_version(
            s,
            phase2_owner.principal,
            data.product_id,
            catalog.VersionInput(
                traffic_bytes=NEW_30,
                duration_days=30,
                selling_price_rials=500_001,
                cost_per_gb_rials=15_000,
                profile_id=catalog_profile(s).id,
            ),
        )
        new_order = wallet_order(s, data)
        start = datetime(2000, 1, 1, tzinfo=UTC)
        end = s.scalar(select(func.clock_timestamp())) + timedelta(microseconds=1)
        totals = profit_totals(s, start, end)
        units = dict(
            s.execute(
                select(ServiceOrder.id, ServiceOrder.traffic_unit_bytes).where(
                    ServiceOrder.id.in_([legacy_order, new_order])
                )
            ).all()
        )
    assert units == {legacy_order: DECIMAL_GB, new_order: GIB}
    # 30 decimal GB at 15 000/GB (historic rule) + 30 GiB at 15 000/GiB: 450 000 each.
    assert order_cogs(LEGACY_30, 15_000, GB_BYTES) == 450_000
    assert totals.cogs_rial == 900_000


@pytest.mark.integration
def test_mixed_legacy_then_gib_renewal_carries_unused_bytes_exactly(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        _legacy_version(s, phase2_owner, data.product_id, traffic=LEGACY_30)
        first = wallet_order(s, data, cash=2 * 500_001)
        sub = deliver(s, phase2_owner, data, first)
        observe(s, sub, remaining=4_000_000_000)  # unused legacy bytes, not rounded
        catalog.publish_version(
            s,
            phase2_owner.principal,
            data.product_id,
            catalog.VersionInput(
                traffic_bytes=NEW_30,
                duration_days=30,
                selling_price_rials=500_001,
                cost_per_gb_rials=15_000,
                profile_id=catalog_profile(s).id,
            ),
        )
        renewed, _ = renewal(s, data, sub)
        resulting = s.get(SubscriptionTerm, sub.confirmed_term_id).resulting_bytes
        order = s.get(ServiceOrder, renewed)
        legacy = s.get(ServiceOrder, first)
        assert (order.traffic_bytes, order.traffic_unit_bytes) == (NEW_30, GIB)
        assert (legacy.traffic_bytes, legacy.traffic_unit_bytes) == (LEGACY_30, DECIMAL_GB)
    assert resulting == 4_000_000_000 + NEW_30  # carried + new, both exact


@pytest.mark.integration
def test_customer_never_sees_30_gig_for_a_legacy_30_gb_plan(engine, data, phase2_owner):
    from flexvpn.telegram_bot.domain import BotDomain

    with Session(engine) as s, s.begin():
        _legacy_version(s, phase2_owner, data.product_id, traffic=LEGACY_30)
    from pydantic import SecretStr

    from flexvpn.bootstrap import BootstrapConfig

    config = BootstrapConfig(
        bot_token=SecretStr("123456:" + "synthetic_test_token_" * 2),
        owner_telegram_id=100000001,
        payment_url="https://pay.example.test",
        admin_url="https://admin.example.test",
    )
    plan = BotDomain(engine, config).plan(data.actor, data.product_id)
    assert plan.traffic_bytes == LEGACY_30
    assert bytes_text(plan.traffic_bytes) == "27.94 گیگ"


@pytest.mark.integration
def test_unit_snapshot_survives_funding_and_settlement(engine, data):
    with Session(engine) as s, s.begin():
        credit(s, data, cash=500_001)
        order = make_order(s, data)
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
        row = s.get(ServiceOrder, order.id, populate_existing=True)
        assert row.status == "paid" and row.traffic_unit_bytes == GIB
