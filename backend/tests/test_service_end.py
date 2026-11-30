"""Issue #102: an ended service gets its reminders once, then is removed only when it is safe."""
# ruff: noqa: F811

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from bot_harness import detached_routers, fsm_storage  # noqa: F401
from paid_fixtures import no_provider_io  # noqa: F401
from pydantic import ValidationError
from sqlalchemy import func, select, text, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from test_data_retention import _service
from test_orders_wallet import data  # noqa: F401
from test_payments import setup  # noqa: F401
from test_subscriptions import GB

from flexvpn import notifications, renewal_settings, service_end
from flexvpn.admin_sessions import IssuedAdminSession
from flexvpn.models import (
    OutboxEvent,
    ProviderObservation,
    ProviderOperation,
    ProviderPoll,
    ServiceEndCycle,
    ServiceRevocation,
    Subscription,
    SubscriptionRestriction,
)
from flexvpn.outbox import Claim

pytestmark = pytest.mark.integration


def _events(engine: Engine, kind: str) -> list[OutboxEvent]:
    with Session(engine) as session:
        return list(session.scalars(select(OutboxEvent).where(OutboxEvent.event_type == kind)))


def _end(engine: Engine, sub: Subscription, cause: str, hours_ago: float) -> ServiceEndCycle:
    """A provider-verified end `hours_ago` (expiry: the service's own expiry moved there)."""
    at = datetime.now(UTC) - timedelta(hours=hours_ago)
    with Session(engine, expire_on_commit=False) as session, session.begin():
        current = session.get(Subscription, sub.id)
        assert current is not None and current.confirmed_term_id is not None
        if cause == "expiry":
            # fixture shortcut for "the provider reported expiry": the guarded state change
            # needs the trigger off for this disposable row only
            session.execute(text("ALTER TABLE subscriptions DISABLE TRIGGER USER"))
            session.execute(
                update(Subscription)
                .where(Subscription.id == sub.id)
                .values(
                    state="expired",
                    activation_at=at - timedelta(days=30),
                    expiry_at=at,
                    sync_status="fresh",
                )
            )
            session.execute(text("ALTER TABLE subscriptions ENABLE TRIGGER USER"))
        else:
            session.execute(text("ALTER TABLE subscriptions DISABLE TRIGGER USER"))
            session.execute(
                update(Subscription).where(Subscription.id == sub.id).values(sync_status="fresh")
            )
            session.execute(text("ALTER TABLE subscriptions ENABLE TRIGGER USER"))
            session.execute(text("ALTER TABLE usage_snapshots DISABLE TRIGGER USER"))
            session.execute(
                text(
                    "INSERT INTO usage_snapshots (id, subscription_id, remaining_bytes, "
                    "used_bytes, observed_at, fresh_until, recorded_at, observation_ref) "
                    "VALUES (:id, :sub, 0, :used, :at, :fresh, :at, :ref)"
                ),
                {
                    "id": uuid4(),
                    "sub": sub.id,
                    "used": 50 * GB,
                    "at": at,
                    "fresh": at + timedelta(minutes=2),
                    "ref": f"fixture:{uuid4()}",
                },
            )
            session.execute(text("ALTER TABLE usage_snapshots ENABLE TRIGGER USER"))
        session.refresh(current)
        service_end.ended(session, current, current.confirmed_term_id, cause, at)
        row = session.get(ServiceEndCycle, (sub.id, current.confirmed_term_id))
        assert row is not None
        return row


def _read(engine: Engine, sub: Subscription, state: str, minutes_ago: float = 5) -> None:
    """A recent provider read of the ended account."""
    at = datetime.now(UTC) - timedelta(minutes=minutes_ago)
    with Session(engine) as session, session.begin():
        session.add(
            ProviderObservation(
                subscription_id=sub.id,
                external_id=sub.provider_account_id,
                state=state,
                used_bytes=50 * GB,
                lifetime_bytes=50 * GB,
                limit_bytes=50 * GB,
                observed_traffic_at=at,
                expires_at=at - timedelta(hours=1) if state == "expired" else None,
                observed_at=at,
            )
        )


def _shift(engine: Engine, sub: Subscription, hours: float) -> None:
    """Move the cycle's end and grace `hours` into the past (time passing)."""
    with Session(engine) as session, session.begin():
        session.execute(
            update(ServiceEndCycle)
            .where(ServiceEndCycle.subscription_id == sub.id)
            .values(
                ended_at=ServiceEndCycle.ended_at - timedelta(hours=hours),
                grace_from=ServiceEndCycle.grace_from - timedelta(hours=hours),
            )
        )


def test_settings_validate_order_and_timing() -> None:
    config = renewal_settings.ServiceEndConfiguration()
    assert (config.retention_days, config.reminders, config.slots) == (
        7,
        [0, 72, 144],
        [0, 72, 144],
    )
    for bad in (
        {"reminders": [72, 0]},
        {"reminders": [0, 72, 168]},  # not before the removal on day 7
        {"reminders": [0, 1, 2, 3]},
        {"retention_days": 0},
        {"buy_button_text": "Flex" + "VPN"},
    ):
        with pytest.raises(ValidationError):
            renewal_settings.ServiceEndConfiguration(**bad)
    assert renewal_settings.ServiceEndConfiguration(reminders_enabled=False).slots == []
    # without automatic removal, reminders may come later
    assert renewal_settings.ServiceEndConfiguration(auto_delete_enabled=False, reminders=[0, 400])


def test_traffic_and_expiry_of_one_cycle_send_one_first_message(
    engine: Engine, phase2_owner: IssuedAdminSession
) -> None:
    sub = _service(engine, phase2_owner)
    _end(engine, sub, "traffic", 0.1)
    with Session(engine) as session, session.begin():
        current = session.get(Subscription, sub.id)
        assert current is not None
        # the same cycle ending again (or by expiry) adds nothing
        assert not service_end.ended(
            session, current, current.confirmed_term_id, "expiry", datetime.now(UTC)
        )
    assert len(_events(engine, "subscription.traffic_exhausted")) == 1
    assert _events(engine, "subscription.expired") == []


def test_reminders_are_sent_once_the_latest_due_only_and_never_stale(
    engine: Engine, phase2_owner: IssuedAdminSession
) -> None:
    sub = _service(engine, phase2_owner)
    _end(engine, sub, "expiry", 0.1)
    assert len(_events(engine, "subscription.expired")) == 1
    _shift(engine, sub, 73)  # day 3: the second message is due
    service_end.run(engine)
    service_end.run(engine)  # a second round (or worker) sends nothing again
    reminders = _events(engine, "subscription.service_end_reminder")
    assert [e.payload["slot"] for e in reminders] == [1]
    _shift(engine, sub, 26 + 72)  # the third was due a day ago: too late to be useful
    service_end.run(engine)
    assert len(_events(engine, "subscription.service_end_reminder")) == 1
    with Session(engine) as session:
        assert session.scalar(select(ServiceEndCycle.reminders_done)) == 3


def test_a_backlog_end_gets_no_old_notice_and_a_fresh_grace(
    engine: Engine, phase2_owner: IssuedAdminSession
) -> None:
    sub = _service(engine, phase2_owner)
    row = _end(engine, sub, "expiry", 24 * 40)  # ended long before the policy
    assert _events(engine, "subscription.expired") == []
    assert row.reminders_done == 1 and row.grace_from >= datetime.now(UTC) - timedelta(minutes=1)


def test_a_cancelled_cycle_drops_its_queued_first_message(
    engine: Engine, phase2_owner: IssuedAdminSession
) -> None:
    sub = _service(engine, phase2_owner)
    _end(engine, sub, "expiry", 0.1)
    [first] = _events(engine, "subscription.expired")
    with Session(engine) as session, session.begin():
        # cancelled (as run() does after a renewal) while the first message was still queued
        row = session.scalar(select(ServiceEndCycle))
        assert row is not None
        row.cancelled_at = func.clock_timestamp()
        row.cancel_reason = "renewed"
    with Session(engine) as session:
        claim = Claim(
            first.id,
            uuid4(),
            first.event_type,
            first.aggregate_type,
            first.aggregate_id,
            first.payload,
            1,
        )
        assert notifications.CUSTOMER_EVENTS[first.event_type](session, claim) is None


def test_removal_waits_for_a_fresh_provider_read_then_uses_the_deletion_path(
    engine: Engine, phase2_owner: IssuedAdminSession
) -> None:
    sub = _service(engine, phase2_owner)
    with Session(engine) as session, session.begin():
        session.add(
            ProviderPoll(
                subscription_id=sub.id, next_poll_at=datetime.now(UTC) + timedelta(hours=1)
            )
        )
    _end(engine, sub, "expiry", 0.1)
    _shift(engine, sub, 7 * 24 + 1)
    service_end.run(engine)
    with Session(engine) as session:
        assert session.get(ServiceRevocation, sub.id) is None  # no recent read: not yet
        poll = session.get(ProviderPoll, sub.id)
        assert poll is not None and poll.refresh_requested_at is not None
    _read(engine, sub, "expired")
    result = service_end.run(engine)
    assert result.removals == 1
    with Session(engine) as session:
        revocation = session.get(ServiceRevocation, sub.id)
        restriction = session.get(SubscriptionRestriction, sub.id)
        assert revocation is not None and revocation.automatic and revocation.status == "pending"
        assert restriction is not None and restriction.reason == "ENDED_REMOVED"
        assert session.get(Subscription, sub.id) is not None  # history stays
    assert len(_events(engine, "subscription.ended_removal")) == 1
    service_end.run(engine)
    assert len(_events(engine, "subscription.ended_removal")) == 1  # requested once
    # no «service deleted» notice for an automatic removal (the reminders said it)
    with Session(engine) as session:
        claim = Claim(uuid4(), uuid4(), "subscription.revoked", "subscription", sub.id, {}, 1)
        assert notifications.CUSTOMER_EVENTS["subscription.revoked"](session, claim) is None


def test_open_financial_work_or_a_valid_service_is_never_removed(
    engine: Engine, phase2_owner: IssuedAdminSession
) -> None:
    sub = _service(engine, phase2_owner)
    _end(engine, sub, "traffic", 0.1)
    _shift(engine, sub, 7 * 24 + 1)
    _read(engine, sub, "limited")
    with Session(engine) as session:
        assert service_end._blocked(session, session.get(Subscription, sub.id)) is None
    # traffic again (e.g. a provider-side top-up): the cycle is cancelled, nothing removed
    with Session(engine) as session, session.begin():
        session.execute(text("ALTER TABLE usage_snapshots DISABLE TRIGGER USER"))
        session.execute(
            text(
                "INSERT INTO usage_snapshots (id, subscription_id, remaining_bytes, used_bytes, "
                "observed_at, fresh_until, recorded_at, observation_ref) VALUES (:id, :sub, "
                ":left, 0, clock_timestamp(), clock_timestamp() + interval '2 minutes', "
                "clock_timestamp(), :ref)"
            ),
            {"id": uuid4(), "sub": sub.id, "left": 5 * GB, "ref": f"fixture:{uuid4()}"},
        )
        session.execute(text("ALTER TABLE usage_snapshots ENABLE TRIGGER USER"))
    result = service_end.run(engine)
    assert result.removals == 0 and result.cancelled == 1
    with Session(engine) as session:
        assert session.get(ServiceRevocation, sub.id) is None


def _block(engine: Engine, sub: Subscription, kind: str) -> None:
    with Session(engine) as session, session.begin():
        if kind == "admin_disabled":
            session.execute(text("ALTER TABLE subscriptions DISABLE TRIGGER USER"))
            session.execute(
                update(Subscription).where(Subscription.id == sub.id).values(state="disabled")
            )
            session.execute(text("ALTER TABLE subscriptions ENABLE TRIGGER USER"))
        elif kind == "refund_restriction":
            # fixture shortcut for a refund in progress (its guard wants the whole refund case)
            session.execute(text("ALTER TABLE subscription_restrictions DISABLE TRIGGER USER"))
            session.add(SubscriptionRestriction(subscription_id=sub.id, reason="REFUND_PENDING"))
            session.flush()
            session.execute(text("ALTER TABLE subscription_restrictions ENABLE TRIGGER USER"))
        elif kind == "uncertain_provider_operation":
            session.execute(text("ALTER TABLE provider_operations DISABLE TRIGGER USER"))
            session.execute(
                update(ProviderOperation)
                .where(ProviderOperation.subscription_id == sub.id)
                .values(status="uncertain", started_at=func.now(), completed_at=None)
            )
            session.execute(text("ALTER TABLE provider_operations ENABLE TRIGGER USER"))


@pytest.mark.parametrize(
    ("kind", "outcome"),
    [
        ("admin_disabled", "cancelled"),  # a disable is never an end: the cycle is dropped
        ("refund_restriction", "held"),
        ("uncertain_provider_operation", "held"),
        ("provider_still_valid", "held"),  # the provider does not confirm the end
    ],
)
def test_a_disable_an_open_operation_or_valid_rights_never_lead_to_removal(
    engine: Engine, phase2_owner: IssuedAdminSession, kind: str, outcome: str
) -> None:
    sub = _service(engine, phase2_owner)
    _end(engine, sub, "expiry", 0.1)
    _shift(engine, sub, 7 * 24 + 1)
    _read(engine, sub, "active" if kind == "provider_still_valid" else "expired")
    _block(engine, sub, kind)
    for _ in range(2):  # and again on the next round
        result = service_end.run(engine)
        assert result.removals == 0
    assert (result.cancelled, result.held) == ((0, 0) if outcome == "cancelled" else (0, 1))
    with Session(engine) as session:
        assert session.get(ServiceRevocation, sub.id) is None
        row = session.scalar(
            select(ServiceEndCycle).where(ServiceEndCycle.subscription_id == sub.id)
        )
        assert row is not None and row.removal_requested_at is None
        assert (row.cancelled_at is not None) is (outcome == "cancelled")
    assert _events(engine, "subscription.ended_removal") == []


def test_an_unresolved_sync_problem_holds_the_removal(
    engine: Engine, phase2_owner: IssuedAdminSession
) -> None:
    sub = _service(engine, phase2_owner)
    _end(engine, sub, "expiry", 0.1)
    _shift(engine, sub, 7 * 24 + 1)
    _read(engine, sub, "expired")
    with Session(engine) as session, session.begin():
        session.execute(text("ALTER TABLE subscriptions DISABLE TRIGGER USER"))
        session.execute(
            update(Subscription).where(Subscription.id == sub.id).values(sync_status="error")
        )
        session.execute(text("ALTER TABLE subscriptions ENABLE TRIGGER USER"))
    result = service_end.run(engine)
    assert result.removals == 0 and result.held == 1  # unresolved sync problem: kept


def test_the_buy_button_opens_the_plan_or_the_purchase_menu(
    engine, setup, data, bootstrap_config, fsm_storage, no_provider_io
):
    import asyncio

    from bot_harness import Harness
    from test_stage4a_checkout import PAYER, domain

    from flexvpn.telegram_bot.callbacks import pack_uuid

    bot_domain = domain(engine, bootstrap_config, setup)

    async def scenario() -> tuple[str, str]:
        h = Harness(engine, bot_domain)
        await h.press(PAYER, f"endbuy:{pack_uuid(data.product_id)}")
        on_sale = h.last_text()
        await h.press(PAYER, f"endbuy:{pack_uuid(uuid4())}")  # a plan no longer sold
        return on_sale, h.last_text()

    on_sale, gone = asyncio.run(scenario())
    assert "مبلغ" in on_sale  # the plan's purchase screen
    assert "خرید سرویس" in gone  # the purchase menu, never a broken path


@pytest.fixture
def settings_browser(engine, phase2_owner, monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from flexvpn.admin_auth import ADMIN_COOKIE
    from flexvpn.api import create_app

    storage = tmp_path / "private"
    storage.mkdir(mode=0o700)
    monkeypatch.setenv("FLEXVPN_ADMIN_SESSION_ORIGINS", '["https://admin.example.test"]')
    monkeypatch.setenv("FLEXVPN_PRIVATE_STORAGE_ROOT", str(storage))
    app = create_app(probe=lambda: {"database": True, "schema": True, "redis": True})
    with TestClient(app, base_url="https://api.example.test") as client:
        client.cookies.set(ADMIN_COOKIE, phase2_owner.credential.get_secret_value())
        yield client


def test_service_end_settings_api_rbac_validation_and_audit(engine, settings_browser):
    from test_admin_core import as_admin, key, make_admin

    from flexvpn.access import PermissionCode as P
    from flexvpn.models import AdminAuditLog

    url = "/admin/service-end-settings"
    reader, _ = make_admin(engine, [(P.SUBSCRIPTIONS_READ, "global")])
    loaded = as_admin(settings_browser, reader).get(url).json()
    assert loaded["settings"]["retention_days"] == 7 and loaded["templates"][1] == [
        "service_end_reminder"
    ]
    wanted = {
        "auto_delete_enabled": True,
        "retention_days": 10,
        "reminders_enabled": True,
        "reminders": [0, 120],
        "buy_button_text": "خرید دوباره",
    }
    assert settings_browser.post(url, headers=key(), json=wanted).status_code == 403
    manager, _ = make_admin(
        engine, [(P.SUBSCRIPTIONS_READ, "global"), (P.SUBSCRIPTIONS_MANAGE, "global")]
    )
    as_admin(settings_browser, manager)
    for invalid in ({**wanted, "reminders": [0, 240]}, {**wanted, "reminders": [5, 1]}):
        assert settings_browser.post(url, headers=key(), json=invalid).status_code == 422
    with Session(engine) as session:
        before = session.scalar(select(func.count()).select_from(AdminAuditLog))
    saved = settings_browser.post(url, headers=key(), json=wanted)
    assert saved.status_code == 200
    assert settings_browser.get(url).json()["settings"] == wanted
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(AdminAuditLog)) == before + 1
        assert service_end.config(session).retention_days == 10
