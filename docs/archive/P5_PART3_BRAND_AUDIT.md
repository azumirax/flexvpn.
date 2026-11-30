# Brand audit — Issue #93: no internal project name in any visible output

Owner directive of 2026-11-10 ([spec §1.6](../../FLEXVPN_SPEC.md#16-owner-directive-2026-11-10-issue-93-no-internal-project-name-in-visible-output)).
It supersedes the P5-U14 audit of 2026-10-18 and every allow-list entry it had for visible copy:
the project's internal name, in any case, spacing, hyphenation, Unicode look-alike or Persian
spelling, appears nowhere a customer, an admin or the owner can read it. Visible copy uses the
installation's configured commercial brand, or neutral wording without one.

## The three confirmed leaks — source and fix

| # | Seen by the owner | Real source | Fix | Regression test |
| --- | --- | --- | --- | --- |
| 1 | Admin Brand page: «مثلاً «Flex»», replacement dialog naming the project | `apps/admin/app/branding/page.tsx` help, hint and `ConfirmDialog` copy (allow-listed by the old audit) | Neutral copy («نام نمایشی ربات», «نام داخلی پروژه»); a notice when no commercial brand is saved | `backend/tests/test_issue93_brand_guard.py::test_regression_admin_branding_help_never_names_the_project`, `apps/admin/tests/admin-web.mjs` (Issue #93 block), source audit |
| 2 | Telegram message "… server manager test message …" after `bot switch-bot` | `scripts/installer/flexvpn_ops/cli.py` (`bot test-message`, `bot switch-bot`) and `install.py` (installation test) literals; the old audit did not scan the server tools | Neutral `TEST_MESSAGE`, `SWITCH_TEST_MESSAGE`, `INSTALL_TEST_MESSAGE`; `telegram.send_message` (the only sender) refuses any text that names the project | `scripts/installer/tests/test_visible_text.py` (real request payloads), `test_p5_part3_brand_audit.py::test_every_server_manager_telegram_message_is_neutral` |
| 3 | Service screen «تست FlexVPN» | `service_labels.ensure_label` names a service after its plan/TestOffer (`TestOfferVersion.display_name` «تست FlexVPN») and stores it in `ServicePresentation.label`; the bot showed the stored label | New labels are built from the name without the project («تست»); stored labels, plan/offer names and descriptions are shown without it (`telegram_bot/domain.py` views); renames that spell it are refused; owner-run cleanup for stored labels | `test_issue93_brand_guard.py::test_regression_trial_service_card_never_shows_the_internal_name`, `::test_stored_legacy_labels_are_shown_clean_and_cleaned_only_on_request`, `test_issue93_bot_crawl.py::test_regression_legacy_service_card_is_clean_without_the_guard` |

## Further causes found by the audit

- **Default brand.** Without a saved brand the backend brand *was* the project name: every
  `{{brand}}`/`{brand}` text, the Home caption title, `/public/brand`, `/admin/me`, the Admin
  shell and title fallbacks. Now `branding.current_brand().name` is always display-safe
  (`brand_guard.display_brand`): the configured brand or «فروشگاه»; web clients receive `""` and
  use their approved neutral titles («پرداخت», «مدیریت», «داشبورد»).
- **Saving the name.** The Brand page, the API and the installer refused nothing; a saved brand,
  wordmark or description can no longer name the project, an older saved row is shown neutral
  and never synced to the Telegram profile, and an older bootstrap file that holds it still loads.
- **Exact-match detectors.** The Home image and payment page only refused the bare name, so
  «… Pro» or «تست …» passed; one shared detector now finds every spelling and fragment.
- **Rich mode.** Rich messages carry text as span lists (`rich_message.blocks[].text`); the
  rendered crawl found that the first guard version did not clean them. Fixed and unit-tested.
- **Error copy.** A gift-renewal error showed an English `PermissionError` that named the project;
  now neutral Persian.
- **Admin help and samples.** Server commands shown with the CLI name (provider slots, backups,
  emergency bot switch), the template sample `@…_customer`, report and backup download names,
  backup names on the Backups page, the backup bot's Telegram caption and file name.

## Layers

1. **Detector** `backend/src/flexvpn/brand_guard.py` (NFKD without marks, casefold, Cyrillic/Greek
   look-alikes, Arabic letter forms, joiners, tatweel; word mode for runtime replacement, strict
   mode for validation and audits). Same rules in `apps/admin/lib/internal-name.ts`,
   `apps/payment/app/brand-name.ts` and `scripts/installer/flexvpn_ops/visible_text.py`, all checked
   against `backend/tests/internal_name_vectors.json` (75 vectors).
2. **Sources:** bot texts (`bot_content.render`), notification templates, bot view models
   (labels, plans, categories, TestOffers), QR caption name, payment checkout title, Admin
   service lists and search, generated labels, file names.
3. **Telegram guard** `backend/src/flexvpn/telegram_bot/visible_guard.py`, installed on the bot's
   session in `bot.py`: every Bot API request of the bot process (handlers, outbox delivery,
   cleanup, profile) — texts, captions, button labels, popups, placeholders, commands, profile
   fields, Rich blocks, file names — shows the brand instead. Links, e-mail addresses,
   @usernames, HTML tags, code blocks/spans, callback data and copied values stay exact; each
   replacement is logged without content so its source can be fixed.
4. **Refusal at input:** brand fields (Admin, API, installer wizard), customer service renames,
   Telegram profile sync of an internal brand, server-tool Telegram messages.
5. **Tests:** source audit without visible-copy exemptions, rendered crawls, guard unit tests,
   regressions, legacy data, cleanup, web and installer suites (below).

## Telegram bot routes — inventory and evidence

Every registered handler (172, `backend/tests/p5_callback_matrix.py`, itself checked against the
real routers by `test_p5_callback_matrix.py`) was exercised by `test_issue93_bot_crawl.py`:

- **Valid paths:** a breadth-first crawl from `/start` presses every inline button found on every
  screen, in Classic and in Rich mode, as a customer (two services, a claimed TestOffer, two
  categories, wallet top-up and transfer on), as a paying customer (card destination, a receipt
  waiting for review) and as the owner (customer screens plus Admin quick menus, payment review,
  support and broadcast panels, emoji Admin), answering every text step; irreversible actions
  (delete, link rotation, broadcast, Admin execute, payment decision, mode switch) last. Run 1:
  unconfigured installation with the guard **off**. Run 2: legacy data (internal name stored as
  brand, in all bot texts, a notification template, plan, category, support, guide, TestOffer and
  a service label; hostile typed rename and broadcast) with the production guard **on**.
- **Errors and fallbacks:** every callback row pressed with malformed, unknown, foreign and stale
  data by a stranger; every typed answer after an expired step; unknown commands and messages
  (guard off).
- **Gates:** maintenance mode and the required-channel gate with legacy texts (guard on).

Result: no visible string (about 9,600 per crawl run, strict detector) names the project.
The table below records how each handler was reached in the run of 2026-11-10.

Summary: 172 handlers — 113 rendered by the button crawl in Classic and Rich, 13 typed steps, 6 commands, 4 by the gates and fallback tests (their only paths), 36 need a precondition the crawl fixture does not create (listed with the reason). All 172 are also pressed or typed with malformed, foreign, stale or expired input. Their static copy is covered by the source audit and their dynamic data passes the Telegram guard, whose every field type is unit-tested.

| Router | Handler | Trigger | Rendered by valid-path crawl | Errors / stale / fallback |
| --- | --- | --- | --- | --- |
| start | `membership_recheck` | `membership:recheck` | yes — gates test (required channel) | pressed malformed/foreign/stale |
| start | `home` | `nav:home` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| start | `maintenance_recheck` | `maintenance:recheck` | yes — gates test (maintenance) | pressed malformed/foreign/stale |
| start | `command_start` | `/start` | yes, command | unknown text/command |
| start | `rich_on` | `/rich` | yes, command | unknown text/command |
| start | `rich_off` | `/classic` | yes, command | unknown text/command |
| start | `rich_preview_choice` | `richpv:ok / richpv:classic` | first-onboarding Rich preview only (not in fixture) | pressed malformed/foreign/stale |
| start | `command_cancel` | `/cancel` | yes, command | unknown text/command |
| start | `typed_cancel` | `لغو / انصراف (in a step)` | yes, command | unknown text/command |
| start | `other_command_in_flow` | `/<other> (in a step)` | yes, command | unknown text/command |
| commerce | `buy_menu` | `menu:buy` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| commerce | `purchase_categories` | `buy:self` | older keyboards only | pressed malformed/foreign/stale |
| commerce | `purchase_plans` | `cat:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| commerce | `purchase_confirmation` | `plan:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| commerce | `purchase_plans_from_product` | `plans:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| commerce | `create_purchase_order` | `order-new:` | older keyboards only | pressed malformed/foreign/stale |
| commerce | `checkout_choice` | `co:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| commerce | `funding_choice` | `payf:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| commerce | `payment` | `pay:` | older keyboards; payment opens the Mini App by URL | pressed malformed/foreign/stale |
| commerce | `payment_status` | `pay-status:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| commerce | `late_payment_start` | `pay-late:` | needs an expired attempt | pressed malformed/foreign/stale |
| commerce | `late_payment_receipt` | `LateReceipt.waiting_receipt` | needs a photo receipt | typed after expiry |
| commerce | `gift_start` | `gift:start` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| commerce | `gift_recipient` | `GiftPurchase.recipient` | yes, typed step | typed after expiry |
| commerce | `gift_categories` | `gift:categories` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| commerce | `gift_plans` | `gift-cat:` | needs a confirmed gift recipient | pressed malformed/foreign/stale |
| commerce | `gift_plan_confirmation` | `gift-plan:` | needs a confirmed gift recipient | pressed malformed/foreign/stale |
| commerce | `gift_create` | `gift-buy:` | needs a confirmed gift recipient | pressed malformed/foreign/stale |
| commerce | `giftcode_start` | `giftcode:start` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| commerce | `giftcode_resolve` | `GiftRenewal.code` | yes, typed step | typed after expiry |
| commerce | `giftcode_plans` | `giftcode:plans` | needs a valid renewal gift code | pressed malformed/foreign/stale |
| commerce | `giftcode_confirmation` | `giftcode-plan:` | needs a valid renewal gift code | pressed malformed/foreign/stale |
| commerce | `giftcode_create` | `giftcode-buy:` | needs a valid renewal gift code | pressed malformed/foreign/stale |
| services | `service_refresh` | `svc-rf:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| services | `service_refresh_check` | `svc-rf-st:` | needs a timed-out provider refresh | pressed malformed/foreign/stale |
| services | `services_list` | `menu:services` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| services | `services_page` | `svcs:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| services | `service_detail` | `svc:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| services | `service_settings` | `svc-set:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| services | `label_start` | `label:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| services | `label_proposal` | `RenameService.waiting_label` | yes, typed step | typed after expiry |
| services | `label_confirm` | `label-ok:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| services | `renewal_durations` | `renew:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| services | `renewal_plans` | `renew-days:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| services | `renewal_confirmation` | `renew-plan:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| services | `renewal_create` | `renew-buy:` | needs sufficient funds for renewal | pressed malformed/foreign/stale |
| services | `auto_page` | `auto:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| services | `auto_set` | `auto-set:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| services | `auto_recovery` | `auto-rc:` | needs a failed auto-renewal | pressed malformed/foreign/stale |
| services | `service_link` | `svc-link:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| services | `service_guide` | `svc-gd:` | needs a live provider read; static copy: source audit; data: guard | pressed malformed/foreign/stale |
| services | `service_copy_fallback` | `svc-copy` | copy fallback for clients without copy buttons | pressed malformed/foreign/stale |
| services | `service_qr` | `svc-qr:` | needs a live provider read; static copy: source audit; data: guard (QR caption and file name unit-tested) | pressed malformed/foreign/stale |
| services | `service_qr_delete` | `svc-qr-x` | needs a live provider read; static copy: source audit; data: guard | pressed malformed/foreign/stale |
| services | `service_timeline` | `svc-tl:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| services | `service_delete_confirm` | `svc-del:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| services | `service_delete` | `svc-del-ok:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| services | `rotation_confirm` | `svc-rot:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| services | `rotation_request` | `svc-rot-ok:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| services | `rotation_status` | `svc-rot-st:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| services | `gift_code_issue` | `gcode:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| services | `gift_code_revoke` | `gcode-x:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| support | `support_home` | `menu:support` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| support | `new_ticket` | `tk:new` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| support | `ticket_category` | `tk-cat:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| support | `ticket_message` | `SupportInput.new_ticket` | yes, typed step | typed after expiry |
| support | `ticket_list` | `tk:list` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| support | `ticket_detail` | `tk:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| support | `ticket_reply_start` | `tk-reply:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| support | `ticket_reply` | `SupportInput.reply` | yes, typed step | typed after expiry |
| support | `ticket_close_confirm` | `tk-close:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| support | `ticket_close` | `tk-close-ok:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| support | `ticket_reopen` | `tk-open:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| support | `ticket_file` | `tk-file:` | needs a ticket attachment | pressed malformed/foreign/stale |
| wallet | `wallet_screen` | `menu:wallet` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| wallet | `wallet_history` | `wallet:hist:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| wallet | `topup_start` | `wallet:topup` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| wallet | `topup_preset` | `tu-amt:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| wallet | `topup_amount` | `WalletInput.topup_amount` | yes, typed step | typed after expiry |
| wallet | `topup_create` | `tu-ok:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| wallet | `topup_pay` | `tu-pay:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| wallet | `topup_status` | `tu-st:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| wallet | `topup_cancel` | `tu-x:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| wallet | `topups_list` | `wallet:topups` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| history | `history_home` | `menu:history` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| history | `history_page` | `oh:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| history | `order_detail` | `oh-o:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| history | `topup_detail` | `oh-t:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| history | `attempts` | `oh-p:` | needs several payment attempts | pressed malformed/foreign/stale |
| history | `payment_support` | `oh-s:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| wallet | `transfer_start` | `wallet:transfer` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| wallet | `transfer_recipient` | `WalletInput.transfer_recipient` | yes, typed step | typed after expiry |
| wallet | `transfer_amount` | `WalletInput.transfer_amount` | yes, typed step | typed after expiry |
| wallet | `transfer_confirm` | `tr-ok:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| customer | `more_screen` | `menu:more` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| customer | `account_screen` | `menu:account` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| customer | `presentation_toggle` | `pref:rich / pref:classic` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| customer | `account_policy` | `account:terms / account:privacy` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| customer | `account_copy_fallback` | `account:copy` | copy fallback for clients without copy buttons | pressed malformed/foreign/stale |
| customer | `referral_screen` | `menu:referrals` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| customer | `referral_copy` | `referral:copy` | copy fallback for clients without copy buttons | pressed malformed/foreign/stale |
| customer | `guides_screen` | `menu:guides` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| customer | `guide_detail` | `guide:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| customer | `test_offers_screen` | `menu:test` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| customer | `test_offer_claim` | `test-claim:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-quick | `quick_menu` | `admin:menu / qa:more` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-quick | `lookup_start` | `qa:find:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-quick | `lookup` | `AdminQuick.lookup` | yes, typed step | typed after expiry |
| admin-quick | `customer_card` | `qc:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-quick | `customer_services` | `qcs:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-quick | `service_detail` | `qsv:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-quick | `service_toggle_confirm` | `qst:` | needs an enabled/disabled service toggle state | pressed malformed/foreign/stale |
| admin-quick | `customer_orders` | `qco:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-quick | `order_detail` | `qod:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-quick | `wallet` | `qcw:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-quick | `cash_grant_start` | `qwg:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-quick | `block_start` | `qcb:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-quick | `trials` | `qct:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-quick | `trial_reset_start` | `qtr:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-quick | `plan_stock` | `qa:stock` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-quick | `problems` | `qa:problems` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-quick | `problem_orders` | `qa:po:` | needs problem orders | pressed malformed/foreign/stale |
| admin-quick | `problem_services` | `qa:pse` | needs problem services | pressed malformed/foreign/stale |
| admin-quick | `problem_operations` | `qa:pop` | needs failed provider operations | pressed malformed/foreign/stale |
| admin-quick | `system_status` | `qa:status` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-quick | `review_queue` | `qp:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-quick | `customer_reviews` | `qcp:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-quick | `review_detail` | `qpr:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-quick | `decision_start` | `qpd:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-quick | `decision_sms` | `qps:` | needs a matching bank SMS | pressed malformed/foreign/stale |
| admin-quick | `decision_skip_bank` | `qpb:` | needs a bank-check step | pressed malformed/foreign/stale |
| admin-quick | `quick_decision` | `qk:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-quick | `quick_reason_cancel` | `qkc:` | needs an open rejection reason | pressed malformed/foreign/stale |
| admin-quick | `quick_reason_text` | `AdminQuick.quick_reason` | needs an open rejection reason | typed after expiry |
| admin-quick | `create_start` | `qa:create` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-quick | `free_from_plan` | `qfp:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-quick | `free_self` | `qfw:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-quick | `free_recipient_confirmed` | `qfy:` | needs a confirmed free-service recipient | pressed malformed/foreign/stale |
| admin-quick | `free_for_customer` | `qfc:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-quick | `free_category` | `qfk:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-quick | `free_plan` | `qfg:` | needs a chosen free-service category | pressed malformed/foreign/stale |
| admin-quick | `free_status` | `qfm:` | needs a created free service | pressed malformed/foreign/stale |
| admin-quick | `reason_preset` | `qrs:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-quick | `text_input` | `AdminQuick.text` | yes, typed step | typed after expiry |
| admin-quick | `execute` | `qx:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-panel | `ticket_queue` | `adm-tq:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-panel | `ticket_detail` | `adm-tk:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-panel | `ticket_action` | `adm-tx:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-panel | `assign_options` | `adm-ta:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-panel | `assign` | `adm-tas:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-panel | `reply_start` | `adm-tr:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-panel | `reply` | `AdminInput.ticket_reply` | yes, typed step | typed after expiry |
| admin-panel | `ticket_file` | `adm-tf:` | needs a ticket attachment | pressed malformed/foreign/stale |
| admin-panel | `receipt_file` | `adm-rc:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-panel | `broadcast_menu` | `adm-bc` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-panel | `broadcast_audience` | `adm-bc-new` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-panel | `broadcast_compose` | `adm-bca:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-panel | `broadcast_preview` | `AdminInput.broadcast` | yes, typed step | typed after expiry |
| admin-panel | `broadcast_confirm` | `adm-bco:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| admin-panel | `broadcast_status` | `adm-bcs:` | needs a sent broadcast | pressed malformed/foreign/stale |
| emoji-admin | `emoji_menu` | `emoji:menu` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| emoji-admin | `emoji_master` | `emoji:master` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| emoji-admin | `emoji_detail` | `emoji:key:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| emoji-admin | `emoji_set_start` | `emoji:set:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| emoji-admin | `emoji_set_message` | `EmojiInput.waiting_custom_emoji` | yes, typed step | typed after expiry |
| emoji-admin | `emoji_remove` | `emoji:remove:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| emoji-admin | `emoji_reset` | `emoji:reset:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| emoji-admin | `emoji_toggle` | `emoji:toggle:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| emoji-admin | `emoji_message` | `emoji:message:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| emoji-admin | `emoji_button` | `emoji:button:` | yes (Classic + Rich) | pressed malformed/foreign/stale |
| fallback | `stale_callback` | `(any other callback)` | yes — its only path (error/fallback test) | yes (unknown callback/message) |
| fallback | `unexpected_message` | `(any other message)` | yes — its only path (error/fallback test) | yes (unknown callback/message) |

## Other visible surfaces

| Surface | Where | Checked by |
| --- | --- | --- |
| Admin Web (every page, component, lib) | `apps/admin/app`, `components`, `lib` | source audit (all non-comment lines), `admin-web.mjs` (brand form, Brand page, shell, served page title and text, download names, BFF relays) |
| Admin brand/profile/title fallbacks | `components/shell.tsx`, `lib/brand-server.ts`, `app/layout.tsx` | neutral «فروشگاه»/«مدیریت»; `admin-web.mjs` |
| Admin backups, reports | `app/backups/page.tsx`, BFF download routes, `reports_api.py`, `backups_api.py` | names without the project, delete confirmation accepts the shown name, `backup verify-app` maps it to the stored file |
| Payment Mini App | `apps/payment/app` | `brand.test.mjs` (vectors, header, title, plan title), source audit |
| Bot Home image title | `telegram_bot/dashboard.py` | strict detector, `test_p5_part3_branding.py` |
| Telegram profile sync | `branding.sync_profile` | refused for an internal or unconfigured brand; guard on `setMy*` |
| Notifications (outbox) | `notifications.render`, `telegram_delivery.AiogramSender` | scrubbed render + guard; `test_issue93_brand_guard.py` |
| Backup bot (separate token) | `backups.deliver_pending`, `telegram_sender` | caption «Backup …», file name without the prefix |
| Server installer/manager Telegram messages | `scripts/installer/flexvpn_ops` | 3 messages, all neutral; `send_message` refuses the name |
| Bot texts and source strings | `backend/src/flexvpn` | source audit over every string constant |

## Exact Admin-configured names (owner clarification)

Visible names are the exact saved Admin values; the internal name is handled only where an older
stored value contains it. Service title: the customer's own label, else the current plan or
TestOffer name (automatic labels follow an Admin rename in the same audited save; decision A's
«-2» kept; customer-chosen and older random labels never changed). The service screen's «پلن»
field and the QR caption use the exact current name, also for test services; TestOffer versions
stay unchanged history. New Admin values naming the project are refused with `internal_name`,
explained in the Admin. Evidence: `backend/tests/test_issue93_exact_names.py` (brand edits shown
immediately in bot texts, Home title, `/public/brand`, `/admin/me`; plan and TestOffer renames;
customer label kept; legacy name neutral until the Admin renames it; refusals per endpoint).

## Stored data and owner-controlled cleanup

Nothing visible waits for a cleanup. To also fix the stored data (so the Admin shows it clean):

1. Take a backup (Admin → Backups).
2. `python -m flexvpn.brand_cleanup report` (read-only, in the `api` or `worker` service): lists
   settings, plans, categories, current TestOffer versions and service labels that still store
   the name — kinds, record IDs and fields only, never customer data or the stored text.
3. Settings: the Brand page replaces the name in bot texts and notification templates with
   `{{brand}}` after a confirmation per text; other settings, plans and TestOffers are edited in
   their Admin pages (new versions, audited).
4. Service labels: `python -m flexvpn.brand_cleanup labels` (dry run), then
   `python -m flexvpn.brand_cleanup labels --apply --expect N` with the dry run's count; one
   transaction, per-customer uniqueness kept, refused if the count changed.

Never read for rewriting and never changed: orders, payments, ledger, refunds, provider accounts
and usernames, subscriptions, audit logs, SMS, receipts, tickets and messages already sent.

## Not covered (outside this repository or needs a real client)

- The bot @username (BotFather only) and the profile photo; a bot whose @username contains the
  name shows it in its own links. The profile *name and descriptions* are set by the sync.
- Messages already delivered to chats before the deployment.
- Links, @usernames and e-mail addresses the owner typed into texts are never rewritten (a
  rewrite could point customers to someone else's account); the cleanup report lists them.
- VPN client subscription/host remarks come from PasarGuard templates, not from this bot.
- The English server-console output of the installer/manager (operator terminal, where the CLI
  command itself is a technical identifier); only its Telegram messages are in scope.
- Rendering on real Telegram iOS/Android/Desktop clients (Rich messages, popups) and the QR screen,
  which needs a live provider read (its caption name and file name are tested directly).
