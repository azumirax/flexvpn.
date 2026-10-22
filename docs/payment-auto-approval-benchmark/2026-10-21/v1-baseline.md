# Payment auto-approval benchmark — baseline

- Fixture version: `2026-10-20.1`

## Headline

| Metric | Value |
| --- | --- |
| Scenarios passed | 61/61 |
| ELIGIBLE_AUTO transfers | 43 |
| Auto-settled correctly | 43 |
| True AUTO rate | 100.0% |
| False manual (eligible not auto) | 0 |
| MUST_REVIEW kept manual | 18/18 |
| MUST_REJECT not settled | 7/7 |
| False AUTO | 0 |
| Wrong-payer attribution | 0 |
| Post-deadline transfer AUTO | 0 |
| Buyers not quoted (n/a transfers) | 0 |
| Quote blocked after original 15-min expiry | 0 |
| Quoted uplift > 1,500 toman | 0 |
| Duplicate held amount on one card | 0 |
| Duplicate settlement / SMS / receipt | 0 / 0 / 0 |
| Unbalanced ledger entries / oversold stock | 0 / 0 |
| Admin decisions HTTP 500 / domain 409 | 0 / 4 |
| Worker job failures / still failing after retry | 0 / 0 |

## By scenario group

| Group | Scenarios passed | Eligible | AUTO ok | False manual | Must review ok | False AUTO | Wrong payer | Post-deadline AUTO | Checks failed |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| quote | 11/11 | 1 | 1 | 0 | 0/0 | 0 | 0 | 0 | 0/23 |
| eligible | 17/17 | 33 | 33 | 0 | 0/0 | 0 | 0 | 0 | 0/1 |
| ambiguous | 13/13 | 0 | 0 | 0 | 14/14 | 0 | 0 | 0 | 0/0 |
| fraud | 10/10 | 4 | 4 | 0 | 3/3 | 0 | 0 | 0 | 0/0 |
| decision | 7/7 | 2 | 2 | 0 | 1/1 | 0 | 0 | 0 | 0/13 |
| scale | 3/3 | 3 | 3 | 0 | 0/0 | 0 | 0 | 0 | 0/0 |

## SMS processing cost (sms.process, per message)

n=67, statements p50/p95 = 46.0/51.0, wall ms p50/p95 = 44.75/58.86

## Scenarios

| ID | Title | Result | Details |
| --- | --- | --- | --- |
| Q01 | one order, wide policy | PASS | cap ok (within cap) |
| Q02 | 4 overlapping orders on one card | PASS | distinct ok (4/4 distinct)<br>cap ok (within cap)<br>all_quoted ok (all quoted) |
| Q03 | 10 overlapping orders on one card | PASS | distinct ok (10/10 distinct)<br>cap ok (within cap)<br>all_quoted ok (all quoted) |
| Q04 | existing +5/+5/+15 policy: 3 amounts, 5 overlapping orders | PASS | distinct ok (3/3 distinct)<br>cap ok (within cap)<br>quoted_count ok (3 quoted (expected 3)) |
| Q05 | different base prices and a top-up share one card | PASS | distinct ok (4/4 distinct)<br>cap ok (within cap)<br>all_quoted ok (all quoted) |
| Q06 | Admin-selected smaller cap (+50 toman) | PASS | distinct ok (6/6 distinct)<br>max_uplift ok (<= 500 rial)<br>all_quoted ok (all quoted) |
| Q07 | policy above the 1,500-toman hard cap | PASS | cap ok (within cap) |
| Q08 | worker stopped: amount reusable exactly at 15:00 | PASS | unavailable ok (unavailable)<br>same_as ok (same amount reused) |
| Q09 | timely receipt does not extend ownership past 15:00 | PASS | same_as ok (same amount reused) |
| Q10 | paid order keeps its amount until its own deadline | PASS | pay-X: expected AUTO:X, got AUTO:X<br>unavailable ok (unavailable)<br>same_as ok (same amount reused) |
| Q11 | late-claim hour does not extend ownership | PASS | same_as ok (same amount reused) |
| H01 | receipt before SMS | PASS | pay-X: expected AUTO:X, got AUTO:X |
| H02 | SMS before receipt | PASS | pay-X: expected AUTO:X, got AUTO:X |
| H03 | partial wallet funding | PASS | pay-X: expected AUTO:X, got AUTO:X |
| H04 | wallet top-up | PASS | pay-T: expected AUTO:T, got AUTO:T |
| H05 | timely transfer, SMS arrives after deadline within grace | PASS | pay-X: expected AUTO:X, got AUTO:X |
| H06 | late SMS for timely transfer after the amount was reused | PASS | pay-X: expected AUTO:X, got AUTO:X<br>pay-Y: expected AUTO:Y, got AUTO:Y |
| H07 | repeat sale, same amount next day (prior AUTO with SMS) | PASS | pay-X: expected AUTO:X, got AUTO:X<br>pay-Y: expected AUTO:Y, got AUTO:Y |
| H08 | repeat sale after a prior manual acceptance without SMS | PASS | pay-Y: expected AUTO:Y, got AUTO:Y<br>decision ok (ok) |
| H09 | prior holder abandoned without opening the payment page | PASS | pay-Y: expected AUTO:Y, got AUTO:Y |
| H10 | prior holder cancelled more than 24 h earlier | PASS | pay-Y: expected AUTO:Y, got AUTO:Y |
| H11 | prior holder with receipt and pending review >24 h earlier | PASS | pay-Y: expected AUTO:Y, got AUTO:Y |
| H12 | 4 overlapping buyers all pay | PASS | pay-A: expected AUTO:A, got AUTO:A<br>pay-B: expected AUTO:B, got AUTO:B<br>pay-C: expected AUTO:C, got AUTO:C<br>pay-D: expected AUTO:D, got AUTO:D |
| H13 | 10 overlapping buyers all pay | PASS | pay-N0: expected AUTO:N0, got AUTO:N0<br>pay-N1: expected AUTO:N1, got AUTO:N1<br>pay-N2: expected AUTO:N2, got AUTO:N2<br>pay-N3: expected AUTO:N3, got AUTO:N3<br>pay-N4: expected AUTO:N4, got AUTO:N4<br>pay-N5: expected AUTO:N5, got AUTO:N5<br>pay-N6: expected AUTO:N6, got AUTO:N6<br>pay-N7: expected AUTO:N7, got AUTO:N7<br>pay-N8: expected AUTO:N8, got AUTO:N8<br>pay-N9: expected AUTO:N9, got AUTO:N9 |
| H14 | deadline minute proven by SMS arriving before the deadline | PASS | pay-X: expected AUTO:X, got AUTO:X |
| H15 | fast payer in the minute after creation | PASS | pay-X: expected AUTO:X, got AUTO:X |
| H16 | two cards on SIM 1 and SIM 2 | PASS | pay-X: expected AUTO:X, got AUTO:X<br>pay-Y: expected AUTO:Y, got AUTO:Y |
| H17 | existing +5/+5/+15 policy: repeat sale next day | PASS | pay-X: expected AUTO:X, got AUTO:X<br>pay-Y: expected AUTO:Y, got AUTO:Y |
| T01 | transfer in the creation minute (bank minute starts before) | PASS | pay-X: expected REVIEW, got REVIEW ['ATTEMPT_EXPIRED', 'BANK_TIME_AT_CREATION'] |
| T02 | unrelated pre-order transfer, SMS after creation (10:00:10/41) | PASS | stranger: expected REVIEW, got REVIEW ['ATTEMPT_EXPIRED', 'BANK_TIME_AT_CREATION'] |
| T03 | deadline minute, SMS after the deadline | PASS | pay-X: expected REVIEW, got REVIEW ['ATTEMPT_EXPIRED', 'BANK_TIME_AT_DEADLINE'] |
| T04 | transfer 15 s after deadline in the deadline minute | PASS | late: expected REVIEW, got REVIEW ['ATTEMPT_EXPIRED', 'BANK_TIME_AT_DEADLINE'] |
| T05 | transfer a minute after deadline with an earlier receipt | PASS | late: expected REVIEW, got REVIEW ['BANK_TIME_OUTSIDE_WINDOW'] |
| T06 | SMS after the SMS grace | PASS | pay-X: expected REVIEW, got REVIEW ['ATTEMPT_EXPIRED', 'SMS_LATE'] |
| T07 | reuse at deadline: bank minute spans old and new owner | PASS | pay-Y: expected REVIEW, got REVIEW ['MULTIPLE_CANDIDATES'] |
| T08 | Ali pays late, Reza holds the number with a fake receipt | PASS | ali-late: expected REVIEW, got REVIEW ['PRIOR_HOLDER_MAY_HAVE_PAID'] |
| T09 | Ali pays late and Reza pays genuinely (indistinguishable) | PASS | ali-late: expected REVIEW, got REVIEW ['PRIOR_HOLDER_MAY_HAVE_PAID']<br>pay-Reza: expected REVIEW, got REVIEW ['PRIOR_HOLDER_MAY_HAVE_PAID'] |
| T10 | Ali pays 2 h after deadline (no claim), Reza fake receipt | PASS | ali-late: expected REVIEW, got REVIEW ['PRIOR_HOLDER_MAY_HAVE_PAID'] |
| T11 | Ali files a late claim, then pays into Reza's window | PASS | ali-late: expected REVIEW, got REVIEW ['PRIOR_HOLDER_MAY_HAVE_PAID'] |
| T12 | SMS device offline | PASS | pay-X: expected REVIEW, got REVIEW ['ATTEMPT_EXPIRED', 'DEVICE_OFFLINE'] |
| T13 | reused amount: prior unpaid holder saw it 3 h earlier | PASS | pay-Y: expected REVIEW, got REVIEW ['PRIOR_HOLDER_MAY_HAVE_PAID'] |
| F01 | reused receipt bytes on a second buyer (receipt first) | PASS | pay-X: expected AUTO:X, got AUTO:X<br>pay-Y: expected REVIEW, got REVIEW ['ATTEMPT_EXPIRED', 'RECEIPT_REUSED'] |
| F02 | reused receipt bytes on a second buyer (SMS first) | PASS | pay-X: expected AUTO:X, got AUTO:X<br>pay-Y: expected REVIEW, got REVIEW ['ATTEMPT_EXPIRED', 'RECEIPT_REUSED'] |
| F03 | replayed SMS (same gateway message) | PASS | pay-X: expected AUTO:X, got AUTO:X<br>replay: expected REJECT, got DEDUPLICATED |
| F04 | duplicate SMS body with a new message id | PASS | pay-X: expected AUTO:X, got AUTO:X<br>dup: expected REJECT, got UNMATCHED ['NO_CANDIDATE'] |
| F05 | unmapped bank account | PASS | pay-X: expected REJECT, got UNMATCHED ['DESTINATION_AMBIGUOUS', 'NO_CANDIDATE'] |
| F06 | unmapped SIM slot | PASS | pay-X: expected REJECT, got UNMATCHED ['DESTINATION_AMBIGUOUS', 'NO_CANDIDATE'] |
| F07 | debit (withdrawal) message | PASS | pay-X: expected REJECT, got UNMATCHED ['DESTINATION_AMBIGUOUS', 'NO_CANDIDATE', 'UNSUPPORTED_SMS_FORMAT'] |
| F08 | sender not on the allow-list | PASS | pay-X: expected REJECT, got RETAINED ['SENDER_OR_BANK_OFF'] |
| F09 | test sender (shadow namespace) | PASS | pay-X: expected REJECT, got WOULD_REVIEW ['ATTEMPT_EXPIRED'] |
| F10 | wrong amount (10 rial short) | PASS | pay-X: expected REVIEW, got REVIEW ['AMOUNT_MISMATCH', 'NO_CANDIDATE'] |
| A01 | manual accept of a review holding reused receipt bytes | PASS | pay-X: expected AUTO:X, got AUTO:X<br>decision ok (conflict:receipt_already_used) |
| A02 | two admins accept the same review at once | PASS | race_single_winner ok (conflict:already_decided, ok)<br>settlements ok (1 settlement(s)) |
| A03 | finite stock sold to another buyer after expiry | PASS | pay-Z: expected AUTO:Z, got AUTO:Z<br>decision ok (conflict:plan_sold_out)<br>settlements ok (0 settlement(s)) |
| A04 | stock disabled: late manual acceptance succeeds | PASS | decision ok (ok)<br>settlements ok (1 settlement(s)) |
| A05 | no SMS: independently verified manual acceptance | PASS | decision ok (ok)<br>settlements ok (1 settlement(s)) |
| A06 | second decision after another admin already decided | PASS | decision ok (ok)<br>decision ok (conflict:already_decided) |
| A07 | consumed SMS linked to an old review must not trap the admin | PASS | pay-Y: expected REVIEW, got MANUAL:Y ['PRIOR_HOLDER_MAY_HAVE_PAID']<br>decision ok (ok)<br>decision ok (ok) |
| S01 | fresh payment after 0 historical sales on the card | PASS | pay-X: expected AUTO:X, got AUTO:X |
| S02 | fresh payment after 50 historical sales on the card | PASS | pay-X: expected AUTO:X, got AUTO:X |
| S03 | fresh payment after 150 historical sales on the card | PASS | pay-X: expected AUTO:X, got AUTO:X |
