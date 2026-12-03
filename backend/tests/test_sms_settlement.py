# ruff: noqa: F811
import hashlib
import hmac
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from uuid import uuid4

import jdatetime
import pytest
from paid_fixtures import availability
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_payments import RECEIPT, attempt, data, setup, submit  # noqa: F401

from flexvpn import payments, sms_gateway
from flexvpn.models import (
    AcceptedPayment,
    AmountReservation,
    BankParser,
    JournalEntry,
    OrderSettlement,
    OutboxEvent,
    PaymentAttempt,
    PaymentReceiptConsumption,
    PaymentReview,
    ServiceOrder,
    SmsDevice,
    SmsEvent,
    SmsProcessing,
    WalletHold,
)
from flexvpn.payment_matching import evaluate, maintenance, process_event, reevaluate_attempt
from flexvpn.payment_review import DecisionInput, decide_review, read_review
from flexvpn.sms_config import (
    SmsPolicyInput,
    configure_parser,
    configure_sender,
    map_destination,
    publish_sms_policy,
    save_device,
    store_signing_key,
)
from flexvpn.sms_gateway import GatewayRejected, ingest, verify

KEY = b"synthetic-signing-key-for-tests-00000000"
ACCOUNT = "0000123456789"


@pytest.fixture
def sms_setup(engine, setup, phase2_owner):
    key_file = store_signing_key(setup.files, SecretStr(KEY.decode()))
    with Session(engine) as session, session.begin():
        device = save_device(
            session,
            phase2_owner.principal,
            external_id="synthetic-device",
            label="Test phone",
            signing_key_file_id=key_file,
        )
        configure_parser(session, phase2_owner.principal, setup.bank, parser_key="mellat")
        configure_parser(
            session, phase2_owner.principal, setup.bank, parser_key="mellat", mode="AUTO"
        )
        for sender in ("+9815560001", "Bank Mellat"):
            configure_sender(
                session, phase2_owner.principal, sender=sender, bank_id=setup.bank, is_test=False
            )
        configure_sender(
            session,
            phase2_owner.principal,
            sender="+989000000000",
            bank_id=setup.bank,
            is_test=True,
        )
        map_destination(
            session,
            phase2_owner.principal,
            destination_id=setup.destination,
            device_id=device,
            sim_number=1,
            account=SecretStr(ACCOUNT),
        )
    deliver(engine, setup, device, event="system:ping")
    return device


def raw_event(
    *, event="sms:received", body=None, sender="+9815560001", event_id=None, message_id=None
):
    payload = {
        "messageId": message_id or str(uuid4()),
        "sender": sender,
        "phoneNumber": sender,
        "recipient": None,
        "simNumber": 1,
        "message": body or "unsupported",
        "receivedAt": datetime.now(UTC).isoformat(),
    }
    if event == "system:ping":
        payload = {"health": {"status": "pass", "checks": {}}}
    elif event == "app:started":
        payload = {"simCards": []}
    return json.dumps(
        {
            "id": event_id or str(uuid4()),
            "webhookId": "test-webhook",
            "deviceId": "synthetic-device",
            "event": event,
            "payload": payload,
        },
        ensure_ascii=False,
    ).encode()


def deliver(engine, setup, device, *, raw=None, process=True, **kwargs):
    raw = raw or raw_event(**kwargs)
    stamp = str(int(datetime.now(UTC).timestamp()))
    signature = hmac.new(KEY, raw + stamp.encode(), hashlib.sha256).hexdigest()
    identity = ingest(
        engine, setup.files, device, raw, timestamp=stamp, signature=signature, https=True
    )
    if process:
        process_event(engine, setup.files, identity)
    return identity


def body(amount, *, at=None, account=ACCOUNT):
    # Use real Tehran local time, independently of host timezone.
    from zoneinfo import ZoneInfo

    local = jdatetime.datetime.fromgregorian(
        datetime=(at or datetime.now(UTC)).astimezone(ZoneInfo("Asia/Tehran"))
    )
    return (
        f"حساب{account}\nواریز{amount:,}\nمانده9,999,999,999\n"
        f"{local.year % 100:02}/{local.month:02}/{local.day:02}-{local.hour:02}:{local.minute:02}"
    )


def new_attempt(engine, data, monkeypatch, back=65):
    original = payments._now
    with monkeypatch.context() as patch:
        patch.setattr(payments, "_now", lambda session: original(session) - timedelta(seconds=back))
        with Session(engine) as session, session.begin():
            return attempt(session, data)


def count(session, model):
    return session.scalar(select(func.count()).select_from(model))


@pytest.mark.parametrize("receipt_first", [True, False])
def test_auto_settlement_and_duplicate_delivery(
    engine, setup, data, sms_setup, monkeypatch, receipt_first
):
    order, view = new_attempt(engine, data, monkeypatch)
    if receipt_first:
        submit(engine, setup, data, view)
    raw = raw_event(body=body(view.expected_amount_rial))
    event = deliver(engine, setup, sms_setup, raw=raw)
    if not receipt_first:
        with Session(engine) as session:
            assert count(session, AcceptedPayment) == 0
        submit(engine, setup, data, view)
        with Session(engine) as session, session.begin():
            reevaluate_attempt(session, session.scalar(select(PaymentAttempt.id)))
    assert deliver(engine, setup, sms_setup, raw=raw) == event
    with Session(engine) as session:
        assert count(session, AcceptedPayment) == count(session, OrderSettlement) == 1
        assert session.get(ServiceOrder, order.id).status == "paid"
        assert session.scalar(select(PaymentAttempt.status)) == "accepted"
        # Paid amounts stay exclusive until their own deadline.
        assert session.scalar(select(AmountReservation.status)) == "held"
        assert session.scalar(select(SmsProcessing.outcome)) == "SETTLED"
        assert count(session, PaymentReceiptConsumption) == 1
        assert (
            session.scalar(
                select(func.count())
                .select_from(OutboxEvent)
                .where(OutboxEvent.event_type == "order.fulfillment_requested")
            )
            == 1
        )


@pytest.mark.parametrize(
    "timestamp,signature", [(None, None), ("bad", "0" * 64), ("1", "0" * 64), ("1700000000", "bad")]
)
def test_hmac_rejects_bad_auth(timestamp, signature):
    with pytest.raises(GatewayRejected):
        verify(b"{}", timestamp, signature, KEY, datetime.now(UTC), 300)


def test_raw_bytes_timestamp_and_replay():
    current = datetime.now(UTC)
    stamp = str(int(current.timestamp()))
    raw = b'{ "a": 1 }'
    sig = hmac.new(KEY, raw + stamp.encode(), hashlib.sha256).hexdigest()
    assert verify(raw, stamp, sig, KEY, current, 300)
    for changed, stamp2, now2 in [
        (b'{"a":1}', stamp, current),
        (raw, str(int(stamp) + 1), current),
        (raw, stamp, current + timedelta(seconds=301)),
    ]:
        with pytest.raises(GatewayRejected):
            verify(changed, stamp2, sig, KEY, now2, 300)


@pytest.mark.parametrize(
    "mode",
    [
        "SHADOW",
        "OFF",
        "TEST",
        "MANUAL",
        # "OFFLINE" left this list with the owner decision of 2026-10-21 (#40): an authenticated
        # credit settles whatever the phone telemetry; see test_sms_eligibility.py.
        "UNKNOWN",
        "WRONG_ACCOUNT",
        "UNDER",
        "OVER",
        "LATE_BANK",
    ],
)
def test_uncertain_or_shadow_never_settles(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch, mode
):
    order, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view)
    with Session(engine) as session, session.begin():
        if mode in ("SHADOW", "OFF"):
            configure_parser(
                session, phase2_owner.principal, setup.bank, parser_key="mellat", mode=mode
            )
        elif mode == "MANUAL":
            publish_sms_policy(
                session, phase2_owner.principal, SmsPolicyInput(verification_mode="MANUAL")
            )
    amount = view.expected_amount_rial + ({"UNDER": -10, "OVER": 10}.get(mode, 0))
    message = body(
        amount,
        at=datetime.now(UTC) - timedelta(hours=2) if mode == "LATE_BANK" else None,
        account="0000999999999" if mode == "WRONG_ACCOUNT" else ACCOUNT,
    )
    event = deliver(
        engine,
        setup,
        sms_setup,
        body="رمز 123456" if mode == "UNKNOWN" else message,
        sender="+989000000000" if mode == "TEST" else "+9815560001",
    )
    with Session(engine) as session:
        assert count(session, AcceptedPayment) == count(session, OrderSettlement) == 0
        assert session.get(ServiceOrder, order.id).status == "reserved"
        assert session.scalar(select(AmountReservation.status)) == "held"
        if mode in ("TEST", "SHADOW"):
            assert session.get(SmsProcessing, event).outcome == "WOULD_MATCH"
        if mode in ("UNDER", "OVER"):
            # Owner decision 2026-10-21 (#41): another amount is never this invoice's candidate.
            result = session.get(SmsProcessing, event)
            assert result.outcome == "UNMATCHED" and result.candidate_ids == []


def test_manual_accept_no_sms_and_wallet_credit(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    order, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view)
    with Session(engine) as session, session.begin():
        aid = session.scalar(select(PaymentAttempt.id))
        reevaluate_attempt(session, aid)
        review = session.scalar(select(PaymentReview))
        decision = DecisionInput(
            action="ACCEPT",
            note="Verified bank independently",
            actual_amount_rial=view.expected_amount_rial,
        )
        rid = decide_review(session, phase2_owner.principal, review.id, decision, key="accept")
    with Session(engine) as session, session.begin():
        assert decide_review(session, phase2_owner.principal, rid, decision, key="accept") == rid
        assert read_review(session, phase2_owner.principal, rid).decision == "ACCEPT"
        assert session.get(ServiceOrder, order.id).status == "paid"
        assert session.scalar(select(AcceptedPayment.provenance)) == "MANUAL"


def test_wrong_amount_credit_is_reconciled_to_cash_once_never_review_evidence(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    """A customer who sent 1 toman too little: the credit stays unmatched and unlinked; the admin
    credits it, after checking the bank, to that customer's CASH wallet exactly once (#41)."""
    from flexvpn.models import SmsCreditReconciliation, SmsEvidenceConsumption
    from flexvpn.sms_reconciliation import ReconciliationInput, reconcile_credit
    from flexvpn.wallet import read_wallets

    order, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view)
    short = view.expected_amount_rial - 10
    event = deliver(engine, setup, sms_setup, body=body(short))
    with Session(engine) as session, session.begin():
        reevaluate_attempt(session, session.scalar(select(PaymentAttempt.id)))
        rid = session.scalar(select(PaymentReview.id))
        view_review = read_review(session, phase2_owner.principal, rid)
        assert view_review.sms == []
        assert [c["event_id"] for c in view_review.other_credits] == [str(event)]
        assert not view_review.other_credits[0]["selectable"]
        with pytest.raises(ValueError, match="evidence_unavailable"):
            decide_review(
                session,
                phase2_owner.principal,
                rid,
                DecisionInput(
                    action="CASH_CREDIT",
                    note="Bank checked",
                    actual_amount_toman=short // 10,
                    sms_event_id=event,
                ),
                key="cash",
            )
    data_in = ReconciliationInput(
        user_id=data.actor.user_id,
        amount_rial=short,
        bank_verified=True,
        reason="Deposit found on the bank statement",
    )
    with Session(engine) as session, session.begin():
        with pytest.raises(ValueError, match="amount_mismatch"):
            reconcile_credit(
                session,
                phase2_owner.principal,
                event,
                data_in.model_copy(update={"amount_rial": short + 10}),
                key="wrong",
            )
    for _ in range(2):  # an idempotent retry of the same request changes nothing
        with Session(engine) as session, session.begin():
            reconcile_credit(session, phase2_owner.principal, event, data_in, key="rec")
    with Session(engine) as session, session.begin():
        with pytest.raises(ValueError, match="evidence_consumed"):
            reconcile_credit(session, phase2_owner.principal, event, data_in, key="again")
    with Session(engine) as session, session.begin():
        balances = {w.source: w.posted_balance_rial for w in read_wallets(session, data.actor)}
        assert balances == {"cash": short, "promotional": 0}
        assert session.get(ServiceOrder, order.id).status == "reserved"
        assert count(session, AcceptedPayment) == 0
        assert count(session, SmsCreditReconciliation) == 1
        assert session.get(SmsEvidenceConsumption, event).reconciliation_id is not None
        assert session.get(SmsProcessing, event).outcome == "RECONCILED"


@pytest.mark.parametrize(
    "field,value",
    [
        ("actual_amount_toman", 0),
        ("actual_amount_toman", 1.2),
        ("actual_amount_toman", True),
        ("actual_amount_toman", str(5)),
        ("actual_amount_toman", 2**63),
    ],
)
def test_cash_credit_input_strict(field, value):
    with pytest.raises(ValueError):
        DecisionInput(action="CASH_CREDIT", note="verified", **{field: value})


def test_wallet_funding_provenance_and_wallet_only(engine, setup, data, phase2_owner, monkeypatch):
    from test_orders_wallet import credit, make_order

    from flexvpn import orders
    from flexvpn.payment_settlement import settle_wallet_order
    from flexvpn.wallet import read_wallets

    with Session(engine) as session, session.begin():
        credit(session, data, cash=300001, promotional=200000)
        order = make_order(session, data)
        orders.reserve_funding(
            session,
            data.actor,
            order.id,
            key="fund",
            mode="combined",
            verification=availability(session, order.id),
        )
        settle_wallet_order(
            session,
            data.actor,
            order.id,
            key="settle",
            verification=availability(session, order.id),
        )
    with Session(engine) as session, session.begin():
        settle_wallet_order(
            session,
            data.actor,
            order.id,
            key="settle",
            verification=availability(session, order.id),
        )
        assert count(session, AcceptedPayment) == 0
        assert count(session, OrderSettlement) == 1
        holds = list(session.scalars(select(WalletHold)))
        assert {h.source: h.amount_rial for h in holds} == {"cash": 300001, "promotional": 200000}
        assert all(h.status == "consumed" for h in holds)
        assert all(w.posted_balance_rial == 0 for w in read_wallets(session, data.actor))
        assert session.get(ServiceOrder, order.id).status == "paid"


def test_partial_wallet_and_uplift_balanced(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    from test_orders_wallet import credit, make_order

    from flexvpn import orders
    from flexvpn.models import JournalLine, LedgerAccount, PaymentAllocation

    with Session(engine) as session, session.begin():
        credit(session, data, cash=100000, promotional=100000)
        order = make_order(session, data)
        orders.reserve_funding(
            session,
            data.actor,
            order.id,
            key="fund",
            mode="combined",
            verification=availability(session, order.id),
        )
        view = payments.create_attempt(
            session,
            data.actor,
            order.id,
            key="attempt",
            verification=availability(session, order.id),
        )
    submit(engine, setup, data, view)
    with Session(engine) as session, session.begin():
        reevaluate_attempt(session, session.scalar(select(PaymentAttempt.id)))
        review = session.scalar(select(PaymentReview))
        decide_review(
            session,
            phase2_owner.principal,
            review.id,
            DecisionInput(
                action="ACCEPT",
                note="Bank independently checked",
                actual_amount_rial=view.expected_amount_rial,
            ),
            key="accept",
        )
    with Session(engine) as session:
        settlement = session.get(OrderSettlement, order.id)
        lines = list(
            session.scalars(
                select(JournalLine).where(JournalLine.entry_id == settlement.journal_entry_id)
            )
        )
        assert (
            sum(line.amount_rials for line in lines if line.side == "debit")
            == sum(line.amount_rials for line in lines if line.side == "credit")
            == 500051
        )
        allocation = session.scalar(select(PaymentAllocation))
        assert allocation.bank_base_rial == 300001 and allocation.uplift_rial == 50
        assert {h.status for h in session.scalars(select(WalletHold))} == {"consumed"}
        accounts = {
            line.account_id: session.get(LedgerAccount, line.account_id).code for line in lines
        }
        assert (
            sum(
                line.amount_rials
                for line in lines
                if accounts[line.account_id] == "payments.matching_uplift"
            )
            == 50
        )


def second_admin(session):
    from flexvpn.admin_sessions import VerifiedAdminPrincipal, create_admin_session
    from flexvpn.identity import link_telegram_identity
    from flexvpn.models import Admin, AdminRole, Role, RolePermission

    user = link_telegram_identity(session, telegram_id=333).user_id
    admin = Admin(user_id=user)
    role = Role(name="financial-reviewer")
    session.add_all([admin, role])
    session.flush()
    session.add(AdminRole(admin_id=admin.id, role_id=role.id))
    session.add_all(
        RolePermission(role_id=role.id, permission_key=permission)
        for permission in [
            "payment_review.read",
            "payment_review.accept",
            "payment_review.reject",
            "payment_review.cash_credit",
        ]
    )
    session.flush()
    return create_admin_session(
        session, verified_principal=VerifiedAdminPrincipal(admin.id), lifetime_seconds=3600
    ).principal


@pytest.mark.parametrize("race", ["admins", "matcher_admin", "cash_admins"])
def test_concurrent_financial_decisions(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch, race
):
    order, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view)
    event = deliver(engine, setup, sms_setup, body=body(view.expected_amount_rial), process=False)
    with Session(engine) as session, session.begin():
        reevaluate_attempt(session, session.scalar(select(PaymentAttempt.id)))
        rid = session.scalar(select(PaymentReview.id))
        other = second_admin(session)
    barrier = Barrier(2)

    def run(index):
        barrier.wait(timeout=5)
        if index == 0 and race == "matcher_admin":
            process_event(engine, setup.files, event)
        else:
            actor = phase2_owner.principal if index == 0 else other
            decision = (
                DecisionInput(action="CASH_CREDIT", note="Bank checked", actual_amount_toman=50000)
                if race == "cash_admins"
                else DecisionInput(
                    action="ACCEPT",
                    note="Bank checked",
                    actual_amount_rial=view.expected_amount_rial,
                )
            )
            try:
                with Session(engine) as session, session.begin():
                    decide_review(session, actor, rid, decision, key=f"decision-{index}")
            except ValueError as error:
                # The loser is told the review was already decided; nothing changed.
                assert str(error) == "already_decided"
                return "conflict"
            return "ok"
        return "matcher"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(run, range(2)))
    if race != "matcher_admin":
        assert sorted(outcomes) == ["conflict", "ok"]
    with Session(engine) as session:
        assert count(session, AcceptedPayment) == 1
        assert count(session, OrderSettlement) == (0 if race == "cash_admins" else 1)
        assert session.get(PaymentReview, rid).decision in {"ACCEPT", "AUTO_ACCEPT", "CASH_CREDIT"}


def test_injected_outbox_failure_rolls_back_entire_settlement(
    engine, setup, data, sms_setup, monkeypatch
):
    import flexvpn.payment_settlement as settlement

    order, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view)
    event = deliver(engine, setup, sms_setup, body=body(view.expected_amount_rial), process=False)

    def fail(*args, **kwargs):
        raise RuntimeError("injected outbox failure")

    with monkeypatch.context() as patch:
        patch.setattr(settlement, "enqueue", fail)
        with pytest.raises(RuntimeError, match="injected"):
            process_event(engine, setup.files, event)
    with Session(engine) as session:
        assert (
            count(session, AcceptedPayment)
            == count(session, OrderSettlement)
            == count(session, JournalEntry)
            == 0
        )
        assert session.get(ServiceOrder, order.id).status == "reserved"
        assert session.scalar(select(AmountReservation.status)) == "held"
        assert session.get(SmsEvent, event) is not None
    process_event(engine, setup.files, event)
    with Session(engine) as session:
        assert count(session, AcceptedPayment) == 1


def test_health_outage_episode_and_recovery(engine, setup, data, sms_setup, monkeypatch):
    from flexvpn.models import SmsConnectivityIncident

    def events(session, event_type):
        return session.scalar(
            select(func.count())
            .select_from(OutboxEvent)
            .where(OutboxEvent.event_type == event_type)
        )

    order, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view)
    with Session(engine) as session, session.begin():
        device = session.get(SmsDevice, sms_setup)
        device.last_heartbeat_at = device.last_authenticated_at = datetime.now(UTC) - timedelta(
            seconds=90
        )
        maintenance(session)
        maintenance(session)
        assert device.health == "STALE"  # SUSPECT (#44): shown in the panel, never announced
        assert count(session, SmsConnectivityIncident) == 0
        device.last_heartbeat_at = device.last_authenticated_at = datetime.now(UTC) - timedelta(
            hours=1
        )
        maintenance(session)
        maintenance(session)
        assert device.health == "OFFLINE"
        # Owner decision 2026-10-21 (#40): connectivity never becomes a payment review reason.
        assert "DEVICE_OFFLINE" not in (session.scalar(select(PaymentReview.reasons)) or [])
        assert events(session, "sms.connectivity_notice") == 1
        assert events(session, "sms.device_unhealthy") == 0
    deliver(engine, setup, sms_setup, event="system:ping")
    deliver(engine, setup, sms_setup, event="app:started")
    with Session(engine) as session:
        assert session.get(SmsDevice, sms_setup).health == "ONLINE"
        assert session.get(SmsDevice, sms_setup).last_app_start_at is not None
        incident = session.scalar(select(SmsConnectivityIncident))
        assert (incident.state, incident.revision, incident.closed_at) == ("RESUMED", 2, None)
        assert events(session, "sms.connectivity_notice") == 2  # the same incident, edited
        assert events(session, "sms.device_recovered") == 0
        # Pings and app starts are evidence of contact only: no processing job (condition 4).
        assert events(session, "sms.process") == 0


def test_parser_drift_latches_until_explicit_admin_recovery(engine, setup, sms_setup, phase2_owner):
    with Session(engine) as session, session.begin():
        publish_sms_policy(
            session,
            phase2_owner.principal,
            SmsPolicyInput(drift_min_samples=2, drift_unknown_percent=50),
        )
    for _ in range(3):
        deliver(engine, setup, sms_setup, body="unknown changed bank format")
    deliver(engine, setup, sms_setup, body=body(500000))
    with Session(engine) as session, session.begin():
        assert session.get(BankParser, setup.bank).suspended
        assert count(session, SmsEvent) == 5
        assert (
            session.scalar(
                select(func.count())
                .select_from(OutboxEvent)
                .where(OutboxEvent.event_type == "sms.parser_suspended")
            )
            == 1
        )
        with pytest.raises(ValueError, match="recovery"):
            configure_parser(
                session, phase2_owner.principal, setup.bank, parser_key="mellat", mode="AUTO"
            )
        configure_parser(
            session,
            phase2_owner.principal,
            setup.bank,
            parser_key="mellat",
            mode="AUTO",
            recover=True,
        )
        assert not session.get(BankParser, setup.bank).suspended


def test_debit_purchase_password_and_balance_sms_are_not_parser_drift(
    engine, setup, sms_setup, phase2_owner
):
    with Session(engine) as session, session.begin():
        publish_sms_policy(
            session,
            phase2_owner.principal,
            SmsPolicyInput(drift_min_samples=2, drift_unknown_percent=50),
        )
    for text in (
        "برداشت 1,200,000\nمانده 9,000,000",
        "خرید 450,000 ریال\nمانده 9,000,000",
        "رمز پویا: 123456",
        "موجودی حساب: 9,000,000 ریال",
    ):
        deliver(engine, setup, sms_setup, body=text)
    with Session(engine) as session:
        assert not session.get(BankParser, setup.bank).suspended
        assert count(session, AcceptedPayment) == 0


@pytest.mark.parametrize("in_grace", [True, False])
def test_timely_receipt_delivery_grace(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch, in_grace
):
    from test_payments import configure

    # Grace runs from the deadline to the SMS reaching the gateway. The transfer minute lies
    # wholly inside [created_at, deadline), so only the late SMS arrival is in question.
    configure(engine, phase2_owner, window_seconds=130, sms_grace_seconds=900 if in_grace else 0)
    order, view = new_attempt(engine, data, monkeypatch, back=125)
    submit(engine, setup, data, view)
    time.sleep(max(0.0, (view.deadline - datetime.now(UTC)).total_seconds()) + 0.2)
    at = view.created_at + timedelta(seconds=61)
    deliver(engine, setup, sms_setup, body=body(view.expected_amount_rial, at=at))
    with Session(engine) as session:
        assert count(session, AcceptedPayment) == int(in_grace)
        if not in_grace:
            assert "SMS_LATE" in session.scalar(select(SmsProcessing.reasons))


def test_late_window_new_purchase_and_old_sms_cannot_settle(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    from test_payments import expired

    _, old = expired(engine, data, phase2_owner)
    with Session(engine) as session, session.begin():
        claim = payments.create_late_claim(session, data.actor, old.public_token, key="late")
        assert (
            payments.create_late_claim(session, data.actor, old.public_token, key="other").id
            == claim.id
        )
        fresh_id = payments.prepare_new_purchase(session, data.actor, old.public_token, key="new")
        fresh = payments.new_purchase(
            session,
            data.actor,
            old.public_token,
            key="new",
            verification=availability(session, fresh_id),
        )
        assert fresh.expected_amount_rial != old.expected_amount_rial
        assert fresh.public_token != old.public_token
        assert payments.new_purchase(session, data.actor, old.public_token, key="new") == fresh
    submit(engine, setup, data, old, kind="late")
    submit(
        engine, setup, data, old, kind="late", key="more", content=RECEIPT + b" additional evidence"
    )
    deliver(engine, setup, sms_setup, body=body(old.expected_amount_rial))
    with Session(engine) as session:
        assert count(session, AcceptedPayment) == 0
        assert (
            session.scalar(
                select(PaymentAttempt.status).where(PaymentAttempt.public_token == old.public_token)
            )
            == "expired"
        )
        assert count(session, PaymentAttempt) == 2
    current = datetime.now(UTC)
    with monkeypatch.context() as patch:
        patch.setattr(payments, "_now", lambda session: current + timedelta(hours=2))
        with Session(engine) as session, session.begin():
            assert not payments.read_checkout(
                session, data.actor, old.public_token, setup.files
            ).late_payment_applicable
            with pytest.raises(ValueError, match="ended"):
                payments.create_late_claim(session, data.actor, old.public_token, key="too-late")


@pytest.mark.parametrize(
    # An open invoice of another amount makes a credit neither related nor exempt from the
    # unrelated-credit bounds (owner decision 2026-10-21, #41). Since spec §4.5/§4.6 (#48) a
    # deposit without a matching order never notifies, whatever the bounds say.
    "amount,related,expected",
    [(20, False, 0), (1500, False, 0), (500041, True, 0)],
)
def test_unmatched_credit_notification_filter(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch, amount, related, expected
):
    with Session(engine) as session, session.begin():
        publish_sms_policy(
            session,
            phase2_owner.principal,
            SmsPolicyInput(),
        )
    if related:
        _, view = new_attempt(engine, data, monkeypatch)
        submit(engine, setup, data, view)
    raw = raw_event(body=body(amount))
    deliver(engine, setup, sms_setup, raw=raw)
    deliver(engine, setup, sms_setup, raw=raw)
    with Session(engine) as session:
        assert count(session, AcceptedPayment) == 0
        assert (
            session.scalar(
                select(func.count())
                .select_from(OutboxEvent)
                .where(OutboxEvent.event_type == "payment.unresolved_credit")
            )
            == expected
        )
        assert count(session, SmsProcessing) == 1


def test_gateway_dedup_and_disabled_auth(engine, setup, sms_setup, phase2_owner):
    raw = raw_event(body=body(1000))
    first = deliver(engine, setup, sms_setup, raw=raw, process=False)
    envelope = json.loads(raw)
    envelope["id"] = str(uuid4())
    # Same reliable message, different webhook delivery, returns original evidence.
    assert (
        deliver(engine, setup, sms_setup, raw=json.dumps(envelope).encode(), process=False) == first
    )
    envelope["payload"]["messageId"] = str(uuid4())
    assert (
        deliver(engine, setup, sms_setup, raw=json.dumps(envelope).encode(), process=False) == first
    )
    envelope["id"] = json.loads(raw)["id"]
    envelope["payload"]["message"] = "changed authenticated content"
    with pytest.raises(GatewayRejected, match="Conflicting"):
        deliver(engine, setup, sms_setup, raw=json.dumps(envelope).encode())
    with Session(engine) as session, session.begin():
        device = session.get(SmsDevice, sms_setup)
        save_device(
            session,
            phase2_owner.principal,
            device_id=device.id,
            external_id=device.external_id,
            label=device.label,
            signing_key_file_id=device.signing_key_file_id,
            enabled=False,
        )
    with pytest.raises(GatewayRejected, match="Unauthorized"):
        deliver(engine, setup, sms_setup, body=body(1000))
    with Session(engine) as session:
        assert count(session, SmsEvent) == 2  # heartbeat + one retained SMS


@pytest.mark.parametrize(
    "problem",
    [
        "invalid_hmac",
        "missing_hmac",
        "http",
        "device_mismatch",
        "malformed_json",
        "naive_timestamp",
    ],
)
def test_gateway_rejects_before_durable_evidence(engine, setup, sms_setup, problem):
    raw = raw_event(body=body(1000))
    if problem == "malformed_json":
        raw = b"{no-json"
    elif problem in {"device_mismatch", "naive_timestamp"}:
        value = json.loads(raw)
        if problem == "device_mismatch":
            value["deviceId"] = "wrong-device"
        else:
            value["payload"]["receivedAt"] = "2026-10-01T12:00:00"
        raw = json.dumps(value).encode()
    stamp = str(int(datetime.now(UTC).timestamp()))
    signature = hmac.new(KEY, raw + stamp.encode(), hashlib.sha256).hexdigest()
    if problem == "invalid_hmac":
        signature = "0" * 64
    if problem == "missing_hmac":
        signature = None
    with pytest.raises(GatewayRejected):
        ingest(
            engine,
            setup.files,
            sms_setup,
            raw,
            timestamp=stamp,
            signature=signature,
            https=problem != "http",
        )
    with Session(engine) as session:
        assert count(session, SmsEvent) == 1
        assert count(session, AcceptedPayment) == 0


def test_authenticated_unknown_sender_retained_only(engine, setup, data, sms_setup, monkeypatch):
    _, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view)
    event = deliver(
        engine, setup, sms_setup, body=body(view.expected_amount_rial), sender="not-bank"
    )
    with Session(engine) as session:
        assert session.get(SmsProcessing, event).outcome == "RETAINED"
        assert count(session, AcceptedPayment) == 0


def test_late_sms_claims_existing_manual_payment_without_second_effect(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    from flexvpn.models import SmsEvidenceConsumption

    _, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view)
    with Session(engine) as session, session.begin():
        reevaluate_attempt(session, session.scalar(select(PaymentAttempt.id)))
        rid = session.scalar(select(PaymentReview.id))
        decide_review(
            session,
            phase2_owner.principal,
            rid,
            DecisionInput(
                action="ACCEPT",
                note="Independent bank check",
                actual_amount_rial=view.expected_amount_rial,
            ),
            key="manual",
        )
    event = deliver(engine, setup, sms_setup, body=body(view.expected_amount_rial))
    with Session(engine) as session:
        claim = session.get(SmsEvidenceConsumption, event)
        assert claim and count(session, AcceptedPayment) == 1
        assert session.get(SmsProcessing, event).outcome == "ATTACHED_TO_PAYMENT"


def test_review_authorization(engine, setup, data, phase2_owner, monkeypatch):
    from flexvpn.access import PermissionDenied
    from flexvpn.models import AdminRole

    _, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view)
    with Session(engine) as session, session.begin():
        reevaluate_attempt(session, session.scalar(select(PaymentAttempt.id)))
        rid = session.scalar(select(PaymentReview.id))
        with pytest.raises(TypeError):
            read_review(session, data.actor, rid)
        admin = second_admin(session)
        session.query(AdminRole).filter(AdminRole.admin_id == admin.admin_id).delete()
        with pytest.raises(PermissionDenied):
            read_review(session, admin, rid)
        with pytest.raises(PermissionDenied):
            decide_review(
                session,
                admin,
                rid,
                DecisionInput(action="CASH_CREDIT", note="not authorized", actual_amount_toman=100),
                key="denied",
            )


def test_database_rejects_paid_without_settlement_and_evidence_mutation(
    engine, setup, data, sms_setup, monkeypatch
):
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError

    order, view = new_attempt(engine, data, monkeypatch)
    event = deliver(engine, setup, sms_setup, body=body(view.expected_amount_rial))
    with pytest.raises(DBAPIError), engine.begin() as connection:
        connection.execute(
            text("UPDATE service_orders SET status='paid' WHERE id=:id"), {"id": order.id}
        )
    for sql in [
        "UPDATE sms_events SET is_test=true WHERE id=:id",
        "DELETE FROM sms_events WHERE id=:id",
    ]:
        with pytest.raises(DBAPIError), engine.begin() as connection:
            connection.execute(text(sql), {"id": event})
    with Session(engine) as session:
        assert session.get(ServiceOrder, order.id).status == "reserved"


def test_private_sms_and_receipts_cannot_be_deleted(engine, setup, data, sms_setup, monkeypatch):
    from sqlalchemy.exc import DBAPIError

    _, view = new_attempt(engine, data, monkeypatch)
    receipt = submit(engine, setup, data, view)
    event = deliver(engine, setup, sms_setup, body=body(view.expected_amount_rial))
    from flexvpn.models import PaymentReceipt

    with Session(engine) as session:
        files = [
            session.get(PaymentReceipt, receipt.id).file_id,
            session.get(SmsEvent, event).raw_file_id,
        ]
    for file_id in files:
        with pytest.raises(DBAPIError):
            setup.files.delete(file_id)
        assert setup.files.exists(file_id)


def test_payment_outbox_dispatch_and_fulfillment_retained(
    engine, setup, data, sms_setup, monkeypatch
):
    from sqlalchemy.engine import make_url

    from flexvpn import worker
    from flexvpn.settings import Settings

    _, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view)
    event = deliver(engine, setup, sms_setup, body=body(view.expected_amount_rial), process=False)
    monkeypatch.setattr(
        worker,
        "settings",
        Settings(
            database_url=SecretStr(engine.url.render_as_string(hide_password=False)),
            private_storage_root=setup.files.storage.root,
        ),
    )
    assert make_url(worker.settings.database_url.get_secret_value()) == engine.url
    worker.payment_operations.run()
    worker.payment_operations.run()
    with Session(engine) as session:
        assert count(session, AcceptedPayment) == 1
        assert session.get(SmsProcessing, event).outcome == "SETTLED"
        assert (
            session.scalar(
                select(OutboxEvent.status).where(
                    OutboxEvent.event_type == "order.fulfillment_requested"
                )
            )
            == "pending"
        )
        assert not list(
            session.scalars(
                select(OutboxEvent).where(
                    OutboxEvent.event_type.in_(["sms.process", "payment.reevaluate"]),
                    OutboxEvent.status != "completed",
                )
            )
        )


def test_tejarat_pipeline_and_mapping_ambiguity(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    from flexvpn.payment_config import TransferDetails, create_destination, store_transfer_details

    _, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view)
    details = store_transfer_details(
        setup.files,
        TransferDetails(
            recipient_name="Synthetic Other Card", number=SecretStr("0000000000000026")
        ),
    )
    with Session(engine) as session, session.begin():
        other = create_destination(
            session,
            phase2_owner.principal,
            bank_id=setup.bank,
            kind="card",
            details_file_id=details,
            files=setup.files,
        )
        map_destination(
            session,
            phase2_owner.principal,
            destination_id=other,
            device_id=sms_setup,
            sim_number=1,
            account=SecretStr(ACCOUNT),
        )
        configure_parser(session, phase2_owner.principal, setup.bank, parser_key="tejarat")
        configure_parser(
            session, phase2_owner.principal, setup.bank, parser_key="tejarat", mode="AUTO"
        )
        configure_sender(
            session, phase2_owner.principal, sender="TejaratBank", bank_id=setup.bank, is_test=False
        )
    from zoneinfo import ZoneInfo

    local = jdatetime.datetime.fromgregorian(
        datetime=datetime.now(UTC).astimezone(ZoneInfo("Asia/Tehran"))
    )
    message = (
        f"*بانک تجارت*\nحساب: {ACCOUNT}\nواریز: {view.expected_amount_rial:,} ریال\n"
        f"از طريق: شتاب\nمانده: 999,999,999 ریال\n{local.year}/{local.month:02}/{local.day:02}\n"
        f"{local.hour:02}:{local.minute:02}"
    )
    event = deliver(engine, setup, sms_setup, body=message, sender="TejaratBank")
    with Session(engine) as session:
        result = session.get(SmsProcessing, event)
        assert result.category == "CREDIT" and result.amount_rial == view.expected_amount_rial
        assert "DESTINATION_AMBIGUOUS" in result.reasons
        assert count(session, AcceptedPayment) == 0


def test_protected_http_health_shadow_and_receipt(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    from fastapi.testclient import TestClient

    from flexvpn.admin_auth import ADMIN_COOKIE
    from flexvpn.api import create_app

    monkeypatch.setenv("FLEXVPN_PRIVATE_STORAGE_ROOT", str(setup.files.storage.root))
    _, view = new_attempt(engine, data, monkeypatch)
    receipt = submit(engine, setup, data, view)
    event = deliver(
        engine, setup, sms_setup, body=body(view.expected_amount_rial), sender="+989000000000"
    )
    with Session(engine) as session, session.begin():
        reevaluate_attempt(session, session.scalar(select(PaymentAttempt.id)))
        rid = session.scalar(select(PaymentReview.id))
    with TestClient(create_app(), base_url="https://api.example.test") as client:
        assert client.get(f"/admin/payments/sms/{event}").status_code == 401
        assert client.get(f"/admin/payments/sms/{event}/raw").status_code == 401
        client.cookies.set(ADMIN_COOKIE, phase2_owner.credential.get_secret_value())
        health = client.get("/admin/payments/devices").json()[0]
        assert (
            health["health"] == "ONLINE" and health["destinations"][0]["effective_mode"] == "AUTO"
        )
        assert "signing_key_file_id" not in health
        preview = client.get(f"/admin/payments/sms/{event}").json()
        assert preview["outcome"] == "WOULD_MATCH" and preview["is_test"]
        raw_response = client.get(f"/admin/payments/sms/{event}/raw")
        assert raw_response.json()["payload"]["sender"] == "+989000000000"
        assert raw_response.headers["cache-control"] == "no-store"
        response = client.get(f"/admin/payments/reviews/{rid}/receipts/{receipt.id}")
        assert response.status_code == 200 and response.content.startswith(b"\x89PNG")
        assert client.get(f"/admin/payments/reviews/{rid}/receipts/{uuid4()}").status_code == 404
        assert client.post(f"/admin/payments/reviews/{rid}/decision", json={}).status_code == 403
        raw = raw_event(body=body(10000))
        stamp = str(int(datetime.now(UTC).timestamp()))
        sig = hmac.new(KEY, raw + stamp.encode(), hashlib.sha256).hexdigest()
        assert (
            client.post(
                f"/webhooks/sms/{sms_setup}",
                content=raw,
                headers={"X-Timestamp": stamp, "X-Signature": sig},
            ).status_code
            == 202
        )
        assert client.post(f"/webhooks/sms/{sms_setup}", content=raw).status_code == 401


def test_new_bank_purchase_keeps_available_wallet_funds(engine, setup, data, phase2_owner):
    from test_orders_wallet import credit
    from test_payments import expired

    from flexvpn.models import OrderFunding
    from flexvpn.wallet import read_wallets

    _, old = expired(engine, data, phase2_owner)
    with Session(engine) as session, session.begin():
        credit(session, data, cash=900000, promotional=900000)
        fresh_id = payments.prepare_new_purchase(
            session, data.actor, old.public_token, key="fresh-bank"
        )
        fresh = payments.new_purchase(
            session,
            data.actor,
            old.public_token,
            key="fresh-bank",
            verification=availability(session, fresh_id),
        )
        row = session.scalar(
            select(PaymentAttempt).where(PaymentAttempt.public_token == fresh.public_token)
        )
        funding = session.get(OrderFunding, row.order_id)
        assert funding.bank_base_remainder_rial == funding.service_amount_rial
        assert fresh.expected_amount_rial != old.expected_amount_rial
        assert not list(session.scalars(select(WalletHold)))
        assert {w.posted_balance_rial for w in read_wallets(session, data.actor)} == {900000}


@pytest.mark.parametrize("engaged", [False, True])
def test_reused_amount_settles_for_the_new_holder_even_after_an_engaged_one(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch, engaged
):
    from test_payments import configure, expired

    _, old = expired(engine, data, phase2_owner, max_uplift_toman=1)
    if engaged:
        with Session(engine) as session, session.begin():
            payments.create_late_claim(session, data.actor, old.public_token, key="late")
    configure(engine, phase2_owner, window_seconds=900, max_uplift_toman=1)
    _, fresh = new_attempt(engine, data, monkeypatch, back=0)
    assert fresh.expected_amount_rial == old.expected_amount_rial
    submit(engine, setup, data, fresh)
    # Bank minute strictly after the new quote and the old window; as in reality, its SMS
    # reaches the server after that minute begins (an earlier arrival bounds the transfer).
    at = fresh.created_at + timedelta(seconds=61)
    with monkeypatch.context() as patch:
        patch.setattr(sms_gateway, "now", lambda session: at + timedelta(seconds=5))
        event = deliver(engine, setup, sms_setup, body=body(fresh.expected_amount_rial, at=at))
    with Session(engine) as session:
        # Owner decision 2026-10-21 (#41): after its 15 minutes the amount belongs to the new
        # holder, whose timely receipt and in-window transfer settle it; an earlier holder who
        # engaged no longer blocks this (the owner's precedence rule, not proof of the payer).
        assert count(session, AcceptedPayment) == 1
        assert session.get(SmsProcessing, event).outcome == "SETTLED"
        assert "PRIOR_HOLDER_MAY_HAVE_PAID" not in session.get(SmsProcessing, event).reasons


def test_test_sender_cannot_be_promoted_or_consume_production_evidence(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    from flexvpn.models import SmsEvidenceConsumption

    _, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view)
    event = deliver(
        engine, setup, sms_setup, body=body(view.expected_amount_rial), sender="+989000000000"
    )
    with Session(engine) as session, session.begin():
        with pytest.raises(ValueError, match="namespace"):
            configure_sender(
                session,
                phase2_owner.principal,
                sender="+989000000000",
                bank_id=setup.bank,
                is_test=False,
            )
        assert count(session, SmsEvidenceConsumption) == count(session, JournalEntry) == 0
        assert count(session, PaymentReview) == 0
    process_event(engine, setup.files, event)
    with Session(engine) as session:
        assert count(session, AcceptedPayment) == 0
        assert session.get(SmsProcessing, event).outcome == "WOULD_MATCH"


def test_same_receipt_bytes_cannot_fund_two_payments(
    engine, setup, data, phase2_owner, monkeypatch
):
    from flexvpn.payment_settlement import ReceiptAlreadyUsed

    for index in range(2):
        _, view = new_attempt(engine, data, monkeypatch)
        submit(engine, setup, data, view, key=f"receipt-{index}")
        with Session(engine) as session, session.begin():
            aid = session.scalar(
                select(PaymentAttempt.id).where(PaymentAttempt.public_token == view.public_token)
            )
            reevaluate_attempt(session, aid)
            rid = session.scalar(select(PaymentReview.id).where(PaymentReview.attempt_id == aid))

        def accept(rid=rid, view=view, index=index):
            with Session(engine) as session, session.begin():
                decide_review(
                    session,
                    phase2_owner.principal,
                    rid,
                    DecisionInput(
                        action="ACCEPT",
                        note="Checked independently",
                        actual_amount_rial=view.expected_amount_rial,
                    ),
                    key=f"receipt-reuse-{index}",
                )

        if index:
            with pytest.raises(ReceiptAlreadyUsed):
                accept()
        else:
            accept()
    with Session(engine) as session:
        assert count(session, AcceptedPayment) == count(session, OrderSettlement) == 1
        assert session.get(PaymentReview, rid).decision is None


def test_no_timely_receipt_blocks_auto_for_in_window_bank_time(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    from test_payments import configure

    import flexvpn.payment_matching as matching

    configure(engine, phase2_owner, window_seconds=70)
    _, view = new_attempt(engine, data, monkeypatch)
    # SMS bank time is within the still-open original window, but there is no receipt.
    event = deliver(engine, setup, sms_setup, body=body(view.expected_amount_rial))
    current = datetime.now(UTC) + timedelta(seconds=10)
    with monkeypatch.context() as patch:
        patch.setattr(payments, "_now", lambda session: current)
        patch.setattr(matching, "now", lambda session: current)
        # The service closes at its server deadline; SQL uses database time, so test
        # the no-timely-receipt matching gate before any simulated expiry mutation.
        with Session(engine) as session, session.begin():
            row = session.scalar(select(PaymentAttempt))
            assert current >= row.deadline
            reevaluate_attempt(session, row.id)
            checkout = payments.read_checkout(session, data.actor, view.public_token, setup.files)
            assert not checkout.normal_receipt_allowed and checkout.late_payment_applicable
            assert count(session, AcceptedPayment) == 0
            result = session.get(SmsProcessing, event)
            assert "NO_VALID_RECEIPT" in result.reasons
            assert "BANK_TIME_OUTSIDE_WINDOW" not in result.reasons
        with pytest.raises(payments.NormalWindowExpired):
            submit(engine, setup, data, view)


def test_late_claim_is_manual_even_when_bank_transfer_was_in_original_window(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    import time

    from test_payments import configure

    configure(engine, phase2_owner, window_seconds=126)
    original_now = payments._now
    with monkeypatch.context() as patch:
        patch.setattr(
            payments, "_now", lambda session: original_now(session) - timedelta(seconds=125)
        )
        with Session(engine) as session, session.begin():
            _, view = attempt(session, data)
    event = deliver(
        engine,
        setup,
        sms_setup,
        body=body(view.expected_amount_rial, at=datetime.now(UTC) - timedelta(seconds=5)),
    )
    time.sleep(1.2)
    with Session(engine) as session, session.begin():
        payments.create_late_claim(session, data.actor, view.public_token, key="late-in-time-bank")
    submit(engine, setup, data, view, kind="late")
    with Session(engine) as session, session.begin():
        row = session.scalar(select(PaymentAttempt))
        reevaluate_attempt(session, row.id)
        result = session.get(SmsProcessing, event)
        assert row.created_at <= result.bank_at < row.deadline
        assert {"NO_VALID_RECEIPT", "RECEIPT_LATE", "ATTEMPT_EXPIRED"} <= set(result.reasons)
        assert session.scalar(select(AmountReservation.status)) == "released"
        assert count(session, AcceptedPayment) == 0
        assert session.scalar(select(PaymentReview.decision)) is None


def test_finalized_late_review_closes_claim_uploads(engine, setup, data, phase2_owner):
    from test_payments import expired

    _, view = expired(engine, data, phase2_owner)
    with Session(engine) as session, session.begin():
        payments.create_late_claim(session, data.actor, view.public_token, key="late")
    submit(engine, setup, data, view, kind="late")
    with Session(engine) as session, session.begin():
        reevaluate_attempt(session, session.scalar(select(PaymentAttempt.id)))
        rid = session.scalar(select(PaymentReview.id))
        decide_review(
            session,
            phase2_owner.principal,
            rid,
            DecisionInput(action="REJECT", note="Unrelated evidence"),
            key="reject",
        )
    with Session(engine) as session, session.begin():
        checkout = payments.read_checkout(session, data.actor, view.public_token, setup.files)
        assert not checkout.late_payment_applicable
        with pytest.raises(ValueError, match="finalized"):
            payments.create_late_claim(session, data.actor, view.public_token, key="reopen")
    with pytest.raises(ValueError, match="finalized"):
        submit(engine, setup, data, view, kind="late", key="closed-upload")


def test_unrelated_sms_can_be_removed_but_payment_evidence_and_deposits_cannot(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    """Owner decision 2026-12-02: SMS without any financial or review link can be removed from
    the Admin lists, one or many at a time. A real deposit, evidence of a payment or an SMS
    in a review stays; a removed SMS is still a known duplicate and never becomes evidence."""
    from flexvpn.models import SmsDismissal
    from flexvpn.sms_reconciliation import dismiss_sms

    noise = [deliver(engine, setup, sms_setup, body=text) for text in ("رمز پویا: 1", "پیام")]
    unmatched_deposit = deliver(engine, setup, sms_setup, body=body(7_777_770))
    _, view = new_attempt(engine, data, monkeypatch)
    candidate = deliver(engine, setup, sms_setup, body=body(view.expected_amount_rial))
    with Session(engine) as session, session.begin():
        assert session.get(SmsProcessing, candidate).candidate_ids  # tied to an order
        removed = dismiss_sms(
            session, phase2_owner.principal, [*noise, unmatched_deposit, candidate, uuid4()]
        )
        assert removed == 2
        assert dismiss_sms(session, phase2_owner.principal, noise) == 0  # a replay is harmless
    with Session(engine) as session, session.begin():
        assert {row.event_id for row in session.scalars(select(SmsDismissal))} == set(noise)
        result = session.get(SmsProcessing, noise[0])
        result.outcome = "RETAINED"  # evaluation would set UNMATCHED again
        evaluate(session, session.get(SmsEvent, noise[0]), result)  # removed: never evaluated
        assert result.outcome == "RETAINED"


def test_removing_sms_needs_sms_management(engine, setup, data, sms_setup, phase2_owner):
    from flexvpn.access import PermissionDenied
    from flexvpn.sms_reconciliation import dismiss_sms

    event = deliver(engine, setup, sms_setup, body="رمز پویا: 1")
    with Session(engine) as session, session.begin():
        reviewer = second_admin(session)  # payment reviewer without sms.manage
        with pytest.raises(PermissionDenied):
            dismiss_sms(session, reviewer, [event])
