from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import pytest
from catalog_fixtures import publish_version
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import delete, func, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from flexvpn.access import PermissionCode, PermissionDenied
from flexvpn.admin_auth import ADMIN_COOKIE
from flexvpn.admin_sessions import (
    IssuedAdminSession,
    VerifiedAdminPrincipal,
    create_admin_session,
)
from flexvpn.api import create_app
from flexvpn.bootstrap import BootstrapConfig, install
from flexvpn.catalog import (
    Availability,
    CategoryInput,
    ProductInput,
    VersionInput,
    create_category,
    create_product,
    list_enabled_categories,
    list_selectable_products,
    read_historical_version,
    resolve_current_version,
    select_version,
    set_category_state,
    set_product_state,
    update_category,
    update_product,
)
from flexvpn.models import (
    Admin,
    AdminAuditLog,
    AdminRole,
    Installation,
    Product,
    ProductCategory,
    ProductProviderMapping,
    ProductVersion,
    Role,
    RolePermission,
    User,
)

TERMS = dict(
    duration_days=30,
    traffic_bytes=10_000_000_001,
    selling_price_rials=500_001,
    cost_per_gb_rials=15_000,
)
CSRF = {"Origin": "https://admin.example.test", "X-FlexVPN-CSRF": "1"}


@pytest.fixture
def owner(engine: Engine, bootstrap_config: BootstrapConfig, tmp_path: Path) -> IssuedAdminSession:
    install(engine, bootstrap_config, tmp_path / "config.json")
    with Session(engine) as session, session.begin():
        owner_id = session.scalar(select(Installation.owner_admin_id))
        assert owner_id is not None
        return create_admin_session(
            session, verified_principal=VerifiedAdminPrincipal(owner_id), lifetime_seconds=3600
        )


@pytest.fixture
def browser(owner: IssuedAdminSession, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("FLEXVPN_ADMIN_SESSION_ORIGINS", '["https://admin.example.test"]')
    with TestClient(create_app(), base_url="https://api.example.test") as client:
        client.cookies.set(ADMIN_COOKIE, owner.credential.get_secret_value())
        yield client


def seed(
    session: Session, owner: IssuedAdminSession
) -> tuple[ProductCategory, Product, ProductVersion]:
    category = create_category(
        session, owner.principal, CategoryInput(name="اقتصادی", display_order=2)
    )
    product = create_product(session, owner.principal, category.id, ProductInput(name="ماهانه"))
    version = publish_version(session, owner.principal, product.id, VersionInput(**TERMS))
    return category, product, version


@pytest.mark.parametrize("field", ["duration_days", "traffic_bytes", "selling_price_rials"])
@pytest.mark.parametrize("value", [0, -1, 1.5, True, "10"])
def test_strict_positive_entitlements(field: str, value: object) -> None:
    with pytest.raises(ValidationError):
        VersionInput.model_validate({**TERMS, field: value})


@pytest.mark.parametrize("value", [-1, 1.5, True, "10", 2**63])
def test_strict_nonnegative_rial_cost(value: object) -> None:
    with pytest.raises(ValidationError):
        VersionInput.model_validate({**TERMS, "cost_per_gb_rials": value})


@pytest.mark.parametrize(
    "field,limit",
    [("duration_days", 2**31), ("traffic_bytes", 2**63), ("selling_price_rials", 2**63)],
)
def test_storage_bounds(field: str, limit: int) -> None:
    with pytest.raises(ValidationError):
        VersionInput.model_validate({**TERMS, field: limit})


def test_creation_hierarchy_integer_storage_and_audit(
    engine: Engine, owner: IssuedAdminSession
) -> None:
    with Session(engine) as session, session.begin():
        category, product, version = seed(session, owner)
        assert product.category_id == category.id
        assert version.product_id == product.id and version.version_number == 1
        for field, value in TERMS.items():
            assert type(getattr(version, field)) is int
            assert getattr(version, field) == value
        assert (
            category.created_at.tzinfo and product.updated_at.tzinfo and version.created_at.tzinfo
        )
        assert list_enabled_categories(session) == [category]
        assert list_selectable_products(session, category.id) == [product]
        assert resolve_current_version(session, product.id) == version
        actions = list(session.scalars(select(AdminAuditLog.action)))
        assert {
            "category.created",
            "product.created",
            "version.published",
            "version.selected",
        } <= set(actions)
        assert all(isinstance(record.id, type(uuid4())) for record in (category, product, version))


def test_new_terms_preserve_exact_historical_snapshot(
    engine: Engine, owner: IssuedAdminSession
) -> None:
    with Session(engine) as session, session.begin():
        _, product, old = seed(session, owner)
        old_id, product_id, created = old.id, product.id, old.created_at
        new = publish_version(
            session,
            owner.principal,
            product.id,
            VersionInput(
                duration_days=60,
                traffic_bytes=20_000_000_000,
                selling_price_rials=900_000,
                cost_per_gb_rials=20_000,
            ),
        )
        assert new.id != old.id and new.version_number == 2
        assert not old.is_current and new.is_current
        new_id = new.id
    with Session(engine) as session:
        historical = read_historical_version(session, owner.principal, old_id)
        assert historical.created_at == created
        assert {field: getattr(historical, field) for field in TERMS} == TERMS
        assert resolve_current_version(session, product_id).id == new_id


@pytest.mark.parametrize("state", [Availability.DISABLED, Availability.ARCHIVED])
@pytest.mark.parametrize("target", ["category", "product", "version"])
def test_unavailable_records_not_purchasable_but_history_readable(
    engine: Engine,
    owner: IssuedAdminSession,
    target: str,
    state: Availability,
) -> None:
    with Session(engine) as session, session.begin():
        category, product, old = seed(session, owner)
        if target == "category":
            set_category_state(session, owner.principal, category.id, state)
            assert list_enabled_categories(session) == []
        elif target == "product":
            set_product_state(session, owner.principal, product.id, state)
        else:
            unavailable = publish_version(
                session, owner.principal, product.id, VersionInput(**TERMS, availability=state)
            )
            assert not unavailable.is_current
            with pytest.raises(ValueError, match="unavailable"):
                select_version(session, owner.principal, product.id, unavailable.id)
        assert resolve_current_version(session, product.id) is None
        assert list_selectable_products(session, category.id) == []
        assert (
            read_historical_version(session, owner.principal, old.id).selling_price_rials
            == TERMS["selling_price_rials"]
        )
        assert session.scalar(select(func.count()).select_from(Product)) == 1
        assert session.scalar(select(func.count()).select_from(ProductCategory)) == 1


def test_selection_withdrawal_switching_and_cross_product_rejection(
    engine: Engine, owner: IssuedAdminSession
) -> None:
    with Session(engine) as session, session.begin():
        category, product, old = seed(session, owner)
        new = publish_version(session, owner.principal, product.id, VersionInput(**TERMS))
        select_version(session, owner.principal, product.id, old.id)
        assert resolve_current_version(session, product.id).id == old.id
        assert not new.is_current
        other = create_product(session, owner.principal, category.id, ProductInput(name="other"))
        with pytest.raises(LookupError):
            select_version(session, owner.principal, other.id, old.id)
        select_version(session, owner.principal, product.id, None)
        assert resolve_current_version(session, product.id) is None
        set_product_state(session, owner.principal, product.id, Availability.DISABLED)
        select_version(session, owner.principal, product.id, old.id)
        assert resolve_current_version(session, product.id) is None
        set_product_state(session, owner.principal, product.id, Availability.AVAILABLE)
        select_version(session, owner.principal, product.id, new.id)
        assert resolve_current_version(session, product.id).id == new.id


@pytest.mark.parametrize(
    "field",
    [
        "duration_days",
        "traffic_bytes",
        "selling_price_rials",
        "cost_per_gb_rials",
        "version_number",
        "availability",
        "product_id",
        "id",
        "created_at",
    ],
)
@pytest.mark.parametrize("path", ["orm", "bulk"])
def test_database_protects_all_snapshot_fields(
    engine: Engine, owner: IssuedAdminSession, field: str, path: str
) -> None:
    with Session(engine) as session, session.begin():
        _, _, version = seed(session, owner)
        version_id = version.id
        original = getattr(version, field)
    changes = {
        **TERMS,
        "version_number": 2,
        "availability": "disabled",
        "product_id": uuid4(),
        "id": uuid4(),
        "created_at": func.now(),
    }
    if field in TERMS:
        changes[field] += 1
    with Session(engine) as session, pytest.raises(DBAPIError, match="immutable"), session.begin():
        if path == "orm":
            stored = session.get(ProductVersion, version_id)
            setattr(stored, field, changes[field])
            session.flush()
        else:
            session.execute(
                update(ProductVersion)
                .where(ProductVersion.id == version_id)
                .values({field: changes[field]})
            )
    with Session(engine) as session:
        assert getattr(session.get(ProductVersion, version_id), field) == original


@pytest.mark.parametrize("model", [ProductCategory, Product, ProductVersion])
def test_no_catalog_hard_delete(engine: Engine, owner: IssuedAdminSession, model: type) -> None:
    """Catalog rows with history are never deleted by the database (Issue #78, spec §6.4: only a
    row without history is deleted, and the current version never)."""
    with Session(engine) as session, session.begin():
        seed(session, owner)
    with (
        Session(engine) as session,
        pytest.raises(DBAPIError, match="foreign key|current product version"),
        session.begin(),
    ):
        session.execute(delete(model))


@pytest.mark.parametrize(
    "field,value",
    [
        ("duration_days", 0),
        ("duration_days", -1),
        ("traffic_bytes", 0),
        ("traffic_bytes", -1),
        ("selling_price_rials", 0),
        ("selling_price_rials", -1),
        ("cost_per_gb_rials", -1),
        ("version_number", 0),
        ("availability", "unknown"),
        ("product_id", uuid4()),
        ("is_current", True),
    ],
)
def test_database_constraints(
    engine: Engine, owner: IssuedAdminSession, field: str, value: object
) -> None:
    with Session(engine) as session, session.begin():
        _, product, _ = seed(session, owner)
        product_id = product.id
    values = dict(
        product_id=product_id, version_number=2, availability="available", is_current=False, **TERMS
    )
    values[field] = value
    with Session(engine) as session, pytest.raises(IntegrityError), session.begin():
        session.add(ProductVersion(**values))
        session.flush()


def test_duplicate_version_and_unavailable_current_constraints(
    engine: Engine, owner: IssuedAdminSession
) -> None:
    with Session(engine) as session, session.begin():
        _, product, _ = seed(session, owner)
        product_id = product.id
    for values in [
        dict(version_number=1, availability="available", is_current=False),
        dict(version_number=2, availability="disabled", is_current=True),
    ]:
        with Session(engine) as session, pytest.raises(IntegrityError), session.begin():
            session.add(ProductVersion(product_id=product_id, **TERMS, **values))
            session.flush()


def test_failed_transaction_restores_selection_and_audit(
    engine: Engine, owner: IssuedAdminSession
) -> None:
    with Session(engine) as session, session.begin():
        _, product, old = seed(session, owner)
        product_id, version_id = product.id, old.id
        count = session.scalar(select(func.count()).select_from(AdminAuditLog))
    with Session(engine) as session, pytest.raises(RuntimeError), session.begin():
        publish_version(session, owner.principal, product_id, VersionInput(**TERMS))
        create_category(session, owner.principal, CategoryInput(name="rolled back"))
        raise RuntimeError("Synthetic failure")
    with Session(engine) as session:
        assert resolve_current_version(session, product_id).id == version_id
        assert session.scalar(select(func.count()).select_from(ProductVersion)) == 1
        assert session.scalar(select(func.count()).select_from(ProductCategory)) == 1
        assert session.scalar(select(func.count()).select_from(AdminAuditLog)) == count


def test_concurrent_publications_have_unique_order_and_one_current(
    engine: Engine, owner: IssuedAdminSession
) -> None:
    with Session(engine) as session, session.begin():
        _, product, _ = seed(session, owner)
        product_id = product.id

    def publish(index: int) -> None:
        with Session(engine) as session, session.begin():
            publish_version(
                session,
                owner.principal,
                product_id,
                VersionInput(**{**TERMS, "selling_price_rials": 600_000 + index}),
            )

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(publish, range(8)))
    with Session(engine) as session:
        versions = list(
            session.scalars(select(ProductVersion).order_by(ProductVersion.version_number))
        )
        assert [v.version_number for v in versions] == list(range(1, 10))
        assert sum(v.is_current for v in versions) == 1 and versions[-1].is_current


def test_edit_metadata_archival_and_order(engine: Engine, owner: IssuedAdminSession) -> None:
    with Session(engine) as session, session.begin():
        category, product, _ = seed(session, owner)
        other = create_category(
            session, owner.principal, CategoryInput(name="first", display_order=1)
        )
        assert list_enabled_categories(session) == [other, category]
        update_category(
            session,
            owner.principal,
            category.id,
            CategoryInput(name="updated", description="description"),
        )
        update_product(session, owner.principal, product.id, ProductInput(name="updated"))
        set_product_state(session, owner.principal, product.id, Availability.ARCHIVED)
        set_category_state(session, owner.principal, category.id, Availability.ARCHIVED)
        for action in [
            lambda: update_product(session, owner.principal, product.id, ProductInput(name="bad")),
            lambda: set_product_state(session, owner.principal, product.id, Availability.AVAILABLE),
            lambda: set_category_state(
                session, owner.principal, category.id, Availability.AVAILABLE
            ),
            lambda: publish_version(session, owner.principal, product.id, VersionInput(**TERMS)),
            lambda: create_product(session, owner.principal, category.id, ProductInput(name="bad")),
        ]:
            with pytest.raises(ValueError):
                action()
        actions = set(session.scalars(select(AdminAuditLog.action)))
        assert {"category.updated", "product.updated"} <= actions


def test_admin_api_and_immutable_http_surface(
    engine: Engine, owner: IssuedAdminSession, browser: TestClient
) -> None:
    base = "/admin/catalog"
    category = browser.post(f"{base}/categories", headers=CSRF, json={"name": "test"})
    assert category.status_code == 201
    cid = category.json()["id"]
    product = browser.post(f"{base}/categories/{cid}/products", headers=CSRF, json={"name": "plan"})
    assert product.status_code == 201
    pid = product.json()["id"]
    from catalog_fixtures import profile

    with Session(engine) as session, session.begin():
        profile_id = profile(session).id
    version = browser.post(
        f"{base}/products/{pid}/versions",
        headers=CSRF,
        json={**TERMS, "profile_id": str(profile_id)},
    )
    assert version.status_code == 201 and version.json()["selling_price_rials"] == 500_001
    vid = version.json()["id"]
    assert (
        browser.post(
            f"{base}/products/{pid}/state", headers=CSRF, json={"state": "available"}
        ).status_code
        == 200
    )
    assert browser.get(f"{base}/products/{pid}/current").json()["id"] == vid
    assert browser.get(f"{base}/categories/{cid}/products").json()[0]["id"] == pid
    assert (
        browser.post(
            f"{base}/products/{pid}/versions",
            headers=CSRF,
            json={**TERMS, "selling_price_rials": 1.5},
        ).status_code
        == 422
    )
    assert (
        browser.patch(
            f"{base}/versions/{vid}", headers=CSRF, json={"selling_price_rials": 1}
        ).status_code
        == 405
    )
    assert browser.delete(f"{base}/versions/{vid}", headers=CSRF).status_code == 405
    assert (
        browser.post(
            f"{base}/products/{pid}/state", headers=CSRF, json={"state": "archived"}
        ).status_code
        == 200
    )
    assert browser.get(f"{base}/products/{pid}/current").status_code == 404
    assert browser.get(f"{base}/versions/{vid}").status_code == 200
    assert len(browser.get(f"{base}/products/{pid}/versions").json()) == 1
    assert browser.get(f"{base}/categories/{cid}/products").json() == []
    # Issue #78 (spec §6.4): archived rows appear only through the archive filter.
    assert browser.get(f"{base}/categories/{cid}/products?include_unavailable=true").json() == []
    archived = f"{base}/categories/{cid}/products?include_unavailable=true&include_archived=true"
    assert len(browser.get(archived).json()) == 1
    assert browser.get(f"{base}/versions/{uuid4()}").status_code == 404
    assert browser.post(f"{base}/categories", json={"name": "csrf"}).status_code == 403
    browser.cookies.clear()
    assert (
        browser.post(f"{base}/categories", headers=CSRF, json={"name": "unauth"}).status_code == 401
    )


def test_granular_admin_permissions_at_service_and_http(
    engine: Engine, owner: IssuedAdminSession, browser: TestClient
) -> None:
    with Session(engine) as session, session.begin():
        user = User()
        session.add(user)
        session.flush()
        admin = Admin(user_id=user.id)
        role = Role(name="catalog_editor")
        session.add_all([admin, role])
        session.flush()
        session.add(AdminRole(admin_id=admin.id, role_id=role.id))
        session.add(RolePermission(role_id=role.id, permission_key=PermissionCode.CATALOG_READ))
        issued = create_admin_session(
            session, verified_principal=VerifiedAdminPrincipal(admin.id), lifetime_seconds=3600
        )
        role_id = role.id
        _, product, version = seed(session, owner)
        pid, vid = product.id, version.id
        profile_id = session.scalar(
            select(ProductProviderMapping.profile_id).where(
                ProductProviderMapping.product_version_id == vid
            )
        )
        with pytest.raises(PermissionDenied):
            create_category(session, issued.principal, CategoryInput(name="denied"))
        with pytest.raises(PermissionDenied):
            read_historical_version(session, issued.principal, vid)
    browser.cookies.set(ADMIN_COOKIE, issued.credential.get_secret_value())
    assert browser.get("/admin/catalog/categories").status_code == 200
    assert (
        browser.post("/admin/catalog/categories", headers=CSRF, json={"name": "denied"}).status_code
        == 403
    )
    assert browser.get(f"/admin/catalog/versions/{vid}").status_code == 403
    with Session(engine) as session, session.begin():
        session.add(RolePermission(role_id=role_id, permission_key=PermissionCode.CATALOG_MANAGE))
    assert (
        browser.post(
            "/admin/catalog/categories", headers=CSRF, json={"name": "allowed"}
        ).status_code
        == 201
    )
    assert (
        browser.post(
            f"/admin/catalog/products/{pid}/versions", headers=CSRF, json=TERMS
        ).status_code
        == 403
    )
    with Session(engine) as session, session.begin():
        session.add_all(
            [
                RolePermission(role_id=role_id, permission_key=permission)
                for permission in [
                    PermissionCode.PRICING_MANAGE,
                    PermissionCode.PRICING_READ,
                    PermissionCode.PROVIDERS_MANAGE,
                ]
            ]
        )
    assert (
        browser.post(
            f"/admin/catalog/products/{pid}/versions",
            headers=CSRF,
            json={**TERMS, "profile_id": str(profile_id)},
        ).status_code
        == 201
    )
    assert browser.get(f"/admin/catalog/versions/{vid}").status_code == 200
    with Session(engine) as session, session.begin():
        session.execute(delete(AdminRole).where(AdminRole.admin_id == issued.principal.admin_id))
    assert (
        browser.post(
            "/admin/catalog/categories", headers=CSRF, json={"name": "revoked"}
        ).status_code
        == 403
    )


@pytest.mark.parametrize(
    "model,values",
    [
        (ProductCategory, {"name": " "}),
        (ProductCategory, {"name": "bad", "display_order": -1}),
        (ProductCategory, {"name": "bad", "state": "unknown"}),
        (Product, {"name": "bad", "category_id": uuid4()}),
    ],
)
def test_category_and_product_database_constraints(
    engine: Engine, model: type, values: dict
) -> None:
    with Session(engine) as session, pytest.raises(IntegrityError), session.begin():
        session.add(model(**values))
        session.flush()


def test_failed_publication_restores_previous_version(
    engine: Engine, owner: IssuedAdminSession
) -> None:
    with Session(engine) as session, session.begin():
        _, product, old = seed(session, owner)
        product_id, version_id = product.id, old.id
        events = session.scalar(select(func.count()).select_from(AdminAuditLog))
    # Deliberately bypass request validation to exercise the final DB safety boundary.
    with Session(engine) as session, pytest.raises(IntegrityError), session.begin():
        publish_version(
            session,
            owner.principal,
            product_id,
            VersionInput.model_construct(**{**TERMS, "selling_price_rials": 0}),
        )
    with Session(engine) as session:
        assert resolve_current_version(session, product_id).id == version_id
        assert session.scalar(select(func.count()).select_from(ProductVersion)) == 1
        assert session.scalar(select(func.count()).select_from(AdminAuditLog)) == events


def test_api_selection_and_metadata_paths(
    engine, owner: IssuedAdminSession, browser: TestClient
) -> None:
    base = "/admin/catalog"
    cid = browser.post(f"{base}/categories", headers=CSRF, json={"name": "old"}).json()["id"]
    pid = browser.post(
        f"{base}/categories/{cid}/products", headers=CSRF, json={"name": "old"}
    ).json()["id"]
    assert (
        browser.post(
            f"{base}/categories/{cid}/details",
            headers=CSRF,
            json={"name": "new", "display_order": 3},
        ).json()["display_order"]
        == 3
    )
    assert (
        browser.post(f"{base}/products/{pid}/details", headers=CSRF, json={"name": "new"}).json()[
            "name"
        ]
        == "new"
    )
    from catalog_fixtures import profile

    with Session(engine) as session, session.begin():
        profile_id = profile(session).id
    vid = browser.post(
        f"{base}/products/{pid}/versions",
        headers=CSRF,
        json={**TERMS, "profile_id": str(profile_id)},
    ).json()["id"]
    assert (
        browser.post(
            f"{base}/products/{pid}/state", headers=CSRF, json={"state": "available"}
        ).status_code
        == 200
    )
    selection = f"{base}/products/{pid}/selection"
    assert browser.post(selection, headers=CSRF, json={"version_id": None}).json() is None
    assert browser.get(f"{base}/products/{pid}/current").status_code == 404
    assert browser.post(selection, headers=CSRF, json={"version_id": vid}).json()["is_current"]
    unavailable = browser.post(
        f"{base}/products/{pid}/versions", headers=CSRF, json={**TERMS, "availability": "disabled"}
    ).json()["id"]
    assert (
        browser.post(selection, headers=CSRF, json={"version_id": unavailable}).status_code == 409
    )
    assert (
        browser.post(
            f"{base}/categories/{cid}/state", headers=CSRF, json={"state": "disabled"}
        ).status_code
        == 200
    )
    assert browser.get(f"{base}/categories").json() == []
    assert len(browser.get(f"{base}/categories?include_unavailable=true").json()) == 1
    assert browser.post(selection, headers=CSRF, json={"version_id": vid}).status_code == 409
