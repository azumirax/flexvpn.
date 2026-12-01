"use client";

import { useState } from "react";

import { BackLink } from "../../../components/finance";
import { useAction, useLoad } from "../../../components/hooks";
import { useLayers } from "../../../components/layers";
import { useUnsavedGuard } from "../../../components/studio";
import { useAdmin } from "../../../components/session";
import { Badge, Field, HelpTip, LoadGate, Notice, StateCard } from "../../../components/ui";
import { telegramIdValue, type Customer } from "../../../lib/customers";
import { isStale, telegramLabel } from "../../../lib/format";
import { formatBytes, normalizeDigits } from "../../../lib/money";

interface Option {
  product_id: string;
  plan_name: string;
  category_name: string;
  traffic_bytes: number;
  duration_days: number;
  profile_id: string;
  profile_label: string;
  group_name: string;
  group_verified_at: string | null;
  stock_limited: boolean;
  stock_available: number;
}

export default function NewService() {
  const layers = useLayers();
  const { profile } = useAdmin();
  const lookup = useAction();
  const create = useAction();
  const options = useLoad<Option[]>("/api/admin/manual-service/options");
  const [telegram, setTelegram] = useState("");
  const [customer, setCustomer] = useState<Customer | null>(null);
  const [missing, setMissing] = useState(false);
  const [productId, setProductId] = useState("");
  const chosen = options.data?.find((option) => option.product_id === productId);
  const digits = normalizeDigits(telegram);
  const scoped = profile.scopes?.["subscriptions.manage"] === "own";

  const resolve = async () => {
    setCustomer(null);
    setMissing(false);
    const telegramId = telegramIdValue(digits);
    if (telegramId === null) return;
    const result = await lookup.run<Customer>("POST", "/api/admin/customers/resolve", { telegram_id: telegramId });
    if (result.ok) setCustomer(result.data);
    else if (result.reason === "not_found") setMissing(true);
  };
  // Owner decision (spec §6.6): the service is created at once, with a fixed audited reason.
  const submit = async () => {
    if (!customer || !chosen) return;
    const result = await create.run<{ id: string }>("POST", "/api/admin/subscriptions/manual", {
      user_id: customer.user_id,
      product_id: chosen.product_id,
      profile_id: chosen.profile_id,
      reason: "ساخت سرویس رایگان توسط مدیر",
    });
    if (result.ok) layers.navigate(`/services/${result.data.id}`, { force: true });
  };
  const ready = Boolean(customer && chosen && !customer.blocked);
  useUnsavedGuard(Boolean(telegram.trim() || productId) && !create.busy, "فرم ساخت سرویس رایگان تکمیل نشده است. بدون ساخت خارج می‌شوید؟");

  return (
    <>
      <BackLink href="/services">بازگشت به سرویس‌ها</BackLink>
      <h1>
        ساخت سرویس رایگان{" "}
        <HelpTip
          title="سرویس رایگان"
          text="سرویس رایگان توسط ادمین برای کاربر ساخته می‌شود؛ هیچ مبلغی از کیف پول کاربر کم نمی‌شود و سفارش پرداختی ایجاد نمی‌شود."
          warning="در پلن‌های با موجودی محدود، یک واحد از موجودی کم می‌شود."
        />
      </h1>
      <div className="stack">
        <section className="card stack">
          <h2>1. کاربر</h2>
          <form className="row" onSubmit={(event) => { event.preventDefault(); void resolve(); }}>
            <Field label="شناسهٔ عددی تلگرام کاربر" hint="کاربر باید قبلاً ربات فروشگاه را استارت کرده باشد.">
              <input dir="ltr" inputMode="numeric" value={telegram} onChange={(e) => { setTelegram(e.target.value); setCustomer(null); setMissing(false); }} />
            </Field>
            <button type="submit" className="btn sm" disabled={lookup.busy || telegramIdValue(digits) === null}>بررسی کاربر</button>
          </form>
          {missing ? (
            <Notice tone="warn">
              کاربری با این شناسه پیدا نشد. از او بخواهید ابتدا ربات فروشگاه را در تلگرام استارت کند، سپس دوباره تلاش کنید
              {scoped ? "؛ یا کاربر به شما ارجاع داده نشده است." : "."}
            </Notice>
          ) : null}
          {lookup.error ? <Notice>{lookup.error}</Notice> : null}
          {customer ? (
            <div className="notice good">
              <strong dir="ltr">{telegramLabel(customer.username, customer.telegram_id)}</strong>{" "}
              <span className="muted" dir="ltr">{customer.telegram_id}</span>{" "}
              {customer.blocked ? <Badge tone="bad">مسدود</Badge> : <Badge tone="good">تأیید‌شده</Badge>}
              <p>سرویس برای همین حساب ساخته می‌شود. شناسه را با کاربر تطبیق دهید.</p>
            </div>
          ) : null}
        </section>
        <section className="card stack">
          <h2>2. پلن</h2>
          <LoadGate status={options.status === "ready" && !options.data ? "loading" : options.status} onRetry={options.reload}>
            {options.data && options.data.length === 0 ? (
              <StateCard title="پلن قابل فروشی نیست" text="پلنی با پروفایل معتبر و گروه فعال برای ساخت سرویس وجود ندارد." />
            ) : (
              <>
                <Field
                  label="پلن"
                  help={{ title: "پروفایل و گروه", text: "هر پلن با یک پروفایل و گروه سرویس‌دهنده مرتبط است و سرویس همان‌جا ساخته می‌شود." }}
                >
                  <select value={productId} onChange={(e) => setProductId(e.target.value)}>
                    <option value="">انتخاب کنید…</option>
                    {options.data?.map((option) => (
                      <option key={option.product_id} value={option.product_id} disabled={option.stock_limited && option.stock_available === 0}>
                        {option.category_name} / {option.plan_name} — {formatBytes(option.traffic_bytes)}، {option.duration_days.toLocaleString("fa-IR-u-nu-latn")} روز
                        {option.stock_limited ? `، موجودی ${option.stock_available.toLocaleString("fa-IR-u-nu-latn")}` : ""}
                      </option>
                    ))}
                  </select>
                </Field>
                {chosen ? (
                  <dl className="facts">
                    <dt>پروفایل</dt><dd>{chosen.profile_label}</dd>
                    <dt>گروه</dt>
                    <dd>
                      {chosen.group_name}{" "}
                      {isStale(chosen.group_verified_at) ? <Badge tone="warn">تأیید قدیمی</Badge> : <Badge tone="good">تأییدشده</Badge>}
                    </dd>
                    <dt>موجودی</dt><dd>{chosen.stock_limited ? `${chosen.stock_available.toLocaleString("fa-IR-u-nu-latn")} عدد` : "نامحدود"}</dd>
                  </dl>
                ) : null}
                {chosen && isStale(chosen.group_verified_at) ? (
                  <Notice tone="warn">اطلاعات گروه قدیمی است. قبل از ساخت، سامانه گروه را از سرویس‌دهنده دوباره تأیید می‌کند؛ اگر در دسترس نباشد ساخت انجام نمی‌شود.</Notice>
                ) : null}
              </>
            )}
          </LoadGate>
        </section>
        {create.error ? <Notice>{create.error}</Notice> : null}
        <button type="button" className="btn" disabled={!ready || create.busy} onClick={() => void submit()}>
          ساخت سرویس
        </button>
      </div>
    </>
  );
}
