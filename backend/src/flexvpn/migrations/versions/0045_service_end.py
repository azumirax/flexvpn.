"""Issue #102: ended services — reminders during a grace period, then automatic removal.

- `service_end_cycles`: one row per service and entitlement cycle whose traffic or validity
  ended (provider-verified), with the end time, when the grace period counts from (the end, or
  the moment a late-detected end was found, spread over a day so a backlog never removes or
  messages every old service at once), how many reminder slots are done, and whether a renewal
  or reactivation cancelled it or its removal was requested. The primary key makes every cycle
  count once, so restarts, retries and concurrent workers cannot repeat a reminder.
- `subscription_restrictions.reason` gains `ENDED_REMOVED`: an automatic removal, permanent
  like a voluntary deletion (the restriction guard refuses to change or remove it), but it
  never says the customer gave up a refund.
- `service_revocations.automatic`: the removal was scheduled by the service-end policy (no
  "service deleted" notice; the customer had the reminders).
Downgrade drops the cycle table and the column; it refuses while automatic removals exist.
"""

import sqlalchemy as sa
from alembic import op

revision = "0045_service_end"
down_revision = "0044_data_retention"
branch_labels = None
depends_on = None

OLD_REASONS = "'REFUND_PENDING','REFUNDED','VOLUNTARY_DELETE','ROLLBACK'"
NEW_REASONS = OLD_REASONS + ",'ENDED_REMOVED'"
PERMANENT_BEFORE = "IF OLD.reason IN ('REFUNDED','VOLUNTARY_DELETE') THEN"
PERMANENT_AFTER = "IF OLD.reason IN ('REFUNDED','VOLUNTARY_DELETE','ENDED_REMOVED') THEN"


def _replace_function(name: str, before: str, after: str) -> None:
    definition = op.get_bind().scalar(
        sa.text("SELECT pg_get_functiondef(CAST(:name AS regprocedure))"), {"name": name + "()"}
    )
    if not isinstance(definition, str) or before not in definition:
        raise RuntimeError("Unexpected previous migration function definition")
    op.execute(definition.replace(before, after))


def upgrade() -> None:
    op.create_table(
        "service_end_cycles",
        sa.Column("subscription_id", sa.Uuid(), sa.ForeignKey("subscriptions.id"), nullable=False),
        sa.Column("cycle_id", sa.Uuid(), sa.ForeignKey("subscription_terms.id"), nullable=False),
        sa.Column("cause", sa.String(16), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("grace_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reminders_done", sa.SmallInteger(), server_default="0", nullable=False),
        sa.Column("cancelled_at", sa.DateTime(timezone=True)),
        sa.Column("cancel_reason", sa.String(32)),
        sa.Column("removal_requested_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("subscription_id", "cycle_id"),
        sa.CheckConstraint("cause IN ('traffic','expiry')", name="ck_service_end_cause"),
        sa.CheckConstraint("reminders_done BETWEEN 0 AND 3", name="ck_service_end_reminders"),
        sa.CheckConstraint("grace_from >= ended_at", name="ck_service_end_grace"),
        sa.CheckConstraint(
            "cancelled_at IS NULL OR removal_requested_at IS NULL", name="ck_service_end_final"
        ),
    )
    op.create_index(
        "ix_service_end_open",
        "service_end_cycles",
        ["grace_from"],
        postgresql_where=sa.text("cancelled_at IS NULL AND removal_requested_at IS NULL"),
    )
    op.add_column(
        "service_revocations",
        sa.Column("automatic", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.drop_constraint("ck_restriction_reason", "subscription_restrictions", type_="check")
    op.create_check_constraint(
        "ck_restriction_reason", "subscription_restrictions", f"reason IN ({NEW_REASONS})"
    )
    _replace_function("guard_subscription_restriction", PERMANENT_BEFORE, PERMANENT_AFTER)


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text("SELECT EXISTS (SELECT 1 FROM service_revocations WHERE automatic)")
    ):
        raise RuntimeError("Automatic service removals exist; restore the pre-update backup")
    _replace_function("guard_subscription_restriction", PERMANENT_AFTER, PERMANENT_BEFORE)
    op.drop_constraint("ck_restriction_reason", "subscription_restrictions", type_="check")
    op.create_check_constraint(
        "ck_restriction_reason", "subscription_restrictions", f"reason IN ({OLD_REASONS})"
    )
    op.drop_column("service_revocations", "automatic")
    op.drop_index("ix_service_end_open", table_name="service_end_cycles")
    op.drop_table("service_end_cycles")
