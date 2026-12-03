# ruff: noqa: F811
"""Review notices carry the one-tap decisions per admin (OD-1; the guarded wizard stays behind
«جزئیات») and are disarmed afterwards."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiogram.types import Chat, Message
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_orders_wallet import data  # noqa: F401
from test_payments import setup, submit  # noqa: F401
from test_phase4b_notifications import FakeSender, drain, run
from test_sms_settlement import new_attempt, sms_setup  # noqa: F401
from test_telegram_admin_quick import domain, fsm, tg_admin  # noqa: F401

from flexvpn import notifications
from flexvpn import telegram_delivery as delivery
from flexvpn.access import PermissionCode as P
from flexvpn.models import OutboxEvent, PaymentAttempt, PaymentReview
from flexvpn.payment_matching import ensure_review, reevaluate_attempt
from flexvpn.payment_reasons import REVIEW_REASON_LABELS
from flexvpn.payment_review import DecisionInput, decide_review
from flexvpn.telegram_bot.callbacks import callback
from flexvpn.telegram_bot.routers import admin_quick as quick

READ, ACCEPT, REJECT = P.PAYMENT_REVIEW_READ, P.PAYMENT_ACCEPT, P.PAYMENT_REJECT


def pending_review(engine, setup, data, monkeypatch):
    """An undecided review with a receipt and a NO_SMS reason, so its notice is enqueued."""
    _, view = new_attempt(engine, data, monkeypatch)
    submit(engine, setup, data, view)
    with Session(engine) as s, s.begin():
        attempt = s.scalar(select(PaymentAttempt))
        reevaluate_attempt(s, attempt.id)
        return ensure_review(s, attempt, ["NO_SMS"]).id


def notice(engine, review_id, user_id):
    claim = SimpleNamespace(event_type="payment.review_required", aggregate_id=review_id)
    with Session(engine) as s, s.begin():
        return notifications.content(s, claim, user_id)


def test_review_notice_goes_only_to_admins_who_can_decide_with_three_buttons(
    engine, setup, data, sms_setup, monkeypatch
):
    review_id = pending_review(engine, setup, data, monkeypatch)
    full, *_ = tg_admin(engine, 300_041, [(READ, "global"), (ACCEPT, "global"), (REJECT, "global")])
    viewer, *_ = tg_admin(engine, 300_042, [(READ, "global")])
    approver, *_ = tg_admin(engine, 300_046, [(READ, "global"), (ACCEPT, "global")])
    message = notice(engine, review_id, full.user_id)
    # Stage 3B: the receipt photo with exactly the three one-tap decisions (OD-1).
    assert isinstance(message, notifications.Receipt)
    assert message.buttons == (
        (("تأیید واریزی", callback("qk", review_id, "A", "n"), "callback", "success"),),
        (
            ("رد واریزی", callback("qk", review_id, "R", "n"), "callback", "danger"),
            ("رد واریزی با دلیل", callback("qk", review_id, "W", "n"), "callback", "danger"),
        ),
    )
    # Persian reason label, never the raw code.
    assert REVIEW_REASON_LABELS["NO_SMS"] in message.caption and "NO_SMS" not in message.caption
    # Owner decision 2026-12-02: the exact sentence when automatic approval found no SMS.
    assert "پیامک واریز با این مبلغ شناسایی نشد. لطفاً پرداخت را بررسی کنید." in message.caption
    # The private receipt photo never reaches an admin who cannot use all three buttons.
    assert notice(engine, review_id, viewer.user_id) is None
    assert notice(engine, review_id, approver.user_id) is None


def test_notice_tap_opens_the_wizard_below_the_notice_without_deciding(
    engine, setup, data, sms_setup, domain, monkeypatch
):
    review_id = pending_review(engine, setup, data, monkeypatch)
    actor, *_ = tg_admin(engine, 300_043, [(READ, "global"), (ACCEPT, "global")])
    edited, sent = AsyncMock(), AsyncMock()
    monkeypatch.setattr(quick, "edit_or_send", edited)
    monkeypatch.setattr(Message, "answer", sent)
    retained = Message.model_construct(
        message_id=7, date=datetime.now(UTC), chat=Chat(id=300_043, type="private")
    )
    tap = SimpleNamespace(
        data=callback("qpd", review_id, "A", "n"), answer=AsyncMock(), message=retained
    )
    asyncio.run(quick.decision_start(tap, actor, domain, fsm(300_043)))
    # The notice is never edited; the first wizard step is a new message below it.
    edited.assert_not_awaited()
    assert sent.await_count == 1 and "مبلغ" in sent.await_args.args[0]
    with Session(engine) as s:
        assert s.get(PaymentReview, review_id).decision is None


class Clearing(FakeSender):
    def __init__(self, fail=False):
        super().__init__()
        self.cleared: list[tuple[int, int]] = []
        self.fail = fail

    async def clear_buttons(self, chat_id, message_id):
        if self.fail:
            raise RuntimeError("edit refused")
        self.cleared.append((chat_id, message_id))


def closed_status(engine):
    with Session(engine) as s:
        return s.scalar(
            select(OutboxEvent.status).where(
                OutboxEvent.event_type == delivery.REVIEW_NOTICE_CLOSED
            )
        )


def test_decision_disarms_every_sent_review_notice(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    drain(engine)
    review_id = pending_review(engine, setup, data, monkeypatch)
    tg_admin(engine, 300_044, [(READ, "global"), (ACCEPT, "global"), (REJECT, "global")])
    sender = Clearing()
    run(engine, sender)
    copies = delivery._notice_copies(engine, review_id)
    assert 300_044 in {chat for chat, _ in copies}
    with Session(engine) as s, s.begin():
        decide_review(
            s, phase2_owner.principal, review_id, DecisionInput(action="REJECT", note="n"), key="r"
        )
    run(engine, sender)
    assert sorted(sender.cleared) == sorted(copies) and closed_status(engine) == "completed"
    run(engine, sender)
    assert len(sender.cleared) == len(copies)


def test_failed_disarm_is_best_effort_and_never_retried(
    engine, setup, data, sms_setup, phase2_owner, monkeypatch
):
    drain(engine)
    review_id = pending_review(engine, setup, data, monkeypatch)
    tg_admin(engine, 300_045, [(READ, "global"), (ACCEPT, "global"), (REJECT, "global")])
    run(engine, Clearing())
    with Session(engine) as s, s.begin():
        decide_review(
            s, phase2_owner.principal, review_id, DecisionInput(action="REJECT", note="n"), key="r"
        )
    run(engine, Clearing(fail=True))
    assert closed_status(engine) == "completed"


def test_lanes_route_the_disarm_event_urgently():
    assert delivery.REVIEW_NOTICE_CLOSED in delivery.URGENT_EVENTS
    assert delivery.REVIEW_NOTICE_CLOSED not in notifications.DELIVERABLE_EVENTS
