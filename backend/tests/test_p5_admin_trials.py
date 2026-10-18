# ruff: noqa: F811
"""P5-U10/U11: the native Admin trial lookup never traps the Admin, and the trial screen shows
one customer's relevant status only."""

import asyncio

import pytest
from bot_harness import Harness, detached_routers, fsm_storage  # noqa: F401
from sqlalchemy import update
from sqlalchemy.orm import Session
from test_telegram_admin_quick import tg_admin
from test_test_offers import claim, foundation  # noqa: F401

from flexvpn.access import PermissionCode as P
from flexvpn.models import TestOffer
from flexvpn.telegram_bot.domain import BotDomain
from flexvpn.telegram_bot.routers import admin_quick

pytestmark = pytest.mark.integration
ADMIN = 300_777
CUSTOMER = 100000009  # the `foundation` fixture's customer


def _setup(engine, foundation):
    user, _, offers = foundation
    claim(engine, user, offers[0])
    with Session(engine) as s, s.begin():
        s.execute(update(TestOffer).where(TestOffer.id == offers[2]).values(enabled=False))
    actor, *_ = tg_admin(engine, ADMIN, [(P.TRIALS_READ, "global"), (P.TRIALS_MANAGE, "global")])
    return user, offers, actor


def test_trial_card_lists_only_what_matters_for_this_customer(
    engine, phase2_owner, foundation, bootstrap_config
):
    user, offers, actor = _setup(engine, foundation)
    card = BotDomain(engine, bootstrap_config).trial_card(actor, user)
    by_id = {line.offer_id: line for line in card.offers}
    assert set(by_id) == {offers[0], offers[1]}  # the disabled, unclaimed offer is hidden
    assert by_id[offers[0]].claimed_at is not None and not by_id[offers[0]].claimable
    assert by_id[offers[1]].claimable and by_id[offers[1]].claimed_at is None
    assert card.latest is not None and card.latest.name == "Offer 0"
    assert card.resets == 0 and card.can_reset


def test_trial_lookup_recovers_from_every_bad_input(
    engine, phase2_owner, foundation, bootstrap_config, fsm_storage
):
    _setup(engine, foundation)
    domain = BotDomain(engine, bootstrap_config)

    async def scenario() -> None:
        h = Harness(engine, domain)
        await h.press(ADMIN, "qa:find:trials")
        assert "/cancel" in h.last_text()
        await h.text(ADMIN, "not a number")
        assert admin_quick.BAD_ID in h.last_text() and "admin:menu" in h.buttons()
        await h.text(ADMIN, "anything", hidden_forward=True)
        assert admin_quick.HIDDEN_FORWARD in h.last_text() and "admin:menu" in h.buttons()
        await h.text(ADMIN, "999999999")  # a real number, but no such customer
        assert admin_quick.MISSING in h.last_text() and "admin:menu" in h.buttons()
        typed = await h.text(ADMIN, str(CUSTOMER))  # the step was still open for a retry
        screen = h.last_text()
        assert "آخرین تست: Offer 0" in screen and "قابل دریافت: Offer 1" in screen
        assert "Offer 2" not in screen and "پنل وب" in screen
        assert "qa:find:trials" in h.buttons()
        assert typed.message_id in [
            c.params["message_id"] for c in h.session.named("DeleteMessage")
        ]
        # /cancel and Back leave the step from anywhere.
        await h.press(ADMIN, "qa:find:trials")
        await h.text(ADMIN, "/cancel")
        assert "عملیات لغو شد" in h.last_text() and "admin:menu" in h.buttons()
        await h.text(ADMIN, str(CUSTOMER))  # no longer read as a lookup
        assert "آخرین تست" not in h.last_text()
        await h.press(ADMIN, "qa:find:trials")
        await h.press(ADMIN, "admin:menu")
        await h.text(ADMIN, str(CUSTOMER))
        assert "آخرین تست" not in h.last_text()

    asyncio.run(scenario())


def test_trial_lookup_without_permission_fails_closed(
    engine, phase2_owner, foundation, bootstrap_config, fsm_storage
):
    user, *_ = _setup(engine, foundation)
    tg_admin(engine, 300_778, [(P.USERS_READ, "global")])
    domain = BotDomain(engine, bootstrap_config)

    async def scenario() -> None:
        h = Harness(engine, domain)
        await h.press(300_778, "qa:find:trials")
        await h.text(300_778, str(CUSTOMER))
        assert admin_quick.DENIED in h.last_text()
        assert "آخرین تست" not in h.last_text()

    asyncio.run(scenario())
    assert user is not None
