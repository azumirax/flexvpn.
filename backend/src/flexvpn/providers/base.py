from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True)
class SubscriptionSnapshot:
    """Application vocabulary, not a claimed PasarGuard response schema."""

    external_id: str
    remaining_bytes: int
    activated_at: datetime | None
    expires_at: datetime | None


class SubscriptionReader(Protocol):
    async def read_subscription(self, external_id: str) -> SubscriptionSnapshot: ...


# Mutation contracts await verified provider semantics for idempotency and quota resets.
