"""Retained test entitlements; issuance never asserts provider delivery."""

from datetime import timedelta
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from flexvpn import brand_guard
from flexvpn.access import PermissionCode, permission_scope
from flexvpn.admin_sessions import (
    AdminActor,
    AuthenticatedAdmin,
    AuthenticationRequired,
    TelegramAdmin,
    telegram_admin,
)
from flexvpn.audit import AuditAction, AuditTarget
from flexvpn.customer_controls import require_membership
from flexvpn.idempotency import Outcome, execute_once
from flexvpn.identity import VerifiedCustomerPrincipal, require_customer
from flexvpn.models import (
    ProviderConnection,
    ProviderGroup,
    ProviderOperation,
    ProvisioningProfile,
    TestGrant,
    TestGrantOperation,
    TestOffer,
    TestOfferReset,
    TestOfferVersion,
    User,
)
from flexvpn.outbox import enqueue
from flexvpn.provider_config import audit, authorize
from flexvpn.sms_config import now, pipeline_lock


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ProfileInput(Input):
    label: str = Field(min_length=1, max_length=200)
    enabled: bool = Field(default=True, strict=True)
    provider_connection_id: UUID
    provider_group_id: UUID | None = None
    display_order: int = Field(default=0, strict=True, ge=0, le=2**31 - 1)


class Policy(Input):
    claim_rule: Literal["once_per_offer"] = "once_per_offer"
    min_account_age_seconds: int = Field(default=0, strict=True, ge=0, le=2**31 - 1)


class TermsInput(Input):
    display_name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=1000)

    # Issue #93: the TestOffer name and description are shown exactly as saved.
    _visible = field_validator("display_name", "description")(brand_guard.refuse_internal)
    emoji_key: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]{0,63}$")
    # Empty for a product's test: the product's own destination (its current plan's profile).
    profile_id: UUID | None = None
    traffic_bytes: int = Field(strict=True, gt=0, le=2**63 - 1)
    duration_seconds: int = Field(strict=True, gt=0, le=2**31 - 1)
    policy: Policy = Field(default_factory=Policy)


class OfferInput(Input):
    enabled: bool = Field(default=True, strict=True)
    display_order: int = Field(default=0, strict=True, ge=0, le=2**31 - 1)


class CreateOfferInput(OfferInput):
    terms: TermsInput
    # Issue #101: the product this test belongs to (one test per product, never changed later).
    product_id: UUID | None = None


def product_profile(session: Session, product_id: UUID) -> UUID:
    """The default destination of a product's test: the profile of the product's current
    sellable plan (same panel and Group or Inbound as the product)."""
    from flexvpn.models import ProductProviderMapping, ProductVersion

    profile_id = session.scalar(
        select(ProductProviderMapping.profile_id)
        .join(ProductVersion, ProductVersion.id == ProductProviderMapping.product_version_id)
        .where(
            ProductVersion.product_id == product_id,
            ProductVersion.is_current.is_(True),
            ProductProviderMapping.enabled.is_(True),
        )
    )
    if profile_id is None:
        raise ValueError("The product has no current destination")
    return profile_id


def _target(
    session: Session, connection_id: UUID, group_id: UUID | None, *, enabled: bool = True
) -> None:
    connection = session.scalar(
        select(ProviderConnection)
        .where(ProviderConnection.id == connection_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if connection is None or (enabled and not connection.enabled):
        raise ValueError("Provider unavailable")
    if group_id is not None:
        group = session.scalar(
            select(ProviderGroup)
            .where(ProviderGroup.id == group_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if (
            group is None
            or (enabled and not group.enabled)
            or group.provider_connection_id != connection_id
        ):
            raise ValueError("Provider group unavailable")


def save_profile(
    session: Session, actor: AdminActor, data: ProfileInput, profile_id: UUID | None = None
) -> ProvisioningProfile:
    authorize(session, actor, PermissionCode.PROVIDERS_MANAGE)
    pipeline_lock(session)
    _target(session, data.provider_connection_id, data.provider_group_id, enabled=data.enabled)
    profile = (
        session.get(ProvisioningProfile, profile_id, with_for_update=True) if profile_id else None
    )
    if profile_id and profile is None:
        raise LookupError("Profile not found")
    if profile is None:
        profile = ProvisioningProfile(**data.model_dump())
        session.add(profile)
    else:
        for key, value in data.model_dump().items():
            setattr(profile, key, value)
    session.flush()
    audit(session, actor, AuditAction.PROFILE_SAVED, AuditTarget.PROFILE, profile.id)
    return profile


def publish_terms(
    session: Session, actor: AuthenticatedAdmin, offer_id: UUID, data: TermsInput
) -> TestOfferVersion:
    authorize(session, actor, PermissionCode.TRIALS_MANAGE)
    pipeline_lock(session)
    offer = session.get(TestOffer, offer_id, with_for_update=True)
    if offer is None:
        raise LookupError("Offer not found")
    if data.profile_id is None:
        if offer.product_id is None:
            raise ValueError("A destination profile is required")
        data = data.model_copy(update={"profile_id": product_profile(session, offer.product_id)})
    if session.get(ProvisioningProfile, data.profile_id) is None:
        raise LookupError("Profile not found")
    number = (
        session.scalar(
            select(func.max(TestOfferVersion.version_number)).where(
                TestOfferVersion.offer_id == offer_id
            )
        )
        or 0
    )
    previous = session.scalar(
        select(TestOfferVersion.display_name).where(
            TestOfferVersion.offer_id == offer_id, TestOfferVersion.version_number == number
        )
    )
    version = TestOfferVersion(
        offer_id=offer_id,
        version_number=number + 1,
        actor_admin_id=actor.admin_id,
        **data.model_dump(),
    )
    session.add(version)
    session.flush()
    if previous is not None and previous != data.display_name:
        # Issue #93: test services named after this offer show its new name exactly; the
        # earlier versions stay unchanged history.
        from flexvpn.service_labels import follow_rename

        services = session.scalars(
            select(ProviderOperation.subscription_id)
            .join(TestGrantOperation, TestGrantOperation.operation_id == ProviderOperation.id)
            .join(TestGrant, TestGrant.id == TestGrantOperation.grant_id)
            .where(TestGrant.offer_id == offer_id, ProviderOperation.subscription_id.is_not(None))
            .distinct()
        ).all()
        follow_rename(session, [s for s in services if s is not None], previous, data.display_name)
    audit(session, actor, AuditAction.TEST_OFFER_SAVED, AuditTarget.TEST_OFFER, offer_id)
    return version


def create_offer(session: Session, actor: AuthenticatedAdmin, data: CreateOfferInput) -> TestOffer:
    authorize(session, actor, PermissionCode.TRIALS_MANAGE)
    pipeline_lock(session)
    if data.product_id is not None:
        from flexvpn.admin_directory import ManagementError
        from flexvpn.models import Product

        product = session.get(Product, data.product_id)
        if product is None or product.state == "archived":
            raise LookupError("Product not found")
        if session.scalar(select(TestOffer.id).where(TestOffer.product_id == data.product_id)):
            # One test per product for good: recreating it never resets customers' grants.
            raise ManagementError("product_test_exists")
    offer = TestOffer(
        enabled=data.enabled, display_order=data.display_order, product_id=data.product_id
    )
    session.add(offer)
    session.flush()
    publish_terms(session, actor, offer.id, data.terms)
    return offer


def manage_offer(
    session: Session, actor: AuthenticatedAdmin, offer_id: UUID, data: OfferInput
) -> TestOffer:
    authorize(session, actor, PermissionCode.TRIALS_MANAGE)
    pipeline_lock(session)
    offer = session.get(TestOffer, offer_id, with_for_update=True, populate_existing=True)
    if offer is None:
        raise LookupError("Offer not found")
    offer.enabled, offer.display_order = data.enabled, data.display_order
    session.flush()
    audit(session, actor, AuditAction.TEST_OFFER_SAVED, AuditTarget.TEST_OFFER, offer.id)
    return offer


def _generation(session: Session, user_id: UUID, offer_id: UUID) -> int:
    return (
        session.scalar(
            select(func.count())
            .select_from(TestOfferReset)
            .where(
                TestOfferReset.user_id == user_id,
                or_(TestOfferReset.offer_id == offer_id, TestOfferReset.offer_id.is_(None)),
            )
        )
        or 0
    )


def current_grant(session: Session, user_id: UUID, offer_id: UUID) -> TestGrant | None:
    """The customer's grant for this offer since the latest Admin reset, if any."""
    return session.scalar(
        select(TestGrant).where(
            TestGrant.user_id == user_id,
            TestGrant.offer_id == offer_id,
            TestGrant.reset_generation == _generation(session, user_id, offer_id),
        )
    )


def claim(
    session: Session, actor: VerifiedCustomerPrincipal, offer_id: UUID, *, source_id: UUID
) -> TestGrant:
    pipeline_lock(session)
    user_id = require_customer(session, actor)
    require_membership(session, user_id)
    if not isinstance(source_id, UUID):
        raise TypeError("Durable UUID source required")
    previous = session.scalar(select(TestGrant).where(TestGrant.source_id == source_id))
    if previous:
        if previous.user_id != user_id or previous.offer_id != offer_id:
            raise ValueError("Source already used")
        return previous
    offer = session.get(TestOffer, offer_id, with_for_update=True, populate_existing=True)
    if offer is None or not offer.enabled:
        raise ValueError("Offer unavailable")
    terms = session.scalar(
        select(TestOfferVersion)
        .where(TestOfferVersion.offer_id == offer_id)
        .order_by(TestOfferVersion.version_number.desc())
        .limit(1)
    )
    if terms is None:
        raise ValueError("Terms unavailable")
    profile = session.get(
        ProvisioningProfile, terms.profile_id, with_for_update=True, populate_existing=True
    )
    if profile is None or not profile.enabled:
        raise ValueError("Profile unavailable")
    _target(session, profile.provider_connection_id, profile.provider_group_id)
    from flexvpn.provider_config import require_new_services

    # Issue #78: trials are new services, granted only on the connection taking them.
    require_new_services(session, profile.provider_connection_id)
    policy = Policy.model_validate(terms.policy)
    user = session.get(User, user_id, populate_existing=True)
    assert user is not None
    if user.created_at + timedelta(seconds=policy.min_account_age_seconds) > now(session):
        raise ValueError("Customer not eligible")
    generation = _generation(session, user_id, offer_id)
    if current_grant(session, user_id, offer_id) is not None:
        raise ValueError("Offer already claimed")
    grant = TestGrant(
        user_id=user_id,
        offer_id=offer_id,
        version_id=terms.id,
        profile_id=profile.id,
        provider_connection_id=profile.provider_connection_id,
        provider_group_id=profile.provider_group_id,
        traffic_bytes=terms.traffic_bytes,
        duration_seconds=terms.duration_seconds,
        policy=dict(terms.policy),
        reset_generation=generation,
        source_id=source_id,
    )
    session.add(grant)
    session.flush()
    enqueue(
        session,
        event_type="test_grant.fulfillment_requested",
        aggregate_type="test_grant",
        aggregate_id=grant.id,
        payload={"grant_id": str(grant.id)},
        deduplication_key=f"test_grant:{grant.id}",
    )
    return grant


SELF_TEST_REASON = "تست مستقل مدیر برای حساب خودش"


def self_test_admin(session: Session, actor: VerifiedCustomerPrincipal) -> TelegramAdmin | None:
    """The owner or an active admin allowed to manage trials (any scope: it is their own
    account) may claim tests without the once-per-offer limit (Issue #95); else None."""
    try:
        admin = telegram_admin(session, actor)
    except (AuthenticationRequired, PermissionError):
        return None
    if permission_scope(session, admin.admin_id, PermissionCode.TRIALS_MANAGE) is None:
        return None
    return admin


def admin_self_claim(
    session: Session, actor: VerifiedCustomerPrincipal, offer_id: UUID, *, source_id: UUID
) -> TestGrant | None:
    """One more independent test for an authorized admin's own account; None for others.

    The same TestOffer terms, profile, policy and provisioning apply. When this offer was
    already claimed, a fresh allowance generation is opened with an audited TestOfferReset
    record (the existing mechanism; nothing is deleted, reset or reprovisioned), so every
    earlier test and its service stay as they are. `source_id` makes a double tap one claim.
    """
    pipeline_lock(session)
    user_id = require_customer(session, actor)
    admin = self_test_admin(session, actor)
    if admin is None:
        return None
    previous = session.scalar(select(TestGrant).where(TestGrant.source_id == source_id))
    if previous is not None:
        if previous.user_id != user_id or previous.offer_id != offer_id:
            raise ValueError("Source already used")
        return previous
    if current_grant(session, user_id, offer_id) is not None:
        record = TestOfferReset(
            user_id=user_id,
            offer_id=offer_id,
            actor_admin_id=admin.admin_id,
            reason=SELF_TEST_REASON,
        )
        session.add(record)
        session.flush()
        audit(session, admin, AuditAction.TEST_OFFER_RESET, AuditTarget.TEST_RESET, record.id)
    return claim(session, actor, offer_id, source_id=source_id)


def reset(
    session: Session,
    actor: AdminActor,
    user_id: UUID,
    *,
    offer_id: UUID | None,
    reason: str,
    key: str,
) -> UUID:
    authorize(session, actor, PermissionCode.TRIALS_MANAGE)
    pipeline_lock(session)
    if not reason.strip() or len(reason) > 1000:
        raise ValueError("Reason required")
    if session.get(User, user_id) is None or (
        offer_id is not None and session.get(TestOffer, offer_id) is None
    ):
        raise LookupError("User/offer not found")

    def effect() -> Outcome:
        record = TestOfferReset(
            user_id=user_id, offer_id=offer_id, actor_admin_id=actor.admin_id, reason=reason
        )
        session.add(record)
        session.flush()
        audit(session, actor, AuditAction.TEST_OFFER_RESET, AuditTarget.TEST_RESET, record.id)
        return Outcome("test_reset", record.id)

    return execute_once(
        session,
        scope=f"test_reset.{actor.admin_id}",
        key=key,
        request={
            "user": str(user_id),
            "offer": str(offer_id) if offer_id else None,
            "reason": reason,
        },
        effect=effect,
    ).result_id
