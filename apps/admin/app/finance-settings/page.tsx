"use client";

import { useState, type ReactNode } from "react";

import { Masthead, Pill, SettingGroup } from "../../components/console";
import { useCan } from "../../components/finance";
import { useAction, useLoad } from "../../components/hooks";
import { useUnsavedGuard } from "../../components/studio";
import { Badge, ConfirmDialog, Field, LoadGate, Notice } from "../../components/ui";
import { MAX_UPLIFT_TOMAN, RECEIPT_TYPES, buildPaymentPolicy, buildRefundPolicy, type PaymentPolicyForm } from "../../lib/finance";
import { dateTime } from "../../lib/format";
import { bpsToPercent, exactTomanToRials, formatBytes, formatDuration, formatTomanExact, percentToBps, positiveInt } from "../../lib/money";
import { routeFor } from "../../lib/routes";

interface PaymentPolicy {
  id: string | null; created_at: string | null; window_seconds: number; sms_grace_seconds: number; late_window_seconds: number;
  initial_uplift_toman: number; step_toman: number; max_uplift_toman: number; receipt_max_bytes: number; receipt_content_types: string[];
}
interface RefundPolicy { id: string; enabled: boolean; time_seconds: number; traffic_bytes: number; policy_text: string }
interface SmsPolicy {
  id: string | null; verification_mode: "SMS_ASSISTED" | "MANUAL"; replay_seconds: number; heartbeat_stale_seconds: number;
  heartbeat_offline_seconds: number; drift_min_samples: number; drift_unknown_percent: number; drift_window_seconds: number;
  unmatched_min_rial: number; unmatched_max_rial: number; recent_attempt_seconds: number;
}
const TYPE_LABELS: Record<string, string> = { "image/jpeg": "JPEG", "image/png": "PNG", "application/pdf": "PDF" };

function rialInput(rials: number): string {
  return rials % 10 ? `${Math.floor(rials / 10)}.${rials % 10}` : String(rials / 10);
}

// One versioned setting: current effective value, and a form only when the admin may publish.
function Setting({ title, help, version, editable, saved, children, editor }: {
  title: string; help: string; version: string | null | undefined; editable: boolean; saved: boolean;
  children: ReactNode; editor: (close: () => void) => ReactNode;
}) {
  const [open, setOpen] = useState(false);
  // An open editor holds an unpublished draft: warn before leaving (Studio foundation).
  useUnsavedGuard(open, "ویرایش این تنظیم هنوز منتشر نشده است. از این صفحه خارج می‌شوید؟");
  return (
    <section className="setgroup">
      <div className="setgroup-intro">
        <h2>{title}</h2>
        <div className="setgroup-status">
          {editable ? null : <Pill>فقط مشاهده</Pill>}
          {version === undefined ? null : <Pill tone={version ? "info" : "neutral"}>{version ? <>نسخهٔ {dateTime(version)}</> : "پیش‌فرض سرور"}</Pill>}
        </div>
        <p>{help}</p>
      </div>
      <div className="setgroup-body">
        <div className="setfacts">{children}</div>
        {saved ? <div className="setrow wide"><Notice tone="good">ذخیره شد و از این پس اعمال می‌شود.</Notice></div> : null}
        {version === null ? <div className="setrow wide"><p className="muted" style={{ margin: 0 }}>هنوز نسخه‌ای منتشر نشده؛ مقادیر پیش‌فرض سرور فعال است.</p></div> : null}
        {editable ? (
          open ? <div className="setgroup-editor">{editor(() => setOpen(false))}</div> : (
            <div className="setrow inline">
              <div className="setrow-label"><small>هر انتشار نسخهٔ جدیدی می‌سازد و فقط روی موارد بعدی اثر دارد.</small></div>
              <button type="button" className="btn ghost sm" onClick={() => setOpen(true)}>ویرایش</button>
            </div>
          )
        ) : null}
      </div>
    </section>
  );
}

function Publish({ title, summary, path, payload, error, onDone }: {
  title: string; summary: string; path: string; payload: Record<string, unknown> | null; error: string | null; onDone: () => void;
}) {
  const action = useAction();
  const [confirm, setConfirm] = useState(false);
  const submit = async () => {
    if (!payload) return;
    const result = await action.run("POST", path, payload);
    if (result.ok) {
      setConfirm(false);
      onDone();
    }
  };
  return (
    <>
      {error ? <Notice>{error}</Notice> : null}
      <div className="row"><button type="button" className="btn sm" disabled={!payload || action.busy} onClick={() => setConfirm(true)}>انتشار نسخهٔ جدید</button></div>
      {confirm ? (
        <ConfirmDialog
          title={title}
          summary={summary}
          confirmLabel="انتشار"
          busy={action.busy}
          error={action.error}
          onConfirm={() => void submit()}
          onCancel={() => { setConfirm(false); action.clear(); }}
        />
      ) : null}
    </>
  );
}

function PaymentSettings() {
  const can = useCan();
  const { status, data, reload } = useLoad<PaymentPolicy>("/api/admin/payments/policy");
  const [saved, setSaved] = useState(false);
  const [form, setForm] = useState<PaymentPolicyForm | null>(null);
  const current = data && !form
    ? {
        windowMinutes: String(data.window_seconds / 60), smsGraceMinutes: String(data.sms_grace_seconds / 60),
        lateWindowMinutes: String(data.late_window_seconds / 60), initialUplift: String(data.initial_uplift_toman),
        step: String(data.step_toman), maxUplift: String(data.max_uplift_toman),
        receiptMb: String(Math.max(1, Math.round(data.receipt_max_bytes / 1_000_000))), types: data.receipt_content_types,
      }
    : form;
  const built = current ? buildPaymentPolicy(current) : null;
  // An untouched receipt limit keeps its exact stored byte value (it may not be whole megabytes).
  const unchangedMb = data ? String(Math.max(1, Math.round(data.receipt_max_bytes / 1_000_000))) : null;
  if (built?.ok && data && current?.receiptMb === unchangedMb) built.payload.receipt_max_bytes = data.receipt_max_bytes;
  const set = (patch: Partial<PaymentPolicyForm>) => current && setForm({ ...current, ...patch });
  return (
    <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
      {data && current ? (
        <Setting
          title="سیاست پرداخت کارت‌به‌کارت"
          help="مهلت پرداخت، مهلت اضافهٔ پیامک، رسید دیرهنگام و افزایش یکتای مبلغ. پرداخت‌های در جریان با نسخهٔ خودشان ادامه می‌یابند."
          version={data.created_at}
          editable={can("payments.manage")}
          saved={saved}
          editor={(close) => (
            <div className="stack">
              <div className="field-grid">
                <Field label="مهلت پرداخت (دقیقه)"><input dir="ltr" inputMode="numeric" value={current.windowMinutes} onChange={(e) => set({ windowMinutes: e.target.value })} /></Field>
                <Field label="مهلت اضافهٔ پیامک (دقیقه)" help={{ title: "مهلت اضافهٔ پیامک", text: "پیامکی که کمی بعد از پایان مهلت برسد ولی زمان بانکی آن داخل مهلت باشد، هنوز قابل تطبیق است." }}>
                  <input dir="ltr" inputMode="numeric" value={current.smsGraceMinutes} onChange={(e) => set({ smsGraceMinutes: e.target.value })} />
                </Field>
                <Field label="مهلت رسید دیرهنگام (دقیقه)"><input dir="ltr" inputMode="numeric" value={current.lateWindowMinutes} onChange={(e) => set({ lateWindowMinutes: e.target.value })} /></Field>
                <Field label="افزایش یکتای اولیه (تومان)" help={{ title: "افزایش یکتا", text: "مبلغ کوچکی که برای یکتاکردن مبلغ واریز اضافه می‌شود؛ هرگز از قیمت کم نمی‌شود.", warning: "مقدار صفر یعنی ابتدا مبلغ دقیق بدون افزایش پیشنهاد شود." }}>
                  <input dir="ltr" inputMode="numeric" value={current.initialUplift} onChange={(e) => set({ initialUplift: e.target.value })} />
                </Field>
                <Field label="گام افزایش (تومان)"><input dir="ltr" inputMode="numeric" value={current.step} onChange={(e) => set({ step: e.target.value })} /></Field>
                <Field label="سقف افزایش (تومان)" help={{ title: "سقف افزایش", text: "حداکثر مجاز 1,500 تومان. پیشنهاد: شروع 1، گام 1، سقف 1,500؛ تا برای هر کارت مبلغ‌های یکتای کافی و غیرپشت‌سرهم وجود داشته باشد.", warning: "سقف کوچک‌تر یعنی مبلغ‌های کمتر؛ اگر همه در حال استفاده باشند، مشتری پیام «موقتاً در دسترس نیست» می‌بیند." }}>
                  <input dir="ltr" inputMode="numeric" value={current.maxUplift} onChange={(e) => set({ maxUplift: e.target.value })} />
                </Field>
                <Field label="حداکثر حجم رسید (مگابایت)"><input dir="ltr" inputMode="numeric" value={current.receiptMb} onChange={(e) => set({ receiptMb: e.target.value })} /></Field>
              </div>
              <div className="row">
                {RECEIPT_TYPES.map((type) => (
                  <label key={type} className="check">
                    <input type="checkbox" checked={current.types.includes(type)} onChange={(e) => set({ types: e.target.checked ? [...current.types, type] : current.types.filter((t) => t !== type) })} /> {TYPE_LABELS[type] ?? type}
                  </label>
                ))}
              </div>
              {data.max_uplift_toman > MAX_UPLIFT_TOMAN ? <Notice tone="warn">سیاست فعلی سقفی بالاتر از 1,500 تومان دارد؛ مبلغ‌ها حداکثر تا 1,500 تومان پیشنهاد می‌شوند. برای انتشار نسخهٔ جدید، سقف را اصلاح کنید.</Notice> : null}
              <Publish
                title="انتشار سیاست پرداخت"
                summary="از این پس پرداخت‌های جدید با این مقادیر ساخته می‌شوند؛ پرداخت‌های در جریان تغییر نمی‌کنند."
                path="/api/admin/payments/policy"
                payload={built?.ok ? built.payload : null}
                error={built && !built.ok ? built.error : null}
                onDone={() => { setForm(null); setSaved(true); close(); reload(); }}
              />
            </div>
          )}
        >
          <dl className="facts">
            <dt>مهلت پرداخت</dt><dd>{formatDuration(data.window_seconds)}</dd>
            <dt>مهلت اضافهٔ پیامک</dt><dd>{formatDuration(data.sms_grace_seconds)}</dd>
            <dt>مهلت رسید دیرهنگام</dt><dd>{formatDuration(data.late_window_seconds)}</dd>
            <dt>افزایش یکتا</dt><dd>{formatTomanExact(data.initial_uplift_toman * 10)} + گام {formatTomanExact(data.step_toman * 10)} تا سقف {formatTomanExact(data.max_uplift_toman * 10)}</dd>
            <dt>رسید</dt><dd>{data.receipt_content_types.map((t) => TYPE_LABELS[t] ?? t).join("، ")} تا {formatBytes(data.receipt_max_bytes)}</dd>
          </dl>
        </Setting>
      ) : null}
    </LoadGate>
  );
}

function RefundSettings() {
  const can = useCan();
  const { status, data, reload } = useLoad<RefundPolicy>("/api/admin/refunds/policy");
  const [saved, setSaved] = useState(false);
  const [draft, setDraft] = useState<{ enabled: boolean; hours: string; trafficMb: string; text: string } | null>(null);
  const form = draft ?? (data ? { enabled: data.enabled, hours: String(Math.floor(data.time_seconds / 3600)), trafficMb: String(Math.floor(data.traffic_bytes / 1_000_000)), text: data.policy_text } : null);
  const built = form ? buildRefundPolicy(form) : null;
  return (
    <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
      {data && form ? (
        <Setting
          title="سیاست بازپرداخت"
          help="هر دو شرط زمان (از لحظهٔ تسویه) و سقف مصرف باید برقرار باشد. درخواست‌های قبلی با سیاست زمان ثبت خود بررسی می‌شوند."
          version={undefined}
          editable={can("refunds.policy.manage")}
          saved={saved}
          editor={(close) => (
            <div className="stack">
              <label className="check"><input type="checkbox" checked={form.enabled} onChange={(e) => setDraft({ ...form, enabled: e.target.checked })} /> درخواست بازپرداخت توسط خود مشتری</label>
              <div className="field-grid">
                <Field label="مهلت از تسویه (ساعت)"><input dir="ltr" inputMode="numeric" value={form.hours} onChange={(e) => setDraft({ ...form, hours: e.target.value })} /></Field>
                <Field label="سقف مصرف (مگابایت)" help={{ title: "سقف مصرف", text: "مگابایت دهدهی: 200 مگابایت = 200,000,000 بایت." }}>
                  <input dir="ltr" inputMode="numeric" value={form.trafficMb} onChange={(e) => setDraft({ ...form, trafficMb: e.target.value })} />
                </Field>
              </div>
              <Field label="متن سیاست برای مشتری"><textarea rows={3} maxLength={2000} value={form.text} onChange={(e) => setDraft({ ...form, text: e.target.value })} /></Field>
              <Publish
                title="انتشار سیاست بازپرداخت"
                summary={`${form.enabled ? "درخواست توسط مشتری فعال" : "درخواست توسط مشتری غیرفعال"} · مهلت ${form.hours} ساعت · سقف ${form.trafficMb} مگابایت. درخواست‌های ثبت‌شده تغییر نمی‌کنند.`}
                path="/api/admin/refunds/policy"
                payload={built?.ok ? built.payload : null}
                error={built && !built.ok ? built.error : null}
                onDone={() => { setDraft(null); setSaved(true); close(); reload(); }}
              />
            </div>
          )}
        >
          <dl className="facts">
            <dt>درخواست توسط مشتری</dt><dd>{data.enabled ? <Badge tone="good">فعال</Badge> : <Badge>غیرفعال</Badge>}</dd>
            <dt>مهلت از تسویه</dt><dd>{formatDuration(data.time_seconds)}</dd>
            <dt>سقف مصرف</dt><dd>{(data.traffic_bytes / 1_000_000).toLocaleString("fa-IR-u-nu-latn")} مگابایت دهدهی ({formatBytes(data.traffic_bytes)})</dd>
          </dl>
        </Setting>
      ) : null}
    </LoadGate>
  );
}

function ReferralSettings() {
  const can = useCan();
  const { status, data, reload } = useLoad<{ id: string | null; rate_bps: number }>("/api/admin/customer-controls/referral-rate");
  const [saved, setSaved] = useState(false);
  const [draft, setDraft] = useState<string | null>(null);
  const value = draft ?? (data ? bpsToPercent(data.rate_bps) : "");
  const bps = percentToBps(value);
  return (
    <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
      {data ? (
        <Setting
          title="نرخ پورسانت معرفی"
          help="درصد ثابت از سهم پول واقعی هر خرید یا تمدید زیرمجموعهٔ مستقیم. پورسانت‌های ثبت‌شده با نرخ همان زمان باقی می‌مانند."
          version={undefined}
          editable={can("referral.manage")}
          saved={saved}
          editor={(close) => (
            <div className="stack">
              <Field label="درصد (0 تا 100، تا دو رقم اعشار)"><input dir="ltr" inputMode="decimal" value={value} onChange={(e) => setDraft(e.target.value)} /></Field>
              <Publish
                title="انتشار نرخ پورسانت"
                summary={`نرخ پورسانت از این پس ${bps === null ? "—" : bpsToPercent(bps)}٪ خواهد بود.`}
                path="/api/admin/customer-controls/referral-rate"
                payload={bps === null ? null : { rate_bps: bps }}
                error={bps === null ? "درصد معتبر نیست." : null}
                onDone={() => { setDraft(null); setSaved(true); close(); reload(); }}
              />
            </div>
          )}
        >
          <dl className="facts"><dt>نرخ فعلی</dt><dd><strong>{bpsToPercent(data.rate_bps)}٪</strong>{data.id ? null : " (تعریف نشده)"}</dd></dl>
        </Setting>
      ) : null}
    </LoadGate>
  );
}

function SmsSettings() {
  const can = useCan();
  const { status, data, reload } = useLoad<SmsPolicy>("/api/admin/payments/sms-policy");
  const [saved, setSaved] = useState(false);
  const [draft, setDraft] = useState<Record<string, string> | null>(null);
  const form = draft ?? (data ? {
    verification_mode: data.verification_mode, replay: String(data.replay_seconds), stale: String(data.heartbeat_stale_seconds),
    offline: String(data.heartbeat_offline_seconds), samples: String(data.drift_min_samples), percent: String(data.drift_unknown_percent),
    drift_window: String(data.drift_window_seconds / 60), min: rialInput(data.unmatched_min_rial), max: rialInput(data.unmatched_max_rial),
    recent: String(data.recent_attempt_seconds / 60),
  } : null);
  const set = (key: string, value: string) => form && setDraft({ ...form, [key]: value });
  let payload: Record<string, unknown> | null = null;
  let error: string | null = null;
  if (form) {
    const numbers = {
      replay: positiveInt(form.replay, 3600), stale: positiveInt(form.stale, 86400), offline: positiveInt(form.offline, 172800),
      samples: positiveInt(form.samples, 10000), percent: positiveInt(form.percent, 100), drift: positiveInt(form.drift_window, 1440),
      recent: positiveInt(form.recent, 1440), min: exactTomanToRials(form.min), max: exactTomanToRials(form.max),
    };
    if (Object.values(numbers).some((value) => value === null)) error = "همهٔ مقادیر باید عدد مثبت و در محدودهٔ مجاز باشند.";
    else if (numbers.stale! < 30 || numbers.offline! < 60) error = "آستانهٔ مشکوک حداقل 30 و قطع استنباطی حداقل 60 ثانیه است.";
    else if (numbers.stale! >= numbers.offline!) error = "آستانهٔ قطع استنباطی باید بیشتر از آستانهٔ مشکوک باشد.";
    else if (numbers.min! > numbers.max!) error = "بازهٔ مبلغ اعلان نامعتبر است.";
    else payload = {
      verification_mode: form.verification_mode, replay_seconds: numbers.replay, heartbeat_stale_seconds: numbers.stale,
      heartbeat_offline_seconds: numbers.offline, drift_min_samples: numbers.samples, drift_unknown_percent: numbers.percent,
      drift_window_seconds: numbers.drift! * 60, unmatched_min_rial: numbers.min, unmatched_max_rial: numbers.max,
      recent_attempt_seconds: numbers.recent! * 60,
    };
  }
  return (
    <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
      {data && form ? (
        <Setting
          title="تأیید پرداخت با پیامک"
          help="در حالت «با کمک پیامک» واریز دقیق و بدون ابهام خودکار تأیید می‌شود؛ در حالت «دستی» همهٔ پرداخت‌ها به بررسی ادمین می‌روند. حداقل‌ها توسط سرور اعمال می‌شوند."
          version={data.id ? undefined : null}
          editable={can("sms.manage")}
          saved={saved}
          editor={(close) => (
            <div className="stack">
              <Field label="روش تأیید">
                <select value={form.verification_mode} onChange={(e) => set("verification_mode", e.target.value)}>
                  <option value="SMS_ASSISTED">با کمک پیامک</option>
                  <option value="MANUAL">فقط بررسی دستی</option>
                </select>
              </Field>
              <div className="field-grid">
                <Field label="بازهٔ پذیرش امضا (ثانیه)" help={{ title: "ضد تکرار", text: "درخواست پیامکی که زمان امضای آن قدیمی‌تر باشد پذیرفته نمی‌شود (30 تا 3600 ثانیه)." }}>
                  <input dir="ltr" inputMode="numeric" value={form.replay} onChange={(e) => set("replay", e.target.value)} />
                </Field>
                <Field label="اتصال مشکوک گوشی پس از (ثانیه)" help={{ title: "اتصال مشکوک", text: "اگر این مدت هیچ Ping یا پیامک امضاشده‌ای نرسد، گوشی «مشکوک» نشان داده می‌شود؛ اعلانی ارسال نمی‌شود. برای Ping ثابت 45 ثانیه‌ای مقدار اولیه 70 است." }}>
                  <input dir="ltr" inputMode="numeric" value={form.stale} onChange={(e) => set("stale", e.target.value)} />
                </Field>
                <Field label="قطع استنباطی گوشی پس از (ثانیه)" help={{ title: "قطع استنباطی", text: "اگر این مدت هیچ ارتباط امضاشده‌ای نرسد، سرور قطع را استنباط و به مدیران اعلام می‌کند. برای Ping ثابت 45 ثانیه‌ای مقدار اولیه 115 است (حدود دو Ping ازدست‌رفته). بازهٔ Ping خود گوشی از اینجا تغییر نمی‌کند و بر تأیید پرداخت اثری ندارد." }}>
                  <input dir="ltr" inputMode="numeric" value={form.offline} onChange={(e) => set("offline", e.target.value)} />
                </Field>
                <Field label="حداقل نمونه برای تعلیق قالب"><input dir="ltr" inputMode="numeric" value={form.samples} onChange={(e) => set("samples", e.target.value)} /></Field>
                <Field label="درصد پیامک ناشناخته برای تعلیق"><input dir="ltr" inputMode="numeric" value={form.percent} onChange={(e) => set("percent", e.target.value)} /></Field>
                <Field label="بازهٔ سنجش تعلیق (دقیقه)"><input dir="ltr" inputMode="numeric" value={form.drift_window} onChange={(e) => set("drift_window", e.target.value)} /></Field>
                <Field label="حداقل مبلغ اعلان واریز نامرتبط (تومان)"><input dir="ltr" inputMode="decimal" value={form.min} onChange={(e) => set("min", e.target.value)} /></Field>
                <Field label="حداکثر مبلغ اعلان واریز نامرتبط (تومان)"><input dir="ltr" inputMode="decimal" value={form.max} onChange={(e) => set("max", e.target.value)} /></Field>
                <Field label="بازهٔ سفارش‌های اخیر برای اعلان (دقیقه)"><input dir="ltr" inputMode="numeric" value={form.recent} onChange={(e) => set("recent", e.target.value)} /></Field>
              </div>
              <Publish
                title="انتشار تنظیمات پیامک"
                summary={form.verification_mode === "MANUAL" ? "از این پس هیچ پرداختی با پیامک خودکار تأیید نمی‌شود و همه به بررسی دستی می‌روند." : "پیامک‌های امضاشدهٔ واریز دقیق از گوشی‌های فعال و قالب‌های خودکار، پرداخت را خودکار تأیید می‌کنند."}
                path="/api/admin/payments/sms-policy"
                payload={payload}
                error={error}
                onDone={() => { setDraft(null); setSaved(true); close(); reload(); }}
              />
            </div>
          )}
        >
          <dl className="facts">
            <dt>روش تأیید</dt><dd>{data.verification_mode === "MANUAL" ? "فقط بررسی دستی" : "با کمک پیامک"}</dd>
            <dt>اتصال گوشی</dt><dd>مشکوک پس از {formatDuration(data.heartbeat_stale_seconds)}، قطع استنباطی پس از {formatDuration(data.heartbeat_offline_seconds)} (فقط گزارش؛ بر تأیید پرداخت اثر ندارد)</dd>
            <dt>تعلیق قالب</dt><dd>{data.drift_unknown_percent.toLocaleString("fa-IR-u-nu-latn")}٪ ناشناخته از حداقل {data.drift_min_samples.toLocaleString("fa-IR-u-nu-latn")} پیامک در {formatDuration(data.drift_window_seconds)}</dd>
            <dt>اعلان واریز نامرتبط</dt><dd>{formatTomanExact(data.unmatched_min_rial)} تا {formatTomanExact(data.unmatched_max_rial)}</dd>
          </dl>
        </Setting>
      ) : null}
    </LoadGate>
  );
}

const UNSUPPORTED = [
  "پاداش درصدی پلکانی شارژ کیف پول",
  "قیمت ویژهٔ نمایندگان (عمده‌فروشی)",
  "تعداد نمایش هشدار و تأخیر پنج‌ثانیه‌ای بازپرداخت",
  "نماد بانک‌ها (بارگذاری تصویر)",
];

export default function FinanceSettings() {
  const can = useCan();
  const help = routeFor("/finance-settings")?.help;
  return (
    <>
      <Masthead title="تنظیمات مالی" help={help} lede="سیاست پرداخت کارت‌به‌کارت، تأیید با پیامک، بازپرداخت و پورسانت معرفی. هر بخش مقدار فعلی را نشان می‌دهد و با «ویرایش» نسخهٔ تازه منتشر می‌شود." />
      <div className="settings-page">
        {can("payments.manage") ? <PaymentSettings /> : null}
        {can("sms.read") ? <SmsSettings /> : null}
        {can("refunds.read") ? <RefundSettings /> : null}
        {can("referral.read") ? <ReferralSettings /> : null}
        <SettingGroup
          title="هنوز در سرور قابل تنظیم نیست"
          text="این موارد در مشخصات تأییدشده آمده‌اند ولی سرور هنوز تنظیم ذخیره‌شده‌ای برای آن‌ها ندارد؛ بنابراین اینجا فرم ذخیره ندارند."
        >
          {UNSUPPORTED.map((item) => (
            <div key={item} className="setrow wide"><div className="setrow-label"><span>{item}</span></div></div>
          ))}
        </SettingGroup>
      </div>
    </>
  );
}
