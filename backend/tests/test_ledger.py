from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from flexvpn.ledger import (
    AccountClass,
    LineInput,
    create_account,
    create_entry,
    post_entry,
    read_entry,
    reverse_entry,
)
from flexvpn.models import JournalEntry, JournalLine, LedgerAccount


def accounts(session):
    return [
        create_account(session, code=code, name=code, classification=kind).id
        for code, kind in [("test.asset", AccountClass.ASSET), ("test.income", AccountClass.INCOME)]
    ]


def draft(session, ids, amount=100, credit=100, **kwargs):
    return create_entry(
        session,
        description="Synthetic journal",
        lines=[
            LineInput(account_id=ids[0], side="debit", amount_rials=amount),
            LineInput(account_id=ids[1], side="credit", amount_rials=credit),
        ],
        **kwargs,
    )


@pytest.mark.parametrize("value", [0, -1, 0.1, 10.0, True, "100", 2**63])
def test_money_strict_integer_rials(value):
    with pytest.raises(ValidationError):
        LineInput(account_id=uuid4(), side="debit", amount_rials=value)


@pytest.mark.parametrize(
    "field,value", [("code", "../bad"), ("name", " "), ("classification", "wallet")]
)
def test_account_database_constraints(engine, field, value):
    with pytest.raises(DBAPIError), Session(engine) as session, session.begin():
        data = dict(code="test.asset", name="Test", classification="asset")
        data[field] = value
        session.add(LedgerAccount(**data))
        session.flush()


def test_account_identity_and_unique_code(engine):
    with Session(engine) as session, session.begin():
        ids = accounts(session)
    for statement in [
        update(LedgerAccount).where(LedgerAccount.id == ids[0]).values(code="new.code"),
        update(LedgerAccount).where(LedgerAccount.id == ids[0]).values(classification="expense"),
        delete(LedgerAccount).where(LedgerAccount.id == ids[0]),
        LedgerAccount.__table__.insert().values(
            id=uuid4(), code="test.asset", name="Duplicate", classification="asset"
        ),
    ]:
        with pytest.raises(DBAPIError), Session(engine) as session, session.begin():
            session.execute(statement)


def test_balanced_post_and_history(engine):
    with Session(engine) as session, session.begin():
        ids = accounts(session)
        entry = draft(
            session, ids, amount=2**63 - 1, credit=2**63 - 1, business_reference="fixture:1"
        )
        post_entry(session, entry.id)
        entry_id = entry.id
    with Session(engine) as session:
        entry, lines = read_entry(session, entry_id)
        assert entry.status == "posted" and entry.posted_at >= entry.created_at
        assert entry.business_reference == "fixture:1"
        assert len(lines) == 2 and all(type(line.amount_rials) is int for line in lines)
        assert {line.amount_rials for line in lines} == {2**63 - 1}


@pytest.mark.parametrize("empty", [False, True])
def test_database_rejects_unbalanced_post_bypassing_service(engine, empty):
    with Session(engine) as session, session.begin():
        ids = accounts(session)
        entry = (
            create_entry(session, description="empty", lines=[])
            if empty
            else draft(session, ids, credit=99)
        )
        entry_id = entry.id
    with pytest.raises(DBAPIError), engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE journal_entries SET status='posted', posted_at=clock_timestamp() "
                "WHERE id=:id"
            ),
            {"id": entry_id},
        )
    with Session(engine) as session:
        assert session.get(JournalEntry, entry_id).status == "draft"
        assert session.get(JournalEntry, entry_id).posted_at is None


def test_direct_posted_insert_rejected(engine):
    with pytest.raises(DBAPIError), engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO journal_entries(id,description,status,posted_at) "
                "VALUES (:id,'bypass','posted',clock_timestamp())"
            ),
            {"id": uuid4()},
        )


def test_failed_post_rolls_back_new_financial_state(engine):
    with pytest.raises(ValueError), Session(engine) as session, session.begin():
        ids = accounts(session)
        post_entry(session, draft(session, ids, credit=1).id)
    with Session(engine) as session:
        for model in (LedgerAccount, JournalEntry, JournalLine):
            assert session.scalar(select(func.count()).select_from(model)) == 0


@pytest.mark.parametrize(
    "mutation",
    [
        "description",
        "business_reference",
        "status",
        "delete",
        "amount",
        "account",
        "line_delete",
        "line_insert",
        "line_move",
    ],
)
def test_posted_history_immutable(engine, mutation):
    with Session(engine) as session, session.begin():
        ids = accounts(session)
        entry_id = draft(session, ids).id
        post_entry(session, entry_id)
        line_id = session.scalar(select(JournalLine.id).where(JournalLine.entry_id == entry_id))
        other_id = create_entry(session, description="other", lines=[]).id
    changes = {
        "description": update(JournalEntry)
        .where(JournalEntry.id == entry_id)
        .values(description="changed"),
        "business_reference": update(JournalEntry)
        .where(JournalEntry.id == entry_id)
        .values(business_reference="changed"),
        "status": update(JournalEntry)
        .where(JournalEntry.id == entry_id)
        .values(status="draft", posted_at=None),
        "delete": delete(JournalEntry).where(JournalEntry.id == entry_id),
        "amount": update(JournalLine).where(JournalLine.id == line_id).values(amount_rials=200),
        "account": update(JournalLine).where(JournalLine.id == line_id).values(account_id=ids[0]),
        "line_delete": delete(JournalLine).where(JournalLine.id == line_id),
        "line_insert": JournalLine.__table__.insert().values(
            id=uuid4(), entry_id=entry_id, account_id=ids[0], side="debit", amount_rials=100
        ),
        "line_move": update(JournalLine).where(JournalLine.id == line_id).values(entry_id=other_id),
    }
    with pytest.raises(DBAPIError), Session(engine) as session, session.begin():
        session.execute(changes[mutation])


@pytest.mark.parametrize("side,amount", [("debit", 0), ("credit", -1), ("unknown", 1)])
def test_invalid_lines_rejected_by_database(engine, side, amount):
    with Session(engine) as session, session.begin():
        ids = accounts(session)
        entry_id = create_entry(session, description="draft", lines=[]).id
    with pytest.raises(DBAPIError), Session(engine) as session, session.begin():
        session.add(
            JournalLine(entry_id=entry_id, account_id=ids[0], side=side, amount_rials=amount)
        )
        session.flush()


def test_reversal_and_adjustment_preserve_original(engine):
    with Session(engine) as session, session.begin():
        ids = accounts(session)
        original = post_entry(session, draft(session, ids).id)
        reversal = reverse_entry(session, original.id, description="reversal")
        assert reversal.corrects_entry_id == original.id and reversal.status == "posted"
        adjustment = draft(
            session,
            ids,
            amount=10,
            credit=10,
            corrects_entry_id=original.id,
            correction_kind="adjustment",
        )
        post_entry(session, adjustment.id)
        assert original.status == "posted" and adjustment.corrects_entry_id == original.id
        original_id = original.id
    with pytest.raises(DBAPIError), Session(engine) as session, session.begin():
        reverse_entry(session, original_id, description="duplicate reversal")
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(JournalEntry)) == 3


def test_database_rejects_false_reversal(engine):
    with Session(engine) as session, session.begin():
        ids = accounts(session)
        original = post_entry(session, draft(session, ids).id).id
    with pytest.raises(DBAPIError), Session(engine) as session, session.begin():
        entry = draft(session, ids, corrects_entry_id=original, correction_kind="reversal")
        post_entry(session, entry.id)


@pytest.mark.parametrize("isolation", ["READ COMMITTED", "REPEATABLE READ"])
def test_concurrent_line_change_cannot_race_posting(engine, isolation):
    with Session(engine) as session, session.begin():
        ids = accounts(session)
        entry_id = draft(session, ids).id
    started, release = Event(), Event()

    def edit():
        with engine.begin() as c:
            c.execute(
                text(
                    "UPDATE journal_lines SET amount_rials=99 WHERE entry_id=:id AND side='credit'"
                ),
                {"id": entry_id},
            )
            started.set()
            assert release.wait(10)

    def post():
        with engine.connect().execution_options(isolation_level=isolation) as c, c.begin():
            c.execute(text("SELECT * FROM journal_entries WHERE id=:id"), {"id": entry_id})
            release.set()
            with pytest.raises(DBAPIError):
                c.execute(
                    text(
                        "UPDATE journal_entries SET status='posted',posted_at=clock_timestamp() "
                        "WHERE id=:id"
                    ),
                    {"id": entry_id},
                )

    with ThreadPoolExecutor(2) as pool:
        writer = pool.submit(edit)
        assert started.wait(10)
        poster = pool.submit(post)
        writer.result(timeout=15)
        poster.result(timeout=15)
    with Session(engine) as session:
        assert session.get(JournalEntry, entry_id).status == "draft"


def test_disabled_account_blocks_post_but_allows_reversal(engine):
    with Session(engine) as session, session.begin():
        ids = accounts(session)
        original_id = post_entry(session, draft(session, ids).id).id
        session.execute(
            update(LedgerAccount).where(LedgerAccount.id == ids[0]).values(enabled=False)
        )
    with pytest.raises(DBAPIError), Session(engine) as session, session.begin():
        post_entry(session, draft(session, ids).id)
    with Session(engine) as session, session.begin():
        assert (
            reverse_entry(session, original_id, description="correct disabled history").status
            == "posted"
        )


def test_correction_cannot_reference_unposted_draft(engine):
    with Session(engine) as session, session.begin():
        ids = accounts(session)
        original_id = draft(session, ids).id
    with pytest.raises(DBAPIError), Session(engine) as session, session.begin():
        post_entry(
            session,
            draft(session, ids, corrects_entry_id=original_id, correction_kind="adjustment").id,
        )


def test_posting_transaction_blocks_concurrent_line_mutation(engine):
    with Session(engine) as session, session.begin():
        ids = accounts(session)
        entry_id = draft(session, ids).id
    posting, attempted = Event(), Event()

    def post():
        with Session(engine) as session, session.begin():
            post_entry(session, entry_id)
            posting.set()
            assert attempted.wait(10)

    def edit():
        assert posting.wait(10)
        with pytest.raises(DBAPIError), engine.begin() as c:
            attempted.set()
            c.execute(
                text("UPDATE journal_lines SET amount_rials=99 WHERE entry_id=:id"),
                {"id": entry_id},
            )

    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(post), pool.submit(edit)]
        for future in futures:
            future.result(timeout=15)
    with Session(engine) as session:
        entry, lines = read_entry(session, entry_id)
        assert entry.status == "posted" and {line.amount_rials for line in lines} == {100}
