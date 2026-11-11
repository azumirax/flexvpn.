"""One-time gift-renewal codes.

A code only names one service as the target of a gift renewal. It grants no access to the
service, its link/config, history or management. Only the SHA-256 digest is stored; the raw
code (120 bits of entropy) is shown once to the owner at issuance and never logged.

Lifecycle: active -> revoked | expired | bound. Owner decision (Issue #95): a code is *bound*
(consumed) only by the successful settlement of its renewal order (`payment_settlement.
settle_order` -> `consume_for_order`), never by previews, order creation, opening the payment
page, cancellation or an expired payment window. Creating the order only names the code
(`GiftConfirmation.locator_version`) after every revalidation passed, so an unpaid order leaves
the code usable. The order fixes its plan and price; the code still names only the service and
its owner. Several open orders may name one code: the first settlement binds it with a
conditional UPDATE under the order lock, and any other settlement is refused as a ValueError,
which the payment pipeline routes to manual review (cash credit) instead of a second renewal.
A settled order replays its settlement, so a repeated settlement never binds twice.
"""

import base64
import hashlib
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from flexvpn.customer_controls import require_membership
from flexvpn.gifts import ConfirmedGift, VerifiedGiftRenewalTarget, _buyer, _preview
from flexvpn.identity import VerifiedCustomerPrincipal, require_customer
from flexvpn.models import RenewalCode, ServiceOrder, ServicePresentation, Subscription
from flexvpn.sms_config import now, pipeline_lock

CODE_TTL = timedelta(hours=48)
_PATTERN = re.compile(r"[A-Z2-7]{24}")

MESSAGES = {
    "invalid": "کد معتبر نیست.",
    "expired": "این کد منقضی شده است.",
    "used": "این کد قبلاً استفاده شده است.",
    "revoked": "این کد لغو شده است.",
    "unavailable": "این سرویس در حال حاضر قابل تمدید نیست.",
}


class RenewalCodeError(PermissionError):
    def __init__(self, reason: str) -> None:
        super().__init__(MESSAGES[reason])
        self.reason = reason


@dataclass(frozen=True)
class IssuedRenewalCode:
    raw: str
    expires_at: datetime


@dataclass(frozen=True)
class ResolvedRenewalCode:
    """Safe purchaser-facing data plus the opaque server handle for the next steps."""

    code_id: UUID
    label: str
    state: str
    beneficiary_telegram_id: int
    beneficiary_username: str | None


def _digest(normalized: str) -> str:
    return hashlib.sha256(normalized.encode("ascii")).hexdigest()


def _normalize(raw: object) -> str | None:
    if not isinstance(raw, str) or len(raw) > 64:
        return None
    value = re.sub(r"[\s\-]", "", raw).upper()
    return value if _PATTERN.fullmatch(value) else None


def _format(raw24: str) -> str:
    return "-".join(raw24[i : i + 4] for i in range(0, 24, 4))


def _status(code: RenewalCode, at: datetime) -> str:
    if code.revoked_at is not None:
        return "revoked"
    if code.bound_order_id is not None:
        return "used"
    if code.expires_at <= at:
        return "expired"
    return "active"


def _owned_paid_service(session: Session, actor: VerifiedCustomerPrincipal, sid: UUID) -> UUID:
    from flexvpn.refunds import assert_service_available

    user = require_customer(session, actor)
    require_membership(session, user)
    sub = session.get(Subscription, sid, populate_existing=True)
    if sub is None or sub.user_id != user or sub.kind != "paid":
        raise LookupError("Service not found")
    try:
        assert_service_available(session, sid)
    except ValueError as error:
        raise RenewalCodeError("unavailable") from error
    return user


def _revoke_active(session: Session, subscription_id: UUID, at: datetime) -> bool:
    result = session.execute(
        update(RenewalCode)
        .where(
            RenewalCode.subscription_id == subscription_id,
            RenewalCode.revoked_at.is_(None),
            RenewalCode.bound_order_id.is_(None),
        )
        .values(revoked_at=at)
    )
    return bool(result.rowcount)  # type: ignore[attr-defined]


def _require_renewable(session: Session, subscription_id: UUID) -> None:
    """Issue #78 (spec §6.4): a service of a legacy connection is never renewed, so no code is
    issued for it and an earlier code no longer resolves (its order would be refused anyway)."""
    from flexvpn.orders import LegacyRenewalClosed, renewal_closed

    if renewal_closed(session, subscription_id):
        raise LegacyRenewalClosed()


def issue_code(
    session: Session, actor: VerifiedCustomerPrincipal, subscription_id: UUID
) -> IssuedRenewalCode:
    """Owner-only. Replaces (revokes) the previous unused code for the same service."""
    pipeline_lock(session)
    user = _owned_paid_service(session, actor, subscription_id)
    _require_renewable(session, subscription_id)
    at = now(session)
    _revoke_active(session, subscription_id, at)
    raw24 = base64.b32encode(secrets.token_bytes(15)).decode("ascii")
    session.add(
        RenewalCode(
            subscription_id=subscription_id,
            beneficiary_user_id=user,
            code_digest=_digest(raw24),
            created_at=at,
            expires_at=at + CODE_TTL,
        )
    )
    session.flush()
    return IssuedRenewalCode(_format(raw24), at + CODE_TTL)


def revoke_code(session: Session, actor: VerifiedCustomerPrincipal, subscription_id: UUID) -> bool:
    pipeline_lock(session)
    require_membership(session, require_customer(session, actor))
    sub = session.get(Subscription, subscription_id)
    if sub is None or sub.user_id != require_customer(session, actor):
        raise LookupError("Service not found")
    return _revoke_active(session, subscription_id, now(session))


def has_active_code(
    session: Session, actor: VerifiedCustomerPrincipal, subscription_id: UUID
) -> bool:
    user = require_customer(session, actor)
    code = session.scalar(
        select(RenewalCode).where(
            RenewalCode.subscription_id == subscription_id,
            RenewalCode.beneficiary_user_id == user,
            RenewalCode.revoked_at.is_(None),
            RenewalCode.bound_order_id.is_(None),
            RenewalCode.expires_at > now(session),
        )
    )
    return code is not None


def _target(code: RenewalCode) -> VerifiedGiftRenewalTarget:
    return VerifiedGiftRenewalTarget(code.subscription_id, code.beneficiary_user_id, code.id)


class RenewalCodeConsumed(ValueError):
    """The code was already used by another paid order, revoked or expired before this order."""


class RenewalCodeRegistry:
    """CurrentGiftLink implementation: the target is current while its code is active."""

    def is_current(self, session: Session, target: VerifiedGiftRenewalTarget) -> bool:
        code = session.get(RenewalCode, target.locator_version, populate_existing=True)
        return (
            code is not None
            and (code.subscription_id, code.beneficiary_user_id)
            == (target.subscription_id, target.beneficiary_user_id)
            and _status(code, now(session)) == "active"
        )

    def consume(
        self, session: Session, target: VerifiedGiftRenewalTarget, order: ServiceOrder
    ) -> None:
        """Bind at settlement. The code must have been active when the order was created (a late
        payment of an order created in time still renews) and still be unbound and unrevoked;
        an order created before this rule that already holds the code replays."""
        code = session.get(RenewalCode, target.locator_version, populate_existing=True)
        if code is not None and code.bound_order_id == order.id:
            return
        result = session.execute(
            update(RenewalCode)
            .where(
                RenewalCode.id == target.locator_version,
                RenewalCode.subscription_id == order.target_subscription_id,
                RenewalCode.beneficiary_user_id == order.beneficiary_user_id,
                RenewalCode.revoked_at.is_(None),
                RenewalCode.bound_order_id.is_(None),
                RenewalCode.expires_at > order.created_at,
            )
            .values(
                bound_order_id=order.id,
                purchaser_user_id=order.purchaser_user_id,
                bound_at=now(session),
            )
        )
        if result.rowcount != 1:  # type: ignore[attr-defined]
            raise RenewalCodeConsumed("Renewal code is no longer available for this order")


REGISTRY = RenewalCodeRegistry()


def _named_code(session: Session, order: ServiceOrder) -> RenewalCode | None:
    """The renewal code a code-gift order names, or None for every other order.

    Renewal codes are the only production CurrentGiftLink and are never deleted; a locator
    that is not a renewal code belongs to another (synthetic) registry and is not ours."""
    from flexvpn.models import GiftConfirmation

    gift = session.get(GiftConfirmation, order.id)
    if gift is None or gift.locator_version is None:
        return None
    return session.get(RenewalCode, gift.locator_version, populate_existing=True)


def require_code_available(session: Session, order: ServiceOrder) -> None:
    """Before funding or a new payment window: the order's code can still be bound by it.

    Stops a customer from paying for an order whose code another order already used (or the
    owner revoked); settlement re-checks atomically in `consume`."""
    code = _named_code(session, order)
    if code is None:
        return
    if (
        code.bound_order_id not in (None, order.id)
        or code.revoked_at is not None
        or code.expires_at <= order.created_at
    ):
        raise RenewalCodeConsumed("Renewal code is no longer available for this order")


def consume_for_order(session: Session, order: ServiceOrder) -> None:
    """Settlement hook: bind the renewal code named by a code-gift order (no-op otherwise)."""
    code = _named_code(session, order)
    if code is None:
        return
    if order.target_subscription_id is None:
        raise RenewalCodeConsumed("Renewal code is no longer available for this order")
    REGISTRY.consume(
        session,
        VerifiedGiftRenewalTarget(order.target_subscription_id, order.beneficiary_user_id, code.id),
        order,
    )


def resolve_code(
    session: Session, actor: VerifiedCustomerPrincipal, raw: str
) -> ResolvedRenewalCode:
    """Read-only preview for the paying customer; does not consume the code."""
    from flexvpn.refunds import assert_service_available

    buyer = _buyer(session, actor)
    normalized = _normalize(raw)
    code = (
        session.scalar(select(RenewalCode).where(RenewalCode.code_digest == _digest(normalized)))
        if normalized
        else None
    )
    if code is None:
        raise RenewalCodeError("invalid")
    status = _status(code, now(session))
    if status != "active":
        raise RenewalCodeError(status)
    _require_renewable(session, code.subscription_id)
    try:
        assert_service_available(session, code.subscription_id)
        preview = _preview(session, buyer, code.beneficiary_user_id, "current_link")
    except (ValueError, PermissionError) as error:
        raise RenewalCodeError("unavailable") from error
    sub = session.get(Subscription, code.subscription_id, populate_existing=True)
    if sub is None or sub.user_id != code.beneficiary_user_id or sub.kind != "paid":
        raise RenewalCodeError("unavailable")
    label = session.scalar(
        select(ServicePresentation.label).where(
            ServicePresentation.subscription_id == code.subscription_id
        )
    )
    return ResolvedRenewalCode(
        code.id,
        label or "سرویس",
        sub.state,
        preview.identity.telegram_id,
        preview.identity.username,
    )


def confirmation_for(
    session: Session, actor: VerifiedCustomerPrincipal, code_id: UUID
) -> ConfirmedGift:
    """Server-owned confirmation; activity is revalidated inside order creation."""
    buyer = _buyer(session, actor)
    code = session.get(RenewalCode, code_id)
    if code is None:
        raise RenewalCodeError("invalid")
    target = _target(code)
    return ConfirmedGift(
        _preview(session, buyer, code.beneficiary_user_id, "current_link"), target, REGISTRY
    )


def subscription_for(session: Session, code_id: UUID) -> Subscription:
    code = session.get(RenewalCode, code_id)
    sub = session.get(Subscription, code.subscription_id) if code else None
    if code is None or sub is None or not REGISTRY.is_current(session, _target(code)):
        raise RenewalCodeError("invalid")
    return sub
