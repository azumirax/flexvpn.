"""Phase 5-B2A Admin commerce/finance adapters over existing domains.

Reads are bounded, GLOBAL-permission views of authoritative rows. Mutations only delegate to the
existing configuration services (`payment_config`, `sms_config`); no new business rule, setting,
price precedence or settlement path is introduced here. Private transfer numbers and SMS signing
keys are write-only: staged to private storage after authorization, never returned.
"""

import hashlib
from collections.abc import Callable, Iterable
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import ColumnElement, and_, exists, func, select, true
from sqlalchemy.orm import Session, undefer

from flexvpn import payment_config, sms_config
from flexvpn.access import PermissionCode
from flexvpn.admin_auth import CurrentAdmin
from flexvpn.admin_directory import MAX_PAGE_SIZE, Page
from flexvpn.admin_management_api import Database, TelegramId
from flexvpn.admin_sessions import AdminActor, AuthenticatedAdmin, require_admin_permission
from flexvpn.bank_parsers import StructuredProfile
from flexvpn.customer_controls import list_balances
from flexvpn.idempotency import Outcome, execute_once
from flexvpn.models import (
    AcceptedPayment,
    Bank,
    BankDestination,
    BankParser,
    CustomerControlEvent,
    DiscountCode,
    DiscountPolicy,
    DiscountRedemption,
    DiscountSnapshot,
    JournalEntry,
    JournalLine,
    LatePaymentClaim,
    LedgerAccount,
    OrderFunding,
    OrderResellerQuote,
    OrderSettlement,
    PaidFulfillment,
    PaymentAttempt,
    PaymentPolicyVersion,
    PaymentReceipt,
    PaymentReview,
    Product,
    ProviderOperation,
    ReferralCommission,
    ReferralPolicy,
    ReviewSmsEvidence,
    ServiceOrder,
    SmsDestinationMapping,
    SmsDevice,
    SmsDismissal,
    SmsEvent,
    SmsPolicy,
    SmsProcessing,
    SmsSender,
    TelegramIdentity,
    WalletAccount,
    WalletHold,
    WalletTopup,
)
from flexvpn.promotions import promotional_available
from flexvpn.sms_readiness import destination_readiness, effective_mode
from flexvpn.storage import FileService, LocalPrivateStorage
from flexvpn.wallet import balance

router = APIRouter(prefix="/admin", tags=["admin finance"])
Key = Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=100)]
PageNumber = Annotated[int, Query(ge=1, le=10_000)]
PageSize = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)]


class Reference(BaseModel):
    id: UUID


class Customer(BaseModel):
    user_id: UUID
    telegram_id: int | None
    username: str | None


def _customers(session: Session, user_ids: Iterable[UUID]) -> dict[UUID, Customer]:
    ids = set(user_ids)
    found = {
        row.user_id: Customer(
            user_id=row.user_id, telegram_id=row.telegram_id, username=row.username
        )
        for row in session.scalars(
            select(TelegramIdentity).where(TelegramIdentity.user_id.in_(ids))
        )
    }
    return {
        user_id: found.get(user_id, Customer(user_id=user_id, telegram_id=None, username=None))
        for user_id in ids
    }


def _bounds(page: int, page_size: int) -> tuple[int, int]:
    return max(page, 1), min(max(page_size, 1), MAX_PAGE_SIZE)


def _files(request: Request) -> FileService:
    return FileService(
        request.app.state.database_engine,
        LocalPrivateStorage(request.app.state.settings.private_storage_root),
    )


# ------------------------------------------------------------------ orders and attempts


class OrderSummary(BaseModel):
    id: UUID
    kind: str
    gift: bool
    status: str
    purchaser: Customer
    product_name: str
    selling_price_rial: int
    price_policy: str
    discount_amount_rial: int
    service_amount_rial: int
    created_at: datetime
    latest_attempt_status: str | None
    settled: bool
    fulfillment_state: str | None = None
    fulfillment_problem_at: datetime | None = None


# "delayed" is a pending delivery that already hit a problem (same rule as the operations
# overview); the other values are the stored PaidFulfillment states.
FulfillmentFilter = Literal["pending", "delayed", "manual_review", "delivered"]


def fulfillment_condition(fulfillment: FulfillmentFilter) -> ColumnElement[bool]:
    """Orders whose delivery matches the filter; shared with the Telegram problem queue."""
    delivery = [PaidFulfillment.order_id == ServiceOrder.id]
    if fulfillment == "delayed":
        delivery += [
            PaidFulfillment.state == "pending",
            PaidFulfillment.first_problem_at.is_not(None),
        ]
    else:
        delivery.append(PaidFulfillment.state == fulfillment)
    return select(PaidFulfillment.order_id).where(*delivery).exists()


@router.get("/orders")
def list_orders(
    session: Database,
    actor: CurrentAdmin,
    page: PageNumber = 1,
    page_size: PageSize = 25,
    status: Literal["pending", "reserved", "paid", "cancelled", "invalidated"] | None = None,
    kind: Literal["purchase", "renewal"] | None = None,
    user_id: UUID | None = None,
    fulfillment: FulfillmentFilter | None = None,
) -> Page[OrderSummary]:
    require_admin_permission(session, actor, PermissionCode.ORDERS_READ)
    page, page_size = _bounds(page, page_size)
    conditions: list[ColumnElement[bool]] = [true()]
    if status:
        conditions.append(ServiceOrder.status == status)
    if kind:
        conditions.append(ServiceOrder.kind == kind)
    if user_id:
        conditions.append(ServiceOrder.purchaser_user_id == user_id)
    if fulfillment:
        conditions.append(fulfillment_condition(fulfillment))
    where = and_(*conditions)
    total = session.scalar(select(func.count()).select_from(ServiceOrder).where(where)) or 0
    rows = list(
        session.execute(
            select(ServiceOrder, Product.name)
            .join(Product, Product.id == ServiceOrder.product_id)
            .where(where)
            .order_by(ServiceOrder.created_at.desc(), ServiceOrder.id)
            .limit(page_size)
            .offset((page - 1) * page_size)
        ).tuples()
    )
    ids = [order.id for order, _ in rows]
    latest: dict[UUID, str] = {}
    for order_id, attempt_status in session.execute(
        select(PaymentAttempt.order_id, PaymentAttempt.status)
        .where(PaymentAttempt.order_id.in_(ids))
        .order_by(PaymentAttempt.order_id, PaymentAttempt.created_at)
    ).tuples():
        if order_id is not None:
            latest[order_id] = attempt_status
    settled = set(
        session.scalars(select(OrderSettlement.order_id).where(OrderSettlement.order_id.in_(ids)))
    )
    people = _customers(session, (order.purchaser_user_id for order, _ in rows))
    deliveries = {
        row.order_id: row
        for row in session.scalars(select(PaidFulfillment).where(PaidFulfillment.order_id.in_(ids)))
    }
    return Page(
        items=[
            OrderSummary(
                id=order.id,
                kind=order.kind,
                gift=order.purchaser_user_id != order.beneficiary_user_id,
                status=order.status,
                purchaser=people[order.purchaser_user_id],
                product_name=name,
                selling_price_rial=order.selling_price_rial,
                price_policy=order.price_policy,
                discount_amount_rial=order.discount_amount_rial,
                service_amount_rial=order.service_amount_rial,
                created_at=order.created_at,
                latest_attempt_status=latest.get(order.id),
                settled=order.id in settled,
                fulfillment_state=deliveries[order.id].state if order.id in deliveries else None,
                fulfillment_problem_at=deliveries[order.id].first_problem_at
                if order.id in deliveries
                else None,
            )
            for order, name in rows
        ],
        page=page,
        page_size=page_size,
        total=total,
    )


@router.get("/orders/{order_id}")
def order_detail(order_id: UUID, session: Database, actor: CurrentAdmin) -> dict[str, object]:
    require_admin_permission(session, actor, PermissionCode.ORDERS_READ)
    order = session.get(ServiceOrder, order_id)
    if order is None:
        raise LookupError("Order not found")
    product = session.get(Product, order.product_id)
    funding = session.get(OrderFunding, order_id)
    settlement = session.get(OrderSettlement, order_id)
    fulfillment = session.get(PaidFulfillment, order_id)
    subscription_id = order.target_subscription_id
    if subscription_id is None and fulfillment and fulfillment.operation_id:
        operation = session.get(ProviderOperation, fulfillment.operation_id)
        subscription_id = operation.subscription_id if operation else None
    discount = (
        session.get(DiscountSnapshot, order.discount_snapshot_id)
        if order.discount_snapshot_id
        else None
    )
    discount_code = None
    if discount is not None:
        redemption = session.get(DiscountRedemption, order_id)
        code = session.get(DiscountCode, redemption.code_id) if redemption else None
        if code is None:
            policy = session.get(DiscountPolicy, discount.policy_id)
            code = session.get(DiscountCode, policy.code_id) if policy else None
        discount_code = code.code if code else None
    attempts = list(
        session.scalars(
            select(PaymentAttempt)
            .where(PaymentAttempt.order_id == order_id)
            .order_by(PaymentAttempt.created_at)
        )
    )
    attempt_ids = [a.id for a in attempts]
    policies = {
        p.id: p
        for p in session.scalars(
            select(PaymentPolicyVersion).where(
                PaymentPolicyVersion.id.in_({a.policy_version_id for a in attempts})
            )
        )
    }
    reviews = {
        r.attempt_id: r
        for r in session.scalars(
            select(PaymentReview).where(PaymentReview.attempt_id.in_(attempt_ids))
        )
    }
    claims = {
        c.attempt_id: c
        for c in session.scalars(
            select(LatePaymentClaim).where(LatePaymentClaim.attempt_id.in_(attempt_ids))
        )
    }
    receipts: dict[UUID, int] = dict(
        session.execute(
            select(PaymentReceipt.attempt_id, func.count())
            .where(PaymentReceipt.attempt_id.in_(attempt_ids))
            .group_by(PaymentReceipt.attempt_id)
        )
        .tuples()
        .all()
    )
    payment = (
        session.get(AcceptedPayment, settlement.payment_id)
        if settlement and settlement.payment_id
        else None
    )
    holds = session.scalars(
        select(WalletHold).where(WalletHold.order_id == order_id).order_by(WalletHold.created_at)
    )
    people = _customers(session, {order.purchaser_user_id, order.beneficiary_user_id})
    return {
        "id": order.id,
        "kind": order.kind,
        "status": order.status,
        "purchaser": people[order.purchaser_user_id],
        "beneficiary": people[order.beneficiary_user_id],
        "product_id": order.product_id,
        "product_name": product.name if product else None,
        "product_version_id": order.product_version_id,
        "traffic_bytes": order.traffic_bytes,
        "duration_days": order.duration_days,
        "selling_price_rial": order.selling_price_rial,
        "price_policy": order.price_policy,
        "reseller_price_id": session.scalar(
            select(OrderResellerQuote.reseller_price_id).where(
                OrderResellerQuote.order_id == order_id
            )
        ),
        "discount_amount_rial": order.discount_amount_rial,
        "discount_code": discount_code,
        "service_amount_rial": order.service_amount_rial,
        "target_subscription_id": order.target_subscription_id,
        "subscription_id": subscription_id,
        "created_at": order.created_at,
        "closed_at": order.closed_at,
        "funding": {
            "mode": funding.mode,
            "cash_rial": funding.cash_contribution_rial,
            "promotional_rial": funding.promotional_contribution_rial,
            "bank_base_rial": funding.bank_base_remainder_rial,
        }
        if funding
        else None,
        "holds": [
            {"source": h.source, "amount_rial": h.amount_rial, "status": h.status} for h in holds
        ],
        "attempts": [
            {
                "id": a.id,
                "status": a.status,
                "bank_name": a.bank_name,
                "destination_id": a.destination_id,
                "destination_kind": a.destination_kind,
                "base_remainder_rial": a.base_remainder_rial,
                "uplift_rial": a.uplift_rial,
                "expected_amount_rial": a.expected_amount_rial,
                "created_at": a.created_at,
                "deadline": a.deadline,
                "sms_grace_seconds": policies[a.policy_version_id].sms_grace_seconds,
                "late_window_seconds": policies[a.policy_version_id].late_window_seconds,
                "evidence_submitted_at": a.evidence_submitted_at,
                "closed_at": a.closed_at,
                "receipt_count": receipts.get(a.id, 0),
                "late_claim_at": claims[a.id].created_at if a.id in claims else None,
                "review_id": reviews[a.id].id if a.id in reviews else None,
                "review_decision": reviews[a.id].decision if a.id in reviews else None,
            }
            for a in attempts
        ],
        "settlement": {
            "created_at": settlement.created_at,
            "journal_entry_id": settlement.journal_entry_id,
            "payment": {
                "id": payment.id,
                "amount_rial": payment.amount_rial,
                "purpose": payment.purpose,
                "provenance": payment.provenance,
                "journal_entry_id": payment.journal_entry_id,
            }
            if payment
            else None,
        }
        if settlement
        else None,
        "fulfillment": {
            "state": fulfillment.state,
            "first_problem_at": fulfillment.first_problem_at,
        }
        if fulfillment
        else None,
    }


# ------------------------------------------------------------------ payment reviews


class ReviewSummary(BaseModel):
    id: UUID
    attempt_id: UUID
    order_id: UUID | None
    topup_id: UUID | None = None
    purpose: str = "order"
    customer: Customer
    expected_amount_rial: int
    bank_name: str
    reasons: list[str]
    created_at: datetime
    decision: str | None
    decided_at: datetime | None
    receipt_count: int
    sms_count: int


@router.get("/payments/reviews")
def list_reviews(
    session: Database,
    actor: CurrentAdmin,
    state: Literal["pending", "decided"] = "pending",
    page: PageNumber = 1,
    page_size: PageSize = 25,
) -> Page[ReviewSummary]:
    sms_config.authorize(session, actor, PermissionCode.PAYMENT_REVIEW_READ)
    page, page_size = _bounds(page, page_size)
    pending = state == "pending"
    where = PaymentReview.decision.is_(None) if pending else PaymentReview.decision.is_not(None)
    total = session.scalar(select(func.count()).select_from(PaymentReview).where(where)) or 0
    order = (
        (PaymentReview.created_at, PaymentReview.id)
        if pending
        else (PaymentReview.decided_at.desc(), PaymentReview.id)
    )
    rows = list(
        session.execute(
            select(
                PaymentReview,
                PaymentAttempt,
                func.coalesce(ServiceOrder.purchaser_user_id, WalletTopup.user_id),
            )
            .join(PaymentAttempt, PaymentAttempt.id == PaymentReview.attempt_id)
            .outerjoin(ServiceOrder, ServiceOrder.id == PaymentAttempt.order_id)
            .outerjoin(WalletTopup, WalletTopup.id == PaymentAttempt.topup_id)
            .where(where)
            .order_by(*order)
            .limit(page_size)
            .offset((page - 1) * page_size)
        ).tuples()
    )
    attempt_ids = [attempt.id for _, attempt, _ in rows]
    review_ids = [review.id for review, _, _ in rows]
    receipts = dict(
        session.execute(
            select(PaymentReceipt.attempt_id, func.count())
            .where(PaymentReceipt.attempt_id.in_(attempt_ids))
            .group_by(PaymentReceipt.attempt_id)
        )
        .tuples()
        .all()
    )
    sms = dict(
        session.execute(
            select(ReviewSmsEvidence.review_id, func.count())
            .where(ReviewSmsEvidence.review_id.in_(review_ids))
            .group_by(ReviewSmsEvidence.review_id)
        )
        .tuples()
        .all()
    )
    people = _customers(session, (user for _, _, user in rows))
    return Page(
        items=[
            ReviewSummary(
                id=review.id,
                attempt_id=attempt.id,
                order_id=attempt.order_id,
                topup_id=attempt.topup_id,
                purpose="topup" if attempt.topup_id else "order",
                customer=people[user],
                expected_amount_rial=attempt.expected_amount_rial,
                bank_name=attempt.bank_name,
                reasons=review.reasons,
                created_at=review.created_at,
                decision=review.decision,
                decided_at=review.decided_at,
                receipt_count=receipts.get(attempt.id, 0),
                sms_count=sms.get(review.id, 0),
            )
            for review, attempt, user in rows
        ],
        page=page,
        page_size=page_size,
        total=total,
    )


# ------------------------------------------------------------------ banks, destinations, policy


def _masked(files: FileService, file_id: UUID, kind: str) -> dict[str, object]:
    try:
        details = payment_config.read_transfer_details(files, file_id)
    except (LookupError, ValueError, OSError):
        return {"recipient_name": None, "number_masked": None, "format_valid": None}
    number = details.number.get_secret_value()
    return {
        "recipient_name": details.recipient_name,
        "number_masked": f"•••• {number[-4:]}",
        # Read-only diagnostic for destinations saved before kind-aware validation (A2).
        "format_valid": payment_config.destination_format_valid(kind, number),
    }


@router.get("/payments/banks")
def banks(
    request: Request,
    session: Database,
    actor: CurrentAdmin,
    include_archived: bool = False,
) -> list[dict[str, object]]:
    require_admin_permission(session, actor, PermissionCode.PAYMENTS_MANAGE)
    files = _files(request)
    parsers = {p.bank_id: p for p in session.scalars(select(BankParser))}
    # #42: SMS readiness from configuration only, shown apart from the card's own state.
    manual_mode = sms_config.policy(session).verification_mode != "SMS_ASSISTED"
    readiness = destination_readiness(session)
    routes = payment_config.destination_routes(session)
    destinations: dict[UUID, list[dict[str, object]]] = {}
    # Issue #78: archived cards appear only through the archive filter.
    query = select(BankDestination).options(undefer(BankDestination.archived_at))
    if not include_archived:
        query = query.where(BankDestination.archived_at.is_(None))
    for d in session.scalars(
        query.order_by(BankDestination.priority, BankDestination.created_at, BankDestination.id)
    ):
        ready = readiness[d.id]
        destinations.setdefault(d.bank_id, []).append(
            {
                "id": d.id,
                "kind": d.kind,
                "is_active": d.is_active,
                "payment_eligible": d.payment_eligible,
                "priority": d.priority,
                "created_at": d.created_at,
                "sms_ready": ready.ready and not manual_mode,
                "sms_reasons": (["MANUAL_MODE"] if manual_mode else []) + ready.reasons,
                "sms_mappings": len(ready.mapping_ids),
                # G1: a replaced card stays visible for history and links to its successor.
                "replaced_by": routes.get(d.id, {}).get("replaced_by"),
                "replaces": routes.get(d.id, {}).get("replaces"),
                "archived_at": d.archived_at,
                **_masked(files, d.details_file_id, d.kind),
            }
        )
    result: list[dict[str, object]] = []
    for bank in session.scalars(select(Bank).order_by(Bank.name, Bank.id)):
        parser = parsers.get(bank.id)
        result.append(
            {
                "id": bank.id,
                "key": bank.key,
                "name": bank.name,
                "icon_asset_id": bank.icon_asset_id,
                "is_active": bank.is_active,
                "parser": {
                    "parser_key": parser.parser_key,
                    "version": parser.version,
                    "mode": parser.mode,
                    "suspended": parser.suspended,
                    "profile": parser.profile,
                    "activated_at": parser.activated_at,
                    "archived_at": parser.archived_at,
                }
                if parser
                else None,
                "destinations": destinations.get(bank.id, []),
            }
        )
    return result


@router.get("/payments/parsers")
def parsers(session: Database, actor: CurrentAdmin) -> list[dict[str, object]]:
    """Bank parser state and destination identities for SMS operators (no transfer details)."""
    sms_config.authorize(session, actor, PermissionCode.SMS_READ)
    parsers = {p.bank_id: p for p in session.scalars(select(BankParser))}
    destinations: dict[UUID, list[dict[str, object]]] = {}
    # A mapping picker: archived and replaced cards are never offered as a target.
    for d in session.scalars(
        select(BankDestination)
        .where(BankDestination.archived_at.is_(None), BankDestination.replaced_at.is_(None))
        .order_by(BankDestination.priority, BankDestination.created_at)
    ):
        destinations.setdefault(d.bank_id, []).append(
            {"id": d.id, "kind": d.kind, "is_active": d.is_active, "created_at": d.created_at}
        )
    return [
        {
            "id": bank.id,
            "name": bank.name,
            "is_active": bank.is_active,
            "parser": {
                "parser_key": p.parser_key,
                "mode": p.mode,
                "suspended": p.suspended,
                "profile": p.profile,
                "activated_at": p.activated_at,
                "archived_at": p.archived_at,
            }
            if (p := parsers.get(bank.id))
            else None,
            "destinations": destinations.get(bank.id, []),
        }
        for bank in session.scalars(select(Bank).order_by(Bank.name, Bank.id))
    ]


def _once(
    session: Session,
    actor: AuthenticatedAdmin,
    scope: str,
    key: str,
    request: dict[str, object],
    result_type: str,
    effect: Callable[[], UUID],
) -> UUID:
    return execute_once(
        session,
        scope=f"{scope}.{actor.admin_id}",
        key=key,
        request=request,
        effect=lambda: Outcome(result_type, effect()),
    ).result_id


@router.post("/payments/banks", response_model=Reference)
def create_bank(
    data: payment_config.BankInput, key: Key, session: Database, actor: CurrentAdmin
) -> Reference:
    return Reference(
        id=_once(
            session,
            actor,
            "payment.bank.create",
            key,
            data.model_dump(mode="json"),
            "bank",
            lambda: payment_config.save_bank(session, actor, data),
        )
    )


@router.post("/payments/banks/{bank_id}", response_model=Reference)
def update_bank(
    bank_id: UUID, data: payment_config.BankInput, session: Database, actor: CurrentAdmin
) -> Reference:
    return Reference(id=payment_config.save_bank(session, actor, data, bank_id=bank_id))


class SmsFormatInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    parser_key: Literal["mellat", "tejarat", "structured"]
    profile: StructuredProfile | None = None


def _sms_format(
    session: Session, actor: AuthenticatedAdmin, bank_id: UUID, data: SmsFormatInput | None
) -> None:
    if data is not None:
        sms_config.set_bank_sms_format(
            session, actor, bank_id, parser_key=data.parser_key, profile=data.profile
        )


class DestinationInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    bank_id: UUID
    # Owner decision (P5 Part 3): new payment destinations are bank cards only.
    kind: Literal["card"] = "card"
    recipient_name: str = Field(min_length=1, max_length=200)
    number: SecretStr
    priority: int = Field(default=0, strict=True, ge=0, le=10_000)
    # The bank's SMS structure, set with the card (owner decision 2026-12-02).
    sms_format: SmsFormatInput | None = None


@router.post("/payments/destinations", response_model=Reference)
def create_destination(
    data: DestinationInput, key: Key, request: Request, session: Database, actor: CurrentAdmin
) -> Reference:
    # Authorize before private bytes are staged; the number itself never enters the request
    # fingerprint, logs or responses.
    require_admin_permission(session, actor, PermissionCode.PAYMENTS_MANAGE)
    # Kind-aware format before anything is staged; the code (not the number) is returned.
    try:
        number = payment_config.normalize_destination_number(
            data.kind, data.number.get_secret_value()
        )
    except ValueError as error:
        # A machine code such as card_format/card_checksum; never the number itself.
        raise HTTPException(409, str(error)) from None
    details = payment_config.TransferDetails(
        recipient_name=data.recipient_name, number=SecretStr(number)
    )
    files = _files(request)
    digest = hashlib.sha256(number.encode()).hexdigest()

    def effect() -> UUID:
        _sms_format(session, actor, data.bank_id, data.sms_format)
        file_id = payment_config.store_transfer_details(files, details)
        return payment_config.create_destination(
            session,
            actor,
            bank_id=data.bank_id,
            kind=data.kind,
            details_file_id=file_id,
            files=files,
            priority=data.priority,
        )

    return Reference(
        id=_once(
            session,
            actor,
            "payment.destination.create",
            key,
            {
                "bank_id": str(data.bank_id),
                "kind": data.kind,
                "recipient_name": data.recipient_name,
                "number": digest,
                "priority": data.priority,
                "sms_format": data.sms_format.model_dump(mode="json") if data.sms_format else None,
            },
            "destination",
            effect,
        )
    )


class DestinationState(BaseModel):
    model_config = ConfigDict(extra="forbid")
    is_active: bool = Field(strict=True)
    payment_eligible: bool = Field(strict=True)
    priority: int = Field(strict=True, ge=0, le=10_000)
    # The state the admin's screen showed (#43): a concurrent edit is refused as "stale".
    expected_is_active: bool = Field(strict=True)
    expected_payment_eligible: bool = Field(strict=True)
    expected_priority: int = Field(strict=True, ge=0, le=10_000)


@router.post("/payments/destinations/{destination_id}/state", status_code=204)
def destination_state(
    destination_id: UUID, data: DestinationState, session: Database, actor: CurrentAdmin
) -> None:
    payment_config.set_destination_state(
        session,
        actor,
        destination_id,
        is_active=data.is_active,
        payment_eligible=data.payment_eligible,
        priority=data.priority,
        expected=(data.expected_is_active, data.expected_payment_eligible, data.expected_priority),
    )


class DestinationDetailsInput(BaseModel):
    """G1: correct the holder name; the stored number is reused and never sent again."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    recipient_name: str = Field(min_length=1, max_length=200)
    expected_recipient_name: str = Field(min_length=1, max_length=200)
    reason: str = Field(min_length=1, max_length=1000)


@router.post("/payments/destinations/{destination_id}/details", response_model=Reference)
def correct_destination(
    destination_id: UUID,
    data: DestinationDetailsInput,
    key: Key,
    request: Request,
    session: Database,
    actor: CurrentAdmin,
) -> Reference:
    require_admin_permission(session, actor, PermissionCode.PAYMENTS_MANAGE)
    files = _files(request)
    return Reference(
        id=_once(
            session,
            actor,
            "payment.destination.correct",
            key,
            {"destination_id": str(destination_id), **data.model_dump(mode="json")},
            "payment_route_change",
            lambda: payment_config.correct_destination_details(
                session,
                actor,
                destination_id,
                files=files,
                recipient_name=data.recipient_name,
                expected_recipient_name=data.expected_recipient_name,
                reason=data.reason,
            ),
        )
    )


class DestinationReplaceInput(BaseModel):
    """G1: replace a card whose number changed. The new number is validated like a new card."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    number: SecretStr
    # None keeps the current holder name / bank.
    recipient_name: str | None = Field(default=None, min_length=1, max_length=200)
    bank_id: UUID | None = None
    move_mappings: bool = Field(strict=True)
    reason: str = Field(min_length=1, max_length=1000)
    sms_format: SmsFormatInput | None = None


@router.post("/payments/destinations/{destination_id}/replace", response_model=Reference)
def replace_destination(
    destination_id: UUID,
    data: DestinationReplaceInput,
    key: Key,
    request: Request,
    session: Database,
    actor: CurrentAdmin,
) -> Reference:
    require_admin_permission(session, actor, PermissionCode.PAYMENTS_MANAGE)
    try:
        number = payment_config.normalize_destination_number("card", data.number.get_secret_value())
    except ValueError as error:
        raise HTTPException(409, str(error)) from None
    files = _files(request)
    digest = hashlib.sha256(number.encode()).hexdigest()

    def effect() -> UUID:
        old = session.get(BankDestination, destination_id)
        if old is None:
            raise LookupError("Destination not found")
        _sms_format(session, actor, data.bank_id or old.bank_id, data.sms_format)
        name = data.recipient_name
        if name is None:
            name = payment_config.read_transfer_details(files, old.details_file_id).recipient_name
        file_id = payment_config.store_transfer_details(
            files, payment_config.TransferDetails(recipient_name=name, number=SecretStr(number))
        )
        return payment_config.replace_destination(
            session,
            actor,
            destination_id,
            files=files,
            details_file_id=file_id,
            bank_id=data.bank_id,
            move_mappings=data.move_mappings,
            reason=data.reason,
        )

    return Reference(
        id=_once(
            session,
            actor,
            "payment.destination.replace",
            key,
            {
                "destination_id": str(destination_id),
                "number": digest,
                "recipient_name": data.recipient_name,
                "bank_id": str(data.bank_id) if data.bank_id else None,
                "sms_format": data.sms_format.model_dump(mode="json") if data.sms_format else None,
                "move_mappings": data.move_mappings,
                "reason": data.reason,
            },
            "destination",
            effect,
        )
    )


def _policy_view(row: PaymentPolicyVersion | None) -> dict[str, object]:
    if row is None:
        return {"id": None, "created_at": None, **payment_config.PaymentPolicyInput().model_dump()}
    return {
        "id": row.id,
        "created_at": row.created_at,
        "window_seconds": row.window_seconds,
        "sms_grace_seconds": row.sms_grace_seconds,
        "late_window_seconds": row.late_window_seconds,
        # Published only through whole-toman input, so these divide exactly.
        "initial_uplift_toman": row.initial_uplift_rial // 10,
        "step_toman": row.step_rial // 10,
        "max_uplift_toman": row.max_uplift_rial // 10,
        "receipt_max_bytes": row.receipt_max_bytes,
        "receipt_content_types": row.receipt_content_types,
    }


@router.get("/payments/policy")
def payment_policy(session: Database, actor: CurrentAdmin) -> dict[str, object]:
    require_admin_permission(session, actor, PermissionCode.PAYMENTS_MANAGE)
    return _policy_view(
        session.scalar(select(PaymentPolicyVersion).where(PaymentPolicyVersion.is_current))
    )


@router.post("/payments/policy", response_model=Reference)
def publish_payment_policy(
    data: payment_config.PaymentPolicyInput, key: Key, session: Database, actor: CurrentAdmin
) -> Reference:
    return Reference(
        id=_once(
            session,
            actor,
            "payment.policy.publish",
            key,
            data.model_dump(mode="json"),
            "payment_policy",
            lambda: payment_config.publish_policy(session, actor, data),
        )
    )


# ------------------------------------------------------------------ SMS configuration


@router.get("/payments/sms-policy")
def sms_policy(session: Database, actor: CurrentAdmin) -> dict[str, object]:
    sms_config.authorize(session, actor, PermissionCode.SMS_READ)
    row = session.scalar(select(SmsPolicy).where(SmsPolicy.is_current))
    return {"id": row.id if row else None, **sms_config.policy(session).model_dump()}


@router.post("/payments/sms-policy", response_model=Reference)
def publish_sms_policy(
    data: sms_config.SmsPolicyInput, key: Key, session: Database, actor: CurrentAdmin
) -> Reference:
    return Reference(
        id=_once(
            session,
            actor,
            "sms.policy.publish",
            key,
            data.model_dump(mode="json"),
            "sms_policy",
            lambda: sms_config.publish_sms_policy(session, actor, data),
        )
    )


class DeviceInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    external_id: str = Field(min_length=1, max_length=200)
    label: str = Field(min_length=1, max_length=200)
    signing_key: SecretStr
    enabled: bool = Field(default=True, strict=True)


class DeviceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    label: str = Field(min_length=1, max_length=200)
    enabled: bool = Field(strict=True)
    signing_key: SecretStr | None = None


@router.post("/payments/devices", response_model=Reference)
def create_device(
    data: DeviceInput, key: Key, request: Request, session: Database, actor: CurrentAdmin
) -> Reference:
    sms_config.authorize(session, actor, PermissionCode.SMS_MANAGE)
    files = _files(request)

    def effect() -> UUID:
        file_id = sms_config.store_signing_key(files, data.signing_key)
        return sms_config.save_device(
            session,
            actor,
            external_id=data.external_id,
            label=data.label,
            signing_key_file_id=file_id,
            enabled=data.enabled,
        )

    return Reference(
        id=_once(
            session,
            actor,
            "sms.device.create",
            key,
            {"external_id": data.external_id, "label": data.label, "enabled": data.enabled},
            "sms_device",
            effect,
        )
    )


@router.post("/payments/devices/{device_id}", response_model=Reference)
def update_device(
    device_id: UUID,
    data: DeviceUpdate,
    request: Request,
    session: Database,
    actor: CurrentAdmin,
) -> Reference:
    sms_config.authorize(session, actor, PermissionCode.SMS_MANAGE)
    device = session.get(SmsDevice, device_id)
    if device is None:
        raise LookupError("Device not found")
    file_id = (
        sms_config.store_signing_key(_files(request), data.signing_key)
        if data.signing_key is not None
        else device.signing_key_file_id
    )
    return Reference(
        id=sms_config.save_device(
            session,
            actor,
            external_id=device.external_id,
            label=data.label,
            signing_key_file_id=file_id,
            enabled=data.enabled,
            device_id=device_id,
        )
    )


@router.get("/payments/senders")
def senders(session: Database, actor: CurrentAdmin) -> list[dict[str, object]]:
    sms_config.authorize(session, actor, PermissionCode.SMS_READ)
    return [
        {
            "id": s.id,
            "identity": s.identity,
            "bank_id": s.bank_id,
            "is_test": s.is_test,
            "enabled": s.enabled,
        }
        for s in session.scalars(select(SmsSender).order_by(SmsSender.identity))
    ]


class SenderInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    sender: str = Field(min_length=1, max_length=200)
    bank_id: UUID
    is_test: bool = Field(strict=True)
    enabled: bool = Field(default=True, strict=True)


@router.post("/payments/senders", response_model=Reference)
def save_sender(data: SenderInput, session: Database, actor: CurrentAdmin) -> Reference:
    return Reference(id=sms_config.configure_sender(session, actor, **data.model_dump()))


class ParserInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    parser_key: Literal["mellat", "tejarat", "structured"]
    mode: Literal["OFF", "SHADOW", "AUTO"]
    profile: StructuredProfile | None = None
    recover: bool = Field(default=False, strict=True)


@router.post("/payments/banks/{bank_id}/parser", status_code=204)
def save_parser(bank_id: UUID, data: ParserInput, session: Database, actor: CurrentAdmin) -> None:
    if session.get(Bank, bank_id) is None:
        sms_config.authorize(session, actor, PermissionCode.PARSERS_MANAGE)
        raise LookupError("Bank not found")
    sms_config.configure_parser(
        session,
        actor,
        bank_id,
        parser_key=data.parser_key,
        mode=data.mode,
        profile=data.profile,
        recover=data.recover,
    )


class MappingInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    destination_id: UUID
    device_id: UUID
    sim_number: int = Field(strict=True, ge=1, le=16)
    account: SecretStr
    enabled: bool = Field(default=True, strict=True)


@router.post("/payments/mappings", response_model=Reference)
def save_mapping(data: MappingInput, session: Database, actor: CurrentAdmin) -> Reference:
    sms_config.authorize(session, actor, PermissionCode.SMS_MANAGE)
    if session.get(BankDestination, data.destination_id) is None or (
        session.get(SmsDevice, data.device_id) is None
    ):
        raise LookupError("Destination or device not found")
    return Reference(id=sms_config.map_destination(session, actor, **data.model_dump()))


@router.get("/payments/mappings")
def list_mappings(
    request: Request, session: Database, actor: CurrentAdmin, include_archived: bool = False
) -> list[dict[str, object]]:
    """Every SMS mapping, enabled or not, identified by masked card digits; never a hash.

    Issue #78: a mapping that is archived, or whose card or phone is archived, appears only
    through the archive filter (`include_archived`), e.g. to move it off an archived card."""
    sms_config.authorize(session, actor, PermissionCode.SMS_READ)
    files = _files(request)
    query = (
        select(SmsDestinationMapping, SmsDevice, BankDestination, Bank)
        .options(
            undefer(SmsDestinationMapping.archived_at),
            undefer(SmsDevice.archived_at),
            undefer(BankDestination.archived_at),
            undefer(BankDestination.replaced_at),
        )
        .join(SmsDevice, SmsDevice.id == SmsDestinationMapping.device_id)
        .join(BankDestination, BankDestination.id == SmsDestinationMapping.destination_id)
        .join(Bank, Bank.id == BankDestination.bank_id)
        .order_by(SmsDevice.label, SmsDestinationMapping.sim_number, SmsDestinationMapping.id)
    )
    if not include_archived:
        query = query.where(
            SmsDestinationMapping.archived_at.is_(None),
            SmsDevice.archived_at.is_(None),
            BankDestination.archived_at.is_(None),
        )
    rows = session.execute(query).all()
    # Two enabled mappings receiving the same account on one SIM make credits ambiguous.
    shared: dict[tuple[UUID, int, str], int] = {}
    for mapping, *_ in rows:
        if mapping.enabled:
            slot = (mapping.device_id, mapping.sim_number, mapping.account_hash)
            shared[slot] = shared.get(slot, 0) + 1
    settings = sms_config.policy(session)
    parsers = {p.bank_id: p for p in session.scalars(select(BankParser))}
    masks: dict[UUID, object] = {}
    result: list[dict[str, object]] = []
    for mapping, device, destination, bank in rows:
        if destination.id not in masks:
            masks[destination.id] = _masked(files, destination.details_file_id, destination.kind)[
                "number_masked"
            ]
        slot = (mapping.device_id, mapping.sim_number, mapping.account_hash)
        parser = parsers.get(bank.id)
        # Same configuration-only rule as the device view; a disabled mapping never matches.
        effective = effective_mode(
            settings, mapping_enabled=mapping.enabled, device_enabled=device.enabled, parser=parser
        )
        result.append(
            {
                "id": mapping.id,
                "enabled": mapping.enabled,
                "device_id": device.id,
                "device_label": device.label,
                "sim_number": mapping.sim_number,
                "destination_id": destination.id,
                "destination_kind": destination.kind,
                "number_masked": masks[destination.id],
                "bank_name": bank.name,
                "destination_active": destination.is_active,
                "payment_eligible": destination.payment_eligible,
                "ambiguous": mapping.enabled and shared.get(slot, 0) > 1,
                "effective_mode": effective,
                "device_id_archived": device.archived_at is not None,
                "destination_archived": destination.archived_at is not None,
                "destination_replaced": destination.replaced_at is not None,
                "bank_id": bank.id,
                "archived_at": mapping.archived_at,
            }
        )
    return result


class MappingStateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = Field(strict=True)
    expected_enabled: bool = Field(strict=True)


@router.post("/payments/mappings/{mapping_id}/state", status_code=204)
def mapping_state(
    mapping_id: UUID, data: MappingStateInput, session: Database, actor: CurrentAdmin
) -> None:
    sms_config.set_mapping_state(session, actor, mapping_id, **data.model_dump())


class MappingCopyInput(BaseModel):
    """G2: copy or move a mapping with its stored account hash (no account digits)."""

    model_config = ConfigDict(extra="forbid")
    device_id: UUID
    sim_number: int = Field(strict=True, ge=1, le=16)
    destination_id: UUID
    move: bool = Field(strict=True)
    expected_enabled: bool = Field(strict=True)
    reason: str = Field(min_length=1, max_length=1000)


@router.post("/payments/mappings/{mapping_id}/copy", response_model=Reference)
def copy_mapping(
    mapping_id: UUID, data: MappingCopyInput, key: Key, session: Database, actor: CurrentAdmin
) -> Reference:
    sms_config.authorize(session, actor, PermissionCode.SMS_MANAGE)
    return Reference(
        id=_once(
            session,
            actor,
            "sms.mapping.copy",
            key,
            {"mapping_id": str(mapping_id), **data.model_dump(mode="json")},
            "sms_mapping",
            lambda: sms_config.copy_mapping(session, actor, mapping_id, **data.model_dump()),
        )
    )


# ------------------------------------------- Issue #78 (spec §6.4): delete, archive, restore


class RemoveInput(BaseModel):
    """The outcome the admin was shown; any other outcome now is refused as ``stale``."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    expected_outcome: Literal["delete", "archive"]
    reason: str = Field(min_length=1, max_length=1000)


class RestoreInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    reason: str = Field(min_length=1, max_length=1000)


class DeviceRestoreInput(BaseModel):
    """R3: an archived phone comes back only with a new signing key (never shown again)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    signing_key: SecretStr
    label: str | None = Field(default=None, min_length=1, max_length=200)
    reason: str = Field(min_length=1, max_length=1000)


def _removed(
    session: Session,
    actor: AuthenticatedAdmin,
    scope: str,
    key: str,
    identity: UUID,
    data: RemoveInput,
    remove: Callable[[], str],
) -> dict[str, object]:
    outcome = execute_once(
        session,
        scope=f"{scope}.{actor.admin_id}",
        key=key,
        request={"id": str(identity), **data.model_dump(mode="json")},
        effect=lambda: Outcome(f"removal.{remove()}", identity),
    )
    return {"id": identity, "outcome": outcome.result_type.removeprefix("removal.")}


@router.get("/payments/destinations/{destination_id}/removal")
def destination_removal(
    destination_id: UUID, session: Database, actor: CurrentAdmin
) -> dict[str, object]:
    require_admin_permission(session, actor, PermissionCode.PAYMENTS_MANAGE)
    return payment_config.destination_removal_plan(session, destination_id).view()


@router.post("/payments/destinations/{destination_id}/remove")
def remove_destination(
    destination_id: UUID,
    data: RemoveInput,
    key: Key,
    request: Request,
    session: Database,
    actor: CurrentAdmin,
) -> dict[str, object]:
    require_admin_permission(session, actor, PermissionCode.PAYMENTS_MANAGE)
    files = _files(request)
    return _removed(
        session,
        actor,
        "payment.destination.remove",
        key,
        destination_id,
        data,
        lambda: payment_config.remove_destination(
            session,
            actor,
            destination_id,
            expected_outcome=data.expected_outcome,
            reason=data.reason,
            files=files,
        ),
    )


@router.post("/payments/destinations/{destination_id}/restore", response_model=Reference)
def restore_destination(
    destination_id: UUID, data: RestoreInput, key: Key, session: Database, actor: CurrentAdmin
) -> Reference:
    def effect() -> UUID:
        payment_config.restore_destination(session, actor, destination_id, reason=data.reason)
        return destination_id

    return Reference(
        id=_once(
            session,
            actor,
            "payment.destination.restore",
            key,
            {"id": str(destination_id), **data.model_dump(mode="json")},
            "destination",
            effect,
        )
    )


@router.get("/payments/devices/{device_id}/removal")
def device_removal(device_id: UUID, session: Database, actor: CurrentAdmin) -> dict[str, object]:
    sms_config.authorize(session, actor, PermissionCode.SMS_MANAGE)
    return sms_config.device_removal_plan(session, device_id).view()


@router.post("/payments/devices/{device_id}/remove")
def remove_device(
    device_id: UUID,
    data: RemoveInput,
    key: Key,
    request: Request,
    session: Database,
    actor: CurrentAdmin,
) -> dict[str, object]:
    sms_config.authorize(session, actor, PermissionCode.SMS_MANAGE)
    files = _files(request)
    return _removed(
        session,
        actor,
        "sms.device.remove",
        key,
        device_id,
        data,
        lambda: sms_config.remove_device(
            session,
            actor,
            device_id,
            expected_outcome=data.expected_outcome,
            reason=data.reason,
            files=files,
        ),
    )


@router.post("/payments/devices/{device_id}/restore", response_model=Reference)
def restore_device(
    device_id: UUID,
    data: DeviceRestoreInput,
    key: Key,
    request: Request,
    session: Database,
    actor: CurrentAdmin,
) -> Reference:
    sms_config.authorize(session, actor, PermissionCode.SMS_MANAGE)
    files = _files(request)
    # The key never enters the request fingerprint, logs or responses; only its digest.
    digest = hashlib.sha256(data.signing_key.get_secret_value().encode()).hexdigest()

    def effect() -> UUID:
        file_id = sms_config.store_signing_key(files, data.signing_key)
        sms_config.restore_device(
            session,
            actor,
            device_id,
            signing_key_file_id=file_id,
            label=data.label,
            reason=data.reason,
            files=files,
        )
        return device_id

    return Reference(
        id=_once(
            session,
            actor,
            "sms.device.restore",
            key,
            {"id": str(device_id), "key": digest, "label": data.label, "reason": data.reason},
            "sms_device",
            effect,
        )
    )


@router.get("/payments/banks/{bank_id}/parser/removal")
def parser_removal(bank_id: UUID, session: Database, actor: CurrentAdmin) -> dict[str, object]:
    sms_config.authorize(session, actor, PermissionCode.PARSERS_MANAGE)
    return sms_config.parser_removal_plan(session, bank_id).view()


@router.post("/payments/banks/{bank_id}/parser/remove")
def remove_parser(
    bank_id: UUID, data: RemoveInput, key: Key, session: Database, actor: CurrentAdmin
) -> dict[str, object]:
    sms_config.authorize(session, actor, PermissionCode.PARSERS_MANAGE)
    return _removed(
        session,
        actor,
        "sms.parser.remove",
        key,
        bank_id,
        data,
        lambda: sms_config.remove_parser(
            session, actor, bank_id, expected_outcome=data.expected_outcome, reason=data.reason
        ),
    )


@router.get("/payments/mappings/{mapping_id}/removal")
def mapping_removal(mapping_id: UUID, session: Database, actor: CurrentAdmin) -> dict[str, object]:
    sms_config.authorize(session, actor, PermissionCode.SMS_MANAGE)
    return sms_config.mapping_removal_plan(session, mapping_id).view()


@router.post("/payments/mappings/{mapping_id}/remove")
def remove_mapping(
    mapping_id: UUID, data: RemoveInput, key: Key, session: Database, actor: CurrentAdmin
) -> dict[str, object]:
    sms_config.authorize(session, actor, PermissionCode.SMS_MANAGE)
    return _removed(
        session,
        actor,
        "sms.mapping.remove",
        key,
        mapping_id,
        data,
        lambda: sms_config.remove_mapping(
            session, actor, mapping_id, expected_outcome=data.expected_outcome, reason=data.reason
        ),
    )


class SmsSummary(BaseModel):
    id: UUID
    device_label: str
    sender: str | None
    is_test: bool
    mode: str
    device_received_at: datetime | None
    ingested_at: datetime
    category: str | None
    amount_rial: int | None
    outcome: str
    reasons: list[str]
    removable: bool  # no financial or review link and not a real deposit (owner 2026-12-02)


@router.get("/payments/sms")
def list_sms(
    session: Database,
    actor: CurrentAdmin,
    page: PageNumber = 1,
    page_size: PageSize = 25,
    outcome: Annotated[str | None, Query(pattern=r"^[A-Z_]{1,40}$")] = None,
    kind: Literal["production", "test"] | None = None,
) -> Page[SmsSummary]:
    """Received SMS evidence and its interpretation; raw bodies stay private."""
    sms_config.authorize(session, actor, PermissionCode.SMS_READ)
    page, page_size = _bounds(page, page_size)
    conditions: list[ColumnElement[bool]] = [
        SmsEvent.event_type == "sms:received",
        ~exists().where(SmsDismissal.event_id == SmsEvent.id),
    ]
    if kind:
        conditions.append(SmsEvent.is_test.is_(kind == "test"))
    if outcome == "PENDING":
        conditions.append(SmsProcessing.event_id.is_(None))
    elif outcome:
        conditions.append(SmsProcessing.outcome == outcome)
    from flexvpn.sms_reconciliation import dismissable

    base = (
        select(SmsEvent, SmsProcessing, SmsDevice.label, dismissable().label("removable"))
        .join(SmsDevice, SmsDevice.id == SmsEvent.device_id)
        .outerjoin(SmsProcessing, SmsProcessing.event_id == SmsEvent.id)
        .where(and_(*conditions))
    )
    total = session.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = session.execute(
        base.order_by(SmsEvent.received_at.desc(), SmsEvent.id)
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).tuples()
    return Page(
        items=[
            SmsSummary(
                id=event.id,
                device_label=label,
                sender=event.sender,
                is_test=event.is_test,
                mode=event.mode_at_ingest,
                device_received_at=event.device_received_at,
                ingested_at=event.received_at,
                category=result.category if result else None,
                amount_rial=result.amount_rial if result else None,
                outcome=result.outcome if result else "PENDING",
                reasons=result.reasons if result else [],
                removable=bool(removable),
            )
            for event, result, label, removable in rows
        ],
        page=page,
        page_size=page_size,
        total=total,
    )


class SmsDismissInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_ids: list[UUID] = Field(min_length=1, max_length=100)


@router.post("/payments/sms/dismiss")
def dismiss_sms(data: SmsDismissInput, session: Database, actor: CurrentAdmin) -> dict[str, int]:
    """Remove SMS without any financial or review link from the lists; others stay."""
    from flexvpn.sms_reconciliation import dismiss_sms as dismiss

    removed = dismiss(session, actor, data.event_ids)
    return {"removed": removed, "kept": len(set(data.event_ids)) - removed}


# ------------------------------------------------- bank credits without a matching invoice


@router.get("/payments/unmatched-credits")
def unmatched_credits(
    request: Request,
    session: Database,
    actor: CurrentAdmin,
    page: PageNumber = 1,
    page_size: PageSize = 25,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    bank_id: UUID | None = None,
    destination_id: UUID | None = None,
    amount_toman: Annotated[int | None, Query(gt=0, le=(2**63 - 1) // 10)] = None,
    status: Literal["all", "open", "reviewed", "reconciled", "settled"] = "all",
) -> dict[str, object]:
    """«واریزهای بدون سفارش»: genuine credits no exact-amount invoice can own (#41)."""
    from flexvpn.sms_reconciliation import UnmatchedFilters, list_unmatched

    page, page_size = _bounds(page, page_size)
    items, total = list_unmatched(
        session,
        actor,
        UnmatchedFilters(
            received_from=date_from,
            received_to=date_to,
            bank_id=bank_id,
            destination_id=destination_id,
            amount_toman=amount_toman,
            status=status,
        ),
        page=page,
        page_size=page_size,
    )
    files = _files(request)
    masks: dict[UUID, object] = {}
    for item in items:
        destination = item["destination_id"]
        if isinstance(destination, UUID) and destination not in masks:
            row = session.get(BankDestination, destination)
            masks[destination] = (
                _masked(files, row.details_file_id, row.kind)["number_masked"] if row else None
            )
        item["number_masked"] = masks.get(destination) if isinstance(destination, UUID) else None
    return {"items": items, "page": page, "page_size": page_size, "total": total}


@router.get("/payments/unmatched-credits/customer")
def unmatched_credit_customer(
    session: Database, actor: CurrentAdmin, telegram_id: TelegramId
) -> dict[str, object]:
    """Identify the customer for a reconciliation by Telegram ID (shown back for confirmation)."""
    from flexvpn.sms_reconciliation import resolve_customer

    return resolve_customer(session, actor, telegram_id)


def _credit_conflict(error: ValueError) -> HTTPException:
    from flexvpn.idempotency import IdempotencyConflict, OperationInProgress

    code = getattr(error, "code", None)
    return HTTPException(
        409,
        code
        if isinstance(code, str)
        else "idempotency_conflict"
        if isinstance(error, IdempotencyConflict)
        else "in_progress"
        if isinstance(error, OperationInProgress)
        else "unavailable",
    )


class CreditNoteInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = Field(min_length=3, max_length=2000)
    reviewed: bool = Field(default=False, strict=True)


@router.post("/payments/unmatched-credits/{event_id}/notes", response_model=Reference)
def unmatched_credit_note(
    event_id: UUID, data: CreditNoteInput, session: Database, actor: CurrentAdmin
) -> Reference:
    from flexvpn.sms_reconciliation import NoteInput, ReconciliationConflict, add_note

    try:
        return Reference(id=add_note(session, actor, event_id, NoteInput(**data.model_dump())))
    except ReconciliationConflict as error:
        raise _credit_conflict(error) from None


class CreditReconcileInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: UUID
    amount_rial: int = Field(strict=True, gt=0, le=2**63 - 1)
    bank_verified: bool = Field(strict=True)
    reason: str = Field(min_length=10, max_length=2000)
    bank_reference: str | None = Field(default=None, min_length=1, max_length=200)


@router.post("/payments/unmatched-credits/{event_id}/reconcile", response_model=Reference)
def unmatched_credit_reconcile(
    event_id: UUID,
    data: CreditReconcileInput,
    session: Database,
    actor: CurrentAdmin,
    idempotency_key: Annotated[str | None, Header(max_length=200)] = None,
) -> Reference:
    """Credit a bank-verified unmatched deposit to one customer's CASH wallet, once."""
    from flexvpn.sms_reconciliation import ReconciliationInput, reconcile_credit

    if not idempotency_key:
        raise HTTPException(400, "Idempotency-Key required")
    try:
        identity = reconcile_credit(
            session,
            actor,
            event_id,
            ReconciliationInput(**data.model_dump()),
            key=idempotency_key,
        )
    except ValueError as error:
        # Machine codes only; never another customer's or payment's details.
        raise _credit_conflict(error) from None
    return Reference(id=identity)


# ------------------------------------------------------------------ wallets


@router.get("/wallets")
def wallets(
    session: Database,
    actor: CurrentAdmin,
    after: UUID | None = None,
    search: Annotated[str | None, Query(max_length=64, pattern=r"^@?[A-Za-z0-9_]*$")] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 25,
) -> list[dict[str, object]]:
    rows = list_balances(
        session, actor, after=after, search=(search or "").lstrip("@") or None, limit=limit
    )
    people = _customers(session, (row.user_id for row in rows))
    return [{**row.model_dump(), "customer": people[row.user_id]} for row in rows]


@router.get("/wallets/resolve")
def wallet_owner(
    session: Database,
    actor: CurrentAdmin,
    telegram_id: Annotated[int, Query(gt=0, le=2**63 - 1)],
) -> Customer:
    """Exact numeric Telegram ID lookup for opening a wallet; usernames are never resolved."""
    require_admin_permission(session, actor, PermissionCode.WALLET_ADMIN_READ)
    identity = session.get(TelegramIdentity, telegram_id)
    if identity is None:
        raise LookupError("Customer not found")
    return Customer(
        user_id=identity.user_id, telegram_id=identity.telegram_id, username=identity.username
    )


@router.get("/wallets/{user_id}")
def wallet_detail(user_id: UUID, session: Database, actor: CurrentAdmin) -> dict[str, object]:
    return wallet_view(session, actor, user_id)


def wallet_view(session: Session, actor: AdminActor, user_id: UUID) -> dict[str, object]:
    """Cash and promotional balances with holds and manual events; shared with Telegram."""
    require_admin_permission(session, actor, PermissionCode.WALLET_ADMIN_READ)
    if (
        session.scalar(select(TelegramIdentity.user_id).where(TelegramIdentity.user_id == user_id))
        is None
    ):
        raise LookupError("Customer not found")
    accounts = {
        w.source: w
        for w in session.scalars(select(WalletAccount).where(WalletAccount.user_id == user_id))
    }
    sources: dict[str, dict[str, int]] = {}
    for source in ("cash", "promotional"):
        wallet = accounts.get(source)
        value = balance(session, wallet) if wallet else None
        sources[source] = {
            "posted_rial": value.posted_balance_rial if value else 0,
            "held_rial": value.held_amount_rial if value else 0,
            "available_rial": value.available_balance_rial if value else 0,
        }
    # Expired grants are not spendable; mirror the customer-facing availability rule.
    sources["promotional"]["available_rial"] = min(
        sources["promotional"]["available_rial"], promotional_available(session, user_id)
    )
    reversals = {
        str(e.details.get("reverses_event_id")): e.id
        for e in session.scalars(
            select(CustomerControlEvent).where(
                CustomerControlEvent.user_id == user_id,
                CustomerControlEvent.action == "grant_reversal",
            )
        )
    }
    return {
        "customer": _customers(session, [user_id])[user_id],
        "cash": sources["cash"],
        "promotional": sources["promotional"],
        "holds": [
            {
                "order_id": h.order_id,
                "source": h.source,
                "amount_rial": h.amount_rial,
                "created_at": h.created_at,
            }
            for h in session.scalars(
                select(WalletHold)
                .where(WalletHold.user_id == user_id, WalletHold.status == "active")
                .order_by(WalletHold.created_at)
            )
        ],
        "events": [
            {
                "id": e.id,
                "action": e.action,
                "reason": e.reason,
                "details": e.details,
                "actor_admin_id": e.actor_admin_id,
                "created_at": e.created_at,
                # G5: the reversal event of a manual grant, if it was reversed.
                "reversed_by_event_id": reversals.get(str(e.id)),
            }
            for e in session.scalars(
                select(CustomerControlEvent)
                .where(
                    CustomerControlEvent.user_id == user_id,
                    CustomerControlEvent.action.in_(
                        (
                            "cash_grant",
                            "promotional_grant",
                            "zero_cash",
                            "zero_promotional",
                            "zero_all",
                            "grant_reversal",
                        )
                    ),
                )
                .order_by(CustomerControlEvent.created_at.desc())
                .limit(50)
            )
        ],
    }


# ------------------------------------------------------------------ ledger and payments


@router.get("/finance/journal")
def journal(
    session: Database, actor: CurrentAdmin, page: PageNumber = 1, page_size: PageSize = 25
) -> Page[dict[str, object]]:
    require_admin_permission(session, actor, PermissionCode.WALLET_ADMIN_READ)
    page, page_size = _bounds(page, page_size)
    posted = JournalEntry.status == "posted"
    total = session.scalar(select(func.count()).select_from(JournalEntry).where(posted)) or 0
    amount = (
        select(func.coalesce(func.sum(JournalLine.amount_rials), 0))
        .where(JournalLine.entry_id == JournalEntry.id, JournalLine.side == "debit")
        .scalar_subquery()
    )
    rows = session.execute(
        select(JournalEntry, amount)
        .where(posted)
        .order_by(JournalEntry.posted_at.desc(), JournalEntry.id)
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).tuples()
    return Page(
        items=[
            {
                "id": entry.id,
                "description": entry.description,
                "business_reference": entry.business_reference,
                "correction_kind": entry.correction_kind,
                "corrects_entry_id": entry.corrects_entry_id,
                "posted_at": entry.posted_at,
                "amount_rial": int(total_rial),
            }
            for entry, total_rial in rows
        ],
        page=page,
        page_size=page_size,
        total=total,
    )


@router.get("/finance/journal/{entry_id}")
def journal_entry(entry_id: UUID, session: Database, actor: CurrentAdmin) -> dict[str, object]:
    require_admin_permission(session, actor, PermissionCode.WALLET_ADMIN_READ)
    entry = session.get(JournalEntry, entry_id)
    if entry is None:
        raise LookupError("Entry not found")
    return {
        "id": entry.id,
        "description": entry.description,
        "business_reference": entry.business_reference,
        "status": entry.status,
        "correction_kind": entry.correction_kind,
        "corrects_entry_id": entry.corrects_entry_id,
        "created_at": entry.created_at,
        "posted_at": entry.posted_at,
        "lines": [
            {
                "side": line.side,
                "amount_rial": line.amount_rials,
                "account_code": account.code,
                "account_name": account.name,
                "classification": account.classification,
            }
            for line, account in session.execute(
                select(JournalLine, LedgerAccount)
                .join(LedgerAccount, LedgerAccount.id == JournalLine.account_id)
                .where(JournalLine.entry_id == entry_id)
                .order_by(JournalLine.side.desc(), JournalLine.id)
            ).tuples()
        ],
    }


@router.get("/finance/payments")
def accepted_payments(
    session: Database, actor: CurrentAdmin, page: PageNumber = 1, page_size: PageSize = 25
) -> Page[dict[str, object]]:
    require_admin_permission(session, actor, PermissionCode.PAYMENT_REVIEW_READ)
    page, page_size = _bounds(page, page_size)
    total = session.scalar(select(func.count()).select_from(AcceptedPayment)) or 0
    rows = list(
        session.scalars(
            select(AcceptedPayment)
            .order_by(AcceptedPayment.created_at.desc(), AcceptedPayment.id)
            .limit(page_size)
            .offset((page - 1) * page_size)
        )
    )
    people = _customers(session, (row.user_id for row in rows))
    orders = dict(
        session.execute(
            select(OrderSettlement.payment_id, OrderSettlement.order_id).where(
                OrderSettlement.payment_id.in_([row.id for row in rows])
            )
        )
        .tuples()
        .all()
    )
    return Page(
        items=[
            {
                "id": row.id,
                "customer": people[row.user_id],
                "amount_rial": row.amount_rial,
                "purpose": row.purpose,
                "provenance": row.provenance,
                "review_id": row.review_id,
                "order_id": orders.get(row.id),
                "journal_entry_id": row.journal_entry_id,
                "created_at": row.created_at,
            }
            for row in rows
        ],
        page=page,
        page_size=page_size,
        total=total,
    )


# ------------------------------------------------------------------ discounts and referrals


@router.get("/discount-codes")
def discount_codes(session: Database, actor: CurrentAdmin) -> list[dict[str, object]]:
    require_admin_permission(session, actor, PermissionCode.DISCOUNTS_READ)
    latest = (
        select(DiscountPolicy.code_id, func.max(DiscountPolicy.created_at).label("at"))
        .group_by(DiscountPolicy.code_id)
        .subquery()
    )
    uses = dict(
        session.execute(
            select(DiscountRedemption.code_id, func.count()).group_by(DiscountRedemption.code_id)
        )
        .tuples()
        .all()
    )
    result: list[dict[str, object]] = []
    seen: set[UUID] = set()
    for code, policy in session.execute(
        select(DiscountCode, DiscountPolicy)
        .join(DiscountPolicy, DiscountPolicy.code_id == DiscountCode.id)
        .join(
            latest,
            and_(
                latest.c.code_id == DiscountPolicy.code_id, latest.c.at == DiscountPolicy.created_at
            ),
        )
        .order_by(DiscountCode.code, DiscountPolicy.id.desc())
    ).tuples():
        if code.id in seen:
            continue
        seen.add(code.id)
        result.append(
            {
                "id": code.id,
                "code": code.code,
                "enabled": code.enabled,
                "revision": code.revision,
                "settings": policy.settings,
                "updated_at": policy.created_at,
                "redemptions": uses.get(code.id, 0),
            }
        )
    return result


@router.get("/referrals/policies")
def referral_policies(session: Database, actor: CurrentAdmin) -> list[dict[str, object]]:
    require_admin_permission(session, actor, PermissionCode.REFERRAL_READ)
    return [
        {
            "id": p.id,
            "rate_bps": p.rate_bps,
            "actor_admin_id": p.actor_admin_id,
            "created_at": p.created_at,
        }
        for p in session.scalars(
            select(ReferralPolicy)
            .order_by(ReferralPolicy.created_at.desc(), ReferralPolicy.id.desc())
            .limit(50)
        )
    ]


@router.get("/referrals/commissions")
def referral_commissions(
    session: Database, actor: CurrentAdmin, page: PageNumber = 1, page_size: PageSize = 25
) -> Page[dict[str, object]]:
    require_admin_permission(session, actor, PermissionCode.REFERRAL_READ)
    page, page_size = _bounds(page, page_size)
    total = session.scalar(select(func.count()).select_from(ReferralCommission)) or 0
    rows = list(
        session.execute(
            select(ReferralCommission, ServiceOrder.purchaser_user_id, ReferralPolicy.rate_bps)
            .join(ServiceOrder, ServiceOrder.id == ReferralCommission.order_id)
            .join(ReferralPolicy, ReferralPolicy.id == ReferralCommission.policy_id)
            .order_by(ReferralCommission.created_at.desc(), ReferralCommission.order_id)
            .limit(page_size)
            .offset((page - 1) * page_size)
        ).tuples()
    )
    people = _customers(
        session, [c.referrer_id for c, _, _ in rows] + [buyer for _, buyer, _ in rows]
    )
    return Page(
        items=[
            {
                "order_id": c.order_id,
                "referrer": people[c.referrer_id],
                "buyer": people[buyer],
                "rate_bps": rate,
                "base_rial": c.base_rial,
                "amount_rial": c.amount_rial,
                "journal_entry_id": c.journal_entry_id,
                "created_at": c.created_at,
            }
            for c, buyer, rate in rows
        ],
        page=page,
        page_size=page_size,
        total=total,
    )
