"use client";

import { useEffect, useId, useRef, useState, type ReactNode } from "react";

import { Icon, type Glyph } from "./icons";
import { DotGlyph } from "./dots";
import { useFocusTrap, useLayer } from "./layers";

export { Icon, type Glyph };

export function Skeleton({ lines = 3 }: { lines?: number }) {
  return (
    <div className="ghostrows" aria-hidden="true">
      {Array.from({ length: lines }, (_, index) => (
        <span key={index}><i /><b style={{ width: `${88 - index * 11}%` }} /></span>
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
    <section className="statebox" role="status">
      <span className="statebox-icon">
        <Icon name={icon} size={24} />
      </span>
      <div className="statebox-text">
        <h2>{title}</h2>
        {text ? <p>{text}</p> : null}
      </div>
      {action ? (
        <button type="button" className="btn" onClick={action.onClick}>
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
    text: "برای ورود به پنل مدیریت، آن را از داخل ربات تلگرام فروشگاه باز کنید.",
  },
  denied: {
    icon: "lock",
    title: "دسترسی تأیید نشد",
    text: "دسترسی مدیریت برای این حساب تأیید نشد. در صورت داشتن دسترسی، پنل را دوباره از داخل ربات باز کنید.",
  },
  expired: {
    icon: "lock",
    title: "نشست شما پایان یافته است",
    text: "برای ادامه، پنل مدیریت را دوباره از داخل ربات تلگرام فروشگاه باز کنید.",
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
        <span id={id} role="note" className="help-pop">
          <strong>{title}</strong>
          <span>{text}</span>
          {warning ? <span className="warn">{warning}</span> : null}
        </span>
      ) : null}
    </span>
  );
}

export function Badge({ tone = "neutral", children }: { tone?: "neutral" | "good" | "warn" | "bad"; children: ReactNode }) {
  return (
    <span className={`pill ${tone}`}>
      <span className="pill-dot" aria-hidden="true" />
      {children}
    </span>
  );
}

export function Notice({ tone = "bad", children }: { tone?: "bad" | "good" | "warn"; children: ReactNode }) {
  return (
    <p className={`note ${tone}`} role={tone === "bad" ? "alert" : "status"}>
      <DotGlyph name={tone === "good" ? "check" : "alert"} size={14} />
      <span>{children}</span>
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
      <button type="button" className="btn ghost sm" disabled={page <= 1 || busy} onClick={() => onPage(page - 1)}>
        قبلی
      </button>
      <span>
        صفحهٔ {page.toLocaleString("fa-IR-u-nu-latn")} از {last.toLocaleString("fa-IR-u-nu-latn")} · {total.toLocaleString("fa-IR-u-nu-latn")} مورد
      </span>
      <button type="button" className="btn ghost sm" disabled={page >= last || busy} onClick={() => onPage(page + 1)}>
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
      <section className="ghostblock" aria-busy="true" aria-label="در حال بارگذاری">
        <Skeleton lines={4} />
      </section>
    );
  }
  return <>{children}</>;
}

// Specific, scoped confirmation for risky changes: the summary names exactly what changes.
// It is a history-aware layer: Back/Escape cancel it (never while a mutation is in flight).
export function ConfirmDialog({
  title,
  summary,
  confirmLabel,
  danger,
  busy,
  disabled,
  error,
  onConfirm,
  onCancel,
  children,
}: {
  title: string;
  summary: ReactNode;
  confirmLabel: string;
  danger?: boolean;
  // A mutation in flight: the dialog cannot be dismissed and the confirm shows progress.
  busy?: boolean;
  // Not ready to confirm yet (e.g. a required reason is empty); cancel and Escape still work.
  disabled?: boolean;
  error?: string | null;
  onConfirm: () => void;
  onCancel: () => void;
  children?: ReactNode;
}) {
  const latest = useRef({ busy, onCancel });
  useEffect(() => {
    latest.current = { busy, onCancel };
  }, [busy, onCancel]);
  const dismiss = useLayer(true, () => latest.current.onCancel(), Boolean(busy));
  const box = useFocusTrap(true);
  const titleId = useId();
  const cancel = () => {
    if (!latest.current.busy) dismiss();
  };
  return (
    <div className="overlay dialog-overlay" role="presentation">
      <div ref={box} className="dialog" role="dialog" aria-modal="true" aria-labelledby={titleId} data-danger={danger || undefined}>
        <div className="dialog-head">
          <DotGlyph name={danger ? "alert" : "dot"} size={16} className={danger ? "accent" : undefined} />
          <h2 id={titleId}>{title}</h2>
        </div>
        <div className="dialog-body">{summary}</div>
        {children ? <div className="dialog-fields">{children}</div> : null}
        {error ? <Notice>{error}</Notice> : null}
        <div className="dialog-actions">
          <button type="button" className="btn ghost" data-autofocus onClick={cancel} disabled={busy}>
            انصراف
          </button>
          <button type="button" className={`btn${danger ? " danger" : ""}`} onClick={onConfirm} disabled={busy || disabled} aria-busy={busy || undefined}>
            {busy ? <><span className="spinner" aria-hidden="true" />در حال انجام…</> : confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- Flex OS primitives

export function PageHeader({
  title,
  subtitle,
  help,
  actions,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  help?: { title: string; text: string; warning?: string };
  actions?: ReactNode;
}) {
  return (
    <header className="masthead">
      <div className="masthead-text">
        <h1>
          {title}
          {help ? <HelpTip {...help} /> : null}
        </h1>
        {subtitle ? <p className="lede">{subtitle}</p> : null}
      </div>
      {actions ? <div className="masthead-actions">{actions}</div> : null}
    </header>
  );
}

export function StatusChip({ tone = "neutral", children }: { tone?: "neutral" | "good" | "warn" | "bad" | "info"; children: ReactNode }) {
  return (
    <span className={`pill ${tone}`}>
      <span className="pill-dot" aria-hidden="true" />
      {children}
    </span>
  );
}

// Identifiers (UUIDs, Telegram IDs, references) stay LTR inside Persian text.
export function Ltr({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <bdi dir="ltr" className={className}>
      {children}
    </bdi>
  );
}

export function Kbd({ children }: { children: ReactNode }) {
  return <kbd>{children}</kbd>;
}

// Copy with a safe fallback: when the Clipboard API is unavailable or denied, the value is
// selected so the user can copy it with the system menu.
export function CopyValue({ value, label }: { value: string; label: string }) {
  const [done, setDone] = useState(false);
  const text = useRef<HTMLElement>(null);
  const copy = async () => {
    try {
      if (!navigator.clipboard?.writeText) throw new Error("unsupported");
      await navigator.clipboard.writeText(value);
      setDone(true);
      window.setTimeout(() => setDone(false), 1600);
    } catch {
      const node = text.current;
      if (!node) return;
      const range = document.createRange();
      range.selectNodeContents(node);
      const selection = window.getSelection();
      selection?.removeAllRanges();
      selection?.addRange(range);
    }
  };
  return (
    <span className="copy">
      <bdi dir="ltr" ref={text} className="wrap-anywhere">{value}</bdi>
      <button type="button" className="icon-btn sm" aria-label={`کپی ${label}`} title={done ? "کپی شد" : `کپی ${label}`} onClick={() => void copy()}>
        <Icon name={done ? "check" : "copy"} size={17} />
      </button>
      <span className="visually-hidden" role="status">{done ? "کپی شد" : ""}</span>
    </span>
  );
}

export function EmptyState({ title, text, action }: { title: string; text?: string; action?: ReactNode }) {
  return (
    <section className="statebox compact" role="status">
      <span className="statebox-icon"><DotGlyph name="check" size={18} /></span>
      <div className="statebox-text">
        <h2>{title}</h2>
        {text ? <p>{text}</p> : null}
      </div>
      {action}
    </section>
  );
}

export function SkeletonCards({ count = 3 }: { count?: number }) {
  return (
    <div className="ghostblock" aria-busy="true" aria-label="در حال بارگذاری">
      <Skeleton lines={count} />
    </div>
  );
}
