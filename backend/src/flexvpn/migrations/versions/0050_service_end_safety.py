"""Pre-sale review (owner decisions 2026-12-02).

- `service_end_cycles.checked_at`: rounds take the open cycles least recently checked first, a
  bounded batch at a time.
- The refund feature is removed. The upgrade stops with a clear message while refund work is
  still open (a case under review or awaiting bank payout, a service held for a refund, or an
  unfinished panel reconcile), so no case is silently lost; finish or decide those first on the
  earlier version. Refund history (cases, ledger entries, audit) stays untouched; only the four
  `refunds.*` permissions are withdrawn from roles.
- Referral commission counts wallet money from a real bank top-up: the
  `guard_funding_cash_provenance` trigger (with `promotions.eligible_cash`) counts verified
  `TOPUP` payments, not only `CASH_WALLET` credits. Earlier commissions are not recomputed.
- Customer assignment between admins is removed: the `customer_assignments` table is dropped,
  and OWN grants that only meant "assigned customers" are withdrawn (fail closed). An OWN
  grant stays only on `subscriptions.manual_free` (the admin's own account). Earlier
  `customer.assigned` audit rows stay.
- A discount share is reserved when the order's payable amount is issued and is kept until the
  order is paid, cancelled or closed: the `guard_discount_redemption` trigger no longer rejects
  a paid order's redemption because the code was disabled, its window ended or the customer
  made another purchase meanwhile. Usage limits stay checked there, since reserved shares
  already count toward them.
- `sms_dismissals`: an admin may remove SMS without any financial or review link from the
  Admin lists (append-only; the SMS row itself stays, so duplicates are still recognised).
Downgrade restores the empty table and the permission keys, not the withdrawn grants.
"""

import sqlalchemy as sa
from alembic import op

revision = "0050_service_end_safety"
down_revision = "0049_imported_services"
branch_labels = None
depends_on = None

REFUND_PERMISSIONS = ("refunds.read", "refunds.review", "refunds.payout", "refunds.policy.manage")
REFUND_KEYS = ",".join(f"'{key}'" for key in REFUND_PERMISSIONS)
PROVENANCE_BEFORE = "purpose='CASH_WALLET';"
PROVENANCE_AFTER = "purpose IN ('CASH_WALLET','TOPUP');"
# Eligibility of a reserved discount was decided at reservation (`promotions.reserve_discount`).
REDEMPTION_CHANGES = (  # each side is unique, so the downgrade can reverse it
    ("IF NOT enabled OR ord.status!='paid'", "IF ord.status!='paid'"),
    (
        "ord.discount_snapshot_id!=snap.id OR (s->>'starts_at')::timestamptz>clock_timestamp() OR\n"
        "    (s->>'ends_at')::timestamptz<=clock_timestamp() OR\n",
        "ord.discount_snapshot_id!=snap.id OR\n",
    ),
    (
        "    ((s->>'new_user_only')::boolean AND EXISTS(SELECT 1 FROM service_orders o WHERE\n"
        "      o.purchaser_user_id=NEW.user_id AND o.status='paid'"
        " AND o.service_amount_rial>0 AND\n"
        "o.id!=ord.id)) OR\n    ((s->>'max_total_uses')",
        "    ((s->>'max_total_uses')",
    ),
)
OPEN_REFUND_WORK = """DO $$ BEGIN
    IF EXISTS(SELECT 1 FROM refund_cases WHERE state IN ('PENDING_REVIEW','BANK_PAYOUT_PENDING'))
       OR EXISTS(SELECT 1 FROM subscription_restrictions WHERE reason = 'REFUND_PENDING')
       OR EXISTS(SELECT 1 FROM outbox_events
                 WHERE event_type IN ('xui.refund_reconcile','refund.provider_reconcile')
                   AND status IN ('pending','processing'))
    THEN RAISE EXCEPTION 'Open refund work exists: decide or finish every refund case on the '
        'current version before upgrading (the refund feature is removed)';
    END IF;
END $$"""


def _replace_function(name: str, *changes: tuple[str, str]) -> None:
    definition = op.get_bind().scalar(
        sa.text("SELECT pg_get_functiondef(CAST(:name AS regprocedure))"), {"name": name + "()"}
    )
    for before, after in changes:
        if not isinstance(definition, str) or definition.count(before) != 1:
            raise RuntimeError("Unexpected previous migration function definition")
        definition = definition.replace(before, after)
    op.execute(definition)


def upgrade() -> None:
    op.execute(OPEN_REFUND_WORK)
    _replace_function("guard_funding_cash_provenance", (PROVENANCE_BEFORE, PROVENANCE_AFTER))
    _replace_function("guard_discount_redemption", *REDEMPTION_CHANGES)
    op.add_column(
        "service_end_cycles", sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_index(
        "ix_service_end_checked",
        "service_end_cycles",
        ["checked_at"],
        postgresql_where=sa.text("cancelled_at IS NULL AND removal_requested_at IS NULL"),
    )
    op.execute(f"DELETE FROM role_permissions WHERE permission_key IN ({REFUND_KEYS})")
    op.execute(f"DELETE FROM permissions WHERE key IN ({REFUND_KEYS})")
    op.execute(
        "DELETE FROM role_permissions WHERE scope = 'own'"
        " AND permission_key != 'subscriptions.manual_free'"
    )
    op.drop_index("ix_customer_assignment_admin", table_name="customer_assignments")
    op.drop_table("customer_assignments")
    op.create_table(
        "sms_dismissals",
        sa.Column("event_id", sa.Uuid(), sa.ForeignKey("sms_events.id"), primary_key=True),
        sa.Column("actor_admin_id", sa.Uuid(), sa.ForeignKey("admins.id"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
    )
    op.execute(
        "CREATE TRIGGER immutable_sms_dismissals BEFORE UPDATE OR DELETE ON sms_dismissals"
        " FOR EACH ROW EXECUTE FUNCTION flexvpn_reject_audit_mutation()"
    )


def downgrade() -> None:
    op.drop_table("sms_dismissals")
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
    op.execute(
        "INSERT INTO permissions(key) VALUES "
        + ",".join(f"({key})" for key in REFUND_KEYS.split(","))
        + " ON CONFLICT DO NOTHING"
    )
    op.drop_index("ix_service_end_checked", table_name="service_end_cycles")
    op.drop_column("service_end_cycles", "checked_at")
    _replace_function("guard_funding_cash_provenance", (PROVENANCE_AFTER, PROVENANCE_BEFORE))
    _replace_function(
        "guard_discount_redemption", *((after, before) for before, after in REDEMPTION_CHANGES)
    )
