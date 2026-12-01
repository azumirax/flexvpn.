# ruff: noqa: F811
import io
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from catalog_fixtures import publish_version
from paid_fixtures import availability, create_order
from pydantic import SecretStr, ValidationError
from sqlalchemy import event, func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_orders_wallet import credit, data, make_order  # noqa: F401

from flexvpn import orders, payments
from flexvpn.access import PermissionDenied
from flexvpn.audit import AuditAction
from flexvpn.catalog import VersionInput
from flexvpn.idempotency import IdempotencyConflict
from flexvpn.models import (
    AdminAuditLog,
    AmountReservation,
    IdempotencyRecord,
    JournalEntry,
    LatePaymentClaim,
    OrderFunding,
    PaymentAttempt,
    PaymentPolicyVersion,
    PaymentReceipt,
    ServiceOrder,
    StoredFile,
    WalletHold,
)
from flexvpn.payment_config import (
    BankInput,
    PaymentPolicyInput,
    TransferDetails,
    create_destination,
    publish_policy,
    save_bank,
    set_destination_state,
    store_transfer_details,
)
from flexvpn.storage import FileService, LocalPrivateStorage

# New receipt uploads are JPEG/PNG only (owner decision 2026-11-01, spec §4.5). PDF bytes stay
# for the refusal tests; receipts stored as PDF before that remain readable.
RECEIPT = b"\x89PNG\r\n\x1a\nSynthetic receipt evidence, never payment proof"
PDF = b"%PDF-1.4\nSynthetic receipt evidence, never payment proof\n%%EOF"
LEGACY_POLICY = PaymentPolicyInput(initial_uplift_toman=5, step_toman=5, max_uplift_toman=15)


@dataclass
class Setup:
    files: FileService
    bank: UUID
    destination: UUID
    policy: UUID


@pytest.fixture
def setup(engine, phase2_owner, tmp_path):
    root = tmp_path / "private"
    root.mkdir(mode=0o700)
    files = FileService(engine, LocalPrivateStorage(root))
    details_id = store_transfer_details(
        files,
        TransferDetails(recipient_name="Synthetic Recipient", number=SecretStr("0000000000000018")),
    )
    with Session(engine) as session, session.begin():
        bank = save_bank(
            session, phase2_owner.principal, BankInput(key="synthetic", name="Test Bank")
        )
        # The pre-ceiling default (+5 / +5 / +15 toman), as on existing installations.
        policy = publish_policy(session, phase2_owner.principal, LEGACY_POLICY)
        destination = create_destination(
            session,
            phase2_owner.principal,
            bank_id=bank,
            kind="card",
            details_file_id=details_id,
            files=files,
        )
    return Setup(files, bank, destination, policy)


def attempt(session, data, *, key=None):
    order = make_order(session, data)
    orders.reserve_funding(
        session,
        data.actor,
        order.id,
        key=str(uuid4()),
        mode="cash",
        verification=availability(session, order.id),
    )
    return order, payments.create_attempt(
        session,
        data.actor,
        order.id,
        key=key or str(uuid4()),
        verification=availability(session, order.id),
    )


def configure(engine, phase2_owner, **kwargs):
    with Session(engine) as session, session.begin():
        return publish_policy(session, phase2_owner.principal, PaymentPolicyInput(**kwargs))


def expired(engine, data, phase2_owner, **policy):
    configure(engine, phase2_owner, window_seconds=1, **policy)
    with Session(engine) as session, session.begin():
        order, view = attempt(session, data)
    time.sleep(1.05)
    with Session(engine) as session, session.begin():
        payments.expire_attempt(session, data.actor, view.public_token, key="expire")
    return order, view


def submit(engine, setup, data, view, *, key="receipt", content=RECEIPT, kind="normal", actor=None):
    return payments.submit_receipt(
        engine,
        setup.files,
        actor or data.actor,
        view.public_token,
        key=key,
        source=io.BytesIO(content),
        content_type="image/png",
        submission_type=kind,
    )


def test_attempt_from_funding_policy_and_checkout(engine, setup, data):  # noqa: F811
    with Session(engine) as session, session.begin():
        credit(session, data, cash=1)
        order, view = attempt(session, data)
        assert view.base_remainder_rial == 500000
        assert view.uplift_rial == 50 and view.expected_amount_rial == 500050
        assert view.deadline - view.created_at == payments.timedelta(seconds=900)
        assert re.fullmatch(r"[A-Za-z0-9_-]{43}", view.public_token)
        assert str(order.id) not in view.public_token
        checkout = payments.read_checkout(session, data.actor, view.public_token, setup.files)
        assert checkout.bank_name == "Test Bank"
        assert checkout.payable_amount_rial == 500050
        assert checkout.payable_amount_toman == 50005
        assert checkout.rial_copy_value == "500050" and checkout.toman_copy_value == "50005"
        assert checkout.destination_copy_value == "0000000000000018"
        assert checkout.normal_receipt_allowed and not checkout.late_payment_applicable
        assert checkout.deadline > checkout.server_now
        assert (
            not {
                "order_id",
                "file_id",
                "details_file_id",
                "storage_key",
                "path",
                "cost_per_gb_rial",
                "wallet",
                "subscription",
            }
            & checkout.model_dump().keys()
        )
        assert session.scalar(select(func.count()).select_from(AmountReservation)) == 1
        assert session.get(ServiceOrder, order.id).status == "reserved"
        assert session.scalar(select(func.count()).select_from(WalletHold)) == 1


def test_nonwhole_toman_is_exact_without_rounding(engine, setup, data):  # noqa: F811
    with Session(engine) as session, session.begin():
        _, view = attempt(session, data)
        checkout = payments.read_checkout(session, data.actor, view.public_token, setup.files)
        assert checkout.payable_amount_rial == 500051
        assert checkout.payable_amount_toman is None
        assert checkout.exact_amount_toman == checkout.toman_copy_value == "50005.1"
        assert type(checkout.payable_amount_rial) is int


@pytest.mark.parametrize("value", [1.1, True, "5", -1])
def test_policy_rejects_noninteger_or_negative_money(value):
    with pytest.raises(ValidationError):
        PaymentPolicyInput(initial_uplift_toman=value)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"step_toman": 0},
        {"initial_uplift_toman": 20, "max_uplift_toman": 15},
        {"max_uplift_toman": 1501},
        {"initial_uplift_toman": 1501},
        {"step_toman": 1501},
        {"window_seconds": 0},
        {"receipt_content_types": ("image/png",)},  # receipt limits are not an Admin setting
    ],
)
def test_invalid_policy(kwargs):
    with pytest.raises(ValidationError):
        PaymentPolicyInput(**kwargs)


def test_policy_conversion_candidates_maximum_and_exhaustion(engine, setup, data, phase2_owner):  # noqa: F811
    configure(engine, phase2_owner, initial_uplift_toman=7, step_toman=3, max_uplift_toman=13)
    with Session(engine) as session, session.begin():
        views = [attempt(session, data)[1] for _ in range(3)]
        assert [v.uplift_rial for v in views] == [70, 100, 130]
        assert [v.expected_amount_rial for v in views] == [500071, 500101, 500131]
        assert len({v.public_token for v in views}) == 3
        order = make_order(session, data)
        orders.reserve_funding(
            session,
            data.actor,
            order.id,
            key="fund",
            mode="cash",
            verification=availability(session, order.id),
        )
        before = session.scalar(select(func.count()).select_from(IdempotencyRecord))
        with pytest.raises(payments.PaymentUnavailable, match="temporarily"):
            payments.create_attempt(
                session,
                data.actor,
                order.id,
                key="unavailable",
                verification=availability(session, order.id),
            )
        assert session.scalar(select(func.count()).select_from(PaymentAttempt)) == 3
        assert session.scalar(select(func.count()).select_from(AmountReservation)) == 3
        assert session.scalar(select(func.count()).select_from(IdempotencyRecord)) == before


def test_multiple_destinations_and_archive_history(engine, setup, data, phase2_owner):  # noqa: F811
    configure(engine, phase2_owner, initial_uplift_toman=5, max_uplift_toman=5)
    details_id = store_transfer_details(
        setup.files,
        TransferDetails(
            recipient_name="Second Synthetic Recipient", number=SecretStr("0000000000000026")
        ),
    )
    with Session(engine) as session, session.begin():
        second = create_destination(
            session,
            phase2_owner.principal,
            bank_id=setup.bank,
            kind="card",
            details_file_id=details_id,
            files=setup.files,
            priority=1,
        )
        _, first = attempt(session, data)
        _, other = attempt(session, data)
        assert first.expected_amount_rial == other.expected_amount_rial
        rows = list(session.scalars(select(PaymentAttempt)))
        assert {r.destination_id for r in rows} == {setup.destination, second}
        set_destination_state(
            session,
            phase2_owner.principal,
            setup.destination,
            is_active=False,
            payment_eligible=False,
        )
        configure_bank = BankInput(key="synthetic", name="Edited Bank", is_active=False)
        save_bank(session, phase2_owner.principal, configure_bank, bank_id=setup.bank)
        checkout = payments.read_checkout(session, data.actor, first.public_token, setup.files)
        assert checkout.bank_name == "Test Bank" and checkout.normal_receipt_allowed
        with pytest.raises(payments.PaymentUnavailable):
            attempt(session, data)


@pytest.mark.parametrize("inactive,eligible", [(False, False), (True, True)])
def test_ineligible_destination_not_allocated(
    engine, setup, data, phase2_owner, inactive, eligible
):  # noqa: F811
    with Session(engine) as session, session.begin():
        set_destination_state(
            session,
            phase2_owner.principal,
            setup.destination,
            is_active=not inactive,
            payment_eligible=eligible,
        )
        with pytest.raises(payments.PaymentUnavailable):
            attempt(session, data)
        assert session.scalar(select(func.count()).select_from(PaymentAttempt)) == 0


def test_catalog_and_policy_edits_keep_historical_attempt_terms(engine, setup, data, phase2_owner):  # noqa: F811
    with Session(engine) as session, session.begin():
        order = make_order(session, data)
        orders.reserve_funding(
            session,
            data.actor,
            order.id,
            key="fund",
            mode="cash",
            verification=availability(session, order.id),
        )
        publish_version(
            session,
            phase2_owner.principal,
            data.product_id,
            VersionInput(
                duration_days=30,
                traffic_bytes=1000,
                selling_price_rials=9000000,
                cost_per_gb_rials=0,
            ),
        )
        view = payments.create_attempt(
            session,
            data.actor,
            order.id,
            key="create",
            verification=availability(session, order.id),
        )
    configure(
        engine, phase2_owner, window_seconds=30, initial_uplift_toman=100, max_uplift_toman=100
    )
    with Session(engine) as session:
        row = session.scalar(
            select(PaymentAttempt).where(PaymentAttempt.public_token == view.public_token)
        )
        assert row.policy_version_id == setup.policy
        assert row.expected_amount_rial == 500051
        assert row.deadline - row.created_at == payments.timedelta(seconds=900)
        assert session.get(PaymentPolicyVersion, setup.policy).initial_uplift_rial == 50


def test_fully_wallet_funded_and_unfunded_order_rejected(engine, setup, data):  # noqa: F811
    with Session(engine) as session, session.begin():
        credit(session, data, cash=500001)
        order = make_order(session, data)
        with pytest.raises(ValueError, match="funding"):
            payments.create_attempt(
                session,
                data.actor,
                order.id,
                key="unfunded",
                verification=availability(session, order.id),
            )
        funded = orders.reserve_funding(
            session,
            data.actor,
            order.id,
            key="fund",
            mode="cash",
            verification=availability(session, order.id),
        )
        assert funded.funding.bank_base_remainder_rial == 0
        with pytest.raises(ValueError, match="wallet-funded"):
            payments.create_attempt(
                session,
                data.actor,
                order.id,
                key="unnecessary",
                verification=availability(session, order.id),
            )
        assert session.scalar(select(func.count()).select_from(PaymentAttempt)) == 0


def test_attempt_idempotency_and_changed_request_conflict(engine, setup, data):  # noqa: F811
    with Session(engine) as session, session.begin():
        order, first = attempt(session, data, key="same")
        retry = payments.create_attempt(
            session, data.actor, order.id, key="same", verification=availability(session, order.id)
        )
        assert first == retry
        assert (
            payments.create_attempt(
                session,
                data.actor,
                order.id,
                key="another",
                verification=availability(session, order.id),
            )
            == first
        )
        with pytest.raises(IdempotencyConflict):
            payments.create_attempt(
                session,
                data.actor,
                uuid4(),
                key="same",
                verification=availability(session, uuid4()),
            )
        assert session.scalar(select(func.count()).select_from(PaymentAttempt)) == 1
        assert session.scalar(select(func.count()).select_from(AmountReservation)) == 1


@pytest.mark.parametrize("same_key", [False, True])
def test_real_postgres_race_reservations_and_retry(engine, setup, data, same_key):  # noqa: F811
    actors = [data.actor, data.actor if same_key else data.recipient]
    with Session(engine) as session, session.begin():
        order_ids = []
        for index in range(1 if same_key else 2):
            actor = actors[index]
            order = create_order(
                session,
                actor,
                key=str(uuid4()),
                data=orders.OrderInput(
                    product_id=data.product_id, beneficiary_user_id=actor.user_id
                ),
            )
            orders.reserve_funding(
                session,
                actor,
                order.id,
                key=str(uuid4()),
                mode="cash",
                verification=availability(session, order.id),
            )
            order_ids.append(order.id)
    barrier = Barrier(2)

    def run(index):
        with Session(engine) as session, session.begin():
            # D.4 serializes funding/amount/stock under the financial pipeline lock.
            # Synchronize entry, never wait for a peer while holding that DB lock.
            barrier.wait(timeout=10)
            return payments.create_attempt(
                session,
                actors[index],
                order_ids[0 if same_key else index],
                key="same" if same_key else str(index),
                verification=availability(session, order_ids[0 if same_key else index]),
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        views = list(pool.map(run, range(2)))
    with Session(engine) as session:
        rows = list(session.scalars(select(AmountReservation)))
        assert len(rows) == (1 if same_key else 2)
        assert len({(r.destination_id, r.exact_amount_rial) for r in rows}) == len(rows)
        assert all(r.status == "held" for r in rows)
        assert {v.uplift_rial for v in views} == ({50} if same_key else {50, 100})
        assert session.scalar(select(func.count()).select_from(PaymentAttempt)) == len(rows)


def test_expiration_reuse_history_and_idempotent_release(engine, setup, data, phase2_owner):  # noqa: F811
    # A single configured amount forces reuse; otherwise a fresh amount is preferred.
    order, old = expired(engine, data, phase2_owner, max_uplift_toman=1)
    with Session(engine) as session, session.begin():
        for key in ("expire", "new-expire"):
            assert (
                payments.expire_attempt(session, data.actor, old.public_token, key=key).status
                == "expired"
            )
        fresh = payments.create_attempt(
            session, data.actor, order.id, key="new", verification=availability(session, order.id)
        )
        assert fresh.expected_amount_rial == old.expected_amount_rial
        assert fresh.public_token != old.public_token
        assert (
            payments.create_attempt(
                session,
                data.actor,
                order.id,
                key="unused-new-key",
                verification=availability(session, order.id),
            )
            == fresh
        )
        reservations = list(session.scalars(select(AmountReservation)))
        assert len(reservations) == 2 and {r.status for r in reservations} == {"held", "released"}
        assert session.scalar(select(func.count()).select_from(PaymentAttempt)) == 2
        assert session.get(OrderFunding, order.id).bank_base_remainder_rial == 500001
        events = list(
            session.scalars(
                select(AdminAuditLog).where(AdminAuditLog.action == AuditAction.ATTEMPT_EXPIRED)
            )
        )
        assert len(events) == 1


def test_deadline_prevents_early_expiry(engine, setup, data):  # noqa: F811
    with Session(engine) as session, session.begin():
        _, view = attempt(session, data)
        with pytest.raises(ValueError, match="still valid"):
            payments.expire_attempt(session, data.actor, view.public_token, key="too-early")
        assert session.scalar(select(AmountReservation.status)) == "held"


def test_order_cancellation_releases_bank_and_wallet_holds(engine, setup, data):  # noqa: F811
    with Session(engine) as session, session.begin():
        credit(session, data, cash=100000)
        order, view = attempt(session, data)
        orders.close_order(session, data.actor, order.id, key="close")
        checkout = payments.read_checkout(session, data.actor, view.public_token, setup.files)
        assert checkout.status == "cancelled" and not checkout.normal_receipt_allowed
        # The exact amount stays exclusive until its own deadline, never longer.
        assert session.scalar(select(AmountReservation.status)) == "held"
        assert session.scalar(select(WalletHold.status)) == "released"
        assert session.get(OrderFunding, order.id).cash_contribution_rial == 100000


def test_multiple_private_receipts_retries_and_no_financial_effect(engine, setup, data):  # noqa: F811
    with Session(engine) as session, session.begin():
        order, view = attempt(session, data)
    first = submit(engine, setup, data, view)
    assert submit(engine, setup, data, view) == first
    other = submit(engine, setup, data, view, key="other", content=RECEIPT + b"\nsecond")
    assert other.id != first.id
    with pytest.raises(IdempotencyConflict):
        submit(engine, setup, data, view, content=RECEIPT + b"changed")
    with Session(engine) as session:
        receipts = list(session.scalars(select(PaymentReceipt)))
        assert len(receipts) == 2
        assert all(
            r.uploader_user_id == data.actor.user_id and r.submission_type == "normal"
            for r in receipts
        )
        for receipt in receipts:
            metadata = setup.files.metadata(receipt.file_id)
            assert metadata.checksum_sha256 == receipt.checksum_sha256
            assert metadata.byte_size == receipt.byte_size
            with setup.files.open(receipt.file_id) as stream:
                assert stream.read().startswith(b"\x89PNG")
        assert session.scalar(select(PaymentAttempt.status)) == "evidence_submitted"
        assert session.get(ServiceOrder, order.id).status == "reserved"
        assert session.scalar(select(AmountReservation.status)) == "held"
        assert session.scalar(select(func.count()).select_from(JournalEntry)) == 0
        assert "file_id" not in first.model_dump() and "storage_key" not in first.model_dump()
        assert session.scalar(select(func.count()).select_from(StoredFile)) == 3


@pytest.mark.parametrize(
    "content,content_type",
    [
        (b"", "application/pdf"),
        (b"<html>x</html>", "application/pdf"),
        (PDF, "text/html"),
        (b"\x89PNG\r\n\x1a\n", "application/pdf"),
        # Genuine PDF bytes: no longer accepted for new uploads (spec §4.5).
        (PDF, "application/pdf"),
    ],
)
def test_receipt_validation(engine, setup, data, content, content_type):  # noqa: F811
    with Session(engine) as session, session.begin():
        _, view = attempt(session, data)
    with pytest.raises(ValueError):
        payments.submit_receipt(
            engine,
            setup.files,
            data.actor,
            view.public_token,
            key="invalid",
            source=io.BytesIO(content),
            content_type=content_type,
        )
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(PaymentReceipt)) == 0
        assert session.scalar(select(func.count()).select_from(StoredFile)) == 1


def test_receipt_size_and_historical_policy(engine, setup, data, phase2_owner):  # noqa: F811
    with Session(engine) as session, session.begin():
        # A stored version with a tiny receipt limit (versions are immutable; a new one is added).
        current = session.scalar(
            select(PaymentPolicyVersion).where(PaymentPolicyVersion.is_current)
        )
        current.is_current = False
        session.flush()
        session.add(
            PaymentPolicyVersion(
                window_seconds=900,
                sms_grace_seconds=900,
                late_window_seconds=3600,
                initial_uplift_rial=10,
                step_rial=10,
                max_uplift_rial=15_000,
                receipt_max_bytes=10,
                receipt_content_types=list(current.receipt_content_types),
            )
        )
        session.flush()
        _, view = attempt(session, data)
    second = configure(engine, phase2_owner)
    with Session(engine) as session:
        # A new Admin version keeps the current receipt limits (not an Admin setting).
        assert session.get(PaymentPolicyVersion, second).receipt_max_bytes == 10
    with pytest.raises(ValueError, match="size"):
        submit(engine, setup, data, view)


def test_expired_normal_rejected_late_claim_and_evidence_no_relock(
    engine, setup, data, phase2_owner
):  # noqa: F811
    _, old = expired(engine, data, phase2_owner, max_uplift_toman=1)
    with pytest.raises(payments.NormalWindowExpired):
        submit(engine, setup, data, old)
    with Session(engine) as session, session.begin():
        _, fresh = attempt(session, data)
        assert fresh.expected_amount_rial == old.expected_amount_rial
        claim = payments.create_late_claim(session, data.actor, old.public_token, key="claim")
        assert (
            payments.create_late_claim(session, data.actor, old.public_token, key="claim") == claim
        )
        assert (
            payments.create_late_claim(session, data.actor, old.public_token, key="different")
            == claim
        )
        assert claim.status == "manual_review"
    receipt = submit(engine, setup, data, old, key="late-receipt", kind="late")
    assert submit(engine, setup, data, old, key="late-receipt", kind="late") == receipt
    submit(engine, setup, data, old, key="late-second", kind="late", content=RECEIPT + b"\nother")
    with Session(engine) as session:
        oldrow = session.scalar(
            select(PaymentAttempt).where(PaymentAttempt.public_token == old.public_token)
        )
        freshrow = session.scalar(
            select(PaymentAttempt).where(PaymentAttempt.public_token == fresh.public_token)
        )
        assert oldrow.status == "expired" and freshrow.status == "awaiting_evidence"
        assert (
            session.scalar(
                select(AmountReservation.status).where(AmountReservation.attempt_id == oldrow.id)
            )
            == "released"
        )
        assert (
            session.scalar(
                select(AmountReservation.status).where(AmountReservation.attempt_id == freshrow.id)
            )
            == "held"
        )
        assert session.scalar(select(func.count()).select_from(LatePaymentClaim)) == 1
        receipts = list(session.scalars(select(PaymentReceipt)))
        assert len(receipts) == 2 and all(r.late_claim_id == claim.id for r in receipts)
        assert session.scalar(select(func.count()).select_from(JournalEntry)) == 0
        checkout = payments.read_checkout(session, data.actor, old.public_token, setup.files)
        assert checkout.late_payment_applicable and not checkout.normal_receipt_allowed


def test_deadline_without_worker_disables_normal_and_claim_expires_safely(
    engine, setup, data, phase2_owner
):  # noqa: F811
    configure(engine, phase2_owner, window_seconds=1)
    with Session(engine) as session, session.begin():
        _, view = attempt(session, data)
    time.sleep(1.05)
    with Session(engine) as session:
        checkout = payments.read_checkout(session, data.actor, view.public_token, setup.files)
        assert checkout.status == "expired" and not checkout.normal_receipt_allowed
        assert checkout.late_payment_applicable
        assert session.scalar(select(PaymentAttempt.status)) == "awaiting_evidence"
        assert session.scalar(select(AmountReservation.status)) == "held"
    with pytest.raises(payments.NormalWindowExpired):
        submit(engine, setup, data, view)
    with Session(engine) as session, session.begin():
        claim = payments.create_late_claim(session, data.actor, view.public_token, key="late")
        assert claim.status == "manual_review"
        assert session.scalar(select(PaymentAttempt.status)) == "expired"
        assert session.scalar(select(AmountReservation.status)) == "released"


def test_normal_retry_after_expiry_reuses_prior_receipt(
    engine, setup, data, phase2_owner, db_clock
):  # noqa: F811
    configure(engine, phase2_owner, window_seconds=1)
    db_clock.freeze()
    with Session(engine) as session, session.begin():
        _, view = attempt(session, data)
    first = submit(engine, setup, data, view)
    db_clock.advance(1.05)
    assert submit(engine, setup, data, view) == first
    with pytest.raises(payments.NormalWindowExpired):
        submit(engine, setup, data, view, key="new")
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(PaymentReceipt)) == 1


def test_active_attempt_cannot_claim_late_or_upload_late(engine, setup, data):  # noqa: F811
    with Session(engine) as session, session.begin():
        _, view = attempt(session, data)
        with pytest.raises(ValueError, match="expired"):
            payments.create_late_claim(session, data.actor, view.public_token, key="late")
    with pytest.raises(ValueError, match="claim"):
        submit(engine, setup, data, view, kind="late")


@pytest.mark.parametrize("operation", ["checkout", "receipt", "late", "create", "expire"])
def test_other_customer_denied(engine, setup, data, operation):  # noqa: F811
    with Session(engine) as session, session.begin():
        order, view = attempt(session, data)
    with Session(engine) as session, session.begin(), pytest.raises(LookupError):
        if operation == "checkout":
            payments.read_checkout(session, data.recipient, view.public_token, setup.files)
        elif operation == "receipt":
            submit(engine, setup, data, view, actor=data.recipient)
        elif operation == "late":
            payments.create_late_claim(session, data.recipient, view.public_token, key="other")
        elif operation == "create":
            payments.create_attempt(
                session,
                data.recipient,
                order.id,
                key="other",
                verification=availability(session, order.id),
            )
        else:
            payments.expire_attempt(session, data.recipient, view.public_token, key="other")


def test_admin_bank_mutation_requires_admin_principal(engine, setup, data):  # noqa: F811
    with Session(engine) as session, session.begin(), pytest.raises((TypeError, PermissionDenied)):
        save_bank(session, data.actor, BankInput(key="denied", name="Denied"))


@pytest.mark.parametrize(
    "table,change",
    [
        ("payment_attempts", "expected_amount_rial=expected_amount_rial+10"),
        ("payment_attempts", "deadline=deadline+interval '1 hour'"),
        ("amount_reservations", "status='released',released_at=clock_timestamp()"),
        ("bank_destinations", "kind='account'"),
        ("payment_policy_versions", "step_rial=100"),
    ],
)
def test_database_guards_preserve_context(engine, setup, data, table, change):  # noqa: F811
    with Session(engine) as session, session.begin():
        attempt(session, data)
    with engine.begin() as connection, pytest.raises(DBAPIError):
        connection.execute(text(f"UPDATE {table} SET {change}"))


def test_receipt_and_claim_are_immutable(engine, setup, data, phase2_owner):  # noqa: F811
    _, view = expired(engine, data, phase2_owner)
    with Session(engine) as session, session.begin():
        payments.create_late_claim(session, data.actor, view.public_token, key="claim")
    submit(engine, setup, data, view, kind="late")
    for table in (
        "payment_receipts",
        "late_payment_claims",
        "payment_attempts",
        "amount_reservations",
    ):
        with engine.begin() as connection, pytest.raises(DBAPIError):
            connection.execute(text(f"DELETE FROM {table}"))
    with engine.begin() as connection, pytest.raises(DBAPIError):
        connection.execute(text("UPDATE payment_receipts SET byte_size=byte_size+1"))


def test_failed_allocation_rolls_back_attempt_reservation_and_audit(engine, setup, data):  # noqa: F811
    with Session(engine) as session, session.begin():
        order = make_order(session, data)
        orders.reserve_funding(
            session,
            data.actor,
            order.id,
            key="fund",
            mode="cash",
            verification=availability(session, order.id),
        )

    def fail(connection, cursor, statement, parameters, context, executemany):
        if statement.startswith("INSERT INTO admin_audit_logs"):
            raise RuntimeError("synthetic failure")

    event.listen(engine, "before_cursor_execute", fail)
    try:
        with Session(engine) as session, session.begin(), pytest.raises(RuntimeError):
            payments.create_attempt(
                session,
                data.actor,
                order.id,
                key="failed",
                verification=availability(session, order.id),
            )
    finally:
        event.remove(engine, "before_cursor_execute", fail)
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(PaymentAttempt)) == 0
        assert session.scalar(select(func.count()).select_from(AmountReservation)) == 0
        assert (
            session.scalar(
                select(func.count())
                .select_from(IdempotencyRecord)
                .where(IdempotencyRecord.scope.like("payment.%"))
            )
            == 0
        )


def test_simultaneous_receipt_retries_register_one_evidence(engine, setup, data):
    with Session(engine) as session, session.begin():
        _, view = attempt(session, data)
    barrier = Barrier(2)

    def before(connection, cursor, statement, parameters, context, executemany):
        if statement.startswith("INSERT INTO idempotency_records"):
            barrier.wait(timeout=10)

    event.listen(engine, "before_cursor_execute", before)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            receipts = list(pool.map(lambda _: submit(engine, setup, data, view), range(2)))
    finally:
        event.remove(engine, "before_cursor_execute", before)
    assert receipts[0].id == receipts[1].id
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(PaymentReceipt)) == 1
        assert (
            session.scalar(
                select(func.count())
                .select_from(AdminAuditLog)
                .where(AdminAuditLog.action == AuditAction.RECEIPT_SUBMITTED)
            )
            == 1
        )
        assert session.scalar(select(AmountReservation.status)) == "held"


def test_simultaneous_late_claims_create_one_case(engine, setup, data, phase2_owner):
    _, view = expired(engine, data, phase2_owner)
    barrier = Barrier(2)

    def run(_):
        with Session(engine) as session, session.begin():
            barrier.wait(timeout=10)
            return payments.create_late_claim(
                session, data.actor, view.public_token, key="same-claim"
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        claims = list(pool.map(run, range(2)))
    assert claims[0].id == claims[1].id
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(LatePaymentClaim)) == 1
        assert session.scalar(select(AmountReservation.status)) == "released"


def test_zero_uplift_never_reduces_base(engine, setup, data, phase2_owner):
    configure(engine, phase2_owner, initial_uplift_toman=0, step_toman=1, max_uplift_toman=0)
    with Session(engine) as session, session.begin():
        _, view = attempt(session, data)
        assert view.expected_amount_rial == view.base_remainder_rial == 500001
        assert view.uplift_rial == 0
        with pytest.raises(payments.PaymentUnavailable):
            attempt(session, data)


def test_checkout_example_has_two_exact_clean_units(engine, setup, data, phase2_owner):
    configure(engine, phase2_owner, initial_uplift_toman=15, max_uplift_toman=15)
    with Session(engine) as session, session.begin():
        publish_version(
            session,
            phase2_owner.principal,
            data.product_id,
            VersionInput(
                duration_days=30,
                traffic_bytes=1000,
                selling_price_rials=3000000,
                cost_per_gb_rials=0,
            ),
        )
        _, view = attempt(session, data)
        checkout = payments.read_checkout(session, data.actor, view.public_token, setup.files)
        assert checkout.payable_amount_rial == 3000150
        assert checkout.payable_amount_toman == 300015
        assert checkout.rial_copy_value == "3000150"
        assert checkout.toman_copy_value == "300015"


def test_receipt_registration_rechecks_server_deadline_after_staging(
    engine, setup, data, phase2_owner, monkeypatch, db_clock
):
    configure(engine, phase2_owner, window_seconds=1)
    db_clock.freeze()
    with Session(engine) as session, session.begin():
        _, view = attempt(session, data)
    original = setup.files.store

    def slow_store(*args, **kwargs):
        identity = original(*args, **kwargs)
        db_clock.advance(1.05)
        return identity

    monkeypatch.setattr(setup.files, "store", slow_store)
    with pytest.raises(payments.NormalWindowExpired):
        submit(engine, setup, data, view)
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(PaymentReceipt)) == 0
        assert session.scalar(select(PaymentAttempt.status)) == "awaiting_evidence"
        assert session.scalar(select(AmountReservation.status)) == "held"


def test_database_requires_reservation_at_commit(engine, setup, data):
    with Session(engine) as session, session.begin():
        _, view = attempt(session, data)
        row = session.scalar(
            select(PaymentAttempt).where(PaymentAttempt.public_token == view.public_token)
        )
        values = {c.name: getattr(row, c.name) for c in PaymentAttempt.__table__.columns}
        order = make_order(session, data)
        orders.reserve_funding(
            session,
            data.actor,
            order.id,
            key="other-fund",
            mode="cash",
            verification=availability(session, order.id),
        )
        values.update(
            id=uuid4(), order_id=order.id, public_token=payments.secrets.token_urlsafe(32)
        )
    with pytest.raises(DBAPIError), engine.begin() as connection:
        connection.execute(PaymentAttempt.__table__.insert().values(**values))
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(PaymentAttempt)) == 1
        assert session.scalar(select(func.count()).select_from(AmountReservation)) == 1


def test_timely_receipt_stays_in_review_after_deadline(engine, setup, data, phase2_owner, db_clock):  # noqa: F811
    """A receipt sent inside the window is never shown as "expired, pay again" or late."""
    configure(engine, phase2_owner, window_seconds=1)
    db_clock.freeze()
    with Session(engine) as session, session.begin():
        _, view = attempt(session, data)
    submit(engine, setup, data, view)
    db_clock.advance(1.05)
    with Session(engine) as session:
        checkout = payments.read_checkout(session, data.actor, view.public_token, setup.files)
        assert checkout.status == "evidence_submitted"
        assert not checkout.normal_receipt_allowed and not checkout.late_payment_applicable
    with Session(engine) as session, session.begin():
        # The customer cannot cut the SMS grace short through the late path.
        with pytest.raises(ValueError, match="under review"):
            payments.create_late_claim(session, data.actor, view.public_token, key="late")
        assert session.scalar(select(PaymentAttempt.status)) == "evidence_submitted"
