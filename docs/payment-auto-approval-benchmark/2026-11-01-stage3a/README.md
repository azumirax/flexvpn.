# Payment benchmarks — Stage 3A re-run (2026-11-01)

Synthetic data only, on a fresh disposable PostgreSQL database prepared with
`BENCH_DATABASE_SQL` (virtual clock at database level). No real bank, card, receipt, customer,
money, phone or production system is involved.

## Why it was re-run

Stage 3A (one-tap payment decisions, spec §4.6) changes no matching or quoting code. It does
make new receipt uploads JPEG/PNG only, and the shared harness `backend/tests/payment_benchmark.py`
uploaded PDF receipts. Its receipt step now uploads PNG bytes (`\x89PNG…` + the scenario's file
name, so equal names still give byte-identical receipts for the reuse scenarios). Scenarios,
oracle labels, fixture versions, scorers and every earlier report and raw observation are
unchanged; this directory is a separate record.

## Files

| File | Content |
| --- | --- |
| `v1-3a.*`, `raw/v1-3a/*.json` | The 2026-10-20 pack (61 scenarios, fixture `2026-10-20.1`) on the Stage 3A branch |
| `v1-comparison.md` | `../2026-10-21/v1-after.json` (before) against `v1-3a.json` (after) |
| `v2-3a.*`, `raw/v2-3a/*.json` | The 2026-10-21 pack (38 scenarios, fixture `2026-10-21.1`), scorer 2 |
| `v2-comparison.md` | `../2026-10-21/v2-after-scorer2.json` (before) against `v2-3a.json` (after) |

Commands (from `backend/`, `TEST_DATABASE_URL` pointing at the prepared `flexvpn_bench_test`):

    BENCH_OUT=<dir>/raw/v1-3a uv run pytest -q tests/bench_payment_auto.py
    BENCH_OUT=<dir>/raw/v2-3a uv run pytest -q tests/bench_payment_auto_v2.py
    uv run python tests/payment_benchmark_report.py summary <dir>/raw/v1-3a v1-3a <dir>
    uv run python tests/payment_benchmark_v2_report.py summary <dir>/raw/v2-3a v2-3a <dir>
    uv run python tests/payment_benchmark_report.py compare ../2026-10-21/v1-after.json <dir>/v1-3a.json <dir>/v1-comparison.md
    uv run python tests/payment_benchmark_v2_report.py compare ../2026-10-21/v2-after-scorer2.json <dir>/v2-3a.json <dir>/v2-comparison.md

Run on PostgreSQL 16 (local disposable cluster); the earlier packs used PostgreSQL 17.

## Results

| Pack | 2026-10-21 result | Stage 3A | Per-scenario differences |
| --- | --- | --- | --- |
| v1 (2026-10-20 oracle) | 54/61, AUTO 43/43 | 54/61, AUTO 43/43 | none (all 61 rows "unchanged") |
| v2 (2026-10-21 oracle, scorer 2) | 38/38, AUTO 26/26 | 38/38, AUTO 26/26 | none |

The seven v1 differences from its own oracle are the owner's 2026-10-21 attribution policy,
explained in `../2026-10-21/README.md`; they are the same seven scenarios as before. No
duplicate settlement, SMS or receipt use, unbalanced entry, false manual review or HTTP 500.
A pytest pass only means the harness ran; the numbers above come from the scorers.
