# FlexVPN architecture — Phase 1 clarification

The owner's latest clarification supersedes the earlier independent storefront proposal.
Read this alongside FLEXVPN_SPEC.md and REQUIREMENTS_TRACEABILITY.md.

## Boundaries

| Component | Responsibility |
| --- | --- |
| Telegram bot | Main customer interface: onboarding, dashboard, services, traffic/time, plan selection, purchase/renewal orders, wallet, referrals, support and guides. |
| Payment Mini App | Receive an existing bot-created order; display exact amount and destination; accept a receipt; display backend-confirmed payment status. |
| Admin dashboard | Full management system, including plans, pricing, traffic, duration, rules, reviews, customers, finance, support and configuration. |
| Python backend | Authoritative business services, database transactions, permissions and payment decisions shared by all interfaces. |
| Workers | External operations, reconciliation, notifications and scheduled tasks. |

The Mini App must never contain a service dashboard, remaining traffic, expiry dates,
subscription information, wallet, account management or VPN configuration. There is no
customer storefront or product catalogue inside it. The bot consumes admin-managed
configuration; no product or financial defaults are seeded in Phase 1.

Future handoff: bot creates order → order-scoped Mini App session → receipt/backend
processing → backend status → bot notification. Browser completion messages are never
proof of payment. Validate Telegram init data, freshness and ownership server-side before
exposing an order. Telegram platform compatibility must be resolved before live checkout;
no Stars implementation is included.

## Foundation layout

- `backend/src/flexvpn`: shared Python application package. API, bot and worker are
  separate process entry points in one deployable backend image.
- `backend/src/flexvpn/migrations`: packaged Alembic migrations. Phase 1 contains only the
  minimal identity, owner-role and installation schema needed by the wizard. Both Alembic
  and readiness resolve this same graph, including when installed from a wheel.
- `backend/tests`: isolated PostgreSQL integration tests and configuration/health tests.
- `apps/payment`: payment-only Next.js shell; no order/receipt logic yet.
- `apps/admin`: separate Next.js shell; no login or management endpoints yet.
- `compose.yaml`: local PostgreSQL, Redis, migrations, API, worker and web services.
- `.github/workflows/ci.yml`: locked installs, lint, formatting, types, tests, migration
  checks, installed-wheel readiness, web builds and an isolated container smoke job.

Use PostgreSQL as the durable source of truth. Redis is the Celery broker and future cache;
broker acknowledgment settings alone do not guarantee financial idempotency. Phase 2/3
will implement the transactional outbox, operation keys, state transitions and recovery.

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
silently regranting privileges. Authenticated permission enforcement comes in Phase 2.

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

The identity tables and owner grant are bootstrap data, not a working authentication system.
Only public health routes exist today. Phase 2 must implement verified Telegram identity,
separate admin sessions and server-side action permissions before exposing protected data.
An optional username never authenticates an administrator; a `*` grant must never be
accepted from request input or assigned through ordinary role-editing paths.

Runtime service addresses belong to environment settings. The private bootstrap file is
the installation manifest and bot-secret source. Its owner/origin fields record installation
input; database-backed configuration is authoritative for later admin-managed settings.
Do not introduce competing live settings in that manifest or hard-coded product defaults.

Future API/bot/worker handlers should call shared application services rather than duplicate
pricing, permissions or transactions. Split the current small model file by domain when
those domains are introduced; unused placeholder service layers are not needed in Phase 1.

## Phase gates

1. Foundation: current scaffold, installation, infrastructure, locks and checks.
2. Backend core: complete domain schema, authentication/RBAC, policy versioning, audit,
   accounting primitives and durable operation/outbox records.
3. Payment/wallet: bot-created order services, payment Mini App functionality, Android SMS,
   review/settlement, wallet, refunds, referral/reseller rules and provider operations.
4. Telegram: actual handlers and all customer flows; frontend completion never settles funds.
5. Admin: full management UI and configuration; phase 3 review services gain their full UI.
6. UI: Persian RTL polish, responsive states, graphics and supported client/emoji fallbacks.
7. Release: end-to-end/concurrency/provider tests, backups and restore, deployment and rollout.

All financial and lifecycle invariants from the specification remain in force. There is
one coordinated public release after all Q/F gates, not a public Phase 1 launch.
