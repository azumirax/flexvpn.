// PasarGuard connection setup rules shared by the providers page and its tests. The API key never
// reaches the browser: the server binds this single secret reference to the key stored in its
// private settings (`sudo flexvpn config set-pasarguard`), and only for the panel URL saved there.

export const PASARGUARD_SECRET_REF = "secret://pasarguard/e2-test";

// Issue #78: one server secret slot per panel (`sudo flexvpn config set-pasarguard --slot N`).
// Responses name a slot by number only; the form posts that slot's fixed reference. Mirrors
// backend `provisioning.SECRET_SLOTS` in order (pinned by test_issue78_providers.py).
export const SECRET_SLOT_REFS = ["secret://pasarguard/e2-test", "secret://pasarguard/panel-2", "secret://pasarguard/panel-3"];

export function slotRef(slot: number | null | undefined): string {
  return SECRET_SLOT_REFS[(slot ?? 1) - 1] ?? PASARGUARD_SECRET_REF;
}

// Issue #78 R9: archiving a used connection always needs a typed confirmation; it names the
// services the bot stops managing when there are any. Deleting an unused one needs none.
export function archivePhrase(outcome: string, services: number): string | null {
  if (outcome !== "archive") return null;
  return services > 0 ? `${services.toLocaleString("fa-IR")} سرویس دیگر از ربات مدیریت نمی‌شود` : "بایگانی اتصال";
}

export interface SecretSlot { slot: number; configured: boolean; origin: string | null; connection_id: string | null }

export const CONNECTION_STATE: Record<string, { text: string; tone: "good" | "warn" | "neutral" | "bad" }> = {
  primary: { text: "فروش و سرویس‌های جدید", tone: "good" },
  legacy: { text: "فقط مدیریت سرویس‌های قبلی (بدون تمدید)", tone: "warn" },
  off: { text: "خاموش", tone: "bad" },
  archived: { text: "بایگانی", tone: "neutral" },
};

export function connectionState(state: string | undefined) {
  return CONNECTION_STATE[state ?? ""] ?? { text: state ?? "—", tone: "neutral" as const };
}

export interface ConnectionForm {
  name: string;
  endpoint: string;
  enabled: boolean;
  slot?: number;
}

// Mirrors the backend ConnectionInput: the panel origin only (HTTPS, host, optional port), no path,
// credentials, query or fragment; the adapter adds the API paths itself.
export function connectionProblem(form: ConnectionForm): string | null {
  if (!form.name.trim()) return "نام اتصال لازم است.";
  if (form.name.trim().length > 200) return "نام اتصال حداکثر ۲۰۰ نویسه است.";
  const value = form.endpoint.trim();
  if (!value) return "نشانی پنل لازم است.";
  if (value.length > 2048 || /\s|@/.test(value)) return "نشانی پنل معتبر نیست.";
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    return "نشانی پنل معتبر نیست؛ مثلاً https://panel.example.com:8443";
  }
  if (url.protocol !== "https:" || !url.hostname) return "نشانی پنل باید با https:// شروع شود.";
  if (url.search || url.hash || value.includes("?") || value.includes("#")) return "نشانی پنل نباید پارامتر یا # داشته باشد.";
  // Checked on the typed text: URL() normalizes away segments such as "/." before pathname.
  if (!["", "/"].includes(value.replace(/^https:\/\/[^/\\]*/i, "")))
    return "فقط نشانی اصلی پنل را وارد کنید، بدون مسیرهایی مانند /dashboard/ یا /api؛ مثلاً https://panel.example.com:8443";
  return null;
}

export function connectionPayload(form: ConnectionForm) {
  return { provider_type: "pasarguard", name: form.name.trim(), endpoint: form.endpoint.trim(), secret_ref: slotRef(form.slot), enabled: form.enabled };
}

// Cutover preview counts → Persian (Operation B).
export const CUTOVER_COUNTS: Record<string, string> = {
  sellable_plans: "پلن آمادهٔ فروش روی این پنل",
  services: "سرویس فعلی پنل قبلی (VPN آن‌ها قطع نمی‌شود)",
  unpaid_orders: "سفارش پرداخت‌نشدهٔ پنل قبلی",
  undelivered_orders: "سفارش پرداخت‌شدهٔ تحویل‌نشده (به صف تأیید مدیر می‌رود)",
  auto_renew: "تمدید خودکار فعال روی پنل قبلی (متوقف می‌شود)",
  renewal_plans: "پلن پنل قبلی (دیگر فروخته یا تمدید نمی‌شود)",
  test_offers: "تست رایگان روی پنل قبلی (دیگر داده نمی‌شود)",
};

export function cutoverLines(counts: Record<string, number>): string[] {
  return Object.entries(counts).map(([key, value]) => `${CUTOVER_COUNTS[key] ?? key}: ${value.toLocaleString("fa-IR")}`);
}

export const HOLD_STATE: Record<string, string> = { held: "منتظر تصمیم مدیر", delivered: "روی پنل جدید تحویل شد", released: "به مسیر بازپرداخت رفت" };

export interface SetupInput {
  connections: { id: string; enabled: boolean }[];
  groups: { provider_connection_id: string; enabled: boolean; verified_at: string | null }[];
  profiles: { enabled: boolean; provider_group_id: string | null }[];
}

export type SetupStep = { key: "connection" | "groups" | "profile"; done: boolean };

// The path every provisioning needs: an enabled connection, Groups fetched from it, and an
// enabled profile mapped to a Group (plans and test offers then select that profile).
export function setupSteps({ connections, groups, profiles }: SetupInput): SetupStep[] {
  const active = connections.filter((connection) => connection.enabled).map((connection) => connection.id);
  const fetched = groups.some((group) => active.includes(group.provider_connection_id) && group.enabled && group.verified_at);
  return [
    { key: "connection", done: active.length > 0 },
    { key: "groups", done: fetched },
    { key: "profile", done: profiles.some((profile) => profile.enabled && profile.provider_group_id) },
  ];
}

// Issue #83: per-connection compatibility. The reported panel version is metadata; each READ is
// judged by its own validated response, and WRITE trust comes only from the reviewed contract
// registry on the server (enforced again before every write). Mirrors `provider_compatibility.view`.
export type CapabilityStatus = "compatible" | "incompatible" | "permission_denied" | "unavailable" | "not_tested" | "stale";
export interface CapabilityResult { capability: string; status: CapabilityStatus; error_code: string | null; checked_at?: string | null; last_success_at?: string | null; stale?: boolean }
export interface Compatibility {
  connection_id: string;
  observed_version: string | null;
  normalized_version: string | null;
  read_contract_reviewed: boolean;
  write_basis: string | null;
  version_observed_at: string | null;
  previous_version: string | null;
  version_changed_at: string | null;
  checked_at: string | null;
  completed_at: string | null;
  last_error_code: string | null;
  next_check_at: string | null;
  stale: boolean;
  reads: CapabilityResult[];
  writes: CapabilityResult[];
}

export const CAPABILITY_LABELS: Record<string, string> = {
  system: "نسخه و سلامت API",
  groups: "فهرست گروه‌ها",
  group: "جزئیات گروه",
  account: "حساب، مصرف و لینک سرویس",
  account_lookup: "جست‌وجوی حساب برای تطبیق",
  create: "ساخت سرویس",
  modify: "تمدید و تغییر حجم/زمان",
  next_plan: "آماده‌سازی تمدید سرویس غیرفعال",
  activate_next: "فعال‌سازی تمدید سرویس غیرفعال",
  disable: "غیرفعال/فعال‌سازی",
  revoke_sub: "تعویض لینک",
  delete: "حذف سرویس",
};

export const READ_STATUS: Record<CapabilityStatus, { text: string; tone: "good" | "warn" | "neutral" | "bad" }> = {
  compatible: { text: "سازگار", tone: "good" },
  incompatible: { text: "ناسازگار", tone: "bad" },
  permission_denied: { text: "بدون مجوز کلید", tone: "bad" },
  unavailable: { text: "نامشخص (در دسترس نبود)", tone: "warn" },
  not_tested: { text: "آزمایش‌نشده", tone: "neutral" },
  stale: { text: "قدیمی؛ دوباره بررسی شود", tone: "warn" },
};

export const WRITE_STATUS: Record<string, { text: string; tone: "good" | "warn" | "neutral" | "bad" }> = {
  compatible: { text: "مجاز (قرارداد تأییدشده)", tone: "good" },
  not_tested: { text: "تأییدنشده؛ ارسال نمی‌شود", tone: "warn" },
  stale: { text: "قدیمی؛ پیش از ارسال دوباره بررسی می‌شود", tone: "warn" },
};

export const COMPAT_DETAIL: Record<string, string> = {
  no_sample: "نمونه‌ای برای آزمایش وجود ندارد.",
  sample_missing: "حساب نمونه در پنل پیدا نشد.",
  unknown_write_capability: "قرارداد نوشتن برای این نسخه تأیید نشده است.",
  missing_scope: "کلید API این مجوز را ندارد.",
  auth_configuration: "کلید یا تنظیم سرور پذیرفته نشد.",
  schema_incompatible: "ساختار پاسخ با قرارداد یکی نیست.",
  unexpected_status: "پاسخ غیرمنتظره.",
  endpoint_not_found: "این بخش API پیدا نشد.",
  identity_mismatch: "حساب نمونه با سابقهٔ FlexVPN یکی نیست.",
  rate_limited: "محدودیت تعداد درخواست.",
  panel_unreachable: "پنل در دسترس نبود.",
};

export function capabilityLabel(capability: string): string {
  return CAPABILITY_LABELS[capability] ?? capability;
}

export function readStatus(status: string) {
  return READ_STATUS[status as CapabilityStatus] ?? READ_STATUS.not_tested;
}

export function writeStatus(status: string) {
  return WRITE_STATUS[status] ?? WRITE_STATUS.not_tested;
}

export function compatDetail(code: string | null | undefined): string | null {
  return code ? (COMPAT_DETAIL[code] ?? null) : null;
}

// The groups list shown is the last stored snapshot. It is "confirmed" only when the latest groups
// read succeeded and is current; otherwise it is labeled as stored and unconfirmed (never shown as
// verified after a failed refresh or a panel update).
export function groupsSnapshot(view: Compatibility | undefined): { confirmed: boolean; refreshedAt: string | null; note: string | null } {
  const groups = view?.reads.find((item) => item.capability === "groups");
  const refreshedAt = groups?.last_success_at ?? null;
  if (!groups || groups.status === "not_tested") return { confirmed: false, refreshedAt, note: null };
  if (groups.status === "compatible") return { confirmed: true, refreshedAt, note: null };
  if (groups.status === "stale") return { confirmed: false, refreshedAt, note: view?.version_changed_at ? "وضعیت ذخیره‌شده؛ پس از تغییر نسخهٔ پنل تأیید نشده است." : "وضعیت ذخیره‌شده؛ به‌تازگی تأیید نشده است." };
  return { confirmed: false, refreshedAt, note: "وضعیت ذخیره‌شده؛ آخرین تلاش برای به‌روزرسانی ناموفق بود و تأیید نشده است." };
}

// One short headline for the connection, most critical first; nothing sensitive.
export function compatibilityHeadline(view: Compatibility | undefined): { text: string; tone: "good" | "warn" | "neutral" | "bad" } {
  if (!view || !view.checked_at && view.reads.every((item) => item.status === "not_tested")) return { text: "هنوز بررسی نشده", tone: "neutral" };
  const reads = view.reads.filter((item) => item.status !== "not_tested");
  if (reads.some((item) => item.status === "incompatible")) return { text: "بخشی از API ناسازگار است", tone: "bad" };
  if (reads.some((item) => item.status === "permission_denied")) return { text: "کلید API برای بخشی مجوز ندارد", tone: "bad" };
  if (view.observed_version && view.writes.some((item) => item.status === "not_tested")) return { text: "خواندن مجاز؛ نوشتن برای این نسخه تأییدنشده", tone: "warn" };
  if (view.stale || reads.some((item) => item.status === "stale")) return { text: "نتیجهٔ قدیمی؛ دوباره بررسی شود", tone: "warn" };
  if (reads.some((item) => item.status === "unavailable")) return { text: "پنل موقتاً در دسترس نبود", tone: "warn" };
  return { text: "سازگار", tone: "good" };
}
