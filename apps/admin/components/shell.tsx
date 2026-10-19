"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useMemo, useState, type ReactNode } from "react";

import { actionItems } from "../lib/operations";
import { backTarget, canOpen, isActive, mobileTabs, parentPath, routeFor, workspaceFor, workspaces, type AdminRoute } from "../lib/routes";
import { BackButton, Sheet, useLayers } from "./layers";
import { OverviewProvider, useOverview } from "./overview";
import { useAdmin } from "./session";
import { Spotlight } from "./spotlight";
import { ThemeSwitcher, useTheme } from "./theme";
import { Icon, Kbd, StateCard, STATES } from "./ui";

function useIsMac(): boolean {
  const [mac, setMac] = useState(false);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- shortcut label only
    setMac(/Mac|iPhone|iPad/.test(navigator.platform));
  }, []);
  return mac;
}

// Pending items that need a person: drives the کارتابل badge (presentation only).
function useWaiting(): number {
  const { data } = useOverview();
  return actionItems(data).reduce((total, item) => total + (item.urgency === "clear" ? 0 : item.count), 0);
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
  const moreActive = !tabs.some((route) => isActive(route, pathname));
  const { panels } = useLayers();
  // Back on every page except Home (and while an in-page editor is open, which Back closes first).
  // Without earlier Admin history it goes to the parent list, or Home for a top-level section.
  const fallback = backTarget(pathname);
  const backLabel = panels > 0 ? "بازگشت" : `بازگشت به ${parent ? (parentRoute?.title ?? "فهرست") : "خانه"}`;
  const showBack = fallback !== null || panels > 0;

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

  const link = (route: AdminRoute, badge?: number) => (
    <Link key={route.path} href={route.path} className="nav-link" aria-current={isActive(route, pathname) ? "page" : undefined}>
      <Icon name={route.icon} />
      <span>{route.path === "/" ? "خانه" : route.title}</span>
      {badge ? (
        <span className="nav-count" aria-label={`${badge.toLocaleString("fa-IR")} مورد در انتظار`}>
          {badge > 99 ? "۹۹+" : badge.toLocaleString("fa-IR")}
        </span>
      ) : null}
    </Link>
  );

  return (
    <div className="shell">
      <a href="#main" className="visually-hidden">پرش به محتوا</a>
      <header className="topbar">
        {showBack ? (
          <BackButton fallback={fallback ?? undefined} label={backLabel} className="icon-button mobile-only" />
        ) : (
          <span className="brand mobile-only" aria-hidden="true">
            <span className="brand-mark"><Icon name="spark" size={18} /></span>
          </span>
        )}
        <span className="topbar-title">
          <strong>{!current || current.path === "/" ? brand : current.title}</strong>
          <span>{!current || current.path === "/" ? "مرکز عملیات" : parent ? "جزئیات" : (space?.title ?? `مدیریت ${brand}`)}</span>
        </span>
        <Link href="/" className="brand desktop-only">
          <span className="brand-mark"><Icon name="spark" size={18} /></span>
          <span>{brand} <small>مدیریت</small></span>
        </Link>
        <span className="topbar-spacer desktop-only" />
        <button type="button" className="search-trigger" onClick={() => setSearch(true)} aria-haspopup="dialog">
          <Icon name="search" size={18} />
          <span>جست‌وجو و فرمان…</span>
          <Kbd>{mac ? "⌘ K" : "Ctrl K"}</Kbd>
        </button>
        <span className="topbar-spacer desktop-only" />
        <span className="who desktop-only" title={name}>
          <span className="role-chip">{profile.is_owner ? "مالک" : "ادمین"}</span>
          <span dir="ltr">{name}</span>
        </span>
        <button type="button" className="icon-button desktop-only" aria-label="ظاهر برنامه" title="ظاهر برنامه" aria-haspopup="dialog" onClick={() => setAppearance(true)}>
          <Icon name={theme === "dark" ? "moon" : "sun"} />
        </button>
        <button type="button" className="icon-button desktop-only" aria-label="خروج" title="خروج" onClick={() => void logout()}>
          <Icon name="logout" />
        </button>
      </header>
      <nav className="sidebar" aria-label="ناوبری اصلی">
        {groups.map((group) => (
          <div key={group.key} className="sidebar-group" role="group" aria-labelledby={`ws-${group.key}`}>
            <h2 id={`ws-${group.key}`}>{group.title}</h2>
            {group.routes.map((route) => link(route, route.path === "/workboard" ? waiting : undefined))}
          </div>
        ))}
      </nav>
      <main id="main" className="content" tabIndex={-1}>
        {current && current.path !== "/" ? (
          <nav className="page-context" aria-label="مسیر صفحه">
            {showBack ? <BackButton fallback={fallback ?? undefined} label={backLabel} className="context-back" /> : null}
            {space && space.title !== current.title ? (
              <>
                <span>{space.title}</span>
                <Icon name="chevron" size={14} />
              </>
            ) : null}
            {parent ? <Link href={parent}>{parentRoute?.title}</Link> : <span aria-current="page">{current.title}</span>}
            {parent ? (
              <>
                <Icon name="chevron" size={14} />
                <span aria-current="page">جزئیات</span>
              </>
            ) : null}
          </nav>
        ) : null}
        {allowed ? children : <StateCard {...STATES.forbidden} />}
      </main>
      <nav className="bottom-nav" aria-label="ناوبری موبایل">
        {tabs.map((route) => link(route, route.path === "/workboard" ? waiting : undefined))}
        <button type="button" className="nav-link" aria-haspopup="dialog" onClick={() => setSearch(true)}>
          <Icon name="search" />
          <span>جست‌وجو</span>
        </button>
        <button
          type="button"
          className="nav-link nav-more"
          aria-haspopup="dialog"
          aria-expanded={more}
          aria-current={moreActive && !more ? "page" : undefined}
          onClick={() => setMore(true)}
        >
          <Icon name="menu" />
          <span>بیشتر</span>
        </button>
      </nav>
      <Sheet open={more} title="فضاهای کاری" onClose={() => setMore(false)}>
        <MoreSheet onNavigate={() => setMore(false)} />
      </Sheet>
      <Spotlight open={search} onClose={() => setSearch(false)} />
      <Sheet open={appearance} title="ظاهر برنامه" onClose={() => setAppearance(false)}>
        <ThemeSwitcher />
      </Sheet>
    </div>
  );
}

function MoreSheet({ onNavigate }: { onNavigate: () => void }) {
  const { profile, logout } = useAdmin();
  const pathname = usePathname();
  const groups = workspaces(profile.permissions);
  // Close the sheet once a launcher link has changed the route.
  const [start] = useState(pathname);
  useEffect(() => {
    if (pathname !== start) onNavigate();
  }, [pathname, start, onNavigate]);
  return (
    <div className="launcher">
      {groups.map((group) => (
        <section key={group.key} aria-labelledby={`more-${group.key}`}>
          <h3 id={`more-${group.key}`}>{group.title}</h3>
          <div className="launcher-grid">
            {group.routes.map((route) => (
              // replace: the sheet's own history entry becomes the destination, so Back returns
              // to the page the sheet was opened from.
              <Link
                key={route.path}
                href={route.path}
                replace
                className="launcher-item"
                aria-current={isActive(route, pathname) ? "page" : undefined}
                onClick={(event) => {
                  if (route.path === pathname) {
                    event.preventDefault();
                    onNavigate();
                  }
                }}
              >
                <Icon name={route.icon} />
                <span>{route.path === "/" ? "خانه" : route.title}</span>
              </Link>
            ))}
          </div>
        </section>
      ))}
      <ThemeSwitcher />
      <div className="launcher-foot">
        <span className="who">
          <span className="role-chip">{profile.is_owner ? "مالک" : "ادمین"}</span>
          <span dir="ltr">{profile.username ? `@${profile.username}` : "مدیر"}</span>
        </span>
        <button type="button" className="button ghost small" onClick={() => void logout()}>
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
