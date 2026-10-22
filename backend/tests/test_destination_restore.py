# ruff: noqa: F811
"""Issue #43: an SMS mapping and its card keep independent states. Re-enabling a mapping never
restores an archived card; the card is restored only by an explicit, concurrency-checked
change of its own state, which affects new quotes only."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Barrier

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_admin_core import CSRF, make_admin
from test_payments import attempt, data, setup  # noqa: F401
from test_sms_ready_checkout import SECOND, card, state
from test_sms_settlement import sms_setup  # noqa: F401

from flexvpn.access import PermissionCode as P
from flexvpn.admin_directory import ManagementError, Stale
from flexvpn.models import AdminAuditLog, BankDestination, PaymentAttempt, SmsDestinationMapping
from flexvpn.payment_config import set_destination_state
from flexvpn.sms_config import set_mapping_state

ORIGIN = "https://admin.example.test"


@contextmanager
def admin_client(monkeypatch, tmp_path, issued):
    from fastapi.testclient import TestClient

    from flexvpn.admin_auth import ADMIN_COOKIE
    from flexvpn.api import create_app

    root = tmp_path / "api-private"
    root.mkdir(mode=0o700, exist_ok=True)
    monkeypatch.setenv("FLEXVPN_ADMIN_SESSION_ORIGINS", f'["{ORIGIN}"]')
    monkeypatch.setenv("FLEXVPN_PRIVATE_STORAGE_ROOT", str(root))
    with TestClient(create_app(), base_url="https://api.example.test") as browser:
        browser.cookies.set(ADMIN_COOKIE, issued.credential.get_secret_value())
        yield browser


def body(seen, **change):
    active, eligible, priority = seen
    return {
        "is_active": change.get("is_active", active),
        "payment_eligible": change.get("payment_eligible", eligible),
        "priority": change.get("priority", priority),
        "expected_is_active": active,
        "expected_payment_eligible": eligible,
        "expected_priority": priority,
    }


def stored(engine, destination):
    with Session(engine) as session:
        row = session.get(BankDestination, destination)
        return row.is_active, row.payment_eligible, row.priority


def test_reenabling_a_mapping_never_restores_an_archived_card(
    engine, setup, data, sms_setup, phase2_owner
):
    owner = phase2_owner.principal
    state(engine, owner, setup.destination, active=False, eligible=False, priority=3)
    with Session(engine) as session, session.begin():
        mapping = session.scalar(select(SmsDestinationMapping.id))
        set_mapping_state(session, owner, mapping, enabled=False, expected_enabled=True)
    with Session(engine) as session, session.begin():
        set_mapping_state(session, owner, mapping, enabled=True, expected_enabled=False)
    assert stored(engine, setup.destination) == (False, False, 3)


def test_explicit_restore_is_stale_checked_and_leaves_attempts_and_mappings(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch, tmp_path
):
    owner = phase2_owner.principal
    other = card(engine, setup, owner, SECOND, priority=7)
    with Session(engine) as session, session.begin():
        _, issued = attempt(session, data)
    state(engine, owner, setup.destination, active=False, eligible=False, priority=3)
    url = f"/admin/payments/destinations/{setup.destination}/state"
    headers = {**CSRF, "Origin": ORIGIN}
    with admin_client(monkeypatch, tmp_path, phase2_owner) as client:
        seen = (False, False, 3)
        missing = client.post(url, headers=headers, json={"is_active": True})
        assert missing.status_code == 422
        unchanged = client.post(url, headers=headers, json=body(seen))
        assert unchanged.status_code == 409 and unchanged.json() == {"detail": "unchanged"}
        restored = client.post(url, headers=headers, json=body(seen, is_active=True, priority=1))
        assert restored.status_code == 204, restored.text
        # The same screen submitted again is stale now, not a silent overwrite.
        again = client.post(url, headers=headers, json=body(seen, is_active=True))
        assert again.status_code == 409 and again.json() == {"detail": "stale"}
    assert stored(engine, setup.destination) == (True, False, 1)  # eligibility stays explicit
    assert stored(engine, other) == (True, True, 7)
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(SmsDestinationMapping)) == 1
        assert session.scalar(select(SmsDestinationMapping.enabled))
        kept = session.scalar(
            select(PaymentAttempt.destination_id).where(
                PaymentAttempt.public_token == issued.public_token
            )
        )
        assert kept == setup.destination
        audits = session.scalar(
            select(func.count())
            .select_from(AdminAuditLog)
            .where(AdminAuditLog.target_id == setup.destination)
        )
        assert audits == 3  # created, archived, restored: refused calls leave no record


def test_destination_state_rbac(engine, setup, data, sms_setup, monkeypatch, tmp_path):
    sms_only, _ = make_admin(engine, [(P.SMS_READ, "global"), (P.SMS_MANAGE, "global")])
    url = f"/admin/payments/destinations/{setup.destination}/state"
    with admin_client(monkeypatch, tmp_path, sms_only) as client:
        refused = client.post(
            url, headers={**CSRF, "Origin": ORIGIN}, json=body((True, True, 0), priority=2)
        )
        assert refused.status_code == 403
    with Session(engine) as session, session.begin():
        with pytest.raises(Exception, match="(?i)permission"):
            set_destination_state(
                session,
                sms_only.principal,
                setup.destination,
                is_active=False,
                payment_eligible=False,
                expected=(True, True, 0),
            )
    assert stored(engine, setup.destination) == (True, True, 0)


def test_two_admins_restoring_at_once_change_the_card_once(engine, setup, data, phase2_owner):
    owner = phase2_owner.principal
    state(engine, owner, setup.destination, active=False, eligible=False, priority=0)
    second, _ = make_admin(engine, [(P.PAYMENTS_MANAGE, "global")])
    barrier = Barrier(2)

    def restore(actor, priority):
        barrier.wait()
        try:
            with Session(engine) as session, session.begin():
                set_destination_state(
                    session,
                    actor,
                    setup.destination,
                    is_active=True,
                    payment_eligible=True,
                    priority=priority,
                    expected=(False, False, 0),
                )
            return "ok"
        except Stale:
            return "stale"
        except ManagementError as error:
            return error.code

    with ThreadPoolExecutor(2) as pool:
        results = sorted(pool.map(restore, [owner, second.principal], [1, 2]))
    assert results == ["ok", "stale"]
    active, eligible, priority = stored(engine, setup.destination)
    assert (active, eligible) == (True, True) and priority in (1, 2)
