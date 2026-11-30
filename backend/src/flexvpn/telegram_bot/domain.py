"""Telegram presentation facade over existing authoritative domain services."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from sqlalchemy import delete, func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn import (
    auto_renew,
    brand_guard,
    customer_wallet,
    gifts,
    orders,
    paid_checkout,
    referrals,
    renewal_codes,
    service_refresh,
    test_offers,
    wallet,
)
from flexvpn.access import PermissionCode, effective_access, has_permission
from flexvpn.bootstrap import BootstrapConfig
from flexvpn.bot_appearance import EffectiveEmoji, effective_many
from flexvpn.branding import current_brand, public_name
from flexvpn.catalog import (
    list_enabled_categories,
    list_selectable_products,
    resolve_current_version,
)
from flexvpn.customer_controls import (
    ChannelConfiguration,
    GuideConfiguration,
    SupportConfiguration,
    customer_content,
    latest_configuration,
)
from flexvpn.identity import VerifiedCustomerPrincipal, require_customer
from flexvpn.models import (
    Admin,
    AutoRenewPreference,
    CheckoutOffer,
    OrderFunding,
    PaidFulfillment,
    PaymentAttempt,
    Product,
    ProductProviderMapping,
    ProductVersion,
    ProviderConnection,
    ProviderGroup,
    ProviderPoll,
    ProvisioningProfile,
    ReferralCommission,
    ReferralRelationship,
    RefundCase,
    RefundEffect,
    ServiceOrder,
    ServiceRevocation,
    Subscription,
    SubscriptionRestriction,
    SubscriptionTerm,
    TelegramCustomerState,
    TelegramIdentity,
    TestGrant,
    TestOffer,
    TestOfferReset,
    TestOfferVersion,
)
from flexvpn.reseller_pricing import quote
from flexvpn.service_labels import (
    GENERIC_LABEL,
    LabelProposal,
    active_label,
    commercial_name,
    confirm_label,
    customer_chosen,
    ensure_label,
    propose_label,
)
from flexvpn.sms_config import now, pipeline_lock
from flexvpn.storage import FileService
from flexvpn.subscription_alerts import trusted_usage
from flexvpn.subscriptions import latest_usage
from flexvpn.telegram_bot.admin_quick import QUICK_PERMISSIONS, AdminQuickMixin
from flexvpn.telegram_bot.dashboard import DashboardStats
from flexvpn.telegram_bot.media_cache import Photo, photos
from flexvpn.telegram_bot.operations import OperationsMixin
from flexvpn.telegram_bot.wallet_domain import WalletMixin
from flexvpn.transaction_memo import display_reads


def _sells_new_services(session: Session, version_id: UUID) -> bool:
    """True when the version maps to a connection that takes new services (Issue #78)."""
    from flexvpn.models import ProviderConnection, ProviderGroup

    return (
        session.scalar(
            select(ProductProviderMapping.id)
            .join(ProviderGroup, ProviderGroup.id == ProductProviderMapping.provider_group_id)
            .join(ProviderConnection, ProviderConnection.id == ProviderGroup.provider_connection_id)
            .where(
                ProductProviderMapping.product_version_id == version_id,
                ProductProviderMapping.enabled,
                ProviderConnection.enabled.is_(True),
                ProviderConnection.new_services.is_(True),
            )
            .limit(1)
        )
        is not None
    )


@dataclass(frozen=True)
class DashboardView:
    stats: DashboardStats
    test_available: bool
    emoji_admin: bool
    admin_panel: bool = False
    admin_app_url: str | None = None
    topup_enabled: bool = False
    # The Home title (image and caption; internal names are never drawn), part of the image
    # cache key: see `home_title`. "" means the neutral «داشبورد».
    brand: str = ""
    # The Admin saved its own «عنوان داشبورد»: the caption shows it with its emoji markup.
    custom_title: bool = False


def home_title(session: Session) -> tuple[str, bool]:
    """Issue #95: the Home image title, and whether the Admin saved its own «عنوان داشبورد».

    In order: the Admin-edited title, the one active required channel's name (several
    channels never pick one at random), the configured brand; "" for the neutral title.
    Each candidate must be drawable and free of the internal name, else the next one is used.
    """
    from flexvpn.bot_content import BRAND, PLACEHOLDER, TEXTS, current_content
    from flexvpn.telegram_bot.dashboard import FALLBACK_TITLE, customer_title

    brand = current_brand(session)
    _, content = current_content(session)
    custom = content.texts.get("dashboard_title")
    custom = custom if custom and custom != TEXTS["dashboard_title"].default else None
    row = latest_configuration(session, "channels")
    config = ChannelConfiguration.model_validate(row.settings) if row else ChannelConfiguration()
    active = [c for c in config.channels if c.enabled and not c.archived]
    candidates = [
        brand_guard.scrub(PLACEHOLDER.sub("", custom), brand.name).replace(BRAND, brand.name)
        if custom
        else "",
        active[0].title if len(active) == 1 else "",
        public_name(brand),
    ]
    for candidate in candidates:
        title = customer_title(candidate) if candidate.strip() else FALLBACK_TITLE
        if title != FALLBACK_TITLE:
            return title, custom is not None
    return "", custom is not None


def _shown(name: str, fallback: str) -> str:
    """Issue #93: a stored name that spells the internal project name is shown without it
    («تست FlexVPN» → «تست»); the stored plan, offer or label is never changed here."""
    return brand_guard.clean_name(name, None) or fallback


def _prose(session: Session, text: str) -> str:
    """Admin-written prose (offer and category descriptions) with the brand where an older
    text spells the internal project name (Issue #93); the stored text is unchanged."""
    if not brand_guard.contains_internal(text):
        return text
    return brand_guard.scrub(text, current_brand(session).name)


def _clean_names(view: object, fallback: str, *fields: str) -> None:
    for field in fields:
        value = getattr(view, field)
        if isinstance(value, str) and brand_guard.contains_internal(value):
            object.__setattr__(view, field, _shown(value, fallback))


@dataclass(frozen=True)
class CategoryView:
    id: UUID
    name: str
    description: str | None

    def __post_init__(self) -> None:
        _clean_names(self, "خرید", "name")


@dataclass(frozen=True)
class PlanView:
    id: UUID
    name: str
    traffic_bytes: int
    duration_days: int
    price_rial: int

    def __post_init__(self) -> None:
        _clean_names(self, GENERIC_LABEL, "name")


@dataclass(frozen=True)
class TestClaim:
    grant_id: UUID
    repeated: bool


@dataclass(frozen=True)
class TestOfferView:
    id: UUID
    name: str
    description: str
    traffic_bytes: int
    duration_seconds: int

    def __post_init__(self) -> None:
        _clean_names(self, "تست", "name")


@dataclass(frozen=True)
class ServiceView:
    id: UUID
    label: str
    kind: str
    state: str
    plan_name: str | None
    remaining_bytes: int | None
    purchased_bytes: int | None
    expiry_at: object | None
    auto_renew_enabled: bool
    auto_renew_state: str | None
    auto_renew_reason: str | None
    remaining_seconds: int | None = None
    term_seconds: int | None = None
    # Display only: the last verified usage when no fresh (120s) observation exists.
    last_remaining_bytes: int | None = None
    last_observed_at: datetime | None = None
    # Display only (P5 D05): time of the last verified provider read, and whether the latest
    # attempt after it failed. Never evidence for any automatic decision.
    checked_at: datetime | None = None
    outage: bool = False
    # Issue #78: a paid service of a legacy (replaced) panel connection is never renewed; the
    # bot offers a new plan instead of renewal, auto-renew or a renewal gift code (#86).
    renewal_closed: bool = False

    def __post_init__(self) -> None:
        # Issue #93: older labels and plan names («تست FlexVPN») are shown without the name.
        _clean_names(self, GENERIC_LABEL, "label", "plan_name")


@dataclass(frozen=True)
class RenameResult:
    service: ServiceView
    applied: str
    replayed: bool


@dataclass(frozen=True)
class RenewalPreview:
    service: ServiceView
    plan: PlanView
    remaining_bytes: int | None
    resulting_bytes: int | None
    cash_available_rial: int
    promotional_available_rial: int


@dataclass(frozen=True)
class AccountView:
    telegram_id: int
    username: str | None


@dataclass(frozen=True)
class ReferralView:
    invite_token: str
    count: int
    earned_rial: int


@dataclass(frozen=True)
class PaymentHandoff:
    order_id: UUID
    paid: bool
    public_token: str | None
    url: str | None
    wallet_rial: int = 0
    bank_rial: int = 0


@dataclass(frozen=True)
class CheckoutOfferView:
    """One rendered checkout screen: the amounts its buttons were drawn from (Stage 4A)."""

    offer_id: UUID
    order_id: UUID | None
    amount_rial: int
    cash_rial: int
    promotional_rial: int
    gift: bool


class OfferExpired(LookupError):
    """The checkout screen is too old, not this customer's, or already removed."""


class CheckoutChanged(ValueError):
    """The price, plan or a wallet part differs from the screen; nothing was held."""

    def __init__(
        self, order_id: UUID | None, product_id: UUID | None, subscription_id: UUID | None
    ) -> None:
        super().__init__("Checkout changed")
        self.order_id = order_id
        self.product_id = product_id
        self.subscription_id = subscription_id


class FundingAlreadyChosen(ValueError):
    """The order's payment method is frozen and differs from the tapped one."""

    def __init__(self, order_id: UUID, *, payable: bool) -> None:
        super().__init__("Funding already chosen")
        self.order_id = order_id
        self.payable = payable


# Owner decision 2026-11-02: a checkout screen's buttons work for 10 minutes (server time);
# the amounts are re-validated on every tap anyway.
OFFER_LIFETIME = timedelta(minutes=10)


@dataclass(frozen=True)
class AutoRenewView:
    service: ServiceView
    time_enabled: bool
    remaining_time_threshold_seconds: int
    traffic_enabled: bool
    remaining_traffic_threshold_bytes: int
    # Set only while a recovery confirmation waits: the plan and price auto-renew would use now.
    renewal_quote: PlanView | None = None


@dataclass(frozen=True)
class ServicePage:
    items: list[ServiceView]
    page: int
    pages: int


SERVICE_PAGE_SIZE = 8


class BotDomain(OperationsMixin, AdminQuickMixin, WalletMixin):
    def __init__(
        self,
        engine: Engine,
        config: BootstrapConfig,
        files: FileService | None = None,
        readiness: Callable[[], dict[str, bool]] | None = None,
    ):
        self.engine = engine
        self.config = config
        self._files = files
        self.readiness = readiness
        # Stage 5.5 (#86) rollout switch: new customers start in Rich mode with a first-login
        # preview only once the operator enables it after real-device compatibility checks.
        self.rich_default_new_customers = False

    def onboarding(self, actor: VerifiedCustomerPrincipal, referral_token: str | None) -> bool:
        with Session(self.engine) as session, session.begin():
            user_id = require_customer(session, actor)
            from flexvpn.models import User

            session.execute(select(User.id).where(User.id == user_id).with_for_update())
            state = session.get(TelegramCustomerState, user_id, with_for_update=True)
            first = state is None
            if first and referral_token:
                referrals.assign_referrer(session, actor, referral_token)
            if state is None:
                session.add(TelegramCustomerState(user_id=user_id))
                # Stage 5.5 (#86): a valid new referral is one that completed onboarding after
                # the membership gate; attribution rules are unchanged.
                referrals.joined_notice(session, user_id)
            return first

    def attribute_referral(self, actor: VerifiedCustomerPrincipal, referral_token: str) -> None:
        """Record an invitation only on the customer's first entry; welcome stays unconsumed."""
        with Session(self.engine) as session, session.begin():
            user_id = require_customer(session, actor)
            from flexvpn.models import User

            session.execute(select(User.id).where(User.id == user_id).with_for_update())
            if session.get(TelegramCustomerState, user_id) is None:
                referrals.assign_referrer(session, actor, referral_token)

    def emojis(self, keys: tuple[str, ...]) -> dict[str, EffectiveEmoji]:
        with Session(self.engine) as session:
            return effective_many(session, keys)

    def channel_configuration(self, actor: VerifiedCustomerPrincipal) -> ChannelConfiguration:
        with Session(self.engine) as session:
            require_customer(session, actor)
            row = latest_configuration(session, "channels")
            return (
                ChannelConfiguration.model_validate(row.settings) if row else ChannelConfiguration()
            )

    def dashboard(self, actor: VerifiedCustomerPrincipal) -> DashboardView:
        with Session(self.engine) as session:
            return self._dashboard(session, actor)

    def home_screen(
        self,
        actor: VerifiedCustomerPrincipal,
        emoji_keys: tuple[str, ...],
        text_keys: tuple[str, ...],
    ) -> tuple[DashboardView, dict[str, EffectiveEmoji], dict[str, str]]:
        """Everything Home shows, read in one session and one worker-thread hop."""
        with Session(self.engine) as session, display_reads(session):
            return (
                self._dashboard(session, actor),
                effective_many(session, emoji_keys),
                self._texts(session, text_keys),
            )

    def _dashboard(self, session: Session, actor: VerifiedCustomerPrincipal) -> DashboardView:
        user_id = require_customer(session, actor)
        balances = wallet.read_wallets(session, actor)
        total = sum(item.available_balance_rial for item in balances)
        # Display only (the active-service count): the database clock inside the count itself
        # instead of a separate round trip for it
        at = func.clock_timestamp()
        blocked = (
            select(SubscriptionRestriction.subscription_id)
            .where(
                SubscriptionRestriction.subscription_id == Subscription.id,
                SubscriptionRestriction.reason.in_(
                    ["REFUND_PENDING", "REFUNDED", "VOLUNTARY_DELETE", "ENDED_REMOVED"]
                ),
            )
            .exists()
        )
        active = (
            session.scalar(
                select(func.count())
                .select_from(Subscription)
                .where(
                    Subscription.user_id == user_id,
                    Subscription.state == "active",
                    Subscription.expiry_at > at,
                    ~blocked,
                )
            )
            or 0
        )
        referral_count = (
            session.scalar(
                select(func.count())
                .select_from(ReferralRelationship)
                .where(ReferralRelationship.referrer_id == user_id)
            )
            or 0
        )
        admin_id = session.scalar(select(Admin.id).where(Admin.user_id == user_id))
        access = effective_access(session, admin_id) if admin_id else None
        return DashboardView(
            DashboardStats(total, int(active), int(referral_count)),
            bool(self._available_test_offers(session, user_id)),
            bool(
                admin_id and has_permission(session, admin_id, PermissionCode.BOT_APPEARANCE_MANAGE)
            ),
            # Visibility only: OWN-scoped grants count; every action re-authorizes.
            bool(access and (access.is_owner or access.permissions & QUICK_PERMISSIONS)),
            # Button visibility is UX only; the Mini App re-authorizes server-side.
            f"{self.config.admin_url}/" if access and access.permissions else None,
            customer_wallet.wallet_configuration(session)[1].topup_enabled,
            # "" without any usable title: the Home image then draws «داشبورد» (spec §1.5).
            *home_title(session),
        )

    def _available_test_offers(
        self, session: Session, user_id: UUID, *, include_claimed: bool = False
    ) -> list[TestOfferView]:
        # Account age is defined by User.created_at in claim(); load it without duplicating policy.
        from flexvpn.models import User

        account = session.get(User, user_id)
        if account is None:
            return []
        result: list[TestOfferView] = []
        for offer in session.scalars(
            select(TestOffer)
            .where(TestOffer.enabled)
            .order_by(TestOffer.display_order, TestOffer.id)
        ):
            terms = session.scalar(
                select(TestOfferVersion)
                .where(TestOfferVersion.offer_id == offer.id)
                .order_by(TestOfferVersion.version_number.desc())
                .limit(1)
            )
            if terms is None:
                continue
            profile = session.get(ProvisioningProfile, terms.profile_id)
            connection = (
                session.get(ProviderConnection, profile.provider_connection_id) if profile else None
            )
            group = (
                session.get(ProviderGroup, profile.provider_group_id)
                if profile and profile.provider_group_id
                else None
            )
            if (
                profile is None
                or not profile.enabled
                or connection is None
                or not connection.enabled
                or (profile.provider_group_id is not None and (group is None or not group.enabled))
            ):
                continue
            policy = test_offers.Policy.model_validate(terms.policy)
            if account.created_at + timedelta(seconds=policy.min_account_age_seconds) > now(
                session
            ):
                continue
            generation = (
                session.scalar(
                    select(func.count())
                    .select_from(TestOfferReset)
                    .where(
                        TestOfferReset.user_id == user_id,
                        (TestOfferReset.offer_id == offer.id) | TestOfferReset.offer_id.is_(None),
                    )
                )
                or 0
            )
            if not include_claimed and session.scalar(
                select(TestGrant.id).where(
                    TestGrant.user_id == user_id,
                    TestGrant.offer_id == offer.id,
                    TestGrant.reset_generation == generation,
                )
            ):
                continue
            result.append(
                TestOfferView(
                    offer.id,
                    terms.display_name,
                    _prose(session, terms.description),
                    terms.traffic_bytes,
                    terms.duration_seconds,
                )
            )
        return result

    def test_offer_views(self, actor: VerifiedCustomerPrincipal) -> list[TestOfferView]:
        with Session(self.engine) as session:
            return self._available_test_offers(session, require_customer(session, actor))

    def test_offer_status(
        self, actor: VerifiedCustomerPrincipal
    ) -> tuple[list[TestOfferView], str]:
        """Stage 5.5 (#86): offers available now, else why not ("used" or "unavailable").

        Display only: availability is the same TestOffer policy as before, and a claim re-checks
        it under the pipeline lock; this never grants anything. "unlimited" (Issue #95): an
        authorized admin's own account, which may claim an offer again.
        """
        with Session(self.engine) as session:
            user_id = require_customer(session, actor)
            unlimited = test_offers.self_test_admin(session, actor) is not None
            offers = self._available_test_offers(session, user_id, include_claimed=unlimited)
            if offers:
                return offers, "unlimited" if unlimited else "available"
            used = session.scalar(select(TestGrant.id).where(TestGrant.user_id == user_id).limit(1))
            return [], "used" if used is not None else "unavailable"

    def claim_test_offer(
        self, actor: VerifiedCustomerPrincipal, offer_id: UUID, nonce: str | None = None
    ) -> TestClaim:
        """A repeated or concurrent tap returns the customer's existing grant (P5-X05): one
        entitlement, one provider account, and never a contradictory "unavailable".

        With the per-screen `nonce` of an authorized admin's own claim (Issue #95), each new
        screen claims one more independent test; a double tap on one screen stays one claim.
        """
        with Session(self.engine) as session, session.begin():
            pipeline_lock(session)  # serializes concurrent taps before the existence check
            user_id = require_customer(session, actor)
            if nonce is not None:
                source_id = uuid5(NAMESPACE_URL, f"admin-test:{user_id}:{offer_id}:{nonce}")
                repeated = session.scalar(
                    select(TestGrant.id).where(TestGrant.source_id == source_id)
                )
                if repeated is not None:
                    return TestClaim(repeated, repeated=True)
                offers = self._available_test_offers(session, user_id, include_claimed=True)
                if offer_id in {item.id for item in offers}:
                    grant = test_offers.admin_self_claim(
                        session, actor, offer_id, source_id=source_id
                    )
                    if grant is not None:
                        return TestClaim(grant.id, repeated=False)
                # Not (or no longer) an authorized admin: the ordinary once-per-offer rule.
            existing = test_offers.current_grant(session, user_id, offer_id)
            if existing is not None:
                return TestClaim(existing.id, repeated=True)
            if offer_id not in {item.id for item in self._available_test_offers(session, user_id)}:
                raise ValueError("Offer unavailable")
            grant = test_offers.claim(session, actor, offer_id, source_id=uuid4())
            return TestClaim(grant.id, repeated=False)

    def request_service_refresh(
        self, actor: VerifiedCustomerPrincipal, subscription_id: UUID
    ) -> service_refresh.RefreshStatus:
        with Session(self.engine) as session, session.begin():
            return service_refresh.request_refresh(session, actor, subscription_id)

    def service_refresh_status(
        self, actor: VerifiedCustomerPrincipal, subscription_id: UUID
    ) -> service_refresh.RefreshStatus:
        with Session(self.engine) as session:
            return service_refresh.refresh_status(session, actor, subscription_id)

    def categories(
        self, actor: VerifiedCustomerPrincipal, *, subscription_id: UUID | None = None
    ) -> list[CategoryView]:
        with Session(self.engine) as session:
            user_id = require_customer(session, actor)
            group_id = None
            if subscription_id:
                sub = session.get(Subscription, subscription_id)
                if sub is None or sub.user_id != user_id:
                    raise LookupError("Service not found")
                group_id = sub.provider_group_id
            result = []
            for category in list_enabled_categories(session):
                plans = self._plans(session, category.id, group_id, user_id)
                if plans:
                    result.append(
                        CategoryView(
                            category.id,
                            category.name,
                            _prose(session, category.description) if category.description else None,
                        )
                    )
            return result

    def _plans(
        self, session: Session, category_id: UUID, group_id: UUID | None, purchaser: UUID
    ) -> list[PlanView]:
        result = []
        for product in list_selectable_products(session, category_id):
            version = resolve_current_version(session, product.id)
            if version is None:
                continue
            if group_id is None and not _sells_new_services(session, version.id):
                # Issue #78: new purchases only on the connection taking new services.
                continue
            if group_id is not None:
                mapped_group = session.scalar(
                    select(ProductProviderMapping.provider_group_id).where(
                        ProductProviderMapping.product_version_id == version.id,
                        ProductProviderMapping.enabled,
                    )
                )
                if mapped_group != group_id:
                    continue
            result.append(
                PlanView(
                    product.id,
                    product.name,
                    version.traffic_bytes,
                    version.duration_days,
                    quote(session, purchaser, version).price_rial,
                )
            )
        return result

    def plans(
        self,
        actor: VerifiedCustomerPrincipal,
        category_id: UUID,
        *,
        subscription_id: UUID | None = None,
    ) -> list[PlanView]:
        with Session(self.engine) as session:
            user_id = require_customer(session, actor)
            group_id = None
            if subscription_id:
                sub = session.get(Subscription, subscription_id)
                if sub is None or sub.user_id != user_id:
                    raise LookupError("Service not found")
                if orders.renewal_closed(session, sub.id):
                    raise orders.LegacyRenewalClosed()
                group_id = sub.provider_group_id
            return self._plans(session, category_id, group_id, user_id)

    def renewal_durations(
        self, actor: VerifiedCustomerPrincipal, subscription_id: UUID
    ) -> list[int]:
        with Session(self.engine) as session:
            user_id = require_customer(session, actor)
            subscription = session.get(Subscription, subscription_id)
            if subscription is None or subscription.user_id != user_id:
                raise LookupError("Service not found")
            if orders.renewal_closed(session, subscription.id):
                raise orders.LegacyRenewalClosed()
            return sorted(
                {
                    plan.duration_days
                    for category in list_enabled_categories(session)
                    for plan in self._plans(
                        session, category.id, subscription.provider_group_id, user_id
                    )
                }
            )

    def renewal_plans(
        self,
        actor: VerifiedCustomerPrincipal,
        subscription_id: UUID,
        duration_days: int,
    ) -> list[PlanView]:
        if type(duration_days) is not int or not 1 <= duration_days <= 2**31 - 1:
            raise ValueError("Invalid duration")
        with Session(self.engine) as session:
            user_id = require_customer(session, actor)
            subscription = session.get(Subscription, subscription_id)
            if subscription is None or subscription.user_id != user_id:
                raise LookupError("Service not found")
            return [
                plan
                for category in list_enabled_categories(session)
                for plan in self._plans(
                    session, category.id, subscription.provider_group_id, user_id
                )
                if plan.duration_days == duration_days
            ]

    def plan(self, actor: VerifiedCustomerPrincipal, product_id: UUID) -> PlanView:
        with Session(self.engine) as session:
            require_customer(session, actor)
            product = session.get(Product, product_id)
            version = resolve_current_version(session, product_id)
            if product is None or version is None:
                raise ValueError("Plan unavailable")
            return PlanView(
                product.id,
                product.name,
                version.traffic_bytes,
                version.duration_days,
                quote(session, actor.user_id, version).price_rial,
            )

    def product_category(self, actor: VerifiedCustomerPrincipal, product_id: UUID) -> UUID:
        with Session(self.engine) as session:
            require_customer(session, actor)
            category_id = session.scalar(
                select(Product.category_id).where(Product.id == product_id)
            )
            if category_id is None:
                raise LookupError("Product not found")
            return category_id

    def create_order(
        self,
        actor: VerifiedCustomerPrincipal,
        product_id: UUID,
        *,
        subscription_id: UUID | None = None,
        key: str | None = None,
        expected: orders.ExpectedQuote | None = None,
    ) -> orders.OrderView:
        with Session(self.engine) as session, session.begin():
            user_id = require_customer(session, actor)
            return orders.create_order(
                session,
                actor,
                key=key or f"telegram:{uuid4()}",
                data=orders.OrderInput(
                    product_id=product_id,
                    beneficiary_user_id=user_id,
                    kind=orders.OrderKind.RENEWAL if subscription_id else orders.OrderKind.PURCHASE,
                    target_subscription_id=subscription_id,
                ),
                expected=expected,
            )

    def resolve_gift(
        self, actor: VerifiedCustomerPrincipal, lookup: str
    ) -> gifts.ResolvedGiftRecipient:
        with Session(self.engine) as session, session.begin():
            return gifts.resolve_recipient(session, actor, lookup)

    def create_gift_order(
        self,
        actor: VerifiedCustomerPrincipal,
        lookup: str,
        product_id: UUID,
        *,
        key: str | None = None,
    ) -> gifts.GiftView:
        with Session(self.engine) as session, session.begin():
            recipient = gifts.resolve_recipient(session, actor, lookup)
            return gifts.create_gift_order(
                session,
                actor,
                key=key or f"telegram-gift:{uuid4()}",
                product_id=product_id,
                confirmation=gifts.ConfirmedGift(recipient),
            )

    def issue_renewal_code(
        self, actor: VerifiedCustomerPrincipal, subscription_id: UUID
    ) -> renewal_codes.IssuedRenewalCode:
        with Session(self.engine) as session, session.begin():
            return renewal_codes.issue_code(session, actor, subscription_id)

    def revoke_renewal_code(self, actor: VerifiedCustomerPrincipal, subscription_id: UUID) -> bool:
        with Session(self.engine) as session, session.begin():
            return renewal_codes.revoke_code(session, actor, subscription_id)

    def resolve_renewal_code(
        self, actor: VerifiedCustomerPrincipal, raw: str
    ) -> renewal_codes.ResolvedRenewalCode:
        with Session(self.engine) as session, session.begin():
            return renewal_codes.resolve_code(session, actor, raw)

    def code_renewal_plans(self, actor: VerifiedCustomerPrincipal, code_id: UUID) -> list[PlanView]:
        with Session(self.engine) as session, session.begin():
            require_customer(session, actor)
            sub = renewal_codes.subscription_for(session, code_id)
            return [
                plan
                for category in list_enabled_categories(session)
                for plan in self._plans(session, category.id, sub.provider_group_id, actor.user_id)
            ]

    def code_renewal_preview(
        self, actor: VerifiedCustomerPrincipal, code_id: UUID, product_id: UUID
    ) -> tuple[PlanView, str]:
        with Session(self.engine) as session, session.begin():
            require_customer(session, actor)
            sub = renewal_codes.subscription_for(session, code_id)
            product = session.get(Product, product_id)
            version = resolve_current_version(session, product_id)
            if product is None or version is None:
                raise ValueError("Plan unavailable")
            orders.require_renewal_group(session, version_id=version.id, subscription_id=sub.id)
            return (
                PlanView(
                    product.id,
                    product.name,
                    version.traffic_bytes,
                    version.duration_days,
                    quote(session, actor.user_id, version).price_rial,
                ),
                sub.state,
            )

    def create_code_renewal_order(
        self,
        actor: VerifiedCustomerPrincipal,
        code_id: UUID,
        product_id: UUID,
        *,
        key: str,
    ) -> gifts.GiftView:
        # No pre-validation here: a double tap replays through execute_once, while the code
        # state is revalidated and consumed only inside the first order-creation transaction.
        with Session(self.engine) as session, session.begin():
            confirmation = renewal_codes.confirmation_for(session, actor, code_id)
            return gifts.create_gift_order(
                session, actor, key=key, product_id=product_id, confirmation=confirmation
            )

    def _attempt_key(self, actor: VerifiedCustomerPrincipal, order_id: UUID) -> str:
        # One deterministic key per attempt generation: double taps replay the same attempt,
        # while an expired window gets a fresh one instead of replaying the closed attempt.
        with Session(self.engine) as session:
            user_id = require_customer(session, actor)
            at = now(session)
            closed = sum(
                1
                for attempt in session.scalars(
                    select(PaymentAttempt)
                    .join(ServiceOrder, ServiceOrder.id == PaymentAttempt.order_id)
                    .where(
                        PaymentAttempt.order_id == order_id,
                        ServiceOrder.purchaser_user_id == user_id,
                    )
                )
                if attempt.status in {"expired", "cancelled"}
                or (
                    attempt.status == "awaiting_evidence"
                    and attempt.evidence_submitted_at is None
                    and attempt.deadline <= at
                )
            )
        base = f"telegram-attempt:{order_id}"
        return f"{base}:{closed}" if closed else base

    async def payment_handoff(
        self,
        actor: VerifiedCustomerPrincipal,
        order_id: UUID,
        *,
        mode: orders.FundingMode = orders.FundingMode.COMBINED,
        use_wallet: bool = True,
        bot_username: str | None = None,
        expected: orders.ExpectedFunding | None = None,
    ) -> PaymentHandoff:
        def read() -> orders.OrderView:
            with Session(self.engine) as session:
                return orders.read_order(session, actor, order_id)

        status = (await asyncio.to_thread(read)).status
        if status == "pending":
            # The customer's funding choice is frozen once; a repeated tap replays it.
            view = await paid_checkout.fund_order(
                self.engine,
                actor,
                order_id,
                key=f"telegram-pay:{order_id}:{mode.value}:{int(use_wallet)}",
                mode=mode,
                use_wallet=use_wallet,
                expected=expected,
            )
        else:
            view = await asyncio.to_thread(read)
        funding = view.funding
        wallet_rial = (
            funding.cash_contribution_rial + funding.promotional_contribution_rial if funding else 0
        )
        if view.status == "paid":
            return PaymentHandoff(order_id, True, None, None, wallet_rial, 0)
        attempt = await paid_checkout.create_bank_attempt(
            self.engine,
            actor,
            order_id,
            key=await asyncio.to_thread(self._attempt_key, actor, order_id),
        )
        return PaymentHandoff(
            order_id,
            False,
            attempt.public_token,
            self.payment_url(attempt.public_token, bot_username),
            wallet_rial,
            funding.bank_base_remainder_rial if funding else 0,
        )

    def _store_offer(self, session: Session, user_id: UUID, **target: object) -> CheckoutOfferView:
        current = now(session)
        # Bounded housekeeping: this customer's expired screens only.
        session.execute(
            delete(CheckoutOffer).where(
                CheckoutOffer.user_id == user_id, CheckoutOffer.expires_at <= current
            )
        )
        cash, promotional = orders.funding_balances(session, user_id)
        offer = CheckoutOffer(
            user_id=user_id,
            cash_rial=cash,
            promotional_rial=promotional,
            expires_at=current + OFFER_LIFETIME,
            **target,
        )
        session.add(offer)
        session.flush()
        return CheckoutOfferView(
            offer.id, offer.order_id, offer.price_rial, cash, promotional, offer.gift
        )

    def purchase_offer(
        self, actor: VerifiedCustomerPrincipal, product_id: UUID
    ) -> tuple[PlanView, CheckoutOfferView]:
        """The plan and the checkout drawn from the same quote; no order exists yet."""
        with Session(self.engine) as session, session.begin():
            user_id = require_customer(session, actor)
            product = session.get(Product, product_id)
            version = resolve_current_version(session, product_id)
            if product is None or version is None:
                raise ValueError("Plan unavailable")
            price = quote(session, user_id, version).price_rial
            offer = self._store_offer(
                session,
                user_id,
                product_id=product.id,
                product_version_id=version.id,
                price_rial=price,
            )
            plan = PlanView(
                product.id, product.name, version.traffic_bytes, version.duration_days, price
            )
            return plan, offer

    def renewal_offer(
        self, actor: VerifiedCustomerPrincipal, subscription_id: UUID, product_id: UUID
    ) -> CheckoutOfferView:
        with Session(self.engine) as session, session.begin():
            user_id = require_customer(session, actor)
            self._service(session, actor, subscription_id)
            version = resolve_current_version(session, product_id)
            if version is None:
                raise ValueError("Plan unavailable")
            # A cross-Group renewal is refused here, before any order or wallet hold (rule 15).
            orders.require_renewal_group(
                session, version_id=version.id, subscription_id=subscription_id
            )
            return self._store_offer(
                session,
                user_id,
                product_id=product_id,
                product_version_id=version.id,
                target_subscription_id=subscription_id,
                price_rial=quote(session, user_id, version).price_rial,
            )

    def order_offer(
        self, actor: VerifiedCustomerPrincipal, order_id: UUID
    ) -> CheckoutOfferView | None:
        """Checkout for an existing unfunded order, or None when there is nothing to choose
        (funding already frozen, or no usable balance: straight to card-to-card)."""
        with Session(self.engine) as session, session.begin():
            user_id = require_customer(session, actor)
            order = session.get(ServiceOrder, order_id)
            if order is None or order.purchaser_user_id != user_id:
                raise LookupError("Order not found")
            if order.status not in {"pending", "reserved"}:
                raise ValueError("Order is not payable")
            if order.status != "pending" or session.get(OrderFunding, order_id) is not None:
                return None
            gift = order.purchaser_user_id != order.beneficiary_user_id
            cash, promotional = orders.funding_balances(session, user_id)
            if cash == 0 and (gift or promotional == 0):
                return None
            return self._store_offer(
                session,
                user_id,
                order_id=order.id,
                gift=gift,
                price_rial=order.service_amount_rial,
            )

    async def accept_offer(
        self,
        actor: VerifiedCustomerPrincipal,
        offer_id: UUID,
        *,
        mode: orders.FundingMode,
        use_wallet: bool,
        bot_username: str | None = None,
    ) -> tuple[orders.OrderView, PaymentHandoff]:
        """One tap: create the order (if new) and fund it exactly as shown, or refuse.

        A new order requires the shown plan version and price (`QuoteChanged`); funding
        requires the shown price and each shown part (`FundingChanged`). Both are checked
        inside the locked transactions before any hold or attempt; a double tap replays the
        same order and the same frozen funding.
        """

        def load() -> CheckoutOffer:
            with Session(self.engine, expire_on_commit=False) as session:
                user_id = require_customer(session, actor)
                offer = session.get(CheckoutOffer, offer_id)
                if offer is None or offer.user_id != user_id or offer.expires_at <= now(session):
                    raise OfferExpired("Checkout expired")
                session.expunge(offer)
                return offer

        offer = await asyncio.to_thread(load)
        if offer.gift and mode == orders.FundingMode.BONUS:
            raise ValueError("Gifts require cash or bank funding")
        order_id = offer.order_id
        if order_id is None:
            assert offer.product_id is not None and offer.product_version_id is not None
            try:
                created = await asyncio.to_thread(
                    self.create_order,
                    actor,
                    offer.product_id,
                    subscription_id=offer.target_subscription_id,
                    key=f"telegram-offer:{offer.id}",
                    expected=orders.ExpectedQuote(offer.product_version_id, offer.price_rial),
                )
            except orders.QuoteChanged:
                raise CheckoutChanged(
                    None, offer.product_id, offer.target_subscription_id
                ) from None
            order_id = created.id
        plan = orders.plan_funding(
            offer.price_rial,
            cash_available_rial=offer.cash_rial,
            promotional_available_rial=offer.promotional_rial,
            mode=mode,
            use_wallet=use_wallet,
            gift=offer.gift,
        )
        # A frozen choice is never replaced silently: the same tap replays, another is refused.
        await asyncio.to_thread(self._require_same_funding, actor, order_id, mode, plan)
        try:
            handoff = await self.payment_handoff(
                actor,
                order_id,
                mode=mode,
                use_wallet=use_wallet,
                bot_username=bot_username,
                expected=orders.ExpectedFunding(offer.price_rial, plan),
            )
        except orders.FundingChanged:
            # The order exists (unfunded, nothing held); its own checkout is shown again.
            raise CheckoutChanged(
                order_id, offer.product_id, offer.target_subscription_id
            ) from None
        except ValueError:
            # A concurrent tap froze another choice first.
            await asyncio.to_thread(self._require_same_funding, actor, order_id, mode, plan)
            raise

        def read() -> orders.OrderView:
            with Session(self.engine) as session:
                return orders.read_order(session, actor, order_id)

        return await asyncio.to_thread(read), handoff

    def _require_same_funding(
        self,
        actor: VerifiedCustomerPrincipal,
        order_id: UUID,
        mode: orders.FundingMode,
        plan: orders.FundingPlan,
    ) -> None:
        with Session(self.engine) as session:
            user_id = require_customer(session, actor)
            order = session.get(ServiceOrder, order_id)
            funding = session.get(OrderFunding, order_id)
            if order is None or order.purchaser_user_id != user_id or funding is None:
                return
            frozen = orders.FundingPlan(
                funding.cash_contribution_rial,
                funding.promotional_contribution_rial,
                funding.bank_base_remainder_rial,
            )
            if funding.mode != mode.value or frozen != plan:
                raise FundingAlreadyChosen(order_id, payable=order.status == "reserved")

    def payment_status(self, actor: VerifiedCustomerPrincipal, order_id: UUID) -> str:
        with Session(self.engine) as session:
            view = orders.read_order(session, actor, order_id)
            if view.status == "paid":
                delivery = session.get(PaidFulfillment, order_id)
                if delivery and delivery.state == "delivered":
                    return "پرداخت تأیید شده و سرویس آماده است."
                return "پرداخت تأیید شده و سرویس در حال آماده‌سازی است."
            if view.status in {"cancelled", "invalidated"}:
                return "این سفارش دیگر قابل پرداخت نیست."
            return "پرداخت هنوز تأیید نشده است."

    @staticmethod
    def _service_ids(session: Session, user_id: UUID) -> list[UUID]:
        return list(
            session.scalars(
                select(Subscription.id)
                .where(
                    Subscription.user_id == user_id,
                    ~select(SubscriptionRestriction.subscription_id)
                    .where(
                        SubscriptionRestriction.subscription_id == Subscription.id,
                        SubscriptionRestriction.reason.in_(["VOLUNTARY_DELETE", "REFUNDED"]),
                    )
                    .exists(),
                    # Issue #102: an automatically removed service leaves the list once the
                    # provider confirmed the removal (until then it shows as ended)
                    ~select(ServiceRevocation.subscription_id)
                    .where(
                        ServiceRevocation.subscription_id == Subscription.id,
                        ServiceRevocation.automatic.is_(True),
                        ServiceRevocation.status == "succeeded",
                    )
                    .exists(),
                )
                .order_by(Subscription.created_at.desc(), Subscription.id)
            )
        )

    def services(self, actor: VerifiedCustomerPrincipal) -> list[ServiceView]:
        with Session(self.engine) as session, session.begin():
            user_id = require_customer(session, actor)
            ids = self._service_ids(session, user_id)
            return [self._service(session, actor, sid, user_id=user_id) for sid in ids]

    def services_page(
        self, actor: VerifiedCustomerPrincipal, page: int, size: int = SERVICE_PAGE_SIZE
    ) -> ServicePage:
        """One page of the customer's own services; an out-of-range page is clamped."""
        with Session(self.engine) as session, session.begin():
            user_id = require_customer(session, actor)
            ids = self._service_ids(session, user_id)
            pages = max(1, -(-len(ids) // size))
            page = min(max(page, 0), pages - 1)
            chunk = ids[page * size : (page + 1) * size]
            return ServicePage(
                [self._service(session, actor, sid, user_id=user_id) for sid in chunk],
                page,
                pages,
            )

    def service_page_index(
        self, actor: VerifiedCustomerPrincipal, subscription_id: UUID, size: int = SERVICE_PAGE_SIZE
    ) -> int:
        with Session(self.engine) as session:
            ids = self._service_ids(session, require_customer(session, actor))
            return ids.index(subscription_id) // size if subscription_id in ids else 0

    def service_detail(
        self, actor: VerifiedCustomerPrincipal, subscription_id: UUID, size: int = SERVICE_PAGE_SIZE
    ) -> tuple[ServiceView, int]:
        """One service and the list page that contains it, in one session."""
        with Session(self.engine) as session, session.begin():
            user_id = require_customer(session, actor)
            service = self._service(session, actor, subscription_id, user_id=user_id)
            ids = self._service_ids(session, user_id)
            return service, ids.index(subscription_id) // size if subscription_id in ids else 0

    def _service(
        self,
        session: Session,
        actor: VerifiedCustomerPrincipal,
        subscription_id: UUID,
        *,
        user_id: UUID | None = None,
    ) -> ServiceView:
        if user_id is None:
            user_id = require_customer(session, actor)
        sub = session.get(Subscription, subscription_id, populate_existing=True)
        if sub is None or sub.user_id != user_id:
            raise LookupError("Service not found")
        restriction = session.get(SubscriptionRestriction, sub.id)
        if restriction and restriction.reason in {"VOLUNTARY_DELETE", "REFUNDED"}:
            raise LookupError("Service not found")
        revocation = session.get(ServiceRevocation, sub.id)
        if revocation is not None and revocation.automatic and revocation.status == "succeeded":
            raise LookupError("Service not found")  # Issue #102: removed after it ended
        # Reading an existing label takes no lock; only first allocation serializes.
        presentation = active_label(session, user_id, sub.id) or ensure_label(
            session, actor, sub.id
        )
        term = (
            session.get(SubscriptionTerm, sub.confirmed_term_id) if sub.confirmed_term_id else None
        )
        product = None
        if term and term.product_version_id:
            product = session.scalar(
                select(Product)
                .join(ProductVersion, ProductVersion.product_id == Product.id)
                .where(ProductVersion.id == term.product_version_id)
            )
        usage = trusted_usage(session, sub, term) if term and sub.state == "active" else None
        # Polls run every 2.5-3.5 min; between them show the last verified value with its time.
        last = latest_usage(session, sub.id) if usage is None and sub.state == "active" else None
        pref = session.get(AutoRenewPreference, sub.id)
        poll = session.get(ProviderPoll, sub.id)
        checked_at = poll.last_observed_at if poll else None
        outage = bool(
            poll
            and poll.last_error_at is not None
            and poll.last_error_code != "operation_in_progress"
            and (checked_at is None or poll.last_error_at > checked_at)
        )
        remaining_seconds = (
            max(0, int((sub.expiry_at - now(session)).total_seconds())) if sub.expiry_at else None
        )
        return ServiceView(
            sub.id,
            presentation.label,
            sub.kind,
            sub.state,
            # Issue #93: the exact current Admin name of the plan or TestOffer.
            product.name if product else commercial_name(session, sub.id),
            usage.remaining_bytes if usage else None,
            term.resulting_bytes if term else None,
            sub.expiry_at,
            bool(pref and pref.desired_enabled),
            pref.operational_state if pref else None,
            pref.reason if pref else None,
            remaining_seconds,
            term.duration_seconds if term else None,
            last.remaining_bytes if last else None,
            last.observed_at if last else None,
            checked_at,
            outage,
            sub.kind == "paid" and orders.renewal_closed(session, sub.id),
        )

    def qr_name(self, actor: VerifiedCustomerPrincipal, subscription_id: UUID) -> str:
        """QR caption name (P5-U12): the customer's own label if they chose one, otherwise the
        plan or TestOffer name. Never the provider username or a link."""
        with Session(self.engine) as session, session.begin():
            service = self._service(session, actor, subscription_id)
            presentation = active_label(session, require_customer(session, actor), service.id)
            if presentation is not None and customer_chosen(session, presentation):
                return service.label
            # The exact current plan or TestOffer name (already shown without the internal
            # name when an older stored value spells it).
            return service.plan_name or service.label

    def service(self, actor: VerifiedCustomerPrincipal, subscription_id: UUID) -> ServiceView:
        with Session(self.engine) as session, session.begin():
            return self._service(session, actor, subscription_id)

    def renewal_preview(
        self, actor: VerifiedCustomerPrincipal, subscription_id: UUID, product_id: UUID
    ) -> RenewalPreview:
        with Session(self.engine) as session, session.begin():
            service = self._service(session, actor, subscription_id)
            product = session.get(Product, product_id)
            version = resolve_current_version(session, product_id)
            if product is None or version is None:
                raise ValueError("Plan unavailable")
            orders.require_renewal_group(
                session, version_id=version.id, subscription_id=subscription_id
            )
            balances = {item.source.value: item for item in wallet.read_wallets(session, actor)}
            remaining = service.remaining_bytes
            return RenewalPreview(
                service,
                PlanView(
                    product.id,
                    product.name,
                    version.traffic_bytes,
                    version.duration_days,
                    quote(session, actor.user_id, version).price_rial,
                ),
                remaining,
                remaining + version.traffic_bytes if remaining is not None else None,
                balances["cash"].available_balance_rial,
                balances["promotional"].available_balance_rial,
            )

    def auto_renew(self, actor: VerifiedCustomerPrincipal, subscription_id: UUID) -> AutoRenewView:
        from flexvpn.renewal_settings import current

        with Session(self.engine) as session, session.begin():
            service = self._service(session, actor, subscription_id)
            config = current(session)[1].auto
            return AutoRenewView(
                service,
                config.time_enabled,
                config.remaining_time_threshold_seconds,
                config.traffic_enabled,
                config.remaining_traffic_threshold_bytes,
                self._renewal_quote(session, subscription_id)
                if service.auto_renew_enabled
                and service.auto_renew_state == "WAITING_TOPUP_CONFIRMATION"
                else None,
            )

    @staticmethod
    def _renewal_quote(session: Session, subscription_id: UUID) -> PlanView | None:
        """Read what auto-renew would charge: the entitlement's product at its current version."""
        sub = session.get(Subscription, subscription_id)
        term = (
            session.get(SubscriptionTerm, sub.confirmed_term_id)
            if sub is not None and sub.confirmed_term_id
            else None
        )
        historical = session.get(ProductVersion, term.product_version_id) if term else None
        version = resolve_current_version(session, historical.product_id) if historical else None
        product = session.get(Product, version.product_id) if version else None
        if sub is None or version is None or product is None:
            return None
        return PlanView(
            product.id,
            product.name,
            version.traffic_bytes,
            version.duration_days,
            quote(session, sub.user_id, version).price_rial,
        )

    def set_auto_renew(
        self, actor: VerifiedCustomerPrincipal, subscription_id: UUID, enabled: bool
    ) -> ServiceView:
        with Session(self.engine) as session, session.begin():
            auto_renew.set_preference(
                session,
                actor,
                subscription_id,
                enabled=enabled,
                key=f"telegram-auto:{subscription_id}:{enabled}:{uuid4()}",
            )
        return self.service(actor, subscription_id)

    def propose_service_label(
        self,
        actor: VerifiedCustomerPrincipal,
        subscription_id: UUID,
        requested: str,
    ) -> LabelProposal:
        with Session(self.engine) as session, session.begin():
            return propose_label(session, actor, subscription_id, requested)

    def confirm_service_label(
        self, actor: VerifiedCustomerPrincipal, proposal_id: UUID
    ) -> RenameResult:
        with Session(self.engine) as session, session.begin():
            confirmed = confirm_label(session, actor, proposal_id)
            subscription_id = confirmed.presentation.subscription_id
        # Committed above: a later read failure cannot undo or repeat the rename.
        return RenameResult(
            self.service(actor, subscription_id), confirmed.applied, confirmed.replayed
        )

    def wallet(self, actor: VerifiedCustomerPrincipal) -> tuple[int, int, SupportConfiguration]:
        with Session(self.engine) as session:
            balances = {item.source.value: item for item in wallet.read_wallets(session, actor)}
            support = SupportConfiguration.model_validate(
                customer_content(session, actor, "support")
            )
            return (
                balances["cash"].available_balance_rial,
                balances["promotional"].available_balance_rial,
                support,
            )

    def account(self, actor: VerifiedCustomerPrincipal) -> AccountView:
        with Session(self.engine) as session:
            user_id = require_customer(session, actor)
            identity = session.scalar(
                select(TelegramIdentity).where(TelegramIdentity.user_id == user_id)
            )
            assert identity is not None
            return AccountView(identity.telegram_id, identity.username)

    def referral(self, actor: VerifiedCustomerPrincipal) -> ReferralView:
        with Session(self.engine) as session, session.begin():
            user_id = require_customer(session, actor)
            token = referrals.invitation(session, actor)
            count = (
                session.scalar(
                    select(func.count())
                    .select_from(ReferralRelationship)
                    .where(ReferralRelationship.referrer_id == user_id)
                )
                or 0
            )
            earned = (
                session.scalar(
                    select(func.coalesce(func.sum(ReferralCommission.amount_rial), 0)).where(
                        ReferralCommission.referrer_id == user_id
                    )
                )
                or 0
            )
            # Refunds may claw back unspent commission; show what the referrer still holds.
            recovered = (
                session.scalar(
                    select(func.coalesce(func.sum(RefundEffect.amount_rial), 0))
                    .join(RefundCase, RefundCase.id == RefundEffect.refund_id)
                    .join(ReferralCommission, ReferralCommission.order_id == RefundCase.order_id)
                    .where(
                        ReferralCommission.referrer_id == user_id,
                        RefundEffect.kind == "referral_recovered",
                    )
                )
                or 0
            )
            return ReferralView(token, int(count), int(earned) - int(recovered))

    def guides(self, actor: VerifiedCustomerPrincipal) -> GuideConfiguration:
        with Session(self.engine) as session:
            return GuideConfiguration.model_validate(customer_content(session, actor, "guides"))

    def support(self, actor: VerifiedCustomerPrincipal) -> SupportConfiguration:
        with Session(self.engine) as session:
            return SupportConfiguration.model_validate(customer_content(session, actor, "support"))

    def bot_available(self, actor: VerifiedCustomerPrincipal) -> tuple[bool, str]:
        """(may use the customer bot now, maintenance message); active admins always may."""
        from flexvpn.bot_content import customer_bot_availability

        with Session(self.engine) as session:
            return customer_bot_availability(session, require_customer(session, actor))

    def texts(self, keys: tuple[str, ...]) -> dict[str, str]:
        with Session(self.engine) as session:
            return self._texts(session, keys)

    @staticmethod
    def _texts(session: Session, keys: tuple[str, ...]) -> dict[str, str]:
        """Admin-edited (or default) texts as safe Telegram HTML with registry emoji."""
        from flexvpn.bot_appearance import DEFAULT_EMOJIS, message_markup
        from flexvpn.bot_content import PLACEHOLDER, TEXTS, current_content, render, unbranded
        from flexvpn.branding import current_brand

        _, content = current_content(session)
        current = current_brand(session)
        brand = current.name
        raw = {
            key: unbranded(key, content.texts.get(key, TEXTS[key].default), current.configured)
            for key in keys
        }
        used = {name for text in raw.values() for name in PLACEHOLDER.findall(text)}
        known = [name for name in used if name in DEFAULT_EMOJIS]
        emoji = {
            name: message_markup(value)
            for name, value in (effective_many(session, known) if known else {}).items()
        }
        return {key: render(text, emoji, brand) for key, text in raw.items()}

    def banner(self, slot: str) -> Photo | None:
        """The active banner for a screen, or None (missing/archived never breaks it).

        Assets are immutable, so the asset ID keys the cached Telegram file ID; the private
        file is read only when Telegram does not already hold the image.
        """
        from flexvpn.bot_content import banner_slots
        from flexvpn.models import MediaAsset

        with Session(self.engine) as session:
            asset_id = banner_slots(session).get(slot)
            asset = session.get(MediaAsset, asset_id) if asset_id else None
            if asset is None or asset.archived_at is not None:
                return None
            asset_key, file_id = asset.id, asset.file_id
        key = ("banner", asset_key)
        if photos.file_ids.get(key) is None:
            content = self._banner_bytes(file_id)
            return (
                None
                if content is None
                else Photo(key, lambda: content, filename="banner", keep=False)
            )

        def load() -> bytes:
            # Only reached if Telegram rejected the cached file ID.
            loaded = self._banner_bytes(file_id)
            if loaded is None:
                raise LookupError("Banner unavailable")
            return loaded

        return Photo(key, load, filename="banner", keep=False)

    def _banner_bytes(self, file_id: UUID) -> bytes | None:
        try:
            with self.files.open(file_id) as stream:
                return stream.read()
        except (LookupError, OSError, ValueError):
            return None

    def admin_id(self, actor: VerifiedCustomerPrincipal) -> UUID | None:
        with Session(self.engine) as session:
            user_id = require_customer(session, actor)
            admin_id = session.scalar(select(Admin.id).where(Admin.user_id == user_id))
            if admin_id and has_permission(session, admin_id, PermissionCode.BOT_APPEARANCE_MANAGE):
                return admin_id
            return None
