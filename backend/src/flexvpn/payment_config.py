"""Internal administrative payment configuration. No public mutation routes.

Transfer data lives in Phase 2 private storage. Receiving address identity (the number and its
fingerprint) is immutable. Its holder name is corrected with a new, recorded details file
(`correct_destination_details`); a new number replaces the card with a new destination and
retires the old one (`replace_destination`, spec §6.3 G1). Every change is in
`payment_route_changes`.
"""

import hashlib
import io
import re
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator
from sqlalchemy import delete, exists, func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from flexvpn import brand_guard
from flexvpn.access import PermissionCode
from flexvpn.admin_sessions import AuthenticatedAdmin, require_admin_permission
from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.ledger import require_transaction
from flexvpn.models import (
    AcceptedPayment,
    Bank,
    BankDestination,
    PaymentAttempt,
    PaymentPolicyVersion,
    PaymentReview,
    PaymentRouteChange,
    SmsCreditReconciliation,
    SmsDestinationMapping,
    SmsProcessing,
)
from flexvpn.removal import (
    RemovalPlan,
    after_commit,
    check_expected,
    count,
    guarded_delete,
    history_free,
    reason_text,
)
from flexvpn.storage import FileService

# Every type a stored receipt may have: historic policy versions and PDFs received before
# 2026-11-01 stay valid and viewable (the database constraint keeps this set).
SAFE_RECEIPT_TYPES = frozenset({"image/jpeg", "image/png", "application/pdf"})
# New uploads accept common images only (owner decision 2026-11-01, spec §4.5), whatever an
# older policy version lists; new policy versions may list only these.
UPLOAD_RECEIPT_TYPES = frozenset({"image/jpeg", "image/png"})
# Owner hard ceiling for the exact-amount matching uplift (never a product price cap). Also
# enforced on insert by the database (0028) and at quote time for older stored policies.
MAX_UPLIFT_TOMAN = 1_500
MAX_UPLIFT_RIAL = MAX_UPLIFT_TOMAN * 10


class PaymentPolicyInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    window_seconds: int = Field(default=900, strict=True, gt=0, le=2**31 - 1)
    sms_grace_seconds: int = Field(default=900, strict=True, ge=0, le=86400)
    late_window_seconds: int = Field(default=3600, strict=True, gt=0, le=86400)
    # Small, varied amounts (+1 … +1,500 toman) so concurrent buyers rarely share history.
    initial_uplift_toman: int = Field(default=1, strict=True, ge=0, le=MAX_UPLIFT_TOMAN)
    step_toman: int = Field(default=1, strict=True, gt=0, le=MAX_UPLIFT_TOMAN)
    max_uplift_toman: int = Field(default=MAX_UPLIFT_TOMAN, strict=True, ge=0, le=MAX_UPLIFT_TOMAN)
    receipt_max_bytes: int = Field(default=8 * 1024 * 1024, strict=True, gt=0, le=2**63 - 1)
    receipt_content_types: tuple[str, ...] = ("image/jpeg", "image/png")

    @model_validator(mode="after")
    def valid_policy(self) -> "PaymentPolicyInput":
        if self.max_uplift_toman < self.initial_uplift_toman:
            raise ValueError("Maximum uplift must cover initial uplift")
        if (
            not self.receipt_content_types
            or not set(self.receipt_content_types) <= UPLOAD_RECEIPT_TYPES
        ):
            raise ValueError("Unsupported receipt content types")
        return self


class BankInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    key: str = Field(pattern=r"^[a-z0-9_-]{1,64}$")
    name: str = Field(min_length=1, max_length=200)

    # Issue #93: customers see the bank name on the payment page exactly as saved.
    _visible = field_validator("name")(brand_guard.refuse_internal)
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


# ------------------------------------------------------------------ destination numbers (A2)

_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "0123456789" * 2)
_SEPARATORS = " \u00a0\u200c-./_"
# An Iranian mobile number (09xx…, 989xx…, 00989xx…) is never a card, account or IBAN.
_MOBILE = ("09", "989", "00989")


def _luhn(digits: str) -> bool:
    total = 0
    for index, character in enumerate(reversed(digits)):
        value = int(character) * (2 if index % 2 else 1)
        total += value - 9 if value > 9 else value
    return total % 10 == 0


def _iban_valid(iban: str) -> bool:
    rearranged = iban[4:] + iban[:4]
    numeric = "".join(str(int(character, 36)) for character in rearranged)
    return int(numeric) % 97 == 1


def normalize_destination_number(kind: str, raw: str) -> str:
    """Kind-aware validation of a NEW destination; returns the canonical ASCII number.

    card: exactly 16 digits with a valid Luhn check digit (Shetab card numbers).
    iban: "IR" + 24 digits (the prefix may be omitted) with a valid ISO 13616 mod-97 check.
    account: 6-20 digits; separators (spaces, dots, hyphens) are removed. Formats differ per
    bank, so no checksum is imposed — but a mobile number or an IBAN is refused.
    Persian/Arabic digits are converted; anything else is rejected, never guessed.
    """
    text = raw.translate(_DIGITS).strip().upper()
    for character in _SEPARATORS:
        text = text.replace(character, "")
    if kind == "card":
        if not re.fullmatch(r"[0-9]{16}", text):
            raise ValueError("card_format")
        if not _luhn(text):
            raise ValueError("card_checksum")
        return text
    if kind == "iban":
        if re.fullmatch(r"[0-9]{24}", text):
            text = "IR" + text
        if not re.fullmatch(r"IR[0-9]{24}", text):
            raise ValueError("iban_format")
        if not _iban_valid(text):
            raise ValueError("iban_checksum")
        return text
    if kind == "account":
        if not re.fullmatch(r"[0-9]{6,20}", text):
            raise ValueError("account_format")
        if text.startswith(_MOBILE) and len(text) in (11, 12, 14):
            raise ValueError("account_phone")
        return text
    raise ValueError("Invalid destination kind")


def destination_format_valid(kind: str, number: str) -> bool:
    """Read-only check of a stored (possibly legacy) destination; never changes it."""
    try:
        return normalize_destination_number(kind, number) == number
    except ValueError:
        return False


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
    # New destinations are bank cards only (owner decision, P5 Part 3). Stored account/IBAN
    # destinations stay readable for history, review and SMS reconciliation, never selectable.
    if kind != "card" or type(priority) is not int or priority < 0:
        raise ValueError("Invalid destination kind or priority")
    if session.get(Bank, bank_id) is None:
        raise LookupError("Bank not found")
    details = read_transfer_details(files, details_file_id)
    # New destinations must match their kind exactly (a mobile number is not a card).
    number = details.number.get_secret_value()
    if normalize_destination_number(kind, number) != number:
        raise ValueError("destination_not_normalized")
    # Only a restricted fingerprint goes into the DB; never log bank numbers.
    digest = hashlib.sha256(details.number.get_secret_value().encode()).hexdigest()
    holder = session.scalar(
        select(BankDestination).where(
            BankDestination.transfer_fingerprint == digest, BankDestination.replaced_at.is_(None)
        )
    )
    if holder is not None and holder.archived_at is not None:
        # Issue #78: an archived card still holds its number; restore it instead.
        from flexvpn.admin_directory import ManagementError

        raise ManagementError("destination_archived")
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
    expected: tuple[bool, bool, int] | None = None,
) -> None:
    """Card state for new quotes only; issued attempts keep their card (#42, #43).

    ``expected`` is the (is_active, payment_eligible, priority) the admin's screen showed: any
    other stored state means a concurrent edit, refused as stale. SMS mappings are independent:
    enabling one never restores an archived card, and this never touches mappings.
    """
    from flexvpn.admin_directory import ManagementError, Stale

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
    if destination.archived_at is not None:
        raise ManagementError("destination_archived")
    if expected is not None:
        if (destination.is_active, destination.payment_eligible, destination.priority) != expected:
            raise Stale()
        if (is_active, payment_eligible, priority) == expected:
            raise ManagementError("unchanged")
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


# ------------------------------------------------------------- G1: correct or replace a card


def _route_reason(reason: str) -> str:
    reason = reason.strip()
    if not 1 <= len(reason) <= 1000:
        raise ValueError("Reason is required")
    return reason


def _clock(session: Session) -> datetime:
    now = session.scalar(select(func.clock_timestamp()))
    assert isinstance(now, datetime)
    return now


def _receiving_now(session: Session) -> datetime:
    return _clock(session)


def receiving_open(session: Session, destination_id: UUID) -> bool:
    """True while the card can still be paid for an attempt quoted on it.

    An attempt counts until its deadline plus the longer of its own policy's SMS grace and
    late-claim windows, and while a submitted receipt still waits for its decision (also after
    the attempt expired). Moving the card's SMS route before then could hand that payment's SMS
    to another card.
    """
    pending_review = (
        select(PaymentReview.id)
        .join(PaymentAttempt, PaymentAttempt.id == PaymentReview.attempt_id)
        .where(PaymentAttempt.destination_id == destination_id, PaymentReview.decision.is_(None))
        .limit(1)
    )
    if session.scalar(pending_review) is not None:
        return True
    horizon = func.greatest(
        PaymentPolicyVersion.sms_grace_seconds, PaymentPolicyVersion.late_window_seconds
    )
    return bool(
        session.scalar(
            select(
                exists().where(
                    PaymentAttempt.destination_id == destination_id,
                    PaymentPolicyVersion.id == PaymentAttempt.policy_version_id,
                    or_(
                        PaymentAttempt.status == "evidence_submitted",
                        (PaymentAttempt.status != "accepted")
                        & (
                            PaymentAttempt.deadline + func.make_interval(0, 0, 0, 0, 0, 0, horizon)
                            > _receiving_now(session)
                        ),
                    ),
                )
            )
        )
    )


def _locked_destination(session: Session, destination_id: UUID) -> BankDestination:
    # FOR UPDATE waits for quotes holding the card FOR SHARE, so no attempt is issued on it
    # between the checks below and the commit.
    destination = session.scalar(
        select(BankDestination)
        .where(BankDestination.id == destination_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if destination is None:
        raise LookupError("Destination not found")
    return destination


def correct_destination_details(
    session: Session,
    actor: AuthenticatedAdmin,
    destination_id: UUID,
    *,
    files: FileService,
    recipient_name: str,
    expected_recipient_name: str,
    reason: str,
) -> UUID:
    """Correct the holder name shown for a card; its number is reused, never asked again.

    The card keeps its identity, attempts and SMS route, so attribution cannot change. The new
    details file holds the stored number with the corrected name; the previous file stays in
    private storage and both are recorded in `payment_route_changes`.
    """
    from flexvpn.admin_directory import ManagementError, Stale

    _authorize(session, actor)
    reason = _route_reason(reason)
    destination = _locked_destination(session, destination_id)
    if destination.archived_at is not None:
        raise ManagementError("destination_archived")
    current = read_transfer_details(files, destination.details_file_id)
    if current.recipient_name != expected_recipient_name.strip():
        raise Stale()
    corrected = TransferDetails(recipient_name=recipient_name, number=current.number)
    if corrected.recipient_name == current.recipient_name:
        raise ManagementError("unchanged")
    number = current.number.get_secret_value()
    if hashlib.sha256(number.encode()).hexdigest() != destination.transfer_fingerprint:
        raise ManagementError("details_unavailable")
    file_id = store_transfer_details(files, corrected)
    change = PaymentRouteChange(
        kind="details_corrected",
        destination_id=destination.id,
        previous_details_file_id=destination.details_file_id,
        details_file_id=file_id,
        actor_admin_id=actor.admin_id,
        reason=reason,
    )
    session.add(change)
    session.flush()
    destination.details_file_id = file_id
    destination.updated_at = _clock(session)
    session.flush()
    _event(
        session, actor, AuditAction.DESTINATION_CORRECTED, AuditTarget.DESTINATION, destination.id
    )
    return change.id


def replace_destination(
    session: Session,
    actor: AuthenticatedAdmin,
    destination_id: UUID,
    *,
    files: FileService,
    details_file_id: UUID,
    bank_id: UUID | None,
    move_mappings: bool,
    reason: str,
) -> UUID:
    """Replace a card whose number changed with a new card; the old one is retired for good.

    The old card row, its attempts and its history are untouched apart from being made
    inactive and not payable; attempts already issued keep matching on it. With
    ``move_mappings`` its enabled SMS mappings move to the new card with their stored account
    hashes, allowed only once no payment can still arrive for the old card
    (`receiving_open`), so no current or late payment is attributed to the new card. Without
    it the old card keeps its SMS route for its own attempts and the new card needs its own.
    """
    from flexvpn.admin_directory import ManagementError
    from flexvpn.sms_config import move_destination_mappings, pipeline_lock

    _authorize(session, actor)
    if type(move_mappings) is not bool:
        raise ValueError("Typed mapping choice required")
    if move_mappings:
        require_admin_permission(session, actor, PermissionCode.SMS_MANAGE)
    reason = _route_reason(reason)
    pipeline_lock(session)
    old = _locked_destination(session, destination_id)
    if old.replaced_at is not None:
        raise ManagementError("already_replaced")
    if old.archived_at is not None:
        raise ManagementError("destination_archived")
    new_bank = bank_id or old.bank_id
    if move_mappings and new_bank != old.bank_id:
        raise ManagementError("mapping_bank_mismatch")
    details = read_transfer_details(files, details_file_id)
    digest = hashlib.sha256(details.number.get_secret_value().encode()).hexdigest()
    if digest == old.transfer_fingerprint:
        # The same number is the same card: correct its details instead.
        raise ManagementError("same_number")
    if move_mappings and receiving_open(session, old.id):
        raise ManagementError("destination_receiving")
    try:
        with session.begin_nested():
            new_id = create_destination(
                session,
                actor,
                bank_id=new_bank,
                kind="card",
                details_file_id=details_file_id,
                files=files,
                priority=old.priority,
            )
    except IntegrityError:
        # Another live card already has this number (`uq_destination_transfer_live`).
        raise ManagementError("destination_exists") from None
    session.add(
        PaymentRouteChange(
            kind="destination_replaced",
            destination_id=old.id,
            replacement_destination_id=new_id,
            actor_admin_id=actor.admin_id,
            reason=reason,
        )
    )
    session.flush()
    now = _clock(session)
    old.is_active, old.payment_eligible = False, False
    old.updated_at, old.replaced_at = now, now
    session.flush()
    if move_mappings:
        move_destination_mappings(session, actor, old.id, new_id, reason=reason)
    _event(session, actor, AuditAction.DESTINATION_REPLACED, AuditTarget.DESTINATION, old.id)
    return new_id


def destination_routes(session: Session) -> dict[UUID, dict[str, UUID | None]]:
    """Replacement links for the card list: what each card replaced and was replaced by."""
    links: dict[UUID, dict[str, UUID | None]] = {}
    for change in session.scalars(
        select(PaymentRouteChange).where(PaymentRouteChange.kind == "destination_replaced")
    ):
        assert change.destination_id is not None
        assert change.replacement_destination_id is not None
        links.setdefault(change.destination_id, {})["replaced_by"] = (
            change.replacement_destination_id
        )
        links.setdefault(change.replacement_destination_id, {})["replaces"] = change.destination_id
    return links


# --------------------------------------------- Issue #78 R1: delete, archive or restore a card


def _mapping_history(session: Session, mapping: SmsDestinationMapping) -> int:
    """Route changes naming the mapping plus SMS matched through it (R5)."""
    from flexvpn.models import SmsEvent

    changes = session.scalar(
        select(func.count())
        .select_from(PaymentRouteChange)
        .where(
            or_(
                PaymentRouteChange.source_mapping_id == mapping.id,
                PaymentRouteChange.mapping_id == mapping.id,
            )
        )
    )
    matched = session.scalar(
        select(func.count())
        .select_from(SmsProcessing)
        .join(SmsEvent, SmsEvent.id == SmsProcessing.event_id)
        .where(
            SmsProcessing.destination_id == mapping.destination_id,
            SmsProcessing.account_hash == mapping.account_hash,
            SmsEvent.device_id == mapping.device_id,
            SmsEvent.sim_number == mapping.sim_number,
        )
    )
    return int(changes or 0) + int(matched or 0)


def mapping_has_history(session: Session, mapping: SmsDestinationMapping) -> bool:
    return _mapping_history(session, mapping) > 0


def destination_removal_plan(session: Session, destination_id: UUID) -> RemovalPlan:
    """R1: delete a card with no payment history; archive any other (spec §6.4).

    History is an attempt (which covers its amount reservations), an SMS result, an accepted
    payment, a reconciled deposit, a route change in either role, or a mapping with history.
    """
    destination = session.get(BankDestination, destination_id)
    if destination is None:
        raise LookupError("Destination not found")
    mappings = list(
        session.scalars(
            select(SmsDestinationMapping).where(
                SmsDestinationMapping.destination_id == destination_id
            )
        )
    )
    counts = {
        "attempts": count(session, PaymentAttempt, PaymentAttempt.destination_id == destination_id),
        "sms_results": count(
            session, SmsProcessing, SmsProcessing.destination_id == destination_id
        ),
        "accepted_payments": count(
            session, AcceptedPayment, AcceptedPayment.destination_id == destination_id
        ),
        "reconciliations": count(
            session,
            SmsCreditReconciliation,
            SmsCreditReconciliation.destination_id == destination_id,
        ),
        "route_changes": count(
            session,
            PaymentRouteChange,
            or_(
                PaymentRouteChange.destination_id == destination_id,
                PaymentRouteChange.replacement_destination_id == destination_id,
            ),
        ),
        "mappings_with_history": sum(1 for m in mappings if mapping_has_history(session, m)),
        "mappings": len(mappings),
    }
    deletable = history_free(
        counts,
        "attempts",
        "sms_results",
        "accepted_payments",
        "reconciliations",
        "route_changes",
        "mappings_with_history",
    )
    if deletable:
        effects = ["details_deleted"] + (["mappings_deleted"] if mappings else [])
        return RemovalPlan("delete", counts, tuple(effects))
    effects = ["no_new_payments", "history_kept", "mappings_kept"]
    if receiving_open(session, destination_id):
        effects.append("open_payments_keep_matching")
    return RemovalPlan(
        "archive",
        counts,
        tuple(effects),
        "already_archived" if destination.archived_at is not None else None,
    )


def _drop_unused_details(files: FileService, file_id: UUID) -> None:
    """Delete a removed card's private details file unless anything still names it."""
    with Session(files.engine) as session:
        used = session.scalar(
            select(
                exists().where(BankDestination.details_file_id == file_id)
                | exists().where(
                    or_(
                        PaymentRouteChange.details_file_id == file_id,
                        PaymentRouteChange.previous_details_file_id == file_id,
                    )
                )
            )
        )
    if not used:
        files.delete(file_id)


def remove_destination(
    session: Session,
    actor: AuthenticatedAdmin,
    destination_id: UUID,
    *,
    expected_outcome: str,
    reason: str,
    files: FileService,
) -> str:
    """Delete or archive a card exactly as its removal plan says (R1).

    Archiving makes the card inactive and not payable and touches nothing else: attempts
    already issued keep matching on it through its unchanged mappings, and a late credit stays
    an unmatched deposit of this card for guarded reconciliation.
    """
    from flexvpn.sms_config import pipeline_lock

    _authorize(session, actor)
    reason_text(reason)
    pipeline_lock(session)
    destination = _locked_destination(session, destination_id)
    plan = destination_removal_plan(session, destination_id)
    check_expected(plan, expected_outcome)
    now = _clock(session)
    if plan.outcome == "archive":
        destination.is_active, destination.payment_eligible = False, False
        destination.archived_at = destination.updated_at = now
        session.flush()
        _event(
            session,
            actor,
            AuditAction.DESTINATION_ARCHIVED,
            AuditTarget.DESTINATION,
            destination.id,
        )
        return "archived"
    details_file_id = destination.details_file_id

    def drop() -> None:
        destination.is_active, destination.payment_eligible = False, False
        destination.updated_at = now
        session.flush()
        session.execute(
            delete(SmsDestinationMapping).where(
                SmsDestinationMapping.destination_id == destination_id
            )
        )
        session.delete(destination)

    guarded_delete(session, drop)
    _event(session, actor, AuditAction.DESTINATION_DELETED, AuditTarget.DESTINATION, destination_id)
    after_commit(session, lambda: _drop_unused_details(files, details_file_id))
    return "deleted"


def restore_destination(
    session: Session, actor: AuthenticatedAdmin, destination_id: UUID, *, reason: str
) -> None:
    """Bring an archived card back to the list; it stays inactive and not payable (#43)."""
    from flexvpn.admin_directory import ManagementError

    _authorize(session, actor)
    reason_text(reason)
    destination = _locked_destination(session, destination_id)
    if destination.archived_at is None:
        raise ManagementError("not_archived")
    destination.archived_at = None
    destination.updated_at = _clock(session)
    session.flush()
    _event(
        session, actor, AuditAction.DESTINATION_RESTORED, AuditTarget.DESTINATION, destination.id
    )
