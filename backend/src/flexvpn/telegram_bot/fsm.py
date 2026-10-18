"""Conversation state (aiogram FSM) on the existing Redis, surviving bot restarts (P5-X04).

Keys are `flexvpn:fsm:v1:<bot>:<chat>:<user>:{state,data}` with a bounded TTL, so an abandoned
prompt expires by itself. The data holds only flow references (packed UUIDs, Telegram IDs,
nonces and the Admin's typed draft fields until confirmation); links, tokens and receipt files
are never stored. Bumping the `v1` namespace discards states of an incompatible format.

Redis outage fails safe: reading reports "no active flow" (navigation keeps working and typed
text reaches the neutral fallback), while starting a flow raises so the error handler answers
"temporary error" instead of showing a prompt whose answer would be lost. A state that existed
only in the pre-upgrade in-memory storage is gone after the restart and cannot be rebuilt; its
next message gets the same neutral recovery screen, never a reconstructed action.
"""

import logging
from collections.abc import Mapping
from datetime import timedelta
from typing import Any

from aiogram.fsm.state import State
from aiogram.fsm.storage.base import BaseStorage, DefaultKeyBuilder, StateType, StorageKey
from aiogram.fsm.storage.redis import RedisStorage
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)
STATE_TTL = timedelta(hours=6)
NAMESPACE = "flexvpn:fsm:v1"


class StateUnavailable(RuntimeError):
    """The conversation store cannot record a new step right now."""


class ResilientStorage(BaseStorage):
    def __init__(self, inner: BaseStorage) -> None:
        self.inner = inner

    async def set_state(self, key: StorageKey, state: StateType = None) -> None:
        try:
            await self.inner.set_state(key, state)
        except (RedisError, OSError) as error:
            if state is None:
                # Clearing is best effort: the TTL removes a state we could not delete.
                logger.warning("FSM clear failed: %s", type(error).__name__)
                return
            raise StateUnavailable("Conversation state unavailable") from error

    async def get_state(self, key: StorageKey) -> str | None:
        try:
            return await self.inner.get_state(key)
        except (RedisError, OSError) as error:
            logger.warning("FSM read failed: %s", type(error).__name__)
            return None

    async def set_data(self, key: StorageKey, data: Mapping[str, Any]) -> None:
        try:
            await self.inner.set_data(key, data)
        except (RedisError, OSError) as error:
            if not data:
                logger.warning("FSM clear failed: %s", type(error).__name__)
                return
            raise StateUnavailable("Conversation state unavailable") from error

    async def get_data(self, key: StorageKey) -> dict[str, Any]:
        try:
            return await self.inner.get_data(key)
        except (RedisError, OSError) as error:
            logger.warning("FSM read failed: %s", type(error).__name__)
            return {}

    async def close(self) -> None:
        await self.inner.close()


def redis_storage(url: str) -> ResilientStorage:
    inner = RedisStorage.from_url(
        url,
        # Fail fast during an outage instead of holding the update.
        connection_kwargs={"socket_timeout": 2, "socket_connect_timeout": 2},
        key_builder=DefaultKeyBuilder(prefix=NAMESPACE, with_bot_id=True),
        state_ttl=STATE_TTL,
        data_ttl=STATE_TTL,
    )
    return ResilientStorage(inner)


def group_of(state: str | State | None) -> str | None:
    value = state.state if isinstance(state, State) else state
    return value.split(":", 1)[0] if value else None
