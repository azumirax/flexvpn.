# ruff: noqa: F811
"""Stage 3B: the Telegram receipt notice (spec §4.5, §4.6; owner decisions of 2026-11-01).

One photo per review and authorized admin, with a toman-only caption and exactly three
one-tap buttons; a later receipt edits every copy in place; a decision shows its outcome,
admin and time on every copy without buttons; unrelated deposits never notify. Built on the
existing outbox, delivery ledger and Telegram sender. Synthetic data only.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import SendPhoto
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session
from test_orders_wallet import data  # noqa: F401
from test_payments import RECEIPT, setup, submit  # noqa: F401
from test_phase4b_notifications import FakeSender, drain
from test_phase6_wallet import TOPUP, configure_wallet, topup_attempt
from test_quick_decisions import decide, mode, reviewed
from test_sms_settlement import body, deliver, new_attempt, sms_setup  # noqa: F401
from test_telegram_admin_quick import domain, tg_admin  # noqa: F401

from flexvpn import notifications
from flexvpn import telegram_delivery as delivery
from flexvpn.access import PermissionCode as P
from flexvpn.models import (
    AcceptedPayment,
    OutboxEvent,
    PaymentAttempt,
    PaymentReceipt,
    PaymentReview,
    Product,
)
from flexvpn.outbox import enqueue
from flexvpn.payment_matching import reevaluate_attempt
from flexvpn.telegram_bot.callbacks import callback

pytestmark = pytest.mark.integration
FULL = [
    (P.PAYMENT_REVIEW_READ, "global"),
    (P.PAYMENT_ACCEPT, "global"),
    (P.PAYMENT_REJECT, "global"),
]


class Recorder(FakeSender):
    """The Telegram sender as seen by delivery: sends, in-place edits and outcome edits."""

    def __init__(self, files=None, fail_close=False):
        super().__init__()
        self.files = files
        self.edited: list[tuple[int, int, object]] = []
        self.closed: list[tuple[int, int, str]] = []
        self.cleared: list[tuple[int, int]] = []
        self.fail_close = fail_close

    async def edit_receipt(self, chat_id, message_id, item):
        self.edited.append((chat_id, message_id, item))

    async def close_notice(self, chat_id, message_id, text):
        if self.fail_close:
            raise RuntimeError("edit refused")
        self.closed.append((chat_id, message_id, text))

    async def clear_buttons(self, chat_id, message_id):
        self.cleared.append((chat_id, message_id))


def run(engine, sender):
    return asyncio.run(delivery.process_batch(engine, sender, limit=50))


def receipts(sender, chat_id=None):
    return [
        (chat, item)
        for chat, item in sender.sent
        if isinstance(item, notifications.Receipt) and chat_id in (None, chat)
    ]


def count(engine, model, *where):
    with Session(engine) as s:
        return s.scalar(select(func.count()).select_from(model).where(*where))


def required(engine, rid):
    return count(engine, OutboxEvent, OutboxEvent.deduplication_key == f"review.required.{rid}")


def buttons(item):
    return [[(label, value) for label, value, *_ in row] for row in item.buttons]


# ------------------------------------------------------------------ MANUAL receipt notice


def test_manual_receipt_goes_to_permitted_admins_as_one_photo_with_three_buttons(
    engine, setup, data, phase2_owner, monkeypatch
):
    drain(engine)
    mode(engine, phase2_owner, "MANUAL")
    full, *_ = tg_admin(engine, 310_001, FULL, username="reviewer_one")
    tg_admin(engine, 310_002, [(P.PAYMENT_REVIEW_READ, "global"), (P.PAYMENT_ACCEPT, "global")])
    tg_admin(engine, 310_003, [(P.PAYMENT_REVIEW_READ, "global")])
    # No SMS device, mapping or parser: the phone is not needed in MANUAL mode.
    rid, view = reviewed(engine, setup, data, monkeypatch)
    sender = Recorder(setup.files)
    run(engine, sender)
    run(engine, sender)
    chats = [chat for chat, _ in receipts(sender)]
    # Only the owner and admins who may approve and reject receive the private receipt photo.
    assert 310_001 in chats and not {310_002, 310_003} & set(chats)
    assert len(chats) == len(set(chats))
    item = receipts(sender, 310_001)[0][1]
    with Session(engine) as s:
        receipt = s.scalar(select(PaymentReceipt))
        assert (item.file_id, item.content_type) == (receipt.file_id, "image/png")
    assert buttons(item) == [
        [("تأیید واریزی", callback("qk", rid, "A", "n"))],
        [
            ("رد واریزی", callback("qk", rid, "R", "n")),
            ("رد واریزی با دلیل", callback("qk", rid, "W", "n")),
        ],
    ]
    caption = item.caption
    assert caption.startswith("🧾 رسید واریز — خرید")
    assert "مشتری: 111" in caption and "پلن: " in caption
    # OD-2: toman only, exact, the rial remainder kept as a decimal (500,001 / 500,051 rial).
    assert view.expected_amount_rial == 500_051
    assert "مبلغ سفارش: 50,000.1 تومان" in caption
    assert "مبلغ دقیق واریز: 50,005.1 تومان" in caption
    assert "ریال" not in caption and "500,051" not in caption
    assert "بانک: Test Bank · کارت ****0018" in caption and "0000000000000018" not in caption
    assert "زمان رسید:" in caption and "حالت بررسی دستی" not in caption
    assert len(caption) <= notifications.CAPTION_LIMIT
    # One notice per review and recipient, whatever re-evaluations follow.
    with Session(engine) as s, s.begin():
        reevaluate_attempt(s, s.get(PaymentReview, rid).attempt_id)
    run(engine, sender)
    assert len(receipts(sender)) == len(chats) and required(engine, rid) == 1


def test_topup_and_renewal_captions_name_their_operation(
    engine, setup, data, phase2_owner, monkeypatch
):
    drain(engine)
    mode(engine, phase2_owner, "MANUAL")
    tg_admin(engine, 310_010, FULL)
    configure_wallet(engine, phase2_owner, **TOPUP)
    _, view = topup_attempt(engine, data.actor, 50_000 * 10)
    submit(engine, setup, data, view)
    with Session(engine) as s, s.begin():
        attempt = s.scalar(
            select(PaymentAttempt).where(PaymentAttempt.public_token == view.public_token)
        )
        reevaluate_attempt(s, attempt.id)
    sender = Recorder(setup.files)
    run(engine, sender)
    (_, item), *_ = receipts(sender)
    assert item.caption.startswith("🧾 رسید واریز — شارژ کیف پول")
    assert "مبلغ شارژ: 50,000 تومان" in item.caption and "پلن:" not in item.caption
    assert f"مبلغ دقیق واریز: {view.expected_amount_rial // 10:,}" in item.caption


def test_caption_stays_within_the_telegram_limit(engine, setup, data, phase2_owner, monkeypatch):
    mode(engine, phase2_owner, "MANUAL")
    with Session(engine) as s, s.begin():
        s.execute(update(Product).where(Product.id == data.product_id).values(name="پ" * 200))
    rid, _ = reviewed(engine, setup, data, monkeypatch)
    with Session(engine) as s:
        review = s.get(PaymentReview, rid)
        caption = notifications.review_caption(s, review, outcome=False)
    assert len(caption) <= notifications.CAPTION_LIMIT and "…" in caption


# ------------------------------------------------------------------ later receipts and decisions


def test_a_second_receipt_edits_every_copy_instead_of_sending_another(
    engine, setup, data, phase2_owner, monkeypatch
):
    drain(engine)
    mode(engine, phase2_owner, "MANUAL")
    tg_admin(engine, 310_020, FULL)
    tg_admin(engine, 310_021, FULL)
    rid, view = reviewed(engine, setup, data, monkeypatch)
    sender = Recorder(setup.files)
    run(engine, sender)
    chats = sorted(chat for chat, _ in receipts(sender))
    assert {310_020, 310_021} <= set(chats)
    submit(engine, setup, data, view, key="second", content=RECEIPT + b"\nclearer photo")
    with Session(engine) as s, s.begin():
        reevaluate_attempt(s, s.get(PaymentReview, rid).attempt_id)
        newest = s.scalar(
            select(PaymentReceipt.file_id).order_by(PaymentReceipt.created_at.desc()).limit(1)
        )
    run(engine, sender)
    assert len(receipts(sender)) == len(chats)  # no new message
    assert sorted(chat for chat, _, _ in sender.edited) == chats
    assert {item.file_id for _, _, item in sender.edited} == {newest}
    # The refresh is applied once per receipt.
    with Session(engine) as s, s.begin():
        reevaluate_attempt(s, s.get(PaymentReview, rid).attempt_id)
    run(engine, sender)
    assert len(sender.edited) == len(chats)


def test_decision_shows_outcome_admin_and_time_on_every_copy(
    engine, setup, data, phase2_owner, domain, monkeypatch
):
    drain(engine)
    mode(engine, phase2_owner, "MANUAL")
    first, *_ = tg_admin(engine, 310_030, FULL, username="first_admin")
    tg_admin(engine, 310_031, FULL)
    rid, _ = reviewed(engine, setup, data, monkeypatch)
    sender = Recorder(setup.files)
    run(engine, sender)
    copies = sorted(delivery._notice_copies(engine, rid))
    assert {310_030, 310_031} <= {chat for chat, _ in copies}
    domain.quick_decide(first, rid, "ACCEPT")
    run(engine, sender)
    assert sorted((chat, message) for chat, message, _ in sender.closed) == copies
    for _, _, text in sender.closed:
        assert "✅ واریزی تأیید شد — @first_admin — " in text
        assert "مبلغ دقیق واریز: 50,005.1 تومان" in text
    assert not sender.cleared
    # A later tap on any copy changes nothing and the close is not repeated.
    with pytest.raises(ValueError):
        domain.quick_decide(first, rid, "REJECT")
    run(engine, sender)
    assert len(sender.closed) == len(copies) and count(engine, AcceptedPayment) == 1


def test_failed_outcome_edit_falls_back_and_never_touches_the_payment(
    engine, setup, data, phase2_owner, monkeypatch
):
    drain(engine)
    mode(engine, phase2_owner, "MANUAL")
    tg_admin(engine, 310_040, FULL)
    rid, _ = reviewed(engine, setup, data, monkeypatch)
    run(engine, Recorder(setup.files))
    decide(engine, phase2_owner.principal, rid, "REJECT")
    sender = Recorder(setup.files, fail_close=True)
    run(engine, sender)
    assert sender.cleared == delivery._notice_copies(engine, rid)
    with Session(engine) as s:
        closing = s.scalar(
            select(OutboxEvent).where(OutboxEvent.event_type == delivery.REVIEW_NOTICE_CLOSED)
        )
        assert closing.status == "completed"
        assert s.get(PaymentReview, rid).decision == "REJECT"


def test_a_review_decided_before_delivery_sends_nothing(
    engine, setup, data, phase2_owner, monkeypatch
):
    drain(engine)
    mode(engine, phase2_owner, "MANUAL")
    tg_admin(engine, 310_050, FULL)
    rid, _ = reviewed(engine, setup, data, monkeypatch)
    decide(engine, phase2_owner.principal, rid, "ACCEPT")
    sender = Recorder(setup.files)
    run(engine, sender)
    assert receipts(sender) == []
    assert delivery._notice_copies(engine, rid) == []


# ------------------------------------------------------------------ SMS_ASSISTED


def test_automatically_approved_payment_never_notifies_admins(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    drain(engine)
    tg_admin(engine, 310_060, FULL)
    rid, view = reviewed(engine, setup, data, monkeypatch)
    deliver(engine, setup, sms_setup, body=body(view.expected_amount_rial))
    with Session(engine) as s:
        assert s.get(PaymentReview, rid).decision == "AUTO_ACCEPT"
    sender = Recorder(setup.files)
    run(engine, sender)
    assert required(engine, rid) == 0 and receipts(sender) == []
    assert count(engine, OutboxEvent, OutboxEvent.event_type == "payment.unresolved_credit") == 0


def test_no_sms_route_review_is_immediate_and_uses_the_one_tap_trio(
    engine, setup, data, phase2_owner, monkeypatch
):
    """SMS_ASSISTED with a card that has no SMS route: the receipt is reviewed at once."""
    drain(engine)
    tg_admin(engine, 310_070, FULL)
    rid, _ = reviewed(engine, setup, data, monkeypatch)
    with Session(engine) as s:
        assert "NO_SMS_ROUTE" in s.get(PaymentReview, rid).reasons
    sender = Recorder(setup.files)
    run(engine, sender)
    (_, item), *_ = receipts(sender)
    assert buttons(item)[0] == [("تأیید واریزی", callback("qk", rid, "A", "n"))]
    assert "علت بررسی:" in item.caption


def test_ambiguous_evidence_offers_the_guarded_details_instead_of_approve(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    drain(engine)
    mode(engine, phase2_owner, "MANUAL")
    tg_admin(engine, 310_080, FULL)
    rid, view = reviewed(engine, setup, data, monkeypatch)
    for _ in range(2):
        deliver(engine, setup, sms_setup, body=body(view.expected_amount_rial))
    sender = Recorder(setup.files)
    run(engine, sender)
    (_, item), *_ = receipts(sender)
    assert buttons(item) == [
        [("🔎 بررسی و تأیید با جزئیات", callback("qpr", rid, "n"))],
        [
            ("رد واریزی", callback("qk", rid, "R", "n")),
            ("رد واریزی با دلیل", callback("qk", rid, "W", "n")),
        ],
    ]


# ------------------------------------------------------------------ deposits without an order (#48)


def test_unrelated_deposits_never_reach_telegram(engine, setup, data, sms_setup, phase2_owner):
    drain(engine)
    tg_admin(engine, 310_090, FULL)
    for amount in (12_340, 40_100, 999_990):
        deliver(engine, setup, sms_setup, body=body(amount))
    assert count(engine, OutboxEvent, OutboxEvent.event_type == "payment.unresolved_credit") == 0
    # One queued by the previous release is skipped at delivery, not sent.
    with Session(engine) as s, s.begin():
        result_id = s.scalar(
            select(OutboxEvent.aggregate_id).where(OutboxEvent.event_type == "sms.process")
        )
        enqueue(
            s,
            event_type="payment.unresolved_credit",
            aggregate_type="payment_operations",
            aggregate_id=result_id,
            payload={"event_id": str(result_id), "related": False},
            deduplication_key=f"credit.unresolved.{uuid4()}",
        )
    sender = Recorder(setup.files)
    run(engine, sender)
    assert sender.sent == []


def test_manual_mode_bank_sms_never_notifies(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    drain(engine)
    mode(engine, phase2_owner, "MANUAL")
    tg_admin(engine, 310_100, FULL)
    _, view = new_attempt(engine, data, monkeypatch)  # no receipt yet
    deliver(engine, setup, sms_setup, body=body(view.expected_amount_rial))
    assert count(engine, OutboxEvent, OutboxEvent.event_type == "payment.unresolved_credit") == 0
    assert count(engine, OutboxEvent, OutboxEvent.event_type == "payment.review_required") == 0


# ------------------------------------------------------------------ Telegram sender


def test_sender_uploads_a_receipt_once_protected_then_reuses_its_file_id(
    engine, setup, data, phase2_owner, monkeypatch
):
    from aiogram import Bot

    mode(engine, phase2_owner, "MANUAL")
    rid, _ = reviewed(engine, setup, data, monkeypatch)
    with Session(engine) as s:
        receipt = s.scalar(select(PaymentReceipt))
    item = notifications.Receipt(receipt.file_id, "image/png", "caption", ())
    bot = MagicMock(spec=Bot)
    photo = SimpleNamespace(
        message_id=9, photo=[SimpleNamespace(file_id="small"), SimpleNamespace(file_id="tg-file")]
    )
    bot.send_photo = AsyncMock(return_value=photo)
    sender = delivery.AiogramSender(bot, files=setup.files)
    assert asyncio.run(sender.send(1, item)) == 9
    first = bot.send_photo.await_args
    assert first.kwargs["protect_content"] is True and first.kwargs["parse_mode"] is None
    assert first.args[1].data == RECEIPT  # the private bytes, uploaded once
    asyncio.run(sender.send(2, item))
    assert bot.send_photo.await_args.args[1] == "tg-file"
    # Telegram refusing the image as a photo: the same bytes go as a protected file.
    bot.send_photo = AsyncMock(
        side_effect=TelegramBadRequest(
            method=SendPhoto(chat_id=1, photo="x"), message="PHOTO_INVALID_DIMENSIONS"
        )
    )
    bot.send_document = AsyncMock(
        return_value=SimpleNamespace(message_id=11, document=SimpleNamespace(file_id="doc"))
    )
    other = notifications.Receipt(receipt.file_id, "image/jpeg", "caption", ())
    sender = delivery.AiogramSender(bot, files=setup.files)
    assert asyncio.run(sender.send(3, other)) == 11
    assert bot.send_document.await_args.kwargs["protect_content"] is True


def test_sender_closes_text_notices_from_before_the_upgrade():
    from aiogram import Bot
    from aiogram.methods import EditMessageCaption

    bot = MagicMock(spec=Bot)
    bot.edit_message_caption = AsyncMock(
        side_effect=TelegramBadRequest(
            method=EditMessageCaption(chat_id=1, message_id=2, caption="x"),
            message="Bad Request: there is no caption in the message to edit",
        )
    )
    bot.edit_message_text = AsyncMock()
    asyncio.run(delivery.AiogramSender(bot).close_notice(1, 2, "✅ واریزی تأیید شد"))
    assert bot.edit_message_text.await_args.kwargs["reply_markup"] is None


def test_lanes_route_the_refresh_event_urgently():
    assert delivery.REVIEW_NOTICE_REFRESH in delivery.URGENT_EVENTS
    assert delivery.REVIEW_NOTICE_REFRESH not in notifications.DELIVERABLE_EVENTS
