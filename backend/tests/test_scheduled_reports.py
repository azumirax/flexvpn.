# ruff: noqa: F811
"""Automatic Telegram business reports (spec §3.2): Tehran period boundaries, one event per
period, no old backlog, owner-chosen recipients rechecked at send, figures from the shared
profit statement with incomplete costs never compared."""

import threading
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import jdatetime
import pytest
from catalog_fixtures import publish_version
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_admin_core import as_admin, key, make_admin
from test_business_expenses import PANELS, TRAFFIC, _month, _today
from test_orders_wallet import data  # noqa: F401
from test_refunds import wallet_order

from flexvpn import catalog
from flexvpn.access import PermissionCode as P
from flexvpn.business_reports import (
    day_share,
    jalali_month_start,
    load_costs,
    local_start,
    next_jalali_month,
    profit_totals,
)
from flexvpn.models import Admin, AdminAuditLog, OutboxEvent
from flexvpn.notifications import content, recipients
from flexvpn.outbox import Claim
from flexvpn.scheduled_reports import (
    _change,
    _toman,
    due_period,
    enqueue_due,
    fa,
    last_period,
    problems_text,
    render,
)

SATURDAY = date(2026, 11, 28)  # 1405/09/07, a Saturday


def test_periods_are_whole_tehran_days_weeks_from_saturday_and_jalali_months():
    assert SATURDAY.weekday() == 5
    monday = SATURDAY + timedelta(days=2)
    assert last_period("daily", monday) == (monday - timedelta(days=1), monday)
    # Saturday 00:00 closes the week Saturday to Friday; any later day keeps the same week.
    assert last_period("weekly", SATURDAY) == (SATURDAY - timedelta(days=7), SATURDAY)
    assert last_period("weekly", SATURDAY + timedelta(days=6)) == (
        SATURDAY - timedelta(days=7),
        SATURDAY,
    )
    first_azar = jdatetime.date(1405, 9, 1).togregorian()
    first_aban = jdatetime.date(1405, 8, 1).togregorian()
    assert last_period("monthly", first_azar) == (first_aban, first_azar)
    assert last_period("monthly", first_azar + timedelta(days=10)) == (first_aban, first_azar)
    # Esfand 1404 (29 days) and the leap Esfand 1403 (30): the actual Jalali month length.
    nowruz = jdatetime.date(1405, 1, 1).togregorian()
    esfand, end = last_period("monthly", nowruz)
    assert (end - esfand).days == 29
    leap, end = last_period("monthly", jdatetime.date(1404, 1, 1).togregorian())
    assert (end - leap).days == 30


def test_midnight_is_asia_tehran_and_old_periods_are_never_sent():
    midnight = local_start(SATURDAY)
    assert midnight == datetime(2026, 11, 27, 20, 30, tzinfo=UTC)
    before = midnight - timedelta(seconds=1)
    assert due_period("daily", before) == (
        SATURDAY - timedelta(days=2),
        SATURDAY - timedelta(days=1),
    )
    assert due_period("daily", midnight) == (SATURDAY - timedelta(days=1), SATURDAY)
    assert due_period("weekly", midnight) == (SATURDAY - timedelta(days=7), SATURDAY)
    # After a long outage the weekly report of the previous week is skipped, not sent late.
    assert due_period("weekly", midnight + timedelta(days=2)) is not None
    assert due_period("weekly", midnight + timedelta(days=2, seconds=1)) is None
    first_azar = jdatetime.date(1405, 9, 1).togregorian()
    assert due_period("monthly", local_start(first_azar) + timedelta(days=4)) is None


def test_persian_numbers_and_notable_changes_only():
    assert fa(1_250_000) == "۱٬۲۵۰٬۰۰۰" and fa(0) == "۰"
    assert _toman(1_500_003) == "۱۵۰٬۰۰۰ تومان" and _toman(1_500_005) == "۱۵۰٬۰۰۱ تومان"
    assert _change(150, 100, "روز قبل") == " — ۵۰٪ بیشتر از روز قبل"
    assert _change(0, 100, "روز قبل") == " — ۱۰۰٪ کمتر از روز قبل"
    # No percentage against zero or a loss, for a loss, or for a small change.
    assert _change(5, 0, "روز قبل") == _change(-5, 50, "روز قبل") == ""
    assert _change(-5, -50, "روز قبل") == _change(105, 100, "روز قبل") == ""
    assert problems_text({"refunds_pending_review": 0, "fulfillment_problem": 0}) is None
    capped = problems_text({"refunds_pending_review": 1000, "fulfillment_problem": 2})
    assert capped == (
        "🔴 <b>نیازمند رسیدگی</b>: بازپرداخت منتظر بررسی: ۱٬۰۰۰ مورد یا بیشتر، "
        "سفارش پرداخت‌شدهٔ تحویل‌نشده: ۲ مورد"
    )


@pytest.mark.integration
def test_week_between_two_months_uses_each_months_share(engine, phase2_owner):
    today = _today(engine)
    month = jalali_month_start(today)
    previous = jalali_month_start(month - timedelta(days=1))
    _month(engine, phase2_owner, previous, panels_rial=PANELS)
    _month(engine, phase2_owner, month, panels_rial=3 * PANELS, per_gb_cost=False)
    first = month - timedelta(days=3)
    end = month + timedelta(days=1)  # three days of the previous month, one of this one
    with Session(engine) as s:
        week = profit_totals(s, local_start(first), local_start(end))
    shares = sum(day_share(PANELS, previous, first + timedelta(days=i)) for i in range(3))
    assert week.expenses_rial == shares + day_share(3 * PANELS, month, month)
    assert week.expenses_approximate
    assert next_jalali_month(previous) == month


@pytest.mark.integration
def test_report_text_uses_shared_figures_and_flags_incomplete_costs(engine, data, phase2_owner):
    today = _today(engine)
    with Session(engine) as s, s.begin():
        wallet_order(s, data)  # the fixture plan has a per-GB cost; then a zero-cost sale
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
    end = today + timedelta(days=1)
    with Session(engine) as s:
        costs = load_costs(s)
        text = render(s, costs, "daily", today, end)
        profit = profit_totals(s, local_start(today), local_start(end), costs=costs)
    assert profit.recognized_revenue_rial == 2 * 500_001 and profit.zero_cost_orders == 1
    # Persian digits only (no ASCII digit anywhere), bold key figures, zero parts left out.
    assert not any(char.isascii() and char.isdigit() for char in text)
    assert "🛒 فروش: <b>۲</b> خرید" in text and "تمدید" not in text
    assert "💰 درآمد پس از بازپرداخت: <b>۱۰۰٬۰۰۰ تومان</b>" in text
    assert "🧾 هزینه‌ها (با سهم تقریبی هزینه‌های ماه): <b>" in text  # the per-GB service cost
    assert "سود تقریبی: <b>" in text
    assert "⚠️ ۱ فروش هزینهٔ هر گیگ ندارد" in text
    # No expense entered this month: listed as missing (never zero) and profit not compared.
    assert "هزینه‌های واردنشده: پنل‌ها، سرورها، ترافیک اضافه، IP، سایر" in text
    assert "سود مقایسه نمی‌شود" in text and "٪" not in text
    assert "🏆 پرفروش‌ترین محصول: «" in text
    # The fixed-cost choice drops the per-GB line and the zero-cost warning.
    _month(
        engine,
        phase2_owner,
        jalali_month_start(today),
        per_gb_cost=False,
        panels_rial=0,
        servers_rial=0,
        traffic_rial=0,
        ip_rial=0,
        other_rial=0,
    )
    with Session(engine) as s:
        text = render(s, load_costs(s), "daily", today, end)
    assert "هزینهٔ هر گیگ" not in text and "واردنشده" not in text
    assert len(text) < 4096
    with Session(engine) as s:
        weekly = render(s, load_costs(s), "weekly", today - timedelta(days=6), end)
        monthly = render(s, load_costs(s), "monthly", jalali_month_start(today), end)
    # Distinct reports: the week and the month add their own points, never approximate months.
    assert "گزارش هفتگی" in weekly and "📶 حجم فروخته‌شده: " in weekly
    assert "📅 بهترین روز فروش" in weekly and "سود تقریبی" in weekly
    assert "گزارش ماهانه" in monthly and "🧮 میانگین هر فروش" in monthly
    assert "سود: <b>" in monthly and "تقریبی" not in monthly
    for text in (weekly, monthly):
        assert not any(char.isascii() and char.isdigit() for char in text)


def _setting(client, kind, enabled, admin_ids):
    body = {"kind": kind, "enabled": enabled, "admin_ids": [str(a) for a in admin_ids]}
    return client.post("/admin/business/report-settings", json=body, headers=key())


def _claim(event: OutboxEvent) -> Claim:
    return Claim(
        event.id,
        event.id,
        event.event_type,
        event.aggregate_type,
        event.aggregate_id,
        dict(event.payload),
        1,
    )


@pytest.mark.integration
def test_owner_chooses_recipients_once_per_period_and_send_rechecks(
    engine, phase2_owner, phase2_browser
):
    viewer, viewer_role = make_admin(engine, [(P.BUSINESS_DASHBOARD_READ, "global")])
    other, _ = make_admin(engine, [(P.BUSINESS_DASHBOARD_READ, "global")])
    outsider, _ = make_admin(engine, [(P.USERS_READ, "global")])
    owner_id = phase2_owner.principal.admin_id
    with phase2_browser as client:
        view = client.get("/admin/business/report-settings").json()
        assert [r["enabled"] for r in view["reports"]] == [False, False, False]
        listed = {row["admin_id"] for row in view["admins"]}
        assert str(viewer.principal.admin_id) in listed and str(owner_id) in listed
        assert str(outsider.principal.admin_id) not in listed
        # Only active admins with business read can be chosen.
        bad = _setting(client, "daily", True, [outsider.principal.admin_id])
        assert bad.status_code == 422 and bad.json()["detail"] == "report_recipient_not_allowed"
        chosen = [owner_id, viewer.principal.admin_id, other.principal.admin_id]
        saved = _setting(client, "daily", True, chosen)
        assert saved.status_code == 200, saved.text
        assert saved.json()["reports"][0]["admin_ids"] == [str(a) for a in chosen]
        # Viewing and changing report settings is the owner's alone.
        as_admin(client, viewer)
        assert client.get("/admin/business/report-settings").status_code == 403
        assert _setting(client, "daily", False, []).status_code == 403
    with Session(engine) as s:
        assert (
            s.scalar(select(func.count()).where(AdminAuditLog.action == "report_setting.saved"))
            == 1
        )
    # Restarts, retries and two workers at once queue the period exactly once.
    barrier = threading.Barrier(2)
    results: list[int] = []

    def run() -> None:
        with Session(engine) as s, s.begin():
            barrier.wait()
            results.append(enqueue_due(s))

    threads = [threading.Thread(target=run) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    with Session(engine) as s, s.begin():
        assert enqueue_due(s) == 0
    assert sorted(results) == [0, 1]
    with Session(engine) as s, s.begin():
        events = s.scalars(
            select(OutboxEvent).where(OutboxEvent.event_type == "business_report.daily")
        ).all()
        assert len(events) == 1
        first, _ = last_period("daily", _today(engine))
        assert events[0].deduplication_key == f"business_report.daily:{first.isoformat()}"
        claim = _claim(events[0])
        planned = recipients(s, claim)
        assert len(planned) == 3
        users = {
            admin.id: admin.user_id
            for admin in s.scalars(
                select(Admin).where(
                    Admin.id.in_([owner_id, viewer.principal.admin_id, other.principal.admin_id])
                )
            )
        }
        message = content(s, claim, users[viewer.principal.admin_id])
        assert message is not None and message.text.startswith("📊 <b>گزارش روزانه</b> · ")
        # Revoked access or a removed choice stops the send right before it happens.
        from flexvpn.models import RolePermission

        s.execute(RolePermission.__table__.delete().where(RolePermission.role_id == viewer_role))
        assert content(s, claim, users[viewer.principal.admin_id]) is None
        s.get(Admin, other.principal.admin_id).is_active = False
        s.flush()
        assert content(s, claim, users[other.principal.admin_id]) is None
        assert content(s, claim, users[owner_id]) is not None
        message = content(s, claim, users[owner_id])
        assert message is not None and message.html
        assert message.buttons[0][0][0] == "مشاهده داشبورد مالی"
        # A report still queued after a long Telegram outage is not sent.
        old = replace(claim, payload={**claim.payload, "period": "2026-01-01"})
        assert content(s, old, users[owner_id]) is None
    with phase2_browser as client:
        as_admin(client, phase2_owner)
        # Newly adding an admin without access is refused; admins who lost access while chosen
        # are dropped and never block a change or turning the report off.
        new, _ = make_admin(engine, [(P.USERS_READ, "global")])
        assert _setting(client, "weekly", True, [new.principal.admin_id]).status_code == 422
        view = client.get("/admin/business/report-settings").json()
        assert view["reports"][0]["admin_ids"] == [str(owner_id)]
        # Saving the stored list (with both admins who lost access) works and drops them.
        kept = _setting(client, "daily", True, chosen)
        assert kept.status_code == 200 and kept.json()["reports"][0]["admin_ids"] == [str(owner_id)]
        assert _setting(client, "daily", False, [owner_id]).status_code == 200
    with Session(engine) as s:
        assert content(s, claim, users[owner_id]) is None  # the report was turned off


def test_report_is_sent_as_escaped_html():
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock

    from aiogram import Bot

    from flexvpn.notifications import Message
    from flexvpn.scheduled_reports import _short
    from flexvpn.telegram_delivery import AiogramSender

    assert _short("<b>پلن</b> & ویژه") == "&lt;b&gt;پلن&lt;/b&gt; &amp; ویژه"
    bot = MagicMock(spec=Bot)
    bot.send_message = AsyncMock(return_value=SimpleNamespace(message_id=9))
    item = Message("📊 <b>گزارش روزانه</b>", (), "business_report.daily", html=True)
    assert asyncio.run(AiogramSender(bot).send(1, item)) == 9
    call = bot.send_message.await_args
    assert call.args[1] == item.text and call.kwargs["parse_mode"] == "HTML"
