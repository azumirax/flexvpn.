"""Settlement guard for orders created with a gift-renewal code (feature removed).

Gift-renewal codes are no longer issued or accepted. A code only named one service as the
target of a gift renewal and was free; a gift-renewal order created before the removal still
pays and renews normally. Owner decision (Issue #95): the code is bound (consumed) only by the
successful settlement of its order, so of several open orders naming one code only the first
settlement renews; any other is refused as a ValueError, which the payment pipeline routes to
manual review (cash credit). A settled order replays its settlement and never binds twice.
"""

from sqlalchemy import update
from sqlalchemy.orm import Session

from flexvpn.models import GiftConfirmation, RenewalCode, ServiceOrder
from flexvpn.sms_config import now


class RenewalCodeConsumed(ValueError):
    """The code was already used by another paid order, revoked or expired before this order."""


def _named_code(session: Session, order: ServiceOrder) -> RenewalCode | None:
    """The renewal code a code-gift order names, or None for every other order."""
    gift = session.get(GiftConfirmation, order.id)
    if gift is None or gift.locator_version is None:
        return None
    return session.get(RenewalCode, gift.locator_version, populate_existing=True)


def require_code_available(session: Session, order: ServiceOrder) -> None:
    """Before funding or a new payment window: the order's code can still be bound by it."""
    code = _named_code(session, order)
    if code is not None and (
        code.bound_order_id not in (None, order.id)
        or code.revoked_at is not None
        or code.expires_at <= order.created_at
    ):
        raise RenewalCodeConsumed("Renewal code is no longer available for this order")


def consume_for_order(session: Session, order: ServiceOrder) -> None:
    """Settlement hook: bind the renewal code named by a code-gift order (no-op otherwise).

    The code must have been active when the order was created (a late payment of an order
    created in time still renews) and still be unbound and unrevoked."""
    code = _named_code(session, order)
    if code is None or code.bound_order_id == order.id:
        return
    result = session.execute(
        update(RenewalCode)
        .where(
            RenewalCode.id == code.id,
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
