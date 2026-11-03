"""Delete or archive receiving cards, SMS phones, bank parsers and SMS mappings (Issue #78,
spec §6.4, R1–R5).

Additive, history preserving:
- `archived_at` on `bank_destinations`, `sms_devices`, `bank_parsers` and
  `sms_destination_mappings`: an archived row is hidden from lists and pickers, keeps its history
  and is reachable through the archive filter. Rows without protected history are deleted
  instead, by explicit checks in `payment_config` and `sms_config`; foreign keys are the final
  guard.
- `protect_payment_history` (bank_destinations only): `archived_at` may change; an archived card
  stays inactive and not payable; DELETE is allowed only for an inactive, not payable, never
  replaced card (its foreign keys then refuse a card with any payment history). Every other
  rule of 0036 is unchanged.
- audit actions `destination.*`, `sms.*` and `parser.*` for archived, restored and deleted.
0037 code keeps working: it never sets the new columns or deletes these rows.
Downgrade refuses once any row is archived or a new action is recorded (forward recovery).
"""

import importlib

import sqlalchemy as sa
from alembic import op

revision = "0038_payment_sms_removal"
down_revision = "0037_chat_retention_settings"
branch_labels = None
depends_on = None

_part3 = importlib.import_module("flexvpn.migrations.versions.0027_p5_part3")
_routes = importlib.import_module("flexvpn.migrations.versions.0036_payment_route_changes")
ACTIONS = [*_routes.ACTIONS, *_routes.NEW_ACTIONS]
NEW_ACTIONS = [
    "destination.archived",
    "destination.restored",
    "destination.deleted",
    "sms.archived",
    "sms.restored",
    "sms.deleted",
    "parser.archived",
    "parser.restored",
    "parser.deleted",
]
TABLES = ("bank_destinations", "sms_devices", "bank_parsers", "sms_destination_mappings")

DELETE_RULE = (
    "    IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'Payment history cannot be deleted'; END IF;"
)
DELETE_CARD = """    IF TG_OP = 'DELETE' THEN
        -- Issue #78: only a card without payment history is deleted; its foreign keys refuse
        -- any other. The row must already be inactive, not payable and never replaced. (Nested:
        -- PL/pgSQL resolves every record field of a condition, whatever the table.)
        IF TG_TABLE_NAME = 'bank_destinations' THEN
            IF NOT OLD.is_active AND NOT OLD.payment_eligible AND OLD.replaced_at IS NULL THEN
                RETURN OLD;
            END IF;
        END IF;
        RAISE EXCEPTION 'Payment history cannot be deleted';
    END IF;"""
MUTABLE = """'details_file_id','replaced_at'])"""
MUTABLE_ARCHIVE = """'details_file_id','replaced_at','archived_at'])"""
RETIRED = (
    "        IF OLD.replaced_at IS NOT NULL AND (NEW.replaced_at IS DISTINCT FROM OLD.replaced_at"
)
ARCHIVED = (
    """        IF NEW.archived_at IS NOT NULL AND (NEW.is_active OR NEW.payment_eligible) THEN
            RAISE EXCEPTION 'An archived receiving address stays inactive';
        END IF;
"""
    + RETIRED
)

assert _routes.PROTECT.count(DELETE_RULE) == 1
assert _routes.PROTECT.count(MUTABLE) == 2
assert _routes.PROTECT.count(RETIRED) == 1
PROTECT = (
    _routes.PROTECT.replace(DELETE_RULE, DELETE_CARD)
    .replace(MUTABLE, MUTABLE_ARCHIVE)
    .replace(RETIRED, ARCHIVED)
)


def upgrade() -> None:
    for table in TABLES:
        op.add_column(table, sa.Column("archived_at", sa.DateTime(timezone=True)))
    op.execute(PROTECT)
    _part3._replace_check(
        "ck_admin_audit_action", "admin_audit_logs", _part3._in("action", ACTIONS + NEW_ACTIONS)
    )


def downgrade() -> None:
    archived = " OR ".join(
        f"EXISTS(SELECT 1 FROM {table} WHERE archived_at IS NOT NULL)" for table in TABLES
    )
    actions = ", ".join(f"'{action}'" for action in NEW_ACTIONS)
    op.execute(
        f"""DO $$ BEGIN
        IF {archived}
           OR EXISTS(SELECT 1 FROM admin_audit_logs WHERE action IN ({actions}))
        THEN RAISE EXCEPTION 'Removal history exists; use forward recovery';
        END IF; END $$"""
    )
    _part3._replace_check(
        "ck_admin_audit_action", "admin_audit_logs", _part3._in("action", ACTIONS)
    )
    op.execute(_routes.PROTECT)
    for table in TABLES:
        op.drop_column(table, "archived_at")
