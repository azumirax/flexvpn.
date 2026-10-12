# FlexVPN

Backend foundations now include identity/RBAC, admin sessions, versioned catalog,
subscription intents, ledger/outbox, orders/wallet funding, secure SMS settlement,
and Phase 3-D.1 discounts, promotional grants, referrals and customer controls.
The API exposes health checks and session-protected management primitives. Web
applications remain minimal Persian RTL shells; external Telegram login/customer
flows, live provider fulfillment and final Bot/Admin/payment interfaces remain deferred.

Read [the specification](FLEXVPN_SPEC.md), [contributor instructions](AGENTS.md),
[architecture](docs/ARCHITECTURE.md) and [implementation status](docs/IMPLEMENTATION_STATUS.md).

Owner production installation, upgrade, health checks and rollback: [docs/DEPLOYMENT_MANUAL.md](docs/DEPLOYMENT_MANUAL.md)
(Phase 6 evidence and live checks: [docs/PHASE6_CHECKPOINT.md](docs/PHASE6_CHECKPOINT.md)).

## Tools

- Python 3.12; uv 0.12.19. `backend/uv.lock` pins resolved Python dependencies.
- Node.js 24.19.0 and npm 11.9.0. `package-lock.json` pins both Next.js workspaces.
- Docker Engine and Compose v2 for the local stack.
- PostgreSQL 17 and Redis 8 for native development when Docker is unavailable.

## Local stack

From the repository root:

```sh
docker compose up -d --build --wait --wait-timeout 180 db redis api worker admin payment
docker compose ps
curl --fail http://127.0.0.1:8000/health/ready
curl --fail http://127.0.0.1:3001/health
curl --fail http://127.0.0.1:3002/health
```

The migration service completes before API/worker startup. Readiness checks PostgreSQL,
the packaged migration graph and Redis; liveness does not require dependencies.
Web `/health` routes confirm their own process only. Loopback ports: API 8000, admin 3001,
payment 3002, PostgreSQL 5432 and Redis 6379.

This Compose file is for local development: its database password is deliberately a local
fixture, and all host ports bind to loopback. Production credentials, reverse proxy/TLS,
backup destinations and deployment overrides are described in `docs/DEPLOYMENT_MANUAL.md`
(examples in `docs/deploy/`). Do not use these defaults as a production deployment.

## First-install wizard

After starting the stack:

```sh
docker compose --profile setup run --rm setup
```

Enter the bot token at the hidden prompt, Main Admin numeric Telegram ID, optional admin
username, payment Mini App HTTPS origin and admin dashboard HTTPS origin. The command creates
the private bot configuration in the `configuration` volume and seeds the highest-permission
owner role in PostgreSQL. No source file editing or real `.env` in Git is required.

Identical reruns preserve the existing owner. Missing owner membership/permissions cause
an explicit failure, not an automatic privilege regrant. Different values are rejected rather than
silently changing credentials or ownership. Never pass the token as a CLI argument. A local
operator can recover/retry using a private 0600 configuration file with `--from-file`; the
wizard's complete configuration file remains after a database rollback for this purpose.
Back up that file securely together with the database; do not commit or print it.
Runtime reads also require a private regular file and reject symlinks.

Phase 2-A.1 reuses an existing user linked to the owner's numeric Telegram ID. A disabled
identity requires explicit recovery; bootstrap never reactivates it. First installation
records one audit event in the same database transaction; reruns do not duplicate it.

The optional `bot` Compose profile runs the Phase 4-A customer bot (`python -m flexvpn.bot`)
with real aiogram long polling, so it needs the genuine bot token from the wizard; an invalid
token fails at startup. Start it only against the intended bot:

```sh
docker compose --profile bot up -d bot
```

The bot process also runs the durable Telegram delivery loop (notifications, ticket replies and
broadcasts from the transactional outbox), so it mounts the private-file volume for ticket
attachments and receipt evidence. Provider-side service deletion runs in the worker only when
`FLEXVPN_PROVIDER_MUTATIONS_ENABLED=1`, like other provider mutations.

CI never polls Telegram: it runs the bot image with a command override that loads the
read-only installed configuration and builds the routers. Token authenticity, real Telegram
behavior, DNS and HTTPS are not validated by the wizard.

## Native development and checks

Run PostgreSQL and Redis first (`docker compose up -d db redis` on a registry-enabled host).
The `.env.example` lists native-process configuration; variables are read from the process
environment, not automatically loaded from `.env`.

```sh
cd backend
uv sync --frozen
uv run alembic upgrade head
uv run uvicorn flexvpn.api:create_app --factory --host 127.0.0.1 --port 8000
```

For a native wizard, set `FLEXVPN_CONFIG_FILE` to an operator-private path outside the checkout
before running `uv run python -m flexvpn.bootstrap`. Domain input is stored without modifying
source files. Never point production credentials at the development database.

In separate terminals, from the repository root:

```sh
npm ci
npm run dev --workspace=@flexvpn/admin
# Separate terminal:
npm run dev --workspace=@flexvpn/payment
```

Create a dedicated disposable test database once per development volume:

```sh
docker compose exec db createdb -U flexvpn flexvpn_test
```

Then run from `backend`:

```sh
uv run ruff check .
uv run ruff format --check .
uv run mypy src
TEST_DATABASE_URL=postgresql+psycopg://flexvpn:flexvpn_local_only@127.0.0.1:5432/flexvpn_test uv run pytest -q
uv run alembic check
```

Integration fixtures truncate their selected database. They refuse database names not ending
in `_test`; never provide any real customer database. Without `TEST_DATABASE_URL`, integration
tests are explicitly skipped and a unit-only run is not full validation.

For migration reversibility use only the disposable test database:

```sh
FLEXVPN_DATABASE_URL=postgresql+psycopg://flexvpn:flexvpn_local_only@127.0.0.1:5432/flexvpn_test uv run alembic downgrade base
FLEXVPN_DATABASE_URL=postgresql+psycopg://flexvpn:flexvpn_local_only@127.0.0.1:5432/flexvpn_test uv run alembic upgrade head
```

Downgrading revision `0002_identity_access_audit` removes audit history, timestamps and
active-state fields. It retains permission catalog/grant data to preserve preexisting grants.
This is a destructive maintenance operation, not a production rollback strategy; archive
records and plan recovery before any downgrade of a database containing real data.

Internal linking and RBAC services require trusted callers. Numeric IDs, usernames and
admin UUIDs are not authentication proofs. See the Phase 2-A.1 section in the architecture
document for transaction and authorization contracts. Admin sessions are implemented. The
only public customer session is the Phase 4-A payment session: Telegram Mini App initData is
verified server-side and exchanged once for a short-lived order/attempt-scoped credential.
Phase 5 Admin Web sign-in remains deferred.

From the repository root:

```sh
npm run lint
npm run typecheck
npm run build
npm run test:bff --workspace=@flexvpn/payment
npm run test --workspace=@flexvpn/admin
docker compose config --quiet
```

Optional Flex OS browser check (production Admin build, synthetic fake backend, Chromium
widths 320–1440 px, Android/iOS-like emulation, simulated Telegram host). Playwright is not a
project dependency; point `PLAYWRIGHT_MODULE` at an existing installation:

```sh
npm run build --workspace=@flexvpn/admin
cd apps/admin && PLAYWRIGHT_MODULE=/path/to/node_modules/playwright SHOTS=/tmp/flex-os-shots node tests/flex-os-visual.mjs
```

Synthetic owner fixtures are created by integration tests only. There are no seeded plans,
prices, banking details or real tokens. Stopping local services with `docker compose down`
preserves named volumes; do not remove volumes containing data you need.

## Current validation limits

Current D.1 validation uses disposable PostgreSQL 17.11 and Redis 8.0.2 containers.
Earlier environments ran native services; previous container
pulls returned `Forbidden`; the exit audit's one pull hit Docker Hub's unauthenticated rate
limit. Image builds and end-to-end Compose boot require a registry-enabled host.
See the status document and exit audit for the exact checks run.
CI now builds and starts an isolated Compose stack, checks HTTP/worker health, runs a
synthetic owner installation, and verifies the bot can read the configuration volume.
It also tests the installed Python wheel outside the checkout. These gates are configured;
no remote GitHub Actions result or successful container boot is claimed here.

See [the Phase 1 review](docs/PHASE1_REVIEW.md) for findings, corrections and Phase 2 readiness.
See [the Phase 2 exit audit](docs/PHASE2_EXIT_AUDIT.md) for the current integrated baseline.

### Phase 5-B3 backups, reports and bot content

The worker runs Celery with embedded beat (run exactly one such worker); it drives payment,
customer, subscription and backup schedules. Backups are written to the private 0700
`backups` volume (`FLEXVPN_BACKUP_ROOT`); optional `FLEXVPN_BACKUP_TELEGRAM_BOT_TOKEN` and
`FLEXVPN_BACKUP_TELEGRAM_CHAT_ID` enable delivery to a dedicated backup bot. Restore is an
operator procedure that never replaces the live database in place:

```sh
docker compose exec worker python -m flexvpn.backup_cli verify /var/lib/flexvpn/backups/<archive>.zip
docker compose exec worker python -m flexvpn.backup_cli drill  /var/lib/flexvpn/backups/<archive>.zip
docker compose exec worker python -m flexvpn.backup_cli stage  /var/lib/flexvpn/backups/<archive>.zip \
    --database flexvpn_restored --files-root /var/lib/flexvpn/restored --confirm <sha256-prefix>
docker compose exec worker python -m flexvpn.bot_content enable-bot   # break-glass maintenance off
```

`drill`/`stage` need a database role allowed to create databases. Details, the manifest format and
the switch/rollback steps are in [docs/PHASE5B3_CHECKPOINT.md](docs/PHASE5B3_CHECKPOINT.md).
Local backup tests need `pg_dump`/`pg_restore` at least as new as the server
(`FLEXVPN_PG_BIN_DIR` selects a specific client version).

### Phase 3-C payment operations

The backend now verifies Android SMS Gateway v1.77.0 events, parses Mellat/Tejarat
credits, reviews evidence and atomically settles payments. See
[the gateway and operations contract](docs/PHASE3C_SMS_GATEWAY.md) for signing-key,
heartbeat, sender/mapping, OFF/SHADOW/AUTO and TEST setup. Run Celery beat alongside
the worker to schedule `flexvpn.payment_operations` every 30 seconds. PostgreSQL retains
processing, alert and fulfillment intents; Telegram delivery and provider fulfillment
consumers remain deferred. Do not enable live customer checkout from this phase alone.


### Phase 3-D.1 promotions and customer controls

See [the implementation contract](docs/PHASE3D1.md) for versioned discounts,
expiry-aware promotional buckets, direct referral commissions, wallet adjustments,
silent customer blocking, broadcasts, required channels and guides/support settings.
Celery beat schedules `flexvpn.customer_operations` every 60 seconds for grant expiry
and bounded broadcast expansion. Telegram delivery remains a separate future consumer.
D.1 added no refund execution. D.2 refund foundations are documented in [docs/PHASE3D2.md](docs/PHASE3D2.md); gift/auto-renew, live provider fulfillment and production deployment remain deferred.


Phase 3-D.2 adds refund policy/cases, source-specific wallet reversals, manual bank review/payout,
referral cost corrections, entitlement rollback and fulfillment fencing. Use the protected
`/admin/refunds` management API and trusted bot domain services; final interfaces are deferred.
See [the D.2 contract and validation](docs/PHASE3D2.md). The approved future TestOffer model
(each user once per offer with audited admin resets) is documentation only in D.2.
