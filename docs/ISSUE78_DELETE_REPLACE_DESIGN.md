# Issue #78: delete, replace and restore controls (technical design)

**Status: approved design, implemented in four sequential PRs** (§8). PR 1 (R1–R5, `0038`), PR 2
(R6–R8, G11, `0039`), PR 3 (R10, R11, G4, `0040`) and PR 4 (R9, `0041`) are implemented; see `docs/IMPLEMENTATION_STATUS.md` for the evidence of each PR. This is the execution
reference for [Issue #78](https://github.com/azumirax/flexvpn./issues/78). It was written against
`main` at `2772cca` (migrations up to `0037`); the owner approved the decisions in §0 on
2026-11-03 and authorized execution and merge the same day. Paths are relative to
`backend/src/flexvpn/` and `apps/admin/` unless stated.

## 0. Owner decisions implemented here (2026-11-03)

- **Every control is real.** Each of R1–R11 gets a working control in the current Admin Web.
  API or BFF alone is not "done".
- **Physical delete vs archive.** A record with no protected dependency is physically deleted.
  Otherwise it is archived: hidden from lists and pickers, history intact, and reachable only
  through an archive filter.
- **How the outcome is decided.** Each entity runs an explicit, short dependency check in the
  backend. Foreign keys, triggers and constraints are the final guard. A raw FK error or a 500
  is never acceptable.
- **G11 replaced.** An archived category or product is restored to *disabled*, and a product
  may change category.
- **R8 versions.** An unused version may be physically deleted. A used version is archived, not
  destroyed. Removing the current version withdraws the selection safely.
- **R9 PasarGuard.** Two independent operations:
  - A: same panel, new address or key;
  - B: a new panel.

  One connection takes new services. Earlier connections remain enabled for existing-account link/usage and permitted administration, but must NOT renew or auto-renew legacy subscriptions after a different-panel cutover. Instead the bot directs users to a fresh purchase on the new primary. The authenticated admin Mini App may copy bot catalog plans to new-provider mappings; the customer payment Mini App remains payment-only. Users are never migrated automatically. API keys stay on the
  server, one secret reference per panel.
- **R10.** Select all / clear all, limited to permissions the admin may grant. Fix the
  own-scope bug.
- **R11.** Logical removal. The admin's customers and tickets are released with audit. Re-adding
  the admin never restores old roles. G14 is not rebuilt.
- **Migrations.** One big migration is not required; §7 decides the split.
- **Reuse.** G1, G2 and G4 backends are reused, not rewritten. Their Stage 6 screens move into
  this issue.

## 1. Shared removal pattern (no generic engine)

### 1.1 API

Entities with removal get:

- `GET <entity>/{id}/removal` returns
  `{outcome: "delete"|"archive", counts: {name: int}, effects: [code], blocker: code|null}`.
  It requires the entity's manage permission.
- `POST <entity>/{id}/remove` takes `{expected_outcome, reason}` and returns
  `{outcome: "deleted"|"archived"}`. An `Idempotency-Key` is required for payment, SMS,
  provider and admin entities.
- `POST <entity>/{id}/restore` exists only where §2–§6 list it.

Rules:

- **Checks live in the domain module.** Each module that owns the entity implements
  `removal_plan(session, id)` from the fixed reference list given for that entity below.
  `remove(...)` locks the row, recomputes the plan, and refuses with `409 stale` when the
  outcome differs from `expected_outcome`. The admin never gets a result other than the one
  shown.
- **One tiny shared module.** `flexvpn/removal.py` holds only the `RemovalPlan` dataclass, the
  outcome literals and `check_expected()`. Nothing else is shared.
- **Safe physical delete.** The delete runs in a SAVEPOINT. An unexpected FK violation rolls it
  back and returns `409 removal_dependency`. There is never a silent fallback and never a 500.
- **FK coverage test.** Each removable table gets a test that compares every FK in
  `Base.metadata` pointing to it (composite ones included) with the checker's declared list. A
  future table that references the entity then fails CI until the check is updated.
- **Reason field.** A reason (1–1000 characters, like G1) is required for card, device, parser,
  mapping, connection and admin removal. Elsewhere it is optional.
- **Audit.** Each verb has its own audit action (§7). Audit `target_id` has no FK, so the audit
  survives a physical delete.
- **File cleanup.** Private files freed by a physical delete (the card details file, the device
  signing key) are deleted after commit with `FileService.delete`, best-effort. A failure leaves
  an unreferenced private file and logs only its id.
- **Real blockers only.** `blocker` is used only for:
  - the primary connection (R9);
  - owner, self or authority (R11);
  - restoring a product whose category is archived (R7).

### 1.2 Lists and pickers

- **List responses.** List rows carry `archived_at` (catalog and roles keep their existing
  archived state). Lists accept the existing BFF query key `include_archived=true` and exclude
  archived rows by default. The paginated admins list uses the existing key `state=removed`.
  No new BFF query keys are needed.
- **Archive filter.** Each list gets the filter «فعال | غیرفعال | بایگانی». The default shows
  active and disabled rows only. Archived rows are searched with the list's existing search and
  pagination.
- **Pickers.** Ordinary target pickers never offer archived rows. Exception: a receiving card in the archive may be the SOURCE of a G2 route move after its receiving_open fence closes; it is never an archived TARGET. The backend also refuses an archived target (`*_archived`), so hiding is never the only
  guard.

### 1.3 UI and BFF

- **One shared dialog.** `components/remove-dialog.tsx`:
  - loads the plan;
  - states the outcome in Persian: «برای همیشه حذف می‌شود» or «از فهرست‌ها برداشته و با سوابقش
    در بایگانی می‌ماند»;
  - lists counts and effects and asks for the reason;
  - confirms, sending `expected_outcome`;
  - reloads on `stale`.
- **Messages.** Every new 409 code gets a Persian message in the existing per-domain maps
  (`lib/finance.ts`, `lib/catalog.ts`, `lib/providers.ts`, `lib/permissions.ts`).
- **BFF.** The only change is new allow-list entries in `lib/proxy.ts`. CSRF, Origin,
  Idempotency-Key and the 409 relay stay as they are.
- **Styling.** Existing styles only. No Stage 6 redesign.

## 2. Payments and SMS (R1–R5)

**Untouched:** `payment_matching.py` and the quote path in `payments.py`.

An archived card is inactive and not payable. The existing quote filter and
`validate_payment_insert` already refuse such a card, so the payment benchmarks are not needed.
If execution finds it must change matching or quoting, it must stop and run the benchmarks
(AGENTS.md #11).

### R1: receiving card

- **Today:** active, eligible and priority only. `protect_payment_history` forbids DELETE.
  `uq_destination_transfer_live` covers cards where `replaced_at IS NULL`.
- **Schema:** `bank_destinations.archived_at` (deferred like `replaced_at`).
- **Trigger** (the `bank_destinations` branch of `protect_payment_history`; the other tables
  are unchanged):
  - `archived_at` may change;
  - while it is set, `is_active` and `payment_eligible` stay false;
  - DELETE is allowed only when the row is inactive, not payable and not replaced. The branch
    must `RETURN OLD`; the shared function's final `RETURN NEW` would return NULL for a DELETE
    and silently skip it.
- **Physically deleted** only when none of these exist:
  - `payment_attempts` (covers `amount_reservations`);
  - `sms_processing`;
  - `accepted_payments`;
  - `sms_credit_reconciliations`;
  - `payment_route_changes` (as `destination_id` or as `replacement_destination_id`);
  - a mapping with history (see R5).

  The card's history-free mappings are deleted with it. The details file is deleted after
  commit.
- **Otherwise archived:** inactive, not payable, `archived_at` set. Mappings are untouched,
  exactly like a G1 replacement without a move:
  - attempts already issued keep matching on this card;
  - a late credit stays an unmatched deposit of this card for guarded reconciliation;
  - nothing is attributed to another card.

  Archiving is never blocked by open payments, because it changes nothing those payments rely
  on.
- **After removal:**
  - Hidden from normal card lists, quotes and G2 TARGET pickers. It can appear as the G2 SOURCE for moving its old SMS mapping to an active new card after receiving_open becomes false.
  - Mapping or copying to an archived card is refused with `destination_archived`.
  - The archived card's mappings appear only under the archive filter.
- **Restore:** `POST payments/destinations/{id}/restore {reason}` clears `archived_at`. The card
  stays inactive and not payable. The existing state control re-enables it (spec #43). A
  replaced card stays retired forever (0036 trigger).
- **Re-adding the same number:**
  - An archived card still holds its number, so creating it again returns
    `409 destination_archived` ("this card is in the archive; restore it") instead of a generic
    conflict.
  - A deleted card's number is free.
  - A replaced card's number has been free since 0036.
- **Permission:** `payments.manage`.

### R2: edit and replace a card (UI only)

- Builds Stage 6 items 1 and 2 as specified in `ADMIN_STAGE6_CONTROLS.md`:
  - holder-name correction;
  - replacement for a new number, with optional `bank_id` and `move_mappings`.
- Priority, active and eligible use the existing state control.
- Masking follows the Stage 6 rules.
- No backend change.

### R3: SMS phone

- **Today:** enable/disable and key rotation. The webhook rejects disabled devices
  (`sms_gateway.py`). `external_id` is unique. There is no trigger.
- **Schema:** `sms_devices.archived_at`.
- **Physically deleted** only when there are no `sms_events` (pings are events too), no
  `sms_connectivity_incidents` and no mapping with history. In practice that is a phone that
  never connected. Its `sms_device_pings` row and history-free mappings go with it, and the
  signing key file is deleted after commit.
- **Otherwise archived:**
  - `enabled=false` and `health=DISABLED` (as `save_device` does), with `archived_at` set;
  - its enabled mappings are disabled, with audit;
  - the webhook rejects it;
  - it is excluded from the device pulse and connectivity alerts. Execution checks that
    disabled devices are already excluded.
- **Restore (re-enroll):** `POST payments/devices/{id}/restore {signing_key, label?, reason}`.
  - A new key is mandatory and must differ from the stored one.
  - The device is enabled again with `health=OFFLINE`.
  - Its mappings stay disabled until enabled one by one.
- **Re-adding:** creating a device whose `external_id` is archived returns
  `409 device_archived`.
- **Permission:** `sms.manage`.

### R4: bank SMS parser

- **Today:** the primary key is `bank_id`. `sms_events.bank_id` and `sms_senders.bank_id`
  reference it.
- **Schema:** `bank_parsers.archived_at`.
- **Physically deleted** only when no `sms_events` row has this `bank_id`. Its senders go with
  it (nothing references senders).
- **Otherwise archived:**
  - `mode=OFF` with `archived_at` set;
  - senders are untouched (OFF already has no financial effect);
  - stored events keep their parser snapshot.

  The plan warns how many senders and cards of this bank lose automatic approval.
- **Re-create:** `POST payments/banks/{id}/parser` on an archived row un-archives it.
  - `AUTO` is refused with `parser_shadow_required`; `SHADOW` or `OFF` is allowed;
    `activated_at` is reset.
  - Every restart therefore passes through SHADOW, as for a brand-new parser.
- **Permission:** `parsers.manage`.

### R5: phone, SIM and account mapping

- **Today:** an enable/disable toggle. The G2 copy/move API is complete but has no UI.
- **Schema:** `sms_destination_mappings.archived_at`.
- **Physically deleted** only when both hold:
  - no `payment_route_changes` row references it (as `source_mapping_id` or `mapping_id`);
  - no SMS was matched through it: no `sms_processing` row joined to `sms_events` on the same
    device, SIM, account hash and destination.
- **Otherwise archived:** `enabled=false` with `archived_at` set. An archived mapping never
  matches and never conflicts, because `_check_route` reads enabled mappings only.
- **Re-create:** `POST payments/mappings` with the same card, phone, SIM and account reuses the
  row (current behavior) and clears `archived_at`. G2 refuses an archived source or target.
- **UI:**
  - Stage 6 item 3, «انتقال/کپی نگاشت»;
  - remove.
- **Permission:** `sms.manage`.

## 3. Catalog (R6–R8)

**`protect_catalog_record`** gets a full new text. Everything else in the function stays as in
0004. The changes:

- **DELETE.**
  - Categories and products may be deleted; FKs guard them.
  - Versions may be deleted only when `NOT is_current`; FKs guard them. Return `OLD`.
- **Archived rows.** On an archived category or product, the only allowed change is
  `state` from archived to disabled.
- **Category change.** `products.category_id` may change while the product is not archived and
  the new category is not archived.
- **Versions.** Besides `is_current`, a version's `availability` may change to `archived`, and
  only while the version is not current. All terms stay immutable.

**`protect_phase2c_record`:** DELETE of `product_provider_mappings` is allowed only when no
`subscription_terms.mapping_id` refers to the mapping (that column has no FK). FKs guard the
rest.

### R6: category

- **Physically deleted** only when it has no products.
- **Otherwise archived** (existing state). There is no cascade: products are removed one by one.
- **Restore:** `POST catalog/categories/{id}/restore` sets the category to disabled.
- **Lists:** the default list hides archived categories.
- **Permission:** `catalog.manage`.

### R7: product

- **Physically deleted** only when it has no versions, `service_orders`, `checkout_offers`,
  `product_inventory` or `provider_sale_health`.
- **Otherwise archived** (existing state).
- **Restore:** sets the product to disabled. It is refused with `category_archived` while its
  category is archived.
- **Category change:**
  `POST catalog/products/{id}/category {category_id, expected_category_id}`.
  - Audit `product.moved`.
  - Orders and versions are untouched (they reference the product or version, not the
    category).
  - The target category must not be archived.
- **Permission:** `catalog.manage`.

### R8: published version

- **Physically deleted** only when both hold:
  - the version is not referenced by `service_orders`, `checkout_offers`, `subscription_terms`,
    `reseller_prices` or `order_provider_selections`;
  - its provider mappings are not referenced by `order_provider_selections` or
    `subscription_terms.mapping_id`.

  Its mappings are deleted first, then the version.
- **Otherwise archived:** `availability` becomes `archived`. Prices, traffic, duration and
  orders are never rewritten.
- **Current version:** both paths first withdraw the selection, as `select_version(None)` does
  today. The product becomes disabled until another version is selected, and the plan says so.
  Open checkout offers block physical deletion (the version is archived instead) and follow the
  existing withdrawal behavior.
- **Numbering:** stays `max + 1`.
  - A version that was ever used is never deleted, so its number is never reused.
  - Only a never-used, deleted version's number can come back. Audit records both by id.
- **Renewals:** they always use the product's current version, so archiving old versions does
  not affect them.
- **No version restore.** «انتشار نسخه جدید با همین مشخصات» opens the publish form pre-filled.
- **Lists:** the default list hides archived versions.
- **Permission:** `pricing.manage`.

## 4. PasarGuard (R9)

### 4.1 Facts this design is built on

- **VPN independence.** Customer VPN traffic does not depend on the bot or its API link.
- **Single key slot today.** `provisioning.runtime_adapter` accepts only
  `secret://pasarguard/e2-test`, and only when the endpoint equals the env value
  `PASARGUARD_E2_TEST_PANEL_ORIGIN`.
- **Immutable bindings.** `provider_bindings` rows cannot be updated or deleted
  (`retain_e2_history`), and each stores its endpoint.
- **Management depends on the connection.** Managing an existing service requires an enabled
  connection and `connection.endpoint == binding.endpoint`:
  - `provisioning.py:507,865`;
  - `paid_fulfillment.py:303`;
  - `service_lifecycle.py:90,356`;
  - `paid_mutations.py:161`;
  - the frozen-selection check in `paid_checkout.selected()`.
- **One enabled connection.** `uq_active_pasarguard_master` allows only one.
- **Renewal stays on the group.** Renewal offers only products whose current version maps to the
  service's own group (`telegram_bot/domain.py::_plans`). Cross-group renewal is rejected by
  policy.
- **An unguarded edit today.** `update_connection` lets anyone edit `endpoint` and `secret_ref`
  freely, which silently breaks every binding.

### 4.2 Connection states

| State | `enabled` | `new_services` | `archived_at` | Does |
|---|---|---|---|---|
| Primary | true | true | null | new sales, trials, gifts, admin-created services; renewals; management |
| Legacy | true | false | null | existing-account link/QR, usage, disable/enable and other permitted management; no renewal, auto-renew charging or new services |
| Off | false | – | null | no calls (existing toggle) |
| Archived | false | false | set | hidden |

- **Schema:**
  - `provider_connections.new_services` (backfilled from `enabled`);
  - `provider_connections.archived_at`;
  - drop `uq_active_pasarguard_master`;
  - add `uq_pasarguard_new_services (provider_type) WHERE new_services` (as implemented: one
    connection holds the designation, also while Off; turning it off and on again keeps it);
  - add `uq_provider_secret_slot (secret_ref) WHERE enabled`.

  Both new indexes are safe on existing data, which has at most one enabled connection.
- **Endpoint history table:** `provider_connection_endpoints`, holding `connection_id`,
  `endpoint`, `actor_admin_id`, `reason` and `created_at`. It is unique on
  `(connection_id, endpoint)` and append-only.

### 4.3 Secrets: one slot per panel

| `secret_ref` | Origin variable | Key variable | Installer |
|---|---|---|---|
| `secret://pasarguard/e2-test` (existing) | `PASARGUARD_E2_TEST_PANEL_ORIGIN` | `PASARGUARD_E2_TEST_API_KEY` | `set-pasarguard` (default, slot 1) |
| `secret://pasarguard/panel-2` | `PASARGUARD_PANEL_2_ORIGIN` | `PASARGUARD_PANEL_2_API_KEY` | `set-pasarguard --slot 2` |
| `secret://pasarguard/panel-3` | `PASARGUARD_PANEL_3_ORIGIN` | `PASARGUARD_PANEL_3_API_KEY` | `set-pasarguard --slot 3` |

- **Runtime adapter.**
  - Uses a fixed map from reference to variables.
  - The endpoint must equal that slot's origin (today's rule, per slot).
  - An unknown reference or an unconfigured slot gives `AUTH_CONFIGURATION`.
- **Installer** (`scripts/installer/flexvpn_ops`):
  - The four variables join `ENV_KEYS`, and the two key variables join `SECRET_KEYS`.
  - `render_override` passes each configured slot to `api`, `worker`, `ops` and `bot`.
  - `config set-pasarguard` and `clear-pasarguard` take `--slot 1|2|3`. When a clear leaves no
    slot configured, it disables provider mutations, as today; otherwise mutations are unchanged.
  - `config show` lists every slot, with keys shown as "set (hidden)".
  - `provider-mutations enable` needs at least one configured slot.
  - The install wizard keeps using slot 1.
  - Existing installs and their variable names keep working unchanged.
- **Compose files.** `compose.yaml` and `docs/deploy/compose.production.example.yaml` add the
  four variables with empty defaults.
- **API.** `GET providers/secret-slots` returns `[{slot, configured, origin, connection_id}]`
  (as implemented: no response carries a secret reference, as the connection view never did;
  the admin form posts the chosen slot's fixed reference). The origin is the panel URL the admin
  page already shows; a key is never returned.
- **Panel.** The admin picks a slot from a list, and the endpoint is pre-filled from the slot's
  origin.
- **Where keys may appear.** Keys never enter the database, the panel, logs or audit.

### 4.4 Operation A: same panel, new address or key

**Key only:** run `sudo flexvpn config set-pasarguard --slot N` with the same URL. The database
does not change. The existing group refresh («بررسی اتصال») confirms the key works.

**New address:**

1. **Server (owner).** The installer saves the new origin, and the new key if it changed.
   - Until step 2, management actions in the bot return the existing clear provider error.
     VPN service is unaffected.
   - The providers page shows «آدرس پنل در تنظیمات سرور با این اتصال یکی نیست» whenever the
     slot origin differs from the connection endpoint.
2. **Panel (admin).** «تغییر آدرس پنل» calls
   `POST providers/connections/{id}/endpoint {endpoint, expected_endpoint, reason}`.
   - The endpoint must equal the slot's origin.
   - *Same-panel proof* at the new address:
     - the health check passes;
     - every group of this connection used by a profile, mapping or subscription is listed with
       the same `external_id`;
     - up to 3 of the most recent bindings are read by account id, and each one's ownership
       marker matches. The marker is the `flexvpn:<operation id>` note written when the account
       was created.

     A connection with no bindings needs only the group check.
   - On success, in one transaction after re-locking the row (a stale `expected_endpoint` is
     refused):
     - the old endpoint is recorded in `provider_connection_endpoints`;
     - `endpoint` is updated;
     - each group's `verified_origin` and `verified_at` are updated, as a refresh does;
     - audit `provider.endpoint_changed`.
   - On failure, `409 panel_identity_unproven` and nothing changes. The message: «این پنل همان
     پنل قبلی تشخیص داده نشد؛ اگر پنل جدید است از «افزودن پنل جدید» استفاده کنید».
3. **Comparisons.** Every `... .endpoint != binding.endpoint` check (the §4.1 sites) becomes
   `provisioning.same_panel(session, connection, endpoint)`. It is true when the endpoint is the
   connection's current endpoint or is recorded in `provider_connection_endpoints` for that same
   connection. Bindings are never rewritten. `e2_live.py` (the live harness) is unchanged.
4. **Work already queued (Operation A only).** A verified address/key change on the SAME panel must preserve authorized orders, renewals and queued operations. Do not rewrite immutable bindings or frozen selections; update all endpoint-sensitive comparisons, including paid_checkout.selected, paid_mutations, paid_fulfillment, provisioning and service_lifecycle, to verify stable panel identity rather than raw endpoint equality. Keep group, account, ownership and uncertain-operation safeguards. Operation A never triggers a new-panel manual-delivery hold.

**Closing the unguarded edit:** `POST providers/connections/{id}/details` may change `endpoint`
and `secret_ref` only while the connection has no group, profile, binding or selection (a typo
fix). Otherwise it returns `409 endpoint_change_requires_verification`.

### 4.5 Operation B: genuinely new PasarGuard panel — final owner decision 2026-11-03

**Key rule.** The old VPN connections do not rely on the bot. A legacy connection may stay enabled for existing-account link, QR, usage and other non-renewal management, but after cutover it **must not renew, auto-renew, sell, grant a trial, provide a gift, or create a manual service**. This supersedes the earlier legacy-renewal policy. Operation A (same verified panel, updated URL/key) does not trigger this cutover.

**Preparation and catalog copying in the authenticated Admin Web (Telegram admin Mini App):**
1. Configure a free PasarGuard secret slot on the server; preserve existing slot 1. Add panel B as enabled but not accepting new services, refresh verified groups and prepare B provisioning profiles.
2. Add an actual admin control **«کپی پلن‌ها به پنل جدید»**: choose one/many existing A products, preview source and target, and create separate new bot catalog products/versions for B. Copy approved display name, duration, traffic, price and category, with a deliberate verified B group/profile choice per plan. Review stock, reseller-specific prices, limits, discounts and availability; do not duplicate consumed inventory/reservations or existing service identities. Start copies inactive until approved activation. Record source-to-copy audit and prevent duplicate copies on retry.
3. These are bot catalog definitions mapped to PasarGuard groups/profiles. **Never migrate VPN users/accounts, never create provider accounts merely by copying plans, and do not invent a PasarGuard create-pricing-plan API.** Customer payment Mini App stays payment-only.
4. Preview the cutover: B catalog readiness, active A subscriptions, existing unpaid and paid-but-unfulfilled A orders, queued/uncertain provider operations, auto-renew cycles, test offers and admin manual services. Block switch to an unverified B with no usable sellable plan.
5. Change the primary in a serialized, audited transaction: A no longer takes NEW services; B takes new services. Record an immutable cutover time/ID for recognizing pre-cutover orders. No old account or binding is migrated, deleted or automatically modified.

**Customer behavior after B cutover:**
- Normal NEW purchases and associated wallet/card checkout, gifts, trials and manual-new-service creation use only the sellable B plans.
- For A subscriptions, renewal, gift/code renewal and **auto-renew charging** must be blocked in backend and bot, not merely hidden. The bot says **«پلن فعلی دیگر قابل تمدید نیست؛ لطفاً از پلن‌های جدید خرید کنید.»** and offers a direct button to new purchase on B. This creates a fresh subscription; do not silently carry traffic/time or move the old subscription to B. No wallet charge, renewed status or repeated failed auto-renew cycles on A.
- A subscriptions still exist and work at the VPN layer; link, usage and applicable existing-account management remain accessible through A when its API is available.

**A orders placed BEFORE cutover but not yet fulfilled:**
- An A order awaiting payment or settled but not definitively delivered must **never auto-provision on A after cutover**, and must NOT be silently reprovisioned on B. Already delivered A orders are unaffected. Outstanding irreversible/in-flight A provider operations must be reconciled via existing uncertain-operation rules to prevent duplicate account creation.
- Keep existing SMS/receipt evidence, amount, frozen provider selection and original order. Payment can be reconciled/settled once, but **service delivery is held for a distinct, durable ADMIN FULFILLMENT REVIEW**, never conflated with approving the original bank transfer. Send one actionable critical notice to authorized admins.
- The admin review shows the original order and paid state and allows explicit **approve delivery using a compatible, verified B product/profile** with one-time, idempotent provider execution and a separate audited linkage to original order, OR choose existing refund/corrective wallet-credit handling. Materially different purchased terms need customer confirmation; no second debit, no duplicate settlement, no rewriting immutable price/old provider selection or provider binding.
- Do not blindly apply the new_services check when re-reading a historical frozen order; compare against the cutover identity/time to place unfinished older orders in the manual delivery queue. Gate all new checkout ingress and worker execution to B; old A renewals and auto-renew are prohibited regardless of lingering catalog versions.

**Required regression tests:** Operation A keeps old pending orders and renewals; Operation B copies plans (not users), sells new B plans, rejects old A renewals and auto-renew charges with the stated message, holds unpaid/paid-unfulfilled A orders for admin approval, permits exactly one approved B fulfillment or guarded refund/credit, preserves payment evidence, and never double-provisions after an uncertain A operation. Include bot, backend, admin Mini App and installer coverage.

The admin interface is the existing authenticated Admin Web, optionally opened via Telegram. Do not put admin controls in the customer's payment-only Mini App.

### 4.6 Removing a connection

- **Primary:** blocked with `connection_primary`. Choose another primary first. (As
  implemented, this also applies while the holder is Off, so the designation moves only through
  Operation B.)
- **Physically deleted** only when there are no `subscriptions`, `provider_bindings`,
  `order_provider_selections`, `test_grants` or `provisioning_profiles`, and its groups have no
  mappings. Its groups are deleted with it.

  `protect_phase2c_record` must allow DELETE of `provider_connections` and `provider_groups`;
  FKs guard both.
- **Otherwise archived:** `enabled=false` with `archived_at` set.
  - If manageable services remain, the admin must type a confirmation that shows the count:
    «n سرویس دیگر از ربات مدیریت نمی‌شود؛ VPN آن‌ها قطع نمی‌شود».
  - Afterwards the bot answers management actions on those services with the existing
    provider-unavailable message.
- **Restore:** `POST providers/connections/{id}/restore` brings it back as legacy. It is refused
  with `secret_slot_in_use` if another enabled connection holds the slot.
- **No side effects.** Removal never calls the panel and never touches server secrets. The owner
  clears a slot with the installer when wanted.

### 4.7 When the old panel is unreachable

This scenario is covered by mock tests:

- subscription state and VPN are untouched;
- link, usage and disable return clear provider errors; renewal is unavailable on legacy connections by policy regardless of connectivity;
- nothing is disabled automatically, migrated, or retried as a new account;
- the primary's operations are unaffected.

## 5. R10: select all permissions

**UI only** (`components/role-editor.tsx`):

- «انتخاب همه» and «لغو همه», for the whole list and for each group.
- **What "select" picks:**
  - only codes the admin holds (`owned`);
  - scope `global` when the admin holds the code globally, otherwise `own` (scopable codes only).
- **Bug fix:** ticking a single box follows the same rule. Today it always sets `global`
  (`role-editor.tsx:82`), and the backend then refuses with `exceeds_authority`.
- **Counter:** «n مجوز از m انتخاب شده». The existing confirmation (added, removed, widened) and
  `expected_version` stay.
- **Protections unchanged:** the owner role stays protected, the backend `_holds` check is
  unchanged, and the owner wildcard is never offered.
- **Also here:** G4 role archive/restore (Stage 6 item 4) on the roles page, with the
  `include_archived` filter. The backend is already built.

## 6. R11: remove an admin

- **Schema:** `admins.removed_at`, with `CHECK (removed_at IS NULL OR NOT is_active)`.
- **API:**
  - `GET admins/{id}/removal` counts roles, assigned customers, open tickets and active
    sessions;
  - `POST admins/{id}/remove {expected_outcome: "archive", reason}`.
- **Checks:** `_lock_manageable_admin` (`owner_protected`, `self_change`, `exceeds_authority`).
- **One transaction:**
  - `is_active=false`;
  - revoke sessions (as `set_admin_active` does);
  - delete `admin_roles`;
  - delete the admin's `customer_assignments`, with a `customer.assigned` audit row per
    customer;
  - on open tickets: `assigned_admin_id=NULL`, `version+1`, and an `unassigned` ticket event
    (the existing support code);
  - set `removed_at`;
  - audit `admin.removed`.
- **Hiding:** the admin is hidden from the admins list (`state=removed` shows them). Assignee
  pickers already require an active admin.
- **No silent reactivation:** `POST admins/{id}/active` on a removed admin returns
  `409 admin_removed`.
- **Re-adding:** «افزودن ادمین» with the same Telegram ID reuses the row.
  - It clears `removed_at`, activates the admin, and gives only the roles chosen now, with the
    same authority check as creation.
  - Audit `admin.restored`.
  - Old roles never come back.
- **No physical delete.** Sessions, login proofs, audit and financial decisions reference the
  admin, and deleting them has no value. G14 (session list) is not built.
- **Permission:** `admins.manage`.

## 7. Schema and migrations

**Decision: four small migrations, one per PR, in a straight line (`0038` → `0041`).**

Each PR then ships its own guarded change and can be reviewed, merged and recovered alone.
Because each PR starts from the latest `main` after the previous merge, there is never more than
one Alembic head. A problem in R9 cannot hold back R1–R8.

| Migration | PR | Contents | Downgrade |
|---|---|---|---|
| `0038_payment_sms_removal` | 1 | Columns: `archived_at` on `bank_destinations`, `sms_devices`, `bank_parsers` and `sms_destination_mappings`. Trigger: the `bank_destinations` branch of `protect_payment_history` (§2 R1). Audit actions: `destination.archived/restored/deleted`, `sms.archived/restored/deleted`, `parser.archived/restored/deleted`. | refuses while any `archived_at` is set or a new action exists (forward recovery); otherwise restores the 0036 function and drops the columns |
| `0039_catalog_removal` | 2 | Triggers: `protect_catalog_record` (full text, §3) and the mapping-delete rule in `protect_phase2c_record`. Audit actions: `category.restored/deleted`, `product.restored/moved/deleted`, `version.archived/deleted`. | refuses while archived versions or new actions exist; otherwise restores both functions |
| `0040_admin_removal` | 3 | Column `admins.removed_at` with its CHECK. Audit actions: `admin.removed/restored`. | refuses while a removed admin exists |
| `0041_provider_connections` | 4 | Columns `new_services` (backfill), `archived_at`, plus minimal durable cutover/review/provenance fields as needed; the index swap; `uq_provider_secret_slot`; table `provider_connection_endpoints` (append-only trigger); `protect_phase2c_record` allows connection and group delete. Audit actions: `provider.endpoint_changed/primary_changed/archived/restored/deleted`. | refuses while endpoint history exists, more than one connection is enabled, or new actions exist |

**Rules:**

- Never edit `0001`–`0037`.
- `down_revision` is the previously merged migration. The audit action list is chained by
  importing the previous migration's list (as `0036` does).
- A trigger function is replaced with its full text. Where the change is a substitution,
  derive the new text with `assert`ed `str.replace`, as `0036` does.
- Physical deletes are irreversible by nature, so they apply only to never-used rows. Backups
  cover operator error.
- Each migration gets a migration test (upgrade, guarded downgrade) next to the existing ones.

## 8. Execution plan (one prompt, four sequential PRs)

| PR | Scope | Main checks (besides `ruff`, `mypy`, `alembic check`, web lint, typecheck and build) |
|---|---|---|
| 1. Payments and SMS | `removal.py`, `remove-dialog.tsx`; R1–R5 backend, API, BFF and UI; G1 and G2 screens; `0038`; spec §6.4 amendment (§9); docs | `test_payment_route_changes.py`, `test_bank_parsers.py`, `test_payments.py`, `test_deposit_attribution.py`, `test_destination_restore.py`, `test_p5_part3_bank_destinations.py`, new `test_issue78_payment_sms.py` and migration test; admin web tests |
| 2. Catalog | R6–R8 and G11; `0039`; docs | `test_catalog.py`, `test_catalog_migration.py`, `test_catalog_provisioning.py`, `test_paid_checkout.py`, `test_paid_selection.py`, new `test_issue78_catalog.py`; admin web tests |
| 3. Admins and roles | R10, R11, G4 screen; `0040`; docs | `test_admin_core.py`, `test_access.py`, `test_admin_sessions.py`, `test_phase4b_support.py`, new `test_issue78_admins.py`; admin web tests (select-all, own scope) |
| 4. PasarGuard | R9 (Operation A, B cutover, bot plan copy, legacy renewal stop and manual delivery review, gates, removal), runtime slots, installer, compose; `0041`; spec §2 line; docs; close the issue | AGENTS provider set (`test_pasarguard.py`, `test_live_provisioning.py`, `test_paid_provider_contract.py`, `test_subscriptions.py`, `test_paid_renewal_recovery.py`), new `test_issue78_providers.py` (Operation A with mocked transport, Operation B gates, old panel down, legacy renewal rejection, pending-order manual delivery); every installer check under AGENTS "Commands" |

**Per-PR flow:**

1. Branch from the latest `origin/main`.
2. Implement.
3. Run the targeted tests while iterating.
4. Run the full `uv run pytest -q` once right before pushing (AGENTS.md).
5. Push and open the PR, then wait for CI.
6. Fix only what fails.
7. Squash-merge, only with the owner's explicit permission in the execution prompt.
8. Start the next PR from the new `main`.

**Test economy:**

- No repeat benchmark for unchanged payment matching/quoting, but R9 checkout/settlement, old-order admin fulfillment and legacy auto-renew regression tests are mandatory. Run benchmark if matching/quote changes.
- No suite reruns on unchanged code.
- No live PasarGuard, SMS or database access. Synthetic tests only.

**Order rationale:**

- PR 1 introduces the shared dialog and module.
- PRs 2 and 3 are small.
- PR 4 is the largest and the only one touching the installer, so a blocker there cannot delay
  the rest.

**Documentation, per PR:**

- `docs/IMPLEMENTATION_STATUS.md` (evidence and Q/F IDs);
- `docs/ADMIN_CAPABILITY_MATRIX.md` (rows built);
- `docs/ADMIN_STAGE6_CONTROLS.md`:
  - PR 1 removes items 1–3;
  - PR 2 replaces the "Owner decision pending: G11" section with a pointer to the built control;
  - PR 3 removes item 4;
- `docs/ROADMAP_20261101.md` (the G11 line).

PR 4 also links all PRs in Issue #78 and closes it only after every acceptance criterion in §10
holds.

## 9. Spec amendment (added in PR 1; the §2 lines change in PR 4)

The amendment below is added to `FLEXVPN_SPEC.md` as §6.4.

> **6.4 Owner amendment 2026-11-03: delete, replace and restore (Issue #78).** Every card, SMS
> phone, parser, mapping, category, product, plan version, PasarGuard connection and admin has a
> «حذف» control in the Admin Web. A record without protected history is physically deleted;
> otherwise it is archived: hidden from lists and pickers, history intact, visible through an
> archive filter. The backend decides by explicit dependency checks; database constraints are
> the final guard. Archived categories and products are restored as disabled (replaces the
> archive-is-final rule of G11), and a product may change category. A plan version that was
> ever used is never physically deleted. Exactly one PasarGuard connection accepts new
> services; earlier connections stay available only for existing link/usage and non-renewal management after a genuinely NEW panel cutover; legacy renewal and auto-renew charging stop; no
> customer service is migrated between panels automatically. PasarGuard API keys stay in the
> server configuration, one secret reference per panel. A removed admin loses access, roles and
> assignments at once; re-adding grants only new roles.

In PR 4, spec lines 12 and 95 ("one PasarGuard master") are changed to "one PasarGuard
connection for new services (§6.4)".


**2026-11-03 cutover amendment (PR 4):** Operation A, verified same-panel URL/key change, retains normal authorized renewals and old pending orders without rewriting frozen identity. Operation B, different panel, ends legacy renewals/auto-renew charges and new-sales admission on A, while allowing old VPN subscriptions to remain connected and managed. Legacy users must purchase a NEW B plan. Admins may copy the bot catalog definitions to new verified B profiles in the Admin Web/Telegram admin Mini App (NOT the customer payment Mini App). Pre-cutover A orders awaiting payment/fulfillment go to distinct audited manual delivery approval on B or refund/credit; original payment/provider evidence is immutable. This overrides any older legacy-renewal statement.

## 10. Acceptance criteria (each needs the real UI and behavior)

Each item below is accepted only when it holds in the real UI, not only in the API.

- **R1:**
  - A card with no history is deleted, and its number can be registered again.
  - A card with history is archived, cannot be quoted, and its open attempts still match.
  - Registering an archived card's number says «در بایگانی؛ بازیابی کنید». Restore leaves the
    card inactive.
  - Normal payment/target pickers never show archived cards; G2 can show an archived SOURCE under the receiving_open guard.
- **R2:**
  - Holder-name correction and replacement (new number, optional bank, optional mapping move)
    work from the card list.
  - Card numbers are always masked.
  - `destination_receiving` is explained in Persian.
- **R3:**
  - A phone that never connected is deleted together with its key.
  - A phone with history is archived; its webhook calls are refused and its mappings disabled.
  - Re-enrolling requires a new key; mappings stay off until enabled.
- **R4:**
  - A parser with no events is deleted together with its senders.
  - Otherwise it is archived (OFF), and old event snapshots are unchanged.
  - Re-creating it allows SHADOW or OFF, never AUTO.
- **R5:**
  - An unused mapping is deleted; a used one is archived.
  - An archived mapping never matches.
  - G2 copy/move works from the mapping list, including archived card as SOURCE after receiving_open closes, never as archived TARGET.
- **R6:**
  - An empty category is deleted; otherwise it is archived.
  - Restore sets it to disabled.
  - Archived categories are hidden by default.
- **R7:**
  - A product with no versions is deleted; otherwise it is archived.
  - Restore sets it to disabled, and is refused while its category is archived.
  - Category change works, and old orders are unchanged.
- **R8:**
  - An unused version is deleted; a used one is archived.
  - Removing the current version withdraws it, and the product is disabled until another
    version is selected.
  - Prices of past orders are unchanged.
  - Archived versions are hidden by default.
- **R9:**
  - Operation A moves the address after the same-panel proof, and existing services keep their
    link, usage, renewal and management. An unproven panel is refused.
  - Operation B switches new sales to B; A subscriptions keep their VPN and permitted management, but old plans are not renewable or auto-renewable. The bot directs them to NEW purchases on B.
  - Admin can copy bot catalog plans to B via the authenticated admin Mini App, producing separate B products/versions mapped to verified B groups/profiles; VPN users are not migrated.
  - A orders awaiting payment or paid but not fulfilled when cutover occurs are held for audited admin DELIVERY approval on B or refund/credit. No automatic old/new provider delivery, no duplicate charge, and no mutation of historical payment/provider evidence.
  - Operation A preserves already-authorized pending orders and renewals on the same verified panel.
  - Removing a connection: the primary is blocked, an unused one is deleted, and a used one is
    archived with a typed confirmation.
  - Secret slots work through the installer, and the existing slot 1 setup is unchanged.
  - Keys never appear in the panel.
- **R10:**
  - Select all and clear all work for everything and for each group.
  - Only grantable codes are selected, with own scope where the admin holds only own.
  - The single-box bug is fixed.
  - The selected count is shown.
  - The backend still refuses any escalation.
- **R11:**
  - Removal is blocked for the owner and for oneself.
  - After removal the admin's sessions fail immediately, they hold no roles, and their
    customers and open tickets are released with audit.
  - They are hidden from the list.
  - Re-adding gives only the new roles.

**Common to every item:** 403 without permission, `409 stale` on a concurrent change, an
idempotent retry, an audit row, no raw FK error or 500, and a Persian message for every code.

## 11. Not built (deliberately)

- Bulk delete.
- Cascade delete.
- Version restore (use a pre-filled republish instead).
- Physical admin delete.
- Automatic migration of VPN users/subscriptions between panels (bot catalog plan copying is allowed).
- Any change to users on a panel.
- API-key entry in the panel.
- A dynamic number of secret slots.
- G14.

## 12. Remaining owner actions

- **Execution.** The execution prompt, including explicit squash-merge permission.
- **Separate approvals, not part of execution:**
  - deployment;
  - running the installer on the server;
  - any test against a real PasarGuard panel or SMS phone.
