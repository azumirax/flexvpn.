"use client";

// Transient layers (sheets, dialogs, Spotlight) and Back behaviour. Each open layer owns one
// history entry, so browser Back, the Android back gesture and Telegram's BackButton close the
// top layer first instead of leaving the Admin. Nested pages go back to their parent list.
// A dirty form registers a non-modal *guard* layer the same way: Back reaches the guard's entry
// first, the entry is restored and an in-app confirmation decides; "leave" performs exactly one
// real navigation, so Back can never loop.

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

import { parentPath } from "../lib/routes";
import { supports, telegram } from "./platform";
import { Icon } from "./icons";

interface Layer {
  id: string;
  close: () => void;
  // Set once the layer's history entry was consumed by Back, so closing does not go back twice.
  popped: boolean;
  path?: string;
  // False while a mutation is in flight: Back/Escape then keep the layer open.
  canClose?: () => boolean;
  // Unsaved-change guard: never modal (no scroll lock, no Escape); Back asks before leaving.
  guard?: string;
}

interface LayerApi {
  open: (layer: Layer) => void;
  // Close from the UI; `after` runs once the layer's history entry is gone (e.g. to navigate).
  dismiss: (id: string, after?: () => void) => void;
  forget: (id: string) => void;
  // In-app navigation that respects unsaved-change guards (asks first when one is active).
  // `force` (after a successful save) releases guards without asking.
  navigate: (href: string, options?: { replace?: boolean; force?: boolean }) => void;
  depth: number;
}

const Context = createContext<LayerApi | null>(null);
const KEY = "flexLayer";

function topLayerState(): string | null {
  const state = window.history.state as Record<string, unknown> | null;
  return typeof state?.[KEY] === "string" ? (state[KEY] as string) : null;
}

export function LayerProvider({ children }: { children: ReactNode }) {
  const stack = useRef<Layer[]>([]);
  const pending = useRef<(() => void) | null>(null);
  const [depth, setDepth] = useState(0);
  const [leave, setLeave] = useState<{ message: string; proceed: () => void } | null>(null);
  const router = useRouter();
  const pathname = usePathname();
  const visits = useRef(0);
  const leaving = useRef(leave);
  useEffect(() => {
    leaving.current = leave;
  }, [leave]);

  const sync = useCallback(() => {
    setDepth(stack.current.length);
    document.documentElement.classList.toggle("scroll-locked", stack.current.some((layer) => !layer.guard));
  }, []);

  const guardMessage = useCallback(() => [...stack.current].reverse().find((layer) => layer.guard)?.guard ?? null, []);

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

  useEffect(() => {
    visits.current += 1;
  }, [pathname]);

  useEffect(() => {
    const pop = () => {
      const top = stack.current[stack.current.length - 1];
      if (top && topLayerState() !== top.id && top.canClose && !top.canClose()) {
        window.history.pushState({ ...(window.history.state ?? {}), [KEY]: top.id }, "");
        return;
      }
      if (top?.guard && topLayerState() !== top.id && !pending.current) {
        // Back reached a dirty form: restore its entry and ask. Leaving goes one page back
        // (or to the parent list when this page was opened directly).
        window.history.pushState({ ...(window.history.state ?? {}), [KEY]: top.id }, "");
        setLeave({
          message: top.guard,
          proceed: () => {
            const parent = parentPath(window.location.pathname);
            if (visits.current > 1) leaveAll(() => undefined, 1);
            else leaveAll(() => (parent ? router.replace(parent) : undefined));
          },
        });
        return;
      }
      if (top && topLayerState() !== top.id) {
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
      if (!top || top.guard) return;
      event.preventDefault();
      if (top.canClose && !top.canClose()) return;
      window.history.back();
    };
    // In-app links while a form is dirty: ask first, then navigate once.
    const click = (event: MouseEvent) => {
      const message = guardMessage();
      if (!message || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey) return;
      const anchor = (event.target as HTMLElement | null)?.closest?.("a[href]");
      const href = anchor?.getAttribute("href") ?? "";
      if (!anchor || anchor.getAttribute("target") === "_blank" || !href.startsWith("/") || href === window.location.pathname) return;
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
  }, [sync, guardMessage, leaveAll, router]);

  const api = useMemo<LayerApi>(
    () => ({
      open(layer) {
        if (stack.current.some((item) => item.id === layer.id)) return;
        layer.path = window.location.pathname;
        stack.current.push(layer);
        window.history.pushState({ ...(window.history.state ?? {}), [KEY]: layer.id }, "");
        sync();
      },
      dismiss(id, after) {
        const index = stack.current.findIndex((item) => item.id === id);
        if (index === -1) {
          after?.();
          return;
        }
        const [layer] = stack.current.splice(index, 1);
        sync();
        layer.close();
        if (!layer.popped && topLayerState() === id) {
          pending.current = after ?? null;
          window.history.back();
        } else after?.();
      },
      forget(id) {
        // Unmounted by its parent (cancel) or by a page change. Its history entry is consumed only
        // while it is still current on the same page; after a navigation, going back would undo it.
        const index = stack.current.findIndex((item) => item.id === id);
        if (index === -1) return;
        const [layer] = stack.current.splice(index, 1);
        sync();
        if (!layer.popped && topLayerState() === id && window.location.pathname === layer.path) window.history.back();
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
        const modals = stack.current.filter((layer) => !layer.guard);
        const ask = () => setLeave({ message, proceed: () => leaveAll(go) });
        if (!modals.length) {
          ask();
          return;
        }
        stack.current = stack.current.filter((layer) => layer.guard);
        sync();
        for (const layer of modals) layer.close();
        const entries = modals.filter((layer) => !layer.popped).length;
        if (entries) {
          pending.current = ask;
          window.history.go(-entries);
        } else ask();
      },
      depth,
    }),
    [depth, sync, guardMessage, leaveAll, router],
  );

  // Telegram BackButton mirrors the same rule: visible for an open layer or a nested page.
  const parent = parentPath(pathname);
  useEffect(() => {
    const app = telegram();
    if (!supports(app, "backButton") || !app?.BackButton) return;
    const button = app.BackButton;
    const visible = depth > 0 || parent !== null;
    const onBack = () => {
      if (stack.current.length) window.history.back();
      else if (parent) {
        if (visits.current > 1) window.history.back();
        else router.replace(parent);
      }
    };
    if (visible) {
      button.show();
      button.onClick(onBack);
    } else button.hide();
    return () => button.offClick(onBack);
  }, [depth, parent, router]);

  return (
    <Context.Provider value={api}>
      {children}
      {leave ? (
        <LeaveDialog
          message={leave.message}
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

function LeaveDialog({ message, onStay, onLeave }: { message: string; onStay: () => void; onLeave: () => void }) {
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
            خروج بدون ذخیره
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
export function useLayer(open: boolean, onClose: () => void, busy = false): (after?: () => void) => void {
  const layers = useLayers();
  const id = useId();
  const close = useRef(onClose);
  const blocked = useRef(busy);
  useEffect(() => {
    close.current = onClose;
    blocked.current = busy;
  }, [onClose, busy]);
  useEffect(() => {
    if (!open) return;
    layers.open({ id, close: () => close.current(), popped: false, canClose: () => !blocked.current });
    return () => layers.forget(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- register once per open
  }, [open, id]);
  return useCallback((after?: () => void) => layers.dismiss(id, after), [layers, id]);
}

// While `dirty`, this page owns a guard entry: Back/Forward, Android Back, Telegram BackButton
// and in-app links ask before discarding edits. Clearing `dirty` releases the entry.
export function useLeaveGuard(dirty: boolean, message: string) {
  const layers = useLayers();
  const id = useId();
  useEffect(() => {
    if (!dirty) return;
    layers.open({ id, close: () => undefined, popped: false, guard: message });
    return () => layers.forget(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- register once per dirty period
  }, [dirty, id, message]);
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
  const dismiss = useLayer(open, onClose, busy);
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
          {children}
          {footer}
        </div>
      </div>
    </div>
  );
}
