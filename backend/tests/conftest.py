import os
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine, make_url

from flexvpn.access import PermissionCode
from flexvpn.bootstrap import BootstrapConfig
from flexvpn.models import Base, Permission


class LowestChoice:
    """Deterministic stand-in for the random quote draw: always the cheapest candidate."""

    def choice(self, values: list[int]) -> int:
        return min(values)


@pytest.fixture(autouse=True)
def deterministic_quotes(monkeypatch: pytest.MonkeyPatch) -> None:
    # Quote randomness is tested explicitly with a seeded generator (test_payment_ownership);
    # everything else keeps reproducible amounts.
    from flexvpn import payments

    monkeypatch.setattr(payments, "QUOTE_RANDOM", LowestChoice())


@pytest.fixture
def bootstrap_config() -> BootstrapConfig:
    return BootstrapConfig(
        bot_token=SecretStr("123456:" + "synthetic_test_token_" * 2),
        owner_telegram_id=100000001,
        owner_username="test_owner",
        payment_url="https://pay.example.test",
        admin_url="https://admin.example.test",
    )


# Shared test database URL -> the head revision it was migrated to in this session.
_MIGRATED: dict[str, str | None] = {}


def _revision(db: Engine) -> str | None:
    with db.connect() as connection:
        return connection.execute(text("SELECT max(version_num) FROM alembic_version")).scalar()


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> Iterator[Engine]:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL integration tests")
    database = make_url(url).database
    if not database or not database.endswith("_test"):
        pytest.fail("Refusing destructive integration tests: database name must end in _test")
    migration_admin = None
    migration_database = None
    if request.path.name.endswith("_migration.py"):
        # Historical migrations use disposable isolated databases.
        migration_database = f"flexvpn_migration_{uuid4().hex}_test"
        migration_admin = create_engine(
            make_url(url).set(database="postgres"), isolation_level="AUTOCOMMIT"
        )
        with migration_admin.connect() as connection:
            connection.exec_driver_sql(f"CREATE DATABASE {migration_database}")
        url = make_url(url).set(database=migration_database).render_as_string(hide_password=False)
        monkeypatch.setenv("TEST_DATABASE_URL", url)
    monkeypatch.setenv("FLEXVPN_DATABASE_URL", url)
    db = create_engine(url)
    # A shared test database is migrated once per session (again only if a test moved its
    # revision); disposable migration databases are always migrated.
    if url not in _MIGRATED or _revision(db) != _MIGRATED[url]:
        command.upgrade(Config(str(Path(__file__).parents[1] / "alembic.ini")), "head")
        if migration_database is None:
            _MIGRATED[url] = _revision(db)
    with db.begin() as connection:
        # Truncating only the tables that hold rows keeps the per-test reset short.
        used = connection.execute(
            text(
                " UNION ALL ".join(
                    f"SELECT '{table.name}' WHERE EXISTS (SELECT FROM \"{table.name}\")"
                    for table in Base.metadata.sorted_tables
                )
            )
        ).scalars()
        tables = ", ".join(f'"{name}"' for name in used)
        if tables:
            connection.execute(text(f"TRUNCATE {tables} CASCADE"))
        connection.execute(
            Permission.__table__.insert(), [{"key": code.value} for code in PermissionCode]
        )
    try:
        yield db
    finally:
        db.dispose()
        if migration_admin is not None:
            with migration_admin.connect() as connection:
                connection.exec_driver_sql(f"DROP DATABASE {migration_database} WITH (FORCE)")
            migration_admin.dispose()


TEST_CLOCK_SCHEMA = "flexvpn_test_clock"
TEST_CLOCK_SQL = f"""
DROP SCHEMA IF EXISTS {TEST_CLOCK_SCHEMA} CASCADE;
CREATE SCHEMA {TEST_CLOCK_SCHEMA};
CREATE TABLE {TEST_CLOCK_SCHEMA}.state (id int PRIMARY KEY CHECK (id = 1), value timestamptz);
INSERT INTO {TEST_CLOCK_SCHEMA}.state VALUES (1, NULL);
CREATE FUNCTION {TEST_CLOCK_SCHEMA}.clock_timestamp() RETURNS timestamptz LANGUAGE sql VOLATILE AS
  $$ SELECT COALESCE((SELECT value FROM {TEST_CLOCK_SCHEMA}.state WHERE id = 1),
                     pg_catalog.clock_timestamp()) $$;
CREATE FUNCTION {TEST_CLOCK_SCHEMA}.statement_timestamp() RETURNS timestamptz LANGUAGE sql
  VOLATILE AS
  $$ SELECT COALESCE((SELECT value FROM {TEST_CLOCK_SCHEMA}.state WHERE id = 1),
                     pg_catalog.statement_timestamp()) $$;
CREATE FUNCTION {TEST_CLOCK_SCHEMA}.now() RETURNS timestamptz LANGUAGE sql VOLATILE AS
  $$ SELECT COALESCE((SELECT value FROM {TEST_CLOCK_SCHEMA}.state WHERE id = 1),
                     pg_catalog.now()) $$;
"""


FREEZE_AHEAD = timedelta(minutes=1)


class DbClock:
    """Frozen database time for payment-window tests (same idea as the benchmark ``Clock``).

    Connections of this test's engine resolve ``clock_timestamp()``, ``statement_timestamp()``
    and ``now()`` through a test-only schema placed before ``pg_catalog`` in their search_path,
    so application queries and the payment triggers read the same virtual time and nothing in
    the application is patched. Until the test calls ``freeze`` or ``advance`` the functions
    pass real time through. Once frozen, time moves only through ``advance``/``set``, never by
    itself: a slow runner cannot push a one-second window past its deadline. Use it for tests
    whose steps must happen inside a short window, not with SMS fixtures that stamp bank time
    from the wall clock.
    """

    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.value: datetime | None = None

    def freeze(self) -> datetime:
        """Stop database time a minute ahead of real time.

        Column defaults keep real time, so rows inserted while the clock is frozen must still
        look older than it (``updated_at >= created_at``); a minute covers any test step.
        """
        with self.engine.connect() as connection:
            current = connection.execute(text("SELECT pg_catalog.clock_timestamp()")).scalar_one()
        return self.set(current + FREEZE_AHEAD)

    def set(self, value: datetime) -> datetime:
        if self.value is not None and value < self.value:
            raise ValueError("The test clock only moves forward")
        self.value = value
        with self.engine.begin() as connection:
            connection.execute(
                text(f"UPDATE {TEST_CLOCK_SCHEMA}.state SET value = :value WHERE id = 1"),
                {"value": value},
            )
        return value

    def advance(self, seconds: float) -> datetime:
        current = self.value if self.value is not None else self.freeze()
        return self.set(current + timedelta(seconds=seconds))


@pytest.fixture
def db_clock(engine: Engine) -> Iterator[DbClock]:
    with engine.begin() as connection:
        connection.exec_driver_sql(TEST_CLOCK_SQL)

    def shadow(dbapi_connection, _record):  # type: ignore[no-untyped-def]
        cursor = dbapi_connection.cursor()
        cursor.execute(f"SET search_path TO {TEST_CLOCK_SCHEMA}, public, pg_catalog")
        cursor.close()
        dbapi_connection.commit()

    engine.dispose()
    event.listen(engine, "connect", shadow)
    try:
        yield DbClock(engine)
    finally:
        event.remove(engine, "connect", shadow)
        engine.dispose()
        with engine.begin() as connection:
            connection.exec_driver_sql(f"DROP SCHEMA IF EXISTS {TEST_CLOCK_SCHEMA} CASCADE")


@pytest.fixture
def historical_scopes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Schemas older than 0020 have no permission scope column: every grant is global."""
    from sqlalchemy import exists, literal, select

    from flexvpn import access
    from flexvpn.models import Admin, AdminRole, Installation, Role, RolePermission, User

    def historical_rows(session, admin_id, keys):
        owner = exists(select(Installation.id).where(Installation.owner_admin_id == Admin.id))
        query = (
            select(RolePermission.permission_key, literal("global"), Role.name, owner)
            .select_from(Admin)
            .join(User, User.id == Admin.user_id)
            .join(AdminRole, AdminRole.admin_id == Admin.id)
            .join(Role, Role.id == AdminRole.role_id)
            .join(RolePermission, RolePermission.role_id == Role.id)
            .where(Admin.id == admin_id, Admin.is_active.is_(True), User.is_active.is_(True))
        )
        if keys is not None:
            query = query.where(RolePermission.permission_key.in_(keys))
        return [
            (key, scope)
            for key, scope, name, installed in session.execute(query)
            if key != "*" or (name == "owner" and installed)
        ]

    monkeypatch.setattr(access, "_rows", historical_rows)


@pytest.fixture
def legacy_inventory_schema(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, historical_scopes: None
) -> None:
    """Seed pre-D.4 history without inventing stock history on a newer schema."""
    from sqlalchemy import true

    from flexvpn import catalog, inventory, paid_checkout, reseller_pricing

    assert engine.url.database and engine.url.database.startswith("flexvpn_migration_")
    command.downgrade(Config(str(Path(__file__).parents[1] / "alembic.ini")), "0012_gift_flows")
    # These hooks did not exist at 0012; all legacy financial behavior stays real.
    monkeypatch.setattr(inventory, "reserve", lambda *args, **kwargs: None)
    monkeypatch.setattr(inventory, "release", lambda *args, **kwargs: None)
    monkeypatch.setattr(reseller_pricing, "is_active_reseller", lambda *args, **kwargs: False)
    # 0012 predates the paid provider gate; only this disposable historical fixture opts out.
    monkeypatch.setattr(paid_checkout, "require_verification", lambda *args, **kwargs: None)
    monkeypatch.setattr(paid_checkout, "freeze_selection", lambda *args, **kwargs: None)
    # Historical 0012 catalogs predate provisioning-profile publication gates.
    monkeypatch.setattr(catalog, "_configured_version", lambda: true())

    # Current payment queries name payment_attempts.topup_id and outer-join wallet_topups (0024),
    # rank quotes by customer_payment_sessions (0024), record review reason times (0028) and
    # customer rejection reasons (0031).
    # The 0012 schema gets NULL/empty stand-ins, removed before the first real migration step.
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE payment_attempts ADD COLUMN topup_id uuid"))
        connection.execute(
            text("CREATE TABLE wallet_topups (id uuid PRIMARY KEY, user_id uuid, status text)")
        )
        connection.execute(
            text("CREATE TABLE customer_payment_sessions (id uuid PRIMARY KEY, attempt_id uuid)")
        )
        connection.execute(
            text("ALTER TABLE payment_reviews ADD COLUMN reason_seen_at jsonb DEFAULT '{}'")
        )
        connection.execute(text("ALTER TABLE payment_reviews ADD COLUMN customer_reason text"))
    shim = [True]

    def migrating(run):  # type: ignore[no-untyped-def]
        def wrapper(*args, **kwargs):  # type: ignore[no-untyped-def]
            if shim:
                shim.clear()
                with engine.begin() as connection:
                    connection.execute(text("ALTER TABLE payment_attempts DROP COLUMN topup_id"))
                    connection.execute(text("DROP TABLE wallet_topups"))
                    connection.execute(text("DROP TABLE customer_payment_sessions"))
                    connection.execute(
                        text("ALTER TABLE payment_reviews DROP COLUMN reason_seen_at")
                    )
                    connection.execute(
                        text("ALTER TABLE payment_reviews DROP COLUMN customer_reason")
                    )
            return run(*args, **kwargs)

        return wrapper

    monkeypatch.setattr(command, "upgrade", migrating(command.upgrade))
    monkeypatch.setattr(command, "downgrade", migrating(command.downgrade))


@pytest.fixture
def phase2_owner(engine: Engine, bootstrap_config: BootstrapConfig, tmp_path: Path):
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from flexvpn.admin_sessions import VerifiedAdminPrincipal, create_admin_session
    from flexvpn.bootstrap import install
    from flexvpn.models import Installation

    install(engine, bootstrap_config, tmp_path / "config.json")
    with Session(engine) as session, session.begin():
        owner_id = session.scalar(select(Installation.owner_admin_id))
        assert owner_id is not None
        return create_admin_session(
            session, verified_principal=VerifiedAdminPrincipal(owner_id), lifetime_seconds=3600
        )


@pytest.fixture
def phase2_browser(phase2_owner, monkeypatch: pytest.MonkeyPatch):
    from fastapi.testclient import TestClient

    from flexvpn.admin_auth import ADMIN_COOKIE
    from flexvpn.api import create_app

    monkeypatch.setenv("FLEXVPN_ADMIN_SESSION_ORIGINS", '["https://admin.example.test"]')
    with TestClient(create_app(), base_url="https://api.example.test") as client:
        client.cookies.set(ADMIN_COOKIE, phase2_owner.credential.get_secret_value())
        yield client
