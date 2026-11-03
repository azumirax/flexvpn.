from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from catalog_fixtures import publish_version
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import delete, func, inspect, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from flexvpn import provider_config as config
from flexvpn import subscriptions as domain
from flexvpn.access import PermissionCode
from flexvpn.admin_auth import ADMIN_COOKIE
from flexvpn.admin_sessions import IssuedAdminSession, VerifiedAdminPrincipal, create_admin_session
from flexvpn.catalog import (
    CategoryInput,
    ProductInput,
    VersionInput,
    create_category,
    create_product,
)
from flexvpn.models import (
    Admin,
    AdminAuditLog,
    AdminRole,
    ProductProviderMapping,
    ProductVersion,
    ProviderConnection,
    ProviderGroup,
    ProviderOperation,
    ProviderOperationEvent,
    ProvisioningProfile,
    Role,
    RolePermission,
    Subscription,
    SubscriptionEvent,
    SubscriptionTerm,
    TrialGrant,
    TrialPolicy,
    UsageSnapshot,
    User,
)
from flexvpn.providers.base import (
    VerifiedFirstConnection,
    VerifiedOperationSuccess,
    VerifiedUsageObservation,
)

GB = 1_000_000_000
CSRF = {"Origin": "https://admin.example.test", "X-FlexVPN-CSRF": "1"}
CONNECTION = dict(
    name="master",
    endpoint="https://vpn.example.test",
    secret_ref="secret://flexvpn/provider/master",
)
POLICY = dict(name="trial", traffic_bytes=GB, duration_days=2, max_per_user=1)


@dataclass(frozen=True)
class Seed:
    user: UUID
    product: UUID
    version: UUID
    connection: UUID
    group: UUID
    mapping: UUID
    policy: UUID


def seed(session: Session, owner: IssuedAdminSession, *, max_trials: int = 1) -> Seed:
    category = create_category(session, owner.principal, CategoryInput(name="standard"))
    product = create_product(
        session, owner.principal, category.id, ProductInput(name="regular plan")
    )
    connection = session.scalar(
        select(ProviderConnection).where(ProviderConnection.enabled)
    ) or config.create_connection(session, owner.principal, config.ConnectionInput(**CONNECTION))
    group = config.create_group(
        session,
        owner.principal,
        connection.id,
        config.GroupInput(name="all", external_id="fixture-group"),
    )
    profile_id = None
    modern = "profile_id" in {
        c["name"] for c in inspect(session.connection()).get_columns("product_provider_mappings")
    }
    if modern:
        group.verified_at = datetime.now(UTC)
        group.verified_origin = connection.endpoint
        profile = ProvisioningProfile(
            label="Synthetic subscription",
            provider_group_id=group.id,
            provider_connection_id=connection.id,
        )
        session.add(profile)
        session.flush()
        profile_id = profile.id
    version = publish_version(
        session,
        owner.principal,
        product.id,
        VersionInput(
            traffic_bytes=50 * GB,
            duration_days=30,
            selling_price_rials=500_000,
            cost_per_gb_rials=15_000,
            profile_id=profile_id,
        ),
    )
    mapping = (
        session.scalar(
            select(ProductProviderMapping).where(
                ProductProviderMapping.product_version_id == version.id
            )
        )
        if modern
        else config.create_mapping(session, owner.principal, version.id, group.id)
    )
    policy = config.create_trial_policy(
        session, owner.principal, config.TrialPolicyInput(**{**POLICY, "max_per_user": max_trials})
    )
    user = User()
    session.add(user)
    session.flush()
    return Seed(user.id, product.id, version.id, connection.id, group.id, mapping.id, policy.id)


def provision(session: Session, data: Seed) -> Subscription:
    sub = domain.prepare_paid_subscription(
        session, user_id=data.user, product_id=data.product, source_ref=uuid4()
    )
    op = session.scalar(
        select(ProviderOperation).where(ProviderOperation.subscription_id == sub.id)
    )
    assert op is not None
    domain.start_operation(session, op.id)
    domain.apply_verified_operation_success(
        session,
        VerifiedOperationSuccess(
            op.id, data.connection, f"account-{sub.id}", datetime.now(UTC), "fixture:provision"
        ),
    )
    return sub


def activate(session: Session, data: Seed) -> Subscription:
    sub = provision(session, data)
    domain.apply_verified_first_connection(
        session,
        VerifiedFirstConnection(
            sub.id, data.connection, sub.provider_account_id, datetime.now(UTC), "fixture:vpn-use"
        ),
    )
    return sub


def observe(
    session: Session,
    data: Seed,
    sub: Subscription,
    *,
    remaining: int = 12 * GB,
    when: datetime | None = None,
    ref: str = "fixture:usage",
    fresh_until: datetime | None = None,
) -> UsageSnapshot:
    now = when or datetime.now(UTC)
    return domain.append_verified_usage(
        session,
        VerifiedUsageObservation(
            sub.id,
            data.connection,
            sub.provider_account_id,
            remaining,
            now,
            fresh_until or now + timedelta(minutes=5),
            ref,
            used_bytes=38 * GB,
        ),
    )


def renew(
    session: Session, data: Seed, sub_id: UUID, *, key: UUID | None = None
) -> ProviderOperation:
    return domain.prepare_renewal(
        session,
        subscription_id=sub_id,
        product_id=data.product,
        source_ref=key or uuid4(),
        effective_at=datetime.now(UTC),
    )


def test_paid_creation_confirmation_and_actual_first_use(
    engine: Engine, phase2_owner: IssuedAdminSession
) -> None:
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
        sub = domain.prepare_paid_subscription(
            session, user_id=data.user, product_id=data.product, source_ref=uuid4()
        )
        assert sub.kind == "paid" and sub.state == "provisioning"
        assert sub.activation_at is None and sub.expiry_at is None and sub.confirmed_term_id is None
        op = session.scalar(
            select(ProviderOperation).where(ProviderOperation.subscription_id == sub.id)
        )
        assert op is not None
        term = session.get(SubscriptionTerm, op.term_id)
        assert term.grant_kind == "initial" and term.product_version_id == data.version
        assert term.resulting_bytes == 50 * GB and term.duration_days == 30
        domain.start_operation(session, op.id)
        domain.apply_verified_operation_success(
            session,
            VerifiedOperationSuccess(
                op.id, data.connection, "fixture-account", datetime.now(UTC), "fixture:created"
            ),
        )
        assert sub.state == "on_hold" and sub.kind == "paid"
        assert sub.activation_at is None and sub.expiry_at is None
        when = datetime.now(UTC)
        domain.apply_verified_first_connection(
            session,
            VerifiedFirstConnection(
                sub.id, data.connection, "fixture-account", when, "fixture:first-vpn-use"
            ),
        )
        assert sub.state == "active" and sub.activation_at == when
        assert sub.expiry_at == when + timedelta(days=30)
        assert session.get(SubscriptionTerm, term.id).effective_at == term.effective_at
        assert (
            list(
                session.scalars(
                    select(SubscriptionEvent.state).order_by(
                        SubscriptionEvent.created_at, SubscriptionEvent.id
                    )
                )
            ).count("active")
            == 1
        )
        assert set(session.scalars(select(SubscriptionEvent.state))) == {
            "provisioning",
            "on_hold",
            "active",
        }
        with pytest.raises(ValueError, match="transition"):
            domain.apply_verified_first_connection(
                session,
                VerifiedFirstConnection(
                    sub.id,
                    data.connection,
                    "fixture-account",
                    datetime.now(UTC),
                    "fixture:repeated",
                ),
            )


@pytest.mark.parametrize("kind", ["trial", "paid"])
def test_kind_is_not_an_operational_state(
    engine: Engine, phase2_owner: IssuedAdminSession, kind: str
) -> None:
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
    with Session(engine) as session, session.begin(), pytest.raises(IntegrityError):
        session.add(
            Subscription(
                user_id=data.user,
                kind=kind,
                state="trial",
                provider_connection_id=data.connection,
                provider_group_id=data.group,
            )
        )
        session.flush()


@pytest.mark.parametrize(
    "current,target",
    [
        ("active", "on_hold"),
        ("expired", "active"),
        ("disabled", "provisioning"),
        ("provisioning", "active"),
        ("error", "active"),
    ],
)
def test_invalid_transition_rejected(current: str, target: str) -> None:
    with pytest.raises(ValueError, match="transition"):
        domain.validate_transition(current, target)


@pytest.mark.parametrize(
    "claim",
    [
        {"first_connection": True},
        {"event": "subscription_url_fetch"},
        {"event": "config_import"},
        {"event": "bot_view"},
        {"event": "web_visit"},
    ],
)
def test_untrusted_claim_cannot_activate(
    engine: Engine, phase2_owner: IssuedAdminSession, claim: object
) -> None:
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
        sub = provision(session, data)
        with pytest.raises(TypeError, match="Verified"):
            domain.apply_verified_first_connection(session, claim)
        assert sub.state == "on_hold" and sub.activation_at is None and sub.expiry_at is None


@pytest.mark.parametrize("wrong", ["connection", "account", "timestamp"])
def test_verified_evidence_must_match_target(
    engine: Engine, phase2_owner: IssuedAdminSession, wrong: str
) -> None:
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
        sub = provision(session, data)
        evidence = VerifiedFirstConnection(
            sub.id, data.connection, sub.provider_account_id, datetime.now(UTC), "fixture:use"
        )
        if wrong == "connection":
            evidence = replace(evidence, provider_connection_id=uuid4())
        elif wrong == "account":
            evidence = replace(evidence, external_id="other")
        else:
            evidence = replace(evidence, connected_at=datetime.now(UTC) - timedelta(days=1))
        with pytest.raises(ValueError):
            domain.apply_verified_first_connection(session, evidence)
        assert sub.state == "on_hold" and sub.activation_at is None


def test_traffic_carryover_duration_reset_and_confirmed_state(
    engine: Engine, phase2_owner: IssuedAdminSession
) -> None:
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
        sub = activate(session, data)
        initial = session.get(SubscriptionTerm, sub.confirmed_term_id)
        old_id, old_expiry, first_activation = initial.id, sub.expiry_at, sub.activation_at
        old_terms = {
            column.name: getattr(initial, column.name)
            for column in SubscriptionTerm.__table__.columns
        }
        snapshot = observe(session, data, sub)
        effective = datetime.now(UTC)
        op = domain.prepare_renewal(
            session,
            subscription_id=sub.id,
            product_id=data.product,
            source_ref=uuid4(),
            effective_at=effective,
        )
        new = session.get(SubscriptionTerm, op.term_id)
        assert (
            new.carried_bytes == 12 * GB
            and new.traffic_bytes == 50 * GB
            and new.resulting_bytes == 62 * GB
        )
        assert new.intended_expiry_at == effective + timedelta(days=30)
        assert new.intended_expiry_at != old_expiry + timedelta(days=30)
        assert new.usage_snapshot_id == snapshot.id and new.product_version_id == data.version
        assert sub.confirmed_term_id == old_id and sub.expiry_at == old_expiry
        domain.start_operation(session, op.id)
        domain.apply_verified_operation_success(
            session,
            VerifiedOperationSuccess(
                op.id, data.connection, sub.provider_account_id, datetime.now(UTC), "fixture:renew"
            ),
        )
        assert sub.confirmed_term_id == new.id and sub.expiry_at == effective + timedelta(days=30)
        assert sub.activation_at == first_activation and sub.sync_status == "stale"
        historical = session.get(SubscriptionTerm, old_id)
        assert {
            column.name: getattr(historical, column.name)
            for column in SubscriptionTerm.__table__.columns
        } == old_terms
        assert session.scalar(select(func.count()).select_from(SubscriptionTerm)) == 2
        with pytest.raises(ValueError, match="Fresh"):
            renew(session, data, sub.id)


@pytest.mark.parametrize("remaining,traffic,days", [(12 * GB, 50 * GB, 30), (0, 1, 1)])
def test_provider_independent_renewal_calculation(remaining: int, traffic: int, days: int) -> None:
    now = datetime.now(UTC)
    total, expiry = domain.calculate_renewal(
        remaining_bytes=remaining, traffic_bytes=traffic, duration_days=days, effective_at=now
    )
    assert total == remaining + traffic and expiry == now + timedelta(days=days)


@pytest.mark.parametrize(
    "remaining,traffic,days",
    [(-1, 10, 30), (0, 0, 30), (True, 10, 30), (0, 1, 0), (2**63 - 1, 1, 30), (0, 1, 2**31 - 1)],
)
def test_bad_renewal_entitlement_rejected(remaining: int, traffic: int, days: int) -> None:
    with pytest.raises(ValueError):
        domain.calculate_renewal(
            remaining_bytes=remaining,
            traffic_bytes=traffic,
            duration_days=days,
            effective_at=datetime.now(UTC),
        )


@pytest.mark.parametrize("case", ["on_hold", "expired", "stale", "error", "old_usage"])
def test_pending_provider_cases_are_blocked(
    engine: Engine, phase2_owner: IssuedAdminSession, case: str
) -> None:
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
        sub = provision(session, data) if case == "on_hold" else activate(session, data)
        if case == "old_usage":
            observe(session, data, sub, when=datetime.now(UTC) - timedelta(hours=1))
        else:
            observe(session, data, sub)
        if case == "expired":
            # Past expiry cannot renew, even before a synchronization has set the expired state.
            effective = sub.expiry_at
            assert effective > datetime.now(UTC)
            with pytest.raises(ValueError):
                domain.prepare_renewal(
                    session,
                    subscription_id=sub.id,
                    product_id=data.product,
                    source_ref=uuid4(),
                    effective_at=effective,
                )
        else:
            if case in {"stale", "error"}:
                domain.mark_sync_problem(
                    session, sub.id, error_code="provider.timeout" if case == "error" else None
                )
            with pytest.raises(ValueError):
                renew(session, data, sub.id)
        assert session.scalar(select(func.count()).select_from(SubscriptionTerm)) == 1


@pytest.mark.parametrize("field", list(SubscriptionTerm.__table__.columns.keys()))
def test_terms_are_immutable_orm_and_bulk(
    engine: Engine, phase2_owner: IssuedAdminSession, field: str
) -> None:
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
        sub = provision(session, data)
        term = session.get(SubscriptionTerm, sub.confirmed_term_id)
        term_id = term.id
        values = {
            column.name: getattr(term, column.name) for column in SubscriptionTerm.__table__.columns
        }
    with Session(engine) as session, session.begin(), pytest.raises(DBAPIError):
        # The trigger refuses UPDATE even if a bulk writer sends the existing value.
        session.execute(
            update(SubscriptionTerm)
            .where(SubscriptionTerm.id == term_id)
            .values({field: values[field]})
        )
    with Session(engine) as session, session.begin(), pytest.raises(DBAPIError):
        term = session.get(SubscriptionTerm, term_id)
        term.traffic_bytes += 1
        session.flush()
    with Session(engine) as session, session.begin(), pytest.raises(DBAPIError):
        session.execute(delete(SubscriptionTerm).where(SubscriptionTerm.id == term_id))


def test_usage_append_only_latest_and_sync_failure_preserves_history(
    engine: Engine, phase2_owner: IssuedAdminSession
) -> None:
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
        sub = activate(session, data)
        first = observe(session, data, sub, remaining=13 * GB, ref="fixture:earlier")
        latest = observe(session, data, sub, remaining=12 * GB, ref="fixture:latest")
        observe(
            session,
            data,
            sub,
            remaining=14 * GB,
            when=first.observed_at - timedelta(seconds=1),
            ref="fixture:late-arrival",
        )
        assert domain.latest_usage(session, sub.id).id == latest.id
        assert sub.last_synced_at == latest.observed_at
        domain.mark_sync_problem(session, sub.id, error_code="provider.timeout")
        assert domain.latest_usage(session, sub.id).remaining_bytes == 12 * GB
        assert sub.sync_status == "error" and sub.state == "active"
        assert session.scalar(select(func.count()).select_from(UsageSnapshot)) == 3
        snapshot_id = latest.id
    for statement in [
        update(UsageSnapshot).where(UsageSnapshot.id == snapshot_id).values(remaining_bytes=0),
        delete(UsageSnapshot).where(UsageSnapshot.id == snapshot_id),
    ]:
        with Session(engine) as session, session.begin(), pytest.raises(DBAPIError):
            session.execute(statement)


@pytest.mark.parametrize(
    "outcome", [domain.OperationStatus.FAILED, domain.OperationStatus.UNCERTAIN]
)
def test_provider_operation_outcomes_and_reconciliation(
    engine: Engine, phase2_owner: IssuedAdminSession, outcome: domain.OperationStatus
) -> None:
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
        sub = activate(session, data)
        observe(session, data, sub)
        op = renew(session, data, sub.id)
        op_id, key = op.id, op.business_key
        domain.start_operation(session, op.id)
        domain.record_operation_problem(
            session,
            op.id,
            status=outcome,
            evidence_ref="fixture:timeout"
            if outcome == domain.OperationStatus.UNCERTAIN
            else "fixture:rejected",
            error_code="provider.timeout",
        )
        assert sub.confirmed_term_id != op.term_id
        if outcome == domain.OperationStatus.UNCERTAIN:
            with pytest.raises(ValueError, match="Unresolved"):
                renew(session, data, sub.id)
            with pytest.raises(ValueError, match="reconcile"):
                domain.start_operation(session, op.id)
            evidence = VerifiedOperationSuccess(
                op.id,
                data.connection,
                sub.provider_account_id,
                datetime.now(UTC),
                "fixture:reconciled",
            )
            with pytest.raises(ValueError, match="reconciliation"):
                domain.apply_verified_operation_success(session, evidence)
            domain.apply_verified_operation_success(session, replace(evidence, reconciled=True))
            assert sub.confirmed_term_id == op.term_id and op.status == "succeeded"
        else:
            assert op.completed_at is not None
            with pytest.raises(ValueError):
                domain.start_operation(session, op.id)
            # A confirmed non-application can prepare a different business identity.
            new = renew(session, data, sub.id)
            assert new.business_key != key
        statuses = list(
            session.scalars(
                select(ProviderOperationEvent.status).where(
                    ProviderOperationEvent.operation_id == op.id
                )
            )
        )
        assert {"pending", "running", outcome.value} <= set(statuses)
    with Session(engine) as session, session.begin(), pytest.raises(DBAPIError):
        session.execute(
            update(ProviderOperation)
            .where(ProviderOperation.id == op_id)
            .values(error_code="silently_rewritten")
        )


def test_identity_unique_and_operation_intent_immutable(
    engine: Engine, phase2_owner: IssuedAdminSession
) -> None:
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
        sub = activate(session, data)
        observe(session, data, sub)
        op = renew(session, data, sub.id)
        op_id = op.id
        with pytest.raises(ValueError, match="Unresolved"):
            renew(session, data, sub.id, key=op.business_key)
    with Session(engine) as session, session.begin(), pytest.raises(DBAPIError):
        session.execute(
            update(ProviderOperation)
            .where(ProviderOperation.id == op_id)
            .values(business_key=uuid4())
        )
    with Session(engine) as session, session.begin(), pytest.raises(IntegrityError):
        existing = session.get(ProviderOperation, op_id)
        session.add(
            ProviderOperation(
                business_key=existing.business_key,
                subscription_id=existing.subscription_id,
                operation_type="renew",
                term_id=existing.term_id,
                status="pending",
            )
        )
        session.flush()


def test_concurrent_renewal_prepares_one_intent(
    engine: Engine, phase2_owner: IssuedAdminSession
) -> None:
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
        sub = activate(session, data)
        observe(session, data, sub)
        sub_id = sub.id

    def prepare(_: int) -> bool:
        try:
            with Session(engine) as session, session.begin():
                renew(session, data, sub_id)
            return True
        except ValueError:
            return False

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(prepare, range(8))) == 1
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(SubscriptionTerm)) == 2
        assert session.scalar(select(func.count()).select_from(ProviderOperation)) == 2


def test_trial_snapshot_allowance_and_first_use(
    engine: Engine, phase2_owner: IssuedAdminSession
) -> None:
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
        grant = domain.issue_trial(
            session,
            phase2_owner.principal,
            user_id=data.user,
            policy_id=data.policy,
            group_id=data.group,
            source_ref=uuid4(),
        )
        sub = session.get(Subscription, grant.subscription_id)
        assert sub.kind == "trial" and sub.state == "provisioning" and sub.activation_at is None
        op = session.scalar(
            select(ProviderOperation).where(ProviderOperation.subscription_id == sub.id)
        )
        domain.start_operation(session, op.id)
        domain.apply_verified_operation_success(
            session,
            VerifiedOperationSuccess(
                op.id, data.connection, "fixture-trial-account", datetime.now(UTC), "fixture:trial"
            ),
        )
        assert sub.state == "on_hold" and sub.expiry_at is None
        domain.apply_verified_first_connection(
            session,
            VerifiedFirstConnection(
                sub.id,
                data.connection,
                "fixture-trial-account",
                datetime.now(UTC),
                "fixture:trial-use",
            ),
        )
        assert (
            sub.kind == "trial"
            and sub.state == "active"
            and sub.expiry_at == sub.activation_at + timedelta(days=2)
        )
        config.update_trial_policy(
            session,
            phase2_owner.principal,
            data.policy,
            config.TrialPolicyInput(**{**POLICY, "traffic_bytes": 2 * GB, "duration_days": 3}),
        )
        assert grant.traffic_bytes == GB and grant.duration_days == 2 and grant.policy_version == 1
        assert session.get(TrialPolicy, data.policy).version_number == 2
        with pytest.raises(ValueError, match="allowance"):
            domain.issue_trial(
                session,
                phase2_owner.principal,
                user_id=data.user,
                policy_id=data.policy,
                group_id=data.group,
                source_ref=uuid4(),
            )
        assert session.scalar(select(func.count()).select_from(TrialGrant)) == 1


@pytest.mark.parametrize("limit", [1, 3])
def test_concurrent_trials_do_not_exceed_allowance(
    engine: Engine, phase2_owner: IssuedAdminSession, limit: int
) -> None:
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner, max_trials=limit)

    def issue(_: int) -> bool:
        try:
            with Session(engine) as session, session.begin():
                domain.issue_trial(
                    session,
                    phase2_owner.principal,
                    user_id=data.user,
                    policy_id=data.policy,
                    group_id=data.group,
                    source_ref=uuid4(),
                )
            return True
        except ValueError:
            return False

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(issue, range(8))) == limit
    with Session(engine) as session:
        for model in [TrialGrant, Subscription, SubscriptionTerm, ProviderOperation]:
            assert session.scalar(select(func.count()).select_from(model)) == limit
        assert set(session.scalars(select(TrialGrant.issuance_number))) == set(range(1, limit + 1))


@pytest.mark.parametrize(
    "field,value",
    [
        ("traffic_bytes", 0),
        ("traffic_bytes", True),
        ("duration_days", 0),
        ("max_per_user", 0),
        ("max_per_user", 1.5),
        ("enabled", "true"),
    ],
)
def test_trial_policy_validation(field: str, value: object) -> None:
    with pytest.raises(ValidationError):
        config.TrialPolicyInput.model_validate({**POLICY, field: value})


@pytest.mark.parametrize(
    "change",
    [
        {"secret_ref": "plaintext-token"},
        {"endpoint": "https://user:password@example.test"},
        {"endpoint": "https://vpn.example.test?token=credential"},
        {"endpoint": "http://vpn.example.test"},
        {"password": "test-credential"},
        {"provider_type": "x-ui"},
    ],
)
def test_no_plaintext_credentials_or_speculative_provider_fields(change: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        config.ConnectionInput.model_validate({**CONNECTION, **change})


@pytest.mark.parametrize("target", ["connection", "group", "mapping"])
def test_disabled_targets_cannot_be_selected(
    engine: Engine, phase2_owner: IssuedAdminSession, target: str
) -> None:
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
        if target == "connection":
            config.update_connection(
                session,
                phase2_owner.principal,
                data.connection,
                config.ConnectionInput(**CONNECTION, enabled=False),
            )
        elif target == "group":
            config.update_group(
                session,
                phase2_owner.principal,
                data.group,
                config.GroupDetails(name="all", enabled=False),
            )
        else:
            config.set_mapping_enabled(session, phase2_owner.principal, data.mapping, False)
        with pytest.raises(ValueError):
            domain.prepare_paid_subscription(
                session, user_id=data.user, product_id=data.product, source_ref=uuid4()
            )
        assert session.scalar(select(func.count()).select_from(Subscription)) == 0


def test_one_active_master_database_constraint(
    engine: Engine, phase2_owner: IssuedAdminSession
) -> None:
    """Issue #78 (spec §6.4) replaced "one enabled master": one connection takes new services
    and each enabled connection has its own server secret slot."""
    from flexvpn.admin_directory import ManagementError

    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
    with Session(engine) as session, session.begin(), pytest.raises(ManagementError):
        config.create_connection(
            session, phase2_owner.principal, config.ConnectionInput(**CONNECTION)
        )
    # The database refuses a second enabled connection on the same slot, or a second primary.
    with Session(engine) as session, session.begin(), pytest.raises(IntegrityError):
        session.add(ProviderConnection(**{**CONNECTION, "provider_type": "pasarguard"}))
        session.flush()
    with Session(engine) as session, session.begin():
        second = config.create_connection(
            session, phase2_owner.principal, config.ConnectionInput(**CONNECTION, enabled=False)
        )
        assert second.id != data.connection and not second.enabled
        other = config.create_connection(
            session,
            phase2_owner.principal,
            config.ConnectionInput(**{**CONNECTION, "secret_ref": "secret://pasarguard/panel-2"}),
        )
        assert other.enabled and not other.new_services
        other_id = other.id
    with Session(engine) as session, session.begin(), pytest.raises(IntegrityError):
        session.get(ProviderConnection, other_id).new_services = True
        session.flush()


def test_mapping_changes_keep_entitlement_target_history(
    engine: Engine, phase2_owner: IssuedAdminSession
) -> None:
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
        sub = provision(session, data)
        old_term = sub.confirmed_term_id
        config.set_mapping_enabled(session, phase2_owner.principal, data.mapping, False)
        new_group = config.create_group(
            session,
            phase2_owner.principal,
            data.connection,
            config.GroupInput(name="new", external_id="fixture-new-group"),
        )
        new_group.verified_at = datetime.now(UTC)
        new_group.verified_origin = "https://vpn.example.test"
        profile = ProvisioningProfile(
            label="New target",
            provider_group_id=new_group.id,
            provider_connection_id=data.connection,
        )
        session.add(profile)
        session.flush()
        mapping = config.create_mapping(
            session, phase2_owner.principal, data.version, new_group.id, profile_id=profile.id
        )
        new = domain.prepare_paid_subscription(
            session, user_id=data.user, product_id=data.product, source_ref=uuid4()
        )
        assert new.provider_group_id == new_group.id and sub.provider_group_id == data.group
        assert session.get(SubscriptionTerm, old_term).mapping_id == data.mapping
        assert mapping.id != data.mapping
        new_group_id = new_group.id
    with Session(engine) as session, session.begin(), pytest.raises(DBAPIError):
        session.execute(
            update(ProductProviderMapping)
            .where(ProductProviderMapping.id == data.mapping)
            .values(provider_group_id=new_group_id)
        )


@pytest.mark.parametrize("model", [TrialGrant, SubscriptionEvent, ProviderOperationEvent])
def test_history_records_reject_update_delete(
    engine: Engine, phase2_owner: IssuedAdminSession, model: type
) -> None:
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
        domain.issue_trial(
            session,
            phase2_owner.principal,
            user_id=data.user,
            policy_id=data.policy,
            group_id=data.group,
            source_ref=uuid4(),
        )
        record = session.scalar(select(model))
        record_id = record.id
    for statement in [
        update(model).where(model.id == record_id).values(id=record_id),
        delete(model).where(model.id == record_id),
    ]:
        with Session(engine) as session, session.begin(), pytest.raises(DBAPIError):
            session.execute(statement)


def test_disabled_policy_inactive_user_and_duplicate_source_rejected(
    engine: Engine, phase2_owner: IssuedAdminSession
) -> None:
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner, max_trials=3)
        key = uuid4()
        domain.issue_trial(
            session,
            phase2_owner.principal,
            user_id=data.user,
            policy_id=data.policy,
            group_id=data.group,
            source_ref=key,
        )
        with pytest.raises(ValueError, match="identity"):
            domain.issue_trial(
                session,
                phase2_owner.principal,
                user_id=data.user,
                policy_id=data.policy,
                group_id=data.group,
                source_ref=key,
            )
        config.update_trial_policy(
            session,
            phase2_owner.principal,
            data.policy,
            config.TrialPolicyInput(**POLICY, enabled=False),
        )
        with pytest.raises(ValueError, match="Enabled"):
            domain.issue_trial(
                session,
                phase2_owner.principal,
                user_id=data.user,
                policy_id=data.policy,
                group_id=data.group,
                source_ref=uuid4(),
            )
        session.get(User, data.user).is_active = False
        session.flush()
        with pytest.raises(ValueError, match="Active user"):
            domain.prepare_paid_subscription(
                session, user_id=data.user, product_id=data.product, source_ref=uuid4()
            )


@pytest.mark.parametrize("mutation", ["provider", "trial", "subscription", "renewal"])
def test_failed_mutation_rolls_back_all_state_and_audit(
    engine: Engine, phase2_owner: IssuedAdminSession, mutation: str
) -> None:
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
        sub = activate(session, data)
        observe(session, data, sub)
        sub_id = sub.id
    models = [
        ProviderConnection,
        ProviderGroup,
        TrialGrant,
        Subscription,
        SubscriptionTerm,
        ProviderOperation,
        ProviderOperationEvent,
        SubscriptionEvent,
        AdminAuditLog,
    ]
    with Session(engine) as session:
        before = {m: session.scalar(select(func.count()).select_from(m)) for m in models}
    with pytest.raises(RuntimeError), Session(engine) as session, session.begin():
        if mutation == "provider":
            config.create_connection(
                session, phase2_owner.principal, config.ConnectionInput(**CONNECTION, enabled=False)
            )
        elif mutation == "trial":
            domain.issue_trial(
                session,
                phase2_owner.principal,
                user_id=data.user,
                policy_id=data.policy,
                group_id=data.group,
                source_ref=uuid4(),
            )
        elif mutation == "subscription":
            domain.prepare_paid_subscription(
                session, user_id=data.user, product_id=data.product, source_ref=uuid4()
            )
        else:
            renew(session, data, sub_id)
        raise RuntimeError("synthetic transaction failure")
    with Session(engine) as session:
        assert {m: session.scalar(select(func.count()).select_from(m)) for m in models} == before


def restricted_admin(session: Session, permissions: list[PermissionCode]) -> IssuedAdminSession:
    user = User()
    role = Role(name=f"phase2c-role-{uuid4()}")
    session.add_all([user, role])
    session.flush()
    admin = Admin(user_id=user.id)
    session.add(admin)
    session.flush()
    session.add(AdminRole(admin_id=admin.id, role_id=role.id))
    session.add_all([RolePermission(role_id=role.id, permission_key=p.value) for p in permissions])
    session.flush()
    return create_admin_session(
        session, verified_principal=VerifiedAdminPrincipal(admin.id), lifetime_seconds=3600
    )


@pytest.mark.parametrize(
    "path",
    [
        "/admin/providers/connections",
        "/admin/providers/mappings",
        "/admin/trials/policies",
        "/admin/trials/grants",
        "/admin/subscriptions",
        "/admin/providers/operations",
    ],
)
def test_admin_api_authentication_permissions_owner_and_revocation(
    engine: Engine, phase2_owner: IssuedAdminSession, phase2_browser: TestClient, path: str
) -> None:
    with Session(engine) as session, session.begin():
        seed(session, phase2_owner)
        denied = restricted_admin(session, [])
        permissions = [
            PermissionCode.PROVIDERS_READ,
            PermissionCode.TRIALS_READ,
            PermissionCode.SUBSCRIPTIONS_READ,
        ]
        reader = restricted_admin(session, permissions)
    assert phase2_browser.get(path).status_code == 200
    phase2_browser.cookies.clear()
    assert phase2_browser.get(path).status_code == 401
    phase2_browser.cookies.set(ADMIN_COOKIE, denied.credential.get_secret_value())
    assert phase2_browser.get(path).status_code == 403
    phase2_browser.cookies.set(ADMIN_COOKIE, reader.credential.get_secret_value())
    assert phase2_browser.get(path).status_code == 200
    with Session(engine) as session, session.begin():
        role = session.scalar(
            select(AdminRole.role_id).where(AdminRole.admin_id == reader.principal.admin_id)
        )
        session.execute(delete(RolePermission).where(RolePermission.role_id == role))
    assert phase2_browser.get(path).status_code == 403


def test_admin_mutations_require_session_permission_csrf_and_emit_audit(
    engine: Engine, phase2_owner: IssuedAdminSession, phase2_browser: TestClient
) -> None:
    with Session(engine) as session, session.begin():
        denied = restricted_admin(session, [])
        manager = restricted_admin(
            session,
            [
                PermissionCode.PROVIDERS_MANAGE,
                PermissionCode.TRIALS_MANAGE,
                PermissionCode.SUBSCRIPTIONS_MANAGE,
            ],
        )
    phase2_browser.cookies.set(ADMIN_COOKIE, denied.credential.get_secret_value())
    assert (
        phase2_browser.post(
            "/admin/providers/connections", json=CONNECTION, headers=CSRF
        ).status_code
        == 403
    )
    phase2_browser.cookies.set(ADMIN_COOKIE, manager.credential.get_secret_value())
    assert phase2_browser.post("/admin/providers/connections", json=CONNECTION).status_code == 403
    response = phase2_browser.post("/admin/providers/connections", json=CONNECTION, headers=CSRF)
    assert response.status_code == 201
    connection_id = response.json()["id"]
    assert (
        phase2_browser.post(
            "/admin/providers/connections", json=CONNECTION, headers=CSRF
        ).status_code
        == 409
    )
    response = phase2_browser.post(
        f"/admin/providers/connections/{connection_id}/groups",
        json={"name": "all", "external_id": "fixture-group"},
        headers=CSRF,
    )
    assert response.status_code == 410
    from test_live_provisioning import Panel

    phase2_browser.app.state.provider_factory = Panel().factory
    response = phase2_browser.post(
        f"/admin/providers/connections/{connection_id}/groups/refresh", headers=CSRF
    )
    assert response.status_code == 200 and response.json()[0]["external_id"] == "9"
    response = phase2_browser.post("/admin/trials/policies", json=POLICY, headers=CSRF)
    assert response.status_code == 201
    with Session(engine) as session:
        assert {"provider.created", "provider.groups_refreshed", "trial_policy.created"} <= set(
            session.scalars(select(AdminAuditLog.action))
        )
        assert session.scalar(select(func.count()).select_from(ProviderConnection)) == 1
        assert session.scalar(select(func.count()).select_from(ProviderOperation)) == 0


def test_reads_and_url_config_claim_routes_cannot_activate(
    engine: Engine, phase2_owner: IssuedAdminSession, phase2_browser: TestClient
) -> None:
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
        sub = provision(session, data)
        sub_id = sub.id
    assert phase2_browser.get(f"/admin/subscriptions/{sub_id}").json()["activation_at"] is None
    for path in ["terms", "usage", "history"]:
        assert phase2_browser.get(f"/admin/subscriptions/{sub_id}/{path}").status_code == 200
    for path in ["activate", "first-connection", "url", "config"]:
        assert (
            phase2_browser.post(
                f"/admin/subscriptions/{sub_id}/{path}",
                json={"first_connection": True},
                headers=CSRF,
            ).status_code
            == 404
        )
    with Session(engine) as session:
        sub = session.get(Subscription, sub_id)
        assert sub.state == "on_hold" and sub.activation_at is None and sub.expiry_at is None


def test_disable_intent_is_audited_and_preserves_confirmed_state(
    engine: Engine, phase2_owner: IssuedAdminSession, phase2_browser: TestClient
) -> None:
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
        sub = activate(session, data)
        sub_id = sub.id
    response = phase2_browser.post(
        f"/admin/subscriptions/{sub_id}/disable-intent",
        json={"business_key": str(uuid4())},
        headers=CSRF,
    )
    assert response.status_code == 201 and response.json()["status"] == "pending"
    op_id = UUID(response.json()["id"])
    with Session(engine) as session, session.begin():
        sub = session.get(Subscription, sub_id)
        assert sub.state == "active"
        domain.start_operation(session, op_id)
        domain.apply_verified_operation_success(
            session,
            VerifiedOperationSuccess(
                op_id,
                data.connection,
                sub.provider_account_id,
                datetime.now(UTC),
                "fixture:disable",
            ),
        )
        assert sub.state == "disabled"
        assert "subscription.disable_requested" in set(
            session.scalars(select(AdminAuditLog.action))
        )
        with pytest.raises(ValueError):
            domain.apply_verified_first_connection(
                session,
                VerifiedFirstConnection(
                    sub.id,
                    data.connection,
                    sub.provider_account_id,
                    datetime.now(UTC),
                    "fixture:cannot-reactivate",
                ),
            )


@pytest.mark.parametrize("field", ["activation_at", "expiry_at"])
def test_on_hold_cannot_have_a_time_entitlement(
    engine: Engine, phase2_owner: IssuedAdminSession, field: str
) -> None:
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
        sub = provision(session, data)
        sub_id = sub.id
    with Session(engine) as session, session.begin(), pytest.raises(DBAPIError):
        session.execute(
            update(Subscription).where(Subscription.id == sub_id).values({field: datetime.now(UTC)})
        )


def test_database_rejects_active_to_on_hold(
    engine: Engine, phase2_owner: IssuedAdminSession
) -> None:
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
        sub = activate(session, data)
        sub_id = sub.id
    with Session(engine) as session, session.begin(), pytest.raises(DBAPIError):
        session.execute(
            update(Subscription)
            .where(Subscription.id == sub_id)
            .values(state="on_hold", activation_at=None, expiry_at=None)
        )


def test_confirmed_provision_failure_records_error_without_activation(
    engine: Engine, phase2_owner: IssuedAdminSession
) -> None:
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
        sub = domain.prepare_paid_subscription(
            session, user_id=data.user, product_id=data.product, source_ref=uuid4()
        )
        op = session.scalar(
            select(ProviderOperation).where(ProviderOperation.subscription_id == sub.id)
        )
        domain.start_operation(session, op.id)
        domain.record_operation_problem(
            session,
            op.id,
            status=domain.OperationStatus.UNCERTAIN,
            evidence_ref="fixture:timeout",
            error_code="provider.timeout",
        )
        assert sub.state == "provisioning"
        with pytest.raises(ValueError):
            domain.record_operation_problem(
                session,
                op.id,
                status=domain.OperationStatus.FAILED,
                evidence_ref="fixture:not-applied",
                error_code="provider.not_applied",
            )
        domain.record_operation_problem(
            session,
            op.id,
            status=domain.OperationStatus.FAILED,
            evidence_ref="fixture:reconciled-not-applied",
            error_code="provider.not_applied",
            reconciled=True,
        )
        assert sub.state == "error" and sub.activation_at is None and sub.expiry_at is None
        assert sub.confirmed_term_id is None and op.completed_at is not None
        event = session.scalar(
            select(ProviderOperationEvent).where(ProviderOperationEvent.status == "uncertain")
        )
        assert event.error_code == "provider.timeout"


def test_trial_allowance_applies_across_policy_versions_and_policies(
    engine: Engine, phase2_owner: IssuedAdminSession
) -> None:
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
        domain.issue_trial(
            session,
            phase2_owner.principal,
            user_id=data.user,
            policy_id=data.policy,
            group_id=data.group,
            source_ref=uuid4(),
        )
        other = config.create_trial_policy(
            session, phase2_owner.principal, config.TrialPolicyInput(**POLICY)
        )
        with pytest.raises(ValueError, match="allowance"):
            domain.issue_trial(
                session,
                phase2_owner.principal,
                user_id=data.user,
                policy_id=other.id,
                group_id=data.group,
                source_ref=uuid4(),
            )


def test_database_failure_rolls_back_trial_subscription_operation_and_audit(
    engine: Engine, phase2_owner: IssuedAdminSession
) -> None:
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
    with Session(engine) as session:
        before = session.scalar(select(func.count()).select_from(AdminAuditLog))
    with Session(engine) as session, session.begin(), pytest.raises(IntegrityError):
        domain.issue_trial(
            session,
            phase2_owner.principal,
            user_id=data.user,
            policy_id=data.policy,
            group_id=data.group,
            source_ref=uuid4(),
        )
        session.add(ProviderConnection(**{**CONNECTION, "provider_type": "pasarguard"}))
        session.flush()
    with Session(engine) as session:
        for model in [
            Subscription,
            SubscriptionTerm,
            TrialGrant,
            ProviderOperation,
            ProviderOperationEvent,
            SubscriptionEvent,
        ]:
            assert session.scalar(select(func.count()).select_from(model)) == 0
        assert session.scalar(select(func.count()).select_from(AdminAuditLog)) == before


@pytest.mark.parametrize("target", ["connection", "group", "mapping", "subscription", "operation"])
def test_referenced_provider_history_cannot_be_deleted(
    engine: Engine, phase2_owner: IssuedAdminSession, target: str
) -> None:
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
        sub = activate(session, data)
        op = session.scalar(
            select(ProviderOperation).where(ProviderOperation.subscription_id == sub.id)
        )
        models = {
            "connection": (ProviderConnection, data.connection),
            "group": (ProviderGroup, data.group),
            "mapping": (ProductProviderMapping, data.mapping),
            "subscription": (Subscription, sub.id),
            "operation": (ProviderOperation, op.id),
        }
        model, reference = models[target]
    with Session(engine) as session, session.begin(), pytest.raises(DBAPIError):
        session.execute(delete(model).where(model.id == reference))


def test_elapsed_expiry_and_expired_state_cannot_renew_or_reactivate(
    engine: Engine, phase2_owner: IssuedAdminSession
) -> None:
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
        # A retained historical grant fixture; no existing history is rewritten.
        granted = datetime.now(UTC) - timedelta(days=32)
        sub = Subscription(
            user_id=data.user,
            kind="paid",
            state="provisioning",
            provider_connection_id=data.connection,
            provider_group_id=data.group,
            created_at=granted,
            updated_at=granted,
        )
        session.add(sub)
        session.flush()
        term = SubscriptionTerm(
            subscription_id=sub.id,
            grant_kind="initial",
            source_ref=uuid4(),
            product_version_id=data.version,
            mapping_id=data.mapping,
            traffic_bytes=50 * GB,
            duration_days=30,
            carried_bytes=0,
            resulting_bytes=50 * GB,
            effective_at=granted,
            created_at=granted,
        )
        session.add(term)
        session.flush()
        sub.provider_account_id = "fixture-historical-account"
        sub.confirmed_term_id = term.id
        sub.state = "on_hold"
        session.flush()
        domain.apply_verified_first_connection(
            session,
            VerifiedFirstConnection(
                sub.id,
                data.connection,
                sub.provider_account_id,
                granted + timedelta(days=1),
                "fixture:historic-vpn-use",
            ),
        )
        assert sub.expiry_at < datetime.now(UTC)
        with pytest.raises(ValueError, match="active renewal"):
            renew(session, data, sub.id)
        domain.expire_subscription(session, sub.id, effective_at=datetime.now(UTC))
        assert sub.state == "expired" and sub.confirmed_term_id == term.id
        with pytest.raises(ValueError, match="active renewal"):
            renew(session, data, sub.id)
        with pytest.raises(ValueError, match="transition"):
            domain.apply_verified_first_connection(
                session,
                VerifiedFirstConnection(
                    sub.id,
                    data.connection,
                    sub.provider_account_id,
                    datetime.now(UTC),
                    "fixture:invalid-reuse",
                ),
            )
        sub_id = sub.id
    with Session(engine) as session, session.begin(), pytest.raises(DBAPIError):
        session.execute(
            update(Subscription).where(Subscription.id == sub_id).values(state="active")
        )


def test_durable_operation_key_cannot_be_reused_after_completion(
    engine: Engine, phase2_owner: IssuedAdminSession
) -> None:
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
        sub = activate(session, data)
        observe(session, data, sub)
        used_key = session.scalar(
            select(ProviderOperation.business_key).where(
                ProviderOperation.subscription_id == sub.id
            )
        )
        with pytest.raises(ValueError, match="identity already used"):
            renew(session, data, sub.id, key=used_key)


def test_latest_usage_and_mutable_freshness_do_not_audit_automation(
    engine: Engine, phase2_owner: IssuedAdminSession
) -> None:
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
        sub = activate(session, data)
        before = session.scalar(select(func.count()).select_from(AdminAuditLog))
        old = observe(
            session,
            data,
            sub,
            when=datetime.now(UTC) - timedelta(seconds=2),
            fresh_until=datetime.now(UTC) - timedelta(seconds=1),
        )
        assert sub.sync_status == "stale"
        assert domain.latest_usage(session, sub.id).id == old.id
        with pytest.raises(ValueError, match="Fresh"):
            renew(session, data, sub.id)
        assert session.scalar(select(func.count()).select_from(AdminAuditLog)) == before


def test_trial_issuance_api_is_an_audited_local_intent(
    engine: Engine, phase2_owner: IssuedAdminSession, phase2_browser: TestClient
) -> None:
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
    payload = dict(
        user_id=str(data.user),
        policy_id=str(data.policy),
        provider_group_id=str(data.group),
        source_ref=str(uuid4()),
    )
    phase2_browser.cookies.clear()
    assert (
        phase2_browser.post("/admin/trials/grants", json=payload, headers=CSRF).status_code == 401
    )
    phase2_browser.cookies.set(ADMIN_COOKIE, phase2_owner.credential.get_secret_value())
    response = phase2_browser.post("/admin/trials/grants", json=payload, headers=CSRF)
    assert response.status_code == 201 and response.json()["traffic_bytes"] == GB
    sub_id = response.json()["subscription_id"]
    assert phase2_browser.get(f"/admin/subscriptions/{sub_id}").json()["state"] == "provisioning"
    assert (
        phase2_browser.post("/admin/trials/grants", json=payload, headers=CSRF).status_code == 409
    )
    with Session(engine) as session:
        assert "trial.issued" in set(session.scalars(select(AdminAuditLog.action)))
        assert session.scalar(select(func.count()).select_from(TrialGrant)) == 1
        assert session.scalar(select(ProviderOperation.status)) == "pending"


@pytest.mark.parametrize("area", ["provider", "policy", "trial", "subscription"])
def test_each_mutation_area_enforces_manage_permission_and_audit(
    engine: Engine, phase2_owner: IssuedAdminSession, phase2_browser: TestClient, area: str
) -> None:
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
        sub = activate(session, data)
        sub_id = sub.id
        denied = restricted_admin(session, [])
        manager = restricted_admin(
            session,
            [
                PermissionCode.PROVIDERS_MANAGE,
                PermissionCode.TRIALS_MANAGE,
                PermissionCode.SUBSCRIPTIONS_MANAGE,
            ],
        )
    actions = {
        "provider": (
            f"/admin/providers/connections/{data.connection}/details",
            {**CONNECTION, "enabled": False},
            "provider.updated",
        ),
        "policy": (
            f"/admin/trials/policies/{data.policy}/details",
            {**POLICY, "enabled": False},
            "trial_policy.updated",
        ),
        "trial": (
            "/admin/trials/grants",
            dict(
                user_id=str(data.user),
                policy_id=str(data.policy),
                provider_group_id=str(data.group),
                source_ref=str(uuid4()),
            ),
            "trial.issued",
        ),
        "subscription": (
            f"/admin/subscriptions/{sub_id}/disable-intent",
            dict(business_key=str(uuid4())),
            "subscription.disable_requested",
        ),
    }
    path, payload, expected = actions[area]
    phase2_browser.cookies.clear()
    assert phase2_browser.post(path, json=payload, headers=CSRF).status_code == 401
    phase2_browser.cookies.set(ADMIN_COOKIE, denied.credential.get_secret_value())
    assert phase2_browser.post(path, json=payload, headers=CSRF).status_code == 403
    phase2_browser.cookies.set(ADMIN_COOKIE, manager.credential.get_secret_value())
    assert phase2_browser.post(path, json=payload).status_code == 403
    assert phase2_browser.post(path, json=payload, headers=CSRF).status_code in {200, 201}
    with Session(engine) as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(AdminAuditLog)
                .where(
                    AdminAuditLog.action == expected,
                    AdminAuditLog.actor_admin_id == manager.principal.admin_id,
                )
            )
            == 1
        )


def test_configuration_changes_are_audited_without_rewriting_history(
    engine: Engine, phase2_owner: IssuedAdminSession
) -> None:
    with Session(engine) as session, session.begin():
        data = seed(session, phase2_owner)
        sub = provision(session, data)
        config.update_group(
            session,
            phase2_owner.principal,
            data.group,
            config.GroupDetails(name="renamed", enabled=False),
        )
        config.set_mapping_enabled(session, phase2_owner.principal, data.mapping, False)
        config.update_trial_policy(
            session,
            phase2_owner.principal,
            data.policy,
            config.TrialPolicyInput(**{**POLICY, "duration_days": 3}),
        )
        assert {"group.updated", "mapping.updated", "trial_policy.updated"} <= set(
            session.scalars(select(AdminAuditLog.action))
        )
        historical = session.get(SubscriptionTerm, sub.confirmed_term_id)
        assert historical.mapping_id == data.mapping and historical.duration_days == 30
        assert session.get(ProductVersion, data.version).duration_days == 30


def test_duration_arithmetic_is_utc_even_with_non_utc_database_session(
    engine: Engine, phase2_owner: IssuedAdminSession
) -> None:
    from sqlalchemy import text

    with Session(engine) as session, session.begin():
        session.execute(text("SET LOCAL TIME ZONE 'Europe/Berlin'"))
        data = seed(session, phase2_owner)
        sub = activate(session, data)
        observe(session, data, sub)
        op = renew(session, data, sub.id)
        term = session.get(SubscriptionTerm, op.term_id)
        assert term.intended_expiry_at.astimezone(UTC) - term.effective_at.astimezone(
            UTC
        ) == timedelta(days=30)
