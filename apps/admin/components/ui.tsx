"use client";

import { useEffect, useId, useRef, useState, type ReactNode } from "react";

import type { IconKey } from "../lib/routes";

type Glyph = IconKey | "logout" | "info" | "alert" | "refresh" | "lock" | "telegram";

const PATHS: Record<Glyph, ReactNode> = {
  home: <path d="M4 11.5 12 5l8 6.5V19a1 1 0 0 1-1 1h-4v-5H9v5H5a1 1 0 0 1-1-1z" />,
  audit: <path d="M7 4h8l3 3v13H7zM14 4v4h4M10 12h5M10 16h5" />,
  user: <path d="M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM5 20c.8-3.4 3.6-5 7-5s6.2 1.6 7 5" />,
  logout: <path d="M10 5H6a1 1 0 0 0-1 1v12a1 1 0 0 0 1 1h4M15 8l4 4-4 4M19 12H9" />,
  info: <path d="M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 11v5M12 8v.01" />,
  alert: <path d="M12 4 3 19h18zM12 10v4M12 17v.01" />,
  refresh: <path d="M19 8a7 7 0 0 0-12.5-2M5 4v4h4M5 16a7 7 0 0 0 12.5 2M19 20v-4h-4" />,
  lock: <path d="M7 11V8a5 5 0 0 1 10 0v3M6 11h12v9H6z" />,
  telegram: <path d="M20 5 3 11.5l5 2 2 5 3-3.5 4 3z" />,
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

export function Skeleton({ lines = 3 }: { lines?: number }) {
  return (
    <div className="skeleton" aria-hidden="true">
      {Array.from({ length: lines }, (_, index) => (
        <span key={index} style={{ width: `${95 - index * 12}%` }} />
      ))}
    </div>
  );
}

export interface StateProps {
  icon?: Glyph;
  title: string;
  text?: string;
  action?: { label: string; onClick: () => void };
}

export function StateCard({ icon = "info", title, text, action }: StateProps) {
  return (
    <section className="state card" role="status">
      <span className="state-icon">
        <Icon name={icon} size={30} />
      </span>
      <h2>{title}</h2>
      {text ? <p>{text}</p> : null}
      {action ? (
        <button type="button" className="button" onClick={action.onClick}>
          {action.label}
        </button>
      ) : null}
    </section>
  );
}

export const STATES = {
  noTelegram: {
    icon: "telegram",
    title: "ورود از طریق تلگرام",
    text: "برای ورود به پنل مدیریت، آن را از داخل ربات FlexVPN باز کنید.",
  },
  denied: {
    icon: "lock",
    title: "دسترسی تأیید نشد",
    text: "دسترسی مدیریت برای این حساب تأیید نشد. در صورت داشتن دسترسی، پنل را دوباره از داخل ربات باز کنید.",
  },
  expired: {
    icon: "lock",
    title: "نشست شما پایان یافته است",
    text: "برای ادامه، پنل مدیریت را دوباره از داخل ربات FlexVPN باز کنید.",
  },
  forbidden: {
    icon: "lock",
    title: "اجازهٔ دسترسی ندارید",
    text: "این بخش برای نقش فعلی شما فعال نیست. در صورت نیاز با مالک سامانه هماهنگ کنید.",
  },
} as const satisfies Record<string, StateProps>;

// Short help for an option: title, one sentence, optional warning.
export function HelpTip({ title, text, warning }: { title: string; text: string; warning?: string }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const box = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (event: Event) => {
      if (event instanceof KeyboardEvent ? event.key === "Escape" : !box.current?.contains(event.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener("keydown", close);
    document.addEventListener("pointerdown", close);
    return () => {
      document.removeEventListener("keydown", close);
      document.removeEventListener("pointerdown", close);
    };
  }, [open]);
  return (
    <span className="help" ref={box}>
      <button
        type="button"
        className="icon-button"
        aria-label={`راهنما: ${title}`}
        aria-expanded={open}
        aria-controls={id}
        onClick={() => setOpen(!open)}
      >
        <Icon name="info" size={18} />
      </button>
      {open ? (
        <span id={id} role="note" className="help-pop card">
          <strong>{title}</strong>
          <span>{text}</span>
          {warning ? <span className="warn">{warning}</span> : null}
        </span>
      ) : null}
    </span>
  );
}
