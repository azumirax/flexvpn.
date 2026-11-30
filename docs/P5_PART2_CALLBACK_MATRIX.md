# P5 Part 2 — Telegram handler / callback / FSM matrix

Generated from `backend/tests/p5_callback_matrix.py` (column legend there); `test_p5_callback_matrix.py` keeps it equal to the registered aiogram handlers and fuzzes every callback row. Do not edit by hand.

| router | handler | trigger | auth | effect | replay | stale | tests |
| --- | --- | --- | --- | --- | --- | --- | --- |
| start | membership_recheck | `membership:recheck` | - | nav | - | rerender | test_phase4a_bot |
| start | home | `nav:home` | M | nav | - | rerender | test_phase4a_bot,test_p5_bot_flows |
| start | maintenance_recheck | `maintenance:recheck` | - | nav | - | rerender | test_phase5b2b_communications |
| start | command_start | `/start` | C | nav | - | rerender | test_phase4a_bot |
| start | rich_on | `/rich` | C | write | - | rerender | test_p2_telegram_ux |
| start | rich_off | `/classic` | C | write | - | rerender | test_p2_telegram_ux |
| start | rich_preview_choice | `richpv:ok / richpv:classic` | C | write | - | rerender | test_stage55_bot_ux |
| start | command_cancel | `/cancel` | - | state | - | rerender | test_p5_bot_flows |
| start | typed_cancel | `لغو / انصراف (in a step)` | - | state | - | rerender | test_p5_bot_flows |
| start | other_command_in_flow | `/<other> (in a step)` | - | state | - | rerender | test_p5_bot_flows |
| commerce | buy_menu | `menu:buy` | M | nav | - | rerender | test_phase4a_bot |
| commerce | purchase_categories | `buy:self` | C | read | - | rerender | test_phase4a_bot |
| commerce | purchase_plans | `cat:` | C | read | - | alert | test_phase4a_bot |
| commerce | purchase_confirmation | `plan:` | C | read | - | alert | test_paid_selection |
| commerce | ended_service_buy | `endbuy:` | M | read | - | fallback | test_service_end |
| commerce | purchase_plans_from_product | `plans:` | C | read | - | alert | test_paid_selection |
| commerce | create_purchase_order | `order-new:` | C | nav | - | rerender | test_stage4a_checkout |
| commerce | checkout_choice | `co:` | M | money | key | alert | test_stage4a_checkout |
| commerce | funding_choice | `payf:` | C | read | - | alert | test_phase6_bot |
| commerce | payment | `pay:` | M | money | key | alert | test_paid_checkout |
| commerce | payment_status | `pay-status:` | C | read | - | alert | test_customer_payment_sessions |
| commerce | late_payment_start | `pay-late:` | C | write | once | alert | test_customer_payment_sessions |
| commerce | late_payment_receipt | `LateReceipt.waiting_receipt` | C | money | key | alert | test_customer_payment_sessions |
| commerce | gift_start | `gift:start` | M | state | - | rerender | test_gifts |
| commerce | gift_recipient | `GiftPurchase.recipient` | C | state | - | alert | test_gifts |
| commerce | gift_categories | `gift:categories` | M | read | - | fallback | test_gifts |
| commerce | gift_plans | `gift-cat:` | C | read | - | fallback | test_gifts |
| commerce | gift_plan_confirmation | `gift-plan:` | C | read | - | fallback | test_gifts |
| commerce | gift_create | `gift-buy:` | M | write | nonce | fallback | test_gifts |
| commerce | giftcode_start | `giftcode:start` | - | state | - | rerender | test_p5_bot_flows |
| commerce | giftcode_resolve | `GiftRenewal.code` | C | state | - | alert | test_p5_bot_flows |
| commerce | giftcode_plans | `giftcode:plans` | M | read | - | fallback | test_p5_bot_flows |
| commerce | giftcode_confirmation | `giftcode-plan:` | C | read | - | fallback | test_p5_bot_flows |
| commerce | giftcode_create | `giftcode-buy:` | M | write | nonce | fallback | test_p5_bot_flows |
| services | service_refresh | `svc-rf:` | C | provider | key | alert | test_p5_bot_services |
| services | service_refresh_check | `svc-rf-st:` | C | read | - | alert | test_p5_bot_services |
| services | services_list | `menu:services` | C | read | - | rerender | test_phase4a_bot |
| services | services_page | `svcs:` | C | read | - | alert | test_phase4a_bot |
| services | service_detail | `svc:` | C | read | - | alert | test_p5_bot_services |
| services | service_settings | `svc-set:` | C | read | - | alert | test_stage55_bot_ux |
| services | label_start | `label:` | C | state | - | alert | test_p5_bot_services |
| services | label_proposal | `RenameService.waiting_label` | C | write | latest | alert | test_p5_bot_services |
| services | label_confirm | `label-ok:` | C | write | latest | alert | test_p5_bot_services |
| services | renewal_durations | `renew:` | M | read | - | alert | test_phase4a_bot |
| services | renewal_plans | `renew-days:` | C | read | - | alert | test_phase4a_bot |
| services | renewal_confirmation | `renew-plan:` | C | read | - | alert | test_phase4a_bot |
| services | renewal_create | `renew-buy:` | C | nav | - | rerender | test_stage4a_checkout |
| services | auto_page | `auto:` | C | read | - | alert | test_phase4b_bot |
| services | auto_set | `auto-set:` | M | write | key | alert | test_phase4b_bot |
| services | auto_recovery | `auto-rc:` | M | money | key | alert | test_auto_renew_alerts |
| services | service_link | `svc-link:` | M | provider | - | alert | test_phase4b_bot |
| services | service_guide | `svc-gd:` | M | provider | - | alert | test_phase6_bot |
| services | service_copy_fallback | `svc-copy` | - | nav | - | alert | test_phase4b_bot |
| services | service_qr | `svc-qr:` | M | provider | - | alert | test_p5_bot_services |
| services | service_qr_delete | `svc-qr-x` | - | nav | - | rerender | test_p5_bot_services |
| services | service_timeline | `svc-tl:` | C | read | - | alert | test_phase4b_bot |
| services | service_delete_confirm | `svc-del:` | M | read | - | alert | test_phase4b_bot |
| services | service_delete | `svc-del-ok:` | M | provider | once | alert | test_phase4b_bot |
| services | rotation_confirm | `svc-rot:` | M | read | - | alert | test_phase4b_rotation |
| services | rotation_request | `svc-rot-ok:` | M | provider | nonce | alert | test_phase4b_rotation |
| services | rotation_status | `svc-rot-st:` | C | read | - | alert | test_p5_bot_services |
| services | gift_code_issue | `gcode:` | M | write | once | alert | test_renewal_codes |
| services | gift_code_revoke | `gcode-x:` | C | write | once | alert | test_renewal_codes |
| support | support_home | `menu:support` | - | nav | - | rerender | test_phase4b_support |
| support | new_ticket | `tk:new` | C | nav | - | rerender | test_phase4b_support |
| support | ticket_category | `tk-cat:` | C | state | - | alert | test_phase4b_support |
| support | ticket_message | `SupportInput.new_ticket` | C | write | key | alert | test_phase4b_support |
| support | ticket_list | `tk:list` | C | read | - | rerender | test_phase4b_support |
| support | ticket_detail | `tk:` | C | read | - | alert | test_phase4b_support |
| support | ticket_reply_start | `tk-reply:` | C | state | - | alert | test_phase4b_support |
| support | ticket_reply | `SupportInput.reply` | C | write | key | alert | test_phase4b_support |
| support | ticket_close_confirm | `tk-close:` | C | read | - | alert | test_phase4b_support |
| support | ticket_close | `tk-close-ok:` | C | write | once | alert | test_phase4b_support |
| support | ticket_reopen | `tk-open:` | C | write | once | alert | test_phase4b_support |
| support | ticket_file | `tk-file:` | C | read | - | alert | test_phase4b_support |
| wallet | wallet_screen | `menu:wallet` | C | read | - | rerender | test_phase6_bot |
| wallet | wallet_history | `wallet:hist:` | C | read | - | alert | test_phase6_bot |
| wallet | topup_start | `wallet:topup` | C | state | - | rerender | test_phase6_bot |
| wallet | topup_preset | `tu-amt:` | C | read | - | alert | test_phase6_bot |
| wallet | topup_amount | `WalletInput.topup_amount` | C | read | - | alert | test_phase6_bot |
| wallet | topup_create | `tu-ok:` | M | write | nonce | alert | test_phase6_bot |
| wallet | topup_pay | `tu-pay:` | M | money | key | alert | test_phase6_wallet |
| wallet | topup_status | `tu-st:` | C | read | - | alert | test_phase6_wallet |
| wallet | topup_cancel | `tu-x:` | C | write | once | alert | test_phase6_wallet |
| wallet | topups_list | `wallet:topups` | C | read | - | rerender | test_phase6_wallet,test_customer_history |
| history | history_home | `menu:history` | C | read | - | rerender | test_customer_history |
| history | history_page | `oh:` | C | read | - | alert | test_customer_history |
| history | order_detail | `oh-o:` | C | read | - | alert | test_customer_history |
| history | topup_detail | `oh-t:` | C | read | - | alert | test_customer_history |
| history | attempts | `oh-p:` | C | read | - | alert | test_customer_history |
| history | payment_support | `oh-s:` | C | state | - | alert | test_customer_history |
| wallet | transfer_start | `wallet:transfer` | M | state | - | rerender | test_phase6_bot |
| wallet | transfer_recipient | `WalletInput.transfer_recipient` | C | state | - | alert | test_phase6_bot |
| wallet | transfer_amount | `WalletInput.transfer_amount` | C | state | nonce | alert | test_phase6_bot |
| wallet | transfer_confirm | `tr-ok:` | M | money | nonce | fallback | test_phase6_bot |
| customer | more_screen | `menu:more` | C | read | - | rerender | test_stage55_bot_ux |
| customer | account_screen | `menu:account` | C | read | - | rerender | test_phase4a_bot |
| customer | presentation_toggle | `pref:rich / pref:classic` | C | write | - | rerender | test_p2_telegram_ux |
| customer | account_policy | `account:terms / account:privacy` | C | read | - | rerender | test_phase4a_bot |
| customer | account_copy_fallback | `account:copy` | - | nav | - | alert | test_phase4a_bot |
| customer | referral_screen | `menu:referrals` | C | read | - | rerender | test_phase4a_bot |
| customer | referral_copy | `referral:copy` | - | nav | - | alert | test_phase4a_bot |
| customer | guides_screen | `menu:guides` | C | read | - | rerender | test_phase4a_bot |
| customer | guide_detail | `guide:` | C | read | - | alert | test_phase4a_bot |
| customer | test_offers_screen | `menu:test` | M | read | - | rerender | test_phase4a_bot |
| customer | test_offer_claim | `test-claim:` | M | provider | once | alert | test_phase4a_bot |
| admin-quick | quick_menu | `admin:menu / qa:more` | A:any quick | nav | - | rerender | test_telegram_admin_quick |
| admin-quick | lookup_start | `qa:find:` | A:any quick | state | - | alert | test_p5_admin_trials |
| admin-quick | lookup | `AdminQuick.lookup` | A:per lookup | read | - | alert | test_p5_admin_trials |
| admin-quick | customer_card | `qc:` | A:users.read | read | - | alert | test_telegram_admin_quick |
| admin-quick | customer_services | `qcs:` | A:subscriptions.read | read | - | alert | test_telegram_admin_quick |
| admin-quick | service_detail | `qsv:` | A:subscriptions.read | read | - | alert | test_telegram_admin_quick |
| admin-quick | service_toggle_confirm | `qst:` | A:subscriptions.manage | state | nonce | alert | test_telegram_admin_quick |
| admin-quick | customer_orders | `qco:` | A:orders.read | read | - | alert | test_telegram_admin_quick |
| admin-quick | order_detail | `qod:` | A:orders.read | read | - | alert | test_telegram_admin_quick |
| admin-quick | wallet | `qcw:` | A:wallet_admin.read | read | - | alert | test_telegram_admin_quick |
| admin-quick | cash_grant_start | `qwg:` | A:wallet_admin.adjust | state | nonce | alert | test_telegram_admin_quick |
| admin-quick | block_start | `qcb:` | A:users.block | state | nonce | alert | test_telegram_admin_quick |
| admin-quick | trials | `qct:` | A:trials.read | read | - | alert | test_p5_admin_trials |
| admin-quick | trial_reset_start | `qtr:` | A:trials.manage | state | nonce | alert | test_telegram_admin_quick |
| admin-quick | plan_stock | `qa:stock` | A:inventory.read | read | - | rerender | test_telegram_admin_quick |
| admin-quick | problems | `qa:problems` | A:any problem read | read | - | rerender | test_telegram_admin_quick |
| admin-quick | problem_orders | `qa:po:` | A:orders.read | read | - | alert | test_telegram_admin_quick |
| admin-quick | problem_services | `qa:pse` | A:subscriptions.read | read | - | rerender | test_telegram_admin_quick |
| admin-quick | problem_operations | `qa:pop` | A:providers.read | read | - | rerender | test_telegram_admin_quick |
| admin-quick | system_status | `qa:status` | A:any problem read | read | - | rerender | test_telegram_admin_quick |
| admin-quick | review_queue | `qp:` | A:payment_review.read | read | - | alert | test_telegram_admin_quick |
| admin-quick | customer_reviews | `qcp:` | A:payment_review.read | read | - | alert | test_telegram_admin_quick |
| admin-quick | review_detail | `qpr:` | A:payment_review.read | read | - | alert | test_telegram_admin_quick,test_review_notice_actions |
| admin-quick | decision_start | `qpd:` | A:payment_review.accept/reject/cash_credit | state | nonce | alert | test_telegram_admin_quick,test_review_notice_actions |
| admin-quick | decision_sms | `qps:` | A:payment_review.accept/reject/cash_credit | state | nonce | alert | test_telegram_admin_quick |
| admin-quick | decision_skip_bank | `qpb:` | A:payment_review.accept/reject/cash_credit | state | nonce | alert | test_telegram_admin_quick |
| admin-quick | quick_decision | `qk:` | A:payment_review.accept/reject | money | key | alert | test_quick_decisions |
| admin-quick | quick_reason_cancel | `qkc:` | A:per draft | state | nonce | alert | test_quick_decisions |
| admin-quick | quick_reason_text | `AdminQuick.quick_reason` | A:payment_review.reject | money | key | alert | test_quick_decisions |
| admin-quick | create_start | `qa:create` | A:subscriptions.manual_free | state | - | rerender | test_telegram_admin_quick |
| admin-quick | free_from_plan | `qfp:` | A:subscriptions.manual_free | state | - | alert | test_telegram_admin_quick |
| admin-quick | free_self | `qfw:` | A:subscriptions.manual_free | state | nonce | alert | test_telegram_admin_quick |
| admin-quick | free_recipient_confirmed | `qfy:` | A:subscriptions.manual_free | state | nonce | alert | test_telegram_admin_quick |
| admin-quick | free_for_customer | `qfc:` | A:subscriptions.manual_free | state | - | alert | test_telegram_admin_quick |
| admin-quick | free_category | `qfk:` | A:subscriptions.manual_free | state | nonce | alert | test_telegram_admin_quick |
| admin-quick | free_plan | `qfg:` | A:subscriptions.manual_free | state | nonce | alert | test_telegram_admin_quick |
| admin-quick | free_status | `qfm:` | A:subscriptions.manual_free | read | - | alert | test_telegram_admin_quick |
| admin-quick | reason_preset | `qrs:` | A:per draft | state | nonce | alert | test_telegram_admin_quick |
| admin-quick | text_input | `AdminQuick.text` | A:per draft | state | - | alert | test_telegram_admin_quick |
| admin-quick | execute | `qx:` | A:per draft | money | key | alert | test_telegram_admin_quick |
| admin-panel | ticket_queue | `adm-tq:` | A:support_tickets.read | read | - | alert | test_phase4b_support |
| admin-panel | ticket_detail | `adm-tk:` | A:support_tickets.read | read | - | alert | test_phase4b_support |
| admin-panel | ticket_action | `adm-tx:` | A:support_tickets.manage | write | key | alert | test_phase4b_support |
| admin-panel | assign_options | `adm-ta:` | A:support_tickets.manage | read | - | alert | test_phase4b_support |
| admin-panel | assign | `adm-tas:` | A:support_tickets.manage | write | key | alert | test_phase4b_support |
| admin-panel | reply_start | `adm-tr:` | A:support_tickets.manage | state | - | alert | test_phase4b_support |
| admin-panel | reply | `AdminInput.ticket_reply` | A:support_tickets.manage | write | key | alert | test_phase4b_support |
| admin-panel | ticket_file | `adm-tf:` | A:support_tickets.read | read | - | alert | test_phase4b_support |
| admin-panel | receipt_file | `adm-rc:` | A:payment_review.read | read | - | alert | test_phase4b_support |
| admin-panel | broadcast_menu | `adm-bc` | A:broadcasts.manage | read | - | rerender | test_phase5b2b_communications |
| admin-panel | broadcast_audience | `adm-bc-new` | A:broadcasts.manage | read | - | rerender | test_phase5b2b_communications |
| admin-panel | broadcast_compose | `adm-bca:` | A:broadcasts.manage | state | - | alert | test_phase5b2b_communications |
| admin-panel | broadcast_preview | `AdminInput.broadcast` | A:broadcasts.manage | state | - | alert | test_phase5b2b_communications |
| admin-panel | broadcast_confirm | `adm-bco:` | A:broadcasts.manage | write | key | alert | test_phase5b2b_communications |
| admin-panel | broadcast_status | `adm-bcs:` | A:broadcasts.manage | read | - | alert | test_phase5b2b_communications |
| emoji-admin | emoji_menu | `emoji:menu` | E | read | - | alert | test_phase4a_bot |
| emoji-admin | emoji_master | `emoji:master` | E | write | - | alert | test_phase4a_bot |
| emoji-admin | emoji_detail | `emoji:key:` | E | read | - | alert | test_phase4a_bot |
| emoji-admin | emoji_set_start | `emoji:set:` | E | state | - | alert | test_phase4a_bot |
| emoji-admin | emoji_set_message | `EmojiInput.waiting_custom_emoji` | E | write | - | alert | test_phase4a_bot |
| emoji-admin | emoji_remove | `emoji:remove:` | E | write | - | alert | test_phase4a_bot |
| emoji-admin | emoji_reset | `emoji:reset:` | E | write | - | alert | test_phase4a_bot |
| emoji-admin | emoji_toggle | `emoji:toggle:` | E | write | - | alert | test_phase4a_bot |
| emoji-admin | emoji_message | `emoji:message:` | E | write | - | alert | test_phase4a_bot |
| emoji-admin | emoji_button | `emoji:button:` | E | write | - | alert | test_phase4a_bot |
| fallback | stale_callback | `(any other callback)` | - | nav | - | fallback | test_phase4a_audit |
| fallback | unexpected_message | `(any other message)` | - | nav | - | rerender | test_p5_bot_flows |
