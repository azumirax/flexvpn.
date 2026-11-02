# Payment auto-approval benchmark — baseline vs after

Identical scenarios and oracle (fixture `2026-10-20.1`); only the source tree differs.

| Metric | Baseline | After |
| --- | --- | --- |
| Scenarios passed | 54/61 | 54/61 |
| ELIGIBLE_AUTO transfers | 43 | 43 |
| Auto-settled correctly | 43 | 43 |
| True AUTO rate | 100.0% | 100.0% |
| False manual | 0 | 0 |
| False AUTO | 7 | 7 |
| Wrong-payer attribution | 4 | 4 |
| Post-deadline transfer AUTO | 0 | 0 |
| Buyers not quoted (n/a transfers) | 0 | 0 |
| Quote blocked after original 15-min expiry | 0 | 0 |
| Quoted uplift > 1,500 toman | 0 | 0 |
| Duplicate held amount on one card | 0 | 0 |
| Orders settled twice | 0 | 0 |
| SMS used twice | 0 | 0 |
| Receipt bytes funding two payments | 0 | 0 |
| Unbalanced ledger entries | 0 | 0 |
| Oversold stock | 0 | 0 |
| Admin decision HTTP 500 | 0 | 0 |
| Admin decision domain 409 | 5 | 5 |
| Worker job failures | 0 | 0 |
| Worker jobs still failing after retry | 0 | 0 |
| sms.process statements p50/p95 | 47.0/49.0 | 47.0/49.0 |

## By group

| Group | Eligible | AUTO before | AUTO after | Manual before | Manual after | Invalid AUTO before/after | PASS before → after |
| --- | --- | --- | --- | --- | --- | --- | --- |
| quote | 1 | 1 | 1 | 0 | 0 | 0/0 | 11/11 → 11/11 |
| eligible | 33 | 33 | 33 | 0 | 0 | 0/0 | 17/17 → 17/17 |
| ambiguous | 0 | 0 | 0 | 0 | 0 | 6/6 | 7/13 → 7/13 |
| fraud | 4 | 4 | 4 | 0 | 0 | 0/0 | 10/10 → 10/10 |
| decision | 2 | 2 | 2 | 0 | 0 | 1/1 | 6/7 → 6/7 |
| scale | 3 | 3 | 3 | 0 | 0 | 0/0 | 3/3 → 3/3 |

## Paired scenarios

| ID | Title | Baseline | After | Why it changed |
| --- | --- | --- | --- | --- |
| Q01 | one order, wide policy | PASS cap:ok | PASS cap:ok | unchanged |
| Q02 | 4 overlapping orders on one card | PASS distinct:ok, cap:ok, all_quoted:ok | PASS distinct:ok, cap:ok, all_quoted:ok | unchanged |
| Q03 | 10 overlapping orders on one card | PASS distinct:ok, cap:ok, all_quoted:ok | PASS distinct:ok, cap:ok, all_quoted:ok | unchanged |
| Q04 | existing +5/+5/+15 policy: 3 amounts, 5 overlapping orders | PASS distinct:ok, cap:ok, quoted_count:ok | PASS distinct:ok, cap:ok, quoted_count:ok | unchanged |
| Q05 | different base prices and a top-up share one card | PASS distinct:ok, cap:ok, all_quoted:ok | PASS distinct:ok, cap:ok, all_quoted:ok | unchanged |
| Q06 | Admin-selected smaller cap (+50 toman) | PASS distinct:ok, max_uplift:ok, all_quoted:ok | PASS distinct:ok, max_uplift:ok, all_quoted:ok | unchanged |
| Q07 | policy above the 1,500-toman hard cap | PASS cap:ok | PASS cap:ok | unchanged |
| Q08 | worker stopped: amount reusable exactly at 15:00 | PASS unavailable:ok, same_as:ok | PASS unavailable:ok, same_as:ok | unchanged |
| Q09 | timely receipt does not extend ownership past 15:00 | PASS same_as:ok | PASS same_as:ok | unchanged |
| Q10 | paid order keeps its amount until its own deadline | PASS AUTO:X, unavailable:ok, same_as:ok | PASS AUTO:X, unavailable:ok, same_as:ok | unchanged |
| Q11 | late-claim hour does not extend ownership | PASS same_as:ok | PASS same_as:ok | unchanged |
| H01 | receipt before SMS | PASS AUTO:X | PASS AUTO:X | unchanged |
| H02 | SMS before receipt | PASS AUTO:X | PASS AUTO:X | unchanged |
| H03 | partial wallet funding | PASS AUTO:X | PASS AUTO:X | unchanged |
| H04 | wallet top-up | PASS AUTO:T | PASS AUTO:T | unchanged |
| H05 | timely transfer, SMS arrives after deadline within grace | PASS AUTO:X | PASS AUTO:X | unchanged |
| H06 | late SMS for timely transfer after the amount was reused | PASS AUTO:X, AUTO:Y | PASS AUTO:X, AUTO:Y | unchanged |
| H07 | repeat sale, same amount next day (prior AUTO with SMS) | PASS AUTO:X, AUTO:Y | PASS AUTO:X, AUTO:Y | unchanged |
| H08 | repeat sale after a prior manual acceptance without SMS | PASS AUTO:Y, decision:ok | PASS AUTO:Y, decision:ok | unchanged |
| H09 | prior holder abandoned without opening the payment page | PASS AUTO:Y | PASS AUTO:Y | unchanged |
| H10 | prior holder cancelled more than 24 h earlier | PASS AUTO:Y | PASS AUTO:Y | unchanged |
| H11 | prior holder with receipt and pending review >24 h earlier | PASS AUTO:Y | PASS AUTO:Y | unchanged |
| H12 | 4 overlapping buyers all pay | PASS AUTO:A, AUTO:B, AUTO:C, AUTO:D | PASS AUTO:A, AUTO:B, AUTO:C, AUTO:D | unchanged |
| H13 | 10 overlapping buyers all pay | PASS AUTO:N0, AUTO:N1, AUTO:N2, AUTO:N3, AUTO:N4, AUTO:N5, AUTO:N6, AUTO:N7, AUTO:N8, AUTO:N9 | PASS AUTO:N0, AUTO:N1, AUTO:N2, AUTO:N3, AUTO:N4, AUTO:N5, AUTO:N6, AUTO:N7, AUTO:N8, AUTO:N9 | unchanged |
| H14 | deadline minute proven by SMS arriving before the deadline | PASS AUTO:X | PASS AUTO:X | unchanged |
| H15 | fast payer in the minute after creation | PASS AUTO:X | PASS AUTO:X | unchanged |
| H16 | two cards on SIM 1 and SIM 2 | PASS AUTO:X, AUTO:Y | PASS AUTO:X, AUTO:Y | unchanged |
| H17 | existing +5/+5/+15 policy: repeat sale next day | PASS AUTO:X, AUTO:Y | PASS AUTO:X, AUTO:Y | unchanged |
| T01 | transfer in the creation minute (bank minute starts before) | PASS REVIEW | PASS REVIEW | unchanged |
| T02 | unrelated pre-order transfer, SMS after creation (10:00:10/41) | PASS REVIEW | PASS REVIEW | unchanged |
| T03 | deadline minute, SMS after the deadline | PASS REVIEW | PASS REVIEW | unchanged |
| T04 | transfer 15 s after deadline in the deadline minute | PASS REVIEW | PASS REVIEW | unchanged |
| T05 | transfer a minute after deadline with an earlier receipt | PASS REVIEW | PASS REVIEW | unchanged |
| T06 | SMS after the SMS grace | PASS REVIEW | PASS REVIEW | unchanged |
| T07 | reuse at deadline: bank minute spans old and new owner | PASS REVIEW | PASS REVIEW | unchanged |
| T08 | Ali pays late, Reza holds the number with a fake receipt | FAIL AUTO:Reza | FAIL AUTO:Reza | unchanged |
| T09 | Ali pays late and Reza pays genuinely (indistinguishable) | FAIL AUTO:Reza, REVIEW | FAIL AUTO:Reza, REVIEW | unchanged |
| T10 | Ali pays 2 h after deadline (no claim), Reza fake receipt | FAIL AUTO:Reza | FAIL AUTO:Reza | unchanged |
| T11 | Ali files a late claim, then pays into Reza's window | FAIL AUTO:Reza | FAIL AUTO:Reza | unchanged |
| T12 | SMS device offline | FAIL AUTO:X | FAIL AUTO:X | unchanged |
| T13 | reused amount: prior unpaid holder saw it 3 h earlier | FAIL AUTO:Y | FAIL AUTO:Y | unchanged |
| F01 | reused receipt bytes on a second buyer (receipt first) | PASS AUTO:X, REVIEW | PASS AUTO:X, REVIEW | unchanged |
| F02 | reused receipt bytes on a second buyer (SMS first) | PASS AUTO:X, REVIEW | PASS AUTO:X, REVIEW | unchanged |
| F03 | replayed SMS (same gateway message) | PASS AUTO:X, DEDUPLICATED | PASS AUTO:X, DEDUPLICATED | unchanged |
| F04 | duplicate SMS body with a new message id | PASS AUTO:X, UNMATCHED | PASS AUTO:X, UNMATCHED | unchanged |
| F05 | unmapped bank account | PASS UNMATCHED | PASS UNMATCHED | unchanged |
| F06 | unmapped SIM slot | PASS UNMATCHED | PASS UNMATCHED | unchanged |
| F07 | debit (withdrawal) message | PASS UNMATCHED | PASS UNMATCHED | unchanged |
| F08 | sender not on the allow-list | PASS RETAINED | PASS RETAINED | unchanged |
| F09 | test sender (shadow namespace) | PASS WOULD_REVIEW | PASS WOULD_REVIEW | unchanged |
| F10 | wrong amount (10 rial short) | PASS UNMATCHED | PASS UNMATCHED | unchanged |
| A01 | manual accept of a review holding reused receipt bytes | PASS AUTO:X, decision:ok | PASS AUTO:X, decision:ok | unchanged |
| A02 | two admins accept the same review at once | PASS race_single_winner:ok, settlements:ok | PASS race_single_winner:ok, settlements:ok | unchanged |
| A03 | finite stock sold to another buyer after expiry | PASS AUTO:Z, decision:ok, settlements:ok | PASS AUTO:Z, decision:ok, settlements:ok | unchanged |
| A04 | stock disabled: late manual acceptance succeeds | PASS decision:ok, settlements:ok | PASS decision:ok, settlements:ok | unchanged |
| A05 | no SMS: independently verified manual acceptance | PASS decision:ok, settlements:ok | PASS decision:ok, settlements:ok | unchanged |
| A06 | second decision after another admin already decided | PASS decision:ok, decision:ok | PASS decision:ok, decision:ok | unchanged |
| A07 | consumed SMS linked to an old review must not trap the admin | FAIL AUTO:Y, decision:FAIL, decision:ok | FAIL AUTO:Y, decision:FAIL, decision:ok | unchanged |
| S01 | fresh payment after 0 historical sales on the card | PASS AUTO:X | PASS AUTO:X | unchanged |
| S02 | fresh payment after 50 historical sales on the card | PASS AUTO:X | PASS AUTO:X | unchanged |
| S03 | fresh payment after 150 historical sales on the card | PASS AUTO:X | PASS AUTO:X | unchanged |
