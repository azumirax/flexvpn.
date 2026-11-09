"use client";

import { useEffect, useState } from "react";

import { useAction, useLoad } from "../../components/hooks";
import { useAdmin } from "../../components/session";
import { useUnsavedGuard } from "../../components/studio";
import { useToast } from "../../components/toast";
import { ConfirmDialog, Field, LoadGate, Notice, PageHeader, StatusChip } from "../../components/ui";
import { AssetUploader } from "../../components/assets";
import { contentProblem, type Asset, type ContentState, type TextSlot } from "../../lib/b3";
import { dateTime } from "../../lib/format";
import { routeFor } from "../../lib/routes";

function TextEditor({ slot, revision, emojiKeys, onSaved }: { slot: TextSlot; revision: string | null; emojiKeys: string[]; onSaved: () => void }) {
  const [text, setText] = useState(slot.effective);
  const [preview, setPreview] = useState<string | null>(null);
  const [restoring, setRestoring] = useState(false);
  const action = useAction();
  const toast = useToast();
  // eslint-disable-next-line react-hooks/set-state-in-effect -- adopt the saved text
  useEffect(() => setText(slot.effective), [slot.effective]);
  const dirty = text.trim() !== slot.effective;
  useUnsavedGuard(dirty);
  const problem = contentProblem(text, slot.max_length, emojiKeys);
  const save = async (value: string | null) => {
    const result = await action.run("POST", `/api/admin/content/texts/${slot.key}`, { text: value, expected_revision: revision });
    if (result.ok) {
      setRestoring(false);
      toast(value === null ? "متن پیش‌فرض بازگردانده شد." : "متن ذخیره شد و از پیام بعدی در ربات استفاده می‌شود.", "good");
      onSaved();
    } else if (!result.ok && result.code === "stale") onSaved();
  };
  const check = async () => {
    const result = await action.run<{ valid: boolean; text: string }>("POST", "/api/admin/content/preview", { slot: slot.key, text });
    if (result.ok) setPreview(result.data.valid ? result.data.text : null);
  };
  return (
    <section className="card stack">
      <div className="section-head">
        <h2>{slot.label}</h2>
        <StatusChip tone={slot.override === null ? "neutral" : "info"}>{slot.override === null ? "پیش‌فرض" : "ویرایش‌شده"}</StatusChip>
      </div>
      <p className="muted">{slot.surface} · {slot.help}</p>
      <Field label="متن" hint={`${text.length.toLocaleString("fa-IR-u-nu-latn")} / ${slot.max_length.toLocaleString("fa-IR-u-nu-latn")} · ایموجی: {{emoji:gift}}`}>
        <textarea rows={slot.max_length > 1000 ? 8 : 3} dir="auto" value={text} onChange={(e) => { setText(e.target.value); setPreview(null); }} aria-invalid={Boolean(problem)} />
      </Field>
      {problem ? <Notice tone="warn">{problem}</Notice> : null}
      {preview !== null ? <div className="tg-preview"><div className="tg-message" dir="auto">{preview || "— (خالی؛ در ربات نمایش داده نمی‌شود)"}</div></div> : null}
      {action.error ? <Notice>{action.error}</Notice> : null}
      <div className="row">
        <button type="button" className="button" disabled={!dirty || Boolean(problem) || action.busy} onClick={() => void save(text)}>ذخیره</button>
        <button type="button" className="button ghost" disabled={Boolean(problem) || action.busy} onClick={() => void check()}>پیش‌نمایش سرور</button>
        {slot.override !== null ? <button type="button" className="button ghost" disabled={action.busy} onClick={() => setRestoring(true)}>بازگردانی پیش‌فرض</button> : null}
      </div>
      {restoring ? (
        <ConfirmDialog
          title="بازگردانی متن پیش‌فرض"
          summary={`متن ویرایش‌شدهٔ «${slot.label}» کنار گذاشته می‌شود و ربات از پیام بعدی متن پیش‌فرض را نشان می‌دهد.`}
          confirmLabel="بازگردانی"
          danger
          busy={action.busy}
          error={action.error}
          onConfirm={() => void save(null)}
          onCancel={() => { setRestoring(false); action.clear(); }}
        />
      ) : null}
    </section>
  );
}

function Banners({ state, onChanged }: { state: ContentState; onChanged: () => void }) {
  const assets = useLoad<Asset[]>("/api/admin/assets?purpose=banner");
  const action = useAction();
  const toast = useToast();
  const choose = async (slot: string, assetId: string | null) => {
    const result = await action.run("POST", `/api/admin/content/banners/${slot}`, { asset_id: assetId, expected_revision: state.revision });
    if (result.ok) {
      toast(assetId ? "بنر تنظیم شد." : "بنر برداشته شد.", "good");
      onChanged();
    } else if (!result.ok && result.code === "stale") onChanged();
  };
  const [archiving, setArchiving] = useState<Asset | null>(null);
  const archive = async (id: string) => {
    const result = await action.run("POST", `/api/admin/assets/${id}/archive`);
    if (result.ok) {
      setArchiving(null);
      assets.reload();
    }
  };
  const used = new Set(Object.values(state.banners).filter(Boolean));
  return (
    <section className="card stack">
      <h2>بنرهای ربات</h2>
      <p className="muted">تصویر بالای صفحه‌های «خرید سرویس» و «آموزش اتصال». تصویر داشبورد اصلی همیشه از داده‌های واقعی کاربر (کیف پول راست، سرویس فعال وسط، زیرمجموعه چپ) ساخته می‌شود و قابل جایگزینی نیست.</p>
      {Object.entries(state.banner_labels).map(([slot, title]) => (
        <Field key={slot} label={title}>
          <select value={state.banners[slot] ?? ""} disabled={action.busy} onChange={(e) => void choose(slot, e.target.value || null)}>
            <option value="">بدون بنر</option>
            {(assets.data ?? []).map((asset) => <option key={asset.id} value={asset.id}>{asset.label} ({asset.width}×{asset.height})</option>)}
          </select>
        </Field>
      ))}
      {action.error ? <Notice>{action.error}</Notice> : null}
      <LoadGate status={assets.status} onRetry={assets.reload}>
        <div className="asset-grid">
          {(assets.data ?? []).map((asset) => (
            <figure key={asset.id} className="card stack tight">
              {/* eslint-disable-next-line @next/next/no-img-element -- private, authorized no-store relay */}
              <img className="asset-thumb" src={`/api/assets/${asset.id}`} alt={asset.label} loading="lazy" />
              <figcaption className="muted">{asset.label} · {asset.width}×{asset.height} · {dateTime(asset.created_at)}</figcaption>
              {!used.has(asset.id) ? <button type="button" className="button ghost" disabled={action.busy} onClick={() => setArchiving(asset)}>بایگانی</button> : <span className="muted">در حال استفاده</span>}
            </figure>
          ))}
        </div>
      </LoadGate>
      <AssetUploader purpose="banner" onUploaded={assets.reload} />
      {archiving ? (
        <ConfirmDialog
          title="بایگانی تصویر"
          summary={`تصویر «${archiving.label}» از فهرست انتخاب بنر کنار گذاشته می‌شود.`}
          confirmLabel="بایگانی"
          busy={action.busy}
          error={action.error}
          onConfirm={() => void archive(archiving.id)}
          onCancel={() => { setArchiving(null); action.clear(); }}
        />
      ) : null}
    </section>
  );
}

export default function Content() {
  const { profile } = useAdmin();
  const load = useLoad<ContentState>("/api/admin/content");
  const data = load.data;
  return (
    <>
      <PageHeader
        title="متن‌ها و بنرهای ربات"
        help={routeFor("/content")?.help}
        subtitle="متن‌ها ساده نمایش داده می‌شوند (HTML اجرا نمی‌شود). پیام‌های مالی، رسید و شواهد سفارش قابل ویرایش نیستند. پیام عضویت کانال در «کانال‌های اجباری» و متن اعلان‌ها در «استودیوی اعلان‌ها» است."
      />
      <LoadGate status={load.status === "ready" && !data ? "loading" : load.status} onRetry={load.reload}>
        {data ? (
          <div className="stack">
            {data.updated_at ? <span className="stamp">آخرین انتشار: {dateTime(data.updated_at)}</span> : null}
            <Notice tone="warn">متن «قوانین استفاده» و «حریم خصوصی» متن حقوقی است؛ تا وقتی خالی است دکمه‌اش در ربات نمایش داده نمی‌شود. متن نهایی را مالک یا مشاور حقوقی تأیید کند. نسخه‌های قبلی در تاریخچه حفظ می‌شوند.</Notice>
            {data.texts.map((slot) => <TextEditor key={slot.key} slot={slot} revision={data.revision} emojiKeys={data.emoji_keys} onSaved={load.reload} />)}
            <Banners state={data} onChanged={load.reload} />
            {profile.permissions.includes("bot_appearance.manage") || profile.is_owner ? <p className="muted">ایموجی‌ها در صفحهٔ «ایموجی‌های ربات» مدیریت می‌شوند.</p> : null}
          </div>
        ) : null}
      </LoadGate>
    </>
  );
}
