# Admin controls waiting for stage 6 screens

Stage 5 (spec §6.2, §6.3; PRs #69–#75 and the supplement) built the backend, API and BFF for every
row of [ADMIN_CAPABILITY_MATRIX.md](ADMIN_CAPABILITY_MATRIX.md). This list is the stage 6 contract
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

## 1. Cards: holder-name correction (G1)

- **API:** `POST payments/destinations/{id}/details`
  `{recipient_name, expected_recipient_name, reason}` + Idempotency-Key → `{id}` (route change).
- **Permission:** `payments.manage`.
- **Behavior:** the stored number is reused (never asked); the card keeps its attempts and SMS
  route; the old details stay in history.
- **409:** `stale` (name changed meanwhile), `unchanged`, `details_unavailable`.
- **Accept when:** on the card list («بانک‌ها») an «اصلاح نام صاحب کارت» action prefilled with the
  current name saves with a reason, shows the new name, and a stale screen reloads.

## 2. Cards: replacement for a new number (G1)

- **API:** `POST payments/destinations/{id}/replace`
  `{number, recipient_name?, bank_id?, move_mappings, reason}` + Idempotency-Key → `{id}` of the
  new card. Card list rows carry `replaces` / `replaced_by`.
- **Permission:** `payments.manage`; with `move_mappings` also `sms.manage`.
- **Behavior:** the new number is validated like a new card; the old card is retired for good
  (inactive, not payable) with its history; its open attempts keep matching on it. With
  `move_mappings` its enabled SMS mappings move to the new card — refused while the old card can
  still be paid (open window, SMS grace, late window, or an undecided review).
- **409:** `card_format`, `card_checksum`, `same_number` (offer the holder-name correction),
  `already_replaced`, `destination_exists`, `destination_receiving` (say: stop new payments on the
  old card, decide its open reviews, and retry after its payments end), `mapping_bank_mismatch`.
- **Accept when:** the flow asks only for the new number (masked after entry), states whether
  SMS routes move, explains `destination_receiving`, and the list shows the retired card linked
  to its replacement.

## 3. SMS mapping copy or move (G2)

- **API:** `POST payments/mappings/{id}/copy`
  `{device_id, sim_number, destination_id, move, expected_enabled, reason}` + Idempotency-Key →
  `{id}` of the target mapping. Source list: `GET payments/mappings`.
- **Permission:** `sms.manage` (read: `sms.read`).
- **Behavior:** reuses the stored account hash (no digits). Same card on another phone or SIM:
  copy or move. Another card: move only, and only after the source card's payments end.
- **409:** `stale`, `unchanged`, `move_required`, `destination_receiving`, `mapping_conflict`,
  `mapping_bank_mismatch`, `destination_replaced`; 404 for an unknown phone or card.
- **Accept when:** «انتقال/کپی نگاشت» on a mapping row picks phone, SIM and card from lists,
  defaults to «انتقال», and the list never shows two enabled routes for one phone, SIM and account.

## 4. Roles: archive and restore (G4)

- **API:** `POST roles/{id}/archive`, `POST roles/{id}/restore` `{expected_version}` →
  `{version}`; `GET roles?include_archived=true` (rows carry `archived_at`).
- **Permission:** `roles.manage` plus authority over the role's grants (read: `roles.read`).
- **Behavior:** only unassigned roles; never the owner role; never deleted; archived roles are
  hidden from pickers, cannot be assigned or edited, and keep name and grants on restore.
- **409:** `stale`, `role_assigned` (say which admins to change first), `already_archived`,
  `not_archived`, `owner_role_protected`, `exceeds_authority`, `role_archived` (in assignment and
  admin creation).
- **Accept when:** the roles page has «بایگانی» / «بازیابی» with confirmation and a filter for
  archived roles; the admin role picker never offers an archived role.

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
  `GET providers/operations/{id}/history`.
- **Permission:** `refunds.read` + `payment_review.read`; `providers.read`.
- **Accept when:** the refund page shows the order's receipts as private previews (no download
  link cached, no-store), and a provider operation opens its event history.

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

## Owner decision pending

- **G11 — archived categories and plans.** Archiving is final today (roadmap §9). It conflicts
  with the "archive and restore" principle of spec §6.3. Proposed safe solution, not built:
  allow exactly one transition, archived → disabled (never straight to sellable), audited as an
  update; a plan of an archived category is restored only after its category; versions, orders
  and history stay untouched; a new migration relaxes `protect_catalog_record` for that
  transition only. The screen would then add «بازیابی» to archived rows. A plan's category is
  fixed by the same trigger; moving a plan between categories would only change shop navigation
  (reports do not group by category) and can be decided together. Needs the owner's approval
  because it changes an approved rule.
