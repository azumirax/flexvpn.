"use client";

import { useEffect, useState, type FormEvent } from "react";

import { useAction, useLoad } from "../../components/hooks";
import { useAdmin } from "../../components/session";
import { StickyActions, useUnsavedGuard } from "../../components/studio";
import { useToast } from "../../components/toast";
import { Badge, ConfirmDialog, Field, LoadGate, Notice, PageHeader, StateCard, StatusChip } from "../../components/ui";
import {
  ageText, archiveLabel, BACKUP_ERRORS, backupOverdue, backupPolicyProblems, bytesText, DELIVERY, EXCLUDED, RUN_STATES, RUN_TRIGGERS,
  type BackupPolicy, type BackupRun, type BackupStatus, type Verification,
} from "../../lib/b3";
import { dateTime, label } from "../../lib/format";
import { nonNegativeInt } from "../../lib/money";
import { routeFor } from "../../lib/routes";

const fa = (value: number) => value.toLocaleString("fa-IR-u-nu-latn");
const tone = (state: string) => (state === "succeeded" ? "good" : state === "failed" ? "bad" : state === "deleted" ? "neutral" : "warn");

function PolicyEditor({ status, onSaved, canManage }: { status: BackupStatus; onSaved: () => void; canManage: boolean }) {
  const [draft, setDraft] = useState<BackupPolicy>(status.policy);
  const action = useAction();
  const toast = useToast();
  // eslint-disable-next-line react-hooks/set-state-in-effect -- adopt the saved policy
  useEffect(() => setDraft(status.policy), [status.policy]);
  const dirty = JSON.stringify(draft) !== JSON.stringify(status.policy);
  useUnsavedGuard(dirty);
  const problems = backupPolicyProblems(draft);
  const number = (key: "interval_hours" | "retention_count" | "receipt_images", value: string) =>
    setDraft({ ...draft, [key]: nonNegativeInt(value, 9999) ?? Number.NaN });
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (Object.keys(problems).length) return;
    const result = await action.run("POST", "/api/admin/backups/policy", { ...draft, expected_revision: status.policy_revision });
    if (result.ok) {
      toast("سیاست پشتیبان‌گیری ذخیره شد و از اجرای بعدی اعمال می‌شود.", "good");
      onSaved();
    }
  };
  const toggle = (key: keyof BackupPolicy, text: string, hint: string) => (
    <label className="toggle-row">
      <span><strong>{text}</strong><br /><span className="muted">{hint}</span></span>
      <input type="checkbox" checked={Boolean(draft[key])} disabled={!canManage} onChange={(e) => setDraft({ ...draft, [key]: e.target.checked })} />
    </label>
  );
  return (
    <form className="card stack" onSubmit={(event) => void submit(event)}>
      <h2>زمان‌بندی و نگه‌داری</h2>
      {toggle("enabled", "پشتیبان‌گیری خودکار", "با روشن بودن، سرور در فاصلهٔ تعیین‌شده پشتیبان می‌گیرد (نیازمند اجرای worker با زمان‌بند).")}
      <div className="field-grid">
        <Field label="فاصلهٔ پشتیبان‌گیری (ساعت)" hint={problems.interval_hours}>
          <input inputMode="numeric" dir="ltr" disabled={!canManage} value={Number.isNaN(draft.interval_hours) ? "" : draft.interval_hours} onChange={(e) => number("interval_hours", e.target.value)} />
        </Field>
        <Field label="تعداد نسخه‌های نگه‌داری‌شده" hint={problems.retention_count ?? "نسخه‌های قدیمی‌تر فقط پس از یک پشتیبان موفق جدید حذف می‌شوند. پشتیبان اضطراری خودکار حذف نمی‌شود."}>
          <input inputMode="numeric" dir="ltr" disabled={!canManage} value={Number.isNaN(draft.retention_count) ? "" : draft.retention_count} onChange={(e) => number("retention_count", e.target.value)} />
        </Field>
        <Field label="تعداد تصویر رسیدهای اخیر" hint={problems.receipt_images ?? "رسیدهای قدیمی‌تر در فایل نیستند؛ سابقهٔ مالی آن‌ها در پایگاه‌داده باقی می‌ماند."}>
          <input inputMode="numeric" dir="ltr" disabled={!canManage} value={Number.isNaN(draft.receipt_images) ? "" : draft.receipt_images} onChange={(e) => number("receipt_images", e.target.value)} />
        </Field>
      </div>
      {toggle("include_support_attachments", "پیوست‌های تیکت پشتیبانی", "فایل‌هایی که مشتری یا پشتیبان در تیکت فرستاده است.")}
      {toggle("include_sms_raw", "متن خام پیامک‌های بانکی", "شواهد اصلی پیامک؛ اطلاعات پردازش‌شده همیشه در پایگاه‌داده هست.")}
      {toggle("telegram_delivery", "ارسال به ربات پشتیبان تلگرام", status.telegram_destination_configured ? "مقصد اختصاصی روی سرور تنظیم شده است. فایل‌های بزرگ‌تر از 49 مگابایت ارسال نمی‌شوند." : "مقصد روی سرور تنظیم نشده است (فرمان config set-backup-bot در مدیر سرور)؛ تا آن زمان چیزی ارسال نمی‌شود.")}
      {action.error ? <Notice>{action.error}</Notice> : null}
      {dirty && canManage ? <StickyActions dirty={dirty} busy={action.busy} disabled={Object.keys(problems).length > 0} onCancel={() => setDraft(status.policy)} /> : null}
    </form>
  );
}

function RunRow({ run, canManage, canRestore, newest, onChanged }: { run: BackupRun; canManage: boolean; canRestore: boolean; newest: boolean; onChanged: () => void }) {
  const action = useAction();
  const toast = useToast();
  const [verification, setVerification] = useState<Verification | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [typed, setTyped] = useState("");
  const verify = async () => {
    const result = await action.run<Verification>("POST", `/api/admin/backups/${run.id}/verify`);
    if (result.ok) setVerification(result.data);
  };
  const remove = async () => {
    const result = await action.run("POST", `/api/admin/backups/${run.id}/delete`, { confirm_name: typed });
    if (result.ok) {
      setDeleting(false);
      toast("پشتیبان حذف شد.", "good");
      onChanged();
    }
  };
  const excluded = Object.entries(run.excluded);
  return (
    <li className="stack tight">
      <div className="row between">
        <span className="row">
          <StatusChip tone={tone(run.state)}>{label(RUN_STATES, run.state)}</StatusChip>
          <Badge>{label(RUN_TRIGGERS, run.trigger)}</Badge>
          {run.state === "succeeded" ? <Badge tone={run.delivery_state === "failed" ? "warn" : "neutral"}>{label(DELIVERY, run.delivery_state)}</Badge> : null}
        </span>
        <span className="stamp">{dateTime(run.started_at)}</span>
      </div>
      {run.archive_name ? (
        <span className="muted">
          <bdi dir="ltr" className="wrap-anywhere">{archiveLabel(run.archive_name)}</bdi> · {bytesText(run.byte_size)}
          {run.file_count !== null ? ` · ${fa(run.file_count)} فایل خصوصی` : ""}
        </span>
      ) : null}
      {run.error_code ? <Notice tone="warn">{BACKUP_ERRORS[run.error_code] ?? run.error_code}</Notice> : null}
      {excluded.length ? <span className="muted">مستثنا: {excluded.map(([key, count]) => `${label(EXCLUDED, key)} (${fa(count)})`).join("، ")}</span> : null}
      {run.state === "succeeded" ? (
        <div className="row">
          {canManage ? <a className="btn ghost" href={`/api/backups/${run.id}/download`} download>دانلود ZIP</a> : null}
          {canRestore ? <button type="button" className="btn ghost" disabled={action.busy} onClick={() => void verify()}>{action.busy ? "در حال بررسی…" : "اعتبارسنجی برای بازیابی"}</button> : null}
          {canManage && !newest ? <button type="button" className="btn ghost" onClick={() => { setTyped(""); setDeleting(true); }}>حذف</button> : null}
        </div>
      ) : null}
      {verification ? (
        verification.valid ? (
          <Notice tone="good">
            سالم است: {fa(verification.entries ?? 0)} ورودی با چک‌سام درست، {fa(verification.dump_objects ?? 0)} شیء پایگاه‌داده،
            نسخهٔ پایگاه‌داده {verification.schema_relation === "current" ? "همین نسخهٔ فعلی" : "قدیمی‌تر (پس از بازیابی مهاجرت لازم است)"}.
          </Notice>
        ) : <Notice>{BACKUP_ERRORS[verification.error_code ?? ""] ?? "فایل معتبر نیست."}</Notice>
      ) : null}
      {action.error && !deleting ? <Notice>{action.error}</Notice> : null}
      {deleting ? (
        <ConfirmDialog
          title="حذف دائمی پشتیبان"
          danger
          busy={action.busy}
          error={action.error}
          confirmLabel="حذف دائمی"
          onCancel={() => setDeleting(false)}
          onConfirm={() => void remove()}
          summary={<p>فایل <bdi dir="ltr">{archiveLabel(run.archive_name ?? "")}</bdi> برای همیشه از سرور حذف می‌شود. برای تأیید، نام کامل فایل را وارد کنید.</p>}
        >
          <input dir="ltr" value={typed} onChange={(e) => setTyped(e.target.value)} aria-label="نام فایل برای تأیید" />
        </ConfirmDialog>
      ) : null}
    </li>
  );
}

export default function Backups() {
  const { profile } = useAdmin();
  const can = (code: string) => profile.is_owner || profile.permissions.includes(code);
  const load = useLoad<BackupStatus>("/api/admin/backups");
  const action = useAction();
  const toast = useToast();
  const status = load.data;
  const busy = status?.runs.some((run) => run.state === "queued" || run.state === "running") ?? false;
  const newest = status?.runs.find((run) => run.state === "succeeded")?.id;
  const start = async () => {
    const result = await action.run("POST", "/api/admin/backups");
    if (result.ok) {
      toast("پشتیبان در صف قرار گرفت؛ worker معمولاً ظرف یک دقیقه آن را اجرا می‌کند.", "good");
      load.reload();
    }
  };
  return (
    <>
      <PageHeader
        title="پشتیبان‌گیری و بازیابی"
        help={routeFor("/backups")?.help}
        subtitle="فایل ZIP شامل نسخهٔ کامل پایگاه‌داده و فایل‌های خصوصی لازم با فهرست چک‌سام. فایل رمز ندارد؛ فقط در مسیر خصوصی سرور و با دسترسی مالک قابل دریافت است."
        actions={
          <>
            <button type="button" className="btn ghost" onClick={load.reload}>به‌روزرسانی</button>
            {can("backups.manage") ? <button type="button" className="btn" disabled={busy || action.busy} onClick={() => void start()}>{busy ? "پشتیبان در جریان است" : "پشتیبان‌گیری الان"}</button> : null}
          </>
        }
      />
      <LoadGate status={load.status === "ready" && !status ? "loading" : load.status} onRetry={load.reload}>
        {status ? (
          <div className="stack">
            {action.error ? <Notice>{action.error}</Notice> : null}
            <section className="card stack">
              <div className="kpi-grid">
                <div className="kpi"><span>آخرین پشتیبان موفق</span><strong>{ageText(status.last_success_at)}</strong><small>{dateTime(status.last_success_at)}</small></div>
                <div className="kpi"><span>زمان‌بندی</span><strong>{status.policy.enabled ? `هر ${fa(status.policy.interval_hours)} ساعت` : "خاموش"}</strong><small>نگه‌داری {fa(status.policy.retention_count)} نسخه</small></div>
                <div className="kpi"><span>فضای آزاد دیسک پشتیبان</span><strong>{bytesText(status.free_bytes)}</strong><small>سقف هر فایل {bytesText(status.max_archive_bytes)}</small></div>
                <div className="kpi"><span>ارسال تلگرام</span><strong>{status.telegram_destination_configured ? (status.policy.telegram_delivery ? "روشن" : "خاموش") : "تنظیم‌نشده"}</strong></div>
              </div>
              {!status.storage_ready ? <Notice>پوشهٔ خصوصی پشتیبان روی سرور در دسترس یا امن نیست (باید متعلق به سرویس و با دسترسی 0700 باشد).</Notice> : null}
              {backupOverdue(status) ? <Notice tone="warn">آخرین پشتیبان موفق قدیمی‌تر از دو برابر فاصلهٔ زمان‌بندی است. وضعیت worker را بررسی کنید.</Notice> : null}
              {status.unknown_entries ? <Notice tone="warn">{fa(status.unknown_entries)} فایل ناشناخته یا نیمه‌کاره در پوشهٔ پشتیبان هست؛ خودکار حذف نمی‌شود.</Notice> : null}
            </section>
            <PolicyEditor status={status} onSaved={load.reload} canManage={can("backups.manage")} />
            <section className="card list">
              <h2>تاریخچه</h2>
              {status.runs.length === 0 ? <StateCard title="هنوز پشتیبانی گرفته نشده" text="اولین پشتیبان را دستی بگیرید یا زمان‌بندی را روشن کنید." /> : (
                <ul>{status.runs.map((run) => <RunRow key={run.id} run={run} newest={run.id === newest} canManage={can("backups.manage")} canRestore={can("backups.restore")} onChanged={load.reload} />)}</ul>
              )}
            </section>
            <section className="card stack">
              <h2>بازیابی (روال کنترل‌شده)</h2>
              <p>
                بازیابی هرگز با یک دکمه روی سرور اصلی انجام نمی‌شود. روال امن روی سرور و توسط اپراتور اجرا می‌شود:
              </p>
              <ol className="stack tight">
                <li>«اعتبارسنجی برای بازیابی» یا فرمان <bdi dir="ltr">backup verify-app ARCHIVE</bdi> در مدیر سرور (با همین نام فایلی که این صفحه نشان می‌دهد): چک‌سام همهٔ فایل‌ها، مسیرهای امن، نسخهٔ پایگاه‌داده و خوانا بودن نسخهٔ پایگاه‌داده.</li>
                <li>تمرین بدون خطر: ابزار پشتیبان سرویس worker (<bdi dir="ltr">backup_cli drill ARCHIVE</bdi>) در پایگاه‌دادهٔ موقت جدا بازیابی، تعداد ردیف‌ها، تراز دفتر کل و فایل‌ها را مقایسه و سپس پاک می‌کند.</li>
                <li>آماده‌سازی: <bdi dir="ltr">stage ARCHIVE --database NEW --files-root EMPTY --confirm SHA256</bdi> ابتدا از وضعیت فعلی پشتیبان اضطراری می‌گیرد، سپس در پایگاه‌داده و پوشهٔ جدید بازیابی و بررسی می‌کند.</li>
                <li>حالت نگهداری را روشن کنید، سرویس‌ها را متوقف کنید، تنظیم پایگاه‌داده و پوشهٔ فایل را به نسخهٔ جدید تغییر دهید و دوباره اجرا کنید. برای برگشت، تنظیم قبلی را برگردانید.</li>
              </ol>
            </section>
          </div>
        ) : null}
      </LoadGate>
    </>
  );
}
