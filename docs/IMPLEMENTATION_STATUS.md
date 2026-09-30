# Implementation status

This is implementation evidence, not a production-readiness claim. Phase 1 is implemented
and validated natively. End-to-end container startup remains unverified because the cloud
registry requests return `Forbidden`. No production services or real credentials were used.

## Phase 1 evidence

| Capability | Status | Evidence |
| --- | --- | --- |
| Python dependency lock and package | Verified | `uv sync --frozen`; imports, lint and strict mypy |
| FastAPI liveness/readiness | Verified | Real HTTP requests; readiness compares PostgreSQL revisions with the packaged migration graph and checks Redis; regression exercises a future head |
| Minimal identity/owner migration | Verified | PostgreSQL 17.11; upgrade, metadata drift check, downgrade and re-upgrade on disposable DB |
| First-install wizard (I01/I02) | Verified | Hidden-input prompt path, optional username, owner plus wildcard role grant, repeat/concurrent install, conflict preservation and DB rollback tests; incomplete grants rejected without regranting |
| Private configuration | Verified | 0600 atomic publication, no overwrite, runtime file/symlink checks, redacted CLI errors; DB failure retains complete config for retry |
| Payment/admin web shells | Verified | Both Next.js production builds, TypeScript and ESLint; HTTP health and Persian RTL page requests |
| Worker process | Verified | Celery worker responds to control ping through Redis; no business tasks claimed |
| Bot process shell | In progress | Configuration reader only; polling deliberately disabled until Phase 4 |
| Provider boundary | In progress | Application-side read protocol only; real API and mutation contract still required |
| Local Compose | Blocked | YAML validation passes; image pulls/builds/startup unavailable under current registry access |
| CI | In progress | Native checks and workflow syntax validated; installed-wheel and full container smoke gates configured; remote Actions not run |

Backend result after foundation review: **29 passed, 0 skipped, 0 failed**, including real
PostgreSQL/Redis integration. Four new regression cases failed before the fixes and pass now.
Installed-wheel migration discovery and live API readiness also passed outside the checkout.
`ruff check`, `ruff format --check`, `mypy src`, `alembic check`, web lint/typecheck and both
production builds are required checks. Test data and owner fixtures are synthetic. No real
Telegram or PasarGuard integration was attempted.

ESLint 9.39.5 is pinned because the Next.js React plugin currently fails under ESLint 10;
upgrade the plugin/tool pair together. The installed Starlette test client emits a dependency
deprecation warning for httpx; it does not skip or fail tests.

## Per-requirement delivery map

No full Q/F feature is marked Verified just because its shell or design exists. In progress
means Phase 1 supplies part of the foundation; the acceptance gate remains outstanding.

| ID | Component | Phase | Status | Remaining verification gate |
| --- | --- | --- | --- | --- |
| Q01 | Telegram / identity | 2, 4 | Not started | Authenticated native flows, real counts, one-time onboarding |
| Q02 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| Q03 | Payment-only Mini App boundary | 3, 4, 6 | In progress | Verified bot order handoff; no customer dashboard or account views |
| Q04 | UI and client integration | 4, 5, 6 | In progress | Persian RTL, responsive views, graphics and verified fallbacks |
| Q05 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| Q06 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| Q07 | Telegram / identity | 2, 4 | Not started | Authenticated native flows, real counts, one-time onboarding |
| Q08 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| Q09 | Admin catalog and configuration | 2, 5 | Not started | Admin changes drive bot behavior; preserve historical policy/price versions |
| Q10 | Admin catalog and configuration | 2, 5 | Not started | Admin changes drive bot behavior; preserve historical policy/price versions |
| Q11 | Admin catalog and configuration | 2, 5 | Not started | Admin changes drive bot behavior; preserve historical policy/price versions |
| Q12 | Subscriptions / PasarGuard | 2, 3, 4, 5 | Not started | Verified provider contract; trial, first-connect, renewal, rollover and retries |
| Q13 | Subscriptions / PasarGuard | 2, 3, 4, 5 | Not started | Verified provider contract; trial, first-connect, renewal, rollover and retries |
| Q14 | Subscriptions / PasarGuard | 2, 3, 4, 5 | Not started | Verified provider contract; trial, first-connect, renewal, rollover and retries |
| Q15 | Subscriptions / PasarGuard | 2, 3, 4, 5 | Not started | Verified provider contract; trial, first-connect, renewal, rollover and retries |
| Q16 | Subscriptions / PasarGuard | 2, 3, 4, 5 | Not started | Verified provider contract; trial, first-connect, renewal, rollover and retries |
| Q17 | Subscriptions / PasarGuard | 2, 3, 4, 5 | In progress | Verified provider contract; trial, first-connect, renewal, rollover and retries |
| Q18 | Subscriptions / PasarGuard | 2, 3, 4, 5 | In progress | Verified provider contract; trial, first-connect, renewal, rollover and retries |
| Q19 | Admin catalog and configuration | 2, 5 | Not started | Admin changes drive bot behavior; preserve historical policy/price versions |
| Q20 | Subscriptions / PasarGuard | 2, 3, 4, 5 | Not started | Verified provider contract; trial, first-connect, renewal, rollover and retries |
| Q21 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| Q22 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| Q23 | Payment-only Mini App boundary | 3, 4, 6 | In progress | Verified bot order handoff; no customer dashboard or account views |
| Q24 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q25 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q26 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q27 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q28 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q29 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q30 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q31 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q32 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q33 | Wallet / economics / resellers | 2, 3, 5 | Not started | Balanced accounting, concurrent spend, partial funding, bonus/referral and cost rules |
| Q34 | Wallet / economics / resellers | 2, 3, 5 | Not started | Balanced accounting, concurrent spend, partial funding, bonus/referral and cost rules |
| Q35 | Wallet / economics / resellers | 2, 3, 5 | Not started | Balanced accounting, concurrent spend, partial funding, bonus/referral and cost rules |
| Q36 | Telegram / identity | 2, 4 | Not started | Authenticated native flows, real counts, one-time onboarding |
| Q37 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q38 | Wallet / economics / resellers | 2, 3, 5 | Not started | Balanced accounting, concurrent spend, partial funding, bonus/referral and cost rules |
| Q39 | Wallet / economics / resellers | 2, 3, 5 | Not started | Balanced accounting, concurrent spend, partial funding, bonus/referral and cost rules |
| Q40 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q41 | Wallet / economics / resellers | 2, 3, 5 | Not started | Balanced accounting, concurrent spend, partial funding, bonus/referral and cost rules |
| Q42 | Telegram / identity | 2, 4 | In progress | Authenticated native flows, real counts, one-time onboarding |
| Q43 | Telegram / identity | 2, 4 | Not started | Authenticated native flows, real counts, one-time onboarding |
| Q44 | Support / notifications | 4, 5 | Not started | Assigned tickets, media, direct messages and rate-limited segmented broadcasts |
| Q45 | Subscriptions / PasarGuard | 2, 3, 4, 5 | Not started | Verified provider contract; trial, first-connect, renewal, rollover and retries |
| Q46 | Campaigns / gifts / lotteries | 3, 5 | Not started | Configured eligibility, atomic redemption and auditable grants/draws/cancellation |
| Q47 | Admin / access / reports | 2, 5 | In progress | Authenticated action/visibility permissions, correct dashboard and exports |
| Q48 | Admin / access / reports | 2, 5 | In progress | Authenticated action/visibility permissions, correct dashboard and exports |
| Q49 | Admin / access / reports | 2, 5 | Not started | Authenticated action/visibility permissions, correct dashboard and exports |
| Q50 | Admin catalog and configuration | 2, 5 | In progress | Admin changes drive bot behavior; preserve historical policy/price versions |
| Q51 | Support / notifications | 4, 5 | Not started | Assigned tickets, media, direct messages and rate-limited segmented broadcasts |
| Q52 | Admin / access / reports | 2, 5 | Not started | Authenticated action/visibility permissions, correct dashboard and exports |
| Q53 | Operations / release gates | 1, 2, 7 | In progress | Concurrent integration tests, privacy, load, HTTPS and isolated backup/restore evidence |
| Q54 | Operations / release gates | 1, 2, 7 | Not started | Concurrent integration tests, privacy, load, HTTPS and isolated backup/restore evidence |
| Q55 | Operations / release gates | 1, 2, 7 | Not started | Concurrent integration tests, privacy, load, HTTPS and isolated backup/restore evidence |
| Q56 | Admin catalog and configuration | 2, 5 | Not started | Admin changes drive bot behavior; preserve historical policy/price versions |
| Q57 | Operations / release gates | 1, 2, 7 | In progress | Concurrent integration tests, privacy, load, HTTPS and isolated backup/restore evidence |
| Q58 | Operations / release gates | 1, 2, 7 | In progress | Concurrent integration tests, privacy, load, HTTPS and isolated backup/restore evidence |
| Q59 | Operations / release gates | 1, 2, 7 | Not started | Concurrent integration tests, privacy, load, HTTPS and isolated backup/restore evidence |
| Q60 | Operations / release gates | 1, 2, 7 | In progress | Concurrent integration tests, privacy, load, HTTPS and isolated backup/restore evidence |
| Q61 | Architecture / scope | 1, 2, 7 | Not started | Modular internal services; no unrelated AI or public API; full requirement audit |
| Q62 | Architecture / scope | 1, 2, 7 | In progress | Modular internal services; no unrelated AI or public API; full requirement audit |
| Q63 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| Q64 | Architecture / scope | 1, 2, 7 | In progress | Modular internal services; no unrelated AI or public API; full requirement audit |
| F01 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| F02 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| F03 | Telegram / identity | 2, 4 | Not started | Authenticated native flows, real counts, one-time onboarding |
| F04 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| F05 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| F06 | Payment-only Mini App boundary | 3, 4, 6 | In progress | Verified bot order handoff; no customer dashboard or account views |
| F07 | Telegram / identity | 2, 4 | Not started | Authenticated native flows, real counts, one-time onboarding |
| F08 | Admin catalog and configuration | 2, 5 | Not started | Admin changes drive bot behavior; preserve historical policy/price versions |
| F09 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| F10 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| F11 | Payment-only Mini App boundary | 3, 4, 6 | In progress | Verified bot order handoff; no customer dashboard or account views |
| F12 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| F13 | UI and client integration | 4, 5, 6 | Not started | Persian RTL, responsive views, graphics and verified fallbacks |
| F14 | UI and client integration | 4, 5, 6 | In progress | Persian RTL, responsive views, graphics and verified fallbacks |
| F15 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| F16 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| F17 | Payment-only Mini App boundary | 3, 4, 6 | Not started | Verified bot order handoff; no customer dashboard or account views |
| F18 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| F19 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| F20 | Wallet / economics / resellers | 2, 3, 5 | Not started | Balanced accounting, concurrent spend, partial funding, bonus/referral and cost rules |
| F21 | Wallet / economics / resellers | 2, 3, 5 | Not started | Balanced accounting, concurrent spend, partial funding, bonus/referral and cost rules |
| F22 | Subscriptions / PasarGuard | 2, 3, 4, 5 | Not started | Verified provider contract; trial, first-connect, renewal, rollover and retries |
| F23 | Refunds | 3, 5 | Not started | Server eligibility, source-card verification, manual payout and accounting reversals |
| F24 | Payments / review / SMS | 3, 5 | Not started | Credit-only matching, unique reservations, timing, races and duplicate approval |
| F25 | Operations / release gates | 1, 2, 7 | In progress | Concurrent integration tests, privacy, load, HTTPS and isolated backup/restore evidence |

## Added clarification requirements

- I01/I02: wizard and owner bootstrap verified locally; actual token authenticity, server
  deployment, DNS and TLS remain untested.
- I03: In progress. Bot/admin ownership of configuration is recorded; catalog/configuration
  APIs and admin screens are Phase 2/5. No plans or prices are hard-coded.
- I04: In progress. Current payment shell has no forbidden customer views; functional
  order handoff, receipt upload and status are Phase 3/4.

## Concrete remaining dependencies

- Registry-enabled host: build images and run the complete Compose startup and wizard.
- PasarGuard: version, authoritative schema and authorized test account; confirm first
  connection, counter semantics, atomic renewal and recovery from uncertain outcomes.
- Payment: forwarding app authentication/message contract, synthetic bank formats and
  destination mapping, late-payment grace; platform compatibility before live Mini App checkout.
- Finance: approve commission base, bonus transfer/refund policy, uplift and cost/profit
  recognition before implementing those rules.
- Production: target resources, domains, securely supplied credentials, backup destination
  and retention. None is needed to continue backend development with local fixtures.

Next actionable module: **Phase 2 database and backend core**, after separate authorization.
Full financial and lifecycle tests are outstanding because their modules do not exist yet.

Foundation review conclusion: ready for Phase 2 development after the documented corrections.
Container deployment verification is still outstanding; see [PHASE1_REVIEW.md](PHASE1_REVIEW.md).
