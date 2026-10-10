"""Admin core: permission scope, role versions, customer assignment, login-proof fence."""

import sqlalchemy as sa
from alembic import op

revision = "0020_admin_core_scope"
down_revision = "0019_renewal_codes"
branch_labels = None
depends_on = None

BASE_ACTIONS = (
    "owner.initialized admin.created admin.updated admin.roles_changed role.created "
    "role.permissions_changed user.updated session.created session.logged_out session.revoked "
    "category.created category.updated product.created product.updated version.published "
    "version.selected provider.created provider.updated group.created group.updated "
    "mapping.created mapping.updated trial_policy.created trial_policy.updated trial.issued "
    "subscription.disable_requested order.created order.funded order.cancelled "
    "order.invalidated bank.saved destination.saved payment_policy.published attempt.created "
    "attempt.expired attempt.cancelled receipt.submitted late_claim.created sms.configured "
    "parser.configured review.decided parser.suspended promotion.configured "
    "customer.controlled customer.configured broadcast.created order.discounted "
    "refund.configured refund.reviewed refund.paid refund.card_read refund.created "
    "gift.confirmed inventory.configured renewal.configured profile.saved test_offer.saved "
    "test_offer.reset provider.groups_refreshed subscription.manual_created "
    "subscription.enable_requested provider.test_on_hold provider.test_deleted "
    "ticket.replied ticket.assigned ticket.closed ticket.reopened ticket.priority_changed"
).split()


def _actions(values: list[str]) -> str:
    return "action IN (" + ", ".join(f"'{value}'" for value in values) + ")"


def _replace_action_check(values: list[str]) -> None:
    op.drop_constraint("ck_admin_audit_action", "admin_audit_logs", type_="check")
    op.create_check_constraint("ck_admin_audit_action", "admin_audit_logs", _actions(values))


def upgrade() -> None:
    # Existing grants keep their effective behavior: every current grant is GLOBAL.
    op.add_column(
        "role_permissions",
        sa.Column("scope", sa.String(8), nullable=False, server_default="global"),
    )
    op.create_check_constraint(
        "ck_role_permission_scope", "role_permissions", "scope IN ('global', 'own')"
    )
    op.add_column("roles", sa.Column("version", sa.Integer(), nullable=False, server_default="1"))
    op.create_table(
        "customer_assignments",
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("admin_id", sa.Uuid(), sa.ForeignKey("admins.id"), nullable=False),
        sa.Column("assigned_by_admin_id", sa.Uuid(), sa.ForeignKey("admins.id"), nullable=False),
        sa.Column(
            "assigned_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
    )
    op.create_index("ix_customer_assignment_admin", "customer_assignments", ["admin_id", "user_id"])
    op.create_table(
        "admin_login_proofs",
        sa.Column("digest", sa.String(64), primary_key=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("digest ~ '^[0-9a-f]{64}$'", name="ck_admin_login_proof_digest"),
    )
    op.create_index("ix_admin_login_proof_expiry", "admin_login_proofs", ["expires_at"])
    _replace_action_check([*BASE_ACTIONS, "customer.assigned"])


def downgrade() -> None:
    # Scoped authority and assignments are access-control history: forward recovery only.
    op.execute(
        """DO $$ BEGIN IF EXISTS(SELECT 1 FROM role_permissions WHERE scope != 'global')
        OR EXISTS(SELECT 1 FROM customer_assignments)
        OR EXISTS(SELECT 1 FROM admin_audit_logs WHERE action = 'customer.assigned')
        THEN RAISE EXCEPTION 'Phase 5-B1 scope history exists; use forward recovery'; END IF;
        END $$"""
    )
    _replace_action_check(BASE_ACTIONS)
    op.drop_index("ix_admin_login_proof_expiry", table_name="admin_login_proofs")
    op.drop_table("admin_login_proofs")
    op.drop_index("ix_customer_assignment_admin", table_name="customer_assignments")
    op.drop_table("customer_assignments")
    op.drop_column("roles", "version")
    op.drop_constraint("ck_role_permission_scope", "role_permissions", type_="check")
    op.drop_column("role_permissions", "scope")
