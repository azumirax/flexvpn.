"""Internal RBAC checks; an admin UUID is not a login credential."""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from sqlalchemy import ColumnElement, exists, or_, select, true
from sqlalchemy.orm import QueryableAttribute, Session

from flexvpn.models import (
    Admin,
    AdminRole,
    CustomerAssignment,
    Installation,
    Role,
    RolePermission,
    User,
)


class PermissionCode(StrEnum):
    BOT_APPEARANCE_MANAGE = "bot_appearance.manage"
    AUTO_RENEW_READ = "auto_renew.read"
    AUTO_RENEW_MANAGE = "auto_renew.manage"
    INVENTORY_READ = "inventory.read"
    INVENTORY_MANAGE = "inventory.manage"
    NOTIFICATION_SETTINGS_READ = "notification_settings.read"
    NOTIFICATION_SETTINGS_MANAGE = "notification_settings.manage"
    GIFTS_READ = "gifts.read"
    REFUNDS_READ = "refunds.read"
    REFUNDS_REVIEW = "refunds.review"
    REFUNDS_PAYOUT = "refunds.payout"
    REFUNDS_POLICY_MANAGE = "refunds.policy.manage"
    DISCOUNTS_READ = "discounts.read"
    DISCOUNTS_MANAGE = "discounts.manage"
    PROMOTIONAL_READ = "promotional.read"
    PROMOTIONAL_GRANT = "promotional.grant"
    REFERRAL_READ = "referral.read"
    REFERRAL_MANAGE = "referral.manage"
    WALLET_ADMIN_READ = "wallet_admin.read"
    WALLET_ADMIN_ADJUST = "wallet_admin.adjust"
    USERS_BLOCK = "users.block"
    BROADCASTS_MANAGE = "broadcasts.manage"
    CHANNELS_MANAGE = "channels.manage"
    GUIDES_MANAGE = "guides.manage"
    SUPPORT_MANAGE = "support.manage"
    SUPPORT_TICKETS_READ = "support_tickets.read"
    SUPPORT_TICKETS_MANAGE = "support_tickets.manage"

    ORDERS_READ = "orders.read"
    RESELLERS_READ = "resellers.read"
    RESELLERS_MANAGE = "resellers.manage"
    PAYMENT_REVIEW_READ = "payment_review.read"
    PAYMENT_ACCEPT = "payment_review.accept"
    PAYMENT_REJECT = "payment_review.reject"
    PAYMENT_CASH_CREDIT = "payment_review.cash_credit"
    SMS_READ = "sms.read"
    SMS_MANAGE = "sms.manage"
    PARSERS_MANAGE = "parsers.manage"
    PAYMENTS_MANAGE = "payments.manage"
    USERS_READ = "users.read"
    USERS_MANAGE = "users.manage"
    ADMINS_READ = "admins.read"
    ADMINS_MANAGE = "admins.manage"
    ROLES_READ = "roles.read"
    ROLES_MANAGE = "roles.manage"
    AUDIT_READ = "audit.read"
    CATALOG_READ = "catalog.read"
    CATALOG_MANAGE = "catalog.manage"
    PRICING_READ = "pricing.read"
    PRICING_MANAGE = "pricing.manage"
    SUBSCRIPTIONS_READ = "subscriptions.read"
    SUBSCRIPTIONS_MANAGE = "subscriptions.manage"
    # Free (no order, no wallet) manual service from the Telegram quick panel; never implied
    # by subscriptions.manage or by being an admin.
    SUBSCRIPTIONS_MANUAL_FREE = "subscriptions.manual_free"
    TRIALS_READ = "trials.read"
    TRIALS_MANAGE = "trials.manage"
    PROVIDERS_READ = "providers.read"
    PROVIDERS_MANAGE = "providers.manage"
    # Phase 5-B3. Financial aggregates are never implied by orders/users/support grants.
    BUSINESS_DASHBOARD_READ = "business_dashboard.read"
    REPORTS_EXPORT = "reports.export"
    BACKUPS_READ = "backups.read"
    BACKUPS_MANAGE = "backups.manage"
    BACKUPS_RESTORE = "backups.restore"
    MAINTENANCE_MANAGE = "maintenance.manage"
    CONTENT_MANAGE = "content.manage"
    # Phase 6: wallet top-up, top-up bonus and transfer settings (not wallet balance actions).
    WALLET_SETTINGS_MANAGE = "wallet_settings.manage"
    # P5 Part 3: per-installation commercial brand. Telegram profile sync is owner-only on top.
    BRANDING_MANAGE = "branding.manage"


class PermissionDenied(Exception):
    pass


class Scope(StrEnum):
    GLOBAL = "global"
    OWN = "own"


# Only these permissions have object-level enforcement (customer-owned resources). An OWN grant
# on any other permission is never effective, so unscoped code paths cannot be widened by it.
SCOPABLE = frozenset(
    {
        PermissionCode.USERS_READ,
        PermissionCode.USERS_BLOCK,
        PermissionCode.SUBSCRIPTIONS_READ,
        PermissionCode.SUBSCRIPTIONS_MANAGE,
        PermissionCode.SUBSCRIPTIONS_MANUAL_FREE,
    }
)


def _rows(session: Session, admin_id: UUID, keys: tuple[str, ...] | None) -> list[tuple[str, str]]:
    """(permission_key, scope) for grants that count: wildcard only for the installed owner."""
    owner = exists(select(Installation.id).where(Installation.owner_admin_id == Admin.id))
    query = (
        select(RolePermission.permission_key, RolePermission.scope, Role.name, owner)
        .select_from(Admin)
        .join(User, User.id == Admin.user_id)
        .join(AdminRole, AdminRole.admin_id == Admin.id)
        .join(Role, Role.id == AdminRole.role_id)
        .join(RolePermission, RolePermission.role_id == Role.id)
        .where(Admin.id == admin_id, Admin.is_active.is_(True), User.is_active.is_(True))
    )
    if keys is not None:
        query = query.where(RolePermission.permission_key.in_(keys))
    result: list[tuple[str, str]] = []
    for key, scope, role_name, installed_owner in session.execute(query):
        if key == "*":
            if role_name == "owner" and installed_owner and scope == Scope.GLOBAL:
                result.append(("*", Scope.GLOBAL))
        else:
            result.append((key, scope))
    return result


def _best(rows: list[tuple[str, str]], permission: PermissionCode) -> Scope | None:
    scopes = {scope for key, scope in rows if key in {permission, "*"}}
    if Scope.GLOBAL in scopes:
        return Scope.GLOBAL
    if Scope.OWN in scopes and permission in SCOPABLE:
        return Scope.OWN
    return None  # unknown or malformed scope values fail closed


def permission_scope(
    session: Session, admin_id: UUID, permission: PermissionCode | str
) -> Scope | None:
    """Widest effective scope across assigned roles (GLOBAL beats OWN); None means denied.

    Known permission codes only: a misspelling must not succeed even for the owner.
    """
    if permission not in PermissionCode:
        return None
    code = PermissionCode(permission)
    return _best(_rows(session, admin_id, (code.value, "*")), code)


def has_permission(session: Session, admin_id: UUID, permission: PermissionCode | str) -> bool:
    """Fresh database check for an unscoped (GLOBAL) operation; default deny.

    An OWN grant does not satisfy this check: code paths that are not object-aware must
    never be reachable through a customer-scoped role.
    """
    return permission_scope(session, admin_id, permission) is Scope.GLOBAL


@dataclass(frozen=True)
class AdminAccess:
    permissions: frozenset[PermissionCode]
    is_owner: bool
    scopes: Mapping[PermissionCode, Scope]


def effective_access(session: Session, admin_id: UUID) -> AdminAccess:
    """Current permission codes and scopes for UI presentation; same rules as the checks."""
    rows = _rows(session, admin_id, None)
    is_owner = any(key == "*" for key, _ in rows)
    scopes: dict[PermissionCode, Scope] = {}
    for code in PermissionCode:
        best = _best(rows, code)
        if best is not None:
            scopes[code] = best
    return AdminAccess(frozenset(scopes), is_owner, scopes)


@dataclass(frozen=True)
class CustomerScope:
    """Which customers an admin may touch for one permission; enforce in queries, not the UI."""

    admin_id: UUID
    scope: Scope
    # Set only where a permission's OWN scope also covers the admin's own verified account.
    self_user_id: UUID | None = None

    @property
    def is_global(self) -> bool:
        return self.scope is Scope.GLOBAL

    def user_filter(self, user_id_column: QueryableAttribute[UUID]) -> ColumnElement[bool]:
        if self.is_global:
            return true()
        assigned = user_id_column.in_(
            select(CustomerAssignment.user_id).where(CustomerAssignment.admin_id == self.admin_id)
        )
        if self.self_user_id is not None:
            return or_(assigned, user_id_column == self.self_user_id)
        return assigned

    def visible(self, session: Session, user_id: UUID) -> bool:
        if self.is_global or (self.self_user_id is not None and user_id == self.self_user_id):
            return True
        return (
            session.scalar(
                select(CustomerAssignment.user_id).where(
                    CustomerAssignment.user_id == user_id,
                    CustomerAssignment.admin_id == self.admin_id,
                )
            )
            is not None
        )

    def ensure(self, session: Session, user_id: UUID) -> None:
        """Out-of-scope and nonexistent customers are indistinguishable (LookupError)."""
        if not self.visible(session, user_id):
            raise LookupError("Record not found")


def customer_scope(
    session: Session, admin_id: UUID, permission: PermissionCode | str
) -> CustomerScope:
    scope = permission_scope(session, admin_id, permission)
    if scope is None:
        raise PermissionDenied("Admin permission required")
    return CustomerScope(admin_id, scope)


def require_permission(session: Session, admin_id: UUID, permission: PermissionCode | str) -> None:
    """Call after resolving the actor from authenticated ingress, before any action."""
    if not has_permission(session, admin_id, permission):
        raise PermissionDenied("Admin permission required")


def require_telegram_admin(session: Session, actor: object, permission: PermissionCode) -> UUID:
    """Resolve an admin from verified Telegram ingress, then check permission freshly.

    Telegram visibility of a management button is never authorization; every handler
    calls this (directly or through a domain service) in the acting transaction.
    """
    from flexvpn.identity import VerifiedCustomerPrincipal, require_customer

    if not isinstance(actor, VerifiedCustomerPrincipal):
        raise TypeError("Verified Telegram principal required")
    user_id = require_customer(session, actor)
    admin_id = session.scalar(select(Admin.id).where(Admin.user_id == user_id))
    if admin_id is None:
        raise PermissionDenied("Admin permission required")
    require_permission(session, admin_id, permission)
    return admin_id
