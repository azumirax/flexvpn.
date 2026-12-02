// Presentation helpers for the read-only audit viewer; the backend owns the data.
export const AUDIT_ACTIONS: readonly string[] = [
  "topup.created",
  "topup.cancelled",
  "transfer.created",
  "report.exported",
  "backup.configured",
  "backup.created",
  "backup.downloaded",
  "backup.deleted",
  "backup.verified",
  "maintenance.changed",
  "content.published",
  "asset.uploaded",
  "asset.archived",
  "asset.restored",
  "asset.updated",
  "customer.assigned",
  "reseller.changed",
  "reseller_price.set",
  "ticket.replied",
  "ticket.assigned",
  "ticket.closed",
  "ticket.reopened",
  "ticket.priority_changed",
  "provider.groups_refreshed",
  "subscription.manual_created",
  "subscription.enable_requested",
  "provider.test_on_hold",
  "provider.test_deleted",
  "profile.saved",
  "test_offer.saved",
  "test_offer.reset",
  "inventory.configured",
  "renewal.configured",
  "gift.confirmed",
  "refund.configured",
  "refund.reviewed",
  "refund.paid",
  "refund.card_read",
  "refund.created",
  "promotion.configured",
  "customer.controlled",
  "customer.configured",
  "broadcast.created",
  "broadcast.stopped",
  "sms_credit.reconciled",
  "sms_credit.noted",
  "order.discounted",
  "sms.configured",
  "parser.configured",
  "review.decided",
  "parser.suspended",
  "bank.saved",
  "destination.saved",
  "destination.corrected",
  "destination.replaced",
  "payment_policy.published",
  "attempt.created",
  "attempt.expired",
  "attempt.cancelled",
  "receipt.submitted",
  "late_claim.created",
  "order.created",
  "order.funded",
  "order.cancelled",
  "order.invalidated",
  "owner.initialized",
  "admin.created",
  "admin.updated",
  "admin.roles_changed",
  "role.created",
  "role.permissions_changed",
  "role.archived",
  "role.restored",
  "user.updated",
  "session.created",
  "session.logged_out",
  "session.revoked",
  "category.created",
  "category.updated",
  "product.created",
  "product.updated",
  "version.published",
  "version.selected",
  "provider.created",
  "provider.updated",
  "group.created",
  "group.updated",
  "mapping.created",
  "mapping.updated",
  "trial_policy.created",
  "trial_policy.updated",
  "trial.issued",
  "subscription.disable_requested",
  "brand.changed",
  "bot_profile.synced",
  "destination.archived",
  "destination.restored",
  "destination.deleted",
  "sms.archived",
  "sms.restored",
  "sms.deleted",
  "parser.archived",
  "parser.restored",
  "parser.deleted",
  "category.archived",
  "category.restored",
  "category.deleted",
  "product.archived",
  "product.restored",
  "product.moved",
  "product.deleted",
  "version.archived",
  "version.deleted",
  "admin.removed",
  "admin.restored",
  "provider.endpoint_changed",
  "provider.primary_changed",
  "provider.archived",
  "provider.restored",
  "provider.deleted",
  "provider.compatibility_checked",
  "provider.capability_restriction_cleared",
  "product.copied",
  "fulfillment.held",
  "fulfillment.approved",
  "fulfillment.released",
  "expense.saved",
  "report_setting.saved",
];

const NOUNS: Record<string, string> = {
  admin: "ادمین", asset: "تصویر", attempt: "تلاش پرداخت", backup: "پشتیبان",
  content: "محتوای ربات", maintenance: "حالت نگهداری", report: "گزارش", bank: "بانک", broadcast: "پیام همگانی",
  category: "دسته‌بندی", customer: "کاربر", destination: "مقصد پرداخت", gift: "هدیه",
  group: "گروه", inventory: "موجودی", late_claim: "واریز بعد از پایان مهلت", mapping: "اتصال پلن به پنل",
  order: "سفارش", owner: "مالک", parser: "الگوی خواندن پیامک", payment_policy: "سیاست پرداخت",
  product: "محصول", profile: "پروفایل", promotion: "تخفیف", provider: "ارائه‌دهنده",
  receipt: "رسید", refund: "بازپرداخت", renewal: "تمدید", reseller: "وضعیت نماینده",
  reseller_price: "قیمت نماینده", review: "بررسی پرداخت",
  role: "نقش", session: "نشست مدیریت", sms: "پیامک", subscription: "سرویس",
  test_offer: "تست رایگان", ticket: "تیکت", trial: "دوره آزمایشی",
  trial_policy: "سیاست آزمایشی", user: "کاربر", version: "نسخه",
  topup: "شارژ کیف پول", transfer: "انتقال موجودی",
  brand: "برند فروشگاه", bot_profile: "پروفایل تلگرام ربات",
  sms_credit: "واریز بدون سفارش",
  fulfillment: "تحویل سفارش پس از تعویض پنل",
  expense: "هزینه‌های ماهانه",
  report_setting: "ارسال خودکار گزارش فروش در تلگرام",
};

const VERBS: Record<string, string> = {
  archived: "بایگانی شد", downloaded: "دانلود شد", exported: "خروجی گرفته شد", stopped: "متوقف شد",
  reconciled: "به کیف پول نقدی واریز شد", noted: "یادداشت گرفت",
  uploaded: "بارگذاری شد", verified: "اعتبارسنجی شد", deleted: "حذف شد",
  assigned: "ارجاع شد", cancelled: "لغو شد", changed: "تغییر کرد", set: "ثبت شد", card_read: "شماره کارت مشاهده شد",
  closed: "بسته شد", configured: "تنظیم شد", confirmed: "تأیید شد", controlled: "مدیریت شد",
  created: "ایجاد شد", decided: "تصمیم‌گیری شد", disable_requested: "درخواست غیرفعال‌سازی",
  discounted: "تخفیف خورد", enable_requested: "درخواست فعال‌سازی", expired: "منقضی شد",
  funded: "پرداخت شد", groups_refreshed: "گروه‌ها به‌روز شد", compatibility_checked: "سازگاری بررسی شد", capability_restriction_cleared: "محدودیت عملیات برداشته شد", initialized: "راه‌اندازی شد",
  invalidated: "نامعتبر شد", issued: "صادر شد", logged_out: "خروج انجام شد",
  manual_created: "دستی ایجاد شد", paid: "پرداخت شد", permissions_changed: "دسترسی‌ها تغییر کرد",
  corrected: "اصلاح شد", replaced: "جایگزین شد", moved: "به دستهٔ دیگر منتقل شد",
  priority_changed: "اولویت تغییر کرد", published: "منتشر شد", reopened: "بازگشایی شد",
  replied: "پاسخ داده شد", reset: "بازنشانی شد", restored: "بازیابی شد", reviewed: "بررسی شد", removed: "حذف شد",
  revoked: "باطل شد", roles_changed: "نقش‌ها تغییر کرد", saved: "ذخیره شد",
  selected: "انتخاب شد", endpoint_changed: "نشانی پنل تغییر کرد", primary_changed: "برای سرویس‌های جدید انتخاب شد",
  copied: "به پنل جدید کپی شد", held: "منتظر تأیید مدیر ماند", approved: "تأیید و تحویل شد", released: "برای رسیدگی دستی کنار گذاشته شد", synced: "اعمال شد", submitted: "ثبت شد", suspended: "معلق شد",
  test_deleted: "سرویس تست حذف شد", test_on_hold: "سرویس تست ساخته شد", updated: "ویرایش شد",
};

export function actionLabel(action: string): string {
  const [prefix, suffix] = action.split(/\.([\s\S]*)/);
  const noun = NOUNS[prefix];
  const verb = suffix ? VERBS[suffix] : undefined;
  return noun && verb ? `${noun} ${verb}` : action;
}

const ACTORS: Record<string, string> = { customer: "کاربر", system: "سیستم", admin: "ادمین" };

export interface AuditItem {
  id: string;
  created_at: string;
  action: string;
  actor_kind: string;
  actor_username: string | null;
  target_type: string;
  target_ref: string;
}

export function actorLabel(item: Pick<AuditItem, "actor_kind" | "actor_username">): string {
  const base = ACTORS[item.actor_kind] ?? "نامشخص";
  return item.actor_username ? `${base} (@${item.actor_username})` : base;
}

export interface AuditFilters {
  action: string;
  dateFrom: string;
  dateTo: string;
}

const DATE = /^\d{4}-\d{2}-\d{2}$/;

// Only validated values reach the query string; the backend validates again.
export function auditQuery(filters: AuditFilters, page: number, pageSize = 25): string {
  const query = new URLSearchParams();
  query.set("page", String(Math.min(Math.max(Math.trunc(page) || 1, 1), 10000)));
  query.set("page_size", String(Math.min(Math.max(Math.trunc(pageSize) || 25, 1), 50)));
  if (AUDIT_ACTIONS.includes(filters.action)) query.set("action", filters.action);
  if (DATE.test(filters.dateFrom)) query.set("date_from", filters.dateFrom);
  if (DATE.test(filters.dateTo)) query.set("date_to", filters.dateTo);
  return query.toString();
}
