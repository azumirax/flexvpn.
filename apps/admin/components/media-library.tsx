"use client";

// G9 (spec §6.4): the private image library for banners and bank icons. Current or archived
// items, inline rename with a stale check (`expected_label`), archive for unused items and
// «بازیابی» for archived ones. Permission is the page's own (content.manage / payments.manage);
// the backend authorizes every call.
import { useState } from "react";

import { AssetUploader } from "./assets";
import { Segmented } from "./console";
import { useAction, useLoad } from "./hooks";
import { useToast } from "./toast";
import { ConfirmDialog, LoadGate, Notice } from "./ui";
import type { Asset } from "../lib/b3";
import { dateTime } from "../lib/format";

type View = "current" | "archived";

function Rename({ asset, onDone }: { asset: Asset; onDone: (stale: boolean) => void }) {
  const action = useAction();
  const [label, setLabel] = useState(asset.label);
  const trimmed = label.trim();
  const valid = trimmed.length >= 1 && trimmed.length <= 200 && trimmed !== asset.label;
  const save = async () => {
    if (!valid) return;
    const result = await action.run("POST", `/api/admin/assets/${asset.id}/label`, { label: trimmed, expected_label: asset.label });
    if (result.ok) onDone(false);
    else if (result.reason === "conflict" && result.code === "stale") onDone(true);
  };
  return (
    <form className="media-rename" onSubmit={(event) => { event.preventDefault(); void save(); }}>
      <input aria-label={`عنوان جدید برای ${asset.label}`} value={label} maxLength={200} autoFocus onChange={(event) => setLabel(event.target.value)} />
      <div className="form-actions">
        <button type="submit" className="btn sm" disabled={!valid || action.busy}>ذخیرهٔ عنوان</button>
        <button type="button" className="btn ghost sm" onClick={() => onDone(false)} disabled={action.busy}>انصراف</button>
      </div>
      {action.error ? <Notice>{action.error}</Notice> : null}
    </form>
  );
}

export function MediaLibrary({ purpose, used, onChanged }: { purpose: "banner" | "bank_icon"; used: Set<string>; onChanged: () => void }) {
  const [view, setView] = useState<View>("current");
  const assets = useLoad<Asset[]>(`/api/admin/assets?purpose=${purpose}${view === "archived" ? "&include_archived=true" : ""}`);
  const action = useAction();
  const toast = useToast();
  const [renaming, setRenaming] = useState<string | null>(null);
  const [stale, setStale] = useState(false);
  const [archiving, setArchiving] = useState<Asset | null>(null);
  const [restoring, setRestoring] = useState<Asset | null>(null);
  const shown = (assets.data ?? []).filter((asset) => (view === "archived" ? asset.archived : !asset.archived));
  const refresh = () => {
    assets.reload();
    onChanged();
  };
  const archive = async (asset: Asset) => {
    const result = await action.run("POST", `/api/admin/assets/${asset.id}/archive`);
    if (result.ok) {
      setArchiving(null);
      toast("تصویر بایگانی شد.", "good");
      refresh();
    }
  };
  const restore = async (asset: Asset) => {
    const result = await action.run("POST", `/api/admin/assets/${asset.id}/restore`);
    if (result.ok) {
      setRestoring(null);
      toast("تصویر بازیابی شد و دوباره قابل انتخاب است.", "good");
      refresh();
    }
  };
  const noun = purpose === "banner" ? "بنر" : "آیکون";
  return (
    <div className="stack">
      <Segmented label="نمایش تصاویر" options={[["current", "تصاویر فعلی"], ["archived", "بایگانی"]] as const} value={view} onChange={(next) => { setView(next); setRenaming(null); setStale(false); }} />
      {stale ? <Notice tone="warn">عنوان این تصویر در این فاصله تغییر کرده بود؛ فهرست تازه شد. دوباره بررسی کنید.</Notice> : null}
      <LoadGate status={assets.status === "ready" && !assets.data ? "loading" : assets.status} onRetry={assets.reload}>
        {shown.length === 0 ? (
          <p className="emptyline">{view === "archived" ? "تصویر بایگانی‌شده‌ای نیست." : `هنوز تصویر ${noun} بارگذاری نشده است.`}</p>
        ) : (
          <div className="media-grid">
            {shown.map((asset) => (
              <figure key={asset.id} className="media-item" data-archived={asset.archived || undefined}>
                {/* eslint-disable-next-line @next/next/no-img-element -- private, authorized no-store relay */}
                <img src={`/api/assets/${asset.id}`} alt={asset.label} loading="lazy" />
                {renaming === asset.id ? (
                  <Rename asset={asset} onDone={(wasStale) => { setRenaming(null); setStale(wasStale); refresh(); }} />
                ) : (
                  <figcaption>
                    <strong>{asset.label}</strong>
                    <span><bdi dir="ltr">{asset.width}×{asset.height}</bdi> · {dateTime(asset.created_at)}</span>
                  </figcaption>
                )}
                {renaming === asset.id ? null : (
                  <div className="form-actions">
                    <button type="button" className="btn ghost sm" onClick={() => { setStale(false); setRenaming(asset.id); }}>تغییر نام</button>
                    {asset.archived ? (
                      <button type="button" className="btn ghost sm" disabled={action.busy} onClick={() => { action.clear(); setRestoring(asset); }}>بازیابی</button>
                    ) : used.has(asset.id) ? (
                      <span className="pill info"><span className="pill-dot" aria-hidden="true" />در حال استفاده</span>
                    ) : (
                      <button type="button" className="btn risk sm" disabled={action.busy} onClick={() => { action.clear(); setArchiving(asset); }}>بایگانی</button>
                    )}
                  </div>
                )}
              </figure>
            ))}
          </div>
        )}
      </LoadGate>
      {view === "current" ? <AssetUploader purpose={purpose} onUploaded={refresh} /> : null}
      {archiving ? (
        <ConfirmDialog
          title="بایگانی تصویر"
          summary={`تصویر «${archiving.label}» از فهرست انتخاب ${noun} کنار گذاشته می‌شود؛ با فیلتر «بایگانی» دیده می‌شود و قابل بازیابی است.`}
          confirmLabel="بایگانی"
          busy={action.busy}
          error={action.error}
          onConfirm={() => void archive(archiving)}
          onCancel={() => { setArchiving(null); action.clear(); }}
        />
      ) : null}
      {restoring ? (
        <ConfirmDialog
          title="بازیابی تصویر"
          summary={`تصویر «${restoring.label}» به فهرست تصاویر فعلی برمی‌گردد و دوباره برای انتخاب ${noun} در دسترس است. خودبه‌خود جایی استفاده نمی‌شود.`}
          confirmLabel="بازیابی"
          busy={action.busy}
          error={action.error}
          onConfirm={() => void restore(restoring)}
          onCancel={() => { setRestoring(null); action.clear(); }}
        />
      ) : null}
    </div>
  );
}
