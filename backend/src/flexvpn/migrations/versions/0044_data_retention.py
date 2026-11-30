"""Issue #102: bounded provider history — keep each service's latest state and its evidence.

Before: every provider poll appended a `provider_observations` row and a `usage_snapshots`
row forever, and triggers refused any DELETE. Now:

- `flexvpn_observation_deletable(id)` / `flexvpn_usage_deletable(id)` define, in one place,
  what may go: a row older than one hour that is not its service's newest (unless the service
  was permanently removed at the provider), and that nothing needs — no foreign key
  (paid mutation results, renewal replans, terms, rollbacks), no text reference (subscription
  and provider-operation evidence, a usage row's observation, refund evidence), and not the
  oldest never-used observation that `paid_mutations.affected_later_reenable` relies on
  (`on_hold`, zero used and lifetime bytes, no traffic, no expiry);
- DELETE triggers allow a deletion only inside a transaction that set
  `flexvpn.retention = on` (data_retention does, nothing else) and only for a row the
  function above accepts, so even the retention job cannot remove evidence. UPDATE stays
  refused by the original triggers;
- `data_retention_state` records when retention was installed: rows from before it (the
  backlog) are removed only once a verified backup finished after it; that backup is held
  from automatic backup retention (`backup_runs.retention_hold`) until the backlog is cleared
  and 30 more days have passed;
- indexes for the reference checks and foreign keys the deletions touch, and per-table
  autovacuum thresholds so deleted rows are reused promptly. Nothing runs VACUUM FULL.

Downgrade restores the original append-only triggers (deleted rows are not restored; the
pre-update backup has them).
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0044_data_retention"
down_revision = "0043_stage55_bot_ux"
branch_labels = None
depends_on = None

AGE = "interval '1 hour'"
REVOKED = """EXISTS (SELECT 1 FROM service_revocations r
                     WHERE r.subscription_id = {sub} AND r.status = 'succeeded')"""

FUNCTIONS = f"""
CREATE FUNCTION flexvpn_usage_deletable(target uuid) RETURNS boolean
LANGUAGE sql STABLE AS $$
    SELECT EXISTS (
        SELECT 1 FROM usage_snapshots u
        WHERE u.id = target
          AND u.recorded_at < clock_timestamp() - {AGE}
          AND (
              EXISTS (SELECT 1 FROM usage_snapshots n
                      WHERE n.subscription_id = u.subscription_id
                        AND (n.observed_at, n.recorded_at, n.id)
                            > (u.observed_at, u.recorded_at, u.id))
              OR {REVOKED.format(sub="u.subscription_id")}
          )
          AND NOT EXISTS (SELECT 1 FROM subscription_terms t WHERE t.usage_snapshot_id = u.id)
          AND NOT EXISTS (SELECT 1 FROM renewal_rollbacks r WHERE r.usage_snapshot_id = u.id)
          AND NOT EXISTS (SELECT 1 FROM paid_renewal_replans p
                          WHERE p.usage_snapshot_id = u.id)
          AND NOT EXISTS (SELECT 1 FROM refund_cases c
                          WHERE c.subscription_id = u.subscription_id
                            AND strpos(c.evidence::text, u.id::text) > 0)
    )
$$;

CREATE FUNCTION flexvpn_observation_deletable(target uuid) RETURNS boolean
LANGUAGE sql STABLE AS $$
    SELECT EXISTS (
        SELECT 1 FROM provider_observations o
        WHERE o.id = target
          AND o.observed_at < clock_timestamp() - {AGE}
          AND (
              EXISTS (SELECT 1 FROM provider_observations n
                      WHERE n.subscription_id = o.subscription_id
                        AND (n.observed_at, n.id) > (o.observed_at, o.id))
              OR {REVOKED.format(sub="o.subscription_id")}
          )
          AND NOT EXISTS (SELECT 1 FROM paid_mutation_results m WHERE m.observation_id = o.id)
          AND NOT EXISTS (SELECT 1 FROM paid_renewal_replans p WHERE p.observation_id = o.id)
          AND NOT EXISTS (SELECT 1 FROM usage_snapshots u
                          WHERE u.subscription_id = o.subscription_id
                            AND u.observation_ref = o.id::text)
          AND NOT EXISTS (SELECT 1 FROM subscription_events e
                          WHERE e.subscription_id = o.subscription_id
                            AND e.evidence_ref = o.id::text)
          AND NOT EXISTS (SELECT 1 FROM provider_operations p
                          WHERE p.subscription_id = o.subscription_id
                            AND p.evidence_ref = o.id::text)
          AND NOT EXISTS (SELECT 1 FROM provider_operation_events pe
                          JOIN provider_operations p ON p.id = pe.operation_id
                          WHERE p.subscription_id = o.subscription_id
                            AND pe.evidence_ref = o.id::text)
          AND NOT (
              o.state = 'on_hold' AND o.used_bytes = 0 AND o.lifetime_bytes = 0
              AND o.observed_traffic_at IS NULL AND o.expires_at IS NULL
              AND NOT EXISTS (
                  SELECT 1 FROM provider_observations f
                  WHERE f.subscription_id = o.subscription_id
                    AND f.state = 'on_hold' AND f.used_bytes = 0 AND f.lifetime_bytes = 0
                    AND f.observed_traffic_at IS NULL AND f.expires_at IS NULL
                    AND (f.observed_at, f.id) < (o.observed_at, o.id))
          )
    )
$$;

CREATE FUNCTION flexvpn_retention_delete() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF current_setting('flexvpn.retention', true) IS DISTINCT FROM 'on' THEN
        RAISE EXCEPTION 'Subscription/provider history must be retained' USING ERRCODE = '23514';
    END IF;
    IF TG_TABLE_NAME = 'usage_snapshots' AND NOT flexvpn_usage_deletable(OLD.id) THEN
        RAISE EXCEPTION 'Retained usage evidence cannot be deleted' USING ERRCODE = '23514';
    END IF;
    IF TG_TABLE_NAME = 'provider_observations' AND NOT flexvpn_observation_deletable(OLD.id) THEN
        RAISE EXCEPTION 'Retained provider evidence cannot be deleted' USING ERRCODE = '23514';
    END IF;
    RETURN OLD;
END;
$$;
"""

INDEXES = (
    ("ix_term_usage_snapshot", "subscription_terms", "usage_snapshot_id"),
    ("ix_rollback_usage_snapshot", "renewal_rollbacks", "usage_snapshot_id"),
    ("ix_replan_usage_snapshot", "paid_renewal_replans", "usage_snapshot_id"),
    ("ix_operation_subscription", "provider_operations", "subscription_id"),
    ("ix_refund_case_subscription", "refund_cases", "subscription_id"),
)
AUTOVACUUM = "autovacuum_vacuum_scale_factor = 0.02, autovacuum_analyze_scale_factor = 0.02"


def upgrade() -> None:
    op.create_table(
        "data_retention_state",
        sa.Column("id", sa.SmallInteger(), primary_key=True),
        sa.Column(
            "installed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("backlog_backup_id", sa.Uuid(), sa.ForeignKey("backup_runs.id")),
        sa.Column("backlog_started_at", sa.DateTime(timezone=True)),
        sa.Column("backlog_cleared_at", sa.DateTime(timezone=True)),
        sa.Column("last_run_at", sa.DateTime(timezone=True)),
        sa.Column("last_result", postgresql.JSONB()),
        sa.CheckConstraint("id = 1", name="ck_data_retention_single"),
    )
    op.execute("INSERT INTO data_retention_state (id) VALUES (1)")
    op.add_column(
        "backup_runs",
        sa.Column("retention_hold", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    for name, table, column in INDEXES:
        op.create_index(name, table, [column])
    op.execute(FUNCTIONS)
    # Deletions now go through the evidence check; updates stay refused as before.
    op.execute("DROP TRIGGER retain_e2_history ON provider_observations")
    op.execute(
        "CREATE TRIGGER retain_e2_history BEFORE UPDATE ON provider_observations "
        "FOR EACH ROW EXECUTE FUNCTION flexvpn_reject_audit_mutation()"
    )
    op.execute("DROP TRIGGER protect_usage_snapshots ON usage_snapshots")
    op.execute(
        "CREATE TRIGGER protect_usage_snapshots BEFORE UPDATE ON usage_snapshots "
        "FOR EACH ROW EXECUTE FUNCTION protect_phase2c_record()"
    )
    for table in ("provider_observations", "usage_snapshots"):
        op.execute(
            f"CREATE TRIGGER retention_delete BEFORE DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION flexvpn_retention_delete()"
        )
        op.execute(f"ALTER TABLE {table} SET ({AUTOVACUUM})")


def downgrade() -> None:
    for table in ("provider_observations", "usage_snapshots"):
        op.execute(f"DROP TRIGGER retention_delete ON {table}")
        op.execute(
            f"ALTER TABLE {table} RESET (autovacuum_vacuum_scale_factor, "
            "autovacuum_analyze_scale_factor)"
        )
    op.execute("DROP TRIGGER retain_e2_history ON provider_observations")
    op.execute(
        "CREATE TRIGGER retain_e2_history BEFORE UPDATE OR DELETE ON provider_observations "
        "FOR EACH ROW EXECUTE FUNCTION flexvpn_reject_audit_mutation()"
    )
    op.execute("DROP TRIGGER protect_usage_snapshots ON usage_snapshots")
    op.execute(
        "CREATE TRIGGER protect_usage_snapshots BEFORE UPDATE OR DELETE ON usage_snapshots "
        "FOR EACH ROW EXECUTE FUNCTION protect_phase2c_record()"
    )
    op.execute("DROP FUNCTION flexvpn_retention_delete()")
    op.execute("DROP FUNCTION flexvpn_observation_deletable(uuid)")
    op.execute("DROP FUNCTION flexvpn_usage_deletable(uuid)")
    for name, table, _ in INDEXES:
        op.drop_index(name, table_name=table)
    op.drop_column("backup_runs", "retention_hold")
    op.drop_table("data_retention_state")
