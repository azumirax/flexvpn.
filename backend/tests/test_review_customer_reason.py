# ruff: noqa: F811
"""Stage 1B: the customer-visible rejection reason is separate from the internal note.

Every customer view (payment page, Telegram notice, bot payment detail) reads
`PaymentReview.customer_visible_reason`. Synthetic data only.
"""

import pytest
from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from test_payment_decisions import review_for
from test_payments import data, setup, submit  # noqa: F401
from test_sms_settlement import new_attempt

from flexvpn import notifications, payments
from flexvpn.idempotency import IdempotencyConflict, fingerprint
from flexvpn.models import IdempotencyRecord, OutboxEvent, PaymentAttempt, PaymentReview
from flexvpn.outbox import Claim
from flexvpn.payment_review import GENERIC_CUSTOMER_REASON, DecisionInput, decide_review
from flexvpn.telegram_bot.wallet_domain import WalletMixin

INTERNAL = "internal-only-note-5519: matched to another customer's transfer"
EXPLAINED = "مبلغ رسید با مبلغ سفارش یکسان نیست."


def rejected(engine, setup, data, owner, monkeypatch, *, key="reject", **fields):
    _, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view, key=f"receipt-{key}")
    rid = review_for(engine, view)
    with Session(engine) as s, s.begin():
        decide_review(s, owner, rid, DecisionInput(action="REJECT", **fields), key=key)
    return rid, view


def customer_views(engine, setup, data, rid, view):
    """(payment page reason, Telegram notice text, bot payment-detail reason)."""
    with Session(engine) as s:
        page = payments.read_checkout(s, data.actor, view.public_token, setup.files)
        assert page.status == "rejected"
        event = s.scalar(
            select(OutboxEvent).where(
                OutboxEvent.event_type == "payment.review_completed",
                OutboxEvent.aggregate_id == rid,
            )
        )
        claim = Claim(
            event.id,
            event.id,
            event.event_type,
            event.aggregate_type,
            event.aggregate_id,
            dict(event.payload),
            1,
        )
        notice = notifications.content(s, claim, data.actor.user_id)
        attempt_id = s.scalar(select(PaymentReview.attempt_id).where(PaymentReview.id == rid))
        detail = WalletMixin._attempt_detail(s, PaymentAttempt.id == attempt_id, None)
        assert detail.state == "rejected"
        return page.rejection_reason, notice.text, detail.reason


def test_existing_reject_flows_keep_showing_the_reason_they_typed(
    engine, setup, data, phase2_owner, monkeypatch
):
    # The Telegram wizard and Admin Web send only `note`, which they ask for as «دلیل رد».
    rid, view = rejected(engine, setup, data, phase2_owner.principal, monkeypatch, note=EXPLAINED)
    with Session(engine) as s:
        review = s.get(PaymentReview, rid)
        assert (review.note, review.customer_reason) == (EXPLAINED, EXPLAINED)
    page, notice, detail = customer_views(engine, setup, data, rid, view)
    assert page == detail == EXPLAINED
    assert f"دلیل: {EXPLAINED}" in notice


@pytest.mark.parametrize("reason", [EXPLAINED, GENERIC_CUSTOMER_REASON])
def test_customer_reason_is_shown_and_the_internal_note_never(
    engine, setup, data, phase2_owner, monkeypatch, reason
):
    rid, view = rejected(
        engine,
        setup,
        data,
        phase2_owner.principal,
        monkeypatch,
        note=INTERNAL,
        customer_reason=reason,
    )
    with Session(engine) as s:
        review = s.get(PaymentReview, rid)
        assert (review.note, review.customer_reason) == (INTERNAL, reason)
    page, notice, detail = customer_views(engine, setup, data, rid, view)
    assert page == detail == reason
    assert f"دلیل: {reason}" in notice
    for shown in (page, notice, detail):
        assert "internal-only-note-5519" not in shown


def test_legacy_rejection_without_customer_reason_shows_its_note(
    engine, setup, data, phase2_owner, monkeypatch
):
    """A review rejected before 0031 has no customer reason; its note was the buyer's text."""
    _, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view)
    rid = review_for(engine, view)
    with engine.begin() as connection:
        # Exactly the row pre-0031 code wrote (customer_reason did not exist).
        connection.execute(
            text(
                "UPDATE payment_reviews SET decision = 'REJECT', actor_admin_id = :admin, "
                "note = :note, decided_at = clock_timestamp() WHERE id = :id"
            ),
            {"admin": phase2_owner.principal.admin_id, "note": EXPLAINED, "id": rid},
        )
        connection.execute(
            text(
                "INSERT INTO outbox_events (id, event_type, aggregate_type, aggregate_id, "
                "payload, status, attempt_count, available_at, created_at) VALUES "
                "(gen_random_uuid(), 'payment.review_completed', 'payment_review', :id, "
                "jsonb_build_object('review_id', CAST(:id AS text)), 'pending', 0, "
                "clock_timestamp(), clock_timestamp())"
            ),
            {"id": rid},
        )
    with Session(engine) as s:
        review = s.get(PaymentReview, rid)
        assert review.customer_reason is None
        assert review.customer_visible_reason() == EXPLAINED
    page, notice, detail = customer_views(engine, setup, data, rid, view)
    assert page == detail == EXPLAINED and f"دلیل: {EXPLAINED}" in notice


def test_only_rejections_have_a_visible_reason():
    review = PaymentReview(decision="ACCEPT", note=INTERNAL)
    assert review.customer_visible_reason() is None
    assert PaymentReview(decision=None, note=INTERNAL).customer_visible_reason() is None
    assert PaymentReview(decision="CASH_CREDIT", note=INTERNAL).customer_visible_reason() is None
    assert (
        PaymentReview(decision="REJECT", note=INTERNAL, customer_reason=EXPLAINED)
    ).customer_visible_reason() == EXPLAINED


@pytest.mark.parametrize(
    "fields",
    [
        {"action": "ACCEPT", "actual_amount_rial": 10, "customer_reason": EXPLAINED},
        {"action": "CASH_CREDIT", "actual_amount_toman": 1, "customer_reason": EXPLAINED},
        {"action": "REJECT", "customer_reason": "   "},
        {"action": "REJECT", "customer_reason": "x" * 2001},
    ],
)
def test_invalid_customer_reasons_are_refused(fields):
    with pytest.raises(ValidationError):
        DecisionInput(note="checked", **fields)


def test_database_constrains_customer_reasons(engine, setup, data, phase2_owner, monkeypatch):
    _, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view)
    rid = review_for(engine, view)
    statements = (
        # Only a rejection carries a customer reason ...
        "UPDATE payment_reviews SET customer_reason = 'x' WHERE id = :id",
        # ... and it is never blank.
        "UPDATE payment_reviews SET decision = 'REJECT', actor_admin_id = :admin, "
        "note = 'checked', decided_at = clock_timestamp(), customer_reason = '   ' "
        "WHERE id = :id",
    )
    for statement in statements:
        with pytest.raises(IntegrityError, match="ck_review_customer_reason"):
            with engine.begin() as connection:
                connection.execute(
                    text(statement), {"id": rid, "admin": phase2_owner.principal.admin_id}
                )
    with Session(engine) as s:
        review = s.get(PaymentReview, rid)
        assert review.decision is None and review.customer_reason is None


def test_finalized_customer_reason_is_immutable(engine, setup, data, phase2_owner, monkeypatch):
    rid, _ = rejected(
        engine,
        setup,
        data,
        phase2_owner.principal,
        monkeypatch,
        note=INTERNAL,
        customer_reason=EXPLAINED,
    )
    with pytest.raises(Exception, match="immutable"), engine.begin() as connection:
        connection.execute(
            text("UPDATE payment_reviews SET customer_reason = 'changed' WHERE id = :id"),
            {"id": rid},
        )


def test_request_fingerprints_without_customer_reason_are_unchanged(
    engine, setup, data, phase2_owner, monkeypatch
):
    owner = phase2_owner.principal
    rid, _ = rejected(engine, setup, data, owner, monkeypatch, key="legacy", note=EXPLAINED)
    # The exact request shape (and so fingerprint) recorded before customer_reason existed.
    historical = {
        "review_id": str(rid),
        "action": "REJECT",
        "note": EXPLAINED,
        "actual_amount_toman": None,
        "actual_amount_rial": None,
        "sms_event_id": None,
        "bank_reference": None,
        "override_reason": None,
    }
    scope = f"payment.review.{owner.admin_id}"
    with Session(engine) as s:
        stored = s.scalar(
            select(IdempotencyRecord.fingerprint).where(
                IdempotencyRecord.scope == scope, IdempotencyRecord.key == "legacy"
            )
        )
    assert stored == fingerprint(historical)
    # A retry with an existing key replays its stored outcome.
    with Session(engine) as s, s.begin():
        replay = decide_review(
            s, owner, rid, DecisionInput(action="REJECT", note=EXPLAINED), key="legacy"
        )
    assert replay == rid
    # The same key with a customer reason is a different logical request.
    with pytest.raises(IdempotencyConflict), Session(engine) as s, s.begin():
        decide_review(
            s,
            owner,
            rid,
            DecisionInput(action="REJECT", note=EXPLAINED, customer_reason="another text"),
            key="legacy",
        )
    # A request with a customer reason replays too, and records the reason in its fingerprint.
    rid2, _ = rejected(
        engine,
        setup,
        data,
        owner,
        monkeypatch,
        key="explained",
        note=INTERNAL,
        customer_reason=EXPLAINED,
    )
    with Session(engine) as s, s.begin():
        assert (
            decide_review(
                s,
                owner,
                rid2,
                DecisionInput(action="REJECT", note=INTERNAL, customer_reason=EXPLAINED),
                key="explained",
            )
            == rid2
        )
    with Session(engine) as s:
        assert s.scalar(
            select(IdempotencyRecord.fingerprint).where(
                IdempotencyRecord.scope == scope, IdempotencyRecord.key == "explained"
            )
        ) == fingerprint(
            {
                **historical,
                "review_id": str(rid2),
                "note": INTERNAL,
                "customer_reason": EXPLAINED,
            }
        )
