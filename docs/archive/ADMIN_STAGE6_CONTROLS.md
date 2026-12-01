# Admin controls waiting for stage 6 screens

> **Status (Issue #89, Stage 6B branch `claude/stage6b-admin-redesign`, not merged):** items 5–11
> below now have Admin UI on that branch — G5 on `/wallets/[id]`, G8 in the customer trial tab, G9
> in the banner and bank-icon media library, G12 on `/refunds/[id]`, `/providers` and
> `/services/[id]`, G13 on the new `/gifts` and `/gifts/[id]`, 5E in Bot Settings, the bank key in
> the bank form — each verified in a real browser by `apps/admin/tests/stage6b-workflows.mjs`
> against the synthetic backend. Evidence per route: [ADMIN_STAGE6B_COVERAGE.md](../ADMIN_STAGE6B_COVERAGE.md).

Stage 5 (spec §6.2, §6.3; PRs #69–#75 and the supplement) built the backend, API and BFF for every
row of [ADMIN_CAPABILITY_MATRIX.md](../ADMIN_CAPABILITY_MATRIX.md). This list is the stage 6 contract
for the rows marked "6": what each screen calls, who may use it, how it behaves and when it is
accepted. Paths are relative to `/api/admin/` in the browser (BFF) and `/admin/` in the backend.
Nothing here may be dropped in stage 6 without an owner decision.

## Rules for every control

- Visible only to admins holding the permission named below (`can(...)`/`canOpen`); the backend
  checks again, so a hidden button is never the only protection.
- Labels follow spec §6.1: simple Persian, no internal codes. Every 409 code below gets a Persian
  message in `apps/admin/lib` (no raw code reaches the admin).
- Writes send `X-FlexVPN-CSRF` through the BFF; financial and route writes also send a fresh
  `Idempotency-Key` per confirmed action and reuse it on retry of the same action.
- `expected_*` fields carry the value the screen showed; a 409 `stale` reloads the record and
  says it changed.
- Destructive, financial or route-changing actions show a confirmation that states the effect,
  and a required reason where the API requires one.
- No card number, account digits, account hash or private file path is ever shown or logged;
  the UI shows masked digits only.
- Design follows the approved `DESIGN.md` (D4); RTL, both Telegram themes, 320–1440 px.

## 1–3. Built in Issue #78 (no longer stage 6 work)

Items 1 (card holder-name correction, G1), 2 (card replacement, G1) and 3 (SMS mapping copy or
move, G2) were built in the current Admin Web by Issue #78 PR 1, together with delete, archive and
restore for cards, SMS phones, parsers and mappings (spec §6.4; design
[ISSUE78_DELETE_REPLACE_DESIGN.md](ISSUE78_DELETE_REPLACE_DESIGN.md) §2). The numbering of the
remaining items is kept so existing references stay valid.

## 4. Built in Issue #78 (no longer stage 6 work)

Item 4 (role archive and restore, G4) was built on the current roles page by Issue #78 PR 3, with
the «بایگانی» filter, together with R10 (select all / clear all within the admin's authority)
and R11 (logical admin removal). See
[ISSUE78_DELETE_REPLACE_DESIGN.md](ISSUE78_DELETE_REPLACE_DESIGN.md) §5–§6.

## 5. Wallet credit reversal (G5)

- **API:** `POST customer-controls/wallet-adjustments/{event}/reverse` `{reason}` +
  Idempotency-Key → `{id}` of the reversal event. `GET wallets/{user}` events carry
  `reversed_by_event_id`; reversal events have action `grant_reversal`.
- **Permission:** the original grant's: `wallet_admin.adjust` (cash) or `promotional.grant`.
- **Behavior:** reverses one manual cash or promotional grant exactly and completely, as a new
  balanced entry; other credits are untouched; holds are never touched.
- **409:** `already_reversed`, `grant_expired`, `grant_used` (spent or reserved),
  `insufficient_balance`, `adjustment_unavailable`.
- **Accept when:** each unreversed manual grant in the wallet history has «برگشت این اعتبار»
  with the amount and a required reason in the confirmation; a reversed grant shows its reversal.

## 6. Test grants and reset history (G8)

- **API:** `GET test-grants` (filters as the API offers), `GET test-offer-resets/{user}`.
- **Permission:** `trials.read`.
- **Accept when:** the customer's test tab lists grants and reset history read-only next to the
  existing reset actions.

## 7. Media: restore and rename (G9)

- **API:** `POST assets/{id}/restore` (idempotent); `POST assets/{id}/label`
  `{label, expected_label}`; `GET assets?purpose=…&include_archived=true`.
- **Permission:** `content.manage` for banners, `payments.manage` for bank icons.
- **409:** `stale`, `asset_label_invalid` (1–200 characters), `asset_in_use` (archive).
- **Accept when:** the media library shows archived items on request with «بازیابی», and every
  item can be renamed inline.

## 8. Refund receipts and provider-operation history (G12)

- **API:** `GET refunds/{id}/receipts` (ids); image relay `/api/refund-receipts/{refund}/{receipt}`;
  `GET providers/operations?status=…&subscription_id=…&limit=…&offset=…` (status is one of the
  backend's `OperationStatus` values, or omitted for all); `GET providers/operations/{id}/history`.
- **Permission:** `refunds.read` + `payment_review.read`; `providers.read`.
- **Accept when:** the refund page shows the order's receipts as private previews (no download
  link cached, no-store); `/providers` lists operations of any status (uncertain by default,
  failed, running, pending, succeeded, refunded, all) and the service page lists that service's
  operations, each opening its event history. The API offers no other filter (no provider,
  operation type or date range), so the Admin offers none.

## 9. Gift orders (G13)

- **API:** `GET gifts?purchaser_user_id=…&beneficiary_user_id=…&limit=…&offset=…`,
  `GET gifts/{order_id}`.
- **Permission:** `gifts.read`.
- **Accept when:** a gift list (and the customer page's buyer and recipient filters) opens each
  gift's detail, linking to the order and the delivered service.

## 10. Chat retention (5E)

- **API:** `GET customer-controls/chat-retention` → values in force, `sources` (environment,
  panel or default), published values, limits; `POST customer-controls/chat-retention`
  `{short_seconds, status_seconds, rejection_seconds}` + Idempotency-Key.
- **Permission:** `notification_settings.read` / `notification_settings.manage`.
- **Behavior:** an explicitly set environment value wins over the panel; changes apply to
  messages delivered afterwards (spec §4.8), within a minute.
- **Accept when:** the bot settings page edits the three times in minutes/hours within the
  limits and marks a value fixed by the server environment as not editable.

## 11. Bank key

- **API:** existing `POST payments/banks/{id}` (`key` is accepted).
- **Permission:** `payments.manage`.
- **Accept when:** the bank form lets the key be edited with its format hint.

## G11 — decided and built (Issue #78)

The owner decided G11 on 2026-11-03 (spec §6.4): an archived category or plan is restored to
«غیرفعال» (never straight to sale; a plan only after its category), and a plan may move to another
category. Issue #78 PR 2 built it in the current catalog screen together with delete or archive of
categories, plans and plan versions (design
[ISSUE78_DELETE_REPLACE_DESIGN.md](ISSUE78_DELETE_REPLACE_DESIGN.md) §3). It is no longer stage 6
work.
