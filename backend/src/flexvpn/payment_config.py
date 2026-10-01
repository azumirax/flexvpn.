"""Internal administrative payment configuration. No public mutation routes.

Transfer data lives in Phase 2 private storage. Receiving address identity is
immutable: replace a card with a new destination, then archive the old one.
"""

import hashlib
import io
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from flexvpn.access import PermissionCode
from flexvpn.admin_sessions import AuthenticatedAdmin, require_admin_permission
from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.ledger import require_transaction
from flexvpn.models import Bank, BankDestination, PaymentPolicyVersion
from flexvpn.storage import FileService

SAFE_RECEIPT_TYPES = frozenset({"image/jpeg", "image/png", "application/pdf"})


class PaymentPolicyInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    window_seconds: int = Field(default=900, strict=True, gt=0, le=2**31 - 1)
    sms_grace_seconds: int = Field(default=900, strict=True, ge=0, le=86400)
    late_window_seconds: int = Field(default=3600, strict=True, gt=0, le=86400)
    initial_uplift_toman: int = Field(default=5, strict=True, ge=0, le=(2**63 - 1) // 10)
    step_toman: int = Field(default=5, strict=True, gt=0, le=(2**63 - 1) // 10)
    max_uplift_toman: int = Field(default=15, strict=True, ge=0, le=(2**63 - 1) // 10)
    receipt_max_bytes: int = Field(default=8 * 1024 * 1024, strict=True, gt=0, le=2**63 - 1)
    receipt_content_types: tuple[str, ...] = ("image/jpeg", "image/png", "application/pdf")

    @model_validator(mode="after")
    def valid_policy(self) -> "PaymentPolicyInput":
        if self.max_uplift_toman < self.initial_uplift_toman:
            raise ValueError("Maximum uplift must cover initial uplift")
        if (
            not self.receipt_content_types
            or not set(self.receipt_content_types) <= SAFE_RECEIPT_TYPES
        ):
            raise ValueError("Unsupported receipt content types")
        return self


class BankInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    key: str = Field(pattern=r"^[a-z0-9_-]{1,64}$")
    name: str = Field(min_length=1, max_length=200)
    icon_asset_id: UUID | None = None
    is_active: bool = Field(default=True, strict=True)


class TransferDetails(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)
    recipient_name: str = Field(min_length=1, max_length=200)
    number: SecretStr

    @model_validator(mode="after")
    def clean_number(self) -> "TransferDetails":
        import re

        if re.fullmatch(r"(?:IR)?[0-9]{6,34}", self.number.get_secret_value()) is None:
            raise ValueError("Clean ASCII transfer number required")
        return self


def _event(
    session: Session,
    actor: AuthenticatedAdmin,
    action: AuditAction,
    target: AuditTarget,
    identity: UUID,
) -> None:
    record_admin_action(
        session,
        actor_admin_id=actor.admin_id,
        action=action,
        target_type=target,
        target_id=identity,
    )


def _authorize(session: Session, actor: AuthenticatedAdmin) -> None:
    require_transaction(session)
    if not isinstance(actor, AuthenticatedAdmin):
        raise TypeError("Authenticated admin principal required")
    require_admin_permission(session, actor, PermissionCode.PAYMENTS_MANAGE)


def save_bank(
    session: Session, actor: AuthenticatedAdmin, data: BankInput, *, bank_id: UUID | None = None
) -> UUID:
    _authorize(session, actor)
    data = BankInput.model_validate(data)
    bank = session.get(Bank, bank_id, with_for_update=True) if bank_id else Bank()
    if bank is None:
        raise LookupError("Bank not found")
    for name, value in data.model_dump().items():
        setattr(bank, name, value)
    now = session.scalar(select(func.clock_timestamp()))
    assert isinstance(now, datetime)
    bank.updated_at = now
    session.add(bank)
    session.flush()
    _event(session, actor, AuditAction.BANK_SAVED, AuditTarget.BANK, bank.id)
    return bank.id


def publish_policy(session: Session, actor: AuthenticatedAdmin, data: PaymentPolicyInput) -> UUID:
    _authorize(session, actor)
    data = PaymentPolicyInput.model_validate(data)
    session.execute(text("SELECT pg_advisory_xact_lock(830008)"))
    current = session.scalar(
        select(PaymentPolicyVersion)
        .where(PaymentPolicyVersion.is_current)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if current:
        current.is_current = False
        session.flush()
    policy = PaymentPolicyVersion(
        window_seconds=data.window_seconds,
        sms_grace_seconds=data.sms_grace_seconds,
        late_window_seconds=data.late_window_seconds,
        initial_uplift_rial=data.initial_uplift_toman * 10,
        step_rial=data.step_toman * 10,
        max_uplift_rial=data.max_uplift_toman * 10,
        receipt_max_bytes=data.receipt_max_bytes,
        receipt_content_types=list(data.receipt_content_types),
    )
    session.add(policy)
    session.flush()
    _event(
        session, actor, AuditAction.PAYMENT_POLICY_PUBLISHED, AuditTarget.PAYMENT_POLICY, policy.id
    )
    return policy.id


def store_transfer_details(files: FileService, details: TransferDetails) -> UUID:
    """Trusted staging primitive, invoked only after admin authorization outside DB locks.

    This object accepts only fields necessary for customer transfer, no raw bank
    credentials. Future admin ingress must authorize before staging private bytes.
    """
    details = TransferDetails.model_validate(details)
    import json

    content = json.dumps(
        {"recipient_name": details.recipient_name, "number": details.number.get_secret_value()}
    ).encode()
    return files.store(io.BytesIO(content), content_type="application/vnd.flexvpn.transfer+json")


def read_transfer_details(files: FileService, file_id: UUID) -> TransferDetails:
    with files.open(file_id) as stream:
        return TransferDetails.model_validate_json(stream.read())


def create_destination(
    session: Session,
    actor: AuthenticatedAdmin,
    *,
    bank_id: UUID,
    kind: str,
    details_file_id: UUID,
    files: FileService,
    priority: int = 0,
) -> UUID:
    _authorize(session, actor)
    if kind not in {"card", "account", "iban"} or type(priority) is not int or priority < 0:
        raise ValueError("Invalid destination kind or priority")
    if session.get(Bank, bank_id) is None:
        raise LookupError("Bank not found")
    details = read_transfer_details(files, details_file_id)
    # Only a restricted fingerprint goes into the DB; never log bank numbers.
    digest = hashlib.sha256(details.number.get_secret_value().encode()).hexdigest()
    destination = BankDestination(
        bank_id=bank_id,
        kind=kind,
        details_file_id=details_file_id,
        transfer_fingerprint=digest,
        priority=priority,
    )
    session.add(destination)
    session.flush()
    _event(session, actor, AuditAction.DESTINATION_SAVED, AuditTarget.DESTINATION, destination.id)
    return destination.id


def set_destination_state(
    session: Session,
    actor: AuthenticatedAdmin,
    destination_id: UUID,
    *,
    is_active: bool,
    payment_eligible: bool,
    priority: int = 0,
) -> None:
    _authorize(session, actor)
    if (
        type(is_active) is not bool
        or type(payment_eligible) is not bool
        or type(priority) is not int
    ):
        raise ValueError("Typed destination state required")
    destination = session.get(BankDestination, destination_id, with_for_update=True)
    if destination is None:
        raise LookupError("Destination not found")
    destination.is_active, destination.payment_eligible, destination.priority = (
        is_active,
        payment_eligible,
        priority,
    )
    now = session.scalar(select(func.clock_timestamp()))
    assert isinstance(now, datetime)
    destination.updated_at = now
    session.flush()
    _event(session, actor, AuditAction.DESTINATION_SAVED, AuditTarget.DESTINATION, destination.id)
