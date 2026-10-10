"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";

import { canAccess, routeFor, visibleRoutes } from "../lib/routes";
import { useAdmin } from "./session";
import { Icon, StateCard, STATES } from "./ui";

export function Shell({ children }: { children: ReactNode }) {
  const { profile, logout } = useAdmin();
  const pathname = usePathname();
  const routes = visibleRoutes(profile.permissions);
  const current = routeFor(pathname);
  const allowed = !current || canAccess(current, profile.permissions);
  const name = profile.username ? `@${profile.username}` : "مدیر";

  const links = (
    <>
      {routes.map((route) => (
        <Link
          key={route.path}
          href={route.path}
          className="nav-link"
          aria-current={route.path === pathname ? "page" : undefined}
        >
          <Icon name={route.icon} />
          <span>{route.title}</span>
        </Link>
      ))}
    </>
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
        {links}
      </nav>
      <main className="content">
        {allowed ? children : <StateCard {...STATES.forbidden} />}
      </main>
      <nav className="bottom-nav" aria-label="ناوبری اصلی">
        {links}
      </nav>
    </div>
  );
}
