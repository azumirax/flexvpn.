# Phase 1 foundation review

Scope: architecture and foundation corrections only. Requirements touched: I01/I02,
Q48, Q53, Q57, Q60 and Q64. No Phase 2 authentication flow, payment, subscription or other
business module was implemented. Existing Phase 1 working-tree changes were preserved.

## Findings and corrections

| Priority | Finding | Correction and evidence |
| --- | --- | --- |
| P2 | Readiness compared the database to a hard-coded first revision. The next valid migration would incorrectly make the API unavailable. | Compare actual Alembic heads to the packaged application graph. A regression replaces the expected graph with a future test head and verifies stale/current behavior. |
| P2 | Runtime `load_config` accepted world-readable files and symlinks despite installer-only checks. | Validate the opened descriptor with no-follow/nonblocking open and regular-file/private-mode checks. Unsafe-reader regressions failed before the correction and now pass. |
| P2 | Identical installer reruns reported success when the owner's role membership or wildcard grant had been removed. | Validate both on rerun and refuse inconsistent installations. Do not restore privileges automatically. Both regression cases failed before the correction and now pass. |
| P2 | CI checked Compose syntax but never built images or exercised container networking, non-root setup or volume access. | Add an isolated Compose job, service health checks, HTTP checks, synthetic owner installation and read-only bot configuration check. Execution remains pending on a registry-enabled runner. |
| P2 | Migration scripts were outside the packaged Python module, creating a second deployment requirement for wheel installs. | Move the unchanged migration into package resources; CLI and API share `flexvpn:migrations`. A separately installed wheel starts successfully outside the checkout and reports dependency/schema readiness. |

## Architecture assessment

- **Project structure:** a small modular-monolith foundation is appropriate. Two web
  workspaces and separate Python API/bot/worker entry points preserve the approved boundaries.
  Add shared application services with their domains later; do not duplicate rules in handlers.
- **Telegram:** the intended primary customer interface. Phase 1 only validates its config;
  polling remains disabled so an empty dispatcher cannot consume updates.
- **Payment Mini App:** a separate shell with no customer dashboard, wallet, traffic,
  expiry, subscription, account or VPN configuration functionality.
- **Admin:** separate application shell. It does not claim to offer login or management yet.
- **Backend:** the intended authority for decisions. Current HTTP endpoints expose only
  liveness/readiness; no protected customer or administrative operations are exposed.
- **Database:** UUID identity/admin keys, unique numeric Telegram identity, explicit foreign
  keys and unique membership/grant pairs support the intended relationships. The singleton
  installation links to its owner. No changes to the existing schema were necessary.
- **Migrations:** revision IDs and table definitions were preserved; scripts were relocated
  as package resources. Upgrade, downgrade/re-upgrade and metadata drift checks pass. Future
  schema changes must use new migrations, not rewrite this applied migration.
- **Authentication:** intentionally not implemented. A seeded owner record is not login,
  Telegram identity verification, admin session authentication or authorization middleware.
  Those are Phase 2 prerequisites before any protected API is added.
- **Permissions:** owner role and wildcard grant are a useful seed; ordinary roles and
  endpoint/UI enforcement are deferred. Reserve the wildcard for the protected system owner.
- **Configuration:** environment variables configure infrastructure; the private manifest
  supplies installation data and the bot secret; future mutable admin settings belong in
  the database. Avoid competing runtime sources for origins or business policies.
- **Docker:** local fixture credentials, loopback host ports, health-dependent startup,
  non-root application users and separate persistent volumes are appropriate for development.
  Production secrets, TLS, backups and resource policies remain Phase 7 work.
- **CI:** Python/web checks, migration round trips, wheel execution and container smoke
  coverage are specified. Remote execution has not been observed from this workspace.

## Validation

- Backend: **29 passed; 0 skipped; 0 failed**, including real PostgreSQL 17.11 and Redis 8.0.2.
- Ruff lint/format and strict mypy pass; web ESLint and TypeScript checks pass.
- Alembic metadata check and downgrade/re-upgrade pass on the disposable test database.
- Wheel built, installed into a separate environment using locked dependencies, and its
  API readiness verified over HTTP from outside the source checkout.
- Compose configuration and CI YAML/shell/embedded-Python syntax checks pass.
- Both web production builds passed during Phase 1; no web implementation changed in this review.
- Docker pull retried during review: `registry-1.docker.io` returns `Forbidden`.
  Container image builds, Compose boot and remote Actions remain **unverified**, not passed.

## Readiness decision

**Ready for Phase 2 development after these corrections.** No remaining identified code
defect blocks domain/database work. Container deployment readiness remains unconfirmed until
the new CI container job passes on a registry-enabled host. This is not approval for public
launch, and Phase 2 has not been started.
