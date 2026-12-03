"use client";

// Editor for GET/POST /admin/service-end-settings (Issue #102, typed and versioned with the other
// renewal settings). What happens to a service whose traffic or validity ended: up to three
// reminders at chosen hours after the end, then permanent removal after the grace period. The
// message texts are notification templates (linked below, edited with their preview); the backend
// re-validates everything and sends each message at most once per service and cycle.

import Link from "next/link";
import { useEffect, useMemo, useState, type FormEvent } from "react";

import { useCan } from "./finance";
import { useAction, useLoad } from "./hooks";
import { Icon } from "./icons";
import { StickyActions, useUnsavedGuard } from "./studio";
import { useToast } from "./toast";
import { HelpTip, LoadGate, Notice } from "./ui";
import { nonNegativeInt } from "../lib/money";
import {
  BUTTON_TEXT_MAX,
  hoursLabel,
  MAX_REMINDERS,
  REMINDER_TEMPLATES,
  REMINDER_TITLES,
  serviceEndProblem,
  serviceEndTimeline,
  templateInfo,
  type ServiceEndSettings,
} from "../lib/communications";
import { useAdmin } from "./session";

interface Loaded { version: string | null; settings: ServiceEndSettings }

type Unit = "hour" | "day";
interface Slot { value: string; unit: Unit }
interface Draft { auto: boolean; days: string; enabled: boolean; slots: Slot[]; button: string }

function toDraft(settings: ServiceEndSettings): Draft {
  return {
    auto: settings.auto_delete_enabled,
    days: String(settings.retention_days),
    enabled: settings.reminders_enabled,
    slots: settings.reminders.map((hours) =>
      hours % 24 === 0 ? { value: String(hours / 24), unit: "day" as const } : { value: String(hours), unit: "hour" as const },
    ),
    button: settings.buy_button_text,
  };
}

function fromDraft(draft: Draft): ServiceEndSettings | null {
  const number = (text: string) => nonNegativeInt(text, 9999) ?? Number.NaN;
  const reminders = draft.slots.map((slot) => number(slot.value) * (slot.unit === "day" ? 24 : 1));
  const days = number(draft.days);
  if (!Number.isFinite(days) || reminders.some((hours) => !Number.isFinite(hours))) return null;
  return {
    auto_delete_enabled: draft.auto,
    retention_days: days,
    reminders_enabled: draft.enabled,
    reminders,
    buy_button_text: draft.button,
  };
}

export function ServiceEndSettingsEditor() {
  const can = useCan();
  const { api } = useAdmin();
  const toast = useToast();
  const manage = can("subscriptions.manage");
  const load = useLoad<Loaded>("/api/admin/service-end-settings");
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
  const problem = draft ? (parsed ? serviceEndProblem(parsed) : "مقدارها باید عدد صحیح باشند.") : null;
  const timeline = parsed && !problem ? serviceEndTimeline(parsed) : [];

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!parsed || problem || !load.data) return;
    // Advisory freshness check: refuse to overwrite a newer version saved meanwhile.
    const current = await api<Loaded>("/api/admin/service-end-settings");
    if (current.ok && current.data.version !== load.data.version) {
      setNotice("ادمین دیگری در این فاصله تنظیمات را تغییر داده است. نسخهٔ تازه را ببینید و دوباره ویرایش کنید.");
      load.reload();
      return;
    }
    const result = await action.run("POST", "/api/admin/service-end-settings", parsed);
    if (result.ok) {
      setNotice(null);
      toast("تنظیمات پایان سرویس ذخیره شد و از دور بعدی بررسی اعمال می‌شود.", "good");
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
              حذف خودکار سرویس پایان‌یافته
              <HelpTip title="حذف خودکار" text="سرویسی که حجم یا اعتبارش به‌طور قطعی تمام شده و تمدید نشده، پس از این مدت از پنل حذف می‌شود و از فهرست سرویس‌های مشتری خارج می‌شود. سفارش‌ها، پرداخت‌ها و سوابق مالی باقی می‌مانند. اگر پرداخت، تمدید یا عملیات ناتمامی وجود داشته باشد، حذف تا روشن شدن وضعیت انجام نمی‌شود." />
            </h2>
            <label className="check"><input type="checkbox" checked={draft.auto} disabled={!manage} onChange={(event) => set({ ...draft, auto: event.target.checked })} /> حذف خودکار فعال باشد</label>
            <div className="threshold-row">
              <span className="inputs">
                <input type="number" inputMode="numeric" min={1} max={90} value={draft.days} disabled={!manage || !draft.auto} aria-label="مدت نگهداری به روز" onChange={(event) => set({ ...draft, days: event.target.value })} />
                <span>روز پس از پایان سرویس</span>
              </span>
            </div>
          </section>
          <section className="card stack tight">
            <h2>
              پیام‌های یادآوری
              <HelpTip title="یادآوری" text="هر پیام برای هر سرویس و هر دورهٔ اعتبار حداکثر یک‌بار ارسال می‌شود و دکمهٔ خرید دارد. با تمدید یا فعال شدن دوبارهٔ سرویس، یادآوری‌های باقی‌مانده لغو می‌شوند. پیام‌هایی که در قطعی طولانی جا مانده‌اند بعداً یک‌جا ارسال نمی‌شوند." />
            </h2>
            <label className="check"><input type="checkbox" checked={draft.enabled} disabled={!manage} onChange={(event) => set({ ...draft, enabled: event.target.checked })} /> ارسال پیام‌های یادآوری</label>
            {draft.slots.length === 0 ? <p className="muted">پیامی تعریف نشده است؛ مشتری از پایان سرویس پیامی دریافت نمی‌کند.</p> : null}
            {draft.slots.map((slot, index) => (
              <div key={`r${index}`} className="threshold-row">
                <span className="inputs">
                  <strong>{REMINDER_TITLES[index]}</strong>
                  <input type="number" inputMode="numeric" min={0} value={slot.value} disabled={!manage || !draft.enabled} aria-label={`زمان ${REMINDER_TITLES[index]}`} onChange={(event) => set({ ...draft, slots: draft.slots.map((s, i) => (i === index ? { ...s, value: event.target.value } : s)) })} />
                  <select value={slot.unit} disabled={!manage || !draft.enabled} aria-label="واحد زمان" onChange={(event) => set({ ...draft, slots: draft.slots.map((s, i) => (i === index ? { ...s, unit: event.target.value as Unit } : s)) })}>
                    <option value="hour">ساعت</option>
                    <option value="day">روز</option>
                  </select>
                  <span>پس از پایان</span>
                </span>
                <span className="row" style={{ gap: "0.5rem" }}>
                  {REMINDER_TEMPLATES[index].map((key) => (
                    <Link key={key} className="btn ghost sm" href={`/notifications/${key}`}>{templateInfo(key).title.replace(/^پیام [^:]+: /, "")}</Link>
                  ))}
                </span>
                {manage && index === draft.slots.length - 1 ? (
                  <button type="button" className="icon-button" aria-label="حذف پیام" onClick={() => set({ ...draft, slots: draft.slots.slice(0, -1) })}><Icon name="close" size={18} /></button>
                ) : <span />}
              </div>
            ))}
            {manage && draft.slots.length < MAX_REMINDERS ? (
              <button type="button" className="btn ghost sm" onClick={() => set({ ...draft, slots: [...draft.slots, { value: "", unit: "day" }] })}><Icon name="plus" size={16} /> افزودن پیام</button>
            ) : null}
            <label className="stack tight">
              <span>متن دکمهٔ خرید (حداکثر {BUTTON_TEXT_MAX.toLocaleString("fa-IR-u-nu-latn")} نویسه)</span>
              <input className="input" value={draft.button} maxLength={BUTTON_TEXT_MAX} disabled={!manage} dir="auto" onChange={(event) => set({ ...draft, button: event.target.value })} />
            </label>
            <p className="muted">دکمه مشتری را به خرید همان پلن می‌برد؛ اگر آن پلن دیگر فروخته نشود، به منوی خرید سرویس. متغیرهای مجاز متن پیام‌ها: نام سرویس، علت پایان، زمان باقی‌مانده تا حذف و نام مشتری.</p>
          </section>
          <section className="card soft stack tight">
            <h2>پیش‌نمایش زمان‌بندی</h2>
            {timeline.length === 0 ? <p className="muted">نه پیامی ارسال می‌شود و نه سرویسی خودکار حذف می‌شود.</p> : (
              <ol className="stack tight">
                {timeline.map((step) => <li key={`${step.label}-${step.at}`}><strong>{hoursLabel(step.at)}</strong> — {step.label}</li>)}
              </ol>
            )}
            {load.data.version ? null : <p className="muted">مقدارهای فعلی پیش‌فرض سامانه‌اند.</p>}
          </section>
          {problem ? <Notice>{problem}</Notice> : null}
          {notice ? <Notice tone="warn">{notice}</Notice> : null}
          {action.error ? <Notice>{action.error}</Notice> : null}
          {!manage ? <Notice tone="warn">دسترسی شما فقط مشاهده است.</Notice> : null}
          {manage && dirty ? (
            <StickyActions dirty={dirty} busy={action.busy} disabled={Boolean(problem)} onCancel={() => setDraft(toDraft(load.data!.settings))} saveLabel="ذخیرهٔ تنظیمات پایان سرویس" />
          ) : null}
        </form>
      ) : null}
    </LoadGate>
  );
}
