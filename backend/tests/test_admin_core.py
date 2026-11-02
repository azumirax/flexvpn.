# ruff: noqa: F811
"""Phase 5-B1: object scope, Admin/Role/customer management, login-proof fence."""

import re
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from test_admin_console import CSRF, STAFF_ID, login, world  # noqa: F401

from flexvpn.access import (
    PermissionCode as P,
)
from flexvpn.access import (
    Scope,
    effective_access,
    has_permission,
    permission_scope,
)
from flexvpn.admin_auth import ADMIN_COOKIE
from flexvpn.admin_sessions import IssuedAdminSession, VerifiedAdminPrincipal, create_admin_session
from flexvpn.identity import link_telegram_identity
from flexvpn.models import (
    Admin,
    AdminAuditLog,
    AdminLoginProof,
    AdminRole,
    AdminSession,
    CustomerAssignment,
    CustomerBlock,
    Installation,
    Role,
    RolePermission,
)

pytestmark = pytest.mark.integration


def make_admin(
    engine: Engine, grants: list[tuple[P, str]], *, telegram_id: int | None = None
) -> tuple[IssuedAdminSession, UUID]:
    with Session(engine) as session, session.begin():
        identity = link_telegram_identity(
            session, telegram_id=telegram_id or 200_000_000 + uuid4().int % 1_000_000
        )
        admin = Admin(user_id=identity.user_id)
        role = Role(name=f"role-{uuid4()}")
        session.add_all([admin, role])
        session.flush()
        session.add(AdminRole(admin_id=admin.id, role_id=role.id))
        session.add_all(
            RolePermission(role_id=role.id, permission_key=code.value, scope=scope)
            for code, scope in grants
        )
        session.flush()
        issued = create_admin_session(
            session, verified_principal=VerifiedAdminPrincipal(admin.id), lifetime_seconds=3600
        )
        return issued, role.id


def customer(engine: Engine, telegram_id: int, username: str | None = None):
    with Session(engine) as session, session.begin():
        return link_telegram_identity(session, telegram_id=telegram_id, username=username).user_id


def assign(engine: Engine, user_id, admin_id) -> None:
    with Session(engine) as session, session.begin():
        session.add(
            CustomerAssignment(user_id=user_id, admin_id=admin_id, assigned_by_admin_id=admin_id)
        )


def as_admin(browser: TestClient, issued: IssuedAdminSession) -> TestClient:
    browser.cookies.clear()
    browser.cookies.set(ADMIN_COOKIE, issued.credential.get_secret_value())
    return browser


def key() -> dict[str, str]:
    return {**CSRF, "Idempotency-Key": str(uuid4())}


# ------------------------------------------------------------ scope model


def test_scope_resolution_is_fail_closed(engine: Engine, phase2_owner: IssuedAdminSession) -> None:
    own, _ = make_admin(
        engine,
        [(P.USERS_READ, "own"), (P.SUBSCRIPTIONS_READ, "global"), (P.ADMINS_READ, "own")],
    )
    mixed, mixed_role = make_admin(engine, [(P.USERS_READ, "own")])
    with Session(engine) as session, session.begin():
        admin_id = own.principal.admin_id
        assert permission_scope(session, admin_id, P.USERS_READ) is Scope.OWN
        assert permission_scope(session, admin_id, P.SUBSCRIPTIONS_READ) is Scope.GLOBAL
        # An OWN grant never satisfies an unscoped check, and non-scopable codes ignore OWN.
        assert not has_permission(session, admin_id, P.USERS_READ)
        assert permission_scope(session, admin_id, P.ADMINS_READ) is None
        access = effective_access(session, admin_id)
        assert access.scopes[P.USERS_READ] is Scope.OWN and P.ADMINS_READ not in access.scopes
        assert permission_scope(session, admin_id, "unknown.code") is None
        # GLOBAL from any role beats OWN from another.
        extra = Role(name=f"extra-{uuid4()}")
        session.add(extra)
        session.flush()
        session.add(AdminRole(admin_id=mixed.principal.admin_id, role_id=extra.id))
        session.add(RolePermission(role_id=extra.id, permission_key=P.USERS_READ.value))
        session.flush()
        assert permission_scope(session, mixed.principal.admin_id, P.USERS_READ) is Scope.GLOBAL
        # Owner wildcard stays GLOBAL and is not narrowed by the migration default.
        owner = effective_access(session, phase2_owner.principal.admin_id)
        assert owner.is_owner and set(owner.scopes.values()) == {Scope.GLOBAL}
        assert set(owner.scopes) == set(P)
    with pytest.raises(IntegrityError), Session(engine) as session, session.begin():
        session.execute(
            update(RolePermission).where(RolePermission.role_id == mixed_role).values(scope="bad")
        )


# --------------------------------------------------------- customer scope


def test_scoped_admin_sees_only_assigned_customers(
    engine: Engine, phase2_owner: IssuedAdminSession, phase2_browser: TestClient
) -> None:
    mine, _ = make_admin(engine, [(P.USERS_READ, "own"), (P.USERS_BLOCK, "own")])
    other, _ = make_admin(engine, [(P.USERS_READ, "own")])
    a, b, c = (customer(engine, 710_000_000 + n, f"cust_{n}") for n in (1, 2, 3))
    assign(engine, a, mine.principal.admin_id)
    assign(engine, b, other.principal.admin_id)

    owner_view = phase2_browser.get("/admin/customers").json()
    assert owner_view["total"] >= 3
    scoped = as_admin(phase2_browser, mine)
    page = scoped.get("/admin/customers").json()
    assert page["total"] == 1 and [i["user_id"] for i in page["items"]] == [str(a)]
    assert page["items"][0]["assigned_admin_id"] == str(mine.principal.admin_id)
    # Search, count, direct ID and resolve cannot reveal customers outside the scope.
    for uid, tid, name in ((b, 710_000_002, "cust_2"), (c, 710_000_003, "cust_3")):
        assert scoped.get(f"/admin/customers/{uid}").status_code == 404
        assert scoped.get("/admin/customers", params={"telegram_id": tid}).json()["total"] == 0
        assert scoped.get("/admin/customers", params={"username": name}).json()["items"] == []
        assert (
            scoped.post(
                "/admin/customers/resolve", json={"telegram_id": tid}, headers=CSRF
            ).status_code
            == 404
        )
    missing = scoped.get(f"/admin/customers/{uuid4()}")
    assert (
        missing.status_code == 404 and missing.json() == scoped.get(f"/admin/customers/{b}").json()
    )
    assert scoped.get(f"/admin/customers/{a}").status_code == 200
    unassigned = scoped.get("/admin/customers", params={"assignment": "unassigned"}).json()
    assert unassigned["total"] == 0
    # Owner/global still sees the unassigned customer; historical customers stay global-only.
    owner = as_admin(phase2_browser, phase2_owner)
    assert owner.get(f"/admin/customers/{c}").status_code == 200
    assert owner.get("/admin/customers", params={"assignment": "unassigned"}).json()["total"] >= 1
    # Reassignment is effective on the very next request (live scope).
    r = owner.post(
        f"/admin/customers/{a}/assignment",
        json={
            "admin_id": str(other.principal.admin_id),
            "expected_admin_id": str(mine.principal.admin_id),
        },
        headers=CSRF,
    )
    assert r.status_code == 204
    scoped = as_admin(phase2_browser, mine)
    assert scoped.get(f"/admin/customers/{a}").status_code == 404
    assert scoped.get("/admin/customers").json()["total"] == 0


def test_block_and_service_reads_enforce_scope(
    engine: Engine, phase2_owner: IssuedAdminSession, phase2_browser: TestClient
) -> None:
    mine, _ = make_admin(
        engine, [(P.USERS_READ, "own"), (P.USERS_BLOCK, "own"), (P.SUBSCRIPTIONS_READ, "own")]
    )
    a, b = customer(engine, 720_000_001), customer(engine, 720_000_002)
    assign(engine, a, mine.principal.admin_id)
    scoped = as_admin(phase2_browser, mine)
    body = {"blocked": True, "reason": "abuse"}
    assert (
        scoped.post(
            f"/admin/customer-controls/users/{b}/block", json=body, headers=key()
        ).status_code
        == 404
    )
    assert scoped.get(f"/admin/customer-controls/users/{b}/block").status_code == 404
    assert (
        scoped.post(
            f"/admin/customer-controls/users/{a}/block", json=body, headers=key()
        ).status_code
        == 200
    )
    assert scoped.get(f"/admin/customer-controls/users/{a}/block").json() == {"blocked": True}
    assert scoped.get("/admin/customers", params={"blocked": True}).json()["total"] == 1
    # Scoped admins cannot widen their view through wallet or any other unscoped admin route.
    assert scoped.get("/admin/customer-controls/wallets").status_code == 403
    assert scoped.get("/admin/providers/operations").status_code == 403
    assert scoped.get("/admin/services").json()["total"] == 0
    assert scoped.get(f"/admin/subscriptions?user_id={b}").json() == []
    with Session(engine) as session:
        assert (
            session.scalar(select(CustomerBlock.blocked).where(CustomerBlock.user_id == b)) is None
        )
        assert (
            session.scalar(
                select(func.count())
                .select_from(AdminAuditLog)
                .where(AdminAuditLog.action == "customer.controlled")
            )
            == 1
        )


def test_assignment_security_and_staleness(
    engine: Engine, phase2_owner: IssuedAdminSession, phase2_browser: TestClient
) -> None:
    scoped, _ = make_admin(engine, [(P.USERS_READ, "own"), (P.USERS_MANAGE, "own")])
    helper, _ = make_admin(engine, [(P.USERS_READ, "own")])
    inactive, _ = make_admin(engine, [(P.USERS_READ, "own")])
    cust = customer(engine, 730_000_001)
    with Session(engine) as session, session.begin():
        session.execute(
            update(Admin).where(Admin.id == inactive.principal.admin_id).values(is_active=False)
        )
    me = str(scoped.principal.admin_id)
    # A scoped admin (even holding users.manage as OWN) can neither self-assign nor reassign.
    client = as_admin(phase2_browser, scoped)
    assert (
        client.post(
            f"/admin/customers/{cust}/assignment",
            json={"admin_id": me, "expected_admin_id": None},
            headers=CSRF,
        ).status_code
        == 403
    )
    owner = as_admin(phase2_browser, phase2_owner)
    url = f"/admin/customers/{cust}/assignment"
    post = lambda **body: owner.post(url, json=body, headers=CSRF)  # noqa: E731
    assert (
        post(admin_id=str(inactive.principal.admin_id), expected_admin_id=None).status_code == 409
    )
    assert (
        post(admin_id=str(uuid4()), expected_admin_id=None).json()["detail"]
        == "assignee_unavailable"
    )
    assert post(admin_id=me, expected_admin_id=None).status_code == 204
    # Second admin working from the older screen state fails instead of overwriting.
    stale = post(admin_id=str(helper.principal.admin_id), expected_admin_id=None)
    assert stale.status_code == 409 and stale.json()["detail"] == "stale"
    assert post(admin_id=str(helper.principal.admin_id), expected_admin_id=me).status_code == 204
    assert post(admin_id=None, expected_admin_id=str(helper.principal.admin_id)).status_code == 204
    with Session(engine) as session:
        assert session.get(CustomerAssignment, cust) is None
        audits = session.scalar(
            select(func.count())
            .select_from(AdminAuditLog)
            .where(AdminAuditLog.action == "customer.assigned")
        )
        assert audits == 3


def test_concurrent_assignment_has_one_winner(
    engine: Engine, phase2_owner: IssuedAdminSession, phase2_browser: TestClient
) -> None:
    one, _ = make_admin(engine, [(P.USERS_READ, "own")])
    two, _ = make_admin(engine, [(P.USERS_READ, "own")])
    cust = customer(engine, 740_000_001)
    owner = as_admin(phase2_browser, phase2_owner)

    def attempt(target):
        return owner.post(
            f"/admin/customers/{cust}/assignment",
            json={"admin_id": str(target.principal.admin_id), "expected_admin_id": None},
            headers=CSRF,
        ).status_code

    with ThreadPoolExecutor(2) as pool:
        codes = sorted(pool.map(attempt, [one, two]))
    assert codes == [204, 409]
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(CustomerAssignment)) == 1


def test_scope_revocation_applies_to_live_session(
    engine: Engine, phase2_browser: TestClient
) -> None:
    scoped, role = make_admin(engine, [(P.USERS_READ, "own")])
    cust = customer(engine, 750_000_001)
    assign(engine, cust, scoped.principal.admin_id)
    client = as_admin(phase2_browser, scoped)
    assert client.get(f"/admin/customers/{cust}").status_code == 200
    with Session(engine) as session, session.begin():
        session.execute(delete(CustomerAssignment))
    assert client.get(f"/admin/customers/{cust}").status_code == 404
    with Session(engine) as session, session.begin():
        session.execute(delete(RolePermission).where(RolePermission.role_id == role))
    assert client.get("/admin/customers").status_code == 403
    assert client.get("/admin/me").json()["permissions"] == []


# -------------------------------------------------- admins and roles


def test_admin_directory_identity_resolution_and_creation(
    engine: Engine, phase2_owner: IssuedAdminSession, phase2_browser: TestClient
) -> None:
    person = customer(engine, 760_000_001, "future_admin")
    with Session(engine) as session, session.begin():
        role = Role(name="support-lite")
        session.add(role)
        session.flush()
        session.add(RolePermission(role_id=role.id, permission_key=P.USERS_READ.value, scope="own"))
        role_id = role.id
    owner = as_admin(phase2_browser, phase2_owner)
    unknown = owner.post("/admin/admins/resolve", json={"telegram_id": 760_000_999}, headers=CSRF)
    assert unknown.status_code == 404
    found = owner.post(
        "/admin/admins/resolve", json={"telegram_id": 760_000_001}, headers=CSRF
    ).json()
    assert found["user_id"] == str(person) and found["admin_id"] is None
    # The confirmed identity and numeric ID must still match at creation time.
    wrong = owner.post(
        "/admin/admins",
        headers=CSRF,
        json={"telegram_id": 760_000_001, "user_id": str(uuid4()), "role_ids": []},
    )
    assert wrong.status_code == 404
    created = owner.post(
        "/admin/admins",
        headers=CSRF,
        json={"telegram_id": 760_000_001, "user_id": str(person), "role_ids": [str(role_id)]},
    )
    assert created.status_code == 201
    admin_id = created.json()["id"]
    assert (
        owner.post(
            "/admin/admins",
            headers=CSRF,
            json={"telegram_id": 760_000_001, "user_id": str(person), "role_ids": []},
        ).json()["detail"]
        == "already_admin"
    )
    detail = owner.get(f"/admin/admins/{admin_id}").json()
    assert detail["permissions"] == [{"code": "users.read", "scope": "own"}]
    assert detail["roles"][0]["name"] == "support-lite" and detail["is_owner"] is False
    listing = owner.get("/admin/admins", params={"telegram_id": 760_000_001}).json()
    assert listing["total"] == 1
    # Deactivation kills live sessions immediately; reactivation restores access.
    with Session(engine) as session, session.begin():
        issued = create_admin_session(
            session,
            verified_principal=VerifiedAdminPrincipal(UUID(admin_id)),
            lifetime_seconds=3600,
        )
    as_admin(phase2_browser, issued)
    assert phase2_browser.get("/admin/me").status_code == 200
    owner = as_admin(phase2_browser, phase2_owner)
    assert (
        owner.post(
            f"/admin/admins/{admin_id}/active", json={"active": False}, headers=CSRF
        ).status_code
        == 204
    )
    as_admin(phase2_browser, issued)
    assert phase2_browser.get("/admin/me").status_code == 401
    with Session(engine) as session:
        assert session.scalar(
            select(AdminSession.revoked_at).where(AdminSession.id == issued.principal.session_id)
        )
        actions = set(session.scalars(select(AdminAuditLog.action)))
    assert {"admin.created", "admin.roles_changed", "admin.updated"} <= actions
    # Without admins.manage the identity lookup is denied, not an oracle.
    reader, _ = make_admin(engine, [(P.ADMINS_READ, "global")])
    as_admin(phase2_browser, reader)
    assert (
        phase2_browser.post(
            "/admin/admins/resolve", json={"telegram_id": 760_000_001}, headers=CSRF
        ).status_code
        == 403
    )


def test_owner_is_protected_from_management(
    engine: Engine, phase2_owner: IssuedAdminSession, phase2_browser: TestClient
) -> None:
    manager, _ = make_admin(
        engine,
        [
            (P.ADMINS_MANAGE, "global"),
            (P.ADMINS_READ, "global"),
            (P.ROLES_MANAGE, "global"),
            (P.ROLES_READ, "global"),
        ],
    )
    with Session(engine) as session:
        owner_admin = session.scalar(select(Installation.owner_admin_id))
        owner_role = session.scalar(select(Role.id).where(Role.name == "owner"))
    client = as_admin(phase2_browser, manager)
    assert (
        client.post(
            f"/admin/admins/{owner_admin}/active", json={"active": False}, headers=CSRF
        ).json()["detail"]
        == "owner_protected"
    )
    assert (
        client.post(
            f"/admin/admins/{owner_admin}/roles",
            headers=CSRF,
            json={"role_ids": [], "expected_role_ids": [str(owner_role)]},
        ).status_code
        == 409
    )
    owner = as_admin(phase2_browser, phase2_owner)
    # Not even the owner can deactivate themselves or edit the owner role.
    assert (
        owner.post(
            f"/admin/admins/{owner_admin}/active", json={"active": False}, headers=CSRF
        ).status_code
        == 409
    )
    detail = owner.get(f"/admin/roles/{owner_role}").json()
    assert detail["is_system"] is True
    body = {"name": "owner", "permissions": [], "expected_version": detail["version"]}
    assert (
        owner.post(f"/admin/roles/{owner_role}", json=body, headers=CSRF).json()["detail"]
        == "owner_role_protected"
    )
    created = owner.post("/admin/roles", json={"name": "Owner", "permissions": []}, headers=CSRF)
    assert created.json()["detail"] == "owner_role_protected"
    # Wildcard is not a grantable permission code, and the owner role cannot be assigned.
    assert (
        owner.post(
            "/admin/roles", headers=CSRF, json={"name": "wild", "permissions": [{"code": "*"}]}
        ).status_code
        == 422
    )
    with Session(engine) as session:
        assert session.scalar(select(Admin.is_active).where(Admin.id == owner_admin))
        assert (
            session.scalar(
                select(func.count())
                .select_from(RolePermission)
                .where(RolePermission.role_id == owner_role)
            )
            == 1
        )


def test_role_editing_cannot_escalate(
    engine: Engine, phase2_owner: IssuedAdminSession, phase2_browser: TestClient
) -> None:
    manager, own_role = make_admin(
        engine,
        [
            (P.ROLES_MANAGE, "global"),
            (P.ROLES_READ, "global"),
            (P.ADMINS_MANAGE, "global"),
            (P.ADMINS_READ, "global"),
            (P.USERS_READ, "own"),
        ],
    )
    client = as_admin(phase2_browser, manager)

    def role(name: str, *grants: tuple[str, str]):
        return client.post(
            "/admin/roles",
            headers=CSRF,
            json={"name": name, "permissions": [{"code": c, "scope": s} for c, s in grants]},
        )

    assert role("beyond", ("wallet_admin.adjust", "global")).json()["detail"] == "exceeds_authority"
    # OWN cannot self-upgrade to GLOBAL, directly or by editing a role.
    assert role("upgrade", ("users.read", "global")).json()["detail"] == "exceeds_authority"
    assert role("meaningless", ("catalog.read", "own")).json()["detail"] == "scope_not_applicable"
    assert (
        role("dup", ("users.read", "own"), ("users.read", "own")).json()["detail"]
        == "duplicate_permission"
    )
    ok = role("narrow", ("users.read", "own"))
    assert ok.status_code == 201
    rid = ok.json()["id"]
    detail = client.get(f"/admin/roles/{rid}").json()
    edit = lambda grants, version=detail["version"]: client.post(  # noqa: E731
        f"/admin/roles/{rid}",
        headers=CSRF,
        json={"name": "narrow", "permissions": grants, "expected_version": version},
    )
    assert edit([{"code": "users.read", "scope": "global"}]).json()["detail"] == "exceeds_authority"
    assert edit([{"code": "users.read", "scope": "own"}]).json() == {
        "version": detail["version"] + 1
    }
    # Stale concurrent edit (old version) fails safely and changes nothing.
    stale = edit([], version=detail["version"])
    assert stale.status_code == 409 and stale.json()["detail"] == "stale"
    assert client.get(f"/admin/roles/{rid}").json()["permissions"] == [
        {"code": "users.read", "scope": "own"}
    ]
    # A role holding authority the actor lacks cannot be edited (or assigned) by them.
    with Session(engine) as session, session.begin():
        big = Role(name="big")
        session.add(big)
        session.flush()
        session.add(RolePermission(role_id=big.id, permission_key=P.WALLET_ADMIN_ADJUST.value))
        big_id = big.id
        person = link_telegram_identity(session, telegram_id=770_000_001).user_id
    assert (
        client.post(
            f"/admin/roles/{big_id}",
            headers=CSRF,
            json={"name": "big", "permissions": [], "expected_version": 1},
        ).json()["detail"]
        == "exceeds_authority"
    )
    assert (
        client.post(
            "/admin/admins",
            headers=CSRF,
            json={"telegram_id": 770_000_001, "user_id": str(person), "role_ids": [str(big_id)]},
        ).json()["detail"]
        == "exceeds_authority"
    )
    assert (
        client.post(
            "/admin/roles", headers=CSRF, json={"name": "narrow", "permissions": []}
        ).json()["detail"]
        == "name_taken"
    )
    # Self role changes are refused; so is acting on an admin with greater authority.
    me = manager.principal.admin_id
    assert (
        client.post(
            f"/admin/admins/{me}/roles",
            headers=CSRF,
            json={"role_ids": [], "expected_role_ids": [str(own_role)]},
        ).json()["detail"]
        == "self_change"
    )
    strong, _ = make_admin(engine, [(P.WALLET_ADMIN_ADJUST, "global")])
    assert (
        client.post(
            f"/admin/admins/{strong.principal.admin_id}/active",
            json={"active": False},
            headers=CSRF,
        ).json()["detail"]
        == "exceeds_authority"
    )


def test_concurrent_role_edits_have_one_winner(
    engine: Engine, phase2_owner: IssuedAdminSession, phase2_browser: TestClient
) -> None:
    owner = as_admin(phase2_browser, phase2_owner)
    rid = owner.post(
        "/admin/roles", headers=CSRF, json={"name": "shared", "permissions": []}
    ).json()["id"]

    def edit(code: str) -> int:
        return owner.post(
            f"/admin/roles/{rid}",
            headers=CSRF,
            json={
                "name": "shared",
                "expected_version": 1,
                "permissions": [{"code": code, "scope": "global"}],
            },
        ).status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(edit, ["audit.read", "catalog.read"])) == [200, 409]
    detail = owner.get(f"/admin/roles/{rid}").json()
    assert detail["version"] == 2 and len(detail["permissions"]) == 1


def test_admin_roles_assignment_is_stale_checked(
    engine: Engine, phase2_owner: IssuedAdminSession, phase2_browser: TestClient
) -> None:
    target, first = make_admin(engine, [(P.AUDIT_READ, "global")])
    owner = as_admin(phase2_browser, phase2_owner)
    second = owner.post(
        "/admin/roles", headers=CSRF, json={"name": "second", "permissions": []}
    ).json()["id"]
    url = f"/admin/admins/{target.principal.admin_id}/roles"
    stale = owner.post(url, headers=CSRF, json={"role_ids": [second], "expected_role_ids": []})
    assert stale.status_code == 409 and stale.json()["detail"] == "stale"
    done = owner.post(
        url, headers=CSRF, json={"role_ids": [second], "expected_role_ids": [str(first)]}
    )
    assert done.status_code == 204
    # Removing the old role revokes its permissions on the live session immediately.
    as_admin(phase2_browser, target)
    assert phase2_browser.get("/admin/audit").status_code == 403


# -------------------------------------------------------- surface checks


EXEMPT = ("/admin/auth/telegram", "/admin/me", "/admin/session/")


def test_every_admin_route_fails_closed_for_roleless_and_customer_sessions(
    engine: Engine, phase2_browser: TestClient
) -> None:
    roleless, _ = make_admin(engine, [])
    paths = phase2_browser.get("/openapi.json").json()["paths"]
    as_admin(phase2_browser, roleless)
    checked = 0
    for path, methods in paths.items():
        if not path.startswith("/admin/") or path.startswith(EXEMPT):
            continue
        concrete = re.sub(r"\{[^}]+\}", str(uuid4()), path)
        for method in methods:
            response = phase2_browser.request(
                method.upper(), concrete, headers=key(), json={} if method != "get" else None
            )
            # Validation may precede authorization, but nothing may ever succeed or crash.
            allowed = {403, 422}
            assert response.status_code in allowed, (method, path, response.status_code)
            checked += 1
    assert checked > 40
    # Customer/payment cookies never authenticate admin routes.
    phase2_browser.cookies.clear()
    for name in ("flexvpn_customer_session", "flexvpn_payment_session"):
        phase2_browser.cookies.set(name, "fvcs_" + "x" * 43)
    for path in ("/admin/admins", "/admin/customers", "/admin/services", "/admin/roles"):
        assert phase2_browser.get(path).status_code == 401


def test_provider_connection_view_never_exposes_secret_reference(
    engine: Engine, phase2_browser: TestClient
) -> None:
    from catalog_fixtures import profile

    with Session(engine) as session, session.begin():
        profile(session)
    rows = phase2_browser.get("/admin/providers/connections").json()
    assert rows and all("secret" not in field for row in rows for field in row)
    assert "secret://" not in str(rows)


# ------------------------------------------------------------ login fence


def test_login_proof_is_single_use_and_stores_only_a_digest(
    world: TestClient, engine: Engine, bootstrap_config
) -> None:
    from test_admin_console import signed

    proof = signed(bootstrap_config.bot_token, STAFF_ID)
    first = world.post("/admin/auth/telegram", headers=CSRF, json={"init_data": proof})
    assert first.status_code == 204
    again = world.post("/admin/auth/telegram", headers=CSRF, json={"init_data": proof})
    unknown = world.post(
        "/admin/auth/telegram",
        headers=CSRF,
        json={"init_data": signed(bootstrap_config.bot_token, 999_999_999)},
    )
    # Replay and unknown identity are indistinguishable; a fresh later proof still works.
    assert again.status_code == unknown.status_code == 401 and again.json() == unknown.json()
    assert login(world, bootstrap_config.bot_token, STAFF_ID).status_code == 204
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(AdminSession)) == 2
        stored = list(session.scalars(select(AdminLoginProof.digest)))
        assert len(stored) == 2 and all(re.fullmatch(r"[0-9a-f]{64}", d) for d in stored)
        assert not any(d in proof for d in stored)
    # Expired fence rows are pruned by the next login.
    with Session(engine) as session, session.begin():
        session.execute(
            update(AdminLoginProof).values(
                expires_at=func.now() - func.make_interval(0, 0, 0, 0, 0, 5)
            )
        )
    assert login(world, bootstrap_config.bot_token, STAFF_ID).status_code == 204
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(AdminLoginProof)) == 1


def test_concurrent_replay_mints_one_session(
    world: TestClient, engine: Engine, bootstrap_config
) -> None:
    from test_admin_console import signed

    proof = signed(bootstrap_config.bot_token, STAFF_ID)

    def attempt(_):
        return world.post(
            "/admin/auth/telegram", headers=CSRF, json={"init_data": proof}
        ).status_code

    with ThreadPoolExecutor(4) as pool:
        codes = sorted(pool.map(attempt, range(4)))
    assert codes == [204, 401, 401, 401]
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(AdminSession)) == 1


# ------------------------------------------------------------ G4 role archive


def test_role_archive_and_restore_rules(
    engine: Engine, phase2_owner: IssuedAdminSession, phase2_browser: TestClient
) -> None:
    target, _ = make_admin(engine, [(P.AUDIT_READ, "global")])
    owner = as_admin(phase2_browser, phase2_owner)
    rid = owner.post(
        "/admin/roles",
        headers=CSRF,
        json={"name": "seasonal", "permissions": [{"code": "audit.read", "scope": "global"}]},
    ).json()["id"]
    url = f"/admin/admins/{target.principal.admin_id}/roles"
    detail = owner.get(f"/admin/admins/{target.principal.admin_id}").json()
    current = [r["id"] for r in detail["roles"]]
    assert (
        owner.post(
            url, headers=CSRF, json={"role_ids": [*current, rid], "expected_role_ids": current}
        ).status_code
        == 204
    )

    def state(action: str, version: int, client: TestClient = owner, headers=CSRF):
        return client.post(
            f"/admin/roles/{rid}/{action}", headers=headers, json={"expected_version": version}
        )

    # An assigned role cannot be archived; a stale screen is refused before anything else.
    assert state("archive", 1).json()["detail"] == "role_assigned"
    assert state("archive", 7).json()["detail"] == "stale"
    assert (
        owner.post(
            url, headers=CSRF, json={"role_ids": current, "expected_role_ids": [*current, rid]}
        ).status_code
        == 204
    )
    assert state("archive", 1, headers={}).status_code == 403  # CSRF
    archived = state("archive", 1)
    assert archived.status_code == 200 and archived.json() == {"version": 2}
    assert state("archive", 2).json()["detail"] == "already_archived"

    # Hidden from pickers, visible on request, and frozen: no assignment, no edit.
    assert rid not in {r["id"] for r in owner.get("/admin/roles").json()}
    listed = {r["id"]: r for r in owner.get("/admin/roles?include_archived=true").json()}
    assert listed[rid]["archived_at"] is not None and listed[rid]["admin_count"] == 0
    assert owner.get(f"/admin/roles/{rid}").json()["archived_at"] is not None
    refused = owner.post(
        url, headers=CSRF, json={"role_ids": [*current, rid], "expected_role_ids": current}
    )
    assert refused.status_code == 409 and refused.json()["detail"] == "role_archived"
    edit = owner.post(
        f"/admin/roles/{rid}",
        headers=CSRF,
        json={"name": "seasonal", "permissions": [], "expected_version": 2},
    )
    assert edit.json()["detail"] == "role_archived"

    # Restore brings the same name and grants back; the role is assignable again.
    assert state("restore", 1).json()["detail"] == "stale"
    restored = state("restore", 2)
    assert restored.status_code == 200 and restored.json() == {"version": 3}
    assert state("restore", 3).json()["detail"] == "not_archived"
    detail = owner.get(f"/admin/roles/{rid}").json()
    assert detail["archived_at"] is None and detail["name"] == "seasonal"
    assert detail["permissions"] == [{"code": "audit.read", "scope": "global"}]
    assert (
        owner.post(
            url, headers=CSRF, json={"role_ids": [*current, rid], "expected_role_ids": current}
        ).status_code
        == 204
    )

    # The owner role is never archived; roles are never deleted.
    with Session(engine) as session:
        owner_role = session.scalar(select(Role).where(Role.name == "owner"))
        assert owner_role is not None
        actions = set(
            session.scalars(
                select(AdminAuditLog.action).where(AdminAuditLog.target_id == UUID(rid))
            )
        )
    owner_state = owner.post(
        f"/admin/roles/{owner_role.id}/archive",
        headers=CSRF,
        json={"expected_version": owner_role.version},
    )
    assert owner_state.json()["detail"] == "owner_role_protected"
    assert {"role.archived", "role.restored"} <= actions


def test_role_archive_needs_authority_over_the_role(
    engine: Engine, phase2_owner: IssuedAdminSession, phase2_browser: TestClient
) -> None:
    owner = as_admin(phase2_browser, phase2_owner)
    rid = owner.post(
        "/admin/roles",
        headers=CSRF,
        json={"name": "broad", "permissions": [{"code": "audit.read", "scope": "global"}]},
    ).json()["id"]
    reader, _ = make_admin(engine, [(P.ROLES_READ, "global")])
    body = {"expected_version": 1}
    client = as_admin(phase2_browser, reader)
    assert client.post(f"/admin/roles/{rid}/archive", headers=CSRF, json=body).status_code == 403
    manager, _ = make_admin(engine, [(P.ROLES_READ, "global"), (P.ROLES_MANAGE, "global")])
    client = as_admin(phase2_browser, manager)
    refused = client.post(f"/admin/roles/{rid}/archive", headers=CSRF, json=body)
    assert refused.json()["detail"] == "exceeds_authority"
    with Session(engine) as session:
        assert session.scalar(select(Role.archived_at).where(Role.id == UUID(rid))) is None


def test_role_archive_and_concurrent_assignment_have_one_winner(
    engine: Engine, phase2_owner: IssuedAdminSession, phase2_browser: TestClient
) -> None:
    owner = as_admin(phase2_browser, phase2_owner)
    for attempt in range(4):
        target, base = make_admin(engine, [(P.AUDIT_READ, "global")])
        rid = owner.post(
            "/admin/roles", headers=CSRF, json={"name": f"race-{attempt}", "permissions": []}
        ).json()["id"]
        url = f"/admin/admins/{target.principal.admin_id}/roles"

        archive = (f"/admin/roles/{rid}/archive", {"expected_version": 1})
        assign_role = (url, {"role_ids": [str(base), rid], "expected_role_ids": [str(base)]})

        def post(call: tuple[str, dict[str, object]]) -> int:
            return owner.post(call[0], headers=CSRF, json=call[1]).status_code

        with ThreadPoolExecutor(2) as pool:
            results = sorted(pool.map(post, [archive, assign_role]))
        with Session(engine) as session:
            archived = session.scalar(select(Role.archived_at).where(Role.id == UUID(rid)))
            holders = session.scalar(
                select(func.count()).select_from(AdminRole).where(AdminRole.role_id == UUID(rid))
            )
        # Exactly one side wins and the database never holds an archived, assigned role.
        assert results in ([200, 409], [204, 409])
        assert (archived is None) == (holders == 1)


def test_archived_role_is_refused_when_creating_an_admin(
    engine: Engine, phase2_owner: IssuedAdminSession, phase2_browser: TestClient
) -> None:
    """G4: an archived role cannot reach anyone through admin creation either."""
    person = customer(engine, 760_000_101, "future_admin_g4")
    owner = as_admin(phase2_browser, phase2_owner)
    rid = owner.post(
        "/admin/roles", headers=CSRF, json={"name": "retired", "permissions": []}
    ).json()["id"]
    assert (
        owner.post(
            f"/admin/roles/{rid}/archive", headers=CSRF, json={"expected_version": 1}
        ).status_code
        == 200
    )
    body = {"telegram_id": 760_000_101, "user_id": str(person), "role_ids": [rid]}
    refused = owner.post("/admin/admins", headers=CSRF, json=body)
    assert refused.status_code == 409 and refused.json()["detail"] == "role_archived"
    with Session(engine) as session:
        assert session.scalar(select(Admin.id).where(Admin.user_id == person)) is None
    assert (
        owner.post(
            f"/admin/roles/{rid}/restore", headers=CSRF, json={"expected_version": 2}
        ).status_code
        == 200
    )
    assert owner.post("/admin/admins", headers=CSRF, json=body).status_code == 201
