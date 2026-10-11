// Cross-platform runtime helpers (Android/iOS browsers and Telegram WebViews). Pure functions;
// the React integration lives in components/platform.tsx. Capabilities are feature-detected,
// never inferred from user-agent strings.

// Telegram WebApp API versions are dotted numbers ("6.1", "8.0"); missing means oldest.
export function versionAtLeast(current: string | undefined, required: string): boolean {
  const have = (current ?? "6.0").split(".").map((part) => Number.parseInt(part, 10) || 0);
  const need = required.split(".").map((part) => Number.parseInt(part, 10) || 0);
  for (let index = 0; index < Math.max(have.length, need.length); index += 1) {
    const a = have[index] ?? 0;
    const b = need[index] ?? 0;
    if (a !== b) return a > b;
  }
  return true;
}

// Bot API versions that introduced the optional methods we use.
export const TELEGRAM_FEATURES = {
  backButton: "6.1",
  headerColor: "6.1",
  haptics: "6.1",
  closingConfirmation: "6.2",
  safeArea: "8.0",
} as const;

// Height of the on-screen keyboard (or other overlay) hiding the bottom of the layout viewport.
// Browser toolbars also change the visual viewport by a few dozen pixels; below the threshold
// the change is treated as chrome, not a keyboard, so layout does not jump.
export const KEYBOARD_THRESHOLD = 120;

export function keyboardInset(layoutHeight: number, visualHeight: number, offsetTop: number): number {
  if (![layoutHeight, visualHeight, offsetTop].every(Number.isFinite)) return 0;
  const hidden = Math.round(layoutHeight - visualHeight - offsetTop);
  return hidden >= KEYBOARD_THRESHOLD ? hidden : 0;
}

// An editable control raises the soft keyboard; buttons/checkboxes do not.
export function raisesKeyboard(element: { tagName?: string; type?: string; isContentEditable?: boolean } | null): boolean {
  if (!element) return false;
  if (element.isContentEditable) return true;
  const tag = (element.tagName ?? "").toUpperCase();
  if (tag === "TEXTAREA") return true;
  if (tag !== "INPUT") return false;
  return !["button", "checkbox", "radio", "range", "color", "file", "submit", "reset", "image", "hidden"].includes(
    (element.type ?? "text").toLowerCase(),
  );
}

// Brand colours handed to Telegram so the host header/background never contrasts with the app.
export const HOST_COLORS = { header: "#F5F9FC", background: "#F5F9FC" } as const;
