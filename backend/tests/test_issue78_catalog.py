# ruff: noqa: F811
"""Issue #78 R6–R8 and G11 (spec §6.4): delete or archive categories, products and versions,
restore to disabled, move a product between categories."""

from uuid import uuid4

import pytest
from catalog_fixtures import publish_version
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_orders_wallet import data, make_order  # noqa: F401

from flexvpn import catalog
from flexvpn.access import PermissionDenied
from flexvpn.admin_directory import ManagementError, Stale
from flexvpn.catalog import CategoryInput, ProductInput, VersionInput
from flexvpn.models import (
    AdminAuditLog,
    Base,
    Product,
    ProductCategory,
    ProductProviderMapping,
    ProductVersion,
    ServiceOrder,
)

pytestmark = pytest.mark.integration

TERMS = dict(
    duration_days=30, traffic_bytes=10 * 2**30, selling_price_rials=500_000, cost_per_gb_rials=0
)
CSRF = {"Origin": "https://admin.example.test", "X-FlexVPN-CSRF": "1"}


def refused(code, call, *args, **kwargs):
    with pytest.raises(ManagementError) as error:
        call(*args, **kwargs)
    assert error.value.code == code


def audited(session, action, target):
    return session.scalar(
        select(AdminAuditLog.id).where(
            AdminAuditLog.action == action, AdminAuditLog.target_id == target
        )
    )


def category(session, owner, name="دسته"):
    return catalog.create_category(session, owner, CategoryInput(name=name)).id


def product(session, owner, category_id, name="پلن"):
    return catalog.create_product(session, owner, category_id, ProductInput(name=name)).id


def test_categories_delete_when_empty_archive_otherwise_and_restore_disabled(engine, phase2_owner):
    owner = phase2_owner.principal
    with Session(engine) as s, s.begin():
        empty = category(s, owner, "خالی")
        full = category(s, owner, "پر")
        product(s, owner, full)
        assert catalog.category_removal_plan(s, empty).outcome == "delete"
        refused("stale", catalog.remove_category, s, owner, empty, expected_outcome="archive")
        assert catalog.remove_category(s, owner, empty, expected_outcome="delete") == "deleted"
        assert s.get(ProductCategory, empty) is None
        assert audited(s, "category.deleted", empty)
        plan = catalog.category_removal_plan(s, full)
        assert plan.outcome == "archive" and plan.counts["products"] == 1
        catalog.remove_category(s, owner, full, expected_outcome="archive")
        assert s.get(ProductCategory, full).state == "archived"
        assert catalog.category_removal_plan(s, full).blocker == "already_archived"
        # Products are never cascaded.
        assert s.scalar(select(Product.state).where(Product.category_id == full)) == "disabled"
        catalog.restore_category(s, owner, full)
        assert s.get(ProductCategory, full).state == "disabled"
        assert audited(s, "category.restored", full)
        refused("not_archived", catalog.restore_category, s, owner, full)


def test_products_delete_archive_restore_after_category_and_move(engine, data, phase2_owner):
    owner = phase2_owner.principal
    with Session(engine) as s, s.begin():
        order = make_order(s, data)
        home = s.get(Product, data.product_id).category_id
        other = category(s, owner, "دیگر")
        bare = product(s, owner, home, "بدون نسخه")
        assert catalog.product_removal_plan(s, bare).outcome == "delete"
        catalog.remove_product(s, owner, bare, expected_outcome="delete")
        assert s.get(Product, bare) is None
        plan = catalog.product_removal_plan(s, data.product_id)
        assert plan.outcome == "archive" and plan.counts["orders"] == 1
        # Move: orders and versions are untouched; only navigation changes.
        refused(
            "stale",
            catalog.move_product,
            s,
            owner,
            data.product_id,
            category_id=other,
            expected_category_id=other,
        )
        catalog.move_product(
            s, owner, data.product_id, category_id=other, expected_category_id=home
        )
        assert s.get(Product, data.product_id).category_id == other
        assert s.get(ServiceOrder, order.id).product_version_id == data.version_id
        assert audited(s, "product.moved", data.product_id)
        catalog.remove_product(s, owner, data.product_id, expected_outcome="archive")
        assert s.get(Product, data.product_id).state == "archived"
        refused(
            "product_archived",
            catalog.move_product,
            s,
            owner,
            data.product_id,
            category_id=home,
            expected_category_id=other,
        )
        catalog.remove_category(s, owner, other, expected_outcome="archive")
        refused("category_archived", catalog.restore_product, s, owner, data.product_id)
        catalog.restore_category(s, owner, other)
        catalog.restore_product(s, owner, data.product_id)
        assert s.get(Product, data.product_id).state == "disabled"
        assert audited(s, "product.restored", data.product_id)
        product(s, owner, home, "نگه‌دار")
        catalog.remove_category(s, owner, home, expected_outcome="archive")
        refused(
            "category_archived",
            catalog.move_product,
            s,
            owner,
            data.product_id,
            category_id=home,
            expected_category_id=other,
        )


def test_versions_unused_deleted_used_archived_current_withdrawn(engine, data, phase2_owner):
    owner = phase2_owner.principal
    with Session(engine) as s, s.begin():
        order = make_order(s, data)
        stored = s.get(ServiceOrder, order.id)
        price = (stored.selling_price_rial, stored.cost_per_gb_rial)
        used = data.version_id
        spare = publish_version(s, owner, data.product_id, VersionInput(**TERMS)).id
        # The new version is current and unused: removal withdraws it, then deletes it.
        plan = catalog.version_removal_plan(s, spare)
        assert plan.outcome == "delete" and "current_withdrawn" in plan.effects
        assert plan.counts["provider_mappings"] == 1
        catalog.remove_version(s, owner, spare, expected_outcome="delete")
        assert s.get(ProductVersion, spare) is None
        assert (
            s.scalar(
                select(ProductProviderMapping.id).where(
                    ProductProviderMapping.product_version_id == spare
                )
            )
            is None
        )
        assert s.get(Product, data.product_id).state == "disabled"
        assert audited(s, "version.deleted", spare)
        plan = catalog.version_removal_plan(s, used)
        assert plan.outcome == "archive" and plan.counts["orders"] == 1
        catalog.remove_version(s, owner, used, expected_outcome="archive")
        version = s.get(ProductVersion, used)
        assert version.availability == "archived" and not version.is_current
        # Price and terms of the past order are untouched.
        stored = s.get(ServiceOrder, order.id)
        assert (stored.selling_price_rial, stored.cost_per_gb_rial) == price
        assert stored.product_version_id == used
        assert catalog.version_removal_plan(s, used).blocker == "already_archived"
        with pytest.raises(ValueError):
            catalog.select_version(s, owner, data.product_id, used)
        # Numbering stays max + 1; the deleted, never-used number may come back.
        again = publish_version(s, owner, data.product_id, VersionInput(**TERMS))
        assert again.version_number == s.get(ProductVersion, used).version_number + 1


def test_the_database_guards_catalog_removal_and_restore(engine, data, phase2_owner):
    owner = phase2_owner.principal
    with Session(engine) as s, s.begin():
        make_order(s, data)
        home = s.get(Product, data.product_id).category_id
    # A current version cannot be deleted; a used one is kept by its foreign keys.
    with pytest.raises(DBAPIError, match="current product version"), engine.begin() as c:
        c.execute(text("DELETE FROM product_versions WHERE id = :id"), {"id": data.version_id})
    with pytest.raises(DBAPIError, match="foreign key"), engine.begin() as c:
        c.execute(text("DELETE FROM products WHERE id = :id"), {"id": data.product_id})
    with pytest.raises(DBAPIError, match="may be archived only"), engine.begin() as c:
        c.execute(
            text("UPDATE product_versions SET availability = 'archived' WHERE id = :id"),
            {"id": data.version_id},
        )
    with Session(engine) as s, s.begin():
        catalog.remove_product(s, owner, data.product_id, expected_outcome="archive")
        catalog.remove_category(s, owner, home, expected_outcome="archive")
    with pytest.raises(DBAPIError, match="immutable"), engine.begin() as c:
        c.execute(
            text("UPDATE products SET state = 'disabled' WHERE id = :id"), {"id": data.product_id}
        )
    with pytest.raises(DBAPIError, match="immutable"), engine.begin() as c:
        c.execute(
            text("UPDATE product_categories SET state = 'available' WHERE id = :id"), {"id": home}
        )
    with engine.begin() as c:
        c.execute(
            text("UPDATE product_categories SET state = 'disabled' WHERE id = :id"), {"id": home}
        )
        c.execute(
            text("UPDATE products SET state = 'disabled' WHERE id = :id"), {"id": data.product_id}
        )


def test_removal_needs_permission(engine, data, phase2_owner):
    from test_admin_sessions import issue_test_admin

    limited = issue_test_admin(engine).principal
    with Session(engine) as s, s.begin():
        for call in (
            lambda: catalog.remove_product(s, limited, data.product_id, expected_outcome="archive"),
            lambda: catalog.remove_version(s, limited, data.version_id, expected_outcome="delete"),
            lambda: catalog.restore_product(s, limited, data.product_id),
        ):
            with pytest.raises(PermissionDenied), s.begin_nested():
                call()
        with pytest.raises(Stale), s.begin_nested():
            catalog.remove_version(
                s, phase2_owner.principal, data.version_id, expected_outcome="archive"
            )


EXPECTED_REFERENCES = {
    "product_categories": {("products", "category_id")},
    "products": {
        ("product_versions", "product_id"),
        ("service_orders", "product_id"),
        ("checkout_offers", "product_id"),
        ("product_inventory", "product_id"),
        ("provider_sale_health", "product_id"),
        ("product_copies", "source_product_id"),
        ("product_copies", "product_id"),
        ("cutover_fulfillment_holds", "product_id"),
        ("test_offers", "product_id"),
    },
    "product_versions": {
        ("product_provider_mappings", "product_version_id"),
        ("subscription_terms", "product_version_id"),
        ("reseller_prices", "product_version_id"),
        ("service_orders", "product_version_id"),
        ("checkout_offers", "product_version_id"),
        ("order_provider_selections", "product_version_id"),
        ("product_copies", "source_version_id"),
        ("product_copies", "version_id"),
    },
    "product_provider_mappings": {
        ("subscription_terms", "mapping_id,product_version_id"),
        ("order_provider_selections", "mapping_id"),
    },
}


def test_every_foreign_key_to_a_catalog_table_is_in_its_removal_check():
    for target, expected in EXPECTED_REFERENCES.items():
        found = {
            (table.name, ",".join(column.name for column in fk.columns))
            for table in Base.metadata.tables.values()
            for fk in table.foreign_key_constraints
            if fk.referred_table.name == target
        }
        assert found == expected, target


def test_catalog_removal_api_contract(engine, data, phase2_owner, monkeypatch):
    from fastapi.testclient import TestClient
    from test_admin_core import as_admin, make_admin

    from flexvpn.access import PermissionCode as P
    from flexvpn.api import create_app

    monkeypatch.setenv("FLEXVPN_ADMIN_SESSION_ORIGINS", '["https://admin.example.test"]')
    with Session(engine) as s, s.begin():
        make_order(s, data)
        home = s.get(Product, data.product_id).category_id
    base = "/admin/catalog"
    with TestClient(create_app(), base_url="https://api.example.test") as client:
        as_admin(client, phase2_owner)
        plan = client.get(f"{base}/products/{data.product_id}/removal").json()
        assert plan["outcome"] == "archive" and plan["counts"]["orders"] == 1
        body = {"expected_outcome": "archive"}
        headers = {**CSRF, "Idempotency-Key": "remove-product-1"}
        first = client.post(f"{base}/products/{data.product_id}/remove", json=body, headers=headers)
        assert first.status_code == 200 and first.json()["outcome"] == "archived"
        again = client.post(f"{base}/products/{data.product_id}/remove", json=body, headers=headers)
        assert again.json() == first.json()
        listed = client.get(f"{base}/categories/{home}/products?include_unavailable=true").json()
        assert listed == []
        archived = client.get(
            f"{base}/categories/{home}/products?include_unavailable=true&include_archived=true"
        ).json()
        assert archived[0]["state"] == "archived"
        stale = client.post(
            f"{base}/versions/{data.version_id}/remove",
            json={"expected_outcome": "delete"},
            headers={**CSRF, "Idempotency-Key": "remove-version-1"},
        )
        assert stale.status_code == 409 and stale.json()["detail"] == "stale"
        restored = client.post(
            f"{base}/products/{data.product_id}/restore",
            json={},
            headers={**CSRF, "Idempotency-Key": "restore-product-1"},
        )
        assert restored.status_code == 200
        assert client.get(f"{base}/products/{data.product_id}").json()["state"] == "disabled"
        missing = client.get(f"{base}/categories/{uuid4()}/removal")
        assert missing.status_code == 404
        reader, _ = make_admin(engine, [(P.CATALOG_READ, "global"), (P.PRICING_READ, "global")])
        as_admin(client, reader)
        assert client.get(f"{base}/products/{data.product_id}/removal").status_code == 403
        assert client.get(f"{base}/versions/{data.version_id}/removal").status_code == 403
