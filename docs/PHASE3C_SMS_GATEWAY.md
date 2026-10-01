# Phase 3-C: bank SMS, review and settlement

Scope: backend payment confirmation through a durable fulfillment intent. No provider
provisioning, Telegram delivery, customer login, polished UI or production deployment.
Base: `4c7240c7aca52bcf19c39458b54b484972ed6ea7`; migration `0009_sms_settlement`.

## Verified Android contract

Inspected official [android-sms-gateway v1.77.0](https://github.com/capcom6/android-sms-gateway/tree/v1.77.0),
latest stable release at initial verification on 2026-10-01 (published 2026-09-29), commit
`3b09cca4e368a125a4cca8baac6edf5543f3f305`. This is source verification and synthetic
contract testing, not a claim that an owner's phone or live bank has been tested.

Relevant official paths under `app/src/main/java/me/capcom/smsgateway/modules/webhooks/`:
`domain/WebHookEventDTO.kt`, `payload/SmsEventPayload.kt`,
`payload/MessageEventPayload.kt`, `plugins/PayloadSingingPlugin.kt`.
The spelling of `PayloadSingingPlugin` is upstream's. Health/app-start payloads and
`WebhooksSettings`/ping settings were also inspected in that checkout.

- POST `/webhooks/sms/{internal-device-uuid}` over HTTPS. Envelope contains `id`,
  `webhookId`, `deviceId`, `event`, `payload`. External `deviceId` must match the
  configured device; choosing a URL does not authenticate it.
- `sms:received`: `messageId`, `sender`, `message`, ISO-8601 offset `receivedAt`,
  optional `recipient`, optional one-based `simNumber`, and deprecated optional
  `phoneNumber`. Missing/ambiguous SIM cannot automatically resolve a destination.
- `system:ping`: `health.status` is `pass`, `warn` or `fail`, with health checks.
  `app:started`: `simCards`. Neither supplies a device event timestamp comparable
  to SMS `receivedAt`; store server arrival and signing time separately.
- `X-Timestamp` is Unix seconds. `X-Signature` is lowercase hex HMAC-SHA256 over
  **original UTF-8 body bytes followed immediately by ASCII timestamp**, no delimiter.
  Verification uses constant-time comparison before JSON interpretation, both past and
  future skew bounds, and a typed default 300-second tolerance. Duplicate JSON keys,
  unknown envelope fields, malformed/naive SMS timestamps and bodies over 32 KiB fail.
- Gateway queue retries with exponential delay (initial 5 seconds, default 15 retries,
  configurable). Each send attempt receives a fresh signature timestamp. SMS device
  receive time may legitimately be much older; it is never used as signing freshness.
- Upstream supports webhook event selection, not incoming sender/content filtering in
  the inspected stable emit path. Backend sender allowlists always apply. Batch or
  encrypted-message extensions are not supported by this explicitly bounded adapter.

Operator setup uses the existing authenticated configuration services in `sms_config.py`:
store a private signing key, save device, configure parser in SHADOW, configure production
and separate personal TEST sender aliases, map bank/account to destination/device/SIM,
validate shadow results, then explicitly activate AUTO. Use a random key of at least
32 UTF-8 bytes (maximum 512). The upstream default generated key is only 8 characters;
replace it through gateway `webhooks.signing_key` configuration before connecting.
Enable `ping.interval_seconds` (disabled upstream by default); 60 seconds is recommended.
Set the HTTPS reverse proxy's forwarded-header trust to only the actual proxy.
Never expose key files, account details or raw evidence through public storage/logs.

## Parsers and operational gates

Mellat v1 is exactly four normalized lines: `حساب{account}`, `واریز{amount}`,
`مانده{balance}`, `YY/MM/DD-HH:MM`. Its verified implicit unit is **rial**.
Configured aliases include `+9815560001` and `Bank Mellat`; they are configuration,
not hard-coded authentication. `05/07/08-19:23` means Jalali 1405/07/08 19:23 in
`Asia/Tehran`, equivalent to 2026-09-30 15:53 UTC.

Tejarat v1 is `*بانک تجارت*`, `حساب: {account}`, `واریز: {amount} ریال`,
`از طریق: {channel}`, `مانده: {balance} ریال`, `YYYY/MM/DD`, `HH:MM` on separate
lines. `TejaratBank` is a configurable alias. Verified channels are `همراه بانک` and
`شتاب`. 1405/07/08 22:59 becomes 2026-09-30 19:29 UTC. Both parsers ignore balance
for matching, normalize Persian/Arabic digits and letters, and fail conservatively on
invalid Jalali dates, units, money or structure. No reference exists in these observed
formats, so `bank_reference` stays null. Unverified debit/purchase/OTP/balance formats
remain UNKNOWN and never create credit; category definitions do not imply verified
parsers for those unrelated formats. Fixtures contain synthetic account details only.

All amounts use signed-64-bit integer rials, exact integer toman conversion, no floating
money. Parser output preserves original local bank time, UTC bank time, source unit,
parser key/version, sender and reason. Raw evidence remains unmodified and private.
A bounded literal structured CREDIT template supports safe additional formats and explicit
RIAL/TOMAN units; no arbitrary production regex. Unsupported formats require a versioned
parser. New/changed configurations start in SHADOW and require a separate activation.

OFF retains authenticated evidence without matching. SHADOW performs classification and
candidate analysis with WOULD_MATCH/WOULD_REVIEW/WOULD_REJECT, without financial effects.
AUTO additionally requires global SMS_ASSISTED mode, healthy device, unchanged verified
parser, unique mapping, exact amount, timely receipt, original-window bank time and safe
unconsumed evidence/reservation. TEST sender identity is an immutable separate namespace;
events retain its snapshot forever, use the bank parser, and never affect production
reviews, ledger, wallet, evidence claims or reservations. Protected SMS-result retrieval
is the backend shadow session; a synthetic production-like test context is exercised in
tests. No separate test amount allocator is needed or mixed into real reservations.

Health is ONLINE / STALE / OFFLINE / DISABLED. Defaults: stale at 300 seconds, offline
at 900 seconds; fail ping is offline and warn ping is stale. Only a new authenticated
heartbeat advances heartbeat health, not a duplicate or an ordinary SMS. Affected AUTO
is suspended immediately in matching; evidence and receipt reviews survive. One durable
outage intent per episode and one recovery intent prevent alert spam. Health API exposes
last heartbeat/SMS/app-start and destination/SIM/effective modes. Parser drift defaults
to at least 10 production samples in 3600 seconds and at least 60% UNKNOWN; it latches
AUTO suspension, audit and one incident alert. TEST results do not affect this rate.
Explicit authorized recovery is required; receiving one valid SMS does not reset it.

## Evidence, timing and decisions

Private raw file publication precedes evidence/outbox commit. Success (202) acknowledges
that transaction, not a financial decision. Device/event ID, device/message ID and a
normalized device/SIM/sender/body/device-time fingerprint deduplicate delivery. Conflicting
identity/content rejects. Duplicate storage publication may leave an unreferenced private
file under the existing FileService orphan contract; it never points acknowledged evidence
at a missing file. Referenced raw SMS, signing keys and receipts cannot be changed/deleted.

Default normal window is 900 seconds. A normal receipt **before** the deadline retains
its exact reservation for up to 900 additional seconds of SMS grace. Automatic settlement
in that grace requires the bank transfer time inside the original window and every other
AUTO gate. Boundary comparisons use server UTC time; deadline/grace end are exclusive.
With no timely receipt, normal upload and AUTO eligibility end at the original deadline,
even if a later SMS reports an earlier transfer. After grace, unresolved cases are manual.
Minute-only bank precision is used conservatively: a transfer stamped in the partial first
minute before attempt creation cannot AUTO. Historical exact-amount reuse remains manual
rather than guessing attribution from an SMS without a reliable bank transaction ID.

A separate `واریز خارج از زمان` claim is available for 3600 seconds after the original
deadline (typed policy default). One claim per attempt; multiple immutable receipt uploads;
no reservation reactivation. Finalized reviews close claim/receipt uploads; claim routing
metadata remains historical and the review decision is authoritative. `خرید جدید` immediately creates a distinct current-price
order and fresh bank attempt/amount even while the old claim is open. This explicit bank
purchase leaves wallet funds and old holds alone. Capacity exhaustion returns unavailability.
Past the late window, evidence remains and payment support must still be available.

Unmatched CREDIT evidence always persists. Related active/recent/receipt/late cases bypass
notification amount filtering; unrelated credits notify only within configured rial bounds
(default 1..1,000,000,000). An event gets one unresolved-credit intent. Noncredit and TEST
traffic do not generate unrelated-credit spam. Receipt review alerts and credit alerts
are distinct intents for their respective consumers.

One appropriately permitted financial admin is sufficient. Review exposes customer/order/
attempt/destination, amounts, receipt references/times, SMS interpretation and arrival/
bank times, late claim, reasons, actor and final decision. Protected receipt/raw-SMS
attachment routes return no-store content; raw SMS requires SMS read permission.
Actions: ACCEPT FOR ORDER, CREDIT ACTUAL AMOUNT TO CASH WALLET, REJECT / UNRELATED.
Acceptance requires the frozen exact bank amount; nonexact payments can be credited to
cash instead. Cash credit requires an admin-entered positive integer **TOMAN** amount,
converted exactly by ×10. Parsed SMS amount is context only; a conflict requires an
explicit override reason. Receipt plus independent admin verification can accept without
usable SMS. Later matching SMS attaches to that payment without a second financial effect.
Stale second-admin actions return the finalized review; callers refresh its current state.

## Accounting and durable work

`payment_settlement.py` is the shared automatic/manual settlement path. Under the existing
transaction and idempotency systems it records accepted payment/allocation, consumes frozen
cash/promotional holds, posts a balanced journal, marks order paid, accepts the attempt,
releases the exact reservation and inserts one `order.fulfillment_requested` outbox intent.
Full-wallet orders use the same finalization without fake bank evidence. Cash-wallet credit
instead debits the bank asset and credits only the purchaser's cash liability, leaves order
unpaid, and creates no allocation or promotional credit. Base service liability and matching
uplift liability have separate journal lines. Revenue/referral recognition belongs later.

A short PostgreSQL advisory transaction lock serializes payment/config/review operations,
then order/attempt and deterministic wallet locks revalidate state. READ COMMITTED is
required for current operational gates. No private-file/provider/network I/O occurs inside
financial settlement locks. PostgreSQL unique constraints, immutable financial history and
deferred coherence triggers backstop SMS/receipt single-use (including duplicate receipt
bytes), one review finalization, one allocation/order settlement, balanced posted entries,
correct source hold consumption and atomic fulfillment intent. Manual bank references are
unique per destination when present. Accepted payment state is separate from fulfillment;
a later provider failure cannot make it unpaid or repeat its journal.

Run the existing Celery worker **and beat**, or schedule `flexvpn.payment_operations`
periodically (configured beat interval 30 seconds). It scans health/expiry and processes
only `sms.process` / `payment.reevaluate` outbox records with existing leases/retries.
PostgreSQL is authoritative; Redis only wakes workers. Notification and fulfillment intents
remain pending for later Telegram/provider consumers. This phase neither delivers admin
messages nor provisions VPN services. Do not run a generic consumer that discards these
intents. Do not log task payloads containing evidence.

## Migration and validation

`0009_sms_settlement` adds SMS policy/device/parser/sender/mapping/evidence/processing,
review/evidence links, accepted payments, allocations, receipt/SMS consumption and order
settlements. It extends the previous guard functions without editing migrations 0001–0008.
Downgrade with accepted payments or settlements refuses to discard financial history.
Checkpoint downgrade/re-upgrade preserves preceding order/receipt/storage/audit records;
base round-trip is only for an empty disposable validation database.

Focused commands, from `backend`, with a dedicated PostgreSQL database ending `_test`:

```sh
uv run pytest -q tests/test_bank_parsers.py tests/test_sms_settlement.py tests/test_sms_migration.py
uv run pytest -q tests/test_payments.py tests/test_orders_wallet.py tests/test_admin_sessions.py
```

Canonical final validation: one full `uv run pytest -q`, then `uv run ruff check .`,
`uv run ruff format --check .`, `uv run mypy src`, Alembic heads/upgrade/check and guarded
empty-database round-trip, followed by the CI installed-wheel/readiness check outside the
checkout. Runtime verification uses native PostgreSQL 17.11 and Redis 8.0.2; no Docker,
frontend builds, real bank, Telegram or PasarGuard calls are needed for this scope.
