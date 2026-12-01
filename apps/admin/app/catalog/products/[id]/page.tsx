"use client";

import { useParams } from "next/navigation";
import { useState } from "react";

import { DestinationCard } from "../../../../components/destination";
import { BackLink } from "../../../../components/finance";
import { useAction, useLoad } from "../../../../components/hooks";
import { RemoveDialog } from "../../../../components/remove-dialog";
import { useUnsavedGuard } from "../../../../components/studio";
import { useAdmin } from "../../../../components/session";
import { Badge, ConfirmDialog, Field, HelpTip, LoadGate, Notice } from "../../../../components/ui";
import { buildVersion, type VersionForm } from "../../../../lib/catalog.ts";
import { AVAILABILITY, dateTime, label } from "../../../../lib/format";
import { DECIMAL_GB, formatBytes, formatTomanExact, rialsToToman, unitLabel } from "../../../../lib/money";

interface Product { id: string; name: string; state: string }
interface Version {
  id: string;
  version_number: number;
  duration_days: number;
  traffic_bytes: number;
  selling_price_rials: number;
  cost_per_gb_rials: number;
  traffic_unit_bytes: number;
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
  // Issue #78: archived versions appear only on request.
  const [showArchived, setShowArchived] = useState(false);
  const [removing, setRemoving] = useState<Version | null>(null);
  const versions = useLoad<Version[]>(profile.permissions.includes("pricing.read") ? `/api/admin/catalog/products/${id}/versions${showArchived ? "?include_archived=true" : ""}` : null);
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
  // Legacy decimal-GB version → a prefilled NEW GiB version (same nominal gigs, price and cost).
  // Nothing is published until the operator reviews the form and confirms; the old version and
  // every order/service sold from it stay unchanged.
  const republish = (version: Version) => {
    if (version.traffic_unit_bytes !== DECIMAL_GB) {
      // «انتشار نسخهٔ جدید با همین مشخصات»: the same GiB terms, reviewed before publishing.
      setForm({
        trafficGb: String(version.traffic_bytes / version.traffic_unit_bytes),
        durationDays: String(version.duration_days),
        priceToman: version.selling_price_rials % 10 === 0 ? String(rialsToToman(version.selling_price_rials)) : "",
        costPerGbToman: version.cost_per_gb_rials % 10 === 0 ? String(rialsToToman(version.cost_per_gb_rials)) : "",
        availability: "available",
        profileId: "",
        activate: false,
      });
      return;
    }
    setForm({
      trafficGb: String(version.traffic_bytes / DECIMAL_GB),
      durationDays: String(version.duration_days),
      // A price that is not a whole toman is left for the operator to type (never rounded).
      priceToman: version.selling_price_rials % 10 === 0 ? String(rialsToToman(version.selling_price_rials)) : "",
      costPerGbToman: version.cost_per_gb_rials % 10 === 0 ? String(rialsToToman(version.cost_per_gb_rials)) : "",
      availability: "available",
      profileId: "",
      activate: false,
    });
  };
  const submit = async () => {
    if (!built.ok || publish.busy) return;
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
                  <button type="button" className="btn ghost sm" onClick={() => setName(product.data?.name ?? "")}>ویرایش نام نمایشی</button>
                ) : (
                  <form className="row" onSubmit={(event) => { event.preventDefault(); void saveName(); }}>
                    <Field label="نام نمایشی پلن" help={{ title: "نام نمایشی", text: "فقط متن نمایش به مشتری است (مثلاً «نامحدود یک ماهه»). حجم واقعی همیشه از نسخهٔ پلن خوانده می‌شود، نه از نام." }}>
                      <input value={name} maxLength={200} onChange={(e) => setName(e.target.value)} />
                    </Field>
                    <button type="submit" className="btn sm" disabled={rename.busy || !name.trim()}>ذخیره</button>
                    <button type="button" className="btn ghost sm" onClick={() => setName(null)}>انصراف</button>
                  </form>
                )
              ) : null}
              {rename.error ? <Notice>{rename.error}</Notice> : null}
            </section>
            <section className="card list">
              <div className="section-head">
                <h2>
                  نسخه‌های پلن{" "}
                  <HelpTip title="نسخهٔ پلن" text="هر تغییر در حجم، مدت یا قیمت یک نسخهٔ جدید می‌سازد. سفارش‌ها و سرویس‌های قبلی با همان شرایط زمان خرید باقی می‌مانند. نسخهٔ بدون استفاده حذف و نسخهٔ استفاده‌شده بایگانی می‌شود." />
                </h2>
                <label className="check"><input type="checkbox" checked={showArchived} onChange={(e) => setShowArchived(e.target.checked)} /> نمایش نسخه‌های بایگانی</label>
              </div>
              <LoadGate status={versions.status === "ready" && !versions.data ? "loading" : versions.status} onRetry={versions.reload}>
                <ul>
                  {versions.data?.slice().reverse().map((version) => (
                    <li key={version.id} className="row-item">
                      <span>
                        <strong>نسخه {version.version_number.toLocaleString("fa-IR-u-nu-latn")}</strong>{" "}
                        {version.is_current ? <Badge tone="good">فعلی</Badge> : null}
                        {version.availability === "archived" ? <Badge>بایگانی</Badge> : null}
                        <span className="muted"> · {dateTime(version.created_at)}</span>
                      </span>
                      <span>{formatBytes(version.traffic_bytes)} · {version.duration_days.toLocaleString("fa-IR-u-nu-latn")} روز</span>
                      <span>فروش: {formatTomanExact(version.selling_price_rials)}</span>
                      <span className="muted">هزینه/{unitLabel(version.traffic_unit_bytes)}: {formatTomanExact(version.cost_per_gb_rials)}</span>
                      {version.traffic_unit_bytes === DECIMAL_GB ? <Badge tone="warn">واحد قدیمی: {(version.traffic_bytes / DECIMAL_GB).toLocaleString("fa-IR-u-nu-latn")} GB اعشاری</Badge> : null}
                      {canPublish && version.is_current && version.traffic_unit_bytes === DECIMAL_GB && product.data?.state !== "archived" ? (
                        <button type="button" className="btn ghost sm" onClick={() => republish(version)}>بازانتشار با GiB…</button>
                      ) : null}
                      {canPublish && !version.is_current && version.availability === "available" && product.data?.state !== "archived" ? (
                        <button type="button" className="btn ghost sm" onClick={() => setSelecting(version)}>انتخاب به‌عنوان نسخهٔ فعلی</button>
                      ) : null}
                      {canPublish && version.availability === "archived" && product.data?.state !== "archived" ? (
                        <button type="button" className="btn ghost sm" onClick={() => republish(version)}>انتشار نسخهٔ جدید با همین مشخصات…</button>
                      ) : null}
                      {canPublish && version.availability !== "archived" ? (
                        <button type="button" className="btn sm risk" onClick={() => setRemoving(version)}>حذف نسخه</button>
                      ) : null}
                    </li>
                  ))}
                </ul>
              </LoadGate>
            </section>
            {canPublish && profile.permissions.includes("providers.manage") && product.data.state !== "archived" && versions.data?.some((version) => version.is_current) ? (
              <DestinationCard productId={id} onChanged={() => { versions.reload(); product.reload(); }} />
            ) : null}
            {canPublish && product.data.state !== "archived" ? (
              <form className="card stack" onSubmit={(event) => { event.preventDefault(); if (built.ok) setConfirming(true); }}>
                <h2>انتشار نسخهٔ جدید</h2>
                <div className="field-grid">
                  <Field label="حجم (گیگ = GiB)" hint="مثال: 50 یا 10.5 — همان عددی که PasarGuard و برنامه‌ها نشان می‌دهند"><input dir="ltr" inputMode="decimal" value={form.trafficGb} onChange={(e) => setForm({ ...form, trafficGb: e.target.value })} /></Field>
                  <Field label="مدت (روز)"><input dir="ltr" inputMode="numeric" value={form.durationDays} onChange={(e) => setForm({ ...form, durationDays: e.target.value })} /></Field>
                  <Field label="قیمت فروش (تومان)" help={{ title: "قیمت فروش", text: "مبلغی که مشتری برای این پلن می‌پردازد." }}>
                    <input dir="ltr" inputMode="numeric" value={form.priceToman} onChange={(e) => setForm({ ...form, priceToman: e.target.value })} />
                  </Field>
                  <Field label="هزینهٔ هر گیگ GiB (تومان)" help={{ title: "هزینهٔ هر گیگ", text: "هزینهٔ تمام‌شدهٔ شما برای هر گیگ (GiB) همین نسخه، فقط برای محاسبهٔ سود؛ به مشتری نمایش داده نمی‌شود. نسخه‌های قدیمی با همان واحد زمان انتشارشان (GB اعشاری) حساب می‌شوند." }}>
                    <input dir="ltr" inputMode="numeric" value={form.costPerGbToman} onChange={(e) => setForm({ ...form, costPerGbToman: e.target.value })} />
                  </Field>
                  <Field label="وضعیت نسخه" help={{ title: "وضعیت نسخه", text: "«قابل فروش» این نسخه را نسخهٔ فعلی پلن می‌کند، اما خودِ پلن را فعال نمی‌کند: پلن فقط وقتی در ربات دیده می‌شود که وضعیت پلن و دسته‌اش «در دسترس» باشد. «غیرفعال» شرایط را ذخیره و پلن را از فروش خارج می‌کند." }}>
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
                  <p className="muted">مقدار ذخیره‌شده: {built.payload.selling_price_rials.toLocaleString("fa-IR-u-nu-latn")} ریال، {built.payload.traffic_bytes.toLocaleString("fa-IR-u-nu-latn")} بایت.</p>
                ) : (form.trafficGb || form.priceToman) ? <p className="muted">{built.error}</p> : null}
                <button type="submit" className="btn" disabled={!built.ok || publish.busy}>بررسی و انتشار</button>
              </form>
            ) : null}
          </div>
        ) : null}
      </LoadGate>
      {confirming && built.ok && product.data ? (
        <ConfirmDialog
          title={`انتشار نسخهٔ ${next.toLocaleString("fa-IR-u-nu-latn")} پلن «${product.data.name}»`}
          summary={
            <>
              <p>{formatBytes(built.payload.traffic_bytes)} · {built.payload.duration_days.toLocaleString("fa-IR-u-nu-latn")} روز · فروش {formatTomanExact(built.payload.selling_price_rials)} · هزینه/گیگ {formatTomanExact(built.payload.cost_per_gb_rials)}</p>
              <p>{built.payload.availability === "available" ? "این نسخه نسخهٔ فعلی پلن می‌شود." : "پلن از فروش خارج می‌شود."} نسخه‌ها و سفارش‌های قبلی تغییر نمی‌کنند و موجودی دست‌نخورده می‌ماند.</p>
              {built.payload.availability === "available" && product.data.state === "available" ? <p>پلن هم‌اکنون «در دسترس» است؛ سفارش‌های جدید با همین نسخه ثبت می‌شوند.</p> : null}
              {built.payload.availability === "available" && product.data.state === "disabled" && profile.permissions.includes("catalog.manage") ? (
                <label className="check">
                  <input type="checkbox" checked={form.activate === true} onChange={(e) => setForm({ ...form, activate: e.target.checked })} />
                  پلن هم‌اکنون غیرفعال است؛ همراه این انتشار برای فروش «در دسترس» شود
                </label>
              ) : null}
              {built.payload.availability === "available" && product.data.state === "disabled" && !form.activate ? (
                <Notice tone="warn">پلن غیرفعال می‌ماند و در ربات دیده نمی‌شود تا وضعیت آن را «در دسترس» کنید.</Notice>
              ) : null}
            </>
          }
          confirmLabel="انتشار"
          busy={publish.busy}
          error={publish.error}
          onConfirm={() => void submit()}
          onCancel={() => { setConfirming(false); publish.clear(); }}
        />
      ) : null}
      {removing ? (
        <RemoveDialog
          title={`حذف نسخهٔ ${removing.version_number.toLocaleString("fa-IR-u-nu-latn")}`}
          subject={`${formatBytes(removing.traffic_bytes)} · ${removing.duration_days.toLocaleString("fa-IR-u-nu-latn")} روز · ${formatTomanExact(removing.selling_price_rials)}`}
          planPath={`/api/admin/catalog/versions/${removing.id}/removal`}
          removePath={`/api/admin/catalog/versions/${removing.id}/remove`}
          reasonRequired={false}
          onDone={() => { setRemoving(null); versions.reload(); product.reload(); }}
          onCancel={() => setRemoving(null)}
        />
      ) : null}
      {selecting ? (
        <ConfirmDialog
          title={`انتخاب نسخهٔ ${selecting.version_number.toLocaleString("fa-IR-u-nu-latn")}`}
          summary={`از این پس سفارش‌های جدید با شرایط همین نسخه ثبت می‌شوند: ${formatBytes(selecting.traffic_bytes)}، ${selecting.duration_days.toLocaleString("fa-IR-u-nu-latn")} روز، ${formatTomanExact(selecting.selling_price_rials)}. سفارش‌ها و سرویس‌های قبلی تغییری نمی‌کنند.`}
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
