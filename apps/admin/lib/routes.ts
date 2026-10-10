// Single registry of implemented admin routes. Presentation metadata only: every backend
// endpoint authorizes independently, and permissions come from the server per session.

export type IconKey = "home" | "audit" | "user";

export interface AdminRoute {
  path: string;
  title: string;
  icon: IconKey;
  // Any-of; empty means any authenticated admin.
  permissions: readonly string[];
  order: number;
  help?: { title: string; text: string };
}

export const ADMIN_ROUTES: readonly AdminRoute[] = [
  { path: "/", title: "داشبورد", icon: "home", permissions: [], order: 10 },
  {
    path: "/audit",
    title: "لاگ فعالیت‌ها",
    icon: "audit",
    permissions: ["audit.read"],
    order: 20,
    help: {
      title: "لاگ فعالیت‌ها",
      text: "فهرست فقط‌خواندنی اقدامات ثبت‌شده مدیران و سیستم؛ جدیدترین‌ها اول نمایش داده می‌شوند.",
    },
  },
  { path: "/profile", title: "حساب من", icon: "user", permissions: [], order: 90 },
];

export function canAccess(route: AdminRoute, granted: readonly string[]): boolean {
  return route.permissions.length === 0 || route.permissions.some((code) => granted.includes(code));
}

export function visibleRoutes(granted: readonly string[]): AdminRoute[] {
  return ADMIN_ROUTES.filter((route) => canAccess(route, granted)).sort((a, b) => a.order - b.order);
}

export function routeFor(pathname: string): AdminRoute | undefined {
  return ADMIN_ROUTES.find((route) => route.path === pathname);
}
