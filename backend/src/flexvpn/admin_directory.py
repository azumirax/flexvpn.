"""Admin, role and customer-assignment management with escalation and scope protection.

Every function authorizes against the live database state; hiding a control in the UI is not
authorization. Non-owner admins can only grant or manage authority they currently hold,
nobody can touch the installed owner, and stale concurrent edits fail instead of merging.
"""

from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import ColumnElement, Select, delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from flexvpn.access import (
    SCOPABLE,
    AdminAccess,
    PermissionCode,
    Scope,
    effective_access,
)
from flexvpn.admin_sessions import (
    AdminActor,
    AuthenticatedAdmin,
    require_admin_permission,
    require_admin_scope,
)
from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.models import (
    Admin,
    AdminRole,
    AdminSession,
    CustomerAssignment,
    CustomerBlock,
    Installation,
    Role,
    RolePermission,
    Subscription,
    TelegramIdentity,
    User,
)

OWNER_ROLE = "owner"
MAX_PAGE_SIZE = 50


class ManagementError(ValueError):
    """Stable, non-sensitive reason code surfaced to the operator UI."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class Stale(ManagementError):
    def __init__(self) -> None:
        super().__init__("stale")


class PermissionGrant(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    code: PermissionCode
    scope: Scope = Scope.GLOBAL


RoleName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


class RoleInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: RoleName
    permissions: list[PermissionGrant] = Field(max_length=len(PermissionCode))


class RoleUpdate(RoleInput):
    expected_version: int = Field(strict=True, ge=1)


class RoleStateInput(BaseModel):
    """Archive or restore a role (G4); the version the editor read guards against stale screens."""

    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(strict=True, ge=1)


class AdminCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    telegram_id: int = Field(strict=True, gt=0, le=2**63 - 1)
    user_id: UUID
    role_ids: list[UUID] = Field(default_factory=list, max_length=20)


class AdminRolesUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role_ids: list[UUID] = Field(max_length=20)
    expected_role_ids: list[UUID] = Field(max_length=20)


class IdentityView(BaseModel):
    user_id: UUID
    telegram_id: int
    username: str | None
    admin_id: UUID | None
    admin_active: bool | None
    # Issue #78 R11: a removed admin may be added again, with new roles only.
    admin_removed: bool = False


class RoleSummary(BaseModel):
    id: UUID
    name: str


class AdminSummary(BaseModel):
    id: UUID
    telegram_id: int
    username: str | None
    is_active: bool
    is_owner: bool
    roles: list[RoleSummary]
    removed_at: datetime | None = None


class GrantView(BaseModel):
    code: str
    scope: str


class AdminDetail(AdminSummary):
    created_at: datetime
    permissions: list[GrantView]
    assigned_customers: int


class RoleView(BaseModel):
    id: UUID
    name: str
    version: int
    is_system: bool
    permission_count: int
    admin_count: int
    archived_at: datetime | None


class RoleDetail(RoleView):
    permissions: list[GrantView]


class Page[T](BaseModel):
    items: list[T]
    page: int
    page_size: int
    total: int


def permission_registry() -> list[dict[str, object]]:
    return [{"code": code.value, "scopable": code in SCOPABLE} for code in PermissionCode]


def _owner_admin_id(session: Session) -> UUID | None:
    return session.scalar(select(Installation.owner_admin_id))


def _actor_access(session: Session, actor: AuthenticatedAdmin) -> AdminAccess:
    return effective_access(session, actor.admin_id)


def _holds(access: AdminAccess, grants: Iterable[tuple[str, str]]) -> bool:
    """True when the actor currently holds every grant at the same or a wider scope."""
    if access.is_owner:
        return True
    for code, scope in grants:
        if code == "*":
            return False
        have = access.scopes.get(PermissionCode(code))
        if have is None or (scope == Scope.GLOBAL and have is not Scope.GLOBAL):
            return False
    return True


def _role_grants(session: Session, role_ids: Sequence[UUID]) -> list[tuple[str, str]]:
    if not role_ids:
        return []
    return [
        (key, scope)
        for key, scope in session.execute(
            select(RolePermission.permission_key, RolePermission.scope).where(
                RolePermission.role_id.in_(role_ids)
            )
        )
    ]


def _admin_grants(session: Session, admin_id: UUID) -> list[tuple[str, str]]:
    return [
        (key, scope)
        for key, scope in session.execute(
            select(RolePermission.permission_key, RolePermission.scope)
            .join(AdminRole, AdminRole.role_id == RolePermission.role_id)
            .where(AdminRole.admin_id == admin_id)
        )
    ]


def _page_bounds(page: int, page_size: int) -> tuple[int, int]:
    return max(page, 1), min(max(page_size, 1), MAX_PAGE_SIZE)


def _roles_for(session: Session, admin_ids: Sequence[UUID]) -> dict[UUID, list[RoleSummary]]:
    result: dict[UUID, list[RoleSummary]] = {admin_id: [] for admin_id in admin_ids}
    if not admin_ids:
        return result
    for admin_id, role_id, name in session.execute(
        select(AdminRole.admin_id, Role.id, Role.name)
        .join(Role, Role.id == AdminRole.role_id)
        .where(AdminRole.admin_id.in_(admin_ids))
        .order_by(Role.name)
    ):
        result[admin_id].append(RoleSummary(id=role_id, name=name))
    return result


# ---------------------------------------------------------------- admins


def list_admins(
    session: Session,
    actor: AuthenticatedAdmin,
    *,
    page: int,
    page_size: int,
    telegram_id: int | None = None,
    state: str | None = None,
) -> Page[AdminSummary]:
    require_admin_permission(session, actor, PermissionCode.ADMINS_READ)
    page, page_size = _page_bounds(page, page_size)
    owner_id = _owner_admin_id(session)
    # Issue #78 R11: removed admins appear only with `state=removed`.
    where: list[ColumnElement[bool]] = [
        Admin.removed_at.is_not(None) if state == "removed" else Admin.removed_at.is_(None)
    ]
    if telegram_id is not None:
        where.append(TelegramIdentity.telegram_id == telegram_id)
    rows = session.execute(
        select(
            Admin.id,
            TelegramIdentity.telegram_id,
            TelegramIdentity.username,
            Admin.is_active,
            Admin.removed_at,
        )
        .join(TelegramIdentity, TelegramIdentity.user_id == Admin.user_id)
        .where(*where)
        .order_by(Admin.created_at, Admin.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    total = session.scalar(
        select(func.count())
        .select_from(Admin)
        .join(TelegramIdentity, TelegramIdentity.user_id == Admin.user_id)
        .where(*where)
    )
    roles = _roles_for(session, [row[0] for row in rows])
    return Page(
        items=[
            AdminSummary(
                id=admin_id,
                telegram_id=tid,
                username=username,
                is_active=active,
                is_owner=admin_id == owner_id,
                roles=roles[admin_id],
                removed_at=removed_at,
            )
            for admin_id, tid, username, active, removed_at in rows
        ],
        page=page,
        page_size=page_size,
        total=total or 0,
    )


def admin_detail(session: Session, actor: AuthenticatedAdmin, admin_id: UUID) -> AdminDetail:
    require_admin_permission(session, actor, PermissionCode.ADMINS_READ)
    row = session.execute(
        select(
            Admin.id,
            TelegramIdentity.telegram_id,
            TelegramIdentity.username,
            Admin.is_active,
            Admin.created_at,
            Admin.removed_at,
        )
        .join(TelegramIdentity, TelegramIdentity.user_id == Admin.user_id)
        .where(Admin.id == admin_id)
    ).one_or_none()
    if row is None:
        raise LookupError("Record not found")
    access = effective_access(session, admin_id)
    assigned = session.scalar(
        select(func.count())
        .select_from(CustomerAssignment)
        .where(CustomerAssignment.admin_id == admin_id)
    )
    return AdminDetail(
        id=row[0],
        telegram_id=row[1],
        username=row[2],
        is_active=row[3],
        is_owner=admin_id == _owner_admin_id(session),
        roles=_roles_for(session, [admin_id])[admin_id],
        created_at=row[4],
        permissions=[
            GrantView(code=code.value, scope=scope.value)
            for code, scope in sorted(access.scopes.items(), key=lambda item: item[0].value)
        ],
        assigned_customers=assigned or 0,
        removed_at=row[5],
    )


def resolve_identity(session: Session, actor: AuthenticatedAdmin, telegram_id: int) -> IdentityView:
    """Existing verified FlexVPN Telegram identities only; one is never created here."""
    require_admin_permission(session, actor, PermissionCode.ADMINS_MANAGE)
    row = session.execute(
        select(
            TelegramIdentity.user_id,
            TelegramIdentity.username,
            Admin.id,
            Admin.is_active,
            Admin.removed_at,
        )
        .outerjoin(Admin, Admin.user_id == TelegramIdentity.user_id)
        .where(TelegramIdentity.telegram_id == telegram_id)
    ).one_or_none()
    if row is None:
        raise LookupError("Telegram identity not found")
    return IdentityView(
        user_id=row[0],
        telegram_id=telegram_id,
        username=row[1],
        admin_id=row[2],
        admin_active=row[3],
        admin_removed=row[4] is not None,
    )


def _validated_roles(session: Session, role_ids: Sequence[UUID]) -> list[Role]:
    unique = list(dict.fromkeys(role_ids))
    # The row lock serializes an assignment with a concurrent archive of the same role (G4).
    roles = list(
        session.scalars(
            select(Role)
            .where(Role.id.in_(unique))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    if len(roles) != len(unique):
        raise LookupError("Role not found")
    if any(role.name == OWNER_ROLE for role in roles):
        raise ManagementError("owner_role_protected")
    if any(role.archived_at is not None for role in roles):
        raise ManagementError("role_archived")
    return roles


def create_admin(session: Session, actor: AuthenticatedAdmin, data: AdminCreate) -> UUID:
    require_admin_permission(session, actor, PermissionCode.ADMINS_MANAGE)
    access = _actor_access(session, actor)
    identity = session.execute(
        select(TelegramIdentity.user_id, User.is_active)
        .join(User, User.id == TelegramIdentity.user_id)
        .where(TelegramIdentity.telegram_id == data.telegram_id)
        .with_for_update(of=User)
    ).one_or_none()
    if identity is None or identity[0] != data.user_id:
        raise LookupError("Telegram identity not found")
    if not identity[1]:
        raise ManagementError("identity_inactive")
    roles = _validated_roles(session, data.role_ids)
    if not _holds(access, _role_grants(session, [role.id for role in roles])):
        raise ManagementError("exceeds_authority")
    removed = session.scalar(
        select(Admin)
        .where(Admin.user_id == data.user_id, Admin.removed_at.is_not(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if removed is not None:
        # Issue #78 R11: the removed row comes back with ONLY the roles chosen now; it held no
        # role, assignment or live session since its removal.
        removed.is_active, removed.removed_at = True, None
        admin = removed
        restored = True
    else:
        admin = Admin(user_id=data.user_id)
        session.add(admin)
        restored = False
    try:
        session.flush()
    except IntegrityError:
        raise ManagementError("already_admin") from None
    session.add_all(AdminRole(admin_id=admin.id, role_id=role.id) for role in roles)
    session.flush()
    record_admin_action(
        session,
        actor_admin_id=actor.admin_id,
        action=AuditAction.ADMIN_RESTORED if restored else AuditAction.ADMIN_CREATED,
        target_type=AuditTarget.ADMIN,
        target_id=admin.id,
    )
    if roles:
        record_admin_action(
            session,
            actor_admin_id=actor.admin_id,
            action=AuditAction.ADMIN_ROLES_CHANGED,
            target_type=AuditTarget.ADMIN,
            target_id=admin.id,
        )
    return admin.id


def _lock_manageable_admin(
    session: Session, actor: AuthenticatedAdmin, admin_id: UUID, *, allow_self: bool = False
) -> Admin:
    """Lock the target after the installed-owner, self and authority-dominance rules."""
    target = session.scalar(
        select(Admin)
        .where(Admin.id == admin_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if target is None:
        raise LookupError("Record not found")
    if admin_id == _owner_admin_id(session):
        raise ManagementError("owner_protected")
    if admin_id == actor.admin_id and not allow_self:
        raise ManagementError("self_change")
    if not _holds(_actor_access(session, actor), _admin_grants(session, admin_id)):
        raise ManagementError("exceeds_authority")
    return target


def set_admin_active(
    session: Session, actor: AuthenticatedAdmin, admin_id: UUID, *, active: bool
) -> None:
    require_admin_permission(session, actor, PermissionCode.ADMINS_MANAGE)
    target = _lock_manageable_admin(session, actor, admin_id)
    if target.removed_at is not None:
        # Re-adding through «افزودن ادمین» is the only way back, with new roles only.
        raise ManagementError("admin_removed")
    if target.is_active is active:
        return
    target.is_active = active
    if not active:
        # Sessions already fail when the admin is inactive; revoke them too so they stay dead
        # if the admin is reactivated later.
        session.execute(
            update(AdminSession)
            .where(AdminSession.admin_id == admin_id, AdminSession.revoked_at.is_(None))
            .values(revoked_at=datetime.now(UTC))
        )
    session.flush()
    record_admin_action(
        session,
        actor_admin_id=actor.admin_id,
        action=AuditAction.ADMIN_UPDATED,
        target_type=AuditTarget.ADMIN,
        target_id=admin_id,
    )


def set_admin_roles(
    session: Session, actor: AuthenticatedAdmin, admin_id: UUID, data: AdminRolesUpdate
) -> None:
    require_admin_permission(session, actor, PermissionCode.ADMINS_MANAGE)
    target = _lock_manageable_admin(session, actor, admin_id)
    if target.removed_at is not None:
        raise ManagementError("admin_removed")
    current = set(session.scalars(select(AdminRole.role_id).where(AdminRole.admin_id == target.id)))
    if current != set(data.expected_role_ids):
        raise Stale()
    wanted = set(data.role_ids)
    if wanted == current:
        return
    added = _validated_roles(session, list(wanted - current))
    if not _holds(_actor_access(session, actor), _role_grants(session, [r.id for r in added])):
        raise ManagementError("exceeds_authority")
    session.execute(
        delete(AdminRole).where(AdminRole.admin_id == target.id, AdminRole.role_id.not_in(wanted))
        if wanted
        else delete(AdminRole).where(AdminRole.admin_id == target.id)
    )
    session.add_all(AdminRole(admin_id=target.id, role_id=role.id) for role in added)
    session.flush()
    record_admin_action(
        session,
        actor_admin_id=actor.admin_id,
        action=AuditAction.ADMIN_ROLES_CHANGED,
        target_type=AuditTarget.ADMIN,
        target_id=target.id,
    )


# ----------------------------------------------------------------- roles


def list_roles(
    session: Session, actor: AuthenticatedAdmin, *, include_archived: bool = False
) -> list[RoleView]:
    require_admin_permission(session, actor, PermissionCode.ROLES_READ)
    permission_counts = (
        select(RolePermission.role_id, func.count().label("n"))
        .group_by(RolePermission.role_id)
        .subquery()
    )
    admin_counts = (
        select(AdminRole.role_id, func.count().label("n")).group_by(AdminRole.role_id).subquery()
    )
    query = (
        select(Role, permission_counts.c.n, admin_counts.c.n)
        .outerjoin(permission_counts, permission_counts.c.role_id == Role.id)
        .outerjoin(admin_counts, admin_counts.c.role_id == Role.id)
        .order_by(Role.name)
    )
    if not include_archived:
        query = query.where(Role.archived_at.is_(None))
    return [
        RoleView(
            id=role.id,
            name=role.name,
            version=role.version,
            is_system=role.name == OWNER_ROLE,
            permission_count=permissions or 0,
            admin_count=admins or 0,
            archived_at=role.archived_at,
        )
        for role, permissions, admins in session.execute(query)
    ]


def role_detail(session: Session, actor: AuthenticatedAdmin, role_id: UUID) -> RoleDetail:
    require_admin_permission(session, actor, PermissionCode.ROLES_READ)
    role = session.get(Role, role_id, populate_existing=True)
    if role is None:
        raise LookupError("Record not found")
    grants = sorted(_role_grants(session, [role.id]))
    admins = session.scalar(
        select(func.count()).select_from(AdminRole).where(AdminRole.role_id == role.id)
    )
    return RoleDetail(
        id=role.id,
        name=role.name,
        version=role.version,
        is_system=role.name == OWNER_ROLE,
        permission_count=len(grants),
        admin_count=admins or 0,
        archived_at=role.archived_at,
        permissions=[GrantView(code=code, scope=scope) for code, scope in grants],
    )


def _normalized_grants(data: RoleInput) -> dict[str, str]:
    grants: dict[str, str] = {}
    for grant in data.permissions:
        if grant.code.value in grants:
            raise ManagementError("duplicate_permission")
        if grant.scope is Scope.OWN and grant.code not in SCOPABLE:
            raise ManagementError("scope_not_applicable")
        grants[grant.code.value] = grant.scope.value
    return grants


def _checked_name(name: str) -> str:
    if name.casefold() == OWNER_ROLE:
        raise ManagementError("owner_role_protected")
    return name


def create_role(session: Session, actor: AuthenticatedAdmin, data: RoleInput) -> UUID:
    require_admin_permission(session, actor, PermissionCode.ROLES_MANAGE)
    grants = _normalized_grants(data)
    if not _holds(_actor_access(session, actor), grants.items()):
        raise ManagementError("exceeds_authority")
    role = Role(name=_checked_name(data.name))
    session.add(role)
    try:
        session.flush()
    except IntegrityError:
        raise ManagementError("name_taken") from None
    session.add_all(
        RolePermission(role_id=role.id, permission_key=code, scope=scope)
        for code, scope in grants.items()
    )
    session.flush()
    record_admin_action(
        session,
        actor_admin_id=actor.admin_id,
        action=AuditAction.ROLE_CREATED,
        target_type=AuditTarget.ROLE,
        target_id=role.id,
    )
    return role.id


def update_role(
    session: Session, actor: AuthenticatedAdmin, role_id: UUID, data: RoleUpdate
) -> int:
    require_admin_permission(session, actor, PermissionCode.ROLES_MANAGE)
    role = session.scalar(
        select(Role)
        .where(Role.id == role_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if role is None:
        raise LookupError("Record not found")
    if role.name == OWNER_ROLE:
        raise ManagementError("owner_role_protected")
    if role.version != data.expected_version:
        raise Stale()
    if role.archived_at is not None:
        raise ManagementError("role_archived")
    grants = _normalized_grants(data)
    existing = _role_grants(session, [role.id])
    access = _actor_access(session, actor)
    # A role can only be edited by someone who holds its current and its new authority, so a
    # role edit can neither smuggle in broader permissions nor widen scope indirectly.
    if not _holds(access, existing) or not _holds(access, grants.items()):
        raise ManagementError("exceeds_authority")
    role.name = _checked_name(data.name)
    session.execute(delete(RolePermission).where(RolePermission.role_id == role.id))
    session.add_all(
        RolePermission(role_id=role.id, permission_key=code, scope=scope)
        for code, scope in grants.items()
    )
    role.version += 1
    try:
        session.flush()
    except IntegrityError:
        raise ManagementError("name_taken") from None
    record_admin_action(
        session,
        actor_admin_id=actor.admin_id,
        action=AuditAction.ROLE_PERMISSIONS_CHANGED,
        target_type=AuditTarget.ROLE,
        target_id=role.id,
    )
    return role.version


def _lock_role_for_state_change(
    session: Session, actor: AuthenticatedAdmin, role_id: UUID, data: RoleStateInput
) -> Role:
    require_admin_permission(session, actor, PermissionCode.ROLES_MANAGE)
    role = session.scalar(
        select(Role)
        .where(Role.id == role_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if role is None:
        raise LookupError("Record not found")
    if role.name == OWNER_ROLE:
        raise ManagementError("owner_role_protected")
    if role.version != data.expected_version:
        raise Stale()
    # Same authority rule as an edit: nobody archives or restores a role broader than their own.
    if not _holds(_actor_access(session, actor), _role_grants(session, [role.id])):
        raise ManagementError("exceeds_authority")
    return role


def archive_role(
    session: Session, actor: AuthenticatedAdmin, role_id: UUID, data: RoleStateInput
) -> int:
    """Archive an unassigned role (G4). It is hidden from pickers and cannot be assigned."""
    role = _lock_role_for_state_change(session, actor, role_id, data)
    if role.archived_at is not None:
        raise ManagementError("already_archived")
    # The role lock is held: a concurrent assignment either committed before (counted here) or
    # waits and then sees the archive (`_validated_roles`, trigger 0034).
    if session.scalar(
        select(func.count()).select_from(AdminRole).where(AdminRole.role_id == role.id)
    ):
        raise ManagementError("role_assigned")
    role.archived_at = datetime.now(UTC)
    role.archived_by_admin_id = actor.admin_id
    role.version += 1
    session.flush()
    record_admin_action(
        session,
        actor_admin_id=actor.admin_id,
        action=AuditAction.ROLE_ARCHIVED,
        target_type=AuditTarget.ROLE,
        target_id=role.id,
    )
    return role.version


def restore_role(
    session: Session, actor: AuthenticatedAdmin, role_id: UUID, data: RoleStateInput
) -> int:
    """Restore an archived role with its name and grants unchanged (G4)."""
    role = _lock_role_for_state_change(session, actor, role_id, data)
    if role.archived_at is None:
        raise ManagementError("not_archived")
    role.archived_at = None
    role.archived_by_admin_id = None
    role.version += 1
    session.flush()
    record_admin_action(
        session,
        actor_admin_id=actor.admin_id,
        action=AuditAction.ROLE_RESTORED,
        target_type=AuditTarget.ROLE,
        target_id=role.id,
    )
    return role.version


# ------------------------------------------------------------- customers


class CustomerView(BaseModel):
    user_id: UUID
    telegram_id: int
    username: str | None
    created_at: datetime
    blocked: bool
    service_count: int
    assigned_admin_id: UUID | None
    assigned_admin_username: str | None


class AssignmentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    admin_id: UUID | None
    expected_admin_id: UUID | None


def _customer_query(scope_filter: ColumnElement[bool]) -> Select[Any]:
    assignee_admin = aliased(Admin)
    assignee_identity = aliased(TelegramIdentity)
    count = (
        select(func.count())
        .select_from(Subscription)
        .where(Subscription.user_id == User.id)
        .scalar_subquery()
    )
    return (
        select(
            User.id,
            TelegramIdentity.telegram_id,
            TelegramIdentity.username,
            User.created_at,
            func.coalesce(CustomerBlock.blocked, False),
            count,
            CustomerAssignment.admin_id,
            assignee_identity.username,
        )
        .join(TelegramIdentity, TelegramIdentity.user_id == User.id)
        .outerjoin(CustomerBlock, CustomerBlock.user_id == User.id)
        .outerjoin(CustomerAssignment, CustomerAssignment.user_id == User.id)
        .outerjoin(assignee_admin, assignee_admin.id == CustomerAssignment.admin_id)
        .outerjoin(assignee_identity, assignee_identity.user_id == assignee_admin.user_id)
        .where(scope_filter)
    )


def _customer_view(row: Any) -> CustomerView:
    uid, tid, username, created, blocked, services, assignee, assignee_name = row
    return CustomerView(
        user_id=uid,
        telegram_id=tid,
        username=username,
        created_at=created,
        blocked=bool(blocked),
        service_count=services,
        assigned_admin_id=assignee,
        assigned_admin_username=assignee_name,
    )


def list_customers(
    session: Session,
    actor: AuthenticatedAdmin,
    *,
    page: int,
    page_size: int,
    telegram_id: int | None = None,
    username: str | None = None,
    blocked: bool | None = None,
    assignment: str | None = None,
) -> Page[CustomerView]:
    scope = require_admin_scope(session, actor, PermissionCode.USERS_READ)
    page, page_size = _page_bounds(page, page_size)
    filters = []
    if telegram_id is not None:
        filters.append(TelegramIdentity.telegram_id == telegram_id)
    if username:
        filters.append(func.lower(TelegramIdentity.username) == username.lstrip("@").lower())
    if blocked is not None:
        filters.append(func.coalesce(CustomerBlock.blocked, False).is_(blocked))
    if assignment == "unassigned":
        filters.append(CustomerAssignment.user_id.is_(None))
    elif assignment == "assigned":
        filters.append(CustomerAssignment.user_id.is_not(None))
    query = _customer_query(scope.user_filter(User.id)).where(*filters)
    rows = session.execute(
        query.order_by(User.created_at.desc(), User.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    total = session.scalar(
        select(func.count())
        .select_from(User)
        .join(TelegramIdentity, TelegramIdentity.user_id == User.id)
        .outerjoin(CustomerBlock, CustomerBlock.user_id == User.id)
        .outerjoin(CustomerAssignment, CustomerAssignment.user_id == User.id)
        .where(scope.user_filter(User.id), *filters)
    )
    return Page(
        items=[_customer_view(row) for row in rows],
        page=page,
        page_size=page_size,
        total=total or 0,
    )


def customer_detail(session: Session, actor: AdminActor, user_id: UUID) -> CustomerView:
    scope = require_admin_scope(session, actor, PermissionCode.USERS_READ)
    row = session.execute(
        _customer_query(scope.user_filter(User.id)).where(User.id == user_id)
    ).one_or_none()
    if row is None:
        raise LookupError("Record not found")
    return _customer_view(row)


def resolve_customer(session: Session, actor: AdminActor, telegram_id: int) -> CustomerView:
    """Exact Telegram ID → customer, only inside the caller's scope."""
    scope = require_admin_scope(session, actor, PermissionCode.USERS_READ)
    row = session.execute(
        _customer_query(scope.user_filter(User.id)).where(
            TelegramIdentity.telegram_id == telegram_id
        )
    ).one_or_none()
    if row is None:
        raise LookupError("Record not found")
    return _customer_view(row)


def assign_customer(
    session: Session, actor: AuthenticatedAdmin, user_id: UUID, data: AssignmentInput
) -> None:
    """GLOBAL users.manage only: scoped admins can neither self-assign nor reassign."""
    require_admin_permission(session, actor, PermissionCode.USERS_MANAGE)
    if session.scalar(select(User.id).where(User.id == user_id).with_for_update()) is None:
        raise LookupError("Record not found")
    current = session.scalar(
        select(CustomerAssignment.admin_id).where(CustomerAssignment.user_id == user_id)
    )
    if current != data.expected_admin_id:
        raise Stale()
    if data.admin_id == current:
        return
    if data.admin_id is None:
        session.execute(delete(CustomerAssignment).where(CustomerAssignment.user_id == user_id))
    else:
        active = session.scalar(
            select(Admin.id)
            .join(User, User.id == Admin.user_id)
            .where(Admin.id == data.admin_id, Admin.is_active.is_(True), User.is_active.is_(True))
        )
        if active is None:
            raise ManagementError("assignee_unavailable")
        if current is None:
            session.add(
                CustomerAssignment(
                    user_id=user_id, admin_id=data.admin_id, assigned_by_admin_id=actor.admin_id
                )
            )
        else:
            session.execute(
                update(CustomerAssignment)
                .where(CustomerAssignment.user_id == user_id)
                .values(
                    admin_id=data.admin_id,
                    assigned_by_admin_id=actor.admin_id,
                    assigned_at=func.clock_timestamp(),
                )
            )
    session.flush()
    record_admin_action(
        session,
        actor_admin_id=actor.admin_id,
        action=AuditAction.CUSTOMER_ASSIGNED,
        target_type=AuditTarget.USER,
        target_id=user_id,
    )


# ------------------------------------------------- Issue #78 R11: remove an admin (spec §6.4)


def admin_removal_plan(session: Session, actor: AuthenticatedAdmin, admin_id: UUID) -> Any:
    """Always an archive (logical removal); blocked for the owner, oneself or a stronger admin."""
    from flexvpn.models import AdminSession, SupportTicket
    from flexvpn.removal import RemovalPlan, count

    require_admin_permission(session, actor, PermissionCode.ADMINS_MANAGE)
    target = session.get(Admin, admin_id)
    if target is None:
        raise LookupError("Record not found")
    now = session.scalar(select(func.clock_timestamp()))
    counts = {
        "roles": count(session, AdminRole, AdminRole.admin_id == admin_id),
        "customers": count(session, CustomerAssignment, CustomerAssignment.admin_id == admin_id),
        "open_tickets": count(
            session,
            SupportTicket,
            SupportTicket.assigned_admin_id == admin_id,
            SupportTicket.status == "open",
        ),
        "sessions": count(
            session,
            AdminSession,
            AdminSession.admin_id == admin_id,
            AdminSession.revoked_at.is_(None),
            AdminSession.expires_at > now,
        ),
    }
    blocker = None
    if admin_id == _owner_admin_id(session):
        blocker = "owner_protected"
    elif admin_id == actor.admin_id:
        blocker = "self_change"
    elif not _holds(_actor_access(session, actor), _admin_grants(session, admin_id)):
        blocker = "exceeds_authority"
    elif target.removed_at is not None:
        blocker = "already_archived"
    effects = ["access_revoked"]
    if counts["customers"]:
        effects.append("customers_released")
    if counts["open_tickets"]:
        effects.append("tickets_released")
    return RemovalPlan("archive", counts, tuple(effects), blocker)


def remove_admin(
    session: Session,
    actor: AuthenticatedAdmin,
    admin_id: UUID,
    *,
    expected_outcome: str,
    reason: str,
) -> str:
    """One transaction: deactivate, revoke every session, drop every role, release customers
    (each audited as `customer.assigned`) and open tickets (an `unassigned` event), mark removed.
    Nothing is physically deleted: sessions, proofs, audit and decisions reference the admin."""
    from flexvpn.models import AdminSession, SupportTicket
    from flexvpn.removal import check_expected, reason_text
    from flexvpn.support import _audit as ticket_audit
    from flexvpn.support import _event as ticket_event

    require_admin_permission(session, actor, PermissionCode.ADMINS_MANAGE)
    reason_text(reason)
    target = _lock_manageable_admin(session, actor, admin_id)
    if target.removed_at is not None:
        raise ManagementError("already_archived")
    check_expected(admin_removal_plan(session, actor, admin_id), expected_outcome)
    now = session.scalar(select(func.clock_timestamp()))
    assert isinstance(now, datetime)
    target.is_active = False
    session.execute(
        update(AdminSession)
        .where(AdminSession.admin_id == admin_id, AdminSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    session.execute(delete(AdminRole).where(AdminRole.admin_id == admin_id))
    released = list(
        session.scalars(
            select(CustomerAssignment.user_id)
            .where(CustomerAssignment.admin_id == admin_id)
            .order_by(CustomerAssignment.user_id)
            .with_for_update()
        )
    )
    session.execute(delete(CustomerAssignment).where(CustomerAssignment.admin_id == admin_id))
    for user_id in released:
        record_admin_action(
            session,
            actor_admin_id=actor.admin_id,
            action=AuditAction.CUSTOMER_ASSIGNED,
            target_type=AuditTarget.USER,
            target_id=user_id,
        )
    for ticket in session.scalars(
        select(SupportTicket)
        .where(SupportTicket.assigned_admin_id == admin_id, SupportTicket.status == "open")
        .order_by(SupportTicket.id)
        .with_for_update()
    ):
        ticket.assigned_admin_id, ticket.version = None, ticket.version + 1
        ticket_event(session, ticket, "unassigned", admin_id=actor.admin_id)
        ticket_audit(session, actor.admin_id, AuditAction.TICKET_ASSIGNED, ticket)
    session.flush()
    target.removed_at = now
    session.flush()
    record_admin_action(
        session,
        actor_admin_id=actor.admin_id,
        action=AuditAction.ADMIN_REMOVED,
        target_type=AuditTarget.ADMIN,
        target_id=admin_id,
    )
    return "archived"
