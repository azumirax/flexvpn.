"use client";

// Transient layers (sheets, dialogs, Spotlight) and Back behaviour. Each open layer owns one
// history entry, so browser Back, the Android back gesture and Telegram's BackButton close the
// top layer first instead of leaving the Admin. Nested pages go back to their parent list.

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
}

interface LayerApi {
  open: (layer: Layer) => void;
  // Close from the UI; `after` runs once the layer's history entry is gone (e.g. to navigate).
  dismiss: (id: string, after?: () => void) => void;
  forget: (id: string) => void;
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
  const router = useRouter();
  const pathname = usePathname();
  const visits = useRef(0);

  const sync = useCallback(() => {
    setDepth(stack.current.length);
    document.documentElement.classList.toggle("scroll-locked", stack.current.length > 0);
  }, []);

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
      if (event.key !== "Escape" || !stack.current.length) return;
      event.preventDefault();
      const top = stack.current[stack.current.length - 1];
      if (top.canClose && !top.canClose()) return;
      window.history.back();
    };
    window.addEventListener("popstate", pop);
    document.addEventListener("keydown", escape);
    return () => {
      window.removeEventListener("popstate", pop);
      document.removeEventListener("keydown", escape);
    };
  }, [sync]);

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
      depth,
    }),
    [depth, sync],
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

  return <Context.Provider value={api}>{children}</Context.Provider>;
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
