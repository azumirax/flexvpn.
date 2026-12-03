"""P5-U14: per-installation brand everywhere, and the owner-confirmed Telegram profile sync."""

from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from PIL import Image
from pydantic import ValidationError
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from test_admin_core import CSRF, as_admin, key, make_admin

from flexvpn import bot_content, branding
from flexvpn.access import PermissionCode as P
from flexvpn.access import PermissionDenied
from flexvpn.customer_controls import StaleConfiguration
from flexvpn.models import AdminAuditLog, BotProfileSync
from flexvpn.notification_templates import TEMPLATES, NotificationConfiguration
from flexvpn.telegram_bot.dashboard import (
    FALLBACK_TITLE,
    DashboardStats,
    customer_title,
    render_png,
)

STATS = DashboardStats(12_500_000, 3, 12)


def pixels(png: bytes) -> bytes:
    """Decoded pixels of the renderer's PNG."""
    with Image.open(BytesIO(png)) as image:
        return image.tobytes()


def test_brand_names_persian_english_and_wordmarks():
    assert branding.BrandInput(name="  Azumi   VPN ").name == "Azumi VPN"
    assert branding.BrandInput(name="آزومی‌وی‌پی‌ان").name == "آزومی‌وی‌پی‌ان"
    assert branding.suggested_wordmark("Azumi VPN") == "AZUMI VPN"
    assert branding.suggested_wordmark("آزومی") is None  # no Latin forced on a Persian brand
    for bad in ("", "   ", "<b>x</b>", "{brand}", "a‮b", "x\x00", "A" * 33, "..."):
        with pytest.raises(ValidationError):
            branding.BrandInput(name=bad)
    assert branding.BrandInput(name="X", latin_wordmark="azumi").latin_wordmark == "AZUMI"
    for bad in ("آزومی", "A" * 17, "-AB", "A_B"):
        with pytest.raises(ValidationError):
            branding.BrandInput(name="X", latin_wordmark=bad)
    with pytest.raises(ValidationError):
        branding.BrandInput(name="X", short_description="x" * 121)


def test_home_image_title_is_the_customer_brand_never_an_internal_name():
    fallback = pixels(render_png(STATS))
    assert customer_title("") == FALLBACK_TITLE == "داشبورد"
    # Internal names are never drawn (Issue #89 rule), in any spelling or as part of a longer
    # name (Issue #93): "FlexVPN Pro" or «تست فلکس» are not brands either.
    internal_names = ("FlexVPN", "flex vpn", "FLEX-VPN", "Flex OS", "فلکس", "   ", "FlexVPN Pro")
    for internal in (*internal_names, "تست فلکس", "ＦｌｅｘＶＰＮ", "Flеx"):
        assert customer_title(internal) == FALLBACK_TITLE
        assert pixels(render_png(STATS, internal)) == fallback
    persian, latin = pixels(render_png(STATS, "پرواز")), pixels(render_png(STATS, "Azumi VPN"))
    assert len({fallback, persian, latin}) == 3
    assert customer_title("  آزومی   وی‌پی‌ان ") == "آزومی وی‌پی‌ان"
    assert customer_title("برند ۱۲۳") == "برند 123"  # Latin digits in the image
    # A name the bundled face cannot draw is never drawn partially.
    assert customer_title("漢字 VPN") == FALLBACK_TITLE
    assert pixels(render_png(STATS, "漢字 VPN")) == fallback


def test_content_and_notification_templates_accept_the_brand_placeholder():
    assert bot_content.TEXTS["dashboard_title"].default == "داشبورد {{brand}}"
    assert (
        bot_content.validate_text("welcome", "به {{brand}} خوش آمدید") == "به {{brand}} خوش آمدید"
    )
    with pytest.raises(ValueError):
        bot_content.validate_text("welcome", "{{brandx}}")
    assert bot_content.render("داشبورد {{brand}}", {}, "A&B <VPN>") == "داشبورد A&amp;B &lt;VPN&gt;"
    assert all("brand" in template.variables for template in TEMPLATES.values())
    NotificationConfiguration(templates={"service_ready": {"text": "{brand}: {service} آماده است"}})


@pytest.mark.integration
def test_default_then_saved_brand_with_cas_idempotency_rbac_and_audit(engine, phase2_owner):
    with Session(engine) as s:
        brand = branding.current_brand(s)
    # Issue #93: no saved brand shows the neutral label, never the internal project name.
    assert (brand.name, brand.wordmark, brand.version) == ("فروشگاه", "", None)
    assert not brand.configured and branding.public_name(brand) == ""
    data = branding.BrandInput(name="Azumi VPN")
    with Session(engine) as s, s.begin():
        first = branding.save_brand(
            s, phase2_owner.principal, key="brand-1", data=data, expected_revision=None
        )
        # The same request replayed (double submit) returns the same version.
        assert (
            branding.save_brand(
                s, phase2_owner.principal, key="brand-1", data=data, expected_revision=None
            )
            == first
        )
    with Session(engine) as s:
        brand = branding.current_brand(s)
        audit = s.scalar(select(AdminAuditLog).where(AdminAuditLog.action == "brand.changed"))
    assert (brand.name, brand.wordmark, brand.version) == ("Azumi VPN", "AZUMI VPN", first)
    assert audit is not None and audit.target_id == first
    # A second Admin editing an outdated form is refused (no lost update).
    with Session(engine) as s, s.begin(), pytest.raises(StaleConfiguration):
        branding.save_brand(
            s,
            phase2_owner.principal,
            key="brand-2",
            data=branding.BrandInput(name="Other"),
            expected_revision=None,
        )
    reader, _ = make_admin(engine, [(P.CONTENT_MANAGE, "global")])
    with Session(engine) as s, s.begin(), pytest.raises(PermissionDenied):
        branding.save_brand(s, reader.principal, key="brand-3", data=data, expected_revision=first)


@pytest.mark.integration
def test_bot_texts_dashboard_wordmark_and_notifications_follow_the_brand(
    engine, phase2_owner, bootstrap_config
):
    from flexvpn.notifications import Context, render
    from flexvpn.telegram_bot.domain import BotDomain

    with Session(engine) as s, s.begin():
        branding.save_brand(
            s,
            phase2_owner.principal,
            key="persian",
            data=branding.BrandInput(name="آزومی"),
            expected_revision=None,
        )
    texts = BotDomain(engine, bootstrap_config).texts(("dashboard_title",))
    assert texts["dashboard_title"] == "داشبورد آزومی"
    with Session(engine) as s:
        assert branding.current_brand(s).wordmark == ""  # Persian brand: no image wordmark
        overrides = {"service_ready": {"text": "{brand}: سرویس {service} آماده است"}}
        s.execute(text("SELECT 1"))
    with Session(engine) as s, s.begin():
        from flexvpn.customer_controls import save_configuration

        save_configuration(
            s,
            phase2_owner.principal,
            key="templates",
            data=NotificationConfiguration(templates=overrides),
        )
    with Session(engine) as s:
        message = render(s, "service_ready", Context({"service": "تست آلمان"}))
    assert message is not None and message.text == "آزومی: سرویس تست آلمان آماده است"


@pytest.mark.integration
def test_literal_custom_texts_are_reported_and_only_replaced_on_confirmation(engine, phase2_owner):
    from flexvpn.brand_guard import InternalNameError
    from flexvpn.models import CustomerConfiguration, Installation

    legacy = "به FlexVPN خوش آمدید؛ پشتیبانی فلکس همیشه کنار شماست."
    # Issue #93: a new text that names the project is refused …
    with Session(engine) as s, s.begin(), pytest.raises(InternalNameError):
        bot_content.save_text(
            s,
            phase2_owner.principal,
            key="custom",
            slot="welcome",
            text=legacy,
            expected_revision=None,
        )
    # … an older release may still have stored one.
    with Session(engine) as s, s.begin():
        s.add(
            CustomerConfiguration(
                kind="content",
                settings={"texts": {"welcome": legacy}, "banners": {}},
                actor_admin_id=s.scalar(select(Installation.owner_admin_id)),
            )
        )
    with Session(engine) as s:
        found = branding.literal_brand_texts(s)
        _, content = bot_content.current_content(s)
    assert [(item["kind"], item["key"]) for item in found] == [("content", "welcome")]
    # Reporting changes nothing: the owner's text stays verbatim until they confirm.
    assert content.texts["welcome"].startswith("به FlexVPN")
    assert (
        branding.replace_literal(content.texts["welcome"], "content")
        == "به {{brand}} خوش آمدید؛ پشتیبانی {{brand}} همیشه کنار شماست."
    )


class FakeProfile:
    """Bot API stand-in: records calls, can reject chosen setters."""

    def __init__(self, *, reject=(), flood=False, identity=None):
        self.calls: list[tuple[str, dict]] = []
        self.remote = {"name": "Old Shop", "description": "", "short_description": ""}
        self.reject, self.flood, self.identity = set(reject), flood, identity
        self.closed = False

    def call(self, method, payload):
        self.calls.append((method, payload))
        if method == "getMe":
            return self.identity or {"id": 123456, "is_bot": True, "username": "shop_bot"}
        if method.startswith("get"):
            field = {"getMyName": "name", "getMyDescription": "description"}.get(
                method, "short_description"
            )
            return {field: self.remote[field]}
        field = next(iter(payload))
        if self.flood:
            raise branding.TelegramProfileError("telegram.flood")
        if field in self.reject:
            raise branding.TelegramProfileError("telegram.rejected")
        self.remote[field] = payload[field]
        return True

    bot_id = 123456

    def verify_identity(self):
        me = self.call("getMe", {})
        if me.get("id") != self.bot_id:
            raise branding.TelegramProfileError("telegram.identity_mismatch")
        return self.bot_id

    def close(self):
        self.closed = True


def _saved(engine, owner, **values):
    with Session(engine) as s, s.begin():
        return branding.save_brand(
            s,
            owner.principal,
            key=str(uuid4()),
            data=branding.BrandInput(name="Azumi VPN", **values),
            expected_revision=branding.current_brand(s).version,
        )


@pytest.mark.integration
def test_profile_sync_sets_reads_back_and_records_partial_failure(engine, phase2_owner):
    revision = _saved(engine, phase2_owner, short_description="فروش اشتراک امن")
    api = FakeProfile(reject={"short_description"})
    with Session(engine) as s, s.begin():
        record = branding.sync_profile(
            s,
            phase2_owner.principal,
            api,
            bot_id=123456,
            fields=("name", "short_description"),
            expected_revision=revision,
            owner=True,
        )
        assert record.status == "partial"
        assert record.result["name"] == {"applied": True, "remote": "Azumi VPN", "verified": True}
        assert record.result["short_description"]["verified"] is False
        assert record.result["short_description"]["error"] == "telegram.rejected"
    methods = [method for method, _ in api.calls]
    assert methods[:2] == ["setMyName", "setMyShortDescription"]
    assert {"getMyName", "getMyDescription", "getMyShortDescription"} <= set(methods)
    # Only documented profile methods: never the @username, photo or anything else.
    assert set(methods) <= {
        "setMyName",
        "setMyShortDescription",
        "getMyName",
        "getMyDescription",
        "getMyShortDescription",
    }
    with Session(engine) as s:
        assert branding.current_brand(s).name == "Azumi VPN"  # local brand kept
        assert s.scalar(
            select(AdminAuditLog.action).where(AdminAuditLog.target_type == "bot_profile")
        )


@pytest.mark.integration
def test_profile_sync_is_owner_only_needs_saved_current_brand_and_survives_flood(
    engine, phase2_owner
):
    api = FakeProfile()
    with Session(engine) as s, s.begin(), pytest.raises(StaleConfiguration):
        branding.sync_profile(
            s,
            phase2_owner.principal,
            api,
            bot_id=1,
            fields=("name",),
            expected_revision=None,
            owner=True,
        )
    revision = _saved(engine, phase2_owner)
    branding_admin, _ = make_admin(engine, [(P.BRANDING_MANAGE, "global")])
    with Session(engine) as s, s.begin(), pytest.raises(PermissionDenied):
        branding.sync_profile(
            s,
            branding_admin.principal,
            api,
            bot_id=1,
            fields=("name",),
            expected_revision=revision,
            owner=False,
        )
    assert api.calls == []  # nothing reached Telegram before an authorized confirmation
    flood = FakeProfile(flood=True)
    with Session(engine) as s, s.begin():
        record = branding.sync_profile(
            s,
            phase2_owner.principal,
            flood,
            bot_id=1,
            fields=("name",),
            expected_revision=revision,
            owner=True,
        )
        assert record.status == "failed"
        assert record.result["name"]["error"] == "telegram.flood"
        assert record.result["name"]["remote"] == "Old Shop"
    with Session(engine) as s:
        assert s.scalar(select(BotProfileSync.status)) == "failed"


@pytest.mark.integration
def test_brand_api_public_name_admin_view_and_confirmed_profile_sync(
    engine, phase2_owner, phase2_browser, bootstrap_config, tmp_path
):
    fake = FakeProfile()
    phase2_browser.app.state.profile_api_factory = lambda token: fake
    # Issue #93: without a saved brand nothing names the project; pages use their own neutral
    # titles («پرداخت», «مدیریت»).
    assert phase2_browser.get("/public/brand").json() == {"name": "", "wordmark": ""}
    assert phase2_browser.get("/admin/me").json()["brand"] == ""
    view = phase2_browser.get("/admin/brand").json()
    assert view["is_default"] and view["can_sync_profile"] and view["last_sync"] is None
    assert view["name"] == "" and view["internal_name_saved"] is False
    saved = phase2_browser.post(
        "/admin/brand",
        headers=key(),
        json={"brand": {"name": "Azumi VPN"}, "expected_revision": None},
    )
    assert saved.status_code == 200, saved.text
    revision = saved.json()["revision"]
    assert phase2_browser.get("/public/brand").json() == {
        "name": "Azumi VPN",
        "wordmark": "AZUMI VPN",
    }
    assert phase2_browser.get("/admin/me").json()["brand"] == "Azumi VPN"
    # No confirmation flag: refused before any Telegram call.
    refused = phase2_browser.post(
        "/admin/brand/telegram-profile",
        headers=CSRF,
        json={"fields": ["name"], "expected_revision": revision},
    )
    assert refused.status_code == 422 and fake.calls == []
    stale = phase2_browser.post(
        "/admin/brand",
        headers=key(),
        json={"brand": {"name": "Other"}, "expected_revision": None},
    )
    assert stale.status_code == 409 and stale.json()["detail"] == "stale"
    # The API reads this installation's own token from its private bootstrap file.
    from flexvpn.bootstrap import save_config

    path = tmp_path / "private" / "bootstrap.json"
    save_config(bootstrap_config, path)
    state = phase2_browser.app.state
    state.settings = state.settings.model_copy(update={"config_file": path})
    synced = phase2_browser.post(
        "/admin/brand/telegram-profile",
        headers=CSRF,
        json={"confirm": True, "fields": ["name"], "expected_revision": revision},
    )
    assert synced.status_code == 200, synced.text
    body = synced.json()
    assert body["last_sync"]["status"] == "succeeded" and body["profile_in_sync"] is True
    assert fake.remote["name"] == "Azumi VPN" and fake.closed
    # Item 15: a refused token is named for the owner (Flex OS relays only 503 machine codes).
    fake.bot_id = 999
    refused = phase2_browser.post(
        "/admin/brand/telegram-profile",
        headers=CSRF,
        json={"confirm": True, "fields": ["name"], "expected_revision": revision},
    )
    assert refused.status_code == 503
    assert refused.json()["detail"] == "telegram_identity_mismatch"


@pytest.mark.integration
def test_non_owner_and_unprivileged_admins_cannot_use_brand_endpoints(engine, phase2_browser):
    reader, _ = make_admin(engine, [(P.CONTENT_MANAGE, "global")])
    as_admin(phase2_browser, reader)
    assert phase2_browser.get("/admin/brand").status_code == 403
    editor, _ = make_admin(engine, [(P.BRANDING_MANAGE, "global")])
    as_admin(phase2_browser, editor)
    view = phase2_browser.get("/admin/brand").json()
    assert view["can_sync_profile"] is False
    denied = phase2_browser.post(
        "/admin/brand/telegram-profile",
        headers=CSRF,
        json={"confirm": True, "fields": ["name"], "expected_revision": str(uuid4())},
    )
    assert denied.status_code == 403


@pytest.fixture
def second_installation(engine):
    """A separate installation: its own disposable database, migrated to head."""
    url = make_url(engine.url.render_as_string(hide_password=False))
    name = f"flexvpn_migration_{uuid4().hex}_test"
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.exec_driver_sql(f"CREATE DATABASE {name}")
    other = url.set(database=name)
    import os

    previous = os.environ.get("FLEXVPN_DATABASE_URL")
    os.environ["FLEXVPN_DATABASE_URL"] = other.render_as_string(hide_password=False)
    try:
        command.upgrade(Config(str(Path(__file__).parents[1] / "alembic.ini")), "head")
    finally:
        if previous is None:
            os.environ.pop("FLEXVPN_DATABASE_URL", None)
        else:
            os.environ["FLEXVPN_DATABASE_URL"] = previous
    second = create_engine(other)
    try:
        yield second
    finally:
        second.dispose()
        with admin.connect() as connection:
            connection.exec_driver_sql(f"DROP DATABASE {name} WITH (FORCE)")
        admin.dispose()


@pytest.mark.integration
def test_two_installations_keep_separate_brands(engine, phase2_owner, second_installation):
    from flexvpn.models import Admin, CustomerConfiguration, User

    with Session(engine) as s, s.begin():
        branding.save_brand(
            s,
            phase2_owner.principal,
            key="first",
            data=branding.BrandInput(name="Azumi VPN"),
            expected_revision=None,
        )
    with Session(second_installation) as s, s.begin():
        user = User()
        s.add(user)
        s.flush()
        admin = Admin(user_id=user.id)
        s.add(admin)
        s.flush()
        s.add(
            CustomerConfiguration(
                kind="brand",
                settings=branding.BrandConfiguration(name="آزومی", latin_wordmark="").model_dump(),
                actor_admin_id=admin.id,
            )
        )
    with Session(engine) as first, Session(second_installation) as second:
        one, two = branding.current_brand(first), branding.current_brand(second)
    assert (one.name, one.wordmark) == ("Azumi VPN", "AZUMI VPN")
    assert (two.name, two.wordmark) == ("آزومی", "")
    # The Home image title is the brand name of each installation.
    assert pixels(render_png(STATS, one.name)) != pixels(render_png(STATS, two.name))


@pytest.mark.integration
def test_installer_brand_seeds_the_first_version_once(engine, bootstrap_config, tmp_path):
    from flexvpn.bootstrap import BootstrapConfig, install, load_config
    from flexvpn.models import CustomerConfiguration

    config = BootstrapConfig.model_validate(
        {
            **bootstrap_config.model_dump(),
            "bot_token": bootstrap_config.bot_token.get_secret_value(),
            "brand_name": "  Azumi   VPN ",
        }
    )
    path = tmp_path / "private" / "bootstrap.json"
    assert install(engine, config, path) is True
    assert install(engine, config, path) is False  # repeatable, no second brand version
    with Session(engine) as s:
        brand = branding.current_brand(s)
        versions = s.scalars(
            select(CustomerConfiguration.id).where(CustomerConfiguration.kind == "brand")
        ).all()
        audit = s.scalar(
            select(AdminAuditLog.action).where(AdminAuditLog.action == "brand.changed")
        )
    assert (brand.name, brand.wordmark, len(versions), audit) == (
        "Azumi VPN",
        "AZUMI VPN",
        1,
        "brand.changed",
    )
    assert load_config(path).brand_name == "Azumi VPN"
    with pytest.raises(ValidationError):
        BootstrapConfig.model_validate(
            {**config.model_dump(), "bot_token": "1:" + "x" * 35, "brand_name": "<b>"}
        )


@pytest.mark.integration
def test_install_without_brand_shows_the_neutral_label(engine, bootstrap_config, tmp_path):
    from flexvpn.bootstrap import install

    assert bootstrap_config.brand_name is None  # older answers/bootstrap files have no brand
    install(engine, bootstrap_config, tmp_path / "private" / "bootstrap.json")
    with Session(engine) as s:
        brand = branding.current_brand(s)
    # Issue #93: never the internal project name, also when nothing was configured.
    assert (brand.name, brand.version, brand.configured) == ("فروشگاه", None, False)


def test_bot_token_never_reaches_logs_or_error_codes(caplog):
    import logging

    import httpx

    token = "123456:" + "secret_token_value_" * 2

    def handler(request):
        return httpx.Response(429, json={"ok": False, "error_code": 429, "description": token})

    api = branding.HttpProfileApi(
        token, client=httpx.Client(transport=httpx.MockTransport(handler))
    )
    with (
        caplog.at_level(logging.INFO, logger="httpx"),
        pytest.raises(branding.TelegramProfileError) as error,
    ):
        api.call("setMyName", {"name": "Azumi VPN"})
    assert error.value.code == "telegram.flood"
    assert token not in str(error.value) and token not in caplog.text
    # Item 15: a filter's HTML page is "not reached", never a raw status code.
    blocked = branding.HttpProfileApi(
        token,
        client=httpx.Client(
            transport=httpx.MockTransport(lambda r: httpx.Response(403, text="<html>"))
        ),
    )
    with pytest.raises(branding.TelegramProfileError) as error:
        blocked.verify_identity()
    assert error.value.code == "telegram.unreachable"
    blocked.close()
    assert "/bot<redacted>/setMyName" in caplog.text  # the request was logged, redacted
    api.close()
