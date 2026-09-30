# AGENTS.md — FlexVPN Contributor Instructions
Applies to the entire repository. Always read `FLEXVPN_SPEC.md` AND `docs/REQUIREMENTS_TRACEABILITY.md` before coding. The specification is the authoritative list of approved features, payment boundaries and design decisions; the 89-item register prevents omissions.

## Mission and workflow
- Build the **actual executable** system, not speculative mockups or slideware. Finish all agreed capabilities before public launch, but make small reviewable changes on topic branches with clear commits/PRs.
- Respect existing implementation; inspect before editing. Do not rewrite modules that already work or invent a new architecture for each task.
- If scope or a provider contract is uncertain, state the blocker and isolate behind a documented interface and deterministic test fixture. Do not guess API response fields.
- Never claim a feature or integration was implemented, tested or deployed without evidence.

## Intended structure
- Backend: Python 3.12+, FastAPI, aiogram, PostgreSQL/Alembic, Redis and reliable worker.
- Admin web: Next.js, TypeScript, responsive Persian RTL, London Blue light glass visual language.
- Independent external payment storefront is separate from Telegram user flows; it is **not a Telegram Mini App**.
- VPN adapter: PasarGuard v1, with a boundary for later x-ui.
- Containerized local environment with Docker Compose and documented test commands. Adjust to actual repository only after recording rationale.

## Non-negotiable invariants
1. No secrets or actual personal bank/account/receipt details in git, test fixtures or logs. Keep `.env.example` placeholders only, never a real `.env`.
2. User did not request Telegram Stars; do not add it. Also never build an external checkout link into a Telegram digital-service purchase to circumvent Telegram payment requirements. Independently operated website sales and Telegram account/service management remain separate.
3. Store money as integers in a canonical currency unit; explicitly handle IRR to toman conversion. Ledger entries must be immutable, balanced and auditable. Use database transactions and constraints for concurrency.
4. Orders, wallet movements, provider provisioning, SMS processing and manual approvals MUST be idempotent. Two admins cannot simultaneously approve the same order. An SMS/receipt is not by itself conclusive evidence of payment.
5. Match deposits only; bank withdrawals, card purchases, OTPs and balance messages do not constitute deposits. Ambiguity triggers manual review.
6. Never assign the same reserved exact payment amount for concurrently matchable orders on the same destination card. Honor max uplift; don't reduce a configured price.
7. Renewal resets the time entitlement to the new plan, never adds time; carry unused GB forward plus newly purchased GB. First connection starts new On Hold subscriptions.
8. Maintain precise admin RBAC on both endpoints and visible UI. Hiding a control alone is not authorization.
9. Do not manipulate, reset, restart or access production VPN services during development without explicit approval.
10. All features must have appropriate Persian RTL UX, uncluttered Telegram interactions, and consistent error/success states.

## Build and test discipline
- On first development task, create a reproducible local setup (Compose, migrations, seed fixtures, sample config) and write exact commands to README.
- Before each PR: run format/lint/type checking where defined, focused unit tests and affected integration tests. Add regression tests for bugs.
- Required financial/security tests: atomic order/amount reservations, multi-admin approvals, SMS credit/debit/OTP classification, wallet double-spend and transfers, retries, partial-wallet purchase, referral payouts/refunds, cost-aware net profit, refund policy enforcement.
- Required lifecycle tests: PasarGuard mock contract, initial On Hold, first connect, renewal timing reset, carryover traffic, no duplicate subscriptions after retries.
- Do not report "all tests passed" without having executed commands and recorded result. If tools/network unavailable, say which tests could not run.
- Before modifying financial models, API contracts or migrations: inspect dependencies, supply safe migrations and update tests; preserve ledger history.
- After each task, summarize changed paths, test commands/results, unmet specification requirements and next actionable module. Keep answers concise.

## Requirement completeness gate
- Before implementing a task, identify the exact Q## and F## requirements from `docs/REQUIREMENTS_TRACEABILITY.md` covered by it.
- Before declaring the full project finished, verify **every one of Q01-Q64 and F01-F25**, or report specific outstanding IDs with reasons. Design-only checkmarks do not count as functionality.
- Reference screenshots shared in the original user discussion are **not available as repo assets**. Do not hallucinate precise pixels or ask the user to expose real bank data in Git. The required UX is described in the written specification.

## Project status tracking
- Maintain `docs/IMPLEMENTATION_STATUS.md` with a checkable feature matrix (Not started / In progress / Verified / Blocked), relevant test evidence and specific blockers. Do not claim production ready until each required module is verified.
- Explicitly document assumptions and identify any real external details required from the owner only when needed for integration.
