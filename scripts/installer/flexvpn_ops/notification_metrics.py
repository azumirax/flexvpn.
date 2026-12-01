"""Operator counters that keep Telegram notifications apart from internal background work.

The outbox carries both: Telegram notices (one delivery row per recipient once planned) and
background jobs such as SMS processing, payment re-evaluation and provisioning. Counting the
whole outbox as "undelivered notifications" misreads ordinary work as stuck messages.
NOTIFICATION_EVENTS mirrors backend flexvpn.notifications.DELIVERABLE_EVENTS; a backend test
keeps the two identical.
"""

NOTIFICATION_EVENTS = (
    "auto_renew.admin_paused",
    "auto_renew.financially_accepted",
    "auto_renew.insufficient_balance",
    "auto_renew.legacy_renewal_closed",
    "auto_renew.plan_unavailable",
    "auto_renew.sold_out",
    "auto_renew.topup_confirmation_required",
    "broadcast.deliver",
    "business_report.daily",
    "business_report.monthly",
    "business_report.weekly",
    "customer.cash_credited",
    "customer.credit_reconciled",
    "customer.fulfillment_delayed",
    "customer.manual_ready",
    "customer.order_paid",
    "customer.renewed_disabled",
    "customer.service_ready",
    "customer.test_ready",
    "customer.topup_credited",
    "gift.delivered",
    "gift.refund_bank_completed",
    "gift.refund_bank_pending",
    "gift.refund_rejected",
    "gift.refund_submitted",
    "gift.refund_wallet_completed",
    "gift.settled",
    "membership.operational_error",
    "payment.amounts_exhausted",
    "payment.no_sms_route",
    "payment.review_completed",
    "payment.review_required",
    "payment.unresolved_credit",
    "provider.capability_restricted",
    "provider.fulfillment_cutover_review",
    "provider.fulfillment_delayed",
    "provider.fulfillment_manual_review",
    "provider.fulfillment_resolved",
    "provider.group_removed",
    "provider.group_restored",
    "provider.presale_resolved",
    "provider.presale_unavailable",
    "provider.refund_manual_review",
    "provider.reenable_manual_review",
    "provider.rotation_manual_review",
    "referral.earned",
    "referral.joined",
    "refund.bank_completed",
    "refund.bank_pending",
    "refund.rejected",
    "refund.submitted",
    "refund.wallet_completed",
    "service.revocation_manual_review",
    "sms.device_recovered",
    "sms.device_unhealthy",
    "sms.parser_suspended",
    "subscription.activated",
    "subscription.expired",
    "subscription.link_rotated",
    "subscription.link_rotation_failed",
    "subscription.revoked",
    "subscription.service_end_reminder",
    "subscription.test_expired",
    "subscription.time_warning",
    "subscription.traffic_exhausted",
    "subscription.usage_warning",
    "support.admin_replied",
    "support.customer_message",
    "support.ticket_closed",
)

_EVENTS = ", ".join(f"'{event}'" for event in NOTIFICATION_EVENTS)

# Waiting = planned recipients not yet sent, plus notification events not yet planned.
NOTIFICATION_SQL = {
    "Telegram notifications waiting to send": (
        "SELECT (SELECT count(*) FROM notification_deliveries WHERE status IN ('pending','sending'))"
        " + (SELECT count(*) FROM outbox_events e WHERE e.event_type IN ("
        + _EVENTS
        + ") AND e.status IN ('pending','processing','failed') AND NOT EXISTS"
        " (SELECT 1 FROM notification_deliveries d WHERE d.event_id = e.id))"
    ),
    "Telegram notifications failed/uncertain (24 h)": (
        "SELECT count(*) FROM notification_deliveries WHERE status IN ('failed','uncertain')"
        " AND completed_at > now() - interval '24 hours'"
    ),
    "Background jobs queued": (
        "SELECT count(*) FROM outbox_events WHERE status IN ('pending','processing')"
        " AND event_type NOT IN (" + _EVENTS + ")"
    ),
    "Background jobs retrying after an error": (
        "SELECT count(*) FROM outbox_events WHERE status = 'failed' AND event_type NOT IN (" + _EVENTS + ")"
    ),
}
