# Manual installation and upgrade (owner-run)

> **Most operators should use the guided installer** (`sudo bash scripts/install.sh`, see the
> [installation guide](installation/README.md)). It performs these steps with isolation,
> verified backups, updates and uninstall. This page is the manual alternative for operators who
> want to manage Compose themselves; do not mix both methods on one instance.

This guide is for the owner's own server. Nothing in it was executed against a live server during
development. Run every step yourself, in order, and stop at the first failure. Sections marked
**fresh install** or **upgrade** apply only to that case.

## 0. Prerequisites

- A Linux server with Docker Engine and Compose v2, a non-root sudo user, and the firewall open
  only for 22 (SSH), 80 and 443.
- Two DNS names pointing to the server, for example `admin.<your-domain>` and `pay.<your-domain>`.
- The bot token from BotFather and your numeric Telegram ID.
- For SMS matching: the Android SMS gateway phone (see `docs/PHASE3C_SMS_GATEWAY.md`).
- PasarGuard: keep provider mutations **off** until a non-production test node has been checked.

## 1. Code and private configuration

```sh
sudo mkdir -p /opt/flexvpn && sudo chown "$USER" /opt/flexvpn
git clone https://github.com/azumirax/flexvpn. /opt/flexvpn/app
cd /opt/flexvpn/app && git checkout <release-tag-or-merged-main>
cp docs/deploy/compose.production.example.yaml /opt/flexvpn/compose.production.yaml
install -m 600 /dev/null /opt/flexvpn/flexvpn.env
```

Edit `/opt/flexvpn/flexvpn.env` (never commit it):

```sh
FLEXVPN_DB_PASSWORD=<long random password>
FLEXVPN_ADMIN_ORIGIN=https://admin.<your-domain>
FLEXVPN_PROVIDER_MUTATIONS_ENABLED=auto
# Optional: payment Mini App session length in seconds (60-900, default 600). The payment
# window is normally 15 minutes; a customer whose session ends reopens the payment from the bot.
FLEXVPN_CUSTOMER_PAYMENT_SESSION_LIFETIME_SECONDS=600
# Optional dedicated backup bot:
FLEXVPN_BACKUP_TELEGRAM_BOT_TOKEN=
FLEXVPN_BACKUP_TELEGRAM_CHAT_ID=
# Addresses whose X-Forwarded-* headers the API trusts (see §4). Set the gateway after the
# first start; until then proxied SMS webhooks are refused as plain HTTP.
FLEXVPN_FORWARDED_ALLOW_IPS=127.0.0.1,::1
```

Generate the password with `openssl rand -base64 36 | tr -d '/+='`. Use a shell alias for the rest:

```sh
alias fx='docker compose --env-file /opt/flexvpn/flexvpn.env -f /opt/flexvpn/app/compose.yaml -f /opt/flexvpn/compose.production.yaml'
fx config --quiet   # must print nothing
```

**Database password — upgrade of an existing installation.** PostgreSQL applies
`POSTGRES_PASSWORD` only when its data volume is created. If the existing volume was created with
another password (for example the local default), either put that password in
`FLEXVPN_DB_PASSWORD`, or change the role password first and then use the new one:

```sh
fx exec db psql -U flexvpn -d flexvpn -c "ALTER ROLE flexvpn PASSWORD '<new password>'"
```

## 2. Upgrade only: freeze, stop and back up

Do this in a quiet hour. Payments made after the backup would be lost by a later restore, so
nothing may change the database between the backup and the upgrade.

1. In the Admin, `/bot-settings` → turn **maintenance mode on** (customers cannot start new
   orders or top-ups). Wait until open payment windows (normally 15 minutes) have passed and the
   payment review queue is empty or noted.
2. Stop everything that can write:

   ```sh
   fx stop bot worker ops api admin payment
   ```

   While the API is stopped, SMS webhooks are not received. After the upgrade, check the SMS
   gateway app for failed or pending deliveries and resend them.
3. Back up the database and the private configuration:

   ```sh
   fx exec db pg_dump -U flexvpn -Fc flexvpn > /opt/flexvpn/pre-upgrade-$(date +%F-%H%M).dump
   docker run --rm -v flexvpn_configuration:/c -v /opt/flexvpn:/out alpine \
     tar czf /out/configuration-$(date +%F-%H%M).tgz -C /c .
   chmod 600 /opt/flexvpn/*.dump /opt/flexvpn/configuration-*.tgz
   ```

Keep both files until the new version has been verified. (The Admin's `/backups` page and
`python -m flexvpn.backup_cli verify` can also produce and check a full backup archive.)

## 3. Database migration and services

```sh
fx build
fx up -d --wait db redis
fx run --rm migrate                     # applies every pending migration, ending at 0024
fx run --rm migrate alembic current     # expect: 0024_phase6_customer_wallet (head)
```

**Fresh install only** — run the first-install wizard (token at the hidden prompt, owner ID,
optional username, `https://pay.<your-domain>`, `https://admin.<your-domain>`):

```sh
fx --profile setup run --rm setup
```

Start everything:

```sh
fx up -d --wait api worker ops admin payment
fx --profile bot up -d bot
```

**Upgrade only:** after the health checks in §5 pass, turn maintenance mode off in `/bot-settings`.

## 4. TLS reverse proxy

Install Caddy on the host, copy `docs/deploy/Caddyfile.example` to `/etc/caddy/Caddyfile`, replace
both example domains, then `sudo systemctl reload caddy`. Only the two web apps (and the SMS
webhook path on the admin domain) are public; the API, PostgreSQL and Redis stay on loopback /
the internal network.

**SMS webhooks through the proxy.** The API accepts SMS webhooks only over HTTPS and learns the
original scheme from `X-Forwarded-Proto`. Docker forwards the proxy's connection to the API from
the Compose network's gateway address, so that address must be trusted — and nothing else:

```sh
docker network inspect flexvpn_default --format '{{range .IPAM.Config}}{{.Gateway}} {{end}}'
```

Put the printed address(es) after the loopback entries, for example
`FLEXVPN_FORWARDED_ALLOW_IPS=127.0.0.1,::1,172.18.0.1`, then `fx up -d api`. Never use `*`.
(The network is named `<project>_default`; `flexvpn_default` when the checkout directory or
`COMPOSE_PROJECT_NAME` is `flexvpn`, otherwise use `docker network ls` to find it.)

## 5. Health checks

```sh
fx ps                                                 # all services healthy
curl -fsS http://127.0.0.1:8000/health/ready          # API + DB + migrations + Redis
curl -fsS http://127.0.0.1:3001/health                # admin web
curl -fsS http://127.0.0.1:3002/health                # payment Mini App
curl -fsSI https://admin.<your-domain>/ | head -1
curl -fsSI https://pay.<your-domain>/ | head -1
fx logs --tail=50 bot worker ops                        # no tracebacks; bot polling started
```

Owner alerts (Issue #102): the installer and `flexvpn update` enable a systemd timer
(`flexvpn-watch-<instance>.timer`) that runs `sudo flexvpn watch` every 5 minutes. It messages
only the owner, through the instance's bot: when a problem starts or gets worse, every 24 hours
while it lasts, and once when it is resolved. It checks disk space where the application,
Docker, PostgreSQL and the backups live (80/90/95 % by default), a failed or overdue scheduled
backup, stopped or unhealthy containers, three or more restarts within an hour, a silent bot or
stalled bot workers, and backlogs of the bot's update queue and of background tasks. State is
kept in `state/watch-state.json`, so restarts never repeat an alert; during a Telegram outage the
messages wait there. `sudo flexvpn watch --status` shows the active alerts;
`--disk-levels 75,90,95` and `--restarts 5` change the thresholds; `--remove-timer` turns it off.
Without systemd, run `sudo flexvpn watch` from cron every 5 minutes.

## 6. First configuration in the Admin (Flex OS)

Open the Admin from the bot as the owner, then:

1. Banks and destination cards, uplift policy (`/finance-settings`, `/banks`, bank icons).
2. Catalog: categories, plans, prices, traffic, durations.
3. Guides (`/guides`): add download links per device if wanted. Without them the bot shows the
   approved apps (v2rayNG/HAPP, Streisand/HAPP, NetMod) with copy-link instructions only.
4. Wallet (`/wallet-settings`): top-up, bonus tiers and transfers are **off** until you enter
   values and save. Checkout acknowledgement defaults to 5 seconds until 2 successful payments.
5. Support, channels, texts, notification templates, backups policy.

## 7. Live verification (owner)

Run the checklist in `docs/archive/PHASE6_CHECKPOINT.md` §8 with small amounts and test accounts.
With `FLEXVPN_PROVIDER_MUTATIONS_ENABLED=auto` PasarGuard writes start once the panel for new
services is verified (key, compatibility check, groups); keep `0` until a test node is verified
if you want to hold them back.

## 8. Rollback

Choose the path by what exists in the database. **A rollback never removes money that already
moved; any restore discards everything recorded after its backup.**

Rollback points kept by `flexvpn update` (Issue #102): only after the new version passed its
health check does it remove older safety copies, keeping the 3 newest pre-update and the 3
newest pre-restore server backups, every manual or imported backup and any backup an unfinished
or failed operation refers to, and this instance's images of the current and the previous healthy
version (never a global prune, never another project's image). Migrations 0044 (bounded
history) and 0045 (ended-service removal) are additive; rolling back below 0044 keeps the rows
retention already removed only in the pre-update backup, and 0045 refuses to downgrade once an
automatic removal exists (restore the pre-update backup instead).

Provider problems after P5 rarely need a rollback: `FLEXVPN_PROVIDER_MUTATIONS_ENABLED=0` then
`fx up -d ops` stops PasarGuard writes (status reads continue), and `fx stop ops` pauses all
provider work in the durable queue. Migration 0026 is additive; pre-P5 code runs on it.

**A. Code problem, schema unchanged.** Only roll back to a version whose newest migration is the
database's current one (`fx run --rm migrate alembic current`). Older code must never run
against a newer schema; after 0024 is applied, that means a Phase 6 version.

**B. 0024 applied, no Phase 6 activity yet** (no top-up, transfer, acknowledgement, payment-support
reference, wallet/checkout setting or `wallet_settings.manage` grant). The guarded downgrade then
works and keeps every earlier row:

```sh
fx stop bot worker ops api admin payment
fx run --rm migrate alembic downgrade 0023_phase5_b3_management
git checkout <previous-tag> && fx up -d --build --wait
```

If anything Phase 6 exists, the downgrade refuses (`Phase 6 wallet history exists`) by design.

**C. Phase 6 activity exists.** Prefer a forward fix. Restoring the pre-upgrade backup is the last
resort, and it **deletes every order, payment, top-up, transfer, receipt record and ledger entry
made after that backup**:

```sh
fx stop bot worker ops api admin payment
fx exec db dropdb -U flexvpn flexvpn && fx exec db createdb -U flexvpn flexvpn
fx exec -T db pg_restore -U flexvpn -d flexvpn < /opt/flexvpn/pre-upgrade-<stamp>.dump
git checkout <previous-tag> && fx up -d --build --wait api worker admin payment
```

Keep the bot stopped until every bank deposit, receipt and wallet movement made after the backup
has been reconciled manually (bank statement, SMS gateway history, receipt files), then start it
with `fx --profile bot up -d bot`.
