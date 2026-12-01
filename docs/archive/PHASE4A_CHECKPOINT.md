# Phase 4-A stable checkpoint

Date: 2026-10-09

- Branch: `feat/phase4-a-telegram-core-commerce`
- Original verified base: `17a16d341b3fb60c98396be374bdbdc40dc142f4`
- Resumed WIP checkpoint: `e03bd9295105317df43536d2c9c7100ca8d9ab7c`
- Migration head: `0017_telegram_core_commerce`, directly after `0016_paid_fulfillment`
- Scope: native Telegram customer core/commerce and its payment-only Mini App transport
- Release state: audited release candidate; not deployed, merged, or production-polled
- Audit: see "Phase 4-A release-candidate audit" in `IMPLEMENTATION_STATUS.md` for the defects
  fixed after `5e33ab5`, including the red container CI job this checkpoint did not record

## Completed

- Modular aiogram polling runtime with configuration checks, graceful shutdown, trusted
  private-chat identity middleware, bot-account rejection and shared FSM/navigation policy.
- First-only Persian welcome, live mandatory-channel gate/recheck, dynamic dashboard/menu,
  conditional TestOffer and server-side stale callback revalidation.
- Existing catalog/order/payment, compact services, renewal, auto-renew, new-gift purchase,
  wallet, referral, account, configured guides and configured support services exposed without
  duplicating provider, settlement, ledger, gift or fulfillment pipelines.
- Presentation-only service labels with trim/NFKC/case-insensitive comparison, generated labels,
  per-customer non-deleted uniqueness, adjusted proposal confirmation and tombstone release.
- Semantic Emoji Registry with 25 keys, Unicode fallback, retained premium mapping/master
  switch, Telegram entity extraction, `bot_appearance.manage` checks on every admin action and
  append-only appearance audit events.
- Deterministic dashboard projection and synthetic light London Blue preview at
  `docs/phase4a_dashboard_preview.svg`.
- Payment result: the customer checks status in the bot with «بررسی وضعیت پرداخت»; proactive
  result notification needs the Phase 4-B delivery consumer. «پرداخت» funds wallet-first
  (promotional, then cash, then bank remainder) and issues a fresh bank attempt after an
  expired window.
- Payment-only transport: server-side Telegram initData HMAC/freshness validation, existing
  verified customer resolution, purchaser ownership check, one-time proof exchange, short-lived
  order/payment-attempt session, digest-only persistence and revalidation on each operation.
  The Next.js BFF stores the server credential in a Secure HttpOnly SameSite=Strict cookie;
  checkout and receipt requests are pinned to that session and expose no credential to client
  JavaScript. `public_token` is bootstrap material only and cannot authorize payment reads.
- Migration/model agreement for `TelegramCustomerState`, `ServicePresentation`,
  `ServiceLabelProposal`, `BotAppearanceSetting`, `SemanticEmoji`, `BotAppearanceEvent` and
  `CustomerPaymentSession`.

## Security behavior verified

Focused tests cover valid owner, wrong Telegram user/owner, invalid and expired initData,
one-time initData replay, expired/tampered session, order mismatch, payment-attempt mismatch,
cross-customer checkout/receipt denial, session-pinned status/receipt behavior, public-token-only
denial, Secure HttpOnly cookie attributes, cookie clearing on expiry/401, same-origin mutation
checks and receipt forwarding without server-token disclosure. Browser state never settles or
fabricates financial success; existing checkout, receipt, settlement and fulfillment services
remain authoritative.

## Schema and changed surfaces

- Runtime/domain presentation: `backend/src/flexvpn/bot.py`, `telegram_bot/`,
  `bot_appearance.py`, `service_labels.py`, `access.py`, `refunds.py`.
- Payment transport: `customer_payment_sessions.py`, `customer_payment_api.py`, `api.py`,
  `settings.py`, `apps/payment/app/`, `apps/payment/tests/bff-security.mjs`, and `compose.yaml`.
- Persistence: `models.py` and
  `migrations/versions/0017_telegram_core_commerce.py`; old migrations were not edited.
- Verification: `test_phase4a_bot.py`, `test_customer_payment_sessions.py`,
  `test_telegram_migration.py` and migration-head compatibility assertions.
- Documentation: this checkpoint, architecture/status/traceability updates and the SVG preview.

## Validation completed

- PostgreSQL 17.11 disposable database:
  - payment-session and Phase 4-A migration tests: **12 passed**;
  - Phase 4-A bot/domain/aiogram tests: **21 passed**;
  - historical migration regressions: **24 passed**;
  - existing checkout/receipt/membership regressions: **25 passed**.
  - Total distinct focused backend/migration/regression tests: **82 passed**.
- Migration validation included 0016→0017, downgrade/re-upgrade, seed/permission/trigger checks
  and `alembic check` model agreement.
- Ruff: changed Python scope **passed**; 37 files already formatted.
- Mypy: strict focused validation **passed**, 19 source files.
- Payment web: focused BFF security integration **passed**; TypeScript **passed**; ESLint
  **passed**; production Next.js build **passed** with build-time type checking.
- One existing Starlette/httpx deprecation warning remains non-failing.

## Confirmed contracts preserved

- Service labels are FlexVPN presentation only and unique only among the same customer's
  non-deleted services. Different customers may reuse them. Deleted services release them.
  Provider/PasarGuard deterministic usernames (`fx_<hash>`), reconciliation, idempotency and
  financial/provider history never change.
- Phase 4-A gift UI supports only a new gift purchase to an existing verified Telegram identity
  resolved by numeric ID or username. Raw links, subscription UUIDs and provider usernames are
  never target proof.
- Gift renewal UI is deferred because no authoritative `CurrentGiftLink` registry/lifecycle
  exists; `VerifiedGiftRenewalTarget` / `CurrentGiftLink` boundaries remain unchanged.
- Wallet cash and promotional/gift balances remain ledger-backed and distinct. No direct wallet
  funding/payment/settlement kind was invented. “درخواست شارژ حساب” only opens configured
  support; without a valid contact the UI reports direct charging unavailable.
- Membership, TestOffer availability, order ownership and emoji permission are checked against
  current backend state; button visibility and stale callbacks are never authorization.
- Cross-Group renewal, provider identity, inventory, holds, ledger, outbox, audit, settlement,
  first-connection and fulfillment semantics remain owned by existing Phase 2/3 services.

## Intentionally deferred

- Gift renewal/current-link rotation/replacement/deletion lifecycle.
- Direct wallet-funding backend.
- Full support tickets/history/media/assignment/reply/close/reopen.
- Generic Telegram outbox delivery consumer, notifications and broadcasts.
- Full QR/import/config rotation/delete/timeline features.
- Admin web/Mini App management, general customer Mini App and x-ui.
- Deployment, production polling, real Telegram-client/API tests, production payment/provider
  operations, Phase 4-B and Phase 5.

## Environment-unverified items and blockers

No material product/security/accounting/provider ambiguity remains for this checkpoint.
Production Telegram behavior, deployed HTTPS/cookie behavior and live provider/payment
integration remain intentionally environment-unverified. They are release/integration work, not
silent assumptions or blockers to this local source checkpoint.
