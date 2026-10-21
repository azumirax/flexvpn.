# Payment auto-approval benchmark — baseline vs. after (2026-10-20)

Owner gate (live payment fixes, 2026-10-20): measure automatic settlement of authentic,
unambiguous payments on the **same** synthetic cohort before and after the fixes, with an
independent, predeclared oracle. Synthetic data only: no real bank, card, receipt or customer
data; no production database, money or bot.

## Files

| File | Content |
| --- | --- |
| `baseline.json`, `baseline.md` | Oracle-scored summary of the unmodified code |
| `after.json`, `after.md` | Same scenarios on the fixed code |
| `comparison.md` | Paired before/after table per scenario and headline gates |
| `raw/baseline/*.json`, `raw/after/*.json` | One raw observation per scenario (what the code did; no oracle) |

## What runs

- Harness `backend/tests/payment_benchmark.py` (fixture version `2026-10-20.1`, seed
  `20261020`), entry `backend/tests/bench_payment_auto.py`, scorer
  `backend/tests/payment_benchmark_report.py`. The harness and oracle were committed before any
  source change (`26bdec8`, `27d1c27`) and are byte-identical for both runs.
- Every scenario drives the real code paths: quote, payment-page session, receipt upload,
  HMAC-signed SMS ingest through the gateway, matcher, settlement, worker maintenance and admin
  review decisions, on a fresh PostgreSQL database.
- Time is virtual at the database level only: `public.clock_timestamp()/now()/
  statement_timestamp()` read a `bench_clock` row (search_path `public, pg_catalog`), so
  defaults, triggers and application clock reads all see the scenario clock; no application code
  is patched. Quote randomness (where the code has it) is seeded per scenario.
- 61 scenarios in six groups: quote/ownership (Q01–Q11), eligible AUTO (H01–H17), ambiguous or
  mistimed (T01–T13), fraud/replay (F01–F10), admin decisions (A01–A07), history scale 0/50/150
  prior sales (S01–S03).

## Oracle (predeclared, never derived from results)

Each bank transfer is labelled before any run: `AUTO:<order>` (eligible: authentic credit,
mapped card, timely receipt, transfer minute provably inside one order's window, no other
order that may own it), `REVIEW` (genuinely ambiguous, mistimed or evidence-reused) or `REJECT`
(no financial effect allowed: replay, debit, unmapped, test sender). Scenario checks cover the
1,500-toman ceiling, distinct held amounts, reuse at exactly 15:00, honest decision results and
ledger/evidence integrity.

## Environment and commands

PostgreSQL 17.10 (production major version) and Redis on local ports, separate database
`flexvpn_bench_test` prepared with `BENCH_DATABASE_SQL` (see the harness).

```bash
cd backend
# baseline: a worktree of main 71bbb43 plus only the harness commits (no source change)
BENCH_OUT=<dir>/raw/baseline uv run pytest -q tests/bench_payment_auto.py
# after: the implementation branch
BENCH_OUT=<dir>/raw/after uv run pytest -q tests/bench_payment_auto.py
uv run python tests/payment_benchmark_report.py summary <dir>/raw/baseline baseline <dir>
uv run python tests/payment_benchmark_report.py summary <dir>/raw/after after <dir>
uv run python tests/payment_benchmark_report.py compare <dir>/baseline.json <dir>/after.json <dir>/comparison.md
```

A pytest pass only means the harness ran; the oracle is applied by the scorer.

## Results (2026-10-20)

Baseline = `27d1c27` (main `71bbb43` + harness only). After = branch
`fix/live-payment-auto-approval` at `2f8500d`, the release-gate candidate (2026-10-21) that adds
four matching/decision fixes. Earlier after-runs at `339c936` and `1f37709` produced the same 61
scenario results; only timings and random IDs differ.

| Gate / metric | Baseline | After |
| --- | --- | --- |
| Scenarios meeting the oracle | 43/61 | **61/61** |
| Eligible transfers auto-settled | 35/42 (83.3%) | **43/43 (100.0%)** |
| Eligible sent to manual review (false manual) | 7 | **0** |
| Wrongful AUTO (must-review/reject that settled) | 3 (T03, T04, F04) | **0** |
| Wrong-payer attribution | 0 | 0 |
| Post-deadline transfer AUTO | 1 (T04) | **0** |
| Quote blocked after the original 15 minutes | 3 | **0** |
| Quoted uplift > 1,500 toman | 1 | **0** |
| Duplicate held amount / settlement / SMS / receipt use | 0 / 0 / 0 / 0 | 0 / 0 / 0 / 0 |
| Unbalanced ledger / oversold stock | 0 / 0 | 0 / 0 |
| Admin decision HTTP 500 | 1 | **0** |
| Admin decision domain 409 (expected refusals) | 2 | 4 |
| Worker job failures | 4 | **0** |
| `sms.process` statements p50/p95 | 43 / 103 | 46 / 51 |
| `sms.process` wall ms p50/p95 | 68.6 / 198.7 | 53.7 / 73.0 |

The baseline has 42 eligible transfers instead of 43 because in H06 the second buyer could not
be quoted at all (amount still "held" after its deadline), so that transfer had no order. No
case was relabelled between runs. Every changed scenario and its reason is in
`comparison.md`. Before → after per group: quote 7/11 → 11/11, eligible 11/17 → 17/17,
ambiguous 11/13 → 13/13, fraud 9/10 → 10/10, decisions 2/7 → 7/7, history scale 3/3 → 3/3.

Bank-data limitation (unchanged by design): when two causally plausible payers exist for one
credit (T07–T11, T13: reuse across a minute or an unpaid engaged prior holder within 24 h),
the bank SMS carries no payer reference, so those credits stay in manual review.

## Limitations

- Synthetic only: a passing scenario is not a real bank payment. The owner's isolated real-money
  smoke test remains separate and unapproved here.
- Latency and statement counts come from a small deterministic set on a shared development
  container; they are a regression signal, not a capacity measurement (no 50–1,000 user load).
- PostgreSQL 17.10 was used (production reported 17.11; same major version).
