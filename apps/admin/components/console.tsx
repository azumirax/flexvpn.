"use client";

// Flex OS «Signal» console primitives (Issue #89, Stage 6B). Presentation only: they carry no
// data access, permission or business rule; pages pass in what they already load and decide.
// Layout language: a page masthead, ledgers (hairline rows instead of card grids), fact strips,
// segmented views, settings groups with a sticky save bar, and one inverted slab per screen.

import Link from "next/link";
import { useId, type ReactNode } from "react";

import { Icon, type Glyph } from "./icons";
import { HelpTip } from "./ui";

export type Tone = "neutral" | "good" | "warn" | "bad" | "info";

// 7×7 dot glyphs (DESIGN.md: dots are the recurring form). Each row is a 7-bit string.
const DOTS: Record<string, string[]> = {
  check: ["0000000", "0000001", "0000010", "1000100", "0101000", "0010000", "0000000"],
  alert: ["0001000", "0001000", "0001000", "0001000", "0000000", "0001000", "0000000"],
  dot: ["0000000", "0000000", "0011100", "0011100", "0011100", "0000000", "0000000"],
  wait: ["0000000", "0000000", "0000000", "1010101", "0000000", "0000000", "0000000"],
  ring: ["0011100", "0100010", "1000001", "1000001", "1000001", "0100010", "0011100"],
};

export function DotGlyph({ name, size = 14, className }: { name: keyof typeof DOTS; size?: number; className?: string }) {
  const rows = DOTS[name];
  return (
    <svg className={`dotglyph${className ? ` ${className}` : ""}`} width={size} height={size} viewBox="0 0 14 14" aria-hidden="true">
      {rows.flatMap((row, y) =>
        [...row].map((bit, x) => (
          <circle key={`${x}-${y}`} cx={x * 2 + 1} cy={y * 2 + 1} r={0.78} className={bit === "1" ? "on" : "off"} />
        )),
      )}
    </svg>
  );
}

export function Pill({ tone = "neutral", children }: { tone?: Tone; children: ReactNode }) {
  return (
    <span className={`pill ${tone}`}>
      <span className="pill-dot" aria-hidden="true" />
      {children}
    </span>
  );
}

// Figures read as one LTR unit inside Persian text.
export function Fig({ children, className }: { children: ReactNode; className?: string }) {
  return <bdi dir="ltr" className={`fig${className ? ` ${className}` : ""}`}>{children}</bdi>;
}

// A count seen through a dot-matrix screen (CSS mask over real text; DESIGN.md).
export function DotCount({ value, label }: { value: string; label: string }) {
  return (
    <span className="dotcount" role="img" aria-label={label}>
      <span aria-hidden="true">{value}</span>
    </span>
  );
}

export function Masthead({
  title,
  lede,
  help,
  meta,
  actions,
}: {
  title: ReactNode;
  lede?: ReactNode;
  help?: { title: string; text: string; warning?: string };
  meta?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <header className="masthead">
      <div className="masthead-text">
        <h1>
          {title}
          {help ? <HelpTip {...help} /> : null}
        </h1>
        {lede ? <p className="lede">{lede}</p> : null}
        {meta ? <div className="masthead-meta">{meta}</div> : null}
      </div>
      {actions ? <div className="masthead-actions">{actions}</div> : null}
    </header>
  );
}

// A titled region with a hairline above it; no card box.
export function Region({
  title,
  help,
  aside,
  children,
  className,
  id,
}: {
  title?: ReactNode;
  help?: { title: string; text: string; warning?: string };
  aside?: ReactNode;
  children: ReactNode;
  className?: string;
  id?: string;
}) {
  const headingId = useId();
  return (
    <section className={`region${className ? ` ${className}` : ""}`} aria-labelledby={title ? headingId : undefined} id={id}>
      {title || aside ? (
        <div className="region-head">
          {title ? (
            <h2 id={headingId}>
              {title}
              {help ? <HelpTip {...help} /> : null}
            </h2>
          ) : <span />}
          {aside ? <div className="region-aside">{aside}</div> : null}
        </div>
      ) : null}
      {children}
    </section>
  );
}

export function Ledger({ children, label, busy }: { children: ReactNode; label?: string; busy?: boolean }) {
  return (
    <ul className="ledger" aria-label={label} aria-busy={busy || undefined}>
      {children}
    </ul>
  );
}

// One ledger row: a lead mark, title and sub line, an optional figure and status, a trail.
export function Row({
  href,
  lead,
  title,
  sub,
  figure,
  status,
  trail,
  tone,
  id,
  selected,
  children,
}: {
  href?: string;
  lead?: ReactNode;
  title: ReactNode;
  sub?: ReactNode;
  figure?: ReactNode;
  status?: ReactNode;
  trail?: ReactNode;
  tone?: "urgent" | "attention" | "quiet";
  id?: string;
  selected?: boolean;
  children?: ReactNode;
}) {
  const body = (
    <>
      {lead !== undefined ? <span className="row-lead">{lead}</span> : null}
      <span className="row-main">
        <span className="row-title">{title}</span>
        {sub ? <span className="row-sub">{sub}</span> : null}
      </span>
      {figure !== undefined ? <span className="row-figure">{figure}</span> : null}
      {status ? <span className="row-status">{status}</span> : null}
      {href ? <span className="row-chevron" aria-hidden="true"><Icon name="chevron" size={16} /></span> : null}
    </>
  );
  return (
    <li className="lrow" data-tone={tone} id={id} aria-current={selected ? "true" : undefined}>
      {href ? <Link className="lrow-link" href={href}>{body}</Link> : <div className="lrow-body">{body}</div>}
      {trail ? <div className="row-trail">{trail}</div> : null}
      {children}
    </li>
  );
}

// Label/value strip; values are isolated so numbers and IDs read LTR.
export function Facts({ items, columns }: { items: readonly (readonly [ReactNode, ReactNode] | null | false)[]; columns?: 2 | 3 | 4 }) {
  return (
    <dl className="factstrip" data-columns={columns}>
      {items.filter(Boolean).map((item, index) => {
        const [term, value] = item as readonly [ReactNode, ReactNode];
        return (
          <div key={index}>
            <dt>{term}</dt>
            <dd>{value}</dd>
          </div>
        );
      })}
    </dl>
  );
}

export function Segmented<T extends string>({
  options,
  value,
  onChange,
  label,
  counts,
}: {
  options: readonly (readonly [T, string])[];
  value: T;
  onChange: (value: T) => void;
  label: string;
  counts?: Partial<Record<T, number>>;
}) {
  return (
    <div className="segmented" role="tablist" aria-label={label}>
      {options.map(([key, text]) => (
        <button key={key} type="button" role="tab" aria-selected={value === key} onClick={() => onChange(key)}>
          {text}
          {counts?.[key] !== undefined ? <span className="seg-count"><Fig>{counts[key]}</Fig></span> : null}
        </button>
      ))}
    </div>
  );
}

// Settings: a group with its explanation beside the controls on desktop, above them on phones.
export function SettingGroup({
  title,
  text,
  status,
  children,
}: {
  title: ReactNode;
  text?: ReactNode;
  status?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="setgroup">
      <div className="setgroup-intro">
        <h2>{title}</h2>
        {status ? <div className="setgroup-status">{status}</div> : null}
        {text ? <p>{text}</p> : null}
      </div>
      <div className="setgroup-body">{children}</div>
    </section>
  );
}

export function SettingRow({ label, hint, children, wide }: { label: ReactNode; hint?: ReactNode; children: ReactNode; wide?: boolean }) {
  return (
    <div className={`setrow${wide ? " wide" : ""}`}>
      <div className="setrow-label">
        <span>{label}</span>
        {hint ? <small>{hint}</small> : null}
      </div>
      <div className="setrow-control">{children}</div>
    </div>
  );
}

export function Switch({ checked, onChange, label, disabled }: { checked: boolean; onChange: (value: boolean) => void; label: string; disabled?: boolean }) {
  return (
    <label className="switch">
      <input type="checkbox" role="switch" checked={checked} disabled={disabled} onChange={(event) => onChange(event.target.checked)} aria-label={label} />
      <span className="switch-track" aria-hidden="true"><span /></span>
    </label>
  );
}

// Sticky bar for unsaved changes; it appears only while there is a draft.
export function SaveBar({
  text,
  problem,
  saveLabel,
  busy,
  disabled,
  onSave,
  onReset,
}: {
  text: ReactNode;
  problem?: string | null;
  saveLabel: string;
  busy?: boolean;
  disabled?: boolean;
  onSave: () => void;
  onReset: () => void;
}) {
  return (
    <div className="savebar" role="region" aria-label="تغییرات ذخیره‌نشده">
      <span className="savebar-text">
        <DotGlyph name={problem ? "alert" : "dot"} className={problem ? "accent" : undefined} />
        <span>{problem ?? text}</span>
      </span>
      <span className="savebar-actions">
        <button type="button" className="btn ghost" onClick={onReset} disabled={busy}>انصراف</button>
        <button type="button" className="btn" onClick={onSave} disabled={disabled || busy} aria-busy={busy || undefined}>{saveLabel}</button>
      </span>
    </div>
  );
}

export function EmptyLine({ glyph = "check", children }: { glyph?: "check" | "dot" | "wait"; children: ReactNode }) {
  return (
    <p className="emptyline">
      <DotGlyph name={glyph} />
      <span>{children}</span>
    </p>
  );
}

export function GlyphIcon({ name, size = 20 }: { name: Glyph; size?: number }) {
  return <span className="gicon"><Icon name={name} size={size} /></span>;
}
