# Manual installation and upgrade (owner-run)

This guide is for the owner's own server. Nothing in it was executed against a live server during
development. Run every step yourself, in order, and stop at the first failure.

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
FLEXVPN_PROVIDER_MUTATIONS_ENABLED=0
# Optional dedicated backup bot:
FLEXVPN_BACKUP_TELEGRAM_BOT_TOKEN=
FLEXVPN_BACKUP_TELEGRAM_CHAT_ID=
```

Generate the password with `openssl rand -base64 36 | tr -d '/+='`. Use a shell alias for the rest:

```sh
alias fx='docker compose --env-file /opt/flexvpn/flexvpn.env -f /opt/flexvpn/app/compose.yaml -f /opt/flexvpn/compose.production.yaml'
fx config --quiet   # must print nothing
```

## 2. Backup before any upgrade (skip on a fresh install)

```sh
fx exec db pg_dump -U flexvpn -Fc flexvpn > /opt/flexvpn/pre-upgrade-$(date +%F-%H%M).dump
fx exec worker python -m flexvpn.backup_cli verify /var/lib/flexvpn/backups/<latest>.zip
```

Also copy the `configuration` volume (bot token file) somewhere private. Keep both until the new
version has been verified.

## 3. Database and services

```sh
fx build
fx up -d --wait db redis
fx run --rm migrate                     # applies 0024_phase6_customer_wallet (and earlier ones)
fx run --rm migrate alembic current     # expect: 0024_phase6_customer_wallet (head)
```

Fresh install only — run the first-install wizard (token at the hidden prompt, owner ID, optional
username, `https://pay.<your-domain>`, `https://admin.<your-domain>`):

```sh
fx --profile setup run --rm setup
```

Start everything:

```sh
fx up -d --wait api worker admin payment
fx --profile bot up -d bot
```

## 4. TLS reverse proxy

Install Caddy on the host, copy `docs/deploy/Caddyfile.example` to `/etc/caddy/Caddyfile`, replace
both example domains, then `sudo systemctl reload caddy`. Only the two web apps (and the SMS
webhook path on the admin domain) are public; the API, PostgreSQL and Redis stay on loopback /
the internal network.

## 5. Health checks

```sh
fx ps                                                 # all services healthy
curl -fsS http://127.0.0.1:8000/health/ready          # API + DB + migrations + Redis
curl -fsS http://127.0.0.1:3001/health                # admin web
curl -fsS http://127.0.0.1:3002/health                # payment Mini App
curl -fsSI https://admin.<your-domain>/ | head -1
curl -fsSI https://pay.<your-domain>/ | head -1
fx logs --tail=50 bot worker                          # no tracebacks; bot polling started
```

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

Run the checklist in `docs/PHASE6_CHECKPOINT.md` §8 with small amounts and test accounts.
Enable `FLEXVPN_PROVIDER_MUTATIONS_ENABLED=1` (then `fx up -d worker`) only after a PasarGuard
test node has been verified.

## 8. Rollback

Application only (no schema change needed): check out the previous tag and `fx up -d --build`.

Schema: `0024` has a guarded downgrade that **refuses** once any top-up, transfer,
acknowledgement or payment-support record exists, so ledger history is never discarded. Before
such data exists:

```sh
fx run --rm migrate alembic downgrade 0023_phase5_b3_management
```

After real Phase 6 data exists, roll back by restoring the pre-upgrade backup instead:

```sh
fx stop api worker bot admin payment
fx exec db dropdb -U flexvpn flexvpn && fx exec db createdb -U flexvpn flexvpn
fx exec -T db pg_restore -U flexvpn -d flexvpn < /opt/flexvpn/pre-upgrade-<stamp>.dump
git checkout <previous-tag> && fx up -d --build --wait
```

Restoring discards payments made after the backup; reconcile them manually from bank SMS and
receipts before reopening sales (enable maintenance mode first from `/bot-settings`).
