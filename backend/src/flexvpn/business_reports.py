"""Phase 5-B3 business dashboard and report registry over authoritative, immutable rows.

Definitions (also documented in docs/PHASE5B3_CHECKPOINT.md):
- A *settled sale* is a service order with an `order_settlements` row; its report time is the
  settlement time. Pending/reserved/cancelled/invalidated orders are never sales.
- Amounts come from the order's frozen quote (`selling_price_rial`, `discount_amount_rial`,
  `service_amount_rial`) and its immutable funding split, never from the current catalog.
- Bank payment uplift is a separate liability (`payment_allocations.uplift_rial`), shown apart
  from service amounts. Wallet top-ups and promotional grants are not sales.
- Sales belong to the purchaser; gifts are counted once, for the purchaser, and flagged.
- Approved refunds (BANK_PAYOUT_PENDING or COMPLETED) are reported at their decision time and
  never rewrite the original sale; top-customer net spend subtracts them.
- Calendar boundaries are Asia/Tehran days and Jalali months over UTC-stored timestamps.

Net profit follows the owner-approved recognition policy (2026-10-11, PHASE5B3_CHECKPOINT §4)
with business expenses (spec §3, 2026-12-01): revenue at settlement; COGS for the newly purchased
bytes from the order's cost snapshot (carried renewal bytes are never re-costed) unless a monthly
expense that includes traffic covers the sale; refunds, recovered commissions and never-incurred
COGS in the refund decision period; grant/bonus/expiry credit expense from the ledger; monthly
expenses per Tehran day as a share of the Jalali month, one-time expenses on their date; no VAT
deduction. An unknown expense amount or a sale without any traffic cost marks profit uncertain.
It is a read-side statement over immutable records and posts nothing.
"""

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

import jdatetime
from pydantic import BaseModel
from sqlalchemy import (
    Select,
    and_,
    case,
    cast,
    column,
    exists,
    func,
    literal,
    or_,
    select,
    true,
    union_all,
    values,
)
from sqlalchemy.orm import Session, aliased
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.types import Date, DateTime, Numeric, Text

from flexvpn.access import PermissionCode, Scope, permission_scope
from flexvpn.audit import AuditAction
from flexvpn.models import (
    Admin,
    AdminAuditLog,
    BroadcastJob,
    BusinessExpense,
    CustomerBlock,
    JournalEntry,
    JournalLine,
    LedgerAccount,
    OrderFunding,
    OrderProviderSelection,
    OrderSettlement,
    PaymentAllocation,
    Product,
    ProductInventory,
    ProviderConnection,
    ProviderOperation,
    ReferralCommission,
    RefundCase,
    RefundEffect,
    ServiceOrder,
    Subscription,
    SubscriptionRestriction,
    SupportTicket,
    TelegramIdentity,
    User,
    WalletAccount,
)

TEHRAN = ZoneInfo("Asia/Tehran")
Rows = Select[Any]
APPROVED_REFUND = ("BANK_PAYOUT_PENDING", "COMPLETED")
SUSPENDED = ("REFUND_PENDING", "REFUNDED", "VOLUNTARY_DELETE", "ENDED_REMOVED")
MAX_SERIES_DAYS = 92
MAX_SERIES_MONTHS = 24


# ------------------------------------------------------------------ calendar boundaries


def local_start(day: date) -> datetime:
    """UTC instant of 00:00 Asia/Tehran on a Gregorian date (zoneinfo resolves DST history)."""
    return datetime.combine(day, time(), TEHRAN).astimezone(UTC)


def local_date(at: datetime) -> date:
    return at.astimezone(TEHRAN).date()


def jalali_month_start(day: date) -> date:
    value = jdatetime.date.fromgregorian(date=day)
    return cast_date(jdatetime.date(value.year, value.month, 1).togregorian())


def next_jalali_month(day: date) -> date:
    value = jdatetime.date.fromgregorian(date=jalali_month_start(day))
    year, month = (value.year + 1, 1) if value.month == 12 else (value.year, value.month + 1)
    return cast_date(jdatetime.date(year, month, 1).togregorian())


def jalali_label(day: date) -> str:
    return str(jdatetime.date.fromgregorian(date=day).strftime("%Y/%m"))


# ------------------------------------------------------------------ dashboard


class SalesTotals(BaseModel):
    count: int
    purchases: int
    renewals: int
    gifts: int
    gross_list_rial: int
    discount_rial: int
    net_service_rial: int
    wallet_cash_rial: int
    # Part of wallet cash proven to come from bank deposits (conservative lower bound).
    wallet_cash_real_money_rial: int
    promotional_rial: int
    bank_rial: int
    # Net service amount without an immutable funding split (should stay zero).
    unattributed_rial: int
    uplift_rial: int


class RefundTotals(BaseModel):
    count: int
    cash_rial: int
    promotional_rial: int
    bank_rial: int
    referral_recovered_rial: int
    referral_unrecovered_rial: int


class CommissionTotals(BaseModel):
    count: int
    amount_rial: int


class Profit(BaseModel):
    """Owner-approved net profit for one period; every component is an exact integer rial."""

    recognized_revenue_rial: int
    refunds_rial: int
    net_revenue_rial: int
    cogs_rial: int
    cogs_reversed_rial: int
    net_cogs_rial: int
    commission_rial: int
    commission_recovered_rial: int
    net_commission_rial: int
    credit_expense_rial: int
    # Per-GB cost of sales covered by a monthly expense that includes traffic (not deducted).
    cogs_covered_rial: int
    fixed_expense_rial: int
    one_time_expense_rial: int
    # Everything deducted from net revenue: net COGS, commission, credit and expenses.
    total_cost_rial: int
    net_profit_rial: int
    # Profit is certain only when no expense amount is unknown and every sale has a traffic cost.
    unknown_expense_count: int
    uncosted_order_count: int
    certain: bool


class Period(BaseModel):
    start: datetime
    end: datetime
    label: str
    sales: SalesTotals
    refunds: RefundTotals
    commissions: CommissionTotals
    profit: Profit


class CustomerCounts(BaseModel):
    registered: int
    with_active_service: int
    awaiting_first_connection: int
    buyers: int


class ProfitStatus(BaseModel):
    available: bool
    policy: str
    vat_applied: bool
    # Outstanding customer promotional credit (a liability, already expensed when granted).
    promotional_liability_rial: int


class Dashboard(BaseModel):
    generated_at: datetime
    timezone: str
    calendar: str
    customers: CustomerCounts
    today: Period
    yesterday: Period
    month: Period
    previous_month_same_span: Period
    latest_settlement_at: datetime | None
    profit: ProfitStatus


def cast_date(value: object) -> date:
    assert isinstance(value, date)
    return value


def _int(value: object) -> int:
    return int(str(value or 0))


def _settled_window(start: datetime, end: datetime) -> ColumnElement[bool]:
    return and_(OrderSettlement.created_at >= start, OrderSettlement.created_at < end)


def sales_totals(session: Session, start: datetime, end: datetime) -> SalesTotals:
    order = ServiceOrder
    gift = order.purchaser_user_id != order.beneficiary_user_id
    row = session.execute(
        select(
            func.count(),
            func.count().filter(order.kind == "purchase"),
            func.count().filter(order.kind == "renewal"),
            func.count().filter(gift),
            func.coalesce(func.sum(order.selling_price_rial), 0),
            func.coalesce(func.sum(order.discount_amount_rial), 0),
            func.coalesce(func.sum(order.service_amount_rial), 0),
            func.coalesce(func.sum(OrderFunding.cash_contribution_rial), 0),
            func.coalesce(func.sum(OrderFunding.cash_real_money_rial), 0),
            func.coalesce(func.sum(OrderFunding.promotional_contribution_rial), 0),
            func.coalesce(func.sum(OrderFunding.bank_base_remainder_rial), 0),
            func.coalesce(
                func.sum(order.service_amount_rial).filter(OrderFunding.order_id.is_(None)), 0
            ),
            func.coalesce(func.sum(PaymentAllocation.uplift_rial), 0),
        )
        .select_from(OrderSettlement)
        .join(order, order.id == OrderSettlement.order_id)
        .outerjoin(OrderFunding, OrderFunding.order_id == order.id)
        .outerjoin(PaymentAllocation, PaymentAllocation.order_id == order.id)
        .where(_settled_window(start, end))
    ).one()
    values = [_int(value) for value in row]
    return SalesTotals(
        count=values[0],
        purchases=values[1],
        renewals=values[2],
        gifts=values[3],
        gross_list_rial=values[4],
        discount_rial=values[5],
        net_service_rial=values[6],
        wallet_cash_rial=values[7],
        wallet_cash_real_money_rial=values[8],
        promotional_rial=values[9],
        bank_rial=values[10],
        unattributed_rial=values[11],
        uplift_rial=values[12],
    )


def refund_totals(session: Session, start: datetime, end: datetime) -> RefundTotals:
    window = and_(
        RefundCase.state.in_(APPROVED_REFUND),
        RefundCase.decided_at >= start,
        RefundCase.decided_at < end,
    )
    count, cash, promo, bank = session.execute(
        select(
            func.count(),
            func.coalesce(func.sum(RefundCase.cash_rial), 0),
            func.coalesce(func.sum(RefundCase.promo_rial), 0),
            func.coalesce(func.sum(RefundCase.bank_rial), 0),
        ).where(window)
    ).one()
    effects = dict(
        session.execute(
            select(RefundEffect.kind, func.coalesce(func.sum(RefundEffect.amount_rial), 0))
            .join(RefundCase, RefundCase.id == RefundEffect.refund_id)
            .where(window, RefundEffect.kind.in_(("referral_recovered", "referral_unrecovered")))
            .group_by(RefundEffect.kind)
        )
        .tuples()
        .all()
    )
    return RefundTotals(
        count=_int(count),
        cash_rial=_int(cash),
        promotional_rial=_int(promo),
        bank_rial=_int(bank),
        referral_recovered_rial=_int(effects.get("referral_recovered")),
        referral_unrecovered_rial=_int(effects.get("referral_unrecovered")),
    )


def commission_totals(session: Session, start: datetime, end: datetime) -> CommissionTotals:
    count, amount = session.execute(
        select(
            func.count().filter(ReferralCommission.amount_rial > 0),
            func.coalesce(func.sum(ReferralCommission.amount_rial), 0),
        ).where(ReferralCommission.created_at >= start, ReferralCommission.created_at < end)
    ).one()
    return CommissionTotals(count=_int(count), amount_rial=_int(amount))


def period(session: Session, start: datetime, end: datetime, label: str) -> Period:
    return Period(
        start=start,
        end=end,
        label=label,
        sales=sales_totals(session, start, end),
        refunds=refund_totals(session, start, end),
        commissions=commission_totals(session, start, end),
        profit=profit_totals(session, start, end),
    )


def _usable(at: datetime) -> ColumnElement[bool]:
    """Same 'active service' rule as the customer dashboard image."""
    suspended = (
        select(SubscriptionRestriction.subscription_id)
        .where(
            SubscriptionRestriction.subscription_id == Subscription.id,
            SubscriptionRestriction.reason.in_(SUSPENDED),
        )
        .exists()
    )
    return and_(Subscription.state == "active", Subscription.expiry_at > at, ~suspended)


def customer_counts(session: Session, at: datetime) -> CustomerCounts:
    suspended = (
        select(SubscriptionRestriction.subscription_id)
        .where(
            SubscriptionRestriction.subscription_id == Subscription.id,
            SubscriptionRestriction.reason.in_(SUSPENDED),
        )
        .exists()
    )
    registered = session.scalar(
        select(func.count())
        .select_from(TelegramIdentity)
        .join(User, User.id == TelegramIdentity.user_id)
        .where(User.is_active.is_(True))
    )
    active = session.scalar(
        select(func.count(func.distinct(Subscription.user_id))).where(_usable(at))
    )
    holding = session.scalar(
        select(func.count(func.distinct(Subscription.user_id))).where(
            Subscription.state == "on_hold", ~suspended
        )
    )
    buyers = session.scalar(
        select(func.count(func.distinct(ServiceOrder.purchaser_user_id))).join(
            OrderSettlement, OrderSettlement.order_id == ServiceOrder.id
        )
    )
    return CustomerCounts(
        registered=_int(registered),
        with_active_service=_int(active),
        awaiting_first_connection=_int(holding),
        buyers=_int(buyers),
    )


# ------------------------------------------------------------------ profit (owner policy)

# Historic decimal GB: the cost-per-GB denominator of every order before P5 Part 3. Each order
# now carries its own snapshot `traffic_unit_bytes` (10^9 legacy, 2^30 GiB for new versions).
GB_BYTES = 1_000_000_000
# Ledger expense accounts for admin/campaign credit grants, top-up bonus credit and their
# expiry/zeroing reversals (expiry of any promotional grant posts to promotions.adjustments).
CREDIT_EXPENSE_ACCOUNTS = (
    "admin.wallet_adjustments",
    "promotions.adjustments",
    "wallet.topup_bonus",
)
# A provider operation in these states may have applied the entitlement: its cost stays incurred.
POSSIBLY_DELIVERED = ("succeeded", "running", "uncertain")
PROFIT_COMPONENTS = (
    "revenue",
    "refunds",
    "cogs",
    "cogs_reversed",
    "cogs_covered",
    "commission",
    "commission_recovered",
    "credit_expense",
    "fixed_expense",
    "one_time_expense",
    # Counts, not money: expense-days with an unknown amount and sales without a traffic cost.
    "unknown_expense",
    "uncosted",
)
PROFIT_POLICY = "owner_approved_2026_12_01"
ExpenseRow = tuple[datetime, str, int]


def order_cogs(traffic_bytes: int, cost_per_gb_rial: int, unit_bytes: int = GB_BYTES) -> int:
    """Cost of the newly purchased bytes at the order's per-unit cost, rounded half up."""
    from flexvpn.traffic_units import cost_rial

    return cost_rial(traffic_bytes, cost_per_gb_rial, unit_bytes)


def _cogs(order: type[ServiceOrder]) -> ColumnElement[Any]:
    # Same rounding as order_cogs; numeric avoids bigint overflow of bytes x rial. Units are
    # even, so `unit / 2` is exact.
    unit = cast(order.traffic_unit_bytes, Numeric)
    return func.div(cast(order.traffic_bytes, Numeric) * order.cost_per_gb_rial + unit / 2, unit)


def expense_days(
    kind: str, amount: int | None, starts_on: date, ends_on: date | None, first: date, last: date
) -> Iterator[tuple[date, int | None]]:
    """(Tehran day, amount) of one expense within [first, last]; None = amount unknown.

    A monthly amount is spread over the actual days of each Jalali month (29-31). Day i of a
    month of D days gets floor(A*(i+1)/D) - floor(A*i/D): exact integer rials whose sum over any
    run of days telescopes, so a whole month is exactly A and no rounding drifts between periods.
    """
    if kind == "one_time":
        if first <= starts_on <= last:
            yield starts_on, amount
        return
    day = max(first, starts_on)
    stop = min(last, ends_on) if ends_on is not None else last
    while day <= stop:
        month, following = jalali_month_start(day), next_jalali_month(day)
        length = (following - month).days
        until = min(stop, following - timedelta(days=1))
        for i in range((day - month).days, (until - month).days + 1):
            yield (
                month + timedelta(days=i),
                (None if amount is None else amount * (i + 1) // length - amount * i // length),
            )
        day = following


def now_at(session: Session) -> datetime:
    at = session.scalar(select(func.now()))
    assert isinstance(at, datetime)
    return at


def _today(session: Session) -> date:
    return local_date(now_at(session))


def _expenses(session: Session, first: date, last: date) -> tuple[list[ExpenseRow], set[UUID]]:
    """Per-day expense parts (at Tehran midnight) for [first, last] and the unknown-amount ids.

    Computed on read from the few expense rows: no daily records are stored. Future days never
    count, so a monthly cost is incurred only for days that have started."""
    last = min(last, _today(session))
    if first > last:
        return [], set()
    totals: dict[tuple[date, str], int] = {}
    unknown: set[UUID] = set()
    for expense in session.scalars(
        select(BusinessExpense).where(
            BusinessExpense.starts_on <= last,
            or_(BusinessExpense.ends_on.is_(None), BusinessExpense.ends_on >= first),
        )
    ):
        component = "fixed_expense" if expense.kind == "monthly" else "one_time_expense"
        for day, amount in expense_days(
            expense.kind, expense.amount_rial, expense.starts_on, expense.ends_on, first, last
        ):
            if amount is None:
                unknown.add(expense.id)
                key, amount = (day, "unknown_expense"), 1
            else:
                key = (day, component)
            totals[key] = totals.get(key, 0) + amount
    rows = [(local_start(day), name, value) for (day, name), value in sorted(totals.items())]
    return [row for row in rows if row[2]], unknown


def _covered() -> ColumnElement[bool]:
    """A monthly expense that includes traffic covers this settled sale on its Tehran day (whole
    business, its product or its panel): its per-GB cost is then not counted a second time.
    Needs ServiceOrder, OrderSettlement and OrderProviderSelection in the enclosing query."""
    day = cast(func.timezone("Asia/Tehran", OrderSettlement.created_at), Date)
    expense = BusinessExpense
    return exists().where(
        expense.includes_traffic,
        expense.starts_on <= day,
        or_(expense.ends_on.is_(None), expense.ends_on >= day),
        or_(
            and_(expense.provider_connection_id.is_(None), expense.product_id.is_(None)),
            expense.product_id == ServiceOrder.product_id,
            expense.provider_connection_id == OrderProviderSelection.provider_connection_id,
        ),
    )


def _profit_parts(expenses: Sequence[ExpenseRow] = ()) -> Any:
    """(at, component, amount) rows from immutable records plus the given expense parts;
    nothing is derived from the catalog."""
    approved = RefundCase.state.in_(APPROVED_REFUND)
    possibly_delivered = (
        select(ProviderOperation.id)
        .where(
            ProviderOperation.business_key == ServiceOrder.id,
            ProviderOperation.status.in_(POSSIBLY_DELIVERED),
        )
        .exists()
    )
    signed = case(
        (JournalLine.side == "debit", JournalLine.amount_rials), else_=-JournalLine.amount_rials
    )

    def part(name: str, at: Any, amount: Any) -> Select[Any]:
        return select(
            at.label("at"), literal(name).label("component"), cast(amount, Numeric).label("amount")
        )

    settled = OrderSettlement.order_id == ServiceOrder.id
    selection = OrderProviderSelection.order_id == ServiceOrder.id
    refunded_order = RefundCase.order_id == ServiceOrder.id
    covered = _covered()

    def sale(name: str, amount: Any) -> Select[Any]:
        return (
            part(name, OrderSettlement.created_at, amount)
            .join(ServiceOrder, settled)
            .outerjoin(OrderProviderSelection, selection)
        )

    parts = [
        part("revenue", OrderSettlement.created_at, ServiceOrder.service_amount_rial).join(
            ServiceOrder, settled
        ),
        sale("cogs", _cogs(ServiceOrder)).where(~covered),
        sale("cogs_covered", _cogs(ServiceOrder)).where(covered),
        # No per-GB cost and no traffic-inclusive expense: the traffic cost is unknown, not zero.
        sale("uncosted", literal(1)).where(ServiceOrder.cost_per_gb_rial == 0, ~covered),
        part(
            "refunds",
            RefundCase.decided_at,
            RefundCase.cash_rial + RefundCase.promo_rial + RefundCase.bank_rial,
        ).where(approved),
        # Cost is reversed only when the records prove the entitlement was never applied, and
        # only when it was counted (a covered sale had no per-GB cost to reverse).
        part("cogs_reversed", RefundCase.decided_at, _cogs(ServiceOrder))
        .join(ServiceOrder, refunded_order)
        .outerjoin(OrderSettlement, settled)
        .outerjoin(OrderProviderSelection, selection)
        .where(approved, ~possibly_delivered, ~covered),
        part("commission", ReferralCommission.created_at, ReferralCommission.amount_rial),
        part("commission_recovered", RefundCase.decided_at, RefundEffect.amount_rial)
        .join(RefundCase, RefundCase.id == RefundEffect.refund_id)
        .where(approved, RefundEffect.kind == "referral_recovered"),
        part("credit_expense", JournalEntry.posted_at, signed)
        .select_from(JournalLine)
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .join(LedgerAccount, LedgerAccount.id == JournalLine.account_id)
        .where(JournalEntry.status == "posted", LedgerAccount.code.in_(CREDIT_EXPENSE_ACCOUNTS)),
    ]
    if expenses:
        rows = values(
            column("at", DateTime(timezone=True)),
            column("component", Text),
            column("amount", Numeric),
            name="expense_parts",
        ).data(list(expenses))
        parts.append(select(rows.c.at, rows.c.component, cast(rows.c.amount, Numeric)))
    return union_all(*parts).subquery("profit_parts")


def _profit(values: dict[str, int], unknown_expenses: int | None = None) -> Profit:
    net_revenue = values["revenue"] - values["refunds"]
    net_cogs = values["cogs"] - values["cogs_reversed"]
    net_commission = values["commission"] - values["commission_recovered"]
    total_cost = (
        net_cogs
        + net_commission
        + values["credit_expense"]
        + values["fixed_expense"]
        + values["one_time_expense"]
    )
    unknown = values["unknown_expense"] if unknown_expenses is None else unknown_expenses
    return Profit(
        recognized_revenue_rial=values["revenue"],
        refunds_rial=values["refunds"],
        net_revenue_rial=net_revenue,
        cogs_rial=values["cogs"],
        cogs_reversed_rial=values["cogs_reversed"],
        net_cogs_rial=net_cogs,
        commission_rial=values["commission"],
        commission_recovered_rial=values["commission_recovered"],
        net_commission_rial=net_commission,
        credit_expense_rial=values["credit_expense"],
        cogs_covered_rial=values["cogs_covered"],
        fixed_expense_rial=values["fixed_expense"],
        one_time_expense_rial=values["one_time_expense"],
        total_cost_rial=total_cost,
        net_profit_rial=net_revenue - total_cost,
        unknown_expense_count=unknown,
        uncosted_order_count=values["uncosted"],
        certain=unknown == 0 and values["uncosted"] == 0,
    )


def _day_span(start: datetime, end: datetime) -> tuple[date, date]:
    """Tehran days whose midnight falls in [start, end): the days an expense counts for."""
    first = local_date(start)
    if local_start(first) < start:
        first += timedelta(days=1)
    return first, local_date(end - timedelta(microseconds=1))


def profit_totals(session: Session, start: datetime, end: datetime) -> Profit:
    expenses, unknown = _expenses(session, *_day_span(start, end))
    parts = _profit_parts(expenses)
    row = session.execute(
        select(
            *(
                func.coalesce(func.sum(parts.c.amount).filter(parts.c.component == name), 0)
                for name in PROFIT_COMPONENTS
            )
        ).where(parts.c.at >= start, parts.c.at < end)
    ).one()
    totals = {name: _int(value) for name, value in zip(PROFIT_COMPONENTS, row, strict=True)}
    return _profit(totals, len(unknown))


def daily_profit(session: Session, first: date) -> dict[date, dict[str, int]]:
    expenses, _ = _expenses(session, first, _today(session))
    parts = _profit_parts(expenses)
    day = cast(func.timezone("Asia/Tehran", parts.c.at), Date)
    result: dict[date, dict[str, int]] = {}
    for when, component, amount in session.execute(
        select(day, parts.c.component, func.sum(parts.c.amount))
        .where(parts.c.at >= local_start(first))
        .group_by(day, parts.c.component)
    ).tuples():
        result.setdefault(when, dict.fromkeys(PROFIT_COMPONENTS, 0))[component] = _int(amount)
    return result


def promotional_liability(session: Session) -> int:
    signed = case(
        (JournalLine.side == "credit", JournalLine.amount_rials), else_=-JournalLine.amount_rials
    )
    return _int(
        session.scalar(
            select(func.coalesce(func.sum(signed), 0))
            .select_from(JournalLine)
            .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
            .join(WalletAccount, WalletAccount.account_id == JournalLine.account_id)
            .where(JournalEntry.status == "posted", WalletAccount.source == "promotional")
        )
    )


def dashboard(session: Session) -> Dashboard:
    at = session.scalar(select(func.now()))
    assert isinstance(at, datetime)
    today = local_date(at)
    month_start = jalali_month_start(today)
    previous_start = jalali_month_start(month_start - timedelta(days=1))
    # Same elapsed span of the previous Jalali month, capped at that month's end.
    elapsed = at - local_start(month_start)
    previous_end = min(local_start(previous_start) + elapsed, local_start(month_start))
    return Dashboard(
        generated_at=at,
        timezone="Asia/Tehran",
        calendar="jalali",
        customers=customer_counts(session, at),
        today=period(session, local_start(today), at, "today"),
        yesterday=period(
            session, local_start(today - timedelta(days=1)), local_start(today), "yesterday"
        ),
        month=period(session, local_start(month_start), at, jalali_label(month_start)),
        previous_month_same_span=period(
            session, local_start(previous_start), previous_end, jalali_label(previous_start)
        ),
        latest_settlement_at=session.scalar(select(func.max(OrderSettlement.created_at))),
        profit=ProfitStatus(
            available=True,
            policy=PROFIT_POLICY,
            vat_applied=False,
            promotional_liability_rial=promotional_liability(session),
        ),
    )


class SeriesPoint(BaseModel):
    key: str
    start: datetime
    count: int
    net_service_rial: int
    discount_rial: int
    net_revenue_rial: int
    net_cogs_rial: int
    total_cost_rial: int
    net_profit_rial: int
    certain: bool


class Series(BaseModel):
    granularity: Literal["day", "month"]
    timezone: str
    points: list[SeriesPoint]
    generated_at: datetime


def sales_series(session: Session, granularity: Literal["day", "month"], length: int) -> Series:
    at = session.scalar(select(func.now()))
    assert isinstance(at, datetime)
    today = local_date(at)
    if granularity == "day":
        length = min(max(length, 1), MAX_SERIES_DAYS)
        starts = [today - timedelta(days=offset) for offset in range(length - 1, -1, -1)]
        first = starts[0]
    else:
        length = min(max(length, 1), MAX_SERIES_MONTHS)
        starts = [jalali_month_start(today)]
        while len(starts) < length:
            starts.insert(0, jalali_month_start(starts[0] - timedelta(days=1)))
        first = starts[0]
    local_day = cast(func.timezone("Asia/Tehran", OrderSettlement.created_at), Date)
    daily = {
        day: (_int(count), _int(net), _int(discount))
        for day, count, net, discount in session.execute(
            select(
                local_day,
                func.count(),
                func.coalesce(func.sum(ServiceOrder.service_amount_rial), 0),
                func.coalesce(func.sum(ServiceOrder.discount_amount_rial), 0),
            )
            .join(ServiceOrder, ServiceOrder.id == OrderSettlement.order_id)
            .where(OrderSettlement.created_at >= local_start(first))
            .group_by(local_day)
        ).tuples()
    }
    profits = daily_profit(session, first)
    points = []
    for index, start in enumerate(starts):
        end = starts[index + 1] if index + 1 < len(starts) else today + timedelta(days=1)
        if granularity == "month":
            end = min(end, next_jalali_month(start))
        totals = [0, 0, 0]
        components = dict.fromkeys(PROFIT_COMPONENTS, 0)
        day = start
        while day < end:
            for slot, value in enumerate(daily.get(day, (0, 0, 0))):
                totals[slot] += value
            for name, value in profits.get(day, {}).items():
                components[name] += value
            day += timedelta(days=1)
        profit = _profit(components)
        points.append(
            SeriesPoint(
                key=start.isoformat() if granularity == "day" else jalali_label(start),
                start=local_start(start),
                count=totals[0],
                net_service_rial=totals[1],
                discount_rial=totals[2],
                net_revenue_rial=profit.net_revenue_rial,
                net_cogs_rial=profit.net_cogs_rial,
                total_cost_rial=profit.total_cost_rial,
                net_profit_rial=profit.net_profit_rial,
                certain=profit.certain,
            )
        )
    return Series(granularity=granularity, timezone="Asia/Tehran", points=points, generated_at=at)


class TopCustomer(BaseModel):
    rank: int
    user_id: UUID
    telegram_id: int | None
    username: str | None
    orders: int
    gross_service_rial: int
    refunded_rial: int
    net_spend_rial: int
    last_settled_at: datetime


class TopCustomers(BaseModel):
    items: list[TopCustomer]
    page: int
    page_size: int
    total: int
    period: str


def _refunded_by_order() -> Select[tuple[UUID, int]]:
    return select(
        RefundCase.order_id.label("order_id"),
        (RefundCase.cash_rial + RefundCase.promo_rial + RefundCase.bank_rial).label("refunded"),
    ).where(RefundCase.state.in_(APPROVED_REFUND))


def top_customers(
    session: Session,
    *,
    period_key: Literal["all", "month", "30d"],
    page: int,
    page_size: int,
) -> TopCustomers:
    at = session.scalar(select(func.now()))
    assert isinstance(at, datetime)
    window: ColumnElement[bool] = true()
    if period_key == "month":
        window = OrderSettlement.created_at >= local_start(jalali_month_start(local_date(at)))
    elif period_key == "30d":
        window = OrderSettlement.created_at >= local_start(local_date(at) - timedelta(days=29))
    refunds = _refunded_by_order().subquery()
    refunded = func.coalesce(func.sum(refunds.c.refunded), 0)
    gross = func.sum(ServiceOrder.service_amount_rial)
    net = (gross - refunded).label("net")
    grouped = (
        select(
            ServiceOrder.purchaser_user_id.label("user_id"),
            func.count().filter(refunds.c.order_id.is_(None)).label("orders"),
            gross.label("gross"),
            refunded.label("refunded"),
            net,
            func.max(OrderSettlement.created_at).label("last_at"),
        )
        .join(OrderSettlement, OrderSettlement.order_id == ServiceOrder.id)
        .outerjoin(refunds, refunds.c.order_id == ServiceOrder.id)
        .where(window)
        .group_by(ServiceOrder.purchaser_user_id)
        .subquery()
    )
    positive = grouped.c.net > 0
    total = _int(session.scalar(select(func.count()).select_from(grouped).where(positive)))
    rows = session.execute(
        select(grouped, TelegramIdentity.telegram_id, TelegramIdentity.username)
        .outerjoin(TelegramIdentity, TelegramIdentity.user_id == grouped.c.user_id)
        .where(positive)
        .order_by(grouped.c.net.desc(), grouped.c.user_id)
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()
    return TopCustomers(
        items=[
            TopCustomer(
                rank=(page - 1) * page_size + index + 1,
                user_id=row.user_id,
                telegram_id=row.telegram_id,
                username=row.username,
                orders=_int(row.orders),
                gross_service_rial=_int(row.gross),
                refunded_rial=_int(row.refunded),
                net_spend_rial=_int(row.net),
                last_settled_at=row.last_at,
            )
            for index, row in enumerate(rows)
        ],
        page=page,
        page_size=page_size,
        total=total,
        period=period_key,
    )


# ------------------------------------------------------------------ report registry

ColumnKind = Literal["text", "int", "money", "datetime", "date", "bool", "enum", "id"]


@dataclass(frozen=True)
class Column:
    key: str
    label: str
    kind: ColumnKind
    labels: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ReportFilters:
    date_from: date | None = None
    date_to: date | None = None
    kind: str | None = None
    state: str | None = None

    def window(self, column: Any) -> ColumnElement[bool]:
        conditions: list[ColumnElement[bool]] = []
        if self.date_from is not None:
            conditions.append(column >= local_start(self.date_from))
        if self.date_to is not None:
            conditions.append(column < local_start(self.date_to + timedelta(days=1)))
        return and_(true(), *conditions)

    def as_json(self) -> dict[str, object]:
        return {
            "date_from": self.date_from.isoformat() if self.date_from else None,
            "date_to": self.date_to.isoformat() if self.date_to else None,
            "kind": self.kind,
            "state": self.state,
        }


@dataclass(frozen=True)
class ReportSpec:
    key: str
    title: str
    # Every listed permission must be held with GLOBAL scope (reports are never object-scoped).
    permissions: tuple[PermissionCode, ...]
    columns: tuple[Column, ...]
    build: Callable[[Session, ReportFilters], Rows]
    kinds: frozenset[str] = frozenset()
    states: frozenset[str] = frozenset()
    date_note: str = ""


ORDER_KIND = {"purchase": "خرید", "renewal": "تمدید"}
PRICE_POLICY = {"catalog_version": "قیمت عادی", "reseller_price": "قیمت نماینده"}
REFUND_STATE = {
    "PENDING_REVIEW": "در انتظار بررسی",
    "REJECTED": "ردشده",
    "BANK_PAYOUT_PENDING": "در انتظار واریز بانکی",
    "COMPLETED": "انجام‌شده",
}
REFUND_CATEGORY = {"ORDINARY": "عادی", "SERVICE_NOT_DELIVERED": "تحویل‌نشده"}
SUB_STATE = {
    "provisioning": "در حال ساخت",
    "on_hold": "در انتظار اولین اتصال",
    "active": "فعال",
    "expired": "منقضی",
    "disabled": "غیرفعال",
    "error": "خطا",
}
SUB_KIND = {"paid": "پولی", "trial": "تست"}
TICKET_CATEGORY = {"payment": "پرداخت", "service": "سرویس", "technical": "فنی", "other": "سایر"}
TICKET_STATUS = {"open": "باز", "closed": "بسته"}
TICKET_PRIORITY = {"normal": "عادی", "high": "فوری"}
AUDIENCE = {"all": "همه", "buyers": "خریداران"}


def _sales(session: Session, filters: ReportFilters) -> Rows:
    buyer = aliased(TelegramIdentity)
    refund = aliased(RefundCase)
    query = (
        select(
            OrderSettlement.created_at,
            ServiceOrder.id,
            ServiceOrder.kind,
            ServiceOrder.purchaser_user_id != ServiceOrder.beneficiary_user_id,
            buyer.telegram_id,
            buyer.username,
            Product.name,
            ServiceOrder.price_policy,
            ServiceOrder.selling_price_rial,
            ServiceOrder.discount_amount_rial,
            ServiceOrder.service_amount_rial,
            OrderFunding.cash_contribution_rial,
            OrderFunding.promotional_contribution_rial,
            OrderFunding.bank_base_remainder_rial,
            PaymentAllocation.uplift_rial,
            _cogs(ServiceOrder),
            refund.state,
        )
        .select_from(OrderSettlement)
        .join(ServiceOrder, ServiceOrder.id == OrderSettlement.order_id)
        .join(Product, Product.id == ServiceOrder.product_id)
        .outerjoin(buyer, buyer.user_id == ServiceOrder.purchaser_user_id)
        .outerjoin(OrderFunding, OrderFunding.order_id == ServiceOrder.id)
        .outerjoin(PaymentAllocation, PaymentAllocation.order_id == ServiceOrder.id)
        .outerjoin(refund, refund.order_id == ServiceOrder.id)
        .where(filters.window(OrderSettlement.created_at))
        .order_by(OrderSettlement.created_at.desc(), ServiceOrder.id)
    )
    if filters.kind:
        query = query.where(ServiceOrder.kind == filters.kind)
    return query


def _customers(session: Session, filters: ReportFilters) -> Rows:
    refunds = _refunded_by_order().subquery()
    spend = (
        select(
            ServiceOrder.purchaser_user_id.label("user_id"),
            func.count().filter(refunds.c.order_id.is_(None)).label("orders"),
            (
                func.sum(ServiceOrder.service_amount_rial)
                - func.coalesce(func.sum(refunds.c.refunded), 0)
            ).label("net"),
            func.max(OrderSettlement.created_at).label("last_at"),
        )
        .join(OrderSettlement, OrderSettlement.order_id == ServiceOrder.id)
        .outerjoin(refunds, refunds.c.order_id == ServiceOrder.id)
        .group_by(ServiceOrder.purchaser_user_id)
        .subquery()
    )
    blocked = exists().where(CustomerBlock.user_id == User.id, CustomerBlock.blocked.is_(True))
    query = (
        select(
            TelegramIdentity.created_at,
            TelegramIdentity.telegram_id,
            TelegramIdentity.username,
            User.is_active,
            blocked,
            func.coalesce(spend.c.orders, 0),
            func.coalesce(spend.c.net, 0),
            spend.c.last_at,
        )
        .select_from(TelegramIdentity)
        .join(User, User.id == TelegramIdentity.user_id)
        .outerjoin(spend, spend.c.user_id == User.id)
        .where(filters.window(TelegramIdentity.created_at))
        .order_by(TelegramIdentity.created_at.desc(), TelegramIdentity.telegram_id)
    )
    if filters.state == "buyers":
        query = query.where(spend.c.user_id.is_not(None))
    elif filters.state == "blocked":
        query = query.where(blocked)
    return query


def _refunds(session: Session, filters: ReportFilters) -> Rows:
    query = (
        select(
            RefundCase.created_at,
            RefundCase.decided_at,
            RefundCase.id,
            RefundCase.order_id,
            TelegramIdentity.telegram_id,
            RefundCase.category,
            RefundCase.state,
            RefundCase.cash_rial,
            RefundCase.promo_rial,
            RefundCase.bank_rial,
        )
        .outerjoin(TelegramIdentity, TelegramIdentity.user_id == RefundCase.user_id)
        .where(filters.window(RefundCase.created_at))
        .order_by(RefundCase.created_at.desc(), RefundCase.id)
    )
    if filters.state:
        query = query.where(RefundCase.state == filters.state)
    return query


def _commissions(session: Session, filters: ReportFilters) -> Rows:
    recovered = (
        select(func.coalesce(func.sum(RefundEffect.amount_rial), 0))
        .join(RefundCase, RefundCase.id == RefundEffect.refund_id)
        .where(
            RefundCase.order_id == ReferralCommission.order_id,
            RefundEffect.kind == "referral_recovered",
        )
        .scalar_subquery()
    )
    unrecovered = (
        select(func.coalesce(func.sum(RefundEffect.amount_rial), 0))
        .join(RefundCase, RefundCase.id == RefundEffect.refund_id)
        .where(
            RefundCase.order_id == ReferralCommission.order_id,
            RefundEffect.kind == "referral_unrecovered",
        )
        .scalar_subquery()
    )
    return (
        select(
            ReferralCommission.created_at,
            ReferralCommission.order_id,
            TelegramIdentity.telegram_id,
            ReferralCommission.base_rial,
            ReferralCommission.amount_rial,
            recovered,
            unrecovered,
        )
        .outerjoin(TelegramIdentity, TelegramIdentity.user_id == ReferralCommission.referrer_id)
        .where(filters.window(ReferralCommission.created_at))
        .order_by(ReferralCommission.created_at.desc(), ReferralCommission.order_id)
    )


def _ledger(session: Session, filters: ReportFilters) -> Rows:
    debit = func.coalesce(
        select(func.sum(JournalLine.amount_rials))
        .where(JournalLine.entry_id == JournalEntry.id, JournalLine.side == "debit")
        .scalar_subquery(),
        0,
    )
    credit = func.coalesce(
        select(func.sum(JournalLine.amount_rials))
        .where(JournalLine.entry_id == JournalEntry.id, JournalLine.side == "credit")
        .scalar_subquery(),
        0,
    )
    lines = (
        select(func.count())
        .where(JournalLine.entry_id == JournalEntry.id)
        .correlate(JournalEntry)
        .scalar_subquery()
    )
    query = (
        select(
            JournalEntry.posted_at,
            JournalEntry.id,
            JournalEntry.description,
            JournalEntry.correction_kind,
            lines,
            debit,
            credit,
        )
        .where(JournalEntry.status == "posted", filters.window(JournalEntry.posted_at))
        .order_by(JournalEntry.posted_at.desc(), JournalEntry.id)
    )
    if filters.kind == "corrections":
        query = query.where(JournalEntry.correction_kind.is_not(None))
    return query


def _services(session: Session, filters: ReportFilters) -> Rows:
    restricted = (
        select(SubscriptionRestriction.reason)
        .where(SubscriptionRestriction.subscription_id == Subscription.id)
        .scalar_subquery()
    )
    query = (
        select(
            Subscription.created_at,
            Subscription.id,
            TelegramIdentity.telegram_id,
            Subscription.kind,
            Subscription.state,
            Subscription.activation_at,
            Subscription.expiry_at,
            restricted,
        )
        .outerjoin(TelegramIdentity, TelegramIdentity.user_id == Subscription.user_id)
        .where(filters.window(Subscription.created_at))
        .order_by(Subscription.created_at.desc(), Subscription.id)
    )
    if filters.state:
        query = query.where(Subscription.state == filters.state)
    if filters.kind:
        query = query.where(Subscription.kind == filters.kind)
    return query


def _inventory(session: Session, filters: ReportFilters) -> Rows:
    return (
        select(
            Product.name,
            ProductInventory.enabled,
            ProductInventory.count_renewals,
            ProductInventory.available,
            ProductInventory.reserved,
            ProductInventory.consumed,
        )
        .join(Product, Product.id == ProductInventory.product_id)
        .order_by(Product.name, Product.id)
    )


def _tickets(session: Session, filters: ReportFilters) -> Rows:
    # No customer identity or message content: the support report is operational only.
    query = (
        select(
            SupportTicket.created_at,
            SupportTicket.number,
            SupportTicket.category,
            SupportTicket.status,
            SupportTicket.priority,
            SupportTicket.awaiting == "admin",
            SupportTicket.assigned_admin_id.is_not(None),
            SupportTicket.last_message_at,
            SupportTicket.closed_at,
        )
        .where(filters.window(SupportTicket.created_at))
        .order_by(SupportTicket.created_at.desc(), SupportTicket.id)
    )
    if filters.state:
        query = query.where(SupportTicket.status == filters.state)
    if filters.kind:
        query = query.where(SupportTicket.category == filters.kind)
    return query


def _broadcasts(session: Session, filters: ReportFilters) -> Rows:
    return (
        select(
            BroadcastJob.created_at,
            BroadcastJob.id,
            BroadcastJob.audience,
            BroadcastJob.content_kind,
            BroadcastJob.complete,
        )
        .where(filters.window(BroadcastJob.created_at))
        .order_by(BroadcastJob.created_at.desc(), BroadcastJob.id)
    )


def _profit_statement(session: Session, filters: ReportFilters) -> Rows:
    first = filters.date_from or session.scalar(select(func.min(BusinessExpense.starts_on)))
    expenses, _ = (
        _expenses(session, first, filters.date_to or _today(session)) if first else ([], set())
    )
    parts = _profit_parts(expenses)
    day = cast(func.timezone("Asia/Tehran", parts.c.at), Date)

    def total(name: str) -> ColumnElement[Any]:
        return func.coalesce(func.sum(parts.c.amount).filter(parts.c.component == name), 0)

    net = (
        total("revenue")
        - total("refunds")
        - total("cogs")
        + total("cogs_reversed")
        - total("commission")
        + total("commission_recovered")
        - total("credit_expense")
        - total("fixed_expense")
        - total("one_time_expense")
    )
    return (
        select(
            day,
            total("revenue"),
            total("refunds"),
            total("cogs"),
            total("cogs_reversed"),
            total("cogs_covered"),
            total("commission"),
            total("commission_recovered"),
            total("credit_expense"),
            total("fixed_expense"),
            total("one_time_expense"),
            net,
            total("unknown_expense"),
            total("uncosted"),
            and_(total("unknown_expense") == 0, total("uncosted") == 0),
        )
        .where(filters.window(parts.c.at))
        .group_by(day)
        .order_by(day.desc())
    )


EXPENSE_KIND = {"monthly": "ماهانه", "one_time": "یک‌باره"}


def _expense_list(session: Session, filters: ReportFilters) -> Rows:
    expense = BusinessExpense
    # Expenses that count in the chosen days: a monthly one overlaps them, a one-time one is in.
    last_day = func.coalesce(
        expense.ends_on, case((expense.kind == "one_time", expense.starts_on), else_=date.max)
    )
    target = func.coalesce(
        ProviderConnection.name, Product.name, expense.server_name, literal("کل کسب‌وکار")
    )
    query = (
        select(
            expense.starts_on,
            expense.ends_on,
            expense.title,
            expense.kind,
            expense.amount_rial,
            target,
            expense.includes_traffic,
            expense.note,
        )
        .outerjoin(ProviderConnection, ProviderConnection.id == expense.provider_connection_id)
        .outerjoin(Product, Product.id == expense.product_id)
        .order_by(expense.starts_on.desc(), expense.id)
    )
    if filters.date_from is not None:
        query = query.where(last_day >= filters.date_from)
    if filters.date_to is not None:
        query = query.where(expense.starts_on <= filters.date_to)
    if filters.kind:
        query = query.where(expense.kind == filters.kind)
    return query


def _audit(session: Session, filters: ReportFilters) -> Rows:
    actor = aliased(TelegramIdentity)
    query = (
        select(
            AdminAuditLog.created_at,
            AdminAuditLog.action,
            case(
                (AdminAuditLog.actor_admin_id.is_not(None), literal("admin")),
                (AdminAuditLog.actor_user_id.is_not(None), literal("customer")),
                else_=literal("system"),
            ),
            actor.username,
            AdminAuditLog.target_type,
            func.left(func.replace(cast(AdminAuditLog.target_id, Text), "-", ""), 8),
        )
        .outerjoin(Admin, Admin.id == AdminAuditLog.actor_admin_id)
        .outerjoin(actor, actor.user_id == Admin.user_id)
        .where(filters.window(AdminAuditLog.created_at))
        .order_by(AdminAuditLog.created_at.desc(), AdminAuditLog.id.desc())
    )
    if filters.kind:
        query = query.where(AdminAuditLog.action == filters.kind)
    return query


SALES_COLUMNS = (
    Column("settled_at", "زمان تسویه", "datetime"),
    Column("order_id", "شناسهٔ سفارش", "id"),
    Column("kind", "نوع", "enum", ORDER_KIND),
    Column("gift", "هدیه", "bool"),
    Column("purchaser_telegram_id", "شناسهٔ تلگرام خریدار", "int"),
    Column("purchaser_username", "نام کاربری خریدار", "text"),
    Column("product", "پلن", "text"),
    Column("price_policy", "نوع قیمت", "enum", PRICE_POLICY),
    Column("selling_price_rial", "قیمت فهرست (ریال)", "money"),
    Column("discount_rial", "تخفیف (ریال)", "money"),
    Column("net_service_rial", "مبلغ خالص سرویس (ریال)", "money"),
    Column("wallet_cash_rial", "سهم کیف پول نقدی (ریال)", "money"),
    Column("promotional_rial", "سهم اعتبار هدیه (ریال)", "money"),
    Column("bank_rial", "سهم پرداخت بانکی (ریال)", "money"),
    Column("uplift_rial", "افزایش یکتای پرداخت — جدا از فروش (ریال)", "money"),
    Column("cogs_rial", "هزینهٔ حجم تازهٔ خریداری‌شده (ریال)", "money"),
    Column("refund_state", "وضعیت بازپرداخت", "enum", REFUND_STATE),
)

PROFIT_COLUMNS = (
    Column("day", "روز (تهران)", "date"),
    Column("revenue_rial", "درآمد شناسایی‌شده پس از تخفیف (ریال)", "money"),
    Column("refunds_rial", "بازپرداخت تأییدشده (ریال)", "money"),
    Column("cogs_rial", "هزینهٔ حجم فروخته‌شده (ریال)", "money"),
    Column("cogs_reversed_rial", "برگشت هزینهٔ سرویس تحویل‌نشده (ریال)", "money"),
    Column("cogs_covered_rial", "هزینهٔ حجمِ داخل هزینهٔ ثابت — کسر نشده (ریال)", "money"),
    Column("commission_rial", "پورسانت معرفی (ریال)", "money"),
    Column("commission_recovered_rial", "پورسانت برگشتی (ریال)", "money"),
    Column("credit_expense_rial", "هزینهٔ اعتبار هدیه/پاداش/دستی (ریال)", "money"),
    Column("fixed_expense_rial", "هزینهٔ ثابت ماهانه — سهم روز (ریال)", "money"),
    Column("one_time_expense_rial", "هزینهٔ یک‌باره (ریال)", "money"),
    Column("net_profit_rial", "سود خالص (ریال)", "money"),
    Column("unknown_expenses", "هزینه با مبلغ نامشخص (تعداد)", "int"),
    Column("uncosted_orders", "فروش بدون هزینهٔ حجم (تعداد)", "int"),
    Column("certain", "سود قطعی", "bool"),
)

REPORTS: dict[str, ReportSpec] = {
    spec.key: spec
    for spec in (
        ReportSpec(
            "sales",
            "فروش و تمدیدهای تسویه‌شده",
            (PermissionCode.BUSINESS_DASHBOARD_READ,),
            SALES_COLUMNS,
            _sales,
            kinds=frozenset(ORDER_KIND),
            date_note="زمان تسویه",
        ),
        ReportSpec(
            "profit",
            "سود و زیان روزانه",
            (PermissionCode.BUSINESS_DASHBOARD_READ,),
            PROFIT_COLUMNS,
            _profit_statement,
            date_note="روز شناسایی (تهران)",
        ),
        ReportSpec(
            "expenses",
            "هزینه‌های ثبت‌شده",
            (PermissionCode.BUSINESS_DASHBOARD_READ,),
            (
                Column("starts_on", "شروع / تاریخ", "date"),
                Column("ends_on", "پایان", "date"),
                Column("title", "عنوان", "text"),
                Column("kind", "نوع", "enum", EXPENSE_KIND),
                Column("amount_rial", "مبلغ (ریال؛ خالی = نامشخص)", "money"),
                Column("target", "مربوط به", "text"),
                Column("includes_traffic", "شامل هزینهٔ ترافیک", "bool"),
                Column("note", "توضیح", "text"),
            ),
            _expense_list,
            kinds=frozenset(EXPENSE_KIND),
            date_note="روزهای هزینه",
        ),
        ReportSpec(
            "customers",
            "مشتریان و مجموع خرید",
            (PermissionCode.BUSINESS_DASHBOARD_READ, PermissionCode.USERS_READ),
            (
                Column("registered_at", "زمان عضویت", "datetime"),
                Column("telegram_id", "شناسهٔ تلگرام", "int"),
                Column("username", "نام کاربری", "text"),
                Column("active", "حساب فعال", "bool"),
                Column("blocked", "مسدود", "bool"),
                Column("orders", "تعداد خرید تسویه‌شده (بدون بازپرداخت)", "int"),
                Column("net_spend_rial", "خرید خالص پس از بازپرداخت (ریال)", "money"),
                Column("last_settled_at", "آخرین خرید تسویه‌شده", "datetime"),
            ),
            _customers,
            states=frozenset({"buyers", "blocked"}),
            date_note="زمان عضویت",
        ),
        ReportSpec(
            "refunds",
            "بازپرداخت‌ها",
            (PermissionCode.REFUNDS_READ,),
            (
                Column("created_at", "زمان ثبت", "datetime"),
                Column("decided_at", "زمان تصمیم", "datetime"),
                Column("refund_id", "شناسهٔ پرونده", "id"),
                Column("order_id", "شناسهٔ سفارش", "id"),
                Column("telegram_id", "شناسهٔ تلگرام مشتری", "int"),
                Column("category", "دسته", "enum", REFUND_CATEGORY),
                Column("state", "وضعیت", "enum", REFUND_STATE),
                Column("cash_rial", "نقدی (ریال)", "money"),
                Column("promotional_rial", "اعتبار هدیه (ریال)", "money"),
                Column("bank_rial", "بانکی (ریال)", "money"),
            ),
            _refunds,
            states=frozenset(REFUND_STATE),
            date_note="زمان ثبت",
        ),
        ReportSpec(
            "commissions",
            "پورسانت معرفی",
            (PermissionCode.REFERRAL_READ,),
            (
                Column("created_at", "زمان ثبت", "datetime"),
                Column("order_id", "شناسهٔ سفارش", "id"),
                Column("referrer_telegram_id", "شناسهٔ تلگرام معرف", "int"),
                Column("base_rial", "مبنای پورسانت (ریال)", "money"),
                Column("amount_rial", "پورسانت (ریال)", "money"),
                Column("recovered_rial", "برگشت‌خورده در بازپرداخت (ریال)", "money"),
                Column("unrecovered_rial", "برگشت‌نشده — هزینه (ریال)", "money"),
            ),
            _commissions,
            date_note="زمان ثبت",
        ),
        ReportSpec(
            "ledger",
            "دفتر روزنامهٔ ثبت‌شده",
            (PermissionCode.WALLET_ADMIN_READ,),
            (
                Column("posted_at", "زمان ثبت قطعی", "datetime"),
                Column("entry_id", "شناسهٔ سند", "id"),
                Column("description", "شرح", "text"),
                Column(
                    "correction_kind",
                    "اصلاحیه",
                    "enum",
                    {"reversal": "برگشت", "adjustment": "تعدیل"},
                ),
                Column("lines", "تعداد سطر", "int"),
                Column("debit_rial", "جمع بدهکار (ریال)", "money"),
                Column("credit_rial", "جمع بستانکار (ریال)", "money"),
            ),
            _ledger,
            kinds=frozenset({"corrections"}),
            date_note="زمان ثبت قطعی",
        ),
        ReportSpec(
            "services",
            "سرویس‌ها",
            (PermissionCode.SUBSCRIPTIONS_READ,),
            (
                Column("created_at", "زمان ایجاد", "datetime"),
                Column("subscription_id", "شناسهٔ سرویس", "id"),
                Column("telegram_id", "شناسهٔ تلگرام مالک", "int"),
                Column("kind", "نوع", "enum", SUB_KIND),
                Column("state", "وضعیت", "enum", SUB_STATE),
                Column("activation_at", "شروع اعتبار", "datetime"),
                Column("expiry_at", "پایان اعتبار", "datetime"),
                Column(
                    "restriction",
                    "محدودیت",
                    "enum",
                    {
                        "REFUND_PENDING": "در انتظار بازپرداخت",
                        "REFUNDED": "بازپرداخت‌شده",
                        "VOLUNTARY_DELETE": "حذف‌شده",
                        "ENDED_REMOVED": "حذف خودکار پس از پایان",
                        "ROLLBACK": "بازگشت تمدید",
                    },
                ),
            ),
            _services,
            kinds=frozenset(SUB_KIND),
            states=frozenset(SUB_STATE),
            date_note="زمان ایجاد",
        ),
        ReportSpec(
            "inventory",
            "موجودی پلن‌ها",
            (PermissionCode.INVENTORY_READ,),
            (
                Column("product", "پلن", "text"),
                Column("enabled", "محدودیت موجودی فعال", "bool"),
                Column("count_renewals", "شمارش تمدید", "bool"),
                Column("available", "موجود", "int"),
                Column("reserved", "رزرو", "int"),
                Column("consumed", "مصرف‌شده", "int"),
            ),
            _inventory,
        ),
        ReportSpec(
            "tickets",
            "تیکت‌های پشتیبانی",
            (PermissionCode.SUPPORT_TICKETS_READ,),
            (
                Column("created_at", "زمان ثبت", "datetime"),
                Column("number", "شمارهٔ تیکت", "int"),
                Column("category", "دسته", "enum", TICKET_CATEGORY),
                Column("status", "وضعیت", "enum", TICKET_STATUS),
                Column("priority", "اولویت", "enum", TICKET_PRIORITY),
                Column("awaiting_admin", "منتظر پاسخ پشتیبانی", "bool"),
                Column("assigned", "واگذارشده", "bool"),
                Column("last_message_at", "آخرین پیام", "datetime"),
                Column("closed_at", "زمان بستن", "datetime"),
            ),
            _tickets,
            kinds=frozenset(TICKET_CATEGORY),
            states=frozenset(TICKET_STATUS),
            date_note="زمان ثبت",
        ),
        ReportSpec(
            "broadcasts",
            "پیام‌های همگانی",
            (PermissionCode.BROADCASTS_MANAGE,),
            (
                Column("created_at", "زمان ایجاد", "datetime"),
                Column("broadcast_id", "شناسه", "id"),
                Column("audience", "مخاطبان", "enum", AUDIENCE),
                Column(
                    "content_kind",
                    "نوع محتوا",
                    "enum",
                    {"text": "متن", "copy": "کپی پیام", "forward": "فوروارد"},
                ),
                Column("expanded", "آماده‌سازی کامل", "bool"),
            ),
            _broadcasts,
            date_note="زمان ایجاد",
        ),
        ReportSpec(
            "audit",
            "لاگ فعالیت‌ها",
            (PermissionCode.AUDIT_READ,),
            (
                Column("created_at", "زمان", "datetime"),
                Column("action", "رویداد", "text"),
                Column(
                    "actor_kind",
                    "نوع انجام‌دهنده",
                    "enum",
                    {"admin": "ادمین", "customer": "مشتری", "system": "سیستم"},
                ),
                Column("actor_username", "نام کاربری انجام‌دهنده", "text"),
                Column("target_type", "نوع هدف", "text"),
                Column("target_ref", "شناسهٔ کوتاه هدف", "text"),
            ),
            _audit,
            date_note="زمان",
        ),
    )
}


def allowed(session: Session, admin_id: UUID, spec: ReportSpec) -> bool:
    return all(
        permission_scope(session, admin_id, code) is Scope.GLOBAL for code in spec.permissions
    )


def validate_filters(spec: ReportSpec, filters: ReportFilters) -> None:
    # The audit report filters by any registered audit action instead of a fixed kind set.
    kinds = {action.value for action in AuditAction} if spec.key == "audit" else spec.kinds
    if filters.kind is not None and filters.kind not in kinds:
        raise ValueError("Unsupported report filter")
    if filters.state is not None and filters.state not in spec.states:
        raise ValueError("Unsupported report filter")
    if filters.date_from and filters.date_to and filters.date_from > filters.date_to:
        raise ValueError("Invalid date range")


def count_rows(session: Session, spec: ReportSpec, filters: ReportFilters) -> int:
    query = spec.build(session, filters).order_by(None)
    return _int(session.scalar(select(func.count()).select_from(query.subquery())))


def page_rows(
    session: Session, spec: ReportSpec, filters: ReportFilters, *, page: int, page_size: int
) -> list[dict[str, object]]:
    keys = [column.key for column in spec.columns]
    rows = session.execute(
        spec.build(session, filters).limit(page_size).offset((page - 1) * page_size)
    ).all()
    # Aggregated money arrives as exact Decimal; every amount here is a whole rial.
    return [
        {k: int(v) if isinstance(v, Decimal) else v for k, v in zip(keys, row, strict=True)}
        for row in rows
    ]


def stream_rows(
    session: Session, spec: ReportSpec, filters: ReportFilters, *, limit: int
) -> Iterator[Sequence[object]]:
    result = session.execute(
        spec.build(session, filters)
        .limit(limit)
        .execution_options(yield_per=500, stream_results=True)
    )
    for row in result:
        yield tuple(row)
