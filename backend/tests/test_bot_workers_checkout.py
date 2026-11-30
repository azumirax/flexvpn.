# ruff: noqa: F811
"""Issue #102: a purchase update redelivered by the multi-process queue has one effect."""

import asyncio
from datetime import UTC, datetime

from aiogram.types import Update
from bot_harness import BOT_USER, Harness, detached_routers, fsm_storage  # noqa: F401
from paid_fixtures import no_provider_io  # noqa: F401
from redis.asyncio import Redis
from sqlalchemy.orm import Session
from test_bot_workers import REDIS_URL
from test_orders_wallet import credit, data  # noqa: F401
from test_payments import setup  # noqa: F401
from test_stage4a_checkout import PAYER, PRICE, cash, checkout, counts, domain, to_plan

from flexvpn.bot_queue import Queue

BOT = 4343


def test_a_wallet_payment_redelivered_after_a_crash_debits_once(
    engine, setup, data, bootstrap_config, fsm_storage, no_provider_io
):
    with Session(engine) as s, s.begin():
        credit(s, data, cash=PRICE + 7)
    bot_domain = domain(engine, bootstrap_config, setup)

    async def scenario() -> list[int]:
        h = Harness(engine, bot_domain)
        await to_plan(h, data)
        pay = [d for _, d in checkout(h) if d.endswith(":c")][0]
        client = Redis.from_url(REDIS_URL)
        async for key in client.scan_iter(f"flexvpn:bot:{BOT}:*"):
            await client.delete(key)
        queue = Queue(client, BOT)
        try:
            await queue.prepare(2)
            update = {
                "update_id": 777_001,
                "callback_query": {
                    "id": "cb-redelivered",
                    "from": {"id": PAYER, "is_bot": False, "first_name": "c", "username": "u"},
                    "chat_instance": "ci",
                    "data": pay,
                    "message": {
                        "message_id": 900,
                        "date": int(datetime.now(UTC).timestamp()),
                        "chat": {"id": PAYER, "type": "private"},
                        "from": BOT_USER.model_dump(mode="json", by_alias=True),
                        "text": "screen",
                    },
                },
            }
            assert await queue.enqueue([update], 2) == 1
            shard = PAYER % 2
            deliveries = []
            # first delivery: handled, then the worker "crashes" before acknowledging
            for pending in (False, True):
                [entry] = await queue.read(shard, f"shard-{shard}", pending=pending, block_ms=100)
                deliveries.append(entry.deliveries)
                await h.dispatcher.feed_update(
                    h.bot,
                    Update.model_validate_json(entry.data, context={"bot": h.bot}),
                    bot_domain=bot_domain,
                )
            await queue.done(entry)
            assert await client.xlen(queue.stream(shard)) == 0
            return deliveries
        finally:
            await client.aclose()

    assert asyncio.run(scenario()) == [1, 2]
    assert counts(engine)["service_orders"] == 1
    assert cash(engine, data) == 7  # one debit of exactly the price


def _callback(update_id: int, data: str) -> dict:
    return {
        "update_id": update_id,
        "callback_query": {
            "id": f"cb-{update_id}",
            "from": {"id": PAYER, "is_bot": False, "first_name": "c", "username": "u"},
            "chat_instance": "ci",
            "data": data,
            "message": {
                "message_id": 901,
                "date": int(datetime.now(UTC).timestamp()),
                "chat": {"id": PAYER, "type": "private"},
                "from": BOT_USER.model_dump(mode="json", by_alias=True),
                "text": "screen",
            },
        },
    }


def test_a_card_purchase_handled_twice_or_by_two_workers_at_once_makes_one_attempt(
    engine, setup, data, bootstrap_config, fsm_storage, no_provider_io
):
    """A redelivery after a crash, and the rare overlap where a stalled worker finishes while
    its replacement adopted the same entry: one order, one payment attempt, no hold."""
    bot_domain = domain(engine, bootstrap_config, setup)

    async def scenario() -> None:
        h = Harness(engine, bot_domain)
        await to_plan(h, data)
        [card] = [d for _, d in checkout(h) if d.endswith(":n")]
        client = Redis.from_url(REDIS_URL)
        async for key in client.scan_iter(f"flexvpn:bot:{BOT}:*"):
            await client.delete(key)
        queue = Queue(client, BOT)
        try:
            await queue.prepare(2)
            assert await queue.enqueue([_callback(777_101, card)], 2) == 1
            shard = PAYER % 2
            [entry] = await queue.read(shard, f"shard-{shard}", pending=False, block_ms=100)
            update = Update.model_validate_json(entry.data, context={"bot": h.bot})
            # two workers at once, then one more redelivery
            await asyncio.gather(
                *(h.dispatcher.feed_update(h.bot, update, bot_domain=bot_domain) for _ in range(2))
            )
            [again] = await queue.read(shard, f"shard-{shard}", pending=True, block_ms=100)
            assert again.deliveries == 2
            await h.dispatcher.feed_update(
                h.bot,
                Update.model_validate_json(again.data, context={"bot": h.bot}),
                bot_domain=bot_domain,
            )
            await queue.done(again)
        finally:
            await client.aclose()

    asyncio.run(scenario())
    assert counts(engine) == {
        "service_orders": 1,
        "order_funding": 1,
        "wallet_holds": 0,
        "payment_attempts": 1,
    }
