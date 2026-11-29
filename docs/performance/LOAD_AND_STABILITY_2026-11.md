# Load, resource and long-term stability review (November 2026)

A measured record, not a deployment report: every number below comes from the disposable
benchmark stack in [`scripts/loadtest/`](../../scripts/loadtest/README.md) on synthetic data,
with a mock Telegram Bot API. No real server, Telegram bot, PasarGuard panel, bank, SMS device,
payment or customer data was used. Merged is not deployed; nothing here is live verification.

## 1. Setup

| Item | Value |
| --- | --- |
| Host | 4 vCPU Intel Xeon @ 2.10 GHz (1 thread per core), 15 GiB RAM, Docker 29.9.3, cgroup v1 |
| Stack | the full `compose.yaml`: PostgreSQL 17, Redis 8, API, worker (with beat), ops, bot, Admin, payment Mini App |
| CPU pinning | stack on CPUs 0–2 (**3 cores**; 300% = all of them); load generator alone on CPU 3 |
| Data | 1,000 synthetic customers (`backend/tests/bench_load_seed.py`): wallets, ledger credits, orders, 300 open payment attempts, 1,000 active services; restored from the same dump before every pass, Redis flushed |
| Customers | closed loop, 1–3 s think time, Home actions (catalog, services, wallet, orders, account, Mini App, `/start`) and one level deeper; no purchase or payment is confirmed |
| Procedure | 20 s warm-up, 60 s measurement, 3 repetitions per level (means reported) |
| Before | `main` `eba5375` |
| After | `324140a` (brand_guard pre-check and linear scan, plus pinned aiogram response models) |

CPU is cgroup `cpuacct.usage` per container, shown as a percentage of **one** core.
"CPU / request" is the stack's CPU time divided by the replies received.
CPU reduction = (Before − After) / Before × 100.

## 2. Before and after

| Users | Stack CPU % (B → A) | Peak CPU % (B → A) | CPU-s per 60 s | CPU ms / request | RAM MiB | rps | mean ms | p50 ms | p95 ms | p99 ms | failed |
| ---: | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 0 (idle) | 7.6 → 7.6 (0%) | 101 → 115 | 4.6 → 4.6 | – | 1086 → 1067 | – | – | – | – | – | – |
| 1 | 10.2 → 10.1 (−1%) | 100 → 96 | 6.1 → 6.1 | 227 → 226 | 1142 → 1123 | 0.45 → 0.45 | 45 → 42 | 38 → 34 | 69 → 70 | 171 → 152 | 0 → 0 |
| 10 | 32.4 → 26.0 (**−19.8%**) | 136 → 101 | 19.5 → 15.6 | 67.3 → 53.4 | 1158 → 1135 | 4.82 → 4.89 | 44 → 32 | 40 → 30 | 73 → 52 | 102 → 66 | 0 → 0 |
| 50 | 125.7 → 106.2 (**−15.5%**) | 209 → 182 | 75.6 → 63.9 | 54.4 → 45.1 | 1190 → 1172 | 23.2 → 23.6 | 146 → 82 | 109 → 61 | 381 → 209 | 567 → 325 | 0 → 0 |
| 100 | 158.3 → 167.0 (saturated) | 219 → 382 | 95.1 → 100.4 | 53.0 → 46.7 (**−12%**) | 1259 → 1243 | 29.9 → 35.8 (**+20%**) | 1313 → 788 | 884 → 595 | 3132 → 1860 | 3699 → 2316 | 0 → 0 |
| 250 | 152.0 → 158.5 (saturated) | 214 → 250 | 91.3 → 95.2 | 49.8 → 44.5 | 1322 → 1317 | 30.6 → 35.7 | 5675 → 4774 | 2471 → 2036 | 16436 → 13428 | 17899 → 14690 | 0 → 0 |
| 500 | 154.8 → 157.2 (saturated) | 283 → 230 | 93.0 → 94.5 | 50.0 → 54.9 | 1370 → 1375 | 31.0 → 28.7 | 10045 → 8186 | 6738 → 6034 | 24803 → 23810 | 28756 → 28347 | 357 → 268 |
| 1000 | 152.0 → 155.0 (saturated) | 228 → 227 | 91.4 → 93.2 | 58.5 → 46.0 | 1394 → 1370 | 26.0 → 33.7 | 14515 → 11992 | 13803 → 10547 | 28950 → 26898 | 29772 → 28835 | 1804 → 1947 |

Failures are 30 s client timeouts in an overloaded queue, not errors. From 100 users upward the
bot process is saturated (about 107% of one core). Total CPU then stays flat, so a lower CPU
percentage is not the goal there: the gain shows as more replies per second and lower latency.

### Per container (mean % of one core, B → A)

| Users | bot | db | api | payment | worker | redis | admin | ops |
| ---: | --- | --- | --- | --- | --- | --- | --- | --- |
| 0 | 0.4 → 0.4 | 1.5 → 1.5 | 1.2 → 1.2 | 0.4 → 0.5 | 1.8 → 1.8 | 1.4 → 1.4 | 0.5 → 0.4 | 0.4 → 0.4 |
| 10 | 19.1 → 14.5 | 6.7 → 5.7 | 1.7 → 1.6 | 0.8 → 0.7 | 1.6 → 1.3 | 1.5 → 1.4 | 0.5 → 0.4 | 0.4 → 0.3 |
| 50 | 85.8 → 71.4 | 28.4 → 24.3 | 4.7 → 4.3 | 2.7 → 2.5 | 1.6 → 1.3 | 1.8 → 1.7 | 0.5 → 0.4 | 0.3 → 0.3 |
| 100 | 107.1 → 108.0 | 38.0 → 45.4 | 5.9 → 6.2 | 3.0 → 3.2 | 1.6 → 1.5 | 1.9 → 1.9 | 0.4 → 0.5 | 0.3 → 0.3 |

At idle the stack uses 7.6% of one core. The largest idle costs are the worker (beat ticks), the
database, Redis, and the API healthcheck, which starts a Python interpreter every 10 s.

### Where the bot's CPU went (before)

Profile at 50 users (py-spy, `--gil`):

- SQLAlchemy: 33%.
- Pydantic: 17%, most of it in `BaseModel.__class_getitem__` → `create_generic_submodel`.
  aiogram validates every Bot API reply with `Response[T]`, and Pydantic caches parametrized
  generics only weakly, so the model was collected and rebuilt about 14% of the time. Rebuild
  cost was measured at 0.2 ms per call versus 0.001 ms when the model is kept alive.
- psycopg: 13%.
- brand_guard: about 1.5% (measured with the counting pass below).

The fix (`telegram_bot/response_types.py`) builds `Response[T]` once for each of the 41 return
types and keeps it alive for the process. Replies are validated exactly as before.

### brand_guard and database counts (instrumented pass, `BENCH_COUNT=1`)

| Counter | 10 users B → A | 50 users B → A |
| --- | --- | --- |
| Replies | 292 → 294 | 1336 → 1389 |
| brand_guard CPU (bot) | 196.7 → 106.7 ms (1.6% → 0.9% of bot CPU) | 866.9 → 438.4 ms (1.5% → 0.8%) |
| brand_guard checks (scrub + contains_internal) | 5871 → 5892 | 26196 → 27304 |
| Name regex runs (`INTERNAL_NAME` + `INTERNAL_FRAGMENT`) | 6247 → 3203 (21.4 → 10.9 per reply) | 27775 → 14736 (20.8 → 10.6 per reply) |
| Full fold (`fold`) | 4969 → 0 (skeleton only: 1920) | 22113 → 0 (skeleton: 8810) |
| Fold-table misses (`_fold_character`) | – → 2 (the table answers every other character) | – → 0 |
| SQL statements (bot) | 8185 → 8218 (28.0 per reply) | 35258 → 37285 |
| SQL statements (API) | 360 → 360 | 2348 → 2517 |

The checks themselves are unchanged and stay at display time. Rule 21 and the tests for legacy
stored texts and labels require them, and external values (channel titles, usernames) have no
write path to validate. What changed:

- **Pre-check:** a text without any of the 81 characters that can fold to `f`/`ف`
  (`brand_guard.TRIGGERS`, verified over all of Unicode) cannot name the project, so it skips
  the work.
- **Skeleton fold:** texts that do contain such a character are folded with a bounded
  translation table (at most 8192 entries) instead of character by character, and the
  position map is built only when a match is found.
- **Linear scan:** the protected-span regular expression (URL | e-mail | handle | HTML tag |
  code block) is replaced by a linear scanner with the same leftmost-first result. This
  removes the polynomial back-tracking reported for that pattern; a 60,000-character
  pathological input now takes milliseconds instead of seconds.

`backend/tests/test_brand_guard_performance.py` keeps the old regular expression as the oracle
and proves result equality on generated text.

## 3. Database size (1,000 / 5,000 / 10,000 customers)

The same 1,000 active customers were measured with the database grown to 5,000 and 10,000
customers (`scale_seed.py`: identity, wallets, a balanced ledger credit, an order and an active
service each; 73 MB at 10,000). Three repetitions each:

| Customers | 10 users: CPU % / p95 ms | 50 users: CPU % / p95 ms / rps | Failures |
| ---: | --- | --- | --- |
| 1,000 | 29.8 / 64.7 | 111.2 / 212.3 / 23.5 | 0 |
| 5,000 | 28.7 / 60.4 | 104.4 / 160.4 / 23.8 | 0 |
| 10,000 | 28.1 / 60.8 | 115.8 / 224.8 / 23.6 | 0 |

There is no size effect beyond run-to-run spread.

Sequential scans seen in `pg_stat_user_tables` were on small tables, where the planner prefers
them (`bot_messages` at about 3,400 rows, `payment_attempts` at 300). With 1,000,000 synthetic
`bot_messages` rows added in a rolled-back transaction, the three hot chat-cleanup queries use
their indexes:

| Query | Index | Time |
| --- | --- | --- |
| "newer screen?" | `uq_bot_message` | 0.06 ms |
| Retire update | `ix_bot_messages_chat_open` | 0.31 ms |
| Due scan | `ix_bot_messages_due` | 0.04 ms |

`subscriptions` is fully scanned about 33 times per pass (by worker maintenance), 340,000 rows
read at 10,000 customers. That is negligible.

## 4. Growth that is not bounded today

Measured per row, indexes included, with 50,000 synthetic rows in a rolled-back transaction:

| Table | Bytes per row | Written |
| --- | ---: | --- |
| `provider_observations` | 229 | every successful provider poll |
| `usage_snapshots` | 434 | every poll that reports remaining traffic |

The poll cadence is fixed in `provisioning.poll_interval`:

| Service state | Interval |
| --- | --- |
| Active | 150–210 s (about 480 polls per day) |
| On Hold | 60 s for the first 3 days, then 120 s |
| Expired or disabled | 30 min |

At about 480 polls a day and 663 bytes per poll, one active service adds about 318 KB of table
and index data per day, before WAL and backups. At 1,000 active services that is about
318 MB/day, roughly 116 GB/year. This is arithmetic on the measured row sizes, not an observed
production size.

Both tables are append-only by design: the database trigger `protect_phase2c_record` rejects
deletes ("Subscription/provider history must be retained"). A retention or compaction rule is
therefore a data-retention policy change for the owner, not a code fix. See the proposal in §8.

Other growth:

- **Bounded:** `bot_messages` (settled rows pruned after 7 days), container logs (10 MB × 3
  per service), scheduled backups (7 kept).
- **Not pruned:** pre-update backups are never pruned, and old images need `flexvpn images`.

## 5. Soak (70 minutes)

Profile: 10 users (10 min) → 50 (10) → 100 (10) → 250 (5) → 50 (15) → 10 (10) → idle (10).
Sampled every 30 s.

| Signal | Start | End of load | After 10 min idle |
| --- | --- | --- | --- |
| Stack CPU % | 34.0 (10 users) | 32.5 (10 users) | 5.7–8.6 |
| bot RAM MiB | 267 | 293 | 293 (flat for the last 25 min) |
| api / worker / db RAM MiB | 247 / 179 / 130 | 254 / 239 / 151 | unchanged |
| bot / api / worker / ops open FDs | 20 / 10 / 76 / 9 | 63 / 13 / 78 / 9 | 42 / 12 / 78 / 9 |
| Threads (bot / api / worker / ops) | 17 / 3 / 4 / 2 | 17 / 3 / 4 / 3 | same |
| PostgreSQL connections / idle-in-transaction / oldest transaction | 17 / 0 / 0 s | 22 / 0 / 0 s | 22 / 0 / 0 s |
| Redis memory / keys / Celery queue | 1.6 MiB / 3 / 0 | 1.7 MiB / 3 / 0 | same |
| Container restarts during the run | 0 | 0 | 0 |
| p95 at 10 users | 60–80 ms | 58–78 ms | – |

Other observations:

- **Failed replies:** 1 timeout, in the 250-user stage.
- **Memory:** the bot's growth follows load and then stops. No leak trend was seen in 70
  minutes; a slow leak over days cannot be excluded by this run.
- **Database size:** grew by 12 MB in the hour, mainly `bot_messages` (31,517 rows, about 136 B
  each) and payment sessions.

## 6. Failures and recovery

10 customers kept using the bot throughout; faults were 120 s apart. Kills are SIGKILL of the
container's main process, so the restart policy (`unless-stopped`, as installed) must bring it
back.

| Fault | Back (running / healthy) | Failed replies | First normal reply after | Failures after +60 s | Celery queue max |
| --- | --- | ---: | --- | ---: | ---: |
| kill bot | 1.1 s | 0 | 7.8 s | 0 | 0 |
| kill api | 11.2 s (healthy) | 2 | 0.1 s | 0 | 0 |
| kill worker | 5.8 s | 0 | 0.6 s | 0 | 4 |
| kill ops | 5.8 s | 0 | 0.3 s | 0 | 0 |
| kill payment app | 5.8 s | 0 | 0.1 s | 0 | 0 |
| kill Redis | 3.8 s | 0 | 0.3 s | 0 | 0 |
| kill PostgreSQL | 3.7 s | 2 | 0.1 s | 0 | 0 |
| PostgreSQL frozen 120 s | 3.2 s after thaw | 37 | 1.3 s | 0 | 8 |
| Telegram Bot API down (502) 60 s | – | 20 | 3.5 s | 0 | 0 |
| Telegram 429 (`retry_after` 5) 60 s | – | 20 | 3.2 s | 0 | 0 |

After the run:

- Every service was running and healthy.
- The ledger was balanced (0 unbalanced journal entries, 700 entries unchanged).
- There were no duplicate idempotency keys and no idle-in-transaction sessions.
- The outbox was settled.

The worker reconnected to Redis by itself.

When the Bot API is unreachable at start, the bot exits and the restart policy starts it again
until Telegram answers; that is also how it recovers here.

Interactive replies that hit a 429 are not retried, so the customer presses again.
Notifications, deletions and reactions do honour `retry_after`.

Outages of PasarGuard and DNS are covered too: in this stack the provider host
`vpn.example.test` never resolves, so ops ran every pass with an unreachable panel (failure
backoff up to 30 minutes, no customer-facing error). An outage of the SMS gateway means no
inbound SMS; payments then wait for manual review, as specified.

Financial concurrency (double approval, duplicate SMS, retries after rollback, a restart in the
middle of a claim) is covered by the repository's integration tests, which passed in the full
suite (2,484 passed). Examples include:

- `test_concurrent_duplicate_confirmation_funding_settlement`
- `test_concurrent_funding_never_double_reserves`
- `test_concurrent_same_key_has_one_business_effect`
- `test_concurrent_retry_after_winner_transaction_rolls_back`
- `test_concurrent_claims_are_disjoint`
- `test_posting_transaction_blocks_concurrent_line_mutation`
- `test_worker_failures.py`
- `test_paid_renewal_recovery.py`

## 7. Capacity

Measured at commit `324140a`, 1,000-customer seed, 2 repetitions. The stack was pinned to
2 cores here (200% = all of them) and to 3 cores in §2:

| Stack cores | Users | CPU % | rps | p50 ms | p95 ms | p99 ms | failed | RAM MiB |
| ---: | ---: | --- | --- | --- | --- | --- | ---: | --- |
| 2 | 10 | 27.4 | 4.9 | 33 | 57 | 67–84 | 0 | 1104–1118 |
| 2 | 50 | 103.3 | 23.6 | 68–72 | 204–242 | 323–372 | 0 | 1136–1151 |
| 2 | 100 | 160.8 | 37.6–39.1 | 439–494 | 1297–1582 | 1644–2114 | 0 | 1182–1208 |
| 3 | 100 | 167.0 | 35.8 | 595 | 1860 | 2316 | 0 | 1243 |

The ceiling is the bot process, at about one core: roughly 35–39 replies per second whether the
stack has 2 or 3 cores. One concurrently active customer in this model (1–3 s think time)
generates about 0.47 replies/s:

| Concurrently active customers | Behaviour |
| --- | --- |
| up to about 50 | p95 stays near 200–250 ms |
| about 100 | the knee: p95 goes over 1 s |
| 250 and more | queues of several seconds |

"Concurrently active" means customers tapping in the same minute, not registered customers.
How many registered customers that corresponds to depends on real usage and was not measured.

For 4 and 8 vCPU (not measured; the host has 4 cores and one runs the load generator), the
bot ceiling above does not grow with more cores, because it is one process. Extra cores only
give the database, API, Mini Apps, backups and image updates room beside it. RAM used by the
whole stack was 1.07–1.45 GiB in every pass.

| Server | Assessment |
| --- | --- |
| 2 vCPU | Measured. Enough for the bot's full throughput, with about 40 points of headroom at 100 active customers. |
| 4 vCPU | Not measured. Same customer ceiling; room for backups, updates and other load. A 4 GB RAM server is the comfortable minimum. |
| 8 vCPU | Not measured. No gain for the bot without a multi-process design (finding 2). |

## 8. Findings and proposals

| # | Priority | Finding | Status |
| --- | --- | --- | --- |
| 1 | High | `provider_observations` and `usage_snapshots` grow without bound (about 318 KB per active service per day) and deletes are blocked by a trigger | Proposal: an owner retention decision. For example, keep full resolution for 30–90 days, then one row per service per day (or only rows that change state, usage or expiry), through a new migration that narrows the trigger. Alternatively, write a row only when a value changed and keep `provider_polls.last_observed_at` as the liveness proof. |
| 2 | High (capacity) | The bot is one Python process limited to about one core: about 30–36 replies/s, saturated at about 100 concurrently active customers on this host | Fixed in part (−12% to −20% CPU per reply, +20% throughput). Larger: fewer SQL statements per update (28 now), or several bot processes behind the webhook. Both are design changes. |
| 3 | Medium | No proactive admin alert for low disk, failed scheduled backups or unhealthy containers | Proposal: an ops check that sends an admin event when disk use passes a threshold or a backup fails. |
| 4 | Medium | Pre-update backups are never pruned; old images accumulate | Proposal: keep the last N pre-update backups; remind in `flexvpn status`. |
| 5 | Low | Interactive replies are not retried after a Telegram 429 | Accepted: a stale retry after `retry_after` could show an outdated screen; the customer retries. |
| 6 | Low | The API healthcheck starts a Python interpreter every 10 s (part of the 1.2% idle API CPU) | Optional: a 30 s interval, at the cost of slower failure detection. |
| 7 | Low | Beat entries have no `expires`; while PostgreSQL was frozen for 2 minutes the queue reached 8 messages and drained by itself | No change needed (advisory locks skip overlapping runs). |

Not issues:

- Pools: bot 8+16, API 5+10 with a 2 s statement timeout, worker 2.
- Provider timeouts: 3 s and 10 s.
- Celery: `acks_late` and prefetch 1.
- FSM state TTL: 6 h.
- Bounded in-process caches: photo cache, recent-update set of 20,000, the brand_guard fold table.

## 9. Reproduce

See [`scripts/loadtest/README.md`](../../scripts/loadtest/README.md):

- `run.sh` for the before/after passes.
- `soak.py` for the soak.
- `scale_seed.py` for database sizes.
- `chaos.py` for faults.
