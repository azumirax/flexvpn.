"use client";

// Flex Spotlight: Ctrl/Cmd+K (or the mobile search tab). Local pages/settings/shortcuts are
// filtered by the session's permissions; records come from the bounded, server-authorized
// /api/admin/search adapter. Selecting a result only navigates; nothing is executed from here.

import { useEffect, useId, useMemo, useRef, useState } from "react";

import { AVAILABILITY, label, SERVICE_KINDS, SERVICE_STATES } from "../lib/format";
import { DECISIONS, ORDER_KIND, ORDER_STATUS, REFUND_STATES } from "../lib/finance";
import { CATEGORIES as TICKET_CATEGORIES, STATUS as TICKET_STATUS } from "../lib/support";
import {
  classify,
  HIT_GROUPS,
  hitHref,
  hitTitle,
  localEntries,
  rankLocal,
  searchPath,
  shouldQueryServer,
  type LocalEntry,
  type SearchHit,
} from "../lib/spotlight";
import { Icon, type Glyph } from "./icons";
import { useFocusTrap, useLayer, useLayers } from "./layers";
import { useAdmin } from "./session";
import { Kbd } from "./ui";

const DEBOUNCE_MS = 250;

interface Item {
  key: string;
  group: string;
  icon: Glyph;
  title: string;
  meta: string;
  href: string;
}

function statusLabel(kind: SearchHit["kind"], status: string): string {
  switch (kind) {
    case "service": return label(SERVICE_STATES, status);
    case "order": return label(ORDER_STATUS, status);
    case "payment_review": return status === "pending" ? "در انتظار بررسی" : label(DECISIONS, status);
    case "refund": return label(REFUND_STATES, status);
    case "ticket": return label(TICKET_STATUS, status);
    default: return label(AVAILABILITY, status);
  }
}

function fromHit(hit: SearchHit): Item {
  const titled = hit.kind === "service" && hit.title && SERVICE_KINDS[hit.title] ? { ...hit, title: `سرویس ${SERVICE_KINDS[hit.title]}` } : hit;
  const subtitle =
    hit.kind === "order" && hit.subtitle ? label(ORDER_KIND, hit.subtitle) : hit.kind === "ticket" && hit.subtitle ? label(TICKET_CATEGORIES, hit.subtitle) : titled.subtitle;
  const shown = hitTitle({ ...titled, subtitle }, statusLabel);
  return {
    key: `${hit.kind}:${hit.id}`,
    group: HIT_GROUPS[hit.kind].label,
    icon: HIT_GROUPS[hit.kind].icon,
    title: shown.title,
    meta: shown.meta,
    href: hitHref(hit),
  };
}

const LOCAL_GROUP: Record<LocalEntry["kind"], string> = { page: "صفحه‌ها", setting: "تنظیمات", action: "میانبرها" };

function fromEntry(entry: LocalEntry): Item {
  return { key: entry.id, group: LOCAL_GROUP[entry.kind], icon: entry.icon, title: entry.title, meta: entry.subtitle, href: entry.href };
}

type Remote = { status: "idle" | "loading" | "ready" | "error"; hits: SearchHit[]; query: string };

export function Spotlight({ open, onClose }: { open: boolean; onClose: () => void }) {
  if (!open) return null;
  return <Palette onClose={onClose} />;
}

function Palette({ onClose }: { onClose: () => void }) {
  const { profile, api } = useAdmin();
  const dismiss = useLayer(true, onClose);
  const layers = useLayers();
  const box = useFocusTrap(true);
  const input = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const [remote, setRemote] = useState<Remote>({ status: "idle", hits: [], query: "" });
  const [attempt, setAttempt] = useState(0);
  const listId = useId();
  const granted = profile.permissions;
  const entries = useMemo(() => localEntries(granted), [granted]);
  const server = shouldQueryServer(query, granted);

  // Debounced server search; a newer keystroke aborts the older request and its result is
  // discarded, so stale results never replace fresh ones.
  useEffect(() => {
    if (!server) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- clear when no server query applies
      setRemote({ status: "idle", hits: [], query: "" });
      return;
    }
    const path = searchPath(query);
    if (!path) return;
    const controller = new AbortController();
    setRemote((previous) => ({ ...previous, status: "loading" }));
    const timer = window.setTimeout(() => {
      void api<{ hits: SearchHit[] }>(path, controller.signal).then((result) => {
        if (controller.signal.aborted) return;
        if (result.ok) setRemote({ status: "ready", hits: result.data.hits.slice(0, 30), query });
        else if (result.reason !== "unauthenticated") setRemote({ status: "error", hits: [], query });
      });
    }, DEBOUNCE_MS);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [api, query, server, attempt]);

  const items = useMemo<Item[]>(() => {
    const text = query.trim();
    const local = text ? rankLocal(entries, text) : entries.filter((entry) => entry.kind !== "setting").slice(0, 8);
    return [...remote.hits.map(fromHit), ...local.map(fromEntry)];
  }, [entries, query, remote.hits]);

  // Keep the highlighted row inside the list when results change.
  const current = Math.min(active, Math.max(items.length - 1, 0));

  const go = (item: Item | undefined) => {
    if (!item) return;
    // Closes Spotlight and navigates once; asks first when a form below has unsaved edits.
    layers.navigate(item.href);
  };

  const keys = (event: React.KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setActive((current + 1) % Math.max(items.length, 1));
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setActive((current - 1 + items.length) % Math.max(items.length, 1));
    } else if (event.key === "Enter") {
      event.preventDefault();
      go(items[current]);
    }
  };

  useEffect(() => {
    document.getElementById(`${listId}-${current}`)?.scrollIntoView({ block: "nearest" });
  }, [current, listId]);

  const kind = classify(query);
  let lastGroup = "";
  return (
    <div className="overlay spotlight-overlay" role="presentation" onClick={() => dismiss()}>
      <div ref={box} className="spotlight" role="dialog" aria-modal="true" aria-label="جست‌وجوی سراسری" onClick={(event) => event.stopPropagation()}>
        <div className="spotlight-input">
          <Icon name="search" />
          <input
            ref={input}
            data-autofocus
            type="search"
            enterKeyHint="search"
            autoComplete="off"
            autoCorrect="off"
            spellCheck={false}
            maxLength={64}
            placeholder="نام صفحه، شناسهٔ تلگرام، @نام‌کاربری، شناسهٔ سفارش یا نام پلن…"
            role="combobox"
            aria-expanded={items.length > 0}
            aria-controls={listId}
            aria-activedescendant={items.length ? `${listId}-${current}` : undefined}
            aria-autocomplete="list"
            value={query}
            onChange={(event) => {
              setQuery(event.target.value);
              setActive(0);
            }}
            onKeyDown={keys}
          />
          {remote.status === "loading" ? <span className="spinner" role="status" aria-label="در حال جست‌وجو" /> : null}
          <button type="button" className="icon-button" aria-label="بستن جست‌وجو" onClick={() => dismiss()}>
            <Icon name="close" />
          </button>
        </div>
        <div className="spotlight-results">
          {!query.trim() ? (
            <div className="spotlight-hint">
              <span>برای یافتن مشتری، شناسهٔ عددی تلگرام یا نام‌کاربری دقیق را وارد کنید؛ برای سفارش یا پرداخت، شناسهٔ کامل آن را.</span>
            </div>
          ) : null}
          {remote.status === "error" ? (
            <div className="spotlight-hint" role="alert">
              <span>جست‌وجو در سوابق انجام نشد.</span>
              <button type="button" className="button ghost small" onClick={() => setAttempt((value) => value + 1)}>
                تلاش دوباره
              </button>
            </div>
          ) : null}
          <div id={listId} role="listbox" aria-label="نتایج">
            {items.map((item, index) => {
              const header = item.group !== lastGroup ? item.group : null;
              lastGroup = item.group;
              return (
                <div key={item.key} role="presentation">
                  {header ? <div className="spotlight-group" role="presentation">{header}</div> : null}
                  <a
                    id={`${listId}-${index}`}
                    role="option"
                    aria-selected={index === current}
                    className="spotlight-item"
                    href={item.href}
                    onMouseMove={() => index !== current && setActive(index)}
                    onClick={(event) => {
                      event.preventDefault();
                      go(item);
                    }}
                  >
                    <span className="si-icon"><Icon name={item.icon} size={18} /></span>
                    <span className="si-text">
                      <strong>{item.title}</strong>
                      {item.meta ? <span>{item.meta}</span> : null}
                    </span>
                    <Icon name="chevron" size={16} />
                  </a>
                </div>
              );
            })}
          </div>
          {query.trim() && items.length === 0 && remote.status !== "loading" && remote.status !== "error" ? (
            <div className="spotlight-empty" role="status">
              {kind === "text" && !granted.includes("catalog.read")
                ? "صفحه‌ای با این نام پیدا نشد. برای یافتن مشتری از شناسه یا نام‌کاربری دقیق استفاده کنید."
                : "نتیجه‌ای در محدودهٔ دسترسی شما پیدا نشد."}
            </div>
          ) : null}
        </div>
        <div className="spotlight-foot" aria-hidden="true">
          <span><Kbd>↑</Kbd> <Kbd>↓</Kbd> جابه‌جایی</span>
          <span><Kbd>Enter</Kbd> باز کردن</span>
          <span><Kbd>Esc</Kbd> بستن</span>
        </div>
      </div>
    </div>
  );
}
