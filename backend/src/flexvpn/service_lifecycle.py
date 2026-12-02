"""Customer service access link/QR, lifecycle timeline and permanent revocation.

Reading a link or rendering its QR never writes subscription state, so it can never
count as first connection. The link is fetched from the provider on demand, held only
in memory as a secret and never persisted or logged.

Permanent deletion keeps the local subscription, terms, orders and ledger. The provider
account is removed by a reconciling executor: it always reads the frozen binding
identity first, deletes only an owned account and treats a confirmed absence as success,
so a lost delete response is resolved by read-back instead of a blind repeat.
"""

import asyncio
import io
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn.identity import VerifiedCustomerPrincipal, require_customer
from flexvpn.models import (
    AutoRenewAttempt,
    GiftConfirmation,
    OrderSettlement,
    OutboxEvent,
    PaidFulfillment,
    ProviderBinding,
    ProviderConnection,
    ProviderOperation,
    ProviderPoll,
    ServiceOrder,
    ServiceRevocation,
    Subscription,
    SubscriptionEvent,
    SubscriptionRestriction,
    SubscriptionTerm,
)
from flexvpn.outbox import Claim, claim_events, enqueue, settle
from flexvpn.provider_compatibility import require_writable
from flexvpn.providers.base import AccountReading, ProviderError, account_reading
from flexvpn.providers.base import ProviderErrorCode as Code
from flexvpn.provisioning import (
    AdapterFactory,
    _owned,
    _record_outcomes,
    bound_account,
    runtime_adapter,
    same_panel,
)
from flexvpn.xui_service import is_xui_ref

logger = logging.getLogger(__name__)

MAX_REVOCATION_ATTEMPTS = 10
LINK_STATES = ("on_hold", "active", "expired", "disabled")


class ServiceBusy(ValueError):
    """An order, renewal or provider operation must finish before deletion."""


@dataclass(frozen=True)
class LinkTarget:
    subscription_id: UUID
    account_id: str
    endpoint: str
    secret_ref: str


def _owned_live(session: Session, actor: VerifiedCustomerPrincipal, sub_id: UUID) -> Subscription:
    from flexvpn.gifts import require_subscription_owner

    # Beneficiary ownership plus current customer/channel gates; purchaser history never counts.
    require_subscription_owner(session, actor, sub_id)
    sub = session.get(Subscription, sub_id, populate_existing=True)
    assert sub is not None
    restriction = session.get(SubscriptionRestriction, sub.id, populate_existing=True)
    if restriction is not None and restriction.reason != "ROLLBACK":
        raise LookupError("Service not found")
    return sub


def link_target(session: Session, actor: VerifiedCustomerPrincipal, sub_id: UUID) -> LinkTarget:
    sub = _owned_live(session, actor, sub_id)
    binding = session.get(ProviderBinding, sub.id)
    connection = (
        session.get(ProviderConnection, binding.provider_connection_id) if binding else None
    )
    if (
        sub.state not in LINK_STATES
        or sub.provider_account_id is None
        or binding is None
        or connection is None
        or not connection.enabled
        or not same_panel(session, connection, binding.endpoint)
    ):
        raise LookupError("Access link unavailable")
    return LinkTarget(sub.id, sub.provider_account_id, connection.endpoint, connection.secret_ref)


@dataclass(frozen=True)
class ServiceLinks:
    """The links a customer gets for one service. PasarGuard: the subscription link. X-UI
    (Issue #101): the subscription link and the direct config, each on its own with a stable
    reason when it could not be proven, so a working link is never hidden by the other."""

    subscription: SecretStr | None
    config: SecretStr | None = None
    subscription_error: str | None = None
    config_error: str | None = None
    xui: bool = False

    @property
    def any(self) -> bool:
        return self.subscription is not None or self.config is not None


async def access_link(
    engine: Engine,
    actor: VerifiedCustomerPrincipal,
    sub_id: UUID,
    factory: AdapterFactory = runtime_adapter,
) -> ServiceLinks:
    """Authorized, read-only provider fetch; authorization is rechecked after the read.

    Database reads run in worker threads so the calling event loop never blocks on them.
    Fetching links never creates, renews or charges anything: asking again is the retry.
    """

    def target_and_binding() -> tuple[LinkTarget, ProviderBinding]:
        with Session(engine) as session:
            target = link_target(session, actor, sub_id)
            binding = session.get(ProviderBinding, sub_id)
            assert binding is not None
            session.expunge(binding)
            return target, binding

    def recheck() -> None:
        with Session(engine) as session:
            link_target(session, actor, sub_id)

    target, binding = await asyncio.to_thread(target_and_binding)
    if is_xui_ref(target.secret_ref):
        from flexvpn import xui_service

        found = await xui_service.links(target.endpoint, target.secret_ref, binding)
        links = ServiceLinks(
            found.subscription,
            found.config,
            found.subscription_error,
            found.config_error,
            xui=True,
        )
    else:
        snapshot = await factory(target.endpoint, target.secret_ref).read_account(target.account_id)
        _owned(snapshot, binding, target.account_id)
        links = ServiceLinks(snapshot.subscription.url)
    await asyncio.to_thread(recheck)
    return links


def qr_png(value: SecretStr) -> bytes:
    import segno

    buffer = io.BytesIO()
    segno.make(value.get_secret_value(), error="m").save(
        buffer, kind="png", scale=8, border=3, dark="#164B69", light="#FFFFFF"
    )
    return buffer.getvalue()


TIMELINE_LABELS = {
    "created": "ثبت سرویس",
    "added": "افزودن سرویس قبلی",
    "paid": "پرداخت",
    "provisioned": "آماده‌سازی",
    "activated": "اولین اتصال",
    "renewed": "تمدید",
    "auto_renewed": "تمدید خودکار",
    "disabled": "غیرفعال‌سازی",
    "reenabled": "فعال‌سازی مجدد",
    "expired": "پایان اعتبار",
    "link_rotated": "تغییر لینک",
    "deleted": "حذف دائمی",
}


def timeline(
    session: Session, actor: VerifiedCustomerPrincipal, sub_id: UUID, *, limit: int = 10
) -> list[tuple[str, datetime]]:
    """Meaningful customer milestones only; no provider IDs, errors or audit payloads."""
    user_id = require_customer(session, actor)
    sub = session.get(Subscription, sub_id)
    if sub is None or sub.user_id != user_id:
        raise LookupError("Service not found")
    # Issue #110: an added service starts with that step, not with a sale or provisioning.
    items: list[tuple[str, datetime]] = [
        ("added" if sub.imported_at is not None else "created", sub.created_at)
    ]
    first_term = session.scalar(
        select(SubscriptionTerm)
        .where(SubscriptionTerm.subscription_id == sub.id)
        .order_by(SubscriptionTerm.created_at, SubscriptionTerm.id)
        .limit(1)
    )
    if first_term is not None:
        settled = session.scalar(
            select(OrderSettlement.created_at).where(
                OrderSettlement.order_id == first_term.source_ref
            )
        )
        if settled is not None:
            items.append(("paid", settled))
    previous: str | None = None
    activated = provisioned = False
    for state, at, evidence in session.execute(
        select(
            SubscriptionEvent.state, SubscriptionEvent.effective_at, SubscriptionEvent.evidence_ref
        )
        .where(SubscriptionEvent.subscription_id == sub.id)
        .order_by(SubscriptionEvent.effective_at, SubscriptionEvent.id)
    ):
        if evidence.startswith("import:"):
            # The state the panel showed when it was added: no provisioning or first use here.
            previous, provisioned, activated = state, True, state != "on_hold"
            continue
        if state == previous:
            continue
        if state == "on_hold" and not provisioned:
            items.append(("provisioned", at))
            provisioned = True
        elif state == "active" and not activated:
            items.append(("activated", at))
            activated = True
        elif state in ("active", "on_hold", "expired") and previous == "disabled":
            items.append(("reenabled", at))
        elif state == "expired":
            items.append(("expired", at))
        elif state == "disabled":
            items.append(("disabled", at))
        previous = state
    for source_ref, completed in session.execute(
        select(SubscriptionTerm.source_ref, ProviderOperation.completed_at)
        .join(ProviderOperation, ProviderOperation.term_id == SubscriptionTerm.id)
        .where(
            SubscriptionTerm.subscription_id == sub.id,
            SubscriptionTerm.grant_kind == "renewal",
            ProviderOperation.status == "succeeded",
        )
    ):
        automatic = session.scalar(
            select(AutoRenewAttempt.id).where(AutoRenewAttempt.order_id == source_ref)
        )
        if completed is not None:
            items.append(("auto_renewed" if automatic else "renewed", completed))
    for completed in session.scalars(
        select(ProviderOperation.completed_at).where(
            ProviderOperation.subscription_id == sub.id,
            ProviderOperation.operation_type == "rotate_link",
            ProviderOperation.status == "succeeded",
        )
    ):
        if completed is not None:
            items.append(("link_rotated", completed))
    revocation = session.get(ServiceRevocation, sub.id)
    if revocation is not None:
        items.append(("deleted", revocation.requested_at))
    items.sort(key=lambda item: item[1])
    return items[-limit:]


@dataclass(frozen=True)
class DeletionPreview:
    gifted: bool


def _blockers(session: Session, sub: Subscription) -> None:
    if session.scalar(
        select(ProviderOperation.id).where(
            ProviderOperation.subscription_id == sub.id,
            ProviderOperation.status.in_(("pending", "running", "uncertain")),
        )
    ):
        raise ServiceBusy("Provider operation in progress")
    for order in session.scalars(
        select(ServiceOrder).where(ServiceOrder.target_subscription_id == sub.id)
    ):
        if order.status in ("pending", "reserved"):
            raise ServiceBusy("Open renewal order")
        if order.status == "paid":
            delivery = session.get(PaidFulfillment, order.id)
            if delivery is None or delivery.state not in ("delivered", "manual_review"):
                raise ServiceBusy("Renewal fulfillment in progress")


def deletion_preview(
    session: Session, actor: VerifiedCustomerPrincipal, sub_id: UUID
) -> DeletionPreview:
    sub = _owned_live(session, actor, sub_id)
    _blockers(session, sub)
    first = session.scalar(
        select(SubscriptionTerm.source_ref)
        .where(SubscriptionTerm.subscription_id == sub.id)
        .order_by(SubscriptionTerm.created_at, SubscriptionTerm.id)
        .limit(1)
    )
    return DeletionPreview(first is not None and session.get(GiftConfirmation, first) is not None)


def request_deletion(session: Session, actor: VerifiedCustomerPrincipal, sub_id: UUID) -> None:
    """Customer-confirmed permanent deletion; refund rights are forfeited by policy."""
    from flexvpn.refunds import voluntarily_delete
    from flexvpn.sms_config import pipeline_lock
    from flexvpn.subscriptions import latest_usage

    pipeline_lock(session)
    if session.get(ServiceRevocation, sub_id) is not None:
        return
    sub = _owned_live(session, actor, sub_id)
    session.execute(select(Subscription.id).where(Subscription.id == sub.id).with_for_update())
    _blockers(session, sub)
    usage = latest_usage(session, sub.id)
    session.add(
        ServiceRevocation(
            subscription_id=sub.id,
            user_id=sub.user_id,
            term_id=sub.confirmed_term_id,
            state_at_request=sub.state,
            last_remaining_bytes=usage.remaining_bytes if usage else None,
            last_expiry_at=sub.expiry_at,
        )
    )
    session.flush()
    voluntarily_delete(session, actor, sub.id)


def _clock(session: Session) -> datetime:
    value = session.scalar(select(func.clock_timestamp()))
    assert isinstance(value, datetime)
    return value


def _finish(session: Session, row: ServiceRevocation, at: datetime) -> None:
    row.status, row.provider_removed_at, row.error_code = "succeeded", at, None
    poll = session.get(ProviderPoll, row.subscription_id)
    if poll is not None:
        session.delete(poll)
    enqueue(
        session,
        event_type="subscription.revoked",
        aggregate_type="subscription",
        aggregate_id=row.subscription_id,
        payload={"subscription_id": str(row.subscription_id)},
        deduplication_key=f"subscription.revoked.{row.subscription_id}",
    )


def _problem(session: Session, row: ServiceRevocation, code: str, *, manual: bool) -> None:
    """A definitive problem (ownership, a changed panel) stops for an admin. A temporary one
    (an outage, a busy service) keeps being retried: admins are told once after
    MAX_REVOCATION_ATTEMPTS, and the removal still completes when the panel is back (no
    removal is ever left undone by a short outage)."""
    row.error_code = code
    if manual:
        row.status = "manual_review"
    key = f"service.revocation_review.{row.subscription_id}"
    if (manual or row.attempt_count == MAX_REVOCATION_ATTEMPTS) and session.scalar(
        select(OutboxEvent.id).where(OutboxEvent.deduplication_key == key)
    ) is None:
        enqueue(
            session,
            event_type="service.revocation_manual_review",
            aggregate_type="subscription",
            aggregate_id=row.subscription_id,
            payload={"subscription_id": str(row.subscription_id), "reason": code},
            deduplication_key=key,
        )


async def revoke_provider(
    engine: Engine, sub_id: UUID, factory: AdapterFactory = runtime_adapter
) -> str:
    """Returns the resulting revocation status; never holds DB locks during provider I/O."""
    key = int.from_bytes(sub_id.bytes[:8], "big", signed=True)
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as mutex:
        if not mutex.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": key}):
            return "pending"
        try:
            with Session(engine, expire_on_commit=False) as session, session.begin():
                row = session.get(ServiceRevocation, sub_id, with_for_update=True)
                if row is None or row.status != "pending":
                    return row.status if row else "missing"
                row.attempt_count += 1
                if session.scalar(
                    select(ProviderOperation.id).where(
                        ProviderOperation.subscription_id == sub_id,
                        ProviderOperation.status.in_(("pending", "running", "uncertain")),
                    )
                ):
                    _problem(session, row, "unresolved_provider_operation", manual=False)
                    return row.status
                binding = session.get(ProviderBinding, sub_id)
                sub = session.get(Subscription, sub_id)
                assert sub is not None
                if binding is None:
                    # Nothing was ever bound at the provider; the tombstone is complete.
                    _finish(session, row, _clock(session))
                    return row.status
                connection = session.get(ProviderConnection, binding.provider_connection_id)
                if connection is None or not same_panel(session, connection, binding.endpoint):
                    _problem(session, row, "provider_configuration_changed", manual=True)
                    return row.status
                from flexvpn import provisioning

                ready = provisioning.READY_TYPES
                if ready is not None and connection.provider_type not in ready:
                    # This panel type is not ready for writes: nothing sent, retried later.
                    row.attempt_count -= 1
                    return row.status
                session.expunge(binding)
                endpoint, secret_ref, account = (
                    connection.endpoint,
                    connection.secret_ref,
                    sub.provider_account_id,
                )
                automatic = row.automatic
            if is_xui_ref(secret_ref):
                from flexvpn import xui_service

                if automatic:
                    # An automatic removal reads the owned client first: renewed on the panel
                    # since the decision, it is withdrawn instead of deleted.
                    try:
                        reading = await xui_service.read_owned(endpoint, secret_ref, binding)
                    except ProviderError as error:
                        if error.code != Code.NOT_FOUND:
                            return _settle_revocation(engine, sub_id, _outcome(error))
                    else:
                        if _in_use(reading):
                            return _withdraw(engine, sub_id)
                # Read-back decides: an owned client is deleted, a proven absence is success.
                removal = await xui_service.delete_client(engine, endpoint, secret_ref, binding)
                return _settle_revocation(engine, sub_id, removal)
            adapter = factory(endpoint, secret_ref)
            outcome: str | None = None
            try:
                snapshot = await bound_account(adapter, binding, account)
                if snapshot is not None:
                    _owned(snapshot, binding, account)
                    if automatic and _in_use(account_reading(snapshot)):
                        return _withdraw(engine, sub_id)
                    # Issue #83: only a recorded real failure of `delete` on this connection
                    # holds it (nothing sent); the version never does.
                    require_writable(engine, binding.provider_connection_id, "delete")
                    try:
                        await adapter.delete_account(snapshot.external_id)
                    except ProviderError as error:
                        if error.code not in (Code.NOT_FOUND, Code.UNCERTAIN_MUTATION):
                            raise
                    # Read-back decides the outcome, including after a lost response.
                    if await bound_account(adapter, binding, account) is not None:
                        outcome = "provider_account_present"
            except ProviderError as error:
                outcome = _outcome(error)
            _record_outcomes(engine, adapter, binding.provider_connection_id, endpoint, secret_ref)
            return _settle_revocation(engine, sub_id, outcome)
        finally:
            mutex.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})


def _outcome(error: ProviderError) -> str:
    return "ownership_conflict" if error.code == Code.CONFLICT else f"provider_{error.code}"


def _in_use(reading: AccountReading) -> bool:
    from flexvpn.service_end import available

    return available(
        reading.state,
        reading.used_bytes,
        reading.limit_bytes,
        reading.expires_at,
        reading.observed_at,
    )


def _withdraw(engine: Engine, sub_id: UUID) -> str:
    from flexvpn.service_end import withdraw_removal

    with Session(engine) as session, session.begin():
        withdrawn = withdraw_removal(session, sub_id, _clock(session))
        row = session.get(ServiceRevocation, sub_id)
        return "withdrawn" if withdrawn else (row.status if row else "missing")


def _settle_revocation(engine: Engine, sub_id: UUID, outcome: str | None) -> str:
    with Session(engine) as session, session.begin():
        row = session.get(ServiceRevocation, sub_id, with_for_update=True)
        assert row is not None
        if row.status != "pending":
            return row.status
        if outcome is None:
            _finish(session, row, _clock(session))
        else:
            _problem(session, row, outcome, manual=outcome == "ownership_conflict")
        return row.status


REVOCATION_LEASE = timedelta(minutes=2)


async def handle_revocation_claim(engine: Engine, claim: Claim, factory: AdapterFactory) -> None:
    try:
        status = await revoke_provider(engine, claim.aggregate_id, factory)
    except Exception:
        logger.exception("Service revocation %s failed", claim.aggregate_id)
        status = "pending"
    if status == "pending":
        settle(
            engine,
            claim,
            failure="revocation_pending",
            # 2, 4, 8, 16 then every 30 minutes: an outage is waited out, never given up on
            retry_at=datetime.now(UTC)
            + timedelta(seconds=min(120 * 2 ** min(claim.attempt_count - 1, 4), 1800)),
        )
    else:
        settle(engine, claim)


def revocation_maintenance(engine: Engine, factory: AdapterFactory = runtime_adapter) -> None:
    """One synchronous sweep for tests and the live harness; production runs `flexvpn.ops`."""
    for claim in claim_events(
        engine,
        limit=10,
        lease=REVOCATION_LEASE,
        event_types=("subscription.voluntary_delete", "subscription.ended_removal"),
    ):
        asyncio.run(handle_revocation_claim(engine, claim, factory))
