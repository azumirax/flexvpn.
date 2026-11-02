"""Archive and restore admin roles (Admin CRUD audit G4, spec §6.3, Stage 5C).

Additive: `roles.archived_at/archived_by_admin_id` (both set or both null) and the audit
actions `role.archived` and `role.restored`. Roles are never deleted: audit rows reference them.
Two triggers keep the rules in the database as well as in `admin_directory`:
- `guard_role_archive` refuses archiving the owner role or a role any admin still holds;
- `guard_archived_role_assignment` refuses assigning an archived role. It reads the role row
  `FOR SHARE`, so an assignment and an archive of the same role serialize: whichever commits
  first wins and the other fails closed.
Older code ignores the columns; an archived role simply has no admins.
Downgrade refuses while an archive is recorded (forward recovery keeps that history).
"""

import importlib

import sqlalchemy as sa
from alembic import op

revision = "0034_role_archive"
down_revision = "0033_order_status_notices"
branch_labels = None
depends_on = None

_part3 = importlib.import_module("flexvpn.migrations.versions.0027_p5_part3")
_sms = importlib.import_module("flexvpn.migrations.versions.0030_payment_sms_reliability")
ACTIONS = [*_sms.ACTIONS, *_sms.NEW_ACTIONS]
NEW_ACTIONS = ["role.archived", "role.restored"]


def upgrade() -> None:
    op.add_column("roles", sa.Column("archived_at", sa.DateTime(timezone=True)))
    op.add_column("roles", sa.Column("archived_by_admin_id", sa.Uuid(), sa.ForeignKey("admins.id")))
    op.create_check_constraint(
        "ck_role_archive", "roles", "(archived_at IS NULL) = (archived_by_admin_id IS NULL)"
    )
    op.execute("""
        CREATE FUNCTION guard_role_archive() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.archived_at IS NOT NULL AND OLD.archived_at IS NULL THEN
                IF NEW.name = 'owner' THEN
                    RAISE EXCEPTION 'The owner role cannot be archived';
                END IF;
                IF EXISTS (SELECT 1 FROM admin_roles WHERE role_id = NEW.id) THEN
                    RAISE EXCEPTION 'An assigned role cannot be archived';
                END IF;
            END IF;
            RETURN NEW;
        END $$
    """)
    op.execute(
        "CREATE TRIGGER guard_role_archive BEFORE UPDATE ON roles "
        "FOR EACH ROW EXECUTE FUNCTION guard_role_archive()"
    )
    op.execute("""
        CREATE FUNCTION guard_archived_role_assignment() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF (SELECT archived_at FROM roles WHERE id = NEW.role_id FOR SHARE) IS NOT NULL THEN
                RAISE EXCEPTION 'An archived role cannot be assigned';
            END IF;
            RETURN NEW;
        END $$
    """)
    op.execute(
        "CREATE TRIGGER guard_archived_role_assignment BEFORE INSERT OR UPDATE ON admin_roles "
        "FOR EACH ROW EXECUTE FUNCTION guard_archived_role_assignment()"
    )
    _part3._replace_check(
        "ck_admin_audit_action", "admin_audit_logs", _part3._in("action", ACTIONS + NEW_ACTIONS)
    )


def downgrade() -> None:
    op.execute(
        """DO $$ BEGIN
        IF EXISTS(SELECT 1 FROM roles WHERE archived_at IS NOT NULL)
           OR EXISTS(SELECT 1 FROM admin_audit_logs
                     WHERE action IN ('role.archived', 'role.restored'))
        THEN RAISE EXCEPTION 'Role archive history exists; use forward recovery';
        END IF; END $$"""
    )
    _part3._replace_check(
        "ck_admin_audit_action", "admin_audit_logs", _part3._in("action", ACTIONS)
    )
    op.execute("DROP TRIGGER guard_archived_role_assignment ON admin_roles")
    op.execute("DROP FUNCTION guard_archived_role_assignment()")
    op.execute("DROP TRIGGER guard_role_archive ON roles")
    op.execute("DROP FUNCTION guard_role_archive()")
    op.drop_constraint("ck_role_archive", "roles", type_="check")
    op.drop_column("roles", "archived_by_admin_id")
    op.drop_column("roles", "archived_at")
