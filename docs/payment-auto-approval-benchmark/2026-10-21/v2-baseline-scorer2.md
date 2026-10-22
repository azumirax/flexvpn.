# Payment benchmark v2 — v2-baseline-scorer2

- Fixture version: `2026-10-21.1` (owner policies of 2026-10-21), scorer 2

| Metric | Value |
| --- | --- |
| Scenarios passed | 13/38 |
| Eligible transfers (AUTO + AUTO_POLICY) | 26 |
| Auto-settled as labelled | 13 |
| AUTO rate | 50.0% |
| Legitimate payments sent to manual review | 13 |
| Owner-policy attribution (payer differs from ground truth) | 0 |
| MUST_REVIEW kept manual | 4/4 |
| MUST_REJECT without effect | 5/5 |
| Unrelated deposits kept UNMATCHED and unlinked | 7/13 |
| Unrelated deposits linked to an invoice | 6 |
| Cross-amount evidence links (integrity) | 9 |
| False AUTO / unexpected wrong payer / post-deadline AUTO | 0 / 0 / 0 |
| Duplicate settlement / SMS / receipt | 0 / 0 / 0 |
| Unbalanced ledger entries | 0 |
| Checks failed (feature missing) | 22/35 (12) |
| HTTP 500 / worker failures / stuck jobs | 0 / 0 / 0 |
| sms.process statements p50/p95 | 46.0/111.0 |

| Group | Passed | Eligible | AUTO ok | False manual | Unmatched ok | Checks failed |
| --- | --- | --- | --- | --- | --- | --- |
| telemetry | 7/13 | 7 | 1 | 6 | 0/0 | 0/0 |
| attribution | 3/11 | 13 | 8 | 5 | 3/8 | 0/0 |
| reconcile | 0/7 | 1 | 1 | 0 | 4/5 | 15/21 |
| card | 3/7 | 5 | 3 | 2 | 0/0 | 7/14 |

| ID | Title | Result | Details |
| --- | --- | --- | --- |
| V01 | valid credit, SMS before receipt: fresh pass Ping | PASS | pay-X: expected AUTO:X, got AUTO:X links=1 |
| V02 | valid credit, SMS before receipt: Ping warn, 135 s old (production incident shape) | FAIL | pay-X: expected AUTO:X, got REVIEW links=1 ['ATTEMPT_EXPIRED', 'DEVICE_OFFLINE'] |
| V03 | valid credit, SMS before receipt: Ping fail from battery below 10% | FAIL | pay-X: expected AUTO:X, got REVIEW links=1 ['ATTEMPT_EXPIRED', 'DEVICE_OFFLINE'] |
| V04 | valid credit, SMS before receipt: last Ping 20 minutes old | FAIL | pay-X: expected AUTO:X, got REVIEW links=1 ['ATTEMPT_EXPIRED', 'DEVICE_OFFLINE'] |
| V05 | valid credit, SMS before receipt: phone never sent a Ping | FAIL | pay-X: expected AUTO:X, got REVIEW links=1 ['ATTEMPT_EXPIRED', 'DEVICE_OFFLINE'] |
| V06 | valid credit, SMS before receipt: no contact for 2 hours before the SMS (inferred offline) | FAIL | pay-X: expected AUTO:X, got REVIEW links=1 ['ATTEMPT_EXPIRED', 'DEVICE_OFFLINE'] |
| V07 | valid credit, receipt before SMS, Ping warn | FAIL | pay-X: expected AUTO:X, got REVIEW links=1 ['ATTEMPT_EXPIRED', 'DEVICE_OFFLINE'] |
| V08 | device disabled by an admin before the SMS | PASS | pay-X: expected REJECT, got INGEST_REJECTED:GatewayRejected |
| V09 | SMS mapping disabled before the SMS | PASS | pay-X: expected REJECT, got UNMATCHED ['DESTINATION_AMBIGUOUS', 'DEVICE_OFFLINE', 'NO_CANDIDATE'] |
| V10 | device disabled after ingest, before processing | PASS | pay-X: expected REVIEW, got REVIEW links=1 ['ATTEMPT_EXPIRED', 'DEVICE_OFFLINE'] |
| V11 | parser suspended by drift | PASS | pay-X: expected REVIEW, got REVIEW links=1 ['ATTEMPT_EXPIRED', 'DEVICE_OFFLINE', 'PARSER_DRIFT'] |
| V12 | invalid webhook signature | PASS | pay-X: expected REJECT, got INGEST_REJECTED:GatewayRejected |
| V13 | test sender with Ping warn | PASS | pay-X: expected REJECT, got WOULD_REVIEW ['ATTEMPT_EXPIRED', 'DEVICE_OFFLINE'] |
| W01 | 3 invoices, 5 deposits, owner's arrival order | FAIL | u100020: expected UNMATCHED, got REVIEW links=3 ['AMOUNT_MISMATCH', 'NO_CANDIDATE']<br>u4010: expected UNMATCHED, got REVIEW links=3 ['AMOUNT_MISMATCH', 'NO_CANDIDATE']<br>pay-B: expected AUTO:B, got AUTO:B links=1<br>pay-C: expected AUTO:C, got AUTO:C links=1<br>pay-A: expected AUTO:A, got AUTO:A links=1 |
| W02 | 3 invoices, 5 deposits, reversed arrival | PASS | u100020: expected UNMATCHED, got UNMATCHED ['NO_CANDIDATE']<br>u4010: expected UNMATCHED, got UNMATCHED ['NO_CANDIDATE']<br>pay-B: expected AUTO:B, got AUTO:B links=1<br>pay-C: expected AUTO:C, got AUTO:C links=1<br>pay-A: expected AUTO:A, got AUTO:A links=1 |
| W03 | production shape: exact credit with Ping warn, unrelated 210,000 two minutes later | FAIL | pay-X: expected AUTO:X, got REVIEW links=1 ['ATTEMPT_EXPIRED', 'DEVICE_OFFLINE']<br>u210000: expected UNMATCHED, got REVIEW links=1 ['AMOUNT_MISMATCH', 'DEVICE_OFFLINE', 'NO_CANDIDATE'] |
| W04 | unrelated 210,000 arrives while the invoice waits with its receipt | FAIL | pay-X: expected AUTO:X, got AUTO:X links=1<br>u210000: expected UNMATCHED, got REVIEW links=1 ['AMOUNT_MISMATCH', 'NO_CANDIDATE'] |
| W05 | equal-amount credit reached the server before the order existed (same minute) | FAIL | early: expected UNMATCHED, got REVIEW links=1 ['ATTEMPT_EXPIRED', 'BANK_TIME_OUTSIDE_WINDOW'] |
| W06 | reused amount: Ali pays late, Reza holds it with a timely receipt (T08 shape) | FAIL | ali-late: expected AUTO_POLICY:Reza, got REVIEW links=2 ['PRIOR_HOLDER_MAY_HAVE_PAID'] |
| W07 | reused amount: prior holder only looked, new holder pays (T13 shape) | FAIL | pay-Y: expected AUTO:Y, got REVIEW links=2 ['PRIOR_HOLDER_MAY_HAVE_PAID'] |
| W08 | reused amount: both pay; only one SMS funds Reza (T09 shape) | FAIL | ali-late: expected AUTO_POLICY:Reza, got REVIEW links=2 ['PRIOR_HOLDER_MAY_HAVE_PAID']<br>pay-Reza: expected REVIEW, got REVIEW links=2 ['PRIOR_HOLDER_MAY_HAVE_PAID'] |
| W09 | reused amount: Ali files a late claim, then pays into Reza's window (T11 shape) | FAIL | ali-late: expected AUTO_POLICY:Reza, got REVIEW links=2 ['PRIOR_HOLDER_MAY_HAVE_PAID'] |
| W10 | transfer in the creation minute stays manual (bank minute starts before the order) | PASS | pay-X: expected REVIEW, got REVIEW links=1 ['ATTEMPT_EXPIRED', 'BANK_TIME_AT_CREATION'] |
| W11 | equal amount on another card: no link to this card's invoice | PASS | pay-X: expected AUTO:X, got AUTO:X links=1<br>card2: expected UNMATCHED, got UNMATCHED ['NO_CANDIDATE'] |
| R01 | verified unmatched credit into the customer's CASH wallet | FAIL | u4010: expected UNMATCHED, got UNMATCHED ['NO_CANDIDATE']<br>reconcile FAIL (feature_missing)<br>wallet_cash FAIL (0 rial)<br>reconciled FAIL (0 reconciliation(s)) |
| R02 | two admins reconcile the same credit at once | FAIL | u4010: expected UNMATCHED, got UNMATCHED ['NO_CANDIDATE']<br>race_single_winner FAIL (feature_missing, feature_missing)<br>wallet_cash FAIL (0 rial)<br>reconciled FAIL (0 reconciliation(s)) |
| R03 | entered amount differs from the bank credit | FAIL | u4010: expected UNMATCHED, got UNMATCHED ['NO_CANDIDATE']<br>reconcile FAIL (feature_missing)<br>wallet_cash ok (0 rial)<br>reconciled ok (0 reconciliation(s)) |
| R04 | same request retried with its idempotency key | FAIL | u4010: expected UNMATCHED, got UNMATCHED ['NO_CANDIDATE']<br>reconcile FAIL (feature_missing)<br>reconcile FAIL (feature_missing)<br>wallet_cash FAIL (0 rial)<br>reconciled FAIL (0 reconciliation(s)) |
| R05 | credit already settled an order cannot be reconciled | FAIL | pay-X: expected AUTO:X, got AUTO:X links=1<br>reconcile FAIL (feature_missing)<br>wallet_cash ok (0 rial) |
| R06 | test-sender credit cannot be reconciled | FAIL | test: expected REJECT, got WOULD_REJECT ['NO_CANDIDATE']<br>reconcile FAIL (feature_missing)<br>wallet_cash ok (0 rial) |
| R07 | reconciled credit can never fund an order afterwards | FAIL | u4010: expected UNMATCHED, got REVIEW links=1 ['AMOUNT_MISMATCH', 'NO_CANDIDATE']<br>reconcile FAIL (feature_missing)<br>decision ok (conflict:amount_mismatch)<br>reconciled FAIL (0 reconciliation(s))<br>settlements ok (0 settlement(s)) |
| C01 | higher-priority card has no SMS route; the ready card is quoted | FAIL | pay-X: expected AUTO:X, got UNMATCHED ['DESTINATION_AMBIGUOUS', 'NO_CANDIDATE']<br>quote_card FAIL (card 0 (expected 1))<br>manual_flag FAIL (feature_missing) |
| C02 | two ready cards: administrator priority decides | PASS | pay-X: expected AUTO:X, got AUTO:X links=1<br>quote_card ok (card 0 (expected 0)) |
| C03 | no ready card: last-resort manual card, announced and reviewed at once | FAIL | quote_card ok (card 0 (expected 0))<br>manual_flag FAIL (feature_missing)<br>review_notice FAIL (0 notice(s) before the deadline) |
| C04 | ready card exhausted: next ready card | PASS | pay-X: expected AUTO:X, got AUTO:X links=1<br>pay-Y: expected AUTO:Y, got AUTO:Y links=1<br>quote_card ok (card 0 (expected 0))<br>quote_card ok (card 1 (expected 1)) |
| C05 | Ping warn does not disqualify the ready card | FAIL | pay-X: expected AUTO:X, got UNMATCHED ['DESTINATION_AMBIGUOUS', 'DEVICE_OFFLINE', 'NO_CANDIDATE']<br>quote_card FAIL (card 1 (expected 0)) |
| C06 | archived card with an enabled mapping is never quoted | PASS | quote_card ok (card 0 (expected 0)) |
| C07 | only ready card exhausted: the next order gets the announced manual card | FAIL | quote_card ok (card 0 (expected 0))<br>manual_flag FAIL (feature_missing)<br>quote_card ok (card 1 (expected 1))<br>manual_flag FAIL (feature_missing) |
