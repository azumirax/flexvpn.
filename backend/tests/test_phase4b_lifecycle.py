# ruff: noqa: F811
import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_gifts import delivered, paid
from test_orders_wallet import data  # noqa: F401
from test_phase4a_bot import phase_data  # noqa: F401
from test_phase4b_notifications import FakeSender, drain, run
from test_phase4b_support import telegram_admin

from flexvpn import customer_controls, service_lifecycle
from flexvpn.access import PermissionCode, PermissionDenied
from flexvpn.identity import VerifiedCustomerPrincipal
from flexvpn.models import (
    BroadcastJob,
    JournalEntry,
    NotificationDelivery,
    OrderSettlement,
    OutboxEvent,
    ProviderBinding,
    ProviderPoll,
    ServiceOrder,
    ServiceRevocation,
    Subscription,
    SubscriptionRestriction,
    TelegramIdentity,
    User,
)
from flexvpn.notifications import Copy
from flexvpn.providers.base import (
    ProviderAccountSnapshot,
    ProviderConnectionObservation,
    ProviderError,
    ProviderErrorCode,
    ProviderSubscriptionDescriptor,
    ProviderUsageObservation,
)
from flexvpn.service_lifecycle import ServiceBusy

LINK = "https://panel.example.test/sub/synthetic-token"


class FakeAdapter:
    def __init__(self, binding, account_id, *, present=True, delete_error=None, stays=False):
        self.binding, self.account_id = binding, account_id
        self.present, self.delete_error, self.stays = present, delete_error, stays
        self.reads = self.deletes = 0

    def snapshot(self):
        now = datetime.now(UTC)
        return ProviderAccountSnapshot(
            external_id=self.account_id,
            state="active",
            usage=ProviderUsageObservation(10, 1, 1, 9, "no_reset"),
            connection=ProviderConnectionObservation(None),
            subscription=ProviderSubscriptionDescriptor(SecretStr(LINK)),
            expires_at=None,
            created_at=now,
            on_hold_duration_seconds=None,
            on_hold_timeout=None,
            observed_at=now,
            username=self.binding.username,
            group_ids=(self.binding.group_external_id,),
            ownership_marker=self.binding.ownership_marker,
        )

    async def read_account(self, external_id):
        self.reads += 1
        return self.snapshot()

    async def find_account(self, username):
        self.reads += 1
        return self.snapshot() if self.present else None

    async def delete_account(self, external_id):
        self.deletes += 1
        if not self.stays:
            self.present = False
        if self.delete_error:
            raise ProviderError(self.delete_error)


def factory_for(engine, sub_id, **kwargs):
    with Session(engine) as s:
        binding = s.get(ProviderBinding, sub_id)
        sub = s.get(Subscription, sub_id)
        s.expunge(binding)
        account = sub.provider_account_id
    adapter = FakeAdapter(binding, account, **kwargs)
    return adapter, lambda endpoint, secret: adapter


def snapshot_state(engine, sub_id):
    with Session(engine) as s:
        sub = s.get(Subscription, sub_id)
        return sub.state, sub.activation_at, sub.expiry_at, sub.confirmed_term_id


def test_link_and_qr_are_owner_only_and_never_activate(engine, phase_data):
    sub_id = phase_data.first_service
    adapter, factory = factory_for(engine, sub_id)
    before = snapshot_state(engine, sub_id)
    links = asyncio.run(service_lifecycle.access_link(engine, phase_data.actor, sub_id, factory))
    link = links.subscription
    assert link is not None and links.config is None and not links.xui
    assert link.get_secret_value() == LINK and "synthetic-token" not in repr(link)
    png = service_lifecycle.qr_png(link)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert snapshot_state(engine, sub_id) == before
    with pytest.raises(LookupError):
        asyncio.run(service_lifecycle.access_link(engine, phase_data.owner_actor, sub_id, factory))
    assert adapter.reads == 1  # Unauthorized requests never reach the provider.


def test_purchaser_cannot_read_gift_beneficiary_link(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        _, sub = delivered(s, phase2_owner, data)
        sub_id = sub.id
    with Session(engine) as s:
        with pytest.raises(LookupError):
            service_lifecycle.link_target(s, data.actor, sub_id)
        with pytest.raises(LookupError):
            service_lifecycle.timeline(s, data.actor, sub_id)
        service_lifecycle.deletion_preview(s, data.recipient, sub_id)  # the recipient's own


def test_timeline_is_customer_safe(engine, phase_data):
    with Session(engine) as s:
        items = service_lifecycle.timeline(s, phase_data.actor, phase_data.first_service)
    kinds = [kind for kind, _ in items]
    # Owner decision 2026-12-02: the latest 10, newest first.
    assert kinds[-1] == "created" and {"provisioned", "activated"} <= set(kinds)
    assert [at for _, at in items] == sorted((at for _, at in items), reverse=True)
    assert len(items) <= service_lifecycle.HISTORY_LIMIT
    assert all(kind in service_lifecycle.TIMELINE_LABELS for kind in kinds)
    rendered = repr(items)
    assert "account-" not in rendered and "fx_" not in rendered


def test_delete_preserves_history_and_provider_revocation_reconciles(engine, phase_data):
    sub_id = phase_data.first_service
    with Session(engine) as s:
        journals = s.scalar(select(func.count()).select_from(JournalEntry))
        orders = s.scalar(select(func.count()).select_from(ServiceOrder))
    with Session(engine) as s, s.begin():
        service_lifecycle.request_deletion(s, phase_data.actor, sub_id)
    with Session(engine) as s, s.begin():
        service_lifecycle.request_deletion(s, phase_data.actor, sub_id)  # Idempotent.
    with Session(engine) as s:
        assert s.get(SubscriptionRestriction, sub_id).reason == "VOLUNTARY_DELETE"
        revocation = s.get(ServiceRevocation, sub_id)
        assert revocation.status == "pending" and revocation.state_at_request == "active"
        assert s.get(Subscription, sub_id) is not None
        assert s.scalar(select(func.count()).select_from(JournalEntry)) == journals
        assert s.scalar(select(func.count()).select_from(ServiceOrder)) == orders
    assert sub_id not in {item.id for item in phase_data.domain.services(phase_data.actor)}
    # A lost delete response is resolved by read-back, not by a blind second delete.
    adapter, factory = factory_for(
        engine, sub_id, delete_error=ProviderErrorCode.UNCERTAIN_MUTATION
    )
    assert asyncio.run(service_lifecycle.revoke_provider(engine, sub_id, factory)) == "succeeded"
    assert adapter.deletes == 1
    assert asyncio.run(service_lifecycle.revoke_provider(engine, sub_id, factory)) == "succeeded"
    assert adapter.deletes == 1
    with Session(engine) as s:
        assert s.get(ServiceRevocation, sub_id).provider_removed_at is not None
        assert s.get(ProviderPoll, sub_id) is None
        assert (
            s.scalar(
                select(func.count())
                .select_from(OutboxEvent)
                .where(OutboxEvent.event_type == "subscription.revoked")
            )
            == 1
        )


def test_revocation_keeps_retrying_when_account_remains_and_never_deletes_foreign(
    engine, phase_data
):
    sub_id = phase_data.second_service
    with Session(engine) as s, s.begin():
        service_lifecycle.request_deletion(s, phase_data.actor, sub_id)
    adapter, factory = factory_for(engine, sub_id, stays=True)
    assert asyncio.run(service_lifecycle.revoke_provider(engine, sub_id, factory)) == "pending"
    with Session(engine) as s:
        row = s.get(ServiceRevocation, sub_id)
        assert row.error_code == "provider_account_present" and row.attempt_count == 1
    # A provider account that is not the frozen owned identity is never deleted.
    foreign, foreign_factory = factory_for(engine, sub_id)
    foreign.binding = SimpleNamespace(
        username=foreign.binding.username,
        group_external_id=foreign.binding.group_external_id,
        ownership_marker="flexvpn:someone-else",
    )
    assert (
        asyncio.run(service_lifecycle.revoke_provider(engine, sub_id, foreign_factory))
        == "manual_review"
    )
    assert foreign.deletes == 0


def test_delete_blocked_by_inflight_renewal_order(engine, phase_data):
    sub_id = phase_data.first_service
    phase_data.domain.create_order(phase_data.actor, phase_data.product_id, subscription_id=sub_id)
    with Session(engine) as s:
        with pytest.raises(ServiceBusy):
            service_lifecycle.deletion_preview(s, phase_data.actor, sub_id)
    with Session(engine) as s, s.begin(), pytest.raises(ServiceBusy):
        service_lifecycle.request_deletion(s, phase_data.actor, sub_id)
    with Session(engine) as s:
        assert s.get(ServiceRevocation, sub_id) is None


# Broadcasts.


def test_buyer_audience_includes_gift_purchaser_not_beneficiary_only(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        paid(s, data)
        all_users = customer_controls.audience_count(s, phase2_owner.principal, "all")
        buyers = customer_controls.audience_count(s, phase2_owner.principal, "buyers")
        assert buyers == 1 and all_users >= 2
        buyer_ids = list(s.scalars(select(User.id).where(customer_controls.buyer_predicate())))
        assert buyer_ids == [data.actor.user_id]


def test_telegram_copy_broadcast_preview_permission_delivery_and_counts(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        admin, _ = telegram_admin(s, 6001, [PermissionCode.BROADCASTS_MANAGE])
        outsider, _ = telegram_admin(s, 6002, [PermissionCode.SUPPORT_TICKETS_READ])
        set_blocked = customer_controls.set_block
        set_blocked(
            s,
            phase2_owner.principal,
            key="blk",
            user_id=data.recipient.user_id,
            blocked=True,
            reason="x",
        )
    drain(engine)
    with Session(engine) as s, s.begin():
        with pytest.raises(PermissionDenied):
            customer_controls.create_broadcast(
                s,
                outsider,
                key="x",
                audience="all",
                content_kind="copy",
                source_chat_id=6002,
                source_message_id=5,
            )
    with Session(engine) as s, s.begin(), pytest.raises(ValueError):
        # Another chat can never be the copy source.
        customer_controls.create_broadcast(
            s,
            admin,
            key="y",
            audience="all",
            content_kind="copy",
            source_chat_id=-100123,
            source_message_id=5,
        )
    with Session(engine) as s, s.begin():
        job_id = customer_controls.create_broadcast(
            s,
            admin,
            key="tg-bc:6001:5",
            audience="all",
            content_kind="forward",
            source_chat_id=6001,
            source_message_id=5,
        )
        again = customer_controls.create_broadcast(
            s,
            admin,
            key="tg-bc:6001:5",
            audience="all",
            content_kind="forward",
            source_chat_id=6001,
            source_message_id=5,
        )
        assert again == job_id
        total = s.scalar(select(func.count()).select_from(User).join(TelegramIdentity))
    sender = FakeSender()
    for _ in range(4):
        run(engine, sender)
    copies = [item for _, item in sender.sent if isinstance(item, Copy)]
    assert copies and all(item.forward and item.from_chat_id == 6001 for item in copies)
    chats = [chat for chat, item in sender.sent if isinstance(item, Copy)]
    assert len(chats) == len(set(chats))  # Never twice to one recipient.
    assert 222 not in chats  # Blocked customers are skipped.
    with Session(engine) as s:
        progress = customer_controls.broadcast_progress(s, admin, job_id)
        assert progress.expanded and progress.pending == 0
        assert progress.sent == len(chats) and progress.skipped >= 1
        assert progress.sent + progress.skipped + progress.failed == total
        assert s.get(BroadcastJob, job_id).content_kind == "forward"
        assert (
            s.scalar(
                select(func.count())
                .select_from(NotificationDelivery)
                .where(NotificationDelivery.broadcast_id == job_id)
            )
            == total
        )


def test_text_broadcast_api_contract_unchanged(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        job_id = customer_controls.create_broadcast(
            s, phase2_owner.principal, key="t", audience="buyers", message="اطلاعیه"
        )
        job = s.get(BroadcastJob, job_id)
        assert job.content_kind == "text" and job.message == "اطلاعیه"
        with pytest.raises(ValueError):
            customer_controls.create_broadcast(
                s, phase2_owner.principal, key="u", audience="all", message=" "
            )


def test_gift_settlement_does_not_duplicate_payment_notice(engine, data):
    with Session(engine) as s, s.begin():
        order_id = paid(s, data)
        assert s.get(OrderSettlement, order_id) is not None
    sender = drain(engine)
    purchaser_texts = [item.text for chat, item in sender.sent if chat == 111]
    assert len(purchaser_texts) == 1 and "هدیه" in purchaser_texts[0]
    assert any(chat == 222 for chat, _ in sender.sent)


def test_verified_principal_is_required_for_telegram_admin():
    from flexvpn.access import require_telegram_admin

    with pytest.raises(TypeError):
        require_telegram_admin(None, uuid4(), PermissionCode.BROADCASTS_MANAGE)  # type: ignore[arg-type]
    assert VerifiedCustomerPrincipal(uuid4())
