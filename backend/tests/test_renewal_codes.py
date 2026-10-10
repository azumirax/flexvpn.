# ruff: noqa: F811
"""Gift renewal via one-time owner-issued codes (supersedes the current-link design)."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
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


def test_preview_does_not_consume_and_order_binds_exactly_once(engine, data, phase2_owner):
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
        assert code.bound_order_id == order.id and code.purchaser_user_id == data.actor.user_id
        confirmation = s.get(GiftConfirmation, order.id)
        assert confirmation.method == "current_link" and confirmation.locator_version == code.id
        with pytest.raises(renewal_codes.RenewalCodeError) as error:
            renewal_codes.resolve_code(s, data.actor, raw)
        assert reason(error) == "used"
        other = VerifiedCustomerPrincipal(link_telegram_identity(s, telegram_id=555).user_id)
        with pytest.raises(PermissionError), s.begin_nested():
            gifts.create_gift_order(
                s,
                other,
                key="k2",
                product_id=data.product_id,
                confirmation=renewal_codes.confirmation_for(s, other, code.id),
            )
        # Owner cannot revoke a consumed code, and the replacement is a new record.
        assert renewal_codes.revoke_code(s, data.recipient, sub.id) is False
        assert s.scalar(select(func.count()).select_from(RenewalCode)) == 1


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


def test_concurrent_redemption_binds_once(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        _, sub = delivered(s, phase2_owner, data)
        raw = issue(s, data, sub).raw
        second = VerifiedCustomerPrincipal(link_telegram_identity(s, telegram_id=555).user_id)
        code_id = renewal_codes.resolve_code(s, data.actor, raw).code_id
    barrier = Barrier(2)

    def attempt(actor):
        try:
            with Session(engine) as t, t.begin():
                barrier.wait(timeout=10)
                confirmation = renewal_codes.confirmation_for(t, actor, code_id)
                gifts.create_gift_order(
                    t,
                    actor,
                    key=str(uuid4()),
                    product_id=data.product_id,
                    confirmation=confirmation,
                )
            return True
        except PermissionError:
            return False

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(attempt, [data.actor, second]))
    assert sorted(results) == [False, True]
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(RenewalCode)) == 1
        assert s.scalar(select(RenewalCode.bound_order_id)) is not None
