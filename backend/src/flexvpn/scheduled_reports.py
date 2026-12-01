"""Automatic Telegram business reports for admins (spec §3.2, 2026-12-01).

Daily at 00:00, weekly on Saturday at 00:00 and monthly on the first day of the Jalali month at
00:00 (Asia/Tehran), each for the whole period that just ended. Every figure comes from
`business_reports`, the same parts Flex OS shows; this module only picks the period, writes
the text once per period and queues one outbox event. The existing Telegram delivery sends it
to each chosen admin and, right before each send, rechecks the choice and the admin's
`business_dashboard.read` (`notifications.ADMIN_EVENTS`), with its rate limits, retries and
uncertain-send protection.

No duplicates: one event per period (unique deduplication key) and one delivery row per admin.
Only the latest ended period of each kind is queued, and only within LATE_LIMIT of its end, so
a long outage never releases a backlog of old reports.
"""

from collections.abc import Callable
from datetime import date, datetime, timedelta
from uuid import UUID, uuid4

import jdatetime
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from flexvpn import business_reports as reports
from flexvpn.models import BusinessReportSetting, OutboxEvent
from flexvpn.telegram_bot.formatting import bytes_text, ltr, toman

KINDS = ("daily", "weekly", "monthly")
EVENTS = {kind: f"business_report.{kind}" for kind in KINDS}
# A report still useful after a short outage is sent late; an older one is skipped.
LATE_LIMIT = {"daily": timedelta(days=1), "weekly": timedelta(days=2), "monthly": timedelta(days=3)}
SATURDAY = 5  # date.weekday(); the Iranian week starts on Saturday
WEEKDAYS = ("دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه", "شنبه", "یکشنبه")
MONTHS = (
    "فروردین",
    "اردیبهشت",
    "خرداد",
    "تیر",
    "مرداد",
    "شهریور",
    "مهر",
    "آبان",
    "آذر",
    "دی",
    "بهمن",
    "اسفند",
)
EXPENSE_LABELS = {
    "panels_rial": "هزینهٔ پنل‌ها",
    "servers_rial": "هزینهٔ سرورها",
    "traffic_rial": "هزینهٔ ترافیک اضافه",
    "ip_rial": "هزینهٔ IP",
    "other_rial": "سایر هزینه‌ها",
}
PREVIOUS = {"daily": "روز قبل", "weekly": "هفتهٔ قبل", "monthly": "ماه قبل"}
PROBLEMS = {
    "refunds_pending_review": "بازپرداخت منتظر بررسی",
    "refunds_payout_pending": "بازپرداخت منتظر واریز به مشتری",
    "fulfillment_problem": "سفارش پرداخت‌شدهٔ تحویل‌نشده",
}


# ------------------------------------------------------------------ periods (Tehran days)


def period_start(kind: str, day: date) -> date:
    """First day of the daily, weekly (Saturday) or Jalali monthly period containing `day`."""
    if kind == "daily":
        return day
    if kind == "weekly":
        return day - timedelta(days=(day.weekday() - SATURDAY) % 7)
    return reports.jalali_month_start(day)


def previous_start(kind: str, start: date) -> date:
    return period_start(kind, start - timedelta(days=1))


def last_period(kind: str, today: date) -> tuple[date, date]:
    """[first day, end day) of the latest whole period that ended at or before today's 00:00."""
    end = period_start(kind, today)
    return previous_start(kind, end), end


def due_period(kind: str, at: datetime) -> tuple[date, date] | None:
    """The period to send at `at`, or None once it ended more than LATE_LIMIT ago."""
    first, end = last_period(kind, reports.local_date(at))
    return None if at - reports.local_start(end) > LATE_LIMIT[kind] else (first, end)


def dedup_key(kind: str, first: date) -> str:
    return f"{EVENTS[kind]}:{first.isoformat()}"


# ------------------------------------------------------------------ text


def _jalali(day: date) -> str:
    return ltr(jdatetime.date.fromgregorian(date=day).strftime("%Y/%m/%d"))


def _title(kind: str, first: date, end: date) -> str:
    if kind == "daily":
        return f"📊 گزارش روزانهٔ فروش — {WEEKDAYS[first.weekday()]} {_jalali(first)}"
    if kind == "weekly":
        return f"📊 گزارش هفتگی فروش — {_jalali(first)} تا {_jalali(end - timedelta(days=1))}"
    month = jdatetime.date.fromgregorian(date=first)
    return f"📊 گزارش ماهانهٔ فروش — {MONTHS[month.month - 1]} {month.year}"


def _money(rial: int) -> str:
    return f"{toman(rial)} تومان" if rial >= 0 else f"منفی {toman(-rial)} تومان"


def _profit_text(rial: int) -> str:
    return f"{toman(rial)} تومان" if rial >= 0 else f"زیان {toman(-rial)} تومان"


def _versus(current: int, previous: int, label: str, money: Callable[[int], str]) -> str:
    """Change against the previous period; a percentage only against a positive value, so a
    zero or a loss never yields a misleading percentage."""
    if current == previous:
        return f" ({label}: بدون تغییر)"
    if previous <= 0:
        return f" ({label}: {money(previous)})"
    # Rounded half away from zero in integers; a percentage only, never a stored amount.
    scaled = abs(current - previous) * 200 // previous
    percent = (scaled + 1) // 2
    if percent == 0:
        return f" ({label}: {money(previous)}، تقریباً بدون تغییر)"
    sign = "+" if current > previous else "−"
    return f" ({label}: {money(previous)}، {sign}{percent:,}٪)"


def _short(text: str, limit: int = 40) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def complete(profit: reports.Profit) -> bool:
    """Profit figures that may be compared: every expense entered, no zero per-GB cost sale."""
    return not profit.missing_expenses and not profit.zero_cost_orders


def render(session: Session, costs: reports.Costs, kind: str, first: date, end: date) -> str:
    """The report text of one whole period; every amount from `business_reports`."""
    whole = kind == "monthly"
    start, stop = reports.local_start(first), reports.local_start(end)
    before = reports.local_start(previous_start(kind, first))
    current = reports.period(session, costs, start, stop, "", month=whole)
    previous = reports.period(session, costs, before, start, "", month=whole)
    sales, profit, old = current.sales, current.profit, previous.profit
    label = PREVIOUS[kind]
    lines = [_title(kind, first, end), ""]
    lines.append(
        f"🛒 فروش: {sales.purchases:,} خرید · {sales.renewals:,} تمدید "
        f"({label}: {previous.sales.count:,} فروش)"
    )
    lines.append(f"👤 مشتری جدید: {reports.new_customers(session, start, stop):,}")
    revenue = f"💰 درآمد پس از بازپرداخت: {_money(profit.net_revenue_rial)}"
    lines.append(revenue + _versus(profit.net_revenue_rial, old.net_revenue_rial, label, _money))
    if current.refunds.count:
        lines.append(
            f"↩️ بازپرداخت تأییدشده: {current.refunds.count:,} مورد · {_money(profit.refunds_rial)}"
        )
    month, per_gb = first, False
    while month < end:  # a week between two months follows each month's choice
        per_gb = per_gb or costs.per_gb(reports.jalali_month_start(month))
        month = reports.next_jalali_month(month)
    if per_gb:
        lines.append(f"📦 هزینهٔ سرویس‌های فروخته‌شده (هزینهٔ هر گیگ): {_money(profit.net_cogs_rial)}")
    if profit.expenses_approximate:
        lines.append(
            f"🧾 سهم تقریبی هزینه‌های ماهانه (به نسبت روزهای ماه): {_money(profit.expenses_rial)}"
        )
    else:
        lines.append(f"🧾 هزینه‌های ماهانهٔ ثبت‌شده: {_money(profit.expenses_rial)}")
    other = profit.net_commission_rial + profit.credit_expense_rial
    lines.append(f"🎁 پورسانت معرفی و اعتبار داده‌شده به مشتریان: {_money(other)}")
    title = "سود" if profit.net_profit_rial >= 0 else "زیان"
    approximate = " (تقریبی)" if profit.expenses_approximate else ""
    result = f"{'📈' if title == 'سود' else '📉'} {title} براساس هزینه‌های ثبت‌شده{approximate}: "
    result += f"{toman(abs(profit.net_profit_rial))} تومان"
    if complete(profit) and complete(old):
        result += _versus(profit.net_profit_rial, old.net_profit_rial, label, _profit_text)
    lines.append(result)
    products, traffic = reports.product_sales(session, start, stop, 1 if kind == "daily" else 3)
    if kind == "daily":
        if products:
            name, count, _ = products[0]
            lines.append(f"🏆 پرفروش‌ترین محصول: «{_short(name)}» — {count:,} فروش")
    else:
        if products:
            best = " · ".join(f"«{_short(name)}» {count:,}" for name, count, _ in products)
            lines.append(f"🏆 محصولات پرفروش (تعداد فروش): {best}")
        if traffic:
            lines.append(f"📶 حجم فروخته‌شده: {bytes_text(traffic)}")
        day = reports.best_sales_day(session, start, stop)
        if day is not None:
            lines.append(
                f"📅 بهترین روز فروش: {WEEKDAYS[day[0].weekday()]} {_jalali(day[0])} — "
                f"{_money(day[1])}"
            )
    if whole:
        record = costs.months.get(first)
        entered = [
            (EXPENSE_LABELS[name], getattr(record, name))
            for name in reports.EXPENSE_FIELDS
            if record is not None and getattr(record, name)
        ]
        entered.sort(key=lambda item: -item[1])
        if entered:
            top = " · ".join(f"{name} {_money(value)}" for name, value in entered[:3])
            lines.append(f"🔎 هزینه‌های مهم ماه: {top}")
    warnings = []
    if profit.missing_expenses:
        names = "، ".join(EXPENSE_LABELS[name] for name in profit.missing_expenses)
        warnings.append(f"⚠️ واردنشده و در سود حساب‌نشده: {names} (خالی یعنی واردنشده، نه صفر).")
    if profit.zero_cost_orders:
        warnings.append(
            f"⚠️ {profit.zero_cost_orders:,} فروش هزینهٔ هر گیگ صفر دارد؛ هزینهٔ آن‌ها کم نشده و "
            "سود ممکن است بیشتر از واقعیت باشد."
        )
    if not (complete(profit) and complete(old)):
        warnings.append(f"⚠️ سود با {label} مقایسه نشد، چون اطلاعات هزینهٔ یکی از دو دوره کامل نیست.")
    problems = [
        f"{count:,} {PROBLEMS[key]}"
        for key, count in reports.open_problems(session).items()
        if count
    ]
    if problems:
        warnings.append(f"🔴 مشکلات باز: {' · '.join(problems)}")
    if warnings:
        lines.append("")
        lines.extend(warnings)
    return "\n".join(lines)


# ------------------------------------------------------------------ queueing


def enqueue_due(session: Session) -> int:
    """Queue the latest ended period of each enabled report once; cheap when nothing is due
    (one read of three rows plus one indexed lookup per enabled report)."""
    settings = {
        row.kind: row
        for row in session.scalars(
            select(BusinessReportSetting).where(
                BusinessReportSetting.enabled.is_(True),
                func.cardinality(BusinessReportSetting.admin_ids) > 0,
            )
        )
    }
    if not settings:
        return 0
    at = reports.now_at(session)
    costs: reports.Costs | None = None
    queued = 0
    for kind in KINDS:
        setting = settings.get(kind)
        if setting is None:
            continue
        period = due_period(kind, at)
        if period is None:
            continue
        first, end = period
        key = dedup_key(kind, first)
        if session.scalar(select(OutboxEvent.id).where(OutboxEvent.deduplication_key == key)):
            continue
        costs = costs or reports.load_costs(session)
        text = render(session, costs, kind, first, end)
        inserted = session.scalar(
            insert(OutboxEvent)
            .values(
                id=uuid4(),
                event_type=EVENTS[kind],
                aggregate_type="business_report",
                aggregate_id=setting.id,
                payload={"text": text, "period": first.isoformat()},
                deduplication_key=key,
            )
            .on_conflict_do_nothing(index_elements=["deduplication_key"])
            .returning(OutboxEvent.id)
        )
        queued += inserted is not None
    return queued


def chosen(kind: str) -> Callable[[Session, UUID], bool]:
    """Send-time check: the report is on and this admin is still chosen for it."""

    def check(session: Session, admin_id: UUID) -> bool:
        return (
            session.scalar(
                select(BusinessReportSetting.id).where(
                    BusinessReportSetting.kind == kind,
                    BusinessReportSetting.enabled.is_(True),
                    BusinessReportSetting.admin_ids.contains([admin_id]),
                )
            )
            is not None
        )

    return check
