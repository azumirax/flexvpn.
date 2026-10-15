"use client";

import { useParams } from "next/navigation";
import { useState } from "react";

import { BackLink } from "../../../../components/finance";
import { useAction, useLoad } from "../../../../components/hooks";
import { useUnsavedGuard } from "../../../../components/studio";
import { useAdmin } from "../../../../components/session";
import { Badge, ConfirmDialog, Field, HelpTip, LoadGate, Notice } from "../../../../components/ui";
import { buildVersion, type VersionForm } from "../../../../lib/catalog.ts";
import { AVAILABILITY, dateTime, label } from "../../../../lib/format";
import { formatBytes, formatTomanExact } from "../../../../lib/money";

interface Product { id: string; name: string; state: string }
interface Version {
  id: string;
  version_number: number;
  duration_days: number;
  traffic_bytes: number;
  selling_price_rials: number;
  cost_per_gb_rials: number;
  availability: string;
  is_current: boolean;
  created_at: string;
}
interface Profile { id: string; label: string; enabled: boolean; provider_group_id: string | null }

const BLANK: VersionForm = { trafficGb: "", durationDays: "30", priceToman: "", costPerGbToman: "0", availability: "available", profileId: "" };

export default function ProductPage() {
  const { id } = useParams<{ id: string }>();
  const { profile } = useAdmin();
  const product = useLoad<Product>(`/api/admin/catalog/products/${id}`);
  const versions = useLoad<Version[]>(profile.permissions.includes("pricing.read") ? `/api/admin/catalog/products/${id}/versions` : null);
  const canPublish = profile.permissions.includes("pricing.manage");
  const profiles = useLoad<Profile[]>(canPublish && profile.permissions.includes("providers.read") ? "/api/admin/provisioning-profiles" : null);
  const rename = useAction();
  const publish = useAction();
  const [name, setName] = useState<string | null>(null);
  const [form, setForm] = useState<VersionForm>(BLANK);
  const [confirming, setConfirming] = useState(false);
  const select = useAction();
  const [selecting, setSelecting] = useState<Version | null>(null);
  const built = buildVersion(form);
  useUnsavedGuard((name !== null && name !== product.data?.name) || JSON.stringify(form) !== JSON.stringify(BLANK));
  const next = (versions.data?.reduce((max, version) => Math.max(max, version.version_number), 0) ?? 0) + 1;
  const usable = profiles.data?.filter((item) => item.enabled && item.provider_group_id) ?? [];

  const saveName = async () => {
    if (name === null || !name.trim()) return;
    const result = await rename.run("POST", `/api/admin/catalog/products/${id}/details`, { name: name.trim() });
    if (result.ok) {
      setName(null);
      product.reload();
    }
  };
  // Re-select an earlier, still available version (its frozen price/terms apply to new orders only).
  const choose = async () => {
    if (!selecting) return;
    const result = await select.run("POST", `/api/admin/catalog/products/${id}/selection`, { version_id: selecting.id });
    if (result.ok) {
      setSelecting(null);
      versions.reload();
      product.reload();
    }
  };
  const submit = async () => {
    if (!built.ok) return;
    const result = await publish.run("POST", `/api/admin/catalog/products/${id}/versions`, built.payload);
    if (result.ok) {
      setConfirming(false);
      setForm(BLANK);
      versions.reload();
      product.reload();
    }
  };

  return (
    <>
      <BackLink href="/catalog">بازگشت به پلن‌ها</BackLink>
      <LoadGate status={product.status === "ready" && !product.data ? "loading" : product.status} onRetry={product.reload}>
        {product.data ? (
          <div className="stack">
            <section className="card stack">
              <h1>{product.data.name} <Badge>{label(AVAILABILITY, product.data.state)}</Badge></h1>
              {profile.permissions.includes("catalog.manage") && product.data.state !== "archived" ? (
                name === null ? (
                  <button type="button" className="button ghost small" onClick={() => setName(product.data?.name ?? "")}>ویرایش نام نمایشی</button>
                ) : (
                  <form className="row" onSubmit={(event) => { event.preventDefault(); void saveName(); }}>
                    <Field label="نام نمایشی پلن" help={{ title: "نام نمایشی", text: "فقط متن نمایش به مشتری است (مثلاً «نامحدود یک ماهه»). حجم واقعی همیشه از نسخهٔ پلن خوانده می‌شود، نه از نام." }}>
                      <input value={name} maxLength={200} onChange={(e) => setName(e.target.value)} />
                    </Field>
                    <button type="submit" className="button small" disabled={rename.busy || !name.trim()}>ذخیره</button>
                    <button type="button" className="button ghost small" onClick={() => setName(null)}>انصراف</button>
                  </form>
                )
              ) : null}
              {rename.error ? <Notice>{rename.error}</Notice> : null}
            </section>
            <section className="card list">
              <h2>
                نسخه‌های پلن{" "}
                <HelpTip title="نسخهٔ پلن" text="هر تغییر در حجم، مدت یا قیمت یک نسخهٔ جدید می‌سازد. سفارش‌ها و سرویس‌های قبلی با همان شرایط زمان خرید باقی می‌مانند." />
              </h2>
              <LoadGate status={versions.status === "ready" && !versions.data ? "loading" : versions.status} onRetry={versions.reload}>
                <ul>
                  {versions.data?.slice().reverse().map((version) => (
                    <li key={version.id} className="row-item">
                      <span>
                        <strong>نسخه {version.version_number.toLocaleString("fa-IR")}</strong>{" "}
                        {version.is_current ? <Badge tone="good">فعلی</Badge> : null}
                        <span className="muted"> · {dateTime(version.created_at)}</span>
                      </span>
                      <span>{formatBytes(version.traffic_bytes)} · {version.duration_days.toLocaleString("fa-IR")} روز</span>
                      <span>فروش: {formatTomanExact(version.selling_price_rials)}</span>
                      <span className="muted">هزینه/گیگ: {formatTomanExact(version.cost_per_gb_rials)}</span>
                      {canPublish && !version.is_current && version.availability === "available" && product.data?.state !== "archived" ? (
                        <button type="button" className="button ghost small" onClick={() => setSelecting(version)}>انتخاب به‌عنوان نسخهٔ فعلی</button>
                      ) : null}
                    </li>
                  ))}
                </ul>
              </LoadGate>
            </section>
            {canPublish && product.data.state !== "archived" ? (
              <form className="card stack" onSubmit={(event) => { event.preventDefault(); if (built.ok) setConfirming(true); }}>
                <h2>انتشار نسخهٔ جدید</h2>
                <div className="field-grid">
                  <Field label="حجم (گیگابایت)" hint="مثال: ۵۰ یا ۱۰.۵"><input dir="ltr" inputMode="decimal" value={form.trafficGb} onChange={(e) => setForm({ ...form, trafficGb: e.target.value })} /></Field>
                  <Field label="مدت (روز)"><input dir="ltr" inputMode="numeric" value={form.durationDays} onChange={(e) => setForm({ ...form, durationDays: e.target.value })} /></Field>
                  <Field label="قیمت فروش (تومان)" help={{ title: "قیمت فروش", text: "مبلغی که مشتری برای این پلن می‌پردازد." }}>
                    <input dir="ltr" inputMode="numeric" value={form.priceToman} onChange={(e) => setForm({ ...form, priceToman: e.target.value })} />
                  </Field>
                  <Field label="هزینهٔ هر گیگ (تومان)" help={{ title: "هزینهٔ هر گیگ", text: "هزینهٔ تمام‌شدهٔ شما برای هر گیگابایت، فقط برای محاسبهٔ سود؛ به مشتری نمایش داده نمی‌شود و با قیمت فروش فرق دارد." }}>
                    <input dir="ltr" inputMode="numeric" value={form.costPerGbToman} onChange={(e) => setForm({ ...form, costPerGbToman: e.target.value })} />
                  </Field>
                  <Field label="وضعیت نسخه" help={{ title: "وضعیت نسخه", text: "«قابل فروش» پلن را بلافاصله فعال می‌کند؛ «غیرفعال» فقط شرایط را ذخیره می‌کند و پلن را از فروش خارج می‌کند." }}>
                    <select value={form.availability} onChange={(e) => setForm({ ...form, availability: e.target.value as VersionForm["availability"] })}>
                      <option value="available">قابل فروش</option>
                      <option value="disabled">غیرفعال</option>
                    </select>
                  </Field>
                  {form.availability === "available" ? (
                    <Field label="پروفایل سرویس‌دهنده" help={{ title: "پروفایل", text: "پروفایل تعیین می‌کند سرویس مشتری روی کدام گروه سرویس‌دهنده ساخته شود. پلن بدون پروفایل معتبر منتشر نمی‌شود." }}>
                      <select value={form.profileId} onChange={(e) => setForm({ ...form, profileId: e.target.value })}>
                        <option value="">انتخاب کنید…</option>
                        {usable.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
                      </select>
                    </Field>
                  ) : null}
                </div>
                {!profile.permissions.includes("providers.read") && form.availability === "available" ? (
                  <Notice tone="warn">برای انتخاب پروفایل به دسترسی «مشاهدهٔ سرویس‌دهنده» نیاز دارید.</Notice>
                ) : null}
                {built.ok ? (
                  <p className="muted">مقدار ذخیره‌شده: {built.payload.selling_price_rials.toLocaleString("fa-IR")} ریال، {built.payload.traffic_bytes.toLocaleString("fa-IR")} بایت.</p>
                ) : (form.trafficGb || form.priceToman) ? <p className="muted">{built.error}</p> : null}
                <button type="submit" className="button" disabled={!built.ok || publish.busy}>بررسی و انتشار</button>
              </form>
            ) : null}
          </div>
        ) : null}
      </LoadGate>
      {confirming && built.ok && product.data ? (
        <ConfirmDialog
          title={`انتشار نسخهٔ ${next.toLocaleString("fa-IR")} پلن «${product.data.name}»`}
          summary={
            <>
              <p>{formatBytes(built.payload.traffic_bytes)} · {built.payload.duration_days.toLocaleString("fa-IR")} روز · فروش {formatTomanExact(built.payload.selling_price_rials)} · هزینه/گیگ {formatTomanExact(built.payload.cost_per_gb_rials)}</p>
              <p>{built.payload.availability === "available" ? "این نسخه بلافاصله نسخهٔ فعلی و قابل‌فروش می‌شود." : "پلن از فروش خارج می‌شود."} نسخه‌ها و سفارش‌های قبلی تغییر نمی‌کنند و موجودی دست‌نخورده می‌ماند.</p>
            </>
          }
          confirmLabel="انتشار"
          busy={publish.busy}
          error={publish.error}
          onConfirm={() => void submit()}
          onCancel={() => { setConfirming(false); publish.clear(); }}
        />
      ) : null}
      {selecting ? (
        <ConfirmDialog
          title={`انتخاب نسخهٔ ${selecting.version_number.toLocaleString("fa-IR")}`}
          summary={`از این پس سفارش‌های جدید با شرایط همین نسخه ثبت می‌شوند: ${formatBytes(selecting.traffic_bytes)}، ${selecting.duration_days.toLocaleString("fa-IR")} روز، ${formatTomanExact(selecting.selling_price_rials)}. سفارش‌ها و سرویس‌های قبلی تغییری نمی‌کنند.`}
          confirmLabel="انتخاب نسخه"
          busy={select.busy}
          error={select.error}
          onConfirm={() => void choose()}
          onCancel={() => { setSelecting(null); select.clear(); }}
        />
      ) : null}
    </>
  );
}
