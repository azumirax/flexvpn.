"""P5 Part 1: ops executor, 8-character usernames, state-aware polling and manual refresh.

Real PostgreSQL (LISTEN/NOTIFY, advisory locks, SKIP LOCKED) with the deterministic v5.4.1
transport from test_live_provisioning; never live HTTP.
"""

# ruff: noqa: F811
import asyncio
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session
from test_live_provisioning import Panel
from test_test_offers import claim, foundation  # noqa: F401

from flexvpn import ops, service_refresh, subscription_alerts, test_offers
from flexvpn import provisioning as p
from flexvpn.identity import VerifiedCustomerPrincipal
from flexvpn.models import (
    OutboxEvent,
    ProviderBinding,
    ProviderOperation,
    ProviderPoll,
    ProvisioningProfile,
    Subscription,
    SubscriptionEvaluation,
)
from flexvpn.models import TestGrantOperation as GrantOperation
from flexvpn.outbox import claim_events
from flexvpn.providers.base import ProviderError


@pytest.fixture
def ready(engine, phase2_owner, foundation):
    """Verified Group and three published TestOffers; nothing claimed yet."""
    panel = Panel()
    user, profile_id, offers = foundation
    with Session(engine) as s, s.begin():
        profile = s.get(ProvisioningProfile, profile_id)
        asyncio.run(
            p.refresh_groups(
                s, phase2_owner.principal, profile.provider_connection_id, panel.factory
            )
        )
        for offer in offers:
            test_offers.publish_terms(
                s,
                phase2_owner.principal,
                offer,
                test_offers.TermsInput(
                    display_name="Technical test",
                    profile_id=profile_id,
                    traffic_bytes=1000000,
                    duration_seconds=3600,
                ),
            )
    return panel, user, offers


def operation_of(engine, grant) -> ProviderOperation | None:
    with Session(engine) as s:
        link = s.get(GrantOperation, grant)
        return s.get(ProviderOperation, link.operation_id) if link else None


def status_of(engine, grant) -> str | None:
    op = operation_of(engine, grant)
    return op.status if op else None


def run_ops(engine, factory, until, *, mutations=True, timeout=15.0, extra=None):
    """Runs the real executor loop until `until()` holds; returns (exit status, seconds)."""

    async def main():
        stopping = asyncio.Event()
        started = time.perf_counter()
        task = asyncio.create_task(
            ops.run(engine, factory, mutations=mutations, stopping=stopping, sweep_seconds=0.2)
        )
        if extra:
            await extra()
        while not until():
            if task.done():
                return task.result(), time.perf_counter() - started
            if time.perf_counter() - started > timeout:
                stopping.set()
                await task
                raise TimeoutError("ops did not reach the expected state")
            await asyncio.sleep(0.01)
        elapsed = time.perf_counter() - started
        stopping.set()
        return await task, elapsed

    return asyncio.run(main())


def provision(engine, panel, user, offer):
    grant = claim(engine, user, offer)
    run_ops(engine, panel.factory, lambda: status_of(engine, grant) == "succeeded")
    op = operation_of(engine, grant)
    return grant, op.subscription_id


# ---------------------------------------------------------------- executor and usernames


def test_trial_is_delivered_without_scheduler_waits_and_with_a_new_username(engine, ready):
    panel, user, offers = ready
    seen = []
    handle = panel.handle

    def recording(request):
        if request.method == "POST" and request.url.path == "/api/user":
            body = request.read().decode()
            # The chosen name was committed (and the operation started) before this request.
            with Session(engine) as s:
                binding = s.scalar(select(ProviderBinding))
                op = s.get(ProviderOperation, binding.operation_id)
                seen.append((binding.username, op.status, binding.username in body))
        return handle(request)

    panel.handle = recording
    grant = claim(engine, user, offers[0])
    status, elapsed = run_ops(
        engine, panel.factory, lambda: status_of(engine, grant) == "succeeded"
    )
    assert status == 0 and elapsed < 5  # was two 60-second Celery beats
    with Session(engine) as s:
        binding = s.scalar(select(ProviderBinding))
        assert re.fullmatch(r"[a-z0-9]{8}", binding.username)
        assert binding.ownership_marker == f"flexvpn:{binding.operation_id}"
        poll = s.get(ProviderPoll, binding.subscription_id)
        assert poll is not None and poll.next_poll_at > datetime.now(UTC) + timedelta(seconds=30)
    assert seen == [(binding.username, "running", True)]
    assert list(panel.users) == [binding.username] and panel.posts == 1


def test_known_collision_regenerates_only_before_binding(engine, ready, monkeypatch):
    panel, user, offers = ready
    foreign = {**_foreign_user(), "username": "taken111"}
    panel.users["taken111"] = foreign
    names = iter(["taken111", "free2222"])
    monkeypatch.setattr(p, "new_username", lambda: next(names))
    grant = claim(engine, user, offers[0])
    run_ops(engine, panel.factory, lambda: status_of(engine, grant) == "succeeded")
    with Session(engine) as s:
        assert s.scalar(select(ProviderBinding.username)) == "free2222"
    assert panel.users["taken111"] == foreign and panel.posts == 1


def test_local_name_reservations_are_skipped(engine, ready, monkeypatch):
    panel, user, offers = ready
    first, _ = provision(engine, panel, user, offers[0])
    with Session(engine) as s:
        used = s.scalar(select(ProviderBinding.username))
    names = iter([used, "second22"])
    monkeypatch.setattr(p, "new_username", lambda: next(names))
    second, _ = provision(engine, panel, user, offers[1])
    with Session(engine) as s:
        assert set(s.scalars(select(ProviderBinding.username))) == {used, "second22"}


def test_exhausted_or_unreachable_allocation_stays_pending_and_sends_nothing(
    engine, ready, monkeypatch
):
    panel, user, offers = ready
    panel.users["sameone1"] = {**_foreign_user(), "username": "sameone1"}
    monkeypatch.setattr(p, "new_username", lambda: "sameone1")
    grant = claim(engine, user, offers[0])
    with Session(engine) as s, s.begin():
        op_id = p.prepare_test_grant(s, grant)
    with pytest.raises(ProviderError, match="conflict"):
        asyncio.run(p.execute_operation(engine, op_id, panel.factory))
    panel.offline = True
    with pytest.raises(ProviderError):
        asyncio.run(p.execute_operation(engine, op_id, panel.factory))
    with Session(engine) as s:
        assert s.get(ProviderOperation, op_id).status == "pending"
        assert s.scalar(select(func.count()).select_from(ProviderBinding)) == 0
    assert panel.posts == 0
    monkeypatch.undo()
    panel.offline = False
    asyncio.run(p.execute_operation(engine, op_id, panel.factory))
    assert status_of(engine, grant) == "succeeded" and panel.posts == 1


def test_lost_create_reply_reuses_the_stored_name_through_the_executor(engine, ready, monkeypatch):
    panel, user, offers = ready
    panel.lost = True
    monkeypatch.setattr(p, "_retry_delay", lambda claim, error: timedelta(milliseconds=50))
    grant = claim(engine, user, offers[0])
    run_ops(engine, panel.factory, lambda: status_of(engine, grant) == "succeeded")
    with Session(engine) as s:
        assert [s.scalar(select(ProviderBinding.username))] == list(panel.users)
    assert panel.posts == 1  # the retry found the account by name: no second create


def test_legacy_binding_is_kept_for_recovery(engine, ready):
    panel, user, offers = ready
    grant = claim(engine, user, offers[0])
    with Session(engine) as s, s.begin():
        op_id = p.prepare_test_grant(s, grant)
        legacy = "fx_" + "a" * 29
        p.bind_operation(s, s.get(ProviderOperation, op_id), username=legacy)
    asyncio.run(p.execute_operation(engine, op_id, panel.factory))
    assert list(panel.users) == [legacy] and status_of(engine, grant) == "succeeded"


def test_two_executors_one_active_then_failover(engine, ready):
    panel, user, offers = ready
    used: dict[str, int] = {"a": 0, "b": 0}

    def counting(name):
        def factory(endpoint, secret_ref):
            used[name] += 1
            return panel.factory(endpoint, secret_ref)

        return factory

    first, second = claim(engine, user, offers[0]), None

    async def main():
        nonlocal second
        stop_a, stop_b = asyncio.Event(), asyncio.Event()
        a = asyncio.create_task(
            ops.run(engine, counting("a"), mutations=True, stopping=stop_a, sweep_seconds=0.2)
        )
        await _until(lambda: status_of(engine, first) == "succeeded")
        b = asyncio.create_task(
            ops.run(engine, counting("b"), mutations=True, stopping=stop_b, sweep_seconds=0.2)
        )
        await asyncio.sleep(0.5)
        assert used["b"] == 0  # standby: the executor lock is held by `a`
        stop_a.set()
        assert await a == 0
        second = claim(engine, user, offers[1])
        await _until(lambda: status_of(engine, second) == "succeeded")
        stop_b.set()
        assert await b == 0

    asyncio.run(main())
    assert used["b"] > 0 and panel.posts == 2


def test_expired_lease_of_a_crashed_executor_is_recovered_once(engine, ready):
    panel, user, offers = ready
    grant = claim(engine, user, offers[0])
    with Session(engine) as s, s.begin():
        op_id = p.prepare_test_grant(s, grant)
    s_event = select(OutboxEvent).where(OutboxEvent.event_type == "provider.execute")
    # A crashed executor claimed the work and never acknowledged it.
    (stale,) = claim_events(
        engine, limit=5, lease=timedelta(minutes=5), event_types=("provider.execute",)
    )
    with Session(engine) as s, s.begin():
        s.execute(
            update(OutboxEvent)
            .where(OutboxEvent.id == stale.event_id)
            .values(claim_until=datetime.now(UTC) - timedelta(seconds=1))
        )
    run_ops(engine, panel.factory, lambda: status_of(engine, grant) == "succeeded")
    with Session(engine) as s:
        assert s.scalar(s_event).status == "completed"
        assert s.get(ProviderOperation, op_id).status == "succeeded"
    assert panel.posts == 1


def test_work_committed_before_start_is_found_without_a_notification(engine, ready):
    panel, user, offers = ready
    grant = claim(engine, user, offers[0])  # NOTIFY fired with no listener: lost wakeup
    run_ops(engine, panel.factory, lambda: status_of(engine, grant) == "succeeded")


def test_unexpected_fault_in_one_job_never_blocks_others(engine, ready, monkeypatch):
    """P5-X06: previously only ProviderError/ValueError were caught and a batch stopped."""
    panel, user, offers = ready
    bad, good = claim(engine, user, offers[0]), claim(engine, user, offers[1])
    with Session(engine) as s, s.begin():
        bad_op = p.prepare_test_grant(s, bad)
    original = p.execute_operation

    async def flaky(engine_, operation_id, factory):
        if operation_id == bad_op:
            raise RuntimeError("unexpected bug")
        return await original(engine_, operation_id, factory)

    monkeypatch.setattr(p, "execute_operation", flaky)
    run_ops(engine, panel.factory, lambda: status_of(engine, good) == "succeeded")
    with Session(engine) as s:
        event = s.scalar(
            select(OutboxEvent).where(
                OutboxEvent.event_type == "provider.execute", OutboxEvent.aggregate_id == bad_op
            )
        )
        assert event.status == "failed" and event.error_code == "provider_pending"
        assert event.available_at > datetime.now(UTC)
        assert s.get(ProviderOperation, bad_op).status == "pending"


def test_disabled_provider_writes_still_allow_status_polls(engine, ready):
    panel, user, offers = ready
    _, sid = provision(engine, panel, user, offers[0])
    _due(engine, sid)
    grant = claim(engine, user, offers[1])
    polled = lambda: _poll(engine, sid).last_observed_at is not None  # noqa: E731
    run_ops(engine, panel.factory, polled, mutations=False)
    assert status_of(engine, grant) is None  # not even prepared without the switch
    assert panel.posts == 1


def test_automatic_writes_need_a_ready_panel_and_the_stop_always_wins(
    engine, ready, monkeypatch
):
    from flexvpn import provider_compatibility
    from flexvpn.models import ProviderConnection

    panel, _, _ = ready
    for value, expected in (("0", False), ("1", True), ("", None), ("auto", None)):
        monkeypatch.setenv("FLEXVPN_PROVIDER_MUTATIONS_ENABLED", value)
        assert ops.mutations_enabled() is expected
    with Session(engine) as s:
        connection = s.scalar(select(ProviderConnection))
        connection_id, reference = connection.id, connection.secret_ref
    origin, key = "FX_TEST_PANEL_ORIGIN", "FX_TEST_API_KEY"
    monkeypatch.setitem(p.SECRET_SLOTS, reference, (origin, key))
    monkeypatch.setenv(origin, "https://panel.example.test")
    monkeypatch.setenv(key, "k" * 40)
    assert not ops.writes_ready(engine)  # no compatibility check yet
    asyncio.run(
        provider_compatibility.run_check(engine, connection_id, panel.factory, trigger="manual")
    )
    assert ops.writes_ready(engine)
    monkeypatch.delenv(key)
    assert not ops.writes_ready(engine)  # the key is gone
    monkeypatch.setenv(key, "k" * 40)
    # The emergency stop wins over readiness: nothing is written.
    executor = ops.Executor(engine, panel.factory, mutations=False)
    assert not asyncio.run(executor.mutations())
    assert asyncio.run(ops.Executor(engine, panel.factory, mutations=None).mutations())


def test_lost_control_connection_stops_new_work(engine, ready):
    panel, *_ = ready

    async def kill():
        await asyncio.sleep(0.5)
        with engine.connect() as connection:
            connection.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE query = 'LISTEN flexvpn_ops' AND pid <> pg_backend_pid()"
                )
            )

    status, _ = run_ops(engine, panel.factory, lambda: False, timeout=10, extra=kill)
    assert status == 1


def test_control_loss_during_claim_discovery_requeues_without_provisioning(
    engine, ready, monkeypatch
):
    """The LISTEN task can fail while a background thread is claiming provider work."""
    panel, user, offers = ready
    grant = claim(engine, user, offers[0])
    executor = ops.Executor(engine, panel.factory, mutations=True, poll_jobs=0)
    active = True
    original = executor._claims

    def lose_control(limit):
        nonlocal active
        result = original(limit)
        active = False
        return result

    monkeypatch.setattr(executor, "_claims", lose_control)
    assert asyncio.run(executor.dispatch(control_ok=lambda: active)) == 0
    assert panel.posts == 0 and status_of(engine, grant) is None
    with Session(engine) as s, s.begin():
        event = s.scalar(
            select(OutboxEvent).where(
                OutboxEvent.event_type == "test_grant.fulfillment_requested",
                OutboxEvent.aggregate_id == grant,
            )
        )
        assert event is not None
        assert event.status == "failed" and event.error_code == "provider_pending"
        event.available_at = datetime.now(UTC) - timedelta(seconds=1)
    run_ops(engine, panel.factory, lambda: status_of(engine, grant) == "succeeded")
    assert panel.posts == 1


def test_control_loss_between_scheduling_and_task_entry_does_not_start_a_write(
    engine, ready, monkeypatch
):
    panel, user, offers = ready
    grant = claim(engine, user, offers[0])
    executor = ops.Executor(engine, panel.factory, mutations=True, poll_jobs=0)
    active = True
    original_spawn = executor._spawn

    def lose_after_schedule(name, work):
        nonlocal active
        task = original_spawn(name, work)
        active = False
        return task

    monkeypatch.setattr(executor, "_spawn", lose_after_schedule)

    async def check():
        assert await executor.dispatch(control_ok=lambda: active) == 1
        await executor.drain()

    asyncio.run(check())
    assert panel.posts == 0 and status_of(engine, grant) is None
    with Session(engine) as s:
        event = s.scalar(
            select(OutboxEvent).where(
                OutboxEvent.event_type == "test_grant.fulfillment_requested",
                OutboxEvent.aggregate_id == grant,
            )
        )
        assert event is not None and event.status == "failed"


def test_executor_stands_by_on_an_older_schema(engine, ready):
    panel, *_ = ready
    with engine.begin() as connection:
        connection.execute(text("ALTER FUNCTION flexvpn_outbox_wakeup() RENAME TO p5_hidden"))
    try:

        async def main():
            stopping = asyncio.Event()
            task = asyncio.create_task(ops._acquire(engine, stopping))
            await asyncio.sleep(0.5)
            with engine.connect() as connection:
                held = connection.scalar(
                    text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND objid = 3")
                )
            stopping.set()
            return held, await task

        held, control = asyncio.run(main())
        assert held == 0 and control is None
    finally:
        with engine.begin() as connection:
            connection.execute(text("ALTER FUNCTION p5_hidden() RENAME TO flexvpn_outbox_wakeup"))


def test_concurrent_trial_taps_create_one_grant_and_one_account(engine, ready, phase_domain):
    """P5-X05: the second tap used to report "unavailable" after the first succeeded."""
    panel, user, offers = ready
    actor = VerifiedCustomerPrincipal(user)
    with ThreadPoolExecutor(2) as pool:
        results = list(
            pool.map(lambda _: phase_domain.claim_test_offer(actor, offers[0]), range(2))
        )
    assert results[0].grant_id == results[1].grant_id
    assert sorted(r.repeated for r in results) == [False, True]
    again = phase_domain.claim_test_offer(actor, offers[0])
    assert again.repeated and again.grant_id == results[0].grant_id
    run_ops(engine, panel.factory, lambda: status_of(engine, again.grant_id) == "succeeded")
    assert panel.posts == 1


# ---------------------------------------------------------------- polling


def test_poll_cadence_follows_state_and_failures_back_off(engine, ready):
    panel, user, offers = ready
    _, sid = provision(engine, panel, user, offers[0])
    _due(engine, sid)
    asyncio.run(p.poll_subscription(engine, sid, panel.factory))
    assert _delay(engine, sid) == pytest.approx(60, abs=3)  # On Hold: prompt first connection
    _activate_remote(panel)
    _due(engine, sid)
    asyncio.run(p.poll_subscription(engine, sid, panel.factory))
    with Session(engine) as s:
        assert s.get(Subscription, sid).state == "active"
    assert 148 <= _delay(engine, sid) <= 212  # active: 2.5-3.5 minutes, spread per service
    panel.offline = True
    for expected in (60, 120, 240):
        _due(engine, sid)
        with pytest.raises(ProviderError):
            asyncio.run(p.poll_subscription(engine, sid, panel.factory))
        assert _delay(engine, sid) == pytest.approx(expected, abs=3)
    poll = _poll(engine, sid)
    assert poll.failure_count == 3 and poll.last_error_code == "network"
    assert p.failure_backoff(50) == timedelta(minutes=30)
    assert p.poll_interval("expired", sid, poll.next_poll_at, datetime.now(UTC)) == timedelta(
        minutes=30
    )


def test_poll_waits_politely_while_an_operation_owns_the_account(engine, ready):
    panel, user, offers = ready
    _, sid = provision(engine, panel, user, offers[0])
    _due(engine, sid)
    key = int.from_bytes(sid.bytes[:8], "big", signed=True)
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as mutex:
        mutex.execute(text("SELECT pg_advisory_lock(:key)"), {"key": key})
        asyncio.run(p.poll_subscription(engine, sid, panel.factory))
        mutex.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})
    assert 13 <= _delay(engine, sid) <= 16  # deferred, never a hot loop


def test_manual_refresh_returns_busy_when_another_executor_holds_the_mutex(engine, ready):
    panel, user, offers = ready
    _, sid = provision(engine, panel, user, offers[0])
    actor = VerifiedCustomerPrincipal(user)
    with Session(engine) as s, s.begin():
        request = service_refresh.request_refresh(s, actor, sid)
    assert request.state == "pending"
    key = int.from_bytes(sid.bytes[:8], "big", signed=True)
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as mutex:
        mutex.execute(text("SELECT pg_advisory_lock(:key)"), {"key": key})
        try:
            assert asyncio.run(p.poll_subscription(engine, sid, panel.factory)) is False
        finally:
            mutex.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})
    with Session(engine) as s:
        result = service_refresh.refresh_status(s, actor, sid)
    assert (result.state, result.error_code) == ("busy", "operation_in_progress")
    assert 13 <= _delay(engine, sid) <= 16
    assert panel.posts == 1  # an account refresh never causes a second account create


def test_due_polls_are_fair_and_manual_requests_go_first(engine, ready):
    panel, user, offers = ready
    subs = [provision(engine, panel, user, offer)[1] for offer in offers]
    now = datetime.now(UTC)
    with Session(engine) as s, s.begin():
        for age, sid in enumerate(subs):
            s.get(ProviderPoll, sid).next_poll_at = now - timedelta(minutes=10 - age)
        s.flush()
        service_refresh.request_refresh(s, VerifiedCustomerPrincipal(user), subs[2])
    executor = ops.Executor(engine, panel.factory, mutations=True, poll_jobs=2)
    assert executor._due_polls(3) == [subs[2], subs[0], subs[1]]


# ---------------------------------------------------------------- manual refresh


def test_manual_refresh_reads_the_panel_and_never_relabels_cached_data(engine, ready):
    panel, user, offers = ready
    _, sid = provision(engine, panel, user, offers[0])
    actor = VerifiedCustomerPrincipal(user)
    _due(engine, sid)
    asyncio.run(p.poll_subscription(engine, sid, panel.factory))  # an older observation
    with Session(engine) as s, s.begin():
        status = service_refresh.request_refresh(s, actor, sid)
    assert status.state == "pending" and status.observed_at < status.requested_at
    with Session(engine) as s, s.begin():
        again = service_refresh.request_refresh(s, actor, sid)
    assert again.requested_at == status.requested_at  # coalesced within the cooldown
    _activate_remote(panel)

    def done():
        with Session(engine) as s:
            return service_refresh.refresh_status(s, actor, sid).state == "succeeded"

    run_ops(engine, panel.factory, done, mutations=False)
    with Session(engine) as s:
        result = service_refresh.refresh_status(s, actor, sid)
        assert result.observed_at >= result.requested_at and result.provider_state == "active"
        assert s.get(Subscription, sid).state == "active"  # first connection via manual refresh


def test_manual_refresh_reports_failure_busy_and_throttling(engine, ready, monkeypatch):
    panel, user, offers = ready
    subs = [provision(engine, panel, user, offer)[1] for offer in offers]
    actor = VerifiedCustomerPrincipal(user)
    panel.offline = True
    with Session(engine) as s, s.begin():
        service_refresh.request_refresh(s, actor, subs[0])
    with pytest.raises(ProviderError):
        asyncio.run(p.poll_subscription(engine, subs[0], panel.factory))
    with Session(engine) as s:
        failed = service_refresh.refresh_status(s, actor, subs[0])
    assert (failed.state, failed.error_code) == ("failed", "network")
    panel.offline = False
    with Session(engine) as s, s.begin():
        s.add(
            ProviderOperation(
                subscription_id=subs[1],
                business_key=UUID(int=1),
                operation_type="rotate_link",
                status="pending",
            )
        )
        service_refresh.request_refresh(s, actor, subs[1])
    asyncio.run(p.poll_subscription(engine, subs[1], panel.factory))
    with Session(engine) as s:
        assert service_refresh.refresh_status(s, actor, subs[1]).state == "busy"
    monkeypatch.setattr(service_refresh, "USER_LIMIT", 2)
    with Session(engine) as s, s.begin(), pytest.raises(service_refresh.RefreshThrottled):
        service_refresh.request_refresh(s, actor, subs[2])


def test_manual_refresh_is_owner_only(engine, ready):
    from flexvpn.identity import link_telegram_identity

    panel, user, offers = ready
    _, sid = provision(engine, panel, user, offers[0])
    with Session(engine) as s, s.begin():
        stranger = link_telegram_identity(s, telegram_id=100000077).user_id
    with Session(engine) as s, s.begin(), pytest.raises(LookupError):
        service_refresh.request_refresh(s, VerifiedCustomerPrincipal(stranger), sid)
    assert _poll(engine, sid).refresh_requested_at is None


# ---------------------------------------------------------------- alerts (P5-X08)


def test_alert_sweep_skips_services_with_nothing_to_evaluate(engine, ready):
    panel, user, offers = ready
    _, sid = provision(engine, panel, user, offers[0])  # a trial: never evaluated
    assert subscription_alerts.maintenance(engine) == 0
    with Session(engine) as s:
        assert s.get(SubscriptionEvaluation, sid) is None


# ---------------------------------------------------------------- helpers


def _foreign_user():
    return {
        "id": 77,
        "group_ids": [9],
        "note": "someone else",
        "status": "on_hold",
        "created_at": datetime.now(UTC).isoformat(),
        "used_traffic": 0,
        "lifetime_used_traffic": 0,
        "online_at": None,
        "subscription_url": "https://sub.example.test/x",
        "data_limit": 1000000,
        "data_limit_reset_strategy": "no_reset",
        "expire": None,
        "on_hold_timeout": None,
        "on_hold_expire_duration": 3600,
    }


def _activate_remote(panel):
    now = datetime.now(UTC)
    for user in panel.users.values():
        user.update(
            status="active",
            used_traffic=1,
            lifetime_used_traffic=1,
            online_at=now.isoformat(),
            expire=(now + timedelta(seconds=3600)).isoformat(),
            on_hold_expire_duration=None,
        )


def _poll(engine, sid) -> ProviderPoll:
    with Session(engine) as s:
        return s.get(ProviderPoll, sid)


def _due(engine, sid):
    with Session(engine) as s, s.begin():
        s.get(ProviderPoll, sid).next_poll_at = datetime.now(UTC) - timedelta(seconds=1)


def _delay(engine, sid) -> float:
    return (_poll(engine, sid).next_poll_at - datetime.now(UTC)).total_seconds()


async def _until(condition, timeout=10.0):
    deadline = time.perf_counter() + timeout
    while not condition():
        if time.perf_counter() > deadline:
            raise TimeoutError
        await asyncio.sleep(0.01)


@pytest.fixture
def phase_domain(engine, bootstrap_config):
    from flexvpn.telegram_bot.domain import BotDomain

    return BotDomain(engine, bootstrap_config)


def test_stale_usage_is_shown_with_its_real_time_never_as_fresh():
    from uuid import uuid4

    from flexvpn.telegram_bot.domain import ServiceView
    from flexvpn.telegram_bot.routers.services import service_view

    observed = datetime(2026, 10, 15, 8, 0, tzinfo=UTC)
    base = (uuid4(), "سرویس", "paid", "active", "پلن", None, 10**10, None, False, None, None)
    fresh_missing = service_view(ServiceView(*base)).html()
    assert "اطلاعات تازه در دسترس نیست" in fresh_missing
    stale = service_view(
        ServiceView(*base, last_remaining_bytes=4 * 2**30, last_observed_at=observed)
    ).html()
    assert "4 گیگ" in stale and "آخرین بروزرسانی" in stale and "11:30" in stale
