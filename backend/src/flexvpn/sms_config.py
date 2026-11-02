"""Authorized operational configuration. Secrets are referenced, never returned in DTOs."""

import hashlib
import io
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from flexvpn.access import PermissionCode
from flexvpn.admin_sessions import (
    AdminActor,
    AuthenticatedAdmin,
    TelegramAdmin,
    require_admin_permission,
)
from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.bank_parsers import StructuredProfile, normalize, sender_identity
from flexvpn.ledger import require_transaction
from flexvpn.models import (
    BankDestination,
    BankParser,
    PaymentRouteChange,
    SmsDestinationMapping,
    SmsDevice,
    SmsPolicy,
    SmsSender,
)
from flexvpn.storage import FileService


class SmsPolicyInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    verification_mode: Literal["SMS_ASSISTED", "MANUAL"] = "SMS_ASSISTED"
    replay_seconds: int = Field(default=300, strict=True, ge=30, le=3600)
    # Connectivity only (#44): SUSPECT and INFERRED_OFFLINE after this long without any
    # authenticated contact. Initial values for the stock app's fixed 45 s Ping, configurable.
    heartbeat_stale_seconds: int = Field(default=70, strict=True, ge=30, le=86400)
    heartbeat_offline_seconds: int = Field(default=115, strict=True, ge=60, le=172800)
    drift_min_samples: int = Field(default=10, strict=True, ge=2, le=10000)
    drift_unknown_percent: int = Field(default=60, strict=True, ge=1, le=100)
    drift_window_seconds: int = Field(default=3600, strict=True, ge=60, le=86400)
    unmatched_min_rial: int = Field(default=1, strict=True, ge=1, le=2**63 - 1)
    unmatched_max_rial: int = Field(default=1000000000, strict=True, ge=1, le=2**63 - 1)
    recent_attempt_seconds: int = Field(default=3600, strict=True, ge=60, le=86400)

    @model_validator(mode="after")
    def ordered(self) -> "SmsPolicyInput":
        if self.heartbeat_stale_seconds >= self.heartbeat_offline_seconds:
            raise ValueError("Offline threshold must follow stale threshold")
        if self.unmatched_min_rial > self.unmatched_max_rial:
            raise ValueError("Invalid notification range")
        return self


def pipeline_lock(session: Session) -> None:
    """One short DB fence for configuration, matching and review; no I/O while held.

    Always precedes order -> attempt -> sorted wallet -> evidence locks. Low-volume
    bank processing is serialized deliberately; ingestion does not take order locks.
    """
    require_transaction(session)
    if session.scalar(text("SHOW transaction_isolation")) != "read committed":
        raise ValueError("Payment processing requires READ COMMITTED for live operational gates")
    session.execute(text("SELECT pg_advisory_xact_lock(830009)"))


def now(session: Session) -> datetime:
    value = session.scalar(select(func.clock_timestamp()))
    assert isinstance(value, datetime)
    return value


def policy(session: Session) -> SmsPolicyInput:
    row = session.scalar(select(SmsPolicy).where(SmsPolicy.is_current))
    return SmsPolicyInput.model_validate(row.settings) if row else SmsPolicyInput()


def authorize(session: Session, actor: AdminActor, permission: PermissionCode) -> None:
    require_transaction(session)
    if not isinstance(actor, (AuthenticatedAdmin, TelegramAdmin)):
        raise TypeError("Authenticated admin required")
    require_admin_permission(session, actor, permission)


def audit(session: Session, actor: AuthenticatedAdmin, target: AuditTarget, identity: UUID) -> None:
    record_admin_action(
        session,
        actor_admin_id=actor.admin_id,
        action=AuditAction.PARSER_CONFIGURED
        if target == AuditTarget.BANK_PARSER
        else AuditAction.SMS_CONFIGURED,
        target_type=target,
        target_id=identity,
    )


def publish_sms_policy(session: Session, actor: AuthenticatedAdmin, data: SmsPolicyInput) -> UUID:
    authorize(session, actor, PermissionCode.SMS_MANAGE)
    pipeline_lock(session)
    data = SmsPolicyInput.model_validate(data)
    current = session.scalar(select(SmsPolicy).where(SmsPolicy.is_current))
    if current:
        current.is_current = False
        session.flush()
    previous = SmsPolicyInput.model_validate(current.settings) if current else SmsPolicyInput()
    row = SmsPolicy(settings=data.model_dump())
    session.add(row)
    session.flush()
    audit(session, actor, AuditTarget.SMS_POLICY, row.id)
    if previous.verification_mode == "SMS_ASSISTED" and data.verification_mode == "MANUAL":
        _queue_manual_reviews(session, row.id)
    return row.id


def _queue_manual_reviews(session: Session, policy_id: UUID) -> None:
    """SMS_ASSISTED → MANUAL: a timely receipt that was waiting for its bank SMS becomes a
    manual review now instead of at its deadline (owner decision 2026-11-01, Stage 3A).

    Only durable re-evaluation intents are queued, in this transaction; the payment worker
    applies them under the same pipeline lock as matching, where a decided review or a paid
    attempt is never reopened, so nothing can settle twice. Switching back keeps every open
    review and its evidence as they are."""
    from flexvpn.models import PaymentAttempt, PaymentReceipt, PaymentReview
    from flexvpn.outbox import enqueue

    decided = (
        select(PaymentReview.id)
        .where(PaymentReview.attempt_id == PaymentAttempt.id, PaymentReview.decision.is_not(None))
        .exists()
    )
    receipt = select(PaymentReceipt.id).where(PaymentReceipt.attempt_id == PaymentAttempt.id)
    for attempt_id in session.scalars(
        select(PaymentAttempt.id)
        .where(
            PaymentAttempt.status.in_(("awaiting_evidence", "evidence_submitted")),
            receipt.exists(),
            ~decided,
        )
        .order_by(PaymentAttempt.created_at, PaymentAttempt.id)
    ):
        enqueue(
            session,
            event_type="payment.reevaluate",
            aggregate_type="payment_attempt",
            aggregate_id=attempt_id,
            payload={"attempt_id": str(attempt_id), "reason": "manual_mode"},
            deduplication_key=f"mode.manual.{policy_id}.{attempt_id}",
        )


def store_signing_key(files: FileService, secret: SecretStr) -> UUID:
    """Trusted staging, after authorization, outside financial transactions."""
    value = secret.get_secret_value().encode()
    if not 32 <= len(value) <= 512:
        raise ValueError("Use a random signing key of 32–512 UTF-8 bytes")
    return files.store(io.BytesIO(value), content_type="application/vnd.flexvpn.sms-key")


def save_device(
    session: Session,
    actor: AuthenticatedAdmin,
    *,
    external_id: str,
    label: str,
    signing_key_file_id: UUID,
    enabled: bool = True,
    device_id: UUID | None = None,
) -> UUID:
    from flexvpn.models import StoredFile

    authorize(session, actor, PermissionCode.SMS_MANAGE)
    pipeline_lock(session)
    if not 1 <= len(external_id) <= 200 or not 1 <= len(label) <= 200 or type(enabled) is not bool:
        raise ValueError("Invalid device configuration")
    key = session.get(StoredFile, signing_key_file_id)
    if (
        key is None
        or key.status != "stored"
        or key.content_type != "application/vnd.flexvpn.sms-key"
    ):
        raise ValueError("Private signing-key reference required")
    row = session.get(SmsDevice, device_id) if device_id else SmsDevice(external_id=external_id)
    if row is None or row.external_id != external_id:
        raise ValueError("Device identity cannot change")
    row.label, row.signing_key_file_id, row.enabled = label, signing_key_file_id, enabled
    row.updated_at = now(session)
    if not enabled:
        row.health = "DISABLED"
    elif device_id:
        row.health, row.last_heartbeat_at, row.ping_status = "OFFLINE", None, None
    session.add(row)
    session.flush()
    audit(session, actor, AuditTarget.SMS_DEVICE, row.id)
    return row.id


def configure_parser(
    session: Session,
    actor: AuthenticatedAdmin,
    bank_id: UUID,
    *,
    parser_key: str,
    version: int = 1,
    mode: Literal["OFF", "SHADOW", "AUTO"] = "SHADOW",
    profile: StructuredProfile | None = None,
    recover: bool = False,
) -> None:
    authorize(session, actor, PermissionCode.PARSERS_MANAGE)
    pipeline_lock(session)
    if (
        version != 1
        or parser_key not in {"mellat", "tejarat", "structured"}
        or mode not in {"OFF", "SHADOW", "AUTO"}
    ):
        raise ValueError("Unsupported versioned parser or mode")
    if (parser_key == "structured") != (profile is not None):
        raise ValueError("Structured parser requires a validated profile")
    row = session.get(BankParser, bank_id)
    if row is None:
        if mode == "AUTO":
            raise ValueError("New parsers must first enter SHADOW")
        row = BankParser(bank_id=bank_id)
    elif row.suspended and mode == "AUTO" and not recover:
        raise ValueError("Explicit parser recovery required")
    new_profile = StructuredProfile.model_validate(profile).model_dump() if profile else None
    changed = row.parser_key != parser_key or row.version != version or row.profile != new_profile
    if changed and mode == "AUTO":
        raise ValueError("Updated parser must first enter SHADOW")
    row.parser_key, row.version, row.mode, row.profile = parser_key, version, mode, new_profile
    if changed or recover:
        row.suspended, row.incident_id, row.activated_at = False, None, now(session)
    row.updated_at = now(session)
    session.add(row)
    session.flush()
    audit(session, actor, AuditTarget.BANK_PARSER, bank_id)


def configure_sender(
    session: Session,
    actor: AuthenticatedAdmin,
    *,
    sender: str,
    bank_id: UUID,
    is_test: bool,
    enabled: bool = True,
) -> UUID:
    authorize(session, actor, PermissionCode.PARSERS_MANAGE)
    pipeline_lock(session)
    identity = sender_identity(sender)
    if not 1 <= len(identity) <= 200 or type(is_test) is not bool or type(enabled) is not bool:
        raise ValueError("Invalid sender")
    row = session.scalar(select(SmsSender).where(SmsSender.identity == identity))
    if row and (row.is_test != is_test or row.bank_id != bank_id):
        raise ValueError("Sender namespace/bank cannot be changed; disable it instead")
    if row is None:
        row = SmsSender(identity=identity, bank_id=bank_id, is_test=is_test)
    row.enabled = enabled
    session.add(row)
    session.flush()
    audit(session, actor, AuditTarget.SMS_SENDER, row.id)
    return row.id


def account_hash(account: str) -> str:
    import re

    account = normalize(account)
    if not re.fullmatch(r"[0-9]{6,34}", account):
        raise ValueError("Exact account digits required")
    return hashlib.sha256(account.encode()).hexdigest()


def map_destination(
    session: Session,
    actor: AuthenticatedAdmin,
    *,
    destination_id: UUID,
    device_id: UUID,
    sim_number: int,
    account: SecretStr,
    enabled: bool = True,
) -> UUID:
    authorize(session, actor, PermissionCode.SMS_MANAGE)
    pipeline_lock(session)
    if type(sim_number) is not int or not 1 <= sim_number <= 16 or type(enabled) is not bool:
        raise ValueError("SIM number is one-based")
    digest = account_hash(account.get_secret_value())
    row = session.scalar(
        select(SmsDestinationMapping).where(
            SmsDestinationMapping.destination_id == destination_id,
            SmsDestinationMapping.device_id == device_id,
            SmsDestinationMapping.sim_number == sim_number,
            SmsDestinationMapping.account_hash == digest,
        )
    )
    if row is None:
        row = SmsDestinationMapping(
            destination_id=destination_id,
            device_id=device_id,
            sim_number=sim_number,
            account_hash=digest,
        )
    row.enabled = enabled
    session.add(row)
    session.flush()
    audit(session, actor, AuditTarget.SMS_MAPPING, row.id)
    return row.id


def set_mapping_state(
    session: Session,
    actor: AuthenticatedAdmin,
    mapping_id: UUID,
    *,
    enabled: bool,
    expected_enabled: bool,
) -> None:
    """Disable or re-enable one mapping by its ID; the account digits are never asked again.

    The account hash, SIM and device stay as recorded: changing identity to force a match is
    not possible here. A state other than ``expected_enabled`` means a stale screen.
    """
    from flexvpn.admin_directory import ManagementError, Stale

    authorize(session, actor, PermissionCode.SMS_MANAGE)
    pipeline_lock(session)
    if type(enabled) is not bool or type(expected_enabled) is not bool:
        raise ValueError("Invalid mapping state")
    if enabled == expected_enabled:
        raise ManagementError("unchanged")
    row = session.get(SmsDestinationMapping, mapping_id, with_for_update=True)
    if row is None:
        raise LookupError("Mapping not found")
    if row.enabled != expected_enabled:
        raise Stale()
    row.enabled = enabled
    session.flush()
    audit(session, actor, AuditTarget.SMS_MAPPING, row.id)


# ----------------------------------------------------- G2: copy or move an SMS mapping (§6.3)


def _check_route(
    session: Session,
    *,
    destination_id: UUID,
    device_id: UUID,
    sim_number: int,
    account_hash: str,
    leaving: UUID | None,
) -> None:
    """Refuse a route while another enabled mapping (other than ``leaving``, about to be
    disabled) sends the same device, SIM and account to a different card: every such credit
    would become DESTINATION_AMBIGUOUS."""
    from flexvpn.admin_directory import ManagementError

    query = select(SmsDestinationMapping.id).where(
        SmsDestinationMapping.device_id == device_id,
        SmsDestinationMapping.sim_number == sim_number,
        SmsDestinationMapping.account_hash == account_hash,
        SmsDestinationMapping.enabled,
        SmsDestinationMapping.destination_id != destination_id,
    )
    if leaving is not None:
        query = query.where(SmsDestinationMapping.id != leaving)
    if session.scalar(query.limit(1)) is not None:
        raise ManagementError("mapping_conflict")


def _enable_route(
    session: Session,
    actor: AuthenticatedAdmin,
    *,
    destination_id: UUID,
    device_id: UUID,
    sim_number: int,
    account_hash: str,
) -> SmsDestinationMapping:
    """Enable the mapping for this exact route, reusing an identical disabled row."""
    from flexvpn.admin_directory import ManagementError

    _check_route(
        session,
        destination_id=destination_id,
        device_id=device_id,
        sim_number=sim_number,
        account_hash=account_hash,
        leaving=None,
    )
    row = session.scalar(
        select(SmsDestinationMapping)
        .where(
            SmsDestinationMapping.destination_id == destination_id,
            SmsDestinationMapping.device_id == device_id,
            SmsDestinationMapping.sim_number == sim_number,
            SmsDestinationMapping.account_hash == account_hash,
        )
        .with_for_update()
    )
    if row is None:
        row = SmsDestinationMapping(
            destination_id=destination_id,
            device_id=device_id,
            sim_number=sim_number,
            account_hash=account_hash,
            enabled=True,
        )
        session.add(row)
    elif row.enabled:
        raise ManagementError("unchanged")
    row.enabled = True
    session.flush()
    audit(session, actor, AuditTarget.SMS_MAPPING, row.id)
    return row


def move_destination_mappings(
    session: Session, actor: AuthenticatedAdmin, old_id: UUID, new_id: UUID, *, reason: str
) -> list[UUID]:
    """Move every enabled mapping of a replaced card to its replacement (G1).

    The caller holds the pipeline lock and has checked that the old card can no longer
    receive a payment. Each source is disabled before its copy is enabled, so the account never
    has two enabled cards.
    """
    authorize(session, actor, PermissionCode.SMS_MANAGE)
    sources = session.scalars(
        select(SmsDestinationMapping)
        .where(SmsDestinationMapping.destination_id == old_id, SmsDestinationMapping.enabled)
        .order_by(SmsDestinationMapping.id)
        .with_for_update()
    ).all()
    # Every route is checked before anything changes.
    for source in sources:
        _check_route(
            session,
            destination_id=new_id,
            device_id=source.device_id,
            sim_number=source.sim_number,
            account_hash=source.account_hash,
            leaving=source.id,
        )
    moved = []
    for source in sources:
        source.enabled = False
        session.flush()
        audit(session, actor, AuditTarget.SMS_MAPPING, source.id)
        target = _enable_route(
            session,
            actor,
            destination_id=new_id,
            device_id=source.device_id,
            sim_number=source.sim_number,
            account_hash=source.account_hash,
        )
        session.add(
            PaymentRouteChange(
                kind="mapping_moved",
                source_mapping_id=source.id,
                mapping_id=target.id,
                actor_admin_id=actor.admin_id,
                reason=reason,
            )
        )
        moved.append(target.id)
    session.flush()
    return moved


def copy_mapping(
    session: Session,
    actor: AuthenticatedAdmin,
    mapping_id: UUID,
    *,
    device_id: UUID,
    sim_number: int,
    destination_id: UUID,
    move: bool,
    expected_enabled: bool,
    reason: str,
) -> UUID:
    """Copy (or move) one mapping to another phone, SIM or card with its stored account hash.

    The account digits are never asked again (owner decision, spec §6.3 G2). Existing rows are
    never edited: a copy is a new or re-enabled row; a move also disables the source in the
    same transaction. Another card is reachable only by a move, and only once the source card
    can no longer receive a payment, so one account's credits never settle two cards.
    """
    from flexvpn.admin_directory import ManagementError, Stale
    from flexvpn.payment_config import receiving_open

    authorize(session, actor, PermissionCode.SMS_MANAGE)
    pipeline_lock(session)
    if (
        type(sim_number) is not int
        or not 1 <= sim_number <= 16
        or type(move) is not bool
        or type(expected_enabled) is not bool
    ):
        raise ValueError("Invalid mapping copy")
    reason = reason.strip()
    if not 1 <= len(reason) <= 1000:
        raise ValueError("Reason is required")
    source = session.get(
        SmsDestinationMapping, mapping_id, with_for_update=True, populate_existing=True
    )
    if source is None:
        raise LookupError("Mapping not found")
    if source.enabled != expected_enabled:
        raise Stale()
    if (device_id, sim_number, destination_id) == (
        source.device_id,
        source.sim_number,
        source.destination_id,
    ):
        raise ManagementError("unchanged")
    if session.get(SmsDevice, device_id) is None:
        raise LookupError("Device not found")
    origin = session.get(BankDestination, source.destination_id)
    target = session.get(BankDestination, destination_id)
    if origin is None or target is None:
        raise LookupError("Destination not found")
    if target.bank_id != origin.bank_id:
        raise ManagementError("mapping_bank_mismatch")
    if target.replaced_at is not None:
        raise ManagementError("destination_replaced")
    if target.id != origin.id:
        if not move:
            raise ManagementError("move_required")
        if receiving_open(session, origin.id):
            raise ManagementError("destination_receiving")
    _check_route(
        session,
        destination_id=target.id,
        device_id=device_id,
        sim_number=sim_number,
        account_hash=source.account_hash,
        leaving=source.id if move else None,
    )
    if move and source.enabled:
        source.enabled = False
        session.flush()
        audit(session, actor, AuditTarget.SMS_MAPPING, source.id)
    row = _enable_route(
        session,
        actor,
        destination_id=target.id,
        device_id=device_id,
        sim_number=sim_number,
        account_hash=source.account_hash,
    )
    session.add(
        PaymentRouteChange(
            kind="mapping_moved" if move else "mapping_copied",
            source_mapping_id=source.id,
            mapping_id=row.id,
            actor_admin_id=actor.admin_id,
            reason=reason,
        )
    )
    session.flush()
    return row.id
