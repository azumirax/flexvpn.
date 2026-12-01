# Installing FlexVPN on your server

**English** · [فارسی](README.fa.md)

This guide takes you from a Linux server — empty or already running VPN panels, proxies
and websites — to a verified, running FlexVPN instance managed with the `flexvpn` command.
It is written for operators who can use SSH and copy commands; you do not need to know Docker.

> **Pictures in this guide.** Terminal images are rendered verbatim from real runs of the
> installer and manager in disposable test servers with synthetic values (fake bot tokens,
> reserved `.example` domains). Diagrams and the Telegram drawing are labelled illustrations.
> Admin screenshots come from the real Flex OS build with synthetic data. Nothing here shows a
> real server, real Telegram account or real payment.

## Contents

1. [What you get](#1-what-you-get)
2. [Requirements](#2-requirements)
3. [Prepare the Telegram bot (before installing)](#3-prepare-the-telegram-bot-before-installing)
4. [Prepare two domain names](#4-prepare-two-domain-names)
5. [Get the code](#5-get-the-code)
6. [Run the read-only server check](#6-run-the-read-only-server-check)
7. [Run the installer](#7-run-the-installer)
8. [Verify the installation](#8-verify-the-installation)
9. [First steps in Telegram and the Admin](#9-first-steps-in-telegram-and-the-admin)
10. [Optional features, enabled deliberately](#10-optional-features-enabled-deliberately)
11. [Daily operation with `flexvpn`](#11-daily-operation-with-flexvpn)
12. [Backups and restore](#12-backups-and-restore)
13. [Updates](#13-updates)
14. [Uninstalling](#14-uninstalling)
15. [Installing on a busy server](#15-installing-on-a-busy-server)
16. [Unattended installation (advanced)](#16-unattended-installation-advanced)
17. [What was verified and what was not](#17-what-was-verified-and-what-was-not)

Problems at any step: [Troubleshooting](../TROUBLESHOOTING.md) · [FAQ](../FAQ.md) ·
recovery commands are in [§11](#11-daily-operation-with-flexvpn), [§12](#12-backups-and-restore)
and [§14](#14-uninstalling).

---

## 1. What you get

![FlexVPN architecture: an isolated Compose project with admin, payment, api, bot, worker, PostgreSQL and Redis behind an HTTPS reverse proxy](../assets/installation/architecture.svg)

*Diagram: one installation = one isolated instance with its own bot, owner, database, files,
domains and backups.*

| Part | What it is |
| --- | --- |
| Telegram bot | Customers buy, renew and manage services in native Telegram messages |
| Payment Mini App | A payment-only page opened from the bot for an existing order |
| Flex OS Admin | The management app, opened from the bot by the owner and authorized admins |
| Worker | Payment matching, expirations, backups and provider jobs |
| PostgreSQL + Redis | Private to this instance; never published on the host |
| `flexvpn` | An English-only command-line manager for this server |

Several independent instances can run on one server (for example `main` and `shop`): each has
its own Compose project `flexvpn-<instance>`, volumes, directory, loopback ports and bot.

## 2. Requirements

### Required

| Item | Requirement | Notes |
| --- | --- | --- |
| Operating system | **Ubuntu 22.04 or 24.04 LTS** | The automatic prerequisite installation was tested on both in disposable containers. Other Linux systems: allowed with a warning **only** if Docker Engine and Compose are already installed; untested. |
| CPU | amd64 (x86-64), 2 cores recommended | arm64 is accepted with a warning: all images are multi-architecture but this release was not tested on arm64. |
| Memory | 2 GB minimum, **4 GB recommended** | Measured: one idle instance used about 1.0–1.1 GiB across its containers (worker ≈ 0.5 GiB). Image builds need extra memory. |
| Disk | **10 GB free** to install, 20 GB recommended | Measured on a GitHub runner: installation (images, build cache, Caddy) used about 3.6 GB. After installation `flexvpn doctor` expects 2 GB free (5 GB recommended) for backups and updates. |
| Access | SSH and `sudo` | The installer must run as root (`sudo`), because it controls Docker. |
| Network | Outbound HTTPS to GitHub, Docker Hub, the Ubuntu archive, `download.docker.com` and `api.telegram.org` | Telegram must be reachable from the server for the bot to work. |
| Telegram | A bot created in @BotFather and its token; your numeric Telegram user ID | See [§3](#3-prepare-the-telegram-bot-before-installing). |
| Domains | Two DNS names pointing to the server | See [§4](#4-prepare-two-domain-names). Telegram opens both web apps only over valid HTTPS. |

Python 3.10+ (present on Ubuntu Server), Git and `sudo` are needed to start the installer.
Docker Engine, the Compose plugin, curl and CA certificates are **checked and, with your
approval, installed** by the installer.

### Optional (can be added later)

| Item | Purpose |
| --- | --- |
| Android phone with *SMS Gateway for Android* (v1.77.0 verified) | Automatic matching of bank SMS to card-to-card payments. Without it every receipt is reviewed by an admin. |
| PasarGuard panel URL + API key | Automatic VPN account provisioning. Provider changes stay **off** until you enable them. |
| A second Telegram bot | Delivery of scheduled backup archives to a private chat. |

### Knowledge you need

Connecting with SSH, editing DNS records at your domain provider, and copying commands.
Everything else is asked by the installer with an explanation for each value.

## 3. Prepare the Telegram bot (before installing)

![Illustration: BotFather /newbot, pressing START in your new bot, finding your numeric ID](../assets/installation/telegram-preparation.svg)

*Illustration, not a Telegram screenshot.*

1. In Telegram, open **@BotFather**, send `/newbot`, choose a name and a username ending in
   `bot`. BotFather replies with a **token** like `123456789:AA...`. Keep it secret: anyone
   with it controls the bot. (For an existing bot: `/mybots` → your bot → *API Token*.)
2. **Open your new bot with the account that will own FlexVPN and press START** (or send
   `/start`). Telegram bots cannot start a private chat with someone who never started them,
   so without this step the bot can never message you. Nothing answers yet — that is
   expected: the bot replies only after the installation finishes.
3. Find your **numeric user ID** (digits only, for example `100000001`) — for example with a
   user-info bot. A `@username` is not an ID and is never used as proof of ownership.
4. Make sure **no other program uses this token** (an old bot script, another panel). Telegram
   delivers updates to only one consumer; two would conflict. If one does, stop it first or
   answer *No* when the installer asks whether to start the bot now.

The installer shows the same instructions and asks you to confirm before continuing:

![Installer notice asking to create the bot and press START before continuing](../assets/installation/terminal-telegram-notice.svg)

## 4. Prepare two domain names

Create two DNS records at your DNS provider, both pointing to the server's public IP address:

| Name (example) | Type | Value | Used for |
| --- | --- | --- | --- |
| `admin.your-domain.com` | A (and AAAA for IPv6) | server IP | Flex OS Admin and the SMS webhook |
| `pay.your-domain.com` | A (and AAAA for IPv6) | server IP | Payment Mini App |

- Use real names you control. Reserved names such as `*.example` can never get a certificate.
- DNS changes can take minutes to hours. The installer continues without DNS, reports
  "degraded", and `sudo flexvpn doctor` re-checks later.
- **The two origins are fixed after installation** (the first-install wizard refuses later
  changes), so choose names you will keep.
- If port 443 is already used by another program (for example Xray/REALITY), FlexVPN can serve
  on another HTTPS port such as `8443`; the origins then become `https://admin.your-domain.com:8443`.

## 5. Get the code

```sh
git clone https://github.com/azumirax/flexvpn..git
cd flexvpn.
```

> The repository name ends with a period: `flexvpn.`. The repository is public, so `git clone`
> and `flexvpn update` work without any GitHub account, token or SSH key. To confirm anonymous
> access: `GIT_TERMINAL_PROMPT=0 git -c credential.helper= ls-remote https://github.com/azumirax/flexvpn..git HEAD`

When releases are published, pin one before installing (`git checkout v1.2.3`). No release has
been published yet; until then the installer installs the exact commit you cloned, records it,
and later updates only to newer commits of the official repository.

## 6. Run the read-only server check

```sh
sudo bash scripts/preflight.sh
```

The preflight **never changes anything** (this is tested in CI by comparing the filesystem
before and after). It checks the OS and CPU, memory, disk and inodes, the package manager,
Docker and Compose, existing containers, Compose projects, volumes and networks, host ports
22/80/443/5432/6379/8000/3001/3002 and FlexVPN's planned loopback ports, reverse proxies,
VPN panels and other known services, the firewall, the target directory and existing
FlexVPN instances. Useful options: `--json` (machine-readable), `--offline`,
`--admin-domain`/`--payment-domain` (DNS check), `--instance-name`, `--api-port` etc.

![Preflight on a busy test server: Xray on 443, a PasarGuard-like panel on 127.0.0.1:8000, a host PostgreSQL; nothing conflicts](../assets/installation/terminal-preflight-busy-server.svg)

*Real output from a disposable busy test server. A detected service is never assumed to be
incompatible: the report names the exact shared resource and an alternative.*

## 7. Run the installer

```sh
sudo bash scripts/install.sh
```

![Installer flow: server check, prerequisites, Telegram and wizard, review, install](../assets/installation/install-flow.svg)

### Step 1 — server check
The same read-only preflight. It stops only for problems the installer must not work around
(for example an interrupted `dpkg`, a remote Docker context, too little disk).

### Step 2 — prerequisites
The installer lists exactly what is missing. **Nothing is installed at this point:** the list
appears again on the review screen and is installed only after you choose *Apply* there
(unattended runs need `--accept-prerequisites`). Software added by an earlier, cancelled run of
the installer is named separately; going back never uninstalls it. Docker Engine
and Compose come from **Docker's official repository**; its signing key fingerprint
(`9DC8 5822 9FC7 DD38 854A E2D8 8D81 803C 0EBF CD88`) is verified before it is trusted.
Nothing else is upgraded or removed. Everything installed is recorded so you always know what
FlexVPN added.

![Prerequisite plan and installation on a clean Ubuntu 22.04 test server](../assets/installation/terminal-prerequisites.svg)

*This test container had no systemd, so Docker had to be started by hand; on a normal Ubuntu
server Docker starts automatically and the installer continues.*

### Step 3 — Telegram and the configuration wizard
After the START notice ([§3](#3-prepare-the-telegram-bot-before-installing)), the wizard asks one
question at a time, grouped into parts, with progress (`[7/18]`), a short explanation, the
default in `[brackets]` and immediate validation. It works over SSH, in narrow terminals and with
`NO_COLOR`, and never echoes secrets.

| Key | Effect |
| --- | --- |
| Enter | accept the value in `[brackets]` (an earlier answer, or the proposed default) |
| `<` | go back to the previous question; every question, optional and conditional ones included |
| `?` | show the help for this question again |
| `-` | clear an optional answer |
| Ctrl+C | cancel; nothing has been changed |

Going back keeps every valid answer, so you move forward again with Enter. Hidden values (bot
token, PasarGuard API key, backup bot token) are never shown: when you return to one, Enter keeps
it and typing replaces it. Answers that depend on another one are asked again when it changes —
for example a different HTTPS mode or domain asks to confirm the port or certificate files, and a
new bot token re-checks the owner ID and the backup bot.

![Configuration wizard: instance, hidden bot token, owner ID, HTTPS mode and domains](../assets/installation/terminal-wizard-1.svg)

![Configuration wizard: local ports, safe start, bot start, SMS gateway, PasarGuard, backup bot, Telegram checks](../assets/installation/terminal-wizard-2.svg)

| Value | Required | Notes |
| --- | --- | --- |
| Instance name | yes | `main` by default; letters, digits, hyphens. A second installation needs another name. |
| Install directory | yes | `/opt/flexvpn/<instance>` by default |
| Bot token | yes | hidden input; refused if another FlexVPN instance on this server already uses the bot |
| Owner Telegram ID | yes | digits; the account that pressed START |
| Owner username | no | descriptive only |
| HTTPS integration | yes | Caddy (installed or existing), existing Nginx with your certificates, or manual — see [§15](#15-installing-on-a-busy-server) |
| HTTPS port | yes | 443, or e.g. 8443 when another program owns 443 |
| Admin and payment domains | yes | two different names |
| Loopback ports | yes | defaults 18000 (API), 13001 (Admin), 13002 (payment), or the next free ports |
| Maintenance mode at start | yes | recommended: customers see a maintenance message until you finish the setup; admins are unaffected |
| Start the bot now | yes | answer *No* if another program still uses the token |
| SMS gateway | no | informational now; devices are configured in the Admin |
| PasarGuard URL + API key | no | key is hidden; provider changes stay disabled |
| Backup bot token + chat ID | no | hidden token; must be a different bot |
| Telegram checks | no | with your permission: `getMe` (token valid?) and `getWebhookInfo` (another program using a webhook?) — never `getUpdates` |

The database password is generated (48 hex characters) and stored only in
`/opt/flexvpn/<instance>/instance.env` (mode 0600). The bot token is passed to the existing
first-install wizard on standard input and stored only in the instance's private configuration
volume — never in command lines, logs or Git.

### Step 4 — review
The installer checks your choices (Telegram token if you allowed it, ports, paths, existing
instances and domains — all read-only) and shows a numbered, redacted review with the software it
would install. **Nothing has been changed until you choose Apply here.** Type a number to change
that answer (dependent answers follow), `<` to return to the last question, `A` to apply or `Q`
to quit. After every change the checks run again; Apply waits until they pass.

![Final checks and the redacted review before any change](../assets/installation/terminal-review.svg)

### Step 5 — installation
Twelve phases; each is recorded, so an interrupted installation continues where it stopped:

![Installation phases and the final health report](../assets/installation/terminal-install-progress.svg)

*"WARN https": the test used reserved domains that can never get certificates. On your server
these pass once DNS points to it.*

If anything fails, the installer saves its progress and prints the resume command:

```sh
sudo bash scripts/install.sh --resume main
```

## 8. Verify the installation

```sh
sudo flexvpn status
sudo flexvpn doctor
```

![sudo flexvpn status: version, domains, bot, services, resource usage and health checks](../assets/installation/terminal-manager-status.svg)

| Check | Meaning |
| --- | --- |
| containers | every core container running and healthy |
| api | `/health/ready`: database, migrations and Redis reachable |
| admin / payment | both web apps answer on their loopback ports |
| schema | the database is at the code's migration head |
| bot | polling Telegram — or *INFO* if you chose not to start it |
| https-admin / https-payment | valid certificate and the right app behind each domain |

Then, in Telegram: send `/start` to your bot. As the owner you see the Admin entry. If you
allowed it, the installer already sent you a test message; you can repeat it any time:

```sh
sudo flexvpn bot test-message
```

## 9. First steps in Telegram and the Admin

Open the Admin **from the bot** (the Admin is a Telegram Mini App; it signs you in with
Telegram, there is no password).

![Flex OS Admin dashboard (desktop), synthetic data](../assets/installation/admin-dashboard-desktop.png)

<img src="../assets/installation/admin-dashboard-mobile.png" width="300" alt="Flex OS Admin dashboard on a phone, synthetic data">

*Real Flex OS build, synthetic data.*

Recommended order:

1. **Banks and cards** (`/banks`, `/finance-settings`): destination cards, unique-amount policy.
2. **Catalog**: categories, plans, prices, traffic and durations. Nothing is hard-coded.
3. **Guides**: download links per device (optional).
4. **Wallet** (`/wallets#settings`): top-up and bonuses are **off** until you configure them.
5. Support, channels, texts, notification templates, **backup policy** (`/backups`).
6. Test with your own account and small amounts while customers still see maintenance mode.
   Admins are not affected by maintenance mode.
7. Open the bot to customers:

   ```sh
   sudo flexvpn bot open
   ```

## 10. Optional features, enabled deliberately

**SMS gateway.** Install *SMS Gateway for Android* on the phone that receives bank SMS. In the
Admin, register the device and its signing key, the bank senders and the card mapping (parsers
start in SHADOW mode). The phone posts to `https://<admin-domain>/webhooks/sms/<device-id>`;
the installer already routes only this path to the API. Contract and setup:
[PHASE3C_SMS_GATEWAY.md](../PHASE3C_SMS_GATEWAY.md). Check device health with
`sudo flexvpn payments`.

**PasarGuard.** Store the credentials on the server (the key is hidden):

```sh
sudo flexvpn config set-pasarguard --origin https://panel.your-domain.com:8443
```

In the Admin, open **سرویس‌دهنده** (Provider) → *افزودن اتصال* and enter **exactly the same URL**.
The form never asks for the key: it uses the server-side reference `secret://pasarguard/e2-test`
automatically. Then press *بررسی اتصال و به‌روزرسانی گروه‌ها* (check the connection and fetch
Groups) — a wrong URL or key is explained there — and create a provisioning profile on a Group.
Verify on a test node first, then enable provider changes:

- **Same panel, new URL or key:** save it on the server for the same slot
  (`sudo flexvpn config set-pasarguard`), then use *تغییر آدرس پنل* in the Admin; the server first
  proves it is the same panel. Existing services, orders and renewals continue.
- **A new panel:** store it in a free slot (`sudo flexvpn config set-pasarguard --slot 2`), add it in
  the Admin with that slot, copy plans to it (*کپی پلن‌ها به این پنل*), and switch with
  *انتخاب برای سرویس‌های جدید*. The previous panel then keeps link, usage and management of its own
  services, without renewal; nothing is migrated (spec §6.4).

```sh
sudo flexvpn provider --check-connection
# provider changes start automatically once the panel is verified;
# emergency stop: sudo flexvpn config provider-mutations disable
```

**Backup bot.** `sudo flexvpn config set-backup-bot` (hidden token, chat ID). Schedule and
retention are set in the Admin's Backups page.

## 11. Daily operation with `flexvpn`

`sudo flexvpn` opens an English-only menu; every entry is also a scriptable command.

![The flexvpn interactive menu](../assets/installation/terminal-manager-menu.svg)

| Task | Command |
| --- | --- |
| Overview and health | `sudo flexvpn status` (`--json`) |
| Start / stop / restart | `sudo flexvpn restart api` (no name = all services of this instance; disruption is explained first) |
| Logs (secrets, tokens and card numbers redacted) | `sudo flexvpn logs bot --tail 200`, `--follow`, `--errors`, `--since 1h`, `logs proxy` |
| Diagnostics and conflicts | `sudo flexvpn doctor` (`--json`, `--telegram`) |
| Configuration | `sudo flexvpn config show`, `set-ports`, `proxy-apply`, `set-session-lifetime 600`, `set-backup-bot` |
| Bot and owner | `sudo flexvpn bot status`, `check`, `test-message`, `open`, `close`, `rotate-token`, `switch-bot` |
| Providers | `sudo flexvpn provider` |
| Payments and SMS health (counts only) | `sudo flexvpn payments` |
| Repair / resume / cleanup | `sudo flexvpn repair`, `repair --images`, `repair --logs` |
| Help | `sudo flexvpn help`, `sudo flexvpn <command> --help` |

With several instances use `--instance <name>`. The manager log is
`/opt/flexvpn/<instance>/state/flexvpn-ops.log` (secrets redacted).

![sudo flexvpn doctor: Docker, ports, reverse proxy, instance files and health](../assets/installation/terminal-manager-doctor.svg)

**Rotating the bot token** (after `/revoke` in @BotFather): `sudo flexvpn bot rotate-token`.
Only a token of the **same** bot is accepted.

**Switching to a different bot**: `sudo flexvpn bot switch-bot`. The only step before it: open
the new bot with the owner's Telegram account and press `/start`. The manager reads the new token
hidden, checks it with `getMe`, sends the owner a test message, and changes nothing if that
message cannot be delivered. On success it updates only the token, bot ID and username and
restarts only the API and bot; the database, users, owner, domains and payment settings stay.
If the new bot does not start, the previous token is restored. Customers reach the new bot after
they press `/start` in it.

## 12. Backups and restore

![Backups and guarded restore](../assets/installation/backup-restore.svg)

```sh
sudo flexvpn backup create                 # online; add --consistent to pause writers briefly
sudo flexvpn backup list
sudo flexvpn backup verify <id>
sudo flexvpn backup export <id> --to /root/<id>.tar.gz   # then copy it off the server
```

![Creating and listing server backups](../assets/installation/terminal-backup-create.svg)

A restore is never automatic. It verifies the backup, shows what would be lost, asks you to
type the instance name and `RESTORE`, takes a pre-restore backup and keeps the current database
under a new name:

![Guarded restore with typed confirmations](../assets/installation/terminal-restore.svg)

**A restore removes every payment, top-up, order and wallet movement recorded after the
backup.** Reconcile bank deposits, SMS and receipts of that period before reopening the bot.
To move to a new server: install FlexVPN there, `backup import` the exported file and
`restore <id> --allow-other-instance` with the id that `backup import` prints (it ends in
`-imported`; `backup list` shows it too).

The Admin's scheduled ZIP backups (Backups page) are separate and verified with
`sudo flexvpn backup verify-app <archive.zip>`.

## 13. Updates

![Update workflow](../assets/installation/update-flow.svg)

```sh
sudo flexvpn update --check      # what is available (changes nothing)
sudo flexvpn update --dry-run    # full plan, migrations and release notes (changes nothing)
sudo flexvpn update              # latest stable release, after confirmation
```

![update --check against the real GitHub repository: no stable release has been published yet](../assets/installation/terminal-update-check.svg)

- Updates come only from the official repository and only **forward** (no downgrades).
- Until stable releases exist, the development branch is available only on explicit request:
  `sudo flexvpn update --channel main` (you must type `main`; it is not a stable release).
- The update builds new images while the old version runs, puts the bot in maintenance mode,
  stops only this instance's writers, takes a **verified pre-update backup**, migrates, checks
  health and only then reopens the bot.
- SMS webhooks sent while the API was stopped must be **redelivered from the SMS gateway app**;
  the manager prints the exact time window. Receipts uploaded in the Mini App are unaffected.

![Dry-run plan against a local test repository with two synthetic test releases](../assets/installation/terminal-update-dry-run.svg)

If a migration fails and PostgreSQL rolled it back, the previous version is restarted
automatically. If the schema was partly changed or health fails after migrating, the old
version is **not** started on the new schema; the manager explains the safe options (prefer a
forward fix; restore only by your explicit command):

![A test release with a failing migration: rolled back and the previous version restarted](../assets/installation/terminal-update-failed-migration.svg)

## 14. Uninstalling

![Uninstall choices](../assets/installation/uninstall-options.svg)

```sh
sudo flexvpn uninstall --dry-run          # list exactly what would be removed
sudo flexvpn uninstall                    # application only; all data kept (default)
sudo flexvpn repair                       # bring a removed application back
sudo flexvpn uninstall --purge --dry-run
sudo flexvpn uninstall --purge [--include-backups]   # type the instance name + final yes
```

![Purge dry-run: only resources labelled with this instance's ID](../assets/installation/terminal-uninstall-dry-run.svg)

Packages installed for FlexVPN (Docker, Caddy, curl) are shared and never removed
automatically; the manager lists them so you can decide. Anything already published on GitHub
or sent to Telegram is not affected.

## 15. Installing on a busy server

The installer is designed for servers that already run VPN panels, proxies, websites and
containers. It never stops, removes, restarts or reconfigures them, never changes firewall,
SSH, DNS or routing, and never reuses another project's volumes.

![How conflicts are resolved](../assets/installation/conflict-resolution.svg)

![Supported HTTPS layouts](../assets/installation/proxy-layouts.svg)

| Your server | Choose | What happens |
| --- | --- | --- |
| Ports 80/443 free | **Caddy** | Caddy is installed from the Ubuntu archive (with your approval) and gets certificates automatically |
| Host Caddy already serves 80/443 | **Caddy** | `/etc/caddy/flexvpn.d/<instance>.caddy` + one marked `import` line; `caddy validate` before reload; rollback on failure |
| Host Nginx serves 80/443 | **Nginx** | `/etc/nginx/conf.d/flexvpn-<instance>.conf` using your certificate files; `nginx -t` before reload |
| 443 used by Xray/REALITY or a panel, 80 free or served by your Caddy | **Caddy** on port 8443 | 443 is untouched; origins include `:8443` |
| Traefik, HAProxy, Cloudflare Tunnel, Docker-based proxies, anything else | **Manual** | snippets in `/opt/flexvpn/<instance>/proxy/`; add the three routes yourself |

Routes for manual setups (keep `X-Forwarded-Proto: https`):

| Public name | Path | Forward to |
| --- | --- | --- |
| admin domain | `/webhooks/sms/*` | `http://127.0.0.1:18000` |
| admin domain | everything else | `http://127.0.0.1:13001` |
| payment domain | `/` | `http://127.0.0.1:13002` |

Host PostgreSQL on 5432, Redis on 6379 or a panel on 8000 do **not** conflict: FlexVPN uses
those ports only inside its own Docker network. FlexVPN publishes only three loopback ports.

## 16. Unattended installation (advanced)

For automation, provide every answer in a private JSON file (mode 0600) and explicit consent:

```sh
sudo bash scripts/install.sh --non-interactive --answers /root/flexvpn-answers.json \
     --accept-prerequisites --accept-plan
```

```json
{
  "instance": "main",
  "bot_token": "<token from BotFather>",
  "owner_telegram_id": 100000001,
  "owner_started_bot": true,
  "proxy_mode": "caddy",
  "https_port": 443,
  "admin_domain": "admin.your-domain.com",
  "payment_domain": "pay.your-domain.com",
  "maintenance_on_start": true,
  "start_bot": true,
  "telegram_checks": true
}
```

Other keys: `base_dir`, `owner_username`, `ports` (`{"api": 18000, "admin": 13001, "payment": 13002}`),
`certs` (Nginx: `admin_cert`, `admin_key`, `payment_cert`, `payment_key`), `sms_gateway_planned`,
`pasarguard_origin`, `pasarguard_api_key`, `backup_bot_token`, `backup_chat_id`. Unknown keys are
rejected. Delete the file afterwards; it contains the token.

## 17. What was verified and what was not

Verified in disposable environments (never on a production server):

- Real installations on a busy test server (fake Xray on 443, panel on 127.0.0.1:8000, host
  PostgreSQL, an unrelated Compose project), on clean Ubuntu 22.04 and 24.04 containers
  (prerequisites installed from Docker's repository), and on a GitHub Actions runner with real
  image builds and Caddy from the Ubuntu archive (the `Installer` workflow).
- Two and three independent instances side by side; status, doctor, logs, config, bot controls,
  backups, guarded restore, update check/dry-run/apply, failed-migration recovery, repair,
  application-only removal and purge, with unrelated resources verified unchanged.

Not verified (needs your real server): real certificate issuance, real DNS, real Telegram
delivery and polling, real bank SMS and PasarGuard, and arm64 and non-Ubuntu systems. The
anonymous `git clone` and the whole install, update, backup/restore, migration and removal cycle
are rehearsed on Ubuntu 24.04 and 22.04 runners by the manual `Installer lifecycle` workflow. In the sandbox the Docker
images were built from equivalent test images because the sandbox could not reach the Debian
mirror; the GitHub workflow builds the real Dockerfiles.

See also: [Configuration reference](../CONFIGURATION.md) ·
[Troubleshooting](../TROUBLESHOOTING.md) · [FAQ](../FAQ.md) ·
[Manual installation (without the installer)](../DEPLOYMENT_MANUAL.md)
