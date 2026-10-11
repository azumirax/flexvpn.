"""Phase 5-B3: reporting/export audit, backups, media assets, maintenance/content settings."""

import importlib
from datetime import datetime

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0023_phase5_b3_management"
down_revision = "0022_manual_free_permission"
branch_labels = None
depends_on = None

_previous = importlib.import_module("flexvpn.migrations.versions.0021_reseller_orders_read")

ACTIONS = [*_previous.ACTIONS, *_previous.NEW_ACTIONS]
NEW_ACTIONS = [
    "report.exported",
    "backup.configured",
    "backup.created",
    "backup.downloaded",
    "backup.deleted",
    "backup.verified",
    "maintenance.changed",
    "content.published",
    "asset.uploaded",
    "asset.archived",
]
TARGETS = [*_previous.TARGETS, *_previous.NEW_TARGETS]
NEW_TARGETS = ["report_export", "backup", "media_asset"]
OLD_KINDS = "kind IN ('channels','guides','support','notifications')"
KINDS = "kind IN ('channels','guides','support','notifications','maintenance','content')"
# Registered only; no role is backfilled. The installed owner holds them through "*".
PERMISSIONS = (
    "business_dashboard.read",
    "reports.export",
    "backups.read",
    "backups.manage",
    "backups.restore",
    "maintenance.manage",
    "content.manage",
)

APPEND_ONLY = """
CREATE FUNCTION protect_report_export() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Report export history is append-only';
END $$;
CREATE TRIGGER protect_report_exports BEFORE UPDATE OR DELETE ON report_exports
FOR EACH ROW EXECUTE FUNCTION protect_report_export();
CREATE FUNCTION protect_backup_policy() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Backup policy history is append-only';
END $$;
CREATE TRIGGER protect_backup_policies BEFORE UPDATE OR DELETE ON backup_policies
FOR EACH ROW EXECUTE FUNCTION protect_backup_policy();
"""


def _in(column: str, values: list[str]) -> str:
    return f"{column} IN (" + ", ".join(f"'{value}'" for value in values) + ")"


def _replace_check(name: str, table: str, definition: str) -> None:
    op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(name, table, definition)


def _created_at() -> sa.Column[datetime]:
    return sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        server_default=sa.text("clock_timestamp()"),
        nullable=False,
    )


def upgrade() -> None:
    _replace_check(
        "ck_admin_audit_action", "admin_audit_logs", _in("action", ACTIONS + NEW_ACTIONS)
    )
    _replace_check(
        "ck_admin_audit_target", "admin_audit_logs", _in("target_type", TARGETS + NEW_TARGETS)
    )
    _replace_check("ck_customer_config_kind", "customer_configurations", KINDS)
    for key in PERMISSIONS:
        op.execute(
            sa.text(
                "INSERT INTO permissions (key) VALUES (:key) ON CONFLICT DO NOTHING"
            ).bindparams(key=key)
        )
    op.create_index("ix_order_settlement_time", "order_settlements", ["created_at"])
    op.create_table(
        "report_exports",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("actor_admin_id", sa.Uuid(), sa.ForeignKey("admins.id"), nullable=False),
        sa.Column("report", sa.String(32), nullable=False),
        sa.Column("format", sa.String(8), nullable=False),
        sa.Column("filters", postgresql.JSONB(), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        _created_at(),
        sa.CheckConstraint("format IN ('csv','xlsx')", name="ck_report_export_format"),
        sa.CheckConstraint("row_count >= 0", name="ck_report_export_rows"),
    )
    op.create_index(
        "ix_report_export_actor_time", "report_exports", ["actor_admin_id", "created_at"]
    )
    op.create_table(
        "backup_policies",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("settings", postgresql.JSONB(), nullable=False),
        sa.Column("actor_admin_id", sa.Uuid(), sa.ForeignKey("admins.id"), nullable=False),
        _created_at(),
    )
    op.create_table(
        "backup_runs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("trigger", sa.String(16), nullable=False),
        sa.Column("state", sa.String(16), server_default="queued", nullable=False),
        sa.Column("requested_by_admin_id", sa.Uuid(), sa.ForeignKey("admins.id")),
        sa.Column("policy_id", sa.Uuid(), sa.ForeignKey("backup_policies.id")),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("archive_name", sa.String(100), unique=True),
        sa.Column("byte_size", sa.BigInteger()),
        sa.Column("checksum_sha256", sa.String(64)),
        sa.Column("manifest", postgresql.JSONB()),
        sa.Column("error_code", sa.String(64)),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.Column("delivery_state", sa.String(16), server_default="not_configured", nullable=False),
        sa.Column("delivery_attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("delivered_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "trigger IN ('manual','scheduled','emergency')", name="ck_backup_run_trigger"
        ),
        sa.CheckConstraint(
            "state IN ('queued','running','succeeded','failed','deleted')",
            name="ck_backup_run_state",
        ),
        sa.CheckConstraint(
            "state != 'succeeded' OR (archive_name IS NOT NULL AND byte_size IS NOT NULL "
            "AND checksum_sha256 IS NOT NULL AND finished_at IS NOT NULL)",
            name="ck_backup_run_success",
        ),
        sa.CheckConstraint(
            "(state = 'deleted') = (deleted_at IS NOT NULL)", name="ck_backup_run_deleted"
        ),
        sa.CheckConstraint(
            "state != 'running' OR lease_until IS NOT NULL", name="ck_backup_run_lease"
        ),
        sa.CheckConstraint(
            "delivery_state IN ('not_configured','pending','sent','failed')",
            name="ck_backup_run_delivery",
        ),
        sa.CheckConstraint(
            "archive_name IS NULL OR "
            "archive_name ~ '^flexvpn-backup-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}\\.zip$'",
            name="ck_backup_run_archive_name",
        ),
    )
    op.create_index("ix_backup_run_state_time", "backup_runs", ["state", "started_at"])
    op.create_table(
        "media_assets",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "file_id", sa.Uuid(), sa.ForeignKey("stored_files.id"), nullable=False, unique=True
        ),
        sa.Column("purpose", sa.String(16), nullable=False),
        sa.Column("label", sa.String(200), nullable=False),
        sa.Column("content_type", sa.String(32), nullable=False),
        sa.Column("width", sa.Integer(), nullable=False),
        sa.Column("height", sa.Integer(), nullable=False),
        sa.Column("byte_size", sa.Integer(), nullable=False),
        sa.Column("checksum_sha256", sa.String(64), nullable=False),
        sa.Column("uploaded_by_admin_id", sa.Uuid(), sa.ForeignKey("admins.id"), nullable=False),
        _created_at(),
        sa.Column("archived_at", sa.DateTime(timezone=True)),
        sa.Column("archived_by_admin_id", sa.Uuid(), sa.ForeignKey("admins.id")),
        sa.CheckConstraint("purpose IN ('banner','bank_icon')", name="ck_media_asset_purpose"),
        sa.CheckConstraint(
            "content_type IN ('image/jpeg','image/png','image/webp')",
            name="ck_media_asset_type",
        ),
        sa.CheckConstraint(
            "width > 0 AND height > 0 AND byte_size > 0", name="ck_media_asset_dimensions"
        ),
        sa.CheckConstraint(
            "(archived_at IS NULL) = (archived_by_admin_id IS NULL)",
            name="ck_media_asset_archived",
        ),
    )
    op.create_index("ix_media_asset_purpose_time", "media_assets", ["purpose", "created_at"])
    op.execute(APPEND_ONLY)


def downgrade() -> None:
    # Audit, export and backup history and permission grants are retained evidence; refuse a
    # destructive rollback once any of them exists and use forward recovery instead.
    op.execute(
        """DO $$ BEGIN
        IF EXISTS(SELECT 1 FROM report_exports) OR EXISTS(SELECT 1 FROM backup_runs)
           OR EXISTS(SELECT 1 FROM backup_policies) OR EXISTS(SELECT 1 FROM media_assets)
           OR EXISTS(SELECT 1 FROM customer_configurations
                     WHERE kind IN ('maintenance','content'))
           OR EXISTS(SELECT 1 FROM role_permissions WHERE permission_key IN (
               'business_dashboard.read','reports.export','backups.read','backups.manage',
               'backups.restore','maintenance.manage','content.manage'))
           OR EXISTS(SELECT 1 FROM admin_audit_logs WHERE action IN (
               'report.exported','backup.configured','backup.created','backup.downloaded',
               'backup.deleted','backup.verified','maintenance.changed','content.published',
               'asset.uploaded','asset.archived'))
        THEN RAISE EXCEPTION 'Phase 5-B3 history exists; use forward recovery';
        END IF; END $$"""
    )
    op.execute("DROP TRIGGER protect_backup_policies ON backup_policies")
    op.execute("DROP FUNCTION protect_backup_policy()")
    op.execute("DROP TRIGGER protect_report_exports ON report_exports")
    op.execute("DROP FUNCTION protect_report_export()")
    op.drop_index("ix_media_asset_purpose_time", table_name="media_assets")
    op.drop_table("media_assets")
    op.drop_index("ix_backup_run_state_time", table_name="backup_runs")
    op.drop_table("backup_runs")
    op.drop_table("backup_policies")
    op.drop_index("ix_report_export_actor_time", table_name="report_exports")
    op.drop_table("report_exports")
    op.drop_index("ix_order_settlement_time", table_name="order_settlements")
    for key in PERMISSIONS:
        op.execute(sa.text("DELETE FROM permissions WHERE key = :key").bindparams(key=key))
    _replace_check("ck_customer_config_kind", "customer_configurations", OLD_KINDS)
    _replace_check("ck_admin_audit_target", "admin_audit_logs", _in("target_type", TARGETS))
    _replace_check("ck_admin_audit_action", "admin_audit_logs", _in("action", ACTIONS))
