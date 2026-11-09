"use client";

import { useParams } from "next/navigation";
import { useEffect, useId, useMemo, useRef, useState, type FormEvent } from "react";

import { BackLink, useCan } from "../../../components/finance";
import { useLoad } from "../../../components/hooks";
import { Icon } from "../../../components/icons";
import { useAdmin } from "../../../components/session";
import { EditorLayout, FieldError, StickyActions, useUnsavedGuard } from "../../../components/studio";
import { useToast } from "../../../components/toast";
import { Badge, ConfirmDialog, HelpTip, LoadGate, Notice, PageHeader, StateCard } from "../../../components/ui";
import {
  buildTemplateSave,
  insertAt,
  MAX_TEMPLATE,
  renderPreview,
  STUDIO_ERRORS,
  templateInfo,
  templateProblem,
  VARIABLE_INFO,
  variableTitle,
  type TemplateCatalog,
} from "../../../lib/communications";
import { errorMessage } from "../../../lib/permissions";

export default function TemplateEditor() {
  const { key } = useParams<{ key: string }>();
  const can = useCan();
  const { request } = useAdmin();
  const toast = useToast();
  const manage = can("notification_settings.manage");
  const load = useLoad<TemplateCatalog>("/api/admin/customer-controls/notification-templates");
  const entry = load.data?.catalog[key];
  const override = load.data?.overrides[key] ?? null;
  const savedText = override?.text ?? entry?.default ?? "";
  const savedEnabled = override?.enabled !== false;
  const [text, setText] = useState<string | null>(null);
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [revision, setRevision] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirmReset, setConfirmReset] = useState(false);
  const keyRef = useRef<{ fingerprint: string; value: string } | null>(null);
  const inflight = useRef(false);
  const area = useRef<HTMLTextAreaElement>(null);
  const errorId = useId();

  // Adopt server state on first load; after a stale conflict keep the admin's draft but move to
  // the newest revision so the next save is checked against it.
  useEffect(() => {
    if (!load.data || !entry) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- adopt authoritative revision
    setRevision(load.data.revision);
    setText((current) => current ?? savedText);
    setEnabled((current) => current ?? savedEnabled);
  }, [load.data, entry, savedText, savedEnabled]);

  const draft = text ?? savedText;
  const on = enabled ?? savedEnabled;
  const dirty = Boolean(entry) && (draft !== savedText || on !== savedEnabled);
  useUnsavedGuard(dirty && manage);
  const problem = entry ? templateProblem(draft, entry.variables) : null;
  const preview = entry ? renderPreview(draft, entry.variables) : null;
  const info = templateInfo(key);
  const usedVariables = useMemo(() => new Set((draft.match(/\{([a-z_]+)\}/g) ?? []).map((m) => m.slice(1, -1))), [draft]);

  if (load.status === "ready" && load.data && !entry) {
    return <StateCard title="اعلان پیدا نشد" text="این رویداد در فهرست اعلان‌های سرور وجود ندارد." />;
  }

  const insert = (name: string) => {
    const node = area.current;
    const start = node?.selectionStart ?? draft.length;
    const end = node?.selectionEnd ?? draft.length;
    const next = insertAt(draft, start, end, `{${name}}`);
    setText(next.text);
    requestAnimationFrame(() => {
      node?.focus();
      node?.setSelectionRange(next.caret, next.caret);
    });
  };

  const save = async (nextText: string, nextEnabled: boolean) => {
    if (!entry || inflight.current) return;
    inflight.current = true;
    const body = buildTemplateSave(revision, nextEnabled, nextText, entry);
    const fingerprint = JSON.stringify(body);
    if (keyRef.current?.fingerprint !== fingerprint) keyRef.current = { fingerprint, value: crypto.randomUUID() };
    setBusy(true);
    setError(null);
    const result = await request<{ id: string }>("POST", `/api/admin/customer-controls/notification-templates/${key}`, body, keyRef.current.value);
    inflight.current = false;
    setBusy(false);
    if (result.ok) {
      keyRef.current = null;
      setText(null);
      setEnabled(null);
      setConfirmReset(false);
      toast(body.text === null && body.enabled ? "متن پیش‌فرض فعال شد." : "اعلان ذخیره شد و برای پیام‌های بعدی استفاده می‌شود.", "good");
      load.reload();
      return;
    }
    if (result.reason !== "unavailable") keyRef.current = null;
    if (result.reason === "conflict" && result.code === "stale") {
      setError(STUDIO_ERRORS.stale);
      load.reload();
      return;
    }
    setError(result.reason === "conflict" && result.code && STUDIO_ERRORS[result.code] ? STUDIO_ERRORS[result.code] : errorMessage(result.reason === "conflict" ? result.code : result.reason));
  };

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!problem) void save(draft, on);
  };

  const form = entry ? (
    <form className="stack" onSubmit={submit}>
      <section className="card stack tight">
        <div className="row between">
          <span className="row">
            {entry.mandatory ? <Badge tone="warn">اجباری</Badge> : null}
            {override?.text ? <Badge tone="good">متن سفارشی ذخیره‌شده</Badge> : <Badge>متن پیش‌فرض</Badge>}
            {!savedEnabled ? <Badge tone="bad">خاموش</Badge> : null}
          </span>
          {entry.mandatory ? (
            <span className="muted">
              همیشه ارسال می‌شود <HelpTip title="اعلان اجباری" text="اعلان‌های مربوط به پرداخت، تحویل، تمدید، هدیه، بازپرداخت، تیکت و امنیت لینک برای مشتری ضروری‌اند و خاموش نمی‌شوند." />
            </span>
          ) : (
            <label className="check">
              <input type="checkbox" checked={on} disabled={!manage || busy} onChange={(event) => setEnabled(event.target.checked)} />
              ارسال این اعلان فعال است
            </label>
          )}
        </div>
        {!on && !entry.mandatory ? <Notice tone="warn">با ذخیره، این اعلان دیگر برای مشتریان ارسال نمی‌شود.</Notice> : null}
        <div className="stack tight">
          <span className="field-label">
            متغیرهای مجاز
            <HelpTip title="متغیرها" text="فقط همین متغیرها برای این اعلان مجازند. با زدن هر مورد در محل نشانگر درج می‌شود. مقدار متغیرها متن ساده است و هرگز به‌عنوان کد یا قالب‌بندی اجرا نمی‌شود." />
          </span>
          <div className="var-chips">
            {entry.variables.map((name) => (
              <button key={name} type="button" className="var-chip" onClick={() => insert(name)} disabled={!manage || busy} aria-pressed={usedVariables.has(name)}>
                {variableTitle(name)} <code>{`{${name}}`}</code>
              </button>
            ))}
          </div>
          <p className="muted">برای نوشتن خود آکولاد از {"{{"} و {"}}"} استفاده کنید. متغیر نامشخص یا قالب‌بندی مثل {"{name:>10}"} پذیرفته نمی‌شود.</p>
        <div className="field">
          <label className="field-body">
            <span className="field-label">متن اعلان</span>
            <textarea
              ref={area}
              value={draft}
              onChange={(event) => setText(event.target.value)}
              rows={6}
              dir="auto"
              maxLength={MAX_TEMPLATE + 100}
              disabled={!manage || busy}
              aria-invalid={Boolean(problem)}
              aria-describedby={errorId}
            />
          </label>
          <span className="counter" data-over={draft.length > MAX_TEMPLATE}>{draft.length.toLocaleString("fa-IR-u-nu-latn")} / {MAX_TEMPLATE.toLocaleString("fa-IR-u-nu-latn")}</span>
          <FieldError id={errorId} message={problem} />
        </div>
        </div>
      </section>
      <details className="card soft">
        <summary>متن پیش‌فرض سامانه</summary>
        <p className="bubble-text" dir="auto">{entry.default}</p>
      </details>
      {error ? <Notice>{error}</Notice> : null}
      {manage ? (
        <>
          {override && (override.text || override.enabled === false) ? (
            <button type="button" className="button ghost small" onClick={() => setConfirmReset(true)} disabled={busy}>
              <Icon name="refresh" size={16} /> بازگردانی به پیش‌فرض
            </button>
          ) : null}
          {dirty ? <StickyActions dirty={dirty} busy={busy} disabled={Boolean(problem)} onCancel={() => { setText(null); setEnabled(null); setError(null); }} /> : null}
        </>
      ) : (
        <Notice tone="warn">دسترسی شما فقط مشاهده است.</Notice>
      )}
    </form>
  ) : null;

  return (
    <>
      <BackLink href="/notifications">استودیوی اعلان‌ها</BackLink>
      <PageHeader title={info.title} subtitle={info.help} />
      <LoadGate status={load.status === "ready" && !load.data ? "loading" : load.status} onRetry={load.reload}>
        {entry ? (
          <EditorLayout
            form={form}
            previewLabel="پیش‌نمایش شبیه‌سازی‌شده"
            preview={
              <div className="stack tight">
                <div className="tg-preview">
                  <div className={`tg-message${preview ? "" : " empty"}`} dir="auto">{on ? (preview ?? "متن نامعتبر است؛ پیش‌نمایش ممکن نیست.") : "این اعلان خاموش است و ارسال نمی‌شود."}</div>
                </div>
                <p className="muted">با مقدارهای نمونه ساخته شده و پیام ارسال‌شده نیست. مقدار واقعی متغیرها هنگام ارسال از اطلاعات همان مشتری پر می‌شود.</p>
                <ul className="list-plain muted">
                  {entry.variables.map((name) => <li key={name}><code dir="ltr">{`{${name}}`}</code> — {variableTitle(name)}: {VARIABLE_INFO[name]?.sample ?? "—"}</li>)}
                </ul>
              </div>
            }
          />
        ) : null}
      </LoadGate>
      {confirmReset && entry ? (
        <ConfirmDialog
          title="بازگردانی به متن پیش‌فرض"
          summary="متن سفارشی حذف و متن پیش‌فرض سامانه دوباره استفاده می‌شود؛ اعلان روشن می‌شود."
          confirmLabel="بازگردانی"
          busy={busy}
          error={error}
          onConfirm={() => void save(entry.default, true)}
          onCancel={() => setConfirmReset(false)}
        />
      ) : null}
    </>
  );
}
