"use client";

// Transient layers (sheets, dialogs, Spotlight, in-page editors) and Back behaviour. Each open
// layer owns one history entry, so browser Back, the Android back gesture, Telegram's BackButton
// and the in-app Back controls close the top layer first instead of leaving the page. Nested
// pages go back to where the admin came from, or to their parent list when opened directly.
// A dirty form registers a non-modal *guard* layer the same way: Back reaches the guard's entry
// first, the entry is restored and an in-app confirmation decides; "leave" performs exactly one
// real navigation (or closes only the editor that owns the form), so Back can never loop.

import { usePathname, useRouter } from "next/navigation";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

import { backStep, backTarget, parentPath } from "../lib/routes";
import { supports, telegram } from "./platform";
import { Icon } from "./icons";

interface Layer {
  id: string;
  close: () => void;
  // Set once the layer's history entry was consumed by Back, so closing does not go back twice.
  popped: boolean;
  path?: string;
  // Unique per opening: the token stored in the layer's history entry.
  entry?: string;
  // History index of the entry below this layer.
  base?: number;
  // False while a mutation is in flight: Back/Escape then keep the layer open.
  canClose?: () => boolean;
  // Unsaved-change guard: never modal (no scroll lock, no Escape); Back asks before leaving.
  guard?: string;
  // In-page editor: not modal either; Back closes it.
  inline?: boolean;
  // The editor or sheet a guard belongs to: leaving discards only that layer.
  owner?: string | null;
}

interface LayerApi {
  open: (layer: Layer) => void;
  // Close from the UI; `after` runs once the layer's history entry is gone (e.g. to navigate).
  // A layer holding unsaved edits asks first.
  dismiss: (id: string, after?: () => void) => void;
  forget: (id: string) => void;
  // In-app navigation that respects unsaved-change guards (asks first when one is active).
  // `force` (after a successful save) releases guards without asking.
  navigate: (href: string, options?: { replace?: boolean; force?: boolean }) => void;
  // The single Back action: top layer first, then the previous Admin page, else `fallback`
  // (or the parent list) without adding a history entry.
  back: (fallback?: string) => void;
  depth: number;
  // Open in-page editors (shown as a Back affordance even on top-level pages).
  panels: number;
}

const Context = createContext<LayerApi | null>(null);
// The layer (sheet or in-page editor) that the components below belong to.
const OwnerContext = createContext<string | null>(null);
const KEY = "flexLayer";
const INDEX = "flexIndex";

// Position of the current history entry in this tab's Admin session; 0 is the entry the Admin
// was opened or deep-linked at. Stamped into every entry (it survives refresh), so Back knows
// whether a previous Admin page exists instead of guessing and leaving the Admin by mistake.
// Derived from the current entry itself, so it is right whatever runs first on popstate.
let installed = false;
let sequence = 0;

export function historyIndex(): number {
  const value = (window.history.state as Record<string, unknown> | null)?.[INDEX];
  return typeof value === "number" ? value : 0;
}

function stamped(state: unknown, index: number): Record<string, unknown> {
  return { ...(state && typeof state === "object" ? (state as Record<string, unknown>) : {}), [INDEX]: index };
}

function installHistoryIndex() {
  if (installed) return;
  installed = true;
  const push = window.history.pushState;
  const replace = window.history.replaceState;
  // A new entry is one step deeper than the entry it is pushed from; a replacement keeps its place.
  window.history.pushState = function pushState(data: unknown, unused: string, url?: string | URL | null) {
    return push.call(this, stamped(data, historyIndex() + 1), unused, url);
  };
  window.history.replaceState = function replaceState(data: unknown, unused: string, url?: string | URL | null) {
    return replace.call(this, stamped(data, historyIndex()), unused, url);
  };
  window.history.replaceState(window.history.state, "");
}

function topLayerState(): string | null {
  const state = window.history.state as Record<string, unknown> | null;
  return typeof state?.[KEY] === "string" ? (state[KEY] as string) : null;
}

function pushEntry(entry: string) {
  window.history.pushState({ ...(window.history.state ?? {}), [KEY]: entry }, "");
}

export function LayerProvider({ children }: { children: ReactNode }) {
  const stack = useRef<Layer[]>([]);
  const pending = useRef<(() => void) | null>(null);
  // Entries of layers closed without consuming them (e.g. an editor under a dirty-form guard):
  // reaching one with Back skips it, so no Back press is ever "dead".
  const stale = useRef(new Set<string>());
  const [depth, setDepth] = useState(0);
  const [panels, setPanels] = useState(0);
  // `scoped`: leaving closes only an editor or sheet, not the page.
  const [leave, setLeave] = useState<{ message: string; proceed: () => void; scoped?: boolean } | null>(null);
  const router = useRouter();
  const pathname = usePathname();
  const leaving = useRef(leave);
  useEffect(() => {
    leaving.current = leave;
  }, [leave]);

  useEffect(() => installHistoryIndex(), []);

  const sync = useCallback(() => {
    setDepth(stack.current.length);
    setPanels(stack.current.filter((layer) => layer.inline).length);
    document.documentElement.classList.toggle("scroll-locked", stack.current.some((layer) => !layer.guard && !layer.inline));
  }, []);

  const guardMessage = useCallback(() => [...stack.current].reverse().find((layer) => layer.guard)?.guard ?? null, []);

  // Index of the page entry under every open layer.
  const pageIndex = useCallback(() => stack.current[0]?.base ?? historyIndex(), []);

  // A removed layer's entry: consumed now when it is the current entry, otherwise skipped later.
  const release = useCallback((layer: Layer, after?: () => void) => {
    if (!layer.popped && layer.entry && topLayerState() === layer.entry && window.location.pathname === layer.path) {
      pending.current = after ?? null;
      window.history.back();
      return;
    }
    if (!layer.popped && layer.entry) stale.current.add(layer.entry);
    after?.();
  }, []);

  // Drop every layer and its history entries in one step, then run `after` (navigation).
  const leaveAll = useCallback(
    (after: () => void, extra = 0) => {
      const entries = stack.current.filter((layer) => !layer.popped).length;
      const closing = stack.current.splice(0);
      sync();
      for (const layer of closing) if (!layer.guard) layer.close();
      if (entries + extra > 0) {
        pending.current = after;
        window.history.go(-(entries + extra));
      } else after();
    },
    [sync],
  );

  // Close `owner` and everything above it (its guard included), consuming their entries.
  const closeFrom = useCallback(
    (owner: string) => {
      const index = stack.current.findIndex((layer) => layer.id === owner);
      if (index === -1) return;
      const closing = stack.current.splice(index);
      sync();
      for (const layer of closing) if (!layer.guard) layer.close();
      const entries = closing.filter((layer) => !layer.popped).length;
      if (entries) window.history.go(-entries);
    },
    [sync],
  );

  useEffect(() => {
    const pop = () => {
      const state = topLayerState();
      if (state && stale.current.has(state) && !stack.current.some((layer) => layer.entry === state)) {
        stale.current.delete(state);
        window.history.back();
        return;
      }
      const top = stack.current[stack.current.length - 1];
      if (top && state !== top.entry && top.canClose && !top.canClose()) {
        pushEntry(top.entry!);
        return;
      }
      if (top?.guard && state !== top.entry && !pending.current) {
        // Back reached a dirty form: restore its entry and ask. Leaving closes the editor that
        // owns the form, or goes one page back (to the parent list when opened directly).
        pushEntry(top.entry!);
        const owner = top.owner && stack.current.some((layer) => layer.id === top.owner) ? top.owner : null;
        setLeave({
          message: owner ? EDITOR_MESSAGE : top.guard,
          scoped: Boolean(owner),
          proceed: () => {
            if (owner) {
              closeFrom(owner);
              return;
            }
            const parent = parentPath(window.location.pathname);
            if (pageIndex() > 0) leaveAll(() => undefined, 1);
            else leaveAll(() => (parent ? router.replace(parent) : undefined));
          },
        });
        return;
      }
      if (top && state !== top.entry) {
        top.popped = true;
        stack.current.pop();
        sync();
        top.close();
      }
      const after = pending.current;
      pending.current = null;
      after?.();
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      if (leaving.current) {
        event.preventDefault();
        setLeave(null);
        return;
      }
      const top = stack.current[stack.current.length - 1];
      if (!top || top.guard || top.inline) return;
      event.preventDefault();
      if (top.canClose && !top.canClose()) return;
      window.history.back();
    };
    // In-app links while a form is dirty: ask first, then navigate once. Back links go through
    // the history (see `back`), where the guard asks.
    const click = (event: MouseEvent) => {
      const message = guardMessage();
      if (!message || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey) return;
      const anchor = (event.target as HTMLElement | null)?.closest?.("a[href]");
      const href = anchor?.getAttribute("href") ?? "";
      if (!anchor || anchor.hasAttribute("data-back") || anchor.getAttribute("target") === "_blank" || !href.startsWith("/") || href === window.location.pathname) return;
      event.preventDefault();
      event.stopPropagation();
      setLeave({ message, proceed: () => leaveAll(() => router.push(href)) });
    };
    window.addEventListener("popstate", pop);
    document.addEventListener("keydown", escape);
    document.addEventListener("click", click, true);
    return () => {
      window.removeEventListener("popstate", pop);
      document.removeEventListener("keydown", escape);
      document.removeEventListener("click", click, true);
    };
  }, [sync, guardMessage, leaveAll, closeFrom, pageIndex, router]);

  const api = useMemo<LayerApi>(
    () => ({
      open(layer) {
        if (stack.current.some((item) => item.id === layer.id)) return;
        sequence += 1;
        layer.path = window.location.pathname;
        layer.entry = `${layer.id}#${sequence}`;
        layer.base = historyIndex();
        stack.current.push(layer);
        pushEntry(layer.entry);
        sync();
      },
      dismiss(id, after) {
        const index = stack.current.findIndex((item) => item.id === id);
        if (index === -1) {
          after?.();
          return;
        }
        const guard = stack.current.find((item) => item.guard && item.owner === id);
        if (guard) {
          setLeave({ message: EDITOR_MESSAGE, scoped: true, proceed: () => closeFrom(id) });
          return;
        }
        const [layer] = stack.current.splice(index, 1);
        sync();
        layer.close();
        release(layer, after);
      },
      forget(id) {
        // Unmounted by its parent (cancel, save) or by a page change.
        const index = stack.current.findIndex((item) => item.id === id);
        if (index === -1) return;
        const [layer] = stack.current.splice(index, 1);
        sync();
        release(layer);
      },
      navigate(href, options) {
        const go = () => (options?.replace ? router.replace(href) : router.push(href));
        const message = options?.force ? null : guardMessage();
        if (!message) {
          if (stack.current.length) leaveAll(go);
          else go();
          return;
        }
        // Close modal layers (e.g. Spotlight) above the guard first, so "stay" returns to the form.
        const modals = stack.current.filter((layer) => !layer.guard && !layer.inline);
        const ask = () => setLeave({ message, proceed: () => leaveAll(go) });
        if (!modals.length) {
          ask();
          return;
        }
        stack.current = stack.current.filter((layer) => layer.guard || layer.inline);
        sync();
        for (const layer of modals) layer.close();
        const entries = modals.filter((layer) => !layer.popped).length;
        if (entries) {
          pending.current = ask;
          window.history.go(-entries);
        } else ask();
      },
      back(fallback) {
        const step = backStep(stack.current.length, historyIndex(), window.location.pathname, fallback);
        if (step.kind === "history") window.history.back();
        else if (step.kind === "replace") router.replace(step.href);
      },
      depth,
      panels,
    }),
    [depth, panels, sync, guardMessage, leaveAll, closeFrom, release, router],
  );

  // Telegram BackButton mirrors the same rule: visible for an open layer or any page but Home.
  const parent = backTarget(pathname);
  useEffect(() => {
    const app = telegram();
    if (!supports(app, "backButton") || !app?.BackButton) return;
    const button = app.BackButton;
    const visible = depth > 0 || parent !== null;
    const onBack = () => api.back();
    if (visible) {
      button.show();
      button.onClick(onBack);
    } else button.hide();
    return () => button.offClick(onBack);
  }, [depth, parent, api]);

  return (
    <Context.Provider value={api}>
      {children}
      {leave ? (
        <LeaveDialog
          message={leave.message}
          scoped={leave.scoped}
          onStay={() => setLeave(null)}
          onLeave={() => {
            const proceed = leave.proceed;
            setLeave(null);
            proceed();
          }}
        />
      ) : null}
    </Context.Provider>
  );
}

const EDITOR_MESSAGE = "تغییرات این فرم ذخیره نشده‌اند. فرم بدون ذخیره بسته شود؟";

function LeaveDialog({ message, scoped, onStay, onLeave }: { message: string; scoped?: boolean; onStay: () => void; onLeave: () => void }) {
  const box = useFocusTrap(true);
  const titleId = useId();
  return (
    <div className="overlay" role="presentation">
      <div ref={box} className="dialog card" role="alertdialog" aria-modal="true" aria-labelledby={titleId}>
        <h2 id={titleId}>تغییرات ذخیره نشده</h2>
        <p className="dialog-body">{message}</p>
        <div className="row end">
          <button type="button" className="button ghost" data-autofocus onClick={onStay}>
            ماندن و ادامهٔ ویرایش
          </button>
          <button type="button" className="button danger" onClick={onLeave}>
            {scoped ? "بستن بدون ذخیره" : "خروج بدون ذخیره"}
          </button>
        </div>
      </div>
    </div>
  );
}

export function useLayers(): LayerApi {
  const value = useContext(Context);
  if (!value) throw new Error("Layer context missing");
  return value;
}

// Registers an open transient layer; returns `dismiss` for UI-initiated closing.
export function useLayer(
  open: boolean,
  onClose: () => void,
  busy = false,
  options?: { id?: string; inline?: boolean },
): (after?: () => void) => void {
  const layers = useLayers();
  const ownId = useId();
  const id = options?.id ?? ownId;
  const inline = Boolean(options?.inline);
  const close = useRef(onClose);
  const blocked = useRef(busy);
  useEffect(() => {
    close.current = onClose;
    blocked.current = busy;
  }, [onClose, busy]);
  useEffect(() => {
    if (!open) return;
    layers.open({ id, close: () => close.current(), popped: false, canClose: () => !blocked.current, inline });
    return () => layers.forget(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- register once per open
  }, [open, id]);
  return useCallback((after?: () => void) => layers.dismiss(id, after), [layers, id]);
}

// While `dirty`, this page (or the enclosing editor/sheet) owns a guard entry: Back/Forward,
// Android Back, Telegram BackButton, in-app links and closing the editor ask before discarding.
// Clearing `dirty` releases the entry.
export function useLeaveGuard(dirty: boolean, message: string) {
  const layers = useLayers();
  const owner = useContext(OwnerContext);
  const id = useId();
  useEffect(() => {
    if (!dirty) return;
    layers.open({ id, close: () => undefined, popped: false, guard: message, owner });
    return () => layers.forget(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- register once per dirty period
  }, [dirty, id, message, owner]);
}

// An in-page editor (a form card opened from a list): it owns one history entry, so Back closes
// the editor and returns to the list it was opened from instead of leaving the page. Unsaved
// edits inside it ask first and "leave" closes only this editor. Mount it only while open.
export function Panel({ onClose, children }: { onClose: () => void; children: ReactNode }) {
  const id = useId();
  useLayer(true, onClose, false, { id, inline: true });
  return <OwnerContext.Provider value={id}>{children}</OwnerContext.Provider>;
}

// Back control for nested pages: same behaviour as browser and Telegram Back, never a new entry.
export function BackButton({ fallback, label, className }: { fallback?: string; label: string; className?: string }) {
  const layers = useLayers();
  return (
    <a
      href={fallback ?? "#"}
      data-back=""
      className={className}
      aria-label={label}
      onClick={(event) => {
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return;
        event.preventDefault();
        layers.back(fallback);
      }}
    >
      <Icon name="back" />
    </a>
  );
}

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

// Keeps Tab inside the layer and restores focus to the opener when it closes.
export function useFocusTrap(open: boolean) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const opener = document.activeElement as HTMLElement | null;
    const node = box.current;
    const initial = node?.querySelector<HTMLElement>("[data-autofocus]") ?? node?.querySelector<HTMLElement>(FOCUSABLE);
    initial?.focus({ preventScroll: true });
    const trap = (event: KeyboardEvent) => {
      if (event.key !== "Tab" || !node) return;
      const items = Array.from(node.querySelectorAll<HTMLElement>(FOCUSABLE)).filter((item) => item.offsetParent !== null);
      if (!items.length) return;
      const first = items[0];
      const last = items[items.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", trap);
    return () => {
      document.removeEventListener("keydown", trap);
      opener?.focus?.({ preventScroll: true });
    };
  }, [open]);
  return box;
}

// Bottom sheet on phones, centred panel on desktop. `full` gives a full-screen mobile layer.
export function Sheet({
  open,
  title,
  onClose,
  full,
  busy,
  children,
  footer,
  labelledBy,
}: {
  open: boolean;
  title: string;
  onClose: () => void;
  full?: boolean;
  // While busy (a mutation in flight) the sheet cannot be dismissed from its own controls.
  busy?: boolean;
  children: ReactNode;
  footer?: ReactNode;
  labelledBy?: string;
}) {
  const id = useId();
  const dismiss = useLayer(open, onClose, busy, { id });
  const box = useFocusTrap(open);
  const titleId = useId();
  if (!open) return null;
  const close = () => {
    if (!busy) dismiss();
  };
  return (
    <div className={`overlay sheet-overlay${full ? " full" : ""}`} role="presentation" onClick={close}>
      <div
        ref={box}
        className={`sheet${full ? " full" : ""}`}
        role="dialog"
        aria-modal="true"
        aria-labelledby={labelledBy ?? titleId}
        onClick={(event) => event.stopPropagation()}
      >
        {full ? null : <span className="sheet-grip" aria-hidden="true" />}
        <div className="sheet-head">
          <h2 id={titleId}>{title}</h2>
          <button type="button" className="icon-button" aria-label="بستن" onClick={close} disabled={busy}>
            <Icon name="close" />
          </button>
        </div>
        <div className="sheet-body">
          <OwnerContext.Provider value={id}>
            {children}
            {footer}
          </OwnerContext.Provider>
        </div>
      </div>
    </div>
  );
}
