# AGENTS.md — FlexVPN Contributor Instructions
Applies to the entire repository. Always read `FLEXVPN_SPEC.md` AND `docs/REQUIREMENTS_TRACEABILITY.md` before coding. The specification is the authoritative list of approved features, payment boundaries and design decisions; the 89-item register prevents omissions.

## New owner-approved P5 documentation (2026-10-15) — approval gated

A NEW, separate phase P5 is planned in [docs/P5_LIVE_BOT_RELIABILITY_MASTER_PLAN.md](docs/P5_LIVE_BOT_RELIABILITY_MASTER_PLAN.md), following actual PasarGuard + Telegram trial testing. **READ THE ENTIRE DOCUMENT before any P5 planning, prompts, implementation or related advice.** It records all 14 owner issues, X01–X12 findings, the exact 8-character random PasarGuard username rule, manual provider refresh + 2–5 minute background polling, complete button audit, per-installation branding and byte-precise PasarGuard quotas. The work is split into exactly three sequential substantial parts.

**Status 2026-10-18:** Parts 1 and 2 merged (PRs #36, #37; owner-reported live acceptance). Part 3 (including owner decisions A–D and the first-sale addendum 8A–8E) implemented on `feat/p5-part3-quota-branding-chat-commerce` under the owner's 2026-10-18 authorization (design pause waived for that task only) and merged as PR #38 (`main` `71bbb43`, verified from git history 2026-10-20) — record in §15 of the plan. No fourth P5 part exists.

**Original authorization = documentation/planning ONLY, not implementation.** After the owner separately confirms this saved documentation, an assistant may provide the requested Part 1 prompt; that prompt must make Claude explain the proposed Part 1 and wait for ANOTHER explicit owner approval **before editing code**. Parts 2 and 3 each require their own explicit explanation and coding approval. No unapproved PR creation/merge or production deployment.

Historical P1–P4 milestones below remain historical and P3's 200-user load gate remains DEFERRED/UNVERIFIED; the later 2026-10-15 owner decision creates P5 without turning the former four-phase record into five retrospectively. Large simultaneous-user capacity testing (50/100/200/500/1000) is **out of P5 scope**; safety-focused concurrency tests are still necessary.

## Live payment auto-approval recovery and Admin CRUD (owner brief 2026-10-20)

Rules for exact-amount ownership, the 1,500-toman uplift ceiling, bank-minute attribution and honest review decisions are in `FLEXVPN_SPEC.md` §4.3 (source: `docs/prompts/CLAUDE_LIVE_PAYMENT_AUTO_APPROVAL_AND_ADMIN_CRUD_EN.txt`). Implemented on branch `fix/live-payment-auto-approval`, pending owner review, not merged or deployed. Evidence is in `docs/payment-auto-approval-benchmark/` and `docs/ADMIN_CRUD_AUDIT_20261020.md`. Any change to the matcher or quoting must rerun that benchmark with an unchanged oracle.

## Bank SMS, attribution, cards and phone connectivity (Issues #40–#44, owner approval 2026-10-21)

Rules are in `FLEXVPN_SPEC.md` §4.4. Implemented on branch `fix/payment-sms-40-44`; pending owner review, not merged or deployed. Evidence: `docs/SMS_CONNECTIVITY_AND_PING_COST_20261021.md` and `docs/payment-auto-approval-benchmark/2026-10-21/` (v1 oracle unchanged, plus the v2 pack). Merging, deploying, running migrations on the main server, changing phone settings or testing with real money each need the owner's separate approval.

## Active post-Phase-6 quality and launch roadmap (owner re-prioritized 2026-10-14)

For ANY work concerning bot speed/CPU, global DB locks, rendering, Telegram native UI,
Premium emojis, colored buttons, Persian RTL, optional Rich Messages, channel popup,
200-user launch readiness, Admin Back, installer or Caddy: **read
`docs/QUALITY_PERFORMANCE_PHASE_PLAN.md` in full at the beginning**, and re-check its
latest GitHub revision BEFORE giving any next-step implementation guidance.

**STRICT OWNER PROMPT APPROVAL:** NEVER draft or deliver a Claude/Codex/AI implementation
prompt unless the owner has explicitly requested or approved a prompt in the current
conversation. A request to update GitHub, choose priorities, explain a bug, or discuss
a phase is NOT authorization to write a prompt. Do not silently begin a phase.

The roadmap has **exactly four ordered phases**:
P1 speed/CPU/backend concurrency (FIRST), P2 Premium Telegram appearance/RTL/navigation
(SECOND), P3 isolated 200-active-user capacity and sales-readiness checks (THIRD),
P4 English-only server installer/Back/Caddy + deferred Admin Web Back (LAST).
Do not follow older installer-first Q0–Q5 ordering or draft a Q1 installer prompt.

Follow owner issue IDs U01–U15, the V1–V15 findings, R1–R12 solutions and
S1–S12 runtime hypotheses without omissions. On explicitly approved implementations,
update the roadmap's evidence/status ledger and `docs/IMPLEMENTATION_STATUS.md`;
never call a phase VERIFIED without executed tests and evidence. No unapproved
merge, live deployment or weakening of financial/identity/security invariants.
`FLEXVPN_SPEC.md` remains authoritative for established product policies.

## Mission and workflow
- Build the **actual executable** system, not speculative mockups or slideware. Finish all agreed capabilities before public launch, but make small reviewable changes on topic branches with clear commits/PRs.
- Respect existing implementation; inspect before editing. Do not rewrite modules that already work or invent a new architecture for each task.
- If scope or a provider contract is uncertain, state the blocker and isolate behind a documented interface and deterministic test fixture. Do not guess API response fields.
- Never claim a feature or integration was implemented, tested or deployed without evidence.

## Efficient Codex execution (preserve correctness)
- Treat the current task scope as a strict boundary: implement the requested slice completely, not adjacent phases, speculative abstractions, galleries, or redundant planning. Ask only for truly blocking information.
- At task start, inspect `git status`, current branch, `docs/IMPLEMENTATION_STATUS.md`, and the specific existing files affected. Read the approved specification and all relevant Q/F requirements before implementing; avoid repeatedly dumping unchanged full documents or traversing unrelated code.
- Reuse current abstractions/dependencies. Make small, focused changes. Do not reformat, regenerate, or rewrite unrelated files to save effort.
- Source comments must be concise. Prefer clear naming; omit decorative comments and comments restating code. Retain essential explanations for non-obvious business rules, financial calculations, security decisions, concurrency/idempotency, migration safety, and verified PasarGuard behavior.
- Keep tests substantive: run focused tests and lint/type checks for the changed modules. Run integration/regression tests whenever a change affects financial state, authorization, transactions, migrations, payment matching, or VPN lifecycle. Run the complete suite at integration/release checkpoints. Never skip important validations merely to save usage.
- Do not install optional packages or fetch external references without a demonstrated need. Use the existing pinned dependencies and local documentation first.
- Keep progress and final reports short: what changed, exact tests executed/results, blockers, branch/commit or PR reference, and the next scoped action. Do not restate entire specifications or print massive logs.
- If cloud workspace or tools remain unavailable, stop after a bounded diagnostic attempt and report the blocker; do not spend long cycles waiting or repeatedly retrying without new evidence. Never assert files were saved when tools were unavailable.
- Prefer a tested, coherent commit at the end of each completed slice. If interrupted or quota-limited, report the last confirmed persisted state and any uncommitted changes without assuming the task can resume automatically.
- These efficiency rules never override the specification, security/payment boundaries, user-visible functionality, requirement traceability, or truthful verification.

## Intended structure
- Backend: Python 3.12+, FastAPI, aiogram, PostgreSQL/Alembic, Redis and reliable worker.
- Admin web: Next.js, TypeScript, responsive Persian RTL, London Blue light glass visual language.
- Customer web: a **payment-only Telegram Mini App** receiving orders created by the bot. No service/account dashboard, wallet, subscription details, traffic, expiry or VPN configuration in the Mini App. The separate admin dashboard remains the full management system.
- VPN adapter: PasarGuard v1, with a boundary for later x-ui.
- Containerized local environment with Docker Compose and documented test commands. Adjust to actual repository only after recording rationale.

## Non-negotiable invariants
1. No secrets or actual personal bank/account/receipt details in git, test fixtures or logs. Keep `.env.example` placeholders only, never a real `.env`.
2. User did not request Telegram Stars; do not add it. Latest requested flow: bot creates order → payment-only Mini App → backend confirms payment → bot receives status. Confirm Telegram platform compatibility before enabling live checkout; Phase 1 contains no checkout implementation.
3. Store money as integers in a canonical currency unit; explicitly handle IRR to toman conversion. Ledger entries must be immutable, balanced and auditable. Use database transactions and constraints for concurrency.
4. Orders, wallet movements, provider provisioning, SMS processing and manual approvals MUST be idempotent. Two admins cannot simultaneously approve the same order. An SMS/receipt is not by itself conclusive evidence of payment.
5. Match deposits only; bank withdrawals, card purchases, OTPs and balance messages do not constitute deposits. Ambiguity triggers manual review.
6. Never assign the same reserved exact payment amount for concurrently matchable orders on the same destination card. Honor max uplift; don't reduce a configured price.
7. Renewal never adds time and its effect depends on service state, owned by the backend renewal planner: active renewal restarts validity at renewal for the new plan duration; never-used On Hold renewal adds traffic only and keeps first-connection validity; expired renewal returns to On Hold and starts at the next qualifying connection; disabled renewal stays disabled with traffic preserved and validity frozen until authorized re-enable. Unused GB carries forward plus newly purchased GB; Cross-Group renewal is blocked before payment. First connection starts new On Hold subscriptions.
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

## Approved Phase 1 clarification
- Telegram owns customer onboarding, dashboards, services, plan selection/orders, wallet, referrals, support and guides. The bot consumes admin-managed plans, prices, traffic, duration and rules; never hard-code them.
- First-install CLI wizard asks for bot token, owner numeric Telegram ID, optional username, and public payment/admin origins. Create configuration and the owner role transactionally/idempotently; no source editing. Username is descriptive, never proof of ownership.
- Phase 1 only: locked dependencies, executable API/web shells, local infrastructure, migration framework, minimal owner bootstrap schema, provider boundary, CI/tests and traceability. Full business schemas, auth flows and user features belong to later phases.
