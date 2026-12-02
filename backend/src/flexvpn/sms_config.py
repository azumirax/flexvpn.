"""Authorized operational configuration. Secrets are referenced, never returned in DTOs."""

import hashlib
import io
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator
from sqlalchemy import delete, func, select, text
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

    @model_validator(mode="before")
    @classmethod
    def _without_retired(cls, data: object) -> object:
        # Stored versions may still hold settings that were never used (removed).
        if isinstance(data, dict):
            return {key: value for key, value in data.items() if key not in RETIRED_SMS_SETTINGS}
        return data

    @model_validator(mode="after")
    def ordered(self) -> "SmsPolicyInput":
        if self.heartbeat_stale_seconds >= self.heartbeat_offline_seconds:
            raise ValueError("Offline threshold must follow stale threshold")
        return self


RETIRED_SMS_SETTINGS = frozenset(
    {"unmatched_min_rial", "unmatched_max_rial", "recent_attempt_seconds"}
)
# Phone connectivity thresholds are not edited in the Admin: a new policy version keeps the
# current values (initially the defaults above).
AUTOMATIC_SMS_SETTINGS = ("heartbeat_stale_seconds", "heartbeat_offline_seconds")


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
    data = data.model_copy(update={key: getattr(previous, key) for key in AUTOMATIC_SMS_SETTINGS})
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
    from flexvpn.admin_directory import ManagementError

    if device_id is None:
        existing = session.scalar(select(SmsDevice).where(SmsDevice.external_id == external_id))
        if existing is not None and existing.archived_at is not None:
            # Issue #78: re-enroll the archived phone with a new key instead.
            raise ManagementError("device_archived")
    row = session.get(SmsDevice, device_id) if device_id else SmsDevice(external_id=external_id)
    if row is None or row.external_id != external_id:
        raise ValueError("Device identity cannot change")
    if row.archived_at is not None:
        raise ManagementError("device_archived")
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


def set_bank_sms_format(
    session: Session,
    actor: AuthenticatedAdmin,
    bank_id: UUID,
    *,
    parser_key: str,
    profile: StructuredProfile | None = None,
) -> None:
    """Adding or replacing a card names its bank's SMS structure (owner decision 2026-12-02).
    A bank without one gets it in SHADOW (a new parser never starts in AUTO); the same one is a
    no-op; a different one is refused, so a card never silently changes how earlier payments
    of that bank are read. The structure itself is changed only in the parser settings."""
    row = session.get(BankParser, bank_id)
    wanted = StructuredProfile.model_validate(profile).model_dump() if profile else None
    if row is None or row.archived_at is not None:
        configure_parser(
            session, actor, bank_id, parser_key=parser_key, mode="SHADOW", profile=profile
        )
    elif row.parser_key != parser_key or row.profile != wanted:
        from flexvpn.admin_directory import ManagementError

        raise ManagementError("sms_format_conflict")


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
    restored = False
    if row is not None and row.archived_at is not None:
        # Issue #78 R4: saving an archived parser restores it, always through SHADOW (or OFF).
        if mode == "AUTO":
            from flexvpn.admin_directory import ManagementError

            raise ManagementError("parser_shadow_required")
        row.archived_at, restored = None, True
        row.suspended, row.incident_id, row.activated_at = False, None, now(session)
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
    if restored:
        _removal_event(
            session, actor, AuditAction.PARSER_RESTORED, AuditTarget.BANK_PARSER, bank_id
        )
    else:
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
    _require_live_target(session, destination_id=destination_id, device_id=device_id)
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
    restored = row.archived_at is not None
    # Issue #78 R5: saving the same card, phone, SIM and account again restores the row.
    row.enabled, row.archived_at = enabled, None
    session.add(row)
    session.flush()
    if restored:
        _removal_event(session, actor, AuditAction.SMS_RESTORED, AuditTarget.SMS_MAPPING, row.id)
    else:
        audit(session, actor, AuditTarget.SMS_MAPPING, row.id)
    return row.id


def _require_live_target(
    session: Session, *, destination_id: UUID, device_id: UUID | None = None
) -> None:
    """An archived card or phone is never a mapping target (`*_archived`)."""
    from flexvpn.admin_directory import ManagementError

    destination = session.get(BankDestination, destination_id)
    if destination is None:
        raise LookupError("Destination not found")
    if destination.archived_at is not None:
        raise ManagementError("destination_archived")
    if device_id is not None:
        device = session.get(SmsDevice, device_id)
        if device is None:
            raise LookupError("Device not found")
        if device.archived_at is not None:
            raise ManagementError("device_archived")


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
    if row.archived_at is not None:
        raise ManagementError("mapping_archived")
    if row.enabled != expected_enabled:
        raise Stale()
    if enabled:
        _require_live_target(session, destination_id=row.destination_id, device_id=row.device_id)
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
    if source.archived_at is not None:
        raise ManagementError("mapping_archived")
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
    # Issue #78: an archived card may be the SOURCE of a move (once it can no longer be paid,
    # below), never a target; an archived phone is never a target either.
    _require_live_target(session, destination_id=target.id, device_id=device_id)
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


# ------------------------------------------ Issue #78 R3–R5: delete, archive or restore (§6.4)


def _removal_event(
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


def mapping_removal_plan(session: Session, mapping_id: UUID) -> RemovalPlan:
    """R5: delete a mapping that never routed an SMS and has no route change; else archive."""
    from flexvpn.payment_config import _mapping_history

    row = session.get(SmsDestinationMapping, mapping_id)
    if row is None:
        raise LookupError("Mapping not found")
    counts = {"history": _mapping_history(session, row)}
    if history_free(counts, "history"):
        return RemovalPlan("delete", counts, ("no_new_matches",))
    effects = ("no_new_matches", "history_kept")
    return RemovalPlan(
        "archive", counts, effects, "already_archived" if row.archived_at is not None else None
    )


def remove_mapping(
    session: Session,
    actor: AuthenticatedAdmin,
    mapping_id: UUID,
    *,
    expected_outcome: str,
    reason: str,
) -> str:
    """An archived mapping is disabled: it never matches and never conflicts (`_check_route`)."""
    authorize(session, actor, PermissionCode.SMS_MANAGE)
    reason_text(reason)
    pipeline_lock(session)
    row = session.get(SmsDestinationMapping, mapping_id, with_for_update=True)
    if row is None:
        raise LookupError("Mapping not found")
    plan = mapping_removal_plan(session, mapping_id)
    check_expected(plan, expected_outcome)
    if plan.outcome == "archive":
        row.enabled, row.archived_at = False, now(session)
        session.flush()
        _removal_event(session, actor, AuditAction.SMS_ARCHIVED, AuditTarget.SMS_MAPPING, row.id)
        return "archived"
    guarded_delete(session, lambda: session.delete(row))
    _removal_event(session, actor, AuditAction.SMS_DELETED, AuditTarget.SMS_MAPPING, mapping_id)
    return "deleted"


def device_removal_plan(session: Session, device_id: UUID) -> RemovalPlan:
    """R3: delete a phone that never connected (no event, ping included; no incident; no
    mapping with history); archive any other."""
    from flexvpn.models import SmsConnectivityIncident, SmsEvent
    from flexvpn.payment_config import mapping_has_history

    device = session.get(SmsDevice, device_id)
    if device is None:
        raise LookupError("Device not found")
    mappings = list(
        session.scalars(
            select(SmsDestinationMapping).where(SmsDestinationMapping.device_id == device_id)
        )
    )
    counts = {
        "events": count(session, SmsEvent, SmsEvent.device_id == device_id),
        "incidents": count(
            session, SmsConnectivityIncident, SmsConnectivityIncident.device_id == device_id
        ),
        "mappings_with_history": sum(1 for m in mappings if mapping_has_history(session, m)),
        "mappings": len(mappings),
        "enabled_mappings": sum(1 for m in mappings if m.enabled),
    }
    if history_free(counts, "events", "incidents", "mappings_with_history"):
        effects = ["key_deleted"] + (["mappings_deleted"] if mappings else [])
        return RemovalPlan("delete", counts, tuple(effects))
    effects = ["webhook_refused", "history_kept"]
    if counts["enabled_mappings"]:
        effects.append("mappings_disabled")
    return RemovalPlan(
        "archive",
        counts,
        tuple(effects),
        "already_archived" if device.archived_at is not None else None,
    )


def _drop_unused_key(files: FileService, file_id: UUID) -> None:
    with Session(files.engine) as session:
        used = session.scalar(
            select(SmsDevice.id).where(SmsDevice.signing_key_file_id == file_id).limit(1)
        )
    if used is None:
        files.delete(file_id)


def remove_device(
    session: Session,
    actor: AuthenticatedAdmin,
    device_id: UUID,
    *,
    expected_outcome: str,
    reason: str,
    files: FileService,
) -> str:
    """Archive disables the phone and its enabled mappings (each audited); the webhook then
    refuses it and the connectivity pulse ignores it, as for any disabled phone."""
    from flexvpn.models import SmsDevicePing

    authorize(session, actor, PermissionCode.SMS_MANAGE)
    reason_text(reason)
    pipeline_lock(session)
    device = session.get(SmsDevice, device_id, with_for_update=True, populate_existing=True)
    if device is None:
        raise LookupError("Device not found")
    plan = device_removal_plan(session, device_id)
    check_expected(plan, expected_outcome)
    if plan.outcome == "archive":
        device.enabled, device.health = False, "DISABLED"
        device.archived_at = device.updated_at = now(session)
        for mapping in session.scalars(
            select(SmsDestinationMapping)
            .where(SmsDestinationMapping.device_id == device_id, SmsDestinationMapping.enabled)
            .order_by(SmsDestinationMapping.id)
            .with_for_update()
        ):
            mapping.enabled = False
            session.flush()
            audit(session, actor, AuditTarget.SMS_MAPPING, mapping.id)
        session.flush()
        _removal_event(session, actor, AuditAction.SMS_ARCHIVED, AuditTarget.SMS_DEVICE, device.id)
        return "archived"
    key_file_id = device.signing_key_file_id

    def drop() -> None:
        session.execute(
            delete(SmsDestinationMapping).where(SmsDestinationMapping.device_id == device_id)
        )
        session.execute(delete(SmsDevicePing).where(SmsDevicePing.device_id == device_id))
        session.delete(device)

    guarded_delete(session, drop)
    _removal_event(session, actor, AuditAction.SMS_DELETED, AuditTarget.SMS_DEVICE, device_id)
    after_commit(session, lambda: _drop_unused_key(files, key_file_id))
    return "deleted"


def restore_device(
    session: Session,
    actor: AuthenticatedAdmin,
    device_id: UUID,
    *,
    signing_key_file_id: UUID,
    label: str | None,
    reason: str,
    files: FileService,
) -> None:
    """Re-enroll an archived phone with a NEW signing key; its mappings stay disabled until an
    admin enables them one by one."""
    from flexvpn.admin_directory import ManagementError
    from flexvpn.models import StoredFile

    authorize(session, actor, PermissionCode.SMS_MANAGE)
    reason_text(reason)
    pipeline_lock(session)
    device = session.get(SmsDevice, device_id, with_for_update=True, populate_existing=True)
    if device is None:
        raise LookupError("Device not found")
    if device.archived_at is None:
        raise ManagementError("not_archived")
    key = session.get(StoredFile, signing_key_file_id)
    if (
        key is None
        or key.status != "stored"
        or key.content_type != "application/vnd.flexvpn.sms-key"
    ):
        raise ValueError("Private signing-key reference required")
    with files.open(signing_key_file_id) as new, files.open(device.signing_key_file_id) as old:
        if new.read() == old.read():
            raise ManagementError("signing_key_reused")
    if label is not None:
        label = label.strip()
        if not 1 <= len(label) <= 200:
            raise ValueError("Invalid device label")
        device.label = label
    device.signing_key_file_id = signing_key_file_id
    device.enabled, device.health = True, "OFFLINE"
    device.last_heartbeat_at, device.ping_status = None, None
    device.archived_at = None
    device.updated_at = now(session)
    session.flush()
    _removal_event(session, actor, AuditAction.SMS_RESTORED, AuditTarget.SMS_DEVICE, device.id)


def parser_removal_plan(session: Session, bank_id: UUID) -> RemovalPlan:
    """R4: delete a parser no stored SMS names (its senders go with it); archive any other."""
    from flexvpn.models import SmsEvent

    parser = session.get(BankParser, bank_id)
    if parser is None:
        raise LookupError("Parser not found")
    counts = {
        "events": count(session, SmsEvent, SmsEvent.bank_id == bank_id),
        "senders": count(session, SmsSender, SmsSender.bank_id == bank_id),
        "cards": count(
            session,
            BankDestination,
            BankDestination.bank_id == bank_id,
            BankDestination.is_active.is_(True),
            BankDestination.payment_eligible.is_(True),
        ),
    }
    # Either way this bank's SMS stop approving payments automatically.
    effects = ["no_auto_approval"]
    if history_free(counts, "events"):
        if counts["senders"]:
            effects.append("senders_deleted")
        return RemovalPlan("delete", counts, tuple(effects))
    effects += ["mode_off", "history_kept", "senders_kept"]
    return RemovalPlan(
        "archive",
        counts,
        tuple(effects),
        "already_archived" if parser.archived_at is not None else None,
    )


def remove_parser(
    session: Session,
    actor: AuthenticatedAdmin,
    bank_id: UUID,
    *,
    expected_outcome: str,
    reason: str,
) -> str:
    """Archive turns the parser OFF (no financial effect); stored events keep their snapshot."""
    authorize(session, actor, PermissionCode.PARSERS_MANAGE)
    reason_text(reason)
    pipeline_lock(session)
    parser = session.get(BankParser, bank_id, with_for_update=True, populate_existing=True)
    if parser is None:
        raise LookupError("Parser not found")
    plan = parser_removal_plan(session, bank_id)
    check_expected(plan, expected_outcome)
    if plan.outcome == "archive":
        parser.mode = "OFF"
        parser.archived_at = parser.updated_at = now(session)
        session.flush()
        _removal_event(
            session, actor, AuditAction.PARSER_ARCHIVED, AuditTarget.BANK_PARSER, bank_id
        )
        return "archived"

    def drop() -> None:
        session.execute(delete(SmsSender).where(SmsSender.bank_id == bank_id))
        session.delete(parser)

    guarded_delete(session, drop)
    _removal_event(session, actor, AuditAction.PARSER_DELETED, AuditTarget.BANK_PARSER, bank_id)
    return "deleted"
