"""Flex OS read-only operations adapters: Mission Control/Pulse overview and Spotlight search.

Both endpoints are narrow, bounded views over existing authoritative rows. Every section is
included only when the current session holds the matching permission (re-read per request), and
customer-owned rows honour the OWN/GLOBAL scope. Nothing here mutates state, exposes payment
evidence, bank details, balances or provider secrets, or introduces a new status model.
"""

import re
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel
from sqlalchemy import ColumnElement, Select, func, select
from sqlalchemy.orm import Session

from flexvpn import sms_config
from flexvpn.access import CustomerScope, PermissionCode, PermissionDenied, effective_access
from flexvpn.admin_auth import CurrentAdmin
from flexvpn.admin_management_api import Database
from flexvpn.models import (
    OutboxEvent,
    PaidFulfillment,
    PaymentReview,
    Product,
    ProductCategory,
    ProviderConnection,
    ProviderGroup,
    ProviderOperation,
    RefundCase,
    ServiceOrder,
    ServicePresentation,
    SmsDevice,
    SmsEvent,
    SmsProcessing,
    Subscription,
    SupportTicket,
    TelegramIdentity,
)
from flexvpn.payment_matching import device_health
from flexvpn.service_labels import shown_label

router = APIRouter(prefix="/admin", tags=["admin operations"])

# Counts are capped so a large backlog never turns a dashboard read into a full scan.
COUNT_CAP = 100
SEARCH_LIMIT = 5

# Like every /admin route, both adapters fail closed for an admin holding none of these.
OVERVIEW_PERMISSIONS = frozenset(
    {
        PermissionCode.PAYMENT_REVIEW_READ,
        PermissionCode.REFUNDS_READ,
        PermissionCode.ORDERS_READ,
        PermissionCode.SUBSCRIPTIONS_READ,
        PermissionCode.PROVIDERS_READ,
        PermissionCode.SMS_READ,
    }
)
SEARCH_PERMISSIONS = frozenset(
    {
        PermissionCode.USERS_READ,
        PermissionCode.SUBSCRIPTIONS_READ,
        PermissionCode.ORDERS_READ,
        PermissionCode.PAYMENT_REVIEW_READ,
        PermissionCode.REFUNDS_READ,
        PermissionCode.CATALOG_READ,
        PermissionCode.SUPPORT_TICKETS_READ,
    }
)


class Signal(BaseModel):
    key: str
    count: int
    capped: bool
    oldest_at: datetime | None


class SmsDevicesPulse(BaseModel):
    total: int
    health: dict[str, int]
    last_heartbeat_at: datetime | None


class ProvidersPulse(BaseModel):
    enabled_connections: int
    latest_group_verified_at: datetime | None


class OutboxPulse(BaseModel):
    pending: Signal
    failed: Signal


class Overview(BaseModel):
    observed_at: datetime
    signals: list[Signal]
    readiness: dict[str, bool] | None
    sms_devices: SmsDevicesPulse | None
    providers: ProvidersPulse | None
    outbox: OutboxPulse | None


def _signal(
    session: Session,
    key: str,
    where: list[ColumnElement[bool]],
    identity: Any,
    timestamp: Any,
) -> Signal:
    bounded = select(identity).where(*where).limit(COUNT_CAP + 1).subquery()
    count = session.scalar(select(func.count()).select_from(bounded)) or 0
    oldest = session.scalar(select(timestamp).where(*where).order_by(timestamp).limit(1))
    return Signal(key=key, count=min(count, COUNT_CAP), capped=count > COUNT_CAP, oldest_at=oldest)


@router.get("/operations/overview")
def overview(request: Request, session: Database, actor: CurrentAdmin) -> Overview:
    probe: Callable[[], dict[str, bool]] | None = getattr(request.app.state, "readiness", None)
    return build_overview(session, actor.admin_id, probe)


def build_overview(
    session: Session, admin_id: UUID, probe: Callable[[], dict[str, bool]] | None
) -> Overview:
    """Shared by the Web Mission Control and the Telegram quick panel; caller authenticates."""
    access = effective_access(session, admin_id)
    held = access.permissions
    if not access.is_owner and not held & OVERVIEW_PERMISSIONS:
        raise PermissionDenied("Operations permission required")
    signals: list[Signal] = []
    if PermissionCode.PAYMENT_REVIEW_READ in held:
        signals.append(
            _signal(
                session,
                "payment_reviews_pending",
                [PaymentReview.decision.is_(None)],
                PaymentReview.id,
                PaymentReview.created_at,
            )
        )
    if PermissionCode.REFUNDS_READ in held:
        for key, state in (
            ("refunds_pending_review", "PENDING_REVIEW"),
            ("refunds_payout_pending", "BANK_PAYOUT_PENDING"),
        ):
            signals.append(
                _signal(
                    session, key, [RefundCase.state == state], RefundCase.id, RefundCase.created_at
                )
            )
    if PermissionCode.ORDERS_READ in held:
        signals.append(
            _signal(
                session,
                "fulfillment_manual_review",
                [PaidFulfillment.state == "manual_review"],
                PaidFulfillment.order_id,
                PaidFulfillment.created_at,
            )
        )
        signals.append(
            _signal(
                session,
                "fulfillment_delayed",
                [PaidFulfillment.state == "pending", PaidFulfillment.first_problem_at.is_not(None)],
                PaidFulfillment.order_id,
                PaidFulfillment.first_problem_at,
            )
        )
    services_scope = access.scopes.get(PermissionCode.SUBSCRIPTIONS_READ)
    if services_scope is not None:
        scope = CustomerScope(admin_id, services_scope)
        signals.append(
            _signal(
                session,
                "services_error",
                [Subscription.state == "error", scope.user_filter(Subscription.user_id)],
                Subscription.id,
                Subscription.created_at,
            )
        )
    if PermissionCode.PROVIDERS_READ in held:
        signals.append(
            _signal(
                session,
                "provider_operations_uncertain",
                [ProviderOperation.status == "uncertain"],
                ProviderOperation.id,
                ProviderOperation.created_at,
            )
        )
    sms_devices = None
    if PermissionCode.SMS_READ in held:
        signals.append(
            _signal(
                session,
                "sms_unprocessed",
                [
                    SmsEvent.event_type == "sms:received",
                    ~select(SmsProcessing.event_id)
                    .where(SmsProcessing.event_id == SmsEvent.id)
                    .exists(),
                ],
                SmsEvent.id,
                SmsEvent.received_at,
            )
        )
        settings, current = sms_config.policy(session), sms_config.now(session)
        health = {"ONLINE": 0, "STALE": 0, "OFFLINE": 0, "DISABLED": 0}
        latest: datetime | None = None
        devices = list(session.scalars(select(SmsDevice).order_by(SmsDevice.id).limit(200)))
        for device in devices:
            health[device_health(device, current, settings)] += 1
            if device.last_heartbeat_at and (latest is None or device.last_heartbeat_at > latest):
                latest = device.last_heartbeat_at
        sms_devices = SmsDevicesPulse(total=len(devices), health=health, last_heartbeat_at=latest)
    providers = None
    if PermissionCode.PROVIDERS_READ in held:
        providers = ProvidersPulse(
            enabled_connections=session.scalar(
                select(func.count())
                .select_from(ProviderConnection)
                .where(ProviderConnection.enabled.is_(True))
            )
            or 0,
            latest_group_verified_at=session.scalar(select(func.max(ProviderGroup.verified_at))),
        )
    # The worker/outbox backlog spans every domain; no existing permission scopes it, so it stays
    # owner-only until the owner assigns it to a role (recorded as an open question).
    outbox = None
    if access.is_owner:
        outbox = OutboxPulse(
            pending=_signal(
                session,
                "outbox_pending",
                [OutboxEvent.status.in_(("pending", "processing"))],
                OutboxEvent.id,
                OutboxEvent.available_at,
            ),
            failed=_signal(
                session,
                "outbox_failed",
                [OutboxEvent.status == "failed"],
                OutboxEvent.id,
                OutboxEvent.created_at,
            ),
        )
    return Overview(
        observed_at=session.scalar(select(func.now())) or datetime.now(),
        signals=signals,
        readiness=probe() if probe else None,
        sms_devices=sms_devices,
        providers=providers,
        outbox=outbox,
    )


# ------------------------------------------------------------------ Spotlight search


class SearchHit(BaseModel):
    kind: Literal[
        "customer", "service", "order", "payment_review", "refund", "product", "category", "ticket"
    ]
    id: UUID
    title: str | None
    subtitle: str | None
    status: str | None
    parent_id: UUID | None = None


class SearchResult(BaseModel):
    query: str
    interpreted_as: Literal["uuid", "telegram_id", "username", "text"]
    hits: list[SearchHit]


_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_USERNAME = re.compile(r"^@?[A-Za-z][A-Za-z0-9_]{2,31}$")


def _like(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _customer_hits(
    session: Session, scope: CustomerScope, where: ColumnElement[bool]
) -> list[SearchHit]:
    rows = session.execute(
        select(TelegramIdentity.user_id, TelegramIdentity.telegram_id, TelegramIdentity.username)
        .where(where, scope.user_filter(TelegramIdentity.user_id))
        .order_by(TelegramIdentity.created_at.desc())
        .limit(SEARCH_LIMIT)
    ).tuples()
    return [
        SearchHit(
            kind="customer",
            id=user_id,
            title=f"@{username}" if username else str(telegram_id),
            subtitle=str(telegram_id),
            status=None,
        )
        for user_id, telegram_id, username in rows
    ]


def _service_query(scope: CustomerScope) -> Select[Any]:
    return (
        select(
            Subscription.id,
            Subscription.state,
            Subscription.kind,
            TelegramIdentity.telegram_id,
            ServicePresentation.label,
        )
        .outerjoin(TelegramIdentity, TelegramIdentity.user_id == Subscription.user_id)
        .outerjoin(
            ServicePresentation,
            (ServicePresentation.subscription_id == Subscription.id)
            & ServicePresentation.released_at.is_(None),
        )
        .where(scope.user_filter(Subscription.user_id))
        .order_by(Subscription.created_at.desc())
        .limit(SEARCH_LIMIT)
    )


def _service_hits(session: Session, query: Select[Any]) -> list[SearchHit]:
    return [
        SearchHit(
            kind="service",
            id=sub_id,
            title=shown_label(label) or kind,
            subtitle=str(telegram_id) if telegram_id else None,
            status=state,
        )
        for sub_id, state, kind, telegram_id, label in session.execute(query).tuples()
    ]


def _order_hits(session: Session, where: ColumnElement[bool]) -> list[SearchHit]:
    rows = session.execute(
        select(ServiceOrder.id, ServiceOrder.status, ServiceOrder.kind, Product.name)
        .join(Product, Product.id == ServiceOrder.product_id)
        .where(where)
        .order_by(ServiceOrder.created_at.desc())
        .limit(SEARCH_LIMIT)
    ).tuples()
    return [
        SearchHit(kind="order", id=order_id, title=name, subtitle=kind, status=status)
        for order_id, status, kind, name in rows
    ]


def _ticket_hits(session: Session, where: ColumnElement[bool]) -> list[SearchHit]:
    # Identity and state only; message content never appears in search results.
    rows = session.execute(
        select(SupportTicket.id, SupportTicket.number, SupportTicket.category, SupportTicket.status)
        .where(where)
        .order_by(SupportTicket.last_message_at.desc())
        .limit(SEARCH_LIMIT)
    ).tuples()
    return [
        SearchHit(kind="ticket", id=ticket_id, title=f"#{number}", subtitle=category, status=status)
        for ticket_id, number, category, status in rows
    ]


@router.get("/search")
def search(
    session: Database,
    actor: CurrentAdmin,
    q: Annotated[str, Query(min_length=1, max_length=64)],
) -> SearchResult:
    access = effective_access(session, actor.admin_id)
    held = access.permissions
    if not held & SEARCH_PERMISSIONS:
        raise PermissionDenied("Search permission required")
    users = access.scopes.get(PermissionCode.USERS_READ)
    services = access.scopes.get(PermissionCode.SUBSCRIPTIONS_READ)
    text = " ".join(q.translate(_DIGITS).split())
    hits: list[SearchHit] = []

    if _UUID.match(text):
        target = UUID(text)
        if users is not None:
            hits += _customer_hits(
                session, CustomerScope(actor.admin_id, users), TelegramIdentity.user_id == target
            )
        if services is not None:
            query = _service_query(CustomerScope(actor.admin_id, services))
            hits += _service_hits(session, query.where(Subscription.id == target))
        if PermissionCode.ORDERS_READ in held:
            hits += _order_hits(session, ServiceOrder.id == target)
        if PermissionCode.PAYMENT_REVIEW_READ in held:
            review = session.get(PaymentReview, target)
            if review is not None:
                hits.append(
                    SearchHit(
                        kind="payment_review",
                        id=review.id,
                        title=None,
                        subtitle=None,
                        status=review.decision or "pending",
                    )
                )
        if PermissionCode.REFUNDS_READ in held:
            refund = session.get(RefundCase, target)
            if refund is not None:
                hits.append(
                    SearchHit(
                        kind="refund", id=refund.id, title=None, subtitle=None, status=refund.state
                    )
                )
        if PermissionCode.SUPPORT_TICKETS_READ in held:
            hits += _ticket_hits(session, SupportTicket.id == target)
        if PermissionCode.CATALOG_READ in held:
            product = session.get(Product, target)
            if product is not None:
                hits.append(
                    SearchHit(
                        kind="product",
                        id=product.id,
                        title=product.name,
                        subtitle=None,
                        status=product.state,
                    )
                )
        return SearchResult(query=text, interpreted_as="uuid", hits=hits)

    if text.isascii() and text.isdigit() and len(text) <= 19 and 0 < int(text) < 2**63:
        telegram_id = int(text)
        if users is not None:
            hits += _customer_hits(
                session,
                CustomerScope(actor.admin_id, users),
                TelegramIdentity.telegram_id == telegram_id,
            )
        if services is not None:
            query = _service_query(CustomerScope(actor.admin_id, services))
            hits += _service_hits(session, query.where(TelegramIdentity.telegram_id == telegram_id))
        if PermissionCode.ORDERS_READ in held:
            purchaser = select(TelegramIdentity.user_id).where(
                TelegramIdentity.telegram_id == telegram_id
            )
            hits += _order_hits(session, ServiceOrder.purchaser_user_id.in_(purchaser))
        if PermissionCode.SUPPORT_TICKETS_READ in held:
            owner = select(TelegramIdentity.user_id).where(
                TelegramIdentity.telegram_id == telegram_id
            )
            hits += _ticket_hits(
                session, (SupportTicket.number == telegram_id) | SupportTicket.user_id.in_(owner)
            )
        return SearchResult(query=text, interpreted_as="telegram_id", hits=hits)

    interpreted: Literal["username", "text"] = "text"
    if _USERNAME.match(text):
        interpreted = "username"
        if users is not None:
            # Same exact, case-insensitive rule as the customer list filter.
            hits += _customer_hits(
                session,
                CustomerScope(actor.admin_id, users),
                func.lower(TelegramIdentity.username) == text.lstrip("@").lower(),
            )
        if PermissionCode.SUPPORT_TICKETS_READ in held:
            owner = select(TelegramIdentity.user_id).where(
                func.lower(TelegramIdentity.username) == text.lstrip("@").lower()
            )
            hits += _ticket_hits(session, SupportTicket.user_id.in_(owner))
    if len(text) >= 2 and PermissionCode.CATALOG_READ in held:
        pattern = _like(text.lstrip("@"))
        for product_id, name, state, category_id, category in session.execute(
            select(
                Product.id, Product.name, Product.state, ProductCategory.id, ProductCategory.name
            )
            .join(ProductCategory, ProductCategory.id == Product.category_id)
            .where(Product.name.ilike(pattern, escape="\\"))
            .order_by(Product.name)
            .limit(SEARCH_LIMIT)
        ).tuples():
            hits.append(
                SearchHit(
                    kind="product",
                    id=product_id,
                    title=name,
                    subtitle=category,
                    status=state,
                    parent_id=category_id,
                )
            )
        for category_id, name, state in session.execute(
            select(ProductCategory.id, ProductCategory.name, ProductCategory.state)
            .where(ProductCategory.name.ilike(pattern, escape="\\"))
            .order_by(ProductCategory.display_order, ProductCategory.name)
            .limit(SEARCH_LIMIT)
        ).tuples():
            hits.append(
                SearchHit(kind="category", id=category_id, title=name, subtitle=None, status=state)
            )
    return SearchResult(query=text, interpreted_as=interpreted, hits=hits)


@router.get("/operations/chat-cleanup")
def chat_cleanup(session: Database, actor: CurrentAdmin) -> dict[str, object]:
    """P5 chat hygiene: pending/failed removals by category. Counts only — no chat IDs,
    message IDs or contents. Owner or audit.read (same audience as the system pages)."""
    from flexvpn.chat_retention import diagnostics

    access = effective_access(session, actor.admin_id)
    if not access.is_owner and PermissionCode.AUDIT_READ not in access.permissions:
        raise PermissionDenied("Audit permission required")
    return diagnostics(session)
