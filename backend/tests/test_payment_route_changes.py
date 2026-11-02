# ruff: noqa: F811
"""G1 and G2 (spec §6.3): correct or replace a receiving card, copy or move an SMS mapping.

Attribution is the point: after a replacement the new card's credits settle its own attempts
without DESTINATION_AMBIGUOUS, a late credit for the old card never settles a new-card attempt,
and nothing moves while the old card can still be paid.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_orders_wallet import data  # noqa: F401
from test_payments import RECEIPT, attempt, setup, submit  # noqa: F401
from test_sms_settlement import (  # noqa: F401
    ACCOUNT,
    body,
    deliver,
    new_attempt,
    raw_event,
    sms_setup,
)

from flexvpn import payment_config, payments, sms_config
from flexvpn.access import PermissionDenied
from flexvpn.admin_directory import ManagementError, Stale
from flexvpn.models import (
    AcceptedPayment,
    AdminAuditLog,
    BankDestination,
    PaymentAttempt,
    PaymentRouteChange,
    SmsDestinationMapping,
    SmsProcessing,
)
from flexvpn.payment_matching import reevaluate_attempt

pytestmark = pytest.mark.integration

NEW_CARD = "0000000000000026"  # synthetic, Luhn-valid
OTHER_CARD = "0000000000000034"
ORIGIN = "https://admin.example.test"
HEADERS = {"Origin": ORIGIN, "X-FlexVPN-CSRF": "1"}
# Past every deadline plus its SMS grace or late window (900 s window, 3600 s late window).
QUIET = 900 + 3600 + 120


def quiet(monkeypatch):
    """Pretend the old card's payment windows have ended (the database refuses to issue an
    attempt that is already past its deadline, so time moves for the precondition instead)."""
    original = payment_config._receiving_now
    monkeypatch.setattr(
        payment_config,
        "_receiving_now",
        lambda session: original(session) + timedelta(seconds=QUIET),
    )


def attempt_of(session, view):
    return session.scalar(
        select(PaymentAttempt).where(PaymentAttempt.public_token == view.public_token)
    )


def stage(setup, number, name="Synthetic Recipient"):
    return payment_config.store_transfer_details(
        setup.files, payment_config.TransferDetails(recipient_name=name, number=SecretStr(number))
    )


def replace(session, setup, owner, destination, number=NEW_CARD, move=True, **values):
    return payment_config.replace_destination(
        session,
        owner,
        destination,
        files=setup.files,
        details_file_id=stage(setup, number),
        bank_id=values.pop("bank_id", None),
        move_mappings=move,
        reason=values.pop("reason", "Card reissued by the bank"),
    )


def refused(code, call, *args, **kwargs):
    with pytest.raises(ManagementError) as error:
        call(*args, **kwargs)
    assert error.value.code == code


def mappings(session):
    return {
        (m.destination_id, m.device_id, m.sim_number): m.enabled
        for m in session.scalars(select(SmsDestinationMapping))
    }


def pay(engine, setup, data, sms_setup, view, tag):
    """The customer's receipt, then the bank SMS: the normal automatic settlement path."""
    submit(engine, setup, data, view, key=f"receipt-{tag}", content=RECEIPT + tag.encode())
    raw = raw_event(body=body(view.expected_amount_rial))
    return deliver(engine, setup, sms_setup, raw=raw)


def outcome(engine, event):
    with Session(engine) as session:
        return session.scalar(select(SmsProcessing).where(SmsProcessing.event_id == event))


def test_replacement_moves_the_route_and_late_old_credits_never_settle_the_new_card(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    owner = phase2_owner.principal
    _, old_view = new_attempt(engine, data, monkeypatch)
    quiet(monkeypatch)
    with Session(engine) as s, s.begin():
        new = replace(s, setup, owner, setup.destination)
        old = s.get(BankDestination, setup.destination)
        assert (old.is_active, old.payment_eligible) == (False, False)
        assert mappings(s) == {
            (setup.destination, sms_setup, 1): False,
            (new, sms_setup, 1): True,
        }
        kinds = sorted(s.scalars(select(PaymentRouteChange.kind)))
        assert kinds == ["destination_replaced", "mapping_moved"]
        assert s.scalar(
            select(AdminAuditLog.id).where(
                AdminAuditLog.action == "destination.replaced",
                AdminAuditLog.target_id == setup.destination,
            )
        )
    # New quotes go to the new card; its credit settles it with no ambiguity.
    _, view = new_attempt(engine, data, monkeypatch)
    with Session(engine) as s:
        assert attempt_of(s, view).destination_id == new
    event = pay(engine, setup, data, sms_setup, view, "new")
    result = outcome(engine, event)
    assert result.destination_id == new and "DESTINATION_AMBIGUOUS" not in result.reasons
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(AcceptedPayment)) == 1
        assert attempt_of(s, view).status == "accepted"
    # A late transfer for the old card's attempt is never attributed to anyone automatically.
    late = deliver(
        engine, setup, sms_setup, raw=raw_event(body=body(old_view.expected_amount_rial))
    )
    assert outcome(engine, late).outcome == "UNMATCHED"
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(AcceptedPayment)) == 1
        assert attempt_of(s, old_view).status != "accepted"


def test_replacement_is_refused_while_the_old_card_can_still_be_paid(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    owner = phase2_owner.principal
    _, view = new_attempt(engine, data, monkeypatch)
    with Session(engine) as s, s.begin():
        refused("destination_receiving", replace, s, setup, owner, setup.destination, move=True)
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(PaymentRouteChange)) == 0
        assert s.get(BankDestination, setup.destination).is_active
    # Without moving the route the card can be retired at once: the open attempt keeps its
    # card and its SMS route; the new card gets its own route later.
    with Session(engine) as s, s.begin():
        new = replace(s, setup, owner, setup.destination, move=False)
        assert mappings(s) == {(setup.destination, sms_setup, 1): True}
    event = pay(engine, setup, data, sms_setup, view, "kept")
    assert outcome(engine, event).destination_id == setup.destination
    with Session(engine) as s:
        assert attempt_of(s, view).status == "accepted"
        assert s.get(BankDestination, new).is_active


def test_replacement_rules_and_database_guards(engine, setup, data, sms_setup, phase2_owner):
    owner = phase2_owner.principal
    with Session(engine) as s, s.begin():
        refused(
            "same_number", replace, s, setup, owner, setup.destination, number="0000000000000018"
        )
        new = replace(s, setup, owner, setup.destination)
        refused("already_replaced", replace, s, setup, owner, setup.destination, number=OTHER_CARD)
        with pytest.raises(ValueError, match="Reason"):
            replace(s, setup, owner, new, number=OTHER_CARD, reason="  ")
    # A replaced card stays retired, even for a direct database write.
    with pytest.raises(DBAPIError, match="stays retired"), Session(engine) as s, s.begin():
        s.execute(
            text("UPDATE bank_destinations SET is_active = true WHERE id = :id"),
            {"id": setup.destination},
        )
    with pytest.raises(DBAPIError, match="recorded correction"), Session(engine) as s, s.begin():
        s.execute(
            text(
                "UPDATE bank_destinations SET details_file_id = "
                "(SELECT details_file_id FROM bank_destinations WHERE id = :new) WHERE id = :old"
            ),
            {"new": new, "old": setup.destination},
        )
    with pytest.raises(DBAPIError, match="recorded replacement"), Session(engine) as s, s.begin():
        s.execute(
            text(
                "UPDATE bank_destinations SET is_active = false, payment_eligible = false, "
                "replaced_at = now() WHERE id = :id"
            ),
            {"id": new},
        )
    with pytest.raises(DBAPIError), Session(engine) as s, s.begin():
        s.execute(text("DELETE FROM payment_route_changes"))
    with Session(engine) as s, s.begin():
        # A number another live card holds is refused cleanly.
        payment_config.create_destination(
            s,
            owner,
            bank_id=setup.bank,
            kind="card",
            details_file_id=stage(setup, OTHER_CARD),
            files=setup.files,
        )
        refused("destination_exists", replace, s, setup, owner, new, number=OTHER_CARD)
    with Session(engine) as s, s.begin():
        # A mistaken replacement is undone with the earlier number: a new live card, while the
        # replaced rows keep their history.
        back = replace(s, setup, owner, new, number="0000000000000018")
        cards = {
            d.id: (d.replaced_at is not None, d.is_active)
            for d in s.scalars(select(BankDestination))
        }
        assert cards[setup.destination] == (True, False) and cards[new] == (True, False)
        assert cards[back] == (False, True)


def test_holder_name_correction_keeps_the_card_and_its_history(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    owner = phase2_owner.principal
    _, view = new_attempt(engine, data, monkeypatch)

    def correct(s, name, expected="Synthetic Recipient"):
        return payment_config.correct_destination_details(
            s,
            owner,
            setup.destination,
            files=setup.files,
            recipient_name=name,
            expected_recipient_name=expected,
            reason="Holder name typo",
        )

    with Session(engine) as s, s.begin():
        before = s.get(BankDestination, setup.destination)
        fingerprint, old_file = before.transfer_fingerprint, before.details_file_id
        with pytest.raises(Stale):
            correct(s, "Corrected Recipient", expected="Someone Else")
        refused("unchanged", correct, s, "Synthetic Recipient")
        change = s.get(PaymentRouteChange, correct(s, "Corrected Recipient"))
        after = s.get(BankDestination, setup.destination)
        assert after.transfer_fingerprint == fingerprint and after.details_file_id != old_file
        assert (change.previous_details_file_id, change.details_file_id) == (
            old_file,
            after.details_file_id,
        )
        new_file = change.details_file_id
    old = payment_config.read_transfer_details(setup.files, old_file)
    new = payment_config.read_transfer_details(setup.files, new_file)
    assert old.recipient_name == "Synthetic Recipient"
    assert new.recipient_name == "Corrected Recipient"
    assert new.number.get_secret_value() == old.number.get_secret_value()
    # The open attempt keeps its card and route: its credit still settles it automatically.
    event = pay(engine, setup, data, sms_setup, view, "kept")
    assert outcome(engine, event).destination_id == setup.destination
    with Session(engine) as s:
        assert attempt_of(s, view).status == "accepted"


def test_mapping_copy_and_move_rules(engine, setup, data, sms_setup, phase2_owner, monkeypatch):
    owner = phase2_owner.principal
    key_file = sms_config.store_signing_key(
        setup.files, SecretStr("second-synthetic-signing-key-0123456789abcdef")
    )
    with Session(engine) as s, s.begin():
        phone = sms_config.save_device(
            s, owner, external_id="second-device", label="New phone", signing_key_file_id=key_file
        )
        other = payment_config.create_destination(
            s,
            owner,
            bank_id=setup.bank,
            kind="card",
            details_file_id=stage(setup, OTHER_CARD),
            files=setup.files,
        )
        source = s.scalar(select(SmsDestinationMapping.id))

    def copy(s, **values):
        params = {
            "device_id": phone,
            "sim_number": 1,
            "destination_id": setup.destination,
            "move": False,
            "expected_enabled": True,
            "reason": "Phone replaced",
        } | values
        return sms_config.copy_mapping(s, owner, source, **params)

    _, view = new_attempt(engine, data, monkeypatch)
    with Session(engine) as s, s.begin():
        refused("unchanged", copy, s, device_id=sms_setup)
        with pytest.raises(Stale):
            copy(s, expected_enabled=False)
        # Another card is reachable only by a move, and not while the card can be paid.
        refused("move_required", copy, s, destination_id=other)
        refused("destination_receiving", copy, s, destination_id=other, move=True)
        # Same card on a second phone: both routes lead to one card, never ambiguous.
        copied = copy(s)
        refused("unchanged", copy, s)
        assert mappings(s) == {
            (setup.destination, sms_setup, 1): True,
            (setup.destination, phone, 1): True,
        }
        assert (
            s.get(SmsDestinationMapping, copied).account_hash
            == s.get(SmsDestinationMapping, source).account_hash
        )
    event = deliver(engine, setup, sms_setup, raw=raw_event(body=body(view.expected_amount_rial)))
    assert "DESTINATION_AMBIGUOUS" not in outcome(engine, event).reasons
    # Moving to the second phone disables the source in the same transaction.
    with Session(engine) as s, s.begin():
        s.execute(
            text("UPDATE sms_destination_mappings SET enabled = false WHERE id = :id"),
            {"id": copied},
        )
        moved = copy(s, move=True)
        assert moved == copied
        assert mappings(s) == {
            (setup.destination, sms_setup, 1): False,
            (setup.destination, phone, 1): True,
        }
        kinds = sorted(s.scalars(select(PaymentRouteChange.kind)))
        assert kinds == ["mapping_copied", "mapping_moved"]


def test_mapping_move_to_another_card_after_quiet_and_conflicts(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    owner = phase2_owner.principal
    new_attempt(engine, data, monkeypatch)
    quiet(monkeypatch)
    with Session(engine) as s, s.begin():
        other = payment_config.create_destination(
            s,
            owner,
            bank_id=setup.bank,
            kind="card",
            details_file_id=stage(setup, OTHER_CARD),
            files=setup.files,
        )
        third = payment_config.create_destination(
            s,
            owner,
            bank_id=setup.bank,
            kind="card",
            details_file_id=stage(setup, NEW_CARD),
            files=setup.files,
        )
        source = s.scalar(select(SmsDestinationMapping.id))
        # An enabled route of the same phone, SIM and account to a third card is a conflict.
        sms_config.map_destination(
            s,
            owner,
            destination_id=third,
            device_id=sms_setup,
            sim_number=1,
            account=SecretStr(ACCOUNT),
        )
        params = {
            "device_id": sms_setup,
            "sim_number": 1,
            "destination_id": other,
            "move": True,
            "expected_enabled": True,
            "reason": "Account now pays into the other card",
        }
        with s.begin_nested():
            refused("mapping_conflict", sms_config.copy_mapping, s, owner, source, **params)
        conflict = s.scalar(
            select(SmsDestinationMapping).where(SmsDestinationMapping.destination_id == third)
        )
        conflict.enabled = False
        s.flush()
        moved = sms_config.copy_mapping(s, owner, source, **params)
        assert s.get(SmsDestinationMapping, moved).destination_id == other
        assert not s.get(SmsDestinationMapping, source).enabled


def test_concurrent_replacements_and_quotes_never_leave_attempts_on_a_retired_card(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    owner = phase2_owner.principal
    quiet(monkeypatch)
    barrier = Barrier(2)

    def run(number):
        barrier.wait()
        try:
            with Session(engine) as s, s.begin():
                replace(s, setup, owner, setup.destination, number=number)
            return "replaced"
        except ManagementError as error:
            return error.code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(run, [NEW_CARD, OTHER_CARD])) == ["already_replaced", "replaced"]

    with Session(engine) as s, s.begin():
        current = s.scalar(
            select(PaymentRouteChange.replacement_destination_id).where(
                PaymentRouteChange.kind == "destination_replaced"
            )
        )

    def race(quote):
        barrier.wait()
        try:
            with Session(engine) as s, s.begin():
                if quote:
                    attempt(s, data)
                else:
                    replace(s, setup, owner, current, number="0000000000000042")
            return True
        except (ManagementError, payments.PaymentUnavailable):
            return False

    with ThreadPoolExecutor(2) as pool:
        list(pool.map(race, [True, False]))
    with Session(engine) as s:
        for row in s.scalars(select(PaymentAttempt)):
            card = s.get(BankDestination, row.destination_id)
            retired = s.scalar(
                select(PaymentRouteChange.created_at).where(
                    PaymentRouteChange.kind == "destination_replaced",
                    PaymentRouteChange.destination_id == card.id,
                )
            )
            # An attempt on a retired card was always issued before its retirement.
            assert retired is None or row.created_at < retired


def test_route_change_api_contract(engine, setup, data, sms_setup, phase2_owner, monkeypatch):
    from fastapi.testclient import TestClient
    from test_admin_core import as_admin, make_admin

    from flexvpn.access import PermissionCode as P
    from flexvpn.api import create_app

    monkeypatch.setenv("FLEXVPN_ADMIN_SESSION_ORIGINS", f'["{ORIGIN}"]')
    monkeypatch.setenv("FLEXVPN_PRIVATE_STORAGE_ROOT", str(setup.files.storage.root))
    with TestClient(create_app(), base_url="https://api.example.test") as client:
        as_admin(client, phase2_owner)
        base = f"/admin/payments/destinations/{setup.destination}"
        fix = {
            "recipient_name": "Corrected Recipient",
            "expected_recipient_name": "Synthetic Recipient",
            "reason": "Holder name typo",
        }
        assert (
            client.post(
                f"{base}/details", json=fix, headers={"Idempotency-Key": "fix-key-1"}
            ).status_code
            == 403
        )
        first = client.post(
            f"{base}/details", json=fix, headers={**HEADERS, "Idempotency-Key": "fix-key-1"}
        )
        assert first.status_code == 200
        again = client.post(
            f"{base}/details", json=fix, headers={**HEADERS, "Idempotency-Key": "fix-key-1"}
        )
        assert again.json() == first.json()
        banks = client.get("/admin/payments/banks").json()
        card = next(
            d for b in banks for d in b["destinations"] if d["id"] == str(setup.destination)
        )
        assert card["recipient_name"] == "Corrected Recipient"
        bad = {"number": "1234", "move_mappings": True, "reason": "New card"}
        refused_card = client.post(
            f"{base}/replace", json=bad, headers={**HEADERS, "Idempotency-Key": "replace-0"}
        )
        assert refused_card.status_code == 409 and refused_card.json()["detail"] == "card_format"
        body_ = {"number": NEW_CARD, "move_mappings": True, "reason": "Card reissued"}
        done = client.post(
            f"{base}/replace", json=body_, headers={**HEADERS, "Idempotency-Key": "replace-1"}
        )
        assert done.status_code == 200, done.text
        assert NEW_CARD not in done.text
        banks = client.get("/admin/payments/banks").json()
        cards = {d["id"]: d for b in banks for d in b["destinations"]}
        assert cards[str(setup.destination)]["replaced_by"] == done.json()["id"]
        assert cards[done.json()["id"]]["replaces"] == str(setup.destination)
        assert cards[done.json()["id"]]["recipient_name"] == "Corrected Recipient"
        assert NEW_CARD not in str(banks)
        # Moving SMS routes also needs sms.manage.
        payments_only, _ = make_admin(engine, [(P.PAYMENTS_MANAGE, "global")])
        as_admin(client, payments_only)
        target = f"/admin/payments/destinations/{done.json()['id']}/replace"
        moved = {"number": OTHER_CARD, "move_mappings": True, "reason": "Again"}
        assert (
            client.post(
                target, json=moved, headers={**HEADERS, "Idempotency-Key": "replace-2"}
            ).status_code
            == 403
        )
        mapping = str(uuid4())
        copy = {
            "device_id": str(sms_setup),
            "sim_number": 2,
            "destination_id": done.json()["id"],
            "move": False,
            "expected_enabled": True,
            "reason": "Second SIM",
        }
        assert (
            client.post(
                f"/admin/payments/mappings/{mapping}/copy",
                json=copy,
                headers={**HEADERS, "Idempotency-Key": "copy-key-1"},
            ).status_code
            == 403
        )


def test_route_changes_need_their_permissions(engine, setup, sms_setup, phase2_owner):
    from test_admin_sessions import issue_test_admin

    limited = issue_test_admin(engine).principal
    with Session(engine) as s, s.begin():
        with pytest.raises(PermissionDenied), s.begin_nested():
            replace(s, setup, limited, setup.destination, move=False)
        source = s.scalar(select(SmsDestinationMapping.id))
        with pytest.raises(PermissionDenied), s.begin_nested():
            sms_config.copy_mapping(
                s,
                limited,
                source,
                device_id=sms_setup,
                sim_number=2,
                destination_id=setup.destination,
                move=False,
                expected_enabled=True,
                reason="x",
            )


class Lowest:
    """Deterministic quotes: the lowest free uplift, so two cards quote the same amount."""

    def choice(self, values):
        return min(values)


def test_historical_sms_keeps_its_card_after_a_route_move(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    """Spec §6.3 (G1/G2): re-evaluation never re-attributes an SMS through the current mapping.

    The credit reached card X while the account was mapped to X. After the route moves to Y,
    a receipt for X's attempt re-evaluates that SMS: it must stay X's evidence and settle X's
    attempt, never Y's attempt of the same amount.
    """
    owner = phase2_owner.principal
    monkeypatch.setattr(payments, "QUOTE_RANDOM", Lowest())
    with Session(engine) as s, s.begin():
        y = payment_config.create_destination(
            s,
            owner,
            bank_id=setup.bank,
            kind="card",
            details_file_id=stage(setup, OTHER_CARD),
            files=setup.files,
        )
        payment_config.set_destination_state(
            s,
            owner,
            setup.destination,
            is_active=True,
            payment_eligible=False,
            expected=(True, True, 0),
        )
    _, on_y = new_attempt(engine, data, monkeypatch)
    with Session(engine) as s, s.begin():
        payment_config.set_destination_state(
            s,
            owner,
            setup.destination,
            is_active=True,
            payment_eligible=True,
            expected=(True, False, 0),
        )
    _, on_x = new_attempt(engine, data, monkeypatch)
    with Session(engine) as s:
        assert attempt_of(s, on_y).destination_id == y
        assert attempt_of(s, on_x).destination_id == setup.destination
    assert on_x.expected_amount_rial == on_y.expected_amount_rial
    submit(engine, setup, data, on_y, key="receipt-y", content=RECEIPT + b"y")
    event = deliver(engine, setup, sms_setup, raw=raw_event(body=body(on_x.expected_amount_rial)))
    assert outcome(engine, event).destination_id == setup.destination
    quiet(monkeypatch)
    move = {
        "device_id": sms_setup,
        "sim_number": 1,
        "destination_id": y,
        "move": True,
        "expected_enabled": True,
        "reason": "Account now pays into card Y",
    }
    with Session(engine) as s, s.begin():
        source = s.scalar(select(SmsDestinationMapping.id))
        # The credit made X's attempt a review candidate: the undecided review keeps X receiving.
        refused("destination_receiving", sms_config.copy_mapping, s, owner, source, **move)
    # Defence in depth: even if a route moved anyway, re-evaluation keeps the SMS on X.
    monkeypatch.setattr(payment_config, "receiving_open", lambda session, destination: False)
    with Session(engine) as s, s.begin():
        sms_config.copy_mapping(s, owner, source, **move)
    submit(engine, setup, data, on_x, key="receipt-x", content=RECEIPT + b"x")
    with Session(engine) as s, s.begin():
        reevaluate_attempt(s, attempt_of(s, on_x).id)
    result = outcome(engine, event)
    assert result.destination_id == setup.destination
    with Session(engine) as s:
        assert attempt_of(s, on_x).status == "accepted"
        assert attempt_of(s, on_y).status != "accepted"


def test_an_undecided_review_keeps_the_card_receiving(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    """A late receipt waiting for its decision still blocks moving the card's SMS route."""
    from test_payments import expired

    owner = phase2_owner.principal
    _, old = expired(engine, data, phase2_owner)
    with Session(engine) as s, s.begin():
        payments.create_late_claim(s, data.actor, old.public_token, key="late-claim")
    submit(engine, setup, data, old, key="late-receipt", kind="late")
    with Session(engine) as s, s.begin():
        reevaluate_attempt(s, attempt_of(s, old).id)
        assert attempt_of(s, old).status == "expired"
    quiet(monkeypatch)
    with Session(engine) as s, s.begin():
        assert payment_config.receiving_open(s, setup.destination)
        refused("destination_receiving", replace, s, setup, owner, setup.destination, move=True)


def test_concurrent_mapping_moves_have_one_winner(engine, setup, data, sms_setup, phase2_owner):
    """G2: two admins moving the same mapping at once: one move, one stale refusal."""
    owner = phase2_owner.principal
    key_file = sms_config.store_signing_key(
        setup.files, SecretStr("concurrent-synthetic-signing-key-0123456789")
    )
    with Session(engine) as s, s.begin():
        phones = [
            sms_config.save_device(
                s, owner, external_id=f"phone-{n}", label=f"Phone {n}", signing_key_file_id=key_file
            )
            for n in (1, 2)
        ]
        source = s.scalar(select(SmsDestinationMapping.id))
    barrier = Barrier(2)

    def run(phone):
        barrier.wait()
        try:
            with Session(engine) as s, s.begin():
                sms_config.copy_mapping(
                    s,
                    owner,
                    source,
                    device_id=phone,
                    sim_number=1,
                    destination_id=setup.destination,
                    move=True,
                    expected_enabled=True,
                    reason="Phone replaced",
                )
            return "moved"
        except Stale:
            return "stale"

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(run, phones)) == ["moved", "stale"]
    with Session(engine) as s:
        enabled = [m for m in s.scalars(select(SmsDestinationMapping)) if m.enabled]
        # Exactly one route stays enabled for the account: never two, never none.
        assert len(enabled) == 1 and enabled[0].device_id in phones
        assert s.scalar(select(func.count()).select_from(PaymentRouteChange)) == 1
