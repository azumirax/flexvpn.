"""Monthly business expenses for the profit statement (spec §3.1, 2026-12-01).

- `monthly_expenses`: one row per Jalali month (its first day) with five owner-entered totals in
  rial (panels, servers, extra traffic, IP, other; NULL = not entered, never zero) and whether
  the plans' per-GB cost of services sold is also deducted. Only the current month is written;
  earlier months keep their saved figures. Nothing here posts to the ledger.
- Audit action `expense.saved` and target `expense`.
Downgrade drops the table; it refuses while expenses or their audit records exist.
"""

import importlib

import sqlalchemy as sa
from alembic import op

revision = "0046_monthly_expenses"
down_revision = "0045_service_end"
branch_labels = None
depends_on = None

_part3 = importlib.import_module("flexvpn.migrations.versions.0027_p5_part3")
_actions = importlib.import_module("flexvpn.migrations.versions.0042_provider_compatibility")
_targets = importlib.import_module("flexvpn.migrations.versions.0030_payment_sms_reliability")
ACTIONS = [*_actions.ACTIONS, *_actions.NEW_ACTIONS]
NEW_ACTIONS = ["expense.saved"]
TARGETS = [*_targets.TARGETS, *_targets.NEW_TARGETS]
NEW_TARGETS = ["expense"]
FIELDS = ("panels_rial", "servers_rial", "traffic_rial", "ip_rial", "other_rial")


def upgrade() -> None:
    op.create_table(
        "monthly_expenses",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("month", sa.Date(), nullable=False, unique=True),
        *(sa.Column(name, sa.BigInteger()) for name in FIELDS),
        sa.Column("per_gb_cost", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("updated_by_admin_id", sa.Uuid(), sa.ForeignKey("admins.id"), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            " AND ".join(f"coalesce({name}, 0) >= 0" for name in FIELDS),
            name="ck_monthly_expense_amounts",
        ),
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
            IF EXISTS(SELECT 1 FROM monthly_expenses)
               OR EXISTS(SELECT 1 FROM admin_audit_logs WHERE target_type = 'expense') THEN
                RAISE EXCEPTION 'Monthly expenses are recorded; use forward recovery';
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
    op.drop_table("monthly_expenses")
