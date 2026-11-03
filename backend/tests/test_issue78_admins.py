"""Issue #78 R11 (spec §6.4): remove an admin logically; re-adding grants only new roles."""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_admin_core import CSRF, as_admin, assign, customer, make_admin

from flexvpn import admin_directory as directory
from flexvpn.access import PermissionCode as P
from flexvpn.admin_directory import ManagementError, Stale
from flexvpn.admin_sessions import AuthenticationRequired, authenticate_admin_session
from flexvpn.api import create_app
from flexvpn.models import (
    Admin,
    AdminAuditLog,
    AdminRole,
    CustomerAssignment,
    SupportTicket,
    SupportTicketEvent,
    TelegramIdentity,
)

pytestmark = pytest.mark.integration


def refused(code, call, *args, **kwargs):
    with pytest.raises(ManagementError) as error:
        call(*args, **kwargs)
    assert error.value.code == code


def remove(session, actor, admin_id, expected="archive"):
    return directory.remove_admin(
        session, actor, admin_id, expected_outcome=expected, reason="Left the team"
    )


def test_removal_revokes_access_releases_customers_and_tickets(engine, phase2_owner):
    owner = phase2_owner.principal
    staff, role_id = make_admin(engine, [(P.USERS_READ, "own"), (P.SUPPORT_TICKETS_READ, "global")])
    staff_id = staff.principal.admin_id
    buyer = customer(engine, 7001)
    assign(engine, buyer, staff_id)
    with Session(engine) as s, s.begin():
        ticket = SupportTicket(user_id=buyer, category="other", assigned_admin_id=staff_id)
        closed = SupportTicket(
            user_id=buyer,
            category="other",
            assigned_admin_id=staff_id,
            status="closed",
            closed_at=func.clock_timestamp(),
            closed_by="admin",
        )
        s.add_all([ticket, closed])
        s.flush()
        ticket_id, closed_id = ticket.id, closed.id
    with Session(engine) as s, s.begin():
        plan = directory.admin_removal_plan(s, owner, staff_id)
        assert plan.outcome == "archive" and plan.blocker is None
        assert plan.counts == {"roles": 1, "customers": 1, "open_tickets": 1, "sessions": 1}
        assert set(plan.effects) == {"access_revoked", "customers_released", "tickets_released"}
        with pytest.raises(ValueError), s.begin_nested():
            remove(s, owner, staff_id, expected="delete")
        assert remove(s, owner, staff_id) == "archived"
    with Session(engine) as s:
        admin = s.get(Admin, staff_id)
        assert admin.is_active is False and admin.removed_at is not None
        assert s.scalar(select(AdminRole.role_id).where(AdminRole.admin_id == staff_id)) is None
        assert s.get(CustomerAssignment, buyer) is None
        assert s.get(SupportTicket, ticket_id).assigned_admin_id is None
        # A closed ticket keeps its history.
        assert s.get(SupportTicket, closed_id).assigned_admin_id == staff_id
        assert (
            s.scalar(
                select(SupportTicketEvent.action).where(SupportTicketEvent.ticket_id == ticket_id)
            )
            == "unassigned"
        )
        actions = set(
            s.scalars(select(AdminAuditLog.action).where(AdminAuditLog.target_id == staff_id))
        )
        assert "admin.removed" in actions
        assert s.scalar(
            select(AdminAuditLog.id).where(
                AdminAuditLog.action == "customer.assigned", AdminAuditLog.target_id == buyer
            )
        )
        # The role stays (unassigned now) and the admin's sessions fail at once.
        assert role_id
    with Session(engine) as s, pytest.raises(AuthenticationRequired):
        authenticate_admin_session(s, staff.credential.get_secret_value())
    with Session(engine) as s, s.begin():
        refused("admin_removed", directory.set_admin_active, s, owner, staff_id, active=True)
        refused(
            "admin_removed",
            directory.set_admin_roles,
            s,
            owner,
            staff_id,
            directory.AdminRolesUpdate(role_ids=[role_id], expected_role_ids=[]),
        )
        refused("already_archived", remove, s, owner, staff_id)
        assert directory.admin_removal_plan(s, owner, staff_id).blocker == "already_archived"
    # The database keeps a removed admin inactive.
    with pytest.raises(DBAPIError, match="ck_admin_removed"), engine.begin() as c:
        c.execute(text("UPDATE admins SET is_active = true WHERE id = :id"), {"id": staff_id})


def test_owner_self_and_stronger_admins_are_protected(engine, phase2_owner):
    owner = phase2_owner.principal
    manager, _ = make_admin(engine, [(P.ADMINS_MANAGE, "global"), (P.USERS_READ, "global")])
    stronger, _ = make_admin(engine, [(P.AUDIT_READ, "global")])
    with Session(engine) as s, s.begin():
        owner_id = owner.admin_id
        assert directory.admin_removal_plan(s, manager.principal, owner_id).blocker == (
            "owner_protected"
        )
        refused("owner_protected", remove, s, manager.principal, owner_id)
        me = manager.principal.admin_id
        assert directory.admin_removal_plan(s, manager.principal, me).blocker == "self_change"
        refused("self_change", remove, s, manager.principal, me)
        target = stronger.principal.admin_id
        assert directory.admin_removal_plan(s, manager.principal, target).blocker == (
            "exceeds_authority"
        )
        refused("exceeds_authority", remove, s, manager.principal, target)


def test_re_adding_a_removed_admin_grants_only_new_roles(engine, phase2_owner):
    owner = phase2_owner.principal
    staff, old_role = make_admin(engine, [(P.USERS_READ, "global")], telegram_id=7002)
    _, new_role = make_admin(engine, [(P.AUDIT_READ, "global")])
    staff_id = staff.principal.admin_id
    with Session(engine) as s, s.begin():
        remove(s, owner, staff_id)
    with Session(engine) as s, s.begin():
        identity = directory.resolve_identity(s, owner, 7002)
        assert identity.admin_id == staff_id and identity.admin_removed
        user_id = s.scalar(
            select(TelegramIdentity.user_id).where(TelegramIdentity.telegram_id == 7002)
        )
        # The new role is held by another admin; take it off them so it can be granted.
        again = directory.create_admin(
            s, owner, directory.AdminCreate(telegram_id=7002, user_id=user_id, role_ids=[new_role])
        )
        assert again == staff_id
        admin = s.get(Admin, staff_id)
        assert admin.is_active and admin.removed_at is None
        roles = set(s.scalars(select(AdminRole.role_id).where(AdminRole.admin_id == staff_id)))
        assert roles == {new_role} and old_role not in roles
        assert s.scalar(
            select(AdminAuditLog.id).where(
                AdminAuditLog.action == "admin.restored", AdminAuditLog.target_id == staff_id
            )
        )
        # An active admin is still refused as a duplicate.
        refused(
            "already_admin",
            directory.create_admin,
            s,
            owner,
            directory.AdminCreate(telegram_id=7002, user_id=user_id, role_ids=[]),
        )


def test_admin_removal_api_contract(engine, phase2_owner, monkeypatch):
    monkeypatch.setenv("FLEXVPN_ADMIN_SESSION_ORIGINS", '["https://admin.example.test"]')
    staff, _ = make_admin(engine, [(P.USERS_READ, "global")], telegram_id=7003)
    reader, _ = make_admin(engine, [(P.ADMINS_READ, "global")])
    staff_id = staff.principal.admin_id
    with TestClient(create_app(), base_url="https://api.example.test") as client:
        as_admin(client, phase2_owner)
        plan = client.get(f"/admin/admins/{staff_id}/removal").json()
        assert plan["outcome"] == "archive" and plan["counts"]["roles"] == 1
        body = {"expected_outcome": "archive", "reason": "Left"}
        headers = {**CSRF, "Idempotency-Key": "remove-admin-1"}
        first = client.post(f"/admin/admins/{staff_id}/remove", json=body, headers=headers)
        assert first.status_code == 200 and first.json()["outcome"] == "archived"
        assert client.post(
            f"/admin/admins/{staff_id}/remove", json=body, headers=headers
        ).json() == (first.json())
        ids = [item["id"] for item in client.get("/admin/admins").json()["items"]]
        assert str(staff_id) not in ids
        removed = client.get("/admin/admins?state=removed").json()["items"]
        assert [item["id"] for item in removed] == [str(staff_id)]
        assert client.get(f"/admin/admins/{staff_id}").json()["removed_at"] is not None
        blocked = client.post(
            f"/admin/admins/{staff_id}/active", json={"active": True}, headers=CSRF
        )
        assert blocked.status_code == 409 and blocked.json()["detail"] == "admin_removed"
        assert client.get(f"/admin/admins/{uuid4()}/removal").status_code == 404
        as_admin(client, reader)
        assert client.get(f"/admin/admins/{staff_id}/removal").status_code == 403
        assert (
            client.post(
                f"/admin/admins/{staff_id}/remove",
                json=body,
                headers={**CSRF, "Idempotency-Key": "remove-admin-2"},
            ).status_code
            == 403
        )


def test_stale_outcome_is_refused(engine, phase2_owner):
    staff, _ = make_admin(engine, [(P.USERS_READ, "global")])
    with Session(engine) as s, s.begin(), pytest.raises(ValueError):
        remove(s, phase2_owner.principal, staff.principal.admin_id, expected="delete")
    assert Stale
