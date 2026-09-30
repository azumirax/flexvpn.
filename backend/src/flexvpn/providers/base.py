from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID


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


@dataclass(frozen=True)
class VerifiedFirstConnection:
    """Trusted integration handoff AFTER verification of actual VPN use.

    This type performs no external verification. Never construct it from a customer
    claim, URL fetch, page visit or config import. No HTTP endpoint accepts it.
    """

    subscription_id: UUID
    provider_connection_id: UUID
    external_id: str
    connected_at: datetime
    evidence_ref: str


@dataclass(frozen=True)
class VerifiedUsageObservation:
    """Provider-independent confirmed values; adapter counter translation is pending."""

    subscription_id: UUID
    provider_connection_id: UUID
    external_id: str
    remaining_bytes: int
    observed_at: datetime
    fresh_until: datetime
    evidence_ref: str
    used_bytes: int | None = None


@dataclass(frozen=True)
class VerifiedOperationSuccess:
    """Trusted boundary verified the exact operation intent against provider state.

    For renewals this includes the recorded domain traffic and expiry, not an
    assumed cumulative-counter translation. Uncertain results require reconciliation.
    """

    operation_id: UUID
    provider_connection_id: UUID
    external_id: str
    observed_at: datetime
    evidence_ref: str
    reconciled: bool = False
