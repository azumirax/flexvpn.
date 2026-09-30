import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url

from flexvpn.access import PermissionCode
from flexvpn.bootstrap import BootstrapConfig
from flexvpn.models import Base, Permission


@pytest.fixture
def bootstrap_config() -> BootstrapConfig:
    return BootstrapConfig(
        bot_token=SecretStr("123456:" + "synthetic_test_token_" * 2),
        owner_telegram_id=100000001,
        owner_username="test_owner",
        payment_url="https://pay.example.test",
        admin_url="https://admin.example.test",
    )


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL integration tests")
    database = make_url(url).database
    if not database or not database.endswith("_test"):
        pytest.fail("Refusing destructive integration tests: database name must end in _test")
    monkeypatch.setenv("FLEXVPN_DATABASE_URL", url)
    command.upgrade(Config(str(Path(__file__).parents[1] / "alembic.ini")), "head")
    db = create_engine(url)
    with db.begin() as connection:
        tables = ", ".join(f'"{table.name}"' for table in Base.metadata.sorted_tables)
        connection.execute(text(f"TRUNCATE {tables} CASCADE"))
        connection.execute(
            Permission.__table__.insert(), [{"key": code.value} for code in PermissionCode]
        )
    yield db
    db.dispose()
