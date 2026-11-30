"""Issue #102: the multi-process bot's worker plan and its durable update queue."""

import asyncio
import json
import os
from typing import Any

import pytest
from redis.asyncio import Redis

from flexvpn import bot_plan
from flexvpn.bot_queue import (
    GROUP,
    MAX_DELIVERIES,
    RECEIVER,
    Queue,
    QueueUnavailable,
    chat_key,
    shard_of,
)

REDIS_URL = os.environ.get("TEST_REDIS_URL", "redis://127.0.0.1:6379/15")
BOT = 4242
GiB = 2**30


# ---------------------------------------------------------------------------- the plan


@pytest.mark.parametrize(
    ("cpus", "workers"), [(1, 1), (2, 1), (4, 3), (6, 5), (8, 7), (16, 15), (2.5, 2)]
)
def test_auto_follows_the_cpus_when_memory_and_connections_allow(cpus: float, workers: int):
    result = bot_plan.plan("auto", cpus=cpus, memory=64 * GiB, max_connections=500)
    assert result.workers == workers and not result.single
    total = result.supervisor_connections + result.workers * result.worker_connections
    assert total <= bot_plan.connection_budget(500)
    assert 1 <= result.worker_threads <= result.worker_connections


def test_auto_is_bounded_by_memory_and_by_the_project_connection_budget():
    small = bot_plan.plan("auto", cpus=6, memory=1024 * 2**20, max_connections=500)
    assert small.workers == 2 and "memory" in small.reason  # (1024 - 280) // 300
    # PostgreSQL's default 100 connections leave the bot 100 - 3 reserved - 77 other pools = 20:
    # every pool of the project together stays within max_connections.
    default = bot_plan.plan("auto", cpus=16, memory=64 * GiB, max_connections=100)
    assert bot_plan.connection_budget(100) == 20
    assert default.workers == (20 - bot_plan.SUPERVISOR_CONNECTIONS) // 3
    assert "connections" in default.reason
    used = default.supervisor_connections + default.workers * default.worker_connections
    assert used + bot_plan.OTHER_SERVICES_CONNECTIONS + bot_plan.SUPERUSER_RESERVED <= 100
    # More workers never multiply connections: the same budget is divided.
    two = bot_plan.plan("2", cpus=16, memory=64 * GiB, max_connections=100)
    assert two.supervisor_connections + 2 * two.worker_connections <= 20
    # A big server is bounded by its resources only, never by a fixed worker cap.
    big = bot_plan.plan("auto", cpus=64, memory=256 * GiB, max_connections=2000)
    assert big.workers == 63


def test_memory_is_what_the_host_has_available_minus_headroom(monkeypatch):
    info = "MemTotal:       8000000 kB\nMemAvailable:   5000000 kB\n"
    monkeypatch.setattr(bot_plan, "_read", lambda path: info if path == "/proc/meminfo" else None)
    assert bot_plan.memory_budget() == (5_000_000 - 2_000_000) * 1024


def test_manual_and_single_settings():
    assert bot_plan.plan("single", cpus=8, memory=GiB, max_connections=100).single
    assert bot_plan.plan("0", cpus=8, memory=GiB, max_connections=100).single
    assert bot_plan.plan("3", cpus=2, memory=GiB, max_connections=100).workers == 3
    capped = bot_plan.plan("50", cpus=2, memory=GiB, max_connections=100)
    assert capped.workers == 5 and "budget allows 5" in capped.reason
    for bad in ("many", "-1"):
        with pytest.raises(ValueError):
            bot_plan.plan(bad, cpus=2, memory=GiB, max_connections=100)


# --------------------------------------------------------------------------- the queue


def run(coroutine: Any) -> Any:
    return asyncio.run(coroutine)


async def _queue() -> tuple[Redis, Queue]:
    client = Redis.from_url(REDIS_URL, socket_connect_timeout=1)
    try:
        await client.ping()
    except Exception:  # noqa: BLE001
        await client.aclose()
        if os.environ.get("CI"):
            raise
        pytest.skip("Redis unavailable for queue tests")
    async for key in client.scan_iter(f"flexvpn:bot:{BOT}:*"):
        await client.delete(key)
    return client, Queue(client, BOT)


def message(update_id: int, chat: int, text: str = "hi") -> dict[str, Any]:
    return {
        "update_id": update_id,
        "message": {
            "message_id": update_id,
            "date": 0,
            "chat": {"id": chat, "type": "private"},
            "from": {"id": chat, "is_bot": False, "first_name": "c"},
            "text": text,
        },
    }


def callback(update_id: int, chat: int) -> dict[str, Any]:
    return {
        "update_id": update_id,
        "callback_query": {
            "id": f"q{update_id}",
            "from": {"id": chat, "is_bot": False, "first_name": "c"},
            "chat_instance": "i",
            "data": "home",
            "message": {"message_id": 1, "date": 0, "chat": {"id": chat, "type": "private"}},
        },
    }


def test_chat_key_and_shards() -> None:
    assert chat_key(message(1, 77)) == 77
    assert chat_key(callback(2, 78)) == 78
    assert chat_key({"update_id": 3, "inline_query": {"from": {"id": 79}}}) == 79
    assert chat_key({"update_id": 4}) == 4
    assert {shard_of(-100123, 3), shard_of(5, 3)} <= {0, 1, 2}


def test_enqueue_is_deduplicated_and_records_the_newest_update_per_chat() -> None:
    async def scenario() -> tuple[int, int, list[int], bytes | None]:
        client, queue = await _queue()
        try:
            await queue.prepare(2)
            first = await queue.enqueue([message(10, 7), message(11, 8), callback(12, 7)], 2)
            # Telegram resends an unconfirmed batch: nothing is queued twice.
            again = await queue.enqueue([message(10, 7), message(11, 8), callback(12, 7)], 2)
            # Durable only with AOF (compose.yaml); without it the queue is refused (CI's Redis).
            if (await client.config_get("appendonly")).get("appendonly") == "yes":
                await queue.durable()
            else:
                with pytest.raises(QueueUnavailable):
                    await queue.durable()
            ids = []
            for shard in range(2):
                for _, fields in await client.xrange(queue.stream(shard)):
                    ids.append(int(fields[b"u"]))
            return first, again, sorted(ids), await client.get(queue.chat_last(7))
        finally:
            await client.aclose()

    first, again, ids, last = run(scenario())
    assert (first, again, ids, last) == (3, 0, [10, 11, 12], b"12")


def test_a_worker_acknowledges_after_handling_and_a_crash_redelivers() -> None:
    async def scenario() -> dict[str, Any]:
        client, queue = await _queue()
        try:
            await queue.prepare(1)
            await queue.enqueue([message(20, 7), message(21, 7)], 1)
            taken = await queue.read(0, "shard-0", pending=False, block_ms=100)
            await queue.done(taken[0])  # the second one was being handled at the "crash"
            after_crash = await queue.read(0, "shard-0", pending=True, block_ms=100)
            backlog = await queue.backlog(1)
            await queue.done(after_crash[0])
            return {
                "taken": [e.update_id for e in taken],
                "redelivered": [(e.update_id, e.deliveries) for e in after_crash],
                "backlog": backlog,
                "left": await client.xlen(queue.stream(0)),
                "pending": (await client.xpending(queue.stream(0), GROUP))["pending"],
            }
        finally:
            await client.aclose()

    result = run(scenario())
    assert result["taken"] == [20, 21]
    assert result["redelivered"] == [(21, 2)]
    assert result["backlog"]["queued"] == 1 and result["backlog"]["pending"] == 1
    assert result["left"] == 0 and result["pending"] == 0  # handled entries do not stay


def test_an_update_that_keeps_failing_goes_to_the_bounded_dead_letters() -> None:
    async def scenario() -> tuple[int, int, int]:
        client, queue = await _queue()
        try:
            await queue.prepare(1)
            await queue.enqueue([message(30, 7)], 1)
            await queue.read(0, "shard-0", pending=False, block_ms=100)
            for _ in range(MAX_DELIVERIES):
                entries = await queue.read(0, "shard-0", pending=True, block_ms=100)
            entry = entries[0]
            assert entry.deliveries == MAX_DELIVERIES + 1
            await queue.dead_letter(entry, "test")
            return (
                await client.xlen(queue.key("dlq")),
                await client.xlen(queue.stream(0)),
                (await client.xpending(queue.stream(0), GROUP))["pending"],
            )
        finally:
            await client.aclose()

    assert run(scenario()) == (1, 0, 0)


def test_changing_the_worker_count_moves_every_update_in_order() -> None:
    async def scenario() -> tuple[int, dict[int, list[int]], int]:
        client, queue = await _queue()
        try:
            await queue.prepare(2)
            updates = [message(100 + i, chat) for i, chat in enumerate([1, 2, 3, 1, 4, 2, 5, 1])]
            await queue.enqueue(updates, 2)
            await queue.read(0, "shard-0", pending=False, block_ms=100)  # some were pending
            moved = await queue.prepare(3)
            per_chat: dict[int, list[int]] = {}
            for shard in range(3):
                for _, fields in await client.xrange(queue.stream(shard)):
                    chat = int(fields[b"c"])
                    assert shard_of(chat, 3) == shard
                    per_chat.setdefault(chat, []).append(int(fields[b"u"]))
            return moved, per_chat, len([k async for k in client.scan_iter(queue.key("s", "*"))])
        finally:
            await client.aclose()

    moved, per_chat, streams = run(scenario())
    assert moved > 0 and streams == 3
    assert per_chat == {1: [100, 103, 107], 2: [101, 105], 3: [102], 4: [104], 5: [106]}


def test_leases_keep_a_shard_with_one_live_worker() -> None:
    async def scenario() -> list[bool]:
        client, queue = await _queue()
        try:
            first = await queue.take_lease(0, "a")
            second = await queue.take_lease(0, "b")
            refresh = await queue.take_lease(0, "a")
            await queue.release_lease(0, "b")  # not b's to release
            still = await queue.take_lease(0, "b")
            await queue.release_lease(0, "a")
            after = await queue.take_lease(0, "b")
            # the receiver lease: one supervisor (or single-process drain) per bot
            receiver = await queue.take_lease(RECEIVER, "s1")
            other = await queue.take_lease(RECEIVER, "s2")
            return [first, second, refresh, still, after, receiver, other]
        finally:
            await client.aclose()

    assert run(scenario()) == [True, False, True, False, True, True, False]


def test_a_full_queue_stops_fetching_without_dropping_updates(monkeypatch) -> None:
    from flexvpn import bot_cluster

    monkeypatch.setattr(bot_cluster, "QUEUE_LIMIT", 3)

    async def scenario() -> list[object]:
        client, queue = await _queue()
        try:
            await queue.prepare(2)
            plan = bot_plan.plan("2", cpus=4, memory=GiB, max_connections=500)
            supervisor = bot_cluster.Supervisor(
                config=None,
                settings=None,
                plan=plan,
                runtime=None,
                queue=queue,  # type: ignore[arg-type]
            )
            await queue.enqueue([message(1, 10), message(2, 12)], 2)
            below = await supervisor._full()
            await queue.enqueue([message(3, 10), message(4, 12)], 2)
            full = await supervisor._full()
            entries = await queue.read(0, "shard-0", pending=False, block_ms=10)
            for entry in entries[:2]:
                await queue.done(entry)
            return [below, full, await supervisor._full(), await queue.depth(2)]
        finally:
            await client.aclose()

    # nothing is trimmed: queued updates stay until handled; fetching resumes below the limit
    assert run(scenario()) == [False, True, False, 2]


def test_leftovers_of_any_layout_come_back_in_update_order() -> None:
    async def scenario() -> list[tuple[int, int]]:
        client, queue = await _queue()
        try:
            await queue.prepare(3)
            await queue.enqueue([message(200 + i, c) for i, c in enumerate([3, 1, 2, 3])], 3)
            return [(e.update_id, e.chat) for e in await queue.leftovers()]
        finally:
            await client.aclose()

    assert run(scenario()) == [(200, 3), (201, 1), (202, 2), (203, 3)]


def test_entries_are_compact_json_of_the_update() -> None:
    async def scenario() -> dict[str, Any]:
        client, queue = await _queue()
        try:
            await queue.prepare(1)
            await queue.enqueue([message(300, 9, "سلام")], 1)
            [(_, fields)] = await client.xrange(queue.stream(0))
            return json.loads(fields[b"d"])
        finally:
            await client.aclose()

    assert run(scenario())["message"]["text"] == "سلام"


def test_a_worker_adopts_entries_another_consumer_left_without_counting_a_delivery() -> None:
    async def scenario() -> list[tuple[int, int]]:
        client, queue = await _queue()
        try:
            await queue.prepare(1)
            await queue.enqueue([message(400 + i, 7) for i in range(250)], 1)
            await queue.read(0, "old-name", pending=False, block_ms=100)
            await queue.read(0, "old-name", pending=False, block_ms=100)
            await queue.read(0, "old-name", pending=False, block_ms=100)
            await queue.adopt(0, "shard-0")
            taken: list[tuple[int, int]] = []
            while entries := await queue.read(0, "shard-0", pending=True, block_ms=100):
                for entry in entries:
                    taken.append((entry.update_id, entry.deliveries))
                    await queue.done(entry)
            return taken
        finally:
            await client.aclose()

    taken = run(scenario())
    assert [u for u, _ in taken] == list(range(400, 650))
    assert {d for _, d in taken} == {2}  # first delivery to "old-name", then this one
