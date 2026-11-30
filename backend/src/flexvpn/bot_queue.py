"""The durable update queue between the bot's receiver and its workers (Issue #102).

Redis Streams, one stream per shard; a chat always maps to the same shard, so one worker sees
all of a chat's updates in Telegram's order. Keys (`flexvpn:bot:<bot id>:…`):

- `wm` — the newest update id already queued (expires after 24 h without updates: Telegram
  keeps an unconfirmed update at most 24 h and may restart its ids after a long pause). One key
  replaces per-update "seen" keys, so deduplication needs constant space;
- `s:<shard>` — the shard's stream, consumer group `workers`. An entry is deleted as soon as
  its worker acknowledges it, so a stream only holds updates not yet handled: its length is
  the backlog, never history. Nothing trims unhandled or pending entries: past `QUEUE_LIMIT`
  queued updates the receiver stops fetching, and Telegram keeps the rest (at most 24 h);
- `shards` — the shard count the streams were written for; a different worker count first
  moves every entry (pending ones included) to the new layout, chat by chat in order;
- `lease:<shard>` — the worker process consuming the shard (refreshed while it lives);
- `lease:receiver` — the one supervisor (or single-process drain) that may poll, change the
  layout and start workers for this bot;
- `dlq` — updates that failed `MAX_DELIVERIES` times, capped at `DLQ_MAX` entries and a week;
- `last:<chat>` — the newest update id of a chat (the interactive 429 retry's "newer update").

`enqueue` checks the watermark, appends the entry, advances the watermark and records the
chat's newest update in one Lua script, so a crash can never leave an update recorded as seen
but missing from its stream. The receiver then waits for Redis to write it to its append-only
file on disk (`WAITAOF`) before it confirms the offset to Telegram; without AOF the queue is
refused and the bot runs single-process.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

GROUP = "workers"
WATERMARK_TTL = 86_400
DLQ_MAX = 1_000
DLQ_AGE_MS = 7 * 86_400 * 1000
MAX_DELIVERIES = 3
LEASE_MS = 30_000
RECEIVER = "receiver"
QUEUE_LIMIT = 10_000  # queued updates (about 1 KiB each) before the receiver stops fetching

_ENQUEUE = """
local wm = tonumber(redis.call('GET', KEYS[1]) or '-1')
local id = tonumber(ARGV[1])
if id <= wm then return 0 end
redis.call('XADD', KEYS[2], '*', 'u', ARGV[1], 'c', ARGV[2], 'd', ARGV[3])
redis.call('SET', KEYS[1], ARGV[1], 'EX', tonumber(ARGV[4]))
local last = tonumber(redis.call('GET', KEYS[3]) or '-1')
if id > last then redis.call('SET', KEYS[3], ARGV[1], 'EX', tonumber(ARGV[4])) end
return 1
"""
# Acknowledge and delete in one step: a handled update never stays in the stream.
_DONE = """
redis.call('XACK', KEYS[1], ARGV[1], ARGV[2])
return redis.call('XDEL', KEYS[1], ARGV[2])
"""
# Move one entry to another stream: appended there and deleted here together.
_MOVE = """
local entry = redis.call('XRANGE', KEYS[1], ARGV[1], ARGV[1])
if #entry == 0 then return 0 end
redis.call('XADD', KEYS[2], '*', unpack(entry[1][2]))
redis.call('XACK', KEYS[1], ARGV[2], ARGV[1])
redis.call('XDEL', KEYS[1], ARGV[1])
return 1
"""
_LEASE = """
local holder = redis.call('GET', KEYS[1])
if holder == false or holder == ARGV[1] then
  redis.call('SET', KEYS[1], ARGV[1], 'PX', tonumber(ARGV[2]))
  return 1
end
return 0
"""
_RELEASE = """
if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) end
return 0
"""


class QueueUnavailable(RuntimeError):
    """Redis cannot hold the queue durably (no AOF, or WAITAOF unsupported)."""


def chat_key(update: dict[str, Any]) -> int:
    """The chat an update belongs to (its user for chat-less updates, else its id)."""
    for field in ("message", "edited_message", "channel_post", "edited_channel_post"):
        if isinstance(item := update.get(field), dict):
            return int(item["chat"]["id"])
    if isinstance(query := update.get("callback_query"), dict):
        message = query.get("message")
        if isinstance(message, dict) and isinstance(message.get("chat"), dict):
            return int(message["chat"]["id"])
        return int(query["from"]["id"])
    for field in ("my_chat_member", "chat_member", "chat_join_request"):
        if isinstance(item := update.get(field), dict):
            return int(item["chat"]["id"])
    for item in update.values():
        if isinstance(item, dict) and isinstance(item.get("from"), dict):
            return int(item["from"]["id"])
    return int(update["update_id"])


def shard_of(chat: int, shards: int) -> int:
    return chat % shards


@dataclass(frozen=True)
class Entry:
    stream: str
    entry_id: str
    update_id: int
    chat: int
    data: str
    deliveries: int = 1


class Queue:
    def __init__(self, redis: Any, bot_id: int) -> None:
        self.redis = redis
        self.prefix = f"flexvpn:bot:{bot_id}"
        self._enqueue = redis.register_script(_ENQUEUE)
        self._done = redis.register_script(_DONE)
        self._move = redis.register_script(_MOVE)
        self._lease = redis.register_script(_LEASE)
        self._release = redis.register_script(_RELEASE)

    def key(self, *parts: object) -> str:
        return ":".join((self.prefix, *map(str, parts)))

    def stream(self, shard: int) -> str:
        return self.key("s", shard)

    def chat_last(self, chat: int) -> str:
        # The same key `rate_limits.SharedLimits.latest_update` reads.
        return self.key("last", chat)

    # receiver

    async def durable(self) -> None:
        """Raise QueueUnavailable unless Redis persists writes to its AOF on disk."""
        try:
            local, _ = await self.redis.execute_command("WAITAOF", 1, 0, 5000)
        except Exception as error:  # noqa: BLE001 - AOF off, old Redis or no connection
            raise QueueUnavailable(str(error)) from None
        if int(local) < 1:
            raise QueueUnavailable("Redis did not confirm an AOF fsync in time")

    async def enqueue(self, updates: Iterable[dict[str, Any]], shards: int) -> int:
        """Queue updates in order, skipping ones already queued; returns how many were new."""
        added = 0
        for update in updates:
            chat = chat_key(update)
            result = await self._enqueue(
                keys=[self.key("wm"), self.stream(shard_of(chat, shards)), self.chat_last(chat)],
                args=[
                    int(update["update_id"]),
                    chat,
                    json.dumps(update, ensure_ascii=False, separators=(",", ":")),
                    WATERMARK_TTL,
                ],
            )
            added += int(result)
        return added

    # supervisor

    async def prepare(self, shards: int) -> int:
        """Create the shards' groups; after a worker-count change move every entry of the old
        layout (pending ones too) to its new shard, in stream order. Returns entries moved."""
        stored = await self.redis.get(self.key("shards"))
        old = int(stored) if stored is not None else 0
        moved = 0
        if old and old != shards:
            for shard in range(old):
                moved += await self._rehome(self.stream(shard), shards)
            for shard in range(shards, old):
                await self.redis.delete(self.stream(shard))
        # Streams of a layout bigger than any recorded one (e.g. a crash mid-change).
        async for name in self.redis.scan_iter(match=self.key("s", "*")):
            text = _text(name)
            index = text.rsplit(":", 1)[-1]
            if index.isdigit() and int(index) >= shards:
                moved += await self._rehome(text, shards)
                await self.redis.delete(text)
        for shard in range(shards):
            try:
                await self.redis.xgroup_create(self.stream(shard), GROUP, id="0", mkstream=True)
            except Exception as error:  # noqa: BLE001 - BUSYGROUP: it already exists
                if "BUSYGROUP" not in str(error):
                    raise
        await self.redis.set(self.key("shards"), shards)
        return moved

    async def _rehome(self, stream: str, shards: int) -> int:
        moved, start = 0, "-"
        while True:
            batch = await self.redis.xrange(stream, min=start, count=200)
            if not batch:
                return moved
            for entry_id, fields in batch:
                target = self.stream(shard_of(int(fields[b"c"]), shards))
                if target != stream:
                    moved += int(await self._move(keys=[stream, target], args=[entry_id, GROUP]))
            start = "(" + _text(batch[-1][0])

    async def depth(self, shards: int) -> int:
        async with self.redis.pipeline(transaction=False) as pipe:
            for shard in range(shards):
                pipe.xlen(self.stream(shard))
            return sum(int(length) for length in await pipe.execute())

    async def backlog(self, shards: int) -> dict[str, Any]:
        """Queue depth, pending (delivered, not acknowledged) and the oldest entry's age."""
        depth = pending = 0
        oldest: int | None = None
        for shard in range(shards):
            stream = self.stream(shard)
            depth += int(await self.redis.xlen(stream))
            try:
                summary = await self.redis.xpending(stream, GROUP)
                pending += int(summary["pending"])
            except Exception:  # noqa: BLE001 - group not created yet
                pass
            first = await self.redis.xrange(stream, count=1)
            if first:
                stamp = int(_text(first[0][0]).split("-", 1)[0])
                oldest = stamp if oldest is None else min(oldest, stamp)
        dead = int(await self.redis.xlen(self.key("dlq")))
        return {"queued": depth, "pending": pending, "oldest_ms": oldest, "dead_letters": dead}

    # worker

    async def take_lease(self, name: int | str, token: str) -> bool:
        """Take or refresh the lease `name` (a shard, or RECEIVER) for `token`."""
        return bool(await self._lease(keys=[self.key("lease", name)], args=[token, LEASE_MS]))

    async def release_lease(self, name: int | str, token: str) -> None:
        await self._release(keys=[self.key("lease", name)], args=[token])

    async def adopt(self, shard: int, consumer: str) -> None:
        """With the lease held, take over entries another consumer name left pending (JUSTID:
        ownership moves without counting as a delivery for MAX_DELIVERIES)."""
        stream, start = self.stream(shard), "-"
        while items := await self.redis.xpending_range(
            stream, GROUP, min=start, max="+", count=200
        ):
            others = [item["message_id"] for item in items if _text(item["consumer"]) != consumer]
            if others:
                await self.redis.xclaim(stream, GROUP, consumer, 0, others, justid=True)
            start = "(" + _text(items[-1]["message_id"])

    async def read(self, shard: int, consumer: str, *, pending: bool, block_ms: int) -> list[Entry]:
        """Own pending entries first (after a restart), then new ones."""
        stream = self.stream(shard)
        answer = await self.redis.xreadgroup(
            GROUP,
            consumer,
            {stream: "0" if pending else ">"},
            count=100,
            block=None if pending else block_ms,
        )
        entries: list[Entry] = []
        for _, items in answer or []:
            for entry_id, fields in items:
                if not fields:
                    continue  # deleted meanwhile
                entries.append(
                    Entry(
                        stream,
                        _text(entry_id),
                        int(fields[b"u"]),
                        int(fields[b"c"]),
                        fields[b"d"].decode(),
                    )
                )
        if pending and entries:
            counts = {
                _text(item["message_id"]): int(item["times_delivered"])
                for item in await self.redis.xpending_range(
                    stream, GROUP, min="-", max="+", count=len(entries) + 100
                )
            }
            entries = [
                Entry(e.stream, e.entry_id, e.update_id, e.chat, e.data, counts.get(e.entry_id, 1))
                for e in entries
            ]
        return entries

    async def done(self, entry: Entry) -> None:
        await self._done(keys=[entry.stream], args=[GROUP, entry.entry_id])

    async def dead_letter(self, entry: Entry, reason: str) -> None:
        """Park an update that keeps failing (capped, a week at most) and acknowledge it."""
        await self.redis.xadd(
            self.key("dlq"),
            {"u": entry.update_id, "c": entry.chat, "r": reason[:200], "d": entry.data},
            maxlen=DLQ_MAX,
            approximate=False,
        )
        try:
            await self.redis.xtrim(self.key("dlq"), minid=_minid(await self.redis.time()))
        except Exception:  # noqa: BLE001 - MINID trimming is best effort
            pass
        await self.done(entry)

    # single-process fallback

    async def leftovers(self) -> list[Entry]:
        """Every queued entry of any layout, in stream order per shard (single-process mode
        handles them before polling, so switching back to one process loses nothing)."""
        entries: list[Entry] = []
        async for name in self.redis.scan_iter(match=self.key("s", "*")):
            stream, start = _text(name), "-"
            while batch := await self.redis.xrange(stream, min=start, count=500):
                for entry_id, fields in batch:
                    entries.append(
                        Entry(
                            stream,
                            _text(entry_id),
                            int(fields[b"u"]),
                            int(fields[b"c"]),
                            fields[b"d"].decode(),
                        )
                    )
                start = "(" + _text(batch[-1][0])
        entries.sort(key=lambda e: e.update_id)
        return entries

    async def forget_layout(self) -> None:
        await self.redis.delete(self.key("shards"))


def _text(value: bytes | str) -> str:
    return value.decode() if isinstance(value, bytes) else value


def _minid(now: tuple[int, int]) -> str:
    seconds, micros = now
    return f"{seconds * 1000 + micros // 1000 - DLQ_AGE_MS}-0"
