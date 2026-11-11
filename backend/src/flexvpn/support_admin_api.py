"""Admin Web support inbox: narrow adapters over the shared support domain (Phase 5-B2B).

Mutations call the same `support.admin_*` operations as the Telegram panel with the
authenticated Web session (a Telegram identity is never derived from it), inside the idempotency
registry, and return the fresh ticket version. Reads are bounded and paginated. Customer service,
order and wallet context is included only under its own permission and customer scope.
"""

import base64
import binascii
import hashlib
import re
from collections.abc import Callable, Iterator
from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import ColumnElement, false, func, select
from sqlalchemy.orm import Session

from flexvpn import support
from flexvpn.access import CustomerScope, PermissionCode, PermissionDenied, permission_scope
from flexvpn.admin_auth import AdminDatabase, CurrentAdmin
from flexvpn.admin_sessions import AuthenticatedAdmin, AuthenticationRequired
from flexvpn.customer_admin_api import Key
from flexvpn.idempotency import (
    IdempotencyConflict,
    OperationInProgress,
    Outcome,
    RetryNotSafe,
    execute_once,
    fingerprint,
)
from flexvpn.models import (
    Admin,
    CustomerBlock,
    IdempotencyRecord,
    Product,
    ServiceOrder,
    ServicePresentation,
    StoredFile,
    Subscription,
    SupportTicket,
    SupportTicketEvent,
    SupportTicketMessage,
    TelegramIdentity,
    User,
)
from flexvpn.service_labels import shown_label
from flexvpn.storage import FileService, LocalPrivateStorage

router = APIRouter(prefix="/admin/support", tags=["support inbox"])

READ = PermissionCode.SUPPORT_TICKETS_READ
MANAGE = PermissionCode.SUPPORT_TICKETS_MANAGE
MAX_PAGE_SIZE = 50
MESSAGE_PAGE = 30
EVENT_LIMIT = 200
PREVIEW_CHARS = 160
# Base64 of a 10 MiB attachment plus a bounded caption and JSON framing.
MAX_ATTACHMENT_REQUEST = 14_100_000
ATTACHMENT_TYPES = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "application/pdf": "pdf",
}

Queue = Literal["waiting", "mine", "unassigned", "open", "closed", "all"]


def support_database(session: AdminDatabase) -> Iterator[Session]:
    try:
        yield session
    except AuthenticationRequired:
        raise HTTPException(401, "Admin authentication required") from None
    except PermissionDenied:
        raise HTTPException(403, "Admin permission required") from None
    except LookupError:
        raise HTTPException(404, "not_found") from None
    except support.StaleTicket:
        raise HTTPException(409, "stale") from None
    except support.TicketClosed:
        raise HTTPException(409, "ticket_closed") from None
    except support.AssigneeUnavailable:
        raise HTTPException(409, "assignee_unavailable") from None
    except support.AttachmentRejected:
        raise HTTPException(409, "attachment_rejected") from None
    except IdempotencyConflict:
        raise HTTPException(409, "idempotency_conflict") from None
    except (OperationInProgress, RetryNotSafe):
        raise HTTPException(409, "in_progress") from None
    except (ValueError, PermissionError):
        raise HTTPException(409, "unavailable") from None


Database = Annotated[Session, Depends(support_database, scope="function")]


# ------------------------------------------------------------------ views


class AdminRef(BaseModel):
    id: UUID
    label: str


class CustomerRef(BaseModel):
    user_id: UUID
    telegram_id: int | None
    username: str | None


class Preview(BaseModel):
    author: Literal["customer", "admin"]
    text: str | None
    has_attachment: bool
    created_at: datetime


class TicketItem(BaseModel):
    id: UUID
    number: int
    category: str
    status: str
    awaiting: str
    priority: str
    version: int
    created_at: datetime
    last_message_at: datetime
    closed_at: datetime | None
    closed_by: str | None
    assignee: AdminRef | None
    customer: CustomerRef
    preview: Preview | None = None


class TicketPage(BaseModel):
    items: list[TicketItem]
    page: int
    page_size: int
    total: int


class QueueCount(BaseModel):
    count: int
    oldest_at: datetime | None


class SupportSummary(BaseModel):
    observed_at: datetime
    waiting: QueueCount
    waiting_high: int
    mine: QueueCount
    mine_waiting: QueueCount
    unassigned: QueueCount
    open: QueueCount
    closed: int


def _labels(session: Session, admin_ids: set[UUID]) -> dict[UUID, str]:
    if not admin_ids:
        return {}
    rows = session.execute(
        select(Admin.id, TelegramIdentity.telegram_id, TelegramIdentity.username)
        .join(TelegramIdentity, TelegramIdentity.user_id == Admin.user_id)
        .where(Admin.id.in_(admin_ids))
    ).tuples()
    found = {
        admin_id: f"@{username}" if username else str(telegram_id)
        for admin_id, telegram_id, username in rows
    }
    return {admin_id: found.get(admin_id, "ادمین") for admin_id in admin_ids}


def _customers(session: Session, user_ids: set[UUID]) -> dict[UUID, CustomerRef]:
    rows = session.execute(
        select(
            TelegramIdentity.user_id, TelegramIdentity.telegram_id, TelegramIdentity.username
        ).where(TelegramIdentity.user_id.in_(user_ids))
    ).tuples()
    found = {
        user_id: CustomerRef(user_id=user_id, telegram_id=telegram_id, username=username)
        for user_id, telegram_id, username in rows
    }
    return {
        user_id: found.get(user_id, CustomerRef(user_id=user_id, telegram_id=None, username=None))
        for user_id in user_ids
    }


def _previews(session: Session, ticket_ids: list[UUID]) -> dict[UUID, Preview]:
    if not ticket_ids:
        return {}
    rows = session.scalars(
        select(SupportTicketMessage)
        .where(SupportTicketMessage.ticket_id.in_(ticket_ids))
        .distinct(SupportTicketMessage.ticket_id)
        .order_by(
            SupportTicketMessage.ticket_id,
            SupportTicketMessage.created_at.desc(),
            SupportTicketMessage.id.desc(),
        )
    )
    return {
        row.ticket_id: Preview(
            author="admin" if row.author_kind == "admin" else "customer",
            text=row.body[:PREVIEW_CHARS] if row.body else None,
            has_attachment=row.attachment_id is not None,
            created_at=row.created_at,
        )
        for row in rows
    }


def _items(
    session: Session, tickets: list[SupportTicket], *, previews: bool = True
) -> list[TicketItem]:
    labels = _labels(session, {t.assigned_admin_id for t in tickets if t.assigned_admin_id})
    customers = _customers(session, {t.user_id for t in tickets}) if tickets else {}
    shown = _previews(session, [t.id for t in tickets]) if previews else {}
    return [
        TicketItem(
            id=t.id,
            number=t.number,
            category=t.category,
            status=t.status,
            awaiting=t.awaiting,
            priority=t.priority,
            version=t.version,
            created_at=t.created_at,
            last_message_at=t.last_message_at,
            closed_at=t.closed_at,
            closed_by=t.closed_by,
            assignee=AdminRef(id=t.assigned_admin_id, label=labels[t.assigned_admin_id])
            if t.assigned_admin_id
            else None,
            customer=customers[t.user_id],
            preview=shown.get(t.id),
        )
        for t in tickets
    ]


def _queue(queue: Queue, admin_id: UUID) -> list[ColumnElement[bool]]:
    if queue == "all":
        return []
    if queue == "closed":
        return [SupportTicket.status == "closed"]
    where = [SupportTicket.status == "open"]
    if queue == "waiting":
        where.append(SupportTicket.awaiting == "admin")
    elif queue == "mine":
        where.append(SupportTicket.assigned_admin_id == admin_id)
    elif queue == "unassigned":
        where.append(SupportTicket.assigned_admin_id.is_(None))
    return where


_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_USERNAME = re.compile(r"^@?[A-Za-z][A-Za-z0-9_]{2,31}$")


def _search(raw: str) -> ColumnElement[bool]:
    """Exact lookups only (ticket number/ID, customer Telegram ID/username); no text scans."""
    text = raw.strip().translate(_DIGITS).lstrip("#")
    if _UUID.match(text):
        target = UUID(text)
        return (SupportTicket.id == target) | (SupportTicket.user_id == target)
    if text.isascii() and text.isdigit() and len(text) <= 19 and 0 < int(text) < 2**63:
        number = int(text)
        owners = select(TelegramIdentity.user_id).where(TelegramIdentity.telegram_id == number)
        return (SupportTicket.number == number) | SupportTicket.user_id.in_(owners)
    if _USERNAME.match(text):
        owners = select(TelegramIdentity.user_id).where(
            func.lower(TelegramIdentity.username) == text.lstrip("@").lower()
        )
        return SupportTicket.user_id.in_(owners)
    return false()


@router.get("/summary")
def summary(session: Database, actor: CurrentAdmin) -> SupportSummary:
    admin_id = support.require_support_admin(session, actor, READ)

    def counted(*where: ColumnElement[bool]) -> QueueCount:
        count, oldest = session.execute(
            select(func.count(), func.min(SupportTicket.last_message_at)).where(*where)
        ).one()
        return QueueCount(count=count or 0, oldest_at=oldest)

    is_open = SupportTicket.status == "open"
    waiting = SupportTicket.awaiting == "admin"
    mine = SupportTicket.assigned_admin_id == admin_id
    return SupportSummary(
        observed_at=session.scalar(select(func.now())) or datetime.now(),
        waiting=counted(is_open, waiting),
        waiting_high=session.scalar(
            select(func.count()).where(is_open, waiting, SupportTicket.priority == "high")
        )
        or 0,
        mine=counted(is_open, mine),
        mine_waiting=counted(is_open, mine, waiting),
        unassigned=counted(is_open, SupportTicket.assigned_admin_id.is_(None)),
        open=counted(is_open),
        closed=session.scalar(select(func.count()).select_from(SupportTicket).where(~is_open)) or 0,
    )


@router.get("/tickets")
def tickets(
    session: Database,
    actor: CurrentAdmin,
    queue: Queue = "waiting",
    page: Annotated[int, Query(ge=1, le=10_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 20,
    category: Literal["payment", "service", "technical", "other"] | None = None,
    priority: Literal["normal", "high"] | None = None,
    search: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    user_id: UUID | None = None,
) -> TicketPage:
    admin_id = support.require_support_admin(session, actor, READ)
    where = _queue(queue, admin_id)
    if category:
        where.append(SupportTicket.category == category)
    if priority:
        where.append(SupportTicket.priority == priority)
    if search:
        where.append(_search(search))
    if user_id:
        where.append(SupportTicket.user_id == user_id)
    query = select(SupportTicket).where(*where)
    if queue == "closed":
        query = query.order_by(SupportTicket.closed_at.desc(), SupportTicket.id)
    elif queue == "all":
        query = query.order_by(SupportTicket.last_message_at.desc(), SupportTicket.id)
    else:
        # Same triage as the Telegram queue: waiting on an admin, high priority, oldest first.
        query = query.order_by(
            (SupportTicket.awaiting != "admin").asc(),
            SupportTicket.priority.asc(),
            SupportTicket.last_message_at.asc(),
            SupportTicket.id,
        )
    rows = list(session.scalars(query.offset((page - 1) * page_size).limit(page_size)))
    total = session.scalar(select(func.count()).select_from(SupportTicket).where(*where)) or 0
    return TicketPage(items=_items(session, rows), page=page, page_size=page_size, total=total)


class ServiceBrief(BaseModel):
    id: UUID
    label: str | None
    state: str
    expiry_at: datetime | None


class OrderBrief(BaseModel):
    id: UUID
    plan: str | None
    status: str
    amount_rial: int
    created_at: datetime


class WalletBrief(BaseModel):
    cash_rial: int
    promotional_rial: int


class CustomerContext(BaseModel):
    user_id: UUID
    telegram_id: int | None
    username: str | None
    active: bool
    blocked: bool
    open_tickets: int
    can_open_profile: bool


class EventView(BaseModel):
    id: UUID
    action: str
    actor_kind: str
    actor: AdminRef | None
    assignee: AdminRef | None
    priority: str | None
    created_at: datetime


class PaymentBrief(BaseModel):
    title: str
    status: str
    expected_amount_rial: int
    bank_name: str
    deadline: datetime
    receipts: int
    late_claimed: bool
    decision: str | None


class TicketDetail(BaseModel):
    ticket: TicketItem
    customer: CustomerContext
    services: list[ServiceBrief] | None
    orders: list[OrderBrief] | None
    wallet: WalletBrief | None
    payment: PaymentBrief | None = None
    events: list[EventView]
    message_count: int
    can_manage: bool
    customer_reopen_until: datetime | None


def _visible(session: Session, admin_id: UUID, permission: PermissionCode, user_id: UUID) -> bool:
    scope = permission_scope(session, admin_id, permission)
    return scope is not None and CustomerScope(admin_id, scope).visible(session, user_id)


@router.get("/tickets/{ticket_id}")
def ticket(ticket_id: UUID, session: Database, actor: CurrentAdmin) -> TicketDetail:
    from flexvpn.access import has_permission

    admin_id = support.require_support_admin(session, actor, READ)
    row = session.get(SupportTicket, ticket_id, populate_existing=True)
    if row is None:
        raise LookupError("Ticket not found")
    user = session.get(User, row.user_id)
    assert user is not None
    item = _items(session, [row], previews=False)[0]
    events = list(
        session.scalars(
            select(SupportTicketEvent)
            .where(SupportTicketEvent.ticket_id == row.id)
            .order_by(SupportTicketEvent.created_at.desc(), SupportTicketEvent.id.desc())
            .limit(EVENT_LIMIT)
        )
    )
    labels = _labels(
        session,
        {e.actor_admin_id for e in events if e.actor_admin_id}
        | {e.assigned_admin_id for e in events if e.assigned_admin_id},
    )
    services = None
    if _visible(session, admin_id, PermissionCode.SUBSCRIPTIONS_READ, row.user_id):
        services = [
            ServiceBrief(
                id=sub.id, label=shown_label(label), state=sub.state, expiry_at=sub.expiry_at
            )
            for sub, label in session.execute(
                select(Subscription, ServicePresentation.label)
                .outerjoin(
                    ServicePresentation,
                    (ServicePresentation.subscription_id == Subscription.id)
                    & ServicePresentation.released_at.is_(None),
                )
                .where(Subscription.user_id == row.user_id)
                .order_by(Subscription.created_at.desc())
                .limit(5)
            ).tuples()
        ]
    orders = None
    if has_permission(session, admin_id, PermissionCode.ORDERS_READ):
        orders = [
            OrderBrief(id=order_id, plan=name, status=status, amount_rial=amount, created_at=at)
            for order_id, name, status, amount, at in session.execute(
                select(
                    ServiceOrder.id,
                    Product.name,
                    ServiceOrder.status,
                    ServiceOrder.service_amount_rial,
                    ServiceOrder.created_at,
                )
                .join(Product, Product.id == ServiceOrder.product_id)
                .where(ServiceOrder.purchaser_user_id == row.user_id)
                .order_by(ServiceOrder.created_at.desc())
                .limit(5)
            ).tuples()
        ]
    wallet = None
    if has_permission(session, admin_id, PermissionCode.WALLET_ADMIN_READ):
        from flexvpn.identity import VerifiedCustomerPrincipal
        from flexvpn.wallet import read_wallets

        balances = {}
        if item.customer.telegram_id is not None:
            balances = {
                w.source.value: w.available_balance_rial
                for w in read_wallets(session, VerifiedCustomerPrincipal(row.user_id))
            }
        wallet = WalletBrief(
            cash_rial=balances.get("cash", 0), promotional_rial=balances.get("promotional", 0)
        )
    return TicketDetail(
        ticket=item,
        customer=CustomerContext(
            user_id=row.user_id,
            telegram_id=item.customer.telegram_id,
            username=item.customer.username,
            active=user.is_active,
            blocked=bool(
                session.scalar(
                    select(CustomerBlock.blocked).where(CustomerBlock.user_id == row.user_id)
                )
            ),
            open_tickets=session.scalar(
                select(func.count()).where(
                    SupportTicket.user_id == row.user_id, SupportTicket.status == "open"
                )
            )
            or 0,
            can_open_profile=_visible(session, admin_id, PermissionCode.USERS_READ, row.user_id),
        ),
        services=services,
        orders=orders,
        wallet=wallet,
        payment=(
            PaymentBrief.model_validate(context.__dict__)
            if (context := support._payment_context(session, row, admin_id))
            else None
        ),
        events=[
            EventView(
                id=e.id,
                action=e.action,
                actor_kind=e.actor_kind,
                actor=AdminRef(id=e.actor_admin_id, label=labels[e.actor_admin_id])
                if e.actor_admin_id
                else None,
                assignee=AdminRef(id=e.assigned_admin_id, label=labels[e.assigned_admin_id])
                if e.assigned_admin_id
                else None,
                priority=e.priority,
                created_at=e.created_at,
            )
            for e in reversed(events)
        ],
        message_count=session.scalar(
            select(func.count()).where(SupportTicketMessage.ticket_id == row.id)
        )
        or 0,
        can_manage=has_permission(session, admin_id, MANAGE),
        customer_reopen_until=row.closed_at + support.REOPEN_WINDOW if row.closed_at else None,
    )


class AttachmentView(BaseModel):
    content_type: str
    filename: str
    byte_size: int


class MessageView(BaseModel):
    id: UUID
    author: Literal["customer", "admin"]
    admin: AdminRef | None
    body: str | None
    attachment: AttachmentView | None
    created_at: datetime


class MessagePage(BaseModel):
    items: list[MessageView]
    has_more: bool


@router.get("/tickets/{ticket_id}/messages")
def messages(
    ticket_id: UUID,
    session: Database,
    actor: CurrentAdmin,
    before: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = MESSAGE_PAGE,
) -> MessagePage:
    """Chronological page ending just before `before` (or the newest); keyset, append-only."""
    support.require_support_admin(session, actor, READ)
    if session.get(SupportTicket, ticket_id) is None:
        raise LookupError("Ticket not found")
    query = select(SupportTicketMessage, StoredFile).outerjoin(
        StoredFile, StoredFile.id == SupportTicketMessage.attachment_id
    )
    query = query.where(SupportTicketMessage.ticket_id == ticket_id)
    if before is not None:
        anchor = session.get(SupportTicketMessage, before)
        if anchor is None or anchor.ticket_id != ticket_id:
            raise LookupError("Message not found")
        query = query.where(
            (SupportTicketMessage.created_at < anchor.created_at)
            | (
                (SupportTicketMessage.created_at == anchor.created_at)
                & (SupportTicketMessage.id < anchor.id)
            )
        )
    rows = list(
        session.execute(
            query.order_by(
                SupportTicketMessage.created_at.desc(), SupportTicketMessage.id.desc()
            ).limit(limit + 1)
        ).tuples()
    )
    page = list(reversed(rows[:limit]))
    labels = _labels(session, {m.author_admin_id for m, _ in page if m.author_admin_id})
    return MessagePage(
        items=[
            MessageView(
                id=m.id,
                author="admin" if m.author_kind == "admin" else "customer",
                admin=AdminRef(id=m.author_admin_id, label=labels[m.author_admin_id])
                if m.author_admin_id
                else None,
                body=m.body,
                attachment=AttachmentView(
                    content_type=f.content_type,
                    filename=f.original_filename or "attachment",
                    byte_size=f.byte_size,
                )
                if f is not None and f.status == "stored"
                else None,
                created_at=m.created_at,
            )
            for m, f in page
        ],
        has_more=len(rows) > limit,
    )


def _files(request: Request) -> FileService:
    return FileService(
        request.app.state.database_engine,
        LocalPrivateStorage(request.app.state.settings.private_storage_root),
    )


def _disposition(name: str, extension: str) -> str:
    # ASCII fallback plus RFC 5987 UTF-8 name; the stored display name is already sanitized.
    stem = re.sub(r"[^A-Za-z0-9_.-]", "_", name.rsplit(".", 1)[0])[:60].strip("._") or "file"
    return f"attachment; filename=\"{stem}.{extension}\"; filename*=UTF-8''{quote(name)}"


@router.get("/tickets/{ticket_id}/messages/{message_id}/attachment")
def attachment(
    ticket_id: UUID, message_id: UUID, request: Request, session: Database, actor: CurrentAdmin
) -> Response:
    support.require_support_admin(session, actor, READ)
    message = session.get(SupportTicketMessage, message_id)
    # A message of another ticket is indistinguishable from a missing one.
    if message is None or message.ticket_id != ticket_id or message.attachment_id is None:
        raise LookupError("Attachment not found")
    record = session.get(StoredFile, message.attachment_id)
    if record is None or record.status != "stored" or record.content_type not in ATTACHMENT_TYPES:
        raise LookupError("Attachment not found")
    with _files(request).open(record.id) as stream:
        content = stream.read(support.MAX_ATTACHMENT_BYTES + 1)
    sniffed = support.sniff(content)
    if (
        len(content) > support.MAX_ATTACHMENT_BYTES
        or not sniffed
        or sniffed[0] != record.content_type
    ):
        raise LookupError("Attachment not found")
    return Response(
        content,
        media_type=record.content_type,
        headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": _disposition(
                record.original_filename or "attachment", ATTACHMENT_TYPES[record.content_type]
            ),
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )


# ------------------------------------------------------------------ mutations


class TicketState(BaseModel):
    id: UUID
    number: int
    version: int
    status: str
    awaiting: str
    priority: str
    assignee: AdminRef | None
    message_id: UUID | None = None


class VersionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(strict=True, ge=1, le=2**31 - 1)


class ReplyInput(VersionInput):
    body: str = Field(min_length=1, max_length=support.MAX_BODY)


class AttachmentReplyInput(VersionInput):
    body: str | None = Field(default=None, max_length=support.MAX_BODY)
    filename: str | None = Field(default=None, max_length=255)
    content_base64: str = Field(min_length=4, max_length=MAX_ATTACHMENT_REQUEST)


class AssignInput(VersionInput):
    assignee_admin_id: UUID | None


class PriorityInput(VersionInput):
    priority: Literal["normal", "high"]


def _state(session: Session, ticket_id: UUID, message_id: UUID | None = None) -> TicketState:
    row = session.get(SupportTicket, ticket_id, populate_existing=True)
    assert row is not None
    labels = _labels(session, {row.assigned_admin_id} if row.assigned_admin_id else set())
    return TicketState(
        id=row.id,
        number=row.number,
        version=row.version,
        status=row.status,
        awaiting=row.awaiting,
        priority=row.priority,
        assignee=AdminRef(id=row.assigned_admin_id, label=labels[row.assigned_admin_id])
        if row.assigned_admin_id
        else None,
        message_id=message_id,
    )


def _latest_admin_message(session: Session, ticket_id: UUID, admin_id: UUID) -> UUID:
    # The ticket row stays locked by admin_reply, so the newest admin message is this reply.
    message_id = session.scalar(
        select(SupportTicketMessage.id)
        .where(
            SupportTicketMessage.ticket_id == ticket_id,
            SupportTicketMessage.author_admin_id == admin_id,
        )
        .order_by(SupportTicketMessage.created_at.desc(), SupportTicketMessage.id.desc())
        .limit(1)
    )
    assert message_id is not None
    return message_id


def _once(
    session: Session,
    actor: AuthenticatedAdmin,
    action: str,
    key: str,
    request: dict[str, object],
    effect: Callable[[], Outcome],
) -> Outcome:
    # Authorize before an idempotent replay can return an earlier result.
    admin_id = support.require_support_admin(session, actor, MANAGE)
    return execute_once(
        session, scope=f"support.{action}.{admin_id}", key=key, request=request, effect=effect
    )


def _result(session: Session, ticket_id: UUID, outcome: Outcome) -> TicketState:
    message = outcome.result_id if outcome.result_type == "support_message" else None
    return _state(session, ticket_id, message)


@router.post("/tickets/{ticket_id}/reply")
def reply(
    ticket_id: UUID, data: ReplyInput, key: Key, session: Database, actor: CurrentAdmin
) -> TicketState:
    def effect() -> Outcome:
        support.admin_reply(session, actor, ticket_id, data.expected_version, body=data.body)
        return Outcome("support_message", _latest_admin_message(session, ticket_id, actor.admin_id))

    request = {"ticket_id": str(ticket_id), **data.model_dump(mode="json")}
    return _result(session, ticket_id, _once(session, actor, "reply", key, request, effect))


async def capped_body(request: Request) -> bytes:
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > MAX_ATTACHMENT_REQUEST + 8192:
            raise HTTPException(413, "too_large")
    return bytes(raw)


@router.post("/tickets/{ticket_id}/attachment-reply")
def attachment_reply(
    ticket_id: UUID,
    request: Request,
    key: Key,
    session: Database,
    actor: CurrentAdmin,
    raw: Annotated[bytes, Depends(capped_body)],
) -> TicketState:
    """Reply with one private attachment (same sniffing, 10 MB limit and single use as Telegram).

    Bytes are stored only after authorization, a replay check and a cheap state check; a
    concurrent duplicate may leave one unreferenced private blob, never a second message.
    """
    admin_id = support.require_support_admin(session, actor, MANAGE)
    try:
        data = AttachmentReplyInput.model_validate_json(raw)
        content = base64.b64decode(data.content_base64, validate=True)
    except (ValidationError, binascii.Error, ValueError):
        raise HTTPException(422, "invalid") from None
    if not 0 < len(content) <= support.MAX_ATTACHMENT_BYTES or support.sniff(content) is None:
        raise support.AttachmentRejected("Attachment type or size not permitted")
    body = data.body.strip() if data.body else None
    request_fields: dict[str, object] = {
        "ticket_id": str(ticket_id),
        "expected_version": data.expected_version,
        "body": body,
        "filename": data.filename,
        "sha256": hashlib.sha256(content).hexdigest(),
    }
    scope = f"support.attachment_reply.{admin_id}"
    record = session.scalar(
        select(IdempotencyRecord).where(
            IdempotencyRecord.scope == scope, IdempotencyRecord.key == key
        )
    )
    if record is not None:
        if record.fingerprint != fingerprint(request_fields):
            raise IdempotencyConflict("Key was used for a different logical request")
        if record.status == "completed" and record.result_id is not None:
            return _state(session, ticket_id, record.result_id)
    current = session.get(SupportTicket, ticket_id, populate_existing=True)
    if current is None:
        raise LookupError("Ticket not found")
    if current.version != data.expected_version:
        raise support.StaleTicket("Ticket changed")
    if current.status != "open":
        raise support.TicketClosed("Ticket closed")
    attachment_id = support.store_attachment(_files(request), content, data.filename)

    def effect() -> Outcome:
        support.admin_reply(
            session,
            actor,
            ticket_id,
            data.expected_version,
            body=body,
            attachment_id=attachment_id,
        )
        return Outcome("support_message", _latest_admin_message(session, ticket_id, admin_id))

    outcome = execute_once(session, scope=scope, key=key, request=request_fields, effect=effect)
    return _result(session, ticket_id, outcome)


@router.post("/tickets/{ticket_id}/assign")
def assign(
    ticket_id: UUID, data: AssignInput, key: Key, session: Database, actor: CurrentAdmin
) -> TicketState:
    def effect() -> Outcome:
        support.admin_assign(
            session, actor, ticket_id, data.expected_version, data.assignee_admin_id
        )
        return Outcome("support_ticket", ticket_id)

    request = {"ticket_id": str(ticket_id), **data.model_dump(mode="json")}
    return _result(session, ticket_id, _once(session, actor, "assign", key, request, effect))


@router.post("/tickets/{ticket_id}/priority")
def priority(
    ticket_id: UUID, data: PriorityInput, key: Key, session: Database, actor: CurrentAdmin
) -> TicketState:
    def effect() -> Outcome:
        support.admin_priority(session, actor, ticket_id, data.expected_version, data.priority)
        return Outcome("support_ticket", ticket_id)

    request = {"ticket_id": str(ticket_id), **data.model_dump(mode="json")}
    return _result(session, ticket_id, _once(session, actor, "priority", key, request, effect))


@router.post("/tickets/{ticket_id}/close")
def close(
    ticket_id: UUID, data: VersionInput, key: Key, session: Database, actor: CurrentAdmin
) -> TicketState:
    def effect() -> Outcome:
        support.admin_close(session, actor, ticket_id, data.expected_version)
        return Outcome("support_ticket", ticket_id)

    request = {"ticket_id": str(ticket_id), **data.model_dump(mode="json")}
    return _result(session, ticket_id, _once(session, actor, "close", key, request, effect))


@router.post("/tickets/{ticket_id}/reopen")
def reopen(
    ticket_id: UUID, data: VersionInput, key: Key, session: Database, actor: CurrentAdmin
) -> TicketState:
    def effect() -> Outcome:
        support.admin_reopen(session, actor, ticket_id, data.expected_version)
        return Outcome("support_ticket", ticket_id)

    request = {"ticket_id": str(ticket_id), **data.model_dump(mode="json")}
    return _result(session, ticket_id, _once(session, actor, "reopen", key, request, effect))


class Assignee(BaseModel):
    id: UUID
    label: str
    is_self: bool


@router.get("/assignees")
def assignees(session: Database, actor: CurrentAdmin) -> list[Assignee]:
    rows = support.assignable_admins(session, actor, limit=50)
    return [
        Assignee(id=admin_id, label=label, is_self=admin_id == actor.admin_id)
        for admin_id, label in rows
    ]
