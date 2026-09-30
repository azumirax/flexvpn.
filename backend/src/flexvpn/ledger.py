"""Internal accounting boundary. Caller owns commit; no external work runs here."""

from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from flexvpn.models import JournalEntry, JournalLine, LedgerAccount


class AccountClass(StrEnum):
    ASSET = "asset"
    LIABILITY = "liability"
    EQUITY = "equity"
    INCOME = "income"
    EXPENSE = "expense"


class LineInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_id: UUID
    side: str = Field(pattern=r"^(debit|credit)$")
    amount_rials: int = Field(strict=True, gt=0, le=2**63 - 1)


def require_transaction(session: Session) -> None:
    if not session.in_transaction():
        raise ValueError("A caller-owned transaction is required")


def create_account(
    session: Session, *, code: str, name: str, classification: AccountClass
) -> LedgerAccount:
    require_transaction(session)
    account = LedgerAccount(code=code, name=name, classification=AccountClass(classification).value)
    session.add(account)
    session.flush()
    return account


def create_entry(
    session: Session,
    *,
    description: str,
    lines: list[LineInput],
    business_reference: str | None = None,
    corrects_entry_id: UUID | None = None,
    correction_kind: str | None = None,
) -> JournalEntry:
    require_transaction(session)
    entry = JournalEntry(
        description=description,
        business_reference=business_reference,
        corrects_entry_id=corrects_entry_id,
        correction_kind=correction_kind,
    )
    session.add(entry)
    session.flush()
    for line in lines:
        session.add(JournalLine(entry_id=entry.id, **LineInput.model_validate(line).model_dump()))
    session.flush()
    return entry


def read_entry(session: Session, entry_id: UUID) -> tuple[JournalEntry, list[JournalLine]]:
    entry = session.get(JournalEntry, entry_id)
    if entry is None:
        raise LookupError("Journal entry not found")
    lines = list(
        session.scalars(
            select(JournalLine).where(JournalLine.entry_id == entry_id).order_by(JournalLine.id)
        )
    )
    return entry, lines


def validate_draft(session: Session, entry_id: UUID) -> JournalEntry:
    require_transaction(session)
    entry = session.scalar(
        select(JournalEntry)
        .where(JournalEntry.id == entry_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if entry is None:
        raise LookupError("Journal entry not found")
    if entry.status != "draft":
        raise ValueError("Only draft entries can post")
    _, lines = read_entry(session, entry_id)
    debit = sum(line.amount_rials for line in lines if line.side == "debit")
    credit = sum(line.amount_rials for line in lines if line.side == "credit")
    if not debit or debit != credit:
        raise ValueError("Journal must have equal positive debit and credit totals")
    return entry


def post_entry(session: Session, entry_id: UUID) -> JournalEntry:
    entry = validate_draft(session, entry_id)
    entry.status = "posted"
    entry.posted_at = session.scalar(select(func.clock_timestamp()))
    session.flush()  # PostgreSQL independently checks the balance at this transition.
    return entry


def reverse_entry(
    session: Session, entry_id: UUID, *, description: str, business_reference: str | None = None
) -> JournalEntry:
    require_transaction(session)
    original, lines = read_entry(session, entry_id)
    if original.status != "posted":
        raise ValueError("Only posted entries can be reversed")
    reversal = create_entry(
        session,
        description=description,
        business_reference=business_reference,
        corrects_entry_id=entry_id,
        correction_kind="reversal",
        lines=[
            LineInput(
                account_id=line.account_id,
                side="credit" if line.side == "debit" else "debit",
                amount_rials=line.amount_rials,
            )
            for line in lines
        ],
    )
    return post_entry(session, reversal.id)
