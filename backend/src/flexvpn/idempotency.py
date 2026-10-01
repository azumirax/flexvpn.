"""Durable local database effects, completed in the same caller-owned transaction.

Never wrap external calls with execute_once. ProviderOperation owns provider attempts;
its running/uncertain states cannot be made retryable by this generic registry.
"""

import hashlib
import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from flexvpn.ledger import require_transaction
from flexvpn.models import IdempotencyRecord, ProviderOperation


class IdempotencyConflict(ValueError):
    pass


class OperationInProgress(ValueError):
    pass


class RetryNotSafe(ValueError):
    pass


@dataclass(frozen=True)
class Outcome:
    result_type: str
    result_id: UUID


def fingerprint(request: Mapping[str, object]) -> str:
    encoded = json.dumps(request, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def error_code(value: str) -> str:
    if re.fullmatch(r"[a-z][a-z0-9_.-]{0,63}", value) is None:
        raise ValueError("A sanitized error code is required")
    return value


def execute_once(
    session: Session,
    *,
    scope: str,
    key: str,
    request: Mapping[str, object],
    effect: Callable[[], Outcome],
) -> Outcome:
    """Block concurrent duplicates until commit/rollback; never steal persisted claims.

    Effect MUST use this session and perform database work only. An exception rolls
    back the claim and effect together, permitting safe retries. No TTL is used.
    """
    require_transaction(session)
    if scope == "provider" or scope.startswith("provider."):
        raise ValueError("Use the existing ProviderOperation identity for provider work")
    digest = fingerprint(request)
    with session.begin_nested():
        created = session.scalar(
            insert(IdempotencyRecord)
            .values(id=uuid4(), scope=scope, key=key, fingerprint=digest)
            .on_conflict_do_nothing(index_elements=["scope", "key"])
            .returning(IdempotencyRecord.id)
        )
        record = session.scalar(
            select(IdempotencyRecord)
            .where(IdempotencyRecord.scope == scope, IdempotencyRecord.key == key)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        assert record is not None
        if record.fingerprint != digest:
            raise IdempotencyConflict("Key was used for a different logical request")
        if record.status == "completed":
            assert record.result_type is not None and record.result_id is not None
            return Outcome(record.result_type, record.result_id)
        if created is None:
            if record.status == "in_progress":
                raise OperationInProgress("Operation is already in progress")
            raise RetryNotSafe("Persisted failed/uncertain operation requires explicit resolution")
        result = effect()
        if (
            not isinstance(result, Outcome)
            or not result.result_type
            or len(result.result_type) > 100
            or not isinstance(result.result_id, UUID)
        ):
            raise ValueError("Effect must return a durable, non-sensitive object reference")
        from sqlalchemy import func

        record.status, record.completed_at = (
            "completed",
            session.scalar(select(func.clock_timestamp())),
        )
        record.result_type, record.result_id = result.result_type, result.result_id
        session.flush()
        return result


def provider_operation(session: Session, business_key: UUID) -> ProviderOperation:
    """Resolve the Phase 2-C identity without creating a second execution identity.

    This is a lookup, never permission to execute. start_operation remains the only
    existing transition from pending; running/uncertain cannot be blindly restarted.
    """
    operation = session.scalar(
        select(ProviderOperation).where(ProviderOperation.business_key == business_key)
    )
    if operation is None:
        raise LookupError("Provider operation not found")
    return operation
