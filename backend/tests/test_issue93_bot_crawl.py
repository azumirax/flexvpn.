# ruff: noqa: F811
"""Issue #93: rendered-output audit of every reachable Telegram bot route.

The real Dispatcher, routers, middleware chain and Redis FSM (bot_harness) are driven like a
person would: /start, then every inline button found on every screen (breadth first), in
Classic and in Rich mode, as a customer with services, as a paying customer (card destination,
a receipt waiting for review) and as the installation owner (customer + Admin quick menus,
payment review, support, broadcasts, emoji Admin), with typed answers for every step that asks
for text and the irreversible actions (delete, rotation, broadcast, Admin execute, payment
decision, mode switch) pressed last. Every visible field of every Bot
API call (texts, captions, button labels, popups, placeholders, file names) is collected and
checked with the strict detector. Then every registered handler of the P5 callback matrix is
pressed with malformed, foreign and stale data, so every error, alert and fallback is checked
too, and the maintenance and required-channel gates are rendered.

Two installations are crawled:
- unconfigured (no brand saved) with the Telegram guard OFF: proves the code itself never
  produces the internal name (defaults, fallbacks, error copy, generated names);
- legacy (an older release stored the internal name as brand, in custom texts, templates,
  plan, category, support, channel and maintenance settings, a TestOffer and a service label)
  with the production guard ON, plus the confirmed «تست FlexVPN» card with the guard OFF.
"""

import asyncio
import os
import re
from collections import Counter, deque
from typing import Any

import pytest
from aiogram.types import ChatMemberLeft, User
from bot_harness import Harness, detached_routers, fsm_storage  # noqa: F401
from p5_callback_matrix import callback_triggers, rows
from paid_fixtures import no_provider_io  # noqa: F401
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from test_issue93_brand_guard import _offer
from test_orders_wallet import data  # noqa: F401
from test_payments import RECEIPT, setup, submit  # noqa: F401
from test_payments import attempt as paid_attempt
from test_phase4a_bot import phase_data  # noqa: F401

from flexvpn import brand_guard
from flexvpn.bot_content import ContentConfiguration, MaintenanceConfiguration
from flexvpn.customer_controls import (
    Channel,
    ChannelConfiguration,
    GuideApp,
    GuideConfiguration,
    PlatformGuide,
    SupportConfiguration,
)
from flexvpn.models import CustomerConfiguration, ServicePresentation, TelegramIdentity
from flexvpn.notification_templates import NotificationConfiguration
from flexvpn.telegram_bot.callbacks import pack_uuid
from flexvpn.telegram_bot.routers import services
from flexvpn.telegram_bot.visible_guard import database_brand, install

pytestmark = pytest.mark.integration
CUSTOMER = 700000001
PAYER = 111  # `data` fixture customer: card payment, receipts, payment history
OWNER = 100000001
STRANGER = 700000556
INTERNAL = "Flex" + "VPN"
PERSIAN = "فلکس"
TEXT_KEYS = {
    "text",
    "caption",
    "title",
    "description",
    "short_description",
    "name",
    "question",
    "explanation",
    "input_field_placeholder",
    "label",
    "quote",
}
OPAQUE_KEYS = {"callback_data", "url", "copy_text", "web_app", "login_url", "custom_emoji_id"}
# Pressed only after everything else (`Crawl.last`): they delete or rotate the services this
# audit inspects, switch the presentation mode or send a broadcast / execute an Admin action.
LAST = ("svc-del-ok:", "svc-rot-ok:", "pref:", "richpv:", "adm-bco:", "qx:", "qk:")
PER_SHAPE = 4
MAX_PRESSES = 500
# Steps that continue with buttons, not text: the flow stays open for the next presses.
BUTTON_STEPS = {"GiftPurchase:selecting", "AdminQuick:choose", "AdminQuick:confirm"}
PROBES = {
    "RenameService": "خانه",
    "WalletInput:topup_amount": "500000",
    "WalletInput:transfer_recipient": str(OWNER),
    "WalletInput:transfer_amount": "10000",
    "AdminQuick:quick_reason": "رسید نامعتبر است",
    "AdminQuick:lookup": str(CUSTOMER),
    "GiftPurchase": str(OWNER),
    "GiftRenewal": "ABCDEFGHJK",
}


def _visible(value: Any, key: str | None = None) -> list[str]:
    if isinstance(value, dict):
        return [s for k, v in value.items() if k not in OPAQUE_KEYS for s in _visible(v, k)]
    if isinstance(value, list | tuple):
        return [s for item in value for s in _visible(item, key)]
    if isinstance(value, str):
        return [value] if key in TEXT_KEYS else []
    filename = getattr(value, "filename", None)
    return [filename] if isinstance(filename, str) else []


def _callbacks(params: dict[str, Any]) -> list[str]:
    markup = params.get("reply_markup") or {}
    return [
        button["callback_data"]
        for row in (markup.get("inline_keyboard") or [])
        for button in row
        if button.get("callback_data")
    ]


def _generated(part: str) -> bool:
    """An id, nonce or amount (not a literal route word such as «account» or «payment»)."""
    return (
        len(part) >= 12
        or any(c.isdigit() for c in part)
        or (len(part) >= 5 and (part != part.lower() or "-" in part or "_" in part))
    )


def _shape(data: str) -> str:
    """Callback data with ids, nonces and amounts generalised: a route and its arity."""
    head, *parts = data.split(":")
    return ":".join([head, *("*" if _generated(p) else p for p in parts)])


class Crawl:
    def __init__(self, h: Harness, user: int) -> None:
        self.h, self.user = h, user
        self.queue: deque[str] = deque()
        self.last: deque[str] = deque()
        self.shapes: Counter[str] = Counter()
        self.seen: set[str] = set()
        self.pressed: list[str] = []
        self.texts: list[tuple[str, str]] = []
        self.probed: set[str] = set()

    def harvest(self, start: int, where: str) -> None:
        for call in self.h.session.calls[start:]:
            for value in _visible(call.params):
                self.texts.append((f"{where} -> {call.method}", value))
            for callback in _callbacks(call.params):
                shape = _shape(callback)
                if callback in self.seen or self.shapes[shape] >= PER_SHAPE:
                    continue
                self.seen.add(callback)
                self.shapes[shape] += 1
                (self.last if callback.startswith(LAST) else self.queue).append(callback)

    async def text(self, value: str) -> None:
        start = len(self.h.session.calls)
        await self.h.text(self.user, value)
        self.harvest(start, f"text {value!r}")

    async def state(self) -> str | None:
        context = self.h.dispatcher.fsm.get_context(self.h.bot, self.user, self.user)
        return await context.get_state()

    async def probe(self, extra: dict[str, str]) -> None:
        """Answer every typed step of a flow (up to four in a row), then leave it."""
        answers = {**PROBES, **extra}
        for _ in range(4):
            state = await self.state()
            if state is None or state in BUTTON_STEPS:
                return  # finished, or waiting for one of the buttons just harvested
            if state in self.probed:
                break
            self.probed.add(state)
            for key in (state, state.split(":", 1)[0]):
                if key in answers:
                    await self.text(answers[key])
                    break
            else:
                await self.text("متن آزمایشی")
        if await self.state():
            await self.text("/cancel")

    async def press(self, callback: str, extra: dict[str, str]) -> None:
        start = len(self.h.session.calls)
        await self.h.press(self.user, callback, message_id=3000 + len(self.pressed))
        self.pressed.append(callback)
        self.harvest(start, f"press {callback}")
        await self.probe(extra)

    async def run(self, extra: dict[str, str] | None = None) -> None:
        await self.text("/start")
        while (self.queue or self.last) and len(self.pressed) < MAX_PRESSES:
            # Everything else first; the irreversible presses at the end, each followed by the
            # screens it leads to.
            await self.press((self.queue or self.last).popleft(), extra or {})

    def leaks(self) -> list[str]:
        return [
            f"{where}: {value[:160]}"
            for where, value in self.texts
            if brand_guard.contains_internal(value, strict=True)
        ]


def _covered(pressed: list[str]) -> set[str]:
    reached = set()
    for row in rows():
        for trigger in callback_triggers(row):
            if any(
                p == trigger or (trigger.endswith(":") and p.startswith(trigger)) for p in pressed
            ):
                reached.add(row["handler"])
    return reached


# Handlers a full crawl must reach: every main and nested screen of the role. (`buy:self`
# exists only on older keyboards and the QR needs a live provider read; both are pressed by the
# error/fallback test, and the QR caption and file name are tested on their own.)
COMMON_REQUIRED = {
    "home",
    "buy_menu",
    "purchase_plans",
    "purchase_confirmation",
    "checkout_choice",
    "funding_choice",
    "gift_start",
    "giftcode_start",
    "services_list",
    "support_home",
    "new_ticket",
    "ticket_category",
    "ticket_list",
    "wallet_screen",
    "topup_start",
    "transfer_start",
    "history_home",
    "more_screen",
    "account_screen",
    "referral_screen",
    "guides_screen",
    "guide_detail",
    "test_offers_screen",
    "test_offer_claim",
}
# The owner has no services of their own; the customer's services are crawled per service.
SERVICE_REQUIRED = {
    "service_detail",
    "service_settings",
    "service_link",
    "service_refresh",
    "service_timeline",
    "label_start",
    "renewal_durations",
    "renewal_plans",
    "renewal_confirmation",
    "auto_page",
    "gift_code_issue",
    "rotation_confirm",
    "service_delete_confirm",
}
# The paying customer: payment status, wallet funding, top-up payment and status, payment history
# and payment support. (The card payment itself opens the payment Mini App by URL button; `pay:`
# and the late claim of an expired attempt are pressed by the error/fallback test.)
PAYMENT_REQUIRED = {
    "payment_status",
    "funding_choice",
    "topup_pay",
    "topup_status",
    "history_page",
    "payment_support",
}
ADMIN_REQUIRED = {
    "quick_menu",
    "lookup_start",
    "customer_card",
    "customer_services",
    "customer_orders",
    "wallet",
    "trials",
    "plan_stock",
    "problems",
    "system_status",
    "review_queue",
    "review_detail",
    "create_start",
    "ticket_queue",
    "broadcast_menu",
    "broadcast_compose",
    "emoji_menu",
    "emoji_detail",
}


def _richer_installation(engine, phase_data, owner) -> None:
    """A second category (so the category screen exists) and enabled wallet features."""
    from flexvpn.catalog import (
        CategoryInput,
        ProductInput,
        VersionInput,
        create_category,
        create_product,
        publish_version,
    )
    from flexvpn.customer_controls import WalletConfiguration
    from flexvpn.models import ProvisioningProfile

    with Session(engine) as s, s.begin():
        category = create_category(s, owner.principal, CategoryInput(name="ویژه"))
        product = create_product(s, owner.principal, category.id, ProductInput(name="سه‌ماهه"))
        product.state = "available"  # as the Admin enables a plan for sale
        publish_version(
            s,
            owner.principal,
            product.id,
            VersionInput(
                traffic_bytes=100 * 1024**3,
                duration_days=90,
                selling_price_rials=1_200_000,
                cost_per_gb_rials=15_000,
                profile_id=s.scalar(select(ProvisioningProfile.id).limit(1)),
            ),
        )
        wallet = WalletConfiguration(
            topup_enabled=True,
            topup_min_rial=100_000,
            topup_max_rial=50_000_000,
            topup_presets_rial=[500_000],
            transfer_enabled=True,
            transfer_min_rial=10_000,
            transfer_max_rial=10_000_000,
            transfer_daily_count=5,
        )
        s.add(
            CustomerConfiguration(
                kind="wallet",
                settings=wallet.model_dump(mode="json"),
                actor_admin_id=phase_data.owner_admin_id,
            )
        )


def _payments(engine, setup, data) -> None:
    """A card destination is configured (`setup`) and one receipt waits for review, so the
    payment screens, history attempts and the owner's review queue all have content."""
    from uuid import uuid4

    from flexvpn.models import PaymentAttempt
    from flexvpn.payment_matching import reevaluate_attempt

    with Session(engine) as s, s.begin():
        order, view = paid_attempt(s, data)
    submit(engine, setup, data, view, key=str(uuid4()), content=RECEIPT + uuid4().bytes)
    with Session(engine) as s, s.begin():
        attempt = s.scalar(select(PaymentAttempt.id).where(PaymentAttempt.order_id == order.id))
        reevaluate_attempt(s, attempt)


def _domain(engine, bootstrap_config, setup):
    from flexvpn.telegram_bot.domain import BotDomain

    return BotDomain(engine, bootstrap_config, files=setup.files)


def _owner_identity(engine) -> None:
    from flexvpn.models import Admin, Installation

    with Session(engine) as s, s.begin():
        owner = s.get(Admin, s.scalar(select(Installation.owner_admin_id)))
        if s.scalar(select(TelegramIdentity).where(TelegramIdentity.telegram_id == OWNER)) is None:
            s.add(TelegramIdentity(telegram_id=OWNER, user_id=owner.user_id, username="owner"))


async def _crawl_modes(h: Harness, user: int, extra: dict[str, str] | None = None) -> list[Crawl]:
    result = []
    for command in ("/classic", "/rich"):
        await h.text(user, command)
        crawl = Crawl(h, user)
        await crawl.run(extra)
        result.append(crawl)
        await h.text(user, "/cancel")
    return result


def _assert_clean(crawls: list[Crawl], *, admin: bool = False, payer: bool = False) -> None:
    """No visible internal name in any crawl; together (Classic + Rich) they reach every
    required screen of the role."""
    for crawl in crawls:
        assert crawl.leaks() == [], crawl.leaks()[:20]
        assert len(crawl.texts) > 100
    reached = set().union(*(_covered(crawl.pressed) for crawl in crawls))
    role = ADMIN_REQUIRED if admin else PAYMENT_REQUIRED if payer else SERVICE_REQUIRED
    missing = (COMMON_REQUIRED | role) - reached
    assert not missing, sorted(missing)


def _report(name: str, crawls: list[Crawl]) -> None:
    reached = set().union(*(_covered(c.pressed) for c in crawls))
    if os.environ.get("ISSUE93_CRAWL_REPORT"):
        handlers = sorted(row["handler"] for row in rows() if callback_triggers(row))
        with open(os.environ["ISSUE93_CRAWL_REPORT"], "a", encoding="utf-8") as out:
            out.write(f"## {name}\n")
            out.write(f"presses: {sum(len(c.pressed) for c in crawls)}, ")
            out.write(f"visible strings checked: {sum(len(c.texts) for c in crawls)}\n")
            for crawl in crawls:
                out.write(f"- crawl: {len(crawl.pressed)} presses, queue left {len(crawl.queue)}\n")
            out.write(f"reached: {', '.join(sorted(reached))}\n")
            probed = sorted(set().union(*(crawl.probed for crawl in crawls)))
            out.write(f"typed steps: {', '.join(probed)}\n")
            out.write(f"not reached by valid paths: {', '.join(sorted(set(handlers) - reached))}\n")


def test_unconfigured_installation_renders_no_internal_name_anywhere(
    engine,
    phase_data,
    fsm_storage,
    monkeypatch,
    phase2_owner,
    bootstrap_config,
    setup,
    data,
    no_provider_io,
):
    """Guard OFF: defaults, fallbacks, errors and generated names are clean by themselves."""
    monkeypatch.setattr(services, "REFRESH_WAIT_SECONDS", 0.2)
    monkeypatch.setattr(services, "REFRESH_POLL_SECONDS", 0.05)
    _owner_identity(engine)
    _richer_installation(engine, phase_data, phase2_owner)
    _offer(engine, phase2_owner, "تست آلمان")
    _payments(engine, setup, data)

    async def scenario() -> tuple[list[Crawl], list[Crawl], list[Crawl]]:
        h = Harness(engine, _domain(engine, bootstrap_config, setup))
        customer = await _crawl_modes(h, CUSTOMER)
        payer = await _crawl_modes(h, PAYER)
        owner = await _crawl_modes(h, OWNER)
        return customer, payer, owner

    customer, payer, owner = asyncio.run(scenario())
    _report("unconfigured, guard off", customer + payer + owner)
    _assert_clean(customer)
    _assert_clean(payer, payer=True)
    _assert_clean(owner, admin=True)


def _legacy(engine, phase_data, phase2_owner) -> None:
    """What an older release (or an owner) may have stored: the internal name everywhere."""
    owner = phase_data.owner_admin_id
    texts = {
        "welcome": f"به {INTERNAL} خوش آمدید",
        "dashboard_title": f"داشبورد {INTERNAL}",
        "store_intro": f"خرید از {PERSIAN}",
        "guides_intro": "آموزش Flex OS",
        "referral_intro": f"دوستان خود را به {INTERNAL} دعوت کنید",
        "terms": f"قوانین {INTERNAL}",
        "privacy": f"حریم خصوصی {PERSIAN} وی پی ان",
    }
    settings: dict[str, Any] = {
        "brand": {
            "name": INTERNAL,
            "latin_wordmark": INTERNAL.upper(),
            "description": f"ربات {INTERNAL}",
            "short_description": "",
        },
        "content": ContentConfiguration(texts=texts).model_dump(mode="json"),
        "notifications": NotificationConfiguration(
            templates={"service_ready": {"text": f"{INTERNAL}: {{service}} آماده است"}}
        ).model_dump(mode="json"),
        "support": SupportConfiguration(
            label=f"پشتیبانی {INTERNAL}",
            message=f"تیم {PERSIAN} پاسخ می‌دهد",
            contact_url="https://support.example.test/help",
        ).model_dump(mode="json"),
        "guides": GuideConfiguration(
            platforms=[
                PlatformGuide(
                    platform="android",
                    recommended=GuideApp(
                        name=f"اپ {INTERNAL}",
                        download_url="https://apps.example.test/a",
                        instructions=f"در {INTERNAL} وارد شوید",
                    ),
                )
            ]
        ).model_dump(mode="json"),
    }
    with Session(engine) as s, s.begin():
        for kind, value in settings.items():
            s.add(CustomerConfiguration(kind=kind, settings=value, actor_admin_id=owner))
        s.execute(
            text("UPDATE products SET name = :name WHERE id = :id"),
            {"name": f"{INTERNAL} ماهانه", "id": phase_data.product_id},
        )
        s.execute(
            text("UPDATE product_categories SET name = :name, description = :d WHERE id = :id"),
            {"name": f"پلن‌های {INTERNAL}", "d": f"{PERSIAN}", "id": phase_data.category_id},
        )
        s.merge(
            ServicePresentation(
                subscription_id=phase_data.first_service,
                user_id=phase_data.actor.user_id,
                label=f"تست {INTERNAL}",
                normalized_label=f"تست {INTERNAL}".lower(),
            )
        )
    _offer(engine, phase2_owner, f"تست {INTERNAL}", f"سرویس آزمایشی {INTERNAL}")


def test_regression_legacy_service_card_is_clean_without_the_guard(
    engine, phase_data, fsm_storage, phase2_owner
):
    """Screenshot 3 («تست FlexVPN» on a service screen): fixed at the source, not only by the
    guard. Service list, detail, settings and QR caption show «تست»."""
    _legacy(engine, phase_data, phase2_owner)
    service = pack_uuid(phase_data.first_service)

    async def scenario() -> list[str]:
        h = Harness(engine, phase_data.domain)  # no guard
        for callback in ("menu:services", f"svc:{service}", f"svc-set:{service}", "menu:test"):
            await h.press(CUSTOMER, callback)
        await h.text(CUSTOMER, "/start")
        return [v for c in h.session.calls for v in _visible(c.params)]

    shown = asyncio.run(scenario())
    joined = "\n".join(shown)
    assert "تست" in joined
    assert [v for v in shown if brand_guard.contains_internal(v, strict=True)] == []


def test_legacy_installation_with_the_production_guard_renders_no_internal_name(
    engine,
    phase_data,
    fsm_storage,
    monkeypatch,
    phase2_owner,
    bootstrap_config,
    setup,
    data,
    no_provider_io,
):
    monkeypatch.setattr(services, "REFRESH_WAIT_SECONDS", 0.2)
    monkeypatch.setattr(services, "REFRESH_POLL_SECONDS", 0.05)
    _owner_identity(engine)
    _richer_installation(engine, phase_data, phase2_owner)
    _legacy(engine, phase_data, phase2_owner)
    _payments(engine, setup, data)
    # Typed answers that themselves spell the name: refused or shown with the brand.
    hostile = {"RenameService": f"تست {INTERNAL}", "AdminInput:broadcast": f"خبر {INTERNAL}"}

    async def scenario() -> tuple[list[Crawl], list[Crawl], list[Crawl]]:
        h = Harness(engine, _domain(engine, bootstrap_config, setup))
        install(h.bot, database_brand(engine))
        customer = await _crawl_modes(h, CUSTOMER, hostile)
        payer = await _crawl_modes(h, PAYER, hostile)
        owner = await _crawl_modes(h, OWNER, hostile)
        return customer, payer, owner

    customer, payer, owner = asyncio.run(scenario())
    _report("legacy data, production guard", customer + payer + owner)
    _assert_clean(customer)
    _assert_clean(payer, payer=True)
    _assert_clean(owner, admin=True)
    refused = [v for c in customer for _, v in c.texts if "این نام قابل استفاده نیست" in v]
    assert refused, "the hostile rename step was never exercised"
    with Session(engine) as s:  # the hostile rename was refused, nothing stored it
        labels = s.scalars(select(ServicePresentation.label)).all()
    assert f"تست {INTERNAL}" in labels and labels.count(f"تست {INTERNAL}") == 1


def test_every_handler_error_and_fallback_state_is_clean(engine, phase_data, fsm_storage):
    """Guard OFF: malformed, foreign and stale presses of every registered callback, every
    typed answer after an expired step, unknown commands and messages."""
    from flexvpn.identity import link_telegram_identity

    with Session(engine) as s, s.begin():
        link_telegram_identity(s, telegram_id=STRANGER, username="stranger")
    owned = pack_uuid(phase_data.first_service)

    async def scenario() -> list[str]:
        h = Harness(engine, phase_data.domain)
        for row in rows():
            for trigger in callback_triggers(row) or []:
                if trigger == "(any other callback)":
                    trigger = "unknown:button"
                values = (
                    [trigger]
                    if not trigger.endswith(":")
                    else [
                        trigger + "x",
                        trigger + owned,
                        f"{trigger}{owned}:abcdef",
                        f"{trigger}1",
                    ]
                )
                for callback in values:
                    if len(callback.encode()) <= 64:
                        await h.press(STRANGER, callback)
            if "." in row["trigger"] and row["router"] != "fallback":
                await h.text(CUSTOMER, "500000")
            await h.text(STRANGER, "/cancel")
        for message in ("/unknown", "سلام", "/help", "/start x"):
            await h.text(STRANGER, message)
        return [v for c in h.session.calls for v in _visible(c.params)]

    shown = asyncio.run(scenario())
    assert len(shown) > 400
    assert [v for v in shown if brand_guard.contains_internal(v, strict=True)] == []


def test_maintenance_and_required_channel_gates_are_clean(
    engine, phase_data, fsm_storage, phase2_owner
):
    _legacy(engine, phase_data, phase2_owner)
    owner = phase_data.owner_admin_id
    with Session(engine) as s, s.begin():
        s.add(
            CustomerConfiguration(
                kind="channels",
                settings=ChannelConfiguration(
                    enabled=True,
                    message=f"برای استفاده از {INTERNAL} عضو کانال شوید",
                    channels=[
                        Channel(
                            chat_id=-1001,
                            title=f"کانال {INTERNAL}",
                            join_url="https://t.me/example_news",
                        )
                    ],
                ).model_dump(mode="json"),
                actor_admin_id=owner,
            )
        )

    async def scenario() -> list[str]:
        h = Harness(engine, phase_data.domain)
        install(h.bot, database_brand(engine))
        original = h.session.make_request

        async def left(bot, method, timeout=None):  # the customer left the channel
            if type(method).__name__ == "GetChatMember":
                h.session.calls.append(type("Call", (), {"method": "GetChatMember", "params": {}}))
                return ChatMemberLeft(user=User(id=CUSTOMER, is_bot=False, first_name="c"))
            return await original(bot, method, timeout)

        h.session.make_request = left
        await h.text(CUSTOMER, "/start")
        await h.press(CUSTOMER, "nav:home")
        await h.press(CUSTOMER, "membership:recheck")
        h.session.make_request = original
        with Session(engine) as s, s.begin():
            s.add(
                CustomerConfiguration(
                    kind="maintenance",
                    settings=MaintenanceConfiguration(
                        customer_bot_enabled=False, message=f"{INTERNAL} در حال به‌روزرسانی است"
                    ).model_dump(mode="json"),
                    actor_admin_id=owner,
                )
            )
        await h.text(CUSTOMER, "/start")
        await h.press(CUSTOMER, "menu:buy")
        await h.press(CUSTOMER, "maintenance:recheck")
        return [v for c in h.session.calls for v in _visible(getattr(c, "params", {}))]

    shown = asyncio.run(scenario())
    joined = "\n".join(shown)
    assert "عضو کانال" in joined and "به‌روزرسانی" in joined  # both gates were rendered
    assert [v for v in shown if brand_guard.contains_internal(v, strict=True)] == []
    assert re.search("فروشگاه", joined)  # the neutral label stands where the name was
