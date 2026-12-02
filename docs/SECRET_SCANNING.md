# Secret scanning

The `Secret scan` workflow (`.github/workflows/secret-scan.yml`) runs on every push to any branch
and on every pull request. It downloads gitleaks at a pinned version, verifies the archive's
SHA-256 against the official release checksum, then scans:

1. the **complete git history** of every fetched branch and tag (`gitleaks git --log-opts=--all`),
   because a secret deleted in a later commit is still published by the earlier one; and
2. the **checked-out files** (`gitleaks dir`).

Findings are printed redacted (`--redact`), so the job log never repeats a secret. A finding
fails the job.

## Configuration and exceptions

`.gitleaks.toml` extends the full default gitleaks rule set. Its only exceptions are complete,
exact source lines of synthetic test values that the generic `generic-api-key` rule misreads:

| File | Excepted line (see `.gitleaks.toml` for the exact text) | Why it is not a secret |
| --- | --- | --- |
| `backend/tests/test_customer_payment_sessions.py` | the `verify_telegram_init_data` call with `max_age_seconds=300` | a function call; `token` is a variable name |
| `backend/tests/test_customer_payment_sessions.py` | the synthetic `Idempotency-Key` header of the owner receipt test | a test idempotency key |
| `backend/tests/test_worker_failures.py` | the `SECRET_TEXT` synthetic SMS-body marker | a marker asserted to stay *out* of logs |
| `backend/tests/test_phase6_audit.py` | the `create_topup(...)` call with `amount_rial=20_000 * TOMAN` | a function call |
| `backend/tests/test_service_import.py` | the synthetic PasarGuard subscription `PG_TOKEN` | base64 of a made-up payload and the words "signature of the panel"; never valid on any panel |

Do not quote an excepted line verbatim in documentation: the copy would be scanned too.

Rules for new exceptions:

- Prefer changing the test value so that no exception is needed.
- Otherwise add one anchored regex for the **whole exact line**, never a path, directory, rule or
  keyword exception, and add a row to the table above in the same pull request.
- Before merging, plant a fake credential next to the excepted line and confirm gitleaks still
  reports it.

## If a real secret is found

Treat it as exposed even if the commit was never merged or was deleted: revoke or rotate it
first (BotFather `/revoke` then `sudo flexvpn bot rotate-token`; a new PasarGuard API key then
`sudo flexvpn config set-pasarguard`; a new SMS device key in Flex OS), then remove it from the
history with `git filter-repo` and a coordinated force-push, and ask GitHub Support to purge
cached views and pull-request references. Rewriting history alone does not make a leaked
credential safe again.

## GitHub settings (owner)

These are repository settings, not files, and are free for public repositories:

- **Settings → Code security → Secret scanning** and **Push protection**: enable both. Push
  protection blocks a push that contains a known credential format before it reaches GitHub.
- **Private vulnerability reporting**: enable (see [SECURITY.md](../SECURITY.md)).
- **Dependabot alerts** and **Dependabot security updates**: enable.
- **Code scanning → Set up → Default** (CodeQL for Python and JavaScript/TypeScript): optional;
  it adds Actions minutes on every push.
