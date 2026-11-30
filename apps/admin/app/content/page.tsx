"use client";

import { useEffect, useState } from "react";

import { useAction, useLoad } from "../../components/hooks";
import { MediaLibrary } from "../../components/media-library";
import { useAdmin } from "../../components/session";
import { useUnsavedGuard } from "../../components/studio";
import { useToast } from "../../components/toast";
import { ConfirmDialog, Field, LoadGate, Notice, PageHeader, StatusChip } from "../../components/ui";
import { contentProblem, type Asset, type ContentState, type TextSlot } from "../../lib/b3";
import { dateTime, isolate, ratio } from "../../lib/format";
import { routeFor } from "../../lib/routes";
import { useCan } from "../../components/finance";
import Branding from "../../components/pages/branding";
import Channels from "../../components/pages/channels";
import Emoji from "../../components/pages/emoji";
import Guides from "../../components/pages/guides";
import { Sections, useSection } from "../../components/sections";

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
      <Field label="متن" hint={`${ratio(text.length, slot.max_length)} · ایموجی: {{emoji:gift}}`}>
        <textarea rows={slot.max_length > 1000 ? 8 : 3} dir="auto" value={text} onChange={(e) => { setText(e.target.value); setPreview(null); }} aria-invalid={Boolean(problem)} />
      </Field>
      {problem ? <Notice tone="warn">{problem}</Notice> : null}
      {preview !== null ? <div className="tg-preview"><div className="tg-message" dir="auto">{preview || "— (خالی؛ در ربات نمایش داده نمی‌شود)"}</div></div> : null}
      {action.error ? <Notice>{action.error}</Notice> : null}
      <div className="row">
        <button type="button" className="btn" disabled={!dirty || Boolean(problem) || action.busy} onClick={() => void save(text)}>ذخیره</button>
        <button type="button" className="btn ghost" disabled={Boolean(problem) || action.busy} onClick={() => void check()}>پیش‌نمایش سرور</button>
        {slot.override !== null ? <button type="button" className="btn ghost" disabled={action.busy} onClick={() => setRestoring(true)}>بازگردانی پیش‌فرض</button> : null}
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
  const used = new Set(Object.values(state.banners).filter((value): value is string => Boolean(value)));
  return (
    <section className="card stack">
      <h2>بنرهای ربات</h2>
      <p className="muted">تصویر بالای صفحه‌های «خرید سرویس» و «آموزش اتصال». تصویر داشبورد اصلی همیشه از داده‌های واقعی کاربر (کیف پول راست، سرویس فعال وسط، زیرمجموعه چپ) ساخته می‌شود و قابل جایگزینی نیست.</p>
      {Object.entries(state.banner_labels).map(([slot, title]) => (
        <Field key={slot} label={title}>
          <select value={state.banners[slot] ?? ""} disabled={action.busy} onChange={(e) => void choose(slot, e.target.value || null)}>
            <option value="">بدون بنر</option>
            {(assets.data ?? []).map((asset) => <option key={asset.id} value={asset.id}>{asset.label} ({isolate(`${asset.width}×${asset.height}`)})</option>)}
          </select>
        </Field>
      ))}
      {action.error ? <Notice>{action.error}</Notice> : null}
      <h3>کتابخانهٔ تصاویر بنر</h3>
      <MediaLibrary purpose="banner" used={used} onChanged={assets.reload} />
    </section>
  );
}

function Texts() {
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

// Everything customers see of the bot itself: texts and banners, brand, required channels,
// connection guides and emoji.
export default function ContentPage() {
  const can = useCan();
  const allowed = useSection();
  return (
    <Sections
      sections={[
        { key: "texts", title: "متن‌ها و بنرها", allowed: can("content.manage"), render: () => <Texts /> },
        { key: "branding", title: "برند", allowed: allowed("/branding"), render: () => <Branding /> },
        { key: "channels", title: "کانال‌ها", allowed: allowed("/channels"), render: () => <Channels /> },
        { key: "guides", title: "راهنمای اتصال", allowed: allowed("/guides"), render: () => <Guides /> },
        { key: "emoji", title: "ایموجی", allowed: allowed("/emoji"), render: () => <Emoji /> },
      ]}
    />
  );
}
