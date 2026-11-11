# ruff: noqa: F811
"""Phase 5-B2B: Admin Web support inbox, broadcasts, notification Studio and settings."""

import base64
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session
from test_admin_core import as_admin, key, make_admin
from test_auto_renew_alerts import active, notices  # noqa: F401
from test_orders_wallet import data  # noqa: F401
from test_refunds import observe

from flexvpn import customer_controls, notifications, subscription_alerts, support
from flexvpn.access import PermissionCode as P
from flexvpn.admin_auth import ADMIN_COOKIE
from flexvpn.audit import AuditAction
from flexvpn.identity import VerifiedCustomerPrincipal, link_telegram_identity
from flexvpn.models import (
    Admin,
    AdminAuditLog,
    AdminSession,
    BroadcastJob,
    NotificationDelivery,
    OutboxEvent,
    StoredFile,
    Subscription,
    SubscriptionTerm,
    SupportTicket,
    SupportTicketMessage,
)
from flexvpn.notification_templates import TEMPLATES
from flexvpn.storage import FileService, LocalPrivateStorage

pytestmark = pytest.mark.integration

PNG = b"\x89PNG\r\n\x1a\n" + b"\x01" * 64
PDF = b"%PDF-1.7\n" + b"0" * 64


@pytest.fixture
def browser(engine, phase2_owner, monkeypatch, tmp_path):
    from flexvpn.api import create_app

    storage = tmp_path / "private"
    storage.mkdir(mode=0o700)
    monkeypatch.setenv("FLEXVPN_ADMIN_SESSION_ORIGINS", '["https://admin.example.test"]')
    monkeypatch.setenv("FLEXVPN_PRIVATE_STORAGE_ROOT", str(storage))
    app = create_app(probe=lambda: {"database": True, "schema": True, "redis": True})
    with TestClient(app, base_url="https://api.example.test") as client:
        client.cookies.set(ADMIN_COOKIE, phase2_owner.credential.get_secret_value())
        client.storage = storage  # type: ignore[attr-defined]
        yield client


def customer(engine, telegram_id: int, username: str | None = None) -> VerifiedCustomerPrincipal:
    with Session(engine) as s, s.begin():
        identity = link_telegram_identity(s, telegram_id=telegram_id, username=username)
        return VerifiedCustomerPrincipal(identity.user_id)


def ticket(engine, actor, body="مشکل اتصال", category="technical", attachment_id=None):
    with Session(engine) as s, s.begin():
        row = support.create_ticket(
            s,
            actor,
            category=category,
            body=body,
            attachment_id=attachment_id,
            source_key=f"tg:1:{uuid4().int % 10**12}",
        )
        return row.id, row.number


def say(engine, actor, ticket_id, body="پیام", attachment_id=None):
    with Session(engine) as s, s.begin():
        support.add_customer_message(
            s,
            actor,
            ticket_id,
            body=body,
            attachment_id=attachment_id,
            source_key=f"tg:1:{uuid4().int % 10**12}",
        )


def version(engine, ticket_id) -> int:
    with Session(engine) as s:
        return s.get(SupportTicket, ticket_id).version


def count(engine, model, *where) -> int:
    with Session(engine) as s:
        return s.scalar(select(func.count()).select_from(model).where(*where)) or 0


def staff(engine):
    manager, _ = make_admin(
        engine, [(P.SUPPORT_TICKETS_READ, "global"), (P.SUPPORT_TICKETS_MANAGE, "global")]
    )
    reader, _ = make_admin(engine, [(P.SUPPORT_TICKETS_READ, "global")])
    return manager, reader


# ------------------------------------------------------------------ support inbox


def test_support_reads_require_session_permission_and_mutations_require_manage(engine, browser):
    alice = customer(engine, 7_100_001, "alice_b2b")
    ticket_id, _ = ticket(engine, alice)
    browser.cookies.clear()
    assert browser.get("/admin/support/tickets").status_code == 401
    nobody, _ = make_admin(engine, [(P.USERS_READ, "global"), (P.BROADCASTS_MANAGE, "global")])
    for path in (
        "/admin/support/summary",
        "/admin/support/tickets",
        f"/admin/support/tickets/{ticket_id}",
    ):
        assert as_admin(browser, nobody).get(path).status_code == 403, path
    manager, reader = staff(engine)
    assert as_admin(browser, reader).get(f"/admin/support/tickets/{ticket_id}").status_code == 200
    detail = browser.get(f"/admin/support/tickets/{ticket_id}").json()
    assert detail["can_manage"] is False
    for action, body in (
        ("reply", {"expected_version": 1, "body": "سلام"}),
        ("assign", {"expected_version": 1, "assignee_admin_id": None}),
        ("priority", {"expected_version": 1, "priority": "high"}),
        ("close", {"expected_version": 1}),
        ("reopen", {"expected_version": 1}),
    ):
        response = browser.post(
            f"/admin/support/tickets/{ticket_id}/{action}", headers=key(), json=body
        )
        assert response.status_code == 403, action
    assert browser.get("/admin/support/assignees").status_code == 403
    # CSRF/Origin is still enforced for an authorized manager.
    as_admin(browser, manager)
    no_csrf = browser.post(
        f"/admin/support/tickets/{ticket_id}/reply",
        headers={"Idempotency-Key": str(uuid4())},
        json={"expected_version": 1, "body": "x"},
    )
    assert no_csrf.status_code == 403
    assert count(engine, SupportTicketMessage, SupportTicketMessage.author_kind == "admin") == 0


def test_queues_filters_search_pagination_and_summary(engine, browser):
    manager, reader = staff(engine)
    alice = customer(engine, 7_100_011, "alice_q")
    bob = customer(engine, 7_100_012, "bob_q")
    carol = customer(engine, 7_100_013)
    a1, a1_number = ticket(engine, alice, category="payment")
    a2, _ = ticket(engine, alice)
    b1, _ = ticket(engine, bob, category="service")
    c1, _ = ticket(engine, carol)
    as_admin(browser, manager)
    # Manager takes a1 by replying (auto-assign), assigns b1 to the reader, closes c1.
    assert (
        browser.post(
            f"/admin/support/tickets/{a1}/reply",
            headers=key(),
            json={"expected_version": version(engine, a1), "body": "بررسی می‌کنم"},
        ).status_code
        == 200
    )
    reader_id = reader.principal.admin_id
    assert (
        browser.post(
            f"/admin/support/tickets/{b1}/assign",
            headers=key(),
            json={"expected_version": version(engine, b1), "assignee_admin_id": str(reader_id)},
        ).status_code
        == 200
    )
    assert (
        browser.post(
            f"/admin/support/tickets/{b1}/priority",
            headers=key(),
            json={"expected_version": version(engine, b1), "priority": "high"},
        ).status_code
        == 200
    )
    assert (
        browser.post(
            f"/admin/support/tickets/{c1}/close",
            headers=key(),
            json={"expected_version": version(engine, c1)},
        ).status_code
        == 200
    )

    def ids(queue, **params):
        response = browser.get("/admin/support/tickets", params={"queue": queue, **params})
        assert response.status_code == 200, response.text
        return [item["id"] for item in response.json()["items"]], response.json()["total"]

    assert ids("waiting") == ([str(b1), str(a2)], 2)  # high priority first, a1 awaits customer
    assert ids("mine") == ([str(a1)], 1)
    assert set(ids("unassigned")[0]) == {str(a2)}
    assert ids("open")[1] == 3 and ids("open")[0][0] == str(b1)
    assert ids("closed") == ([str(c1)], 1)
    assert ids("all")[1] == 4
    assert ids("open", category="payment") == ([str(a1)], 1)
    assert ids("open", priority="high") == ([str(b1)], 1)
    # Exact searches only: ticket number, Telegram ID, username; free text never scans bodies.
    assert ids("all", search=f"#{a1_number}")[0] == [str(a1)]
    assert set(ids("all", search="7100011")[0]) == {str(a1), str(a2)}
    assert set(ids("all", search="@ALICE_Q")[0]) == {str(a1), str(a2)}
    assert ids("all", search="مشکل") == ([], 0)
    assert set(ids("all", user_id=str(alice.user_id))[0]) == {str(a1), str(a2)}
    # Bounded pagination never overlaps.
    first = browser.get("/admin/support/tickets", params={"queue": "all", "page_size": 3}).json()
    second = browser.get(
        "/admin/support/tickets", params={"queue": "all", "page_size": 3, "page": 2}
    ).json()
    assert first["total"] == 4 and len(first["items"]) == 3 and len(second["items"]) == 1
    assert not {i["id"] for i in first["items"]} & {i["id"] for i in second["items"]}
    assert browser.get("/admin/support/tickets", params={"page_size": 51}).status_code == 422
    assert browser.get("/admin/support/tickets", params={"queue": "everything"}).status_code == 422
    item = next(i for i in first["items"] if i["id"] == str(a1))
    assert item["customer"]["username"] == "alice_q" and item["assignee"]["id"] == str(
        manager.principal.admin_id
    )
    assert item["preview"] == {
        "author": "admin",
        "text": "بررسی می‌کنم",
        "has_attachment": False,
        "created_at": item["preview"]["created_at"],
    }
    summary = browser.get("/admin/support/summary").json()
    assert summary["waiting"]["count"] == 2 and summary["waiting_high"] == 1
    assert summary["unassigned"]["count"] == 1 and summary["open"]["count"] == 3
    assert summary["mine"]["count"] == 1 and summary["mine_waiting"]["count"] == 0
    assert summary["closed"] == 1 and summary["waiting"]["oldest_at"] is not None
    # «Mine» is per admin.
    assert (
        as_admin(browser, reader)
        .get("/admin/support/tickets", params={"queue": "mine"})
        .json()["total"]
        == 1
    )


def test_full_history_paging_reply_idempotency_and_stale_versions(engine, browser):
    manager, _ = staff(engine)
    alice = customer(engine, 7_100_021)
    ticket_id, _ = ticket(engine, alice, body="پیام 0")
    for index in range(1, 35):
        say(engine, alice, ticket_id, body=f"پیام {index}")
    as_admin(browser, manager)
    url = f"/admin/support/tickets/{ticket_id}/messages"
    newest = browser.get(url).json()
    assert len(newest["items"]) == 30 and newest["has_more"] is True
    older = browser.get(url, params={"before": newest["items"][0]["id"]}).json()
    assert older["has_more"] is False
    bodies = [m["body"] for m in older["items"] + newest["items"]]
    assert bodies == [f"پیام {i}" for i in range(35)]  # complete, chronological, no duplicates
    # An anchor from another ticket is rejected rather than leaking that ticket's position.
    other_id, _ = ticket(engine, customer(engine, 7_100_022))
    other_first = browser.get(f"/admin/support/tickets/{other_id}/messages").json()["items"][0][
        "id"
    ]
    assert browser.get(url, params={"before": other_first}).status_code == 404

    current = version(engine, ticket_id)
    reply_key = key()
    body = {"expected_version": current, "body": "  لطفاً برنامه را به‌روز کنید  "}
    first = browser.post(f"/admin/support/tickets/{ticket_id}/reply", headers=reply_key, json=body)
    assert first.status_code == 200, first.text
    state = first.json()
    assert state["version"] == current + 1 and state["awaiting"] == "customer"
    assert state["assignee"]["id"] == str(manager.principal.admin_id)
    # Identical retry (lost response) replays; never a second message, audit or notification.
    again = browser.post(f"/admin/support/tickets/{ticket_id}/reply", headers=reply_key, json=body)
    assert again.status_code == 200 and again.json()["message_id"] == state["message_id"]
    assert count(engine, SupportTicketMessage, SupportTicketMessage.author_kind == "admin") == 1
    assert (
        count(engine, AdminAuditLog, AdminAuditLog.action == AuditAction.TICKET_REPLIED.value) == 1
    )
    assert count(engine, OutboxEvent, OutboxEvent.event_type == "support.admin_replied") == 1
    reused = browser.post(
        f"/admin/support/tickets/{ticket_id}/reply",
        headers=reply_key,
        json={**body, "body": "دیگر"},
    )
    assert reused.status_code == 409 and reused.json()["detail"] == "idempotency_conflict"
    # A stale screen cannot reply over a newer state.
    stale = browser.post(f"/admin/support/tickets/{ticket_id}/reply", headers=key(), json=body)
    assert stale.status_code == 409 and stale.json()["detail"] == "stale"
    latest = browser.get(url).json()["items"]
    assert latest[-1]["author"] == "admin" and latest[-1]["body"] == "لطفاً برنامه را به‌روز کنید"
    assert latest[-1]["admin"]["id"] == str(manager.principal.admin_id)
    assert [m["id"] for m in latest].count(state["message_id"]) == 1
    detail = browser.get(f"/admin/support/tickets/{ticket_id}").json()
    assert detail["message_count"] == 36
    assert [e["action"] for e in detail["events"]][-2:] == ["assigned", "admin_replied"]


def test_concurrent_admins_on_one_version_apply_once(engine, browser, phase2_owner):
    manager, _ = staff(engine)
    other, _ = staff(engine)
    ticket_id, _ = ticket(engine, customer(engine, 7_100_031))
    current = version(engine, ticket_id)
    from flexvpn.api import create_app

    def act(issued):
        with TestClient(create_app(), base_url="https://api.example.test") as client:
            client.cookies.set(ADMIN_COOKIE, issued.credential.get_secret_value())
            return client.post(
                f"/admin/support/tickets/{ticket_id}/close",
                headers=key(),
                json={"expected_version": current},
            ).status_code

    with ThreadPoolExecutor(2) as pool:
        results = sorted(pool.map(act, [manager, other]))
    assert results == [200, 409]
    assert (
        count(engine, AdminAuditLog, AdminAuditLog.action == AuditAction.TICKET_CLOSED.value) == 1
    )
    assert count(engine, OutboxEvent, OutboxEvent.event_type == "support.ticket_closed") == 1


def test_assignment_priority_close_reopen_rules(engine, browser):
    manager, reader = staff(engine)
    outsider, _ = make_admin(engine, [(P.BROADCASTS_MANAGE, "global")])
    ticket_id, _ = ticket(engine, customer(engine, 7_100_041))
    as_admin(browser, manager)
    post = lambda action, **body: browser.post(  # noqa: E731
        f"/admin/support/tickets/{ticket_id}/{action}",
        headers=key(),
        json={"expected_version": version(engine, ticket_id), **body},
    )
    people = browser.get("/admin/support/assignees").json()
    assert {p["id"] for p in people} >= {
        str(manager.principal.admin_id),
        str(reader.principal.admin_id),
    }
    assert str(outsider.principal.admin_id) not in {p["id"] for p in people}
    assert next(p for p in people if p["id"] == str(manager.principal.admin_id))["is_self"] is True
    bad = post("assign", assignee_admin_id=str(outsider.principal.admin_id))
    assert bad.status_code == 409 and bad.json()["detail"] == "assignee_unavailable"
    assert post("assign", assignee_admin_id=str(reader.principal.admin_id)).json()["assignee"][
        "id"
    ] == str(reader.principal.admin_id)
    assert post("priority", priority="high").json()["priority"] == "high"
    assert post("priority", priority="urgent").status_code == 422
    closed = post("close")
    assert closed.json()["status"] == "closed"
    late = post("reply", body="بعد از بستن")
    assert late.status_code == 409 and late.json()["detail"] == "ticket_closed"
    reopened = post("reopen").json()
    assert reopened["status"] == "open" and reopened["awaiting"] == "admin"
    assert post("assign", assignee_admin_id=None).json()["assignee"] is None
    detail = browser.get(f"/admin/support/tickets/{ticket_id}").json()
    assert [e["action"] for e in detail["events"]] == [
        "created",
        "assigned",
        "priority_changed",
        "closed",
        "reopened",
        "unassigned",
    ]
    assert detail["events"][1]["assignee"]["id"] == str(reader.principal.admin_id)
    with Session(engine) as s:
        actions = set(
            s.scalars(select(AdminAuditLog.action).where(AdminAuditLog.target_id == ticket_id))
        )
    assert {
        AuditAction.TICKET_ASSIGNED.value,
        AuditAction.TICKET_PRIORITY_CHANGED.value,
        AuditAction.TICKET_CLOSED.value,
        AuditAction.TICKET_REOPENED.value,
    } <= actions


def test_revoked_session_and_deactivated_admin_lose_access_immediately(engine, browser):
    manager, reader = staff(engine)
    ticket_id, _ = ticket(engine, customer(engine, 7_100_051))
    assert as_admin(browser, reader).get("/admin/support/tickets").status_code == 200
    with Session(engine) as s, s.begin():
        s.execute(
            update(AdminSession)
            .where(AdminSession.id == reader.principal.session_id)
            .values(revoked_at=func.now())
        )
    assert browser.get("/admin/support/tickets").status_code == 401
    as_admin(browser, manager)
    with Session(engine) as s, s.begin():
        s.execute(
            update(Admin).where(Admin.id == manager.principal.admin_id).values(is_active=False)
        )
    response = browser.post(
        f"/admin/support/tickets/{ticket_id}/close", headers=key(), json={"expected_version": 1}
    )
    assert response.status_code == 401
    assert version(engine, ticket_id) == 1


def test_customer_context_respects_separate_permissions(engine, browser):
    alice = customer(engine, 7_100_061, "ctx_alice")
    ticket_id, _ = ticket(engine, alice)
    _, reader = staff(engine)
    plain = as_admin(browser, reader).get(f"/admin/support/tickets/{ticket_id}").json()
    assert plain["services"] is None and plain["orders"] is None and plain["wallet"] is None
    assert plain["customer"]["can_open_profile"] is False
    assert plain["customer"]["telegram_id"] == 7_100_061 and plain["customer"]["open_tickets"] == 1
    wide, _ = make_admin(
        engine,
        [
            (P.SUPPORT_TICKETS_READ, "global"),
            (P.USERS_READ, "global"),
            (P.SUBSCRIPTIONS_READ, "global"),
            (P.ORDERS_READ, "global"),
            (P.WALLET_ADMIN_READ, "global"),
        ],
    )
    full = as_admin(browser, wide).get(f"/admin/support/tickets/{ticket_id}").json()
    assert full["services"] == [] and full["orders"] == []
    assert full["wallet"] == {"cash_rial": 0, "promotional_rial": 0}
    assert full["customer"]["can_open_profile"] is True
    # OWN-scoped users.read covers only assigned customers.
    own, _ = make_admin(engine, [(P.SUPPORT_TICKETS_READ, "global"), (P.USERS_READ, "own")])
    assert (
        as_admin(browser, own)
        .get(f"/admin/support/tickets/{ticket_id}")
        .json()["customer"]["can_open_profile"]
        is False
    )


def test_private_attachments_download_upload_and_isolation(engine, browser):
    manager, reader = staff(engine)
    alice = customer(engine, 7_100_071)
    files = FileService(engine, LocalPrivateStorage(browser.storage))
    image = support.store_attachment(files, PNG, "../../etc/رسید.png")
    ticket_id, _ = ticket(engine, alice, body=None, attachment_id=image)
    other_id, _ = ticket(engine, customer(engine, 7_100_072))
    as_admin(browser, reader)
    listing = browser.get(f"/admin/support/tickets/{ticket_id}/messages").json()["items"]
    message_id = listing[0]["id"]
    assert listing[0]["attachment"]["content_type"] == "image/png"
    assert "/" not in listing[0]["attachment"]["filename"]
    response = browser.get(f"/admin/support/tickets/{ticket_id}/messages/{message_id}/attachment")
    assert response.status_code == 200 and response.content == PNG
    assert response.headers["content-type"] == "image/png"
    assert "no-store" in response.headers["cache-control"]
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-disposition"].startswith("attachment;")
    assert "sandbox" in response.headers["content-security-policy"]
    # Cross-ticket and unknown references are indistinguishable from missing files.
    assert (
        browser.get(
            f"/admin/support/tickets/{other_id}/messages/{message_id}/attachment"
        ).status_code
        == 404
    )
    assert (
        browser.get(f"/admin/support/tickets/{ticket_id}/messages/{uuid4()}/attachment").status_code
        == 404
    )
    nobody, _ = make_admin(engine, [(P.WALLET_ADMIN_READ, "global")])
    assert (
        as_admin(browser, nobody)
        .get(f"/admin/support/tickets/{ticket_id}/messages/{message_id}/attachment")
        .status_code
        == 403
    )
    # A reader cannot upload; nothing is stored for a refused request.
    stored = count(engine, StoredFile)
    payload = {
        "expected_version": version(engine, ticket_id),
        "filename": "پاسخ.pdf",
        "content_base64": base64.b64encode(PDF).decode(),
    }
    url = f"/admin/support/tickets/{ticket_id}/attachment-reply"
    assert as_admin(browser, reader).post(url, headers=key(), json=payload).status_code == 403
    assert count(engine, StoredFile) == stored
    as_admin(browser, manager)
    upload_key = key()
    done = browser.post(url, headers=upload_key, json={**payload, "body": "فایل راهنما"})
    assert done.status_code == 200, done.text
    replay = browser.post(url, headers=upload_key, json={**payload, "body": "فایل راهنما"})
    assert replay.json()["message_id"] == done.json()["message_id"]
    assert count(engine, StoredFile) == stored + 1
    assert count(engine, SupportTicketMessage, SupportTicketMessage.ticket_id == ticket_id) == 2
    newest = browser.get(f"/admin/support/tickets/{ticket_id}/messages").json()["items"][-1]
    assert (
        newest["body"] == "فایل راهنما"
        and newest["attachment"]["content_type"] == "application/pdf"
    )
    fresh = {**payload, "expected_version": version(engine, ticket_id)}
    for content in (
        b"<html><script>alert(1)</script>",
        b"GIF89a" + b"0" * 10,
        b"\x89PNG\r\n\x1a\n" + b"0" * (10 * 1024 * 1024),
    ):
        refused = browser.post(
            url, headers=key(), json={**fresh, "content_base64": base64.b64encode(content).decode()}
        )
        assert refused.status_code == 409 and refused.json()["detail"] == "attachment_rejected"
    assert (
        browser.post(
            url, headers=key(), json={**fresh, "content_base64": "not base64!"}
        ).status_code
        == 422
    )
    stale = browser.post(url, headers=key(), json={**fresh, "expected_version": 1})
    assert stale.status_code == 409 and stale.json()["detail"] == "stale"
    assert count(engine, StoredFile) == stored + 1


def test_telegram_principal_still_drives_the_same_domain(engine, browser):
    """The bot path keeps its own verified identity; Web and bot share business rules only."""
    from test_phase4b_support import telegram_admin

    with Session(engine) as s, s.begin():
        bot_admin, _ = telegram_admin(
            s, 7_100_081, [P.SUPPORT_TICKETS_READ, P.SUPPORT_TICKETS_MANAGE]
        )
    ticket_id, _ = ticket(engine, customer(engine, 7_100_082))
    with Session(engine) as s, s.begin():
        support.admin_reply(s, bot_admin, ticket_id, 1, body="از ربات", source_key="tg:9:99")
    with Session(engine) as s, s.begin(), pytest.raises(TypeError):
        support.require_support_admin(s, object(), P.SUPPORT_TICKETS_READ)  # type: ignore[arg-type]
    view = browser.get(f"/admin/support/tickets/{ticket_id}/messages").json()["items"]
    assert view[-1]["body"] == "از ربات" and view[-1]["author"] == "admin"


def test_spotlight_finds_tickets_by_exact_identity_without_content(engine, browser):
    alice = customer(engine, 7_100_091, "spot_alice")
    ticket_id, number = ticket(engine, alice, body="متن خصوصی مشتری")
    _, reader = staff(engine)
    hits = as_admin(browser, reader).get("/admin/search", params={"q": str(number)}).json()["hits"]
    assert hits == [
        {
            "kind": "ticket",
            "id": str(ticket_id),
            "title": f"#{number}",
            "subtitle": "technical",
            "status": "open",
            "parent_id": None,
        }
    ]
    assert [
        h["kind"] for h in browser.get("/admin/search", params={"q": "7100091"}).json()["hits"]
    ] == ["ticket"]
    assert [
        h["kind"] for h in browser.get("/admin/search", params={"q": "@spot_alice"}).json()["hits"]
    ] == ["ticket"]
    assert browser.get("/admin/search", params={"q": str(ticket_id)}).json()["hits"][0][
        "id"
    ] == str(ticket_id)
    assert browser.get("/admin/search", params={"q": "متن خصوصی"}).json()["hits"] == []
    users, _ = make_admin(engine, [(P.USERS_READ, "global")])
    assert all(
        h["kind"] != "ticket"
        for h in as_admin(browser, users)
        .get("/admin/search", params={"q": str(number)})
        .json()["hits"]
    )


# ------------------------------------------------------------------ broadcasts


def test_broadcast_audience_creation_history_and_truthful_progress(engine, browser, phase2_owner):
    from test_phase4b_notifications import FakeSender, run

    for n in range(3):
        customer(engine, 7_200_000 + n)
    support_only, _ = make_admin(
        engine, [(P.SUPPORT_TICKETS_MANAGE, "global"), (P.SUPPORT_TICKETS_READ, "global")]
    )
    for path in ("/admin/broadcasts", "/admin/broadcasts/audiences"):
        assert as_admin(browser, support_only).get(path).status_code == 403
    assert (
        browser.post(
            "/admin/customer-controls/broadcasts",
            headers=key(),
            json={"audience": "all", "message": "x"},
        ).status_code
        == 403
    )
    caster, _ = make_admin(engine, [(P.BROADCASTS_MANAGE, "global")])
    as_admin(browser, caster)
    audiences = browser.get("/admin/broadcasts/audiences").json()
    with Session(engine) as s:
        assert audiences["all"] == customer_controls.audience_count(
            s, phase2_owner.principal, "all"
        )
        assert (
            audiences["buyers"]
            == customer_controls.audience_count(s, phase2_owner.principal, "buyers")
            == 0
        )
    send_key = key()
    created = browser.post(
        "/admin/customer-controls/broadcasts",
        headers=send_key,
        json={"audience": "all", "message": "اطلاعیهٔ آزمایشی"},
    )
    assert created.status_code == 200
    again = browser.post(
        "/admin/customer-controls/broadcasts",
        headers=send_key,
        json={"audience": "all", "message": "اطلاعیهٔ آزمایشی"},
    )
    assert again.json()["id"] == created.json()["id"]
    assert count(engine, BroadcastJob) == 1
    assert (
        count(engine, AdminAuditLog, AdminAuditLog.action == AuditAction.BROADCAST_CREATED.value)
        == 1
    )
    job_id = created.json()["id"]
    listed = browser.get("/admin/broadcasts").json()
    assert listed["total"] == 1 and listed["items"][0]["preview"] == "اطلاعیهٔ آزمایشی"
    fresh = listed["items"][0]
    # Queued is not sent: before expansion nothing is queued or sent.
    assert (fresh["expanded"], fresh["queued"], fresh["sent"], fresh["pending"]) == (False, 0, 0, 0)
    sender = FakeSender()
    for _ in range(4):
        run(engine, sender)  # synthetic transport only; no network
    detail = browser.get(f"/admin/broadcasts/{job_id}").json()
    assert detail["expanded"] is True and detail["message"] == "اطلاعیهٔ آزمایشی"
    assert detail["queued"] == audiences["all"]
    assert detail["sent"] == len(sender.sent) and detail["pending"] == 0
    assert detail["sent"] + detail["skipped"] == detail["queued"]
    # Confirmed failures and uncertain outcomes are reported separately from persisted rows.
    with Session(engine) as s, s.begin():
        rows = list(
            s.scalars(
                select(NotificationDelivery)
                .where(
                    NotificationDelivery.broadcast_id == job_id,
                    NotificationDelivery.status == "sent",
                )
                .limit(2)
            )
        )
        rows[0].status, rows[0].error_code = "failed", "telegram.forbidden"
        rows[1].status, rows[1].error_code = "uncertain", "telegram.uncertain"
    after = browser.get(f"/admin/broadcasts/{job_id}").json()
    assert (after["failed"], after["uncertain"], after["sent"]) == (1, 1, detail["sent"] - 2)
    reasons = {(r["status"], r["code"]): r["count"] for r in after["reasons"]}
    assert (
        reasons[("failed", "telegram.forbidden")] == 1
        and reasons[("uncertain", "telegram.uncertain")] == 1
    )
    assert browser.get(f"/admin/broadcasts/{uuid4()}").status_code == 404
    # Web text broadcasts never carry a Telegram source; copy/forward stays bot-verified.
    forged = browser.post(
        "/admin/customer-controls/broadcasts",
        headers=key(),
        json={"audience": "all", "message": "x", "source_chat_id": 1, "source_message_id": 2},
    )
    assert forged.status_code == 422


def test_bot_progress_text_shows_uncertain_separately():
    from datetime import UTC, datetime

    from flexvpn.customer_controls import BroadcastProgress
    from flexvpn.telegram_bot.routers.admin_panel import progress_text

    item = BroadcastProgress(
        id=uuid4(),
        audience="all",
        content_kind="text",
        created_at=datetime.now(UTC),
        expanded=True,
        queued=5,
        sent=2,
        failed=1,
        uncertain=1,
        skipped=1,
        pending=0,
    )
    text = progress_text(item)
    assert "ناموفق: 1" in text and "نامشخص (تکرار نمی‌شود): 1" in text
    assert "نامشخص" not in progress_text(item.model_copy(update={"uncertain": 0}))


# ---------------------------------------------------------- notification Studio and settings


def test_notification_studio_catalog_override_restore_and_effect(engine, browser):
    reader, _ = make_admin(engine, [(P.NOTIFICATION_SETTINGS_READ, "global")])
    manager, _ = make_admin(
        engine,
        [(P.NOTIFICATION_SETTINGS_READ, "global"), (P.NOTIFICATION_SETTINGS_MANAGE, "global")],
    )
    view = as_admin(browser, reader).get("/admin/customer-controls/notification-templates").json()
    assert (
        set(view["catalog"]) == set(TEMPLATES)
        and view["revision"] is None
        and view["overrides"] == {}
    )
    assert view["catalog"]["payment_confirmed"]["mandatory"] is True
    assert view["catalog"]["test_ready"]["variables"] == sorted(TEMPLATES["test_ready"].variables)
    url = "/admin/customer-controls/notification-templates/test_ready"
    body = {
        "expected_revision": None,
        "enabled": True,
        "text": "🧪 تست «{service}» آماده است، {customer_name}.",
    }
    assert browser.post(url, headers=key(), json=body).status_code == 403
    as_admin(browser, manager)
    save_key = key()
    first = browser.post(url, headers=save_key, json=body)
    assert first.status_code == 200, first.text
    revision = first.json()["id"]
    assert browser.post(url, headers=save_key, json=body).json()["id"] == revision  # replay
    loaded = browser.get("/admin/customer-controls/notification-templates").json()
    assert (
        loaded["revision"] == revision and loaded["overrides"]["test_ready"]["text"] == body["text"]
    )
    with Session(engine) as s:
        rendered = notifications.render(
            s,
            "test_ready",
            notifications.Context({"service": "سرویس من", "customer_name": "کاربر گرامی"}),
        )
        assert rendered.text == "🧪 تست «سرویس من» آماده است، کاربر گرامی."
    stale = browser.post(url, headers=key(), json=body)
    assert stale.status_code == 409 and stale.json()["detail"] == "stale"
    # Another template saved on the current revision keeps the first override (no lost update).
    second = browser.post(
        "/admin/customer-controls/notification-templates/service_expired",
        headers=key(),
        json={"expected_revision": revision, "enabled": False, "text": None},
    )
    assert second.status_code == 200
    revision = second.json()["id"]
    overrides = browser.get("/admin/customer-controls/notification-templates").json()["overrides"]
    assert set(overrides) == {"test_ready", "service_expired"}
    with Session(engine) as s:
        assert notifications.render(s, "service_expired", notifications.Context()) is None
    for event, payload, detail in (
        ("payment_confirmed", {"enabled": False, "text": None}, "mandatory_template"),
        ("test_ready", {"enabled": True, "text": "مبلغ {amount}"}, "invalid_placeholder"),
        ("test_ready", {"enabled": True, "text": "{service!r}"}, "invalid_placeholder"),
        ("test_ready", {"enabled": True, "text": "{service:>10}"}, "invalid_placeholder"),
        ("test_ready", {"enabled": True, "text": "   "}, "unavailable"),
    ):
        refused = browser.post(
            f"/admin/customer-controls/notification-templates/{event}",
            headers=key(),
            json={"expected_revision": revision, **payload},
        )
        assert refused.status_code == 409 and refused.json()["detail"] == detail, (event, payload)
    assert (
        browser.post(
            "/admin/customer-controls/notification-templates/not_an_event",
            headers=key(),
            json={"expected_revision": revision, "enabled": True, "text": None},
        ).status_code
        == 404
    )
    assert (
        browser.post(
            "/admin/customer-controls/notification-templates/test_ready",
            headers=key(),
            json={"expected_revision": revision, "enabled": True, "text": "x" * 1501},
        ).status_code
        == 422
    )
    # Restore default: the override disappears and the default copy is used again.
    restored = browser.post(
        url, headers=key(), json={"expected_revision": revision, "enabled": True, "text": None}
    )
    assert restored.status_code == 200
    assert (
        "test_ready"
        not in browser.get("/admin/customer-controls/notification-templates").json()["overrides"]
    )
    with Session(engine) as s:
        assert (
            notifications.render(s, "test_ready", notifications.Context()).text
            == TEMPLATES["test_ready"].default
        )
    assert (
        count(engine, AdminAuditLog, AdminAuditLog.action == AuditAction.CUSTOMER_CONFIGURED.value)
        == 3
    )


def test_threshold_settings_persist_and_drive_alert_evaluation(engine, browser, active):
    reader, _ = make_admin(engine, [(P.NOTIFICATION_SETTINGS_READ, "global")])
    defaults = as_admin(browser, reader).get("/admin/notification-settings").json()
    assert defaults["settings"] == {
        "usage": [{"percentage": 80, "enabled": True}, {"percentage": 90, "enabled": True}],
        "time": [{"seconds": 86400, "enabled": True}, {"seconds": 21600, "enabled": True}],
    }
    settings = {
        "usage": [{"percentage": 50, "enabled": True}, {"percentage": 90, "enabled": False}],
        "time": [{"seconds": 43200, "enabled": True}],
    }
    assert (
        browser.post("/admin/notification-settings", headers=key(), json=settings).status_code
        == 403
    )
    manager, _ = make_admin(
        engine,
        [(P.NOTIFICATION_SETTINGS_READ, "global"), (P.NOTIFICATION_SETTINGS_MANAGE, "global")],
    )
    as_admin(browser, manager)
    for invalid in (
        {"usage": [{"percentage": 100}], "time": []},
        {"usage": [{"percentage": 50}, {"percentage": 50}], "time": []},
    ):
        assert (
            browser.post("/admin/notification-settings", headers=key(), json=invalid).status_code
            == 422
        )
    saved = browser.post("/admin/notification-settings", headers=key(), json=settings)
    assert saved.status_code == 200
    loaded = browser.get("/admin/notification-settings").json()
    assert loaded["version"] == saved.json()["id"] and loaded["settings"] == settings
    with Session(engine) as s, s.begin():
        sub = s.get(Subscription, active)
        term = s.get(SubscriptionTerm, sub.confirmed_term_id)
        observe(s, sub, remaining=term.resulting_bytes * 45 // 100)  # 55% used
        subscription_alerts.evaluate_alerts(s, active)
        subscription_alerts.evaluate_alerts(s, active)  # once per cycle
        assert [e.payload["threshold"] for e in notices(s, "subscription.usage_warning")] == [50]


def test_support_settings_persist_and_reach_the_bot(engine, browser, data):
    url = "/admin/customer-controls/configuration/support"
    agent, _ = make_admin(
        engine, [(P.SUPPORT_TICKETS_MANAGE, "global"), (P.SUPPORT_TICKETS_READ, "global")]
    )
    assert as_admin(browser, agent).get(url).status_code == 403
    assert (
        browser.post(
            "/admin/customer-controls/support", headers=key(), json={"label": "x"}
        ).status_code
        == 403
    )
    manager, _ = make_admin(engine, [(P.SUPPORT_MANAGE, "global")])
    as_admin(browser, manager)
    assert browser.get(url).json() == {
        "label": "ارتباط با پشتیبانی",
        "message": "",
        "contact_url": None,
    }
    for invalid in (
        {"label": ""},
        {"label": "x", "contact_url": "javascript:alert(1)"},
        {"label": "x", "message": "m" * 4001},
        {"label": "x", "sla": 5},
    ):
        assert (
            browser.post(
                "/admin/customer-controls/support", headers=key(), json=invalid
            ).status_code
            == 422
        ), invalid
    config = {
        "label": "پشتیبانی فروشگاه",
        "message": "پاسخ‌گویی ۹ تا ۲۱",
        "contact_url": "https://t.me/flex_support",
    }
    assert (
        browser.post("/admin/customer-controls/support", headers=key(), json=config).status_code
        == 200
    )
    assert browser.get(url).json() == config
    with Session(engine) as s:
        assert customer_controls.customer_content(s, data.actor, "support") == config
