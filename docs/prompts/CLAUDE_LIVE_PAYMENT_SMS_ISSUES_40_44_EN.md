# FLEXVPN — Complete Live Payment, SMS Gateway, Bank Matching & Admin Reliability Fix

> **SUPERSEDED FOR IMPLEMENTATION:** The final authoritative prompt is [CLAUDE_FINAL_PAYMENT_SMS_STOCK_GATEWAY_20261021.txt](CLAUDE_FINAL_PAYMENT_SMS_STOCK_GATEWAY_20261021.txt), using the stock app's FIXED Ping interval, truthful server-observed connectivity and owner-approved unmatched CASH-wallet reconciliation. This Markdown file is retained for historical context. The final TXT uses only the stock Android SMS Gateway's FIXED Ping interval and server-side inferred connection status.


> **Persistent GitHub index for new conversations:** [Issue #46](https://github.com/azumirax/flexvpn./issues/46); **documentation-only Draft PR:** [#45](https://github.com/azumirax/flexvpn./pull/45).
>

> **Owner-requested implementation prompt. Documentation only until separate implementation approval.**
>
> Repository: **azumirax/flexvpn.** (the trailing dot is part of the name).
>
> Issue scope: **#40, #41, #42, #43, #44**.
>
> Read the permanent Persian continuation handoff at **docs/LIVE_PAYMENT_SMS_ISSUES_40_44_HANDOFF.fa.md** before beginning. Follow the latest owner decisions in the issues.

## ROLE

Act as a senior software architect and production-grade engineer specializing in Python, FastAPI, PostgreSQL, Redis, aiogram, Telegram bots, Next.js, financial transaction processing, asynchronous workers and security.

Thoroughly investigate and resolve the real-world payment and SMS integration issues in the existing FlexVPN project.

- **Issue #40:** Valid incoming bank SMS is blocked from automatic settlement because of heartbeat warnings, Ping delays or low battery.
- **Issue #41:** Unrelated bank deposits are attached to invoices; exact deposit-to-invoice attribution must be structurally corrected.
- **Issue #42:** Checkout selects bank-card destinations without considering valid SMS processing routes.
- **Issue #43:** Archived card and SMS mapping states are confusing and need explicit, safe restoration controls.
- **Issue #44:** SMS phone connectivity requires an observable, refreshable Admin dashboard and consolidated, editable Telegram outage notifications.

The fixes interact. Implement one coherent design, not local patches that break other functionality. Maximize automatic handling of eligible deposits and minimize unnecessary manual intervention, while retaining all unrelated financial, customer, security, and audit controls.

---

# 1. MANDATORY PREPARATION

Before changing source:

1. Read AGENTS.md in full.
2. Read FLEXVPN_SPEC.md, especially payment sections and §4.3.
3. Read docs/REQUIREMENTS_TRACEABILITY.md and docs/IMPLEMENTATION_STATUS.md.
4. Read docs/LIVE_BUGFIX_BACKLOG.fa.md and docs/LIVE_PAYMENT_AUTO_MATCH_AND_ADMIN_CRUD_MASTER_PLAN.md.
5. Read all five Issues #40–#44, including their latest additions and owner decisions.
6. Read docs/payment-auto-approval-benchmark/README.md, the 61-scenario benchmark and its baseline/after reports, harness, oracle and scenario tables.
7. Review Git status, latest main, any open work/PRs, commits and the actual selected integration base.
8. Determine which earlier fixes are already present locally, merged or deployed; verify instead of guessing. Historical docs refer to fix/live-payment-auto-approval; the historical branch name may no longer exist. Current default-branch files already contain some of the implementations described there.
9. Inspect actual domain models, migrations, worker/outbox and API/UI code before proposing changes.
10. Document affected paths, existing behavior, compatibility constraints, migrations and a focused regression test plan.

Never overwrite functioning earlier fixes, revert unrelated changes or duplicate existing models. Use only synthetic fixtures and sanitized screenshots/records. Do not put real bank numbers, account aliases, raw private SMS, card data, webhook secrets or receipts into Git.

**Owner workflow:** First report the technical plan in Persian and obtain explicit approval to code, consistent with AGENTS.md. Approval to write/save this prompt is not authorization to implement, merge or deploy.

---

# 2. ISSUE #40 — AUTOMATIC PAYMENT VERIFICATION INDEPENDENT OF PHONE HEARTBEAT WARNINGS

## 2.1 Verified incident

An authorized Android phone received a genuine bank SMS and forwarded it to the backend within seconds:

- One event reached the server approximately 7 seconds after receipt on the phone.
- Another independent event reached the server approximately 5 seconds after receipt.
- Read-only server query showed ping_status=warn and ping_age_sec=135.
- Admin displayed operational STALE. A matching 4,010-toman payment was sent to manual review with DEVICE_OFFLINE, even though the matching credit SMS arrived and its bank parser was in AUTO mode.

Inspect backend/src/flexvpn/payment_matching.py (device_health, refresh_health, evaluate, reevaluate_attempt), backend/src/flexvpn/sms_gateway.py and the actual effective-mode code. Currently non-pass heartbeat health is coupled to settlement eligibility.

## 2.2 Required behavior

Receiving a valid authenticated sms:received event from an authorized SMS Gateway device proves the configured transport successfully delivered **that event at that time**. Therefore, none of the following conditions **by itself** may block financial evaluation or cause manual review of that successfully received event:

- High Ping latency.
- An old/stale/missing recent heartbeat.
- ping_status=warn.
- Battery under 25% or even under 10%.
- Temporary networking interruptions.
- STALE/OFFLINE operational labels derived only from missing heartbeat data.

Separate **OperationalDeviceHealth** (dashboard, last heartbeat, battery warning, observability, connectivity incidents) from **PaymentEvidenceEligibility** (payment authorization, evidence and matching).

This separation must apply consistently in evaluate, reevaluate_attempt, maintenance/refresh_health, notification decisions and Admin effective-mode representation. Prevent transient warnings from creating a premature review that blocks an otherwise qualifying auto-settlement.

## 2.3 Preserve actual financial eligibility checks

A received HTTP event or signed gateway webhook alone does **not** establish the payer's identity or the bank's authenticity. Auto-settlement still requires the existing authorized verification model:

- Valid gateway authentication/HMAC and anti-replay, supported timestamp/skew and genuine event identity.
- Correct enabled, authorized, non-revoked device and mapping.
- Correct device/SIM/bank/account and exact destination.
- Real approved bank sender, production AUTO parser, non-suspended/version-valid parser; no TEST or SHADOW settlement.
- Successfully parsed genuine CREDIT (not debit, balance, OTP, purchase or unsupported SMS).
- Exact integer-rial payable amount.
- Eligible invoice/attempt and applicable transaction-time rules.
- Required timely receipt, unconsumed evidence, exact financial candidate and applicable one-time verification constraints.
- No unauthorized or duplicate settlement, idempotent worker execution, atomic ledger/stock/wallet/fulfillment.
- Disabled/revoked devices, invalid signatures, invalid senders and ambiguous destination mapping must not become eligible.

If no actual authenticated bank-credit SMS arrives, never invent it from a Ping, receipt screenshot or customer claim. Do not retroactively mutate finalized historical payments.

## 2.4 Acceptance examples

- Valid exact deposit + timely receipt + all financial conditions satisfied + warn battery/Ping: **AUTO**.
- Same case, old Ping or inferred OFFLINE from heartbeat: **AUTO** for already authenticated received evidence.
- Correctly signed SMS from an administratively disabled/unauthorized device: **NOT AUTO**.
- Invalid HMAC, test sender, ambiguous mapping, consumed SMS/receipt: **NOT AUTO**.
- No incoming bank credit event: **NOT AUTO**.

---

# 3. ISSUE #41 — EXACT DEPOSIT-TO-INVOICE ATTRIBUTION

This is the central financial matching problem.

## 3.1 Fundamental rule

A bank deposit must not be linked as payment evidence to an unrelated invoice just because its destination and time overlap.

Observed production example: an invoice expected **4,010 toman**, but an independent **210,000-toman** deposit on the same bank destination appeared as related, selectable invoice SMS evidence. The likely source is the amount-agnostic _related fallback in payment_matching.py and ensuing ReviewSmsEvidence insertion.

Eliminate financially authoritative cross-amount fallback linking. Inspect all consumers of result.candidate_ids, _related, _claimants, ensure_review, ReviewSmsEvidence, read_review, _selectable/_selectable_ids, manual decide, and Telegram/Admin rendering. Avoid a cosmetic-only solution that hides the SMS but leaves it selectable.

## 3.2 Classification

Re-use existing domain primitives where feasible, with these logical outcomes:

- **EXACT_CANDIDATE:** exact same bank destination/account and integer-rial amount, a qualifying invoice/attempt with relevant transaction window, plus applicable eligibility checks. This is a candidate, not automatic proof of settlement.
- **AMBIGUOUS:** genuinely unresolved financial attribution where more than one plausible same-amount candidate or essential time/mapping evidence prevents a confident assignment. Different-amount invoices are not ambiguous candidates merely because they are open.
- **UNMATCHED:** no qualifying exact-amount, same-destination attempt existed at the relevant transaction time, or a different-amount/unrelated personal deposit arrived.
- **SETTLED:** one authenticated bank credit has been atomically consumed for exactly one successful financial settlement.

Keep processing outcomes distinct from parser mode and review decision status.

## 3.3 Mandatory multi-payment example

On the SAME correctly mapped bank card, suppose currently eligible invoices are:

- Customer A: **10,010 toman**.
- Customer B: **5,020 toman**.
- Customer C: **80,015 toman**.

And independent incoming bank credits appear, in any order:

| Incoming credit | Required outcome |
| --- | --- |
| 100,020 toman | UNMATCHED |
| 4,010 toman | UNMATCHED |
| 5,020 toman | Candidate for customer B |
| 80,015 toman | Candidate for customer C |
| 10,010 toman | Candidate for customer A |

Process each SMS independently; parse correct destination, SIM, exact amount and applicable transaction window. Matching invoices A/B/C should settle automatically **only when all required evidence and policy checks pass**. Neither unrelated credit can attach to A/B/C. Processing order must not change who owns each independent credit. Different-amount deposits never compete with each other.

## 3.4 Dedicated unmatched-deposits Admin page

Implement a genuine, RBAC-protected, usable Admin section:

**«واریزهای بدون سفارش همخوان»**

This is for bank deposits with no customer invoice candidate. Each record is durable, independent, not consumed, auditable, and does not automatically credit anyone's wallet.

Display useful fields:

- Bank, masked destination/card/account.
- Exact parsed amount in toman and stored integer-rial amount.
- Bank transaction time if supported; authoritative ingest time.
- Device/SIM identification and processing outcome.
- Explanation why no candidate existed.
- Evidence-consumption state.
- Safe authorized administrative reconciliation controls, where an existing audited mechanism is appropriate.

Provide pagination, sane filtering (date, bank/card, amount, status) and protected details. No real private bank information in notifications or general logs.

Unmatched events must **never** be added to a different-amount invoice's selectable SMS evidence. Retain historic consumed evidence without destructive backfills. Respect immutable accounting and review history. Avoid unsolicited customer notification, spamming admins and automatically crediting customer wallets.

## 3.5 Latest owner-requested repeated-amount allocation

Preserve the **absolute maximum 1,500-toman matching uplift** over the genuine plan amount, with exact integer-rial arithmetic and admin-configured uplift increments. No hardcoded three-customer limit.

An exact amount has one exclusive reservation on a destination during the attempt's **original 15-minute payment window**. The amount becomes reusable **at** its deadline. Do not extend ownership because of receipt, SMS grace, late claim, or worker delay.

For a repeated exact amount on the same destination, the owner's latest requested precedence is:

1. Find the **latest/newest qualifying invoice/payment attempt** assigned that exact amount.
2. Require the latest customer's **required receipt submitted within that attempt's own original payment window**.
3. Verify a real bank CREDIT with identical destination and exact amount, and apply the remaining applicable financial processing conditions.
4. Prioritize that newest qualifying attempted invoice in attribution rather than indefinitely favoring previously expired attempts.
5. Do not keep expired historical holders permanently blocking subsequent purchases.
6. Consume each SMS and each receipt at most once; do not settle duplicate invoices or alter historical settled invoices.

Retain original 15-minute amount ownership and the owner's requested precedence in the design and tests. Keep the actual timestamp/eligibility behavior explicit; do not falsify bank timestamp precision or retroactively create an invoice before it existed.

## 3.6 Timestamp, order and duplicate handling

Support:

- SMS before receipt and receipt before SMS.
- Delayed SMS for a genuine in-window transfer.
- Invoice creation exactly inside a bank-minute timestamp interval.
- Deadline boundaries and actual post-deadline transfers.
- Bank clocks with minute precision; never infer fictitious seconds.
- Same amount from separate actual transfers at different times.
- Invoice created after an independently proven earlier deposit: do not match retroactively.
- Reused amounts and historical paid/expired attempts.
- Duplicate gateway event/message fingerprint and SMS body.
- Identical receipt files/reused hashes.
- Worker restarts, concurrent events, multi-admin races.

The underlying matching result, review, invoice and ledger must remain consistent.

## 3.7 Review and Admin evidence safety

Inspect:

- backend/src/flexvpn/payment_matching.py
- backend/src/flexvpn/payment_review.py
- backend/src/flexvpn/payment_settlement.py
- backend/src/flexvpn/telegram_bot/admin_quick.py
- backend/src/flexvpn/telegram_bot/routers/admin_quick.py
- Admin payment review and SMS processing screens.

Only correctly attributed credit evidence should be selectable as ordinary invoice proof. Different-amount credits can be shown in a separate read-only diagnostic section if useful, never inside financially authoritative linked-evidence selection for that invoice.

Preserve guarded RBAC/Admin decision workflows, audit, single-use evidence, immutable ledger and historical receipts.

---

# 4. ISSUE #42 — SMS-AWARE BANK DESTINATION SELECTION

Current quote_attempt selects bank cards by active/payment_eligible/kind, active bank and priority/id. In SMS_ASSISTED mode it may choose a card without a functioning configured SMS verification route even when another card is configured.

## 4.1 Create configuration readiness evaluation

Inspect existing mapping, parser, bank destination and policy APIs. Prefer correctly configured SMS-capable destinations for NEW payment attempts.

A destination is financially SMS-configured only when:

- Bank/destination active and payment eligible.
- Correct card kind/account identity.
- A valid enabled authorized device/SIM/account mapping exists.
- Real bank sender and parser are correctly configured in production mode.
- No conflicting mapping or parser state breaks attribution.
- A suitable unique amount is available under current policy.

**Do not disqualify based only on low battery, warn Ping or heartbeat staleness.** Keep observed transport health separately visible.

## 4.2 Ordering and fallback

1. Build valid new-payment destinations.
2. Prioritize those with a legitimate SMS verification route.
3. Preserve administrator priority among destinations of the same readiness.
4. Attempt safe unique amount allocation.
5. If the preferred destination is full, try the next valid alternative.
6. If none can be offered in SMS_ASSISTED, show an explicitly approved, understandable unavailable or manual-path UI; do not silently change global verification mode or mispromise AUTO.

Existing attempts keep their quoted destination and amount. A configuration change applies only to future quote creation.

## 4.3 Admin readiness display

Show masked bank card, active/archive, payment_eligible, priority, mapped device/SIM, parser readiness, last operational observation and whether SMS auto-verification is configured. Distinguish multiple cards of one bank. Provide direct, authorized remediation controls and actionable Persian messages.

No requirement to connect an additional phone; preserve the current owner-selected phone/mappings.

---

# 5. ISSUE #43 — SAFE ARCHIVED BANK CARD RESTORATION

Preserve the independence of:

- BankDestination.is_active.
- BankDestination.payment_eligible.
- SmsDestinationMapping.enabled.

An enabled SMS mapping to an archived bank destination must **not** silently restore or reactivate that bank card.

Admin must clearly display both states independently and allow explicit navigation to the exact card. Add a guarded Persian workflow:

**«بازیابی کارت برای پرداخت‌های جدید»**

Authorized administrators explicitly review and set:

- Card active state.
- Eligible for new payment state.
- Priority.
- SMS mapping readiness.

Confirm before saving. Identify the exact card by masked last-four digits, not just a bank name or ambiguous creation date.

Do not change other bank cards, mappings, existing customer attempts, historic financial evidence or ledger. Preserve RBAC, CSRF/Origin, audit and concurrent-edit safety.

---

# 6. ISSUE #44 — OBSERVABLE AND REFRESHABLE PHONE PING IN ADMIN

For every registered SMS Gateway device display:

- Device name and enabled state.
- Operational connection status, clearly indicating observed vs inferred.
- Last authenticated Ping timestamp and Ping age.
- Latest ping_status (pass/warn/fail).
- Last authenticated gateway contact.
- Last authenticated incoming SMS.
- Secure diagnostic health-check summary if actually provided and stored.
- SIM/account/destination mapping and financial auto-verification configuration.
- Last actual dashboard data refresh time.

Add a working **«تازه‌سازی وضعیت اتصال»** button which fetches a new authenticated server-side snapshot (not just a client timestamp) and shows loading/error/success. Correctly localize displayed time while storing authoritative UTC instants.

Inspect the installed upstream SMS Gateway contract before claiming support for an on-demand phone Ping. If upstream cannot securely accept a remote Ping command, **refresh means reload latest observed server data only**. Do not invent an active Ping endpoint. If supported, add a distinct explicit active test with appropriate authentication.

Battery warnings, missing recent heartbeats and confirmed/inferred disconnections must not all be misrepresented as the same event.

---

# 7. ISSUE #44 — ONE EDITABLE TELEGRAM MESSAGE PER CONNECTION INCIDENT

## 7.1 Problem

Current refresh_health emits separate sms.device_unhealthy and sms.device_recovered notifications whenever the device toggles unhealthy/healthy, leading to spam.

## 7.2 Owner-approved incident rule

For each device, create **one active connectivity incident**:

- First confirmed connection problem: **one new notification message per permitted admin recipient**.
- Reconnect, disconnect and reconnect repeatedly in the same incident: **edit the same Telegram message**, rather than send new notices.
- After **60 minutes of continuous demonstrated healthy connectivity**, close that incident.
- Any fresh interruption **after the completed uninterrupted 60-minute healthy period** begins a **new incident and new message**.
- 59 minutes healthy then interrupted: keep editing the previous incident message.
- Low battery/warn only, without actual evidence of a connection interruption: show diagnostic in Admin, **not a misleading "phone disconnected" spam notice**.

Do not mistake absence of new telemetry for positive proof of an hour online.

## 7.3 Content and exact timestamps

Message example (Persian style):

**وضعیت اتصال گوشی رضا**

وضعیت فعلی: متصل

آخرین قطعی: ۱۴:۰۲:۱۳

آخرین اتصال: ۱۴:۰۳:۱۸

تعداد قطعی‌های این دوره: ۲

آخرین به‌روزرسانی: ۱۴:۰۳:۱۸

Display hour:minute:second with a clear selected timezone and device identity. Record all transitions durably; compact message text is sufficient. Never expose bank numbers, sensitive SMS, gateway signing secrets or unrelated customer data.

## 7.4 Durable implementation

Inspect payment_matching.refresh_health, notifications.py, telegram_delivery.py, chat_retention.py, models.py, existing outbox and any NotificationDelivery.telegram_message_id support.

Reuse existing reliable delivery as far as possible. Implement incident ID, device ID, opened/closed timestamps, healthy_since, last transitions, connectivity-change count, revision and per-recipient Telegram chat/message identifiers.

Use actual Telegram message editing (e.g., editMessageText) on existing message IDs. Handle:

- Multiple admins (one notice copy per authorized recipient).
- Multiple phones (independent incidents).
- Worker/process restart.
- Out-of-order events and duplicated transitions.
- Concurrent updates and stale revision fencing.
- Telegram FloodWait, edit timeout and "message not modified".
- Deleted or uneditable original message.
- Uncertain initial send acknowledgment.
- Authorization and recipient changes.
- Chat retention: do not delete an active incident's only status notice.
- Bounded edits, retry/backoff and rate limiting; avoid replacement spam.

Do not hold a database lock over a Telegram API request.

## 7.5 Acceptance timeline

- 10 disconnect/reconnect events within five minutes → at most one initial message per admin, then edits.
- Device reconnects for 59 minutes and drops → edit same message.
- Device demonstrates 60 uninterrupted healthy minutes and drops → create a new incident/message.
- Low battery warning while authenticated SMS successfully forwards → Admin diagnostic; no repeated false disconnection notifications.
- Restart or delayed worker should not overwrite a newer message state.

---

# 8. CROSS-FEATURE INVARIANTS

Keep all five fixes consistent:

- Operational health never conflates with authenticated payment evidence.
- An appropriately configured SMS destination remains quote-eligible despite noncritical phone telemetry.
- A different-amount bank credit never attaches to another invoice.
- Unmatched credits stay in independent Admin records, not customer wallets.
- Restoring a destination cannot silently restore/unrestore mappings.
- Repeated connection changes update one device-incident notification, not a stream of new messages.
- No customer order is treated as paid without the applicable valid bank and receipt evidence.
- Preserve exact rial/toman units; payment base vs uplift; <=1,500-toman max uplift; 15-minute exact hold; parser/version/authorization; RBAC; CSRF; single-use SMS and receipts; atomically balanced ledger; wallet/inventory/fulfillment; idempotency and audit.

Do not backfill real financial data automatically or settle historic unresolved payments merely because matcher code changes.

---

# 9. REGRESSION AND BENCHMARK MATRIX

**Use the repository's existing original 61-scenario synthetic benchmark and independent oracle; never delete, silently relabel or falsify historic test results.** Record current branch/version and its measured baseline, then the new version's results under comparable fixtures. Document any changed owner policy outcome explicitly as a versioned change, not a hidden oracle rewrite.

### A. Heartbeat independent financial processing
Valid signed credit events with fresh pass, recent warn, old Ping, stale Ping, missing heartbeat, battery <25% and battery <10%, operational OFFLINE inferred from old Ping; valid payment settles where all other conditions hold. Disabled/revoked device, invalid HMAC, unauthorized SIM, shadow/test sender, invalid parser, duplicate SMS, reused receipt never settle improperly.

### B. Exact attribution
The A=10,010/B=5,020/C=80,015 invoice fixture with incoming 100,020/4,010/5,020/80,015/10,010, in different arrival orders. Only the three exact credits get qualifying candidates, other two remain UNMATCHED. Also no-invoice deposits, multi-card/SIM, overlapping different invoices, same amount reuse, latest qualified invoice with timely receipt, minute-boundary evidence, pre-order deposits, late SMS, duplicate receipts/messages, distinct same-amount actual transfers and concurrency.

### C. Destination selection
Several banks/cards with different priorities, valid/invalid SMS mapping, parser readiness, battery/warn Ping, amount exhaustion, fallback, archived destination, newly restored card and immutable old quote.

### D. Incident notification
Ten flaps in five minutes; 59-minute and 60-minute healthy boundaries; multiple devices and admins; FloodWait/edit failures; restart, out-of-order edits, stale revisions, duplicate sends, retention, authorization changes and accurate timestamps.

### E. Admin UI
Live server-state refresh, protected status fields, explicit Ping-vs-refresh semantics, accurate last SMS/Ping timestamps, unmatched deposits page (filters/pagination), masked bank card identity, priority, SMS readiness and archived restoration, Persian RTL and responsive views.

**Record actual metrics**: correct AUTO approvals, unnecessary manual reviews, wrong invoice-to-SMS attachments, unmatched deposits, duplicate evidence use, ledger errors, incorrect settlements, worker/API errors, payment-match p50/p95, Telegram notices and edits per incident, database query counts and UI/typecheck outcomes.

Use substantive focused concurrency tests; do not run unnecessary 50–1000-user stress suites. Preserve original benchmark history unchanged and report any scenario that no longer meets the old oracle.

---

# 10. DEVELOPMENT WORKFLOW

### Stage A — Verified technical proposal (no coding yet)
Present in Persian the current source state, cause of each issue, concrete code changes by file/function, existing reusable components, compatibility/migration assessment, data-flow design, testing plan, truly blocking questions, and precise scope. **Stop for explicit owner authorization to implement.**

### Stage B — Implement after owner authorization
Create a clean reviewable source branch from a verified suitable base. Implement complete backend, Admin and bot changes, schema migration only when required. Run precise unit/integration/worker/concurrency tests and real Admin UI tests. Run the existing benchmark plus new scenarios. Run appropriate ruff, mypy, Python/pytest, TypeScript, ESLint and migrations up/down/check when affected. Do not claim tests passed without recorded runs. Prepare a coherent commit/PR under repository rules.

### Stage C — Evidence and Issue update
For Issues #40–#44, document changed code, test commands and outcomes, uncovered limitations, regression and benchmark results. State clearly local-only vs merged vs actually production verified. Update docs/IMPLEMENTATION_STATUS.md, relevant specifications and README/runbook as justified. Do not close issues until their intended verifiable acceptance gates pass.

### Stage D — Production release gate (separate authorization)
Prepare exact production commit, schema compatibility/rollback or safe forward-recovery plan, in-flight payment compatibility, phone/Telegram validation, small owner-controlled tests and monitoring. **No production mutation, deployment, migration, service restart, real-money test or historical payment settlement without explicit approval.**

---

# 11. FINISHED ACCEPTANCE CONTRACT

This project slice is complete only when:

1. A genuine authenticated bank CREDIT matching a qualifying invoice/receipt can auto-settle regardless of noncritical phone Ping and battery warnings.
2. Independent incoming deposits with different amounts never cause cross-invoice evidence association; multiple exact amounts match their correct eligible invoices in any delivery order.
3. Every bank credit without a matching invoice remains independent and visible in «واریزهای بدون سفارش همخوان».
4. The latest owner-requested amount-reuse/15-minute reservation rule is implemented consistently, with evidence consumed only once.
5. New checkout cards favor correctly SMS-configured destinations without excluding them merely for stale Ping or low battery.
6. Bank destination archive/restoration and SMS mapping state are clearly separate and safely manageable.
7. Admin shows the actual last known Ping/health/SMS and provides a working server-state refresh.
8. Frequent connectivity flaps edit a single Telegram incident message; after 60 demonstrated healthy minutes, a fresh outage gets a new notice.
9. Existing financial, authorization, accounting, history and service-delivery mechanisms remain intact; required tests and metrics are actually executed.

The owner-facing progress and final implementation report must be **in Persian**, distinguish source evidence from live observations, link actual commits/PRs and list all unverified steps. No mock-only UI or success claim without functional evidence.
