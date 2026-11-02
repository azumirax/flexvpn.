"""Correct or replace a receiving card and copy or move SMS mappings (G1, G2, spec §6.3).

Additive, history preserving:
- `payment_route_changes`: append-only history of card-detail corrections, card replacements
  and SMS mapping copies/moves, each with the admin and the reason.
- `bank_destinations.replaced_at`: set once, together with a recorded `destination_replaced`
  row; a replaced card stays inactive and not payable for good, and its row, attempts and
  history are untouched.
- One live card per number: the unique constraint `uq_destination_transfer` becomes the unique
  index `uq_destination_transfer_live` over cards that are not replaced, so a mistaken
  replacement can be undone with the earlier number while the replaced rows keep their history.
- `protect_payment_history` (bank_destinations branch only): `details_file_id` may change only
  with a `details_corrected` row naming the old and the new file (the number and fingerprint stay
  as they were and the previous details stay readable); `replaced_at` only as above. Every other
  rule of 0028 is unchanged.
- audit actions `destination.corrected` and `destination.replaced`.
0035 code keeps working: it never sets the new column or changes `details_file_id`.
Downgrade refuses once any route change exists (forward recovery keeps that history).
"""

import importlib

import sqlalchemy as sa
from alembic import op

revision = "0036_payment_route_changes"
down_revision = "0035_asset_restore"
branch_labels = None
depends_on = None

_part3 = importlib.import_module("flexvpn.migrations.versions.0027_p5_part3")
_assets = importlib.import_module("flexvpn.migrations.versions.0035_asset_restore")
_ownership = importlib.import_module("flexvpn.migrations.versions.0028_payment_ownership")
ACTIONS = [*_assets.ACTIONS, *_assets.NEW_ACTIONS]
NEW_ACTIONS = ["destination.corrected", "destination.replaced"]

DESTINATION_RULE = """    ELSIF TG_TABLE_NAME = 'bank_destinations' THEN
        IF (to_jsonb(NEW)-ARRAY['is_active','payment_eligible','priority','updated_at'])
            IS DISTINCT FROM
           (to_jsonb(OLD)-ARRAY['is_active','payment_eligible','priority','updated_at']) THEN
            RAISE EXCEPTION 'Receiving address identity is immutable';
        END IF;"""
ROUTE_RULE = """    ELSIF TG_TABLE_NAME = 'bank_destinations' THEN
        IF (to_jsonb(NEW)-ARRAY['is_active','payment_eligible','priority','updated_at',
                                'details_file_id','replaced_at'])
            IS DISTINCT FROM
           (to_jsonb(OLD)-ARRAY['is_active','payment_eligible','priority','updated_at',
                                'details_file_id','replaced_at']) THEN
            RAISE EXCEPTION 'Receiving address identity is immutable';
        END IF;
        IF NEW.details_file_id IS DISTINCT FROM OLD.details_file_id AND NOT EXISTS (
            SELECT 1 FROM payment_route_changes c
            WHERE c.kind = 'details_corrected' AND c.destination_id = NEW.id
              AND c.previous_details_file_id = OLD.details_file_id
              AND c.details_file_id = NEW.details_file_id) THEN
            RAISE EXCEPTION 'Transfer details change only with a recorded correction';
        END IF;
        IF OLD.replaced_at IS NOT NULL AND (NEW.replaced_at IS DISTINCT FROM OLD.replaced_at
            OR NEW.is_active OR NEW.payment_eligible) THEN
            RAISE EXCEPTION 'A replaced receiving address stays retired';
        END IF;
        IF OLD.replaced_at IS NULL AND NEW.replaced_at IS NOT NULL AND (
            NEW.is_active OR NEW.payment_eligible OR NOT EXISTS (
                SELECT 1 FROM payment_route_changes c
                WHERE c.kind = 'destination_replaced' AND c.destination_id = NEW.id)) THEN
            RAISE EXCEPTION 'A receiving address is retired only by a recorded replacement';
        END IF;"""
assert _ownership.PROTECT.count(DESTINATION_RULE) == 1
PROTECT = _ownership.PROTECT.replace(DESTINATION_RULE, ROUTE_RULE)

COHERENT = """
CREATE FUNCTION coherent_payment_route_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.kind = 'destination_replaced' AND (
        NEW.replacement_destination_id = NEW.destination_id
        OR (SELECT replaced_at FROM bank_destinations WHERE id = NEW.destination_id) IS NULL
        OR (SELECT replaced_at FROM bank_destinations
            WHERE id = NEW.replacement_destination_id) IS NOT NULL) THEN
        RAISE EXCEPTION 'A recorded replacement must retire the old card for a live new card';
    END IF;
    RETURN NULL;
END $$;
"""


def upgrade() -> None:
    op.create_table(
        "payment_route_changes",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("destination_id", sa.Uuid(), sa.ForeignKey("bank_destinations.id")),
        sa.Column("previous_details_file_id", sa.Uuid(), sa.ForeignKey("stored_files.id")),
        sa.Column("details_file_id", sa.Uuid(), sa.ForeignKey("stored_files.id")),
        sa.Column("replacement_destination_id", sa.Uuid(), sa.ForeignKey("bank_destinations.id")),
        sa.Column("source_mapping_id", sa.Uuid(), sa.ForeignKey("sms_destination_mappings.id")),
        sa.Column("mapping_id", sa.Uuid(), sa.ForeignKey("sms_destination_mappings.id")),
        sa.Column("actor_admin_id", sa.Uuid(), sa.ForeignKey("admins.id"), nullable=False),
        sa.Column("reason", sa.String(1000), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "kind IN ('details_corrected','destination_replaced','mapping_copied','mapping_moved')",
            name="ck_route_change_kind",
        ),
        sa.CheckConstraint(
            "(kind = 'details_corrected') = (previous_details_file_id IS NOT NULL "
            "AND details_file_id IS NOT NULL) AND "
            "(kind = 'destination_replaced') = (replacement_destination_id IS NOT NULL) AND "
            "(kind IN ('mapping_copied','mapping_moved')) = "
            "(source_mapping_id IS NOT NULL AND mapping_id IS NOT NULL) AND "
            "(kind IN ('mapping_copied','mapping_moved')) = (destination_id IS NULL)",
            name="ck_route_change_shape",
        ),
        sa.CheckConstraint("length(trim(reason)) > 0", name="ck_route_change_reason"),
    )
    op.create_index(
        "uq_route_change_replaced",
        "payment_route_changes",
        ["destination_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'destination_replaced'"),
    )
    op.create_index(
        "uq_route_change_replacement",
        "payment_route_changes",
        ["replacement_destination_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'destination_replaced'"),
    )
    op.create_index(
        "ix_route_change_destination", "payment_route_changes", ["destination_id", "created_at"]
    )
    op.execute(
        "CREATE TRIGGER retain_payment_route_changes BEFORE UPDATE OR DELETE ON "
        "payment_route_changes FOR EACH ROW EXECUTE FUNCTION flexvpn_reject_audit_mutation()"
    )
    op.execute(COHERENT)
    op.execute(
        "CREATE CONSTRAINT TRIGGER coherent_payment_route_change AFTER INSERT ON "
        "payment_route_changes DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
        "EXECUTE FUNCTION coherent_payment_route_change()"
    )
    op.add_column("bank_destinations", sa.Column("replaced_at", sa.DateTime(timezone=True)))
    op.drop_constraint("uq_destination_transfer", "bank_destinations", type_="unique")
    op.create_index(
        "uq_destination_transfer_live",
        "bank_destinations",
        ["transfer_fingerprint"],
        unique=True,
        postgresql_where=sa.text("replaced_at IS NULL"),
    )
    op.execute(PROTECT)
    _part3._replace_check(
        "ck_admin_audit_action", "admin_audit_logs", _part3._in("action", ACTIONS + NEW_ACTIONS)
    )


def downgrade() -> None:
    op.execute(
        """DO $$ BEGIN
        IF EXISTS(SELECT 1 FROM payment_route_changes)
           OR EXISTS(SELECT 1 FROM bank_destinations WHERE replaced_at IS NOT NULL)
           OR EXISTS(SELECT 1 FROM admin_audit_logs
                     WHERE action IN ('destination.corrected', 'destination.replaced'))
        THEN RAISE EXCEPTION 'Payment route history exists; use forward recovery';
        END IF; END $$"""
    )
    _part3._replace_check(
        "ck_admin_audit_action", "admin_audit_logs", _part3._in("action", ACTIONS)
    )
    op.execute(_ownership.PROTECT)
    op.drop_index("uq_destination_transfer_live", table_name="bank_destinations")
    op.create_unique_constraint(
        "uq_destination_transfer", "bank_destinations", ["transfer_fingerprint"]
    )
    op.drop_column("bank_destinations", "replaced_at")
    op.execute("DROP TRIGGER coherent_payment_route_change ON payment_route_changes")
    op.execute("DROP FUNCTION coherent_payment_route_change()")
    op.execute("DROP TRIGGER retain_payment_route_changes ON payment_route_changes")
    op.drop_table("payment_route_changes")
