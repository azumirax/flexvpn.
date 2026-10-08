"""Paid fulfillment evidence and pending renewal validity."""

import sqlalchemy as sa
from alembic import op

revision = "0016_paid_fulfillment"
down_revision = "0015_live_provisioning"
branch_labels = None
depends_on = None


def _replace_function(name: str, before: str, after: str) -> None:
    definition = op.get_bind().scalar(
        sa.text("SELECT pg_get_functiondef(CAST(:name AS regprocedure))"), {"name": name + "()"}
    )
    if not isinstance(definition, str) or before not in definition:
        raise RuntimeError("Unexpected previous migration function definition")
    op.execute(definition.replace(before, after))


OLD_TIME = (
    "(grant_kind = 'renewal' AND usage_snapshot_id IS NOT NULL AND intended_expiry_at IS NOT NULL "
    "AND intended_expiry_at = effective_at + duration_seconds * interval '1 second') OR "
    "(grant_kind IN ('initial', 'trial', 'manual') AND usage_snapshot_id IS NULL "
    "AND carried_bytes = 0 AND intended_expiry_at IS NULL)"
)
NEW_TIME = (
    "(grant_kind = 'renewal' AND usage_snapshot_id IS NOT NULL AND "
    "((validity_start = 'renewal' AND intended_expiry_at IS NOT NULL AND "
    "intended_expiry_at = effective_at + duration_seconds * interval '1 second') OR "
    "(validity_start IN ('first_connection','re_enable') AND intended_expiry_at IS NULL))) OR "
    "(grant_kind IN ('initial', 'trial', 'manual') AND validity_start='first_connection' "
    "AND usage_snapshot_id IS NULL AND carried_bytes=0 AND intended_expiry_at IS NULL)"
)

PAID_RESULT_GUARD = """
                IF (to_jsonb(NEW)-ARRAY['confirmed_term_id','activation_at','expiry_at','state',
                    'sync_status','last_synced_at','last_error_code','updated_at']) =
                   (to_jsonb(OLD)-ARRAY['confirmed_term_id','activation_at','expiry_at','state',
                    'sync_status','last_synced_at','last_error_code','updated_at'])
                AND EXISTS (
                    SELECT 1 FROM paid_mutation_results r
                    JOIN paid_provider_intents i ON i.operation_id=r.operation_id
                    JOIN provider_operations p ON p.id=r.operation_id
                    JOIN provider_observations o ON o.id=r.observation_id
                    WHERE p.subscription_id=NEW.id AND p.status IN ('running','uncertain')
                    AND o.subscription_id=NEW.id AND o.external_id=NEW.provider_account_id
                    AND r.term_id=i.term_id AND NEW.confirmed_term_id=r.term_id
                    AND NEW.state=r.state AND o.state=r.state
                    AND NEW.expiry_at IS NOT DISTINCT FROM r.expiry_at
                    AND NEW.expiry_at IS NOT DISTINCT FROM o.expires_at
                    AND NEW.activation_at IS NOT DISTINCT FROM r.activation_at
                    AND ((p.operation_type='renew' AND p.term_id=r.term_id AND i.kind='renew')
                      OR (p.operation_type='enable' AND i.kind='re_enable'
                        AND OLD.state='disabled' AND OLD.confirmed_term_id=r.term_id
                        AND EXISTS (SELECT 1 FROM subscription_terms t WHERE t.id=r.term_id
                          AND t.validity_start='re_enable')))
                ) THEN NEW.updated_at=statement_timestamp(); RETURN NEW; END IF;
"""

ROLLBACK_EQUALITY = "NEW.expiry_at=rb.previous_expiry_at"
ROLLBACK_EQUALITY_NEW = (
    "NEW.expiry_at IS NOT DISTINCT FROM rb.previous_expiry_at AND "
    "NEW.activation_at IS NOT DISTINCT FROM rb.previous_activation_at"
)
ROLLBACK_FIELDS = "'confirmed_term_id','expiry_at','state','sync_status','updated_at'"
ROLLBACK_FIELDS_NEW = (
    "'confirmed_term_id','activation_at','expiry_at','state','sync_status','updated_at'"
)
MAPPING_GUARD = """
                IF NEW.profile_id IS DISTINCT FROM OLD.profile_id THEN
                    RAISE EXCEPTION 'Mapping profile is immutable; publish a new mapping';
                END IF;
"""


OLD_SOURCE = (
    "(grant_kind = 'trial' AND product_version_id IS NULL AND mapping_id IS NULL) OR "
    "(grant_kind = 'manual' AND product_version_id IS NOT NULL AND mapping_id IS NULL) OR "
    "(grant_kind IN ('initial', 'renewal') AND product_version_id IS NOT NULL "
    "AND mapping_id IS NOT NULL)"
)
NEW_SOURCE = OLD_SOURCE.replace(
    "grant_kind = 'manual' AND product_version_id IS NOT NULL AND mapping_id IS NULL",
    "grant_kind = 'manual' AND product_version_id IS NOT NULL",
)


def upgrade() -> None:
    # Historical manual terms remain unchanged; new product grants retain their mapping.
    op.drop_constraint("ck_term_source", "subscription_terms", type_="check")
    op.create_check_constraint("ck_term_source", "subscription_terms", NEW_SOURCE)
    op.add_column("product_provider_mappings", sa.Column("profile_id", sa.Uuid()))
    op.create_foreign_key(
        "fk_mapping_profile",
        "product_provider_mappings",
        "provisioning_profiles",
        ["profile_id"],
        ["id"],
    )
    op.add_column(
        "subscription_terms",
        sa.Column(
            "validity_start", sa.String(24), nullable=False, server_default="first_connection"
        ),
    )
    op.execute("ALTER TABLE subscription_terms DISABLE TRIGGER protect_subscription_terms")
    op.execute("UPDATE subscription_terms SET validity_start='renewal' WHERE grant_kind='renewal'")
    op.execute("ALTER TABLE subscription_terms ENABLE TRIGGER protect_subscription_terms")
    op.drop_constraint("ck_term_time", "subscription_terms", type_="check")
    op.create_check_constraint("ck_term_time", "subscription_terms", NEW_TIME)
    op.create_check_constraint(
        "ck_term_validity_start",
        "subscription_terms",
        "validity_start IN ('first_connection','renewal','re_enable')",
    )
    op.alter_column("renewal_rollbacks", "previous_expiry_at", nullable=True)
    op.add_column(
        "renewal_rollbacks", sa.Column("previous_activation_at", sa.DateTime(timezone=True))
    )
    op.execute("ALTER TABLE renewal_rollbacks DISABLE TRIGGER retain_renewal_rollbacks")
    op.execute("""UPDATE renewal_rollbacks r SET previous_activation_at=s.activation_at
        FROM subscription_terms t JOIN subscriptions s ON s.id=t.subscription_id
        WHERE t.id=r.term_id""")
    op.execute("ALTER TABLE renewal_rollbacks ENABLE TRIGGER retain_renewal_rollbacks")
    op.execute(TABLES)
    op.create_table(
        "provider_sale_health",
        sa.Column("product_id", sa.Uuid(), sa.ForeignKey("products.id"), primary_key=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("incident_id", sa.Uuid(), sa.ForeignKey("outbox_events.id")),
    )
    for table in (
        "paid_provider_intents",
        "paid_mutation_dispatches",
        "paid_mutation_results",
        "paid_renewal_replans",
        "order_provider_selections",
    ):
        op.execute(
            f"CREATE TRIGGER retain_e3_history BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION flexvpn_reject_audit_mutation()"
        )
    _replace_function(
        "protect_phase2c_record",
        "WHEN 'subscriptions' THEN",
        "WHEN 'subscriptions' THEN" + PAID_RESULT_GUARD,
    )
    _replace_function("protect_phase2c_record", ROLLBACK_EQUALITY, ROLLBACK_EQUALITY_NEW)
    _replace_function("protect_phase2c_record", ROLLBACK_FIELDS, ROLLBACK_FIELDS_NEW)
    _replace_function(
        "protect_phase2c_record",
        "WHEN 'product_provider_mappings' THEN",
        "WHEN 'product_provider_mappings' THEN" + MAPPING_GUARD,
    )
    _replace_function(
        "guard_renewal_rollback",
        "NEW.previous_expiry_at=s.expiry_at",
        "NEW.previous_expiry_at IS NOT DISTINCT FROM s.expiry_at AND "
        "NEW.previous_activation_at IS NOT DISTINCT FROM s.activation_at",
    )
    _replace_function(
        "guard_subscription_restriction",
        "rb.previous_expiry_at=sub.expiry_at",
        "rb.previous_expiry_at IS NOT DISTINCT FROM sub.expiry_at",
    )
    op.execute(REPLAN_GUARDS)
    for function in ("protect_phase2c_record", "guard_subscription_restriction"):
        _replace_function(function, "renewal_rollbacks rb", "effective_renewal_rollbacks rb")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT 1 FROM paid_fulfillments)
        OR EXISTS(SELECT 1 FROM order_provider_selections)
        OR EXISTS(SELECT 1 FROM provider_sale_health)
        OR EXISTS(SELECT 1 FROM product_provider_mappings WHERE profile_id IS NOT NULL)
        OR EXISTS(SELECT 1 FROM paid_provider_intents)
        OR EXISTS(SELECT 1 FROM subscription_terms
                  WHERE grant_kind='manual' AND mapping_id IS NOT NULL)
        OR EXISTS(SELECT 1 FROM subscription_terms WHERE grant_kind='renewal'
                  AND validity_start!='renewal')
        THEN RAISE EXCEPTION 'Paid provider history prevents downgrade'; END IF; END $$""")
    op.drop_table("provider_sale_health")
    for function in ("protect_phase2c_record", "guard_subscription_restriction"):
        _replace_function(function, "effective_renewal_rollbacks rb", "renewal_rollbacks rb")
    op.execute("DROP VIEW effective_renewal_rollbacks")
    op.execute("DROP TABLE paid_renewal_replans")
    op.execute("DROP FUNCTION guard_paid_replan()")
    op.execute("DROP FUNCTION require_replan_dispatch()")
    _replace_function("protect_phase2c_record", PAID_RESULT_GUARD, "")
    _replace_function("protect_phase2c_record", MAPPING_GUARD, "")
    _replace_function("protect_phase2c_record", ROLLBACK_EQUALITY_NEW, ROLLBACK_EQUALITY)
    _replace_function("protect_phase2c_record", ROLLBACK_FIELDS_NEW, ROLLBACK_FIELDS)
    _replace_function(
        "guard_renewal_rollback",
        "NEW.previous_expiry_at IS NOT DISTINCT FROM s.expiry_at AND "
        "NEW.previous_activation_at IS NOT DISTINCT FROM s.activation_at",
        "NEW.previous_expiry_at=s.expiry_at",
    )
    _replace_function(
        "guard_subscription_restriction",
        "rb.previous_expiry_at IS NOT DISTINCT FROM sub.expiry_at",
        "rb.previous_expiry_at=sub.expiry_at",
    )
    for table in (
        "paid_mutation_results",
        "paid_mutation_dispatches",
        "paid_provider_intents",
        "paid_fulfillments",
        "order_provider_selections",
    ):
        op.drop_table(table)
    op.drop_column("renewal_rollbacks", "previous_activation_at")
    op.alter_column("renewal_rollbacks", "previous_expiry_at", nullable=False)
    op.drop_constraint("ck_term_time", "subscription_terms", type_="check")
    op.create_check_constraint("ck_term_time", "subscription_terms", OLD_TIME)
    op.drop_constraint("ck_term_validity_start", "subscription_terms", type_="check")
    op.drop_column("subscription_terms", "validity_start")
    op.drop_constraint("fk_mapping_profile", "product_provider_mappings", type_="foreignkey")
    op.drop_column("product_provider_mappings", "profile_id")
    op.drop_constraint("ck_term_source", "subscription_terms", type_="check")
    op.create_check_constraint("ck_term_source", "subscription_terms", OLD_SOURCE)


TABLES = """
CREATE TABLE paid_fulfillments (
	order_id UUID NOT NULL,
	operation_id UUID,
	state VARCHAR(24) DEFAULT 'pending' NOT NULL,
	first_problem_at TIMESTAMP WITH TIME ZONE,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT clock_timestamp() NOT NULL,
	PRIMARY KEY (order_id),
	CONSTRAINT ck_paid_delivery CHECK (state IN ('pending','delivered','manual_review')),
	FOREIGN KEY(order_id) REFERENCES service_orders (id),
	UNIQUE (operation_id),
	FOREIGN KEY(operation_id) REFERENCES provider_operations (id)
);
CREATE TABLE paid_provider_intents (
	operation_id UUID NOT NULL,
	term_id UUID NOT NULL,
	kind VARCHAR(16) NOT NULL,
	payload JSONB NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT clock_timestamp() NOT NULL,
	PRIMARY KEY (operation_id),
	CONSTRAINT ck_paid_intent_kind CHECK (kind IN ('renew','re_enable')),
	FOREIGN KEY(operation_id) REFERENCES provider_operations (id),
	FOREIGN KEY(term_id) REFERENCES subscription_terms (id)
);
CREATE TABLE paid_mutation_dispatches (
	operation_id UUID NOT NULL,
	action VARCHAR(16) NOT NULL,
	dispatched_at TIMESTAMP WITH TIME ZONE DEFAULT clock_timestamp() NOT NULL,
	PRIMARY KEY (operation_id, action),
	CONSTRAINT ck_paid_dispatch_action CHECK (action IN ('renew','stage','activate')),
	FOREIGN KEY(operation_id) REFERENCES paid_provider_intents (operation_id)
);
CREATE TABLE paid_mutation_results (
	operation_id UUID NOT NULL,
	observation_id UUID NOT NULL,
	term_id UUID NOT NULL,
	state VARCHAR(16) NOT NULL,
	activation_at TIMESTAMP WITH TIME ZONE,
	expiry_at TIMESTAMP WITH TIME ZONE,
	PRIMARY KEY (operation_id),
	FOREIGN KEY(operation_id) REFERENCES paid_provider_intents (operation_id),
	UNIQUE (observation_id),
	FOREIGN KEY(observation_id) REFERENCES provider_observations (id),
	FOREIGN KEY(term_id) REFERENCES subscription_terms (id)
);
"""

TABLES += """
CREATE TABLE order_provider_selections (
	order_id UUID NOT NULL,
	product_version_id UUID NOT NULL REFERENCES product_versions(id),
	mapping_id UUID NOT NULL,
	profile_id UUID NOT NULL,
	provider_group_id UUID NOT NULL,
	provider_connection_id UUID NOT NULL,
	endpoint VARCHAR(2048) NOT NULL,
	group_external_id VARCHAR(200) NOT NULL,
	secret_ref VARCHAR(512) NOT NULL,
	verified_at TIMESTAMP WITH TIME ZONE NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT clock_timestamp() NOT NULL,
	PRIMARY KEY (order_id),
	FOREIGN KEY(order_id) REFERENCES service_orders (id),
	FOREIGN KEY(mapping_id) REFERENCES product_provider_mappings (id),
	FOREIGN KEY(profile_id) REFERENCES provisioning_profiles (id),
	FOREIGN KEY(provider_group_id) REFERENCES provider_groups (id),
	FOREIGN KEY(provider_connection_id) REFERENCES provider_connections (id)
);
CREATE TABLE paid_renewal_replans (
    operation_id UUID PRIMARY KEY REFERENCES paid_provider_intents(operation_id),
    term_id UUID NOT NULL UNIQUE REFERENCES renewal_rollbacks(term_id),
    observation_id UUID NOT NULL UNIQUE REFERENCES provider_observations(id),
    usage_snapshot_id UUID NOT NULL REFERENCES usage_snapshots(id),
    previous_term_id UUID NOT NULL REFERENCES subscription_terms(id),
    previous_expiry_at TIMESTAMP WITH TIME ZONE NOT NULL,
    previous_activation_at TIMESTAMP WITH TIME ZONE,
    previous_state VARCHAR(16) NOT NULL,
    remaining_bytes BIGINT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT clock_timestamp() NOT NULL
);
"""

REPLAN_GUARDS = """
CREATE FUNCTION guard_paid_replan() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM 1 FROM provider_operations WHERE id=NEW.operation_id FOR UPDATE;
    IF EXISTS (SELECT 1 FROM paid_mutation_dispatches WHERE operation_id=NEW.operation_id)
       OR NOT EXISTS (
        SELECT 1 FROM paid_provider_intents i
        JOIN provider_operations p ON p.id=i.operation_id
        JOIN subscription_terms t ON t.id=p.term_id
        JOIN renewal_rollbacks r ON r.term_id=t.id
        JOIN subscriptions s ON s.id=p.subscription_id
        JOIN provider_observations o ON o.id=NEW.observation_id
        JOIN usage_snapshots u ON u.id=NEW.usage_snapshot_id
        WHERE i.operation_id=NEW.operation_id AND i.kind='renew'
          AND p.status IN ('running','uncertain') AND p.operation_type='renew'
          AND i.term_id=NEW.term_id AND i.payload->>'state'='active'
          AND NEW.payload->>'state'='active' AND NEW.previous_state='active'
          AND s.confirmed_term_id=r.previous_term_id
          AND NEW.previous_term_id=r.previous_term_id
          AND NEW.previous_activation_at IS NOT DISTINCT FROM s.activation_at
          AND o.subscription_id=s.id AND o.external_id=s.provider_account_id
          AND o.state='active' AND o.expires_at=NEW.previous_expiry_at
          AND o.expires_at>clock_timestamp()
          AND o.observed_at<=clock_timestamp()
          AND o.observed_at>=clock_timestamp()-interval '120 seconds'
          AND u.subscription_id=s.id AND u.observed_at=o.observed_at
          AND u.remaining_bytes=NEW.remaining_bytes
          AND (NEW.payload->>'purchased_bytes')::bigint=t.traffic_bytes
          AND (NEW.payload->>'duration_seconds')::bigint=t.duration_seconds
       ) THEN RAISE EXCEPTION 'Unsafe paid renewal supersession'; END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER guard_paid_replan BEFORE INSERT ON paid_renewal_replans
FOR EACH ROW EXECUTE FUNCTION guard_paid_replan();
CREATE FUNCTION require_replan_dispatch() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM paid_mutation_dispatches
        WHERE operation_id=NEW.operation_id AND action='renew') THEN
        RAISE EXCEPTION 'Renewal supersession and dispatch must commit together';
    END IF;
    RETURN NEW;
END $$;
CREATE CONSTRAINT TRIGGER require_replan_dispatch AFTER INSERT ON paid_renewal_replans
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION require_replan_dispatch();
CREATE VIEW effective_renewal_rollbacks AS
SELECT r.term_id, COALESCE(n.previous_term_id,r.previous_term_id) AS previous_term_id,
    COALESCE(n.previous_expiry_at,r.previous_expiry_at) AS previous_expiry_at,
    CASE WHEN n.operation_id IS NULL THEN r.previous_activation_at
         ELSE n.previous_activation_at END AS previous_activation_at,
    COALESCE(n.previous_state,r.previous_state) AS previous_state,
    COALESCE(n.remaining_bytes,r.remaining_bytes) AS remaining_bytes,
    COALESCE(n.usage_snapshot_id,r.usage_snapshot_id) AS usage_snapshot_id
FROM renewal_rollbacks r LEFT JOIN paid_renewal_replans n ON n.term_id=r.term_id;
"""
