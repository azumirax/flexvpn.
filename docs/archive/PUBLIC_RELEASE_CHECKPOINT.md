# Public release preparation — checkpoint (2026-10-12)

Branch `feat/public-release-installer-docs`, started from `main` at `0ede7bd` (Phase 6 merged).
Nothing was deployed on a real server; no live Telegram, bank, SMS or PasarGuard service was
contacted; repository visibility, releases and licensing were not changed.

## 1. Audit and reuse map

| Existing component | Reused by the installer/manager |
| --- | --- |
| `compose.yaml` (dev stack) | base file of every instance; a generated override removes DB/Redis host ports, sets secrets, labels, loopback ports, restart policy |
| `docs/deploy/compose.production.example.yaml`, `Caddyfile.example` | design source for the generated override and site file; kept for manual deployment |
| `flexvpn.bootstrap` first-install wizard | unchanged business logic; new `--stdin` (token never on a command line) and `--rotate-token` (same bot only) |
| `flexvpn.bot_content` maintenance setting | new CLI `enable-bot | disable-bot | status` used around updates and restores |
| Alembic migration service | run once per install/update in a single transaction; `alembic current` in status/doctor |
| `/health/ready`, web `/health` | health gate for install, update, restore and repair |
| Admin ZIP backups (`backup_cli`) | kept; server backups add database dump, volumes, configuration and settings |

No wallet, payment, review, SMS, provisioning, RBAC or ledger code was changed. The only
deployment defect found in existing behaviour — proxied SMS webhooks rejected as plain HTTP —
is fixed in the generated override (`FORWARDED_ALLOW_IPS` = loopback + instance gateway) and
documented for manual deployments.

## 2. Deliverables matrix

| # | Deliverable | Paths | Evidence |
| --- | --- | --- | --- |
| 1 | English home page | `README.md` | link checker (CI), rendered on GitHub branch view |
| 2 | Persian home page | `README.fa.md` | link checker; section-by-section parity with English |
| 3 | Illustrated installation guides | `docs/installation/README.md`, `README.fa.md` | 17 matching sections; link/anchor checker |
| 4 | Screenshots and diagrams | `docs/assets/installation/` (8 labelled SVG diagrams, 21 terminal images rendered from captured real sessions, 2 Flex OS screenshots of a real build with synthetic data) | `scripts/docs/render-installation-images.sh`; Telegram preparation is a labelled illustration, not a screenshot |
| 5 | Read-only preflight | `scripts/preflight.sh`, `flexvpn_ops/preflight.py` | CI: filesystem unchanged after preflight; tests for ports, proxies, panels, cgroup container detection |
| 6 | Installer with consented prerequisites | `scripts/install.sh`, `flexvpn_ops/install.py`, `prereqs.py` | sandbox: clean Ubuntu 22.04 and 24.04 containers (Docker repo, key fingerprint verified); CI: real install with Caddy from the Ubuntu archive |
| 7 | Wizard with validation and redaction | `install.py`, `config.py` | `test_config.py`, `test_core.py`; PTY-driven interactive runs (`tests/e2e/drive.py`) |
| 8 | Telegram START before install; checks | `install.py`, `telegram.py` | fake Bot API on loopback (getMe, getWebhookInfo, consented sendMessage; never getUpdates) |
| 9 | Busy-server coexistence and proxy integration | `preflight.py`, `proxy.py` | sandbox with Xray-like :443, panel on :8000, host PostgreSQL :5432, foreign Compose project — untouched; Caddy scoped site validated and served (local CA); Nginx site validated with `nginx -t` and served by Nginx 1.27 (container, host network); validation failure rolls back |
| 10 | English-only `flexvpn` manager | `flexvpn_ops/cli.py` | `test_server_tools_are_english_only`; CI runs status, doctor, config, payments, provider, help, bot open, backup |
| 11 | Safe updates | `flexvpn_ops/update.py` | sandbox: check, dry-run, apply, failed migration → old version restarted, database unchanged; tests for unofficial origin, update channels and downgrade refusal |
| 12 | Two-level uninstall | `flexvpn_ops/uninstall.py` | CI: app-only removal keeps the five volumes, purge removes only this instance and leaves the unrelated container, its volume and listener intact; sandbox: `repair` after app-only removal restores the instance |
| 13 | Isolated instances, secure examples | `config.py`, `manifest.py` | sandbox: four concurrent instances; tests for name/path/volume collisions |
| 14 | Bilingual troubleshooting/FAQ and project files | `docs/TROUBLESHOOTING(.fa).md`, `docs/FAQ(.fa).md`, `SECURITY.md`, `CONTRIBUTING.md`, `CHANGELOG.md`, `SUPPORT.md`, `.github/ISSUE_TEMPLATE/`, `.github/PULL_REQUEST_TEMPLATE.md`, `docs/README.md`, `docs/CONFIGURATION.md`, `docs/DEVELOPMENT.md` | link checker |
| 15 | Security and history audit | this file §4 | scan commands below |
| 16 | Automated tests | `scripts/installer/tests/` (117 tests), `.github/workflows/installer.yml` | Python 3.10 and 3.12 jobs; disposable-install job |
| 17 | Links and images resolve | `scripts/docs/check_links.py` | CI step "Documentation links, images and anchors resolve" |
| 18 | Unmerged PR | GitHub pull request from this branch | — |

Backend: the full suite passed locally after the backend hooks (1522 passed, 11 skipped — the
skips are backup-tool tests without local `pg_dump`); Foundation CI runs it with the tools.

## 3. Test matrix status

| Scenario | How | Result |
| --- | --- | --- |
| Clean supported image, prerequisites absent → plan → accept → install | Ubuntu 24.04/22.04 containers; GitHub runner | pass |
| Unsupported distribution/CPU, apt busy, package failure | unit tests | refused or reported with rerun hint |
| Docker/Compose present (acceptable and too old) | sandbox, unit tests | reused / refused below 2.24.4 |
| Occupied 80/443 and internal ports, existing Caddy/Nginx | sandbox, unit tests | alternative ports proposed; scoped sites only |
| Existing VPN panels, foreign Compose projects/volumes, several FlexVPN instances | sandbox | untouched; collisions refused |
| Invalid token/ID, bot not started, Telegram unreachable, bot used by another instance | unit tests, fake Bot API | clear errors; install continues where safe |
| Interrupted install, resume | sandbox (aborted and interrupted runs), unit tests | resumable; recorded prerequisites kept |
| Failed migration, partial start, accurate status | sandbox, unit tests | FAIL shown per service |
| Update check/dry-run/apply, failed update recovery | sandbox with a local release repository | pass |
| Backup, verify, export/import, guarded restore, server migration | sandbox; CI (backup, verify, guarded restore) | pass |
| App-only uninstall, purge dry-run, purge | sandbox; CI | only owned resources removed |
| Path traversal, symlinks, injection, unofficial update source | unit tests (`test_safety.py`) | refused |
| README links, assets, anchors | `check_links.py` | pass |

Not verified (owner steps): public DNS and ACME certificates, real Telegram clients and Mini
Apps, real bank SMS and payments, a real PasarGuard panel, host-installed Nginx through the full
installer flow (rendering and routing were verified with Nginx in a container), Traefik (use
manual mode), arm64, non-Ubuntu distributions.

Measured: one idle instance used about 1.0–1.1 GiB RAM without the bot; installation used
about 3.6 GB of disk for images and build cache; the CI install step took about 3¾ minutes.

## 4. Security and history audit

Scanned every commit reachable in this clone (152 commits) and the working tree for: Telegram
bot tokens, private keys, cloud/GitHub/Slack tokens, IBANs, 16-digit card-like numbers, Iranian
mobile numbers, e-mail addresses, password/API-key assignments, `.env`/key/dump/backup/archive
files and receipt images.

- **No credentials, private keys, real card or account numbers, receipts, dumps or backups
  were found.** Matches were synthetic test values (for example the CI token
  `123456789:AAsynthetic…`), UUID fixtures, lockfile hashes and commit IDs.
- **Decided 2026-11-28 (owner: rewrite history before publication):** the hostname of the
  owner's PasarGuard *test* panel, formerly in `backend/src/flexvpn/e2_live.py`,
  `docs/PHASE3E3_CHECKPOINT.md` and history, is replaced by `panel.example.com` in the working
  tree; the history rewrite is described in §7.
- The provider adapter resolves credentials only for `secret://pasarguard/e2-test` with the
  matching origin (`PASARGUARD_E2_TEST_*`); operators must use that reference name. A neutral
  name is a future backend change, deliberately not made here.
- Installer security: code runs from the cloned checkout only; updates fetch from the official
  repository with fast-forward checks; no `curl | bash`; secrets on stdin or in 0600 files;
  subprocesses use argument lists (no shell); domains, names, ports and paths are validated;
  removal acts only on resources labelled with the instance ID.

## 5. Licence and publication (owner decisions)

No licence file exists and none was added. Options for the owner: proprietary / all rights
reserved (current state), source-available (e.g. a non-commercial licence), or an open-source
licence such as AGPL-3.0 (network use must share changes), GPL-3.0, Apache-2.0 or MIT. Choosing
one is a legal decision; the README states that no licence has been granted.

Suggested GitHub "About": *Self-hosted Telegram platform for selling and managing VPN
subscriptions — Persian bot, payment-only Mini App, Flex OS admin, PasarGuard integration and a
guided server installer.* Topics: `telegram-bot`, `telegram-mini-app`, `vpn`, `pasarguard`,
`self-hosted`, `fastapi`, `aiogram`, `nextjs`, `docker-compose`, `persian`.

Owner publication steps, in order:
1. Review and merge the pull request.
2. Decide the PasarGuard test hostname question (§4) and the licence (§5).
3. Enable *Private vulnerability reporting* (SECURITY.md relies on it).
4. Install on a fresh disposable server with real DNS, run the live checklist in
   `PHASE6_CHECKPOINT.md` §8, then on the production server.
5. Tag the first release (`v1.0.0`); `flexvpn update` follows release tags by default.
6. Change visibility to public, set the About text and topics.

## 6. Verdict

**READY FOR OWNER PUBLICATION REVIEW** — conditional on green CI for the final commit of the
pull request. Publication itself remains blocked on the owner decisions above (licence,
PasarGuard test hostname, visibility) and on live verification, none of which can be completed
by development work.

## 7. Public-release security audit (2026-11-28)

Scope: every branch, every GitHub pull-request ref (88 refs, 411 commits, 4,336 distinct file
versions, 1,414 paths ever committed), all commit messages and author identities, the working
tree, 18 issues and 81 pull requests with all their comments, workflow definitions and
artifacts, and every image (metadata, visible text, QR codes). Tools: gitleaks 8.28.0,
TruffleHog 3.90.6 (later runs without network verification), git-filter-repo, and pattern
searches for IP addresses, domains, e-mail addresses, Iranian mobile numbers, Luhn-valid card
numbers, IBANs, Telegram tokens and IDs, VPN subscription links, private keys and AI-session
links, followed by manual review of every hit.

Findings (no values are reproduced here):

| Area | Finding | Action |
| --- | --- | --- |
| Credentials | none: no token, key, password, private key or connection string with a real value in any version | — |
| Infrastructure | the private test-panel hostname (2 files, history since `a3d4490`) | placeholder in the tree; history rewrite |
| Identity | personal author e-mail addresses on 186 commits | history rewrite maps them to the GitHub `noreply` address |
| Development sessions | private AI-session links in 256 commit messages and 50 pull-request descriptions | history rewrite removes the commit lines; PR descriptions need an owner edit |
| Financial / personal data | none: card numbers are synthetic or fail the Luhn check, the IBAN is the public ISO example, phone numbers are placeholders | — |
| Images | 47 PNG and 25 SVG versions are synthetic previews or illustrations; no metadata, no QR codes, no real identifiers | — |
| Issues / PR comments / Actions | no secrets; no workflow uploads artifacts; run metadata keeps old commit messages | owner may delete old runs |

The history rewrite (domain replacement, author mapping, session-line removal) was verified on a
local copy: identical commit counts on every branch, identical final trees except the two
replaced lines, and clean gitleaks/TruffleHog/pattern rescans. It is applied to GitHub only by a
coordinated, owner-approved force-push; GitHub-managed `refs/pull/*` and cached views need a
GitHub Support request.

Code review found no Critical or High issue: of 282 API routes only six are unauthenticated by
design (health, public brand, Telegram admin login, Mini App session from signed `initData`,
HMAC-signed SMS webhook), all with server-side verification; the admin BFF is allow-listed;
backup and restore archives are path-checked; the generated Compose override publishes no
database or Redis port. Dependency advisories were fixed by patch updates (CHANGELOG
"Security"). Remaining lower-severity items: Pillow 12.x advisories (fixed only in 13.x, outside
the declared `<13` range; Pillow only draws server-generated images and never decodes uploads),
moderate advisories in development-only lint tooling, and Redis without a password on the
instance-internal network.

**Status: NOT READY — VERIFICATION INCOMPLETE** until the owner approves and performs the
force-push of the rewritten history, the old pull-request references are purged by GitHub
Support, and the first real installation is verified. The step-by-step guide for that first
installation is [installation/FIRST_INSTALL_UBUNTU_24.04.fa.md](../installation/FIRST_INSTALL_UBUNTU_24.04.fa.md).

## 8. Completion round (2026-11-29)

The repository is public. The owner approved the guarded history rewrite, the removal of
superseded branches and pull-request clean-up.

**Dependencies.** `pip-audit` (67 runtime packages and the development set) and `npm audit`
report no known vulnerability after Pillow 13.0, aiohttp 3.14.5, Next.js 16.4.6 and
typescript-eslint 8.74 / minimatch 11.0.9. The `Dependency audit` workflow keeps checking.

**Base images** (Trivy, HIGH and CRITICAL only, before → after the patch updates):
python 61 → 54, node 66 → 45, postgres 52 → 33, redis 24 → 7. What remains has no fix in the
image or no reachable path:

| Image | Finding | Why it is not reachable / not fixed here |
| --- | --- | --- |
| python 3.12.16-slim, node 24.22.3-bookworm-slim | Debian `util-linux` family (HIGH, no fixed package) | local administration tools, never run by the services |
| both Debian images | `libzstd1` CVE-2026-124851 (HIGH), node also PAM CVE-2025-6020 (HIGH) | fixed Debian packages exist; picked up when the upstream images are rebuilt; PAM needs an interactive login, which the containers do not offer |
| node 24.22.3-bookworm-slim | `zlib1g` CVE-2023-45853 (CRITICAL, no fix) | affects only zlib's bundled `minizip`, which nothing in the image uses |
| node 24.22.3-bookworm-slim | `undici` (CVE-2026-109383, -109869, -19534, -87018) and `brace-expansion` (CVE-2026-102276, -102278) inside the npm CLI | belong to the npm CLI itself; the services only use npm to start a script, which makes no HTTP request and expands no user glob |
| postgres 17.12-alpine | Go standard library in `gosu` (26, one CRITICAL, e.g. CVE-2025-68121), `libxml2` (7 HIGH) | `gosu` only drops privileges at start; PostgreSQL is on the instance-internal network and never published |
| redis 8.0.6-alpine | OpenSSL CVE-2026-45447, CVE-2026-84782; musl CVE-2026-107891; zlib CVE-2026-85091 (HIGH) | Redis is internal-only and uses no TLS; fixed in later upstream rebuilds |

No Critical or High finding with a reachable, exploitable path remains. Refresh the tags when
upstream publishes rebuilt images (the weekly audit and Dependabot alerts report them).

**Old branches.** `feat/phase4-a-telegram-core-commerce` equals its merged PR #19;
`feat/p5-part2-telegram-reliability` adds one superseded status line after merged PR #37;
`claude/flexvpn-ui-redesign-d1-d2-tyu63n` is merged PR #90 plus an early Stage 6B commit that
PR #91 superseded (every Stage 6B marker occurs more often on `main`);
`docs/live-payment-sms-issues-40-44-handoff-20261021` is PR #45, closed by the owner as
superseded by #47; `docs/live-bugfix-backlog-20261020` and
`docs/p5-post-live-reliability-approved-scope` are planning documents whose later versions are
on `main`. None holds unmerged essential work. A verified private backup of the original
history (all 92 references, 414 commits) is kept off GitHub; the branches are deleted in the
same owner step that moves `main` to the rewritten history (the agent session may push only its
own branch). Read-only `refs/pull/*` references still point at old commits until GitHub Support
removes them.

**Benchmarks.** Both payment packs re-run on the new dependency set give results identical to
Stage 5 (`payment-auto-approval-benchmark/2026-11-29-public-release/`).

**Installer lifecycle** (`.github/workflows/installer-lifecycle.yml`, GitHub run 46252921949 on
`5f2cd5c`, Ubuntu 24.04 with Caddy and 22.04 in manual proxy mode; all four jobs green):
anonymous clone; bare-image prerequisites (Docker Engine and Compose installed from Docker's
repository); read-only preflight; install interrupted with Ctrl+C after the database phase and
resumed; every service healthy, schema at head, loopback-only ports, no token in `config show`
or state, `instance.env` 0600; Caddy site validated; restart, repair; backup, verify, list,
export and guarded restore (pre-restore database retained); credential-free update check;
server-migration rehearsal (export, purge, fresh install, import, restore under the new
installation); application-only removal keeps the five volumes and repair rebuilds; purge
leaves an unrelated container, volume, Compose project and port untouched. Not covered by that
run: the update from an older `main` commit (`update --channel main` apply and the downgrade
refusal), which runs only on `main` and therefore runs on the first push after `main` moves.
Fixed on the way (test script only, no product change): Ctrl+C never reached a background job
(SIGINT ignored without job control), exit code 3 ("installed with warnings", expected for the
`.example` names) stopped `bash -e` steps, an imported backup has its own id, and a restore that
keeps maintenance mode writes one new maintenance row.

**Backend backup tests.** The 11 tests of `test_phase5b3_backups.py` skip when the local
`pg_dump` is older than the server (PostgreSQL 17); with a PostgreSQL 17 client they pass
(11/11). CI installs that client, so they run there.
