from uuid import uuid4

import pytest
from catalog_fixtures import profile
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_catalog import TERMS

from flexvpn import catalog
from flexvpn.models import ProductProviderMapping, ProductVersion, ProviderConnection, ProviderGroup


def product(s, actor):
    category = catalog.create_category(s, actor, catalog.CategoryInput(name="Publication"))
    result = catalog.create_product(s, actor, category.id, catalog.ProductInput(name="Plan"))
    return category, result


def test_disabled_incomplete_version_allowed_but_cannot_activate(engine, phase2_owner):
    with Session(engine) as s, s.begin():
        category, plan = product(s, phase2_owner.principal)
        assert plan.state == "disabled"
        draft = catalog.publish_version(
            s,
            phase2_owner.principal,
            plan.id,
            catalog.VersionInput(**TERMS, availability="disabled"),
        )
        assert not draft.is_current
        with pytest.raises(ValueError, match="Profile"):
            catalog.publish_version(
                s, phase2_owner.principal, plan.id, catalog.VersionInput(**TERMS)
            )
        with pytest.raises(ValueError, match="mapped version"):
            catalog.set_product_state(
                s, phase2_owner.principal, plan.id, catalog.Availability.AVAILABLE
            )
        assert catalog.list_selectable_products(s, category.id) == []
        assert s.scalar(select(func.count()).select_from(ProductVersion)) == 1


def test_complete_explicit_publication_and_activation(engine, phase2_owner):
    with Session(engine) as s, s.begin():
        category, plan = product(s, phase2_owner.principal)
        target = profile(s)
        version = catalog.publish_version(
            s, phase2_owner.principal, plan.id, catalog.VersionInput(**TERMS, profile_id=target.id)
        )
        assert plan.state == "disabled" and version.is_current
        catalog.set_product_state(
            s, phase2_owner.principal, plan.id, catalog.Availability.AVAILABLE
        )
        mapping = s.scalar(select(ProductProviderMapping))
        assert (mapping.product_version_id, mapping.profile_id, mapping.provider_group_id) == (
            version.id,
            target.id,
            target.provider_group_id,
        )
        assert catalog.list_selectable_products(s, category.id) == [plan]
        assert catalog.resolve_current_version(s, plan.id).id == version.id


@pytest.mark.parametrize("boundary", ["publish", "activate", "select", "category"])
@pytest.mark.parametrize("problem", ["profile", "group", "missing_group", "connection", "origin"])
def test_invalid_configuration_never_activates_or_remaps(engine, phase2_owner, boundary, problem):
    with Session(engine) as s, s.begin():
        category, plan = product(s, phase2_owner.principal)
        target = profile(s)
        version = catalog.publish_version(
            s, phase2_owner.principal, plan.id, catalog.VersionInput(**TERMS, profile_id=target.id)
        )
        catalog.set_product_state(
            s, phase2_owner.principal, plan.id, catalog.Availability.AVAILABLE
        )
        mapping = s.scalar(select(ProductProviderMapping))
        frozen = (mapping.id, mapping.profile_id, mapping.provider_group_id)
        if problem == "profile":
            target.enabled = False
        elif problem == "group":
            s.get(ProviderGroup, target.provider_group_id).enabled = False
        elif problem == "missing_group":
            target.provider_group_id = None
        elif problem == "connection":
            s.get(ProviderConnection, target.provider_connection_id).enabled = False
        else:
            s.get(
                ProviderGroup, target.provider_group_id
            ).verified_origin = "https://other.example.test"
        s.flush()
        with pytest.raises(ValueError), s.begin_nested():
            if boundary == "publish":
                catalog.publish_version(
                    s,
                    phase2_owner.principal,
                    plan.id,
                    catalog.VersionInput(**TERMS, profile_id=target.id),
                )
            elif boundary == "activate":
                catalog.set_product_state(
                    s, phase2_owner.principal, plan.id, catalog.Availability.AVAILABLE
                )
            elif boundary == "select":
                catalog.select_version(s, phase2_owner.principal, plan.id, version.id)
            else:
                catalog.set_category_state(
                    s, phase2_owner.principal, category.id, catalog.Availability.AVAILABLE
                )
        assert catalog.resolve_current_version(s, plan.id) is None
        assert catalog.list_selectable_products(s, category.id) == []
        assert (mapping.id, mapping.profile_id, mapping.provider_group_id) == frozen
        assert s.scalar(select(func.count()).select_from(ProductVersion)) == 1


def test_missing_profile_and_missing_mapping_rejected(engine, phase2_owner):
    with Session(engine) as s, s.begin():
        _, plan = product(s, phase2_owner.principal)
        with pytest.raises(ValueError):
            catalog.publish_version(
                s,
                phase2_owner.principal,
                plan.id,
                catalog.VersionInput(**TERMS, profile_id=uuid4()),
            )
        target = profile(s)
        version = catalog.publish_version(
            s, phase2_owner.principal, plan.id, catalog.VersionInput(**TERMS, profile_id=target.id)
        )
        s.scalar(select(ProductProviderMapping)).enabled = False
        s.flush()
        with pytest.raises(ValueError, match="mapping"):
            catalog.set_product_state(
                s, phase2_owner.principal, plan.id, catalog.Availability.AVAILABLE
            )
        assert version.is_current and plan.state == "disabled"
