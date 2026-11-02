"""Session/RBAC/CSRF protected refund management, with masked list/detail views."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import Select, or_, select
from sqlalchemy.orm import Session

from flexvpn import refunds
from flexvpn.access import PermissionCode
from flexvpn.admin_auth import CurrentAdmin
from flexvpn.admin_sessions import AuthenticatedAdmin, require_admin_permission
from flexvpn.customer_admin_api import Database, Key, Reference
from flexvpn.models import (
    AdminAuditLog,
    OrderSettlement,
    PaymentAttempt,
    PaymentReceipt,
    RefundCard,
    RefundCase,
    RefundEffect,
    RefundPayout,
    ServiceOrder,
    TelegramIdentity,
)
from flexvpn.storage import FileService, LocalPrivateStorage

router = APIRouter(prefix="/admin/refunds", tags=["refund management"])


class RequestInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: UUID
    category: Literal["ORDINARY", "SERVICE_NOT_DELIVERED"] = "ORDINARY"
    card: SecretStr | None = None


class ReviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approve: bool = Field(strict=True)
    reason: str | None = Field(default=None, max_length=1000)


class PayoutInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reference: str | None = Field(default=None, max_length=200)
    note: str | None = Field(default=None, max_length=1000)


@router.get("/policy")
def policy(session: Database, actor: CurrentAdmin) -> dict[str, object]:
    require_admin_permission(session, actor, PermissionCode.REFUNDS_READ)
    value = refunds.current_policy(session)
    return {
        "id": value.id,
        "enabled": value.enabled,
        "time_seconds": value.time_seconds,
        "traffic_bytes": value.traffic_bytes,
        "policy_text": value.policy_text,
    }


@router.post("/policy", response_model=Reference)
def publish(
    data: refunds.PolicyInput, key: Key, session: Database, actor: CurrentAdmin
) -> Reference:
    return Reference(id=refunds.publish_policy(session, actor, key=key, data=data))


def view(case: RefundCase, card: RefundCard | None) -> dict[str, object]:
    return {
        "id": case.id,
        "order_id": case.order_id,
        "user_id": case.user_id,
        "subscription_id": case.subscription_id,
        "state": case.state,
        "category": case.category,
        "cash_rial": case.cash_rial,
        "promo_rial": case.promo_rial,
        "bank_rial": case.bank_rial,
        "created_at": case.created_at,
        "decided_at": case.decided_at,
        "rejection_reason": case.rejection_reason,
        "reviewer_admin_id": case.reviewer_admin_id,
        "claimed_card_masked": "************" + card.card_number[-4:] if card else None,
    }


@router.get("")
def cases(
    session: Database,
    actor: CurrentAdmin,
    state: str | None = None,
    user_id: UUID | None = None,
    search: str | None = Query(None, max_length=100),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> list[dict[str, object]]:
    require_admin_permission(session, actor, PermissionCode.REFUNDS_READ)
    query = select(RefundCase).order_by(RefundCase.created_at.desc(), RefundCase.id)
    if state:
        query = query.where(RefundCase.state == state)
    if user_id:
        query = query.where(RefundCase.user_id == user_id)
    if search:
        identities = select(TelegramIdentity.user_id).where(
            TelegramIdentity.username.ilike(f"%{search}%")
        )
        if search.isascii() and search.isdigit() and int(search) < 2**63:
            identities = select(TelegramIdentity.user_id).where(
                or_(
                    TelegramIdentity.telegram_id == int(search),
                    TelegramIdentity.username.ilike(f"%{search}%"),
                )
            )
        query = query.where(RefundCase.user_id.in_(identities))
    return [
        view(c, session.get(RefundCard, c.id))
        for c in session.scalars(query.limit(limit).offset(offset))
    ]


@router.post("", response_model=Reference)
def create(data: RequestInput, key: Key, session: Database, actor: CurrentAdmin) -> Reference:
    return Reference(
        id=refunds.request_refund(
            session, actor, data.order_id, key=key, card=data.card, category=data.category
        )
    )


@router.get("/{refund_id}")
def detail(refund_id: UUID, session: Database, actor: CurrentAdmin) -> dict[str, object]:
    require_admin_permission(session, actor, PermissionCode.REFUNDS_READ)
    case = session.get(RefundCase, refund_id)
    if case is None:
        raise LookupError("Refund not found")
    result = view(case, session.get(RefundCard, refund_id))
    order = session.get(ServiceOrder, case.order_id)
    settlement = session.get(OrderSettlement, case.order_id)
    assert order is not None and settlement is not None
    result.update(
        {
            "eligibility": case.evidence,
            "policy_id": case.policy_id,
            "product_version_id": order.product_version_id,
            "list_price_rial": order.selling_price_rial,
            "discount_rial": order.discount_amount_rial,
            "payment_id": settlement.payment_id,
            "effects": [
                {
                    "kind": e.kind,
                    "amount_rial": e.amount_rial,
                    "journal_entry_id": e.journal_entry_id,
                    "source_key": e.source_key,
                    "restored_grant_id": e.restored_grant_id,
                }
                for e in session.scalars(
                    select(RefundEffect).where(RefundEffect.refund_id == refund_id)
                )
            ],
            "audit": [
                {"action": a.action, "actor_admin_id": a.actor_admin_id, "created_at": a.created_at}
                for a in session.scalars(
                    select(AdminAuditLog)
                    .where(AdminAuditLog.target_id == refund_id)
                    .order_by(AdminAuditLog.created_at)
                )
            ],
        }
    )
    payout = session.get(RefundPayout, refund_id)
    result["payout"] = (
        {"reference": payout.reference, "note": payout.note, "created_at": payout.created_at}
        if payout
        else None
    )
    return result


def _order_receipts(
    session: Session, actor: AuthenticatedAdmin, refund_id: UUID
) -> Select[tuple[PaymentReceipt]]:
    require_admin_permission(session, actor, PermissionCode.REFUNDS_READ)
    require_admin_permission(session, actor, PermissionCode.PAYMENT_REVIEW_READ)
    case = session.get(RefundCase, refund_id)
    if case is None:
        raise LookupError("Refund not found")
    return (
        select(PaymentReceipt)
        .join(PaymentAttempt, PaymentAttempt.id == PaymentReceipt.attempt_id)
        .where(PaymentAttempt.order_id == case.order_id)
    )


@router.get("/{refund_id}/receipts")
def receipts(refund_id: UUID, session: Database, actor: CurrentAdmin) -> list[UUID]:
    query = _order_receipts(session, actor, refund_id)
    return [receipt.id for receipt in session.scalars(query.order_by(PaymentReceipt.id))]


@router.get("/{refund_id}/receipts/{receipt_id}")
def receipt_file(
    refund_id: UUID, receipt_id: UUID, request: Request, session: Database, actor: CurrentAdmin
) -> Response:
    """G12: one receipt image of the refunded order, with the same rules as the review relay."""
    receipt = session.scalar(
        _order_receipts(session, actor, refund_id).where(PaymentReceipt.id == receipt_id)
    )
    if receipt is None:
        raise LookupError("Receipt not found in this refund")
    files = FileService(
        request.app.state.database_engine,
        LocalPrivateStorage(request.app.state.settings.private_storage_root),
    )
    with files.open(receipt.file_id) as stream:
        content = stream.read()
    return Response(
        content,
        media_type=receipt.content_type,
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": "attachment",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/{refund_id}/claimed-card")
def card(refund_id: UUID, session: Database, actor: CurrentAdmin) -> dict[str, str]:
    return {"claimed_card": refunds.claimed_card(session, actor, refund_id).get_secret_value()}


@router.post("/{refund_id}/review", response_model=Reference)
def review(
    refund_id: UUID, data: ReviewInput, key: Key, session: Database, actor: CurrentAdmin
) -> Reference:
    return Reference(
        id=refunds.review_refund(session, actor, refund_id, key=key, **data.model_dump())
    )


@router.post("/{refund_id}/payout-paid", response_model=Reference)
def payout(
    refund_id: UUID, data: PayoutInput, key: Key, session: Database, actor: CurrentAdmin
) -> Reference:
    return Reference(
        id=refunds.mark_payout_paid(
            session, actor, refund_id, key=key, reference=data.reference, note=data.note
        )
    )
