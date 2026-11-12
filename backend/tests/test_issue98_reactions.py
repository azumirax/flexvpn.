# ruff: noqa: F811
"""Issue #98: Telegram's own reaction (big animation) on five confirmed successes only.

Free test ready ❤, service ready 🎉, paid purchase ❤, credited referral reward ❤ and a stored
support ticket 👍 (on the customer's own message). Never before the final confirmation, never
twice for one event, and never able to change, delay or fail the operation. Mocked Telegram
only (bot_harness / fake senders): these tests prove the wiring, not what Telegram clients
render. Synthetic data only.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
import test_stage4b_order_status as order_status
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
)
from aiogram.methods import SetMessageReaction
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_auto_renew_alerts import active  # noqa: F401
from test_orders_wallet import data, make_order  # noqa: F401
from test_p5_ops import ready, run_ops, status_of  # noqa: F401
from test_payments import setup  # noqa: F401
from test_phase4b_notifications import drain
from test_promotions_controls import accept_bank, apply, discount, fund, grant
from test_stage4b_order_status import EditingSender, hold, release
from test_test_offers import claim, foundation  # noqa: F401

from flexvpn import notifications, payments, referrals
from flexvpn import telegram_delivery as delivery
from flexvpn.models import NotificationDelivery, OutboxEvent
from flexvpn.notifications import Message
from flexvpn.outbox import Claim
from flexvpn.telegram_bot import reactions, ui
from flexvpn.telegram_bot.reactions import HEART, PARTY, THUMBS_UP
from flexvpn.telegram_bot.routers import support

ACTOR = SimpleNamespace(user_id=uuid4())


@pytest.fixture(autouse=True)
def _clean():
    reactions.reset_state()
    ui.reset_state()
    yield
    reactions.reset_state()


def _bad(text="Bad Request: message to react not found"):
    return TelegramBadRequest(method=SetMessageReaction(chat_id=1, message_id=1), message=text)


class ReactingSender(EditingSender):
    """Records sends, edits and reactions like AiogramSender (through the real helper)."""

    def __init__(self, reaction_error: Exception | None = None):
        super().__init__()
        self.bot = SimpleNamespace(set_message_reaction=AsyncMock(side_effect=reaction_error))

    async def react(self, chat_id, message_id, emoji, *, key):
        return await reactions.react(self.bot, chat_id, message_id, emoji, key=key)

    @property
    def reactions(self):
        return [
            (call.kwargs["message_id"], call.kwargs["reaction"][0].emoji, call.kwargs["is_big"])
            for call in self.bot.set_message_reaction.await_args_list
        ]

    def keyed(self, key):
        return [message for _, message, item in self.sent if item.key == key] + [
            message for _, message, item in self.edits if item.key == key
        ]


def deliver(engine, sender, rounds=3, gate=None):
    for _ in range(rounds):
        asyncio.run(delivery.process_batch(engine, sender, limit=50, gate=gate))


# ------------------------------------------------------------------- the reaction helper


def test_helper_sets_one_big_standard_reaction_once_per_event():
    bot = SimpleNamespace(set_message_reaction=AsyncMock(return_value=True))
    assert asyncio.run(reactions.react(bot, 7, 1001, HEART)) is True
    call = bot.set_message_reaction.await_args.kwargs
    assert (call["chat_id"], call["message_id"], call["is_big"]) == (7, 1001, True)
    assert [item.emoji for item in call["reaction"]] == ["❤"]  # Bot API spelling, no U+FE0F
    assert call["reaction"][0].type == "emoji"
    # A double tap, redelivery or retry of the same event never animates again.
    assert asyncio.run(reactions.react(bot, 7, 1001, HEART)) is False
    assert asyncio.run(reactions.react(bot, 7, 1001, HEART, key="other-event")) is True
    assert bot.set_message_reaction.await_count == 2


def test_helper_only_uses_the_three_selected_emoji():
    bot = SimpleNamespace(set_message_reaction=AsyncMock())
    assert reactions.ALLOWED == {"❤", "🎉", "👍"}
    assert asyncio.run(reactions.react(bot, 7, 1, "🔥")) is False
    assert asyncio.run(reactions.react(bot, 7, 1, "❤️")) is False  # emoji variant Telegram rejects
    bot.set_message_reaction.assert_not_awaited()


@pytest.mark.parametrize(
    "error",
    [
        _bad("Bad Request: MESSAGE_ID_INVALID"),  # deleted or not reactable (e.g. bot-authored)
        _bad("Bad Request: REACTION_INVALID"),
        TelegramForbiddenError(
            method=SetMessageReaction(chat_id=1, message_id=1),
            message="Forbidden: bot was blocked by the user",
        ),
        TelegramRetryAfter(
            method=SetMessageReaction(chat_id=1, message_id=1), message="flood", retry_after=30
        ),
        TelegramNetworkError(method=SetMessageReaction(chat_id=1, message_id=1), message="down"),
        RuntimeError("unexpected"),
    ],
)
def test_helper_swallows_every_telegram_refusal_without_retrying(error, caplog):
    bot = SimpleNamespace(set_message_reaction=AsyncMock(side_effect=error))
    assert asyncio.run(reactions.react(bot, 7, 1001, PARTY)) is False
    assert asyncio.run(reactions.react(bot, 7, 1001, PARTY)) is False
    assert bot.set_message_reaction.await_count == 1  # never retried
    assert "TEST-ONLY" not in caplog.text


def test_helper_gives_up_after_its_timeout(monkeypatch):
    monkeypatch.setattr(reactions, "TIMEOUT_SECONDS", 0.01)

    async def slow(**_):
        await asyncio.sleep(5)

    bot = SimpleNamespace(set_message_reaction=slow)
    assert asyncio.run(reactions.react(bot, 7, 1, THUMBS_UP)) is False
    # A bot object without the method (tools, tests) is skipped the same way.
    assert asyncio.run(reactions.react(object(), 7, 2, THUMBS_UP)) is False


def test_aiogram_sender_sends_set_message_reaction_with_big_animation():
    from aiogram import Bot
    from bot_harness import FakeSession

    session = FakeSession()
    sender = delivery.AiogramSender(Bot(token="42:TEST-ONLY", session=session))
    assert asyncio.run(sender.react(7, 1001, PARTY, key=uuid4())) is True
    (call,) = session.named("SetMessageReaction")
    assert call.params == {
        "chat_id": 7,
        "message_id": 1001,
        "reaction": [{"type": "emoji", "emoji": "🎉"}],
        "is_big": True,
    }
    session.fail["SetMessageReaction"] = _bad()
    assert asyncio.run(sender.react(7, 1002, PARTY, key=uuid4())) is False


# --------------------------------------------------------------- which notices react


def test_only_the_selected_notices_carry_a_reaction():
    assert notifications.SUCCESS_REACTIONS == {
        ("customer.test_ready", "test_ready"): "❤",
        ("customer.service_ready", "service_ready"): "🎉",
        ("customer.manual_ready", "service_ready"): "🎉",
        ("customer.order_paid", "payment_confirmed"): "❤",
        ("referral.earned", "referral_earned"): "❤",
    }

    def claim_for(event):
        return Claim(uuid4(), uuid4(), event, "x", uuid4(), {}, 1)

    def order(kind="purchase", status="paid"):
        row = SimpleNamespace(kind=kind, status=status)
        return SimpleNamespace(get=MagicMock(return_value=row))

    reaction = notifications.success_reaction
    paid = claim_for("customer.order_paid")
    assert reaction(order(), paid, "payment_confirmed") == HEART
    assert reaction(order("renewal"), paid, "payment_confirmed") is None  # not a purchase
    assert reaction(order(status="pending_payment"), paid, "payment_confirmed") is None
    # Renewals, delays, joins, activations and every other notice never react.
    for event, key in [
        ("customer.service_ready", "renewal_succeeded"),
        ("customer.service_ready", "auto_renew_succeeded"),
        ("customer.fulfillment_delayed", "fulfillment_delayed"),
        ("referral.joined", "referral_joined"),
        ("subscription.activated", "service_activated"),
        ("payment.review_completed", "payment_rejected"),
        ("customer.topup_credited", "topup_credited"),
    ]:
        assert reaction(order(), claim_for(event), key) is None


# ------------------------------------------------------------------ 1: free test ❤


def test_free_test_reacts_once_when_the_provider_confirmed_it(engine, ready):
    panel, user, offers = ready
    source = uuid4()
    grant_id = claim(engine, user, offers[0], source)
    sender = ReactingSender()
    deliver(engine, sender)
    assert sender.sent == [] and sender.reactions == []  # requested, not yet ready
    run_ops(engine, panel.factory, lambda: status_of(engine, grant_id) == "succeeded")
    deliver(engine, sender)
    (message,) = sender.keyed("test_ready")
    assert sender.reactions == [(message, HEART, True)]
    # A repeated tap returns the same grant: no new notice, no new reaction; nor a redelivery.
    assert claim(engine, user, offers[0], source) == grant_id
    deliver(engine, sender)
    assert len(sender.reactions) == 1


# ------------------------------------------------- 2 and 3: paid purchase ❤, ready 🎉


def test_purchase_paid_then_ready_reacts_on_the_one_status_message(engine, data, active):
    order_status.ready(engine)
    hold(engine, "customer.service_ready")  # the provider has not confirmed it yet
    sender = ReactingSender()
    deliver(engine, sender)
    (paid,) = sender.keyed("payment_confirmed")
    assert sender.reactions == [(paid, HEART, True)]  # paid, not yet ready: no 🎉
    release(engine, "customer.service_ready")
    deliver(engine, sender)
    assert sender.keyed("service_ready") == [paid]  # the same message, edited in place
    assert sender.reactions == [(paid, HEART, True), (paid, PARTY, True)]
    deliver(engine, sender)  # redelivery: nothing again
    assert len(sender.reactions) == 2


def test_delayed_fulfillment_never_reacts_and_ready_still_does(engine, data, active):
    sender = ReactingSender()
    deliver(engine, sender)
    order_status.ready(engine, event="customer.fulfillment_delayed")
    deliver(engine, sender)
    (paid,) = sender.keyed("payment_confirmed")
    assert [emoji for _, emoji, _ in sender.reactions] == [HEART]
    order_status.ready(engine)
    deliver(engine, sender)
    assert sender.reactions[-1] == (paid, PARTY, True)


def test_deleted_status_message_reacts_on_its_one_replacement(engine, data, active):
    from test_stage4b_order_status import _missing

    sender = ReactingSender()
    deliver(engine, sender)
    sender.edit_errors = [_missing()]  # the customer deleted the message
    order_status.ready(engine)
    deliver(engine, sender)
    first, replacement = sender.keyed("payment_confirmed") + sender.keyed("service_ready")
    assert sender.reactions == [(first, HEART, True), (replacement, PARTY, True)]


def test_pending_card_payment_never_reacts_until_the_bank_payment_is_accepted(
    engine, data, setup, phase2_owner
):
    with Session(engine) as s, s.begin():
        discount(s, phase2_owner)
    drain(engine)
    with Session(engine) as s, s.begin():
        grant(s, phase2_owner, data.actor.user_id, 100000)
        order = make_order(s, data)
        apply(s, data, order.id)
        fund(s, data, order.id)
        view = payments.create_attempt(
            s, data.actor, order.id, key=str(uuid4()), verification=_availability(s, order.id)
        )
    sender = ReactingSender()
    deliver(engine, sender)
    assert sender.reactions == []  # order created, card payment pending
    accept_bank(engine, data, setup, phase2_owner, view)
    deliver(engine, sender)
    (paid,) = sender.keyed("payment_confirmed")
    assert (paid, HEART, True) in sender.reactions


def test_failed_delivery_or_flood_never_reacts_and_reaction_errors_never_fail_it(
    engine, data, active
):
    from test_p5_part3_chat import _bad as delivery_bad

    sender = ReactingSender()
    sender.send = AsyncMock(side_effect=delivery_bad("Bad Request: chat not found"))
    deliver(engine, sender)
    assert sender.reactions == []
    with Session(engine) as s:
        codes = set(s.scalars(select(NotificationDelivery.error_code)))
    assert "telegram.chat_not_found" in codes

    # A refused reaction (e.g. on a bot-authored message) leaves the delivery sent.
    order_status.ready(engine)
    refusing = ReactingSender(reaction_error=_bad("Bad Request: MESSAGE_ID_INVALID"))
    deliver(engine, refusing)
    (ready_id,) = refusing.keyed("service_ready")
    assert refusing.reactions == [(ready_id, PARTY, True)]
    with Session(engine) as s:
        status = s.scalar(
            select(NotificationDelivery.status)
            .join(OutboxEvent, OutboxEvent.id == NotificationDelivery.event_id)
            .where(OutboxEvent.event_type == "customer.service_ready")
        )
    assert status == "sent"


def test_closed_flood_gate_skips_the_cosmetic_reaction():
    gate = delivery.FloodGate()
    from datetime import datetime, timedelta

    gate.extend(datetime.now().astimezone() + timedelta(seconds=30))
    sender = ReactingSender()
    started = delivery.Started(7, Message("x"), reaction=HEART)
    asyncio.run(delivery._react(sender, started, 1001, uuid4(), gate))
    assert sender.reactions == []
    asyncio.run(delivery._react(sender, started, 1001, uuid4(), None))
    assert sender.reactions == [(1001, HEART, True)]


# ----------------------------------------------------------------- 7: referral ❤


def test_referral_reward_reacts_only_when_credited(engine, data, setup, phase2_owner, db_clock):
    with Session(engine) as s, s.begin():
        referrals.assign_referrer(s, data.actor, referrals.invitation(s, data.recipient))
        referrals.publish_rate(
            s, phase2_owner.principal, key="rate", data=referrals.ReferralRateInput(rate_bps=1000)
        )
        discount(s, phase2_owner)
    drain(engine)  # the join notice and fixture intents: never a reaction
    db_clock.freeze()
    _paid_purchase(engine, data, setup, phase2_owner)
    sender = ReactingSender()
    deliver(engine, sender)
    (earned,) = sender.keyed("referral_earned")
    assert (earned, HEART, True) in sender.reactions
    deliver(engine, sender)
    assert sender.reactions.count((earned, HEART, True)) == 1  # redelivery: nothing again
    # An intent that names no credited commission sends nothing and never reacts.
    with Session(engine) as s, s.begin():
        from flexvpn.outbox import enqueue

        enqueue(
            s,
            event_type="referral.earned",
            aggregate_type="user",
            aggregate_id=data.recipient.user_id,
            payload={"rate_bps": 1000, "amount_rial": 99990, "template": "referral_earned"},
            deduplication_key=f"referral.earned.{uuid4()}",
        )
    before = list(sender.reactions)
    deliver(engine, sender)
    assert sender.reactions == before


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


# ------------------------------------------------------------------ 8: support 👍


def _ticket_view():
    from test_phase4b_bot import _ticket_view as view

    return view()


def _ticket_message(bot, domain, message, state):
    async def scenario():
        await support.ticket_message(message, bot, ACTOR, domain, state)
        await ui.settle()

    asyncio.run(scenario())


def _typed(message_id=9):
    return SimpleNamespace(
        text="رسید را فرستادم",
        caption=None,
        chat=SimpleNamespace(id=5),
        message_id=message_id,
        answer=AsyncMock(),
    )


def test_new_ticket_reacts_on_the_customers_own_message_once(monkeypatch):
    monkeypatch.setattr(support, "edit_or_send", AsyncMock())
    monkeypatch.setattr(support, "incoming_attachment", AsyncMock(return_value=None))
    state = AsyncMock()
    state.get_data.return_value = {"ticket_category": "payment"}
    bot = SimpleNamespace(set_message_reaction=AsyncMock(return_value=True))
    domain = SimpleNamespace(create_ticket=MagicMock(return_value=_ticket_view()))
    message = _typed()
    _ticket_message(bot, domain, message, state)
    call = bot.set_message_reaction.await_args.kwargs
    assert (call["chat_id"], call["message_id"], call["is_big"]) == (5, 9, True)
    assert [item.emoji for item in call["reaction"]] == ["👍"]
    assert "تیکت شما ثبت شد" in message.answer.await_args.args[0]  # confirmation unchanged
    support.edit_or_send.assert_awaited()  # the ticket screen still follows
    # The same message processed again (redelivered update) stores no new ticket effect and
    # never animates again.
    _ticket_message(bot, domain, message, state)
    assert bot.set_message_reaction.await_count == 1


@pytest.mark.parametrize(
    ("side_effect", "attachment"),
    [
        (PermissionError, None),  # open-ticket limit
        (ValueError, None),  # rejected attachment
        (None, LookupError),  # empty message
        (None, support.AttachmentTooLarge),
    ],
)
def test_failed_ticket_never_reacts(monkeypatch, side_effect, attachment):
    monkeypatch.setattr(support, "edit_or_send", AsyncMock())
    monkeypatch.setattr(
        support, "incoming_attachment", AsyncMock(return_value=None, side_effect=attachment)
    )
    state = AsyncMock()
    state.get_data.return_value = {"ticket_category": "other"}
    bot = SimpleNamespace(set_message_reaction=AsyncMock(return_value=True))
    domain = SimpleNamespace(
        create_ticket=MagicMock(return_value=_ticket_view(), side_effect=side_effect)
    )
    message = _typed()
    if attachment is LookupError:
        message.text = "  "
        support.incoming_attachment.side_effect = None
    _ticket_message(bot, domain, message, state)
    bot.set_message_reaction.assert_not_awaited()


def test_refused_ticket_reaction_never_affects_the_ticket(monkeypatch):
    monkeypatch.setattr(support, "edit_or_send", AsyncMock())
    monkeypatch.setattr(support, "incoming_attachment", AsyncMock(return_value=None))
    state = AsyncMock()
    state.get_data.return_value = {"ticket_category": "other"}
    bot = SimpleNamespace(set_message_reaction=AsyncMock(side_effect=_bad()))
    domain = SimpleNamespace(create_ticket=MagicMock(return_value=_ticket_view()))
    message = _typed(11)
    _ticket_message(bot, domain, message, state)
    domain.create_ticket.assert_called_once()
    state.clear.assert_awaited()
    assert "تیکت شما ثبت شد" in message.answer.await_args.args[0]
    support.edit_or_send.assert_awaited()


def test_ticket_replies_and_navigation_never_react():
    """Only `ticket_message` (a new ticket) uses the reaction helper in the routers."""
    from pathlib import Path

    routers = Path(support.__file__).parent
    users = sorted(
        path.name
        for path in routers.glob("*.py")
        if "react_soon" in path.read_text() or "set_message_reaction" in path.read_text()
    )
    assert users == ["support.py"]
    source = Path(support.__file__).read_text()
    assert source.count("react_soon(") == 1
    body = source.split("async def ticket_message", 1)[1].split("\n@router", 1)[0]
    assert "react_soon(bot, message.chat.id, message.message_id, THUMBS_UP)" in body
