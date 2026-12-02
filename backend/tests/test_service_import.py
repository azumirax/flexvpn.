# ruff: noqa: F811
"""Adding a service bought outside the bot (Issue #110): link and config detection, the real
account found through the panel's own API (synthetic X-UI v2.8.11 and PasarGuard v5.4.1
transports), one record per account, no change on the panel and exactly zero financial effect,
then the existing service page, poll, links and renewal. Never live HTTP."""

import asyncio
import base64
import copy
from datetime import UTC, datetime, timedelta
from uuid import UUID

import httpx
import pytest
from bot_harness import Harness, detached_routers, fsm_storage  # noqa: F401
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_live_provisioning import Panel as PasarGuardPanel
from test_orders_wallet import data  # noqa: F401
from test_phase4a_bot import phase_data  # noqa: F401
from test_xui import SERVER_KEY
from test_xui_integration import GIB, renew, xui  # noqa: F401

from flexvpn import (
    business_reports,
    provider_config,
    provisioning,
    service_end,
    service_import,
    service_lifecycle,
)
from flexvpn.models import (
    AmountReservation,
    InventoryReservation,
    JournalEntry,
    JournalLine,
    ManualService,
    OrderFunding,
    OrderSettlement,
    OutboxEvent,
    PaymentAttempt,
    ProductInventory,
    ProviderBinding,
    ProviderConnection,
    ProviderOperation,
    ProviderPoll,
    ReferralCommission,
    RefundCase,
    ServiceEndCycle,
    ServiceOrder,
    Subscription,
    SubscriptionTerm,
    TestGrant,
    TrialGrant,
    WalletHold,
)
from flexvpn.service_import import ImportRefused, check_bases, match_link, parse_ss
from flexvpn.telegram_bot import ui

SUB_ID = "Old-Sub_42"  # an admin-typed subscription id (not the bot's 16-character form)
EMAIL = "customer@old"  # an admin-typed email
CREATED_MS = 1_733_000_000_123
CLIENT_KEY = base64.b64encode(b"k" * 32).decode()
XUI_BASE = "https://xu.example.test:2096/sub/"
PG_BASE = "https://pg.example.test/sub/"
PG_TOKEN = "djMsNSwxNzMzMDAwMDAw.c2lnbmF0dXJlLW9mLXRoZS1wYW5lbA"


def ss_link(key: str = CLIENT_KEY, host: str = "192.0.2.10", name: str = "renamed") -> str:
    userinfo = base64.b64encode(f"aes-256-gcm:{key}".encode()).decode()
    return f"ss://{userinfo.replace('/', '%2F')}@{host}:21002?type=tcp#{name}"


# ------------------------------------------------------------------------ detection rules


def _connection(bases: list[str], kind: str = "xui") -> ProviderConnection:
    return ProviderConnection(provider_type=kind, subscription_bases=bases)


@pytest.mark.parametrize(
    ("link", "token"),
    [
        ("https://xu.example.test:2096/sub/abc", "abc"),
        ("http://xu.example.test:2096/sub/abc", "abc"),  # scheme alone never blocks detection
        ("https://XU.Example.Test:2096/sub/abc/", "abc"),  # host case, one trailing slash
    ],
)
def test_link_matches_its_connection_by_host_port_and_whole_path(link, token):
    xui_panel = _connection(check_bases([XUI_BASE], []))
    pg = _connection(check_bases(["https://pg.example.test/sub"], []), "pasarguard")
    assert match_link(link, [pg, xui_panel]) == (xui_panel, "/sub", token)
    # Default ports: http without a port and https without a port are the same address.
    assert match_link("http://pg.example.test/sub/t", [pg, xui_panel])[0] is pg
    assert match_link("https://pg.example.test:443/sub/t", [pg, xui_panel])[0] is pg


@pytest.mark.parametrize(
    ("link", "code"),
    [
        ("https://xu.example.test:2097/sub/abc", "unknown_address"),  # another port
        ("https://xu.example.test/sub/abc", "unknown_address"),  # default port is not 2096
        ("https://evilxu.example.test:2096/sub/abc", "unknown_address"),  # similar domain
        ("https://xu.example.test.evil.test:2096/sub/abc", "unknown_address"),
        ("https://xu.example.test:2096/SUB/abc", "unknown_address"),  # path is case sensitive
        ("https://xu.example.test:2096/sub", "unknown_address"),  # the base alone
        ("https://xu.example.test:2096/sub/", "unknown_address"),
        ("https://xu.example.test:2096/sub/a/b", "unknown_address"),  # extra segment
        ("https://xu.example.test:2096/subx/abc", "unknown_address"),  # segment boundary
        ("https://user@xu.example.test:2096/sub/abc", "invalid_input"),  # userinfo
        ("https://xu.example.test:2096/sub/abc?x=1", "invalid_input"),
        ("https://xu.example.test:2096/sub/abc#x", "invalid_input"),
        ("https://xu.example.test:2096/sub/%61bc", "invalid_input"),  # ambiguous encoding
        ("https://xu.example.test:2096/sub/../abc", "invalid_input"),
        ("ftp://xu.example.test:2096/sub/abc", "invalid_input"),
    ],
)
def test_link_detection_refuses_anything_not_exactly_registered(link, code):
    xui_panel = _connection(check_bases([XUI_BASE], []))
    with pytest.raises(ImportRefused) as refused:
        match_link(link, [xui_panel])
    assert refused.value.code == code


def test_bases_are_normalized_and_overlaps_are_refused():
    assert check_bases(["HTTPS://Sub.Example.Test:443/a/", "http://h.example.test:80/x"], []) == [
        "https://sub.example.test/a/",
        "http://h.example.test/x/",
    ]
    assert check_bases(["https://a.example.test/s", "https://a.example.test/s/"], []) == [
        "https://a.example.test/s/"
    ]
    for bases, others in (
        (["https://a.example.test/s/", "https://a.example.test/s/t/"], []),  # one inside other
        (["http://a.example.test/s/"], ["https://a.example.test/s/"]),  # other connection
        (["https://a.example.test/"], ["https://a.example.test:443/x/"]),  # root covers all
    ):
        with pytest.raises(ValueError, match="Overlapping"):
            check_bases(bases, others)
    # Different ports never overlap; the same path on another port is another address.
    assert check_bases(["https://a.example.test:2096/s/"], ["https://a.example.test/s/"])
    for bad in ("https://u:p@a.example.test/s/", "https://a.example.test/s?x", "a.example.test"):
        with pytest.raises(ValueError):
            check_bases([bad], [])
    with pytest.raises(ValueError):
        check_bases([f"https://h{i}.example.test/" for i in range(11)], [])


def test_ss_config_is_parsed_as_xui_generates_it():
    for link in (
        ss_link(),
        ss_link(host="server.example.test", name="any name"),
        ss_link().replace("%2F", "/"),
        # URL-safe base64 without padding (other clients' re-exports)
        "ss://"
        + base64.urlsafe_b64encode(f"aes-256-gcm:{CLIENT_KEY}".encode()).decode().rstrip("=")
        + "@[2001:db8::1]:21002/?type=tcp#x",
    ):
        config = parse_ss(link)
        assert (config.method, config.key, config.port) == ("aes-256-gcm", CLIENT_KEY, 21002)
    two = base64.b64encode(f"2022-blake3-aes-256-gcm:{SERVER_KEY}:{CLIENT_KEY}".encode()).decode()
    chacha = base64.b64encode(b"chacha20-ietf-poly1305:key").decode()
    whole = base64.b64encode(f"aes-256-gcm:{CLIENT_KEY}@192.0.2.10:21002".encode()).decode()
    for link, code in (
        (f"ss://{two}@192.0.2.10:21002", "unsupported_config"),
        (f"ss://{chacha}@192.0.2.10:21002", "unsupported_config"),
        (f"ss://{whole}#old-form", "unsupported_config"),
        (ss_link().replace("?type=tcp", "?type=tcp&plugin=v2ray"), "unsupported_config"),
        (ss_link().replace("type=tcp", "type=ws"), "unsupported_config"),
        ("ss://not base64@192.0.2.10:21002", "invalid_input"),
        ("ss://!!!@192.0.2.10:21002", "invalid_input"),
        (ss_link().replace(":21002", ""), "invalid_input"),
    ):
        with pytest.raises(ImportRefused) as refused:
            parse_ss(link)
        assert refused.value.code == code


# ------------------------------------------------------------------------ helpers


def money(engine) -> tuple[object, ...]:
    """Every financial figure the reports, ledger, wallets and stock show."""
    with Session(engine) as s:
        board = business_reports.dashboard(s)
        costs = business_reports.load_costs(s)
        end = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        week = business_reports.period(
            s, costs, end - timedelta(days=7), end + timedelta(days=1), "week", month=False
        )
        periods = [board.today, board.yesterday, board.month, board.previous_month_same_span, week]
        counts = tuple(
            s.scalar(select(func.count()).select_from(model))
            for model in (
                ServiceOrder,
                OrderSettlement,
                OrderFunding,
                PaymentAttempt,
                AmountReservation,
                JournalEntry,
                JournalLine,
                WalletHold,
                ReferralCommission,
                RefundCase,
                InventoryReservation,
                ManualService,
                TrialGrant,
                TestGrant,
                ProviderOperation,
            )
        )
        ledger = s.scalar(select(func.coalesce(func.sum(JournalLine.amount_rials), 0)))
        stock = tuple(s.execute(select(ProductInventory).order_by(ProductInventory.product_id)))
        return (
            [(p.sales, p.refunds, p.commissions, p.profit) for p in periods],
            board.profit,
            counts,
            ledger,
            repr(stock),
        )


def set_bases(engine, owner, connection_id: UUID, bases: list[str]) -> None:
    with Session(engine) as s, s.begin():
        provider_config.set_subscription_bases(
            s, owner.principal, connection_id, provider_config.SubscriptionBasesInput(bases=bases)
        )


def manual_client(panel, *, total=100 * GIB, used=36 * GIB, expiry_ms=None, enable=True) -> None:
    """A client the panel admin made by hand before the bot (no ownership comment)."""
    expiry = (
        expiry_ms
        if expiry_ms is not None
        else int((datetime.now(UTC) + timedelta(days=18)).timestamp() * 1000)
    )
    panel.clients.append(
        {
            "method": "aes-256-gcm",
            "password": CLIENT_KEY,
            "email": EMAIL,
            "limitIp": 0,
            "totalGB": total,
            "expiryTime": expiry,
            "enable": enable,
            "tgId": 0,
            "subId": SUB_ID,
            "comment": "sold by hand",
            "reset": 0,
            "created_at": CREATED_MS,
            "updated_at": CREATED_MS,
        }
    )
    row = panel.row(panel.clients[-1])
    row.update(down=used, allTime=used, lastOnline=CREATED_MS + 1000)
    panel.rows[EMAIL] = row


def add(engine, actor, text, factory=None):
    return asyncio.run(service_import.add_service(engine, actor, text, factory))


@pytest.fixture(autouse=True)
def fresh_window():
    service_import._attempts.clear()
    yield
    service_import._attempts.clear()


# ------------------------------------------------------------------------ X-UI


def test_xui_link_and_config_add_the_same_client_once_without_any_change(
    engine, data, xui, phase2_owner, bootstrap_config
):
    panel, _, group_id, _, connection_id = xui
    manual_client(panel)
    set_bases(engine, phase2_owner, connection_id, [XUI_BASE])
    before_panel = copy.deepcopy((panel.clients, panel.rows))
    before = money(engine)

    added = add(engine, data.actor, f"http://XU.example.test:2096/sub/{SUB_ID}")
    assert not added.existing
    with Session(engine) as s:
        sub = s.get(Subscription, added.subscription_id)
        term = s.get(SubscriptionTerm, sub.confirmed_term_id)
        binding = s.get(ProviderBinding, sub.id)
        assert (sub.kind, sub.state, sub.user_id) == ("paid", "active", data.actor.user_id)
        assert sub.imported_at is not None and sub.activation_at is None  # never invented
        assert sub.provider_group_id == group_id and sub.provider_account_id == EMAIL
        assert abs(sub.expiry_at.timestamp() * 1000 - panel.client(EMAIL)["expiryTime"]) < 1
        assert (term.grant_kind, term.resulting_bytes, term.duration_seconds) == (
            "imported",
            100 * GIB,
            None,
        )
        assert term.product_version_id is None and term.source_ref == sub.id
        assert binding.operation_id is None and binding.ownership_marker == f"imported:{CREATED_MS}"
        assert s.get(ProviderPoll, sub.id) is not None

    # Same client again through its ss:// config (IP, changed name) or HTTPS: no second record.
    for again in (ss_link(), f"https://xu.example.test:2096/sub/{SUB_ID}"):
        repeated = add(engine, data.actor, again)
        assert repeated.existing and repeated.subscription_id == added.subscription_id
    # Another customer never takes it over and learns nothing about the owner.
    with pytest.raises(ImportRefused) as refused:
        add(engine, data.recipient, ss_link())
    assert refused.value.code == "taken"

    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(Subscription)) == 1
    # Nothing on the panel changed: only reads (login is the panel's own form post).
    assert (panel.clients, panel.rows) == before_panel
    assert not [r for r in panel.calls if r.method == "POST" and "/panel/api/" in r.url.path]
    # Exactly zero financial effect.
    assert money(engine) == before

    # The existing service page: 64 GiB of 100 GiB left, the same expiry, a working link.
    from flexvpn.telegram_bot.domain import BotDomain

    view = BotDomain(engine, bootstrap_config).service(data.actor, added.subscription_id)
    assert (view.state, view.remaining_bytes) == ("active", 64 * GIB)
    assert view.purchased_bytes == 100 * GIB and view.plan_name is None
    links = asyncio.run(service_lifecycle.access_link(engine, data.actor, added.subscription_id))
    assert links.subscription.get_secret_value().endswith(SUB_ID)
    assert links.config.get_secret_value().startswith("ss://")

    # A real renewal afterwards is the only financial record, with usage and rights carried.
    _, op = renew(engine, data, added.subscription_id, "renew-imported")
    assert op.status == "succeeded"
    client = panel.client(EMAIL)
    purchased = client["totalGB"] - 100 * GIB
    assert purchased > 0 and panel.rows[EMAIL]["down"] == 36 * GIB  # usage kept
    assert client["comment"] == "sold by hand" and client["created_at"] == CREATED_MS
    after = money(engine)
    assert after != before and after[2][0] == before[2][0] + 1  # one renewal order only
    with Session(engine) as s:
        renewed = s.get(Subscription, added.subscription_id)
        assert renewed.state == "active" and renewed.activation_at is None
        assert s.scalar(select(func.count()).select_from(RefundCase)) == 0


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"total": 0}, "unsupported_service"),  # unlimited quota
        ({"expiry_ms": 0}, "unsupported_service"),  # unlimited validity
        ({"enable": False}, "unsupported_service"),  # disabled by the admin
    ],
)
def test_unsupported_xui_services_are_refused_with_a_reason(
    engine, data, xui, phase2_owner, change, code
):
    panel, *_, connection_id = xui
    manual_client(panel, **change)
    set_bases(engine, phase2_owner, connection_id, [XUI_BASE])
    with pytest.raises(ImportRefused) as refused:
        add(engine, data.actor, f"https://xu.example.test:2096/sub/{SUB_ID}")
    assert refused.value.code == code
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(Subscription)) == 0


def test_unknown_ambiguous_and_unreachable_xui_lookups_add_nothing(engine, data, xui, phase2_owner):
    panel, *_, connection_id = xui
    manual_client(panel)
    set_bases(engine, phase2_owner, connection_id, [XUI_BASE])
    for text, code in (
        ("https://xu.example.test:2096/sub/unknownsub", "not_found"),
        (ss_link(base64.b64encode(b"x" * 32).decode()), "not_found"),
        ("https://other.example.test/sub/abc", "unknown_address"),
        ("hello", "invalid_input"),
    ):
        with pytest.raises(ImportRefused) as refused:
            add(engine, data.actor, text)
        assert refused.value.code == code
    # A copied key (two clients with the same key and port) is never guessed.
    panel.clients.append({**panel.client(EMAIL), "email": "copy-1", "subId": "other"})
    with pytest.raises(ImportRefused) as refused:
        add(engine, data.actor, ss_link())
    assert refused.value.code == "ambiguous"
    panel.clients.pop()
    panel.offline = True
    with pytest.raises(ImportRefused) as refused:
        add(engine, data.actor, ss_link())
    assert refused.value.code == "panel_unavailable"
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(Subscription)) == 0


def test_recreated_client_is_never_taken_for_the_added_one(engine, data, xui, phase2_owner):
    panel, *_, connection_id = xui
    manual_client(panel)
    set_bases(engine, phase2_owner, connection_id, [XUI_BASE])
    added = add(engine, data.actor, ss_link())
    with Session(engine) as s:
        binding = s.get(ProviderBinding, added.subscription_id)
        s.expunge(binding)
    from flexvpn import xui_service

    asyncio.run(xui_service.read_owned(xui_service.slot_origin(), xui_service.SECRET_REF, binding))
    panel.client(EMAIL)["created_at"] = CREATED_MS + 5  # deleted and made again by the admin
    with pytest.raises(provisioning.ProviderError) as error:
        asyncio.run(
            xui_service.read_owned(xui_service.slot_origin(), xui_service.SECRET_REF, binding)
        )
    assert error.value.code.value == "conflict"


def test_concurrent_additions_make_one_record(engine, data, xui, phase2_owner):
    panel, *_, connection_id = xui
    manual_client(panel)
    set_bases(engine, phase2_owner, connection_id, [XUI_BASE])
    link = f"https://xu.example.test:2096/sub/{SUB_ID}"

    async def race(actors):
        return await asyncio.gather(
            *(service_import.add_service(engine, actor, link) for actor in actors),
            return_exceptions=True,
        )

    same = asyncio.run(race([data.actor, data.actor, data.actor]))
    assert len({item.subscription_id for item in same}) == 1
    assert sum(not item.existing for item in same) == 1
    other = asyncio.run(race([data.recipient, data.recipient]))
    assert all(isinstance(item, ImportRefused) and item.code == "taken" for item in other)
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(Subscription)) == 1
        assert s.scalar(select(func.count()).select_from(ProviderBinding)) == 1


@pytest.mark.parametrize(
    ("ended_ago", "late"), [(timedelta(hours=1), False), (timedelta(days=30), True)]
)
def test_added_service_follows_the_same_end_policy_as_a_bought_one(
    engine, data, xui, phase2_owner, ended_ago, late
):
    """Owner decision 2026-12-02: end notices, reminders and automatic removal are the same
    as for a bought service; an end found late (ended before it was added) gets the existing
    backlog treatment: no old notice and a fresh, spread grace instead of a sudden removal."""
    panel, *_, connection_id = xui
    manual_client(panel, expiry_ms=int((datetime.now(UTC) - ended_ago).timestamp() * 1000))
    set_bases(engine, phase2_owner, connection_id, [XUI_BASE])
    added = add(engine, data.actor, ss_link())
    service_end.run(engine)
    with Session(engine) as s:
        sub = s.get(Subscription, added.subscription_id)
        cycle = s.get(ServiceEndCycle, (sub.id, sub.confirmed_term_id))
        notices = s.scalar(
            select(func.count())
            .select_from(OutboxEvent)
            .where(OutboxEvent.event_type == "subscription.expired")
        )
        assert sub.state == "expired" and cycle is not None and cycle.cause == "expiry"
        assert cycle.removal_requested_at is None  # nothing is removed at once
        if late:
            assert cycle.reminders_done == 1 and notices == 0
            assert cycle.grace_from > datetime.now(UTC) - timedelta(minutes=5)
        else:
            assert cycle.grace_from == sub.expiry_at and notices == 1


# ------------------------------------------------------------------------ PasarGuard


class TokenPanel(PasarGuardPanel):
    """The synthetic PasarGuard panel plus its public `/sub/{token}/info` (v5.4.1)."""

    def __init__(self) -> None:
        super().__init__()
        self.info_requests: list[httpx.Request] = []

    def handle(self, request):
        if request.url.path.startswith("/sub/"):
            self.info_requests.append(request)
            assert "x-api-key" not in request.headers  # the API key never goes there
            assert request.url.host == "vpn.example.test"  # the connection's own origin
            token = request.url.path.removeprefix("/sub/").removesuffix("/info")
            user = next((u for u in self.users.values() if u["id"] == 5), None)
            if token != PG_TOKEN or user is None:
                return httpx.Response(404, json={"detail": "Not Found"})
            return httpx.Response(200, json={**user, "proxy_settings": {"x": "secret"}})
        return super().handle(request)


def pg_user(panel: TokenPanel, **changes: object) -> None:
    now = datetime.now(UTC)
    user = {
        "id": 5,
        "username": "olduser",
        "status": "active",
        "used_traffic": 36 * GIB,
        "lifetime_used_traffic": 36 * GIB,
        "data_limit": 100 * GIB,
        "data_limit_reset_strategy": "no_reset",
        "expire": (now + timedelta(days=18)).isoformat(),
        "created_at": (now - timedelta(days=12)).isoformat(),
        "online_at": (now - timedelta(hours=1)).isoformat(),
        "on_hold_expire_duration": None,
        "on_hold_timeout": None,
        "subscription_url": "https://pg.example.test/sub/fresh-token-each-read",
        "group_ids": [9],
        "note": "sold by hand",
        "next_plan": None,
        **changes,
    }
    panel.users[str(user["username"])] = user  # the synthetic panel keys users by name


def pg_connection(engine) -> UUID:
    with Session(engine) as s:
        return s.scalar(
            select(ProviderConnection.id).where(ProviderConnection.provider_type == "pasarguard")
        )


def test_pasarguard_token_is_validated_by_the_panel_and_the_account_added_once(
    engine, data, phase2_owner
):
    panel = TokenPanel()
    pg_user(panel)
    set_bases(engine, phase2_owner, pg_connection(engine), [PG_BASE])
    before_user = copy.deepcopy(panel.users)
    before = money(engine)
    added = add(engine, data.actor, f"http://pg.example.test/sub/{PG_TOKEN}", panel.factory)
    with Session(engine) as s:
        sub = s.get(Subscription, added.subscription_id)
        binding = s.get(ProviderBinding, sub.id)
        assert (sub.state, sub.provider_account_id, binding.username) == ("active", "5", "olduser")
        assert binding.group_external_id == "9" and binding.ownership_marker.startswith("imported:")
    assert panel.users == before_user and panel.writes == panel.posts == 0
    assert money(engine) == before
    # A fresh read of the same account (another token each time) is the same service.
    again = add(engine, data.actor, f"https://pg.example.test/sub/{PG_TOKEN}/", panel.factory)
    assert again.existing and again.subscription_id == added.subscription_id

    # Revoked or forged tokens are refused by the panel itself.
    with pytest.raises(ImportRefused) as refused:
        add(engine, data.recipient, "https://pg.example.test/sub/" + "A" * 40, panel.factory)
    assert refused.value.code == "not_found"

    # The poll keeps the account only while it is the same one (recreated: conflict).
    with Session(engine) as s, s.begin():
        s.get(ProviderPoll, added.subscription_id).next_poll_at = datetime.now(UTC)
    assert asyncio.run(provisioning.poll_subscription(engine, added.subscription_id, panel.factory))
    panel.users["olduser"]["created_at"] = datetime.now(UTC).isoformat()
    with Session(engine) as s, s.begin():
        s.get(ProviderPoll, added.subscription_id).next_poll_at = datetime.now(UTC)
    with pytest.raises(provisioning.ProviderError):
        asyncio.run(provisioning.poll_subscription(engine, added.subscription_id, panel.factory))


@pytest.mark.parametrize(
    "change",
    [
        {"group_ids": [9, 10]},  # several groups
        {"data_limit_reset_strategy": "month"},  # periodic reset
        {"data_limit": None},  # unlimited
        {"status": "disabled"},
        {
            "status": "on_hold",
            "expire": None,
            "on_hold_expire_duration": 86400,
            "used_traffic": 0,
            "lifetime_used_traffic": 0,
            "on_hold_timeout": (datetime.now(UTC) + timedelta(days=3)).isoformat(),
        },
    ],
)
def test_unsupported_pasarguard_accounts_are_refused(engine, data, phase2_owner, change):
    panel = TokenPanel()
    pg_user(panel, **change)
    set_bases(engine, phase2_owner, pg_connection(engine), [PG_BASE])
    with pytest.raises(ImportRefused) as refused:
        add(engine, data.actor, f"https://pg.example.test/sub/{PG_TOKEN}", panel.factory)
    assert refused.value.code == "unsupported_service"


def test_on_hold_pasarguard_account_keeps_waiting(engine, data, phase2_owner):
    panel = TokenPanel()
    pg_user(
        panel,
        status="on_hold",
        expire=None,
        on_hold_expire_duration=30 * 86400,
        used_traffic=0,
        lifetime_used_traffic=0,
        online_at=None,
    )
    set_bases(engine, phase2_owner, pg_connection(engine), [PG_BASE])
    added = add(engine, data.actor, f"https://pg.example.test/sub/{PG_TOKEN}", panel.factory)
    with Session(engine) as s:
        sub = s.get(Subscription, added.subscription_id)
        term = s.get(SubscriptionTerm, sub.confirmed_term_id)
        assert sub.state == "on_hold" and sub.expiry_at is None and sub.activation_at is None
        assert term.duration_seconds == 30 * 86400  # the panel's own waiting duration
    assert panel.users["olduser"]["status"] == "on_hold"  # adding never starts the validity


def test_subscription_bases_are_managed_with_provider_permission_and_audit(
    engine, data, xui, phase2_owner
):
    *_, connection_id = xui
    set_bases(engine, phase2_owner, connection_id, [XUI_BASE, "http://old.example.test/s/"])
    with Session(engine) as s:
        assert s.get(ProviderConnection, connection_id).subscription_bases == [
            "https://xu.example.test:2096/sub/",
            "http://old.example.test/s/",
        ]
    with pytest.raises(Exception, match="subscription_base_overlap"):
        set_bases(engine, phase2_owner, pg_connection(engine), ["https://xu.example.test:2096/"])
    with pytest.raises(Exception, match="subscription_base_invalid"):
        set_bases(engine, phase2_owner, connection_id, ["https://x.example.test/s?q"])


# ------------------------------------------------------------------------ the bot


def test_bot_offers_adding_in_my_services_and_shows_the_existing_service_page(
    engine, phase_data, fsm_storage, monkeypatch
):
    customer = 700000001
    calls: list[str] = []

    async def add_previous(actor, text):
        calls.append(text)
        if text == "wrong":
            raise ImportRefused("not_found")
        return service_import.Added(phase_data.first_service, existing=False)

    monkeypatch.setattr(phase_data.domain, "add_previous_service", add_previous)

    async def scenario() -> None:
        h = Harness(engine, phase_data.domain)
        await h.press(customer, "menu:services")
        assert "svc-add" in h.buttons()
        await h.press(customer, "svc-add")
        assert "لینک اشتراک یا کانفیگ Shadowsocks سرویس قبلی خود را ارسال کنید." in h.last_text()
        await h.text(customer, "wrong")
        assert "سرویسی با این لینک پیدا نشد" in h.last_text()
        assert not h.session.named("DeleteMessage")  # a failed attempt can be corrected
        await h.text(customer, ss_link())
        await ui.settle()
        text = h.last_text()
        assert "سرویس شما با موفقیت اضافه شد." in text
        assert CLIENT_KEY not in text and "ss://" not in text  # the config is never repeated
        assert any(b.startswith("svc-link:") for b in h.buttons())  # the existing service page
        assert h.session.named("DeleteMessage")  # the sent config does not stay in the chat
        await h.text(customer, "after")  # the step is over: no second lookup
        assert calls == ["wrong", ss_link()]

    asyncio.run(scenario())


def test_added_pasarguard_account_with_any_panel_username_is_managed_by_its_id(
    engine, data, phase2_owner
):
    """A name the panel allows but the bot never makes (capitals, dot, @, 60 characters) never
    breaks later management: every operation reads the added account by its numeric id."""
    from uuid import uuid4

    from flexvpn import subscriptions

    name = "Old.Customer@shop-" + "x" * 42
    panel = TokenPanel()
    pg_user(panel, username=name)
    set_bases(engine, phase2_owner, pg_connection(engine), [PG_BASE])
    sid = add(engine, data.actor, f"https://pg.example.test/sub/{PG_TOKEN}", panel.factory)
    sid = sid.subscription_id
    with Session(engine) as s:
        assert s.get(ProviderBinding, sid).username == name
    for request, state in (
        (subscriptions.request_disable, "disabled"),
        (subscriptions.request_enable, "active"),
    ):
        with Session(engine) as s, s.begin():
            op = request(s, phase2_owner.principal, sid, uuid4()).id
        asyncio.run(provisioning.execute_operation(engine, op, panel.factory))
        with Session(engine) as s:
            assert s.get(ProviderOperation, op).status == "succeeded"
            assert s.get(Subscription, sid).state == state
    assert not [p for _, p in panel.requests if p.startswith("/api/user/by-username/")]
    with Session(engine) as s, s.begin():
        service_lifecycle.request_deletion(s, data.actor, sid)
    assert asyncio.run(service_lifecycle.revoke_provider(engine, sid, panel.factory)) == "succeeded"
    assert not panel.users  # the same account, deleted by its id
