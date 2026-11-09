"use client";

import { useEffect, useId, useState, type FormEvent } from "react";

import { useAction, useLoad } from "../../components/hooks";
import { useAdmin } from "../../components/session";
import { EditorLayout, FieldError, StickyActions, useUnsavedGuard } from "../../components/studio";
import { useToast } from "../../components/toast";
import { Field, LoadGate, Notice, PageHeader } from "../../components/ui";
import { normalizeSupport, SUPPORT_LIMITS, supportProblems, type SupportConfig } from "../../lib/communications";
import { routeFor } from "../../lib/routes";

const PATH = "/api/admin/customer-controls/configuration/support";
const same = (a: SupportConfig, b: SupportConfig) => a.label === b.label && a.message === b.message && (a.contact_url ?? "") === (b.contact_url ?? "");

export default function SupportSettings() {
  const { api } = useAdmin();
  const toast = useToast();
  const load = useLoad<SupportConfig>(PATH);
  const action = useAction();
  const [draft, setDraft] = useState<SupportConfig | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const ids = { label: useId(), message: useId(), url: useId() };
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- adopt the saved configuration
    if (load.data) setDraft({ ...load.data, contact_url: load.data.contact_url ?? "" });
  }, [load.data]);
  const dirty = Boolean(draft && load.data && !same(normalizeSupport(draft), normalizeSupport({ ...load.data })));
  useUnsavedGuard(dirty);
  const problems = draft ? supportProblems(normalizeSupport(draft)) : {};
  const invalid = Object.keys(problems).length > 0;

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!draft || !load.data || invalid) return;
    // Advisory freshness check: never silently overwrite a newer saved version.
    const current = await api<SupportConfig>(PATH);
    if (current.ok && !same(current.data, load.data)) {
      setNotice("ادمین دیگری در این فاصله تنظیمات پشتیبانی را تغییر داده است. مقدار تازه بارگذاری شد؛ دوباره بررسی کنید.");
      load.reload();
      return;
    }
    const result = await action.run("POST", "/api/admin/customer-controls/support", normalizeSupport(draft));
    if (result.ok) {
      setNotice(null);
      toast("تنظیمات پشتیبانی ذخیره شد و در ربات نمایش داده می‌شود.", "good");
      load.reload();
    }
  };

  const shown = draft ? normalizeSupport(draft) : null;
  const form = draft ? (
    <form className="stack" onSubmit={(event) => void submit(event)}>
      <section className="card stack">
        <Field label="عنوان دکمهٔ پشتیبانی" help={{ title: "عنوان دکمه", text: "متنی که مشتری در بخش پشتیبانی ربات روی دکمه یا عنوان می‌بیند." }}>
          <input value={draft.label} maxLength={SUPPORT_LIMITS.label + 20} onChange={(event) => setDraft({ ...draft, label: event.target.value })} aria-invalid={Boolean(problems.label)} aria-describedby={ids.label} />
          <FieldError id={ids.label} message={problems.label} />
        </Field>
        <Field label="پیام پشتیبانی (اختیاری)" help={{ title: "پیام پشتیبانی", text: "توضیح کوتاه دربارهٔ ساعت پاسخ‌گویی یا روش پیگیری. به‌صورت متن ساده نمایش داده می‌شود." }}>
          <textarea value={draft.message} rows={5} dir="auto" maxLength={SUPPORT_LIMITS.message + 50} onChange={(event) => setDraft({ ...draft, message: event.target.value })} aria-invalid={Boolean(problems.message)} aria-describedby={ids.message} />
          <span className="counter">{draft.message.length.toLocaleString("fa-IR-u-nu-latn")} / {SUPPORT_LIMITS.message.toLocaleString("fa-IR-u-nu-latn")}</span>
          <FieldError id={ids.message} message={problems.message} />
        </Field>
        <Field label="نشانی تماس (اختیاری)" help={{ title: "نشانی تماس", text: "یک نشانی کامل http یا https مثل https://t.me/your_support. خالی بگذارید تا لینک خارجی نمایش داده نشود." }}>
          <input value={draft.contact_url ?? ""} dir="ltr" inputMode="url" type="url" placeholder="https://t.me/your_support" onChange={(event) => setDraft({ ...draft, contact_url: event.target.value })} aria-invalid={Boolean(problems.contact_url)} aria-describedby={ids.url} />
          <FieldError id={ids.url} message={problems.contact_url} />
        </Field>
      </section>
      <p className="muted">این بخش فقط همین سه تنظیم واقعی سرور را دارد؛ زمان پاسخ‌گویی تضمینی (SLA)، پاسخ خودکار یا دسته‌بندی جدید تیکت تعریف نشده‌اند.</p>
      {notice ? <Notice tone="warn">{notice}</Notice> : null}
      {action.error ? <Notice>{action.error}</Notice> : null}
      {dirty ? <StickyActions dirty={dirty} busy={action.busy} disabled={invalid} onCancel={() => load.data && setDraft({ ...load.data, contact_url: load.data.contact_url ?? "" })} /> : null}
    </form>
  ) : null;

  return (
    <>
      <PageHeader title="تنظیمات پشتیبانی" help={routeFor("/support-settings")?.help} subtitle="آنچه مشتری در بخش پشتیبانی ربات می‌بیند. هر ذخیره نسخهٔ جدید و ثبت در لاگ فعالیت‌ها دارد." />
      <LoadGate status={load.status === "ready" && !load.data ? "loading" : load.status} onRetry={load.reload}>
        {shown ? (
          <EditorLayout
            form={form}
            previewLabel="پیش‌نمایش در ربات"
            preview={
              <div className="tg-preview">
                <div className="tg-message" dir="auto">
                  <strong>{shown.label || "—"}</strong>
                  {shown.message ? `\n${shown.message}` : ""}
                  {shown.contact_url ? `\n${shown.contact_url}` : ""}
                </div>
              </div>
            }
          />
        ) : null}
      </LoadGate>
    </>
  );
}
