"""Gift confirmation history, cash-only funding and beneficiary fulfillment fences."""

import sqlalchemy as sa
from alembic import op

revision = "0012_gift_flows"
down_revision = "0011_refunds_reversals"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "telegram_identities", sa.Column("username_verified_at", sa.DateTime(timezone=True))
    )
    op.create_table(
        "gift_confirmations",
        sa.Column("order_id", sa.Uuid(), sa.ForeignKey("service_orders.id"), primary_key=True),
        sa.Column("recipient_telegram_id", sa.BigInteger(), nullable=False),
        sa.Column("recipient_username", sa.String(32)),
        sa.Column("sender_telegram_id", sa.BigInteger(), nullable=False),
        sa.Column("sender_username", sa.String(32)),
        sa.Column("method", sa.String(16), nullable=False),
        sa.Column("locator_version", sa.Uuid()),
        sa.Column(
            "confirmed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "recipient_telegram_id > 0 AND sender_telegram_id > 0", name="ck_gift_ids"
        ),
        sa.CheckConstraint(
            "method IN ('telegram_id','username','current_link')", name="ck_gift_method"
        ),
        sa.CheckConstraint(
            "(method = 'current_link') = (locator_version IS NOT NULL)", name="ck_gift_locator"
        ),
    )
    for name, expression in CHECKS.items():
        op.drop_constraint(name, "admin_audit_logs", type_="check")
        op.create_check_constraint(name, "admin_audit_logs", expression)
    op.execute("INSERT INTO permissions(key) VALUES ('gifts.read') ON CONFLICT DO NOTHING")
    op.execute(GUARDS)


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT 1 FROM gift_confirmations) OR
        EXISTS(SELECT 1 FROM admin_audit_logs WHERE action='gift.confirmed') THEN
        RAISE EXCEPTION 'Gift history requires archive/recovery; downgrade is disposable-only';
        END IF; END $$""")
    for table, trigger in [
        ("gift_confirmations", "gift_confirmation_immutable"),
        ("gift_confirmations", "gift_confirmation_guard"),
        ("service_orders", "gift_order_confirmation"),
        ("order_funding", "gift_funding_guard"),
        ("wallet_holds", "gift_hold_guard"),
        ("subscription_terms", "gift_term_fence"),
        ("provider_operations", "gift_operation_fence"),
        ("subscriptions", "gift_application_fence"),
    ]:
        op.execute(f"DROP TRIGGER {trigger} ON {table}")
    for function in [
        "guard_gift_confirmation",
        "require_gift_confirmation",
        "guard_gift_funding",
        "guard_gift_fulfillment",
        "guard_gift_application",
    ]:
        op.execute(f"DROP FUNCTION {function}()")
    for name, expression in PREVIOUS_CHECKS.items():
        op.drop_constraint(name, "admin_audit_logs", type_="check")
        op.create_check_constraint(name, "admin_audit_logs", expression)
    op.execute("DELETE FROM role_permissions WHERE permission_key='gifts.read'")
    op.execute("DELETE FROM permissions WHERE key='gifts.read'")
    op.drop_table("gift_confirmations")
    op.drop_column("telegram_identities", "username_verified_at")


PREVIOUS_CHECKS = {
    "ck_admin_audit_action": (
        "action IN ('owner.initialized', 'admin.created', 'admin.updated', "
        "'admin.roles_changed', 'role.created', 'role.permissions_changed', "
        "'user.updated', 'session.created', 'session.logged_out', 'session.revoked', "
        "'category.created', 'category.updated', 'product.created', 'product.updated', "
        "'version.published', 'version.selected', 'provider.created', 'provider.updated',"
        " 'group.created', 'group.updated', 'mapping.created', 'mapping.updated', "
        "'trial_policy.created', 'trial_policy.updated', 'trial.issued', "
        "'subscription.disable_requested', 'order.created', 'order.funded', "
        "'order.cancelled', 'order.invalidated', 'bank.saved', 'destination.saved', "
        "'payment_policy.published', 'attempt.created', 'attempt.expired', "
        "'attempt.cancelled', 'receipt.submitted', 'late_claim.created', "
        "'sms.configured', 'parser.configured', 'review.decided', 'parser.suspended', "
        "'promotion.configured', 'customer.controlled', 'customer.configured', "
        "'broadcast.created', 'order.discounted', 'refund.configured', 'refund.reviewed',"
        " 'refund.paid', 'refund.card_read', 'refund.created')"
    ),
    "ck_audit_actor": (
        "(actor_admin_id IS NOT NULL AND actor_user_id IS NULL) OR (actor_admin_id IS "
        "NULL AND actor_user_id IS NOT NULL AND ((action IN "
        "('order.discounted','order.created','order.funded','order.cancelled','order.invalidated')"
        " AND target_type = 'order') OR (action IN "
        "('attempt.created','attempt.expired','attempt.cancelled') AND target_type = "
        "'attempt') OR (action = 'receipt.submitted' AND target_type = 'receipt') OR "
        "(action = 'late_claim.created' AND target_type = 'late_claim'))) OR "
        "(actor_admin_id IS NULL AND actor_user_id IS NULL AND action = "
        "'parser.suspended' AND target_type = 'bank_parser')"
    ),
}

CHECKS = {
    "ck_admin_audit_action": (
        "action IN ('owner.initialized', 'admin.created', 'admin.updated', "
        "'admin.roles_changed', 'role.created', 'role.permissions_changed', "
        "'user.updated', 'session.created', 'session.logged_out', 'session.revoked', "
        "'category.created', 'category.updated', 'product.created', 'product.updated', "
        "'version.published', 'version.selected', 'provider.created', 'provider.updated',"
        " 'group.created', 'group.updated', 'mapping.created', 'mapping.updated', "
        "'trial_policy.created', 'trial_policy.updated', 'trial.issued', "
        "'subscription.disable_requested', 'order.created', 'order.funded', "
        "'order.cancelled', 'order.invalidated', 'bank.saved', 'destination.saved', "
        "'payment_policy.published', 'attempt.created', 'attempt.expired', "
        "'attempt.cancelled', 'receipt.submitted', 'late_claim.created', "
        "'sms.configured', 'parser.configured', 'review.decided', 'parser.suspended', "
        "'promotion.configured', 'customer.controlled', 'customer.configured', "
        "'broadcast.created', 'order.discounted', 'refund.configured', 'refund.reviewed',"
        " 'refund.paid', 'refund.card_read', 'refund.created', 'gift.confirmed')"
    ),
    "ck_audit_actor": (
        "(actor_admin_id IS NOT NULL AND actor_user_id IS NULL) OR (actor_admin_id IS "
        "NULL AND actor_user_id IS NOT NULL AND ((action IN "
        "('gift.confirmed','order.discounted','order.created','order.funded','order.cancelled','order.invalidated')"
        " AND target_type = 'order') OR (action IN "
        "('attempt.created','attempt.expired','attempt.cancelled') AND target_type = "
        "'attempt') OR (action = 'receipt.submitted' AND target_type = 'receipt') OR "
        "(action = 'late_claim.created' AND target_type = 'late_claim'))) OR "
        "(actor_admin_id IS NULL AND actor_user_id IS NULL AND action = "
        "'parser.suspended' AND target_type = 'bank_parser')"
    ),
}

GUARDS = """
CREATE FUNCTION guard_gift_confirmation() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE o service_orders;
BEGIN
 PERFORM pg_advisory_xact_lock(830009);
 SELECT * INTO o FROM service_orders WHERE id=NEW.order_id;
 IF o.purchaser_user_id=o.beneficiary_user_id OR
    (o.kind='renewal') != (NEW.method='current_link') OR
    NOT EXISTS(SELECT 1 FROM telegram_identities t JOIN users u ON u.id=t.user_id
      WHERE t.user_id=o.beneficiary_user_id AND u.is_active
       AND t.telegram_id=NEW.recipient_telegram_id
       AND t.username IS NOT DISTINCT FROM NEW.recipient_username) OR
    NOT EXISTS(SELECT 1 FROM telegram_identities WHERE user_id=o.purchaser_user_id
      AND telegram_id=NEW.sender_telegram_id
      AND username IS NOT DISTINCT FROM NEW.sender_username) OR
    EXISTS(SELECT 1 FROM customer_blocks WHERE user_id=o.beneficiary_user_id AND blocked)
 THEN RAISE EXCEPTION 'Gift confirmation must match eligible verified identities'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER gift_confirmation_guard BEFORE INSERT ON gift_confirmations
FOR EACH ROW EXECUTE FUNCTION guard_gift_confirmation();
CREATE TRIGGER gift_confirmation_immutable BEFORE UPDATE OR DELETE ON gift_confirmations
FOR EACH ROW EXECUTE FUNCTION flexvpn_reject_audit_mutation();
CREATE FUNCTION require_gift_confirmation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.purchaser_user_id!=NEW.beneficiary_user_id AND
    NOT EXISTS(SELECT 1 FROM gift_confirmations WHERE order_id=NEW.id)
 THEN RAISE EXCEPTION 'Gift recipient confirmation required'; END IF;
 RETURN NEW;
END $$;
CREATE CONSTRAINT TRIGGER gift_order_confirmation AFTER INSERT ON service_orders
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION require_gift_confirmation();
CREATE FUNCTION guard_gift_funding() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF EXISTS(SELECT 1 FROM service_orders WHERE id=NEW.order_id
           AND purchaser_user_id!=beneficiary_user_id) THEN
  IF TG_TABLE_NAME='order_funding' THEN
   IF NEW.mode='bonus' OR NEW.promotional_contribution_rial!=0 THEN
    RAISE EXCEPTION 'Gift funding cannot consume promotional credit'; END IF;
  ELSE
   IF NEW.source='promotional' THEN
    RAISE EXCEPTION 'Gift funding cannot consume promotional credit'; END IF;
  END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER gift_funding_guard BEFORE INSERT ON order_funding
FOR EACH ROW EXECUTE FUNCTION guard_gift_funding();
CREATE TRIGGER gift_hold_guard BEFORE INSERT ON wallet_holds
FOR EACH ROW EXECUTE FUNCTION guard_gift_funding();
CREATE FUNCTION guard_gift_fulfillment() RETURNS trigger LANGUAGE plpgsql AS $$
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
CREATE TRIGGER gift_term_fence BEFORE INSERT ON subscription_terms
FOR EACH ROW EXECUTE FUNCTION guard_gift_fulfillment();
CREATE TRIGGER gift_operation_fence BEFORE INSERT OR UPDATE ON provider_operations
FOR EACH ROW EXECUTE FUNCTION guard_gift_fulfillment();
CREATE FUNCTION guard_gift_application() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 PERFORM pg_advisory_xact_lock(830009);
 IF NEW.confirmed_term_id IS DISTINCT FROM OLD.confirmed_term_id AND
    EXISTS(SELECT 1 FROM subscription_terms t JOIN gift_confirmations g ON g.order_id=t.source_ref
           WHERE t.id=NEW.confirmed_term_id) AND
    NOT EXISTS(SELECT 1 FROM renewal_rollbacks rb JOIN subscription_terms t ON t.id=rb.term_id
      JOIN refund_cases r ON r.order_id=t.source_ref WHERE rb.term_id=OLD.confirmed_term_id
      AND rb.previous_term_id=NEW.confirmed_term_id AND r.subscription_id=NEW.id
      AND r.state IN ('COMPLETED','BANK_PAYOUT_PENDING')) AND
    (NOT EXISTS(SELECT 1 FROM users WHERE id=NEW.user_id AND is_active) OR
     EXISTS(SELECT 1 FROM customer_blocks WHERE user_id=NEW.user_id AND blocked))
 THEN RAISE EXCEPTION 'Gift beneficiary application fence'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER gift_application_fence BEFORE UPDATE ON subscriptions
FOR EACH ROW EXECUTE FUNCTION guard_gift_application();
"""
