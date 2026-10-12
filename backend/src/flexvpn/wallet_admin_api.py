"""Admin surfaces for Phase 6 wallet settings, top-up requests and customer transfers."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Header, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_, select

from flexvpn import customer_controls as controls
from flexvpn import customer_wallet
from flexvpn.access import PermissionCode
from flexvpn.admin_auth import CurrentAdmin
from flexvpn.admin_sessions import require_admin_permission
from flexvpn.customer_admin_api import Database, Reference
from flexvpn.finance_admin_api import Customer, _customers
from flexvpn.models import WalletTopup, WalletTransfer

router = APIRouter(prefix="/admin", tags=["wallet administration"])
Key = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=200)]


@router.post("/customer-controls/wallet", response_model=Reference)
def save_wallet(
    data: controls.WalletConfiguration, key: Key, session: Database, actor: CurrentAdmin
) -> Reference:
    return Reference(id=controls.save_configuration(session, actor, key=key, data=data))


@router.post("/customer-controls/checkout", response_model=Reference)
def save_checkout(
    data: controls.CheckoutConfiguration, key: Key, session: Database, actor: CurrentAdmin
) -> Reference:
    return Reference(id=controls.save_configuration(session, actor, key=key, data=data))


class TopupRow(BaseModel):
    id: UUID
    customer: Customer
    amount_rial: int
    bonus_rate_bps: int
    bonus_rial: int
    status: str
    payment_state: str | None
    created_at: datetime


@router.get("/wallet-topups", response_model=list[TopupRow])
def topups(
    session: Database,
    actor: CurrentAdmin,
    user_id: UUID | None = None,
    status: Literal["pending", "credited", "cash_credited", "cancelled", "expired"] | None = None,
    limit: int = Query(50, ge=1, le=200),
) -> list[TopupRow]:
    require_admin_permission(session, actor, PermissionCode.WALLET_ADMIN_READ)
    query = select(WalletTopup).order_by(WalletTopup.created_at.desc()).limit(limit)
    if user_id is not None:
        query = query.where(WalletTopup.user_id == user_id)
    if status is not None:
        query = query.where(WalletTopup.status == status)
    rows = list(session.scalars(query))
    people = _customers(session, (row.user_id for row in rows))
    result = []
    for row in rows:
        view = customer_wallet._topup_view(session, row)
        result.append(
            TopupRow(
                id=row.id,
                customer=people[row.user_id],
                amount_rial=row.amount_rial,
                bonus_rate_bps=row.bonus_rate_bps,
                bonus_rial=row.bonus_rial,
                status=row.status,
                payment_state=view.payment_state,
                created_at=row.created_at,
            )
        )
    return result


class TransferRow(BaseModel):
    id: UUID
    sender: Customer
    recipient: Customer
    amount_rial: int
    created_at: datetime
    reversed_at: datetime | None
    reversal_reason: str | None


@router.get("/wallet-transfers", response_model=list[TransferRow])
def transfers(
    session: Database,
    actor: CurrentAdmin,
    user_id: UUID | None = None,
    limit: int = Query(50, ge=1, le=200),
) -> list[TransferRow]:
    require_admin_permission(session, actor, PermissionCode.WALLET_ADMIN_READ)
    query = select(WalletTransfer).order_by(WalletTransfer.created_at.desc()).limit(limit)
    if user_id is not None:
        query = query.where(
            or_(
                WalletTransfer.sender_user_id == user_id,
                WalletTransfer.recipient_user_id == user_id,
            )
        )
    rows = list(session.scalars(query))
    people = _customers(
        session, [u for row in rows for u in (row.sender_user_id, row.recipient_user_id)]
    )
    return [
        TransferRow(
            id=row.id,
            sender=people[row.sender_user_id],
            recipient=people[row.recipient_user_id],
            amount_rial=row.amount_rial,
            created_at=row.created_at,
            reversed_at=row.reversed_at,
            reversal_reason=row.reversal_reason,
        )
        for row in rows
    ]


class ReversalInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=1, max_length=1000)


@router.post("/wallet-transfers/{transfer_id}/reverse", response_model=Reference)
def reverse(
    transfer_id: UUID, data: ReversalInput, key: Key, session: Database, actor: CurrentAdmin
) -> Reference:
    return Reference(
        id=customer_wallet.reverse_transfer(
            session, actor, transfer_id, key=key, reason=data.reason
        )
    )
