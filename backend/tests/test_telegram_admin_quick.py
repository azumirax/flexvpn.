# ruff: noqa: F811
"""Telegram Admin quick operations: real authorization boundaries and financial/service effects.

Domain tests use real PostgreSQL transactions and disposable fixtures; handler tests use a real
aiogram MemoryStorage FSM with fake Telegram events. Nothing contacts Telegram or a provider.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session
from test_orders_wallet import data  # noqa: F401
from test_payments import setup, submit  # noqa: F401
from test_sms_settlement import new_attempt, sms_setup  # noqa: F401

from flexvpn import inventory
from flexvpn.access import PermissionCode as P
from flexvpn.access import PermissionDenied, Scope
from flexvpn.admin_sessions import AuthenticationRequired
from flexvpn.identity import VerifiedCustomerPrincipal, link_telegram_identity
from flexvpn.models import (
    AcceptedPayment,
    Admin,
    AdminAuditLog,
    AdminRole,
    CustomerAssignment,
    CustomerBlock,
    CustomerControlEvent,
    JournalEntry,
    ManualService,
    OutboxEvent,
    PaymentAttempt,
    PaymentReview,
    ProductInventory,
    ProviderOperation,
    Role,
    RolePermission,
    ServiceOrder,
    Subscription,
    User,
    WalletHold,
)
from flexvpn.payment_matching import reevaluate_attempt
from flexvpn.payment_review import DecisionInput
from flexvpn.telegram_bot.admin_quick import QuickAccess
from flexvpn.telegram_bot.callbacks import pack_uuid
from flexvpn.telegram_bot.domain import BotDomain, CheckoutOfferView
from flexvpn.telegram_bot.middleware import NavigationStateMiddleware, TrustedIdentityMiddleware
from flexvpn.telegram_bot.routers import admin_quick as quick
from flexvpn.telegram_bot.routers import commerce

pytestmark = pytest.mark.integration


def tg_admin(engine, telegram_id, grants, *, username=None):
    """A verified Telegram account that is an admin holding exactly `grants`."""
    with Session(engine) as session, session.begin():
        identity = link_telegram_identity(session, telegram_id=telegram_id, username=username)
        admin = Admin(user_id=identity.user_id)
        role = Role(name=f"quick-{uuid4()}")
        session.add_all([admin, role])
        session.flush()
        session.add(AdminRole(admin_id=admin.id, role_id=role.id))
        session.add_all(
            RolePermission(role_id=role.id, permission_key=code.value, scope=scope)
            for code, scope in grants
        )
        return VerifiedCustomerPrincipal(identity.user_id), admin.id, role.id


def customer(engine, telegram_id, username=None):
    with Session(engine) as session, session.begin():
        user = link_telegram_identity(session, telegram_id=telegram_id, username=username).user_id
        return VerifiedCustomerPrincipal(user)


def owner_principal(engine, bootstrap_config):
    with Session(engine) as session:
        from flexvpn.models import TelegramIdentity

        user = session.scalar(
            select(TelegramIdentity.user_id).where(
                TelegramIdentity.telegram_id == bootstrap_config.owner_telegram_id
            )
        )
        return VerifiedCustomerPrincipal(user)


def counts(engine):
    with Session(engine) as s:
        return tuple(
            s.scalar(select(func.count()).select_from(model))
            for model in (ServiceOrder, WalletHold, JournalEntry, AcceptedPayment)
        )


@pytest.fixture
def domain(engine, bootstrap_config, phase2_owner):
    return BotDomain(engine, bootstrap_config)


# ------------------------------------------------------------------ free manual services


def test_free_service_self_and_other_without_any_financial_effect(engine, data, domain):
    actor, admin_id, _ = tg_admin(engine, 300_001, [(P.SUBSCRIPTIONS_MANUAL_FREE, "global")])
    before = counts(engine)
    other = domain.find_customer(actor, 111, "free")
    assert other.user_id == data.actor.user_id
    preview = domain.free_preview(actor, data.product_id, actor.user_id)
    assert preview.is_self and preview.traffic_bytes > 0
    own = domain.create_free_service(
        actor, data.product_id, actor.user_id, reason="هدیهٔ مدیریت", key="tg:self"
    )
    # A double tap replays the same idempotency key and never creates a second service.
    assert (
        domain.create_free_service(
            actor, data.product_id, actor.user_id, reason="هدیهٔ مدیریت", key="tg:self"
        )
        == own
    )
    theirs = domain.create_free_service(
        actor, data.product_id, other.user_id, reason="جبران مشکل سرویس", key="tg:other"
    )
    assert counts(engine) == before  # no order, hold, journal entry or accepted payment
    with Session(engine) as s:
        manual = {m.subscription_id: m for m in s.scalars(select(ManualService))}
        assert set(manual) == {own, theirs}
        assert manual[theirs].reason == "جبران مشکل سرویس"
        assert {m.actor_admin_id for m in manual.values()} == {admin_id}
        assert s.get(Subscription, own).user_id == actor.user_id
        assert s.get(Subscription, theirs).user_id == other.user_id
        assert {s.get(Subscription, own).state, s.get(Subscription, theirs).state} == {
            "provisioning"
        }
        audits = s.scalar(
            select(func.count())
            .select_from(AdminAuditLog)
            .where(
                AdminAuditLog.action == "subscription.manual_created",
                AdminAuditLog.actor_admin_id == admin_id,
            )
        )
        assert audits == 2
        queued = s.scalar(
            select(func.count())
            .select_from(OutboxEvent)
            .where(OutboxEvent.event_type == "provider.execute")
        )
        assert queued == 2
    status = domain.manual_status(actor, theirs)
    assert (status.state, status.operation_status) == ("provisioning", "pending")


def test_free_service_consumes_finite_stock_and_stops_when_sold_out(
    engine, data, domain, phase2_owner
):
    actor, *_ = tg_admin(engine, 300_002, [(P.SUBSCRIPTIONS_MANUAL_FREE, "global")])
    with Session(engine) as s, s.begin():
        inventory.configure(
            s,
            phase2_owner.principal,
            data.product_id,
            key="stock",
            data=inventory.InventoryInput(enabled=True, add_units=1),
        )
    domain.create_free_service(actor, data.product_id, actor.user_id, reason="تست", key="a")
    with Session(engine) as s:
        stock = s.get(ProductInventory, data.product_id)
        assert (stock.available, stock.reserved) == (0, 1)
    assert domain.free_preview(actor, data.product_id, actor.user_id).stock.available == 0
    with pytest.raises(inventory.SoldOut):
        domain.create_free_service(actor, data.product_id, actor.user_id, reason="تست", key="b")
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(ManualService)) == 1


def test_manual_free_is_a_dedicated_permission(engine, data, domain, bootstrap_config):
    manager, *_ = tg_admin(
        engine, 300_003, [(P.SUBSCRIPTIONS_MANAGE, "global"), (P.USERS_READ, "global")]
    )
    with pytest.raises(PermissionDenied):
        domain.create_free_service(
            manager, data.product_id, manager.user_id, reason="x", key="deny"
        )
    with pytest.raises(PermissionDenied):
        domain.find_customer(manager, 111, "free")
    access = domain.quick_access(manager)
    assert access is not None and not access.has(P.SUBSCRIPTIONS_MANUAL_FREE)
    # An ordinary customer is not an admin at all.
    with pytest.raises(AuthenticationRequired):
        domain.create_free_service(
            data.actor, data.product_id, data.actor.user_id, reason="x", key="c"
        )
    assert domain.quick_access(data.actor) is None
    # The installed owner holds every permission, including this one.
    owner = owner_principal(engine, bootstrap_config)
    assert domain.create_free_service(owner, data.product_id, owner.user_id, reason="x", key="o")
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(ManualService)) == 1


def test_own_scope_covers_self_and_assigned_customers_only(engine, data, domain):
    actor, admin_id, _ = tg_admin(engine, 300_004, [(P.SUBSCRIPTIONS_MANUAL_FREE, "own")])
    stranger = customer(engine, 300_104)
    with Session(engine) as s, s.begin():
        s.add(
            CustomerAssignment(
                user_id=data.actor.user_id, admin_id=admin_id, assigned_by_admin_id=admin_id
            )
        )
    assert domain.create_free_service(actor, data.product_id, actor.user_id, reason="x", key="s")
    assert domain.find_customer(actor, 111, "free").user_id == data.actor.user_id
    assert domain.create_free_service(
        actor, data.product_id, data.actor.user_id, reason="x", key="a"
    )
    # Out-of-scope and unknown customers are indistinguishable.
    for telegram_id in (300_104, 999_999_999):
        with pytest.raises(LookupError):
            domain.find_customer(actor, telegram_id, "free")
    with pytest.raises(LookupError):
        domain.create_free_service(actor, data.product_id, stranger.user_id, reason="x", key="u")


def test_revocation_deactivation_and_block_take_effect_immediately(engine, data, domain):
    actor, admin_id, role_id = tg_admin(
        engine, 300_005, [(P.SUBSCRIPTIONS_MANUAL_FREE, "global"), (P.USERS_READ, "global")]
    )
    assert domain.customer_card(actor, data.actor.user_id).identity.telegram_id == 111
    with Session(engine) as s, s.begin():
        s.execute(
            delete(RolePermission).where(
                RolePermission.role_id == role_id,
                RolePermission.permission_key == P.SUBSCRIPTIONS_MANUAL_FREE.value,
            )
        )
    with pytest.raises(PermissionDenied):
        domain.create_free_service(actor, data.product_id, actor.user_id, reason="x", key="r")
    assert "free" not in domain.customer_card(actor, data.actor.user_id).actions
    with Session(engine) as s, s.begin():
        s.execute(update(Admin).where(Admin.id == admin_id).values(is_active=False))
    with pytest.raises(AuthenticationRequired):
        domain.customer_card(actor, data.actor.user_id)
    assert domain.quick_access(actor) is None
    with Session(engine) as s, s.begin():
        s.execute(update(Admin).where(Admin.id == admin_id).values(is_active=True))
        event = CustomerControlEvent(
            user_id=actor.user_id, actor_admin_id=admin_id, action="block", reason="t", details={}
        )
        s.add(event)
        s.flush()
        s.add(CustomerBlock(user_id=actor.user_id, blocked=True, event_id=event.id))
    with pytest.raises(PermissionError):
        domain.customer_card(actor, data.actor.user_id)


# ------------------------------------------------------------------ customers, scope, block


def test_customer_card_actions_follow_exact_permissions_and_scope(engine, data, domain):
    actor, admin_id, _ = tg_admin(
        engine,
        300_006,
        [(P.USERS_READ, "own"), (P.SUBSCRIPTIONS_READ, "own"), (P.WALLET_ADMIN_READ, "global")],
    )
    with pytest.raises(LookupError):
        domain.customer_card(actor, data.actor.user_id)
    with pytest.raises(LookupError):
        domain.find_customer(actor, 111, "card")
    with Session(engine) as s, s.begin():
        s.add(
            CustomerAssignment(
                user_id=data.actor.user_id, admin_id=admin_id, assigned_by_admin_id=admin_id
            )
        )
    card = domain.customer_card(actor, data.actor.user_id)
    assert card.actions == {"services", "wallet"}
    assert card.wallet == (0, 0) and card.open_orders is None and card.pending_reviews is None
    with pytest.raises(PermissionDenied):
        domain.customer_orders(actor, data.actor.user_id)
    with pytest.raises(PermissionDenied):
        domain.review_queue(actor, 0)


def test_quick_block_protects_admin_accounts_and_is_audited(engine, data, domain, bootstrap_config):
    actor, *_ = tg_admin(engine, 300_007, [(P.USERS_BLOCK, "global"), (P.USERS_READ, "global")])
    owner = owner_principal(engine, bootstrap_config)
    with pytest.raises(PermissionDenied):
        domain.set_customer_block(actor, owner.user_id, blocked=True, reason="x", key="o")
    with pytest.raises(PermissionDenied):
        domain.set_customer_block(actor, actor.user_id, blocked=True, reason="x", key="s")
    assert "block" not in domain.customer_card(actor, owner.user_id).actions
    domain.set_customer_block(actor, data.actor.user_id, blocked=True, reason="تخلف", key="b")
    domain.set_customer_block(actor, data.actor.user_id, blocked=True, reason="تخلف", key="b")
    with Session(engine) as s:
        assert s.get(CustomerBlock, data.actor.user_id).blocked
        assert (
            s.scalar(
                select(func.count())
                .select_from(CustomerControlEvent)
                .where(CustomerControlEvent.action == "block")
            )
            == 1
        )
    # A blocked customer cannot receive a free service either.
    domain.set_customer_block(actor, data.actor.user_id, blocked=False, reason="ok", key="u")
    with Session(engine) as s:
        assert not s.get(CustomerBlock, data.actor.user_id).blocked


# ------------------------------------------------------------------ wallets


def test_manual_cash_grant_is_separate_balanced_and_idempotent(engine, data, domain):
    reader, *_ = tg_admin(engine, 300_008, [(P.WALLET_ADMIN_READ, "global")])
    adjuster, adjuster_id, _ = tg_admin(
        engine, 300_009, [(P.WALLET_ADMIN_READ, "global"), (P.WALLET_ADMIN_ADJUST, "global")]
    )
    assert not domain.wallet_card(reader, data.actor.user_id).can_grant
    with pytest.raises(PermissionDenied):
        domain.cash_grant(reader, data.actor.user_id, amount_rial=500_000, reason="x", key="r")
    assert domain.wallet_card(adjuster, data.actor.user_id).can_grant
    first = domain.cash_grant(
        adjuster, data.actor.user_id, amount_rial=500_000, reason="جبران خسارت", key="g"
    )
    replay = domain.cash_grant(
        adjuster, data.actor.user_id, amount_rial=500_000, reason="جبران خسارت", key="g"
    )
    assert first == replay
    card = domain.wallet_card(adjuster, data.actor.user_id)
    assert (card.cash_available, card.promotional_available) == (500_000, 0)
    assert card.events[0][:3] == ("cash_grant", 500_000, "جبران خسارت")
    with Session(engine) as s:
        event = s.get(CustomerControlEvent, first)
        assert (event.actor_admin_id, event.details["source"]) == (adjuster_id, "manual")
        assert s.scalar(select(func.count()).select_from(JournalEntry)) == 1
        # Never a payment decision or settlement.
        assert s.scalar(select(func.count()).select_from(AcceptedPayment)) == 0


# ------------------------------------------------------------------ payment reviews


def _review(engine, setup, data, monkeypatch):
    order, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view)
    with Session(engine) as s, s.begin():
        reevaluate_attempt(s, s.scalar(select(PaymentAttempt.id)))
        return order, view, s.scalar(select(PaymentReview.id))


def test_payment_decisions_keep_exact_permissions_and_decide_once(
    engine, setup, data, sms_setup, domain, monkeypatch, bootstrap_config
):
    order, view, review_id = _review(engine, setup, data, monkeypatch)
    rejecter, *_ = tg_admin(
        engine, 300_010, [(P.PAYMENT_REVIEW_READ, "global"), (P.PAYMENT_REJECT, "global")]
    )
    viewer, *_ = tg_admin(engine, 300_011, [(P.PAYMENT_REVIEW_READ, "global")])
    card = domain.review_card(rejecter, review_id)
    assert card.allowed == ("REJECT",) and card.receipts == 1
    assert card.customer.telegram_id == 111
    assert domain.review_card(viewer, review_id).allowed == ()
    items, more, total = domain.review_queue(viewer, 0)
    assert [item.id for item in items] == [review_id] and not more and total == 1
    accept = DecisionInput(action="ACCEPT", note="ok", actual_amount_rial=view.expected_amount_rial)
    credit = DecisionInput(action="CASH_CREDIT", note="ok", actual_amount_toman=100)
    for decision in (accept, credit):
        with pytest.raises(PermissionDenied):
            domain.decide_review(rejecter, review_id, decision, key="x")
    with pytest.raises(PermissionDenied):
        domain.decide_review(viewer, review_id, DecisionInput(action="REJECT", note="n"), key="v")
    reject = DecisionInput(action="REJECT", note="رسید نامرتبط")
    domain.decide_review(rejecter, review_id, reject, key="tg-1")
    domain.decide_review(rejecter, review_id, reject, key="tg-1")  # double tap replay
    # A later, different decision attempt cannot overturn the first and is told so.
    with pytest.raises(ValueError, match="already_decided"):
        domain.decide_review(
            rejecter, review_id, DecisionInput(action="REJECT", note="b"), key="tg-2"
        )
    card = domain.review_card(rejecter, review_id)
    assert card.decision == "REJECT" and card.allowed == ()
    with Session(engine) as s:
        assert s.get(ServiceOrder, order.id).status != "paid"
        assert s.scalar(select(func.count()).select_from(AcceptedPayment)) == 0
        assert s.get(PaymentReview, review_id).note == "رسید نامرتبط"
    # Opening the receipt is read-only.
    files = BotDomain(engine, bootstrap_config, setup.files)
    assert files.review_receipt(viewer, review_id).content
    with Session(engine) as s:
        assert s.get(PaymentReview, review_id).decision == "REJECT"


def test_accept_requires_exact_amount_and_settles_through_review(
    engine, setup, data, sms_setup, domain, monkeypatch, bootstrap_config
):
    order, view, review_id = _review(engine, setup, data, monkeypatch)
    accepter, *_ = tg_admin(
        engine, 300_012, [(P.PAYMENT_REVIEW_READ, "global"), (P.PAYMENT_ACCEPT, "global")]
    )
    wrong = DecisionInput(
        action="ACCEPT", note="ok", actual_amount_rial=view.expected_amount_rial + 10
    )
    with pytest.raises(ValueError):
        domain.decide_review(accepter, review_id, wrong, key="w")
    right = DecisionInput(action="ACCEPT", note="ok", actual_amount_rial=view.expected_amount_rial)
    domain.decide_review(accepter, review_id, right, key="r")
    with Session(engine) as s:
        assert s.get(ServiceOrder, order.id).status == "paid"
        assert s.scalar(select(AcceptedPayment.provenance)) == "MANUAL"


# ------------------------------------------------------------------ services and problems


def test_service_views_toggle_fencing_and_scope(engine, data, domain, phase2_owner):
    admin, admin_id, _ = tg_admin(
        engine,
        300_013,
        [
            (P.SUBSCRIPTIONS_MANUAL_FREE, "global"),
            (P.SUBSCRIPTIONS_READ, "global"),
            (P.SUBSCRIPTIONS_MANAGE, "global"),
        ],
    )
    reader, *_ = tg_admin(engine, 300_014, [(P.SUBSCRIPTIONS_READ, "own")])
    sid = domain.create_free_service(
        admin, data.product_id, data.actor.user_id, reason="x", key="svc"
    )
    identity, services = domain.customer_services(admin, data.actor.user_id)
    assert identity.telegram_id == 111 and [item.id for item in services] == [sid]
    item = services[0]
    # Pending provisioning fences every lifecycle action; nothing is shown or allowed.
    assert item.origin == "manual" and item.pending and not item.can_disable
    with pytest.raises(ValueError):
        domain.toggle_service(admin, sid, enable=False, business_key=uuid4())
    with pytest.raises(LookupError):
        domain.admin_service(reader, sid)
    with Session(engine) as s, s.begin():
        s.execute(
            update(ProviderOperation)
            .where(ProviderOperation.subscription_id == sid)
            .values(status="running", started_at=func.now())
        )
    with Session(engine) as s, s.begin():
        s.execute(
            update(ProviderOperation)
            .where(ProviderOperation.subscription_id == sid)
            .values(status="uncertain", evidence_ref="synthetic")
        )
    assert [op.status for op in domain.admin_service(admin, sid)[1].pending] == ["uncertain"]
    with pytest.raises(PermissionDenied):
        domain.uncertain_operations(admin)
    provider, *_ = tg_admin(engine, 300_019, [(P.PROVIDERS_READ, "global")])
    # Visible to a provider reader, but the service link only when services are in scope.
    assert [(op.status, link) for op, link in domain.uncertain_operations(provider)] == [
        ("uncertain", None)
    ]
    with Session(engine) as s, s.begin():
        role = s.scalar(select(AdminRole.role_id).where(AdminRole.admin_id == admin_id))
        s.add(RolePermission(role_id=role, permission_key=P.PROVIDERS_READ.value))
    assert [link for _, link in domain.uncertain_operations(admin)] == [sid]


def test_overview_reuses_flex_os_signals_with_permissions(engine, data, domain):
    reviewer, *_ = tg_admin(engine, 300_015, [(P.PAYMENT_REVIEW_READ, "global")])
    keys = [signal.key for signal in domain.overview(reviewer).signals]
    assert keys == ["payment_reviews_pending"]
    nobody, *_ = tg_admin(engine, 300_016, [(P.BROADCASTS_MANAGE, "global")])
    with pytest.raises(PermissionDenied):
        domain.overview(nobody)
    overview, readiness = domain.system_status(reviewer)
    assert readiness is None  # no probe configured: shown as unavailable, never healthy
    assert overview.providers is None and overview.outbox is None


def test_trials_and_sales_require_their_own_permissions(engine, data, domain):
    stock, *_ = tg_admin(engine, 300_017, [(P.INVENTORY_READ, "global")])
    with pytest.raises(PermissionDenied):
        domain.trial_card(stock, data.actor.user_id)
    with pytest.raises(PermissionDenied):
        domain.sales_summary(stock)
    seller, *_ = tg_admin(engine, 300_019, [(P.BUSINESS_DASHBOARD_READ, "global")])
    assert domain.sales_summary(seller).today.sales.count == 0
    trials, *_ = tg_admin(engine, 300_018, [(P.TRIALS_READ, "global")])
    card = domain.trial_card(trials, data.actor.user_id)
    assert not card.can_reset
    with pytest.raises(PermissionDenied):
        domain.reset_trial(trials, data.actor.user_id, offer_id=None, reason="x", key="t")
    with pytest.raises(PermissionDenied):
        domain.sales_summary(trials)


# ------------------------------------------------------------------ handlers and FSM


def fsm(user_id=1):
    return FSMContext(
        storage=MemoryStorage(), key=StorageKey(bot_id=1, chat_id=user_id, user_id=user_id)
    )


def cbq(data):
    return SimpleNamespace(data=data, answer=AsyncMock(), message=None)


def texts(markup):
    return [b.text for row in markup.inline_keyboard for b in row]


def callbacks(markup):
    return [b.callback_data for row in markup.inline_keyboard for b in row if b.callback_data]


def keyboard_labels(markup):
    return [b.text for row in markup.keyboard for b in row]


def test_menu_keyboard_shows_only_permitted_destinations():
    narrow = QuickAccess(False, {P.PAYMENT_REVIEW_READ: Scope.GLOBAL, P.USERS_READ: Scope.OWN})
    markup = quick.admin_keyboard(narrow)
    assert keyboard_labels(markup) == [
        "جست‌وجوی مشتری",
        "بررسی پرداخت‌ها",
        "وضعیت سامانه و مشکلات",
        quick.WEB_ADMIN,
        quick.LEAVE,
    ]
    assert markup.is_persistent and markup.resize_keyboard
    # Telegram gives a reply-keyboard Mini App no initData: the label is plain text.
    assert all(b.web_app is None for row in markup.keyboard for b in row)
    owner = QuickAccess(True, {code: Scope.GLOBAL for code in P})
    assert keyboard_labels(quick.admin_keyboard(owner)) == [
        *(label for label, _ in quick.KEYBOARD),
        quick.WEB_ADMIN,
        quick.LEAVE,
    ]
    # A long label gets the full width; earlier labels on keyboards already sent still work.
    rows = [[b.text for b in row] for row in quick.admin_keyboard(owner).keyboard]
    assert ["فعال‌سازی مجدد تست رایگان"] in rows and ["وضعیت سامانه و مشکلات"] in rows
    assert ["جست‌وجوی مشتری", "بررسی پرداخت‌ها"] in rows
    for old in ("ریست تست", "بازنشانی امکان دریافت تست رایگان", "ساخت سرویس دستی"):
        assert quick.TARGETS[old] in dict(quick.KEYBOARD).values()


def test_web_admin_press_answers_with_an_inline_mini_app_button(monkeypatch):
    sent = AsyncMock()
    monkeypatch.setattr(quick, "reply", sent)
    monkeypatch.setattr(quick, "discard_input", lambda message: None)
    domain = SimpleNamespace(
        quick_access=MagicMock(return_value=QuickAccess(False, {})),
        config=SimpleNamespace(admin_url="https://admin.example.test"),
    )
    from flexvpn.identity import VerifiedCustomerPrincipal

    actor = VerifiedCustomerPrincipal(uuid4())
    message = SimpleNamespace(text=quick.WEB_ADMIN)
    asyncio.run(quick.keyboard_menu(message, None, actor, domain, None, None, AsyncMock()))
    markup = sent.await_args.args[2]
    opener = markup.inline_keyboard[0][0]
    # An inline web_app button launches the Mini App with initData (server-verified login).
    assert opener.web_app.url == "https://admin.example.test/"
    domain.quick_access.return_value = None  # a customer's text is not a menu press
    from aiogram.dispatcher.event.bases import SkipHandler

    with pytest.raises(SkipHandler):
        asyncio.run(quick.keyboard_menu(message, None, actor, domain, None, None, AsyncMock()))


def test_keyboard_press_reaches_the_inline_handler_and_answers_as_messages(monkeypatch):
    from aiogram.types import Chat
    from aiogram.types import Message as TgMessage
    from aiogram.types import User as TgUser

    from flexvpn.telegram_bot import ui

    typed = TgMessage(
        message_id=7,
        date=0,
        chat=Chat(id=5, type="private"),
        from_user=TgUser(id=5, is_bot=False, first_name="a"),
        text="خلاصهٔ فروش",
    )
    press = ui.keyboard_press(typed, "qa:sales")
    assert press.data == "qa:sales" and press.message is typed
    assert ui._typed(typed)
    answered = AsyncMock()
    monkeypatch.setattr(TgMessage, "answer", answered)
    assert asyncio.run(ui.answer(press, "دسترسی ندارید.", show_alert=True))
    answered.assert_awaited_once_with("دسترسی ندارید.")


def test_purchase_plan_screen_offers_free_creation_only_with_manual_free(monkeypatch):
    rendered = AsyncMock()
    monkeypatch.setattr(commerce, "edit_or_send", rendered)
    plan = SimpleNamespace(name="پلن", traffic_bytes=10**10, duration_days=30, price_rial=100)
    product_id = uuid4()
    for scopes, shown in (
        ({P.SUBSCRIPTIONS_MANUAL_FREE: Scope.OWN}, True),
        ({P.SUBSCRIPTIONS_MANAGE: Scope.GLOBAL}, False),
    ):
        offer = CheckoutOfferView(uuid4(), None, 100, 0, 0, False)
        domain = SimpleNamespace(
            purchase_offer=MagicMock(return_value=(plan, offer)),
            quick_access=MagicMock(return_value=QuickAccess(False, scopes)),
        )
        query = SimpleNamespace(data=f"plan:{pack_uuid(product_id)}", answer=AsyncMock())
        asyncio.run(commerce.purchase_confirmation(query, SimpleNamespace(user_id=uuid4()), domain))
        markup = rendered.await_args.args[2]
        assert ("🎁 ساخت سرویس رایگان" in texts(markup)) is shown
        # #51: the purchase button itself is on the plan screen (checkout offer).
        assert f"co:{pack_uuid(offer.offer_id)}:n" in callbacks(markup)


def test_confirm_intent_rejects_stale_and_forged_and_replays_double_taps(monkeypatch):
    rendered = AsyncMock()
    monkeypatch.setattr(quick, "edit_or_send", rendered)
    actor = SimpleNamespace(user_id=uuid4())
    user, keys = uuid4(), []

    def grant(customer, user_id, *, amount_rial, reason, key):
        keys.append((user_id, amount_rial, reason, key))
        return uuid4()

    domain = SimpleNamespace(
        cash_grant=MagicMock(side_effect=grant),
        wallet_card=MagicMock(side_effect=LookupError),
    )
    state = fsm()

    async def flow():
        params = {"kind": "cash", "user": str(user), "amount": 50_000, "reason": "جبران"}
        await quick._confirm(cbq("x"), state, params, "تأیید", "تأیید", "admin:menu")
        first = callbacks(rendered.await_args.args[2])[0]
        await quick._confirm(cbq("x"), state, {**params, "amount": 70_000}, "t", "t", "admin:menu")
        second = callbacks(rendered.await_args.args[2])[0]
        assert first != second and first.startswith("qx:") and len(first) <= 64
        stale = cbq(first)
        await quick.execute(stale, actor, domain, state)
        stale.answer.assert_awaited_with(quick.EXPIRED, show_alert=True)
        forged = cbq("qx:<script>")
        await quick.execute(forged, actor, domain, state)
        forged.answer.assert_awaited_with(quick.INVALID, show_alert=True)
        for _ in range(2):
            await quick.execute(cbq(second), actor, domain, state)

    asyncio.run(flow())
    # Only the latest displayed intent ran; both taps used one idempotency key.
    assert [entry[:3] for entry in keys] == [(user, 70_000, "جبران")] * 2
    assert keys[0][3] == keys[1][3] and keys[0][3].startswith("telegram-quick:")


def test_navigation_middleware_keeps_quick_draft_only_for_its_own_buttons():
    middleware = NavigationStateMiddleware()

    async def run(data):
        state = fsm()
        await state.set_state(quick.AdminQuick.confirm)
        await state.update_data(qi={"nonce": "abcdef"})
        await middleware(AsyncMock(), SimpleNamespace(data=data), {"state": state})
        return await state.get_state(), await state.get_data()

    kept = asyncio.run(run("qx:abcdef"))
    assert kept[0] == quick.AdminQuick.confirm.state and kept[1]["qi"]
    cleared = asyncio.run(run("admin:menu"))
    assert cleared == (None, {})


def test_admin_callbacks_from_groups_or_bots_never_reach_handlers(engine, phase2_owner):
    from aiogram.types import Chat, User

    handler = AsyncMock()
    middleware = TrustedIdentityMiddleware(engine)
    owner = User(id=100000001, is_bot=False, first_name="o")
    for chat_type in ("group", "supergroup", "channel"):
        asyncio.run(
            middleware(
                handler,
                SimpleNamespace(data="admin:menu"),
                {"event_from_user": owner, "event_chat": Chat(id=-5, type=chat_type)},
            )
        )
    asyncio.run(
        middleware(
            handler,
            SimpleNamespace(data="qx:abcdef"),
            {
                "event_from_user": User(id=7, is_bot=True, first_name="b"),
                "event_chat": Chat(id=7, type="private"),
            },
        )
    )
    handler.assert_not_awaited()


def test_lookup_accepts_persian_digits_and_verified_forwards_only():
    from aiogram.types import MessageOriginHiddenUser, MessageOriginUser, User

    def message(text=None, origin=None):
        return SimpleNamespace(text=text, forward_origin=origin)

    assert quick._telegram_id(message("۱۲۳۴۵۶۷۸۹")) == 123456789
    assert quick._telegram_id(message("@someone")) is None
    sender = User(id=42, is_bot=False, first_name="c")
    forwarded = MessageOriginUser(type="user", date=0, sender_user=sender)
    assert quick._telegram_id(message("ignored", forwarded)) == 42
    hidden = MessageOriginHiddenUser(type="hidden_user", date=0, sender_user_name="x")
    assert quick._telegram_id(message("123", hidden)) is None


def test_receipt_is_sent_protected_and_decision_buttons_stay_separate(monkeypatch):
    from flexvpn.telegram_bot.operations import FilePayload

    sent = AsyncMock()
    monkeypatch.setattr(quick, "send_file", sent)
    domain = SimpleNamespace(
        review_receipt=MagicMock(return_value=FilePayload(b"%PDF", "application/pdf", "r.pdf"))
    )
    review_id = uuid4()
    asyncio.run(quick.receipt_file(cbq(f"adm-rc:{pack_uuid(review_id)}"), object(), domain))
    assert sent.await_args.kwargs == {"protect": True}
    rendered = AsyncMock()
    monkeypatch.setattr(quick, "edit_or_send", rendered)
    from datetime import UTC, datetime

    from flexvpn.telegram_bot.admin_quick import Identity, ReviewCard

    card = ReviewCard(
        review_id,
        uuid4(),
        Identity(uuid4(), 111, None),
        "پلن",
        "purchase",
        "reserved",
        "بانک",
        1_000_000,
        datetime.now(UTC),
        datetime.now(UTC),
        ("NO_SMS",),
        1,
        None,
        (),
        None,
        None,
        None,
        ("ACCEPT", "CASH_CREDIT", "REJECT"),
    )
    view = SimpleNamespace(review_card=MagicMock(return_value=card))
    asyncio.run(quick.show_review(cbq("qpr"), object(), view, review_id))
    data = callbacks(rendered.await_args.args[2])
    assert [d for d in data if d.startswith("qpd:")] == [
        f"qpd:{pack_uuid(review_id)}:{letter}" for letter in "ACR"
    ]


# ------------------------------------------------------------------ end-to-end through handlers


def _run_handler(handler, *args):
    asyncio.run(handler(*args))


def test_end_to_end_free_self_creation_through_handlers(engine, data, domain, monkeypatch):
    actor, *_ = tg_admin(engine, 300_020, [(P.SUBSCRIPTIONS_MANUAL_FREE, "global")])
    screens = []

    async def capture(event, text, markup):
        screens.append((text, markup))

    monkeypatch.setattr(quick, "edit_or_send", capture)
    state = fsm(300_020)
    _run_handler(quick.create_start, cbq("qa:create"), actor, domain, state)
    choose_self = next(c for c in callbacks(screens[-1][1]) if c.startswith("qfw:"))
    _run_handler(quick.free_self, cbq(choose_self), actor, domain, state)
    category = next(c for c in callbacks(screens[-1][1]) if c.startswith("qfk:"))
    _run_handler(quick.free_category, cbq(category), actor, domain, state)
    plan = next(c for c in callbacks(screens[-1][1]) if c.startswith("qfg:"))
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(ManualService)) == 0
    # Owner decision (spec §6.6): choosing the plan creates the service; no reason or confirm.
    _run_handler(quick.free_plan, cbq(plan), actor, domain, state)
    _run_handler(quick.free_plan, cbq(plan), actor, domain, state)  # double tap
    with Session(engine) as s:
        rows = list(s.scalars(select(ManualService)))
        assert len(rows) == 1 and rows[0].reason == quick.FREE_REASON
        assert s.get(Subscription, rows[0].subscription_id).user_id == actor.user_id
    assert "در صف ساخت" in screens[-1][0]


def test_end_to_end_cash_grant_runs_on_the_typed_amount(engine, data, domain, monkeypatch):
    actor, *_ = tg_admin(
        engine, 300_021, [(P.WALLET_ADMIN_READ, "global"), (P.WALLET_ADMIN_ADJUST, "global")]
    )
    screens = []

    async def capture(event, text, markup):
        screens.append((text, markup))

    monkeypatch.setattr(quick, "edit_or_send", capture)
    state = fsm(300_021)
    user = data.actor.user_id
    _run_handler(quick.cash_grant_start, cbq(f"qwg:{pack_uuid(user)}"), actor, domain, state)

    def typed(text):
        answer = AsyncMock(
            side_effect=lambda body, reply_markup=None: screens.append((body, reply_markup))
        )
        return SimpleNamespace(text=text, answer=answer)

    bad = typed("۱۲٫۵")  # cash grants are whole toman only
    _run_handler(quick.text_input, bad, actor, domain, state)
    assert "مبلغ نامعتبر" in bad.answer.await_args.args[0]
    # Owner decision (spec §6.6): the valid amount credits at once; no reason or confirm step.
    draft = asyncio.run(state.get_data())["qd"]
    _run_handler(quick.text_input, typed("۵۰,۰۰۰ تومان"), actor, domain, state)
    again = typed("۵۰,۰۰۰ تومان")  # the same message once more: the step is closed
    _run_handler(quick.text_input, again, actor, domain, state)
    assert again.answer.await_count == 1  # «expired», never a second credit
    # A replay of the same step (same key) never credits twice.
    asyncio.run(
        quick._run_now(typed("x"), actor, domain, fsm(300_021), {**draft, "amount": 500_000}, "r")
    )
    with Session(engine) as s:
        grants = list(s.scalars(select(CustomerControlEvent)))
        assert [(g.action, g.details["amount_rial"], g.reason) for g in grants] == [
            ("cash_grant", 500_000, quick.CASH_REASON)
        ]
    assert domain.wallet_card(actor, user).cash_available == 500_000


def test_user_model_untouched_by_quick_reads(engine, data, domain):
    actor, *_ = tg_admin(engine, 300_022, [(P.USERS_READ, "global")])
    with Session(engine) as s:
        before = s.get(User, data.actor.user_id).updated_at if hasattr(User, "updated_at") else None
    domain.customer_card(actor, data.actor.user_id)
    with Session(engine) as s:
        after = s.get(User, data.actor.user_id).updated_at if hasattr(User, "updated_at") else None
    assert before == after
    assert isinstance(domain.find_customer(actor, 111, "card").user_id, UUID)


def _typed(screens, text):
    async def answer(body, reply_markup=None):
        screens.append((body, reply_markup))

    return SimpleNamespace(text=text, answer=AsyncMock(side_effect=answer))


def test_end_to_end_accept_collects_exact_fields_like_the_web_panel(
    engine, setup, data, sms_setup, domain, monkeypatch
):
    order, view, review_id = _review(engine, setup, data, monkeypatch)
    actor, *_ = tg_admin(
        engine, 300_023, [(P.PAYMENT_REVIEW_READ, "global"), (P.PAYMENT_ACCEPT, "global")]
    )
    screens = []

    async def capture(event, text, markup):
        screens.append((text, markup))

    monkeypatch.setattr(quick, "edit_or_send", capture)
    state = fsm(300_023)
    _run_handler(quick.decision_start, cbq(f"qpd:{pack_uuid(review_id)}:A"), actor, domain, state)
    assert "دقیقاً برابر مبلغ سفارش" in screens[-1][0]
    whole, tenth = divmod(view.expected_amount_rial, 10)
    _run_handler(quick.text_input, _typed(screens, str(whole + 1)), actor, domain, state)
    assert "برابر نیست" in screens[-1][0]
    _run_handler(quick.text_input, _typed(screens, f"{whole}.{tenth}"), actor, domain, state)
    skip = next(c for c in callbacks(screens[-1][1]) if c.startswith("qpb:"))
    _run_handler(quick.decision_skip_bank, cbq(skip), actor, domain, state)
    _run_handler(quick.text_input, _typed(screens, "واریز در حساب دیده شد"), actor, domain, state)
    text, markup = screens[-1]
    assert "تسویه" in text and "این تصمیم قطعی است" in text
    confirm = callbacks(markup)[0]
    with Session(engine) as s:
        assert s.get(ServiceOrder, order.id).status != "paid"
    _run_handler(quick.execute, cbq(confirm), actor, domain, state)
    with Session(engine) as s:
        assert s.get(ServiceOrder, order.id).status == "paid"
        assert s.get(PaymentReview, review_id).note == "واریز در حساب دیده شد"
    # A closed review offers no further decisions.
    assert domain.review_card(actor, review_id).allowed == ()


def test_wrong_accept_amount_is_rejected_by_the_review_workflow(
    engine, setup, data, sms_setup, domain, monkeypatch
):
    _, view, review_id = _review(engine, setup, data, monkeypatch)
    actor, *_ = tg_admin(
        engine, 300_024, [(P.PAYMENT_REVIEW_READ, "global"), (P.PAYMENT_ACCEPT, "global")]
    )
    rendered = AsyncMock()
    monkeypatch.setattr(quick, "edit_or_send", rendered)
    state = fsm(300_024)
    params = {
        "kind": "pay",
        "review": str(review_id),
        "action": "ACCEPT",
        "amount": view.expected_amount_rial + 10,
        "note": "n",
        "bank": None,
    }
    asyncio.run(quick._confirm(cbq("x"), state, params, "t", "t", "qp:0"))
    tap = cbq(callbacks(rendered.await_args.args[2])[0])
    asyncio.run(quick.execute(tap, actor, domain, state))
    # The coded refusal is shown in Persian, not a generic failure.
    expected = quick.DECISION_ERRORS["exact_amount_required"]
    tap.answer.assert_awaited_with(expected, show_alert=True)
    with Session(engine) as s:
        assert s.get(PaymentReview, review_id).decision is None


def test_revocation_between_confirmation_and_tap_fails_closed(engine, data, domain, monkeypatch):
    actor, _, role_id = tg_admin(engine, 300_025, [(P.SUBSCRIPTIONS_MANUAL_FREE, "global")])
    rendered = AsyncMock()
    monkeypatch.setattr(quick, "edit_or_send", rendered)
    state = fsm(300_025)
    params = {"kind": "free", "product": str(data.product_id), "user": str(actor.user_id)}
    asyncio.run(quick._confirm(cbq("x"), state, {**params, "reason": "r"}, "t", "t", "qp:0"))
    tap = cbq(callbacks(rendered.await_args.args[2])[0])
    with Session(engine) as s, s.begin():
        s.execute(delete(RolePermission).where(RolePermission.role_id == role_id))
    asyncio.run(quick.execute(tap, actor, domain, state))
    tap.answer.assert_awaited_with(quick.DENIED, show_alert=True)
    assert asyncio.run(state.get_data()) == {}
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(ManualService)) == 0


def test_disable_enable_through_existing_provider_guards(engine, data, domain):
    from test_live_provisioning import Panel

    from flexvpn import provisioning

    admin, *_ = tg_admin(
        engine,
        300_026,
        [
            (P.SUBSCRIPTIONS_MANUAL_FREE, "global"),
            (P.SUBSCRIPTIONS_READ, "global"),
            (P.SUBSCRIPTIONS_MANAGE, "global"),
        ],
    )
    panel = Panel()
    sid = domain.create_free_service(
        admin, data.product_id, data.actor.user_id, reason="x", key="k"
    )

    def run_pending():
        with Session(engine) as s:
            op = s.scalar(
                select(ProviderOperation.id).where(
                    ProviderOperation.subscription_id == sid,
                    ProviderOperation.status == "pending",
                )
            )
        asyncio.run(provisioning.execute_operation(engine, op, panel.factory))

    run_pending()
    item = domain.admin_service(admin, sid)[1]
    assert item.state == "on_hold" and item.can_disable and not item.can_enable
    key = uuid4()
    domain.toggle_service(admin, sid, enable=False, business_key=key)
    domain.toggle_service(admin, sid, enable=False, business_key=key)  # double tap: same intent
    with pytest.raises(ValueError):  # a second, different intent is fenced while pending
        domain.toggle_service(admin, sid, enable=False, business_key=uuid4())
    with Session(engine) as s:
        disables = s.scalar(
            select(func.count())
            .select_from(ProviderOperation)
            .where(ProviderOperation.operation_type == "disable")
        )
        assert disables == 1
    assert not domain.admin_service(admin, sid)[1].can_disable
    run_pending()
    item = domain.admin_service(admin, sid)[1]
    assert item.state == "disabled" and item.can_enable
    domain.toggle_service(admin, sid, enable=True, business_key=uuid4())
    run_pending()
    assert domain.admin_service(admin, sid)[1].state == "on_hold"
    with Session(engine) as s:
        actions = set(
            s.scalars(
                select(AdminAuditLog.action).where(
                    AdminAuditLog.target_id == sid,
                )
            )
        )
        assert {"subscription.disable_requested", "subscription.enable_requested"} <= actions


def test_back_returns_to_customer_card_only_when_it_can_open(monkeypatch):
    user = uuid4()
    for scopes, expected in (
        ({P.USERS_READ: Scope.OWN}, f"qc:{pack_uuid(user)}"),
        ({P.WALLET_ADMIN_READ: Scope.GLOBAL}, "qa:find:wallet"),
    ):
        domain = SimpleNamespace(quick_access=MagicMock(return_value=QuickAccess(False, scopes)))
        assert asyncio.run(quick._customer_back(domain, object(), user, "qa:find:wallet")) == (
            expected
        )


def test_recipient_lookup_keeps_only_a_free_service_draft(monkeypatch):
    monkeypatch.setattr(quick, "edit_or_send", AsyncMock())
    access = QuickAccess(False, {P.SUBSCRIPTIONS_MANUAL_FREE: Scope.GLOBAL})
    domain = SimpleNamespace(quick_access=MagicMock(return_value=access))

    async def lookup_after(draft):
        state = fsm()
        await state.update_data(qd=draft)
        await quick.lookup_start(cbq("qa:find:free"), object(), domain, state)
        return (await state.get_data()).get("qd")

    free = {"kind": "free", "product": str(uuid4()), "id": "abcdef"}
    assert asyncio.run(lookup_after(free)) == free
    assert asyncio.run(lookup_after({"kind": "cash", "amount": 10, "id": "abcdef"})) is None


def test_the_tapped_sms_number_names_the_sms_that_was_shown(monkeypatch):
    """Pre-sale review: the review's SMS list is re-read on the tap; a new or reordered linked
    SMS never changes which single-use credit the admin chose."""
    from uuid import uuid4

    shown_a, shown_b = uuid4(), uuid4()

    def sms(event_id):
        return SimpleNamespace(event_id=event_id, selectable=True)

    review_id = uuid4()
    reread = SimpleNamespace(sms=[sms(uuid4()), sms(shown_b), sms(shown_a)])  # changed order
    domain = SimpleNamespace(review_card=lambda actor, rid: reread)
    chosen = {}

    async def next_step(event, state, card, draft):
        chosen.update(draft)

    monkeypatch.setattr(quick, "_pay_next", next_step)
    state = fsm(300_099)
    draft = {
        "id": "abc123",
        "kind": "pay",
        "review": str(review_id),
        "action": "ACCEPT",
        "shown_sms": [str(shown_a), str(shown_b)],
    }
    asyncio.run(state.update_data(qd=draft))
    _run_handler(quick.decision_sms, cbq(f"qps:{draft['id']}:1"), None, domain, state)
    assert chosen["sms"] == str(shown_a)
