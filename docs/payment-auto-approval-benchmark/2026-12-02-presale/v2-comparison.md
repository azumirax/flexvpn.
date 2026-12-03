# Payment benchmark v2 — before vs after

Same scenarios and oracle (fixture `2026-10-21.1`); only the source differs.

| Metric | Before | After |
| --- | --- | --- |
| Scenarios passed | 38 | 38 |
| Auto-settled as labelled | 26 | 26 |
| Legitimate payments sent to manual review | 0 | 0 |
| Owner-policy attribution | 3 | 3 |
| Unrelated deposits kept UNMATCHED | 13 | 13 |
| Unrelated deposits linked to an invoice | 0 | 0 |
| Cross-amount evidence links | 0 | 0 |
| False AUTO | 0 | 0 |
| Unexpected wrong payer | 0 | 0 |
| SMS used twice | 0 | 0 |
| Unbalanced ledger entries | 0 | 0 |
| Checks failed | 0 | 0 |
| Worker failures | 0 | 0 |
| HTTP 500 | 0 | 0 |

| ID | Title | Before | After |
| --- | --- | --- | --- |
| V01 | valid credit, SMS before receipt: fresh pass Ping | PASS AUTO:X | PASS AUTO:X |
| V02 | valid credit, SMS before receipt: Ping warn, 135 s old (production incident shape) | PASS AUTO:X | PASS AUTO:X |
| V03 | valid credit, SMS before receipt: Ping fail from battery below 10% | PASS AUTO:X | PASS AUTO:X |
| V04 | valid credit, SMS before receipt: last Ping 20 minutes old | PASS AUTO:X | PASS AUTO:X |
| V05 | valid credit, SMS before receipt: phone never sent a Ping | PASS AUTO:X | PASS AUTO:X |
| V06 | valid credit, SMS before receipt: no contact for 2 hours before the SMS (inferred offline) | PASS AUTO:X | PASS AUTO:X |
| V07 | valid credit, receipt before SMS, Ping warn | PASS AUTO:X | PASS AUTO:X |
| V08 | device disabled by an admin before the SMS | PASS INGEST_REJECTED:GatewayRejected | PASS INGEST_REJECTED:GatewayRejected |
| V09 | SMS mapping disabled before the SMS | PASS UNMATCHED | PASS UNMATCHED |
| V10 | device disabled after ingest, before processing | PASS REVIEW | PASS REVIEW |
| V11 | parser suspended by drift | PASS REVIEW | PASS REVIEW |
| V12 | invalid webhook signature | PASS INGEST_REJECTED:GatewayRejected | PASS INGEST_REJECTED:GatewayRejected |
| V13 | test sender with Ping warn | PASS WOULD_REVIEW | PASS WOULD_REVIEW |
| W01 | 3 invoices, 5 deposits, owner's arrival order | PASS UNMATCHED, UNMATCHED, AUTO:B, AUTO:C, AUTO:A | PASS UNMATCHED, UNMATCHED, AUTO:B, AUTO:C, AUTO:A |
| W02 | 3 invoices, 5 deposits, reversed arrival | PASS UNMATCHED, UNMATCHED, AUTO:B, AUTO:C, AUTO:A | PASS UNMATCHED, UNMATCHED, AUTO:B, AUTO:C, AUTO:A |
| W03 | production shape: exact credit with Ping warn, unrelated 210,000 two minutes later | PASS AUTO:X, UNMATCHED | PASS AUTO:X, UNMATCHED |
| W04 | unrelated 210,000 arrives while the invoice waits with its receipt | PASS AUTO:X, UNMATCHED | PASS AUTO:X, UNMATCHED |
| W05 | equal-amount credit reached the server before the order existed (same minute) | PASS UNMATCHED | PASS UNMATCHED |
| W06 | reused amount: Ali pays late, Reza holds it with a timely receipt (T08 shape) | PASS AUTO:Reza | PASS AUTO:Reza |
| W07 | reused amount: prior holder only looked, new holder pays (T13 shape) | PASS AUTO:Y | PASS AUTO:Y |
| W08 | reused amount: both pay; only one SMS funds Reza (T09 shape) | PASS AUTO:Reza, REVIEW | PASS AUTO:Reza, REVIEW |
| W09 | reused amount: Ali files a late claim, then pays into Reza's window (T11 shape) | PASS AUTO:Reza | PASS AUTO:Reza |
| W10 | transfer in the creation minute stays manual (bank minute starts before the order) | PASS REVIEW | PASS REVIEW |
| W11 | equal amount on another card: no link to this card's invoice | PASS AUTO:X, UNMATCHED | PASS AUTO:X, UNMATCHED |
| R01 | verified unmatched credit into the customer's CASH wallet | PASS RECONCILED:U, reconcile:ok, wallet_cash:ok, reconciled:ok | PASS RECONCILED:U, reconcile:ok, wallet_cash:ok, reconciled:ok |
| R02 | two admins reconcile the same credit at once | PASS RECONCILED:U, race_single_winner:ok, wallet_cash:ok, reconciled:ok | PASS RECONCILED:U, race_single_winner:ok, wallet_cash:ok, reconciled:ok |
| R03 | entered amount differs from the bank credit | PASS UNMATCHED, reconcile:ok, wallet_cash:ok, reconciled:ok | PASS UNMATCHED, reconcile:ok, wallet_cash:ok, reconciled:ok |
| R04 | same request retried with its idempotency key | PASS RECONCILED:U, reconcile:ok, reconcile:ok, wallet_cash:ok, reconciled:ok | PASS RECONCILED:U, reconcile:ok, reconcile:ok, wallet_cash:ok, reconciled:ok |
| R05 | credit already settled an order cannot be reconciled | PASS AUTO:X, reconcile:ok, wallet_cash:ok | PASS AUTO:X, reconcile:ok, wallet_cash:ok |
| R06 | test-sender credit cannot be reconciled | PASS WOULD_REJECT, reconcile:ok, wallet_cash:ok | PASS WOULD_REJECT, reconcile:ok, wallet_cash:ok |
| R07 | reconciled credit can never fund an order afterwards | PASS RECONCILED:U, reconcile:ok, decision:ok, reconciled:ok, settlements:ok | PASS RECONCILED:U, reconcile:ok, decision:ok, reconciled:ok, settlements:ok |
| C01 | higher-priority card has no SMS route; the ready card is quoted | PASS AUTO:X, quote_card:ok, manual_flag:ok | PASS AUTO:X, quote_card:ok, manual_flag:ok |
| C02 | two ready cards: administrator priority decides | PASS AUTO:X, quote_card:ok | PASS AUTO:X, quote_card:ok |
| C03 | no ready card: last-resort manual card, announced and reviewed at once | PASS quote_card:ok, manual_flag:ok, review_notice:ok | PASS quote_card:ok, manual_flag:ok, review_notice:ok |
| C04 | ready card exhausted: next ready card | PASS AUTO:X, AUTO:Y, quote_card:ok, quote_card:ok | PASS AUTO:X, AUTO:Y, quote_card:ok, quote_card:ok |
| C05 | Ping warn does not disqualify the ready card | PASS AUTO:X, quote_card:ok | PASS AUTO:X, quote_card:ok |
| C06 | archived card with an enabled mapping is never quoted | PASS quote_card:ok | PASS quote_card:ok |
| C07 | only ready card exhausted: the next order gets the announced manual card | PASS quote_card:ok, manual_flag:ok, quote_card:ok, manual_flag:ok | PASS quote_card:ok, manual_flag:ok, quote_card:ok, manual_flag:ok |
