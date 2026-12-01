"""X-UI (3x-ui v2.8.11) adapter against a synthetic panel that answers like the official source
(web/controller/*.go, web/service/inbound.go) and the lab-recorded responses in
docs/XUI_CONTRACT.md. No panel access; the real-panel lab results are in that document."""

import asyncio
import base64
import json
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs

import httpx
import pytest
from pydantic import SecretStr

from flexvpn.providers import xui
from flexvpn.providers.base import ProviderError
from flexvpn.providers.base import ProviderErrorCode as Code

PASSWORD = "synthetic-panel-password"
SERVER_KEY = base64.b64encode(b"s" * 32).decode()
MARKER = "flexvpn:00000000-0000-4000-8000-000000000001"
EMAIL = "ab12cd34"


class Panel:
    """In-memory 3x-ui: one Shadowsocks inbound (id 3), cookie sessions, client JSON plus
    client_traffics rows, subscription server on another host."""

    def __init__(self, method: str = "aes-256-gcm", **inbound: object) -> None:
        self.method = method
        self.clients: list[dict[str, object]] = [
            {
                "method": method,
                "password": "seed",
                "email": "seed0001",
                "enable": True,
                "subId": "seedseedseedseed",
                "totalGB": 0,
                "expiryTime": 0,
                "comment": "",
            }
        ]
        self.rows: dict[str, dict[str, object]] = {}
        self.inbound: dict[str, object] = {
            "id": 3,
            "up": 0,
            "down": 0,
            "total": 0,
            "allTime": 0,
            "remark": "de-1",
            "enable": True,
            "expiryTime": 0,
            "trafficReset": "never",
            "lastTrafficResetTime": 0,
            "clientStats": None,
            "listen": "",
            "port": 21002,
            "protocol": "shadowsocks",
            "tag": "inbound-21002",
            "sniffing": "{}",
            "streamSettings": json.dumps(
                {"network": "tcp", "security": "none", "externalProxy": []}
            ),
            **inbound,
        }
        self.sessions: set[str] = set()
        self.calls: list[httpx.Request] = []
        self.defaults = {
            "subEnable": True,
            "subURI": "https://sub.example.test:2096/sub/",
            "subTitle": "",
            "pageSize": 25,
        }
        self.fail_write: str | None = None  # "lost" | "false" | "500"
        self.sub_body: str | None = None

    def settings(self) -> str:
        return json.dumps(
            {
                "method": self.method,
                "password": SERVER_KEY,
                "network": "tcp,udp",
                "clients": self.clients,
            }
        )

    def inbound_obj(self) -> dict[str, object]:
        return {**self.inbound, "settings": self.settings()}

    @staticmethod
    def ok(obj: object = None) -> httpx.Response:
        return httpx.Response(200, json={"success": True, "msg": "", "obj": obj})

    @staticmethod
    def fail() -> httpx.Response:
        return httpx.Response(200, json={"success": False, "msg": "localized", "obj": None})

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        if request.url.host == "sub.example.test":
            return self.subscription(request)
        assert request.url.host == "panel.example.test"
        path = request.url.path.removeprefix("/base")
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        if path == "/login":
            if form.get("password") != PASSWORD:
                return self.fail()
            token = f"tok{len(self.sessions)}" * 6
            self.sessions.add(token)
            return httpx.Response(
                200,
                json={"success": True, "msg": "", "obj": None},
                headers={"set-cookie": f"3x-ui={token}; Path=/; Max-Age=21600; HttpOnly"},
            )
        cookie = request.headers.get("cookie", "").removeprefix("3x-ui=")
        if cookie not in self.sessions:
            if path.startswith("/panel/api/"):
                return httpx.Response(404)
            return httpx.Response(401, json={"success": False, "msg": "", "obj": None})
        if path == "/panel/setting/defaultSettings":
            return self.ok(self.defaults)
        if path == "/panel/api/inbounds/list":
            return self.ok([self.inbound_obj()])
        if path.startswith("/panel/api/inbounds/get/"):
            return self.ok(self.inbound_obj()) if path.endswith("/3") else self.fail()
        if path.startswith("/panel/api/inbounds/getClientTraffics/"):
            email = path.rsplit("/", 1)[1]
            client = next((c for c in self.clients if c["email"] == email), None)
            if email not in self.rows or client is None:
                return self.fail()
            # v2.8.11 GetClientTrafficByEmail: the JSON flag replaces the row's enable.
            return self.ok({**self.rows[email], "enable": client["enable"]})
        return self.write(path, form)

    def write(self, path: str, form: dict[str, str]) -> httpx.Response:
        if self.fail_write == "500":
            return httpx.Response(500)
        if self.fail_write == "false":
            return self.fail()
        if path == "/panel/api/inbounds/addClient":
            new = json.loads(form["settings"])["clients"]
            assert form["id"] == "3" and len(new) == 1
            if any(c["email"] == new[0]["email"] for c in self.clients):
                return self.fail()  # "Duplicate email"
            self.clients.append({**new[0], "created_at": 1, "updated_at": 1})
            self.rows[new[0]["email"]] = self.row(new[0])
        elif path.startswith("/panel/api/inbounds/updateClient/"):
            email = path.rsplit("/", 1)[1]
            new = json.loads(form["settings"])["clients"][0]
            index = next(i for i, c in enumerate(self.clients) if c["email"] == email)
            self.clients[index] = {**new, "updated_at": 2}
            self.rows[email].update(
                total=new["totalGB"], expiryTime=new["expiryTime"], enable=new["enable"]
            )
        elif path == f"/panel/api/inbounds/3/delClient/{EMAIL}":
            self.clients = [c for c in self.clients if c["email"] != EMAIL]
            self.rows.pop(EMAIL, None)
        else:
            raise AssertionError(path)
        if self.fail_write == "lost":
            raise httpx.ReadTimeout("reply lost")
        return self.ok()

    @staticmethod
    def row(client: dict[str, object]) -> dict[str, object]:
        return {
            "id": 9,
            "inboundId": 3,
            "enable": client["enable"],
            "email": client["email"],
            "uuid": "",
            "subId": client["subId"],
            "up": 0,
            "down": 0,
            "allTime": 0,
            "expiryTime": client["expiryTime"],
            "total": client["totalGB"],
            "reset": 0,
            "lastOnline": 0,
        }

    def subscription(self, request: httpx.Request) -> httpx.Response:
        assert "cookie" not in request.headers  # the admin session never leaves the panel
        if self.sub_body is not None:
            return httpx.Response(200, text=self.sub_body)
        sub_id = request.url.path.rsplit("/", 1)[1]
        links = []
        for c in self.clients:
            if c["enable"] and c["subId"] == sub_id:
                secret = f"{self.method}:{c['password']}"
                if self.method.startswith("2022"):
                    secret = f"{self.method}:{SERVER_KEY}:{c['password']}"
                b64 = base64.b64encode(secret.encode()).decode()
                links.append(f"ss://{b64}@sub.example.test:21002?type=tcp#de-1-{c['email']}")
        return (
            httpx.Response(200, text="\n".join(links) + "\n")
            if links
            else httpx.Response(400, text="Error!")
        )


def adapter(panel: Panel, password: str = PASSWORD) -> xui.XuiAdapter:
    return xui.XuiAdapter(
        "https://panel.example.test/base/",
        "admin",
        "secret://xui/test",
        lambda ref: SecretStr(password),
        transport=httpx.MockTransport(panel.handler),
    )


def fingerprint() -> str:
    return xui.inbound_fingerprint("inbound-21002", "aes-256-gcm", SERVER_KEY)


def identity(method: str = "aes-256-gcm") -> xui.XuiClientIdentity:
    return xui.new_client_identity(EMAIL, method)


async def create(a: xui.XuiAdapter, ident: xui.XuiClientIdentity | None = None):
    return await a.create_client(
        3,
        fingerprint(),
        ident or identity(),
        limit_bytes=50 * 2**30,
        duration_seconds=30 * 86400,
        ownership_marker=MARKER,
    )


def test_create_sends_the_official_client_shape_and_verifies_it():
    panel = Panel()
    a = adapter(panel)
    ident = identity()

    async def run():
        state = await create(a, ident)
        again = await create(a, ident)  # retry with the persisted identity: verified, not re-sent
        return state, again

    state, again = asyncio.run(run())
    posts = [r for r in panel.calls if r.url.path.endswith("/addClient")]
    assert len(posts) == 1 and a.logins == 1
    form = parse_qs(posts[0].content.decode())
    assert form["id"] == ["3"] and posts[0].headers["x-requested-with"] == "XMLHttpRequest"
    sent = json.loads(form["settings"][0])["clients"][0]
    assert sent == {
        "method": "aes-256-gcm",  # legacy cipher: the inbound method on every client
        "password": ident.password.get_secret_value(),
        "email": EMAIL,
        "limitIp": 0,
        "totalGB": 50 * 2**30,  # bytes, despite the name
        "expiryTime": -30 * 86400 * 1000,  # negative ms: starts at first traffic
        "enable": True,
        "tgId": 0,
        "subId": ident.sub_id,
        "comment": MARKER,
        "reset": 0,  # no panel auto-renewal
    }
    assert state.state == again.state == "on_hold"
    assert state.on_hold_duration_seconds == 30 * 86400 and state.limit_bytes == 50 * 2**30
    assert len(base64.b64decode(ident.password.get_secret_value())) == 32
    assert len(ident.sub_id) == 16


@pytest.mark.parametrize("failure", ["lost", "false", "500"])
def test_unknown_write_outcome_is_uncertain_and_never_resent(failure):
    panel = Panel()
    panel.fail_write = failure
    a = adapter(panel)
    ident = identity()
    with pytest.raises(ProviderError) as error:
        asyncio.run(create(a, ident))
    assert error.value.code == Code.UNCERTAIN_MUTATION
    assert sum(r.url.path.endswith("/addClient") for r in panel.calls) == 1
    panel.fail_write = None
    if failure == "lost":  # it was applied: the same identity is found and verified
        assert asyncio.run(create(a, ident)).state == "on_hold"
        assert sum(r.url.path.endswith("/addClient") for r in panel.calls) == 1
        assert [c["email"] for c in panel.clients].count(EMAIL) == 1


def test_session_reused_and_one_controlled_relogin_after_rejection():
    panel = Panel()
    a = adapter(panel)

    async def run():
        await create(a)
        panel.sessions.clear()  # panel restarted with a new secret or the cookie expired
        await a.read_client(3, EMAIL)
        await a.read_client(3, EMAIL)

    asyncio.run(run())
    assert a.logins == 2
    logins = [r for r in panel.calls if r.url.path == "/base/login"]
    assert len(logins) == 2
    assert all("cookie" not in r.headers for r in logins)


def test_rejected_password_is_not_retried():
    panel = Panel()
    a = adapter(panel, password="wrong")

    async def run():
        codes = []
        for _ in range(3):
            try:
                await a.read_client(3, EMAIL)
            except ProviderError as error:
                codes.append(error.code)
        return codes

    assert asyncio.run(run()) == [Code.AUTH_CONFIGURATION] * 3
    assert len(panel.calls) == 1  # one login; v2.8.11 logs a failed login's password


def test_renewal_replaces_only_quota_and_validity_and_keeps_admin_fields():
    panel = Panel()
    a = adapter(panel)
    expires = datetime(2027, 1, 1, tzinfo=UTC)

    async def run():
        await create(a)
        client = next(c for c in panel.clients if c["email"] == EMAIL)
        client.update(limitIp=2, tgId=55)  # an admin's manual edit in the panel
        panel.rows[EMAIL].update(up=7, down=3, allTime=10)
        first = await a.renew_client(
            3,
            fingerprint(),
            EMAIL,
            MARKER,
            limit_bytes=80 * 2**30,
            state="active",
            expires_at=expires,
            duration_seconds=None,
        )
        repeat = await a.renew_client(
            3,
            fingerprint(),
            EMAIL,
            MARKER,
            limit_bytes=80 * 2**30,
            state="active",
            expires_at=expires,
            duration_seconds=None,
        )
        return first, repeat

    first, repeat = asyncio.run(run())
    updates = [r for r in panel.calls if "/updateClient/" in r.url.path]
    assert len(updates) == 1  # the repeat found it applied and sent nothing
    sent = json.loads(parse_qs(updates[0].content.decode())["settings"][0])["clients"][0]
    assert sent["limitIp"] == 2 and sent["tgId"] == 55 and sent["created_at"] == 1
    assert sent["totalGB"] == 80 * 2**30 and sent["expiryTime"] == int(expires.timestamp()) * 1000
    assert first.used_bytes == repeat.used_bytes == 10  # usage never reset
    assert first.state == "active" and first.expires_at == expires


def test_waiting_renewal_accepts_activation_by_first_traffic_meanwhile():
    panel = Panel()
    a = adapter(panel)
    original = panel.write

    def activate_after_update(path, form):
        response = original(path, form)
        if "/updateClient/" in path:  # the panel's 10s traffic job saw the first traffic
            now = int(datetime.now(UTC).timestamp() * 1000)
            for c in panel.clients:
                if c["email"] == EMAIL:
                    c["expiryTime"] = now + 86400 * 1000
            panel.rows[EMAIL].update(expiryTime=now + 86400 * 1000, up=100)
        return response

    async def run():
        await create(a)
        panel.write = activate_after_update
        return await a.renew_client(
            3,
            fingerprint(),
            EMAIL,
            MARKER,
            limit_bytes=60 * 2**30,
            state="on_hold",
            expires_at=None,
            duration_seconds=86400,
        )

    state = asyncio.run(run())
    assert state.state == "active" and state.limit_bytes == 60 * 2**30


def test_recreated_inbound_or_foreign_client_is_refused():
    panel = Panel()
    a = adapter(panel)
    asyncio.run(create(a))
    with pytest.raises(ProviderError) as error:
        asyncio.run(a.set_enabled(3, "0" * 24, EMAIL, MARKER, enabled=False))
    assert error.value.code == Code.CONFLICT
    next(c for c in panel.clients if c["email"] == EMAIL)["comment"] = "edited"
    with pytest.raises(ProviderError) as error:
        asyncio.run(a.set_enabled(3, fingerprint(), EMAIL, MARKER, enabled=False))
    assert error.value.code == Code.CONFLICT
    assert not any("/updateClient/" in r.url.path for r in panel.calls)


def test_states_from_counters_not_from_the_enable_flag():
    panel = Panel()
    a = adapter(panel)
    asyncio.run(create(a))
    row = panel.rows[EMAIL]
    now = int(datetime.now(UTC).timestamp() * 1000)
    row.update(enable=False, up=50 * 2**30, expiryTime=now + 10**7)  # job disabled it
    assert asyncio.run(a.read_client(3, EMAIL)).state == "limited"
    row.update(up=0, expiryTime=now - 1000)
    assert asyncio.run(a.read_client(3, EMAIL)).state == "expired"
    next(c for c in panel.clients if c["email"] == EMAIL)["enable"] = False
    assert asyncio.run(a.read_client(3, EMAIL)).state == "disabled"
    with pytest.raises(ProviderError) as error:
        asyncio.run(a.read_client(4, EMAIL))
    assert error.value.code == Code.CONFLICT


def test_links_come_from_the_panel_without_the_admin_cookie():
    panel = Panel()
    a = adapter(panel)
    ident = identity()

    async def run():
        await create(a, ident)
        return await a.links(3, fingerprint(), EMAIL, MARKER)

    links = asyncio.run(run())
    assert links.subscription is not None and links.config is not None
    assert links.subscription.get_secret_value() == (
        "https://sub.example.test:2096/sub/" + ident.sub_id
    )
    assert links.config.get_secret_value().startswith("ss://")
    assert ident.password.get_secret_value() not in repr(links)


@pytest.mark.parametrize(
    ("body", "error"),
    [
        ("ss://YWVzLTI1Ni1nY206b3RoZXI@h:21002#x\n", "config_mismatch"),
        ("ss://a@h:1\nss://b@h:2\n", "config_ambiguous"),
        ("vless://x@h:1\n", "config_ambiguous"),
        ("not a subscription", "config_unrecognized"),
    ],
)
def test_unproven_config_is_not_delivered_but_the_subscription_is(body, error):
    panel = Panel()
    a = adapter(panel)
    asyncio.run(create(a))
    panel.sub_body = body
    links = asyncio.run(a.links(3, fingerprint(), EMAIL, MARKER))
    assert links.subscription is not None
    assert links.config is None and links.config_error == error


def test_base64_subscription_and_disabled_or_unsafe_subscription_settings():
    panel = Panel()
    a = adapter(panel)
    ident = identity()
    asyncio.run(create(a, ident))
    plain = panel.subscription(httpx.Request("GET", "https://sub.example.test/sub/" + ident.sub_id))
    panel.sub_body = base64.b64encode(plain.content).decode()
    assert asyncio.run(a.links(3, fingerprint(), EMAIL, MARKER)).config is not None

    for defaults, code in [
        ({"subEnable": False}, "subscription_disabled"),
        ({"subURI": "http://sub.example.test/sub/"}, "subscription_address_invalid"),
        ({"subURI": "https://127.0.0.1/sub/"}, "subscription_address_invalid"),
    ]:
        panel = Panel()
        panel.defaults.update(defaults)
        a = adapter(panel)
        asyncio.run(create(a))
        links = asyncio.run(a.links(3, fingerprint(), EMAIL, MARKER))
        assert links.subscription is None and links.subscription_error == code


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"protocol": "vless"}, "protocol_not_supported"),
        ({"enable": False}, "inbound_disabled"),
        ({"trafficReset": "monthly"}, "inbound_limit_or_reset"),
        ({"total": 10}, "inbound_limit_or_reset"),
        (
            {
                "streamSettings": json.dumps(
                    {
                        "network": "tcp",
                        "security": "none",
                        "externalProxy": [{"dest": "x", "port": 1}],
                    }
                )
            },
            "transport_not_supported",
        ),
    ],
)
def test_ineligible_destinations(change, reason):
    page = asyncio.run(adapter(Panel(**change)).list_inbounds())
    assert page.total == 1 and page.inbounds[0].ineligible == reason


def test_ss2022_and_single_user_methods_are_not_sellable():
    assert (
        asyncio.run(adapter(Panel("2022-blake3-aes-256-gcm")).list_inbounds())
        .inbounds[0]
        .ineligible
        == "ss2022_restarts_xray"
    )
    single = asyncio.run(adapter(Panel("2022-blake3-chacha20-poly1305")).list_inbounds())
    assert single.inbounds[0].ineligible == "shared_key_or_unsupported_method"
    with pytest.raises(ProviderError) as error:
        asyncio.run(
            adapter(Panel("2022-blake3-aes-256-gcm")).create_client(
                3,
                xui.inbound_fingerprint("inbound-21002", "2022-blake3-aes-256-gcm", SERVER_KEY),
                identity("2022-blake3-aes-256-gcm"),
                limit_bytes=1,
                duration_seconds=1,
                ownership_marker=MARKER,
            )
        )
    assert error.value.code == Code.CONFLICT


def test_delete_proves_absence_and_is_repeatable():
    panel = Panel()
    a = adapter(panel)

    async def run():
        await create(a)
        await a.delete_client(3, fingerprint(), EMAIL, MARKER)
        await a.delete_client(3, fingerprint(), EMAIL, MARKER)

    asyncio.run(run())
    assert sum("/delClient/" in r.url.path for r in panel.calls) == 1
    assert EMAIL not in panel.rows


def test_rotation_changes_key_and_subscription_only():
    panel = Panel()
    a = adapter(panel)
    new = xui.new_client_identity(EMAIL, "aes-256-gcm")

    async def run():
        before = await create(a)
        after = await a.rotate_credentials(3, fingerprint(), EMAIL, MARKER, new)
        return before, after

    before, after = asyncio.run(run())
    client = next(c for c in panel.clients if c["email"] == EMAIL)
    assert client["subId"] == new.sub_id
    assert client["password"] == new.password.get_secret_value()
    assert (after.limit_bytes, after.expiry_ms) == (before.limit_bytes, before.expiry_ms)


def test_input_and_configuration_bounds():
    with pytest.raises(ProviderError):
        xui.XuiAdapter("http://panel.example.test", "a", "secret://x", lambda r: SecretStr("p"))
    with pytest.raises(ProviderError):
        xui.XuiAdapter("https://127.0.0.1/x", "a", "secret://x", lambda r: SecretStr("p"))
    with pytest.raises(ProviderError):
        xui.XuiAdapter("https://p.example.test/a?b", "a", "secret://x", lambda r: SecretStr("p"))
    with pytest.raises(ProviderError) as error:  # beyond the panel's float64 JSON precision
        asyncio.run(
            adapter(Panel()).create_client(
                3,
                fingerprint(),
                identity(),
                limit_bytes=2**53 + 1,
                duration_seconds=86400,
                ownership_marker=MARKER,
            )
        )
    assert error.value.code == Code.INVALID_REQUEST
    with pytest.raises(ProviderError):
        xui.new_client_identity("../x", "aes-256-gcm")
    assert timedelta(seconds=xui.MAX_DURATION).days == 36500
