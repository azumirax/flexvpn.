"""Telegram delivery ledger, support tickets, broadcast sources, revocation and link rotation."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0018_notify_support_lifecycle"
down_revision = "0017_telegram_core_commerce"
branch_labels = None
depends_on = None

ACTIONS = (
    "owner.initialized admin.created admin.updated admin.roles_changed role.created "
    "role.permissions_changed user.updated session.created session.logged_out session.revoked "
    "category.created category.updated product.created product.updated version.published "
    "version.selected provider.created provider.updated group.created group.updated "
    "mapping.created mapping.updated trial_policy.created trial_policy.updated trial.issued "
    "subscription.disable_requested order.created order.funded order.cancelled "
    "order.invalidated bank.saved destination.saved payment_policy.published attempt.created "
    "attempt.expired attempt.cancelled receipt.submitted late_claim.created sms.configured "
    "parser.configured review.decided parser.suspended promotion.configured "
    "customer.controlled customer.configured broadcast.created order.discounted "
    "refund.configured refund.reviewed refund.paid refund.card_read refund.created "
    "gift.confirmed inventory.configured renewal.configured profile.saved test_offer.saved "
    "test_offer.reset provider.groups_refreshed subscription.manual_created "
    "subscription.enable_requested provider.test_on_hold provider.test_deleted"
).split()
TICKET_ACTIONS = (
    "ticket.replied",
    "ticket.assigned",
    "ticket.closed",
    "ticket.reopened",
    "ticket.priority_changed",
)
TARGETS = (
    "user admin role admin_session category product product_version provider provider_group "
    "provider_mapping trial_policy trial_grant subscription order bank destination "
    "payment_policy attempt receipt late_claim sms_device sms_policy sms_sender sms_mapping "
    "bank_parser payment_review discount_policy referral_policy customer_control "
    "customer_config broadcast refund refund_policy profile test_offer test_reset"
).split()
PERMISSIONS = ("support_tickets.read", "support_tickets.manage")


def _in(column: str, values: tuple[str, ...] | list[str]) -> str:
    return f"{column} IN (" + ", ".join(f"'{value}'" for value in values) + ")"


def _replace_check(name: str, table: str, definition: str) -> None:
    op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(name, table, definition)


def upgrade() -> None:
    _replace_check(
        "ck_admin_audit_action", "admin_audit_logs", _in("action", [*ACTIONS, *TICKET_ACTIONS])
    )
    _replace_check(
        "ck_admin_audit_target", "admin_audit_logs", _in("target_type", [*TARGETS, "ticket"])
    )
    _replace_check(
        "ck_customer_config_kind",
        "customer_configurations",
        "kind IN ('channels','guides','support','notifications')",
    )

    op.alter_column("broadcast_jobs", "message", nullable=True)
    op.add_column(
        "broadcast_jobs",
        sa.Column("content_kind", sa.String(16), nullable=False, server_default="text"),
    )
    op.add_column("broadcast_jobs", sa.Column("source_chat_id", sa.BigInteger()))
    op.add_column("broadcast_jobs", sa.Column("source_message_id", sa.BigInteger()))
    op.create_check_constraint(
        "ck_broadcast_content", "broadcast_jobs", "content_kind IN ('text','copy','forward')"
    )
    op.create_check_constraint(
        "ck_broadcast_source",
        "broadcast_jobs",
        "(content_kind = 'text' AND message IS NOT NULL AND source_chat_id IS NULL "
        "AND source_message_id IS NULL) OR (content_kind IN ('copy','forward') "
        "AND source_chat_id IS NOT NULL AND source_message_id > 0)",
    )

    op.create_table(
        "notification_deliveries",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("event_id", sa.Uuid(), sa.ForeignKey("outbox_events.id"), nullable=False),
        sa.Column("recipient_user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("broadcast_id", sa.Uuid(), sa.ForeignKey("broadcast_jobs.id")),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "next_attempt_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.clock_timestamp(),
        ),
        sa.Column("claim_until", sa.DateTime(timezone=True)),
        sa.Column("telegram_message_id", sa.BigInteger()),
        sa.Column("error_code", sa.String(64)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.clock_timestamp(),
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("event_id", "recipient_user_id", name="uq_notification_recipient"),
        sa.CheckConstraint(
            "status IN ('pending','sending','sent','failed','skipped','uncertain')",
            name="ck_notification_status",
        ),
        sa.CheckConstraint("attempt_count >= 0", name="ck_notification_attempts"),
        sa.CheckConstraint(
            "(status = 'sending') = (claim_until IS NOT NULL)", name="ck_notification_claim"
        ),
        sa.CheckConstraint(
            "(status IN ('sent','failed','skipped','uncertain')) = (completed_at IS NOT NULL)",
            name="ck_notification_completed",
        ),
        sa.CheckConstraint(
            "status != 'sent' OR telegram_message_id IS NOT NULL", name="ck_notification_sent"
        ),
        sa.CheckConstraint(
            "error_code IS NULL OR error_code ~ '^[a-z][a-z0-9_.-]{0,63}$'",
            name="ck_notification_error",
        ),
    )
    op.create_index(
        "ix_notification_event_status", "notification_deliveries", ["event_id", "status"]
    )
    op.create_index(
        "ix_notification_broadcast_status", "notification_deliveries", ["broadcast_id", "status"]
    )

    op.create_table(
        "support_tickets",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("number", sa.BigInteger(), sa.Identity(start=1001), nullable=False, unique=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("category", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="open"),
        sa.Column("awaiting", sa.String(16), nullable=False, server_default="admin"),
        sa.Column("priority", sa.String(16), nullable=False, server_default="normal"),
        sa.Column("assigned_admin_id", sa.Uuid(), sa.ForeignKey("admins.id")),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.clock_timestamp(),
        ),
        sa.Column(
            "last_message_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.clock_timestamp(),
        ),
        sa.Column("closed_at", sa.DateTime(timezone=True)),
        sa.Column("closed_by", sa.String(16)),
        sa.CheckConstraint(
            "category IN ('payment','service','technical','other')", name="ck_ticket_category"
        ),
        sa.CheckConstraint("status IN ('open','closed')", name="ck_ticket_status"),
        sa.CheckConstraint("awaiting IN ('admin','customer')", name="ck_ticket_awaiting"),
        sa.CheckConstraint("priority IN ('normal','high')", name="ck_ticket_priority"),
        sa.CheckConstraint("version >= 1", name="ck_ticket_version"),
        sa.CheckConstraint(
            "(status = 'closed') = (closed_at IS NOT NULL AND closed_by IS NOT NULL)",
            name="ck_ticket_closed",
        ),
        sa.CheckConstraint(
            "closed_by IS NULL OR closed_by IN ('customer','admin')", name="ck_ticket_closed_by"
        ),
    )
    op.create_index("ix_ticket_queue", "support_tickets", ["status", "awaiting", "last_message_at"])
    op.create_index("ix_ticket_user_time", "support_tickets", ["user_id", "created_at"])
    op.create_index("ix_ticket_assignee", "support_tickets", ["assigned_admin_id", "status"])

    op.create_table(
        "support_ticket_messages",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("ticket_id", sa.Uuid(), sa.ForeignKey("support_tickets.id"), nullable=False),
        sa.Column("author_kind", sa.String(16), nullable=False),
        sa.Column("author_user_id", sa.Uuid(), sa.ForeignKey("users.id")),
        sa.Column("author_admin_id", sa.Uuid(), sa.ForeignKey("admins.id")),
        sa.Column("body", sa.String(4000)),
        sa.Column("attachment_id", sa.Uuid(), sa.ForeignKey("stored_files.id")),
        sa.Column("source_key", sa.String(100), unique=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.clock_timestamp(),
        ),
        sa.CheckConstraint("author_kind IN ('customer','admin')", name="ck_ticket_message_author"),
        sa.CheckConstraint(
            "(author_kind = 'customer' AND author_user_id IS NOT NULL AND author_admin_id IS NULL)"
            " OR (author_kind = 'admin' AND author_admin_id IS NOT NULL "
            "AND author_user_id IS NULL)",
            name="ck_ticket_message_actor",
        ),
        sa.CheckConstraint(
            "(body IS NOT NULL AND length(trim(body)) > 0) OR attachment_id IS NOT NULL",
            name="ck_ticket_message_content",
        ),
    )
    op.create_index(
        "ix_ticket_message_time", "support_ticket_messages", ["ticket_id", "created_at"]
    )

    op.create_table(
        "support_ticket_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("ticket_id", sa.Uuid(), sa.ForeignKey("support_tickets.id"), nullable=False),
        sa.Column("actor_kind", sa.String(16), nullable=False),
        sa.Column("actor_user_id", sa.Uuid(), sa.ForeignKey("users.id")),
        sa.Column("actor_admin_id", sa.Uuid(), sa.ForeignKey("admins.id")),
        sa.Column("action", sa.String(24), nullable=False),
        sa.Column("assigned_admin_id", sa.Uuid(), sa.ForeignKey("admins.id")),
        sa.Column("priority", sa.String(16)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.clock_timestamp(),
        ),
        sa.CheckConstraint(
            "action IN ('created','customer_replied','admin_replied','assigned','unassigned',"
            "'priority_changed','closed','reopened')",
            name="ck_ticket_event_action",
        ),
        sa.CheckConstraint("actor_kind IN ('customer','admin')", name="ck_ticket_event_actor"),
    )
    op.create_index("ix_ticket_event_time", "support_ticket_events", ["ticket_id", "created_at"])
    for table in ("support_ticket_messages", "support_ticket_events"):
        op.execute(
            f"CREATE TRIGGER retain_support_history BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION flexvpn_reject_audit_mutation()"
        )

    op.create_table(
        "service_revocations",
        sa.Column(
            "subscription_id", sa.Uuid(), sa.ForeignKey("subscriptions.id"), primary_key=True
        ),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("term_id", sa.Uuid(), sa.ForeignKey("subscription_terms.id")),
        sa.Column("state_at_request", sa.String(16), nullable=False),
        sa.Column("last_remaining_bytes", sa.BigInteger()),
        sa.Column("last_expiry_at", sa.DateTime(timezone=True)),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_code", sa.String(64)),
        sa.Column(
            "requested_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.clock_timestamp(),
        ),
        sa.Column("provider_removed_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "status IN ('pending','succeeded','manual_review')", name="ck_revocation_status"
        ),
        sa.CheckConstraint("attempt_count >= 0", name="ck_revocation_attempts"),
        sa.CheckConstraint(
            "(status = 'succeeded') = (provider_removed_at IS NOT NULL)",
            name="ck_revocation_removed",
        ),
        sa.CheckConstraint(
            "error_code IS NULL OR error_code ~ '^[a-z][a-z0-9_.-]{0,63}$'",
            name="ck_revocation_error",
        ),
        sa.CheckConstraint(
            "last_remaining_bytes IS NULL OR last_remaining_bytes >= 0",
            name="ck_revocation_bytes",
        ),
    )
    op.execute(
        """
CREATE FUNCTION flexvpn_retain_revocation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Service revocation tombstones are retained';
    END IF;
    IF NEW.subscription_id IS DISTINCT FROM OLD.subscription_id
        OR NEW.user_id IS DISTINCT FROM OLD.user_id
        OR NEW.term_id IS DISTINCT FROM OLD.term_id
        OR NEW.state_at_request IS DISTINCT FROM OLD.state_at_request
        OR NEW.last_remaining_bytes IS DISTINCT FROM OLD.last_remaining_bytes
        OR NEW.last_expiry_at IS DISTINCT FROM OLD.last_expiry_at
        OR NEW.requested_at IS DISTINCT FROM OLD.requested_at
        OR OLD.status = 'succeeded' THEN
        RAISE EXCEPTION 'Service revocation evidence is immutable';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER retain_service_revocation BEFORE UPDATE OR DELETE ON service_revocations
FOR EACH ROW EXECUTE FUNCTION flexvpn_retain_revocation();
"""
    )
    _replace_check(
        "ck_operation_type",
        "provider_operations",
        "operation_type IN ('provision', 'renew', 'disable', 'enable', 'rotate_link')",
    )
    _replace_check(
        "ck_operation_term",
        "provider_operations",
        "(operation_type IN ('provision', 'renew') AND term_id IS NOT NULL) OR "
        "(operation_type IN ('disable', 'enable', 'rotate_link') AND term_id IS NULL)",
    )
    op.create_table(
        "link_rotations",
        sa.Column(
            "operation_id", sa.Uuid(), sa.ForeignKey("provider_operations.id"), primary_key=True
        ),
        sa.Column("subscription_id", sa.Uuid(), sa.ForeignKey("subscriptions.id"), nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("before_credentials", postgresql.JSONB()),
        sa.Column("before_entitlement", postgresql.JSONB()),
        sa.Column("dispatched_at", sa.DateTime(timezone=True)),
        sa.Column("reconcile_attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("review_notified", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.clock_timestamp(),
        ),
        sa.CheckConstraint(
            "dispatched_at IS NULL OR (before_credentials IS NOT NULL "
            "AND before_entitlement IS NOT NULL)",
            name="ck_link_rotation_baseline",
        ),
        sa.CheckConstraint("reconcile_attempts >= 0", name="ck_link_rotation_attempts"),
    )
    op.create_index(
        "ix_link_rotation_subscription_time", "link_rotations", ["subscription_id", "created_at"]
    )
    # The pre-dispatch baseline is write-once evidence for lost-response reconciliation.
    op.execute(
        """
CREATE FUNCTION flexvpn_retain_link_rotation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Link rotation evidence is retained';
    END IF;
    IF NEW.operation_id IS DISTINCT FROM OLD.operation_id
        OR NEW.subscription_id IS DISTINCT FROM OLD.subscription_id
        OR NEW.user_id IS DISTINCT FROM OLD.user_id
        OR NEW.created_at IS DISTINCT FROM OLD.created_at
        OR (OLD.dispatched_at IS NOT NULL AND (
            NEW.dispatched_at IS DISTINCT FROM OLD.dispatched_at
            OR NEW.before_credentials IS DISTINCT FROM OLD.before_credentials
            OR NEW.before_entitlement IS DISTINCT FROM OLD.before_entitlement)) THEN
        RAISE EXCEPTION 'Link rotation baseline is immutable';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER retain_link_rotation BEFORE UPDATE OR DELETE ON link_rotations
FOR EACH ROW EXECUTE FUNCTION flexvpn_retain_link_rotation();
"""
    )
    for key in PERMISSIONS:
        op.execute(f"INSERT INTO permissions(key) VALUES ('{key}') ON CONFLICT DO NOTHING")


def downgrade() -> None:
    # Refuse to discard retained customer conversations, deliveries or revocation evidence.
    op.execute(
        """DO $$ BEGIN IF EXISTS(SELECT 1 FROM support_tickets)
        OR EXISTS(SELECT 1 FROM notification_deliveries)
        OR EXISTS(SELECT 1 FROM service_revocations)
        OR EXISTS(SELECT 1 FROM provider_operations WHERE operation_type = 'rotate_link')
        OR EXISTS(SELECT 1 FROM broadcast_jobs WHERE content_kind != 'text')
        OR EXISTS(SELECT 1 FROM customer_configurations WHERE kind = 'notifications')
        OR EXISTS(SELECT 1 FROM admin_audit_logs WHERE target_type = 'ticket')
        THEN RAISE EXCEPTION 'Phase 4-B history exists; use forward recovery'; END IF; END $$"""
    )
    for key in PERMISSIONS:
        op.execute(f"DELETE FROM role_permissions WHERE permission_key='{key}'")
        op.execute(f"DELETE FROM permissions WHERE key='{key}'")
    op.drop_index("ix_link_rotation_subscription_time", table_name="link_rotations")
    op.drop_table("link_rotations")
    op.execute("DROP FUNCTION flexvpn_retain_link_rotation()")
    _replace_check(
        "ck_operation_term",
        "provider_operations",
        "(operation_type IN ('provision', 'renew') AND term_id IS NOT NULL) OR "
        "(operation_type IN ('disable', 'enable') AND term_id IS NULL)",
    )
    _replace_check(
        "ck_operation_type",
        "provider_operations",
        "operation_type IN ('provision', 'renew', 'disable', 'enable')",
    )
    op.drop_table("service_revocations")
    op.execute("DROP FUNCTION flexvpn_retain_revocation()")
    op.drop_index("ix_ticket_event_time", table_name="support_ticket_events")
    op.drop_table("support_ticket_events")
    op.drop_index("ix_ticket_message_time", table_name="support_ticket_messages")
    op.drop_table("support_ticket_messages")
    op.drop_index("ix_ticket_assignee", table_name="support_tickets")
    op.drop_index("ix_ticket_user_time", table_name="support_tickets")
    op.drop_index("ix_ticket_queue", table_name="support_tickets")
    op.drop_table("support_tickets")
    op.drop_index("ix_notification_broadcast_status", table_name="notification_deliveries")
    op.drop_index("ix_notification_event_status", table_name="notification_deliveries")
    op.drop_table("notification_deliveries")
    op.drop_constraint("ck_broadcast_source", "broadcast_jobs", type_="check")
    op.drop_constraint("ck_broadcast_content", "broadcast_jobs", type_="check")
    op.drop_column("broadcast_jobs", "source_message_id")
    op.drop_column("broadcast_jobs", "source_chat_id")
    op.drop_column("broadcast_jobs", "content_kind")
    op.alter_column("broadcast_jobs", "message", nullable=False)
    _replace_check(
        "ck_customer_config_kind",
        "customer_configurations",
        "kind IN ('channels','guides','support')",
    )
    _replace_check("ck_admin_audit_target", "admin_audit_logs", _in("target_type", TARGETS))
    _replace_check("ck_admin_audit_action", "admin_audit_logs", _in("action", ACTIONS))
