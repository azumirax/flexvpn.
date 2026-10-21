"""Stop a queued or running broadcast (Admin CRUD audit G3, 2026-10-20).

Additive: `broadcast_jobs.stopped_at/stopped_by_admin_id` (both set or both null) and the
audit action `broadcast.stopped`. Stopping only skips recipients not yet sent; deliveries
already made and the outbox history stay unchanged. Older code ignores the columns.
Downgrade refuses while a stop is recorded (forward recovery keeps that history).
"""

import importlib

import sqlalchemy as sa
from alembic import op

revision = "0029_broadcast_stop"
down_revision = "0028_payment_ownership"
branch_labels = None
depends_on = None

_part3 = importlib.import_module("flexvpn.migrations.versions.0027_p5_part3")
ACTIONS = [*_part3.ACTIONS, *_part3.NEW_ACTIONS]
NEW_ACTIONS = ["broadcast.stopped"]


def upgrade() -> None:
    op.add_column("broadcast_jobs", sa.Column("stopped_at", sa.DateTime(timezone=True)))
    op.add_column(
        "broadcast_jobs",
        sa.Column("stopped_by_admin_id", sa.Uuid(), sa.ForeignKey("admins.id")),
    )
    op.create_check_constraint(
        "ck_broadcast_stop",
        "broadcast_jobs",
        "(stopped_at IS NULL) = (stopped_by_admin_id IS NULL)",
    )
    _part3._replace_check(
        "ck_admin_audit_action", "admin_audit_logs", _part3._in("action", ACTIONS + NEW_ACTIONS)
    )


def downgrade() -> None:
    op.execute(
        """DO $$ BEGIN
        IF EXISTS(SELECT 1 FROM broadcast_jobs WHERE stopped_at IS NOT NULL)
           OR EXISTS(SELECT 1 FROM admin_audit_logs WHERE action = 'broadcast.stopped')
        THEN RAISE EXCEPTION 'Stopped broadcast history exists; use forward recovery';
        END IF; END $$"""
    )
    _part3._replace_check(
        "ck_admin_audit_action", "admin_audit_logs", _part3._in("action", ACTIONS)
    )
    op.drop_constraint("ck_broadcast_stop", "broadcast_jobs", type_="check")
    op.drop_column("broadcast_jobs", "stopped_by_admin_id")
    op.drop_column("broadcast_jobs", "stopped_at")
