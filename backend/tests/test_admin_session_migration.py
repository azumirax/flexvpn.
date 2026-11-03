from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, select, text, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from flexvpn.admin_sessions import VerifiedAdminPrincipal, create_admin_session
from flexvpn.models import Admin, AdminAuditLog, AdminSession, User

pytestmark = pytest.mark.integration


def test_upgrade_from_merged_main_and_preserve_audit_on_downgrade(engine: Engine) -> None:
    config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    try:
        command.downgrade(config, "0002_identity_access_audit")
        with Session(engine) as session, session.begin():
            user = User()
            session.add(user)
            session.flush()
            # Written with the 0002 columns: the current model also maps later ones
            # (`removed_at`, 0040), which this revision does not have.
            admin_id = uuid4()
            session.execute(
                text("INSERT INTO admins (id, user_id) VALUES (:id, :user_id)"),
                {"id": admin_id, "user_id": user.id},
            )
            old_event = AdminAuditLog(
                actor_admin_id=admin_id,
                action="admin.created",
                target_type="admin",
                target_id=admin_id,
            )
            session.add(old_event)
        command.upgrade(config, "head")
        command.upgrade(config, "head")
        command.check(config)
        with Session(engine) as session, session.begin():
            issued = create_admin_session(
                session, verified_principal=VerifiedAdminPrincipal(admin_id), lifetime_seconds=3600
            )
            events = set(session.scalars(select(AdminAuditLog.id)))
            assert len(events) == 2
        db = inspect(engine)
        indexes = {index["name"] for index in db.get_indexes("admin_sessions")}
        assert {"ix_admin_sessions_admin_expiry", "ix_admin_sessions_expiry"} <= indexes
        constraints = {item["name"] for item in db.get_check_constraints("admin_sessions")}
        assert constraints == {
            "ck_admin_session_digest",
            "ck_admin_session_expiry",
            "ck_admin_session_revocation",
        }
        columns = {item["name"] for item in db.get_columns("admin_sessions")}
        assert columns == {
            "id",
            "admin_id",
            "credential_digest",
            "created_at",
            "expires_at",
            "revoked_at",
        }
        command.downgrade(config, "0002_identity_access_audit")
        assert "admin_sessions" not in inspect(engine).get_table_names()
        with Session(engine) as session:
            assert set(session.scalars(select(AdminAuditLog.id))) == events
            assert session.get(Admin, admin_id) is not None
        command.upgrade(config, "head")
        command.check(config)
        with Session(engine) as session:
            assert set(session.scalars(select(AdminAuditLog.id))) == events
            assert session.get(AdminSession, issued.principal.session_id) is None
        with engine.connect() as connection:
            assert (
                connection.scalar(
                    text("SELECT count(*) FROM pg_trigger WHERE tgname = 'admin_audit_append_only'")
                )
                == 1
            )
        with Session(engine) as session, pytest.raises(IntegrityError), session.begin():
            session.execute(update(AdminAuditLog).values(action="admin.updated"))
    finally:
        command.upgrade(config, "head")


@pytest.mark.parametrize(
    "invalid", ["unknown_admin", "digest", "duplicate", "expiry", "revoked", "null"]
)
def test_session_schema_constraints(engine: Engine, invalid: str) -> None:
    now = datetime.now(UTC)
    with Session(engine) as session, session.begin():
        user = User()
        session.add(user)
        session.flush()
        admin = Admin(user_id=user.id)
        session.add(admin)
        session.flush()
        admin_id = admin.id
        session.add(
            AdminSession(
                admin_id=admin_id,
                credential_digest="a" * 64,
                created_at=now,
                expires_at=now + timedelta(hours=1),
            )
        )
    with Session(engine) as session, pytest.raises(IntegrityError), session.begin():
        session.add(
            AdminSession(
                admin_id=uuid4() if invalid == "unknown_admin" else admin_id,
                credential_digest=(
                    "raw reusable secret"
                    if invalid == "digest"
                    else "a" * 64
                    if invalid == "duplicate"
                    else "b" * 64
                ),
                created_at=now,
                expires_at=None
                if invalid == "null"
                else now
                if invalid == "expiry"
                else now + timedelta(hours=1),
                revoked_at=now - timedelta(seconds=1) if invalid == "revoked" else None,
            )
        )
        session.flush()
