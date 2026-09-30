from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from aiogram.types import User as TelegramUser
from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from flexvpn.bootstrap import BootstrapConfig, install
from flexvpn.identity import link_telegram_identity, link_telegram_user
from flexvpn.models import Admin, AdminAuditLog, TelegramIdentity, User

pytestmark = pytest.mark.integration


def test_username_is_optional_mutable_metadata_not_an_identity(engine: Engine) -> None:
    with Session(engine) as session, session.begin():
        first = link_telegram_user(
            session, TelegramUser(id=101, is_bot=False, first_name="Synthetic", username="old_name")
        )
        user_id = first.user_id
        user = session.get(User, user_id)
        assert user is not None and user.created_at.tzinfo is not None and user.is_active
        user.is_active = False
    with Session(engine) as session, session.begin():
        same = link_telegram_identity(session, telegram_id=101, username="new_name")
        other = link_telegram_identity(session, telegram_id=102, username="new_name")
        assert same.user_id == user_id and same.username == "new_name"
        assert other.user_id != user_id
        user = session.get(User, user_id)
        assert user is not None and not user.is_active  # Linking does not unblock users.
        assert link_telegram_identity(session, telegram_id=101).username is None
        assert session.scalar(select(func.count()).select_from(User)) == 2


def test_concurrent_linking_creates_one_user_without_orphans(engine: Engine) -> None:
    def link(_: int) -> object:
        with Session(engine) as session, session.begin():
            return link_telegram_identity(session, telegram_id=201).user_id

    with ThreadPoolExecutor(max_workers=8) as pool:
        ids = list(pool.map(link, range(16)))
    assert len(set(ids)) == 1
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(User)) == 1
        assert session.scalar(select(func.count()).select_from(TelegramIdentity)) == 1


@pytest.mark.parametrize("telegram_id", [0, -1, True, 2**63, "101"])
def test_invalid_numeric_ids_leave_no_records(engine: Engine, telegram_id: object) -> None:
    with Session(engine) as session, session.begin(), pytest.raises(ValueError):
        link_telegram_identity(session, telegram_id=telegram_id)  # type: ignore[arg-type]
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(User)) == 0


def test_requires_transaction_and_rejects_bot_and_invalid_username(engine: Engine) -> None:
    with Session(engine) as session:
        with pytest.raises(ValueError, match="transaction"):
            link_telegram_identity(session, telegram_id=301)
        with session.begin():
            with pytest.raises(ValueError, match="Bot accounts"):
                link_telegram_user(session, TelegramUser(id=301, is_bot=True, first_name="Bot"))
            with pytest.raises(ValueError, match="username"):
                link_telegram_identity(session, telegram_id=301, username="invalid username")


def test_identity_creation_and_refresh_roll_back(engine: Engine) -> None:
    with Session(engine) as session, session.begin():
        link_telegram_identity(session, telegram_id=401, username="original")
    with Session(engine) as session, pytest.raises(RuntimeError), session.begin():
        link_telegram_identity(session, telegram_id=401, username="changed")
        link_telegram_identity(session, telegram_id=402)
        raise RuntimeError("Synthetic failure")
    with Session(engine) as session:
        identity = session.get(TelegramIdentity, 401)
        assert identity is not None and identity.username == "original"
        assert session.scalar(select(func.count()).select_from(User)) == 1


def test_installer_reuses_linked_owner_and_audits_once(
    engine: Engine, bootstrap_config: BootstrapConfig, tmp_path: Path
) -> None:
    with Session(engine) as session, session.begin():
        owner_user = link_telegram_identity(
            session, telegram_id=bootstrap_config.owner_telegram_id
        ).user_id
    path = tmp_path / "bootstrap.json"
    assert install(engine, bootstrap_config, path)
    assert not install(engine, bootstrap_config, path)
    with Session(engine) as session:
        admin = session.scalar(select(Admin))
        assert admin is not None and admin.user_id == owner_user and admin.is_active
        assert session.scalar(select(func.count()).select_from(User)) == 1
        audit = session.scalar(select(AdminAuditLog))
        assert audit is not None and audit.actor_admin_id == admin.id
        assert audit.action == "owner.initialized" and audit.target_id == admin.id
        assert session.scalar(select(func.count()).select_from(AdminAuditLog)) == 1


def test_database_rejects_negative_ids_and_second_identity_for_same_user(engine: Engine) -> None:
    with Session(engine) as session, session.begin():
        user_id = link_telegram_identity(session, telegram_id=501).user_id
    for telegram_id in (-1, 502):
        with Session(engine) as session, pytest.raises(IntegrityError), session.begin():
            identity_user = user_id
            if telegram_id < 0:
                user = User()
                session.add(user)
                session.flush()
                identity_user = user.id
            session.add(TelegramIdentity(telegram_id=telegram_id, user_id=identity_user))
            session.flush()


def test_installer_does_not_reactivate_disabled_owner_identity(
    engine: Engine, bootstrap_config: BootstrapConfig, tmp_path: Path
) -> None:
    with Session(engine) as session, session.begin():
        identity = link_telegram_identity(session, telegram_id=bootstrap_config.owner_telegram_id)
        user = session.get(User, identity.user_id)
        assert user is not None
        user.is_active = False
    with pytest.raises(ValueError, match="inactive"):
        install(engine, bootstrap_config, tmp_path / "bootstrap.json")
    with Session(engine) as session:
        assert session.scalar(select(Admin)) is None
        assert session.scalar(select(AdminAuditLog)) is None
