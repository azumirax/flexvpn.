"""Durable FlexVPN-only service labels; provider usernames are never touched."""

import secrets
import unicodedata
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from flexvpn.identity import VerifiedCustomerPrincipal, require_customer
from flexvpn.models import (
    ServiceLabelProposal,
    ServicePresentation,
    Subscription,
    SubscriptionRestriction,
)
from flexvpn.sms_config import now, pipeline_lock

RANDOM_LABELS = ("آبی", "باران", "دریا", "سپهر", "روشن", "لندن", "ابر", "کاج")
MAX_LABEL_LENGTH = 24


@dataclass(frozen=True)
class LabelProposal:
    id: UUID
    requested: str
    proposed: str
    adjusted: bool


def normalize_label(value: str) -> tuple[str, str]:
    if not isinstance(value, str):
        raise TypeError("Service label must be text")
    display = " ".join(unicodedata.normalize("NFKC", value).strip().split())
    if not 1 <= len(display) <= MAX_LABEL_LENGTH:
        raise ValueError("نام سرویس باید بین ۱ تا ۲۴ نویسه باشد.")
    if any(
        unicodedata.category(character).startswith("C") and character not in {"\u200c", "\u200d"}
        for character in display
    ):
        raise ValueError("نام سرویس شامل نویسهٔ نامعتبر است.")
    if not any(unicodedata.category(character)[0] in {"L", "N", "S"} for character in display):
        raise ValueError("نام سرویس باید خوانا باشد.")
    normalized = unicodedata.normalize("NFKC", display).casefold()
    return display, normalized


def _owned(session: Session, user_id: UUID, subscription_id: UUID) -> Subscription:
    sub = session.scalar(
        select(Subscription)
        .where(Subscription.id == subscription_id, Subscription.user_id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if sub is None:
        raise LookupError("Service not found")
    restriction = session.get(SubscriptionRestriction, sub.id)
    if restriction is not None and restriction.reason in {"VOLUNTARY_DELETE", "REFUNDED"}:
        release_label(session, sub.id)
        raise LookupError("Service not found")
    return sub


def _conflicts(session: Session, user_id: UUID, normalized: str, *, subscription_id: UUID) -> bool:
    return (
        session.scalar(
            select(ServicePresentation.subscription_id).where(
                ServicePresentation.user_id == user_id,
                ServicePresentation.normalized_label == normalized,
                ServicePresentation.released_at.is_(None),
                ServicePresentation.subscription_id != subscription_id,
            )
        )
        is not None
    )


def _available_label(
    session: Session, user_id: UUID, requested: str, *, subscription_id: UUID
) -> tuple[str, str, bool]:
    display, normalized = normalize_label(requested)
    if not _conflicts(session, user_id, normalized, subscription_id=subscription_id):
        return display, normalized, False
    for suffix in range(2, 100):
        stem = display[: MAX_LABEL_LENGTH - len(str(suffix)) - 1].rstrip()
        candidate, candidate_normalized = normalize_label(f"{stem}-{suffix}")
        if not _conflicts(session, user_id, candidate_normalized, subscription_id=subscription_id):
            return candidate, candidate_normalized, True
    raise ValueError("نام مشابه زیادی ثبت شده؛ نام دیگری انتخاب کنید.")


def active_label(
    session: Session, user_id: UUID, subscription_id: UUID
) -> ServicePresentation | None:
    """Lock-free read of an existing label for display.

    The composite foreign key ties a label to its subscription's owner, so the user filter is
    an ownership check. Callers still apply the deleted/refunded visibility rules; allocation
    of a missing label goes through ensure_label under the pipeline lock.
    """
    return session.scalar(
        select(ServicePresentation).where(
            ServicePresentation.subscription_id == subscription_id,
            ServicePresentation.user_id == user_id,
            ServicePresentation.released_at.is_(None),
        )
    )


def ensure_label(
    session: Session, actor: VerifiedCustomerPrincipal, subscription_id: UUID
) -> ServicePresentation:
    pipeline_lock(session)
    user_id = require_customer(session, actor)
    _owned(session, user_id, subscription_id)
    current = session.get(ServicePresentation, subscription_id, populate_existing=True)
    if current is not None and current.released_at is None:
        return current
    for _ in range(len(RANDOM_LABELS) * 2):
        requested = f"سرویس {secrets.choice(RANDOM_LABELS)}"
        label, normalized, _ = _available_label(
            session, user_id, requested, subscription_id=subscription_id
        )
        if current is None:
            current = ServicePresentation(
                subscription_id=subscription_id,
                user_id=user_id,
                label=label,
                normalized_label=normalized,
            )
            session.add(current)
        else:
            current.label = label
            current.normalized_label = normalized
            current.released_at = None
        session.flush()
        return current
    raise RuntimeError("Unable to allocate a service label")


def propose_label(
    session: Session,
    actor: VerifiedCustomerPrincipal,
    subscription_id: UUID,
    requested: str,
) -> LabelProposal:
    pipeline_lock(session)
    user_id = require_customer(session, actor)
    _owned(session, user_id, subscription_id)
    label, normalized, adjusted = _available_label(
        session, user_id, requested, subscription_id=subscription_id
    )
    created = now(session)
    proposal = ServiceLabelProposal(
        subscription_id=subscription_id,
        user_id=user_id,
        requested_label=normalize_label(requested)[0],
        proposed_label=label,
        normalized_label=normalized,
        created_at=created,
        expires_at=created + timedelta(minutes=10),
    )
    session.add(proposal)
    session.flush()
    return LabelProposal(proposal.id, proposal.requested_label, proposal.proposed_label, adjusted)


def confirm_label(
    session: Session, actor: VerifiedCustomerPrincipal, proposal_id: UUID
) -> ServicePresentation:
    pipeline_lock(session)
    user_id = require_customer(session, actor)
    proposal = session.scalar(
        select(ServiceLabelProposal)
        .where(ServiceLabelProposal.id == proposal_id, ServiceLabelProposal.user_id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if proposal is None or proposal.confirmed_at is not None or proposal.expires_at <= now(session):
        raise ValueError("این پیشنهاد دیگر معتبر نیست.")
    _owned(session, user_id, proposal.subscription_id)
    if _conflicts(
        session,
        user_id,
        proposal.normalized_label,
        subscription_id=proposal.subscription_id,
    ):
        raise ValueError("این نام دیگر در دسترس نیست؛ دوباره تلاش کنید.")
    presentation = session.get(ServicePresentation, proposal.subscription_id, with_for_update=True)
    if presentation is None:
        presentation = ServicePresentation(
            subscription_id=proposal.subscription_id,
            user_id=user_id,
            label=proposal.proposed_label,
            normalized_label=proposal.normalized_label,
        )
        session.add(presentation)
    else:
        presentation.label = proposal.proposed_label
        presentation.normalized_label = proposal.normalized_label
        presentation.released_at = None
    proposal.confirmed_at = session.scalar(select(func.clock_timestamp()))
    session.flush()
    return presentation


def release_label(session: Session, subscription_id: UUID) -> None:
    presentation = session.get(ServicePresentation, subscription_id, with_for_update=True)
    if presentation is not None and presentation.released_at is None:
        presentation.released_at = now(session)
        session.flush()
