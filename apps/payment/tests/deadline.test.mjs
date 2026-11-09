// Issue #89: at the payment deadline the page stops presenting the window as open and asks the
// server once, retrying with bounded backoff; never a refresh loop. Fake timers, no network.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import { DEADLINE_GRACE_MS, DEADLINE_RETRY_MS, watchDeadline, windowClosing } from "../app/deadline.ts";

// windowClosing: only a window the last answer still offered, once its time is up.
assert.equal(windowClosing({ status: "awaiting_evidence", normal_receipt_allowed: true, remainingSeconds: 5 }), false);
assert.equal(windowClosing({ status: "awaiting_evidence", normal_receipt_allowed: true, remainingSeconds: 0 }), true);
assert.equal(windowClosing({ status: "awaiting_evidence", normal_receipt_allowed: true, remainingSeconds: -3 }), true);
assert.equal(windowClosing({ status: "awaiting_evidence", normal_receipt_allowed: false, remainingSeconds: -3 }), true);
assert.equal(windowClosing({ status: "rejected", normal_receipt_allowed: true, remainingSeconds: -1 }), true);
assert.equal(windowClosing({ status: "evidence_submitted", normal_receipt_allowed: true, remainingSeconds: -1 }), true);
// Server-decided states are never second-guessed.
for (const status of ["expired", "accepted", "cash_credited", "cancelled", "rejected", "evidence_submitted"]) {
  assert.equal(windowClosing({ status, normal_receipt_allowed: false, remainingSeconds: -60 }), false, status);
}

function clock() {
  let now = 0;
  let seq = 0;
  const timers = new Map();
  return {
    setTimer: (callback, ms) => {
      const id = ++seq;
      timers.set(id, { at: now + ms, callback });
      return id;
    },
    clearTimer: (id) => timers.delete(id),
    pending: () => timers.size,
    async advance(ms) {
      const end = now + ms;
      for (;;) {
        const next = [...timers.entries()].sort((a, b) => a[1].at - b[1].at)[0];
        if (!next || next[1].at > end) break;
        timers.delete(next[0]);
        now = next[1].at;
        next[1].callback();
        await new Promise((resolve) => setImmediate(resolve));
      }
      now = end;
    },
  };
}

// One refresh right after the deadline (plus grace); success ends it.
{
  const c = clock();
  let calls = 0;
  watchDeadline({ msUntilDeadline: 10_000, refresh: async () => { calls += 1; }, setTimer: c.setTimer, clearTimer: c.clearTimer });
  await c.advance(10_000 + DEADLINE_GRACE_MS - 1);
  assert.equal(calls, 0);
  await c.advance(1);
  assert.equal(calls, 1);
  await c.advance(10 * 60_000);
  assert.equal(calls, 1, "no loop after success");
  assert.equal(c.pending(), 0);
}

// Already past (e.g. reopened from a banking app): refresh at once.
{
  const c = clock();
  let calls = 0;
  watchDeadline({ msUntilDeadline: -30_000, refresh: async () => { calls += 1; }, setTimer: c.setTimer, clearTimer: c.clearTimer });
  await c.advance(DEADLINE_GRACE_MS);
  assert.equal(calls, 1);
}

// Network failures retry with bounded backoff, one request at a time, then stop.
{
  const c = clock();
  let calls = 0;
  let inFlight = 0;
  const failures = [];
  watchDeadline({
    msUntilDeadline: 0,
    refresh: async () => {
      calls += 1;
      inFlight += 1;
      assert.equal(inFlight, 1);
      await Promise.resolve();
      inFlight -= 1;
      throw new TypeError("offline");
    },
    onAttemptFailed: (attempt) => failures.push(attempt),
    setTimer: c.setTimer,
    clearTimer: c.clearTimer,
  });
  await c.advance(60 * 60_000);
  assert.equal(calls, 1 + DEADLINE_RETRY_MS.length);
  assert.deepEqual(failures, Array.from({ length: calls }, (_, i) => i + 1));
  assert.equal(c.pending(), 0);
}

// A retry that succeeds stops the backoff.
{
  const c = clock();
  let calls = 0;
  watchDeadline({
    msUntilDeadline: 0,
    refresh: async () => {
      calls += 1;
      if (calls < 3) throw new TypeError("offline");
    },
    setTimer: c.setTimer,
    clearTimer: c.clearTimer,
  });
  await c.advance(60 * 60_000);
  assert.equal(calls, 3);
}

// A fatal error (expired payment session) is not retried.
{
  const c = clock();
  let calls = 0;
  class Fatal extends Error {}
  watchDeadline({
    msUntilDeadline: 0,
    refresh: async () => { calls += 1; throw new Fatal(); },
    isFatal: (error) => error instanceof Fatal,
    setTimer: c.setTimer,
    clearTimer: c.clearTimer,
  });
  await c.advance(60 * 60_000);
  assert.equal(calls, 1);
}

// stop() cancels the pending refresh (unmount, or the deadline changed).
{
  const c = clock();
  let calls = 0;
  const stop = watchDeadline({ msUntilDeadline: 5000, refresh: async () => { calls += 1; }, setTimer: c.setTimer, clearTimer: c.clearTimer });
  stop();
  await c.advance(60_000);
  assert.equal(calls, 0);
  assert.equal(c.pending(), 0);
}

// The page wiring: started once per deadline value (no loop), stale details hidden, no copy or
// normal receipt on stale eligibility, late receipts unaffected.
const page = readFileSync(new URL("../app/page.tsx", import.meta.url), "utf8");
assert.match(page, /\}, \[deadline, offered, refresh\]\);/);
assert.match(page, /isFatal: \(caught\) => caught instanceof SessionExpired/);
assert.match(page, /const showDetails = Boolean\(\s*checkout &&\s*!gate &&\s*!closing &&/);
assert.match(page, /const canUpload = Boolean\(checkout\?\.normal_receipt_allowed && !gate && !closing\);/);
assert.match(page, /!error &&\s*!closing &&\s*checkout\?\.normal_receipt_allowed/);
assert.match(page, /if \(!lateOnly && closedNow\(\)\)/);
assert.match(page, /const lateUpload = Boolean\(\s*checkout\?\.status === "expired" && checkout\.late_claimed && checkout\.late_payment_applicable,/);

console.log("payment deadline: ok");
