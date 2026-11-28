<h1 align="center">FlexVPN</h1>

<p align="center">
  <strong>A self-hosted Telegram platform for selling and managing VPN subscriptions</strong><br>
  Native Telegram bot · payment-only Mini App · Flex OS management app · PasarGuard integration
</p>

<p align="center">
  <a href="https://github.com/azumirax/flexvpn./actions/workflows/ci.yml"><img alt="Foundation CI" src="https://github.com/azumirax/flexvpn./actions/workflows/ci.yml/badge.svg?branch=main"></a>
  <a href="https://github.com/azumirax/flexvpn./actions/workflows/installer.yml"><img alt="Installer CI" src="https://github.com/azumirax/flexvpn./actions/workflows/installer.yml/badge.svg?branch=main"></a>
</p>

<p align="center"><strong>English</strong> · <a href="README.fa.md">فارسی</a></p>

---

FlexVPN runs a VPN subscription business from Telegram. Customers buy, renew and manage their
services inside native Telegram chats; payment happens in a small payment-only Mini App; the
owner and authorized admins manage everything in **Flex OS**, a Persian right-to-left Telegram
Mini App. Every server installation is an independent instance with its own bot, owner,
database, payment cards, provider credentials, domains and backups — not a shared SaaS.

> **Release status: pre-release.** No stable release or license has been published yet, and the
> repository is private. The owner decides publication and licensing (see
> [Release readiness](#release-readiness)). Nothing in this repository has been verified on a
> production server; live Telegram, bank and PasarGuard checks are owner steps.

## Contents

[Highlights](#highlights) · [How it fits together](#how-it-fits-together) ·
[Quick start](#quick-start) · [Server management](#server-management) ·
[Security](#security-and-privacy) · [Documentation](#documentation) ·
[Development](#development) · [Release readiness](#release-readiness) · [License](#license)

## Highlights

**Telegram bot (customers)**
- First-start welcome, then a dashboard with a live image: wallet, active services, referrals.
- Store by category → plan; purchase, gift and renewal orders; renewal carries unused traffic
  forward and replaces the time with the new plan's duration.
- My Services: usage, expiry, subscription link and QR, device guides, label, link rotation,
  permanent deletion, opt-in auto-renew.
- Wallet with cash and promotional balances, card-to-card top-ups, optional tiered bonus and
  cash transfers by numeric Telegram ID (all off until configured).
- One-level referrals, free test offers, support tickets, required channels, maintenance mode.

**Payment-only Mini App** — exact unique amount and destination card with one-tap copy,
countdown, receipt upload, review status, late-payment path and support hand-off. No account,
wallet or service dashboard, by design.

**Flex OS (Admin)** — Telegram Mini App sign-in, fine-grained roles, payment review queue,
SMS-assisted matching (Android SMS gateway), refunds, catalog, inventory, PasarGuard provider,
customers, support inbox, broadcasts, reports with net profit, content, emoji and backups.

**Money and safety** — integer rial accounting with an immutable, balanced ledger;
decide-once payment reviews; unique-amount reservations; idempotent provisioning; provider
changes off until you enable them.

**Operations** — a guided installer that checks the server first and never disturbs other
services, and an English-only `flexvpn` manager for status, logs, diagnostics, backups,
restore, updates, repair and uninstall.

<p align="center">
  <img src="docs/assets/installation/admin-dashboard-desktop.png" width="720" alt="Flex OS Admin dashboard with synthetic data"><br>
  <sub>Flex OS dashboard (real build, synthetic data)</sub>
</p>

## How it fits together

![Architecture: HTTPS reverse proxy in front of an isolated Docker Compose project with admin, payment, api, bot, worker, PostgreSQL and Redis](docs/assets/installation/architecture.svg)

| Component | Technology |
| --- | --- |
| API, bot, worker | Python 3.12, FastAPI, aiogram 3, Celery with beat, SQLAlchemy 2, Alembic |
| Data | PostgreSQL 17, Redis 8 |
| Flex OS and Payment Mini App | Next.js, TypeScript, Persian RTL, London Blue design |
| Deployment | Docker Compose, one project per instance; Caddy or Nginx in front; host ports on 127.0.0.1 only |
| Server tools | Python standard library (system Python 3.10+), Bash entry points |
| VPN provider | PasarGuard Panel v5.4.1 adapter ([contract](docs/PASARGUARD_CONTRACT.md)) |

## Quick start

**Requirements:** Ubuntu 22.04 or 24.04 LTS (amd64), 2 GB RAM (4 GB recommended), 10 GB free
disk, `sudo`, two DNS names for the Admin and payment apps, a bot from @BotFather and your
numeric Telegram ID. Docker and Compose are installed for you if missing — only with your approval.

1. **In Telegram:** create the bot in @BotFather, **open it with the owner account and press
   START**, and note your numeric user ID. A bot cannot message anyone who never started it.
2. **On the server:**

   ```sh
   git clone https://github.com/azumirax/flexvpn..git
   cd flexvpn.
   sudo bash scripts/preflight.sh      # optional: read-only server check
   sudo bash scripts/install.sh
   ```

   The repository name ends with a period. While the repository is private, `git clone` needs
   GitHub credentials with access.
3. **Follow the prompts.** The installer checks the server, lists any software it proposes to
   install, asks for the token (hidden), owner ID, domains and HTTPS mode, shows a redacted
   summary, and changes nothing until you confirm. Interrupted? `sudo bash scripts/install.sh --resume <instance>`.
4. **Verify:** `sudo flexvpn status`, then send `/start` to your bot and open the Admin from it.

Full illustrated guide: **[English](docs/installation/README.md)** ·
**[فارسی](docs/installation/README.fa.md)** · First real installation checklist (Persian):
**[Ubuntu 24.04](docs/installation/FIRST_INSTALL_UBUNTU_24.04.fa.md)**

### Existing servers

Already running Xray/3x-ui, PasarGuard/Marzban, Nginx, Caddy, Traefik, PostgreSQL or other
containers? The installer was built for that: it reports exactly which port, domain, project
or volume would be shared, proposes a free alternative, adds only a scoped site file to an
existing Caddy or Nginx after validating it, can serve on another HTTPS port when 443 is taken,
and never stops, removes or reconfigures anything it did not create.
See [Installing on a busy server](docs/installation/README.md#15-installing-on-a-busy-server).

## Server management

`sudo flexvpn` opens an English-only menu for the installed instance; every item is also a
command:

```text
sudo flexvpn status | doctor | logs [service] [--follow|--errors]
sudo flexvpn start|stop|restart [service]
sudo flexvpn config show | set-ports | proxy-apply | set-pasarguard | provider-mutations enable
sudo flexvpn bot status | check | test-message | open | close | rotate-token | switch-bot
sudo flexvpn backup create | list | verify | export     sudo flexvpn restore <id>
sudo flexvpn update --check | --dry-run                 sudo flexvpn repair
sudo flexvpn uninstall [--purge] [--dry-run]
```

<p align="center">
  <img src="docs/assets/installation/terminal-manager-menu.svg" width="560" alt="The flexvpn interactive menu">
</p>

- **Backups** include the complete database, receipts, bot configuration and private settings,
  verified by checksum and `pg_restore --list`. Restores are never automatic and keep a
  safety copy. → [Backups and restore](docs/installation/README.md#12-backups-and-restore)
- **Updates** come only from the official repository, forward only, with a verified
  pre-update backup and a health gate. → [Updates](docs/installation/README.md#13-updates)
- **Uninstall** removes the application and keeps data by default; a full purge needs the typed
  instance name. → [Uninstalling](docs/installation/README.md#14-uninstalling)

## Security and privacy

- Secrets live only on the server: `instance.env` (0600), the private configuration volume and
  private file storage — never in Git, command lines or logs. The repository ships placeholders only.
- Bank cards, receipts and customer data stay on your server; the manager shows counts and
  masked values only.
- PostgreSQL and Redis are never published; the API is public only for `/webhooks/sms/*`.
- Admin access is a verified Telegram identity plus server-side roles; usernames prove nothing.
- Provider changes, wallet top-ups, bonuses and transfers stay off until you enable them.

Report vulnerabilities privately: see [SECURITY.md](SECURITY.md).

## Documentation

| Topic | English | فارسی |
| --- | --- | --- |
| Installation guide | [docs/installation/README.md](docs/installation/README.md) | [docs/installation/README.fa.md](docs/installation/README.fa.md) |
| Troubleshooting | [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) | [docs/TROUBLESHOOTING.fa.md](docs/TROUBLESHOOTING.fa.md) |
| FAQ | [docs/FAQ.md](docs/FAQ.md) | [docs/FAQ.fa.md](docs/FAQ.fa.md) |
| Configuration reference | [docs/CONFIGURATION.md](docs/CONFIGURATION.md) | |
| Documentation index | [docs/README.md](docs/README.md) | |
| Product specification | [FLEXVPN_SPEC.md](FLEXVPN_SPEC.md) | |
| Architecture | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | |
| Implementation status | [docs/IMPLEMENTATION_STATUS.md](docs/IMPLEMENTATION_STATUS.md) | |
| Manual installation without the installer | [docs/DEPLOYMENT_MANUAL.md](docs/DEPLOYMENT_MANUAL.md) | |

## Development

```sh
docker compose up -d --build --wait db redis api worker admin payment   # local stack
cd backend && uv sync --frozen && uv run pytest -q                        # backend tests
npm ci && npm run lint && npm run typecheck && npm run build              # web apps
python3 -m pytest -q scripts/installer/tests                             # server tools
```

The local Compose file is for development only (fixed local password, loopback ports). Full
instructions — disposable test databases, migrations, checks, browser checks and conventions —
are in [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) and [CONTRIBUTING.md](CONTRIBUTING.md).
Contributors must read [AGENTS.md](AGENTS.md) and the [specification](FLEXVPN_SPEC.md).

## Release readiness

| Item | State |
| --- | --- |
| Features of the agreed scope | implemented and verified locally; live checks pending ([Phase 6 checkpoint](docs/PHASE6_CHECKPOINT.md)) |
| Installer, preflight, `flexvpn` manager | implemented; verified in disposable environments and CI ([checkpoint](docs/PUBLIC_RELEASE_CHECKPOINT.md)) |
| Stable release / tags | none published yet |
| Repository visibility | private (owner decision) |
| License | **not chosen yet** (owner decision) |

Changes: [CHANGELOG.md](CHANGELOG.md) · Support: [SUPPORT.md](SUPPORT.md) ·
Contributing: [CONTRIBUTING.md](CONTRIBUTING.md)

## License

No license has been granted yet. Until the owner publishes one, all rights are reserved and
the code may not be redistributed. Suggested GitHub "About" text and topics are listed in
[docs/PUBLIC_RELEASE_CHECKPOINT.md](docs/PUBLIC_RELEASE_CHECKPOINT.md).
