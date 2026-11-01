"""Phase 6 bot facade: wallet, top-up, transfers, funding choice and payment details.

Each method opens a short transaction around the authoritative domain service and returns
detached presentation values; no Telegram or provider I/O happens inside a transaction.
"""

from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlencode
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn import customer_history, customer_wallet, wallet
from flexvpn.bootstrap import BootstrapConfig
from flexvpn.customer_controls import SupportConfiguration, customer_content
from flexvpn.identity import VerifiedCustomerPrincipal, require_customer
from flexvpn.models import (
    GiftConfirmation,
    OrderFunding,
    PaymentAttempt,
    ServiceOrder,
)


@dataclass(frozen=True)
class WalletOverview:
    cash_rial: int
    promotional_rial: int
    held_rial: int
    topup_enabled: bool
    topup_min_rial: int | None
    topup_max_rial: int | None
    topup_presets_rial: tuple[int, ...]
    bonus_enabled: bool
    transfer_enabled: bool
    telegram_id: int
    support: SupportConfiguration


@dataclass(frozen=True)
class FundingOptions:
    order_id: UUID
    amount_rial: int
    cash_rial: int
    promotional_rial: int
    gift: bool
    # Set once the order already has a funding choice (it cannot change afterwards).
    funded_mode: str | None


@dataclass(frozen=True)
class PaymentDetail:
    """Customer-facing payment state of one order or top-up, from authoritative rows."""

    # unpaid | awaiting | in_review | late_review | rejected | cash_credited | expired | paid |
    # delivered | manual_review | closed | lapsed — see `customer_history.target_state`.
    state: str
    reason: str | None = None
    cash_credited_rial: int | None = None


class WalletMixin:
    engine: Engine
    config: BootstrapConfig

    def wallet_overview(self, actor: VerifiedCustomerPrincipal) -> WalletOverview:
        from flexvpn.models import TelegramIdentity

        with Session(self.engine) as session:
            user_id = require_customer(session, actor)
            balances = {item.source.value: item for item in wallet.read_wallets(session, actor)}
            _, config = customer_wallet.wallet_configuration(session)
            telegram_id = session.scalar(
                select(TelegramIdentity.telegram_id).where(TelegramIdentity.user_id == user_id)
            )
            assert telegram_id is not None
            return WalletOverview(
                balances["cash"].available_balance_rial,
                balances["promotional"].available_balance_rial,
                balances["cash"].held_amount_rial + balances["promotional"].held_amount_rial,
                config.topup_enabled,
                config.topup_min_rial,
                config.topup_max_rial,
                tuple(config.topup_presets_rial),
                config.bonus_enabled,
                config.transfer_enabled,
                telegram_id,
                SupportConfiguration.model_validate(customer_content(session, actor, "support")),
            )

    def wallet_history(
        self, actor: VerifiedCustomerPrincipal, page: int, size: int = 8
    ) -> tuple[list[customer_wallet.HistoryItem], bool]:
        with Session(self.engine) as session:
            return customer_wallet.history(session, actor, limit=size, offset=max(0, page) * size)

    def topup_quote(self, actor: VerifiedCustomerPrincipal, amount_rial: int) -> tuple[int, int]:
        with Session(self.engine) as session:
            require_customer(session, actor)
            return customer_wallet.topup_quote(session, amount_rial)

    def create_topup(
        self, actor: VerifiedCustomerPrincipal, amount_rial: int, *, key: str
    ) -> customer_wallet.TopupView:
        with Session(self.engine) as session, session.begin():
            return customer_wallet.create_topup(session, actor, key=key, amount_rial=amount_rial)

    def topup(self, actor: VerifiedCustomerPrincipal, topup_id: UUID) -> customer_wallet.TopupView:
        with Session(self.engine) as session:
            return customer_wallet.read_topup(session, actor, topup_id)

    def cancel_topup(
        self, actor: VerifiedCustomerPrincipal, topup_id: UUID, *, key: str
    ) -> customer_wallet.TopupView:
        with Session(self.engine) as session, session.begin():
            return customer_wallet.cancel_topup(session, actor, topup_id, key=key)

    def payment_url(self, token: str, bot_username: str | None) -> str:
        query = {"checkout": token}
        if bot_username:
            query["bot"] = bot_username
        return f"{self.config.payment_url}/?{urlencode(query)}"

    def topup_payment(
        self, actor: VerifiedCustomerPrincipal, topup_id: UUID, bot_username: str | None
    ) -> str:
        """Mini App URL for the live (or freshly quoted) exact-amount top-up attempt."""
        with Session(self.engine) as session:
            key = customer_wallet.topup_attempt_key(session, actor, topup_id)
        with Session(self.engine) as session, session.begin():
            attempt_id = customer_wallet.create_topup_attempt(session, actor, topup_id, key=key)
            attempt = session.get(PaymentAttempt, attempt_id)
            assert attempt is not None
            token = attempt.public_token
        return self.payment_url(token, bot_username)

    def topup_detail(self, actor: VerifiedCustomerPrincipal, topup_id: UUID) -> PaymentDetail:
        with Session(self.engine) as session:
            return payment_detail(customer_history.topup_detail(session, actor, topup_id))

    @staticmethod
    def _attempt_detail(session: Session, target: object, state: str | None) -> PaymentDetail:
        """Customer state of the latest attempt matching `target` (shared state rules)."""
        from flexvpn.sms_config import now

        attempts = customer_history._attempts_for(session, target)
        records = customer_history._attempt_records(session, attempts[-1:], now(session))
        if not records:
            return PaymentDetail("unpaid")
        latest = records[-1]
        result = latest.state
        if result in {"accepted", "late_review"}:
            result = "in_review"
        elif result == "cancelled" or (result == "awaiting" and state == "expired"):
            result = "expired"
        return PaymentDetail(result, latest.reason, latest.cash_credited_rial)

    def order_detail(self, actor: VerifiedCustomerPrincipal, order_id: UUID) -> PaymentDetail:
        with Session(self.engine) as session:
            return payment_detail(customer_history.order_detail(session, actor, order_id))

    def history_page(
        self, actor: VerifiedCustomerPrincipal, kind_filter: str, page: int
    ) -> tuple[list[customer_history.HistoryItem], bool]:
        with Session(self.engine) as session:
            return customer_history.history_page(session, actor, kind_filter=kind_filter, page=page)

    def order_history(
        self, actor: VerifiedCustomerPrincipal, order_id: UUID
    ) -> customer_history.HistoryDetail:
        with Session(self.engine) as session:
            return customer_history.order_detail(session, actor, order_id)

    def topup_history(
        self, actor: VerifiedCustomerPrincipal, topup_id: UUID
    ) -> customer_history.HistoryDetail:
        with Session(self.engine) as session:
            return customer_history.topup_detail(session, actor, topup_id)

    def history_support(self, actor: VerifiedCustomerPrincipal, attempt_id: UUID) -> str:
        """Short title of one of the customer's own attempts, for a linked payment ticket."""
        from flexvpn.payment_review import payer
        from flexvpn.payments import attempt_purpose

        with Session(self.engine) as session:
            user_id = require_customer(session, actor)
            attempt = session.get(PaymentAttempt, attempt_id)
            if attempt is None or payer(session, attempt) != user_id:
                raise LookupError("Attempt not found")
            return attempt_purpose(session, attempt)[1]

    def funding_options(self, actor: VerifiedCustomerPrincipal, order_id: UUID) -> FundingOptions:
        with Session(self.engine) as session:
            user_id = require_customer(session, actor)
            order = session.get(ServiceOrder, order_id)
            if order is None or order.purchaser_user_id != user_id:
                raise LookupError("Order not found")
            if order.status not in {"pending", "reserved"}:
                raise ValueError("Order is not payable")
            balances = {item.source.value: item for item in wallet.read_wallets(session, actor)}
            funding = session.get(OrderFunding, order_id)
            return FundingOptions(
                order.id,
                order.service_amount_rial,
                balances["cash"].available_balance_rial,
                balances["promotional"].available_balance_rial,
                order.purchaser_user_id != order.beneficiary_user_id
                or session.get(GiftConfirmation, order.id) is not None,
                funding.mode if funding else None,
            )

    def transfer_allowance(self, actor: VerifiedCustomerPrincipal) -> dict[str, int]:
        with Session(self.engine) as session:
            return customer_wallet.transfer_allowance(session, actor)

    def transfer_recipient(
        self, actor: VerifiedCustomerPrincipal, telegram_id: int
    ) -> customer_wallet.TransferRecipient:
        with Session(self.engine) as session:
            return customer_wallet.resolve_transfer_recipient(session, actor, telegram_id)

    def create_transfer(
        self, actor: VerifiedCustomerPrincipal, telegram_id: int, amount_rial: int, *, key: str
    ) -> customer_wallet.TransferView:
        with Session(self.engine) as session, session.begin():
            return customer_wallet.create_transfer(
                session,
                actor,
                key=key,
                recipient_telegram_id=telegram_id,
                amount_rial=amount_rial,
            )

    def account_summary(self, actor: VerifiedCustomerPrincipal) -> customer_wallet.AccountSummary:
        with Session(self.engine) as session:
            return customer_wallet.account_summary(session, actor)

    def payment_support(self, actor: VerifiedCustomerPrincipal, token: str) -> tuple[UUID, str]:
        """(attempt id, short title) for a verified Mini App payment-support reference."""
        from flexvpn.checkout_experience import resolve_support_handoff
        from flexvpn.payments import attempt_purpose

        with Session(self.engine) as session:
            attempt_id = resolve_support_handoff(session, actor, token)
            attempt = session.get(PaymentAttempt, attempt_id)
            assert attempt is not None
            return attempt_id, attempt_purpose(session, attempt)[1]


def payment_detail(detail: customer_history.HistoryDetail) -> PaymentDetail:
    latest = detail.latest
    if latest is None:
        return PaymentDetail(detail.state)
    return PaymentDetail(
        detail.state,
        latest.reason if detail.state == "rejected" else None,
        latest.cash_credited_rial if detail.state == "cash_credited" else None,
    )


def joined_text(value: datetime) -> str:
    from flexvpn.telegram_bot.formatting import jalali_date

    return jalali_date(value)
