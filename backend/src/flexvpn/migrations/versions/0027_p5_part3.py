"""P5 Part 3: GiB traffic unit snapshots, per-install brand, chat retention and profile sync.

Additive and safe for the previous code:
- `traffic_unit_bytes` on product versions and orders defaults to 10^9 (decimal GB), so every
  existing version/order keeps exactly its historic COGS denominator. Only versions published
  by the new code carry 2^30. An order copies its version's unit in a BEFORE INSERT trigger,
  so an order created by an older image during an overlap still snapshots the right unit.
- `bot_messages` tracks only outgoing/incoming Telegram messages that may be removed later
  (no content). `bot_profile_syncs` records owner-initiated Telegram profile updates.
- New configuration kind `brand`, permission `branding.manage` (held by the owner via "*",
  never backfilled), and two audit actions.
Downgrade drops only what this revision added; brand rows block it (forward recovery).
"""

import importlib
from datetime import datetime

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0027_p5_part3"
down_revision = "0026_p5_ops_engine"
branch_labels = None
depends_on = None

_wallet = importlib.import_module("flexvpn.migrations.versions.0024_phase6_customer_wallet")
ACTIONS = [*_wallet.ACTIONS, *_wallet.NEW_ACTIONS]
NEW_ACTIONS = ["brand.changed", "bot_profile.synced"]
TARGETS = [*_wallet.TARGETS, *_wallet.NEW_TARGETS]
NEW_TARGETS = ["bot_profile"]
OLD_KINDS = _wallet.KINDS
KINDS = (
    "kind IN ('channels','guides','support','notifications','maintenance','content',"
    "'wallet','checkout','brand')"
)
PERMISSIONS = ("branding.manage",)
DECIMAL_GB, GIB = 1_000_000_000, 1_073_741_824
UNIT = f"traffic_unit_bytes IN ({DECIMAL_GB}, {GIB})"

ORDER_UNIT = """
CREATE FUNCTION snapshot_order_traffic_unit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    -- Fires before protect_service_orders (trigger names sort): the cost basis of the
    -- frozen quote is always the selected version's unit, whichever image inserted it.
    NEW.traffic_unit_bytes := COALESCE(
        (SELECT v.traffic_unit_bytes FROM product_versions v WHERE v.id=NEW.product_version_id),
        NEW.traffic_unit_bytes);
    RETURN NEW;
END $$;
CREATE TRIGGER order_traffic_unit_snapshot BEFORE INSERT ON service_orders
FOR EACH ROW EXECUTE FUNCTION snapshot_order_traffic_unit();
"""


def _in(column: str, values: list[str]) -> str:
    return f"{column} IN (" + ", ".join(f"'{value}'" for value in values) + ")"


def _replace_check(name: str, table: str, definition: str) -> None:
    op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(name, table, definition)


def _now(name: str, *, nullable: bool = False) -> sa.Column[datetime]:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        nullable=nullable,
        server_default=None if nullable else sa.text("clock_timestamp()"),
    )


def upgrade() -> None:
    for table, name in (
        ("product_versions", "ck_version_traffic_unit"),
        ("service_orders", "ck_order_traffic_unit"),
    ):
        op.add_column(
            table,
            sa.Column(
                "traffic_unit_bytes",
                sa.BigInteger(),
                nullable=False,
                server_default=str(DECIMAL_GB),
            ),
        )
        op.create_check_constraint(name, table, UNIT)
    op.execute(ORDER_UNIT)

    _replace_check("ck_customer_config_kind", "customer_configurations", KINDS)
    _replace_check(
        "ck_admin_audit_action", "admin_audit_logs", _in("action", ACTIONS + NEW_ACTIONS)
    )
    _replace_check(
        "ck_admin_audit_target", "admin_audit_logs", _in("target_type", TARGETS + NEW_TARGETS)
    )
    for key in PERMISSIONS:
        op.execute(
            sa.text(
                "INSERT INTO permissions (key) VALUES (:key) ON CONFLICT DO NOTHING"
            ).bindparams(key=key)
        )

    op.create_table(
        "bot_messages",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("bot_id", sa.BigInteger(), nullable=False),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=False),
        sa.Column("category", sa.String(48), nullable=False),
        sa.Column("outgoing", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("delete_after", sa.DateTime(timezone=True)),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        _now("next_attempt_at"),
        sa.Column("claim_until", sa.DateTime(timezone=True)),
        sa.Column("error_code", sa.String(64)),
        sa.Column(
            "notification_delivery_id",
            sa.Uuid(),
            sa.ForeignKey("notification_deliveries.id"),
            unique=True,
        ),
        _now("created_at"),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("bot_id", "chat_id", "message_id", name="uq_bot_message"),
        sa.CheckConstraint(
            "status IN ('pending','deleting','deleted','disarmed','expired','failed')",
            name="ck_bot_message_status",
        ),
        sa.CheckConstraint(
            "(status = 'deleting') = (claim_until IS NOT NULL)", name="ck_bot_message_claim"
        ),
        sa.CheckConstraint(
            "(status IN ('deleted','disarmed','expired','failed')) = (completed_at IS NOT NULL)",
            name="ck_bot_message_completed",
        ),
        sa.CheckConstraint(
            "bot_id > 0 AND message_id > 0 AND attempt_count >= 0", name="ck_bot_message_ids"
        ),
        sa.CheckConstraint("category ~ '^[a-z][a-z0-9_.]{0,47}$'", name="ck_bot_message_category"),
        sa.CheckConstraint(
            "error_code IS NULL OR error_code ~ '^[a-z][a-z0-9_.-]{0,63}$'",
            name="ck_bot_message_error",
        ),
    )
    op.create_index(
        "ix_bot_messages_due",
        "bot_messages",
        ["bot_id", "delete_after"],
        postgresql_where=sa.text("status IN ('pending','deleting') AND delete_after IS NOT NULL"),
    )
    op.create_index(
        "ix_bot_messages_chat_open",
        "bot_messages",
        ["bot_id", "chat_id"],
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_index("ix_bot_messages_completed", "bot_messages", ["completed_at"])

    op.create_table(
        "bot_profile_syncs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("actor_admin_id", sa.Uuid(), sa.ForeignKey("admins.id"), nullable=False),
        sa.Column(
            "brand_configuration_id",
            sa.Uuid(),
            sa.ForeignKey("customer_configurations.id"),
            nullable=False,
        ),
        sa.Column("bot_id", sa.BigInteger(), nullable=False),
        sa.Column("requested", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("result", postgresql.JSONB(), nullable=False),
        _now("created_at"),
        sa.CheckConstraint(
            "status IN ('succeeded','partial','failed')", name="ck_bot_profile_sync_status"
        ),
        sa.CheckConstraint("bot_id > 0", name="ck_bot_profile_sync_bot"),
    )
    op.create_index("ix_bot_profile_sync_time", "bot_profile_syncs", ["created_at"])
    op.execute("""
CREATE FUNCTION protect_bot_profile_sync() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Telegram profile sync history is append-only';
END $$;
CREATE TRIGGER protect_bot_profile_syncs BEFORE UPDATE OR DELETE ON bot_profile_syncs
FOR EACH ROW EXECUTE FUNCTION protect_bot_profile_sync();
""")


def downgrade() -> None:
    op.execute(
        """DO $$ BEGIN
        IF EXISTS(SELECT 1 FROM customer_configurations WHERE kind = 'brand')
           OR EXISTS(SELECT 1 FROM bot_profile_syncs)
           OR EXISTS(SELECT 1 FROM admin_audit_logs
                     WHERE action IN ('brand.changed','bot_profile.synced'))
           OR EXISTS(SELECT 1 FROM role_permissions WHERE permission_key = 'branding.manage')
           OR EXISTS(SELECT 1 FROM product_versions WHERE traffic_unit_bytes != 1000000000)
        THEN RAISE EXCEPTION 'P5 Part 3 data exists; use forward recovery';
        END IF; END $$"""
    )
    op.execute("DROP TRIGGER protect_bot_profile_syncs ON bot_profile_syncs")
    op.execute("DROP FUNCTION protect_bot_profile_sync()")
    op.drop_table("bot_profile_syncs")
    op.drop_table("bot_messages")
    for key in PERMISSIONS:
        op.execute(sa.text("DELETE FROM permissions WHERE key = :key").bindparams(key=key))
    _replace_check("ck_admin_audit_target", "admin_audit_logs", _in("target_type", TARGETS))
    _replace_check("ck_admin_audit_action", "admin_audit_logs", _in("action", ACTIONS))
    _replace_check("ck_customer_config_kind", "customer_configurations", OLD_KINDS)
    op.execute("DROP TRIGGER order_traffic_unit_snapshot ON service_orders")
    op.execute("DROP FUNCTION snapshot_order_traffic_unit()")
    for table, name in (
        ("service_orders", "ck_order_traffic_unit"),
        ("product_versions", "ck_version_traffic_unit"),
    ):
        op.drop_constraint(name, table, type_="check")
        op.drop_column(table, "traffic_unit_bytes")
