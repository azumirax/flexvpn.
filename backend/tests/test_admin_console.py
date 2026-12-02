import hashlib
import hmac
import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import delete, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn.access import PermissionCode, effective_access
from flexvpn.admin_auth import ADMIN_COOKIE
from flexvpn.api import create_app
from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.bootstrap import BootstrapConfig, install
from flexvpn.identity import link_telegram_identity
from flexvpn.models import (
    Admin,
    AdminAuditLog,
    AdminRole,
    AdminSession,
    Installation,
    Role,
    RolePermission,
    TelegramIdentity,
)

pytestmark = pytest.mark.integration
ORIGIN = "https://admin.example.test"
CSRF = {"Origin": ORIGIN, "X-FlexVPN-CSRF": "1"}
OWNER_ID = 100000001
STAFF_ID = 100000002
CUSTOMER_ID = 100000003


def signed(
    token: SecretStr, telegram_id: int, *, age: int = 0, tamper: bool = False, bot: bool = False
) -> str:
    # Shaped like real client initData: WebAppUser has no `is_bot`, Telegram escapes "/" in
    # JSON, and the Ed25519 `signature` field is covered by the bot-token hash.
    user: dict[str, object] = {
        "id": telegram_id,
        "first_name": "x",
        "username": "spoof",
        "language_code": "fa",
        "allows_write_to_pm": True,
        "photo_url": "https://t.me/i/userpic/320/synthetic.svg",
    }
    if bot:
        user["is_bot"] = True
    values = {
        "auth_date": str(int((datetime.now(UTC) - timedelta(seconds=age)).timestamp())),
        "query_id": f"q-{uuid4()}",
        "signature": "c3ludGhldGljLXNpZ25hdHVyZQ",
        "user": json.dumps(user, separators=(",", ":")).replace("/", "\\/"),
    }
    check = "\n".join(f"{key}={values[key]}" for key in sorted(values))
    secret = hmac.new(b"WebAppData", token.get_secret_value().encode(), hashlib.sha256).digest()
    values["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if tamper:
        values["user"] = values["user"].replace(str(telegram_id), "100000001")
    return urlencode(values)


@pytest.fixture
def world(
    engine: Engine,
    bootstrap_config: BootstrapConfig,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[TestClient]:
    config_path = tmp_path / "config.json"
    install(engine, bootstrap_config, config_path)
    with Session(engine) as session, session.begin():
        staff = link_telegram_identity(session, telegram_id=STAFF_ID, username="staff_user")
        link_telegram_identity(session, telegram_id=CUSTOMER_ID, username="customer_user")
        admin = Admin(user_id=staff.user_id)
        role = Role(name="auditor")
        session.add_all([admin, role])
        session.flush()
        session.add(AdminRole(admin_id=admin.id, role_id=role.id))
        session.add(RolePermission(role_id=role.id, permission_key=PermissionCode.AUDIT_READ))
    monkeypatch.setenv("FLEXVPN_ADMIN_SESSION_ORIGINS", f'["{ORIGIN}"]')
    monkeypatch.setenv("FLEXVPN_CONFIG_FILE", str(config_path))
    with TestClient(create_app(), base_url="https://api.example.test") as browser:
        yield browser


def login(browser: TestClient, token: SecretStr, telegram_id: int, **kwargs: object):
    return browser.post(
        "/admin/auth/telegram",
        headers=CSRF,
        json={"init_data": signed(token, telegram_id, **kwargs)},  # type: ignore[arg-type]
    )


@pytest.mark.parametrize("telegram_id", [OWNER_ID, STAFF_ID])
def test_verified_admin_and_owner_receive_cookie_only_session(
    world: TestClient, engine: Engine, bootstrap_config: BootstrapConfig, telegram_id: int
) -> None:
    response = login(world, bootstrap_config.bot_token, telegram_id)
    assert response.status_code == 204 and response.content == b""
    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"{ADMIN_COOKIE}=fvas_")
    for attribute in ("Secure", "HttpOnly", "SameSite=strict", "Path=/"):
        assert attribute in cookie
    assert "Domain" not in cookie and response.headers["cache-control"] == "no-store"
    credential = world.cookies.get(ADMIN_COOKIE)
    assert credential is not None and credential not in response.text
    with Session(engine) as session:
        assert (
            session.scalar(select(AdminSession.credential_digest))
            == hashlib.sha256(credential.encode()).hexdigest()
        )
        assert AuditAction.SESSION_CREATED in {
            AuditAction(action) for action in session.scalars(select(AdminAuditLog.action))
        }
    profile = world.get("/admin/me").json()
    assert profile["is_owner"] is (telegram_id == OWNER_ID)
    assert (PermissionCode.AUDIT_READ.value in profile["permissions"]) is True
    assert credential not in json.dumps(profile)
    assert set(profile) == {
        "username",
        "is_owner",
        "permissions",
        "scopes",
        "session_expires_at",
        "brand",
    }
    assert (len(profile["permissions"]) > 1) is (telegram_id == OWNER_ID)


@pytest.mark.parametrize(
    "case", ["missing", "malformed", "forged", "stale", "tampered", "customer", "unlinked", "bot"]
)
def test_invalid_proof_or_non_admin_gets_one_generic_denial(
    world: TestClient, bootstrap_config: BootstrapConfig, case: str
) -> None:
    token = bootstrap_config.bot_token
    other = SecretStr("123456:" + "another_synthetic_token_" * 2)
    bodies = {
        "missing": {},
        "malformed": {"init_data": "not-init-data"},
        "forged": {"init_data": signed(other, OWNER_ID)},
        "stale": {"init_data": signed(token, OWNER_ID, age=3600)},
        "tampered": {"init_data": signed(token, CUSTOMER_ID, tamper=True)},
        "customer": {"init_data": signed(token, CUSTOMER_ID)},
        "unlinked": {"init_data": signed(token, 999999999)},
        "bot": {"init_data": signed(token, OWNER_ID, bot=True)},
    }
    response = world.post("/admin/auth/telegram", headers=CSRF, json=bodies[case])
    assert response.status_code in {401, 422}
    if response.status_code == 401:
        assert response.json() == {"detail": "Admin authentication required"}
    assert "set-cookie" not in response.headers
    assert world.get("/admin/me").status_code == 401


def test_bare_ids_username_and_extra_fields_cannot_authenticate(world: TestClient) -> None:
    for body in (
        {"telegram_id": OWNER_ID},
        {"init_data": "x", "admin_id": str(uuid4())},
        {"init_data": "x", "role": "owner"},
    ):
        assert world.post("/admin/auth/telegram", headers=CSRF, json=body).status_code in {
            401,
            422,
        }
    assert (
        world.get(
            "/admin/me", params={"telegram_id": OWNER_ID}, headers={"X-Telegram-Id": str(OWNER_ID)}
        ).status_code
        == 401
    )


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Origin": ORIGIN},
        {"X-FlexVPN-CSRF": "1"},
        {"Origin": "https://evil.example.test", "X-FlexVPN-CSRF": "1"},
    ],
)
def test_login_requires_exact_origin_and_csrf_header(
    world: TestClient, bootstrap_config: BootstrapConfig, headers: dict[str, str]
) -> None:
    response = world.post(
        "/admin/auth/telegram",
        headers=headers,
        json={"init_data": signed(bootstrap_config.bot_token, OWNER_ID)},
    )
    assert response.status_code == 403 and "set-cookie" not in response.headers


def test_inactive_admin_cannot_log_in(
    world: TestClient, engine: Engine, bootstrap_config: BootstrapConfig
) -> None:
    with Session(engine) as session, session.begin():
        session.execute(
            update(Admin).where(Admin.id != Installation.owner_admin_id).values(is_active=False)
        )
    assert login(world, bootstrap_config.bot_token, STAFF_ID).status_code == 401
    assert login(world, bootstrap_config.bot_token, OWNER_ID).status_code == 204


def test_payment_and_customer_credentials_do_not_authenticate_admin(
    world: TestClient,
) -> None:
    for name, value in (
        ("__Host-flexvpn_payment_session", "fvps_" + "a" * 43),
        (ADMIN_COOKIE, "fvps_" + "a" * 43),
        ("flexvpn_customer_session", "fvas_" + "a" * 43),
    ):
        world.cookies.set(name, value)
    assert world.get("/admin/me").status_code == 401
    assert (
        world.get(
            "/admin/audit", headers={"Authorization": "Bearer " + "fvps_" + "a" * 43}
        ).status_code
        == 401
    )


def test_logout_and_live_authorization_changes(
    world: TestClient, engine: Engine, bootstrap_config: BootstrapConfig
) -> None:
    assert login(world, bootstrap_config.bot_token, STAFF_ID).status_code == 204
    assert world.get("/admin/audit").status_code == 200
    with Session(engine) as session, session.begin():
        session.execute(delete(RolePermission).where(RolePermission.permission_key == "audit.read"))
    assert world.get("/admin/audit").status_code == 403
    assert world.get("/admin/me").json()["permissions"] == []
    with Session(engine) as session, session.begin():
        session.execute(
            update(Admin).where(Admin.id != Installation.owner_admin_id).values(is_active=False)
        )
    assert world.get("/admin/me").status_code == 401
    world.cookies.clear()
    assert login(world, bootstrap_config.bot_token, OWNER_ID).status_code == 204
    assert world.post("/admin/session/logout", headers=CSRF).status_code == 204
    assert world.get("/admin/me").status_code == 401


def test_audit_viewer_authorization_pagination_and_privacy(
    world: TestClient, engine: Engine, bootstrap_config: BootstrapConfig
) -> None:
    assert world.get("/admin/audit").status_code == 401
    with Session(engine) as session, session.begin():
        owner = session.scalar(select(Installation.owner_admin_id))
        assert owner is not None
        for _ in range(30):
            record_admin_action(
                session,
                actor_admin_id=owner,
                action=AuditAction.CATEGORY_CREATED,
                target_type=AuditTarget.CATEGORY,
                target_id=uuid4(),
            )
    # An admin without audit.read is denied; the role carries only another permission.
    with Session(engine) as session, session.begin():
        session.execute(
            update(RolePermission)
            .where(RolePermission.permission_key == "audit.read")
            .values(permission_key=PermissionCode.USERS_READ)
        )
    assert login(world, bootstrap_config.bot_token, STAFF_ID).status_code == 204
    assert world.get("/admin/audit").status_code == 403
    world.cookies.clear()
    assert login(world, bootstrap_config.bot_token, OWNER_ID).status_code == 204
    first = world.get("/admin/audit", params={"page_size": 10}).json()
    second = world.get("/admin/audit", params={"page_size": 10, "page": 2}).json()
    assert len(first["items"]) == 10 and first["has_more"] and second["page"] == 2
    assert not {item["id"] for item in first["items"]} & {item["id"] for item in second["items"]}
    times = [item["created_at"] for item in first["items"]]
    assert times == sorted(times, reverse=True)
    filtered = world.get("/admin/audit", params={"action": "category.created", "page_size": 50})
    assert len(filtered.json()["items"]) == 30 and not filtered.json()["has_more"]
    assert (
        len(
            world.get(
                "/admin/audit", params={"action": "category.created", "page": 4, "page_size": 10}
            ).json()["items"]
        )
        == 0
    )
    item = filtered.json()["items"][0]
    assert item["actor_kind"] == "admin" and re.fullmatch(r"[0-9a-f]{8}", item["target_ref"])
    assert set(item) == {
        "id",
        "created_at",
        "action",
        "actor_kind",
        "actor_username",
        "target_type",
        "target_ref",
    }
    today = datetime.now(UTC).date().isoformat()
    assert (
        world.get("/admin/audit", params={"date_from": today, "date_to": today}).status_code == 200
    )
    assert world.get("/admin/audit", params={"date_from": "2999-01-01"}).json()["items"] == []
    for bad in ({"action": "nope"}, {"page_size": 500}, {"page": 0}):
        assert world.get("/admin/audit", params=bad).status_code == 422
    assert world.request("DELETE", "/admin/audit", headers=CSRF).status_code == 405
    assert bootstrap_config.bot_token.get_secret_value() not in filtered.text


def test_effective_access_matches_has_permission(
    world: TestClient, engine: Engine, bootstrap_config: BootstrapConfig
) -> None:
    from flexvpn.access import has_permission

    with Session(engine) as session:
        for telegram_id in (OWNER_ID, STAFF_ID):
            admin_id = session.scalar(
                select(Admin.id)
                .join(TelegramIdentity, TelegramIdentity.user_id == Admin.user_id)
                .where(TelegramIdentity.telegram_id == telegram_id)
            )
            assert admin_id is not None
            access = effective_access(session, admin_id)
            assert access.permissions == {
                code for code in PermissionCode if has_permission(session, admin_id, code)
            }


def test_frontend_route_registry_uses_known_permission_codes() -> None:
    registry = Path(__file__).parents[2] / "apps/admin/lib/routes.ts"
    if not registry.exists():
        pytest.skip("web sources unavailable")
    codes = set(re.findall(r'"([a-z_]+(?:\.[a-z_]+)+)"', registry.read_text()))
    assert codes and codes <= {code.value for code in PermissionCode}


def test_bot_entry_is_visible_only_to_current_admins(
    world: TestClient, engine: Engine, bootstrap_config: BootstrapConfig
) -> None:
    from flexvpn.identity import VerifiedCustomerPrincipal
    from flexvpn.telegram_bot.domain import BotDomain
    from flexvpn.telegram_bot.routers.common import more_menu_rows

    domain = BotDomain(engine, bootstrap_config)
    with Session(engine) as session:
        users = {
            telegram_id: session.scalar(
                select(TelegramIdentity.user_id).where(TelegramIdentity.telegram_id == telegram_id)
            )
            for telegram_id in (OWNER_ID, STAFF_ID, CUSTOMER_ID)
        }

    def entry(telegram_id: int) -> list[str]:
        user_id = users[telegram_id]
        assert user_id is not None
        view = domain.dashboard(VerifiedCustomerPrincipal(user_id))
        rows = more_menu_rows(view, _emoji())  # Stage 5.5: under «امکانات بیشتر»
        return [str(item.web_app.url) for row in rows for item in row if item.web_app is not None]

    assert entry(OWNER_ID) == [f"{bootstrap_config.admin_url}/"]
    assert entry(STAFF_ID) == [f"{bootstrap_config.admin_url}/"]
    assert entry(CUSTOMER_ID) == []
    with Session(engine) as session, session.begin():
        session.execute(delete(AdminRole))
    assert entry(STAFF_ID) == []


def _emoji():
    from flexvpn.bot_appearance import EffectiveEmoji
    from flexvpn.telegram_bot.routers.common import MAIN_MENU_EMOJI_KEYS

    return {key: EffectiveEmoji(key, "•", None, None, None, True) for key in MAIN_MENU_EMOJI_KEYS}


def test_frontend_audit_actions_match_registered_actions() -> None:
    source = Path(__file__).parents[2] / "apps/admin/lib/audit.ts"
    if not source.exists():
        pytest.skip("web sources unavailable")
    block = source.read_text().split("AUDIT_ACTIONS")[1].split("];")[0]
    assert set(re.findall(r'"([a-z_.]+)"', block)) == {action.value for action in AuditAction}


def test_audit_date_filters_use_tehran_days():
    """Pre-sale review: «1 December» covers 00:00-24:00 Tehran time, not UTC."""
    from datetime import date

    from flexvpn.admin_console_api import day_start

    assert day_start(date(2026, 12, 1)) == datetime(2026, 11, 30, 20, 30, tzinfo=UTC)
