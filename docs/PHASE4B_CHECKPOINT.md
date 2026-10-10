# Phase 4-B checkpoint — notifications, support and service lifecycle

Date: 2026-10-10

- Branch: `feat/phase4-b-notifications-support-service-lifecycle`
- Base: `ec49ecd3801f931ac56c9117c7a88df1b8409246` (main after Phase 4-A, post-merge CI #85 green)
- Migration head: `0018_notify_support_lifecycle`, directly after `0017_telegram_core_commerce`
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
| Service presentation | Service detail adds link + one-tap copy (`copy_text`), in-memory QR (deletable message), customer-safe timeline, permanent deletion with explicit warnings (permanent, remaining access lost, refund forfeited, gift purchaser's rights forfeited) and in-flight order/operation blockers. TestOffers hide renew/auto-renew. |
| Revocation | `service_revocations` retained tombstone (state, term, last remaining bytes, expiry; immutable evidence trigger). Worker executor under the existing provider-mutation switch: per-subscription advisory mutex, waits for unresolved operations, reads frozen binding identity, deletes only an owned account, confirms absence by read-back (lost response reconciles, no blind repeat), ownership conflict → manual review + admin notice. |
| Late payment | Payment status offers «واریز خارج از زمان» only inside the policy late window for the purchaser's latest expired attempt; creates the existing late claim and accepts a content-validated receipt as `submission_type="late"` for manual review. Old amount is not reacquired; «پرداخت جدید» creates a separate attempt. |
| Admin panel | «پنل مدیریت» replaces the emoji shortcut when any panel permission exists; tickets, broadcasts and emoji management shown per permission and rechecked in every handler. |

## Validation

Validation (local PostgreSQL 16.15 and Redis; CI uses PostgreSQL 17):

- Backend full suite run once after final code changes: **1280 passed** (2 existing
  deprecation warnings). Focused Phase 4-B tests: **53** (notifications 16, support/admin API 10,
  broadcast/service lifecycle 11, Telegram handlers/late payment 14, migration 2).
- `uv sync --frozen`, `uv lock --check`; Ruff check and format check (172 files); strict mypy
  (105 source files) — all passed. New dependency: `segno` 1.6.6 (pure-Python QR, no transitive
  dependencies), pinned in `uv.lock`.
- Alembic: empty disposable database upgrade → check → downgrade base → upgrade → check, head
  `0018_notify_support_lifecycle`, no drift; 0017↔0018 round trip and guarded downgrade tested.
- Installed wheel outside the checkout: readiness probe (database, schema, Redis) true; router
  build and in-memory QR generation from the wheel succeeded.
- `docker compose config --quiet` passed. Image build could not complete in this sandbox:
  pip inside the build container rejects the sandbox's TLS-intercepting proxy certificate.
  Container smoke is left to CI.
- Web: no web files changed; web checks not re-run.

## Deferred — owner decision required

1. **Access-link rotation/reset.** The adapter has no `revoke_sub` operation and the PasarGuard
   contract classifies rotation as VERIFIED_NEEDS_CONTROLLED_TEST (old-link rejection, proxy-key
   effects, lost-response recovery are unproven; URLs are not stable across reads, so a lost
   rotation response cannot be reconciled deterministically). Not implemented.
2. **Gift renewal.** No authoritative current-link registry exists; links are fetched live and
   never persisted. `VerifiedGiftRenewalTarget`/`CurrentGiftLink` boundaries are unchanged.

## Other limits

- Real Telegram API/polling, deployed HTTPS and live provider/payment operations were not
  exercised. Telegram inline buttons cannot open custom client schemes, so OS client import
  buttons still require an HTTPS redirect design.
- Telegram admin approval/rejection of receipts stays in the Phase 5 Admin Web; the bot only
  notifies and shows the evidence file to authorized reviewers.
