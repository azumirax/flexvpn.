# Payment benchmarks — pre-sale review re-run (2026-12-02)

Synthetic data only, on a disposable local PostgreSQL 16 database (`flexvpn_bench_test`)
prepared with `BENCH_DATABASE_SQL`. No real bank, card, receipt, customer, money, phone or
production system is involved.

## Why it was re-run

The pre-sale review changed decision-adjacent payment code (AGENTS invariant 11):

- `payment_matching.evaluate`: an SMS the deciding admin documented as another transfer (linked
  to the review when the payment was accepted without SMS, with an override reason) is no
  longer attached to that payment by the same decision's re-evaluation.
- `payment_matching.maintenance`: one overdue attempt's fault rolls back only its own work.
- `payment_review.read_review`: linked SMS are listed in a stable order.

No matching, quoting or attribution rule changed. Harness, scenarios, oracle labels, fixture
versions, scorers and every earlier report and raw observation are unchanged; this directory is
a separate record.

## Files

| File | Content |
| --- | --- |
| `v1-presale.*`, `raw/v1-presale/*.json` | The 2026-10-20 pack (61 scenarios, fixture `2026-10-20.1`) |
| `v1-comparison.md` | `../2026-11-29-public-release/v1-final.json` (before) against `v1-presale.json` |
| `v2-presale.*`, `raw/v2-presale/*.json` | The 2026-10-21 pack (38 scenarios, fixture `2026-10-21.1`), scorer 2 |
| `v2-comparison.md` | `../2026-11-29-public-release/v2-final.json` (before) against `v2-presale.json` |

Commands: as in `../2026-11-01-stage3a/README.md`, with `v1-presale` / `v2-presale` as run names
and `../2026-11-29-public-release/` as the comparison baseline.

## Results

| Pack | 2026-11-29 | This run | Per-scenario differences |
| --- | --- | --- | --- |
| v1 (2026-10-20 oracle) | 54/61, AUTO 43/43 | 54/61, AUTO 43/43 | none |
| v2 (2026-10-21 oracle, scorer 2) | 38/38, AUTO 26/26 | 38/38, AUTO 26/26 | none |

The seven v1 differences from its own oracle are the owner's 2026-10-21 attribution policy, the
same seven scenarios as in every run since. No duplicate settlement, SMS or receipt use,
unbalanced entry, false manual review or HTTP 500; `sms.process` statements p50/p95 stay 47/49.
A pytest pass only means the harness ran; the numbers above come from the scorers.
