"""Payment-only customer transport; Telegram proof is exchanged once server-side."""

import asyncio
import io
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from flexvpn.bootstrap import load_config
from flexvpn.customer_payment_sessions import (
    IssuedPaymentSession,
    PaymentAuthenticationRequired,
    PaymentSessionPrincipal,
    authenticate_payment_session,
    issue_payment_session,
    verify_telegram_init_data,
)
from flexvpn.models import PaymentAttempt, PaymentPolicyVersion
from flexvpn.payments import CheckoutView, ReceiptView, read_checkout, submit_receipt
from flexvpn.storage import FileService, LocalPrivateStorage

router = APIRouter(prefix="/customer/payment", tags=["customer payment"])


class PaymentSessionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    init_data: str = Field(min_length=1, max_length=8192)
    checkout: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")


class PaymentSessionView(BaseModel):
    credential: str
    expires_at: datetime


class CustomerCheckoutView(BaseModel):
    status: str
    bank_name: str
    destination_kind: str
    recipient_name: str
    destination_copy_value: str
    payable_amount_rial: int
    payable_amount_toman: int | None
    exact_amount_toman: str
    rial_copy_value: str
    toman_copy_value: str
    deadline: datetime
    server_now: datetime
    normal_receipt_allowed: bool
    late_payment_applicable: bool


def _auth_error() -> HTTPException:
    return HTTPException(
        401,
        "Payment authentication required",
        headers={"Cache-Control": "no-store"},
    )


def _bearer(authorization: str | None) -> str:
    if authorization is None or not authorization.startswith("Bearer "):
        raise _auth_error()
    value = authorization[7:]
    if not value or " " in value:
        raise _auth_error()
    return value


def current_payment(
    request: Request, authorization: Annotated[str | None, Header()] = None
) -> PaymentSessionPrincipal:
    try:
        with Session(request.app.state.database_engine) as session:
            return authenticate_payment_session(session, _bearer(authorization))
    except PaymentAuthenticationRequired:
        raise _auth_error() from None


CurrentPayment = Annotated[PaymentSessionPrincipal, Depends(current_payment)]


def _files(request: Request) -> FileService:
    return FileService(
        request.app.state.database_engine,
        LocalPrivateStorage(request.app.state.settings.private_storage_root),
    )


@router.post("/session", response_model=PaymentSessionView)
def create_payment_session(
    data: PaymentSessionInput, request: Request, response: Response
) -> PaymentSessionView:
    response.headers["Cache-Control"] = "no-store"
    try:
        config = load_config(request.app.state.settings.config_file)
        verified = verify_telegram_init_data(
            data.init_data,
            config.bot_token,
            max_age_seconds=request.app.state.settings.telegram_init_data_max_age_seconds,
        )
        with Session(request.app.state.database_engine) as session, session.begin():
            issued: IssuedPaymentSession = issue_payment_session(
                session,
                verified,
                data.checkout,
                lifetime_seconds=(
                    request.app.state.settings.customer_payment_session_lifetime_seconds
                ),
            )
    except (OSError, ValueError):
        raise _auth_error() from None
    except PaymentAuthenticationRequired:
        raise _auth_error() from None
    return PaymentSessionView(
        credential=issued.credential.get_secret_value(),
        expires_at=issued.principal.expires_at,
    )


@router.get("/checkout", response_model=CustomerCheckoutView)
def checkout(
    request: Request, response: Response, principal: CurrentPayment
) -> CustomerCheckoutView:
    response.headers["Cache-Control"] = "no-store"
    try:
        with Session(request.app.state.database_engine) as session:
            view: CheckoutView = read_checkout(
                session,
                principal.actor,
                principal.checkout_token.get_secret_value(),
                _files(request),
            )
    except (LookupError, PermissionError):
        raise _auth_error() from None
    return CustomerCheckoutView.model_validate(
        view.model_dump(exclude={"public_token", "bank_icon_asset_id"})
    )


async def _receipt_bytes(request: Request, maximum: int) -> bytes:
    content = bytearray()
    async for chunk in request.stream():
        content.extend(chunk)
        if len(content) > maximum:
            raise HTTPException(413, "Receipt too large")
    return bytes(content)


@router.post("/receipt", response_model=ReceiptView)
async def receipt(
    request: Request,
    response: Response,
    principal: CurrentPayment,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ReceiptView:
    response.headers["Cache-Control"] = "no-store"
    if idempotency_key is None or not 1 <= len(idempotency_key) <= 200:
        raise HTTPException(400, "Idempotency-Key required")
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    with Session(request.app.state.database_engine) as session:
        attempt = session.get(PaymentAttempt, principal.attempt_id)
        if attempt is None or attempt.order_id != principal.order_id:
            raise _auth_error()
        policy = session.get(PaymentPolicyVersion, attempt.policy_version_id)
        if policy is None:
            raise HTTPException(409, "Payment policy unavailable")
        maximum = policy.receipt_max_bytes
    content = await _receipt_bytes(request, maximum)
    try:
        return await asyncio.to_thread(
            submit_receipt,
            request.app.state.database_engine,
            _files(request),
            principal.actor,
            principal.checkout_token.get_secret_value(),
            key=idempotency_key,
            source=io.BytesIO(content),
            content_type=content_type,
        )
    except (LookupError, PermissionError):
        raise _auth_error() from None
    except ValueError:
        raise HTTPException(409, "Receipt cannot be submitted") from None
