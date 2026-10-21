# ruff: noqa: F811
"""Admin CRUD audit G3: an admin can stop a broadcast; sent messages and history stay."""

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_orders_wallet import data  # noqa: F401
from test_phase4b_notifications import FakeSender, drain, run
from test_telegram_admin_quick import tg_admin

from flexvpn import customer_controls
from flexvpn.access import PermissionCode as P
from flexvpn.access import PermissionDenied
from flexvpn.admin_directory import ManagementError
from flexvpn.models import AdminAuditLog, BroadcastJob, NotificationDelivery


def broadcast(engine, actor, key):
    with Session(engine) as s, s.begin():
        return customer_controls.create_broadcast(
            s, actor, key=key, audience="all", message="اطلاعیهٔ آزمایشی"
        )


def stop(engine, actor, job_id, key):
    with Session(engine) as s, s.begin():
        return customer_controls.stop_broadcast(s, actor, job_id, key=key)


def progress(engine, actor, job_id):
    with Session(engine) as s, s.begin():
        return customer_controls.broadcast_progress(s, actor, job_id)


def test_stopped_broadcast_sends_nothing_more_and_keeps_history(engine, data, phase2_owner):
    admin = phase2_owner.principal
    drain(engine)
    before_expansion = broadcast(engine, admin, "before")
    assert stop(engine, admin, before_expansion, "stop-before") == before_expansion
    # Recipients already queued, then stopped before the delivery worker ran.
    queued = broadcast(engine, admin, "queued")
    with Session(engine) as s, s.begin():
        customer_controls.expand_broadcast(s, queued)
    stop(engine, admin, queued, "stop-queued")
    sender = FakeSender()
    for _ in range(4):
        run(engine, sender)
    assert sender.sent == []
    first, second = progress(engine, admin, before_expansion), progress(engine, admin, queued)
    assert first.stopped_at and first.queued == 0 and first.sent == 0
    assert second.stopped_at and second.queued > 0 and second.sent == 0
    assert second.skipped == second.queued and second.pending == 0
    with Session(engine) as s:
        assert (
            s.scalar(
                select(func.count())
                .select_from(NotificationDelivery)
                .where(NotificationDelivery.broadcast_id == queued)
            )
            == second.queued
        )
        audits = s.scalar(
            select(func.count())
            .select_from(AdminAuditLog)
            .where(AdminAuditLog.action == "broadcast.stopped")
        )
        assert audits == 2


def test_stop_is_idempotent_reported_once_and_permission_bound(engine, data, phase2_owner):
    admin = phase2_owner.principal
    job_id = broadcast(engine, admin, "job")
    assert stop(engine, admin, job_id, "same") == job_id
    assert stop(engine, admin, job_id, "same") == job_id  # double click replays
    with pytest.raises(ManagementError, match="already_stopped"):
        stop(engine, admin, job_id, "other")
    viewer, *_ = tg_admin(engine, 300_050, [(P.SUPPORT_TICKETS_READ, "global")])
    other = broadcast(engine, admin, "other-job")
    with pytest.raises(PermissionDenied):
        stop(engine, viewer, other, "denied")
    with Session(engine) as s:
        assert s.get(BroadcastJob, other).stopped_at is None
        assert s.get(BroadcastJob, job_id).stopped_by_admin_id is not None
