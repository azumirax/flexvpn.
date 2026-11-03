"""Several PasarGuard connections, one for new services; same-panel moves; cutover review
(Issue #78, spec §6.4, R9).

- `provider_connections.new_services` (backfilled from `enabled`) and `archived_at`. The single
  enabled-master index becomes `uq_pasarguard_new_services` (one connection takes new services);
  `uq_provider_secret_slot` keeps one enabled connection per server secret slot. A connection
  that does not take new services but stays enabled is *legacy*: link, usage and permitted
  management of its own services, no renewal, auto-renew, sale, trial, gift or manual service.
- `provider_connection_endpoints`: append-only history of verified earlier addresses of the SAME
  panel (Operation A). Bindings and frozen selections are never rewritten; identity is compared
  through this history.
- `provider_cutovers`: append-only record of every change of the connection taking new services
  (Operation B); the time and id recognize orders placed before it.
- `cutover_fulfillment_holds`: the separate admin queue for paid orders of the previous
  connection that were not delivered at cutover: never auto-provisioned; an admin approves one
  delivery on the new panel (a manual service, linked here) or sends it to the refund path.
- `product_copies`: provenance of bot plans copied to a new panel; one copy per source version
  and target profile, so a retry never duplicates a plan.
- `protect_phase2c_record`: provider connections and groups may be deleted (their foreign keys
  refuse any with services, bindings, selections or history).
- audit actions `provider.*`, `product.copied` and `fulfillment.*`.
Downgrade refuses once endpoint history, a cutover, a hold, a copy, an archived connection, more
than one enabled connection or a new action exists (forward recovery).
"""

import importlib

import sqlalchemy as sa
from alembic import op

revision = "0041_provider_connections"
down_revision = "0040_admin_removal"
branch_labels = None
depends_on = None

_part3 = importlib.import_module("flexvpn.migrations.versions.0027_p5_part3")
_previous = importlib.import_module("flexvpn.migrations.versions.0040_admin_removal")
_catalog = importlib.import_module("flexvpn.migrations.versions.0039_catalog_removal")
ACTIONS = [*_previous.ACTIONS, *_previous.NEW_ACTIONS]
NEW_ACTIONS = [
    "provider.endpoint_changed",
    "provider.primary_changed",
    "provider.archived",
    "provider.restored",
    "provider.deleted",
    "product.copied",
    "fulfillment.held",
    "fulfillment.approved",
    "fulfillment.released",
]

PHASE2C_DELETE = _catalog.PHASE2C_MAPPING_DELETE
# Nested: PL/pgSQL resolves every record field of a condition, whatever the table.
PHASE2C_PROVIDER_DELETE = (
    """IF TG_TABLE_NAME IN ('provider_connections', 'provider_groups') THEN
                RETURN OLD;
            END IF;
            """
    + PHASE2C_DELETE
)

HOLD_GUARD = """
CREATE FUNCTION guard_cutover_hold() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Cutover holds are retained';
    END IF;
    IF OLD.state <> 'held' OR NEW.order_id IS DISTINCT FROM OLD.order_id
       OR NEW.cutover_id IS DISTINCT FROM OLD.cutover_id
       OR NEW.connection_id IS DISTINCT FROM OLD.connection_id
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'A decided cutover hold is immutable';
    END IF;
    RETURN NEW;
END $$;
"""


def upgrade() -> None:
    op.add_column(
        "provider_connections",
        sa.Column("new_services", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    # The guard trigger stamps `updated_at` on every update; the backfill is not an edit, so it
    # runs without it (as 0015/0016 do) and every existing row keeps its history byte for byte.
    op.execute("ALTER TABLE provider_connections DISABLE TRIGGER protect_provider_connections")
    op.execute("UPDATE provider_connections SET new_services = enabled")
    op.execute("ALTER TABLE provider_connections ENABLE TRIGGER protect_provider_connections")
    op.add_column("provider_connections", sa.Column("archived_at", sa.DateTime(timezone=True)))
    op.create_check_constraint(
        "ck_connection_archived",
        "provider_connections",
        "archived_at IS NULL OR (NOT enabled AND NOT new_services)",
    )
    op.drop_index("uq_active_pasarguard_master", table_name="provider_connections")
    op.create_index(
        "uq_pasarguard_new_services",
        "provider_connections",
        ["provider_type"],
        unique=True,
        postgresql_where=sa.text("new_services AND provider_type = 'pasarguard'"),
    )
    op.create_index(
        "uq_provider_secret_slot",
        "provider_connections",
        ["secret_ref"],
        unique=True,
        postgresql_where=sa.text("enabled"),
    )
    op.create_table(
        "provider_connection_endpoints",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "connection_id",
            sa.Uuid(),
            sa.ForeignKey("provider_connections.id"),
            nullable=False,
        ),
        sa.Column("endpoint", sa.String(2048), nullable=False),
        sa.Column("actor_admin_id", sa.Uuid(), sa.ForeignKey("admins.id"), nullable=False),
        sa.Column("reason", sa.String(1000), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.UniqueConstraint("connection_id", "endpoint", name="uq_connection_endpoint"),
        sa.CheckConstraint("length(trim(reason)) > 0", name="ck_connection_endpoint_reason"),
    )
    op.create_table(
        "provider_cutovers",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "from_connection_id",
            sa.Uuid(),
            sa.ForeignKey("provider_connections.id"),
            nullable=False,
        ),
        sa.Column(
            "to_connection_id",
            sa.Uuid(),
            sa.ForeignKey("provider_connections.id"),
            nullable=False,
        ),
        sa.Column("actor_admin_id", sa.Uuid(), sa.ForeignKey("admins.id"), nullable=False),
        sa.Column("reason", sa.String(1000), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint("from_connection_id <> to_connection_id", name="ck_cutover_target"),
        sa.CheckConstraint("length(trim(reason)) > 0", name="ck_cutover_reason"),
    )
    op.create_table(
        "cutover_fulfillment_holds",
        sa.Column("order_id", sa.Uuid(), sa.ForeignKey("service_orders.id"), primary_key=True),
        sa.Column("cutover_id", sa.Uuid(), sa.ForeignKey("provider_cutovers.id")),
        sa.Column(
            "connection_id",
            sa.Uuid(),
            sa.ForeignKey("provider_connections.id"),
            nullable=False,
        ),
        sa.Column("state", sa.String(16), nullable=False, server_default="held"),
        sa.Column("subscription_id", sa.Uuid(), sa.ForeignKey("subscriptions.id"), unique=True),
        sa.Column("product_id", sa.Uuid(), sa.ForeignKey("products.id")),
        sa.Column("customer_confirmed", sa.Boolean()),
        sa.Column("decided_by_admin_id", sa.Uuid(), sa.ForeignKey("admins.id")),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.Column("reason", sa.String(1000)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint("state IN ('held','delivered','released')", name="ck_hold_state"),
        sa.CheckConstraint(
            "(state = 'held') = (decided_at IS NULL) AND "
            "(state = 'held') = (decided_by_admin_id IS NULL) AND "
            "(state = 'delivered') = (subscription_id IS NOT NULL AND product_id IS NOT NULL) AND "
            "(state = 'held' OR length(trim(coalesce(reason, ''))) > 0)",
            name="ck_hold_decision",
        ),
    )
    op.create_index("ix_cutover_hold_state", "cutover_fulfillment_holds", ["state", "created_at"])
    op.create_table(
        "product_copies",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("source_product_id", sa.Uuid(), sa.ForeignKey("products.id"), nullable=False),
        sa.Column(
            "source_version_id", sa.Uuid(), sa.ForeignKey("product_versions.id"), nullable=False
        ),
        sa.Column(
            "product_id",
            sa.Uuid(),
            sa.ForeignKey("products.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column(
            "version_id",
            sa.Uuid(),
            sa.ForeignKey("product_versions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "profile_id", sa.Uuid(), sa.ForeignKey("provisioning_profiles.id"), nullable=False
        ),
        sa.Column("actor_admin_id", sa.Uuid(), sa.ForeignKey("admins.id"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.UniqueConstraint("source_version_id", "profile_id", name="uq_product_copy_target"),
    )
    for table in ("provider_connection_endpoints", "provider_cutovers"):
        op.execute(
            f"CREATE TRIGGER retain_{table} BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION flexvpn_reject_audit_mutation()"
        )
    # A copy's provenance goes with a deleted, never-used copy; it is never edited.
    op.execute(
        "CREATE TRIGGER retain_product_copies BEFORE UPDATE ON product_copies "
        "FOR EACH ROW EXECUTE FUNCTION flexvpn_reject_audit_mutation()"
    )
    op.execute(HOLD_GUARD)
    op.execute(
        "CREATE TRIGGER guard_cutover_hold BEFORE UPDATE OR DELETE ON cutover_fulfillment_holds "
        "FOR EACH ROW EXECUTE FUNCTION guard_cutover_hold()"
    )
    _catalog._replace_function("protect_phase2c_record", PHASE2C_DELETE, PHASE2C_PROVIDER_DELETE)
    _part3._replace_check(
        "ck_admin_audit_action", "admin_audit_logs", _part3._in("action", ACTIONS + NEW_ACTIONS)
    )


def downgrade() -> None:
    actions = ", ".join(f"'{action}'" for action in NEW_ACTIONS)
    op.execute(
        f"""DO $$ BEGIN
        IF EXISTS(SELECT 1 FROM provider_connection_endpoints)
           OR EXISTS(SELECT 1 FROM provider_cutovers)
           OR EXISTS(SELECT 1 FROM cutover_fulfillment_holds)
           OR EXISTS(SELECT 1 FROM product_copies)
           OR EXISTS(SELECT 1 FROM provider_connections WHERE archived_at IS NOT NULL)
           OR (SELECT count(*) FROM provider_connections
               WHERE enabled AND provider_type = 'pasarguard') > 1
           OR EXISTS(SELECT 1 FROM admin_audit_logs WHERE action IN ({actions}))
        THEN RAISE EXCEPTION 'Provider connection history exists; use forward recovery';
        END IF; END $$"""
    )
    _part3._replace_check(
        "ck_admin_audit_action", "admin_audit_logs", _part3._in("action", ACTIONS)
    )
    _catalog._replace_function("protect_phase2c_record", PHASE2C_PROVIDER_DELETE, PHASE2C_DELETE)
    op.execute("DROP TRIGGER guard_cutover_hold ON cutover_fulfillment_holds")
    op.execute("DROP FUNCTION guard_cutover_hold()")
    op.execute("DROP TRIGGER retain_product_copies ON product_copies")
    for table in ("provider_cutovers", "provider_connection_endpoints"):
        op.execute(f"DROP TRIGGER retain_{table} ON {table}")
    op.drop_table("product_copies")
    op.drop_index("ix_cutover_hold_state", table_name="cutover_fulfillment_holds")
    op.drop_table("cutover_fulfillment_holds")
    op.drop_table("provider_cutovers")
    op.drop_table("provider_connection_endpoints")
    op.drop_index("uq_provider_secret_slot", table_name="provider_connections")
    op.drop_index("uq_pasarguard_new_services", table_name="provider_connections")
    op.create_index(
        "uq_active_pasarguard_master",
        "provider_connections",
        ["provider_type"],
        unique=True,
        postgresql_where=sa.text("enabled AND provider_type = 'pasarguard'"),
    )
    op.drop_constraint("ck_connection_archived", "provider_connections", type_="check")
    op.drop_column("provider_connections", "archived_at")
    op.drop_column("provider_connections", "new_services")
