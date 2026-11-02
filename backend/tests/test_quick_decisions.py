# ruff: noqa: F811
"""Stage 3A: one-tap payment decisions in both payment modes (owner decision 2026-11-01, OD-1).

«تأیید واریزی», «رد واریزی» and «رد واریزی با دلیل» are a thin layer over
`payment_review.decide_review`: the same RBAC, pipeline and row locks, single-winner check,
idempotency, single-use receipts and SMS evidence. Cases a single tap cannot decide safely
(ambiguous or already-spent bank SMS) fail closed. Synthetic data only.
"""

import asyncio
import io
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from paid_fixtures import availability
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_auto_renew_alerts import active  # noqa: F401
from test_deposit_attribution import reconcile
from test_inventory import sale
from test_orders_wallet import data  # noqa: F401
from test_payments import PDF, RECEIPT, configure, setup, submit  # noqa: F401
from test_phase6_wallet import TOPUP, configure_wallet, topup_attempt
from test_sms_settlement import (  # noqa: F401
    body,
    deliver,
    new_attempt,
    second_admin,
    sms_setup,
)
from test_telegram_admin_quick import domain, fsm, tg_admin  # noqa: F401

from flexvpn import payments
from flexvpn.access import PermissionCode as P
from flexvpn.access import PermissionDenied
from flexvpn.models import (
    AcceptedPayment,
    OrderSettlement,
    OutboxEvent,
    PaymentAttempt,
    PaymentPolicyVersion,
    PaymentReceipt,
    PaymentReview,
    ReviewSmsEvidence,
    ServiceOrder,
    SmsDevice,
    SmsEvidenceConsumption,
    SmsProcessing,
    StoredFile,
    WalletTopup,
)
from flexvpn.payment_matching import process_event, reevaluate_attempt
from flexvpn.payment_reasons import DECISION_ERRORS, QUICK_DECISION_ERRORS
from flexvpn.payment_review import (
    GENERIC_CUSTOMER_REASON,
    QUICK_ACCEPT_NOTE,
    DecisionConflict,
    DecisionInput,
    decide_review,
    quick_decide,
    quick_reason,
)
from flexvpn.sms_config import SmsPolicyInput, publish_sms_policy, save_device
from flexvpn.telegram_bot.callbacks import callback
from flexvpn.telegram_bot.routers import admin_quick as quick

pytestmark = pytest.mark.integration
READ, ACCEPT, REJECT = P.PAYMENT_REVIEW_READ, P.PAYMENT_ACCEPT, P.PAYMENT_REJECT
INTERNAL_WORDS = "از اعلان"


def mode(engine, owner, value):
    with Session(engine) as s, s.begin():
        publish_sms_policy(s, owner.principal, SmsPolicyInput(verification_mode=value))


def reviewed(engine, setup, data, monkeypatch, *, key="receipt", content=RECEIPT):
    """A purchase attempt with a timely receipt and its (re-evaluated) review id."""
    _, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view, key=key, content=content)
    with Session(engine) as s, s.begin():
        attempt = s.scalar(
            select(PaymentAttempt).where(PaymentAttempt.public_token == view.public_token)
        )
        reevaluate_attempt(s, attempt.id)
        return s.scalar(
            select(PaymentReview.id).where(PaymentReview.attempt_id == attempt.id)
        ), view


def decide(engine, actor, rid, action, reason=None):
    with Session(engine) as s, s.begin():
        return quick_decide(s, actor, rid, action, reason=reason)


def code(fn):
    with pytest.raises(ValueError) as error:
        fn()
    return getattr(error.value, "code", str(error.value))


def totals(engine):
    with Session(engine) as s:
        return {
            model.__tablename__: s.scalar(select(func.count()).select_from(model))
            for model in (AcceptedPayment, OrderSettlement, SmsEvidenceConsumption)
        }


# ------------------------------------------------------------------ MANUAL mode


def test_manual_mode_approve_settles_in_one_tap_without_any_phone(
    engine, setup, data, phase2_owner, monkeypatch
):
    # No SMS device, mapping or parser at all: the phone plays no role in MANUAL mode.
    mode(engine, phase2_owner, "MANUAL")
    rid, view = reviewed(engine, setup, data, monkeypatch)
    with Session(engine) as s:
        review = s.get(PaymentReview, rid)
        assert review.decision is None and "MANUAL_MODE" in review.reasons
        # The receipt opened the review notice at once (no wait for an SMS).
        assert s.scalar(
            select(OutboxEvent.id).where(OutboxEvent.deduplication_key == f"review.required.{rid}")
        )
    decide(engine, phase2_owner.principal, rid, "ACCEPT")
    with Session(engine) as s:
        review = s.get(PaymentReview, rid)
        attempt = s.get(PaymentAttempt, review.attempt_id)
        assert review.decision == "ACCEPT" and review.actor_admin_id is not None
        assert (
            review.actual_amount_rial == attempt.expected_amount_rial == view.expected_amount_rial
        )
        assert review.note == QUICK_ACCEPT_NOTE and review.customer_visible_reason() is None
        assert s.get(ServiceOrder, attempt.order_id).status == "paid"
        assert s.scalar(select(func.count()).select_from(OrderSettlement)) == 1
        # The fulfillment intent and the notice disarm ride the existing outbox.
        assert s.scalar(
            select(OutboxEvent.id).where(
                OutboxEvent.deduplication_key == f"review.notice_closed.{rid}"
            )
        )


@pytest.mark.parametrize("action", ["REJECT", "REJECT_WITH_REASON"])
def test_rejections_show_the_customer_only_the_customer_text(
    engine, setup, data, phase2_owner, monkeypatch, action
):
    mode(engine, phase2_owner, "MANUAL")
    rid, view = reviewed(engine, setup, data, monkeypatch)
    typed = "  مبلغ واریزی در حساب دیده نشد.\r\n<b>لطفاً</b> با پشتیبانی تماس بگیرید.‮  "
    decide(engine, phase2_owner.principal, rid, action, typed if action != "REJECT" else None)
    with Session(engine) as s:
        review = s.get(PaymentReview, rid)
        expected = (
            GENERIC_CUSTOMER_REASON
            if action == "REJECT"
            else "مبلغ واریزی در حساب دیده نشد.\n<b>لطفاً</b> با پشتیبانی تماس بگیرید."
        )
        assert review.decision == "REJECT" and review.customer_visible_reason() == expected
        # The internal note is never what the customer sees.
        assert INTERNAL_WORDS in review.note and INTERNAL_WORDS not in expected
        page = payments.read_checkout(s, data.actor, view.public_token, setup.files)
        assert page.status == "rejected" and page.rejection_reason == expected
        assert s.scalar(select(func.count()).select_from(AcceptedPayment)) == 0


def test_reason_text_is_bounded_and_cleaned():
    assert quick_reason(" ‏دلیل\x00 کوتاه⁦ ") == "دلیل کوتاه"
    assert quick_reason("خط اول\n\n\n\nخط دوم") == "خط اول\n\nخط دوم"
    for bad in (None, "", "  ", "ab", "x" * 501, "‮‮"):
        with pytest.raises(DecisionConflict) as error:
            quick_reason(bad)
        assert error.value.code == "reason_invalid"
    assert quick_reason("x" * 500) == "x" * 500


@pytest.mark.parametrize("kind", ["topup", "renewal"])
def test_topups_and_renewals_use_the_same_one_tap_path(
    engine, setup, data, phase2_owner, active, monkeypatch, kind
):
    mode(engine, phase2_owner, "MANUAL")
    if kind == "topup":
        configure_wallet(engine, phase2_owner, **TOPUP)
        _, view = topup_attempt(engine, data.actor, 50_000 * 10)
    else:
        with Session(engine) as s, s.begin():
            oid = sale(s, data, kind="renewal", sub=active, settle=False)
            view = payments.create_attempt(
                s, data.actor, oid, key="renew-bank", verification=availability(s, oid)
            )
    submit(engine, setup, data, view)
    with Session(engine) as s, s.begin():
        attempt = s.scalar(
            select(PaymentAttempt).where(PaymentAttempt.public_token == view.public_token)
        )
        reevaluate_attempt(s, attempt.id)
        rid = s.scalar(select(PaymentReview.id).where(PaymentReview.attempt_id == attempt.id))
    decide(engine, phase2_owner.principal, rid, "ACCEPT")
    with Session(engine) as s:
        attempt = s.scalar(
            select(PaymentAttempt).where(PaymentAttempt.public_token == view.public_token)
        )
        if kind == "topup":
            assert s.get(WalletTopup, attempt.topup_id).status == "credited"
            assert s.scalar(select(AcceptedPayment.amount_rial)) == view.expected_amount_rial
        else:
            order = s.get(ServiceOrder, attempt.order_id)
            assert order.kind == "renewal" and order.status == "paid"
            assert s.get(OrderSettlement, order.id) is not None


# ------------------------------------------------------------------ permissions and replays


def test_each_decision_needs_its_own_permission(
    engine, setup, data, phase2_owner, domain, monkeypatch
):
    mode(engine, phase2_owner, "MANUAL")
    rid, _ = reviewed(engine, setup, data, monkeypatch)
    viewer, *_ = tg_admin(engine, 300_101, [(READ, "global")])
    approver, *_ = tg_admin(engine, 300_102, [(READ, "global"), (ACCEPT, "global")])
    rejecter, *_ = tg_admin(engine, 300_103, [(READ, "global"), (REJECT, "global")])
    for actor, action in (
        (viewer, "ACCEPT"),
        (viewer, "REJECT"),
        (approver, "REJECT"),
        (rejecter, "ACCEPT"),
    ):
        with pytest.raises(PermissionDenied):
            domain.quick_decide(actor, rid, action)
    with pytest.raises(PermissionDenied):
        domain.quick_reason_open(approver, rid)
    assert totals(engine)["accepted_payments"] == 0
    domain.quick_decide(approver, rid, "ACCEPT")
    assert totals(engine)["accepted_payments"] == 1


def test_double_tap_and_stale_buttons_never_decide_twice(
    engine, setup, data, phase2_owner, monkeypatch
):
    mode(engine, phase2_owner, "MANUAL")
    rid, _ = reviewed(engine, setup, data, monkeypatch)
    owner = phase2_owner.principal
    decide(engine, owner, rid, "ACCEPT")
    for action in ("ACCEPT", "REJECT", "REJECT_WITH_REASON"):
        assert (
            code(lambda a=action: decide(engine, owner, rid, a, "دلیل دیگر")) == "already_decided"
        )
    with Session(engine) as s, s.begin():
        other = second_admin(s)
    assert code(lambda: decide(engine, other, rid, "REJECT")) == "already_decided"
    assert totals(engine) == {
        "accepted_payments": 1,
        "order_settlements": 1,
        "sms_evidence_consumptions": 0,
    }
    with Session(engine) as s:
        assert s.get(PaymentReview, rid).decision == "ACCEPT"


@pytest.mark.parametrize("second", ["ACCEPT", "REJECT"])
def test_two_admins_tapping_at_once_have_exactly_one_winner(
    engine, setup, data, phase2_owner, monkeypatch, second
):
    mode(engine, phase2_owner, "MANUAL")
    rid, _ = reviewed(engine, setup, data, monkeypatch)
    with Session(engine) as s, s.begin():
        other = second_admin(s)
    barrier = Barrier(2)

    def tap(index):
        barrier.wait(timeout=5)
        actor, action = (phase2_owner.principal, "ACCEPT") if index == 0 else (other, second)
        try:
            decide(engine, actor, rid, action)
        except DecisionConflict as error:
            assert error.code == "already_decided"
            return "lost"
        return action

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(tap, range(2)))
    assert outcomes.count("lost") == 1
    winner = next(o for o in outcomes if o != "lost")
    with Session(engine) as s:
        assert s.get(PaymentReview, rid).decision == winner
        assert s.scalar(select(func.count()).select_from(AcceptedPayment)) == (winner == "ACCEPT")
        assert s.scalar(select(func.count()).select_from(OrderSettlement)) == (winner == "ACCEPT")


def test_reused_receipt_bytes_fail_closed_with_their_reason(
    engine, setup, data, phase2_owner, monkeypatch
):
    mode(engine, phase2_owner, "MANUAL")
    first, _ = reviewed(engine, setup, data, monkeypatch, key="a", content=RECEIPT + b"same")
    decide(engine, phase2_owner.principal, first, "ACCEPT")
    second, _ = reviewed(engine, setup, data, monkeypatch, key="b", content=RECEIPT + b"same")
    assert code(lambda: decide(engine, phase2_owner.principal, second, "ACCEPT")) == (
        "receipt_already_used"
    )
    with Session(engine) as s:
        assert s.get(PaymentReview, second).decision is None
        assert s.scalar(select(func.count()).select_from(AcceptedPayment)) == 1


# ------------------------------------------------------------------ SMS evidence


def test_single_unambiguous_credit_is_spent_by_the_one_tap_approval(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    """MANUAL mode links SMS as evidence only; approving spends exactly that credit, once."""
    mode(engine, phase2_owner, "MANUAL")
    rid, view = reviewed(engine, setup, data, monkeypatch)
    event = deliver(engine, setup, sms_setup, body=body(view.expected_amount_rial))
    with Session(engine) as s:
        assert s.get(ReviewSmsEvidence, (rid, event)) is not None
        assert s.get(SmsEvidenceConsumption, event) is None  # MANUAL never settles from SMS
        assert s.scalar(select(func.count()).select_from(AcceptedPayment)) == 0
    decide(engine, phase2_owner.principal, rid, "ACCEPT")
    with Session(engine) as s:
        payment = s.scalar(select(AcceptedPayment))
        assert s.get(SmsEvidenceConsumption, event).payment_id == payment.id
    # Back to SMS_ASSISTED: the spent credit is re-evaluated without any second effect.
    mode(engine, phase2_owner, "SMS_ASSISTED")
    process_event(engine, setup.files, event)
    assert totals(engine) == {
        "accepted_payments": 1,
        "order_settlements": 1,
        "sms_evidence_consumptions": 1,
    }


def test_sms_assisted_review_with_one_linked_credit_is_selected_automatically(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    rid, view = reviewed(engine, setup, data, monkeypatch)
    event = deliver(engine, setup, sms_setup, body=body(view.expected_amount_rial), process=False)
    with Session(engine) as s, s.begin():
        device = s.get(SmsDevice, sms_setup)
        key_file = device.signing_key_file_id
    with Session(engine) as s, s.begin():
        # An admin disabled the phone after the SMS arrived: the credit needs review (#40).
        save_device(
            s,
            phase2_owner.principal,
            external_id="synthetic-device",
            label="Test phone",
            signing_key_file_id=key_file,
            enabled=False,
            device_id=sms_setup,
        )
    process_event(engine, setup.files, event)
    with Session(engine) as s:
        assert "DEVICE_DISABLED" in s.get(SmsProcessing, event).reasons
        assert s.get(PaymentReview, rid).decision is None
    decide(engine, phase2_owner.principal, rid, "ACCEPT")
    with Session(engine) as s:
        assert s.get(SmsEvidenceConsumption, event) is not None
        assert s.get(PaymentReview, rid).decision == "ACCEPT"


def test_several_linked_credits_fail_closed_and_the_wizard_still_decides(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    mode(engine, phase2_owner, "MANUAL")
    rid, view = reviewed(engine, setup, data, monkeypatch)
    events = [
        deliver(engine, setup, sms_setup, body=body(view.expected_amount_rial)) for _ in range(2)
    ]
    before = totals(engine)
    assert code(lambda: decide(engine, phase2_owner.principal, rid, "ACCEPT")) == (
        "quick_evidence_ambiguous"
    )
    assert totals(engine) == before
    # Rejecting needs no evidence choice; approving goes through the guarded wizard instead.
    with Session(engine) as s, s.begin():
        decide_review(
            s,
            phase2_owner.principal,
            rid,
            DecisionInput(
                action="ACCEPT",
                note="Chose the transfer on the statement",
                actual_amount_rial=view.expected_amount_rial,
                sms_event_id=events[0],
            ),
            key="wizard",
        )
    with Session(engine) as s:
        assert s.get(SmsEvidenceConsumption, events[0]) is not None
        assert s.get(SmsEvidenceConsumption, events[1]) is None


def test_a_credit_shared_with_another_attempt_fails_closed(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    mode(engine, phase2_owner, "MANUAL")
    rid, view = reviewed(engine, setup, data, monkeypatch)
    event = deliver(engine, setup, sms_setup, body=body(view.expected_amount_rial))
    with Session(engine) as s, s.begin():
        # As the matcher records a mid-minute handover: two windows hold the bank minute.
        result = s.get(SmsProcessing, event)
        result.candidate_ids = [*result.candidate_ids, str(uuid4())]
    assert code(lambda: decide(engine, phase2_owner.principal, rid, "ACCEPT")) == (
        "quick_evidence_ambiguous"
    )
    assert totals(engine)["accepted_payments"] == 0


def test_a_linked_credit_already_spent_elsewhere_fails_closed(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    """One bank transfer never pays twice: a same-amount credit already reconciled into a
    wallet (or spent by another payment) blocks the one-tap approval of this order."""
    configure(engine, phase2_owner, initial_uplift_toman=5, step_toman=5, max_uplift_toman=5)
    amount = 500_001 + 50  # the only exact amount this policy can quote
    event = deliver(engine, setup, sms_setup, body=body(amount))
    reconcile(engine, phase2_owner.principal, event, data.recipient.user_id, amount_rial=amount)
    mode(engine, phase2_owner, "MANUAL")
    rid, view = reviewed(engine, setup, data, monkeypatch)
    assert view.expected_amount_rial == amount
    with Session(engine) as s, s.begin():
        # Linked while it was still unspent (a same-amount candidate), then spent elsewhere.
        s.add(ReviewSmsEvidence(review_id=rid, event_id=event))
    before = totals(engine)
    assert code(lambda: decide(engine, phase2_owner.principal, rid, "ACCEPT")) == (
        "quick_evidence_consumed"
    )
    assert totals(engine) == before
    # A plain rejection is still one tap.
    decide(engine, phase2_owner.principal, rid, "REJECT")


# ------------------------------------------------------------------ AUTO races and mode switch


def test_auto_settlement_racing_a_tap_settles_once(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    rid, view = reviewed(engine, setup, data, monkeypatch)
    event = deliver(engine, setup, sms_setup, body=body(view.expected_amount_rial), process=False)
    barrier = Barrier(2)

    def run(index):
        barrier.wait(timeout=5)
        if index == 0:
            process_event(engine, setup.files, event)
            return "matcher"
        try:
            decide(engine, phase2_owner.principal, rid, "ACCEPT")
        except DecisionConflict as error:
            assert error.code == "already_decided"
            return "lost"
        return "admin"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(run, range(2)))
    with Session(engine) as s:
        decision = s.get(PaymentReview, rid).decision
        assert decision == ("ACCEPT" if "admin" in outcomes else "AUTO_ACCEPT")
        assert s.scalar(select(func.count()).select_from(AcceptedPayment)) == 1
        assert s.scalar(select(func.count()).select_from(OrderSettlement)) == 1
        assert s.scalar(select(func.count()).select_from(SmsEvidenceConsumption)) <= 1


def test_switching_to_manual_promptly_reviews_waiting_receipts_once(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    rid, view = reviewed(engine, setup, data, monkeypatch)
    decided, _ = reviewed(engine, setup, data, monkeypatch, key="other", content=RECEIPT + b"2")
    decide(engine, phase2_owner.principal, decided, "REJECT")
    with Session(engine) as s:
        # SMS_ASSISTED: the timely receipt waits for its bank SMS, no admin notice yet.
        assert s.get(PaymentReview, rid).reasons == []
        assert not s.scalar(
            select(OutboxEvent.id).where(OutboxEvent.deduplication_key == f"review.required.{rid}")
        )
    mode(engine, phase2_owner, "MANUAL")
    mode(engine, phase2_owner, "MANUAL")  # MANUAL → MANUAL queues nothing more
    with Session(engine) as s:
        queued = list(
            s.scalars(
                select(OutboxEvent.aggregate_id).where(
                    OutboxEvent.event_type == "payment.reevaluate",
                    OutboxEvent.deduplication_key.like("mode.manual.%"),
                )
            )
        )
    with Session(engine) as s:
        attempt_id = s.get(PaymentReview, rid).attempt_id
    assert queued == [attempt_id]  # the decided attempt is never reopened
    with Session(engine) as s, s.begin():
        reevaluate_attempt(s, attempt_id)  # what the payment worker does with the intent
    with Session(engine) as s:
        assert "MANUAL_MODE" in s.get(PaymentReview, rid).reasons
        assert (
            s.scalar(
                select(func.count())
                .select_from(OutboxEvent)
                .where(OutboxEvent.deduplication_key == f"review.required.{rid}")
            )
            == 1
        )
    # Back to SMS_ASSISTED: the open review stays; an SMS settles it once and a later tap
    # reports the existing outcome instead of deciding again.
    mode(engine, phase2_owner, "SMS_ASSISTED")
    deliver(engine, setup, sms_setup, body=body(view.expected_amount_rial))
    with Session(engine) as s:
        assert s.get(PaymentReview, rid).decision == "AUTO_ACCEPT"
    assert code(lambda: decide(engine, phase2_owner.principal, rid, "ACCEPT")) == "already_decided"
    assert totals(engine)["order_settlements"] == 1


# ------------------------------------------------------------------ receipts


def legacy_pdf_policy(engine):
    """A policy version published before 2026-11-01, when PDF receipts were accepted."""
    with Session(engine) as s, s.begin():
        current = s.scalar(select(PaymentPolicyVersion).where(PaymentPolicyVersion.is_current))
        current.is_current = False
        s.flush()
        s.add(
            PaymentPolicyVersion(
                window_seconds=current.window_seconds,
                sms_grace_seconds=current.sms_grace_seconds,
                late_window_seconds=current.late_window_seconds,
                initial_uplift_rial=current.initial_uplift_rial,
                step_rial=current.step_rial,
                max_uplift_rial=current.max_uplift_rial,
                receipt_max_bytes=current.receipt_max_bytes,
                receipt_content_types=["image/jpeg", "image/png", "application/pdf"],
            )
        )


def test_new_receipts_are_images_only_and_stored_pdfs_stay_readable(
    engine, setup, data, phase2_owner, bootstrap_config, monkeypatch
):
    from flexvpn.telegram_bot.domain import BotDomain

    domain = BotDomain(engine, bootstrap_config, files=setup.files)
    legacy_pdf_policy(engine)
    _, view = new_attempt(engine, data, monkeypatch)
    # Even under that older policy version, a new PDF upload is refused before storage.
    for key in ("pdf-a", "pdf-b"):
        with pytest.raises(ValueError):
            payments.submit_receipt(
                engine,
                setup.files,
                data.actor,
                view.public_token,
                key=key,
                source=io.BytesIO(PDF),
                content_type="application/pdf",
            )
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(PaymentReceipt)) == 0
        policy = s.scalar(select(PaymentPolicyVersion).where(PaymentPolicyVersion.is_current))
        assert "application/pdf" in policy.receipt_content_types  # history is not rewritten
    # A PDF receipt stored back then is still served to reviewers unchanged.
    file_id = setup.files.store(io.BytesIO(PDF), content_type="application/pdf")
    with Session(engine) as s, s.begin():
        attempt = s.scalar(
            select(PaymentAttempt).where(PaymentAttempt.public_token == view.public_token)
        )
        stored = s.get(StoredFile, file_id)
        s.add(
            PaymentReceipt(
                attempt_id=attempt.id,
                uploader_user_id=data.actor.user_id,
                file_id=file_id,
                submission_type="normal",
                content_type="application/pdf",
                byte_size=stored.byte_size,
                checksum_sha256=stored.checksum_sha256,
            )
        )
        s.flush()
        reevaluate_attempt(s, attempt.id)
        rid = s.scalar(select(PaymentReview.id).where(PaymentReview.attempt_id == attempt.id))
    reviewer, *_ = tg_admin(engine, 300_110, [(READ, "global")])
    payload = domain.review_receipt(reviewer, rid)
    assert payload.content == PDF and payload.filename == "receipt.pdf"
    # A PNG receipt is still accepted on the same attempt.
    submit(engine, setup, data, view, key="png")


# ------------------------------------------------------------------ Telegram handlers


def tap(data_value, message=None):
    return SimpleNamespace(data=data_value, answer=AsyncMock(), message=message)


def test_handlers_decide_once_and_answer_stale_taps(
    engine, setup, data, phase2_owner, domain, monkeypatch
):
    mode(engine, phase2_owner, "MANUAL")
    rid, _ = reviewed(engine, setup, data, monkeypatch)
    actor, *_ = tg_admin(
        engine, 300_120, [(READ, "global"), (ACCEPT, "global"), (REJECT, "global")]
    )
    first = tap(callback("qk", rid, "A", "n"))
    asyncio.run(quick.quick_decision(first, actor, domain, fsm(300_120)))
    assert first.answer.await_args.args[0] == quick.QUICK_DONE["ACCEPT"]
    for letter in "ARW":
        stale = tap(callback("qk", rid, letter, "n"))
        asyncio.run(quick.quick_decision(stale, actor, domain, fsm(300_120)))
        assert stale.answer.await_args.args[0] == DECISION_ERRORS["already_decided"]
        assert stale.answer.await_args.kwargs["show_alert"] is True
    assert totals(engine)["accepted_payments"] == 1
    malformed = tap("qk:short:A")
    asyncio.run(quick.quick_decision(malformed, actor, domain, fsm(300_120)))
    assert malformed.answer.await_args.args[0] == quick.INVALID


def test_reject_with_reason_asks_only_for_the_text(
    engine, setup, data, phase2_owner, domain, monkeypatch
):
    mode(engine, phase2_owner, "MANUAL")
    rid, view = reviewed(engine, setup, data, monkeypatch)
    actor, *_ = tg_admin(engine, 300_121, [(READ, "global"), (REJECT, "global")])
    rendered = AsyncMock()
    monkeypatch.setattr(quick, "edit_or_send", rendered)
    state = fsm(300_121)
    asyncio.run(quick.quick_decision(tap(callback("qk", rid, "W")), actor, domain, state))
    assert rendered.await_args.args[1] == quick.QUICK_REASON_PROMPT
    with Session(engine) as s:
        assert s.get(PaymentReview, rid).decision is None  # nothing decided by the tap itself
    message = SimpleNamespace(text="ab", answer=AsyncMock())
    asyncio.run(quick.quick_reason_text(message, actor, domain, state))
    assert message.answer.await_args.args[0] == QUICK_DECISION_ERRORS["reason_invalid"]
    message = SimpleNamespace(text="رسید با مبلغ سفارش یکسان نیست.", answer=AsyncMock())
    asyncio.run(quick.quick_reason_text(message, actor, domain, state))
    assert message.answer.await_args.args[0] == quick.QUICK_DONE["REJECT_WITH_REASON"]
    with Session(engine) as s:
        review = s.get(PaymentReview, rid)
        assert review.customer_visible_reason() == "رسید با مبلغ سفارش یکسان نیست."
    # The prompt is spent: a further message is not another decision.
    assert asyncio.run(state.get_state()) is None


def test_reason_prompt_reports_a_decision_another_admin_made_first(
    engine, setup, data, phase2_owner, domain, monkeypatch
):
    mode(engine, phase2_owner, "MANUAL")
    rid, _ = reviewed(engine, setup, data, monkeypatch)
    actor, *_ = tg_admin(engine, 300_122, [(READ, "global"), (REJECT, "global")])
    monkeypatch.setattr(quick, "edit_or_send", AsyncMock())
    state = fsm(300_122)
    asyncio.run(quick.quick_decision(tap(callback("qk", rid, "W")), actor, domain, state))
    decide(engine, phase2_owner.principal, rid, "ACCEPT")
    message = SimpleNamespace(text="دلیل رد این پرداخت.", answer=AsyncMock())
    asyncio.run(quick.quick_reason_text(message, actor, domain, state))
    assert message.answer.await_args.args[0] == DECISION_ERRORS["already_decided"]
    with Session(engine) as s:
        assert s.get(PaymentReview, rid).decision == "ACCEPT"


def test_review_card_offers_the_one_tap_trio_above_the_wizard():
    from datetime import UTC, datetime

    from flexvpn.telegram_bot.admin_quick import Identity, ReviewCard

    review_id = uuid4()
    card = ReviewCard(
        review_id,
        uuid4(),
        Identity(uuid4(), 111, None),
        "پلن",
        "purchase",
        "reserved",
        "بانک",
        1_000_000,
        datetime.now(UTC),
        datetime.now(UTC),
        ("MANUAL_MODE",),
        1,
        None,
        (),
        None,
        None,
        None,
        ("ACCEPT", "CASH_CREDIT", "REJECT"),
    )
    rendered = AsyncMock()
    view = SimpleNamespace(review_card=lambda *_: card)
    original = quick.edit_or_send
    quick.edit_or_send = rendered
    try:
        asyncio.run(quick.show_review(tap("qpr"), object(), view, review_id))
    finally:
        quick.edit_or_send = original
    data = [b.callback_data for row in rendered.await_args.args[2].inline_keyboard for b in row]
    assert [d for d in data if d.startswith("qk:")] == [
        callback("qk", review_id, letter) for letter in "ARW"
    ]
    assert data.index(callback("qk", review_id, "A")) < data.index(callback("qpd", review_id, "A"))
