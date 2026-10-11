"use client";

// Applies the appearance preference: Light (default), Graphite Dark or System (Telegram's host
// scheme inside Telegram, otherwise the OS). The boot script in <head> already set the initial
// theme before paint; this keeps it in sync with live changes and paints Telegram's header and
// background (Bot API 6.1+, feature-detected) and the browser theme-color to match.

import { createContext, useCallback, useContext, useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";

import { parseMode, resolveTheme, THEME_BACKGROUND, THEME_LABELS, THEME_MODES, THEME_STORAGE_KEY, type Theme, type ThemeMode } from "../lib/theme";
import { Icon } from "./icons";
import { supports, telegram } from "./platform";

interface ThemeValue {
  mode: ThemeMode;
  theme: Theme;
  setMode: (mode: ThemeMode) => void;
}

const Context = createContext<ThemeValue>({ mode: "light", theme: "light", setMode: () => undefined });

export function useTheme(): ThemeValue {
  return useContext(Context);
}

function readStored(): ThemeMode {
  try {
    return parseMode(window.localStorage.getItem(THEME_STORAGE_KEY));
  } catch {
    return "light";
  }
}

function telegramScheme(): Theme | null {
  const app = telegram();
  return app ? (app.colorScheme === "dark" ? "dark" : "light") : null;
}

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [mode, setModeState] = useState<ThemeMode>("light");
  const [theme, setTheme] = useState<Theme>("light");
  const current = useRef<ThemeMode>("light");

  const apply = useCallback(() => {
    const root = document.documentElement;
    const media = typeof window.matchMedia === "function" ? window.matchMedia("(prefers-color-scheme: dark)") : null;
    const resolved = resolveTheme(current.current, { telegram: telegramScheme(), prefersDark: Boolean(media?.matches) });
    root.dataset.theme = resolved;
    root.dataset.themeMode = current.current;
    setModeState(current.current);
    setTheme(resolved);
    document.querySelector('meta[name="theme-color"]')?.setAttribute("content", THEME_BACKGROUND[resolved]);
    const app = telegram();
    if (supports(app, "headerColor")) {
      try {
        app?.setHeaderColor?.(THEME_BACKGROUND[resolved]);
        app?.setBackgroundColor?.(THEME_BACKGROUND[resolved]);
      } catch {
        // Older clients may reject custom colours; the page keeps its own theme.
      }
    }
  }, []);

  useEffect(() => {
    current.current = readStored();
    apply();
    const media = typeof window.matchMedia === "function" ? window.matchMedia("(prefers-color-scheme: dark)") : null;
    // Another tab changed the preference.
    const storage = (event: StorageEvent) => {
      if (event.key !== THEME_STORAGE_KEY) return;
      current.current = parseMode(event.newValue);
      apply();
    };
    media?.addEventListener?.("change", apply);
    const app = telegram();
    app?.onEvent?.("themeChanged", apply);
    window.addEventListener("storage", storage);
    return () => {
      media?.removeEventListener?.("change", apply);
      app?.offEvent?.("themeChanged", apply);
      window.removeEventListener("storage", storage);
    };
  }, [apply]);

  const setMode = useCallback(
    (next: ThemeMode) => {
      current.current = next;
      try {
        window.localStorage.setItem(THEME_STORAGE_KEY, next);
      } catch {
        // Not persisted (storage blocked); still applied for this session.
      }
      apply();
    },
    [apply],
  );

  const value = useMemo(() => ({ mode, theme, setMode }), [mode, theme, setMode]);
  return <Context.Provider value={value}>{children}</Context.Provider>;
}

const ICONS: Record<ThemeMode, "sun" | "moon" | "auto"> = { light: "sun", dark: "moon", system: "auto" };

// Segmented radio group; arrow keys move between options (RTL-aware via native radios).
export function ThemeSwitcher() {
  const { mode, theme, setMode } = useTheme();
  const name = useId();
  return (
    <fieldset className="theme-switch">
      <legend>ظاهر</legend>
      <div className="segmented" role="radiogroup" aria-label="ظاهر برنامه">
        {THEME_MODES.map((option) => (
          <label key={option} className="segment" data-checked={mode === option}>
            <input type="radio" name={name} value={option} checked={mode === option} onChange={() => setMode(option)} />
            <Icon name={ICONS[option]} size={18} />
            <span>{THEME_LABELS[option]}</span>
          </label>
        ))}
      </div>
      {mode === "system" ? (
        <p className="muted">فعلاً {theme === "dark" ? "تیره" : "روشن"} — داخل تلگرام از تم تلگرام و در مرورگر از تنظیم دستگاه پیروی می‌کند.</p>
      ) : null}
    </fieldset>
  );
}
