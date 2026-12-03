# Implementation status

Current state only. The detailed log until 2026-11-30 (every phase, PR and evidence) is kept
unchanged in [archive/IMPLEMENTATION_HISTORY.md](archive/IMPLEMENTATION_HISTORY.md); requirement
by requirement status is in [REQUIREMENTS_TRACEABILITY.md](REQUIREMENTS_TRACEABILITY.md)
(Q01–Q64, F01–F25). Merged is not deployed: nothing here says what runs on a server.

## On `main`

| Area | State | Evidence |
| --- | --- | --- |
| Native Telegram bot: purchase, renewal, gifts, wallet, TestOffer, support, history | Implemented | `backend/tests/test_phase4a_bot.py`, `test_p5_*`, `test_stage55_bot_ux.py` |
| Payments: card-to-card, receipts, bank SMS matching, manual review, referrals (refunds removed 2026-12-02) | Implemented | `test_payments.py`, `test_sms_settlement.py`, benchmarks in `payment-auto-approval-benchmark/` |
| PasarGuard provisioning, lifecycle, compatibility (Issue #83), cutover (Issue #78) | Implemented | `test_pasarguard.py`, `test_live_provisioning.py`, `test_issue83_compatibility.py`, `test_issue78_providers.py` |
| Flex OS (web Admin) and payment Mini App | Implemented | `apps/admin/tests/admin-web.mjs`, `apps/payment` BFF tests |
| Installer and `flexvpn` manager (install, update, backup/restore, watch) | Implemented | `scripts/installer/tests`, CI `Installer` |
| Issue #102: multi-process bot, bounded history, ended-service removal | Merged (PR #104, 2026-11-30) | [performance/ISSUE102_RESULTS_2026-11.md](performance/ISSUE102_RESULTS_2026-11.md) |
| CI runs only the checks related to a change; simplicity and test-once rules | Merged (PR #105, 2026-11-30) | `.github/workflows/ci.yml`, `scripts/ci/changes.sh`, `AGENTS.md` |
| Monthly business expenses in net profit (spec §3.1, Q49/F21) | Merged (PR #107, 2026-12-01) | `backend/tests/test_business_expenses.py` |
| Automatic Telegram sales reports for chosen admins (spec §3.2, Q49/F21) | Merged (PR #108, 2026-12-01) | `backend/tests/test_scheduled_reports.py` |
| Issue #101: 3x-ui next to PasarGuard (Q17), stages A and B | Merged (PR #109, #111) | `test_xui.py`, `test_xui_integration.py`, [XUI_CONTRACT.md](XUI_CONTRACT.md) |
| X-UI inbounds with External Proxy are sellable (Q17); config links accept the External Proxy port | Branch `claude/amazing-einstein-6a4t5k`, not merged | `test_xui.py`, [XUI_CONTRACT.md](XUI_CONTRACT.md) |
| Issue #110: «افزودن سرویس قبلی» (spec §2.2): subscription link (both panels) or X-UI `ss://`, Flex OS subscription addresses, no panel change, zero financial effect | Branch `claude/flexvpn-issue-110-legacy-services-ou84rz`, not merged | `backend/tests/test_service_import.py`, migration `0049_imported_services` |
| Pre-sale review fixes: a natural end (traffic used up, validity elapsed) is no sync error and expires the service; usage/validity warnings for both panels without auto-renewal; an automatic removal is withdrawn when the panel shows the service in use again; one blocked end, faulty service or panel outage no longer stalls the others (Q17, Issue #102 policy unchanged); an admin's "another transfer" SMS is never spent by the same decision; payment maintenance faults never stop SMS work; the Telegram admin's SMS choice is the one shown; updates/restores roll back safely and respect maintenance and a stopped bot | PR #118, not merged | `backend/tests/test_presale_review.py`, `test_payment_decisions.py`, `test_worker_failures.py`, `scripts/installer/tests/test_ops_service.py`, migration `0050_service_end_safety`, benchmark [2026-12-02-presale](payment-auto-approval-benchmark/2026-12-02-presale/README.md) |
| Owner decisions 2026-12-02 (spec §6.7): refunds and customer assignment removed (Q37/F23 withdrawn); mixed-payment cancel; discount reserved until paid; commission only from bank money (Q38/F20); On Hold renewal takes the new duration (Q13/F22); review text by approval mode; debit/OTP/purchase/balance SMS named, not drift; payment session ends with the deadline; SMS cleanup in Flex OS; card sets its bank's SMS format; payment support opens the configured chat; orphan files removed; latest 10 service events (bot and Flex OS); shared digit conversion; profile sync reasons; failed restore rolls back; watch skips during manager work; versions and pre-update backup metadata; Persian backup captions; Home is the bold brand and one hint, image below (Rich, classic fallback) | PR #118, not merged | `test_presale_payments.py`, `test_sms_settlement.py`, `test_bank_parsers.py`, `test_customer_payment_sessions.py`, `test_data_retention.py`, `test_phase6_bot.py`, `test_p2_telegram_ux.py`, `test_p5_part3_branding.py`, `test_phase5b3_backups.py`, `test_presale_review.py` (0049→0050 upgrade with sample data), `scripts/installer/tests`, benchmark [2026-12-02-owner-decisions](payment-auto-approval-benchmark/2026-12-02-owner-decisions/README.md) |

## Complexity reduction (owner decisions of 2026-11-30, spec §6.6) — merged (PR #106)

- Removed: gift renewal codes (orders created with a code still settle once), customer wallet
  transfers (earlier transfers stay reversible by an admin), customer service renaming (earlier
  names stay), the old trial-policy APIs (TestOffer replaces them), the customer's Rich/Classic
  choice, the `brand_cleanup` and `e2_live` tools. History tables and records are kept.
- Fewer settings: automatic phone connectivity thresholds and receipt limits (current values
  kept), fixed 5-second checkout pause, chat retention only in Flex OS, provider writes start
  automatically once the panel is verified (`FLEXVPN_PROVIDER_MUTATIONS_ENABLED=0` stays the
  emergency stop).
- Telegram admin: persistent reply-keyboard menu for quick daily work; tickets and broadcasts
  only in Flex OS (ticket alerts open Flex OS); one screen for status and problems; quick sales
  summary.
- Bot: one plan picker for purchase and gift, renewal plans on one screen, the gift recipient
  shown with the plans (no separate confirm step).
- Flex OS: related pages merged into one page each (operations, wallet, payments, banks, bot
  content); the gift list is an orders filter.
- Tests: the test database is migrated once per session and only tables holding rows are
  truncated.

## Open

- Issue #101: the stage B real-panel lab and owner pre-launch validation are not done; FlexVPN
  auto-renew for X-UI is not offered. Rules and setup: [XUI_CONTRACT.md](XUI_CONTRACT.md).
- Issue #110: not verified on a real panel (synthetic transports only).
- Q46 campaigns and lotteries, Q51 segments, Q63 abuse rules: not built (spec §6.2 scope).
- Physical SMS phone and live PasarGuard checks are verified only on owner servers, not in CI.
- Automatic Telegram reports: daily, weekly and monthly at 00:00 Asia/Tehran through the
  existing worker, outbox and Telegram delivery; one event per period, only the latest ended
  period, no backlog after an outage. Live Telegram delivery is not verified in CI. Purchases
  and renewals are reported; there is no separate traffic top-up order type to count.
