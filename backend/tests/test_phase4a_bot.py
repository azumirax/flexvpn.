import asyncio
import re
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import CallbackQuery, Chat, MessageEntity, TelegramObject
from aiogram.types import User as TelegramUser
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_subscriptions import activate, observe
from test_subscriptions import seed as subscription_seed

from flexvpn import refunds, test_offers
from flexvpn.access import PermissionDenied
from flexvpn.bot_appearance import (
    DEFAULT_EMOJIS,
    EffectiveEmoji,
    effective,
    extract_custom_emoji_id,
    reset_mapping,
    set_master,
    update_mapping,
)
from flexvpn.customer_controls import (
    GuideApp,
    GuideConfiguration,
    PlatformGuide,
    SupportConfiguration,
    save_configuration,
)
from flexvpn.identity import VerifiedCustomerPrincipal, link_telegram_identity
from flexvpn.models import (
    Admin,
    Installation,
    Product,
    ProductProviderMapping,
    ProviderBinding,
    ProviderOperation,
    SemanticEmoji,
    ServicePresentation,
    TelegramIdentity,
    User,
)
from flexvpn.provisioning import bind_operation
from flexvpn.service_labels import LabelProposal, normalize_label
from flexvpn.telegram_bot import domain as bot_domain_module
from flexvpn.telegram_bot.callbacks import callback, pack_uuid, unpack_uuid
from flexvpn.telegram_bot.dashboard import DashboardStats, render_png, render_preview_svg
from flexvpn.telegram_bot.domain import BotDomain, DashboardView, RenameResult
from flexvpn.telegram_bot.middleware import NavigationStateMiddleware, TrustedIdentityMiddleware
from flexvpn.telegram_bot.navigation import Navigation, labels
from flexvpn.telegram_bot.routers import admin_emoji, common, customer, services, start
from flexvpn.telegram_bot.routers.common import (
    MAIN_MENU_EMOJI_KEYS,
    main_menu_rows,
    more_menu_rows,
)


@dataclass(frozen=True)
class PhaseData:
    actor: VerifiedCustomerPrincipal
    owner_actor: VerifiedCustomerPrincipal
    owner_admin_id: UUID
    product_id: UUID
    category_id: UUID
    first_service: UUID
    second_service: UUID
    first_provider_username: str
    domain: BotDomain
    seed: object = None


@pytest.fixture
def phase_data(engine, phase2_owner, bootstrap_config):
    with Session(engine) as session, session.begin():
        seed = subscription_seed(session, phase2_owner)
        session.add(
            TelegramIdentity(
                telegram_id=700000001,
                user_id=seed.user,
                username="phase_user",
                username_verified_at=session.scalar(
                    select(User.created_at).where(User.id == seed.user)
                ),
            )
        )
        first = activate(session, seed)
        first_operation = session.scalar(
            select(ProviderOperation).where(ProviderOperation.subscription_id == first.id)
        )
        assert first_operation is not None
        first_binding = bind_operation(session, first_operation)
        observe(session, seed, first, ref="phase4:first")
        second = activate(session, seed)
        second_operation = session.scalar(
            select(ProviderOperation).where(ProviderOperation.subscription_id == second.id)
        )
        assert second_operation is not None
        bind_operation(session, second_operation)
        observe(session, seed, second, ref="phase4:second")
        product = session.get(Product, seed.product)
        installation = session.get(Installation, 1)
        assert product is not None and installation is not None
        owner = session.get(Admin, installation.owner_admin_id)
        assert owner is not None
        session.add_all(
            SemanticEmoji(
                semantic_key=key,
                unicode_fallback=fallback,
                description=description,
                display_order=index,
            )
            for index, (key, (fallback, description)) in enumerate(DEFAULT_EMOJIS.items())
        )
        result = PhaseData(
            VerifiedCustomerPrincipal(seed.user),
            VerifiedCustomerPrincipal(owner.user_id),
            owner.id,
            product.id,
            product.category_id,
            first.id,
            second.id,
            first_binding.username,
            BotDomain(engine, bootstrap_config),
            seed,
        )
    return result


def test_first_start_then_dashboard(phase_data):
    assert phase_data.domain.onboarding(phase_data.actor, None)
    assert not phase_data.domain.onboarding(phase_data.actor, None)


def test_navigation_policy():
    assert labels(Navigation(0)) == []
    assert labels(Navigation(1, "parent")) == [("بازگشت", "parent")]
    assert labels(Navigation(2, "parent")) == [
        ("بازگشت", "parent"),
        ("خانه", "nav:home"),
    ]


def test_dynamic_main_menu_labels_conditional_test_and_admin_entry():
    """Stage 5.5 (#86): Home is fixed and always offers the free test; the secondary entries
    and the management entry moved to «امکانات بیشتر»."""
    emoji = {
        key: EffectiveEmoji(key, DEFAULT_EMOJIS[key][0], None, None, None, True)
        for key in MAIN_MENU_EMOJI_KEYS
    }
    for available in (False, True):
        home = main_menu_rows(
            DashboardView(DashboardStats(0, 0, 0), test_available=available, emoji_admin=False),
            emoji,
        )
        labels = [button.text for row in home for button in row]
        for expected in ("خرید سرویس", "سرویس‌ها", "کیف پول", "تست رایگان", "سفارش‌ها"):
            assert any(label.endswith(expected) for label in labels)
        assert any(label.endswith("پشتیبانی") for label in labels)
        assert any(label.endswith("امکانات بیشتر") for label in labels)
        assert all(row and len(row) <= 2 for row in home)
    ordinary = more_menu_rows(
        DashboardView(DashboardStats(0, 0, 0), test_available=False, emoji_admin=False), emoji
    )
    more_labels = [button.text for row in ordinary for button in row]
    for expected in ("حساب کاربری", "زیرمجموعه‌ها", "آموزش اتصال"):
        assert any(label.endswith(expected) for label in more_labels)
    assert not any(label.endswith("مدیریت ایموجی‌ها") for label in more_labels)
    privileged = more_menu_rows(
        DashboardView(DashboardStats(0, 0, 0), test_available=True, emoji_admin=True), emoji
    )
    privileged_labels = [button.text for row in privileged for button in row]
    assert any(label.endswith("مدیریت ایموجی‌ها") for label in privileged_labels)


def test_membership_checkpoint_rechecks_current_state(monkeypatch):
    outcomes = iter(("member", "not_member"))
    gates: list[object] = []

    async def verify(*_args, **_kwargs):
        return next(outcomes)

    async def gate(event, *_args, **_kwargs):
        gates.append(event)

    monkeypatch.setattr(common, "check_telegram_membership", verify)
    monkeypatch.setattr(common, "show_membership_gate", gate)
    event = object()
    domain = type("Domain", (), {"engine": object()})()
    assert asyncio.run(common.ensure_current_membership(event, object(), domain, object()))
    assert not asyncio.run(common.ensure_current_membership(event, object(), domain, object()))
    assert gates == [event]


def test_callback_ids_are_bounded_and_malformed_rejected():
    value = uuid4()
    product_id = uuid4()
    packed = pack_uuid(value)
    assert unpack_uuid(packed) == value
    assert len(callback("renew-plan", value, product_id).encode()) <= 64
    with pytest.raises(ValueError):
        unpack_uuid("not-a-server-id")


def test_payment_handoff_is_scoped_to_one_order(monkeypatch, bootstrap_config):
    order_id = uuid4()
    actor = VerifiedCustomerPrincipal(uuid4())

    async def fund(engine, principal, selected_order, **kwargs):
        assert engine is sentinel
        assert principal == actor and selected_order == order_id
        # Phase 6: the funding choice (default combined, wallet allowed) is part of the key.
        assert kwargs["key"] == f"telegram-pay:{order_id}:combined:1"
        return SimpleNamespace(status="reserved", funding=None)

    async def attempt(engine, principal, selected_order, **kwargs):
        assert engine is sentinel
        assert principal == actor and selected_order == order_id
        assert kwargs["key"] == f"telegram-attempt:{order_id}"
        return SimpleNamespace(public_token="opaque-order-session")

    sentinel = object()
    monkeypatch.setattr(bot_domain_module.paid_checkout, "fund_order", fund)
    monkeypatch.setattr(bot_domain_module.paid_checkout, "create_bank_attempt", attempt)
    monkeypatch.setattr(
        BotDomain, "_attempt_key", lambda self, actor, order: f"telegram-attempt:{order}"
    )
    monkeypatch.setattr(
        bot_domain_module.orders,
        "read_order",
        lambda session, principal, selected: SimpleNamespace(status="pending"),
    )
    handoff = asyncio.run(BotDomain(sentinel, bootstrap_config).payment_handoff(actor, order_id))
    assert handoff.order_id == order_id and not handoff.paid
    assert handoff.url == "https://pay.example.test/?checkout=opaque-order-session"


def test_dashboard_real_active_count_and_services(phase_data):
    phase_data.domain.onboarding(phase_data.actor, None)
    dashboard = phase_data.domain.dashboard(phase_data.actor)
    assert dashboard.stats.active_services == 2
    assert dashboard.stats.wallet_rial == 0 and dashboard.stats.referrals == 0
    services = phase_data.domain.services(phase_data.actor)
    assert len(services) == 2
    assert len({service.label for service in services}) == 2


def test_dashboard_preview_is_deterministic():
    png = render_png(DashboardStats(12_500_000, 3, 12))
    assert png.startswith(b"\x89PNG") and len(png) > 1000
    assert png == render_png(DashboardStats(12_500_000, 3, 12))
    svg = render_preview_svg(DashboardStats(12_500_000, 3, 12))
    # Issue #93: the historical sketch never names the internal project (neutral title).
    assert "داشبورد نمونه<" in svg and "#F5F9FC" in svg
    artifact = Path(__file__).parents[2] / "docs" / "phase4a_dashboard_preview.svg"
    assert artifact.read_text(encoding="utf-8").strip() == svg.strip()


def test_service_label_conflict_confirmation_release_and_provider_identity(phase_data, engine):
    first = phase_data.domain.propose_service_label(
        phase_data.actor, phase_data.first_service, "  خانه  "
    )
    assert first.proposed == "خانه" and not first.adjusted
    phase_data.domain.confirm_service_label(phase_data.actor, first.id)
    second = phase_data.domain.propose_service_label(
        phase_data.actor, phase_data.second_service, "خانه"
    )
    assert second.adjusted and second.proposed == "خانه-2"
    phase_data.domain.confirm_service_label(phase_data.actor, second.id)
    assert normalize_label("  NaMe  ")[1] == "name"
    assert normalize_label("خونه 👨‍👩‍👧")[0] == "خونه 👨‍👩‍👧"
    with Session(engine) as session, session.begin():
        binding = session.get(ProviderBinding, phase_data.first_service)
        assert binding is not None
        assert binding.username == phase_data.first_provider_username
        # The panel username (8 random characters for new accounts) is not the label.
        assert re.fullmatch(r"[a-z0-9]{8}", binding.username)
        refunds.voluntarily_delete(session, phase_data.actor, phase_data.first_service)
    with Session(engine) as session:
        released = session.get(ServicePresentation, phase_data.first_service)
        assert released is not None and released.released_at is not None
        binding = session.get(ProviderBinding, phase_data.first_service)
        assert binding is not None and binding.username == phase_data.first_provider_username


def test_catalog_order_status_renewal_auto_renew_and_gift_purchase(phase_data, engine):
    categories = phase_data.domain.categories(phase_data.actor)
    assert [item.id for item in categories] == [phase_data.category_id]
    plans = phase_data.domain.plans(phase_data.actor, phase_data.category_id)
    assert [item.id for item in plans] == [phase_data.product_id]
    order = phase_data.domain.create_order(
        phase_data.actor, phase_data.product_id, key="phase4-order"
    )
    assert order.status == "pending"
    assert (
        phase_data.domain.payment_status(phase_data.actor, order.id)
        == "پرداخت هنوز تأیید نشده است."
    )
    preview = phase_data.domain.renewal_preview(
        phase_data.actor, phase_data.first_service, phase_data.product_id
    )
    assert phase_data.domain.renewal_durations(phase_data.actor, phase_data.first_service) == [
        preview.plan.duration_days
    ]
    assert [
        item.id
        for item in phase_data.domain.renewal_plans(
            phase_data.actor,
            phase_data.first_service,
            preview.plan.duration_days,
        )
    ] == [phase_data.product_id]
    assert preview.resulting_bytes == preview.remaining_bytes + preview.plan.traffic_bytes
    auto = phase_data.domain.auto_renew(phase_data.actor, phase_data.first_service)
    assert not auto.service.auto_renew_enabled
    enabled = phase_data.domain.set_auto_renew(phase_data.actor, phase_data.first_service, True)
    assert enabled.auto_renew_enabled
    with Session(engine) as session, session.begin():
        recipient = link_telegram_identity(session, telegram_id=700000099, username="gift_target")
        recipient_user_id = recipient.user_id
    resolved = phase_data.domain.resolve_gift(phase_data.actor, "@gift_target")
    assert resolved.beneficiary_user_id == recipient_user_id
    gift = phase_data.domain.create_gift_order(
        phase_data.actor,
        "700000099",
        phase_data.product_id,
        key="phase4-gift",
    )
    assert gift.recipient.telegram_id == 700000099 and gift.kind == "purchase"


def test_services_page_orders_clamps_and_excludes_deleted_and_foreign(phase_data, engine):
    from flexvpn.models import Subscription, SubscriptionRestriction
    from flexvpn.telegram_bot.domain import SERVICE_PAGE_SIZE

    single = phase_data.domain.services_page(phase_data.actor, 0)
    assert (single.page, single.pages, len(single.items)) == (0, 1, 2)
    with Session(engine) as session, session.begin():
        for _ in range(SERVICE_PAGE_SIZE + 3):
            activate(session, phase_data.seed)
    everything = [item.id for item in phase_data.domain.services(phase_data.actor)]
    assert len(everything) == SERVICE_PAGE_SIZE + 5
    first = phase_data.domain.services_page(phase_data.actor, 0)
    last = phase_data.domain.services_page(phase_data.actor, 1)
    assert (first.pages, last.pages) == (2, 2)
    assert len(first.items) == SERVICE_PAGE_SIZE and len(last.items) == 5
    assert [item.id for item in first.items + last.items] == everything  # Order is unchanged.
    # Stale or tampered pages clamp instead of failing.
    assert phase_data.domain.services_page(phase_data.actor, 99).page == 1
    assert phase_data.domain.services_page(phase_data.actor, -4).page == 0
    # The detail screen's Back lands on the page that holds the service.
    assert phase_data.domain.service_page_index(phase_data.actor, everything[0]) == 0
    assert phase_data.domain.service_page_index(phase_data.actor, everything[-1]) == 1
    # A service deleted after the page was rendered disappears and the last page shrinks.
    with Session(engine) as session, session.begin():
        for sub_id in everything[SERVICE_PAGE_SIZE - 1 : -1]:
            session.add(SubscriptionRestriction(subscription_id=sub_id, reason="VOLUNTARY_DELETE"))
    shrunk = phase_data.domain.services_page(phase_data.actor, 1)
    assert (shrunk.page, shrunk.pages) == (0, 1)
    assert [item.id for item in shrunk.items] == everything[: SERVICE_PAGE_SIZE - 1] + [
        everything[-1]
    ]
    # Another customer never sees these services, and cannot locate them by page.
    with Session(engine) as session, session.begin():
        stranger = link_telegram_identity(session, telegram_id=700000555, username="stranger")
        stranger_actor = VerifiedCustomerPrincipal(stranger.user_id)
        owned = session.get(Subscription, everything[0])
        assert owned is not None and owned.user_id != stranger.user_id
    empty = phase_data.domain.services_page(stranger_actor, 0)
    assert (empty.items, empty.page, empty.pages) == ([], 0, 1)
    assert phase_data.domain.service_page_index(stranger_actor, everything[0]) == 0


def test_order_intent_keys_replay_taps_but_separate_confirmations(phase_data):
    first = phase_data.domain.create_order(
        phase_data.actor, phase_data.product_id, key="telegram-order:p:aaaaaa"
    )
    replay = phase_data.domain.create_order(
        phase_data.actor, phase_data.product_id, key="telegram-order:p:aaaaaa"
    )
    later = phase_data.domain.create_order(
        phase_data.actor, phase_data.product_id, key="telegram-order:p:bbbbbb"
    )
    assert replay.id == first.id and later.id != first.id


def test_testoffer_conditional_and_stale_disable(phase_data, engine, phase2_owner):
    with Session(engine) as session, session.begin():
        mapping = session.scalar(
            select(ProductProviderMapping)
            .where(ProductProviderMapping.profile_id.is_not(None))
            .limit(1)
        )
        assert mapping is not None and mapping.profile_id is not None
        offer = test_offers.create_offer(
            session,
            phase2_owner.principal,
            test_offers.CreateOfferInput(
                terms=test_offers.TermsInput(
                    display_name="تست امن",
                    profile_id=mapping.profile_id,
                    traffic_bytes=1_000_000_000,
                    duration_seconds=86400,
                )
            ),
        )
        offer_id = offer.id
    assert [item.id for item in phase_data.domain.test_offer_views(phase_data.actor)] == [offer_id]
    with Session(engine) as session, session.begin():
        test_offers.manage_offer(
            session,
            phase2_owner.principal,
            offer_id,
            test_offers.OfferInput(enabled=False),
        )
    assert not phase_data.domain.test_offer_views(phase_data.actor)
    with pytest.raises(ValueError, match="unavailable"):
        phase_data.domain.claim_test_offer(phase_data.actor, offer_id)


def test_wallet_account_referral_guides_support_and_admin_visibility(
    phase_data, engine, phase2_owner
):
    support = SupportConfiguration(
        label="پشتیبانی فروشگاه",
        message="برای شارژ حساب پیام بدهید.",
        contact_url="https://t.me/flexvpn_support",
    )
    guides = GuideConfiguration(
        platforms=[
            PlatformGuide(
                platform="android",
                recommended=GuideApp(
                    name="v2rayNG",
                    download_url="https://example.test/android",
                    instructions="برنامه را نصب و لینک را وارد کنید.",
                ),
            )
        ]
    )
    with Session(engine) as session, session.begin():
        save_configuration(session, phase2_owner.principal, key="phase4-support", data=support)
        save_configuration(session, phase2_owner.principal, key="phase4-guides", data=guides)
    cash, promotional, loaded_support = phase_data.domain.wallet(phase_data.actor)
    assert cash == promotional == 0
    assert str(loaded_support.contact_url) == "https://t.me/flexvpn_support"
    account = phase_data.domain.account(phase_data.actor)
    assert account.telegram_id == 700000001 and account.username == "phase_user"
    referral = phase_data.domain.referral(phase_data.actor)
    assert referral.count == 0 and referral.earned_rial == 0 and referral.invite_token
    assert [item.platform for item in phase_data.domain.guides(phase_data.actor).platforms] == [
        "android"
    ]
    assert phase_data.domain.support(phase_data.actor).label == "پشتیبانی فروشگاه"
    assert not phase_data.domain.dashboard(phase_data.actor).emoji_admin
    assert phase_data.domain.dashboard(phase_data.owner_actor).emoji_admin


def test_custom_emoji_entity_extraction():
    entity = MessageEntity(
        type="custom_emoji", offset=0, length=2, custom_emoji_id="1234567890123456789"
    )
    assert extract_custom_emoji_id([entity]) == "1234567890123456789"
    with pytest.raises(ValueError):
        extract_custom_emoji_id([])


def test_emoji_permission_fallback_master_and_durable_mapping(phase_data, engine):
    with Session(engine) as session, session.begin():
        update_mapping(
            session,
            phase_data.owner_admin_id,
            "wallet",
            custom_emoji_id="1234567890123456789",
        )
        assert effective(session, "wallet").message_custom_emoji_id is None
        set_master(session, phase_data.owner_admin_id, enabled=True)
        assert effective(session, "wallet").message_custom_emoji_id == "1234567890123456789"
    with Session(engine) as session:
        assert effective(session, "wallet").custom_emoji_id == "1234567890123456789"
    with Session(engine) as session, session.begin():
        reset_mapping(session, phase_data.owner_admin_id, "wallet")
        assert effective(session, "wallet").custom_emoji_id is None
        stranger = User()
        session.add(stranger)
        session.flush()
        denied = Admin(user_id=stranger.id)
        session.add(denied)
        session.flush()
        with pytest.raises(PermissionDenied):
            update_mapping(
                session,
                denied.id,
                "wallet",
                custom_emoji_id="1234567890123456789",
            )
    with Session(engine) as session:
        assert (
            session.scalar(
                select(SemanticEmoji.custom_emoji_id).where(SemanticEmoji.semantic_key == "wallet")
            )
            is None
        )


def test_trusted_private_identity_ingress_rejects_bot_and_non_private(phase_data, engine):
    middleware = TrustedIdentityMiddleware(engine)
    handler = AsyncMock(return_value="accepted")

    async def exercise():
        base = TelegramUser(
            id=700000001,
            is_bot=False,
            first_name="کاربر",
            username="phase_user",
        )
        private = Chat(id=700000001, type="private")
        data = {"event_from_user": base, "event_chat": private}
        assert await middleware(handler, TelegramObject(), data) == "accepted"
        assert data["customer"] == phase_data.actor

        bot = base.model_copy(update={"is_bot": True})
        assert (
            await middleware(
                handler,
                TelegramObject(),
                {"event_from_user": bot, "event_chat": private},
            )
            is None
        )
        group = Chat(id=-1001, type="group")
        assert (
            await middleware(
                handler,
                TelegramObject(),
                {"event_from_user": base, "event_chat": group},
            )
            is None
        )

    asyncio.run(exercise())
    handler.assert_awaited_once()


def test_start_first_then_later_and_membership_gate_events(monkeypatch, phase_data):
    membership = AsyncMock(side_effect=[True, True, False, False])
    dashboard = AsyncMock()
    monkeypatch.setattr(start, "ensure_current_membership", membership)
    monkeypatch.setattr(start, "show_dashboard", dashboard)
    domain = SimpleNamespace(onboarding=MagicMock(side_effect=[True, False]))
    message = SimpleNamespace(text="/start")

    async def exercise():
        await start.command_start(message, object(), phase_data.actor, domain)
        await start.command_start(message, object(), phase_data.actor, domain)
        await start.command_start(message, object(), phase_data.actor, domain)

    asyncio.run(exercise())
    assert [call.kwargs["first"] for call in dashboard.await_args_list] == [True, False]
    assert domain.onboarding.call_count == 2

    stale_callback = SimpleNamespace()
    asyncio.run(start.membership_recheck(stale_callback, object(), phase_data.actor, domain))
    assert domain.onboarding.call_count == 2


def test_membership_adapter_success_nonmember_and_error_fail_closed(monkeypatch, phase_data):
    gate = AsyncMock()
    unavailable = AsyncMock()
    verifier = AsyncMock(side_effect=["member", "not_member", "unavailable"])
    monkeypatch.setattr(common, "check_telegram_membership", verifier)
    monkeypatch.setattr(common, "show_membership_gate", gate)
    monkeypatch.setattr(common, "show_membership_unavailable", unavailable)

    async def exercise():
        assert await common.ensure_current_membership(
            SimpleNamespace(), object(), phase_data.domain, phase_data.actor
        )
        assert not await common.ensure_current_membership(
            SimpleNamespace(), object(), phase_data.domain, phase_data.actor
        )
        # Transport errors fail closed, but as "try again", never as "join the channel" (#95).
        assert not await common.ensure_current_membership(
            SimpleNamespace(), object(), phase_data.domain, phase_data.actor
        )

    asyncio.run(exercise())
    assert gate.await_count == 1 and unavailable.await_count == 1


def test_stale_test_offer_and_membership_actions_do_not_mutate(monkeypatch, phase_data):
    callback = SimpleNamespace(
        data=f"test-claim:{pack_uuid(uuid4())}",
        answer=AsyncMock(),
    )
    gated_domain = SimpleNamespace(claim_test_offer=MagicMock())
    monkeypatch.setattr(customer, "ensure_current_membership", AsyncMock(return_value=False))
    asyncio.run(customer.test_offer_claim(callback, object(), phase_data.actor, gated_domain))
    gated_domain.claim_test_offer.assert_not_called()

    # The domain re-checks availability inside the claim transaction and refuses stale offers.
    stale_domain = SimpleNamespace(claim_test_offer=MagicMock(side_effect=ValueError))
    monkeypatch.setattr(customer, "ensure_current_membership", AsyncMock(return_value=True))
    asyncio.run(customer.test_offer_claim(callback, object(), phase_data.actor, stale_domain))
    callback.answer.assert_awaited_with("این تست دیگر در دسترس نیست.", show_alert=True)


def test_navigation_home_clears_active_fsm_state():
    storage = MemoryStorage()
    state = FSMContext(storage=storage, key=StorageKey(bot_id=1, chat_id=2, user_id=2))
    middleware = NavigationStateMiddleware()
    handled = AsyncMock(return_value="done")

    async def exercise():
        await state.set_state("flow:waiting")
        result = await middleware(handled, SimpleNamespace(data="nav:home"), {"state": state})
        assert result == "done"
        assert await state.get_state() is None
        await storage.close()

    asyncio.run(exercise())


def test_services_compact_list_detail_and_label_confirmation(monkeypatch, phase_data):
    first = phase_data.domain.services(phase_data.actor)[0]
    second = phase_data.domain.services(phase_data.actor)[1]
    rendered = AsyncMock()
    monkeypatch.setattr(services, "edit_or_send", rendered)
    callback = SimpleNamespace(data="menu:services", answer=AsyncMock())
    domain = SimpleNamespace(
        services_page=MagicMock(
            return_value=SimpleNamespace(items=[first, second], page=0, pages=1)
        ),
        service_detail=MagicMock(return_value=(first, 0)),
        propose_service_label=MagicMock(
            return_value=LabelProposal(uuid4(), "خانه", "خانه-2", True)
        ),
        confirm_service_label=MagicMock(return_value=RenameResult(first, first.label, False)),
    )

    async def exercise():
        await services.services_list(callback, phase_data.actor, domain)
        markup = rendered.await_args.args[2]
        assert len(markup.inline_keyboard) == 3
        callback.data = f"svc:{pack_uuid(first.id)}"
        await services.service_detail(callback, phase_data.actor, domain)

        callback.data = "svc:malformed"
        callback.answer = AsyncMock()
        await services.service_detail(callback, phase_data.actor, domain)
        callback.answer.assert_awaited_with("این سرویس دیگر در دسترس نیست.", show_alert=True)

        state = AsyncMock()
        state.get_data.return_value = {"label_subscription": pack_uuid(first.id)}
        message = SimpleNamespace(text="خانه", answer=AsyncMock())
        await services.label_proposal(message, phase_data.actor, domain, state)
        assert "خانه-2" in rendered.await_args.args[1]

        callback.data = f"label-ok:{pack_uuid(uuid4())}"
        await services.label_confirm(callback, phase_data.actor, domain, state)
        state.clear.assert_awaited_once()

    asyncio.run(exercise())
    assert domain.service_detail.call_count == 2


def test_emoji_management_event_rechecks_authorization(monkeypatch, phase_data):
    callback = MagicMock(spec=CallbackQuery)
    callback.answer = AsyncMock()
    denied = SimpleNamespace(admin_id=MagicMock(return_value=None))
    rendered = AsyncMock()
    monkeypatch.setattr(admin_emoji, "edit_or_send", rendered)
    asyncio.run(admin_emoji.emoji_menu(callback, phase_data.actor, denied))
    callback.answer.assert_awaited_with("دسترسی ندارید.", show_alert=True)
    rendered.assert_not_awaited()

    allowed = SimpleNamespace(admin_id=MagicMock(return_value=phase_data.owner_admin_id))
    monkeypatch.setattr(
        admin_emoji,
        "_menu_data",
        MagicMock(return_value=(False, [("wallet", "💰", "کیف پول")])),
    )
    asyncio.run(admin_emoji.emoji_menu(callback, phase_data.owner_actor, allowed))
    rendered.assert_awaited_once()
