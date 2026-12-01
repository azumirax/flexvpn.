# ruff: noqa: F811
"""Owner-approved net profit (2026-10-11): revenue at settlement, newly purchased traffic COGS from
the order snapshot, refunds/recovered commission/never-incurred COGS in the decision period,
ledger credit expense, uplift and VAT excluded."""

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from catalog_fixtures import publish_version as publish_mapped_version
from paid_fixtures import availability
from sqlalchemy import cast, func, literal, select
from sqlalchemy.orm import Session
from sqlalchemy.types import Date
from test_admin_core import as_admin, key, make_admin
from test_orders_wallet import credit, data, make_order  # noqa: F401
from test_payments import setup  # noqa: F401
from test_promotions_controls import grant
from test_refunds import CARD, bank_order, deliver, observe, renewal, wallet_order
from test_refunds import policy as refund_policy

from flexvpn import business_reports, catalog, orders, promotions, referrals, refunds
from flexvpn.access import PermissionCode as P
from flexvpn.business_reports import GB_BYTES, order_cogs, profit_totals
from flexvpn.models import (
    OrderSettlement,
    PaymentAllocation,
    RefundCase,
    ServiceOrder,
    SubscriptionTerm,
)
from flexvpn.payment_settlement import settle_wallet_order
from flexvpn.traffic_units import GIB

pytestmark = pytest.mark.integration
PRICE = 500_001
TRAFFIC = 10_000_000_001  # catalog fixture: just over 10 decimal GB worth of bytes
COST = 15_000  # rial per gig in the fixture's immutable version
# The fixture publishes through today's catalog, so its version (and orders) cost per GiB;
# legacy decimal-GB cost keeps its own regression in test_p5_part3_quota.py.
UNIT = GIB
DISCOUNT = 100_001


def far(session):
    """[epoch, observed) — every record already written, including earlier in the caller's open
    transaction. now() is that transaction's start; settlement/refund times use clock_timestamp(),
    so a slow transaction must be bounded by the real clock (1 µs closes the half-open end)."""
    observed = session.scalar(select(func.clock_timestamp()))
    return datetime(2000, 1, 1, tzinfo=UTC), observed + timedelta(microseconds=1)


def test_partial_gb_cogs_is_exact_and_rounds_half_up():
    assert order_cogs(TRAFFIC, COST) == 150_000  # 150 000.000015 rial
    assert order_cogs(1_500_000_000, 15_000) == 22_500
    assert order_cogs(1_333_333_333, 1_001) == 1_335  # 1 334.666…
    assert order_cogs(500_000_000, 1) == 1  # exactly half rounds up
    assert order_cogs(499_999_999, 1) == 0
    huge = order_cogs(10**15, 10**7)  # far beyond bigint products, still exact
    assert huge == 10**15 * 10**7 // GB_BYTES


def test_purchase_discount_mixed_funding_commission_refund_and_credit(
    engine, setup, data, phase2_owner, phase2_browser
):
    cogs = order_cogs(TRAFFIC, COST, UNIT)
    with Session(engine) as s, s.begin():
        # Promotional credit granted by an admin is a ledger expense at grant time.
        grant(s, phase2_owner, data.actor.user_id, amount=100_000)
        token = referrals.invitation(s, data.recipient)
        referrals.assign_referrer(s, data.actor, token)
        referrals.publish_rate(
            s, phase2_owner.principal, key="rate", data=referrals.ReferralRateInput(rate_bps=1000)
        )
    with Session(engine) as s, s.begin():
        # A: mixed wallet cash + promotional funding.
        credit(s, data, cash=PRICE - 100_000)
        mixed = make_order(s, data)
        orders.reserve_funding(
            s,
            data.actor,
            mixed.id,
            key=str(uuid4()),
            mode="combined",
            verification=availability(s, mixed.id),
        )
        settle_wallet_order(
            s, data.actor, mixed.id, key=str(uuid4()), verification=availability(s, mixed.id)
        )
        # B: discounted cash purchase, later refunded before any provider delivery.
        promotions.save_discount(
            s,
            phase2_owner.principal,
            key="discount",
            data=promotions.DiscountInput(code="PROFIT", kind="fixed", value=DISCOUNT),
        )
        credit(s, data, cash=PRICE - DISCOUNT)
        discounted = make_order(s, data)
        promotions.apply_discount(s, data.actor, discounted.id, key="apply", code="PROFIT")
        orders.reserve_funding(
            s,
            data.actor,
            discounted.id,
            key="fund",
            mode="cash",
            verification=availability(s, discounted.id),
        )
        settle_wallet_order(
            s, data.actor, discounted.id, key="settle", verification=availability(s, discounted.id)
        )
    # C: bank-funded purchase with payment uplift and a 10 % referral commission.
    bank = bank_order(engine, setup, data, phase2_owner)
    with Session(engine) as s, s.begin():
        refunds.request_refund(
            s, phase2_owner.principal, discounted.id, key="refund", category="SERVICE_NOT_DELIVERED"
        )
        uplift = s.scalar(
            select(PaymentAllocation.uplift_rial).where(PaymentAllocation.order_id == bank)
        )
    assert uplift > 0
    with phase2_browser as client:
        body = client.get("/admin/business/dashboard").json()
        rows = client.get("/admin/reports/sales").json()["items"]
        statement = client.get("/admin/reports/profit").json()["items"]
    today = body["today"]
    sales, profit = today["sales"], today["profit"]
    revenue = PRICE + (PRICE - DISCOUNT) + PRICE
    # Mixed funding: each part counted once and the parts add up to the service amount.
    assert sales["promotional_rial"] == 100_000 and sales["bank_rial"] == PRICE
    assert sales["wallet_cash_rial"] + sales["promotional_rial"] + sales["bank_rial"] == revenue
    assert sales["uplift_rial"] == uplift  # reported apart, never revenue
    assert profit["recognized_revenue_rial"] == revenue
    assert profit["refunds_rial"] == PRICE - DISCOUNT
    assert profit["net_revenue_rial"] == revenue - (PRICE - DISCOUNT)
    assert profit["cogs_rial"] == 3 * cogs
    assert profit["cogs_reversed_rial"] == cogs  # B was never delivered
    assert profit["net_cogs_rial"] == 2 * cogs
    assert profit["commission_rial"] == 50_000  # 10 % of the bank base only
    assert profit["commission_recovered_rial"] == 0
    assert profit["credit_expense_rial"] == 100_000
    assert profit["net_profit_rial"] == revenue - (PRICE - DISCOUNT) - 2 * cogs - 50_000 - 100_000
    assert body["profit"] == {
        "available": True,
        "policy": "owner_approved_2026_12_01",
        "vat_applied": False,
        "promotional_liability_rial": 0,  # the granted credit was spent on order A
    }
    assert {row["cogs_rial"] for row in rows} == {cogs}
    assert len(statement) == 1 and statement[0]["net_profit_rial"] == profit["net_profit_rial"]


def test_renewal_costs_only_new_bytes_and_snapshot_survives_catalog_edit(
    engine, data, phase2_owner
):
    cogs = order_cogs(TRAFFIC, COST, UNIT)
    with Session(engine) as s, s.begin():
        first = wallet_order(s, data, cash=2 * PRICE)
        sub = deliver(s, phase2_owner, data, first)
        observe(s, sub, remaining=4_000_000_000)  # unused bytes carried into the renewal
        # Outlive now() + 1 s inside the transaction, as on the slow CI runner of run 39144011344.
        s.execute(select(func.pg_sleep(1.1)))
        renewed, _ = renewal(s, data, sub)
        term = s.get(SubscriptionTerm, sub.confirmed_term_id)
        assert term.resulting_bytes == 4_000_000_000 + TRAFFIC
        assert s.get(ServiceOrder, renewed).traffic_bytes == TRAFFIC
        start, end = far(s)
        before = profit_totals(s, start, end)
        # Editing today's catalog cost must not re-cost historical sales.
        publish_mapped_version(
            s,
            phase2_owner.principal,
            data.product_id,
            catalog.VersionInput(
                traffic_bytes=TRAFFIC,
                duration_days=30,
                selling_price_rials=PRICE,
                cost_per_gb_rials=99_999,
            ),
        )
        after = profit_totals(s, start, end)
    assert before.cogs_rial == 2 * cogs  # purchase + renewal; carried 4 GB never re-costed
    assert after == before


def test_refund_recognized_in_decision_period_once_despite_payout(
    engine, setup, data, phase2_owner
):
    cogs = order_cogs(TRAFFIC, COST, UNIT)
    oid = bank_order(engine, setup, data, phase2_owner)
    with Session(engine) as s, s.begin():
        sub = deliver(s, phase2_owner, data, oid)  # entitlement applied: cost really incurred
        observe(s, sub, used=0)
        refund_policy(s, phase2_owner)
        rid = refunds.request_refund(s, data.actor, oid, key="r", card=CARD)
        refunds.review_refund(s, phase2_owner.principal, rid, key="approve", approve=True)
    with Session(engine) as s:
        settled_at = s.scalar(select(OrderSettlement.created_at))
        decided_at = s.get(RefundCase, rid).decided_at
        start, end = far(s)
        sale_period = profit_totals(s, start, decided_at)
        refund_period = profit_totals(s, decided_at, end)
        pending = profit_totals(s, start, end)
    assert settled_at < decided_at
    assert (sale_period.recognized_revenue_rial, sale_period.refunds_rial) == (PRICE, 0)
    assert (refund_period.recognized_revenue_rial, refund_period.refunds_rial) == (0, PRICE)
    assert refund_period.cogs_reversed_rial == 0 and pending.net_cogs_rial == cogs
    with Session(engine) as s, s.begin():
        refunds.mark_payout_paid(s, phase2_owner.principal, rid, key="paid", reference="ref-1")
        refunds.mark_payout_paid(s, phase2_owner.principal, rid, key="retry")
        assert s.get(RefundCase, rid).state == "COMPLETED"
    with Session(engine) as s:
        assert profit_totals(s, start, end) == pending  # payout never deducts again


def test_tehran_day_boundary_and_profit_permissions(engine, phase2_browser):
    with Session(engine) as s:
        day = cast(
            func.timezone("Asia/Tehran", literal(datetime(2026, 10, 10, 20, 45, tzinfo=UTC))), Date
        )
        assert s.scalar(select(day)) == date(2026, 10, 11)  # 00:15 Tehran belongs to the next day
    issued, _ = make_admin(engine, [(P.ORDERS_READ, "global"), (P.REFUNDS_READ, "global")])
    with phase2_browser as client:
        as_admin(client, issued)
        assert client.get("/admin/reports/profit").status_code == 403
        assert (
            client.post(
                "/admin/reports/profit/export", json={"format": "csv"}, headers=key()
            ).status_code
            == 403
        )
    assert business_reports.REPORTS["profit"].permissions == (P.BUSINESS_DASHBOARD_READ,)
