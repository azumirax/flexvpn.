"""Pre-sale review: a refunded service's pending work ends, and an automatic removal can be
withdrawn when the panel shows the service in use again.

- `protect_phase2c_record`: a `disable`, `enable` or `rotate_link` operation that never started
  may fail (`pending` -> `failed`, started and completed at once) while its service is
  restricted, so a refund that left the service unusable ends that work instead of retrying it
  forever (`refunds._finalize`).
- `flexvpn_retain_revocation`: an automatic removal (`automatic`) that is still `pending` may be
  withdrawn (deleted) when the provider read before the removal shows the service available
  again (`service_lifecycle.revoke_provider`); every other tombstone stays retained.
- `guard_subscription_restriction`: its `ENDED_REMOVED` restriction may then be removed, only
  while no removal tombstone exists for the service.
- `service_end_cycles.generation`: the same cycle ended again after such a renewal on the panel
  (its messages and removal are new, not duplicates of the first end); `checked_at`: rounds
  take the open cycles least recently checked first, a bounded batch at a time.
Downgrade restores the earlier functions and drops both columns.
"""

import sqlalchemy as sa
from alembic import op

revision = "0050_service_end_safety"
down_revision = "0049_imported_services"
branch_labels = None
depends_on = None

OPERATION_BEFORE = "(OLD.status = 'pending' AND NEW.status = 'running') OR"
OPERATION_AFTER = (
    OPERATION_BEFORE
    + "\n                    (OLD.status = 'pending' AND NEW.status = 'failed' AND"
    + " OLD.started_at IS NULL AND\n                     OLD.operation_type IN"
    + " ('disable','enable','rotate_link') AND EXISTS (SELECT 1 FROM"
    + " subscription_restrictions\n                     WHERE"
    + " subscription_id=NEW.subscription_id)) OR"
)
TOMBSTONE_BEFORE = "IF TG_OP = 'DELETE' THEN\n"
TOMBSTONE_AFTER = (
    TOMBSTONE_BEFORE
    + "        IF OLD.automatic AND OLD.status = 'pending' THEN\n"
    + "            RETURN OLD;\n"
    + "        END IF;\n"
)
PERMANENT_BEFORE = "IF OLD.reason IN ('REFUNDED','VOLUNTARY_DELETE','ENDED_REMOVED') THEN"
PERMANENT_AFTER = (
    "IF OLD.reason IN ('REFUNDED','VOLUNTARY_DELETE') OR (OLD.reason='ENDED_REMOVED' AND"
    " (TG_OP!='DELETE' OR EXISTS(SELECT 1 FROM service_revocations v"
    " WHERE v.subscription_id=OLD.subscription_id))) THEN"
)


def _replace_function(name: str, before: str, after: str) -> None:
    definition = op.get_bind().scalar(
        sa.text("SELECT pg_get_functiondef(CAST(:name AS regprocedure))"), {"name": name + "()"}
    )
    if not isinstance(definition, str) or definition.count(before) != 1:
        raise RuntimeError("Unexpected previous migration function definition")
    op.execute(definition.replace(before, after))


def upgrade() -> None:
    op.add_column(
        "service_end_cycles",
        sa.Column("generation", sa.SmallInteger(), server_default="0", nullable=False),
    )
    op.create_check_constraint("ck_service_end_generation", "service_end_cycles", "generation >= 0")
    op.add_column(
        "service_end_cycles", sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_index(
        "ix_service_end_checked",
        "service_end_cycles",
        ["checked_at"],
        postgresql_where=sa.text("cancelled_at IS NULL AND removal_requested_at IS NULL"),
    )
    _replace_function("protect_phase2c_record", OPERATION_BEFORE, OPERATION_AFTER)
    _replace_function("flexvpn_retain_revocation", TOMBSTONE_BEFORE, TOMBSTONE_AFTER)
    _replace_function("guard_subscription_restriction", PERMANENT_BEFORE, PERMANENT_AFTER)


def downgrade() -> None:
    _replace_function("guard_subscription_restriction", PERMANENT_AFTER, PERMANENT_BEFORE)
    _replace_function("flexvpn_retain_revocation", TOMBSTONE_AFTER, TOMBSTONE_BEFORE)
    _replace_function("protect_phase2c_record", OPERATION_AFTER, OPERATION_BEFORE)
    op.drop_index("ix_service_end_checked", table_name="service_end_cycles")
    op.drop_column("service_end_cycles", "checked_at")
    op.drop_constraint("ck_service_end_generation", "service_end_cycles", type_="check")
    op.drop_column("service_end_cycles", "generation")
