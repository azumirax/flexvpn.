"""Bank credits without a matching invoice (#41): classification, listing, notes, reconciliation.

A credit that no exact-amount invoice on its card can own stays an independent, immutable
record. An authorized admin who has independently found the deposit in the bank account may
credit it, exactly once and for exactly its amount, to one verified customer's CASH wallet.
That uses the same single-use evidence claim as every settlement (``sms_evidence_consumptions``
keyed by the SMS), so the credit can never also fund an order, a top-up or a review decision.
Nothing here runs automatically.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import ColumnElement, and_, exists, func, or_, select
from sqlalchemy.orm import Session

from flexvpn.access import PermissionCode
from flexvpn.admin_sessions import AdminActor
from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.idempotency import Outcome, execute_once
from flexvpn.ledger import LineInput, create_entry, post_entry
from flexvpn.models import (
    Bank,
    ReviewSmsEvidence,
    SmsCreditNote,
    SmsCreditReconciliation,
    SmsDevice,
    SmsDismissal,
    SmsEvent,
    SmsEvidenceConsumption,
    SmsProcessing,
    TelegramIdentity,
    User,
)
from flexvpn.outbox import enqueue
from flexvpn.sms_config import authorize, pipeline_lock

AMBIGUITY = frozenset(
    {
        "MULTIPLE_CANDIDATES",
        "DESTINATION_AMBIGUOUS",
        "BANK_TIME_AT_CREATION",
        "BANK_TIME_AT_DEADLINE",
        "BANK_TIME_MISSING",
        "BANK_TIME_INCONSISTENT",
    }
)


class ReconciliationConflict(ValueError):
    """The reconciliation cannot apply as asked; ``code`` is a stable machine code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def credit_class(result: SmsProcessing, claim: SmsEvidenceConsumption | None) -> str:
    """EXACT_CANDIDATE, AMBIGUOUS, UNMATCHED, SETTLED or RECONCILED; other outcomes as stored.

    Read-time view over stored outcomes: rows written before 2026-10-21 that the old any-amount
    fallback sent to REVIEW still carry NO_CANDIDATE and read as UNMATCHED, unrewritten.
    """
    if claim is not None:
        return "SETTLED" if claim.payment_id else "RECONCILED"
    if result.outcome == "UNMATCHED" or (
        result.outcome == "REVIEW" and "NO_CANDIDATE" in result.reasons
    ):
        return "UNMATCHED"
    if result.outcome == "REVIEW":
        ambiguous = AMBIGUITY & set(result.reasons) or len(result.candidate_ids) > 1
        return "AMBIGUOUS" if ambiguous else "EXACT_CANDIDATE"
    return result.outcome


def _unmatched() -> ColumnElement[bool]:
    return and_(
        SmsEvent.event_type == "sms:received",
        SmsEvent.is_test.is_(False),
        SmsProcessing.category == "CREDIT",
        or_(
            SmsProcessing.outcome.in_(["UNMATCHED", "RECONCILED"]),
            and_(
                SmsProcessing.outcome == "REVIEW",
                SmsProcessing.reasons.contains(["NO_CANDIDATE"]),
            ),
        ),
    )


@dataclass(frozen=True)
class UnmatchedFilters:
    received_from: datetime | None = None
    received_to: datetime | None = None
    bank_id: UUID | None = None
    destination_id: UUID | None = None
    amount_toman: int | None = None
    status: Literal["all", "open", "reviewed", "reconciled", "settled"] = "all"


def list_unmatched(
    session: Session, actor: AdminActor, filters: UnmatchedFilters, *, page: int, page_size: int
) -> tuple[list[dict[str, object]], int]:
    """Newest first, bounded by the page; masked card numbers are added by the HTTP layer."""
    authorize(session, actor, PermissionCode.SMS_READ)
    conditions: list[ColumnElement[bool]] = [_unmatched()]
    if filters.received_from is not None:
        conditions.append(SmsEvent.received_at >= filters.received_from)
    if filters.received_to is not None:
        conditions.append(SmsEvent.received_at < filters.received_to)
    if filters.bank_id is not None:
        conditions.append(SmsProcessing.bank_id == filters.bank_id)
    if filters.destination_id is not None:
        conditions.append(SmsProcessing.destination_id == filters.destination_id)
    if filters.amount_toman is not None:
        conditions.append(SmsProcessing.amount_rial == filters.amount_toman * 10)
    claimed = exists().where(SmsEvidenceConsumption.event_id == SmsEvent.id)
    reviewed = exists().where(SmsCreditNote.event_id == SmsEvent.id, SmsCreditNote.reviewed)
    if filters.status == "open":
        conditions += [~claimed, ~reviewed]
    elif filters.status == "reviewed":
        conditions += [~claimed, reviewed]
    elif filters.status == "reconciled":
        conditions.append(
            exists().where(
                SmsEvidenceConsumption.event_id == SmsEvent.id,
                SmsEvidenceConsumption.reconciliation_id.is_not(None),
            )
        )
    elif filters.status == "settled":
        conditions.append(
            exists().where(
                SmsEvidenceConsumption.event_id == SmsEvent.id,
                SmsEvidenceConsumption.payment_id.is_not(None),
            )
        )
    base = (
        select(SmsEvent, SmsProcessing, SmsDevice.label, Bank.name)
        .join(SmsProcessing, SmsProcessing.event_id == SmsEvent.id)
        .join(SmsDevice, SmsDevice.id == SmsEvent.device_id)
        .outerjoin(Bank, Bank.id == SmsProcessing.bank_id)
        .where(and_(*conditions))
    )
    total = session.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = session.execute(
        base.order_by(SmsEvent.received_at.desc(), SmsEvent.id)
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).tuples()
    items: list[dict[str, object]] = []
    for event, result, device_label, bank_name in rows:
        claim = session.get(SmsEvidenceConsumption, event.id)
        reconciliation = (
            session.get(SmsCreditReconciliation, claim.reconciliation_id)
            if claim and claim.reconciliation_id
            else None
        )
        notes = list(
            session.scalars(
                select(SmsCreditNote)
                .where(SmsCreditNote.event_id == event.id)
                .order_by(SmsCreditNote.created_at)
            )
        )
        items.append(
            {
                "event_id": event.id,
                "bank_id": result.bank_id,
                "bank_name": bank_name,
                "destination_id": result.destination_id,
                "amount_rial": result.amount_rial,
                "bank_at": result.bank_at,
                "received_at": event.received_at,
                "device_received_at": event.device_received_at,
                "device_label": device_label,
                "sim_number": event.sim_number,
                "outcome": result.outcome,
                "reasons": result.reasons,
                "match_class": credit_class(result, claim),
                "consumed": claim is not None,
                "reconcilable": claim is None and result.destination_id is not None,
                "reconciliation": {
                    "user_id": reconciliation.user_id,
                    "amount_rial": reconciliation.amount_rial,
                    "actor_admin_id": reconciliation.actor_admin_id,
                    "created_at": reconciliation.created_at,
                }
                if reconciliation
                else None,
                "reviewed": any(n.reviewed for n in notes),
                "notes": [
                    {
                        "actor_admin_id": n.actor_admin_id,
                        "reviewed": n.reviewed,
                        "note": n.note,
                        "created_at": n.created_at,
                    }
                    for n in notes
                ],
            }
        )
    return items, int(total)


def _credit(session: Session, event_id: UUID, *, lock: bool) -> tuple[SmsEvent, SmsProcessing]:
    event = session.get(SmsEvent, event_id, with_for_update=lock)
    result = session.get(SmsProcessing, event_id)
    if event is None or result is None:
        raise LookupError("Bank credit not found")
    if event.is_test or event.event_type != "sms:received" or result.category != "CREDIT":
        raise ReconciliationConflict("test_evidence" if event.is_test else "not_a_credit")
    return event, result


class NoteInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)
    note: str = Field(min_length=3, max_length=2000)
    reviewed: bool = Field(default=False, strict=True)


def add_note(session: Session, actor: AdminActor, event_id: UUID, data: NoteInput) -> UUID:
    """Append a note; ``reviewed`` marks the credit as checked. Notes are never edited."""
    authorize(session, actor, PermissionCode.PAYMENT_REJECT)
    data = NoteInput.model_validate(data)
    _credit(session, event_id, lock=False)
    note = SmsCreditNote(
        event_id=event_id, actor_admin_id=actor.admin_id, reviewed=data.reviewed, note=data.note
    )
    session.add(note)
    session.flush()
    record_admin_action(
        session,
        actor_admin_id=actor.admin_id,
        action=AuditAction.SMS_CREDIT_NOTED,
        target_type=AuditTarget.SMS_CREDIT,
        target_id=event_id,
    )
    return note.id


def dismissable() -> ColumnElement[bool]:
    """An SMS an admin may remove from the lists: already interpreted, never part of a payment,
    a review or a reconciliation, with no candidate order, and not a real bank deposit (those
    keep their own «بررسی شد» or wallet-credit path, so no customer money is hidden)."""
    return and_(
        SmsEvent.event_type == "sms:received",
        or_(SmsEvent.is_test, SmsProcessing.category != "CREDIT"),
        SmsProcessing.outcome.in_(["UNMATCHED", "RETAINED", "WOULD_MATCH", "WOULD_REJECT"]),
        func.coalesce(func.jsonb_array_length(SmsProcessing.candidate_ids), 0) == 0,
        ~exists().where(SmsEvidenceConsumption.event_id == SmsEvent.id),
        ~exists().where(ReviewSmsEvidence.event_id == SmsEvent.id),
        ~exists().where(SmsDismissal.event_id == SmsEvent.id),
    )


def dismiss_sms(session: Session, actor: AdminActor, event_ids: list[UUID]) -> int:
    """Remove eligible SMS from the Admin lists (one or many); others are left untouched.
    Returns how many were removed."""
    authorize(session, actor, PermissionCode.SMS_MANAGE)
    pipeline_lock(session)  # no matcher run can link an SMS while it is being removed
    chosen = list(
        session.scalars(
            select(SmsEvent.id)
            .join(SmsProcessing, SmsProcessing.event_id == SmsEvent.id)
            .where(SmsEvent.id.in_(set(event_ids)), dismissable())
            .order_by(SmsEvent.id)
        )
    )
    for event_id in chosen:
        session.add(SmsDismissal(event_id=event_id, actor_admin_id=actor.admin_id))
        record_admin_action(
            session,
            actor_admin_id=actor.admin_id,
            action=AuditAction.SMS_ARCHIVED,
            target_type=AuditTarget.SMS_CREDIT,
            target_id=event_id,
        )
    session.flush()
    return len(chosen)


def resolve_customer(session: Session, actor: AdminActor, telegram_id: int) -> dict[str, object]:
    """The active customer behind a Telegram ID, for the admin to confirm before crediting."""
    authorize(session, actor, PermissionCode.PAYMENT_CASH_CREDIT)
    row = session.execute(
        select(TelegramIdentity, User)
        .join(User, User.id == TelegramIdentity.user_id)
        .where(TelegramIdentity.telegram_id == telegram_id)
    ).first()
    if row is None or not row[1].is_active:
        raise LookupError("Customer not found")
    identity, user = row
    return {"user_id": user.id, "telegram_id": identity.telegram_id, "username": identity.username}


class ReconciliationInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)
    user_id: UUID
    # Typed by the admin in rial, as on the bank statement; must equal the bank credit exactly
    # (a deliberate re-entry, not a copy of the SMS amount).
    amount_rial: int = Field(strict=True, gt=0, le=2**63 - 1)
    # The admin confirms having found this deposit in the bank account itself.
    bank_verified: bool = Field(strict=True)
    reason: str = Field(min_length=10, max_length=2000)
    bank_reference: str | None = Field(default=None, min_length=1, max_length=200)


def reconcile_credit(
    session: Session, actor: AdminActor, event_id: UUID, data: ReconciliationInput, *, key: str
) -> UUID:
    """Credit one unmatched bank credit to one customer's CASH wallet, atomically and once.

    One transaction: posted two-line journal (card's bank asset debit, cash wallet credit),
    the reconciliation row, the SMS's single financial claim, audit and the customer notice.
    Concurrent admins serialize on the payment pipeline lock; the SMS primary key of the claim
    rejects any second effect, and a deferred database trigger rechecks the whole record.
    """
    data = ReconciliationInput.model_validate(data)
    authorize(session, actor, PermissionCode.PAYMENT_CASH_CREDIT)
    pipeline_lock(session)

    def effect() -> Outcome:
        from flexvpn.payment_settlement import accounting_account
        from flexvpn.wallet import lock_wallets

        event, result = _credit(session, event_id, lock=True)
        if session.get(SmsEvidenceConsumption, event_id) is not None:
            raise ReconciliationConflict("evidence_consumed")
        if credit_class(result, None) != "UNMATCHED":
            # A credit with an exact-amount invoice is decided in that invoice's review.
            raise ReconciliationConflict("not_unmatched")
        if result.destination_id is None or result.amount_rial is None:
            raise ReconciliationConflict("destination_unknown")
        if not data.bank_verified:
            raise ReconciliationConflict("bank_verification_required")
        if data.amount_rial != result.amount_rial:
            raise ReconciliationConflict("amount_mismatch")
        user = session.get(User, data.user_id)
        identity = session.scalar(
            select(TelegramIdentity.user_id).where(TelegramIdentity.user_id == data.user_id)
        )
        if user is None or not user.is_active or identity is None:
            raise ReconciliationConflict("customer_not_found")
        cash = next(w for w in lock_wallets(session, user.id) if w.source == "cash")
        entry = create_entry(
            session,
            description="Verified unmatched bank credit to cash wallet",
            business_reference=f"sms.reconcile.{event.id}",
            lines=[
                LineInput(
                    account_id=accounting_account(
                        session, f"bank.{result.destination_id.hex}", "asset"
                    ),
                    side="debit",
                    amount_rials=result.amount_rial,
                ),
                LineInput(
                    account_id=cash.account_id, side="credit", amount_rials=result.amount_rial
                ),
            ],
        )
        post_entry(session, entry.id)
        reconciliation = SmsCreditReconciliation(
            event_id=event.id,
            user_id=user.id,
            destination_id=result.destination_id,
            amount_rial=result.amount_rial,
            journal_entry_id=entry.id,
            actor_admin_id=actor.admin_id,
            reason=data.reason,
            bank_reference=data.bank_reference,
        )
        session.add(reconciliation)
        session.flush()
        session.add(SmsEvidenceConsumption(event_id=event.id, reconciliation_id=reconciliation.id))
        result.outcome = "RECONCILED"
        session.flush()
        record_admin_action(
            session,
            actor_admin_id=actor.admin_id,
            action=AuditAction.SMS_CREDIT_RECONCILED,
            target_type=AuditTarget.SMS_CREDIT,
            target_id=event.id,
        )
        enqueue(
            session,
            event_type="customer.credit_reconciled",
            aggregate_type="sms_credit_reconciliation",
            aggregate_id=reconciliation.id,
            payload={"reconciliation_id": str(reconciliation.id)},
            deduplication_key=f"customer.credit_reconciled.{reconciliation.id}",
        )
        return Outcome("sms_credit_reconciliation", reconciliation.id)

    return execute_once(
        session,
        scope=f"sms.reconcile.{actor.admin_id}",
        key=key,
        request={"event_id": str(event_id), **data.model_dump(mode="json")},
        effect=effect,
    ).result_id
