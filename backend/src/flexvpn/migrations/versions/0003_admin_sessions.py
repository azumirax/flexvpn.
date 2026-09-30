"""Server-side admin sessions and session events in the existing audit stream."""

import sqlalchemy as sa
from alembic import op

revision = "0003_admin_sessions"
down_revision = "0002_identity_access_audit"
branch_labels = None
depends_on = None

OLD_ACTIONS = (
    "'owner.initialized', 'admin.created', 'admin.updated', 'admin.roles_changed', "
    "'role.created', 'role.permissions_changed', 'user.updated'"
)


def upgrade() -> None:
    op.create_table(
        "admin_sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("admin_id", sa.Uuid(), nullable=False),
        sa.Column("credential_digest", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["admin_id"], ["admins.id"]),
        sa.UniqueConstraint("credential_digest"),
        sa.CheckConstraint("credential_digest ~ '^[0-9a-f]{64}$'", name="ck_admin_session_digest"),
        sa.CheckConstraint("expires_at > created_at", name="ck_admin_session_expiry"),
        sa.CheckConstraint(
            "revoked_at IS NULL OR revoked_at >= created_at", name="ck_admin_session_revocation"
        ),
    )
    op.create_index("ix_admin_sessions_admin_expiry", "admin_sessions", ["admin_id", "expires_at"])
    op.create_index("ix_admin_sessions_expiry", "admin_sessions", ["expires_at"])
    op.drop_constraint("ck_admin_audit_action", "admin_audit_logs")
    op.drop_constraint("ck_admin_audit_target", "admin_audit_logs")
    op.create_check_constraint(
        "ck_admin_audit_action",
        "admin_audit_logs",
        f"action IN ({OLD_ACTIONS}, 'session.created', 'session.logged_out', 'session.revoked')",
    )
    op.create_check_constraint(
        "ck_admin_audit_target",
        "admin_audit_logs",
        "target_type IN ('user', 'admin', 'role', 'admin_session')",
    )


def downgrade() -> None:
    # Destructive session maintenance. Retain append-only security event history:
    # NOT VALID preserves existing new events while enforcing Phase 2-A.1 for new rows.
    op.drop_table("admin_sessions")
    op.drop_constraint("ck_admin_audit_action", "admin_audit_logs")
    op.drop_constraint("ck_admin_audit_target", "admin_audit_logs")
    op.execute(
        "ALTER TABLE admin_audit_logs ADD CONSTRAINT ck_admin_audit_action "
        f"CHECK (action IN ({OLD_ACTIONS})) NOT VALID"
    )
    op.execute(
        "ALTER TABLE admin_audit_logs ADD CONSTRAINT ck_admin_audit_target "
        "CHECK (target_type IN ('user', 'admin', 'role')) NOT VALID"
    )
