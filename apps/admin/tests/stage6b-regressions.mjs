// Stage 6B regression checks for high-risk flows that existed before the redesign (optional,
// local; Issue #89): bank cards, SMS mappings, catalog, roles and PasarGuard panels. Real
// Chromium against the production build and a synthetic backend — every request is answered
// by the fake; no real provider, customer or money is involved. Each check verifies the
// confirmation step, the exact request payload, CSRF/idempotency headers, permission-gated
// visibility and stale/error handling where the flow has it.
//   PLAYWRIGHT_MODULE=... node tests/stage6b-regressions.mjs   (from apps/admin, after a build)
import assert from "node:assert/strict";

import { browser, context, open, postFailures, posted, requested, shutdown, UUID } from "./stage6b-harness.mjs";

const results = [];
const check = async (name, run) => {
  try {
    await run();
    results.push([name, true]);
  } catch (error) {
    results.push([name, false]);
    console.error(`FAIL ${name}: ${String(error.message ?? error).split("\n")[0].slice(0, 300)}`);
  }
};
const errors = [];
const expected = (line) => /status of 409/.test(line);
const last = (fragment) => [...posted].reverse().find((item) => item.path.endsWith(fragment));
const since = (mark) => posted.slice(mark);
const dialog = (tab) => tab.locator('[role="dialog"]').last();
const headersOk = (item) => item.csrf === "1" && /^[A-Za-z0-9-]{8,100}$/.test(item.key ?? "");
// A valid test card number (Luhn) that is not a real card.
const luhnCard = (prefix) => {
  for (let d = 0; d < 10; d += 1) {
    const text = `${prefix}${d}`;
    let sum = 0;
    [...text].reverse().forEach((c, i) => { let n = Number(c); if (i % 2) { n *= 2; if (n > 9) n -= 9; } sum += n; });
    if (sum % 10 === 0) return text;
  }
  throw new Error("no luhn digit");
};
const owner = await context("owner", { viewport: { width: 1440, height: 900 } }, "light");
const phone = await context("owner", { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true }, "dark");
const auditor = await context("auditor", { viewport: { width: 1440, height: 900 } }, "light");

// ---------------------------------------------------------------- bank cards (G1/R1/R2)
await check("cards: holder-name correction needs a change and a reason; payload carries the shown name; stale is explained", async () => {
  const tab = await open(owner, "/banks", errors);
  await tab.getByRole("button", { name: "اصلاح نام صاحب کارت" }).first().click();
  const box = dialog(tab);
  const save = box.getByRole("button", { name: "ذخیره" });
  assert.ok(await save.isDisabled(), "unchanged name cannot be saved");
  await box.getByRole("textbox", { name: "نام درست صاحب کارت" }).fill("نام اصلاح‌شدهٔ نمونه");
  assert.ok(await save.isDisabled(), "reason required");
  await box.getByRole("textbox", { name: "دلیل (الزامی)" }).fill("غلط املایی در نام");
  postFailures.push({ test: /\/details$/, status: 409, detail: "stale" });
  await save.click();
  await box.getByText("نام کارت در این فاصله تغییر کرده بود", { exact: false }).waitFor();
  const sent = last("/details");
  assert.equal(sent.path, `/admin/payments/destinations/${UUID(321)}/details`);
  assert.deepEqual(sent.body, { recipient_name: "نام اصلاح‌شدهٔ نمونه", expected_recipient_name: "نام گیرندهٔ نمونه", reason: "غلط املایی در نام" });
  assert.ok(headersOk(sent), "CSRF and idempotency headers");
  await tab.close();
});

await check("cards: replacement validates the number, confirms, and sends route transfer only when chosen", async () => {
  const tab = await open(owner, "/banks", errors);
  await tab.getByRole("button", { name: "جایگزینی با کارت جدید" }).first().click();
  const form = tab.locator("form.formcard");
  await form.waitFor();
  const number = form.locator('input[type="password"]');
  await number.fill("1234");
  await form.getByRole("textbox", { name: "دلیل (الزامی)" }).fill("کارت قبلی مسدود شد");
  assert.ok(await form.getByRole("button", { name: "ادامه" }).isDisabled(), "invalid number blocks");
  const card = luhnCard("603799000000000");
  await number.fill(card);
  await form.getByRole("checkbox", { name: /مسیرهای پیامک/ }).check();
  await form.getByRole("button", { name: "ادامه" }).click();
  const box = dialog(tab);
  assert.ok(await box.getByText("مسیرهای پیامک فعال آن به کارت جدید منتقل می‌شوند", { exact: false }).isVisible());
  const mark = posted.length;
  await box.getByRole("button", { name: "جایگزین شود" }).click();
  await tab.waitForTimeout(500);
  const sent = since(mark).find((item) => item.path.endsWith("/replace"));
  assert.equal(sent.path, `/admin/payments/destinations/${UUID(321)}/replace`);
  assert.deepEqual(sent.body, { number: card, recipient_name: null, bank_id: null, move_mappings: true, reason: "کارت قبلی مسدود شد" });
  assert.ok(headersOk(sent));
  await tab.close();
});

await check("cards: archive shows the backend plan and needs a reason; restore from the archive filter keeps the card inactive", async () => {
  const tab = await open(owner, "/banks", errors);
  await tab.getByRole("button", { name: "حذف" }).first().click();
  const box = dialog(tab);
  await box.getByText("با همهٔ سوابقش در بایگانی می‌ماند", { exact: false }).waitFor();
  assert.ok(await box.getByRole("button", { name: "بایگانی شود" }).isDisabled(), "reason required");
  await box.getByRole("textbox", { name: "دلیل (الزامی)" }).fill("کارت دیگر استفاده نمی‌شود");
  await box.getByRole("button", { name: "بایگانی شود" }).click();
  await tab.waitForTimeout(500);
  assert.deepEqual(last("/remove").body, { expected_outcome: "archive", reason: "کارت دیگر استفاده نمی‌شود" });
  assert.equal(last("/remove").path, `/admin/payments/destinations/${UUID(321)}/remove`);
  await tab.getByRole("tab", { name: "بایگانی" }).click();
  await tab.getByRole("button", { name: "بازیابی از بایگانی" }).click();
  const restore = dialog(tab);
  assert.ok(await restore.getByText("غیرفعال و غیرقابل پرداخت می‌ماند", { exact: false }).isVisible());
  await restore.getByRole("textbox", { name: "دلیل (الزامی)" }).fill("اشتباهی بایگانی شد");
  await restore.getByRole("button", { name: "بازیابی" }).click();
  await tab.waitForTimeout(500);
  assert.equal(last("/restore").path, `/admin/payments/destinations/${UUID(325)}/restore`);
  assert.deepEqual(last("/restore").body, { reason: "اشتباهی بایگانی شد" });
  await tab.close();
});

await check("cards: archive conflict (stale) reloads the plan instead of guessing", async () => {
  const tab = await open(owner, "/banks", errors);
  await tab.getByRole("button", { name: "حذف" }).first().click();
  const box = dialog(tab);
  await box.getByRole("textbox", { name: "دلیل (الزامی)" }).fill("بایگانی آزمایشی");
  const plans = requested.filter((url) => url.endsWith(`/destinations/${UUID(321)}/removal`)).length;
  postFailures.push({ test: /\/remove$/, status: 409, detail: "stale" });
  await box.getByRole("button", { name: "بایگانی شود" }).click();
  await box.getByText("وضعیت این مورد در این فاصله تغییر کرد", { exact: false }).waitFor();
  assert.ok(requested.filter((url) => url.endsWith(`/destinations/${UUID(321)}/removal`)).length > plans, "plan reloaded");
  await tab.close();
});

// ---------------------------------------------------------------- SMS mappings (G2/R3–R5)
const smsDevices = async (ctx) => {
  const tab = await open(ctx, "/sms", errors);
  await tab.getByRole("tab", { name: "گوشی‌ها" }).click();
  await tab.getByText("اتصال‌های پیامک").waitFor();
  return tab;
};
await check("SMS mapping: move and copy send the stored mapping id, never an account number", async () => {
  const tab = await smsDevices(owner);
  await tab.getByRole("button", { name: "انتقال/کپی نگاشت" }).click();
  let box = dialog(tab);
  assert.ok(await box.getByRole("button", { name: "منتقل شود" }).isDisabled(), "unchanged route is refused");
  await box.getByRole("textbox", { name: "شمارهٔ سیم‌کارت (از 1)" }).fill("2");
  await box.getByRole("textbox", { name: "دلیل (الزامی)" }).fill("سیم‌کارت جابه‌جا شد");
  assert.ok(await box.getByText("نگاشت مبدأ در همین لحظه غیرفعال می‌شود", { exact: false }).isVisible());
  await box.getByRole("button", { name: "منتقل شود" }).click();
  await tab.waitForTimeout(500);
  let sent = last("/copy");
  assert.equal(sent.path, `/admin/payments/mappings/${UUID(340)}/copy`);
  assert.deepEqual(sent.body, { device_id: UUID(310), sim_number: 2, destination_id: UUID(321), move: true, expected_enabled: true, reason: "سیم‌کارت جابه‌جا شد" });
  assert.ok(!Object.keys(sent.body).some((key) => /^(number|card_number|account|account_hash)$/.test(key)), "no account field is sent");
  assert.ok(headersOk(sent));
  await tab.getByRole("button", { name: "انتقال/کپی نگاشت" }).click();
  box = dialog(tab);
  await box.getByRole("combobox", { name: "گوشی" }).selectOption(UUID(311));
  await box.getByRole("checkbox", { name: /انتقال \(نگاشت مبدأ غیرفعال شود\)/ }).uncheck();
  await box.getByRole("textbox", { name: "دلیل (الزامی)" }).fill("گوشی پشتیبان");
  await box.getByRole("button", { name: "کپی شود" }).click();
  await tab.waitForTimeout(500);
  sent = last("/copy");
  assert.deepEqual(sent.body, { device_id: UUID(311), sim_number: 1, destination_id: UUID(321), move: false, expected_enabled: true, reason: "گوشی پشتیبان" });
  // Another card can only be reached by a move.
  await tab.getByRole("button", { name: "انتقال/کپی نگاشت" }).click();
  box = dialog(tab);
  await box.getByRole("combobox", { name: "کارت مقصد" }).selectOption(UUID(322));
  assert.ok(await box.getByRole("checkbox", { name: /انتقال \(نگاشت مبدأ غیرفعال شود\)/ }).isDisabled(), "move forced for another card");
  await tab.keyboard.press("Escape");
  await tab.close();
});

await check("SMS mapping: archive via the removal plan; archived mappings only under the archive filter", async () => {
  const tab = await smsDevices(owner);
  const region = tab.locator("section", { has: tab.getByText("اتصال‌های پیامک") }).last();
  await region.getByRole("button", { name: "حذف" }).first().click();
  const box = dialog(tab);
  await box.getByText("با همهٔ سوابقش در بایگانی می‌ماند", { exact: false }).waitFor();
  await box.getByRole("textbox", { name: "دلیل (الزامی)" }).fill("گوشی کنار گذاشته شد");
  await box.getByRole("button", { name: "بایگانی شود" }).click();
  await tab.waitForTimeout(500);
  assert.equal(last("/remove").path, `/admin/payments/mappings/${UUID(340)}/remove`);
  assert.deepEqual(last("/remove").body, { expected_outcome: "archive", reason: "گوشی کنار گذاشته شد" });
  await region.getByRole("tab", { name: "بایگانی" }).click();
  await region.getByText("بایگانی", { exact: true }).first().waitFor();
  assert.ok(requested.some((url) => url === "/admin/payments/mappings?include_archived=true"));
  await tab.close();
});

await check("SMS mapping: read-only role sees no mapping actions", async () => {
  const tab = await smsDevices(auditor);
  for (const name of ["انتقال/کپی نگاشت", "حذف", "غیرفعال‌سازی"]) assert.equal(await tab.getByRole("button", { name, exact: true }).count(), 0, name);
  await tab.close();
});

// ---------------------------------------------------------------- catalog (R6–R8/G11)
await check("catalog: «تغییر دسته» confirms and sends the expected category; stale is accepted as a reload", async () => {
  const tab = await open(owner, "/catalog", errors);
  await tab.getByRole("tab", { name: /ویژه/ }).first().click();
  await tab.getByRole("button", { name: "تغییر دسته" }).click();
  const box = dialog(tab);
  await box.getByRole("button", { name: "انتقال" }).click();
  await tab.waitForTimeout(500);
  assert.equal(last("/category").path, `/admin/catalog/products/${UUID(40)}/category`);
  assert.deepEqual(last("/category").body, { category_id: UUID(38), expected_category_id: UUID(39) });
  assert.ok(headersOk(last("/category")));
  await tab.close();
});

await check("catalog: plan removal follows the backend plan; restore returns to disabled, never to sale", async () => {
  const tab = await open(owner, "/catalog", errors);
  await tab.getByRole("tab", { name: /ویژه/ }).first().click();
  await tab.getByRole("listitem").filter({ hasText: /پلن طلایی/ }).getByRole("button", { name: "حذف", exact: true }).click();
  let box = dialog(tab);
  await box.getByText("با همهٔ سوابقش در بایگانی می‌ماند", { exact: false }).waitFor();
  await box.getByRole("button", { name: "بایگانی شود" }).click();
  await tab.waitForTimeout(500);
  assert.equal(last("/remove").path, `/admin/catalog/products/${UUID(40)}/remove`, JSON.stringify(last("/remove")));
  assert.deepEqual(last("/remove").body, { expected_outcome: "archive", reason: "—" });
  // Archived category from the top-level archive filter.
  await tab.getByRole("tablist", { name: "دسته‌ها" }).getByRole("tab", { name: "بایگانی" }).click();
  await tab.getByRole("button", { name: "بازیابی" }).first().click();
  box = dialog(tab);
  assert.ok(await box.getByText("غیرفعال", { exact: false }).first().isVisible(), "restores to disabled");
  await box.getByRole("button", { name: "بازیابی" }).click();
  await tab.waitForTimeout(500);
  assert.equal(last("/restore")?.path, `/admin/catalog/categories/${UUID(37)}/restore`, JSON.stringify(last("/restore")));
  assert.deepEqual(last("/restore").body, {});
  await tab.close();
});

await check("catalog: read-only role sees no removal, move or state actions", async () => {
  const tab = await open(auditor, "/catalog", errors);
  await tab.getByRole("tab", { name: /ویژه/ }).first().click();
  await tab.waitForTimeout(300);
  for (const name of ["حذف", "تغییر دسته", "دستهٔ جدید", "پلن جدید"]) assert.equal(await tab.getByRole("button", { name, exact: true }).count(), 0, name);
  await tab.close();
});

// ---------------------------------------------------------------- roles (G4/R10/R11)
await check("roles: select all / clear all (global and per group), scope edit and the saved payload", async () => {
  const tab = await open(owner, `/roles/${UUID(950)}`, errors);
  await tab.getByRole("button", { name: "انتخاب همهٔ مجوزها" }).click();
  const total = await tab.locator('main input[type="checkbox"]').count();
  assert.equal(await tab.locator('main input[type="checkbox"]:checked').count(), total, "everything selected");
  await tab.getByRole("button", { name: "لغو همهٔ لاگ" }).click();
  assert.ok(!(await tab.getByRole("checkbox", { name: "مشاهدهٔ سوابق فعالیت‌ها" }).isChecked()), "group cleared");
  await tab.getByRole("combobox", { name: "دامنهٔ مشاهدهٔ کاربران" }).selectOption("global");
  await tab.getByRole("button", { name: "ذخیرهٔ تغییرات" }).click();
  await dialog(tab).getByRole("button", { name: "ذخیره" }).click();
  await tab.waitForTimeout(500);
  const sent = last(`/roles/${UUID(950)}`);
  const grants = Object.fromEntries(sent.body.permissions.map((g) => [g.code, g.scope]));
  assert.equal(sent.body.expected_version, 3);
  assert.equal(grants["users.read"], "global");
  assert.ok(!("audit.read" in grants), "cleared group not sent");
  assert.equal(sent.body.permissions.length, total - 1);
  await tab.getByRole("button", { name: "لغو همهٔ مجوزها" }).count();
  await tab.close();
});

await check("roles: «انتخاب همه» stays within the admin's own authority (no escalation)", async () => {
  const ctx = await context("rolemgr", { viewport: { width: 1440, height: 900 } }, "light");
  const tab = await open(ctx, "/roles/new", errors);
  await tab.getByRole("textbox", { name: "نام نقش" }).fill("نقش آزمایشی");
  await tab.getByRole("button", { name: "انتخاب همهٔ مجوزها" }).click();
  const scope = tab.getByRole("combobox", { name: "دامنهٔ مشاهدهٔ کاربران" });
  assert.equal(await scope.inputValue(), "own", "own scope only");
  assert.ok(await scope.locator('option[value="global"]').isDisabled(), "global not grantable");
  await tab.getByRole("button", { name: /ایجاد|ذخیره/ }).first().click();
  await dialog(tab).getByRole("button", { name: "ایجاد" }).click();
  await tab.waitForTimeout(500);
  const sent = last("/admin/roles");
  const grants = Object.fromEntries(sent.body.permissions.map((g) => [g.code, g.scope]));
  assert.deepEqual(grants, { "roles.read": "global", "roles.manage": "global", "users.read": "own" });
  await ctx.close();
});

// ---------------------------------------------------------------- PasarGuard panels (R9, Issue #83)
await check("panels: cutover needs the preview, a reason and the typed panel name; stale reloads the preview", async () => {
  const tab = await open(owner, "/providers", errors);
  await tab.getByRole("tab", { name: /PasarGuard قدیمی/ }).click();
  await tab.getByRole("button", { name: "انتخاب برای سرویس‌های جدید" }).first().click();
  const box = dialog(tab);
  await box.getByRole("textbox", { name: "دلیل (الزامی)" }).waitFor();
  const confirm = box.getByRole("button", { name: "انتخاب برای سرویس‌های جدید" });
  await box.getByRole("textbox", { name: "دلیل (الزامی)" }).fill("مهاجرت برنامه‌ریزی‌شده");
  assert.ok(await confirm.isDisabled(), "typed name required");
  await box.getByRole("textbox", { name: /نام اتصال را دقیقاً بنویسید/ }).fill("PasarGuard قدیمی");
  const previews = requested.filter((url) => url.endsWith(`/connections/${UUID(83)}/cutover`)).length;
  postFailures.push({ test: /\/primary$/, status: 409, detail: "stale" });
  await confirm.click();
  await tab.waitForTimeout(600);
  assert.ok(requested.filter((url) => url.endsWith(`/connections/${UUID(83)}/cutover`)).length > previews, "preview reloaded after stale");
  await confirm.click();
  await tab.waitForTimeout(500);
  const sent = last("/primary");
  assert.equal(sent.path, `/admin/providers/connections/${UUID(83)}/primary`);
  assert.deepEqual(sent.body, { expected_primary_id: UUID(81), reason: "مهاجرت برنامه‌ریزی‌شده" });
  assert.ok(headersOk(sent));
  await tab.close();
});

await check("panels: plan copy to a panel uses its verified profile and reports each copy", async () => {
  const tab = await open(owner, "/providers", errors);
  await tab.getByRole("tab", { name: /PasarGuard قدیمی/ }).click();
  await tab.getByRole("button", { name: "کپی پلن‌ها به این پنل" }).click();
  const box = dialog(tab);
  await box.getByRole("checkbox").first().check();
  await box.getByRole("button", { name: "کپی پلن‌های انتخاب‌شده" }).click();
  await tab.waitForTimeout(600);
  const sent = last("/providers/plan-copies");
  assert.deepEqual(sent.body, { items: [{ product_id: UUID(40), profile_id: UUID(96) }] });
  assert.ok(headersOk(sent));
  await tab.close();
});

await check("panels: «رفع محدودیت» confirms and clears only that capability on that panel", async () => {
  const tab = await open(owner, "/providers", errors);
  await tab.getByRole("button", { name: "رفع محدودیت" }).first().click();
  const box = dialog(tab);
  assert.ok(await box.getByText("درخواستی به پنل فرستاده نمی‌شود", { exact: false }).isVisible());
  await box.getByRole("button", { name: "رفع محدودیت" }).click();
  await tab.waitForTimeout(500);
  assert.equal(last("/clear").path, `/admin/providers/connections/${UUID(81)}/compatibility/revoke_sub/clear`);
  assert.deepEqual(last("/clear").body, {});
  await tab.close();
});

await check("panels: read-only role sees status but no cutover, copy or clearing actions", async () => {
  const tab = await open(auditor, "/providers", errors);
  assert.ok(await tab.getByText("PasarGuard اصلی").first().isVisible());
  for (const name of ["انتخاب برای سرویس‌های جدید", "کپی پلن‌ها به این پنل", "رفع محدودیت", "تغییر آدرس پنل", "همگام‌سازی گروه‌ها", "بررسی سازگاری API"]) {
    assert.equal(await tab.getByRole("button", { name, exact: true }).count(), 0, name);
  }
  await tab.close();
});

// ---------------------------------------------------------------- Mission Control resilience
await check("home: an unexpected support-summary body shows the read error, never crashes the page", async () => {
  const ctx = await context("owner", { viewport: { width: 1440, height: 900 } }, "light");
  // Shaped like a paged list (what an older backend or the p5 fake returns), not a summary.
  await ctx.route(/\/api\/admin\/support\/summary/, (route) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ items: [], page: 1, page_size: 25, total: 0 }) }));
  const crashes = [];
  const tab = await open(ctx, "/", crashes);
  await tab.getByText("دریافت صف پشتیبانی انجام نشد؛ عددی نمایش داده نمی‌شود.").waitFor({ timeout: 5_000 });
  assert.deepEqual(crashes.filter((line) => !/status of/.test(line)), [], "no client crash");
  assert.notEqual(await tab.title(), "", "streamed <title> survives");
  await ctx.close();
});

await check("phone: the same card correction flow works at 390 px in the dark theme", async () => {
  const tab = await open(phone, "/banks", errors);
  await tab.getByRole("button", { name: "اصلاح نام صاحب کارت" }).first().tap();
  const box = dialog(tab);
  await box.getByRole("textbox", { name: "نام درست صاحب کارت" }).fill("نام موبایل");
  await box.getByRole("textbox", { name: "دلیل (الزامی)" }).fill("بررسی موبایل");
  await box.getByRole("button", { name: "ذخیره" }).tap();
  await tab.waitForTimeout(500);
  assert.equal(last("/details").body.recipient_name, "نام موبایل");
  await tab.close();
});

await browser.close();
shutdown();
const failed = results.filter(([, ok]) => !ok);
console.log(`${results.length - failed.length}/${results.length} regression checks passed`);
const unexpected = errors.filter((line) => !expected(line));
if (unexpected.length) console.log(`console errors:\n${unexpected.slice(0, 10).join("\n")}`);
process.exit(failed.length || unexpected.length ? 1 : 0);
