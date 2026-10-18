# ruff: noqa: F811
"""P5 Part 2 service screens end to end: text-only detail (U06/U08), real refresh (D04/D05),
QR progress/caption/privacy (U05/U12), rename idempotency (U07/X12) and rotation status (U04)."""

import asyncio
import threading
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from bot_harness import Harness, detached_routers, fsm_storage  # noqa: F401
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_phase4a_bot import phase_data  # noqa: F401

from flexvpn.identity import VerifiedCustomerPrincipal, link_telegram_identity
from flexvpn.models import (
    ProviderBinding,
    ProviderObservation,
    ProviderPoll,
    ServicePresentation,
)
from flexvpn.providers.base import ProviderError, ProviderErrorCode
from flexvpn.service_labels import LabelSuperseded, normalize_label
from flexvpn.service_refresh import RefreshThrottled
from flexvpn.telegram_bot import ui
from flexvpn.telegram_bot.callbacks import pack_uuid
from flexvpn.telegram_bot.routers import services

pytestmark = pytest.mark.integration
CUSTOMER = 700000001
STRANGER = 700000999


def _poll(engine, sub_id) -> None:
    with Session(engine) as s, s.begin():
        if s.get(ProviderPoll, sub_id) is None:
            s.add(ProviderPoll(subscription_id=sub_id, next_poll_at=datetime.now(UTC)))


def _executor_read(engine, sub_id, *, error: str | None = None) -> None:
    """What the ops executor records after its real PasarGuard read (tested in Part 1)."""
    with Session(engine) as s, s.begin():
        poll = s.get(ProviderPoll, sub_id)
        at = datetime.now(UTC)
        if error:
            poll.last_error_code, poll.last_error_at = error, at
            return
        binding = s.get(ProviderBinding, sub_id)
        s.add(
            ProviderObservation(
                subscription_id=sub_id,
                external_id=binding.group_external_id,
                state="active",
                used_bytes=1,
                lifetime_bytes=1,
                limit_bytes=None,
                observed_at=at,
            )
        )
        poll.last_observed_at = at


def _stranger(engine) -> None:
    with Session(engine) as s, s.begin():
        link_telegram_identity(s, telegram_id=STRANGER, username="stranger")


def test_service_detail_is_text_only_with_last_update_and_refresh(engine, phase_data, fsm_storage):
    _poll(engine, phase_data.first_service)

    async def scenario() -> None:
        h = Harness(engine, phase_data.domain)
        await h.press(CUSTOMER, f"svc:{pack_uuid(phase_data.first_service)}")
        methods = [call.method for call in h.session.calls]
        assert "SendPhoto" not in methods and "EditMessageMedia" not in methods
        assert "آخرین بروزرسانی" in h.last_text() and "هنوز ثبت نشده" in h.last_text()
        assert f"svc-rf:{pack_uuid(phase_data.first_service)}" in h.buttons()

    asyncio.run(scenario())


def test_refresh_shows_progress_then_the_new_verified_read(
    engine, phase_data, fsm_storage, monkeypatch
):
    sub = phase_data.first_service
    _poll(engine, sub)
    monkeypatch.setattr(services, "REFRESH_POLL_SECONDS", 0.05)

    async def scenario() -> None:
        h = Harness(engine, phase_data.domain)

        async def executor() -> None:
            await asyncio.sleep(0.2)
            await asyncio.to_thread(_executor_read, engine, sub)

        task = asyncio.create_task(executor())
        await h.press(CUSTOMER, f"svc-rf:{pack_uuid(sub)}")
        await task
        assert h.answers()[0]["text"] == "در حال بروزرسانی…"  # immediate, honest progress
        edits = [c.params["text"] for c in h.session.named("EditMessageText")]
        assert "در حال دریافت وضعیت تازه" in edits[0]
        assert "وضعیت از سرور به‌روز شد" in edits[-1]
        with Session(engine) as s:
            poll = s.get(ProviderPoll, sub)
            assert poll.refresh_requested_at is not None  # a real read was requested
            assert poll.next_poll_at < poll.refresh_requested_at  # served before the schedule

    asyncio.run(scenario())


def test_refresh_failure_busy_and_timeout_are_reported_not_hidden(
    engine, phase_data, fsm_storage, monkeypatch
):
    sub = phase_data.first_service
    _poll(engine, sub)
    monkeypatch.setattr(services, "REFRESH_POLL_SECONDS", 0.05)
    monkeypatch.setattr(services, "REFRESH_WAIT_SECONDS", 0.3)

    async def scenario() -> None:
        h = Harness(engine, phase_data.domain)
        # No executor answer within the wait: the screen says so and offers a re-check.
        await h.press(CUSTOMER, f"svc-rf:{pack_uuid(sub)}")
        assert "هنوز پاسخی از سرور سرویس نرسیده" in h.last_text()
        assert f"svc-rf-st:{pack_uuid(sub)}" in h.buttons()
        await asyncio.to_thread(_executor_read, engine, sub, error="timeout")
        await h.press(CUSTOMER, f"svc-rf-st:{pack_uuid(sub)}")
        assert "بروزرسانی ناموفق بود" in h.last_text()
        assert h.answers()[-1]["text"] == "بروزرسانی ناموفق بود."
        # The failed read is shown as an outage on the ordinary detail screen too.
        await h.press(CUSTOMER, f"svc:{pack_uuid(sub)}")
        assert "ارتباط با سرور سرویس فعلاً برقرار نیست" in h.last_text()

    asyncio.run(scenario())


def test_refresh_result_never_overwrites_a_screen_the_customer_moved_to(
    engine, phase_data, fsm_storage, monkeypatch
):
    sub = phase_data.first_service
    _poll(engine, sub)
    monkeypatch.setattr(services, "REFRESH_POLL_SECONDS", 0.05)

    async def scenario() -> None:
        h = Harness(engine, phase_data.domain)

        async def customer_moves_on() -> None:
            await asyncio.sleep(0.15)
            await h.press(CUSTOMER, f"svc-tl:{pack_uuid(sub)}")  # same message, new screen
            await asyncio.to_thread(_executor_read, engine, sub)

        await asyncio.gather(h.press(CUSTOMER, f"svc-rf:{pack_uuid(sub)}"), customer_moves_on())
        assert "تاریخچه سرویس" in h.last_text()

    asyncio.run(scenario())


def test_refresh_is_owner_only_and_throttle_is_visible(engine, phase_data, fsm_storage):
    sub = phase_data.first_service
    _poll(engine, sub)
    _stranger(engine)

    async def scenario() -> None:
        h = Harness(engine, phase_data.domain)
        await h.press(STRANGER, f"svc-rf:{pack_uuid(sub)}")
        assert h.answers()[-1]["show_alert"] is True
        with Session(engine) as s:
            assert s.get(ProviderPoll, sub).refresh_requested_at is None

    asyncio.run(scenario())
    callback = MagicMock()
    callback.data = f"svc-rf:{pack_uuid(sub)}"
    callback.id = "throttled"
    callback.answer = AsyncMock()
    domain = SimpleNamespace(request_service_refresh=MagicMock(side_effect=RefreshThrottled(60)))
    asyncio.run(services.service_refresh(callback, phase_data.actor, domain))
    callback.answer.assert_awaited_once_with(
        "درخواست‌های بروزرسانی زیاد بود؛ حدود یک دقیقه دیگر دوباره تلاش کنید.", show_alert=True
    )


# ---------------------------------------------------------------- QR


def _link(monkeypatch, domain, value="https://panel.invalid/sub/secret-token", error=None):
    async def link(actor, sub_id):
        if error:
            raise error
        domain.service(actor, sub_id)  # ownership as the real adapter path enforces it
        return SecretStr(value)

    monkeypatch.setattr(domain, "access_link", link)


def test_qr_acknowledges_first_and_captions_the_service_name(
    engine, phase_data, fsm_storage, monkeypatch
):
    sub = phase_data.first_service
    _link(monkeypatch, phase_data.domain)

    async def scenario() -> None:
        h = Harness(engine, phase_data.domain)
        await h.press(CUSTOMER, f"svc-qr:{pack_uuid(sub)}")
        assert h.session.calls.index(h.session.named("AnswerCallbackQuery")[0]) < (
            h.session.calls.index(h.session.named("SendPhoto")[0])
        )
        assert h.answers()[0]["text"] == services.QR_PREPARING
        caption = h.session.named("SendPhoto")[0].params["caption"]
        plan = phase_data.domain.service(phase_data.actor, sub).plan_name
        assert f"QR اتصال — {plan}" in caption  # auto label: the plan name
        assert "secret-token" not in caption
        # A customer-chosen label replaces the plan name; HTML in it stays text.
        proposal = phase_data.domain.propose_service_label(phase_data.actor, sub, "<b>خانه</b>")
        phase_data.domain.confirm_service_label(phase_data.actor, proposal.id)
        first_qr = h.session.named("SendPhoto")[0]
        await h.press(CUSTOMER, f"svc-qr:{pack_uuid(sub)}")
        caption = h.session.named("SendPhoto")[-1].params["caption"]
        assert "QR اتصال — &lt;b&gt;خانه&lt;/b&gt;" in caption
        # The previous QR photo of this service is removed by the new one.
        assert any(c.params.get("message_id") for c in h.session.named("DeleteMessage"))
        assert first_qr is not None

    asyncio.run(scenario())


def test_qr_failures_and_foreign_services_never_send_an_image(
    engine, phase_data, fsm_storage, monkeypatch
):
    sub = phase_data.first_service
    _stranger(engine)

    async def scenario() -> None:
        _link(monkeypatch, phase_data.domain, error=ProviderError(ProviderErrorCode.TIMEOUT))
        h = Harness(engine, phase_data.domain)
        await h.press(CUSTOMER, f"svc-qr:{pack_uuid(sub)}")
        assert not h.session.named("SendPhoto")
        assert services.LINK_UNAVAILABLE in h.last_text()
        assert f"svc:{pack_uuid(sub)}" in h.buttons()
        _link(monkeypatch, phase_data.domain)
        await h.press(STRANGER, f"svc-qr:{pack_uuid(sub)}")
        assert not h.session.named("SendPhoto")

    asyncio.run(scenario())


def test_qr_caption_is_bounded_and_escaped():
    caption = services.qr_caption("ن" * 200)
    assert len(caption) < 1024 and "…" in caption
    assert "QR اتصال — &lt;i&gt;نام" in services.qr_caption("<i>نام")


# ---------------------------------------------------------------- rename


def test_rename_success_replay_and_superseded_proposals(engine, phase_data, fsm_storage):
    sub = phase_data.first_service
    domain = phase_data.domain

    async def scenario() -> None:
        h = Harness(engine, domain)
        await h.press(CUSTOMER, f"label:{pack_uuid(sub)}")
        typed = await h.text(CUSTOMER, "خانه")
        old_ok = next(b for b in h.buttons() if b.startswith("label-ok:"))
        # Typed name is removed once processed into a proposal (P5-U13).
        assert any(
            c.params["message_id"] == typed.message_id for c in h.session.named("DeleteMessage")
        )
        await h.text(CUSTOMER, "دفتر")  # a newer proposal while still in the step
        new_ok = next(b for b in h.buttons() if b.startswith("label-ok:"))
        await h.press(CUSTOMER, old_ok)  # older proposal: refused, nothing written
        assert "پیشنهاد جدیدتری" in h.answers()[-1]["text"]
        assert domain.service(phase_data.actor, sub).label != "خانه"
        await h.press(CUSTOMER, new_ok)
        assert h.answers()[-1]["text"] == services.RENAMED
        assert services.RENAMED in h.last_text()
        assert domain.service(phase_data.actor, sub).label == "دفتر"
        await h.press(CUSTOMER, new_ok)  # double tap: the same success, no second write
        assert h.answers()[-1]["text"] == services.RENAMED
        # A later rename, then the earlier confirm button again: never overwrites.
        await h.press(CUSTOMER, f"label:{pack_uuid(sub)}")
        await h.text(CUSTOMER, "کار")
        await h.press(CUSTOMER, next(b for b in h.buttons() if b.startswith("label-ok:")))
        await h.press(CUSTOMER, new_ok)
        assert "قبلاً انجام شده بود" in h.last_text()
        assert domain.service(phase_data.actor, sub).label == "کار"

    asyncio.run(scenario())


def test_rename_domain_rules_and_concurrent_confirmation(engine, phase_data):
    domain, sub = phase_data.domain, phase_data.first_service
    first = domain.propose_service_label(phase_data.actor, sub, "الف")
    second = domain.propose_service_label(phase_data.actor, sub, "ب")
    with pytest.raises(LabelSuperseded):
        domain.confirm_service_label(phase_data.actor, first.id)
    results, barrier = [], threading.Barrier(2)

    def confirm() -> None:
        barrier.wait()
        results.append(domain.confirm_service_label(phase_data.actor, second.id))

    threads = [threading.Thread(target=confirm) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(item.replayed for item in results) == [False, True]
    assert {item.service.label for item in results} == {"ب"}
    other = VerifiedCustomerPrincipal(phase_data.owner_actor.user_id)
    with pytest.raises((ValueError, LookupError, PermissionError)):
        domain.confirm_service_label(other, second.id)
    with Session(engine) as s:
        assert s.get(ServicePresentation, sub).label == "ب"


def test_label_normalization_handles_persian_letters_joiners_and_controls():
    assert normalize_label("علي كاظمي") == normalize_label("علی کاظمی")
    assert normalize_label("علي")[0] == "علی"
    assert normalize_label("می‌‌خواهم‌")[0] == "می‌خواهم"
    assert normalize_label("کِتاب")[1] == normalize_label("کتاب")[1]  # diacritics do not differ
    assert normalize_label("❤️ خانه")[1] == normalize_label("❤ خانه")[1]
    for bad in ("‮خانه", "خانه⁦", "‌‌", "a\x00b", "  "):
        with pytest.raises(ValueError):
            normalize_label(bad)


# ---------------------------------------------------------------- rotation status and old screens


def test_rotation_status_check_always_answers(monkeypatch):
    sub = __import__("uuid").uuid4()
    rendered = []

    async def edit(event, text, markup, **kwargs):
        rendered.append((text, kwargs.get("notice")))

    monkeypatch.setattr(services, "edit_or_send", edit)
    domain = SimpleNamespace(link_rotation_status=MagicMock(return_value="running"))
    callback = SimpleNamespace(data=f"svc-rot-st:{pack_uuid(sub)}", answer=AsyncMock())
    actor = VerifiedCustomerPrincipal(__import__("uuid").uuid4())
    asyncio.run(services.rotation_status(callback, actor, domain))
    asyncio.run(services.rotation_status(callback, actor, domain))
    assert [notice for _, notice in rendered] == [services.ROTATION_NOTICE["running"]] * 2
    assert all("آخرین بررسی" in text for text, _ in rendered)


def _screen(message_id: int = 7) -> MagicMock:
    from aiogram.exceptions import TelegramBadRequest
    from aiogram.methods import EditMessageText
    from aiogram.types import Message

    message = MagicMock(spec=Message)
    message.photo = None
    message.chat = SimpleNamespace(id=55)
    message.message_id = message_id
    message.edit_text = AsyncMock(
        side_effect=TelegramBadRequest(EditMessageText(text="x"), "message is not modified")
    )
    return message


def _callback(message, callback_id="c1"):
    from aiogram.types import CallbackQuery

    event = MagicMock(spec=CallbackQuery)
    event.id, event.message, event.answer = callback_id, message, AsyncMock()
    return event


def test_old_and_unchanged_screens_get_a_visible_answer():
    ui.reset_state()
    same = _screen()
    event = _callback(same)
    asyncio.run(ui.edit_or_send(event, "x", None, notice="ok"))
    event.answer.assert_awaited_once_with(ui.UNCHANGED)
    old = _screen(8)
    ui._superseded.put(ui._message_key(old))
    late = _callback(old, "c2")
    asyncio.run(ui.edit_or_send(late, "x", None))
    late.answer.assert_awaited_once_with(ui.OLD_SCREEN)
    old.edit_text.assert_not_awaited()
    ui.reset_state()


def test_delayed_follow_up_is_dropped_after_any_newer_render():
    ui.reset_state()
    screen = _screen(9)
    screen.edit_text = AsyncMock(return_value=MagicMock())
    asyncio.run(ui.edit_or_send(_callback(screen, "a"), "first", None))
    version = ui.screen_version(screen)
    asyncio.run(ui.edit_or_send(_callback(screen, "b"), "second", None))
    asyncio.run(ui.edit_or_send(_callback(screen, "c"), "late", None, if_version=version))
    assert [call.args[0] for call in screen.edit_text.await_args_list] == ["first", "second"]
    ui.reset_state()


def test_qr_photos_are_tracked_per_chat_and_service():
    bot = MagicMock(spec=services.Bot)
    bot.delete_message = MagicMock(return_value=asyncio.sleep(0))
    sub = __import__("uuid").uuid4()

    async def run() -> None:
        services._qr_photos.put(1, {sub: 10})
        services._retire_qr(bot, 1, sub)
        await ui.settle()

    asyncio.run(run())
    bot.delete_message.assert_called_once_with(chat_id=1, message_id=10)
    assert services._qr_photos.get(1) == {}


def test_committed_change_with_failed_telegram_reply_is_never_applied_twice(
    engine, phase_data, fsm_storage, monkeypatch
):
    """DB commit succeeded, the screen update failed: the retry shows the earlier result."""
    from aiogram.exceptions import TelegramNetworkError
    from aiogram.methods import EditMessageText

    from flexvpn.models import LinkRotation, ServiceLabelProposal

    sub = phase_data.first_service
    monkeypatch.setattr(services, "ensure_current_membership", AsyncMock(return_value=True))

    async def scenario() -> None:
        h = Harness(engine, phase_data.domain)
        await h.press(CUSTOMER, f"label:{pack_uuid(sub)}")
        await h.text(CUSTOMER, "سفر")
        ok = next(b for b in h.buttons() if b.startswith("label-ok:"))
        h.session.fail["EditMessageText"] = TelegramNetworkError(EditMessageText(text="x"), "lost")
        await h.press(CUSTOMER, ok)
        assert "خطای موقتی" in h.answers()[-1]["text"]  # honest: the screen did not update
        assert phase_data.domain.service(phase_data.actor, sub).label == "سفر"  # but it did commit
        await h.press(CUSTOMER, ok)
        assert h.answers()[-1]["text"] == services.RENAMED
        with Session(engine) as s:
            confirmed = s.scalars(
                select(ServiceLabelProposal.confirmed_at).where(
                    ServiceLabelProposal.subscription_id == sub
                )
            ).all()
            assert len([value for value in confirmed if value is not None]) == 1
        # Link change: same per-screen nonce after a lost reply is the same single request.
        h.session.fail["EditMessageText"] = TelegramNetworkError(EditMessageText(text="x"), "lost")
        await h.press(CUSTOMER, f"svc-rot-ok:{pack_uuid(sub)}:abcdef")
        await h.press(CUSTOMER, f"svc-rot-ok:{pack_uuid(sub)}:abcdef")
        with Session(engine) as s:
            assert (
                len(
                    s.scalars(select(LinkRotation).where(LinkRotation.subscription_id == sub)).all()
                )
                == 1
            )

    asyncio.run(scenario())
