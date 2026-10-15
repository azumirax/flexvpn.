"""P5 Part 1: fast provider execution and state-aware polling.

Additive only and safe for the previous code: an AFTER INSERT trigger sends an advisory
`pg_notify` (delivered at commit, payload-free) so the ops service and the bot's delivery
loop wake immediately; the durable outbox remains the only queue. Poll rows gain
scheduling/manual-refresh state and a due-time index. Nothing here switches the provider
executor: that is decided by the deployed services, never by the schema.
"""

import sqlalchemy as sa
from alembic import op

revision = "0026_p5_ops_engine"
down_revision = "0025_p2_presentation"
branch_labels = None
depends_on = None

PROVIDER_EVENTS = (
    "provider.execute",
    "test_grant.fulfillment_requested",
    "order.fulfillment_requested",
    "subscription.voluntary_delete",
)


def upgrade() -> None:
    op.add_column("provider_polls", sa.Column("refresh_requested_at", sa.DateTime(timezone=True)))
    op.add_column(
        "provider_polls",
        sa.Column("failure_count", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column("provider_polls", sa.Column("last_error_code", sa.String(64)))
    op.add_column("provider_polls", sa.Column("last_error_at", sa.DateTime(timezone=True)))
    op.create_check_constraint("ck_provider_poll_failures", "provider_polls", "failure_count >= 0")
    op.create_index("ix_provider_polls_due", "provider_polls", ["next_poll_at"])
    events = ", ".join(f"'{name}'" for name in PROVIDER_EVENTS)
    op.execute(f"""
CREATE FUNCTION flexvpn_outbox_wakeup() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.event_type IN ({events}) THEN
        PERFORM pg_notify('flexvpn_ops', '');
    ELSE
        PERFORM pg_notify('flexvpn_delivery', '');
    END IF;
    RETURN NULL;
END $$""")
    op.execute(
        "CREATE TRIGGER outbox_wakeup AFTER INSERT ON outbox_events "
        "FOR EACH ROW EXECUTE FUNCTION flexvpn_outbox_wakeup()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER outbox_wakeup ON outbox_events")
    op.execute("DROP FUNCTION flexvpn_outbox_wakeup()")
    op.drop_index("ix_provider_polls_due", "provider_polls")
    op.drop_constraint("ck_provider_poll_failures", "provider_polls", type_="check")
    for column in ("last_error_at", "last_error_code", "failure_count", "refresh_requested_at"):
        op.drop_column("provider_polls", column)
