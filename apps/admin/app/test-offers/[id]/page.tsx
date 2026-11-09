"use client";

import { useParams } from "next/navigation";
import { useState } from "react";

import { BackLink } from "../../../components/finance";
import { useAction, useLoad } from "../../../components/hooks";
import { Panel } from "../../../components/layers";
import { useAdmin } from "../../../components/session";
import { DirtyGuard } from "../../../components/studio";
import { Badge, ConfirmDialog, Field, LoadGate, Notice } from "../../../components/ui";
import { dateTime } from "../../../lib/format";
import { bytesToGb, DECIMAL_GB, formatBytes, formatDuration, nonNegativeInt } from "../../../lib/money";
import { buildTerms, type TermsForm } from "../../../lib/test-offers.ts";

interface Offer { id: string; enabled: boolean; display_order: number }
interface Terms {
  id: string;
  version_number: number;
  display_name: string;
  description: string;
  traffic_bytes: number;
  duration_seconds: number;
  profile_id: string;
  created_at: string;
}
interface Profile { id: string; label: string; enabled: boolean; provider_group_id: string | null }

export default function TestOfferDetail() {
  const { id } = useParams<{ id: string }>();
  const { profile } = useAdmin();
  const offer = useLoad<{ offer: Offer; terms: Terms | null }>(`/api/admin/test-offers/${id}`);
  const versions = useLoad<Terms[]>(`/api/admin/test-offers/${id}/versions`);
  const profiles = useLoad<Profile[]>(profile.permissions.includes("providers.read") ? "/api/admin/provisioning-profiles" : null);
  const toggle = useAction();
  const publish = useAction();
  const [confirmToggle, setConfirmToggle] = useState(false);
  const [form, setForm] = useState<TermsForm | null>(null);
  const [confirming, setConfirming] = useState(false);
  const ordering = useAction();
  const [order, setOrder] = useState<string | null>(null);
  const canManage = profile.permissions.includes("trials.manage");
  const built = form ? buildTerms(form) : null;
  const labelOf = (profileId: string) => profiles.data?.find((item) => item.id === profileId)?.label ?? "—";

  const startEdit = () => {
    const current = offer.data?.terms;
    if (!current) return;
    const hours = current.duration_seconds % 86400 !== 0;
    setForm({
      name: current.display_name,
      description: current.description,
      // A legacy decimal-GB offer is offered back at the same nominal number of (now GiB) gigs.
      trafficGb: bytesToGb(current.traffic_bytes) || String(current.traffic_bytes / DECIMAL_GB),
      amount: String(hours ? current.duration_seconds / 3600 : current.duration_seconds / 86400),
      unit: hours ? "hour" : "day",
      profileId: current.profile_id,
    });
  };
  const flip = async () => {
    if (!offer.data) return;
    const result = await toggle.run("PUT", `/api/admin/test-offers/${id}`, {
      enabled: !offer.data.offer.enabled,
      display_order: offer.data.offer.display_order,
    });
    if (result.ok) {
      setConfirmToggle(false);
      offer.reload();
    }
  };
  // Display order only; enablement and terms are unchanged by this save.
  const orderValue = order ?? String(offer.data?.offer.display_order ?? 0);
  const orderNumber = nonNegativeInt(orderValue, 2_147_483_647);
  const saveOrder = async () => {
    if (!offer.data || orderNumber === null) return;
    const result = await ordering.run("PUT", `/api/admin/test-offers/${id}`, {
      enabled: offer.data.offer.enabled,
      display_order: orderNumber,
    });
    if (result.ok) {
      setOrder(null);
      offer.reload();
    }
  };
  const save = async () => {
    if (!built?.ok) return;
    const result = await publish.run("POST", `/api/admin/test-offers/${id}/versions`, built.payload);
    if (result.ok) {
      setConfirming(false);
      setForm(null);
      offer.reload();
      versions.reload();
    }
  };

  return (
    <>
      <BackLink href="/test-offers">بازگشت به پلن‌های تست</BackLink>
      <LoadGate status={offer.status === "ready" && !offer.data ? "loading" : offer.status} onRetry={offer.reload}>
        {offer.data ? (
          <div className="stack">
            <h1>{offer.data.terms?.display_name ?? "پلن تست"} <Badge tone={offer.data.offer.enabled ? "good" : "warn"}>{offer.data.offer.enabled ? "فعال" : "غیرفعال"}</Badge></h1>
            {offer.data.terms ? (
              <section className="card">
                <dl className="facts">
                  <dt>حجم</dt><dd>{formatBytes(offer.data.terms.traffic_bytes)}</dd>
                  <dt>مدت</dt><dd>{formatDuration(offer.data.terms.duration_seconds)}</dd>
                  <dt>پروفایل</dt><dd>{labelOf(offer.data.terms.profile_id)}</dd>
                  <dt>نسخهٔ شرایط</dt><dd>{offer.data.terms.version_number.toLocaleString("fa-IR-u-nu-latn")}</dd>
                </dl>
                {canManage ? (
                  <div className="row">
                    <button type="button" className="button ghost small" onClick={startEdit}>ویرایش شرایط (نسخهٔ جدید)</button>
                    <button type="button" className={`button small${offer.data.offer.enabled ? " danger" : ""}`} onClick={() => setConfirmToggle(true)}>
                      {offer.data.offer.enabled ? "غیرفعال‌کردن پلن" : "فعال‌کردن پلن"}
                    </button>
                  </div>
                ) : null}
                {canManage ? (
                  <form className="row" onSubmit={(event) => { event.preventDefault(); void saveOrder(); }}>
                    <Field label="ترتیب نمایش" hint="عدد کوچک‌تر بالاتر نمایش داده می‌شود.">
                      <input dir="ltr" inputMode="numeric" value={orderValue} onChange={(e) => setOrder(e.target.value)} />
                    </Field>
                    <button type="submit" className="button ghost small" disabled={orderNumber === null || order === null || ordering.busy}>ذخیرهٔ ترتیب</button>
                    {ordering.error ? <Notice>{ordering.error}</Notice> : null}
                  </form>
                ) : null}
              </section>
            ) : null}
            {form ? (
              <Panel onClose={() => setForm(null)}>
              <DirtyGuard value={form} />
              <form className="card stack" onSubmit={(event) => { event.preventDefault(); if (built?.ok) setConfirming(true); }}>
                <h2>شرایط جدید</h2>
                <Field label="نام نمایشی"><input value={form.name} maxLength={200} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
                <Field label="توضیح"><input value={form.description} maxLength={1000} onChange={(e) => setForm({ ...form, description: e.target.value })} /></Field>
                <div className="field-grid">
                  <Field label="حجم (گیگ = GiB)" hint={bytesToGb(offer.data?.terms?.traffic_bytes ?? 0) ? undefined : "نسخهٔ فعلی با واحد قدیمی GB اعشاری است؛ نسخهٔ جدید با GiB منتشر می‌شود (مطابق نمایش PasarGuard)."}><input dir="ltr" inputMode="decimal" value={form.trafficGb} onChange={(e) => setForm({ ...form, trafficGb: e.target.value })} /></Field>
                  <Field label="مدت">
                    <span className="row">
                      <input dir="ltr" inputMode="numeric" value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value })} />
                      <select value={form.unit} onChange={(e) => setForm({ ...form, unit: e.target.value as TermsForm["unit"] })}><option value="hour">ساعت</option><option value="day">روز</option></select>
                    </span>
                  </Field>
                </div>
                <Field label="پروفایل">
                  <select value={form.profileId} onChange={(e) => setForm({ ...form, profileId: e.target.value })}>
                    <option value="">انتخاب کنید…</option>
                    {profiles.data?.filter((p) => p.enabled && p.provider_group_id).map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}
                  </select>
                </Field>
                {built && !built.ok ? <p className="muted">{built.error}</p> : null}
                <div className="row">
                  <button type="submit" className="button small" disabled={!built?.ok}>بررسی و انتشار</button>
                  <button type="button" className="button ghost small" onClick={() => setForm(null)}>انصراف</button>
                </div>
              </form>
              </Panel>
            ) : null}
            <section className="card list">
              <h2>تاریخچهٔ نسخه‌ها</h2>
              <ul>
                {versions.data?.map((version) => (
                  <li key={version.id}>
                    <strong>نسخه {version.version_number.toLocaleString("fa-IR-u-nu-latn")} · {version.display_name}</strong>
                    <span className="muted">{formatBytes(version.traffic_bytes)} · {formatDuration(version.duration_seconds)}</span>
                    <time dateTime={version.created_at}>{dateTime(version.created_at)}</time>
                  </li>
                ))}
              </ul>
            </section>
            {toggle.error && !confirmToggle ? <Notice>{toggle.error}</Notice> : null}
          </div>
        ) : null}
      </LoadGate>
      {confirmToggle && offer.data ? (
        <ConfirmDialog
          title={offer.data.offer.enabled ? "غیرفعال‌کردن پلن تست" : "فعال‌کردن پلن تست"}
          summary={offer.data.offer.enabled ? "کاربران دیگر نمی‌توانند این پلن تست را دریافت کنند. سابقهٔ دریافت‌های قبلی حفظ می‌شود." : "کاربران دوباره می‌توانند این پلن تست را (طبق قانون یک‌بار مصرف) دریافت کنند."}
          confirmLabel="ثبت"
          danger={offer.data.offer.enabled}
          busy={toggle.busy}
          error={toggle.error}
          onConfirm={() => void flip()}
          onCancel={() => { setConfirmToggle(false); toggle.clear(); }}
        />
      ) : null}
      {confirming && built?.ok ? (
        <ConfirmDialog
          title="انتشار شرایط جدید پلن تست"
          summary={`شرایط جدید: ${formatBytes(built.payload.traffic_bytes)}، ${formatDuration(built.payload.duration_seconds)}. فقط دریافت‌های بعدی با این شرایط ساخته می‌شود و دریافت‌های قبلی تغییر نمی‌کنند.`}
          confirmLabel="انتشار"
          busy={publish.busy}
          error={publish.error}
          onConfirm={() => void save()}
          onCancel={() => { setConfirming(false); publish.clear(); }}
        />
      ) : null}
    </>
  );
}
