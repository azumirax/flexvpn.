from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from flexvpn.access import PermissionCode, PermissionDenied, has_permission, require_permission
from flexvpn.bootstrap import BootstrapConfig, install
from flexvpn.models import Admin, AdminRole, Installation, Permission, Role, RolePermission, User

pytestmark = pytest.mark.integration


def create_admin(session: Session) -> Admin:
    user = User()
    session.add(user)
    session.flush()
    admin = Admin(user_id=user.id)
    session.add(admin)
    session.flush()
    return admin


def grant(session: Session, admin: Admin, name: str, *permissions: PermissionCode | str) -> Role:
    role = Role(name=name)
    session.add(role)
    session.flush()
    session.add(AdminRole(admin_id=admin.id, role_id=role.id))
    session.add_all([RolePermission(role_id=role.id, permission_key=code) for code in permissions])
    session.flush()
    return role


def test_granular_read_manage_union_and_live_revocation(engine: Engine) -> None:
    with Session(engine) as session, session.begin():
        admin = create_admin(session)
        reader = grant(session, admin, "reader", PermissionCode.USERS_READ)
        grant(session, admin, "auditor", PermissionCode.AUDIT_READ)
        assert has_permission(session, admin.id, PermissionCode.USERS_READ)
        assert has_permission(session, admin.id, PermissionCode.AUDIT_READ)
        for denied in (PermissionCode.USERS_MANAGE, PermissionCode.ADMINS_MANAGE, "typo", "*"):
            with pytest.raises(PermissionDenied):
                require_permission(session, admin.id, denied)
        session.execute(delete(AdminRole).where(AdminRole.role_id == reader.id))
        assert not has_permission(session, admin.id, PermissionCode.USERS_READ)
        session.execute(delete(RolePermission).where(RolePermission.permission_key == "audit.read"))
        assert not has_permission(session, admin.id, PermissionCode.AUDIT_READ)
        assert not has_permission(session, uuid4(), PermissionCode.USERS_READ)


@pytest.mark.parametrize("disabled", ["user", "admin"])
def test_inactive_user_or_admin_denies_access(engine: Engine, disabled: str) -> None:
    with Session(engine) as session, session.begin():
        admin = create_admin(session)
        grant(session, admin, "reader", PermissionCode.USERS_READ)
        if disabled == "admin":
            admin.is_active = False
        else:
            user = session.get(User, admin.user_id)
            assert user is not None
            user.is_active = False
        assert not has_permission(session, admin.id, PermissionCode.USERS_READ)


def test_owner_wildcard_requires_installed_owner_and_known_permission(
    engine: Engine, bootstrap_config: BootstrapConfig, tmp_path: Path
) -> None:
    install(engine, bootstrap_config, tmp_path / "bootstrap.json")
    with Session(engine) as session, session.begin():
        installation = session.get(Installation, 1)
        assert installation is not None
        for code in PermissionCode:
            require_permission(session, installation.owner_admin_id, code)
        assert not has_permission(session, installation.owner_admin_id, "future.typo")
        owner_role = session.scalar(select(Role).where(Role.name == "owner"))
        assert owner_role is not None
        other = create_admin(session)
        session.add(AdminRole(admin_id=other.id, role_id=owner_role.id))
        assert not has_permission(session, other.id, PermissionCode.ADMINS_MANAGE)
        third = create_admin(session)
        grant(session, third, "ordinary", "*")
        assert not has_permission(session, third.id, PermissionCode.ADMINS_MANAGE)
        session.execute(delete(RolePermission).where(RolePermission.role_id == owner_role.id))
        assert not has_permission(
            session, installation.owner_admin_id, PermissionCode.ADMINS_MANAGE
        )


def test_database_rejects_duplicate_membership_grant_and_unknown_permission(engine: Engine) -> None:
    with Session(engine) as session, session.begin():
        admin = create_admin(session)
        role = grant(session, admin, "reader", PermissionCode.USERS_READ)
        admin_id, role_id = admin.id, role.id
    invalid = [
        AdminRole(admin_id=admin_id, role_id=role_id),
        RolePermission(role_id=role_id, permission_key="users.read"),
        RolePermission(role_id=role_id, permission_key="unknown"),
        Admin(user_id=uuid4()),
    ]
    for record in invalid:
        with Session(engine) as session, pytest.raises(IntegrityError), session.begin():
            session.add(record)
            session.flush()


def test_catalog_and_owner_star_remain_separate(engine: Engine) -> None:
    with Session(engine) as session:
        assert set(session.scalars(select(Permission.key))) == set(PermissionCode)
        assert not has_permission(session, UUID(int=0), "users.read")


def test_revocation_from_another_session_is_seen_without_cached_grants(engine: Engine) -> None:
    with Session(engine) as session, session.begin():
        admin = create_admin(session)
        role = grant(session, admin, "reader", PermissionCode.USERS_READ)
        admin_id, role_id = admin.id, role.id
    with Session(engine) as reader, reader.begin():
        assert has_permission(reader, admin_id, PermissionCode.USERS_READ)
        with Session(engine) as writer, writer.begin():
            writer.execute(delete(AdminRole).where(AdminRole.role_id == role_id))
        assert not has_permission(reader, admin_id, PermissionCode.USERS_READ)
