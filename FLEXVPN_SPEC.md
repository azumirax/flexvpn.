# FlexVPN — Product & Engineering Specification
Version: 1.2 (requirements audited against 64+25 answers) | Updated: 2026-09-30
Status: user-confirmed product choices. This is the source of truth for product scope.

## 0. Scope, delivery and deployment
- Brand: **FlexVPN**; Telegram bot: **@FlexVP_Bot**.
- Deliver one integrated, fully tested release with all agreed modules. Internal development can be divided into reviewable tasks/PRs; do not launch incomplete features to customers.
- Deploy on one of the owner's existing Ubuntu servers, but isolate this application and its data from existing VPN services. No access to production infrastructure or credentials until explicitly provided and approved.
- Primary VPN provider: **one PasarGuard master** via its documented API. Design an adapter boundary for future optional x-ui; do **not** implement x-ui integration now.
- Expected scale: at least 1,500 users in six months, with unpredictable traffic spikes from promotions; preserve concurrent correctness, performance and observability.
- Do not develop an unrelated AI assistant, general external API product, or customer Mini App functionality beyond the payment-only interface described below.

## 1. Telegram user experience
- The **regular user interface lives in native Telegram messages/buttons**. The bot handles onboarding, customer dashboard, services/traffic/time, plan selection, purchase and renewal order creation, wallet, referrals, support and guides. A **payment-only Telegram Mini App** receives an existing bot-created order; the separate admin dashboard manages everything.
- Persian (fa-IR), right-to-left, responsive language where relevant. Tone: concise, professional, slightly friendly; never clutter conversations.
- Welcome/onboarding only on the first /start. On later starts, show the main menu/dashboard. Prefer editing/updating prior bot messages rather than adding redundant messages when Telegram permits. Always offer clear Back / Main menu navigation.
- Branding: light **London Blue** palette approved by owner. Proposed starting colors: #164B69 (primary), #367FA7 (accent), #D7E9F4 (soft), #F5F9FC (background), #FFFFFF (cards). Glassmorphism with restrained shadows, generous whitespace and legible Persian typography.
- Rich but fast motion and mixed iconography: bespoke prominent icons plus clean line icons. Use premium/custom emoji and Telegram button styles **only where supported** by current Telegram Bot API/client; maintain graceful fallback. Emojis, messages, banners and button-related configurable assets should be manageable by admin.
- Images only when clearly useful. One essential **dynamic main dashboard image** with three RTL indicators, ordered: wallet balance on the RIGHT, number of **active** services in CENTER, referrals on LEFT. Use actual database counts, never hard-coded values. Distinguish active from expired/on-hold.
- Main menu: separate/prominent top service option, "My services + renew", "Wallet + top-up", "Account", "Support", "Guides", referrals. Specific actions must conform to platform payment rules described in section 4.
- Store/catalog presentation: select CATEGORY first, then available plans. Plan types may be volume+duration, class/tier and admin-configurable. No product pricing hard-coded.
- For each subscription: one uncluttered graphic card in the "My services" area showing remaining **traffic** and **time**, with navigation back. Provide actual subscription URL, attractive QR, and OS-aware direct import buttons for recognized clients (e.g. v2rayNG, HAPP, Streisand, NetMod); these defaults, deep links, guides and additional custom clients are editable by admin for Android, iOS, Windows and macOS. Handle unavailable apps/deep-link formats safely.
- No device-count restriction and no "pause service" user action. User may see usage, rename service, reset subscription URL (if provider supports), renew, copy and import.
- Show user's Telegram numeric ID in suitable relevant screens (notably wallet transfer) with convenient copying. Do not require phone number. Telegram username is optional.
- All available native UI must remain usable on mobile and desktop; the payment-only Mini App and admin website are responsive.

## 2. Products, PasarGuard and lifecycle
- Exactly one PasarGuard master in v1. Admin manages connection settings, available groups, nodes where applicable, plan/category mappings, subscription templates and trial policy. Multiple countries are generally delivered in **one subscription URL**; do not presume one subscription per country.
- Trial subscriptions exist. Admin configures duration, traffic and issuance/eligibility limits; defend against abuse.
- **On Hold**: purchased new subscription validity starts upon first successful connection, with state modeled and tested against actual PasarGuard API behavior. Do not guess provider endpoint names.
- Renewal: purchaser chooses from the regular existing plans only. **New time validity is the new plan duration (e.g. 30 days), NOT current remaining days + 30**. **Unused traffic is carried forward and added to newly purchased traffic**. If the subscription is active, reset duration from renewal activation time; clearly model pending/on-hold edge cases and document any unresolved provider behavior.
- Renewals and provisioning must be idempotent. Payment accepted but temporary PasarGuard failure => durable job/retry and manual review; never lose money, double-create accounts, or mark fulfilled prematurely.
- Maintain clear subscription lifecycle states: trial/on_hold/active/expired/disabled/provisioning/error as appropriate, with provider reconciliation and audit trail.
- Support volume-and-duration products, reseller-specific catalogs/prices, admin-controlled discounts and stock/configuration validity.

## 3. Wallet, money, profit, commission
- User wallet with history of top-ups, spending, gifts/bonus, transfers, commissions, reversals and manual adjustments; immutable double-entry ledger and correct balances under concurrency.
- Wallet-to-wallet transfer by recipient Telegram numeric ID, with recipient confirmation, adequate-balance checks, limits/rate limits and reversible administrative audit. Display own numeric ID with easy copy.
- Top-ups can be arbitrary amounts within admin-configured boundaries. Admin may define tiered percentage **bonus credit** based on deposited amount. Track bonus separately from actual funds where accounting requires.
- If wallet covers only part of a purchase, apply wallet balance and reconcile **only the remainder** via an allowed payment method; prevent duplicate wallet debits on retries.
- Direct referral links; main dashboard shows count only. Admin-configured referral percentage is paid to the **direct referrer** for **all eligible purchases AND renewals** of referred users. No multi-level referral network. Admin can change policy and should define treatment of refunded payments.
- Authorized resellers have distinct pricing/wholesale privileges; selected manually by admin, with full admin policy control. Ordinary buyers never inherit reseller prices.
- Reporting distinguishes gross revenue, discounts, promotional bonuses, cost of goods, referral payouts, refunds and net profit. Admin can define **cost per GB** (example 1,500 tomans) and retail rate (examples 7,000 or 8,000 per GB); profit is based on recognized net proceeds minus configured costs and commissions rather than treating revenue as profit. Clarify and document handling of unused carried traffic, VAT if applicable, multi-currency and refunds before using financial totals as authoritative.
- Normalize financial storage into integer minor accounting units, explicitly support IRR (rial) versus toman display (1 toman = 10 rials), no floating-point monetary calculations.

## 4. Payments: scope and platform boundary
- Owner requests **NO Telegram Stars implementation** for this project. Do not add it or other unrequested payment gateways.
- Latest owner clarification supersedes the independent-storefront design: **bot creates order → opens payment-only Mini App → backend confirms payment → bot receives the result**. Telegram platform compatibility remains an external prerequisite before enabling live digital-service checkout. Phase 1 implements foundation shells only, without payments or Stars.
- Payment-only Mini App: display exact amount/destination for an existing order, accept receipt upload, show payment status, and communicate with backend/bot. No service dashboard, traffic, expiry, subscriptions, wallet, account management or VPN configuration. Use original responsive London Blue styling.
- Multiple Iranian bank/card destinations configurable by admin with editable bank catalog/accurate icons, card/account details, activation state and rotation. Never store the user's real bank/account numbers, example screenshots or private information in this document/repository.
- Order has short opaque unpredictable checkout reference/token (not unprotected sequential identifiers), server-side expiry and an explicit 15-minute payment window, state history, assigned card, quoted final exact amount and audit metadata.
- Admin-configurable **minimum upward amount increment**, step, maximum uplift, per-card constraints and expiry/late-payment grace policy. Example: plan price 50,000 tomans; users may receive 50,010 and 50,015. **NEVER go below configured list price.** Concurrency-safe unique reservation at least by (destination account/card, quoted exact amount) across simultaneously matchable orders; consider late SMS delays so expired values are not irresponsibly recycled. At exhaustion do not silently reuse amount: offer another eligible card or safe pending/decline state.
- Show target bank/card, exact amount with a one-tap copy action, large 15-minute timer and clear accuracy warning. Payment receipt upload is **required**.
- Confirmation/acknowledgement button: initially disabled **five seconds** so users can read instructions. Admin controls after how many successful visits/payments to stop showing that extra friction. UI must not claim that button is proof of payment.
- Text warns that non-exact amounts can require **up to 24 hours** for manual review; do not guarantee immediate approval.
- Card-transfer modes in admin: (a) manual review for each receipt immediately; (b) bank SMS assisted matching with human review when uncertain. Mode switches must not orphan in-flight orders.
- Android SMS forwarding app -> secure webhook; no bank API. Verify webhook identity/signature, defend against replay, store encrypted/restricted records, deduplicate messages, protect endpoint from exposure and never accept a buyer-provided screenshot alone as conclusive proof.
- Parse bank-format messages robustly; **deposit "واریز"** only for credit matching. **Withdrawal "برداشت"**, card PURCHASE messages ("خرید"), OTP/verification messages ("رمز") and balance-only alerts must never create payment credit. Treat SMS lacking trustworthy sender/transaction IDs as insufficient for fully conclusive attribution; ambiguous collision, missing SMS, invalid amount or uncertain source => human review.
- For manual mode, send pending receipt (image/media + amount + buyer + order link) promptly to authorized admins with approve/reject/reason. For SMS mode, match when sufficiently corroborated, otherwise queue for review; after 15 min unconfirmed receipt alert relevant admins immediately for manual handling, even if phone is offline. Expired/late transfers get a reconciliation attempt and manual escalation if ambiguous, rather than silently vanishing.
- Atomic approve/reject transitions with database locking, idempotency and permission checks: **only ONE admin action can win**, only ONE wallet credit or VPN fulfillment. Other admins see reviewed status (who/when), related receipt and no active approve/reject buttons; stale Telegram callbacks must be rejected server-side.
- Support clear rejections with admin-provided reason visible to buyer, plus payment dispute records and reconciliation histories. Do not handle automated outward bank transfers.

## 5. Refunds
- User can request a refund for eligible purchases with reason and a card claimed as original source; requests go to admin for review/approve/reject with a reason. Refund is processed/recorded **manually by admins**; do not perform a bank payout automatically.
- Admin configures refund request eligibility by purchase age (e.g. less than 1 day) and traffic used (e.g. less than 500 MB), including configurable AND/OR rules. Do not show/enable the option once ineligible, but always enforce eligibility server-side.
- Bank deposit SMS generally cannot verify origin card; require separate evidence/verification before refunding to any claimed card. Record review, actual refund amount, time, admin and proof. Refund/chargeback should reverse ledger and referral/profit recognition consistently; never mutate history destructively.

## 6. Administration — separate web dashboard
- Responsive professional **separate** management design (related colors, but denser layout with tables/graphs), full Persian RTL, fine-grained RBAC including both action-level permission and whether a section is visible. Owner can create/edit/revoke admins and roles.
- Admin-editable without code: plan names/groups/volume/duration/price/costs/currencies, trials, provider mappings, bank cards and SMS formats/settings, manual/SMS review mode, unique increments, reseller rights, referral percentage, wallet bonus tiers, notifications, guides/client imports, premium emoji defaults/fallbacks, bot message templates, images/banner, site copy, terms/privacy/refund policies, campaigns/coupons/gifts/lotteries and abusive behavior rules.
- Dashboard highlights: active users, today's sales, current month's sales, **net profit**, and highest-spending customers descending. Do **not** put pending-payment or soon-expiring lists on the main dashboard (these belong in operational subsections).
- Separate operations screens: customers & statuses, subscriptions, orders, finance/ledger, receipt moderation, refunds, support tickets, products/categories, provider & groups, bank accounts, promo/referrals/resellers, admins/roles, notifications, logs and backup.
- Support ticket + direct messaging including text/media/files; message history and admin assignment. Broadcast segmentation for buyers, non-buyers and resellers (respect Telegram rate limits/consent).
- Notification thresholds for traffic/time expirations configurable from admin.
- Export finance/user data to CSV/XLSX; paginate large tables and provide search/filtering.
- Preserve user and financial records in DB per owner's requested retention policy, but implement data security, access audit, defined backup retention and a future compliance/erasure workflow as required by applicable law.
- Automatic backups with configurable interval (hours), retention, secure destination and **tested one-step restore procedure** with preflight safeguards (no unintended overwrite). Store credentials outside git.
- Abuse prevention for discount codes and unusual order patterns; no unnecessary AI-agent customer support features.

## 7. Engineering and quality gates
- Suggested stack: Python FastAPI + aiogram; PostgreSQL + Alembic; Redis and reliable background workers; Next.js/React admin; Docker Compose; reverse proxy and TLS. Adjust components only if engineering evidence supports the change and record rationale.
- One durable source of truth for orders, payment attempts, wallet entries, service lifecycle, settlements and idempotency keys. Use DB transactions/constraints; avoid relying on in-process locks for distributed flows.
- Strict authentication and request validation; Telegram user identity validation, admin RBAC, CSRF/XSS defenses, session hardening, rate limits, audit logs and safe file upload validation. No personal banking details in ordinary logs.
- Config via environment/.env.example; real tokens, passwords, PasarGuard credentials, SMS webhook secrets, bank personal data, screenshots and actual receipt images **never** go in git or prompt examples.
- Test suites MUST cover: duplicate/concurrent payments; order-amount uniqueness under bursts; deposit vs withdrawal vs OTP parsing; late SMS; manual-vs-SMS switch; two simultaneous admins; retry/provisioning and idempotency; rollover GB & duration reset; wallet partial purchase/transfers; cost/referral/refund accounting; authorization; backup+restore. Include load/concurrency tests for spikes.
- Build real, executable modules and working interfaces, not mockups. Mock external PasarGuard and SMS for pre-production tests, but do not claim real integration passed unless tested against verified, authorized environments.
- Keep development changes in branches/PRs with reproducible tests and truthful incomplete-work lists; user prefers minimal speculative iterations and zero gratuitous designs. No production rollout until entire agreed release is tested.
- When an external specification/API detail is unknown, identify the exact dependency and implement a bounded adapter with tests, not invented API endpoints. 


## 8. Detailed decisions and acceptance notes (audit amendment, 2026-09-30)
These points clarify user decisions already captured above and are mandatory, not optional aesthetics.

### 8.1 Visual and communication fidelity
- The **Telegram bot profile picture/logo is owner-supplied**. Codex should design coherent icons for messages, buttons, graphic cards and website interfaces, not replace the chosen profile picture.
- The user provided four **GozarX** reference screenshots: two native Telegram chat/menu/account states and two dark card-to-card payment pages. Take inspiration only from the **clarity of the Persian text and workflow**, do not copy branding, layouts, wording, colors or visual composition. Images are reference attachments in the original discussion, **not present in this repository**. Request the reference images again only when actually needed for pixel-level implementation; never invent their pixel contents.
- Main-screen image indicators must have precise RTL visual positions (right wallet, middle active services, left referral count). Account details screen should separately display **total purchase amount, total subscriptions ever created, total transactions, and number of referrals**, with an active subscription summary, while retaining accurate distinctions between historical services and currently active services. Follow the reference concept but use independent design.
- **Top button for buying a service visually stands apart**. Remaining native Telegram buttons are compact, correctly colored per action when current Bot API supports it, and have admin-replaceable premium emoji/custom emoji (with ordinary emoji fallback). A color unsupported by Telegram must not be faked or promised.
- Premium visual treatment uses lightweight graphical cards sparingly and avoids repeated photo messages. Service view has **one concise graphical card plus Back** rather than multiple stacked charts.
- Default OS-aware app import area shows **one or two popular apps for the detected device**, direct-opening the correct installed app if supported; clear fallback copy/open instructions if not installed. Admin may add/edit custom clients, descriptions, deep-link schemes and per-device choices. Do not hard-code experimental schemes.
- User selected bottom navigation when asked about Mini App, then explicitly limited the user web area **only to payment**. Therefore do not add an unrelated customer dashboard to the Mini App or an unnecessary multi-section bottom bar. Make payment steps and primary actions easy to reach on a phone; use bottom sticky action where appropriate. Admin dashboard may have a separate responsive navigation scheme.
- Only show first-use onboarding once per Telegram ID; no repeated welcome on routine /start. Keep each native chat view short and clean and present actionable back/main controls.

### 8.2 Checkout, bank SMS and admin coordination
- The initial price uplift may be tiny, including 0, +5, +10 or +15 **tomans** when permitted by the configured increment policy; increases only, never subtractions. Quote and SMS reconciliation must correctly convert tomans to integer rials before matching the original bank denomination. Never confuse displayed comma separators, localized digits, IRR and tomans.
- The bank selector is a **maintainable, prepopulated list of Iranian banks with accurate icons**, where bank availability, recipient name, card/account number, SMS patterns and active statuses are still manually editable. Verify actual bank names/icons rather than silently generating invented entries; allow custom banks and manual icon override.
- Separate SMS event categories CREDIT/DEBIT/PURCHASE/OTP/UNKNOWN; example formats from Bank Tejarat were supplied in discussion but **do not store their literal account numbers, balances, OTP codes or original raw personal text in git**. Include redacted synthetic fixtures for each type; debit, purchase and OTP must not be interpreted as a valid payment.
- On Android SMS forwarding outage, keep payment attempts durable. For any receipt-bearing attempt remaining unconfirmed after 15 minutes, raise a prompt alert with buyer, amount, payment reference and attached receipt to permitted admins. Provide approve/reject with required rejection reason; when reviewed, **edit/replace other admins' actionable notifications with a reviewed state where possible**, not merely duplicate notifications. All stale action callbacks are denied atomically.
- **Manual review mode** routes every submitted receipt promptly to authorized admins without waiting for an SMS. In SMS-assisted mode, credit can be automatically accepted only when evidence/source verification is strong enough; otherwise manual review. Switching mode cannot produce double credits.
- Buyer must **submit an image/file receipt**, read a warning before acknowledgment (five seconds enforced server-side where relevant; client UI timer is not security), and copy exact amount to facilitate matching. The admin sets the count of prior successful visits/payments after which the warning friction is suppressed. Nonexact amounts may take up to 24 hours to inspect, not a guarantee of settlement.
- Allow late-arriving evidence to attempt reconciliation, while preserving the expired reservation state and preventing reassignment ambiguity. Keep independent order and bank-event timelines with admin-visible reasons.

### 8.3 Lifecycle, economics and refunds
- A service can be renamed and its subscription URL safely rotated per verified provider support; the buyer cannot suspend/pause their service.
- Admin-set cost basis **per GB** must be used in **net profit**, with plan-specific selling price, actual discounts, promotional bonus liabilities, referral payouts and appropriate costs. Cost-reporting method for bundle duration and rollover usage should be clearly disclosed, not guessed.
- Eligible direct referrers earn admin-configured commissions on **each** eligible subsequent purchase and renewal. No obligatory tracking list of referred users in buyer UI; dashboard count is enough.
- Refund entry is **shown only while admin-set eligibility constraints are met** (examples: usage less than 500 MB and/or less than one day since purchase, configurable logic). Server separately enforces eligibility even if a hidden button is called. Collect buyer rationale and asserted original source card, require verification by finance staff, then manager manually marks paid/refused with reason and evidence; **never auto-transfer bank funds**.

### 8.4 Scope discipline and configuration
- Explicitly no mandatory referral for card payments; no referrals-per-person ceiling, no multi-level commission scheme. Resellers/wholesale have special pricing only for admin-authorized individuals.
- No end-user custom visual theme switcher. Profile icon is owner-managed; graphic assets/emoji defaults, policies, announcements and client links are admin-configurable.
- Only normal system tests necessary for production correctness; do not burn agent time creating speculative demos, mockup galleries or unrelated prototype variants. Automated tests for critical financial behavior ARE necessary.
- User wants full launch readiness in a single coordinated rollout, not incremental public launches; incremental development/PRs are allowed and encouraged.
- Admin defines how many HOURS between automatic encrypted backups, retention and restore; restoring must be operator-confirmed and tested.
- Sensitive administrative data remains restricted; persistent account/transaction records do not override applicable retention/privacy obligations. Scope of a buyer’s Mini App must remain restricted to payment for an existing order.
- There are **no production credentials or verified PasarGuard endpoint schemas** in this specification. Mock only until explicitly provided/verified.

## 9. Traceability
See `docs/REQUIREMENTS_TRACEABILITY.md` for an item-by-item mapping of **initial answers 01-64** and **supplemental answers 01-25**, including mutually clarified choices and operational acceptance requirements. Agents must check that mapping before marking functionality complete.

## 10. Phase 1 installation and configuration clarification
- First server installation asks for Telegram Bot Token (hidden), Main Admin numeric Telegram ID, optional username, and payment/admin HTTPS origins. No source-file editing is required.
- The installer creates the bot's private runtime configuration, owner account and highest-permission role. Repeated identical installs are safe; rerunning installation must not silently transfer ownership.
- All plans, pricing, traffic, duration and rules are administered from the separate admin dashboard; the bot only consumes configuration. There are no hard-coded product seed values.
- The backend is authoritative for payment completion. Mini App client messages or closing the webview cannot mark an order paid. Future handoff requires verified Telegram identity, order ownership and a short-lived order-scoped session.
- This clarification supersedes older independent-storefront wording. It does not expand the Mini App into a general customer app or authorize implementation beyond Phase 1.
