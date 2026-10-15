# Admin Web (Flex OS) audit — P4 addendum (2026-10-15)

Scope: every implemented Admin route and workflow, its backend integration, Back navigation,
permissions, confirmations and data handling. Branch `claude/flexvpn-p4-installer-admin-uyno61`
(PR #35). Evidence: `docs/QUALITY_PERFORMANCE_PHASE_PLAN.md` §8 P4-E. Nothing deployed; no live
PasarGuard, payment or database was contacted.

## 1. How coverage was established

| Check | Method | Result |
| --- | --- | --- |
| Routes | every `apps/admin/app/**/page.tsx` (table §4) | 59 pages (47 registry sections plus nested detail/create pages) |
| Backend ↔ BFF | all FastAPI routers introspected (209 distinct `/admin` operations), each tested against `lib/proxy.ts` | 164 proxied, 10 served by dedicated relays (auth, me, audit, assets, receipts, attachments, backup download, report export), 35 not exposed — decisions in §3 |
| UI ↔ BFF | all 137 `/api/admin` call sites (method + path) tested against the allow-list | 0 calls the BFF would reject |
| Internal links | every literal `href` matched against the route table | 0 dead links |
| Permissions | pages with mutations checked for permission-gated controls; create pages checked for deep links | 1 gap fixed (L1) |
| Confirmations | every mutation checked for a confirmation, sticky save bar or explicit form submit | 2 gaps fixed (M6) |
| Number handling | every `Number()`/`parseInt` in pages reviewed; money stays in `lib/money` (unit-tested) | 1 defect fixed (M5) |
| Security sinks | `dangerouslySetInnerHTML`, redirects, `window.open`, `eval` | only the constant theme boot script |
| Browser | Playwright (Chromium emulation, Android/iOS-like viewports, simulated Telegram host, both themes): `flex-os-visual.mjs`, `b3-visual.mjs`, `b2b-visual.mjs` | see `QUALITY_PERFORMANCE_PHASE_PLAN.md` §8 P4-E |

## 2. Findings by severity

| ID | Severity | Finding | Status |
| --- | --- | --- | --- |
| H1 | High | PasarGuard connections could not be created or edited from the Admin (no form; the BFF refused `POST providers/connections` and `…/details`), while the installer guide tells the owner to create the connection in the Admin: provider setup was a dead end. | **Fixed**: connection editor (name, HTTPS panel URL, enabled) as an in-page editor with unsaved-change guard and confirmation. The API key never reaches the browser: the fixed server-side reference `secret://pasarguard/e2-test` is sent and the server resolves it only for the panel URL saved on the server. The one-active-connection rule is shown before saving; a setup path (connection → Groups → profile → plan/test offer) is shown until complete |
| H2 | High | Back missing or looping (U06): push-style Back links, in-page editors without history, no Back on top-level sections, deep links leaving the Admin. | **Fixed**: one Back rule everywhere; Back on every page except Home (top-level sections fall back to Home) |
| M1 | Medium | Provider failures (HTTP 503 with `auth_configuration`, `timeout`, …) were shown as one generic message. | **Fixed**: the BFF relays only short machine codes; Persian explanations (e.g. the URL must match `sudo flexvpn config set-pasarguard`) |
| M2 | Medium | Mission Control's "uncertain provider operations" opened the unfiltered services list; those operations could not be found. | **Fixed**: read-only `status` filter on `GET /admin/providers/operations` (backend test) and a list on the providers page linking each service; the signal opens it |
| M3 | Medium | Re-selecting an earlier available product version (backend `select_version`) had no UI. | **Fixed**: per-version "select as current" with confirmation, `pricing.manage` only |
| M4 | Medium | Per-service auto-renew state and admin pause (`/admin/auto-renew/…`) had no UI. | **Fixed**: card on the service page (`auto_renew.read`; pause/resume with `auto_renew.manage`); resuming never renews a service whose customer turned auto-renew off (the backend checks the customer's choice) |
| M5 | Medium | Manual-service and add-admin lookups accepted 16–18-digit Telegram IDs and converted them with `Number()`, silently rounding values above 2^53 to another ID. | **Fixed**: such IDs are refused (unit-tested) |
| M6 | Medium | "Restore default" bot text and image archiving ran immediately on click. | **Fixed**: confirmations |
| M7 | Medium | (Owner review) A connection URL with a path such as `/dashboard/` or `/api` was accepted by the form and the backend, but the adapter only uses the bare panel origin, so the connection could never work. | **Fixed**: refused by the form (Persian reason), the backend create/edit model (422) and the installer's panel-URL question |
| L1 | Low | `/admins/new`, `/roles/new`, `/services/new` opened by deep link for read-only roles showed forms whose submit could only fail. | **Fixed**: page-level manage permission (`canOpen`) |
| L2 | Low | Phase 6 wallet pages had no browser coverage; one optional test expectation was stale. | **Fixed** |

## 3. Backend operations intentionally not exposed

| Operation(s) | Decision |
| --- | --- |
| `GET /admin/payments/sms/{id}/raw` | Deferred by owner/privacy decision (raw bank SMS); parsed fields stay visible |
| `POST /admin/providers/connections/{id}/groups`, `POST /admin/providers/groups/{id}/details` | Backend returns 410: Groups come only from refresh |
| `POST /admin/providers/mappings`, `…/enabled`; `GET/POST /admin/trials/*` | Legacy Phase 2 paths superseded by provisioning profiles and test offers |
| `GET /admin/subscriptions`, `…/{id}`, `…/terms`, `…/usage` | Superseded by the richer `/admin/services` endpoints the UI uses |
| `GET /admin/customer-controls/discounts`, `…/wallets`, `…/configuration/{kind}`, `POST …/notifications` | Duplicates of proxied endpoints the UI already uses |
| `GET /admin/gifts`, `…/{order_id}` | Not exposed; gift orders are visible in Orders. Candidate for a later read-only view |
| `GET /admin/refunds/{id}/receipts` | Returns receipt IDs without their review; the private receipt relay needs the review. Candidate for later |
| `GET /admin/catalog/products/{id}/current`, `GET /admin/catalog/versions/{id}` | The version list already marks the current version |

## 4. Route checklist

Permission (any-of) from `lib/routes.ts` (create pages additionally need the manage permission);
mutation call sites; whether each is confirmed (dialog, sticky save bar or explicit form submit);
browser coverage. Back navigation is shared by every page through the shell and tested in the
`back` and `audit` sections.

| Route | Section | Permission | Mutations | Confirmed | Browser |
| --- | --- | --- | --- | --- | --- |
| `/admins/[id]` | ادمین‌ها | admins.read | 2 | yes | yes |
| `/admins/new` | ادمین‌ها | admins.manage | 2 | yes | yes |
| `/admins` | ادمین‌ها | admins.read | 0 | — | yes |
| `/audit` | لاگ فعالیت‌ها | audit.read | 0 | — | yes |
| `/backups` | پشتیبان‌گیری و بازیابی | backups.read | 4 | yes | yes (b3) |
| `/bank-icons` | آیکون بانک‌ها | payments.manage | 2 | yes | yes (b3) |
| `/banks` | بانک‌ها و کارت‌ها | payments.manage | 3 | yes | yes |
| `/bot-settings` | تنظیمات ربات | maintenance.manage, auto_renew.read, subscriptions.read | 2 | yes | yes (b3) |
| `/broadcasts/[id]` | ارسال همگانی | broadcasts.manage | 0 | — | yes |
| `/broadcasts` | ارسال همگانی | broadcasts.manage | 0 | — | yes |
| `/business` | داشبورد کسب‌وکار | business_dashboard.read | 0 | — | yes (b3) |
| `/catalog` | پلن‌ها و قیمت | catalog.read, pricing.read | 3 | yes | yes |
| `/catalog/products/[id]` | پلن‌ها و قیمت | catalog.read, pricing.read | 3 | yes | yes |
| `/channels` | کانال‌های اجباری | channels.manage | 1 | yes | yes (b3) |
| `/content` | متن‌ها و بنرهای ربات | content.manage | 4 | yes | yes (b3) |
| `/customers/[id]` | مشتریان | users.read | 2 | yes | yes |
| `/customers` | مشتریان | users.read | 0 | — | yes |
| `/emoji` | ایموجی‌های ربات | bot_appearance.manage | 3 | yes | yes (b3) |
| `/finance-settings` | تنظیمات مالی | payments.manage, refunds.read, referral.read, sms.read | 1 | yes | yes |
| `/finance/journal/[id]` | امور مالی | payment_review.read, wallet_admin.read | 0 | — | yes |
| `/finance` | امور مالی | payment_review.read, wallet_admin.read | 0 | — | yes |
| `/guides` | راهنمای اتصال | guides.manage | 1 | yes | yes (b3) |
| `/inventory/[id]` | موجودی | inventory.read | 1 | yes | yes |
| `/inventory` | موجودی | inventory.read | 0 | — | yes |
| `/notifications/[key]` | استودیوی اعلان‌ها | notification_settings.read | 0 | — | yes |
| `/notifications` | استودیوی اعلان‌ها | notification_settings.read | 0 | — | yes |
| `/orders/[id]` | سفارش‌ها | orders.read | 1 | yes | yes |
| `/orders` | سفارش‌ها | orders.read | 0 | — | yes |
| `/` | مرکز عملیات | any admin | 0 | — | yes |
| `/payments/[id]` | بررسی پرداخت‌ها | payment_review.read | 1 | yes | yes |
| `/payments` | بررسی پرداخت‌ها | payment_review.read | 0 | — | yes |
| `/profile` | حساب من | any admin | 0 | — | yes |
| `/promotions` | تخفیف‌ها و اعتبار هدیه | discounts.read, promotional.read | 1 | yes | yes |
| `/providers` | سرویس‌دهنده | providers.read | 2 | yes | yes |
| `/pulse` | وضعیت سامانه | payment_review.read, refunds.read, orders.read, subscriptions.read, providers.read, sms.read | 0 | — | yes |
| `/referrals` | معرفی و پورسانت | referral.read | 0 | — | yes |
| `/refunds/[id]` | بازپرداخت‌ها | refunds.read | 3 | yes | yes |
| `/refunds` | بازپرداخت‌ها | refunds.read | 0 | — | yes |
| `/reports` | گزارش‌ها و خروجی‌ها | business_dashboard.read, refunds.read, referral.read, wallet_admin.read, subscriptions.read, inventory.read, support_tickets.read, broadcasts.manage, audit.read | 0 | — | yes (b3) |
| `/resellers` | نمایندگان | resellers.read | 2 | yes | yes |
| `/roles/[id]` | نقش‌ها | roles.read | 0 | — | yes |
| `/roles/new` | نقش‌ها | roles.manage | 0 | — | yes |
| `/roles` | نقش‌ها | roles.read | 0 | — | yes |
| `/services/[id]` | سرویس‌ها | subscriptions.read | 2 | yes | yes |
| `/services/new` | سرویس‌ها | subscriptions.manage | 2 | yes | yes |
| `/services` | سرویس‌ها | subscriptions.read | 0 | — | yes |
| `/settings` | تنظیمات سامانه | maintenance.manage, auto_renew.read, subscriptions.read, channels.manage, guides.manage, content.manage, bot_appearance.manage, payments.manage, notification_settings.read, support.manage, refunds.read, referral.read, sms.read, backups.read, wallet_settings.manage | 0 | — | yes (b3) |
| `/sms/[id]` | پیامک بانکی | sms.read | 0 | — | yes |
| `/sms` | پیامک بانکی | sms.read | 6 | yes | yes |
| `/support-settings` | تنظیمات پشتیبانی | support.manage | 1 | yes | yes |
| `/support/[id]` | صندوق پشتیبانی | support_tickets.read | 0 | — | yes |
| `/support` | صندوق پشتیبانی | support_tickets.read | 0 | — | yes |
| `/test-offers/[id]` | پلن‌های تست | trials.read | 2 | yes | yes |
| `/test-offers` | پلن‌های تست | trials.read | 1 | yes | yes |
| `/wallet-activity` | شارژ و انتقال کیف پول | wallet_admin.read | 1 | yes | yes (added) |
| `/wallet-settings` | تنظیمات کیف پول | wallet_settings.manage, payments.manage | 2 | yes | yes (added) |
| `/wallets/[id]` | کیف پول کاربران | wallet_admin.read | 1 | yes | yes |
| `/wallets` | کیف پول کاربران | wallet_admin.read | 0 | — | yes |
| `/workboard` | کارتابل | orders.read, payment_review.read, subscriptions.read, refunds.read, support_tickets.read | 0 | — | yes |

## 5. Not verified

Real Android/iOS devices and real Telegram clients (emulation only); a live PasarGuard panel
(connection save, Group refresh and provider errors were exercised against a fake backend);
real bank SMS and payments.
