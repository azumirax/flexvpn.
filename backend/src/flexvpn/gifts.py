"""Internal gift boundary. Verified handoffs are never accepted from customer JSON.

Renewal targets come from `renewal_codes` (one-time owner-issued codes), which implements
CurrentGiftLink; no subscription/config link is ever resolved or accepted.
"""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from flexvpn.audit import AuditAction, record_order_action
from flexvpn.customer_controls import require_membership
from flexvpn.identity import VerifiedCustomerPrincipal, require_customer
from flexvpn.models import (
    CustomerBlock,
    GiftConfirmation,
    PaidFulfillment,
    ProviderOperation,
    RefundCase,
    ServiceOrder,
    Subscription,
    SubscriptionRestriction,
    SubscriptionTerm,
    TelegramIdentity,
    User,
)
from flexvpn.outbox import enqueue
from flexvpn.sms_config import now, pipeline_lock

UNAVAILABLE = "گیرنده در حال حاضر امکان دریافت هدیه ندارد"
USERNAME_FRESHNESS = timedelta(hours=24)


class InvalidRecipientLookup(PermissionError):
    """The typed text is not a numeric Telegram ID or username at all (nothing was looked up)."""

    def __init__(self) -> None:
        super().__init__(UNAVAILABLE)


class SelfGift(PermissionError):
    """The purchaser named their own account; says nothing about any other customer."""

    def __init__(self) -> None:
        super().__init__(UNAVAILABLE)


class RecipientView(BaseModel):
    model_config = ConfigDict(frozen=True)
    telegram_id: int
    username: str | None


@dataclass(frozen=True)
class ResolvedGiftRecipient:
    """Server-owned preview context; only identity is shown to the purchaser."""

    purchaser_user_id: UUID
    beneficiary_user_id: UUID
    identity: RecipientView
    method: str


@dataclass(frozen=True)
class VerifiedGiftRenewalTarget:
    """Trusted renewal-code resolution, not an authorization claim from a client.

    locator_version is the non-secret internal renewal-code record id, never the raw code.
    The issuer must revalidate it in the confirmation transaction through CurrentGiftLink.
    """

    subscription_id: UUID
    beneficiary_user_id: UUID
    locator_version: UUID

    def __post_init__(self) -> None:
        if not all(
            isinstance(v, UUID)
            for v in (self.subscription_id, self.beneficiary_user_id, self.locator_version)
        ):
            raise TypeError("Verified current-link target required")


class CurrentGiftLink(Protocol):
    def is_current(self, session: Session, target: VerifiedGiftRenewalTarget) -> bool:
        """Check authoritative local registry under the pipeline lock; no network I/O."""
        ...

    def consume(
        self, session: Session, target: VerifiedGiftRenewalTarget, order: ServiceOrder
    ) -> None:
        """At settlement, atomically bind the target to the paid order; raise if it is no
        longer available (Issue #95: an unpaid order never consumes it)."""
        ...


@dataclass(frozen=True)
class ConfirmedGift:
    recipient: ResolvedGiftRecipient
    target: VerifiedGiftRenewalTarget | None = None
    current_link: CurrentGiftLink | None = None

    def fingerprint(self) -> dict[str, object]:
        return {
            "recipient": self.recipient.identity.model_dump(),
            "method": self.recipient.method,
            "locator_version": str(self.target.locator_version) if self.target else None,
        }


def recipient_available(session: Session, user_id: UUID) -> bool:
    return (
        session.scalar(
            select(User.id)
            .join(TelegramIdentity, TelegramIdentity.user_id == User.id)
            .where(
                User.id == user_id,
                User.is_active.is_(True),
                ~select(CustomerBlock.user_id)
                .where(CustomerBlock.user_id == user_id, CustomerBlock.blocked.is_(True))
                .exists(),
            )
        )
        is not None
    )


def _identity(session: Session, user_id: UUID) -> TelegramIdentity:
    value = session.scalar(
        select(TelegramIdentity)
        .where(TelegramIdentity.user_id == user_id)
        .execution_options(populate_existing=True)
    )
    if value is None or not recipient_available(session, user_id):
        raise PermissionError(UNAVAILABLE)
    return value


def _buyer(session: Session, actor: VerifiedCustomerPrincipal) -> UUID:
    pipeline_lock(session)
    user = require_customer(session, actor)
    require_membership(session, user)
    return user


def _preview(session: Session, buyer: UUID, recipient: UUID, method: str) -> ResolvedGiftRecipient:
    if buyer == recipient:
        raise SelfGift()
    identity = _identity(session, recipient)
    return ResolvedGiftRecipient(
        buyer,
        recipient,
        RecipientView(telegram_id=identity.telegram_id, username=identity.username),
        method,
    )


def resolve_recipient(
    session: Session, actor: VerifiedCustomerPrincipal, lookup: str
) -> ResolvedGiftRecipient:
    buyer = _buyer(session, actor)
    if not isinstance(lookup, str) or len(lookup) > 64:
        raise InvalidRecipientLookup()
    value = lookup.strip()
    # int handles Persian/Arabic decimal digits; signed/oversized IDs remain invalid.
    if value.isdecimal():
        number = int(value)
        if not 0 < number < 2**63:
            raise InvalidRecipientLookup()
        ids = list(
            session.scalars(select(TelegramIdentity).where(TelegramIdentity.telegram_id == number))
        )
        method = "telegram_id"
    else:
        from sqlalchemy import func

        username = value.removeprefix("@")
        if not re.fullmatch(r"[A-Za-z0-9_]{1,32}", username):
            raise InvalidRecipientLookup()
        ids = list(
            session.scalars(
                select(TelegramIdentity).where(
                    func.lower(TelegramIdentity.username) == username.lower()
                )
            )
        )
        method = "username"
    if len(ids) != 1:
        raise PermissionError(UNAVAILABLE)
    identity = ids[0]
    if method == "username" and (
        identity.username_verified_at is None
        or identity.username_verified_at < now(session) - USERNAME_FRESHNESS
    ):
        raise PermissionError(UNAVAILABLE)
    return _preview(session, buyer, identity.user_id, method)


def resolve_renewal_target(
    session: Session,
    actor: VerifiedCustomerPrincipal,
    target: VerifiedGiftRenewalTarget,
    current_link: CurrentGiftLink,
) -> ResolvedGiftRecipient:
    buyer = _buyer(session, actor)
    _check_target(session, target, current_link)
    return _preview(session, buyer, target.beneficiary_user_id, "current_link")


def _check_target(
    session: Session,
    target: VerifiedGiftRenewalTarget,
    current_link: CurrentGiftLink,
) -> Subscription:
    from flexvpn.refunds import assert_service_available

    if not isinstance(target, VerifiedGiftRenewalTarget):
        raise TypeError("Verified current-link target required")
    if not current_link.is_current(session, target):
        raise PermissionError(UNAVAILABLE)
    sub = session.get(Subscription, target.subscription_id, populate_existing=True)
    if sub is None or sub.user_id != target.beneficiary_user_id or sub.kind != "paid":
        raise PermissionError(UNAVAILABLE)
    assert_service_available(session, sub.id)
    return sub


def validate_confirmation(
    session: Session,
    buyer: UUID,
    beneficiary: UUID,
    target_id: UUID | None,
    confirmation: ConfirmedGift | None,
) -> None:
    if not isinstance(confirmation, ConfirmedGift):
        raise PermissionError("Recipient confirmation required")
    preview = confirmation.recipient
    if (preview.purchaser_user_id, preview.beneficiary_user_id) != (buyer, beneficiary):
        raise PermissionError(UNAVAILABLE)
    current = _preview(session, buyer, beneficiary, preview.method)
    if current.identity != preview.identity:
        raise PermissionError(UNAVAILABLE)
    if preview.method == "username":
        resolved = resolve_recipient(
            session, VerifiedCustomerPrincipal(buyer), preview.identity.username or ""
        )
        if resolved.beneficiary_user_id != beneficiary:
            raise PermissionError(UNAVAILABLE)
    if target_id is not None:
        if (
            confirmation.target is None
            or confirmation.current_link is None
            or confirmation.target.subscription_id != target_id
            or confirmation.target.beneficiary_user_id != beneficiary
            or preview.method != "current_link"
        ):
            raise PermissionError("Verified current-link target required")
        _check_target(session, confirmation.target, confirmation.current_link)
    elif confirmation.target is not None or preview.method not in {"telegram_id", "username"}:
        raise PermissionError(UNAVAILABLE)


def save_confirmation(session: Session, order: ServiceOrder, confirmation: ConfirmedGift) -> None:
    sender = _identity(session, order.purchaser_user_id)
    recipient = confirmation.recipient.identity
    session.add(
        GiftConfirmation(
            order_id=order.id,
            recipient_telegram_id=recipient.telegram_id,
            recipient_username=recipient.username,
            sender_telegram_id=sender.telegram_id,
            sender_username=sender.username,
            method=confirmation.recipient.method,
            locator_version=confirmation.target.locator_version if confirmation.target else None,
        )
    )
    session.flush()
    # The target was revalidated as current above; it is consumed only when this order settles
    # (renewal_codes.consume_for_order), so an unpaid or cancelled order does not burn it.
    record_order_action(
        session,
        actor_user_id=order.purchaser_user_id,
        action=AuditAction.GIFT_CONFIRMED,
        order_id=order.id,
    )


def create_gift_order(
    session: Session,
    actor: VerifiedCustomerPrincipal,
    *,
    key: str,
    product_id: UUID,
    confirmation: ConfirmedGift,
) -> "GiftView":
    from flexvpn.orders import OrderInput, OrderKind, create_order

    if not isinstance(confirmation, ConfirmedGift):
        raise TypeError("Server-owned recipient confirmation required")
    order = create_order(
        session,
        actor,
        key=key,
        data=OrderInput(
            product_id=product_id,
            beneficiary_user_id=confirmation.recipient.beneficiary_user_id,
            kind=OrderKind.RENEWAL if confirmation.target else OrderKind.PURCHASE,
            target_subscription_id=confirmation.target.subscription_id
            if confirmation.target
            else None,
        ),
        confirmation=confirmation,
    )
    return read_gift(session, actor, order.id)


def fulfillment_status(session: Session, order: ServiceOrder) -> str:
    case = session.scalar(select(RefundCase).where(RefundCase.order_id == order.id))
    if case and case.state != "REJECTED":
        return "refund_pending" if case.state == "PENDING_REVIEW" else "refunded"
    if order.status != "paid":
        return "awaiting_payment" if order.status in {"pending", "reserved"} else order.status
    term = session.scalar(select(SubscriptionTerm).where(SubscriptionTerm.source_ref == order.id))
    sid = term.subscription_id if term else order.target_subscription_id
    restriction = session.get(SubscriptionRestriction, sid) if sid else None
    if restriction and restriction.reason in ("VOLUNTARY_DELETE", "ENDED_REMOVED"):
        return "deleted"
    if not recipient_available(session, order.beneficiary_user_id):
        return "delivery_unavailable"
    delivery = session.get(PaidFulfillment, order.id)
    if delivery is not None and delivery.state == "manual_review":
        return "delivery_review"
    operation = session.scalar(
        select(ProviderOperation).where(ProviderOperation.business_key == order.id)
    )
    if operation and operation.status == "succeeded":
        return "delivered"
    if operation and operation.status in {"failed", "uncertain"}:
        return "delivery_review"
    return "awaiting_preparation"


class GiftView(BaseModel):
    model_config = ConfigDict(frozen=True)
    order_id: UUID
    recipient: RecipientView
    kind: str
    product_version_id: UUID
    traffic_bytes: int
    duration_days: int
    amount_rial: int
    payment_status: str
    fulfillment_status: str
    refund_status: str | None
    confirmed_at: datetime


def gift_view(session: Session, order: ServiceOrder, gift: GiftConfirmation) -> GiftView:
    case = session.scalar(select(RefundCase).where(RefundCase.order_id == order.id))
    return GiftView(
        order_id=order.id,
        recipient=RecipientView(
            telegram_id=gift.recipient_telegram_id, username=gift.recipient_username
        ),
        kind=order.kind,
        product_version_id=order.product_version_id,
        traffic_bytes=order.traffic_bytes,
        duration_days=order.duration_days,
        amount_rial=order.service_amount_rial,
        payment_status=order.status,
        fulfillment_status=fulfillment_status(session, order),
        refund_status=case.state if case else None,
        confirmed_at=gift.confirmed_at,
    )


def read_gift(session: Session, actor: VerifiedCustomerPrincipal, order_id: UUID) -> GiftView:
    from flexvpn.orders import _owned

    order = _owned(session, require_customer(session, actor), order_id)
    gift = session.get(GiftConfirmation, order_id)
    if gift is None:
        raise LookupError("Gift not found")
    return gift_view(session, order, gift)


def notify_gift(session: Session, order_id: UUID, event: str) -> None:
    gift = session.get(GiftConfirmation, order_id)
    if gift is None:
        return
    order = session.get(ServiceOrder, order_id)
    assert order is not None
    for audience, user_id in (
        ("purchaser", order.purchaser_user_id),
        ("recipient", order.beneficiary_user_id),
    ):
        payload: dict[str, str | int | bool | None] = {
            "order_id": str(order.id),
            "template": f"gift_{event}_{audience}",
        }
        if audience == "recipient":
            payload.update(
                sender_telegram_id=gift.sender_telegram_id,
                sender_username=gift.sender_username,
                traffic_bytes=order.traffic_bytes,
                duration_days=order.duration_days,
            )
        enqueue(
            session,
            event_type=f"gift.{event}",
            aggregate_type="user",
            aggregate_id=user_id,
            payload=payload,
            deduplication_key=f"gift.{event}.{audience}.{order.id}",
        )


class ReceivedGiftView(BaseModel):
    model_config = ConfigDict(frozen=True)
    sender: RecipientView
    kind: str
    traffic_bytes: int
    duration_days: int
    fulfillment_status: str


def read_received_gift(
    session: Session, actor: VerifiedCustomerPrincipal, order_id: UUID
) -> ReceivedGiftView:
    user = require_customer(session, actor)
    order, gift = session.get(ServiceOrder, order_id), session.get(GiftConfirmation, order_id)
    if order is None or gift is None or order.beneficiary_user_id != user or order.status != "paid":
        raise LookupError("Gift not found")
    return ReceivedGiftView(
        sender=RecipientView(telegram_id=gift.sender_telegram_id, username=gift.sender_username),
        kind=order.kind,
        traffic_bytes=order.traffic_bytes,
        duration_days=order.duration_days,
        fulfillment_status=fulfillment_status(session, order),
    )


def require_subscription_owner(
    session: Session, actor: VerifiedCustomerPrincipal, subscription_id: UUID
) -> UUID:
    """Future config/link readers must use service ownership, never purchaser history."""
    user = require_customer(session, actor)
    require_membership(session, user)
    sub = session.get(Subscription, subscription_id)
    if sub is None or sub.user_id != user:
        raise LookupError("Service not found")
    return sub.id
