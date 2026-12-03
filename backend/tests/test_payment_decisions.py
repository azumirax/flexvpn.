# ruff: noqa: F811
"""BUG-002/D1/D4/BUG-004: honest, coded review decisions and shared reason labels."""

import re
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_payments import RECEIPT, data, setup, submit  # noqa: F401
from test_sms_settlement import body, count, deliver, new_attempt, sms_setup  # noqa: F401

from flexvpn.models import (
    AcceptedPayment,
    PaymentAttempt,
    PaymentReceiptExclusion,
    PaymentReview,
    ReviewSmsEvidence,
    SmsEvidenceConsumption,
)
from flexvpn.payment_matching import reevaluate_attempt
from flexvpn.payment_reasons import DECISION_ERRORS, REVIEW_REASON_LABELS
from flexvpn.payment_review import DecisionConflict, DecisionInput, decide_review, read_review
from flexvpn.payment_settlement import ReceiptAlreadyUsed

ADMIN = Path(__file__).resolve().parents[2] / "apps" / "admin" / "lib"


def review_for(engine, view):
    with Session(engine) as session, session.begin():
        aid = session.scalar(
            select(PaymentAttempt.id).where(PaymentAttempt.public_token == view.public_token)
        )
        reevaluate_attempt(session, aid)
        return session.scalar(select(PaymentReview.id).where(PaymentReview.attempt_id == aid))


def stored_attempt(engine, view):
    with Session(engine) as session:
        return session.scalar(
            select(PaymentAttempt).where(PaymentAttempt.public_token == view.public_token)
        )


def decide(engine, actor, rid, key, **fields):
    with Session(engine) as session, session.begin():
        return decide_review(session, actor, rid, DecisionInput(**fields), key=key)


def accept(view, **extra):
    return {
        "action": "ACCEPT",
        "note": "Checked the bank account",
        "actual_amount_rial": view.expected_amount_rial,
        **extra,
    }


def conflict(engine, actor, rid, key, **fields):
    with pytest.raises(DecisionConflict) as error:
        decide(engine, actor, rid, key, **fields)
    return error.value.code


def test_second_decision_is_reported_not_silently_ignored(
    engine, setup, data, phase2_owner, monkeypatch
):
    actor = phase2_owner.principal
    _, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view)
    rid = review_for(engine, view)
    assert decide(engine, actor, rid, "first", action="REJECT", note="Not ours") == rid
    # The same request replays its stored outcome; a different one is told it changed nothing.
    assert decide(engine, actor, rid, "first", action="REJECT", note="Not ours") == rid
    assert conflict(engine, actor, rid, "second", **accept(view)) == "already_decided"
    with Session(engine) as session:
        assert session.get(PaymentReview, rid).decision == "REJECT"
        assert count(session, AcceptedPayment) == 0


def test_reused_receipt_is_excluded_only_explicitly_with_a_reason(
    engine, setup, data, phase2_owner, monkeypatch
):
    actor = phase2_owner.principal
    _, first = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, first)
    decide(engine, actor, review_for(engine, first), "first", **accept(first))
    _, second = new_attempt(engine, data, monkeypatch)
    reused = submit(engine, setup, data, second, key="second")
    rid = review_for(engine, second)
    with pytest.raises(ReceiptAlreadyUsed):
        decide(engine, actor, rid, "plain", **accept(second))
    reason = "Bank statement shows a separate deposit"
    only = accept(second, excluded_receipt_ids=(reused.id,), exclusion_reason=reason)
    assert conflict(engine, actor, rid, "only", **only) == "receipt_required"
    fresh = submit(engine, setup, data, second, key="fresh", content=RECEIPT + b"\nseparate")
    with Session(engine) as session, session.begin():
        assert read_review(session, actor, rid).receipt_reused == [reused.id]
    cases = [
        (
            accept(second, excluded_receipt_ids=(fresh.id,), exclusion_reason=reason),
            "receipt_not_excludable",
        ),
        (accept(second, excluded_receipt_ids=(reused.id,)), "exclusion_reason_required"),
        (
            {
                "action": "REJECT",
                "note": "n",
                "excluded_receipt_ids": (reused.id,),
                "exclusion_reason": reason,
            },
            "receipt_not_excludable",
        ),
    ]
    for index, (fields, code) in enumerate(cases):
        assert conflict(engine, actor, rid, f"bad-{index}", **fields) == code
    decide(engine, actor, rid, "excluded", **only)
    with Session(engine) as session, session.begin():
        assert count(session, AcceptedPayment) == 2
        row = session.scalar(select(PaymentReceiptExclusion))
        assert (row.review_id, row.receipt_id, row.reason) == (rid, reused.id, reason)
        exclusions = read_review(session, actor, rid).receipt_exclusions
        assert exclusions[0]["receipt_id"] == str(reused.id)


def test_only_unspent_linked_credit_forces_selection(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    actor = phase2_owner.principal
    _, x = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, x)
    # An exact-amount credit in X's creation minute is linked to X but never AUTO.
    created = stored_attempt(engine, x).created_at
    event = deliver(engine, setup, sms_setup, body=body(x.expected_amount_rial, at=created))
    rx = review_for(engine, x)
    with Session(engine) as session, session.begin():
        assert [s["selectable"] for s in read_review(session, actor, rx).sms] == [True]
    assert conflict(engine, actor, rx, "x-nosms", **accept(x)) == "evidence_required"
    decide(engine, actor, rx, "x-sms", **accept(x, sms_event_id=event))
    with Session(engine) as session:
        assert count(session, AcceptedPayment) == 1
        assert count(session, SmsEvidenceConsumption) == 1


def test_other_amount_credit_is_never_review_evidence(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    """The 4,010 / 210,000 incident (#41): a credit matching neither open invoice is linked to
    neither review, cannot be selected or forced, and leaves both decisions free."""
    actor = phase2_owner.principal
    _, x = new_attempt(engine, data, monkeypatch)
    _, y = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, x)
    submit(engine, setup, data, y, key="y", content=RECEIPT + b"\ny")
    amount = (x.expected_amount_rial // 10 + 2) * 10
    event = deliver(engine, setup, sms_setup, body=body(amount))
    with Session(engine) as session, session.begin():
        reevaluate_attempt(session, stored_attempt(engine, x).id)
        reevaluate_attempt(session, stored_attempt(engine, y).id)
    rx, ry = review_for(engine, x), review_for(engine, y)
    with Session(engine) as session, session.begin():
        for review in (rx, ry):
            shown = read_review(session, actor, review)
            assert shown.sms == []
            assert [c["event_id"] for c in shown.other_credits] == [str(event)]
            assert shown.other_credits[0]["selectable"] is False
    cash = {"action": "CASH_CREDIT", "note": "Matched statement", "actual_amount_toman": 1}
    assert conflict(engine, actor, rx, "x-cash", sms_event_id=event, **cash) == (
        "evidence_unavailable"
    )
    assert conflict(engine, actor, ry, "y-sms", **accept(y, sms_event_id=event)) == (
        "evidence_unavailable"
    )
    decide(engine, actor, ry, "y-direct", **accept(y))
    with Session(engine) as session:
        assert count(session, AcceptedPayment) == 1
        assert count(session, SmsEvidenceConsumption) == 0
        assert (
            session.scalar(
                select(func.count())
                .select_from(ReviewSmsEvidence)
                .where(ReviewSmsEvidence.event_id == event)
            )
            == 0
        )


def test_documented_no_sms_decision_with_unrelated_linked_credit(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    actor = phase2_owner.principal
    _, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view)
    deliver(engine, setup, sms_setup, body=body(view.expected_amount_rial + 20))
    rid = review_for(engine, view)
    override = "Linked SMS is another transfer; deposit seen on statement"
    decide(engine, actor, rid, "direct", **accept(view, override_reason=override))
    with Session(engine) as session:
        assert count(session, AcceptedPayment) == 1
        assert count(session, SmsEvidenceConsumption) == 0


def test_review_decision_api_returns_machine_codes(engine, setup, data, phase2_owner, monkeypatch):
    from fastapi.testclient import TestClient

    from flexvpn.admin_auth import ADMIN_COOKIE
    from flexvpn.api import create_app

    origin = "https://admin.example.test"
    monkeypatch.setenv("FLEXVPN_ADMIN_SESSION_ORIGINS", f'["{origin}"]')
    _, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view)
    rid = review_for(engine, view)
    decide(engine, phase2_owner.principal, rid, "first", action="REJECT", note="Not ours")

    def post(key):
        with TestClient(create_app(), base_url="https://api.example.test") as client:
            client.cookies.set(ADMIN_COOKIE, phase2_owner.credential.get_secret_value())
            return client.post(
                f"/admin/payments/reviews/{rid}/decision",
                json={"action": "REJECT", "note": "again"},
                headers={"Idempotency-Key": key, "Origin": origin, "X-FlexVPN-CSRF": "1"},
            )

    response = post("web-second-decision")
    assert response.status_code == 409 and response.json() == {"detail": "already_decided"}
    import flexvpn.payment_api as api
    from flexvpn.inventory import SoldOut

    def sold_out(*args, **kwargs):
        raise SoldOut("Plan stock is exhausted")

    monkeypatch.setattr(api, "decide_review", sold_out)
    response = post("web-sold-out")
    assert response.status_code == 409 and response.json() == {"detail": "plan_sold_out"}


def _ts_map(path: Path, name: str) -> dict[str, str]:
    source = path.read_text(encoding="utf-8")
    block = re.search(rf"{name}: Record<string, string> = \{{(.*?)\n\}};", source, re.S)
    assert block, name
    return dict(re.findall(r'(\w+): "([^"]*)"', block.group(1)))


def test_reason_labels_and_decision_errors_match_admin_web():
    assert _ts_map(ADMIN / "finance.ts", "REVIEW_REASONS") == REVIEW_REASON_LABELS
    web = _ts_map(ADMIN / "permissions.ts", "MESSAGES")
    assert {code: web.get(code) for code in DECISION_ERRORS} == DECISION_ERRORS


def test_every_matcher_reason_has_a_label():
    produced = set()
    for path in (Path(__file__).resolve().parents[1] / "src" / "flexvpn").glob("payment*.py"):
        text = path.read_text(encoding="utf-8")
        produced |= set(re.findall(r'reasons\.append\("([A-Z_]+)"\)', text))
        produced |= set(re.findall(r'"([A-Z_]+)"\s+if isinstance', text))
        produced |= set(re.findall(r'return \["([A-Z_]+)"\]', text))
    assert {"NO_SMS", "BANK_TIME_AT_CREATION", "PLAN_SOLD_OUT"} <= produced
    assert produced <= set(REVIEW_REASON_LABELS)


def test_documented_no_sms_decision_never_spends_the_linked_exact_credit(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    """Pre-sale review: the admin documents that the linked exact-amount SMS belongs to another
    transfer; accepting must not attach that SMS to this payment in the same decision."""
    from flexvpn.models import SmsProcessing

    actor = phase2_owner.principal
    _, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view)
    with Session(engine) as session, session.begin():  # manual mode: the credit waits in review
        from flexvpn.sms_config import policy, publish_sms_policy

        publish_sms_policy(
            session, actor, policy(session).model_copy(update={"verification_mode": "MANUAL"})
        )
    deliver(engine, setup, sms_setup, body=body(view.expected_amount_rial))
    rid = review_for(engine, view)
    override = "Linked SMS is another transfer; deposit seen on statement"
    decide(engine, actor, rid, "direct-exact", **accept(view, override_reason=override))
    with Session(engine) as session:
        assert count(session, AcceptedPayment) == 1
        assert count(session, SmsEvidenceConsumption) == 0
        assert session.scalar(select(SmsProcessing.outcome)) != "ATTACHED_TO_PAYMENT"
