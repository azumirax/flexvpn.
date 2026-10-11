"use client";

import { useEffect, useState } from "react";

import { useAction, useLoad } from "../../components/hooks";
import { useAdmin } from "../../components/session";
import { StickyActions, useUnsavedGuard } from "../../components/studio";
import { useToast } from "../../components/toast";
import { ConfirmDialog, Field, LoadGate, Notice, PageHeader, StatusChip } from "../../components/ui";
import { dateTime } from "../../lib/format";
import { formatBytes, gbToBytes, positiveInt } from "../../lib/money";
import { routeFor } from "../../lib/routes";

interface Maintenance { customer_bot_enabled: boolean; message: string; default_message: string; revision: string | null; updated_at: string | null }
interface AutoRenew {
  engine_enabled: boolean; user_bot_enabled: boolean; time_enabled: boolean; remaining_time_threshold_seconds: number;
  traffic_enabled: boolean; remaining_traffic_threshold_bytes: number;
}
interface Versioned<T> { version: string | null; settings: T; help?: Record<string, { description?: string; default?: string }> }

function MaintenanceSection() {
  const load = useLoad<Maintenance>("/api/admin/maintenance");
  const action = useAction();
  const toast = useToast();
  const [message, setMessage] = useState("");
  const [confirm, setConfirm] = useState<boolean | null>(null);
  // eslint-disable-next-line react-hooks/set-state-in-effect -- adopt the saved message
  useEffect(() => { if (load.data) setMessage(load.data.message); }, [load.data]);
  const data = load.data;
  const dirty = Boolean(data && message.trim() !== data.message);
  useUnsavedGuard(dirty);
  const invalid = !message.trim() || message.length > 1000 || /[{}]/.test(message);
  const save = async (enabled: boolean) => {
    if (!data || invalid) return;
    const result = await action.run("POST", "/api/admin/maintenance", { customer_bot_enabled: enabled, message: message.trim(), expected_revision: data.revision });
    if (result.ok) {
      setConfirm(null);
      toast(enabled === data.customer_bot_enabled ? "پیام نگهداری ذخیره شد." : enabled ? "ربات کاربران دوباره فعال شد." : "حالت نگهداری روشن شد.", "good");
      load.reload();
    } else if (!result.ok && result.code === "stale") {
      setConfirm(null);
      load.reload();
    }
  };
  return (
    <section className="card stack">
      <div className="section-head">
        <h2>حالت نگهداری ربات کاربران</h2>
        {data ? <StatusChip tone={data.customer_bot_enabled ? "good" : "bad"}>{data.customer_bot_enabled ? "ربات فعال است" : "در حالت نگهداری"}</StatusChip> : null}
      </div>
      <LoadGate status={load.status === "ready" && !data ? "loading" : load.status} onRetry={load.reload}>
        {data ? (
          <>
            <p className="muted">
              در حالت نگهداری، کاربران عادی فقط پیام زیر را می‌بینند و خرید، تمدید و بقیهٔ بخش‌ها بسته است. پشتیبانی و پیگیری پرداخت‌های قبلی باز می‌ماند،
              شارژ تمدید خودکار متوقف می‌شود ولی انتخاب کاربر حفظ می‌شود، سفارش‌ها لغو نمی‌شوند و پیامی برای کسی ارسال نمی‌شود. ادمین‌ها همچنان به ربات و این پنل دسترسی دارند.
            </p>
            <Field label="پیام نگهداری" hint={`${message.length.toLocaleString("fa-IR")} / ۱۰۰۰ · متن ساده؛ آکولاد { } مجاز نیست.`}>
              <textarea rows={3} dir="auto" value={message} onChange={(e) => setMessage(e.target.value)} aria-invalid={invalid} />
            </Field>
            {data.updated_at ? <span className="stamp">آخرین تغییر: {dateTime(data.updated_at)}</span> : null}
            {action.error && confirm === null ? <Notice>{action.error}</Notice> : null}
            <div className="row">
              <button type="button" className={`button${data.customer_bot_enabled ? " danger" : ""}`} disabled={invalid || action.busy} onClick={() => setConfirm(!data.customer_bot_enabled)}>
                {data.customer_bot_enabled ? "روشن کردن حالت نگهداری" : "فعال کردن دوبارهٔ ربات"}
              </button>
              {dirty ? <button type="button" className="button ghost" disabled={invalid || action.busy} onClick={() => void save(data.customer_bot_enabled)}>ذخیرهٔ پیام</button> : null}
            </div>
            {confirm !== null ? (
              <ConfirmDialog
                title={confirm ? "فعال کردن دوبارهٔ ربات" : "روشن کردن حالت نگهداری"}
                danger={!confirm}
                busy={action.busy}
                error={action.error}
                confirmLabel={confirm ? "فعال شود" : "حالت نگهداری روشن شود"}
                onCancel={() => setConfirm(null)}
                onConfirm={() => void save(confirm)}
                summary={confirm
                  ? <p>همهٔ کاربران دوباره به منوی کامل ربات دسترسی پیدا می‌کنند و شارژ تمدید خودکار از ارزیابی بعدی ادامه می‌یابد.</p>
                  : <p>از همین لحظه کاربران عادی فقط پیام نگهداری را می‌بینند و شارژ تمدید خودکار متوقف می‌شود. در شرایط اضطراری مالک می‌تواند از سرور با <bdi dir="ltr">python -m flexvpn.bot_content enable-bot</bdi> ربات را دوباره فعال کند.</p>}
              />
            ) : null}
          </>
        ) : null}
      </LoadGate>
    </section>
  );
}

const hoursOf = (seconds: number) => (seconds % 3600 === 0 ? String(seconds / 3600) : "");
const gbOf = (bytes: number) => (bytes % 1_000_000 === 0 ? String(bytes / 1_000_000_000) : "");

function AutoRenewSection({ canManage }: { canManage: boolean }) {
  const load = useLoad<Versioned<AutoRenew>>("/api/admin/auto-renew/settings");
  const action = useAction();
  const toast = useToast();
  const [draft, setDraft] = useState<AutoRenew | null>(null);
  const [hours, setHours] = useState("");
  const [gb, setGb] = useState("");
  useEffect(() => {
    if (!load.data) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- adopt saved settings
    setDraft(load.data.settings);
    setHours(hoursOf(load.data.settings.remaining_time_threshold_seconds));
    setGb(gbOf(load.data.settings.remaining_traffic_threshold_bytes));
  }, [load.data]);
  const saved = load.data?.settings;
  // An untouched field keeps its exact stored value even when it is not a whole hour/MB.
  const seconds = saved && hours === hoursOf(saved.remaining_time_threshold_seconds) ? saved.remaining_time_threshold_seconds : (positiveInt(hours, 8760) ?? 0) * 3600;
  const bytes = saved && gb === gbOf(saved.remaining_traffic_threshold_bytes) ? saved.remaining_traffic_threshold_bytes : gbToBytes(gb) ?? 0;
  const next = draft ? { ...draft, remaining_time_threshold_seconds: seconds, remaining_traffic_threshold_bytes: bytes } : null;
  const dirty = Boolean(next && saved && JSON.stringify(next) !== JSON.stringify(saved));
  useUnsavedGuard(dirty);
  const invalid = !next || seconds <= 0 || bytes <= 0;
  const flag = (key: keyof AutoRenew, text: string, hint: string) => (
    <label className="toggle-row">
      <span><strong>{text}</strong><br /><span className="muted">{hint}</span></span>
      <input type="checkbox" disabled={!canManage} checked={Boolean(draft?.[key])} onChange={(e) => draft && setDraft({ ...draft, [key]: e.target.checked })} />
    </label>
  );
  const submit = async () => {
    if (!next || invalid) return;
    const fresh = await fetch("/api/admin/auto-renew/settings", { cache: "no-store" }).then((r) => (r.ok ? r.json() : null)).catch(() => null) as Versioned<AutoRenew> | null;
    if (fresh && fresh.version !== load.data?.version) {
      toast("ادمین دیگری تنظیمات را تغییر داده؛ مقدار تازه بارگذاری شد.", "bad");
      load.reload();
      return;
    }
    const result = await action.run("POST", "/api/admin/auto-renew/settings", next);
    if (result.ok) {
      toast("تنظیمات تمدید خودکار ذخیره شد و از ارزیابی بعدی اعمال می‌شود.", "good");
      load.reload();
    }
  };
  return (
    <form className="card stack" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
      <h2>تمدید خودکار</h2>
      <LoadGate status={load.status === "ready" && !draft ? "loading" : load.status} onRetry={load.reload}>
        {draft ? (
          <>
            <p className="muted">تمدید خودکار فقط از کیف پول و فقط برای سرویس‌هایی که کاربر خودش روشن کرده انجام می‌شود. تغییرها روی ارزیابی‌های بعدی اثر دارند و شرایط سرویس‌های قبلی را تغییر نمی‌دهند.</p>
            {flag("engine_enabled", "موتور تمدید خودکار", "خاموش کردن، شارژ همهٔ تمدیدهای خودکار را متوقف می‌کند؛ انتخاب کاربران حفظ می‌شود.")}
            {flag("user_bot_enabled", "اجازهٔ شارژ از سمت ربات کاربران", "توقف جداگانهٔ شارژ تمدید خودکار؛ حالت نگهداری هم شارژ را متوقف می‌کند.")}
            {flag("time_enabled", "شرط زمان باقی‌مانده", "وقتی زمان باقی‌مانده به آستانه برسد تمدید آغاز می‌شود.")}
            <Field label="آستانهٔ زمان (ساعت)" hint={hours === "" && saved ? `مقدار فعلی ${saved.remaining_time_threshold_seconds.toLocaleString("fa-IR")} ثانیه است و بدون تغییر حفظ می‌شود.` : undefined}>
              <input inputMode="numeric" dir="ltr" disabled={!canManage} value={hours} onChange={(e) => setHours(e.target.value)} />
            </Field>
            {flag("traffic_enabled", "شرط حجم باقی‌مانده", "وقتی حجم باقی‌مانده به آستانه برسد تمدید آغاز می‌شود.")}
            <Field label="آستانهٔ حجم (گیگابایت اعشاری)" hint={`فعلی: ${formatBytes(saved?.remaining_traffic_threshold_bytes)}`}>
              <input inputMode="decimal" dir="ltr" disabled={!canManage} value={gb} onChange={(e) => setGb(e.target.value)} />
            </Field>
            {invalid ? <Notice tone="warn">آستانه‌ها باید عدد مثبت باشند.</Notice> : null}
            {action.error ? <Notice>{action.error}</Notice> : null}
            {dirty && canManage ? <StickyActions dirty={dirty} busy={action.busy} disabled={invalid} onCancel={() => load.reload()} /> : null}
          </>
        ) : null}
      </LoadGate>
    </form>
  );
}

function ValiditySection() {
  const load = useLoad<Versioned<Record<string, string>>>("/api/admin/service-validity/settings");
  const titles: Record<string, string> = { new_service: "سرویس جدید", expired_renewal: "تمدید سرویس منقضی‌شده" };
  return (
    <section className="card stack">
      <h2>شروع اعتبار سرویس</h2>
      <LoadGate status={load.status === "ready" && !load.data ? "loading" : load.status} onRetry={load.reload}>
        {load.data ? (
          <>
            <dl className="facts">
              {Object.entries(load.data.settings).map(([key]) => (
                <div key={key} style={{ display: "contents" }}>
                  <dt>{titles[key] ?? key}</dt>
                  <dd>{load.data?.help?.[key]?.description ?? "از اولین اتصال"}</dd>
                </div>
              ))}
            </dl>
            <p className="muted">این قاعده تنها مقدار تأییدشده است (شروع از اولین اتصال)، بنابراین گزینهٔ دیگری برای انتخاب وجود ندارد. تمدید سرویس فعال زمان را از لحظهٔ تمدید برای مدت پلن جدید شروع می‌کند و حجم باقی‌مانده منتقل می‌شود.</p>
          </>
        ) : null}
      </LoadGate>
    </section>
  );
}

export default function BotSettings() {
  const { profile } = useAdmin();
  const can = (code: string) => profile.is_owner || profile.permissions.includes(code);
  return (
    <>
      <PageHeader title="تنظیمات ربات" help={routeFor("/bot-settings")?.help} subtitle="هر بخش با دسترسی خودش نمایش داده می‌شود و هر ذخیره در لاگ فعالیت‌ها ثبت می‌شود." />
      <div className="stack">
        {can("maintenance.manage") ? <MaintenanceSection /> : null}
        {can("auto_renew.read") ? <AutoRenewSection canManage={can("auto_renew.manage")} /> : null}
        {can("subscriptions.read") ? <ValiditySection /> : null}
      </div>
    </>
  );
}
