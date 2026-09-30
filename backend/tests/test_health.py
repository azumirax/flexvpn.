from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from flexvpn.api import create_app
from flexvpn.schema import migration_heads


def test_liveness_independent_of_dependencies() -> None:
    with TestClient(create_app(probe=lambda: {"database": False, "redis": False})) as client:
        assert client.get("/health/live").json() == {"status": "ok"}
        assert client.get("/health/ready").status_code == 503


@pytest.mark.integration
def test_readiness_checks_actual_database_schema_and_redis(engine: Engine) -> None:
    original_heads = migration_heads()
    with TestClient(create_app()) as client:
        response = client.get("/health/ready")
        assert response.status_code == 200
        assert response.json()["checks"] == {"database": True, "schema": True, "redis": True}
        with engine.begin() as connection:
            connection.execute(text("UPDATE alembic_version SET version_num = 'unexpected'"))
        try:
            response = client.get("/health/ready")
            assert response.status_code == 503
            assert response.json()["checks"]["schema"] is False
        finally:
            with engine.begin() as connection:
                connection.execute(text("DELETE FROM alembic_version"))
                for head in original_heads:
                    connection.execute(
                        text("INSERT INTO alembic_version (version_num) VALUES (:head)"),
                        {"head": head},
                    )


@pytest.mark.integration
def test_missing_redis_fails_readiness_without_leaking_url(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FLEXVPN_REDIS_URL", "redis://secret:do-not-leak@127.0.0.1:1/0")
    with TestClient(create_app()) as client:
        response = client.get("/health/ready")
        assert response.status_code == 503
        assert response.json()["checks"]["redis"] is False
        assert "do-not-leak" not in response.text


@pytest.mark.integration
def test_readiness_follows_a_new_migration_head(
    engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    versions = tmp_path / "versions"
    versions.mkdir()
    (versions / "test_head.py").write_text("revision = 'future_test_head'\ndown_revision = None\n")
    original_heads = migration_heads()
    expected = migration_heads(str(tmp_path))
    assert expected == frozenset({"future_test_head"})
    monkeypatch.setattr("flexvpn.api.migration_heads", lambda: expected)
    try:
        with TestClient(create_app()) as client:
            assert client.get("/health/ready").status_code == 503
            with engine.begin() as connection:
                connection.execute(text("DELETE FROM alembic_version"))
                connection.execute(
                    text("INSERT INTO alembic_version (version_num) VALUES ('future_test_head')")
                )
            assert client.get("/health/ready").status_code == 200
    finally:
        with engine.begin() as connection:
            connection.execute(text("DELETE FROM alembic_version"))
            for head in original_heads:
                connection.execute(
                    text("INSERT INTO alembic_version (version_num) VALUES (:head)"), {"head": head}
                )
