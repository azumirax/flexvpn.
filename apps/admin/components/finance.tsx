"use client";

import Link from "next/link";
import type { ReactNode } from "react";

import { label, telegramLabel } from "../lib/format";
import { formatTomanExact } from "../lib/money";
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
    <div className="segmented" role="tablist">
      {tabs.map(([key, text]) => (
        <button key={key} type="button" role="tab" aria-selected={value === key} onClick={() => onChange(key)}>
          {text}
        </button>
      ))}
    </div>
  );
}

// In-page Back moved to the console shell (header Back on phones, breadcrumb Back on desktop),
// which uses the same history-aware action; kept as a no-op so pages need no change.
export function BackLink(props: { href: string; children: ReactNode }) {
  void props;
  return null;
}

export function ShortId({ id }: { id: string | null | undefined }) {
  return id ? <code dir="ltr" title={id}>{id.slice(0, 8)}</code> : <>—</>;
}
