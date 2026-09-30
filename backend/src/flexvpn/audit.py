"""Append audit metadata in the same transaction as a successful admin action."""

from enum import StrEnum
from uuid import UUID

from sqlalchemy.orm import Session

from flexvpn.models import AdminAuditLog


class AuditAction(StrEnum):
    OWNER_INITIALIZED = "owner.initialized"
    ADMIN_CREATED = "admin.created"
    ADMIN_UPDATED = "admin.updated"
    ADMIN_ROLES_CHANGED = "admin.roles_changed"
    ROLE_CREATED = "role.created"
    ROLE_PERMISSIONS_CHANGED = "role.permissions_changed"
    USER_UPDATED = "user.updated"
    SESSION_CREATED = "session.created"
    SESSION_LOGGED_OUT = "session.logged_out"
    SESSION_REVOKED = "session.revoked"
    CATEGORY_CREATED = "category.created"
    CATEGORY_UPDATED = "category.updated"
    PRODUCT_CREATED = "product.created"
    PRODUCT_UPDATED = "product.updated"
    VERSION_PUBLISHED = "version.published"
    VERSION_SELECTED = "version.selected"
    PROVIDER_CREATED = "provider.created"
    PROVIDER_UPDATED = "provider.updated"
    GROUP_CREATED = "group.created"
    GROUP_UPDATED = "group.updated"
    MAPPING_CREATED = "mapping.created"
    MAPPING_UPDATED = "mapping.updated"
    TRIAL_POLICY_CREATED = "trial_policy.created"
    TRIAL_POLICY_UPDATED = "trial_policy.updated"
    TRIAL_ISSUED = "trial.issued"
    SUBSCRIPTION_DISABLE_REQUESTED = "subscription.disable_requested"


class AuditTarget(StrEnum):
    USER = "user"
    ADMIN = "admin"
    ROLE = "role"
    ADMIN_SESSION = "admin_session"
    CATEGORY = "category"
    PRODUCT = "product"
    PRODUCT_VERSION = "product_version"
    PROVIDER = "provider"
    PROVIDER_GROUP = "provider_group"
    PROVIDER_MAPPING = "provider_mapping"
    TRIAL_POLICY = "trial_policy"
    TRIAL_GRANT = "trial_grant"
    SUBSCRIPTION = "subscription"


def record_admin_action(
    session: Session,
    *,
    actor_admin_id: UUID,
    action: AuditAction,
    target_type: AuditTarget,
    target_id: UUID,
    correlation_id: UUID | None = None,
) -> AdminAuditLog:
    """Internal writer, not an authorization boundary; caller checks permission first.

    No free-text payload or personal banking data. No commit here: rollback of the
    action must also roll back its success record. Failed/denied events need a
    separate transaction and are not reported as successful action history.
    """
    if not session.in_transaction():
        raise ValueError("Audit logging requires a caller-owned transaction")
    if not isinstance(action, AuditAction) or not isinstance(target_type, AuditTarget):
        raise ValueError("Use a registered audit action and target")
    event = AdminAuditLog(
        actor_admin_id=actor_admin_id,
        action=action.value,
        target_type=target_type.value,
        target_id=target_id,
        correlation_id=correlation_id,
    )
    session.add(event)
    session.flush()
    return event
