# Payment benchmarks — owner decisions re-run (2026-12-02)

Synthetic data only, on a disposable local PostgreSQL 16 database (`flexvpn_bench_test`)
prepared with `BENCH_DATABASE_SQL`. No real bank, card, receipt, customer, money, phone or
production system is involved.

## Why it was re-run

The owner decisions of 2026-12-02 (spec §6.7) changed decision-adjacent payment code
(AGENTS invariant 11):

- `payment_matching.evaluate`: an SMS an admin removed from the unmatched list
  (`sms_dismissals`) is never evaluated as evidence again.
- `payment_matching.reevaluate_attempt`: `NO_SMS` is no longer named as a review reason while
  automatic approval is off (no SMS was expected).
- `payment_matching.maintenance`: abandoned unpaid orders expire with their payment window.
- `bank_parsers.parse`: a message that misses the template but is plainly a debit, purchase,
  one-time password or balance notice gets that category (`NOT_A_CREDIT`), not "format changed".
- `payment_review.link_review_evidence` was removed (no caller).

No matching, quoting or attribution rule changed. Harness, scenarios, oracle labels, fixture
versions, scorers and every earlier report and raw observation are unchanged; this directory is
a separate record.

## Files

| File | Content |
| --- | --- |
| `v1-decisions.*`, `raw/v1-decisions/*.json` | The 2026-10-20 pack (61 scenarios, fixture `2026-10-20.1`) |
| `v1-comparison.md` | `../2026-12-02-presale/v1-presale.json` (before) against `v1-decisions.json` |
| `v2-decisions.*`, `raw/v2-decisions/*.json` | The 2026-10-21 pack (38 scenarios, fixture `2026-10-21.1`), scorer 2 |
| `v2-comparison.md` | `../2026-12-02-presale/v2-presale.json` (before) against `v2-decisions.json` |

Commands: as in `../2026-11-01-stage3a/README.md`, with `v1-decisions` / `v2-decisions` as run
names and `../2026-12-02-presale/` as the comparison baseline.

## Results

| Pack | Pre-sale review | This run | Per-scenario differences |
| --- | --- | --- | --- |
| v1 (2026-10-20 oracle) | 54/61, AUTO 43/43 | 54/61, AUTO 43/43 | none |
| v2 (2026-10-21 oracle, scorer 2) | 38/38, AUTO 26/26 | 38/38, AUTO 26/26 | none |

The seven v1 differences from its own oracle are the owner's 2026-10-21 attribution policy, the
same seven scenarios as in every run since. No duplicate settlement, SMS or receipt use,
unbalanced entry, false manual review or HTTP 500. `sms.process` statements p50/p95 moved from
47/49 to 48/50: the one primary-key lookup of the dismissal table per evaluated SMS.
A pytest pass only means the harness ran; the numbers above come from the scorers.
