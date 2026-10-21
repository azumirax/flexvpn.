# ruff: noqa: F811
"""BUG-001: every SMS mapping is listed with masked card digits and toggled by its own ID."""

import hashlib

import pytest
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_orders_wallet import data  # noqa: F401
from test_payments import setup  # noqa: F401
from test_sms_settlement import ACCOUNT, second_admin, sms_setup  # noqa: F401

from flexvpn.access import PermissionDenied
from flexvpn.models import AdminAuditLog, SmsDestinationMapping
from flexvpn.payment_config import TransferDetails, create_destination, store_transfer_details
from flexvpn.sms_config import map_destination, set_mapping_state

ORIGIN = "https://admin.example.test"


def test_mappings_list_masks_cards_and_toggle_by_id_detects_stale(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    from fastapi.testclient import TestClient

    from flexvpn.admin_auth import ADMIN_COOKIE
    from flexvpn.api import create_app

    monkeypatch.setenv("FLEXVPN_ADMIN_SESSION_ORIGINS", f'["{ORIGIN}"]')
    monkeypatch.setenv("FLEXVPN_PRIVATE_STORAGE_ROOT", str(setup.files.storage.root))
    details = store_transfer_details(
        setup.files,
        TransferDetails(recipient_name="Second Recipient", number=SecretStr("0000000000000026")),
    )
    with Session(engine) as session, session.begin():
        second = create_destination(
            session,
            phase2_owner.principal,
            bank_id=setup.bank,
            kind="card",
            details_file_id=details,
            files=setup.files,
        )
        # Same phone, SIM and account mapped to a second card: credits become ambiguous.
        map_destination(
            session,
            phase2_owner.principal,
            destination_id=second,
            device_id=sms_setup,
            sim_number=1,
            account=SecretStr(ACCOUNT),
        )
    headers = {"Origin": ORIGIN, "X-FlexVPN-CSRF": "1"}
    with TestClient(create_app(), base_url="https://api.example.test") as client:
        client.cookies.set(ADMIN_COOKIE, phase2_owner.credential.get_secret_value())
        listing = client.get("/admin/payments/mappings")
        rows = {row["number_masked"]: row for row in listing.json()}
        assert set(rows) == {"•••• 0018", "•••• 0026"}
        assert all(row["enabled"] and row["ambiguous"] for row in rows.values())
        assert {row["effective_mode"] for row in rows.values()} == {"AUTO"}
        # Neither the account digits nor their hash ever reach the browser.
        assert ACCOUNT not in listing.text
        assert hashlib.sha256(ACCOUNT.encode()).hexdigest() not in listing.text
        target = rows["•••• 0026"]["id"]
        path = f"/admin/payments/mappings/{target}/state"
        off = {"enabled": False, "expected_enabled": True}
        assert client.post(path, json=off, headers=headers).status_code == 204
        stale = client.post(path, json=off, headers=headers)
        assert stale.status_code == 409 and stale.json()["detail"] == "stale"
        same = client.post(path, json={"enabled": True, "expected_enabled": True}, headers=headers)
        assert same.status_code == 409 and same.json()["detail"] == "unchanged"
        rows = {row["number_masked"]: row for row in client.get("/admin/payments/mappings").json()}
        assert not rows["•••• 0026"]["enabled"] and rows["•••• 0018"]["enabled"]
        assert rows["•••• 0026"]["effective_mode"] == "OFF"
        assert not any(row["ambiguous"] for row in rows.values())
        on = {"enabled": True, "expected_enabled": False}
        assert client.post(path, json=on, headers=headers).status_code == 204
    with Session(engine) as session:
        # Identity never changed; one audit entry per real change.
        assert session.scalar(select(func.count()).select_from(SmsDestinationMapping)) == 2
        assert session.get(SmsDestinationMapping, target).enabled
        audits = session.scalar(
            select(func.count())
            .select_from(AdminAuditLog)
            .where(AdminAuditLog.target_type == "sms_mapping")
            .where(AdminAuditLog.target_id == target)
        )
        assert audits == 3  # created, disabled, re-enabled


def test_mapping_state_requires_sms_manage(engine, setup, data, sms_setup, phase2_owner):
    with Session(engine) as session, session.begin():
        mapping = session.scalar(select(SmsDestinationMapping.id))
        cashier = second_admin(session)
    with Session(engine) as session, session.begin(), pytest.raises(PermissionDenied):
        set_mapping_state(session, cashier, mapping, enabled=False, expected_enabled=True)
    with Session(engine) as session:
        assert session.get(SmsDestinationMapping, mapping).enabled
