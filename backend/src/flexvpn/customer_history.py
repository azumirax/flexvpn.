"""Stage 2 (#49): a customer's own order, top-up and payment-attempt history.

Read-only: nothing here writes, quotes, reserves or calls `execute_once`. Every query is
scoped to the verified customer (orders by purchaser, top-ups by owner), so a foreign or
unknown id is indistinguishable from a missing one. Customer-visible text only: the review's
customer reason (never its internal note), no unmatched SMS, no other customer's data and no
gift recipient details.
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import literal, select, union_all
from sqlalchemy.orm import Session

from flexvpn.identity import VerifiedCustomerPrincipal, require_customer
from flexvpn.models import (
    GiftConfirmation,
    LatePaymentClaim,
    OrderFunding,
    PaidFulfillment,
    PaymentAttempt,
    PaymentReceipt,
    PaymentReview,
    Product,
    ServiceOrder,
    WalletTopup,
)

PAGE_SIZE = 8
ATTEMPT_PAGE_SIZE = 4
# Bounded pagination: a page number past this is refused, never scanned.
MAX_PAGE = 999
LIVE = ("awaiting_evidence", "evidence_submitted")
SETTLED = ("ACCEPT", "AUTO_ACCEPT")
FILTERS = ("a", "o", "t")  # all, orders, wallet top-ups


def order_kind(kind: str, purchaser: UUID, beneficiary: UUID, gift_record: bool) -> str:
    """Authoritative classification: `ServiceOrder.kind`, purchaser/beneficiary and gift rows."""
    gift = gift_record or purchaser != beneficiary
    if kind == "renewal":
        return "gift_renewal" if gift else "renewal"
    return "gift_purchase" if gift else "purchase"


@dataclass(frozen=True)
class AttemptRecord:
    id: UUID
    number: int  # 1 = the first attempt of this order or top-up
    created_at: datetime
    deadline: datetime
    amount_rial: int
    bank_name: str
    # awaiting | in_review | late_review | accepted | rejected | cash_credited | expired |
    # cancelled
    state: str
    receipt_type: str | None  # latest receipt: normal | late
    receipt_at: datetime | None
    late_claimed: bool
    reason: str | None  # customer-visible rejection reason only
    cash_credited_rial: int | None
    decided_at: datetime | None


@dataclass(frozen=True)
class HistoryItem:
    id: UUID
    source: str  # order | topup
    kind: str  # purchase | renewal | gift_purchase | gift_renewal | topup
    amount_rial: int
    created_at: datetime
    state: str


@dataclass(frozen=True)
class HistoryDetail:
    id: UUID
    source: str
    kind: str
    title: str
    status: str  # raw ServiceOrder / WalletTopup status
    state: str  # shared customer state (see `target_state`)
    amount_rial: int
    wallet_rial: int
    bonus_rial: int
    created_at: datetime
    delivery: str | None  # PaidFulfillment state for paid orders
    attempts: tuple[AttemptRecord, ...]  # newest first
    # The payment page may be reopened only for this attempt: the latest one, still live,
    # inside its window and without a receipt. Opening it creates nothing.
    open_token: str | None
    open_attempt_id: UUID | None

    @property
    def latest(self) -> AttemptRecord | None:
        return self.attempts[0] if self.attempts else None


def attempt_state(
    attempt: PaymentAttempt,
    review: PaymentReview | None,
    late_receipt: bool,
    at: datetime,
) -> str:
    decision = review.decision if review is not None else None
    if decision == "REJECT":
        return "rejected"
    if decision == "CASH_CREDIT":
        return "cash_credited"
    if decision in SETTLED or attempt.status == "accepted":
        return "accepted"
    if attempt.evidence_submitted_at is not None:
        return "in_review"
    if late_receipt:
        return "late_review"
    if attempt.status == "cancelled":
        return "cancelled"
    if attempt.status == "expired" or attempt.deadline <= at:
        return "expired"
    return "awaiting"


def _attempt_records(
    session: Session, attempts: list[PaymentAttempt], at: datetime
) -> list[AttemptRecord]:
    """Records for attempts of one target, oldest first."""
    ids = [attempt.id for attempt in attempts]
    if not ids:
        return []
    reviews = {
        review.attempt_id: review
        for review in session.scalars(
            select(PaymentReview).where(PaymentReview.attempt_id.in_(ids))
        )
    }
    receipts: dict[UUID, PaymentReceipt] = {}
    for receipt in session.scalars(
        select(PaymentReceipt)
        .where(PaymentReceipt.attempt_id.in_(ids))
        .order_by(PaymentReceipt.created_at, PaymentReceipt.id)
    ):
        receipts[receipt.attempt_id] = receipt  # keeps the latest one
    claimed = set(
        session.scalars(
            select(LatePaymentClaim.attempt_id).where(LatePaymentClaim.attempt_id.in_(ids))
        )
    )
    result = []
    for number, attempt in enumerate(attempts, start=1):
        review = reviews.get(attempt.id)
        latest_receipt = receipts.get(attempt.id)
        state = attempt_state(
            attempt,
            review,
            latest_receipt is not None and latest_receipt.submission_type == "late",
            at,
        )
        result.append(
            AttemptRecord(
                id=attempt.id,
                number=number,
                created_at=attempt.created_at,
                deadline=attempt.deadline,
                amount_rial=attempt.expected_amount_rial,
                bank_name=attempt.bank_name,
                state=state,
                receipt_type=latest_receipt.submission_type if latest_receipt else None,
                receipt_at=latest_receipt.created_at if latest_receipt else None,
                late_claimed=attempt.id in claimed,
                reason=review.customer_visible_reason()
                if review is not None and state == "rejected"
                else None,
                cash_credited_rial=review.actual_amount_rial
                if review is not None and state == "cash_credited"
                else None,
                decided_at=review.decided_at if review is not None else None,
            )
        )
    return result


def _attempts_for(session: Session, target: object) -> list[PaymentAttempt]:
    return list(
        session.scalars(
            select(PaymentAttempt)
            .where(target)  # type: ignore[arg-type]
            .order_by(PaymentAttempt.created_at, PaymentAttempt.id)
        )
    )


def target_state(
    status: str,
    source: str,
    latest: AttemptRecord | None,
    delivery: str | None = None,
) -> str:
    """One customer state for an order or top-up, shared by history, `pay-status` and `tu-st`.

    unpaid | awaiting | in_review | late_review | rejected | cash_credited | expired | paid |
    delivered | manual_review | closed | lapsed (top-up request expired)
    """
    if source == "order":
        if status == "paid":
            if delivery == "delivered":
                return "delivered"
            return "manual_review" if delivery == "manual_review" else "paid"
        if status in ("cancelled", "invalidated"):
            return "closed"
    else:
        if status == "credited":
            return "paid"
        if status == "cash_credited":
            return "cash_credited"
        if status == "cancelled":
            return "closed"
        if status == "expired":
            return "lapsed"
    if latest is None:
        return "unpaid"
    if latest.state == "accepted":
        # Settled attempt, target not yet marked paid (settlement in progress).
        return "in_review"
    if latest.state == "cancelled":
        return "expired"
    return latest.state


def _open(
    status: str, source: str, attempts: list[PaymentAttempt], latest: AttemptRecord | None
) -> PaymentAttempt | None:
    target_open = status == ("reserved" if source == "order" else "pending")
    if not target_open or latest is None or latest.state != "awaiting":
        return None
    attempt = attempts[-1]
    return attempt if attempt.status in LIVE else None


def _owned_order(session: Session, user_id: UUID, order_id: UUID) -> ServiceOrder:
    order = session.scalar(
        select(ServiceOrder).where(
            ServiceOrder.id == order_id, ServiceOrder.purchaser_user_id == user_id
        )
    )
    if order is None:
        raise LookupError("Order not found")
    return order


def _owned_topup(session: Session, user_id: UUID, topup_id: UUID) -> WalletTopup:
    topup = session.scalar(
        select(WalletTopup).where(WalletTopup.id == topup_id, WalletTopup.user_id == user_id)
    )
    if topup is None:
        raise LookupError("Top-up not found")
    return topup


def _now(session: Session) -> datetime:
    from flexvpn.sms_config import now

    return now(session)


TITLES = {
    "purchase": "خرید",
    "renewal": "تمدید",
    "gift_purchase": "خرید هدیه",
    "gift_renewal": "تمدید هدیه",
    "topup": "شارژ کیف پول",
}


def order_detail(
    session: Session, actor: VerifiedCustomerPrincipal, order_id: UUID
) -> HistoryDetail:
    user_id = require_customer(session, actor)
    order = _owned_order(session, user_id, order_id)
    at = _now(session)
    attempts = _attempts_for(session, PaymentAttempt.order_id == order.id)
    records = _attempt_records(session, attempts, at)
    latest = records[-1] if records else None
    funding = session.get(OrderFunding, order.id)
    delivery = session.get(PaidFulfillment, order.id) if order.status == "paid" else None
    kind = order_kind(
        order.kind,
        order.purchaser_user_id,
        order.beneficiary_user_id,
        session.get(GiftConfirmation, order.id) is not None,
    )
    plan = session.scalar(select(Product.name).where(Product.id == order.product_id)) or ""
    opened = _open(order.status, "order", attempts, latest)
    return HistoryDetail(
        id=order.id,
        source="order",
        kind=kind,
        title=f"{TITLES[kind]} — {plan}" if plan else TITLES[kind],
        status=order.status,
        state=target_state(
            order.status, "order", latest, delivery.state if delivery is not None else None
        ),
        amount_rial=order.service_amount_rial,
        wallet_rial=funding.cash_contribution_rial + funding.promotional_contribution_rial
        if funding is not None
        else 0,
        bonus_rial=0,
        created_at=order.created_at,
        delivery=delivery.state if delivery is not None else None,
        attempts=tuple(reversed(records)),
        open_token=opened.public_token if opened is not None else None,
        open_attempt_id=opened.id if opened is not None else None,
    )


def topup_detail(
    session: Session, actor: VerifiedCustomerPrincipal, topup_id: UUID
) -> HistoryDetail:
    user_id = require_customer(session, actor)
    topup = _owned_topup(session, user_id, topup_id)
    at = _now(session)
    attempts = _attempts_for(session, PaymentAttempt.topup_id == topup.id)
    records = _attempt_records(session, attempts, at)
    latest = records[-1] if records else None
    opened = _open(topup.status, "topup", attempts, latest)
    return HistoryDetail(
        id=topup.id,
        source="topup",
        kind="topup",
        title=TITLES["topup"],
        status=topup.status,
        state=target_state(topup.status, "topup", latest),
        amount_rial=topup.amount_rial,
        wallet_rial=0,
        bonus_rial=topup.bonus_rial,
        created_at=topup.created_at,
        delivery=None,
        attempts=tuple(reversed(records)),
        open_token=opened.public_token if opened is not None else None,
        open_attempt_id=opened.id if opened is not None else None,
    )


def history_page(
    session: Session,
    actor: VerifiedCustomerPrincipal,
    *,
    kind_filter: str = "a",
    page: int = 0,
    size: int = PAGE_SIZE,
) -> tuple[list[HistoryItem], bool]:
    """One page, newest first with a stable `(created_at, id)` order, and whether more exist."""
    if kind_filter not in FILTERS or not 0 <= page <= MAX_PAGE or not 1 <= size <= 50:
        raise ValueError("Invalid history page")
    user_id = require_customer(session, actor)
    parts = []
    if kind_filter in ("a", "o"):
        parts.append(
            select(
                ServiceOrder.id.label("id"),
                ServiceOrder.created_at.label("created_at"),
                literal("order").label("source"),
            ).where(ServiceOrder.purchaser_user_id == user_id)
        )
    if kind_filter in ("a", "t"):
        parts.append(
            select(
                WalletTopup.id.label("id"),
                WalletTopup.created_at.label("created_at"),
                literal("topup").label("source"),
            ).where(WalletTopup.user_id == user_id)
        )
    combined = (union_all(*parts) if len(parts) > 1 else parts[0]).subquery()
    rows = session.execute(
        select(combined.c.id, combined.c.source)
        .order_by(combined.c.created_at.desc(), combined.c.id.desc())
        .offset(page * size)
        .limit(size + 1)
    ).all()
    more = len(rows) > size
    rows = rows[:size]
    order_ids = [row.id for row in rows if row.source == "order"]
    topup_ids = [row.id for row in rows if row.source == "topup"]
    at = _now(session)
    orders = {
        order.id: order
        for order in session.scalars(select(ServiceOrder).where(ServiceOrder.id.in_(order_ids)))
    }
    topups = {
        topup.id: topup
        for topup in session.scalars(select(WalletTopup).where(WalletTopup.id.in_(topup_ids)))
    }
    gifts = set(
        session.scalars(
            select(GiftConfirmation.order_id).where(GiftConfirmation.order_id.in_(order_ids))
        )
    )
    deliveries = {
        item.order_id: item.state
        for item in session.scalars(
            select(PaidFulfillment).where(PaidFulfillment.order_id.in_(order_ids))
        )
    }
    latest: dict[UUID, PaymentAttempt] = {}
    for attempt in session.scalars(
        select(PaymentAttempt)
        .where(PaymentAttempt.order_id.in_(order_ids) | PaymentAttempt.topup_id.in_(topup_ids))
        .order_by(PaymentAttempt.created_at, PaymentAttempt.id)
    ):
        target = attempt.order_id or attempt.topup_id
        assert target is not None
        latest[target] = attempt
    records = {record.id: record for record in _attempt_records(session, list(latest.values()), at)}
    items = []
    for row in rows:
        newest = latest.get(row.id)
        record = records.get(newest.id) if newest is not None else None
        if row.source == "order":
            order = orders[row.id]
            kind = order_kind(
                order.kind, order.purchaser_user_id, order.beneficiary_user_id, order.id in gifts
            )
            state = target_state(order.status, "order", record, deliveries.get(order.id))
            items.append(
                HistoryItem(
                    order.id, "order", kind, order.service_amount_rial, order.created_at, state
                )
            )
        else:
            topup = topups[row.id]
            items.append(
                HistoryItem(
                    topup.id,
                    "topup",
                    "topup",
                    topup.amount_rial,
                    topup.created_at,
                    target_state(topup.status, "topup", record),
                )
            )
    return items, more
