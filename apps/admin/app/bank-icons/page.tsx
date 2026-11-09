"use client";

import { useAction, useLoad } from "../../components/hooks";
import { MediaLibrary } from "../../components/media-library";
import { useToast } from "../../components/toast";
import { Field, LoadGate, Notice, PageHeader, StateCard } from "../../components/ui";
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
  const used = new Set(Object.values(links.data ?? {}).filter((value): value is string => Boolean(value)));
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
        <MediaLibrary purpose="bank_icon" used={used} onChanged={assets.reload} />
        <p className="muted">صفحهٔ پرداخت فعلاً آیکون را نمایش نمی‌دهد؛ هر تلاش پرداخت جدید شناسهٔ آیکون را ثبت می‌کند تا طراحی جدید صفحهٔ پرداخت (فاز 6) از آن استفاده کند.</p>
      </section>
    </>
  );
}
