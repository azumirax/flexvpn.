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
| Order status (#50B) | one message per order and recipient: payment accepted → follow-up → final result (`payment_confirmed`, `fulfillment_delayed`, `service_ready`, `renewal_succeeded`, `gift_purchaser`, `gift_recipient`), edited in place (`order_status_notices`) | 3 h after the confirmed final success; never while it shows payment accepted or a follow-up |
| KEEP | payment confirmed, cash credited, top-up, transfer, refund, referral, support reply/closed, usage and time warnings, exhaustion and expiry, renewal and auto-renew results and prompts, gift purchaser/recipient, link rotation failed, fulfillment delayed; receipts, tickets, broadcasts; every Admin action-required or problem notice (`payment.review_required`, `payment.amounts_exhausted`, `payment.no_sms_route`, `payment.unresolved_credit`, `sms.device_unhealthy`, `sms.parser_suspended`, `provider.fulfillment_delayed`, `provider.fulfillment_manual_review`, `provider.reenable_manual_review`, `provider.presale_unavailable`, `membership.operational_error`), phone connectivity notices | never |
- Every handler is listed in [P5_PART2_CALLBACK_MATRIX.md](P5_PART2_CALLBACK_MATRIX.md).

## Layout and Persian RTL (U07)

A screen is a short list of semantic blocks rendered to classic Bot API HTML:

| Block | Classic HTML |
| --- | --- |
| Title | semantic emoji + bold heading, then a `━━━━` rule |
| Section | emoji + bold sub-heading |
| Fields | one `<blockquote>` of `label: <b>value</b>` rows |
| Quote | `<blockquote>` or `<blockquote expandable>` for long Admin notes |
| Note | italic hint line |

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
| primary | major sections and next steps: Home menu, buy, categories, plans, renew, pay, open payment page, connection link, copy link, payment sources, admin quick menu |
| success | confirming an allowed action: create order, confirm top-up, accept gift recipient, rename, «عضو شدم», free test, close ticket, turn auto-renew on, accept review |
| danger | destructive or irreversible: delete service, rotate link, revoke code, cancel top-up, turn auto-renew off, reject payment, delete QR |
| neutral | Back, Home, cancel, «فعلاً نه», pagers, refresh, history, secondary tools |

A wallet-to-wallet transfer confirmation is `primary`, not green: money leaves for another
account irreversibly. Callback data, URLs, permissions and copy behaviour are unchanged.

Static audit of every `button(...)` in `telegram_bot/routers` (navigation rows excluded):

| | Buttons | primary | success | danger | state-dependent | neutral | semantic icon |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| main `fee6f57` | 198 | 23 | 15 | 6 | 6 | 148 | 10 |
| P2 | 203 | 74 | 19 | 8 | 9 | 93 | 111 |

## Membership popup (U05)

A button pressed by a customer who has not joined every required channel gets Telegram's native
alert («برای استفاده از این بخش ابتدا در کانال‌های الزامی عضو شوید.») through
`answerCallbackQuery(show_alert=true)`, then the join screen with one link button per channel
and «عضو شدم». The callback is not acknowledged before the membership decision. A failed
recheck explains itself with its own popup. `/start` and typed messages cannot show a popup,
so they get the join screen only. Cache rules are unchanged: navigation may reuse a verified
check inside the Admin window; entry, recheck, purchase, renewal and mutations check freshly and
fail closed.

## Classic HTML by default, Rich Messages on request (U11)

Every customer starts in classic HTML. `/rich` or «نمایش پیشرفته (Rich)» on the account screen
opts in; `/classic` or «نمایش عادی» opts out. The preference is stored per customer
(`telegram_presentation_preferences`, migration `0025`) and cached in the bot process.

- Rich screens: account, wallet, referrals, guide list (without a banner) and guide details.
  Purchase, payment, service, membership and admin screens always stay classic.
- Rich content is built from the same screen blocks with `sendRichMessage` /
  `editMessageText(rich_message=…)`: headings, divider, a two-column table for fields,
  quotations, expandable quotations and custom emoji, with `is_rtl=true`. Only the form being
  sent is built.
- If Telegram rejects a Rich request, the same screen is shown in classic HTML and Rich is not
  retried for that chat for an hour; an unknown method disables Rich for the process. `/rich`
  that is rejected keeps the customer in classic mode and says so.
- Telegram does not tell a bot which client version a customer uses, and an accepted request
  does not prove an old client displays it. `/classic` is a plain command and always works.

## Images (U10)

Built-in vector stroke face with clear Latin digits (the zero is a full oval), glyph masks
cached per size, static layers drawn once. Home: wallet right, active services centre, invited
users left. Cache keys include every value and the design version (`DASHBOARD_VERSION`,
`CARD_VERSION`); the service card is now also cached by Telegram file ID.

| Home, new account | Home, typical | Home, large values |
| --- | --- | --- |
| ![Empty dashboard](assets/telegram/dashboard-empty.png) | ![Typical dashboard](assets/telegram/dashboard-typical.png) | ![Large values](assets/telegram/dashboard-large.png) |

| Service card, active | Low traffic and time | Not yet known |
| --- | --- | --- |
| ![Active service](assets/telegram/service-card-active.png) | ![Low values](assets/telegram/service-card-low.png) | ![Unknown values](assets/telegram/service-card-unknown.png) |

## Screen coverage

| Area | Premium emoji (title / fields / buttons) | Layout | Coloured actions | Rich |
| --- | --- | --- | --- | --- |
| Home caption and menu | yes / yes / yes | title, field quote | all customer entries | photo, classic |
| Account | yes / yes / yes | three sections | services, wallet | yes |
| Services list, detail, link, QR, guide, history | yes / yes / yes | title, fields, usage bar, notes | renew, link, copy, delete, rotate | classic |
| Store, categories, plans, confirmation, order | yes / yes / yes | title, fields, notes | plans, confirm, pay | classic |
| Funding choice, card payment, status, late receipt | yes / yes / yes | fields, quotes | sources, open payment, pay | classic |
| Renewal, auto-renew, gift code | yes / yes / yes | sections | durations, plans, confirm, on/off | classic |
| Wallet, history, top-up, transfers | yes / yes / yes | fields, quote per transaction | top-up, presets, pay, cancel | wallet only |
| Free test | yes / yes / yes | section per offer | offers | classic |
| Referrals | yes / yes / yes | fields, copyable link | copy, share | yes |
| Guides | yes / yes / yes | numbered quote, expandable notes | platforms, downloads | yes |
| Support, tickets | yes / yes / yes | quote per message | new, reply, close, reopen | classic |
| Membership, maintenance | yes / – / yes | title, note | join links, «عضو شدم» | classic |
| Notifications | mapped emoji / – / buttons | Admin text | primary actions | classic |
| Admin quick operations, tickets, broadcasts, emoji | admin icon heading / existing / existing | existing cards | menu, open, approve/reject | classic |

## Not verified here

Real Telegram clients (Android, iOS, Desktop, Web) were not available in the development
sandbox, and core.telegram.org could not be reached from it; the Bot API contracts were taken
from aiogram 3.31's generated Bot API 10.3 schema. Owner visual acceptance on real devices,
Premium emoji with the owner's account and Rich rendering on current and old clients remain
open (P3 checklist).
