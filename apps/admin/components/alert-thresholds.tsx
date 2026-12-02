"use client";

// Editor for GET/POST /admin/notification-settings (typed, versioned AlertConfiguration). Only the
// real backend fields are editable: usage percentages and remaining-time thresholds with enable
// flags. Once-per-cycle, highest/most urgent selection and exhaustion/expiry precedence are fixed.

import { useEffect, useMemo, useState, type FormEvent } from "react";

import { useCan } from "./finance";
import { useAction, useLoad } from "./hooks";
import { Icon } from "./icons";
import { StickyActions, useUnsavedGuard } from "./studio";
import { useToast } from "./toast";
import { HelpTip, LoadGate, Notice } from "./ui";
import { nonNegativeInt } from "../lib/money";
import {
  durationLabel,
  MAX_THRESHOLDS,
  sortedThresholds,
  splitSeconds,
  thresholdProblem,
  UNIT_LABELS,
  UNIT_SECONDS,
  type AlertSettings,
  type TimeUnit,
} from "../lib/communications";
import { useAdmin } from "./session";

interface Loaded { version: string | null; settings: AlertSettings }

interface TimeDraft { value: string; unit: TimeUnit; enabled: boolean }
interface Draft { usage: { value: string; enabled: boolean }[]; time: TimeDraft[] }

function toDraft(settings: AlertSettings): Draft {
  return {
    usage: settings.usage.map((t) => ({ value: String(t.percentage), enabled: t.enabled })),
    time: settings.time.map((t) => {
      const split = splitSeconds(t.seconds) ?? { value: t.seconds / 60, unit: "minute" as const };
      return { value: String(split.value), unit: split.unit, enabled: t.enabled };
    }),
  };
}

function fromDraft(draft: Draft): AlertSettings | null {
  const number = (text: string) => nonNegativeInt(text, 999_999_999) ?? Number.NaN;
  const usage = draft.usage.map((t) => ({ percentage: number(t.value), enabled: t.enabled }));
  const time = draft.time.map((t) => ({ seconds: number(t.value) * UNIT_SECONDS[t.unit], enabled: t.enabled }));
  if ([...usage.map((t) => t.percentage), ...time.map((t) => t.seconds)].some((value) => !Number.isFinite(value))) return null;
  return { usage, time };
}

export function AlertThresholds() {
  const can = useCan();
  const { api } = useAdmin();
  const toast = useToast();
  const manage = can("notification_settings.manage");
  const load = useLoad<Loaded>("/api/admin/notification-settings");
  const action = useAction();
  const [draft, setDraft] = useState<Draft | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- adopt the authoritative value after (re)load
    if (load.data) setDraft(toDraft(load.data.settings));
  }, [load.data]);
  const saved = useMemo(() => (load.data ? JSON.stringify(toDraft(load.data.settings)) : ""), [load.data]);
  const dirty = draft !== null && JSON.stringify(draft) !== saved;
  useUnsavedGuard(dirty && manage);
  const parsed = draft ? fromDraft(draft) : null;
  const problem = draft ? (parsed ? thresholdProblem(parsed) : "مقدارها باید عدد صحیح باشند.") : null;

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!parsed || problem || !load.data) return;
    // Advisory freshness check: refuse to overwrite a newer version saved meanwhile.
    const current = await api<Loaded>("/api/admin/notification-settings");
    if (current.ok && current.data.version !== load.data.version) {
      setNotice("ادمین دیگری در این فاصله آستانه‌ها را تغییر داده است. نسخهٔ تازه را ببینید و دوباره ویرایش کنید.");
      load.reload();
      return;
    }
    const result = await action.run("POST", "/api/admin/notification-settings", sortedThresholds(parsed));
    if (result.ok) {
      setNotice(null);
      toast("آستانه‌های هشدار ذخیره شد و از ارزیابی بعدی اعمال می‌شود.", "good");
      load.reload();
    }
  };

  const set = (next: Draft) => setDraft(next);
  return (
    <LoadGate status={load.status === "ready" && !load.data ? "loading" : load.status} onRetry={load.reload}>
      {draft && load.data ? (
        <form className="stack" onSubmit={(event) => void submit(event)}>
          <section className="card stack tight">
            <h2>
              هشدار مصرف حجم
              <HelpTip title="هشدار مصرف" text="وقتی درصد مصرف‌شدهٔ حجم دورهٔ فعلی به آستانه برسد، فقط بالاترین آستانهٔ عبورشده یک‌بار در هر دوره ارسال می‌شود. با تمام‌شدن حجم، به جای هشدار، اعلان «پایان حجم» ارسال می‌شود." />
            </h2>
            {draft.usage.length === 0 ? <p className="muted">هشدار مصرف تعریف نشده است.</p> : null}
            {draft.usage.map((item, index) => (
              <div key={`u${index}`} className="threshold-row">
                <span className="inputs">
                  <input type="number" inputMode="numeric" min={1} max={99} value={item.value} disabled={!manage} aria-label={`درصد آستانهٔ ${index + 1}`} onChange={(event) => set({ ...draft, usage: draft.usage.map((t, i) => (i === index ? { ...t, value: event.target.value } : t)) })} />
                  <span>٪ مصرف</span>
                </span>
                <label className="check"><input type="checkbox" checked={item.enabled} disabled={!manage} onChange={(event) => set({ ...draft, usage: draft.usage.map((t, i) => (i === index ? { ...t, enabled: event.target.checked } : t)) })} /> فعال</label>
                {manage ? (
                  <button type="button" className="icon-button" aria-label="حذف آستانه" onClick={() => set({ ...draft, usage: draft.usage.filter((_, i) => i !== index) })}><Icon name="close" size={18} /></button>
                ) : <span />}
              </div>
            ))}
            {manage && draft.usage.length < MAX_THRESHOLDS ? (
              <button type="button" className="btn ghost sm" onClick={() => set({ ...draft, usage: [...draft.usage, { value: "", enabled: true }] })}><Icon name="plus" size={16} /> افزودن آستانهٔ مصرف</button>
            ) : null}
          </section>
          <section className="card stack tight">
            <h2>
              هشدار زمان باقی‌مانده
              <HelpTip title="هشدار زمان" text="وقتی زمان باقی‌ماندهٔ اعتبار به آستانه برسد، فقط فوری‌ترین آستانهٔ عبورشده یک‌بار در هر دوره ارسال می‌شود. با پایان اعتبار، اعلان «پایان اعتبار» جایگزین می‌شود." />
            </h2>
            {draft.time.length === 0 ? <p className="muted">هشدار زمان تعریف نشده است.</p> : null}
            {draft.time.map((item, index) => (
              <div key={`t${index}`} className="threshold-row">
                <span className="inputs">
                  <input type="number" inputMode="numeric" min={1} value={item.value} disabled={!manage} aria-label={`مقدار زمان آستانهٔ ${index + 1}`} onChange={(event) => set({ ...draft, time: draft.time.map((t, i) => (i === index ? { ...t, value: event.target.value } : t)) })} />
                  <select value={item.unit} disabled={!manage} aria-label="واحد زمان" onChange={(event) => set({ ...draft, time: draft.time.map((t, i) => (i === index ? { ...t, unit: event.target.value as TimeUnit } : t)) })}>
                    {(Object.keys(UNIT_LABELS) as TimeUnit[]).map((unit) => <option key={unit} value={unit}>{UNIT_LABELS[unit]}</option>)}
                  </select>
                  <span>مانده</span>
                </span>
                <label className="check"><input type="checkbox" checked={item.enabled} disabled={!manage} onChange={(event) => set({ ...draft, time: draft.time.map((t, i) => (i === index ? { ...t, enabled: event.target.checked } : t)) })} /> فعال</label>
                {manage ? (
                  <button type="button" className="icon-button" aria-label="حذف آستانه" onClick={() => set({ ...draft, time: draft.time.filter((_, i) => i !== index) })}><Icon name="close" size={18} /></button>
                ) : <span />}
              </div>
            ))}
            {manage && draft.time.length < MAX_THRESHOLDS ? (
              <button type="button" className="btn ghost sm" onClick={() => set({ ...draft, time: [...draft.time, { value: "", unit: "hour", enabled: true }] })}><Icon name="plus" size={16} /> افزودن آستانهٔ زمان</button>
            ) : null}
          </section>
          <section className="card soft">
            <p className="muted">
              ذخیرهٔ فعلی: مصرف {load.data.settings.usage.filter((t) => t.enabled).map((t) => `${t.percentage.toLocaleString("fa-IR-u-nu-latn")}٪`).join("، ") || "—"} · زمان {load.data.settings.time.filter((t) => t.enabled).map((t) => durationLabel(t.seconds)).join("، ") || "—"}
              {load.data.version ? "" : " (پیش‌فرض سامانه)"}
            </p>
            <p className="muted">اعلان‌های «پایان حجم» و «پایان اعتبار» به این آستانه‌ها وابسته نیستند؛ زمان آن‌ها و یادآوری‌های بعدی در برگهٔ «پایان سرویس» تنظیم می‌شود. تغییر در دورهٔ جاری فقط برای آستانه‌هایی که هنوز ارسال نشده‌اند اثر دارد.</p>
          </section>
          {problem ? <Notice>{problem}</Notice> : null}
          {notice ? <Notice tone="warn">{notice}</Notice> : null}
          {action.error ? <Notice>{action.error}</Notice> : null}
          {!manage ? <Notice tone="warn">دسترسی شما فقط مشاهده است.</Notice> : null}
          {manage && dirty ? (
            <StickyActions dirty={dirty} busy={action.busy} disabled={Boolean(problem)} onCancel={() => setDraft(toDraft(load.data!.settings))} saveLabel="ذخیرهٔ آستانه‌ها" />
          ) : null}
        </form>
      ) : null}
    </LoadGate>
  );
}
