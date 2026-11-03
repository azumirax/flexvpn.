"""Remove an admin logically; re-adding grants only new roles (Issue #78, spec §6.4, R11).

- `admins.removed_at` with `ck_admin_removed` (a removed admin is never active). Removal, in one
  transaction, deactivates the admin, revokes every session, drops every role, releases the
  admin's customers (each audited) and open tickets, and records `admin.removed`. The row stays:
  sessions, login proofs, audit and financial decisions reference it.
- audit actions `admin.removed` and `admin.restored`.
0039 code keeps working: it never sets the new column.
Downgrade refuses once an admin is removed or a new action is recorded (forward recovery).
"""

import importlib

import sqlalchemy as sa
from alembic import op

revision = "0040_admin_removal"
down_revision = "0039_catalog_removal"
branch_labels = None
depends_on = None

_part3 = importlib.import_module("flexvpn.migrations.versions.0027_p5_part3")
_previous = importlib.import_module("flexvpn.migrations.versions.0039_catalog_removal")
ACTIONS = [*_previous.ACTIONS, *_previous.NEW_ACTIONS]
NEW_ACTIONS = ["admin.removed", "admin.restored"]


def upgrade() -> None:
    op.add_column("admins", sa.Column("removed_at", sa.DateTime(timezone=True)))
    op.create_check_constraint("ck_admin_removed", "admins", "removed_at IS NULL OR NOT is_active")
    _part3._replace_check(
        "ck_admin_audit_action", "admin_audit_logs", _part3._in("action", ACTIONS + NEW_ACTIONS)
    )


def downgrade() -> None:
    op.execute(
        """DO $$ BEGIN
        IF EXISTS(SELECT 1 FROM admins WHERE removed_at IS NOT NULL)
           OR EXISTS(SELECT 1 FROM admin_audit_logs
                     WHERE action IN ('admin.removed', 'admin.restored'))
        THEN RAISE EXCEPTION 'Admin removal history exists; use forward recovery';
        END IF; END $$"""
    )
    _part3._replace_check(
        "ck_admin_audit_action", "admin_audit_logs", _part3._in("action", ACTIONS)
    )
    op.drop_constraint("ck_admin_removed", "admins", type_="check")
    op.drop_column("admins", "removed_at")
