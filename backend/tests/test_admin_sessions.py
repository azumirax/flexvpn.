import hashlib
import re
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import Response
from fastapi.testclient import TestClient
from public_surface_contract import REVIEWED_NON_ADMIN_OPERATIONS, non_admin_operations
from sqlalchemy import delete, func, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn.access import PermissionCode, PermissionDenied
from flexvpn.admin_auth import ADMIN_COOKIE, set_admin_session_cookie
from flexvpn.admin_sessions import (
    AuthenticatedAdmin,
    AuthenticationRequired,
    IssuedAdminSession,
    VerifiedAdminPrincipal,
    authenticate_admin_session,
    create_admin_session,
    require_admin_permission,
    revoke_admin_session,
)
from flexvpn.api import create_app
from flexvpn.bootstrap import BootstrapConfig, install
from flexvpn.models import (
    Admin,
    AdminAuditLog,
    AdminRole,
    AdminSession,
    Installation,
    Role,
    RolePermission,
    User,
)

pytestmark = pytest.mark.integration
ORIGIN = "https://admin.example.test"
CSRF = {"Origin": ORIGIN, "X-FlexVPN-CSRF": "1"}


def issue_test_admin(engine: Engine) -> IssuedAdminSession:
    with Session(engine) as session, session.begin():
        user = User()
        session.add(user)
        session.flush()
        admin = Admin(user_id=user.id)
        session.add(admin)
        session.flush()
        role = Role(name="session_reader")
        session.add(role)
        session.flush()
        session.add(AdminRole(admin_id=admin.id, role_id=role.id))
        session.add(RolePermission(role_id=role.id, permission_key=PermissionCode.ADMINS_READ))
        return create_admin_session(
            session, verified_principal=VerifiedAdminPrincipal(admin.id), lifetime_seconds=3600
        )


@pytest.fixture
def issued(engine: Engine) -> IssuedAdminSession:
    return issue_test_admin(engine)


@pytest.fixture
def client(issued: IssuedAdminSession, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("FLEXVPN_ADMIN_SESSION_ORIGINS", '["https://admin.example.test"]')
    with TestClient(create_app(), base_url="https://api.example.test") as browser:
        browser.cookies.set(ADMIN_COOKIE, issued.credential.get_secret_value())
        yield browser


def test_valid_authentication_and_digest_only_storage(
    engine: Engine, issued: IssuedAdminSession, client: TestClient
) -> None:
    secret = issued.credential.get_secret_value()
    with Session(engine) as session:
        principal = authenticate_admin_session(session, secret)
        assert principal == issued.principal
        stored = session.get(AdminSession, principal.session_id)
        assert stored is not None
        assert stored.credential_digest == hashlib.sha256(secret.encode()).hexdigest()
        assert secret not in repr(issued)
        for column in AdminSession.__table__.columns:
            assert secret != str(getattr(stored, column.name))
        assert stored.created_at.utcoffset() == timedelta(0)
        assert stored.expires_at.utcoffset() == timedelta(0)
        event = session.scalar(select(AdminAuditLog))
        assert event is not None and event.action == "session.created"
        assert event.target_type == "admin_session" and event.target_id == principal.session_id
    response = client.get("/admin/session/current")
    assert response.status_code == 200
    assert response.json()["admin_id"] == str(principal.admin_id)
    assert response.headers["cache-control"] == "no-store"
    assert secret not in response.text


@pytest.mark.parametrize("credential", [None, "", "100000001", str(uuid4()), "fvas_" + "x" * 43])
def test_invalid_or_unknown_credentials_are_denied(engine: Engine, credential: str | None) -> None:
    with Session(engine) as session, pytest.raises(AuthenticationRequired):
        authenticate_admin_session(session, credential)


@pytest.mark.parametrize("state", ["expired", "revoked", "inactive_admin", "inactive_user"])
def test_invalidated_sessions_denied_at_service_and_http(
    engine: Engine, issued: IssuedAdminSession, client: TestClient, state: str
) -> None:
    with Session(engine) as session, session.begin():
        if state == "expired":
            session.execute(
                update(AdminSession).values(
                    created_at=datetime.now(UTC) - timedelta(hours=2),
                    expires_at=datetime.now(UTC) - timedelta(hours=1),
                )
            )
        elif state == "revoked":
            session.execute(update(AdminSession).values(revoked_at=datetime.now(UTC)))
        elif state == "inactive_admin":
            session.execute(update(Admin).values(is_active=False))
        else:
            session.execute(update(User).values(is_active=False))
    with Session(engine) as session, pytest.raises(AuthenticationRequired):
        authenticate_admin_session(session, issued.credential.get_secret_value())
    assert client.get("/admin/session/current").status_code == 401


def test_handoff_requires_verified_type_and_existing_active_admin(engine: Engine) -> None:
    with Session(engine) as session:
        with pytest.raises(ValueError, match="transaction"):
            create_admin_session(
                session, verified_principal=VerifiedAdminPrincipal(uuid4()), lifetime_seconds=3600
            )
        with session.begin():
            with pytest.raises(TypeError, match="principal"):
                create_admin_session(
                    session,
                    verified_principal=100000001,  # type: ignore[arg-type]
                    lifetime_seconds=3600,
                )
            with pytest.raises(AuthenticationRequired):
                create_admin_session(
                    session,
                    verified_principal=VerifiedAdminPrincipal(uuid4()),
                    lifetime_seconds=3600,
                )
            user = User()
            session.add(user)
            session.flush()
            # An ordinary customer's user UUID is never an admin principal.
            with pytest.raises(AuthenticationRequired):
                create_admin_session(
                    session,
                    verified_principal=VerifiedAdminPrincipal(user.id),
                    lifetime_seconds=3600,
                )
            admin = Admin(user_id=user.id, is_active=False)
            session.add(admin)
            session.flush()
            with pytest.raises(AuthenticationRequired):
                create_admin_session(
                    session,
                    verified_principal=VerifiedAdminPrincipal(admin.id),
                    lifetime_seconds=3600,
                )
    with pytest.raises(TypeError):
        VerifiedAdminPrincipal(100000001)  # type: ignore[arg-type]


def test_logout_revokes_and_audits_current_session(
    engine: Engine, issued: IssuedAdminSession, client: TestClient
) -> None:
    response = client.post("/admin/session/logout", headers=CSRF)
    assert response.status_code == 204
    assert "Max-Age=0" in response.headers["set-cookie"]
    assert client.get("/admin/session/current").status_code == 401
    client.cookies.set(ADMIN_COOKIE, issued.credential.get_secret_value())
    assert client.get("/admin/session/current").status_code == 401
    with Session(engine) as session:
        actions = list(session.scalars(select(AdminAuditLog.action)))
        assert sorted(actions) == ["session.created", "session.logged_out"]


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Origin": ORIGIN},
        {"X-FlexVPN-CSRF": "1"},
        {"Origin": "https://evil.example.test", "X-FlexVPN-CSRF": "1"},
        {"Origin": "null", "X-FlexVPN-CSRF": "1"},
        {"Origin": ORIGIN, "X-FlexVPN-CSRF": "wrong"},
    ],
)
@pytest.mark.parametrize("method", ["POST", "DELETE"])
def test_csrf_denies_mutations_without_affecting_session(
    issued: IssuedAdminSession, client: TestClient, headers: dict[str, str], method: str
) -> None:
    path = (
        "/admin/session/logout"
        if method == "POST"
        else f"/admin/session/{issued.principal.session_id}"
    )
    assert client.request(method, path, headers=headers).status_code == 403
    assert client.get("/admin/session/current").status_code == 200


def test_unconfigured_origins_fail_closed(
    issued: IssuedAdminSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FLEXVPN_ADMIN_SESSION_ORIGINS", "[]")
    with TestClient(create_app(), base_url="https://api.example.test") as browser:
        browser.cookies.set(ADMIN_COOKIE, issued.credential.get_secret_value())
        assert browser.post("/admin/session/logout", headers=CSRF).status_code == 403


def test_explicit_cors_preflight(client: TestClient) -> None:
    for origin, expected in [(ORIGIN, 200), ("https://evil.example.test", 400)]:
        response = client.options(
            "/admin/session/logout",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "X-FlexVPN-CSRF",
            },
        )
        assert response.status_code == expected
        if expected == 200:
            assert response.headers["access-control-allow-origin"] == ORIGIN
            assert response.headers["access-control-allow-credentials"] == "true"


def test_customer_cookie_headers_and_payloads_cannot_authenticate(
    issued: IssuedAdminSession, client: TestClient
) -> None:
    client.cookies.clear()
    secret = issued.credential.get_secret_value()
    client.cookies.set("flexvpn_customer_session", secret)
    response = client.get(
        "/admin/session/current",
        params={"telegram_id": "100000001", "admin_id": str(issued.principal.admin_id)},
        headers={"Authorization": f"Bearer {secret}", "X-Telegram-Id": "100000001"},
    )
    assert response.status_code == 401
    assert (
        client.post(
            "/admin/session/logout",
            headers=CSRF,
            json={"telegram_id": 100000001, "role": "owner", "permissions": ["*"]},
        ).status_code
        == 401
    )
    client.cookies.set(ADMIN_COOKIE, "fvcs_" + "x" * 43)
    assert client.get("/admin/session/current").status_code == 401
    # There is no login/issuance/linking HTTP route, regardless of ID claims.
    assert client.post("/admin/session", json={"telegram_id": 100000001}).status_code == 404
    paths = client.get("/openapi.json").json()["paths"]
    # New admin namespaces must authenticate; new non-admin operations require explicit review.
    assert non_admin_operations(paths) == REVIEWED_NON_ADMIN_OPERATIONS
    assert {path for path in paths if path.startswith("/admin/session/")} == {
        "/admin/session/current",
        "/admin/session/logout",
        "/admin/session/{session_id}",
    }
    # The Telegram proof exchange is the only unauthenticated admin ingress.
    bootstrap = {"/admin/auth/telegram"}
    assert bootstrap <= set(paths)
    for path, methods in paths.items():
        if path.startswith("/admin/") and path not in bootstrap:
            concrete = re.sub(r"\{[^}]+\}", str(uuid4()), path)
            for method in methods:
                assert (
                    client.request(method.upper(), concrete, headers=CSRF, json={}).status_code
                    == 401
                )


@pytest.mark.parametrize("changed", ["permission", "role"])
def test_granular_checks_and_permission_changes_are_live(
    engine: Engine, issued: IssuedAdminSession, client: TestClient, changed: str
) -> None:
    with Session(engine) as reader:
        principal = authenticate_admin_session(reader, issued.credential.get_secret_value())
        require_admin_permission(reader, principal, PermissionCode.ADMINS_READ)
        with pytest.raises(PermissionDenied):
            require_admin_permission(reader, principal, PermissionCode.ADMINS_MANAGE)
        with Session(engine) as writer, writer.begin():
            writer.execute(delete(RolePermission if changed == "permission" else AdminRole))
        with pytest.raises(PermissionDenied):
            require_admin_permission(reader, principal, PermissionCode.ADMINS_READ)
    assert client.delete(f"/admin/session/{principal.session_id}", headers=CSRF).status_code == 403
    assert client.get("/admin/session/current").status_code == 200


def test_owner_can_revoke_other_admin_and_loses_permission_immediately(
    engine: Engine,
    bootstrap_config: BootstrapConfig,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install(engine, bootstrap_config, tmp_path / "bootstrap.json")
    issued = issue_test_admin(engine)
    monkeypatch.setenv("FLEXVPN_ADMIN_SESSION_ORIGINS", '["https://admin.example.test"]')
    with Session(engine) as session, session.begin():
        owner_id = session.scalar(select(Installation.owner_admin_id))
        assert owner_id is not None
        owner = create_admin_session(
            session, verified_principal=VerifiedAdminPrincipal(owner_id), lifetime_seconds=3600
        )
        for code in PermissionCode:
            require_admin_permission(session, owner.principal, code)
    with TestClient(create_app(), base_url="https://api.example.test") as client:
        client.cookies.set(ADMIN_COOKIE, owner.credential.get_secret_value())
        assert client.delete(f"/admin/session/{uuid4()}", headers=CSRF).status_code == 404
        target = f"/admin/session/{issued.principal.session_id}"
        assert client.delete(target, headers=CSRF).status_code == 204
        assert client.delete(target, headers=CSRF).status_code == 204
        with Session(engine) as session:
            assert (
                session.scalar(
                    select(func.count())
                    .select_from(AdminAuditLog)
                    .where(AdminAuditLog.action == "session.revoked")
                )
                == 1
            )
            with pytest.raises(AuthenticationRequired):
                authenticate_admin_session(session, issued.credential.get_secret_value())
        with Session(engine) as session, session.begin():
            session.execute(delete(RolePermission))
        assert client.delete(target, headers=CSRF).status_code == 403
        assert client.get("/admin/session/current").status_code == 200


def test_creation_and_revocation_roll_back_with_audit(
    engine: Engine, issued: IssuedAdminSession
) -> None:
    with Session(engine) as session, pytest.raises(RuntimeError), session.begin():
        create_admin_session(
            session,
            verified_principal=VerifiedAdminPrincipal(issued.principal.admin_id),
            lifetime_seconds=3600,
        )
        revoke_admin_session(session, issued.principal, issued.principal.session_id, logout=True)
        raise RuntimeError("Synthetic transaction failure")
    with Session(engine) as session:
        authenticate_admin_session(session, issued.credential.get_secret_value())
        assert session.scalar(select(func.count()).select_from(AdminSession)) == 1
        assert session.scalar(select(func.count()).select_from(AdminAuditLog)) == 1


def test_stale_principal_is_rejected_after_revocation(
    engine: Engine, issued: IssuedAdminSession
) -> None:
    with Session(engine) as reader:
        principal = authenticate_admin_session(reader, issued.credential.get_secret_value())
        with Session(engine) as writer, writer.begin():
            revoke_admin_session(writer, principal, principal.session_id, logout=True)
        with pytest.raises(AuthenticationRequired):
            require_admin_permission(reader, principal, PermissionCode.ADMINS_READ)
        forged = AuthenticatedAdmin(uuid4(), principal.session_id, principal.expires_at)
        with pytest.raises(AuthenticationRequired):
            require_admin_permission(reader, forged, PermissionCode.ADMINS_READ)


def test_cookie_security_semantics(issued: IssuedAdminSession) -> None:
    response = Response()
    set_admin_session_cookie(response, issued)
    cookie = response.headers["set-cookie"]
    assert cookie.startswith(ADMIN_COOKIE + "=")
    for flag in ("HttpOnly", "Secure", "SameSite=strict", "Path=/", "expires="):
        assert flag in cookie
    assert "Domain=" not in cookie
    assert response.headers["cache-control"] == "no-store"


def test_concurrent_revocation_records_one_event(
    engine: Engine, issued: IssuedAdminSession
) -> None:
    with Session(engine) as session, session.begin():
        role_id = session.scalar(select(Role.id))
        assert role_id is not None
        session.add(RolePermission(role_id=role_id, permission_key=PermissionCode.ADMINS_MANAGE))
        target = create_admin_session(
            session,
            verified_principal=VerifiedAdminPrincipal(issued.principal.admin_id),
            lifetime_seconds=3600,
        )

    def revoke(_: int) -> None:
        with Session(engine) as session, session.begin():
            principal = authenticate_admin_session(session, issued.credential.get_secret_value())
            revoke_admin_session(session, principal, target.principal.session_id)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(revoke, range(8)))
    with Session(engine) as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(AdminAuditLog)
                .where(AdminAuditLog.action == "session.revoked")
            )
            == 1
        )
        with pytest.raises(AuthenticationRequired):
            authenticate_admin_session(session, target.credential.get_secret_value())
