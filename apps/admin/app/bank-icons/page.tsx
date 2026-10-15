"use client";

import { useState } from "react";

import { AssetUploader } from "../../components/assets";
import { useAction, useLoad } from "../../components/hooks";
import { useToast } from "../../components/toast";
import { ConfirmDialog, Field, LoadGate, Notice, PageHeader, StateCard } from "../../components/ui";
import type { Asset } from "../../lib/b3";
import { routeFor } from "../../lib/routes";

interface Bank { id: string; key: string; name: string; is_active: boolean }

export default function BankIcons() {
  const banks = useLoad<Bank[] | { items: Bank[] }>("/api/admin/payments/banks");
  const links = useLoad<Record<string, string | null>>("/api/admin/payments/bank-icons");
  const assets = useLoad<Asset[]>("/api/admin/assets?purpose=bank_icon");
  const action = useAction();
  const toast = useToast();
  const list: Bank[] = Array.isArray(banks.data) ? banks.data : banks.data?.items ?? [];
  const link = async (bankId: string, assetId: string | null) => {
    const result = await action.run("POST", `/api/admin/payments/banks/${bankId}/icon`, { asset_id: assetId });
    if (result.ok) {
      toast(assetId ? "آیکون بانک تنظیم شد؛ پرداخت‌های جدید آن را ثبت می‌کنند." : "آیکون بانک برداشته شد.", "good");
      links.reload();
    }
  };
  const [archiving, setArchiving] = useState<Asset | null>(null);
  const archive = async (id: string) => {
    const result = await action.run("POST", `/api/admin/assets/${id}/archive`);
    if (result.ok) {
      setArchiving(null);
      assets.reload();
    }
  };
  const used = new Set(Object.values(links.data ?? {}).filter(Boolean));
  return (
    <>
      <PageHeader
        title="آیکون بانک‌ها"
        help={routeFor("/bank-icons")?.help}
        subtitle="فقط تصویر مجاز و درست هر بانک را بارگذاری کنید؛ لوگوی بانک‌ها به‌صورت خودکار ساخته یا حدس زده نمی‌شود. بدون آیکون، نام بانک نمایش داده می‌شود."
      />
      <LoadGate status={banks.status === "ready" && links.status === "ready" ? "ready" : banks.status === "ready" ? links.status : banks.status} onRetry={() => { banks.reload(); links.reload(); }}>
        {list.length === 0 ? <StateCard title="بانکی ثبت نشده" text="ابتدا در «بانک‌ها و کارت‌ها» بانک بسازید." /> : (
          <section className="card stack">
            {list.map((bank) => (
              <Field key={bank.id} label={`${bank.name}${bank.is_active ? "" : " (غیرفعال)"}`}>
                <select value={links.data?.[bank.id] ?? ""} disabled={action.busy} onChange={(e) => void link(bank.id, e.target.value || null)}>
                  <option value="">بدون آیکون</option>
                  {(assets.data ?? []).map((asset) => <option key={asset.id} value={asset.id}>{asset.label}</option>)}
                </select>
              </Field>
            ))}
            {action.error ? <Notice>{action.error}</Notice> : null}
          </section>
        )}
      </LoadGate>
      <section className="card stack">
        <h2>تصاویر آیکون</h2>
        <LoadGate status={assets.status} onRetry={assets.reload}>
          <div className="asset-grid">
            {(assets.data ?? []).map((asset) => (
              <figure key={asset.id} className="card stack tight">
                {/* eslint-disable-next-line @next/next/no-img-element -- private, authorized no-store relay */}
                <img className="asset-thumb" src={`/api/assets/${asset.id}`} alt={asset.label} loading="lazy" />
                <figcaption className="muted">{asset.label} · {asset.width}×{asset.height}</figcaption>
                {!used.has(asset.id) ? <button type="button" className="button ghost" disabled={action.busy} onClick={() => setArchiving(asset)}>بایگانی</button> : <span className="muted">در حال استفاده</span>}
              </figure>
            ))}
          </div>
        </LoadGate>
        <AssetUploader purpose="bank_icon" onUploaded={assets.reload} />
        {archiving ? (
          <ConfirmDialog
            title="بایگانی تصویر"
            summary={`تصویر «${archiving.label}» از فهرست آیکون‌ها کنار گذاشته می‌شود.`}
            confirmLabel="بایگانی"
            busy={action.busy}
            error={action.error}
            onConfirm={() => void archive(archiving.id)}
            onCancel={() => { setArchiving(null); action.clear(); }}
          />
        ) : null}
        <p className="muted">صفحهٔ پرداخت فعلاً آیکون را نمایش نمی‌دهد؛ هر تلاش پرداخت جدید شناسهٔ آیکون را ثبت می‌کند تا طراحی جدید صفحهٔ پرداخت (فاز ۶) از آن استفاده کند.</p>
      </section>
    </>
  );
}
