"""Gift-renewal orders as an earlier release created them (renewal codes were removed).

Existing gift renewals still settle, refund and roll back; this helper recreates one without the
removed issuance path.
"""

from uuid import UUID, uuid4

import pytest

from flexvpn import gifts, orders
from flexvpn.models import GiftConfirmation


def earlier_renewal_gift(s, purchaser, sub, *, key=None, product_id, code_id: UUID | None = None):
    """A gift renewal of `sub` created by `purchaser`; `code_id` names its renewal code (a random
    id stands for a code record the test does not need)."""
    locator = code_id or uuid4()

    def save(session, order, confirmation):
        sender = gifts._identity(session, order.purchaser_user_id)
        recipient = gifts._identity(session, order.beneficiary_user_id)
        session.add(
            GiftConfirmation(
                order_id=order.id,
                recipient_telegram_id=recipient.telegram_id,
                recipient_username=recipient.username,
                sender_telegram_id=sender.telegram_id,
                sender_username=sender.username,
                method="current_link",
                locator_version=locator,
            )
        )
        session.flush()

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(gifts, "validate_confirmation", lambda *args: None)
        patch.setattr(gifts, "save_confirmation", save)
        preview = gifts._preview(s, purchaser.user_id, sub.user_id, "current_link")
        order = orders.create_order(
            s,
            purchaser,
            key=key or str(uuid4()),
            data=orders.OrderInput(
                product_id=product_id,
                beneficiary_user_id=sub.user_id,
                kind=orders.OrderKind.RENEWAL,
                target_subscription_id=sub.id,
            ),
            confirmation=gifts.ConfirmedGift(preview),
        )
    return gifts.read_gift(s, purchaser, order.id)
