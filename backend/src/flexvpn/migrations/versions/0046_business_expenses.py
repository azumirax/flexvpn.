"""Business expenses for the profit statement (spec §3 amendment 2026-12-01).

- `business_expenses`: owner-entered monthly or one-time costs with an optional panel, product
  or server, an optional end date and an optional note. An amount may be unknown (NULL); the
  profit statement then shows its period as uncertain. A monthly cost that already counted in
  earlier days is changed by ending it and starting a new row, so earlier reports keep their
  figures. Nothing here posts to the ledger.
- Audit actions `expense.saved` / `expense.deleted` and target `expense`.
Downgrade drops the table; it refuses while expenses or their audit records exist.
"""

import importlib

import sqlalchemy as sa
from alembic import op

revision = "0046_business_expenses"
down_revision = "0045_service_end"
branch_labels = None
depends_on = None

_part3 = importlib.import_module("flexvpn.migrations.versions.0027_p5_part3")
_actions = importlib.import_module("flexvpn.migrations.versions.0042_provider_compatibility")
_targets = importlib.import_module("flexvpn.migrations.versions.0030_payment_sms_reliability")
ACTIONS = [*_actions.ACTIONS, *_actions.NEW_ACTIONS]
NEW_ACTIONS = ["expense.saved", "expense.deleted"]
TARGETS = [*_targets.TARGETS, *_targets.NEW_TARGETS]
NEW_TARGETS = ["expense"]


def upgrade() -> None:
    op.create_table(
        "business_expenses",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("amount_rial", sa.BigInteger()),
        sa.Column("starts_on", sa.Date(), nullable=False),
        sa.Column("ends_on", sa.Date()),
        sa.Column("provider_connection_id", sa.Uuid(), sa.ForeignKey("provider_connections.id")),
        sa.Column("product_id", sa.Uuid(), sa.ForeignKey("products.id")),
        sa.Column("server_name", sa.String(200)),
        sa.Column("includes_traffic", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("note", sa.Text()),
        sa.Column("created_by_admin_id", sa.Uuid(), sa.ForeignKey("admins.id"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("length(trim(title)) BETWEEN 1 AND 200", name="ck_expense_title"),
        sa.CheckConstraint("kind IN ('monthly','one_time')", name="ck_expense_kind"),
        sa.CheckConstraint("amount_rial IS NULL OR amount_rial > 0", name="ck_expense_amount"),
        sa.CheckConstraint(
            "ends_on IS NULL OR (kind = 'monthly' AND ends_on >= starts_on)",
            name="ck_expense_dates",
        ),
        sa.CheckConstraint(
            "num_nonnulls(provider_connection_id, product_id, server_name) <= 1",
            name="ck_expense_target",
        ),
        sa.CheckConstraint(
            "server_name IS NULL OR length(trim(server_name)) BETWEEN 1 AND 200",
            name="ck_expense_server",
        ),
        sa.CheckConstraint(
            "NOT includes_traffic OR (kind = 'monthly' AND server_name IS NULL)",
            name="ck_expense_traffic",
        ),
        sa.CheckConstraint("note IS NULL OR length(note) <= 1000", name="ck_expense_note"),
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
            IF EXISTS(SELECT 1 FROM business_expenses)
               OR EXISTS(SELECT 1 FROM admin_audit_logs WHERE target_type = 'expense') THEN
                RAISE EXCEPTION 'Business expenses are recorded; use forward recovery';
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
    op.drop_table("business_expenses")
