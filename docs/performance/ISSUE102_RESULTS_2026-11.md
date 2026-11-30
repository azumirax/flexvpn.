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

Baseline and final images on the same host in the same session, single process (`single`), so
the comparison isolates C1–C4 from the worker change.

Open loop (Poisson arrivals, one run per rate):

| Rate | Baseline p95 | Final p95 | Baseline p99 | Final p99 | Bot CPU / reply (baseline → final) |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 20/s | 232 ms | 200 ms | 409 ms | 265 ms | 35.0 → 34.7 ms |
| 30/s | 667 ms | 434 ms | 913 ms | 597 ms | 32.3 → 31.4 ms |
| 40/s | 13.0 s | 6.2 s | 15.6 s | 7.4 s | 27.4 → 27.6 ms |

At 40/s both sides are past single-process saturation (bot container at 105–106% of a core);
the final image falls behind more slowly, it does not stop falling behind (that needs workers, §3).

Closed loop, mean of 3 repetitions:

| Customers | Baseline p95 | Final p95 | Baseline p99 | Final p99 | Stack CPU / reply | Bot CPU / reply |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 10 | 74 ms | 75 ms | 93 ms | 191 ms | 65.9 → 67.6 ms | 37.1 → 36.7 ms |
| 50 | 326 ms | 268 ms | 479 ms | 377 ms | 55.0 → 51.3 ms | 37.1 → 34.4 ms |

- At 10 customers the two are equal within noise (one slow repetition moves the final p99).
  The gain shows when the bot is busy: −18% p95 and −7% CPU per reply at 50 customers.
- The first baseline closed pass overlapped local test runs on the same host and is excluded;
  only that pass was repeated (after the soak, about two hours after the final pass). Its raw
  files are kept with the others.
- A py-spy check at 20/s (open loop, same session) agreed: bot CPU per reply 34.3 ms
  (baseline) versus 32.7 ms (final), p95 191 versus 177 ms.
- A same-day single-process figure below the earlier record
  ([LOAD_AND_STABILITY_2026-11.md](LOAD_AND_STABILITY_2026-11.md)) is host drift: the baseline
  image measured the same way on the same day moved by the same amount.

## 3. Worker processes (final image, same session)

`auto` on this 3-core stack chooses 2 workers. Means of 3 repetitions (closed) or one run
(open); bot CPU is the bot container (receiver/supervisor plus workers).

Closed loop (customers), mean of 3 repetitions:

| Mode | Customers | Replies/s | p50 | p95 | p99 | Queue wait p95 | Stack CPU / reply | Bot CPU / reply | Bot RAM |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| single | 10 | 5.0 | 39 ms | 65 ms | 89 ms | 0 ms | 62.2 ms | 34.4 ms | 269 MiB |
| 1 worker | 10 | 4.9 | 65 ms | 99 ms | 119 ms | 49 ms | 69.0 ms | 40.6 ms | 669 MiB |
| 2 workers | 10 | 4.9 | 63 ms | 93 ms | 104 ms | 50 ms | 69.5 ms | 40.5 ms | 933 MiB |
| 3 workers | 10 | 4.9 | 61 ms | 90 ms | 100 ms | 50 ms | 68.0 ms | 39.8 ms | 1,194 MiB |
| single | 50 | 23.7 | 74 ms | 228 ms | 357 ms | 0 ms | 48.3 ms | 32.4 ms | 271 MiB |
| 1 worker | 50 | 23.5 | 100 ms | 232 ms | 343 ms | 54 ms | 49.6 ms | 34.1 ms | 672 MiB |
| 2 workers | 50 | 23.8 | 79 ms | 134 ms | 195 ms | 53 ms | 47.8 ms | 32.7 ms | 936 MiB |
| 3 workers | 50 | 23.8 | 79 ms | 132 ms | 199 ms | 54 ms | 50.8 ms | 34.2 ms | 1,199 MiB |

Open loop (arrivals per second over 500 customers), one run each:

| Mode | Rate | Replies/s | p50 | p95 | p99 | Skipped arrivals | Bot CPU (% of one core) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| single | 20/s | 19.4 | 72 ms | 183 ms | 259 ms | 0 | 65% |
| single | 40/s | 38.3 | 2.6 s | 5.7 s | 6.5 s | 0 | 106% (saturated) |
| single | 60/s | 40.6 | 12.2 s | 23.5 s | 24.4 s | 968 | 106% |
| 1 worker | 20/s | 19.1 | 93 ms | 192 ms | 394 ms | 0 | 65% |
| 1 worker | 40/s | 39.3 | 517 ms | 1.5 s | 1.8 s | 0 | 116% |
| 1 worker | 60/s | 45.5 | 12.4 s | 13.7 s | 14.0 s | 709 | 119% |
| 2 workers | 20/s | 19.3 | 79 ms | 123 ms | 144 ms | 0 | 62% |
| 2 workers | 40/s | 39.1 | 104 ms | 222 ms | 375 ms | 0 | 112% |
| 2 workers | 60/s | 57.5 | 220 ms | 706 ms | 1.0 s | 0 | 144% |
| 3 workers | 20/s | 19.4 | 81 ms | 132 ms | 342 ms | 0 | 68% |
| 3 workers | 40/s | 39.5 | 102 ms | 207 ms | 352 ms | 0 | 115% |
| 3 workers | 60/s | 58.8 | 215 ms | 696 ms | 957 ms | 0 | 145% |

No failed request and no late or duplicate reply in any run. Worker status after the 2-worker
pass (`flexvpn:bot:<id>:status`): 2 live workers, 0 queued, 0 pending, 0 dead letters.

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
  budgets 300 MiB per worker within the cgroup limit, else the host's available memory at
  start minus a quarter of its total (measured runs used a quarter of the host's RAM).
- **PostgreSQL connections.** The budget is the project's, not per worker: exactly what
  `max_connections` leaves after the other services' fixed pools, divided among the workers
  (at least 3 each). The measured runs used the earlier floor of 24 (2 workers: 10 connections
  each); with PostgreSQL's default 100 the budget is now 20 (2 workers: 8 each), so the pools
  together never exceed `max_connections`. Not re-measured (owner: no benchmark repeat).

## 4. Customers: 1,000 versus 10,000

Same image, the synthetic seed scaled to 10,000 customers and 10,000 services
(`scale_seed.py`), closed loop, mean of 2 repetitions:

| Mode | Customers active | Replies/s | p95 (1k seed) | p95 (10k seed) | Stack CPU / reply (10k) |
| --- | ---: | ---: | ---: | ---: | ---: |
| single | 10 | 4.9 | 65–75 ms | 76 ms | 66.3 ms |
| single | 50 | 23.6 | 228–268 ms | 265 ms | 52.1 ms |
| 2 workers | 10 | 4.9 | 93 ms | 98 ms | 71.6 ms |
| 2 workers | 50 | 23.8 | 134 ms | 144 ms | 49.3 ms |

Ten times the registered customers changes neither latency nor CPU per reply: the hot queries
are indexed per customer. 100,000 customers were not tested (owner decision: at most 10k).

## 5. Bounded provider history

Worst case seeded directly: two days of a provider poll every 3 minutes for each of 1,000
services (960 observations and 960 usage snapshots per service), then
`python -m flexvpn.data_retention` rounds as the 10-minute task runs them.

| | Rows before | Rows after | Table + index size before | after |
| --- | ---: | ---: | ---: | ---: |
| `provider_observations` | 961,920 | 1,002 | 216 MB | 100 MB |
| `usage_snapshots` | 962,922 | 1,002 | 397 MB | 268 MB |

- Each service keeps exactly its latest row (largest per service: 1); the extra two rows
  are the retained never-used baseline observations.
- 200 services per round (`data_retention.SERVICES_PER_ROUND`, at most 2,000 rows per service and table, 50 ms pause between services), about 165 s per round of 192,000 rows per
  table, each service in its own short transaction under the provider-operation lock; 6
  rounds cleared the backlog and the 7th found nothing.
- The files do not shrink: PostgreSQL reuses the freed space for new rows (autovacuum scale
  factor 0.02 on both tables). Nothing runs `VACUUM FULL`; an operator may run
  `pg_repack`/`VACUUM FULL` in a maintenance window if the space is needed elsewhere.
- Steady state: with polls every 3–30 minutes a service holds its newest row plus at most
  one hour of polls (the deletable age), plus its evidence rows; growth is bounded by the
  number of services, not by time.
- In production the first backlog cleanup waits until a succeeded backup exists after the
  upgrade; that backup is held from automatic deletion until 30 days after the backlog is
  cleared. In this run the gate was set as already satisfied.
- Tested deletions against the real triggers: `tests/test_data_retention.py` (CI, PostgreSQL).

## 6. Failures and recovery (2 workers)

10 customers throughout, one fault every 120 s, final image with 2 workers. Kills are SIGKILL
of the container's main process; the restart policy brings it back.

| Fault | Back (running / healthy) | Failed replies | First normal reply after | Failures after +60 s | Celery queue max |
| --- | --- | ---: | --- | ---: | ---: |
| kill bot (supervisor and workers) | 1.1 s | 2 | 28.7 s | 0 | 0 |
| kill api | 11.1 s | 1 | 0.2 s | 0 | 0 |
| kill worker (Celery) | 5.9 s | 0 | 0.4 s | 0 | 4 |
| kill ops | 5.8 s | 0 | 0.5 s | 0 | 0 |
| kill payment app | 5.9 s | 1 | 0.1 s | 0 | 0 |
| kill Redis | 3.7 s | 0 | 2.1 s | 0 | 0 |
| kill PostgreSQL | 3.8 s | 5 | 0.2 s | 0 | 0 |
| PostgreSQL frozen 120 s | 3.2 s after thaw | 33 | 1.2 s | 0 | 8 |
| Telegram Bot API down (502) 60 s | – | 10 | 1.5 s | 0 | 0 |
| Telegram 429 (`retry_after` 5) for 60 s | – | 20 | 3.5 s | 0 | 0 |

- After the run every service was running and healthy; the bot status showed 2 live
  workers, 0 queued, 0 pending, 0 dead letters. The load was browsing only (no payment), so
  no ledger row changed; financial idempotency under redelivery is covered by the tests in §8.
- **Bot kill: 28.7 s to the first normal reply** (single process: 7.8 s). The updates are
  kept, but a new worker takes a shard only after the dead worker's lease expires
  (`bot_queue.LEASE_MS` = 30 s). This is the guarantee that an old and a new handler never
  run the same chat at once; a shorter lease would shorten the gap and weaken that
  guarantee. A worker crash inside a running container is detected sooner (the supervisor
  restarts it; earlier chaos pass: 0 failed replies).
- Redis kill: queued updates survived (AOF), the receiver re-confirmed and nothing was lost.
- 429: during a continuous 60 s flood every reply fails; the single retry is spent after
  5 s and the 429 repeats, as expected. After the flood the first reply came 3.5 s later.

## 7. Soak (60 minutes, `auto` = 2 workers)

Profile: 10 → 50 → 100 → 250 → 50 → 10 customers (10, 10, 10, 5, 15 and 10 minutes, closed
loop), then 10 minutes idle; 90,350 replies in all (bot replies plus payment-page requests). One sample per 30 s of every
container, PostgreSQL and Redis.

| Stage | Minutes | Replies | Failed | Replies/s | p50 (median minute) | p95 (minute range) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 10 | 9 | 2,624 | 0 | 4.9 | 66 ms | 93–104 ms |
| 50 | 10 | 13,167 | 0 | 21.9 | 85 ms | 98–159 ms |
| 100 | 10 | 26,043 | 0 | 43.4 | 153 ms | 146–477 ms |
| 250 | 5 | 19,618 | 2 | 65.4 | 1.43 s | 0.45–2.75 s |
| 50 | 15 | 24,517 | 0 | 27.2 | 87 ms | 139 ms–2.10 s |
| 10 | 10 | 4,070 | 0 | 6.8 | 66 ms | 92–151 ms |

- 250 customers is beyond what 2 workers on 3 cores serve (about 65 replies/s): latency
  grows to 2–3 s but nothing is lost. The two failures were payment-page requests answered
  with a non-200 status during that overload (status code not recorded by the harness).
- Back at 50 customers the backlog drained within two minutes (first minute p95 2.10 s,
  second 0.97 s, then 139–199 ms for the remaining 13 minutes, the same as the first 50 stage).
- Average CPU over the whole run: bot 70% of a core, PostgreSQL 26%, API 5%, Redis 3%,
  Celery worker 2%, payment 2%.

Drift from the first sample to the last (after 10 minutes idle):

| Measure | Start | End | Note |
| --- | ---: | ---: | --- |
| Bot container memory | 895 MiB | 955 MiB | flat after the 250 stage (951 → 955 MiB over the last 37 min) |
| Celery worker memory | 214 MiB | 288 MiB | flat from minute 13 |
| API memory | 236 MiB | 259 MiB | +3 MiB over the last 30 minutes |
| Bot open files | 56 | 139 | follows connected customers; 168 at peak, falls when idle |
| PostgreSQL connections | 12 | 27 | 36 at 250 customers; returns to 26–27 |
| Idle in transaction / oldest transaction | 0 / 0.02 s | 0 / 0 s | at most 12 / 0.08 s at 250 |
| Database size | 22 MiB | 37 MiB | flat during idle (37 MiB from minute 52) |
| Redis memory / keys | 2.0 MiB / 16 | 2.2 MiB / 260 | keys are per-chat `last` markers (250) plus leases/streams; no growth during idle |
| Celery queue | 0 | 0 | |
| Restarts, error log lines, zombies | 0 | 0 | the 2 restart counts are the chaos test's DB and Redis kills, unchanged during the soak |

Final status: 2 live workers, 0 restarts, 0 queued, 0 pending, 0 dead letters. Database
growth is the soak's own data (38,808 retained bot-message rows, 2,757 payment-page sessions,
1,002 evaluations), not leaks.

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
| Retention | `tests/test_data_retention.py` (without the flag nothing can be deleted; old polls go while the latest state, the never-used baseline and every referenced row stay; the trigger refuses evidence even with the flag; the backlog waits for a verified backup, which is then held; a service in a provider operation is skipped; a removed service keeps only its evidence; expired payment sessions go but each attempt keeps its first; dry run), `test_phase5b3_backups.py` (held backup) |
| Ended services | `tests/test_service_end.py` (settings order and timing; traffic and expiry of one cycle send one first message; reminders once, latest due only, never stale; backlog ends get no old notice and a fresh grace; a cancelled cycle drops its queued message; removal waits for a fresh provider read and uses the existing deletion path; renewal or new traffic cancels; an admin disable, a refund, an uncertain provider operation or a provider still reporting valid rights never remove; an unresolved sync problem holds; the buy button after removal; settings API RBAC, validation and audit) |
| `flexvpn watch` | `scripts/installer/tests/test_watch.py` |
| Backup and image cleanup | `scripts/installer/tests/test_cleanup.py`, `test_ops_service.py` |
