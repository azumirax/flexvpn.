# ruff: noqa: F811
"""Admin reply-keyboard labels through the real dispatcher path, fed as production feeds it.

A label press is re-fed as its inline callback; that inner update must carry the same context
(`bot_domain`) or every target handler fails with a TypeError and the temporary-error alert.
"""

import asyncio

import pytest
from bot_harness import Harness, detached_routers, fsm_storage  # noqa: F401
from test_telegram_admin_quick import customer, tg_admin

from flexvpn.access import PermissionCode as P
from flexvpn.telegram_bot.domain import BotDomain
from flexvpn.telegram_bot.routers import admin_quick
from flexvpn.telegram_bot.routers.fallback import TEMPORARY_ERROR

pytestmark = pytest.mark.integration
ADMIN = 300_901
LIMITED = 300_902
CUSTOMER = 300_903


def _errors(h: Harness) -> list[str]:
    return [text for text in h.session.texts() if TEMPORARY_ERROR in text]


def test_every_admin_keyboard_label_opens_its_screen(
    engine, phase2_owner, bootstrap_config, fsm_storage
):
    tg_admin(engine, ADMIN, [(code, "global") for code in P])
    domain = BotDomain(engine, bootstrap_config)

    async def scenario() -> None:
        h = Harness(engine, domain)
        for label, target in admin_quick.TARGETS.items():
            sent = len(h.session.calls)
            await h.text(ADMIN, label)
            assert not _errors(h), (label, target)
            screens = [
                c
                for c in h.session.calls[sent:]
                if c.method in ("SendMessage", "EditMessageText", "SendPhoto")
            ]
            assert screens, (label, target)
            assert admin_quick.DENIED not in h.last_text(), (label, target)
            await h.text(ADMIN, "/cancel")  # leave a lookup step before the next label
        # The lookup step a label opens is a real FSM step: the next text is its answer.
        await h.text(ADMIN, "مدیریت سرویس مشتری")
        assert "/cancel" in h.last_text()
        await h.text(ADMIN, "999999999")
        assert admin_quick.MISSING in h.last_text() and not _errors(h)

    asyncio.run(scenario())


def test_keyboard_labels_keep_identity_and_permission_checks(
    engine, phase2_owner, bootstrap_config, fsm_storage
):
    tg_admin(engine, LIMITED, [(P.USERS_READ, "global")])
    customer(engine, CUSTOMER)
    domain = BotDomain(engine, bootstrap_config)

    async def scenario() -> None:
        h = Harness(engine, domain)
        await h.text(LIMITED, "خلاصهٔ فروش")  # an admin without the permission
        assert admin_quick.DENIED in h.session.texts()
        assert "گزارش فروش" not in h.last_text() and not _errors(h)
        await h.text(CUSTOMER, "خلاصهٔ فروش")  # a customer's text is not a menu press
        assert "گزارش فروش" not in h.last_text() and not _errors(h)

    asyncio.run(scenario())
