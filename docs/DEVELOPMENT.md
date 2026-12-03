# Development guide

For installing FlexVPN on a server, use the [installation guide](installation/README.md). This
page is for contributors working on the code. Read [AGENTS.md](../AGENTS.md), the
[specification](../FLEXVPN_SPEC.md) and the [requirements register](REQUIREMENTS_TRACEABILITY.md)
before changing behaviour.

## Tools

- Python 3.12 and uv 0.12.19; `backend/uv.lock` pins Python dependencies.
- Node.js 24.19.0 and npm 11.9.0; `package-lock.json` pins both Next.js workspaces.
- Docker Engine and Compose v2 (2.24.4+ for the installer's override tags).
- PostgreSQL 17 and Redis 8 for native development without Docker.
- Server tools (`scripts/installer`): standard-library Python 3.10+; tests need `pytest`.

## Repository layout

| Path | Contents |
| --- | --- |
| `backend/src/flexvpn` | FastAPI API, aiogram bot, Celery worker, domain services, Alembic migrations |
| `backend/tests` | backend unit and integration tests |
| `apps/admin` | Flex OS (Next.js, Persian RTL) |
| `apps/payment` | payment-only Mini App |
| `scripts/install.sh`, `scripts/preflight.sh` | installer and read-only preflight entry points |
| `scripts/installer/flexvpn_ops` | installer, preflight and `flexvpn` manager package |
| `scripts/installer/tests` | server-tool tests; `e2e/drive.py` drives interactive prompts |
| `scripts/docs` | renders documentation images from captured transcripts |
| `compose.yaml` | development stack (also the base file of every installed instance) |
| `docs/` | specification companions, checkpoints, guides ([index](README.md)) |

## Local stack

```sh
docker compose up -d --build --wait --wait-timeout 180 db redis api worker admin payment
docker compose ps
curl --fail http://127.0.0.1:8000/health/ready
curl --fail http://127.0.0.1:3001/health
curl --fail http://127.0.0.1:3002/health
```

The migration service completes before API and worker start. Readiness checks PostgreSQL, the
migration graph and Redis. The development Compose file uses a fixed local database password
and binds PostgreSQL 5432, Redis 6379, API 8000, Admin 3001 and payment 3002 to loopback — never
use it as a production deployment. Installed instances add a generated override that removes
those host ports, sets generated secrets and binds only three configurable loopback ports.

First-install wizard against the development stack:

```sh
docker compose --profile setup run --rm setup
```

It asks for the bot token (hidden), the owner's numeric Telegram ID, an optional username and the
payment and Admin HTTPS origins, then creates the private bot configuration and the owner role.
Identical reruns are no-ops; different owners or origins are refused. The server installer feeds
the same wizard with `--stdin`; `--rotate-token` replaces the token of the same bot only.

The `bot` profile runs real aiogram long polling and needs a genuine token:
`docker compose --profile bot up -d bot`. CI never polls Telegram.

## Native development and checks

```sh
cd backend
uv sync --frozen
uv run alembic upgrade head
uv run uvicorn flexvpn.api:create_app --factory --host 127.0.0.1 --port 8000
```

Variables are read from the process environment (see [`.env.example`](../.env.example)); no
`.env` file is loaded. Web apps, from the repository root:

```sh
npm ci
npm run dev --workspace=@flexvpn/admin
npm run dev --workspace=@flexvpn/payment
```

### Tests

Create a disposable test database once per development volume:

```sh
docker compose exec db createdb -U flexvpn flexvpn_test
```

```sh
cd backend
uv run ruff check . && uv run ruff format --check .
uv run mypy src
TEST_DATABASE_URL=postgresql+psycopg://flexvpn:flexvpn_local_only@127.0.0.1:5432/flexvpn_test uv run pytest -q tests/test_sms_settlement.py
uv run alembic check
```

Run only the test files related to the change. The complete suite (`uv run pytest -q`, several
thousand tests) is for changes with broad or unclear impact or an owner request, not a gate for
every commit ([AGENTS.md](../AGENTS.md#validation)).

Opt-in navigation benchmark (synthetic data; local numbers only). `BENCH_USERS`, `BENCH_ROUNDS`
and `BENCH_RTT` (simulated seconds per Telegram call) tune it:

```sh
FLEXVPN_BENCH=1 BENCH_USERS=20 TEST_DATABASE_URL=... uv run pytest -q -s tests/bench_p1_navigation.py
```

Integration fixtures truncate their database and refuse names that do not end in `_test`.
**Never point tests at a database with real data.** Without `TEST_DATABASE_URL` integration
tests are skipped, which is not a full validation. Backup tests need `pg_dump`/`pg_restore` at
least as new as the server (`FLEXVPN_PG_BIN_DIR`, `FLEXVPN_REQUIRE_BACKUP_TOOLS=1` in CI).

Migration round trip, only on the disposable database:

```sh
FLEXVPN_DATABASE_URL=postgresql+psycopg://flexvpn:flexvpn_local_only@127.0.0.1:5432/flexvpn_test uv run alembic downgrade base
FLEXVPN_DATABASE_URL=postgresql+psycopg://flexvpn:flexvpn_local_only@127.0.0.1:5432/flexvpn_test uv run alembic upgrade head
```

Downgrades are maintenance operations on disposable data, not a production rollback strategy.
A database created from a pre-release body of migration `0024` must be recreated (see
[PHASE6_CHECKPOINT.md](archive/PHASE6_CHECKPOINT.md)).

Web and Compose:

```sh
npm run lint && npm run typecheck && npm run build
npm run test:bff --workspace=@flexvpn/payment
npm run test --workspace=@flexvpn/admin
docker compose config --quiet
```

Optional Flex OS browser check (production build, synthetic backend, Chromium; Playwright is
not a project dependency):

```sh
npm run build --workspace=@flexvpn/admin
cd apps/admin && PLAYWRIGHT_MODULE=/path/to/node_modules/playwright SHOTS=/tmp/flex-os-shots node tests/flex-os-visual.mjs
```

### Server tools

```sh
python3 -m pytest -q scripts/installer/tests
ruff check --config scripts/installer/ruff.toml scripts/installer
ruff format --check --config scripts/installer/ruff.toml scripts/installer
shellcheck scripts/install.sh scripts/preflight.sh scripts/docs/render-installation-images.sh
python3 -I scripts/docs/check_links.py                     # Markdown links, images and anchors
```

For local end-to-end installer runs use a throwaway VM or container, never a server with real
data. Test-only hooks:
`FLEXVPN_OPS_TEST_BASE_IMAGES=backend=IMAGE,web=IMAGE` (derive instance images from pre-built
images when the sandbox cannot reach package mirrors) and `FLEXVPN_OPS_TELEGRAM_API` (only a
`http://127.0.0.1:<port>` fake Bot API is accepted). Documentation images are re-rendered from
captured transcripts with `scripts/docs/render-installation-images.sh`.

### CI

Pull requests run only the checks related to their changed paths
([`scripts/ci/changes.sh`](../scripts/ci/changes.sh)); a newer commit cancels the older run and
nothing reruns after the merge to `main`.

| Changed paths | Checks |
| --- | --- |
| Markdown, `docs/` | links, images and anchors |
| `backend/` | ruff, format and mypy (`backend`) |
| `backend/tests/test_*.py` | also those test files |
| models, migrations, `alembic.ini` | also `alembic check` and a migration round trip on a disposable database |
| other `backend/tests/` files, `pyproject.toml`, `uv.lock` | also the complete backend suite and the installed-wheel check |
| `apps/`, `package*.json`, web config | web lint, typecheck, build and tests (`web`) |
| `compose.yaml`, Dockerfiles, `.dockerignore`, lockfiles | image build and health checks |
| installer, manager, `scripts/docs` | server-tool lint and tests (Python 3.10 and 3.12) |
| installer, manager, Compose, Dockerfiles | real installation, backup, guarded restore, removal and purge on a disposable runner |
| locked dependencies | dependency audit (also weekly) |
| anything | secret scan (every push and pull request) |

`backend` and `web` are required checks: GitHub shows them as skipped when unrelated, which does
not block the merge, and a failed classification fails them. Changes to workflows or other
paths run only the classification and the secret scan. A manual run (Actions > Foundation or
Installer > Run workflow, any branch) runs every check, including the complete backend suite: use
it for changes with unclear impact or before a release. `Installer lifecycle` (anonymous clone,
install and update from an earlier `main`) runs only manually.

## Operational commands inside containers

```sh
docker compose exec worker python -m flexvpn.backup_cli verify /var/lib/flexvpn/backups/<archive>.zip
docker compose exec worker python -m flexvpn.backup_cli drill  /var/lib/flexvpn/backups/<archive>.zip
docker compose exec api python -m flexvpn.bot_content status        # enabled | maintenance
docker compose exec api python -m flexvpn.bot_content enable-bot    # break-glass: leave maintenance
```

Details: backups [PHASE5B3_CHECKPOINT.md](PHASE5B3_CHECKPOINT.md), SMS gateway
[PHASE3C_SMS_GATEWAY.md](PHASE3C_SMS_GATEWAY.md), provider [PASARGUARD_CONTRACT.md](PASARGUARD_CONTRACT.md).

## Conventions

- Small, reviewable changes on topic branches; truthful commit messages; tests with every fix.
- Money is integer rial; ledger entries are immutable and balanced; financial operations are
  idempotent and race-safe. Do not change approved business rules without the owner.
- The customer bot and Flex OS are Persian (RTL); the server installer and `flexvpn` manager
  are English only (a test enforces it).
- No secrets, real bank data, receipts or customer data in Git, fixtures, logs or screenshots.
