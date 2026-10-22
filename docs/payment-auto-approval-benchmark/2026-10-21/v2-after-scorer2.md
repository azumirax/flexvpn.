# Payment benchmark v2 — v2-after-scorer2

- Fixture version: `2026-10-21.1` (owner policies of 2026-10-21), scorer 2

| Metric | Value |
| --- | --- |
| Scenarios passed | 38/38 |
| Eligible transfers (AUTO + AUTO_POLICY) | 26 |
| Auto-settled as labelled | 26 |
| AUTO rate | 100.0% |
| Legitimate payments sent to manual review | 0 |
| Owner-policy attribution (payer differs from ground truth) | 3 |
| MUST_REVIEW kept manual | 4/4 |
| MUST_REJECT without effect | 5/5 |
| Unrelated deposits kept UNMATCHED and unlinked | 13/13 |
| Unrelated deposits linked to an invoice | 0 |
| Cross-amount evidence links (integrity) | 0 |
| False AUTO / unexpected wrong payer / post-deadline AUTO | 0 / 0 / 0 |
| Duplicate settlement / SMS / receipt | 0 / 0 / 0 |
| Unbalanced ledger entries | 0 |
| Checks failed (feature missing) | 0/35 (0) |
| HTTP 500 / worker failures / stuck jobs | 0 / 0 / 0 |
| sms.process statements p50/p95 | 47.0/112.0 |

| Group | Passed | Eligible | AUTO ok | False manual | Unmatched ok | Checks failed |
| --- | --- | --- | --- | --- | --- | --- |
| telemetry | 13/13 | 7 | 7 | 0 | 0/0 | 0/0 |
| attribution | 11/11 | 13 | 13 | 0 | 8/8 | 0/0 |
| reconcile | 7/7 | 1 | 1 | 0 | 5/5 | 0/21 |
| card | 7/7 | 5 | 5 | 0 | 0/0 | 0/14 |

| ID | Title | Result | Details |
| --- | --- | --- | --- |
| V01 | valid credit, SMS before receipt: fresh pass Ping | PASS | pay-X: expected AUTO:X, got AUTO:X links=1 |
| V02 | valid credit, SMS before receipt: Ping warn, 135 s old (production incident shape) | PASS | pay-X: expected AUTO:X, got AUTO:X links=1 |
| V03 | valid credit, SMS before receipt: Ping fail from battery below 10% | PASS | pay-X: expected AUTO:X, got AUTO:X links=1 |
| V04 | valid credit, SMS before receipt: last Ping 20 minutes old | PASS | pay-X: expected AUTO:X, got AUTO:X links=1 |
| V05 | valid credit, SMS before receipt: phone never sent a Ping | PASS | pay-X: expected AUTO:X, got AUTO:X links=1 |
| V06 | valid credit, SMS before receipt: no contact for 2 hours before the SMS (inferred offline) | PASS | pay-X: expected AUTO:X, got AUTO:X links=1 |
| V07 | valid credit, receipt before SMS, Ping warn | PASS | pay-X: expected AUTO:X, got AUTO:X links=1 |
| V08 | device disabled by an admin before the SMS | PASS | pay-X: expected REJECT, got INGEST_REJECTED:GatewayRejected |
| V09 | SMS mapping disabled before the SMS | PASS | pay-X: expected REJECT, got UNMATCHED ['DESTINATION_AMBIGUOUS', 'NO_CANDIDATE'] |
| V10 | device disabled after ingest, before processing | PASS | pay-X: expected REVIEW, got REVIEW links=1 ['ATTEMPT_EXPIRED', 'DEVICE_DISABLED'] |
| V11 | parser suspended by drift | PASS | pay-X: expected REVIEW, got REVIEW links=1 ['ATTEMPT_EXPIRED', 'PARSER_DRIFT'] |
| V12 | invalid webhook signature | PASS | pay-X: expected REJECT, got INGEST_REJECTED:GatewayRejected |
| V13 | test sender with Ping warn | PASS | pay-X: expected REJECT, got WOULD_REVIEW ['ATTEMPT_EXPIRED'] |
| W01 | 3 invoices, 5 deposits, owner's arrival order | PASS | u100020: expected UNMATCHED, got UNMATCHED ['NO_CANDIDATE']<br>u4010: expected UNMATCHED, got UNMATCHED ['NO_CANDIDATE']<br>pay-B: expected AUTO:B, got AUTO:B links=1<br>pay-C: expected AUTO:C, got AUTO:C links=1<br>pay-A: expected AUTO:A, got AUTO:A links=1 |
| W02 | 3 invoices, 5 deposits, reversed arrival | PASS | u100020: expected UNMATCHED, got UNMATCHED ['NO_CANDIDATE']<br>u4010: expected UNMATCHED, got UNMATCHED ['NO_CANDIDATE']<br>pay-B: expected AUTO:B, got AUTO:B links=1<br>pay-C: expected AUTO:C, got AUTO:C links=1<br>pay-A: expected AUTO:A, got AUTO:A links=1 |
| W03 | production shape: exact credit with Ping warn, unrelated 210,000 two minutes later | PASS | pay-X: expected AUTO:X, got AUTO:X links=1<br>u210000: expected UNMATCHED, got UNMATCHED ['NO_CANDIDATE'] |
| W04 | unrelated 210,000 arrives while the invoice waits with its receipt | PASS | pay-X: expected AUTO:X, got AUTO:X links=1<br>u210000: expected UNMATCHED, got UNMATCHED ['NO_CANDIDATE'] |
| W05 | equal-amount credit reached the server before the order existed (same minute) | PASS | early: expected UNMATCHED, got UNMATCHED ['NO_CANDIDATE'] |
| W06 | reused amount: Ali pays late, Reza holds it with a timely receipt (T08 shape) | PASS | ali-late: expected AUTO_POLICY:Reza, got AUTO:Reza links=1 |
| W07 | reused amount: prior holder only looked, new holder pays (T13 shape) | PASS | pay-Y: expected AUTO:Y, got AUTO:Y links=1 |
| W08 | reused amount: both pay; only one SMS funds Reza (T09 shape) | PASS | ali-late: expected AUTO_POLICY:Reza, got AUTO:Reza links=1<br>pay-Reza: expected REVIEW, got REVIEW links=2 ['BANK_TIME_OUTSIDE_WINDOW'] |
| W09 | reused amount: Ali files a late claim, then pays into Reza's window (T11 shape) | PASS | ali-late: expected AUTO_POLICY:Reza, got AUTO:Reza links=1 |
| W10 | transfer in the creation minute stays manual (bank minute starts before the order) | PASS | pay-X: expected REVIEW, got REVIEW links=1 ['ATTEMPT_EXPIRED', 'BANK_TIME_AT_CREATION'] |
| W11 | equal amount on another card: no link to this card's invoice | PASS | pay-X: expected AUTO:X, got AUTO:X links=1<br>card2: expected UNMATCHED, got UNMATCHED ['NO_CANDIDATE'] |
| R01 | verified unmatched credit into the customer's CASH wallet | PASS | u4010: expected UNMATCHED, got RECONCILED:U ['NO_CANDIDATE']<br>reconcile ok (ok)<br>wallet_cash ok (40100 rial)<br>reconciled ok (1 reconciliation(s)) |
| R02 | two admins reconcile the same credit at once | PASS | u4010: expected UNMATCHED, got RECONCILED:U ['NO_CANDIDATE']<br>race_single_winner ok (conflict:evidence_consumed, ok)<br>wallet_cash ok (40100 rial)<br>reconciled ok (1 reconciliation(s)) |
| R03 | entered amount differs from the bank credit | PASS | u4010: expected UNMATCHED, got UNMATCHED ['NO_CANDIDATE']<br>reconcile ok (conflict:amount_mismatch)<br>wallet_cash ok (0 rial)<br>reconciled ok (0 reconciliation(s)) |
| R04 | same request retried with its idempotency key | PASS | u4010: expected UNMATCHED, got RECONCILED:U ['NO_CANDIDATE']<br>reconcile ok (ok)<br>reconcile ok (ok)<br>wallet_cash ok (40100 rial)<br>reconciled ok (1 reconciliation(s)) |
| R05 | credit already settled an order cannot be reconciled | PASS | pay-X: expected AUTO:X, got AUTO:X links=1<br>reconcile ok (conflict:evidence_consumed)<br>wallet_cash ok (0 rial) |
| R06 | test-sender credit cannot be reconciled | PASS | test: expected REJECT, got WOULD_REJECT ['NO_CANDIDATE']<br>reconcile ok (conflict:test_evidence)<br>wallet_cash ok (0 rial) |
| R07 | reconciled credit can never fund an order afterwards | PASS | u4010: expected UNMATCHED, got RECONCILED:U ['NO_CANDIDATE']<br>reconcile ok (ok)<br>decision ok (conflict:evidence_unavailable)<br>reconciled ok (1 reconciliation(s))<br>settlements ok (0 settlement(s)) |
| C01 | higher-priority card has no SMS route; the ready card is quoted | PASS | pay-X: expected AUTO:X, got AUTO:X links=1<br>quote_card ok (card 1 (expected 1))<br>manual_flag ok (manual=False) |
| C02 | two ready cards: administrator priority decides | PASS | pay-X: expected AUTO:X, got AUTO:X links=1<br>quote_card ok (card 0 (expected 0)) |
| C03 | no ready card: last-resort manual card, announced and reviewed at once | PASS | quote_card ok (card 0 (expected 0))<br>manual_flag ok (manual=True)<br>review_notice ok (1 notice(s) before the deadline) |
| C04 | ready card exhausted: next ready card | PASS | pay-X: expected AUTO:X, got AUTO:X links=1<br>pay-Y: expected AUTO:Y, got AUTO:Y links=1<br>quote_card ok (card 0 (expected 0))<br>quote_card ok (card 1 (expected 1)) |
| C05 | Ping warn does not disqualify the ready card | PASS | pay-X: expected AUTO:X, got AUTO:X links=1<br>quote_card ok (card 0 (expected 0)) |
| C06 | archived card with an enabled mapping is never quoted | PASS | quote_card ok (card 0 (expected 0)) |
| C07 | only ready card exhausted: the next order gets the announced manual card | PASS | quote_card ok (card 0 (expected 0))<br>manual_flag ok (manual=False)<br>quote_card ok (card 1 (expected 1))<br>manual_flag ok (manual=True) |
