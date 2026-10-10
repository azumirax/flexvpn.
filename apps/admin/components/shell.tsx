"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";

import { canAccess, drawerRoutes, isActive, primaryRoutes, routeFor, visibleRoutes } from "../lib/routes";
import { useAdmin } from "./session";
import { Icon, StateCard, STATES } from "./ui";

export function Shell({ children }: { children: ReactNode }) {
  const { profile, logout } = useAdmin();
  const pathname = usePathname();
  const [drawer, setDrawer] = useState(false);
  const current = routeFor(pathname);
  const allowed = !current || canAccess(current, profile.permissions);
  const name = profile.username ? `@${profile.username}` : "مدیر";
  const secondary = drawerRoutes(profile.permissions);
  const secondaryActive = secondary.some((route) => isActive(route, pathname));

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- close the drawer after navigation
    setDrawer(false);
  }, [pathname]);
  useEffect(() => {
    if (!drawer) return;
    const close = (event: KeyboardEvent) => event.key === "Escape" && setDrawer(false);
    document.addEventListener("keydown", close);
    return () => document.removeEventListener("keydown", close);
  }, [drawer]);

  const link = (route: ReturnType<typeof visibleRoutes>[number]) => (
    <Link
      key={route.path}
      href={route.path}
      className="nav-link"
      aria-current={isActive(route, pathname) ? "page" : undefined}
    >
      <Icon name={route.icon} />
      <span>{route.title}</span>
    </Link>
  );

  return (
    <div className="shell">
      <header className="topbar">
        <strong className="brand">مدیریت FlexVPN</strong>
        <span className="who" title={name}>
          <span className="role-chip">{profile.is_owner ? "مالک" : "ادمین"}</span>
          <span dir="ltr">{name}</span>
        </span>
        <button type="button" className="icon-button" aria-label="خروج" title="خروج" onClick={() => void logout()}>
          <Icon name="logout" />
        </button>
      </header>
      <nav className="sidebar" aria-label="ناوبری اصلی">
        {visibleRoutes(profile.permissions).map(link)}
      </nav>
      <main className="content">{allowed ? children : <StateCard {...STATES.forbidden} />}</main>
      <nav className="bottom-nav" aria-label="ناوبری موبایل">
        {primaryRoutes(profile.permissions).map(link)}
        {secondary.length > 0 ? (
          <button
            type="button"
            className="nav-link nav-more"
            aria-expanded={drawer}
            aria-controls="more-sections"
            aria-current={secondaryActive ? "page" : undefined}
            onClick={() => setDrawer(!drawer)}
          >
            <Icon name="menu" />
            <span>بیشتر</span>
          </button>
        ) : null}
      </nav>
      {drawer ? (
        <div className="overlay drawer-overlay" role="presentation" onClick={() => setDrawer(false)}>
          <nav id="more-sections" className="drawer card" aria-label="سایر بخش‌ها" onClick={(event) => event.stopPropagation()}>
            {secondary.map(link)}
          </nav>
        </div>
      ) : null}
    </div>
  );
}
