# Payment benchmarks — Issues #40–#44 (2026-10-21)

Synthetic data only. Each run uses a fresh PostgreSQL 17 database prepared with
`BENCH_DATABASE_SQL`, with a virtual clock at database level. No real bank, card, receipt,
customer, money, phone or production system is involved.

| File | Content |
| --- | --- |
| `v1-baseline.*`, `v1-after.*`, `v1-comparison.md` | The 2026-10-20 pack (61 scenarios). Harness and oracle are byte-identical; baseline is `main` `0195cca`, after is branch `fix/payment-sms-40-44` |
| `v2-baseline.*`, `v2-after.*`, `v2-comparison.md` | The 2026-10-21 pack (38 scenarios), committed in `bb86796` before any source change |
| `raw/<run>/*.json` | One raw observation per scenario: what the code did, with no oracle applied |
| `ping-volume/{before,after}.json` | Cost of one phone-day of Pings (`tests/bench_ping_volume.py`) |

Commands (from `backend/`, `TEST_DATABASE_URL` pointing at the prepared `flexvpn_bench_test`):

    BENCH_OUT=<dir>/raw/v1-after uv run pytest -q tests/bench_payment_auto.py
    BENCH_OUT=<dir>/raw/v2-after uv run pytest -q tests/bench_payment_auto_v2.py
    uv run python tests/payment_benchmark_report.py summary <dir>/raw/v1-after v1-after <dir>
    uv run python tests/payment_benchmark_v2_report.py summary <dir>/raw/v2-after v2-after <dir>

## v2 (the owner's 2026-10-21 policies): 13/38 → 38/38 (scorer 2); 34/38 with scorer 1

**Scorer 2 (2026-10-22).** The defect described below is fixed in
`payment_benchmark_v2_report.py` (`SCORER_VERSION = 2`): a reconciled deposit passes the
UNMATCHED check only with a `RECONCILED:<customer>` outcome and no invoice link.
* Oracle labels and raw observations are unchanged; both runs were re-scored from the same raw
  files without rerunning the benchmark.
* Results: `v2-baseline-scorer2.*` 13/38 (as before), `v2-after-scorer2.*` **38/38**, and
  `v2-comparison-scorer2.md`.
* The scorer-1 reports (`v2-baseline.*`, `v2-after.*`, `v2-comparison.md`) are kept as they were.


* All 26 eligible transfers auto-settle (13 before). Telemetry (warn/fail Ping, old or missing
  Ping, inferred offline) no longer sends a legitimate payment to review.
* Cross-amount evidence links go from 9 to 0, and unrelated deposits linked to an invoice from
  6 to 0. There is no false AUTO, unexpected wrong payer, duplicate, unbalanced entry or HTTP 500.
* "Owner-policy attribution: 3" counts the newest-holder cases (Ali/Reza shape). The money
  settles the holder whose window holds the transfer minute, under the owner's decision of
  2026-10-21, even though the scenario's ground-truth payer differs.
* **The 4 remaining failures (R01, R02, R04, R07) are a defect in the pre-committed scorer, not in
  the code.** Every functional check in those scenarios passes:
  * reconciliation into the CASH wallet with the exact amount;
  * one winner in the two-admin race;
  * an idempotent retry;
  * no later settlement from the reconciled SMS.

  The scorer accepts `RECONCILED:<customer>` as a non-wrongful outcome, but a second branch also
  requires the SMS processing state to read `UNMATCHED`. A successful reconciliation correctly
  sets that state to `RECONCILED`. The scorer and oracle are left unchanged, so the result stays
  reproducible.

## v1 (the 2026-10-20 oracle, unchanged): 61/61 → 54/61

All 43 eligible transfers are still auto-settled. There are no duplicate settlements, SMS,
receipts, held amounts, unbalanced entries or post-deadline AUTO. The 7 differences come from
the owner's 2026-10-21 policy changes, which the 2026-10-20 oracle predates. They are reported
as they are:

| Scenario | v1 oracle | Now | Reason |
| --- | --- | --- | --- |
| T08, T09, T10, T11 | REVIEW (prior holder Ali may have paid late) | AUTO to Reza | #41 newest-holder policy; in T08/T10/T11 the money is Ali's: **4 wrong-payer attributions**, the risk the owner accepted |
| T12 | REVIEW (device offline) | AUTO | #40: telemetry never gates an authenticated credit |
| T13 | REVIEW (a prior unpaid holder saw the amount 3 h earlier) | AUTO to the real payer | #41 newest-holder policy |
| A07 | REVIEW, then an admin decision | AUTO to the real payer; the planned decision gets `409 already_decided` | #41 newest-holder policy |
