# ruff: noqa: F811
"""Issue #42: in SMS_ASSISTED mode new checkouts go to cards with a complete SMS route first,
in the admin's priority order; a card without a route is a last resort that the customer is told
needs manual review, and its receipt is reviewed at once. Telemetry never reorders cards."""

from types import SimpleNamespace

from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session
from test_payments import RECEIPT, attempt, configure, data, setup, submit  # noqa: F401
from test_sms_settlement import ACCOUNT, sms_setup  # noqa: F401

from flexvpn import payments
from flexvpn.finance_admin_api import banks
from flexvpn.models import OutboxEvent, PaymentAttempt, PaymentReview, SmsDestinationMapping
from flexvpn.payment_config import (
    TransferDetails,
    create_destination,
    set_destination_state,
    store_transfer_details,
)
from flexvpn.payment_matching import reevaluate_attempt
from flexvpn.sms_config import SmsPolicyInput, map_destination, publish_sms_policy

# Synthetic Luhn-valid placeholders, never real cards.
SECOND, THIRD = "0000000000054320", "0000000000065433"


def card(engine, setup, owner, number, *, priority=0):
    details = store_transfer_details(
        setup.files, TransferDetails(recipient_name="Synthetic Second", number=SecretStr(number))
    )
    with Session(engine) as session, session.begin():
        return create_destination(
            session,
            owner,
            bank_id=setup.bank,
            kind="card",
            details_file_id=details,
            files=setup.files,
            priority=priority,
        )


def route(engine, owner, destination, device, sim, account):
    with Session(engine) as session, session.begin():
        return map_destination(
            session,
            owner,
            destination_id=destination,
            device_id=device,
            sim_number=sim,
            account=SecretStr(account),
        )


def state(engine, owner, destination, *, active=True, eligible=True, priority=0):
    with Session(engine) as session, session.begin():
        set_destination_state(
            session,
            owner,
            destination,
            is_active=active,
            payment_eligible=eligible,
            priority=priority,
        )


def quote(engine, data):
    with Session(engine) as session, session.begin():
        _, view = attempt(session, data)
    with Session(engine) as session:
        row = session.scalar(
            select(PaymentAttempt).where(PaymentAttempt.public_token == view.public_token)
        )
        return view, row.destination_id


def manual(engine, setup, data, view):
    with Session(engine) as session, session.begin():
        return payments.read_checkout(
            session, data.actor, view.public_token, setup.files
        ).manual_verification


def events(engine, event_type):
    with Session(engine) as session:
        return session.scalar(
            select(func.count())
            .select_from(OutboxEvent)
            .where(OutboxEvent.event_type == event_type)
        )


def reviewed(engine, view):
    with Session(engine) as session, session.begin():
        attempt_id = session.scalar(
            select(PaymentAttempt.id).where(PaymentAttempt.public_token == view.public_token)
        )
        reevaluate_attempt(session, attempt_id)
        review = session.scalar(select(PaymentReview).where(PaymentReview.attempt_id == attempt_id))
        return review.reasons if review else None


def test_ready_card_precedes_a_higher_priority_card_and_priority_orders_ready_cards(
    engine, setup, data, sms_setup, phase2_owner
):
    owner = phase2_owner.principal
    plain = card(engine, setup, owner, SECOND, priority=0)
    state(engine, owner, setup.destination, priority=5)
    view, destination = quote(engine, data)
    assert destination == setup.destination
    assert manual(engine, setup, data, view) is False
    # Two ready cards: the admin's priority decides between them.
    third = card(engine, setup, owner, THIRD, priority=1)
    route(engine, owner, third, sms_setup, 2, "0000987654321")
    _, destination = quote(engine, data)
    assert destination == third
    assert plain not in {destination, setup.destination}
    assert events(engine, "payment.no_sms_route") == 0


def test_phone_telemetry_never_moves_a_quote_off_a_ready_card(
    engine, setup, data, sms_setup, phase2_owner
):
    owner = phase2_owner.principal
    card(engine, setup, owner, SECOND, priority=0)
    state(engine, owner, setup.destination, priority=5)
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE sms_devices SET ping_status = 'fail', health = 'OFFLINE', "
                "last_heartbeat_at = now() - interval '3 hours', "
                "last_authenticated_at = now() - interval '3 hours'"
            )
        )
    view, destination = quote(engine, data)
    assert destination == setup.destination
    assert manual(engine, setup, data, view) is False


def test_without_any_route_the_last_resort_card_is_announced_and_reviewed_at_once(
    engine, setup, data, phase2_owner
):
    owner = phase2_owner.principal
    second = card(engine, setup, owner, SECOND, priority=0)
    state(engine, owner, setup.destination, priority=5)
    view, destination = quote(engine, data)
    assert destination == second  # plain priority order: no card has a route
    assert manual(engine, setup, data, view) is True
    quote(engine, data)
    assert events(engine, "payment.no_sms_route") == 1  # at most hourly
    assert reviewed(engine, view) in (None, [])  # nothing to review before a receipt
    submit(engine, setup, data, view)
    assert reviewed(engine, view) == ["NO_SMS_ROUTE"]
    assert events(engine, "payment.review_required") == 1


def test_ready_card_out_of_amounts_falls_back_to_a_manual_card(
    engine, setup, data, sms_setup, phase2_owner
):
    owner = phase2_owner.principal
    # One free exact amount per card and base price.
    configure(engine, phase2_owner, initial_uplift_toman=5, step_toman=5, max_uplift_toman=5)
    second = card(engine, setup, owner, SECOND, priority=0)
    state(engine, owner, setup.destination, priority=5)
    ready_view, first = quote(engine, data)
    fallback_view, then = quote(engine, data)
    assert (first, then) == (setup.destination, second)
    assert manual(engine, setup, data, ready_view) is False
    assert manual(engine, setup, data, fallback_view) is True
    assert events(engine, "payment.no_sms_route") == 1
    # A receipt on the SMS-ready card waits for its SMS: no review notice before the deadline.
    submit(engine, setup, data, ready_view, key="ready", content=RECEIPT + b"\nready")
    assert reviewed(engine, ready_view) == []
    assert events(engine, "payment.review_required") == 0


def test_card_changes_affect_new_quotes_only_and_the_notice_follows_the_route(
    engine, setup, data, sms_setup, phase2_owner
):
    owner = phase2_owner.principal
    second = card(engine, setup, owner, SECOND, priority=0)
    view, destination = quote(engine, data)
    assert destination == setup.destination
    state(engine, owner, setup.destination, eligible=False, priority=0)
    later, moved = quote(engine, data)
    assert moved == second and manual(engine, setup, data, later) is True
    with Session(engine) as session:
        kept = session.scalar(
            select(PaymentAttempt.destination_id).where(
                PaymentAttempt.public_token == view.public_token
            )
        )
    assert kept == setup.destination  # an issued quote never changes card
    assert manual(engine, setup, data, view) is False  # its card still has an SMS route
    with engine.begin() as connection:
        connection.execute(
            text("UPDATE sms_destination_mappings SET enabled = false"),
        )
    assert manual(engine, setup, data, view) is True  # no route now: told so, honestly
    route(engine, owner, second, sms_setup, 1, "0000987654321")
    assert manual(engine, setup, data, later) is False


def test_manual_mode_keeps_priority_order_and_announces_manual_review(
    engine, setup, data, sms_setup, phase2_owner
):
    owner = phase2_owner.principal
    second = card(engine, setup, owner, SECOND, priority=0)
    state(engine, owner, setup.destination, priority=5)
    with Session(engine) as session, session.begin():
        publish_sms_policy(session, owner, SmsPolicyInput(verification_mode="MANUAL"))
    view, destination = quote(engine, data)
    assert destination == second
    assert manual(engine, setup, data, view) is True
    assert events(engine, "payment.no_sms_route") == 0  # the mode itself is the admin's choice


def test_banks_page_shows_sms_readiness_apart_from_card_state(
    engine, setup, data, sms_setup, phase2_owner, tmp_path
):
    owner = phase2_owner.principal
    second = card(engine, setup, owner, SECOND, priority=0)
    third = card(engine, setup, owner, THIRD, priority=0)
    route(engine, owner, third, sms_setup, 1, ACCOUNT)  # same SIM and account as the first card
    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                database_engine=engine,
                settings=SimpleNamespace(private_storage_root=tmp_path / "private"),
            )
        )
    )

    def view():
        with Session(engine) as session, session.begin():
            rows = banks(request, session, owner)
        return {d["id"]: d for bank in rows for d in bank["destinations"]}

    shown = view()
    assert (shown[second]["sms_ready"], shown[second]["sms_reasons"]) == (False, ["NO_MAPPING"])
    for conflicted in (setup.destination, third):
        assert shown[conflicted]["sms_reasons"] == ["MAPPING_CONFLICT"]
    with Session(engine) as session, session.begin():
        mapping = session.scalar(
            select(SmsDestinationMapping).where(SmsDestinationMapping.destination_id == third)
        )
        mapping.enabled = False
    state(engine, owner, setup.destination, active=False, eligible=False)
    shown = view()
    assert shown[setup.destination]["sms_reasons"] == ["CARD_ARCHIVED"]
    assert shown[setup.destination]["sms_mappings"] == 1
    assert "number" not in shown[second] and shown[second]["number_masked"].endswith("4320")
    with Session(engine) as session, session.begin():
        publish_sms_policy(session, owner, SmsPolicyInput(verification_mode="MANUAL"))
    assert view()[second]["sms_reasons"] == ["MANUAL_MODE", "NO_MAPPING"]
