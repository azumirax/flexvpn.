# Changelog

All notable changes are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions will follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html) once releases are published.
No release has been tagged yet.

## [Unreleased]

### Performance
- Issue #102: the bot reads Home's repeated checks (customer status, configuration, wallet) once
  per screen transaction (`transaction_memo.py`; never across a flush, rollback or commit) and
  takes chat-retention times from the statement it already runs: 29.5 → 24.6 SQL statements
  and 5.38 → 4.79 connection checkouts per reply. brand_guard's code/pre scan is linear in the
  number of openers. Results: `docs/performance/ISSUE102_RESULTS_2026-11.md`.
- Load harness: latency counts from when an update was queued, late replies are told apart from
  extra messages, an open-loop (Poisson) mode with a primed customer pool.
- Bot: aiogram's parametrized `Response[...]` reply models are built once per process
  (`telegram_bot/response_types.py`). Pydantic held them only weakly and rebuilt them about 14%
  of the time. Measured on 3 cores: −20% stack CPU at 10 active customers, −15.5% at 50,
  +20% replies per second at saturation.
- brand_guard: an exact trigger-character pre-check, a bounded C-speed skeleton fold, and a
  linear protected-span scanner with results identical to the former alternation regex. That
  regex could back-track polynomially; it is replaced. Name-regex runs per reply are halved;
  the checks themselves are unchanged.
- Load, soak, database-size and failure-recovery harness in `scripts/loadtest/`. Results are
  in `docs/performance/LOAD_AND_STABILITY_2026-11.md`.

### Security
- Public-release audit (2026-11-28): the private PasarGuard *test*-panel hostname was replaced
  by the reserved placeholder `panel.example.com` in `e2_live.py` and the Phase 3-E.3 checkpoint
  (history rewrite prepared separately; see `docs/archive/PUBLIC_RELEASE_CHECKPOINT.md` §7).
- New `Secret scan` workflow: gitleaks (pinned, checksum-verified) over the full git history and
  the working tree on every push and pull request; exceptions are exact synthetic test lines
  only (`.gitleaks.toml`, `docs/SECRET_SCANNING.md`).
- `.gitignore` also refuses installer answer files, logs, database exports, archives, private
  keys and credential stores, payment evidence and local tool state.
- Dependencies: Next.js 16.4.3 → 16.4.6 (seven moderate advisories, GHSA-mfr8-8qww-v76h and
  others; `next build` refuses affected versions); aiohttp 3.14.3 → 3.14.5, certifi and
  opentelemetry-api to patched releases (lockfile only); Pillow 12.3 → 13.0 (`pillow>=13,<14`;
  42 advisories); typescript-eslint 8.74 / minimatch 11.0.9 (GHSA-g3hv-75wg-m249, lint only).
  `pip-audit` and `npm audit` now report no known vulnerability.
- Base images: python 3.12.16-slim, node 24.22.3-bookworm-slim, postgres 17.12-alpine, redis
  8.0.6-alpine (same majors; HIGH/CRITICAL image findings reduced, see
  `docs/archive/PUBLIC_RELEASE_CHECKPOINT.md` §8).
- `e2_live` (developer-only PasarGuard harness) reads the approved test-panel origin from
  `FLEXVPN_E2_APPROVED_TEST_ORIGIN`, which must equal the slot-1 origin exactly; it never follows a
  production slot on its own. All earlier guards are kept.
- CI: the negative assertions of the Installer workflow (`! cmd`) did not fail the job under
  `set -e`; they are now explicit checks. New `Dependency audit` workflow (pip-audit, npm audit,
  weekly) and `Installer lifecycle` workflow (on installer changes to `main` and on demand;
  anonymous clone, prerequisites, interrupted and resumed install, health, restart, repair,
  backup/export/restore, update, server migration, removal and purge on Ubuntu 24.04 and
  22.04). The secret scan prints redacted locations.

### Added
- Issue #102 (owner decisions 2026-11-29): a multi-process bot (`FLEXVPN_BOT_WORKERS`, default
  `auto` = usable CPUs − 1, at least 1, bounded by memory and the PostgreSQL connection budget;
  a number; or `single`). One receiver/supervisor confirms updates to Telegram only after Redis
  wrote them to its append-only file; workers keep per-chat order through leases; queued
  updates survive worker, receiver and Redis restarts and worker-count changes; streams, keys
  and the dead-letter list are bounded. Telegram limits (private chat 1/s, group 20/min, the
  bulk 30/s lane) are shared by every process through Redis; an interactive reply is repeated
  once after a 429 only when `retry_after` ≤ 5 s, its screen is unchanged and no newer update
  came from that chat.
- Issue #102: data retention (migration `0044`, `flexvpn.data_retention` every 10 minutes):
  provider observations and usage snapshots keep each service's latest valid state and every
  row that evidence refers to (first connection, renewal, top-up, refund, revocation); a
  database trigger refuses any other delete even with the retention flag set. The first backlog
  cleanup waits for a succeeded backup, which is held for 30 days. Expired payment-page
  sessions are removed 30 minutes after their session and `initData` age ended.
- Issue #102: ended services (migration `0045`, spec §2.0 amendment): when traffic or validity
  ended and the service was not renewed, up to three reminders (default at the end, day 3,
  day 6) with a buy button, then removal through the provider after 7 days (Flex OS ›
  Notifications › Service end: on/off, days, reminder count, times, texts, button text). Never
  after an admin disable, a customer block, a provider error or an unknown state; stopped by
  any renewal, payment, top-up, refund, auto-renew or open provider operation; financial
  records and test-repeat records are kept. Services that ended before the upgrade start their
  grace at the upgrade, spread over a day.
- Issue #102: `flexvpn watch` (systemd timer every 5 minutes, installed by install/update):
  owner alerts for disk use (80/90/95%), failed or stale backups, stopped or unhealthy
  containers, restarts (3 per hour), bot heartbeat, workers and backlogs. One alert, a daily
  reminder and one recovery message; state survives restarts and Telegram outages.
- Issue #102: after a healthy `flexvpn update`, the 3 newest pre-update and 3 newest
  pre-restore backups stay and older ones are removed; manual backups and those an unfinished
  operation refers to are never removed. Old images of this instance are removed except the
  current and previous healthy version; no global prune.
- `docs/installation/FIRST_INSTALL_UBUNTU_24.04.fa.md`: step-by-step Persian guide for the first
  real installation (resources, DNS, firewall, anonymous clone check, every wizard question,
  health checks, PasarGuard, SMS gateway, backup, test purchase and renewal, opening sales).
- Issue #84 (owner decision 2026-11-09): `sudo flexvpn bot switch-bot` moves an installation to a
  different bot. The new token is read hidden and checked with `getMe` and a test message to the
  owner (the owner's only step is `/start` in the new bot; nothing changes if it fails). Only
  the token, bot ID and username change, and only the API and bot restart; the previous token is
  restored if the new bot does not start. No database change. `rotate-token` is unchanged.
- Issue #83 (owner revision 2026-11-04): PasarGuard compatibility per connection and capability
  with no version lock. The reported version is metadata only: purchases, renewals, test grants,
  manual services and every other write run normally on any version, with their existing
  safeguards. Only a real failure (panel rejection 400/422, missing scope 403, or a write response
  that does not match the contract) restricts that one capability on that one panel (a rejected
  create only for that plan version; the group's other plans keep selling), with one
  admin notice and an audited «رفع محدودیت». The API check and the group sync are separate (own
  buttons, times and errors); a group removed from the panel stops only its own plans, with one
  notice per removal and return, history kept. Rotated keys in the same slot are noticed through a
  48-bit keyed digest. 403/429 handled distinctly (`Retry-After`). Migration 0042.
- Stage 5 (owner decisions 2026-11-02, spec §6.3), backend, API and BFF; the Admin screens
  come in stage 6: correct a card's holder name or replace a card whose number changed,
  keeping the old card and its history (G1); copy or move an SMS mapping without re-typing
  the account digits (G2); archive and restore unassigned roles (G4); reverse one mistaken
  manual cash or promotional credit exactly (G5); restore and rename media (G9); refund
  receipts, provider-operation history and gift orders through the Admin proxy (G12, G13);
  chat retention times as an Admin setting, where an explicitly set environment variable
  still wins (5E). Migrations 0034–0037; `docs/ADMIN_CAPABILITY_MATRIX.md`.

### Changed
- Stage 4B (#50A, owner decision 2026-11-02, spec §4.8): status messages (trial/service ready,
  first connection, link changed, Admin "resolved" follow-ups) leave the chat 3 hours after
  delivery instead of 12 (`FLEXVPN_CHAT_STATUS_RETENTION_SECONDS` default 10800; an install that
  sets the variable keeps its value). The payment-rejection notice is still always delivered;
  its chat copy is removed 1 hour after delivery (`FLEXVPN_CHAT_REJECTION_RETENTION_SECONDS`,
  default 3600). Messages scheduled before the upgrade keep their time.
- Stage 4B (#50B): one status message per order and recipient. Payment accepted, a follow-up
  («پرداخت شما تأیید شده است؛ ساخت سرویس نیازمند پیگیری است») and the final result («سرویس …
  آماده شد», renewal or gift delivered) edit the same message; a message the customer deleted is
  replaced once. Gift buyer and recipient keep separate messages. The final successful state
  leaves the chat 3 hours after it was confirmed. Migration `0033_order_status_notices`.
- Stage 4B (#50C): phone connectivity notices are two or three short lines (device and state,
  last contact and detection time, outage count); episode logic is unchanged.
- Stage 4A (#51): shorter checkout. «خرید سرویس» lists the categories; the plan screen and the
  renewal preview carry the payment buttons (full card-to-card first, cash right below with the
  card remainder when it is not enough, other sources after); one tap creates the order and
  either completes a wallet purchase or shows the payment page button. Each screen's amounts are
  stored server-side and re-validated before any hold: a changed price, plan or balance asks
  for a fresh choice. Migration `0032_checkout_offers`.
- P5 Part 3: a newly published plan or TestOffer "gig" is 1 GiB (1,073,741,824 bytes), what
  PasarGuard shows as 1 GB; existing versions, orders and services keep their bytes and their
  decimal cost basis. Traffic is shown in binary units everywhere (a legacy 30 GB plan reads
  27.94 گیگ). Home buttons are «سرویس‌ها» and «کیف پول». New payment destinations are bank cards
  only (16 digits + Luhn; a mobile number, account number or IBAN is refused), and new purchase
  and top-up attempts are quoted on active card destinations only; stored account/IBAN
  destinations keep serving their existing attempts and SMS reconciliation. Publishing a version never re-enables a disabled plan unless explicitly requested.

### Fixed
- P5 Part 3: a new plan could be published but never sold (products start disabled and the
  catalog page had no product state control). `flexvpn status` no longer reports "no polling
  confirmation" for a healthy bot that has run longer than 30 minutes (10-minute heartbeat).

### Added
- P5 Part 3: per-installation commercial brand (Admin › Settings › Brand, installer question
  `brand_name`) used by the bot (`{{brand}}` texts, `{brand}` notifications), the Home image
  wordmark, the Admin and the payment Mini App; the bot's Telegram display name and
  descriptions change only through an owner-confirmed sync that reads the values back.
  Routine bot messages (service deleted, ready/first-connection notices, QR, input errors,
  replaced screens, processed inputs) are removed after a short window
  (`FLEXVPN_CHAT_SHORT_RETENTION_SECONDS`, `FLEXVPN_CHAT_STATUS_RETENTION_SECONDS`); money,
  receipts, support, warnings and failures are kept. Catalog product state control and
  readiness reasons; default service names are the plan/TestOffer name. Migration
  `0027_p5_part3`. Manager 1.2.0.
- P5 Part 1: new `ops` service (`python -m flexvpn.ops`), the single PasarGuard executor.
  It wakes on commit-time PostgreSQL notifications (5 s recovery sweep), keeps one keep-alive
  HTTPS pool per panel, and runs provider writes and status polls in separate bounded slots.
  A trial, admin-created service, paid order or link rotation no longer waits for one or two
  60-second worker cycles. New provider accounts get an 8-character random username checked
  against the database and the panel before the only create request; existing accounts keep
  their names. Status polls follow the service state (On Hold about every minute, active
  every 2.5-3.5 minutes, expired/disabled every 30 minutes, failures back off) and a
  customer status refresh backend reads the panel on request (button in Part 2). Urgent
  Telegram notices have their own lane ahead of broadcasts. Migration `0026_p5_ops_engine`.
  **Upgrading with an older manager:** `ops` starts with the worker automatically; afterwards
  run `sudo flexvpn repair` once so the new manager labels and manages it like the other
  services.
- P4 installer wizard: one question at a time with parts and progress, short help, defaults,
  `<` Back to every pre-apply question (optional, conditional and hidden ones included), `?`
  help, numbered review with edit and re-validation of dependent answers; secrets are kept or
  replaced without being shown. Missing prerequisites are installed only after Apply on the
  review (unattended: `--accept-prerequisites`, as before). Narrow terminals, SSH and `NO_COLOR`.
- P4 Admin Back: one history-aware Back for the topbar, in-page links, browser/Android Back and
  Telegram's BackButton (no loops, deep links fall back to the parent list, refresh keeps the
  position); in-page editors own a history entry so Back closes them first; unsaved-change
  guards on every editor and detail form; desktop Back next to the breadcrumb.
- Telegram bot P2 presentation: Home dashboard image only on Home (photo screens are replaced,
  never caption-edited), redesigned dashboard and service card with clear Latin digits,
  structured Persian RTL screens, Admin-mappable Premium emoji across the bot (17 new semantic
  keys), official button colours, native popup for required-channel membership, and optional
  Rich Messages (`/rich`, `/classic`; classic HTML stays the default). Migration
  `0025_p2_presentation`. See `docs/TELEGRAM_PRESENTATION.md`.
- Guided server installer (`scripts/install.sh`) with a read-only preflight
  (`scripts/preflight.sh`): checks the operating system, resources, ports, existing Docker
  projects, web servers and VPN panels; installs Docker, Compose or Caddy only after approval;
  wizard with hidden bot token, owner ID, domains, ports and proxy mode; redacted summary;
  resumable phases; health verification.
- Isolated per-instance deployment: Compose project `flexvpn-<instance>`, labelled resources,
  generated secrets in `instance.env` (0600), loopback-only ports, scoped Caddy or Nginx site
  file validated before reload, or manual proxy mode.
- English-only `flexvpn` server manager with a menu and commands for status, start/stop/restart,
  logs, doctor, config, bot, provider, payments, backup, restore, update, repair, uninstall
  and help.
- Verified backups (database, private files, configuration and settings) with export/import,
  guarded restore with a pre-restore safety copy, and server migration restores.
- Updates from the official repository only: fast-forward, verified pre-update backup,
  transactional migrations, health gate and maintenance mode.
- Two-level uninstall: application only (data kept, `repair` restores it) or guarded purge.
- Backend: `flexvpn.bootstrap --stdin` and `--rotate-token` (same bot only);
  `flexvpn.bot_content enable-bot|disable-bot|status` for maintenance.
- Bilingual (English/Persian) README, illustrated installation guides, troubleshooting and FAQ;
  configuration reference, development guide, security, support and contribution policies.
- `Installer` CI workflow: lint, tests and a real installation on a disposable runner.

### Fixed
- Caddy: `/etc/caddy/flexvpn.d` created under a restrictive umask (or tightened later) was not
  readable by the `caddy` account, so Caddy silently served no FlexVPN sites until a manual
  `chmod 755`. Install, update and repair now repair only FlexVPN's directory and site files,
  validate the configuration as the Caddy account, confirm both sites are loaded, keep the
  Caddyfile's own mode and owner, and `flexvpn doctor` reports the access.
- Caddy: when a validated configuration failed to reload, or reloaded without the FlexVPN sites,
  the new files stayed on disk and broke Caddy (and every other site) on its next restart. The
  previous Caddyfile, site file and manifest are now restored and Caddy is reloaded with them.
- PasarGuard connection URLs with a path (`/dashboard/`, `/api`) are refused by the Admin form,
  the backend and the installer; only the panel address (optionally with a port) works.
- Installed instances trust `X-Forwarded-*` from their own Docker network gateway so SMS
  webhooks proxied over HTTPS are accepted (plain HTTP is still refused).
- Generated Nginx sites add an IPv6 listener only when the host supports IPv6.
- Admin and payment Mini App sign-in rejected every real Telegram client with 401: the Mini App
  `user` field (WebAppUser) has no `is_bot`, but it was parsed with the Bot API `User` model,
  which requires it. Test fixtures now use the real client payload shape.
- Admin Mini App in Telegram Web: the framed app now receives its session as a partitioned
  (CHIPS) `SameSite=None` cookie, because browsers refuse `SameSite=Strict` cookies inside
  the `web.telegram.org` frame. Native Telegram clients keep `SameSite=Strict`.

Earlier development (Phases 1–6: bot, payment Mini App, Flex OS, payments, SMS matching,
wallet, referrals, refunds, PasarGuard provider, backups) is documented in the checkpoint files
under [docs/](docs/README.md).
