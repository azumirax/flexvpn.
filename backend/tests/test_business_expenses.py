# ruff: noqa: F811
"""Business expenses in the profit statement (spec §3, 2026-12-01): exact daily share of a
monthly cost per Jalali month, history kept when an amount changes, traffic included in a fixed
cost never counted again per GB, unknown costs mark profit uncertain, top-up bonus is an expense."""

from datetime import date, timedelta
from uuid import uuid4

import jdatetime
import pytest
from catalog_fixtures import publish_version as publish_mapped_version
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_admin_core import as_admin, key, make_admin
from test_orders_wallet import data  # noqa: F401
from test_payments import setup, submit  # noqa: F401
from test_phase6_wallet import BONUS, TOPUP, configure_wallet, review_for, topup_attempt
from test_refunds import wallet_order

from flexvpn import catalog, refunds
from flexvpn.access import PermissionCode as P
from flexvpn.business_reports import (
    expense_days,
    jalali_month_start,
    local_date,
    local_start,
    next_jalali_month,
    order_cogs,
    profit_totals,
)
from flexvpn.models import AdminAuditLog, BusinessExpense, OrderProviderSelection
from flexvpn.payment_review import DecisionInput, decide_review
from flexvpn.traffic_units import GIB

PANEL_MONTH = 400_000_000  # 40 million toman
TRAFFIC = 10_000_000_001
PRICE = 500_001
COST = 15_000


def _month(year: int, month: int) -> tuple[date, date]:
    start = jdatetime.date(year, month, 1).togregorian()
    return start, next_jalali_month(start) - timedelta(days=1)


def _total(kind, amount, starts_on, ends_on, first, last):
    return sum(value for _, value in expense_days(kind, amount, starts_on, ends_on, first, last))


def test_monthly_share_follows_actual_jalali_days_and_never_drifts():
    lengths = set()
    for month in range(1, 13):
        first, last = _month(1404, month)
        days = list(expense_days("monthly", PANEL_MONTH, first, None, first, last))
        lengths.add(len(days))
        assert sum(value for _, value in days) == PANEL_MONTH  # a whole month is exact
        assert max(v for _, v in days) - min(v for _, v in days) <= 1
        # Any split of the month (e.g. a period boundary) adds up to the same amount.
        middle = first + timedelta(days=11)
        assert (
            _total("monthly", PANEL_MONTH, first, None, first, middle)
            + _total("monthly", PANEL_MONTH, first, None, middle + timedelta(days=1), last)
            == PANEL_MONTH
        )
    assert lengths == {29, 30, 31}
    # Started on day 11 of a 30-day month and ended on day 20: exactly 10/30 of the month.
    first, _ = _month(1404, 7)
    assert _total(
        "monthly",
        300,
        first + timedelta(days=10),
        first + timedelta(days=19),
        first,
        first + timedelta(days=40),
    ) == (100)
    one_time = list(expense_days("one_time", 7, first, None, first, first))
    assert one_time == [(first, 7)] and not list(
        expense_days("one_time", 7, first, None, first + timedelta(days=1), first + timedelta(2))
    )
    assert {value for _, value in expense_days("monthly", None, first, None, first, first)} == {
        None
    }


def _expense(client, **body):
    response = client.post("/admin/business/expenses", json=body, headers=key())
    assert response.status_code == 200, response.text
    return response.json()["id"]


@pytest.mark.integration
def test_expense_entry_permissions_history_and_reports(engine, phase2_owner, phase2_browser):
    with Session(engine) as s:
        today = local_date(s.scalar(select(func.now())))
    month_start = jalali_month_start(today)
    previous = jalali_month_start(month_start - timedelta(days=1))
    viewer, _ = make_admin(engine, [(P.BUSINESS_DASHBOARD_READ, "global")])
    with phase2_browser as client:
        expense_id = _expense(
            client,
            title="پنل آلمان",
            kind="monthly",
            amount_rial=PANEL_MONTH,
            starts_on=previous.isoformat(),
            includes_traffic=True,
        )
        _expense(client, title="IP اضافه", kind="one_time", amount_rial=50_000, server_name="DE-1")
        invalid = [
            {"title": "x", "kind": "one_time", "amount_rial": 10, "ends_on": today.isoformat()},
            {"title": "x", "kind": "monthly", "server_name": "a", "product_id": str(uuid4())},
            {"title": "x", "kind": "monthly", "server_name": "a", "includes_traffic": True},
            {"title": " ", "kind": "monthly"},
            {"title": "x", "kind": "monthly", "amount_rial": 0},
        ]
        for body in invalid:
            response = client.post("/admin/business/expenses", json=body, headers=key())
            assert response.status_code == 422, body
        with Session(engine) as s:
            before = profit_totals(s, local_start(previous), local_start(month_start))
        assert before.fixed_expense_rial == PANEL_MONTH and before.total_cost_rial == PANEL_MONTH
        assert before.net_profit_rial == -PANEL_MONTH and before.certain
        # A price change from today keeps earlier days: the old row ends yesterday.
        change = {
            "title": "پنل آلمان",
            "kind": "monthly",
            "amount_rial": 500_000_000,
            "starts_on": previous.isoformat(),
            "includes_traffic": True,
            "effective_from": today.isoformat(),
        }
        headers = key()
        first = client.post(f"/admin/business/expenses/{expense_id}", json=change, headers=headers)
        replay = client.post(f"/admin/business/expenses/{expense_id}", json=change, headers=headers)
        assert first.status_code == replay.status_code == 200
        assert first.json() == replay.json() and first.json()["id"] != expense_id
        listing = client.get("/admin/business/expenses").json()
        assert listing["can_manage"] and listing["today"] == today.isoformat()
        rows = {row["id"]: row for row in listing["items"]}
        assert rows[expense_id]["ends_on"] == (today - timedelta(days=1)).isoformat()
        assert rows[first.json()["id"]]["starts_on"] == today.isoformat()
        assert rows[first.json()["id"]]["amount_rial"] == 500_000_000
        with Session(engine) as s:
            assert profit_totals(s, local_start(previous), local_start(month_start)) == before
        # A title or note change is made in place; no new row.
        rename = {**change, "title": "پنل آلمان (هتزنر)", "note": "قرارداد سالانه"}
        rename["starts_on"] = today.isoformat()
        renamed = client.post(
            f"/admin/business/expenses/{first.json()['id']}", json=rename, headers=key()
        )
        assert renamed.json() == first.json()
        assert len(client.get("/admin/business/expenses").json()["items"]) == 3
        # The downloadable profit report and the monthly series use the same figures.
        report = client.get(
            "/admin/reports/profit",
            params={
                "date_from": previous.isoformat(),
                "date_to": (month_start - timedelta(days=1)).isoformat(),
                "page_size": 100,
            },
        ).json()["items"]
        assert sum(row["fixed_expense_rial"] for row in report) == PANEL_MONTH
        assert all(row["certain"] for row in report)
        series = client.get(
            "/admin/business/sales-series", params={"granularity": "month", "length": 2}
        ).json()["points"]
        assert series[0]["total_cost_rial"] == PANEL_MONTH
        assert series[0]["net_profit_rial"] == -PANEL_MONTH and series[0]["certain"]
        listed = client.get("/admin/reports/expenses", params={"kind": "one_time"}).json()
        assert [row["target"] for row in listed["items"]] == ["DE-1"]
        assert client.post(f"/admin/business/expenses/{expense_id}/remove", headers=key())
        assert len(client.get("/admin/business/expenses").json()["items"]) == 2
        # Reading needs business_dashboard.read; recording also needs pricing.manage.
        as_admin(client, viewer)
        view = client.get("/admin/business/expenses").json()
        assert view["can_manage"] is False and len(view["items"]) == 2
        denied = {"title": "x", "kind": "monthly"}
        assert client.post("/admin/business/expenses", json=denied, headers=key()).status_code == (
            403
        )
        assert (
            client.post(f"/admin/business/expenses/{expense_id}/remove", headers=key()).status_code
            == 403
        )
    with Session(engine) as s:
        actions = set(
            s.scalars(select(AdminAuditLog.action).where(AdminAuditLog.target_type == "expense"))
        )
    assert actions == {"expense.saved", "expense.deleted"}


@pytest.mark.integration
def test_traffic_in_fixed_cost_is_not_counted_again_and_unknowns_are_uncertain(
    engine, data, phase2_owner
):
    cogs = order_cogs(TRAFFIC, COST, GIB)
    with Session(engine) as s, s.begin():
        sold = wallet_order(s, data)
        today = local_date(s.scalar(select(func.now())))
        panel = s.get(OrderProviderSelection, sold).provider_connection_id
        start, end = local_start(today), local_start(today + timedelta(days=1))
        assert profit_totals(s, start, end).cogs_rial == cogs
        # The panel's fixed cost includes its traffic; its amount is not known yet.
        expense = BusinessExpense(
            title="پنل",
            kind="monthly",
            amount_rial=None,
            starts_on=today,
            provider_connection_id=panel,
            includes_traffic=True,
            created_by_admin_id=phase2_owner.principal.admin_id,
        )
        s.add(expense)
        s.flush()
        unknown = profit_totals(s, start, end)
        assert (unknown.cogs_rial, unknown.cogs_covered_rial) == (0, cogs)
        assert unknown.unknown_expense_count == 1 and not unknown.certain
        assert unknown.net_profit_rial == PRICE  # nothing invented for the unknown amount
        # A refund of the never-delivered covered sale reverses no per-GB cost (none counted).
        refunds.request_refund(
            s, phase2_owner.principal, sold, key="refund", category="SERVICE_NOT_DELIVERED"
        )
        refunded = profit_totals(s, start, end)
        assert refunded.cogs_reversed_rial == 0 and refunded.net_profit_rial == 0
        expense.amount_rial = PANEL_MONTH
        s.flush()
        share = sum(v for _, v in expense_days("monthly", PANEL_MONTH, today, None, today, today))
        known = profit_totals(s, start, end)
        assert known.certain and known.fixed_expense_rial == share
        assert known.net_profit_rial == -share
        # A plan without any per-GB cost is uncertain unless a fixed cost covers its traffic.
        publish_mapped_version(
            s,
            phase2_owner.principal,
            data.product_id,
            catalog.VersionInput(
                traffic_bytes=TRAFFIC,
                duration_days=30,
                selling_price_rials=PRICE,
                cost_per_gb_rials=0,
            ),
        )
        wallet_order(s, data)
        assert profit_totals(s, start, end).uncosted_order_count == 0
        s.delete(expense)
        s.flush()
        uncovered = profit_totals(s, start, end)
    assert uncovered.uncosted_order_count == 1 and not uncovered.certain
    assert (uncovered.cogs_rial, uncovered.cogs_reversed_rial) == (cogs, cogs)


@pytest.mark.integration
def test_topup_bonus_is_a_credit_expense_and_topup_is_not_a_sale(engine, setup, data, phase2_owner):
    configure_wallet(engine, phase2_owner, **TOPUP, **BONUS)
    topup, view = topup_attempt(engine, data.actor, 200_000 * 10)
    submit(engine, setup, data, view)
    review = review_for(engine, view)
    with Session(engine) as s, s.begin():
        decide_review(
            s,
            phase2_owner.principal,
            review,
            DecisionInput(action="ACCEPT", note="ok", actual_amount_rial=view.expected_amount_rial),
            key="accept",
        )
    with Session(engine) as s:
        today = local_date(s.scalar(select(func.now())))
        profit = profit_totals(s, local_start(today), local_start(today + timedelta(days=1)))
    assert topup.bonus_rial == 100_000
    assert profit.recognized_revenue_rial == 0  # a wallet top-up is never a sale
    assert profit.credit_expense_rial == 100_000 and profit.net_profit_rial == -100_000
