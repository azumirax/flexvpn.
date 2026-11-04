# ruff: noqa: F811
"""Access-link rotation through the provider-operation pipeline (synthetic v5.4.1 panel)."""

import asyncio
import math
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_pasarguard import USER, adapter
from test_phase4a_bot import phase_data  # noqa: F401

from flexvpn import link_rotation, provisioning
from flexvpn.models import (
    AutoRenewPreference,
    InventoryEvent,
    JournalEntry,
    LinkRotation,
    OutboxEvent,
    ProviderBinding,
    ProviderOperation,
    ServiceOrder,
    Subscription,
    SubscriptionTerm,
)
from flexvpn.providers.base import (
    ProviderAccountSnapshot,
    ProviderConnectionObservation,
    ProviderError,
    ProviderErrorCode,
    ProviderGroupDescriptor,
    ProviderHealth,
    ProviderSubscriptionDescriptor,
    ProviderUsageObservation,
)
from flexvpn.service_lifecycle import ServiceBusy, _blockers, timeline
from flexvpn.telegram_bot.callbacks import pack_uuid
from flexvpn.telegram_bot.routers import services

PROTOCOLS = ("vmess", "vless", "trojan", "shadowsocks", "hysteria")


class Panel:
    """Models revoke_sub from the v5.4.1 source: sub_revoked_at plus fresh credentials."""

    def __init__(self, binding, account_id, *, mode="ok", owner=None):
        self.binding, self.account_id, self.mode = binding, account_id, mode
        self.owner = owner or binding.ownership_marker
        self.generation, self.revokes, self.revoked_at = 0, 0, None
        self.limit, self.expires = 50 * 10**9, datetime(2030, 1, 1, tzinfo=UTC)

    def credentials(self):
        return tuple((name, f"{name}-{self.generation}") for name in PROTOCOLS)

    def link(self):
        # Token payload carries ceil(now) as in app/utils/jwt.py; each read differs.
        return f"https://sub.example.test/sub/{math.ceil(datetime.now(UTC).timestamp())}-{uuid4()}"

    def snapshot(self):
        now = datetime.now(UTC)
        return ProviderAccountSnapshot(
            external_id=self.account_id,
            state="active",
            usage=ProviderUsageObservation(self.limit, 10, 10, self.limit - 10, "no_reset"),
            connection=ProviderConnectionObservation(None),
            subscription=ProviderSubscriptionDescriptor(SecretStr(self.link())),
            expires_at=self.expires,
            created_at=now,
            on_hold_duration_seconds=None,
            on_hold_timeout=None,
            observed_at=now,
            username=self.binding.username,
            group_ids=(self.binding.group_external_id,),
            ownership_marker=self.owner,
            credentials=tuple((n, link_rotation_digest(v)) for n, v in self.credentials()),
        )

    async def health(self):
        return ProviderHealth("5.4.1", 1)

    async def require_write(self, *capabilities):
        # Issue #83: the real adapter checks the observed version against the contract registry.
        from flexvpn.providers.compatibility import check_write

        check_write("5.4.1", *capabilities)
        return "5.4.1"

    async def read_group(self, external_id):
        return ProviderGroupDescriptor(external_id, "g", True)

    async def find_account(self, username):
        return self.snapshot()

    async def read_account(self, external_id):
        return self.snapshot()

    async def revoke_subscription(self, external_id):
        self.revokes += 1
        if self.mode == "reject":
            raise ProviderError(ProviderErrorCode.INVALID_REQUEST)
        if self.mode == "timeout_before":
            raise ProviderError(ProviderErrorCode.UNCERTAIN_MUTATION)
        if self.mode == "partial":
            self.generation += 1
            self.credentials = lambda: tuple(
                (n, f"{n}-{0 if n == 'vmess' else self.generation}") for n in PROTOCOLS
            )
        else:
            self.generation += 1
            self.revoked_at = datetime.now(UTC)
        if self.mode == "timeout_after":
            raise ProviderError(ProviderErrorCode.UNCERTAIN_MUTATION)
        return self.snapshot()


def link_rotation_digest(value):
    import hashlib

    return hashlib.sha256(value.encode()).hexdigest()


def panel_for(engine, sub_id, **kwargs):
    with Session(engine) as s:
        binding = s.get(ProviderBinding, sub_id)
        account = s.get(Subscription, sub_id).provider_account_id
        s.expunge(binding)
    panel = Panel(binding, account, **kwargs)
    return panel, lambda endpoint, secret: panel


def request(engine, actor, sub_id, key="tg:1:1"):
    with Session(engine) as s, s.begin():
        return link_rotation.request_rotation(s, actor, sub_id, key=key)


def execute(engine, operation_id, factory):
    try:
        asyncio.run(provisioning.execute_operation(engine, operation_id, factory))
    except (ProviderError, ValueError) as error:
        return error
    return None


def status(engine, operation_id):
    with Session(engine) as s:
        return s.get(ProviderOperation, operation_id).status


def outbox(engine, kind):
    with Session(engine) as s:
        return s.scalar(
            select(func.count()).select_from(OutboxEvent).where(OutboxEvent.event_type == kind)
        )


def entitlement_state(engine, sub_id):
    with Session(engine) as s:
        sub = s.get(Subscription, sub_id)
        return (
            sub.state,
            sub.activation_at,
            sub.expiry_at,
            sub.confirmed_term_id,
            sub.provider_group_id,
            sub.provider_account_id,
            s.scalar(select(func.count()).select_from(SubscriptionTerm)),
            s.scalar(select(func.count()).select_from(JournalEntry)),
            s.scalar(select(func.count()).select_from(ServiceOrder)),
            s.scalar(select(func.count()).select_from(InventoryEvent)),
            bool(s.get(AutoRenewPreference, sub_id)),
        )


def test_owner_only_and_duplicate_requests_resolve_to_one_operation(engine, phase_data):
    sub_id = phase_data.first_service
    with pytest.raises(LookupError):
        request(engine, phase_data.owner_actor, sub_id)
    first = request(engine, phase_data.actor, sub_id, key="tg:1:5")
    assert request(engine, phase_data.actor, sub_id, key="tg:1:5") == first  # Double tap.
    # A different update/key while one rotation is unresolved joins the same intent.
    assert request(engine, phase_data.actor, sub_id, key="tg:1:6") == first
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(LinkRotation)) == 1
        operation = s.get(ProviderOperation, first)
        assert operation.operation_type == "rotate_link" and operation.term_id is None
    assert outbox(engine, "provider.execute") >= 1


def test_concurrent_rotation_requests_create_one_operation(engine, phase_data):
    from concurrent.futures import ThreadPoolExecutor

    sub_id = phase_data.first_service
    with ThreadPoolExecutor(4) as pool:
        results = list(
            pool.map(lambda i: request(engine, phase_data.actor, sub_id, key=f"tg:1:{i}"), range(4))
        )
    assert len(set(results)) == 1


def test_successful_rotation_preserves_entitlement_and_notifies(engine, phase_data):
    sub_id = phase_data.first_service
    before = entitlement_state(engine, sub_id)
    operation_id = request(engine, phase_data.actor, sub_id)
    panel, factory = panel_for(engine, sub_id)
    assert execute(engine, operation_id, factory) is None
    assert status(engine, operation_id) == "succeeded" and panel.revokes == 1
    assert entitlement_state(engine, sub_id) == before
    with Session(engine) as s:
        row = s.get(LinkRotation, operation_id)
        assert row.dispatched_at is not None
        assert set(row.before_credentials) == set(PROTOCOLS)
        assert all(len(value) == 64 for value in row.before_credentials.values())
        stored = repr(row.before_credentials) + repr(row.before_entitlement)
        assert "sub.example.test" not in stored and "vmess-0" not in stored
    assert outbox(engine, "subscription.link_rotated") == 1
    # Re-running a completed intent never calls revoke_sub again.
    assert execute(engine, operation_id, factory) is None and panel.revokes == 1
    with Session(engine) as s:
        kinds = [kind for kind, _ in timeline(s, phase_data.actor, sub_id)]
        assert kinds.count("link_rotated") == 1


def test_timeout_after_provider_mutated_reconciles_to_success_without_second_call(
    engine, phase_data
):
    sub_id = phase_data.first_service
    operation_id = request(engine, phase_data.actor, sub_id)
    panel, factory = panel_for(engine, sub_id, mode="timeout_after")
    assert isinstance(execute(engine, operation_id, factory), ProviderError)
    assert status(engine, operation_id) == "uncertain" and panel.revokes == 1
    assert execute(engine, operation_id, factory) is None
    assert status(engine, operation_id) == "succeeded" and panel.revokes == 1
    assert outbox(engine, "subscription.link_rotated") == 1


def test_timeout_before_mutation_reconciles_to_failure_without_second_call(engine, phase_data):
    sub_id = phase_data.first_service
    before = entitlement_state(engine, sub_id)
    operation_id = request(engine, phase_data.actor, sub_id)
    panel, factory = panel_for(engine, sub_id, mode="timeout_before")
    execute(engine, operation_id, factory)
    assert status(engine, operation_id) == "uncertain"
    # Each read returns a different subscription URL; that alone never proves rotation.
    execute(engine, operation_id, factory)
    assert status(engine, operation_id) == "failed" and panel.revokes == 1
    assert outbox(engine, "subscription.link_rotation_failed") == 1
    assert outbox(engine, "subscription.link_rotated") == 0
    assert entitlement_state(engine, sub_id) == before
    # The customer may start a fresh, separately keyed rotation afterwards.
    assert request(engine, phase_data.actor, sub_id, key="tg:1:9") != operation_id


def test_ambiguous_result_stays_uncertain_and_escalates_to_manual_review(engine, phase_data):
    sub_id = phase_data.first_service
    operation_id = request(engine, phase_data.actor, sub_id)
    panel, factory = panel_for(engine, sub_id, mode="partial")
    for _ in range(link_rotation.REVIEW_AFTER):
        execute(engine, operation_id, factory)
    assert status(engine, operation_id) == "uncertain" and panel.revokes == 1
    assert outbox(engine, "provider.rotation_manual_review") == 1
    # Unresolved rotation fences deletion and other provider work until reconciled.
    with Session(engine) as s, pytest.raises(ServiceBusy):
        _blockers(s, s.get(Subscription, sub_id))


def test_entitlement_change_during_rotation_is_ambiguous(engine, phase_data):
    sub_id = phase_data.first_service
    operation_id = request(engine, phase_data.actor, sub_id)
    panel, factory = panel_for(engine, sub_id, mode="timeout_after")
    execute(engine, operation_id, factory)
    panel.limit += 1  # Someone else changed traffic; credentials alone are not enough.
    execute(engine, operation_id, factory)
    assert status(engine, operation_id) == "uncertain"


def test_provider_ownership_mismatch_never_revokes(engine, phase_data):
    sub_id = phase_data.first_service
    operation_id = request(engine, phase_data.actor, sub_id)
    panel, factory = panel_for(engine, sub_id, owner="flexvpn:someone-else")
    assert isinstance(execute(engine, operation_id, factory), ProviderError)
    assert panel.revokes == 0 and status(engine, operation_id) != "succeeded"
    with Session(engine) as s:
        assert s.get(LinkRotation, operation_id).dispatched_at is None


def test_definite_rejection_fails_without_retry(engine, phase_data):
    sub_id = phase_data.first_service
    operation_id = request(engine, phase_data.actor, sub_id)
    panel, factory = panel_for(engine, sub_id, mode="reject")
    execute(engine, operation_id, factory)
    assert status(engine, operation_id) == "failed" and panel.revokes == 1
    execute(engine, operation_id, factory)
    assert panel.revokes == 1


def test_verdict_rules():
    base = Panel(SimpleNamespace(username="fx", group_external_id="9", ownership_marker="m"), "1")
    before = base.snapshot()
    creds, ent = dict(before.credentials), link_rotation.entitlement(before)
    assert link_rotation.verdict(creds, ent, before) == "unchanged"
    base.generation += 1
    assert link_rotation.verdict(creds, ent, base.snapshot()) == "rotated"
    # A different subscription URL with identical credentials is not a rotation.
    assert (
        link_rotation.verdict(
            creds, ent, replace(before, subscription=base.snapshot().subscription)
        )
        == "unchanged"
    )
    assert (
        link_rotation.verdict(creds, ent, replace(base.snapshot(), credentials=())) == "ambiguous"
    )
    assert link_rotation.verdict({}, ent, before) == "ambiguous"


def test_old_link_invalidation_contract():
    """Mirror of v5.4.1 validation: reject when sub_revoked_at > ceil(token created time)."""

    def valid(token_created_ceil, revoked_at):
        return revoked_at is None or not revoked_at.timestamp() > token_created_ceil

    issued = math.ceil(datetime(2030, 1, 1, 10, 0, 0, tzinfo=UTC).timestamp())
    revoked = datetime(2030, 1, 1, 10, 0, 5, tzinfo=UTC)
    assert valid(issued, None)
    assert not valid(issued, revoked)  # Links issued before rotation stop working.
    assert valid(math.ceil(revoked.timestamp()) + 1, revoked)  # Fresh links work.


def test_adapter_calls_by_id_revoke_sub_once_and_parses_credential_digests():
    calls = []

    def handler(request):
        calls.append((request.method, request.url.path))
        if request.url.path == "/api/system/resources":
            return httpx.Response(200, json={"version": "5.4.1", "uptime_seconds": 1})
        payload = {
            **USER,
            "proxy_settings": {
                "vmess": {"id": "11111111-1111-4111-8111-111111111111"},
                "vless": {"id": "22222222-2222-4222-8222-222222222222", "flow": ""},
                "trojan": {"password": "t-secret"},
                "shadowsocks": {"password": "s-secret-long-enough-xx", "method": "aes"},
            },
        }
        return httpx.Response(200, json=payload)

    snapshot = asyncio.run(adapter(handler).revoke_subscription("12"))
    # Issue #83: one version read (write precondition), then exactly one revoke_sub.
    assert calls == [("GET", "/api/system/resources"), ("POST", "/api/user/by-id/12/revoke_sub")]
    names = [name for name, _ in snapshot.credentials]
    assert names == ["vmess", "vless", "trojan", "shadowsocks"]
    assert "t-secret" not in repr(snapshot) and "t-secret" not in str(snapshot.credentials)

    def timeout(request):
        if request.url.path == "/api/system/resources":
            return httpx.Response(200, json={"version": "5.4.1", "uptime_seconds": 1})
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(ProviderError) as error:
        asyncio.run(adapter(timeout).revoke_subscription("12"))
    assert error.value.code == ProviderErrorCode.UNCERTAIN_MUTATION


def test_rotation_confirmation_screen_and_duplicate_safe_key(monkeypatch):
    rendered = AsyncMock()
    monkeypatch.setattr(services, "edit_or_send", rendered)
    monkeypatch.setattr(services, "ensure_current_membership", AsyncMock(return_value=True))
    sub_id = uuid4()
    domain = SimpleNamespace(
        service=MagicMock(return_value=SimpleNamespace(label="خانه")),
        request_link_rotation=MagicMock(return_value=uuid4()),
        link_rotation_status=MagicMock(return_value="pending"),
    )
    callback = SimpleNamespace(data=f"svc-rot:{pack_uuid(sub_id)}", answer=AsyncMock())
    asyncio.run(services.rotation_confirm(callback, object(), object(), domain))
    assert services.ROTATION_WARNING in rendered.await_args.args[1]
    domain.request_link_rotation.assert_not_called()  # Nothing happens before confirmation.
    first = next(
        b.callback_data
        for row in rendered.await_args.args[2].inline_keyboard
        for b in row
        if b.callback_data.startswith("svc-rot-ok:")
    )
    for _ in range(2):
        callback = SimpleNamespace(data=first, answer=AsyncMock())
        asyncio.run(services.rotation_request(callback, object(), object(), domain))
    keys = {call.args[2] for call in domain.request_link_rotation.call_args_list}
    assert len(keys) == 1  # Double taps on one confirmation share an idempotency key.
    reopened = SimpleNamespace(data=f"svc-rot:{pack_uuid(sub_id)}", answer=AsyncMock())
    asyncio.run(services.rotation_confirm(reopened, object(), object(), domain))
    again = next(
        b.callback_data
        for row in rendered.await_args.args[2].inline_keyboard
        for b in row
        if b.callback_data.startswith("svc-rot-ok:")
    )
    assert again != first  # A later confirmation of the same service is a new intent.
    domain.request_link_rotation.side_effect = link_rotation.RotationUnavailable("in progress")
    callback.answer = AsyncMock()
    asyncio.run(services.rotation_request(callback, object(), object(), domain))
    callback.answer.assert_awaited_with(services.BUSY, show_alert=True)


def test_rotation_notice_reaches_owner_without_the_link(engine, phase_data):
    from test_phase4b_notifications import FakeSender, drain, run

    sub_id = phase_data.first_service
    drain(engine)
    operation_id = request(engine, phase_data.actor, sub_id)
    _, factory = panel_for(engine, sub_id)
    execute(engine, operation_id, factory)
    sender = FakeSender()
    run(engine, sender)
    ((chat, item),) = sender.sent
    assert chat == 700000001 and "قبلی دیگر کار نمی‌کند" in item.text
    assert "https://" not in item.text
    assert [b[1].split(":")[0] for row in item.buttons for b in row] == ["svc-link"]


@pytest.mark.parametrize("mode", ["ok", "timeout_after"])
def test_executor_rotates_promptly_and_reconciles_a_lost_reply(
    engine, phase_data, monkeypatch, mode
):
    """P5: rotation is dispatched by the ops executor on commit, not on the next 60s beat; a
    lost revoke_sub reply is retried as read-back only."""
    import time
    from datetime import timedelta

    from flexvpn import ops

    sub_id = phase_data.first_service
    panel, factory = panel_for(engine, sub_id, mode=mode)
    monkeypatch.setattr(provisioning, "_retry_delay", lambda claim, error: timedelta(0))

    async def main():
        stopping = asyncio.Event()
        task = asyncio.create_task(
            ops.run(engine, factory, mutations=True, stopping=stopping, sweep_seconds=0.2)
        )
        await asyncio.sleep(0.3)
        started = time.perf_counter()
        operation_id = await asyncio.to_thread(request, engine, phase_data.actor, sub_id)
        while status(engine, operation_id) != "succeeded":
            assert time.perf_counter() - started < 5
            await asyncio.sleep(0.01)
        stopping.set()
        await task
        return operation_id

    operation_id = asyncio.run(main())
    assert panel.revokes == 1 and outbox(engine, "subscription.link_rotated") == 1
    with Session(engine) as s:
        assert s.get(LinkRotation, operation_id).dispatched_at is not None
