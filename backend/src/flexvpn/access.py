"""Internal RBAC checks; an admin UUID is not a login credential."""

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from sqlalchemy import and_, exists, or_, select
from sqlalchemy.orm import Session

from flexvpn.models import Admin, AdminRole, Installation, Role, RolePermission, User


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
    TRIALS_READ = "trials.read"
    TRIALS_MANAGE = "trials.manage"
    PROVIDERS_READ = "providers.read"
    PROVIDERS_MANAGE = "providers.manage"


class PermissionDenied(Exception):
    pass


def has_permission(session: Session, admin_id: UUID, permission: PermissionCode | str) -> bool:
    """Fresh database check: union of assigned roles, active user/admin, default deny.

    Wildcard access is limited to the installed owner with the owner role. Known
    permission codes only: a misspelling must not succeed even for the owner.
    """
    if permission not in PermissionCode:
        return False
    owner = exists(select(Installation.id).where(Installation.owner_admin_id == Admin.id))
    query = (
        select(Admin.id)
        .join(User, User.id == Admin.user_id)
        .join(AdminRole, AdminRole.admin_id == Admin.id)
        .join(Role, Role.id == AdminRole.role_id)
        .join(RolePermission, RolePermission.role_id == Role.id)
        .where(
            Admin.id == admin_id,
            Admin.is_active.is_(True),
            User.is_active.is_(True),
            or_(
                RolePermission.permission_key == permission,
                and_(RolePermission.permission_key == "*", Role.name == "owner", owner),
            ),
        )
        .limit(1)
    )
    return session.scalar(query) is not None


@dataclass(frozen=True)
class AdminAccess:
    permissions: frozenset[PermissionCode]
    is_owner: bool


def effective_access(session: Session, admin_id: UUID) -> AdminAccess:
    """Current permission codes for UI presentation; same rules as has_permission."""
    owner = exists(select(Installation.id).where(Installation.owner_admin_id == Admin.id))
    rows = session.execute(
        select(RolePermission.permission_key, Role.name, owner)
        .select_from(Admin)
        .join(User, User.id == Admin.user_id)
        .join(AdminRole, AdminRole.admin_id == Admin.id)
        .join(Role, Role.id == AdminRole.role_id)
        .join(RolePermission, RolePermission.role_id == Role.id)
        .where(Admin.id == admin_id, Admin.is_active.is_(True), User.is_active.is_(True))
    ).all()
    codes: set[PermissionCode] = set()
    is_owner = False
    for key, role_name, installed_owner in rows:
        if key == "*":
            if role_name == "owner" and installed_owner:
                is_owner = True
                codes.update(PermissionCode)
        elif key in PermissionCode:
            codes.add(PermissionCode(key))
    return AdminAccess(frozenset(codes), is_owner)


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
