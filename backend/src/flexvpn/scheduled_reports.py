"""Automatic Telegram business reports for admins (spec §3.2, 2026-12-01).

Daily at 00:00, weekly on Saturday at 00:00 and monthly on the first day of the Jalali month at
00:00 (Asia/Tehran), each for the whole period that just ended. Every figure comes from
`business_reports`, the same parts Flex OS shows; this module only picks the period, writes
the text once per period and queues one outbox event. The existing Telegram delivery sends it
to each chosen admin and, right before each send, rechecks the choice and the admin's
`business_dashboard.read` (`notifications.ADMIN_EVENTS`), with its rate limits, retries and
uncertain-send protection.

No duplicates: one event per period (unique deduplication key) and one delivery row per admin.
Only the latest ended period of each kind is queued, and only within LATE_LIMIT of its end; the
same limit is checked again right before each send, so neither a worker outage nor a Telegram
outage releases a backlog of old reports. Reports use Persian digits (owner decision, §3.2).
"""

from collections.abc import Callable
from datetime import date, datetime, timedelta
from html import escape
from uuid import UUID, uuid4

import jdatetime
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from flexvpn import business_reports as reports
from flexvpn.models import BusinessReportSetting, OutboxEvent
from flexvpn.telegram_bot.formatting import bytes_text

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

FA_DIGITS = str.maketrans("0123456789.,", "۰۱۲۳۴۵۶۷۸۹٫٬")
# Display rules only; every amount is computed in exact rial by `business_reports`.
NOTABLE_PERCENT = 10  # smaller changes are not mentioned
COST_LABELS = {
    "panels_rial": "پنل‌ها",
    "servers_rial": "سرورها",
    "traffic_rial": "ترافیک اضافه",
    "ip_rial": "IP",
    "other_rial": "سایر",
}
PERIOD_WORD = {"daily": "روز", "weekly": "هفته", "monthly": "ماه"}
PROBLEM_CAP = 1000  # business_reports.open_problems counts at most this many


def fa(value: int) -> str:
    """A whole number in Persian digits with the Persian thousands separator."""
    return f"{value:,}".translate(FA_DIGITS)


def _toman(rial: int) -> str:
    """Whole toman of a non-negative rial amount (rounded half up), for display only."""
    return f"{fa((abs(rial) + 5) // 10)} تومان"


def _bold(text: str) -> str:
    return f"<b>{text}</b>"


def _date(day: date, *, year: bool = True) -> str:
    value = jdatetime.date.fromgregorian(date=day)
    text = f"{str(value.day).translate(FA_DIGITS)} {MONTHS[value.month - 1]}"
    return f"{text} {str(value.year).translate(FA_DIGITS)}" if year else text


def _title(kind: str, first: date, end: date) -> str:
    if kind == "daily":
        return f"📊 {_bold('گزارش روزانه')} · {WEEKDAYS[first.weekday()]} {_date(first)}"
    if kind == "weekly":
        last = end - timedelta(days=1)
        a, b = (jdatetime.date.fromgregorian(date=d) for d in (first, last))
        start = (
            str(a.day).translate(FA_DIGITS)
            if a.month == b.month
            else _date(first, year=a.year != b.year)
        )
        return f"📊 {_bold('گزارش هفتگی')} · {start} تا {_date(last)}"
    month = jdatetime.date.fromgregorian(date=first)
    year = str(month.year).translate(FA_DIGITS)
    return f"📊 {_bold('گزارش ماهانه')} · {MONTHS[month.month - 1]} {year}"


def _percent(current: int, previous: int) -> int:
    """|change| in whole percent against a positive previous value, rounded half up."""
    return (abs(current - previous) * 200 // previous + 1) // 2


def _change(current: int, previous: int, label: str) -> str:
    """A notable change against a positive previous value; zero, a loss or a small change
    yields nothing, so no misleading percentage is shown."""
    if previous <= 0 or current < 0:
        return ""
    percent = _percent(current, previous)
    if percent < NOTABLE_PERCENT:
        return ""
    word = "بیشتر" if current > previous else "کمتر"
    return f" — {fa(percent)}٪ {word} از {label}"


def _short(text: str, limit: int = 40) -> str:
    text = " ".join(text.split())
    return escape(text if len(text) <= limit else text[: limit - 1] + "…")


def complete(profit: reports.Profit) -> bool:
    """Profit figures that may be compared: every expense entered, no zero per-GB cost sale."""
    return not profit.missing_expenses and not profit.zero_cost_orders


def problems_text(counts: dict[str, int]) -> str | None:
    """Open order and refund problems; a count at the cap reads «۱٬۰۰۰ مورد یا بیشتر»."""
    items = [
        f"{PROBLEMS[key]}: {fa(count)} مورد{' یا بیشتر' if count >= PROBLEM_CAP else ''}"
        for key, count in counts.items()
        if count
    ]
    return f"🔴 {_bold('نیازمند رسیدگی')}: {'، '.join(items)}" if items else None


def render(session: Session, costs: reports.Costs, kind: str, first: date, end: date) -> str:
    """Telegram HTML of one whole period: a short summary, the notable points and the needed
    warnings. Every amount comes from `business_reports`; full detail stays in Flex OS."""
    whole = kind == "monthly"
    start, stop = reports.local_start(first), reports.local_start(end)
    before = reports.local_start(previous_start(kind, first))
    current = reports.period(session, costs, start, stop, "", month=whole)
    previous = reports.period(session, costs, before, start, "", month=whole)
    sales, profit, old = current.sales, current.profit, previous.profit
    label, word = PREVIOUS[kind], PERIOD_WORD[kind]
    customers = reports.new_customers(session, start, stop)
    customers_before = reports.new_customers(session, before, start)
    comparable = complete(profit) and complete(old)
    lines = [_title(kind, first, end), ""]

    # Summary: sales, customers, revenue, costs, profit.
    if sales.count:
        if sales.purchases and sales.renewals:
            what = f" ({fa(sales.purchases)} خرید، {fa(sales.renewals)} تمدید)"
        else:
            what = " خرید" if sales.purchases else " تمدید"
        lines.append(
            f"🛒 فروش: {_bold(fa(sales.count))}{what}"
            + _change(sales.count, previous.sales.count, label)
        )
    else:
        lines.append(f"🛒 در این {word} فروشی ثبت نشد.")
    if customers or customers_before:
        lines.append(
            f"👥 مشتری جدید: {_bold(fa(customers))}" + _change(customers, customers_before, label)
        )
    revenue = profit.net_revenue_rial
    if revenue or sales.count:
        amount = _toman(revenue) if revenue >= 0 else f"منفی {_toman(revenue)}"
        lines.append(
            f"💰 درآمد پس از بازپرداخت: {_bold(amount)}"
            + _change(revenue, old.net_revenue_rial, label)
        )
    if profit.total_cost_rial:
        share = " (با سهم تقریبی هزینه‌های ماه)" if profit.expenses_approximate else ""
        lines.append(
            f"🧾 هزینه‌ها{share}: {_bold(_toman(profit.total_cost_rial))}"
            + _change(profit.total_cost_rial, old.total_cost_rial, label)
        )
    result = profit.net_profit_rial
    if revenue or profit.total_cost_rial:
        approximate = "" if whole else " تقریبی"
        title, icon = ("سود", "📈") if result >= 0 else ("زیان", "📉")
        change = _change(result, old.net_profit_rial, label) if comparable and result > 0 else ""
        lines.append(f"{icon} {title}{approximate}: {_bold(_toman(result))}{change}")

    # Notable points, by simple comparisons only.
    notes: list[str] = []
    products, traffic = reports.product_sales(session, start, stop, 1 if kind == "daily" else 3)
    if products and kind == "daily":
        name, count, _ = products[0]
        notes.append(f"🏆 پرفروش‌ترین محصول: «{_short(name)}» با {fa(count)} فروش")
    elif products:
        if len(products) == 1:
            name, count, _ = products[0]
            notes.append(f"🏆 پرفروش‌ترین محصول: «{_short(name)}» با {fa(count)} فروش")
        else:
            notes.append("🏆 محصولات پرفروش:")
            notes.extend(
                f"   {fa(rank)}. «{_short(name)}» — {fa(count)} فروش"
                for rank, (name, count, _) in enumerate(products, 1)
            )
    if kind != "daily":
        day = reports.best_sales_day(session, start, stop)
        if day is not None and sales.count > 1:
            notes.append(
                f"📅 بهترین روز فروش: {WEEKDAYS[day[0].weekday()]} {_date(day[0], year=False)} "
                f"با {_toman(day[1])}"
            )
        if traffic:
            volume = bytes_text(traffic).translate(FA_DIGITS)
            notes.append(f"📶 حجم فروخته‌شده: {volume}")
    if whole and sales.count:
        notes.append(f"🧮 میانگین هر فروش: {_toman(sales.net_service_rial // sales.count)}")
    if whole:
        record = costs.months.get(first)
        entered = sorted(
            (
                (getattr(record, name), COST_LABELS[name])
                for name in reports.EXPENSE_FIELDS
                if record is not None and getattr(record, name)
            ),
            reverse=True,
        )
        if entered:
            top = "، ".join(f"{name} {_toman(value)}" for value, name in entered[:3])
            notes.append(f"💸 بیشترین هزینه‌های ثبت‌شده: {top}")
    if comparable and old.net_profit_rial > 0 > result:
        notes.append(f"📉 بعد از سودِ {label}، این {word} زیان‌ده بود.")
    elif comparable and old.net_profit_rial < 0 <= result and result:
        notes.append(f"📈 بعد از زیانِ {label}، این {word} سودده بود.")
    if whole and comparable and revenue > 0 and result > 0:
        notes.append(f"📐 حاشیهٔ سود: {fa(result * 100 // revenue)}٪ از درآمد")
    refunds = current.refunds
    if refunds.count and (
        refunds.count >= 3 or profit.refunds_rial * 5 > profit.recognized_revenue_rial
    ):
        notes.append(
            f"↩️ {fa(refunds.count)} بازپرداخت به مبلغ {_toman(profit.refunds_rial)} تأیید شد."
        )
    if notes:
        lines.append("")
        lines.extend(notes)

    # Needed warnings and open problems.
    warnings: list[str] = []
    if profit.missing_expenses:
        names = "، ".join(COST_LABELS[name] for name in profit.missing_expenses)
        warnings.append(f"⚠️ هزینه‌های واردنشده: {names}؛ در سود حساب نشده‌اند و سود مقایسه نمی‌شود.")
    if profit.zero_cost_orders:
        warnings.append(
            f"⚠️ {fa(profit.zero_cost_orders)} فروش هزینهٔ هر گیگ ندارد؛ "
            "سود ممکن است بیشتر از واقعیت باشد."
        )
    if complete(profit) and not complete(old):
        warnings.append(f"⚠️ هزینه‌های {label} کامل نیست؛ سود مقایسه نشد.")
    problems = problems_text(reports.open_problems(session))
    if problems:
        warnings.append(problems)
    if warnings:
        lines.append("")
        lines.extend(warnings)
    return "\n".join(lines)


def period_end(kind: str, first: date) -> date:
    if kind == "monthly":
        return reports.next_jalali_month(first)
    return first + timedelta(days=7 if kind == "weekly" else 1)


def fresh(session: Session, event_type: str, period: object) -> bool:
    """Send-time check: a report still queued after a long Telegram outage is not sent."""
    kind = event_type.rsplit(".", 1)[-1]
    if kind not in LATE_LIMIT or not isinstance(period, str):
        return False
    end = period_end(kind, date.fromisoformat(period))
    return reports.now_at(session) - reports.local_start(end) <= LATE_LIMIT[kind]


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
