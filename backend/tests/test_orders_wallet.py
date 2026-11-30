from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from threading import Barrier, Event
from uuid import UUID, uuid4

import pytest
from catalog_fixtures import publish_version
from paid_fixtures import availability, create_order, prepare_version
from pydantic import ValidationError
from sqlalchemy import event, func, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_catalog import seed as catalog_seed
from test_subscriptions import provision
from test_subscriptions import seed as subscription_seed

from flexvpn import gifts, orders
from flexvpn.audit import AuditAction
from flexvpn.catalog import Availability, VersionInput, set_product_state
from flexvpn.idempotency import IdempotencyConflict
from flexvpn.identity import VerifiedCustomerPrincipal, link_telegram_identity
from flexvpn.ledger import AccountClass, LineInput, create_account, create_entry, post_entry
from flexvpn.models import (
    AdminAuditLog,
    IdempotencyRecord,
    JournalEntry,
    OrderFunding,
    ServiceOrder,
    TelegramIdentity,
    User,
    WalletAccount,
    WalletHold,
)
from flexvpn.wallet import ensure_wallets, read_wallets


@dataclass(frozen=True)
class Data:
    actor: VerifiedCustomerPrincipal
    recipient: VerifiedCustomerPrincipal
    product_id: UUID
    version_id: UUID
    cash: UUID
    promotional: UUID
    asset: UUID


@pytest.fixture
def data(engine, phase2_owner, request):
    with Session(engine) as session, session.begin():
        if request.path.name.endswith("_migration.py"):
            from catalog_fixtures import historical_catalog
            from test_catalog import TERMS

            _, product, version = historical_catalog(session, TERMS)
        else:
            _, product, version = catalog_seed(session, phase2_owner)
        actor = VerifiedCustomerPrincipal(link_telegram_identity(session, telegram_id=111).user_id)
        recipient = VerifiedCustomerPrincipal(
            link_telegram_identity(session, telegram_id=222).user_id
        )
        wallets = {w.source: w.account_id for w in ensure_wallets(session, actor.user_id)}
        asset = create_account(
            session,
            code="fixture.asset",
            name="Synthetic funding",
            classification=AccountClass.ASSET,
        )
        return Data(
            actor,
            recipient,
            product.id,
            version.id,
            wallets["cash"],
            wallets["promotional"],
            asset.id,
        )


def credit(session, data, *, cash=0, promotional=0):
    for account, amount in ((data.cash, cash), (data.promotional, promotional)):
        if amount:
            entry = create_entry(
                session,
                description="Synthetic balanced wallet funding",
                lines=[
                    LineInput(account_id=data.asset, side="debit", amount_rials=amount),
                    LineInput(account_id=account, side="credit", amount_rials=amount),
                ],
            )
            post_entry(session, entry.id)


def make_order(session, data, *, gift=False, key=None):
    return create_order(
        session,
        data.actor,
        key=key or str(uuid4()),
        data=orders.OrderInput(
            product_id=data.product_id,
            beneficiary_user_id=data.recipient.user_id if gift else data.actor.user_id,
        ),
        confirmation=gifts.ConfirmedGift(gifts.resolve_recipient(session, data.actor, "222"))
        if gift
        else None,
    )


def amounts(session, data):
    return {w.source: w for w in read_wallets(session, data.actor)}


@pytest.mark.parametrize("gift", [False, True])
def test_order_identity_snapshot_and_audit(engine, data, gift):
    with Session(engine) as session, session.begin():
        order = make_order(session, data, gift=gift)
        assert order.purchaser_user_id == data.actor.user_id
        assert order.beneficiary_user_id == (data.recipient.user_id if gift else data.actor.user_id)
        assert order.product_version_id == data.version_id
        assert order.service_amount_rial == 500_001
        assert order.traffic_bytes == 10_000_000_001
        assert order.duration_days == 30 and order.status == "pending"
        row = session.get(ServiceOrder, order.id)
        assert row.cost_per_gb_rial == 15_000 and row.price_policy == "catalog_version"
        audit = session.scalar(select(AdminAuditLog).where(AdminAuditLog.target_id == order.id))
        assert audit.actor_user_id == data.actor.user_id
        assert audit.actor_admin_id is None and audit.action == AuditAction.ORDER_CREATED
        assert "cost_per_gb_rial" not in order.model_dump()


@pytest.mark.parametrize("missing_identity", [True, False])
def test_unverified_or_inactive_recipient_rejected(engine, data, missing_identity):
    with Session(engine) as session, session.begin():
        if missing_identity:
            user = User()
            session.add(user)
            session.flush()
            recipient = user.id
        else:
            recipient = data.recipient.user_id
            session.execute(update(User).where(User.id == recipient).values(is_active=False))
        with pytest.raises(PermissionError):
            create_order(
                session,
                data.actor,
                key="reject",
                data=orders.OrderInput(
                    product_id=data.product_id,
                    beneficiary_user_id=recipient,
                ),
            )
        assert session.scalar(select(func.count()).select_from(ServiceOrder)) == 0
        assert session.scalar(select(func.count()).select_from(IdempotencyRecord)) == 0


@pytest.mark.parametrize("gift", [False, True])
def test_renewal_target_ownership_and_private_projection(engine, phase2_owner, gift):
    with Session(engine) as session, session.begin():
        seed = subscription_seed(session, phase2_owner)
        session.add(TelegramIdentity(user_id=seed.user, telegram_id=111))
        session.flush()
        recipient = VerifiedCustomerPrincipal(seed.user)
        actor = VerifiedCustomerPrincipal(link_telegram_identity(session, telegram_id=222).user_id)
        if not gift:
            actor = recipient
        sub = provision(session, seed)
        from gift_helpers import earlier_renewal_gift

        if gift:
            gift_id = earlier_renewal_gift(
                session, actor, sub, key="renew", product_id=seed.product
            ).order_id
            order = orders.read_order(session, actor, gift_id)
        else:
            order = create_order(
                session,
                actor,
                key="renew",
                data=orders.OrderInput(
                    product_id=seed.product,
                    beneficiary_user_id=recipient.user_id,
                    kind=orders.OrderKind.RENEWAL,
                    target_subscription_id=sub.id,
                ),
            )
        assert order.target_subscription_id == (None if gift else sub.id)
        assert (order.purchaser_user_id != order.beneficiary_user_id) is gift
        assert sub.provider_account_id not in order.model_dump_json()
        assert (
            not {
                "provider_account_id",
                "provider_connection_id",
                "configuration",
                "subscription_url",
                "username",
            }
            & order.model_dump().keys()
        )
        wrong_user = link_telegram_identity(session, telegram_id=333).user_id
        with pytest.raises((ValueError, PermissionError)):
            create_order(
                session,
                actor,
                key="bad",
                data=orders.OrderInput(
                    product_id=seed.product,
                    beneficiary_user_id=wrong_user,
                    kind=orders.OrderKind.RENEWAL,
                    target_subscription_id=sub.id,
                ),
            )


@pytest.mark.parametrize("kind,target", [("renewal", None), ("purchase", uuid4())])
def test_renewal_target_required(kind, target):
    with pytest.raises(ValidationError):
        orders.OrderInput(
            product_id=uuid4(),
            beneficiary_user_id=uuid4(),
            kind=kind,
            target_subscription_id=target,
        )


@pytest.mark.parametrize("field", ["price", "selling_price_rial", "wallet_balance_rial"])
@pytest.mark.parametrize("value", [1.1, True, "500001", 500001])
def test_client_cannot_supply_money(field, value):
    with pytest.raises(ValidationError):
        orders.OrderInput.model_validate(
            {"product_id": uuid4(), "beneficiary_user_id": uuid4(), field: value}
        )


def test_later_catalog_changes_never_reprice_order(engine, data, phase2_owner):
    with Session(engine) as session, session.begin():
        original = make_order(session, data)
        publish_version(
            session,
            phase2_owner.principal,
            data.product_id,
            VersionInput(
                duration_days=90,
                traffic_bytes=20_000_000_000,
                selling_price_rials=9_000_000,
                cost_per_gb_rials=99_000,
            ),
        )
        set_product_state(session, phase2_owner.principal, data.product_id, Availability.ARCHIVED)
    with Session(engine) as session, session.begin():
        funded = orders.reserve_funding(
            session,
            data.actor,
            original.id,
            key="fund",
            mode=orders.FundingMode.COMBINED,
            verification=availability(session, original.id),
        )
        assert funded.service_amount_rial == 500_001
        assert funded.funding.bank_base_remainder_rial == 500_001
        assert funded.product_version_id == original.product_version_id
        assert funded.traffic_bytes == original.traffic_bytes
        assert funded.duration_days == original.duration_days
        with pytest.raises(ValueError, match="unavailable"):
            make_order(session, data)


@pytest.mark.parametrize(
    "mode,cash,promo,expected",
    [
        ("cash", 700_000, 800_000, (500_001, 0, 0)),
        ("cash", 100_000, 800_000, (100_000, 0, 400_001)),
        ("bonus", 800_000, 700_000, (0, 500_001, 0)),
        ("bonus", 800_000, 100_000, (0, 100_000, 400_001)),
        ("combined", 800_000, 800_000, (0, 500_001, 0)),
        ("combined", 400_000, 200_000, (300_001, 200_000, 0)),
        ("combined", 100_000, 200_000, (100_000, 200_000, 200_001)),
        ("combined", 0, 0, (0, 0, 500_001)),
    ],
)
def test_funding_allocations_integer_rials_and_holds(engine, data, mode, cash, promo, expected):
    with Session(engine) as session, session.begin():
        credit(session, data, cash=cash, promotional=promo)
        order = make_order(session, data)
        result = orders.reserve_funding(
            session,
            data.actor,
            order.id,
            key="fund",
            mode=orders.FundingMode(mode),
            verification=availability(session, order.id),
        )
        funding = result.funding
        assert (
            funding.cash_contribution_rial,
            funding.promotional_contribution_rial,
            funding.bank_base_remainder_rial,
        ) == expected
        assert sum(expected) == 500_001
        assert all(type(v) is int for k, v in funding.model_dump().items() if k.endswith("_rial"))
    with Session(engine) as session:
        persisted = orders.read_order(session, data.actor, order.id)
        assert persisted.funding == funding
        balances = amounts(session, data)
        assert balances["cash"].posted_balance_rial == cash
        assert balances["promotional"].posted_balance_rial == promo
        assert balances["cash"].available_balance_rial == cash - expected[0]
        assert balances["promotional"].available_balance_rial == promo - expected[1]
        assert session.scalar(select(func.count()).select_from(JournalEntry)) == sum(
            v > 0 for v in (cash, promo)
        )


@pytest.mark.parametrize("invalidate", [False, True])
def test_release_idempotency_and_retained_history(engine, data, invalidate):
    with Session(engine) as session, session.begin():
        credit(session, data, cash=100_000, promotional=200_000)
        order = make_order(session, data)
        funded = orders.reserve_funding(
            session,
            data.actor,
            order.id,
            key="fund",
            mode="combined",
            verification=availability(session, order.id),
        )
        assert amounts(session, data)["cash"].available_balance_rial == 0
    for key in ("close", "close", "another-close"):
        with Session(engine) as session, session.begin():
            result = orders.close_order(
                session, data.actor, order.id, key=key, invalidate=invalidate
            )
            assert result.status == ("invalidated" if invalidate else "cancelled")
            assert result.funding == funded.funding
    with Session(engine) as session:
        assert amounts(session, data)["cash"].available_balance_rial == 100_000
        assert amounts(session, data)["promotional"].available_balance_rial == 200_000
        holds = list(session.scalars(select(WalletHold)))
        assert len(holds) == 2 and all(h.status == "released" and h.closed_at for h in holds)
        assert (
            session.scalar(
                select(func.count())
                .select_from(AdminAuditLog)
                .where(AdminAuditLog.target_id == order.id)
            )
            == 3
        )


def test_idempotency_conflicts_and_replay(engine, data):
    with Session(engine) as session, session.begin():
        credit(session, data, cash=500_001)
        order = make_order(session, data, key="create")
        assert make_order(session, data, key="create").id == order.id
        with pytest.raises(IdempotencyConflict):
            make_order(session, data, gift=True, key="create")
        funded = orders.reserve_funding(
            session,
            data.actor,
            order.id,
            key="fund",
            mode="cash",
            verification=availability(session, order.id),
        )
        assert (
            orders.reserve_funding(
                session,
                data.actor,
                order.id,
                key="fund",
                mode="cash",
                verification=availability(session, order.id),
            )
            == funded
        )
        with pytest.raises(IdempotencyConflict):
            orders.reserve_funding(
                session,
                data.actor,
                order.id,
                key="fund",
                mode="bonus",
                verification=availability(session, order.id),
            )
        with pytest.raises(ValueError, match="pending"):
            orders.reserve_funding(
                session,
                data.actor,
                order.id,
                key="new-key",
                mode="cash",
                verification=availability(session, order.id),
            )
        orders.close_order(session, data.actor, order.id, key="close")
        with pytest.raises(IdempotencyConflict):
            orders.close_order(session, data.actor, order.id, key="close", invalidate=True)
        assert (
            orders.reserve_funding(
                session,
                data.actor,
                order.id,
                key="fund",
                mode="cash",
                verification=availability(session, order.id),
            ).status
            == "cancelled"
        )
        assert session.scalar(select(func.count()).select_from(WalletHold)) == 1


@pytest.mark.parametrize("operation", ["read", "fund", "close"])
def test_customer_cannot_access_another_purchasers_order(engine, data, operation):
    with Session(engine) as session, session.begin():
        order = make_order(session, data, gift=True)
        with pytest.raises(LookupError, match="not found"):
            if operation == "read":
                orders.read_order(session, data.recipient, order.id)
            elif operation == "fund":
                orders.reserve_funding(
                    session,
                    data.recipient,
                    order.id,
                    key="x",
                    mode="cash",
                    verification=availability(session, order.id),
                )
            else:
                orders.close_order(session, data.recipient, order.id, key="x")
        with pytest.raises(TypeError):
            orders.read_order(session, data.actor.user_id, order.id)
        session.execute(update(User).where(User.id == data.actor.user_id).values(is_active=False))
        with pytest.raises(PermissionError):
            orders.read_order(session, data.actor, order.id)


@pytest.mark.parametrize(
    "column",
    [
        "service_amount_rial",
        "cost_per_gb_rial",
        "duration_days",
        "traffic_bytes",
        "product_version_id",
        "purchaser_user_id",
    ],
)
def test_db_order_snapshot_is_immutable(engine, data, column):
    with Session(engine) as session, session.begin():
        order = make_order(session, data)
    with engine.begin() as connection, pytest.raises(DBAPIError):
        value = uuid4() if column.endswith("_id") else 999
        connection.execute(
            text(f"UPDATE service_orders SET {column}=:v WHERE id=:id"),
            {"v": value, "id": order.id},
        )


@pytest.mark.parametrize(
    "table", ["service_orders", "order_funding", "wallet_holds", "wallet_accounts"]
)
def test_db_history_cannot_be_deleted(engine, data, table):
    with Session(engine) as session, session.begin():
        credit(session, data, cash=500_001)
        order = make_order(session, data)
        orders.reserve_funding(
            session,
            data.actor,
            order.id,
            key="fund",
            mode="cash",
            verification=availability(session, order.id),
        )
    with engine.begin() as connection, pytest.raises(DBAPIError):
        connection.execute(text(f"DELETE FROM {table}"))


def test_wallet_posting_cannot_spend_active_holds(engine, data):
    with Session(engine) as session, session.begin():
        credit(session, data, cash=500_001)
        order = make_order(session, data)
        orders.reserve_funding(
            session,
            data.actor,
            order.id,
            key="fund",
            mode="cash",
            verification=availability(session, order.id),
        )
    with Session(engine) as session, pytest.raises(DBAPIError), session.begin():
        entry = create_entry(
            session,
            description="Cannot spend reserved credit",
            lines=[
                LineInput(account_id=data.cash, side="debit", amount_rials=1),
                LineInput(account_id=data.asset, side="credit", amount_rials=1),
            ],
        )
        post_entry(session, entry.id)
    with Session(engine) as session, session.begin():
        orders.close_order(session, data.actor, order.id, key="close")
        entry = create_entry(
            session,
            description="Released credit can be debited",
            lines=[
                LineInput(account_id=data.cash, side="debit", amount_rials=500_001),
                LineInput(account_id=data.asset, side="credit", amount_rials=500_001),
            ],
        )
        post_entry(session, entry.id)
        assert amounts(session, data)["cash"].available_balance_rial == 0


def test_partial_failure_rolls_back_plan_holds_audit_and_key(engine, data):
    with Session(engine) as session, session.begin():
        credit(session, data, cash=100_000, promotional=200_000)
        order = make_order(session, data)
    with Session(engine) as session, session.begin():
        session.execute(
            text("""
            CREATE FUNCTION fixture_reject_promo() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN IF NEW.source='promotional' THEN RAISE EXCEPTION 'fixture failure'; END IF;
            RETURN NEW; END $$;
            CREATE TRIGGER zz_fixture_fail AFTER INSERT ON wallet_holds
            FOR EACH ROW EXECUTE FUNCTION fixture_reject_promo();
        """)
        )
        with pytest.raises(DBAPIError, match="fixture failure"):
            orders.reserve_funding(
                session,
                data.actor,
                order.id,
                key="fund",
                mode="combined",
                verification=availability(session, order.id),
            )
        assert session.scalar(select(func.count()).select_from(WalletHold)) == 0
        assert session.get(OrderFunding, order.id) is None
        assert orders.read_order(session, data.actor, order.id).status == "pending"
        assert (
            session.scalar(
                select(func.count())
                .select_from(AdminAuditLog)
                .where(AdminAuditLog.target_id == order.id)
            )
            == 1
        )
        session.execute(
            text(
                "DROP TRIGGER zz_fixture_fail ON wallet_holds; DROP FUNCTION fixture_reject_promo()"
            )
        )
        orders.reserve_funding(
            session,
            data.actor,
            order.id,
            key="fund",
            mode="combined",
            verification=availability(session, order.id),
        )


def test_cancellation_only_releases_its_order(engine, data):
    with Session(engine) as session, session.begin():
        credit(session, data, cash=1_000_002)
        first, second = make_order(session, data), make_order(session, data)
        for order in (first, second):
            orders.reserve_funding(
                session,
                data.actor,
                order.id,
                key=str(order.id),
                mode="cash",
                verification=availability(session, order.id),
            )
        orders.close_order(session, data.actor, first.id, key="close")
        assert amounts(session, data)["cash"].available_balance_rial == 500_001
        assert (
            session.scalar(select(WalletHold.status).where(WalletHold.order_id == second.id))
            == "active"
        )


@pytest.mark.parametrize("mode", ["cash", "combined"])
def test_concurrent_funding_never_double_reserves(engine, data, mode):
    with Session(engine) as session, session.begin():
        credit(session, data, cash=500_001, promotional=200_000 if mode == "combined" else 0)
        order_ids = [make_order(session, data).id for _ in range(4)]
    barrier = Barrier(4)

    def reserve(oid):
        with Session(engine) as session, session.begin():
            session.execute(text("SET LOCAL lock_timeout='5s'"))
            barrier.wait(timeout=5)
            return orders.reserve_funding(
                session,
                data.actor,
                oid,
                key=str(oid),
                mode=mode,
                verification=availability(session, oid),
            ).funding

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(reserve, order_ids))
    assert sum(r.cash_contribution_rial for r in results) == 500_001
    assert sum(r.promotional_contribution_rial for r in results) == (
        200_000 if mode == "combined" else 0
    )
    with Session(engine) as session:
        assert all(w.available_balance_rial == 0 for w in read_wallets(session, data.actor))


def test_concurrent_same_key_has_one_business_effect(engine, data):
    with Session(engine) as session, session.begin():
        credit(session, data, cash=500_001)
        prepare_version(session, data.version_id)
    barrier = Barrier(4)

    def request(_):
        with Session(engine) as session, session.begin():
            barrier.wait(timeout=5)
            order = make_order(session, data, key="same")
            return orders.reserve_funding(
                session,
                data.actor,
                order.id,
                key="same",
                mode="cash",
                verification=availability(session, order.id),
            ).id

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert len(set(pool.map(request, range(4)))) == 1
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(WalletHold)) == 1
        assert session.scalar(select(func.count()).select_from(ServiceOrder)) == 1


def raw_reserve(session, data, order_id, amount):
    session.add(
        OrderFunding(
            order_id=order_id,
            mode="cash",
            service_amount_rial=500_001,
            cash_contribution_rial=amount,
            promotional_contribution_rial=0,
            bank_base_remainder_rial=500_001 - amount,
        )
    )
    session.execute(
        update(ServiceOrder).where(ServiceOrder.id == order_id).values(status="reserved")
    )
    session.add(
        WalletHold(order_id=order_id, user_id=data.actor.user_id, source="cash", amount_rial=amount)
    )
    session.flush()


@pytest.mark.parametrize("isolation", ["READ COMMITTED", "REPEATABLE READ"])
def test_raw_competing_holds_cannot_overspend(engine, data, isolation):
    with Session(engine) as session, session.begin():
        credit(session, data, cash=500_000)
        first, second = make_order(session, data).id, make_order(session, data).id
    ready, release = Event(), Event()

    def winner():
        with Session(engine) as session, session.begin():
            raw_reserve(session, data, first, 400_000)
            ready.set()
            assert release.wait(timeout=5)

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(winner)
        assert ready.wait(timeout=5)
        with engine.connect().execution_options(isolation_level=isolation) as connection:
            with Session(connection) as session, pytest.raises(DBAPIError), session.begin():
                # Establish the stale snapshot before allowing the competing commit.
                assert amounts(session, data)["cash"].available_balance_rial == 500_000
                release.set()
                future.result(timeout=5)
                raw_reserve(session, data, second, 400_000)
    with Session(engine) as session:
        assert amounts(session, data)["cash"].available_balance_rial == 100_000
        assert session.scalar(select(func.count()).select_from(WalletHold)) == 1


def test_wallet_lock_order_is_sorted_for_all_funding_modes(engine, data):
    with Session(engine) as session, session.begin():
        credit(session, data, cash=1_000_000, promotional=1_000_000)
        order = make_order(session, data)
        seen = []

        def capture(conn, cursor, statement, parameters, context, executemany):
            if statement.startswith("UPDATE wallet_accounts SET revision="):
                seen.append(parameters["account_id_1"])

        event.listen(engine, "before_cursor_execute", capture)
        try:
            orders.reserve_funding(
                session,
                data.actor,
                order.id,
                key="fund",
                mode="combined",
                verification=availability(session, order.id),
            )
        finally:
            event.remove(engine, "before_cursor_execute", capture)
        assert seen == sorted([data.cash, data.promotional])


@pytest.mark.parametrize(
    "corruption", ["missing_holds", "orphan_hold", "wrong_owner", "release_active", "funding_edit"]
)
def test_db_rejects_incoherent_funding(engine, data, corruption):
    with Session(engine) as session, session.begin():
        credit(session, data, cash=500_001)
        order = make_order(session, data)
        if corruption in ("release_active", "funding_edit"):
            orders.reserve_funding(
                session,
                data.actor,
                order.id,
                key="fund",
                mode="cash",
                verification=availability(session, order.id),
            )
    with Session(engine) as session, pytest.raises(DBAPIError), session.begin():
        if corruption == "missing_holds":
            session.add(
                OrderFunding(
                    order_id=order.id,
                    mode="cash",
                    service_amount_rial=500_001,
                    cash_contribution_rial=500_001,
                    promotional_contribution_rial=0,
                    bank_base_remainder_rial=0,
                )
            )
            session.execute(
                update(ServiceOrder).where(ServiceOrder.id == order.id).values(status="reserved")
            )
        elif corruption in ("orphan_hold", "wrong_owner"):
            session.add(
                WalletHold(
                    order_id=order.id,
                    user_id=(
                        data.actor.user_id
                        if corruption == "orphan_hold"
                        else data.recipient.user_id
                    ),
                    source="cash",
                    amount_rial=100,
                )
            )
        elif corruption == "release_active":
            session.execute(
                update(WalletHold).values(status="released", closed_at=func.clock_timestamp())
            )
        else:
            session.execute(update(OrderFunding).values(mode="bonus"))


def test_outer_transaction_rolls_back_all_effects(engine, data):
    with Session(engine) as session, pytest.raises(RuntimeError), session.begin():
        credit(session, data, cash=500_001)
        order = make_order(session, data)
        orders.reserve_funding(
            session,
            data.actor,
            order.id,
            key="fund",
            mode="cash",
            verification=availability(session, order.id),
        )
        raise RuntimeError("abort caller")
    with Session(engine) as session:
        for model in (ServiceOrder, OrderFunding, WalletHold, IdempotencyRecord, JournalEntry):
            assert session.scalar(select(func.count()).select_from(model)) == 0
        assert amounts(session, data)["cash"].available_balance_rial == 0


@pytest.mark.parametrize("isolation", ["READ COMMITTED", "REPEATABLE READ"])
@pytest.mark.parametrize("first_action", ["hold", "debit"])
def test_posting_and_hold_share_the_same_serialization_fence(engine, data, isolation, first_action):
    with Session(engine) as session, session.begin():
        credit(session, data, cash=500_000)
        oid = make_order(session, data).id

    def debit(session):
        entry = create_entry(
            session,
            description="Synthetic competing debit",
            lines=[
                LineInput(account_id=data.cash, side="debit", amount_rials=400_000),
                LineInput(account_id=data.asset, side="credit", amount_rials=400_000),
            ],
        )
        post_entry(session, entry.id)

    def hold(session):
        raw_reserve(session, data, oid, 400_000)

    winner_action, loser_action = (hold, debit) if first_action == "hold" else (debit, hold)
    ready, release = Event(), Event()

    def winner():
        with Session(engine) as session, session.begin():
            winner_action(session)
            ready.set()
            assert release.wait(timeout=5)

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(winner)
        assert ready.wait(timeout=5)
        with engine.connect().execution_options(isolation_level=isolation) as connection:
            with Session(connection) as session, pytest.raises(DBAPIError), session.begin():
                assert amounts(session, data)["cash"].available_balance_rial == 500_000
                release.set()
                future.result(timeout=5)
                loser_action(session)
    with Session(engine) as session:
        assert amounts(session, data)["cash"].available_balance_rial == 100_000


def test_disabled_wallet_and_unposted_credit_are_not_spendable(engine, data):
    from flexvpn.models import LedgerAccount

    with Session(engine) as session, session.begin():
        credit(session, data, cash=500_001)
        create_entry(
            session,
            description="Unposted promotional credit",
            lines=[
                LineInput(account_id=data.asset, side="debit", amount_rials=500_001),
                LineInput(account_id=data.promotional, side="credit", amount_rials=500_001),
            ],
        )
        session.execute(
            update(LedgerAccount).where(LedgerAccount.id == data.cash).values(enabled=False)
        )
        order = make_order(session, data)
        funded = orders.reserve_funding(
            session,
            data.actor,
            order.id,
            key="fund",
            mode="combined",
            verification=availability(session, order.id),
        )
        assert funded.funding.bank_base_remainder_rial == 500_001
        assert amounts(session, data)["promotional"].posted_balance_rial == 0


def test_concurrent_close_and_funding_cannot_orphan_holds(engine, data):
    with Session(engine) as session, session.begin():
        credit(session, data, cash=500_001)
        oid = make_order(session, data).id
    barrier = Barrier(2)

    def operation(close):
        with Session(engine) as session, session.begin():
            barrier.wait(timeout=5)
            if close:
                orders.close_order(session, data.actor, oid, key="close")
            else:
                try:
                    orders.reserve_funding(
                        session,
                        data.actor,
                        oid,
                        key="fund",
                        mode="cash",
                        verification=availability(session, oid),
                    )
                except ValueError as exc:
                    assert "pending" in str(exc)

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(operation, [False, True]))
    with Session(engine) as session:
        assert orders.read_order(session, data.actor, oid).status == "cancelled"
        assert amounts(session, data)["cash"].available_balance_rial == 500_001
        assert (
            session.scalar(
                select(func.count()).select_from(WalletHold).where(WalletHold.status == "active")
            )
            == 0
        )


def test_database_validates_renewal_owner_and_quote_on_insert(engine, data, phase2_owner):
    with Session(engine) as session, session.begin():
        seed = subscription_seed(session, phase2_owner)
        sub = provision(session, seed)
        original = make_order(session, data)
        row = session.get(ServiceOrder, original.id)
        values = {c.name: getattr(row, c.name) for c in ServiceOrder.__table__.columns}
        target_id = sub.id
    for patch in (
        {"cost_per_gb_rial": 1},
        {"kind": "renewal", "target_subscription_id": target_id},
    ):
        with Session(engine) as session, pytest.raises(DBAPIError), session.begin():
            session.add(ServiceOrder(**{**values, "id": uuid4(), **patch}))


def test_wallet_cannot_be_overdrawn_even_without_holds(engine, data):
    with Session(engine) as session, pytest.raises(DBAPIError), session.begin():
        entry = create_entry(
            session,
            description="No negative wallet balances",
            lines=[
                LineInput(account_id=data.cash, side="debit", amount_rials=1),
                LineInput(account_id=data.asset, side="credit", amount_rials=1),
            ],
        )
        post_entry(session, entry.id)


def test_concurrent_first_wallet_creation_is_unique(engine, data):
    barrier = Barrier(3)

    def create(_):
        with Session(engine) as session, session.begin():
            barrier.wait(timeout=5)
            return sorted(w.account_id for w in ensure_wallets(session, data.recipient.user_id))

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(create, range(3)))
    assert results[0] == results[1] == results[2]
    with Session(engine) as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(WalletAccount)
                .where(WalletAccount.user_id == data.recipient.user_id)
            )
            == 2
        )
