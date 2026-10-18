// P5-X10: returning to the payment page re-checks the server state, throttled, no overlap.
import assert from "node:assert/strict";

import { watchResume } from "../app/resume.ts";

function target() {
  const listeners = new Map();
  return {
    listeners,
    addEventListener(type, fn) {
      listeners.set(type, fn);
    },
    removeEventListener(type) {
      listeners.delete(type);
    },
    fire(type) {
      listeners.get(type)?.();
    },
  };
}

const win = target();
const doc = target();
const telegram = { handlers: new Map(), onEvent(t, f) { this.handlers.set(t, f); }, offEvent(t) { this.handlers.delete(t); } };
let clock = 0;
let visible = true;
let calls = 0;
let release;
const stop = watchResume({
  refresh: () => {
    calls += 1;
    return new Promise((resolve) => (release = resolve));
  },
  isVisible: () => visible,
  windowTarget: win,
  documentTarget: doc,
  telegram,
  now: () => clock,
});

doc.fire("visibilitychange");
win.fire("focus"); // same return: no second request while the first is in flight
assert.equal(calls, 1);
release();
await new Promise((resolve) => setTimeout(resolve, 0));
clock = 1000;
telegram.handlers.get("activated")();
assert.equal(calls, 1, "throttled within 3 s");
clock = 3500;
visible = false;
win.fire("pageshow");
assert.equal(calls, 1, "a hidden page does not poll");
visible = true;
win.fire("pageshow");
assert.equal(calls, 2);
release();
await new Promise((resolve) => setTimeout(resolve, 0));
stop();
clock = 10_000;
doc.fire("visibilitychange");
assert.equal(calls, 2, "listeners removed on unmount");
assert.equal(win.listeners.size + doc.listeners.size + telegram.handlers.size, 0);

// A failed refresh frees the guard for the next return.
let failing = 0;
const stop2 = watchResume({
  refresh: async () => {
    failing += 1;
    throw new Error("network");
  },
  isVisible: () => true,
  windowTarget: target(),
  documentTarget: doc,
  now: () => clock,
});
doc.fire("visibilitychange");
await new Promise((resolve) => setTimeout(resolve, 0));
clock += 3001;
doc.fire("visibilitychange");
assert.equal(failing, 2);
stop2();
console.log("payment resume refresh: ok");
