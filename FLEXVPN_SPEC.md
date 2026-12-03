# FlexVPN — Product & Engineering Specification
Version: 1.15 (owner amendments of 2026-11-01: §1.2, §4.5, §4.6, §6.2; 2026-11-02: §4.8, §6.3; 2026-11-03: §6.4; 2026-11-09: §1.4; 2026-11-10: §1.5) | Updated: 2026-11-10
Status: user-confirmed product choices. This is the source of truth for product scope.
The exit-audit decisions below supersede older wording. Customer, payment, economics,
admin UI and backup behavior remains planned for later phases. Scoped backend evidence is
tracked in docs/IMPLEMENTATION_STATUS.md; section 4.1 governs Phase 3-C payment semantics.

## 0. Scope, delivery and deployment
- Brand: **FlexVPN**; Telegram bot: **@FlexVP_Bot**.
- Deliver one integrated, fully tested release with all agreed modules. Internal development can be divided into reviewable tasks/PRs; do not launch incomplete features to customers.
- Deploy on one of the owner's existing Ubuntu servers, but isolate this application and its data from existing VPN services. No access to production infrastructure or credentials until explicitly provided and approved.
- Primary VPN provider: **PasarGuard, with one connection for new services (§6.4)** via its documented API. Design an adapter boundary for future optional x-ui; do **not** implement x-ui integration now.
- Expected scale: at least 1,500 users in six months, with unpredictable traffic spikes from promotions; preserve concurrent correctness, performance and observability.
- Do not develop an unrelated AI assistant, general external API product, or customer Mini App functionality beyond the payment-only interface described below.

## 1. Telegram user experience
- The **regular user interface lives in native Telegram messages/buttons**. The bot handles onboarding, customer dashboard, services/traffic/time, plan selection, purchase and renewal order creation, wallet, referrals, support and guides. A **payment-only Telegram Mini App** receives an existing bot-created order; the separate admin dashboard manages everything.
- Persian (fa-IR), right-to-left, responsive language where relevant. Tone: concise, professional, slightly friendly; never clutter conversations.
- Welcome/onboarding only on the first /start. On later starts, show the main menu/dashboard. Prefer editing/updating prior bot messages rather than adding redundant messages when Telegram permits. Always offer clear Back / Main menu navigation.
- Branding: light **London Blue** palette approved by owner. Proposed starting colors: #164B69 (primary), #367FA7 (accent), #D7E9F4 (soft), #F5F9FC (background), #FFFFFF (cards). Glassmorphism with restrained shadows, generous whitespace and legible Persian typography. *(Palette and glassmorphism superseded by §1.2, 2026-11-01.)*
- Rich but fast motion and mixed iconography: bespoke prominent icons plus clean line icons. Use premium/custom emoji and Telegram button styles **only where supported** by current Telegram Bot API/client; maintain graceful fallback. Emojis, messages, banners and button-related configurable assets should be manageable by admin.
- Images only when clearly useful. One essential **dynamic main dashboard image** with three RTL indicators, ordered: wallet balance on the RIGHT, number of **active** services in CENTER, referrals on LEFT. Use actual database counts, never hard-coded values. Distinguish active from expired/on-hold.
- Main menu: separate/prominent top service option, "My services + renew", "Wallet + top-up", "Account", "Support", "Guides", referrals. Specific actions must conform to platform payment rules described in section 4.
- Store/catalog presentation: select CATEGORY first, then available plans. Plan types may be volume+duration, class/tier and admin-configurable. No product pricing hard-coded.
- For each subscription: one uncluttered graphic card in the "My services" area showing remaining **traffic** and **time**, with navigation back. Provide actual subscription URL, attractive QR, and OS-aware direct import buttons for recognized clients (e.g. v2rayNG, HAPP, Streisand, NetMod); these defaults, deep links, guides and additional custom clients are editable by admin for Android, iOS, Windows and macOS. Handle unavailable apps/deep-link formats safely.
- No device-count restriction and no "pause service" user action. User may see usage, reset subscription URL (if provider supports), renew, copy and import. Service names are automatic (the plan or TestOffer name); customer renaming was removed (§6.6) and names chosen earlier stay. Names change FlexVPN/Telegram presentation only, never the provider account name.
- User may permanently delete/revoke a subscription link. Later provider integration must revoke/remove it in PasarGuard while retaining an unusable admin tombstone: owner identity, service/provider username where applicable, deleted plan, deletion time, last known remaining traffic and time/expiry, plus financial/audit references. Financial history must survive deletion.
- Customer service timeline may show creation, first activation, renewal, link rotation/replacement, expiration and deletion. Ordinary node changes/internal status churn are omitted; provider operation IDs/errors and audit actor details remain admin-only.
- Show user's Telegram numeric ID in suitable relevant screens (notably the account screen) with convenient copying. Do not require phone number. Telegram username is optional.
- All available native UI must remain usable on mobile and desktop; the payment-only Mini App and admin website are responsive.

### 1.1 Semantic emoji and formatting — permanent native-bot contract

All customer bot surfaces default to ordinary Unicode emoji. One centralized semantic
Emoji Registry provides semantic key, Unicode fallback, optional custom_emoji_id, enabled,
message/button availability and optional description/display order. Templates use semantic
references such as `{{emoji:wallet}}` and `{{emoji:refund}}`; business logic never embeds
Premium IDs. Registry keys include wallet 💰, service 🛡️, buy 🛒, renew 🔄, traffic 📦,
time ⏳, support 🎧, refund ↩️, success ✅, warning ⚠️, error ❌, gift 🎁, referral 👥,
download 📥, payment 💳, receipt 🧾, guide 📚, account 👤, home 🏠, copy 📋, security 🔐,
bank 🏦, channel 📢 and test 🧪. The registry may evolve.

Future **ظاهر ربات → ایموجی‌ها** provides the master option **استفاده از ایموجی‌های پرمیوم
در ربات**, per-key mappings/fallback edits/removal, previews, messages-only/buttons-only/both,
default reset and semantic usage inspection. OFF always uses Unicode; ON uses configured
custom emoji only where officially supported. Missing mappings/client support never break
messages/buttons; readable labels survive missing icons. Use official button icon support
and primary/success/danger styles after checking CURRENT Telegram documentation; do not
invent arbitrary native colors. This applies to every menu, dashboard, purchase, service,
renewal, wallet/transfer, referral, gift, discount, payment/receipt/result, refund, support,
guide, channel gate, warning/error/success, maintenance, test offer, auto-renew, link and
delete confirmation screen.

Use bold for important statuses/amounts/actions; restrained italic, underline, block quotes,
expandable details and safe links where supported. Keep messages concise, easy to scan and
few-click. Preserve ONE dynamic main dashboard image with RTL wallet RIGHT, ACTIVE services
CENTER, referrals LEFT from real database state, excluding expired/deleted/disabled and refund-suspended/terminated services.
London Blue / deep petroleum/navy identity remains mandatory; final rendering is deferred.
*(Superseded by §1.2, 2026-11-01.)*
Native menu retains prominent buying, سرویس‌های من / تمدید, کیف پول / شارژ حساب,
حساب کاربری, زیرمجموعه‌ها, آموزش اتصال و دانلود برنامه, ارتباط با پشتیبانی,
required-channel gate, silent block, maintenance, support continuity and Back/Main navigation.

### 1.2 Owner amendment 2026-11-01: visual identity redesign
Approved by the owner on 2026-11-01. It supersedes, for these points only:
- the §1 Branding bullet (London Blue palette and glassmorphism);
- the §1.1 sentence «London Blue / deep petroleum/navy identity remains mandatory»;
- «Use original responsive London Blue styling» in §4;
- the §11 clause «owned web surfaces retain London Blue #164B69/#367FA7/#D7E9F4/#F5F9FC»;
- the visual-identity clauses of `docs/FLEX_OS_MASTER_PLAN.md` §1–§2 (light London Blue, glass
  surfaces, palette).

Plan: `docs/archive/UI_REDESIGN_BRIEF_20261101.md` and `docs/archive/ROADMAP_20261101.md`.
- London Blue, a forced light theme and glassmorphism are no longer the basis of the Admin Web,
  the payment Mini App or the dynamic dashboard image. Until a new direction is approved, the
  current implementation stays as it is; there is no interim restyle. *(Direction approved: «Signal», §1.4, 2026-11-09.)*
- The new identity is chosen from real previews of several distinct directions, covering the
  Admin Web, the payment Mini App and the dynamic image, with synthetic data. «Turquoise and stone»
  is the owner's initial preference, not a decision. UI implementation starts only after the
  owner's explicit approval; `DESIGN.md` then records the approved direction. `PRODUCT.md` is
  written at the start of the design phase.
- The Admin Web and the payment Mini App share one visual identity, with layouts specific to their
  use.
  - The Admin is professional, orderly, complete yet uncluttered, and suited to long sessions.
  - The payment page is beautiful, fast, simple and mobile-first.
  - The payment page may use light, low-cost animated abstract or floating background elements.
    They never reduce the legibility of the rial amount or the card number and never slow a
    phone.
- Accessibility, Persian RTL, responsive layout and `prefers-reduced-motion` remain mandatory.
  Native Telegram button colours remain limited to Telegram's supported styles.
- The dynamic image keeps wallet RIGHT, active services CENTER, referrals LEFT from real data;
  only its visual style changes.

### 1.3 Owner amendment 2026-11-08: Stage 5.5 native bot UX refresh (Issue #86)
Approved by the owner in Issue #86 and the owner's clarifications of 2026-11-08. It supersedes,
for these points only: the §1 «Main menu» bullet, the §1.1 native-menu sentence, the classic-
only default of `docs/TELEGRAM_PRESENTATION.md` (U11), the mandatory title rule (`━━━━`) of the
shared screen layout, and the single-notice wording of the §11 referral notification bullet.
Sales, plans, prices, wallet, ledger, commission amounts, refunds, payments, PasarGuard and
security rules are unchanged.
- No separator lines or decorative patterns in any native bot screen (classic or Rich);
  structure comes from headings, spacing, fields and quotations.
- Home, top to bottom: «خرید سرویس» (full width, the one primary action); «سرویس‌ها | کیف پول»;
  «تست رایگان» (full width, success, always visible; its screen explains eligibility and never
  bypasses TestOffer limits); «سفارش‌ها | پشتیبانی»; «امکانات بیشتر» (full width, neutral). The
  dashboard image keeps wallet RIGHT, active services CENTER, referrals LEFT.
- «امکانات بیشتر» holds account, referrals, guides, quick wallet top-up (when enabled) and, for
  authorized users only, the admin entries; backend RBAC is unchanged. Top-up stays on the
  wallet screen, renewal on the service screen, gifts in the store.
- The numeric Telegram ID on the account screen is copyable in one tap: native code text and a
  `copy_text` button labelled with the ID itself; no «کپی شناسه عددی» button.
- Services show the link/QR, renewal and refresh first and the rest in «تنظیمات سرویس»; a legacy
  service (§6.4) offers «خرید پلن جدید», never a renewal.
- Referral notices (one message per referrer and kind, edited, never revealing who): a valid
  new referral (attributed and onboarded after the membership gate) and a credited commission
  each have their own fixed 60-minute window that starts with its first event and is never
  extended. The invite message shows the number of unique valid invitations; the commission
  message shows the number of commission-paying purchases and the exact total credited to the
  cash wallet in that window (integer rial, exact toman), with one «خرید سرویس» button. Each
  event counts once; windows and message ids are durable.
- Rich Messages (owner decision 2026-11-30, §6.6): Rich is used automatically wherever Telegram
  accepts it; there is no customer choice, preview or `/rich`/`/classic`. A rejected Rich
  request shows the same screen in classic at once and is not retried for that chat for an
  hour; a customer whose stored preference says classic (an earlier explicit choice or rejected
  preview) stays classic. Rich covers information screens (account, wallet, referrals, guides,
  services, histories); purchase, payment and confirmation screens stay classic.

### 1.4 Owner amendment 2026-11-09: approved design «Signal» and Latin digits (Issue #89)
Approved by the owner in Issue #89 on 2026-11-09 (design step D3). It supersedes, for these
points only:
- the §1.2 sentences «Until a new direction is approved, the current implementation stays as it
  is; there is no interim restyle» and «"Turquoise and stone" is the owner's initial preference»:
  the direction is now chosen;
- every rule, string or implementation that shows Persian or Arabic-Indic digits in the payment
  Mini App or the Admin Web/Mini App, including the Persian-digit display of §4.5/§4.6 amounts
  and the `fa-IR` number formatting in `apps/payment/app/amounts.ts`.

Money, quoting, the uplift ceiling, reservations, copy values, payment modes, the
acknowledgement rules and every non-visual rule are unchanged.
- **Visual identity.** Nothing-inspired Warm Minimal, variation B «Signal», for both Mini Apps:
  Graphite `#151515`, Warm White `#FAF9F6`, Stone `#D6D3CE`, one limited accent `#CE4D45`,
  independent success/warning/error colours; an inverted graphite slab for the money, pill
  controls, a dot-row deadline timer and dot-matrix figures and glyphs; self-hosted Vazirmatn UI
  (OFL). Tokens, components and rules are recorded in `DESIGN.md`, which is normative. The
  approved reference is the two-phone payment preview: the warning before «متوجه شدم», the
  amount and card after it.
- **Latin digits.** Every visible digit in both Mini Apps is ASCII `0-9`: amounts, toman
  equivalents, card numbers, timers, times, dates, counts, warning text, statistics and
  messages. Thousands separators stay (`4,850,370`); a fractional toman uses `.` (`50,005.1`).
  Persian text stays RTL; each number is isolated as an LTR island (`<bdi>`, `dir="ltr"`,
  `unicode-bidi: isolate`). Copied amounts and card numbers stay the exact plain ASCII value
  without separators, spaces or unit; displayed, copied, reserved and expected amounts stay
  identical. Native bot messages and the dynamic image are outside this amendment.
- **Customer copy (owner wording, 2026-11-09).** After a receipt the payment Mini App shows
  «رسیدت با موفقیت ثبت شد» (replacing the §4.5 title «پرداخت شما ثبت شد»), says the payment is
  under review, that its status can be followed on the page and that the result also comes in the bot, with the
  status «در انتظار بررسی پرداخت», the same in both payment modes. The pre-payment warning is
  titled «قبل از واریز، این نکته‌ها رو بخون» with its four points in the owner's wording and the
  confirmation «خوندم، متوجه شدم». A receipt is never presented as approval.
- **Order of work.** The payment Mini App is implemented first (Stage 6A, merged); the Admin
  follows in Stage 6B: the console layout approved on representative screens (2026-11-09) is
  rolled out to every route.

### 1.5 Owner amendment 2026-11-10: approved dynamic Home image
Approved by the owner in the conversation of 2026-11-10, with an approved reference render
(`docs/assets/telegram/dashboard-reference-20261110.png`, synthetic values). It supersedes, for
the bot's Home image only, the §1.4 sentence «Native bot messages and the dynamic image are
outside this amendment» and the Stage 6D note «Persian text stays in the caption»
(`docs/archive/ROADMAP_20261101.md`).
- **Look.** Textured graphite ground, a red disc top left and a stone disc bottom right, dot
  fields, the brand title with the 3×3 dot mark (one red dot) over «پنل مدیریت سرویس‌های شما»,
  three warm-white cards and a lower outlined strip. The active-services card holds the image's
  one red panel and is the focal point; the wallet amount sits on an inverted graphite slab.
  Text and figures are about 6% larger than the reference for phone readability.
- **Data.** Only the three existing real values: wallet RIGHT (toman, exact), active services
  CENTER, referrals LEFT. The reference's weekly referrals, services near renewal, monthly usage
  and nearest renewal are not shown as data; those rows say where the details live in the bot.
  No «آخرین فعالیت» or other activity panel.
- **Text.** Persian labels are drawn in the image (Vazirmatn UI, OFL, shaped with HarfBuzz) and
  every digit is Latin `0-9`. The title is the configured brand; the internal project name or
  a brand the face cannot draw is never drawn and the neutral «داشبورد» is used instead. The
  Telegram caption is unchanged.

### 1.6 Owner directive 2026-11-10 (Issue #93): no internal project name in visible output
Directed by the owner in Issue #93 and the conversation of 2026-11-10. It supersedes, for every
visible surface, the §1 «Brand» bullet, the P5-U14 default brand «FlexVPN» and every earlier
brand-audit exemption for visible copy.
- **Rule.** The internal project name, in any case, spacing, hyphenation, Unicode look-alike or
  Persian spelling, never appears in anything a customer, an admin or the owner can see: every
  Telegram bot screen, button, popup, notification, caption, file name and the bot profile,
  the Admin, the payment Mini App, and every Telegram message of the server installer and
  manager, including examples, help texts, test messages, defaults and error messages.
- **Brand.** Visible copy uses the installation's configured commercial brand. Without one (or
  when an older release saved the internal name) the bot, notifications and Admin header show
  the neutral «فروشگاه», the Home image and its title «داشبورد», the payment page «پرداخت» and
  the Admin title «مدیریت». The internal name can never be saved as a brand (also not by the
  installer), and the Telegram profile sync refuses it.
- **Stored data.** Older stored values (brand, custom texts, templates, plan, category and
  TestOffer names, service labels, support/guide/channel/maintenance settings) are shown with
  the brand, or without the name for short names («تست FlexVPN» → «تست»); the bot's Telegram
  guard replaces anything a source missed. Stored rows are never rewritten silently; settings,
  plans and TestOffers are fixed in the Admin (versioned and audited). Links,
  @usernames, e-mail addresses, code blocks, callback data, provider usernames and financial,
  provider and audit records are never changed.
- **Exact Admin names (owner clarification, same day).** Every visible name is the exact value
  saved in the Admin (brand, Home title and image, plans, categories, TestOffers, texts and
  templates); no invented, generic or rebranded substitute for a valid saved name. A
  customer-chosen service label wins for that service's title; otherwise the title is the
  current plan/TestOffer name (automatic labels follow an Admin rename; the per-customer «-2»
  of decision A stays), and the service screen's plan field is always the exact Admin name. A
  new value that names the project is refused with an explained message (`internal_name`).
- **Out of scope (technical identifiers, never rendered to customers or in the Admin):** the
  server CLI command, Python packages, environment variables, headers, cookies, database,
  Docker and file names, and the English server-console output of the installer/manager.

## 2. Products, PasarGuard and lifecycle
- Exactly one PasarGuard connection for new services (§6.4); earlier connections may stay for their existing services without renewal. Admin manages connection settings, available groups, nodes where applicable, plan/category mappings, subscription templates and TestOffers (§2.1; the earlier trial-policy system was removed, its records stay). Multiple countries are generally delivered in **one subscription URL**; do not presume one subscription per country.
- Test configurations follow the approved extensible Test Offer contract in §2.1: each verified customer may claim each individual offer once by default. This supersedes the former global one-trial-per-account rule. The existing Phase 2 lifetime allowance foundation remains historical evidence, not an implementation of TestOffer.
- **On Hold**: purchased new subscription validity starts upon first successful connection, with state modeled and tested against actual PasarGuard API behavior. Do not guess provider endpoint names.
- Renewal: purchaser chooses from the regular existing plans only. **New time validity is the new plan duration (e.g. 30 days), NOT current remaining days + 30**. **Unused traffic is carried forward and added to newly purchased traffic**. If the subscription is active, reset duration from renewal activation time; clearly model pending/on-hold edge cases and document any unresolved provider behavior. Owner decision 2026-12-02: an unused On Hold service also takes the new plan duration and keeps waiting for its first connection (unused 50 GB / 30 days + 100 GB / 90 days = 150 GB / 90 days), the same on PasarGuard and X-UI.
- Renewals and provisioning must be idempotent. Payment accepted but temporary PasarGuard failure => durable job/retry and manual review; never lose money, double-create accounts, or mark fulfilled prematurely.
- Keep paid/trial subscription kind separate from operational states provisioning/on_hold/active/expired/disabled/error, with provider reconciliation and audit trail.
- Before confirming renewal, show a compact preview of remaining, added and resulting traffic, replacement time entitlement, price and funding summary.
- Auto-renew is independently opt-in per eligible paid subscription, default OFF. Desired preference survives temporary operational failures. Trigger at the configurable remaining-time OR fresh remaining-traffic threshold. Insufficient funds pauses charging and creates one top-up action; sufficient funds after that failure require explicit cycle-bound confirmation before charging. Manually entered discount codes never carry over. Global user-bot disablement pauses charging without erasing preferences. §13 is authoritative.
- Gift purchases require an existing verified recipient account, displayed verified identity and purchaser confirmation. Gift renewal (renewal codes) was removed (§6.6); renewal orders created earlier still settle and refund as before. Purchaser error after confirming the wrong recipient has no refund.
- Support volume-and-duration products, reseller-specific catalogs/prices, admin-controlled discounts and stock/configuration validity.

### 2.0 Owner amendment 2026-11-29 (Issue #102): ended services are reminded, then removed
- A service whose traffic or validity ended, as verified by the provider, and that is not renewed
  or reactivated is **removed permanently after 7 days by default** (configurable 1–90 days, or
  off): its account is deleted at the provider through the customer-deletion executor, it leaves
  the customer's service list once the provider confirms, polls stop and its non-evidence state
  history is pruned. Orders, payments, ledger, terms, trial grants (repeat-test prevention) and
  the subscription tombstone stay. A purchase afterwards creates a new service.
- During the grace period the customer gets by default three messages, each at most once per
  service and cycle: at the end (the existing end notice), after 3 days and after 6 days (0–3
  messages, times and texts editable in Flex OS; every message before the removal). Every
  message has a buy button for the same plan, or the purchase menu when it is no longer sold.
- Never removed: a service with traffic or time left (admin disabling, a customer block, a
  provider outage or an unknown state are not an end), or while a payment, renewal, traffic
  purchase, refund, auto-renew decision, unresolved provider operation or sync problem is open;
  a provider read from the last hour must confirm the end. A renewal or reactivation cancels the
  pending reminders and removal. Ends found late (before this policy or after a long outage) get
  no old notice and a fresh grace, spread out so nothing is removed or sent in bulk.
- An automatic removal is not a voluntary deletion and never records a forfeited refund right.
  This supersedes the earlier "hide only" expectation for ended services; §5 (voluntary deletion)
  is unchanged.

### 2.1 Test Offers — backend foundation in E.1; delivery deferred to E.2

The native bot entry is **🧪 دریافت کانفیگ تست**. Admin may define ANY NUMBER of test offers.
Use generic **TestOffer**, **ProvisioningProfile** and **TestGrant** domain concepts. Do not
hard-code DIRECT/TUNNEL infrastructure categories or a closed ConfigType enum. TestOffer
supports display name, short description, enabled state, order, traffic, duration, semantic
emoji, provisioning profile and limits/policy. A generic ProvisioningProfile maps delivery
configuration without exposing infrastructure names to customers; management may remap
an offer without changing its customer-facing identity/name.

Default claim allowance: each verified customer may claim **each individual TestOffer once**.
A customer can receive A once, B once and C once. Another claim of A requires an explicit
management reset for that customer/offer. Admin supports reset of one selected offer for one
user and reset of all test offers for one user. A reset appends an audited allowance/reset
effect; it never deletes earlier TestGrant/history. Existing Phase 2 TrialPolicy/TrialGrant
lifetime allowance remains historical implementation evidence and does not already implement
this per-offer model. E.1 implements the per-offer backend; actual delivery remains E.2.
D.2 itself added no TestOffer schema, migration or claim/reset execution.

### 2.2 Owner decision 2026-12-01 (Issue #110): adding a service bought outside the bot
- «سرویس‌های من» → «افزودن سرویس قبلی»: the customer sends the subscription link or (X-UI only)
  the `ss://` config of a service already on the panel. A valid link or config matched to exactly
  one real panel account (through the panel's own API) is enough: no admin approval, proof of
  purchase, OTP or password change. Sharing the config after the sale is the customer's
  responsibility.
- The same account is registered as the customer's service: no new client, and nothing on the
  panel changes (quota, usage, validity, key, link, state). One account is one service: adding it
  again shows the existing one; an account registered to another customer is never moved or
  shared (transfer needs a separate owner decision).
- **Exactly zero financial effect** at adding: no order, payment, ledger entry, wallet, discount,
  commission, stock, cost, refund right or sale. Only later real operations (a renewal) are
  financial, through the existing flows.
- Not added (with a short reason): unlimited quota or validity, a disabled account, several
  groups, periodic reset, a staged next plan, an On Hold timeout, an X-UI cipher other than
  `aes-256-gcm` or an inbound that is not sellable, an unsynchronized destination, an ambiguous
  match.
- Owner decision 2026-12-02: an added service follows exactly the same rules as a bought one
  for validity end, exhausted traffic, notices, reminders and automatic removal (§2.0, the same
  Flex OS settings), without a renewal in the bot first. A service that had already ended before
  it was added gets the existing late-end treatment (no old notice, a fresh spread grace). Its
  origin is kept only for correct data and financial history, never for a different policy.
- Adding is limited automatically to 5 attempts per customer per minute (no setting). An added
  PasarGuard account is managed by its numeric id, so any username the panel allows works.

## 3. Wallet, money, profit, commission
- User wallet with history of top-ups, spending, gifts/bonus, earlier transfers, commissions, reversals and manual adjustments; immutable double-entry ledger and correct balances under concurrency.
- Wallet-to-wallet transfer was removed (§6.6): earlier transfers stay in history and an authorized admin may still reverse one with audit while the recipient holds the cash. Promotional/bonus balance is non-transferable, cannot be refunded as cash, and is service-only. An eligible service refund restores its promotional contribution as promotional credit under §5.
- Top-ups can be arbitrary amounts within admin-configured boundaries. Admin may define tiered percentage **bonus credit** based on deposited amount. Track bonus separately from cash funds.
- Service purchase funding may be cash, bonus, or combined, selected by the user. Combined funding automatically consumes selected available balances; applicable bonus smaller than the price may all be consumed. Allocate the normal unique exact-payment amount for any remaining bank portion; prevent duplicate debits. Payment-matching uplift is not credited back to the wallet.
- Direct referral links; main dashboard shows count only. Admin-configured commission applies to the real-money portion of all eligible purchases AND renewals, excluding promotional/bonus-funded value. On refund reverse available/unspent commission; spent commission creates neither negative cash nor later debt recovery. No multi-level referral network.
- Authorized resellers have distinct pricing/wholesale privileges; selected manually by admin, with full admin policy control. Ordinary buyers never inherit reseller prices.
- Reporting distinguishes gross revenue, discounts, promotional bonuses, cost of goods, referral payouts, refunds and net profit. Admin can define **cost per GB** (example 1,500 tomans) and retail rate (examples 7,000 or 8,000 per GB); profit is based on recognized net proceeds minus configured costs and commissions rather than treating revenue as profit. Clarify and document handling of unused carried traffic, VAT if applicable, multi-currency and refunds before using financial totals as authoritative.
- Normalize financial storage into integer minor accounting units, explicitly support IRR (rial) versus toman display (1 toman = 10 rials), no floating-point monetary calculations.

### 3.1 Owner amendment 2026-12-01: monthly business expenses in net profit
Extends the owner-approved profit policy (`docs/PHASE5B3_CHECKPOINT.md` §4); everything else in it stays.
- **Recording:** one simple record per Jalali month in Flex OS (`/business`, «هزینه‌های ماهانه»): panels, servers, extra traffic, IP and other costs, in toman, with their total. Empty = not entered (never zero); 0 = a real zero. Only the owner records and changes the current month, as often as needed, with no confirmation; admins with `business_dashboard.read` view. A new month starts empty; earlier months keep their saved figures and are not changed from the form. A save carries the form's month; once a new month has started the server refuses it and the form reloads for the new month.
- **Service cost choice (one per month, kept from the previous month until changed):** «هزینهٔ هر گیگ پلن‌ها هم کم شود» (usage or combined: the monthly fields hold only costs not already in the per-GB cost) or «فقط همین هزینه‌های ماهانه» (fixed: the plans' per-GB cost is neither deducted nor reversed on refund). Costs of free and test services go in the monthly fields. No allocation to panels, products or orders, and no per-panel or per-product profit. While the per-GB cost is deducted, sales whose per-GB cost is zero are counted and shown as a warning.
- **Profit based on recorded expenses** = sales after discount − approved refunds − cost of services sold (per-GB, when chosen) − net referral commission − promotional, top-up bonus and manual wallet credit − recorded monthly expenses. A month uses its full recorded expenses (the current month too, from its first day); a day or week uses an approximate share by the actual days of the Jalali month, marked as approximate. Not-entered fields are listed and the profit is not compared. Wallet top-ups are never sales; top-up bonus credit is a credit expense when granted.
### 3.2 Owner amendment 2026-12-01: automatic Telegram sales reports
- **When (Asia/Tehran):** daily at 00:00 for the whole previous day; weekly on Saturday at 00:00 for the previous Saturday–Friday; monthly on the first day of the Jalali month at 00:00 for the whole previous month. Only the latest ended period is sent (late by at most a day, two days for weekly, three for monthly), checked when queued and again right before each send; after a longer worker or Telegram outage old reports are skipped, never sent in bulk.
- **Who:** in Flex OS (`/business`, «ارسال خودکار گزارش فروش در تلگرام») the owner turns each report on or off and chooses its admins. Only active admins with `business_dashboard.read` can be chosen, and both are rechecked right before every send; a revoked admin gets nothing more, and an admin who lost access or was deactivated is dropped from the choice without blocking a change or turning a report off.
- **Content (short, for a quick read):** Persian digits and separators (an owner exception to §1.4 for these reports only), whole toman, bold headings and key figures, few emoji; zero, unchanged and small (<10%) items are left out. Daily: sales, new customers, revenue after refunds, total costs, approximate profit or loss, notable changes against the previous day, best-selling product. Weekly adds the best sales day, best-selling products and sold traffic; monthly (full month expenses, not approximate) adds the average sale and the largest recorded expenses. Simple fixed comparisons add notable points (profit turned to loss or back, unusually many refunds, monthly profit margin). Every figure comes from the §3.1 profit statement; no per-panel or per-product profit, no AI text; full detail stays in Flex OS. Profit is compared only when both periods have every expense entered and no zero per-GB cost sale while that cost is deducted; a percentage only against a positive previous value (the same rule in Flex OS). Missing expenses, zero per-GB cost sales and open order and refund problems (a capped count reads «۱٬۰۰۰ مورد یا بیشتر») are shown briefly.
- **Delivery:** one outbox event per period and one delivery per admin through the existing Telegram delivery (rate limits, retries; an unconfirmed send is never counted as sent or repeated). A «مشاهده داشبورد مالی» button opens `/business` in the admin Mini App.
## 4. Payments: scope and platform boundary
- Owner requests **NO Telegram Stars implementation** for this project. Do not add it or other unrequested payment gateways.
- Latest owner clarification supersedes the independent-storefront design: **bot creates order → opens payment-only Mini App → backend confirms payment → bot receives the result**. Telegram platform compatibility remains an external prerequisite before enabling live digital-service checkout. Phase 1 implements foundation shells only, without payments or Stars.
- Payment-only Mini App: display exact amount/destination for an existing order, accept receipt upload, show payment status, and communicate with backend/bot. No service dashboard, traffic, expiry, subscriptions, wallet, account management or VPN configuration. Use original responsive London Blue styling. *(Styling superseded by §1.2; displayed amounts by §4.5 and §4.6, 2026-11-01.)*
- Multiple Iranian bank/card destinations configurable by admin with editable bank catalog/accurate icons, card/account details, activation state and rotation. Never store the user's real bank/account numbers, example screenshots or private information in this document/repository.
- Order has short opaque unpredictable checkout reference/token (not unprotected sequential identifiers), server-side expiry and a payment window currently 15 minutes (admin-configurable), state history, assigned card, quoted final exact amount and audit metadata.
- Admin-configurable **minimum upward amount increment**, step, maximum uplift, per-card constraints and expiry/late-payment grace policy. Example: plan price 50,000 tomans; users may receive 50,010 and 50,015. **NEVER go below configured list price.** Concurrency-safe unique reservation at least by (destination account/card, quoted exact amount) across simultaneously matchable orders; consider late SMS delays so expired values are not irresponsibly recycled. At exhaustion do not silently reuse amount: offer another eligible card or safe pending/decline state.
- Card/account destination and exact amount each support one-tap copy on a practical mobile row/card target, with immediate unobtrusive feedback. Display grouping/formatting is allowed; copied destination and payable value must be exact, clean and banking-app-friendly. Show the configured countdown and accuracy warning. Payment receipt upload is **required**.
- At normal expiry disable normal receipt upload; the exact amount reservation may later be reused. Offer a separate "paid outside the allowed time" path accepting a late receipt for manual admin review. Late claims never automatically settle; the timely-receipt SMS grace exception is defined in §4.1. Preserve delayed bank/SMS evidence for review, route nonexact/incorrect amounts to manual review, and retain multiple receipts for an unresolved attempt without overwriting earlier evidence.
- Confirmation/acknowledgement button: disabled for a fixed **five seconds** so users can read instructions. Admin controls after how many successful payments to stop showing that extra friction. UI must not claim that button is proof of payment.
- Text warns that non-exact amounts can require **up to 24 hours** for manual review; do not guarantee immediate approval.
- Card-transfer modes in admin: (a) manual review for each receipt immediately; (b) bank SMS assisted matching with human review when uncertain. Mode switches must not orphan in-flight orders.
- Android SMS forwarding app -> secure webhook; no bank API. Verify webhook identity/signature, defend against replay, store encrypted/restricted records, deduplicate messages, protect endpoint from exposure and never accept a buyer-provided screenshot alone as conclusive proof.
- Parse bank-format messages robustly; **deposit "واریز"** only for credit matching. **Withdrawal "برداشت"**, card PURCHASE messages ("خرید"), OTP/verification messages ("رمز") and balance-only alerts must never create payment credit. Treat SMS lacking trustworthy sender/transaction IDs as insufficient for fully conclusive attribution; ambiguous collision, missing SMS, invalid amount or uncertain source => human review.
- For manual mode, send pending receipt (image/media + amount + buyer + order link) promptly to authorized admins with approve/reject/reason *(notice content and its three buttons: §4.5; both modes and toman amounts: §4.6)*. For SMS mode, match an unexpired attempt when sufficiently corroborated, otherwise queue for review; after the configured window alert relevant admins for an unconfirmed receipt, even if the phone is offline. Expired/late claims require manual review; timely-receipt delivery grace follows §4.1. Retain evidence and reservation history.
- Atomic approve/reject transitions with database locking, idempotency and permission checks: **only ONE admin action can win**, only ONE wallet credit or VPN fulfillment. Other admins see reviewed status (who/when), related receipt and no active approve/reject buttons; stale Telegram callbacks must be rejected server-side.
- Support clear rejections with admin-provided reason visible to buyer, plus payment dispute records and reconciliation histories. Do not handle automated outward bank transfers.

### 4.1 Approved Phase 3-C payment rules
- Canonical accounting is integer rial. Manual **CREDIT ACTUAL AMOUNT TO CASH WALLET** requires an admin-entered positive integer **toman** amount, converted exactly ×10. SMS amount is helpful context, never the automatic input to this manual action; conflict with reliable SMS requires an explicit override reason. Cash credit does not settle the order or grant promotional credit.
- Secure Android SMS Gateway ingestion authenticates raw bytes/timestamp/device over HTTPS before parsing, persists private raw evidence and atomically queues durable processing, and deduplicates device/event/message IDs plus a defensive fingerprint. Backend sender allowlists are mandatory regardless of device filtering. Store device receive, signing, server arrival and bank transaction times separately.
- Mellat v1: four lines `حساب{account}`, `واریز{amount}`, `مانده{balance}`, `YY/MM/DD-HH:MM`; implicit **rial**, balance never payment. Configurable sender aliases include `+9815560001` and `Bank Mellat`. `05` means Jalali 1405; `05/07/08-19:23` means 1405/07/08 19:23 Asia/Tehran (2026-09-30 15:53 UTC).
- Tejarat v1: header `*بانک تجارت*`, account, explicit rial deposit, channel (`همراه بانک` or `شتاب`), explicit rial balance, full Jalali date, time on separate lines. Configurable sender `TejaratBank`; normalize using Asia/Tehran then UTC. Neither verified format supplies a bank reference; never invent one. Sanitized templates and exact implementation contract are in `docs/PHASE3C_SMS_GATEWAY.md`.
- Persian/Arabic digits, comma variants, Arabic/Persian letters and harmless whitespace normalize deterministically. Unknown structures, units, dates and noncredit messages are never guessed into a deposit. Other banks use a safe bounded structured CREDIT template or a versioned parser, not unrestricted admin regex.
- Each bank/parser has OFF / SHADOW / AUTO; new or changed parsers start SHADOW and need explicit authorized activation. Personal TEST senders remain permanently shadow-only even with exact matches. Test evidence cannot settle orders, consume production reservations/evidence or move money. Expose protected parsed/destination/candidate/reason results for testing.
- Configurable authorized devices and account aliases map bank SMS accounts to customer-visible card/account destinations and device/SIM. Ambiguous mapping means manual review. ONLINE / STALE / OFFLINE / DISABLED health uses authenticated heartbeats, configurable stale/offline thresholds, one outage/recovery notification per episode and automatic failover to manual for affected destinations. Preserve unresolved receipts/evidence. Configurable rolling parser UNKNOWN/error thresholds suspend AUTO, notify admins once per incident, and require explicit recovery.
- Normal window defaults to **15 minutes**. A normal receipt submitted **before its original deadline** allows up to **15 additional minutes** of configurable SMS delivery grace, retaining the exact reservation safely. AUTO still requires authentic verified CREDIT, exact destination/amount, one unambiguous candidate, safe unconsumed evidence, effective AUTO/healthy device, and bank transaction time **inside the original normal window**. After grace: manual review. No timely receipt means no automatic acceptance after the normal deadline, even if later SMS reports an earlier transfer.
- A separate **واریز خارج از زمان** action is available for **one hour after the original normal deadline**, a typed policy default. One open late claim per attempt, repeated taps idempotent, multiple receipt files retained; manual-only, never reacquire the old amount. After this hour hide the late action while preserving history and support access.
- **خرید جدید** is available immediately after the normal deadline, independently of an old late claim. It creates a distinct legitimate current-price order/payment attempt, fresh unique amount, current eligible destination and new window. Never repurpose the old attempt or mix their evidence; capacity exhaustion is explicit.
- Unmatched/unresolved CREDIT always persists. Relevant active/recent/late cases surface regardless of amount. Only unrelated credits are subject to configurable notification amount bounds; alert dedup prevents spam. No unrelated order is settled. *(Unrelated credits send no Telegram notice since §4.5, 2026-11-01.)*
- One authorized financial admin is sufficient for **ACCEPT FOR ORDER**, **CREDIT ACTUAL AMOUNT TO CASH WALLET**, or **REJECT / UNRELATED**. Keep reason/actor/time and evidence, support independent bank verification without usable SMS, and prevent matcher/admin or multi-admin double effects. Stale actions reveal finalized status. Later SMS can join an existing accepted payment without paying twice.
- Accepted payment, allocation, frozen wallet hold consumption, balanced ledger, attempt/order payment state, amount release and fulfillment outbox intent are atomic. Evidence is financially single-use, including repeated receipt bytes. Service base and matching uplift remain separate. Full-wallet payment can finalize without fake SMS/bank payment. PAID / AWAITING FULFILLMENT is separate from provider fulfillment; provider failure cannot reverse payment state or trigger repayment. Backend permissions/audit and database invariants cannot be disabled in settings.

### 4.2 Payment support and future payment-only UX
The future Payment Mini App always provides **مشکل در پرداخت؟ ارتباط با پشتیبانی**,
opening the bot's purchase/payment support conversation. It is available during active
checkout, expired checkout, the late window, pending manual review, rejected/problem
states, and after the late window closes. The conversation stays in Telegram; the Mini
App remains payment-only, without a support dashboard or account/wallet/service pages.

The secure handoff uses an opaque payment-support reference, never raw internal UUIDs or
sensitive data in a public URL. Verify Telegram identity and attempt ownership server-side.
Authorized support context may include customer, order, attempt/state, expected amount,
bank, deadline, receipt count, late claim and review status. Never disclose signing/provider
secrets, unrelated SMS or another customer's information. Full support flow/UI is deferred.

| Future checkout state | Required actions/presentation |
| --- | --- |
| Active | Destination, rial/toman exact amounts (rial only since §4.5; rial with a smaller toman equivalent since §4.6), one-tap copy, countdown, normal receipt upload, payment support |
| Normal deadline passed | Normal upload disabled; immediately show **واریز خارج از زمان** (one hour), **خرید جدید**, **ارتباط با پشتیبانی** |
| Late window ended | Hide late action; keep new purchase and support |
| Manual review pending | Clear pending-review state and support |
| Rejected/problem | Clear reason/state and support |

### 4.3 Owner amendment 2026-10-20: exact-amount ownership and automatic approval
Approved in `docs/prompts/CLAUDE_LIVE_PAYMENT_AUTO_APPROVAL_AND_ADMIN_CRUD_EN.txt` (docs branch `docs/live-bugfix-backlog-20261020`); supersedes conflicting wording in §1 (unique amounts), §4.1 and §8.2 for these points only.
- **Uplift ceiling:** the matching uplift never exceeds **1,500 toman** (15,000 rial), the default maximum. Recommended defaults: start +1, step +1 toman. Larger values are rejected with a Persian error (never silently clamped) in the Admin Web, the API and, for new policies/attempts, the database. Existing policy versions and historic attempts are not rewritten; quoting caps an older larger maximum at 1,500.
- **No fixed amount count:** any free offset within the policy may be used; on exhaustion use another eligible card, otherwise show a clear temporarily-unavailable message and notify payment admins (at most hourly).
- **Exclusive ownership is exactly `[created_at, deadline)`:** the amount is reusable at the deadline whatever receipts, grace, late claims or worker lag exist; the quote path releases expired holds itself. A paid or cancelled attempt keeps its amount until its own deadline, never longer. A timely receipt keeps its SMS grace for **matching**, not the reservation.
- **Fresh-first, non-sequential quotes:** unused amounts first, then recently used, then amounts an unpaid engaged prior holder may still pay (until 24 hours after that holder's deadline, the matcher's horizon); one of the cheapest of the best rank is drawn at random (e.g. +1, +21, +70). Recent use is a ranking preference only.
- **Bank minute is an interval** `[HH:MM:00, HH:MM+1)`: AUTO requires that interval inside `[created_at, deadline)`. A minute straddling creation is never AUTO from uniqueness alone (order 10:00:30, unrelated transfer 10:00:10, SMS 10:00:41 → review). A minute straddling the deadline is AUTO only if the SMS reached the server before the deadline. Example AUTO: order 10:00:20, transfer 10:01:10. An SMS never precedes its transfer: a credit that reached the server before the order existed is never that order's AUTO, and when the bank minute starts after the SMS arrived (bank clock ahead) it bounds the transfer only within the 120-second skew allowance (release gate 2026-10-21).
- **Attribution:** a credit settles automatically only with exactly one attempt whose window overlaps the transfer minute and no unpaid engaged prior holder of the same amount on that card within 24 hours (engaged = opened the payment page, uploaded a receipt or filed a late claim; e.g. Ali sees the amount, pays late into Reza's window → review). A post-deadline transfer is manual only. Claim-only rules and blanket historical candidate counts are not used.
- **Decisions are honest:** a second decision on a decided review returns `409 already_decided`; ACCEPT on a review whose order another attempt already paid returns `409 order_already_paid` (use cash credit or reject); rejecting or cash-crediting an older attempt never releases stock held by the same order's live attempt; reused receipt bytes return `409 receipt_already_used` (never a raw 500, never in AUTO); an admin may explicitly exclude already-used receipt bytes with a written reason after independently verifying a separate deposit (append-only audit, history kept). Only genuine, unconsumed linked CREDIT SMS can fund a decision or force its selection; a documented no-SMS decision remains possible. Sold-out stock returns `409 plan_sold_out` without any financial effect.
- **Telegram review notices** offer approve/reject (opening the guarded wizard with its final confirmation, never a one-tap settlement), receipt and details buttons per the recipient's own permissions; after a final decision every sent copy is disarmed best-effort. *(For reviews in MANUAL_REVIEW mode superseded by §4.5, 2026-11-01; in both modes by §4.6.)*

### 4.4 Owner amendment 2026-10-21: Issues #40–#44 (bank SMS, attribution, cards, phone connectivity)
Approved with four conditions in the owner's Stage 0 approval (branch `fix/payment-sms-40-44`). It supersedes the §4.1 health/failover sentence, and the §4.3 prior-holder clause, for these points only. Evidence: `docs/archive/SMS_CONNECTIVITY_AND_PING_COST_20261021.md` and `docs/payment-auto-approval-benchmark/2026-10-21/`.
- **#40 Telemetry never gates money.** Ping status, battery and heartbeat age do not decide AUTO and never create reviews. AUTO still requires every evidence gate: HMAC/replay, enabled device at decision time (`DEVICE_DISABLED`), enabled production sender of the same bank, mapping, parser AUTO without drift, exact amount and card, bank-minute timing, timely unique receipt and single-use evidence.
- **#41 Exact attribution only.** A credit links only to invoices of the same exact amount on the same card that existed before the bank minute and before the SMS arrived. There is no cross-amount linking or "amount mismatch" candidate. Owner policy: on a reused amount the holder whose own 15-minute window holds the transfer minute takes it, and an earlier engaged holder no longer blocks it. A credit no invoice can own stays independent, under Admin «واریزهای بدون سفارش همخوان»:
  * filters and append-only notes;
  * one guarded reconciliation into a verified customer's CASH wallet, which requires:
    * independent bank verification;
    * a typed rial amount equal to the SMS amount;
    * a reason and a final confirmation;
    * the `payment_cash_credit` permission and an idempotency key.

  The reconciliation is one atomic posted two-line journal (bank asset → customer cash) with audit and a customer notice. The database keeps one financial effect per SMS: each consumption names exactly one payment *or* one reconciliation, and a deferred trigger checks coherence.
- **#42 SMS-ready cards first.** In SMS_ASSISTED, a new quote prefers cards with a complete SMS route; the admin's priority applies within each group. A complete route means:
  * an enabled mapping on an enabled device, with no conflicting slot;
  * a live AUTO parser for the bank;
  * a production sender for the bank.

  Telemetry never reorders cards. A card without a route is a last resort: the payment page says «این پرداخت نیازمند بررسی دستی است», a receipt opens an immediate review (`NO_SMS_ROUTE`), and payment admins get at most one alert per hour. Issued attempts never change card.
- **#43 Independent states.** Enabling an SMS mapping never restores an archived card. A card is restored only by its own explicit control («بازیابی کارت برای پرداخت‌های جدید»), with active, eligible and priority set separately. A concurrent edit is refused (`409 stale`), and only new quotes are affected.
- **#44 Connectivity is inferred by the server only.** Contact means the server receive time of any authenticated event. The states are `CONNECTED` / `SUSPECT` / `INFERRED_OFFLINE`, with configurable thresholds (initial 70 s / 115 s for the stock app's fixed 45 s Ping).
  * There is no adaptive or remote Ping, and no phone or Android change.
  * «تازه‌سازی» re-reads the server snapshot.
  * Each outage episode has one Telegram message per SMS-read admin, edited in place.
  * A new message comes only after 60 minutes of contact without an offline-length gap.
  * `SUSPECT` and warn/fail Pings appear in the panel only.
  * Pings and app starts are stored as evidence of contact, without a processing job.

### 4.5 Owner amendment 2026-11-01: manual verification, receipt notice, rial display, sales and chat hygiene
Approved by the owner on 2026-11-01. It supersedes, for these points only:
- the §4.3 Telegram-notice bullet, and BUG-010's «never a one-tap settlement», for reviews in
  MANUAL_REVIEW mode;
- the §4.1 notification bounds for unrelated credits (no Telegram notice any more);
- «rial/toman exact amounts» in the §4.2 table;
- PDF among the accepted receipt types for new uploads;
- Issue #48's decision of 2026-10-22 (one aggregated message, deleted after 4 hours);
- the P5 Part 3 rule that keeps payment rejections in chat, for the `payment_rejected` chat copy
  only.

Plan and stages: `docs/archive/ROADMAP_20261101.md`.

**Manual verification (global MANUAL_REVIEW mode, §14).**
- Phone connection, SMS reception, Ping status and SMS matching are not prerequisites and play no
  role in approving a payment. SMS ingestion may continue as evidence (§14) and never has a
  financial effect in this mode.
- The customer transfers the quoted exact amount and uploads a receipt image in the payment Mini
  App. The bot sends that image with the order data to the owner and authorized admins. The admin
  verifies the deposit personally in the bank account, outside the system, and is responsible for
  that check.
- **«تأیید واریزی»** settles in one tap, with no wizard, question or extra confirmation. It uses
  the attempt's expected exact amount and starts the related fulfillment: new service, renewal or
  wallet top-up credit.
- **«رد واریزی»** rejects in one tap.
- **«رد واریزی با دلیل»** asks only for the reason text, then rejects and shows that reason to the
  customer.
- A one-tap rejection shows a fixed neutral customer text. Internal notes are never shown to the
  customer.
- The decision, the admin's identity and the time are audited. These stay code and database
  invariants:
  - RBAC, idempotency and transactional locks;
  - a single winning decision with no concurrent or repeated decision;
  - single-use receipts, no double debit and no duplicate provisioning.
- SMS-specific gates (choosing linked SMS evidence, typing the amount, SMS override reasons) are
  not imposed on these decisions.
- A wrong one-tap approval is corrected only through the refund and correction paths; the owner
  accepted this risk.
- SMS_ASSISTED mode and its automatic approval stay unchanged, without regression. Its guarded
  review wizard stays for reviews that involve SMS evidence. *(The one-tap decisions apply in
  both modes since §4.6, with the guarded wizard kept for cases one tap refuses.)*
- Switching the mode never orphans or double-settles an in-flight payment: at most one
  settlement, whichever path wins.

**Receipt notice.**
- One Telegram message per review and recipient: the receipt photo above exactly three buttons,
  «تأیید واریزی», «رد واریزی» and «رد واریزی با دلیل». There is no fourth button, no «مشاهده
  رسید» and no wizard.
- The caption shows:
  - the customer's username, or numeric ID;
  - the plan;
  - the operation: purchase, renewal, or wallet top-up when relevant;
  - the order amount and the exact transfer amount.
- New uploads accept common image formats only (JPEG, PNG). Stored receipts in any earlier format
  stay intact and viewable in the Admin Web.
- After a decision, every recipient's copy shows the outcome and the deciding admin. Its buttons
  are removed, and earlier buttons have no financial effect.
- A later receipt for the same review updates the existing message instead of sending another.
- Telegram errors never repeat a financial decision.
- Wallet top-up reviews use the same structure, adapted to a top-up (no plan).

**Unrelated deposits.** A credit with no matching valid order is recorded in the database and in
the Admin «واریزهای بدون سفارش همخوان», without any Telegram notice. Order-related reviews keep
their notices.

**Payment Mini App amounts.** *(Superseded by §4.6: rial primary with a smaller toman
equivalent.)*
- Every displayed amount is in rial, with the word «ریال» and thousands separators: payable
  amount, unique amount, details, statuses and amount messages.
- «کپی مبلغ» copies exactly the rial amount (`rial_copy_value`) as plain digits, with no
  separators, spaces or unit.
- Displayed, copied, reserved and expected amounts are identical.
- The unique-amount, uplift-ceiling (§4.3) and reservation rules are unchanged. Other bot and
  Admin amounts change only where consistency requires it.
- In manual verification the page never promises automatic approval. After a receipt it shows
  «پرداخت شما ثبت شد», a short explanation and «برگشت به ربات». *(Title wording superseded by
  §1.4, 2026-11-09: «رسیدت با موفقیت ثبت شد».)*

**Sales statistics.** *(Superseded by §4.6: no new sales statistics; Stage 3C cancelled and
the existing reports are kept as they are.)*
- «خریدهای امروز» and «تمدیدهای امروز» are separate totals.
- The sale amount is the final plan price after discount, excluding the matching uplift.
- A sale is recognized at successful settlement (unchanged policy,
  `docs/PHASE5B3_CHECKPOINT.md` §4), on Asia/Tehran days.
- Rejected, failed and pending payments are excluded.
- Payment and service delivery are separate states: a delivery problem is reported separately and
  never reverses the sale.
- Sale amount, wallet share, bank-received amount and uplift are reported separately; existing
  accounting and financial history are unchanged.

**Chat hygiene** (messages sent after the release that implements it).
- Messages sent before that release are not cleaned.
- Every new message type has a defined retention through the existing `chat_retention`; no second
  cleanup system.
- The `payment_rejected` chat copy is deleted 60 minutes after it was delivered (#50A). Its
  delivery stays mandatory, and the reason stays visible in order history and on the payment page.
- Purchase, payment and delivery status messages are edited in place where Telegram permits.
- Temporary messages are deleted when their use ends. Important or action-required messages stay
  until resolved.
- Telegram's 48-hour delete limit applies: older messages are disarmed instead.
- Cleanup never deletes database records, orders, receipts or financial history, and it is safe
  across retries, restarts and failed edits or deletes.

### 4.6 Owner amendment 2026-11-01 (Stage 3 final decisions): one-tap review in both modes, notice amounts, Mini App amounts, sales
Approved by the owner on 2026-11-01 with the Stage 3 implementation request. It supersedes, for
these points only: the §4.3 Telegram-notice bullet and BUG-010's «never a one-tap settlement» in
**both** payment modes (§4.5 limited them to MANUAL_REVIEW); §4.5 «Its guarded review wizard
stays for reviews that involve SMS evidence»; the §4.5 Mini App rule «every displayed amount is
in rial»; the §4.5 sales-statistics bullets that ask for new totals; and the roadmap's OD-1, OD-2,
OD-3 recommendations and Stage 3C.

**OD-1 — one-tap decisions in both payment modes.**
- Every unresolved payment that requires human review offers the same three actions in MANUAL
  and SMS_ASSISTED: «تأیید واریزی» (one tap, the attempt's authoritative expected amount, no
  amount entry, SMS choice or second confirmation), «رد واریزی» (one tap, a fixed neutral
  customer text) and «رد واریزی با دلیل» (asks only for the reason text, shown to the customer as
  plain text). Purchases, renewals and wallet top-ups use the same actions.
- SMS_ASSISTED automatic approval is unchanged; an automatically approved payment needs no admin
  action and produces no review notice. AUTO and an admin tap are serialized by the payment
  pipeline lock: whichever commits first wins and the other changes nothing.
- Financial safety is mandatory and stays in code and database: the existing RBAC
  (`payment_review.accept` / `payment_review.reject`), pipeline and row locks, single winning
  decision, idempotency, single-use receipts and SMS evidence, settlement uniqueness and audit.
- Bank SMS on a one-tap approval: no linked exact-amount credit → the admin's own bank check
  decides; exactly one linked, unconsumed credit owned by this attempt alone → it is spent by
  the approval inside the guarded transaction. Anything else fails closed with a Persian
  explanation and the guarded path («جزئیات» wizard or Admin Web): several linked credits, a
  credit shared with another open review or candidate attempt, or a credit already consumed by
  another payment or reconciliation (it may be the same transfer). Reused receipt bytes, a sold
  out plan or an order already paid also fail closed. No generic override reason bypasses
  ambiguous, consumed or conflicting evidence.
- Mode switch SMS_ASSISTED → MANUAL queues an immediate re-evaluation of every live attempt with
  a receipt and no decision, so it becomes a manual review at once (one notice, no settlement).
  Switching back keeps open reviews, decisions and evidence; a later SMS may settle such an
  attempt automatically, and a tap then reports the existing outcome.
- New receipt uploads accept JPEG and PNG only on every server entry point (payment page, late
  receipt, bot), whatever an older policy version lists; new policy versions may list only these.
  Historical policy versions and stored PDF receipts are never rewritten and stay viewable.

**OD-2 — Telegram admin review notifications use toman only.** Every amount in a payment-review
notification (order price, exact transfer amount) is shown in toman only, converted exactly from
the authoritative rial value; a fractional toman is shown, never rounded away (the unique amount
must stay recognizable); no rial secondary amount. This rule is for Telegram admin notices, not
the payment Mini App.

**Payment Mini App amounts.** *(Digits: Latin `0-9` since §1.4, 2026-11-09.)* The payable
amount is shown large in rial, with a smaller, subdued toman equivalent directly below; both come from the same `payable_amount_rial` by exact
integer/string conversion (fractional toman shown when needed). «کپی مبلغ» copies only the exact
rial amount as plain ASCII digits, without separators or unit. Displayed, copied, reserved and
expected amounts stay identical; quoting and the uplift ceiling (§4.3) are unchanged.

**Receipt notice (Stage 3B), both modes.**
- Recipients: the owner and admins holding `payment_review.read`, `payment_review.accept` and
  `payment_review.reject` (rechecked at send time); nobody else receives the receipt photo.
- One Telegram message per review and recipient: the latest receipt as a protected photo (a
  legacy PDF as a protected file) with a plain-text caption — customer (@username and numeric
  ID), operation (purchase, renewal with the service name, gift, wallet top-up), plan, order or
  top-up amount and exact transfer amount in toman (OD-2), bank with the card's last four
  digits, receipt time and, when not just manual mode, the review reasons.
- Exactly three buttons: «تأیید واریزی» alone on the first row, «رد واریزی» and «رد واریزی با
  دلیل» below. When one tap cannot approve safely (ambiguous or already spent bank SMS), the
  first button opens the guarded details instead; rejections stay one tap.
- MANUAL: sent as soon as the receipt is processed, with no SMS needed. SMS_ASSISTED: only
  when the payment needs human review, with the existing timing and immediate exceptions
  (`NO_SMS_ROUTE`, ambiguous evidence); an automatically approved payment sends none.
- A later receipt edits every sent copy in place (new photo and caption), never a new message.
- After a decision every copy shows the outcome, the deciding admin (or automatic SMS) and the
  Tehran time, without buttons. Edits are best effort: a Telegram failure never repeats or
  reverses a decision, and a stale button's tap is refused by the domain.
- Bank SMS never notifies in MANUAL mode. A deposit without a matching order never notifies
  (Admin «واریزهای بدون سفارش همخوان» only; notices queued earlier are skipped), so the
  unmatched notification bounds no longer apply. In SMS_ASSISTED an order-related credit that
  could not settle notifies only when no candidate has a receipt notice already.

**OD-3 — phone-health notifications unchanged.** `sms.device_*` and phone-connectivity notices
keep their current behavior in both modes; Stage 3 does not redesign phone-health monitoring.

**Sales statistics — no change (Stage 3C cancelled).** The existing Telegram bot and Admin sales
statistics are sufficient: no new metrics, charts, APIs, dashboards or breakdowns. Existing
statistics and reporting behavior are preserved.

### 4.7 Owner amendment 2026-11-02 (Stage 4A): checkout sessions and price changes
Approved by the owner on 2026-11-02 with the PR #64 corrections.
- Purchase and payment-method buttons work for **10 minutes** after their screen was shown,
  measured on server time (checkout snapshot, or the server-side conversation state of the gift
  flows), never on data carried by the button. An expired button, or one from a keyboard without
  a server-side session, creates and charges nothing and shows «نشست شما به پایان رسیده است.
  لطفاً دوباره از منوی اصلی شروع کنید.» with «بازگشت به منوی اصلی». A new screen starts a new
  session. Orders, payments in progress, receipts, history and services are unaffected.
- Price changes: the owner disables the bot before changing prices. No extra mechanism exists
  for it; the shown price, plan version and every wallet part are still re-validated before any
  order or hold, and a renewal whose terms changed is shown again with the new terms.
- A frozen payment method is never replaced: a button for another method shows that the method
  is already chosen and offers to continue the payment or view the order.
### 4.8 Owner amendment 2026-11-02 (Stage 4B): chat retention times
Approved by the owner on 2026-11-02 with the Stage 4 implementation request. It supersedes the
P5 Part 3 12-hour default for status messages and, for the unified order-status message only,
the P5 Part 3 rule that keeps renewal and gift results in the chat; §4.5 chat hygiene otherwise
stays as written.
- Status messages (`chat_retention.Retention.STATUS`: trial or service ready, first connection,
  link changed, and the Admin "resolved/recovered" follow-ups) leave the chat **3 hours** after
  successful delivery (`FLEXVPN_CHAT_STATUS_RETENTION_SECONDS`, default 10800, was 43200).
- The `payment_rejected` chat copy keeps its own setting
  (`FLEXVPN_CHAT_REJECTION_RETENTION_SECONDS`, default 3600): 1 hour after successful delivery.
- The unified order-status message (#50B) leaves the chat 3 hours after it was successfully
  edited or sent in its final successful state (purchase «سرویس آماده شد», renewal or gift
  completed) — never earlier, and never while it shows a delayed or follow-up state.
- Telegram's 48-hour limit is measured from the message's original send time; older messages
  are disarmed, never reported as deleted.
- Unresolved, action-required, receipt, support and independent financial messages stay.
- The retention times are an Admin setting only (§6.6; no environment override). Messages
  already scheduled keep their time.

## 5. Refunds
- Defaults: customer self-service OFF, time limit **24 hours / 86,400 integer seconds**, traffic limit **200 MB decimal / 200,000,000 integer bytes**. Ordinary eligibility requires **BOTH <= limits**. Time starts at authoritative successful financial settlement of the target purchase/renewal, never order creation, registration, /start or first connection. Policies are admin-configurable/versioned; each request freezes its governing policy and evidence.
- Measure traffic for the purchased entitlement; renewal calculations retain pre-renewal usage and measure only subsequent consumption. Stale, missing or contradictory evidence is unverifiable/manual operational status, never assumed zero. Free trials/test grants have no cash refund merely because they have a subscription record.
- Native bot action **درخواست بازپرداخت** appears only when enabled, eligible, attached to a paid purchase/renewal, without a conflicting case or voluntary-deletion forfeiture. Backend enforces the same gate, verified identity, silent blocking and required-channel checks. Authorized management correction remains available while self-service is OFF. Refunds never become a customer payment Mini App dashboard.
- For a bank service contribution, ask for the FULL card number the customer claims funded the original transfer. Normalize Persian/Arabic/ASCII digits and ordinary separators to 16 digits. Management checks the claimed source card **manually in mobile banking**. Do not infer it from SMS, require SMS source-card data, invent a bank/ownership API, or automatically verify ownership.
- Full claimed cards are sensitive: restricted storage/retrieval, masked ordinary views, no card values in logs, URLs, general audit or outbox/customer messages. Authorized review management may retrieve the full value where necessary. Future bot acknowledgement: **درخواست بازپرداخت شما ثبت شد. نتیجه نهایی از طریق ربات اطلاع‌رسانی می‌شود.** Ineligible actions show a concise Persian reason; blocked users remain silent.
- Eligible wallet-only refunds complete automatically and atomically: refund snapshot, cash restoration, promotional restoration, referral correction, entitlement rollback/termination, fulfillment fence and durable notification. No manual approval solely for internal sources.
- Any bank contribution enters **PENDING_REVIEW** and suspends service with an explicit refund restriction and case link. APPROVE restores cash and promo immediately and creates the bank SERVICE BASE liability: **BANK_PAYOUT_PENDING**. REJECT requires a reason, has no financial effects, resumes the prior entitlement, and gives **NO time compensation or expiry extension**.
- Bank payout is manual. Management uses **بازپرداخت بانکی انجام شد** after transferring funds, producing **COMPLETED**. Tracking/reference code and internal note are optional; never require fabricated tracking. Mixed refunds do not wait for bank transfer to restore internal funds. Payout completion never repeats wallet restoration.
- Refund exact settled provenance: cash-wallet contribution to CASH, promotional contribution to PROMOTIONAL, bank service-base contribution to bank liability. **Discount and unique matching uplift are NOT refunded.** Uplift remains historical bank cash in its separate accounting component, excluded from refund/referral bases. Original orders, receipts, SMS evidence and journals remain immutable history; a refund is a new financial event.
- Discount redemption/use count and per-customer allowance remain consumed. A previously successful buyer does not become “new” after a refund. Historical successful purchases remain part of buyer audiences and new-user eligibility.
- Restore every promotional bucket separately with its original source/provenance/restrictions and remaining lifetime at consumption. Five days remaining means five days from restoration; three means three; no expiry stays no expiry. Insufficient legacy evidence is recorded as unverifiable instead of inventing provenance. Promotional credit never becomes cash or transferable value.
- Reverse referral commission only to the extent provably recoverable/unspent. Spent or uncertain value becomes an explicit linked **unrecovered referral commission cost/correction**. No negative wallet, debt, seizure of future earnings or unrelated future cash. Conservative lower bounds may under-recover rather than fabricate cash lots.
- **SERVICE_NOT_DELIVERED / PROVISIONING_FAILURE** is an explicit correction category when payment succeeded but delivery did not. Normal time/traffic thresholds may be bypassed; wallet-only can complete automatically, while bank contribution still requires manual review/payout. Running/uncertain external mutations must reconcile before financial finalization.
- Voluntary permanent deletion/revocation forfeits ordinary refund rights, preserves a tombstone and financial history, and is distinct from refund termination/provider failure. Before deletion the bot must prominently warn: **حذف سرویس باعث از بین رفتن حق بازپرداخت می‌شود.**
- Approved purchase refund terminates only that purchased entitlement; it must never remain usable. Preserve subscription history. If service is absent, fence creation; if present, create a durable revocation intention. Review suspension/revocation failures remain operationally visible; internal normal operations are blocked even when the provider cannot immediately disable service. Live PasarGuard execution is a later phase.
- Approved renewal refund restores **exact pre-renewal remaining bytes, original expiry/time, prior term and lifecycle**. Example: 2 GB / 2026-10-20 -> +50 GB -> 52 GB -> refund restores exactly 2 GB / 2026-10-20. Still-valid prior entitlement remains usable; elapsed/exhausted prior entitlement expires normally. For A then B, refund B restores the state before B and does not undo A. Historical non-latest/insufficient rollback evidence must not silently overwrite later entitlement. The refunded operation is final; a distinct future renewal remains possible.
- Every provisioning/renewal creation, claim/dispatch, pre-mutation check and result/state application must recheck authoritative finality. At-least-once outbox retries cannot resurrect refunded work. Database uniqueness, immutable effects, balanced journals, deterministic short locks and backend authorization are non-configurable invariants. No external provider/Telegram calls occur under financial locks.
- Management lists/searches/filters cases and inspects original customer/order/subscription, policy/time/traffic evidence, source amounts, original payment/receipts under their own permissions, referral recovery, payout and audit timeline. Actors come from server sessions; read/review/payout/policy permissions are separate. Durable intents cover submission, rejection, wallet completion, bank approval/payout and provider reconciliation/operational visibility.
- Global reporting must retain gross revenue, discounts, promo/cash/bank funding, uplift, refund amounts, recovered/unrecovered commission and recognized net effect. Final reporting UI remains deferred; **per-admin P&L/salesperson accounting remains prohibited**.

## 6. Administration — separate Telegram Mini App
- Administration is Telegram Mini App only, without username/password login. Installer numeric ID seeds owner authorization, never authentication. Before issuing an admin session, validate Telegram Mini App initData server-side and resolve an authenticated identity in active authorized admin/owner records. Phase 2 has an internal handoff/session boundary only; the external verifier remains deferred.
- Owner or sufficiently permitted admin may authorize another Telegram numeric ID. Only that verified authorized identity may use management; removal revokes access. Backend authorization is mandatory even if the bot hides the entry button. Expose per-user admin menu buttons where Telegram supports them.
- Responsive professional **separate** management design (related colors, but denser layout with tables/graphs), full Persian RTL, fine-grained RBAC including both action-level permission and whether a section is visible. Owner can create/edit/revoke admins and roles.
- Admin-editable without code: plan names/groups/volume/duration/price/costs/currencies, trials, provider mappings, bank cards and SMS formats/settings, manual/SMS review mode, unique increments, reseller rights, referral percentage, wallet bonus tiers, notifications, guides/client imports, premium emoji defaults/fallbacks, bot message templates, images/banner, site copy, terms/privacy/refund policies, campaigns/coupons/gifts/lotteries and abusive behavior rules.
- Dashboard highlights: active users, today's sales, current month's sales, **net profit**, and highest-spending customers descending. Do **not** put pending-payment or soon-expiring lists on the main dashboard (these belong in operational subsections).
- Separate operations screens: customers & statuses, subscriptions, orders, finance/ledger, receipt moderation, refunds, support tickets, products/categories, provider & groups, bank accounts, promo/referrals/resellers, admins/roles, notifications, logs and backup.
- Support ticket + direct messaging including text/media/files; message history and admin assignment. Current D.1 broadcast foundations support **ALL users** and **historical BUYERS**; delivery respects Telegram rate limits/consent. Non-buyer/reseller segmentation is not currently implemented; reseller audiences are deferred with reseller support.
- Notification thresholds for traffic/time expirations configurable from admin.
- Global user-bot availability switch shows an editable maintenance message to ordinary users and pauses auto-renew charging while preserving desired preferences. Authorized admins retain management access to re-enable it; infrastructure needed to preserve state safely continues. D.4 supplies the backend charging gate; final native-bot maintenance rendering remains deferred.
- Reasonably changeable business/operational values use typed/versioned admin configuration: payment timeout/unique amounts, renewal/refund thresholds, referral/bonus policy, backup intervals/retention/receipt count, messages/templates and similar settings. Balanced ledger, idempotency, Telegram verification, backend authorization, immutable financial history and duplicate-settlement prevention remain code/database invariants, never mutable settings.
- Export finance/user data to CSV/XLSX; paginate large tables and provide search/filtering.
- Preserve user and financial records in DB per owner's requested retention policy, but implement data security, access audit, defined backup retention and a future compliance/erasure workflow as required by applicable law.
- Admin Mini App manages scheduled backup intervals, local retention count and a restorable ZIP package, optionally sent via a dedicated Telegram backup bot/destination. No application-level ZIP password/encryption is required. Include DB and required restoration/configuration material plus a configurable recent receipt-image count (currently roughly 20–30); older images may be absent after restore but transaction/DB history remains. Exclude caches, Docker images, logs and replaceable bulk. Simple restore workflow must create an emergency current-state backup and validate compatibility/integrity before destructive steps. Store credentials outside git.
- Abuse prevention for discount codes and unusual order patterns; no unnecessary AI-agent customer support features.

### 6.1 Simple Persian management language

Keep backend names precise, but use simple Persian admin labels with one-sentence
explanations for every non-obvious option. Example: **ریست کانفیگ تست کاربر** —
**با این گزینه کاربر می‌تواند دوباره از پلن تست انتخاب‌شده استفاده کند.**
Do not expose “Reset User Test”, “Eligibility Reset” or “Provisioning Eligibility Override”.
Admin login remains verified Telegram Mini App initData → authorized numeric identity →
server session, with no username/password replacement. Admin is a separate Telegram Mini App;
customer web remains payment-only, including no refund/account/wallet/service dashboard.

### 6.2 Owner amendment 2026-11-01: complete administration
Approved by the owner on 2026-11-01. Plan: `docs/archive/ROADMAP_20261101.md` stage 5.
- *(Narrowed by §6.6, 2026-11-30: Admin controls are for business and operational values;
  internal technical behavior uses automatic defaults.)*
- Every record or setting that can legitimately be changed has the matching Admin Web control:
  - edit, for anything editable;
  - delete, for anything that may be physically deleted;
  - archive, disable or restore, for anything with history or dependencies.
- Backend capabilities without an Admin control get one. A safe API is built where one is
  missing.
- Nothing manageable is left out only because it is hard to build. Each real security or
  technical exception is documented with its reason.
- Financial records, the ledger, receipts, payment evidence and audit records stay immutable.
  Corrections use new balanced, audited entries (§3).
- RBAC, validation, audit and stale-write protection apply to every control. Labels follow §6.1:
  simple, clear Persian. The panel stays complete yet uncluttered.
- G1, G2, G4, G5 and every other real gap in `docs/archive/ADMIN_CRUD_AUDIT_20261020.md` are resolved
  as the roadmap describes.
- Scope: capabilities the backend supports. Features not yet built in the backend (Q46
  campaigns/lotteries, Q51 segments, Q63 abuse rules) remain requirements outside this
  amendment.

### 6.3 Owner amendment 2026-11-02: Stage 5 decisions
Approved by the owner on 2026-11-02 with the Stage 5 implementation request. It adds to §6.2.
- *(Narrowed by §6.6, 2026-11-30.)* **Complete administration is a release requirement.** Everything that can logically be
  changed, removed, disabled, archived or restored from the panel gets that control. Examples:
  bank cards (card number, bank, account holder name), SMS mappings and devices, payment
  settings, products, plans, categories, stock and prices, roles and permissions, media, messages
  and bot settings. A simple correction (for example a wrongly typed card holder name, or a card
  whose number changed) must never need direct database or server work. The capability matrix
  (`docs/ADMIN_CAPABILITY_MATRIX.md`) lists every row; the project is not declared complete while
  a row has an open gap without a documented reason. Stage 5 builds the backend, API and BFF;
  stage 6 builds the panel controls.
- **Change follows the nature of the data.** Plain data without history may be edited or
  physically deleted. Data with history is disabled, archived, restored or replaced by a new
  version. Financial records, transactions, receipts, the ledger and audit records keep their
  history and are corrected only by new, traceable operations, never by destructive deletion.
- **G14 is dropped.** No admin session list or per-session revoke is built in stage 5 or 6.
  Authentication, logout and the existing security behavior stay unchanged.
- **G1 approved (card correction and replacement).** Card details are corrected from the panel by
  replacing the card with a new version: the old card row and its payment history stay intact,
  the stored card number is reused unless a new number is given, and a new number is validated
  like a new card. The replacement is refused while the old card can still receive money for an
  open attempt, so no current payment, bank SMS or earlier transaction is attributed to the new
  card; anything ambiguous goes to safe manual review, never to a wrong automatic approval. The
  database change is minimal: at most one live card per card number, enforced by the database.
  A bank SMS keeps the card it was resolved to when it was received; a later mapping move or card
  replacement never re-attributes historical SMS through the current mapping (owner, 2026-11-02),
  and correcting card details never rewrites earlier payments.
- **G2 approved (SMS mapping copy or move).** A mapping is copied or moved to another device, SIM
  or card with the stored account hash, atomically, with audit and idempotency. Conflicting
  enabled mappings are refused so they can never approve a payment wrongly. Re-typing the account
  digits is no longer a proof step.
- **G5 approved (reversal of a mistaken credit).** One selected cash or promotional grant is
  reversed exactly and completely; other credits are untouched. The ledger and the grant state
  change together in one transaction. Spent, held or expired credit is never reversed unsafely;
  negative balances, double reversal and history changes are impossible. Existing ledger and
  grant mechanisms are reused; no new financial engine.
- **G4:** a role is archived only while no admin holds it, safe against a concurrent assignment;
  the owner role is never archived; archived roles can be restored; roles are never deleted.
- **Settings parity (stage 5E):** business settings that exist only in the environment become
  versioned panel settings, with one source each: the published panel value, else the default
  (§6.6 removed the environment override). Secrets and sensitive infrastructure values never move to the
  panel.

### 6.4 Owner amendment 2026-11-03: delete, replace and restore (Issue #78)
Approved by the owner on 2026-11-03 (Issue #78; design `docs/archive/ISSUE78_DELETE_REPLACE_DESIGN.md`).
It adds to §6.2 and §6.3.
- Every card, SMS phone, parser, mapping, category, product, plan version, PasarGuard connection
  and admin has a «حذف» control in the Admin Web. A record without protected history is
  physically deleted; otherwise it is archived: hidden from lists and pickers, history intact,
  visible through an archive filter. The backend decides by explicit dependency checks; database
  constraints are the final guard.
- Archived categories and products are restored as disabled (replaces the archive-is-final rule
  of G11), and a product may change category. A plan version that was ever used is never
  physically deleted.
- Exactly one PasarGuard connection accepts new services. After a genuinely NEW panel cutover,
  earlier connections stay available only for existing link/usage and non-renewal management;
  legacy renewal and auto-renew charging stop. No customer service is migrated between panels
  automatically. PasarGuard API keys stay in the server configuration, one secret reference per
  panel.
- A removed admin loses access, roles and assignments at once; re-adding grants only new roles.
- **Cutover (PasarGuard).** Operation A, a verified same-panel URL/key change, retains normal
  authorized renewals and old pending orders without rewriting frozen identity. Operation B, a
  different panel, ends legacy renewals, auto-renew charges and new-sales admission on the old
  connection, while old VPN subscriptions stay connected and managed. Legacy users buy a NEW plan
  on the new panel. Admins may copy the bot catalog definitions to new verified profiles in the
  Admin Web (not the customer payment Mini App). Orders placed before the cutover that await
  payment or fulfillment go to a separate, audited manual delivery approval on the new panel or
  to refund/credit; original payment and provider evidence is immutable. This overrides any older
  legacy-renewal statement.

### 6.5 Owner amendment 2026-11-11: Issue #95 stage 1
Approved by the owner in Issue #95 and its stage-1 task. It adds to §2, §11 and §12.
- **Gift renewal code consumption** *(codes are no longer issued or accepted, §6.6; this rule
  still settles orders created earlier).* A one-time gift-renewal code is consumed only by the
  successful settlement of its renewal order. Previews, order creation, opening the payment
  page, cancelling and an expired payment window never consume it. The code still names one
  service of one owner; the renewal order fixes its plan and price. When several open orders name
  one code, the first settlement binds it and every other order is refused before funding or a
  new payment window; a payment that still arrives for it is not settled and goes to manual review
  (cash credit). An order created while its code was valid may settle after the 48-hour code
  window. Reissuing a code revokes the earlier unused one, including for unpaid orders naming it.
- **Admin self-tests.** The owner and admins holding `trials.manage` (any scope) may claim any
  number of independent tests of an enabled TestOffer for their own account, each with the
  offer's own terms; every extra claim is an audited allowance record, earlier tests are never
  deleted or reset, and one confirmation screen yields at most one test. Ordinary customers keep
  each offer once (§2.1).
- **Membership checkpoint.** A lapsed verified membership check is re-verified once at the next
  action that needs it; a member continues, a non-member sees the gate, and a Telegram failure
  fails closed as a temporary "try again", never as "not a member" or "recipient not found".

### 6.6 Owner amendment 2026-11-30: simplicity, fewer settings, quick Telegram admin
Approved by the owner on 2026-11-30 after the complexity audit. It narrows §6.2/§6.3 and
supersedes the sentences it names elsewhere.
- **Admin controls.** An Admin control is built only for business and operational values that
  really change in daily work: prices, products, plans, traffic, durations, bank cards, payment
  policy, stock, messages, test offers and admin access. Internal technical behavior uses a
  sensible default or automatic detection; a new panel setting needs a real operational need.
  Existing active values are never reset when a control is removed (new versions keep them).
- **Automatic settings.** Phone connectivity thresholds (SMS) and receipt size and types are
  automatic (new policy versions keep the current values); never-used SMS notification settings
  are removed. Replay, drift and financial matching settings stay, as do the uplift start, step
  and ceiling. The checkout reading pause is a fixed 5 seconds; the success threshold stays a
  setting. Chat retention is an Admin setting only.
- **Provider writes** start automatically once the panel taking new services has its key, a
  clean compatibility check and synchronized groups; per-write gates still apply.
  `FLEXVPN_PROVIDER_MUTATIONS_ENABLED=0` is the operator's emergency stop and always wins.
- **Removed features** (records, journals and rights already created stay): gift renewal codes
  (orders created with a code still settle once), customer-to-customer wallet transfers (earlier
  transfers stay reversible by an authorized admin), customer service renaming (names chosen
  earlier stay), the old trial-policy system (TestOffer replaces it), the customer's
  Rich/Classic choice (§1), the one-off `brand_cleanup` and `e2_live` tools.
- **Telegram admin** is for quick daily work: a persistent reply keyboard in the admin's
  private chat (customer search, payment review, wallet charge, service management, manual
  free service, test reset, Premium emoji, status and problems, sales summary, the web Admin and
  back to the customer menu), built from current permissions; every press is rechecked on the
  backend. Ticket handling, broadcasts, advanced reports and complex settings are web Admin only;
  ticket and problem alerts still reach admins in Telegram and open the web Admin.
- **Fewer steps.** Viewing, copying links, balances, reports and navigation need no
  confirmation; known information is not asked again; a financial action, permanent deletion, a
  refund, a sensitive access change or an irreversible action keeps exactly one confirmation.
  Payment acknowledgement and receipt requirements stay.
- **No confirmation for manual free services and manual cash credits** (owner decision
  2026-11-30, Telegram admin and Flex OS): once the customer and plan, or the customer and a
  valid amount, are known, the service is created or the wallet credited at once and the result
  is shown; no confirmation screen and no reason question (a fixed reason is recorded).
  Authorization, validation, idempotency, ledger and audit records stay; do not add these steps
  back. Zeroing a balance keeps its confirmation and reason.
- **Flex OS** groups related pages on one page with sections (operations, wallet, payments,
  banks, bot content); each section keeps its own permission.
- **X-UI (Issue #101; owner decision 2026-12-01: panel 3x-ui 2.8.11, Shadowsocks `aes-256-gcm`
  only, Shadowsocks-2022 disabled, no automatic Xray restart, panel-internal bugs after launch;
  contract and stage B rules `docs/XUI_CONTRACT.md`):** one PasarGuard and one X-UI connection
  take new services at the same time (one per provider type); one shared financial and business
  logic, including the renewal policy (§2); the adapters handle only real panel differences and
  no X-UI snapshot or capability value is invented. A product's destination (Group or Inbound)
  is chosen from the Telegram admin and Flex OS and applies to new sales only; each product may
  have one optional test of its own. X-UI services get the subscription link and the direct
  config, each delivered on its own. FlexVPN automatic renewal is not offered for X-UI services
  until its own tests are done (manual renewal works).

### 6.7 Owner amendment 2026-12-02: final pre-sale simplification
Approved by the owner on 2026-12-02. It supersedes every earlier refund rule (§8.3 and the
refund parts of §6, §11 and later sections) and the customer-assignment parts of §6.2/§6.3.
- **Refunds removed.** No customer refund request, Admin refund case, payout, policy or
  provider refund work exists any more. Earlier refund records, ledger entries and reports stay
  as history and keep their meaning; the upgrade stops while refund work is still open.
  Corrections are new auditable ledger entries.
- **Customer assignment between admins removed.** OWN scope applies only to manual free
  services; customer and service permissions are global. Support-ticket assignment stays.
- **Mixed payment** (wallet + card): until it is paid the customer can cancel; the order
  closes and the wallet hold, stock and discount share are released (refused while a receipt is
  under review). An abandoned unpaid order closes after its late-payment window.
- **Discount** share is reserved at the order's final reservation and kept until it is paid,
  cancelled or closed.
- **Referral commission** comes only from real bank money (card payment or wallet money from a
  verified bank top-up).
- **Payment review.** Automatic approval on: when no matching deposit SMS arrives by the
  deadline the receipt goes to the admins with «پیامک واریز با این مبلغ شناسایی نشد. لطفاً
  پرداخت را بررسی کنید.»; with no working SMS path it goes at once. Automatic approval off: the
  receipt goes at once without that sentence. A receipt image alone never settles. Debit,
  purchase, password and balance SMS are named as such and are not format changes.
- **Payment page session** ends with the payment deadline (or the late-payment window after it);
  reopening never extends it and there is no separate setting.
- **SMS cleanup.** Flex OS removes SMS with no financial effect (one or all on a page, audited);
  SMS linked to a payment, review or deposit is never removed and consumed SMS never becomes
  reusable.
- **Card and SMS format.** Adding or replacing a card sets its bank's SMS format; a different
  existing format is refused with a plain error.
- **Smaller items.** Payment support opens the support chat set by the admin (also in
  maintenance mode); service history shows the latest 10 events, newest first, in the bot and
  Flex OS; every numeric input accepts Persian, Arabic and English digits; a failed Telegram
  profile sync names its reason; old unreferenced uploaded files are removed automatically
  (receipts and financial files never); changes made directly in a panel are no longer tracked
  as a separate generation.
- **Home (owner decision 2026-12-03).** The Home text is only the brand name, bold (centred in
  Rich Mode), and «از منوی پایین، گزینه موردنظر خود را انتخاب کنید.»; no welcome, title emoji or
  wallet, service and referral values. The dashboard image stays below the text. Rich Mode is
  used with the classic photo Home as fallback; the menu buttons are unchanged.

## 7. Engineering and quality gates
- Suggested stack: Python FastAPI + aiogram; PostgreSQL + Alembic; Redis and reliable background workers; Next.js/React admin; Docker Compose; reverse proxy and TLS. Adjust components only if engineering evidence supports the change and record rationale.
- One durable source of truth for orders, payment attempts, wallet entries, service lifecycle, settlements and idempotency keys. Use DB transactions/constraints; avoid relying on in-process locks for distributed flows.
- Strict authentication and request validation; Telegram user identity validation, admin RBAC, CSRF/XSS defenses, session hardening, rate limits, audit logs and safe file upload validation. No personal banking details in ordinary logs.
- Config via environment/.env.example; real tokens, passwords, PasarGuard credentials, SMS webhook secrets, bank personal data, screenshots and actual receipt images **never** go in git or prompt examples.
- Test suites MUST cover: duplicate/concurrent payments; order-amount uniqueness under bursts; deposit vs withdrawal vs OTP parsing; late SMS; manual-vs-SMS switch; two simultaneous admins; retry/provisioning and idempotency; rollover GB & duration reset; wallet partial purchase/transfers; cost/referral/refund accounting; authorization; backup+restore. Include load/concurrency tests for spikes.
- Build real, executable modules and working interfaces, not mockups. Mock external PasarGuard and SMS for pre-production tests, but do not claim real integration passed unless tested against verified, authorized environments.
- Keep development changes in branches/PRs with reproducible tests and truthful incomplete-work lists; user prefers minimal speculative iterations and zero gratuitous designs.
- Simplicity and efficiency are permanent rules (owner decision, 2026-11-30): the simplest correct solution; no speculative features, options, dependencies, services or abstractions; no duplicated logic; one authoritative source per rule. A relevant test runs once: only tests related to a change, never repeated on unchanged code. Complete suites, benchmarks, soak, chaos and load tests run only for proven need or on owner request (scale target: at most 10,000 registered customers), and CI runs only the checks of the changed areas, with no rerun after merge. None of this weakens the financial, identity, RBAC, idempotency or data-integrity requirements. Details: `AGENTS.md` (Engineering principles, Validation). No production rollout until entire agreed release is tested.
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
- Late claims and evidence after SMS grace are retained for manual reconciliation; never auto-settle an expired or reassigned reservation. The timely-receipt exception in §4.1 applies before final expiration. Keep independent order and bank-event timelines with admin-visible reasons.

### 8.3 Lifecycle, economics and refunds
- Personal service labels affect FlexVPN/Telegram only; URL rotation requires verified provider support. The buyer cannot suspend/pause their service; permanent revocation retains the admin tombstone and financial history described in section 1.
- Admin-set cost basis **per GB** must be used in **net profit**, with plan-specific selling price, actual discounts, promotional bonus liabilities, referral payouts and appropriate costs. Cost-reporting method for bundle duration and rollover usage should be clearly disclosed, not guessed.
- Eligible direct referrers earn admin-configured commissions on **each** eligible subsequent purchase and renewal. No obligatory tracking list of referred users in buyer UI; dashboard count is enough.
- Refund entry follows §5: self-service toggle, BOTH settlement-time/traffic conditions, claimed source card only for bank funding, wallet-only automatic completion, bank/mixed manual review/payout, explicit suspension and exact renewal rollback. Enforce backend eligibility and finality; **never auto-transfer bank funds**.

### 8.4 Scope discipline and configuration
- Explicitly no mandatory referral for card payments; no referrals-per-person ceiling, no multi-level commission scheme. Resellers/wholesale have special pricing only for admin-authorized individuals.
- No end-user custom visual theme switcher. Profile icon is owner-managed; graphic assets/emoji defaults, policies, announcements and client links are admin-configurable.
- Only normal system tests necessary for production correctness; do not burn agent time creating speculative demos, mockup galleries or unrelated prototype variants. Automated tests for critical financial behavior ARE necessary.
- User wants full launch readiness in a single coordinated rollout, not incremental public launches; incremental development/PRs are allowed and encouraged.
- Backup interval, retention, receipt-image count and safe restore follow section 6; ZIP password/encryption is not required. Restore must be operator-confirmed and tested.
- Sensitive administrative data remains restricted; persistent account/transaction records do not override applicable retention/privacy obligations. Scope of a buyer’s Mini App must remain restricted to payment for an existing order.
- There are **no production credentials** in this specification. The exact Panel v5.4.1 source contract is verified in `docs/PASARGUARD_CONTRACT.md`; E.1 uses synthetic tests only.
- At live integration, discover the installed PasarGuard version and inspect its actual OpenAPI/Swagger/official source through the provider adapter. Authorized controlled tests on the owner's real panel/test account are permitted later; do not guess endpoints or quota semantics.

## 9. Traceability
See `docs/REQUIREMENTS_TRACEABILITY.md` for an item-by-item mapping of **initial answers 01-64** and **supplemental answers 01-25**, including mutually clarified choices and operational acceptance requirements. Agents must check that mapping before marking functionality complete.

## 10. Phase 1 installation and configuration clarification
- First server installation asks for Telegram Bot Token (hidden), Main Admin numeric Telegram ID, optional username, and payment/admin HTTPS origins. No source-file editing is required.
- The installer creates the bot's private runtime configuration, owner account and highest-permission role. Repeated identical installs are safe; rerunning installation must not silently transfer ownership.
- All plans, pricing, traffic, duration and rules are administered from the separate admin dashboard; the bot only consumes configuration. There are no hard-coded product seed values.
- The backend is authoritative for payment completion. Mini App client messages or closing the webview cannot mark an order paid. Future handoff requires verified Telegram identity, order ownership and a short-lived order-scoped session.
- This clarification supersedes older independent-storefront wording. It does not expand the Mini App into a general customer app or authorize implementation beyond Phase 1.

## 11. Phase 3-D.1 approved promotions and customer controls (2026-10-02)

This section supersedes older ambiguous economics/UI wording. It specifies backend
foundations now and hard requirements for the later Bot/Admin UI; it does not authorize
Phase 3-D.2, final gift flows, auto-renew, provider fulfillment or public deployment.

### Discounts and funding
- Percentage and fixed-rial codes support all/specified plans, purchase/renewal/both,
  start inclusive/end exclusive, total uses and per-purchaser uses. Eligible gifts use
  **purchaser** attribution. “New user” means no previous successful **paid** purchase
  or renewal, never registration/account age. No geography/device/reseller expressions.
- Preview, remove and replace codes before funding. Invalid/ineligible/expired/exhausted
  attempts preserve the order. Applying does not consume usage; authoritative settlement
  consumes once, with database concurrency protection. Frozen history retains code, type,
  configured value, calculated amount, policy version and eligibility basis.
- Calculation: list price → discount → promotional credit → cash wallet → bank base
  remainder → separate exact-payment uplift. Uplift is real bank cash, never service base,
  promotional value or referral base. Combined funding consumes promotional credit first.
- Integer rials are canonical. Percentages use integer basis points (100 bps = 1%). Both
  discounts and commissions round **down to whole rials**, consistently. Fixed discount
  is capped at price; fully discounted orders are supported. Ordinary bot/admin money is
  displayed in tomans, preserving fractional tomans exactly where necessary.
- Manual codes never silently carry into automatic renewal. A future auto-renew campaign
  needs explicit eligibility; no auto-renew engine is included here.

### Promotional credit and reversals
- Separate ledger-backed promotional grants are service-only, non-transferable and not
  refundable as cash. Sources: manual admin, campaign, customer-care/service compensation;
  retain source/reason/actor/time and journal linkage. Optional explicit expiry or no expiry.
- Consume earliest expiry, then oldest grant, then stable ID; non-expiring grants last.
  Immutable allocations retain which buckets funded each hold/order. Expired unreserved
  value is unavailable and is removed through posted adjustments. Existing reservations
  survive expiry and zeroing until settled/released; released expired value cannot be reused.
- Old anonymous Phase 3-C balances are explicitly marked as legacy ledger checkpoints,
  not fabricated historical grants. Original ledger/hold history is preserved.
- D.2 refunds restore cash to cash, each promotional contribution with original restrictions/provenance and remaining lifetime, and bank service value through manual payout (§5). Exact-payment uplift is never refunded. D.1 did not execute refunds; D.2 adds the refund foundation.

### One-level referrals
- One immutable effective referrer per customer. Use an opaque invitation at onboarding;
  customers cannot reassign, self-refer or form cycles. No recursive/multilevel payouts.
  Any future administrative correction must be privileged, explicit and fully audited.
- One global versioned percentage applies to all eligible successful purchases and renewals,
  including later ones. No per-plan/tier/per-admin matrices. Commission base excludes
  discounts, promotional value and uplift. Only proven real-money service contribution counts.
- Commission becomes available immediately at authoritative financial settlement, **before
  provider fulfillment**, as a ledger credit to the referrer's **cash** wallet. Settlement,
  redemption, commission, allocation, wallet debit and durable intents commit atomically.
  Retry/concurrent processing cannot create another financial effect.
- Unknown-origin/admin/referral cash remains spendable; conservatively exclude it from
  referral base. Proven bank-to-wallet credits minus all cash debits and existing holds form
  a safe lower bound, snapshotted in funding. This may undercount eligible mixed cash rather
  than fabricate provenance; a later cash-lot model may refine it without rewriting history.
- Notify through durable intent: «یکی از زیرمجموعه‌های شما ...» with percentage and exact
  toman amount (Stage 5.5, §1.3: aggregated per 60-minute window into one edited message). Never disclose referred name, username, Telegram ID, subscription or payment
  identifier. Telegram failure cannot undo committed settlement; sends occur outside locks.
- D.2 reverses provably recoverable commission and records unrecovered commission cost separately. Spent commission never creates negative cash, debt or future recovery (§5).

### Main management and access
- Granular authorized management: discount policies, promotional grants/expiry, global referral
  rate; non-zero wallet user list/search; separate cash/promo inspection; cash grant and promo
  grant; zero cash/promo/both; block/unblock; broadcasts; channels; guides and support content.
- Zeroing adjusts **available** value through balancing journal entries and retained grant
  adjustments. Keep active holds, posted history and consumption provenance. Record actor,
  target, amount, source, reason/note, timestamp and journal references; retry safely. Future
  UI requires explicit confirmation before zeroing. Never hard-delete wallet history.
- Blocking applies to every customer boundary: bot, purchase, renewal, checkout, customer
  Payment Mini App/API, wallet and other customer actions. Keep admin/internal access and
  all historical records. Customer handling is silent/neutral: no block notice, suspension
  message or reason disclosure. Unblock restores customer authorization without deletion.
- Broadcast audiences: ALL users and historical BUYERS (at least one successful purchase or
  renewal, independent of active subscription/current wallet/bot visits). Expand in bounded
  durable batches; per-recipient intents support retries, rate limits and partial failures.
  Real Telegram delivery remains a separate transport consumer; no bulk sends in requests.
- **PER-ADMIN ACCOUNTING/P&L DASHBOARDS WERE DROPPED AND MUST NOT BE IMPLEMENTED.** No
  admin salesperson attribution, per-admin sales dashboards or commission accounting.

### Required channels, guides and future customer UI
- Support multiple required Telegram channels from the start, configured without deployment:
  chat ID, join URL, public title, ordering, enabled/disabled and archived/removed entries.
  When enabled, /start with unmet memberships shows a gate instead of the normal menu:
  «برای اطلاع از اخبار و تخفیف‌ها ابتدا عضو کانال شوید», join buttons and «عضو شدم».
- Recheck membership server-side; button click is never proof. Approval is not permanent.
  Check /start, explicit recheck, before purchase and renewal. A short bounded cache avoids
  per-button API calls; configuration changes invalidate checks. Leaving gates the next
  checkpoint. The bot must have Telegram permissions needed for reliable checks.
- API failure, invalid channel or lost bot permission fails closed and creates a deduplicated
  admin operational intent without user spam. Never hold database locks during Telegram calls.
- Main menu must include **آموزش اتصال و دانلود برنامه** and **ارتباط با پشتیبانی**.
  Admin-editable Android/iPhone(iOS)/Windows/macOS guides hold recommended app/download link,
  alternatives, connection/import instructions, optional import template, order and enablement.
  Editable direction: Android v2rayNG/HAPP, iOS Streisand/HAPP, Windows NetMod, macOS HAPP or
  configured options; avoid Hiddify as default. Do not freeze an app list into the schema.
- Payment support remains available during active/expired checkout, late window, pending
  manual review, rejected/problem states and after the late window. Preserve §4.2 opaque
  handoff, verified Telegram identity/attempt ownership and server-side sensitive context.
  Payment Mini App hands off to bot support; it gets no separate support dashboard.
- Hard later-UI requirements: supported **colored Telegram buttons**, **premium/custom emoji
  on buttons**, polished iconography, distinctive menus, restrained hierarchy, obvious primary
  actions, predictable Back navigation, minimal clicks/confirmations and clean Persian RTL.
  Do not replace this with generic plain keyboards for convenience. Native colors are limited
  by Telegram capabilities, never arbitrary HEX; owned web surfaces retain London Blue
  #164B69/#367FA7/#D7E9F4/#F5F9FC. Final UI polish is deferred, these requirements are not.
  *(The web-surface palette clause is superseded by §1.2, 2026-11-01.)*

## 12. Phase 3-D.3 gift decisions (2026-10-03)

Exact verified numeric Telegram ID or case-insensitive username (optional @) identifies
an active non-self, unblocked recipient; unavailable/stale/ambiguous matches fail generically.
A server-owned preview and immutable confirmed identity snapshot precede the order. No
recipient acceptance, custom message or bulk gifting. Sender verified identity is displayed.
Beneficiary owns/manages the service; purchaser sees only safe gift/order financial history,
never recipient configuration, QR, provider identity or private usage. Recipient sees no
purchaser financial details. Purchaser must pass customer/channel gates; recipient channel
membership is not required at receipt, but normal gates apply on later entry.

Gifts use purchaser CASH, bank or cash plus bank only. COMBINED contributes zero promotional
credit; BONUS is rejected. Self-purchase promotional behavior is preserved. Purchaser price,
discount allowances, paid-buyer history and direct referral relationship govern the order;
recipient privileges/history/referrer cannot change them. Only purchaser requests/receives
financial refunds under D.2 source, time/traffic, uplift, discount and referral rules.
Recipient voluntary deletion forfeits purchaser ordinary refund rights; both must be warned
in future UI. Non-delivery corrections and permanent fulfillment fences remain in force.

*(Gift renewal was removed by §6.6; this paragraph is history.)* Gift renewal required the current valid recipient link, ownership confirmation and any
currently available compatible regular plan. Old/rotated/deleted links cannot identify a
target. No authoritative raw-link registry exists yet: D.3 implements only the trusted
`VerifiedGiftRenewalTarget` and current-version validation boundary. Actual raw-link resolution
and live provider fulfillment belong to 3-E. Renewal carries unused traffic and replaces time;
refund restores the exact prior entitlement. Blocked beneficiaries cannot receive stale
fulfillment; paid financial history remains visible for non-delivery/manual refund handling.

Implementation details and validation: `docs/archive/PHASE3D3.md`. Final UI, D.4 and TestOffers are
not part of this phase. These locked gift decisions supersede earlier generic funding text.

## 13. Phase 3-D.4 approved renewal, stock and warning contract

Every normal paid sales version MUST contain positive `traffic_bytes` AND `duration_days`.
Purchase, gift, renewal and refund history retains frozen version, traffic, duration,
price and financial-policy evidence. Phase 3-E must map those exact entitlements to the
verified PasarGuard traffic/time fields; provider defaults never replace FlexVPN terms.

Per-service `desired_enabled` defaults false and is separate from ACTIVE, WAITING_BALANCE,
WAITING_TOPUP_CONFIRMATION, PLAN_UNAVAILABLE, SOLD_OUT, ADMIN_PAUSED,
SERVICE_UNAVAILABLE and DISABLED_BY_USER operational states. Paid active entitlement,
owner/block eligibility, restrictions, current confirmed SubscriptionTerm and unresolved
operations fence charging. Trial/TestOffer, deleted, final-refunded and invalid services
cannot auto-renew. D.4 creates financial acceptance and durable fulfillment intent, never
claims a live provider renewal has succeeded.

Independent triggers default to remaining time **<86,400 seconds** OR remaining traffic
**<1,000,000,000 decimal bytes**. Thresholds and enable flags are typed/versioned Admin
configuration. Stale/invalid traffic never fires; authoritative expiry may independently
fire. Same stable Product as the latest confirmed successful entitlement, current selectable
ProductVersion and current price govern each new order. Price changes require no additional
confirmation. Unavailable category/product/version means no debit, one notification, and
manual selection of a new plan. New successful manual entitlement supplies the next plan.

Funding is eligible promotional credit first, cash second, complete coverage only. No bank
attempt, SMS, receipt, manual payment review or manual discount is initiated by auto-renew.
Insufficiency preserves desire, makes no partial debit and sends one **شارژ حساب** intent.
Once funds suffice, one **موجودی حساب کافی است. آیا می‌خواهید سرویس با همان پلن قبلی تمدید
شود؟** confirmation offers **تمدید با پلن قبلی**. Authenticated owner/cycle/request checks
and revalidation of current price, funds, stock and service precede acceptance. Declining
preserves desire and ends recovery for that cycle without a prompt loop. Manual financial
acceptance fences the old automatic attempt; later confirmed term resets future evaluation.
PostgreSQL cycle claims prevent a second accepted renewal charge for the same cycle.
Final refund may release the financial claim for a distinct legitimate manual renewal.

Usage warnings default **80% / 90%**, independently enabled and editable in a bounded list.
Compute `(confirmed resulting entitlement - remaining) / resulting entitlement`, including
carryover. Send only the highest crossed threshold; time warnings independently default
**24h / 6h**, sending only the most urgent crossed threshold. Both operate with auto-renew
OFF. Durable per-term history and monotonic urgency prevent duplicate/lower-priority warning
spam, including configuration changes. New confirmed terms start fresh histories.

Inventory belongs to stable Product, defaults unlimited, and survives version publication.
Finite new purchases and new gifts reserve one unit during funding, consume at settlement,
and release on cancellation/payment expiry or rejected/cash-credit payment resolution.
Renewal counting defaults OFF independently per
plan; ON counts ordinary/gift/automatic renewal. Sold out blocks counted sales before money
loss; non-counted renewals remain allowed. Safe audited restock or disabling the limit
reopens sales, keeps valid reservations and retains append-only history. Stock restoration
alone requires no confirmation, but a fresh current trigger must still authorize charging;
a preceding insufficient-balance recovery still requires confirmation.
Late/manual acceptance must reacquire released stock or remain unresolved for safe manual
financial handling. Successful financial refunds do not automatically replenish stock.

Global engine pause, per-service Admin pause and global user-bot availability gate charging
without erasing desire. Background work uses bounded batches and PostgreSQL locks; no
Telegram/provider/HTTP calls occur under financial locks. Interactive membership checks
remain required; background renewal does not perform inline network membership checks.
Admin settings, operational counts/details and stock management use sessions, granular RBAC,
CSRF, safe transactions and retained audit. Final Admin/Bot UI and transports are deferred.

Permanent deferrals remain explicit: native Telegram support tickets with text/photo/media/
files, full message history, Admin assignment/reply, open/closed status, safe attachments and
notifications; broadcast ALL/historical BUYERS with clean send/copy and true original-message
forward where Telegram permits (text/media/files); generic TestOffer/ProvisioningProfile/
TestGrant real provisioning and per-offer grants/resets in 3-E. No raw-link resolver, real
PasarGuard mutation, final provisioning worker, payment UI redesign, backups or deployment
is part of D.4. Evidence and limitations: `docs/archive/PHASE3D4.md`.

## 14. Phase 3-E.1 owner-approved product contract (2026-10-04)

This section supersedes conflicting older planned wording. Backend E.1 scope is recorded in
`docs/archive/PHASE3E1.md`; final Bot/Admin interfaces and provider mutations remain deferred.

### My Services and renewal

The service screen includes personal/display-name change, provider-supported reset/rotation
of the access link, QR, remaining traffic, Jalali/Persian expiry display and Renew.
**Separate add-traffic purchase: CANCELLED. Separate add-days purchase: CANCELLED.**
Renewal is the only purchased extension path and uses ordinary sales plans. It carries
unused traffic forward, never carries remaining days forward, and replaces validity with
new plan duration from the renewal effective time.

Native Telegram path: My Services → Service → Renew → duration category → plans for that
duration. Examples: «یک ماهه», «دو ماهه», then «۳۰ گیگ یک ماهه — price» or
«نامحدود یک ماهه — price». All customer-facing category/plan names are Admin-editable.
A display name such as «نامحدود یک ماهه» may represent a finite internal fair-use entitlement
such as 300 decimal GB; that value need not appear in customer display. Frozen real integer
bytes remain authoritative for provisioning, usage enforcement, cost/accounting and lifecycle.
Never infer unlimited traffic or inventory from a display name.

### Authorized Admin-created services

Future flow: enter Telegram numeric ID → resolve verified FlexVPN user → confirm identity →
choose normal sales plan → choose generic provisioning profile → confirm → normal service/
provisioning pipeline. Require RBAC and retained actor/time/reason audit; no secret backdoor.
A finite plan consumes ONE inventory unit (100 → 99); unlimited inventory has no unit
count to decrement. Inventory policy, independently of any «نامحدود» display label, controls
this behavior. Actual provider creation and this flow's integration belong to E.2 or later UI.

### Global payment mode

Card-to-card mode is GLOBAL: SMS_ASSISTED or MANUAL_REVIEW. No per-card modes.
MANUAL_REVIEW requires human review for every receipt and prohibits SMS automatic settlement
or matcher financial side effects. Retain device/account/phone mappings; do not unmap or
delete the phone. SMS ingestion may remain active as evidence. Switching back to SMS_ASSISTED
reuses existing mappings without phone reconfiguration. Existing financial/idempotency and
ambiguous-evidence safeguards continue to apply. *(Manual decisions, the receipt notice and the
role of SMS in MANUAL_REVIEW: §4.5; one-tap decisions in both modes and mode switches: §4.6,
2026-11-01.)*

### Ticket context, lifecycle templates and navigation

Future ticket detail gives direct Admin access to user profile, services, orders, wallet,
active/blocked status, reply, assignment and close/reopen. Admin need not leave the ticket
and search for the customer. Preserve text/photo/media/files, full history, safe attachments
and notifications. E.1 implements no final support-ticket UI.

Preserve Admin-editable Telegram templates for service expired, traffic exhausted,
TestOffer expired/removed, renewal succeeded and subscription link replaced. Safe variables
may include user name, service label, plan display name, expiry and remaining traffic.
Success notifications require confirmed delivery/lifecycle evidence, not merely a queued
provider operation. Final Telegram transport remains Phase 4.

Every interactive multi-step Telegram flow provides logical Back; longer flows also provide
Main menu. Back from plans returns to duration selection, not root. Retain existing semantic
emoji, supported native button styles, Persian RTL and uncluttered messages.

### TestOffer foundation and provider boundary

E.1 implements generic ProvisioningProfile/TestOffer/version/TestGrant, each verified customer's
once-per-offer default allowance, audited selected/all-offer resets with retained history,
and mandatory active/unblocked customer plus required-channel gates. No finite number of
infrastructure categories is baked into the model. Claims record immutable entitlements and
future fulfillment intent; they do not deliver a VPN or start validity. Legacy TrialPolicy/
TrialGrant data is retained separately, with no invented TestOffer migration.

The exact target is PasarGuard **Panel v5.4.1**, official commit
`b56ffe369f542152c52c69733205baeaf3f6e4cd`. Verified source/read semantics and unresolved
E.2 prerequisites are in `docs/PASARGUARD_CONTRACT.md`. Only verified reads are implemented.
Real mutations, actual TestOffer provisioning and final first-use activation remain E.2.

### Phase 3-E.2 approved implementation decisions

Canonical service-term duration is seconds. Admin subscription terms expose
`duration_seconds` and retain `duration_days` only as an exact whole-day compatibility
value, otherwise null. Commercial/customer plans and their inputs remain day-based;
hourly terms are technical tests only.

Disable/re-enable preserves provider quota and expiry. Exhausted-service re-enable is
blocked. Moving an activated service back to On Hold is permitted only in the controlled
E.2 test harness, never as an Admin/customer pause feature. First qualifying observed
traffic time is observed activation evidence, not an exact session-start timestamp.
Activation uses provider-confirmed expiry unchanged. Missing reliable provider expiry
requires owner clarification before any fallback calculation.

Manual Admin service acceptance reserves one finite inventory unit. Verified provider
success consumes it, definitive failure releases it, and uncertain outcomes retain it
until reconciliation. Unlimited inventory does not decrement. Manual services create no
wallet debit or hold. Existing identity, authorization and immutable-history rules apply.

E.2 is API-only: fetched Group/profile selector UI and browser sign-in are deferred.
Ordinary paid purchase/renewal provider dispatch also remains deferred; preserve existing
financial/domain behavior and verify the adapter terms-update contract. Controlled live
work is limited to positively owned accounts on the approved panel and active Test Group.
Executed evidence and remaining live gates are recorded in `docs/archive/PHASE3E2.md`.
