// Re-check the payment when the customer comes back (P5-X10), e.g. from a banking app.
// Coming back is never evidence of a deposit: it only asks the server for the current
// verified state, at most once per `minIntervalMs`, never two requests at a time.

export type ResumeTarget = {
  addEventListener(type: string, listener: () => void): void;
  removeEventListener(type: string, listener: () => void): void;
};

export type TelegramEvents = {
  onEvent?: (type: string, listener: () => void) => void;
  offEvent?: (type: string, listener: () => void) => void;
};

export type ResumeOptions = {
  refresh: () => Promise<void>;
  isVisible: () => boolean;
  windowTarget: ResumeTarget;
  documentTarget: ResumeTarget;
  telegram?: TelegramEvents;
  minIntervalMs?: number;
  now?: () => number;
};

export const RESUME_MIN_INTERVAL_MS = 3000;

export function watchResume(options: ResumeOptions): () => void {
  const minInterval = options.minIntervalMs ?? RESUME_MIN_INTERVAL_MS;
  const now = options.now ?? Date.now;
  let last = -Infinity;
  let inFlight = false;
  let stopped = false;

  const check = () => {
    if (stopped || inFlight || !options.isVisible() || now() - last < minInterval) return;
    inFlight = true;
    last = now();
    options
      .refresh()
      .catch(() => undefined) // the regular poll and the page's error state report failures
      .finally(() => {
        inFlight = false;
      });
  };

  options.documentTarget.addEventListener("visibilitychange", check);
  options.windowTarget.addEventListener("focus", check);
  options.windowTarget.addEventListener("pageshow", check);
  // Telegram Mini Apps (Bot API 8.0+) report the app returning to the foreground.
  options.telegram?.onEvent?.("activated", check);
  return () => {
    stopped = true;
    options.documentTarget.removeEventListener("visibilitychange", check);
    options.windowTarget.removeEventListener("focus", check);
    options.windowTarget.removeEventListener("pageshow", check);
    options.telegram?.offEvent?.("activated", check);
  };
}
