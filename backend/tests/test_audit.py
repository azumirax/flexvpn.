from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.models import Admin, AdminAuditLog, User

pytestmark = pytest.mark.integration


@pytest.fixture
def actor_id(engine: Engine) -> UUID:
    with Session(engine) as session, session.begin():
        user = User()
        session.add(user)
        session.flush()
        admin = Admin(user_id=user.id)
        session.add(admin)
        session.flush()
        return admin.id


def test_success_metadata_commits_and_failed_action_rolls_back(
    engine: Engine, actor_id: UUID
) -> None:
    correlation_id = uuid4()
    with Session(engine) as session, session.begin():
        event = record_admin_action(
            session,
            actor_admin_id=actor_id,
            action=AuditAction.ADMIN_UPDATED,
            target_type=AuditTarget.ADMIN,
            target_id=actor_id,
            correlation_id=correlation_id,
        )
        assert event.created_at.tzinfo is not None
    with Session(engine) as session, pytest.raises(RuntimeError), session.begin():
        admin = session.get(Admin, actor_id)
        assert admin is not None
        admin.is_active = False
        record_admin_action(
            session,
            actor_admin_id=actor_id,
            action=AuditAction.ADMIN_UPDATED,
            target_type=AuditTarget.ADMIN,
            target_id=actor_id,
        )
        raise RuntimeError("Synthetic action failure")
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(AdminAuditLog)) == 1
        event = session.scalar(select(AdminAuditLog))
        assert event is not None and event.correlation_id == correlation_id
        admin = session.get(Admin, actor_id)
        assert admin is not None and admin.is_active


@pytest.mark.parametrize("mutation", ["update", "delete", "delete_actor"])
def test_database_preserves_committed_audit_history(
    engine: Engine, actor_id: UUID, mutation: str
) -> None:
    with Session(engine) as session, session.begin():
        record_admin_action(
            session,
            actor_admin_id=actor_id,
            action=AuditAction.ADMIN_UPDATED,
            target_type=AuditTarget.ADMIN,
            target_id=actor_id,
        )
    with Session(engine) as session, pytest.raises(IntegrityError), session.begin():
        if mutation == "update":
            session.execute(update(AdminAuditLog).values(action="admin.created"))
        elif mutation == "delete":
            session.execute(delete(AdminAuditLog))
        else:
            session.execute(delete(Admin).where(Admin.id == actor_id))
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(AdminAuditLog)) == 1


@pytest.mark.parametrize("invalid", ["actor", "action", "target"])
def test_database_rejects_invalid_audit_references_and_codes(
    engine: Engine, actor_id: UUID, invalid: str
) -> None:
    with Session(engine) as session, pytest.raises(IntegrityError), session.begin():
        session.add(
            AdminAuditLog(
                actor_admin_id=uuid4() if invalid == "actor" else actor_id,
                action="raw request" if invalid == "action" else "admin.updated",
                target_type="unsupported" if invalid == "target" else "admin",
                target_id=actor_id,
            )
        )
        session.flush()


def test_writer_requires_transaction_and_registered_metadata(
    engine: Engine, actor_id: UUID
) -> None:
    with Session(engine) as session:
        with pytest.raises(ValueError, match="transaction"):
            record_admin_action(
                session,
                actor_admin_id=actor_id,
                action=AuditAction.ADMIN_UPDATED,
                target_type=AuditTarget.ADMIN,
                target_id=actor_id,
            )
        with session.begin(), pytest.raises(ValueError, match="registered"):
            record_admin_action(
                session,
                actor_admin_id=actor_id,
                action="raw request",  # type: ignore[arg-type]
                target_type=AuditTarget.ADMIN,
                target_id=actor_id,
            )
