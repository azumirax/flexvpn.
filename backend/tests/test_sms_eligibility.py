# ruff: noqa: F811
"""Issue #40: authenticated bank credits are judged on financial evidence, never on telemetry."""

import hashlib
import hmac
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_payments import data, setup, submit  # noqa: F401
from test_sms_settlement import (  # noqa: F401
    KEY,
    body,
    count,
    deliver,
    new_attempt,
    raw_event,
    sms_setup,
)

from flexvpn import sms_gateway
from flexvpn.models import (
    AcceptedPayment,
    OutboxEvent,
    PaymentReview,
    ServiceOrder,
    SmsDestinationMapping,
    SmsDevice,
    SmsEvent,
    SmsProcessing,
)
from flexvpn.payment_matching import maintenance, process_event
from flexvpn.sms_config import configure_sender, save_device, set_mapping_state
from flexvpn.sms_readiness import effective_mode

TELEMETRY = {
    # ping status, Ping age, last authenticated contact age (None = never)
    "pass": ("pass", 5, 5),
    "warn": ("warn", 135, 135),  # production incident: warn, 135 s old
    "fail": ("fail", 20, 20),  # upstream v1.77.0: battery below 10 % reports fail
    "old": ("pass", 1200, 1200),
    "none": (None, None, None),
    "offline": ("pass", 7200, 7200),
}


def telemetry(engine, device_id, name):
    status, ping_age, contact_age = TELEMETRY[name]
    now = datetime.now(UTC)
    with Session(engine) as session, session.begin():
        device = session.get(SmsDevice, device_id)
        device.ping_status = status
        device.last_heartbeat_at = None if ping_age is None else now - timedelta(seconds=ping_age)
        device.last_authenticated_at = (
            None if contact_age is None else now - timedelta(seconds=contact_age)
        )


def review_notices(session):
    return session.scalar(
        select(func.count())
        .select_from(OutboxEvent)
        .where(OutboxEvent.event_type == "payment.review_required")
    )


@pytest.mark.parametrize("receipt_first", [True, False])
@pytest.mark.parametrize("state", list(TELEMETRY))
def test_authenticated_credit_settles_whatever_the_telemetry(
    engine, setup, data, sms_setup, monkeypatch, state, receipt_first
):
    order, view = new_attempt(engine, data, monkeypatch)
    if receipt_first:
        submit(engine, setup, data, view)
    telemetry(engine, sms_setup, state)
    # Ingest, then the worker runs after the telemetry went stale again (a lagging queue).
    event = deliver(engine, setup, sms_setup, body=body(view.expected_amount_rial), process=False)
    telemetry(engine, sms_setup, state)
    process_event(engine, setup.files, event)
    if not receipt_first:
        submit(engine, setup, data, view)
        from flexvpn.models import PaymentAttempt
        from flexvpn.payment_matching import reevaluate_attempt

        with Session(engine) as session, session.begin():
            reevaluate_attempt(session, session.scalar(select(PaymentAttempt.id)))
    with Session(engine) as session:
        payment = session.scalar(select(AcceptedPayment))
        assert payment is not None and payment.provenance == "AUTO"
        assert count(session, AcceptedPayment) == 1
        assert session.get(ServiceOrder, order.id).status == "paid"
        assert session.get(SmsProcessing, event).outcome == "SETTLED"
        assert "DEVICE_OFFLINE" not in session.scalar(select(PaymentReview.reasons))
        assert review_notices(session) == 0


def test_degraded_connectivity_never_creates_reviews(engine, setup, data, sms_setup, monkeypatch):
    _, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view)
    for state in ("warn", "fail", "old", "offline", "none"):
        telemetry(engine, sms_setup, state)
        with Session(engine) as session, session.begin():
            maintenance(session)
    with Session(engine) as session:
        assert session.get(SmsDevice, sms_setup).health == "OFFLINE"
        assert session.scalar(select(PaymentReview.reasons)) in (None, [])
        assert review_notices(session) == 0


def test_device_disabled_after_ingest_blocks_auto(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    _, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view)
    event = deliver(engine, setup, sms_setup, body=body(view.expected_amount_rial), process=False)
    with Session(engine) as session, session.begin():
        device = session.get(SmsDevice, sms_setup)
        save_device(
            session,
            phase2_owner.principal,
            external_id=device.external_id,
            label=device.label,
            signing_key_file_id=device.signing_key_file_id,
            enabled=False,
            device_id=device.id,
        )
    process_event(engine, setup.files, event)
    with Session(engine) as session:
        assert count(session, AcceptedPayment) == 0
        result = session.get(SmsProcessing, event)
        assert result.outcome == "REVIEW" and "DEVICE_DISABLED" in result.reasons


def test_sender_disabled_after_ingest_is_not_evidence(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    _, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view)
    event = deliver(engine, setup, sms_setup, body=body(view.expected_amount_rial), process=False)
    with Session(engine) as session, session.begin():
        configure_sender(
            session,
            phase2_owner.principal,
            sender="+9815560001",
            bank_id=setup.bank,
            is_test=False,
            enabled=False,
        )
    process_event(engine, setup.files, event)
    with Session(engine) as session:
        assert count(session, AcceptedPayment) == 0
        assert session.get(SmsProcessing, event).outcome == "RETAINED"


def test_disabled_mapping_and_test_sender_never_settle(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    _, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view)
    telemetry(engine, sms_setup, "warn")
    test_event = deliver(
        engine, setup, sms_setup, body=body(view.expected_amount_rial), sender="+989000000000"
    )
    with Session(engine) as session, session.begin():
        mapping = session.scalar(select(SmsDestinationMapping.id))
        set_mapping_state(
            session, phase2_owner.principal, mapping, enabled=False, expected_enabled=True
        )
    event = deliver(engine, setup, sms_setup, body=body(view.expected_amount_rial))
    with Session(engine) as session:
        assert count(session, AcceptedPayment) == 0
        assert session.get(SmsProcessing, test_event).outcome.startswith("WOULD_")
        result = session.get(SmsProcessing, event)
        assert result.outcome == "UNMATCHED" and "DESTINATION_AMBIGUOUS" in result.reasons


def test_parser_suspension_still_blocks_auto(engine, setup, data, sms_setup, monkeypatch):
    from flexvpn.models import BankParser

    _, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view)
    with Session(engine) as session, session.begin():
        session.get(BankParser, setup.bank).suspended = True
    event = deliver(engine, setup, sms_setup, body=body(view.expected_amount_rial))
    with Session(engine) as session:
        assert count(session, AcceptedPayment) == 0
        assert "PARSER_DRIFT" in session.get(SmsProcessing, event).reasons


@pytest.mark.parametrize("problem", ["signature", "disabled"])
def test_unauthenticated_or_revoked_events_leave_no_evidence(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch, problem
):
    _, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view)
    raw = raw_event(body=body(view.expected_amount_rial))
    stamp = str(int(datetime.now(UTC).timestamp()))
    key = b"z" * len(KEY) if problem == "signature" else KEY
    signature = hmac.new(key, raw + stamp.encode(), hashlib.sha256).hexdigest()
    if problem == "disabled":
        with Session(engine) as session, session.begin():
            device = session.get(SmsDevice, sms_setup)
            save_device(
                session,
                phase2_owner.principal,
                external_id=device.external_id,
                label=device.label,
                signing_key_file_id=device.signing_key_file_id,
                enabled=False,
                device_id=device.id,
            )
    before = None
    with Session(engine) as session:
        before = count(session, SmsEvent)
    with pytest.raises(sms_gateway.GatewayRejected):
        sms_gateway.ingest(
            engine, setup.files, sms_setup, raw, timestamp=stamp, signature=signature, https=True
        )
    with Session(engine) as session:
        assert count(session, SmsEvent) == before
        assert count(session, AcceptedPayment) == 0


def test_no_sms_never_settles_from_a_receipt(engine, setup, data, sms_setup, phase2_owner):
    from test_payments import expired

    _, old = expired(engine, data, phase2_owner)
    with Session(engine) as session, session.begin():
        maintenance(session)
    with Session(engine) as session:
        assert count(session, AcceptedPayment) == 0


@pytest.mark.parametrize(
    "mapping,device,mode,suspended,verification,expected",
    [
        (True, True, "AUTO", False, "SMS_ASSISTED", "AUTO"),
        (False, True, "AUTO", False, "SMS_ASSISTED", "OFF"),
        (True, False, "AUTO", False, "SMS_ASSISTED", "OFF"),
        (True, True, "SHADOW", False, "SMS_ASSISTED", "SHADOW"),
        (True, True, "AUTO", True, "SMS_ASSISTED", "MANUAL"),
        (True, True, "AUTO", False, "MANUAL", "MANUAL"),
        (True, True, "OFF", False, "SMS_ASSISTED", "OFF"),
    ],
)
def test_effective_mode_is_configuration_only(
    mapping, device, mode, suspended, verification, expected
):
    from flexvpn.models import BankParser
    from flexvpn.sms_config import SmsPolicyInput

    parser = BankParser(parser_key="mellat", version=1, mode=mode, suspended=suspended)
    settings = SmsPolicyInput(verification_mode=verification)
    assert (
        effective_mode(settings, mapping_enabled=mapping, device_enabled=device, parser=parser)
        == expected
    )


def test_device_view_separates_connectivity_from_effective_mode(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    from fastapi.testclient import TestClient

    from flexvpn.admin_auth import ADMIN_COOKIE
    from flexvpn.api import create_app

    monkeypatch.setenv("FLEXVPN_PRIVATE_STORAGE_ROOT", str(setup.files.storage.root))
    telemetry(engine, sms_setup, "offline")
    with Session(engine) as session, session.begin():
        maintenance(session)
    with TestClient(create_app(), base_url="https://api.example.test") as client:
        client.cookies.set(ADMIN_COOKIE, phase2_owner.credential.get_secret_value())
        row = client.get("/admin/payments/devices").json()[0]
        assert row["health"] == "OFFLINE"
        assert row["destinations"][0]["effective_mode"] == "AUTO"
