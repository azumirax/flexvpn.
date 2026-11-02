# ruff: noqa: F811
"""Issue #44: phone connectivity inferred by the server from authenticated contact only, one
editable Telegram message per outage episode and admin, a new message only after 60 minutes
of steady contact. Simulated times drive the state machine; delivery uses a fake Telegram."""

import asyncio
import json
import random
from datetime import timedelta
from uuid import uuid4

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session
from test_admin_core import make_admin
from test_payments import setup  # noqa: F401
from test_phase4b_notifications import FakeSender
from test_sms_settlement import deliver, sms_setup  # noqa: F401

from flexvpn import telegram_delivery as delivery
from flexvpn.access import PermissionCode as P
from flexvpn.models import (
    OutboxEvent,
    RolePermission,
    SmsConnectivityIncident,
    SmsDevice,
    SmsDevicePing,
    SmsIncidentNotice,
)
from flexvpn.sms_config import SmsPolicyInput, now, policy
from flexvpn.sms_connectivity import (
    CONNECTED,
    DISABLED,
    INFERRED_OFFLINE,
    NO_CONTACT,
    SUSPECT,
    connectivity,
    due_notices,
    observe,
    start_notice,
)
from flexvpn.telegram_delivery import DeliveryError


class Telegram(FakeSender):
    """Records sends and edits; scripted edit errors (None = succeed)."""

    def __init__(self, edit_errors=None, send_errors=None):
        super().__init__(send_errors)
        self.edits: list[tuple[int, int, str]] = []
        self.edit_errors = list(edit_errors or [])

    async def edit(self, chat_id, message_id, text):
        if self.edit_errors:
            error = self.edit_errors.pop(0)
            if error is not None:
                raise error
        self.edits.append((chat_id, message_id, text))


class Phone:
    """One synthetic phone on a simulated clock (seconds from the test start)."""

    def __init__(self, engine, device):
        self.engine, self.device = engine, device
        with Session(engine) as session:
            self.start = now(session)

    def at(self, seconds):
        return self.start + timedelta(seconds=seconds)

    def contact(self, seconds):
        """An authenticated contact as ingest records it (with the contact before it)."""
        with Session(self.engine) as session, session.begin():
            device = session.get(SmsDevice, self.device)
            previous, device.last_authenticated_at = device.last_authenticated_at, self.at(seconds)
            observe(session, device, self.at(seconds), policy(session), previous_contact=previous)

    def tick(self, seconds):
        """One worker cycle."""
        with Session(self.engine) as session, session.begin():
            device = session.get(SmsDevice, self.device)
            observe(session, device, self.at(seconds), policy(session))


def send_notices(engine, telegram, rounds=3):
    for _ in range(rounds):
        asyncio.run(
            delivery.process_batch(
                engine, telegram, event_types=(delivery.CONNECTIVITY_NOTICE,), limit=50
            )
        )


def incidents(engine):
    with Session(engine) as session:
        return list(
            session.scalars(
                select(SmsConnectivityIncident).order_by(SmsConnectivityIncident.opened_at)
            )
        )


def copies(engine, status=None):
    with Session(engine) as session:
        query = select(SmsIncidentNotice)
        if status:
            query = query.where(SmsIncidentNotice.status == status)
        return list(session.scalars(query))


def quiet(engine):
    """Fixture traffic out of the way: the phone is freshly connected, nothing queued."""
    with engine.begin() as connection:
        connection.execute(delete(OutboxEvent))


def test_state_uses_server_contact_time_only():
    settings = SmsPolicyInput()
    assert (settings.heartbeat_stale_seconds, settings.heartbeat_offline_seconds) == (70, 115)
    device = SmsDevice(enabled=True)
    from datetime import UTC, datetime

    current = datetime(2026, 10, 21, 12, 0, tzinfo=UTC)
    assert connectivity(device, current, settings) == NO_CONTACT
    # A phone clock running ahead (signed heartbeat in the future) proves nothing.
    device.last_heartbeat_at = current + timedelta(minutes=4)
    for age, state in ((0, CONNECTED), (69, CONNECTED), (70, SUSPECT), (114, SUSPECT)):
        device.last_authenticated_at = current - timedelta(seconds=age)
        assert connectivity(device, current, settings) == state
    device.last_authenticated_at = current - timedelta(seconds=115)
    assert connectivity(device, current, settings) == INFERRED_OFFLINE
    device.enabled = False
    assert connectivity(device, current, settings) == DISABLED


def test_flapping_phone_is_one_message_per_admin_edited_in_place(
    engine, setup, sms_setup, phase2_owner
):
    reader, _ = make_admin(engine, [(P.SMS_READ, "global")])
    make_admin(engine, [(P.PAYMENTS_MANAGE, "global")])  # no SMS access: never notified
    quiet(engine)
    phone, telegram = Phone(engine, sms_setup), Telegram()
    phone.contact(0)
    for flap in range(10):
        base = flap * 200
        phone.tick(base + 120)  # 120 s silent: inferred offline
        send_notices(engine, telegram)
        phone.contact(base + 130)
        send_notices(engine, telegram)
    (incident,) = incidents(engine)
    assert (incident.state, incident.outage_count, incident.closed_at) == ("RESUMED", 10, None)
    assert len(telegram.sent) == 2  # owner and the SMS reader; one first message each
    # FakeSender numbers messages 1001, 1002, ... in send order.
    first = {chat: 1001 + index for index, (chat, _) in enumerate(telegram.sent)}
    assert {(chat, message) for chat, message, _ in telegram.edits} == set(first.items())
    assert {c.telegram_message_id for c in copies(engine)} == set(first.values())
    final = {chat: text for chat, _, text in telegram.edits}
    for chat in first:
        # #50C: short text, the real count, one edited message per admin.
        assert final[chat].endswith("قطعی‌های دوره: 10")
        assert "— متصل" in final[chat] and len(final[chat].splitlines()) == 2
    assert {c.recipient_user_id for c in copies(engine)} == {
        phase2_owner_user(engine, phase2_owner),
        reader_user(engine, reader),
    }
    assert all(
        c.status == "sent" and c.rendered_revision == incident.revision for c in copies(engine)
    )


def phase2_owner_user(engine, owner):
    from flexvpn.models import Admin

    with Session(engine) as session:
        return session.scalar(select(Admin.user_id).where(Admin.id == owner.principal.admin_id))


reader_user = phase2_owner_user


def test_sixty_minutes_of_steady_contact_end_the_episode(engine, setup, sms_setup, phase2_owner):
    quiet(engine)
    phone, telegram = Phone(engine, sms_setup), Telegram()
    phone.contact(0)
    phone.tick(120)
    phone.contact(125)
    send_notices(engine, telegram)

    def steady(start, minutes):
        t = start
        while t < start + minutes * 60:
            t += 45
            phone.contact(t)
            phone.tick(t + 1)
        return t

    # 59 minutes of steady contact, then a drop: still the same episode, the same message.
    last = steady(125, 59)
    assert incidents(engine)[0].closed_at is None
    phone.tick(last + 120)
    phone.contact(last + 125)
    send_notices(engine, telegram)
    (incident,) = incidents(engine)
    assert incident.outage_count == 2 and len(telegram.sent) == 1
    # A full 60 minutes of contact closes it with a final edit; the next drop is a new message.
    last = steady(last + 125, 60)
    send_notices(engine, telegram)
    (closed,) = incidents(engine)
    assert closed.closed_reason == "STABLE"
    assert "60 دقیقه پایدار؛ دوره بسته شد" in telegram.edits[-1][2]
    phone.tick(last + 120)
    send_notices(engine, telegram)
    assert len(incidents(engine)) == 2 and len(telegram.sent) == 2


def test_outage_ended_between_worker_cycles_still_counts(engine, setup, sms_setup, phase2_owner):
    quiet(engine)
    phone, telegram = Phone(engine, sms_setup), Telegram()
    phone.contact(0)
    phone.tick(100)  # suspect only: nothing to announce
    assert incidents(engine) == []
    phone.contact(130)  # 130 s silence ended before the next cycle saw it
    send_notices(engine, telegram)
    (incident,) = incidents(engine)
    assert (incident.state, incident.outage_count) == ("RESUMED", 1)
    assert incident.last_offline_at == phone.at(115)
    assert incident.last_contact_before_at == phone.at(0)
    assert len(telegram.sent) == 1 and "— متصل" in telegram.sent[0][1].text
    phone.contact(170)
    phone.contact(300)  # a second missed gap restarts the 60-minute stability clock
    (incident,) = incidents(engine)
    assert (incident.outage_count, incident.healthy_since) == (2, phone.at(300))


def ping(checks, status):
    return json.dumps(
        {
            "id": str(uuid4()),
            "webhookId": "test-webhook",
            "deviceId": "synthetic-device",
            "event": "system:ping",
            "payload": {"health": {"status": status, "checks": checks}},
        }
    ).encode()


def test_battery_warn_ping_is_contact_not_an_outage(engine, setup, sms_setup, phase2_owner):
    quiet(engine)
    checks = {
        "battery:level": {
            "status": "warn",
            "observedValue": 15,
            "observedUnit": "percent",
            "description": "Battery level in percent",
        },
        "connection:status": {"status": "pass", "observedValue": 1, "observedUnit": "boolean"},
        "custom:secret": {"status": "pass", "observedValue": 7, "description": "free text"},
    }
    with engine.begin() as connection:  # the fixture's own Ping was signed this second
        connection.execute(
            update(SmsDevice).values(last_heartbeat_at=text("now() - interval '10 seconds'"))
        )
    deliver(engine, setup, sms_setup, raw=ping(checks, "warn"))
    with Session(engine) as session, session.begin():
        row = session.get(SmsDevicePing, sms_setup)
        assert row.health_checks == {
            "battery:level": {"status": "warn", "value": 15},
            "connection:status": {"status": "pass", "value": 1},
        }
        assert session.get(SmsDevice, sms_setup).ping_status == "warn"
        from flexvpn.payment_matching import maintenance

        maintenance(session)
        assert session.get(SmsDevice, sms_setup).health == "ONLINE"
        assert session.scalar(select(func.count()).select_from(OutboxEvent)) == 0
    assert incidents(engine) == []


def test_ping_interval_is_observed_never_set(engine, setup, sms_setup, phase2_owner):
    with Session(engine) as session, session.begin():
        row = session.get(SmsDevicePing, sms_setup)
        received = row.last_received_at
    for gap in (45, 47, 44, 400, 46):  # the 400 s outage is not an interval
        with engine.begin() as connection:
            connection.execute(
                update(SmsDevicePing)
                .where(SmsDevicePing.device_id == sms_setup)
                .values(last_received_at=text(f"clock_timestamp() - interval '{gap} seconds'"))
            )
        deliver(engine, setup, sms_setup, event="system:ping")
    with Session(engine) as session:
        row = session.get(SmsDevicePing, sms_setup)
        assert row.last_received_at > received
        assert 44 <= row.observed_interval_seconds <= 47


def test_crash_flood_deleted_message_and_revoked_admin(engine, setup, sms_setup, phase2_owner):
    reader, role = make_admin(engine, [(P.SMS_READ, "global")])
    quiet(engine)
    phone = Phone(engine, sms_setup)
    phone.contact(0)
    phone.tick(120)
    (incident,) = incidents(engine)
    # A crash between "sending" and Telegram's answer: never resent for the same revision.
    owner_copy = next(
        c for c in copies(engine) if c.recipient_user_id != reader_user(engine, reader)
    )
    assert start_notice(engine, owner_copy.id) is not None
    with engine.begin() as connection:
        connection.execute(
            update(SmsIncidentNotice)
            .where(SmsIncidentNotice.id == owner_copy.id)
            .values(claim_until=text("clock_timestamp() - interval '1 second'"))
        )
    due_notices(engine, incident.id)
    telegram = Telegram()
    send_notices(engine, telegram)
    by_status = {c.recipient_user_id: c.status for c in copies(engine)}
    assert sorted(by_status.values()) == ["sent", "uncertain"]
    assert len(telegram.sent) == 1  # only the reader's copy
    # The next revision replaces the uncertain copy once; edits flow normally afterwards.
    phone.contact(130)
    send_notices(engine, telegram)
    assert len(telegram.sent) == 2 and len(telegram.edits) == 1
    owner = next(c for c in copies(engine) if c.id == owner_copy.id)
    assert (owner.status, owner.replacements) == ("sent", 1)
    # Flood control: the edit waits, the copy keeps its message, nothing is lost.
    phone.tick(260)
    flooded = Telegram(
        edit_errors=[DeliveryError("telegram.flood", retryable=True, retry_after=30)]
    )
    send_notices(engine, flooded, rounds=1)
    assert (
        len([c for c in copies(engine) if c.rendered_revision < incidents(engine)[0].revision]) >= 1
    )
    with engine.begin() as connection:
        connection.execute(
            update(SmsIncidentNotice).values(next_attempt_at=text("clock_timestamp()"))
        )
        connection.execute(
            update(OutboxEvent)
            .where(
                OutboxEvent.event_type == delivery.CONNECTIVITY_NOTICE,
                OutboxEvent.status == "failed",  # the deferred one; completed rows are final
            )
            .values(available_at=text("clock_timestamp()"))
        )
    send_notices(engine, telegram)
    revision = incidents(engine)[0].revision
    assert all(c.rendered_revision == revision for c in copies(engine))
    # A deleted message is replaced once; a second deletion stops that copy for good.
    missing = DeliveryError("telegram.edit_target_missing", retryable=False)
    phone.contact(270)
    deleted = Telegram(edit_errors=[missing, missing, None])
    send_notices(engine, deleted)
    # The reader's copy is replaced once; the owner's already used its one replacement.
    assert len(deleted.sent) == 1
    phone.tick(400)
    again = Telegram(edit_errors=[missing, missing])
    send_notices(engine, again)
    assert again.sent == [] and {c.status for c in copies(engine)} == {"failed"}
    # Losing SMS access mid-episode revokes that admin's copy on the next change.
    with engine.begin() as connection:
        connection.execute(delete(RolePermission).where(RolePermission.role_id == role))
        connection.execute(
            update(SmsIncidentNotice).values(
                status="sent", telegram_message_id=5000, error_code=None
            )
        )
    phone.contact(410)
    later = Telegram()
    send_notices(engine, later)
    statuses = {c.recipient_user_id: c.status for c in copies(engine)}
    assert statuses[reader_user(engine, reader)] == "revoked"
    assert len(later.edits) == 1 and later.sent == []


def test_not_modified_counts_as_delivered(engine, setup, sms_setup, phase2_owner):
    quiet(engine)
    phone = Phone(engine, sms_setup)
    phone.contact(0)
    phone.tick(120)
    send_notices(engine, Telegram())
    phone.contact(125)
    same = Telegram(edit_errors=[DeliveryError("telegram.not_modified", retryable=False)])
    send_notices(engine, same)
    revision = incidents(engine)[0].revision
    assert [(c.status, c.rendered_revision) for c in copies(engine)] == [("sent", revision)]


def test_disabling_the_phone_closes_its_episode(engine, setup, sms_setup, phase2_owner):
    quiet(engine)
    phone, telegram = Phone(engine, sms_setup), Telegram()
    phone.contact(0)
    phone.tick(120)
    send_notices(engine, telegram)
    with engine.begin() as connection:
        connection.execute(update(SmsDevice).values(enabled=False))
    phone.tick(130)
    send_notices(engine, telegram)
    (incident,) = incidents(engine)
    assert incident.closed_reason == "DISABLED" and "غیرفعال شد" in telegram.edits[-1][2]


def test_timing_margins_for_a_45_second_ping_and_30_second_worker():
    """Owner condition 3: the initial 70/115 s thresholds against the fixed 45 s Ping, network
    latency and the 30 s worker cycle, one simulated day per case. Margins: without a lost Ping
    a delay up to ~25 s stays CONNECTED and up to ~70 s never reads offline; after one lost
    Ping the next may be ~25 s late; two lost Pings are always an inferred outage."""
    settings = SmsPolicyInput()
    stale, offline = settings.heartbeat_stale_seconds, settings.heartbeat_offline_seconds

    def run(*, spike, lost=frozenset(), seed=20261021):
        rng = random.Random(seed)
        # Latency 0.2-8 s; every 20th Ping is delayed ``spike`` s more (Doze, mobile network).
        arrivals = sorted(
            i * 45.0 + rng.uniform(0.2, 8) + (spike if i % 20 == 0 else 0)
            for i in range(1920)
            if i not in lost
        )
        worst = max(b - a for a, b in zip(arrivals, arrivals[1:], strict=False))
        seen, index, last, tick = set(), 0, arrivals[0], rng.uniform(0, 30)
        while tick < arrivals[-1]:
            while index < len(arrivals) and arrivals[index] <= tick:
                last, index = arrivals[index], index + 1
            age = tick - last
            seen.add(INFERRED_OFFLINE if age >= offline else SUSPECT if age >= stale else CONNECTED)
            tick += 30
        return seen, worst

    seen, worst = run(spike=15)
    assert seen == {CONNECTED} and worst < stale
    seen, worst = run(spike=60)  # a minute-long delay: at most "suspect", never an outage
    assert INFERRED_OFFLINE not in seen and worst < offline
    # Lost Pings next to delayed ones (index 779 lost, 780 delayed), bounded at 15 s.
    lost_one = frozenset(range(100, 1900, 97))
    seen, worst = run(spike=15, lost=lost_one)
    assert INFERRED_OFFLINE not in seen and worst < offline
    for seed in range(20):  # two lost Pings in a row: always beyond the threshold
        assert run(spike=0, lost=frozenset({500, 501}), seed=seed)[1] >= offline


def test_devices_refresh_reads_a_server_snapshot_and_pings_nothing(
    engine, setup, sms_setup, phase2_browser
):
    from flexvpn.models import SmsEvent

    def counts():
        with Session(engine) as session:
            return tuple(
                session.scalar(select(func.count()).select_from(model))
                for model in (SmsEvent, OutboxEvent, SmsConnectivityIncident)
            )

    before = counts()
    first = phase2_browser.get("/admin/payments/devices")
    second = phase2_browser.get("/admin/payments/devices")
    assert first.status_code == second.status_code == 200
    (one,), (two,) = first.json(), second.json()
    assert two["observed_at"] > one["observed_at"]
    assert (one["connectivity"], one["incident"]) == ("CONNECTED", None)
    assert (one["suspect_after_seconds"], one["offline_after_seconds"]) == (70, 115)
    assert one["last_ping_received_at"] is not None and one["contact_age_seconds"] >= 0
    assert counts() == before  # a refresh writes nothing and asks the phone for nothing


def test_short_notice_texts_use_recorded_tehran_times():
    """#50C texts: device, state, HH:MM (Tehran) from recorded contacts, real count."""
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from flexvpn.sms_connectivity import render
    from flexvpn.telegram_bot.formatting import ltr

    session = SimpleNamespace(get=lambda model, key: SimpleNamespace(label="رضا"))
    incident = SimpleNamespace(
        device_id=1,
        closed_reason=None,
        state="OFFLINE",
        outage_count=1,
        last_contact_before_at=datetime(2026, 11, 2, 11, 16, 5, tzinfo=UTC),  # 14:46 Tehran
        last_offline_at=datetime(2026, 11, 2, 11, 32, 40, tzinfo=UTC),  # 15:02 Tehran
        last_resumed_at=None,
    )
    assert render(session, incident) == (
        f"📵 گوشی رضا — قطع احتمالی\nآخرین ارتباط: {ltr('14:46')} | تشخیص: {ltr('15:02')}\n"
        "قطعی‌های این دوره: 1"
    )
    incident.state = "RESUMED"
    incident.last_resumed_at = datetime(2026, 11, 2, 11, 44, tzinfo=UTC)  # 15:14 Tehran
    assert render(session, incident) == (
        f"✅ گوشی رضا — متصل\nوصل مجدد: {ltr('15:14')} | قطعی‌های دوره: 1"
    )
    incident.closed_reason = "STABLE"
    assert render(session, incident).startswith("✅ گوشی رضا — 60 دقیقه پایدار")
    incident.closed_reason = "DISABLED"
    assert render(session, incident).startswith("⏹ گوشی رضا — به دست مدیر غیرفعال شد")
    # No earlier contact recorded: only the server's detection time.
    incident.closed_reason, incident.state, incident.last_contact_before_at = None, "OFFLINE", None
    assert "آخرین ارتباط" not in render(session, incident)
