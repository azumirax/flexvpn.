# Phase 4-B checkpoint — notifications, support and service lifecycle

Date: 2026-10-10

- Branch: `feat/phase4-b-notifications-support-service-lifecycle`
- Base: `ec49ecd3801f931ac56c9117c7a88df1b8409246` (main after Phase 4-A, post-merge CI #85 green)
- Migration head: `0019_renewal_codes`, after `0018_notify_support_lifecycle` and `0017_telegram_core_commerce`
- Release state: implemented and locally validated source checkpoint; not deployed, merged,
  polled against real Telegram, or exercised against a live PasarGuard panel

## Implemented

| Area | Result |
| --- | --- |
| Telegram delivery | `telegram_delivery.py` consumes existing outbox intents inside the bot process. Per-recipient `notification_deliveries` ledger (unique per event+recipient), committed `sending` before the network call, `sent` only with a Telegram message ID, expired `sending` → `uncertain` (never resent). Permanent/retryable/flood classification, 5-attempt bounded backoff, batch pause on `retry_after`. |
| Notification catalog | `notifications.py` maps existing and new intents to recipients and templates: payment confirmed, fulfillment delayed, service ready, renewal/auto-renew succeeded, renewal-while-disabled, TestOffer ready/expired, first activation, traffic/time warnings, traffic exhausted, expired, auto-renew waiting balance/confirmation/plan unavailable/sold out/admin paused, gift purchaser/recipient, refund updates, referral commission, ticket reply/close, service deleted. Gift and auto-renew payments are not double-notified. Admin notices: receipt review (with on-demand receipt file), unresolved credit, SMS device/parser, fulfillment delay/manual review, re-enable review, presale availability, membership errors, revocation review, new ticket messages (assignee first). |
| Templates | `notification_templates.py`: default semi-formal Persian copy, per-event variable allowlists, mandatory flags. Overrides use versioned `CustomerConfiguration(kind="notifications")` with `notification_settings.manage`; `GET /admin/customer-controls/notification-templates` (read permission) and `POST /admin/customer-controls/notifications` (session + CSRF + idempotency) are the Phase 5 boundary. |
| Warnings | Existing `subscription_alerts` policy unchanged (80/90 %, 24 h/6 h, highest/most urgent only, once per cycle). Added: exhaustion sends one `traffic_exhausted` notice and silently consumes crossed usage thresholds; elapsed validity sends one `expired`/`test_expired` notice per cycle (bounded to the last 7 days, restricted services excluded). |
| Support tickets | `support.py` + customer/admin routers: categories, text and private attachments (content-sniffed JPEG/PNG/WebP/PDF ≤10 MB, sanitized display names), history, close, 7-day reopen, three-open cap, duplicate-update idempotency, admin queues (waiting/mine/unassigned/closed), customer context (identity, block state, services, recent orders, wallet only with `wallet_admin.read`), assign, priority, reply, close/reopen with optimistic version checks and audit. New permissions `support_tickets.read` / `support_tickets.manage`. |
| Broadcasts | Existing job/expansion/buyer semantics kept; text API unchanged. Telegram admin flow: audience with live counts → compose in own chat → exact copy preview → confirm copy or forward (forward offered for forwarded posts; protected content refused) → durable progress (sent/failed/skipped/queued). Source must be the authorizing admin's private chat. Expansion is also consumed by the bot's delivery loop. |
| Service presentation | Service detail adds link rotation (below), link + one-tap copy (`copy_text`), in-memory QR (deletable message), customer-safe timeline, permanent deletion with explicit warnings (permanent, remaining access lost, refund forfeited, gift purchaser's rights forfeited) and in-flight order/operation blockers. TestOffers hide renew/auto-renew. |
| Revocation | `service_revocations` retained tombstone (state, term, last remaining bytes, expiry; immutable evidence trigger). Worker executor under the existing provider-mutation switch: per-subscription advisory mutex, waits for unresolved operations, reads frozen binding identity, deletes only an owned account, confirms absence by read-back (lost response reconciles, no blind repeat), ownership conflict → manual review + admin notice. |
| Late payment | Payment status offers «واریز خارج از زمان» only inside the policy late window for the purchaser's latest expired attempt; creates the existing late claim and accepts a content-validated receipt as `submission_type="late"` for manual review. Old amount is not reacquired; «پرداخت جدید» creates a separate attempt. |
| Admin panel | «پنل مدیریت» replaces the emoji shortcut when any panel permission exists; tickets, broadcasts and emoji management shown per permission and rechecked in every handler. |

## Validation

Validation (local PostgreSQL 16.15 and Redis; CI uses PostgreSQL 17):

- Backend full suite after the final (link-rotation) changes: **1294 passed** (2 existing
  deprecation warnings). Focused Phase 4-B tests: **67** (notifications 16, support/admin API 10,
  broadcast/service lifecycle 11, Telegram handlers/late payment 14, link rotation 14,
  migration 2).
- `uv sync --frozen`, `uv lock --check`; Ruff check and format check (174 files); strict mypy
  (106 source files) — all passed. New dependency: `segno` 1.6.6 (pure-Python QR, no transitive
  dependencies), pinned in `uv.lock`.
- Alembic: empty disposable database upgrade → check → downgrade base → upgrade → check, head
  `0018_notify_support_lifecycle`, no drift; 0017↔0018 round trip and guarded downgrade tested.
- Installed wheel outside the checkout: readiness probe (database, schema, Redis) true; router
  build and in-memory QR generation from the wheel succeeded.
- `docker compose config --quiet` passed. Image build could not complete in this sandbox:
  pip inside the build container rejects the sandbox's TLS-intercepting proxy certificate.
  Container smoke is left to CI.
- Web: no web files changed; web checks not re-run.

## Access-link rotation

Implemented as a `rotate_link` `ProviderOperation` (no term) executed by the existing provider
worker; the Telegram handler only records the intent. Provider behavior was verified against the official v5.4.1 source (tag `v5.4.1`, commit `b56ffe3`):
`POST /api/user/by-id/{id}/revoke_sub` sets `sub_revoked_at`, regenerates vmess/vless/trojan/
shadowsocks/hysteria credentials and leaves limit, expiry, groups and status untouched; token
validation rejects a token when `sub_revoked_at > token created_at`, where the token time is
`ceil(time.time())` — so a link minted in the same wall-clock second just before the revoke
can stay valid. `UserResponse` exposes `proxy_settings` but not `sub_revoked_at`.

- Customer: service detail «تغییر لینک» → confirmation with the required warning → owner-only,
  membership-gated intent keyed by the confirmation message (double taps and redelivered
  updates replay), at most one unresolved provider operation per service (concurrent requests
  join the same rotation), three rotations per service per 24 h.
- Worker: verifies the frozen binding identity, commits SHA-256 digests of the current
  credentials plus entitlement in `link_rotations` *before* the single `revoke_sub` call, then
  reads back. Rotation is proven only when every core credential digest changed and limit,
  expiry, groups, on-hold duration and reset strategy are unchanged; a changed subscription URL
  is never proof. After a lost response the next pass only reads: all changed → succeeded;
  none changed → failed (customer told the old link still works and may retry); mixed or
  entitlement drift → stays `uncertain`, and after five reconciliations admins with
  `subscriptions.manage` are notified. `revoke_sub` is never called twice for one intent; a
  definite 4xx fails the intent without retry.
- Success: FlexVPN subscription state, terms, orders, ledger, auto-renew and inventory are
  untouched; the owner is notified and fetches the fresh link/QR live via «نمایش لینک جدید».
  Links and raw credentials are never stored or logged; the timeline shows «تغییر لینک».
- Not live-tested against a real panel; old-link rejection is covered by the source contract
  and synthetic tests only.

## Deferred — owner decision required

None outstanding for gift renewal (see the implemented section below).

## Other limits

- Real Telegram API/polling, deployed HTTPS and live provider/payment operations were not
  exercised. Telegram inline buttons cannot open custom client schemes, so OS client import
  buttons still require an HTTPS redirect design.
- Telegram admin approval/rejection of receipts stays in the Phase 5 Admin Web; the bot only
  notifies and shows the evidence file to authorized reviewers.

## Gift renewal by one-time renewal code (implemented)

Supersedes the earlier current-link/registry design: no subscription, config or provider link is
asked for, parsed or stored.

- **Issue/revoke** (`renewal_codes.py`, owner-only, «دریافت کد تمدید هدیه» in service detail for
  paid services): 120-bit random code, only its SHA-256 digest is stored (`renewal_codes`,
  migration `0019_renewal_codes`); the raw code is shown once. TTL is 48 hours. Issuing revokes
  the previous unused code for that service (partial unique index allows one active code per
  service); the owner can revoke an unused code from the issue screen.
- **Authorization scope**: the code only selects the target service for a gift renewal. It gives
  the purchaser no link/QR/config/history/rotation/rename/delete/auto-renew rights and does not
  transfer ownership.
- **Redeem** («تمدید هدیه با کد» in the buy menu): resolve → safe confirmation (service label,
  verified owner identity) → plan list restricted to the service's Group → price/renewal-behavior
  preview → order. Plans, current ProductVersion price, exact-Group check, inventory and the
  renewal planner are the existing `orders.create_order` path; cross-Group is blocked before
  funding. Purchaser and beneficiary stay distinct (`GiftConfirmation`, `ServiceOrder`).
- **Consumption boundary**: previews never consume the code. It is revalidated
  (`CurrentGiftLink.is_current`) and atomically bound to the new order
  (`CurrentGiftLink.consume`, conditional UPDATE under the pipeline lock) in the same
  transaction as order creation, after every other check passed. A failed validation rolls back
  and leaves the code usable; a second purchaser or replay after binding fails closed. A repeated
  confirmation (same per-screen nonce key) replays the same order via `execute_once`. An abandoned
  unpaid order keeps its code bound; the owner issues a new one.
- **Notifications**: existing `gift.*` outbox intents notify purchaser and beneficiary; they
  contain no code or link.
- Tests: `test_renewal_codes.py` (lifecycle, security, concurrency, notifications) and
  `test_phase4b_bot.py` (screens). Not live-tested against Telegram or PasarGuard.
