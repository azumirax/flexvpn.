# ruff: noqa: F811
"""Phase 5-B3 business dashboard, report registry and CSV/XLSX export."""

import csv
import io
import zipfile
from datetime import UTC, date, datetime
from xml.etree import ElementTree

import pytest
from paid_fixtures import availability
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_admin_core import as_admin, key, make_admin
from test_orders_wallet import credit, data, make_order  # noqa: F401
from test_refunds import wallet_order

from flexvpn import business_reports, orders, promotions, refunds
from flexvpn.access import PermissionCode as P
from flexvpn.business_reports import Column, jalali_month_start, local_start, next_jalali_month
from flexvpn.models import AdminAuditLog, ReportExport
from flexvpn.payment_settlement import settle_wallet_order
from flexvpn.report_export import csv_stream, guard_text, write_xlsx

pytestmark = pytest.mark.integration
PRICE = 500_001
DISCOUNT = 100_001


@pytest.fixture
def sales(engine, data, phase2_owner):
    """Two settled wallet sales (one mixed cash/promo, one discounted) and one refund."""
    with Session(engine) as s, s.begin():
        first = wallet_order(s, data, cash=PRICE - 100_000, promo=100_000)
    with Session(engine) as s, s.begin():
        promotions.save_discount(
            s,
            phase2_owner.principal,
            key="discount",
            data=promotions.DiscountInput(code="B3", kind="fixed", value=DISCOUNT),
        )
        credit(s, data, cash=PRICE - DISCOUNT)
        order = make_order(s, data)
        promotions.apply_discount(s, data.actor, order.id, key="apply", code="B3")
        orders.reserve_funding(
            s, data.actor, order.id, key="fund", mode="cash", verification=availability(s, order.id)
        )
        settle_wallet_order(
            s, data.actor, order.id, key="settle", verification=availability(s, order.id)
        )
        # A wallet-only delivery-failure refund completes automatically.
        refunds.request_refund(
            s, phase2_owner.principal, order.id, key="refund", category="SERVICE_NOT_DELIVERED"
        )
    return first, order.id


def test_tehran_and_jalali_boundaries():
    assert local_start(date(2026, 10, 11)) == datetime(2026, 10, 10, 20, 30, tzinfo=UTC)
    # Historical Iranian DST (+04:30) is resolved by zoneinfo, not by a fixed offset.
    assert local_start(date(2021, 6, 1)) == datetime(2021, 5, 31, 19, 30, tzinfo=UTC)
    assert jalali_month_start(date(2026, 10, 11)) == date(2026, 9, 23)  # 1405/07/01
    assert next_jalali_month(date(2026, 10, 11)) == date(2026, 10, 23)  # 1405/08/01
    assert next_jalali_month(date(2027, 3, 1)) == date(2027, 3, 21)  # Esfand -> Farvardin


def test_dashboard_kpis_use_settled_snapshots_and_refunds(engine, sales, phase2_browser, data):
    with phase2_browser as client:
        response = client.get("/admin/business/dashboard")
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        body = response.json()
    today = body["today"]["sales"]
    assert today["count"] == 2 and today["purchases"] == 2 and today["gifts"] == 0
    assert today["gross_list_rial"] == 2 * PRICE
    assert today["discount_rial"] == DISCOUNT
    assert today["net_service_rial"] == 2 * PRICE - DISCOUNT
    assert today["promotional_rial"] == 100_000
    assert today["wallet_cash_rial"] == 2 * PRICE - DISCOUNT - 100_000
    assert today["bank_rial"] == 0 and today["uplift_rial"] == 0
    assert today["unattributed_rial"] == 0
    assert body["month"]["sales"]["count"] == 2
    refunded = body["today"]["refunds"]
    assert refunded["count"] == 1 and refunded["cash_rial"] == PRICE - DISCOUNT
    assert body["customers"]["buyers"] == 1 and body["customers"]["registered"] >= 2
    # Owner-approved profit: the refunded discounted order was never delivered, so its COGS is
    # reversed; the synthetic promotional funding is not a ledger grant expense.
    # Fixture versions are published by today's catalog: cost per GiB (P5-U01).
    cogs = business_reports.order_cogs(10_000_000_001, 15_000, 1_073_741_824)
    profit = body["today"]["profit"]
    assert body["profit"]["available"] is True and body["profit"]["vat_applied"] is False
    assert profit["net_revenue_rial"] == PRICE
    assert profit["net_cogs_rial"] == cogs
    assert profit["net_profit_rial"] == PRICE - cogs


def test_top_customers_subtract_refunds_and_series(engine, sales, phase2_browser):
    with phase2_browser as client:
        top = client.get("/admin/business/top-customers").json()
        series = client.get(
            "/admin/business/sales-series", params={"granularity": "day", "length": 7}
        ).json()
        months = client.get(
            "/admin/business/sales-series", params={"granularity": "month", "length": 3}
        ).json()
    assert top["total"] == 1 and top["can_open_profile"] is True
    leader = top["items"][0]
    assert leader["telegram_id"] == 111 and leader["orders"] == 1
    assert leader["gross_service_rial"] == 2 * PRICE - DISCOUNT
    assert leader["net_spend_rial"] == PRICE
    assert len(series["points"]) == 7 and series["points"][-1]["count"] == 2
    assert sum(p["net_service_rial"] for p in series["points"]) == 2 * PRICE - DISCOUNT
    assert len(months["points"]) == 3 and months["points"][-1]["count"] == 2


def test_financial_aggregates_require_their_own_permission(engine, sales, phase2_browser):
    issued, _ = make_admin(
        engine,
        [(P.ORDERS_READ, "global"), (P.USERS_READ, "global"), (P.SUPPORT_TICKETS_READ, "global")],
    )
    with phase2_browser as client:
        as_admin(client, issued)
        for path in (
            "/admin/business/dashboard",
            "/admin/business/top-customers",
            "/admin/business/sales-series",
            "/admin/reports/sales",
            "/admin/reports/customers",
        ):
            assert client.get(path).status_code == 403, path
        listed = {item["key"] for item in client.get("/admin/reports").json()}
        assert listed == {"tickets"}
        assert client.get("/admin/reports/tickets").status_code == 200
        export = client.post("/admin/reports/tickets/export", json={"format": "csv"}, headers=key())
        assert export.status_code == 403  # reports.export is a separate grant
        assert client.get("/admin/reports/unknown").status_code == 404


def test_report_rows_filters_and_exports(engine, sales, phase2_browser):
    with phase2_browser as client:
        page = client.get("/admin/reports/sales", params={"page_size": 1}).json()
        assert page["total"] == 2 and len(page["items"]) == 1
        assert page["items"][0]["refund_state"] == "COMPLETED"  # newest first
        assert client.get("/admin/reports/sales", params={"kind": "renewal"}).json()["total"] == 0
        bogus = client.get("/admin/reports/sales", params={"kind": "bogus"})
        assert bogus.status_code == 422
        future = {"date_from": "2100-01-01"}
        assert client.get("/admin/reports/sales", params=future).json()["total"] == 0

        response = client.post("/admin/reports/sales/export", json={"format": "csv"})
        assert response.status_code == 403  # CSRF headers required for an export
        response = client.post("/admin/reports/sales/export", json={"format": "csv"}, headers=key())
        assert response.status_code == 200, response.text
        assert response.headers["content-type"].startswith("text/csv")
        assert response.headers["cache-control"] == "no-store"
        assert "attachment;" in response.headers["content-disposition"]
        assert response.content.startswith("﻿".encode())
        rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
        assert len(rows) == 3 and rows[0][0] == "زمان ثبت نهایی فروش"
        assert sorted(int(row[10]) for row in rows[1:]) == [PRICE - DISCOUNT, PRICE]

        xlsx = client.post(
            "/admin/reports/sales/export",
            json={"format": "xlsx", "kind": "purchase"},
            headers=key(),
        )
        assert xlsx.status_code == 200
        assert xlsx.headers["content-type"].startswith("application/vnd.openxmlformats")
    with zipfile.ZipFile(io.BytesIO(xlsx.content)) as archive:
        assert archive.testzip() is None
        sheet = ElementTree.fromstring(archive.read("xl/worksheets/sheet1.xml"))
        ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        assert sheet.find("s:sheetViews/s:sheetView", ns).get("rightToLeft") == "1"
        assert len(sheet.findall("s:sheetData/s:row", ns)) == 3
        ElementTree.fromstring(archive.read("[Content_Types].xml"))
    with Session(engine) as s:
        exports = s.scalars(select(ReportExport).order_by(ReportExport.created_at)).all()
        assert [(e.report, e.format, e.row_count) for e in exports] == [
            ("sales", "csv", 2),
            ("sales", "xlsx", 2),
        ]
        assert exports[1].filters["kind"] == "purchase"
        audited = s.scalar(select(func.count()).where(AdminAuditLog.action == "report.exported"))
        assert audited == 2


def test_export_row_limit_is_explicit(engine, sales, phase2_owner, monkeypatch):
    from fastapi.testclient import TestClient

    from flexvpn.admin_auth import ADMIN_COOKIE
    from flexvpn.api import create_app

    monkeypatch.setenv("FLEXVPN_ADMIN_SESSION_ORIGINS", '["https://admin.example.test"]')
    monkeypatch.setenv("FLEXVPN_REPORT_EXPORT_MAX_ROWS", "1")
    with TestClient(create_app(), base_url="https://api.example.test") as client:
        client.cookies.set(ADMIN_COOKIE, phase2_owner.credential.get_secret_value())
        response = client.post("/admin/reports/sales/export", json={"format": "csv"}, headers=key())
        assert response.status_code == 409 and response.json()["detail"] == "export_too_large"
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(ReportExport)) == 0


def test_formula_injection_and_exact_large_money():
    assert guard_text("=HYPERLINK(1)") == "'=HYPERLINK(1)"
    assert guard_text("@SUM") == "'@SUM" and guard_text("-1+2") == "'-1+2"
    assert guard_text("علی") == "علی"
    columns = (Column("name", "نام", "text"), Column("amount", "مبلغ (ریال)", "money"))
    rows = [("=cmd|' /C calc'!A0", 2**60), ("+x", 12)]
    text = b"".join(csv_stream(columns, rows)).decode("utf-8-sig")
    assert "'=cmd" in text and "'+x" in text and str(2**60) in text
    buffer = io.BytesIO()
    write_xlsx(buffer, "گزارش", columns, rows)
    with zipfile.ZipFile(buffer) as archive:
        sheet = archive.read("xl/worksheets/sheet1.xml").decode()
    # Beyond Excel's exact integer range the value is kept as text, never rounded.
    assert f">{2**60}<" in sheet and 't="inlineStr"' in sheet and "<f>" not in sheet


def test_report_registry_columns_match_queries(engine, sales):
    with Session(engine) as s:
        for spec in business_reports.REPORTS.values():
            filters = business_reports.ReportFilters()
            for row in business_reports.page_rows(s, spec, filters, page=1, page_size=5):
                assert list(row) == [column.key for column in spec.columns]
            assert business_reports.count_rows(s, spec, filters) >= 0
