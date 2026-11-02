# ruff: noqa: F811
"""Phase 5-B3 maintenance switch, bot content/banners, media assets, bank icons, Web emoji."""

import asyncio
import base64
import struct
import zlib
from types import SimpleNamespace
from uuid import uuid4

import pytest
from aiogram.types import CallbackQuery, Chat, Message
from aiogram.types import User as TelegramUser
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_admin_core import as_admin, key, make_admin
from test_auto_renew_alerts import active, enable, trigger  # noqa: F401
from test_orders_wallet import credit, data  # noqa: F401
from test_payments import setup  # noqa: F401

from flexvpn import auto_renew, bot_appearance, bot_content
from flexvpn.access import PermissionCode as P
from flexvpn.identity import VerifiedCustomerPrincipal
from flexvpn.models import AutoRenewAttempt, Bank, MediaAsset, SemanticEmoji
from flexvpn.telegram_bot import middleware
from flexvpn.telegram_bot.domain import BotDomain

pytestmark = pytest.mark.integration


def png(width: int, height: int) -> bytes:
    def chunk(kind: bytes, payload: bytes) -> bytes:
        body = kind + payload
        return struct.pack(">I", len(payload)) + body + struct.pack(">I", zlib.crc32(body))

    raw = b"".join(b"\x00" + b"\x10\x4b\x69" * width for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


@pytest.fixture
def client(engine, setup, phase2_owner, monkeypatch):
    from fastapi.testclient import TestClient

    from flexvpn.admin_auth import ADMIN_COOKIE
    from flexvpn.api import create_app

    monkeypatch.setenv("FLEXVPN_ADMIN_SESSION_ORIGINS", '["https://admin.example.test"]')
    monkeypatch.setenv("FLEXVPN_PRIVATE_STORAGE_ROOT", str(setup.files.storage.root))
    with TestClient(create_app(), base_url="https://api.example.test") as browser:
        browser.cookies.set(ADMIN_COOKIE, phase2_owner.credential.get_secret_value())
        yield browser


def upload(client, purpose, image, label="بنر"):
    return client.post(
        "/admin/assets",
        json={
            "purpose": purpose,
            "label": label,
            "content_base64": base64.b64encode(image).decode(),
        },
        headers=key(),
    )


def test_maintenance_save_stale_permissions_and_auto_renew_pause(
    engine, data, active, client, phase2_owner
):
    state = client.get("/admin/maintenance").json()
    assert state["customer_bot_enabled"] is True and state["revision"] is None
    body = {"customer_bot_enabled": False, "message": "به‌روزرسانی کوتاه", "expected_revision": None}
    saved = client.post("/admin/maintenance", json=body, headers=key())
    assert saved.status_code == 200, saved.text
    assert client.post("/admin/maintenance", json=body, headers=key()).json()["detail"] == "stale"
    state = client.get("/admin/maintenance").json()
    assert state["customer_bot_enabled"] is False and state["message"] == "به‌روزرسانی کوتاه"

    # Charging pauses while the customer's desired auto-renew preference is preserved.
    with Session(engine) as s, s.begin():
        enable(s, data, active)
        trigger(s, active)
        credit(s, data, cash=500001)
        pref = auto_renew.evaluate(s, active)
        assert pref.desired_enabled and pref.operational_state == "ADMIN_PAUSED"
        assert s.scalar(select(AutoRenewAttempt)) is None

    restored = {
        "customer_bot_enabled": True,
        "message": state["message"],
        "expected_revision": state["revision"],
    }
    assert client.post("/admin/maintenance", json=restored, headers=key()).status_code == 200
    with Session(engine) as s, s.begin():
        assert not bot_content.maintenance_active(s)
        auto_renew.evaluate(s, active)
        # Charging resumes: the renewal attempt and its wallet order are created again.
        assert s.scalar(select(AutoRenewAttempt).where(AutoRenewAttempt.order_id.is_not(None)))

    issued, _ = make_admin(engine, [(P.AUTO_RENEW_MANAGE, "global"), (P.CONTENT_MANAGE, "global")])
    as_admin(client, issued)
    assert client.get("/admin/maintenance").status_code == 403
    assert client.post("/admin/maintenance", json=body, headers=key()).status_code == 403


def test_emergency_enable_and_bot_availability(engine, data, phase2_owner, bootstrap_config):
    with Session(engine) as s, s.begin():
        bot_content.save_maintenance(
            s,
            phase2_owner.principal,
            key=str(uuid4()),
            data=bot_content.MaintenanceConfiguration(customer_bot_enabled=False),
            expected_revision=None,
        )
    domain = BotDomain(engine, bootstrap_config)
    assert domain.bot_available(data.actor)[0] is False
    with Session(engine) as s:
        from flexvpn.models import Admin

        owner_user = s.scalar(
            select(Admin.user_id).where(Admin.id == phase2_owner.principal.admin_id)
        )
    assert domain.bot_available(VerifiedCustomerPrincipal(owner_user))[0] is True
    bot_content.emergency_enable_bot(engine)
    assert domain.bot_available(data.actor)[0] is True
    # The server manager's update switch writes the same audited configuration.
    bot_content.emergency_set_bot(engine, enabled=False)
    assert domain.bot_available(data.actor)[0] is False
    with Session(engine) as s:
        assert bot_content.maintenance_active(s)
    bot_content.emergency_set_bot(engine, enabled=True)
    assert domain.bot_available(data.actor)[0] is True


def _event(data: str | None):
    user = TelegramUser(id=111, is_bot=False, first_name="x")
    chat = Chat(id=111, type="private")
    if data is None:
        return Message(message_id=1, date=0, chat=chat, from_user=user, text="/start")
    return CallbackQuery(id="1", from_user=user, chat_instance="c", data=data)


@pytest.mark.parametrize(
    "callback,available,passes",
    [
        ("menu:buy", False, False),
        (None, False, False),
        ("menu:support", False, True),
        ("tk-reply:abc", False, True),
        ("pay-status:abc", False, True),
        ("menu:buy", True, True),
    ],
)
def test_maintenance_middleware_routes_only_continuity(monkeypatch, callback, available, passes):
    shown = []

    async def show(event, message):
        shown.append(message)

    from flexvpn.telegram_bot.routers import common

    monkeypatch.setattr(common, "show_maintenance", show)
    domain = SimpleNamespace(bot_available=lambda actor: (available, "پیام نگهداری"))
    handled = []

    async def handler(event, data):
        handled.append(event)

    data = {"customer": object(), "bot_domain": domain}
    asyncio.run(middleware.MaintenanceMiddleware()(handler, _event(callback), data))
    assert bool(handled) is passes and bool(shown) is (not passes)


def test_content_texts_render_safely_and_reset(engine, data, client, bootstrap_config):
    state = client.get("/admin/content").json()
    assert {t["key"] for t in state["texts"]} >= {"welcome", "store_intro", "terms", "privacy"}
    body = {"text": "<b>سلام</b> {{emoji:gift}}", "expected_revision": None}
    assert (
        client.post("/admin/content/texts/store_intro", json=body, headers=key()).status_code == 200
    )
    stale = client.post("/admin/content/texts/store_intro", json=body, headers=key())
    assert stale.json()["detail"] == "stale"
    revision = client.get("/admin/content").json()["revision"]
    bad = {"text": "{{order.amount}}", "expected_revision": revision}
    assert (
        client.post("/admin/content/texts/welcome", json=bad, headers=key()).json()["detail"]
        == "invalid_placeholder"
    )
    preview = client.post(
        "/admin/content/preview",
        json={"slot": "store_intro", "text": "{{emoji:gift}} x"},
        headers=key(),
    ).json()
    assert preview == {"valid": True, "text": "🎁 x", "length": 16, "max_length": 1000}

    domain = BotDomain(engine, bootstrap_config)
    rendered = domain.texts(("store_intro", "terms"))
    assert rendered["store_intro"] == "&lt;b&gt;سلام&lt;/b&gt; 🎁"  # admin HTML never renders
    assert rendered["terms"] == ""  # unpublished policy keeps its bot button hidden
    reset = {"text": None, "expected_revision": revision}
    assert (
        client.post("/admin/content/texts/store_intro", json=reset, headers=key()).status_code
        == 200
    )
    assert domain.texts(("store_intro",))["store_intro"] == "نوع خرید را انتخاب کنید."


def test_banner_assets_bank_icons_and_permissions(engine, setup, client, bootstrap_config):
    assert upload(client, "banner", b"<svg onload=alert(1)>").json()["detail"] == (
        "asset_type_unsupported"
    )
    assert upload(client, "banner", png(10, 10)).json()["detail"] == "asset_dimensions_invalid"
    banner = upload(client, "banner", png(960, 320)).json()["id"]
    listed = client.get("/admin/assets", params={"purpose": "banner"}).json()
    assert listed[0]["width"] == 960 and listed[0]["content_type"] == "image/png"
    content = client.get(f"/admin/assets/{banner}/content")
    assert content.headers["cache-control"] == "no-store" and content.content[:4] == b"\x89PNG"

    revision = client.get("/admin/content").json()["revision"]
    slot = {"asset_id": banner, "expected_revision": revision}
    assert client.post("/admin/content/banners/store", json=slot, headers=key()).status_code == 200
    domain = BotDomain(engine, bootstrap_config, setup.files)
    stored = domain.banner("store")
    assert stored is not None and stored.load()[:4] == b"\x89PNG"
    assert domain.banner("guides") is None
    assert client.post(f"/admin/assets/{banner}/archive", headers=key()).json()["detail"] == (
        "asset_in_use"
    )

    icon = upload(client, "bank_icon", png(64, 64), label="بانک نمونه").json()["id"]
    bank_id = setup.bank
    assert (
        client.post(
            f"/admin/payments/banks/{bank_id}/icon", json={"asset_id": banner}, headers=key()
        ).json()["detail"]
        == "asset_unavailable"
    )
    assert (
        client.post(
            f"/admin/payments/banks/{bank_id}/icon", json={"asset_id": icon}, headers=key()
        ).status_code
        == 204
    )
    with Session(engine) as s:
        asset = s.get(MediaAsset, icon)
        assert s.get(Bank, bank_id).icon_asset_id == asset.file_id
    assert client.get("/admin/payments/bank-icons").json()[str(bank_id)] == icon

    issued, _ = make_admin(engine, [(P.CONTENT_MANAGE, "global")])
    as_admin(client, issued)
    assert client.get(f"/admin/assets/{icon}/content").status_code == 403
    assert upload(client, "bank_icon", png(64, 64)).status_code == 403
    assert client.get(f"/admin/assets/{banner}/content").status_code == 200


def test_asset_restore_and_rename_are_audited_and_permission_bound(engine, setup, client):
    """G9 (spec §6.3): an archived asset comes back with its file; labels are editable."""
    from flexvpn.models import AdminAuditLog

    banner = upload(client, "banner", png(960, 320), label="بنر قدیمی").json()["id"]
    icon = upload(client, "bank_icon", png(64, 64), label="آیکون").json()["id"]
    assert client.post(f"/admin/assets/{banner}/archive", headers=key()).status_code == 204
    listed = client.get("/admin/assets", params={"purpose": "banner"}).json()
    assert banner not in {a["id"] for a in listed}

    assert client.post(f"/admin/assets/{banner}/restore", headers={}).status_code == 403
    assert client.post(f"/admin/assets/{banner}/restore", headers=key()).status_code == 204
    assert client.post(f"/admin/assets/{banner}/restore", headers=key()).status_code == 204
    listed = client.get("/admin/assets", params={"purpose": "banner"}).json()
    assert banner in {a["id"] for a in listed}
    assert client.get(f"/admin/assets/{banner}/content").content[:4] == b"\x89PNG"

    url = f"/admin/assets/{banner}/label"
    stale = client.post(url, json={"label": "بنر تابستان", "expected_label": "x"}, headers=key())
    assert stale.status_code == 409 and stale.json()["detail"] == "stale"
    blank = client.post(url, json={"label": "   ", "expected_label": "بنر قدیمی"}, headers=key())
    assert blank.json()["detail"] == "asset_label_invalid"
    body = {"label": "  بنر تابستان ", "expected_label": "بنر قدیمی"}
    assert client.post(url, json=body, headers=key()).status_code == 204
    with Session(engine) as s:
        assert s.get(MediaAsset, banner).label == "بنر تابستان"
        actions = list(
            s.scalars(
                select(AdminAuditLog.action)
                .where(AdminAuditLog.target_id == banner)
                .order_by(AdminAuditLog.created_at)
            )
        )
    assert actions == ["asset.uploaded", "asset.archived", "asset.restored", "asset.updated"]

    # Each purpose keeps its own permission: content managers cannot touch bank icons.
    issued, _ = make_admin(engine, [(P.CONTENT_MANAGE, "global")])
    as_admin(client, issued)
    assert client.post(f"/admin/assets/{icon}/restore", headers=key()).status_code == 403
    rename = {"label": "x", "expected_label": "آیکون"}
    assert client.post(f"/admin/assets/{icon}/label", json=rename, headers=key()).status_code == 403
    assert client.post(f"/admin/assets/{uuid4()}/restore", headers=key()).status_code == 404


def test_web_emoji_management_uses_registry(engine, client, phase2_owner):
    with Session(engine) as s, s.begin():
        s.add(
            SemanticEmoji(
                semantic_key="gift", unicode_fallback="🎁", custom_emoji_id="5368324170671202286"
            )
        )
    registry = client.get("/admin/bot-appearance/emoji").json()
    gift = next(item for item in registry["items"] if item["key"] == "gift")
    assert gift["has_custom"] is True and registry["premium_enabled"] is False
    assert (
        client.post(
            "/admin/bot-appearance/master", json={"enabled": True}, headers=key()
        ).status_code
        == 204
    )
    flags = {"enabled": True, "message_available": True, "button_available": False}
    assert (
        client.post("/admin/bot-appearance/emoji/gift", json=flags, headers=key()).status_code
        == 204
    )
    with Session(engine) as s:
        value = bot_appearance.effective(s, "gift")
        assert value.message_custom_emoji_id == "5368324170671202286"
        assert value.button_custom_emoji_id is None
    removal = {**flags, "remove_custom": True}
    assert (
        client.post("/admin/bot-appearance/emoji/gift", json=removal, headers=key()).status_code
        == 204
    )
    with Session(engine) as s:
        assert bot_appearance.effective(s, "gift").message_custom_emoji_id is None
    # A custom ID cannot be typed in from the Web (it is captured from Telegram entities).
    forged = {**flags, "custom_emoji_id": "1"}
    assert (
        client.post("/admin/bot-appearance/emoji/gift", json=forged, headers=key()).status_code
        == 422
    )
    issued, _ = make_admin(engine, [(P.CONTENT_MANAGE, "global")])
    as_admin(client, issued)
    assert client.get("/admin/bot-appearance/emoji").status_code == 403
