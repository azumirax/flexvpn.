// Payment deadline on the client (Issue #89). The server alone decides whether a payment is
// still open; the page only stops presenting a window that may have closed and asks the server
// at once. Pure logic, unit-tested in tests/deadline.test.mjs.

/** Ask the server this long after the displayed deadline, so its clock has passed it too. */
export const DEADLINE_GRACE_MS = 750;
/** Backoff after a failed status refresh at the deadline; then the regular poll takes over. */
export const DEADLINE_RETRY_MS = [2000, 4000, 8000, 15000, 30000] as const;

export type PaymentWindowInput = {
  status: string;
  normal_receipt_allowed: boolean;
  remainingSeconds: number;
};

/**
 * Whether the page must treat the payment window as closed although the last server answer
 * still offered it: the displayed deadline has passed and no newer server state arrived yet.
 * Then the amount and card are not presented for a new transfer, nothing is copied and no
 * normal receipt is sent until the server answers.
 */
export function windowClosing(input: PaymentWindowInput): boolean {
  const offered = input.normal_receipt_allowed || input.status === "awaiting_evidence";
  return offered && input.remainingSeconds <= 0;
}

export type DeadlineOptions = {
  /** Milliseconds from now (server-corrected) until the deadline; ≤ 0 means already passed. */
  msUntilDeadline: number;
  refresh: () => Promise<void>;
  /** A failure that must not be retried, e.g. an expired payment session. */
  isFatal?: (error: unknown) => boolean;
  onAttemptFailed?: (attempt: number, error: unknown) => void;
  setTimer?: (callback: () => void, ms: number) => unknown;
  clearTimer?: (handle: unknown) => void;
  retryMs?: readonly number[];
  graceMs?: number;
};

/**
 * One authoritative refresh when the deadline is reached, retried with bounded backoff on
 * failure. Never more than one request at a time and never a loop: a caller starts it once per
 * deadline value. Returns `stop`.
 */
export function watchDeadline(options: DeadlineOptions): () => void {
  const setTimer = options.setTimer ?? ((callback: () => void, ms: number) => setTimeout(callback, ms));
  const clearTimer = options.clearTimer ?? ((handle: unknown) => clearTimeout(handle as ReturnType<typeof setTimeout>));
  const retryMs = options.retryMs ?? DEADLINE_RETRY_MS;
  const grace = options.graceMs ?? DEADLINE_GRACE_MS;
  let stopped = false;
  let handle: unknown = null;
  let attempt = 0;

  const run = () => {
    handle = null;
    if (stopped) return;
    attempt += 1;
    options.refresh().then(
      () => undefined,
      (error: unknown) => {
        if (stopped) return;
        options.onAttemptFailed?.(attempt, error);
        if (options.isFatal?.(error)) return;
        const delay = retryMs[attempt - 1];
        if (delay !== undefined) handle = setTimer(run, delay);
      },
    );
  };

  handle = setTimer(run, Math.max(0, options.msUntilDeadline) + grace);
  return () => {
    stopped = true;
    if (handle !== null) clearTimer(handle);
  };
}
