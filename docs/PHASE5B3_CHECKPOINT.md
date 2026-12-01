# Phase 5-B3 checkpoint — advanced administration, BI, backups, content and settings

- Starting `main`: `e132881957fd82f74eeb0602d02e62d40d384ef3` (PR #27 merged).
- Branch: `feat/phase5-b3-advanced-management` (one branch, no PR opened, nothing merged/deployed).
- Migration: `0023_phase5_b3_management` (single forward migration; guarded downgrade).
- Requirements: Q21/Q22 (channels, guides), Q27 (bank icons), Q49/F21 (dashboard), Q50/Q56 (content,
  banners, maintenance), Q52 (reports/exports), Q54/Q55 (backup/restore, audit), Q64 (modularity).

## 1. Existing-vs-new contract matrix

| Area | Reused (unchanged contract) | New in B3 |
| --- | --- | --- |
| Channels / guides | `ChannelConfiguration`, `GuideConfiguration`, `save_configuration`, `/admin/customer-controls/{channels,guides}`, `configuration/{kind}`, server-side `verify_membership` + cache | Admin Web editors `/channels`, `/guides`; BFF allow-list |
| Service validity / auto-renew | `renewal_settings` (`GET/POST /admin/service-validity/settings`, `/admin/auto-renew/settings`), D.4 charging gate | Web editor in `/bot-settings`; gate also honours maintenance |
| Emoji | `bot_appearance` registry/services, `bot_appearance.manage`, append-only `bot_appearance_events`, Telegram-native editor | Web read/toggle/remove/reset API under `/admin/bot-appearance/*`; `/emoji` page (no Web entry of new custom IDs) |
| Notifications / support / finance settings | B2B Studio, support settings, `/finance-settings`, `/banks` | Linked from the `/settings` hub only (no second source of truth) |
| Private files | `FileService` / `LocalPrivateStorage` / `stored_files` | `media_assets` registry; backups read files through the checksum-verifying service |
| Audit | `admin_audit_logs`, `/admin/audit` viewer | 10 new actions, 3 targets; `audit` report family + export |
| Ledger / orders | immutable orders, funding, settlements, refunds, commissions | Read-only aggregate SQL; settlement-time index |

## 2. Feature status (truthful)

| Feature | Status | Backend API | Persisted model | UI route | Consumer | Permission | Audit |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Business dashboard (sales, customers, refunds, commissions, series, top spenders) | Implemented | `GET /admin/business/{dashboard,sales-series,top-customers}` | read-only over orders/settlements/funding/allocations/refunds/commissions | `/business` | Admin | `business_dashboard.read` (+`users.read` GLOBAL for profile links) | read-only |
| **Net profit** (owner policy 2026-10-11) | Implemented (§4) | `GET /admin/business/dashboard` (`today/yesterday/month/previous_month_same_span.profit`), `sales-series` (`net_cogs_rial`, `net_profit_rial`), report `profit` + `cogs_rial` on `sales` | read-only over orders, settlements, refunds, effects, commissions, provider operations, ledger | `/business` (profit statements, sales/profit chart), `/reports` | Admin, CSV/XLSX | `business_dashboard.read` | export audited |
| Reports (10 families) + CSV/XLSX export | Implemented | `GET /admin/reports`, `GET /admin/reports/{key}`, `POST /admin/reports/{key}/export` | `report_exports` (append-only) | `/reports` | Admin, files | per family (§5) + `reports.export` | `report.exported` |
| Backups (schedule, retention, receipts count, manual run, download, delete, verify) | Implemented | `/admin/backups[...]` | `backup_policies` (append-only), `backup_runs` | `/backups` | worker `flexvpn.backup_operations` | `backups.read/manage/restore` | `backup.configured/created/downloaded/deleted/verified` |
| Restore | Operator-assisted, tested (§6) | CLI `python -m flexvpn.backup_cli verify/drill/stage` | new DB + new files root | `/backups` (procedure, verify) | operator | shell access + DB role | emergency backup run recorded |
| Maintenance switch | Implemented | `GET/POST /admin/maintenance` | `customer_configurations(kind=maintenance)` | `/bot-settings` | bot `MaintenanceMiddleware`; auto-renew gate | `maintenance.manage` | `maintenance.changed` |
| Emergency re-enable | Implemented | `python -m flexvpn.bot_content enable-bot` | same | — | operator | installed owner as actor | `maintenance.changed` |
| Editable bot texts (welcome, dashboard title, store/guides/referral intro, terms, privacy) | Implemented | `GET /admin/content`, `POST /admin/content/texts/{slot}`, `POST /admin/content/preview` | `customer_configurations(kind=content)` | `/content` | `show_dashboard`, buy, guides, referrals, account policy screens | `content.manage` | `content.published` |
| Banners (store, guides) | Implemented | `POST /admin/content/banners/{slot}`, `/admin/assets*` | `media_assets` + content config | `/content` | bot `screen()` photo with fallback | `content.manage` | `asset.uploaded/archived`, `content.published` |
| Bank icons | Implemented (admin + snapshot); checkout display deferred to Phase 6 | `POST /admin/payments/banks/{id}/icon`, `GET /admin/payments/bank-icons`, `/admin/assets?purpose=bank_icon` | `banks.icon_asset_id` → `media_assets` | `/bank-icons` | `payment_attempts.bank_icon_asset_id` snapshot (existing) | `payments.manage` | `bank.saved`, asset actions |
| Channels editor | Implemented | existing | existing | `/channels` | existing gate | `channels.manage` | `customer.configured` |
| Guides editor | Implemented | existing | existing | `/guides` | existing bot guide screens | `guides.manage` | `customer.configured` |
| Auto-renew settings editor | Implemented | existing | `renewal_settings` | `/bot-settings` | `auto_renew.evaluate` | `auto_renew.read/manage` | `renewal.configured` |
| Service validity | Read-only display (only one approved value exists) | existing | existing | `/bot-settings` | lifecycle | `subscriptions.read` | — |
| Web emoji management | Implemented except entering new custom IDs (Telegram editor) | `/admin/bot-appearance/{emoji,master,emoji/{key},emoji/{key}/reset}` | `semantic_emojis`, `bot_appearance_settings` | `/emoji` | bot rendering | `bot_appearance.manage` | `bot_appearance_events` |
| Settings hub + Spotlight | Implemented | — | — | `/settings`, Spotlight entries | — | per destination | — |

## 3. Dashboard KPI definitions

- **Settled sale**: an order with an `order_settlements` row; reported at settlement time. Purchases and
  renewals counted separately; a gift counts once, for the **purchaser**, and is flagged.
- Amounts are the order's frozen quote: list price (`selling_price_rial`), discount, **net service
  amount** (`service_amount_rial`), and its immutable funding split (wallet cash / promotional / bank
  base). Bank **uplift** (`payment_allocations.uplift_rial`) is shown separately and never as sales.
  Wallet top-ups and promotional grants are never sales. `unattributed_rial` exposes any settled
  amount without a funding row (expected 0).
- **Refunds**: approved cases (`BANK_PAYOUT_PENDING` or `COMPLETED`) at decision time; cash/promo/bank
  parts and referral recovered/unrecovered effects. They never rewrite the original sale.
- **Commissions**: `referral_commissions` created in the period (count of non-zero, sum).
- **Customers**: registered (active Telegram identities); *with active service* = same rule as the
  bot dashboard (active, not expired, no refund/deletion restriction); *awaiting first connection*
  (`on_hold`); *buyers* (≥1 settled order). Online presence is not provable and not shown.
- **Top spenders**: purchaser net spend = Σ settled `service_amount_rial` − approved refunds of those
  orders; ties by user id; periods: all / current Jalali month / last 30 days; paginated.
- **Calendar**: Asia/Tehran days and **Jalali** months via `zoneinfo` (historical DST correct) over
  UTC timestamps. Today = Tehran midnight → now (compared with all of yesterday); month = Jalali month
  start → now (compared with the same elapsed span of the previous Jalali month).
- Integer rials end to end; exact toman display (`٫` decimal for odd rials).

## 4. Net profit — owner-approved recognition policy (authoritative, 2026-10-11)

The owner approved these five decisions; they are implemented as FlexVPN policy (read-side only;
no settlement, refund or ledger logic changed and nothing is posted to produce a figure):

1. **COGS** — for every settled paid purchase or renewal, the cost of the *newly purchased* traffic
   from the order's immutable snapshot: `round_half_up(order.traffic_bytes × order.cost_per_gb_rial
   / 10^9)` in exact integer rials (decimal GB = 1 000 000 000 bytes, the canonical catalog/display
   convention; numeric SQL, no float, no bigint overflow). Today's catalog is never used.
2. **Carried renewal traffic** — never re-costed: `order.traffic_bytes` is only the plan volume bought
   by that order; carried bytes live on the subscription term, not the order.
3. **Revenue** — post-discount `service_amount_rial` recognized at the `order_settlements` timestamp;
   pending/reserved/cancelled/invalidated orders and provisioning time are never used.
4. **Refunds** — approved cases (`BANK_PAYOUT_PENDING`/`COMPLETED`) at `decided_at`: refunded cash +
   promotional + bank amounts, plus recovered referral commission. A later payout changes only the
   state, never `decided_at`, so nothing is deducted twice. COGS is reversed in that period **only**
   when no provider operation for the order is `succeeded`/`running`/`uncertain` (the entitlement was
   provably never applied); otherwise the incurred cost stays.
5. **VAT** — no VAT deduction or rate (`vat_applied=false`): the owner's current reporting
   assumption, not a claim of legal exemption.
6. **Expenses (owner amendment 2026-12-01, spec §3.1, policy `owner_approved_2026_12_01`)** —
   `business_expenses` rows: monthly costs per Tehran day as `floor(A·(i+1)/D) − floor(A·i/D)` for
   day *i* of a *D*-day Jalali month, one-time costs on their date, started days only. A monthly cost
   that includes traffic moves the per-GB cost of the sales it covers (whole business, product, or
   the order's frozen panel in `order_provider_selections`, on the settlement day) to
   `cogs_covered` and excludes them from `cogs_reversed`. Unknown amounts and uncovered zero-cost
   sales are counted (`unknown_expense_count`, `uncosted_order_count`) and make `certain=false`.

**Formula (per period, Asia/Tehran days / Jalali months):**

```
net_revenue    = Σ service_amount (settled in period) − Σ approved refunds (cash+promo+bank, decided in period)
net_cogs       = Σ COGS(settled in period) − Σ COGS(refunded in period AND never delivered)
net_commission = Σ referral commissions (created in period) − Σ recovered commission (refunds decided in period)
credit_expense = ledger net (debit − credit) on admin.wallet_adjustments + promotions.adjustments
                 + wallet.topup_bonus, posted in period
expenses       = Σ monthly expense day shares + Σ one-time expenses (days in period)
total_cost     = net_cogs + net_commission + credit_expense + expenses
net_profit     = net_revenue − total_cost
```

Component treatment and double-count guards:

- **Promotional funding**: promo-funded service amounts are revenue at settlement (they discharge a
  credit liability); the credit itself is an expense when an admin grants it and is reversed when it
  expires or is zeroed — exactly as the existing ledger posts it. Refund-restored promo is a liability
  again (no new expense); if it later expires, the ledger reversal offsets the original grant. The
  outstanding promotional balance is shown as a liability (`promotional_liability_rial`), not deducted.
- **Wallet cash**: revenue when spent (discharges a deposit/refund/commission/admin-credit liability);
  top-ups and internal wallet movements are never sales. `wallet_cash_real_money_rial` shows the
  proven bank-origin part (the conservative provenance used for commissions).
- **Uplift**: a separate liability, shown beside sales, never revenue or profit.
- **Commissions**: expensed when created; recovered amounts reduce the expense in the refund period;
  unrecovered amounts are a ledger reclassification of the same expense (shown, not deducted again).
- **Discounts**: excluded from revenue (post-discount basis); the ledger's discount postings are not
  a separate deduction.
- **Not included (no sale)**: free manual services and TestOffers carry no order and therefore no
  revenue or COGS; their provider cost is outside this statement.

Evidence gaps: none required for these components. `unattributed_rial` exposes any settled amount
without an immutable funding split (expected 0).

## 5. Reports and exports

Registry (`business_reports.REPORTS`, no query designer, each with its own GLOBAL permission):
`profit` (business_dashboard.read; daily Tehran profit statement with every component, expenses,
net profit and whether it is certain), `expenses` (business_dashboard.read; recorded expenses
overlapping the chosen days), `sales` (business_dashboard.read; now includes the order's `cogs_rial`), `customers` (business_dashboard.read + users.read), `refunds`
(refunds.read), `commissions` (referral.read), `ledger` (wallet_admin.read, posted entries with
debit/credit totals), `services` (subscriptions.read, no links/credentials), `inventory`
(inventory.read), `tickets` (support_tickets.read, **no customer identity or message content**),
`broadcasts` (broadcasts.manage), `audit` (audit.read, actor username + short target ref only).

- Filters: Tehran calendar `date_from`/`date_to`, per-report allow-listed `kind`/`state`; stable
  ordering (time desc, id); `page_size` ≤ 100 with totals.
- Export: `POST …/export` re-checks the family permission **and** `reports.export`; one REPEATABLE
  READ snapshot backs both the audited row count and the file; `report_exports` + `report.exported`
  audit are committed before streaming. Above `FLEXVPN_REPORT_EXPORT_MAX_ROWS` (default 50 000) the
  request fails with `export_too_large` — never truncated.
- CSV: UTF-8 BOM, CRLF, header labels in Persian with units, integer rials, Jalali Tehran datetimes,
  formula-injection guard (`= + - @ \t \r \n` prefixed with `'`).
- XLSX: real Office Open XML written with the standard library (no new dependency, nothing to pin):
  RTL sheet, frozen header, numeric cells with thousands format, inline strings, integers beyond
  2^53 written as text (no rounding). Verified by parsing the generated ZIP/XML in tests.
- BFF: dedicated relay `/api/reports/[report]/export` (same-origin, CSRF, exact filename pattern,
  allowed content types only, no-store, backend cookies never relayed).

## 6. Backups and restore

- **Archive** `flexvpn-backup-YYYYMMDDTHHMMSSZ-xxxxxxxx.zip` (mode 0600 in a 0700 private root, outside
  any static path): `database.dump` (`pg_dump --format=custom --no-owner --no-privileges
  --snapshot=<exported>`), `files/<storage_key>` private blobs, `config/restore.json` (schema head,
  server version, required environment names, excluded secrets, limitations), `manifest.json`
  (format/version, created_at, trigger, policy, schema head, per-entry SHA-256 + byte size + class,
  row counts of 14 key tables, posted ledger debit/credit totals, excluded-by-reason counts).
- **Consistency**: one REPEATABLE READ transaction exports its snapshot; manifest counts, ledger totals
  and file selection are read inside it while `pg_dump` uses the same snapshot.
- **Included files**: everything stored except receipts older than the configured recent count,
  support attachments / raw SMS when disabled, and deleted files (all counted in `excluded`).
  Database history is always complete. Missing blobs are counted, never fabricated.
- **Excluded**: caches, Docker images, logs, Redis, and all credentials (DB password, bot token,
  backup-bot token). ZIP has no application-level password (owner decision).
- **Safety**: free-space check (2× estimate + 64 MB), size cap (`FLEXVPN_BACKUP_MAX_BYTES`), staging in
  a private `.incomplete-*` dir, full verification before atomic hard-link publication (never
  overwrites), staging removed on failure. Retention deletes only older **succeeded, non-emergency**
  archives, only after a new success. The newest valid archive cannot be deleted; deletion needs the
  archive name retyped. Runs are DB-locked singletons with a 2 h lease; expired leases are reconciled as
  `failed/interrupted`. Failed runs retry after 30 min at most.
- **Schedule**: versioned `backup_policies` (enabled, 1–168 h, retention 1–60, receipts 0–200,
  support attachments, raw SMS, Telegram delivery). Celery beat task `flexvpn.backup_operations` every
  60 s (cheap due check). **Compose change**: the worker now runs with embedded `--beat`; before B3,
  Compose never started beat, so no schedule (including existing payment/customer/subscription ones)
  ran in Compose. Run exactly one worker with `--beat`.
- **Telegram**: only when `FLEXVPN_BACKUP_TELEGRAM_BOT_TOKEN` + `FLEXVPN_BACKUP_TELEGRAM_CHAT_ID` are set
  in the environment **and** the policy enables it; ≤ 49 MB; at-least-once with ≤ 3 attempts; tests
  use an injected sender only. Unconfigured is shown as such.
- **Verification** (`verify_archive`): entry names only `manifest.json`, `database.dump`,
  `config/restore.json`, `files/<32 hex>` (ZIP-slip, absolute paths, dirs, symlinks refused), ≤ 200 000
  entries, manifest ↔ ZIP set equality, size bound from the manifest, SHA-256 of actual decompressed
  bytes, schema head must be a known revision of this build, dump streamed through `pg_restore --list`.
- **Restore** (never in place, no HTTP restore button):
  1. `verify ARCHIVE` (or «اعتبارسنجی برای بازیابی» in the UI, `backups.restore`).
  2. `drill ARCHIVE`: disposable database + temporary files root, full restore, compare row counts,
     ledger totals and per-file checksums, then drop everything.
  3. `stage ARCHIVE --database NEW --files-root EMPTY --confirm <sha256 prefix>`: **emergency backup of
     the current state first**, then restore into a new database and empty files root and verify.
  4. Operator: enable maintenance, stop bot/worker/API, point `FLEXVPN_DATABASE_URL` and
     `FLEXVPN_PRIVATE_STORAGE_ROOT` to the staged copies, run `alembic upgrade head`, start, verify,
     disable maintenance. Rollback = restore the two previous settings.
- **Isolated restore drill evidence** (`tests/test_phase5b3_backups.py`): synthetic bank orders with
  posted ledger, receipts (one excluded by the limit), transfer-details file and audit rows → backup →
  restore into a brand-new database and empty files root → no mismatches, counts equal, ledger
  balanced and equal to the manifest, every restored file's checksum matches its `stored_files` row,
  a receipt byte-identical to the original, the excluded receipt absent. Failure cases: tampered file,
  ZIP-slip entry, unknown schema head, missing dump, non-ZIP; failed `pg_dump` keeps the previous
  archive; retention + interrupted lease + emergency archive retained; API permissions, download,
  verify, newest-archive protection, typed confirmation; CLI verify/drill (disposable DB dropped) and
  stage guards (wrong confirmation, live database name refused).

## 7. Settings, maintenance, content and assets behaviour

- **Maintenance**: `customer_bot_enabled=false` → ordinary customers get only the editable message
  (with «ارتباط با پشتیبانی» and «بررسی دوباره») on any message/callback. Pass-through: active admins;
  support callbacks (`menu:support`, `tk*`), payment status/late receipt (`pay-status:`, `pay-late:`)
  and their text states. Existing orders/payments, settlement, SMS ingestion, provider reconciliation
  and outbox delivery continue; no broadcast is sent. Auto-renew evaluates to `ADMIN_PAUSED`
  (`engine_or_bot_paused`) while preserving `desired_enabled`; as for any global pause since D.4,
  a customer with auto-renew on receives at most one deduplicated «auto-renew paused» notice per
  renewal cycle (no maintenance broadcast). After re-enabling, the next evaluation resumes the
  normal attempt/order pipeline. Re-enable from the Web or by the owner break-glass CLI.
- **Texts**: plain text, HTML-escaped by the bot; only `{{emoji:<registry key>}}` placeholders, rendered
  through the registry (custom emoji only where configured and enabled). Unknown placeholders or other
  braces are refused (409 `invalid_placeholder`). `null` restores the default. Optimistic revision
  (`stale`). Terms/privacy buttons appear in «حساب کاربری» only when text is published; final legal
  wording is the owner's (publication pending). Every publish is a new retained row.
- **Assets**: PNG/JPEG/WebP identified by header bytes and dimensions parsed from headers; SVG and
  everything else refused; banner ≤ 5 MB, sides 200–2560, ratio ≤ 4; bank icon ≤ 512 KB, 32–1024,
  ratio ≤ 2. Stored via `FileService` (private, checksum-verified). Admin previews through an
  authorized no-store sandboxed relay. An asset in use cannot be archived. Missing/archived banners
  fall back to text screens.
- **Dashboard image**: unchanged contract (wallet right, active services centre, referrals left from
  real data); only the caption title/welcome are editable. Final redesign is Phase 6.
- **Emoji**: Web toggles enabled/message/button availability, removes a custom mapping, resets, and
  switches the master flag through the existing audited domain service. New custom IDs can only be
  captured by the Telegram editor (trusted message entities); the Web cannot verify an ID.

## 8. RBAC and migration

New permission codes (registered only, **not granted to any role**; the installed owner has them via
`*`): `business_dashboard.read`, `reports.export`, `backups.read`, `backups.manage`, `backups.restore`,
`maintenance.manage`, `content.manage`. Bank icons use existing `payments.manage`, emoji
`bot_appearance.manage`. All B3 endpoints authorize before resolving objects (roleless admins get 403
on every route — covered by the existing fail-closed route test).

Migration 0023: audit action/target checks, config kinds `maintenance`/`content`, permissions,
`ix_order_settlement_time`, `report_exports` and `backup_policies` (append-only triggers),
`backup_runs`, `media_assets`. Downgrade refuses once any B3 history or grant exists.

## 9. Acceptance matrix (visible action → endpoint → permission → effect → test)

| Action | Endpoint | Permission | Effect | Test |
| --- | --- | --- | --- | --- |
| Open business dashboard / chart / top spenders | `GET /admin/business/*` | business_dashboard.read | read-only | `test_dashboard_kpis…`, `test_top_customers…`, `test_financial_aggregates_require…` |
| Profit statements, profit chart, profit report/export | `GET /admin/business/dashboard`, `sales-series`, `/admin/reports/profit` | business_dashboard.read (+reports.export) | read-only (+audited export) | `tests/test_phase5b3_profit.py` |
| Filter report rows | `GET /admin/reports/{key}` | family | read-only | `test_report_rows_filters_and_exports`, `test_report_registry_columns_match_queries` |
| Export CSV/XLSX | `POST /admin/reports/{key}/export` | family + reports.export | file + `report_exports` + audit | same; `test_export_row_limit_is_explicit`, `test_formula_injection…`, BFF test |
| Save backup policy | `POST /admin/backups/policy` | backups.manage | new policy row + audit | backup tests |
| Back up now | `POST /admin/backups` | backups.manage | queued run → worker | `test_backup_api_permissions…` |
| Download | `GET /admin/backups/{id}/download` | backups.manage | stream + audit | same + BFF test |
| Verify for restore | `POST /admin/backups/{id}/verify` | backups.restore | read-only + audit | same |
| Delete archive (typed name) | `POST /admin/backups/{id}/delete` | backups.manage | file removed, run `deleted` + audit | same |
| Maintenance on/off, message | `POST /admin/maintenance` | maintenance.manage | new config row + audit; bot + auto-renew | `test_maintenance_save…`, middleware tests, emergency test |
| Save auto-renew | `POST /admin/auto-renew/settings` | auto_renew.manage | new renewal settings row | existing auto-renew tests |
| Save channels / guides | existing POSTs | channels.manage / guides.manage | new config rows | existing D.1/4-A tests + web validation |
| Save/reset bot text, preview | `POST /admin/content/texts/{slot}`, `/preview` | content.manage | new content row + audit; bot screens | `test_content_texts_render_safely_and_reset` |
| Upload/archive banner, choose slot | `/admin/assets`, `/admin/content/banners/{slot}` | content.manage | asset + audit; bot banner | `test_banner_assets_bank_icons…` |
| Upload bank icon, link to bank | `/admin/assets`, `/admin/payments/banks/{id}/icon` | payments.manage | `banks.icon_asset_id` + audit | same |
| Emoji master/toggles/remove/reset | `/admin/bot-appearance/*` | bot_appearance.manage | registry + events | `test_web_emoji_management_uses_registry` |

## 10. Settings register follow-up (no stealth scope)

See `docs/ADMIN_SETTINGS_REGISTER.md` §Phase 5-B3. Explicitly **not** implemented, with reasons:
wallet top-up bonus tiers (Q34 — no tier model; owner must define tiers/caps/cash-vs-promo), F16
checkout acknowledgment (checkout phase; needs server-side counter), manual SMS↔payment linking and
raw SMS browser (sensitive; existing review contract), abuse thresholds (Q63 — owner policy),
campaigns/lotteries (Q46), non-buyer/reseller broadcast segmentation (Q51), Admin login throttling
(release hardening; no trusted client-IP source), data retention/erasure deadlines (legal input),
Telegram button colours beyond the existing supported `style`, Q-T1/Q-T2/Q-T3 unchanged.

## 11. Verification

Recorded in §12 after the final run (exact commands, counts and CI URL on the final SHA).
Browser checks are emulation only; no physical Android/iPhone/Telegram client was used. No production
data, Telegram send, PasarGuard call, real backup/restore, deployment, PR or merge was performed.

## 12. Verification record

Code head verified: `71c9708a93f2d0d9690ae660e3e1e76b0c725ffe` (owner-approved net profit). Later
commits on this branch are documentation only.

Local (PostgreSQL 17 test database, `TEST_DATABASE_URL` set as in README):

| Check | Command (from `backend/`, the repo root, or `apps/admin/`) | Result |
|---|---|---|
| Full backend suite | `uv run pytest -q -p no:cacheprovider` | 1478 passed (1473 before profit + 5 profit tests) |
| Profit + B3 focused | `uv run pytest -q tests/test_phase5b3_profit.py tests/test_phase5b3_reports.py tests/test_phase5b3_content.py tests/test_admin_core.py tests/test_refunds.py` | 94 passed |
| Backend static | `uv run ruff format --check .`, `uv run ruff check .`, `uv run mypy src` | clean |
| Admin web | root: `npm run lint`, `npm run typecheck`, `npm run build`, `npm run test --workspace=@flexvpn/admin` | clean / clean / built / passed |
| Browser (emulated mobile + desktop) | `node tests/b3-visual.mjs` against the production build | 80 checks + flows passed |

GitHub Actions (Foundation workflow: backend, web, containers):

- #128 (docs) — success — https://github.com/azumirax/flexvpn./actions/runs/38162081188
- #129 / #130 on `9c8ba0c` — success — https://github.com/azumirax/flexvpn./actions/runs/38162916693 ,
  https://github.com/azumirax/flexvpn./actions/runs/38163795221
- #131 (push) / #132 (pull_request) on `71c9708` — success —
  https://github.com/azumirax/flexvpn./actions/runs/38165344468 ,
  https://github.com/azumirax/flexvpn./actions/runs/38165346871

Not exercised: physical Android/iPhone/Telegram clients, production data, live Telegram sends,
PasarGuard, real backup/restore of production, deployment.
