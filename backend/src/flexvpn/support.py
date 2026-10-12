"""Native support tickets: customer conversations and RBAC-checked admin operations.

Admins act through verified Telegram ingress or an authenticated Admin Web session; both are
re-resolved and permission-checked in the acting transaction, and neither is derived from the
other. Every admin mutation locks the ticket, compares the version shown to that admin and
writes the append-only ticket event plus the shared audit record in one transaction.
Attachments are validated by content, stored privately and never exposed by URL.
"""

import io
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from flexvpn.access import (
    CustomerScope,
    PermissionCode,
    has_permission,
    permission_scope,
    require_permission,
    require_telegram_admin,
)
from flexvpn.admin_sessions import AuthenticatedAdmin, current_admin_id
from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.identity import VerifiedCustomerPrincipal, require_customer
from flexvpn.models import (
    Admin,
    CustomerBlock,
    OutboxEvent,
    Product,
    ServiceOrder,
    ServicePresentation,
    StoredFile,
    Subscription,
    SubscriptionRestriction,
    SupportTicket,
    SupportTicketEvent,
    SupportTicketMessage,
    TelegramIdentity,
    User,
)
from flexvpn.outbox import enqueue
from flexvpn.storage import FileService

Category = Literal["payment", "service", "technical", "other"]
CATEGORIES: dict[str, str] = {
    "payment": "پرداخت و سفارش",
    "service": "سرویس و اتصال",
    "technical": "مشکل فنی",
    "other": "سایر موارد",
}
MAX_OPEN_TICKETS = 3
MAX_BODY = 4000
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024
REOPEN_WINDOW = timedelta(days=7)
QUEUE_PAGE = 8


class StaleTicket(ValueError):
    """The ticket changed after the acting admin's screen was rendered."""


class TicketClosed(ValueError):
    pass


class AssigneeUnavailable(ValueError):
    pass


class AttachmentRejected(ValueError):
    pass


# Verified Telegram principal (bot) or authenticated Admin Web session; never converted.
SupportActor = VerifiedCustomerPrincipal | AuthenticatedAdmin


def _now(session: Session) -> datetime:
    value = session.scalar(select(func.clock_timestamp()))
    assert isinstance(value, datetime)
    return value


def _body(text: str | None) -> str | None:
    if text is None:
        return None
    cleaned = text.strip()
    if len(cleaned) > MAX_BODY:
        raise ValueError("Message too long")
    return cleaned or None


def _source(source_key: str | None) -> str | None:
    if source_key is not None and not re.fullmatch(
        r"[a-z]{2,8}:[0-9-]{1,40}:[0-9]{1,20}", source_key
    ):
        raise ValueError("Invalid message source")
    return source_key


def _duplicate(session: Session, source_key: str | None) -> SupportTicketMessage | None:
    if source_key is None:
        return None
    return session.scalar(
        select(SupportTicketMessage).where(SupportTicketMessage.source_key == source_key)
    )


def _attachment(session: Session, attachment_id: UUID | None) -> None:
    if attachment_id is None:
        return
    record = session.get(StoredFile, attachment_id)
    if record is None or record.status != "stored" or record.byte_size > MAX_ATTACHMENT_BYTES:
        raise AttachmentRejected("Attachment unavailable")
    if session.scalar(
        select(SupportTicketMessage.id).where(SupportTicketMessage.attachment_id == attachment_id)
    ):
        raise AttachmentRejected("Attachment already used")


def sniff(content: bytes) -> tuple[str, str] | None:
    """Content type from magic bytes only; customer MIME and filename are not trusted."""
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", "jpg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", "png"
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp", "webp"
    if content.startswith(b"%PDF-"):
        return "application/pdf", "pdf"
    return None


def display_name(name: str | None, extension: str) -> str:
    base = unicodedata.normalize("NFKC", (name or "").replace("\\", "/").rsplit("/", 1)[-1])
    base = "".join(ch for ch in base if ch.isprintable() and ch not in '<>:"|?*')
    stem = base.rsplit(".", 1)[0].strip()[:80] or "attachment"
    return f"{stem}.{extension}"


def store_attachment(files: FileService, content: bytes, declared_name: str | None) -> UUID:
    if not 0 < len(content) <= MAX_ATTACHMENT_BYTES:
        raise AttachmentRejected("Attachment size not permitted")
    kind = sniff(content)
    if kind is None:
        raise AttachmentRejected("Attachment type not permitted")
    content_type, extension = kind
    return files.store(
        io.BytesIO(content),
        content_type=content_type,
        original_filename=display_name(declared_name, extension),
    )


def _event(
    session: Session,
    ticket: SupportTicket,
    action: str,
    *,
    user_id: UUID | None = None,
    admin_id: UUID | None = None,
    assigned_admin_id: UUID | None = None,
    priority: str | None = None,
) -> None:
    session.add(
        SupportTicketEvent(
            ticket_id=ticket.id,
            actor_kind="admin" if admin_id else "customer",
            actor_user_id=user_id,
            actor_admin_id=admin_id,
            action=action,
            assigned_admin_id=assigned_admin_id,
            priority=priority,
        )
    )


def _notify_admins(session: Session, ticket: SupportTicket) -> None:
    # One operational notice per waiting turn; consecutive customer messages do not spam.
    key = f"support.customer.{ticket.id}.{ticket.version}"
    if session.scalar(select(OutboxEvent.id).where(OutboxEvent.deduplication_key == key)):
        return
    enqueue(
        session,
        event_type="support.customer_message",
        aggregate_type="support_ticket",
        aggregate_id=ticket.id,
        payload={"ticket_id": str(ticket.id)},
        deduplication_key=key,
    )


def _notify_customer(session: Session, ticket: SupportTicket, kind: str) -> None:
    enqueue(
        session,
        event_type=f"support.{kind}",
        aggregate_type="support_ticket",
        aggregate_id=ticket.id,
        payload={"ticket_id": str(ticket.id)},
        deduplication_key=f"support.{kind}.{ticket.id}.{ticket.version}",
    )


def _locked(session: Session, ticket_id: UUID) -> SupportTicket:
    ticket = session.get(SupportTicket, ticket_id, with_for_update=True, populate_existing=True)
    if ticket is None:
        raise LookupError("Ticket not found")
    return ticket


def _owned(session: Session, user_id: UUID, ticket_id: UUID, *, lock: bool) -> SupportTicket:
    ticket = (
        _locked(session, ticket_id)
        if lock
        else session.get(SupportTicket, ticket_id, populate_existing=True)
    )
    # Another customer's ticket is indistinguishable from a missing ticket.
    if ticket is None or ticket.user_id != user_id:
        raise LookupError("Ticket not found")
    return ticket


def create_ticket(
    session: Session,
    actor: VerifiedCustomerPrincipal,
    *,
    category: str,
    body: str | None,
    attachment_id: UUID | None = None,
    source_key: str | None = None,
    payment_attempt_id: UUID | None = None,
) -> SupportTicket:
    user_id = require_customer(session, actor)
    if category not in CATEGORIES:
        raise ValueError("Unknown category")
    if payment_attempt_id is not None:
        # Only a verified handoff for the customer's own payment may link its context.
        from flexvpn.models import PaymentAttempt
        from flexvpn.payment_review import payer

        attempt = session.get(PaymentAttempt, payment_attempt_id)
        if category != "payment" or attempt is None or payer(session, attempt) != user_id:
            raise ValueError("Payment context unavailable")
    text, source = _body(body), _source(source_key)
    if text is None and attachment_id is None:
        raise ValueError("Message required")
    # Serialize one customer's creations so the open-ticket cap holds under double taps.
    session.execute(select(User.id).where(User.id == user_id).with_for_update())
    duplicate = _duplicate(session, source)
    if duplicate is not None:
        return _owned(session, user_id, duplicate.ticket_id, lock=False)
    open_count = session.scalar(
        select(func.count())
        .select_from(SupportTicket)
        .where(SupportTicket.user_id == user_id, SupportTicket.status == "open")
    )
    if (open_count or 0) >= MAX_OPEN_TICKETS:
        raise PermissionError("Too many open tickets")
    _attachment(session, attachment_id)
    ticket = SupportTicket(
        user_id=user_id, category=category, payment_attempt_id=payment_attempt_id
    )
    session.add(ticket)
    session.flush()
    session.add(
        SupportTicketMessage(
            ticket_id=ticket.id,
            author_kind="customer",
            author_user_id=user_id,
            body=text,
            attachment_id=attachment_id,
            source_key=source,
        )
    )
    _event(session, ticket, "created", user_id=user_id)
    session.flush()
    session.refresh(ticket)
    _notify_admins(session, ticket)
    return ticket


def add_customer_message(
    session: Session,
    actor: VerifiedCustomerPrincipal,
    ticket_id: UUID,
    *,
    body: str | None,
    attachment_id: UUID | None = None,
    source_key: str | None = None,
) -> SupportTicket:
    user_id = require_customer(session, actor)
    text, source = _body(body), _source(source_key)
    if text is None and attachment_id is None:
        raise ValueError("Message required")
    ticket = _owned(session, user_id, ticket_id, lock=True)
    if _duplicate(session, source) is not None:
        return ticket
    if ticket.status != "open":
        raise ValueError("Ticket closed")
    _attachment(session, attachment_id)
    session.add(
        SupportTicketMessage(
            ticket_id=ticket.id,
            author_kind="customer",
            author_user_id=user_id,
            body=text,
            attachment_id=attachment_id,
            source_key=source,
        )
    )
    _event(session, ticket, "customer_replied", user_id=user_id)
    waiting_admin = ticket.awaiting == "admin"
    ticket.awaiting, ticket.last_message_at = "admin", _now(session)
    if not waiting_admin:
        ticket.version += 1
        session.flush()
        _notify_admins(session, ticket)
    session.flush()
    return ticket


def close_by_customer(
    session: Session, actor: VerifiedCustomerPrincipal, ticket_id: UUID
) -> SupportTicket:
    user_id = require_customer(session, actor)
    ticket = _owned(session, user_id, ticket_id, lock=True)
    if ticket.status == "closed":
        return ticket
    ticket.status, ticket.closed_at, ticket.closed_by = "closed", _now(session), "customer"
    ticket.version += 1
    _event(session, ticket, "closed", user_id=user_id)
    session.flush()
    return ticket


def reopen_by_customer(
    session: Session, actor: VerifiedCustomerPrincipal, ticket_id: UUID
) -> SupportTicket:
    user_id = require_customer(session, actor)
    ticket = _owned(session, user_id, ticket_id, lock=True)
    if ticket.status == "open":
        return ticket
    assert ticket.closed_at is not None
    if _now(session) - ticket.closed_at > REOPEN_WINDOW:
        raise ValueError("Reopen window ended")
    session.execute(select(User.id).where(User.id == user_id).with_for_update())
    open_count = session.scalar(
        select(func.count())
        .select_from(SupportTicket)
        .where(SupportTicket.user_id == user_id, SupportTicket.status == "open")
    )
    if (open_count or 0) >= MAX_OPEN_TICKETS:
        raise PermissionError("Too many open tickets")
    ticket.status, ticket.closed_at, ticket.closed_by = "open", None, None
    ticket.awaiting, ticket.version = "admin", ticket.version + 1
    _event(session, ticket, "reopened", user_id=user_id)
    session.flush()
    _notify_admins(session, ticket)
    return ticket


def can_reopen(session: Session, ticket: SupportTicket) -> bool:
    return bool(
        ticket.status == "closed"
        and ticket.closed_at is not None
        and _now(session) - ticket.closed_at <= REOPEN_WINDOW
    )


@dataclass(frozen=True)
class MessageView:
    id: UUID
    author: Literal["customer", "admin"]
    body: str | None
    has_attachment: bool
    created_at: datetime


@dataclass(frozen=True)
class TicketSummary:
    id: UUID
    number: int
    category: str
    status: str
    awaiting: str
    priority: str
    version: int
    last_message_at: datetime


@dataclass(frozen=True)
class TicketView:
    ticket: TicketSummary
    messages: list[MessageView]
    can_reopen: bool


def _summary(ticket: SupportTicket) -> TicketSummary:
    return TicketSummary(
        ticket.id,
        ticket.number,
        ticket.category,
        ticket.status,
        ticket.awaiting,
        ticket.priority,
        ticket.version,
        ticket.last_message_at,
    )


def _messages(session: Session, ticket_id: UUID, limit: int) -> list[MessageView]:
    rows = list(
        session.scalars(
            select(SupportTicketMessage)
            .where(SupportTicketMessage.ticket_id == ticket_id)
            .order_by(SupportTicketMessage.created_at.desc(), SupportTicketMessage.id.desc())
            .limit(limit)
        )
    )
    return [
        MessageView(
            row.id,
            "admin" if row.author_kind == "admin" else "customer",
            row.body,
            row.attachment_id is not None,
            row.created_at,
        )
        for row in reversed(rows)
    ]


def customer_tickets(session: Session, actor: VerifiedCustomerPrincipal) -> list[TicketSummary]:
    user_id = require_customer(session, actor)
    rows = session.scalars(
        select(SupportTicket)
        .where(SupportTicket.user_id == user_id)
        .order_by(SupportTicket.status.desc(), SupportTicket.last_message_at.desc())
        .limit(10)
    )
    return [_summary(row) for row in rows]


def customer_ticket(
    session: Session, actor: VerifiedCustomerPrincipal, ticket_id: UUID, *, limit: int = 8
) -> TicketView:
    user_id = require_customer(session, actor)
    ticket = _owned(session, user_id, ticket_id, lock=False)
    return TicketView(
        _summary(ticket), _messages(session, ticket.id, limit), can_reopen(session, ticket)
    )


def _attachment_of(session: Session, message_id: UUID) -> tuple[SupportTicket, StoredFile]:
    message = session.get(SupportTicketMessage, message_id)
    ticket = session.get(SupportTicket, message.ticket_id) if message else None
    record = (
        session.get(StoredFile, message.attachment_id)
        if message and message.attachment_id
        else None
    )
    if ticket is None or record is None or record.status != "stored":
        raise LookupError("Attachment not found")
    return ticket, record


def customer_attachment(
    session: Session, actor: VerifiedCustomerPrincipal, message_id: UUID
) -> StoredFile:
    user_id = require_customer(session, actor)
    ticket, record = _attachment_of(session, message_id)
    if ticket.user_id != user_id:
        raise LookupError("Attachment not found")
    return record


# Admin operations. The admin is resolved from the verified Telegram customer principal or the
# authenticated Admin Web session (revoked/expired sessions and deactivated admins fail here).


def require_support_admin(
    session: Session, actor: SupportActor, permission: PermissionCode
) -> UUID:
    if isinstance(actor, AuthenticatedAdmin):
        admin_id = current_admin_id(session, actor)
        require_permission(session, admin_id, permission)
        return admin_id
    return require_telegram_admin(session, actor, permission)


Queue = Literal["waiting", "mine", "unassigned", "closed"]


def admin_queue(
    session: Session, actor: SupportActor, queue: Queue, *, page: int = 0
) -> tuple[list[TicketSummary], bool]:
    admin_id = require_support_admin(session, actor, PermissionCode.SUPPORT_TICKETS_READ)
    if not 0 <= page <= 1000:
        raise ValueError("Invalid page")
    query = select(SupportTicket)
    if queue == "closed":
        query = query.where(SupportTicket.status == "closed").order_by(
            SupportTicket.closed_at.desc(), SupportTicket.id
        )
    else:
        query = query.where(SupportTicket.status == "open")
        if queue == "mine":
            query = query.where(SupportTicket.assigned_admin_id == admin_id)
        elif queue == "unassigned":
            query = query.where(SupportTicket.assigned_admin_id.is_(None))
        else:
            query = query.where(SupportTicket.awaiting == "admin")
        query = query.order_by(
            SupportTicket.priority.asc(), SupportTicket.last_message_at.asc(), SupportTicket.id
        )
    rows = list(session.scalars(query.offset(page * QUEUE_PAGE).limit(QUEUE_PAGE + 1)))
    return [_summary(row) for row in rows[:QUEUE_PAGE]], len(rows) > QUEUE_PAGE


@dataclass(frozen=True)
class CustomerContext:
    user_id: UUID
    telegram_id: int | None
    username: str | None
    active: bool
    blocked: bool
    # None when the admin lacks that section's own read grant (ticket access alone is not enough).
    services: list[tuple[str, str, datetime | None]] | None
    orders: list[tuple[str, str, int, datetime]] | None
    wallet: tuple[int, int] | None


@dataclass(frozen=True)
class PaymentContext:
    """Payment-support handoff context; shown only to payment reviewers (spec §4.2)."""

    title: str
    status: str
    expected_amount_rial: int
    bank_name: str
    deadline: datetime
    receipts: int
    late_claimed: bool
    decision: str | None


@dataclass(frozen=True)
class AdminTicketView:
    ticket: TicketSummary
    customer: CustomerContext
    messages: list[MessageView]
    assignee: str | None
    history: list[tuple[str, datetime]]
    can_manage: bool
    payment: PaymentContext | None = None


def _payment_context(
    session: Session, ticket: SupportTicket, admin_id: UUID
) -> PaymentContext | None:
    if ticket.payment_attempt_id is None or not has_permission(
        session, admin_id, PermissionCode.PAYMENT_REVIEW_READ
    ):
        return None
    from flexvpn.models import LatePaymentClaim, PaymentAttempt, PaymentReceipt, PaymentReview
    from flexvpn.payments import attempt_purpose

    attempt = session.get(PaymentAttempt, ticket.payment_attempt_id)
    if attempt is None:
        return None
    return PaymentContext(
        attempt_purpose(session, attempt)[1],
        attempt.status,
        attempt.expected_amount_rial,
        attempt.bank_name,
        attempt.deadline,
        int(
            session.scalar(
                select(func.count())
                .select_from(PaymentReceipt)
                .where(PaymentReceipt.attempt_id == attempt.id)
            )
            or 0
        ),
        session.scalar(select(LatePaymentClaim.id).where(LatePaymentClaim.attempt_id == attempt.id))
        is not None,
        session.scalar(
            select(PaymentReview.decision).where(PaymentReview.attempt_id == attempt.id)
        ),
    )


def _admin_label(session: Session, admin_id: UUID | None) -> str | None:
    if admin_id is None:
        return None
    row = session.execute(
        select(TelegramIdentity.telegram_id, TelegramIdentity.username)
        .join(Admin, Admin.user_id == TelegramIdentity.user_id)
        .where(Admin.id == admin_id)
    ).first()
    if row is None:
        return "ادمین"
    return f"@{row.username}" if row.username else str(row.telegram_id)


def _service_rows(session: Session, user_id: UUID) -> list[tuple[str, str, datetime | None]]:
    services = []
    for sub, label in session.execute(
        select(Subscription, ServicePresentation.label)
        .outerjoin(
            ServicePresentation,
            (ServicePresentation.subscription_id == Subscription.id)
            & ServicePresentation.released_at.is_(None),
        )
        .where(Subscription.user_id == user_id)
        .order_by(Subscription.created_at.desc())
        .limit(5)
    ).tuples():
        restriction = session.get(SubscriptionRestriction, sub.id)
        state = sub.state if restriction is None else f"{sub.state}/{restriction.reason.lower()}"
        services.append((label or str(sub.id)[:8], state, sub.expiry_at))
    return services


def _customer_context(session: Session, user_id: UUID, admin_id: UUID) -> CustomerContext:
    from flexvpn.wallet import read_wallets

    identity = session.scalar(select(TelegramIdentity).where(TelegramIdentity.user_id == user_id))
    user = session.get(User, user_id)
    assert user is not None
    services = None
    scope = permission_scope(session, admin_id, PermissionCode.SUBSCRIPTIONS_READ)
    if scope is not None and CustomerScope(admin_id, scope).visible(session, user_id):
        services = _service_rows(session, user_id)
    orders = None
    # Order and wallet reads have no customer-scoped (OWN) form, so only a GLOBAL grant counts.
    if has_permission(session, admin_id, PermissionCode.ORDERS_READ):
        orders = [
            (name or "—", status, amount, created)
            for name, status, amount, created in session.execute(
                select(
                    Product.name,
                    ServiceOrder.status,
                    ServiceOrder.service_amount_rial,
                    ServiceOrder.created_at,
                )
                .join(Product, Product.id == ServiceOrder.product_id)
                .where(ServiceOrder.purchaser_user_id == user_id)
                .order_by(ServiceOrder.created_at.desc())
                .limit(5)
            )
        ]
    wallet = None
    if has_permission(session, admin_id, PermissionCode.WALLET_ADMIN_READ):
        balances = (
            {
                item.source.value: item.available_balance_rial
                for item in read_wallets(session, VerifiedCustomerPrincipal(user_id))
            }
            if identity
            else {}
        )
        wallet = (balances.get("cash", 0), balances.get("promotional", 0))
    return CustomerContext(
        user_id,
        identity.telegram_id if identity else None,
        identity.username if identity else None,
        user.is_active,
        bool(session.scalar(select(CustomerBlock.blocked).where(CustomerBlock.user_id == user_id))),
        services,
        orders,
        wallet,
    )


def admin_ticket(
    session: Session, actor: SupportActor, ticket_id: UUID, *, limit: int = 6
) -> AdminTicketView:
    admin_id = require_support_admin(session, actor, PermissionCode.SUPPORT_TICKETS_READ)
    ticket = session.get(SupportTicket, ticket_id, populate_existing=True)
    if ticket is None:
        raise LookupError("Ticket not found")
    history = [
        (action, created)
        for action, created in session.execute(
            select(SupportTicketEvent.action, SupportTicketEvent.created_at)
            .where(SupportTicketEvent.ticket_id == ticket.id)
            .order_by(SupportTicketEvent.created_at.desc())
            .limit(6)
        )
    ]
    return AdminTicketView(
        _summary(ticket),
        _customer_context(session, ticket.user_id, admin_id),
        _messages(session, ticket.id, limit),
        _admin_label(session, ticket.assigned_admin_id),
        history,
        has_permission(session, admin_id, PermissionCode.SUPPORT_TICKETS_MANAGE),
        _payment_context(session, ticket, admin_id),
    )


def admin_attachment(session: Session, actor: SupportActor, message_id: UUID) -> StoredFile:
    require_support_admin(session, actor, PermissionCode.SUPPORT_TICKETS_READ)
    return _attachment_of(session, message_id)[1]


def _managed(
    session: Session, actor: SupportActor, ticket_id: UUID, expected_version: int
) -> tuple[UUID, SupportTicket]:
    admin_id = require_support_admin(session, actor, PermissionCode.SUPPORT_TICKETS_MANAGE)
    ticket = _locked(session, ticket_id)
    if ticket.version != expected_version:
        raise StaleTicket("Ticket changed")
    return admin_id, ticket


def _audit(session: Session, admin_id: UUID, action: AuditAction, ticket: SupportTicket) -> None:
    record_admin_action(
        session,
        actor_admin_id=admin_id,
        action=action,
        target_type=AuditTarget.TICKET,
        target_id=ticket.id,
    )


def admin_reply(
    session: Session,
    actor: SupportActor,
    ticket_id: UUID,
    expected_version: int,
    *,
    body: str | None,
    attachment_id: UUID | None = None,
    source_key: str | None = None,
) -> SupportTicket:
    text, source = _body(body), _source(source_key)
    if text is None and attachment_id is None:
        raise ValueError("Message required")
    admin_id = require_support_admin(session, actor, PermissionCode.SUPPORT_TICKETS_MANAGE)
    ticket = _locked(session, ticket_id)
    if _duplicate(session, source) is not None:
        return ticket
    if ticket.version != expected_version:
        raise StaleTicket("Ticket changed")
    if ticket.status != "open":
        raise TicketClosed("Ticket closed")
    _attachment(session, attachment_id)
    session.add(
        SupportTicketMessage(
            ticket_id=ticket.id,
            author_kind="admin",
            author_admin_id=admin_id,
            body=text,
            attachment_id=attachment_id,
            source_key=source,
        )
    )
    ticket.awaiting, ticket.last_message_at = "customer", _now(session)
    ticket.version += 1
    if ticket.assigned_admin_id is None:
        ticket.assigned_admin_id = admin_id
        _event(session, ticket, "assigned", admin_id=admin_id, assigned_admin_id=admin_id)
    _event(session, ticket, "admin_replied", admin_id=admin_id)
    _audit(session, admin_id, AuditAction.TICKET_REPLIED, ticket)
    session.flush()
    _notify_customer(session, ticket, "admin_replied")
    return ticket


def admin_assign(
    session: Session,
    actor: SupportActor,
    ticket_id: UUID,
    expected_version: int,
    assignee_admin_id: UUID | None,
) -> SupportTicket:
    admin_id, ticket = _managed(session, actor, ticket_id, expected_version)
    if assignee_admin_id is not None:
        assignee = session.get(Admin, assignee_admin_id)
        if (
            assignee is None
            or not assignee.is_active
            or not has_permission(session, assignee_admin_id, PermissionCode.SUPPORT_TICKETS_READ)
        ):
            raise AssigneeUnavailable("Assignee unavailable")
    if ticket.assigned_admin_id == assignee_admin_id:
        return ticket
    ticket.assigned_admin_id, ticket.version = assignee_admin_id, ticket.version + 1
    _event(
        session,
        ticket,
        "assigned" if assignee_admin_id else "unassigned",
        admin_id=admin_id,
        assigned_admin_id=assignee_admin_id,
    )
    _audit(session, admin_id, AuditAction.TICKET_ASSIGNED, ticket)
    session.flush()
    return ticket


def admin_priority(
    session: Session,
    actor: SupportActor,
    ticket_id: UUID,
    expected_version: int,
    priority: Literal["normal", "high"],
) -> SupportTicket:
    if priority not in ("normal", "high"):
        raise ValueError("Invalid priority")
    admin_id, ticket = _managed(session, actor, ticket_id, expected_version)
    if ticket.priority == priority:
        return ticket
    ticket.priority, ticket.version = priority, ticket.version + 1
    _event(session, ticket, "priority_changed", admin_id=admin_id, priority=priority)
    _audit(session, admin_id, AuditAction.TICKET_PRIORITY_CHANGED, ticket)
    session.flush()
    return ticket


def admin_close(
    session: Session, actor: SupportActor, ticket_id: UUID, expected_version: int
) -> SupportTicket:
    admin_id, ticket = _managed(session, actor, ticket_id, expected_version)
    if ticket.status == "closed":
        return ticket
    ticket.status, ticket.closed_at, ticket.closed_by = "closed", _now(session), "admin"
    ticket.version += 1
    _event(session, ticket, "closed", admin_id=admin_id)
    _audit(session, admin_id, AuditAction.TICKET_CLOSED, ticket)
    session.flush()
    _notify_customer(session, ticket, "ticket_closed")
    return ticket


def admin_reopen(
    session: Session, actor: SupportActor, ticket_id: UUID, expected_version: int
) -> SupportTicket:
    admin_id, ticket = _managed(session, actor, ticket_id, expected_version)
    if ticket.status == "open":
        return ticket
    ticket.status, ticket.closed_at, ticket.closed_by = "open", None, None
    ticket.awaiting, ticket.version = "admin", ticket.version + 1
    _event(session, ticket, "reopened", admin_id=admin_id)
    _audit(session, admin_id, AuditAction.TICKET_REOPENED, ticket)
    session.flush()
    return ticket


def assignable_admins(
    session: Session, actor: SupportActor, *, limit: int = 10
) -> list[tuple[UUID, str]]:
    require_support_admin(session, actor, PermissionCode.SUPPORT_TICKETS_MANAGE)
    result = []
    for admin in session.scalars(
        select(Admin).where(Admin.is_active.is_(True)).order_by(Admin.created_at, Admin.id)
    ):
        if has_permission(session, admin.id, PermissionCode.SUPPORT_TICKETS_READ):
            result.append((admin.id, _admin_label(session, admin.id) or "ادمین"))
            if len(result) == limit:
                break
    return result
