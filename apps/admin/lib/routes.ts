// Single registry of implemented admin routes. Presentation metadata only: every backend
// endpoint authorizes independently, and permissions come from the server per session.

export type IconKey =
  | "home" | "audit" | "user" | "users" | "services" | "catalog" | "inventory"
  | "providers" | "test" | "admins" | "roles" | "menu" | "orders" | "payments" | "bank" | "sms"
  | "wallet" | "finance" | "refund" | "discount" | "referral" | "reseller" | "settings";

export interface AdminRoute {
  path: string;
  title: string;
  icon: IconKey;
  // Any-of; empty means any authenticated admin.
  permissions: readonly string[];
  order: number;
  // Primary routes live in the mobile bottom bar; everything else is in the drawer.
  primary?: boolean;
  help?: { title: string; text: string };
}

export const ADMIN_ROUTES: readonly AdminRoute[] = [
  { path: "/", title: "داشبورد", icon: "home", permissions: [], order: 10, primary: true },
  {
    path: "/customers", title: "کاربران", icon: "users", permissions: ["users.read"], order: 20, primary: true,
    help: { title: "کاربران", text: "مشتریانی که ربات را شروع کرده‌اند. ادمین محدود فقط کاربران ارجاع‌شده به خودش را می‌بیند." },
  },
  { path: "/services", title: "سرویس‌ها", icon: "services", permissions: ["subscriptions.read"], order: 30, primary: true },
  {
    path: "/orders", title: "سفارش‌ها", icon: "orders", permissions: ["orders.read"], order: 32,
    help: { title: "سفارش‌ها", text: "سفارش‌های خرید و تمدید با قیمت ثبت‌شده، تلاش‌های پرداخت، تسویه و تحویل. فقط‌خواندنی است؛ تصمیم پرداخت در «بررسی پرداخت‌ها» گرفته می‌شود." },
  },
  {
    path: "/payments", title: "بررسی پرداخت‌ها", icon: "payments", permissions: ["payment_review.read"], order: 34,
    help: { title: "بررسی پرداخت‌ها", text: "رسیدها و پیامک‌هایی که تطبیق خودکار نشده‌اند. هر مورد فقط یک‌بار و توسط یک ادمین تصمیم‌گیری می‌شود." },
  },
  { path: "/catalog", title: "پلن‌ها و قیمت", icon: "catalog", permissions: ["catalog.read", "pricing.read"], order: 40 },
  { path: "/inventory", title: "موجودی", icon: "inventory", permissions: ["inventory.read"], order: 50 },
  { path: "/providers", title: "سرویس‌دهنده", icon: "providers", permissions: ["providers.read"], order: 60 },
  { path: "/test-offers", title: "پلن‌های تست", icon: "test", permissions: ["trials.read"], order: 70 },
  { path: "/banks", title: "بانک‌ها و کارت‌ها", icon: "bank", permissions: ["payments.manage"], order: 72 },
  { path: "/sms", title: "پیامک بانکی", icon: "sms", permissions: ["sms.read"], order: 73 },
  { path: "/wallets", title: "کیف پول کاربران", icon: "wallet", permissions: ["wallet_admin.read"], order: 74 },
  {
    path: "/finance", title: "امور مالی", icon: "finance", permissions: ["payment_review.read", "wallet_admin.read"], order: 75,
    help: { title: "امور مالی", text: "پرداخت‌های تأییدشده و اسناد دفتر کل به‌صورت فقط‌خواندنی. گزارش سود و خروجی فایل در فاز بعد اضافه می‌شود." },
  },
  { path: "/refunds", title: "بازپرداخت‌ها", icon: "refund", permissions: ["refunds.read"], order: 76 },
  { path: "/promotions", title: "تخفیف‌ها و اعتبار هدیه", icon: "discount", permissions: ["discounts.read", "promotional.read"], order: 77 },
  { path: "/referrals", title: "معرفی و پورسانت", icon: "referral", permissions: ["referral.read"], order: 78 },
  {
    path: "/resellers", title: "نمایندگان", icon: "reseller", permissions: ["resellers.read"], order: 78.5,
    help: { title: "نمایندگان", text: "مشتریان عادی ربات که مدیریت برایشان قیمت ویژهٔ هر پلن را فعال کرده است. نماینده دسترسی ادمین ندارد و کد تخفیف روی قیمت ویژه اعمال نمی‌شود." },
  },
  {
    path: "/finance-settings", title: "تنظیمات مالی", icon: "settings", order: 79,
    permissions: ["payments.manage", "refunds.read", "referral.read", "sms.read"],
    help: { title: "تنظیمات مالی", text: "فقط تنظیماتی که سرور واقعاً ذخیره و اجرا می‌کند. هر ذخیره نسخهٔ جدیدی می‌سازد و سفارش‌ها و پرداخت‌های قبلی با نسخهٔ خودشان باقی می‌مانند." },
  },
  { path: "/admins", title: "ادمین‌ها", icon: "admins", permissions: ["admins.read"], order: 80 },
  { path: "/roles", title: "نقش‌ها", icon: "roles", permissions: ["roles.read"], order: 85 },
  {
    path: "/audit", title: "لاگ فعالیت‌ها", icon: "audit", permissions: ["audit.read"], order: 95,
    help: {
      title: "لاگ فعالیت‌ها",
      text: "فهرست فقط‌خواندنی اقدامات ثبت‌شدهٔ مدیران و سیستم؛ جدیدترین‌ها اول نمایش داده می‌شوند.",
    },
  },
  { path: "/profile", title: "حساب من", icon: "user", permissions: [], order: 99, primary: true },
];

export function canAccess(route: AdminRoute, granted: readonly string[]): boolean {
  return route.permissions.length === 0 || route.permissions.some((code) => granted.includes(code));
}

export function visibleRoutes(granted: readonly string[]): AdminRoute[] {
  return ADMIN_ROUTES.filter((route) => canAccess(route, granted)).sort((a, b) => a.order - b.order);
}

export function primaryRoutes(granted: readonly string[]): AdminRoute[] {
  return visibleRoutes(granted).filter((route) => route.primary);
}

export function drawerRoutes(granted: readonly string[]): AdminRoute[] {
  return visibleRoutes(granted).filter((route) => !route.primary);
}

// Exact match, or the owning section for nested pages such as /customers/<id>.
export function routeFor(pathname: string): AdminRoute | undefined {
  const exact = ADMIN_ROUTES.find((route) => route.path === pathname);
  if (exact) return exact;
  return ADMIN_ROUTES.filter((route) => route.path !== "/" && pathname.startsWith(`${route.path}/`))
    .sort((a, b) => b.path.length - a.path.length)[0];
}

export function holds(granted: readonly string[], code: string): boolean {
  return granted.includes(code);
}

// A route is active for its own subtree (e.g. /services/new highlights «سرویس‌ها»).
export function isActive(route: AdminRoute, pathname: string): boolean {
  return routeFor(pathname)?.path === route.path;
}
