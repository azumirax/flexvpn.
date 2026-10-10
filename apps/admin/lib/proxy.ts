// Allow-list for the admin BFF proxy. The browser only ever talks to /api/admin/*; each
// (method, path) must match an entry here, and the backend still authorizes every call.

const UUID = "[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}";
const re = (pattern: string) => new RegExp(`^${pattern.replaceAll("{id}", UUID).replaceAll("{id2}", UUID)}$`);

const READ = [
  "permissions", "admins", "admins/{id}", "roles", "roles/{id}", "customers", "customers/{id}",
  "services", "services/{id}", "subscriptions/{id}/history", "manual-service/options",
  "catalog/categories", "catalog/categories/{id}/products", "catalog/products/{id}",
  "catalog/products/{id}/versions", "inventory", "inventory/{id}", "inventory/{id}/history", "providers/connections",
  "providers/connections/{id}/groups", "providers/mappings", "provisioning-profiles",
  "test-offers", "test-offers/{id}", "test-offers/{id}/versions", "test-offer-resets/{id}",
  "customer-controls/users/{id}/block", "test-grants",
].map(re);

const WRITE = [
  "admins/resolve", "admins", "admins/{id}/active", "admins/{id}/roles", "roles", "roles/{id}",
  "customers/resolve", "customers/{id}/assignment", "subscriptions/manual",
  "subscriptions/{id}/disable-intent", "subscriptions/{id}/enable-intent",
  "catalog/categories", "catalog/categories/{id}/details", "catalog/categories/{id}/state",
  "catalog/categories/{id}/products", "catalog/products/{id}/details",
  "catalog/products/{id}/state", "catalog/products/{id}/versions", "inventory/{id}",
  "providers/connections/{id}/groups/refresh", "provisioning-profiles", "test-offers",
  "test-offers/{id}/versions", "test-offers/{id}/users/{id2}/reset",
  "test-offers/users/{id}/reset-all", "customer-controls/users/{id}/block",
].map(re);

const PUT = ["provisioning-profiles/{id}", "test-offers/{id}"].map(re);

export function isAllowedAdminCall(method: string, path: string): boolean {
  const table = method === "GET" ? READ : method === "POST" ? WRITE : method === "PUT" ? PUT : [];
  return !path.includes("..") && table.some((pattern) => pattern.test(path));
}

const QUERY_KEYS = new Set([
  "page", "page_size", "telegram_id", "username", "blocked", "assignment", "user_id", "state",
  "kind", "product_id", "limit", "offset", "include_unavailable",
]);
const QUERY_VALUE = /^[A-Za-z0-9_.@:-]{0,64}$/;

// Returns a rebuilt query string, or null if any key/value is outside the allow-list.
export function safeQuery(params: URLSearchParams): string | null {
  const out = new URLSearchParams();
  for (const [key, value] of params) {
    if (!QUERY_KEYS.has(key) || out.has(key) || !QUERY_VALUE.test(value)) return null;
    out.set(key, value);
  }
  return out.toString();
}

export const IDEMPOTENCY_KEY = /^[A-Za-z0-9-]{8,100}$/;

// Backend 409 reasons are short machine codes; anything else is hidden from the browser.
export function safeCode(detail: unknown): string {
  return typeof detail === "string" && /^[a-z_]{1,40}$/.test(detail) ? detail : "conflict";
}
