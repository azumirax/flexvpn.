"""Order, delivery and usage helpers shared by the commerce tests (formerly in the withdrawn
refund tests)."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from paid_fixtures import availability, create_order, prepare_version
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_orders_wallet import credit, make_order
from test_payments import submit

from flexvpn import orders, payments, provider_config, subscriptions
from flexvpn.models import (
    OrderProviderSelection,
    PaymentAttempt,
    PaymentReview,
    ProviderConnection,
    ProviderOperation,
    ServiceOrder,
    SubscriptionTerm,
)
from flexvpn.payment_matching import reevaluate_attempt
from flexvpn.payment_review import DecisionInput, decide_review
from flexvpn.payment_settlement import settle_wallet_order
from flexvpn.providers.base import (
    VerifiedFirstConnection,
    VerifiedOperationSuccess,
    VerifiedUsageObservation,
)


def wallet_order(s, data, cash=500001, promo=0):
    credit(s, data, cash=cash, promotional=promo)
    order = make_order(s, data)
    orders.reserve_funding(
        s,
        data.actor,
        order.id,
        key=str(uuid4()),
        mode="combined",
        verification=availability(s, order.id),
    )
    settle_wallet_order(
        s, data.actor, order.id, key=str(uuid4()), verification=availability(s, order.id)
    )
    return order.id


def deliver(s, owner, data, order_id):
    selection = s.get(OrderProviderSelection, order_id)
    if selection is None:
        # Retained historical migration fixtures predate frozen provider selections.
        order = s.get(ServiceOrder, order_id)
        assert order.purchaser_user_id != order.beneficiary_user_id
        prepare_version(s, order.product_version_id)
        _, _, group = provider_config.resolve_mapping(s, order.product_id)
        connection = s.get(ProviderConnection, group.provider_connection_id)
    else:
        connection = s.get(ProviderConnection, selection.provider_connection_id)
    sub = subscriptions.prepare_paid_subscription(
        s, user_id=data.actor.user_id, product_id=data.product_id, source_ref=order_id
    )
    op = s.scalar(select(ProviderOperation).where(ProviderOperation.business_key == order_id))
    subscriptions.start_operation(s, op.id)
    subscriptions.apply_verified_operation_success(
        s,
        VerifiedOperationSuccess(
            op.id, connection.id, "fixture", datetime.now(UTC), "fixture:success"
        ),
    )
    subscriptions.apply_verified_first_connection(
        s,
        VerifiedFirstConnection(
            sub.id, connection.id, "fixture", datetime.now(UTC), "fixture:first"
        ),
    )
    observe(s, sub, used=0)
    return sub


def observe(s, sub, used=0, fresh=True, remaining=None):
    term = s.get(SubscriptionTerm, sub.confirmed_term_id)
    at = datetime.now(UTC)
    return subscriptions.append_verified_usage(
        s,
        VerifiedUsageObservation(
            sub.id,
            sub.provider_connection_id,
            sub.provider_account_id,
            term.resulting_bytes - used if remaining is None else remaining,
            at,
            at + timedelta(days=3) if fresh else at,
            str(uuid4()),
            used,
        ),
    )


def bank_order(engine, setup, data, owner, *, cash=0, promo=0, target=None):
    with Session(engine) as s, s.begin():
        credit(s, data, cash=cash, promotional=promo)
        order = (
            make_order(s, data)
            if target is None
            else create_order(
                s,
                data.actor,
                key=str(uuid4()),
                data=orders.OrderInput(
                    product_id=data.product_id,
                    beneficiary_user_id=data.actor.user_id,
                    kind="renewal",
                    target_subscription_id=target,
                ),
            )
        )
        orders.reserve_funding(
            s,
            data.actor,
            order.id,
            key=str(uuid4()),
            mode="combined",
            verification=availability(s, order.id),
        )
        attempt = payments.create_attempt(
            s, data.actor, order.id, key=str(uuid4()), verification=availability(s, order.id)
        )
    submit(engine, setup, data, attempt)
    with Session(engine) as s, s.begin():
        attempt_id = s.scalar(select(PaymentAttempt.id).where(PaymentAttempt.order_id == order.id))
        reevaluate_attempt(s, attempt_id)
        review = s.scalar(select(PaymentReview).where(PaymentReview.attempt_id == attempt_id))
        decide_review(
            s,
            owner.principal,
            review.id,
            key=str(uuid4()),
            data=DecisionInput(
                action="ACCEPT",
                note="Synthetic verified transfer",
                actual_amount_rial=attempt.expected_amount_rial,
            ),
        )
    return order.id


def renewal(s, data, sub):
    order = create_order(
        s,
        data.actor,
        key=str(uuid4()),
        data=orders.OrderInput(
            product_id=data.product_id,
            beneficiary_user_id=data.actor.user_id,
            kind="renewal",
            target_subscription_id=sub.id,
        ),
    )
    orders.reserve_funding(
        s,
        data.actor,
        order.id,
        key=str(uuid4()),
        mode="cash",
        verification=availability(s, order.id),
    )
    settle_wallet_order(
        s, data.actor, order.id, key=str(uuid4()), verification=availability(s, order.id)
    )
    op = subscriptions.prepare_renewal(
        s,
        subscription_id=sub.id,
        product_id=data.product_id,
        source_ref=order.id,
        effective_at=datetime.now(UTC),
    )
    subscriptions.start_operation(s, op.id)
    subscriptions.apply_verified_operation_success(
        s,
        VerifiedOperationSuccess(
            op.id,
            sub.provider_connection_id,
            sub.provider_account_id,
            datetime.now(UTC),
            str(uuid4()),
        ),
    )
    observe(s, sub)
    return order.id, op.id
