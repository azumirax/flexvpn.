# Payment benchmarks — public-release re-run (2026-11-29)

Synthetic data only, on a disposable PostgreSQL 17.11 database (`flexvpn_bench_test`) prepared
with `BENCH_DATABASE_SQL`. No real bank, card, receipt, customer, money, phone or production
system is involved.

## Why it was re-run

The public-release audit changed no matching, quoting, settlement or decision code. It updated
dependencies (Pillow 13, aiohttp, Next.js and others) and base images, so both packs were
re-run as a regression check of the payment path on the new dependency set. Harness, scenarios,
oracle labels, fixture versions, scorers and every earlier report and raw observation are
unchanged; this directory is a separate record.

## Files

| File | Content |
| --- | --- |
| `v1-final.*`, `raw/v1-final/*.json` | The 2026-10-20 pack (61 scenarios, fixture `2026-10-20.1`) |
| `v1-comparison.md` | `../2026-11-02-stage5/v1-5.json` (before) against `v1-final.json` (after) |
| `v2-final.*`, `raw/v2-final/*.json` | The 2026-10-21 pack (38 scenarios, fixture `2026-10-21.1`), scorer 2 |
| `v2-comparison.md` | `../2026-11-02-stage5/v2-5.json` (before) against `v2-final.json` (after) |

Commands: as in `../2026-11-01-stage3a/README.md`, with `v1-final` / `v2-final` as run names and
`../2026-11-02-stage5/` as the comparison baseline.

## Results

| Pack | Stage 5 (2026-11-02) | This run | Per-scenario differences |
| --- | --- | --- | --- |
| v1 (2026-10-20 oracle) | 54/61, AUTO 43/43 | 54/61, AUTO 43/43 | none |
| v2 (2026-10-21 oracle, scorer 2) | 38/38, AUTO 26/26 | 38/38, AUTO 26/26 | none |

The seven v1 differences from its own oracle are the owner's 2026-10-21 attribution policy
(`../2026-10-21/README.md`), the same seven scenarios as in every run since. No duplicate
settlement, SMS or receipt use, unbalanced entry, false manual review or HTTP 500; `sms.process`
statements p50/p95 stay 47/49. A pytest pass only means the harness ran; the numbers above come
from the scorers.
