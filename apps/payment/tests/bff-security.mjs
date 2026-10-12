import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import http from "node:http";

const checkoutToken = "p".repeat(43);
const credential = `fvps_${"s".repeat(43)}`;
let checkoutUnauthorized = false;
const observed = { sessions: [], checkouts: [], receipts: [], actions: [], icons: [] };

async function body(request) {
  const chunks = [];
  for await (const chunk of request) chunks.push(chunk);
  return Buffer.concat(chunks);
}

const backend = http.createServer(async (request, response) => {
  if (request.url === "/customer/payment/session" && request.method === "POST") {
    const payload = JSON.parse((await body(request)).toString("utf8"));
    observed.sessions.push(payload);
    response.writeHead(payload.checkout === checkoutToken ? 200 : 401, {
      "content-type": "application/json",
    });
    response.end(
      JSON.stringify({
        credential,
        expires_at: new Date(Date.now() + 600_000).toISOString(),
      }),
    );
    return;
  }
  if (request.url === "/customer/payment/checkout" && request.method === "GET") {
    observed.checkouts.push(request.headers.authorization);
    if (checkoutUnauthorized) {
      response.writeHead(401, { "content-type": "application/json" });
      response.end(JSON.stringify({ detail: "private backend error" }));
      return;
    }
    response.writeHead(200, { "content-type": "application/json" });
    response.end(
      JSON.stringify({
        status: "awaiting_evidence",
        bank_name: "بانک آزمایشی",
        destination_kind: "card",
        recipient_name: "گیرنده آزمایشی",
        destination_copy_value: "0000000000000001",
        payable_amount_rial: 500050,
        payable_amount_toman: 50005,
        exact_amount_toman: "50005",
        rial_copy_value: "500050",
        toman_copy_value: "50005",
        deadline: new Date(Date.now() + 600_000).toISOString(),
        server_now: new Date().toISOString(),
        normal_receipt_allowed: true,
        late_payment_applicable: false,
      }),
    );
    return;
  }
  const actions = {
    "/customer/payment/acknowledge": { required: true, seconds: 5, remaining_seconds: 0, acknowledged: true },
    "/customer/payment/late-claim": { late_claimed: true },
    "/customer/payment/support": { reference: "r".repeat(24) },
  };
  if (request.url in actions && request.method === "POST") {
    observed.actions.push({ path: request.url, authorization: request.headers.authorization });
    response.writeHead(200, { "content-type": "application/json" });
    response.end(JSON.stringify(actions[request.url]));
    return;
  }
  if (request.url === "/customer/payment/bank-icon" && request.method === "GET") {
    observed.icons.push(request.headers.authorization);
    response.writeHead(200, { "content-type": "text/html" });
    response.end("<script>not an image</script>");
    return;
  }
  if (
    (request.url === "/customer/payment/receipt" || request.url === "/customer/payment/late-receipt") &&
    request.method === "POST"
  ) {
    observed.receipts.push({
      authorization: request.headers.authorization,
      idempotency: request.headers["idempotency-key"],
      contentType: request.headers["content-type"],
      body: await body(request),
    });
    response.writeHead(200, { "content-type": "application/json" });
    response.end(
      JSON.stringify({
        id: "00000000-0000-0000-0000-000000000001",
        submission_type: "normal",
        content_type: "application/pdf",
        byte_size: 14,
        checksum_sha256: "0".repeat(64),
        created_at: new Date().toISOString(),
      }),
    );
    return;
  }
  response.writeHead(404).end();
});

await new Promise((resolve) => backend.listen(0, "127.0.0.1", resolve));
const backendAddress = backend.address();
assert.equal(typeof backendAddress, "object");

// `next dev` writes AGENTS.md/CLAUDE.md into the app when it detects an AI coding agent from these
// variables; tests must never modify the working tree, so the child process does not inherit them.
const AGENT_ENV = /^(AI_AGENT|ANTIGRAVITY_AGENT|AUGMENT_AGENT|CLAUDECODE|CLAUDE_CODE.*|CODEX_.*|COPILOT_.*|CURSOR_.*|GEMINI_CLI|OPENCODE_CLIENT|REPL_ID)$/;
const childEnv = Object.fromEntries(Object.entries(process.env).filter(([name]) => !AGENT_ENV.test(name)));
const nextPort = 3102;
const nextProcess = spawn(
  process.execPath,
  ["../../node_modules/next/dist/bin/next", "dev", "--hostname", "127.0.0.1", "--port", String(nextPort)],
  {
    cwd: process.cwd(),
    env: {
      ...childEnv,
      FLEXVPN_API_INTERNAL_URL: `http://127.0.0.1:${backendAddress.port}`,
      NEXT_TELEMETRY_DISABLED: "1",
    },
    stdio: ["ignore", "pipe", "pipe"],
  },
);

let nextOutput = "";
nextProcess.stdout.on("data", (chunk) => {
  nextOutput = (nextOutput + chunk.toString()).slice(-8000);
});
nextProcess.stderr.on("data", (chunk) => {
  nextOutput = (nextOutput + chunk.toString()).slice(-8000);
});

const origin = `http://127.0.0.1:${nextPort}`;
try {
  let ready = false;
  for (let attempt = 0; attempt < 60; attempt += 1) {
    try {
      const response = await fetch(`${origin}/health`);
      if (response.ok) {
        ready = true;
        break;
      }
    } catch {}
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
  assert.equal(ready, true, `Next.js did not start:\n${nextOutput}`);

  const sameOriginHeaders = { Origin: origin, "Sec-Fetch-Site": "same-origin" };
  const session = await fetch(`${origin}/api/session`, {
    method: "POST",
    headers: { ...sameOriginHeaders, "Content-Type": "application/json" },
    body: JSON.stringify({ init_data: "signed-telegram-proof", checkout: checkoutToken }),
  });
  assert.equal(session.status, 200);
  const sessionText = await session.text();
  assert.equal(sessionText.includes(credential), false);
  const setCookie = session.headers.get("set-cookie") ?? "";
  assert.match(setCookie, /__Host-flexvpn_payment_session=/);
  assert.match(setCookie, /HttpOnly/i);
  assert.match(setCookie, /Secure/i);
  assert.match(setCookie, /SameSite=Strict/i);
  assert.match(setCookie, /Path=\//i);
  const cookie = setCookie.split(";", 1)[0];
  assert.deepEqual(observed.sessions, [
    { init_data: "signed-telegram-proof", checkout: checkoutToken },
  ]);

  const checkout = await fetch(`${origin}/api/checkout?checkout=${"x".repeat(43)}`, {
    headers: { Cookie: cookie },
  });
  assert.equal(checkout.status, 200);
  assert.equal((await checkout.text()).includes(credential), false);
  assert.deepEqual(observed.checkouts, [`Bearer ${credential}`]);

  const receiptBytes = Buffer.from("%PDF-synthetic");
  const receipt = await fetch(`${origin}/api/receipt`, {
    method: "POST",
    headers: {
      ...sameOriginHeaders,
      Cookie: cookie,
      "Content-Type": "application/pdf",
      "Idempotency-Key": "bff-security-receipt",
    },
    body: receiptBytes,
  });
  assert.equal(receipt.status, 200);
  assert.equal((await receipt.text()).includes(credential), false);
  assert.equal(observed.receipts.length, 1);
  assert.equal(observed.receipts[0].authorization, `Bearer ${credential}`);
  assert.equal(observed.receipts[0].idempotency, "bff-security-receipt");
  assert.deepEqual(observed.receipts[0].body, receiptBytes);

  // Phase 6 relays: same-origin only, credential attached server-side, fixed backend paths.
  for (const path of ["acknowledge", "late-claim", "support"]) {
    const crossOrigin = await fetch(`${origin}/api/${path}`, {
      method: "POST",
      headers: { Origin: "https://attacker.example", "Sec-Fetch-Site": "cross-site", Cookie: cookie },
    });
    assert.equal(crossOrigin.status, 403);
    const relayed = await fetch(`${origin}/api/${path}`, {
      method: "POST",
      headers: { ...sameOriginHeaders, Cookie: cookie },
    });
    assert.equal(relayed.status, 200);
    assert.equal((await relayed.text()).includes(credential), false);
    const anonymous = await fetch(`${origin}/api/${path}`, { method: "POST", headers: sameOriginHeaders });
    assert.equal(anonymous.status, 401);
  }
  assert.deepEqual(
    observed.actions.map((item) => [item.path, item.authorization]),
    ["acknowledge", "late-claim", "support"].map((path) => [`/customer/payment/${path}`, `Bearer ${credential}`]),
  );
  const late = await fetch(`${origin}/api/late-receipt`, {
    method: "POST",
    headers: {
      ...sameOriginHeaders,
      Cookie: cookie,
      "Content-Type": "application/pdf",
      "Idempotency-Key": "bff-late-receipt",
    },
    body: receiptBytes,
  });
  assert.equal(late.status, 200);
  assert.equal(observed.receipts.length, 2);
  // A non-image upstream body is never relayed as a bank icon.
  const icon = await fetch(`${origin}/api/bank-icon`, { headers: { Cookie: cookie } });
  assert.equal(icon.status, 404);
  assert.deepEqual(observed.icons, [`Bearer ${credential}`]);

  checkoutUnauthorized = true;
  const expired = await fetch(`${origin}/api/checkout`, { headers: { Cookie: cookie } });
  assert.equal(expired.status, 401);
  assert.match(expired.headers.get("set-cookie") ?? "", /Max-Age=0/i);
  assert.equal((await expired.text()).includes("private backend error"), false);

  const publicTokenOnly = await fetch(`${origin}/api/checkout`, {
    headers: { Cookie: `__Host-flexvpn_payment_session=${checkoutToken}` },
  });
  assert.equal(publicTokenOnly.status, 401);
  assert.equal(observed.checkouts.length, 2);

  const crossSite = await fetch(`${origin}/api/session`, {
    method: "POST",
    headers: {
      Origin: "https://attacker.example",
      "Sec-Fetch-Site": "cross-site",
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ init_data: "signed-telegram-proof", checkout: checkoutToken }),
  });
  assert.equal(crossSite.status, 403);
  assert.equal(observed.sessions.length, 1);
  console.log("payment BFF security: 1 passed");
} finally {
  nextProcess.kill("SIGTERM");
  await Promise.race([
    new Promise((resolve) => nextProcess.once("exit", resolve)),
    new Promise((resolve) => setTimeout(resolve, 5000)),
  ]);
  await new Promise((resolve) => backend.close(resolve));
}
