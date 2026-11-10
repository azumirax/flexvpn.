// Appearance: Light (default, warm paper), Graphite Dark, or System. Pure helpers plus the self-contained
// boot script that sets `data-theme` before first paint (no flash). Presentation only; the
// preference is a non-sensitive per-device setting kept in localStorage.

export type ThemeMode = "light" | "dark" | "system";
export type Theme = "light" | "dark";

export const THEME_STORAGE_KEY = "flexos:theme";
export const THEME_MODES: readonly ThemeMode[] = ["light", "dark", "system"];

export const THEME_LABELS: Record<ThemeMode, string> = { light: "روشن", dark: "تیره (گرافیت)", system: "خودکار" };

// Page background per theme: also handed to Telegram's header/background and the browser's
// theme-color so system bars match the app.
export const THEME_BACKGROUND: Record<Theme, string> = { light: "#FAF9F6", dark: "#151515" };

export function parseMode(value: unknown): ThemeMode {
  return value === "dark" || value === "system" ? value : "light";
}

// System mode: inside Telegram the host colour scheme wins; elsewhere the OS preference.
export function resolveTheme(mode: ThemeMode, host: { telegram: Theme | null; prefersDark: boolean }): Theme {
  if (mode !== "system") return mode;
  if (host.telegram) return host.telegram;
  return host.prefersDark ? "dark" : "light";
}

// Relative luminance of "#rrggbb" (WCAG); null when malformed.
export function luminance(hex: string): number | null {
  const match = /^#?([0-9a-f]{6})$/i.exec(hex.trim());
  if (!match) return null;
  const channel = (offset: number) => {
    const value = Number.parseInt(match[1].slice(offset, offset + 2), 16) / 255;
    return value <= 0.03928 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * channel(0) + 0.7152 * channel(2) + 0.0722 * channel(4);
}

export function contrast(a: string, b: string): number | null {
  const la = luminance(a);
  const lb = luminance(b);
  if (la === null || lb === null) return null;
  return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
}

// Runs inline in <head> before the stylesheet paints, so it must be self-contained (it is
// serialized with Function#toString). Telegram's scheme is read from the WebApp object when the
// script already ran with real initData, else from the launch hash `tgWebAppThemeParams.bg_color`
// (presentation only; never used for identity).
export function bootTheme(storageKey: string): void {
  let mode = "light";
  try {
    const stored = window.localStorage.getItem(storageKey);
    if (stored === "dark" || stored === "system") mode = stored;
  } catch {
    // Storage unavailable (private mode, blocked): default Light.
  }
  let dark = mode === "dark";
  if (mode === "system") {
    let telegram: string | null = null;
    const app = (window as unknown as { Telegram?: { WebApp?: { initData?: string; colorScheme?: string } } }).Telegram?.WebApp;
    if (app && app.initData) telegram = app.colorScheme === "dark" ? "dark" : "light";
    if (!telegram) {
      const hash = window.location.hash;
      const at = hash.indexOf("tgWebAppThemeParams=");
      if (at >= 0) {
        try {
          const params = JSON.parse(decodeURIComponent(hash.slice(at + 20).split("&")[0])) as { bg_color?: string };
          const hex = /^#([0-9a-f]{6})$/i.exec(params.bg_color ?? "");
          if (hex) {
            const n = Number.parseInt(hex[1], 16);
            const brightness = ((n >> 16) & 255) * 0.299 + ((n >> 8) & 255) * 0.587 + (n & 255) * 0.114;
            telegram = brightness < 128 ? "dark" : "light";
          }
        } catch {
          // Malformed launch parameters: fall back to the OS preference.
        }
      }
    }
    dark = telegram ? telegram === "dark" : typeof window.matchMedia === "function" && window.matchMedia("(prefers-color-scheme: dark)").matches;
  }
  const root = document.documentElement;
  root.dataset.theme = dark ? "dark" : "light";
  root.dataset.themeMode = mode;
}

export const THEME_BOOT_SCRIPT = `(${bootTheme.toString()})(${JSON.stringify(THEME_STORAGE_KEY)});`;
