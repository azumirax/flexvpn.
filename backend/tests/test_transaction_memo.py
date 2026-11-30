"""Issue #102: a read-only screen reuses repeated reads within one transaction only."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from sqlalchemy import event, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn.bootstrap import BootstrapConfig, install
from flexvpn.customer_controls import latest_configuration
from flexvpn.identity import VerifiedCustomerPrincipal, link_telegram_identity, require_customer
from flexvpn.models import Admin, CustomerBlock, CustomerConfiguration, CustomerControlEvent
from flexvpn.transaction_memo import display_reads

pytestmark = pytest.mark.integration


@contextmanager
def counted(engine: Engine) -> Iterator[list[str]]:
    statements: list[str] = []

    def record(_conn, _cursor, statement, *_args) -> None:  # type: ignore[no-untyped-def]
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", record)


def _setup(engine: Engine, config: BootstrapConfig, tmp_path: Path):  # type: ignore[no-untyped-def]
    install(engine, config, tmp_path / "bootstrap.json")
    with Session(engine) as session, session.begin():
        actor = VerifiedCustomerPrincipal(
            link_telegram_identity(session, telegram_id=9101, username="memo_user").user_id
        )
        admin_id = session.scalar(select(Admin.id))
    return actor, admin_id


def _block(engine: Engine, actor: VerifiedCustomerPrincipal, admin_id) -> None:  # type: ignore[no-untyped-def]
    with Session(engine) as session, session.begin():
        control = CustomerControlEvent(
            user_id=actor.user_id, actor_admin_id=admin_id, action="block", reason="t", details={}
        )
        session.add(control)
        session.flush()
        session.add(CustomerBlock(user_id=actor.user_id, blocked=True, event_id=control.id))


def _configure(engine: Engine, admin_id, value: str) -> None:  # type: ignore[no-untyped-def]
    with Session(engine) as session, session.begin():
        session.add(
            CustomerConfiguration(kind="brand", settings={"name": value}, actor_admin_id=admin_id)
        )


def test_outside_a_screen_every_call_reads_again(
    engine: Engine, bootstrap_config: BootstrapConfig, tmp_path: Path
) -> None:
    actor, _ = _setup(engine, bootstrap_config, tmp_path)
    with Session(engine) as session, session.begin(), counted(engine) as statements:
        for _ in range(3):
            require_customer(session, actor)
            latest_configuration(session, "brand")
    assert len(statements) == 3 * 3  # user, block and configuration reads each time


def test_a_screen_reads_once_per_transaction_until_it_writes(
    engine: Engine, bootstrap_config: BootstrapConfig, tmp_path: Path
) -> None:
    actor, admin_id = _setup(engine, bootstrap_config, tmp_path)
    _configure(engine, admin_id, "One")
    with Session(engine) as session, display_reads(session), counted(engine) as statements:
        for _ in range(3):
            assert require_customer(session, actor) == actor.user_id
            row = latest_configuration(session, "brand")
            assert row is not None and row.settings == {"name": "One"}
        assert len(statements) == 3  # once each, in the same transaction
        # Its own write (a flush) makes the next read go to the database again.
        session.add(
            CustomerConfiguration(kind="brand", settings={"name": "Two"}, actor_admin_id=admin_id)
        )
        session.flush()
        before = len(statements)
        row = latest_configuration(session, "brand")
        assert row is not None and row.settings == {"name": "Two"}
        assert len(statements) > before
        session.rollback()
        # A rollback ends the transaction: nothing survives into the next one.
        before = len(statements)
        row = latest_configuration(session, "brand")
        assert row is not None and row.settings == {"name": "One"}
        assert len(statements) == before + 1


def test_a_savepoint_rollback_forgets_reads_made_inside_it(
    engine: Engine, bootstrap_config: BootstrapConfig, tmp_path: Path
) -> None:
    _, admin_id = _setup(engine, bootstrap_config, tmp_path)
    _configure(engine, admin_id, "One")
    with Session(engine) as session, session.begin(), display_reads(session):
        nested = session.begin_nested()
        session.add(
            CustomerConfiguration(kind="brand", settings={"name": "Inner"}, actor_admin_id=admin_id)
        )
        session.flush()
        row = latest_configuration(session, "brand")
        assert row is not None and row.settings == {"name": "Inner"}
        nested.rollback()
        row = latest_configuration(session, "brand")
        assert row is not None and row.settings == {"name": "One"}


def test_the_next_screen_sees_a_block_and_a_refusal_is_never_reused(
    engine: Engine, bootstrap_config: BootstrapConfig, tmp_path: Path
) -> None:
    actor, admin_id = _setup(engine, bootstrap_config, tmp_path)
    with Session(engine) as session, display_reads(session):
        require_customer(session, actor)
    _block(engine, actor, admin_id)
    with Session(engine) as session, display_reads(session):
        with pytest.raises(PermissionError):
            require_customer(session, actor)
        with counted(engine) as statements, pytest.raises(PermissionError):
            require_customer(session, actor)
        assert statements  # the refusal was checked again, not remembered


def test_a_committed_setting_reaches_the_next_transaction_of_the_same_session(
    engine: Engine, bootstrap_config: BootstrapConfig, tmp_path: Path
) -> None:
    _, admin_id = _setup(engine, bootstrap_config, tmp_path)
    _configure(engine, admin_id, "One")
    with Session(engine) as session, display_reads(session):
        with session.begin():
            row = latest_configuration(session, "brand")
            assert row is not None and row.settings == {"name": "One"}
        _configure(engine, admin_id, "Two")
        with session.begin():
            row = latest_configuration(session, "brand")
            assert row is not None and row.settings == {"name": "Two"}
