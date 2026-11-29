# Security policy

## Supported versions

FlexVPN has not published a stable release yet. Security fixes are made on `main`; once
release tags (`vX.Y.Z`) exist, the latest release line is supported. Installed servers receive
fixes with `sudo flexvpn update`.

## Reporting a vulnerability

Please report vulnerabilities **privately** — never in a public issue, discussion or pull request.

- Use GitHub's private vulnerability reporting for this repository
  (**Security → Advisories → Report a vulnerability**). The owner must enable
  *Private vulnerability reporting* in the repository settings before publication.
- If that is not available, open an issue that says only that you have a security report and
  asks the maintainers for a private channel. Do not include details.

Include: affected component (bot, Mini App, Flex OS, API, worker, installer/manager), version
or commit, steps to reproduce with **synthetic** data, impact, and any suggested fix.

**Never send** real bot tokens, API keys, passwords, bank card or account numbers, receipts,
SMS contents, customer data or backup files. Redact them first (`flexvpn doctor` and the logs
already mask secrets).

## What to expect

The maintainers aim to acknowledge a report within a few days, agree on a fix and disclosure
timeline with you, and credit you in the changelog if you wish. Please give reasonable time for
a fix before any public disclosure.

## Scope

In scope: authorization bypass in Flex OS or the API, payment confirmation or ledger
manipulation, double spending, SMS webhook spoofing, secret disclosure, installer or manager
actions that affect resources outside the FlexVPN instance, and unsafe update or restore paths.

Out of scope: vulnerabilities in third-party software you run alongside FlexVPN (PasarGuard,
Xray, Caddy, Nginx, Docker), social engineering, denial of service by volume, and findings that
require root access to the server.

## Secret scanning

Every push and pull request runs gitleaks over the full git history and the checked-out files
(`.github/workflows/secret-scan.yml`); exceptions are exact synthetic test lines only. Details,
the exception policy and the GitHub settings to enable are in
[docs/SECRET_SCANNING.md](docs/SECRET_SCANNING.md). The `Dependency audit` workflow runs
`pip-audit` and `npm audit` on every change to `main`, on pull requests and weekly.

## Operator guidance

- Keep `instance.env`, the configuration volume, private file storage and backups private;
  store exported backups off the server, encrypted.
- Keep the server, Docker and the reverse proxy updated; keep PostgreSQL and Redis unpublished
  (the installer does this).
- Rotate a leaked bot token in @BotFather, then run `sudo flexvpn bot rotate-token`.
- Leave provider mutations off until you have tested a non-production PasarGuard node.
