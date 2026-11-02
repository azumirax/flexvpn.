# Payment benchmarks — Stage 5 supplement re-run (2026-11-02)

Synthetic data only, on a fresh disposable PostgreSQL 16 database (`flexvpn_bench_test`)
prepared with `BENCH_DATABASE_SQL` (virtual clock at database level). No real bank, card,
receipt, customer, money, phone or production system is involved.

## Why it was re-run

The Stage 5 supplement (owner requirement 2026-11-02, spec §6.3: a historical SMS must never be
attributed to another card only through the current mapping) changes `payment_matching.evaluate`:
an SMS keeps the card it was resolved to when first processed. Only an SMS that never resolved
(unmapped or ambiguous) is resolved again through the current mappings on re-evaluation. Before,
re-evaluation recomputed the card from the mappings in force at that moment, so after a G2
mapping move or a G1 replacement an older SMS could be re-attributed. Quoting, ownership windows,
settlement and decisions are unchanged. AGENTS.md rule 11 requires this re-run.

Harness, scenarios, oracle labels, fixture versions, scorers and every earlier report and raw
observation are unchanged; this directory is a separate record. No new pack: the attribution
policy (spec §4.4, #41) is unchanged; the new invariant has its own regression test,
`backend/tests/test_payment_route_changes.py::test_historical_sms_keeps_its_card_after_a_route_move`.

## Files

| File | Content |
| --- | --- |
| `v1-5.*`, `raw/v1-5/*.json` | The 2026-10-20 pack (61 scenarios, fixture `2026-10-20.1`) |
| `v1-comparison.md` | `../2026-10-21/v1-after.json` (before) against `v1-5.json` (after) |
| `v2-5.*`, `raw/v2-5/*.json` | The 2026-10-21 pack (38 scenarios, fixture `2026-10-21.1`), scorer 2 |
| `v2-comparison.md` | `../2026-10-21/v2-after-scorer2.json` (before) against `v2-5.json` (after) |

Commands: as in `../2026-11-01-stage3a/README.md`, with `v1-5` / `v2-5` as run names.

## Results

| Pack | 2026-10-21 result | Stage 5 supplement | Per-scenario differences |
| --- | --- | --- | --- |
| v1 (2026-10-20 oracle) | 54/61, AUTO 43/43 | 54/61, AUTO 43/43 | none (all 61 rows unchanged) |
| v2 (2026-10-21 oracle, scorer 2) | 38/38, AUTO 26/26 | 38/38, AUTO 26/26 | none |

`sms.process` statements p50/p95 stay 47/49. The seven v1 differences from its own oracle are the
owner's 2026-10-21 attribution policy (`../2026-10-21/README.md`), the same seven scenarios as
before. No duplicate settlement, SMS or receipt use, unbalanced entry, false manual review or
HTTP 500. A pytest pass only means the harness ran; the numbers above come from the scorers.
