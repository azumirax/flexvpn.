"""Phase 6: wallet top-up, top-up bonus, wallet transfers, checkout acknowledgment and
payment-support handoff.

Top-up attempts reuse the existing payment attempt/reservation/receipt/review pipeline: an
attempt targets exactly one service order OR one wallet top-up, and the database guards are
extended (not replaced) so a top-up is credited at most once, only from a verified bank
payment, and its frozen bonus becomes exactly one promotional grant.
"""

import importlib
from datetime import datetime

import sqlalchemy as sa
from alembic import op

revision = "0024_phase6_customer_wallet"
down_revision = "0023_phase5_b3_management"
branch_labels = None
depends_on = None

_previous = importlib.import_module("flexvpn.migrations.versions.0023_phase5_b3_management")

ACTIONS = [*_previous.ACTIONS, *_previous.NEW_ACTIONS]
NEW_ACTIONS = ["topup.created", "topup.cancelled", "transfer.created"]
TARGETS = [*_previous.TARGETS, *_previous.NEW_TARGETS]
NEW_TARGETS = ["wallet_topup", "wallet_transfer"]
OLD_ACTOR = importlib.import_module("flexvpn.migrations.versions.0012_gift_flows").CHECKS[
    "ck_audit_actor"
]
# Customers are the actors of their own top-up and transfer requests.
ACTOR = OLD_ACTOR.replace(
    "(action = 'late_claim.created' AND target_type = 'late_claim')))",
    "(action = 'late_claim.created' AND target_type = 'late_claim') OR (action IN "
    "('topup.created','topup.cancelled') AND target_type = 'wallet_topup') OR "
    "(action = 'transfer.created' AND target_type = 'wallet_transfer')))",
)
assert ACTOR != OLD_ACTOR
OLD_KINDS = _previous.KINDS
KINDS = (
    "kind IN ('channels','guides','support','notifications','maintenance','content',"
    "'wallet','checkout')"
)
OLD_PURPOSE = "purpose IN ('ORDER','CASH_WALLET') AND provenance IN ('AUTO','MANUAL')"
PURPOSE = "purpose IN ('ORDER','CASH_WALLET','TOPUP') AND provenance IN ('AUTO','MANUAL')"
OLD_PROMO = "source IN ('manual','campaign','compensation','ledger','legacy')"
PROMO = "source IN ('manual','campaign','compensation','ledger','legacy','topup_bonus')"
# Registered only; the installed owner holds it through "*".
PERMISSIONS = ("wallet_settings.manage",)

PREVIOUS_VALIDATE = r"""CREATE OR REPLACE FUNCTION validate_payment_insert()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
DECLARE a payment_attempts; p payment_policy_versions; o service_orders; d bank_destinations;
        f stored_files; c late_payment_claims; b banks;
BEGIN
    IF TG_TABLE_NAME='payment_attempts' THEN
        SELECT * INTO o FROM service_orders WHERE id=NEW.order_id FOR UPDATE;
        SELECT * INTO p FROM payment_policy_versions WHERE id=NEW.policy_version_id;
        SELECT * INTO d FROM bank_destinations WHERE id=NEW.destination_id FOR SHARE;
        SELECT * INTO b FROM banks WHERE id=d.bank_id FOR SHARE;
        IF o.status IS DISTINCT FROM 'reserved' OR NOT d.is_active OR NOT d.payment_eligible
           OR NOT b.is_active OR NOT p.is_current OR NEW.status != 'awaiting_evidence'
           OR NEW.closed_at IS NOT NULL OR NEW.evidence_submitted_at IS NOT NULL
           OR NEW.bank_name IS DISTINCT FROM b.name
           OR NEW.bank_icon_asset_id IS DISTINCT FROM b.icon_asset_id
           OR NEW.destination_kind IS DISTINCT FROM d.kind
           OR NEW.base_remainder_rial IS DISTINCT FROM
              (SELECT bank_base_remainder_rial FROM order_funding WHERE order_id=NEW.order_id)
           OR NEW.uplift_rial < p.initial_uplift_rial OR NEW.uplift_rial > p.max_uplift_rial
           OR (NEW.uplift_rial-p.initial_uplift_rial) % p.step_rial != 0
           OR NEW.deadline IS DISTINCT FROM NEW.created_at + make_interval(secs=>p.window_seconds)
           OR NEW.deadline <= clock_timestamp() THEN
            RAISE EXCEPTION 'Invalid payment quote or policy';
        END IF;
    ELSIF TG_TABLE_NAME='amount_reservations' THEN
        SELECT * INTO a FROM payment_attempts WHERE id=NEW.attempt_id FOR UPDATE;
        IF NEW.status!='held' OR a.status NOT IN ('awaiting_evidence','evidence_submitted') THEN
            RAISE EXCEPTION 'Reservation requires an open attempt';
        END IF;
    ELSIF TG_TABLE_NAME IN ('late_payment_claims','payment_receipts') THEN
        SELECT * INTO a FROM payment_attempts WHERE id=NEW.attempt_id FOR UPDATE;
        SELECT * INTO o FROM service_orders WHERE id=a.order_id;
        IF TG_TABLE_NAME='late_payment_claims' THEN
            IF a.status IS DISTINCT FROM 'expired' OR NEW.claimant_user_id!=o.purchaser_user_id
        OR clock_timestamp() >= a.deadline + make_interval(secs=>(SELECT late_window_seconds
        FROM payment_policy_versions WHERE id=a.policy_version_id)) THEN
                RAISE EXCEPTION 'Late claim requires owned expired context';
            END IF;
        ELSE
            SELECT * INTO p FROM payment_policy_versions WHERE id=a.policy_version_id;
            SELECT * INTO f FROM stored_files WHERE id=NEW.file_id FOR SHARE;
            IF NEW.uploader_user_id!=o.purchaser_user_id OR f.status IS DISTINCT FROM 'stored'
               OR f.byte_size IS DISTINCT FROM NEW.byte_size
               OR f.checksum_sha256 IS DISTINCT FROM NEW.checksum_sha256
               OR f.content_type IS DISTINCT FROM NEW.content_type
               OR NEW.byte_size > p.receipt_max_bytes
               OR NOT p.receipt_content_types ? NEW.content_type THEN
                RAISE EXCEPTION 'Invalid receipt metadata';
            END IF;
            IF NEW.submission_type='normal' THEN
                IF clock_timestamp()>=a.deadline OR a.status NOT IN
                   ('awaiting_evidence','evidence_submitted') OR o.status!='reserved' THEN
                    RAISE EXCEPTION 'Normal window expired or closed';
                END IF;
            ELSE
                SELECT * INTO c FROM late_payment_claims WHERE id=NEW.late_claim_id;
                IF a.status IS DISTINCT FROM 'expired' OR c.attempt_id IS DISTINCT FROM a.id OR
        clock_timestamp() >= a.deadline + make_interval(secs=>p.late_window_seconds) OR EXISTS
        (SELECT 1 FROM payment_reviews WHERE attempt_id=a.id AND decision IS NOT NULL) THEN
                    RAISE EXCEPTION 'Late evidence requires original expired claim';
                END IF;
            END IF;
        END IF;
    END IF;
    RETURN NEW;
END $function$;
"""
PREVIOUS_SETTLEMENT = r"""CREATE OR REPLACE FUNCTION check_payment_settlement()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
DECLARE oid uuid; pid uuid; ord service_orders; pay accepted_payments; a payment_attempts;
        r payment_reviews; alloc payment_allocations; st order_settlements; hold wallet_holds;
        funding order_funding; expected_lines integer;
BEGIN
    IF TG_TABLE_NAME='accepted_payments' THEN pid:=NEW.id;
    ELSIF TG_TABLE_NAME IN
        ('payment_allocations','payment_receipt_consumptions','sms_evidence_consumptions') THEN
        pid:=NEW.payment_id;
    ELSIF TG_TABLE_NAME='service_orders' THEN oid:=NEW.id;
    ELSIF TG_TABLE_NAME IN ('order_settlements','wallet_holds','payment_attempts') THEN
        oid:=NEW.order_id;
    ELSIF TG_TABLE_NAME='payment_reviews' THEN
        SELECT * INTO r FROM payment_reviews WHERE id=NEW.id;
        SELECT id INTO pid FROM accepted_payments WHERE review_id=r.id;
        IF (r.decision IN ('ACCEPT','AUTO_ACCEPT','CASH_CREDIT')) IS TRUE AND pid IS NULL THEN
            RAISE EXCEPTION 'Financial decision requires accepted effect';
        END IF;
        IF r.decision='REJECT' AND pid IS NOT NULL THEN RAISE EXCEPTION 'Rejected evidence
        cannot pay'; END IF;
    END IF;
    IF pid IS NOT NULL THEN
        SELECT * INTO pay FROM accepted_payments WHERE id=pid;
        SELECT * INTO r FROM payment_reviews WHERE id=pay.review_id;
        SELECT * INTO a FROM payment_attempts WHERE id=r.attempt_id;
        SELECT * INTO ord FROM service_orders WHERE id=a.order_id;
        IF pay.destination_id!=a.destination_id OR pay.user_id!=ord.purchaser_user_id OR
           r.actual_amount_rial IS DISTINCT FROM pay.amount_rial OR
           r.actor_admin_id IS DISTINCT FROM pay.actor_admin_id OR
           r.decision IS DISTINCT FROM (CASE WHEN pay.purpose='CASH_WALLET' THEN 'CASH_CREDIT'
                WHEN pay.provenance='AUTO' THEN 'AUTO_ACCEPT' ELSE 'ACCEPT' END) OR
           NOT EXISTS (SELECT 1 FROM journal_entries WHERE id=pay.journal_entry_id AND
        status='posted') OR
           NOT EXISTS (SELECT 1 FROM payment_receipt_consumptions WHERE payment_id=pid) OR
           EXISTS (SELECT 1 FROM payment_receipt_consumptions c JOIN payment_receipts pr ON
        pr.id=c.receipt_id
                   WHERE c.payment_id=pid AND (pr.attempt_id!=a.id OR
        pr.checksum_sha256!=c.checksum_sha256)) THEN
            RAISE EXCEPTION 'Accepted payment requires coherent review, receipt and posted
        journal';
        END IF;
        IF EXISTS (SELECT 1 FROM sms_evidence_consumptions c JOIN sms_events ev ON
        ev.id=c.event_id
            WHERE c.payment_id=pid AND (ev.is_test OR ev.event_type!='sms:received' OR
                NOT EXISTS (SELECT 1 FROM review_sms_evidence re WHERE re.review_id=r.id AND
        re.event_id=ev.id))) THEN
            RAISE EXCEPTION 'Consumed bank evidence must be production and linked to its review';
        END IF;
        IF pay.sms_event_id IS NOT NULL AND
           NOT EXISTS (SELECT 1 FROM sms_evidence_consumptions WHERE event_id=pay.sms_event_id
        AND payment_id=pid) THEN
            RAISE EXCEPTION 'Accepted SMS must be financially claimed';
        END IF;
        IF pay.sms_event_id IS NOT NULL AND
           (NOT EXISTS (SELECT 1 FROM sms_events WHERE id=pay.sms_event_id AND NOT is_test AND
        event_type='sms:received') OR
            NOT EXISTS (SELECT 1 FROM review_sms_evidence WHERE review_id=r.id AND
        event_id=pay.sms_event_id)) THEN
            RAISE EXCEPTION 'Production linked bank evidence required';
        END IF;
        IF pay.provenance='AUTO' AND (pay.sms_event_id IS NULL OR
           NOT EXISTS (SELECT 1 FROM sms_processing WHERE event_id=pay.sms_event_id AND
        category='CREDIT'
                        AND amount_rial=pay.amount_rial AND destination_id=pay.destination_id) OR
           NOT EXISTS (SELECT 1 FROM payment_receipts WHERE attempt_id=a.id AND
        submission_type='normal' AND created_at<a.deadline)) THEN
            RAISE EXCEPTION 'Automatic acceptance requires corroborated credit and timely
        receipt';
        END IF;
        IF NOT EXISTS (SELECT 1 FROM journal_lines l JOIN ledger_accounts ac ON ac.id=l.account_id
             WHERE l.entry_id=pay.journal_entry_id AND l.side='debit' AND
        l.amount_rials=pay.amount_rial
             AND ac.code='bank.'||replace(pay.destination_id::text,'-','') AND
        ac.classification='asset') THEN
            RAISE EXCEPTION 'Accepted bank cash must be posted';
        END IF;
        IF pay.purpose='ORDER' THEN
            SELECT * INTO alloc FROM payment_allocations WHERE payment_id=pid;
            IF alloc.payment_id IS NULL OR alloc.attempt_id!=a.id OR alloc.order_id!=a.order_id OR
               alloc.bank_base_rial!=a.base_remainder_rial OR alloc.uplift_rial!=a.uplift_rial OR
               pay.amount_rial!=a.expected_amount_rial OR a.status!='accepted' THEN
                RAISE EXCEPTION 'Accepted allocation must match frozen exact quote';
            END IF;
            oid:=a.order_id;
        ELSE
            IF EXISTS (SELECT 1 FROM payment_allocations WHERE payment_id=pid) OR
               (SELECT count(*) FROM journal_lines WHERE entry_id=pay.journal_entry_id)!=2 OR
               NOT EXISTS (SELECT 1 FROM journal_lines l JOIN wallet_accounts w ON
        w.account_id=l.account_id
                   WHERE l.entry_id=pay.journal_entry_id AND w.user_id=pay.user_id AND
        w.source='cash'
                         AND l.side='credit' AND l.amount_rials=pay.amount_rial) THEN
                RAISE EXCEPTION 'Bank-to-wallet must credit only cash, without allocation';
            END IF;
        END IF;
    END IF;
    IF oid IS NOT NULL THEN
        SELECT * INTO ord FROM service_orders WHERE id=oid;
        SELECT * INTO st FROM order_settlements WHERE order_id=oid;
        SELECT * INTO funding FROM order_funding WHERE order_id=oid;
        IF (ord.status='paid') IS DISTINCT FROM (st.order_id IS NOT NULL) THEN
            RAISE EXCEPTION 'Paid order requires one settlement';
        END IF;
        IF EXISTS (SELECT 1 FROM payment_attempts pa WHERE pa.order_id=oid AND
        pa.status='accepted'
                   AND NOT EXISTS (SELECT 1 FROM payment_allocations al WHERE
        al.attempt_id=pa.id)) THEN
            RAISE EXCEPTION 'Accepted attempt requires allocation';
        END IF;
        IF st.order_id IS NOT NULL THEN
            IF NOT EXISTS (SELECT 1 FROM journal_entries WHERE id=st.journal_entry_id AND
        status='posted') OR
               NOT EXISTS (SELECT 1 FROM outbox_events WHERE
        event_type='order.fulfillment_requested'
                            AND aggregate_id=oid AND
        deduplication_key='order.fulfill.'||oid::text) OR
               (funding.bank_base_remainder_rial=0) IS DISTINCT FROM (st.payment_id IS NULL) OR
               (st.payment_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM payment_allocations al
                   JOIN accepted_payments ap ON ap.id=al.payment_id WHERE al.order_id=oid
                   AND ap.id=st.payment_id AND ap.journal_entry_id=st.journal_entry_id)) THEN
                RAISE EXCEPTION 'Settlement requires coherent journal, bank allocation and
        fulfillment intent';
            END IF;
            FOR hold IN SELECT * FROM wallet_holds WHERE order_id=oid LOOP
                IF hold.status!='consumed' OR hold.consumed_entry_id!=st.journal_entry_id OR
                   NOT EXISTS (SELECT 1 FROM journal_lines l JOIN wallet_accounts w ON
        w.account_id=l.account_id
                      WHERE l.entry_id=st.journal_entry_id AND w.user_id=hold.user_id AND
        w.source=hold.source
                        AND l.side='debit' AND l.amount_rials=hold.amount_rial) THEN
                    RAISE EXCEPTION 'Hold consumption must debit its frozen source exactly once';
                END IF;
            END LOOP;
            IF NOT EXISTS (SELECT 1 FROM journal_lines l JOIN ledger_accounts ac ON
        ac.id=l.account_id
                 WHERE l.entry_id=st.journal_entry_id AND l.side='credit' AND
        l.amount_rials=ord.selling_price_rial
                   AND ac.code='orders.awaiting_fulfillment' AND ac.classification='liability')
        THEN
                RAISE EXCEPTION 'Service base must remain separate from uplift';
            END IF;
            SELECT * INTO alloc FROM payment_allocations WHERE order_id=oid;
            IF alloc.uplift_rial>0 AND NOT EXISTS (SELECT 1 FROM journal_lines l JOIN
        ledger_accounts ac ON ac.id=l.account_id
                 WHERE l.entry_id=st.journal_entry_id AND l.side='credit' AND
        l.amount_rials=alloc.uplift_rial
                   AND ac.code='payments.matching_uplift' AND ac.classification='liability') THEN
                RAISE EXCEPTION 'Uplift must be recorded separately';
            END IF;
            IF ord.discount_amount_rial>0 AND NOT EXISTS(SELECT 1 FROM journal_lines l JOIN
ledger_accounts ac ON ac.id=l.account_id WHERE l.entry_id=st.journal_entry_id AND l.side='debit'
AND l.amount_rials=ord.discount_amount_rial AND ac.code='orders.discounts' AND
ac.classification='expense') THEN RAISE EXCEPTION 'Discount posting required'; END IF;
            expected_lines:=1+CASE WHEN ord.discount_amount_rial>0 THEN 1 ELSE 0 END+(SELECT
count(*) FROM wallet_holds WHERE order_id=oid)
                +CASE WHEN st.payment_id IS NULL THEN 0 ELSE 1 END
                +CASE WHEN alloc.uplift_rial>0 THEN 1 ELSE 0 END;
            IF (SELECT count(*) FROM journal_lines WHERE
        entry_id=st.journal_entry_id)!=expected_lines THEN
                RAISE EXCEPTION 'Unexpected settlement postings';
            END IF;
        END IF;
    END IF;
    RETURN NULL;
END $function$;
"""
VALIDATE = r"""
CREATE OR REPLACE FUNCTION validate_payment_insert() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE a payment_attempts; p payment_policy_versions; o service_orders; d bank_destinations;
        f stored_files; c late_payment_claims; b banks; t wallet_topups; buyer uuid;
        open_target boolean;
BEGIN
    IF TG_TABLE_NAME='payment_attempts' THEN
        SELECT * INTO p FROM payment_policy_versions WHERE id=NEW.policy_version_id;
        SELECT * INTO d FROM bank_destinations WHERE id=NEW.destination_id FOR SHARE;
        SELECT * INTO b FROM banks WHERE id=d.bank_id FOR SHARE;
        IF NEW.topup_id IS NOT NULL THEN
            -- A wallet top-up quotes exactly its requested amount, only while it is pending.
            SELECT * INTO t FROM wallet_topups WHERE id=NEW.topup_id FOR UPDATE;
            open_target := t.status IS NOT DISTINCT FROM 'pending'
                AND NEW.base_remainder_rial IS NOT DISTINCT FROM t.amount_rial;
        ELSE
            SELECT * INTO o FROM service_orders WHERE id=NEW.order_id FOR UPDATE;
            open_target := o.status IS NOT DISTINCT FROM 'reserved'
                AND NEW.base_remainder_rial IS NOT DISTINCT FROM
                    (SELECT bank_base_remainder_rial FROM order_funding
                     WHERE order_id=NEW.order_id);
        END IF;
        IF NOT open_target OR NOT d.is_active OR NOT d.payment_eligible
           OR NOT b.is_active OR NOT p.is_current OR NEW.status != 'awaiting_evidence'
           OR NEW.closed_at IS NOT NULL OR NEW.evidence_submitted_at IS NOT NULL
           OR NEW.bank_name IS DISTINCT FROM b.name
           OR NEW.bank_icon_asset_id IS DISTINCT FROM b.icon_asset_id
           OR NEW.destination_kind IS DISTINCT FROM d.kind
           OR NEW.uplift_rial < p.initial_uplift_rial OR NEW.uplift_rial > p.max_uplift_rial
           OR (NEW.uplift_rial-p.initial_uplift_rial) % p.step_rial != 0
           OR NEW.deadline IS DISTINCT FROM NEW.created_at + make_interval(secs=>p.window_seconds)
           OR NEW.deadline <= clock_timestamp() THEN
            RAISE EXCEPTION 'Invalid payment quote or policy';
        END IF;
    ELSIF TG_TABLE_NAME='amount_reservations' THEN
        SELECT * INTO a FROM payment_attempts WHERE id=NEW.attempt_id FOR UPDATE;
        IF NEW.status!='held' OR a.status NOT IN ('awaiting_evidence','evidence_submitted') THEN
            RAISE EXCEPTION 'Reservation requires an open attempt';
        END IF;
    ELSIF TG_TABLE_NAME IN ('late_payment_claims','payment_receipts') THEN
        SELECT * INTO a FROM payment_attempts WHERE id=NEW.attempt_id FOR UPDATE;
        IF a.topup_id IS NOT NULL THEN
            SELECT * INTO t FROM wallet_topups WHERE id=a.topup_id;
            buyer := t.user_id;
            open_target := t.status IS NOT DISTINCT FROM 'pending';
        ELSE
            SELECT * INTO o FROM service_orders WHERE id=a.order_id;
            buyer := o.purchaser_user_id;
            open_target := o.status IS NOT DISTINCT FROM 'reserved';
        END IF;
        IF TG_TABLE_NAME='late_payment_claims' THEN
            IF a.status IS DISTINCT FROM 'expired' OR NEW.claimant_user_id IS DISTINCT FROM buyer
        OR clock_timestamp() >= a.deadline + make_interval(secs=>(SELECT late_window_seconds
        FROM payment_policy_versions WHERE id=a.policy_version_id)) THEN
                RAISE EXCEPTION 'Late claim requires owned expired context';
            END IF;
        ELSE
            SELECT * INTO p FROM payment_policy_versions WHERE id=a.policy_version_id;
            SELECT * INTO f FROM stored_files WHERE id=NEW.file_id FOR SHARE;
            IF NEW.uploader_user_id IS DISTINCT FROM buyer OR f.status IS DISTINCT FROM 'stored'
               OR f.byte_size IS DISTINCT FROM NEW.byte_size
               OR f.checksum_sha256 IS DISTINCT FROM NEW.checksum_sha256
               OR f.content_type IS DISTINCT FROM NEW.content_type
               OR NEW.byte_size > p.receipt_max_bytes
               OR NOT p.receipt_content_types ? NEW.content_type THEN
                RAISE EXCEPTION 'Invalid receipt metadata';
            END IF;
            IF NEW.submission_type='normal' THEN
                IF clock_timestamp()>=a.deadline OR a.status NOT IN
                   ('awaiting_evidence','evidence_submitted') OR NOT open_target THEN
                    RAISE EXCEPTION 'Normal window expired or closed';
                END IF;
            ELSE
                SELECT * INTO c FROM late_payment_claims WHERE id=NEW.late_claim_id;
                IF a.status IS DISTINCT FROM 'expired' OR c.attempt_id IS DISTINCT FROM a.id OR
        clock_timestamp() >= a.deadline + make_interval(secs=>p.late_window_seconds) OR EXISTS
        (SELECT 1 FROM payment_reviews WHERE attempt_id=a.id AND decision IS NOT NULL) THEN
                    RAISE EXCEPTION 'Late evidence requires original expired claim';
                END IF;
            END IF;
        END IF;
    END IF;
    RETURN NEW;
END $$;
"""
SETTLEMENT = r"""CREATE OR REPLACE FUNCTION check_payment_settlement()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
DECLARE oid uuid; pid uuid; tid uuid; buyer uuid; t wallet_topups; ord service_orders;
        pay accepted_payments; a payment_attempts;
        r payment_reviews; alloc payment_allocations; st order_settlements; hold wallet_holds;
        funding order_funding; expected_lines integer;
BEGIN
    IF TG_TABLE_NAME='accepted_payments' THEN pid:=NEW.id;
    ELSIF TG_TABLE_NAME IN
        ('payment_allocations','payment_receipt_consumptions','sms_evidence_consumptions') THEN
        pid:=NEW.payment_id;
    ELSIF TG_TABLE_NAME='service_orders' THEN oid:=NEW.id;
    ELSIF TG_TABLE_NAME IN ('order_settlements','wallet_holds') THEN
        oid:=NEW.order_id;
    ELSIF TG_TABLE_NAME='payment_attempts' THEN
        oid:=NEW.order_id; tid:=NEW.topup_id;
    ELSIF TG_TABLE_NAME='wallet_topups' THEN
        tid:=NEW.id;
    ELSIF TG_TABLE_NAME='payment_reviews' THEN
        SELECT * INTO r FROM payment_reviews WHERE id=NEW.id;
        SELECT id INTO pid FROM accepted_payments WHERE review_id=r.id;
        IF (r.decision IN ('ACCEPT','AUTO_ACCEPT','CASH_CREDIT')) IS TRUE AND pid IS NULL THEN
            RAISE EXCEPTION 'Financial decision requires accepted effect';
        END IF;
        IF r.decision='REJECT' AND pid IS NOT NULL THEN RAISE EXCEPTION 'Rejected evidence
        cannot pay'; END IF;
    END IF;
    IF pid IS NOT NULL THEN
        SELECT * INTO pay FROM accepted_payments WHERE id=pid;
        SELECT * INTO r FROM payment_reviews WHERE id=pay.review_id;
        SELECT * INTO a FROM payment_attempts WHERE id=r.attempt_id;
        SELECT * INTO ord FROM service_orders WHERE id=a.order_id;
        SELECT * INTO t FROM wallet_topups WHERE id=a.topup_id;
        buyer := coalesce(ord.purchaser_user_id, t.user_id);
        IF pay.destination_id!=a.destination_id OR pay.user_id IS DISTINCT FROM buyer OR
           r.actual_amount_rial IS DISTINCT FROM pay.amount_rial OR
           r.actor_admin_id IS DISTINCT FROM pay.actor_admin_id OR
           r.decision IS DISTINCT FROM (CASE WHEN pay.purpose='CASH_WALLET' THEN 'CASH_CREDIT'
                WHEN pay.provenance='AUTO' THEN 'AUTO_ACCEPT' ELSE 'ACCEPT' END) OR
           NOT EXISTS (SELECT 1 FROM journal_entries WHERE id=pay.journal_entry_id AND
        status='posted') OR
           NOT EXISTS (SELECT 1 FROM payment_receipt_consumptions WHERE payment_id=pid) OR
           EXISTS (SELECT 1 FROM payment_receipt_consumptions c JOIN payment_receipts pr ON
        pr.id=c.receipt_id
                   WHERE c.payment_id=pid AND (pr.attempt_id!=a.id OR
        pr.checksum_sha256!=c.checksum_sha256)) THEN
            RAISE EXCEPTION 'Accepted payment requires coherent review, receipt and posted
        journal';
        END IF;
        IF EXISTS (SELECT 1 FROM sms_evidence_consumptions c JOIN sms_events ev ON
        ev.id=c.event_id
            WHERE c.payment_id=pid AND (ev.is_test OR ev.event_type!='sms:received' OR
                NOT EXISTS (SELECT 1 FROM review_sms_evidence re WHERE re.review_id=r.id AND
        re.event_id=ev.id))) THEN
            RAISE EXCEPTION 'Consumed bank evidence must be production and linked to its review';
        END IF;
        IF pay.sms_event_id IS NOT NULL AND
           NOT EXISTS (SELECT 1 FROM sms_evidence_consumptions WHERE event_id=pay.sms_event_id
        AND payment_id=pid) THEN
            RAISE EXCEPTION 'Accepted SMS must be financially claimed';
        END IF;
        IF pay.sms_event_id IS NOT NULL AND
           (NOT EXISTS (SELECT 1 FROM sms_events WHERE id=pay.sms_event_id AND NOT is_test AND
        event_type='sms:received') OR
            NOT EXISTS (SELECT 1 FROM review_sms_evidence WHERE review_id=r.id AND
        event_id=pay.sms_event_id)) THEN
            RAISE EXCEPTION 'Production linked bank evidence required';
        END IF;
        IF pay.provenance='AUTO' AND (pay.sms_event_id IS NULL OR
           NOT EXISTS (SELECT 1 FROM sms_processing WHERE event_id=pay.sms_event_id AND
        category='CREDIT'
                        AND amount_rial=pay.amount_rial AND destination_id=pay.destination_id) OR
           NOT EXISTS (SELECT 1 FROM payment_receipts WHERE attempt_id=a.id AND
        submission_type='normal' AND created_at<a.deadline)) THEN
            RAISE EXCEPTION 'Automatic acceptance requires corroborated credit and timely
        receipt';
        END IF;
        IF NOT EXISTS (SELECT 1 FROM journal_lines l JOIN ledger_accounts ac ON ac.id=l.account_id
             WHERE l.entry_id=pay.journal_entry_id AND l.side='debit' AND
        l.amount_rials=pay.amount_rial
             AND ac.code='bank.'||replace(pay.destination_id::text,'-','') AND
        ac.classification='asset') THEN
            RAISE EXCEPTION 'Accepted bank cash must be posted';
        END IF;
        IF pay.purpose='ORDER' THEN
            SELECT * INTO alloc FROM payment_allocations WHERE payment_id=pid;
            IF alloc.payment_id IS NULL OR alloc.attempt_id!=a.id OR alloc.order_id!=a.order_id OR
               alloc.bank_base_rial!=a.base_remainder_rial OR alloc.uplift_rial!=a.uplift_rial OR
               pay.amount_rial!=a.expected_amount_rial OR a.status!='accepted' THEN
                RAISE EXCEPTION 'Accepted allocation must match frozen exact quote';
            END IF;
            oid:=a.order_id;
        ELSIF pay.purpose='TOPUP' THEN
            -- A top-up credits the verified exact amount to cash only, never an allocation.
            IF a.topup_id IS NULL OR a.status!='accepted' OR
               pay.amount_rial!=a.expected_amount_rial OR
               EXISTS (SELECT 1 FROM payment_allocations WHERE payment_id=pid) OR
               (SELECT count(*) FROM journal_lines WHERE entry_id=pay.journal_entry_id)!=2 OR
               NOT EXISTS (SELECT 1 FROM journal_lines l JOIN wallet_accounts w ON
        w.account_id=l.account_id
                   WHERE l.entry_id=pay.journal_entry_id AND w.user_id=pay.user_id AND
        w.source='cash'
                         AND l.side='credit' AND l.amount_rials=pay.amount_rial) THEN
                RAISE EXCEPTION 'Top-up payment must credit its exact quote to cash';
            END IF;
            tid:=a.topup_id;
        ELSE
            IF EXISTS (SELECT 1 FROM payment_allocations WHERE payment_id=pid) OR
               (SELECT count(*) FROM journal_lines WHERE entry_id=pay.journal_entry_id)!=2 OR
               NOT EXISTS (SELECT 1 FROM journal_lines l JOIN wallet_accounts w ON
        w.account_id=l.account_id
                   WHERE l.entry_id=pay.journal_entry_id AND w.user_id=pay.user_id AND
        w.source='cash'
                         AND l.side='credit' AND l.amount_rials=pay.amount_rial) THEN
                RAISE EXCEPTION 'Bank-to-wallet must credit only cash, without allocation';
            END IF;
        END IF;
    END IF;
    IF tid IS NOT NULL THEN
        SELECT * INTO t FROM wallet_topups WHERE id=tid;
        IF EXISTS (SELECT 1 FROM payment_attempts pa WHERE pa.topup_id=tid AND pa.status='accepted'
                   AND NOT EXISTS (SELECT 1 FROM payment_reviews rv JOIN accepted_payments ap
                       ON ap.review_id=rv.id WHERE rv.attempt_id=pa.id AND ap.purpose='TOPUP'))
        THEN
            RAISE EXCEPTION 'Accepted top-up attempt requires its payment';
        END IF;
        IF (t.status IN ('credited','cash_credited')) IS DISTINCT FROM (t.payment_id IS NOT NULL)
           OR (t.payment_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM accepted_payments ap
               JOIN payment_reviews rv ON rv.id=ap.review_id
               JOIN payment_attempts pa ON pa.id=rv.attempt_id
               WHERE ap.id=t.payment_id AND pa.topup_id=t.id AND ap.user_id=t.user_id
               AND ap.purpose=CASE WHEN t.status='credited' THEN 'TOPUP' ELSE 'CASH_WALLET' END))
           OR EXISTS (SELECT 1 FROM accepted_payments ap JOIN payment_reviews rv
               ON rv.id=ap.review_id JOIN payment_attempts pa ON pa.id=rv.attempt_id
               WHERE pa.topup_id=t.id AND ap.purpose='TOPUP'
               AND ap.id IS DISTINCT FROM t.payment_id)
        THEN
            RAISE EXCEPTION 'Top-up state requires its single coherent bank payment';
        END IF;
        IF (t.bonus_grant_id IS NOT NULL) IS DISTINCT FROM (t.status='credited' AND t.bonus_rial>0)
           OR (t.bonus_grant_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM promotional_grants g
               WHERE g.id=t.bonus_grant_id AND g.user_id=t.user_id AND g.amount_rial=t.bonus_rial
               AND g.source='topup_bonus')) THEN
            RAISE EXCEPTION 'Top-up bonus requires exactly its frozen promotional grant';
        END IF;
    END IF;
    IF oid IS NOT NULL THEN
        SELECT * INTO ord FROM service_orders WHERE id=oid;
        SELECT * INTO st FROM order_settlements WHERE order_id=oid;
        SELECT * INTO funding FROM order_funding WHERE order_id=oid;
        IF (ord.status='paid') IS DISTINCT FROM (st.order_id IS NOT NULL) THEN
            RAISE EXCEPTION 'Paid order requires one settlement';
        END IF;
        IF EXISTS (SELECT 1 FROM payment_attempts pa WHERE pa.order_id=oid AND
        pa.status='accepted'
                   AND NOT EXISTS (SELECT 1 FROM payment_allocations al WHERE
        al.attempt_id=pa.id)) THEN
            RAISE EXCEPTION 'Accepted attempt requires allocation';
        END IF;
        IF st.order_id IS NOT NULL THEN
            IF NOT EXISTS (SELECT 1 FROM journal_entries WHERE id=st.journal_entry_id AND
        status='posted') OR
               NOT EXISTS (SELECT 1 FROM outbox_events WHERE
        event_type='order.fulfillment_requested'
                            AND aggregate_id=oid AND
        deduplication_key='order.fulfill.'||oid::text) OR
               (funding.bank_base_remainder_rial=0) IS DISTINCT FROM (st.payment_id IS NULL) OR
               (st.payment_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM payment_allocations al
                   JOIN accepted_payments ap ON ap.id=al.payment_id WHERE al.order_id=oid
                   AND ap.id=st.payment_id AND ap.journal_entry_id=st.journal_entry_id)) THEN
                RAISE EXCEPTION 'Settlement requires coherent journal, bank allocation and
        fulfillment intent';
            END IF;
            FOR hold IN SELECT * FROM wallet_holds WHERE order_id=oid LOOP
                IF hold.status!='consumed' OR hold.consumed_entry_id!=st.journal_entry_id OR
                   NOT EXISTS (SELECT 1 FROM journal_lines l JOIN wallet_accounts w ON
        w.account_id=l.account_id
                      WHERE l.entry_id=st.journal_entry_id AND w.user_id=hold.user_id AND
        w.source=hold.source
                        AND l.side='debit' AND l.amount_rials=hold.amount_rial) THEN
                    RAISE EXCEPTION 'Hold consumption must debit its frozen source exactly once';
                END IF;
            END LOOP;
            IF NOT EXISTS (SELECT 1 FROM journal_lines l JOIN ledger_accounts ac ON
        ac.id=l.account_id
                 WHERE l.entry_id=st.journal_entry_id AND l.side='credit' AND
        l.amount_rials=ord.selling_price_rial
                   AND ac.code='orders.awaiting_fulfillment' AND ac.classification='liability')
        THEN
                RAISE EXCEPTION 'Service base must remain separate from uplift';
            END IF;
            SELECT * INTO alloc FROM payment_allocations WHERE order_id=oid;
            IF alloc.uplift_rial>0 AND NOT EXISTS (SELECT 1 FROM journal_lines l JOIN
        ledger_accounts ac ON ac.id=l.account_id
                 WHERE l.entry_id=st.journal_entry_id AND l.side='credit' AND
        l.amount_rials=alloc.uplift_rial
                   AND ac.code='payments.matching_uplift' AND ac.classification='liability') THEN
                RAISE EXCEPTION 'Uplift must be recorded separately';
            END IF;
            IF ord.discount_amount_rial>0 AND NOT EXISTS(SELECT 1 FROM journal_lines l JOIN
ledger_accounts ac ON ac.id=l.account_id WHERE l.entry_id=st.journal_entry_id AND l.side='debit'
AND l.amount_rials=ord.discount_amount_rial AND ac.code='orders.discounts' AND
ac.classification='expense') THEN RAISE EXCEPTION 'Discount posting required'; END IF;
            expected_lines:=1+CASE WHEN ord.discount_amount_rial>0 THEN 1 ELSE 0 END+(SELECT
count(*) FROM wallet_holds WHERE order_id=oid)
                +CASE WHEN st.payment_id IS NULL THEN 0 ELSE 1 END
                +CASE WHEN alloc.uplift_rial>0 THEN 1 ELSE 0 END;
            IF (SELECT count(*) FROM journal_lines WHERE
        entry_id=st.journal_entry_id)!=expected_lines THEN
                RAISE EXCEPTION 'Unexpected settlement postings';
            END IF;
        END IF;
    END IF;
    RETURN NULL;
END $function$;
"""

GUARDS = """
CREATE FUNCTION protect_wallet_topup() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Top-up history cannot be deleted'; END IF;
    IF OLD.status!='pending'
       OR NEW.status NOT IN ('pending','credited','cash_credited','cancelled','expired')
       OR (to_jsonb(NEW)-ARRAY['status','closed_at','payment_id','bonus_grant_id'])
          IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['status','closed_at','payment_id','bonus_grant_id'])
    THEN
        RAISE EXCEPTION 'Only a pending top-up may close once';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER protect_wallet_topups BEFORE UPDATE OR DELETE ON wallet_topups
FOR EACH ROW EXECUTE FUNCTION protect_wallet_topup();
CREATE CONSTRAINT TRIGGER financial_wallet_topups AFTER INSERT OR UPDATE ON wallet_topups
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_payment_settlement();

CREATE FUNCTION protect_wallet_transfer() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Transfer history cannot be deleted'; END IF;
    IF OLD.reversed_at IS NOT NULL OR NEW.reversed_at IS NULL
       OR (to_jsonb(NEW)-ARRAY['reversed_at','reversal_entry_id','reversal_admin_id',
           'reversal_reason'])
          IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['reversed_at','reversal_entry_id',
           'reversal_admin_id','reversal_reason'])
    THEN
        RAISE EXCEPTION 'A transfer is immutable except for one audited reversal';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER protect_wallet_transfers BEFORE UPDATE OR DELETE ON wallet_transfers
FOR EACH ROW EXECUTE FUNCTION protect_wallet_transfer();

CREATE FUNCTION check_wallet_transfer() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE tr wallet_transfers;
BEGIN
    SELECT * INTO tr FROM wallet_transfers WHERE id=NEW.id;
    -- Exactly one posted cash movement from sender to recipient (and its exact reversal).
    IF (SELECT count(*) FROM journal_lines WHERE entry_id=tr.journal_entry_id)!=2
       OR NOT EXISTS (SELECT 1 FROM journal_entries WHERE id=tr.journal_entry_id
                      AND status='posted')
       OR NOT EXISTS (SELECT 1 FROM journal_lines l JOIN wallet_accounts w
           ON w.account_id=l.account_id WHERE l.entry_id=tr.journal_entry_id
           AND w.user_id=tr.sender_user_id AND w.source='cash' AND l.side='debit'
           AND l.amount_rials=tr.amount_rial)
       OR NOT EXISTS (SELECT 1 FROM journal_lines l JOIN wallet_accounts w
           ON w.account_id=l.account_id WHERE l.entry_id=tr.journal_entry_id
           AND w.user_id=tr.recipient_user_id AND w.source='cash' AND l.side='credit'
           AND l.amount_rials=tr.amount_rial)
       OR (tr.reversal_entry_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM journal_entries
           WHERE id=tr.reversal_entry_id AND status='posted'
           AND corrects_entry_id=tr.journal_entry_id AND correction_kind='reversal'))
    THEN
        RAISE EXCEPTION 'Transfer requires one posted cash movement';
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER coherent_wallet_transfers AFTER INSERT OR UPDATE ON wallet_transfers
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_wallet_transfer();

CREATE FUNCTION protect_payment_acknowledgement() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Acknowledgement history cannot be deleted'; END IF;
    IF OLD.acknowledged_at IS NOT NULL OR NEW.acknowledged_at IS NULL
       OR NEW.acknowledged_at < OLD.presented_at + make_interval(secs=>OLD.required_seconds)
       OR (to_jsonb(NEW)-'acknowledged_at') IS DISTINCT FROM (to_jsonb(OLD)-'acknowledged_at')
    THEN
        RAISE EXCEPTION 'Acknowledgement may be recorded once, after its reading time';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER protect_payment_acknowledgements BEFORE UPDATE OR DELETE
ON payment_acknowledgements FOR EACH ROW EXECUTE FUNCTION protect_payment_acknowledgement();

CREATE FUNCTION protect_support_handoff() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Payment support handoffs are append-only';
END $$;
CREATE TRIGGER protect_payment_support_handoffs BEFORE UPDATE OR DELETE
ON payment_support_handoffs FOR EACH ROW EXECUTE FUNCTION protect_support_handoff();
"""


def _in(column: str, values: list[str]) -> str:
    return f"{column} IN (" + ", ".join(f"'{value}'" for value in values) + ")"


def _replace_check(name: str, table: str, definition: str) -> None:
    op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(name, table, definition)


def _created_at() -> sa.Column[datetime]:
    return sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        server_default=sa.text("clock_timestamp()"),
        nullable=False,
    )


def upgrade() -> None:
    _replace_check(
        "ck_admin_audit_action", "admin_audit_logs", _in("action", ACTIONS + NEW_ACTIONS)
    )
    _replace_check(
        "ck_admin_audit_target", "admin_audit_logs", _in("target_type", TARGETS + NEW_TARGETS)
    )
    _replace_check("ck_audit_actor", "admin_audit_logs", ACTOR)
    _replace_check("ck_customer_config_kind", "customer_configurations", KINDS)
    _replace_check("ck_accepted_type", "accepted_payments", PURPOSE)
    _replace_check("ck_promo_source", "promotional_grants", PROMO)
    for key in PERMISSIONS:
        op.execute(
            sa.text(
                "INSERT INTO permissions (key) VALUES (:key) ON CONFLICT DO NOTHING"
            ).bindparams(key=key)
        )
    op.create_table(
        "wallet_topups",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("amount_rial", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(16), server_default="pending", nullable=False),
        sa.Column(
            "configuration_id",
            sa.Uuid(),
            sa.ForeignKey("customer_configurations.id"),
            nullable=False,
        ),
        sa.Column("bonus_rate_bps", sa.Integer(), server_default="0", nullable=False),
        sa.Column("bonus_rial", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("bonus_expiry_days", sa.Integer()),
        sa.Column("payment_id", sa.Uuid(), sa.ForeignKey("accepted_payments.id"), unique=True),
        sa.Column("bonus_grant_id", sa.Uuid(), sa.ForeignKey("promotional_grants.id"), unique=True),
        _created_at(),
        sa.Column("closed_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("amount_rial > 0 AND amount_rial % 10 = 0", name="ck_topup_amount"),
        sa.CheckConstraint(
            "status IN ('pending','credited','cash_credited','cancelled','expired')",
            name="ck_topup_status",
        ),
        sa.CheckConstraint("(status = 'pending') = (closed_at IS NULL)", name="ck_topup_closed"),
        sa.CheckConstraint(
            "bonus_rate_bps BETWEEN 0 AND 10000 AND bonus_rial >= 0 "
            "AND bonus_rial <= amount_rial AND (bonus_expiry_days IS NULL OR "
            "bonus_expiry_days BETWEEN 1 AND 3650)",
            name="ck_topup_bonus",
        ),
    )
    op.create_index("ix_topup_user_time", "wallet_topups", ["user_id", "created_at"])
    # Open requests: the per-customer cap and the abandoned-request sweep read only these.
    op.create_index(
        "ix_topup_pending",
        "wallet_topups",
        ["created_at"],
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.alter_column("payment_attempts", "order_id", nullable=True)
    op.add_column(
        "payment_attempts",
        sa.Column(
            "topup_id", sa.Uuid(), sa.ForeignKey("wallet_topups.id", name="fk_attempt_topup")
        ),
    )
    op.create_check_constraint(
        "ck_attempt_target", "payment_attempts", "(order_id IS NULL) != (topup_id IS NULL)"
    )
    op.create_index(
        "ix_attempt_topup_time",
        "payment_attempts",
        ["topup_id", "created_at"],
        postgresql_where=sa.text("topup_id IS NOT NULL"),
    )
    op.create_index(
        "uq_attempt_active_topup",
        "payment_attempts",
        ["topup_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('awaiting_evidence','evidence_submitted')"),
    )
    # At most one accepted top-up payment per top-up, enforced by the database.
    op.create_index(
        "uq_attempt_accepted_topup",
        "payment_attempts",
        ["topup_id"],
        unique=True,
        postgresql_where=sa.text("status = 'accepted' AND topup_id IS NOT NULL"),
    )
    op.alter_column("customer_payment_sessions", "order_id", nullable=True)
    op.create_table(
        "wallet_transfers",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("sender_user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("recipient_user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("amount_rial", sa.BigInteger(), nullable=False),
        sa.Column(
            "configuration_id",
            sa.Uuid(),
            sa.ForeignKey("customer_configurations.id"),
            nullable=False,
        ),
        sa.Column(
            "journal_entry_id",
            sa.Uuid(),
            sa.ForeignKey("journal_entries.id"),
            nullable=False,
            unique=True,
        ),
        _created_at(),
        sa.Column("reversed_at", sa.DateTime(timezone=True)),
        sa.Column("reversal_entry_id", sa.Uuid(), sa.ForeignKey("journal_entries.id"), unique=True),
        sa.Column("reversal_admin_id", sa.Uuid(), sa.ForeignKey("admins.id")),
        sa.Column("reversal_reason", sa.String(1000)),
        sa.CheckConstraint(
            "amount_rial > 0 AND sender_user_id != recipient_user_id", name="ck_transfer_amount"
        ),
        sa.CheckConstraint(
            "(reversed_at IS NULL) = (reversal_entry_id IS NULL) AND "
            "(reversed_at IS NULL) = (reversal_admin_id IS NULL) AND "
            "(reversed_at IS NULL) = (reversal_reason IS NULL)",
            name="ck_transfer_reversal",
        ),
    )
    op.create_index("ix_transfer_sender_time", "wallet_transfers", ["sender_user_id", "created_at"])
    op.create_index(
        "ix_transfer_recipient_time", "wallet_transfers", ["recipient_user_id", "created_at"]
    )
    op.create_table(
        "payment_acknowledgements",
        sa.Column("attempt_id", sa.Uuid(), sa.ForeignKey("payment_attempts.id"), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("required_seconds", sa.Integer(), nullable=False),
        sa.Column("success_threshold", sa.Integer(), nullable=False),
        sa.Column("prior_successes", sa.Integer(), nullable=False),
        sa.Column("presented_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "required_seconds BETWEEN 1 AND 60 AND success_threshold >= 1 "
            "AND prior_successes >= 0 AND prior_successes < success_threshold",
            name="ck_acknowledgement_policy",
        ),
    )
    op.create_table(
        "payment_support_handoffs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("token_digest", sa.String(64), nullable=False, unique=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("attempt_id", sa.Uuid(), sa.ForeignKey("payment_attempts.id"), nullable=False),
        _created_at(),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("token_digest ~ '^[0-9a-f]{64}$'", name="ck_support_handoff_digest"),
        sa.CheckConstraint("expires_at > created_at", name="ck_support_handoff_expiry"),
    )
    op.add_column(
        "support_tickets",
        sa.Column(
            "payment_attempt_id",
            sa.Uuid(),
            sa.ForeignKey("payment_attempts.id", name="fk_ticket_payment_attempt"),
        ),
    )
    op.execute(VALIDATE)
    op.execute(SETTLEMENT)
    op.execute(GUARDS)


def downgrade() -> None:
    # Top-ups, transfers and their ledger effects are financial history; refuse to drop them.
    op.execute(
        """DO $$ BEGIN
        IF EXISTS(SELECT 1 FROM wallet_topups) OR EXISTS(SELECT 1 FROM wallet_transfers)
           OR EXISTS(SELECT 1 FROM payment_acknowledgements)
           OR EXISTS(SELECT 1 FROM payment_support_handoffs)
           OR EXISTS(SELECT 1 FROM support_tickets WHERE payment_attempt_id IS NOT NULL)
           OR EXISTS(SELECT 1 FROM customer_configurations WHERE kind IN ('wallet','checkout'))
           OR EXISTS(SELECT 1 FROM role_permissions WHERE permission_key='wallet_settings.manage')
           OR EXISTS(SELECT 1 FROM admin_audit_logs WHERE action IN
               ('topup.created','topup.cancelled','transfer.created'))
        THEN RAISE EXCEPTION 'Phase 6 wallet history exists; use forward recovery';
        END IF; END $$"""
    )
    op.execute("DROP TRIGGER protect_payment_support_handoffs ON payment_support_handoffs")
    op.execute("DROP FUNCTION protect_support_handoff()")
    op.execute("DROP TRIGGER protect_payment_acknowledgements ON payment_acknowledgements")
    op.execute("DROP FUNCTION protect_payment_acknowledgement()")
    op.execute("DROP TRIGGER coherent_wallet_transfers ON wallet_transfers")
    op.execute("DROP FUNCTION check_wallet_transfer()")
    op.execute("DROP TRIGGER protect_wallet_transfers ON wallet_transfers")
    op.execute("DROP FUNCTION protect_wallet_transfer()")
    op.execute("DROP TRIGGER financial_wallet_topups ON wallet_topups")
    op.execute("DROP TRIGGER protect_wallet_topups ON wallet_topups")
    op.execute("DROP FUNCTION protect_wallet_topup()")
    op.execute(PREVIOUS_SETTLEMENT)
    op.execute(PREVIOUS_VALIDATE)
    op.drop_column("support_tickets", "payment_attempt_id")
    op.drop_table("payment_support_handoffs")
    op.drop_table("payment_acknowledgements")
    op.drop_index("ix_transfer_recipient_time", table_name="wallet_transfers")
    op.drop_index("ix_transfer_sender_time", table_name="wallet_transfers")
    op.drop_table("wallet_transfers")
    op.alter_column("customer_payment_sessions", "order_id", nullable=False)
    op.drop_index("uq_attempt_accepted_topup", table_name="payment_attempts")
    op.drop_index("uq_attempt_active_topup", table_name="payment_attempts")
    op.drop_index("ix_attempt_topup_time", table_name="payment_attempts")
    op.drop_constraint("ck_attempt_target", "payment_attempts", type_="check")
    op.drop_column("payment_attempts", "topup_id")
    op.alter_column("payment_attempts", "order_id", nullable=False)
    op.drop_index("ix_topup_pending", table_name="wallet_topups")
    op.drop_index("ix_topup_user_time", table_name="wallet_topups")
    op.drop_table("wallet_topups")
    for key in PERMISSIONS:
        op.execute(sa.text("DELETE FROM permissions WHERE key = :key").bindparams(key=key))
    _replace_check("ck_promo_source", "promotional_grants", OLD_PROMO)
    _replace_check("ck_accepted_type", "accepted_payments", OLD_PURPOSE)
    _replace_check("ck_customer_config_kind", "customer_configurations", OLD_KINDS)
    _replace_check("ck_audit_actor", "admin_audit_logs", OLD_ACTOR)
    _replace_check("ck_admin_audit_target", "admin_audit_logs", _in("target_type", TARGETS))
    _replace_check("ck_admin_audit_action", "admin_audit_logs", _in("action", ACTIONS))
