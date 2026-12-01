# Cross-phase bug audit — 2026-10-11

Branch `fix/cross-phase-quality-audit` from main `b01331b` (PR #26 merge; main CI #123 green).
Scope: implemented behavior from Phase 1 through Phase 5-B2B. Method: risk-focused source review
of money, access, private data, entitlements and irreversible paths; cheap mechanical checks
(Admin UI call paths vs BFF allow-list vs backend routes); a reproduction test before each
nontrivial fix. No migration, permission code, dependency or policy was added.

## Confirmed defects fixed

| ID | Sev. | Phase | Defect and root cause | Files changed | Verification |
| --- | --- | --- | --- | --- | --- |
| A1 (Q-B1) | P1 privacy/RBAC | 4-B / 5-B2B | Native Telegram ticket view listed the customer's recent **orders and amounts** and **services** to any admin holding only `support.tickets.read`. `_customer_context` gated only the wallet. Now orders need a GLOBAL `orders.read`, services need `subscriptions.read` inside the admin's customer scope (OWN = assigned customers), wallet keeps `wallet.admin.read`; a denied section is not queried (`None`) and the bot omits it. Identity, active/blocked state and ticket behavior unchanged. Released service labels are no longer shown (matches Web). | `backend/src/flexvpn/support.py`, `telegram_bot/routers/admin_panel.py` | `test_phase4b_support.py::test_ticket_customer_context_requires_each_section_read_grant` (support-only denied, granted allowed, OWN out-of-scope denied then assigned allowed, `orders.read` revoked denied) |
| A2 | P2 payment flow | 3-C / 4-A | A customer whose receipt arrived **inside** the normal window was shown `expired` once the deadline passed (Mini App: «مهلت پرداخت به پایان رسیده است … پرداخت دوباره»), with `late_payment_applicable`; after the SMS grace the bot offered «واریز خارج از زمان» and «پرداخت جدید» while that receipt's manual review was still open — an invitation to pay twice. `create_late_claim` also force-expired the attempt, cutting the §4.1 SMS grace short. Root cause: state derived from deadline/attempt status only, ignoring `evidence_submitted_at` and the undecided review (spec §4.2: manual review pending → pending-review state + support). | `backend/src/flexvpn/payments.py` (`read_checkout`, `create_late_claim`), `telegram_bot/operations.py` (`_late_attempt`) | `test_payments.py::test_timely_receipt_stays_in_review_after_deadline` (failed before the fix with `'expired'`); payment/SMS/checkout/bot suites 168 passed |
| A3 | P3 money display | 5-B1 | Admin catalog page rendered prices with a flooring formatter, so a non-whole-toman price (e.g. 500,001 rials) displayed as 50,000 tomans; the backend accepts any integer rial. | `apps/admin/app/catalog/products/[id]/page.tsx`, `apps/admin/lib/money.ts` | Existing `formatTomanExact` assertions in `admin-web.mjs`; lint, typecheck, build |

## Reviewed with no confirmed issue

| Phase / subsystem | Reviewed |
| --- | --- |
| 1 Foundation | Install wizard/owner bootstrap (advisory lock, idempotent retry, no secret echo), CI wiring, readiness |
| 2 Identity/RBAC | `access.py` scope model (OWN only for scopable codes; wildcard only for installed owner), `require_admin_scope` call sites, customer directory/assignment, Telegram admin resolution |
| 2 Ledger/wallet | Balance query, lock ordering/revision fence, manual grant/zeroing (balanced entries, idempotent) |
| 3 Payments | Mini App session exchange (HMAC, age, replay digest, ownership), receipt relay, review decisions (permission per outcome, locks, single winner, evidence single-use), inventory reserve/release/consume, SMS gateway auth/dedup |
| 3 Commerce | Referral attribution/commission base, auto-renew evaluation (pause gates, once-per-cycle notices, full-wallet only), renewal planner (active/On Hold/expired/disabled), refund eligibility, gift renewal codes |
| 4-A/4-B Telegram | Customer service ownership/isolation, callback 64-byte bound, support ticket lifecycle/notifications (assignee-only, fresh permission at send), broadcasts (own-chat source), Jalali/toman formatting |
| 5 Admin Web / Flex OS / Quick Ops | Every Admin UI API path matched against the BFF allow-list and every allow-listed path against a backend route (182 operations); query keys; receipt/attachment relays; Spotlight permission/scope gating; quick-ops customer/review/wallet cards |

## Not defects (recorded separately)

- **Q-T1, Q-T2, Q-T3** remain owner questions; not changed.
- Bot purchase uses COMBINED funding without a cash/bonus/combined chooser (Q33–Q35 customer
  UI, Phase 6). Renewal preview shows unknown remaining traffic for non-active services.
- Mini App countdown, late-claim/new-purchase/support actions and F16 friction are deferred
  (§4.2 future UX); A2 only corrects the state the current view reports.
- Support settings/thresholds last-write-wins (documented B2B limitation).
- Not run here: live Telegram/PasarGuard/SMS phone, real devices/WebKit, container build
  (left to CI). No browser screenshot run: A3 changes only a formatter call (typecheck/build).
