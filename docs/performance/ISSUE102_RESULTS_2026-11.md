# Issue #102 results (November 2026)

A measured record, not a deployment report. Every number comes from the disposable benchmark
stack in [`scripts/loadtest/`](../../scripts/loadtest/README.md) on synthetic data with a mock
Telegram Bot API, on the same host and procedure as
[LOAD_AND_STABILITY_2026-11.md](LOAD_AND_STABILITY_2026-11.md) (4 vCPU Xeon @ 2.10 GHz, stack
pinned to **3 cores**, load generator alone on the fourth). No real server, Telegram bot,
PasarGuard panel, bank, SMS device or customer data was used. Hardware other than this host
(2, 4, 6 or more cores; other disks) was **not** tested; the worker counts below are what
`auto` would choose there, not measured results.

- **Baseline** (`after2`): `main` at the merge of PR #103 (`60320f0`), single-process bot.
- **Final**: the Issue #102 branch (this PR), with `FLEXVPN_BOT_WORKERS` set to `single`,
  `1`, `2` or `3`.
- Load: closed loop (10 or 50 customers, 1–3 s think time, 20 s warm-up, 60 s measured,
  3 repetitions) and open loop (Poisson arrivals at a fixed rate over a pool of 500 customers,
  one repetition). Latency counts from the moment the mock Bot API queued the update.
- The harness fixes of this PR (C2) apply to both sides; earlier records are not comparable
  number for number.

## 1. SQL and connection checkouts per reply (10 customers, single process)

| | Baseline | Final | Change |
| --- | ---: | ---: | ---: |
| SQL statements per reply | 29.5 | 24.6 | −17% |
| Pool checkouts per reply | 5.38 | 4.79 | −11% |

What changed (C3): Home's customer check, configuration and wallet reads happen once per
screen transaction (`transaction_memo.py`; the memo is dropped on any flush, savepoint
rollback, commit or rollback, so a changed setting, block or permission is seen by the next
statement); chat-retention times come from the statement that already runs instead of a
separate `SELECT clock_timestamp()`. Financial, expiry and order paths keep their own clock
reads.

## 2. Same-session A/B, single process

AB_TABLE

## 3. Worker processes (final image, same session)

`auto` on this 3-core stack chooses 2 workers. Means of 3 repetitions (closed) or one run
(open); bot CPU is the bot container (receiver/supervisor plus workers).

WORKER_TABLE

Reading the table:

- **Throughput.** One process saturates at about one core: about 40 replies/s here, after
  which open-loop latency grows without bound (60/s: 968 arrivals skipped). Two workers
  sustained 57.5/s with p95 706 ms and no skipped arrivals: **+42% throughput**. A third
  worker adds nothing on 3 stack cores, because PostgreSQL, the API and the worker share the
  same cores (stack CPU 2.4 of 3 cores at 60/s). This matches `auto` = CPUs − 1.
- **Latency at light load.** The durable queue costs about 25 ms median and 50 ms p95 of
  queue wait. An update is confirmed to Telegram only after Redis wrote it to its
  append-only file (`WAITAOF`, `appendfsync everysec`), so while a confirmation is
  outstanding the receiver polls every 50 ms (`bot_cluster.CONFIRM_POLL`) instead of
  long-polling. At 50 customers two workers already have a lower p95 than one process
  (134 vs 228 ms).
- **One worker** (what `auto` picks on a 2-core host) costs about 6 ms more CPU per reply
  than `single`, but moves Telegram polling out of the handling process: 45.5/s before
  saturation instead of 40.6/s.
- **Memory.** Each worker is about 300 MiB RSS and the supervisor about 280 MiB; `auto`
  budgets 300 MiB per worker within the cgroup limit, or a quarter of the host's RAM.
- **PostgreSQL connections.** The budget is the project's, not per worker: what
  `max_connections` leaves after the other services' fixed pools, never less than the
  single-process bot's 24, divided among the workers (at least 3 each).

## 4. Customers: 1,000 versus 10,000

SCALE_TABLE

## 5. Bounded provider history

GROWTH_SECTION

## 6. Failures and recovery (2 workers)

CHAOS_SECTION

## 7. Soak (60 minutes, `auto` = 2 workers)

SOAK_SECTION

## 8. Tests for the new behaviour

All new behaviour has tests in the repository; the full backend suite, the installer suite and
the web checks run in CI on this PR.

| Area | Tests |
| --- | --- |
| brand_guard `_blocks` linear | `tests/test_brand_guard_performance.py::test_block_openers_before_one_bracket_are_linear` |
| Per-transaction memo | `tests/test_transaction_memo.py` (flush, savepoint rollback, commit, rollback, scope) |
| Shared Telegram limits, 429 | `tests/test_telegram_rate_limits.py` (per-chat and group buckets, shared flood wait, one retry only within 5 s with the same screen and no newer update, Redis down) |
| Worker plan and queue | `tests/test_bot_workers.py` (auto plan by CPU, memory and connection budget; dedupe; ack after handling; redelivery after a crash; bounded dead letters; worker-count change keeps order; leases; adoption) |
| Purchase in multi-process | `tests/test_bot_workers_checkout.py` (wallet payment redelivered after a crash debits once; card purchase handled twice and by two workers at once makes one attempt) |
| Retention | `tests/test_data_retention.py` (latest row and every referenced row kept; trigger refuses evidence even with the flag; never_used oldest kept; backlog waits for a backup; held backup; payment sessions after the initData age; dry run), `test_phase5b3_backups.py` |
| Ended services | `tests/test_service_end.py` (reminder timing and once per cycle, merged end notice, renewal cancels, removal after the grace only through the provider, provider failure and unknown state stop, admin disable / block never remove, financial evidence kept, backlog spread, button after removal) |
| `flexvpn watch` | `scripts/installer/tests/test_watch.py` |
| Backup and image cleanup | `scripts/installer/tests/test_cleanup.py`, `test_ops_service.py` |
