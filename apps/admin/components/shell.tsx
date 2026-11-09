"use client";

// Flex OS console shell (Issue #89, Stage 6B «Signal»). Desktop: a workspace rail and a
// context panel that lists only the selected workspace's pages, with the page on a quiet stage.
// Phones: a compact header and a floating graphite dock (خانه، کارتابل، جست‌وجو، منو) with a
// full workspace navigator. Routes, permissions, Back rules and Spotlight are unchanged.

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useMemo, useState, type ReactNode } from "react";

import { actionItems } from "../lib/operations";
import { backTarget, canOpen, isActive, mobileTabs, parentPath, routeFor, workspaceFor, workspaces, type AdminRoute, type WorkspaceKey } from "../lib/routes";
import { BrandMark } from "./brand-mark";
import { BackButton, Sheet, useLayers } from "./layers";
import { OverviewProvider, useOverview } from "./overview";
import { useAdmin } from "./session";
import { Spotlight } from "./spotlight";
import { ThemeSwitcher, useTheme } from "./theme";
import { Icon, Kbd, StateCard, STATES } from "./ui";

// Short rail labels; the full workspace titles head the context panel and the navigator.
const SHORT: Record<WorkspaceKey, string> = {
  business: "گزارش", operations: "عملیات", customers: "مشتریان", commerce: "مالی",
  support: "پشتیبانی", catalog: "پلن‌ها", settings: "تنظیمات", system: "سیستم",
};

const n = (value: number) => value.toLocaleString("fa-IR-u-nu-latn");

function useIsMac(): boolean {
  const [mac, setMac] = useState(false);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- shortcut label only
    setMac(/Mac|iPhone|iPad/.test(navigator.platform));
  }, []);
  return mac;
}

// Pending items that need a person: drives the کارتابل count (presentation only).
function useWaiting(): number {
  const { data } = useOverview();
  return actionItems(data).reduce((total, item) => total + (item.urgency === "clear" ? 0 : item.count), 0);
}

function Count({ value, label }: { value: number; label: string }) {
  if (!value) return null;
  return (
    <span className="ncount" aria-label={`${n(value)} ${label}`}>
      {value > 99 ? "99+" : n(value)}
    </span>
  );
}

function Frame({ children }: { children: ReactNode }) {
  const { profile, logout } = useAdmin();
  const brand = profile.brand || "FlexVPN";
  const pathname = usePathname();
  const [more, setMore] = useState(false);
  const [search, setSearch] = useState(false);
  const [appearance, setAppearance] = useState(false);
  const { theme } = useTheme();
  const mac = useIsMac();
  const waiting = useWaiting();
  const granted = profile.permissions;
  const current = routeFor(pathname);
  const allowed = canOpen(pathname, granted);
  const groups = useMemo(() => workspaces(granted), [granted]);
  const tabs = mobileTabs(granted);
  const space = workspaceFor(pathname);
  const parent = parentPath(pathname);
  const parentRoute = parent ? routeFor(parent) : undefined;
  const name = profile.username ? `@${profile.username}` : "مدیر";
  const { panels } = useLayers();
  // Back on every page except Home (and while an in-page editor is open, which Back closes first).
  const fallback = backTarget(pathname);
  const backLabel = panels > 0 ? "بازگشت" : `بازگشت به ${parent ? (parentRoute?.title ?? "فهرست") : "خانه"}`;
  const showBack = fallback !== null || panels > 0;
  // The context panel follows the current page; a rail click previews another workspace until
  // the route changes.
  const [pick, setPick] = useState<{ path: string; key: WorkspaceKey } | null>(null);
  const shownKey = pick && pick.path === pathname ? pick.key : (space?.key ?? groups[0]?.key);
  const shown = groups.find((group) => group.key === shownKey) ?? groups[0];
  const home = !current || current.path === "/";
  const workboard = tabs.find((route) => route.path === "/workboard");

  // Desktop: Ctrl/Cmd+K, or "/" outside text fields, opens Spotlight.
  useEffect(() => {
    const key = (event: KeyboardEvent) => {
      const typing = (event.target as HTMLElement | null)?.closest?.("input, textarea, select, [contenteditable='true']");
      if ((event.key === "k" || event.key === "K") && (event.metaKey || event.ctrlKey)) {
        event.preventDefault();
        setSearch(true);
      } else if (event.key === "/" && !typing && !event.metaKey && !event.ctrlKey) {
        event.preventDefault();
        setSearch(true);
      }
    };
    document.addEventListener("keydown", key);
    return () => document.removeEventListener("keydown", key);
  }, []);

  return (
    <div className="console">
      <a href="#main" className="visually-hidden">پرش به محتوا</a>

      <aside className="rail" aria-label="فضاهای کاری">
        <Link href="/" className="rail-mark" aria-label={`${brand} — خانه`}>
          <BrandMark />
        </Link>
        <div className="rail-spaces">
          {groups.map((group) => {
            const here = space?.key === group.key;
            return (
              <button
                key={group.key}
                type="button"
                className="rail-item"
                aria-pressed={shown?.key === group.key}
                aria-current={here ? "true" : undefined}
                aria-controls="navpanel"
                title={group.title}
                onClick={() => setPick({ path: pathname, key: group.key })}
              >
                <span className="rail-icon"><Icon name={group.icon} size={20} /></span>
                <span className="rail-label">{SHORT[group.key]}</span>
                {group.key === "operations" && waiting ? <span className="rail-dot" aria-hidden="true" /> : null}
              </button>
            );
          })}
        </div>
        <div className="rail-foot">
          <button type="button" className="rail-tool" aria-label="ظاهر برنامه" title="ظاهر برنامه" aria-haspopup="dialog" onClick={() => setAppearance(true)}>
            <Icon name={theme === "dark" ? "moon" : "sun"} size={20} />
          </button>
          <button type="button" className="rail-tool" aria-label="خروج" title="خروج" onClick={() => void logout()}>
            <Icon name="logout" size={20} />
          </button>
        </div>
      </aside>

      <nav className="navpanel" id="navpanel" aria-label="ناوبری اصلی">
        <div className="navpanel-brand">
          <strong>{brand}</strong>
          <span>مدیریت</span>
        </div>
        <button type="button" className="cmdk" onClick={() => setSearch(true)} aria-haspopup="dialog">
          <Icon name="search" size={17} />
          <span>جست‌وجو یا فرمان</span>
          <Kbd>{mac ? "⌘K" : "Ctrl K"}</Kbd>
        </button>
        {shown ? (
          <div className="navpanel-group" role="group" aria-labelledby="navpanel-title">
            <h2 id="navpanel-title">{shown.title}</h2>
            <ul>
              {shown.routes.map((route) => (
                <li key={route.path}>
                  <Link href={route.path} className="navlink" aria-current={isActive(route, pathname) ? "page" : undefined}>
                    <span>{route.path === "/" ? "خانه" : route.title}</span>
                    {route.path === "/workboard" ? <Count value={waiting} label="مورد در انتظار" /> : null}
                  </Link>
                </li>
              ))}
            </ul>
          </div>
        ) : null}
        <div className="navpanel-who">
          <span className="who-avatar" aria-hidden="true">{(profile.username ?? "م").slice(0, 1).toUpperCase()}</span>
          <span className="who-text">
            <bdi dir="ltr">{name}</bdi>
            <small>{profile.is_owner ? "مالک" : "ادمین"}</small>
          </span>
        </div>
      </nav>

      <header className="mhead">
        {showBack ? (
          <BackButton fallback={fallback ?? undefined} label={backLabel} className="mhead-btn" />
        ) : (
          <Link href="/" className="mhead-mark" aria-label="خانه"><BrandMark /></Link>
        )}
        <span className="mhead-title">
          <strong>{home ? brand : current.title}</strong>
          {!home && space ? <small>{parent ? `${space.title} · جزئیات` : space.title}</small> : <small>مدیریت</small>}
        </span>
        <button type="button" className="mhead-btn" aria-label="جست‌وجو" aria-haspopup="dialog" onClick={() => setSearch(true)}>
          <Icon name="search" size={20} />
        </button>
      </header>

      <main id="main" className="stage" tabIndex={-1}>
        {!home ? (
          <nav className="crumbs" aria-label="مسیر صفحه">
            {showBack ? <BackButton fallback={fallback ?? undefined} label={backLabel} className="crumbs-back" /> : null}
            {space ? <span>{space.title}</span> : null}
            {parent ? (
              <>
                <span className="crumbs-sep" aria-hidden="true">/</span>
                <Link href={parent}>{parentRoute?.title}</Link>
                <span className="crumbs-sep" aria-hidden="true">/</span>
                <span aria-current="page">جزئیات</span>
              </>
            ) : space?.title !== current.title ? (
              <>
                <span className="crumbs-sep" aria-hidden="true">/</span>
                <span aria-current="page">{current.title}</span>
              </>
            ) : null}
          </nav>
        ) : null}
        {allowed ? children : <StateCard {...STATES.forbidden} />}
      </main>

      <nav className="dock" aria-label="ناوبری موبایل">
        <Link href="/" className="dock-item" aria-current={pathname === "/" ? "page" : undefined}>
          <Icon name="home" size={21} />
          <span>خانه</span>
        </Link>
        {workboard ? (
          <Link href="/workboard" className="dock-item" aria-current={isActive(workboard, pathname) ? "page" : undefined}>
            <Icon name={workboard.icon} size={21} />
            <span>کارتابل</span>
            <Count value={waiting} label="مورد در انتظار" />
          </Link>
        ) : null}
        <button type="button" className="dock-item" aria-haspopup="dialog" onClick={() => setSearch(true)}>
          <Icon name="search" size={21} />
          <span>جست‌وجو</span>
        </button>
        <button
          type="button"
          className="dock-item"
          aria-haspopup="dialog"
          aria-expanded={more}
          aria-current={!more && pathname !== "/" && !(workboard && isActive(workboard, pathname)) ? "page" : undefined}
          onClick={() => setMore(true)}
        >
          <Icon name="menu" size={21} />
          <span>منو</span>
        </button>
      </nav>

      <Sheet open={more} title="همهٔ بخش‌ها" onClose={() => setMore(false)}>
        <Navigator onNavigate={() => setMore(false)} />
      </Sheet>
      <Spotlight open={search} onClose={() => setSearch(false)} />
      <Sheet open={appearance} title="ظاهر برنامه" onClose={() => setAppearance(false)}>
        <ThemeSwitcher />
      </Sheet>
    </div>
  );
}

// Phone navigator: every workspace as an index of its pages.
function Navigator({ onNavigate }: { onNavigate: () => void }) {
  const { profile, logout } = useAdmin();
  const pathname = usePathname();
  const groups = workspaces(profile.permissions);
  // Close the sheet once a link has changed the route.
  const [start] = useState(pathname);
  useEffect(() => {
    if (pathname !== start) onNavigate();
  }, [pathname, start, onNavigate]);
  const link = (route: AdminRoute) => (
    // replace: the sheet's own history entry becomes the destination, so Back returns to the
    // page the sheet was opened from.
    <Link
      key={route.path}
      href={route.path}
      replace
      className="navigator-link"
      aria-current={isActive(route, pathname) ? "page" : undefined}
      onClick={(event) => {
        if (route.path === pathname) {
          event.preventDefault();
          onNavigate();
        }
      }}
    >
      <Icon name={route.icon} size={18} />
      <span>{route.path === "/" ? "خانه" : route.title}</span>
    </Link>
  );
  return (
    <div className="navigator">
      {groups.map((group) => (
        <section key={group.key} aria-labelledby={`nav-${group.key}`}>
          <h3 id={`nav-${group.key}`}>
            {group.title}
            <span className="fig">{n(group.routes.length)}</span>
          </h3>
          <div className="navigator-grid">{group.routes.map(link)}</div>
        </section>
      ))}
      <ThemeSwitcher />
      <div className="navigator-foot">
        <span className="who-text">
          <bdi dir="ltr">{profile.username ? `@${profile.username}` : "مدیر"}</bdi>
          <small>{profile.is_owner ? "مالک" : "ادمین"}</small>
        </span>
        <button type="button" className="btn ghost" onClick={() => void logout()}>
          <Icon name="logout" size={18} />
          خروج
        </button>
      </div>
    </div>
  );
}

export function Shell({ children }: { children: ReactNode }) {
  return (
    <OverviewProvider>
      <Frame>{children}</Frame>
    </OverviewProvider>
  );
}
