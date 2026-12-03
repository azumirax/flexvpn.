# ruff: noqa: F811
"""P5 Part 3 (owner decision A): default service names are the commercial plan/TestOffer name.

Uniqueness stays per customer (uq_service_label_customer_live); provider identities untouched.
"""

from dataclasses import replace

import pytest
from order_helpers import wallet_order
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from test_orders_wallet import data  # noqa: F401
from test_test_offers import claim, foundation  # noqa: F401

from flexvpn import service_labels, subscriptions
from flexvpn.identity import VerifiedCustomerPrincipal, link_telegram_identity
from flexvpn.models import (
    ProviderBinding,
    ProviderOperation,
    ServicePresentation,
    Subscription,
    TestGrantOperation,
)
from flexvpn.provisioning import prepare_test_grant
from flexvpn.wallet import ensure_wallets

pytestmark = pytest.mark.integration


def _label(engine, user_id, sub_id):
    with Session(engine) as s, s.begin():
        return service_labels.ensure_label(s, VerifiedCustomerPrincipal(user_id), sub_id).label


def legacy_rename(engine, user_id, sub_id, label):
    """A name the customer chose while renaming was still offered (kept as history)."""
    from datetime import timedelta

    from sqlalchemy import func

    from flexvpn.models import ServiceLabelProposal

    with Session(engine) as s, s.begin():
        service_labels.ensure_label(s, VerifiedCustomerPrincipal(user_id), sub_id)
        presentation = s.get(ServicePresentation, sub_id)
        presentation.label = presentation.normalized_label = label
        at = s.scalar(select(func.now()))
        s.add(
            ServiceLabelProposal(
                subscription_id=sub_id,
                user_id=user_id,
                requested_label=label,
                proposed_label=label,
                normalized_label=label,
                created_at=at,
                expires_at=at + timedelta(minutes=10),
                confirmed_at=at,
            )
        )


def _deliver(s, _owner, data, order_id):
    """A prepared paid service (labels need no provider account)."""
    return subscriptions.prepare_paid_subscription(
        s, user_id=data.actor.user_id, product_id=data.product_id, source_ref=order_id
    )


def _trial(engine, user_id, offer):
    with Session(engine) as s, s.begin():
        s.execute(
            text(
                "UPDATE provider_groups g SET verified_at = now(), verified_origin = c.endpoint "
                "FROM provider_connections c WHERE c.id = g.provider_connection_id"
            )
        )
    grant = claim(engine, user_id, offer)
    with Session(engine) as s, s.begin():
        operation = prepare_test_grant(s, grant)
        return s.get(ProviderOperation, operation).subscription_id


def test_trials_take_the_testoffer_name_and_two_customers_may_share_it(engine, foundation):
    user, _, offers = foundation
    with Session(engine) as s, s.begin():
        other = link_telegram_identity(s, telegram_id=100000077).user_id
    mine = _trial(engine, user, offers[0])
    theirs = _trial(engine, other, offers[0])
    assert _label(engine, user, mine) == "Offer 0"
    assert _label(engine, other, theirs) == "Offer 0"  # same name, different customers: fine
    second = _trial(engine, user, offers[1])
    assert _label(engine, user, second) == "Offer 1"
    # Repeated allocation is stable (no re-roll, no suffix creep).
    assert _label(engine, user, mine) == "Offer 0"


def _second_customer(engine, data):
    with Session(engine) as s, s.begin():
        wallets = {w.source: w.account_id for w in ensure_wallets(s, data.recipient.user_id)}
    return replace(
        data,
        actor=data.recipient,
        recipient=data.actor,
        cash=wallets["cash"],
        promotional=wallets["promotional"],
    )


def test_paid_services_use_the_plan_name_with_per_customer_suffix(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        first = _deliver(s, phase2_owner, data, wallet_order(s, data)).id
        second = _deliver(s, phase2_owner, data, wallet_order(s, data)).id
        third = _deliver(s, phase2_owner, data, wallet_order(s, data)).id
        bindings = list(s.execute(select(ProviderBinding.username)))
    other = _second_customer(engine, data)
    with Session(engine) as s, s.begin():
        theirs = _deliver(s, phase2_owner, other, wallet_order(s, other)).id
    labels = [_label(engine, data.actor.user_id, sub) for sub in (first, second, third)]
    assert labels == ["ماهانه", "ماهانه-2", "ماهانه-3"]
    assert _label(engine, other.actor.user_id, theirs) == "ماهانه"
    with Session(engine) as s:
        # Labels are display only: no provider account or username was created or changed.
        assert list(s.execute(select(ProviderBinding.username))) == bindings
        assert set(s.scalars(select(Subscription.provider_account_id))) == {None}


def test_existing_and_customer_chosen_labels_are_never_overwritten(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        legacy = _deliver(s, phase2_owner, data, wallet_order(s, data)).id
        renamed = _deliver(s, phase2_owner, data, wallet_order(s, data)).id
        # A label allocated by an older release (random word) stays exactly as it is.
        s.add(
            ServicePresentation(
                subscription_id=legacy,
                user_id=data.actor.user_id,
                label="سرویس باران",
                normalized_label="سرویس باران",
            )
        )
    legacy_rename(engine, data.actor.user_id, renamed, "خانه")
    assert _label(engine, data.actor.user_id, legacy) == "سرویس باران"
    assert _label(engine, data.actor.user_id, renamed) == "خانه"


def test_released_label_is_reused_and_long_names_are_cut_safely(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        first = _deliver(s, phase2_owner, data, wallet_order(s, data)).id
    assert _label(engine, data.actor.user_id, first) == "ماهانه"
    with Session(engine) as s, s.begin():
        service_labels.release_label(s, first)  # deletion/refund releases the name
        second = _deliver(s, phase2_owner, data, wallet_order(s, data)).id
    assert _label(engine, data.actor.user_id, second) == "ماهانه"
    with Session(engine) as s, s.begin():
        s.execute(
            text("UPDATE products SET name = :name WHERE id = :id"),
            {"name": "پلن بسیار ویژهٔ نامحدود سه‌ماهه برای خانواده", "id": data.product_id},
        )
        third = _deliver(s, phase2_owner, data, wallet_order(s, data)).id
    label = _label(engine, data.actor.user_id, third)
    assert len(label) <= service_labels.MAX_LABEL_LENGTH and label.startswith("پلن بسیار")
    assert service_labels.normalize_label(label)[0] == label


def test_unreadable_commercial_name_falls_back_to_a_generic_label(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        s.execute(
            text("UPDATE products SET name = :name WHERE id = :id"),
            {"name": "⁣⁣", "id": data.product_id},
        )
        sub = _deliver(s, phase2_owner, data, wallet_order(s, data)).id
    assert _label(engine, data.actor.user_id, sub) == "سرویس"


def test_concurrent_first_views_allocate_one_label_each(engine, data, phase2_owner):
    from concurrent.futures import ThreadPoolExecutor

    with Session(engine) as s, s.begin():
        subs = [_deliver(s, phase2_owner, data, wallet_order(s, data)).id for _ in range(4)]
    with ThreadPoolExecutor(4) as pool:
        labels = list(pool.map(lambda sub: _label(engine, data.actor.user_id, sub), subs))
    assert sorted(labels) == sorted(["ماهانه", "ماهانه-2", "ماهانه-3", "ماهانه-4"])
    with Session(engine) as s:
        assert s.scalar(select(TestGrantOperation)) is None  # no trial side effects
