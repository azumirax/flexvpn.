"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { useAction, useLoad } from "../../components/hooks";
import { useAdmin } from "../../components/session";
import { Badge, Field, HelpTip, LoadGate, Notice, StateCard } from "../../components/ui";
import { buildTerms, type TermsForm } from "../../lib/test-offers.ts";
import { formatBytes, formatDuration } from "../../lib/money";

interface Offer { id: string; enabled: boolean; display_order: number; product_id?: string | null }
interface ProductRow { product_id: string; product_name: string; product_state: string }
interface Terms { display_name: string; traffic_bytes: number; duration_seconds: number; profile_id: string }
interface Profile { id: string; label: string; enabled: boolean; provider_group_id: string | null }

const BLANK: TermsForm = { name: "", description: "", trafficGb: "", amount: "1", unit: "hour", profileId: "", productId: "" };

export default function TestOffers() {
  const { api, profile } = useAdmin();
  const offers = useLoad<Offer[]>("/api/admin/test-offers");
  const profiles = useLoad<Profile[]>(profile.permissions.includes("providers.read") ? "/api/admin/provisioning-profiles" : null);
  // Issue #101: each product may have its own independent test.
  const products = useLoad<ProductRow[]>(profile.permissions.includes("catalog.read") ? "/api/admin/catalog/readiness" : null);
  const productName = (id: string | null | undefined) => (id ? products.data?.find((item) => item.product_id === id)?.product_name ?? "—" : null);
  const taken = new Set((offers.data ?? []).map((offer) => offer.product_id).filter(Boolean));
  const [terms, setTerms] = useState<Record<string, Terms | null>>({});
  const [creating, setCreating] = useState(false);
  const [form, setForm] = useState<TermsForm>(BLANK);
  const action = useAction();
  const canManage = profile.permissions.includes("trials.manage");
  const built = buildTerms(form);

  useEffect(() => {
    if (!offers.data) return;
    let live = true;
    void Promise.all(
      offers.data.map(async (offer) => {
        const result = await api<{ terms: Terms | null }>(`/api/admin/test-offers/${offer.id}`);
        return [offer.id, result.ok ? result.data.terms : null] as const;
      }),
    ).then((entries) => live && setTerms(Object.fromEntries(entries)));
    return () => {
      live = false;
    };
  }, [api, offers.data]);

  const create = async () => {
    if (!built.ok) return;
    const result = await action.run("POST", "/api/admin/test-offers", { enabled: true, display_order: 0, terms: built.payload, product_id: form.productId || null });
    if (result.ok) {
      setCreating(false);
      setForm(BLANK);
      offers.reload();
    }
  };

  return (
    <>
      <div className="section-head">
        <h1>
          پلن‌های تست{" "}
          <HelpTip title="پلن تست" text="هر پلن تست یک تعریف مستقل است و هر کاربر به‌طور پیش‌فرض یک بار از هر پلن استفاده می‌کند؛ گرفتن تست یک محصول مانع تست محصول دیگر نیست. هر محصول می‌تواند یک تست مخصوص خودش داشته باشد. خاموش کردن یک تست فقط همان تست را از منو برمی‌دارد و تست‌های تحویل‌شده حذف نمی‌شوند. مدت را می‌توان ساعتی تعیین کرد." />
        </h1>
        {canManage ? <button type="button" className="btn sm" onClick={() => setCreating(true)}>پلن تست جدید</button> : null}
      </div>
      {creating ? (
        <form className="card stack" onSubmit={(event) => { event.preventDefault(); void create(); }}>
          <h2>پلن تست جدید</h2>
          <Field label="محصول (اختیاری)" help={{ title: "تست مخصوص محصول", text: "هر محصول فقط یک تست مخصوص دارد و این انتخاب بعداً تغییر نمی‌کند، تا ساخت دوباره یا ویرایش تست سابقهٔ دریافت مشتری‌ها را صفر نکند. اگر پروفایل انتخاب نشود، تست روی همان پنل و گروه یا اینباند محصول ساخته می‌شود." }}>
            <select value={form.productId} onChange={(e) => setForm({ ...form, productId: e.target.value })}>
              <option value="">بدون محصول (تست عمومی)</option>
              {products.data?.filter((item) => item.product_state !== "archived" && !taken.has(item.product_id)).map((item) => <option key={item.product_id} value={item.product_id}>{item.product_name}</option>)}
            </select>
          </Field>
          <Field label="نام نمایشی"><input value={form.name} maxLength={200} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
          <Field label="توضیح (اختیاری)"><input value={form.description} maxLength={1000} onChange={(e) => setForm({ ...form, description: e.target.value })} /></Field>
          <div className="field-grid">
            <Field label="حجم (گیگ = GiB)" hint="مثال: 0.5 — همان عددی که PasarGuard نشان می‌دهد"><input dir="ltr" inputMode="decimal" value={form.trafficGb} onChange={(e) => setForm({ ...form, trafficGb: e.target.value })} /></Field>
            <Field label="مدت">
              <span className="row">
                <input dir="ltr" inputMode="numeric" value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value })} />
                <select value={form.unit} onChange={(e) => setForm({ ...form, unit: e.target.value as TermsForm["unit"] })}>
                  <option value="hour">ساعت</option>
                  <option value="day">روز</option>
                </select>
              </span>
            </Field>
          </div>
          <Field label="پروفایل سرویس‌دهنده" help={{ title: "پروفایل", text: "تعیین می‌کند سرویس تست روی کدام گروه پاسارگارد یا اینباند X-UI ساخته شود." }}>
            <select value={form.profileId} onChange={(e) => setForm({ ...form, profileId: e.target.value })}>
              <option value="">{form.productId ? "همان مقصد محصول" : "انتخاب کنید…"}</option>
              {profiles.data?.filter((p) => p.enabled && p.provider_group_id).map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}
            </select>
          </Field>
          {!built.ok && form.name ? <p className="muted">{built.error}</p> : null}
          {action.error ? <Notice>{action.error}</Notice> : null}
          <div className="row">
            <button type="submit" className="btn sm" disabled={!built.ok || action.busy}>ایجاد</button>
            <button type="button" className="btn ghost sm" onClick={() => setCreating(false)}>انصراف</button>
          </div>
        </form>
      ) : null}
      <LoadGate status={offers.status === "ready" && !offers.data ? "loading" : offers.status} onRetry={offers.reload}>
        {offers.data && offers.data.length === 0 ? (
          <StateCard title="پلن تستی تعریف نشده" text={canManage ? "با «پلن تست جدید» شروع کنید." : "هنوز پلن تستی وجود ندارد."} />
        ) : (
          <section className="card list">
            <ul>
              {offers.data?.map((offer) => {
                const t = terms[offer.id];
                return (
                  <li key={offer.id} className="row-item">
                    <Link className="item-link" href={`/test-offers/${offer.id}`}><strong>{t?.display_name ?? "…"}</strong></Link>
                    <span>{t ? `${formatBytes(t.traffic_bytes)} · ${formatDuration(t.duration_seconds)}` : ""}{offer.product_id ? ` · محصول: ${productName(offer.product_id)}` : ""}</span>
                    <span><Badge tone={offer.enabled ? "good" : "warn"}>{offer.enabled ? "فعال" : "غیرفعال"}</Badge></span>
                    <span />
                  </li>
                );
              })}
            </ul>
          </section>
        )}
      </LoadGate>
    </>
  );
}
