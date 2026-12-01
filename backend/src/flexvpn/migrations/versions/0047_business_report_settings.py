"""Automatic Telegram business reports for admins (spec §3.2, 2026-12-01).

- `business_report_settings`: one row per report kind (daily, weekly, monthly) with on/off and
  the admins the owner chose. Report periods are sent once each through the existing outbox
  (deduplication key per period); nothing here posts to the ledger.
- Audit action `report_setting.saved` and target `report_setting`.
Downgrade drops the table; it refuses while settings or their audit records exist.
"""

import importlib

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0047_business_report_settings"
down_revision = "0046_monthly_expenses"
branch_labels = None
depends_on = None

_part3 = importlib.import_module("flexvpn.migrations.versions.0027_p5_part3")
_previous = importlib.import_module("flexvpn.migrations.versions.0046_monthly_expenses")
ACTIONS = [*_previous.ACTIONS, *_previous.NEW_ACTIONS]
NEW_ACTIONS = ["report_setting.saved"]
TARGETS = [*_previous.TARGETS, *_previous.NEW_TARGETS]
NEW_TARGETS = ["report_setting"]


def upgrade() -> None:
    op.create_table(
        "business_report_settings",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("kind", sa.String(16), nullable=False, unique=True),
        sa.Column("enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column(
            "admin_ids",
            postgresql.ARRAY(sa.Uuid()),
            server_default=sa.text("'{}'::uuid[]"),
            nullable=False,
        ),
        sa.Column("updated_by_admin_id", sa.Uuid(), sa.ForeignKey("admins.id"), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("kind IN ('daily', 'weekly', 'monthly')", name="ck_report_setting_kind"),
    )
    _part3._replace_check(
        "ck_admin_audit_action", "admin_audit_logs", _part3._in("action", ACTIONS + NEW_ACTIONS)
    )
    _part3._replace_check(
        "ck_admin_audit_target",
        "admin_audit_logs",
        _part3._in("target_type", TARGETS + NEW_TARGETS),
    )


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS(SELECT 1 FROM business_report_settings)
               OR EXISTS(SELECT 1 FROM admin_audit_logs WHERE target_type = 'report_setting') THEN
                RAISE EXCEPTION 'Report settings are recorded; use forward recovery';
            END IF;
        END $$;
        """
    )
    _part3._replace_check(
        "ck_admin_audit_target", "admin_audit_logs", _part3._in("target_type", TARGETS)
    )
    _part3._replace_check(
        "ck_admin_audit_action", "admin_audit_logs", _part3._in("action", ACTIONS)
    )
    op.drop_table("business_report_settings")
