"""Payment-only Mini App helpers: reading acknowledgment (F16) and payment-support handoff.

The acknowledgment is reading friction, never payment evidence or a settlement condition;
its timer is enforced server-side from the stored presentation time. The support handoff is
an opaque, short-lived, owner-bound reference the bot resolves into a payment ticket.
"""

import secrets
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from flexvpn.customer_controls import CheckoutConfiguration, latest_configuration
from flexvpn.customer_wallet import digest, successful_payments
from flexvpn.identity import VerifiedCustomerPrincipal, require_customer
from flexvpn.ledger import require_transaction
from flexvpn.models import PaymentAcknowledgement, PaymentAttempt, PaymentSupportHandoff
from flexvpn.sms_config import now

SUPPORT_HANDOFF_LIFETIME = timedelta(hours=1)


class AcknowledgementRequired(ValueError):
    pass


def checkout_configuration(session: Session) -> CheckoutConfiguration:
    row = latest_configuration(session, "checkout")
    return CheckoutConfiguration.model_validate(row.settings) if row else CheckoutConfiguration()


@dataclass(frozen=True)
class AcknowledgementView:
    required: bool
    seconds: int
    remaining_seconds: int
    acknowledged: bool


def _payer(session: Session, attempt: PaymentAttempt) -> UUID:
    from flexvpn.payment_review import payer

    return payer(session, attempt)


def _owned_attempt(session: Session, user_id: UUID, attempt_id: UUID) -> PaymentAttempt:
    attempt = session.get(PaymentAttempt, attempt_id)
    if attempt is None or _payer(session, attempt) != user_id:
        raise LookupError("Payment attempt not found")
    return attempt


def _view(session: Session, row: PaymentAcknowledgement | None) -> AcknowledgementView:
    if row is None:
        return AcknowledgementView(False, 0, 0, True)
    elapsed = (now(session) - row.presented_at).total_seconds()
    return AcknowledgementView(
        True,
        row.required_seconds,
        max(0, int(row.required_seconds - elapsed + 0.999)),
        row.acknowledged_at is not None,
    )


def _required(session: Session, user_id: UUID) -> tuple[bool, CheckoutConfiguration, int]:
    config = checkout_configuration(session)
    successes = successful_payments(session, user_id)
    required = (
        config.acknowledgement_seconds > 0
        and config.acknowledgement_success_threshold > 0
        and successes < config.acknowledgement_success_threshold
    )
    return required, config, successes


def present_acknowledgement(
    session: Session, actor: VerifiedCustomerPrincipal, attempt_id: UUID
) -> AcknowledgementView:
    """Start (once per attempt) the reading timer for a customer still under the threshold."""
    require_transaction(session)
    user_id = require_customer(session, actor)
    _owned_attempt(session, user_id, attempt_id)
    row = session.get(PaymentAcknowledgement, attempt_id)
    if row is None:
        required, config, successes = _required(session, user_id)
        if not required:
            return _view(session, None)
        # Concurrent first loads (launch and refresh) start one timer; the loser keeps it.
        session.execute(
            insert(PaymentAcknowledgement)
            .values(
                attempt_id=attempt_id,
                user_id=user_id,
                required_seconds=config.acknowledgement_seconds,
                success_threshold=config.acknowledgement_success_threshold,
                prior_successes=successes,
                presented_at=now(session),
            )
            .on_conflict_do_nothing(index_elements=["attempt_id"])
        )
        row = session.get(PaymentAcknowledgement, attempt_id, populate_existing=True)
        assert row is not None
    return _view(session, row)


def acknowledge(
    session: Session, actor: VerifiedCustomerPrincipal, attempt_id: UUID
) -> AcknowledgementView:
    require_transaction(session)
    user_id = require_customer(session, actor)
    _owned_attempt(session, user_id, attempt_id)
    row = session.get(PaymentAcknowledgement, attempt_id, with_for_update=True)
    if row is None:
        return _view(session, None)
    if row.acknowledged_at is None:
        if now(session) < row.presented_at + timedelta(seconds=row.required_seconds):
            raise AcknowledgementRequired("Reading time has not elapsed")
        row.acknowledged_at = now(session)
        session.flush()
    return _view(session, row)


def require_acknowledged(session: Session, user_id: UUID, attempt_id: UUID) -> None:
    """Normal receipt gate for the Mini App ingress; a client timer alone is never trusted."""
    row = session.get(PaymentAcknowledgement, attempt_id)
    if row is None:
        if _required(session, user_id)[0]:
            raise AcknowledgementRequired("Acknowledgement required")
        return
    if row.acknowledged_at is None:
        raise AcknowledgementRequired("Acknowledgement required")


def create_support_handoff(
    session: Session, actor: VerifiedCustomerPrincipal, attempt_id: UUID
) -> str:
    """A fresh opaque reference (Telegram /start payload safe), bound to this customer."""
    require_transaction(session)
    user_id = require_customer(session, actor)
    _owned_attempt(session, user_id, attempt_id)
    token = secrets.token_urlsafe(18)
    current = now(session)
    session.add(
        PaymentSupportHandoff(
            token_digest=digest(token),
            user_id=user_id,
            attempt_id=attempt_id,
            created_at=current,
            expires_at=current + SUPPORT_HANDOFF_LIFETIME,
        )
    )
    session.flush()
    return token


def resolve_support_handoff(session: Session, actor: VerifiedCustomerPrincipal, token: str) -> UUID:
    """The attempt for an unexpired reference issued to this same verified customer."""
    user_id = require_customer(session, actor)
    if not 16 <= len(token) <= 40 or not token.replace("-", "").replace("_", "").isalnum():
        raise LookupError("Support reference unavailable")
    row = session.scalar(
        select(PaymentSupportHandoff).where(PaymentSupportHandoff.token_digest == digest(token))
    )
    if row is None or row.user_id != user_id or row.expires_at <= now(session):
        raise LookupError("Support reference unavailable")
    _owned_attempt(session, user_id, row.attempt_id)
    return row.attempt_id
