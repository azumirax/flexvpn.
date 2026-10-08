# Phase 4-A resumable checkpoint

Date: 2026-10-08

- Branch: `feat/phase4-a-telegram-core-commerce`
- Original verified base: `17a16d341b3fb60c98396be374bdbdc40dc142f4`
- Checkpoint type: intentionally incomplete WIP; no production polling, deployment, PR, or merge
- Intended migration head: `0017_telegram_core_commerce`, directly after `0016_paid_fulfillment`

## Implemented so far

- Replaced the configuration-only bot shell with an aiogram polling runtime, modular routers,
  trusted private-chat identity middleware, graceful resource shutdown, bounded callbacks, and
  a shared Persian navigation/UI policy.
- Added first-start state, live mandatory-channel checks, a dynamic Persian main menu, a
  database-backed dashboard projection, catalog/order/payment handoff, compact service views,
  duration-first renewal entry, auto-renew controls, new-gift purchase, wallet/account/referral,
  configured guides/support, and stale TestOffer revalidation. Existing domain services are
  called instead of duplicating financial, provider, gift, renewal, or fulfillment pipelines.
- Added durable customer-only service presentation labels with normalized per-customer live
  uniqueness, conflict proposals requiring confirmation, random fallback labels, and release on
  voluntary deletion. Provider bindings and deterministic `fx_<hash>` usernames are untouched.
- Added the semantic emoji registry, master switch, Unicode fallbacks, Telegram Custom Emoji
  entity extraction, granular `bot_appearance.manage` authorization, audit events, and the
  Telegram-only authorized management flow.
- Drafted the minimal payment-only Mini App transport: Telegram initData verification, existing
  identity and order-owner checks, digest-only short-lived order/attempt sessions, payment-only
  backend routes, and a Next.js BFF using a Secure HttpOnly order-session cookie. The Mini App
  exposes checkout/status/receipt functions only and delegates to existing payment services.

The secure payment transport is **not complete or checkpoint-verified yet**. Its PostgreSQL
security tests were authored but could not be executed here, and the Next.js BFF/UI has not had
TypeScript, lint, or production-build validation. Treat the transport as partial WIP until those
checks and a focused security review pass.

## Changed surface

- Runtime/presentation: `backend/src/flexvpn/bot.py`, `telegram_bot/`,
  `bot_appearance.py`, `service_labels.py`, `access.py`, `refunds.py`.
- Payment transport: `customer_payment_sessions.py`, `customer_payment_api.py`, `api.py`,
  `settings.py`, `apps/payment/app/`, and `compose.yaml`.
- Schema/models: `models.py` and new migration
  `migrations/versions/0017_telegram_core_commerce.py`; models include
  `TelegramCustomerState`, `ServicePresentation`, `ServiceLabelProposal`,
  `BotAppearanceSetting`, `SemanticEmoji`, `BotAppearanceEvent`, and
  `CustomerPaymentSession`. Migration-head assertions in affected migration tests now target
  `0017_telegram_core_commerce`.
- Focused tests: `test_phase4a_bot.py`, `test_customer_payment_sessions.py`, and
  `test_telegram_migration.py`.

## Checks run at checkpoint

- Ruff check over the 23 directly changed/new Phase 4-A Python files: passed.
- Ruff formatting check over the same 23 files: passed (`23 files already formatted`).
- Focused mypy over 19 bot/payment/label source files: passed with no issues. A temporary local
  `jdatetime` import stub outside the repository was needed because the locked package was not in
  the local cache.
- Eight dependency-light focused tests covering navigation, menu conditionals, membership
  recheck behavior, malformed/bounded callbacks, payment handoff scoping, deterministic dashboard
  rendering, Custom Emoji extraction, and invalid/expired initData: `8 passed`, one existing
  Starlette/httpx deprecation warning.
- PostgreSQL integration/migration/security tests were not run: this workspace has no local
  PostgreSQL server or container image, and managed network/proxy access is unavailable.
- Web lint/typecheck/build were not run because workspace Node dependencies are not installed and
  network access is unavailable. No dependency or proxy workaround was attempted.

## Confirmed architecture decisions

- A service display label is a FlexVPN presentation field. It is unique only among the same
  customer's non-deleted services after trim/NFKC/case-insensitive normalization. Other customers
  may reuse it; tombstoned services release it; conflicts receive a short suffixed proposal that
  must be shown and confirmed. It never changes the deterministic PasarGuard/provider username,
  reconciliation identity, idempotency, or history.
- Phase 4-A includes only **new gift purchase** through verified Telegram numeric-ID/username
  resolution. Gift renewal UI, placeholders, raw link registries, and a `CurrentGiftLink` resolver
  are deferred because no authoritative current-link lifecycle exists. Raw URLs, UUIDs, provider
  usernames, and stale links are never target proof.
- Wallet cash and promotional balances remain ledger-backed and distinct. Phase 4-A invents no
  wallet-funding/payment/settlement path. When configured, “درخواست شارژ حساب” only opens the
  existing support contact; otherwise direct charging is reported unavailable.
- The approved payment-only transport must validate Telegram initData server-side, resolve an
  existing verified FlexVPN customer, verify order ownership, issue a short-lived session scoped
  to exactly one order/payment attempt, permit payment-only operations, and reuse current checkout
  and receipt services. `public_token` alone is never ownership or authorization. Invalid,
  expired, replayed, wrong-owner, or mismatched proof/session combinations must fail closed.
- Button visibility is not authorization. Membership, TestOffer availability, ownership, and
  emoji-management permission must be revalidated against current backend state on actions.
- Phase 4-A does not add a general customer Mini App, full ticketing, broad Telegram outbox
  delivery, broadcasts, admin web UI, raw subscription-link lifecycle, or new financial/provider
  pipelines.

## Remaining work

- Execute and repair, if needed, the authored PostgreSQL Phase 4-A, payment-session security, and
  migration tests; run only necessary affected-domain regressions.
- Complete focused review/validation of the partial payment transport, including valid owner,
  wrong user, expiry, invalid initData, replay, mismatch, BFF cookie behavior, receipt forwarding,
  TypeScript/lint, and production build. It must remain payment-only.
- Exercise handlers with mocked aiogram events for first/later `/start`, identity ingress,
  membership error/stale callbacks, navigation/FSM exits, and malformed callbacks.
- Generate the deterministic dashboard preview artifact and update status/traceability docs after
  verified behavior is known.
- Review all customer copy and callback flows end-to-end, then run the requested focused
  regressions and create a non-WIP stable Phase 4-A checkpoint. Do not start Phase 4-B.

## Exact blockers

The current environment has no usable PostgreSQL service/container image, lacks the locked
`jdatetime` artifact and Node workspace installation, and managed network access is unavailable.
Therefore database-backed security/migration tests and web validation cannot currently be run.
No product ambiguity is being resolved in this checkpoint; implementation stopped on request.
