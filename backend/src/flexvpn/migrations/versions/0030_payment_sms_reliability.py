"""Payment and SMS gateway reliability, Issues #40-#44 (owner decisions 2026-10-21).

Additive only:
- unmatched bank credits can be reconciled by an admin into one customer's CASH wallet
  (#41): append-only ``sms_credit_reconciliations`` and ``sms_credit_notes``. Every SMS stays
  financially single-use across both paths: ``sms_evidence_consumptions`` keeps ``event_id`` as
  its primary key and now names exactly one of ``payment_id`` (order/top-up/cash decision, as
  before) or ``reconciliation_id``; existing rows all name a payment. The existing settlement
  trigger skips rows without a payment; a new deferred trigger checks reconciliations
  (production CREDIT of the same amount and card, its own claim, a posted two-line journal
  debiting that card's bank asset and crediting that customer's cash wallet);
- phone connectivity (#44): ``sms_device_pings`` (Ping receive time, admin-recorded and observed
  fixed Ping interval, sanitized health checks), durable outage incidents and per-admin editable
  Telegram notices.

The only column added to an existing table is the nullable
``sms_evidence_consumptions.reconciliation_id``; ``payment_attempts`` and ``sms_devices`` are
unchanged. 0029 code keeps working on this schema: its claims always name a payment.

Downgrade refuses once any of this data exists (forward recovery keeps that history).
"""

import importlib

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0030_payment_sms_reliability"
down_revision = "0029_broadcast_stop"
branch_labels = None
depends_on = None

_part3 = importlib.import_module("flexvpn.migrations.versions.0027_p5_part3")
_stop = importlib.import_module("flexvpn.migrations.versions.0029_broadcast_stop")
ACTIONS = [*_stop.ACTIONS, *_stop.NEW_ACTIONS]
NEW_ACTIONS = ["sms_credit.reconciled", "sms_credit.noted"]
TARGETS = [*_part3.TARGETS, *_part3.NEW_TARGETS]
NEW_TARGETS = ["sms_credit"]

RECONCILIATION = r"""
CREATE FUNCTION check_sms_reconciliation() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE rec sms_credit_reconciliations; ev sms_events; p sms_processing; cash uuid;
BEGIN
    IF TG_TABLE_NAME = 'sms_credit_reconciliations' THEN
        SELECT * INTO rec FROM sms_credit_reconciliations WHERE id = NEW.id;
    ELSIF NEW.reconciliation_id IS NULL THEN
        RETURN NULL;
    ELSE
        SELECT * INTO rec FROM sms_credit_reconciliations WHERE id = NEW.reconciliation_id;
    END IF;
    SELECT * INTO ev FROM sms_events WHERE id = rec.event_id;
    SELECT * INTO p FROM sms_processing WHERE event_id = rec.event_id;
    SELECT account_id INTO cash FROM wallet_accounts
     WHERE user_id = rec.user_id AND source = 'cash';
    IF rec.id IS NULL OR ev.id IS NULL OR ev.is_test OR ev.event_type != 'sms:received'
       OR p.event_id IS NULL OR p.category != 'CREDIT'
       OR p.amount_rial IS DISTINCT FROM rec.amount_rial
       OR p.destination_id IS DISTINCT FROM rec.destination_id
       OR NOT EXISTS (SELECT 1 FROM sms_evidence_consumptions
                       WHERE event_id = rec.event_id AND reconciliation_id = rec.id)
       OR NOT EXISTS (SELECT 1 FROM journal_entries
                       WHERE id = rec.journal_entry_id AND status = 'posted')
       OR (SELECT count(*) FROM journal_lines WHERE entry_id = rec.journal_entry_id) != 2
       OR NOT EXISTS (SELECT 1 FROM journal_lines l JOIN ledger_accounts ac ON ac.id = l.account_id
                       WHERE l.entry_id = rec.journal_entry_id AND l.side = 'debit'
                         AND l.amount_rials = rec.amount_rial AND ac.classification = 'asset'
                         AND ac.code = 'bank.' || replace(rec.destination_id::text, '-', ''))
       OR cash IS NULL
       OR NOT EXISTS (SELECT 1 FROM journal_lines
                       WHERE entry_id = rec.journal_entry_id AND account_id = cash
                         AND side = 'credit' AND amount_rials = rec.amount_rial) THEN
        RAISE EXCEPTION 'Reconciled bank credit requires its own claim and a posted cash credit';
    END IF;
    RETURN NULL;
END $$;
"""


def upgrade() -> None:
    op.create_table(
        "sms_credit_reconciliations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("event_id", sa.Uuid(), sa.ForeignKey("sms_events.id"), nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "destination_id", sa.Uuid(), sa.ForeignKey("bank_destinations.id"), nullable=False
        ),
        sa.Column("amount_rial", sa.BigInteger(), nullable=False),
        sa.Column(
            "journal_entry_id", sa.Uuid(), sa.ForeignKey("journal_entries.id"), nullable=False
        ),
        sa.Column("actor_admin_id", sa.Uuid(), sa.ForeignKey("admins.id"), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("bank_reference", sa.String(200)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.clock_timestamp(),
            nullable=False,
        ),
        sa.UniqueConstraint("event_id", name="uq_sms_reconciliation_event"),
        sa.UniqueConstraint("journal_entry_id", name="uq_sms_reconciliation_entry"),
        sa.CheckConstraint("amount_rial > 0", name="ck_sms_reconciliation_amount"),
        sa.CheckConstraint(
            "length(trim(reason)) BETWEEN 10 AND 2000", name="ck_sms_reconciliation_reason"
        ),
    )
    op.create_table(
        "sms_credit_notes",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("event_id", sa.Uuid(), sa.ForeignKey("sms_events.id"), nullable=False),
        sa.Column("actor_admin_id", sa.Uuid(), sa.ForeignKey("admins.id"), nullable=False),
        sa.Column("reviewed", sa.Boolean(), nullable=False),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.clock_timestamp(),
            nullable=False,
        ),
        sa.CheckConstraint("length(trim(note)) BETWEEN 3 AND 2000", name="ck_sms_credit_note"),
    )
    op.create_index("ix_sms_credit_note_event", "sms_credit_notes", ["event_id", "created_at"])
    for table in ("sms_credit_reconciliations", "sms_credit_notes"):
        op.execute(
            f"CREATE TRIGGER immutable_{table} BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION flexvpn_reject_audit_mutation()"
        )
    op.alter_column("sms_evidence_consumptions", "payment_id", nullable=True)
    op.add_column(
        "sms_evidence_consumptions",
        sa.Column("reconciliation_id", sa.Uuid(), sa.ForeignKey("sms_credit_reconciliations.id")),
    )
    op.create_unique_constraint(
        "uq_sms_consumption_reconciliation", "sms_evidence_consumptions", ["reconciliation_id"]
    )
    # One SMS, one financial effect: exactly one of the two, never both, never neither.
    op.create_check_constraint(
        "ck_sms_consumption_single_effect",
        "sms_evidence_consumptions",
        "num_nonnulls(payment_id, reconciliation_id) = 1",
    )
    op.execute(RECONCILIATION)
    op.execute(
        "CREATE CONSTRAINT TRIGGER coherent_sms_reconciliation AFTER INSERT ON "
        "sms_credit_reconciliations DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
        "EXECUTE FUNCTION check_sms_reconciliation()"
    )
    op.execute(
        "CREATE CONSTRAINT TRIGGER coherent_sms_reconciliation_claim AFTER INSERT ON "
        "sms_evidence_consumptions DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
        "EXECUTE FUNCTION check_sms_reconciliation()"
    )
    op.create_index(
        "ix_sms_processing_credit_outcome",
        "sms_processing",
        ["outcome", "created_at"],
        postgresql_where=sa.text("category = 'CREDIT'"),
    )

    op.create_table(
        "sms_device_pings",
        sa.Column("device_id", sa.Uuid(), sa.ForeignKey("sms_devices.id"), primary_key=True),
        sa.Column("last_received_at", sa.DateTime(timezone=True)),
        sa.Column("interval_seconds", sa.Integer()),
        sa.Column("observed_interval_seconds", sa.Integer()),
        sa.Column("health_checks", postgresql.JSONB()),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.clock_timestamp(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(interval_seconds IS NULL OR interval_seconds BETWEEN 5 AND 3600) AND "
            "(observed_interval_seconds IS NULL OR observed_interval_seconds > 0)",
            name="ck_sms_device_ping_interval",
        ),
    )
    op.create_table(
        "sms_connectivity_incidents",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("device_id", sa.Uuid(), sa.ForeignKey("sms_devices.id"), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True)),
        sa.Column("closed_reason", sa.String(16)),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("revision", sa.Integer(), server_default="1", nullable=False),
        sa.Column("outage_count", sa.Integer(), server_default="1", nullable=False),
        sa.Column("last_contact_before_at", sa.DateTime(timezone=True)),
        sa.Column("last_offline_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_resumed_at", sa.DateTime(timezone=True)),
        sa.Column("healthy_since", sa.DateTime(timezone=True)),
        sa.Column("last_contact_at", sa.DateTime(timezone=True)),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.clock_timestamp(),
            nullable=False,
        ),
        sa.CheckConstraint("state IN ('OFFLINE','RESUMED')", name="ck_sms_incident_state"),
        sa.CheckConstraint("revision > 0 AND outage_count > 0", name="ck_sms_incident_counters"),
        sa.CheckConstraint(
            "(closed_at IS NULL) = (closed_reason IS NULL) AND "
            "(closed_reason IS NULL OR closed_reason IN ('STABLE','DISABLED'))",
            name="ck_sms_incident_closed",
        ),
    )
    op.create_index(
        "uq_sms_incident_open",
        "sms_connectivity_incidents",
        ["device_id"],
        unique=True,
        postgresql_where=sa.text("closed_at IS NULL"),
    )
    op.create_table(
        "sms_incident_notices",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "incident_id",
            sa.Uuid(),
            sa.ForeignKey("sms_connectivity_incidents.id"),
            nullable=False,
        ),
        sa.Column("recipient_user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("status", sa.String(16), server_default="pending", nullable=False),
        sa.Column("telegram_message_id", sa.BigInteger()),
        sa.Column("rendered_revision", sa.Integer(), server_default="0", nullable=False),
        sa.Column("claim_token", sa.Uuid()),
        sa.Column("claim_until", sa.DateTime(timezone=True)),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("replacements", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "next_attempt_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.clock_timestamp(),
            nullable=False,
        ),
        sa.Column("error_code", sa.String(64)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.clock_timestamp(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.clock_timestamp(),
            nullable=False,
        ),
        sa.UniqueConstraint("incident_id", "recipient_user_id", name="uq_sms_incident_notice"),
        sa.CheckConstraint(
            "status IN ('pending','sending','sent','editing','uncertain','failed','revoked')",
            name="ck_sms_notice_status",
        ),
        sa.CheckConstraint(
            "(status IN ('sending','editing')) = (claim_until IS NOT NULL AND "
            "claim_token IS NOT NULL)",
            name="ck_sms_notice_claim",
        ),
        sa.CheckConstraint(
            "status NOT IN ('sent','editing') OR telegram_message_id IS NOT NULL",
            name="ck_sms_notice_message",
        ),
        sa.CheckConstraint(
            "attempt_count >= 0 AND replacements BETWEEN 0 AND 1 AND rendered_revision >= 0",
            name="ck_sms_notice_counters",
        ),
        sa.CheckConstraint(
            "error_code IS NULL OR error_code ~ '^[a-z][a-z0-9_.-]{0,63}$'",
            name="ck_sms_notice_error",
        ),
    )
    op.create_index("ix_sms_notice_due", "sms_incident_notices", ["status", "next_attempt_at"])

    _part3._replace_check(
        "ck_admin_audit_action", "admin_audit_logs", _part3._in("action", ACTIONS + NEW_ACTIONS)
    )
    _part3._replace_check(
        "ck_admin_audit_target",
        "admin_audit_logs",
        _part3._in("target_type", TARGETS + NEW_TARGETS),
    )


def downgrade() -> None:
    op.execute(
        """DO $$ BEGIN
        IF EXISTS(SELECT 1 FROM sms_credit_reconciliations)
           OR EXISTS(SELECT 1 FROM sms_credit_notes)
           OR EXISTS(SELECT 1 FROM sms_evidence_consumptions WHERE payment_id IS NULL)
           OR EXISTS(SELECT 1 FROM sms_connectivity_incidents)
           OR EXISTS(SELECT 1 FROM admin_audit_logs
                     WHERE action IN ('sms_credit.reconciled','sms_credit.noted'))
        THEN RAISE EXCEPTION 'Reconciliation or connectivity history exists; use forward recovery';
        END IF; END $$"""
    )
    _part3._replace_check(
        "ck_admin_audit_target", "admin_audit_logs", _part3._in("target_type", TARGETS)
    )
    _part3._replace_check(
        "ck_admin_audit_action", "admin_audit_logs", _part3._in("action", ACTIONS)
    )
    op.drop_index("ix_sms_notice_due", table_name="sms_incident_notices")
    op.drop_table("sms_incident_notices")
    op.drop_index("uq_sms_incident_open", table_name="sms_connectivity_incidents")
    op.drop_table("sms_connectivity_incidents")
    op.drop_table("sms_device_pings")
    op.drop_index("ix_sms_processing_credit_outcome", table_name="sms_processing")
    op.execute("DROP TRIGGER coherent_sms_reconciliation_claim ON sms_evidence_consumptions")
    op.execute("DROP TRIGGER coherent_sms_reconciliation ON sms_credit_reconciliations")
    op.execute("DROP FUNCTION check_sms_reconciliation()")
    op.drop_constraint(
        "ck_sms_consumption_single_effect", "sms_evidence_consumptions", type_="check"
    )
    op.drop_constraint(
        "uq_sms_consumption_reconciliation", "sms_evidence_consumptions", type_="unique"
    )
    op.drop_column("sms_evidence_consumptions", "reconciliation_id")
    op.alter_column("sms_evidence_consumptions", "payment_id", nullable=False)
    for table in ("sms_credit_notes", "sms_credit_reconciliations"):
        op.execute(f"DROP TRIGGER immutable_{table} ON {table}")
    op.drop_index("ix_sms_credit_note_event", table_name="sms_credit_notes")
    op.drop_table("sms_credit_notes")
    op.drop_table("sms_credit_reconciliations")
