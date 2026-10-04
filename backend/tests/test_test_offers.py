import re
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_admin_sessions import CSRF, issue_test_admin

from flexvpn import provider_config
from flexvpn import test_offers as domain
from flexvpn.admin_auth import ADMIN_COOKIE
from flexvpn.customer_controls import Channel, ChannelConfiguration, save_configuration, set_block
from flexvpn.identity import VerifiedCustomerPrincipal, link_telegram_identity
from flexvpn.models import (
    Admin,
    AdminAuditLog,
    AdminSession,
    OutboxEvent,
    ProvisioningProfile,
    User,
)
from flexvpn.models import (
    TestGrant as Grant,
)
from flexvpn.models import (
    TestOfferReset as Reset,
)


@pytest.fixture
def foundation(engine, phase2_owner):
    with Session(engine) as s, s.begin():
        user = link_telegram_identity(s, telegram_id=100000009).user_id
        connection = provider_config.create_connection(
            s,
            phase2_owner.principal,
            provider_config.ConnectionInput(
                name="synthetic", endpoint="https://panel.example.test", secret_ref="secret://test"
            ),
        )
        group = provider_config.create_group(
            s,
            phase2_owner.principal,
            connection.id,
            provider_config.GroupInput(name="synthetic", external_id="9"),
        )
        profile = domain.save_profile(
            s,
            phase2_owner.principal,
            domain.ProfileInput(
                label="Admin target",
                provider_connection_id=connection.id,
                provider_group_id=group.id,
            ),
        )
        offers = [
            domain.create_offer(
                s,
                phase2_owner.principal,
                domain.CreateOfferInput(
                    terms=domain.TermsInput(
                        display_name=f"Offer {i}",
                        profile_id=profile.id,
                        traffic_bytes=1_000_000_000,
                        duration_seconds=86400,
                    )
                ),
            ).id
            for i in range(3)
        ]
        return user, profile.id, offers


def claim(engine, user, offer, source=None):
    with Session(engine) as s, s.begin():
        return domain.claim(
            s, VerifiedCustomerPrincipal(user), offer, source_id=source or uuid4()
        ).id


def test_once_each_replay_reset_one_all_and_history(engine, phase2_owner, foundation):
    user, profile, offers = foundation
    source = uuid4()
    first = claim(engine, user, offers[0], source)
    assert claim(engine, user, offers[0], source) == first
    for offer in offers[1:]:
        claim(engine, user, offer)
    with pytest.raises(ValueError, match="already claimed"):
        claim(engine, user, offers[0])
    with Session(engine) as s, s.begin():
        a = domain.reset(
            s, phase2_owner.principal, user, offer_id=offers[0], reason="Approved reset", key="one"
        )
        assert a == domain.reset(
            s, phase2_owner.principal, user, offer_id=offers[0], reason="Approved reset", key="one"
        )
    claim(engine, user, offers[0])
    with pytest.raises(ValueError):
        claim(engine, user, offers[1])
    with Session(engine) as s, s.begin():
        domain.reset(
            s, phase2_owner.principal, user, offer_id=None, reason="Approved all", key="all"
        )
    for offer in offers:
        claim(engine, user, offer)
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(Grant)) == 7
        assert s.scalar(select(func.count()).select_from(Reset)) == 2
        assert (
            s.scalar(
                select(func.count())
                .select_from(OutboxEvent)
                .where(OutboxEvent.event_type == "test_grant.fulfillment_requested")
            )
            == 7
        )
        assert (
            s.scalar(
                select(func.count())
                .select_from(AdminAuditLog)
                .where(AdminAuditLog.action == "test_offer.reset")
            )
            == 2
        )
        assert s.execute(text("SELECT count(*) FROM subscriptions")).scalar() == 0
        assert s.execute(text("SELECT count(*) FROM provider_operations")).scalar() == 0


def test_version_and_target_snapshots_survive_remapping(engine, phase2_owner, foundation):
    user, profile, offers = foundation
    first = claim(engine, user, offers[0])
    with Session(engine) as s, s.begin():
        p = s.get(ProvisioningProfile, profile)
        domain.save_profile(
            s,
            phase2_owner.principal,
            domain.ProfileInput(label="Changed", provider_connection_id=p.provider_connection_id),
            profile,
        )
        domain.publish_terms(
            s,
            phase2_owner.principal,
            offers[0],
            domain.TermsInput(
                display_name="Changed", profile_id=profile, traffic_bytes=50, duration_seconds=120
            ),
        )
        domain.reset(
            s, phase2_owner.principal, user, offer_id=offers[0], reason="Approved", key="reset"
        )
    second = claim(engine, user, offers[0])
    with Session(engine) as s:
        a, b = s.get(Grant, first), s.get(Grant, second)
        assert (a.traffic_bytes, a.duration_seconds) == (1_000_000_000, 86400)
        assert (b.traffic_bytes, b.duration_seconds) == (50, 120)
        assert a.provider_group_id is not None and b.provider_group_id is None
        assert a.version_id != b.version_id


def parallel(actions):
    barrier = Barrier(len(actions))

    def run(action):
        barrier.wait(timeout=10)
        try:
            return action()
        except (ValueError, PermissionError):
            return None

    with ThreadPoolExecutor(max_workers=len(actions)) as pool:
        return list(pool.map(run, actions))


def test_real_postgresql_same_offer_race(engine, foundation):
    user, _, offers = foundation
    results = parallel([lambda: claim(engine, user, offers[0]) for _ in range(6)])
    assert len([r for r in results if r]) == 1
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(Grant)) == 1


def test_real_postgresql_different_offer_race(engine, foundation):
    user, _, offers = foundation
    results = parallel([lambda o=o: claim(engine, user, o) for o in offers])
    assert all(results) and len(set(results)) == 3


@pytest.mark.parametrize("all_offers", [False, True])
def test_real_postgresql_reset_claim_race(engine, phase2_owner, foundation, all_offers):
    user, _, offers = foundation
    claim(engine, user, offers[0])

    def reset():
        with Session(engine) as s, s.begin():
            return domain.reset(
                s,
                phase2_owner.principal,
                user,
                offer_id=None if all_offers else offers[0],
                reason="Race",
                key="race",
            )

    results = parallel([reset] + [lambda: claim(engine, user, offers[0]) for _ in range(4)])
    assert results[0]
    assert len([r for r in results[1:] if r]) <= 1
    with Session(engine) as s:
        rows = list(s.scalars(select(Grant).order_by(Grant.reset_generation)))
        assert [g.reset_generation for g in rows] in ([0], [0, 1])
    if len(rows) == 1:
        claim(engine, user, offers[0])
    with pytest.raises(ValueError):
        claim(engine, user, offers[0])


@pytest.mark.parametrize("gate", ["offer", "profile", "blocked", "inactive", "membership", "age"])
def test_gates_reject_concurrent_claims(engine, phase2_owner, foundation, gate):
    user, profile, offers = foundation
    with Session(engine) as s, s.begin():
        if gate == "offer":
            domain.manage_offer(
                s, phase2_owner.principal, offers[0], domain.OfferInput(enabled=False)
            )
        elif gate == "profile":
            s.get(ProvisioningProfile, profile).enabled = False
        elif gate == "blocked":
            set_block(
                s,
                phase2_owner.principal,
                key="block",
                user_id=user,
                blocked=True,
                reason="Synthetic",
            )
        elif gate == "inactive":
            s.get(User, user).is_active = False
        elif gate == "membership":
            save_configuration(
                s,
                phase2_owner.principal,
                key="gate",
                data=ChannelConfiguration(
                    enabled=True,
                    channels=[
                        Channel(
                            chat_id=-100123, title="Synthetic", join_url="https://t.me/synthetic"
                        )
                    ],
                ),
            )
        else:
            domain.publish_terms(
                s,
                phase2_owner.principal,
                offers[0],
                domain.TermsInput(
                    display_name="Age",
                    profile_id=profile,
                    traffic_bytes=1,
                    duration_seconds=1,
                    policy=domain.Policy(min_account_age_seconds=3600),
                ),
            )
    assert parallel([lambda: claim(engine, user, offers[0]) for _ in range(2)]) == [None, None]
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(Grant)) == 0


def test_source_conflict_unverified_principal_and_rollback(engine, foundation):
    user, _, offers = foundation
    source = uuid4()
    claim(engine, user, offers[0], source)
    with pytest.raises(ValueError, match="Source"):
        claim(engine, user, offers[1], source)
    with pytest.raises(TypeError), Session(engine) as s, s.begin():
        domain.claim(s, user, offers[1], source_id=uuid4())
    with pytest.raises(RuntimeError), Session(engine) as s, s.begin():
        domain.claim(s, VerifiedCustomerPrincipal(user), offers[1], source_id=uuid4())
        raise RuntimeError("Rollback")
    claim(engine, user, offers[1])


@pytest.mark.parametrize("table", ["test_grants", "test_offer_versions", "test_offer_resets"])
@pytest.mark.parametrize("operation", ["UPDATE", "DELETE"])
def test_immutable_history(engine, phase2_owner, foundation, table, operation):
    user, _, offers = foundation
    claim(engine, user, offers[0])
    with Session(engine) as s, s.begin():
        domain.reset(s, phase2_owner.principal, user, offer_id=None, reason="Reset", key="all")
    statement = f"DELETE FROM {table}" if operation == "DELETE" else f"UPDATE {table} SET id=id"
    with pytest.raises(DBAPIError), engine.begin() as c:
        c.execute(text(statement))


def test_database_rejects_fabricated_generation_and_terms(engine, foundation):
    user, _, offers = foundation
    gid = claim(engine, user, offers[0])
    with Session(engine) as s:
        grant = s.get(Grant, gid)
        values = {c.name: getattr(grant, c.name) for c in Grant.__table__.columns}
    values.update(id=uuid4(), source_id=uuid4(), reset_generation=1)
    with pytest.raises(DBAPIError, match="Stale test allowance"), engine.begin() as c:
        c.execute(Grant.__table__.insert().values(**values))
    values.update(reset_generation=0, traffic_bytes=7)
    with pytest.raises(DBAPIError, match="frozen terms"), engine.begin() as c:
        c.execute(Grant.__table__.insert().values(**values))


@pytest.mark.parametrize("credential", ["none", "customer", "no_permission", "revoked", "inactive"])
def test_all_new_admin_routes_fail_closed(engine, phase2_browser, credential):
    paths = {
        p: m
        for p, m in phase2_browser.get("/openapi.json").json()["paths"].items()
        if p.startswith(("/admin/test-", "/admin/provisioning-profiles"))
    }
    assert len(paths) >= 9
    if credential in {"no_permission", "revoked", "inactive"}:
        issued = issue_test_admin(engine)
        phase2_browser.cookies.set(ADMIN_COOKIE, issued.credential.get_secret_value())
        with Session(engine) as s, s.begin():
            if credential == "revoked":
                s.execute(
                    update(AdminSession)
                    .where(AdminSession.id == issued.principal.session_id)
                    .values(revoked_at=func.now())
                )
            if credential == "inactive":
                s.get(Admin, issued.principal.admin_id).is_active = False
    else:
        phase2_browser.cookies.clear()
        if credential == "customer":
            phase2_browser.cookies.set(ADMIN_COOKIE, "fvcs_" + "x" * 43)
    for path, methods in paths.items():
        for method in methods:
            response = phase2_browser.request(
                method,
                re.sub(r"\{[^}]+\}", str(uuid4()), path),
                json={},
                headers={**CSRF, "Idempotency-Key": str(uuid4())},
            )
            assert response.status_code == (403 if credential == "no_permission" else 401), (
                path,
                response.text,
            )


def test_admin_reads_csrf_and_reset_api(engine, phase2_owner, phase2_browser, foundation):
    user, profile, offers = foundation
    claim(engine, user, offers[0])
    assert phase2_browser.get("/admin/provisioning-profiles").status_code == 200
    detail = phase2_browser.get(f"/admin/test-offers/{offers[0]}").json()
    assert detail["terms"]["traffic_bytes"] == 1_000_000_000
    endpoint = f"/admin/test-offers/{offers[0]}/users/{user}/reset"
    assert (
        phase2_browser.post(
            endpoint, json={"reason": "Synthetic"}, headers={"Idempotency-Key": "reset"}
        ).status_code
        == 403
    )
    for _ in range(2):
        assert (
            phase2_browser.post(
                endpoint, json={"reason": "Synthetic"}, headers={**CSRF, "Idempotency-Key": "reset"}
            ).status_code
            == 200
        )
    assert len(phase2_browser.get(f"/admin/test-offer-resets/{user}").json()) == 1
    assert len(phase2_browser.get("/admin/test-grants").json()) == 1
    claim(engine, user, offers[0])


def test_disabled_provider_profile_can_be_disabled(engine, phase2_owner, foundation):
    from flexvpn.models import ProviderConnection

    user, profile, offers = foundation
    with Session(engine) as s, s.begin():
        p = s.get(ProvisioningProfile, profile)
        s.get(ProviderConnection, p.provider_connection_id).enabled = False
        s.flush()
        domain.save_profile(
            s,
            phase2_owner.principal,
            domain.ProfileInput(
                label="Disabled",
                enabled=False,
                provider_connection_id=p.provider_connection_id,
                provider_group_id=p.provider_group_id,
            ),
            profile,
        )
    with pytest.raises(ValueError):
        claim(engine, user, offers[0])
