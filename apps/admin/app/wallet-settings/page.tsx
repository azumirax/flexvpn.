"use client";

import { useState } from "react";

import { useCan } from "../../components/finance";
import { useAction, useLoad } from "../../components/hooks";
import { useUnsavedGuard } from "../../components/studio";
import { Badge, ConfirmDialog, Field, HelpTip, LoadGate, Notice } from "../../components/ui";
import { formatTomanExact } from "../../lib/money";
import { routeFor } from "../../lib/routes";
import {
  bonusPreview,
  buildCheckout,
  buildWallet,
  walletForm,
  type BonusTierInput,
  type CheckoutSettings,
  type WalletForm,
  type WalletSettings,
} from "../../lib/wallet";

function OnOff({ on }: { on: boolean }) {
  return on ? <Badge tone="good">فعال</Badge> : <Badge>خاموش</Badge>;
}

function WalletSection() {
  const { status, data, reload } = useLoad<WalletSettings>("/api/admin/customer-controls/configuration/wallet");
  const action = useAction();
  const [draft, setDraft] = useState<WalletForm | null>(null);
  const [confirm, setConfirm] = useState(false);
  const [saved, setSaved] = useState(false);
  useUnsavedGuard(draft !== null, "تغییرات تنظیمات کیف پول هنوز ذخیره نشده است. خارج می‌شوید؟");
  const form = draft ?? (data ? walletForm(data) : null);
  const built = draft ? buildWallet(draft) : null;
  const set = (patch: Partial<WalletForm>) => form && setDraft({ ...form, ...patch });
  const setTier = (index: number, patch: Partial<BonusTierInput>) =>
    form && set({ tiers: form.tiers.map((tier, i) => (i === index ? { ...tier, ...patch } : tier)) });
  const submit = async () => {
    if (!built?.ok) return;
    const result = await action.run("POST", "/api/admin/customer-controls/wallet", built.payload);
    if (result.ok) {
      setConfirm(false);
      setDraft(null);
      setSaved(true);
      reload();
    }
  };
  const example = built?.ok && built.payload.topup_max_rial ? built.payload.topup_max_rial : null;
  return (
    <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
      {data && form ? (
        <section className="card stack">
          <div className="section-head">
            <h2>
              شارژ، پاداش و انتقال کیف پول{" "}
              <HelpTip
                title="کیف پول"
                text="هر ذخیره نسخهٔ جدیدی می‌سازد. درخواست‌های شارژ ثبت‌شده پاداش زمان ثبت خود را نگه می‌دارند. اعتبار هدیه فقط برای خرید سرویس است و قابل انتقال یا برداشت نیست."
              />
            </h2>
          </div>
          {saved && !draft ? <Notice tone="good">ذخیره شد و از این پس اعمال می‌شود.</Notice> : null}

          <fieldset className="stack">
            <legend>شارژ مستقیم <OnOff on={form.topupEnabled} /></legend>
            <label className="check">
              <input type="checkbox" checked={form.topupEnabled} onChange={(e) => set({ topupEnabled: e.target.checked })} /> مشتری بتواند کیف پول را با کارت‌به‌کارت شارژ کند
            </label>
            <div className="field-grid">
              <Field label="حداقل مبلغ شارژ (تومان)"><input dir="ltr" inputMode="numeric" value={form.topupMin} onChange={(e) => set({ topupMin: e.target.value })} /></Field>
              <Field label="حداکثر مبلغ شارژ (تومان)"><input dir="ltr" inputMode="numeric" value={form.topupMax} onChange={(e) => set({ topupMax: e.target.value })} /></Field>
              <Field label="مبالغ پیشنهادی (تومان، جدا با ویرگول)" help={{ title: "مبالغ پیشنهادی", text: "حداکثر شش دکمهٔ آماده در ربات؛ مشتری می‌تواند مبلغ دلخواه هم وارد کند." }}>
                <input dir="ltr" value={form.presets} onChange={(e) => set({ presets: e.target.value })} />
              </Field>
            </div>
            <p className="muted">موجودی فقط پس از تأیید پرداخت (پیامک بانکی یا بررسی دستی) اضافه می‌شود؛ ارسال رسید به‌تنهایی شارژ نیست.</p>
          </fieldset>

          <fieldset className="stack">
            <legend>پاداش پلکانی شارژ <OnOff on={form.bonusEnabled} /></legend>
            <label className="check">
              <input type="checkbox" checked={form.bonusEnabled} onChange={(e) => set({ bonusEnabled: e.target.checked })} /> پس از تأیید شارژ، پاداش به‌صورت اعتبار هدیه داده شود
            </label>
            <p className="muted">فقط بالاترین پلهٔ قابل‌اعمال محاسبه می‌شود (پله‌ها جمع نمی‌شوند). پاداش به پایین گرد می‌شود و در صورت تعیین سقف، از سقف بیشتر نمی‌شود.</p>
            {form.tiers.map((tier, index) => (
              <div key={index} className="field-grid">
                <Field label={`پلهٔ ${(index + 1).toLocaleString("fa-IR")}: از مبلغ (تومان)`}><input dir="ltr" inputMode="numeric" value={tier.minToman} onChange={(e) => setTier(index, { minToman: e.target.value })} /></Field>
                <Field label="درصد پاداش"><input dir="ltr" inputMode="decimal" value={tier.percent} onChange={(e) => setTier(index, { percent: e.target.value })} /></Field>
                <Field label="سقف پاداش (تومان، اختیاری)"><input dir="ltr" inputMode="numeric" value={tier.capToman} onChange={(e) => setTier(index, { capToman: e.target.value })} /></Field>
                <div className="row"><button type="button" className="button ghost small" onClick={() => set({ tiers: form.tiers.filter((_, i) => i !== index) })}>حذف پله</button></div>
              </div>
            ))}
            {form.tiers.length < 10 ? (
              <div className="row"><button type="button" className="button ghost small" onClick={() => set({ tiers: [...form.tiers, { minToman: "", percent: "", capToman: "" }] })}>افزودن پله</button></div>
            ) : null}
            <Field label="انقضای اعتبار پاداش (روز، خالی = بدون انقضا)"><input dir="ltr" inputMode="numeric" value={form.bonusExpiryDays} onChange={(e) => set({ bonusExpiryDays: e.target.value })} /></Field>
            {built?.ok && example ? (
              <p className="muted">نمونه: شارژ {formatTomanExact(example)} ← پاداش {formatTomanExact(bonusPreview(built.payload, example))}</p>
            ) : null}
          </fieldset>

          <fieldset className="stack">
            <legend>انتقال موجودی بین کاربران <OnOff on={form.transferEnabled} /></legend>
            <label className="check">
              <input type="checkbox" checked={form.transferEnabled} onChange={(e) => set({ transferEnabled: e.target.checked })} /> انتقال موجودی نقدی با شناسهٔ عددی تلگرام گیرنده
            </label>
            <div className="field-grid">
              <Field label="حداقل هر انتقال (تومان)"><input dir="ltr" inputMode="numeric" value={form.transferMin} onChange={(e) => set({ transferMin: e.target.value })} /></Field>
              <Field label="حداکثر هر انتقال (تومان)"><input dir="ltr" inputMode="numeric" value={form.transferMax} onChange={(e) => set({ transferMax: e.target.value })} /></Field>
              <Field label="تعداد مجاز در ۲۴ ساعت"><input dir="ltr" inputMode="numeric" value={form.transferDailyCount} onChange={(e) => set({ transferDailyCount: e.target.value })} /></Field>
              <Field label="سقف مجموع در ۲۴ ساعت (تومان، اختیاری)"><input dir="ltr" inputMode="numeric" value={form.transferDailyMax} onChange={(e) => set({ transferDailyMax: e.target.value })} /></Field>
            </div>
            <p className="muted">فقط موجودی نقدی قابل انتقال است. برگشت یک انتقال فقط از «شارژ و انتقال کیف پول» و فقط وقتی گیرنده هنوز همان مبلغ را دارد ممکن است.</p>
          </fieldset>

          {built && !built.ok ? <Notice>{built.error}</Notice> : null}
          {draft ? (
            <div className="row">
              <button type="button" className="button small" disabled={!built?.ok || action.busy} onClick={() => setConfirm(true)}>ذخیرهٔ نسخهٔ جدید</button>
              <button type="button" className="button ghost small" onClick={() => setDraft(null)}>انصراف</button>
            </div>
          ) : null}
          {confirm && built?.ok ? (
            <ConfirmDialog
              title="ذخیرهٔ تنظیمات کیف پول"
              summary={`شارژ ${built.payload.topup_enabled ? "فعال" : "خاموش"} · پاداش ${built.payload.bonus_enabled ? `فعال با ${built.payload.bonus_tiers.length.toLocaleString("fa-IR")} پله` : "خاموش"} · انتقال ${built.payload.transfer_enabled ? "فعال" : "خاموش"}. درخواست‌های ثبت‌شده تغییر نمی‌کنند.`}
              confirmLabel="ذخیره"
              busy={action.busy}
              error={action.error}
              onConfirm={() => void submit()}
              onCancel={() => { setConfirm(false); action.clear(); }}
            />
          ) : null}
        </section>
      ) : null}
    </LoadGate>
  );
}

function CheckoutSection() {
  const { status, data, reload } = useLoad<CheckoutSettings>("/api/admin/customer-controls/configuration/checkout");
  const action = useAction();
  const [draft, setDraft] = useState<{ seconds: string; threshold: string } | null>(null);
  const [saved, setSaved] = useState(false);
  const form = draft ?? (data ? { seconds: String(data.acknowledgement_seconds), threshold: String(data.acknowledgement_success_threshold) } : null);
  const built = form ? buildCheckout(form.seconds, form.threshold) : null;
  const submit = async () => {
    if (!built?.ok) return;
    const result = await action.run("POST", "/api/admin/customer-controls/checkout", built.payload);
    if (result.ok) {
      setDraft(null);
      setSaved(true);
      reload();
    }
  };
  return (
    <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
      {data && form ? (
        <section className="card stack">
          <h2>
            مکث مطالعه پیش از پرداخت{" "}
            <HelpTip title="مکث مطالعه" text="در صفحهٔ پرداخت، دکمهٔ «متوجه شدم» تا پایان این مدت غیرفعال است و زمان آن در سرور کنترل می‌شود. این مکث تأیید پرداخت نیست و شرط تسویه هم نیست." />
          </h2>
          <div className="field-grid">
            <Field label="مدت مکث (ثانیه، ۰ = خاموش)"><input dir="ltr" inputMode="numeric" value={form.seconds} onChange={(e) => setDraft({ ...form, seconds: e.target.value })} /></Field>
            <Field label="تا چند پرداخت موفق نمایش داده شود (۰ = خاموش)" help={{ title: "پرداخت موفق", text: "فقط پرداخت‌های بانکی تأییدشده شمرده می‌شوند؛ رسید ارسالی، رد شده یا لغوشده شمرده نمی‌شود." }}>
              <input dir="ltr" inputMode="numeric" value={form.threshold} onChange={(e) => setDraft({ ...form, threshold: e.target.value })} />
            </Field>
          </div>
          {built && !built.ok ? <Notice>{built.error}</Notice> : null}
          {saved && !draft ? <Notice tone="good">ذخیره شد.</Notice> : null}
          {action.error ? <Notice>{action.error}</Notice> : null}
          {draft ? (
            <div className="row">
              <button type="button" className="button small" disabled={!built?.ok || action.busy} onClick={() => void submit()}>ذخیره</button>
              <button type="button" className="button ghost small" onClick={() => setDraft(null)}>انصراف</button>
            </div>
          ) : null}
        </section>
      ) : null}
    </LoadGate>
  );
}

export default function WalletSettingsPage() {
  const can = useCan();
  const help = routeFor("/wallet-settings")?.help;
  return (
    <>
      <div className="section-head">
        <h1>تنظیمات کیف پول {help ? <HelpTip title={help.title} text={help.text} /> : null}</h1>
      </div>
      <div className="stack">
        {can("wallet_settings.manage") ? <WalletSection /> : null}
        {can("payments.manage") ? <CheckoutSection /> : null}
      </div>
    </>
  );
}
