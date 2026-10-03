"""Safe gift relationship visibility under server-session RBAC."""

from uuid import UUID

from fastapi import APIRouter, Query
from sqlalchemy import select

from flexvpn.access import PermissionCode
from flexvpn.admin_auth import CurrentAdmin
from flexvpn.admin_sessions import require_admin_permission
from flexvpn.customer_admin_api import Database
from flexvpn.gifts import gift_view
from flexvpn.models import GiftConfirmation, ServiceOrder, SubscriptionTerm

router = APIRouter(prefix="/admin/gifts", tags=["gift management"])


def _view(session: Database, order: ServiceOrder, gift: GiftConfirmation) -> dict[str, object]:
    term = session.scalar(select(SubscriptionTerm).where(SubscriptionTerm.source_ref == order.id))
    return {
        **gift_view(session, order, gift).model_dump(mode="json"),
        "purchaser_user_id": str(order.purchaser_user_id),
        "beneficiary_user_id": str(order.beneficiary_user_id),
        "subscription_id": term.subscription_id if term else order.target_subscription_id,
    }


@router.get("")
def gifts(
    session: Database,
    actor: CurrentAdmin,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    purchaser_user_id: UUID | None = None,
    beneficiary_user_id: UUID | None = None,
) -> list[dict[str, object]]:
    require_admin_permission(session, actor, PermissionCode.GIFTS_READ)
    query = select(ServiceOrder, GiftConfirmation).join(GiftConfirmation)
    if purchaser_user_id:
        query = query.where(ServiceOrder.purchaser_user_id == purchaser_user_id)
    if beneficiary_user_id:
        query = query.where(ServiceOrder.beneficiary_user_id == beneficiary_user_id)
    return [
        _view(session, order, gift)
        for order, gift in session.execute(
            query.order_by(GiftConfirmation.confirmed_at.desc(), ServiceOrder.id)
            .limit(limit)
            .offset(offset)
        )
    ]


@router.get("/{order_id}")
def gift(order_id: UUID, session: Database, actor: CurrentAdmin) -> dict[str, object]:
    require_admin_permission(session, actor, PermissionCode.GIFTS_READ)
    order, confirmation = (
        session.get(ServiceOrder, order_id),
        session.get(GiftConfirmation, order_id),
    )
    if order is None or confirmation is None:
        raise LookupError("Gift not found")
    return _view(session, order, confirmation)
