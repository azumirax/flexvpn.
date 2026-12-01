// Single registry of implemented admin routes, grouped into Flex OS workspaces. Presentation
// metadata only: every backend endpoint authorizes independently, and permissions come from the
// server per session.

export type IconKey =
  | "home" | "audit" | "user" | "users" | "services" | "catalog" | "inventory"
  | "providers" | "test" | "admins" | "roles" | "menu" | "orders" | "payments" | "bank" | "sms"
  | "wallet" | "finance" | "refund" | "discount" | "referral" | "reseller" | "settings"
  | "flow" | "pulse" | "search" | "support" | "inbox" | "broadcast" | "bell" | "chat"
  | "chart" | "report" | "backup" | "palette" | "channel" | "guide" | "image" | "power" | "spark";

export type WorkspaceKey = "business" | "operations" | "customers" | "commerce" | "support" | "catalog" | "settings" | "system";

export interface Workspace {
  key: WorkspaceKey;
  title: string;
  icon: IconKey;
}

// Order is the sidebar order. A workspace is shown only when it holds at least one visible route.
export const WORKSPACES: readonly Workspace[] = [
  { key: "business", title: "کسب‌وکار و گزارش‌ها", icon: "chart" },
  { key: "operations", title: "مرکز عملیات", icon: "home" },
  { key: "customers", title: "مشتریان", icon: "users" },
  { key: "commerce", title: "فروش و امور مالی", icon: "finance" },
  { key: "support", title: "پشتیبانی و ارتباطات", icon: "support" },
  { key: "catalog", title: "پلن‌ها و سرویس‌ها", icon: "catalog" },
  { key: "settings", title: "تنظیمات", icon: "settings" },
  { key: "system", title: "سیستم و مدیریت", icon: "admins" },
];

// Report families each keep their own read permission (see backend REPORTS registry).
export const REPORT_PERMISSIONS = [
  "business_dashboard.read", "refunds.read", "referral.read", "wallet_admin.read", "subscriptions.read",
  "inventory.read", "support_tickets.read", "broadcasts.manage", "audit.read",
] as const;

// Every settings destination; the hub shows only the ones the session can open.
export const SETTINGS_PERMISSIONS = [
  "maintenance.manage", "auto_renew.read", "subscriptions.read", "channels.manage", "guides.manage",
  "content.manage", "bot_appearance.manage", "payments.manage", "notification_settings.read",
  "support.manage", "refunds.read", "referral.read", "sms.read", "backups.read",
  "wallet_settings.manage", "branding.manage",
] as const;

export interface AdminRoute {
  path: string;
  title: string;
  icon: IconKey;
  group: WorkspaceKey;
  // Any-of; empty means any authenticated admin.
  permissions: readonly string[];
  order: number;
  // Extra Persian/English words for Spotlight matching.
  keywords?: readonly string[];
  help?: { title: string; text: string };
  // A section of another page (`host`): not in the menu; the old address opens the section and
  // still checks its own permissions.
  host?: string;
}

// Mirrors backend OVERVIEW_PERMISSIONS: /admin/operations/overview fails closed without one.
export const OVERVIEW_PERMISSIONS = [
  "payment_review.read", "refunds.read", "orders.read", "subscriptions.read", "providers.read", "sms.read",
] as const;

// Queues the Workboard (Flowboard) can show; it opens only when one of them is readable.
export const WORKBOARD_PERMISSIONS = ["orders.read", "payment_review.read", "subscriptions.read", "refunds.read", "support_tickets.read"] as const;

// Support/communications pages; Mission Control and the Workboard read the support summary only
// with support_tickets.read.
export const SUPPORT_READ = "support_tickets.read";

export const ADMIN_ROUTES: readonly AdminRoute[] = [
  {
    path: "/business", title: "داشبورد کسب‌وکار", icon: "chart", group: "business", permissions: ["business_dashboard.read"], order: 5,
    keywords: ["فروش", "درآمد", "سود", "زیان", "هزینه", "هزینه پنل", "مشتری برتر", "kpi", "dashboard", "sales", "expense"],
    help: { title: "داشبورد کسب‌وکار", text: "فروش، درآمد، هزینه‌ها و سود یا زیان براساس هزینه‌های ثبت‌شده، مقایسهٔ ماه‌ها و فرم هزینه‌های ماه جاری (پنل‌ها، سرورها، ترافیک اضافه، IP و سایر). هزینه‌ای که وارد نشده صفر حساب نمی‌شود و جدا نشان داده می‌شود." },
  },
  {
    path: "/reports", title: "گزارش‌ها و خروجی‌ها", icon: "report", group: "business", permissions: REPORT_PERMISSIONS, order: 6,
    keywords: ["گزارش", "اکسل", "csv", "xlsx", "خروجی", "export"],
    help: { title: "گزارش‌ها و خروجی‌ها", text: "هر گزارش فقط با دسترسی خودش دیده می‌شود. خروجی CSV/Excel دقیقاً همان فیلتر فعلی را دارد و در سوابق فعالیت‌ها ثبت می‌شود." },
  },
  {
    path: "/", title: "مرکز عملیات", icon: "home", group: "operations", permissions: [], order: 10,
    keywords: ["خانه", "داشبورد", "home", "mission"],
  },
  {
    path: "/workboard", title: "کارتابل", icon: "flow", group: "operations", permissions: WORKBOARD_PERMISSIONS, order: 12, host: "/",
    keywords: ["جریان کار", "flowboard", "صف"],
    help: { title: "کارتابل", text: "نمای فقط‌خواندنی مسیر واقعی سفارش، پرداخت و تحویل. هر تصمیم فقط در صفحهٔ اصلی همان مورد و با دسترسی خودش گرفته می‌شود." },
  },
  {
    path: "/pulse", title: "وضعیت سامانه و مشکلات", icon: "pulse", group: "operations", permissions: OVERVIEW_PERMISSIONS, order: 14, host: "/",
    keywords: ["pulse", "سلامت", "health"],
    help: { title: "وضعیت سامانه", text: "فقط نشانه‌هایی که سرور واقعاً بررسی می‌کند، با زمان آخرین مشاهده. داده‌ای که در دسترس نیست «نامشخص» نمایش داده می‌شود." },
  },
  {
    path: "/customers", title: "مشتریان", icon: "users", group: "customers", permissions: ["users.read"], order: 20,
    keywords: ["کاربران", "users", "customer"],
    help: { title: "مشتریان", text: "مشتریانی که ربات را شروع کرده‌اند. ادمین محدود فقط کاربران ارجاع‌شده به خودش را می‌بیند." },
  },
  { path: "/services", title: "سرویس‌ها", icon: "services", group: "customers", permissions: ["subscriptions.read"], order: 30, keywords: ["اشتراک", "subscription"] },
  {
    path: "/gifts", title: "سفارش‌های هدیه", icon: "orders", group: "commerce", permissions: ["gifts.read"], order: 32.5, host: "/orders", keywords: ["gift", "هدیه", "گیرنده"],
    help: { title: "سفارش‌های هدیه", text: "خریدهایی که برای کاربر دیگری هدیه شده‌اند: خریدار، گیرنده، وضعیت پرداخت، تحویل و بازپرداخت. فقط‌خواندنی است." },
  },
  {
    path: "/orders", title: "سفارش‌ها", icon: "orders", group: "commerce", permissions: ["orders.read", "gifts.read"], order: 32, keywords: ["order", "خرید", "تمدید"],
    help: { title: "سفارش‌ها", text: "سفارش‌های خرید و تمدید با قیمت ثبت‌شده، تلاش‌های پرداخت، تسویه و تحویل. فقط‌خواندنی است؛ تصمیم پرداخت در «بررسی پرداخت‌ها» گرفته می‌شود." },
  },
  {
    path: "/payments", title: "بررسی پرداخت‌ها", icon: "payments", group: "commerce", permissions: ["payment_review.read", "sms.read"], order: 34, keywords: ["رسید", "receipt", "review"],
    help: { title: "بررسی پرداخت‌ها", text: "رسیدها و پیامک‌هایی که خودکار تأیید نشده‌اند. هر مورد فقط یک‌بار و توسط یک ادمین تصمیم‌گیری می‌شود." },
  },
  {
    path: "/support", title: "صندوق پشتیبانی", icon: "inbox", group: "support", permissions: [SUPPORT_READ], order: 36,
    keywords: ["تیکت", "ticket", "پشتیبانی", "گفت‌وگو", "inbox"],
    help: { title: "صندوق پشتیبانی", text: "تیکت‌های واقعی مشتریان از ربات تلگرام. پاسخ، واگذاری، اولویت و بستن با دسترسی «مدیریت تیکت‌ها» انجام می‌شود و همه‌چیز در تاریخچهٔ تیکت ثبت می‌شود." },
  },
  {
    path: "/broadcasts", title: "ارسال همگانی", icon: "broadcast", group: "support", permissions: ["broadcasts.manage"], order: 37,
    keywords: ["broadcast", "پیام همگانی", "اطلاعیه"],
    help: { title: "ارسال همگانی", text: "پیام متنی برای همهٔ کاربران یا خریداران. ارسال به‌تدریج و با رعایت محدودیت تلگرام انجام می‌شود؛ «در صف» به معنی تحویل‌شده نیست." },
  },
  {
    path: "/notifications", title: "استودیوی اعلان‌ها", icon: "bell", group: "support", permissions: ["notification_settings.read"], order: 38,
    keywords: ["اعلان", "قالب پیام", "notification", "template", "هشدار", "آستانه"],
    help: { title: "استودیوی اعلان‌ها", text: "متن پیام‌های خودکار ربات و آستانه‌های هشدار مصرف و زمان. اعلان‌های اجباری قابل خاموش شدن نیستند." },
  },
  {
    path: "/support-settings", title: "تنظیمات پشتیبانی", icon: "settings", group: "support", permissions: ["support.manage"], order: 39,
    keywords: ["تنظیمات پشتیبانی", "دکمه پشتیبانی", "support settings"],
    help: { title: "تنظیمات پشتیبانی", text: "عنوان دکمه، پیام و نشانی تماس پشتیبانی که مشتری در ربات می‌بیند." },
  },
  { path: "/catalog", title: "پلن‌ها و قیمت", icon: "catalog", group: "catalog", permissions: ["catalog.read", "pricing.read"], order: 40, keywords: ["پلن", "plan", "product", "دسته"] },
  { path: "/inventory", title: "موجودی", icon: "inventory", group: "catalog", permissions: ["inventory.read"], order: 50, keywords: ["stock", "انبار"] },
  { path: "/providers", title: "سرویس‌دهنده", icon: "providers", group: "catalog", permissions: ["providers.read"], order: 60, keywords: ["pasarguard", "پنل", "provider"] },
  { path: "/test-offers", title: "پلن‌های تست", icon: "test", group: "catalog", permissions: ["trials.read"], order: 70, keywords: ["تست", "trial", "رایگان"] },
  { path: "/banks", title: "بانک‌ها و کارت‌ها", icon: "bank", group: "commerce", permissions: ["payments.manage"], order: 72, keywords: ["کارت", "شبا", "bank"] },
  { path: "/sms", title: "پیامک بانکی", icon: "sms", group: "commerce", permissions: ["sms.read"], order: 73, keywords: ["sms", "گوشی", "قالب"] },
  {
    path: "/unmatched-credits", title: "واریزهای بدون سفارش", icon: "payments", group: "commerce", permissions: ["sms.read"], order: 73.5, host: "/payments",
    keywords: ["واریز", "بدون سفارش", "unmatched", "deposit", "کیف پول"],
    help: { title: "واریزهای بدون سفارش", text: "واریزهای واقعی بانکی که هیچ سفارشی با همان مبلغ دقیق روی همان کارت ندارند. هیچ‌کدام خودکار به سفارش یا کیف پول وصل نمی‌شود؛ پس از بررسی حساب بانکی می‌توانید یک واریز را یک‌بار به کیف پول نقدی مشتری واریز کنید." },
  },
  { path: "/wallets", title: "کیف پول مشتریان", icon: "wallet", group: "commerce", permissions: ["wallet_admin.read", "wallet_settings.manage", "payments.manage"], order: 74, keywords: ["wallet", "موجودی", "شارژ"] },
  {
    path: "/wallet-activity", title: "شارژ و انتقال کیف پول", icon: "wallet", group: "commerce", permissions: ["wallet_admin.read"], order: 74.5, host: "/wallets",
    keywords: ["شارژ کیف پول", "انتقال", "transfer", "topup", "پاداش"],
    help: { title: "شارژ و انتقال کیف پول", text: "درخواست‌های شارژ مستقیم کیف پول و انتقال‌های قبلی بین کاربران (این امکان حذف شده است). تأیید شارژ فقط از «بررسی پرداخت‌ها» انجام می‌شود." },
  },
  {
    path: "/wallet-settings", title: "تنظیمات کیف پول", icon: "settings", group: "commerce", permissions: ["wallet_settings.manage", "payments.manage"], order: 79.05, host: "/wallets",
    keywords: ["شارژ", "پاداش", "حداقل", "تأیید پیش از پرداخت", "bonus"],
    help: { title: "تنظیمات کیف پول", text: "شارژ مستقیم، پاداش پلکانی شارژ و مکث مطالعه پیش از پرداخت. همهٔ ویژگی‌های کیف پول به‌طور پیش‌فرض خاموش‌اند." },
  },
  {
    path: "/finance", title: "امور مالی", icon: "finance", group: "commerce", permissions: ["payment_review.read", "wallet_admin.read"], order: 75, keywords: ["دفتر کل", "journal", "سند"],
    help: { title: "امور مالی", text: "پرداخت‌های تأییدشده و اسناد دفتر کل به‌صورت فقط‌خواندنی. گزارش و خروجی فایل در «گزارش‌ها و خروجی‌ها» است." },
  },
  { path: "/refunds", title: "بازپرداخت‌ها", icon: "refund", group: "commerce", permissions: ["refunds.read"], order: 76, keywords: ["refund", "استرداد"] },
  { path: "/promotions", title: "تخفیف‌ها و اعتبار هدیه", icon: "discount", group: "commerce", permissions: ["discounts.read", "promotional.read"], order: 77, keywords: ["کد تخفیف", "discount", "هدیه"] },
  { path: "/referrals", title: "معرفی و پورسانت", icon: "referral", group: "commerce", permissions: ["referral.read"], order: 78, keywords: ["referral", "زیرمجموعه"] },
  {
    path: "/resellers", title: "نمایندگان", icon: "reseller", group: "commerce", permissions: ["resellers.read"], order: 78.5, keywords: ["reseller", "قیمت ویژه", "همکار"],
    help: { title: "نمایندگان", text: "مشتریان عادی ربات که مدیریت برایشان قیمت ویژهٔ هر پلن را فعال کرده است. نماینده دسترسی ادمین ندارد و کد تخفیف روی قیمت ویژه اعمال نمی‌شود." },
  },
  {
    path: "/finance-settings", title: "تنظیمات مالی", icon: "settings", group: "commerce", order: 79,
    permissions: ["payments.manage", "refunds.read", "referral.read", "sms.read"], keywords: ["تنظیمات", "settings", "سیاست"],
    help: { title: "تنظیمات مالی", text: "فقط تنظیماتی که سرور واقعاً ذخیره و اجرا می‌کند. هر ذخیره نسخهٔ جدیدی می‌سازد و سفارش‌ها و پرداخت‌های قبلی با نسخهٔ خودشان باقی می‌مانند." },
  },
  {
    path: "/settings", title: "تنظیمات سامانه", icon: "settings", group: "settings", permissions: SETTINGS_PERMISSIONS, order: 79.1,
    keywords: ["تنظیمات", "settings", "پیکربندی"],
    help: { title: "تنظیمات سامانه", text: "فهرست همهٔ تنظیمات واقعی که سرور ذخیره و اجرا می‌کند، فقط آن‌هایی که دسترسی‌شان را دارید." },
  },
  {
    path: "/bot-settings", title: "تنظیمات ربات", icon: "power", group: "settings", permissions: ["maintenance.manage", "auto_renew.read", "subscriptions.read", "notification_settings.read"], order: 79.2,
    keywords: ["نگهداری", "خاموش", "maintenance", "تمدید خودکار", "اعتبار سرویس"],
    help: { title: "تنظیمات ربات", text: "حالت نگهداری ربات کاربران، تمدید خودکار و قواعد شروع اعتبار سرویس." },
  },
  {
    path: "/channels", title: "کانال‌های اجباری", icon: "channel", group: "settings", permissions: ["channels.manage"], order: 79.3, host: "/content",
    keywords: ["کانال", "عضویت", "channel", "join"],
    help: { title: "کانال‌های اجباری", text: "کانال‌هایی که کاربر قبل از استفاده از ربات باید عضوشان باشد. عضویت همیشه در سرور با تلگرام بررسی می‌شود؛ دکمهٔ «عضو شدم» مدرک نیست." },
  },
  {
    path: "/guides", title: "راهنمای اتصال", icon: "guide", group: "settings", permissions: ["guides.manage"], order: 79.4, host: "/content",
    keywords: ["آموزش", "دانلود برنامه", "v2rayng", "happ", "streisand", "netmod", "guide"],
    help: { title: "راهنمای اتصال", text: "برنامهٔ پیشنهادی، جایگزین‌ها، لینک دانلود و راهنمای هر سیستم‌عامل که در «آموزش اتصال» ربات نمایش داده می‌شود." },
  },
  {
    path: "/content", title: "محتوا و ظاهر ربات", icon: "palette", group: "settings", permissions: ["content.manage", "channels.manage", "guides.manage", "branding.manage", "bot_appearance.manage"], order: 79.5,
    keywords: ["متن", "بنر", "قوانین", "حریم خصوصی", "خوش آمد", "content", "banner"],
    help: { title: "متن‌ها و بنرهای ربات", text: "متن‌های قابل‌ویرایش ربات و تصویر بنر بعضی صفحه‌ها. متن به‌صورت ساده نمایش داده می‌شود؛ فقط {{emoji:نام}} و {{brand}} مجاز است." },
  },
  {
    path: "/branding", title: "برند فروشگاه", icon: "spark", group: "settings", permissions: ["branding.manage"], order: 79.45, host: "/content",
    keywords: ["برند", "نام تجاری", "لوگو", "پروفایل ربات", "brand", "telegram profile", "setMyName"],
    help: { title: "برند فروشگاه", text: "نام تجاری همین نصب در ربات، تصویر خانه، پنل و پرداخت؛ و اعمال جداگانهٔ نام روی پروفایل تلگرام با تأیید مالک." },
  },
  {
    path: "/emoji", title: "ایموجی‌های ربات", icon: "spark", group: "settings", permissions: ["bot_appearance.manage"], order: 79.6, host: "/content",
    keywords: ["ایموجی", "پرمیوم", "emoji", "premium"],
    help: { title: "ایموجی‌های ربات", text: "روشن/خاموش ایموجی پرمیوم و محل استفادهٔ هر ایموجی. شناسهٔ ایموجی پرمیوم فقط از ویرایشگر داخل ربات تلگرام گرفته می‌شود." },
  },
  {
    path: "/bank-icons", title: "آیکون بانک‌ها", icon: "image", group: "settings", permissions: ["payments.manage"], order: 79.7, host: "/banks",
    keywords: ["لوگو بانک", "آیکون", "bank icon"],
    help: { title: "آیکون بانک‌ها", text: "تصویر واقعی و مجاز هر بانک را بارگذاری و به بانک وصل کنید. هیچ لوگویی به‌صورت پیش‌فرض ساخته نمی‌شود." },
  },
  {
    path: "/backups", title: "پشتیبان‌گیری و بازیابی", icon: "backup", group: "system", permissions: ["backups.read"], order: 79.8,
    keywords: ["بکاپ", "backup", "restore", "بازیابی", "zip"],
    help: { title: "پشتیبان‌گیری و بازیابی", text: "پشتیبان زمان‌بندی‌شده و دستی از پایگاه‌داده و فایل‌های خصوصی. بازیابی فقط با روال کنترل‌شدهٔ اپراتور و پس از پشتیبان اضطراری انجام می‌شود." },
  },
  { path: "/admins", title: "ادمین‌ها", icon: "admins", group: "system", permissions: ["admins.read"], order: 80, keywords: ["admin", "مدیر"] },
  { path: "/roles", title: "نقش‌ها", icon: "roles", group: "system", permissions: ["roles.read"], order: 85, keywords: ["role", "دسترسی", "permission"] },
  {
    path: "/audit", title: "سوابق فعالیت‌ها", icon: "audit", group: "system", permissions: ["audit.read"], order: 95, keywords: ["audit", "گزارش", "تاریخچه"],
    help: { title: "سوابق فعالیت‌ها", text: "فهرست فقط‌خواندنی اقدامات ثبت‌شدهٔ مدیران و سیستم؛ جدیدترین‌ها اول نمایش داده می‌شوند." },
  },
  { path: "/profile", title: "حساب من", icon: "user", group: "system", permissions: [], order: 99, keywords: ["profile", "خروج", "نشست"] },
];

export function canAccess(route: AdminRoute, granted: readonly string[]): boolean {
  return route.permissions.length === 0 || route.permissions.some((code) => granted.includes(code));
}

// Nested pages that only create something need the manage permission, not just the section's read
// permission: a deep link must not show a form whose submit can only be refused.
const ACTION_PAGES: Readonly<Record<string, readonly string[]>> = {
  "/admins/new": ["admins.manage"],
  "/roles/new": ["roles.manage"],
  "/services/new": ["subscriptions.manage"],
};

export function canOpen(pathname: string, granted: readonly string[]): boolean {
  const route = routeFor(pathname);
  if (route && !canAccess(route, granted)) return false;
  const extra = ACTION_PAGES[pathname];
  return !extra || extra.some((code) => granted.includes(code));
}

export function visibleRoutes(granted: readonly string[]): AdminRoute[] {
  return ADMIN_ROUTES.filter((route) => !route.host && canAccess(route, granted)).sort((a, b) => a.order - b.order);
}

export interface WorkspaceGroup extends Workspace {
  routes: AdminRoute[];
}

// Workspaces with at least one visible route, each with its visible routes in order.
export function workspaces(granted: readonly string[]): WorkspaceGroup[] {
  const visible = visibleRoutes(granted);
  return WORKSPACES.map((space) => ({ ...space, routes: visible.filter((route) => route.group === space.key) }))
    .filter((space) => space.routes.length > 0);
}

// Mobile bottom bar: خانه and (when payment review is readable) پرداخت‌ها; search and «بیشتر» are
// buttons rendered by the shell.
export function mobileTabs(granted: readonly string[]): AdminRoute[] {
  return visibleRoutes(granted).filter((route) => route.path === "/" || route.path === "/payments");
}

// Whether this admin may open a section that lives on another page.
export function canOpenSection(path: string, granted: readonly string[]): boolean {
  const route = ADMIN_ROUTES.find((item) => item.path === path);
  return route !== undefined && canAccess(route, granted);
}

// Exact match, or the owning section for nested pages such as /customers/<id>.
export function routeFor(pathname: string): AdminRoute | undefined {
  const exact = ADMIN_ROUTES.find((route) => route.path === pathname);
  if (exact) return exact;
  return ADMIN_ROUTES.filter((route) => route.path !== "/" && pathname.startsWith(`${route.path}/`))
    .sort((a, b) => b.path.length - a.path.length)[0];
}

export function workspaceFor(pathname: string): Workspace | undefined {
  const route = routeFor(pathname);
  return route ? WORKSPACES.find((space) => space.key === route.group) : undefined;
}

// A nested page (detail/new) has a parent list to return to.
export function parentPath(pathname: string): string | null {
  const route = routeFor(pathname);
  if (!route || route.path === pathname) return null;
  return route.path;
}

// The one Back rule shared by the topbar, in-page Back links, browser/Android Back and Telegram's
// BackButton: close the top layer, else return to the previous Admin entry, else (a page opened
// directly) replace it with its parent list, or Home for a top-level section. Never pushes, so
// Back cannot loop. Home itself is the root: no Back there.
export type BackStep = { kind: "history" } | { kind: "replace"; href: string } | { kind: "none" };

export function backTarget(pathname: string): string | null {
  if (pathname === "/") return null;
  return parentPath(pathname) ?? "/";
}

export function backStep(openLayers: number, historyIndex: number, pathname: string, fallback?: string): BackStep {
  if (openLayers > 0 || historyIndex > 0) return { kind: "history" };
  const target = fallback ?? backTarget(pathname);
  return target && target !== pathname ? { kind: "replace", href: target } : { kind: "none" };
}

export function holds(granted: readonly string[], code: string): boolean {
  return granted.includes(code);
}

// A route is active for its own subtree (e.g. /services/new highlights «سرویس‌ها»).
export function isActive(route: AdminRoute, pathname: string): boolean {
  return routeFor(pathname)?.path === route.path;
}
