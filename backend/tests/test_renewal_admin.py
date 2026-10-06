# ruff: noqa: F811
import re
from uuid import uuid4

import pytest
from test_admin_sessions import CSRF, issue_test_admin
from test_orders_wallet import data  # noqa: F401

from flexvpn.admin_auth import ADMIN_COOKIE


def routes(browser):
    return {
        path: methods
        for path, methods in browser.get("/openapi.json").json()["paths"].items()
        if path.startswith(
            (
                "/admin/auto-renew",
                "/admin/inventory",
                "/admin/notification-settings",
                "/admin/service-validity",
            )
        )
    }


@pytest.mark.parametrize("credential", [None, "customer", "no_permission"])
def test_d4_routes_fail_closed(engine, phase2_browser, credential):
    paths = routes(phase2_browser)
    assert paths
    if credential == "no_permission":
        issued = issue_test_admin(engine)
        phase2_browser.cookies.set(ADMIN_COOKIE, issued.credential.get_secret_value())
    else:
        phase2_browser.cookies.clear()
        if credential:
            phase2_browser.cookies.set(ADMIN_COOKIE, "fvcs_" + "x" * 43)
    for path, methods in paths.items():
        url = re.sub(r"\{[^}]+\}", str(uuid4()), path)
        for method in methods:
            payload = (
                {"enabled": True}
                if "/inventory/" in path
                else {"paused": True}
                if path.endswith("/pause")
                else {}
            )
            response = phase2_browser.request(
                method.upper(), url, json=payload, headers={**CSRF, "Idempotency-Key": str(uuid4())}
            )
            assert response.status_code == (403 if credential == "no_permission" else 401)


def test_configuration_csrf_versioned_and_stock_replay(engine, data, phase2_browser):
    url = f"/admin/inventory/{data.product_id}"
    headers = {**CSRF, "Idempotency-Key": "stock"}
    assert phase2_browser.post(url, json={"enabled": True}).status_code == 403
    for _ in range(2):
        assert (
            phase2_browser.post(
                url, json={"enabled": True, "add_units": 10}, headers=headers
            ).status_code
            == 200
        )
    assert phase2_browser.get(url).json()["available"] == 10
    assert len(phase2_browser.get(url + "/history").json()) == 1
    for endpoint in ("/admin/auto-renew/settings", "/admin/notification-settings"):
        response = phase2_browser.post(endpoint, json={}, headers=headers)
        assert response.status_code == 200, response.text
        assert phase2_browser.get(endpoint).json()["version"]


def test_validity_settings_help_replay_and_unsupported_modes(engine, phase2_browser):
    url = "/admin/service-validity/settings"
    initial = phase2_browser.get(url)
    assert initial.status_code == 200
    body = initial.json()
    assert body["settings"] == {
        "new_service": "START_ON_FIRST_CONNECTION",
        "expired_renewal": "START_ON_FIRST_CONNECTION",
    }
    assert all(item["description"] for item in body["help"].values())
    assert phase2_browser.post(url, json={}).status_code == 403
    headers = {**CSRF, "Idempotency-Key": "validity"}
    first = phase2_browser.post(url, json={}, headers=headers)
    assert first.status_code == 200
    assert phase2_browser.post(url, json={}, headers=headers).json() == first.json()
    assert phase2_browser.get(url).json()["version"] == first.json()["id"]
    for field in ("new_service", "expired_renewal"):
        assert (
            phase2_browser.post(
                url,
                json={field: "START_ON_PAYMENT"},
                headers={**CSRF, "Idempotency-Key": str(uuid4())},
            ).status_code
            == 422
        )
    assert phase2_browser.get(url).json()["version"] == first.json()["id"]
