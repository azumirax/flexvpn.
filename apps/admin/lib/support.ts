// Support Inbox presentation over /api/admin/support/*. Pure and unit-tested; the backend owns
// queues, versions, permissions and attachment validation. Nothing here authorizes anything.

export type Queue = "waiting" | "mine" | "unassigned" | "open" | "closed" | "all";
export type Category = "payment" | "service" | "technical" | "other";
export type Priority = "normal" | "high";

export interface AdminRef { id: string; label: string }
export interface CustomerRef { user_id: string; telegram_id: number | null; username: string | null }
export interface Preview { author: "customer" | "admin"; text: string | null; has_attachment: boolean; created_at: string }

export interface TicketItem {
  id: string;
  number: number;
  category: Category;
  status: "open" | "closed";
  awaiting: "admin" | "customer";
  priority: Priority;
  version: number;
  created_at: string;
  last_message_at: string;
  closed_at: string | null;
  closed_by: "customer" | "admin" | null;
  assignee: AdminRef | null;
  customer: CustomerRef;
  preview?: Preview | null;
}

export interface TicketPage { items: TicketItem[]; page: number; page_size: number; total: number }

export interface QueueCount { count: number; oldest_at: string | null }
export interface SupportSummary {
  observed_at: string;
  waiting: QueueCount;
  waiting_high: number;
  mine: QueueCount;
  mine_waiting: QueueCount;
  unassigned: QueueCount;
  open: QueueCount;
  closed: number;
}

export interface Attachment { content_type: string; filename: string; byte_size: number }
export interface Message {
  id: string;
  author: "customer" | "admin";
  admin: AdminRef | null;
  body: string | null;
  attachment: Attachment | null;
  created_at: string;
}
export interface MessagePage { items: Message[]; has_more: boolean }

export interface TicketEvent {
  id: string;
  action: string;
  actor_kind: "customer" | "admin";
  actor: AdminRef | null;
  assignee: AdminRef | null;
  priority: Priority | null;
  created_at: string;
}

export interface TicketDetail {
  ticket: TicketItem;
  customer: CustomerRef & { active: boolean; blocked: boolean; open_tickets: number; can_open_profile: boolean };
  services: { id: string; label: string | null; state: string; expiry_at: string | null }[] | null;
  orders: { id: string; plan: string | null; status: string; amount_rial: number; created_at: string }[] | null;
  wallet: { cash_rial: number; promotional_rial: number } | null;
  events: TicketEvent[];
  message_count: number;
  can_manage: boolean;
  customer_reopen_until: string | null;
}

export interface TicketState {
  id: string;
  number: number;
  version: number;
  status: "open" | "closed";
  awaiting: "admin" | "customer";
  priority: Priority;
  assignee: AdminRef | null;
  message_id: string | null;
}

export interface Assignee { id: string; label: string; is_self: boolean }

// Queue tabs in triage order. `all` is used by search and Customer 360, not shown as a tab.
export const QUEUES: readonly { key: Exclude<Queue, "all">; title: string; short: string; empty: string }[] = [
  { key: "waiting", title: "در انتظار پاسخ مدیریت", short: "در انتظار پاسخ", empty: "تیکتی منتظر پاسخ مدیریت نیست." },
  { key: "mine", title: "تیکت‌های من", short: "تیکت‌های من", empty: "تیکت بازی به شما سپرده نشده است." },
  { key: "unassigned", title: "بدون مسئول", short: "بدون مسئول", empty: "همهٔ تیکت‌های باز مسئول دارند." },
  { key: "open", title: "تیکت‌های باز", short: "باز", empty: "تیکت بازی وجود ندارد." },
  { key: "closed", title: "بسته‌شده", short: "بسته‌شده", empty: "هنوز تیکتی بسته نشده است." },
];
export const QUEUE_KEYS = QUEUES.map((queue) => queue.key);

export const CATEGORIES: Record<Category, string> = {
  payment: "پرداخت و سفارش", service: "سرویس و اتصال", technical: "مشکل فنی", other: "سایر موارد",
};
export const PRIORITIES: Record<Priority, string> = { normal: "عادی", high: "فوری" };
export const STATUS: Record<string, string> = { open: "باز", closed: "بسته" };
export const AWAITING: Record<string, string> = { admin: "منتظر پاسخ مدیریت", customer: "منتظر پاسخ مشتری" };

// Append-only ticket events (backend vocabulary) → Persian timeline text.
export function eventText(event: TicketEvent): string {
  const who = event.actor_kind === "customer" ? "مشتری" : (event.actor?.label ?? "ادمین");
  switch (event.action) {
    case "created": return "مشتری تیکت را ایجاد کرد";
    case "customer_replied": return "مشتری پیام فرستاد";
    case "admin_replied": return `${who} پاسخ داد`;
    case "assigned": return `${who} تیکت را به ${event.assignee?.label ?? "ادمین"} سپرد`;
    case "unassigned": return `${who} مسئول تیکت را برداشت`;
    case "priority_changed": return `${who} اولویت را «${PRIORITIES[event.priority ?? "normal"] ?? event.priority}» کرد`;
    case "closed": return event.actor_kind === "customer" ? "مشتری تیکت را بست" : `${who} تیکت را بست`;
    case "reopened": return event.actor_kind === "customer" ? "مشتری تیکت را دوباره باز کرد" : `${who} تیکت را دوباره باز کرد`;
    default: return event.action;
  }
}

// Message bubbles already show replies; only state changes are interleaved as system rows.
export const SYSTEM_EVENTS = new Set(["created", "assigned", "unassigned", "priority_changed", "closed", "reopened"]);

const DIGITS: Record<string, string> = {};
"۰۱۲۳۴۵۶۷۸۹".split("").forEach((d, i) => (DIGITS[d] = String(i)));
"٠١٢٣٤٥٦٧٨٩".split("").forEach((d, i) => (DIGITS[d] = String(i)));

// Exact identity search only (ticket number, Telegram ID, @username, UUID). Persian digits and
// a leading «#» are normalized so the value passes the BFF query allow-list.
export function normalizeTicketSearch(raw: string): string | null {
  const text = raw.trim().replace(/[۰-۹٠-٩]/g, (d) => DIGITS[d] ?? d).replace(/^#/, "").slice(0, 64);
  if (!text) return null;
  return /^[A-Za-z0-9_.@:-]{1,64}$/.test(text) ? text : null;
}

export interface TicketFilters {
  queue: Queue;
  page: number;
  category: Category | "";
  priority: Priority | "";
  search: string;
}
export const EMPTY_FILTERS: TicketFilters = { queue: "waiting", page: 1, category: "", priority: "", search: "" };
export const PAGE_SIZE = 20;

export function ticketsPath(filters: TicketFilters, userId?: string): string {
  const params = new URLSearchParams({ queue: filters.queue, page: String(Math.max(1, filters.page)), page_size: String(PAGE_SIZE) });
  if (filters.category) params.set("category", filters.category);
  if (filters.priority) params.set("priority", filters.priority);
  const search = filters.search ? normalizeTicketSearch(filters.search) : null;
  if (search) params.set("search", search);
  if (userId) params.set("user_id", userId);
  return `/api/admin/support/tickets?${params}`;
}

export function queueCount(summary: SupportSummary | null, queue: Queue): number | null {
  if (!summary) return null;
  switch (queue) {
    case "waiting": return summary.waiting.count;
    case "mine": return summary.mine.count;
    case "unassigned": return summary.unassigned.count;
    case "open": return summary.open.count;
    case "closed": return summary.closed;
    default: return null;
  }
}

function order(a: Message, b: Message): number {
  return a.created_at === b.created_at ? (a.id < b.id ? -1 : a.id > b.id ? 1 : 0) : a.created_at < b.created_at ? -1 : 1;
}

// Messages are append-only: merging pages by id can never lose or duplicate a message,
// whatever order pages, replies and refreshes arrive in.
export function mergeMessages(current: readonly Message[], incoming: readonly Message[]): Message[] {
  const byId = new Map<string, Message>();
  for (const message of current) byId.set(message.id, message);
  for (const message of incoming) byId.set(message.id, message);
  return [...byId.values()].sort(order);
}

export type TimelineRow =
  | { kind: "message"; key: string; message: Message }
  | { kind: "event"; key: string; event: TicketEvent }
  | { kind: "day"; key: string; label: string };

function dayLabel(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.valueOf()) ? "" : date.toLocaleDateString("fa-IR-u-nu-latn", { weekday: "long", day: "numeric", month: "long", year: "numeric" });
}

// Chronological thread with system events. Events older than the oldest loaded message are held
// back while older history is still unloaded, so nothing appears out of order.
export function timeline(messages: readonly Message[], events: readonly TicketEvent[], complete: boolean): TimelineRow[] {
  const oldest = messages[0]?.created_at;
  const shown = events.filter((event) => SYSTEM_EVENTS.has(event.action) && (complete || (oldest !== undefined && event.created_at >= oldest)));
  const rows: { at: string; rank: number; row: TimelineRow }[] = [
    ...messages.map((message) => ({ at: message.created_at, rank: 1, row: { kind: "message" as const, key: `m:${message.id}`, message } })),
    ...shown.map((event) => ({ at: event.created_at, rank: 0, row: { kind: "event" as const, key: `e:${event.id}`, event } })),
  ].sort((a, b) => (a.at === b.at ? a.rank - b.rank : a.at < b.at ? -1 : 1));
  const out: TimelineRow[] = [];
  let day = "";
  for (const item of rows) {
    const label = dayLabel(item.at);
    if (label && label !== day) {
      day = label;
      out.push({ kind: "day", key: `d:${item.at.slice(0, 10)}:${out.length}`, label });
    }
    out.push(item.row);
  }
  return out;
}

// Attachments: same contract as the backend (content-sniffed JPEG/PNG/WebP/PDF, ≤ 10 MB).
export const MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024;
export const MAX_BODY = 4000;
export const ATTACHMENT_TYPES = ["image/jpeg", "image/png", "image/webp", "application/pdf"] as const;
export const ATTACHMENT_ACCEPT = ATTACHMENT_TYPES.join(",");

export function sniffAttachment(bytes: Uint8Array): (typeof ATTACHMENT_TYPES)[number] | null {
  const starts = (sig: number[], at = 0) => sig.every((value, index) => bytes[at + index] === value);
  if (starts([0xff, 0xd8, 0xff])) return "image/jpeg";
  if (starts([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])) return "image/png";
  if (starts([0x52, 0x49, 0x46, 0x46]) && starts([0x57, 0x45, 0x42, 0x50], 8)) return "image/webp";
  if (starts([0x25, 0x50, 0x44, 0x46, 0x2d])) return "application/pdf";
  return null;
}

export function isImage(type: string | null | undefined): boolean {
  return type === "image/jpeg" || type === "image/png" || type === "image/webp";
}

// Reply validation mirrors the backend so the composer explains problems before sending.
export function replyProblem(body: string, file: { size: number } | null): string | null {
  const text = body.trim();
  if (!text && !file) return "متن پاسخ یا یک فایل لازم است.";
  if (text.length > MAX_BODY) return `متن پاسخ حداکثر ${MAX_BODY.toLocaleString("fa-IR-u-nu-latn")} نویسه است.`;
  if (file && (file.size <= 0 || file.size > MAX_ATTACHMENT_BYTES)) return "حجم فایل باید حداکثر 10 مگابایت باشد.";
  return null;
}

export function attachmentUrl(ticketId: string, messageId: string): string {
  return `/api/support/attachments/${ticketId}/${messageId}`;
}

// Unsent drafts are kept per ticket in sessionStorage (this tab only, cleared on send). Drafts are
// text the admin typed; no customer data, files or tokens are stored.
export function draftKey(ticketId: string): string {
  return `admin:support-draft:${ticketId}`;
}

export const SUPPORT_ERRORS: Record<string, string> = {
  stale: "این تیکت همین حالا تغییر کرده است (پیام یا اقدام جدید). نسخهٔ تازه بارگذاری شد؛ دوباره بررسی و ارسال کنید.",
  ticket_closed: "این تیکت بسته شده است؛ برای پاسخ ابتدا آن را دوباره باز کنید.",
  assignee_unavailable: "ادمین انتخاب‌شده فعال نیست یا دسترسی مشاهدهٔ تیکت ندارد.",
  attachment_rejected: "فایل پذیرفته نشد. فقط تصویر JPEG/PNG/WebP یا PDF تا 10 مگابایت مجاز است.",
  idempotency_conflict: "این درخواست با درخواست قبلی هم‌خوان نیست. صفحه را تازه کنید.",
  in_progress: "درخواست قبلی هنوز در حال انجام است. چند لحظه بعد دوباره بررسی کنید.",
};

// Mission Control hint: oldest customer message waiting for an admin after which the card is
// marked urgent (presentation only; it never changes a ticket).
export const SUPPORT_URGENT_MINUTES = 60;

export function supportUrgency(queue: QueueCount, now = Date.now()): "clear" | "attention" | "urgent" {
  if (queue.count <= 0) return "clear";
  const oldest = queue.oldest_at ? new Date(queue.oldest_at).valueOf() : Number.NaN;
  return Number.isFinite(oldest) && now - oldest >= SUPPORT_URGENT_MINUTES * 60_000 ? "urgent" : "attention";
}
