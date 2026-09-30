"""Identity state, granular access indexes/catalog and append-only admin audit.

Existing identity and owner grants are preserved. Existing timestamps represent
migration time because Phase 1 did not record original creation times.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import insert

revision = "0002_identity_access_audit"
down_revision = "0001_foundation"
branch_labels = None
depends_on = None

# Frozen migration data; do not import the evolving runtime permission catalog.
PERMISSIONS = (
    "users.read",
    "users.manage",
    "admins.read",
    "admins.manage",
    "roles.read",
    "roles.manage",
    "audit.read",
)


def upgrade() -> None:
    for table in ("users", "telegram_identities", "admins"):
        op.add_column(
            table,
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
        )
    for table in ("users", "admins"):
        op.add_column(
            table,
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        )
    op.create_index("ix_admin_roles_role_admin", "admin_roles", ["role_id", "admin_id"])
    op.create_index(
        "ix_role_permissions_permission_role", "role_permissions", ["permission_key", "role_id"]
    )
    catalog = sa.table("permissions", sa.column("key", sa.String(100)))
    op.execute(
        insert(catalog).values([{"key": key} for key in PERMISSIONS]).on_conflict_do_nothing()
    )
    op.create_table(
        "admin_audit_logs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("actor_admin_id", sa.Uuid(), nullable=False),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("target_type", sa.String(16), nullable=False),
        sa.Column("target_id", sa.Uuid(), nullable=False),
        sa.Column("correlation_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["actor_admin_id"], ["admins.id"]),
        sa.CheckConstraint(
            "action IN ('owner.initialized', 'admin.created', 'admin.updated', "
            "'admin.roles_changed', 'role.created', 'role.permissions_changed', 'user.updated')",
            name="ck_admin_audit_action",
        ),
        sa.CheckConstraint(
            "target_type IN ('user', 'admin', 'role')", name="ck_admin_audit_target"
        ),
    )
    op.create_index(
        "ix_admin_audit_actor_time", "admin_audit_logs", ["actor_admin_id", "created_at"]
    )
    op.create_index(
        "ix_admin_audit_target_time", "admin_audit_logs", ["target_type", "target_id", "created_at"]
    )
    op.execute("""
        CREATE FUNCTION flexvpn_reject_audit_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'Admin audit records are append-only' USING ERRCODE = '23514';
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER admin_audit_append_only
        BEFORE UPDATE OR DELETE ON admin_audit_logs
        FOR EACH ROW EXECUTE FUNCTION flexvpn_reject_audit_mutation()
    """)


def downgrade() -> None:
    # Destructive maintenance only: archive audit data before any production downgrade.
    op.drop_table("admin_audit_logs")
    op.execute("DROP FUNCTION flexvpn_reject_audit_mutation()")
    # Preserve catalog/grant data: this revision cannot know which keys predated it.
    op.drop_index("ix_role_permissions_permission_role", table_name="role_permissions")
    op.drop_index("ix_admin_roles_role_admin", table_name="admin_roles")
    for table in ("users", "admins"):
        op.drop_column(table, "is_active")
    for table in ("users", "telegram_identities", "admins"):
        op.drop_column(table, "created_at")
