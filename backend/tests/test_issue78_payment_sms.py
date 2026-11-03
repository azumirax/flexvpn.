# ruff: noqa: F811
"""Issue #78 R1–R5 (spec §6.4): delete or archive cards, SMS phones, parsers and mappings.

A row without protected history is deleted; any other is archived with its history intact. An
archived card keeps matching the attempts already issued on it and is never quoted again.
"""

from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_orders_wallet import data  # noqa: F401
from test_payment_route_changes import (
    HEADERS,
    NEW_CARD,
    ORIGIN,
    attempt_of,
    outcome,
    pay,
    quiet,
    refused,
    stage,
)
from test_payments import RECEIPT, attempt, setup, submit  # noqa: F401
from test_sms_settlement import (  # noqa: F401
    ACCOUNT,
    KEY,
    body,
    deliver,
    new_attempt,
    raw_event,
    sms_setup,
)

from flexvpn import payment_config, sms_config
from flexvpn.access import PermissionDenied
from flexvpn.admin_directory import Stale
from flexvpn.models import (
    AdminAuditLog,
    BankDestination,
    BankParser,
    Base,
    SmsDestinationMapping,
    SmsDevice,
    SmsSender,
    StoredFile,
)
from flexvpn.sms_gateway import GatewayRejected

pytestmark = pytest.mark.integration

THIRD_CARD = "0000000000000042"  # synthetic, Luhn-valid


def audited(session, action, target):
    return session.scalar(
        select(AdminAuditLog.id).where(
            AdminAuditLog.action == action, AdminAuditLog.target_id == target
        )
    )


def new_card(session, setup, owner, number=NEW_CARD):
    return payment_config.create_destination(
        session,
        owner,
        bank_id=setup.bank,
        kind="card",
        details_file_id=stage(setup, number),
        files=setup.files,
    )


def remove_card(session, setup, owner, destination, expected):
    return payment_config.remove_destination(
        session,
        owner,
        destination,
        expected_outcome=expected,
        reason="Card closed by the bank",
        files=setup.files,
    )


def new_device(engine, setup, owner, external_id="spare-phone", key=None):
    key_file = sms_config.store_signing_key(setup.files, SecretStr(key or "k" * 40))
    with Session(engine) as s, s.begin():
        return sms_config.save_device(
            s, owner, external_id=external_id, label="Spare phone", signing_key_file_id=key_file
        )


# ----------------------------------------------------------------------------- R1 cards


def test_a_card_without_history_is_deleted_and_its_number_is_free_again(
    engine, setup, sms_setup, phase2_owner
):
    owner = phase2_owner.principal
    with Session(engine) as s, s.begin():
        card = new_card(s, setup, owner)
        sms_config.map_destination(
            s,
            owner,
            destination_id=card,
            device_id=sms_setup,
            sim_number=2,
            account=SecretStr("0000999999999"),
        )
        plan = payment_config.destination_removal_plan(s, card)
        assert plan.outcome == "delete" and plan.counts["mappings"] == 1
        details = s.get(BankDestination, card).details_file_id
        refused("stale", remove_card, s, setup, owner, card, "archive")
    with Session(engine) as s, s.begin():
        assert remove_card(s, setup, owner, card, "delete") == "deleted"
    with Session(engine) as s:
        assert s.get(BankDestination, card) is None
        assert (
            s.scalar(
                select(SmsDestinationMapping.id).where(SmsDestinationMapping.destination_id == card)
            )
            is None
        )
        assert audited(s, "destination.deleted", card)
        # The private details file is deleted after commit (tombstone kept).
        assert s.get(StoredFile, details).status == "deleted"
    with Session(engine) as s, s.begin():
        assert new_card(s, setup, owner) != card


def test_a_card_with_history_is_archived_and_its_open_attempt_still_matches(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    owner = phase2_owner.principal
    _, view = new_attempt(engine, data, monkeypatch)
    with Session(engine) as s, s.begin():
        other = new_card(s, setup, owner, THIRD_CARD)
        plan = payment_config.destination_removal_plan(s, setup.destination)
        assert plan.outcome == "archive" and plan.counts["attempts"] == 1
        assert "open_payments_keep_matching" in plan.effects
        refused("stale", remove_card, s, setup, owner, setup.destination, "delete")
    with Session(engine) as s, s.begin():
        assert remove_card(s, setup, owner, setup.destination, "archive") == "archived"
        card = s.get(BankDestination, setup.destination)
        assert (card.is_active, card.payment_eligible) == (False, False)
        assert card.archived_at is not None
        # Mappings are untouched: the open attempt keeps its SMS route.
        assert s.scalar(select(SmsDestinationMapping.enabled))
        assert audited(s, "destination.archived", setup.destination)
    event = pay(engine, setup, data, sms_setup, view, "archived")
    with Session(engine) as s:
        assert outcome(engine, event).outcome == "SETTLED"
        assert attempt_of(s, view).status == "accepted"
    # New quotes never use the archived card.
    _, fresh = new_attempt(engine, data, monkeypatch)
    with Session(engine) as s:
        assert attempt_of(s, fresh).destination_id == other
    with Session(engine) as s, s.begin():
        refused("already_archived", remove_card, s, setup, owner, setup.destination, "archive")


def test_archived_card_rules_restore_and_re_registration(engine, setup, data, phase2_owner):
    owner = phase2_owner.principal
    with Session(engine) as s, s.begin():
        attempt(s, data)
        remove_card(s, setup, owner, setup.destination, "archive")
    with Session(engine) as s, s.begin():
        # Registering the same number again says "restore it".
        refused("destination_archived", new_card, s, setup, owner, "0000000000000018")
        refused(
            "destination_archived",
            payment_config.set_destination_state,
            s,
            owner,
            setup.destination,
            is_active=True,
            payment_eligible=True,
            expected=(False, False, 0),
        )
        refused(
            "destination_archived",
            payment_config.correct_destination_details,
            s,
            owner,
            setup.destination,
            files=setup.files,
            recipient_name="Other",
            expected_recipient_name="Synthetic Recipient",
            reason="typo",
        )
    # The database itself keeps an archived card inactive and refuses deleting history.
    with pytest.raises(DBAPIError, match="archived receiving address"), engine.begin() as c:
        c.execute(
            text("UPDATE bank_destinations SET is_active = true WHERE id = :id"),
            {"id": setup.destination},
        )
    with pytest.raises(DBAPIError), engine.begin() as c:
        c.execute(text("DELETE FROM bank_destinations WHERE id = :id"), {"id": setup.destination})
    with Session(engine) as s, s.begin():
        payment_config.restore_destination(s, owner, setup.destination, reason="Reopened")
        card = s.get(BankDestination, setup.destination)
        assert card.archived_at is None
        assert (card.is_active, card.payment_eligible) == (False, False)
        assert audited(s, "destination.restored", setup.destination)
        refused(
            "not_archived",
            payment_config.restore_destination,
            s,
            owner,
            setup.destination,
            reason="again",
        )
        payment_config.set_destination_state(
            s, owner, setup.destination, is_active=True, payment_eligible=True
        )


def test_the_database_refuses_deleting_an_active_card(engine, setup):
    with pytest.raises(DBAPIError, match="cannot be deleted"), engine.begin() as c:
        c.execute(text("DELETE FROM bank_destinations WHERE id = :id"), {"id": setup.destination})
    # Every other payment history table still refuses DELETE with the same message.
    with pytest.raises(DBAPIError, match="cannot be deleted"), engine.begin() as c:
        c.execute(text("DELETE FROM payment_policy_versions"))


# --------------------------------------------------------------------------- R5 mappings


def test_mappings_delete_archive_restore_and_never_match_while_archived(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    owner = phase2_owner.principal
    with Session(engine) as s, s.begin():
        spare = sms_config.map_destination(
            s,
            owner,
            destination_id=setup.destination,
            device_id=sms_setup,
            sim_number=3,
            account=SecretStr("0000777777777"),
        )
        assert sms_config.mapping_removal_plan(s, spare).outcome == "delete"
        assert (
            sms_config.remove_mapping(s, owner, spare, expected_outcome="delete", reason="Typo")
            == "deleted"
        )
        assert s.get(SmsDestinationMapping, spare) is None
    _, view = new_attempt(engine, data, monkeypatch)
    pay(engine, setup, data, sms_setup, view, "used")
    with Session(engine) as s, s.begin():
        used = s.scalar(select(SmsDestinationMapping.id))
        plan = sms_config.mapping_removal_plan(s, used)
        assert plan.outcome == "archive" and plan.counts["history"] == 1
        assert sms_config.remove_mapping(
            s, owner, used, expected_outcome="archive", reason="SIM removed"
        ) == ("archived")
        row = s.get(SmsDestinationMapping, used)
        assert row.enabled is False and row.archived_at is not None
        refused(
            "mapping_archived",
            sms_config.set_mapping_state,
            s,
            owner,
            used,
            enabled=True,
            expected_enabled=False,
        )
    # An archived mapping never matches: the next credit has no destination.
    _, late = new_attempt(engine, data, monkeypatch)
    event = pay(engine, setup, data, sms_setup, late, "after-archive")
    assert "DESTINATION_AMBIGUOUS" in outcome(engine, event).reasons
    # Saving the same card, phone, SIM and account again restores the row.
    with Session(engine) as s, s.begin():
        again = sms_config.map_destination(
            s,
            owner,
            destination_id=setup.destination,
            device_id=sms_setup,
            sim_number=1,
            account=SecretStr(ACCOUNT),
        )
        assert again == used
        row = s.get(SmsDestinationMapping, used)
        assert row.enabled and row.archived_at is None
        assert audited(s, "sms.restored", used)


def test_g2_moves_from_an_archived_card_but_never_to_one(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    owner = phase2_owner.principal
    _, view = new_attempt(engine, data, monkeypatch)
    with Session(engine) as s, s.begin():
        target = new_card(s, setup, owner, THIRD_CARD)
        remove_card(s, setup, owner, setup.destination, "archive")
        source = s.scalar(select(SmsDestinationMapping.id))
        refused(
            "destination_archived",
            sms_config.map_destination,
            s,
            owner,
            destination_id=setup.destination,
            device_id=sms_setup,
            sim_number=4,
            account=SecretStr("0000555555555"),
        )
        # Still receiving: the archived card's open attempt keeps its route.
        refused(
            "destination_receiving",
            sms_config.copy_mapping,
            s,
            owner,
            source,
            device_id=sms_setup,
            sim_number=1,
            destination_id=target,
            move=True,
            expected_enabled=True,
            reason="Move to the new card",
        )
    quiet(monkeypatch)
    with Session(engine) as s, s.begin():
        moved = sms_config.copy_mapping(
            s,
            owner,
            source,
            device_id=sms_setup,
            sim_number=1,
            destination_id=target,
            move=True,
            expected_enabled=True,
            reason="Move to the new card",
        )
        assert s.get(SmsDestinationMapping, moved).destination_id == target
        refused(
            "destination_archived",
            sms_config.copy_mapping,
            s,
            owner,
            moved,
            device_id=sms_setup,
            sim_number=1,
            destination_id=setup.destination,
            move=True,
            expected_enabled=True,
            reason="Back",
        )
    assert view.public_token


# ------------------------------------------------------------------------------ R3 phones


def test_a_phone_that_never_connected_is_deleted_with_its_key(engine, setup, phase2_owner):
    owner = phase2_owner.principal
    device = new_device(engine, setup, owner)
    with Session(engine) as s, s.begin():
        sms_config.map_destination(
            s,
            owner,
            destination_id=setup.destination,
            device_id=device,
            sim_number=1,
            account=SecretStr(ACCOUNT),
        )
        key_file = s.get(SmsDevice, device).signing_key_file_id
        plan = sms_config.device_removal_plan(s, device)
        assert plan.outcome == "delete" and "key_deleted" in plan.effects
    with Session(engine) as s, s.begin():
        sms_config.remove_device(
            s, owner, device, expected_outcome="delete", reason="Wrong phone", files=setup.files
        )
    with Session(engine) as s:
        assert s.get(SmsDevice, device) is None
        assert s.get(StoredFile, key_file).status == "deleted"
        assert audited(s, "sms.deleted", device)


def test_a_phone_with_history_is_archived_refused_and_re_enrolled_with_a_new_key(
    engine, setup, sms_setup, phase2_owner
):
    owner = phase2_owner.principal
    with Session(engine) as s, s.begin():
        plan = sms_config.device_removal_plan(s, sms_setup)
        assert plan.outcome == "archive" and plan.counts["events"] >= 1
        assert "mappings_disabled" in plan.effects
        sms_config.remove_device(
            s, owner, sms_setup, expected_outcome="archive", reason="Lost", files=setup.files
        )
    with Session(engine) as s:
        device = s.get(SmsDevice, sms_setup)
        assert (device.enabled, device.health) == (False, "DISABLED")
        assert device.archived_at is not None
        assert not s.scalar(select(SmsDestinationMapping.enabled))
    with pytest.raises(GatewayRejected):
        deliver(engine, setup, sms_setup, event="system:ping")
    with Session(engine) as s, s.begin():
        refused(
            "device_archived",
            sms_config.save_device,
            s,
            owner,
            external_id="synthetic-device",
            label="x",
            signing_key_file_id=s.get(SmsDevice, sms_setup).signing_key_file_id,
            device_id=sms_setup,
        )
        refused(
            "device_archived",
            sms_config.save_device,
            s,
            owner,
            external_id="synthetic-device",
            label="x",
            signing_key_file_id=s.get(SmsDevice, sms_setup).signing_key_file_id,
        )
    same = sms_config.store_signing_key(setup.files, SecretStr(KEY.decode()))
    with Session(engine) as s, s.begin():
        refused(
            "signing_key_reused",
            sms_config.restore_device,
            s,
            owner,
            sms_setup,
            signing_key_file_id=same,
            label=None,
            reason="Found",
            files=setup.files,
        )
    fresh = sms_config.store_signing_key(setup.files, SecretStr("n" * 40))
    with Session(engine) as s, s.begin():
        sms_config.restore_device(
            s,
            owner,
            sms_setup,
            signing_key_file_id=fresh,
            label="Found phone",
            reason="Found",
            files=setup.files,
        )
        device = s.get(SmsDevice, sms_setup)
        assert (device.enabled, device.health, device.label) == (True, "OFFLINE", "Found phone")
        # Mappings stay off until enabled one by one.
        assert not s.scalar(select(SmsDestinationMapping.enabled))
        assert audited(s, "sms.restored", sms_setup)


# ----------------------------------------------------------------------------- R4 parsers


def test_parsers_delete_with_senders_archive_and_restart_in_shadow(
    engine, setup, sms_setup, phase2_owner
):
    owner = phase2_owner.principal
    with Session(engine) as s, s.begin():
        other_bank = payment_config.save_bank(
            s, owner, payment_config.BankInput(key="spare", name="Spare")
        )
        sms_config.configure_parser(s, owner, other_bank, parser_key="tejarat")
        sms_config.configure_sender(
            s, owner, sender="Spare Bank", bank_id=other_bank, is_test=False
        )
        plan = sms_config.parser_removal_plan(s, other_bank)
        assert plan.outcome == "delete" and "senders_deleted" in plan.effects
        sms_config.remove_parser(s, owner, other_bank, expected_outcome="delete", reason="Unused")
        assert s.get(BankParser, other_bank) is None
        assert s.scalar(select(SmsSender.id).where(SmsSender.bank_id == other_bank)) is None
    # The ping is an event without a bank; a bank SMS names the parser.
    deliver(engine, setup, sms_setup, body="unsupported")
    with Session(engine) as s, s.begin():
        plan = sms_config.parser_removal_plan(s, setup.bank)
        assert plan.outcome == "archive" and plan.counts["events"] >= 1
        sms_config.remove_parser(s, owner, setup.bank, expected_outcome="archive", reason="Old")
        parser = s.get(BankParser, setup.bank)
        assert parser.mode == "OFF" and parser.archived_at is not None
        assert s.scalar(select(SmsSender.id).where(SmsSender.bank_id == setup.bank))
        refused(
            "parser_shadow_required",
            sms_config.configure_parser,
            s,
            owner,
            setup.bank,
            parser_key="mellat",
            mode="AUTO",
        )
        sms_config.configure_parser(s, owner, setup.bank, parser_key="mellat", mode="SHADOW")
        parser = s.get(BankParser, setup.bank)
        assert parser.archived_at is None and parser.mode == "SHADOW"
        assert audited(s, "parser.restored", setup.bank)


# ------------------------------------------------------------------- shared guarantees


EXPECTED_REFERENCES = {
    "bank_destinations": {
        ("payment_route_changes", "destination_id"),
        ("payment_route_changes", "replacement_destination_id"),
        ("payment_attempts", "destination_id"),
        ("sms_destination_mappings", "destination_id"),
        ("sms_processing", "destination_id"),
        ("accepted_payments", "destination_id"),
        ("sms_credit_reconciliations", "destination_id"),
    },
    "sms_devices": {
        ("sms_device_pings", "device_id"),
        ("sms_connectivity_incidents", "device_id"),
        ("sms_destination_mappings", "device_id"),
        ("sms_events", "device_id"),
    },
    "bank_parsers": {("sms_senders", "bank_id"), ("sms_events", "bank_id")},
    "sms_destination_mappings": {
        ("payment_route_changes", "source_mapping_id"),
        ("payment_route_changes", "mapping_id"),
    },
}


def test_every_foreign_key_to_a_removable_table_is_in_its_removal_check():
    """A new table referencing one of these fails here until its removal plan counts it."""
    for target, expected in EXPECTED_REFERENCES.items():
        found = {
            (table.name, ",".join(column.name for column in fk.columns))
            for table in Base.metadata.tables.values()
            for fk in table.foreign_key_constraints
            if fk.referred_table.name == target
        }
        assert found == expected, target


def test_removal_needs_permission_and_refuses_stale_outcomes(engine, setup, phase2_owner):
    from test_admin_sessions import issue_test_admin

    limited = issue_test_admin(engine).principal
    with Session(engine) as s, s.begin():
        with pytest.raises(PermissionDenied), s.begin_nested():
            remove_card(s, setup, limited, setup.destination, "delete")
        with pytest.raises(Stale), s.begin_nested():
            remove_card(s, setup, phase2_owner.principal, setup.destination, "archive")
        with pytest.raises(ValueError), s.begin_nested():
            payment_config.remove_destination(
                s,
                phase2_owner.principal,
                setup.destination,
                expected_outcome="delete",
                reason="  ",
                files=setup.files,
            )


def test_removal_api_contract(engine, setup, data, sms_setup, phase2_owner, monkeypatch):
    from fastapi.testclient import TestClient
    from test_admin_core import as_admin, make_admin

    from flexvpn.access import PermissionCode as P
    from flexvpn.api import create_app

    monkeypatch.setenv("FLEXVPN_ADMIN_SESSION_ORIGINS", f'["{ORIGIN}"]')
    monkeypatch.setenv("FLEXVPN_PRIVATE_STORAGE_ROOT", str(setup.files.storage.root))
    with Session(engine) as s, s.begin():
        attempt(s, data)
    with TestClient(create_app(), base_url="https://api.example.test") as client:
        as_admin(client, phase2_owner)
        base = f"/admin/payments/destinations/{setup.destination}"
        plan = client.get(f"{base}/removal").json()
        assert plan["outcome"] == "archive" and plan["counts"]["attempts"] == 1
        body_ = {"expected_outcome": "delete", "reason": "Closed"}
        stale = client.post(
            f"{base}/remove", json=body_, headers={**HEADERS, "Idempotency-Key": "remove-0"}
        )
        assert stale.status_code == 409 and stale.json()["detail"] == "stale"
        body_ = {"expected_outcome": "archive", "reason": "Closed"}
        done = client.post(
            f"{base}/remove", json=body_, headers={**HEADERS, "Idempotency-Key": "remove-1"}
        )
        assert done.status_code == 200 and done.json()["outcome"] == "archived"
        again = client.post(
            f"{base}/remove", json=body_, headers={**HEADERS, "Idempotency-Key": "remove-1"}
        )
        assert again.json() == done.json()
        cards = [
            d["id"] for b in client.get("/admin/payments/banks").json() for d in b["destinations"]
        ]
        assert str(setup.destination) not in cards
        archived = client.get("/admin/payments/banks?include_archived=true").json()
        card = next(
            d for b in archived for d in b["destinations"] if d["id"] == str(setup.destination)
        )
        assert card["archived_at"] is not None
        pickers = client.get("/admin/payments/parsers").json()
        assert str(setup.destination) not in str(pickers)
        assert client.get("/admin/payments/mappings").json() == []
        assert len(client.get("/admin/payments/mappings?include_archived=true").json()) == 1
        restored = client.post(
            f"{base}/restore",
            json={"reason": "Reopened"},
            headers={**HEADERS, "Idempotency-Key": "restore-1"},
        )
        assert restored.status_code == 200
        devices = client.get("/admin/payments/devices").json()
        assert devices[0]["archived_at"] is None
        device_plan = client.get(f"/admin/payments/devices/{sms_setup}/removal").json()
        assert device_plan["outcome"] == "archive"
        missing = client.get(f"/admin/payments/devices/{uuid4()}/removal")
        assert missing.status_code == 404
        sms_only, _ = make_admin(engine, [(P.SMS_READ, "global")])
        as_admin(client, sms_only)
        assert client.get(f"{base}/removal").status_code == 403
        assert client.get(f"/admin/payments/devices/{sms_setup}/removal").status_code == 403
        assert (
            client.post(
                f"/admin/payments/devices/{sms_setup}/remove",
                json=body_,
                headers={**HEADERS, "Idempotency-Key": "remove-2"},
            ).status_code
            == 403
        )
