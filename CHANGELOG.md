# Changelog

All notable changes are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions will follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html) once releases are published.
No release has been tagged yet.

## [Unreleased]

### Added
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
