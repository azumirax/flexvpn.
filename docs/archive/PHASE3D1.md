# Phase 3-D.1 implementation contract

Base main: `3fa39882cd5819a9385af9dd0130fa2d6f6ca0bd`. Feature branch:
`feat/phase3-d1-promotions-referrals-controls`. Sole next migration:
`0010_promotions_controls`; migrations 0001–0009 remain unchanged.

All services require a caller-owned transaction and authenticated/verified principals.
Customer principals remain the established trusted-ingress handoff, not a new public
login issuer. Admin routes under `/admin/customer-controls` use existing cookies,
live session/RBAC resolution and CSRF; idempotent writes require `Idempotency-Key`.

Discount preview mutates only the pending order's selected discount/net price. Commercial
catalog terms and every attempted valid snapshot stay immutable. Funding freezes selection;
to change a funded quote cancel and create another. At settlement revalidate original
policy eligibility/time and shared code limits; failure leaves the order/evidence/holds
unchanged for review/cancellation. Quoted uses are not reservations. Policy edits preserve
old versions; disabling a code stops new redemptions. Limits are counted across code versions.
No paid-provider fulfillment wait is involved.

A discounted settlement posts gross service consideration to awaiting-fulfillment liability
and an explicit discount expense debit, with net customer funding. A fully discounted order
therefore still has a positive balanced journal, without fake bank money or zero journal
lines. This is payment accounting, not finalized revenue/profit recognition. Uplift stays
in its original separate liability account. Future recognition must account for the discount.

Grant amounts/provenance/expiry and allocation records are immutable. Hold state determines
whether allocations are reserved, consumed or released. Existing holds survive expiry and
administrative zeroing; only unreserved availability is adjusted. Released expired grants
remain unavailable even before the expiry worker posts their adjustment. Legacy balance
checkpoints retain old ledger truth without inventing unavailable original grant history.
Any newly posted promotional ledger credit gets a linked bucket, including internal credits;
explicit admin grants retain their more specific provenance. No transfer/refund API is added.

Proven bank-to-cash credits minus all historical cash debits and active holds are a conservative
lower bound for eligible cash. Unknown/admin/referral cash never fabricates provenance. This
can undercount mixed-source cash commissions; later cash lots can improve precision. Bank
base always qualifies. Rate and base are persisted per settlement, including zero commissions.
One direct relationship only; no ancestor receives a payout. PostgreSQL guards and unique
identities defend financial retries separately from notification retries.

Lock order retains Phase 3-C's short payment pipeline fence → order → sorted wallet accounts.
Referral graph assignment uses that same short fence to prevent concurrent cycles, not a
full-table lock. Discount consumption writes a per-code revision fence. Promotional allocation
and zero/expiry operations reuse per-wallet write fences. External calls never run here.

`channel_membership.verify_telegram_membership` uses the existing aiogram Bot with bounded
`get_chat_member` calls and feeds `verify_membership`: snapshot configuration and user
in a short transaction, close it, call Telegram, persist a bounded result in a new transaction.
The adapter accepts member/administrator/creator, or restricted with `is_member`;
missing permission, invalid channel and API failures fail closed. Its SDK calls are tested
with deterministic mocks and real PostgreSQL, not a live Telegram account.
Use verification on /start, explicit recheck and purchase/renewal checkpoints; direct order
services deny when no unexpired successful current-config check exists. No per-button calls.
Final Bot ingress must catch neutral blocked-user denials without sending a block message.

Worker `customer_operations` expires unreserved grants and expands broadcasts in bounded
batches. Durable `broadcast.deliver`, `referral.earned`, and membership operational intents
remain for the future Telegram consumer. That consumer must recheck customer block state,
apply Telegram rate limits/retry-after and acknowledge independent recipient claims, outside
financial locks. At-least-once Telegram sends can repeat after an uncertain response; ledger
side effects cannot. No real Telegram/bank/provider sends are performed in this phase.

Validation (from `backend`, with dedicated PostgreSQL `*_test` database):

```
uv sync --frozen
TEST_DATABASE_URL=<url> .venv/bin/pytest -q tests/test_promotions_controls.py --tb=short
TEST_DATABASE_URL=<url> .venv/bin/pytest -q tests/test_promotions_migration.py --tb=short
TEST_DATABASE_URL=<url> .venv/bin/pytest -q --tb=short
.venv/bin/ruff check .
.venv/bin/ruff format --check .
.venv/bin/mypy src
FLEXVPN_DATABASE_URL=<url> .venv/bin/alembic heads
FLEXVPN_DATABASE_URL=<url> .venv/bin/alembic upgrade head
FLEXVPN_DATABASE_URL=<url> .venv/bin/alembic check
uv build --wheel
```

Downgrade is disposable maintenance only: it refuses D.1 history. Use a separate empty
scratch database for base downgrade/re-upgrade; never drop recorded grants, redemptions,
referrals or controls to make a production rollback pass. Existing financial audit and
posted history remain protected. No schema drop/reset is a production recovery procedure.


## Recovery requirement self-audit

Recovery preserved checkpoint `b4e1e677b358653386c0cf332272162d2f863ffb` and all
post-checkpoint edits. The earlier 101-test focused log is complete; the blocked full-suite
launch produced no process/log and is not counted as validation. The completion commit records
final full-suite, migration and installed-wheel evidence on the completed source tree.

- Discounts: both types; plan/purchase/renewal/time eligibility; total and purchaser limits;
  historical paid-buyer definition; preview/replacement; immutable policy and order snapshots;
  settlement-only usage and database race protection. Discount precedes wallet allocation.
- Promotional value: all three grant sources, optional expiry, deterministic expiry/age ordering,
  partial buckets and retained allocations, separate service-only wallet and expiry adjustments.
- Referrals: immutable one-level assignment and cycle/self protection; global snapshotted rate;
  repeated purchase/renewal settlement; proven real-money base; immediate ledger cash credit;
  duplicate/concurrent settlement safety; no referred identity in notification payload or copy.
- Main management: separate balances/search, cash/promo grants, zero each/both with explicit
  journal references, actor/reason/time audit and granular session-checked permissions.
- Customers: shared neutral blocking across all existing customer-authorized services and
  delivery eligibility, unblock without history loss. Final Bot ingress must silently ignore
  denial; no customer bot handlers or public customer-login issuer are invented here.
- Broadcasts: all/historical-buyers selection, bounded durable expansion, individual retry state;
  required channels: multiple versioned entries, actual server-side Telegram SDK adapter,
  recheck/short lifetime, leaving/configuration invalidation, conservative error intents, no
  locks during calls. The “عضو شدم” button invokes verification; clicks are never proof.
- Configured Android/iOS/Windows/macOS guides and support content; payment support continuity
  and secure opaque handoff remain required at every approved state in spec §4.2/§11.
- Future colored buttons/custom premium emoji, distinctive minimal-click Persian RTL and
  London Blue surfaces are synchronized. Per-admin accounting/P&L remains explicitly dropped.
- No refund execution, auto-renew engine, final gift UI, live PasarGuard fulfillment,
  polished customer/admin interfaces, backups or production deployment were added.
