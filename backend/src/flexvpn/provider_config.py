"""Provider metadata only; secret references are never resolved in this phase."""

from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from flexvpn.access import PermissionCode
from flexvpn.admin_sessions import AdminActor, AuthenticatedAdmin, require_admin_permission
from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.catalog import Availability, resolve_current_version
from flexvpn.models import (
    Product,
    ProductCategory,
    ProductProviderMapping,
    ProductVersion,
    ProviderConnection,
    ProviderGroup,
    TrialPolicy,
)


class ConnectionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    provider_type: Literal["pasarguard"] = "pasarguard"
    name: str = Field(min_length=1, max_length=200)
    endpoint: str = Field(max_length=2048)
    secret_ref: str = Field(max_length=512, pattern=r"^secret://[A-Za-z0-9_/-]+$")
    enabled: bool = Field(default=True, strict=True)

    @field_validator("endpoint")
    @classmethod
    def validate_endpoint(cls, value: str) -> str:
        endpoint = urlsplit(value)
        if (
            endpoint.scheme != "https"
            or not endpoint.hostname
            or endpoint.username is not None
            or endpoint.password is not None
            or endpoint.query
            or endpoint.fragment
            or endpoint.path not in ("", "/")
            or any(c.isspace() for c in value)
            or "@" in value
        ):
            # Panel origin only, as the adapter requires: it adds the API paths itself.
            raise ValueError(
                "Provider endpoint requires an HTTPS origin without path/credentials/query/fragment"
            )
        return value


class GroupInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    external_id: str = Field(min_length=1, max_length=200)
    name: str = Field(min_length=1, max_length=200)
    enabled: bool = Field(default=True, strict=True)


class GroupDetails(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=200)
    enabled: bool = Field(strict=True)


class TrialPolicyInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=200)
    enabled: bool = Field(default=True, strict=True)
    traffic_bytes: int = Field(strict=True, gt=0, le=2**63 - 1)
    duration_days: int = Field(strict=True, gt=0, le=2**31 - 1)
    max_per_user: int = Field(strict=True, gt=0, le=2**31 - 1)


def authorize(session: Session, actor: AdminActor, permission: PermissionCode) -> None:
    if not session.in_transaction():
        raise ValueError("Management requires a caller-owned transaction")
    require_admin_permission(session, actor, permission)


def audit(
    session: Session,
    actor: AdminActor,
    action: AuditAction,
    target: AuditTarget,
    target_id: UUID,
) -> None:
    record_admin_action(
        session,
        actor_admin_id=actor.admin_id,
        action=action,
        target_type=target,
        target_id=target_id,
    )


def _primary(session: Session, *, lock: bool = False) -> ProviderConnection | None:
    query = select(ProviderConnection).where(
        ProviderConnection.provider_type == "pasarguard", ProviderConnection.new_services.is_(True)
    )
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    return session.scalar(query)


def _slot_taken(session: Session, secret_ref: str, connection_id: UUID | None) -> bool:
    query = select(ProviderConnection.id).where(
        ProviderConnection.secret_ref == secret_ref, ProviderConnection.enabled.is_(True)
    )
    if connection_id is not None:
        query = query.where(ProviderConnection.id != connection_id)
    return session.scalar(query.limit(1)) is not None


def require_new_services(session: Session, connection_id: UUID) -> None:
    """Issue #78: new services (sales, trials, gifts, admin-created) only on the primary."""
    connection = session.get(ProviderConnection, connection_id)
    if connection is None or not connection.enabled or not connection.new_services:
        from flexvpn.admin_directory import ManagementError

        raise ManagementError("connection_not_primary")


def create_connection(
    session: Session, actor: AuthenticatedAdmin, data: ConnectionInput
) -> ProviderConnection:
    """A new panel uses its own server secret slot. The first enabled connection takes new
    services; any later one starts enabled but not taking new services until an explicit switch
    (Issue #78 Operation B)."""
    from flexvpn.admin_directory import ManagementError

    authorize(session, actor, PermissionCode.PROVIDERS_MANAGE)
    # An unknown reference is refused at use (`auth_configuration`, provisioning.SECRET_SLOTS).
    if data.enabled and _slot_taken(session, data.secret_ref, None):
        raise ManagementError("secret_slot_in_use")
    primary = data.enabled and _primary(session, lock=True) is None
    connection = ProviderConnection(**data.model_dump(), new_services=primary)
    session.add(connection)
    session.flush()
    audit(session, actor, AuditAction.PROVIDER_CREATED, AuditTarget.PROVIDER, connection.id)
    return connection


def connection_in_use(session: Session, connection_id: UUID) -> bool:
    """Anything that froze this connection's address or identity: a group, profile, binding,
    selection, service or test grant."""
    from flexvpn.models import (
        OrderProviderSelection,
        ProviderBinding,
        ProvisioningProfile,
        Subscription,
        TestGrant,
    )

    for column in (
        ProviderGroup.provider_connection_id,
        ProvisioningProfile.provider_connection_id,
        ProviderBinding.provider_connection_id,
        OrderProviderSelection.provider_connection_id,
        Subscription.provider_connection_id,
        TestGrant.provider_connection_id,
    ):
        if session.scalar(select(column).where(column == connection_id).limit(1)) is not None:
            return True
    return False


def update_connection(
    session: Session, actor: AuthenticatedAdmin, connection_id: UUID, data: ConnectionInput
) -> ProviderConnection:
    """Name and on/off. The address or secret slot changes here only while nothing uses the
    connection (a typo fix); otherwise only the verified same-panel move (Operation A) changes
    the address, and a different panel is a new connection (Operation B)."""
    from flexvpn.admin_directory import ManagementError

    authorize(session, actor, PermissionCode.PROVIDERS_MANAGE)
    connection = session.scalar(
        select(ProviderConnection)
        .where(ProviderConnection.id == connection_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if connection is None:
        raise LookupError("Provider connection not found")
    if connection.archived_at is not None:
        raise ManagementError("connection_archived")
    if data.provider_type != connection.provider_type:
        raise ValueError("Provider type is immutable")
    if (data.endpoint, data.secret_ref) != (
        connection.endpoint,
        connection.secret_ref,
    ) and connection_in_use(session, connection_id):
        raise ManagementError("endpoint_change_requires_verification")
    if data.enabled and _slot_taken(session, data.secret_ref, connection_id):
        raise ManagementError("secret_slot_in_use")
    for key, value in data.model_dump().items():
        setattr(connection, key, value)
    # Off (design §4.2) makes no calls and keeps its designation: turning the primary off
    # stops new services until it is on again or another connection is chosen.
    if data.enabled and not connection.new_services and _primary(session, lock=True) is None:
        connection.new_services = True
    session.flush()
    audit(session, actor, AuditAction.PROVIDER_UPDATED, AuditTarget.PROVIDER, connection.id)
    return connection


def create_group(
    session: Session, actor: AuthenticatedAdmin, connection_id: UUID, data: GroupInput
) -> ProviderGroup:
    authorize(session, actor, PermissionCode.PROVIDERS_MANAGE)
    if session.get(ProviderConnection, connection_id) is None:
        raise LookupError("Provider connection not found")
    group = ProviderGroup(provider_connection_id=connection_id, **data.model_dump())
    session.add(group)
    session.flush()
    audit(session, actor, AuditAction.GROUP_CREATED, AuditTarget.PROVIDER_GROUP, group.id)
    return group


def update_group(
    session: Session, actor: AuthenticatedAdmin, group_id: UUID, data: GroupDetails
) -> ProviderGroup:
    authorize(session, actor, PermissionCode.PROVIDERS_MANAGE)
    group = session.scalar(
        select(ProviderGroup)
        .where(ProviderGroup.id == group_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if group is None:
        raise LookupError("Provider group not found")
    group.name, group.enabled = data.name, data.enabled
    session.flush()
    audit(session, actor, AuditAction.GROUP_UPDATED, AuditTarget.PROVIDER_GROUP, group.id)
    return group


def create_mapping(
    session: Session,
    actor: AuthenticatedAdmin,
    version_id: UUID,
    group_id: UUID,
    *,
    profile_id: UUID | None = None,
) -> ProductProviderMapping:
    authorize(session, actor, PermissionCode.PROVIDERS_MANAGE)
    if session.get(ProductVersion, version_id) is None:
        raise LookupError("Product version not found")
    enabled_group(session, group_id)
    if profile_id is not None:
        from flexvpn.provisioning import _profile

        if _profile(session, profile_id).provider_group_id != group_id:
            raise ValueError("Selected profile must match the provider Group")
    mapping = ProductProviderMapping(
        product_version_id=version_id, provider_group_id=group_id, profile_id=profile_id
    )
    session.add(mapping)
    session.flush()
    audit(session, actor, AuditAction.MAPPING_CREATED, AuditTarget.PROVIDER_MAPPING, mapping.id)
    return mapping


def set_mapping_enabled(
    session: Session, actor: AuthenticatedAdmin, mapping_id: UUID, enabled: bool
) -> ProductProviderMapping:
    authorize(session, actor, PermissionCode.PROVIDERS_MANAGE)
    mapping = session.scalar(
        select(ProductProviderMapping)
        .where(ProductProviderMapping.id == mapping_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if mapping is None:
        raise LookupError("Provider mapping not found")
    if enabled:
        enabled_group(session, mapping.provider_group_id)
    mapping.enabled = enabled
    session.flush()
    audit(session, actor, AuditAction.MAPPING_UPDATED, AuditTarget.PROVIDER_MAPPING, mapping.id)
    return mapping


def enabled_group(session: Session, group_id: UUID) -> ProviderGroup:
    group = session.scalar(
        select(ProviderGroup)
        .join(ProviderConnection)
        .where(
            ProviderGroup.id == group_id,
            ProviderGroup.enabled.is_(True),
            ProviderConnection.enabled.is_(True),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if group is None:
        raise ValueError("Provider/group is unavailable")
    return group


def resolve_mapping(
    session: Session, product_id: UUID
) -> tuple[ProductVersion, ProductProviderMapping, ProviderGroup]:
    # Serialize catalog disablement/publication with selecting an exact entitlement.
    session.execute(
        select(Product.id).join(ProductCategory).where(Product.id == product_id).with_for_update()
    )
    version = resolve_current_version(session, product_id)
    if version is None or version.availability != Availability.AVAILABLE:
        raise ValueError("No selectable product version")
    mapping = session.scalar(
        select(ProductProviderMapping)
        .where(
            ProductProviderMapping.product_version_id == version.id,
            ProductProviderMapping.enabled.is_(True),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if mapping is None:
        raise ValueError("No enabled provider mapping")
    return version, mapping, enabled_group(session, mapping.provider_group_id)


def create_trial_policy(
    session: Session, actor: AuthenticatedAdmin, data: TrialPolicyInput
) -> TrialPolicy:
    authorize(session, actor, PermissionCode.TRIALS_MANAGE)
    policy = TrialPolicy(**data.model_dump())
    session.add(policy)
    session.flush()
    audit(session, actor, AuditAction.TRIAL_POLICY_CREATED, AuditTarget.TRIAL_POLICY, policy.id)
    return policy


def update_trial_policy(
    session: Session, actor: AuthenticatedAdmin, policy_id: UUID, data: TrialPolicyInput
) -> TrialPolicy:
    authorize(session, actor, PermissionCode.TRIALS_MANAGE)
    policy = session.scalar(
        select(TrialPolicy)
        .where(TrialPolicy.id == policy_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if policy is None:
        raise LookupError("Trial policy not found")
    for key, value in data.model_dump().items():
        setattr(policy, key, value)
    policy.version_number += 1
    session.flush()
    audit(session, actor, AuditAction.TRIAL_POLICY_UPDATED, AuditTarget.TRIAL_POLICY, policy.id)
    return policy
