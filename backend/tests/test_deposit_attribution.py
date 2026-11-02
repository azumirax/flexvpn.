# ruff: noqa: F811
"""Issue #41: each bank credit is attributed only by exact amount and card; unrelated deposits
stay independent and can be reconciled, once, into a verified customer's CASH wallet."""

import itertools
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from test_payments import RECEIPT, configure, data, setup, submit  # noqa: F401
from test_sms_settlement import (  # noqa: F401
    body,
    count,
    deliver,
    new_attempt,
    second_admin,
    sms_setup,
)

from flexvpn import customer_wallet, payments
from flexvpn.access import PermissionDenied
from flexvpn.customer_controls import WalletConfiguration, save_configuration
from flexvpn.identity import VerifiedCustomerPrincipal, link_telegram_identity
from flexvpn.models import (
    AcceptedPayment,
    JournalEntry,
    PaymentAttempt,
    ReviewSmsEvidence,
    SmsCreditReconciliation,
    SmsEvidenceConsumption,
    SmsProcessing,
    WalletTopup,
)
from flexvpn.payment_matching import evaluate
from flexvpn.sms_reconciliation import (
    NoteInput,
    ReconciliationInput,
    UnmatchedFilters,
    add_note,
    list_unmatched,
    reconcile_credit,
)
from flexvpn.wallet import ensure_wallets, read_wallets

TOMAN = 10
# The owner's example: invoices A/B/C and five independent deposits on the same card.
INVOICES = {"A": (10_000, 10), "B": (5_000, 20), "C": (80_000, 15)}  # base toman, uplift toman
DEPOSITS = {"u100020": 100_020, "u4010": 4_010, "B": 5_020, "C": 80_015, "A": 10_010}
UNBALANCED = text(
    "SELECT count(*) FROM (SELECT l.entry_id FROM journal_lines l JOIN journal_entries e ON "
    "e.id = l.entry_id WHERE e.status = 'posted' GROUP BY l.entry_id HAVING sum(CASE l.side "
    "WHEN 'debit' THEN l.amount_rials ELSE -l.amount_rials END) <> 0) x"
)


def wallet_config(engine, owner):
    with Session(engine) as session, session.begin():
        save_configuration(
            session,
            owner.principal,
            key=str(uuid4()),
            data=WalletConfiguration(
                topup_enabled=True, topup_min_rial=1_000 * TOMAN, topup_max_rial=50_000_000
            ),
        )


def invoice(engine, owner, monkeypatch, telegram_id, base_toman, uplift_toman):
    """A wallet top-up invoice quoted at exactly base + uplift, 65 s in the past."""
    configure(
        engine,
        owner,
        initial_uplift_toman=uplift_toman,
        step_toman=1,
        max_uplift_toman=uplift_toman,
    )
    with Session(engine) as session, session.begin():
        actor = VerifiedCustomerPrincipal(
            link_telegram_identity(session, telegram_id=telegram_id).user_id
        )
        ensure_wallets(session, actor.user_id)
        topup = customer_wallet.create_topup(
            session, actor, key=str(uuid4()), amount_rial=base_toman * TOMAN
        )
    original = payments._now
    with monkeypatch.context() as patch:
        patch.setattr(payments, "_now", lambda s: original(s) - timedelta(seconds=65))
        with Session(engine) as session, session.begin():
            key = customer_wallet.topup_attempt_key(session, actor, topup.id)
            attempt_id = customer_wallet.create_topup_attempt(session, actor, topup.id, key=key)
            view = payments.AttemptView.model_validate(session.get(PaymentAttempt, attempt_id))
    return actor, topup.id, view


@pytest.mark.parametrize(
    "arrival", list(itertools.permutations(DEPOSITS)), ids=lambda order: "-".join(order)
)
def test_three_invoices_five_deposits_in_every_arrival_order(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch, arrival
):
    wallet_config(engine, phase2_owner)
    topups, views = {}, {}
    for index, (name, (base, uplift)) in enumerate(INVOICES.items()):
        actor, topups[name], views[name] = invoice(
            engine, phase2_owner, monkeypatch, 500 + index, base, uplift
        )
        assert views[name].expected_amount_rial == DEPOSITS[name] * TOMAN
        submit(
            engine,
            setup,
            data,
            views[name],
            key=f"r-{name}",
            actor=actor,
            content=RECEIPT + name.encode(),  # each customer's own receipt file
        )
    events = {
        name: deliver(engine, setup, sms_setup, body=body(DEPOSITS[name] * TOMAN))
        for name in arrival
    }
    with Session(engine) as session:
        for name in INVOICES:
            assert session.get(WalletTopup, topups[name]).status == "credited", name
        for name in ("u100020", "u4010"):
            result = session.get(SmsProcessing, events[name])
            assert result.outcome == "UNMATCHED" and result.candidate_ids == []
            assert (
                session.scalar(
                    select(func.count())
                    .select_from(ReviewSmsEvidence)
                    .where(ReviewSmsEvidence.event_id == events[name])
                )
                == 0
            )
        assert count(session, AcceptedPayment) == count(session, SmsEvidenceConsumption) == 3
        # Every link joins a credit to an invoice of exactly its amount.
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM review_sms_evidence l JOIN sms_processing p ON "
                    "p.event_id = l.event_id JOIN payment_reviews r ON r.id = l.review_id "
                    "JOIN payment_attempts a ON a.id = r.attempt_id "
                    "WHERE p.amount_rial <> a.expected_amount_rial"
                )
            )
            == 0
        )
        assert session.execute(UNBALANCED).scalar() == 0


def test_no_invoice_at_all_keeps_the_credit_unmatched(engine, setup, sms_setup, phase2_owner):
    event = deliver(engine, setup, sms_setup, body=body(4_010 * TOMAN))
    with Session(engine) as session, session.begin():
        assert session.get(SmsProcessing, event).outcome == "UNMATCHED"
        items, total = list_unmatched(
            session, phase2_owner.principal, UnmatchedFilters(), page=1, page_size=10
        )
        assert total == 1 and items[0]["match_class"] == "UNMATCHED"
        assert items[0]["reconcilable"] and not items[0]["consumed"]


def deliver_unmatched(engine, setup, sms_setup, amount_rial=40_100):
    return deliver(engine, setup, sms_setup, body=body(amount_rial))


def reconcile(engine, actor, event, user_id, *, key=None, **changes):
    values = {
        "user_id": user_id,
        "amount_rial": 40_100,
        "bank_verified": True,
        "reason": "Deposit found on the bank statement",
        **changes,
    }
    with Session(engine) as session, session.begin():
        return reconcile_credit(
            session, actor, event, ReconciliationInput(**values), key=key or str(uuid4())
        )


def code(callable_):
    with pytest.raises(ValueError) as error:
        callable_()
    return getattr(error.value, "code", str(error.value))


def test_reconciliation_guards(engine, setup, data, sms_setup, phase2_owner, monkeypatch):
    owner = phase2_owner.principal
    event = deliver_unmatched(engine, setup, sms_setup)
    user = data.actor.user_id
    assert code(lambda: reconcile(engine, owner, event, user, bank_verified=False)) == (
        "bank_verification_required"
    )
    assert code(lambda: reconcile(engine, owner, event, user, amount_rial=40_110)) == (
        "amount_mismatch"
    )
    assert code(lambda: reconcile(engine, owner, event, uuid4())) == "customer_not_found"
    test_event = deliver(engine, setup, sms_setup, body=body(40_100), sender="+989000000000")
    assert code(lambda: reconcile(engine, owner, test_event, user)) == "test_evidence"
    unmapped = deliver(engine, setup, sms_setup, body=body(40_100, account="0000999999999"))
    assert code(lambda: reconcile(engine, owner, unmapped, user)) == "destination_unknown"
    # A credit with an exact-amount invoice belongs to that invoice's review, not here.
    _, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view)
    with Session(engine) as session:
        created = session.scalar(select(PaymentAttempt.created_at))
    candidate = deliver(engine, setup, sms_setup, body=body(view.expected_amount_rial, at=created))
    assert code(
        lambda: reconcile(engine, owner, candidate, user, amount_rial=view.expected_amount_rial)
    ) == ("not_unmatched")
    with Session(engine) as session:
        assert count(session, SmsCreditReconciliation) == 0
        assert count(session, JournalEntry) == 0


def test_reconciliation_permission_and_two_admin_race(engine, setup, data, sms_setup, phase2_owner):
    event = deliver_unmatched(engine, setup, sms_setup)
    from test_admin_core import make_admin

    from flexvpn.access import PermissionCode as P

    reader, _ = make_admin(engine, [(P.SMS_READ, "global"), (P.PAYMENT_REVIEW_READ, "global")])
    with pytest.raises(PermissionDenied):
        reconcile(engine, reader.principal, event, data.actor.user_id)
    with Session(engine) as session, session.begin():
        other = second_admin(session)
    barrier = Barrier(2)

    def one(actor):
        barrier.wait()
        try:
            reconcile(engine, actor, event, data.actor.user_id)
            return "ok"
        except ValueError as error:
            return getattr(error, "code", "error")

    with ThreadPoolExecutor(2) as pool:
        results = sorted(pool.map(one, [phase2_owner.principal, other]))
    assert results == ["evidence_consumed", "ok"]
    with Session(engine) as session, session.begin():
        cash = {w.source: w.posted_balance_rial for w in read_wallets(session, data.actor)}
        assert cash["cash"] == 40_100
        assert count(session, SmsCreditReconciliation) == 1
        assert session.execute(UNBALANCED).scalar() == 0
        # A reconciled credit can never later settle anything: the matcher sees it as spent.
        result = session.get(SmsProcessing, event)
        from flexvpn.models import SmsEvent

        evaluate(session, session.get(SmsEvent, event), result)
        assert result.outcome == "RECONCILED"
        assert count(session, AcceptedPayment) == 0


def test_database_keeps_one_effect_per_sms(engine, setup, data, sms_setup, phase2_owner):
    event = deliver_unmatched(engine, setup, sms_setup)
    reconcile(engine, phase2_owner.principal, event, data.actor.user_id)
    with Session(engine) as session:
        payment = None
        with pytest.raises(IntegrityError):
            with session.begin():
                session.add(SmsEvidenceConsumption(event_id=event, payment_id=payment))
                session.flush()
    other = deliver_unmatched(engine, setup, sms_setup, amount_rial=50_100)
    with Session(engine) as session:
        with pytest.raises(IntegrityError):
            with session.begin():
                # Neither effect named: refused by the single-effect check.
                session.add(SmsEvidenceConsumption(event_id=other))
                session.flush()
    with Session(engine) as session:
        with pytest.raises(Exception, match="append-only"):
            with session.begin():
                session.execute(text("DELETE FROM sms_credit_reconciliations"))
    # A reconciliation whose amount differs from its SMS is refused at commit by the trigger,
    # even with a balanced, posted journal and its own claim.
    from flexvpn.ledger import LineInput, create_entry, post_entry
    from flexvpn.payment_settlement import accounting_account

    with Session(engine) as session:
        with pytest.raises(Exception, match="Reconciled bank credit"):
            with session.begin():
                cash = next(
                    w for w in ensure_wallets(session, data.actor.user_id) if w.source == "cash"
                )
                entry = create_entry(
                    session,
                    description="forged",
                    lines=[
                        LineInput(
                            account_id=accounting_account(
                                session, f"bank.{setup.destination.hex}", "asset"
                            ),
                            side="debit",
                            amount_rials=1,
                        ),
                        LineInput(account_id=cash.account_id, side="credit", amount_rials=1),
                    ],
                )
                post_entry(session, entry.id)
                forged = SmsCreditReconciliation(
                    event_id=other,
                    user_id=data.actor.user_id,
                    destination_id=setup.destination,
                    amount_rial=1,
                    journal_entry_id=entry.id,
                    actor_admin_id=session.scalar(text("SELECT id FROM admins LIMIT 1")),
                    reason="forged reconciliation",
                )
                session.add(forged)
                session.flush()
                session.add(SmsEvidenceConsumption(event_id=other, reconciliation_id=forged.id))


def test_notes_are_append_only_and_filter_the_list(engine, setup, data, sms_setup, phase2_owner):
    owner = phase2_owner.principal
    first = deliver_unmatched(engine, setup, sms_setup)
    second = deliver_unmatched(engine, setup, sms_setup, amount_rial=50_100)
    with Session(engine) as session, session.begin():
        add_note(session, owner, first, NoteInput(note="Owner's personal transfer", reviewed=True))
    reconcile(engine, owner, second, data.actor.user_id, amount_rial=50_100)
    with Session(engine) as session, session.begin():

        def ids(status, **filters):
            items, _ = list_unmatched(
                session,
                owner,
                UnmatchedFilters(status=status, **filters),
                page=1,
                page_size=10,
            )
            return {item["event_id"] for item in items}

        assert ids("all") == {first, second}
        assert ids("reviewed") == {first}
        assert ids("reconciled") == {second}
        assert ids("open") == set()
        assert ids("all", amount_toman=5_010) == {second}
    with Session(engine) as session:
        with pytest.raises(Exception, match="append-only"):
            with session.begin():
                session.execute(text("UPDATE sms_credit_notes SET note = 'changed'"))


def test_unmatched_page_http_rbac_masking_and_reconcile(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    from fastapi.testclient import TestClient
    from test_admin_core import as_admin, key, make_admin

    from flexvpn.access import PermissionCode as P
    from flexvpn.api import create_app

    monkeypatch.setenv("FLEXVPN_ADMIN_SESSION_ORIGINS", '["https://admin.example.test"]')
    monkeypatch.setenv("FLEXVPN_PRIVATE_STORAGE_ROOT", str(setup.files.storage.root))
    event = deliver_unmatched(engine, setup, sms_setup)
    nobody, _ = make_admin(engine, [(P.PAYMENT_REVIEW_READ, "global")])
    with TestClient(create_app(), base_url="https://api.example.test") as browser:
        assert as_admin(browser, nobody).get("/admin/payments/unmatched-credits").status_code == 403
        as_admin(browser, phase2_owner)
        page = browser.get("/admin/payments/unmatched-credits?status=open").json()
        assert page["total"] == 1
        row = page["items"][0]
        assert row["number_masked"] == "•••• 0018" and row["amount_rial"] == 40_100
        assert "account" not in str(row) and "0000123456789" not in str(row)
        body_ = {
            "user_id": str(data.actor.user_id),
            "amount_rial": 40_100,
            "bank_verified": True,
            "reason": "Deposit found on the bank statement",
        }
        path = f"/admin/payments/unmatched-credits/{event}/reconcile"
        no_key = {k: v for k, v in key().items() if k != "Idempotency-Key"}
        assert browser.post(path, headers=no_key, json=body_).status_code == 400
        wrong = browser.post(path, headers=key(), json={**body_, "amount_rial": 40_000})
        assert (wrong.status_code, wrong.json()["detail"]) == (409, "amount_mismatch")
        assert browser.post(path, headers=key(), json=body_).status_code == 200
        again = browser.post(path, headers=key(), json=body_)
        assert (again.status_code, again.json()["detail"]) == (409, "evidence_consumed")
        note = browser.post(
            f"/admin/payments/unmatched-credits/{event}/notes",
            headers=key(),
            json={"note": "Credited after bank check", "reviewed": True},
        )
        assert note.status_code == 200
    with Session(engine) as session:
        assert count(session, SmsCreditReconciliation) == 1
