# Product

<!-- impeccable:product-schema 1 -->

Product truth for the UI redesign (Issue #89). The owner approved design B «Signal» and Latin
digits on 2026-11-09 (`FLEXVPN_SPEC.md` §1.4); visual decisions live in `DESIGN.md`, which is
normative for both Mini Apps. Where this file and `FLEXVPN_SPEC.md` differ, the spec wins;
report the difference instead of following this file.

Sources: `AGENTS.md`, `FLEXVPN_SPEC.md` §1.2, §1.4, §4–§4.7, §6–§6.4, Issue #89,
`docs/archive/UI_REDESIGN_BRIEF_20261101.md`, `docs/archive/ROADMAP_20261101.md`, `docs/FLEX_OS_MASTER_PLAN.md`,
`docs/archive/ADMIN_STAGE6_CONTROLS.md`, and the code in `apps/payment` and `apps/admin`.

## Platform

web — two Next.js apps opened as Telegram Mini Apps on phones (Telegram iOS/Android WebView),
and the Admin also in a desktop browser.

## Users

- **Customer.** An Iranian VPN buyer on a phone, inside Telegram, who has just tapped the
  payment button for an order the bot created. They switch to a banking app, transfer by
  card-to-card, come back and send a receipt photo. Often on a weak network, a small or
  low-end Android screen, in either Telegram theme. The job: pay the exact amount to the right
  card before the deadline, then know the payment is recorded and what happens next.
- **Owner and admins.** A small team running sales and support. Admins open the Admin Mini App
  from Telegram on a phone many times a day (check receipts, answer users, fix a service) and
  sometimes work long sessions on a desktop browser (catalog, cards, reports, roles). What each
  admin sees and may do is set per role (RBAC). The owner's numeric Telegram ID seeds
  authorization only.

## Product Purpose

FlexVPN sells and manages VPN subscriptions through a Telegram bot. Purchases, renewals,
services, wallet, referrals, gifts, guides and support all live in **native bot messages and
buttons**. Two web surfaces exist only where the bot cannot do the job well:

| Surface | Code | Job | Success |
| --- | --- | --- | --- |
| Payment Mini App | `apps/payment` | Card-to-card payment for one existing bot-created order or top-up | The customer transfers the exact amount once, to the shown card, in time; sends a receipt; never pays twice |
| Admin Web / Mini App (Flex OS) | `apps/admin` | Complete administration | Every waiting decision is found fast and decided once, correctly, by an allowed admin, with an audit trail |

## Positioning

The payment page is a short, careful ritual around one exact number: a unique rial amount
reserved for this customer on one card for a few minutes. Correctness is the product: an
amount off by a few rials, a transfer after the deadline or a duplicate transfer creates manual
work and customer anxiety. The design earns trust by making the amount, the card and the next
step impossible to misread, not by decoration.

## Operating Context

### Payment flow (customer) — implemented behavior, presentation-only redesign

1. The bot creates the order and quote; the customer taps the payment button. The Mini App
   exchanges Telegram `initData` once for a short server session (`/api/session`), then reads
   `/api/checkout`. Reopening from the bot issues a fresh session for the same payment.
2. **Pre-payment acknowledgement (when required).** Required only while the customer has fewer
   successful payments than the configured threshold (default 2) and the configured reading
   time is above zero (default 5 s, 0–60, Admin «تنظیمات کیف پول»). The server records when the
   notice was first presented (once per attempt) and rejects `/api/acknowledge` before the time
   has passed; the receipt endpoint also refuses until acknowledged. The client countdown only
   paces the button (`remaining_seconds` from the server). A refresh, re-entry or device clock
   change cannot shorten it. Already-acknowledged or not-required customers see no notice.
3. **Payment details** (after the notice): exact amount in rial, large, with «ریال» and
   thousands separators, in Latin digits; the toman equivalent smaller below (fractional toman shown, never
   rounded); «کپی مبلغ» copies plain ASCII rial digits only; bank, recipient name, card number
   grouped 4-4-4-4 (LTR) with one-tap copy; countdown to the deadline from server time;
   «ارسال رسید واریز» (JPG/PNG only).
4. **Receipt sent:** «رسیدت با موفقیت ثبت شد» (spec §1.4, replacing §4.5's «پرداخت شما ثبت شد»), a short note that the result comes in the
   bot and that the status can be followed on the page, and «برگشت به ربات». Pending states refresh quietly
   (every 20 s while visible, and on return from the banking app). Only server state is shown.
5. **Outcomes:** accepted (also «مبلغ به کیف پولت اضافه شد» for top-ups), rejected with the
   admin's reason when given (receipt may be resent when the server allows), expired (late
   window: «واریز خارج از زمان» for one hour with manual review only, then a new payment from the
   bot), cancelled, session expired, unavailable.
6. **Deadline:** when the countdown reaches zero the page stops presenting the amount and card,
   offers no copy or normal receipt, and asks the server at once (bounded retries); the server's
   answer decides (normally expired, with the late-payment claim).
7. **Support** «مشکل در پرداخت؟ ارتباط با پشتیبانی» is reachable in every state; it hands off
   through an opaque reference to the bot's payment-support conversation.

Payment modes change copy, never the page's authority: in MANUAL_REVIEW the page never promises
automatic approval («این پرداخت دستی بررسی می‌شه…»). The backend alone decides status;
the client never marks anything paid.

### Admin flow — implemented routes and rules

- Workspaces (sidebar order): کسب‌وکار و گزارش‌ها · مرکز عملیات · مشتریان · فروش و امور مالی ·
  پشتیبانی و ارتباطات · پلن‌ها و سرویس‌ها · تنظیمات · سیستم و مدیریت (`apps/admin/lib/routes.ts`).
- **Mission Control** («مرکز عملیات», `/`) is the operational home: permission-aware counts of
  waiting work (رسیدهای در انتظار بررسی، تحویل نیازمند بررسی، بازپرداخت‌ها، پیامک‌های در صف…),
  support summary and system pulse, each linking to its queue. Counts only; the spec keeps
  pending-payment and soon-expiring *lists* off the main dashboard.
- **داشبورد کسب‌وکار** (`/business`): settled sales, net service amount, net profit, trends, top
  customers. Admin amounts are toman, converted exactly from integer rial.
- **بررسی پرداخت‌ها** (`/payments`): pending/decided tabs; each review shows amount, customer,
  bank, reasons, receipt and SMS evidence counts; detail page decides once (تأیید برای سفارش ·
  واریز به کیف پول نقدی · رد / نامرتبط, with the reasons the API requires). Bot notices offer
  one-tap «تأیید واریزی / رد واریزی / رد واریزی با دلیل» (spec §4.5–§4.6).
- Forms and tables everywhere else: cards and banks, catalog and prices, customers, services,
  orders, wallets, refunds, SMS, roles, audit, backups. Stage 6 must build every control in
  `docs/archive/ADMIN_STAGE6_CONTROLS.md`.
- Mobile shell: top bar with Back and title, bottom bar (مرکز عملیات، کارتابل، جست‌وجو، بیشتر),
  Spotlight search. Desktop: labelled sidebar. Back follows browser history and Telegram
  BackButton rules; unsaved edits and pending confirmations are protected.

## Capabilities and Constraints

**Fixed boundaries (spec §4, §6; AGENTS.md rules 10, 20):**
- The customer Mini App is payment-only. No plans list, account, wallet, service dashboard,
  multi-section menu or bottom navigation. Purchases and services stay in the native bot.
- The Admin is complete management with RBAC on every endpoint; hidden UI is never
  authorization. Every applicable record has its edit / delete / archive / restore control.
- The redesign changes presentation only. Out of scope: order, wallet, ledger, review mode,
  SMS matching, receipt ingestion, server timers, idempotency, session/`initData`, APIs and the
  acknowledgement rules above. No new financial gate.
- Brand name comes from the installation's branding setting (`brand_name`); the internal name
  «FlexVPN» never appears in customer text. Without a valid configured brand (missing, failed,
  invalid, or the backend's internal default) the payment page and its title say «پرداخت».

**Money and data display:**
- Money is integer rial. Customer page: rial primary + toman secondary. Admin: toman.
- **Latin digits `0-9` for every visible number in both Mini Apps** (owner decision,
  2026-11-09, spec §1.4): amounts, toman equivalents, card numbers, timers, times, dates,
  counts, warnings, statistics and messages. No Persian or Arabic-Indic digits, no `fa-IR`
  number formatting. Thousands separator `,`, fractional toman `.`. Copied values (amount,
  card) stay plain ASCII digits without separators or unit.
- Card numbers, IPs, IDs and copyable values are LTR islands (`dir="ltr"`/`<bdi>`) inside RTL.
- Admin screens show masked card digits only; never full card numbers, account hashes or
  private file paths.

**Pre-payment warning (Issue #89 §3, P0):**
- A mobile dialog/sheet before the amount and card are revealed; the page behind is dimmed and
  lightly blurred, with a solid dim fallback where blur is unsupported or too costly.
- The warning surface is fully opaque, high-contrast, accent used for emphasis only (no wide red
  fields). Short title, four clear points, scrolls on short screens, safe areas respected, focus
  trapped until confirmed.
- The four points are mandatory: transfer **the exact amount**; a different amount can make the
  review take longer (up to 24 hours); **send the receipt after transferring** (a receipt alone is
  not approval); **do not transfer to this card after the deadline**. Manual mode never promises
  automatic approval.
- «خوندم، متوجه شدم» stays disabled with a visible countdown, understandable to screen readers, and
  enables only after the server's remaining time reaches zero; the server accepts it only then.
  The pause gives a chance to read; it is not proof of reading.
- Must be checked: previously acknowledged, not required, session expiry, retry after error,
  weak network, no-blur fallback.

**Technical:** Next.js 16 (pinned), React, plain CSS (`globals.css`, semantic tokens; Admin
already has Light/Dark/System via `data-theme`). Telegram `themeParams`, header/background
colours, viewport and safe-area insets, `prefers-reduced-motion`. A web font, if approved, is
self-hosted, OFL-licensed and subset; no font CDN at runtime. Native bot button colours stay
within Telegram's styles.

**Decided at D3 (2026-11-09, `DESIGN.md`):** Vazirmatn UI (OFL), self-hosted, weights
400–700; the theme follows Telegram's colour scheme (system scheme outside Telegram); no animated
background on the payment page — motion is limited to the warning sheet, copy feedback and the
upload loader; customer copy is lightly colloquial, spec-fixed strings unchanged.

## Brand Commitments

- **Approved design (Issue #89, D3, 2026-11-09): variation B «Signal»** — an inverted
  graphite slab for the money, pill controls, a dot-row deadline timer, dot-matrix figures and
  glyphs, Latin digits. Definitive for both Mini Apps; details in `DESIGN.md`.
- **Approved direction (Issue #89, 2026-11-09):** Nothing-inspired Warm Minimal, an own identity,
  not a copy of Nothing and not the previous look. Base palette: Graphite `#151515`, Warm White
  `#FAF9F6`, Stone `#D6D3CE`, one limited accent `#CE4D45`; independent success/warning/error
  colours. Readable Persian face (preferably a local, licensed Vazirmatn UI) with restrained
  dot-matrix details for figures and icons only, never for Persian paragraphs.
- **Rejected:** London Blue gradients, glassmorphism, glass cards, decorative glows, crowded and
  template-looking layouts (spec §1.2).
- One visual language for both apps; density differs: the payment page is calm and spacious, the
  Admin is orderly and dense enough for long sessions.

**Voice.**
- Customer: warm, respectful, lightly colloquial Persian; precise wherever money is involved.
  «این مبلغ رو دقیق واریز کن.» «بعد از واریز، رسیدت رو همین‌جا بفرست.» «رسیدت ثبت شد.
  پرداختت الان در حال بررسیه. نتیجه رو توی ربات بهت خبر می‌دیم؛ لازم نیست دوباره واریز کنی.»
  Not bureaucratic, not over-familiar. Spec-fixed strings («رسیدت با موفقیت ثبت شد»، «برگشت به ربات»،
  «کپی مبلغ»، «مشکل در پرداخت؟ ارتباط با پشتیبانی»، «واریز خارج از زمان») change only with the
  owner's approval.
- Admin: simple, common Persian, slightly more formal (spec §6.1): «کارهای امروز»، «پرداخت‌های
  منتظر بررسی»، «بررسی رسید»، «پیام‌های کاربران». No literal translations or internal codes;
  one-sentence help for non-obvious options; errors give a practical fix; every important action
  has a clear confirmation that states its effect.

## Evidence on Hand

- Real copy and states: `apps/payment/app/page.tsx`, `apps/payment/app/amounts.ts`,
  `apps/admin/lib/routes.ts`, `apps/admin/lib/operations.ts`, `apps/admin/lib/finance.ts`.
- No real customer, card, receipt or sales data may be used in design work. Previews use
  synthetic data only and never present it as live data or as an approved capability.
- No logo or brand mark beyond the installation's `brand_name` and uploaded bank icons; there are
  no testimonials, statistics or press to show, and none may be invented.

## Product Principles

1. **One exact number, one card, one next step.** Every payment screen answers "what do I do
   now?" first; nothing competes with the amount and the card.
2. **The server decides; the screen tells the truth.** Show only server-verified state, honest
   time and honest uncertainty; never imply automatic approval or a decision not yet made.
3. **Readable before beautiful.** Persian text, figures and warnings stay legible on a 320–360 px
   phone in both themes; restraint is the style, not a reduction of information.
4. **Complete but quiet administration.** Nothing manageable is left out; the most frequent job
   is one tap from the home screen; permissions shape what appears.
5. **Change the look, never the rules.** Visual work never alters money, payment, permission or
   audit behaviour.

## Accessibility & Inclusion

WCAG 2.2 AA contrast in both themes; Persian RTL with correct bidi for numbers and LTR values;
320–1440 px; 44 px touch targets; visible focus; screen-reader names for icon buttons, the
disabled countdown button and live status changes; `prefers-reduced-motion`; no information by
colour alone (status always has text and an icon).
