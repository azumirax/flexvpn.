"""Verified Telegram Mini App exchange for one payment attempt only."""

import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qsl
from uuid import UUID

from aiogram.utils.web_app import WebAppUser
from pydantic import SecretStr, ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from flexvpn.identity import VerifiedCustomerPrincipal, require_customer
from flexvpn.models import (
    CustomerPaymentSession,
    PaymentAttempt,
    PaymentPolicyVersion,
    ServiceOrder,
    TelegramIdentity,
    WalletTopup,
)
from flexvpn.sms_config import pipeline_lock

MAX_INIT_DATA_BYTES = 8192
FUTURE_TOLERANCE_SECONDS = 30


class PaymentAuthenticationRequired(Exception):
    pass


@dataclass(frozen=True)
class VerifiedTelegramWebAppPrincipal:
    user: WebAppUser
    init_data_digest: str
    authenticated_at: datetime


@dataclass(frozen=True)
class PaymentSessionPrincipal:
    actor: VerifiedCustomerPrincipal
    session_id: UUID
    order_id: UUID | None
    attempt_id: UUID
    checkout_token: SecretStr
    expires_at: datetime


@dataclass(frozen=True)
class IssuedPaymentSession:
    principal: PaymentSessionPrincipal
    credential: SecretStr


def verify_telegram_init_data(
    init_data: str,
    bot_token: SecretStr,
    *,
    max_age_seconds: int,
    current_time: datetime | None = None,
) -> VerifiedTelegramWebAppPrincipal:
    """Validate Telegram's bot-token HMAC before trusting any embedded identity."""
    if (
        not isinstance(init_data, str)
        or not init_data
        or len(init_data.encode("utf-8")) > MAX_INIT_DATA_BYTES
        or type(max_age_seconds) is not int
        or not 60 <= max_age_seconds <= 600
    ):
        raise PaymentAuthenticationRequired("Payment authentication required")
    try:
        pairs = parse_qsl(
            init_data,
            keep_blank_values=True,
            strict_parsing=True,
            max_num_fields=64,
        )
    except (UnicodeError, ValueError):
        raise PaymentAuthenticationRequired("Payment authentication required") from None
    if len({key for key, _ in pairs}) != len(pairs):
        raise PaymentAuthenticationRequired("Payment authentication required")
    values = dict(pairs)
    supplied_hash = values.pop("hash", None)
    if supplied_hash is None or re.fullmatch(r"[0-9a-f]{64}", supplied_hash) is None:
        raise PaymentAuthenticationRequired("Payment authentication required")
    data_check_string = "\n".join(f"{key}={values[key]}" for key in sorted(values))
    token = bot_token.get_secret_value()
    secret = hmac.new(b"WebAppData", token.encode("utf-8"), hashlib.sha256).digest()
    expected_hash = hmac.new(secret, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(supplied_hash, expected_hash):
        raise PaymentAuthenticationRequired("Payment authentication required")
    auth_date = values.get("auth_date", "")
    query_id = values.get("query_id")
    if not auth_date.isascii() or not auth_date.isdigit():
        raise PaymentAuthenticationRequired("Payment authentication required")
    if query_id is not None and (
        not 1 <= len(query_id) <= 128 or any(character.isspace() for character in query_id)
    ):
        raise PaymentAuthenticationRequired("Payment authentication required")
    try:
        authenticated_at = datetime.fromtimestamp(int(auth_date), UTC)
    except (OSError, OverflowError, ValueError):
        raise PaymentAuthenticationRequired("Payment authentication required") from None
    checked_at = current_time or datetime.now(UTC)
    if checked_at.tzinfo is None:
        raise TypeError("Aware current time required")
    age = (checked_at - authenticated_at).total_seconds()
    if age < -FUTURE_TOLERANCE_SECONDS or age > max_age_seconds:
        raise PaymentAuthenticationRequired("Payment authentication required")
    # Mini App `user` is a WebAppUser, not a Bot API User: Telegram omits `is_bot` there, so
    # the Bot API model (where it is required) would reject every real client.
    try:
        user = WebAppUser.model_validate_json(values.get("user", ""))
    except (ValidationError, ValueError):
        raise PaymentAuthenticationRequired("Payment authentication required") from None
    if user.is_bot or not 0 < user.id < 2**63:
        raise PaymentAuthenticationRequired("Payment authentication required")
    return VerifiedTelegramWebAppPrincipal(
        user=user,
        init_data_digest=hashlib.sha256(data_check_string.encode("utf-8")).hexdigest(),
        authenticated_at=authenticated_at,
    )


def issue_payment_session(
    session: Session,
    verified: VerifiedTelegramWebAppPrincipal,
    checkout_token: str,
) -> IssuedPaymentSession:
    """The session ends with the payment deadline, or, opened after it, with the late-payment
    window (late receipt or claim). Both come from the attempt, so reopening never extends them;
    past both, the page is closed and payment support is reached from the bot."""
    if not session.in_transaction():
        raise ValueError("Session creation requires a caller-owned transaction")
    if not isinstance(verified, VerifiedTelegramWebAppPrincipal):
        raise TypeError("Verified Telegram Web App principal required")
    if re.fullmatch(r"[A-Za-z0-9_-]{43}", checkout_token) is None:
        raise PaymentAuthenticationRequired("Payment authentication required")
    pipeline_lock(session)
    if session.scalar(
        select(CustomerPaymentSession.id).where(
            CustomerPaymentSession.init_data_digest == verified.init_data_digest
        )
    ):
        raise PaymentAuthenticationRequired("Payment authentication required")
    identity = session.scalar(
        select(TelegramIdentity)
        .where(TelegramIdentity.telegram_id == verified.user.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if identity is None:
        raise PaymentAuthenticationRequired("Payment authentication required")
    actor = VerifiedCustomerPrincipal(identity.user_id)
    try:
        user_id = require_customer(session, actor)
    except PermissionError:
        raise PaymentAuthenticationRequired("Payment authentication required") from None
    attempt = session.scalar(
        select(PaymentAttempt)
        .outerjoin(ServiceOrder, ServiceOrder.id == PaymentAttempt.order_id)
        .outerjoin(WalletTopup, WalletTopup.id == PaymentAttempt.topup_id)
        .where(
            PaymentAttempt.public_token == checkout_token,
            or_(ServiceOrder.purchaser_user_id == user_id, WalletTopup.user_id == user_id),
        )
        .with_for_update(of=PaymentAttempt)
        .execution_options(populate_existing=True)
    )
    if attempt is None:
        raise PaymentAuthenticationRequired("Payment authentication required")
    current = session.scalar(select(func.clock_timestamp()))
    assert isinstance(current, datetime)
    policy = session.get(PaymentPolicyVersion, attempt.policy_version_id)
    assert policy is not None
    expires_at = (
        attempt.deadline
        if current < attempt.deadline
        else attempt.deadline + timedelta(seconds=policy.late_window_seconds)
    )
    if expires_at <= current:
        raise PaymentAuthenticationRequired("Payment authentication required")
    credential = "fvps_" + secrets.token_urlsafe(32)
    stored = CustomerPaymentSession(
        user_id=user_id,
        order_id=attempt.order_id,
        attempt_id=attempt.id,
        credential_digest=hashlib.sha256(credential.encode("ascii")).hexdigest(),
        init_data_digest=verified.init_data_digest,
        created_at=current,
        expires_at=expires_at,
    )
    session.add(stored)
    session.flush()
    return IssuedPaymentSession(
        principal=PaymentSessionPrincipal(
            actor=actor,
            session_id=stored.id,
            order_id=stored.order_id,
            attempt_id=stored.attempt_id,
            checkout_token=SecretStr(checkout_token),
            expires_at=stored.expires_at,
        ),
        credential=SecretStr(credential),
    )


def authenticate_payment_session(
    session: Session,
    credential: str | None,
    *,
    expected_order_id: UUID | None = None,
    expected_attempt_id: UUID | None = None,
) -> PaymentSessionPrincipal:
    if credential is None or re.fullmatch(r"fvps_[A-Za-z0-9_-]{43}", credential) is None:
        raise PaymentAuthenticationRequired("Payment authentication required")
    current = session.scalar(select(func.clock_timestamp()))
    assert isinstance(current, datetime)
    stored = session.scalar(
        select(CustomerPaymentSession)
        .where(
            CustomerPaymentSession.credential_digest
            == hashlib.sha256(credential.encode("ascii")).hexdigest(),
            CustomerPaymentSession.revoked_at.is_(None),
            CustomerPaymentSession.expires_at > current,
        )
        .execution_options(populate_existing=True)
    )
    if stored is None:
        raise PaymentAuthenticationRequired("Payment authentication required")
    if (expected_order_id is not None and stored.order_id != expected_order_id) or (
        expected_attempt_id is not None and stored.attempt_id != expected_attempt_id
    ):
        raise PaymentAuthenticationRequired("Payment authentication required")
    actor = VerifiedCustomerPrincipal(stored.user_id)
    try:
        user_id = require_customer(session, actor)
    except PermissionError:
        raise PaymentAuthenticationRequired("Payment authentication required") from None
    attempt = session.scalar(
        select(PaymentAttempt)
        .outerjoin(ServiceOrder, ServiceOrder.id == PaymentAttempt.order_id)
        .outerjoin(WalletTopup, WalletTopup.id == PaymentAttempt.topup_id)
        .where(
            PaymentAttempt.id == stored.attempt_id,
            PaymentAttempt.order_id.is_not_distinct_from(stored.order_id),
            or_(ServiceOrder.purchaser_user_id == user_id, WalletTopup.user_id == user_id),
        )
    )
    if attempt is None:
        raise PaymentAuthenticationRequired("Payment authentication required")
    return PaymentSessionPrincipal(
        actor=actor,
        session_id=stored.id,
        order_id=stored.order_id,
        attempt_id=stored.attempt_id,
        checkout_token=SecretStr(attempt.public_token),
        expires_at=stored.expires_at,
    )
