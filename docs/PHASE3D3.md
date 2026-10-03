# Phase 3-D.3 — gifts and beneficiaries

Base: `0aa8ce4b3e9101760e8633626813dd3b258e99ac` (merged D.2).
Branch: `feat/phase3-d3-gifts-beneficiaries`. Migration: `0012_gift_flows`.
Migrations 0001–0011 remain unchanged. No merge or production/provider access.

## Domain and ownership

`gifts.resolve_recipient` accepts an exact numeric Telegram ID (including decimal
Persian/Arabic digits) or exact case-insensitive username, with optional @. Resolution
requires an existing active verified non-self recipient without a customer block.
Missing, ambiguous, stale and unavailable recipients share one Persian error. No user
search/directory exists. Username observations must originate in trusted identity linking
within the last 24 hours. Migration leaves earlier observations unverified rather than
inventing freshness; numeric ID remains available. This is local verified-observation
freshness, not a claim to query Telegram live. Trusted ingress must keep identity updates
current. Username-only confirmations are resolved again, under the same pipeline lock
as identity updates, and must still identify the previewed account.

The server retains a `ResolvedGiftRecipient` preview context; only its `RecipientView`
(numeric Telegram ID and optional username) is shown. Confirmation rechecks that exact
identity and eligibility. `ConfirmedGift` is an internal handoff, never client JSON or
an authentication proof. The existing `create_order` rejects cross-user orders without
that handoff. There is no acceptance step, draft lifecycle, custom message or bulk gift.

`GiftConfirmation` is an immutable one-to-one order record with recipient and sender
Telegram snapshots, confirmation method/time and optional non-secret locator-version ID.
Purchaser, beneficiary, purchase/renewal kind and payment state remain authoritative on
ServiceOrder. Later username changes never rewrite history. Database deferred confirmation,
identity consistency and retention guards protect the relationship.

The beneficiary owns the service. Fulfillment requires a paid order matching beneficiary,
product and renewal target, and uses its frozen product version, traffic and duration.
New catalog publication cannot substitute a different paid entitlement. Existing provider
mapping availability and renewal group compatibility remain enforced. Gift receipt does
not require recipient channel membership; purchaser purchase/confirmation/funding uses
normal membership/block checks. Later recipient customer actions use the normal gate.

## Finance and privacy

CASH and COMBINED gift funding consume purchaser cash only, with bank remainder; all-bank
is supported through `use_wallet=False`. BONUS is rejected even when no wallet is used.
Database guards reject new promotional gift funding/holds. Historical allocations are
retained. Ordinary self-purchases retain promotional-first COMBINED behavior.

Price and discount eligibility/use counters belong to the purchaser, as do paid-buyer
history and broadcast BUYERS membership. Only the purchaser's direct referrer receives
commission on proven real-money service value; discounts/promotional value/uplift remain
excluded. Receiving a gift never makes someone a historical buyer. No new reseller or
gift-discount policy exists.

The existing refund engine accepts financial requests only from the purchaser (or
permitted management). Cash restoration and bank liability belong to that purchaser;
uplift stays excluded, discount usage/history stay consumed and conservative referral
recovery creates no debt. Newly confirmed gifts have no promotional restoration.
Beneficiary deletion uses D.2 voluntary-deletion forfeiture. Pending review and deletion
serialize: deletion first forfeits ordinary refund; refund first blocks deletion. Existing
non-delivery correction and final-refund/stale-provider fences remain authoritative.

Future purchaser confirmation warning: **با حذف سرویس توسط گیرنده، امکان بازپرداخت عادی
این هدیه از بین می‌رود.** Recipient deletion warning: **حذف این سرویس هدیه، حق بازپرداخت
عادی خریدار را از بین می‌برد.** Final Telegram UI remains deferred.

Purchaser GiftView exposes confirmed recipient, plan entitlement, amount/payment,
fulfillment and refund statuses; no subscription UUID, provider identifier, URL, QR,
credentials or private usage. Ordinary OrderView also hides a gift target subscription ID.
Recipient ReceivedGiftView contains sender identity, plan entitlement and preparation/
delivery status only; financial order/refund readers retain purchaser authorization.
`require_subscription_owner` is the future config-reader ownership guard. No customer
config/QR/link HTTP endpoint is implemented in this phase. Existing admin service routes
remain inaccessible with customer/invalid credentials.

## Renewal boundary and lifecycle

There is no authoritative raw subscription-link registry in this repository. D.3 does
not parse guessed PasarGuard URLs or accept customer subscription IDs as proof. Phase 3-E
must resolve the CURRENT link and supply `VerifiedGiftRenewalTarget` plus a
`CurrentGiftLink` local-registry validator. It must revalidate the internal locator version
in the confirmation transaction; rotated/replaced/deleted links fail closed. Tests use an
explicit synthetic registry, not a pretend provider adapter. No raw URL/token is accepted
into persisted confirmation, idempotency, audit or notification data.

After trusted resolution, beneficiary must match the subscription owner and paid-service
kind. Any currently selectable regular plan compatible with the provider group is allowed.
Existing active-renewal rules carry unused traffic, add purchased traffic and reset expiry
to the new duration. Existing on-hold/expired live-provider semantics remain deferred.
D.2 rollback restores only the target renewal's exact prior term/traffic/expiry.

Recipient blocking after payment does not erase settlement. Gift views report delivery
unavailable, and intent creation/dispatch/success recheck beneficiary eligibility. Database
term/operation/application guards reinforce that fence. Failure reconciliation and an exact
approved refund rollback remain possible while blocked. Phase 3-E must use these boundaries,
reconcile running/uncertain outcomes and recheck immediately before external mutation; it
must never hold database locks across provider or Telegram I/O.

`order.fulfillment_requested` remains the one deduplicated fulfillment intent. Gift
settlement, confirmed delivery and refund lifecycle enqueue per-party durable notification
intents. Recipient payloads contain snapshotted sender username/numeric ID and safe plan
entitlement; no purchaser money or configuration. Consumers must re-read current state and
honor customer delivery controls before sending stale intents. Telegram transport is deferred.

## Management and validation

`GET /admin/gifts` and `GET /admin/gifts/{order_id}` require server-session `gifts.read`.
They show purchaser/beneficiary, order kind/payment/refund/fulfillment and internal
subscription reference, without provider secrets. Existing generic `/admin/*` security
coverage remains intact. No final Admin UI is added.

Future management terminology:

| Title | Explanation |
| --- | --- |
| خرید هدیه | خرید سرویس جدید برای گیرنده تأییدشده. |
| تمدید هدیه | پرداخت هزینه تمدید سرویس فعلی گیرنده. |
| خریدار | پرداخت‌کننده و صاحب حق بازپرداخت مالی. |
| گیرنده | مالک سرویس و مسئول مدیریت یا حذف آن. |
| وضعیت پرداخت | وضعیت مالی سفارش هدیه. |
| وضعیت تحویل | وضعیت آماده‌سازی یا تحویل سرویس به گیرنده. |
| وضعیت بازپرداخت | وضعیت رسیدگی و بازگشت وجه به خریدار. |

Focused tests use real PostgreSQL, including concurrent confirmation/funding/settlement,
block/settlement and refund/deletion. Migration tests use a disposable database for the
full round-trip and verify refusal to erase retained gift history, direct SQL funding/
confirmation guards, and preservation of pre-D.3 promotional gift allocations.

Validation evidence is recorded below as gates complete. Full backend suite runs only
once on the final code tree after focused regressions. Docker Hub initially rate-limited
local test-image pulls; local PostgreSQL 17 and Redis 8 were extracted from official Debian
packages into /tmp. CI remains the required container gate.

Explicit deferrals: raw current-link resolver/rotation storage, real PasarGuard/provider
operations, final Telegram/Admin/Payment UI, D.4 auto-renew and TestOffer provisioning.

## Final local evidence

Safety checkpoint **17379395d2a3d0dbd95866994f001f7e5008736a** was committed,
pushed and verified against origin after 209 focused gift/migration/refund/subscription
tests passed. Earlier integrated order/promotion/admin run reached 213 passes with one
legacy migration-fixture failure; its missing promotional bucket evidence was corrected.

| Gate | Result |
| --- | --- |
| Dedicated gift and gift-migration tests | **65 passed** in final suite |
| Expanded gift/refund/migration focus | **124 passed** |
| Migration snapshot + generic protected-admin regressions | **8 passed** |
| Complete final backend suite | **814 passed, 0 failed, 0 skipped**, 141.95 seconds |
| Ruff / formatting | Passed; 90 files formatted |
| Strict mypy | Passed; 57 source files |
| Migration | Sole head 0012; 0011 -> head; empty base -> head; disposable downgrade/re-upgrade and drift passed |
| Historical retention | Gift-history downgrade refused; pre-D.3 promo allocations preserved; direct SQL confirmation/funding guards pass |
| Wheel | Rebuilt final wheel, isolated frozen-dependency installation and imports outside checkout passed |
| Readiness | Installed-wheel PostgreSQL, schema and Redis probes all true; protected gift API present |
| Old migrations | 0001–0011 unchanged against required base |

The gift race coverage discovered a pre-existing refund ordering edge: transaction-start
order timestamps can tie or precede another transaction's earlier financial settlement.
The later-paid-renewal refund guard now compares authoritative settlement times. A
same-transaction deterministic regression and concurrent refund/renewal test both pass.
Blocked-recipient tests also prove failure reconciliation and exact prior-gift renewal
rollback remain available without permitting delivery to a blocked account.

Gift tests cover cash/bank/mixed/COMBINED without promo, BONUS rejection, purchaser-only
referrals and recovered/unrecovered refund correction, purchaser discount usage/history,
per-party privacy, available alternative plans, target rotation/owner checks, frozen paid
quotes, deletion/pending review, and duplicate confirmation/funding/settlement. Races include
two gift renewals, gift versus ordinary renewal, refund versus renewal/deletion,
settlement versus block/cancellation, and confirmation versus username/block changes.

Checkpoint Actions run **37071983133** passed web but reported two old migration snapshot
comparisons including the new removable username-freshness column (794 passed, 2 failed).
Both snapshot tests now compare retained historical fields across their older schema
revisions; their focused regressions and the final 814-test suite pass. No authentication
allowlist was weakened and no test was skipped. CI continues to use its separate disposable
migration database. Exactly one complete local backend suite was run on the final code tree;
only documentation changed afterward. The existing Starlette/httpx deprecation warning remains.

Exact final-SHA **backend / web / containers** Actions results are checked after push and
reported with the final commit. Local Docker image pulls were rate-limited; container smoke
must pass in Actions before this phase is declared ready. No live provider or UI completion
is inferred from backend validation.
