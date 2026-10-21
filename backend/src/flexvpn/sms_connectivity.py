"""Bank-SMS phone connectivity, inferred by the server only (Issue #44).

The stock gateway app sends a signed Ping at a fixed interval it reads once; the server cannot
ask it to Ping. Contact is the server's receive time of any authenticated event (Ping, SMS,
app start), never the phone's clock. A Ping's warn/fail status reports the phone's own checks
(battery, outgoing messages) and proves the route worked when it arrived; it never decides
connectivity, and connectivity never decides a payment (#40).

States: CONNECTED, SUSPECT (no contact for ``heartbeat_stale_seconds``), INFERRED_OFFLINE (none
for ``heartbeat_offline_seconds``). An incident opens at the first inferred outage and stays
one episode, edited in place in each admin's Telegram message, until 60 minutes of contact
without any gap of the offline threshold; an outage after that is a new incident.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import or_, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn.access import PermissionCode, has_permission
from flexvpn.models import (
    Admin,
    SmsConnectivityIncident,
    SmsDevice,
    SmsDevicePing,
    SmsIncidentNotice,
    TelegramIdentity,
    User,
)
from flexvpn.outbox import enqueue
from flexvpn.sms_config import SmsPolicyInput, now, policy

CONNECTED, SUSPECT, INFERRED_OFFLINE = "CONNECTED", "SUSPECT", "INFERRED_OFFLINE"
NO_CONTACT, DISABLED = "NO_CONTACT", "DISABLED"
STABLE = timedelta(minutes=60)
NOTICE_EVENT = "sms.connectivity_notice"
# Upstream v1.77.0 HealthService keys; only status and the integer observedValue are kept.
CHECKS = (
    "battery:level",
    "battery:charging",
    "connection:status",
    "connection:transport",
    "connection:cellular",
    "messages:failed",
)
MAX_ATTEMPTS = 5
CLAIM = timedelta(seconds=90)


def connectivity(device: SmsDevice, current: datetime, settings: SmsPolicyInput) -> str:
    if not device.enabled:
        return DISABLED
    contact = device.last_authenticated_at
    if contact is None:
        return NO_CONTACT
    age = (current - contact).total_seconds()
    if age >= settings.heartbeat_offline_seconds:
        return INFERRED_OFFLINE
    if age >= settings.heartbeat_stale_seconds:
        return SUSPECT
    return CONNECTED


def health_checks(health: object) -> dict[str, object] | None:
    """Allow-listed checks of a Ping as {key: {status, value}}; descriptions are dropped."""
    checks = health.get("checks") if isinstance(health, dict) else None
    if not isinstance(checks, dict):
        return None
    kept: dict[str, object] = {}
    for key in CHECKS:
        check = checks.get(key)
        if not isinstance(check, dict) or check.get("status") not in {"pass", "warn", "fail"}:
            continue
        value = check.get("observedValue")
        kept[key] = {
            "status": check["status"],
            "value": value if type(value) is int and abs(value) < 10**9 else None,
        }
    return kept


def record_ping(
    session: Session, device_id: UUID, received_at: datetime, health: object, offline: int
) -> None:
    """Latest Ping and a smoothed observed interval (outage gaps are not intervals)."""
    row = session.get(SmsDevicePing, device_id, with_for_update=True)
    if row is None:
        row = SmsDevicePing(device_id=device_id)
        session.add(row)
    elif row.last_received_at is not None:
        gap = (received_at - row.last_received_at).total_seconds()
        if 0 < gap < offline:
            previous = row.observed_interval_seconds
            row.observed_interval_seconds = max(
                1, round(gap if previous is None else previous + 0.2 * (gap - previous))
            )
    row.last_received_at, row.updated_at = received_at, received_at
    row.health_checks = health_checks(health)


def recipients(session: Session) -> list[UUID]:
    """Active admins with SMS read access and a Telegram identity; rechecked on every send."""
    return [
        user_id
        for admin_id, user_id in session.execute(
            select(Admin.id, Admin.user_id)
            .join(User, User.id == Admin.user_id)
            .join(TelegramIdentity, TelegramIdentity.user_id == Admin.user_id)
            .where(Admin.is_active.is_(True), User.is_active.is_(True))
            .order_by(Admin.created_at, Admin.id)
        )
        if has_permission(session, admin_id, PermissionCode.SMS_READ)
    ]


def _announce(session: Session, incident: SmsConnectivityIncident) -> None:
    enqueue(
        session,
        event_type=NOTICE_EVENT,
        aggregate_type="sms_incident",
        aggregate_id=incident.id,
        payload={"revision": incident.revision},
        deduplication_key=f"sms.incident.{incident.id}.{incident.revision}",
    )


def _open(session: Session, device: SmsDevice, current: datetime, **fields: object) -> None:
    incident = SmsConnectivityIncident(
        device_id=device.id, opened_at=current, revision=1, outage_count=1, **fields
    )
    session.add(incident)
    session.flush()
    session.add_all(
        SmsIncidentNotice(incident_id=incident.id, recipient_user_id=user_id)
        for user_id in recipients(session)
    )
    _announce(session, incident)


def _change(incident: SmsConnectivityIncident, current: datetime, **fields: object) -> None:
    for name, value in fields.items():
        setattr(incident, name, value)
    incident.revision += 1
    incident.updated_at = current


def observe(
    session: Session,
    device: SmsDevice,
    current: datetime,
    settings: SmsPolicyInput,
    *,
    previous_contact: datetime | None = None,
) -> None:
    """Advance one phone's incident. Callers hold the pipeline lock: the worker every cycle,
    ingest on each authenticated contact (with the contact before it, so a gap that ended
    between two worker cycles still counts as an outage and restarts the stability clock)."""
    incident = session.scalar(
        select(SmsConnectivityIncident)
        .where(
            SmsConnectivityIncident.device_id == device.id,
            SmsConnectivityIncident.closed_at.is_(None),
        )
        .with_for_update()
    )
    offline = timedelta(seconds=settings.heartbeat_offline_seconds)
    contact = device.last_authenticated_at
    if not device.enabled or contact is None:
        if incident is not None and not device.enabled:
            _change(incident, current, closed_at=current, closed_reason="DISABLED")
            _announce(session, incident)
        return
    if current - contact >= offline:
        if incident is None:
            _open(
                session,
                device,
                current,
                state="OFFLINE",
                last_offline_at=current,
                last_contact_before_at=contact,
                last_contact_at=contact,
            )
        elif incident.state == "RESUMED":
            _change(
                incident,
                current,
                state="OFFLINE",
                outage_count=incident.outage_count + 1,
                last_offline_at=current,
                last_contact_before_at=contact,
                healthy_since=None,
            )
            _announce(session, incident)
        return
    if (
        previous_contact is not None
        and contact - previous_contact >= offline
        and (incident is None or incident.state == "RESUMED")
    ):
        # The outage is already over: the threshold passed at previous_contact + offline.
        gap = {
            "last_offline_at": previous_contact + offline,
            "last_contact_before_at": previous_contact,
            "last_resumed_at": contact,
            "healthy_since": contact,
            "last_contact_at": contact,
        }
        if incident is None:
            _open(session, device, current, state="RESUMED", **gap)
        else:
            _change(incident, current, outage_count=incident.outage_count + 1, **gap)
            _announce(session, incident)
        return
    if incident is None:
        return
    incident.last_contact_at = contact
    if incident.state == "OFFLINE":
        _change(incident, current, state="RESUMED", last_resumed_at=contact, healthy_since=contact)
        _announce(session, incident)
    elif incident.healthy_since is not None and current - incident.healthy_since >= STABLE:
        _change(incident, current, closed_at=current, closed_reason="STABLE")
        _announce(session, incident)


def refresh(session: Session) -> None:
    """Worker pass over every phone; the caller holds the pipeline lock."""
    settings, current = policy(session), now(session)
    for device in session.scalars(select(SmsDevice).order_by(SmsDevice.id)):
        observe(session, device, current, settings)


# --------------------------------------------------------------------- Telegram notices


def render(session: Session, incident: SmsConnectivityIncident) -> str:
    from flexvpn.telegram_bot.formatting import clock, jalali_date

    device = session.get(SmsDevice, incident.device_id)
    label = device.label if device else "—"
    offline = policy(session).heartbeat_offline_seconds
    if incident.closed_reason == "STABLE":
        head = f"✅ ارتباط گوشی پیامک «{label}» ۶۰ دقیقه پایدار ماند؛ این دوره بسته شد."
    elif incident.closed_reason == "DISABLED":
        head = f"⏹ گوشی پیامک «{label}» به دست مدیر غیرفعال شد؛ پایش این دوره پایان یافت."
    elif incident.state == "OFFLINE":
        head = f"📵 ارتباط گوشی پیامک «{label}» قطع است (استنباط سرور)."
    else:
        head = f"✅ ارتباط گوشی پیامک «{label}» دوباره برقرار شد."
    lines = [head, f"تاریخ: {jalali_date(incident.opened_at)}"]
    if incident.last_contact_before_at is not None:
        lines.append(f"آخرین ارتباط پیش از قطع: {clock(incident.last_contact_before_at)}")
    lines.append(
        f"قطع استنباطی (بیش از {offline} ثانیه بی‌ارتباطی) از: {clock(incident.last_offline_at)}"
    )
    if incident.state == "RESUMED" and incident.last_resumed_at is not None:
        lines.append(f"ارتباط دوباره: {clock(incident.last_resumed_at)}")
    lines.append(f"شمار قطع‌ها در این دوره: {incident.outage_count}")
    lines.append(
        "زمان دقیق قطع فیزیکی معلوم نیست؛ زمان‌ها از ارتباط‌های ثبت‌شده در سرور و به وقت تهران است."
    )
    if incident.closed_at is None:
        lines.append("قطع و وصل‌های بعدی تا ۶۰ دقیقه ارتباط پایدار در همین پیام به‌روز می‌شود.")
    lines.append("تأیید پرداخت‌ها به این وضعیت وابسته نیست.")
    return "\n".join(lines)


@dataclass(frozen=True)
class NoticeWork:
    notice_id: UUID
    token: UUID
    chat_id: int
    message_id: int | None
    text: str
    revision: int

    @property
    def edit(self) -> bool:
        return self.message_id is not None


def due_notices(engine: Engine, incident_id: UUID) -> list[UUID]:
    """Ends expired claims (an unconfirmed send becomes uncertain and is never resent; an
    unconfirmed edit is simply edited again) and lists copies that may need work."""
    with Session(engine) as session, session.begin():
        current = now(session)
        expired = (
            SmsIncidentNotice.incident_id == incident_id,
            SmsIncidentNotice.claim_until < current,
        )
        for status, after in (("sending", "uncertain"), ("editing", "sent")):
            session.execute(
                update(SmsIncidentNotice)
                .where(*expired, SmsIncidentNotice.status == status)
                .values(status=after, claim_token=None, claim_until=None, updated_at=current)
            )
        return list(
            session.scalars(
                select(SmsIncidentNotice.id)
                .where(
                    SmsIncidentNotice.incident_id == incident_id,
                    SmsIncidentNotice.status.in_(("pending", "sent", "uncertain")),
                    SmsIncidentNotice.next_attempt_at <= current,
                )
                .order_by(SmsIncidentNotice.created_at, SmsIncidentNotice.id)
            )
        )


def next_due(engine: Engine, incident_id: UUID) -> datetime | None:
    """Earliest retry of a copy still behind its incident (None: nothing left to do)."""
    with Session(engine) as session:
        incident = session.get(SmsConnectivityIncident, incident_id)
        if incident is None:
            return None
        return session.scalar(
            select(SmsIncidentNotice.next_attempt_at)
            .where(
                SmsIncidentNotice.incident_id == incident_id,
                or_(
                    SmsIncidentNotice.status == "pending",
                    (SmsIncidentNotice.status == "sent")
                    & (SmsIncidentNotice.rendered_revision < incident.revision),
                    (SmsIncidentNotice.status == "uncertain")
                    & (SmsIncidentNotice.replacements == 0)
                    & (SmsIncidentNotice.rendered_revision < incident.revision),
                ),
            )
            .order_by(SmsIncidentNotice.next_attempt_at)
            .limit(1)
        )


def start_notice(engine: Engine, notice_id: UUID) -> NoticeWork | None:
    """Claims one copy for a send or an edit to the incident's current revision."""
    with Session(engine) as session, session.begin():
        notice = session.get(SmsIncidentNotice, notice_id, with_for_update=True)
        current = now(session)
        if notice is None or notice.next_attempt_at > current:
            return None
        incident = session.get(SmsConnectivityIncident, notice.incident_id)
        assert incident is not None
        if notice.status == "sent" and notice.rendered_revision >= incident.revision:
            return None
        if notice.status == "uncertain":
            # The first copy may exist: replace it at most once, only for a newer revision.
            if notice.replacements >= 1 or notice.rendered_revision >= incident.revision:
                return None
            notice.replacements, notice.telegram_message_id = 1, None
        elif notice.status not in {"pending", "sent"}:
            return None
        admin_id = session.scalar(
            select(Admin.id)
            .join(User, User.id == Admin.user_id)
            .where(
                Admin.user_id == notice.recipient_user_id,
                Admin.is_active.is_(True),
                User.is_active.is_(True),
            )
        )
        chat_id = session.scalar(
            select(TelegramIdentity.telegram_id).where(
                TelegramIdentity.user_id == notice.recipient_user_id
            )
        )
        if (
            admin_id is None
            or chat_id is None
            or not has_permission(session, admin_id, PermissionCode.SMS_READ)
        ):
            notice.status, notice.updated_at = "revoked", current
            return None
        token = uuid4()
        message_id = notice.telegram_message_id if notice.status == "sent" else None
        notice.status = "editing" if message_id is not None else "sending"
        if message_id is None:
            # A send that ends unconfirmed (uncertain) already carried this revision.
            notice.rendered_revision = incident.revision
        notice.claim_token, notice.claim_until = token, current + CLAIM
        notice.attempt_count += 1
        notice.updated_at = current
        return NoticeWork(
            notice.id, token, chat_id, message_id, render(session, incident), incident.revision
        )


def finish_notice(
    engine: Engine,
    work: NoticeWork,
    *,
    message_id: int | None = None,
    error_code: str | None = None,
    retryable: bool = False,
    retry_after: float | None = None,
) -> str:
    with Session(engine) as session, session.begin():
        notice = session.get(SmsIncidentNotice, work.notice_id, with_for_update=True)
        current = now(session)
        if notice is None or notice.claim_token != work.token:
            return "lost"  # the claim expired and was already reclassified
        notice.claim_token, notice.claim_until, notice.updated_at = None, None, current
        if error_code is None or error_code == "telegram.not_modified":
            notice.status, notice.error_code = "sent", None
            if message_id is not None:
                notice.telegram_message_id = message_id
            notice.rendered_revision, notice.attempt_count = work.revision, 0
        elif error_code == "telegram.edit_target_missing":
            # Deleted or no longer editable: one replacement message, never a stream of them.
            if notice.replacements == 0:
                notice.status, notice.telegram_message_id = "pending", None
                notice.replacements = 1
            else:
                notice.status = "failed"
            notice.error_code = error_code
        elif retry_after is not None or (retryable and notice.attempt_count < MAX_ATTEMPTS):
            delay = retry_after or min(1800, 30 * 2 ** (notice.attempt_count - 1))
            notice.status = "sent" if work.edit else "pending"
            notice.next_attempt_at = current + timedelta(seconds=delay)
            notice.error_code = error_code
        elif work.edit:
            # The copy stays as it is; the next revision tries again.
            notice.status, notice.rendered_revision = "sent", work.revision
            notice.error_code, notice.attempt_count = error_code, 0
        else:
            notice.status = "failed"
            notice.error_code = error_code if not retryable else "telegram.retry_exhausted"
        return notice.status
