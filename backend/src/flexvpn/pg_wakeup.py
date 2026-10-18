"""Commit-time PostgreSQL NOTIFY as a wakeup hint; the durable outbox remains the queue.

Notifications are lossy (no listener, reconnects), so every consumer also sweeps on a short
timer. Migration 0026 notifies `flexvpn_ops` for provider events and `flexvpn_delivery`
for everything else.
"""

import asyncio
import contextlib
import logging

import psycopg
from sqlalchemy.engine import Engine

logger = logging.getLogger(__name__)


async def connect(engine: Engine) -> psycopg.AsyncConnection[tuple[object, ...]]:
    """Dedicated autocommit connection; TCP keepalives detect a dead server in ~25s."""
    url = engine.url.set(drivername="postgresql").render_as_string(hide_password=False)
    return await psycopg.AsyncConnection.connect(
        url,
        autocommit=True,
        keepalives=1,
        keepalives_idle=10,
        keepalives_interval=5,
        keepalives_count=3,
    )


async def listen(
    connection: psycopg.AsyncConnection[tuple[object, ...]],
    channel: str,
    *events: asyncio.Event,
) -> None:
    """Sets every event on each notification; raises when the connection is lost."""
    await connection.execute(f"LISTEN {channel}")
    for event in events:
        event.set()  # anything committed before LISTEN is picked up by the first sweep
    async for _ in connection.notifies():
        for event in events:
            event.set()


async def listen_forever(engine: Engine, channel: str, *events: asyncio.Event) -> None:
    """Best-effort listener with reconnect for consumers that also poll (the bot)."""
    while True:
        try:
            connection = await connect(engine)
        except psycopg.Error:
            logger.warning("Wakeup listener for %s cannot connect; polling only", channel)
            await asyncio.sleep(10)
            continue
        try:
            await listen(connection, channel, *events)
        except psycopg.Error:
            logger.warning("Wakeup listener for %s lost its connection", channel)
        finally:
            with contextlib.suppress(psycopg.Error):
                await connection.close()
        await asyncio.sleep(2)


async def wait(event: asyncio.Event, timeout: float) -> None:
    """Returns on the next hint or after `timeout`; callers clear `event` before working."""
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(event.wait(), timeout)
