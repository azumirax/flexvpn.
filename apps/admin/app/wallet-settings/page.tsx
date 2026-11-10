"use client";

import { useState } from "react";

import { useCan } from "../../components/finance";
import { useAction, useLoad } from "../../components/hooks";
import { useUnsavedGuard } from "../../components/studio";
import { Fig, Masthead, Pill, SaveBar, SettingGroup, SettingRow, Switch } from "../../components/console";
import { ConfirmDialog, Field, LoadGate, Notice } from "../../components/ui";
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
  return on ? <Pill tone="good">فعال</Pill> : <Pill>خاموش</Pill>;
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
  const num = (value: string, set: (v: string) => void, labelText: string) => (
    <input dir="ltr" inputMode="numeric" aria-label={labelText} value={value} onChange={(e) => set(e.target.value)} />
  );
  return (
    <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
      {data && form ? (
        <>
          {saved && !draft ? <Notice tone="good">ذخیره شد و از این پس اعمال می‌شود.</Notice> : null}
          <SettingGroup
            title="شارژ مستقیم"
            status={<OnOff on={form.topupEnabled} />}
            text="موجودی فقط پس از تأیید پرداخت (پیامک بانکی یا بررسی دستی) اضافه می‌شود؛ ارسال رسید به‌تنهایی شارژ نیست."
          >
            <div className="setrow inline">
              <div className="setrow-label"><span>شارژ کیف پول با کارت‌به‌کارت</span><small>مشتری بتواند کیف پول را با کارت‌به‌کارت شارژ کند</small></div>
              <Switch label="مشتری بتواند کیف پول را با کارت‌به‌کارت شارژ کند" checked={form.topupEnabled} onChange={(on) => set({ topupEnabled: on })} />
            </div>
            <SettingRow label="حداقل مبلغ شارژ" hint="تومان">{num(form.topupMin, (v) => set({ topupMin: v }), "حداقل مبلغ شارژ (تومان)")}</SettingRow>
            <SettingRow label="حداکثر مبلغ شارژ" hint="تومان">{num(form.topupMax, (v) => set({ topupMax: v }), "حداکثر مبلغ شارژ (تومان)")}</SettingRow>
            <SettingRow label="مبالغ پیشنهادی" hint="تومان، جدا با ویرگول؛ حداکثر شش دکمهٔ آماده در ربات. مشتری می‌تواند مبلغ دلخواه هم وارد کند.">
              <input dir="ltr" aria-label="مبالغ پیشنهادی (تومان، جدا با ویرگول)" value={form.presets} onChange={(e) => set({ presets: e.target.value })} />
            </SettingRow>
          </SettingGroup>

          <SettingGroup
            title="پاداش پلکانی شارژ"
            status={<OnOff on={form.bonusEnabled} />}
            text="فقط بالاترین پلهٔ قابل‌اعمال محاسبه می‌شود (پله‌ها جمع نمی‌شوند). پاداش به پایین گرد می‌شود و در صورت تعیین سقف، از سقف بیشتر نمی‌شود. درخواست‌های شارژ ثبت‌شده پاداش زمان ثبت خود را نگه می‌دارند. اعتبار هدیه فقط برای خرید سرویس است و قابل انتقال یا برداشت نیست."
          >
            <div className="setrow inline">
              <div className="setrow-label"><span>پاداش به‌صورت اعتبار هدیه</span><small>پس از تأیید شارژ، پاداش داده شود</small></div>
              <Switch label="پس از تأیید شارژ، پاداش به‌صورت اعتبار هدیه داده شود" checked={form.bonusEnabled} onChange={(on) => set({ bonusEnabled: on })} />
            </div>
            {form.tiers.map((tier, index) => (
              <div key={index} className="setrow wide">
                <div className="setrow-label"><span>پلهٔ <Fig>{index + 1}</Fig></span></div>
                <div className="tier-grid">
                  <Field label="از مبلغ (تومان)"><input dir="ltr" inputMode="numeric" value={tier.minToman} onChange={(e) => setTier(index, { minToman: e.target.value })} /></Field>
                  <Field label="درصد پاداش"><input dir="ltr" inputMode="decimal" value={tier.percent} onChange={(e) => setTier(index, { percent: e.target.value })} /></Field>
                  <Field label="سقف پاداش (تومان، اختیاری)"><input dir="ltr" inputMode="numeric" value={tier.capToman} onChange={(e) => setTier(index, { capToman: e.target.value })} /></Field>
                  <button type="button" className="btn risk sm" onClick={() => set({ tiers: form.tiers.filter((_, i) => i !== index) })}>حذف پله</button>
                </div>
              </div>
            ))}
            {form.tiers.length < 10 ? (
              <div className="setrow wide">
                <div><button type="button" className="btn ghost sm" onClick={() => set({ tiers: [...form.tiers, { minToman: "", percent: "", capToman: "" }] })}>افزودن پله</button></div>
              </div>
            ) : null}
            <SettingRow label="انقضای اعتبار پاداش" hint="روز؛ خالی یعنی بدون انقضا">{num(form.bonusExpiryDays, (v) => set({ bonusExpiryDays: v }), "انقضای اعتبار پاداش (روز، خالی = بدون انقضا)")}</SettingRow>
            {built?.ok && example ? (
              <div className="setrow wide"><p className="muted" style={{ margin: 0 }}>نمونه: شارژ {formatTomanExact(example)} ← پاداش {formatTomanExact(bonusPreview(built.payload, example))}</p></div>
            ) : null}
          </SettingGroup>

          <SettingGroup
            title="انتقال موجودی بین کاربران"
            status={<OnOff on={form.transferEnabled} />}
            text="فقط موجودی نقدی قابل انتقال است. برگشت یک انتقال فقط از «شارژ و انتقال کیف پول» و فقط وقتی گیرنده هنوز همان مبلغ را دارد ممکن است."
          >
            <div className="setrow inline">
              <div className="setrow-label"><span>انتقال موجودی نقدی</span><small>با شناسهٔ عددی تلگرام گیرنده</small></div>
              <Switch label="انتقال موجودی نقدی با شناسهٔ عددی تلگرام گیرنده" checked={form.transferEnabled} onChange={(on) => set({ transferEnabled: on })} />
            </div>
            <SettingRow label="حداقل هر انتقال" hint="تومان">{num(form.transferMin, (v) => set({ transferMin: v }), "حداقل هر انتقال (تومان)")}</SettingRow>
            <SettingRow label="حداکثر هر انتقال" hint="تومان">{num(form.transferMax, (v) => set({ transferMax: v }), "حداکثر هر انتقال (تومان)")}</SettingRow>
            <SettingRow label="تعداد مجاز در 24 ساعت">{num(form.transferDailyCount, (v) => set({ transferDailyCount: v }), "تعداد مجاز در 24 ساعت")}</SettingRow>
            <SettingRow label="سقف مجموع در 24 ساعت" hint="تومان، اختیاری">{num(form.transferDailyMax, (v) => set({ transferDailyMax: v }), "سقف مجموع در 24 ساعت (تومان، اختیاری)")}</SettingRow>
          </SettingGroup>

          {draft ? (
            <SaveBar
              text="تنظیمات کیف پول تغییر کرده است؛ هر ذخیره نسخهٔ جدیدی می‌سازد."
              problem={built && !built.ok ? built.error : null}
              saveLabel="ذخیرهٔ نسخهٔ جدید"
              busy={action.busy}
              disabled={!built?.ok}
              onSave={() => setConfirm(true)}
              onReset={() => setDraft(null)}
            />
          ) : null}
          {confirm && built?.ok ? (
            <ConfirmDialog
              title="ذخیرهٔ تنظیمات کیف پول"
              summary={`شارژ ${built.payload.topup_enabled ? "فعال" : "خاموش"} · پاداش ${built.payload.bonus_enabled ? `فعال با ${built.payload.bonus_tiers.length.toLocaleString("fa-IR-u-nu-latn")} پله` : "خاموش"} · انتقال ${built.payload.transfer_enabled ? "فعال" : "خاموش"}. درخواست‌های ثبت‌شده تغییر نمی‌کنند.`}
              confirmLabel="ذخیره"
              busy={action.busy}
              error={action.error}
              onConfirm={() => void submit()}
              onCancel={() => { setConfirm(false); action.clear(); }}
            />
          ) : null}
        </>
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
        <>
          <SettingGroup
            title="مکث مطالعه پیش از پرداخت"
            text="در صفحهٔ پرداخت، دکمهٔ «متوجه شدم» تا پایان این مدت غیرفعال است و زمان آن در سرور کنترل می‌شود. این مکث تأیید پرداخت نیست و شرط تسویه هم نیست."
          >
            <SettingRow label="مدت مکث" hint="ثانیه؛ 0 یعنی خاموش">
              <input dir="ltr" inputMode="numeric" aria-label="مدت مکث (ثانیه، 0 = خاموش)" value={form.seconds} onChange={(e) => setDraft({ ...form, seconds: e.target.value })} />
            </SettingRow>
            <SettingRow label="تا چند پرداخت موفق نمایش داده شود" hint="0 یعنی خاموش. فقط پرداخت‌های بانکی تأییدشده شمرده می‌شوند؛ رسید ارسالی، رد شده یا لغوشده شمرده نمی‌شود.">
              <input dir="ltr" inputMode="numeric" aria-label="تا چند پرداخت موفق نمایش داده شود (0 = خاموش)" value={form.threshold} onChange={(e) => setDraft({ ...form, threshold: e.target.value })} />
            </SettingRow>
          </SettingGroup>
          {saved && !draft ? <Notice tone="good">ذخیره شد.</Notice> : null}
          {action.error ? <Notice>{action.error}</Notice> : null}
          {draft ? (
            <SaveBar
              text="مکث مطالعه تغییر کرده است."
              problem={built && !built.ok ? built.error : null}
              saveLabel="ذخیره"
              busy={action.busy}
              disabled={!built?.ok}
              onSave={() => void submit()}
              onReset={() => setDraft(null)}
            />
          ) : null}
        </>
      ) : null}
    </LoadGate>
  );
}

export default function WalletSettingsPage() {
  const can = useCan();
  const help = routeFor("/wallet-settings")?.help;
  return (
    <>
      <Masthead title="تنظیمات کیف پول" help={help} lede="شارژ، پاداش و انتقال کیف پول مشتری و مکث مطالعهٔ صفحهٔ پرداخت. تغییرات فقط پس از تأیید ذخیره می‌شوند." />
      <div className="settings-page">
        {can("wallet_settings.manage") ? <WalletSection /> : null}
        {can("payments.manage") ? <CheckoutSection /> : null}
      </div>
    </>
  );
}
