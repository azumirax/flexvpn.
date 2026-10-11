// Synthetic Phase 5-B2B fixtures for the browser checks (no real customer data). Shapes follow
// backend/src/flexvpn/support_admin_api.py and communications_api.py responses.

export const B2B_PERMISSIONS = [
  "support_tickets.read", "support_tickets.manage", "broadcasts.manage", "notification_settings.read",
  "notification_settings.manage", "support.manage",
];

const UUID = (n) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
export const TICKET_ID = UUID(700);
export const BROADCAST_ID = UUID(800);

// Small valid PNG (24×16, London Blue).
export const PNG = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAABgAAAAQCAIAAACDRijCAAAAGklEQVR4nGMwq19OFcQwatCoQaMGjRpEGQIAcMoKHwXJKAAAAAAASUVORK5CYII=", "base64");

export function b2bState(now = Date.now()) {
  const iso = (minutesAgo) => new Date(now - minutesAgo * 60_000).toISOString();
  const customer = { user_id: UUID(1), telegram_id: 7_000_000_001, username: "Ali_Rezaei_Very_Long_Username_32" };
  const agent = { id: UUID(900), label: "@support_agent" };
  const ticket = (n, overrides = {}) => ({
    id: UUID(700 + n), number: 1040 + n, category: ["payment", "service", "technical", "other"][n % 4], status: "open", awaiting: "admin",
    priority: n === 0 ? "high" : "normal", version: 4, created_at: iso(300 + n), last_message_at: iso(90 - n * 5), closed_at: null, closed_by: null,
    assignee: n % 2 ? agent : null, customer: n ? { user_id: UUID(2 + n), telegram_id: 7_000_000_100 + n, username: n % 3 ? null : `user_${n}` } : customer,
    preview: { author: "customer", text: n === 0 ? "سلام، از دیشب سرویس وصل نمی‌شود و پیام خطای TLS handshake می‌دهد. لطفاً بررسی کنید؛ کد سفارش 7f3a-long-identifier-without-spaces-0123456789" : "پیگیری سفارش", has_attachment: n === 2, created_at: iso(90 - n * 5) },
    ...overrides,
  });
  const messages = Array.from({ length: 41 }, (_, i) => ({
    id: UUID(1000 + i),
    author: i % 3 === 2 ? "admin" : "customer",
    admin: i % 3 === 2 ? agent : null,
    body: i === 40 ? null : i === 0 ? "سلام، سرویس من از دیشب قطع است. شناسهٔ پرداخت: 7f3a9c2e-long-identifier-without-spaces-0123456789" : `پیام شمارهٔ ${i} — متن نمونه برای بررسی چیدمان راست‌به‌چپ با English words و 12345.`,
    attachment: i === 40 ? { content_type: "image/png", filename: "اسکرین‌شات خطا.png", byte_size: 68 } : i === 20 ? { content_type: "application/pdf", filename: "receipt-long-file-name-for-wrapping.pdf", byte_size: 152_000 } : null,
    created_at: iso(2000 - i * 45),
  }));
  return {
    iso,
    tickets: [ticket(0), ticket(1), ticket(2), ticket(3, { status: "closed", awaiting: "customer", closed_at: iso(30), closed_by: "admin" })],
    messages,
    version: 4,
    events: [
      { id: UUID(1500), action: "created", actor_kind: "customer", actor: null, assignee: null, priority: null, created_at: iso(2001) },
      { id: UUID(1501), action: "assigned", actor_kind: "admin", actor: agent, assignee: agent, priority: null, created_at: iso(1300) },
      { id: UUID(1502), action: "priority_changed", actor_kind: "admin", actor: agent, assignee: null, priority: "high", created_at: iso(200) },
    ],
    templates: {
      catalog: {
        payment_confirmed: { default: "✅ پرداخت سفارش شما به مبلغ {amount} تومان تأیید شد.\nسرویس در حال آماده‌سازی است.", variables: ["amount", "customer_name", "plan"], mandatory: true },
        test_ready: { default: "🧪 سرویس تست شما آماده است. لینک اتصال در «سرویس‌های من» است.", variables: ["customer_name", "service"], mandatory: false },
        traffic_warning: { default: "⚠️ {percent}٪ حجم سرویس «{service}» مصرف شده است.\nحجم باقی‌مانده: {remaining}", variables: ["customer_name", "expiry", "percent", "remaining", "service"], mandatory: false },
        support_reply: { default: "🎧 پاسخ جدید برای تیکت #{ticket} ثبت شد.", variables: ["customer_name", "ticket"], mandatory: true },
        service_expired: { default: "⚠️ اعتبار سرویس «{service}» به پایان رسید.", variables: ["customer_name", "service"], mandatory: false },
      },
      overrides: { service_expired: { enabled: false, text: null }, traffic_warning: { enabled: true, text: "⚠️ {percent}٪ از «{service}» مصرف شد." } },
      revision: UUID(1600),
      updated_at: iso(600),
    },
    alerts: { version: UUID(1700), settings: { usage: [{ percentage: 80, enabled: true }, { percentage: 90, enabled: true }], time: [{ seconds: 86400, enabled: true }, { seconds: 21600, enabled: true }] } },
    supportConfig: { label: "ارتباط با پشتیبانی", message: "پاسخ‌گویی همه‌روزه از ۹ تا ۲۱.", contact_url: "https://t.me/flex_support_example" },
    broadcasts: [
      { id: BROADCAST_ID, audience: "buyers", content_kind: "text", created_at: iso(40), expanded: true, queued: 1200, sent: 1100, failed: 12, uncertain: 3, skipped: 25, pending: 60, actor_label: "@flex_owner_with_a_long_name", preview: "اطلاعیهٔ به‌روزرسانی سرورها — لطفاً لینک اشتراک را یک‌بار به‌روز کنید." },
      { id: UUID(801), audience: "all", content_kind: "forward", created_at: iso(3000), expanded: true, queued: 2000, sent: 1980, failed: 5, uncertain: 0, skipped: 15, pending: 0, actor_label: "@flex_owner_with_a_long_name", preview: null },
      { id: UUID(802), audience: "all", content_kind: "text", created_at: iso(1), expanded: false, queued: 0, sent: 0, failed: 0, uncertain: 0, skipped: 0, pending: 0, actor_label: null, preview: "پیام در حال آماده‌سازی" },
    ],
  };
}

export function b2bRoute(state, path, query, permissions) {
  const has = (code) => permissions.includes(code);
  if (path.startsWith("support/") || path === "support") {
    if (!has("support_tickets.read")) return { status: 403 };
  }
  if (path === "support/summary") {
    const open = state.tickets.filter((t) => t.status === "open");
    const waiting = open.filter((t) => t.awaiting === "admin");
    return { body: { observed_at: new Date().toISOString(), waiting: { count: waiting.length, oldest_at: state.iso(95) }, waiting_high: 1, mine: { count: 1, oldest_at: state.iso(70) }, mine_waiting: { count: 1, oldest_at: state.iso(70) }, unassigned: { count: 2, oldest_at: state.iso(90) }, open: { count: open.length, oldest_at: state.iso(95) }, closed: 1 } };
  }
  if (path === "support/tickets") {
    const queue = query.get("queue") ?? "waiting";
    const userId = query.get("user_id");
    let items = state.tickets.filter((t) => (queue === "closed" ? t.status === "closed" : queue === "all" ? true : t.status === "open"));
    if (userId) items = items.filter((t) => t.customer.user_id === userId);
    if (query.get("search")) items = items.filter((t) => String(t.number) === query.get("search") || String(t.customer.telegram_id) === query.get("search"));
    return { body: { items, page: 1, page_size: 20, total: items.length } };
  }
  if (path === "support/assignees") {
    if (!has("support_tickets.manage")) return { status: 403 };
    return { body: [{ id: UUID(901), label: "@flex_owner_with_a_long_name", is_self: true }, { id: UUID(900), label: "@support_agent", is_self: false }] };
  }
  const detail = /^support\/tickets\/([^/]+)$/.exec(path);
  if (detail) {
    const found = state.tickets.find((t) => t.id === detail[1]) ?? state.tickets[0];
    const ticket = { ...found, version: found.id === TICKET_ID ? state.version : found.version };
    return {
      body: {
        ticket,
        customer: { ...ticket.customer, active: true, blocked: false, open_tickets: 2, can_open_profile: has("users.read") },
        services: has("subscriptions.read") ? [{ id: UUID(21), label: "سرویس شخصی علی", state: "active", expiry_at: state.iso(-20000) }] : null,
        orders: has("orders.read") ? [{ id: UUID(11), plan: "پلن طلایی ۳۰ روزه", status: "paid", amount_rial: 2_500_000, created_at: state.iso(3000) }] : null,
        wallet: has("wallet_admin.read") ? { cash_rial: 5_000_000, promotional_rial: 120_000 } : null,
        events: state.events,
        message_count: state.messages.length,
        can_manage: has("support_tickets.manage"),
        customer_reopen_until: ticket.closed_at ? state.iso(-10000) : null,
      },
    };
  }
  const thread = /^support\/tickets\/([^/]+)\/messages$/.exec(path);
  if (thread) {
    const before = query.get("before");
    const end = before ? state.messages.findIndex((m) => m.id === before) : state.messages.length;
    const start = Math.max(0, end - 30);
    return { body: { items: state.messages.slice(start, end), has_more: start > 0 } };
  }
  if (path.startsWith("broadcasts")) {
    if (!has("broadcasts.manage")) return { status: 403 };
    if (path === "broadcasts/audiences") return { body: { observed_at: new Date().toISOString(), all: 4210, buyers: 1730 } };
    if (path === "broadcasts") return { body: { items: state.broadcasts, page: 1, page_size: 10, total: state.broadcasts.length } };
    const item = state.broadcasts.find((b) => path === `broadcasts/${b.id}`) ?? state.broadcasts[0];
    return { body: { ...item, message: item.preview ? `${item.preview}\n\nبا سپاس، تیم FlexVPN` : null, reasons: [{ status: "skipped", code: "notification.skipped", count: 25 }, { status: "failed", code: "telegram.forbidden", count: 12 }, { status: "uncertain", code: "telegram.uncertain", count: 3 }] } };
  }
  if (path === "customer-controls/notification-templates") return has("notification_settings.read") ? { body: state.templates } : { status: 403 };
  if (path === "notification-settings") return has("notification_settings.read") ? { body: state.alerts } : { status: 403 };
  if (path === "customer-controls/configuration/support") return has("support.manage") ? { body: state.supportConfig } : { status: 403 };
  return null;
}
