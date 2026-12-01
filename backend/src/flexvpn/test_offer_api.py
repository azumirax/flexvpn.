"""Protected TestOffer management; customer claims remain a trusted domain boundary."""

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import Field
from sqlalchemy import select

from flexvpn import test_offers as domain
from flexvpn.access import PermissionCode, PermissionDenied
from flexvpn.admin_auth import CurrentAdmin
from flexvpn.admin_sessions import require_admin_permission
from flexvpn.customer_admin_api import Database, Key, Reference
from flexvpn.models import (
    ProvisioningProfile,
    TestGrant,
    TestOffer,
    TestOfferReset,
    TestOfferVersion,
)
from flexvpn.subscription_api import View


def authorize_route(request: Request, session: Database, actor: CurrentAdmin) -> None:
    provider = request.url.path.startswith("/admin/provisioning-profiles")
    read = request.method == "GET"
    permission = (
        PermissionCode.PROVIDERS_READ
        if provider and read
        else PermissionCode.PROVIDERS_MANAGE
        if provider
        else PermissionCode.TRIALS_READ
        if read
        else PermissionCode.TRIALS_MANAGE
    )
    try:
        require_admin_permission(session, actor, permission)
    except PermissionDenied:
        raise HTTPException(403, "Admin permission required") from None


router = APIRouter(prefix="/admin", tags=["test offers"], dependencies=[Depends(authorize_route)])


class ProfileView(View):
    id: UUID
    label: str
    enabled: bool
    provider_connection_id: UUID
    provider_group_id: UUID | None
    display_order: int
    created_at: datetime
    updated_at: datetime


class OfferView(View):
    id: UUID
    product_id: UUID | None = None
    enabled: bool
    display_order: int
    created_at: datetime
    updated_at: datetime


class TermsView(View):
    id: UUID
    offer_id: UUID
    version_number: int
    display_name: str
    description: str
    emoji_key: str | None
    profile_id: UUID
    traffic_bytes: int
    duration_seconds: int
    policy: domain.Policy
    created_at: datetime


class GrantView(View):
    id: UUID
    user_id: UUID
    offer_id: UUID
    version_id: UUID
    profile_id: UUID
    provider_connection_id: UUID
    provider_group_id: UUID | None
    traffic_bytes: int
    duration_seconds: int
    policy: domain.Policy
    source_id: UUID
    reset_generation: int
    created_at: datetime


class ResetInput(domain.Input):
    reason: str = Field(min_length=1, max_length=1000)


class ResetView(View):
    id: UUID
    user_id: UUID
    offer_id: UUID | None
    actor_admin_id: UUID
    reason: str
    created_at: datetime


@router.get("/provisioning-profiles", response_model=list[ProfileView])
def profiles(
    session: Database,
    actor: CurrentAdmin,
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> list[ProvisioningProfile]:
    require_admin_permission(session, actor, PermissionCode.PROVIDERS_READ)
    return list(
        session.scalars(
            select(ProvisioningProfile)
            .order_by(ProvisioningProfile.display_order, ProvisioningProfile.id)
            .limit(limit)
            .offset(offset)
        )
    )


@router.post("/provisioning-profiles", response_model=ProfileView)
def create_profile(
    data: domain.ProfileInput, session: Database, actor: CurrentAdmin
) -> ProvisioningProfile:
    return domain.save_profile(session, actor, data)


@router.put("/provisioning-profiles/{profile_id}", response_model=ProfileView)
def manage_profile(
    profile_id: UUID, data: domain.ProfileInput, session: Database, actor: CurrentAdmin
) -> ProvisioningProfile:
    return domain.save_profile(session, actor, data, profile_id)


@router.get("/test-offers", response_model=list[OfferView])
def offers(
    session: Database,
    actor: CurrentAdmin,
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> list[TestOffer]:
    require_admin_permission(session, actor, PermissionCode.TRIALS_READ)
    return list(
        session.scalars(
            select(TestOffer)
            .order_by(TestOffer.display_order, TestOffer.id)
            .limit(limit)
            .offset(offset)
        )
    )


@router.get("/test-offers/{offer_id}")
def offer(offer_id: UUID, session: Database, actor: CurrentAdmin) -> dict[str, object]:
    require_admin_permission(session, actor, PermissionCode.TRIALS_READ)
    row = session.get(TestOffer, offer_id)
    if row is None:
        raise LookupError("Offer not found")
    current = session.scalar(
        select(TestOfferVersion)
        .where(TestOfferVersion.offer_id == offer_id)
        .order_by(TestOfferVersion.version_number.desc())
        .limit(1)
    )
    return {
        "offer": OfferView.model_validate(row),
        "terms": TermsView.model_validate(current) if current else None,
    }


@router.post("/test-offers", response_model=OfferView)
def create_offer(
    data: domain.CreateOfferInput, session: Database, actor: CurrentAdmin
) -> TestOffer:
    return domain.create_offer(session, actor, data)


@router.put("/test-offers/{offer_id}", response_model=OfferView)
def manage_offer(
    offer_id: UUID, data: domain.OfferInput, session: Database, actor: CurrentAdmin
) -> TestOffer:
    return domain.manage_offer(session, actor, offer_id, data)


@router.post("/test-offers/{offer_id}/versions", response_model=TermsView)
def publish(
    offer_id: UUID, data: domain.TermsInput, session: Database, actor: CurrentAdmin
) -> TestOfferVersion:
    return domain.publish_terms(session, actor, offer_id, data)


@router.get("/test-offers/{offer_id}/versions", response_model=list[TermsView])
def versions(
    offer_id: UUID,
    session: Database,
    actor: CurrentAdmin,
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> list[TestOfferVersion]:
    require_admin_permission(session, actor, PermissionCode.TRIALS_READ)
    return list(
        session.scalars(
            select(TestOfferVersion)
            .where(TestOfferVersion.offer_id == offer_id)
            .order_by(TestOfferVersion.version_number.desc())
            .limit(limit)
            .offset(offset)
        )
    )


@router.get("/test-grants", response_model=list[GrantView])
def grants(
    session: Database,
    actor: CurrentAdmin,
    user_id: UUID | None = None,
    offer_id: UUID | None = None,
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> list[TestGrant]:
    require_admin_permission(session, actor, PermissionCode.TRIALS_READ)
    query = select(TestGrant)
    if user_id:
        query = query.where(TestGrant.user_id == user_id)
    if offer_id:
        query = query.where(TestGrant.offer_id == offer_id)
    return list(
        session.scalars(
            query.order_by(TestGrant.created_at.desc(), TestGrant.id).limit(limit).offset(offset)
        )
    )


@router.post("/test-offers/{offer_id}/users/{user_id}/reset", response_model=Reference)
def reset_one(
    offer_id: UUID,
    user_id: UUID,
    data: ResetInput,
    key: Key,
    session: Database,
    actor: CurrentAdmin,
) -> Reference:
    return Reference(
        id=domain.reset(session, actor, user_id, offer_id=offer_id, reason=data.reason, key=key)
    )


@router.post("/test-offers/users/{user_id}/reset-all", response_model=Reference)
def reset_all(
    user_id: UUID, data: ResetInput, key: Key, session: Database, actor: CurrentAdmin
) -> Reference:
    return Reference(
        id=domain.reset(session, actor, user_id, offer_id=None, reason=data.reason, key=key)
    )


@router.get("/test-offer-resets/{user_id}", response_model=list[ResetView])
def reset_history(
    user_id: UUID,
    session: Database,
    actor: CurrentAdmin,
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> list[TestOfferReset]:
    require_admin_permission(session, actor, PermissionCode.TRIALS_READ)
    return list(
        session.scalars(
            select(TestOfferReset)
            .where(TestOfferReset.user_id == user_id)
            .order_by(TestOfferReset.created_at.desc(), TestOfferReset.id)
            .limit(limit)
            .offset(offset)
        )
    )
