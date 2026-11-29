"""Audited management and customer access policy. Network checks run without DB locks."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, HttpUrl, model_validator
from sqlalchemy import exists, false, func, select, true
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from sqlalchemy.sql.selectable import Exists

from flexvpn import brand_guard
from flexvpn.access import PermissionCode, require_telegram_admin
from flexvpn.admin_sessions import (
    AdminActor,
    AuthenticatedAdmin,
    require_admin_permission,
    require_admin_scope,
)
from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.idempotency import Outcome, execute_once
from flexvpn.identity import VerifiedCustomerPrincipal, require_customer, require_verified_user
from flexvpn.ledger import LineInput, create_entry, post_entry, read_entry, reverse_entry
from flexvpn.models import (
    Admin,
    BroadcastJob,
    CustomerBlock,
    CustomerConfiguration,
    CustomerControlEvent,
    JournalEntry,
    MembershipCheck,
    OrderSettlement,
    OutboxEvent,
    PromotionalAdjustment,
    PromotionalGrant,
    ServiceOrder,
    TelegramIdentity,
    User,
    WalletAccount,
)
from flexvpn.notification_templates import NotificationConfiguration
from flexvpn.outbox import enqueue
from flexvpn.payment_settlement import accounting_account
from flexvpn.promotions import adjust_promotional, grant_remaining, now, promotional_available
from flexvpn.transaction_memo import memo
from flexvpn.wallet import balance, lock_wallets, spendable


class WalletAdjustmentInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    user_id: UUID
    action: Literal["cash_grant", "promotional_grant", "zero_cash", "zero_promotional", "zero_all"]
    amount_rial: int | None = Field(default=None, strict=True, gt=0, le=2**63 - 1)
    reason: str = Field(min_length=1, max_length=1000)
    source: Literal["manual", "campaign", "compensation"] = "manual"
    expires_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def valid(self) -> "WalletAdjustmentInput":
        if (self.action.endswith("grant")) != (self.amount_rial is not None):
            raise ValueError("Only grants require an amount")
        if self.expires_at and self.action != "promotional_grant":
            raise ValueError("Only promotional grants may expire")
        if not self.reason.strip():
            raise ValueError("Reason is required")
        return self


def adjust_wallet(
    session: Session, actor: AdminActor, *, key: str, data: WalletAdjustmentInput
) -> UUID:
    permission = (
        PermissionCode.PROMOTIONAL_GRANT
        if data.action == "promotional_grant"
        else PermissionCode.WALLET_ADMIN_ADJUST
    )
    require_admin_permission(session, actor, permission)
    data = WalletAdjustmentInput.model_validate(data)

    def effect() -> Outcome:
        require_verified_user(session, data.user_id)
        wallets = {w.source: w for w in lock_wallets(session, data.user_id)}
        details: dict[str, object] = {"source": data.source}
        if data.action.endswith("grant"):
            assert data.amount_rial is not None
            if data.expires_at and data.expires_at <= now(session):
                raise ValueError("Grant expiration must be in the future")
            source = "promotional" if data.action == "promotional_grant" else "cash"
            entry = create_entry(
                session,
                description="Authorized wallet credit",
                lines=[
                    LineInput(
                        account_id=accounting_account(
                            session, "admin.wallet_adjustments", "expense"
                        ),
                        side="debit",
                        amount_rials=data.amount_rial,
                    ),
                    LineInput(
                        account_id=wallets[source].account_id,
                        side="credit",
                        amount_rials=data.amount_rial,
                    ),
                ],
            )
            if source == "promotional":
                session.add(
                    PromotionalGrant(
                        user_id=data.user_id,
                        amount_rial=data.amount_rial,
                        source=data.source,
                        reason=data.reason,
                        actor_admin_id=actor.admin_id,
                        journal_entry_id=entry.id,
                        expires_at=data.expires_at,
                    )
                )
                session.flush()
            post_entry(session, entry.id)
            details.update({"amount_rial": data.amount_rial, "journal_entry_id": str(entry.id)})
        else:
            if data.action in {"zero_cash", "zero_all"}:
                cash = balance(session, wallets["cash"]).available_balance_rial
                details["cash_rial"] = cash
                if cash:
                    entry = create_entry(
                        session,
                        description="Authorized cash availability zeroing",
                        lines=[
                            LineInput(
                                account_id=wallets["cash"].account_id,
                                side="debit",
                                amount_rials=cash,
                            ),
                            LineInput(
                                account_id=accounting_account(
                                    session, "admin.wallet_adjustments", "expense"
                                ),
                                side="credit",
                                amount_rials=cash,
                            ),
                        ],
                    )
                    post_entry(session, entry.id)
                    details["cash_journal_entry_id"] = str(entry.id)
            if data.action in {"zero_promotional", "zero_all"}:
                journal_references: list[UUID] = []
                details["promotional_rial"] = adjust_promotional(
                    session, data.user_id, expired_only=False, journal_references=journal_references
                )
                details["promotional_journal_entry_ids"] = [str(ref) for ref in journal_references]
        event = CustomerControlEvent(
            user_id=data.user_id,
            actor_admin_id=actor.admin_id,
            action=data.action,
            reason=data.reason,
            details=details,
        )
        session.add(event)
        session.flush()
        record_admin_action(
            session,
            actor_admin_id=actor.admin_id,
            action=AuditAction.CUSTOMER_CONTROLLED,
            target_type=AuditTarget.CUSTOMER_CONTROL,
            target_id=event.id,
        )
        return Outcome("customer_control", event.id)

    return execute_once(
        session,
        scope=f"wallet.adjust.{actor.admin_id}",
        key=key,
        request=data.model_dump(mode="json"),
        effect=effect,
    ).result_id


class AdjustmentReversalInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    reason: str = Field(min_length=1, max_length=1000)


class ReversalRefused(ValueError):
    """Stable machine code for a refused grant reversal (relayed as a 409 detail)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


# A reversible manual credit: the wallet source it credited and the permission that granted it.
REVERSIBLE_GRANTS = {
    "cash_grant": ("cash", PermissionCode.WALLET_ADMIN_ADJUST),
    "promotional_grant": ("promotional", PermissionCode.PROMOTIONAL_GRANT),
}
REVERSAL_DESCRIPTION = "Reversal of an authorized wallet credit"


def reverse_wallet_adjustment(
    session: Session,
    actor: AdminActor,
    event_id: UUID,
    *,
    key: str,
    data: AdjustmentReversalInput,
) -> UUID:
    """Reverse one mistaken manual cash or promotional grant exactly (G5, spec §6.3).

    The original posted entry gets its one balanced reversal (`ledger.reverse_entry`; the
    `uq_journal_reversal` index allows only one). A promotional grant is closed in the same
    transaction by an adjustment of its full amount, so the grant buckets and the wallet stay
    equal (`promo_*_conservation`). Refused, with nothing written, when the credit is already
    reversed, the grant is expired or partly used or held, or the free balance no longer covers
    it: no negative balance, no touched hold and no partial reversal.
    """
    data = AdjustmentReversalInput.model_validate(data)
    reason = data.reason.strip()
    if not reason:
        raise ValueError("Reason is required")
    # Authorize before revealing whether the event exists, then for its exact kind.
    _require_any(session, actor, [p for _, p in REVERSIBLE_GRANTS.values()])
    original = session.get(CustomerControlEvent, event_id)
    if original is None or original.action not in REVERSIBLE_GRANTS:
        raise LookupError("Adjustment not found")
    source, permission = REVERSIBLE_GRANTS[original.action]
    require_admin_permission(session, actor, permission)
    user_id = original.user_id
    entry_id = UUID(str(original.details["journal_entry_id"]))
    amount = int(str(original.details["amount_rial"]))

    def effect() -> Outcome:
        from flexvpn.sms_config import pipeline_lock

        pipeline_lock(session)
        wallets = {w.source: w for w in lock_wallets(session, user_id)}
        entry, lines = read_entry(session, entry_id)
        credited = [
            line
            for line in lines
            if line.account_id == wallets[source].account_id and line.side == "credit"
        ]
        if entry.status != "posted" or len(credited) != 1 or credited[0].amount_rials != amount:
            raise ReversalRefused("adjustment_unavailable")
        if session.scalar(
            select(JournalEntry.id).where(
                JournalEntry.corrects_entry_id == entry_id,
                JournalEntry.correction_kind == "reversal",
            )
        ):
            raise ReversalRefused("already_reversed")
        grant = None
        if source == "promotional":
            grant = session.scalar(
                select(PromotionalGrant)
                .where(
                    PromotionalGrant.user_id == user_id,
                    PromotionalGrant.journal_entry_id == entry_id,
                )
                .with_for_update()
            )
            if grant is None or grant.amount_rial != amount:
                raise ReversalRefused("adjustment_unavailable")
            if grant.expires_at is not None and grant.expires_at <= now(session):
                raise ReversalRefused("grant_expired")
            if grant_remaining(session, grant) != amount:
                raise ReversalRefused("grant_used")
        if spendable(session, wallets[source]) < amount:
            raise ReversalRefused("insufficient_balance")
        try:
            with session.begin_nested():
                reversal = reverse_entry(
                    session,
                    entry_id,
                    description=REVERSAL_DESCRIPTION,
                    business_reference=f"adjustment.reversal.{original.id}",
                )
                if grant is not None:
                    session.add(
                        PromotionalAdjustment(
                            grant_id=grant.id,
                            amount_rial=amount,
                            journal_entry_id=reversal.id,
                            reason="admin_reversal",
                        )
                    )
                    session.flush()
        except DBAPIError:
            # The posting guards and the unique reversal index are the last line of defence.
            raise ReversalRefused("adjustment_unavailable") from None
        event = CustomerControlEvent(
            user_id=user_id,
            actor_admin_id=actor.admin_id,
            action="grant_reversal",
            reason=reason,
            details={
                "reverses_event_id": str(original.id),
                "source": source,
                "amount_rial": amount,
                "original_journal_entry_id": str(entry_id),
                "journal_entry_id": str(reversal.id),
            },
        )
        session.add(event)
        session.flush()
        record_admin_action(
            session,
            actor_admin_id=actor.admin_id,
            action=AuditAction.CUSTOMER_CONTROLLED,
            target_type=AuditTarget.CUSTOMER_CONTROL,
            target_id=event.id,
        )
        return Outcome("customer_control", event.id)

    return execute_once(
        session,
        scope=f"wallet.adjust.reverse.{actor.admin_id}",
        key=key,
        request={"event_id": str(event_id), "reason": reason},
        effect=effect,
    ).result_id


def _require_any(session: Session, actor: AdminActor, permissions: list[PermissionCode]) -> None:
    from flexvpn.access import PermissionDenied

    for permission in permissions:
        try:
            require_admin_permission(session, actor, permission)
        except PermissionDenied:
            continue
        return
    raise PermissionDenied("Admin permission required")


def set_block(
    session: Session,
    actor: AdminActor,
    *,
    key: str,
    user_id: UUID,
    blocked: bool,
    reason: str,
) -> UUID:
    scope = require_admin_scope(session, actor, PermissionCode.USERS_BLOCK)
    if type(blocked) is not bool or not reason.strip() or len(reason) > 1000:
        raise ValueError("Boolean state and bounded reason required")
    scope.ensure(session, user_id)  # before any idempotent replay; re-checked under lock below

    def effect() -> Outcome:
        from flexvpn.sms_config import pipeline_lock

        pipeline_lock(session)
        scope.ensure(session, user_id)
        session.execute(select(User.id).where(User.id == user_id).with_for_update())
        if session.get(User, user_id) is None:
            raise LookupError("User not found")
        event = CustomerControlEvent(
            user_id=user_id,
            actor_admin_id=actor.admin_id,
            action="block" if blocked else "unblock",
            reason=reason,
            details={"blocked": blocked},
        )
        session.add(event)
        session.flush()
        session.execute(
            insert(CustomerBlock)
            .values(user_id=user_id, blocked=blocked, event_id=event.id)
            .on_conflict_do_update(
                index_elements=["user_id"], set_={"blocked": blocked, "event_id": event.id}
            )
        )
        record_admin_action(
            session,
            actor_admin_id=actor.admin_id,
            action=AuditAction.CUSTOMER_CONTROLLED,
            target_type=AuditTarget.CUSTOMER_CONTROL,
            target_id=event.id,
        )
        return Outcome("customer_control", event.id)

    return execute_once(
        session,
        scope=f"customer.block.{actor.admin_id}",
        key=key,
        request={"user_id": str(user_id), "blocked": blocked, "reason": reason},
        effect=effect,
    ).result_id


class BalanceView(BaseModel):
    user_id: UUID
    cash_rial: int
    promotional_rial: int
    cash_held_rial: int
    promotional_held_rial: int


def list_balances(
    session: Session,
    actor: AuthenticatedAdmin,
    *,
    after: UUID | None = None,
    search: str | None = None,
    limit: int = 100,
) -> list[BalanceView]:
    require_admin_permission(session, actor, PermissionCode.WALLET_ADMIN_READ)
    if not 1 <= limit <= 500:
        raise ValueError("Bounded page required")
    query = (
        select(User.id)
        .join(TelegramIdentity)
        .where(User.id > after if after else true())
        .order_by(User.id)
    )
    if search:
        query = query.where(
            (TelegramIdentity.username.ilike(f"%{search[:64]}%"))
            | (
                TelegramIdentity.telegram_id == int(search)
                if search.isascii() and search.isdigit() and len(search) < 19
                else false()
            )
        )
    result = []
    for user in session.scalars(query):
        wallets = {
            w.source: balance(session, w)
            for w in session.scalars(select(WalletAccount).where(WalletAccount.user_id == user))
        }
        if not any(w.posted_balance_rial for w in wallets.values()):
            continue
        cash, promo = wallets.get("cash"), wallets.get("promotional")
        result.append(
            BalanceView(
                user_id=user,
                cash_rial=cash.available_balance_rial if cash else 0,
                promotional_rial=promotional_available(session, user),
                cash_held_rial=cash.held_amount_rial if cash else 0,
                promotional_held_rial=promo.held_amount_rial if promo else 0,
            )
        )
        if len(result) == limit:
            break
    return result


class Channel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    chat_id: int = Field(strict=True, lt=0)
    title: str = Field(min_length=1, max_length=200)
    join_url: HttpUrl
    enabled: bool = True
    archived: bool = False
    display_order: int = Field(default=0, ge=0)


class ChannelConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    enabled: bool = False
    message: str = Field(
        default="برای اطلاع از اخبار و تخفیف‌ها ابتدا عضو کانال شوید", min_length=1, max_length=2000
    )
    channels: list[Channel] = Field(default_factory=list, max_length=20)
    cache_seconds: int = Field(default=60, strict=True, ge=0, le=120)

    @model_validator(mode="after")
    def unique(self) -> "ChannelConfiguration":
        if len({c.chat_id for c in self.channels}) != len(self.channels):
            raise ValueError("Duplicate channels")
        return self


class GuideApp(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    name: str = Field(min_length=1, max_length=200)
    download_url: HttpUrl
    instructions: str = Field(max_length=10000)
    import_template: str | None = Field(default=None, max_length=2048)


class PlatformGuide(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    platform: Literal["android", "ios", "windows", "macos"]
    recommended: GuideApp
    alternatives: list[GuideApp] = Field(default_factory=list, max_length=10)
    enabled: bool = True
    display_order: int = Field(default=0, ge=0)


class GuideConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    platforms: list[PlatformGuide] = Field(default_factory=list, max_length=4)

    @model_validator(mode="after")
    def unique(self) -> "GuideConfiguration":
        if len({p.platform for p in self.platforms}) != len(self.platforms):
            raise ValueError("Duplicate guide platforms")
        return self


class SupportConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    label: str = Field(default="ارتباط با پشتیبانی", min_length=1, max_length=200)
    message: str = Field(default="", max_length=4000)
    contact_url: HttpUrl | None = None


MAX_RIAL = 2**63 - 1


def _whole_toman(value: int | None) -> None:
    if value is not None and value % 10:
        raise ValueError("Wallet amounts must be whole tomans")


class BonusTier(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    min_amount_rial: int = Field(strict=True, gt=0, le=MAX_RIAL)
    rate_bps: int = Field(strict=True, ge=1, le=10000)
    max_bonus_rial: int | None = Field(default=None, strict=True, gt=0, le=MAX_RIAL)

    @model_validator(mode="after")
    def whole(self) -> "BonusTier":
        _whole_toman(self.min_amount_rial)
        _whole_toman(self.max_bonus_rial)
        return self


class WalletConfiguration(BaseModel):
    """Owner-set wallet top-up, top-up bonus and transfer rules; every feature defaults OFF.

    No amount, rate or limit has a built-in value: an enabled feature requires explicit values.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)
    topup_enabled: bool = False
    topup_min_rial: int | None = Field(default=None, strict=True, gt=0, le=MAX_RIAL)
    topup_max_rial: int | None = Field(default=None, strict=True, gt=0, le=MAX_RIAL)
    topup_presets_rial: list[int] = Field(default_factory=list, max_length=6)
    bonus_enabled: bool = False
    bonus_tiers: list[BonusTier] = Field(default_factory=list, max_length=10)
    bonus_expiry_days: int | None = Field(default=None, strict=True, ge=1, le=3650)
    transfer_enabled: bool = False
    transfer_min_rial: int | None = Field(default=None, strict=True, gt=0, le=MAX_RIAL)
    transfer_max_rial: int | None = Field(default=None, strict=True, gt=0, le=MAX_RIAL)
    transfer_daily_count: int | None = Field(default=None, strict=True, ge=1, le=100)
    transfer_daily_max_rial: int | None = Field(default=None, strict=True, gt=0, le=MAX_RIAL)

    @model_validator(mode="after")
    def coherent(self) -> "WalletConfiguration":
        for value in (
            self.topup_min_rial,
            self.topup_max_rial,
            self.transfer_min_rial,
            self.transfer_max_rial,
            self.transfer_daily_max_rial,
            *self.topup_presets_rial,
        ):
            _whole_toman(value)
        if (
            self.topup_min_rial
            and self.topup_max_rial
            and self.topup_min_rial > self.topup_max_rial
        ):
            raise ValueError("Top-up minimum exceeds maximum")
        if self.topup_enabled and (self.topup_min_rial is None or self.topup_max_rial is None):
            raise ValueError("Enabled top-up requires minimum and maximum amounts")
        if len(set(self.topup_presets_rial)) != len(self.topup_presets_rial):
            raise ValueError("Duplicate top-up presets")
        if any(
            type(value) is not int
            or (self.topup_min_rial is not None and value < self.topup_min_rial)
            or (self.topup_max_rial is not None and value > self.topup_max_rial)
            for value in self.topup_presets_rial
        ):
            raise ValueError("Top-up presets must lie within the allowed range")
        if len({tier.min_amount_rial for tier in self.bonus_tiers}) != len(self.bonus_tiers):
            raise ValueError("Duplicate bonus tier thresholds")
        if self.bonus_enabled and (not self.topup_enabled or not self.bonus_tiers):
            raise ValueError("Enabled bonus requires enabled top-up and at least one tier")
        if (
            self.transfer_min_rial
            and self.transfer_max_rial
            and self.transfer_min_rial > self.transfer_max_rial
        ):
            raise ValueError("Transfer minimum exceeds maximum")
        if self.transfer_enabled and (
            self.transfer_min_rial is None
            or self.transfer_max_rial is None
            or self.transfer_daily_count is None
        ):
            raise ValueError("Enabled transfer requires amount limits and a daily count")
        return self

    def bonus_for(self, amount_rial: int) -> tuple[int, int]:
        """(rate_bps, bonus_rial) of the single highest tier reached; tiers never stack."""
        if not self.bonus_enabled:
            return 0, 0
        reached = [tier for tier in self.bonus_tiers if tier.min_amount_rial <= amount_rial]
        if not reached:
            return 0, 0
        tier = max(reached, key=lambda item: item.min_amount_rial)
        bonus = amount_rial * tier.rate_bps // 10000  # Rounded down to a whole rial (spec §11).
        if tier.max_bonus_rial is not None:
            bonus = min(bonus, tier.max_bonus_rial)
        return tier.rate_bps, bonus


class CheckoutConfiguration(BaseModel):
    """Pre-payment reading acknowledgment (F16); 0 in either field turns it off."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    acknowledgement_seconds: int = Field(default=5, strict=True, ge=0, le=60)
    acknowledgement_success_threshold: int = Field(default=2, strict=True, ge=0, le=1000)


class ChatRetentionConfiguration(BaseModel):
    """How long routine bot messages stay in a chat (spec §4.8; panel setting, stage 5E).

    Same bounds as the environment settings, all below Telegram's 48-hour deletion window. An
    explicitly set environment value still wins (spec §6.3); the defaults equal `Settings`.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)
    short_seconds: int = Field(default=600, strict=True, ge=60, le=3600)
    status_seconds: int = Field(default=10_800, strict=True, ge=600, le=165_600)
    rejection_seconds: int = Field(default=3_600, strict=True, ge=600, le=165_600)


Configuration = (
    ChannelConfiguration
    | GuideConfiguration
    | SupportConfiguration
    | NotificationConfiguration
    | WalletConfiguration
    | CheckoutConfiguration
    | ChatRetentionConfiguration
)
CONFIG_TYPES: dict[str, type[BaseModel]] = {
    "channels": ChannelConfiguration,
    "guides": GuideConfiguration,
    "support": SupportConfiguration,
    "notifications": NotificationConfiguration,
    "wallet": WalletConfiguration,
    "checkout": CheckoutConfiguration,
    "chat_retention": ChatRetentionConfiguration,
}
CONFIG_PERMISSIONS = {
    "channels": PermissionCode.CHANNELS_MANAGE,
    "guides": PermissionCode.GUIDES_MANAGE,
    "support": PermissionCode.SUPPORT_MANAGE,
    "notifications": PermissionCode.NOTIFICATION_SETTINGS_MANAGE,
    "wallet": PermissionCode.WALLET_SETTINGS_MANAGE,
    "checkout": PermissionCode.PAYMENTS_MANAGE,
    "chat_retention": PermissionCode.NOTIFICATION_SETTINGS_MANAGE,
}


def latest_configuration(session: Session, kind: str) -> CustomerConfiguration | None:
    """The newest published configuration of `kind` (append-only rows); inside a read-only
    screen (`transaction_memo.display_reads`) read once per transaction."""
    return memo(
        session,
        ("customer_configuration", kind),
        lambda: session.scalar(
            select(CustomerConfiguration)
            .where(CustomerConfiguration.kind == kind)
            .order_by(CustomerConfiguration.created_at.desc(), CustomerConfiguration.id.desc())
            .limit(1)
        ),
    )


def save_configuration(
    session: Session, actor: AuthenticatedAdmin, *, key: str, data: Configuration
) -> UUID:
    kind = next(k for k, cls in CONFIG_TYPES.items() if isinstance(data, cls))
    require_admin_permission(session, actor, CONFIG_PERMISSIONS[kind])
    # Issue #93: support, guide, channel and notification texts are shown exactly as saved;
    # a new one that names the project is refused (stored older versions still load).
    brand_guard.refuse_internal_in(data)

    def effect() -> Outcome:
        config = CustomerConfiguration(
            kind=kind, settings=data.model_dump(mode="json"), actor_admin_id=actor.admin_id
        )
        session.add(config)
        session.flush()
        record_admin_action(
            session,
            actor_admin_id=actor.admin_id,
            action=AuditAction.CUSTOMER_CONFIGURED,
            target_type=AuditTarget.CUSTOMER_CONFIGURATION,
            target_id=config.id,
        )
        return Outcome("customer_configuration", config.id)

    return execute_once(
        session,
        scope=f"customer.config.{kind}.{actor.admin_id}",
        key=key,
        request=data.model_dump(mode="json"),
        effect=effect,
    ).result_id


class StaleConfiguration(ValueError):
    """The configuration changed after the editor loaded it."""


def save_notification_template(
    session: Session,
    actor: AuthenticatedAdmin,
    *,
    key: str,
    event: str,
    expected_revision: UUID | None,
    enabled: bool,
    text: str | None,
) -> UUID:
    """Change one template override on top of the current version (no lost concurrent edits).

    A full NotificationConfiguration is still the stored, validated and audited unit; an override
    that is enabled with the default text is removed, which restores the default.
    """
    from flexvpn.notification_templates import TEMPLATES, TemplateOverride

    require_admin_permission(session, actor, PermissionCode.NOTIFICATION_SETTINGS_MANAGE)
    if event not in TEMPLATES:
        raise LookupError("Unknown notification template")
    if text is not None and not text.strip():
        raise ValueError("Template text is empty")
    brand_guard.refuse_internal(text)  # Issue #93: use {brand}, never the project's name

    def effect() -> Outcome:
        session.execute(select(func.pg_advisory_xact_lock(func.hashtext("config:notifications"))))
        row = latest_configuration(session, "notifications")
        if (row.id if row else None) != expected_revision:
            raise StaleConfiguration("Notification templates changed")
        stored = row.settings.get("templates", {}) if row else {}
        templates: dict[str, object] = dict(stored) if isinstance(stored, dict) else {}
        templates.pop(event, None)
        if not enabled or text is not None:
            templates[event] = TemplateOverride(enabled=enabled, text=text).model_dump(mode="json")
        data = NotificationConfiguration.model_validate({"templates": templates})
        config = CustomerConfiguration(
            kind="notifications",
            settings=data.model_dump(mode="json"),
            actor_admin_id=actor.admin_id,
        )
        session.add(config)
        session.flush()
        record_admin_action(
            session,
            actor_admin_id=actor.admin_id,
            action=AuditAction.CUSTOMER_CONFIGURED,
            target_type=AuditTarget.CUSTOMER_CONFIGURATION,
            target_id=config.id,
        )
        return Outcome("customer_configuration", config.id)

    return execute_once(
        session,
        scope=f"customer.config.notification_template.{actor.admin_id}",
        key=key,
        request={
            "event": event,
            "expected_revision": str(expected_revision) if expected_revision else None,
            "enabled": enabled,
            "text": text,
        },
        effect=effect,
    ).result_id


class MembershipRequired(PermissionError):
    """The customer's required-channel membership has no current verified check.

    A PermissionError, so every existing caller still fails closed; Telegram ingress tells it
    apart from other refusals to re-verify a lapsed check once or show the channel gate
    instead of an unrelated error (Issue #95)."""

    def __init__(self) -> None:
        super().__init__("Membership verification required")


def require_membership(session: Session, user_id: UUID) -> None:
    row = latest_configuration(session, "channels")
    if row is None:
        return
    config = ChannelConfiguration.model_validate(row.settings)
    if not config.enabled or not any(c.enabled and not c.archived for c in config.channels):
        return
    check = session.scalar(
        select(MembershipCheck.id)
        .where(
            MembershipCheck.user_id == user_id,
            MembershipCheck.configuration_id == row.id,
            MembershipCheck.verified.is_(True),
            MembershipCheck.valid_until > now(session),
        )
        .order_by(MembershipCheck.checked_at.desc())
        .limit(1)
    )
    latest = session.scalar(
        select(MembershipCheck)
        .where(MembershipCheck.user_id == user_id, MembershipCheck.configuration_id == row.id)
        .order_by(MembershipCheck.checked_at.desc())
        .limit(1)
    )
    if check is None or latest is None or not latest.verified:
        raise MembershipRequired()


@dataclass(frozen=True)
class MembershipPlan:
    """Read-phase result: channels still to ask Telegram about, with no transaction open."""

    user_id: UUID
    configuration_id: UUID
    config: ChannelConfiguration
    telegram_id: int
    checked_at: datetime

    @property
    def chat_ids(self) -> list[int]:
        return [
            c.chat_id
            for c in sorted(self.config.channels, key=lambda c: (c.display_order, c.chat_id))
            if c.enabled and not c.archived
        ]


def plan_membership(
    engine: Engine, actor: VerifiedCustomerPrincipal, *, reuse: bool = False
) -> bool | MembershipPlan:
    """True when no check is needed (or, with `reuse`, a valid verified one exists)."""
    with Session(engine) as session, session.begin():
        user = require_customer(session, actor)
        row = latest_configuration(session, "channels")
        if row is None:
            return True
        config_id, config = row.id, ChannelConfiguration.model_validate(row.settings)
        if not config.enabled:
            return True
        if reuse:
            # Mirrors require_membership: the latest check must itself be verified and valid.
            latest = session.scalar(
                select(MembershipCheck)
                .where(
                    MembershipCheck.user_id == user, MembershipCheck.configuration_id == config_id
                )
                .order_by(MembershipCheck.checked_at.desc())
                .limit(1)
            )
            if latest is not None and latest.verified and latest.valid_until > now(session):
                return True
        telegram_id = session.scalar(
            select(TelegramIdentity.telegram_id).where(TelegramIdentity.user_id == user)
        )
        assert telegram_id is not None
        return MembershipPlan(user, config_id, config, telegram_id, now(session))


def record_membership(
    engine: Engine,
    actor: VerifiedCustomerPrincipal,
    plan: MembershipPlan,
    *,
    verified: bool,
    failed: bool,
) -> bool:
    with Session(engine) as session, session.begin():
        require_customer(session, actor)
        current = latest_configuration(session, "channels")
        if current is None or current.id != plan.configuration_id:
            return False
        # A zero-cache setting still gives the immediately following transaction a bounded handoff.
        valid_until = plan.checked_at + timedelta(seconds=max(1, plan.config.cache_seconds))
        session.add(
            MembershipCheck(
                user_id=plan.user_id,
                configuration_id=plan.configuration_id,
                verified=verified,
                checked_at=plan.checked_at,
                valid_until=valid_until,
            )
        )
        if failed:
            from uuid import uuid4

            dedup = (
                f"membership.error.{plan.configuration_id}.{plan.checked_at.strftime('%Y%m%d%H')}"
            )
            session.execute(
                insert(OutboxEvent)
                .values(
                    id=uuid4(),
                    event_type="membership.operational_error",
                    aggregate_type="configuration",
                    aggregate_id=plan.configuration_id,
                    payload={"reason": "verification_unavailable"},
                    deduplication_key=dedup,
                )
                .on_conflict_do_nothing(index_elements=["deduplication_key"])
            )
        return verified and valid_until > now(session)


def verify_membership(
    engine: Engine, actor: VerifiedCustomerPrincipal, checker: Callable[[int, int], bool]
) -> bool:
    """Call on /start, explicit recheck and purchase/renewal checkpoints.

    checker is a trusted Telegram transport adapter (member/admin/creator or restricted
    with is_member). Exceptions fail closed. No caller-supplied membership booleans.
    """
    plan = plan_membership(engine, actor)
    if not isinstance(plan, MembershipPlan):
        return plan
    failed = False
    try:
        verified = all(checker(chat_id, plan.telegram_id) is True for chat_id in plan.chat_ids)
    except Exception:
        verified, failed = False, True
    return record_membership(engine, actor, plan, verified=verified, failed=failed)


def buyer_predicate(cutoff: datetime | None = None) -> Exists:
    # Historical successful orders, including free campaigns; no subscription/wallet test.
    return exists(
        select(ServiceOrder.id)
        .join(OrderSettlement)
        .where(
            ServiceOrder.purchaser_user_id == User.id,
            OrderSettlement.created_at <= cutoff if cutoff is not None else true(),
        )
    )


def _broadcast_admin(
    session: Session, actor: AuthenticatedAdmin | VerifiedCustomerPrincipal
) -> UUID:
    if isinstance(actor, AuthenticatedAdmin):
        require_admin_permission(session, actor, PermissionCode.BROADCASTS_MANAGE)
        return actor.admin_id
    return require_telegram_admin(session, actor, PermissionCode.BROADCASTS_MANAGE)


def create_broadcast(
    session: Session,
    actor: AuthenticatedAdmin | VerifiedCustomerPrincipal,
    *,
    key: str,
    audience: Literal["all", "buyers"],
    message: str | None = None,
    content_kind: Literal["text", "copy", "forward"] = "text",
    source_chat_id: int | None = None,
    source_message_id: int | None = None,
) -> UUID:
    admin_id = _broadcast_admin(session, actor)
    if audience not in {"all", "buyers"} or content_kind not in {"text", "copy", "forward"}:
        raise ValueError("Valid audience and content required")
    if content_kind == "text":
        if message is None or not message.strip() or len(message) > 4096:
            raise ValueError("Valid audience and bounded message required")
        brand_guard.refuse_internal(message)  # Issue #93: sent to every customer verbatim
        if source_chat_id is not None or source_message_id is not None:
            raise ValueError("Text broadcasts have no source message")
    else:
        if message is not None or type(source_message_id) is not int or source_message_id <= 0:
            raise ValueError("Copy and forward broadcasts require a source message")
        # Only the authorizing admin's own private bot chat may be a copy/forward source.
        own_chat = session.scalar(
            select(TelegramIdentity.telegram_id)
            .join(Admin, Admin.user_id == TelegramIdentity.user_id)
            .where(Admin.id == admin_id)
        )
        if own_chat is None or source_chat_id != own_chat:
            raise ValueError("Source must be the admin's private bot chat")

    def effect() -> Outcome:
        job = BroadcastJob(
            actor_admin_id=admin_id,
            audience=audience,
            message=message,
            content_kind=content_kind,
            source_chat_id=source_chat_id,
            source_message_id=source_message_id,
        )
        session.add(job)
        session.flush()
        enqueue(
            session,
            event_type="broadcast.expand",
            aggregate_type="broadcast",
            aggregate_id=job.id,
            payload={"job_id": str(job.id)},
            deduplication_key=f"broadcast.expand.{job.id}",
        )
        record_admin_action(
            session,
            actor_admin_id=admin_id,
            action=AuditAction.BROADCAST_CREATED,
            target_type=AuditTarget.BROADCAST,
            target_id=job.id,
        )
        return Outcome("broadcast", job.id)

    request: dict[str, object] = {"audience": audience, "message": message}
    if content_kind != "text":
        request.update(
            content_kind=content_kind,
            source_chat_id=source_chat_id,
            source_message_id=source_message_id,
        )
    return execute_once(
        session,
        scope=f"broadcast.create.{admin_id}",
        key=key,
        request=request,
        effect=effect,
    ).result_id


def stop_broadcast(
    session: Session,
    actor: AuthenticatedAdmin | VerifiedCustomerPrincipal,
    job_id: UUID,
    *,
    key: str,
) -> UUID:
    """Stop sending a broadcast: recipients not yet sent are skipped; nothing is deleted."""
    admin_id = _broadcast_admin(session, actor)

    def effect() -> Outcome:
        from flexvpn.admin_directory import ManagementError

        job = session.get(BroadcastJob, job_id, with_for_update=True, populate_existing=True)
        if job is None:
            raise LookupError("Broadcast not found")
        if job.stopped_at is not None:
            raise ManagementError("already_stopped")
        job.stopped_at = session.scalar(select(func.clock_timestamp()))
        job.stopped_by_admin_id, job.complete = admin_id, True
        record_admin_action(
            session,
            actor_admin_id=admin_id,
            action=AuditAction.BROADCAST_STOPPED,
            target_type=AuditTarget.BROADCAST,
            target_id=job.id,
        )
        return Outcome("broadcast", job.id)

    return execute_once(
        session,
        scope=f"broadcast.stop.{admin_id}",
        key=key,
        request={"job_id": str(job_id)},
        effect=effect,
    ).result_id


def audience_count(
    session: Session,
    actor: AuthenticatedAdmin | VerifiedCustomerPrincipal,
    audience: Literal["all", "buyers"],
) -> int:
    """Current estimate; expansion freezes membership at job creation time."""
    _broadcast_admin(session, actor)
    query = select(func.count()).select_from(User).join(TelegramIdentity)
    if audience == "buyers":
        query = query.where(buyer_predicate())
    elif audience != "all":
        raise ValueError("Unknown audience")
    return int(session.scalar(query) or 0)


class BroadcastProgress(BaseModel):
    id: UUID
    audience: str
    content_kind: str
    created_at: datetime
    expanded: bool
    queued: int
    sent: int
    # Confirmed failures only; `uncertain` sends (lease lost mid-request) are never resent and
    # may or may not have reached the recipient.
    failed: int
    uncertain: int
    skipped: int
    pending: int
    stopped_at: datetime | None = None


def broadcast_progress(
    session: Session, actor: AuthenticatedAdmin | VerifiedCustomerPrincipal, job_id: UUID
) -> BroadcastProgress:
    from flexvpn.models import NotificationDelivery

    _broadcast_admin(session, actor)
    job = session.get(BroadcastJob, job_id)
    if job is None:
        raise LookupError("Broadcast not found")
    queued = session.scalar(
        select(func.count())
        .select_from(OutboxEvent)
        .where(
            OutboxEvent.event_type == "broadcast.deliver",
            OutboxEvent.deduplication_key.like(f"broadcast.deliver.{job.id}.%"),
        )
    )
    counts: dict[str, int] = {
        str(status): int(total)
        for status, total in session.execute(
            select(NotificationDelivery.status, func.count())
            .where(NotificationDelivery.broadcast_id == job.id)
            .group_by(NotificationDelivery.status)
        )
    }
    resolved = sum(counts.values())
    return BroadcastProgress(
        id=job.id,
        audience=job.audience,
        content_kind=job.content_kind,
        created_at=job.created_at,
        expanded=job.complete,
        queued=int(queued or 0),
        sent=counts.get("sent", 0),
        failed=counts.get("failed", 0),
        uncertain=counts.get("uncertain", 0),
        skipped=counts.get("skipped", 0),
        pending=max(0, int(queued or 0) - resolved)
        + counts.get("pending", 0)
        + counts.get("sending", 0),
        stopped_at=job.stopped_at,
    )


def recent_broadcasts(
    session: Session, actor: AuthenticatedAdmin | VerifiedCustomerPrincipal
) -> list[UUID]:
    _broadcast_admin(session, actor)
    return list(
        session.scalars(select(BroadcastJob.id).order_by(BroadcastJob.created_at.desc()).limit(5))
    )


def expand_broadcast(session: Session, job_id: UUID, *, limit: int = 100) -> bool:
    if not 1 <= limit <= 1000:
        raise ValueError("Bounded batch required")
    job = session.get(BroadcastJob, job_id, with_for_update=True, populate_existing=True)
    if job is None:
        raise LookupError("Broadcast not found")
    if job.complete or job.stopped_at is not None:
        return True
    query = (
        select(User.id)
        .join(TelegramIdentity)
        .where(User.created_at <= job.created_at, User.id > job.cursor if job.cursor else true())
        .order_by(User.id)
        .limit(limit)
    )
    if job.audience == "buyers":
        query = query.where(buyer_predicate(job.created_at))
    users = list(session.scalars(query))
    for user in users:
        enqueue(
            session,
            event_type="broadcast.deliver",
            aggregate_type="user",
            aggregate_id=user,
            payload={"job_id": str(job.id)},
            deduplication_key=f"broadcast.deliver.{job.id}.{user}",
        )
    if users:
        job.cursor = users[-1]
    job.complete = len(users) < limit
    if not job.complete:
        enqueue(
            session,
            event_type="broadcast.expand",
            aggregate_type="broadcast",
            aggregate_id=job.id,
            payload={"job_id": str(job.id)},
            deduplication_key=f"broadcast.expand.{job.id}.{job.cursor}",
        )
    return job.complete


def customer_content(
    session: Session, actor: VerifiedCustomerPrincipal, kind: Literal["guides", "support"]
) -> dict[str, object]:
    require_customer(session, actor)
    row = latest_configuration(session, kind)
    return dict(row.settings) if row else CONFIG_TYPES[kind]().model_dump(mode="json")


def delivery_allowed(session: Session, user_id: UUID) -> bool:
    """Future Telegram consumers recheck this immediately before sending, then close the DB."""
    try:
        require_customer(session, VerifiedCustomerPrincipal(user_id))
    except PermissionError:
        return False
    return True
