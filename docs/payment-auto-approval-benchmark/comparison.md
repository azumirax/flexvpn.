# Payment auto-approval benchmark — baseline vs after

Identical scenarios and oracle (fixture `2026-10-20.1`); only the source tree differs.

| Metric | Baseline | After |
| --- | --- | --- |
| Scenarios passed | 43/61 | 61/61 |
| ELIGIBLE_AUTO transfers | 42 | 43 |
| Auto-settled correctly | 35 | 43 |
| True AUTO rate | 83.3% | 100.0% |
| False manual | 7 | 0 |
| False AUTO | 3 | 0 |
| Wrong-payer attribution | 0 | 0 |
| Post-deadline transfer AUTO | 1 | 0 |
| Buyers not quoted (n/a transfers) | 1 | 0 |
| Quote blocked after original 15-min expiry | 3 | 0 |
| Quoted uplift > 1,500 toman | 1 | 0 |
| Duplicate held amount on one card | 0 | 0 |
| Orders settled twice | 0 | 0 |
| SMS used twice | 0 | 0 |
| Receipt bytes funding two payments | 0 | 0 |
| Unbalanced ledger entries | 0 | 0 |
| Oversold stock | 0 | 0 |
| Admin decision HTTP 500 | 1 | 0 |
| Admin decision domain 409 | 2 | 4 |
| Worker job failures | 4 | 0 |
| Worker jobs still failing after retry | 0 | 0 |
| sms.process statements p50/p95 | 43.0/103.0 | 46.0/51.0 |

## By group

| Group | Eligible | AUTO before | AUTO after | Manual before | Manual after | Invalid AUTO before/after | PASS before → after |
| --- | --- | --- | --- | --- | --- | --- | --- |
| quote | 1 | 1 | 1 | 0 | 0 | 0/0 | 7/11 → 11/11 |
| eligible | 33 | 26 | 33 | 6 | 0 | 0/0 | 11/17 → 17/17 |
| ambiguous | 0 | 0 | 0 | 0 | 0 | 2/0 | 11/13 → 13/13 |
| fraud | 4 | 4 | 4 | 0 | 0 | 1/0 | 9/10 → 10/10 |
| decision | 2 | 1 | 2 | 1 | 0 | 0/0 | 2/7 → 7/7 |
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
| Q07 | policy above the 1,500-toman hard cap | FAIL cap:FAIL | PASS cap:ok | quotes never exceed 1,500 toman; an older larger policy is capped, new ones are rejected |
| Q08 | worker stopped: amount reusable exactly at 15:00 | FAIL unavailable:ok, same_as:FAIL | PASS unavailable:ok, same_as:ok | the quote path releases holds at their deadline itself; no worker needed |
| Q09 | timely receipt does not extend ownership past 15:00 | FAIL same_as:FAIL | PASS same_as:ok | a timely receipt keeps its SMS grace, not the amount |
| Q10 | paid order keeps its amount until its own deadline | FAIL AUTO:X, unavailable:FAIL, same_as:FAIL | PASS AUTO:X, unavailable:ok, same_as:ok | a paid amount stays exclusive until its own deadline, then is reusable |
| Q11 | late-claim hour does not extend ownership | PASS same_as:ok | PASS same_as:ok | unchanged |
| H01 | receipt before SMS | PASS AUTO:X | PASS AUTO:X | unchanged |
| H02 | SMS before receipt | PASS AUTO:X | PASS AUTO:X | unchanged |
| H03 | partial wallet funding | PASS AUTO:X | PASS AUTO:X | unchanged |
| H04 | wallet top-up | PASS AUTO:T | PASS AUTO:T | unchanged |
| H05 | timely transfer, SMS arrives after deadline within grace | PASS AUTO:X | PASS AUTO:X | unchanged |
| H06 | late SMS for timely transfer after the amount was reused | PASS AUTO:X, NO_ORDER | PASS AUTO:X, AUTO:Y | Y can be quoted right after X's deadline; X's in-window transfer still settles X from the late SMS; Y's own payment settles Y |
| H07 | repeat sale, same amount next day (prior AUTO with SMS) | FAIL AUTO:X, REVIEW | PASS AUTO:X, AUTO:Y | blanket historical candidate count removed; X settled with its own SMS no longer competes |
| H08 | repeat sale after a prior manual acceptance without SMS | FAIL REVIEW, decision:ok | PASS AUTO:Y, decision:ok | a prior order accepted without SMS whose window does not overlap Y's transfer minute no longer competes |
| H09 | prior holder abandoned without opening the payment page | FAIL REVIEW | PASS AUTO:Y | a prior holder who never opened the payment page cannot have paid that amount |
| H10 | prior holder cancelled more than 24 h earlier | FAIL REVIEW | PASS AUTO:Y | a prior holder older than 24 h is outside the prior-payer horizon |
| H11 | prior holder with receipt and pending review >24 h earlier | FAIL REVIEW | PASS AUTO:Y | receipt-bearing attempts no longer compete indefinitely (24 h horizon) |
| H12 | 4 overlapping buyers all pay | PASS AUTO:A, AUTO:B, AUTO:C, AUTO:D | PASS AUTO:A, AUTO:B, AUTO:C, AUTO:D | unchanged |
| H13 | 10 overlapping buyers all pay | PASS AUTO:N0, AUTO:N1, AUTO:N2, AUTO:N3, AUTO:N4, AUTO:N5, AUTO:N6, AUTO:N7, AUTO:N8, AUTO:N9 | PASS AUTO:N0, AUTO:N1, AUTO:N2, AUTO:N3, AUTO:N4, AUTO:N5, AUTO:N6, AUTO:N7, AUTO:N8, AUTO:N9 | unchanged |
| H14 | deadline minute proven by SMS arriving before the deadline | PASS AUTO:X | PASS AUTO:X | unchanged |
| H15 | fast payer in the minute after creation | PASS AUTO:X | PASS AUTO:X | unchanged |
| H16 | two cards on SIM 1 and SIM 2 | PASS AUTO:X, AUTO:Y | PASS AUTO:X, AUTO:Y | unchanged |
| H17 | existing +5/+5/+15 policy: repeat sale next day | FAIL AUTO:X, REVIEW | PASS AUTO:X, AUTO:Y | same as H07 on an existing +5/+5/+15 policy |
| T01 | transfer in the creation minute (bank minute starts before) | PASS REVIEW | PASS REVIEW | unchanged |
| T02 | unrelated pre-order transfer, SMS after creation (10:00:10/41) | PASS REVIEW | PASS REVIEW | unchanged |
| T03 | deadline minute, SMS after the deadline | FAIL AUTO:X | PASS REVIEW | a transfer minute crossing the deadline needs the SMS before the deadline |
| T04 | transfer 15 s after deadline in the deadline minute | FAIL AUTO:X | PASS REVIEW | post-deadline transfer: manual only |
| T05 | transfer a minute after deadline with an earlier receipt | PASS REVIEW | PASS REVIEW | unchanged |
| T06 | SMS after the SMS grace | PASS REVIEW | PASS REVIEW | unchanged |
| T07 | reuse at deadline: bank minute spans old and new owner | PASS REVIEW | PASS REVIEW | unchanged |
| T08 | Ali pays late, Reza holds the number with a fake receipt | PASS REVIEW | PASS REVIEW | unchanged |
| T09 | Ali pays late and Reza pays genuinely (indistinguishable) | PASS REVIEW, REVIEW | PASS REVIEW, REVIEW | unchanged |
| T10 | Ali pays 2 h after deadline (no claim), Reza fake receipt | PASS REVIEW | PASS REVIEW | unchanged |
| T11 | Ali files a late claim, then pays into Reza's window | PASS REVIEW | PASS REVIEW | unchanged |
| T12 | SMS device offline | PASS REVIEW | PASS REVIEW | unchanged |
| T13 | reused amount: prior unpaid holder saw it 3 h earlier | PASS REVIEW | PASS REVIEW | unchanged |
| F01 | reused receipt bytes on a second buyer (receipt first) | PASS AUTO:X, REVIEW, 1 worker error(s) | PASS AUTO:X, REVIEW | reused receipt becomes RECEIPT_REUSED review; no worker IntegrityError |
| F02 | reused receipt bytes on a second buyer (SMS first) | PASS AUTO:X, REVIEW, 3 worker error(s) | PASS AUTO:X, REVIEW | reused receipt becomes RECEIPT_REUSED review; no worker or maintenance IntegrityError |
| F03 | replayed SMS (same gateway message) | PASS AUTO:X, DEDUPLICATED | PASS AUTO:X, DEDUPLICATED | unchanged |
| F04 | duplicate SMS body with a new message id | FAIL AUTO:X, AUTO:X | PASS AUTO:X, UNMATCHED | X already settled with its own SMS; a second credit SMS has no owner and moves no money |
| F05 | unmapped bank account | PASS UNMATCHED | PASS UNMATCHED | unchanged |
| F06 | unmapped SIM slot | PASS UNMATCHED | PASS UNMATCHED | unchanged |
| F07 | debit (withdrawal) message | PASS UNMATCHED | PASS UNMATCHED | unchanged |
| F08 | sender not on the allow-list | PASS RETAINED | PASS RETAINED | unchanged |
| F09 | test sender (shadow namespace) | PASS WOULD_REVIEW | PASS WOULD_REVIEW | unchanged |
| F10 | wrong amount (10 rial short) | PASS REVIEW | PASS REVIEW | unchanged |
| A01 | manual accept of a review holding reused receipt bytes | FAIL AUTO:X, decision:FAIL | PASS AUTO:X, decision:ok | 409 receipt_already_used instead of HTTP 500 |
| A02 | two admins accept the same review at once | FAIL race_single_winner:FAIL, settlements:ok | PASS race_single_winner:ok, settlements:ok | the losing admin gets 409 already_decided, not a misleading success |
| A03 | finite stock sold to another buyer after expiry | FAIL REVIEW, decision:ok, settlements:ok | PASS AUTO:Z, decision:ok, settlements:ok | the new buyer's own payment auto-settles; late acceptance of the expired order returns 409 plan_sold_out |
| A04 | stock disabled: late manual acceptance succeeds | PASS decision:ok, settlements:ok | PASS decision:ok, settlements:ok | unchanged |
| A05 | no SMS: independently verified manual acceptance | PASS decision:ok, settlements:ok | PASS decision:ok, settlements:ok | unchanged |
| A06 | second decision after another admin already decided | FAIL decision:ok, decision:FAIL | PASS decision:ok, decision:ok | a second decision returns 409 already_decided |
| A07 | consumed SMS linked to an old review must not trap the admin | FAIL MANUAL:Y, decision:ok, decision:FAIL | PASS MANUAL:Y, decision:ok, decision:ok | a consumed linked SMS no longer forces selection; the documented no-SMS acceptance succeeds |
| S01 | fresh payment after 0 historical sales on the card | PASS AUTO:X | PASS AUTO:X | unchanged |
| S02 | fresh payment after 50 historical sales on the card | PASS AUTO:X | PASS AUTO:X | unchanged |
| S03 | fresh payment after 150 historical sales on the card | PASS AUTO:X | PASS AUTO:X | unchanged |
