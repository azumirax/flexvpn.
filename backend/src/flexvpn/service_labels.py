"""Durable, display-only service labels; provider usernames are never touched.

Issue #93: no label is created from, or renamed to, the project's internal name. A plan or
TestOffer name that still spells it gives a label without it («تست FlexVPN» → «تست»); labels an
older release already stored are shown without it (`telegram_bot.domain.ServiceView`) and are
fixed in the database only by the owner-run `python -m flexvpn.brand_cleanup labels`.
"""

import re
import unicodedata
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from flexvpn import brand_guard
from flexvpn.identity import VerifiedCustomerPrincipal, require_customer
from flexvpn.models import (
    Product,
    ProductVersion,
    ProviderOperation,
    ServiceLabelProposal,
    ServicePresentation,
    Subscription,
    SubscriptionRestriction,
    SubscriptionTerm,
    TestGrant,
    TestGrantOperation,
    TestOfferVersion,
)
from flexvpn.sms_config import now, pipeline_lock

# Used only when a service has no readable commercial name (never random any more).
GENERIC_LABEL = "سرویس"
MAX_LABEL_LENGTH = 24
INTERNAL_NAME_LABEL = "این نام قابل استفاده نیست؛ نام دیگری انتخاب کنید."


@dataclass(frozen=True)
class LabelProposal:
    id: UUID
    requested: str
    proposed: str
    adjusted: bool


class LabelSuperseded(ValueError):
    """A newer proposal exists for the service; only the latest one may be confirmed."""


@dataclass(frozen=True)
class LabelConfirmation:
    presentation: ServicePresentation
    # The name this proposal set; the presentation may since carry a newer one.
    applied: str
    # True when this proposal had already been confirmed: nothing was written again.
    replayed: bool


# Arabic Yeh/Kaf (and Alef Maksura) typed on Arabic keyboards are shown and compared as the
# Persian letters, so "علي" and "علی" are one name.
PERSIAN_LETTERS = str.maketrans({"\u064a": "\u06cc", "\u0649": "\u06cc", "\u0643": "\u06a9"})
JOINERS = "\u200c\u200d"


def _tidy_joiners(value: str) -> str:
    # One joiner at most between characters, none at the edges of a word.
    words = []
    for word in value.split(" "):
        while "\u200c\u200c" in word:
            word = word.replace("\u200c\u200c", "\u200c")
        words.append(word.strip("\u200c"))
    return " ".join(word for word in words if word)


def normalize_label(value: str) -> tuple[str, str]:
    if not isinstance(value, str):
        raise TypeError("Service label must be text")
    text = unicodedata.normalize("NFKC", value).translate(PERSIAN_LETTERS)
    display = _tidy_joiners(" ".join(text.strip().split()))
    if not 1 <= len(display) <= MAX_LABEL_LENGTH:
        raise ValueError("نام سرویس باید بین ۱ تا ۲۴ نویسه باشد.")
    if any(
        unicodedata.category(character).startswith("C") and character not in {"\u200c", "\u200d"}
        for character in display
    ):
        raise ValueError("نام سرویس شامل نویسهٔ نامعتبر است.")
    if not any(unicodedata.category(character)[0] in {"L", "N", "S"} for character in display):
        raise ValueError("نام سرویس باید خوانا باشد.")
    # Diacritics, emoji variation selectors and joiners never make two names "different".
    normalized = "".join(
        character
        for character in unicodedata.normalize("NFKD", display).casefold()
        if unicodedata.category(character) != "Mn" and character not in JOINERS
    )
    return display, unicodedata.normalize("NFC", normalized)


def shown_label(label: str | None) -> str | None:
    """A stored label for display (Admin lists and search): without the internal project name,
    or the generic name when nothing else is left. The stored row is unchanged (Issue #93)."""
    if not label:
        return label
    return brand_guard.clean_name(label, None) or GENERIC_LABEL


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
    if restriction is not None and restriction.reason in {
        "VOLUNTARY_DELETE",
        "REFUNDED",
        "ENDED_REMOVED",
    }:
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


def commercial_name(session: Session, subscription_id: UUID) -> str | None:
    """The exact current Admin name of the plan (or TestOffer) this service was first sold or
    granted as; display only (Issue #93: the Admin's saved value, also after a rename).

    Never the provider username, a link or another identifier; renewals keep the first plan.
    A TestOffer's name is its current version's name; older versions stay unchanged history.
    """
    term = session.scalar(
        select(SubscriptionTerm)
        .where(SubscriptionTerm.subscription_id == subscription_id)
        .order_by(SubscriptionTerm.effective_at, SubscriptionTerm.created_at, SubscriptionTerm.id)
        .limit(1)
    )
    if term is not None and term.product_version_id is not None:
        return session.scalar(
            select(Product.name)
            .join(ProductVersion, ProductVersion.product_id == Product.id)
            .where(ProductVersion.id == term.product_version_id)
        )
    offer = session.scalar(
        select(TestGrant.offer_id)
        .join(TestGrantOperation, TestGrantOperation.grant_id == TestGrant.id)
        .join(ProviderOperation, ProviderOperation.id == TestGrantOperation.operation_id)
        .where(ProviderOperation.subscription_id == subscription_id)
        .order_by(ProviderOperation.created_at)
        .limit(1)
    )
    if offer is None:
        return None
    return session.scalar(
        select(TestOfferVersion.display_name)
        .where(TestOfferVersion.offer_id == offer)
        .order_by(TestOfferVersion.version_number.desc())
        .limit(1)
    )


def _bases(name: str | None) -> set[str]:
    """The label `ensure_label` makes from `name` (as stored by this or an older release)."""
    found = {_readable(name), _readable(brand_guard.clean_name(name, None))}
    return {base for base in found if base}


def _derived(label: str, name: str | None) -> bool:
    """Whether `label` is the automatic label of `name`, alone or with a per-customer suffix."""
    bases = _bases(name)
    if label in bases:
        return True
    match = re.fullmatch(r"(.+)-([0-9]{1,2})", label)
    if not match:
        return False
    suffix = match.group(2)
    for base in bases:
        stem = base[: MAX_LABEL_LENGTH - len(suffix) - 1].rstrip()
        try:
            if normalize_label(f"{stem}-{suffix}")[0] == label:
                return True
        except ValueError:
            continue
    return False


def follow_rename(
    session: Session, subscription_ids: list[UUID], old_name: str | None, new_name: str
) -> int:
    """Issue #93: after the Admin renames a plan or TestOffer, the automatic labels made from the
    old name show the new name exactly (per-customer suffixes kept). Customer-chosen labels and
    older labels that were not made from that name are never changed. Same transaction as the
    Admin's audited save; returns the number of labels changed."""
    if not subscription_ids or old_name is None or old_name == new_name:
        return 0
    new_base = _readable(brand_guard.clean_name(new_name, None))
    if new_base is None:
        return 0
    pipeline_lock(session)
    rows = session.scalars(
        select(ServicePresentation)
        .where(
            ServicePresentation.subscription_id.in_(subscription_ids),
            ServicePresentation.released_at.is_(None),
        )
        .with_for_update()
    ).all()

    def order(row: ServicePresentation) -> tuple[str, int]:
        match = re.fullmatch(r".+-([0-9]{1,2})", row.label)
        return str(row.user_id), int(match.group(1)) if match else 0

    changed = 0
    for row in sorted(rows, key=order):
        if not _derived(row.label, old_name) or customer_chosen(session, row):
            continue
        label, normalized, _ = _available_label(
            session, row.user_id, new_base, subscription_id=row.subscription_id
        )
        if label != row.label:
            row.label, row.normalized_label = label, normalized
            session.flush()
            changed += 1
    return changed


def _readable(name: str | None) -> str | None:
    """A commercial name cut to the label length, or None if it cannot be a valid label."""
    if not name:
        return None
    try:
        display, _ = normalize_label(" ".join(name.split())[:MAX_LABEL_LENGTH])
    except ValueError:
        return None
    return display


def ensure_label(
    session: Session, actor: VerifiedCustomerPrincipal, subscription_id: UUID
) -> ServicePresentation:
    """Give a service without a label its commercial name (P5 Part 3).

    Uniqueness stays per customer (`uq_service_label_customer_live`): two customers may both
    have «تست آلمان»; the same customer's second one becomes «تست آلمان-2». Existing labels,
    including older random ones and customer renames, are never changed here.
    """
    pipeline_lock(session)
    user_id = require_customer(session, actor)
    _owned(session, user_id, subscription_id)
    current = session.get(ServicePresentation, subscription_id, populate_existing=True)
    if current is not None and current.released_at is None:
        return current
    commercial = brand_guard.clean_name(commercial_name(session, subscription_id), None)
    candidates = [_readable(commercial), GENERIC_LABEL]
    for requested in dict.fromkeys(name for name in candidates if name):
        try:
            label, normalized, _ = _available_label(
                session, user_id, requested, subscription_id=subscription_id
            )
        except ValueError:
            continue  # all 98 suffixes of this name are taken by the same customer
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
    raise ValueError("نام مشابه زیادی ثبت شده؛ نام دیگری انتخاب کنید.")


def propose_label(
    session: Session,
    actor: VerifiedCustomerPrincipal,
    subscription_id: UUID,
    requested: str,
) -> LabelProposal:
    if brand_guard.contains_internal(requested, strict=True):
        raise ValueError(INTERNAL_NAME_LABEL)
    pipeline_lock(session)
    user_id = require_customer(session, actor)
    _owned(session, user_id, subscription_id)
    label, normalized, adjusted = _available_label(
        session, user_id, requested, subscription_id=subscription_id
    )
    # Real clock under the pipeline lock: proposals of a service are strictly ordered, which
    # decides which one is the latest (P5-X12).
    created = session.scalar(select(func.clock_timestamp()))
    assert created is not None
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
) -> LabelConfirmation:
    """Apply only the service's latest proposal, once.

    Confirming an already-confirmed proposal again (double tap, redelivered update, old
    button) returns that earlier success and writes nothing, so it can never overwrite a newer
    name. An older proposal that was overtaken by a newer one is refused.
    """
    pipeline_lock(session)
    user_id = require_customer(session, actor)
    proposal = session.scalar(
        select(ServiceLabelProposal)
        .where(ServiceLabelProposal.id == proposal_id, ServiceLabelProposal.user_id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if proposal is None:
        raise ValueError("این پیشنهاد دیگر معتبر نیست.")
    if proposal.confirmed_at is not None:
        _owned(session, user_id, proposal.subscription_id)
        current = session.get(ServicePresentation, proposal.subscription_id)
        if current is None or current.released_at is not None:
            raise LookupError("Service not found")
        return LabelConfirmation(current, proposal.proposed_label, replayed=True)
    newer = session.scalar(
        select(ServiceLabelProposal.id)
        .where(
            ServiceLabelProposal.subscription_id == proposal.subscription_id,
            ServiceLabelProposal.created_at > proposal.created_at,
        )
        .limit(1)
    )
    if newer is not None:
        raise LabelSuperseded("پیشنهاد جدیدتری برای این سرویس ثبت شده است.")
    if proposal.expires_at <= now(session):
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
    return LabelConfirmation(presentation, proposal.proposed_label, replayed=False)


def customer_chosen(session: Session, presentation: ServicePresentation) -> bool:
    """Whether the current label came from a confirmed customer rename (not auto-assigned)."""
    return (
        session.scalar(
            select(ServiceLabelProposal.id)
            .where(
                ServiceLabelProposal.subscription_id == presentation.subscription_id,
                ServiceLabelProposal.confirmed_at.is_not(None),
                ServiceLabelProposal.proposed_label == presentation.label,
            )
            .limit(1)
        )
        is not None
    )


def release_label(session: Session, subscription_id: UUID) -> None:
    presentation = session.get(ServicePresentation, subscription_id, with_for_update=True)
    if presentation is not None and presentation.released_at is None:
        presentation.released_at = now(session)
        session.flush()
