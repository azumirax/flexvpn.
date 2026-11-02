"""Stage 5E (spec §6.3): chat retention times as a versioned panel setting.

Precedence per value: an explicitly set environment variable, then the published panel value,
then the default. The bot picks a change up without a restart; messages already scheduled keep
their time (spec §4.8).
"""

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_admin_console import CSRF
from test_admin_core import as_admin, make_admin

from flexvpn import chat_retention as cr
from flexvpn import customer_controls as controls
from flexvpn.access import PermissionCode as P
from flexvpn.models import AdminAuditLog, CustomerConfiguration
from flexvpn.settings import Settings

pytestmark = pytest.mark.integration


def publish(engine, owner, **values):
    with Session(engine) as session, session.begin():
        return controls.save_configuration(
            session,
            owner.principal,
            key=str(uuid4()),
            data=controls.ChatRetentionConfiguration(**values),
        )


def test_precedence_environment_then_panel_then_default(engine, phase2_owner, monkeypatch):
    for name in cr.SETTING_FIELDS.values():
        monkeypatch.delenv(f"FLEXVPN_{name.upper()}", raising=False)
    plain = Settings()
    with Session(engine) as session:
        policy, sources = cr.effective_policy(session, plain)
    assert policy == cr.Policy() and set(sources.values()) == {"default"}

    publish(engine, phase2_owner, short_seconds=900, status_seconds=7_200, rejection_seconds=1_800)
    with Session(engine) as session:
        policy, sources = cr.effective_policy(session, plain)
    assert (policy.short_seconds, policy.status_seconds, policy.rejection_seconds) == (
        900,
        7_200,
        1_800,
    )
    assert set(sources.values()) == {"panel"}

    # An explicitly set environment value wins for that value only.
    monkeypatch.setenv("FLEXVPN_CHAT_STATUS_RETENTION_SECONDS", "43200")
    with Session(engine) as session:
        policy, sources = cr.effective_policy(session, Settings())
    assert policy.status_seconds == 43_200 and sources["status_seconds"] == "environment"
    assert policy.short_seconds == 900 and sources["short_seconds"] == "panel"
    # Setting the default value explicitly is still explicit.
    monkeypatch.setenv("FLEXVPN_CHAT_REJECTION_RETENTION_SECONDS", "3600")
    with Session(engine) as session:
        policy, sources = cr.effective_policy(session, Settings())
    assert policy.rejection_seconds == 3_600 and sources["rejection_seconds"] == "environment"


def test_bot_policy_refreshes_without_restart(engine, phase2_owner, monkeypatch):
    for name in cr.SETTING_FIELDS.values():
        monkeypatch.delenv(f"FLEXVPN_{name.upper()}", raising=False)
    live = cr.LivePolicy(engine, Settings())
    assert live.delay(cr.Retention.STATUS) == timedelta(hours=3)
    publish(engine, phase2_owner, status_seconds=3_600)
    assert live.delay(cr.Retention.STATUS) == timedelta(hours=3)  # no I/O in delay()
    live.refresh()
    assert live.delay(cr.Retention.STATUS) == timedelta(hours=1)
    assert live.delay(cr.Retention.SHORT) == timedelta(minutes=10)
    assert live.delay(cr.Retention.KEEP) is None


def test_values_outside_the_bounds_are_refused():
    for values in (
        {"short_seconds": 59},
        {"short_seconds": 3_601},
        {"status_seconds": 599},
        {"rejection_seconds": 165_601},
    ):
        with pytest.raises(ValueError):
            controls.ChatRetentionConfiguration(**values)


def test_chat_retention_api_contract(engine, phase2_owner, phase2_browser, monkeypatch):
    for name in cr.SETTING_FIELDS.values():
        monkeypatch.delenv(f"FLEXVPN_{name.upper()}", raising=False)
    owner = as_admin(phase2_browser, phase2_owner)
    view = owner.get("/admin/customer-controls/chat-retention").json()
    assert view["effective"] == {
        "short_seconds": 600,
        "status_seconds": 10_800,
        "rejection_seconds": 3_600,
    }
    assert set(view["sources"].values()) == {"default"} and view["panel"] is None
    body = {"short_seconds": 600, "status_seconds": 7_200, "rejection_seconds": 3_600}
    url = "/admin/customer-controls/chat-retention"
    assert owner.post(url, json=body, headers={"Idempotency-Key": "chat-1"}).status_code == 403
    bad = owner.post(
        url, json={**body, "status_seconds": 1}, headers={**CSRF, "Idempotency-Key": "chat-0"}
    )
    assert bad.status_code == 422
    saved = owner.post(url, json=body, headers={**CSRF, "Idempotency-Key": "chat-1"})
    assert saved.status_code == 200
    again = owner.post(url, json=body, headers={**CSRF, "Idempotency-Key": "chat-1"})
    assert again.json() == saved.json()
    view = owner.get(url).json()
    assert view["effective"]["status_seconds"] == 7_200
    assert view["sources"]["status_seconds"] == "panel"
    assert view["revision"] == saved.json()["id"]
    with Session(engine) as session:
        assert (
            session.scalar(
                select(CustomerConfiguration.kind).where(
                    CustomerConfiguration.id == saved.json()["id"]
                )
            )
            == "chat_retention"
        )
        assert session.scalar(
            select(AdminAuditLog.id).where(AdminAuditLog.target_id == saved.json()["id"])
        )
    reader, _ = make_admin(engine, [(P.NOTIFICATION_SETTINGS_READ, "global")])
    client = as_admin(phase2_browser, reader)
    assert client.get(url).status_code == 200
    denied = client.post(url, json=body, headers={**CSRF, "Idempotency-Key": "chat-2"})
    assert denied.status_code == 403
