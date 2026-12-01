"""Append registered audit metadata in the same transaction as a successful action."""

from enum import StrEnum
from uuid import UUID

from sqlalchemy.orm import Session

from flexvpn.models import AdminAuditLog


class AuditAction(StrEnum):
    BRAND_CHANGED = "brand.changed"
    BOT_PROFILE_SYNCED = "bot_profile.synced"
    TOPUP_CREATED = "topup.created"
    TOPUP_CANCELLED = "topup.cancelled"
    TRANSFER_CREATED = "transfer.created"
    REPORT_EXPORTED = "report.exported"
    BACKUP_CONFIGURED = "backup.configured"
    BACKUP_CREATED = "backup.created"
    BACKUP_DOWNLOADED = "backup.downloaded"
    BACKUP_DELETED = "backup.deleted"
    BACKUP_VERIFIED = "backup.verified"
    MAINTENANCE_CHANGED = "maintenance.changed"
    CONTENT_PUBLISHED = "content.published"
    ASSET_UPLOADED = "asset.uploaded"
    ASSET_ARCHIVED = "asset.archived"
    ASSET_RESTORED = "asset.restored"
    ASSET_UPDATED = "asset.updated"
    CUSTOMER_ASSIGNED = "customer.assigned"
    RESELLER_CHANGED = "reseller.changed"
    RESELLER_PRICE_SET = "reseller_price.set"
    TICKET_REPLIED = "ticket.replied"
    TICKET_ASSIGNED = "ticket.assigned"
    TICKET_CLOSED = "ticket.closed"
    TICKET_REOPENED = "ticket.reopened"
    TICKET_PRIORITY_CHANGED = "ticket.priority_changed"
    PROVIDER_GROUPS_REFRESHED = "provider.groups_refreshed"
    SUBSCRIPTION_MANUAL_CREATED = "subscription.manual_created"
    SUBSCRIPTION_ENABLE_REQUESTED = "subscription.enable_requested"
    PROVIDER_TEST_ON_HOLD = "provider.test_on_hold"
    PROVIDER_TEST_DELETED = "provider.test_deleted"
    PROFILE_SAVED = "profile.saved"
    TEST_OFFER_SAVED = "test_offer.saved"
    TEST_OFFER_RESET = "test_offer.reset"
    INVENTORY_CONFIGURED = "inventory.configured"
    RENEWAL_CONFIGURED = "renewal.configured"
    GIFT_CONFIRMED = "gift.confirmed"
    REFUND_CONFIGURED = "refund.configured"
    REFUND_REVIEWED = "refund.reviewed"
    REFUND_PAID = "refund.paid"
    REFUND_CARD_READ = "refund.card_read"
    REFUND_CREATED = "refund.created"
    PROMOTION_CONFIGURED = "promotion.configured"
    CUSTOMER_CONTROLLED = "customer.controlled"
    CUSTOMER_CONFIGURED = "customer.configured"
    BROADCAST_CREATED = "broadcast.created"
    BROADCAST_STOPPED = "broadcast.stopped"
    ORDER_DISCOUNTED = "order.discounted"
    SMS_CONFIGURED = "sms.configured"
    PARSER_CONFIGURED = "parser.configured"
    REVIEW_DECIDED = "review.decided"
    SMS_CREDIT_RECONCILED = "sms_credit.reconciled"
    SMS_CREDIT_NOTED = "sms_credit.noted"
    PARSER_SUSPENDED = "parser.suspended"
    BANK_SAVED = "bank.saved"
    DESTINATION_SAVED = "destination.saved"
    DESTINATION_CORRECTED = "destination.corrected"
    DESTINATION_REPLACED = "destination.replaced"
    # Issue #78 (spec §6.4): delete a row without history, or archive and restore one with it.
    DESTINATION_ARCHIVED = "destination.archived"
    DESTINATION_RESTORED = "destination.restored"
    DESTINATION_DELETED = "destination.deleted"
    SMS_ARCHIVED = "sms.archived"
    SMS_RESTORED = "sms.restored"
    SMS_DELETED = "sms.deleted"
    PARSER_ARCHIVED = "parser.archived"
    PARSER_RESTORED = "parser.restored"
    PARSER_DELETED = "parser.deleted"
    PAYMENT_POLICY_PUBLISHED = "payment_policy.published"
    ATTEMPT_CREATED = "attempt.created"
    ATTEMPT_EXPIRED = "attempt.expired"
    ATTEMPT_CANCELLED = "attempt.cancelled"
    RECEIPT_SUBMITTED = "receipt.submitted"
    LATE_CLAIM_CREATED = "late_claim.created"
    ORDER_CREATED = "order.created"
    ORDER_FUNDED = "order.funded"
    ORDER_CANCELLED = "order.cancelled"
    ORDER_INVALIDATED = "order.invalidated"
    OWNER_INITIALIZED = "owner.initialized"
    ADMIN_CREATED = "admin.created"
    ADMIN_UPDATED = "admin.updated"
    ADMIN_ROLES_CHANGED = "admin.roles_changed"
    # Issue #78 R11: logical removal and re-adding with new roles only.
    ADMIN_REMOVED = "admin.removed"
    ADMIN_RESTORED = "admin.restored"
    ROLE_CREATED = "role.created"
    ROLE_PERMISSIONS_CHANGED = "role.permissions_changed"
    ROLE_ARCHIVED = "role.archived"
    ROLE_RESTORED = "role.restored"
    USER_UPDATED = "user.updated"
    SESSION_CREATED = "session.created"
    SESSION_LOGGED_OUT = "session.logged_out"
    SESSION_REVOKED = "session.revoked"
    CATEGORY_CREATED = "category.created"
    CATEGORY_UPDATED = "category.updated"
    PRODUCT_CREATED = "product.created"
    PRODUCT_UPDATED = "product.updated"
    VERSION_PUBLISHED = "version.published"
    VERSION_SELECTED = "version.selected"
    # Issue #78 (spec §6.4, R6–R8, G11): delete, archive, restore and move catalog records.
    CATEGORY_ARCHIVED = "category.archived"
    CATEGORY_RESTORED = "category.restored"
    CATEGORY_DELETED = "category.deleted"
    PRODUCT_ARCHIVED = "product.archived"
    PRODUCT_RESTORED = "product.restored"
    PRODUCT_MOVED = "product.moved"
    PRODUCT_DELETED = "product.deleted"
    VERSION_ARCHIVED = "version.archived"
    VERSION_DELETED = "version.deleted"
    PROVIDER_CREATED = "provider.created"
    PROVIDER_UPDATED = "provider.updated"
    # Issue #78 R9 (spec §6.4): same-panel address change, new-service switch, removal,
    # plan copy and the cutover delivery review.
    PROVIDER_ENDPOINT_CHANGED = "provider.endpoint_changed"
    PROVIDER_PRIMARY_CHANGED = "provider.primary_changed"
    PROVIDER_ARCHIVED = "provider.archived"
    PROVIDER_RESTORED = "provider.restored"
    PROVIDER_DELETED = "provider.deleted"
    PROVIDER_COMPATIBILITY_CHECKED = "provider.compatibility_checked"
    PROVIDER_CAPABILITY_RESTRICTION_CLEARED = "provider.capability_restriction_cleared"
    PRODUCT_COPIED = "product.copied"
    FULFILLMENT_HELD = "fulfillment.held"
    FULFILLMENT_APPROVED = "fulfillment.approved"
    FULFILLMENT_RELEASED = "fulfillment.released"
    GROUP_CREATED = "group.created"
    GROUP_UPDATED = "group.updated"
    MAPPING_CREATED = "mapping.created"
    MAPPING_UPDATED = "mapping.updated"
    TRIAL_POLICY_CREATED = "trial_policy.created"
    TRIAL_POLICY_UPDATED = "trial_policy.updated"
    TRIAL_ISSUED = "trial.issued"
    SUBSCRIPTION_DISABLE_REQUESTED = "subscription.disable_requested"
    EXPENSE_SAVED = "expense.saved"
    REPORT_SETTING_SAVED = "report_setting.saved"


class AuditTarget(StrEnum):
    BOT_PROFILE = "bot_profile"
    WALLET_TOPUP = "wallet_topup"
    WALLET_TRANSFER = "wallet_transfer"
    REPORT_EXPORT = "report_export"
    BACKUP = "backup"
    MEDIA_ASSET = "media_asset"
    RESELLER = "reseller"
    RESELLER_PRICE = "reseller_price"
    TICKET = "ticket"
    PROFILE = "profile"
    TEST_OFFER = "test_offer"
    TEST_RESET = "test_reset"
    REFUND = "refund"
    REFUND_POLICY = "refund_policy"
    DISCOUNT_POLICY = "discount_policy"
    REFERRAL_POLICY = "referral_policy"
    CUSTOMER_CONTROL = "customer_control"
    CUSTOMER_CONFIGURATION = "customer_config"
    BROADCAST = "broadcast"
    SMS_DEVICE = "sms_device"
    SMS_POLICY = "sms_policy"
    SMS_SENDER = "sms_sender"
    SMS_MAPPING = "sms_mapping"
    BANK_PARSER = "bank_parser"
    PAYMENT_REVIEW = "payment_review"
    SMS_CREDIT = "sms_credit"
    BANK = "bank"
    DESTINATION = "destination"
    PAYMENT_POLICY = "payment_policy"
    ATTEMPT = "attempt"
    RECEIPT = "receipt"
    LATE_CLAIM = "late_claim"
    ORDER = "order"
    USER = "user"
    ADMIN = "admin"
    ROLE = "role"
    ADMIN_SESSION = "admin_session"
    CATEGORY = "category"
    PRODUCT = "product"
    PRODUCT_VERSION = "product_version"
    PROVIDER = "provider"
    PROVIDER_GROUP = "provider_group"
    PROVIDER_MAPPING = "provider_mapping"
    TRIAL_POLICY = "trial_policy"
    TRIAL_GRANT = "trial_grant"
    SUBSCRIPTION = "subscription"
    EXPENSE = "expense"
    REPORT_SETTING = "report_setting"


def record_admin_action(
    session: Session,
    *,
    actor_admin_id: UUID,
    action: AuditAction,
    target_type: AuditTarget,
    target_id: UUID,
    correlation_id: UUID | None = None,
) -> AdminAuditLog:
    """Internal writer, not an authorization boundary; caller checks permission first.

    No free-text payload or personal banking data. No commit here: rollback of the
    action must also roll back its success record. Failed/denied events need a
    separate transaction and are not reported as successful action history.
    """
    if not session.in_transaction():
        raise ValueError("Audit logging requires a caller-owned transaction")
    if not isinstance(action, AuditAction) or not isinstance(target_type, AuditTarget):
        raise ValueError("Use a registered audit action and target")
    event = AdminAuditLog(
        actor_admin_id=actor_admin_id,
        action=action.value,
        target_type=target_type.value,
        target_id=target_id,
        correlation_id=correlation_id,
    )
    session.add(event)
    session.flush()
    return event


def record_order_action(
    session: Session, *, actor_user_id: UUID, action: AuditAction, order_id: UUID
) -> AdminAuditLog:
    """Reuse the retained audit stream for customer order mutations, without payloads."""
    if not session.in_transaction():
        raise ValueError("Audit logging requires a caller-owned transaction")
    if action not in {
        AuditAction.GIFT_CONFIRMED,
        AuditAction.ORDER_DISCOUNTED,
        AuditAction.ORDER_CREATED,
        AuditAction.ORDER_FUNDED,
        AuditAction.ORDER_CANCELLED,
        AuditAction.ORDER_INVALIDATED,
    }:
        raise ValueError("Order audit action required")
    event = AdminAuditLog(
        actor_user_id=actor_user_id,
        action=action.value,
        target_type=AuditTarget.ORDER.value,
        target_id=order_id,
    )
    session.add(event)
    session.flush()
    return event


def record_payment_action(
    session: Session,
    *,
    actor_user_id: UUID,
    action: AuditAction,
    target_type: AuditTarget,
    target_id: UUID,
) -> AdminAuditLog:
    allowed = {
        AuditAction.ATTEMPT_CREATED: AuditTarget.ATTEMPT,
        AuditAction.ATTEMPT_EXPIRED: AuditTarget.ATTEMPT,
        AuditAction.ATTEMPT_CANCELLED: AuditTarget.ATTEMPT,
        AuditAction.RECEIPT_SUBMITTED: AuditTarget.RECEIPT,
        AuditAction.LATE_CLAIM_CREATED: AuditTarget.LATE_CLAIM,
        AuditAction.TOPUP_CREATED: AuditTarget.WALLET_TOPUP,
        AuditAction.TOPUP_CANCELLED: AuditTarget.WALLET_TOPUP,
        AuditAction.TRANSFER_CREATED: AuditTarget.WALLET_TRANSFER,
    }
    if not session.in_transaction() or allowed.get(action) != target_type:
        raise ValueError("Registered payment action and transaction required")
    event = AdminAuditLog(
        actor_user_id=actor_user_id,
        action=action.value,
        target_type=target_type.value,
        target_id=target_id,
    )
    session.add(event)
    session.flush()
    return event


def record_parser_suspension(session: Session, bank_id: UUID) -> None:
    """The sole system audit action; no fictitious administrator attribution."""
    if not session.in_transaction():
        raise ValueError("Audit logging requires a caller-owned transaction")
    session.add(
        AdminAuditLog(
            action=AuditAction.PARSER_SUSPENDED.value,
            target_type=AuditTarget.BANK_PARSER.value,
            target_id=bank_id,
        )
    )
    session.flush()
