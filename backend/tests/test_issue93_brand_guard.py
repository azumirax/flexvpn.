# ruff: noqa: F811
"""Issue #93 (owner directive, P0): zero internal-name leakage in visible output.

Covers the shared detector and display rules, the bot's Telegram guard on every visible Bot API
field, the three confirmed leaks (Admin brand help text, server-manager test messages, the
«تست FlexVPN» service card), stored legacy data (brand, texts, templates, labels, TestOffers)
and the owner-run cleanup. Rendered bot routes are crawled in test_issue93_bot_crawl.py.
"""

import asyncio
import io
import re
from contextlib import redirect_stdout
from pathlib import Path
from uuid import uuid4

import pytest
from aiogram import Bot, methods
from aiogram.client.default import DefaultBotProperties
from aiogram.types import (
    BotCommand,
    BufferedInputFile,
    CopyTextButton,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    InputRichBlockParagraph,
    InputRichBlockSectionHeading,
    InputRichMessage,
    KeyboardButton,
    ReplyKeyboardMarkup,
    RichTextCode,
    RichTextItalic,
)
from bot_harness import FakeSession
from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from test_admin_core import key
from test_phase4a_bot import phase_data  # noqa: F401

from flexvpn import (
    bot_content,
    brand_cleanup,
    brand_guard,
    branding,
    service_labels,
)
from flexvpn.customer_controls import StaleConfiguration
from flexvpn.models import (
    CustomerConfiguration,
    ProviderBinding,
    ServicePresentation,
)
from flexvpn.telegram_bot import visible_guard

ROOT = Path(__file__).resolve().parents[2]
INTERNAL = "Flex" + "VPN"  # spelled in two parts so this file is no example of the leak itself
PERSIAN = "فلکس"


def leaks(*texts: str | None) -> list[str]:
    return [t for t in texts if t and brand_guard.contains_internal(t, strict=True)]


# ---------------------------------------------------------------- detector and display rules


def test_scrub_replaces_prose_but_never_links_handles_mail_or_markup():
    html = (
        f'<b>{INTERNAL}</b> <a href="https://{INTERNAL.lower()}.example/x">Flex OS</a> '
        f"<code>{INTERNAL.lower()}-qr</code> @{INTERNAL}_support a@{INTERNAL.lower()}.io {PERSIAN}"
    )
    out = brand_guard.scrub(html, "A&B", html=True)
    assert out == (
        f'<b>A&amp;B</b> <a href="https://{INTERNAL.lower()}.example/x">A&amp;B</a> '
        f"<code>{INTERNAL.lower()}-qr</code> @{INTERNAL}_support a@{INTERNAL.lower()}.io A&amp;B"
    )
    plain = brand_guard.scrub(f"به {INTERNAL} خوش آمدید <x>", "آزومی")
    assert plain == "به آزومی خوش آمدید <x>"
    assert brand_guard.scrub("Reflex and flexible", "X") == "Reflex and flexible"


def test_names_lose_the_internal_name_and_brands_are_never_internal():
    assert brand_guard.clean_name(f"تست {INTERNAL}", None) == "تست"
    assert brand_guard.clean_name(f"تست {INTERNAL}", "Azumi") == "تست Azumi"
    assert brand_guard.clean_name(INTERNAL, None) is None
    assert brand_guard.clean_name(f"{INTERNAL} - طلایی", None) == "طلایی"
    assert brand_guard.clean_name("تست آلمان", None) == "تست آلمان"
    assert brand_guard.display_brand(None) == brand_guard.NEUTRAL_BRAND == "فروشگاه"
    for name in (INTERNAL, f"{INTERNAL} Pro", "Flexi Net", PERSIAN, " ", "x" * 65, "a‮b"):
        assert brand_guard.display_brand(name) == brand_guard.NEUTRAL_BRAND, name
    assert brand_guard.display_brand(" Azumi  VPN ") == "Azumi VPN"


def test_brand_input_refuses_every_spelling_in_every_field():
    spellings = [INTERNAL, "flex vpn", "FLEX-OS", "Flex 360", PERSIAN, "Ｆlex", "Flеx"]
    for value in spellings:
        for field in ("name", "short_description", "description"):
            data = {"name": "Azumi", field: value}
            with pytest.raises(ValidationError, match="internal_name"):
                branding.BrandInput(**data)
        with pytest.raises(ValidationError):
            branding.BrandInput(name="Azumi", latin_wordmark="FLEX VPN")
    assert branding.suggested_wordmark(f"{INTERNAL} Shop") is None


def test_customer_rename_refuses_the_internal_name_before_any_lock():
    for value in (f"تست {INTERNAL}", PERSIAN, "flex-os"):
        with pytest.raises(ValueError, match="قابل استفاده نیست"):
            service_labels.propose_label(None, None, None, value)  # type: ignore[arg-type]


@pytest.mark.integration
def test_gift_renewal_identity_error_is_neutral_persian(engine):
    """The bot shows this PermissionError text verbatim (commerce.giftcode_resolve)."""
    from flexvpn.identity import require_verified_user

    with Session(engine) as s, pytest.raises(PermissionError) as raised:
        require_verified_user(s, uuid4())
    assert not leaks(str(raised.value))
    assert re.search(r"[\u0600-\u06ff]", str(raised.value))


def test_bootstrap_ignores_an_internal_brand_but_still_loads(bootstrap_config):
    from flexvpn.bootstrap import BootstrapConfig

    payload = {
        **bootstrap_config.model_dump(),
        "bot_token": bootstrap_config.bot_token.get_secret_value(),
    }
    # An older private config file must never stop the bot or API from starting.
    assert BootstrapConfig.model_validate({**payload, "brand_name": INTERNAL}).brand_name is None
    assert BootstrapConfig.model_validate({**payload, "brand_name": "آزومی"}).brand_name == "آزومی"


def test_render_and_previews_show_the_brand_instead_of_a_stored_literal():
    rendered = bot_content.render(f"به {INTERNAL} و {PERSIAN} خوش آمدید {{{{brand}}}}", {}, "آزومی")
    assert rendered == "به آزومی و آزومی خوش آمدید آزومی"
    neutral = bot_content.render(f"داشبورد {INTERNAL}", {})
    assert neutral == "داشبورد فروشگاه" and not leaks(neutral)
    assert not leaks(bot_content.plain_preview(f"{INTERNAL} {{{{brand}}}}", INTERNAL))
    # Without a brand the untouched default title matches the Home image («داشبورد»).
    default = bot_content.TEXTS["dashboard_title"].default
    assert bot_content.unbranded("dashboard_title", default, False) == "داشبورد"
    assert bot_content.unbranded("dashboard_title", default, True) == default


# ---------------------------------------------------------------- Telegram guard (bot process)


def _bot() -> Bot:
    return Bot(token="42:TEST-ONLY", default=DefaultBotProperties(parse_mode="HTML"))


def test_guard_cleans_every_visible_field_and_never_routing_data():
    bot = _bot()
    link = f"https://{INTERNAL.lower()}.example/sub/abc"
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=f"سرویس {INTERNAL}", callback_data=f"svc:{INTERNAL}"),
                InlineKeyboardButton(text="کپی", copy_text=CopyTextButton(text=link)),
            ],
            [InlineKeyboardButton(text=PERSIAN, url=link)],
        ]
    )
    send = methods.SendMessage(chat_id=1, text=f"<b>{INTERNAL}</b> {link}", reply_markup=markup)
    changed = visible_guard.guard_method(send, "آزومی", bot)
    assert send.text == f"<b>آزومی</b> {link}"
    rows = send.reply_markup.inline_keyboard
    assert [b.text for b in rows[0]] == ["سرویس آزومی", "کپی"] and rows[1][0].text == "آزومی"
    assert rows[0][0].callback_data == f"svc:{INTERNAL}"  # routing data untouched
    assert rows[0][1].copy_text.text == link and rows[1][0].url == link  # links untouched
    assert {"SendMessage.text", "SendMessage.reply_markup.inline_keyboard[][].text"} <= set(changed)
    plain = methods.SendMessage(chat_id=1, text=f"<{INTERNAL}>", parse_mode=None)
    visible_guard.guard_method(plain, "A&B", bot)
    assert plain.text == "<A&B>"  # plain text: no HTML escaping
    photo = methods.SendPhoto(
        chat_id=1,
        photo=BufferedInputFile(b"x", filename=f"{INTERNAL.lower()}-qr.png"),
        caption=f"QR {INTERNAL}",
    )
    visible_guard.guard_method(photo, "Azumi", bot)
    assert photo.caption == "QR Azumi" and photo.photo.filename == "file.png"
    group = methods.SendMediaGroup(
        chat_id=1, media=[InputMediaPhoto(media="file-id", caption=f"{PERSIAN} وی پی ان")]
    )
    visible_guard.guard_method(group, "Azumi", bot)
    assert group.media[0].caption == "Azumi" and group.media[0].media == "file-id"
    reply = methods.SendMessage(
        chat_id=1,
        text="x",
        reply_markup=ReplyKeyboardMarkup(
            keyboard=[[KeyboardButton(text=INTERNAL)]], input_field_placeholder=INTERNAL
        ),
    )
    visible_guard.guard_method(reply, "Azumi", bot)
    assert reply.reply_markup.keyboard[0][0].text == "Azumi"
    assert reply.reply_markup.input_field_placeholder == "Azumi"
    for method, field in (
        (methods.AnswerCallbackQuery(callback_query_id="1", text=INTERNAL), "text"),
        (methods.SetMyName(name=INTERNAL), "name"),
        (methods.SetMyDescription(description=f"{INTERNAL} bot"), "description"),
        (methods.SetMyShortDescription(short_description=INTERNAL), "short_description"),
        (methods.EditMessageText(chat_id=1, message_id=2, text=INTERNAL), "text"),
        (methods.EditMessageCaption(chat_id=1, message_id=2, caption=INTERNAL), "caption"),
    ):
        visible_guard.guard_method(method, "Azumi", bot)
        assert not leaks(getattr(method, field)), method
    rich = methods.EditMessageText(
        chat_id=1,
        message_id=2,
        rich_message=InputRichMessage(
            blocks=[
                InputRichBlockSectionHeading(text=["📱", " ", f"اندروید — اپ {INTERNAL}"], size=2),
                InputRichBlockParagraph(text=RichTextItalic(text=[f"{PERSIAN} وی پی ان"])),
                InputRichBlockParagraph(text=RichTextCode(text=f"{INTERNAL.lower()}-sub")),
            ],
            is_rtl=True,
        ),
    )
    visible_guard.guard_method(rich, "Azumi", bot)
    blocks = rich.rich_message.blocks
    assert blocks[0].text == ["📱", " ", "اندروید — اپ Azumi"]  # Rich mode (Issue #93 crawl)
    assert blocks[1].text.text == ["Azumi"]
    assert blocks[2].text.text == f"{INTERNAL.lower()}-sub"  # code spans stay exact
    commands = methods.SetMyCommands(commands=[BotCommand(command="start", description=INTERNAL)])
    visible_guard.guard_method(commands, "Azumi", bot)
    assert commands.commands[0].description == "Azumi" and commands.commands[0].command == "start"
    # Unconfigured or internal replacement: the neutral label, never the internal name.
    neutral = methods.SendMessage(chat_id=1, text=INTERNAL)
    visible_guard.guard_method(neutral, INTERNAL, bot)
    assert neutral.text == brand_guard.NEUTRAL_BRAND


def test_guard_runs_on_the_real_session_path_and_survives_a_brand_failure():
    session = FakeSession()
    bot = Bot(
        token="42:TEST-ONLY", session=session, default=DefaultBotProperties(parse_mode="HTML")
    )
    loads = []

    def brand() -> str:
        loads.append(1)
        if len(loads) == 1:
            raise RuntimeError("database down")
        return "آزومی"

    guard = visible_guard.install(bot, brand)

    async def scenario() -> None:
        await bot.send_message(1, f"خوش آمدید به {INTERNAL}")
        guard._loaded_at = float("-inf")  # next message reloads the brand
        await bot.send_message(1, f"خوش آمدید به {INTERNAL}")
        await bot.answer_callback_query("cb", text=PERSIAN, show_alert=True)

    asyncio.run(scenario())
    texts = session.texts()
    assert texts == ["خوش آمدید به فروشگاه", "خوش آمدید به آزومی", "آزومی"]


def test_outbox_delivery_passes_the_guard():
    """Notifications from the durable outbox use the same bot session (bot.run)."""
    from flexvpn.notifications import Message
    from flexvpn.telegram_delivery import AiogramSender

    session = FakeSession()
    bot = Bot(
        token="42:TEST-ONLY", session=session, default=DefaultBotProperties(parse_mode="HTML")
    )
    visible_guard.install(bot, lambda: "آزومی")
    asyncio.run(AiogramSender(bot).send(7, Message(f"سرویس {INTERNAL} آماده است", (), "x")))
    assert session.texts() == ["سرویس آزومی آماده است"]


def test_bot_runtime_installs_the_guard():
    source = (ROOT / "backend/src/flexvpn/bot.py").read_text(encoding="utf-8")
    assert "install(bot, database_brand(engine))" in source
    assert source.index("install(bot, database_brand(engine))") < source.index("run_forever(")


# ---------------------------------------------------------------- confirmed leak 1 (Admin help)


def test_regression_admin_branding_help_never_names_the_project():
    """Screenshot 1: the Brand page help said «مثلاً «Flex»» and the dialog «FlexVPN/فلکس»."""
    page = (ROOT / "apps/admin/app/branding/page.tsx").read_text(encoding="utf-8")
    code = "\n".join(line for line in page.splitlines() if not line.strip().startswith("//"))
    assert "«" + "Flex" + "»" not in code and INTERNAL + "/" not in code
    assert not leaks(code)


# ---------------------------------------------------------------- stored data (integration)


def _legacy_brand(engine, admin_id, name=INTERNAL):
    with Session(engine) as s, s.begin():
        row = CustomerConfiguration(
            kind="brand",
            settings={
                "name": name,
                "latin_wordmark": name.upper(),
                "description": f"ربات {name}",
                "short_description": "",
            },
            actor_admin_id=admin_id,
        )
        s.add(row)
        s.flush()
        return row.id


def _owner_id(engine):
    from flexvpn.models import Installation

    with Session(engine) as s:
        return s.scalar(select(Installation.owner_admin_id))


@pytest.mark.integration
def test_legacy_internal_brand_row_is_never_shown_or_synced(engine, phase2_owner, phase2_browser):
    revision = _legacy_brand(engine, _owner_id(engine))
    with Session(engine) as s:
        brand = branding.current_brand(s)
    assert (brand.name, brand.wordmark, brand.version) == ("فروشگاه", "", revision)
    assert brand.stored_name == INTERNAL and not brand.configured
    assert not leaks(brand.description, brand.short_description)
    assert phase2_browser.get("/public/brand").json() == {"name": "", "wordmark": ""}
    assert phase2_browser.get("/admin/me").json()["brand"] == ""
    view = phase2_browser.get("/admin/brand").json()
    assert view["internal_name_saved"] is True and view["name"] == "" and not leaks(str(view))
    with Session(engine) as s, s.begin(), pytest.raises(ValueError, match="internal_name"):
        branding.sync_profile(
            s,
            phase2_owner.principal,
            object(),  # never reached: nothing is sent to Telegram
            bot_id=1,
            fields=("name",),
            expected_revision=revision,
            owner=True,
        )
    refused = phase2_browser.post(
        "/admin/brand",
        headers=key(),
        json={"brand": {"name": INTERNAL}, "expected_revision": str(revision)},
    )
    assert (refused.status_code, refused.json()) == (409, {"detail": "internal_name"})


@pytest.mark.integration
def test_legacy_custom_texts_and_templates_render_with_the_brand(engine, phase2_owner):
    from flexvpn.notifications import Context, render

    welcome = f"به {INTERNAL} و Flex OS خوش آمدید"
    template = f"{PERSIAN}: سرویس {{service}} آماده است"
    with Session(engine) as s, s.begin(), pytest.raises(brand_guard.InternalNameError):
        bot_content.save_text(
            s,
            phase2_owner.principal,
            key="new",
            slot="welcome",
            text=welcome,
            expected_revision=None,
        )
    owner = _owner_id(engine)
    with Session(engine) as s, s.begin():  # stored by an older release
        s.add(
            CustomerConfiguration(
                kind="content",
                settings={"texts": {"welcome": welcome}, "banners": {}},
                actor_admin_id=owner,
            )
        )
        s.add(
            CustomerConfiguration(
                kind="notifications",
                settings={"templates": {"service_ready": {"enabled": True, "text": template}}},
                actor_admin_id=owner,
            )
        )
    with Session(engine) as s:
        found = branding.literal_brand_texts(s)
        message = render(s, "service_ready", Context({"service": f"تست {INTERNAL}"}))
        _, content = bot_content.current_content(s)
    assert [(item["kind"], item["key"]) for item in found] == [
        ("content", "welcome"),
        ("notification", "service_ready"),
    ]
    assert message is not None and message.text == "فروشگاه: سرویس تست فروشگاه آماده است"
    # The guided fix (owner-confirmed) replaces every spelling with the placeholder.
    assert branding.replace_literal(content.texts["welcome"], "content") == (
        "به {{brand}} و {{brand}} خوش آمدید"
    )


def _offer(engine, owner, name, description=""):
    """A TestOffer named `name`. A name that spells the project is refused by the Admin since
    Issue #93, so such an offer is stored the way an older release did: a later version row."""
    from flexvpn import test_offers
    from flexvpn.models import ProvisioningProfile, TestOfferVersion

    legacy = brand_guard.contains_internal(f"{name} {description}", strict=True)
    with Session(engine) as s, s.begin():
        s.execute(
            text(
                "UPDATE provider_groups g SET verified_at = now(), verified_origin = c.endpoint "
                "FROM provider_connections c WHERE c.id = g.provider_connection_id"
            )
        )
        profile = s.scalar(select(ProvisioningProfile.id).limit(1))
        terms = {
            "display_name": "تست اولیه" if legacy else name,
            "description": "" if legacy else description or name,
            "profile_id": profile,
            "traffic_bytes": 1_000_000_000,
            "duration_seconds": 86400,
        }
        offer = test_offers.create_offer(
            s,
            owner.principal,
            test_offers.CreateOfferInput(terms=test_offers.TermsInput(**terms)),
        ).id
        if legacy:
            first = s.scalar(select(TestOfferVersion).where(TestOfferVersion.offer_id == offer))
            s.add(
                TestOfferVersion(
                    offer_id=offer,
                    version_number=2,
                    display_name=name,
                    description=description or name,
                    profile_id=profile,
                    traffic_bytes=first.traffic_bytes,
                    duration_seconds=first.duration_seconds,
                    policy=first.policy,
                    actor_admin_id=first.actor_admin_id,
                )
            )
        return offer


def _trial(engine, user_id, offer):
    from flexvpn import test_offers
    from flexvpn.identity import VerifiedCustomerPrincipal
    from flexvpn.models import ProviderOperation
    from flexvpn.provisioning import prepare_test_grant

    with Session(engine) as s, s.begin():
        grant = test_offers.claim(s, VerifiedCustomerPrincipal(user_id), offer, source_id=uuid4())
        operation = prepare_test_grant(s, grant.id)
        return s.get(ProviderOperation, operation).subscription_id


@pytest.mark.integration
def test_regression_trial_service_card_never_shows_the_internal_name(
    engine, phase2_owner, phase_data
):
    """Screenshot 3: a TestOffer named «تست FlexVPN» gave the service card «تست FlexVPN»."""
    offer = _offer(engine, phase2_owner, f"تست {INTERNAL}", f"سرویس آزمایشی {INTERNAL}")
    domain = phase_data.domain
    offers = domain.test_offer_views(phase_data.actor)
    assert offers and not leaks(*(o.name for o in offers))
    user = phase_data.actor.user_id
    sub = _trial(engine, user, offer)
    with Session(engine) as s, s.begin():
        label = service_labels.ensure_label(s, phase_data.actor, sub).label
    assert label == "تست"  # a new label never stores the internal name
    assert domain.service(phase_data.actor, sub).label == "تست"
    assert domain.qr_name(phase_data.actor, sub) == "تست"


@pytest.mark.integration
def test_stored_legacy_labels_are_shown_clean_and_cleaned_only_on_request(
    engine, phase2_owner, phase_data, phase2_browser
):
    user = phase_data.actor.user_id
    first, second = phase_data.first_service, phase_data.second_service
    with Session(engine) as s, s.begin():
        for sub, label in ((first, f"تست {INTERNAL}"), (second, f"تست {PERSIAN}")):
            s.merge(
                ServicePresentation(
                    subscription_id=sub, user_id=user, label=label, normalized_label=label
                )
            )
        bindings = list(
            s.execute(select(ProviderBinding.subscription_id, ProviderBinding.username))
        )
    domain = phase_data.domain
    assert [domain.service(phase_data.actor, sub).label for sub in (first, second)] == ["تست"] * 2
    listed = phase2_browser.get("/admin/services").json()
    assert not leaks(*(str(item.get("label")) for item in listed["items"]))
    # Report and dry run change nothing and print no stored text.
    out = io.StringIO()
    with redirect_stdout(out):
        assert brand_cleanup.main(["report"], engine=engine) == 0
        assert brand_cleanup.main(["labels"], engine=engine) == 0
    printed = out.getvalue()
    assert "service_label" in printed and INTERNAL not in printed and PERSIAN not in printed
    with Session(engine) as s:
        stored = {row.label for row in s.scalars(select(ServicePresentation))}
    assert f"تست {INTERNAL}" in stored
    # A changed count refuses everything; the exact count renames, unique per customer.
    out = io.StringIO()
    with redirect_stdout(out):
        assert brand_cleanup.main(["labels", "--apply", "--expect", "1"], engine=engine) == 2
        assert brand_cleanup.main(["labels", "--apply", "--expect", "2"], engine=engine) == 0
    with Session(engine) as s:
        labels = {
            row.subscription_id: row.label
            for row in s.scalars(
                select(ServicePresentation).where(ServicePresentation.user_id == user)
            )
        }
        after = list(s.execute(select(ProviderBinding.subscription_id, ProviderBinding.username)))
    assert sorted((labels[first], labels[second])) == ["تست", "تست-2"]
    assert after == bindings  # provider identities untouched
    assert brand_cleanup.label_plan(Session(engine)) == []


@pytest.mark.integration
def test_cleanup_report_lists_settings_plans_and_offers_without_their_text(
    engine, phase2_owner, phase_data
):
    _legacy_brand(engine, _owner_id(engine))
    _offer(engine, phase2_owner, f"تست {INTERNAL}")
    with Session(engine) as s, s.begin():
        s.execute(
            text("UPDATE products SET name = :name WHERE id = :id"),
            {"name": f"{INTERNAL} ماهانه", "id": phase_data.product_id},
        )
    with Session(engine) as s:
        found = brand_cleanup.report(s)
    kinds = {item.kind for item in found}
    assert {"setting:brand", "plan", "test_offer"} <= kinds
    assert not leaks(*(f"{i.kind} {i.record_id} {i.field} {i.fix}" for i in found))


@pytest.mark.integration
def test_stale_brand_page_save_is_still_refused(engine, phase2_owner):
    with Session(engine) as s, s.begin(), pytest.raises(StaleConfiguration):
        branding.save_brand(
            s,
            phase2_owner.principal,
            key="x",
            data=branding.BrandInput(name="Azumi"),
            expected_revision=uuid4(),
        )


def test_backup_and_report_downloads_are_named_without_the_project():
    from flexvpn.backups import NAME, display_archive_name

    stored = "flexvpn-backup-20261110T120000Z-0123abcd.zip"
    assert NAME.fullmatch(stored)  # stored names and checks unchanged
    assert display_archive_name(stored) == "backup-20261110T120000Z-0123abcd.zip"
    assert not leaks(display_archive_name(stored))
    source = (ROOT / "backend/src/flexvpn/reports_api.py").read_text(encoding="utf-8")
    assert 'filename = f"report-{spec.key}' in source


def test_cleanup_apply_needs_the_dry_run_count():
    with pytest.raises(SystemExit):  # argparse error: --apply without --expect
        brand_cleanup.main(["labels", "--apply"], engine=object())  # type: ignore[arg-type]
