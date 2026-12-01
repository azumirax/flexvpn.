# ruff: noqa: F811
"""Monthly business expenses in the profit statement (spec §3.1, 2026-12-01): one owner-entered
record per Jalali month, not-entered never taken as zero, earlier months unchanged, the per-GB
cost choice never counts a service cost twice, top-up bonus is an expense, top-up is no sale."""

from datetime import date, timedelta
from types import SimpleNamespace

import jdatetime
import pytest
from catalog_fixtures import publish_version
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
    EXPENSE_FIELDS,
    Costs,
    day_share,
    jalali_month_start,
    load_costs,
    local_date,
    local_start,
    next_jalali_month,
    order_cogs,
    profit_totals,
)
from flexvpn.models import AdminAuditLog, MonthlyExpense
from flexvpn.payment_review import DecisionInput, decide_review
from flexvpn.traffic_units import GIB

PANELS = 400_000_000  # 40 million toman
TRAFFIC = 10_000_000_001
COST = 15_000


def test_day_share_follows_actual_jalali_days_and_adds_up():
    lengths = set()
    for month in range(1, 13):
        first = jdatetime.date(1404, month, 1).togregorian()
        days = (next_jalali_month(first) - first).days
        lengths.add(days)
        shares = [day_share(PANELS, first, first + timedelta(days=i)) for i in range(days)]
        assert sum(shares) == PANELS and max(shares) - min(shares) <= 1
    assert lengths == {29, 30, 31}


def test_expense_rows_stay_within_recorded_months_and_today():
    month = jdatetime.date(1405, 8, 1).togregorian()
    today = month + timedelta(days=3)
    record = SimpleNamespace(
        panels_rial=PANELS, servers_rial=0, traffic_rial=0, ip_rial=0, other_rial=0
    )
    costs = Costs(today=today, months={month: record})
    # An unusual range (year 1 to far future) yields only the four recorded days.
    rows = costs.rows(date.min, date.max, whole_months=False)
    assert {local_date(at) for at, _, _ in rows} == {month + timedelta(days=i) for i in range(4)}
    assert Costs(today=today, months={}).rows(date.min, date.max, whole_months=False) == []
    assert costs.missing(date.min, today) == list(EXPENSE_FIELDS)
    assert costs.missing(month, today) == []


def _today(engine):
    with Session(engine) as s:
        return local_date(s.scalar(select(func.now())))


def _month(engine, owner, month, **values):
    with Session(engine) as s, s.begin():
        s.add(MonthlyExpense(month=month, updated_by_admin_id=owner.principal.admin_id, **values))


@pytest.mark.integration
def test_owner_records_current_month_and_profit_uses_it(engine, phase2_owner, phase2_browser):
    today = _today(engine)
    month = jalali_month_start(today)
    previous = jalali_month_start(month - timedelta(days=1))
    _month(engine, phase2_owner, previous, panels_rial=300_000_000, servers_rial=50_000_000)
    viewer, _ = make_admin(engine, [(P.BUSINESS_DASHBOARD_READ, "global")])
    manager, _ = make_admin(
        engine, [(P.BUSINESS_DASHBOARD_READ, "global"), (P.PRICING_MANAGE, "global")]
    )
    body = {"panels_rial": PANELS, "servers_rial": 0, "per_gb_cost": True, "month": str(month)}
    with phase2_browser as client:
        empty = client.get("/admin/business/expenses").json()
        assert empty["can_edit"] and empty["current"]["month"] == month.isoformat()
        # A new month starts empty: nothing entered, not zero.
        assert empty["current"]["total_rial"] == 0 and len(empty["current"]["missing"]) == 5
        saved = client.post("/admin/business/expenses", json=body, headers=key())
        assert saved.status_code == 200, saved.text
        current = saved.json()["current"]
        assert current["total_rial"] == PANELS and current["servers_rial"] == 0
        assert current["missing"] == ["traffic_rial", "ip_rial", "other_rial"]
        # The same request again changes nothing; a later change replaces the month's values.
        assert client.post("/admin/business/expenses", json=body, headers=key()).json() == (
            saved.json()
        )
        # A form left open from the previous month never writes the new month.
        stale = client.post(
            "/admin/business/expenses", json={**body, "month": str(previous)}, headers=key()
        )
        assert stale.status_code == 409 and stale.json()["detail"] == "expense_month_changed"
        bad = {**body, "ip_rial": -1}
        assert client.post("/admin/business/expenses", json=bad, headers=key()).status_code == 422
        history = saved.json()["history"]
        assert [row["month"] for row in history] == [previous.isoformat()]
        assert history[0]["total_rial"] == 350_000_000  # earlier month kept as saved
        # Both periods use the same parts as the reports.
        series = client.get(
            "/admin/business/sales-series", params={"granularity": "month", "length": 2}
        ).json()["points"]
        assert [p["expenses_rial"] for p in series] == [350_000_000, PANELS]
        assert [p["net_profit_rial"] for p in series] == [-350_000_000, -PANELS]
        report = client.get(
            "/admin/reports/profit",
            params={"date_from": month.isoformat(), "date_to": today.isoformat(), "page_size": 100},
        ).json()["items"]
        shares = sum(
            day_share(PANELS, month, month + timedelta(days=i))
            for i in range((today - month).days + 1)
        )
        assert sum(row["expenses_rial"] for row in report) == shares
        assert not any(row["expenses_complete"] for row in report)
        listed = client.get("/admin/reports/expenses").json()["items"]
        assert [row["total_rial"] for row in listed] == [PANELS, 350_000_000]
        # Reading needs business_dashboard.read; only the owner records expenses.
        for admin in (viewer, manager):
            as_admin(client, admin)
            assert client.get("/admin/business/expenses").json()["can_edit"] is False
            denied = client.post("/admin/business/expenses", json=body, headers=key())
            assert denied.status_code == 403
    with Session(engine) as s:
        costs = load_costs(s)
        whole = profit_totals(
            s, local_start(month), local_start(today + timedelta(days=1)), whole_months=True
        )
        day = profit_totals(s, local_start(today), local_start(today + timedelta(days=1)))
        audits = s.scalar(select(func.count()).where(AdminAuditLog.action == "expense.saved"))
    assert whole.expenses_rial == PANELS and not whole.expenses_approximate
    assert whole.missing_expenses == ["traffic_rial", "ip_rial", "other_rial"]
    assert day.expenses_rial == day_share(PANELS, month, today) and day.expenses_approximate
    assert costs.month(previous) == (350_000_000, ["traffic_rial", "ip_rial", "other_rial"])
    assert audits == 2


@pytest.mark.integration
def test_per_gb_choice_never_counts_service_cost_twice(engine, data, phase2_owner):
    cogs = order_cogs(TRAFFIC, COST, GIB)
    today = _today(engine)
    month = jalali_month_start(today)
    start, end = local_start(month), local_start(today + timedelta(days=1))
    with Session(engine) as s, s.begin():
        sold = wallet_order(s, data)
        assert profit_totals(s, start, end, whole_months=True).cogs_rial == cogs
    # Last month's totals already included the service cost; this month has no record yet and
    # keeps that choice.
    _month(engine, phase2_owner, jalali_month_start(month - timedelta(days=1)), per_gb_cost=False)
    with Session(engine) as s, s.begin():
        inherited = profit_totals(s, start, end, whole_months=True)
        assert inherited.cogs_rial == 0 and inherited.net_profit_rial == inherited.net_revenue_rial
        refunds.request_refund(
            s, phase2_owner.principal, sold, key="refund", category="SERVICE_NOT_DELIVERED"
        )
        refunded = profit_totals(s, start, end, whole_months=True)
        assert refunded.cogs_reversed_rial == 0 and refunded.net_profit_rial == 0
    # Choosing the per-GB cost for this month brings it back for this month only.
    _month(engine, phase2_owner, month, per_gb_cost=True, panels_rial=10)
    with Session(engine) as s:
        chosen = profit_totals(s, start, end, whole_months=True)
    assert (chosen.cogs_rial, chosen.cogs_reversed_rial) == (cogs, cogs)
    assert chosen.expenses_rial == 10 and chosen.net_profit_rial == -10
    assert chosen.zero_cost_orders == 0
    # A sale without a per-GB cost is flagged while the per-GB cost is deducted, not otherwise.
    with Session(engine) as s, s.begin():
        publish_version(
            s,
            phase2_owner.principal,
            data.product_id,
            catalog.VersionInput(
                traffic_bytes=TRAFFIC,
                duration_days=30,
                selling_price_rials=500_001,
                cost_per_gb_rials=0,
            ),
        )
        wallet_order(s, data)
        assert profit_totals(s, start, end, whole_months=True).zero_cost_orders == 1
        s.get(
            MonthlyExpense, s.scalar(select(MonthlyExpense.id).where(MonthlyExpense.month == month))
        ).per_gb_cost = False
        s.flush()
        assert profit_totals(s, start, end, whole_months=True).zero_cost_orders == 0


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
    today = _today(engine)
    with Session(engine) as s:
        profit = profit_totals(s, local_start(today), local_start(today + timedelta(days=1)))
    assert topup.bonus_rial == 100_000
    assert profit.recognized_revenue_rial == 0  # a wallet top-up is never a sale
    assert profit.credit_expense_rial == 100_000 and profit.net_profit_rial == -100_000
