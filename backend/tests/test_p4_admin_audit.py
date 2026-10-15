"""P4 Admin audit: backend reads the Admin Web needs to finish its workflows."""

from sqlalchemy import Engine
from sqlalchemy.orm import Session
from test_subscriptions import activate, observe, renew, seed

from flexvpn import subscriptions as domain
from flexvpn.admin_sessions import IssuedAdminSession


def test_provider_operations_can_be_filtered_by_status(
    engine: Engine, phase2_owner: IssuedAdminSession, phase2_browser
) -> None:
    # Mission Control's "uncertain operations" signal opens exactly those operations.
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
        sub = activate(session, data)
        observe(session, data, sub)
        op = renew(session, data, sub.id)
        domain.start_operation(session, op.id)
        domain.record_operation_problem(
            session,
            op.id,
            status=domain.OperationStatus.UNCERTAIN,
            evidence_ref="fixture:timeout",
            error_code="provider.timeout",
        )
        uncertain = str(op.id)
    everything = phase2_browser.get("/admin/providers/operations")
    assert everything.status_code == 200 and len(everything.json()) >= 1
    only = phase2_browser.get("/admin/providers/operations", params={"status": "uncertain"})
    assert only.status_code == 200
    assert [row["id"] for row in only.json()] == [uncertain]
    assert phase2_browser.get("/admin/providers/operations", params={"status": "refunded"}).json() == []
    assert phase2_browser.get("/admin/providers/operations", params={"status": "bogus"}).status_code == 422
