"use client";

import type { ReactNode } from "react";

import type { IconKey } from "../lib/routes";

export type Glyph =
  | IconKey | "logout" | "info" | "alert" | "refresh" | "lock" | "telegram" | "check" | "close" | "chevron"
  | "back" | "copy" | "clock" | "plus" | "spark" | "external" | "sun" | "moon" | "auto"
  | "attach" | "send" | "file" | "user_plus" | "flag";

const PATHS: Record<Glyph, ReactNode> = {
  chart: <path d="M4 20h16M7 16v-5M12 16V7M17 16v-8" />,
  report: <path d="M6 3h9l3 3v15H6zM9 17v-3M12 17v-6M15 17v-4" />,
  backup: <path d="M4 7c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3zM4 7v10c0 1.7 3.6 3 8 3M20 7v4M17 15v6M14 18l3 3 3-3" />,
  palette: <path d="M12 21a9 9 0 1 1 9-9c0 2-1.6 3-3.5 3H15a2 2 0 0 0-1.5 3.3A1.6 1.6 0 0 1 12 21zM7.5 11.5h.01M10 7.5h.01M15 7.5h.01" />,
  channel: <path d="M4 10v4h3l7 5V5L7 10zM18 9v6" />,
  guide: <path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v15H6.5A2.5 2.5 0 0 0 4 20.5zM4 20.5A2.5 2.5 0 0 0 6.5 23H20v-5M8 7h8M8 11h6" />,
  image: <path d="M4 5h16v14H4zM4 16l5-5 4 4 3-3 4 4M15.5 9.5h.01" />,
  power: <path d="M12 3v8M6.3 6.3a8 8 0 1 0 11.4 0" />,
  close: <path d="M6 6l12 12M18 6 6 18" />,
  sun: <path d="M12 16a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" />,
  moon: <path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z" />,
  auto: <path d="M12 21a9 9 0 1 0 0-18v18zM12 3a9 9 0 0 1 0 18" />,
  chevron: <path d="M14 6l-6 6 6 6" />,
  back: <path d="M10 6l6 6-6 6" />,
  copy: <path d="M9 9h10v11H9zM5 15V4h10" />,
  clock: <path d="M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 7v5l3 2" />,
  plus: <path d="M12 5v14M5 12h14" />,
  spark: <path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8zM19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8z" />,
  external: <path d="M14 5h5v5M19 5l-8 8M10 6H5v13h13v-5" />,
  search: <path d="M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM20 20l-4-4" />,
  flow: <path d="M4 6h5v4H4zM15 6h5v4h-5zM9.5 16h5v4h-5zM9 8h6M6.5 10v3h11v-3M12 13v3" />,
  pulse: <path d="M3 12h4l2-5 4 10 2-5h6" />,
  inbox: <path d="M4 13h4l1.5 2.5h5L16 13h4M4 13l2.5-7h11L20 13v6H4z" />,
  broadcast: <path d="M4 10v4h3l6 4V6L7 10zM16.5 9a4 4 0 0 1 0 6M19 6.5a7.5 7.5 0 0 1 0 11" />,
  bell: <path d="M6 16V11a6 6 0 0 1 12 0v5l2 2H4zM10 20a2 2 0 0 0 4 0" />,
  chat: <path d="M4 5h16v11H9l-5 4zM8 9h8M8 12h5" />,
  attach: <path d="M15.5 7.5 9 14a2 2 0 0 0 2.8 2.8l7-7a4 4 0 0 0-5.7-5.7l-7.3 7.3a6 6 0 0 0 8.5 8.5L20 14" />,
  send: <path d="M20 4 3 11l7 2 2 7zM10 13l5-5" />,
  file: <path d="M7 3h7l4 4v14H7zM14 3v4h4M10 12h5M10 16h5" />,
  user_plus: <path d="M10 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7zM4 20c.7-3 3-4.5 6-4.5s5.3 1.5 6 4.5M18 8v6M15 11h6" />,
  flag: <path d="M5 21V4M5 4h11l-2 4 2 4H5" />,
  support: <path d="M5 13v-2a7 7 0 0 1 14 0v2M5 13h3v5H5zM16 13h3v5h-3zM19 18c0 1.5-2 2.5-5 2.5" />,
  home: <path d="M4 11.5 12 5l8 6.5V19a1 1 0 0 1-1 1h-4v-5H9v5H5a1 1 0 0 1-1-1z" />,
  audit: <path d="M7 4h8l3 3v13H7zM14 4v4h4M10 12h5M10 16h5" />,
  user: <path d="M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM5 20c.8-3.4 3.6-5 7-5s6.2 1.6 7 5" />,
  logout: <path d="M10 5H6a1 1 0 0 0-1 1v12a1 1 0 0 0 1 1h4M15 8l4 4-4 4M19 12H9" />,
  info: <path d="M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 11v5M12 8v.01" />,
  alert: <path d="M12 4 3 19h18zM12 10v4M12 17v.01" />,
  refresh: <path d="M19 8a7 7 0 0 0-12.5-2M5 4v4h4M5 16a7 7 0 0 0 12.5 2M19 20v-4h-4" />,
  lock: <path d="M7 11V8a5 5 0 0 1 10 0v3M6 11h12v9H6z" />,
  telegram: <path d="M20 5 3 11.5l5 2 2 5 3-3.5 4 3z" />,
  check: <path d="M5 12.5 10 17l9-10" />,
  users: <path d="M9 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7zM3 20c.7-3 3-4.5 6-4.5s5.3 1.5 6 4.5M16 5a3 3 0 0 1 0 6M18 15.5c1.5.5 2.6 1.9 3 4.5" />,
  services: <path d="M4 7h16v10H4zM8 21h8M12 17v4M8 11h.01M11 11h5" />,
  catalog: <path d="M4 5h7v7H4zM13 5h7v7h-7zM4 14h7v5H4zM13 14h7v5h-7z" />,
  inventory: <path d="M3 8l9-4 9 4-9 4zM3 8v8l9 4 9-4V8M12 12v8" />,
  providers: <path d="M5 4h14v6H5zM5 14h14v6H5zM8 7h.01M8 17h.01" />,
  test: <path d="M9 3h6M10 3v6l-5 9a2 2 0 0 0 1.8 3h10.4A2 2 0 0 0 19 18l-5-9V3M8 15h8" />,
  admins: <path d="M12 3l7 3v5c0 5-3 8-7 10-4-2-7-5-7-10V6zM9 12l2 2 4-4" />,
  roles: <path d="M12 3l8 4-8 4-8-4zM4 12l8 4 8-4M4 17l8 4 8-4" />,
  menu: <path d="M4 7h16M4 12h16M4 17h16" />,
  orders: <path d="M6 4h12v16l-3-2-3 2-3-2-3 2zM9 9h6M9 13h6" />,
  payments: <path d="M4 7h16v11H4zM4 11h16M8 15h3" />,
  bank: <path d="M3 10 12 4l9 6M5 10v8M9 10v8M15 10v8M19 10v8M3 20h18" />,
  sms: <path d="M5 5h14v10H9l-4 4zM9 10h.01M12 10h.01M15 10h.01" />,
  wallet: <path d="M4 7h14a2 2 0 0 1 2 2v9H4zM4 7l11-3v3M16 13h.01" />,
  finance: <path d="M4 20V10M10 20V4M16 20v-7M21 20H3" />,
  refund: <path d="M9 8H5V4M5.5 8A8 8 0 1 1 4 13M12 8v4l3 2" />,
  discount: <path d="M4 12V5h7l9 9-7 7zM8 9h.01M15 9l-6 6" />,
  referral: <path d="M8 11a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM3 19c.6-2.6 2.5-4 5-4M16 8h5M18.5 5.5v5M13 19c.5-2.5 2.2-4 4.5-4s4 1.5 4.5 4" />,
  reseller: <path d="M9 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7zM3 20c.7-3 3-4.5 6-4.5 1.2 0 2.3.2 3.2.7M15 14h6v6h-6zM18 14v-2" />,
  settings: <path d="M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM4 12h2M18 12h2M12 4v2M12 18v2M6.3 6.3l1.4 1.4M16.3 16.3l1.4 1.4M6.3 17.7l1.4-1.4M16.3 7.7l1.4-1.4" />,
};

export function Icon({ name, size = 22 }: { name: Glyph; size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {PATHS[name]}
    </svg>
  );
}

