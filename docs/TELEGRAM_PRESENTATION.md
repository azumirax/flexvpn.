# Native Telegram presentation (P2)

How the customer bot `@FlexVP_Bot` and the native admin quick operations look and move
between screens. Product rules stay in [FLEXVPN_SPEC.md](../FLEXVPN_SPEC.md); the roadmap and
evidence are in [QUALITY_PERFORMANCE_PHASE_PLAN.md](QUALITY_PERFORMANCE_PHASE_PLAN.md) §6.

Code: `backend/src/flexvpn/telegram_bot/presentation.py` (layout, emoji, Rich),
`ui.py` (transitions, buttons, callback answers), `dashboard.py` (images),
`preferences.py` (classic/Rich mode).

## Screen transitions (U04)

| From → to | Telegram operation |
| --- | --- |
| Text → text | `editMessageText` in place |
| Text or photo → photo (Home, banner) | `editMessageMedia` in place (Bot API 10.3 accepts a text message too) |
| Photo → text | send the text screen, then retire the photo in the background |
| Edit impossible (deleted, too old) | send the new screen, retire the old one |

*Retire* means delete; when Telegram no longer allows deletion the old message's keyboard is
removed, so no stale screen stays active. A caption edit is never used for a text screen, so the
Home dashboard image cannot remain behind Account, Wallet, Store, Services, Referrals, Guides,
Support or payment screens. Admin banners (store, guides) and QR images are separate photo
screens and keep their own images. Since P5 Part 2 the service detail is text only (P5-U08);
Home is the only dashboard graphic.

Updates of one chat run in order. A second tap on a screen that an earlier tap already
replaced is acknowledged and dropped, so a double tap never leaves two live screens. Each
callback is answered exactly once: an alert that answers first (membership, errors) wins and
the screen update's own acknowledgement becomes a no-op. When a typed message (/start, form
input) produces a new screen, the chat's previous screen keyboard is disarmed. Routers never
call `callback.answer` directly: every popup, toast and silent acknowledgement goes through
`ui.answer`, which a test enforces.

## Feedback, state and clean-up (P5 Part 2)

- A tap on a screen this process already replaced answers «این صفحه قدیمی است؛ از صفحهٔ جدید
  ادامه دهید.» Re-checks (rotation status, refresh, «مشاهدهٔ نتیجه») answer after the update
  with a short toast, or «اطلاعات این صفحه تغییری نکرده است.» when Telegram reports an
  identical screen. A failed update leaves the callback to the error handler's alert.
- A delayed follow-up (the refresh result) edits the screen only if nothing re-rendered it
  meanwhile (`ui.screen_version`); otherwise the customer reads it with «مشاهدهٔ نتیجه».
- Typed-input steps live in Redis (`telegram_bot/fsm.py`, 6 h TTL) and survive a bot restart.
  `/cancel`, «لغو», «انصراف» or any other command ends the step; every error under typed input
  carries a Back/Home button. A message answering a lost or expired step gets the neutral
  recovery screen and is never acted on.
- Processed temporary inputs (gift code, gift recipient, service name, amounts, a typed Admin
  lookup ID, `/cancel`) are deleted in the background with `ui.discard_input`. Receipts,
  tickets, broadcast sources and forwarded customer messages are never deleted; notifications
  follow the retention table below. Telegram may refuse deletion after 48 hours; such messages
  are disarmed or left (never reported as deleted). Old QR photos are deleted when a new QR is
  sent or the link is changed.

### Message retention inventory (Stage 4B, spec §4.5 and §4.8)

Every message the bot sends is classified in `chat_retention` (`NOTICE_RETENTION`,
`CATEGORY_RETENTION`); anything not listed is KEEP. Only messages delivered after the release
are tracked; nothing older is touched. Times count from successful delivery (the order status
message: from its confirmed final state). The 48-hour limit counts from the original send.

| Class | Messages | Leaves the chat |
| --- | --- | --- |
| NOW | processed inputs (`ui.discard_input`) | at once |
| REPLACED | navigation screens; input errors and transient Admin screens under them | when a newer screen appears |
| SHORT | `service_deleted`, QR photos, input errors, transient Admin screens | 10 min (`FLEXVPN_CHAT_SHORT_RETENTION_SECONDS`) |
| STATUS | `test_ready`, `service_ready`, `service_activated`, `link_rotated`; Admin `sms.device_recovered`, `provider.fulfillment_resolved`, `provider.presale_resolved` | 3 h (`FLEXVPN_CHAT_STATUS_RETENTION_SECONDS`) |
| REJECTION | `payment_rejected` (delivery stays mandatory; reason in history and on the payment page) | 1 h (`FLEXVPN_CHAT_REJECTION_RETENTION_SECONDS`) |
| Referral notices (Stage 5.5) | one message per referrer and kind (`referral_joined`, `referral_earned`), edited for 60 minutes (`referral_notices`) | never (KEEP) |
| Order status (#50B) | one message per order and recipient: payment accepted → follow-up → final result (`payment_confirmed`, `fulfillment_delayed`, `service_ready`, `renewal_succeeded`, `gift_purchaser`, `gift_recipient`), edited in place (`order_status_notices`) | 3 h after the confirmed final success; never while it shows payment accepted or a follow-up |
| KEEP | payment confirmed, cash credited, top-up, transfer, refund, referral, support reply/closed, usage and time warnings, exhaustion and expiry, renewal and auto-renew results and prompts, gift purchaser/recipient, link rotation failed, fulfillment delayed; receipts, tickets, broadcasts; every Admin action-required or problem notice (`payment.review_required`, `payment.amounts_exhausted`, `payment.no_sms_route`, `payment.unresolved_credit`, `sms.device_unhealthy`, `sms.parser_suspended`, `provider.fulfillment_delayed`, `provider.fulfillment_manual_review`, `provider.reenable_manual_review`, `provider.presale_unavailable`, `membership.operational_error`), phone connectivity notices | never |
- Every handler is listed in [P5_PART2_CALLBACK_MATRIX.md](P5_PART2_CALLBACK_MATRIX.md).

## Layout and Persian RTL (U07)

A screen is a short list of semantic blocks rendered to classic Bot API HTML:

| Block | Classic HTML |
| --- | --- |
| Title | semantic emoji + bold heading, then a blank line |
| Section | blank line, then emoji + bold sub-heading |
| Rule | a blank line only (semantic break) |
| Fields | one `<blockquote>` of `label: <b>value</b>` rows |
| Quote | `<blockquote>` or `<blockquote expandable>` for long Admin notes |
| Note | italic hint line |

- Stage 5.5 (Issue #86) supersedes the earlier mandatory title rule: no screen, Rich or
  classic, draws separator lines (`━━━━`, `────` or similar) or another artificial pattern in
  their place; structure comes from headings, blank lines, field quotes and quotations.
- Every Persian line starts with RLM, so a line beginning with a number, `@username` or Latin
  name is still right-aligned.
- Dates and other mixed left-to-right values are wrapped in Unicode isolates (LRI…PDI) so the
  bidi algorithm cannot reorder `1405/07/22 · 14:30`. Copyable values (`<code>`, links,
  IDs) are never wrapped or modified.
- All values are HTML-escaped; Admin texts keep their `{{emoji:key}}` placeholders and edits.
- Numbers use Latin digits everywhere (text and images). Money is exact: a rial remainder is
  shown as one decimal place of toman, never rounded.
- No `dir` attribute or CSS is used: Telegram does not support them in Bot API HTML.

## Premium emoji (U08)

Semantic keys come from the Admin-managed registry (`bot_appearance.py`); P2 adds 17 keys
(migration `0025`: id, calendar, stats, link, qr, info, settings, star, notify, plan, trash,
edit, history, admin, device, auto, transfer). A process-wide snapshot is refreshed at most
every 30 s, so screens add no database queries. Custom emoji are used only when the Admin
master switch is on and the key has a mapping; otherwise the Unicode fallback is shown. A
button with a Premium icon never repeats the fallback in its label. Only an emoji-specific
rejection (custom emoji, sticker document, button icon, entity text or Premium errors) makes
the same message go out once more with Unicode fallbacks, including the fallback emoji in
front of each button label that lost its icon, and pauses custom emoji for 10 minutes. Any
other Telegram error is handled as before: no retry and no Premium pause. Notifications
(plain Admin text) get Premium emoji only where a mapped fallback appears; everything else
stays escaped. They fall back to plain text after an emoji or HTML-parsing rejection only.

## Button colours (U09)

Only the official styles are used: `primary` (blue), `success` (green), `danger` (red),
or neutral.

| Style | Used for |
| --- | --- |
| primary | the one main action of a screen: «خرید سرویس» on Home, the connection link of a usable service, renewal (or «خرید پلن جدید» for a legacy service) when it expired or ran out of traffic, card-to-card payment, open payment page, copy link, top-up |
| success | confirming an allowed action: create order, confirm top-up, accept gift recipient, rename, «عضو شدم», «تست رایگان» on Home and its offers, «نمایش درست است», close ticket, turn auto-renew on, accept review |
| danger | destructive or irreversible: delete service, rotate link, revoke code, cancel top-up, turn auto-renew off, reject payment, delete QR |
| neutral | Back, Home, cancel, «فعلاً نه», pagers, refresh, history, «امکانات بیشتر» and its entries, lists of equal choices (categories, plans, renewal durations, top-up presets, guides, services), secondary tools |

Stage 5.5 (Issue #86): Home has exactly one primary and one success button; everything else
there is neutral, so not every button is blue.

A wallet-to-wallet transfer confirmation is `primary`, not green: money leaves for another
account irreversibly. Callback data, URLs, permissions and copy behaviour are unchanged.

Static audit of every `button(...)` in `telegram_bot/routers` (navigation rows excluded):

| | Buttons | primary | success | danger | state-dependent | neutral | semantic icon |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| main `fee6f57` | 198 | 23 | 15 | 6 | 6 | 148 | 10 |
| P2 | 203 | 74 | 19 | 8 | 9 | 93 | 111 |

## Home and «امکانات بیشتر» (Stage 5.5, Issue #86)

Home keeps the dashboard image (wallet right, active services centre, referrals left) and five
rows, top to bottom: «خرید سرویس» (full width, primary, `menu:buy`); «سرویس‌ها | کیف پول»;
«تست رایگان» (full width, success, `menu:test`, always shown); «سفارش‌ها | پشتیبانی»;
«امکانات بیشتر» (full width, `menu:more`). Two-column labels stay within 12 characters for a
narrow iPhone.

- «تست رایگان» is visible even when no TestOffer is available. Its screen lists available
  offers, or says the customer already received a test or that none is active now, with
  «خرید سرویس»; claiming still re-checks the TestOffer policy under the pipeline lock.
- «امکانات بیشتر» holds «حساب کاربری», «زیرمجموعه‌ها», «آموزش اتصال», «شارژ سریع کیف پول»
  (when top-up is enabled) and, for authorized users only, «پنل مدیریت» / «مدیریت ایموجی‌ها» and
  «وب‌اپ مدیریت»; every admin screen still re-authorizes on the backend. Back returns Home;
  account, referrals and guides go back to «امکانات بیشتر». Top-up stays on the wallet screen,
  renewal on the service screen and gifts in the store.
- Account: the numeric Telegram ID is shown as `<code>` (Rich: a code run in its own
  paragraph, outside the table) and as one native `copy_text` button whose label and clipboard
  value are the exact digits (owner clarification 2026-11-08). The old «کپی شناسه عددی» button is
  gone; `account:copy` on an older keyboard still answers with the ID.
- Services: the list is neutral with the state in each label; the detail puts the connection
  link and QR, renewal (never for a legacy service: «خرید پلن جدید» instead, Issue #78) and
  refresh first, and «تنظیمات سرویس» (`svc-set:`) holds rename, link change, history, auto-renew
  (legacy: only while still on, to switch it off), renewal gift code (not for legacy) and
  deletion. Those actions go back to «تنظیمات سرویس».
- Old keyboards keep working: every earlier callback is still registered
  ([P5_PART2_CALLBACK_MATRIX.md](P5_PART2_CALLBACK_MATRIX.md)).

### Synthetic previews (Stage 5.5)

Generated from the real handlers with synthetic data by `backend/tests/stage55_previews.py`
(`cd backend && uv run python tests/stage55_previews.py ../docs/assets/telegram/stage55`). They
approximate Telegram's chat bubble, keyboard and official button styles; they are **not**
screenshots of a Telegram client, and fonts, spacing and Rich rendering on real devices remain
unverified. Widths: 375 px, plus 320 and 414 px for Home, the admin «امکانات بیشتر» and an active
service.

| Home, 320 px | «امکانات بیشتر» (admin), 320 px | Account, Rich |
| --- | --- | --- |
| ![Home](assets/telegram/stage55/home-320.png) | ![More, admin](assets/telegram/stage55/more-admin-320.png) | ![Account, Rich](assets/telegram/stage55/account-rich.png) |

| Legacy service, expired | Checkout with low balance | Rich first-login preview |
| --- | --- | --- |
| ![Legacy service](assets/telegram/stage55/service-legacy-expired.png) | ![Checkout](assets/telegram/stage55/checkout-low-balance.png) | ![Rich preview](assets/telegram/stage55/rich-preview.png) |

Also in `assets/telegram/stage55/`: Home and an active service at 375/414 px, customer «امکانات
بیشتر», classic account, free test (available, already used, none active), services (empty,
list), service (active classic/Rich, expired, out of traffic), service settings, checkout without
balance, wallet, order history, invite notices (first, edited), commission notices (first,
edited), and an expired-session error.

## Membership popup (U05)

A button pressed by a customer who has not joined every required channel gets Telegram's native
alert («برای استفاده از این بخش ابتدا در کانال‌های الزامی عضو شوید.») through
`answerCallbackQuery(show_alert=true)`, then the join screen with one link button per channel
and «عضو شدم». The callback is not acknowledged before the membership decision. A failed
recheck explains itself with its own popup. `/start` and typed messages cannot show a popup,
so they get the join screen only. Cache rules are unchanged: navigation may reuse a verified
check inside the Admin window; entry, recheck, purchase, renewal and mutations check freshly and
fail closed.

## Classic and Rich Messages (U11, Stage 5.5)

Existing customers keep their stored mode; without a stored row a customer is classic.
`/rich` or «نمایش پیشرفته (Rich)» on the account screen opts in; `/classic` or «نمایش کلاسیک»
opts out, at any time. The preference is stored per customer
(`telegram_presentation_preferences`, migrations `0025`, `0043`) and cached in the bot process.

- Stage 5.5 Rich default for new customers (Issue #86), behind the rollout switch
  `FLEXVPN_TELEGRAM_RICH_DEFAULT_NEW_CUSTOMERS` (default `true` since Issue #95): after a genuinely new
  customer's first successful onboarding (membership gate passed, no stored preference), the
  bot stores Rich mode and claims the one-time preview in one atomic insert, shows Home, sends
  one real Rich sample (heading, table, text, quotation) and then a separate ordinary classic
  message «آیا پیام نمونهٔ بالا درست نمایش داده می‌شود؟» with «نمایش درست است» (`richpv:ok`)
  and «بازگشت به حالت کلاسیک» (`richpv:classic`). The classic message works even when the
  sample does not render. The decision is stored (`confirmed` / `classic`), the sample is
  deleted only after it, and the question message becomes Home. If Telegram rejects the sample,
  classic is stored at once (`rejected`) and no question is sent. The claim is durable, so a
  repeated /start, a crash or another device never shows the preview again.
- Rollout gate: keep the switch off until Rich rendering is checked on real iOS, Android and
  Desktop clients (including older versions); classic then remains the temporary default
  without changing the decision.
- Rich screens: account, wallet and its transaction history, referrals, guide list (without a
  banner) and guide details; Stage 5.5 adds the services list, service detail, service history
  and the order/payment history list. Purchase, checkout, payment, order and payment details,
  confirmations, membership and admin screens always stay classic.
- Rich content is built from the same screen blocks with `sendRichMessage` /
  `editMessageText(rich_message=…)`: headings, a two-column table for fields, quotations,
  expandable quotations and custom emoji, with `is_rtl=true`; no automatic divider. Only the
  form being sent is built.
- If Telegram rejects a Rich request, the same screen is shown in classic HTML and Rich is not
  retried for that chat for an hour; an unknown method disables Rich for the process. `/rich`
  that is rejected keeps the customer in classic mode and says so.
- Telegram does not tell a bot which client version a customer uses, and an accepted request
  does not prove an old client displays it. `/classic` is a plain command and always works.

## Images (U10)

Home (spec §1.5, owner-approved 2026-11-10): the approved reference
`assets/telegram/dashboard-reference-20261110.png` reproduced by
`backend/src/flexvpn/telegram_bot/dashboard.py` at 1280×720, text about 6% larger. Wallet
right, active services centre (the focal red panel), referrals left; the brand is the title
(«داشبورد» without a showable brand). Persian labels are drawn with the bundled Vazirmatn UI
(OFL) shaped by HarfBuzz and rasterized by Pillow; every digit is Latin. The value-independent
layer is drawn once per title; cache keys include every value, the brand and
`DASHBOARD_VERSION` (3). The lower strip and the two card rows say where usage and renewal
details live: the image reads only wallet, active services and referrals. Samples below are
real renderer output with synthetic values.

| Home, no brand, new account | Home, Persian brand, typical | Home, Latin brand, large values |
| --- | --- | --- |
| ![Empty dashboard](assets/telegram/dashboard-empty.png) | ![Typical dashboard](assets/telegram/dashboard-typical.png) | ![Large values](assets/telegram/dashboard-large.png) |

The service cards below are historical (the per-service image was removed in P5 Part 2).

| Service card, active | Low traffic and time | Not yet known |
| --- | --- | --- |
| ![Active service](assets/telegram/service-card-active.png) | ![Low values](assets/telegram/service-card-low.png) | ![Unknown values](assets/telegram/service-card-unknown.png) |

## Success reactions (Issue #98)

Five confirmed successes get Telegram's own message reaction via `setMessageReaction` with
`is_big=True` (big animation), through one helper: `telegram_bot/reactions.py`. No extra message,
sticker, toast, button change or text emoji is used instead, and nothing else reacts (no
navigation, interim payment, error, deletion or other notice).

| Event | Reaction | Target message | Trigger |
| --- | --- | --- | --- |
| Free test received | ❤ | `test_ready` notice | provider confirmed the new trial (`customer.test_ready`, once per subscription) |
| Service ready | 🎉 | order status message (`service_ready`), or the Admin-granted `service_ready` notice | provider confirmed the service (`customer.service_ready`, `customer.manual_ready`) |
| Purchase paid | ❤ | order status message (`payment_confirmed`) | wallet or bank settlement of a new purchase (`customer.order_paid`); never at order creation, checkout or a pending card payment; not renewals or gifts |
| Referral reward | ❤ | referral commission window message (`referral_earned`) | commission actually credited (`referral.earned`); never joins or link visits |
| Support ticket | 👍 | the customer's own message that opened the ticket | `create_ticket` stored it (`routers/support.ticket_message`); never replies, limits or rejected input |

- Mapping: `notifications.SUCCESS_REACTIONS` for outbox notices; the support router for tickets.
- Outbox notices react in `telegram_delivery.deliver` only after the delivery row is committed as
  `sent`. The ledger sends each intent once per recipient, so redeliveries, retries and
  `superseded`/`uncertain` rows never react again. An edited status message reacts on the same
  message; a deleted one reacts on its one replacement. During a flood wait the reaction is
  skipped.
- Telegram keeps one bot reaction per message: a purchase's status message shows ❤ when paid
  and then 🎉 when ready (the 🎉 replaces the ❤). A second commission within one referral window
  edits the same message and attempts ❤ again (a new reward).
- Best effort: one attempt, a 5-second limit, no retry. Every refusal (deleted message, a
  message Telegram does not allow the bot to react to, blocked bot, flood, network) is swallowed
  and logged without message content. Repeats of one event in a process are skipped. The ticket,
  payment, delivery status, retention and cleanup never depend on it. Ticket reactions run in the
  background after the ticket is stored.

**Telegram limits (not live-verified).** The Bot API (aiogram 3.31 schema) states only that
service messages of some types cannot be reacted to, bots cannot use paid reactions and a
non-Premium bot sets at most one reaction per message. It does not say whether a bot may react
to its own outgoing messages in a private chat. Four of the five targets are bot-authored
notices; the ticket 👍 is on the customer's own message. Telegram was unreachable from the
development sandbox, so this is unverified: if Telegram refuses reactions on bot messages, those
four are skipped and logged at info level («Telegram reaction skipped (rejected): …»), and the
notices still arrive. Whether and how each client (iOS, Android, Desktop) plays the big
animation for a reaction made by the other side cannot be guaranteed by the Bot API. The owner
verifies this on real clients: buy a test service, pay by wallet, open a ticket, and check each
target message and the bot log.

## Screen coverage

| Area | Premium emoji (title / fields / buttons) | Layout | Coloured actions | Rich |
| --- | --- | --- | --- | --- |
| Home caption and menu | yes / yes / yes | title, field quote | buy (primary), free test (success) | photo, classic |
| «امکانات بیشتر» | yes / – / yes | title, line | none (neutral) | classic |
| Account | yes / yes / yes | ID line, two sections | ID copy, services, wallet | yes |
| Services list, detail, history | yes / yes / yes | title, fields, usage bar, notes | state-dependent link / renew / new plan | yes |
| Service settings, link, QR, guide | yes / yes / yes | title, fields, notes | copy, delete, rotate | classic |
| Store, categories, plans, confirmation, order | yes / yes / yes | title, fields, notes | plans, confirm, pay | classic |
| Funding choice, card payment, status, late receipt | yes / yes / yes | fields, quotes | sources, open payment, pay | classic |
| Renewal, auto-renew, gift code | yes / yes / yes | sections | durations, plans, confirm, on/off | classic |
| Wallet, history, top-up, transfers | yes / yes / yes | fields, quote per transaction | top-up, pay, cancel | wallet and its history |
| Order and payment history list | yes / – / yes | numbered lines | unpaid items | yes |
| Free test | yes / yes / yes | section per offer, or the reason | offers | classic |
| Referrals | yes / yes / yes | fields, copyable link | copy, share | yes |
| Guides | yes / yes / yes | numbered quote, expandable notes | platforms, downloads | yes |
| Support, tickets | yes / yes / yes | quote per message | new, reply, close, reopen | classic |
| Membership, maintenance | yes / – / yes | title, note | join links, «عضو شدم» | classic |
| Notifications | mapped emoji / – / buttons | Admin text | primary actions | classic |
| Admin quick operations, tickets, broadcasts, emoji | admin icon heading / existing / existing | existing cards | menu, open, approve/reject | classic |

## Not verified here

Stage 5.5 (Issue #86) was also verified only with tests and synthetic data: the Home layout on a
narrow iPhone, the ID copy button, Rich service and history screens and the Rich first-login
preview have not been checked on real clients; that check is the rollout gate above.

Real Telegram clients (Android, iOS, Desktop, Web) were not available in the development
sandbox, and core.telegram.org could not be reached from it; the Bot API contracts were taken
from aiogram 3.31's generated Bot API 10.3 schema. Owner visual acceptance on real devices,
Premium emoji with the owner's account and Rich rendering on current and old clients remain
open (P3 checklist).
