# Phase 5-A checkpoint — Admin Telegram Mini App foundation

Branch `feat/phase5-a-admin-foundation` from main `bd1afd15b741d43507c0e55e5f94de736798cd2e`.
No migration. Scope: authentication, session, shell, permission-aware navigation, read-only
audit viewer. No Phase 5-B management screens or metrics.

## Authentication boundary
- `POST /admin/auth/telegram` (`admin_console_api.py`) is the only unauthenticated admin route.
  It requires exact allowed Origin + `X-FlexVPN-CSRF`, verifies initData with the existing
  `verify_telegram_init_data` (HMAC with the bot-token-derived secret, `auth_date` freshness,
  malformed/duplicate/missing-hash rejection, valid positive user ID, bots rejected), then looks
  up an **existing** active admin/user for that Telegram ID. No admin is ever created; unknown,
  non-admin, inactive and invalid proofs all return the same 401.
- The result is a `VerifiedAdminPrincipal` handed to the existing `create_admin_session`
  (digest-only storage, expiry, revocation, audited). The cookie is `__Host-flexvpn_admin_session`
  (Secure, HttpOnly, SameSite=Strict, Path=/, no Domain); response is 204 with no body.
- The Next.js BFF relays only that Set-Cookie and forwards the cookie server-side for
  `/api/me`, `/api/audit`, `/api/logout`. Backend errors are mapped to generic codes; a 401 clears
  the cookie. initData is not used again after the session exists.
- initData replay inside its 5-minute window is not recorded (no migration); a replay only yields
  a session for the same already-authorized admin. A replay ledger can be added later if wanted.

## RBAC
- `effective_access` (access.py) returns the current permission set and owner flag using the same
  rules as `has_permission`; `/admin/me` exposes it for navigation. Every endpoint re-checks
  (`/admin/audit` → `audit.read`); role/permission/activation changes apply to live sessions.
- Route metadata lives in `apps/admin/lib/routes.ts` (presentation only). A backend test asserts
  its permission codes exist in `PermissionCode`, and that `AUDIT_ACTIONS` equals `AuditAction`.

## Shell and viewer
- Mobile: top bar, bottom navigation of implemented routes (dashboard, audit, profile); ≥900px:
  sidebar. Light London Blue glass styling, RTL. Reusable `StateCard` (no-Telegram, denied,
  expired, forbidden, error), `Skeleton`, `HelpTip`.
- Audit viewer: newest first, server pagination (page_size ≤ 50, page ≤ 10000), filters by
  action and date range, safe fields (action, actor kind/username, target type, 8-char target
  reference, time). Read-only; no payloads, IDs of sessions, or credentials.
- Bot: «وب‌اپ مدیریت» web-app button, shown only when the user is an active admin holding at
  least one permission. Visibility is UX only; the Mini App re-authenticates.
- Cache: BFF/API responses `no-store`; CSP `frame-ancestors 'self' https://web.telegram.org`.

## Tests
- Backend: `tests/test_admin_console.py` (+ updated route-surface check in
  `test_admin_sessions.py`).
- Web: `npm test --workspace=@flexvpn/admin` runs logic tests (routes, audit helpers, bootstrap
  state machine) and a BFF security test against a fake backend (CI step added).

## Deferred to Phase 5-B (dependencies)
- **Object-level / own-resource scope primitive is absent** from RBAC (role→permission only). It
  must be designed in the backend before scoped sub-admin screens; no frontend filtering workaround.
- Dashboard metrics, all management screens, Admin/Role editor, receipt review UI, provider
  groups UI, export, settings.
- Failed-login throttling/audit for the ingress (generic 401 only for now).
- Live verification inside Telegram (button launch, desktop/web embedding).
