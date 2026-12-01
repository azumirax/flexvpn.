"""Telegram Admin quick operations: a thin facade over the authoritative admin services.

Every method opens its own short transaction, resolves the acting admin from the verified
Telegram principal (`telegram_admin`) and calls an existing domain service, which rechecks the
exact permission and customer scope in that same transaction. Visibility flags returned here are
presentation only. Nothing here talks to a provider or sends Telegram messages.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn import admin_directory, customer_controls, payment_review, subscriptions
from flexvpn import test_offers as offers_domain
from flexvpn.access import (
    CustomerScope,
    PermissionCode,
    PermissionDenied,
    Scope,
    effective_access,
    permission_scope,
)
from flexvpn.admin_sessions import (
    AuthenticationRequired,
    TelegramAdmin,
    require_admin_permission,
    require_admin_scope,
    telegram_admin,
)
from flexvpn.business_reports import Dashboard, dashboard
from flexvpn.finance_admin_api import fulfillment_condition, wallet_view
from flexvpn.gifts import recipient_available
from flexvpn.identity import VerifiedCustomerPrincipal
from flexvpn.models import (
    Admin,
    CustomerBlock,
    ManualService,
    PaidFulfillment,
    PaymentAttempt,
    PaymentReceipt,
    PaymentReview,
    Product,
    ProductCategory,
    ProductInventory,
    ProductVersion,
    ProviderOperation,
    ServiceOrder,
    ServicePresentation,
    Subscription,
    SubscriptionRestriction,
    SubscriptionTerm,
    TelegramIdentity,
    TestGrant,
    TestGrantOperation,
    TestOffer,
    TestOfferReset,
    TestOfferVersion,
    WalletTopup,
)
from flexvpn.operations_api import Overview, build_overview
from flexvpn.subscription_alerts import trusted_usage
from flexvpn.subscriptions import latest_usage

# Every permission that opens at least one quick-panel destination.
QUICK_PERMISSIONS = frozenset(
    {
        PermissionCode.SUBSCRIPTIONS_MANUAL_FREE,
        PermissionCode.USERS_READ,
        PermissionCode.SUBSCRIPTIONS_READ,
        PermissionCode.PAYMENT_REVIEW_READ,
        PermissionCode.WALLET_ADMIN_READ,
        PermissionCode.ORDERS_READ,
        PermissionCode.PROVIDERS_READ,
        PermissionCode.REFUNDS_READ,
        PermissionCode.SMS_READ,
        PermissionCode.TRIALS_READ,
        PermissionCode.INVENTORY_READ,
        PermissionCode.SUPPORT_TICKETS_READ,
        PermissionCode.BROADCASTS_MANAGE,
        PermissionCode.BOT_APPEARANCE_MANAGE,
    }
)
LIST_LIMIT = 8
QUEUE_PAGE = 6
# Presentation-only hint; stock policy itself is unchanged (sold out is still exactly zero).
LOW_STOCK_UNITS = 5

Lookup = Literal["card", "services", "wallet", "trials", "free"]
Decision = Literal["ACCEPT", "CASH_CREDIT", "REJECT"]
DECISION_PERMISSIONS: Mapping[str, PermissionCode] = {
    "ACCEPT": PermissionCode.PAYMENT_ACCEPT,
    "CASH_CREDIT": PermissionCode.PAYMENT_CASH_CREDIT,
    "REJECT": PermissionCode.PAYMENT_REJECT,
}


@dataclass(frozen=True)
class QuickAccess:
    is_owner: bool
    scopes: Mapping[PermissionCode, Scope]

    def has(self, code: PermissionCode) -> bool:
        return code in self.scopes

    def is_global(self, code: PermissionCode) -> bool:
        return self.scopes.get(code) is Scope.GLOBAL


@dataclass(frozen=True)
class Identity:
    user_id: UUID
    telegram_id: int
    username: str | None
    blocked: bool = False


@dataclass(frozen=True)
class CustomerCard:
    identity: Identity
    created_at: datetime
    service_count: int
    assignee: str | None
    is_admin: bool
    is_self: bool
    wallet: tuple[int, int] | None
    open_orders: int | None
    pending_reviews: int | None
    actions: frozenset[str]


@dataclass(frozen=True)
class OperationLine:
    operation_type: str
    status: str
    error_code: str | None
    at: datetime


@dataclass(frozen=True)
class AdminService:
    id: UUID
    user_id: UUID
    label: str
    kind: str
    origin: str
    state: str
    plan_name: str | None
    remaining_bytes: int | None
    purchased_bytes: int | None
    expiry_at: datetime | None
    usage_observed_at: datetime | None
    sync_status: str
    last_synced_at: datetime | None
    last_error_code: str | None
    restriction: str | None
    pending: tuple[OperationLine, ...]
    last_failure: OperationLine | None
    can_enable: bool
    can_disable: bool


@dataclass(frozen=True)
class OrderLine:
    id: UUID
    product_name: str
    kind: str
    status: str
    amount_rial: int
    created_at: datetime
    gift: bool
    fulfillment: str | None
    problem_at: datetime | None


@dataclass(frozen=True)
class OrderCard:
    line: OrderLine
    purchaser: Identity
    beneficiary: Identity
    traffic_bytes: int
    duration_days: int
    attempt_status: str | None
    review_id: UUID | None
    review_decision: str | None
    subscription_id: UUID | None


@dataclass(frozen=True)
class ReviewLine:
    id: UUID
    customer: Identity
    amount_rial: int
    created_at: datetime
    decision: str | None


@dataclass(frozen=True)
class SmsLine:
    event_id: UUID
    category: str | None
    amount_rial: int | None
    at: datetime | None
    is_test: bool
    # A genuine, unconsumed bank credit that a decision may spend.
    selectable: bool = False


@dataclass(frozen=True)
class ReviewCard:
    id: UUID
    order_id: UUID | None
    customer: Identity
    product_name: str
    order_kind: str
    order_status: str
    bank_name: str
    expected_amount_rial: int
    deadline: datetime
    created_at: datetime
    reasons: tuple[str, ...]
    receipts: int
    late_claim_at: datetime | None
    sms: tuple[SmsLine, ...]
    decision: str | None
    decided_at: datetime | None
    actual_amount_rial: int | None
    allowed: tuple[str, ...]
    # Credits of another amount on this card around this window: shown, never selectable.
    other_credits: int = 0


@dataclass(frozen=True)
class WalletCard:
    identity: Identity
    cash_available: int
    cash_held: int
    promotional_available: int
    promotional_held: int
    holds: int
    events: tuple[tuple[str, int | None, str, datetime], ...]
    can_grant: bool


@dataclass(frozen=True)
class TrialLine:
    offer_id: UUID
    name: str
    enabled: bool
    claimed_at: datetime | None
    service_state: str | None
    # The customer could claim it now (same checks as the customer's own test menu).
    claimable: bool = False


@dataclass(frozen=True)
class TrialHistory:
    name: str
    claimed_at: datetime
    service_state: str | None


@dataclass(frozen=True)
class TrialCard:
    identity: Identity
    # Only offers that matter for this customer: claimable now, or claimed in this cycle.
    offers: tuple[TrialLine, ...]
    resets: int
    can_reset: bool
    latest: TrialHistory | None = None


@dataclass(frozen=True)
class StockLine:
    product_id: UUID
    name: str
    category: str
    tracked: bool
    available: int
    reserved: int
    consumed: int


@dataclass(frozen=True)
class FreePreview:
    product_id: UUID
    plan_name: str
    traffic_bytes: int
    duration_days: int
    recipient: Identity
    is_self: bool
    stock: StockLine | None


@dataclass(frozen=True)
class ManualStatus:
    subscription_id: UUID
    recipient: Identity
    state: str
    operation_status: str | None
    error_code: str | None


@dataclass(frozen=True)
class DestinationProduct:
    id: UUID
    name: str
    destination: str


@dataclass(frozen=True)
class DestinationChoice:
    id: UUID
    name: str
    provider_type: str


class AdminQuickMixin:
    engine: Engine
    readiness: Callable[[], dict[str, bool]] | None = None

    def _available_test_offers(self, session: Session, user_id: UUID) -> list[Any]:
        raise NotImplementedError  # BotDomain: the customer's own eligibility rules

    # ------------------------------------------------------------------ access

    def quick_access(self, actor: VerifiedCustomerPrincipal) -> QuickAccess | None:
        """Current permissions for menu rendering; never authorization by itself."""
        with Session(self.engine) as session:
            try:
                admin = telegram_admin(session, actor)
            except (AuthenticationRequired, PermissionError):
                return None
            access = effective_access(session, admin.admin_id)
            scopes = {code: scope for code, scope in access.scopes.items()}
            if not access.is_owner and not set(scopes) & QUICK_PERMISSIONS:
                return None
            return QuickAccess(access.is_owner, scopes)

    @staticmethod
    def _admin(session: Session, actor: VerifiedCustomerPrincipal) -> TelegramAdmin:
        return telegram_admin(session, actor)

    @staticmethod
    def _scope(session: Session, admin: TelegramAdmin, permission: PermissionCode) -> CustomerScope:
        return require_admin_scope(session, admin, permission)

    @staticmethod
    def _free_scope(session: Session, admin: TelegramAdmin) -> CustomerScope:
        """subscriptions.manual_free scope; OWN also covers the admin's own account."""
        from dataclasses import replace

        scope = require_admin_scope(session, admin, PermissionCode.SUBSCRIPTIONS_MANUAL_FREE)
        return scope if scope.is_global else replace(scope, self_user_id=admin.customer.user_id)

    @staticmethod
    def _visible(session: Session, admin_id: UUID, code: PermissionCode, user_id: UUID) -> bool:
        scope = permission_scope(session, admin_id, code)
        return scope is not None and CustomerScope(admin_id, scope).visible(session, user_id)

    @staticmethod
    def _identity(session: Session, user_id: UUID) -> Identity:
        row = session.execute(
            select(TelegramIdentity.telegram_id, TelegramIdentity.username, CustomerBlock.blocked)
            .outerjoin(CustomerBlock, CustomerBlock.user_id == TelegramIdentity.user_id)
            .where(TelegramIdentity.user_id == user_id)
        ).one_or_none()
        if row is None:
            raise LookupError("Customer not found")
        return Identity(user_id, row[0], row[1], bool(row[2]))

    # ------------------------------------------------------------------ customers

    def find_customer(
        self, actor: VerifiedCustomerPrincipal, telegram_id: int, purpose: Lookup
    ) -> Identity:
        """Exact numeric ID → customer, inside the scope of the permission the screen needs.

        Out-of-scope and unknown customers are indistinguishable (LookupError).
        """
        if type(telegram_id) is not int or not 0 < telegram_id < 2**63:
            raise LookupError("Customer not found")
        with Session(self.engine) as session, session.begin():
            admin = self._admin(session, actor)
            user_id = session.scalar(
                select(TelegramIdentity.user_id).where(TelegramIdentity.telegram_id == telegram_id)
            )
            if purpose == "card":
                view = admin_directory.resolve_customer(session, admin, telegram_id)
                return Identity(view.user_id, view.telegram_id, view.username, view.blocked)
            if purpose == "services":
                scope = self._scope(session, admin, PermissionCode.SUBSCRIPTIONS_READ)
            elif purpose == "free":
                scope = self._free_scope(session, admin)
            else:
                require_admin_permission(
                    session,
                    admin,
                    PermissionCode.WALLET_ADMIN_READ
                    if purpose == "wallet"
                    else PermissionCode.TRIALS_READ,
                )
                scope = CustomerScope(admin.admin_id, Scope.GLOBAL)
            if user_id is None:
                raise LookupError("Customer not found")
            scope.ensure(session, user_id)
            identity = self._identity(session, user_id)
            if purpose == "free" and not recipient_available(session, user_id):
                raise LookupError("Customer unavailable")
            return identity

    def customer_card(self, actor: VerifiedCustomerPrincipal, user_id: UUID) -> CustomerCard:
        with Session(self.engine) as session, session.begin():
            admin = self._admin(session, actor)
            view = admin_directory.customer_detail(session, admin, user_id)
            access = effective_access(session, admin.admin_id)
            held = access.permissions
            admin_id = admin.admin_id
            is_admin = session.scalar(select(Admin.id).where(Admin.user_id == user_id)) is not None
            is_self = user_id == actor.user_id
            actions: set[str] = set()
            if self._visible(session, admin_id, PermissionCode.SUBSCRIPTIONS_READ, user_id):
                actions.add("services")
            free = PermissionCode.SUBSCRIPTIONS_MANUAL_FREE
            if self._visible(session, admin_id, free, user_id) or (is_self and free in held):
                if not view.blocked:
                    actions.add("free")
            if (
                self._visible(session, admin_id, PermissionCode.USERS_BLOCK, user_id)
                and not is_admin
            ):
                actions.add("block")
            for code, name in (
                (PermissionCode.ORDERS_READ, "orders"),
                (PermissionCode.WALLET_ADMIN_READ, "wallet"),
                (PermissionCode.PAYMENT_REVIEW_READ, "payments"),
                (PermissionCode.TRIALS_READ, "trials"),
            ):
                if access.scopes.get(code) is Scope.GLOBAL:
                    actions.add(name)
            wallet = None
            if "wallet" in actions:
                data = wallet_view(session, admin, user_id)
                cash, promo = data["cash"], data["promotional"]
                assert isinstance(cash, dict) and isinstance(promo, dict)
                wallet = (int(cash["available_rial"]), int(promo["available_rial"]))
            open_orders = None
            if "orders" in actions:
                open_orders = int(
                    session.scalar(
                        select(func.count())
                        .select_from(ServiceOrder)
                        .where(
                            ServiceOrder.purchaser_user_id == user_id,
                            ServiceOrder.status.in_(("pending", "reserved")),
                        )
                    )
                    or 0
                )
            pending_reviews = None
            if "payments" in actions:
                pending_reviews = int(
                    session.scalar(
                        select(func.count())
                        .select_from(PaymentReview)
                        .join(PaymentAttempt, PaymentAttempt.id == PaymentReview.attempt_id)
                        .outerjoin(ServiceOrder, ServiceOrder.id == PaymentAttempt.order_id)
                        .outerjoin(WalletTopup, WalletTopup.id == PaymentAttempt.topup_id)
                        .where(
                            func.coalesce(ServiceOrder.purchaser_user_id, WalletTopup.user_id)
                            == user_id,
                            PaymentReview.decision.is_(None),
                        )
                    )
                    or 0
                )
            return CustomerCard(
                Identity(view.user_id, view.telegram_id, view.username, view.blocked),
                view.created_at,
                view.service_count,
                view.assigned_admin_username,
                is_admin,
                is_self,
                wallet,
                open_orders,
                pending_reviews,
                frozenset(actions),
            )

    def set_customer_block(
        self,
        actor: VerifiedCustomerPrincipal,
        user_id: UUID,
        *,
        blocked: bool,
        reason: str,
        key: str,
    ) -> None:
        with Session(self.engine) as session, session.begin():
            admin = self._admin(session, actor)
            # The quick panel never locks an admin (or the protected owner) out of the bot;
            # admin accounts are managed from the Web panel.
            protected = select(Admin.id).where(Admin.user_id == user_id)
            if blocked and session.scalar(protected) is not None:
                raise PermissionDenied("Admin accounts are protected here")
            customer_controls.set_block(
                session, admin, key=key, user_id=user_id, blocked=blocked, reason=reason
            )

    # ------------------------------------------------------------------ services

    def _admin_service(
        self, session: Session, admin: TelegramAdmin, sub: Subscription
    ) -> AdminService:
        label = session.scalar(
            select(ServicePresentation.label).where(
                ServicePresentation.subscription_id == sub.id,
                ServicePresentation.released_at.is_(None),
            )
        )
        term = (
            session.get(SubscriptionTerm, sub.confirmed_term_id) if sub.confirmed_term_id else None
        )
        plan_name = None
        if term and term.product_version_id:
            plan_name = session.scalar(
                select(Product.name)
                .join(ProductVersion, ProductVersion.product_id == Product.id)
                .where(ProductVersion.id == term.product_version_id)
            )
        usage = trusted_usage(session, sub, term) if term and sub.state == "active" else None
        observed = latest_usage(session, sub.id)
        restriction = session.get(SubscriptionRestriction, sub.id)
        operations = list(
            session.scalars(
                select(ProviderOperation)
                .where(ProviderOperation.subscription_id == sub.id)
                .order_by(ProviderOperation.created_at.desc())
                .limit(10)
            )
        )
        pending = tuple(
            OperationLine(op.operation_type, op.status, op.error_code, op.created_at)
            for op in operations
            if op.status in ("pending", "running", "uncertain")
        )
        failed = next((op for op in operations if op.status == "failed"), None)
        manual = session.scalar(
            select(ManualService.id).where(ManualService.subscription_id == sub.id)
        )
        origin = (
            "manual"
            if manual
            else "trial"
            if sub.kind == "trial"
            else "imported"  # Issue #110: added by the customer, bought outside the bot
            if sub.imported_at is not None
            else "paid"
        )
        manage = self._visible(
            session, admin.admin_id, PermissionCode.SUBSCRIPTIONS_MANAGE, sub.user_id
        )
        try:
            subscriptions.validate_transition(sub.state, subscriptions.SubscriptionState.DISABLED)
            disable_ok = True
        except (ValueError, KeyError):
            disable_ok = False
        return AdminService(
            id=sub.id,
            user_id=sub.user_id,
            label=label or "سرویس",
            kind=sub.kind,
            origin=origin,
            state=sub.state,
            plan_name=plan_name,
            remaining_bytes=usage.remaining_bytes if usage else None,
            purchased_bytes=term.resulting_bytes if term else None,
            expiry_at=sub.expiry_at,
            usage_observed_at=observed.observed_at if observed else None,
            sync_status=sub.sync_status,
            last_synced_at=sub.last_synced_at,
            last_error_code=sub.last_error_code,
            restriction=restriction.reason if restriction else None,
            pending=pending,
            last_failure=OperationLine(
                failed.operation_type, failed.status, failed.error_code, failed.created_at
            )
            if failed
            else None,
            can_enable=manage and not pending and sub.state == "disabled",
            can_disable=manage and not pending and disable_ok,
        )

    def customer_services(
        self, actor: VerifiedCustomerPrincipal, user_id: UUID
    ) -> tuple[Identity, list[AdminService]]:
        with Session(self.engine) as session, session.begin():
            admin = self._admin(session, actor)
            self._scope(session, admin, PermissionCode.SUBSCRIPTIONS_READ).ensure(session, user_id)
            rows = session.scalars(
                select(Subscription)
                .where(Subscription.user_id == user_id)
                .order_by(Subscription.created_at.desc(), Subscription.id)
                .limit(20)
            )
            return self._identity(session, user_id), [
                self._admin_service(session, admin, sub) for sub in rows
            ]

    def admin_service(
        self, actor: VerifiedCustomerPrincipal, subscription_id: UUID
    ) -> tuple[Identity, AdminService]:
        with Session(self.engine) as session, session.begin():
            admin = self._admin(session, actor)
            scope = self._scope(session, admin, PermissionCode.SUBSCRIPTIONS_READ)
            sub = session.get(Subscription, subscription_id)
            if sub is None:
                raise LookupError("Service not found")
            scope.ensure(session, sub.user_id)
            return self._identity(session, sub.user_id), self._admin_service(session, admin, sub)

    def toggle_service(
        self,
        actor: VerifiedCustomerPrincipal,
        subscription_id: UUID,
        *,
        enable: bool,
        business_key: UUID,
    ) -> None:
        """Existing audited enable/disable intent; the worker applies it with provider guards."""
        with Session(self.engine) as session, session.begin():
            admin = self._admin(session, actor)
            if enable:
                subscriptions.request_enable(session, admin, subscription_id, business_key)
            else:
                subscriptions.request_disable(session, admin, subscription_id, business_key)

    # ------------------------------------------------------------------ orders

    def _order_line(self, session: Session, order: ServiceOrder) -> OrderLine:
        delivery = session.get(PaidFulfillment, order.id)
        return OrderLine(
            order.id,
            session.scalar(select(Product.name).where(Product.id == order.product_id)) or "—",
            order.kind,
            order.status,
            order.service_amount_rial,
            order.created_at,
            order.purchaser_user_id != order.beneficiary_user_id,
            delivery.state if delivery else None,
            delivery.first_problem_at if delivery else None,
        )

    def customer_orders(
        self, actor: VerifiedCustomerPrincipal, user_id: UUID
    ) -> tuple[Identity, list[OrderLine]]:
        with Session(self.engine) as session, session.begin():
            require_admin_permission(
                session, self._admin(session, actor), PermissionCode.ORDERS_READ
            )
            rows = session.scalars(
                select(ServiceOrder)
                .where(
                    or_(
                        ServiceOrder.purchaser_user_id == user_id,
                        ServiceOrder.beneficiary_user_id == user_id,
                    )
                )
                .order_by(ServiceOrder.created_at.desc(), ServiceOrder.id)
                .limit(LIST_LIMIT)
            )
            return self._identity(session, user_id), [
                self._order_line(session, order) for order in rows
            ]

    def problem_orders(
        self, actor: VerifiedCustomerPrincipal, kind: Literal["manual_review", "delayed"]
    ) -> list[OrderLine]:
        with Session(self.engine) as session, session.begin():
            require_admin_permission(
                session, self._admin(session, actor), PermissionCode.ORDERS_READ
            )
            rows = session.scalars(
                select(ServiceOrder)
                .where(fulfillment_condition(kind))
                .order_by(ServiceOrder.created_at, ServiceOrder.id)
                .limit(LIST_LIMIT)
            )
            return [self._order_line(session, order) for order in rows]

    def order_card(self, actor: VerifiedCustomerPrincipal, order_id: UUID) -> OrderCard:
        with Session(self.engine) as session, session.begin():
            require_admin_permission(
                session, self._admin(session, actor), PermissionCode.ORDERS_READ
            )
            order = session.get(ServiceOrder, order_id)
            if order is None:
                raise LookupError("Order not found")
            attempt = session.scalar(
                select(PaymentAttempt)
                .where(PaymentAttempt.order_id == order_id)
                .order_by(PaymentAttempt.created_at.desc())
                .limit(1)
            )
            review = (
                session.scalar(select(PaymentReview).where(PaymentReview.attempt_id == attempt.id))
                if attempt
                else None
            )
            subscription_id = order.target_subscription_id
            delivery = session.get(PaidFulfillment, order_id)
            if subscription_id is None and delivery and delivery.operation_id:
                subscription_id = session.scalar(
                    select(ProviderOperation.subscription_id).where(
                        ProviderOperation.id == delivery.operation_id
                    )
                )
            return OrderCard(
                self._order_line(session, order),
                self._identity(session, order.purchaser_user_id),
                self._identity(session, order.beneficiary_user_id),
                order.traffic_bytes,
                order.duration_days,
                attempt.status if attempt else None,
                review.id if review else None,
                review.decision if review else None,
                subscription_id,
            )

    def error_services(self, actor: VerifiedCustomerPrincipal) -> list[AdminService]:
        with Session(self.engine) as session, session.begin():
            admin = self._admin(session, actor)
            scope = self._scope(session, admin, PermissionCode.SUBSCRIPTIONS_READ)
            rows = session.scalars(
                select(Subscription)
                .where(Subscription.state == "error", scope.user_filter(Subscription.user_id))
                .order_by(Subscription.created_at, Subscription.id)
                .limit(LIST_LIMIT)
            )
            return [self._admin_service(session, admin, sub) for sub in rows]

    def uncertain_operations(
        self, actor: VerifiedCustomerPrincipal
    ) -> list[tuple[OperationLine, UUID | None]]:
        """Uncertain provider operations; the service link is offered only when in scope."""
        with Session(self.engine) as session, session.begin():
            admin = self._admin(session, actor)
            require_admin_permission(session, admin, PermissionCode.PROVIDERS_READ)
            rows = list(
                session.execute(
                    select(ProviderOperation, Subscription.user_id)
                    .join(Subscription, Subscription.id == ProviderOperation.subscription_id)
                    .where(ProviderOperation.status == "uncertain")
                    .order_by(ProviderOperation.created_at, ProviderOperation.id)
                    .limit(LIST_LIMIT)
                ).tuples()
            )
            return [
                (
                    OperationLine(op.operation_type, op.status, op.error_code, op.created_at),
                    op.subscription_id
                    if self._visible(
                        session, admin.admin_id, PermissionCode.SUBSCRIPTIONS_READ, user_id
                    )
                    else None,
                )
                for op, user_id in rows
            ]

    # ------------------------------------------------------------------ payment reviews

    def review_queue(
        self, actor: VerifiedCustomerPrincipal, page: int, user_id: UUID | None = None
    ) -> tuple[list[ReviewLine], bool, int]:
        """Pending reviews oldest first; per customer, also the latest decided ones."""
        from flexvpn import sms_config

        with Session(self.engine) as session, session.begin():
            sms_config.authorize(
                session, self._admin(session, actor), PermissionCode.PAYMENT_REVIEW_READ
            )
            payer = func.coalesce(ServiceOrder.purchaser_user_id, WalletTopup.user_id)
            base = (
                select(PaymentReview, payer, PaymentAttempt)
                .join(PaymentAttempt, PaymentAttempt.id == PaymentReview.attempt_id)
                .outerjoin(ServiceOrder, ServiceOrder.id == PaymentAttempt.order_id)
                .outerjoin(WalletTopup, WalletTopup.id == PaymentAttempt.topup_id)
            )
            where: list[ColumnElement[bool]]
            order: tuple[Any, ...]
            if user_id is None:
                where = [PaymentReview.decision.is_(None)]
                order = (PaymentReview.created_at, PaymentReview.id)
            else:
                where = [payer == user_id]
                order = (PaymentReview.decision.is_not(None), PaymentReview.created_at.desc())
            total = int(
                session.scalar(
                    select(func.count())
                    .select_from(PaymentReview)
                    .join(PaymentAttempt, PaymentAttempt.id == PaymentReview.attempt_id)
                    .outerjoin(ServiceOrder, ServiceOrder.id == PaymentAttempt.order_id)
                    .outerjoin(WalletTopup, WalletTopup.id == PaymentAttempt.topup_id)
                    .where(*where)
                )
                or 0
            )
            page = max(page, 0)
            rows = list(
                session.execute(
                    base.where(*where)
                    .order_by(*order)
                    .offset(page * QUEUE_PAGE)
                    .limit(QUEUE_PAGE + 1)
                ).tuples()
            )
            return (
                [
                    ReviewLine(
                        review.id,
                        self._identity(session, purchaser),
                        attempt.expected_amount_rial,
                        review.created_at,
                        review.decision,
                    )
                    for review, purchaser, attempt in rows[:QUEUE_PAGE]
                ],
                len(rows) > QUEUE_PAGE,
                total,
            )

    def review_card(self, actor: VerifiedCustomerPrincipal, review_id: UUID) -> ReviewCard:
        with Session(self.engine) as session, session.begin():
            admin = self._admin(session, actor)
            view = payment_review.read_review(session, admin, review_id)
            order = session.get(ServiceOrder, view.order_id) if view.order_id else None
            topup = session.get(WalletTopup, view.topup_id) if view.topup_id else None
            attempt = session.get(PaymentAttempt, view.attempt_id)
            assert attempt is not None and (order is not None or topup is not None)
            sms = tuple(
                SmsLine(
                    UUID(str(item["event_id"])),
                    str(parsed.get("category")) if isinstance(parsed, dict) else None,
                    parsed.get("amount_rial")
                    if isinstance(parsed, dict) and isinstance(parsed.get("amount_rial"), int)
                    else None,
                    item["device_received_at"] or item["ingested_at"],  # type: ignore[arg-type]
                    bool(item["is_test"]),
                    bool(item.get("selectable")),
                )
                for item in view.sms
                for parsed in (item.get("parsed"),)
            )
            access = effective_access(session, admin.admin_id)
            allowed = tuple(
                action
                for action, code in DECISION_PERMISSIONS.items()
                if access.scopes.get(code) is Scope.GLOBAL
            )
            return ReviewCard(
                id=view.id,
                order_id=order.id if order else None,
                customer=self._identity(session, view.customer_id),
                product_name=(
                    session.scalar(select(Product.name).where(Product.id == order.product_id))
                    or "—"
                    if order
                    else "شارژ کیف پول"
                ),
                order_kind=order.kind if order else "topup",
                order_status=order.status if order else f"topup_{topup.status}" if topup else "",
                bank_name=attempt.bank_name,
                expected_amount_rial=view.expected_amount_rial,
                deadline=view.deadline,
                created_at=session.scalar(
                    select(PaymentReview.created_at).where(PaymentReview.id == review_id)
                )
                or view.deadline,
                reasons=tuple(view.reasons),
                receipts=int(
                    session.scalar(
                        select(func.count())
                        .select_from(PaymentReceipt)
                        .where(PaymentReceipt.attempt_id == attempt.id)
                    )
                    or 0
                ),
                late_claim_at=view.late_claim_at,
                sms=sms,
                decision=view.decision,
                decided_at=view.decided_at,
                actual_amount_rial=view.actual_amount_rial,
                allowed=allowed if view.decision is None else (),
                other_credits=len(view.other_credits),
            )

    def decide_review(
        self,
        actor: VerifiedCustomerPrincipal,
        review_id: UUID,
        data: payment_review.DecisionInput,
        *,
        key: str,
    ) -> None:
        """The authoritative review workflow; each outcome keeps its own exact permission."""
        with Session(self.engine) as session, session.begin():
            admin = self._admin(session, actor)
            payment_review.decide_review(session, admin, review_id, data, key=key)

    def quick_decide(
        self,
        actor: VerifiedCustomerPrincipal,
        review_id: UUID,
        action: payment_review.QuickAction,
        reason: str | None = None,
    ) -> None:
        """One-tap decision from a review notice (Stage 3A); the domain rechecks everything."""
        with Session(self.engine) as session, session.begin():
            admin = self._admin(session, actor)
            payment_review.quick_decide(session, admin, review_id, action, reason=reason)

    def quick_reason_open(self, actor: VerifiedCustomerPrincipal, review_id: UUID) -> None:
        """Before asking for a rejection reason: the admin may reject and nobody decided yet."""
        from flexvpn import sms_config

        with Session(self.engine) as session, session.begin():
            admin = self._admin(session, actor)
            sms_config.authorize(session, admin, PermissionCode.PAYMENT_REJECT)
            review = session.get(PaymentReview, review_id)
            if review is None:
                raise LookupError("Review not found")
            if review.decision is not None:
                raise payment_review.DecisionConflict("already_decided")

    # ------------------------------------------------------------------ wallets

    def wallet_card(self, actor: VerifiedCustomerPrincipal, user_id: UUID) -> WalletCard:
        with Session(self.engine) as session, session.begin():
            admin = self._admin(session, actor)
            data = wallet_view(session, admin, user_id)
            cash, promo = data["cash"], data["promotional"]
            holds, events = data["holds"], data["events"]
            assert isinstance(cash, dict) and isinstance(promo, dict)
            assert isinstance(holds, list) and isinstance(events, list)
            rows = []
            for event in events[:5]:
                details = event["details"] if isinstance(event["details"], dict) else {}
                amount = details.get("amount_rial")
                rows.append(
                    (
                        str(event["action"]),
                        amount if isinstance(amount, int) else None,
                        str(event["reason"]),
                        event["created_at"],
                    )
                )
            return WalletCard(
                self._identity(session, user_id),
                int(cash["available_rial"]),
                int(cash["held_rial"]),
                int(promo["available_rial"]),
                int(promo["held_rial"]),
                len(holds),
                tuple(rows),
                effective_access(session, admin.admin_id).scopes.get(
                    PermissionCode.WALLET_ADMIN_ADJUST
                )
                is Scope.GLOBAL,
            )

    def cash_grant(
        self,
        actor: VerifiedCustomerPrincipal,
        user_id: UUID,
        *,
        amount_rial: int,
        reason: str,
        key: str,
    ) -> UUID:
        """Manual CASH credit only: never a payment decision, promotion or debit."""
        with Session(self.engine) as session, session.begin():
            return customer_controls.adjust_wallet(
                session,
                self._admin(session, actor),
                key=key,
                data=customer_controls.WalletAdjustmentInput(
                    user_id=user_id,
                    action="cash_grant",
                    amount_rial=amount_rial,
                    reason=reason,
                    source="manual",
                ),
            )

    # ------------------------------------------------------------------ test offers

    def trial_card(self, actor: VerifiedCustomerPrincipal, user_id: UUID) -> TrialCard:
        """One customer's trial status (P5-U11): no list of unrelated or disabled offers."""
        with Session(self.engine) as session, session.begin():
            admin = self._admin(session, actor)
            require_admin_permission(session, admin, PermissionCode.TRIALS_READ)
            identity = self._identity(session, user_id)
            claimable = {item.id for item in self._available_test_offers(session, user_id)}

            def name_of(offer_id: UUID) -> str:
                value = session.scalar(
                    select(TestOfferVersion.display_name)
                    .where(TestOfferVersion.offer_id == offer_id)
                    .order_by(TestOfferVersion.version_number.desc())
                    .limit(1)
                )
                return value or "تست"

            def state_of(grant: TestGrant) -> str | None:
                return session.scalar(
                    select(Subscription.state)
                    .join(ProviderOperation, ProviderOperation.subscription_id == Subscription.id)
                    .join(
                        TestGrantOperation, TestGrantOperation.operation_id == ProviderOperation.id
                    )
                    .where(TestGrantOperation.grant_id == grant.id)
                )

            lines = []
            for offer in session.scalars(
                select(TestOffer).order_by(TestOffer.display_order, TestOffer.id).limit(10)
            ):
                generation = int(
                    session.scalar(
                        select(func.count())
                        .select_from(TestOfferReset)
                        .where(
                            TestOfferReset.user_id == user_id,
                            or_(
                                TestOfferReset.offer_id == offer.id,
                                TestOfferReset.offer_id.is_(None),
                            ),
                        )
                    )
                    or 0
                )
                grant = session.scalar(
                    select(TestGrant).where(
                        TestGrant.user_id == user_id,
                        TestGrant.offer_id == offer.id,
                        TestGrant.reset_generation == generation,
                    )
                )
                if grant is None and offer.id not in claimable:
                    continue  # neither used in this cycle nor available to this customer
                lines.append(
                    TrialLine(
                        offer.id,
                        name_of(offer.id),
                        offer.enabled,
                        grant.created_at if grant else None,
                        state_of(grant) if grant else None,
                        offer.id in claimable,
                    )
                )
            last = session.scalar(
                select(TestGrant)
                .where(TestGrant.user_id == user_id)
                .order_by(TestGrant.created_at.desc())
                .limit(1)
            )
            latest = (
                TrialHistory(name_of(last.offer_id), last.created_at, state_of(last))
                if last is not None
                else None
            )
            resets = int(
                session.scalar(
                    select(func.count())
                    .select_from(TestOfferReset)
                    .where(TestOfferReset.user_id == user_id)
                )
                or 0
            )
            can_reset = (
                effective_access(session, admin.admin_id).scopes.get(PermissionCode.TRIALS_MANAGE)
                is Scope.GLOBAL
            )
            return TrialCard(identity, tuple(lines), resets, can_reset, latest)

    def reset_trial(
        self,
        actor: VerifiedCustomerPrincipal,
        user_id: UUID,
        *,
        offer_id: UUID | None,
        reason: str,
        key: str,
    ) -> UUID:
        with Session(self.engine) as session, session.begin():
            return offers_domain.reset(
                session,
                self._admin(session, actor),
                user_id,
                offer_id=offer_id,
                reason=reason,
                key=key,
            )

    # ------------------------------------------------------------------ catalog stock

    @staticmethod
    def _stock_line(session: Session, product: Product, category: str) -> StockLine:
        row = session.get(ProductInventory, product.id)
        return StockLine(
            product.id,
            product.name,
            category,
            bool(row and row.enabled),
            row.available if row else 0,
            row.reserved if row else 0,
            row.consumed if row else 0,
        )

    # ------------------------------------------------------------------ free manual services

    def free_preview(
        self, actor: VerifiedCustomerPrincipal, product_id: UUID, user_id: UUID
    ) -> FreePreview:
        """What a free service would grant; read-only, rechecked again at creation."""
        from flexvpn.catalog import resolve_current_version

        with Session(self.engine) as session, session.begin():
            admin = self._admin(session, actor)
            self._free_scope(session, admin).ensure(session, user_id)
            if not recipient_available(session, user_id):
                raise LookupError("Customer unavailable")
            product = session.get(Product, product_id)
            version = resolve_current_version(session, product_id)
            if product is None or version is None:
                raise ValueError("Plan unavailable")
            category = session.scalar(
                select(ProductCategory.name).where(ProductCategory.id == product.category_id)
            )
            return FreePreview(
                product.id,
                product.name,
                version.traffic_bytes,
                version.duration_days,
                self._identity(session, user_id),
                user_id == actor.user_id,
                self._stock_line(session, product, category or ""),
            )

    def create_free_service(
        self,
        actor: VerifiedCustomerPrincipal,
        product_id: UUID,
        user_id: UUID,
        *,
        reason: str,
        key: str,
    ) -> UUID:
        """The authoritative manual-service pipeline under subscriptions.manual_free."""
        from flexvpn.provider_config import resolve_mapping
        from flexvpn.provisioning import ManualServiceInput, create_manual_service

        with Session(self.engine) as session, session.begin():
            admin = self._admin(session, actor)
            self._free_scope(session, admin).ensure(session, user_id)
            _, mapping, _ = resolve_mapping(session, product_id)
            if mapping.profile_id is None:
                raise ValueError("Plan has no provisioning profile")
            return create_manual_service(
                session,
                admin,
                key=key,
                data=ManualServiceInput(
                    user_id=user_id,
                    product_id=product_id,
                    profile_id=mapping.profile_id,
                    reason=reason,
                ),
                permission=PermissionCode.SUBSCRIPTIONS_MANUAL_FREE,
            )

    def manual_status(
        self, actor: VerifiedCustomerPrincipal, subscription_id: UUID
    ) -> ManualStatus:
        """Delivery status of a free service for its creator (or a service reader)."""
        with Session(self.engine) as session, session.begin():
            admin = self._admin(session, actor)
            sub = session.get(Subscription, subscription_id)
            manual = session.scalar(
                select(ManualService).where(ManualService.subscription_id == subscription_id)
            )
            if sub is None or manual is None:
                raise LookupError("Service not found")
            readable = self._visible(
                session, admin.admin_id, PermissionCode.SUBSCRIPTIONS_READ, sub.user_id
            )
            if not readable:
                self._free_scope(session, admin).ensure(session, sub.user_id)
                if manual.actor_admin_id != admin.admin_id:
                    raise LookupError("Service not found")
            operation = session.scalar(
                select(ProviderOperation)
                .where(ProviderOperation.subscription_id == sub.id)
                .order_by(ProviderOperation.created_at)
                .limit(1)
            )
            return ManualStatus(
                sub.id,
                self._identity(session, sub.user_id),
                sub.state,
                operation.status if operation else None,
                operation.error_code if operation else sub.last_error_code,
            )

    # ------------------------------------------------------------------ status and problems

    def overview(self, actor: VerifiedCustomerPrincipal) -> Overview:
        """Mission Control signals with the same permission rules as the Web adapter."""
        from flexvpn.operations_api import OVERVIEW_PERMISSIONS

        with Session(self.engine) as session, session.begin():
            admin = self._admin(session, actor)
            access = effective_access(session, admin.admin_id)
            if not access.is_owner and not access.permissions & OVERVIEW_PERMISSIONS:
                raise PermissionDenied("Operations permission required")
            return build_overview(session, admin.admin_id, None)

    def system_status(
        self, actor: VerifiedCustomerPrincipal
    ) -> tuple[Overview, dict[str, bool] | None]:
        overview = self.overview(actor)
        probe = self.readiness
        readiness = None
        if probe is not None:
            try:
                readiness = probe()
            except Exception:  # noqa: BLE001 - shown as unavailable, never as healthy
                readiness = None
        return overview, readiness

    def sales_summary(self, actor: VerifiedCustomerPrincipal) -> Dashboard:
        """The business dashboard behind «گزارش فروش» (same permission as the web Admin)."""
        with Session(self.engine) as session, session.begin():
            require_admin_permission(
                session, self._admin(session, actor), PermissionCode.BUSINESS_DASHBOARD_READ
            )
            return dashboard(session)

    def pending_review_count(self, actor: VerifiedCustomerPrincipal) -> int | None:
        with Session(self.engine) as session:
            try:
                admin = self._admin(session, actor)
            except (AuthenticationRequired, PermissionError):
                return None
            scope = permission_scope(session, admin.admin_id, PermissionCode.PAYMENT_REVIEW_READ)
            if scope is not Scope.GLOBAL:
                return None
            return int(
                session.scalar(
                    select(func.count()).select_from(
                        select(PaymentReview.id)
                        .where(PaymentReview.decision.is_(None))
                        .limit(100)
                        .subquery()
                    )
                )
                or 0
            )

    # ------------------------------------------------------------- sale destinations (#101)

    DESTINATION_PAGE = 8

    def _destination_admin(self, session: Session, actor: VerifiedCustomerPrincipal) -> Any:
        admin = self._admin(session, actor)
        require_admin_permission(session, admin, PermissionCode.PRICING_MANAGE)
        require_admin_permission(session, admin, PermissionCode.PROVIDERS_MANAGE)
        return admin

    def destination_products(
        self, actor: VerifiedCustomerPrincipal, page: int
    ) -> tuple[list[DestinationProduct], int]:
        """Products with a published plan and the name of where they sell now."""
        with Session(self.engine) as session:
            self._destination_admin(session, actor)
            rows = sorted(self._all_products(session), key=lambda item: (item.name, item.id))
            size = self.DESTINATION_PAGE
            return rows[page * size : (page + 1) * size], len(rows)

    def destination_choices(
        self, actor: VerifiedCustomerPrincipal, product_id: UUID, page: int
    ) -> tuple[DestinationProduct, list[DestinationChoice], int]:
        """Sellable destinations on the connections taking new services: PasarGuard Groups and
        X-UI Inbounds (only synchronized, enabled, sellable ones)."""
        from flexvpn.models import ProviderConnection, ProviderGroup

        with Session(self.engine) as session:
            self._destination_admin(session, actor)
            current = next(
                (item for item in self._all_products(session) if item.id == product_id), None
            )
            if current is None:
                raise LookupError("Product not found")
            rows = session.execute(
                select(ProviderGroup.id, ProviderGroup.name, ProviderConnection.provider_type)
                .join(
                    ProviderConnection,
                    ProviderConnection.id == ProviderGroup.provider_connection_id,
                )
                .where(
                    ProviderConnection.enabled.is_(True),
                    ProviderConnection.new_services.is_(True),
                    ProviderGroup.enabled.is_(True),
                    ProviderGroup.verified_at.is_not(None),
                    ProviderGroup.verified_origin == ProviderConnection.endpoint,
                )
                .order_by(ProviderConnection.provider_type, ProviderGroup.name, ProviderGroup.id)
            ).all()
            size = self.DESTINATION_PAGE
            choices = [DestinationChoice(*row) for row in rows[page * size : (page + 1) * size]]
            return current, choices, len(rows)

    def _all_products(self, session: Session) -> list[DestinationProduct]:
        from flexvpn.models import Product, ProductProviderMapping, ProductVersion, ProviderGroup

        return [
            DestinationProduct(*row)
            for row in session.execute(
                select(Product.id, Product.name, ProviderGroup.name)
                .join(ProductVersion, ProductVersion.product_id == Product.id)
                .join(
                    ProductProviderMapping,
                    ProductProviderMapping.product_version_id == ProductVersion.id,
                )
                .join(ProviderGroup, ProviderGroup.id == ProductProviderMapping.provider_group_id)
                .where(
                    ProductVersion.is_current.is_(True),
                    ProductProviderMapping.enabled.is_(True),
                    Product.state != "archived",
                )
            ).all()
        ]

    def set_destination(
        self, actor: VerifiedCustomerPrincipal, product_id: UUID, group_id: UUID
    ) -> str:
        """The same backend path as Flex OS (`catalog.change_destination`): new sales only."""
        from flexvpn import catalog
        from flexvpn.models import ProviderGroup

        with Session(self.engine) as session, session.begin():
            admin = self._destination_admin(session, actor)
            catalog.change_destination(session, admin, product_id, group_id)
            group = session.get(ProviderGroup, group_id)
            assert group is not None
            return group.name

    async def sync_xui_destinations(self, actor: VerifiedCustomerPrincipal) -> int:
        """Fetch the X-UI panel's inbounds again (the same synchronization as Flex OS)."""
        import asyncio

        from flexvpn.models import ProviderConnection
        from flexvpn.provisioning import refresh_groups

        def connection_id() -> UUID:
            with Session(self.engine) as session:
                self._destination_admin(session, actor)
                found = session.scalar(
                    select(ProviderConnection.id).where(
                        ProviderConnection.provider_type == "xui",
                        ProviderConnection.enabled.is_(True),
                        ProviderConnection.new_services.is_(True),
                    )
                )
                if found is None:
                    raise LookupError("No X-UI panel")
                return found

        target = await asyncio.to_thread(connection_id)
        with Session(self.engine) as session:
            admin = self._admin(session, actor)
            groups = await refresh_groups(session, admin, target)
            session.commit()
            return sum(1 for group in groups if group.enabled)
