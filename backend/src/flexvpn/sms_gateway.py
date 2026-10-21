"""capcom6/android-sms-gateway v1.77.0 authenticated durable ingress."""

import hashlib
import hmac
import io
import json
import re
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy import false, or_, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn.bank_parsers import normalize, sender_identity
from flexvpn.idempotency import fingerprint
from flexvpn.models import BankParser, SmsDevice, SmsEvent, SmsSender
from flexvpn.outbox import enqueue
from flexvpn.sms_config import now, pipeline_lock, policy
from flexvpn.sms_connectivity import observe, record_ping
from flexvpn.storage import FileService

MAX_BODY_BYTES = 32768


class GatewayRejected(ValueError):
    pass


class Envelope(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str = Field(min_length=1, max_length=200)
    webhookId: str = Field(min_length=1, max_length=200)
    deviceId: str = Field(min_length=1, max_length=200)
    event: Literal["sms:received", "app:started", "system:ping"]
    payload: dict[str, object]


class SmsPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    messageId: str = Field(min_length=1, max_length=200, strict=True)
    sender: str = Field(min_length=1, max_length=200, strict=True)
    recipient: str | None = Field(default=None, max_length=200, strict=True)
    phoneNumber: str | None = Field(default=None, max_length=200, strict=True)
    simNumber: int | None = Field(default=None, strict=True, ge=1, le=16)
    message: str = Field(min_length=1, max_length=8192, strict=True)
    receivedAt: AwareDatetime

    @field_validator("receivedAt", mode="before")
    @classmethod
    def iso_timestamp(cls, value: object) -> object:
        if (
            not isinstance(value, str)
            or re.fullmatch(
                r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})",
                value,
            )
            is None
        ):
            raise ValueError("Official ISO-8601 receive timestamp required")
        return value


def verify(
    raw: bytes,
    timestamp: str | None,
    signature: str | None,
    key: bytes,
    current: datetime,
    tolerance: int,
) -> datetime:
    if (
        not 0 < len(raw) <= MAX_BODY_BYTES
        or timestamp is None
        or signature is None
        or re.fullmatch(r"[0-9]{10,11}", timestamp) is None
        or re.fullmatch(r"[0-9a-f]{64}", signature) is None
    ):
        raise GatewayRejected("Invalid webhook authentication")
    signed_at = datetime.fromtimestamp(int(timestamp), UTC)
    expected = hmac.new(key, raw + timestamp.encode("ascii"), hashlib.sha256).hexdigest()
    if (
        not hmac.compare_digest(signature, expected)
        or abs((current - signed_at).total_seconds()) > tolerance
    ):
        raise GatewayRejected("Invalid webhook authentication")
    return signed_at


def _unique_json(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise GatewayRejected("Ambiguous envelope")
        result[key] = value
    return result


def ingest(
    engine: Engine,
    files: FileService,
    device_id: UUID,
    raw: bytes,
    *,
    timestamp: str | None,
    signature: str | None,
    https: bool,
) -> UUID:
    if not https:
        raise GatewayRejected("HTTPS required")
    with Session(engine) as session:
        device = session.get(SmsDevice, device_id)
        if device is None or not device.enabled:
            raise GatewayRejected("Unauthorized device")
        key_file, external_id = device.signing_key_file_id, device.external_id
        current, tolerance = now(session), policy(session).replay_seconds
    with files.open(key_file) as stream:
        key = stream.read(513)
    signed_at = verify(raw, timestamp, signature, key, current, tolerance)
    try:
        envelope = Envelope.model_validate(
            json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_json)
        )
        sms = (
            SmsPayload.model_validate(envelope.payload)
            if envelope.event == "sms:received"
            else None
        )
        if envelope.deviceId != external_id:
            raise GatewayRejected("Device mismatch")
        if envelope.event == "system:ping":
            health = envelope.payload.get("health")
            if not isinstance(health, dict) or health.get("status") not in {"pass", "warn", "fail"}:
                raise GatewayRejected("Invalid health event")
        if envelope.event == "app:started" and not isinstance(
            envelope.payload.get("simCards"), list
        ):
            raise GatewayRejected("Invalid app-start event")
    except (UnicodeError, ValueError, ValidationError) as exc:
        raise GatewayRejected("Invalid authenticated envelope") from exc
    digest = fingerprint(
        {
            "device": str(device_id),
            "sim": sms.simNumber if sms else None,
            "sender": sender_identity(sms.sender) if sms else None,
            "at": sms.receivedAt.astimezone(UTC).isoformat() if sms else envelope.id,
            "body": hashlib.sha256(normalize(sms.message).encode()).hexdigest()
            if sms
            else fingerprint(envelope.payload),
        }
    )
    # File publication precedes evidence commit. A crash can leave an orphan, never an ACK
    # pointing at unstored evidence. FileService deliberately preserves ambiguous commits.
    raw_file = files.store(io.BytesIO(raw), content_type="application/vnd.flexvpn.sms-event+json")
    with Session(engine) as session, session.begin():
        pipeline_lock(session)
        device = session.get(SmsDevice, device_id, populate_existing=True)
        if device is None or not device.enabled or device.signing_key_file_id != key_file:
            raise GatewayRejected("Device configuration changed")
        matches = list(
            session.scalars(
                select(SmsEvent).where(
                    SmsEvent.device_id == device_id,
                    or_(
                        SmsEvent.gateway_event_id == envelope.id,
                        SmsEvent.fingerprint == digest,
                        SmsEvent.message_id == sms.messageId if sms else false(),
                    ),
                )
            )
        )
        if matches:
            if len(matches) != 1 or matches[0].fingerprint != digest:
                raise GatewayRejected("Conflicting gateway identity")
            return matches[0].id
        sender = (
            session.scalar(
                select(SmsSender).where(
                    SmsSender.identity == sender_identity(sms.sender), SmsSender.enabled
                )
            )
            if sms
            else None
        )
        parser = session.get(BankParser, sender.bank_id) if sender else None
        event = SmsEvent(
            device_id=device_id,
            gateway_event_id=envelope.id,
            webhook_id=envelope.webhookId,
            event_type=envelope.event,
            message_id=sms.messageId if sms else None,
            sender=sms.sender if sms else None,
            recipient=sms.recipient if sms else None,
            sim_number=sms.simNumber if sms else None,
            device_received_at=sms.receivedAt if sms else None,
            signature_at=signed_at,
            received_at=current,
            fingerprint=digest,
            raw_checksum=hashlib.sha256(raw).hexdigest(),
            raw_file_id=raw_file,
            bank_id=sender.bank_id if sender else None,
            is_test=sender.is_test if sender else False,
            parser_key=parser.parser_key if parser else None,
            parser_version=parser.version if parser else None,
            parser_profile=parser.profile if parser else None,
            mode_at_ingest=parser.mode if parser else "OFF",
        )
        session.add(event)
        session.flush()
        previous, device.last_authenticated_at = device.last_authenticated_at, current
        settings = policy(session)
        if sms:
            device.last_sms_at = current
        elif envelope.event == "system:ping":
            # Only newly authenticated heartbeat identities can advance device health.
            if device.last_heartbeat_at is None or signed_at > device.last_heartbeat_at:
                device.last_heartbeat_at = signed_at
                device.ping_status = str(envelope.payload["health"]["status"])  # type: ignore[index]
            record_ping(
                session,
                device_id,
                current,
                envelope.payload.get("health"),
                settings.heartbeat_offline_seconds,
            )
        else:
            device.last_app_start_at = current
        observe(session, device, current, settings, previous_contact=previous)
        if sms:
            # Pings and app starts are stored as evidence of contact but need no processing:
            # the worker's 30 s cycle refreshes connectivity (owner condition 4, #44).
            enqueue(
                session,
                event_type="sms.process",
                aggregate_type="sms_event",
                aggregate_id=event.id,
                payload={"event_id": str(event.id)},
                deduplication_key=f"sms.process.{event.id}",
            )
        return event.id
