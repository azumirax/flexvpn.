# Container load, soak and resource benchmark

A benchmark harness for a disposable copy of the full stack: PostgreSQL, Redis, API, worker,
ops, bot, Admin and payment Mini App, with synthetic data and a mock Telegram Bot API. It never
contacts Telegram, a PasarGuard panel or a bank. Results of the November 2026 run:
[`docs/performance/LOAD_AND_STABILITY_2026-11.md`](../../docs/performance/LOAD_AND_STABILITY_2026-11.md).

| File | Purpose |
| --- | --- |
| `compose.bench.yaml` | Override for `compose.yaml`: project `fvbench`, loopback ports, `flexvpn_test` database, stack pinned to `BENCH_STACK_CPUS`, bot pointed at the mock Bot API. |
| `sitecustomize.py` | Loaded by every backend process of the bench stack. It points aiogram at the mock server. With `BENCH_COUNT=1` it also counts brand_guard calls, regex searches and SQL statements. |
| `loadgen.py` | Runs the mock Bot API and closed-loop (or, with `--rates`, open-loop) simulated customers. Also samples per-container CPU and memory from cgroup v1. |
| `soak.py` | Long varying-load run with periodic resource, connection, Redis, disk, restart and log-error samples. |
| `run.sh` | Restores the seeded database and an empty Redis, recreates the stack and runs `loadgen.py`. |
| `scale_seed.py` | Grows the seeded database to more registered customers (for database-size tests). |
| `chaos.py` | Failure and recovery run: kills each service's main process, freezes a container, makes the mock Bot API fail (502) or rate-limit (429), and records recovery from a per-second timeline. |
| `../../backend/tests/bench_load_seed.py` | Opt-in seed (`FLEXVPN_BENCH=1`) built from the repository's own fixtures. |

Each simulated customer is a closed loop. It sends `/start`, then repeats this cycle:

1. Thinks for 1–3 s.
2. Picks a Home action: catalog, services, wallet, orders, more/account, the payment Mini App
   or `/start`.
3. Waits for the bot's first visible reply.
4. With a 60% chance, opens one item on that screen: a category, a plan, a service, an order
   page, wallet history or the account screen.
5. Returns Home.

A Mini App visit is three requests to the payment app: the page, `POST /api/session` with
signed `initData`, and `GET /api/checkout`. The app relays them to the API.

Latency is measured from the moment an update is queued for `getUpdates` until the bot's
first visible send/edit for that chat; the time it waited before the bot fetched it is also
reported as `queue_wait_ms`. A reply that arrives for an update that already timed out, or
before the bot fetched the current update, is counted in `late_replies` and never completes a
later request; further messages for an update whose first reply already counted (e.g. the
second message of `/start`) are reported as `extra_messages`. A request belongs to the window
it started in: requests begun during the measurement are waited for after it ends, and warm-up
requests are not counted. Customers only navigate; they never confirm purchases, payments or
other changes.

`--rates 5,10,20` replaces the closed loop with an open-loop arrival process: Poisson arrivals at
each rate (requests per second) over a pool of `--pool` customers, each request given to an idle
customer; every customer of the pool sends its first `/start` before the warm-up, never as a
measured arrival. Arrivals do not wait for the bot, so a slow bot shows up as latency and as
`open_loop_skipped` (arrivals that found every customer of the pool still waiting).

## Run

```sh
# images built from the commit under test (the session proxy may need a CA-aware build)
docker build -t fvbench-backend:before -f backend/Dockerfile .
docker build -t fvbench-web:before -f apps/Dockerfile .
export BENCH_DATA=/path/data BENCH_RESULTS=/path/results BENCH_HARNESS=$PWD/scripts/loadtest
export BENCH_TAG=before
docker compose -p fvbench -f compose.yaml -f scripts/loadtest/compose.bench.yaml up -d --wait db redis
docker compose -p fvbench -f compose.yaml -f scripts/loadtest/compose.bench.yaml exec -T db createdb -U flexvpn flexvpn_test
(cd backend && FLEXVPN_BENCH=1 BENCH_OUT=$BENCH_DATA \
  TEST_DATABASE_URL=postgresql+psycopg://flexvpn:flexvpn_local_only@127.0.0.1:55432/flexvpn_test \
  uv run pytest -q -s tests/bench_load_seed.py)
docker compose -p fvbench ... exec -T db pg_dump -U flexvpn -Fc flexvpn_test > $BENCH_DATA/seed-1000.dump
# bootstrap.json must be private to the container user (uid 10001); copy private/ into the
# fvbench_private-files volume owned by 10001
BENCH_PYTHON=backend/.venv/bin/python scripts/loadtest/run.sh cpu-before \
  --users 0,1,10,50,100,250,500,1000 --warmup 20 --measure 60 --repeat 3
```

Run the CPU passes with `BENCH_COUNT=0`. The counting wrappers add work to every call. Use a
separate pass with `BENCH_COUNT=1` for call counts.
