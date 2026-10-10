"use client";

import { useEffect, useId, useRef, useState, type ReactNode } from "react";

import type { IconKey } from "../lib/routes";

type Glyph = IconKey | "logout" | "info" | "alert" | "refresh" | "lock" | "telegram" | "check";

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

export function Badge({ tone = "neutral", children }: { tone?: "neutral" | "good" | "warn" | "bad"; children: ReactNode }) {
  return <span className={`badge ${tone}`}>{children}</span>;
}

export function Notice({ tone = "bad", children }: { tone?: "bad" | "good" | "warn"; children: ReactNode }) {
  return (
    <p className={`notice ${tone}`} role={tone === "bad" ? "alert" : "status"}>
      {children}
    </p>
  );
}

export function Field({
  label,
  help,
  hint,
  children,
}: {
  label: string;
  help?: { title: string; text: string; warning?: string };
  hint?: string;
  children: ReactNode;
}) {
  return (
    <div className="field">
      <label className="field-body">
        <span className="field-label">{label}</span>
        {children}
      </label>
      {help ? (
        <span className="field-help">
          <HelpTip {...help} />
        </span>
      ) : null}
      {hint ? <span className="muted">{hint}</span> : null}
    </div>
  );
}

export function Pager({
  page,
  total,
  pageSize,
  busy,
  onPage,
}: {
  page: number;
  total: number;
  pageSize: number;
  busy?: boolean;
  onPage: (page: number) => void;
}) {
  const last = Math.max(1, Math.ceil(total / pageSize));
  return (
    <div className="pager">
      <button type="button" className="button ghost" disabled={page <= 1 || busy} onClick={() => onPage(page - 1)}>
        قبلی
      </button>
      <span>
        صفحهٔ {page.toLocaleString("fa-IR")} از {last.toLocaleString("fa-IR")} · {total.toLocaleString("fa-IR")} مورد
      </span>
      <button type="button" className="button ghost" disabled={page >= last || busy} onClick={() => onPage(page + 1)}>
        بعدی
      </button>
    </div>
  );
}

// Shown instead of a list/detail while loading or when the request failed.
export function LoadGate({
  status,
  onRetry,
  children,
}: {
  status: "loading" | "ready" | "error" | "forbidden" | "missing";
  onRetry: () => void;
  children: ReactNode;
}) {
  if (status === "forbidden") return <StateCard {...STATES.forbidden} />;
  if (status === "missing") return <StateCard title="مورد پیدا نشد" text="این مورد وجود ندارد یا در محدودهٔ دسترسی شما نیست." />;
  if (status === "error") {
    return (
      <StateCard
        icon="alert"
        title="بارگذاری انجام نشد"
        text="دریافت اطلاعات ممکن نیست. دوباره تلاش کنید."
        action={{ label: "تلاش دوباره", onClick: onRetry }}
      />
    );
  }
  if (status === "loading") {
    return (
      <section className="card" aria-busy="true">
        <Skeleton lines={4} />
      </section>
    );
  }
  return <>{children}</>;
}

// Specific, scoped confirmation for risky changes: the summary names exactly what changes.
export function ConfirmDialog({
  title,
  summary,
  confirmLabel,
  danger,
  busy,
  error,
  onConfirm,
  onCancel,
  children,
}: {
  title: string;
  summary: ReactNode;
  confirmLabel: string;
  danger?: boolean;
  busy?: boolean;
  error?: string | null;
  onConfirm: () => void;
  onCancel: () => void;
  children?: ReactNode;
}) {
  const cancel = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    cancel.current?.focus();
    const close = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !busy) onCancel();
    };
    document.addEventListener("keydown", close);
    return () => document.removeEventListener("keydown", close);
  }, [busy, onCancel]);
  return (
    <div className="overlay" role="presentation">
      <div className="dialog card" role="dialog" aria-modal="true" aria-label={title}>
        <h2>{title}</h2>
        <div className="dialog-body">{summary}</div>
        {children}
        {error ? <Notice>{error}</Notice> : null}
        <div className="row end">
          <button type="button" className="button ghost" ref={cancel} onClick={onCancel} disabled={busy}>
            انصراف
          </button>
          <button type="button" className={`button${danger ? " danger" : ""}`} onClick={onConfirm} disabled={busy}>
            {busy ? "در حال انجام…" : confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
