# Payment benchmarks — Stage 3B re-run (2026-11-01)

Synthetic data only, on a fresh disposable PostgreSQL 16 database prepared with
`BENCH_DATABASE_SQL` (virtual clock at database level). No real bank, card, receipt, customer,
money, phone or production system is involved.

## Why it was re-run

Stage 3B (receipt notices, spec §4.6) touches `payment_matching.py`, but only notification
intents: `payment.unresolved_credit` is no longer queued for deposits without a matching order
or in MANUAL mode, a notice carries its receipt id, and a later receipt queues an in-place
refresh during receipt re-evaluation. Matching outcomes, attribution, quoting and settlement
are unchanged. Harness, scenarios, oracle labels, fixture versions, scorers and every earlier
report and raw observation are unchanged (the harness is the Stage 3A one, with PNG receipts).

## Files

| File | Content |
| --- | --- |
| `v1-3b.*`, `raw/v1-3b/*.json` | The 2026-10-20 pack (61 scenarios, fixture `2026-10-20.1`) |
| `v1-comparison.md` | `../2026-10-21/v1-after.json` (before) against `v1-3b.json` (after) |
| `v2-3b.*`, `raw/v2-3b/*.json` | The 2026-10-21 pack (38 scenarios, fixture `2026-10-21.1`), scorer 2 |
| `v2-comparison.md` | `../2026-10-21/v2-after-scorer2.json` (before) against `v2-3b.json` (after) |

Commands: as in `../2026-11-01-stage3a/README.md`, with `v1-3b` / `v2-3b` as run names.

## Results

| Pack | 2026-10-21 result | Stage 3B | Per-scenario differences |
| --- | --- | --- | --- |
| v1 (2026-10-20 oracle) | 54/61, AUTO 43/43 | 54/61, AUTO 43/43 | none |
| v2 (2026-10-21 oracle, scorer 2) | 38/38, AUTO 26/26 | 38/38, AUTO 26/26 | none |

`sms.process` statements p50/p95 stay 47/49. The seven v1 differences from its own oracle are
the owner's 2026-10-21 attribution policy (`../2026-10-21/README.md`). No duplicate
settlement, SMS or receipt use, unbalanced entry, false manual review or HTTP 500.
