# FlexVPN architecture — foundation and identity core

The owner's latest clarification supersedes the earlier independent storefront proposal.
Read this alongside FLEXVPN_SPEC.md and REQUIREMENTS_TRACEABILITY.md.

## Boundaries

| Component | Responsibility |
| --- | --- |
| Telegram bot | Main customer interface: onboarding, dashboard, services, traffic/time, plan selection, purchase/renewal orders, wallet, referrals, support and guides. |
| Payment Mini App | Receive an existing bot-created order; display exact amount and destination; accept a receipt; display backend-confirmed payment status. |
| Admin Web (Phase 5) | Separate full management web interface for plans, pricing, traffic, duration, rules, reviews, customers, finance, support and configuration, reusing backend sessions, RBAC and audit. The Telegram admin (spec §6.6) is for quick daily work: a persistent reply keyboard in the admin's private chat built from current permissions (customer search, payment review, wallet charge, service management, manual free service, TestOffer reset, Premium emoji, status and problems, sales summary, and the web Admin, which answers with an inline Mini App button because a
reply-keyboard Mini App receives no initData). Manual free services and cash credits run without a
confirmation step (spec §6.6). Each press is fed through the dispatcher as the inline callback it replaces, so identity and permission checks are the same. Tickets and broadcasts are web Admin only. Handlers act through `admin_sessions.TelegramAdmin`, which re-resolves the verified Telegram account to the same active admin on every check; each domain service rechecks its exact permission and scope. |
| Python backend | Authoritative business services, database transactions, permissions and payment decisions shared by all interfaces. |
| Workers | External operations, reconciliation, notifications and scheduled tasks. |

The Mini App must never contain a service dashboard, remaining traffic, expiry dates,
subscription information, wallet, account management or VPN configuration. There is no
customer storefront or product catalogue inside it. The bot consumes admin-managed
configuration; no product or financial defaults are seeded in Phase 1.

Phase 4-A handoff: bot creates order → server validates Telegram initData and exchanges the
order bootstrap token for a short-lived order/attempt-scoped session → the Next.js BFF retains
that credential only in a Secure HttpOnly cookie → receipt/backend
processing → backend status, which the customer reads in the bot with «بررسی وضعیت پرداخت»
and, since Phase 4-B, also receives proactively from the durable delivery consumer. Browser completion messages are never proof of payment. Validate Telegram init data, freshness and ownership server-side before
exposing an order. Telegram platform compatibility must be resolved before live checkout;
no Stars implementation is included.

## Foundation layout

- `backend/src/flexvpn`: shared Python application package. API, bot and worker are
  separate process entry points in one deployable backend image.
- `backend/src/flexvpn/migrations`: packaged Alembic migrations. Phase 1 contains only the
  minimal identity, owner-role and installation schema needed by the wizard. Both Alembic
  and readiness resolve this same graph, including when installed from a wheel.
- `backend/tests`: isolated PostgreSQL integration tests and configuration/health tests.
- `apps/payment`: payment-only Next.js UI/BFF for checkout status and receipt submission; it has
  no catalogue, service, wallet, referral or account dashboard.
- `apps/admin`: separate Telegram Mini App for the Admin Web: Telegram initData login (existing admins only), permission-aware responsive shell, audit viewer and the Phase 5-B1 core management screens (admins/roles, customers, services, manual service, catalog/pricing, inventory, providers/profiles, TestOffers). Order, payment, support and reporting screens are Phase 5-B2/B3.
- `compose.yaml`: local PostgreSQL, Redis, migrations, API, worker and web services.
- `.github/workflows/ci.yml`: locked installs, lint, formatting, types, tests, migration
  checks, installed-wheel readiness, web builds and an isolated container smoke job.

Use PostgreSQL as the durable source of truth. Redis is the Celery broker and future cache;
broker acknowledgment settings alone do not guarantee financial idempotency. Phase 2
implements ledger, transactional outbox, operation keys, state transitions and local recovery;
Phase 3 business dispatchers and financial workflows remain deferred.

The provider protocol expresses application terminology only. No PasarGuard endpoint,
response field, mutation, activation timing or reset behavior has been invented. Verified
provider documentation and an authorized test account are required before its live adapter.

## First installation

The local CLI prompts for a hidden bot token, owner Telegram numeric ID, optional username,
and separate payment/admin HTTPS origins. Numeric ID is authoritative; username is metadata.
The token format is validated locally; validation against Telegram is deferred to authorized
integration testing. Real credentials are not needed for development tests.

The wizard creates a private runtime JSON configuration and atomically seeds the owner user,
Telegram identity, admin record, `owner` role and `*` permission grant. Database advisory
locking serializes first installs. Identical reruns do nothing; different owner/configuration
input fails without replacement. An incomplete owner role/membership is rejected without
silently regranting privileges. Phase 2-A.1 supplies internal permission checks; authenticated
Telegram ingress remains deferred; Phase 2 session-protected management handlers enforce RBAC.

Configuration is published as a complete 0600 file without overwriting an existing file.
All consumers validate the opened file's private permissions and reject symlinks/non-files.
If the database transaction fails, that complete file remains available for an identical
retry. Partial database records roll back. A filesystem write and a PostgreSQL commit are
not one distributed transaction; recovery is explicit rather than claimed to be atomic.
The setup command can restore a missing config from an operator-held copy for the same owner.

The wizard does not provision DNS/TLS or deploy a production server. Those are Phase 7.
Token rotation and later setting changes need supported administrative flows in Phase 5;
rerunning bootstrap is not an ownership-transfer or configuration-edit mechanism.

## Authentication and configuration boundaries

The identity tables and owner grant are bootstrap authorization data, not authentication proof.
Phase 2 implements separate admin sessions and server-side action permissions for protected
management data. Its internal principal handoff performs no external proof verification;
Phase 4-A customer payment initData is verified before its narrowly scoped session is issued;
the separate Phase 5 Admin Web sign-in remains deferred.
An optional username never authenticates an administrator; a `*` grant must never be
accepted from request input or assigned through ordinary role-editing paths.

Runtime service addresses belong to environment settings. The private bootstrap file is
the installation manifest and bot-secret source. Its owner/origin fields record installation
input; database-backed configuration is authoritative for later admin-managed settings.
Do not introduce competing live settings in that manifest or hard-coded product defaults.

Future API/bot/worker handlers should call shared application services rather than duplicate
pricing, permissions or transactions. Split the current small model file by domain when
those domains are introduced; unused placeholder service layers are not needed in Phase 1.

## Phase 2-A.1 identity, access and audit contracts

- `identity.py` accepts a numeric Telegram ID from trusted bot ingress or the local
  installer. `link_telegram_user` adapts an aiogram user and rejects bot accounts. SDK objects
  are not proof of origin: future handlers must validate ingress before calling it.
- `users` and `admins` have active flags and timezone-aware creation timestamps;
  `telegram_identities` records creation time. Existing rows receive migration-time timestamps
  because Phase 1 did not record creation times. No phone number is required or stored.
- A numeric Telegram ID maps to exactly one user; each user currently has at most one
  Telegram identity and one admin record. Numeric ID is the primary key; user links are unique
  foreign keys. Linking refreshes or clears optional username metadata without merging,
  reassigning or reactivating users. Matching usernames never links different numeric IDs.
- Linking requires a caller-owned transaction and takes a PostgreSQL advisory transaction
  lock using the negative numeric ID. The installer takes its positive global lock first.
  Concurrent links create one user/identity, with no orphan users; callers commit or roll back.
  PostgreSQL's default READ COMMITTED isolation is the supported service contract.
- `access.py` checks `users.read/manage`, `admins.read/manage`, `roles.read/manage` and
  `audit.read`. Read and manage grants are independent; read grants can later control section
  visibility. Assigned roles contribute their union of explicit grants. No cached permissions;
  missing actors, disabled users/admins and unknown permission codes deny access. Add future
  domain permissions through explicit catalog/migration changes, never free-form client grants.
- The `*` grant applies only to the installation's owner admin with the `owner` role, and
  only for registered permission codes. Assigning a wildcard or owner-role membership to a
  different admin does not confer wildcard access. Future role editors must reserve the owner
  role and wildcard. Bootstrap never recreates removed owner grants on a rerun.
- Membership/grant tables retain composite primary keys and foreign keys, with reverse
  indexes for role/permission lookups. These prevent duplicate grants and dangling references.
  Authentication must resolve the actor before `require_permission`; check immediately before
  protected work in the same transaction. Concurrent permission checks see committed revocations;
  future mutation handlers must define locking if revocation must cancel an already-started action.
- `audit.py` writes registered action codes, actor admin FK, target type/UUID, optional
  correlation UUID and database timestamp. It takes no request bodies, tokens or free-text
  banking information. The writer is internal and does not replace permission checks.
  The caller's action and its success record commit together or both roll back. The foundation
  provides storage and writing helpers, not admin CRUD endpoints or denied-attempt reporting.
- Audit actor/time and target/time indexes support later history screens. The target is a
  polymorphic UUID without a foreign key so identifiers survive removal of a target role;
  the actor FK prevents deleting an admin referenced by history. A PostgreSQL trigger rejects
  ordinary UPDATE/DELETE of audit rows. Privileged TRUNCATE/schema maintenance remains possible
  (used only on disposable test databases); this is not tamper-proof storage against a DB owner.
- First installation reuses an existing linked owner user, refuses inactive identities and
  writes `owner.initialized` once. Upgrades preserve Phase 1 owner IDs/grants and invent no
  historical audit events. Migration downgrade destroys the new audit/state fields; permission
  catalog/grant data is retained. Use forward recovery for real deployments and archive records
  before destructive maintenance.

No payment, wallet, ledger, subscription, VPN, provider or customer UI code is introduced by
this slice. The API continues to expose public health routes only; the Mini App boundary
and admin/bot separation above are unchanged.

## Phase gates

1. Foundation: current scaffold, installation, infrastructure, locks and checks.
2. Backend core: complete domain schema, authentication/RBAC, policy versioning, audit,
   accounting primitives and durable operation/outbox records.
3. Payment/wallet: bot-created order services, payment Mini App functionality, Android SMS,
   review/settlement, wallet, refunds, referral/reseller rules and provider operations.
4. Telegram: Phase 4-A customer core/commerce and Phase 4-B delivery, tickets and service
   link/QR/rotation/timeline/deletion are present; frontend completion never settles funds.
5. Admin: Phase 5-A secure Telegram Mini App foundation is present (below); Phase 5-B adds
   the management screens and configuration; phase 3 review services gain their full UI.
6. UI: Persian RTL polish, responsive states, graphics and supported client/emoji fallbacks.
7. Release: end-to-end/concurrency/provider tests, backups and restore, deployment and rollout.

All financial and lifecycle invariants from the specification remain in force. There is
one coordinated public release after all Q/F gates, not a public Phase 1 launch.

## Phase 3-D.1 financial and customer policy boundaries

`promotions.py`, `referrals.py` and `customer_controls.py` extend the existing transaction,
ledger, idempotency and durable outbox primitives. Discount policies/snapshots, promotional
buckets/allocations/adjustments and referral policies/commissions are retained records;
`0010_promotions_controls` extends PostgreSQL guards without editing older migrations.
Financial effects join `settle_order`; notifications never perform financial effects.
`require_customer` centrally enforces silent blocking; membership verification uses separate
short database transactions around external I/O. Management reuses cookie/session/CSRF/RBAC.
See `PHASE3D1.md` for locking, legacy provenance, accounting and transport contracts.


## Phase 3-D.2 refund boundary (removed)

Refunds were removed by owner decision 2026-12-02 (spec §6.7): no refund can be created or
paid. The records below stay as immutable history; reports, restrictions and fulfillment fences
still read them. Migration 0050 stops the upgrade while refund work is still open.

RefundPolicy and RefundCase freeze policy/evidence and original settlement source totals.
RefundEffect records new immutable posted entries per cash, promotional bucket, bank liability,
discount correction and referral recovery/unrecovered cost. RefundPayout is a unique manual
liability discharge. Original ServiceOrder remains paid and its discounts, payments, receipts,
SMS evidence and journals remain unchanged. Each promo bucket uses immutable grant expiry and
consumed hold closure to reproduce remaining lifetime. No cash-lot provenance is fabricated.

Lock order: existing payment pipeline fence → order/subscription → wallet write fences.
All local effects and outbox intents commit together; no network calls run under locks.
In-flight running/uncertain provider mutations require reconciliation before refund.
SubscriptionRestriction is an operational overlay, preserving provider-confirmed history:
refund pending, refund termination, voluntary deletion and exact rollback remaining bytes.
RenewalRollback captures prior term/expiry/state/usage; usable prior entitlement survives.
Provider creation, start/dispatch, result acceptance and PostgreSQL term/state guards enforce
finality. Later adapters must check before external mutation and resolve stale reconciliation
intents against current authoritative state. Live PasarGuard suspension/revocation is deferred.

Admin refund routes reuse authenticated sessions, granular permissions and CSRF. Full claimed
cards are restricted financial data; list/detail views mask them and audited review retrieval
is separate. No card belongs in notifications/audit/logs or automatic banking checks. Durable
customer/provider intents remain independent of monetary commit and future Telegram transport.

## Deferred presentation and Test Offer architecture

The bot uses Unicode emoji by default with one semantic registry and optional globally enabled
Premium mappings, message/button capability flags and fallback. The future admin editor manages
mappings, previews and reset. All surfaces, rich formatting, native official button styles and
the real-data London Blue/petroleum-blue RTL dashboard image remain required (§1.1). The image's
visual style is superseded by spec §1.2 (2026-11-01, redesign after owner approval); its card
order and real data stay required.

TestOffer, ProvisioningProfile and TestGrant are generic future concepts, not D.2 tables.
There may be unlimited configurable offers and remappable generic provisioning profiles;
no DIRECT/TUNNEL ConfigType enum or customer-facing infrastructure vocabulary. Default is
one claim per verified user per individual offer. Authorized reset of a selected offer or
all offers for a user appends audited allowance/history instead of deleting grants.
APPROVED / DEFERRED TO TRIAL-PROVIDER IMPLEMENTATION PHASE. The historical Phase 2 lifetime
allowance is not this model. Human admin options use simple Persian titles and one-sentence
explanations, e.g. «ریست کانفیگ تست کاربر»; backend terminology stays precise.

## Bot process model (Issue #102)

- `FLEXVPN_BOT_WORKERS=auto` (default) runs a supervisor and N worker processes in the bot
  container (`bot_plan`, `bot_cluster`, `bot_queue`); `single` keeps the original process. The
  supervisor polls `getUpdates`, queues each update in a Redis Stream of its chat's shard
  (deduplicated by a watermark and appended in one Lua script) and confirms the offset to
  Telegram only after `WAITAOF` reports the entry on disk. Worker `i` owns shard `i` under a
  Redis lease, handles a chat's updates in order and acknowledges (and deletes) each one after
  its handler; a crash redelivers rather than loses an update, and money-moving handlers are
  idempotent by confirmation nonce or offer id. Updates failing `MAX_DELIVERIES` times go to a
  capped dead-letter stream. Outbox delivery, the chat-cleanup executor and the heartbeat run
  once, in the supervisor.
- Telegram limits are shared by every process of the token (`telegram_bot.rate_limits`):
  per-chat buckets for messages, flood waits that pause other processes' background senders,
  and one bounded retry of an interactive reply after a short 429.

## Bounded history (Issue #102, migration 0044)

- Each service keeps its newest provider observation and usage snapshot; older polls are
  removed by `data_retention` (worker schedule, every 10 minutes, small per-service batches
  inside the service's provider mutex). What may go is defined once, in the database
  (`flexvpn_observation_deletable`, `flexvpn_usage_deletable`), and enforced again by DELETE
  triggers that also require `flexvpn.retention = on`: rows younger than an hour, the newest
  row, rows a foreign key or a text reference names (paid mutation results, renewal replans,
  terms, rollbacks, subscription/operation evidence, a usage row's observation, refund
  evidence) and the oldest never-used observation (`paid_mutations.affected_later_reenable`)
  always stay; a service permanently removed at the provider keeps only such evidence.
- History from before 0044 is removed only after a verified backup finished after it; that
  backup is held from backup retention (`backup_runs.retention_hold`) until the backlog is gone
  and 30 days have passed. `python -m flexvpn.data_retention --dry-run` counts one round.
- Expired payment-page sessions go once initData's maximum age plus 30 minutes has passed;
  each payment attempt keeps its first session, which payment attribution reads as proof that
  the card and amount were shown (`payments.unpaid_engaged`).

## Ended services: reminders, then removal (Issue #102, migration 0045)

- `service_end` records, once per service and entitlement cycle (`service_end_cycles`), a
  provider-verified end of traffic or validity. The first message is the existing end notice
  (same event and deduplication key); with the default policy a reminder follows after 3 days
  and a removal warning after 6, each at most once, and the service is removed after 7 days.
  Settings: `renewal_settings.ServiceEndConfiguration`, Flex OS › استودیوی اعلان‌ها › پایان سرویس.
- A renewal, reactivation or new traffic cancels the cycle; queued messages of a cancelled cycle
  are dropped at send time, a message more than 24 h late is skipped, and ends found later than
  24 h (older services, long outages) get no first message and a fresh grace spread over a day.
- Removal re-checks under the payment pipeline lock: same cycle, still ended per a provider read
  from the last hour (else a read is requested), no open or undelivered order, refund case,
  auto-renew decision, unresolved provider operation, restriction or sync problem. It then reuses
  the customer deletion path (`service_revocations`, marked `automatic`, reconciled by
  `flexvpn.ops`) with an `ENDED_REMOVED` restriction; the service leaves the customer's list
  once the provider confirms. Orders, payments, ledger, terms and trial grants stay.
- Every message has «خرید سرویس», which names the plan only (`endbuy:`): the plan while it is on
  sale, else the purchase menu, also after the service is gone.

## Phase 4-B notifications, support and service lifecycle

- **Delivery** reuses the transactional outbox. The bot process (the supervisor in the
  multi-process model) runs `telegram_delivery.run_forever` beside polling (same token and
  rate budget). It claims the
  customer/admin intents registered in `notifications.py` plus `broadcast.deliver` and
  `broadcast.expand`. `notification_deliveries` is the per-recipient ledger: a row is committed
  as `sending` before the Telegram call and `sent` only after a message ID returns. An expired
  `sending` row becomes `uncertain` and is never resent, so worker redelivery cannot duplicate a
  message. Telegram errors are classified: blocked/deactivated/chat-not-found/too-long/
  unsupported-source are permanent; network/5xx are retried with bounded backoff (5 attempts);
  flood control pauses the whole batch for `retry_after`. No DB lock is held across a send.
- **Recipients and content** are resolved at send time from authoritative rows. Customer
  intents re-run `delivery_allowed` (blocked/inactive customers are skipped); admin intents
  re-run `has_permission`. Admin operational notices go to active admins with a Telegram
  identity and the event's permission. Payloads stay reference-only.
- **Templates**: `notification_templates.py` holds the default Persian copy and per-event safe
  variable allowlists. Overrides are versioned `CustomerConfiguration(kind="notifications")`
  rows saved through the existing audited `save_configuration` with
  `notification_settings.manage`; mandatory notices cannot be disabled. Messages are sent as
  plain text, so template values are never interpreted as markup.
- **New intents** are additive, in the same transaction as their business effect:
  `customer.order_paid` (settlement), `customer.service_ready` (paid fulfillment delivered),
  `customer.test_ready` (trial provision success), `subscription.traffic_exhausted` and
  `subscription.expired`/`test_expired` (once per entitlement cycle, deduplicated by the outbox
  key), `auto_renew.admin_paused`, ticket and revocation notices. Threshold selection stays in
  `subscription_alerts`; exhaustion suppresses lower usage warnings for the cycle.
- **Support tickets** (`support.py`): customer-owned tickets with append-only messages/events,
  Telegram source keys for duplicate-update idempotency, a three-open-ticket cap, 7-day customer
  reopen window, and content-sniffed private attachments (JPEG/PNG/WebP/PDF ≤10 MB) stored via
  `FileService`. Admin actions resolve the admin from verified Telegram ingress
  (`require_telegram_admin`), recheck `support_tickets.read/manage`, compare the ticket version
  shown on screen (stale actions fail) and write the shared audit record.
- **Broadcasts** keep the existing job/expansion and are composed in the web Admin (text). Jobs
  created earlier by copy or forward from a private bot chat store only that chat/message ID.
- **Service lifecycle** (`service_lifecycle.py`): the access link is read from the provider on
  demand for the current beneficiary only and held as a secret in memory; QR is generated in
  memory. Neither writes subscription state. Permanent deletion reuses `voluntarily_delete`
  (restriction, label release, refund forfeiture) and records a retained `service_revocations`
  tombstone; a reconciling executor (worker, behind the provider-mutation switch) reads the
  frozen binding identity, deletes only an owned account and confirms absence by read-back.
- **Access-link rotation** is a `rotate_link` provider operation (term-less, one unresolved
  operation per service). The worker commits credential digests and entitlement in
  `link_rotations` before the single `revoke_sub` call and decides lost responses by credential
  read-back (never by URL change, never by a second call); ambiguous results stay `uncertain`
  and escalate to admins. Commercial state is untouched.
- **Gift renewal codes** were removed (spec §6.6). `renewal_codes.py` keeps only the settlement
  guard: an order created with a code before the removal binds it at its first successful
  settlement; a second order naming it is refused.

## Phase 5-A Admin Telegram Mini App foundation

The Admin web app (`apps/admin`) is a separate Telegram Mini App, opened from a bot button shown
only to current admins. There is no password, token-in-URL or numeric-ID login.

Flow: Telegram opens the app → client reads `Telegram.WebApp.initData` → `POST /api/auth` (BFF,
same-origin only) → backend `POST /admin/auth/telegram` verifies the bot-token HMAC and
freshness (shared `verify_telegram_init_data`), maps the verified Telegram ID to an **existing**
active admin (never creates one; every failure is one generic 401) → existing `create_admin_session`
→ the backend's `__Host-flexvpn_admin_session` cookie (Secure, HttpOnly, SameSite=Strict, no Domain)
is relayed byte for byte by the BFF. Telegram Web frames the app from `web.telegram.org`, where
browsers refuse Strict cookies, so for a framed launch (client sends `embedded: true`) the BFF
only switches that cookie to `SameSite=None; Partitioned` (CHIPS, scoped to the embedding site);
native clients run top-level and keep Strict. The verifier parses the initData `user` as
Telegram's WebAppUser (no `is_bot` field). The credential is never in a body, URL, storage or log;
initData is not reused afterwards. The BFF forwards the cookie server-side to `/admin/me`,
`/admin/audit` and `/admin/session/logout`; mutations need exact Origin plus `X-FlexVPN-CSRF`.
Payment sessions/tokens cannot authenticate admin endpoints (distinct cookie, prefix and tables).

`/admin/me` returns username, owner flag and effective permission codes (`effective_access`,
same rules as `has_permission`) for navigation only; each endpoint re-authorizes against the
live database (`/admin/audit` requires `audit.read`). Frontend route metadata
(`apps/admin/lib/routes.ts`) is presentation; a backend test pins its permission codes to
`PermissionCode`. Details: [PHASE5A_CHECKPOINT.md](archive/PHASE5A_CHECKPOINT.md).

## Phase 5-B1 Admin core operations

RBAC is now `role → permission + scope` (`role_permissions.scope` = `global` | `own`).
`has_permission` means GLOBAL. Customer assignment between admins was removed (spec §6.7):
customer and service permissions are global; OWN remains only for manual free services and is
ignored elsewhere. Admin/Role/customer
management lives in `admin_directory.py` with escalation, owner-protection and optimistic
version checks; HTTP surface in `admin_management_api.py`. The BFF proxies only an explicit
allow-list of `/admin` calls (`/api/admin/[...path]`). Admin Telegram login proofs are
single-use (`admin_login_proofs`, digest only). Manual Admin services use the normal provisioning
pipeline with no wallet/order/hold effect and consume finite stock only. Details:
[PHASE5B1_CHECKPOINT.md](archive/PHASE5B1_CHECKPOINT.md).

## Phase 5-B2A Admin commerce and financial operations

No new domain logic, model, migration, permission or setting. `finance_admin_api.py` adds
bounded GLOBAL read views (orders, review queue, banks, SMS events/parsers/senders, wallets,
journal, accepted payments, discount codes, referral history) and thin mutation adapters that
call the existing `payment_config` / `sms_config` services, wrapping creates/publishes in
`execute_once`. Review decisions, wallet adjustments, refunds, discounts and referral rate use
their pre-existing APIs unchanged. Private transfer numbers, SMS signing keys and account digits
are write-only; receipts reach the browser only through the dedicated
`/api/receipts/{review}/{receipt}` relay (UUIDs only, type/size bounded, no-store, sandboxed).
Completion (owner decisions R1–R3, P1; migration `0021_reseller_orders_read`):
`reseller_pricing.quote` is the single price-selection policy for every order-creation route
and Telegram price display. Eligibility (`resellers`) belongs to the purchaser; prices
(`reseller_prices`) are append-only revisions bound to one immutable product version, so new
versions never inherit. Orders freeze the price with `price_policy='reseller_price'` and an
immutable `order_reseller_quotes` row; DB guards require an active reseller purchaser and the
current matching revision, and forbid any discount on reseller-priced orders. Admin endpoints
live in `reseller_admin_api.py` (`resellers.read`/`resellers.manage`); order views require the
independent `orders.read`. Details:
[PHASE5B2A_CHECKPOINT.md](archive/PHASE5B2A_CHECKPOINT.md); settings:
[ADMIN_SETTINGS_REGISTER.md](ADMIN_SETTINGS_REGISTER.md).

## Phase 5 Flex OS Admin foundation (TASK 1)

The Admin web app is organized as **Flex OS**: workspaces declared in `apps/admin/lib/routes.ts`
(`WORKSPACES`, `group` per route) drive the desktop sidebar, the mobile launcher sheet and
Spotlight's page index; a workspace without a visible route (currently «پشتیبانی و ارتباطات»)
is hidden. Providers, outermost first: `PlatformProvider` (Telegram feature detection, viewport
and keyboard state; never authorization) → `SessionProvider` (unchanged server session) →
`LayerProvider` (each sheet/dialog owns one history entry so Back/Escape/Telegram BackButton
close the top layer first) → `ToastProvider` → `Shell` → `OverviewProvider` (one shared,
non-polling snapshot of `GET /admin/operations/overview`).

Two read-only backend adapters live in `backend/src/flexvpn/operations_api.py`: the overview
(per-permission sections, OWN/GLOBAL scope, counts capped at 100, owner-only outbox, the public
readiness booleans) and `GET /admin/search` (exact UUID/Telegram ID/username lookups and bounded
catalog name matching). Both reuse `effective_access`/`CustomerScope`, write nothing, and are on
the BFF GET allow-list only (`q` has its own Unicode validator). Mission Control, Workboard
(read-only Flowboard over existing states), Pulse and Flex 360 consume these plus existing list
endpoints; no new state machine, money path or permission exists. Shared Studio primitives
(`components/studio.tsx`) are presentation only. Details:
[PHASE5_FLEX_OS_CHECKPOINT.md](archive/PHASE5_FLEX_OS_CHECKPOINT.md), contract:
[FLEX_OS_MASTER_PLAN.md](FLEX_OS_MASTER_PLAN.md).

Appearance (TASK 1 completion pass): `lib/theme.ts` resolves Light (default) / Graphite Dark /
System (Telegram `colorScheme` inside Telegram, otherwise `prefers-color-scheme`); a
self-contained boot script in `<head>` sets `html[data-theme]` before paint, and
`ThemeProvider` follows live OS/Telegram changes, persists the per-device choice in
`localStorage` (`flexos:theme`, non-sensitive) and paints Telegram's header/background and
`theme-color`. Components use semantic CSS tokens only; Graphite is a single token override
block. Unsaved-change protection reuses the layer stack: a dirty form registers a non-modal
guard entry (`useLeaveGuard`) so every Back path reaches it before leaving the page.

## Phase 5-B2B Support and Communications (TASK 2)

- Admin Web reuses the Phase 4-B domain: `support.py` admin operations accept the verified
  Telegram principal **or** the authenticated Admin Web session (`AuthenticatedAdmin`, re-resolved
  by `current_admin_id` per call). Neither identity is derived from the other; permissions are
  rechecked in the acting transaction.
- `support_admin_api.py` (`/admin/support/*`): bounded queue/list/detail/keyset-message reads,
  ticket-bound attachment download (re-sniffed, no-store), idempotent version-checked mutations,
  attachment reply (authorize → replay check → state check → private store → `admin_reply`).
- `communications_api.py`: broadcast audiences/history/detail from persisted job/delivery rows
  (`failed` and `uncertain` separate), per-template notification save over the versioned
  `CustomerConfiguration` (advisory-locked merge with an `expected_revision`).
- Delivery is unchanged: durable outbox + the bot's Telegram consumer; nothing is sent from a web
  request. Web broadcasts are text only.
- BFF: exact allow-list entries plus two dedicated relays (`/api/support/attachments/...`,
  `/api/support/tickets/.../attachment-reply`) with the receipt relay's protections.

## Phase 5-B3 advanced administration

- `business_reports` (pure read-only aggregate SQL over immutable order/funding/settlement/refund/
  commission rows; Tehran/Jalali boundaries; report registry with per-family GLOBAL permissions;
  owner-approved net profit from one union of revenue/refund/COGS/commission/ledger-credit parts
  shared by dashboard periods, series and the daily profit report) +
  `report_export` (stdlib CSV/XLSX writers) + `reports_api`. Exports run on one REPEATABLE READ
  snapshot and append `report_exports` + audit before streaming.
- `backups` (snapshot-consistent `pg_dump`, private-file selection, manifest, verification, retention,
  DB-locked singleton runs, optional Telegram delivery through an injected sender) + `backups_api`
  (status/policy/run/download/delete/verify) + `backup_cli` (verify, disposable drill, staged
  restore after an emergency backup). Restore never replaces the live database or files in place.
- `bot_content` (typed versioned content and maintenance in `customer_configurations`) and
  `media_assets` (byte-validated image registry over `FileService`) + `content_api`. The bot reads
  them through `BotDomain.texts/banner/bot_available` and `MaintenanceMiddleware`; the auto-renew
  gate also honours maintenance.
- Worker: `flexvpn.backup_operations` on the existing beat schedule; Compose now runs one worker with
  embedded beat. Image includes the PostgreSQL client; backups live in a separate 0700 volume.
- Admin Web: dedicated BFF relays for binary data (`/api/reports/[report]/export`,
  `/api/backups/[id]/download`, `/api/assets`, `/api/assets/[id]`); everything else via the
  allow-listed JSON proxy.

## Server installation and operations (public release preparation)

The installer, preflight and `flexvpn` manager (`scripts/installer/flexvpn_ops`, standard-library
Python 3.10+, English only) deploy an **instance**: one Compose project `flexvpn-<instance>` built
from a pinned checkout of the official repository plus a generated override. The application
code and business rules are unchanged; the backend gained only `bootstrap --stdin`,
`bootstrap --rotate-token` (same bot), `bootstrap --switch-bot` (different bot) and `bot_content enable-bot|disable-bot|status`.

| Concern | Design |
| --- | --- |
| Isolation | resources named `flexvpn-<instance>-*`/`_*` and labelled `io.flexvpn.instance-id`; every destructive action filters by that ID; no global prune; other projects, services and proxy sites are never touched |
| Network | PostgreSQL and Redis unpublished; API, Admin and payment on configurable `127.0.0.1` ports; public HTTPS through a scoped Caddy/Nginx site (validated before reload, rolled back on failure) or a manual proxy |
| Secrets | `instance.env` (0600, whitelisted keys), configuration volume (`bootstrap.json` 0600); token passed on stdin; logs and summaries redacted |
| Proxy trust | `FORWARDED_ALLOW_IPS` = loopback + the instance network gateway, so proxied SMS webhooks keep their HTTPS scheme |
| State | `state/manifest.json` (identity, settings, phases, history), `/etc/flexvpn/instances/`, recorded prerequisites; installation phases are resumable |
| Backups | database dump, volume archives, configuration and settings with checksums; verify runs `pg_restore --list`; restore needs typed confirmations and keeps a pre-restore backup and the previous database |
| Updates | official repository only, fast-forward to release tags (or `--channel main`), images built while the old version runs, writers stopped, verified backup, one-transaction migrations, health gate, maintenance mode around the switch, never downgrades |
| Uninstall | application only (data kept; `repair` reinstalls) or purge with typed confirmation; shared software (Docker, Caddy, Nginx) is never removed |

User-facing documentation: [installation guide](installation/README.md),
[configuration reference](CONFIGURATION.md); evidence: [PUBLIC_RELEASE_CHECKPOINT.md](archive/PUBLIC_RELEASE_CHECKPOINT.md).

## Provider boundary

Core code (orders, payments, provisioning, Ops) calls the provider through `PasarGuardAdapter`
(`providers/pasarguard.py`); `providers/base.py` holds the provider-neutral snapshot and error
types. Issue #101 (X-UI) follows spec §6.6: `providers/xui.py` (3x-ui v2.8.11, Shadowsocks,
[contract](XUI_CONTRACT.md)) and `xui_service.py` plug X-UI into the same operations, renewal
policy (`paid_provider_contract.plan_reading` on a neutral `AccountReading`), polls, links and
deletion; dispatch is by `provider_connections.provider_type`, with one connection per type
taking new services. Only the ops executor holding its advisory lock can write to X-UI.

