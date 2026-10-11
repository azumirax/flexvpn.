# ruff: noqa: F811
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_orders_wallet import data  # noqa: F401

from flexvpn import support
from flexvpn.access import PermissionCode, PermissionDenied
from flexvpn.audit import AuditAction
from flexvpn.customer_controls import set_block
from flexvpn.identity import VerifiedCustomerPrincipal, link_telegram_identity
from flexvpn.models import (
    Admin,
    AdminAuditLog,
    AdminRole,
    OutboxEvent,
    Role,
    RolePermission,
    StoredFile,
    SupportTicketEvent,
    SupportTicketMessage,
)
from flexvpn.storage import FileService, LocalPrivateStorage

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
PDF = b"%PDF-1.7\n" + b"0" * 64


def telegram_admin(session, telegram_id, permissions):
    identity = link_telegram_identity(session, telegram_id=telegram_id)
    role = Role(name=f"support-{uuid4()}")
    session.add(role)
    session.flush()
    admin = Admin(user_id=identity.user_id)
    session.add(admin)
    session.flush()
    session.add(AdminRole(admin_id=admin.id, role_id=role.id))
    session.add_all(RolePermission(role_id=role.id, permission_key=p.value) for p in permissions)
    session.flush()
    return VerifiedCustomerPrincipal(identity.user_id), admin.id


@pytest.fixture
def staff(engine):
    with Session(engine) as s, s.begin():
        manager = telegram_admin(
            s,
            5001,
            [PermissionCode.SUPPORT_TICKETS_READ, PermissionCode.SUPPORT_TICKETS_MANAGE],
        )
        reader = telegram_admin(s, 5002, [PermissionCode.SUPPORT_TICKETS_READ])
        outsider = telegram_admin(s, 5003, [PermissionCode.BROADCASTS_MANAGE])
    return manager, reader, outsider


@pytest.fixture
def files(engine, tmp_path: Path):
    root = tmp_path / "private"
    root.mkdir(mode=0o700)
    return FileService(engine, LocalPrivateStorage(root))


def new_ticket(engine, actor, body="مشکل اتصال", source=None, **kwargs):
    with Session(engine) as s, s.begin():
        ticket = support.create_ticket(
            s,
            actor,
            category="technical",
            body=body,
            source_key=source or f"tg:1:{uuid4().int % 10**9}",
            **kwargs,
        )
        return ticket.id, ticket.version, ticket.number


def outbox(engine, kind):
    with Session(engine) as s:
        return list(s.scalars(select(OutboxEvent).where(OutboxEvent.event_type == kind)))


def test_customer_ticket_lifecycle_and_notifications(engine, data, staff):
    (manager, _), _, _ = staff
    ticket_id, version, number = new_ticket(engine, data.actor)
    assert number >= 1001
    assert len(outbox(engine, "support.customer_message")) == 1
    # A second customer message while already waiting does not re-notify admins.
    with Session(engine) as s, s.begin():
        support.add_customer_message(
            s, data.actor, ticket_id, body="جزئیات بیشتر", source_key="tg:1:2"
        )
    assert len(outbox(engine, "support.customer_message")) == 1
    with Session(engine) as s, s.begin():
        ticket = support.admin_reply(
            s,
            manager,
            ticket_id,
            version,
            body="لطفاً برنامه را بروزرسانی کنید",
            source_key="tg:9:1",
        )
        assert ticket.awaiting == "customer" and ticket.assigned_admin_id is not None
        version = ticket.version
    assert len(outbox(engine, "support.admin_replied")) == 1
    with Session(engine) as s, s.begin():
        support.add_customer_message(s, data.actor, ticket_id, body="درست شد", source_key="tg:1:3")
    assert len(outbox(engine, "support.customer_message")) == 2
    with Session(engine) as s, s.begin():
        support.close_by_customer(s, data.actor, ticket_id)
        view = support.customer_ticket(s, data.actor, ticket_id)
        assert view.ticket.status == "closed" and view.can_reopen
        assert [m.author for m in view.messages] == ["customer", "customer", "admin", "customer"]
    with Session(engine) as s, s.begin():
        support.reopen_by_customer(s, data.actor, ticket_id)
    with Session(engine) as s:
        actions = list(
            s.scalars(
                select(SupportTicketEvent.action)
                .where(SupportTicketEvent.ticket_id == ticket_id)
                .order_by(SupportTicketEvent.created_at)
            )
        )
        assert actions[0] == "created" and actions[-2:] == ["closed", "reopened"]
        assert (
            s.scalar(
                select(func.count())
                .select_from(AdminAuditLog)
                .where(AdminAuditLog.action == AuditAction.TICKET_REPLIED.value)
            )
            == 1
        )


def test_duplicate_telegram_update_does_not_duplicate_message(engine, data):
    first = new_ticket(engine, data.actor, source="tg:1:77")
    second = new_ticket(engine, data.actor, source="tg:1:77")
    assert first[0] == second[0]
    with Session(engine) as s, s.begin():
        support.add_customer_message(s, data.actor, first[0], body="x", source_key="tg:1:78")
        support.add_customer_message(s, data.actor, first[0], body="x", source_key="tg:1:78")
        assert (
            s.scalar(
                select(func.count())
                .select_from(SupportTicketMessage)
                .where(SupportTicketMessage.ticket_id == first[0])
            )
            == 2
        )


def test_another_customer_cannot_see_or_act_on_ticket(engine, data, files):
    ticket_id, _, _ = new_ticket(engine, data.actor)
    with Session(engine) as s:
        with pytest.raises(LookupError):
            support.customer_ticket(s, data.recipient, ticket_id)
        assert support.customer_tickets(s, data.recipient) == []
    with Session(engine) as s, s.begin(), pytest.raises(LookupError):
        support.add_customer_message(s, data.recipient, ticket_id, body="hi", source_key="tg:2:1")
    with Session(engine) as s, s.begin(), pytest.raises(LookupError):
        support.close_by_customer(s, data.recipient, ticket_id)


def test_open_ticket_limit_and_blocked_customer(engine, data, phase2_owner):
    for _ in range(support.MAX_OPEN_TICKETS):
        new_ticket(engine, data.actor)
    with pytest.raises(PermissionError):
        new_ticket(engine, data.actor)
    with Session(engine) as s, s.begin():
        set_block(
            s,
            phase2_owner.principal,
            key="blk",
            user_id=data.recipient.user_id,
            blocked=True,
            reason="x",
        )
    with pytest.raises(PermissionError):
        new_ticket(engine, data.recipient)


def test_admin_permissions_are_rechecked_server_side(engine, data, staff):
    (manager, manager_id), (reader, _), (outsider, _) = staff
    ticket_id, version, _ = new_ticket(engine, data.actor)
    with Session(engine) as s:
        with pytest.raises(PermissionDenied):
            support.admin_queue(s, outsider, "waiting")
        with pytest.raises(PermissionDenied):
            support.admin_ticket(s, data.actor, ticket_id)
        view = support.admin_ticket(s, reader, ticket_id)
        assert not view.can_manage and view.customer.telegram_id == 111
        assert view.customer.wallet is None  # Financial context needs its own read grant.
        queue, _ = support.admin_queue(s, reader, "waiting")
        assert [item.id for item in queue] == [ticket_id]
    with Session(engine) as s, s.begin(), pytest.raises(PermissionDenied):
        support.admin_reply(s, reader, ticket_id, version, body="x", source_key="tg:8:1")
    with Session(engine) as s, s.begin(), pytest.raises(PermissionDenied):
        support.admin_close(s, outsider, ticket_id, version)
    with Session(engine) as s, s.begin():
        support.admin_assign(s, manager, ticket_id, version, manager_id)
    with Session(engine) as s:
        mine, _ = support.admin_queue(s, manager, "mine")
        assert [item.id for item in mine] == [ticket_id]


def test_stale_concurrent_admin_action_is_rejected(engine, data, staff):
    (manager, _), _, _ = staff
    ticket_id, version, _ = new_ticket(engine, data.actor)
    with Session(engine) as s, s.begin():
        support.admin_priority(s, manager, ticket_id, version, "high")
    # A second admin still looking at the old version cannot overwrite the change.
    with Session(engine) as s, s.begin(), pytest.raises(support.StaleTicket):
        support.admin_close(s, manager, ticket_id, version)
    with Session(engine) as s, s.begin(), pytest.raises(support.StaleTicket):
        support.admin_reply(s, manager, ticket_id, version, body="late", source_key="tg:9:9")
    with Session(engine) as s:
        view = support.admin_ticket(s, manager, ticket_id)
        assert view.ticket.status == "open" and view.ticket.priority == "high"
    with Session(engine) as s, s.begin():
        support.admin_close(s, manager, ticket_id, view.ticket.version)
    with Session(engine) as s, s.begin():
        support.admin_reopen(s, manager, ticket_id, view.ticket.version + 1)
    with Session(engine) as s:
        audited = set(
            s.scalars(select(AdminAuditLog.action).where(AdminAuditLog.target_id == ticket_id))
        )
        assert audited == {"ticket.priority_changed", "ticket.closed", "ticket.reopened"}
    assert len(outbox(engine, "support.ticket_closed")) == 1


def test_attachment_validation_privacy_and_access(engine, data, staff, files):
    (_, _), (reader, _), (outsider, _) = staff
    with pytest.raises(ValueError):
        support.store_attachment(files, b"GIF89a....", "x.gif")
    with pytest.raises(ValueError):
        support.store_attachment(files, b"", "empty.png")
    # Declared name and extension are display metadata; the type comes from content.
    file_id = support.store_attachment(files, PDF, "../../etc/receipt.png")
    meta = files.metadata(file_id)
    assert meta.content_type == "application/pdf" and meta.original_filename == "receipt.pdf"
    ticket_id, _, _ = new_ticket(engine, data.actor, body=None, attachment_id=file_id)
    with Session(engine) as s:
        message_id = s.scalar(
            select(SupportTicketMessage.id).where(SupportTicketMessage.ticket_id == ticket_id)
        )
        assert support.customer_attachment(s, data.actor, message_id).id == file_id
        assert support.admin_attachment(s, reader, message_id).id == file_id
        with pytest.raises(LookupError):
            support.customer_attachment(s, data.recipient, message_id)
        with pytest.raises(PermissionDenied):
            support.admin_attachment(s, outsider, message_id)
        assert s.get(StoredFile, file_id).status == "stored"
    # One stored file cannot be attached to a second message.
    with pytest.raises(ValueError):
        new_ticket(engine, data.recipient, body="x", attachment_id=file_id)


def test_ticket_history_is_append_only(engine, data):
    ticket_id, _, _ = new_ticket(engine, data.actor)
    with Session(engine) as s, s.begin(), pytest.raises(DBAPIError):
        s.execute(
            SupportTicketMessage.__table__.update()
            .where(SupportTicketMessage.ticket_id == ticket_id)
            .values(body="changed")
        )
    with Session(engine) as s, s.begin(), pytest.raises(DBAPIError):
        s.execute(
            SupportTicketEvent.__table__.delete().where(SupportTicketEvent.ticket_id == ticket_id)
        )


def test_reopen_window_and_admin_assignee_must_have_access(engine, data, staff):
    (manager, _), _, (_, outsider_id) = staff
    ticket_id, version, _ = new_ticket(engine, data.actor)
    with Session(engine) as s, s.begin(), pytest.raises(ValueError):
        support.admin_assign(s, manager, ticket_id, version, outsider_id)
    with Session(engine) as s, s.begin():
        support.close_by_customer(s, data.actor, ticket_id)
        s.execute(
            support.SupportTicket.__table__.update()
            .where(support.SupportTicket.id == ticket_id)
            .values(closed_at=func.now() - support.REOPEN_WINDOW - support.timedelta(minutes=1))
        )
    with Session(engine) as s, s.begin(), pytest.raises(ValueError):
        support.reopen_by_customer(s, data.actor, ticket_id)


def test_notification_template_admin_api_and_unchanged_public_surface(
    engine, phase2_owner, phase2_browser
):
    from public_surface_contract import REVIEWED_NON_ADMIN_OPERATIONS, non_admin_operations

    catalog = phase2_browser.get("/admin/customer-controls/notification-templates")
    assert catalog.status_code == 200
    body = catalog.json()
    assert body["overrides"] == {}
    assert "percent" in body["catalog"]["traffic_warning"]["variables"]
    assert body["catalog"]["payment_confirmed"]["mandatory"] is True
    headers = {
        "Origin": "https://admin.example.test",
        "X-FlexVPN-CSRF": "1",
        "Idempotency-Key": "templates",
    }
    url = "/admin/customer-controls/notifications"
    payload = {"templates": {"traffic_warning": {"text": "{percent} — {service}"}}}
    assert phase2_browser.post(url, json=payload).status_code == 403  # CSRF still required.
    assert phase2_browser.post(url, json=payload, headers=headers).status_code == 200
    bad = {"templates": {"traffic_warning": {"text": "{token}"}}}
    assert (
        phase2_browser.post(url, json=bad, headers={**headers, "Idempotency-Key": "b"}).status_code
        == 422
    )
    after = phase2_browser.get("/admin/customer-controls/notification-templates").json()
    assert after["overrides"]["traffic_warning"]["text"] == "{percent} — {service}"
    paths = phase2_browser.get("/openapi.json").json()["paths"]
    assert non_admin_operations(paths) == REVIEWED_NON_ADMIN_OPERATIONS
    # Phase 5-B2B adds Admin Web ticket endpoints only; customers still have no HTTP ticket path.
    assert not any(
        ("ticket" in path and not path.startswith("/admin/")) or "broadcast-media" in path
        for path in paths
    )
    assert all(
        path.startswith(("/admin/support/", "/admin/customer-controls/notification-templates"))
        for path in paths
        if "ticket" in path
    )


def test_ticket_customer_context_requires_each_section_read_grant(engine, data):
    """Q-B1: ticket access alone never reveals orders, services or wallet in the bot context."""
    from test_orders_wallet import make_order

    from flexvpn.access import Scope
    from flexvpn.models import CustomerAssignment

    ticket_id, _, _ = new_ticket(engine, data.actor)
    read = PermissionCode.SUPPORT_TICKETS_READ
    with Session(engine) as s, s.begin():
        make_order(s, data)
        support_only = telegram_admin(s, 5101, [read])
        finance = telegram_admin(
            s,
            5102,
            [read, PermissionCode.ORDERS_READ, PermissionCode.WALLET_ADMIN_READ],
        )
        scoped = telegram_admin(s, 5103, [read])
        role_id = s.scalar(select(AdminRole.role_id).where(AdminRole.admin_id == scoped[1]))
        s.add(
            RolePermission(
                role_id=role_id,
                permission_key=PermissionCode.SUBSCRIPTIONS_READ.value,
                scope=Scope.OWN,
            )
        )
    with Session(engine) as s:
        plain = support.admin_ticket(s, support_only[0], ticket_id).customer
        assert (plain.services, plain.orders, plain.wallet) == (None, None, None)
        assert plain.telegram_id == 111  # minimal identity for support work survives
        full = support.admin_ticket(s, finance[0], ticket_id).customer
        assert [row[2] for row in full.orders or []] == [500_001]
        assert full.wallet == (0, 0) and full.services is None
        # An OWN subscriptions grant covers only assigned customers.
        assert support.admin_ticket(s, scoped[0], ticket_id).customer.services is None
    with Session(engine) as s, s.begin():
        s.add(
            CustomerAssignment(
                user_id=data.actor.user_id, admin_id=scoped[1], assigned_by_admin_id=scoped[1]
            )
        )
    with Session(engine) as s:
        assert support.admin_ticket(s, scoped[0], ticket_id).customer.services == []
    with Session(engine) as s, s.begin():
        s.execute(
            RolePermission.__table__.delete().where(
                RolePermission.permission_key == PermissionCode.ORDERS_READ.value,
                RolePermission.role_id.in_(
                    select(AdminRole.role_id).where(AdminRole.admin_id == finance[1])
                ),
            )
        )
    with Session(engine) as s:
        revoked = support.admin_ticket(s, finance[0], ticket_id).customer
        assert revoked.orders is None and revoked.wallet == (0, 0)
