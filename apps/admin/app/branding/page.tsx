"use client";

import { useEffect, useState } from "react";

import { useAction, useLoad } from "../../components/hooks";
import { useUnsavedGuard } from "../../components/studio";
import { useToast } from "../../components/toast";
import { Badge, ConfirmDialog, Field, LoadGate, Notice, PageHeader } from "../../components/ui";
import { brandProblem, PROFILE_FIELDS, type BrandForm, type BrandView, type ProfileField } from "../../lib/brand";
import { NEUTRAL_BRAND } from "../../lib/internal-name";
import { dateTime } from "../../lib/format";

const SYNC_STATUS: Record<string, string> = { succeeded: "اعمال و تأیید شد", partial: "بخشی اعمال شد", failed: "اعمال نشد" };
const SYNC_ERRORS: Record<string, string> = {
  "telegram.flood": "تلگرام موقتاً محدود کرده است؛ چند دقیقه بعد دوباره تلاش کنید.",
  "telegram.rejected": "تلگرام مقدار را نپذیرفت (طول یا قالب).",
  "telegram.unauthorized": "توکن ربات معتبر نیست.",
  "telegram.unreachable": "ارتباط با تلگرام برقرار نشد.",
  "telegram.failed": "خطای تلگرام.",
};

function formOf(view: BrandView): BrandForm {
  return { name: view.name, latinWordmark: view.latin_wordmark, description: view.description, shortDescription: view.short_description };
}

export default function Branding() {
  const brand = useLoad<BrandView>("/api/admin/brand");
  const save = useAction();
  const fix = useAction();
  const sync = useAction();
  const remote = useAction();
  const toast = useToast();
  const [form, setForm] = useState<BrandForm | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [fields, setFields] = useState<ProfileField[]>(["name"]);
  const [remoteValues, setRemoteValues] = useState<Record<string, string | null> | null>(null);
  const [fixing, setFixing] = useState<BrandView["literal_texts"][number] | null>(null);

  // eslint-disable-next-line react-hooks/set-state-in-effect -- adopt the saved brand
  useEffect(() => { if (brand.data) setForm(formOf(brand.data)); }, [brand.data]);
  const data = brand.data;
  const dirty = Boolean(data && form && JSON.stringify(form) !== JSON.stringify(formOf(data)));
  useUnsavedGuard(dirty);
  const problem = form ? brandProblem(form) : null;

  const submit = async () => {
    if (!form || !data || problem || save.busy) return;
    const result = await save.run<BrandView>("POST", "/api/admin/brand", {
      brand: {
        name: form.name,
        latin_wordmark: form.latinWordmark,
        description: form.description,
        short_description: form.shortDescription,
      },
      expected_revision: data.revision,
    });
    setConfirming(false);
    if (result.ok) toast("برند ذخیره شد؛ ربات، تصویر خانه و صفحه‌های وب از پیام بعدی آن را نشان می‌دهند.", "good");
    brand.reload();
  };
  const apply = async () => {
    if (!data?.revision || sync.busy || fields.length === 0) return;
    const result = await sync.run<BrandView>("POST", "/api/admin/brand/telegram-profile", { confirm: true, fields, expected_revision: data.revision });
    setSyncing(false);
    if (result.ok) toast(result.data.last_sync?.status === "succeeded" ? "پروفایل تلگرام به‌روز و بازخوانی شد." : "نتیجهٔ اعمال را در همین صفحه ببینید.", result.data.last_sync?.status === "succeeded" ? "good" : "bad");
    brand.reload();
  };
  const readRemote = async () => {
    const result = await remote.run<Record<string, string | null>>("GET", "/api/admin/brand/telegram-profile");
    if (result.ok) setRemoteValues(result.data);
  };
  const replace = async () => {
    if (!fixing || fix.busy) return;
    const result = await fix.run("POST", "/api/admin/brand/literal-texts", { kind: fixing.kind, key: fixing.key, expected_revision: fixing.revision || null });
    setFixing(null);
    if (result.ok) toast("متن با {{brand}} جایگزین شد.", "good");
    brand.reload();
  };

  return (
    <>
      <PageHeader
        title="برند فروشگاه"
        subtitle="نام تجاری همین نصب؛ در ربات، تصویر خانه، اعلان‌ها، پنل مدیریت و صفحهٔ پرداخت"
        help={{
          title: "برند",
          text: "هر نصب برند جداگانهٔ خودش را دارد. نام‌های فنی روی سرور (دستور مدیر سرور، پایگاه‌داده، متغیرها) تغییر نمی‌کنند و هیچ‌جا به کاربران نشان داده نمی‌شوند. نام بالای چت تلگرام فقط با «اعمال روی پروفایل تلگرام» عوض می‌شود و نام کاربری @ ربات هرگز تغییر نمی‌کند.",
        }}
      />
      <LoadGate status={brand.status === "ready" && !data ? "loading" : brand.status} onRetry={brand.reload}>
        {data && form ? (
          <div className="stack">
            <form className="card stack" onSubmit={(event) => { event.preventDefault(); if (!problem && dirty) setConfirming(true); }}>
              <div className="section-head">
                <h2>نام و نشان</h2>
                {data.is_default || data.internal_name_saved ? <Badge>پیش‌فرض</Badge> : <Badge tone="good">ذخیره‌شده</Badge>}
              </div>
              {data.is_default || data.internal_name_saved ? (
                <Notice tone="warn">هنوز نام تجاری ثبت نشده است؛ تا آن زمان ربات، اعلان‌ها و پنل به‌جای نام برند «{NEUTRAL_BRAND}» و صفحهٔ پرداخت «پرداخت» نشان می‌دهند.</Notice>
              ) : null}
              <div className="field-grid">
                <Field label="نام تجاری (فارسی یا انگلیسی)" hint="حداکثر 32 نویسه، مثلاً «Azumi VPN» یا «آزومی»">
                  <input value={form.name} maxLength={32} onChange={(e) => setForm({ ...form, name: e.target.value })} />
                </Field>
                <Field label="نشان لاتین روی تصویر خانه (اختیاری)" hint={data.suggested_wordmark ? `پیشنهاد: ${data.suggested_wordmark} — خالی یعنی بدون نشان روی تصویر` : "فقط حروف بزرگ لاتین، عدد، فاصله، نقطه و خط تیره؛ خالی یعنی بدون نشان"}>
                  <input dir="ltr" value={form.latinWordmark} maxLength={16} onChange={(e) => setForm({ ...form, latinWordmark: e.target.value.toUpperCase() })} />
                </Field>
                <Field label="توضیح کوتاه پروفایل تلگرام (اختیاری)" hint="حداکثر 120 نویسه">
                  <input value={form.shortDescription} maxLength={120} onChange={(e) => setForm({ ...form, shortDescription: e.target.value })} />
                </Field>
                <Field label="توضیح پروفایل تلگرام (اختیاری)" hint="حداکثر 512 نویسه؛ پیش از شروع ربات نمایش داده می‌شود">
                  <textarea rows={3} value={form.description} maxLength={512} onChange={(e) => setForm({ ...form, description: e.target.value })} />
                </Field>
              </div>
              <div className="card soft stack" aria-label="پیش‌نمایش">
                <strong>پیش‌نمایش</strong>
                <span>عنوان خانهٔ ربات: {form.name ? `داشبورد ${form.name}` : "داشبورد"}</span>
                <span>تصویر خانه: {form.latinWordmark ? <bdi dir="ltr">{form.latinWordmark}</bdi> : "بدون نشان (فقط سه کارت آمار)"}</span>
                <span>سربرگ پنل و صفحهٔ پرداخت: {form.name || `${NEUTRAL_BRAND} / پرداخت`}</span>
              </div>
              {problem ? <Notice tone="warn">{problem}</Notice> : null}
              {save.error ? <Notice>{save.error}</Notice> : null}
              <div className="row end">
                <button type="button" className="btn ghost sm" disabled={!dirty} onClick={() => setForm(formOf(data))}>انصراف</button>
                <button type="submit" className="btn" disabled={!dirty || Boolean(problem) || save.busy}>بررسی و ذخیره</button>
              </div>
            </form>

            <section className="card stack">
              <div className="section-head">
                <h2>پروفایل ربات در تلگرام</h2>
                {data.profile_in_sync === true ? <Badge tone="good">هماهنگ با برند فعلی</Badge> : data.last_sync ? <Badge tone="warn">ناهماهنگ</Badge> : <Badge>هنوز اعمال نشده</Badge>}
              </div>
              <p className="muted">نامی که بالای چت تلگرام دیده می‌شود (نام نمایشی ربات) جداگانه و فقط با تأیید مالک عوض می‌شود. ذخیرهٔ برند به‌تنهایی پروفایل تلگرام را تغییر نمی‌دهد. عکس پروفایل دست نمی‌خورد.</p>
              {data.last_sync ? (
                <div className="stack">
                  <span>آخرین اعمال: {dateTime(data.last_sync.created_at)} — {SYNC_STATUS[data.last_sync.status] ?? data.last_sync.status}</span>
                  {Object.entries(data.last_sync.result).map(([field, value]) => {
                    const item = value as { verified?: boolean; remote?: string | null; error?: string };
                    return (
                      <span key={field} className={item.verified ? undefined : "muted"}>
                        {PROFILE_FIELDS[field as ProfileField] ?? field}: {item.verified ? "تأیید شد" : item.error ? (SYNC_ERRORS[item.error] ?? item.error) : "با مقدار درخواستی یکی نیست"}
                        {item.remote !== undefined && item.remote !== null ? <> — مقدار فعلی تلگرام: <bdi>{item.remote || "خالی"}</bdi></> : null}
                      </span>
                    );
                  })}
                </div>
              ) : null}
              {remoteValues ? (
                <div className="stack">
                  {Object.entries(remoteValues).map(([field, value]) => (
                    <span key={field}>{PROFILE_FIELDS[field as ProfileField] ?? field} در تلگرام: <bdi>{value === null ? "خوانده نشد" : value || "خالی"}</bdi></span>
                  ))}
                </div>
              ) : null}
              {remote.error ? <Notice>{remote.error}</Notice> : null}
              {sync.error ? <Notice>{sync.error}</Notice> : null}
              <div className="row">
                <button type="button" className="btn ghost sm" disabled={remote.busy} onClick={() => void readRemote()}>خواندن وضعیت فعلی از تلگرام</button>
                {data.can_sync_profile ? (
                  <button type="button" className="btn sm" disabled={data.is_default || data.internal_name_saved || dirty || sync.busy} onClick={() => setSyncing(true)}>اعمال روی پروفایل تلگرام…</button>
                ) : (
                  <span className="muted">فقط مالک نصب می‌تواند پروفایل تلگرام را تغییر دهد.</span>
                )}
              </div>
              {data.is_default || data.internal_name_saved ? <p className="muted">ابتدا برند را ذخیره کنید.</p> : dirty ? <p className="muted">ابتدا تغییرات برند را ذخیره کنید.</p> : null}
            </section>

            {data.literal_texts.length ? (
              <section className="card stack">
                <h2>متن‌های سفارشی که نام داخلی پروژه را مستقیم نوشته‌اند</h2>
                <p className="muted">این متن‌ها را خودتان ویرایش کرده‌اید و ذخیرهٔ آن‌ها خودکار عوض نمی‌شود؛ ربات همین حالا هم به‌جای آن نام، نام برند را نشان می‌دهد. با تأیید شما فقط همان نام داخل متن با <bdi dir="ltr">{"{{brand}}"}</bdi> جایگزین می‌شود؛ بقیهٔ متن دست نمی‌خورد.</p>
                <ul className="list-plain">
                  {data.literal_texts.map((item) => (
                    <li key={`${item.kind}:${item.key}`} className="row">
                      <span>{item.kind === "content" ? "متن ربات" : "قالب اعلان"}: {item.label}</span>
                      <button type="button" className="btn ghost sm" onClick={() => setFixing(item)}>جایگزینی با نام برند…</button>
                    </li>
                  ))}
                </ul>
                {fix.error ? <Notice>{fix.error}</Notice> : null}
              </section>
            ) : null}
          </div>
        ) : null}
      </LoadGate>
      {confirming && form ? (
        <ConfirmDialog
          title="ذخیرهٔ برند"
          summary={`از پیام بعدی، «${form.name}» در ربات، اعلان‌ها، پنل مدیریت و صفحهٔ پرداخت نمایش داده می‌شود${form.latinWordmark ? ` و نشان ${form.latinWordmark} روی تصویر خانه` : " و تصویر خانه بدون نشان لاتین"}. پروفایل تلگرام تغییر نمی‌کند.`}
          confirmLabel="ذخیره"
          busy={save.busy}
          error={save.error}
          onConfirm={() => void submit()}
          onCancel={() => { setConfirming(false); save.clear(); }}
        />
      ) : null}
      {syncing && data ? (
        <ConfirmDialog
          title="اعمال روی پروفایل تلگرام"
          summary={`این کار پروفایل همین ربات را در تلگرام تغییر می‌دهد و بلافاصله نتیجه را بازخوانی می‌کند. نام کاربری @ و عکس پروفایل تغییر نمی‌کنند.`}
          confirmLabel="اعمال در تلگرام"
          busy={sync.busy}
          error={sync.error}
          onConfirm={() => void apply()}
          onCancel={() => { setSyncing(false); sync.clear(); }}
        >
          {(Object.keys(PROFILE_FIELDS) as ProfileField[]).map((field) => (
            <label key={field} className="check">
              <input
                type="checkbox"
                checked={fields.includes(field)}
                onChange={(e) => setFields(e.target.checked ? [...fields, field] : fields.filter((item) => item !== field))}
              />
              {PROFILE_FIELDS[field]}: <bdi>{field === "name" ? data.name : field === "short_description" ? data.short_description || "خالی" : data.description || "خالی"}</bdi>
            </label>
          ))}
          {fields.length === 0 ? <Notice tone="warn">دست‌کم یک مورد را انتخاب کنید.</Notice> : null}
        </ConfirmDialog>
      ) : null}
      {fixing ? (
        <ConfirmDialog
          title="جایگزینی نام در متن سفارشی"
          summary={`در «${fixing.label}» فقط نوشته‌های نام داخلی پروژه با نام برند جایگزین می‌شوند. نسخهٔ قبلی متن در تاریخچه می‌ماند.`}
          confirmLabel="جایگزینی"
          busy={fix.busy}
          error={fix.error}
          onConfirm={() => void replace()}
          onCancel={() => { setFixing(null); fix.clear(); }}
        />
      ) : null}
    </>
  );
}
