# ruff: noqa: F811
"""Gift renewal via one-time owner-issued codes (supersedes the current-link design)."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4

import pytest
from paid_fixtures import availability
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session
from test_gifts import delivered
from test_orders_wallet import credit, data  # noqa: F401
from test_payments import setup  # noqa: F401

from flexvpn import gifts, orders, renewal_codes
from flexvpn.identity import VerifiedCustomerPrincipal, link_telegram_identity
from flexvpn.models import GiftConfirmation, OutboxEvent, RenewalCode, ServiceOrder
from flexvpn.payment_settlement import settle_wallet_order
from flexvpn.sms_config import now
from flexvpn.wallet import ensure_wallets


def issue(s, data, sub):
    return renewal_codes.issue_code(s, data.recipient, sub.id)


def redeem(s, data, raw, product=None, key=None):
    resolved = renewal_codes.resolve_code(s, data.actor, raw)
    return gifts.create_gift_order(
        s,
        data.actor,
        key=key or str(uuid4()),
        product_id=product or data.product_id,
        confirmation=renewal_codes.confirmation_for(s, data.actor, resolved.code_id),
    )


def reason(error):
    return error.value.reason


def test_issue_stores_digest_only_and_replaces_previous(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        _, sub = delivered(s, phase2_owner, data)
        first = issue(s, data, sub)
        second = issue(s, data, sub)
        assert first.raw != second.raw
        rows = list(s.scalars(select(RenewalCode)))
        assert len(rows) == 2 and sum(r.revoked_at is None for r in rows) == 1
        flat = " ".join(str(v) for r in rows for v in vars(r).values())
        assert first.raw not in flat and second.raw.replace("-", "") not in flat
        assert all(len(r.code_digest) == 64 for r in rows)
        assert second.expires_at - rows[0].created_at <= renewal_codes.CODE_TTL + timedelta(hours=1)
        with pytest.raises(renewal_codes.RenewalCodeError) as error:
            renewal_codes.resolve_code(s, data.actor, first.raw)
        assert reason(error) == "revoked"


def test_only_owner_issues_and_purchaser_gains_no_service_access(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        _, sub = delivered(s, phase2_owner, data)
        with pytest.raises(LookupError):
            renewal_codes.issue_code(s, data.actor, sub.id)
        with pytest.raises(LookupError):
            renewal_codes.revoke_code(s, data.actor, sub.id)
        raw = issue(s, data, sub).raw
        resolved = renewal_codes.resolve_code(s, data.actor, raw)
        assert set(vars(resolved)) == {
            "code_id",
            "label",
            "state",
            "beneficiary_telegram_id",
            "beneficiary_username",
        }
        assert resolved.beneficiary_telegram_id == 222
        with pytest.raises(LookupError):
            gifts.require_subscription_owner(s, data.actor, sub.id)


def test_malformed_unknown_expired_revoked_and_self_codes_fail_closed(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        _, sub = delivered(s, phase2_owner, data)
        issued = issue(s, data, sub)
        for bad in ("", "x" * 100, "ABCD", "1" * 24, "A" * 24, None):
            with pytest.raises(renewal_codes.RenewalCodeError) as error:
                renewal_codes.resolve_code(s, data.actor, bad)
            assert reason(error) == "invalid"
        # Owner cannot gift-renew to self through the purchaser path.
        with pytest.raises(PermissionError):
            renewal_codes.resolve_code(s, data.recipient, issued.raw)
        # Lower-case and separators are accepted; the code is still valid.
        assert renewal_codes.resolve_code(s, data.actor, issued.raw.lower().replace("-", " "))
        s.execute(
            update(RenewalCode).values(
                created_at=now(s) - timedelta(days=3), expires_at=now(s) - timedelta(days=1)
            )
        )
        with pytest.raises(renewal_codes.RenewalCodeError) as error:
            renewal_codes.resolve_code(s, data.actor, issued.raw)
        assert reason(error) == "expired"
        fresh = issue(s, data, sub)
        assert renewal_codes.revoke_code(s, data.recipient, sub.id) is True
        assert renewal_codes.revoke_code(s, data.recipient, sub.id) is False
        with pytest.raises(renewal_codes.RenewalCodeError) as error:
            renewal_codes.resolve_code(s, data.actor, fresh.raw)
        assert reason(error) == "revoked"


def fund_and_settle(s, actor, order_id, key):
    orders.reserve_funding(
        s, actor, order_id, key=f"fund-{key}", mode="cash", verification=availability(s, order_id)
    )
    return settle_wallet_order(
        s, actor, order_id, key=f"settle-{key}", verification=availability(s, order_id)
    )


def test_preview_and_order_do_not_consume_only_settlement_binds_once(engine, data, phase2_owner):
    """Issue #95 (owner decision): the code is consumed by the successful settlement only."""
    with Session(engine) as s, s.begin():
        _, sub = delivered(s, phase2_owner, data)
        raw = issue(s, data, sub).raw
        renewal_codes.resolve_code(s, data.actor, raw)
        renewal_codes.resolve_code(s, data.actor, raw)
        assert s.scalar(select(RenewalCode.bound_order_id)) is None
        gift = redeem(s, data, raw, key="k1")
        order = s.get(ServiceOrder, gift.order_id)
        assert (order.purchaser_user_id, order.beneficiary_user_id) == (
            data.actor.user_id,
            data.recipient.user_id,
        )
        assert order.kind == "renewal" and order.target_subscription_id == sub.id
        code = s.scalar(select(RenewalCode))
        confirmation = s.get(GiftConfirmation, order.id)
        assert confirmation.method == "current_link" and confirmation.locator_version == code.id
        # Creating the order (and showing its payment) does not burn the code.
        assert code.bound_order_id is None
        assert renewal_codes.resolve_code(s, data.actor, raw).code_id == code.id
        other = VerifiedCustomerPrincipal(link_telegram_identity(s, telegram_id=555).user_id)
        rival = gifts.create_gift_order(
            s,
            other,
            key="k2",
            product_id=data.product_id,
            confirmation=renewal_codes.confirmation_for(s, other, code.id),
        )
        credit(s, data, cash=500001)
        fund_and_settle(s, data.actor, gift.order_id, "first")
        s.refresh(code)
        assert code.bound_order_id == order.id and code.purchaser_user_id == data.actor.user_id
        with pytest.raises(renewal_codes.RenewalCodeError) as error:
            renewal_codes.resolve_code(s, data.actor, raw)
        assert reason(error) == "used"
        # The rival order can no longer be funded or paid: one code, one paid renewal.
        with pytest.raises(renewal_codes.RenewalCodeConsumed), s.begin_nested():
            orders.reserve_funding(
                s,
                other,
                rival.order_id,
                key="fund-rival",
                mode="cash",
                verification=availability(s, rival.order_id),
            )
        # A repeated settlement replays and never binds twice.
        fund_and_settle(s, data.actor, gift.order_id, "first")
        s.refresh(code)
        assert code.bound_order_id == order.id
        # Owner cannot revoke a consumed code, and the replacement is a new record.
        assert renewal_codes.revoke_code(s, data.recipient, sub.id) is False
        assert s.scalar(select(func.count()).select_from(RenewalCode)) == 1


def test_cancelled_or_unpaid_order_does_not_burn_the_code(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        _, sub = delivered(s, phase2_owner, data)
        raw = issue(s, data, sub).raw
        abandoned = redeem(s, data, raw, key="abandoned")
        orders.close_order(s, data.actor, abandoned.order_id, key="close")
        unpaid = redeem(s, data, raw, key="unpaid")
        assert s.scalar(select(RenewalCode.bound_order_id)) is None
        # The 48h code window ends just after the order was created; it can still be paid late.
        created = s.get(ServiceOrder, unpaid.order_id).created_at
        s.execute(
            update(RenewalCode).values(
                created_at=created - timedelta(days=2),
                expires_at=created + timedelta(microseconds=1),
            )
        )
        with pytest.raises(renewal_codes.RenewalCodeError) as error:
            renewal_codes.resolve_code(s, data.actor, raw)
        assert reason(error) == "expired"  # no new order can start
        credit(s, data, cash=500001)
        fund_and_settle(s, data.actor, unpaid.order_id, "late")
        assert s.scalar(select(RenewalCode.bound_order_id)) == unpaid.order_id


def test_reissued_code_refuses_settlement_of_an_order_naming_the_old_one(
    engine, data, phase2_owner
):
    with Session(engine) as s, s.begin():
        _, sub = delivered(s, phase2_owner, data)
        raw = issue(s, data, sub).raw
        gift = redeem(s, data, raw, key="old")
        credit(s, data, cash=500001)
        orders.reserve_funding(
            s,
            data.actor,
            gift.order_id,
            key="fund-old",
            mode="cash",
            verification=availability(s, gift.order_id),
        )
        issue(s, data, sub)  # the owner replaces the code: the old one is revoked
        with pytest.raises(renewal_codes.RenewalCodeConsumed), s.begin_nested():
            settle_wallet_order(
                s,
                data.actor,
                gift.order_id,
                key="settle-old",
                verification=availability(s, gift.order_id),
            )
        assert s.scalar(select(ServiceOrder.status).where(ServiceOrder.id == gift.order_id)) == (
            "reserved"
        )


def test_order_bound_before_issue_95_still_settles(engine, data, phase2_owner):
    """Orders created by the earlier release already hold their code; settlement replays."""
    with Session(engine) as s, s.begin():
        _, sub = delivered(s, phase2_owner, data)
        raw = issue(s, data, sub).raw
        gift = redeem(s, data, raw, key="legacy")
        s.execute(
            update(RenewalCode).values(
                bound_order_id=gift.order_id, purchaser_user_id=data.actor.user_id, bound_at=now(s)
            )
        )
        credit(s, data, cash=500001)
        fund_and_settle(s, data.actor, gift.order_id, "legacy")
        assert s.scalar(select(RenewalCode.bound_order_id)) == gift.order_id


def test_double_tap_replays_one_order_and_failed_validation_does_not_burn(
    engine, data, phase2_owner
):
    with Session(engine) as s, s.begin():
        _, sub = delivered(s, phase2_owner, data)
        raw = issue(s, data, sub).raw
        code_id = renewal_codes.resolve_code(s, data.actor, raw).code_id
        with pytest.raises(Exception), s.begin_nested():  # noqa: B017
            gifts.create_gift_order(
                s,
                data.actor,
                key="bad",
                product_id=uuid4(),
                confirmation=renewal_codes.confirmation_for(s, data.actor, code_id),
            )
        assert s.scalar(select(RenewalCode.bound_order_id)) is None
        first = redeem(s, data, raw, key="same")
        again = gifts.create_gift_order(
            s,
            data.actor,
            key="same",
            product_id=data.product_id,
            confirmation=renewal_codes.confirmation_for(s, data.actor, code_id),
        )
        assert again.order_id == first.order_id
        assert s.scalar(select(func.count()).select_from(ServiceOrder)) == 2  # seed + renewal


def test_revoked_between_preview_and_confirmation_is_stale(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        _, sub = delivered(s, phase2_owner, data)
        raw = issue(s, data, sub).raw
        resolved = renewal_codes.resolve_code(s, data.actor, raw)
        confirmation = renewal_codes.confirmation_for(s, data.actor, resolved.code_id)
        renewal_codes.revoke_code(s, data.recipient, sub.id)
        with pytest.raises(PermissionError):
            gifts.create_gift_order(
                s, data.actor, key="x", product_id=data.product_id, confirmation=confirmation
            )


def test_cross_group_and_unavailable_plan_block_before_financial_effects(
    engine, data, phase2_owner
):
    with Session(engine) as s, s.begin():
        _, sub = delivered(s, phase2_owner, data)
        raw = issue(s, data, sub).raw
        code_id = renewal_codes.resolve_code(s, data.actor, raw).code_id
        before = s.scalar(select(func.count()).select_from(ServiceOrder))
        from flexvpn.models import ProductProviderMapping

        for mapping in s.scalars(select(ProductProviderMapping)):
            mapping.enabled = False
        s.flush()
        with pytest.raises((ValueError, orders.RenewalGroupUnavailable)), s.begin_nested():
            gifts.create_gift_order(
                s,
                data.actor,
                key="grp",
                product_id=data.product_id,
                confirmation=renewal_codes.confirmation_for(s, data.actor, code_id),
            )
        assert s.scalar(select(func.count()).select_from(ServiceOrder)) == before
        assert s.scalar(select(RenewalCode.bound_order_id)) is None


def test_deleted_service_blocks_issue_and_redeem(engine, data, phase2_owner):
    from flexvpn.models import SubscriptionRestriction

    with Session(engine) as s, s.begin():
        _, sub = delivered(s, phase2_owner, data)
        raw = issue(s, data, sub).raw
        s.add(SubscriptionRestriction(subscription_id=sub.id, reason="VOLUNTARY_DELETE"))
        s.flush()
        with pytest.raises(renewal_codes.RenewalCodeError) as error:
            renewal_codes.resolve_code(s, data.actor, raw)
        assert reason(error) == "unavailable"
        with pytest.raises(renewal_codes.RenewalCodeError):
            issue(s, data, sub)


def test_paid_renewal_notifies_both_parties_without_secrets(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        _, sub = delivered(s, phase2_owner, data)
        raw = issue(s, data, sub).raw
        gift = redeem(s, data, raw)
        credit(s, data, cash=500001)
        orders.reserve_funding(
            s,
            data.actor,
            gift.order_id,
            key="fund",
            mode="cash",
            verification=availability(s, gift.order_id),
        )
        settle_wallet_order(
            s, data.actor, gift.order_id, key="settle", verification=availability(s, gift.order_id)
        )
        events = list(
            s.scalars(
                select(OutboxEvent).where(
                    OutboxEvent.event_type == "gift.settled",
                    OutboxEvent.payload["order_id"].astext == str(gift.order_id),
                )
            )
        )
        assert {e.payload["template"] for e in events} == {
            "gift_settled_purchaser",
            "gift_settled_recipient",
        }
        assert {e.aggregate_id for e in events} == {data.actor.user_id, data.recipient.user_id}
        assert raw.replace("-", "") not in str([e.payload for e in events])
        # Settlement does not transfer ownership or re-open the code.
        assert s.get(type(sub), sub.id).user_id == data.recipient.user_id
        with pytest.raises(renewal_codes.RenewalCodeError) as error:
            renewal_codes.resolve_code(s, data.actor, raw)
        assert reason(error) == "used"


def test_concurrent_settlement_binds_once(engine, data, phase2_owner):
    """Two purchasers hold open orders for one code; concurrent payment settles exactly one."""
    with Session(engine) as s, s.begin():
        _, sub = delivered(s, phase2_owner, data)
        raw = issue(s, data, sub).raw
        second = VerifiedCustomerPrincipal(link_telegram_identity(s, telegram_id=555).user_id)
        code_id = renewal_codes.resolve_code(s, data.actor, raw).code_id
        credit(s, data, cash=500001)
        wallets = {w.source: w.account_id for w in ensure_wallets(s, second.user_id)}
        credit(
            s,
            SimpleNamespace(cash=wallets["cash"], promotional=None, asset=data.asset),
            cash=500001,
        )
        orders_by_actor = {}
        for actor in (data.actor, second):
            gift = gifts.create_gift_order(
                s,
                actor,
                key=str(uuid4()),
                product_id=data.product_id,
                confirmation=renewal_codes.confirmation_for(s, actor, code_id),
            )
            orders.reserve_funding(
                s,
                actor,
                gift.order_id,
                key=str(uuid4()),
                mode="cash",
                verification=availability(s, gift.order_id),
            )
            orders_by_actor[actor] = gift.order_id
    with Session(engine) as s:
        assert s.scalar(select(RenewalCode.bound_order_id).where(RenewalCode.id == code_id)) is None
    barrier = Barrier(2)

    def attempt(actor):
        try:
            with Session(engine) as t, t.begin():
                order_id = orders_by_actor[actor]
                verification = availability(t, order_id)
                barrier.wait(timeout=10)
                settle_wallet_order(t, actor, order_id, key=str(uuid4()), verification=verification)
            return True
        except ValueError:
            return False

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(attempt, [data.actor, second]))
    assert sorted(results) == [False, True]
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(RenewalCode)) == 1
        bound = s.scalar(select(RenewalCode.bound_order_id))
        assert bound in orders_by_actor.values()
        paid = s.scalars(
            select(ServiceOrder.id).where(
                ServiceOrder.id.in_(orders_by_actor.values()), ServiceOrder.status == "paid"
            )
        ).all()
        assert paid == [bound]
