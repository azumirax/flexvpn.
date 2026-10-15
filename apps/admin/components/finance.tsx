"use client";

import Link from "next/link";
import type { ReactNode } from "react";

import { label, telegramLabel } from "../lib/format";
import { formatTomanExact } from "../lib/money";
import { useLayers } from "./layers";
import { useAdmin } from "./session";
import { Badge } from "./ui";

export interface CustomerRef {
  user_id: string;
  telegram_id: number | null;
  username: string | null;
}

export interface Paged<T> {
  items: T[];
  page: number;
  page_size: number;
  total: number;
}

// Presentation-only permission check; the backend authorizes every call independently.
export function useCan(): (code: string) => boolean {
  const { profile } = useAdmin();
  return (code: string) => profile.is_owner || profile.permissions.includes(code);
}

export function Money({ rial }: { rial: number | null | undefined }) {
  if (rial === null || rial === undefined) return <>—</>;
  return <span className="money">{formatTomanExact(rial)}</span>;
}

// Links to the customer page only when the viewer may open it.
export function CustomerName({ customer }: { customer: CustomerRef | null | undefined }) {
  const can = useCan();
  if (!customer) return <>—</>;
  const text = telegramLabel(customer.username, customer.telegram_id);
  return can("users.read") ? (
    <Link href={`/customers/${customer.user_id}`} dir="ltr">{text}</Link>
  ) : (
    <span dir="ltr">{text}</span>
  );
}

export function StateBadge({ table, value, tone }: { table: Record<string, string>; value: string | null | undefined; tone?: "neutral" | "good" | "warn" | "bad" }) {
  return <Badge tone={tone}>{label(table, value)}</Badge>;
}

export function Tabs<T extends string>({ tabs, value, onChange }: { tabs: readonly (readonly [T, string])[]; value: T; onChange: (value: T) => void }) {
  return (
    <div className="tabs" role="tablist">
      {tabs.map(([key, text]) => (
        <button key={key} type="button" role="tab" aria-selected={value === key} onClick={() => onChange(key)}>
          {text}
        </button>
      ))}
    </div>
  );
}

// In-page Back: the same history-aware action as the topbar, browser and Telegram Back (never a
// new entry, so Back cannot loop); `href` is the destination for a page opened directly.
export function BackLink({ href, children }: { href: string; children: ReactNode }) {
  const layers = useLayers();
  return (
    <p>
      <a
        href={href}
        data-back=""
        className="muted"
        onClick={(event) => {
          if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return;
          event.preventDefault();
          layers.back(href);
        }}
      >
        → {children}
      </a>
    </p>
  );
}

export function ShortId({ id }: { id: string | null | undefined }) {
  return id ? <code dir="ltr" title={id}>{id.slice(0, 8)}</code> : <>—</>;
}
