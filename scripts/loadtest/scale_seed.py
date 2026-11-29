"""Grow a seeded benchmark database to more registered customers (synthetic data only).

Adds customers [--first, --last) exactly as `backend/tests/bench_load_seed.py` adds the
wallet-funded ones (Telegram identity, wallets, a balanced ledger credit, one unpaid order, one
active service with a usage snapshot) through the same domain functions, in --processes
parallel workers. Run from backend/ with the tests on the path, against a `_test` database:

    PYTHONPATH=tests uv run python ../scripts/loadtest/scale_seed.py \
        --url postgresql+psycopg://...:55432/flexvpn_test --ids $BENCH_DATA/ids.json \
        --first 1000 --last 10000 --processes 3
"""

import argparse
import json
import time
from concurrent.futures import ProcessPoolExecutor
from uuid import UUID

FIRST_ID = 800_000_000


def _work(url: str, ids_path: str, first: int, last: int) -> int:
    from dataclasses import replace

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from test_orders_wallet import Data, credit, make_order
    from test_subscriptions import Seed, activate, observe

    from flexvpn.identity import VerifiedCustomerPrincipal, link_telegram_identity
    from flexvpn.wallet import ensure_wallets

    ids = json.loads(open(ids_path).read())
    seed = Seed(**{k: UUID(v) for k, v in ids["seed"].items()})
    base = ids["data"]
    recipient = VerifiedCustomerPrincipal(UUID(base["recipient_user"]))
    engine = create_engine(url, pool_size=1)
    for start in range(first, last, 100):
        with Session(engine) as session, session.begin():
            for index in range(start, min(start + 100, last)):
                identity = link_telegram_identity(session, telegram_id=FIRST_ID + index)
                actor = VerifiedCustomerPrincipal(identity.user_id)
                wallets = {w.source: w.account_id for w in ensure_wallets(session, actor.user_id)}
                mine = Data(
                    actor,
                    recipient,
                    UUID(base["product_id"]),
                    UUID(base["version_id"]),
                    wallets["cash"],
                    wallets["promotional"],
                    UUID(base["asset"]),
                )
                credit(session, mine, cash=2_000_000)
                make_order(session, mine)
                service = replace(seed, user=actor.user_id)
                observe(session, service, activate(session, service), ref=f"bench:{index}")
    engine.dispose()
    return last - first


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--ids", required=True)
    parser.add_argument("--first", type=int, required=True)
    parser.add_argument("--last", type=int, required=True)
    parser.add_argument("--processes", type=int, default=3)
    args = parser.parse_args()
    if not args.url.rsplit("/", 1)[-1].endswith("_test"):
        raise SystemExit("Refusing: the database name must end in _test")
    step = -(-(args.last - args.first) // args.processes)
    ranges = [(a, min(a + step, args.last)) for a in range(args.first, args.last, step)]
    started = time.perf_counter()
    with ProcessPoolExecutor(args.processes) as pool:
        done = sum(
            pool.map(_work, *zip(*[(args.url, args.ids, a, b) for a, b in ranges], strict=True))
        )
    print(f"added {done} customers in {time.perf_counter() - started:.0f}s")


if __name__ == "__main__":
    main()
