# Contributing to FlexVPN

Thank you for helping. FlexVPN handles money, customer data and VPN accounts, so changes are
reviewed carefully. No license has been published yet; contributions are accepted only once
the owner has chosen one, unless the owner agrees otherwise with you.

## Before you start

- Read [AGENTS.md](AGENTS.md), the [specification](FLEXVPN_SPEC.md) and the
  [requirements register](docs/REQUIREMENTS_TRACEABILITY.md). The specification is the
  authority on features, payment boundaries and business rules.
- For anything larger than a small fix, open an issue first and agree on the approach.
- Security problems go to [SECURITY.md](SECURITY.md), not to issues or pull requests.

## Development setup

See [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) for the local stack, disposable test database,
migrations and every check. In short (run only the parts related to your change):

```sh
docker compose up -d --build --wait db redis api worker admin payment
docker compose exec db createdb -U flexvpn flexvpn_test
cd backend && uv sync --frozen
uv run ruff check . && uv run ruff format --check . && uv run mypy src
TEST_DATABASE_URL=postgresql+psycopg://flexvpn:flexvpn_local_only@127.0.0.1:5432/flexvpn_test uv run pytest -q tests/test_refunds.py
cd .. && npm ci && npm run lint && npm run typecheck && npm run build
python3 -m pytest -q scripts/installer/tests
```

## Rules for changes

- One topic per branch and pull request; small, reviewable commits with truthful messages.
- Add or update tests with every behavior change and a regression test with every bug fix.
  Changes to payments, wallet, ledger, refunds, referrals, authorization, migrations or the VPN
  lifecycle need integration tests. Run the tests related to the change, not every suite.
- Money is stored as integer rial. Ledger entries are immutable and balanced. Financial and
  provisioning operations must be idempotent and safe under concurrency.
- Migrations are forward-safe and preserve history; never edit a released migration.
- Admin permissions are enforced on the server; hiding a control is not authorization.
- The customer bot, payment Mini App and Flex OS are Persian (RTL). The installer and the
  `flexvpn` server manager are English only.
- Installer and manager changes must never affect resources they did not create: no global
  Docker prune, no stopping other services, no edits to other proxy sites.
- Do not add Telegram Stars or other payment methods outside the specification.

## Data you must never commit

Bot tokens, API keys, passwords, `.env` files, real bank card or account numbers, receipts,
SMS messages, customer data, database dumps, backups or screenshots containing any of these.
Use synthetic values (the tests show examples). `.env.example` contains placeholders only.

## Pull requests

Use the pull request template: summary, linked requirement IDs (Q##/F##), tests you ran with
their results, migration and security notes. Do not claim tests passed that you did not run.
CI runs the checks related to your change ([docs/DEVELOPMENT.md](docs/DEVELOPMENT.md#ci)); they
must pass before review.
