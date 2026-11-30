# ruff: noqa: F811
"""Issue #95 stage 1: one membership path for every customer action, navigation after
decisions, gift recipient errors, admin self-tests and the refresh button."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from aiogram.types import ChatMemberLeft, User
from bot_harness import Call, Harness, detached_routers, fsm_storage  # noqa: F401
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_phase4a_bot import phase_data  # noqa: F401

from flexvpn import test_offers
from flexvpn.customer_controls import (
    Channel,
    ChannelConfiguration,
    MembershipRequired,
    require_membership,
    save_configuration,
)
from flexvpn.identity import link_telegram_identity
from flexvpn.models import (
    AdminAuditLog,
    MembershipCheck,
    ProductProviderMapping,
    ProviderPoll,
    TestGrant,
    TestOfferReset,
)
from flexvpn.telegram_bot.callbacks import pack_uuid
from flexvpn.telegram_bot.routers import common, services

CUSTOMER = 700000001
RECIPIENT = 700000222


# ------------------------------------------------------------------ fixtures


def _channels(engine, owner, actor, *, check: str | None) -> None:
    """Required channels on; the customer's last check is `expired`, `failed` or absent."""
    with Session(engine) as s, s.begin():
        config_id = save_configuration(
            s,
            owner.principal,
            key="channels",
            data=ChannelConfiguration(
                enabled=True,
                channels=[Channel(chat_id=-1001, title="News", join_url="https://t.me/example1")],
            ),
        )
        if check is not None:
            at = datetime.now(UTC) - timedelta(hours=1)
            s.add(
                MembershipCheck(
                    user_id=actor.user_id,
                    configuration_id=config_id,
                    verified=check == "expired",
                    checked_at=at,
                    valid_until=at + timedelta(minutes=5),
                )
            )


def _leaves(h: Harness) -> None:
    """Telegram now says the customer left the channel."""
    original = h.session.make_request

    async def make_request(bot, method, timeout=None):
        if type(method).__name__ == "GetChatMember":
            h.session.calls.append(Call("GetChatMember", method.model_dump(exclude_none=True)))
            return ChatMemberLeft(user=User(id=CUSTOMER, is_bot=False, first_name="c"))
        return await original(bot, method, timeout)

    h.session.make_request = make_request  # type: ignore[method-assign]


def _poll(engine, sub_id) -> None:
    with Session(engine) as s, s.begin():
        if s.get(ProviderPoll, sub_id) is None:
            s.add(ProviderPoll(subscription_id=sub_id, next_poll_at=datetime.now(UTC)))


def _requested(engine, sub_id):
    with Session(engine) as s:
        return s.get(ProviderPoll, sub_id).refresh_requested_at


# ------------------------------------------------------------------ the shared membership path


def test_member_call_rechecks_a_lapsed_cache_once_then_continues(monkeypatch):
    checks = AsyncMock(return_value="member")
    monkeypatch.setattr(common, "check_telegram_membership", checks)
    call = MagicMock(side_effect=[MembershipRequired(), "done"])
    event = SimpleNamespace()
    result = asyncio.run(common.member_call(event, object(), SimpleNamespace(engine=None), 1, call))
    assert result == "done" and call.call_count == 2
    checks.assert_awaited_once()
    assert checks.await_args.kwargs == {"fresh": False}


def test_member_call_with_a_valid_cache_never_asks_telegram(monkeypatch):
    checks = AsyncMock(return_value="member")
    monkeypatch.setattr(common, "check_telegram_membership", checks)
    call = AsyncMock(return_value="done")  # async domain calls (access_link) work the same way
    assert asyncio.run(common.member_call(object(), object(), object(), 1, call, 2)) == "done"
    call.assert_awaited_once_with(1, 2)
    checks.assert_not_awaited()


@pytest.mark.parametrize("state", ["not_member", "unavailable"])
def test_member_call_shows_the_gate_or_retry_notice_and_stops(monkeypatch, state):
    monkeypatch.setattr(common, "check_telegram_membership", AsyncMock(return_value=state))
    gate, notice = AsyncMock(), AsyncMock()
    monkeypatch.setattr(common, "show_membership_gate", gate)
    monkeypatch.setattr(common, "show_membership_unavailable", notice)
    call = MagicMock(side_effect=MembershipRequired())
    domain = SimpleNamespace(engine=None)
    with pytest.raises(common.MembershipGated):
        asyncio.run(common.member_call(object(), object(), domain, 1, call))
    assert call.call_count == 1  # never retried without a verified check
    assert (gate.await_count, notice.await_count) == ((1, 0) if state == "not_member" else (0, 1))


def test_gated_update_ends_silently_and_other_refusals_are_not_membership():
    from flexvpn.telegram_bot.routers import fallback

    event = SimpleNamespace(update=SimpleNamespace(update_id=1), exception=common.MembershipGated())
    assert asyncio.run(fallback.unexpected_error(event)) is True
    assert issubclass(MembershipRequired, PermissionError)  # every domain caller fails closed
    assert not issubclass(common.MembershipGated, PermissionError)  # handlers let it pass


# ------------------------------------------------------------------ item 1: «بروزرسانی»


def test_refresh_after_cache_expiry_rechecks_membership_and_requests_once(
    engine, phase_data, phase2_owner, fsm_storage, monkeypatch
):
    """Owner's evidence: active service, valid poll, verified membership whose valid_until
    passed and no refresh_requested_at. The press re-verifies and requests one fresh read."""
    sub = phase_data.first_service
    _poll(engine, sub)
    _channels(engine, phase2_owner, phase_data.actor, check="expired")
    monkeypatch.setattr(services, "REFRESH_POLL_SECONDS", 0.05)
    monkeypatch.setattr(services, "REFRESH_WAIT_SECONDS", 0.2)
    assert _requested(engine, sub) is None

    async def scenario() -> None:
        h = Harness(engine, phase_data.domain)
        await h.press(CUSTOMER, f"svc-rf:{pack_uuid(sub)}")
        assert len(h.session.named("GetChatMember")) == 1
        alerts = [a.get("text") or "" for a in h.answers()]
        assert not any("فعلاً ممکن نیست" in text for text in alerts)
        first = _requested(engine, sub)
        assert first is not None
        # The renewed check is reused; a second press within the cooldown coalesces.
        await h.press(CUSTOMER, f"svc-rf:{pack_uuid(sub)}", message_id=901)
        assert len(h.session.named("GetChatMember")) == 1
        assert _requested(engine, sub) == first

    asyncio.run(scenario())


def test_refresh_by_a_member_who_left_shows_the_gate_and_requests_nothing(
    engine, phase_data, phase2_owner, fsm_storage
):
    sub = phase_data.first_service
    _poll(engine, sub)
    _channels(engine, phase2_owner, phase_data.actor, check="expired")

    async def scenario() -> None:
        h = Harness(engine, phase_data.domain)
        _leaves(h)
        await h.press(CUSTOMER, f"svc-rf:{pack_uuid(sub)}")
        assert "عضویت در کانال" in h.last_text() and "membership:recheck" in h.buttons()
        assert h.answers()[0]["text"] == common.MEMBERSHIP_ALERT

    asyncio.run(scenario())
    assert _requested(engine, sub) is None


def test_telegram_failure_is_a_retry_notice_not_a_join_gate(
    engine, phase_data, phase2_owner, fsm_storage
):
    sub = phase_data.first_service
    _poll(engine, sub)
    _channels(engine, phase2_owner, phase_data.actor, check="expired")

    async def scenario() -> None:
        h = Harness(engine, phase_data.domain)
        h.session.fail["GetChatMember"] = RuntimeError("synthetic outage")
        await h.press(CUSTOMER, f"svc-rf:{pack_uuid(sub)}")
        assert h.answers()[0]["text"] == common.MEMBERSHIP_UNAVAILABLE
        assert not any("عضویت در کانال" in text for text in h.session.texts())

    asyncio.run(scenario())
    assert _requested(engine, sub) is None
    with Session(engine) as s, pytest.raises(MembershipRequired):
        require_membership(s, phase_data.actor.user_id)  # still fails closed


# ------------------------------------------------------------------ item 4: gift recipient


def _recipient(engine) -> None:
    with Session(engine) as s, s.begin():
        link_telegram_identity(s, telegram_id=RECIPIENT, username="gift_recipient")


def test_numeric_gift_recipient_resolves_after_the_buyers_cache_expired(
    engine, phase_data, phase2_owner, fsm_storage
):
    _recipient(engine)
    _channels(engine, phase2_owner, phase_data.actor, check="expired")

    async def scenario() -> None:
        h = Harness(engine, phase_data.domain)
        await h.press(CUSTOMER, "gift:start")
        await h.text(CUSTOMER, str(RECIPIENT))
        # The found recipient and the gift plans on one screen (no separate confirm step).
        assert "گیرنده" in h.last_text() and str(RECIPIENT) in h.last_text()
        assert any(data.startswith("gift-plan:") for data in h.buttons())
        assert len(h.session.named("GetChatMember")) == 1

    asyncio.run(scenario())


def test_buyer_membership_is_never_reported_as_a_recipient_problem(
    engine, phase_data, phase2_owner, fsm_storage
):
    _recipient(engine)
    _channels(engine, phase2_owner, phase_data.actor, check="expired")

    async def scenario() -> None:
        h = Harness(engine, phase_data.domain)
        _leaves(h)
        await h.press(CUSTOMER, "gift:start")
        await h.text(CUSTOMER, str(RECIPIENT))
        assert "عضویت در کانال" in h.last_text() and "membership:recheck" in h.buttons()
        assert not any("گیرنده پیدا نشد" in text for text in h.session.texts())

    asyncio.run(scenario())


def test_gift_recipient_errors_are_distinct_without_revealing_other_customers(
    engine, phase_data, fsm_storage
):
    _recipient(engine)

    async def scenario() -> None:
        h = Harness(engine, phase_data.domain)
        await h.press(CUSTOMER, "gift:start")
        await h.text(CUSTOMER, "not a valid id!")
        assert "شناسهٔ عددی تلگرام" in h.last_text() and "menu:buy" in h.buttons()
        await h.text(CUSTOMER, str(CUSTOMER))
        assert "حساب خودتان" in h.last_text()
        # Unknown and existing-but-unavailable recipients share one generic answer.
        await h.text(CUSTOMER, "700000333")
        assert "گیرنده پیدا نشد یا امکان دریافت هدیه ندارد" in h.last_text()
        assert "nav:home" in h.buttons()  # retry by typing, or leave the step

    asyncio.run(scenario())


# ------------------------------------------------------------------ item 6: admin self-tests


def _offer(engine, owner):
    with Session(engine) as session, session.begin():
        mapping = session.scalar(
            select(ProductProviderMapping)
            .where(ProductProviderMapping.profile_id.is_not(None))
            .limit(1)
        )
        offer = test_offers.create_offer(
            session,
            owner.principal,
            test_offers.CreateOfferInput(
                terms=test_offers.TermsInput(
                    display_name="تست مدیر",
                    profile_id=mapping.profile_id,
                    traffic_bytes=1_000_000_000,
                    duration_seconds=86400,
                )
            ),
        )
        return offer.id


def _grants(engine, user_id):
    with Session(engine) as s:
        return s.scalars(select(TestGrant).where(TestGrant.user_id == user_id)).all()


def test_owner_claims_unlimited_independent_tests_double_tap_is_one(
    engine, phase_data, phase2_owner
):
    offer = _offer(engine, phase2_owner)
    domain, owner = phase_data.domain, phase_data.owner_actor
    offers, reason = domain.test_offer_status(owner)
    assert reason == "unlimited" and [o.id for o in offers] == [offer]
    first = domain.claim_test_offer(owner, offer, "aaaaaa")
    again = domain.claim_test_offer(owner, offer, "aaaaaa")  # double tap on one screen
    assert again == type(first)(first.grant_id, repeated=True)
    second = domain.claim_test_offer(owner, offer, "bbbbbb")
    third = domain.claim_test_offer(owner, offer, "cccccc")
    grants = _grants(engine, owner.user_id)
    assert {g.id for g in grants} == {first.grant_id, second.grant_id, third.grant_id}
    assert len({g.reset_generation for g in grants}) == 3
    assert {(g.traffic_bytes, g.duration_seconds) for g in grants} == {(1_000_000_000, 86400)}
    # Still offered after claiming; every extra allowance is an audited record.
    assert domain.test_offer_status(owner)[1] == "unlimited"
    with Session(engine) as s:
        resets = s.scalars(select(TestOfferReset).where(TestOfferReset.user_id == owner.user_id))
        assert [r.reason for r in resets] == [test_offers.SELF_TEST_REASON] * 2
        assert s.scalar(select(func.count()).select_from(AdminAuditLog)) >= 2


def test_ordinary_customer_keeps_one_test_per_offer_even_with_a_nonce(
    engine, phase_data, phase2_owner
):
    offer = _offer(engine, phase2_owner)
    domain, actor = phase_data.domain, phase_data.actor
    assert domain.test_offer_status(actor)[1] == "available"
    first = domain.claim_test_offer(actor, offer, "aaaaaa")
    repeated = domain.claim_test_offer(actor, offer, "bbbbbb")  # a forged nonce changes nothing
    assert repeated.grant_id == first.grant_id and repeated.repeated
    assert len(_grants(engine, actor.user_id)) == 1
    assert domain.test_offer_status(actor) == ([], "used")


def test_admin_test_screen_mints_a_new_intent_per_screen(
    engine, phase_data, phase2_owner, fsm_storage
):
    offer = _offer(engine, phase2_owner)
    owner_telegram = 100000001  # the installation owner's Telegram ID (conftest)

    async def scenario() -> None:
        h = Harness(engine, phase_data.domain)
        await h.press(owner_telegram, "menu:test")
        first = [b for b in h.buttons() if b.startswith("test-claim:")]
        await h.press(owner_telegram, "menu:test", message_id=901)
        second = [b for b in h.buttons() if b.startswith("test-claim:")]
        assert len(first) == len(second) == 1 and first != second
        assert first[0].startswith(f"test-claim:{pack_uuid(offer)}:")
        await h.press(owner_telegram, first[0])
        await h.press(owner_telegram, first[0], message_id=902)  # double tap
        await h.press(owner_telegram, second[0], message_id=903)

    asyncio.run(scenario())
    assert len(_grants(engine, phase_data.owner_actor.user_id)) == 2


# ------------------------------------------------------------------ items 2/3: navigation


def test_rejected_payment_notice_offers_support_and_main_menu():
    from flexvpn import notifications

    review = SimpleNamespace(attempt_id=uuid4(), decision="REJECT")
    review.customer_visible_reason = lambda: "مبلغ نادرست"
    attempt = SimpleNamespace()
    session = MagicMock()
    session.get.side_effect = lambda model, _id: (
        review if model.__name__ == "PaymentReview" else (attempt)
    )
    import flexvpn.payment_review as payment_review
    import flexvpn.payments as payments

    original = (payment_review.payer, payments.attempt_purpose)
    payment_review.payer = lambda _s, _a: uuid4()
    payments.attempt_purpose = lambda _s, _a: (None, "سفارش")
    try:
        resolved = notifications._review_completed(session, SimpleNamespace(aggregate_id=uuid4()))
    finally:
        payment_review.payer, payments.attempt_purpose = original
    _, template, context = resolved
    assert template == "payment_rejected"
    callbacks = [data for row in context.buttons for _, data, _ in row]
    assert callbacks == ["menu:support", "nav:home"]


def test_quick_decision_results_always_offer_queue_and_management_menu(monkeypatch):
    from aiogram.types import Message

    from flexvpn.telegram_bot.routers import admin_quick

    markup = admin_quick.decision_nav()
    assert [b.callback_data for row in markup.inline_keyboard for b in row] == [
        "qp:0",
        "admin:menu",
    ]
    # One-tap decision on a retained notice: the result is a message with that navigation.
    sent = AsyncMock()
    notice = MagicMock(spec=Message)
    notice.answer = sent
    callback = SimpleNamespace(data=f"qk:{pack_uuid(uuid4())}:A:n", message=notice)
    monkeypatch.setattr(admin_quick, "answer", AsyncMock())
    monkeypatch.setattr(admin_quick, "_quick_run", AsyncMock(return_value=None))
    asyncio.run(admin_quick.quick_decision(callback, object(), object(), object()))
    assert sent.await_args.args[0] == admin_quick.QUICK_DONE["ACCEPT"]
    assert sent.await_args.kwargs["reply_markup"] == markup
    # A failure (e.g. already decided by another admin) is never a dead-end alert either.
    monkeypatch.setattr(admin_quick, "_quick_run", AsyncMock(return_value="قبلاً بررسی شده"))
    asyncio.run(admin_quick.quick_decision(callback, object(), object(), object()))
    assert sent.await_args.args[0] == "قبلاً بررسی شده"
    assert sent.await_args.kwargs["reply_markup"] == markup


def test_reason_prompt_cancel_reaches_its_own_draft_and_offers_the_way_back(
    engine, phase_data, fsm_storage
):
    """«انصراف» of the rejection-reason prompt used to be cleared by the navigation middleware
    first and always answered "expired"; now it cancels, with queue and menu buttons."""
    from aiogram.fsm.storage.base import StorageKey

    from flexvpn.telegram_bot.routers.admin_quick import AdminQuick

    async def scenario() -> None:
        h = Harness(engine, phase_data.domain)
        key = StorageKey(bot_id=h.bot.id, chat_id=CUSTOMER, user_id=CUSTOMER)
        await h.storage.set_state(key, AdminQuick.quick_reason.state)
        await h.storage.set_data(key, {"qk": {"review": str(uuid4()), "id": "abcdef"}})
        await h.press(CUSTOMER, "qkc:abcdef")
        assert "لغو شد" in h.last_text()
        assert h.buttons() == ["qp:0", "admin:menu"]
        assert await h.storage.get_state(key) is None

    asyncio.run(scenario())


def test_stale_keyboard_without_an_exit_gets_a_home_button(engine, phase_data, fsm_storage):
    async def scenario() -> None:
        h = Harness(engine, phase_data.domain)
        await h.press(CUSTOMER, "no-such-callback:1")
        edits = h.session.named("EditMessageReplyMarkup")
        assert len(edits) == 1
        rows = edits[0].params["reply_markup"]["inline_keyboard"]
        assert rows[-1][0]["callback_data"] == "nav:home"

    asyncio.run(scenario())
