"""Payment-only customer transport; Telegram proof is exchanged once server-side."""

import asyncio
import io
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from flexvpn import checkout_experience
from flexvpn.bootstrap import load_config
from flexvpn.brand_guard import scrub
from flexvpn.branding import current_brand, public_name
from flexvpn.customer_payment_sessions import (
    IssuedPaymentSession,
    PaymentAuthenticationRequired,
    PaymentSessionPrincipal,
    authenticate_payment_session,
    issue_payment_session,
    verify_telegram_init_data,
)
from flexvpn.models import PaymentAttempt, PaymentPolicyVersion
from flexvpn.payments import (
    CheckoutView,
    NormalWindowExpired,
    ReceiptView,
    create_late_claim,
    read_checkout,
    submit_receipt,
)
from flexvpn.storage import FileService, LocalPrivateStorage

router = APIRouter(prefix="/customer/payment", tags=["customer payment"])


class PaymentSessionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    init_data: str = Field(min_length=1, max_length=8192)
    checkout: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")


class PaymentSessionView(BaseModel):
    credential: str
    expires_at: datetime


class AcknowledgementState(BaseModel):
    required: bool
    seconds: int
    remaining_seconds: int
    acknowledged: bool


class CustomerCheckoutView(BaseModel):
    # The installation's commercial brand for the Mini App header (P5-U14).
    brand_name: str
    status: str
    purpose: str
    title: str
    rejection_reason: str | None
    late_claimed: bool
    bank_icon_available: bool
    acknowledgement: AcknowledgementState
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
    manual_verification: bool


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
    engine = request.app.state.database_engine
    try:
        with Session(engine) as session:
            view: CheckoutView = read_checkout(
                session,
                principal.actor,
                principal.checkout_token.get_secret_value(),
                _files(request),
            )
            brand = current_brand(session)
        acknowledgement = checkout_experience.AcknowledgementView(False, 0, 0, True)
        if view.normal_receipt_allowed:
            # The reading timer starts server-side the first time the open checkout is shown.
            with Session(engine) as session, session.begin():
                acknowledgement = checkout_experience.present_acknowledgement(
                    session, principal.actor, principal.attempt_id
                )
    except (LookupError, PermissionError):
        raise _auth_error() from None
    return CustomerCheckoutView.model_validate(
        {
            **view.model_dump(exclude={"public_token", "bank_icon_asset_id"}),
            "bank_icon_available": view.bank_icon_asset_id is not None,
            "acknowledgement": acknowledgement.__dict__,
            # Issue #93: "" without a commercial brand (the page shows «پرداخت»); a plan name
            # that still spells the internal project name shows the brand instead.
            "brand_name": public_name(brand),
            "title": scrub(view.title, brand.name),
        }
    )


@router.post("/acknowledge", response_model=AcknowledgementState)
def acknowledge(
    request: Request, response: Response, principal: CurrentPayment
) -> AcknowledgementState:
    response.headers["Cache-Control"] = "no-store"
    try:
        with Session(request.app.state.database_engine) as session, session.begin():
            view = checkout_experience.acknowledge(session, principal.actor, principal.attempt_id)
    except (LookupError, PermissionError):
        raise _auth_error() from None
    except checkout_experience.AcknowledgementRequired:
        raise HTTPException(409, "Reading time has not elapsed") from None
    return AcknowledgementState.model_validate(view.__dict__)


@router.get("/bank-icon")
def bank_icon(request: Request, principal: CurrentPayment) -> Response:
    """The bank icon snapshotted on this attempt; validated image bytes only."""
    with Session(request.app.state.database_engine) as session:
        attempt = session.get(PaymentAttempt, principal.attempt_id)
        file_id = attempt.bank_icon_asset_id if attempt else None
    if file_id is None:
        raise HTTPException(404, "No bank icon", headers={"Cache-Control": "no-store"})
    try:
        files = _files(request)
        record = files.metadata(file_id)
        if record.content_type not in ("image/png", "image/jpeg", "image/webp"):
            raise ValueError("Unexpected icon type")
        with files.open(file_id) as stream:
            content = stream.read(512 * 1024 + 1)
    except (LookupError, OSError, ValueError):
        raise HTTPException(404, "No bank icon", headers={"Cache-Control": "no-store"}) from None
    return Response(
        content,
        media_type=record.content_type,
        headers={"Cache-Control": "private, max-age=300", "X-Content-Type-Options": "nosniff"},
    )


class LateClaimState(BaseModel):
    late_claimed: bool


@router.post("/late-claim", response_model=LateClaimState)
def late_claim(request: Request, response: Response, principal: CurrentPayment) -> LateClaimState:
    """Separate «واریز بعد از پایان مهلت» path: manual review only, never automatic settlement."""
    response.headers["Cache-Control"] = "no-store"
    try:
        with Session(request.app.state.database_engine) as session, session.begin():
            create_late_claim(
                session,
                principal.actor,
                principal.checkout_token.get_secret_value(),
                key=f"miniapp-late:{principal.attempt_id}",
            )
    except (LookupError, PermissionError):
        raise _auth_error() from None
    except ValueError:
        raise HTTPException(409, "Late payment unavailable") from None
    return LateClaimState(late_claimed=True)


class SupportReference(BaseModel):
    reference: str


@router.post("/support", response_model=SupportReference)
def support_reference(
    request: Request, response: Response, principal: CurrentPayment
) -> SupportReference:
    """Opaque reference for the bot's payment-support conversation (no internal IDs in URLs)."""
    response.headers["Cache-Control"] = "no-store"
    try:
        with Session(request.app.state.database_engine) as session, session.begin():
            token = checkout_experience.create_support_handoff(
                session, principal.actor, principal.attempt_id
            )
    except (LookupError, PermissionError):
        raise _auth_error() from None
    return SupportReference(reference=token)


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
    return await _receipt(request, response, principal, idempotency_key, "normal")


@router.post("/late-receipt", response_model=ReceiptView)
async def late_receipt(
    request: Request,
    response: Response,
    principal: CurrentPayment,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ReceiptView:
    return await _receipt(request, response, principal, idempotency_key, "late")


async def _receipt(
    request: Request,
    response: Response,
    principal: PaymentSessionPrincipal,
    idempotency_key: str | None,
    submission_type: str,
) -> ReceiptView:
    response.headers["Cache-Control"] = "no-store"
    if idempotency_key is None or not 1 <= len(idempotency_key) <= 200:
        raise HTTPException(400, "Idempotency-Key required")
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()

    def receipt_limit() -> int:
        # Runs in a worker thread: the API event loop never waits on the database.
        with Session(request.app.state.database_engine) as session:
            attempt = session.get(PaymentAttempt, principal.attempt_id)
            if attempt is None or attempt.order_id != principal.order_id:
                raise _auth_error()
            policy = session.get(PaymentPolicyVersion, attempt.policy_version_id)
            if policy is None:
                raise HTTPException(409, "Payment policy unavailable")
            if submission_type == "normal":
                try:
                    checkout_experience.require_acknowledged(
                        session, principal.actor.user_id, principal.attempt_id
                    )
                except checkout_experience.AcknowledgementRequired:
                    raise HTTPException(409, "Acknowledgement required") from None
            return policy.receipt_max_bytes

    maximum = await asyncio.to_thread(receipt_limit)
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
            submission_type=submission_type,
        )
    except (LookupError, PermissionError):
        raise _auth_error() from None
    except NormalWindowExpired:
        raise HTTPException(409, "Normal payment window expired") from None
    except ValueError:
        raise HTTPException(409, "Receipt cannot be submitted") from None
