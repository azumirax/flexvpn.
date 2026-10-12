# Changelog

All notable changes are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions will follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html) once releases are published.
No release has been tagged yet.

## [Unreleased]

### Added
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
- Installed instances trust `X-Forwarded-*` from their own Docker network gateway so SMS
  webhooks proxied over HTTPS are accepted (plain HTTP is still refused).
- Generated Nginx sites add an IPv6 listener only when the host supports IPv6.

Earlier development (Phases 1–6: bot, payment Mini App, Flex OS, payments, SMS matching,
wallet, referrals, refunds, PasarGuard provider, backups) is documented in the checkpoint files
under [docs/](docs/README.md).
