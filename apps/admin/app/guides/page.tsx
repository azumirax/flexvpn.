"use client";

import { useEffect, useState, type FormEvent } from "react";

import { useAction, useLoad } from "../../components/hooks";
import { EditorLayout, StickyActions, useUnsavedGuard } from "../../components/studio";
import { useToast } from "../../components/toast";
import { Field, LoadGate, Notice, PageHeader } from "../../components/ui";
import { guideProblems, normalizeGuides, PLATFORMS, type GuideApp, type GuideConfig, type PlatformGuide } from "../../lib/b3";
import { routeFor } from "../../lib/routes";

const PATH = "/api/admin/customer-controls/configuration/guides";
const emptyApp = (): GuideApp => ({ name: "", download_url: "https://", instructions: "", import_template: null });
const sorted = (config: GuideConfig): GuideConfig => ({ platforms: [...config.platforms].sort((a, b) => a.display_order - b.display_order) });

function AppEditor({ app, onChange, onRemove, title }: { app: GuideApp; onChange: (app: GuideApp) => void; onRemove?: () => void; title: string }) {
  return (
    <div className="stack tight">
      <div className="section-head">
        <strong>{title}</strong>
        {onRemove ? <button type="button" className="button ghost" onClick={onRemove}>حذف</button> : null}
      </div>
      <div className="field-grid">
        <Field label="نام برنامه"><input value={app.name} onChange={(e) => onChange({ ...app, name: e.target.value })} /></Field>
        <Field label="لینک دانلود" hint="فقط لینک رسمی و بررسی‌شدهٔ دانلود؛ در ربات به‌صورت دکمه نمایش داده می‌شود.">
          <input dir="ltr" type="url" value={app.download_url} onChange={(e) => onChange({ ...app, download_url: e.target.value })} />
        </Field>
      </div>
      <Field label="راهنمای اتصال و ایمپورت" hint="متن ساده؛ مراحل نصب و افزودن لینک اشتراک.">
        <textarea rows={4} dir="auto" value={app.instructions} onChange={(e) => onChange({ ...app, instructions: e.target.value })} />
      </Field>
      <Field label="قالب ایمپورت (اختیاری)" hint="ذخیره می‌شود ولی دکمهٔ ایمپورت مستقیم هنوز در ربات فعال نیست؛ لینک‌های سفارشی برنامه‌ها نیازمند مسیر امن HTTPS هستند.">
        <input dir="ltr" value={app.import_template ?? ""} onChange={(e) => onChange({ ...app, import_template: e.target.value || null })} />
      </Field>
    </div>
  );
}

export default function Guides() {
  const load = useLoad<GuideConfig>(PATH);
  const action = useAction();
  const toast = useToast();
  const [draft, setDraft] = useState<GuideConfig | null>(null);
  // eslint-disable-next-line react-hooks/set-state-in-effect -- adopt the saved configuration
  useEffect(() => { if (load.data) setDraft(sorted(load.data)); }, [load.data]);
  const next = draft ? normalizeGuides(draft) : null;
  const dirty = Boolean(next && load.data && JSON.stringify(next) !== JSON.stringify(normalizeGuides(sorted(load.data))));
  useUnsavedGuard(dirty);
  const problems = next ? guideProblems(next) : [];
  const update = (index: number, patch: Partial<PlatformGuide>) => draft && setDraft({ platforms: draft.platforms.map((g, i) => (i === index ? { ...g, ...patch } : g)) });
  const missing = PLATFORMS.filter((p) => !draft?.platforms.some((g) => g.platform === p.key));

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!next || problems.length) return;
    const current = await fetch(PATH, { cache: "no-store" }).then((r) => (r.ok ? r.json() : null)).catch(() => null);
    if (current && JSON.stringify(current) !== JSON.stringify(load.data)) {
      toast("ادمین دیگری راهنماها را تغییر داده؛ مقدار تازه بارگذاری شد.", "bad");
      load.reload();
      return;
    }
    const result = await action.run("POST", "/api/admin/customer-controls/guides", next);
    if (result.ok) {
      toast("راهنماها ذخیره شد و در «آموزش اتصال» ربات نمایش داده می‌شود.", "good");
      load.reload();
    }
  };

  const form = draft ? (
    <form className="stack" onSubmit={(event) => void submit(event)}>
      {draft.platforms.map((guide, index) => {
        const info = PLATFORMS.find((p) => p.key === guide.platform);
        return (
          <section key={guide.platform} className="card stack">
            <div className="section-head">
              <h2>{info?.label ?? guide.platform}</h2>
              <div className="row">
                <label className="check"><input type="checkbox" checked={guide.enabled} onChange={(e) => update(index, { enabled: e.target.checked })} />نمایش در ربات</label>
                <button type="button" className="button ghost" disabled={index === 0} onClick={() => {
                  const platforms = [...draft.platforms];
                  [platforms[index - 1], platforms[index]] = [platforms[index], platforms[index - 1]];
                  setDraft({ platforms });
                }} aria-label="بالاتر">↑</button>
                <button type="button" className="button ghost" onClick={() => setDraft({ platforms: draft.platforms.filter((_, i) => i !== index) })}>حذف سیستم‌عامل</button>
              </div>
            </div>
            <AppEditor title="برنامهٔ پیشنهادی" app={guide.recommended} onChange={(recommended) => update(index, { recommended })} />
            {guide.alternatives.map((alternative, altIndex) => (
              <AppEditor
                key={altIndex}
                title={`جایگزین ${(altIndex + 1).toLocaleString("fa-IR-u-nu-latn")}`}
                app={alternative}
                onChange={(app) => update(index, { alternatives: guide.alternatives.map((a, i) => (i === altIndex ? app : a)) })}
                onRemove={() => update(index, { alternatives: guide.alternatives.filter((_, i) => i !== altIndex) })}
              />
            ))}
            <button type="button" className="button ghost" disabled={guide.alternatives.length >= 10} onClick={() => update(index, { alternatives: [...guide.alternatives, emptyApp()] })}>افزودن برنامهٔ جایگزین</button>
          </section>
        );
      })}
      {missing.length ? (
        <section className="card row">
          {missing.map((platform) => (
            <button key={platform.key} type="button" className="button ghost" onClick={() => setDraft({ platforms: [...draft.platforms, { platform: platform.key, recommended: emptyApp(), alternatives: [], enabled: true, display_order: draft.platforms.length }] })}>
              افزودن {platform.label} <span className="muted">(پیشنهاد: {platform.suggestion})</span>
            </button>
          ))}
        </section>
      ) : null}
      <p className="muted">پیشنهاد مالک: Android ‏v2rayNG/HAPP، iOS ‏Streisand/HAPP، Windows ‏NetMod، macOS ‏HAPP. Hiddify پیش‌فرض نیست. لینک‌ها به‌صورت خودکار ساخته یا حدس زده نمی‌شوند.</p>
      {problems.length ? <Notice tone="warn">{problems.join(" ")}</Notice> : null}
      {action.error ? <Notice>{action.error}</Notice> : null}
      {dirty ? <StickyActions dirty={dirty} busy={action.busy} disabled={problems.length > 0} onCancel={() => load.reload()} /> : null}
    </form>
  ) : null;

  const first = next?.platforms.find((g) => g.enabled);
  return (
    <>
      <PageHeader title="راهنمای اتصال" help={routeFor("/guides")?.help} subtitle="آنچه کاربر در «آموزش اتصال» ربات برای هر سیستم‌عامل می‌بیند. هر ذخیره نسخهٔ جدید و ثبت در لاگ فعالیت‌ها دارد." />
      <LoadGate status={load.status === "ready" && !draft ? "loading" : load.status} onRetry={load.reload}>
        <EditorLayout
          form={form}
          previewLabel="پیش‌نمایش در ربات"
          preview={next ? (
            <div className="tg-preview stack tight">
              <div className="tg-message" dir="auto"><strong>آموزش اتصال</strong>{"\n"}سیستم‌عامل را انتخاب کنید.</div>
              {next.platforms.filter((g) => g.enabled).map((g) => <span key={g.platform} className="choice-button">{PLATFORMS.find((p) => p.key === g.platform)?.label}</span>)}
              {first ? <div className="tg-message" dir="auto"><strong>{first.recommended.name || "—"}</strong>{"\n"}{first.recommended.instructions}</div> : null}
            </div>
          ) : null}
        />
      </LoadGate>
    </>
  );
}
