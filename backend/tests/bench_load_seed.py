"""Opt-in seed for the container load benchmark in `scripts/loadtest/` (synthetic data only).

Run against a disposable `_test` database of the benchmark stack (never a real instance):

    FLEXVPN_BENCH=1 TEST_DATABASE_URL=postgresql+psycopg://...:55432/flexvpn_test \
    BENCH_LOAD_USERS=1000 BENCH_PAYMENT_USERS=300 BENCH_OUT=/path/to/out \
    uv run pytest -q -s tests/bench_load_seed.py

It reuses the repository's own fixtures (installation, catalog, provider mapping, wallets,
orders and payment attempts through the domain functions), then adds BENCH_LOAD_USERS
customers with Telegram identities: the first BENCH_PAYMENT_USERS get one open card payment
attempt, the others a funded wallet and an unpaid order; everyone has one active service.
BENCH_OUT receives `bootstrap.json` (synthetic token), `users.json` (Telegram id -> checkout
token), `ids.json` (fixture ids) and `private/` (the encrypted transfer details the API reads).
The database keeps the data after the test (fixtures truncate on setup only).
"""

import json
import os
import shutil
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy.orm import Session
from test_orders_wallet import Data, credit, data, make_order  # noqa: F401
from test_payments import attempt
from test_phase4a_bot import phase_data  # noqa: F401
from test_subscriptions import activate, observe

from flexvpn.bootstrap import save_config
from flexvpn.identity import VerifiedCustomerPrincipal, link_telegram_identity
from flexvpn.payment_config import (
    BankInput,
    PaymentPolicyInput,
    TransferDetails,
    create_destination,
    publish_policy,
    save_bank,
    store_transfer_details,
)
from flexvpn.storage import FileService, LocalPrivateStorage
from flexvpn.wallet import ensure_wallets

pytestmark = pytest.mark.skipif(
    os.environ.get("FLEXVPN_BENCH") != "1", reason="Set FLEXVPN_BENCH=1 to seed the benchmark"
)
LOAD_USERS = int(os.environ.get("BENCH_LOAD_USERS", "1000"))
PAYMENT_USERS = int(os.environ.get("BENCH_PAYMENT_USERS", "300"))
FIRST_ID = 800_000_000


def test_seed_load_benchmark(engine, phase2_owner, phase_data, data, bootstrap_config):  # noqa: F811
    out = Path(os.environ["BENCH_OUT"])
    root = out / "private"
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True, mode=0o700)
    save_config(bootstrap_config, out / "bootstrap.json")
    files = FileService(engine, LocalPrivateStorage(root))
    details = store_transfer_details(
        files,
        TransferDetails(recipient_name="Synthetic Recipient", number=SecretStr("0000000000000018")),
    )
    with Session(engine) as session, session.begin():
        bank = save_bank(
            session, phase2_owner.principal, BankInput(key="synthetic", name="Test Bank")
        )
        # A long window keeps the seeded attempts open for the whole benchmark.
        publish_policy(
            session, phase2_owner.principal, PaymentPolicyInput(window_seconds=7 * 86400)
        )
        create_destination(
            session,
            phase2_owner.principal,
            bank_id=bank,
            kind="card",
            details_file_id=details,
            files=files,
        )
    users: dict[int, str | None] = {}
    for start in range(0, LOAD_USERS, 100):
        with Session(engine) as session, session.begin():
            for index in range(start, min(start + 100, LOAD_USERS)):
                telegram_id = FIRST_ID + index
                identity = link_telegram_identity(session, telegram_id=telegram_id)
                actor = VerifiedCustomerPrincipal(identity.user_id)
                wallets = {w.source: w.account_id for w in ensure_wallets(session, actor.user_id)}
                mine = Data(
                    actor,
                    data.recipient,
                    data.product_id,
                    data.version_id,
                    wallets["cash"],
                    wallets["promotional"],
                    data.asset,
                )
                token = None
                if index < PAYMENT_USERS:  # empty wallet: the order is paid by card
                    _, view = attempt(session, mine, key=str(uuid4()))
                    token = view.public_token
                else:
                    credit(session, mine, cash=2_000_000)
                    make_order(session, mine)  # order history without a payment attempt
                # One active service each (synthetic provider account and usage snapshot).
                service = replace(phase_data.seed, user=actor.user_id)
                observe(session, service, activate(session, service), ref=f"bench:{index}")
                users[telegram_id] = token
    (out / "users.json").write_text(json.dumps({str(k): v for k, v in users.items()}))
    # Ids for `scripts/loadtest/scale_seed.py`, which adds customers the same way.
    ids = {"seed": vars(phase_data.seed), "data": {**vars(data), "actor": None, "recipient": None}}
    ids["data"]["recipient_user"] = data.recipient.user_id
    (out / "ids.json").write_text(json.dumps(ids, default=str))
    assert len(users) == LOAD_USERS
