# ruff: noqa: F811
"""Every registered Telegram handler is in the P5 matrix, and every callback answers exactly
once, never crashes and never writes for malformed, unknown, foreign or stale data."""

import asyncio
from pathlib import Path
from uuid import uuid4

import pytest
from bot_harness import Harness, detached_routers, fsm_storage  # noqa: F401
from p5_callback_matrix import callback_triggers, markdown, rows
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_phase4a_bot import phase_data  # noqa: F401

from flexvpn.identity import link_telegram_identity
from flexvpn.models import (
    JournalEntry,
    OutboxEvent,
    PaymentAttempt,
    ProviderOperation,
    RenewalCode,
    ServiceLabelProposal,
    ServiceOrder,
    ServicePresentation,
    Subscription,
    SubscriptionRestriction,
    SupportTicket,
    TestGrant,
    WalletTopup,
)
from flexvpn.telegram_bot.callbacks import pack_uuid

pytestmark = pytest.mark.integration
STRANGER = 700000555
GUARDED = (
    JournalEntry,
    OutboxEvent,
    PaymentAttempt,
    ProviderOperation,
    RenewalCode,
    ServiceLabelProposal,
    ServiceOrder,
    ServicePresentation,
    Subscription,
    SubscriptionRestriction,
    SupportTicket,
    TestGrant,
    WalletTopup,
)
DOC = Path(__file__).resolve().parents[2] / "docs" / "P5_PART2_CALLBACK_MATRIX.md"


def registered() -> set[tuple[str, str]]:
    from bot_harness import detach_routers

    from flexvpn.telegram_bot.routers import build_router

    detach_routers()
    root = build_router()
    found = {
        (router.name, handler.callback.__name__)
        for router in root.sub_routers
        for observer in (router.callback_query, router.message)
        for handler in observer.handlers
    }
    detach_routers()
    return found


def test_matrix_lists_exactly_the_registered_handlers():
    listed = [(row["router"], row["handler"]) for row in rows()]
    assert len(listed) == len(set(listed))
    assert set(listed) == registered()


def test_matrix_document_is_current():
    assert DOC.read_text(encoding="utf-8") == markdown()


def _counts(engine) -> dict[str, int]:
    with Session(engine) as s:
        return {
            model.__tablename__: s.scalar(select(func.count()).select_from(model))
            for model in GUARDED
        }


def _variants(trigger: str, owned: str, product: str) -> list[str]:
    if not trigger.endswith(":"):
        return [trigger]
    values = [
        trigger + "x",
        trigger + pack_uuid(uuid4()),
        trigger + owned,  # a real service of another customer
        f"{trigger}{owned}:abcdef",
        f"{trigger}{owned}:{product}:abcdef",
        f"{trigger}1",
    ]
    return [value for value in values if len(value.encode()) <= 64]


def test_every_callback_answers_once_and_foreign_data_never_writes(engine, phase_data, fsm_storage):
    with Session(engine) as s, s.begin():
        link_telegram_identity(s, telegram_id=STRANGER, username="stranger")
    owned = pack_uuid(phase_data.first_service)
    product = pack_uuid(phase_data.product_id)
    before = _counts(engine)
    pressed: list[tuple[str, str]] = []

    async def scenario() -> None:
        h = Harness(engine, phase_data.domain)
        for row in rows():
            for trigger in callback_triggers(row):
                if trigger == "(any other callback)":
                    trigger = "unknown:button"
                for data in _variants(trigger, owned, product):
                    start = len(h.session.calls)
                    await h.press(STRANGER, data, message_id=len(pressed) + 2000)
                    pressed.append((row["handler"], data))
                    calls = h.session.calls[start:]
                    answers = [c for c in calls if c.method == "AnswerCallbackQuery"]
                    assert len(answers) == 1, (row["handler"], data, [c.method for c in calls])
                    text = answers[0].params.get("text") or ""
                    assert "خطای موقتی" not in text, (row["handler"], data)
                    if row["router"] in ("admin-quick", "admin-panel", "emoji-admin"):
                        # Not an Admin: an alert, never an Admin screen.
                        assert answers[0].params.get("show_alert") is True, (row, data)
                        assert not [c for c in calls if c.method != "AnswerCallbackQuery"], (
                            row["handler"],
                            data,
                        )
                    # No private link or QR ever reaches a non-owner.
                    assert not [c for c in calls if c.method == "SendPhoto"], (row, data)
                    assert "https://" not in " ".join(
                        str(c.params.get("text", "")) for c in calls
                    ), (row, data)
            # A step left open by one row must not influence the next one.
            await h.text(STRANGER, "/cancel")

    asyncio.run(scenario())
    assert len(pressed) > 400
    assert _counts(engine) == before


def test_typed_answers_after_restart_or_expiry_never_act(engine, phase_data, fsm_storage):
    """A text that would have answered a step lost in a restart reaches the neutral screen."""
    before = _counts(engine)

    async def scenario() -> None:
        h = Harness(engine, phase_data.domain)
        for row in rows():
            if "." in row["trigger"] and row["router"] != "fallback":
                await h.text(700000001, "500000")
                assert "منقضی شده" in h.last_text(), row["handler"]

    asyncio.run(scenario())
    assert _counts(engine) == before
