# Phase 5-B1 checkpoint — Admin core operations

Branch `feat/phase5-b1-admin-core-operations` from main `e32fd0f`. Migration head
`0020_admin_core_scope` (one new migration). Scope: object-level authorization, Admin/Role,
customer, service, manual-service, catalog/pricing, inventory, provider/profile and TestOffer
management screens. No orders/payments/support/reporting/backups (Phase 5-B2/B3).

## Scope model (GLOBAL / OWN)
- `role_permissions.scope` (`global` | `own`, DB `CHECK`); every existing grant migrated as
  `global`, so existing roles and the installed owner wildcard keep their exact behavior.
- `access.py`: `permission_scope()` (widest scope over the admin's roles; GLOBAL beats OWN),
  `has_permission()` now means **GLOBAL only**, `customer_scope()` / `CustomerScope`
  (`user_filter()` for queries, `ensure()` for direct IDs). An OWN grant is effective only for
  `SCOPABLE` permissions (`users.read`, `users.block`, `subscriptions.read`,
  `subscriptions.manage`); on any other permission it is ignored, so non-object-aware code can
  never be reached through a scoped role (fail closed; unknown values are impossible by `CHECK`
  and ignored by the resolver). The owner wildcard counts only as GLOBAL for the installed owner.
- Ownership: `customer_assignments` (one current scoped admin per customer, `user_id` PK).
  History lives in the audit (`customer.assigned`). Services inherit access from their customer.
  Unassigned/historical customers are visible only to GLOBAL admins. Only GLOBAL `users.manage`
  can assign/reassign/unassign (compare-and-set on the expected current assignee → stale 409).
  Creator/ownership is never inferred.
- Enforced in domain code and routes: `/admin/customers*`, `/admin/services*`,
  `/admin/subscriptions*` (list/detail/terms/usage/history/disable/enable/manual create),
  `customer-controls/users/{id}/block` (read+write), manual-service options. Out-of-scope and
  nonexistent customers produce identical 404s; counts/search/filters are scoped in SQL.
  Wallet, provider, trial, catalog etc. remain GLOBAL-only (no meaningful resource scope).

## Admin / Role management (`admin_directory.py`, `admin_management_api.py`)
- Add admin: exact numeric ID → resolve an **existing** `TelegramIdentity` (never created, no
  username lookup) → operator confirms identity → create (ID and user must still match). Unknown
  IDs get a Persian "start the bot first" message.
- Rules: non-owner actors can only grant/manage authority they currently hold (permission and
  scope); installed owner cannot be deactivated, re-roled or edited (even by themselves); the
  `owner` role cannot be created, edited, assigned or reproduced; no self role/active changes;
  OWN cannot be upgraded to GLOBAL by an actor holding only OWN; OWN only on scopable codes;
  role edits require the role's current and new authority; `roles.version` and
  `expected_role_ids` make concurrent/stale edits fail with 409 `stale`; deactivation revokes
  open sessions and applies immediately. All changes are audited
  (`admin.created/updated/roles_changed`, `role.created/permission_changed`, `customer.assigned`).

## Customers / services / manual service
- Paginated customer list (exact Telegram ID, exact username, blocked, assignment) and detail,
  with block/unblock via the existing `customer_controls.set_block` and assignment dialog.
- Paginated service list/detail (state, kind, customer, plan, pending provider operation,
  fresh-only remaining bytes, expiry/first-use). Actions reuse `request_disable/enable` only;
  the existing fencing (unresolved operations, exhausted re-enable, first-use start) is
  unchanged. Not exposed: provider usage reset, raw credentials/links, admin-side deletion
  (there is no authoritative admin deletion path — customer-initiated only).
- Manual creation UI: exact ID → identity confirmation → plan list (current, mapped, available)
  → reason → explicit confirmation → the **same** `create_manual_service` pipeline. No wallet
  deduction, no order, no hold, no promotional balance; finite stock consumes exactly one,
  unlimited unchanged; provider Group revalidated at provisioning; service stays On Hold until
  first connection; ownership is the customer. Scoped admins can only target their own customers.
  Documentation note: older handoff wording that called wallet deduction unresolved is
  superseded by this rule.

## Catalog / pricing / inventory / providers / TestOffers
- Existing domains reused unchanged. Plan versions are immutable; the UI publishes a new
  version. Prices typed in tomans are converted ×10 exactly once to integer rials
  (`lib/money.ts`; no floats). Display name vs. internal bytes: help text states that bytes
  (not the «نامحدود» wording) are authoritative.
- Inventory: flat paginated overview, finite/unlimited, additive restock, renewal toggle
  (default off), history; no balance editing.
- Providers: connections read-only (no `secret_ref` or key ever returned — removed from the API
  view), Group refresh from the panel with staleness badge, Profiles bound to fetched active
  Groups only (no manual IDs). Connection creation/credential rotation stays in the secure
  server-side settings path.
- TestOffers: list/create/new version/enable-disable; hourly durations; reset one/all from the
  customer page («ریست کانفیگ تست کاربر»), history retained. `trials.*` is GLOBAL-only.

## Auth hardening
- **Replay fence implemented**: `admin_login_proofs` stores only the SHA-256 digest of the
  verified initData, consumed in the session-creating transaction (PK conflict ⇒ one session);
  expires after freshness window + 60s and is pruned on login. Replay returns the same generic
  401. A reload within the freshness window with a valid cookie is unaffected; losing the cookie
  requires relaunching from Telegram.
- **Login throttling not implemented**: there is no trustworthy client-IP source behind the
  BFF/proxy in this repository, and a global counter would be an easy lockout lever. Recommended
  at ingress (rate limit on `/api/auth`) during release hardening.

## BFF
`/api/admin/[...path]`: explicit (method, path) allow-list (`lib/proxy.ts`), same-origin for
mutations, exact Idempotency-Key format, allow-listed query keys/values, ≤32 KB JSON bodies,
cookie attached server-side, errors reduced to `forbidden|not_found|invalid|unavailable` or
`conflict` + short machine code; no `Set-Cookie`/backend text relayed.

## UX
Mobile: ≤4 primary routes + «بیشتر» drawer; sidebar on desktop; server pagination; filters and
page persisted per tab when returning from detail; specific Persian confirmation dialogs for
destructive/risky changes; one in-flight mutation per form (double-submit guard) with a stable
idempotency key reused only for identical retries.

## Optional improvements implemented
1. Per-tab persisted list filters/page. 2. Double-submit guard + stable Idempotency-Key.
3. Provider Group "last refreshed / stale" indication. (Also: removed `secret_ref` from the
connection API view; help button moved outside `<label>` so fields keep accessible names.)

## Tests
- Backend: `test_admin_core.py` (scope resolution, customer scope/search/count/direct ID,
  block, assignment security/staleness/concurrency, live revocation, identity resolution,
  owner protection, escalation, concurrent role edits, stale role assignment, every `/admin`
  route fail-closed + customer cookies rejected, no secret in provider view, replay fence +
  concurrency), `test_admin_services.py` (scoped manual creation, zero wallet/order/hold,
  finite stock, idempotent replay, concurrent same key, service views, disable scope),
  `test_admin_core_migration.py` (round trip, grants stay global, downgrade guard).
  Pre-existing suites cover catalog immutability/publication race, inventory final-unit and
  stock races, TestOffer reset races, provider Group refresh/revalidation and the manual
  provisioning matrix (disabled/missing Group, provider outage, lost response).
- Web: `npm test --workspace=@flexvpn/admin` (routes/nav, money, payload builders, queries,
  allow-list, BFF against a fake backend incl. error mapping). A throw-away Chromium run with a
  stubbed API (not committed; no DOM test dependency added) exercised mobile drawer, assignment
  stale/double-submit, manual creation payload, toman→rial publication and role OWN scope with
  zero runtime errors.

## Remaining
Phase 5-B2 (payments/SMS/orders/wallet/refunds/discounts/referrals/support/broadcast UIs) and
5-B3 (dashboard metrics, exports, backups, editors/settings console) are untouched. Live
Telegram launch and live PasarGuard behavior remain unverified.
