from datetime import date, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))


class TelegramIdentity(Base):
    __tablename__ = "telegram_identities"
    __table_args__ = (CheckConstraint("telegram_id > 0"),)
    telegram_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), unique=True)
    username: Mapped[str | None] = mapped_column(String(32))
    username_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TelegramCustomerState(Base):
    """Durable native-bot onboarding state; Telegram transport IDs are not auth proofs."""

    __tablename__ = "telegram_customer_states"
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    welcomed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class TelegramPresentationPreference(Base):
    """Customer-chosen native bot presentation; absent row means classic HTML.

    Stage 5.5 (#86): a genuinely new customer may start in Rich mode (rollout switch). The
    first-login preview is claimed once (`rich_preview_sent_at`, never reset), its two
    messages are kept for clean-up after the customer's decision, and the decision itself is
    stored (`confirmed`, `classic`, or `rejected` when Telegram refused the Rich preview).
    """

    __tablename__ = "telegram_presentation_preferences"
    __table_args__ = (
        CheckConstraint(
            "rich_preview_choice IS NULL OR rich_preview_choice IN ('confirmed','classic',"
            "'rejected')",
            name="ck_presentation_preview_choice",
        ),
        CheckConstraint(
            "(rich_preview_choice IS NULL) = (rich_preview_answered_at IS NULL)",
            name="ck_presentation_preview_answer",
        ),
        CheckConstraint(
            "rich_preview_answered_at IS NULL OR rich_preview_sent_at IS NOT NULL",
            name="ck_presentation_preview_order",
        ),
    )
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    rich_messages: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.clock_timestamp(),
        onupdate=func.clock_timestamp(),
    )
    rich_preview_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rich_preview_chat_id: Mapped[int | None] = mapped_column(BigInteger)
    rich_preview_message_id: Mapped[int | None] = mapped_column(BigInteger)
    rich_question_message_id: Mapped[int | None] = mapped_column(BigInteger)
    rich_preview_choice: Mapped[str | None] = mapped_column(String(16))
    rich_preview_answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Admin(Base):
    __tablename__ = "admins"
    __table_args__ = (
        CheckConstraint("removed_at IS NULL OR NOT is_active", name="ck_admin_removed"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    # Issue #78 R11 (0040): a removed admin keeps the row for history; re-adding the same
    # Telegram account clears it and grants only the roles chosen then.
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), deferred=True)


class Role(Base):
    __tablename__ = "roles"
    __table_args__ = (
        CheckConstraint(
            "(archived_at IS NULL) = (archived_by_admin_id IS NULL)", name="ck_role_archive"
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    # Optimistic-concurrency token: editors submit the version they read.
    version: Mapped[int] = mapped_column(Integer, server_default="1")
    # G4 (spec §6.3): an archived role has no admins, cannot be assigned or edited, and can be
    # restored. Roles are never deleted (0034 triggers).
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    archived_by_admin_id: Mapped[UUID | None] = mapped_column(ForeignKey("admins.id"))


class Permission(Base):
    __tablename__ = "permissions"
    key: Mapped[str] = mapped_column(String(100), primary_key=True)


class RolePermission(Base):
    __tablename__ = "role_permissions"
    __table_args__ = (
        CheckConstraint("scope IN ('global', 'own')", name="ck_role_permission_scope"),
        Index("ix_role_permissions_permission_role", "permission_key", "role_id"),
    )
    role_id: Mapped[UUID] = mapped_column(ForeignKey("roles.id"), primary_key=True)
    permission_key: Mapped[str] = mapped_column(ForeignKey("permissions.key"), primary_key=True)
    scope: Mapped[str] = mapped_column(String(8), server_default="global")


class AdminRole(Base):
    __tablename__ = "admin_roles"
    __table_args__ = (Index("ix_admin_roles_role_admin", "role_id", "admin_id"),)
    admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"), primary_key=True)
    role_id: Mapped[UUID] = mapped_column(ForeignKey("roles.id"), primary_key=True)


class CustomerAssignment(Base):
    """At most one current scoped-Admin assignment per customer; history lives in the audit."""

    __tablename__ = "customer_assignments"
    __table_args__ = (Index("ix_customer_assignment_admin", "admin_id", "user_id"),)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"))
    assigned_by_admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"))
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class AdminLoginProof(Base):
    """Digest of a consumed Telegram login proof, kept only for its freshness window."""

    __tablename__ = "admin_login_proofs"
    __table_args__ = (
        CheckConstraint("digest ~ '^[0-9a-f]{64}$'", name="ck_admin_login_proof_digest"),
        Index("ix_admin_login_proof_expiry", "expires_at"),
    )
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Installation(Base):
    __tablename__ = "installation"
    __table_args__ = (CheckConstraint("id = 1"),)
    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    owner_admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"), unique=True)
    payment_url: Mapped[str] = mapped_column(String(2048))
    admin_url: Mapped[str] = mapped_column(String(2048))


class AdminAuditLog(Base):
    """Shared append-only audit stream (legacy table name); no secrets or raw payloads."""

    __tablename__ = "admin_audit_logs"
    __table_args__ = (
        CheckConstraint(
            (
                "action IN ('owner.initialized', 'admin.created', 'admin.updated', "
                "'admin.roles_changed', 'role.created', 'role.permissions_changed', "
                "'user.updated', 'session.created', 'session.logged_out', "
                "'session.revoked', 'category.created', 'category.updated', "
                "'product.created', 'product.updated', 'version.published', "
                "'version.selected', 'provider.created', 'provider.updated', "
                "'group.created', 'group.updated', 'mapping.created', "
                "'mapping.updated', 'trial_policy.created', 'trial_policy.updated', "
                "'trial.issued', 'subscription.disable_requested', 'order.created', "
                "'order.funded', 'order.cancelled', 'order.invalidated', "
                "'bank.saved', 'destination.saved', 'payment_policy.published', "
                "'attempt.created', 'attempt.expired', 'attempt.cancelled', "
                "'receipt.submitted', 'late_claim.created', 'sms.configured', "
                "'parser.configured', 'review.decided', 'parser.suspended', "
                "'promotion.configured', 'customer.controlled', 'customer.configured', "
                "'broadcast.created', 'order.discounted', 'refund.configured', "
                "'refund.reviewed', 'refund.paid', 'refund.card_read', 'refund.created', "
                "'gift.confirmed', 'inventory.configured', 'renewal.configured', "
                "'profile.saved', 'test_offer.saved', 'test_offer.reset', "
                "'provider.groups_refreshed', 'subscription.manual_created', "
                "'subscription.enable_requested', 'provider.test_on_hold', "
                "'provider.test_deleted', "
                "'ticket.replied', 'ticket.assigned', 'ticket.closed', 'ticket.reopened', "
                "'ticket.priority_changed', 'customer.assigned', 'reseller.changed', "
                "'reseller_price.set', 'report.exported', 'backup.configured', "
                "'backup.created', 'backup.downloaded', 'backup.deleted', 'backup.verified', "
                "'maintenance.changed', 'content.published', 'asset.uploaded', "
                "'asset.archived', 'topup.created', 'topup.cancelled', 'transfer.created', "
                "'brand.changed', 'bot_profile.synced')"
            ),
            name="ck_admin_audit_action",
        ),
        CheckConstraint(
            (
                "target_type IN ('user', 'admin', 'role', 'admin_session', "
                "'category', 'product', 'product_version', 'provider', "
                "'provider_group', 'provider_mapping', 'trial_policy', "
                "'trial_grant', 'subscription', 'order', 'bank', 'destination', "
                "'payment_policy', 'attempt', 'receipt', 'late_claim', 'sms_device', "
                "'sms_policy', 'sms_sender', 'sms_mapping', 'bank_parser', "
                "'payment_review', 'discount_policy', 'referral_policy', 'customer_control', '"
                "customer_config', 'broadcast', 'refund', 'refund_policy', "
                "'profile', 'test_offer', 'test_reset', 'ticket', 'reseller', "
                "'reseller_price', 'report_export', 'backup', 'media_asset', "
                "'wallet_topup', 'wallet_transfer', 'bot_profile')"
            ),
            name="ck_admin_audit_target",
        ),
        CheckConstraint(
            (
                "(actor_admin_id IS NOT NULL AND actor_user_id IS NULL) OR "
                "(actor_admin_id IS NULL AND actor_user_id IS NOT NULL AND ((action "
                "IN "
                "('gift.confirmed','order.discounted','order.created','order.funded',"
                "'order.cancelled','order.invalidated"
                "') AND target_type = 'order') OR (action IN "
                "('attempt.created','attempt.expired','attempt.cancelled') AND "
                "target_type = 'attempt') OR (action = 'receipt.submitted' AND "
                "target_type = 'receipt') OR (action = 'late_claim.created' AND "
                "target_type = 'late_claim') OR (action IN "
                "('topup.created','topup.cancelled') AND target_type = 'wallet_topup') OR "
                "(action = 'transfer.created' AND target_type = 'wallet_transfer'))) OR "
                "(actor_admin_id IS NULL AND "
                "actor_user_id IS NULL AND action = 'parser.suspended' AND "
                "target_type = 'bank_parser')"
            ),
            name="ck_audit_actor",
        ),
        Index("ix_audit_user_time", "actor_user_id", "created_at"),
        Index("ix_admin_audit_actor_time", "actor_admin_id", "created_at"),
        Index("ix_admin_audit_target_time", "target_type", "target_id", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    actor_admin_id: Mapped[UUID | None] = mapped_column(ForeignKey("admins.id"))
    actor_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(64))
    target_type: Mapped[str] = mapped_column(String(16))
    # Polymorphic reference: retain target identifier even if a role is later removed.
    target_id: Mapped[UUID] = mapped_column()
    correlation_id: Mapped[UUID | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AdminSession(Base):
    __tablename__ = "admin_sessions"
    __table_args__ = (
        CheckConstraint("credential_digest ~ '^[0-9a-f]{64}$'", name="ck_admin_session_digest"),
        CheckConstraint("expires_at > created_at", name="ck_admin_session_expiry"),
        CheckConstraint(
            "revoked_at IS NULL OR revoked_at >= created_at", name="ck_admin_session_revocation"
        ),
        Index("ix_admin_sessions_admin_expiry", "admin_id", "expires_at"),
        Index("ix_admin_sessions_expiry", "expires_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"))
    credential_digest: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ProductCategory(Base):
    __tablename__ = "product_categories"
    __table_args__ = (
        CheckConstraint("state IN ('available', 'disabled', 'archived')", name="ck_category_state"),
        CheckConstraint("length(trim(name)) > 0", name="ck_category_name"),
        CheckConstraint("display_order >= 0", name="ck_category_order"),
        Index("ix_category_state_order", "state", "display_order", "id"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(String(2000))
    state: Mapped[str] = mapped_column(String(16), server_default="available")
    display_order: Mapped[int] = mapped_column(Integer, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint("state IN ('available', 'disabled', 'archived')", name="ck_product_state"),
        CheckConstraint("length(trim(name)) > 0", name="ck_product_name"),
        Index("ix_product_category_state", "category_id", "state", "id"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    category_id: Mapped[UUID] = mapped_column(ForeignKey("product_categories.id"))
    name: Mapped[str] = mapped_column(String(200))
    state: Mapped[str] = mapped_column(String(16), server_default="available")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ProductVersion(Base):
    """Published snapshot: only selection metadata may change, never its terms."""

    __tablename__ = "product_versions"
    __mapper_args__ = {"eager_defaults": False}
    __table_args__ = (
        UniqueConstraint("product_id", "version_number", name="uq_product_version_number"),
        CheckConstraint("version_number > 0", name="ck_version_number"),
        CheckConstraint("duration_days > 0", name="ck_version_duration"),
        CheckConstraint("traffic_bytes > 0", name="ck_version_traffic"),
        CheckConstraint("selling_price_rials > 0", name="ck_version_price"),
        CheckConstraint("cost_per_gb_rials >= 0", name="ck_version_cost"),
        CheckConstraint(
            "traffic_unit_bytes IN (1000000000, 1073741824)", name="ck_version_traffic_unit"
        ),
        CheckConstraint(
            "availability IN ('available', 'disabled', 'archived')", name="ck_version_availability"
        ),
        CheckConstraint(
            "NOT is_current OR availability = 'available'", name="ck_version_selection"
        ),
        Index(
            "uq_product_current_version",
            "product_id",
            unique=True,
            postgresql_where=text("is_current"),
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    product_id: Mapped[UUID] = mapped_column(ForeignKey("products.id"))
    version_number: Mapped[int] = mapped_column(Integer)
    duration_days: Mapped[int] = mapped_column(Integer)
    traffic_bytes: Mapped[int] = mapped_column(BigInteger)
    selling_price_rials: Mapped[int] = mapped_column(BigInteger)
    cost_per_gb_rials: Mapped[int] = mapped_column(BigInteger)
    # Bytes in one commercial "gig" of this version and the cost-per-gig denominator:
    # 10^9 for versions published before P5 Part 3, 2^30 (GiB) after it.
    # Deferred and never fetched with RETURNING (eager_defaults off): only unit-aware code reads
    # it, so ordinary catalog code also runs against a schema that predates the column.
    traffic_unit_bytes: Mapped[int] = mapped_column(
        BigInteger, server_default="1000000000", deferred=True
    )
    availability: Mapped[str] = mapped_column(String(16))
    is_current: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


def _new_services_default(context: Any) -> bool:
    """Unless told otherwise, an enabled connection takes new services (as the single master
    did before Issue #78); `provider_config.create_connection` always decides explicitly."""
    enabled = context.get_current_parameters().get("enabled")
    return True if enabled is None else bool(enabled)


class ProviderConnection(Base):
    __tablename__ = "provider_connections"
    __table_args__ = (
        CheckConstraint("provider_type IN ('pasarguard', 'xui')", name="ck_provider_type"),
        CheckConstraint("length(trim(name)) > 0", name="ck_provider_name"),
        CheckConstraint(
            "endpoint ~ '^https://[^/@?#]+(:[0-9]+)?(/[^?#]*)?$'", name="ck_provider_endpoint"
        ),
        CheckConstraint("secret_ref ~ '^secret://[A-Za-z0-9_/-]+$'", name="ck_provider_secret_ref"),
        CheckConstraint(
            "archived_at IS NULL OR (NOT enabled AND NOT new_services)",
            name="ck_connection_archived",
        ),
        # Issue #78 (0041): one connection takes new services; earlier ones may stay enabled
        # (legacy) for their own services. Issue #101 (0048): one per provider type, so one
        # PasarGuard and one X-UI panel sell at the same time. One enabled connection per slot.
        Index(
            "uq_new_services_per_type",
            "provider_type",
            unique=True,
            postgresql_where=text("new_services"),
        ),
        Index(
            "uq_provider_secret_slot", "secret_ref", unique=True, postgresql_where=text("enabled")
        ),
        CheckConstraint(
            "jsonb_typeof(subscription_bases) = 'array' AND "
            "jsonb_array_length(subscription_bases) <= 10",
            name="ck_provider_subscription_bases",
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    provider_type: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(200))
    endpoint: Mapped[str] = mapped_column(String(2048))
    secret_ref: Mapped[str] = mapped_column(String(512))
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    # Takes new purchases, trials, gifts and admin-created services (the primary). An enabled
    # connection without it is legacy: link, usage and permitted management only, no renewal.
    new_services: Mapped[bool] = mapped_column(
        Boolean, server_default=text("false"), default=_new_services_default, deferred=True
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), deferred=True)
    # Issue #110: normalized subscription base addresses (`service_import.normalize_base`) that
    # recognize a customer's link of THIS connection when they add a previously bought service.
    # Detection only: never a request destination, a delivery address or an API address.
    subscription_bases: Mapped[list[str]] = mapped_column(
        JSONB, server_default=text("'[]'::jsonb"), default=list, deferred=True
    )


class ProviderConnectionEndpoint(Base):
    """Verified earlier address of the SAME panel (Issue #78 Operation A); append-only."""

    __tablename__ = "provider_connection_endpoints"
    __table_args__ = (
        UniqueConstraint("connection_id", "endpoint", name="uq_connection_endpoint"),
        CheckConstraint("length(trim(reason)) > 0", name="ck_connection_endpoint_reason"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    connection_id: Mapped[UUID] = mapped_column(ForeignKey("provider_connections.id"))
    endpoint: Mapped[str] = mapped_column(String(2048))
    actor_admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"))
    reason: Mapped[str] = mapped_column(String(1000))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class ProviderCompatibility(Base):
    """Latest compatibility check and group synchronization of one connection (Issue #83):
    diagnostics only, never a credential, link or account field. `key_revision` is a 48-bit
    keyed digest that only tells whether the slot's key changed. Results are bound to the
    origin, secret slot and key they were observed with; a change makes them stale, never
    another connection's. The API check and the group sync keep separate times and errors."""

    __tablename__ = "provider_compatibility"
    __table_args__ = (
        CheckConstraint("failure_count >= 0", name="ck_compat_failures"),
        CheckConstraint(
            "observed_version IS NULL OR observed_version ~ '^[!-~]{1,64}$'",
            name="ck_compat_version",
        ),
        CheckConstraint(
            "previous_version IS NULL OR previous_version ~ '^[!-~]{1,64}$'",
            name="ck_compat_previous_version",
        ),
        CheckConstraint(
            "last_error_code IS NULL OR last_error_code ~ '^[a-z_]{1,64}$'",
            name="ck_compat_error",
        ),
        CheckConstraint(
            "check_trigger IS NULL OR check_trigger IN "
            "('manual', 'auto', 'version_changed', 'refresh')",
            name="ck_compat_trigger",
        ),
        CheckConstraint(
            "key_revision IS NULL OR key_revision ~ '^[0-9a-f]{12}$'", name="ck_compat_key"
        ),
        CheckConstraint(
            "group_sync_error IS NULL OR group_sync_error ~ '^[a-z_]{1,64}$'",
            name="ck_compat_sync_error",
        ),
        CheckConstraint(
            "group_sync_count IS NULL OR group_sync_count >= 0", name="ck_compat_sync_count"
        ),
    )
    connection_id: Mapped[UUID] = mapped_column(
        ForeignKey("provider_connections.id", ondelete="CASCADE"), primary_key=True
    )
    endpoint: Mapped[str] = mapped_column(String(2048))
    secret_ref: Mapped[str] = mapped_column(String(512))
    observed_version: Mapped[str | None] = mapped_column(String(64))
    version_observed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    previous_version: Mapped[str | None] = mapped_column(String(64))
    version_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(64))
    check_trigger: Mapped[str | None] = mapped_column(String(16))
    failure_count: Mapped[int] = mapped_column(Integer, server_default=text("0"), default=0)
    next_check_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    key_revision: Mapped[str | None] = mapped_column(String(12))
    group_sync_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    group_sync_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    group_sync_error: Mapped[str | None] = mapped_column(String(64))
    group_sync_count: Mapped[int | None] = mapped_column(Integer)


class ProviderCapabilityResult(Base):
    """One capability's latest result on one connection (Issue #83). READ results come from
    probes; WRITE results only from real outcomes, and an `incompatible`/`permission_denied`
    write result restricts that capability on this connection while it is current (same
    origin, slot, key, reported version and adapter contract). `scope` is empty except for a
    create the panel rejected (400/422): then it is that create's plan version
    (`version:<id>`, or `grant:<bytes>:<seconds>` for test-grant terms), so only that plan stops
    selling and the group's other plans keep selling."""

    __tablename__ = "provider_capability_results"
    __table_args__ = (
        CheckConstraint(
            "capability IN ('system', 'groups', 'group', 'account', 'account_lookup', "
            "'create', 'modify', 'next_plan', 'activate_next', 'disable', 'revoke_sub', "
            "'delete')",
            name="ck_capability_name",
        ),
        CheckConstraint(
            "status IN ('compatible', 'incompatible', 'permission_denied', 'unavailable', "
            "'not_tested')",
            name="ck_capability_status",
        ),
        CheckConstraint(
            "error_code IS NULL OR error_code ~ '^[a-z_]{1,64}$'", name="ck_capability_error"
        ),
        CheckConstraint(
            "observed_version IS NULL OR observed_version ~ '^[!-~]{1,64}$'",
            name="ck_capability_version",
        ),
        CheckConstraint(
            "(status = 'compatible') = (error_code IS NULL) OR status = 'not_tested'",
            name="ck_capability_error_status",
        ),
        CheckConstraint("scope = '' OR capability = 'create'", name="ck_capability_scope"),
    )
    connection_id: Mapped[UUID] = mapped_column(
        ForeignKey("provider_connections.id", ondelete="CASCADE"), primary_key=True
    )
    capability: Mapped[str] = mapped_column(String(32), primary_key=True)
    scope: Mapped[str] = mapped_column(String(200), primary_key=True, server_default="", default="")
    status: Mapped[str] = mapped_column(String(24))
    error_code: Mapped[str | None] = mapped_column(String(64))
    observed_version: Mapped[str | None] = mapped_column(String(64))
    endpoint: Mapped[str] = mapped_column(String(2048))
    secret_ref: Mapped[str] = mapped_column(String(512))
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    adapter_contract: Mapped[str | None] = mapped_column(String(32))
    restricted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ProviderCutover(Base):
    """Every change of the connection taking new services (Issue #78 Operation B)."""

    __tablename__ = "provider_cutovers"
    __table_args__ = (
        CheckConstraint("from_connection_id <> to_connection_id", name="ck_cutover_target"),
        CheckConstraint("length(trim(reason)) > 0", name="ck_cutover_reason"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    from_connection_id: Mapped[UUID] = mapped_column(ForeignKey("provider_connections.id"))
    to_connection_id: Mapped[UUID] = mapped_column(ForeignKey("provider_connections.id"))
    actor_admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"))
    reason: Mapped[str] = mapped_column(String(1000))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class CutoverFulfillmentHold(Base):
    """A paid order of the previous connection not delivered at cutover: never provisioned
    automatically; an admin approves one delivery on the new panel or releases it to refund."""

    __tablename__ = "cutover_fulfillment_holds"
    __table_args__ = (
        CheckConstraint("state IN ('held','delivered','released')", name="ck_hold_state"),
        CheckConstraint(
            "(state = 'held') = (decided_at IS NULL) AND "
            "(state = 'held') = (decided_by_admin_id IS NULL) AND "
            "(state = 'delivered') = (subscription_id IS NOT NULL AND product_id IS NOT NULL) AND "
            "(state = 'held' OR length(trim(coalesce(reason, ''))) > 0)",
            name="ck_hold_decision",
        ),
        Index("ix_cutover_hold_state", "state", "created_at"),
    )
    order_id: Mapped[UUID] = mapped_column(ForeignKey("service_orders.id"), primary_key=True)
    cutover_id: Mapped[UUID | None] = mapped_column(ForeignKey("provider_cutovers.id"))
    connection_id: Mapped[UUID] = mapped_column(ForeignKey("provider_connections.id"))
    state: Mapped[str] = mapped_column(String(16), server_default="held")
    subscription_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("subscriptions.id"), unique=True
    )
    product_id: Mapped[UUID | None] = mapped_column(ForeignKey("products.id"))
    customer_confirmed: Mapped[bool | None] = mapped_column(Boolean)
    decided_by_admin_id: Mapped[UUID | None] = mapped_column(ForeignKey("admins.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str | None] = mapped_column(String(1000))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class ProductCopy(Base):
    """A bot plan copied to a new panel's profile (Issue #78); one copy per source version and
    target profile. It goes with a deleted, never-used copy."""

    __tablename__ = "product_copies"
    __table_args__ = (
        UniqueConstraint("source_version_id", "profile_id", name="uq_product_copy_target"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    source_product_id: Mapped[UUID] = mapped_column(ForeignKey("products.id"))
    source_version_id: Mapped[UUID] = mapped_column(ForeignKey("product_versions.id"))
    product_id: Mapped[UUID] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), unique=True
    )
    version_id: Mapped[UUID] = mapped_column(ForeignKey("product_versions.id", ondelete="CASCADE"))
    profile_id: Mapped[UUID] = mapped_column(ForeignKey("provisioning_profiles.id"))
    actor_admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class ProviderGroup(Base):
    __tablename__ = "provider_groups"
    __table_args__ = (
        UniqueConstraint(
            "provider_connection_id", "external_id", name="uq_provider_group_external"
        ),
        UniqueConstraint("id", "provider_connection_id", name="uq_provider_group_connection"),
        CheckConstraint("length(trim(external_id)) > 0", name="ck_group_external"),
        CheckConstraint("length(trim(name)) > 0", name="ck_group_name"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    provider_connection_id: Mapped[UUID] = mapped_column(ForeignKey("provider_connections.id"))
    external_id: Mapped[str] = mapped_column(String(200))
    name: Mapped[str] = mapped_column(String(200))
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    verified_origin: Mapped[str | None] = mapped_column(String(2048))
    # Issue #83: when a complete, validated sync no longer listed this group. The row stays for
    # history (bindings, orders, plans); it is hidden from selectors and never sold. Deferred:
    # reading and updating groups also works on a database still at an older revision while it
    # is upgraded (a group first created in that window waits for the migration, fail-closed).
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), deferred=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ProductProviderMapping(Base):
    __tablename__ = "product_provider_mappings"
    __table_args__ = (
        UniqueConstraint("id", "product_version_id", name="uq_mapping_version"),
        Index(
            "uq_enabled_version_mapping",
            "product_version_id",
            unique=True,
            postgresql_where=text("enabled"),
        ),
        Index("ix_mapping_group", "provider_group_id"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    product_version_id: Mapped[UUID] = mapped_column(ForeignKey("product_versions.id"))
    provider_group_id: Mapped[UUID] = mapped_column(ForeignKey("provider_groups.id"))
    profile_id: Mapped[UUID | None] = mapped_column(ForeignKey("provisioning_profiles.id"))
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Subscription(Base):
    __tablename__ = "subscriptions"
    __table_args__ = (
        CheckConstraint("kind IN ('paid', 'trial')", name="ck_subscription_kind"),
        CheckConstraint(
            ("state IN ('provisioning', 'on_hold', 'active', 'expired', 'disabled', 'error')"),
            name="ck_subscription_state",
        ),
        CheckConstraint(
            (
                "state NOT IN ('provisioning', 'on_hold') OR (activation_at IS NULL "
                "AND expiry_at IS NULL)"
            ),
            name="ck_subscription_hold_time",
        ),
        # Issue #110: a service added from the panel (imported_at) may be active or expired
        # with an unknown first activation; it is never invented.
        CheckConstraint(
            (
                "state NOT IN ('active', 'expired') OR (expiry_at IS NOT NULL AND "
                "(activation_at IS NOT NULL OR imported_at IS NOT NULL))"
            ),
            name="ck_subscription_active_time",
        ),
        CheckConstraint(
            "(activation_at IS NULL) = (expiry_at IS NULL) OR "
            "(imported_at IS NOT NULL AND activation_at IS NULL)",
            name="ck_subscription_time_pair",
        ),
        CheckConstraint("imported_at IS NULL OR kind = 'paid'", name="ck_subscription_imported"),
        CheckConstraint("expiry_at > activation_at", name="ck_subscription_expiry"),
        CheckConstraint(
            (
                "state NOT IN ('on_hold', 'active', 'expired') OR (provider_account_id "
                "IS NOT NULL AND confirmed_term_id IS NOT NULL)"
            ),
            name="ck_subscription_confirmed",
        ),
        CheckConstraint(
            "sync_status IN ('unknown', 'fresh', 'stale', 'error')", name="ck_subscription_sync"
        ),
        CheckConstraint(
            "last_error_code IS NULL OR last_error_code ~ '^[a-z][a-z0-9_.-]{0,63}$'",
            name="ck_subscription_error_code",
        ),
        ForeignKeyConstraint(
            ["provider_group_id", "provider_connection_id"],
            ["provider_groups.id", "provider_groups.provider_connection_id"],
            name="fk_subscription_group_connection",
        ),
        ForeignKeyConstraint(
            ["confirmed_term_id", "id"],
            ["subscription_terms.id", "subscription_terms.subscription_id"],
            use_alter=True,
            name="fk_subscription_confirmed_term",
            # Issue #110: deferred only inside an import, which inserts the service in its real
            # state together with its observed term.
            deferrable=True,
            initially="IMMEDIATE",
        ),
        UniqueConstraint(
            "provider_connection_id", "provider_account_id", name="uq_subscription_provider_account"
        ),
        UniqueConstraint("id", "user_id", name="uq_subscription_user"),
        Index("ix_subscription_user_state", "user_id", "state"),
        Index("ix_subscription_group", "provider_group_id"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    kind: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(16))
    provider_connection_id: Mapped[UUID] = mapped_column(ForeignKey("provider_connections.id"))
    provider_group_id: Mapped[UUID] = mapped_column()
    provider_account_id: Mapped[str | None] = mapped_column(String(200))
    confirmed_term_id: Mapped[UUID | None] = mapped_column()
    activation_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expiry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sync_status: Mapped[str] = mapped_column(String(16), server_default="unknown")
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    # Issue #110: when a customer added this existing panel account (bought outside the bot).
    imported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), deferred=True)


class UsageSnapshot(Base):
    __tablename__ = "usage_snapshots"
    __table_args__ = (
        CheckConstraint(
            "remaining_bytes >= 0 AND (used_bytes IS NULL OR used_bytes >= 0)",
            name="ck_usage_bytes",
        ),
        CheckConstraint(
            "fresh_until >= observed_at AND recorded_at >= observed_at", name="ck_usage_time"
        ),
        CheckConstraint("length(trim(observation_ref)) > 0", name="ck_usage_ref"),
        UniqueConstraint("subscription_id", "observation_ref", name="uq_usage_observation"),
        UniqueConstraint("id", "subscription_id", name="uq_usage_subscription"),
        Index("ix_usage_subscription_time", "subscription_id", "observed_at", "recorded_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    subscription_id: Mapped[UUID] = mapped_column(ForeignKey("subscriptions.id"))
    remaining_bytes: Mapped[int] = mapped_column(BigInteger)
    used_bytes: Mapped[int | None] = mapped_column(BigInteger)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    fresh_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    observation_ref: Mapped[str] = mapped_column(String(200))


class SubscriptionTerm(Base):
    """Immutable grant/calculation; confirmation is recorded by its provider operation."""

    __tablename__ = "subscription_terms"
    __table_args__ = (
        UniqueConstraint("id", "subscription_id", name="uq_term_subscription"),
        UniqueConstraint("source_ref", name="uq_term_source"),
        ForeignKeyConstraint(
            ["usage_snapshot_id", "subscription_id"],
            ["usage_snapshots.id", "usage_snapshots.subscription_id"],
            name="fk_term_usage_subscription",
        ),
        ForeignKeyConstraint(
            ["mapping_id", "product_version_id"],
            ["product_provider_mappings.id", "product_provider_mappings.product_version_id"],
            name="fk_term_mapping_version",
        ),
        # Issue #110: `imported` records what the panel showed when a customer added a service
        # bought outside the bot (quota; the waiting duration only when it is still On Hold).
        CheckConstraint(
            "grant_kind IN ('initial', 'renewal', 'trial', 'manual', 'imported')",
            name="ck_term_kind",
        ),
        CheckConstraint(
            "traffic_bytes > 0 AND duration_seconds > 0 AND carried_bytes >= 0 AND "
            "(duration_seconds IS NOT NULL OR grant_kind = 'imported')",
            name="ck_term_grant",
        ),
        CheckConstraint(
            "resulting_bytes = carried_bytes + traffic_bytes AND resulting_bytes > 0",
            name="ck_term_calculation",
        ),
        CheckConstraint(
            (
                "(grant_kind IN ('trial', 'imported') AND product_version_id IS NULL AND "
                "mapping_id IS NULL) OR (grant_kind = 'manual' AND product_version_id IS NOT NULL "
                ") OR (grant_kind IN ('initial', 'renewal') AND "
                "product_version_id IS NOT NULL AND mapping_id IS NOT NULL)"
            ),
            name="ck_term_source",
        ),
        CheckConstraint(
            (
                "(grant_kind = 'renewal' AND usage_snapshot_id IS NOT NULL AND "
                "((validity_start = 'renewal' AND intended_expiry_at IS NOT NULL AND "
                "intended_expiry_at = effective_at + duration_seconds * interval '1 second') "
                "OR (validity_start IN ('first_connection','re_enable') AND "
                "intended_expiry_at IS NULL))) OR (grant_kind IN ('initial', 'trial', 'manual', "
                "'imported') "
                "AND validity_start='first_connection' AND usage_snapshot_id "
                "IS NULL AND carried_bytes = 0 AND intended_expiry_at IS NULL)"
            ),
            name="ck_term_time",
        ),
        CheckConstraint(
            "validity_start IN ('first_connection','renewal','re_enable')",
            name="ck_term_validity_start",
        ),
        Index("ix_term_subscription_time", "subscription_id", "effective_at", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    subscription_id: Mapped[UUID] = mapped_column(ForeignKey("subscriptions.id"))
    grant_kind: Mapped[str] = mapped_column(String(16))
    source_ref: Mapped[UUID] = mapped_column()
    product_version_id: Mapped[UUID | None] = mapped_column(ForeignKey("product_versions.id"))
    mapping_id: Mapped[UUID | None] = mapped_column()
    usage_snapshot_id: Mapped[UUID | None] = mapped_column()
    traffic_bytes: Mapped[int] = mapped_column(BigInteger)
    # None only for an imported service that was already in use (Issue #110: never invented).
    duration_seconds: Mapped[int | None] = mapped_column(BigInteger)
    validity_start: Mapped[str] = mapped_column(String(24), server_default="first_connection")

    @property
    def duration_days(self) -> int | None:
        seconds = self.duration_seconds
        return seconds // 86400 if seconds is not None and seconds % 86400 == 0 else None

    @duration_days.setter
    def duration_days(self, value: int) -> None:
        if type(value) is not int or value <= 0:
            raise ValueError("Positive whole-day duration required")
        self.duration_seconds = value * 86400

    carried_bytes: Mapped[int] = mapped_column(BigInteger)
    resulting_bytes: Mapped[int] = mapped_column(BigInteger)
    effective_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    intended_expiry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ProviderOperation(Base):
    __tablename__ = "provider_operations"
    __table_args__ = (
        CheckConstraint(
            "operation_type IN ('provision', 'renew', 'disable', 'enable', 'rotate_link')",
            name="ck_operation_type",
        ),
        CheckConstraint(
            "status IN ('pending', 'running', 'succeeded', 'failed', 'uncertain', 'refunded')",
            name="ck_operation_status",
        ),
        CheckConstraint(
            (
                "(operation_type IN ('provision', 'renew') AND term_id IS NOT NULL) OR "
                "(operation_type IN ('disable', 'enable', 'rotate_link') AND term_id IS NULL)"
            ),
            name="ck_operation_term",
        ),
        CheckConstraint(
            (
                "(status = 'pending' AND started_at IS NULL AND completed_at IS NULL) "
                "OR (status IN ('running', 'uncertain') AND started_at IS NOT NULL AND "
                "completed_at IS NULL) OR (status IN ('succeeded', 'failed', 'refunded') AND "
                "started_at IS NOT NULL AND completed_at IS NOT NULL)"
            ),
            name="ck_operation_times",
        ),
        CheckConstraint(
            "started_at >= created_at AND completed_at >= started_at",
            name="ck_operation_time_order",
        ),
        CheckConstraint(
            ("status NOT IN ('succeeded', 'failed', 'uncertain') OR evidence_ref IS NOT NULL"),
            name="ck_operation_evidence",
        ),
        CheckConstraint(
            "error_code IS NULL OR error_code ~ '^[a-z][a-z0-9_.-]{0,63}$'",
            name="ck_operation_error_code",
        ),
        ForeignKeyConstraint(
            ["term_id", "subscription_id"],
            ["subscription_terms.id", "subscription_terms.subscription_id"],
            name="fk_operation_term_subscription",
        ),
        Index(
            "uq_unresolved_subscription_operation",
            "subscription_id",
            unique=True,
            postgresql_where=text("status IN ('pending', 'running', 'uncertain')"),
        ),
        Index("ix_operation_status_time", "status", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    business_key: Mapped[UUID] = mapped_column(unique=True)
    subscription_id: Mapped[UUID] = mapped_column(ForeignKey("subscriptions.id"))
    term_id: Mapped[UUID | None] = mapped_column()
    operation_type: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), server_default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    evidence_ref: Mapped[str | None] = mapped_column(String(200))
    error_code: Mapped[str | None] = mapped_column(String(64))


class ProviderOperationEvent(Base):
    __tablename__ = "provider_operation_events"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'running', 'succeeded', 'failed', 'uncertain', 'refunded')",
            name="ck_operation_event_status",
        ),
        Index("ix_operation_event_time", "operation_id", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    operation_id: Mapped[UUID] = mapped_column(ForeignKey("provider_operations.id"))
    status: Mapped[str] = mapped_column(String(16))
    evidence_ref: Mapped[str | None] = mapped_column(String(200))
    error_code: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SubscriptionEvent(Base):
    __tablename__ = "subscription_events"
    __table_args__ = (
        CheckConstraint(
            ("state IN ('provisioning', 'on_hold', 'active', 'expired', 'disabled', 'error')"),
            name="ck_subscription_event_state",
        ),
        CheckConstraint("length(trim(evidence_ref)) > 0", name="ck_subscription_event_evidence"),
        Index("ix_subscription_event_time", "subscription_id", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    subscription_id: Mapped[UUID] = mapped_column(ForeignKey("subscriptions.id"))
    state: Mapped[str] = mapped_column(String(16))
    evidence_ref: Mapped[str] = mapped_column(String(200))
    effective_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TrialPolicy(Base):
    __tablename__ = "trial_policies"
    __table_args__ = (
        CheckConstraint("length(trim(name)) > 0", name="ck_trial_policy_name"),
        CheckConstraint(
            ("traffic_bytes > 0 AND duration_days > 0 AND max_per_user > 0 AND version_number > 0"),
            name="ck_trial_policy_allowance",
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(200))
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    traffic_bytes: Mapped[int] = mapped_column(BigInteger)
    duration_days: Mapped[int] = mapped_column(Integer)
    max_per_user: Mapped[int] = mapped_column(Integer)
    version_number: Mapped[int] = mapped_column(Integer, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class TrialGrant(Base):
    __tablename__ = "trial_grants"
    __table_args__ = (
        UniqueConstraint("user_id", "issuance_number", name="uq_trial_user_issuance"),
        ForeignKeyConstraint(
            ["subscription_id", "user_id"],
            ["subscriptions.id", "subscriptions.user_id"],
            name="fk_trial_subscription_user",
        ),
        CheckConstraint(
            (
                "traffic_bytes > 0 AND duration_days > 0 AND policy_version > 0 AND "
                "issuance_number > 0 AND issuance_number <= max_per_user"
            ),
            name="ck_trial_grant_allowance",
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    policy_id: Mapped[UUID] = mapped_column(ForeignKey("trial_policies.id"))
    policy_version: Mapped[int] = mapped_column(Integer)
    traffic_bytes: Mapped[int] = mapped_column(BigInteger)
    duration_days: Mapped[int] = mapped_column(Integer)
    max_per_user: Mapped[int] = mapped_column(Integer)
    issuance_number: Mapped[int] = mapped_column(Integer)
    source_ref: Mapped[UUID] = mapped_column(unique=True)
    subscription_id: Mapped[UUID] = mapped_column(unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class LedgerAccount(Base):
    __tablename__ = "ledger_accounts"
    __table_args__ = (
        CheckConstraint("code ~ '^[a-z][a-z0-9_.-]{0,99}$'", name="ck_ledger_account_code"),
        CheckConstraint("length(trim(name)) > 0", name="ck_ledger_account_name"),
        CheckConstraint(
            "classification IN ('asset','liability','equity','income','expense')",
            name="ck_ledger_account_class",
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    code: Mapped[str] = mapped_column(String(100), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    classification: Mapped[str] = mapped_column(String(16))
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class JournalEntry(Base):
    __tablename__ = "journal_entries"
    __table_args__ = (
        CheckConstraint("status IN ('draft','posted')", name="ck_journal_status"),
        CheckConstraint(
            "(status = 'draft' AND posted_at IS NULL) OR (status = 'posted' AND posted_at IS "
            "NOT NULL)",
            name="ck_journal_posted_time",
        ),
        CheckConstraint("posted_at >= created_at", name="ck_journal_time_order"),
        CheckConstraint(
            "correction_kind IN ('reversal','adjustment')", name="ck_journal_correction_kind"
        ),
        CheckConstraint(
            "(corrects_entry_id IS NULL) = (correction_kind IS NULL)",
            name="ck_journal_correction_reference",
        ),
        CheckConstraint("corrects_entry_id != id", name="ck_journal_not_self"),
        CheckConstraint("length(trim(description)) > 0", name="ck_journal_description"),
        Index(
            "uq_journal_reversal",
            "corrects_entry_id",
            unique=True,
            postgresql_where=text("correction_kind = 'reversal'"),
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    business_reference: Mapped[str | None] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(16), server_default="draft")
    line_revision: Mapped[int] = mapped_column(BigInteger, server_default="0")
    corrects_entry_id: Mapped[UUID | None] = mapped_column(ForeignKey("journal_entries.id"))
    correction_kind: Mapped[str | None] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class JournalLine(Base):
    __tablename__ = "journal_lines"
    __table_args__ = (
        CheckConstraint("side IN ('debit','credit')", name="ck_journal_line_side"),
        CheckConstraint("amount_rials > 0", name="ck_journal_line_amount"),
        Index("ix_journal_line_entry", "entry_id"),
        Index("ix_journal_line_account", "account_id"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    entry_id: Mapped[UUID] = mapped_column(ForeignKey("journal_entries.id"))
    account_id: Mapped[UUID] = mapped_column(ForeignKey("ledger_accounts.id"))
    side: Mapped[str] = mapped_column(String(6))
    amount_rials: Mapped[int] = mapped_column(BigInteger)


class IdempotencyRecord(Base):
    __tablename__ = "idempotency_records"
    __table_args__ = (
        UniqueConstraint("scope", "key", name="uq_idempotency_scope_key"),
        CheckConstraint("scope ~ '^[a-z][a-z0-9_.-]{0,99}$'", name="ck_idempotency_scope"),
        CheckConstraint("length(trim(key)) > 0", name="ck_idempotency_key"),
        CheckConstraint("fingerprint ~ '^[0-9a-f]{64}$'", name="ck_idempotency_fingerprint"),
        CheckConstraint(
            "status IN ('in_progress','completed','failed','uncertain')",
            name="ck_idempotency_status",
        ),
        CheckConstraint(
            "(status = 'completed' AND completed_at IS NOT NULL AND result_type IS NOT NULL "
            "AND result_id IS NOT NULL) OR (status != 'completed' AND completed_at IS NULL "
            "AND result_type IS NULL AND result_id IS NULL)",
            name="ck_idempotency_result",
        ),
        CheckConstraint(
            "status NOT IN ('failed','uncertain') OR error_code IS NOT NULL",
            name="ck_idempotency_failure",
        ),
        CheckConstraint(
            "error_code IS NULL OR error_code ~ '^[a-z][a-z0-9_.-]{0,63}$'",
            name="ck_idempotency_error",
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    scope: Mapped[str] = mapped_column(String(100))
    key: Mapped[str] = mapped_column(String(200))
    fingerprint: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), server_default="in_progress")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    result_type: Mapped[str | None] = mapped_column(String(100))
    result_id: Mapped[UUID | None] = mapped_column()
    error_code: Mapped[str | None] = mapped_column(String(64))


class OutboxEvent(Base):
    __tablename__ = "outbox_events"
    __table_args__ = (
        CheckConstraint("event_type ~ '^[a-z][a-z0-9_.-]{0,99}$'", name="ck_outbox_type"),
        CheckConstraint(
            "status IN ('pending','processing','completed','failed')", name="ck_outbox_status"
        ),
        CheckConstraint("attempt_count >= 0", name="ck_outbox_attempts"),
        CheckConstraint(
            "(status = 'processing' AND claim_token IS NOT NULL AND claim_until IS NOT NULL) "
            "OR (status != 'processing' AND claim_token IS NULL AND claim_until IS NULL)",
            name="ck_outbox_claim",
        ),
        CheckConstraint(
            "(status = 'completed') = (completed_at IS NOT NULL)", name="ck_outbox_completed"
        ),
        CheckConstraint(
            "error_code IS NULL OR error_code ~ '^[a-z][a-z0-9_.-]{0,63}$'", name="ck_outbox_error"
        ),
        Index("ix_outbox_claim", "status", "available_at", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    event_type: Mapped[str] = mapped_column(String(100))
    aggregate_type: Mapped[str] = mapped_column(String(100))
    aggregate_id: Mapped[UUID] = mapped_column()
    # Safe reference snapshot only: no arbitrary response bodies or credentials.
    payload: Mapped[dict[str, str | int | bool | None]] = mapped_column(JSONB)
    deduplication_key: Mapped[str | None] = mapped_column(String(200), unique=True)
    status: Mapped[str] = mapped_column(String(16), server_default="pending")
    attempt_count: Mapped[int] = mapped_column(Integer, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    claim_token: Mapped[UUID | None] = mapped_column()
    claim_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(64))


class StoredFile(Base):
    __tablename__ = "stored_files"
    __table_args__ = (
        CheckConstraint("storage_key ~ '^[0-9a-f]{32}$'", name="ck_stored_file_key"),
        CheckConstraint("checksum_sha256 ~ '^[0-9a-f]{64}$'", name="ck_stored_file_checksum"),
        CheckConstraint("byte_size >= 0", name="ck_stored_file_size"),
        CheckConstraint("backend = 'local'", name="ck_stored_file_backend"),
        CheckConstraint("status IN ('stored','deleting','deleted')", name="ck_stored_file_status"),
        CheckConstraint(
            "(status = 'deleted') = (deleted_at IS NOT NULL)", name="ck_stored_file_deleted"
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    storage_key: Mapped[str] = mapped_column(String(32), unique=True)
    original_filename: Mapped[str | None] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(200))
    byte_size: Mapped[int] = mapped_column(BigInteger)
    checksum_sha256: Mapped[str] = mapped_column(String(64))
    backend: Mapped[str] = mapped_column(String(16), server_default="local")
    status: Mapped[str] = mapped_column(String(16), server_default="stored")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Reseller(Base):
    """Reseller eligibility of an ordinary verified customer; revocation keeps the row."""

    __tablename__ = "resellers"
    __table_args__ = (CheckConstraint("revision > 0", name="ck_reseller_revision"),)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    active: Mapped[bool] = mapped_column(Boolean)
    # Optimistic-concurrency token: editors submit the revision they read.
    revision: Mapped[int] = mapped_column(Integer, server_default="1")
    changed_by_admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class ResellerPrice(Base):
    """Append-only reseller price revisions for one immutable product version.

    `price_rial` NULL is an explicit "no reseller price" revision (ordinary price applies).
    `list_price_rial` snapshots the version's catalog price the reseller price was checked against.
    """

    __tablename__ = "reseller_prices"
    __table_args__ = (
        UniqueConstraint("product_version_id", "revision", name="uq_reseller_price_revision"),
        CheckConstraint("revision > 0", name="ck_reseller_price_revision"),
        CheckConstraint(
            "list_price_rial > 0 AND (price_rial IS NULL OR "
            "(price_rial > 0 AND price_rial <= list_price_rial))",
            name="ck_reseller_price_amount",
        ),
        Index(
            "uq_reseller_price_current",
            "product_version_id",
            unique=True,
            postgresql_where=text("is_current"),
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    product_version_id: Mapped[UUID] = mapped_column(ForeignKey("product_versions.id"))
    revision: Mapped[int] = mapped_column(Integer)
    price_rial: Mapped[int | None] = mapped_column(BigInteger)
    list_price_rial: Mapped[int] = mapped_column(BigInteger)
    is_current: Mapped[bool] = mapped_column(Boolean)
    created_by_admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class ServiceOrder(Base):
    """One service item per order; commercial terms are frozen on creation."""

    __tablename__ = "service_orders"
    __mapper_args__ = {"eager_defaults": False}
    __table_args__ = (
        CheckConstraint("kind IN ('purchase','renewal')", name="ck_order_kind"),
        CheckConstraint(
            "(kind = 'purchase' AND target_subscription_id IS NULL) OR "
            "(kind = 'renewal' AND target_subscription_id IS NOT NULL)",
            name="ck_order_target",
        ),
        ForeignKeyConstraint(
            ["target_subscription_id", "beneficiary_user_id"],
            ["subscriptions.id", "subscriptions.user_id"],
            name="fk_order_target_owner",
        ),
        CheckConstraint(
            "status IN ('pending','reserved','cancelled','invalidated','paid')",
            name="ck_order_status",
        ),
        CheckConstraint("traffic_bytes > 0 AND duration_days > 0", name="ck_order_entitlement"),
        CheckConstraint(
            "traffic_unit_bytes IN (1000000000, 1073741824)", name="ck_order_traffic_unit"
        ),
        CheckConstraint(
            "selling_price_rial > 0 AND service_amount_rial >= 0 AND "
            "service_amount_rial = selling_price_rial - discount_amount_rial "
            "AND cost_per_gb_rial >= 0",
            name="ck_order_money",
        ),
        # A reseller price is the order price, never a discount: discount codes cannot stack.
        CheckConstraint(
            "price_policy = 'catalog_version' OR (price_policy = 'reseller_price' AND "
            "discount_amount_rial = 0 AND discount_snapshot_id IS NULL)",
            name="ck_order_price_policy",
        ),
        CheckConstraint(
            "(status IN ('cancelled','invalidated')) = (closed_at IS NOT NULL)",
            name="ck_order_closed",
        ),
        CheckConstraint(
            "updated_at >= created_at AND closed_at >= created_at", name="ck_order_time"
        ),
        Index("ix_order_purchaser_time", "purchaser_user_id", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    purchaser_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    beneficiary_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    kind: Mapped[str] = mapped_column(String(16))
    target_subscription_id: Mapped[UUID | None] = mapped_column()
    status: Mapped[str] = mapped_column(String(16), server_default="pending")
    product_id: Mapped[UUID] = mapped_column(ForeignKey("products.id"))
    product_version_id: Mapped[UUID] = mapped_column(ForeignKey("product_versions.id"))
    traffic_bytes: Mapped[int] = mapped_column(BigInteger)
    duration_days: Mapped[int] = mapped_column(Integer)
    selling_price_rial: Mapped[int] = mapped_column(BigInteger)
    cost_per_gb_rial: Mapped[int] = mapped_column(BigInteger)
    # Snapshot of the version's unit, set by a database trigger: the COGS denominator. Deferred
    # and not RETURNING-fetched, like ProductVersion.traffic_unit_bytes.
    traffic_unit_bytes: Mapped[int] = mapped_column(
        BigInteger, server_default="1000000000", deferred=True
    )
    service_amount_rial: Mapped[int] = mapped_column(BigInteger)
    discount_amount_rial: Mapped[int] = mapped_column(BigInteger, server_default="0")
    discount_snapshot_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("discount_snapshots.id", use_alter=True, name="fk_order_discount")
    )
    price_policy: Mapped[str] = mapped_column(String(32), server_default="catalog_version")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OrderResellerQuote(Base):
    """The reseller price revision a `reseller_price` order was quoted from (immutable)."""

    __tablename__ = "order_reseller_quotes"
    order_id: Mapped[UUID] = mapped_column(ForeignKey("service_orders.id"), primary_key=True)
    reseller_price_id: Mapped[UUID] = mapped_column(ForeignKey("reseller_prices.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class WalletAccount(Base):
    __tablename__ = "wallet_accounts"
    __table_args__ = (
        UniqueConstraint("user_id", "source", name="uq_wallet_user_source"),
        CheckConstraint("source IN ('cash','promotional')", name="ck_wallet_source"),
        CheckConstraint("revision >= 0", name="ck_wallet_revision"),
    )
    account_id: Mapped[UUID] = mapped_column(ForeignKey("ledger_accounts.id"), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    source: Mapped[str] = mapped_column(String(16))
    # Serialization fence, never a cached balance.
    revision: Mapped[int] = mapped_column(BigInteger, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OrderFunding(Base):
    __tablename__ = "order_funding"
    __table_args__ = (
        CheckConstraint("mode IN ('cash','bonus','combined')", name="ck_funding_mode"),
        CheckConstraint(
            "cash_real_money_rial >= 0 AND cash_real_money_rial <= cash_contribution_rial",
            name="ck_funding_real_cash",
        ),
        CheckConstraint(
            "service_amount_rial >= 0 AND cash_contribution_rial >= 0 AND "
            "promotional_contribution_rial >= 0 AND bank_base_remainder_rial >= 0",
            name="ck_funding_amounts",
        ),
        CheckConstraint(
            "service_amount_rial::numeric = cash_contribution_rial::numeric + "
            "promotional_contribution_rial::numeric + bank_base_remainder_rial::numeric",
            name="ck_funding_total",
        ),
    )
    order_id: Mapped[UUID] = mapped_column(ForeignKey("service_orders.id"), primary_key=True)
    mode: Mapped[str] = mapped_column(String(16))
    service_amount_rial: Mapped[int] = mapped_column(BigInteger)
    cash_contribution_rial: Mapped[int] = mapped_column(BigInteger)
    promotional_contribution_rial: Mapped[int] = mapped_column(BigInteger)
    bank_base_remainder_rial: Mapped[int] = mapped_column(BigInteger)
    cash_real_money_rial: Mapped[int] = mapped_column(BigInteger, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CheckoutOffer(Base):
    """Server-side snapshot of one rendered checkout screen (Stage 4A, #51).

    The buttons carry only this id and a funding choice. Accepting it re-validates, inside the
    locked financial transactions, that the price, the plan version and each wallet
    contribution still equal what the customer saw; any difference refuses the tap before a
    hold or an attempt exists and asks for a fresh choice. Short-lived; never financial
    evidence.
    """

    __tablename__ = "checkout_offers"
    __table_args__ = (
        CheckConstraint(
            "price_rial > 0 AND cash_rial >= 0 AND promotional_rial >= 0",
            name="ck_checkout_offer_amounts",
        ),
        CheckConstraint(
            "order_id IS NOT NULL OR (product_id IS NOT NULL AND product_version_id IS NOT NULL)",
            name="ck_checkout_offer_target",
        ),
        CheckConstraint("expires_at > created_at", name="ck_checkout_offer_expiry"),
        Index("ix_checkout_offer_user_expiry", "user_id", "expires_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    order_id: Mapped[UUID | None] = mapped_column(ForeignKey("service_orders.id"))
    product_id: Mapped[UUID | None] = mapped_column(ForeignKey("products.id"))
    product_version_id: Mapped[UUID | None] = mapped_column(ForeignKey("product_versions.id"))
    target_subscription_id: Mapped[UUID | None] = mapped_column(ForeignKey("subscriptions.id"))
    gift: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    price_rial: Mapped[int] = mapped_column(BigInteger)
    cash_rial: Mapped[int] = mapped_column(BigInteger)
    promotional_rial: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class WalletHold(Base):
    __tablename__ = "wallet_holds"
    __table_args__ = (
        UniqueConstraint("order_id", "source", name="uq_hold_order_source"),
        ForeignKeyConstraint(
            ["user_id", "source"],
            ["wallet_accounts.user_id", "wallet_accounts.source"],
            name="fk_hold_wallet",
        ),
        CheckConstraint("amount_rial > 0", name="ck_hold_amount"),
        CheckConstraint("status IN ('active','released','consumed')", name="ck_hold_status"),
        CheckConstraint("(status = 'active') = (closed_at IS NULL)", name="ck_hold_closed"),
        CheckConstraint(
            "(status = 'consumed') = (consumed_entry_id IS NOT NULL)", name="ck_hold_consumed"
        ),
        CheckConstraint("closed_at >= created_at", name="ck_hold_time"),
        UniqueConstraint("consumed_entry_id", "user_id", "source", name="uq_hold_consumption"),
        Index(
            "ix_hold_wallet_active", "user_id", "source", postgresql_where=text("status = 'active'")
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    order_id: Mapped[UUID] = mapped_column(ForeignKey("service_orders.id"))
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    source: Mapped[str] = mapped_column(String(16))
    amount_rial: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(16), server_default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consumed_entry_id: Mapped[UUID | None] = mapped_column(ForeignKey("journal_entries.id"))


class Bank(Base):
    __tablename__ = "banks"
    __table_args__ = (CheckConstraint("key ~ '^[a-z0-9_-]{1,64}$'", name="ck_bank_key"),)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    key: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    icon_asset_id: Mapped[UUID | None] = mapped_column(ForeignKey("stored_files.id"))
    is_active: Mapped[bool] = mapped_column(server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BankDestination(Base):
    __tablename__ = "bank_destinations"
    __table_args__ = (
        CheckConstraint("kind IN ('card','account','iban')", name="ck_destination_kind"),
        CheckConstraint("priority >= 0", name="ck_destination_priority"),
        CheckConstraint(
            "transfer_fingerprint ~ '^[0-9a-f]{64}$'", name="ck_destination_fingerprint"
        ),
        # One live destination per receiving address; a replaced card (G1, 0036) keeps its row
        # and history but no longer holds the number.
        Index(
            "uq_destination_transfer_live",
            "transfer_fingerprint",
            unique=True,
            postgresql_where=text("replaced_at IS NULL"),
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    bank_id: Mapped[UUID] = mapped_column(ForeignKey("banks.id"))
    kind: Mapped[str] = mapped_column(String(16))
    details_file_id: Mapped[UUID] = mapped_column(ForeignKey("stored_files.id"))
    transfer_fingerprint: Mapped[str] = mapped_column(String(64))
    is_active: Mapped[bool] = mapped_column(server_default=text("true"))
    payment_eligible: Mapped[bool] = mapped_column(server_default=text("true"))
    priority: Mapped[int] = mapped_column(Integer, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # Set once, with a recorded replacement (0036); the card then stays inactive and not
    # payable. Deferred: quoting and matching never read it, so code paths that run during an
    # upgrade from an older schema keep working.
    replaced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), deferred=True)
    # Issue #78 (0038): set when a card with payment history is removed; it then stays inactive
    # and not payable, hidden from lists and pickers, with every attempt and SMS untouched.
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), deferred=True)


class PaymentRouteChange(Base):
    """Append-only history of receiving-card corrections and SMS route moves (G1, G2, §6.3).

    ``details_corrected``: a card's transfer details file was replaced by one with the same number
    (for example a corrected holder name); the destination trigger accepts a details change only
    with this row. ``destination_replaced``: the card was retired and ``replacement_destination_id``
    took over; a replaced card can never be active or payable again. ``mapping_copied`` and
    ``mapping_moved``: an SMS mapping was copied (or moved, disabling the source) with its stored
    account hash.
    """

    __tablename__ = "payment_route_changes"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('details_corrected','destination_replaced','mapping_copied','mapping_moved')",
            name="ck_route_change_kind",
        ),
        CheckConstraint(
            "(kind = 'details_corrected') = (previous_details_file_id IS NOT NULL "
            "AND details_file_id IS NOT NULL) AND "
            "(kind = 'destination_replaced') = (replacement_destination_id IS NOT NULL) AND "
            "(kind IN ('mapping_copied','mapping_moved')) = "
            "(source_mapping_id IS NOT NULL AND mapping_id IS NOT NULL) AND "
            "(kind IN ('mapping_copied','mapping_moved')) = (destination_id IS NULL)",
            name="ck_route_change_shape",
        ),
        CheckConstraint("length(trim(reason)) > 0", name="ck_route_change_reason"),
        Index(
            "uq_route_change_replaced",
            "destination_id",
            unique=True,
            postgresql_where=text("kind = 'destination_replaced'"),
        ),
        Index(
            "uq_route_change_replacement",
            "replacement_destination_id",
            unique=True,
            postgresql_where=text("kind = 'destination_replaced'"),
        ),
        Index("ix_route_change_destination", "destination_id", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    kind: Mapped[str] = mapped_column(String(24))
    destination_id: Mapped[UUID | None] = mapped_column(ForeignKey("bank_destinations.id"))
    previous_details_file_id: Mapped[UUID | None] = mapped_column(ForeignKey("stored_files.id"))
    details_file_id: Mapped[UUID | None] = mapped_column(ForeignKey("stored_files.id"))
    replacement_destination_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("bank_destinations.id")
    )
    source_mapping_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("sms_destination_mappings.id")
    )
    mapping_id: Mapped[UUID | None] = mapped_column(ForeignKey("sms_destination_mappings.id"))
    actor_admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"))
    reason: Mapped[str] = mapped_column(String(1000))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class PaymentPolicyVersion(Base):
    __tablename__ = "payment_policy_versions"
    __table_args__ = (
        CheckConstraint(
            (
                "window_seconds > 0 AND receipt_max_bytes > 0 AND sms_grace_seconds >= 0 AND late"
                "_window_seconds > 0"
            ),
            name="ck_policy_limits",
        ),
        CheckConstraint(
            "initial_uplift_rial >= 0 AND step_rial > 0 AND "
            "max_uplift_rial >= initial_uplift_rial AND initial_uplift_rial % 10 = 0 "
            "AND step_rial % 10 = 0 AND max_uplift_rial % 10 = 0",
            name="ck_policy_uplift",
        ),
        CheckConstraint(
            "jsonb_typeof(receipt_content_types) = 'array' AND "
            "jsonb_array_length(receipt_content_types) > 0 AND "
            'receipt_content_types <@ \'["image/jpeg","image/png","application/pdf"]\'::jsonb',
            name="ck_policy_receipt_types",
        ),
        Index(
            "uq_payment_policy_current",
            "is_current",
            unique=True,
            postgresql_where=text("is_current"),
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    window_seconds: Mapped[int] = mapped_column(Integer)
    sms_grace_seconds: Mapped[int] = mapped_column(Integer, server_default="900")
    late_window_seconds: Mapped[int] = mapped_column(Integer, server_default="3600")
    initial_uplift_rial: Mapped[int] = mapped_column(BigInteger)
    step_rial: Mapped[int] = mapped_column(BigInteger)
    max_uplift_rial: Mapped[int] = mapped_column(BigInteger)
    receipt_max_bytes: Mapped[int] = mapped_column(BigInteger)
    receipt_content_types: Mapped[list[str]] = mapped_column(JSONB)
    is_current: Mapped[bool] = mapped_column(server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PaymentAttempt(Base):
    __tablename__ = "payment_attempts"
    __table_args__ = (
        UniqueConstraint("id", "order_id", name="uq_attempt_order"),
        UniqueConstraint("id", "destination_id", "expected_amount_rial", name="uq_attempt_amount"),
        CheckConstraint(
            (
                "status IN ('awaiting_evidence','evidence_submitted','expired','cancelled','accep"
                "ted')"
            ),
            name="ck_attempt_status",
        ),
        CheckConstraint(
            "base_remainder_rial > 0 AND uplift_rial >= 0 AND "
            "expected_amount_rial::numeric = base_remainder_rial::numeric + uplift_rial",
            name="ck_attempt_money",
        ),
        CheckConstraint(
            "deadline > created_at AND closed_at >= created_at AND "
            "evidence_submitted_at >= created_at",
            name="ck_attempt_time",
        ),
        CheckConstraint(
            "(status IN ('expired','cancelled','accepted')) = (closed_at IS NOT NULL)",
            name="ck_attempt_closed",
        ),
        CheckConstraint("public_token ~ '^[A-Za-z0-9_-]{43}$'", name="ck_attempt_token"),
        # Time-bounded matching and fresh-amount ranking (0028).
        Index(
            "ix_payment_attempt_destination_amount",
            "destination_id",
            "expected_amount_rial",
            "created_at",
        ),
        Index("ix_payment_attempt_destination_time", "destination_id", "created_at"),
        Index(
            "uq_attempt_active_order",
            "order_id",
            unique=True,
            postgresql_where=text("status IN ('awaiting_evidence','evidence_submitted')"),
        ),
        Index("ix_attempt_deadline", "deadline"),
        # An attempt pays exactly one service order or one wallet top-up.
        CheckConstraint("(order_id IS NULL) != (topup_id IS NULL)", name="ck_attempt_target"),
        Index(
            "uq_attempt_active_topup",
            "topup_id",
            unique=True,
            postgresql_where=text("status IN ('awaiting_evidence','evidence_submitted')"),
        ),
        Index(
            "uq_attempt_accepted_topup",
            "topup_id",
            unique=True,
            postgresql_where=text("status = 'accepted' AND topup_id IS NOT NULL"),
        ),
        Index(
            "ix_attempt_topup_time",
            "topup_id",
            "created_at",
            postgresql_where=text("topup_id IS NOT NULL"),
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    order_id: Mapped[UUID | None] = mapped_column(ForeignKey("order_funding.order_id"))
    topup_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("wallet_topups.id", name="fk_attempt_topup")
    )
    destination_id: Mapped[UUID] = mapped_column(ForeignKey("bank_destinations.id"))
    policy_version_id: Mapped[UUID] = mapped_column(ForeignKey("payment_policy_versions.id"))
    bank_name: Mapped[str] = mapped_column(String(200))
    bank_icon_asset_id: Mapped[UUID | None] = mapped_column(ForeignKey("stored_files.id"))
    destination_kind: Mapped[str] = mapped_column(String(16))
    base_remainder_rial: Mapped[int] = mapped_column(BigInteger)
    uplift_rial: Mapped[int] = mapped_column(BigInteger)
    expected_amount_rial: Mapped[int] = mapped_column(BigInteger)
    public_token: Mapped[str] = mapped_column(String(43), unique=True)
    status: Mapped[str] = mapped_column(String(24), server_default="awaiting_evidence")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    evidence_submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CustomerPaymentSession(Base):
    """Short-lived browser authorization for exactly one owned payment attempt."""

    __tablename__ = "customer_payment_sessions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["attempt_id", "order_id"],
            ["payment_attempts.id", "payment_attempts.order_id"],
            name="fk_customer_payment_session_attempt_order",
        ),
        CheckConstraint(
            "credential_digest ~ '^[0-9a-f]{64}$'",
            name="ck_customer_payment_session_credential",
        ),
        CheckConstraint(
            "init_data_digest ~ '^[0-9a-f]{64}$'",
            name="ck_customer_payment_session_init_data",
        ),
        CheckConstraint("expires_at > created_at", name="ck_customer_payment_session_expiry"),
        CheckConstraint(
            "revoked_at IS NULL OR revoked_at >= created_at",
            name="ck_customer_payment_session_revocation",
        ),
        Index("ix_customer_payment_session_user_expiry", "user_id", "expires_at"),
        Index("ix_customer_payment_session_expiry", "expires_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    order_id: Mapped[UUID | None] = mapped_column(ForeignKey("service_orders.id"))
    attempt_id: Mapped[UUID] = mapped_column()
    credential_digest: Mapped[str] = mapped_column(String(64), unique=True)
    init_data_digest: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AmountReservation(Base):
    __tablename__ = "amount_reservations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["attempt_id", "destination_id", "exact_amount_rial"],
            [
                "payment_attempts.id",
                "payment_attempts.destination_id",
                "payment_attempts.expected_amount_rial",
            ],
            name="fk_reservation_amount",
        ),
        CheckConstraint("status IN ('held','released')", name="ck_reservation_status"),
        CheckConstraint(
            "(status = 'released') = (released_at IS NOT NULL) AND released_at >= created_at",
            name="ck_reservation_release",
        ),
        Index(
            "uq_reservation_held_amount",
            "destination_id",
            "exact_amount_rial",
            unique=True,
            postgresql_where=text("status = 'held'"),
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    attempt_id: Mapped[UUID] = mapped_column(unique=True)
    destination_id: Mapped[UUID] = mapped_column()
    exact_amount_rial: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(16), server_default="held")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LatePaymentClaim(Base):
    __tablename__ = "late_payment_claims"
    __table_args__ = (CheckConstraint("status = 'manual_review'", name="ck_late_claim_status"),)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    attempt_id: Mapped[UUID] = mapped_column(ForeignKey("payment_attempts.id"), unique=True)
    claimant_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(24), server_default="manual_review")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PaymentReceipt(Base):
    __tablename__ = "payment_receipts"
    __table_args__ = (
        CheckConstraint("submission_type IN ('normal','late')", name="ck_receipt_type"),
        CheckConstraint(
            "(submission_type = 'late') = (late_claim_id IS NOT NULL)", name="ck_receipt_claim"
        ),
        CheckConstraint(
            "byte_size > 0 AND checksum_sha256 ~ '^[0-9a-f]{64}$'", name="ck_receipt_metadata"
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    attempt_id: Mapped[UUID] = mapped_column(ForeignKey("payment_attempts.id"))
    uploader_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    file_id: Mapped[UUID] = mapped_column(ForeignKey("stored_files.id"), unique=True)
    submission_type: Mapped[str] = mapped_column(String(16))
    late_claim_id: Mapped[UUID | None] = mapped_column(ForeignKey("late_payment_claims.id"))
    content_type: Mapped[str] = mapped_column(String(200))
    byte_size: Mapped[int] = mapped_column(BigInteger)
    checksum_sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SmsPolicy(Base):
    __tablename__ = "sms_policies"
    __table_args__ = (
        Index(
            "uq_sms_policy_current", "is_current", unique=True, postgresql_where=text("is_current")
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    settings: Mapped[dict[str, object]] = mapped_column(JSONB)
    is_current: Mapped[bool] = mapped_column(server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SmsDevice(Base):
    __tablename__ = "sms_devices"
    __table_args__ = (
        CheckConstraint(
            "health IN ('ONLINE','STALE','OFFLINE','DISABLED')", name="ck_sms_device_health"
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    external_id: Mapped[str] = mapped_column(String(200), unique=True)
    label: Mapped[str] = mapped_column(String(200))
    signing_key_file_id: Mapped[UUID] = mapped_column(ForeignKey("stored_files.id"))
    enabled: Mapped[bool] = mapped_column(server_default=text("true"))
    health: Mapped[str] = mapped_column(String(16), server_default="OFFLINE")
    last_authenticated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_sms_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_app_start_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ping_status: Mapped[str | None] = mapped_column(String(8))
    # Superseded by sms_connectivity_incidents (#44); kept for history, no longer written.
    outage_id: Mapped[UUID | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # Issue #78 (0038): a removed phone with history; disabled for good until re-enrolled with a
    # new signing key.
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), deferred=True)


class SmsDevicePing(Base):
    """Latest authenticated Ping of a phone, kept apart from ``sms_devices`` (#44)."""

    __tablename__ = "sms_device_pings"
    __table_args__ = (
        CheckConstraint(
            "observed_interval_seconds IS NULL OR observed_interval_seconds > 0",
            name="ck_sms_device_ping_interval",
        ),
    )
    device_id: Mapped[UUID] = mapped_column(ForeignKey("sms_devices.id"), primary_key=True)
    # Server receive time; sms_devices.last_heartbeat_at keeps the signed send time.
    last_received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The phone's fixed Ping interval as observed from arrivals (smoothed); never set by us.
    observed_interval_seconds: Mapped[int | None] = mapped_column(Integer)
    # Allow-listed numeric results of the last Ping's health checks (no free text).
    health_checks: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class SmsConnectivityIncident(Base):
    """One outage episode of a phone, edited in place until 60 minutes of steady contact."""

    __tablename__ = "sms_connectivity_incidents"
    __table_args__ = (
        CheckConstraint("state IN ('OFFLINE','RESUMED')", name="ck_sms_incident_state"),
        CheckConstraint("revision > 0 AND outage_count > 0", name="ck_sms_incident_counters"),
        CheckConstraint(
            "(closed_at IS NULL) = (closed_reason IS NULL) AND "
            "(closed_reason IS NULL OR closed_reason IN ('STABLE','DISABLED'))",
            name="ck_sms_incident_closed",
        ),
        Index(
            "uq_sms_incident_open",
            "device_id",
            unique=True,
            postgresql_where=text("closed_at IS NULL"),
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    device_id: Mapped[UUID] = mapped_column(ForeignKey("sms_devices.id"))
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_reason: Mapped[str | None] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(16))
    revision: Mapped[int] = mapped_column(Integer, server_default="1")
    outage_count: Mapped[int] = mapped_column(Integer, server_default="1")
    last_contact_before_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_offline_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_resumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    healthy_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_contact_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class OrderStatusNotice(Base):
    """#50B: the one Telegram status message of an order for one recipient, edited in place.

    It moves from payment accepted to a delayed/follow-up state and to the final result; a
    lower stage never overwrites a higher one. A failed edit (deleted message) allows one
    replacement. `first_sent_at` is when Telegram accepted the current message (the 48-hour
    delete limit counts from it); `completed_at` is when its final successful state was
    confirmed (the chat cleanup counts from it). Only ids and stages are stored, never text.
    """

    __tablename__ = "order_status_notices"
    __table_args__ = (
        UniqueConstraint("order_id", "recipient_user_id", name="uq_order_status_notice"),
        CheckConstraint("status IN ('idle','sending','sent')", name="ck_order_notice_status"),
        CheckConstraint(
            "(status = 'sending') = (claim_until IS NOT NULL AND claim_token IS NOT NULL)",
            name="ck_order_notice_claim",
        ),
        CheckConstraint(
            "status <> 'sent' OR (telegram_message_id IS NOT NULL AND chat_id IS NOT NULL "
            "AND first_sent_at IS NOT NULL)",
            name="ck_order_notice_message",
        ),
        CheckConstraint(
            "stage BETWEEN 0 AND 3 AND replacements BETWEEN 0 AND 1",
            name="ck_order_notice_counters",
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    order_id: Mapped[UUID] = mapped_column(ForeignKey("service_orders.id"))
    recipient_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(16), server_default="idle")
    stage: Mapped[int] = mapped_column(Integer, server_default="0")
    chat_id: Mapped[int | None] = mapped_column(BigInteger)
    telegram_message_id: Mapped[int | None] = mapped_column(BigInteger)
    replacements: Mapped[int] = mapped_column(Integer, server_default="0")
    claim_token: Mapped[UUID | None] = mapped_column()
    claim_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class ReferralNotice(Base):
    """Stage 5.5 (#86): a referrer's one Telegram message per kind, edited within a window.

    `invite` counts unique valid new referrals; `commission` counts commission-paying purchases
    and sums the commission actually credited to the cash wallet (integer rial). A window is
    fixed: it starts with its first counted event and ends 60 minutes later, never extended;
    the next event after it opens a new window and a new message. `claim_token` (the delivery
    row) serializes concurrent workers; only ids and totals are stored, never text.
    """

    __tablename__ = "referral_notices"
    __table_args__ = (
        UniqueConstraint("referrer_user_id", "kind", name="uq_referral_notice"),
        CheckConstraint("kind IN ('invite','commission')", name="ck_referral_notice_kind"),
        CheckConstraint("status IN ('idle','sending','sent')", name="ck_referral_notice_status"),
        CheckConstraint(
            "(status = 'sending') = (claim_until IS NOT NULL AND claim_token IS NOT NULL)",
            name="ck_referral_notice_claim",
        ),
        CheckConstraint(
            "status <> 'sent' OR (telegram_message_id IS NOT NULL AND chat_id IS NOT NULL)",
            name="ck_referral_notice_message",
        ),
        CheckConstraint(
            "item_count >= 0 AND total_rial >= 0 AND (kind = 'commission' OR total_rial = 0)",
            name="ck_referral_notice_totals",
        ),
        CheckConstraint(
            "(window_started_at IS NULL) = (window_ends_at IS NULL) "
            "AND (window_ends_at IS NULL OR window_ends_at > window_started_at)",
            name="ck_referral_notice_window",
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    referrer_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    kind: Mapped[str] = mapped_column(String(16))
    window_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    window_ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    item_count: Mapped[int] = mapped_column(Integer, server_default="0")
    total_rial: Mapped[int] = mapped_column(BigInteger, server_default="0")
    status: Mapped[str] = mapped_column(String(16), server_default="idle")
    chat_id: Mapped[int | None] = mapped_column(BigInteger)
    telegram_message_id: Mapped[int | None] = mapped_column(BigInteger)
    claim_token: Mapped[UUID | None] = mapped_column()
    claim_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class ReferralNoticeItem(Base):
    """One counted referral event (its outbox intent): counted at most once, in one window."""

    __tablename__ = "referral_notice_items"
    __table_args__ = (
        CheckConstraint("kind IN ('invite','commission')", name="ck_referral_item_kind"),
        CheckConstraint(
            "amount_rial >= 0 AND (kind = 'commission' OR amount_rial = 0)",
            name="ck_referral_item_amount",
        ),
    )
    event_id: Mapped[UUID] = mapped_column(ForeignKey("outbox_events.id"), primary_key=True)
    notice_id: Mapped[UUID] = mapped_column(ForeignKey("referral_notices.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16))
    window_started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    amount_rial: Mapped[int] = mapped_column(BigInteger, server_default="0")
    counted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class SmsIncidentNotice(Base):
    """Per-admin Telegram copy of one incident; edited to the incident's latest revision."""

    __tablename__ = "sms_incident_notices"
    __table_args__ = (
        UniqueConstraint("incident_id", "recipient_user_id", name="uq_sms_incident_notice"),
        CheckConstraint(
            "status IN ('pending','sending','sent','editing','uncertain','failed','revoked')",
            name="ck_sms_notice_status",
        ),
        CheckConstraint(
            "(status IN ('sending','editing')) = (claim_until IS NOT NULL AND "
            "claim_token IS NOT NULL)",
            name="ck_sms_notice_claim",
        ),
        CheckConstraint(
            "status NOT IN ('sent','editing') OR telegram_message_id IS NOT NULL",
            name="ck_sms_notice_message",
        ),
        CheckConstraint(
            "attempt_count >= 0 AND replacements BETWEEN 0 AND 1 AND rendered_revision >= 0",
            name="ck_sms_notice_counters",
        ),
        CheckConstraint(
            "error_code IS NULL OR error_code ~ '^[a-z][a-z0-9_.-]{0,63}$'",
            name="ck_sms_notice_error",
        ),
        Index("ix_sms_notice_due", "status", "next_attempt_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    incident_id: Mapped[UUID] = mapped_column(ForeignKey("sms_connectivity_incidents.id"))
    recipient_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(16), server_default="pending")
    telegram_message_id: Mapped[int | None] = mapped_column(BigInteger)
    rendered_revision: Mapped[int] = mapped_column(Integer, server_default="0")
    claim_token: Mapped[UUID | None] = mapped_column()
    claim_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempt_count: Mapped[int] = mapped_column(Integer, server_default="0")
    replacements: Mapped[int] = mapped_column(Integer, server_default="0")
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    error_code: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class BankParser(Base):
    __tablename__ = "bank_parsers"
    __table_args__ = (
        CheckConstraint("mode IN ('OFF','SHADOW','AUTO')", name="ck_bank_parser_mode"),
        CheckConstraint("version > 0", name="ck_bank_parser_version"),
    )
    bank_id: Mapped[UUID] = mapped_column(ForeignKey("banks.id"), primary_key=True)
    parser_key: Mapped[str] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(Integer, server_default="1")
    profile: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    mode: Mapped[str] = mapped_column(String(8), server_default="SHADOW")
    suspended: Mapped[bool] = mapped_column(server_default=text("false"))
    incident_id: Mapped[UUID | None] = mapped_column()
    activated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # Issue #78 (0038): a removed parser whose bank has SMS events; it stays OFF until saved
    # again, and then starts in SHADOW like a new parser.
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), deferred=True)


class SmsSender(Base):
    __tablename__ = "sms_senders"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    identity: Mapped[str] = mapped_column(String(200), unique=True)
    bank_id: Mapped[UUID] = mapped_column(ForeignKey("bank_parsers.bank_id"))
    is_test: Mapped[bool] = mapped_column(server_default=text("false"))
    enabled: Mapped[bool] = mapped_column(server_default=text("true"))


class SmsDestinationMapping(Base):
    __tablename__ = "sms_destination_mappings"
    __table_args__ = (
        UniqueConstraint(
            "destination_id", "device_id", "sim_number", "account_hash", name="uq_sms_mapping"
        ),
        CheckConstraint(
            "sim_number > 0 AND account_hash ~ '^[0-9a-f]{64}$'", name="ck_sms_mapping"
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    destination_id: Mapped[UUID] = mapped_column(ForeignKey("bank_destinations.id"))
    device_id: Mapped[UUID] = mapped_column(ForeignKey("sms_devices.id"))
    sim_number: Mapped[int] = mapped_column(Integer)
    account_hash: Mapped[str] = mapped_column(String(64))
    enabled: Mapped[bool] = mapped_column(server_default=text("true"))
    # Issue #78 (0038): a removed mapping with history; always disabled while archived.
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), deferred=True)


class SmsEvent(Base):
    __tablename__ = "sms_events"
    __table_args__ = (
        UniqueConstraint("device_id", "gateway_event_id", name="uq_sms_event"),
        UniqueConstraint("device_id", "message_id", name="uq_sms_message"),
        UniqueConstraint("device_id", "fingerprint", name="uq_sms_fingerprint"),
        CheckConstraint(
            "event_type IN ('sms:received','system:ping','app:started')", name="ck_sms_event_type"
        ),
        Index("ix_sms_event_time", "received_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    device_id: Mapped[UUID] = mapped_column(ForeignKey("sms_devices.id"))
    gateway_event_id: Mapped[str] = mapped_column(String(200))
    webhook_id: Mapped[str] = mapped_column(String(200))
    event_type: Mapped[str] = mapped_column(String(32))
    message_id: Mapped[str | None] = mapped_column(String(200))
    sender: Mapped[str | None] = mapped_column(String(200))
    recipient: Mapped[str | None] = mapped_column(String(200))
    sim_number: Mapped[int | None] = mapped_column(Integer)
    device_received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    signature_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    fingerprint: Mapped[str] = mapped_column(String(64))
    raw_checksum: Mapped[str] = mapped_column(String(64))
    raw_file_id: Mapped[UUID] = mapped_column(ForeignKey("stored_files.id"), unique=True)
    bank_id: Mapped[UUID | None] = mapped_column(ForeignKey("bank_parsers.bank_id"))
    is_test: Mapped[bool] = mapped_column()
    # Authentication-time parser snapshot cannot be promoted by subsequent configuration.
    parser_key: Mapped[str | None] = mapped_column(String(64))
    parser_version: Mapped[int | None] = mapped_column(Integer)
    parser_profile: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    mode_at_ingest: Mapped[str] = mapped_column(String(8))


class SmsProcessing(Base):
    __tablename__ = "sms_processing"
    __table_args__ = (
        Index("ix_sms_processing_bank_time", "bank_id", "created_at"),
        Index("ix_sms_processing_destination_bank_time", "destination_id", "bank_at"),
        # Unmatched-deposit administration pages bank credits by outcome and time.
        Index(
            "ix_sms_processing_credit_outcome",
            "outcome",
            "created_at",
            postgresql_where=text("category = 'CREDIT'"),
        ),
    )
    event_id: Mapped[UUID] = mapped_column(ForeignKey("sms_events.id"), primary_key=True)
    bank_id: Mapped[UUID | None] = mapped_column(ForeignKey("banks.id"))
    # Safe parsed values; account is represented only by a hash.
    interpretation: Mapped[dict[str, object]] = mapped_column(JSONB)
    category: Mapped[str] = mapped_column(String(16))
    amount_rial: Mapped[int | None] = mapped_column(BigInteger)
    account_hash: Mapped[str | None] = mapped_column(String(64))
    bank_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    destination_id: Mapped[UUID | None] = mapped_column(ForeignKey("bank_destinations.id"))
    outcome: Mapped[str] = mapped_column(String(24))
    reasons: Mapped[list[str]] = mapped_column(JSONB)
    candidate_ids: Mapped[list[str]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PaymentReview(Base):
    __tablename__ = "payment_reviews"
    __table_args__ = (
        CheckConstraint(
            "decision IS NULL OR decision IN ('ACCEPT','CASH_CREDIT','REJECT','AUTO_ACCEPT')",
            name="ck_review_decision",
        ),
        CheckConstraint("(decision IS NULL) = (decided_at IS NULL)", name="ck_review_final"),
        CheckConstraint(
            "customer_reason IS NULL OR "
            "(coalesce(decision, '') = 'REJECT' AND length(btrim(customer_reason)) > 0)",
            name="ck_review_customer_reason",
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    attempt_id: Mapped[UUID] = mapped_column(ForeignKey("payment_attempts.id"), unique=True)
    reasons: Mapped[list[str]] = mapped_column(JSONB)
    decision: Mapped[str | None] = mapped_column(String(16))
    actor_admin_id: Mapped[UUID | None] = mapped_column(ForeignKey("admins.id"))
    # Internal reviewer note (audit); never shown to the customer by itself.
    note: Mapped[str | None] = mapped_column(String(2000))
    # Rejection text written for the customer (0031). NULL only on reviews rejected before
    # 0031, whose note was then the customer-facing reason (see customer_visible_reason).
    customer_reason: Mapped[str | None] = mapped_column(String(2000))
    actual_amount_rial: Mapped[int | None] = mapped_column(BigInteger)
    override_reason: Mapped[str | None] = mapped_column(String(2000))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Reason code -> ISO time it was first flagged; reasons stay historical, not current facts.
    reason_seen_at: Mapped[dict[str, str]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb")
    )

    def customer_visible_reason(self) -> str | None:
        """The only rejection text customer views may show; None unless rejected.

        Every rejection since 0031 stores `customer_reason`. A rejected review without one
        predates it: its note was the reason shown to the buyer then, so it stays visible
        exactly as before (no backfill; finalized reviews are immutable)."""
        if self.decision != "REJECT":
            return None
        return self.customer_reason if self.customer_reason is not None else self.note


class ReviewSmsEvidence(Base):
    __tablename__ = "review_sms_evidence"
    review_id: Mapped[UUID] = mapped_column(ForeignKey("payment_reviews.id"), primary_key=True)
    event_id: Mapped[UUID] = mapped_column(ForeignKey("sms_events.id"), primary_key=True)


class AcceptedPayment(Base):
    __tablename__ = "accepted_payments"
    __table_args__ = (
        CheckConstraint("amount_rial > 0", name="ck_accepted_amount"),
        CheckConstraint(
            "purpose IN ('ORDER','CASH_WALLET','TOPUP') AND provenance IN ('AUTO','MANUAL')",
            name="ck_accepted_type",
        ),
        CheckConstraint(
            "(provenance = 'MANUAL') = (actor_admin_id IS NOT NULL)", name="ck_accepted_actor"
        ),
        UniqueConstraint("destination_id", "bank_reference", name="uq_accepted_bank_reference"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    review_id: Mapped[UUID] = mapped_column(ForeignKey("payment_reviews.id"), unique=True)
    sms_event_id: Mapped[UUID | None] = mapped_column(ForeignKey("sms_events.id"), unique=True)
    destination_id: Mapped[UUID] = mapped_column(ForeignKey("bank_destinations.id"))
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    amount_rial: Mapped[int] = mapped_column(BigInteger)
    purpose: Mapped[str] = mapped_column(String(16))
    provenance: Mapped[str] = mapped_column(String(8))
    actor_admin_id: Mapped[UUID | None] = mapped_column(ForeignKey("admins.id"))
    bank_reference: Mapped[str | None] = mapped_column(String(200))
    journal_entry_id: Mapped[UUID] = mapped_column(ForeignKey("journal_entries.id"), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PaymentAllocation(Base):
    __tablename__ = "payment_allocations"
    __table_args__ = (
        CheckConstraint("bank_base_rial > 0 AND uplift_rial >= 0", name="ck_allocation_amounts"),
    )
    payment_id: Mapped[UUID] = mapped_column(ForeignKey("accepted_payments.id"), primary_key=True)
    attempt_id: Mapped[UUID] = mapped_column(ForeignKey("payment_attempts.id"), unique=True)
    order_id: Mapped[UUID] = mapped_column(ForeignKey("service_orders.id"), unique=True)
    bank_base_rial: Mapped[int] = mapped_column(BigInteger)
    uplift_rial: Mapped[int] = mapped_column(BigInteger)


class PaymentReceiptConsumption(Base):
    __tablename__ = "payment_receipt_consumptions"
    checksum_sha256: Mapped[str] = mapped_column(String(64), unique=True)
    receipt_id: Mapped[UUID] = mapped_column(ForeignKey("payment_receipts.id"), primary_key=True)
    payment_id: Mapped[UUID] = mapped_column(ForeignKey("accepted_payments.id"))


class PaymentReceiptExclusion(Base):
    """A receipt an admin explicitly kept out of one manual decision (append-only)."""

    __tablename__ = "payment_receipt_exclusions"
    __table_args__ = (
        CheckConstraint(
            "length(trim(reason)) BETWEEN 10 AND 2000", name="ck_receipt_exclusion_reason"
        ),
    )
    review_id: Mapped[UUID] = mapped_column(ForeignKey("payment_reviews.id"), primary_key=True)
    receipt_id: Mapped[UUID] = mapped_column(ForeignKey("payment_receipts.id"), primary_key=True)
    actor_admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"))
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class OrderSettlement(Base):
    __tablename__ = "order_settlements"
    # Business reporting aggregates settled sales by settlement time.
    __table_args__ = (Index("ix_order_settlement_time", "created_at"),)
    order_id: Mapped[UUID] = mapped_column(ForeignKey("service_orders.id"), primary_key=True)
    payment_id: Mapped[UUID | None] = mapped_column(ForeignKey("accepted_payments.id"), unique=True)
    journal_entry_id: Mapped[UUID] = mapped_column(ForeignKey("journal_entries.id"), unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class SmsEvidenceConsumption(Base):
    """The one financial effect of an SMS: an accepted payment or a wallet reconciliation."""

    __tablename__ = "sms_evidence_consumptions"
    __table_args__ = (
        CheckConstraint(
            "num_nonnulls(payment_id, reconciliation_id) = 1",
            name="ck_sms_consumption_single_effect",
        ),
    )
    event_id: Mapped[UUID] = mapped_column(ForeignKey("sms_events.id"), primary_key=True)
    payment_id: Mapped[UUID | None] = mapped_column(ForeignKey("accepted_payments.id"))
    reconciliation_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("sms_credit_reconciliations.id"), unique=True
    )


class SmsCreditReconciliation(Base):
    """An unmatched bank credit an admin verified and credited to one CASH wallet (#41)."""

    __tablename__ = "sms_credit_reconciliations"
    __table_args__ = (
        CheckConstraint("amount_rial > 0", name="ck_sms_reconciliation_amount"),
        CheckConstraint(
            "length(trim(reason)) BETWEEN 10 AND 2000", name="ck_sms_reconciliation_reason"
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    event_id: Mapped[UUID] = mapped_column(ForeignKey("sms_events.id"), unique=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    destination_id: Mapped[UUID] = mapped_column(ForeignKey("bank_destinations.id"))
    amount_rial: Mapped[int] = mapped_column(BigInteger)
    journal_entry_id: Mapped[UUID] = mapped_column(ForeignKey("journal_entries.id"), unique=True)
    actor_admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"))
    reason: Mapped[str] = mapped_column(Text)
    bank_reference: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class SmsCreditNote(Base):
    """Append-only admin note on a bank credit; ``reviewed`` marks it checked."""

    __tablename__ = "sms_credit_notes"
    __table_args__ = (
        CheckConstraint("length(trim(note)) BETWEEN 3 AND 2000", name="ck_sms_credit_note"),
        Index("ix_sms_credit_note_event", "event_id", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    event_id: Mapped[UUID] = mapped_column(ForeignKey("sms_events.id"))
    actor_admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"))
    reviewed: Mapped[bool] = mapped_column()
    note: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class DiscountCode(Base):
    __tablename__ = "discount_codes"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    code: Mapped[str] = mapped_column(String(64), unique=True)
    enabled: Mapped[bool] = mapped_column(server_default=text("true"))
    revision: Mapped[int] = mapped_column(BigInteger, server_default="0")


class DiscountPolicy(Base):
    __tablename__ = "discount_policies"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    code_id: Mapped[UUID] = mapped_column(ForeignKey("discount_codes.id"), index=True)
    settings: Mapped[dict[str, object]] = mapped_column(JSONB)
    actor_admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class DiscountSnapshot(Base):
    __tablename__ = "discount_snapshots"
    __table_args__ = (CheckConstraint("amount_rial >= 0", name="ck_discount_snapshot_amount"),)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    order_id: Mapped[UUID] = mapped_column(ForeignKey("service_orders.id"), index=True)
    policy_id: Mapped[UUID] = mapped_column(ForeignKey("discount_policies.id"))
    amount_rial: Mapped[int] = mapped_column(BigInteger)
    eligibility_basis: Mapped[dict[str, object]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class DiscountRedemption(Base):
    __tablename__ = "discount_redemptions"
    order_id: Mapped[UUID] = mapped_column(
        ForeignKey("order_settlements.order_id"), primary_key=True
    )
    code_id: Mapped[UUID] = mapped_column(ForeignKey("discount_codes.id"), index=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), index=True)
    snapshot_id: Mapped[UUID] = mapped_column(ForeignKey("discount_snapshots.id"), unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class PromotionalGrant(Base):
    __tablename__ = "promotional_grants"
    __table_args__ = (
        UniqueConstraint("user_id", "journal_entry_id", name="uq_promo_credit"),
        CheckConstraint("amount_rial > 0", name="ck_promo_grant_amount"),
        CheckConstraint(
            "source IN ('manual','campaign','compensation','ledger','legacy','topup_bonus')",
            name="ck_promo_source",
        ),
        Index("ix_promo_user_expiry", "user_id", "expires_at", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    amount_rial: Mapped[int] = mapped_column(BigInteger)
    source: Mapped[str] = mapped_column(String(24))
    reason: Mapped[str] = mapped_column(String(1000))
    actor_admin_id: Mapped[UUID | None] = mapped_column(ForeignKey("admins.id"))
    journal_entry_id: Mapped[UUID | None] = mapped_column(ForeignKey("journal_entries.id"))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    __mapper_args__ = {"eager_defaults": True}


class PromotionalAllocation(Base):
    __tablename__ = "promotional_allocations"
    __table_args__ = (CheckConstraint("amount_rial > 0", name="ck_promo_allocation_amount"),)
    hold_id: Mapped[UUID] = mapped_column(ForeignKey("wallet_holds.id"), primary_key=True)
    grant_id: Mapped[UUID] = mapped_column(ForeignKey("promotional_grants.id"), primary_key=True)
    amount_rial: Mapped[int] = mapped_column(BigInteger)


class PromotionalAdjustment(Base):
    __tablename__ = "promotional_adjustments"
    __table_args__ = (CheckConstraint("amount_rial > 0", name="ck_promo_adjustment_amount"),)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    grant_id: Mapped[UUID] = mapped_column(ForeignKey("promotional_grants.id"), index=True)
    amount_rial: Mapped[int] = mapped_column(BigInteger)
    journal_entry_id: Mapped[UUID] = mapped_column(ForeignKey("journal_entries.id"))
    reason: Mapped[str] = mapped_column(String(24))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class ReferralRelationship(Base):
    __tablename__ = "referral_relationships"
    __table_args__ = (CheckConstraint("user_id != referrer_id", name="ck_referral_not_self"),)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    referrer_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class ReferralPolicy(Base):
    __tablename__ = "referral_policies"
    __table_args__ = (CheckConstraint("rate_bps BETWEEN 0 AND 10000", name="ck_referral_rate"),)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    rate_bps: Mapped[int] = mapped_column(Integer)
    actor_admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class ReferralCommission(Base):
    __tablename__ = "referral_commissions"
    __table_args__ = (
        CheckConstraint("base_rial >= 0 AND amount_rial >= 0", name="ck_commission_amount"),
    )
    order_id: Mapped[UUID] = mapped_column(
        ForeignKey("order_settlements.order_id"), primary_key=True
    )
    referrer_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), index=True)
    policy_id: Mapped[UUID] = mapped_column(ForeignKey("referral_policies.id"))
    base_rial: Mapped[int] = mapped_column(BigInteger)
    amount_rial: Mapped[int] = mapped_column(BigInteger)
    journal_entry_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("journal_entries.id"), unique=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class CustomerControlEvent(Base):
    __tablename__ = "customer_control_events"
    __table_args__ = (Index("ix_control_target_time", "user_id", "created_at"),)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    actor_admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"))
    action: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(String(1000))
    details: Mapped[dict[str, object]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class CustomerBlock(Base):
    __tablename__ = "customer_blocks"
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    blocked: Mapped[bool] = mapped_column()
    event_id: Mapped[UUID] = mapped_column(ForeignKey("customer_control_events.id"))


class CustomerConfiguration(Base):
    __tablename__ = "customer_configurations"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('channels','guides','support','notifications','maintenance','content',"
            "'wallet','checkout','brand','chat_retention')",
            name="ck_customer_config_kind",
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    kind: Mapped[str] = mapped_column(String(16), index=True)
    settings: Mapped[dict[str, object]] = mapped_column(JSONB)
    actor_admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class BotAppearanceSetting(Base):
    __tablename__ = "bot_appearance_settings"
    __table_args__ = (CheckConstraint("id = 1", name="ck_bot_appearance_singleton"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    premium_enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    updated_by_admin_id: Mapped[UUID | None] = mapped_column(ForeignKey("admins.id"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.clock_timestamp(),
        onupdate=func.clock_timestamp(),
    )


class SemanticEmoji(Base):
    __tablename__ = "semantic_emojis"
    __table_args__ = (
        CheckConstraint("semantic_key ~ '^[a-z][a-z0-9_]{0,63}$'", name="ck_semantic_emoji_key"),
        CheckConstraint("length(trim(unicode_fallback)) > 0", name="ck_semantic_emoji_fallback"),
        CheckConstraint("display_order >= 0", name="ck_semantic_emoji_order"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    semantic_key: Mapped[str] = mapped_column(String(64), unique=True)
    unicode_fallback: Mapped[str] = mapped_column(String(32))
    custom_emoji_id: Mapped[str | None] = mapped_column(String(64))
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    message_available: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    button_available: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    description: Mapped[str | None] = mapped_column(String(300))
    display_order: Mapped[int] = mapped_column(Integer, server_default="0")
    updated_by_admin_id: Mapped[UUID | None] = mapped_column(ForeignKey("admins.id"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.clock_timestamp(),
        onupdate=func.clock_timestamp(),
    )


class BotAppearanceEvent(Base):
    __tablename__ = "bot_appearance_events"
    __table_args__ = (
        CheckConstraint(
            "action IN ('master_changed','mapping_changed','mapping_removed','mapping_reset')",
            name="ck_bot_appearance_event_action",
        ),
        Index("ix_bot_appearance_event_time", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    actor_admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"))
    semantic_key: Mapped[str | None] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(24))
    details: Mapped[dict[str, object]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class MembershipCheck(Base):
    __tablename__ = "membership_checks"
    __table_args__ = (Index("ix_membership_user_time", "user_id", "checked_at"),)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    configuration_id: Mapped[UUID] = mapped_column(ForeignKey("customer_configurations.id"))
    verified: Mapped[bool] = mapped_column()
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    valid_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class BroadcastJob(Base):
    __tablename__ = "broadcast_jobs"
    __table_args__ = (
        CheckConstraint("audience IN ('all','buyers')", name="ck_broadcast_audience"),
        CheckConstraint("content_kind IN ('text','copy','forward')", name="ck_broadcast_content"),
        CheckConstraint(
            "(content_kind = 'text' AND message IS NOT NULL AND source_chat_id IS NULL "
            "AND source_message_id IS NULL) OR (content_kind IN ('copy','forward') "
            "AND source_chat_id IS NOT NULL AND source_message_id > 0)",
            name="ck_broadcast_source",
        ),
        CheckConstraint(
            "(stopped_at IS NULL) = (stopped_by_admin_id IS NULL)", name="ck_broadcast_stop"
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    actor_admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"))
    audience: Mapped[str] = mapped_column(String(16))
    message: Mapped[str | None] = mapped_column(String(4096))
    # Telegram copy/forward source in the authorized admin's private bot chat; no stored media.
    content_kind: Mapped[str] = mapped_column(String(16), server_default="text")
    source_chat_id: Mapped[int | None] = mapped_column(BigInteger)
    source_message_id: Mapped[int | None] = mapped_column(BigInteger)
    cursor: Mapped[UUID | None] = mapped_column()
    complete: Mapped[bool] = mapped_column(server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    # A stop skips recipients not yet sent; sent deliveries stay as history.
    stopped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    stopped_by_admin_id: Mapped[UUID | None] = mapped_column(ForeignKey("admins.id"))


class ReferralInvite(Base):
    __tablename__ = "referral_invites"
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    token: Mapped[str] = mapped_column(String(64), unique=True)


class RefundPolicy(Base):
    __tablename__ = "refund_policies"
    __table_args__ = (
        CheckConstraint("time_seconds >= 0 AND traffic_bytes >= 0", name="ck_refund_policy_limits"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    enabled: Mapped[bool] = mapped_column(server_default=text("false"))
    time_seconds: Mapped[int] = mapped_column(BigInteger, server_default="86400")
    traffic_bytes: Mapped[int] = mapped_column(BigInteger, server_default="200000000")
    policy_text: Mapped[str] = mapped_column(String(2000), server_default="")
    actor_admin_id: Mapped[UUID | None] = mapped_column(ForeignKey("admins.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class RefundCase(Base):
    __tablename__ = "refund_cases"
    __table_args__ = (
        CheckConstraint(
            "state IN ('PENDING_REVIEW','REJECTED','BANK_PAYOUT_PENDING','COMPLETED')",
            name="ck_refund_state",
        ),
        CheckConstraint(
            "category IN ('ORDINARY','SERVICE_NOT_DELIVERED')", name="ck_refund_category"
        ),
        CheckConstraint(
            "cash_rial >= 0 AND promo_rial >= 0 AND bank_rial >= 0", name="ck_refund_amounts"
        ),
        CheckConstraint(
            "(state = 'REJECTED') = (rejection_reason IS NOT NULL)", name="ck_refund_rejection"
        ),
        CheckConstraint("state != 'BANK_PAYOUT_PENDING' OR bank_rial > 0", name="ck_refund_bank"),
        Index("ix_refund_state_time", "state", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    order_id: Mapped[UUID] = mapped_column(ForeignKey("order_settlements.order_id"), unique=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    subscription_id: Mapped[UUID | None] = mapped_column(ForeignKey("subscriptions.id"))
    policy_id: Mapped[UUID] = mapped_column(ForeignKey("refund_policies.id"))
    category: Mapped[str] = mapped_column(String(32))
    state: Mapped[str] = mapped_column(String(24))
    evidence: Mapped[dict[str, object]] = mapped_column(JSONB)
    cash_rial: Mapped[int] = mapped_column(BigInteger)
    promo_rial: Mapped[int] = mapped_column(BigInteger)
    bank_rial: Mapped[int] = mapped_column(BigInteger)
    actor_admin_id: Mapped[UUID | None] = mapped_column(ForeignKey("admins.id"))
    reviewer_admin_id: Mapped[UUID | None] = mapped_column(ForeignKey("admins.id"))
    rejection_reason: Mapped[str | None] = mapped_column(String(1000))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class RefundCard(Base):
    """Restricted financial data; never serialize this model into general case views."""

    __tablename__ = "refund_cards"
    __table_args__ = (CheckConstraint("card_number ~ '^[0-9]{16}$'", name="ck_refund_card"),)
    refund_id: Mapped[UUID] = mapped_column(ForeignKey("refund_cases.id"), primary_key=True)
    card_number: Mapped[str] = mapped_column(String(16))


class RefundEffect(Base):
    __tablename__ = "refund_effects"
    __table_args__ = (
        CheckConstraint("amount_rial > 0", name="ck_refund_effect_amount"),
        CheckConstraint(
            "kind IN ('cash','promo','bank','discount',"
            "'referral_recovered','referral_unrecovered')",
            name="ck_refund_effect_kind",
        ),
        UniqueConstraint("refund_id", "source_key", name="uq_refund_effect_source"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    refund_id: Mapped[UUID] = mapped_column(ForeignKey("refund_cases.id"))
    kind: Mapped[str] = mapped_column(String(24))
    source_key: Mapped[str] = mapped_column(String(100))
    amount_rial: Mapped[int] = mapped_column(BigInteger)
    journal_entry_id: Mapped[UUID] = mapped_column(ForeignKey("journal_entries.id"), unique=True)
    restored_grant_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("promotional_grants.id"), unique=True
    )


class RefundPayout(Base):
    __tablename__ = "refund_payouts"
    refund_id: Mapped[UUID] = mapped_column(ForeignKey("refund_cases.id"), primary_key=True)
    actor_admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"))
    journal_entry_id: Mapped[UUID] = mapped_column(ForeignKey("journal_entries.id"), unique=True)
    reference: Mapped[str | None] = mapped_column(String(200))
    note: Mapped[str | None] = mapped_column(String(1000))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class RenewalRollback(Base):
    __tablename__ = "renewal_rollbacks"
    term_id: Mapped[UUID] = mapped_column(ForeignKey("subscription_terms.id"), primary_key=True)
    previous_term_id: Mapped[UUID] = mapped_column(ForeignKey("subscription_terms.id"))
    previous_expiry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    previous_activation_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    previous_state: Mapped[str] = mapped_column(String(16))
    remaining_bytes: Mapped[int] = mapped_column(BigInteger)
    usage_snapshot_id: Mapped[UUID] = mapped_column(ForeignKey("usage_snapshots.id"))


class SubscriptionRestriction(Base):
    """Operational overlay; preserves provider-confirmed history during suspension."""

    __tablename__ = "subscription_restrictions"
    __table_args__ = (
        CheckConstraint(
            "reason IN ('REFUND_PENDING','REFUNDED','VOLUNTARY_DELETE','ROLLBACK','ENDED_REMOVED')",
            name="ck_restriction_reason",
        ),
    )
    subscription_id: Mapped[UUID] = mapped_column(ForeignKey("subscriptions.id"), primary_key=True)
    refund_id: Mapped[UUID | None] = mapped_column(ForeignKey("refund_cases.id"), unique=True)
    reason: Mapped[str] = mapped_column(String(24))
    remaining_bytes: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class ServicePresentation(Base):
    """Customer-visible label only; provider identity is deliberately absent."""

    __tablename__ = "service_presentations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["subscription_id", "user_id"],
            ["subscriptions.id", "subscriptions.user_id"],
            name="fk_service_presentation_owner",
        ),
        CheckConstraint("length(trim(label)) BETWEEN 1 AND 24", name="ck_service_label_length"),
        CheckConstraint(
            "length(trim(normalized_label)) BETWEEN 1 AND 96",
            name="ck_service_label_normalized",
        ),
        Index(
            "uq_service_label_customer_live",
            "user_id",
            "normalized_label",
            unique=True,
            postgresql_where=text("released_at IS NULL"),
        ),
    )
    subscription_id: Mapped[UUID] = mapped_column(primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    label: Mapped[str] = mapped_column(String(96))
    normalized_label: Mapped[str] = mapped_column(String(96))
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.clock_timestamp(),
        onupdate=func.clock_timestamp(),
    )


class ServiceLabelProposal(Base):
    __tablename__ = "service_label_proposals"
    __table_args__ = (
        ForeignKeyConstraint(
            ["subscription_id", "user_id"],
            ["subscriptions.id", "subscriptions.user_id"],
            name="fk_service_label_proposal_owner",
        ),
        CheckConstraint("expires_at > created_at", name="ck_service_label_proposal_expiry"),
        Index("ix_service_label_proposal_user_time", "user_id", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    subscription_id: Mapped[UUID] = mapped_column()
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    requested_label: Mapped[str] = mapped_column(String(96))
    proposed_label: Mapped[str] = mapped_column(String(96))
    normalized_label: Mapped[str] = mapped_column(String(96))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GiftConfirmation(Base):
    """Immutable evidence; ownership/kind/payment state remain on ServiceOrder."""

    __tablename__ = "gift_confirmations"
    __table_args__ = (
        CheckConstraint("recipient_telegram_id > 0 AND sender_telegram_id > 0", name="ck_gift_ids"),
        CheckConstraint(
            "method IN ('telegram_id','username','current_link')", name="ck_gift_method"
        ),
        CheckConstraint(
            "(method = 'current_link') = (locator_version IS NOT NULL)", name="ck_gift_locator"
        ),
    )
    order_id: Mapped[UUID] = mapped_column(ForeignKey("service_orders.id"), primary_key=True)
    recipient_telegram_id: Mapped[int] = mapped_column(BigInteger)
    recipient_username: Mapped[str | None] = mapped_column(String(32))
    sender_telegram_id: Mapped[int] = mapped_column(BigInteger)
    sender_username: Mapped[str | None] = mapped_column(String(32))
    method: Mapped[str] = mapped_column(String(16))
    locator_version: Mapped[UUID | None] = mapped_column()
    confirmed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class RenewalCode(Base):
    """One-time gift-renewal target grant; only the SHA-256 digest of the raw code is stored."""

    __tablename__ = "renewal_codes"
    __table_args__ = (
        CheckConstraint("length(code_digest) = 64", name="ck_renewal_code_digest"),
        CheckConstraint("expires_at > created_at", name="ck_renewal_code_expiry"),
        CheckConstraint(
            "(bound_order_id IS NULL) = (purchaser_user_id IS NULL) "
            "AND (bound_order_id IS NULL) = (bound_at IS NULL)",
            name="ck_renewal_code_binding",
        ),
        CheckConstraint(
            "NOT (revoked_at IS NOT NULL AND bound_order_id IS NOT NULL)",
            name="ck_renewal_code_terminal",
        ),
        ForeignKeyConstraint(
            ["subscription_id", "beneficiary_user_id"],
            ["subscriptions.id", "subscriptions.user_id"],
            name="fk_renewal_code_owner",
        ),
        Index(
            "uq_renewal_code_active_service",
            "subscription_id",
            unique=True,
            postgresql_where=text("revoked_at IS NULL AND bound_order_id IS NULL"),
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    subscription_id: Mapped[UUID] = mapped_column()
    beneficiary_user_id: Mapped[UUID] = mapped_column()
    code_digest: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    bound_order_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("service_orders.id"), unique=True
    )
    purchaser_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    bound_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ProductInventory(Base):
    __tablename__ = "product_inventory"
    __table_args__ = (
        CheckConstraint(
            "available >= 0 AND reserved >= 0 AND consumed >= 0", name="ck_inventory_counts"
        ),
    )
    product_id: Mapped[UUID] = mapped_column(ForeignKey("products.id"), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    count_renewals: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    available: Mapped[int] = mapped_column(BigInteger, server_default="0")
    reserved: Mapped[int] = mapped_column(BigInteger, server_default="0")
    consumed: Mapped[int] = mapped_column(BigInteger, server_default="0")


class InventoryReservation(Base):
    __tablename__ = "inventory_reservations"
    __table_args__ = (
        CheckConstraint("units IN (0,1)", name="ck_inventory_units"),
        CheckConstraint("state IN ('reserved','released','consumed')", name="ck_inventory_state"),
        Index("ix_inventory_reservation_product", "product_id", "state"),
    )
    order_id: Mapped[UUID] = mapped_column(ForeignKey("service_orders.id"), primary_key=True)
    product_id: Mapped[UUID] = mapped_column(ForeignKey("product_inventory.product_id"))
    units: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(16), server_default="reserved")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class InventoryEvent(Base):
    __tablename__ = "inventory_events"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('configured','reserved','released','consumed')", name="ck_inventory_event"
        ),
        Index("ix_inventory_event_product", "product_id", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    product_id: Mapped[UUID] = mapped_column(ForeignKey("product_inventory.product_id"))
    order_id: Mapped[UUID | None] = mapped_column(ForeignKey("service_orders.id"))
    manual_service_id: Mapped[UUID | None] = mapped_column(ForeignKey("manual_services.id"))
    actor_admin_id: Mapped[UUID | None] = mapped_column(ForeignKey("admins.id"))
    kind: Mapped[str] = mapped_column(String(16))
    added: Mapped[int] = mapped_column(BigInteger, server_default="0")
    available: Mapped[int] = mapped_column(BigInteger)
    reserved: Mapped[int] = mapped_column(BigInteger)
    consumed: Mapped[int] = mapped_column(BigInteger)
    enabled: Mapped[bool] = mapped_column(Boolean)
    count_renewals: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class RenewalSettings(Base):
    __tablename__ = "renewal_settings"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    settings: Mapped[dict[str, object]] = mapped_column(JSONB)
    actor_admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class AutoRenewPreference(Base):
    __tablename__ = "auto_renew_preferences"
    __table_args__ = (
        CheckConstraint(
            "operational_state IN ('ACTIVE','WAITING_BALANCE','WAITING_TOPUP_CONFIRMATION',"
            "'PLAN_UNAVAILABLE','SOLD_OUT','ADMIN_PAUSED','SERVICE_UNAVAILABLE',"
            "'DISABLED_BY_USER','AWAITING_FULFILLMENT','CYCLE_COMPLETED')",
            name="ck_auto_renew_state",
        ),
    )
    subscription_id: Mapped[UUID] = mapped_column(ForeignKey("subscriptions.id"), primary_key=True)
    desired_enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    admin_paused: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    operational_state: Mapped[str] = mapped_column(String(32), server_default="DISABLED_BY_USER")
    last_evaluated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str | None] = mapped_column(String(64))


class AutoRenewAttempt(Base):
    __tablename__ = "auto_renew_attempts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["cycle_id", "subscription_id"],
            ["subscription_terms.id", "subscription_terms.subscription_id"],
            name="fk_auto_attempt_cycle",
        ),
        UniqueConstraint("cycle_id", name="uq_auto_attempt_cycle"),
        CheckConstraint(
            "state IN ('eligible','waiting_balance','confirmation','declined','stale','accepted')",
            name="ck_auto_attempt_state",
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    subscription_id: Mapped[UUID] = mapped_column(ForeignKey("subscriptions.id"))
    cycle_id: Mapped[UUID] = mapped_column()
    state: Mapped[str] = mapped_column(String(24), server_default="eligible")
    order_id: Mapped[UUID | None] = mapped_column(ForeignKey("service_orders.id"), unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class AutoRenewEvent(Base):
    __tablename__ = "auto_renew_events"
    __table_args__ = (Index("ix_auto_event_subscription", "subscription_id", "created_at"),)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    subscription_id: Mapped[UUID] = mapped_column(ForeignKey("subscriptions.id"))
    cycle_id: Mapped[UUID | None] = mapped_column(ForeignKey("subscription_terms.id"))
    attempt_id: Mapped[UUID | None] = mapped_column(ForeignKey("auto_renew_attempts.id"))
    state: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class RenewalCycleOrder(Base):
    __tablename__ = "renewal_cycle_orders"
    __table_args__ = (
        ForeignKeyConstraint(
            ["cycle_id", "subscription_id"],
            ["subscription_terms.id", "subscription_terms.subscription_id"],
            name="fk_renewal_order_cycle",
        ),
        Index(
            "uq_renewal_cycle_accepted", "cycle_id", unique=True, postgresql_where=text("accepted")
        ),
    )
    order_id: Mapped[UUID] = mapped_column(ForeignKey("service_orders.id"), primary_key=True)
    subscription_id: Mapped[UUID] = mapped_column(ForeignKey("subscriptions.id"))
    cycle_id: Mapped[UUID] = mapped_column()
    accepted: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))


class AlertDelivery(Base):
    __tablename__ = "alert_deliveries"
    __table_args__ = (
        ForeignKeyConstraint(
            ["cycle_id", "subscription_id"],
            ["subscription_terms.id", "subscription_terms.subscription_id"],
            name="fk_alert_cycle",
        ),
        UniqueConstraint("cycle_id", "kind", "threshold", name="uq_alert_threshold"),
        CheckConstraint(
            "kind IN ('usage','time') AND threshold > 0 AND (kind != 'usage' OR threshold < 100)",
            name="ck_alert_threshold",
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    subscription_id: Mapped[UUID] = mapped_column(ForeignKey("subscriptions.id"))
    cycle_id: Mapped[UUID] = mapped_column()
    kind: Mapped[str] = mapped_column(String(8))
    threshold: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class SubscriptionEvaluation(Base):
    __tablename__ = "subscription_evaluations"
    subscription_id: Mapped[UUID] = mapped_column(ForeignKey("subscriptions.id"), primary_key=True)
    evaluated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class ProvisioningProfile(Base):
    __tablename__ = "provisioning_profiles"
    __table_args__ = (
        ForeignKeyConstraint(
            ["provider_group_id", "provider_connection_id"],
            ["provider_groups.id", "provider_groups.provider_connection_id"],
            name="fk_profile_group_connection",
        ),
        CheckConstraint("length(trim(label)) > 0", name="ck_profile_label"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    label: Mapped[str] = mapped_column(String(200))
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    provider_connection_id: Mapped[UUID] = mapped_column(ForeignKey("provider_connections.id"))
    provider_group_id: Mapped[UUID | None] = mapped_column()
    display_order: Mapped[int] = mapped_column(Integer, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class TestOffer(Base):
    __tablename__ = "test_offers"
    __table_args__ = (UniqueConstraint("product_id", name="uq_test_offer_product"),)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    # Issue #101: the product this test belongs to (one per product, set once at creation).
    product_id: Mapped[UUID | None] = mapped_column(ForeignKey("products.id"))
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    display_order: Mapped[int] = mapped_column(Integer, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class TestOfferVersion(Base):
    __tablename__ = "test_offer_versions"
    __table_args__ = (
        UniqueConstraint("offer_id", "version_number", name="uq_test_offer_version"),
        UniqueConstraint("id", "offer_id", name="uq_test_version_offer"),
        CheckConstraint(
            "traffic_bytes > 0 AND duration_seconds > 0 AND version_number > 0",
            name="ck_test_terms",
        ),
        CheckConstraint("length(trim(display_name)) > 0", name="ck_test_name"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    offer_id: Mapped[UUID] = mapped_column(ForeignKey("test_offers.id"))
    version_number: Mapped[int] = mapped_column(Integer)
    display_name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(String(1000))
    emoji_key: Mapped[str | None] = mapped_column(String(64))
    profile_id: Mapped[UUID] = mapped_column(ForeignKey("provisioning_profiles.id"))
    traffic_bytes: Mapped[int] = mapped_column(BigInteger)
    duration_seconds: Mapped[int] = mapped_column(Integer)
    policy: Mapped[dict[str, object]] = mapped_column(JSONB)
    actor_admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class TestOfferReset(Base):
    __tablename__ = "test_offer_resets"
    __table_args__ = (Index("ix_test_reset_user", "user_id", "offer_id"),)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    offer_id: Mapped[UUID | None] = mapped_column(ForeignKey("test_offers.id"))
    actor_admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"))
    reason: Mapped[str] = mapped_column(String(1000))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class TestGrant(Base):
    __tablename__ = "test_grants"
    __table_args__ = (
        UniqueConstraint("user_id", "offer_id", "reset_generation", name="uq_test_grant_allowance"),
        ForeignKeyConstraint(
            ["version_id", "offer_id"],
            ["test_offer_versions.id", "test_offer_versions.offer_id"],
            name="fk_test_grant_version",
        ),
        ForeignKeyConstraint(
            ["provider_group_id", "provider_connection_id"],
            ["provider_groups.id", "provider_groups.provider_connection_id"],
            name="fk_test_grant_group",
        ),
        CheckConstraint(
            "reset_generation >= 0 AND traffic_bytes > 0 AND duration_seconds > 0",
            name="ck_test_grant_terms",
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    offer_id: Mapped[UUID] = mapped_column(ForeignKey("test_offers.id"))
    version_id: Mapped[UUID] = mapped_column()
    profile_id: Mapped[UUID] = mapped_column(ForeignKey("provisioning_profiles.id"))
    provider_connection_id: Mapped[UUID] = mapped_column(ForeignKey("provider_connections.id"))
    provider_group_id: Mapped[UUID | None] = mapped_column()
    traffic_bytes: Mapped[int] = mapped_column(BigInteger)
    duration_seconds: Mapped[int] = mapped_column(Integer)
    policy: Mapped[dict[str, object]] = mapped_column(JSONB)
    reset_generation: Mapped[int] = mapped_column(BigInteger)
    source_id: Mapped[UUID] = mapped_column(unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class TestGrantOperation(Base):
    __tablename__ = "test_grant_operations"
    grant_id: Mapped[UUID] = mapped_column(ForeignKey("test_grants.id"), primary_key=True)
    operation_id: Mapped[UUID] = mapped_column(ForeignKey("provider_operations.id"), unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class ProviderBinding(Base):
    """Frozen create identity; retained independently of a lost provider response.

    Issue #110: an existing panel account a customer added has no create operation; its
    `ownership_marker` is `imported:<panel creation time>` (X-UI `created_at` in ms, PasarGuard
    `created_at` in µs), so a deleted and recreated account is never taken for it. Nothing is
    written to the panel to record it."""

    __tablename__ = "provider_bindings"
    __table_args__ = (
        UniqueConstraint("provider_connection_id", "username", name="uq_binding_username"),
        CheckConstraint(
            "(operation_id IS NULL) = (ownership_marker ~ '^imported:[1-9][0-9]{0,18}$')",
            name="ck_binding_origin",
        ),
    )
    subscription_id: Mapped[UUID] = mapped_column(ForeignKey("subscriptions.id"), primary_key=True)
    operation_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("provider_operations.id"), unique=True
    )
    provider_connection_id: Mapped[UUID] = mapped_column(ForeignKey("provider_connections.id"))
    endpoint: Mapped[str] = mapped_column(String(2048))
    group_external_id: Mapped[str] = mapped_column(String(200))
    # PasarGuard allows up to 128 characters (an added account keeps its own name).
    username: Mapped[str] = mapped_column(String(128))
    ownership_marker: Mapped[str] = mapped_column(String(44))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class XuiPendingIdentity(Base):
    """X-UI client key and subscription id of one create or link change, stored before the first
    write and deleted once the operation is settled (Issue #101; never logged or shown)."""

    __tablename__ = "xui_pending_identities"
    __table_args__ = (
        CheckConstraint("client_key ~ '^[A-Za-z0-9+/]{22,44}={0,2}$'", name="ck_xui_key"),
        CheckConstraint("sub_id ~ '^[a-z0-9]{16}$'", name="ck_xui_sub_id"),
    )
    operation_id: Mapped[UUID] = mapped_column(
        ForeignKey("provider_operations.id"), primary_key=True
    )
    client_key: Mapped[str] = mapped_column(String(64))
    sub_id: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class ProviderObservation(Base):
    """Append-only, secret-free provider evidence, including observed activation."""

    __tablename__ = "provider_observations"
    __table_args__ = (
        UniqueConstraint("subscription_id", "observed_at", name="uq_provider_observation"),
        CheckConstraint(
            "used_bytes >= 0 AND lifetime_bytes >= used_bytes", name="ck_observed_usage"
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    subscription_id: Mapped[UUID] = mapped_column(ForeignKey("provider_bindings.subscription_id"))
    external_id: Mapped[str] = mapped_column(String(200))
    state: Mapped[str] = mapped_column(String(16))
    used_bytes: Mapped[int] = mapped_column(BigInteger)
    lifetime_bytes: Mapped[int] = mapped_column(BigInteger)
    limit_bytes: Mapped[int | None] = mapped_column(BigInteger)
    observed_traffic_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ProviderPoll(Base):
    __tablename__ = "provider_polls"
    __table_args__ = (
        CheckConstraint("failure_count >= 0", name="ck_provider_poll_failures"),
        Index("ix_provider_polls_due", "next_poll_at"),
    )
    subscription_id: Mapped[UUID] = mapped_column(
        ForeignKey("provider_bindings.subscription_id"), primary_key=True
    )
    next_poll_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_observed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    observed_activation_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Customer-requested read; served ahead of ordinary schedule (see service_refresh).
    refresh_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_count: Mapped[int] = mapped_column(Integer, server_default="0", default=0)
    last_error_code: Mapped[str | None] = mapped_column(String(64))
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PaidFulfillment(Base):
    __tablename__ = "paid_fulfillments"
    __table_args__ = (
        CheckConstraint(
            "state IN ('pending','delivered','manual_review')", name="ck_paid_delivery"
        ),
    )
    order_id: Mapped[UUID] = mapped_column(ForeignKey("service_orders.id"), primary_key=True)
    operation_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("provider_operations.id"), unique=True
    )
    state: Mapped[str] = mapped_column(String(24), server_default="pending")
    first_problem_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class OrderProviderSelection(Base):
    __tablename__ = "order_provider_selections"
    order_id: Mapped[UUID] = mapped_column(ForeignKey("service_orders.id"), primary_key=True)
    product_version_id: Mapped[UUID] = mapped_column(ForeignKey("product_versions.id"))
    mapping_id: Mapped[UUID] = mapped_column(ForeignKey("product_provider_mappings.id"))
    profile_id: Mapped[UUID] = mapped_column(ForeignKey("provisioning_profiles.id"))
    provider_group_id: Mapped[UUID] = mapped_column(ForeignKey("provider_groups.id"))
    provider_connection_id: Mapped[UUID] = mapped_column(ForeignKey("provider_connections.id"))
    endpoint: Mapped[str] = mapped_column(String(2048))
    group_external_id: Mapped[str] = mapped_column(String(200))
    secret_ref: Mapped[str] = mapped_column(String(512))
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class PaidProviderIntent(Base):
    __tablename__ = "paid_provider_intents"
    __table_args__ = (CheckConstraint("kind IN ('renew','re_enable')", name="ck_paid_intent_kind"),)
    operation_id: Mapped[UUID] = mapped_column(
        ForeignKey("provider_operations.id"), primary_key=True
    )
    term_id: Mapped[UUID] = mapped_column(ForeignKey("subscription_terms.id"))
    kind: Mapped[str] = mapped_column(String(16))
    payload: Mapped[dict[str, object]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class PaidRenewalReplan(Base):
    """One final pre-dispatch revision; original intent and term remain immutable."""

    __tablename__ = "paid_renewal_replans"
    operation_id: Mapped[UUID] = mapped_column(
        ForeignKey("paid_provider_intents.operation_id"), primary_key=True
    )
    term_id: Mapped[UUID] = mapped_column(ForeignKey("renewal_rollbacks.term_id"), unique=True)
    observation_id: Mapped[UUID] = mapped_column(
        ForeignKey("provider_observations.id"), unique=True
    )
    usage_snapshot_id: Mapped[UUID] = mapped_column(ForeignKey("usage_snapshots.id"))
    previous_term_id: Mapped[UUID] = mapped_column(ForeignKey("subscription_terms.id"))
    previous_expiry_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    previous_activation_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    previous_state: Mapped[str] = mapped_column(String(16))
    remaining_bytes: Mapped[int] = mapped_column(BigInteger)
    payload: Mapped[dict[str, object]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class ProviderSaleHealth(Base):
    __tablename__ = "provider_sale_health"
    product_id: Mapped[UUID] = mapped_column(ForeignKey("products.id"), primary_key=True)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    incident_id: Mapped[UUID | None] = mapped_column(ForeignKey("outbox_events.id"))


class PaidMutationDispatch(Base):
    __tablename__ = "paid_mutation_dispatches"
    __table_args__ = (
        CheckConstraint("action IN ('renew','stage','activate')", name="ck_paid_dispatch_action"),
    )
    operation_id: Mapped[UUID] = mapped_column(
        ForeignKey("paid_provider_intents.operation_id"), primary_key=True
    )
    action: Mapped[str] = mapped_column(String(16), primary_key=True)
    dispatched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class PaidMutationResult(Base):
    __tablename__ = "paid_mutation_results"
    operation_id: Mapped[UUID] = mapped_column(
        ForeignKey("paid_provider_intents.operation_id"), primary_key=True
    )
    observation_id: Mapped[UUID] = mapped_column(
        ForeignKey("provider_observations.id"), unique=True
    )
    term_id: Mapped[UUID] = mapped_column(ForeignKey("subscription_terms.id"))
    state: Mapped[str] = mapped_column(String(16))
    activation_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expiry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ManualService(Base):
    __tablename__ = "manual_services"
    __table_args__ = (
        CheckConstraint("units IN (0,1)", name="ck_manual_units"),
        CheckConstraint(
            "inventory_state IN ('reserved','released','consumed')", name="ck_manual_inventory"
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    subscription_id: Mapped[UUID] = mapped_column(ForeignKey("subscriptions.id"), unique=True)
    product_id: Mapped[UUID] = mapped_column(ForeignKey("product_inventory.product_id"))
    profile_id: Mapped[UUID] = mapped_column(ForeignKey("provisioning_profiles.id"))
    actor_admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"))
    reason: Mapped[str] = mapped_column(String(1000))
    units: Mapped[int] = mapped_column(Integer)
    inventory_state: Mapped[str] = mapped_column(String(16), server_default="reserved")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class NotificationDelivery(Base):
    """Per-recipient Telegram send ledger for one outbox intent; never resent once sent."""

    __tablename__ = "notification_deliveries"
    __table_args__ = (
        UniqueConstraint("event_id", "recipient_user_id", name="uq_notification_recipient"),
        CheckConstraint(
            "status IN ('pending','sending','sent','failed','skipped','uncertain')",
            name="ck_notification_status",
        ),
        CheckConstraint("attempt_count >= 0", name="ck_notification_attempts"),
        CheckConstraint(
            "(status = 'sending') = (claim_until IS NOT NULL)", name="ck_notification_claim"
        ),
        CheckConstraint(
            "(status IN ('sent','failed','skipped','uncertain')) = (completed_at IS NOT NULL)",
            name="ck_notification_completed",
        ),
        CheckConstraint(
            "status != 'sent' OR telegram_message_id IS NOT NULL", name="ck_notification_sent"
        ),
        CheckConstraint(
            "error_code IS NULL OR error_code ~ '^[a-z][a-z0-9_.-]{0,63}$'",
            name="ck_notification_error",
        ),
        Index("ix_notification_event_status", "event_id", "status"),
        Index("ix_notification_broadcast_status", "broadcast_id", "status"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    event_id: Mapped[UUID] = mapped_column(ForeignKey("outbox_events.id"))
    recipient_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    broadcast_id: Mapped[UUID | None] = mapped_column(ForeignKey("broadcast_jobs.id"))
    status: Mapped[str] = mapped_column(String(16), server_default="pending")
    attempt_count: Mapped[int] = mapped_column(Integer, server_default="0")
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    claim_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    telegram_message_id: Mapped[int | None] = mapped_column(BigInteger)
    error_code: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SupportTicket(Base):
    __tablename__ = "support_tickets"
    __table_args__ = (
        CheckConstraint(
            "category IN ('payment','service','technical','other')", name="ck_ticket_category"
        ),
        CheckConstraint("status IN ('open','closed')", name="ck_ticket_status"),
        CheckConstraint("awaiting IN ('admin','customer')", name="ck_ticket_awaiting"),
        CheckConstraint("priority IN ('normal','high')", name="ck_ticket_priority"),
        CheckConstraint("version >= 1", name="ck_ticket_version"),
        CheckConstraint(
            "(status = 'closed') = (closed_at IS NOT NULL AND closed_by IS NOT NULL)",
            name="ck_ticket_closed",
        ),
        CheckConstraint(
            "closed_by IS NULL OR closed_by IN ('customer','admin')", name="ck_ticket_closed_by"
        ),
        Index("ix_ticket_queue", "status", "awaiting", "last_message_at"),
        Index("ix_ticket_user_time", "user_id", "created_at"),
        Index("ix_ticket_assignee", "assigned_admin_id", "status"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    number: Mapped[int] = mapped_column(BigInteger, Identity(start=1001), unique=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    category: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), server_default="open")
    awaiting: Mapped[str] = mapped_column(String(16), server_default="admin")
    priority: Mapped[str] = mapped_column(String(16), server_default="normal")
    assigned_admin_id: Mapped[UUID | None] = mapped_column(ForeignKey("admins.id"))
    version: Mapped[int] = mapped_column(Integer, server_default="1")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    last_message_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_by: Mapped[str | None] = mapped_column(String(16))
    # Set only by a verified payment-support handoff from the payment Mini App.
    payment_attempt_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("payment_attempts.id", name="fk_ticket_payment_attempt")
    )


class SupportTicketMessage(Base):
    """Append-only conversation; attachments reference private storage only."""

    __tablename__ = "support_ticket_messages"
    __table_args__ = (
        CheckConstraint("author_kind IN ('customer','admin')", name="ck_ticket_message_author"),
        CheckConstraint(
            "(author_kind = 'customer' AND author_user_id IS NOT NULL AND author_admin_id IS NULL)"
            " OR (author_kind = 'admin' AND author_admin_id IS NOT NULL "
            "AND author_user_id IS NULL)",
            name="ck_ticket_message_actor",
        ),
        CheckConstraint(
            "(body IS NOT NULL AND length(trim(body)) > 0) OR attachment_id IS NOT NULL",
            name="ck_ticket_message_content",
        ),
        Index("ix_ticket_message_time", "ticket_id", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    ticket_id: Mapped[UUID] = mapped_column(ForeignKey("support_tickets.id"))
    author_kind: Mapped[str] = mapped_column(String(16))
    author_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    author_admin_id: Mapped[UUID | None] = mapped_column(ForeignKey("admins.id"))
    body: Mapped[str | None] = mapped_column(String(4000))
    attachment_id: Mapped[UUID | None] = mapped_column(ForeignKey("stored_files.id"))
    # Telegram chat/message identity: duplicate update deliveries cannot append twice.
    source_key: Mapped[str | None] = mapped_column(String(100), unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class SupportTicketEvent(Base):
    __tablename__ = "support_ticket_events"
    __table_args__ = (
        CheckConstraint(
            "action IN ('created','customer_replied','admin_replied','assigned','unassigned',"
            "'priority_changed','closed','reopened')",
            name="ck_ticket_event_action",
        ),
        CheckConstraint("actor_kind IN ('customer','admin')", name="ck_ticket_event_actor"),
        Index("ix_ticket_event_time", "ticket_id", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    ticket_id: Mapped[UUID] = mapped_column(ForeignKey("support_tickets.id"))
    actor_kind: Mapped[str] = mapped_column(String(16))
    actor_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    actor_admin_id: Mapped[UUID | None] = mapped_column(ForeignKey("admins.id"))
    action: Mapped[str] = mapped_column(String(24))
    assigned_admin_id: Mapped[UUID | None] = mapped_column(ForeignKey("admins.id"))
    priority: Mapped[str | None] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class ServiceRevocation(Base):
    """Customer permanent deletion tombstone and provider-removal reconciliation state."""

    __tablename__ = "service_revocations"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','succeeded','manual_review')", name="ck_revocation_status"
        ),
        CheckConstraint("attempt_count >= 0", name="ck_revocation_attempts"),
        CheckConstraint(
            "(status = 'succeeded') = (provider_removed_at IS NOT NULL)",
            name="ck_revocation_removed",
        ),
        CheckConstraint(
            "error_code IS NULL OR error_code ~ '^[a-z][a-z0-9_.-]{0,63}$'",
            name="ck_revocation_error",
        ),
        CheckConstraint(
            "last_remaining_bytes IS NULL OR last_remaining_bytes >= 0",
            name="ck_revocation_bytes",
        ),
    )
    subscription_id: Mapped[UUID] = mapped_column(ForeignKey("subscriptions.id"), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    term_id: Mapped[UUID | None] = mapped_column(ForeignKey("subscription_terms.id"))
    state_at_request: Mapped[str] = mapped_column(String(16))
    last_remaining_bytes: Mapped[int | None] = mapped_column(BigInteger)
    last_expiry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), server_default="pending")
    attempt_count: Mapped[int] = mapped_column(Integer, server_default="0")
    error_code: Mapped[str | None] = mapped_column(String(64))
    # Issue #102: scheduled by the service-end policy, not by the customer
    automatic: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    provider_removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LinkRotation(Base):
    """Access-link rotation intent; pre-dispatch credential digests decide lost responses."""

    __tablename__ = "link_rotations"
    __table_args__ = (
        CheckConstraint(
            "dispatched_at IS NULL OR (before_credentials IS NOT NULL "
            "AND before_entitlement IS NOT NULL)",
            name="ck_link_rotation_baseline",
        ),
        CheckConstraint("reconcile_attempts >= 0", name="ck_link_rotation_attempts"),
        Index("ix_link_rotation_subscription_time", "subscription_id", "created_at"),
    )
    operation_id: Mapped[UUID] = mapped_column(
        ForeignKey("provider_operations.id"), primary_key=True
    )
    subscription_id: Mapped[UUID] = mapped_column(ForeignKey("subscriptions.id"))
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    # SHA-256 digests only; raw proxy credentials and subscription links are never stored.
    before_credentials: Mapped[dict[str, str] | None] = mapped_column(JSONB)
    before_entitlement: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reconcile_attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    review_notified: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class ReportExport(Base):
    """Append-only record of an authorized report export (filters, format, row count)."""

    __tablename__ = "report_exports"
    __table_args__ = (
        CheckConstraint("format IN ('csv','xlsx')", name="ck_report_export_format"),
        CheckConstraint("row_count >= 0", name="ck_report_export_rows"),
        Index("ix_report_export_actor_time", "actor_admin_id", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    actor_admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"))
    report: Mapped[str] = mapped_column(String(32))
    format: Mapped[str] = mapped_column(String(8))
    filters: Mapped[dict[str, object]] = mapped_column(JSONB)
    row_count: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class MonthlyExpense(Base):
    """Owner-entered business costs of one Jalali month (spec §3.1): one row per month, five
    totals in rial. NULL = not entered (never taken as zero). Read by the profit statement only;
    never a ledger posting. Only the current month is written; earlier months stay as saved."""

    __tablename__ = "monthly_expenses"
    __table_args__ = (
        CheckConstraint(
            "coalesce(panels_rial, 0) >= 0 AND coalesce(servers_rial, 0) >= 0 AND "
            "coalesce(traffic_rial, 0) >= 0 AND coalesce(ip_rial, 0) >= 0 AND "
            "coalesce(other_rial, 0) >= 0",
            name="ck_monthly_expense_amounts",
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    # Gregorian date of the first day of the Jalali month.
    month: Mapped[date] = mapped_column(Date, unique=True)
    panels_rial: Mapped[int | None] = mapped_column(BigInteger)
    servers_rial: Mapped[int | None] = mapped_column(BigInteger)
    traffic_rial: Mapped[int | None] = mapped_column(BigInteger)
    ip_rial: Mapped[int | None] = mapped_column(BigInteger)
    other_rial: Mapped[int | None] = mapped_column(BigInteger)
    # Also deduct the plans' per-GB cost of services sold (false: these totals already cover it).
    per_gb_cost: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    updated_by_admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BusinessReportSetting(Base):
    """Owner's automatic Telegram business report (one row per kind): on/off and the chosen
    admins. Each send rechecks the choice and the admin's `business_dashboard.read`."""

    __tablename__ = "business_report_settings"
    __table_args__ = (
        CheckConstraint("kind IN ('daily', 'weekly', 'monthly')", name="ck_report_setting_kind"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    kind: Mapped[str] = mapped_column(String(16), unique=True)
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    admin_ids: Mapped[list[UUID]] = mapped_column(ARRAY(Uuid), server_default=text("'{}'::uuid[]"))
    updated_by_admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BackupPolicy(Base):
    """Versioned backup schedule/retention/inclusion policy; the newest row is effective."""

    __tablename__ = "backup_policies"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    settings: Mapped[dict[str, object]] = mapped_column(JSONB)
    actor_admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class BackupRun(Base):
    __tablename__ = "backup_runs"
    __table_args__ = (
        CheckConstraint(
            "trigger IN ('manual','scheduled','emergency')", name="ck_backup_run_trigger"
        ),
        CheckConstraint(
            "state IN ('queued','running','succeeded','failed','deleted')",
            name="ck_backup_run_state",
        ),
        CheckConstraint(
            "state != 'succeeded' OR (archive_name IS NOT NULL AND byte_size IS NOT NULL "
            "AND checksum_sha256 IS NOT NULL AND finished_at IS NOT NULL)",
            name="ck_backup_run_success",
        ),
        CheckConstraint(
            "(state = 'deleted') = (deleted_at IS NOT NULL)", name="ck_backup_run_deleted"
        ),
        CheckConstraint(
            "state != 'running' OR lease_until IS NOT NULL", name="ck_backup_run_lease"
        ),
        CheckConstraint(
            "delivery_state IN ('not_configured','pending','sent','failed')",
            name="ck_backup_run_delivery",
        ),
        CheckConstraint(
            "archive_name IS NULL OR "
            "archive_name ~ '^flexvpn-backup-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}\\.zip$'",
            name="ck_backup_run_archive_name",
        ),
        Index("ix_backup_run_state_time", "state", "started_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    trigger: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(16), server_default="queued")
    requested_by_admin_id: Mapped[UUID | None] = mapped_column(ForeignKey("admins.id"))
    policy_id: Mapped[UUID | None] = mapped_column(ForeignKey("backup_policies.id"))
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    archive_name: Mapped[str | None] = mapped_column(String(100), unique=True)
    byte_size: Mapped[int | None] = mapped_column(BigInteger)
    checksum_sha256: Mapped[str | None] = mapped_column(String(64))
    manifest: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    error_code: Mapped[str | None] = mapped_column(String(64))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivery_state: Mapped[str] = mapped_column(String(16), server_default="not_configured")
    delivery_attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Issue #102: the backup that guards the history-retention backlog is never removed by
    # automatic backup retention while this is set (data_retention clears it).
    retention_hold: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))


class MediaAsset(Base):
    """Admin-uploaded, byte-validated image (bot banner or bank icon) in private storage."""

    __tablename__ = "media_assets"
    __table_args__ = (
        CheckConstraint("purpose IN ('banner','bank_icon')", name="ck_media_asset_purpose"),
        CheckConstraint(
            "content_type IN ('image/jpeg','image/png','image/webp')",
            name="ck_media_asset_type",
        ),
        CheckConstraint(
            "width > 0 AND height > 0 AND byte_size > 0", name="ck_media_asset_dimensions"
        ),
        CheckConstraint(
            "(archived_at IS NULL) = (archived_by_admin_id IS NULL)",
            name="ck_media_asset_archived",
        ),
        Index("ix_media_asset_purpose_time", "purpose", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    file_id: Mapped[UUID] = mapped_column(ForeignKey("stored_files.id"), unique=True)
    purpose: Mapped[str] = mapped_column(String(16))
    label: Mapped[str] = mapped_column(String(200))
    content_type: Mapped[str] = mapped_column(String(32))
    width: Mapped[int] = mapped_column(Integer)
    height: Mapped[int] = mapped_column(Integer)
    byte_size: Mapped[int] = mapped_column(Integer)
    checksum_sha256: Mapped[str] = mapped_column(String(64))
    uploaded_by_admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    archived_by_admin_id: Mapped[UUID | None] = mapped_column(ForeignKey("admins.id"))


class WalletTopup(Base):
    """A customer's request to charge the cash wallet by card-to-card transfer.

    Only a verified bank payment for one of its attempts credits cash; the bonus rate and amount
    are frozen from the wallet configuration when the request is created.
    """

    __tablename__ = "wallet_topups"
    __table_args__ = (
        CheckConstraint("amount_rial > 0 AND amount_rial % 10 = 0", name="ck_topup_amount"),
        CheckConstraint(
            "status IN ('pending','credited','cash_credited','cancelled','expired')",
            name="ck_topup_status",
        ),
        CheckConstraint("(status = 'pending') = (closed_at IS NULL)", name="ck_topup_closed"),
        CheckConstraint(
            "bonus_rate_bps BETWEEN 0 AND 10000 AND bonus_rial >= 0 "
            "AND bonus_rial <= amount_rial AND (bonus_expiry_days IS NULL OR "
            "bonus_expiry_days BETWEEN 1 AND 3650)",
            name="ck_topup_bonus",
        ),
        Index("ix_topup_user_time", "user_id", "created_at"),
        Index("ix_topup_pending", "created_at", postgresql_where=text("status = 'pending'")),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    amount_rial: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(16), server_default="pending")
    configuration_id: Mapped[UUID] = mapped_column(ForeignKey("customer_configurations.id"))
    bonus_rate_bps: Mapped[int] = mapped_column(Integer, server_default="0")
    bonus_rial: Mapped[int] = mapped_column(BigInteger, server_default="0")
    bonus_expiry_days: Mapped[int | None] = mapped_column(Integer)
    payment_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("accepted_payments.id", use_alter=True, name="wallet_topups_payment_id_fkey"),
        unique=True,
    )
    bonus_grant_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("promotional_grants.id"), unique=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __mapper_args__ = {"eager_defaults": True}


class WalletTransfer(Base):
    """Cash-only customer-to-customer transfer; one posted journal, one optional reversal."""

    __tablename__ = "wallet_transfers"
    __table_args__ = (
        CheckConstraint(
            "amount_rial > 0 AND sender_user_id != recipient_user_id", name="ck_transfer_amount"
        ),
        CheckConstraint(
            "(reversed_at IS NULL) = (reversal_entry_id IS NULL) AND "
            "(reversed_at IS NULL) = (reversal_admin_id IS NULL) AND "
            "(reversed_at IS NULL) = (reversal_reason IS NULL)",
            name="ck_transfer_reversal",
        ),
        Index("ix_transfer_sender_time", "sender_user_id", "created_at"),
        Index("ix_transfer_recipient_time", "recipient_user_id", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    sender_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    recipient_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    amount_rial: Mapped[int] = mapped_column(BigInteger)
    configuration_id: Mapped[UUID] = mapped_column(ForeignKey("customer_configurations.id"))
    journal_entry_id: Mapped[UUID] = mapped_column(ForeignKey("journal_entries.id"), unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    reversed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reversal_entry_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("journal_entries.id"), unique=True
    )
    reversal_admin_id: Mapped[UUID | None] = mapped_column(ForeignKey("admins.id"))
    reversal_reason: Mapped[str | None] = mapped_column(String(1000))
    __mapper_args__ = {"eager_defaults": True}


class PaymentAcknowledgement(Base):
    """Server-side reading-time record for the pre-payment acknowledgment (never payment proof)."""

    __tablename__ = "payment_acknowledgements"
    __table_args__ = (
        CheckConstraint(
            "required_seconds BETWEEN 1 AND 60 AND success_threshold >= 1 "
            "AND prior_successes >= 0 AND prior_successes < success_threshold",
            name="ck_acknowledgement_policy",
        ),
    )
    attempt_id: Mapped[UUID] = mapped_column(ForeignKey("payment_attempts.id"), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    required_seconds: Mapped[int] = mapped_column(Integer)
    success_threshold: Mapped[int] = mapped_column(Integer)
    prior_successes: Mapped[int] = mapped_column(Integer)
    presented_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PaymentSupportHandoff(Base):
    """Opaque short-lived reference from the payment Mini App to the bot's support flow."""

    __tablename__ = "payment_support_handoffs"
    __table_args__ = (
        CheckConstraint("token_digest ~ '^[0-9a-f]{64}$'", name="ck_support_handoff_digest"),
        CheckConstraint("expires_at > created_at", name="ck_support_handoff_expiry"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    token_digest: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    attempt_id: Mapped[UUID] = mapped_column(ForeignKey("payment_attempts.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class BotMessage(Base):
    """A Telegram message the bot may remove later (P5 chat hygiene); never its content.

    Only messages classified as transient are tracked. `delete_after` NULL means "until a
    newer screen replaces it". Evidence, receipts, money, support and alerts are never here.
    """

    __tablename__ = "bot_messages"
    __table_args__ = (
        UniqueConstraint("bot_id", "chat_id", "message_id", name="uq_bot_message"),
        CheckConstraint(
            "status IN ('pending','deleting','deleted','disarmed','expired','failed')",
            name="ck_bot_message_status",
        ),
        CheckConstraint(
            "(status = 'deleting') = (claim_until IS NOT NULL)", name="ck_bot_message_claim"
        ),
        CheckConstraint(
            "(status IN ('deleted','disarmed','expired','failed')) = (completed_at IS NOT NULL)",
            name="ck_bot_message_completed",
        ),
        CheckConstraint(
            "bot_id > 0 AND message_id > 0 AND attempt_count >= 0", name="ck_bot_message_ids"
        ),
        CheckConstraint("category ~ '^[a-z][a-z0-9_.]{0,47}$'", name="ck_bot_message_category"),
        CheckConstraint(
            "error_code IS NULL OR error_code ~ '^[a-z][a-z0-9_.-]{0,63}$'",
            name="ck_bot_message_error",
        ),
        Index(
            "ix_bot_messages_due",
            "bot_id",
            "delete_after",
            postgresql_where=text("status IN ('pending','deleting') AND delete_after IS NOT NULL"),
        ),
        Index(
            "ix_bot_messages_chat_open",
            "bot_id",
            "chat_id",
            postgresql_where=text("status = 'pending'"),
        ),
        Index("ix_bot_messages_completed", "completed_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    bot_id: Mapped[int] = mapped_column(BigInteger)
    chat_id: Mapped[int] = mapped_column(BigInteger)
    message_id: Mapped[int] = mapped_column(BigInteger)
    category: Mapped[str] = mapped_column(String(48))
    # False for a customer's own processed input (deleted, never "disarmed").
    outgoing: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    status: Mapped[str] = mapped_column(String(16), server_default="pending")
    delete_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    attempt_count: Mapped[int] = mapped_column(Integer, server_default="0")
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    claim_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(64))
    notification_delivery_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("notification_deliveries.id"), unique=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BotProfileSync(Base):
    """Append-only record of one owner-confirmed Telegram profile update and its read-back."""

    __tablename__ = "bot_profile_syncs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('succeeded','partial','failed')", name="ck_bot_profile_sync_status"
        ),
        CheckConstraint("bot_id > 0", name="ck_bot_profile_sync_bot"),
        Index("ix_bot_profile_sync_time", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    actor_admin_id: Mapped[UUID] = mapped_column(ForeignKey("admins.id"))
    brand_configuration_id: Mapped[UUID] = mapped_column(ForeignKey("customer_configurations.id"))
    bot_id: Mapped[int] = mapped_column(BigInteger)
    requested: Mapped[dict[str, object]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(16))
    result: Mapped[dict[str, object]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class DataRetentionState(Base):
    """Issue #102: when history retention was installed and the backlog's guarding backup."""

    __tablename__ = "data_retention_state"
    __table_args__ = (CheckConstraint("id = 1", name="ck_data_retention_single"),)
    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    installed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    backlog_backup_id: Mapped[UUID | None] = mapped_column(ForeignKey("backup_runs.id"))
    backlog_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    backlog_cleared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_result: Mapped[dict[str, object] | None] = mapped_column(JSONB)


# Issue #102 (0044): the reference checks and foreign keys that history retention touches.
Index("ix_term_usage_snapshot", SubscriptionTerm.usage_snapshot_id)
Index("ix_rollback_usage_snapshot", RenewalRollback.usage_snapshot_id)
Index("ix_replan_usage_snapshot", PaidRenewalReplan.usage_snapshot_id)
Index("ix_operation_subscription", ProviderOperation.subscription_id)
Index("ix_refund_case_subscription", RefundCase.subscription_id)


class ServiceEndCycle(Base):
    """Issue #102: one ended entitlement cycle of a service (reminders, then removal)."""

    __tablename__ = "service_end_cycles"
    __table_args__ = (
        CheckConstraint("cause IN ('traffic','expiry')", name="ck_service_end_cause"),
        CheckConstraint("reminders_done BETWEEN 0 AND 3", name="ck_service_end_reminders"),
        CheckConstraint("grace_from >= ended_at", name="ck_service_end_grace"),
        CheckConstraint(
            "cancelled_at IS NULL OR removal_requested_at IS NULL", name="ck_service_end_final"
        ),
        CheckConstraint("generation >= 0", name="ck_service_end_generation"),
        Index(
            "ix_service_end_open",
            "grace_from",
            postgresql_where=text("cancelled_at IS NULL AND removal_requested_at IS NULL"),
        ),
        Index(
            "ix_service_end_checked",
            "checked_at",
            postgresql_where=text("cancelled_at IS NULL AND removal_requested_at IS NULL"),
        ),
    )
    subscription_id: Mapped[UUID] = mapped_column(ForeignKey("subscriptions.id"), primary_key=True)
    cycle_id: Mapped[UUID] = mapped_column(ForeignKey("subscription_terms.id"), primary_key=True)
    cause: Mapped[str] = mapped_column(String(16))
    ended_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    grace_from: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reminders_done: Mapped[int] = mapped_column(SmallInteger, server_default="0")
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_reason: Mapped[str | None] = mapped_column(String(32))
    removal_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    # The same cycle ended again after the panel had renewed it (its own messages and removal).
    generation: Mapped[int] = mapped_column(SmallInteger, server_default="0")
    # Last round that looked at this open cycle: rounds take the least recently checked first.
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
