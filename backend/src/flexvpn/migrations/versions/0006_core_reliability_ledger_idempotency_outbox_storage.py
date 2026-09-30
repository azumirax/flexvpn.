"""ledger_idempotency_outbox_storage"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0006_core_reliability"
down_revision = "0005_subscriptions_provider"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "idempotency_records",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("scope", sa.String(length=100), nullable=False),
        sa.Column("key", sa.String(length=200), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="in_progress", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("result_type", sa.String(length=100), nullable=True),
        sa.Column("result_id", sa.Uuid(), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.CheckConstraint(
            "(status = 'completed' AND completed_at IS NOT NULL AND result_type IS NOT NULL "
            "AND result_id IS NOT NULL) OR (status != 'completed' AND completed_at IS NULL "
            "AND result_type IS NULL AND result_id IS NULL)",
            name="ck_idempotency_result",
        ),
        sa.CheckConstraint(
            "error_code IS NULL OR error_code ~ '^[a-z][a-z0-9_.-]{0,63}$'",
            name="ck_idempotency_error",
        ),
        sa.CheckConstraint("fingerprint ~ '^[0-9a-f]{64}$'", name="ck_idempotency_fingerprint"),
        sa.CheckConstraint("scope ~ '^[a-z][a-z0-9_.-]{0,99}$'", name="ck_idempotency_scope"),
        sa.CheckConstraint(
            "status IN ('in_progress','completed','failed','uncertain')",
            name="ck_idempotency_status",
        ),
        sa.CheckConstraint(
            "status NOT IN ('failed','uncertain') OR error_code IS NOT NULL",
            name="ck_idempotency_failure",
        ),
        sa.CheckConstraint("length(trim(key)) > 0", name="ck_idempotency_key"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scope", "key", name="uq_idempotency_scope_key"),
    )
    op.create_table(
        "journal_entries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("business_reference", sa.String(length=200), nullable=True),
        sa.Column("description", sa.String(length=500), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="draft", nullable=False),
        sa.Column("line_revision", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("corrects_entry_id", sa.Uuid(), nullable=True),
        sa.Column("correction_kind", sa.String(length=16), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(status = 'draft' AND posted_at IS NULL) OR (status = 'posted' AND posted_at IS "
            "NOT NULL)",
            name="ck_journal_posted_time",
        ),
        sa.CheckConstraint(
            "correction_kind IN ('reversal','adjustment')", name="ck_journal_correction_kind"
        ),
        sa.CheckConstraint("status IN ('draft','posted')", name="ck_journal_status"),
        sa.CheckConstraint(
            "(corrects_entry_id IS NULL) = (correction_kind IS NULL)",
            name="ck_journal_correction_reference",
        ),
        sa.CheckConstraint("corrects_entry_id != id", name="ck_journal_not_self"),
        sa.CheckConstraint("length(trim(description)) > 0", name="ck_journal_description"),
        sa.CheckConstraint("posted_at >= created_at", name="ck_journal_time_order"),
        sa.ForeignKeyConstraint(
            ["corrects_entry_id"],
            ["journal_entries.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_journal_reversal",
        "journal_entries",
        ["corrects_entry_id"],
        unique=True,
        postgresql_where=sa.text("correction_kind = 'reversal'"),
    )
    op.create_table(
        "ledger_accounts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.String(length=100), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("classification", sa.String(length=16), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "classification IN ('asset','liability','equity','income','expense')",
            name="ck_ledger_account_class",
        ),
        sa.CheckConstraint("code ~ '^[a-z][a-z0-9_.-]{0,99}$'", name="ck_ledger_account_code"),
        sa.CheckConstraint("length(trim(name)) > 0", name="ck_ledger_account_name"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code"),
    )
    op.create_table(
        "outbox_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("event_type", sa.String(length=100), nullable=False),
        sa.Column("aggregate_type", sa.String(length=100), nullable=False),
        sa.Column("aggregate_id", sa.Uuid(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("deduplication_key", sa.String(length=200), nullable=True),
        sa.Column("status", sa.String(length=16), server_default="pending", nullable=False),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "available_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("claim_token", sa.Uuid(), nullable=True),
        sa.Column("claim_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.CheckConstraint(
            "(status = 'completed') = (completed_at IS NOT NULL)", name="ck_outbox_completed"
        ),
        sa.CheckConstraint(
            "(status = 'processing' AND claim_token IS NOT NULL AND claim_until IS NOT NULL) "
            "OR (status != 'processing' AND claim_token IS NULL AND claim_until IS NULL)",
            name="ck_outbox_claim",
        ),
        sa.CheckConstraint(
            "error_code IS NULL OR error_code ~ '^[a-z][a-z0-9_.-]{0,63}$'", name="ck_outbox_error"
        ),
        sa.CheckConstraint("event_type ~ '^[a-z][a-z0-9_.-]{0,99}$'", name="ck_outbox_type"),
        sa.CheckConstraint(
            "status IN ('pending','processing','completed','failed')", name="ck_outbox_status"
        ),
        sa.CheckConstraint("attempt_count >= 0", name="ck_outbox_attempts"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("deduplication_key"),
    )
    op.create_index(
        "ix_outbox_claim", "outbox_events", ["status", "available_at", "created_at"], unique=False
    )
    op.create_table(
        "stored_files",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("storage_key", sa.String(length=32), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=True),
        sa.Column("content_type", sa.String(length=200), nullable=False),
        sa.Column("byte_size", sa.BigInteger(), nullable=False),
        sa.Column("checksum_sha256", sa.String(length=64), nullable=False),
        sa.Column("backend", sa.String(length=16), server_default="local", nullable=False),
        sa.Column("status", sa.String(length=16), server_default="stored", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(status = 'deleted') = (deleted_at IS NOT NULL)", name="ck_stored_file_deleted"
        ),
        sa.CheckConstraint("backend = 'local'", name="ck_stored_file_backend"),
        sa.CheckConstraint("checksum_sha256 ~ '^[0-9a-f]{64}$'", name="ck_stored_file_checksum"),
        sa.CheckConstraint(
            "status IN ('stored','deleting','deleted')", name="ck_stored_file_status"
        ),
        sa.CheckConstraint("storage_key ~ '^[0-9a-f]{32}$'", name="ck_stored_file_key"),
        sa.CheckConstraint("byte_size >= 0", name="ck_stored_file_size"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("storage_key"),
    )
    op.create_table(
        "journal_lines",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("entry_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("side", sa.String(length=6), nullable=False),
        sa.Column("amount_rials", sa.BigInteger(), nullable=False),
        sa.CheckConstraint("side IN ('debit','credit')", name="ck_journal_line_side"),
        sa.CheckConstraint("amount_rials > 0", name="ck_journal_line_amount"),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["ledger_accounts.id"],
        ),
        sa.ForeignKeyConstraint(
            ["entry_id"],
            ["journal_entries.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_journal_line_account", "journal_lines", ["account_id"], unique=False)
    op.create_index("ix_journal_line_entry", "journal_lines", ["entry_id"], unique=False)
    _guards()


def downgrade() -> None:
    op.drop_index("ix_journal_line_entry", table_name="journal_lines")
    op.drop_index("ix_journal_line_account", table_name="journal_lines")
    op.drop_table("journal_lines")
    op.drop_table("stored_files")
    op.drop_index("ix_outbox_claim", table_name="outbox_events")
    op.drop_table("outbox_events")
    op.drop_table("ledger_accounts")
    op.drop_index(
        "uq_journal_reversal",
        table_name="journal_entries",
        postgresql_where=sa.text("correction_kind = 'reversal'"),
    )
    op.drop_table("journal_entries")
    op.drop_table("idempotency_records")
    op.execute("DROP FUNCTION protect_ledger_line()")
    op.execute("DROP FUNCTION protect_ledger_entry()")
    op.execute("DROP FUNCTION protect_phase2d_record()")


def _guards() -> None:
    op.execute("""
CREATE FUNCTION protect_ledger_entry() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE debit numeric; credit numeric; line_count bigint; account record;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Journal history cannot be deleted';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.status != 'draft' THEN
            RAISE EXCEPTION 'Entries must be constructed as drafts before posting';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.status = 'posted' THEN
        RAISE EXCEPTION 'Posted journal entries are immutable';
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'Journal identity is immutable';
    END IF;
    IF NEW.status = 'posted' THEN
        -- Serialize enabled-state decisions against administrative account changes.
        FOR account IN SELECT a.id, a.enabled FROM ledger_accounts a
                       WHERE a.id IN (SELECT account_id FROM journal_lines WHERE entry_id=NEW.id)
                       ORDER BY a.id FOR SHARE LOOP
            IF NOT account.enabled AND NEW.correction_kind IS DISTINCT FROM 'reversal' THEN
                RAISE EXCEPTION 'New postings require enabled accounts';
            END IF;
        END LOOP;
        SELECT count(*), coalesce(sum(amount_rials) FILTER (WHERE side='debit'), 0),
               coalesce(sum(amount_rials) FILTER (WHERE side='credit'), 0)
        INTO line_count, debit, credit FROM journal_lines WHERE entry_id = NEW.id;
        IF line_count < 2 OR debit <= 0 OR debit != credit THEN
            RAISE EXCEPTION 'Posted journal requires equal positive debits and credits';
        END IF;
        IF NEW.corrects_entry_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM journal_entries WHERE id=NEW.corrects_entry_id AND status='posted'
        ) THEN
            RAISE EXCEPTION 'Corrections must reference posted history';
        END IF;
        IF NEW.correction_kind = 'reversal' AND EXISTS (
            SELECT account_id, sum(CASE side WHEN 'debit' THEN amount_rials::numeric
                                       ELSE -amount_rials::numeric END)
            FROM journal_lines WHERE entry_id IN (NEW.id, NEW.corrects_entry_id)
            GROUP BY account_id
            HAVING sum(CASE side WHEN 'debit' THEN amount_rials::numeric
                                ELSE -amount_rials::numeric END) != 0
        ) THEN
            RAISE EXCEPTION 'Reversal must exactly offset original account amounts';
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER protect_journal_entries BEFORE INSERT OR UPDATE OR DELETE ON journal_entries
FOR EACH ROW EXECUTE FUNCTION protect_ledger_entry();

CREATE FUNCTION protect_ledger_line() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE parent uuid;
BEGIN
    IF TG_OP = 'UPDATE' AND (NEW.id IS DISTINCT FROM OLD.id OR
                            NEW.entry_id IS DISTINCT FROM OLD.entry_id) THEN
        RAISE EXCEPTION 'Journal line identity is immutable';
    END IF;
    IF TG_OP = 'DELETE' THEN parent := OLD.entry_id; ELSE parent := NEW.entry_id; END IF;
    -- Writing the parent serializes every line change with posting, including at
    -- repeatable-read isolation (a stale parent snapshot aborts instead of posting).
    UPDATE journal_entries SET line_revision = line_revision + 1
        WHERE id = parent AND status = 'draft';
    IF NOT FOUND THEN RAISE EXCEPTION 'Journal lines require a mutable draft'; END IF;
    IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER protect_journal_lines BEFORE INSERT OR UPDATE OR DELETE ON journal_lines
FOR EACH ROW EXECUTE FUNCTION protect_ledger_line();

CREATE FUNCTION protect_phase2d_record() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'Reliability history cannot be deleted'; END IF;
    IF NEW.id IS DISTINCT FROM OLD.id OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'Record identity is immutable';
    END IF;
    CASE TG_TABLE_NAME
    WHEN 'ledger_accounts' THEN
        IF NEW.code IS DISTINCT FROM OLD.code OR
           NEW.classification IS DISTINCT FROM OLD.classification THEN
            RAISE EXCEPTION 'Accounting identity is immutable';
        END IF;
        NEW.updated_at := statement_timestamp();
    WHEN 'idempotency_records' THEN
        IF OLD.status != 'in_progress' OR NEW.status NOT IN ('completed','failed','uncertain') OR
           NEW.scope IS DISTINCT FROM OLD.scope OR NEW.key IS DISTINCT FROM OLD.key OR
           NEW.fingerprint IS DISTINCT FROM OLD.fingerprint THEN
            RAISE EXCEPTION 'Idempotency identity/outcome is immutable; no unsafe retry';
        END IF;
    WHEN 'outbox_events' THEN
        IF (to_jsonb(NEW) - ARRAY['status','attempt_count','available_at','claim_token',
            'claim_until','completed_at','error_code']) IS DISTINCT FROM
           (to_jsonb(OLD) - ARRAY['status','attempt_count','available_at','claim_token',
            'claim_until','completed_at','error_code']) THEN
            RAISE EXCEPTION 'Outbox intent is immutable';
        END IF;
        IF OLD.status = 'completed' THEN RAISE EXCEPTION 'Outbox completion is final'; END IF;
    WHEN 'stored_files' THEN
        IF (to_jsonb(NEW) - ARRAY['status','deleted_at']) IS DISTINCT FROM
           (to_jsonb(OLD) - ARRAY['status','deleted_at']) OR
           NOT ((OLD.status = 'stored' AND NEW.status = 'deleting') OR
                (OLD.status = 'deleting' AND NEW.status IN ('deleting','deleted'))) THEN
            RAISE EXCEPTION 'File identity immutable; deletion must retain tombstone';
        END IF;
    ELSE RAISE EXCEPTION 'Unsupported reliability record';
    END CASE;
    RETURN NEW;
END $$;
    """)
    for table in ("ledger_accounts", "idempotency_records", "outbox_events", "stored_files"):
        op.execute(
            f"CREATE TRIGGER protect_{table} BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION protect_phase2d_record()"
        )
