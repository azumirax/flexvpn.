// Stage 6B workflow checks (optional, local; Issue #89). Real Chromium against the production
// build and the synthetic backend: the six controls added in Stage 6B, the bank key, the
// Issue #78/#83 provider actions, RBAC visibility, CSRF/idempotency headers, 409 handling,
// keyboard and navigation. Synthetic data only; Chromium emulation, not a real device.
//   PLAYWRIGHT_MODULE=... node tests/stage6b-workflows.mjs     (from apps/admin, after a build)
import assert from "node:assert/strict";

import { browser, context, open, origin, postFailures, posted, requested, shutdown, UUID } from "./stage6b-harness.mjs";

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
const lastPost = (fragment) => [...posted].reverse().find((item) => item.path.includes(fragment));
const errors = [];
// 409 responses below are injected on purpose to check refusal handling.
const expected = (line) => /status of 409/.test(line);
const desk = await context("owner", { viewport: { width: 1440, height: 900 } }, "light");
const phone = await context("owner", { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true }, "dark");
const viewer = await context("viewer", { viewport: { width: 1440, height: 900 } }, "light");
const dialog = (tab) => tab.locator('[role="dialog"]').last();

await check("G5 reversal: only the unreversed manual grant offers «برگشت این اعتبار»; reversed grant shows its reversal", async () => {
  const tab = await open(desk, `/wallets/${UUID(1)}`, errors);
  assert.equal(await tab.getByRole("button", { name: "برگشت این اعتبار" }).count(), 1);
  assert.ok(await tab.getByText("برگشت‌خورده").first().isVisible());
  assert.ok(await tab.getByText("برگشتِ «اعطای اعتبار هدیه»", { exact: false }).isVisible());
  await tab.getByRole("button", { name: "برگشت این اعتبار" }).click();
  const box = dialog(tab);
  assert.ok(await box.getByText("50,000 تومان", { exact: false }).isVisible(), "amount in confirmation");
  assert.ok(await box.getByRole("button", { name: "برگشت اعتبار" }).isDisabled(), "reason required");
  await box.locator("textarea").fill("ثبت اشتباه مبلغ");
  postFailures.push({ test: /wallet-adjustments\/.+\/reverse$/, status: 409, detail: "grant_used" });
  await box.getByRole("button", { name: "برگشت اعتبار" }).click();
  await box.getByText("بخشی از این اعتبار خرج یا برای سفارشی رزرو شده است", { exact: false }).waitFor();
  assert.ok(await box.getByRole("button", { name: "برگشت اعتبار" }).isDisabled(), "no blind retry after a refusal");
  const first = lastPost("/reverse");
  await box.getByRole("button", { name: "انصراف" }).click();
  await box.waitFor({ state: "detached" });
  await tab.getByRole("button", { name: "برگشت این اعتبار" }).click();
  await dialog(tab).locator("textarea").fill("ثبت اشتباه مبلغ");
  await dialog(tab).getByRole("button", { name: "برگشت اعتبار" }).click();
  await tab.waitForTimeout(500);
  const sent = lastPost("/reverse");
  assert.equal(sent.path, `/admin/customer-controls/wallet-adjustments/${UUID(601)}/reverse`);
  assert.deepEqual(sent.body, { reason: "ثبت اشتباه مبلغ" });
  assert.equal(sent.csrf, "1");
  assert.match(sent.key ?? "", /^[A-Za-z0-9-]{8,100}$/);
  assert.ok(first.key, "first attempt carried an idempotency key");
  await tab.close();
});

await check("G5 RBAC: a wallet reader without wallet_admin.adjust sees no reversal action", async () => {
  const tab = await open(viewer, `/wallets/${UUID(1)}`, errors);
  assert.equal(await tab.getByRole("button", { name: "برگشت این اعتبار" }).count(), 0);
  assert.ok(await tab.getByText("سوابق تغییر موجودی").isVisible());
  await tab.close();
});

await check("G8 trial history: grants and resets listed read-only beside the reset actions", async () => {
  const tab = await open(desk, `/customers/${UUID(1)}`, errors);
  await tab.getByRole("tab", { name: "تست رایگان" }).click();
  await tab.getByText("سابقهٔ تست‌های دریافتی").waitFor();
  await tab.getByRole("list", { name: "ریست‌های تست" }).locator("li").first().waitFor();
  assert.equal(await tab.getByRole("list", { name: "تست‌های دریافتی" }).locator("li").count(), 2);
  assert.equal(await tab.getByRole("list", { name: "ریست‌های تست" }).locator("li").count(), 1);
  assert.ok(await tab.getByRole("button", { name: "ریست" }).first().isVisible());
  assert.ok(requested.some((url) => url.startsWith(`/admin/test-grants?user_id=${UUID(1)}`)));
  await tab.close();
});

await check("G9 media: archived filter, «بازیابی» and inline rename with expected_label and stale handling", async () => {
  const tab = await open(desk, "/content", errors);
  await tab.getByRole("tab", { name: "بایگانی" }).click();
  await tab.getByText("بنر قدیمی تابستان").waitFor();
  await tab.getByRole("button", { name: "بازیابی" }).click();
  await dialog(tab).getByRole("button", { name: "بازیابی" }).click();
  await tab.waitForTimeout(400);
  assert.equal(lastPost("/restore").path, `/admin/assets/${UUID(620)}/restore`);
  await tab.getByRole("tab", { name: "تصاویر فعلی" }).click();
  await tab.getByRole("button", { name: "تغییر نام" }).first().click();
  const input = tab.getByRole("textbox", { name: /عنوان جدید/ });
  await input.fill("بنر پاییز ۱۴۰۵");
  postFailures.push({ test: /\/label$/, status: 409, detail: "stale" });
  await tab.getByRole("button", { name: "ذخیرهٔ عنوان" }).click();
  await tab.getByText("عنوان این تصویر در این فاصله تغییر کرده بود", { exact: false }).waitFor();
  const sent = lastPost("/label");
  assert.deepEqual(sent.body, { label: "بنر پاییز ۱۴۰۵", expected_label: "بنر پاییز" });
  await tab.close();
  const icons = await open(desk, "/bank-icons", errors);
  await icons.getByRole("tab", { name: "بایگانی" }).click();
  await icons.getByRole("button", { name: "بازیابی" }).waitFor();
  assert.ok(requested.some((url) => url.includes("purpose=bank_icon&include_archived=true")));
  await icons.close();
});

await check("G12 refund receipts shown through the private relay; hidden without payment_review.read", async () => {
  const tab = await open(desk, `/refunds/${UUID(51)}`, errors);
  const image = tab.locator(`img[src="/api/refund-receipts/${UUID(51)}/${UUID(33)}"]`);
  await image.waitFor();
  await tab.waitForFunction((src) => { const img = document.querySelector(`img[src="${src}"]`); return img && img.complete && img.naturalWidth > 0; }, `/api/refund-receipts/${UUID(51)}/${UUID(33)}`);
  const response = await tab.request.get(`${origin}/api/refund-receipts/${UUID(51)}/${UUID(33)}`);
  assert.equal(response.status(), 200);
  assert.match(response.headers()["cache-control"] ?? "", /no-store/);
  await tab.close();
  const limited = await open(viewer, `/refunds/${UUID(51)}`, errors);
  assert.equal(await limited.getByText("رسیدهای پرداخت این سفارش").count(), 0);
  await limited.close();
});

await check("G12 provider operations of every status open their event history; per-service list", async () => {
  const tab = await open(desk, "/providers", errors);
  // Default view is the uncertain queue (Mission Control's link); other statuses are one tap away.
  await tab.getByRole("list", { name: "عملیات سرویس‌دهنده" }).locator("li").first().waitFor();
  assert.equal(await tab.getByRole("list", { name: "عملیات سرویس‌دهنده" }).locator("li").count(), 1);
  await tab.getByRole("button", { name: "سابقهٔ رویدادها" }).click();
  const sheet = dialog(tab);
  await sheet.getByRole("list", { name: "رویدادهای عملیات" }).waitFor();
  assert.equal(await sheet.getByRole("list", { name: "رویدادهای عملیات" }).locator("li").count(), 3);
  assert.ok(requested.some((url) => url === `/admin/providers/operations/${UUID(87)}/history`));
  await tab.keyboard.press("Escape");
  await sheet.waitFor({ state: "detached" });
  for (const [filter, id] of [["موفق", UUID(91)], ["ناموفق", UUID(93)]]) {
    await tab.getByRole("tab", { name: filter, exact: true }).click();
    await tab.waitForTimeout(400);
    await tab.getByRole("button", { name: "سابقهٔ رویدادها" }).first().click();
    await dialog(tab).getByRole("list", { name: "رویدادهای عملیات" }).waitFor();
    assert.ok(requested.some((url) => url === `/admin/providers/operations/${id}/history`), filter);
    await tab.keyboard.press("Escape");
    await dialog(tab).waitFor({ state: "detached" });
  }
  assert.ok(requested.some((url) => url.startsWith("/admin/providers/operations?") && url.includes("status=succeeded")));
  await tab.getByRole("tab", { name: "همه", exact: true }).click();
  await tab.waitForTimeout(400);
  assert.equal(await tab.getByRole("list", { name: "عملیات سرویس‌دهنده" }).locator("li").count(), 3);
  await tab.close();
  const service = await open(desk, `/services/${UUID(21)}`, errors);
  await service.getByRole("list", { name: "عملیات سرویس‌دهنده" }).locator("li").first().waitFor();
  assert.equal(await service.getByRole("list", { name: "عملیات سرویس‌دهنده" }).locator("li").count(), 2);
  assert.ok(requested.some((url) => url.includes(`subscription_id=${UUID(21)}`)));
  await service.close();
  const deskOnly = await context("desk", { viewport: { width: 1440, height: 900 } });
  const hidden = await open(deskOnly, `/services/${UUID(21)}`, errors);
  await hidden.getByText("تاریخچهٔ وضعیت").waitFor();
  assert.equal(await hidden.getByText("عملیات سرویس‌دهندهٔ این سرویس").count(), 0, "no provider list without providers.read");
  await deskOnly.close();
});

await check("G13 gifts: list, detail links, purchaser deep link and RBAC route", async () => {
  const tab = await open(desk, "/gifts", errors);
  assert.equal(await tab.getByRole("list", { name: "سفارش‌های هدیه" }).locator("li").count(), 2);
  await tab.getByRole("list", { name: "سفارش‌های هدیه" }).locator("a").first().click();
  await tab.waitForURL(`**/gifts/${UUID(12)}`);
  await tab.getByRole("link", { name: "سرویس تحویل‌شده" }).waitFor();
  for (const href of [`/orders/${UUID(12)}`, `/customers/${UUID(1)}`, `/customers/${UUID(2)}`, `/services/${UUID(21)}`]) {
    assert.equal(await tab.locator(`main a[href="${href}"]`).count(), 1, href);
  }
  await tab.close();
  const linked = await open(desk, `/gifts?purchaser=${UUID(1)}`, errors);
  await linked.waitForTimeout(300);
  assert.ok(requested.some((url) => url.includes(`purchaser_user_id=${UUID(1)}`)));
  await linked.getByRole("button", { name: "برداشتن فیلتر خریدار" }).waitFor();
  await linked.close();
  const customer = await open(desk, `/customers/${UUID(1)}`, errors);
  assert.equal(await customer.locator(`a[href="/gifts?beneficiary=${UUID(1)}"]`).count(), 1);
  await customer.close();
  const support = await context("support", { viewport: { width: 1440, height: 900 } });
  const denied = await open(support, "/gifts", errors);
  await denied.getByText("اجازهٔ دسترسی ندارید").waitFor();
  await support.close();
});

await check("5E chat retention: environment value locked, minutes within limits, exact payload", async () => {
  const tab = await open(desk, "/bot-settings", errors);
  const short = tab.getByRole("textbox", { name: "پیام‌های کوتاه (دقیقه)" });
  assert.ok(await tab.getByRole("textbox", { name: "پیام‌های وضعیت (دقیقه)" }).isDisabled(), "environment value is not editable");
  await short.fill("90");
  await tab.getByText("باید بین", { exact: false }).waitFor();
  await short.fill("15");
  await tab.getByRole("button", { name: "بررسی و ذخیره" }).click();
  await dialog(tab).getByRole("button", { name: "ذخیره" }).click();
  await tab.waitForTimeout(500);
  assert.deepEqual(lastPost("chat-retention").body, { short_seconds: 900, status_seconds: 10800, rejection_seconds: 7200 });
  await tab.close();
  const read = await open(viewer, "/bot-settings", errors);
  assert.ok(await read.getByRole("textbox", { name: "پیام‌های کوتاه (دقیقه)" }).isDisabled(), "read-only without notification_settings.manage");
  await read.close();
});

await check("Bank key is editable and validated; save sends the new key", async () => {
  const tab = await open(desk, "/banks", errors);
  await tab.getByRole("button", { name: "ویرایش بانک" }).click();
  const key = tab.getByRole("textbox", { name: "شناسهٔ لاتین" });
  assert.ok(await key.isEnabled());
  await key.fill("Mellat!");
  assert.ok(await tab.getByRole("button", { name: "ذخیره" }).isDisabled());
  await key.fill("mellat-2");
  await tab.getByRole("button", { name: "ذخیره" }).click();
  await tab.waitForTimeout(500);
  assert.deepEqual(lastPost(`payments/banks/${UUID(320)}`).body, { key: "mellat-2", name: "ملت", is_active: true, icon_asset_id: null });
  await tab.close();
});

await check("Issue #78/#83 provider actions present; API check and group sync are separate calls", async () => {
  const tab = await open(desk, "/providers", errors);
  // The primary panel shows its own actions; «انتخاب برای سرویس‌های جدید» belongs to the legacy one.
  await tab.getByRole("tab", { name: /PasarGuard قدیمی/ }).click();
  assert.ok(await tab.getByRole("button", { name: "انتخاب برای سرویس‌های جدید" }).count() > 0);
  await tab.getByRole("tab", { name: /PasarGuard اصلی/ }).click();
  for (const name of ["بررسی سازگاری API", "همگام‌سازی گروه‌ها", "تغییر آدرس پنل", "کپی پلن‌ها به این پنل", "رفع محدودیت"]) {
    assert.ok(await tab.getByRole("button", { name, exact: true }).count() > 0, name);
  }
  assert.ok(await tab.getByText("حذف‌شده از پنل", { exact: false }).count() > 0);
  const before = posted.length;
  await tab.getByRole("button", { name: "بررسی سازگاری API", exact: true }).first().click();
  await tab.waitForTimeout(500);
  const check1 = posted.slice(before).map((p) => p.path);
  await tab.getByRole("button", { name: "همگام‌سازی گروه‌ها", exact: true }).first().click();
  await tab.waitForTimeout(500);
  const both = posted.slice(before).map((p) => p.path);
  assert.equal(check1.length, 1, `one call for the API check: ${check1}`);
  assert.ok(both.length === 2 && both[0] !== both[1], `separate calls: ${both}`);
  await tab.close();
});

await check("Keyboard: Ctrl+K opens search; dialogs trap focus and close on Escape", async () => {
  const tab = await open(desk, "/customers", errors);
  await tab.locator("main h1").click();
  await tab.keyboard.press("Control+k");
  await tab.locator('[role="dialog"] input').first().waitFor();
  await tab.keyboard.press("Escape");
  await tab.waitForTimeout(300);
  await tab.close();
  const wallet = await open(desk, `/wallets/${UUID(1)}`, errors);
  await wallet.getByRole("button", { name: "برگشت این اعتبار" }).click();
  for (let i = 0; i < 6; i += 1) await wallet.keyboard.press("Tab");
  assert.ok(await wallet.evaluate(() => Boolean(document.activeElement?.closest('[role="dialog"]'))), "focus stays in the dialog");
  await wallet.keyboard.press("Escape");
  await dialog(wallet).waitFor({ state: "detached" });
  await wallet.close();
});

await check("Phone navigation: dock menu opens the navigator, a link navigates and closes it; header Back returns", async () => {
  const tab = await open(phone, "/", errors);
  await tab.getByRole("button", { name: "منو" }).tap();
  await tab.getByRole("dialog").getByRole("link", { name: "سفارش‌های هدیه" }).tap();
  await tab.waitForURL("**/gifts");
  await tab.getByRole("dialog").waitFor({ state: "detached" });
  await tab.locator("main a[href^='/gifts/']").first().tap();
  await tab.waitForURL(`**/gifts/${UUID(12)}`);
  await tab.locator(".mhead [data-back], .mhead a, .mhead button").first().tap();
  await tab.waitForURL("**/gifts");
  await tab.close();
});

await browser.close();
shutdown();
const failed = results.filter(([, ok]) => !ok);
console.log(`${results.length - failed.length}/${results.length} workflow checks passed`);
const unexpected = errors.filter((line) => !expected(line));
if (unexpected.length) console.log(`console errors:\n${unexpected.slice(0, 10).join("\n")}`);
process.exit(failed.length || unexpected.length ? 1 : 0);
