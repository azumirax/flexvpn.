"use client";

// Runtime integration for Android/iOS browsers and Telegram WebViews. Every optional Telegram
// method is gated by isVersionAtLeast *and* method presence; basic navigation never depends on it.
// Nothing here is authorization: identity and permissions come only from the server session.

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { keyboardInset, raisesKeyboard, TELEGRAM_FEATURES, versionAtLeast } from "../lib/platform";

type Handler = (payload?: { isStateStable?: boolean }) => void;

export interface TelegramWebApp {
  version?: string;
  platform?: string;
  colorScheme?: "light" | "dark";
  initData?: string;
  viewportStableHeight?: number;
  ready?: () => void;
  expand?: () => void;
  close?: () => void;
  isVersionAtLeast?: (version: string) => boolean;
  onEvent?: (event: string, handler: Handler) => void;
  offEvent?: (event: string, handler: Handler) => void;
  setHeaderColor?: (color: string) => void;
  setBackgroundColor?: (color: string) => void;
  enableClosingConfirmation?: () => void;
  disableClosingConfirmation?: () => void;
  BackButton?: { show: () => void; hide: () => void; onClick: (cb: () => void) => void; offClick: (cb: () => void) => void };
  HapticFeedback?: {
    notificationOccurred?: (type: "success" | "error" | "warning") => void;
    selectionChanged?: () => void;
  };
}

export function telegram(): TelegramWebApp | null {
  if (typeof window === "undefined") return null;
  const app = (window as unknown as { Telegram?: { WebApp?: TelegramWebApp } }).Telegram?.WebApp;
  // The script defines WebApp in ordinary browsers too; real Telegram contexts carry initData.
  return app && typeof app.initData === "string" && app.initData.length > 0 ? app : null;
}

export function supports(app: TelegramWebApp | null, feature: keyof typeof TELEGRAM_FEATURES): boolean {
  if (!app) return false;
  const required = TELEGRAM_FEATURES[feature];
  try {
    return typeof app.isVersionAtLeast === "function" ? app.isVersionAtLeast(required) : versionAtLeast(app.version, required);
  } catch {
    return false;
  }
}

// Return to the bot chat (Mini App close, available since the first WebApp version). Only offered
// inside a real Telegram host; ordinary browsers get instructions instead.
export function closeToBot(): boolean {
  const app = telegram();
  if (!app || typeof app.close !== "function") return false;
  try {
    app.close();
    return true;
  } catch {
    return false;
  }
}

export type Haptic = "success" | "error" | "warning" | "selection";

interface PlatformValue {
  inTelegram: boolean;
  keyboardOpen: boolean;
  haptic: (kind: Haptic) => void;
  // Reference-counted: Telegram's close confirmation stays on while any editor is dirty.
  guardClosing: (on: boolean) => void;
}

const Context = createContext<PlatformValue>({
  inTelegram: false,
  keyboardOpen: false,
  haptic: () => undefined,
  guardClosing: () => undefined,
});

export function usePlatform(): PlatformValue {
  return useContext(Context);
}

export function PlatformProvider({ children }: { children: ReactNode }) {
  const [inTelegram, setInTelegram] = useState(false);
  const [keyboardOpen, setKeyboardOpen] = useState(false);
  const guards = useRef(0);

  // Telegram host: record its scheme and apply the stable viewport height, updated only once a
  // resize settles to avoid thrashing.
  useEffect(() => {
    const app = telegram();
    if (!app) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- one-time host detection
    setInTelegram(true);
    const root = document.documentElement;
    root.dataset.host = "telegram";
    // Host colours follow the app theme (components/theme.tsx); only record the host scheme here.
    const paint = () => {
      root.dataset.hostTheme = app.colorScheme === "dark" ? "dark" : "light";
    };
    const resize: Handler = (payload) => {
      if (payload && payload.isStateStable === false) return;
      const height = app.viewportStableHeight;
      if (typeof height === "number" && height > 0) root.style.setProperty("--app-height", `${Math.round(height)}px`);
    };
    paint();
    resize();
    app.onEvent?.("themeChanged", paint);
    app.onEvent?.("viewportChanged", resize);
    return () => {
      app.offEvent?.("themeChanged", paint);
      app.offEvent?.("viewportChanged", resize);
      root.style.removeProperty("--app-height");
    };
  }, []);

  // Soft keyboard: Android may resize the layout viewport (resizes-content) while iOS only
  // shrinks the visual viewport. Both are folded into one data attribute and --kb inset.
  useEffect(() => {
    const root = document.documentElement;
    const viewport = window.visualViewport;
    let tallest = window.innerHeight;
    let frame = 0;
    let orientation = window.innerWidth > window.innerHeight;
    const measure = () => {
      frame = 0;
      const landscape = window.innerWidth > window.innerHeight;
      if (landscape !== orientation) {
        orientation = landscape;
        tallest = window.innerHeight;
      }
      tallest = Math.max(tallest, window.innerHeight);
      const inset = viewport ? keyboardInset(window.innerHeight, viewport.height, viewport.offsetTop) : 0;
      const shrunk = tallest - window.innerHeight >= 120;
      const open = raisesKeyboard(document.activeElement as HTMLElement | null) && (inset > 0 || shrunk);
      root.style.setProperty("--kb", `${open ? inset : 0}px`);
      if (open) root.dataset.keyboard = "open";
      else delete root.dataset.keyboard;
      setKeyboardOpen(open);
      if (open) {
        const active = document.activeElement as HTMLElement | null;
        const box = active?.getBoundingClientRect();
        const visible = viewport ? viewport.height : window.innerHeight;
        if (active && box && (box.bottom > visible - 8 || box.top < 0)) active.scrollIntoView({ block: "center" });
      }
    };
    const schedule = () => {
      if (!frame) frame = requestAnimationFrame(measure);
    };
    // Focus changes settle after the keyboard animation; measure again shortly after.
    const focus = () => {
      schedule();
      window.setTimeout(schedule, 350);
    };
    viewport?.addEventListener("resize", schedule);
    viewport?.addEventListener("scroll", schedule);
    window.addEventListener("resize", schedule);
    document.addEventListener("focusin", focus);
    document.addEventListener("focusout", focus);
    return () => {
      if (frame) cancelAnimationFrame(frame);
      viewport?.removeEventListener("resize", schedule);
      viewport?.removeEventListener("scroll", schedule);
      window.removeEventListener("resize", schedule);
      document.removeEventListener("focusin", focus);
      document.removeEventListener("focusout", focus);
      delete root.dataset.keyboard;
    };
  }, []);

  const haptic = useCallback((kind: Haptic) => {
    const app = telegram();
    if (!supports(app, "haptics")) return;
    try {
      if (kind === "selection") app?.HapticFeedback?.selectionChanged?.();
      else app?.HapticFeedback?.notificationOccurred?.(kind);
    } catch {
      // Optional feedback only.
    }
  }, []);

  const guardClosing = useCallback((on: boolean) => {
    guards.current = Math.max(0, guards.current + (on ? 1 : -1));
    const app = telegram();
    if (!supports(app, "closingConfirmation")) return;
    try {
      if (guards.current > 0) app?.enableClosingConfirmation?.();
      else app?.disableClosingConfirmation?.();
    } catch {
      // Unsupported on this client; beforeunload still protects browsers.
    }
  }, []);

  const value = useMemo(() => ({ inTelegram, keyboardOpen, haptic, guardClosing }), [inTelegram, keyboardOpen, haptic, guardClosing]);
  return <Context.Provider value={value}>{children}</Context.Provider>;
}
