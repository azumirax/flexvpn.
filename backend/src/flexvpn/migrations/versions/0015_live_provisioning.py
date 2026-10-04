"""Controlled provider provisioning, canonical service seconds and retained evidence."""

from alembic import op

revision = "0015_live_provisioning"
down_revision = "0014_testoffers_provider"
branch_labels = None
depends_on = None


def _checks(values: dict[str, dict[str, str]]) -> None:
    for table, constraints in values.items():
        for name, definition in constraints.items():
            op.drop_constraint(name, table, type_="check")
            op.create_check_constraint(name, table, definition)


def upgrade() -> None:
    op.execute("ALTER TABLE subscription_terms DISABLE TRIGGER protect_subscription_terms")
    op.execute("ALTER TABLE subscription_terms ADD COLUMN duration_seconds bigint")
    op.execute("UPDATE subscription_terms SET duration_seconds=duration_days::bigint*86400")
    op.execute("ALTER TABLE subscription_terms ALTER COLUMN duration_seconds SET NOT NULL")
    _checks(CHECKS)
    op.execute("ALTER TABLE subscription_terms DROP COLUMN duration_days")
    op.execute("ALTER TABLE subscription_terms ENABLE TRIGGER protect_subscription_terms")
    op.execute(TABLES)
    op.execute(
        "ALTER TABLE provider_groups ADD COLUMN verified_at timestamptz, ADD "
        "COLUMN verified_origin varchar(2048)"
    )
    op.execute(
        "ALTER TABLE inventory_events ADD COLUMN manual_service_id uuid "
        "REFERENCES manual_services(id)"
    )
    for table in ("provider_bindings", "provider_observations"):
        op.execute(
            f"CREATE TRIGGER retain_e2_history BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION flexvpn_reject_audit_mutation()"
        )
    op.execute(GUARD)
    op.execute(GIFT)
    op.execute(STOCK)
    op.execute(EXTRA)
    op.drop_constraint("ck_admin_audit_action", "admin_audit_logs", type_="check")
    op.create_check_constraint("ck_admin_audit_action", "admin_audit_logs", AUDIT)


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT 1 FROM provider_bindings)
        OR EXISTS(SELECT 1 FROM manual_services)
        OR EXISTS(SELECT 1 FROM subscription_terms WHERE duration_seconds % 86400 <> 0 OR
grant_kind='manual')
        OR EXISTS(SELECT 1 FROM provider_operations WHERE operation_type='enable')
        THEN RAISE EXCEPTION 'E.2 history prevents downgrade'; END IF; END $$""")
    op.execute("DROP TRIGGER check_e2_manual_stock ON manual_services")
    op.execute("DROP TRIGGER guard_e2_manual ON manual_services")
    op.execute("DROP FUNCTION guard_e2_manual()")
    op.execute(OLD_STOCK)
    op.execute("ALTER TABLE inventory_events DROP COLUMN manual_service_id")
    for table in (
        "manual_services",
        "provider_polls",
        "provider_observations",
        "provider_bindings",
    ):
        op.drop_table(table)
    op.execute("ALTER TABLE provider_groups DROP COLUMN verified_at, DROP COLUMN verified_origin")
    op.execute("ALTER TABLE subscription_terms DISABLE TRIGGER protect_subscription_terms")
    op.execute("ALTER TABLE subscription_terms ADD COLUMN duration_days integer")
    op.execute("UPDATE subscription_terms SET duration_days=duration_seconds/86400")
    op.execute("ALTER TABLE subscription_terms ALTER COLUMN duration_days SET NOT NULL")
    _checks(OLD_CHECKS)
    op.execute("ALTER TABLE subscription_terms DROP COLUMN duration_seconds")
    op.execute("ALTER TABLE subscription_terms ENABLE TRIGGER protect_subscription_terms")
    op.execute(OLD_GUARD)
    op.execute(OLD_GIFT)
    op.drop_constraint("ck_admin_audit_action", "admin_audit_logs", type_="check")
    op.create_check_constraint("ck_admin_audit_action", "admin_audit_logs", OLD_AUDIT)


CHECKS = {
    "subscription_terms": {
        "ck_term_source": (
            "(grant_kind = 'trial' AND product_version_id IS NULL AND mapping_id IS "
            "NULL) OR (grant_kind = 'manual' AND product_version_id IS NOT NULL AND "
            "mapping_id IS NULL) OR (grant_kind IN ('initial', 'renewal') AND "
            "product_version_id IS NOT NULL AND mapping_id IS NOT NULL)"
        ),
        "ck_term_time": (
            "(grant_kind = 'renewal' AND usage_snapshot_id IS NOT NULL AND "
            "intended_expiry_at IS NOT NULL AND intended_expiry_at = effective_at + "
            "duration_seconds * interval '1 second') OR (grant_kind IN ('initial', "
            "'trial', 'manual') AND usage_snapshot_id IS NULL AND carried_bytes = 0 "
            "AND intended_expiry_at IS NULL)"
        ),
        "ck_term_grant": "traffic_bytes > 0 AND duration_seconds > 0 AND carried_bytes >= 0",
        "ck_term_kind": "grant_kind IN ('initial', 'renewal', 'trial', 'manual')",
    },
    "provider_operations": {
        "ck_operation_type": "operation_type IN ('provision', 'renew', 'disable', 'enable')",
        "ck_operation_term": (
            "(operation_type IN ('provision', 'renew') AND term_id IS NOT NULL) OR "
            "(operation_type IN ('disable', 'enable') AND term_id IS NULL)"
        ),
    },
}


OLD_CHECKS = {
    "subscription_terms": {
        "ck_term_source": (
            "(grant_kind = 'trial' AND product_version_id IS NULL AND mapping_id IS "
            "NULL) OR (grant_kind IN ('initial', 'renewal') AND product_version_id IS"
            " NOT NULL AND mapping_id IS NOT NULL)"
        ),
        "ck_term_time": (
            "(grant_kind = 'renewal' AND usage_snapshot_id IS NOT NULL AND "
            "intended_expiry_at IS NOT NULL AND intended_expiry_at = effective_at + "
            "duration_days * interval '24 hours') OR (grant_kind IN ('initial', "
            "'trial') AND usage_snapshot_id IS NULL AND carried_bytes = 0 AND "
            "intended_expiry_at IS NULL)"
        ),
        "ck_term_grant": "traffic_bytes > 0 AND duration_days > 0 AND carried_bytes >= 0",
        "ck_term_kind": "grant_kind IN ('initial', 'renewal', 'trial')",
    },
    "provider_operations": {
        "ck_operation_type": "operation_type IN ('provision', 'renew', 'disable')",
        "ck_operation_term": (
            "(operation_type IN ('provision', 'renew') AND term_id IS NOT NULL) OR "
            "(operation_type = 'disable' AND term_id IS NULL)"
        ),
    },
}


TABLES = """
CREATE TABLE provider_bindings (
	subscription_id UUID NOT NULL, 
	operation_id UUID NOT NULL, 
	provider_connection_id UUID NOT NULL, 
	endpoint VARCHAR(2048) NOT NULL, 
	group_external_id VARCHAR(200) NOT NULL, 
	username VARCHAR(32) NOT NULL, 
	ownership_marker VARCHAR(44) NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT clock_timestamp() NOT NULL, 
	PRIMARY KEY (subscription_id), 
	CONSTRAINT uq_binding_username UNIQUE (provider_connection_id, username), 
	FOREIGN KEY(subscription_id) REFERENCES subscriptions (id), 
	UNIQUE (operation_id), 
	FOREIGN KEY(operation_id) REFERENCES provider_operations (id), 
	FOREIGN KEY(provider_connection_id) REFERENCES provider_connections (id)
)

;

CREATE TABLE provider_observations (
	id UUID NOT NULL, 
	subscription_id UUID NOT NULL, 
	external_id VARCHAR(200) NOT NULL, 
	state VARCHAR(16) NOT NULL, 
	used_bytes BIGINT NOT NULL, 
	lifetime_bytes BIGINT NOT NULL, 
	limit_bytes BIGINT, 
	observed_traffic_at TIMESTAMP WITH TIME ZONE, 
	expires_at TIMESTAMP WITH TIME ZONE, 
	observed_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_provider_observation UNIQUE (subscription_id, observed_at), 
	CONSTRAINT ck_observed_usage CHECK (used_bytes >= 0 AND lifetime_bytes >= used_bytes), 
	FOREIGN KEY(subscription_id) REFERENCES provider_bindings (subscription_id)
)

;

CREATE TABLE provider_polls (
	subscription_id UUID NOT NULL, 
	next_poll_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	last_observed_at TIMESTAMP WITH TIME ZONE, 
	observed_activation_at TIMESTAMP WITH TIME ZONE, 
	PRIMARY KEY (subscription_id), 
	FOREIGN KEY(subscription_id) REFERENCES provider_bindings (subscription_id)
)

;

CREATE TABLE manual_services (
	id UUID NOT NULL, 
	subscription_id UUID NOT NULL, 
	product_id UUID NOT NULL, 
	profile_id UUID NOT NULL, 
	actor_admin_id UUID NOT NULL, 
	reason VARCHAR(1000) NOT NULL, 
	units INTEGER NOT NULL, 
	inventory_state VARCHAR(16) DEFAULT 'reserved' NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT clock_timestamp() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_manual_units CHECK (units IN (0,1)), 
	CONSTRAINT ck_manual_inventory CHECK (inventory_state IN ('reserved','released','consumed')), 
	UNIQUE (subscription_id), 
	FOREIGN KEY(subscription_id) REFERENCES subscriptions (id), 
	FOREIGN KEY(product_id) REFERENCES product_inventory (product_id), 
	FOREIGN KEY(profile_id) REFERENCES provisioning_profiles (id), 
	FOREIGN KEY(actor_admin_id) REFERENCES admins (id)
)

;"""


GUARD = """
CREATE OR REPLACE FUNCTION protect_phase2c_record() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'Subscription/provider history must be retained';
            END IF;
            IF TG_TABLE_NAME IN ('subscription_terms', 'usage_snapshots', 'trial_grants',
                                 'subscription_events', 'provider_operation_events') THEN
                RAISE EXCEPTION 'Subscription/provider history is immutable';
            END IF;
            IF NEW.id IS DISTINCT FROM OLD.id OR NEW.created_at IS DISTINCT FROM OLD.created_at
THEN
                RAISE EXCEPTION 'Record identity is immutable';
            END IF;
            CASE TG_TABLE_NAME
            WHEN 'provider_connections' THEN
                IF NEW.provider_type IS DISTINCT FROM OLD.provider_type THEN
                    RAISE EXCEPTION 'Provider type is immutable';
                END IF;
            WHEN 'provider_groups' THEN
                IF NEW.provider_connection_id IS DISTINCT FROM OLD.provider_connection_id OR
                   NEW.external_id IS DISTINCT FROM OLD.external_id THEN
                    RAISE EXCEPTION 'Provider group target is immutable';
                END IF;
            WHEN 'product_provider_mappings' THEN
                IF NEW.product_version_id IS DISTINCT FROM OLD.product_version_id OR
                   NEW.provider_group_id IS DISTINCT FROM OLD.provider_group_id THEN
                    RAISE EXCEPTION 'Mapping target is immutable; publish a new mapping';
                END IF;
            WHEN 'trial_policies' THEN
                IF NEW.version_number <> OLD.version_number + 1 THEN
                    RAISE EXCEPTION 'Policy changes require the next version';
                END IF;
            WHEN 'provider_operations' THEN
                IF (to_jsonb(NEW) - ARRAY[
                       'status','started_at','completed_at','evidence_ref','error_code'])
                   IS DISTINCT FROM
                   (to_jsonb(OLD) - ARRAY[
                       'status','started_at','completed_at','evidence_ref','error_code']) THEN
                    RAISE EXCEPTION 'Provider operation intent is immutable';
                END IF;
                IF OLD.status IN ('succeeded', 'failed', 'refunded') AND NEW IS DISTINCT FROM
OLD THEN
                    RAISE EXCEPTION 'Completed provider operation is immutable';
                END IF;
                IF OLD.started_at IS NOT NULL AND
                   NEW.started_at IS DISTINCT FROM OLD.started_at THEN
                    RAISE EXCEPTION 'Operation start time is immutable';
                END IF;
                IF NEW.status IS DISTINCT FROM OLD.status AND NOT (
                    (OLD.status = 'pending' AND NEW.status = 'running') OR
                    (OLD.status = 'pending' AND NEW.status = 'refunded' AND EXISTS
                     (SELECT 1 FROM refund_cases WHERE order_id=NEW.business_key AND state IN
('BANK_PAYOUT_PENDING','COMPLETED'))) OR
                    (OLD.status = 'running' AND NEW.status IN
('succeeded','failed','uncertain')) OR
                    (OLD.status = 'uncertain' AND NEW.status IN ('succeeded','failed'))
                ) THEN
                    RAISE EXCEPTION 'Invalid provider operation transition';
                END IF;
                RETURN NEW;
            WHEN 'subscriptions' THEN
                IF NEW.confirmed_term_id IS DISTINCT FROM OLD.confirmed_term_id AND EXISTS (
                  SELECT 1 FROM renewal_rollbacks rb JOIN subscription_terms t ON
t.id=rb.term_id
                  JOIN refund_cases r ON r.order_id=t.source_ref
                  WHERE t.id=OLD.confirmed_term_id AND r.state IN
('BANK_PAYOUT_PENDING','COMPLETED')
                  AND NEW.confirmed_term_id=rb.previous_term_id AND
NEW.expiry_at=rb.previous_expiry_at
                  AND NEW.state IN (rb.previous_state,'expired')
                  AND
(to_jsonb(NEW)-ARRAY['confirmed_term_id','expiry_at','state','sync_status','updated_at'])
                    =
(to_jsonb(OLD)-ARRAY['confirmed_term_id','expiry_at','state','sync_status','updated_at'])
                ) THEN NEW.updated_at=statement_timestamp(); RETURN NEW; END IF;
                IF NEW.user_id IS DISTINCT FROM OLD.user_id OR NEW.kind IS DISTINCT FROM
OLD.kind OR
                   NEW.provider_connection_id IS DISTINCT FROM OLD.provider_connection_id OR
                   NEW.provider_group_id IS DISTINCT FROM OLD.provider_group_id OR
                   (OLD.provider_account_id IS NOT NULL AND
                    NEW.provider_account_id IS DISTINCT FROM OLD.provider_account_id) THEN
                    RAISE EXCEPTION 'Subscription identity and target are immutable';
                END IF;
                IF NEW.state IS DISTINCT FROM OLD.state AND NOT (
                    (OLD.state = 'provisioning' AND NEW.state IN ('on_hold','error')) OR
                    (OLD.state = 'on_hold' AND NEW.state IN ('active','disabled')) OR
                    (OLD.state = 'active' AND NEW.state IN ('expired','disabled')) OR
                    (OLD.state IN ('expired','error') AND NEW.state = 'disabled') OR
                    (OLD.state='disabled' AND NEW.state IN ('on_hold','active','expired') AND
EXISTS (SELECT 1 FROM provider_operations WHERE subscription_id=OLD.id AND
operation_type='enable' AND status IN ('running','uncertain')))
                ) THEN
                    RAISE EXCEPTION 'Invalid subscription state transition';
                END IF;
                IF OLD.activation_at IS NOT NULL AND
                   NEW.activation_at IS DISTINCT FROM OLD.activation_at THEN
                    RAISE EXCEPTION 'First activation time is immutable';
                END IF;
                IF OLD.state = 'on_hold' AND NEW.state = 'active' THEN
                    IF EXISTS(SELECT 1 FROM provider_bindings WHERE subscription_id=NEW.id) THEN
                        IF NOT EXISTS(SELECT 1 FROM provider_observations o
                            WHERE o.subscription_id=NEW.id AND o.external_id=NEW.provider_account_id
                            AND o.observed_traffic_at>=NEW.activation_at AND
o.expires_at=NEW.expiry_at
                            AND EXISTS(SELECT 1 FROM provider_polls p WHERE p.subscription_id=NEW.id
                                AND p.observed_activation_at=NEW.activation_at)
                            AND o.used_bytes>0 AND o.state='active') THEN
                            RAISE EXCEPTION 'Activation requires retained provider evidence';
                        END IF;
                    ELSIF NEW.expiry_at IS DISTINCT FROM NEW.activation_at + (
                        SELECT duration_seconds * interval '1 second' FROM subscription_terms
                        WHERE id=OLD.confirmed_term_id) THEN
                        RAISE EXCEPTION 'Activation must use immutable duration entitlement';
                    END IF;
                ELSIF NEW.expiry_at IS DISTINCT FROM OLD.expiry_at AND NOT (
                    OLD.state = 'active' AND NEW.state = 'active' AND
                    NEW.confirmed_term_id IS DISTINCT FROM OLD.confirmed_term_id AND
                    NEW.expiry_at = (SELECT intended_expiry_at FROM subscription_terms
                                    WHERE id = NEW.confirmed_term_id AND grant_kind = 'renewal')
                ) THEN
                    RAISE EXCEPTION 'Expiry changes require a new renewal term';
                END IF;
            ELSE
                RAISE EXCEPTION 'Unsupported mutable record';
            END CASE;
            NEW.updated_at = statement_timestamp();
            RETURN NEW;
        END $$"""


OLD_GUARD = """
CREATE OR REPLACE FUNCTION protect_phase2c_record() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'Subscription/provider history must be retained';
            END IF;
            IF TG_TABLE_NAME IN ('subscription_terms', 'usage_snapshots', 'trial_grants',
                                 'subscription_events', 'provider_operation_events') THEN
                RAISE EXCEPTION 'Subscription/provider history is immutable';
            END IF;
            IF NEW.id IS DISTINCT FROM OLD.id OR NEW.created_at IS DISTINCT FROM OLD.created_at
THEN
                RAISE EXCEPTION 'Record identity is immutable';
            END IF;
            CASE TG_TABLE_NAME
            WHEN 'provider_connections' THEN
                IF NEW.provider_type IS DISTINCT FROM OLD.provider_type THEN
                    RAISE EXCEPTION 'Provider type is immutable';
                END IF;
            WHEN 'provider_groups' THEN
                IF NEW.provider_connection_id IS DISTINCT FROM OLD.provider_connection_id OR
                   NEW.external_id IS DISTINCT FROM OLD.external_id THEN
                    RAISE EXCEPTION 'Provider group target is immutable';
                END IF;
            WHEN 'product_provider_mappings' THEN
                IF NEW.product_version_id IS DISTINCT FROM OLD.product_version_id OR
                   NEW.provider_group_id IS DISTINCT FROM OLD.provider_group_id THEN
                    RAISE EXCEPTION 'Mapping target is immutable; publish a new mapping';
                END IF;
            WHEN 'trial_policies' THEN
                IF NEW.version_number <> OLD.version_number + 1 THEN
                    RAISE EXCEPTION 'Policy changes require the next version';
                END IF;
            WHEN 'provider_operations' THEN
                IF (to_jsonb(NEW) - ARRAY[
                       'status','started_at','completed_at','evidence_ref','error_code'])
                   IS DISTINCT FROM
                   (to_jsonb(OLD) - ARRAY[
                       'status','started_at','completed_at','evidence_ref','error_code']) THEN
                    RAISE EXCEPTION 'Provider operation intent is immutable';
                END IF;
                IF OLD.status IN ('succeeded', 'failed', 'refunded') AND NEW IS DISTINCT FROM
OLD THEN
                    RAISE EXCEPTION 'Completed provider operation is immutable';
                END IF;
                IF OLD.started_at IS NOT NULL AND
                   NEW.started_at IS DISTINCT FROM OLD.started_at THEN
                    RAISE EXCEPTION 'Operation start time is immutable';
                END IF;
                IF NEW.status IS DISTINCT FROM OLD.status AND NOT (
                    (OLD.status = 'pending' AND NEW.status = 'running') OR
                    (OLD.status = 'pending' AND NEW.status = 'refunded' AND EXISTS
                     (SELECT 1 FROM refund_cases WHERE order_id=NEW.business_key AND state IN
('BANK_PAYOUT_PENDING','COMPLETED'))) OR
                    (OLD.status = 'running' AND NEW.status IN
('succeeded','failed','uncertain')) OR
                    (OLD.status = 'uncertain' AND NEW.status IN ('succeeded','failed'))
                ) THEN
                    RAISE EXCEPTION 'Invalid provider operation transition';
                END IF;
                RETURN NEW;
            WHEN 'subscriptions' THEN
                IF NEW.confirmed_term_id IS DISTINCT FROM OLD.confirmed_term_id AND EXISTS (
                  SELECT 1 FROM renewal_rollbacks rb JOIN subscription_terms t ON
t.id=rb.term_id
                  JOIN refund_cases r ON r.order_id=t.source_ref
                  WHERE t.id=OLD.confirmed_term_id AND r.state IN
('BANK_PAYOUT_PENDING','COMPLETED')
                  AND NEW.confirmed_term_id=rb.previous_term_id AND
NEW.expiry_at=rb.previous_expiry_at
                  AND NEW.state IN (rb.previous_state,'expired')
                  AND
(to_jsonb(NEW)-ARRAY['confirmed_term_id','expiry_at','state','sync_status','updated_at'])
                    =
(to_jsonb(OLD)-ARRAY['confirmed_term_id','expiry_at','state','sync_status','updated_at'])
                ) THEN NEW.updated_at=statement_timestamp(); RETURN NEW; END IF;
                IF NEW.user_id IS DISTINCT FROM OLD.user_id OR NEW.kind IS DISTINCT FROM
OLD.kind OR
                   NEW.provider_connection_id IS DISTINCT FROM OLD.provider_connection_id OR
                   NEW.provider_group_id IS DISTINCT FROM OLD.provider_group_id OR
                   (OLD.provider_account_id IS NOT NULL AND
                    NEW.provider_account_id IS DISTINCT FROM OLD.provider_account_id) THEN
                    RAISE EXCEPTION 'Subscription identity and target are immutable';
                END IF;
                IF NEW.state IS DISTINCT FROM OLD.state AND NOT (
                    (OLD.state = 'provisioning' AND NEW.state IN ('on_hold','error')) OR
                    (OLD.state = 'on_hold' AND NEW.state IN ('active','disabled')) OR
                    (OLD.state = 'active' AND NEW.state IN ('expired','disabled')) OR
                    (OLD.state IN ('expired','error') AND NEW.state = 'disabled')
                ) THEN
                    RAISE EXCEPTION 'Invalid subscription state transition';
                END IF;
                IF OLD.activation_at IS NOT NULL AND
                   NEW.activation_at IS DISTINCT FROM OLD.activation_at THEN
                    RAISE EXCEPTION 'First activation time is immutable';
                END IF;
                IF OLD.state = 'on_hold' AND NEW.state = 'active' THEN
                    IF NEW.expiry_at IS DISTINCT FROM NEW.activation_at + (
                        SELECT duration_days * interval '24 hours' FROM subscription_terms
                        WHERE id = OLD.confirmed_term_id
                    ) THEN
                        RAISE EXCEPTION 'Activation must use immutable duration entitlement';
                    END IF;
                ELSIF NEW.expiry_at IS DISTINCT FROM OLD.expiry_at AND NOT (
                    OLD.state = 'active' AND NEW.state = 'active' AND
                    NEW.confirmed_term_id IS DISTINCT FROM OLD.confirmed_term_id AND
                    NEW.expiry_at = (SELECT intended_expiry_at FROM subscription_terms
                                    WHERE id = NEW.confirmed_term_id AND grant_kind = 'renewal')
                ) THEN
                    RAISE EXCEPTION 'Expiry changes require a new renewal term';
                END IF;
            ELSE
                RAISE EXCEPTION 'Unsupported mutable record';
            END CASE;
            NEW.updated_at = statement_timestamp();
            RETURN NEW;
        END $$"""


GIFT = """CREATE OR REPLACE FUNCTION guard_gift_fulfillment() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE source uuid; sid uuid; o service_orders;
BEGIN
 PERFORM pg_advisory_xact_lock(830009);
 IF TG_TABLE_NAME='subscription_terms' THEN source:=NEW.source_ref; sid:=NEW.subscription_id;
 ELSE source:=NEW.business_key; sid:=NEW.subscription_id;
  IF NEW.status IN ('failed','refunded') THEN RETURN NEW; END IF;
 END IF;
 SELECT s.* INTO o FROM service_orders s JOIN gift_confirmations g ON g.order_id=s.id
 WHERE s.id=source;
 IF o.id IS NULL THEN RETURN NEW; END IF;
 IF o.status!='paid' OR NOT EXISTS(SELECT 1 FROM subscriptions WHERE id=sid
    AND user_id=o.beneficiary_user_id AND kind='paid') OR
    (o.kind='renewal' AND o.target_subscription_id!=sid) OR
    NOT EXISTS(SELECT 1 FROM users WHERE id=o.beneficiary_user_id AND is_active) OR
    EXISTS(SELECT 1 FROM customer_blocks WHERE user_id=o.beneficiary_user_id AND blocked)
 THEN RAISE EXCEPTION 'Gift beneficiary fulfillment fence'; END IF;
 IF TG_TABLE_NAME='subscription_terms' THEN
  IF NEW.product_version_id IS DISTINCT FROM o.product_version_id OR
     NEW.traffic_bytes!=o.traffic_bytes OR NEW.duration_seconds!=o.duration_days::bigint*86400 OR
     (o.kind='purchase' AND NEW.grant_kind!='initial') OR
     (o.kind='renewal' AND NEW.grant_kind!='renewal')
  THEN RAISE EXCEPTION 'Gift fulfillment must preserve order snapshot'; END IF;
 END IF;
 RETURN NEW;
END $$;
"""


OLD_GIFT = """
CREATE OR REPLACE FUNCTION guard_gift_fulfillment() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE source uuid; sid uuid; o service_orders;
BEGIN
 PERFORM pg_advisory_xact_lock(830009);
 IF TG_TABLE_NAME='subscription_terms' THEN source:=NEW.source_ref; sid:=NEW.subscription_id;
 ELSE source:=NEW.business_key; sid:=NEW.subscription_id;
  IF NEW.status IN ('failed','refunded') THEN RETURN NEW; END IF;
 END IF;
 SELECT s.* INTO o FROM service_orders s JOIN gift_confirmations g ON g.order_id=s.id
 WHERE s.id=source;
 IF o.id IS NULL THEN RETURN NEW; END IF;
 IF o.status!='paid' OR NOT EXISTS(SELECT 1 FROM subscriptions WHERE id=sid
    AND user_id=o.beneficiary_user_id AND kind='paid') OR
    (o.kind='renewal' AND o.target_subscription_id!=sid) OR
    NOT EXISTS(SELECT 1 FROM users WHERE id=o.beneficiary_user_id AND is_active) OR
    EXISTS(SELECT 1 FROM customer_blocks WHERE user_id=o.beneficiary_user_id AND blocked)
 THEN RAISE EXCEPTION 'Gift beneficiary fulfillment fence'; END IF;
 IF TG_TABLE_NAME='subscription_terms' THEN
  IF NEW.product_version_id IS DISTINCT FROM o.product_version_id OR
     NEW.traffic_bytes!=o.traffic_bytes OR NEW.duration_days!=o.duration_days OR
     (o.kind='purchase' AND NEW.grant_kind!='initial') OR
     (o.kind='renewal' AND NEW.grant_kind!='renewal')
  THEN RAISE EXCEPTION 'Gift fulfillment must preserve order snapshot'; END IF;
 END IF;
 RETURN NEW;
END $$;
"""


STOCK = """
CREATE OR REPLACE FUNCTION guard_d4_stock() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE p uuid; held bigint; sold bigint;
BEGIN
    p := COALESCE(NEW.product_id, OLD.product_id);
    PERFORM 1 FROM product_inventory WHERE product_id=p FOR UPDATE;
    SELECT COALESCE(sum(units) FILTER (WHERE state='reserved'),0),
           COALESCE(sum(units) FILTER (WHERE state='consumed'),0)
      INTO held,sold FROM inventory_reservations WHERE product_id=p;
    held := held + COALESCE((SELECT sum(units) FROM manual_services WHERE product_id=p AND
inventory_state='reserved'),0);
    sold := sold + COALESCE((SELECT sum(units) FROM manual_services WHERE product_id=p AND
inventory_state='consumed'),0);
    IF EXISTS(SELECT 1 FROM product_inventory WHERE product_id=p
              AND (reserved<>held OR consumed<>sold OR available+reserved+consumed <>
                  (SELECT COALESCE(sum(added),0) FROM inventory_events WHERE product_id=p))) THEN
        RAISE EXCEPTION 'Inventory reservation totals must agree';
    END IF;
    RETURN NULL;
END $$;
"""


OLD_STOCK = """
CREATE OR REPLACE FUNCTION guard_d4_stock() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE p uuid; held bigint; sold bigint;
BEGIN
    p := COALESCE(NEW.product_id, OLD.product_id);
    PERFORM 1 FROM product_inventory WHERE product_id=p FOR UPDATE;
    SELECT COALESCE(sum(units) FILTER (WHERE state='reserved'),0),
           COALESCE(sum(units) FILTER (WHERE state='consumed'),0)
      INTO held,sold FROM inventory_reservations WHERE product_id=p;
    IF EXISTS(SELECT 1 FROM product_inventory WHERE product_id=p
              AND (reserved<>held OR consumed<>sold OR available+reserved+consumed <>
                  (SELECT COALESCE(sum(added),0) FROM inventory_events WHERE product_id=p))) THEN
        RAISE EXCEPTION 'Inventory reservation totals must agree';
    END IF;
    RETURN NULL;
END $$;
"""


EXTRA = """
CREATE CONSTRAINT TRIGGER check_e2_manual_stock AFTER INSERT OR UPDATE OR DELETE ON manual_services
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION guard_d4_stock();
CREATE FUNCTION guard_e2_manual() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Manual service history retained'; END IF;
 IF TG_OP='UPDATE' THEN
  IF (to_jsonb(NEW)-'inventory_state') IS DISTINCT FROM (to_jsonb(OLD)-'inventory_state')
     OR OLD.inventory_state<>'reserved' OR NEW.inventory_state NOT IN ('consumed','released')
  THEN RAISE EXCEPTION 'Manual service intent and final inventory immutable'; END IF;
  IF NOT EXISTS(SELECT 1 FROM provider_operations WHERE subscription_id=NEW.subscription_id
      AND operation_type='provision' AND ((status='succeeded' AND NEW.inventory_state='consumed')
        OR (status='failed' AND NEW.inventory_state='released')))
  THEN RAISE EXCEPTION 'Manual stock requires confirmed provider outcome'; END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER guard_e2_manual BEFORE UPDATE OR DELETE ON manual_services
FOR EACH ROW EXECUTE FUNCTION guard_e2_manual();
"""

AUDIT = (
    "action IN ('owner.initialized', 'admin.created', 'admin.updated', "
    "'admin.roles_changed', 'role.created', 'role.permissions_changed', "
    "'user.updated', 'session.created', 'session.logged_out', "
    "'session.revoked', 'category.created', 'category.updated', "
    "'product.created', 'product.updated', 'version.published', "
    "'version.selected', 'provider.created', 'provider.updated', "
    "'group.created', 'group.updated', 'mapping.created', 'mapping.updated', "
    "'trial_policy.created', 'trial_policy.updated', 'trial.issued', "
    "'subscription.disable_requested', 'order.created', 'order.funded', "
    "'order.cancelled', 'order.invalidated', 'bank.saved', "
    "'destination.saved', 'payment_policy.published', 'attempt.created', "
    "'attempt.expired', 'attempt.cancelled', 'receipt.submitted', "
    "'late_claim.created', 'sms.configured', 'parser.configured', "
    "'review.decided', 'parser.suspended', 'promotion.configured', "
    "'customer.controlled', 'customer.configured', 'broadcast.created', "
    "'order.discounted', 'refund.configured', 'refund.reviewed', "
    "'refund.paid', 'refund.card_read', 'refund.created', 'gift.confirmed', "
    "'inventory.configured', 'renewal.configured', 'profile.saved', "
    "'test_offer.saved', 'test_offer.reset', 'provider.groups_refreshed', "
    "'subscription.manual_created', 'subscription.enable_requested', "
    "'provider.test_on_hold', 'provider.test_deleted')"
)
OLD_AUDIT = (
    "action IN ('owner.initialized', 'admin.created', 'admin.updated', "
    "'admin.roles_changed', 'role.created', 'role.permissions_changed', "
    "'user.updated', 'session.created', 'session.logged_out', "
    "'session.revoked', 'category.created', 'category.updated', "
    "'product.created', 'product.updated', 'version.published', "
    "'version.selected', 'provider.created', 'provider.updated', "
    "'group.created', 'group.updated', 'mapping.created', 'mapping.updated', "
    "'trial_policy.created', 'trial_policy.updated', 'trial.issued', "
    "'subscription.disable_requested', 'order.created', 'order.funded', "
    "'order.cancelled', 'order.invalidated', 'bank.saved', "
    "'destination.saved', 'payment_policy.published', 'attempt.created', "
    "'attempt.expired', 'attempt.cancelled', 'receipt.submitted', "
    "'late_claim.created', 'sms.configured', 'parser.configured', "
    "'review.decided', 'parser.suspended', 'promotion.configured', "
    "'customer.controlled', 'customer.configured', 'broadcast.created', "
    "'order.discounted', 'refund.configured', 'refund.reviewed', "
    "'refund.paid', 'refund.card_read', 'refund.created', 'gift.confirmed', "
    "'inventory.configured', 'renewal.configured', 'profile.saved', "
    "'test_offer.saved', 'test_offer.reset') "
)
