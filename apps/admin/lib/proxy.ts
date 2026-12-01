// Allow-list for the admin BFF proxy. The browser only ever talks to /api/admin/*; each
// (method, path) must match an entry here, and the backend still authorizes every call.

const UUID = "[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}";
const EVENT = "[a-z][a-z0-9_]{0,63}";
const re = (pattern: string) =>
  new RegExp(`^${pattern.replaceAll("{id}", UUID).replaceAll("{id2}", UUID).replaceAll("{event}", EVENT).replaceAll("{report}", "[a-z]{1,32}")}$`);

const READ = [
  "permissions", "admins", "admins/{id}", "roles", "roles/{id}", "customers", "customers/{id}",
  "services", "services/{id}", "subscriptions/{id}/history", "manual-service/options",
  "catalog/categories", "catalog/categories/{id}/products", "catalog/products/{id}",
  "catalog/products/{id}/versions", "inventory", "inventory/{id}", "inventory/{id}/history", "providers/connections",
  "providers/connections/{id}/groups", "providers/mappings", "provisioning-profiles",
  "test-offers", "test-offers/{id}", "test-offers/{id}/versions", "test-offer-resets/{id}",
  "customer-controls/users/{id}/block", "test-grants",
  // Phase 5-B2A commerce and finance.
  "orders", "orders/{id}", "payments/reviews", "payments/reviews/{id}", "payments/banks",
  "payments/policy", "payments/sms-policy", "payments/devices", "payments/senders", "payments/sms",
  "payments/sms/{id}", "payments/parsers", "wallets", "wallets/resolve", "wallets/{id}",
  "customer-controls/promotional-grants/{id}", "finance/journal", "finance/journal/{id}",
  "finance/payments", "discount-codes", "customer-controls/referral-rate", "referrals/policies",
  "referrals/commissions", "refunds", "refunds/policy", "refunds/{id}",
  "resellers", "resellers/resolve", "resellers/preview", "reseller-prices", "reseller-prices/{id}",
  // Flex OS read-only adapters (Mission Control/Pulse, Spotlight).
  "operations/overview", "search",
  // Phase 5-B2B support and communications (each re-authorized by the backend).
  "support/summary", "support/tickets", "support/tickets/{id}", "support/tickets/{id}/messages",
  "support/assignees", "broadcasts", "broadcasts/audiences", "broadcasts/{id}",
  "customer-controls/notification-templates", "notification-settings",
  "customer-controls/configuration/support",
  // Issue #102: what happens to an ended service (reminders, removal after a grace period).
  "service-end-settings",
  // Phase 5-B3 (each re-authorized by the backend; exports/downloads use dedicated relays).
  "business/dashboard", "business/sales-series", "business/top-customers", "reports", "reports/{report}",
  "business/expenses", "business/report-settings",
  "backups", "maintenance", "content", "assets", "payments/bank-icons", "bot-appearance/emoji",
  "service-validity/settings", "auto-renew/settings", "customer-controls/configuration/channels",
  "customer-controls/configuration/guides",
  // Phase 6 wallet top-up/bonus/transfer and checkout acknowledgment settings, wallet activity.
  "customer-controls/configuration/wallet", "customer-controls/configuration/checkout",
  "wallet-topups", "wallet-transfers",
  // P4 audit: provider operations (Mission Control's uncertain signal) and per-service auto-renew.
  "providers/operations", "auto-renew/{id}",
  // P5 Part 3: catalog readiness (why a plan is not in the shop), per-install brand.
  "catalog/readiness", "brand", "brand/telegram-profile", "operations/chat-cleanup",
  // Live payment fixes 2026-10-20: every SMS mapping (enabled or not) with masked card digits.
  "payments/mappings",
  // Issue #41: bank credits without a matching invoice, and the customer check before crediting.
  "payments/unmatched-credits", "payments/unmatched-credits/customer",
  // Stage 5 (spec §6.3): provider-operation history and refund receipt ids (G12), gift orders
  // (G13). Refund receipt files use the dedicated relay (app/api/refund-receipts).
  "providers/operations/{id}/history", "refunds/{id}/receipts", "gifts", "gifts/{id}",
  // Stage 5E: chat retention in force, with the source of each value.
  "customer-controls/chat-retention",
  // Issue #78 (spec §6.4): what removing a row would do now (delete or archive).
  "payments/destinations/{id}/removal", "payments/devices/{id}/removal",
  "payments/banks/{id}/parser/removal", "payments/mappings/{id}/removal",
  "catalog/categories/{id}/removal", "catalog/products/{id}/removal", "catalog/versions/{id}/removal",
  "admins/{id}/removal",
  // Issue #78 R9: secret slots (never a key), Operation B preview, removal plan, plan-copy
  // candidates and the cutover delivery queue.
  "providers/secret-slots", "providers/connections/{id}/cutover", "providers/connections/{id}/removal",
  "providers/connections/{id}/plan-copies", "providers/cutover-holds",
  // Issue #83: per-connection compatibility (version metadata, READ results, WRITE state from real
  // outcomes, group sync).
  "providers/compatibility",
  // Issue #101: the X-UI panel's inbounds as they are now (read-only, never a key or client).
  "providers/connections/{id}/inbounds",
].map(re);

const WRITE = [
  "admins/resolve", "admins", "admins/{id}/active", "admins/{id}/roles", "roles", "roles/{id}",
  "customers/resolve", "customers/{id}/assignment", "subscriptions/manual",
  "subscriptions/{id}/disable-intent", "subscriptions/{id}/enable-intent",
  "catalog/categories", "catalog/categories/{id}/details", "catalog/categories/{id}/state",
  "catalog/categories/{id}/products", "catalog/products/{id}/details",
  "catalog/products/{id}/state", "catalog/products/{id}/versions", "inventory/{id}",
  "providers/connections/{id}/groups/refresh", "providers/connections/{id}/compatibility/check",
  "providers/connections/{id}/compatibility/{event}/clear",
  "providers/connections/{id}/subscription-bases",
  "provisioning-profiles", "test-offers",
  "test-offers/{id}/versions", "test-offers/{id}/users/{id2}/reset",
  "test-offers/users/{id}/reset-all", "customer-controls/users/{id}/block",
  "payments/reviews/{id}/decision", "payments/banks", "payments/banks/{id}",
  "payments/banks/{id}/parser", "payments/destinations", "payments/destinations/{id}/state",
  "payments/policy", "payments/sms-policy", "payments/devices", "payments/devices/{id}",
  "payments/senders", "payments/mappings", "customer-controls/wallet-adjustments",
  "customer-controls/discounts", "customer-controls/referral-rate", "refunds", "refunds/policy",
  "refunds/{id}/review", "refunds/{id}/payout-paid", "refunds/{id}/claimed-card",
  "resellers/{id}", "reseller-prices/{id}",
  // Phase 5-B2B. Attachment replies use the dedicated multipart relay (app/api/support).
  "support/tickets/{id}/reply", "support/tickets/{id}/assign", "support/tickets/{id}/priority",
  "support/tickets/{id}/close", "support/tickets/{id}/reopen", "customer-controls/broadcasts",
  "customer-controls/notification-templates/{event}", "notification-settings", "customer-controls/support",
  "service-end-settings",
  // Phase 5-B3.
  "backups", "backups/policy", "backups/{id}/delete", "backups/{id}/verify", "maintenance",
  "content/texts/{event}", "content/banners/{event}", "content/preview", "assets/{id}/archive",
  "payments/banks/{id}/icon", "bot-appearance/master", "bot-appearance/emoji/{event}",
  "bot-appearance/emoji/{event}/reset", "service-validity/settings", "auto-renew/settings",
  "customer-controls/channels", "customer-controls/guides",
  // Phase 6.
  "customer-controls/wallet", "customer-controls/checkout", "wallet-transfers/{id}/reverse",
  // P4 audit: PasarGuard connection setup (the key stays in the server's private settings; only
  // the fixed secret reference travels), explicit version selection, auto-renew pause.
  "providers/connections", "providers/connections/{id}/details", "catalog/products/{id}/selection",
  "auto-renew/{id}/pause",
  // P5 Part 3: brand save, guided custom-text fix, owner-confirmed Telegram profile sync.
  "brand", "brand/literal-texts", "brand/telegram-profile",
  // Live payment fixes 2026-10-20: ID-targeted SMS mapping enable/disable (expected state).
  "payments/mappings/{id}/state",
  // Admin CRUD audit 2026-10-20 (G3): stop a queued or running broadcast.
  "customer-controls/broadcasts/{id}/stop",
  // Issue #41: append-only notes and verified CASH-wallet reconciliation of an unmatched credit.
  "payments/unmatched-credits/{id}/notes", "payments/unmatched-credits/{id}/reconcile",
  // Stage 5 (spec §6.3): archive and restore an unassigned role (G4); restore and rename a
  // media asset (G9).
  "roles/{id}/archive", "roles/{id}/restore", "assets/{id}/restore", "assets/{id}/label",
  // Stage 5 (spec §6.3, G5): reverse one mistaken manual cash or promotional grant exactly.
  "customer-controls/wallet-adjustments/{id}/reverse",
  // Stage 5 (spec §6.3): correct or replace a card (G1); copy or move an SMS mapping (G2).
  "payments/destinations/{id}/details", "payments/destinations/{id}/replace",
  "payments/mappings/{id}/copy",
  // Stage 5E: publish chat retention times.
  "customer-controls/chat-retention",
  // Issue #78 (spec §6.4): delete or archive, and restore, cards, SMS phones, parsers, mappings.
  "payments/destinations/{id}/remove", "payments/destinations/{id}/restore",
  "payments/devices/{id}/remove", "payments/devices/{id}/restore",
  "payments/banks/{id}/parser/remove", "payments/mappings/{id}/remove",
  // Issue #78 R6–R8, G11: catalog delete/archive, restore to disabled, plan category change.
  "catalog/categories/{id}/remove", "catalog/categories/{id}/restore", "catalog/products/{id}/remove",
  "catalog/products/{id}/restore", "catalog/products/{id}/category", "catalog/versions/{id}/remove",
  // Issue #78 R11: logical removal of an admin (re-adding uses "admins").
  "admins/{id}/remove",
  // Issue #78 R9: same-panel move (A), new-services switch (B), connection removal/restore,
  // plan copy and the cutover delivery decisions.
  "providers/connections/{id}/endpoint", "providers/connections/{id}/primary",
  "providers/connections/{id}/remove", "providers/connections/{id}/restore", "providers/plan-copies",
  "providers/cutover-holds/{id}/deliver", "providers/cutover-holds/{id}/release",
  // Monthly business expenses (spec §3.1): the owner sets the current month's totals.
  "business/expenses",
  // Automatic Telegram reports (spec §3.2): the owner turns each on or off and picks admins.
  "business/report-settings",
  // Issue #101: where a product's new sales are created (PasarGuard Group or X-UI Inbound).
  "catalog/products/{id}/destination",
].map(re);

const PUT = ["provisioning-profiles/{id}", "test-offers/{id}"].map(re);

export function isAllowedAdminCall(method: string, path: string): boolean {
  const table = method === "GET" ? READ : method === "POST" ? WRITE : method === "PUT" ? PUT : [];
  return !path.includes("..") && table.some((pattern) => pattern.test(path));
}

const QUERY_KEYS = new Set([
  "page", "page_size", "telegram_id", "username", "blocked", "assignment", "user_id", "state",
  "kind", "product_id", "limit", "offset", "include_unavailable", "status", "search", "after",
  "outcome", "fulfillment", "queue", "category", "priority", "before",
  "granularity", "length", "period", "date_from", "date_to", "purpose", "include_archived",
  "bank_id", "destination_id", "amount_toman", "purchaser_user_id", "beneficiary_user_id",
  // G12: provider operations of one service.
  "subscription_id",
]);
const QUERY_VALUE = /^[A-Za-z0-9_.@:-]{0,64}$/;
// Spotlight text may be Persian; letters/digits/marks and a few separators only, bounded.
const SEARCH_KEY = "q";
const SEARCH_VALUE = /^[\p{L}\p{N}\p{M} _.@:\-\u200c]{1,64}$/u;

// Returns a rebuilt query string, or null if any key/value is outside the allow-list.
export function safeQuery(params: URLSearchParams): string | null {
  const out = new URLSearchParams();
  for (const [key, value] of params) {
    if (key === SEARCH_KEY ? out.has(key) || !SEARCH_VALUE.test(value) : !QUERY_KEYS.has(key) || out.has(key) || !QUERY_VALUE.test(value)) return null;
    out.set(key, value);
  }
  return out.toString();
}

export const IDEMPOTENCY_KEY = /^[A-Za-z0-9-]{8,100}$/;

// Backend 409 reasons are short machine codes; anything else is hidden from the browser.
export function safeCode(detail: unknown): string {
  return machineCode(detail) ?? "conflict";
}

// A short machine code (e.g. a provider failure such as `auth_configuration`), or null.
export function machineCode(detail: unknown): string | null {
  return typeof detail === "string" && /^[a-z_]{1,40}$/.test(detail) ? detail : null;
}

// Private receipt relay (see app/api/receipts): fixed types and a hard size bound.
export const RECEIPT_TYPES = new Set(["image/jpeg", "image/png", "application/pdf"]);
export const MAX_RECEIPT_BYTES = 16 * 1024 * 1024;
const UUID_ONLY = new RegExp(`^${UUID}$`);
export function isUuid(value: string): boolean {
  return UUID_ONLY.test(value);
}

// Private support attachments (see app/api/support): sniffed types, backend 10 MB contract.
export const SUPPORT_TYPES = new Set(["image/jpeg", "image/png", "image/webp", "application/pdf"]);
export const MAX_SUPPORT_BYTES = 10 * 1024 * 1024;
// A multipart request carrying one attachment, a caption and the version field.
export const MAX_SUPPORT_UPLOAD = MAX_SUPPORT_BYTES + 64 * 1024;
