"""P4 Admin audit: backend reads the Admin Web needs to finish its workflows."""

import pytest
from pydantic import ValidationError
from sqlalchemy import Engine
from sqlalchemy.orm import Session
from test_subscriptions import CONNECTION, CSRF, activate, observe, renew, seed

from flexvpn import subscriptions as domain
from flexvpn.admin_sessions import IssuedAdminSession
from flexvpn.provider_config import ConnectionInput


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
    path = "/admin/providers/operations"
    assert phase2_browser.get(path, params={"status": "refunded"}).json() == []
    assert phase2_browser.get(path, params={"status": "bogus"}).status_code == 422


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://panel.example.test/dashboard/",
        "https://panel.example.test:8443/api",
        "https://panel.example.test/api/",
        "https://panel.example.test//",
        "https://panel.example.test/./",
    ],
)
def test_connection_endpoint_with_a_path_is_rejected(endpoint: str) -> None:
    # Same rule as the adapter and the Admin form: the panel origin only.
    with pytest.raises(ValidationError, match="without path"):
        ConnectionInput(name="panel", endpoint=endpoint, secret_ref="secret://pasarguard/e2-test")


@pytest.mark.parametrize(
    "endpoint", ["https://panel.example.test", "https://panel.example.test:8443/"]
)
def test_connection_endpoint_origin_is_accepted(endpoint: str) -> None:
    data = ConnectionInput(
        name="panel", endpoint=endpoint, secret_ref="secret://pasarguard/e2-test"
    )
    assert data.endpoint == endpoint


def test_connection_api_refuses_a_dashboard_path_on_create_and_edit(phase2_browser) -> None:
    path = "/admin/providers/connections"
    bad = dict(CONNECTION, endpoint="https://vpn.example.test/dashboard/")
    assert phase2_browser.post(path, json=bad, headers=CSRF).status_code == 422
    assert phase2_browser.get(path).json() == []
    created = phase2_browser.post(path, json=CONNECTION, headers=CSRF)
    assert created.status_code == 201
    details = f"{path}/{created.json()['id']}/details"
    edited = phase2_browser.post(details, json=dict(bad, name="renamed"), headers=CSRF)
    assert edited.status_code == 422
    assert phase2_browser.get(path).json()[0]["endpoint"] == CONNECTION["endpoint"]
