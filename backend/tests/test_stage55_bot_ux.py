"""Stage 5.5 (Issue #86): native bot UX refresh, aggregated referral notices, Rich first login.

Synthetic data only. Real-client rendering (iOS, Android, Desktop) is not provable here.
"""

# ruff: noqa: F811
import asyncio
import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from bot_harness import fsm_storage  # noqa: F401
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_orders_wallet import data, make_order  # noqa: F401
from test_payments import setup  # noqa: F401
from test_phase4b_notifications import FakeSender, drain, run
from test_promotions_controls import accept_bank, apply, discount, fund, grant

from flexvpn import payments, referrals
from flexvpn import telegram_delivery as delivery
from flexvpn.bot_appearance import DEFAULT_EMOJIS, EffectiveEmoji
from flexvpn.customer_wallet import AccountSummary
from flexvpn.identity import VerifiedCustomerPrincipal, link_telegram_identity
from flexvpn.models import (
    NotificationDelivery,
    OutboxEvent,
    ReferralNotice,
    ReferralNoticeItem,
    TelegramPresentationPreference,
)
from flexvpn.outbox import enqueue
from flexvpn.telegram_bot import preferences
from flexvpn.telegram_bot import presentation as p
from flexvpn.telegram_bot.callbacks import pack_uuid
from flexvpn.telegram_bot.dashboard import DashboardStats
from flexvpn.telegram_bot.domain import BotDomain, DashboardView, ServiceView
from flexvpn.telegram_bot.preferences import modes
from flexvpn.telegram_bot.routers import common, customer, services, start
from flexvpn.telegram_bot.routers.common import (
    MAIN_MENU_EMOJI_KEYS,
    home_caption,
    main_menu_rows,
    more_menu_rows,
)

ACTOR = VerifiedCustomerPrincipal(uuid4())
# A two-button row on a narrow iPhone fits labels of at most 12 characters (P5 Part 3).
MAX_TWO_COLUMN = 12
DRAWN = re.compile(r"[━─═▬—_\-]{4,}")


def run_async(coroutine):
    return asyncio.run(coroutine)


def _emoji():
    return {
        key: EffectiveEmoji(key, DEFAULT_EMOJIS[key][0], None, None, None, True)
        for key in MAIN_MENU_EMOJI_KEYS
    }


def _view(**flags):
    return DashboardView(DashboardStats(12_345, 2, 3), **flags)


def _buttons(markup):
    return [b for row in markup.inline_keyboard for b in row]


def _plain(text: str) -> str:
    return text.split(" ", 1)[1] if " " in text else text


# ---------------------------------------------------------------- Home and «امکانات بیشتر»


@pytest.mark.parametrize("available", [True, False])
def test_home_has_the_exact_hierarchy_and_semantic_colours(available):
    rows = main_menu_rows(_view(test_available=available, emoji_admin=True), _emoji())
    shape = [[(_plain(b.text), b.callback_data, b.style) for b in row] for row in rows]
    assert shape == [
        [("خرید سرویس", "menu:buy", "primary")],
        [("سرویس‌ها", "menu:services", None), ("کیف پول", "menu:wallet", None)],
        # Always shown, also when no TestOffer is currently available for this customer.
        [("تست رایگان", "menu:test", "success")],
        [("سفارش‌ها", "menu:history", None), ("پشتیبانی", "menu:support", None)],
        [("امکانات بیشتر", "menu:more", None)],
    ]
    for row in rows:
        if len(row) == 2:
            assert all(len(_plain(b.text)) <= MAX_TWO_COLUMN for b in row)


def test_home_premium_icons_never_repeat_the_unicode_fallback():
    emoji = _emoji()
    emoji["more"] = EffectiveEmoji("more", "🧩", "77", "77", "77", True)
    more = main_menu_rows(_view(test_available=False, emoji_admin=False), emoji)[-1][0]
    assert more.text == "امکانات بیشتر" and more.icon_custom_emoji_id == "77"


def test_more_menu_entries_follow_feature_flags_and_permissions():
    def data_of(**flags):
        return [
            b.callback_data or str(b.web_app.url)
            for row in more_menu_rows(_view(**flags), _emoji())
            for b in row
        ]

    ordinary = data_of(test_available=False, emoji_admin=False)
    assert ordinary == ["menu:account", "menu:referrals", "menu:guides"]
    assert "wallet:topup" in data_of(test_available=False, emoji_admin=False, topup_enabled=True)
    assert "emoji:menu" in data_of(test_available=False, emoji_admin=True)
    panel = data_of(test_available=False, emoji_admin=True, admin_panel=True)
    assert "admin:menu" in panel and "emoji:menu" not in panel
    app = data_of(
        test_available=False, emoji_admin=False, admin_app_url="https://admin.example.test/"
    )
    assert app[-1] == "https://admin.example.test/"
    rows = more_menu_rows(
        _view(test_available=False, emoji_admin=False, topup_enabled=True, admin_panel=True),
        _emoji(),
    )
    assert all(b.style is None for row in rows for b in row)  # secondary navigation is neutral
    for row in rows:
        if len(row) == 2:
            assert all(len(_plain(b.text)) <= MAX_TWO_COLUMN for b in row)


def test_more_screen_returns_home_and_rechecks_nothing_client_side(monkeypatch):
    rendered = AsyncMock()
    monkeypatch.setattr(customer, "edit_or_send", rendered)
    domain = SimpleNamespace(
        dashboard=MagicMock(return_value=_view(test_available=False, emoji_admin=False))
    )
    callback = SimpleNamespace(data="menu:more", answer=AsyncMock())
    run_async(customer.more_screen(callback, ACTOR, domain))
    text, markup = rendered.await_args.args[1], rendered.await_args.args[2]
    assert "امکانات بیشتر" in text and not DRAWN.search(text)
    data = [b.callback_data for b in _buttons(markup)]
    assert data[-1] == "nav:home" and "admin:menu" not in data and "emoji:menu" not in data


def test_moved_screens_go_back_to_more(monkeypatch):
    rendered = AsyncMock()
    monkeypatch.setattr(customer, "edit_or_send", rendered)
    summary = AccountSummary(42, None, datetime(2026, 1, 1, tzinfo=UTC), 0, 0, 0, 0, 0, 0)
    domain = SimpleNamespace(
        account_summary=MagicMock(return_value=summary),
        texts=MagicMock(return_value={"terms": "", "privacy": ""}),
    )
    run_async(customer.account_screen(SimpleNamespace(data="menu:account"), ACTOR, domain))
    data = [b.callback_data for b in _buttons(rendered.await_args.args[2])]
    assert data[-2:] == ["menu:more", "nav:home"]


# ---------------------------------------------------------------- no drawn separators


def _service(**values) -> ServiceView:
    base = dict(
        id=uuid4(),
        label="سرویس من",
        kind="paid",
        state="active",
        plan_name="ماهانه",
        remaining_bytes=5 * 1024**3,
        purchased_bytes=10 * 1024**3,
        expiry_at=datetime(2026, 12, 1, tzinfo=UTC),
        auto_renew_enabled=False,
        auto_renew_state=None,
        auto_renew_reason=None,
    )
    base.update(values)
    return ServiceView(**base)


def _screens():
    summary = AccountSummary(
        987654321, "user", datetime(2026, 1, 1, tzinfo=UTC), 1_234_565, 2, 3, 1, 1, 4
    )
    return [
        customer.account_view(summary, rich=False),
        services.service_view(_service()),
        services.service_view(_service(state="expired", renewal_closed=True)),
        start.RICH_PREVIEW,
        start.RICH_DEMO,
        p.screen(p.Title("info", "عنوان"), p.Rule(), p.line("متن"), p.Section(None, "بخش")),
    ]


def test_classic_and_rich_screens_have_no_drawn_separators():
    for content in _screens():
        html = content.html()
        assert not DRAWN.search(html), html
        assert "━" not in html and "──" not in html
        kinds = [block.type for block in content.rich().blocks]
        assert "divider" not in kinds
    caption = home_caption(
        _view(test_available=False, emoji_admin=False),
        {"dashboard_title": "داشبورد", "welcome": ""},
        first=False,
    )
    assert not DRAWN.search(caption)


def test_title_is_followed_by_spacing_not_a_rule():
    html = p.screen(p.Title(None, "عنوان"), p.line("متن"), p.Rule(), p.line("دوم")).html()
    assert html == f"{p.RLM}<b>عنوان</b>\n\n{p.RLM}متن\n\n{p.RLM}دوم"


# ---------------------------------------------------------------- numeric Telegram ID


def test_numeric_id_is_copyable_code_and_its_own_copy_button(monkeypatch):
    rendered = AsyncMock()
    monkeypatch.setattr(customer, "edit_or_send", rendered)
    summary = AccountSummary(987654321, "u", datetime(2026, 1, 1, tzinfo=UTC), 0, 0, 0, 0, 0, 0)
    domain = SimpleNamespace(
        account_summary=MagicMock(return_value=summary),
        texts=MagicMock(return_value={"terms": "", "privacy": ""}),
    )
    run_async(customer.account_screen(SimpleNamespace(data="menu:account"), ACTOR, domain))
    text, markup = rendered.await_args.args[1], rendered.await_args.args[2]
    # Exactly the digits inside the code entity, nothing else.
    assert "<code>987654321</code>" in text
    buttons = _buttons(markup)
    assert not any("کپی" in b.text for b in buttons)
    copy = [b for b in buttons if b.copy_text]
    assert len(copy) == 1
    assert copy[0].copy_text.text == "987654321" and _plain(copy[0].text) == "987654321"
    # Rich: the ID is a code run in its own paragraph, outside the table.
    rich = customer.account_view(summary, rich=True).rich()
    paragraph = next(block for block in rich.blocks if block.type == "paragraph")
    codes = [part for part in paragraph.text if getattr(part, "type", None) == "code"]
    assert [part.text for part in codes] == ["987654321"]


def test_old_copy_callback_still_answers_with_the_id():
    callback = SimpleNamespace(id="old-copy", data="account:copy", answer=AsyncMock())
    domain = SimpleNamespace(account=MagicMock(return_value=SimpleNamespace(telegram_id=42)))
    run_async(customer.account_copy_fallback(callback, ACTOR, domain))
    callback.answer.assert_awaited_once_with("42", show_alert=True)


# ---------------------------------------------------------------- free test


@pytest.mark.parametrize(
    ("reason", "expected", "services_button"),
    [("used", "قبلاً دریافت", True), ("unavailable", "فعال نیست", False)],
)
def test_free_test_screen_explains_unavailability_without_a_claim(
    monkeypatch, reason, expected, services_button
):
    rendered = AsyncMock()
    monkeypatch.setattr(customer, "edit_or_send", rendered)
    monkeypatch.setattr(customer, "ensure_current_membership", AsyncMock(return_value=True))
    domain = SimpleNamespace(test_offer_status=MagicMock(return_value=([], reason)))
    callback = SimpleNamespace(id=f"t-{reason}", data="menu:test", answer=AsyncMock())
    run_async(customer.test_offers_screen(callback, object(), ACTOR, domain))
    text, markup = rendered.await_args.args[1], rendered.await_args.args[2]
    assert expected in text
    data = [b.callback_data for b in _buttons(markup)]
    assert not [item for item in data if item.startswith("test-claim:")]
    assert ("menu:services" in data) is services_button and data[0] == "menu:buy"


def test_free_test_status_reads_policy_only(engine, bootstrap_config):
    with Session(engine) as s, s.begin():
        actor = VerifiedCustomerPrincipal(link_telegram_identity(s, telegram_id=55501).user_id)
    assert BotDomain(engine, bootstrap_config).test_offer_status(actor) == ([], "unavailable")


# ---------------------------------------------------------------- service screens


def _detail(monkeypatch, item):
    rendered = AsyncMock()
    monkeypatch.setattr(services, "edit_or_send", rendered)
    domain = SimpleNamespace(
        service_detail=MagicMock(return_value=(item, 0)), service=MagicMock(return_value=item)
    )
    callback = SimpleNamespace(data=f"svc:{pack_uuid(item.id)}", answer=AsyncMock())
    run_async(services.service_detail(callback, ACTOR, domain))
    detail = _buttons(rendered.await_args.args[2])
    callback.data = f"svc-set:{pack_uuid(item.id)}"
    run_async(services.service_settings(callback, ACTOR, domain))
    settings = _buttons(rendered.await_args.args[2])
    return detail, settings


def _labelled(buttons):
    return {_plain(b.text): (b.callback_data, b.style) for b in buttons}


def test_active_service_prioritizes_link_and_keeps_every_action(monkeypatch):
    detail, settings = _detail(monkeypatch, _service())
    labels = _labelled(detail)
    assert labels["لینک اتصال و QR"][1] == "primary" and labels["تمدید"][1] is None
    assert "تنظیمات سرویس" in labels and "بروزرسانی" in labels
    every = _labelled(settings)
    for label in ("تغییر نام", "تغییر لینک", "تاریخچه", "تمدید خودکار", "کد تمدید هدیه"):
        assert label in every
    assert every["حذف سرویس"][1] == "danger"
    assert [b.callback_data for b in settings][-2:][1] == "nav:home"


def test_expired_service_makes_renewal_the_main_action(monkeypatch):
    detail, _ = _detail(monkeypatch, _service(state="expired"))
    labels = _labelled(detail)
    assert labels["تمدید"][1] == "primary" and labels["لینک اتصال و QR"][1] is None


@pytest.mark.parametrize("state", ["active", "expired"])
def test_legacy_service_never_offers_renewal(monkeypatch, state):
    detail, settings = _detail(monkeypatch, _service(state=state, renewal_closed=True))
    labels = _labelled(detail)
    assert "تمدید" not in labels and labels["خرید پلن جدید"][0] == "menu:buy"
    assert labels["خرید پلن جدید"][1] == ("primary" if state == "expired" else None)
    assert not [b for b in detail + settings if (b.callback_data or "").startswith("renew:")]
    every = _labelled(settings)
    assert "کد تمدید هدیه" not in every and "تمدید خودکار" not in every
    # Auto-renew that is still on stays reachable, so the customer can switch it off.
    _, settings = _detail(
        monkeypatch, _service(state=state, renewal_closed=True, auto_renew_enabled=True)
    )
    assert "تمدید خودکار" in _labelled(settings)


def test_trial_and_empty_services(monkeypatch):
    detail, settings = _detail(monkeypatch, _service(kind="trial"))
    assert "تمدید" not in _labelled(detail) and "کد تمدید هدیه" not in _labelled(settings)
    rendered = AsyncMock()
    monkeypatch.setattr(services, "edit_or_send", rendered)
    domain = SimpleNamespace(
        services_page=MagicMock(return_value=SimpleNamespace(items=[], page=0, pages=1))
    )
    run_async(services.services_list(SimpleNamespace(data="menu:services"), ACTOR, domain))
    text, markup = rendered.await_args.args[1], rendered.await_args.args[2]
    assert "هنوز سرویسی ندارید" in text and not DRAWN.search(text)
    assert [b.callback_data for b in _buttons(markup)] == ["menu:buy", "nav:home"]


def test_settings_actions_return_to_settings(monkeypatch):
    rendered = AsyncMock()
    monkeypatch.setattr(services, "edit_or_send", rendered)
    item = _service()
    domain = SimpleNamespace(timeline=MagicMock(return_value=[]))
    callback = SimpleNamespace(data=f"svc-tl:{pack_uuid(item.id)}", answer=AsyncMock())
    run_async(services.service_timeline(callback, ACTOR, domain))
    data = [b.callback_data for b in _buttons(rendered.await_args.args[2])]
    assert data == [f"svc-set:{pack_uuid(item.id)}", "nav:home"]


def test_service_screens_use_rich_only_for_rich_customers(monkeypatch):
    rendered = AsyncMock()
    monkeypatch.setattr(services, "edit_or_send", rendered)
    item = _service()
    domain = SimpleNamespace(service_detail=MagicMock(return_value=(item, 0)))
    callback = SimpleNamespace(data=f"svc:{pack_uuid(item.id)}", answer=AsyncMock())
    rich = SimpleNamespace(rich=AsyncMock(return_value=True))
    run_async(services.service_detail(callback, ACTOR, domain, rich))
    assert isinstance(rendered.await_args.kwargs["rich"], p.Screen)
    classic = SimpleNamespace(rich=AsyncMock(return_value=False))
    run_async(services.service_detail(callback, ACTOR, domain, classic))
    assert rendered.await_args.kwargs["rich"] is None


# ---------------------------------------------------------------- referral notices


class EditingSender(FakeSender):
    """A Telegram stand-in that also edits; `edit_errors` fail edits in order."""

    def __init__(self, errors=None, edit_errors=None):
        super().__init__(errors)
        self.edits: list[tuple[int, int, object]] = []
        self.edit_errors = list(edit_errors or [])

    async def edit_notice(self, chat_id, message_id, item):
        if self.edit_errors:
            error = self.edit_errors.pop(0)
            if error is not None:
                raise error
        self.edits.append((chat_id, message_id, item))


def bad(text):
    return TelegramBadRequest(method=MagicMock(), message=text)


def _people(engine, *telegram_ids):
    with Session(engine) as s, s.begin():
        return [
            VerifiedCustomerPrincipal(link_telegram_identity(s, telegram_id=value).user_id)
            for value in telegram_ids
        ]


def _invite(engine, domain, referrer, telegram_id):
    """A new customer opens the invite link and completes onboarding (membership passed)."""
    (new,) = _people(engine, telegram_id)
    with Session(engine) as s, s.begin():
        token = referrals.invitation(s, referrer)
    domain.attribute_referral(new, token)
    assert domain.onboarding(new, None) is True
    return new


def _notice(engine, user_id, kind):
    with Session(engine) as s:
        return s.scalar(
            select(ReferralNotice).where(
                ReferralNotice.referrer_user_id == user_id, ReferralNotice.kind == kind
            )
        )


def _texts(sender):
    return [item.text for _, item in sender.sent] + [item.text for _, _, item in sender.edits]


def test_invites_count_once_aggregate_in_one_message_and_open_a_new_window(
    engine, bootstrap_config, db_clock
):
    db_clock.freeze()
    drain(engine)
    domain = BotDomain(engine, bootstrap_config)
    (referrer,) = _people(engine, 70001)
    first = _invite(engine, domain, referrer, 70002)
    # A repeated /start, a second onboarding or a second link never counts again.
    assert domain.onboarding(first, None) is False
    with Session(engine) as s, s.begin():
        referrals.joined_notice(s, first.user_id)
    sender = EditingSender()
    run(engine, sender)
    assert len(sender.sent) == 1 and not sender.edits
    chat, message = sender.sent[0]
    assert chat == 70001 and "یک کاربر جدید" in message.text and not message.buttons
    db_clock.advance(20 * 60)
    _invite(engine, domain, referrer, 70003)
    _invite(engine, domain, referrer, 70004)
    run(engine, sender)
    assert len(sender.sent) == 1 and len(sender.edits) == 2
    assert all(edit[1] == 1001 for edit in sender.edits)  # the same message, edited
    assert "3 کاربر جدید" in sender.edits[-1][2].text
    notice = _notice(engine, referrer.user_id, "invite")
    assert notice.item_count == 3 and notice.status == "sent"
    # The window is fixed: 61 minutes after it opened, the next invite is a new message.
    db_clock.advance(41 * 60 + 1)
    _invite(engine, domain, referrer, 70005)
    run(engine, sender)
    assert len(sender.sent) == 2 and "یک کاربر جدید" in sender.sent[1][1].text
    assert _notice(engine, referrer.user_id, "invite").item_count == 1
    # No identity of an invited customer is ever shown.
    assert not any(str(value) in " ".join(_texts(sender)) for value in (70002, 70003, 70004))
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(ReferralNoticeItem)) == 4
        assert (
            s.scalar(
                select(func.count())
                .select_from(OutboxEvent)
                .where(OutboxEvent.event_type == "referral.joined")
            )
            == 4
        )


def test_unattributed_onboarding_and_invalid_invites_send_nothing(engine, bootstrap_config):
    drain(engine)
    domain = BotDomain(engine, bootstrap_config)
    referrer, other = _people(engine, 70101, 70102)
    assert domain.onboarding(other, None) is True  # no referral: no invite notice
    with Session(engine) as s, s.begin():
        # A forged intent whose relationship points elsewhere is skipped at send time.
        enqueue(
            s,
            event_type="referral.joined",
            aggregate_type="user",
            aggregate_id=referrer.user_id,
            payload={"referee_id": str(other.user_id), "template": "referral_joined"},
            deduplication_key=f"test.forged.{uuid4()}",
        )
    sender = EditingSender()
    run(engine, sender)
    assert sender.sent == [] and _notice(engine, referrer.user_id, "invite") is None


def test_retry_restart_busy_claim_and_deleted_message_never_double_count(
    engine, bootstrap_config, db_clock
):
    db_clock.freeze()
    drain(engine)
    domain = BotDomain(engine, bootstrap_config)
    (referrer,) = _people(engine, 70201)
    _invite(engine, domain, referrer, 70202)
    # A transient Telegram failure: counted once, retried later, still one message.
    sender = EditingSender(errors=[TelegramNetworkError(method=MagicMock(), message="down")])
    run(engine, sender)
    assert sender.sent == [] and _notice(engine, referrer.user_id, "invite").item_count == 1
    db_clock.advance(61)
    run(engine, sender)
    assert len(sender.sent) == 1 and _notice(engine, referrer.user_id, "invite").item_count == 1
    # Another worker holds the window message: the next invite waits instead of racing.
    with Session(engine) as s, s.begin():
        notice = s.get(ReferralNotice, _notice(engine, referrer.user_id, "invite").id)
        notice.status, notice.claim_token = "sending", uuid4()
        notice.claim_until = db_clock.value + timedelta(minutes=5)
    _invite(engine, domain, referrer, 70203)
    run(engine, sender)
    assert len(sender.sent) == 1 and sender.edits == []
    assert _notice(engine, referrer.user_id, "invite").item_count == 1
    # The other worker crashed: once its lease ends, the waiting invite edits the message.
    db_clock.advance(6 * 60)
    run(engine, sender)
    assert len(sender.edits) == 1 and "2 کاربر جدید" in sender.edits[0][2].text
    # The customer deleted the message: one replacement, with the full window count.
    sender.edit_errors = [bad("Bad Request: message to edit not found")]
    _invite(engine, domain, referrer, 70204)
    run(engine, sender)
    assert len(sender.sent) == 2 and "3 کاربر جدید" in sender.sent[1][1].text
    notice = _notice(engine, referrer.user_id, "invite")
    assert notice.item_count == 3 and notice.telegram_message_id == 1002


def test_crash_after_counting_is_uncertain_not_resent_and_totals_survive(
    engine, bootstrap_config, db_clock
):
    db_clock.freeze()
    drain(engine)
    domain = BotDomain(engine, bootstrap_config)
    (referrer,) = _people(engine, 70301)
    _invite(engine, domain, referrer, 70302)
    from flexvpn.outbox import claim_events

    (claim,) = claim_events(engine, limit=10, lease=timedelta(minutes=5))
    delivery.plan(engine, claim)
    with Session(engine) as s:
        row_id = s.scalar(
            select(NotificationDelivery.id).where(NotificationDelivery.event_id == claim.event_id)
        )
    assert delivery._start(engine, claim, row_id) is not None  # committed, then "crash"
    db_clock.advance(10 * 60)
    sender = EditingSender()
    run(engine, sender)
    assert sender.sent == []  # an unconfirmed send is never repeated
    with Session(engine) as s:
        assert s.get(NotificationDelivery, row_id).status == "uncertain"
    _invite(engine, domain, referrer, 70303)
    run(engine, sender)
    assert len(sender.sent) == 1 and "2 کاربر جدید" in sender.sent[0][1].text


def _paid_purchase(engine, data, setup, owner):
    with Session(engine) as s, s.begin():
        grant(s, owner, data.actor.user_id, 100000)
        order = make_order(s, data)
        apply(s, data, order.id)
        fund(s, data, order.id)
        view = payments.create_attempt(
            s, data.actor, order.id, key=str(uuid4()), verification=_availability(s, order.id)
        )
    accept_bank(engine, data, setup, owner, view)
    return order.id


def _availability(session, order_id):
    from paid_fixtures import availability

    return availability(session, order_id)


def test_commissions_aggregate_the_credited_total_with_one_buy_button(
    engine, data, setup, phase2_owner, db_clock
):
    with Session(engine) as s, s.begin():
        referrals.assign_referrer(s, data.actor, referrals.invitation(s, data.recipient))
        referrals.publish_rate(
            s, phase2_owner.principal, key="rate", data=referrals.ReferralRateInput(rate_bps=1000)
        )
        discount(s, phase2_owner)
    drain(engine)
    db_clock.freeze()
    _paid_purchase(engine, data, setup, phase2_owner)
    sender = EditingSender()
    run(engine, sender)
    earned = [item for _, item in sender.sent if item.key == "referral_earned"]
    assert len(earned) == 1
    assert "3,500 تومان" in earned[0].text.replace("3500", "3,500")
    assert earned[0].buttons == ((("خرید سرویس", "menu:buy", "callback"),),)
    db_clock.advance(5 * 60)
    _paid_purchase(engine, data, setup, phase2_owner)
    run(engine, sender)
    edits = [item for _, _, item in sender.edits if item.key == "referral_earned"]
    assert len(edits) == 1
    # The credited commission (2 × 35,000 rial), never sales totals or the wallet balance.
    assert "2 خرید" in edits[0].text and "7,000 تومان" in edits[0].text
    assert edits[0].buttons == ((("خرید سرویس", "menu:buy", "callback"),),)
    notice = _notice(engine, data.recipient.user_id, "commission")
    assert notice.item_count == 2 and notice.total_rial == 70000
    # An intent that names no credited commission (unknown order) never counts.
    with Session(engine) as s, s.begin():
        enqueue(
            s,
            event_type="referral.earned",
            aggregate_type="user",
            aggregate_id=data.recipient.user_id,
            payload={"rate_bps": 1000, "amount_rial": 99990, "template": "referral_earned"},
            deduplication_key=f"referral.earned.{uuid4()}",
        )
    run(engine, sender)
    assert _notice(engine, data.recipient.user_id, "commission").total_rial == 70000


def test_commission_text_keeps_fractional_toman():
    text = referrals.commission_detail(count=3, total_rial=12345)
    assert "1,234.5 تومان" in text and "3 خرید" in text


def test_invite_and_commission_windows_are_independent(
    engine, data, setup, phase2_owner, bootstrap_config, db_clock
):
    with Session(engine) as s, s.begin():
        referrals.assign_referrer(s, data.actor, referrals.invitation(s, data.recipient))
        referrals.publish_rate(
            s, phase2_owner.principal, key="rate", data=referrals.ReferralRateInput(rate_bps=1000)
        )
        discount(s, phase2_owner)
    drain(engine)
    db_clock.freeze()
    domain = BotDomain(engine, bootstrap_config)
    _invite(engine, domain, data.recipient, 70402)
    _paid_purchase(engine, data, setup, phase2_owner)
    sender = EditingSender()
    run(engine, sender)
    keys = [item.key for _, item in sender.sent if item.key and item.key.startswith("referral")]
    assert sorted(keys) == ["referral_earned", "referral_joined"] and not sender.edits
    invite = _notice(engine, data.recipient.user_id, "invite")
    commission = _notice(engine, data.recipient.user_id, "commission")
    assert invite.telegram_message_id != commission.telegram_message_id
    assert (invite.item_count, commission.item_count, commission.total_rial) == (1, 1, 35000)


# ---------------------------------------------------------------- Rich first login


def _message(chat_id=880001, *, rich_error=None):
    sent = iter(range(500, 600))
    message = MagicMock()
    message.chat = SimpleNamespace(id=chat_id)
    message.from_user = SimpleNamespace(id=chat_id)
    if rich_error is None:
        message.answer_rich = AsyncMock(
            side_effect=lambda *a, **k: SimpleNamespace(message_id=next(sent))
        )
    else:
        message.answer_rich = AsyncMock(side_effect=rich_error)
    message.answer = AsyncMock(side_effect=lambda *a, **k: SimpleNamespace(message_id=next(sent)))
    return message


def _preference(engine, user_id):
    with Session(engine) as s:
        return s.get(TelegramPresentationPreference, user_id)


@pytest.fixture
def new_customer(engine, bootstrap_config):
    modes.clear()
    domain = BotDomain(engine, bootstrap_config)
    domain.rich_default_new_customers = True
    (person,) = _people(engine, 880001)
    yield domain, person
    modes.clear()


def test_rich_preview_is_sent_once_with_an_independent_classic_question(new_customer, engine):
    domain, person = new_customer
    message = _message()
    run_async(start.first_login_preview(message, domain, person))
    message.answer_rich.assert_awaited_once()
    markup = message.answer.await_args.kwargs["reply_markup"]
    labels = [(_plain(b.text), b.callback_data) for b in _buttons(markup)]
    assert labels == [
        ("نمایش درست است", "richpv:ok"),
        ("بازگشت به حالت کلاسیک", "richpv:classic"),
    ]
    # The question is ordinary classic HTML, not a Rich Message.
    assert "<b>آیا پیام نمونهٔ بالا درست نمایش داده می‌شود؟</b>" in message.answer.await_args.args[0]
    stored = _preference(engine, person.user_id)
    assert stored.rich_messages and stored.rich_preview_sent_at is not None
    assert (stored.rich_preview_message_id, stored.rich_question_message_id) == (500, 501)
    # A repeated /start, a restart (cache cleared) or another device: never again.
    modes.clear()
    again = _message()
    run_async(start.first_login_preview(again, domain, person))
    again.answer_rich.assert_not_awaited() and again.answer.assert_not_awaited()
    assert asyncio.run(modes.rich(engine, person.user_id, 880001)) is True


@pytest.mark.parametrize(
    ("data", "rich", "choice"),
    [("richpv:ok", True, "confirmed"), ("richpv:classic", False, "classic")],
)
def test_preview_choice_is_stored_and_cleans_up_after_the_decision(
    new_customer, engine, monkeypatch, data, rich, choice
):
    domain, person = new_customer
    run_async(start.first_login_preview(_message(), domain, person))
    dashboard = AsyncMock()
    monkeypatch.setattr(start, "show_dashboard", dashboard)
    bot = SimpleNamespace(delete_message=AsyncMock())
    question = MagicMock(spec=start.Message)
    question.message_id = 501
    callback = SimpleNamespace(
        id=f"pv-{choice}",
        data=data,
        from_user=SimpleNamespace(id=880001),
        message=question,
        answer=AsyncMock(),
    )
    run_async(start.rich_preview_choice(callback, bot, person, domain))

    async def settled():
        await start.background.__globals__["settle"]()

    run_async(settled())
    stored = _preference(engine, person.user_id)
    assert stored.rich_messages is rich and stored.rich_preview_choice == choice
    # Only the sample is deleted; the question message becomes the Home screen.
    bot.delete_message.assert_awaited_once_with(880001, 500)
    dashboard.assert_awaited_once()
    modes.clear()
    assert asyncio.run(modes.rich(engine, person.user_id, 880001)) is rich
    # A second tap is harmless: nothing left to delete, the choice stays applied.
    callback.id = f"pv-{choice}-again"
    run_async(start.rich_preview_choice(callback, bot, person, domain))
    run_async(settled())
    bot.delete_message.assert_awaited_once()


def test_rejected_rich_preview_keeps_classic_and_sends_no_question(new_customer, engine):
    domain, person = new_customer
    message = _message(rich_error=bad("Bad Request: RICH_MESSAGE_INVALID"))
    run_async(start.first_login_preview(message, domain, person))
    message.answer.assert_not_awaited()
    stored = _preference(engine, person.user_id)
    assert stored.rich_messages is False and stored.rich_preview_choice == "rejected"
    assert asyncio.run(modes.rich(engine, person.user_id, 880001)) is False


def test_premium_emoji_rejection_is_not_a_rich_rejection(new_customer, engine):
    domain, person = new_customer
    message = _message()
    sent = SimpleNamespace(message_id=600)
    message.answer_rich = AsyncMock(side_effect=[bad("Bad Request: DOCUMENT_INVALID emoji"), sent])
    try:
        run_async(start.first_login_preview(message, domain, person))
    finally:
        p.appearance.reset()
    assert message.answer_rich.await_count == 2
    message.answer.assert_awaited_once()
    assert _preference(engine, person.user_id).rich_messages is True


def test_failed_question_never_leaves_rich_on_without_the_escape(new_customer, engine):
    domain, person = new_customer
    message = _message()
    message.answer = AsyncMock(side_effect=TelegramNetworkError(method=MagicMock(), message="x"))
    message.bot = SimpleNamespace(delete_message=AsyncMock())
    run_async(start.first_login_preview(message, domain, person))
    run_async(start.background.__globals__["settle"]())
    stored = _preference(engine, person.user_id)
    assert stored.rich_messages is False and stored.rich_preview_choice == "rejected"
    message.bot.delete_message.assert_awaited_once_with(880001, 500)


def test_classic_button_works_without_any_preview_record(new_customer, engine, monkeypatch):
    domain, person = new_customer
    monkeypatch.setattr(start, "show_dashboard", AsyncMock())
    callback = SimpleNamespace(
        id="pv-orphan",
        data="richpv:classic",
        from_user=SimpleNamespace(id=880001),
        message=None,
        answer=AsyncMock(),
    )
    run_async(start.rich_preview_choice(callback, SimpleNamespace(), person, domain))
    assert _preference(engine, person.user_id).rich_messages is False


def test_existing_preferences_and_rollout_switch_are_respected(new_customer, engine):
    domain, person = new_customer
    with Session(engine) as s, s.begin():
        s.add(TelegramPresentationPreference(user_id=person.user_id, rich_messages=False))
    message = _message()
    run_async(start.first_login_preview(message, domain, person))
    message.answer_rich.assert_not_awaited()
    assert _preference(engine, person.user_id).rich_preview_sent_at is None
    (other,) = _people(engine, 880002)
    domain.rich_default_new_customers = False
    message = _message(880002)
    run_async(start.first_login_preview(message, domain, other))
    message.answer_rich.assert_not_awaited()
    assert _preference(engine, other.user_id) is None  # still classic by absence


def test_start_shows_home_then_the_preview_only_on_first_onboarding(
    new_customer, engine, monkeypatch
):
    domain, person = new_customer
    calls: list[str] = []
    monkeypatch.setattr(start, "ensure_current_membership", AsyncMock(return_value=True))
    monkeypatch.setattr(
        start, "show_dashboard", AsyncMock(side_effect=lambda *a, **k: calls.append("home"))
    )
    monkeypatch.setattr(
        start, "first_login_preview", AsyncMock(side_effect=lambda *a: calls.append("preview"))
    )
    monkeypatch.setattr(start, "discard_input", lambda message: None)
    message = _message()
    message.text = "/start"
    run_async(start.command_start(message, object(), person, domain))
    run_async(start.command_start(message, object(), person, domain))
    assert calls == ["home", "preview", "home"]


def test_preview_claim_is_atomic_under_concurrency(new_customer, engine):
    _, person = new_customer
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(4) as pool:
        results = list(
            pool.map(lambda _: preferences.claim_preview(engine, person.user_id), range(8))
        )
    assert results.count(True) == 1


def test_common_dashboard_keys_include_more():
    assert "more" in common.MAIN_MENU_EMOJI_KEYS and "more" in DEFAULT_EMOJIS


# ---------------------------------------------------------------- referral refunds (V1)


def _rated_referral(engine, data, owner):
    with Session(engine) as s, s.begin():
        referrals.assign_referrer(s, data.actor, referrals.invitation(s, data.recipient))
        referrals.publish_rate(
            s, owner.principal, key="rate", data=referrals.ReferralRateInput(rate_bps=1000)
        )


def _refund(engine, owner, order_id, *, approve):
    from test_refunds import CARD

    from flexvpn import refunds

    with Session(engine) as s, s.begin():
        refund_id = refunds.request_refund(
            s,
            owner.principal,
            order_id,
            key=str(uuid4()),
            category="SERVICE_NOT_DELIVERED",
            card=CARD,
        )
        if approve is not None:
            refunds.review_refund(
                s,
                owner.principal,
                refund_id,
                key=str(uuid4()),
                approve=approve,
                reason=None if approve else "Synthetic rejection",
            )


def _bank_order(engine, setup, data, owner):
    """`test_refunds.bank_order` with a fresh receipt per order (it reuses one key)."""
    import test_refunds
    from test_payments import submit

    def fresh(engine_, setup_, data_, view):
        content = b"\x89PNG\r\n\x1a\n" + uuid4().bytes
        return submit(engine_, setup_, data_, view, key=str(uuid4()), content=content)

    original, test_refunds.submit = test_refunds.submit, fresh
    try:
        return test_refunds.bank_order(engine, setup, data, owner)
    finally:
        test_refunds.submit = original


def _commission_messages(sender):
    sent = [item for _, item in sender.sent if item.key == "referral_earned"]
    edits = [item for _, _, item in sender.edits if item.key == "referral_earned"]
    return sent, edits


def test_refund_finalized_before_the_notice_is_never_counted(engine, setup, data, phase2_owner):
    _rated_referral(engine, data, phase2_owner)
    order_id = _bank_order(engine, setup, data, phase2_owner)
    _refund(engine, phase2_owner, order_id, approve=True)  # commission recovered first
    sender = EditingSender()
    run(engine, sender)
    run(engine, sender)
    assert _commission_messages(sender) == ([], [])
    assert _notice(engine, data.recipient.user_id, "commission") is None
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(ReferralNoticeItem)) == 0
        # The intent itself is settled, not stuck: nothing for the referrer, nothing retried.
        event = s.scalar(select(OutboxEvent).where(OutboxEvent.event_type == "referral.earned"))
        assert event.status == "completed"


@pytest.mark.parametrize("approve", [None, False])
def test_open_or_rejected_refund_keeps_the_credited_commission_notice(
    engine, setup, data, phase2_owner, approve
):
    _rated_referral(engine, data, phase2_owner)
    order_id = _bank_order(engine, setup, data, phase2_owner)
    _refund(engine, phase2_owner, order_id, approve=approve)  # nothing recovered (yet)
    sender = EditingSender()
    run(engine, sender)
    sent, _ = _commission_messages(sender)
    assert len(sent) == 1 and "5000 تومان" in sent[0].text
    notice = _notice(engine, data.recipient.user_id, "commission")
    assert (notice.item_count, notice.total_rial) == (1, 50000)


def test_refund_after_the_notice_neither_recounts_nor_sends_again(
    engine, setup, data, phase2_owner, db_clock
):
    _rated_referral(engine, data, phase2_owner)
    drain(engine)
    db_clock.freeze()
    first = _bank_order(engine, setup, data, phase2_owner)
    sender = EditingSender()
    run(engine, sender)
    assert len(_commission_messages(sender)[0]) == 1
    _refund(engine, phase2_owner, first, approve=True)
    db_clock.advance(120)
    run(engine, sender)
    run(engine, sender)
    sent, edits = _commission_messages(sender)
    assert len(sent) == 1 and edits == []  # the refund is its own notice to the buyer
    notice = _notice(engine, data.recipient.user_id, "commission")
    assert (notice.item_count, notice.total_rial) == (1, 50000)
    # The next real commission in the same window adds only its own credited amount.
    _bank_order(engine, setup, data, phase2_owner)
    run(engine, sender)
    sent, edits = _commission_messages(sender)
    assert len(sent) == 1 and len(edits) == 1 and "10,000 تومان" in edits[0].text
    notice = _notice(engine, data.recipient.user_id, "commission")
    assert (notice.item_count, notice.total_rial) == (2, 100000)


# ---------------------------------------------------------------- delivery audit (V2)


def test_rejected_edit_is_recorded_failed_releases_the_window_and_keeps_counts(
    engine, bootstrap_config, db_clock
):
    db_clock.freeze()
    drain(engine)
    domain = BotDomain(engine, bootstrap_config)
    (referrer,) = _people(engine, 70501)
    _invite(engine, domain, referrer, 70502)
    sender = EditingSender(edit_errors=[bad("Bad Request: MESSAGE_ID_INVALID")])
    run(engine, sender)
    _invite(engine, domain, referrer, 70503)
    run(engine, sender)
    with Session(engine) as s:
        failed = s.scalars(
            select(NotificationDelivery).where(NotificationDelivery.status == "failed")
        ).all()
    # Observable: a failed row with its classified code (ops counts failed/uncertain rows).
    assert [(row.status, row.error_code) for row in failed] == [("failed", "telegram.bad_request")]
    notice = _notice(engine, referrer.user_id, "invite")
    assert notice.status == "sent" and notice.claim_token is None and notice.item_count == 2
    assert len(sender.sent) == 1 and sender.edits == []  # no extra message for this rejection
    _invite(engine, domain, referrer, 70504)
    run(engine, sender)
    assert len(sender.edits) == 1 and "3 کاربر جدید" in sender.edits[0][2].text


class SlowSender(EditingSender):
    async def send(self, chat_id, item):
        await asyncio.sleep(0.6)
        return await super().send(chat_id, item)


def test_two_workers_never_race_one_window(engine, bootstrap_config, db_clock):
    from concurrent.futures import ThreadPoolExecutor

    db_clock.freeze()
    drain(engine)
    domain = BotDomain(engine, bootstrap_config)
    (referrer,) = _people(engine, 70601)
    _invite(engine, domain, referrer, 70602)
    _invite(engine, domain, referrer, 70603)
    sender = SlowSender()

    def worker(_):
        return run(engine, sender, limit=1)

    with ThreadPoolExecutor(2) as pool:
        list(pool.map(worker, range(2)))
    # One worker sent while the other found the window claimed and waited (no second message).
    assert len(sender.sent) == 1 and sender.edits == []
    assert _notice(engine, referrer.user_id, "invite").item_count == 1
    db_clock.advance(10)
    run(engine, sender)
    assert len(sender.sent) == 1 and len(sender.edits) == 1
    assert "2 کاربر جدید" in sender.edits[0][2].text
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(ReferralNoticeItem)) == 2


def test_a_reclaimed_event_is_counted_once(engine, bootstrap_config, db_clock):
    """An outbox lease that expires mid-delivery lets another worker claim the same intent."""
    from flexvpn.outbox import claim_events

    db_clock.freeze()
    drain(engine)
    domain = BotDomain(engine, bootstrap_config)
    (referrer,) = _people(engine, 70701)
    _invite(engine, domain, referrer, 70702)
    (claim,) = claim_events(engine, limit=10, lease=timedelta(seconds=30))
    db_clock.advance(31)  # the first worker stalls past its lease; a second one claims it
    (again,) = claim_events(engine, limit=10, lease=timedelta(seconds=30))
    assert again.event_id == claim.event_id and again.token != claim.token
    sender = EditingSender()
    run_async(delivery.deliver(engine, sender, claim, delivery.BatchResult()))
    run_async(delivery.deliver(engine, sender, again, delivery.BatchResult()))
    assert len(sender.sent) == 1 and sender.edits == []
    assert _notice(engine, referrer.user_id, "invite").item_count == 1


# ---------------------------------------------------------------- Rich preview end to end (V3)


class RecordingCleaner:
    """Stands in for chat_retention.Cleaner: records every message it is asked to remove."""

    def __init__(self):
        self.removed: list[int] = []
        self.shown_ids: list[int] = []

    def shown(self, chat_id, message_id, retire=()):
        self.shown_ids.append(message_id)
        self.removed.extend(retire)

    def retire(self, chat_id, message_id):
        self.removed.append(message_id)

    def later(self, chat_id, message_id, category):
        self.removed.append(message_id)

    def discard_input(self, chat_id, message_id):
        self.removed.append(message_id)


@pytest.mark.parametrize("cleaner", [False, True])
def test_preview_survives_navigation_and_cleanup_until_the_decision(
    engine, bootstrap_config, phase2_owner, fsm_storage, cleaner
):
    from bot_harness import Harness

    from flexvpn.telegram_bot import ui

    modes.clear()
    domain = BotDomain(engine, bootstrap_config)
    domain.rich_default_new_customers = True
    recorder = RecordingCleaner()
    if cleaner:
        ui.configure_cleanup(recorder)
    user = 880101

    async def scenario():
        h = Harness(engine, domain)
        await h.text(user, "/start")
        names = [c.method for c in h.session.calls]
        assert names.count("SendRichMessage") == 1
        rich = h.session.named("SendRichMessage")[0]
        question = [c for c in h.session.named("SendMessage") if "richpv:ok" in str(c.params)]
        assert len(question) == 1
        # Home first, then the sample, then the plain question: ids grow in that order.
        sends = [c.method for c in h.session.calls if c.method.startswith("Send")]
        assert sends == ["SendPhoto", "SendRichMessage", "SendMessage"]
        sample_id, question_id = 5001, 5002  # FakeSession numbers messages from 5000
        assert "rich_message" in rich.params
        # Ordinary use before deciding: navigation, a typed command, a repeated /start.
        await h.press(user, "menu:services", message_id=5000)
        await h.press(user, "nav:home", message_id=5003)
        await h.press(user, "menu:more", message_id=5003)
        await h.text(user, "/start")
        removed = {c.params.get("message_id") for c in h.session.named("DeleteMessage")}
        removed |= {
            i for c in h.session.named("DeleteMessages") for i in c.params.get("message_ids", [])
        }
        disarmed = {c.params.get("message_id") for c in h.session.named("EditMessageReplyMarkup")}
        assert not {sample_id, question_id} & (removed | disarmed | set(recorder.removed))
        assert h.session.named("SendRichMessage").__len__() == 1  # never a second preview
        await h.press(user, "richpv:classic", message_id=question_id)
        deleted = {c.params.get("message_id") for c in h.session.named("DeleteMessage")}
        assert sample_id in deleted and question_id not in deleted

    try:
        asyncio.run(scenario())
    finally:
        ui.configure_cleanup(None)
        modes.clear()
    with Session(engine) as s:
        user_id = s.scalar(
            select(TelegramPresentationPreference.user_id).where(
                TelegramPresentationPreference.rich_preview_choice.is_not(None)
            )
        )
        stored = s.get(TelegramPresentationPreference, user_id)
    assert stored.rich_messages is False and stored.rich_preview_choice == "classic"


def test_membership_recheck_shows_the_preview_on_first_onboarding(new_customer, monkeypatch):
    domain, person = new_customer
    calls: list[str] = []
    monkeypatch.setattr(start, "ensure_current_membership", AsyncMock(return_value=True))
    monkeypatch.setattr(
        start, "show_dashboard", AsyncMock(side_effect=lambda *a, **k: calls.append("home"))
    )
    monkeypatch.setattr(
        start, "first_login_preview", AsyncMock(side_effect=lambda *a: calls.append("preview"))
    )
    screen = MagicMock(spec=start.Message)
    callback = SimpleNamespace(id="recheck", data="membership:recheck", message=screen)
    run_async(start.membership_recheck(callback, object(), person, domain))
    run_async(start.membership_recheck(callback, object(), person, domain))
    assert calls == ["home", "preview", "home"]
    assert start.first_login_preview.await_args.args[0] is screen


def test_unknown_rich_method_disables_rich_everywhere_and_stays_classic(new_customer, engine):
    from aiogram.exceptions import TelegramNotFound

    domain, person = new_customer
    message = _message(rich_error=TelegramNotFound(method=MagicMock(), message="Not Found"))
    run_async(start.first_login_preview(message, domain, person))
    message.answer.assert_not_awaited()
    assert _preference(engine, person.user_id).rich_preview_choice == "rejected"
    assert modes.blocked(123456789)  # an unknown method disables Rich for the whole process


def test_classic_command_works_while_the_preview_is_pending(new_customer, engine, monkeypatch):
    domain, person = new_customer
    run_async(start.first_login_preview(_message(), domain, person))
    monkeypatch.setattr(start, "edit_or_send", AsyncMock())
    command = _message()
    run_async(start.rich_off(command, person, domain))
    assert _preference(engine, person.user_id).rich_messages is False
    # The pending question's classic button still works afterwards and cleans up the sample.
    monkeypatch.setattr(start, "show_dashboard", AsyncMock())
    bot = SimpleNamespace(delete_message=AsyncMock())
    callback = SimpleNamespace(
        id="pv-late",
        data="richpv:classic",
        from_user=SimpleNamespace(id=880001),
        message=None,
        answer=AsyncMock(),
    )
    run_async(start.rich_preview_choice(callback, bot, person, domain))
    run_async(start.background.__globals__["settle"]())
    stored = _preference(engine, person.user_id)
    assert stored.rich_messages is False and stored.rich_preview_choice == "classic"
    assert {c.args[1] for c in bot.delete_message.await_args_list} == {500, 501}
