"use client";

import { useParams } from "next/navigation";
import { useState } from "react";

import { BackLink } from "../../../components/finance";
import { useAction, useLoad } from "../../../components/hooks";
import { useUnsavedGuard } from "../../../components/studio";
import { useAdmin } from "../../../components/session";
import { Badge, ConfirmDialog, Field, LoadGate, Notice } from "../../../components/ui";
import { dateTime } from "../../../lib/format";
import { nonNegativeInt } from "../../../lib/money";

interface View {
  enabled: boolean;
  count_renewals: boolean;
  available: number;
  reserved: number;
  consumed: number;
  sold_out: boolean;
}
interface Event {
  id: string;
  kind: string;
  added: number;
  available: number;
  reserved: number;
  consumed: number;
  created_at: string;
}
const KINDS: Record<string, string> = {
  configured: "تنظیم/شارژ", reserved: "رزرو", consumed: "مصرف", released: "آزادسازی",
};

export default function InventoryDetail() {
  const { id } = useParams<{ id: string }>();
  const { profile } = useAdmin();
  const view = useLoad<View>(`/api/admin/inventory/${id}`);
  const history = useLoad<Event[]>(`/api/admin/inventory/${id}/history?limit=30`);
  const product = useLoad<{ name: string }>(profile.permissions.includes("catalog.read") ? `/api/admin/catalog/products/${id}` : null);
  const action = useAction();
  const [draft, setDraft] = useState<{ enabled: boolean; renewals: boolean; add: string; remove: string } | null>(null);
  const [confirming, setConfirming] = useState(false);
  const canManage = profile.permissions.includes("inventory.manage");
  const form = draft ?? (view.data ? { enabled: view.data.enabled, renewals: view.data.count_renewals, add: "0", remove: "0" } : null);
  const add = form ? nonNegativeInt(form.add, 1_000_000) : null;
  const remove = form ? nonNegativeInt(form.remove, 1_000_000) : null;
  // Removal corrects an over-count of free stock only; reserved and sold units never change.
  const removeError =
    add && remove ? "افزودن و کاهش را با هم ثبت نکنید." : remove && view.data && remove > view.data.available ? "بیش از موجودی قابل‌فروش نمی‌توان کم کرد." : null;
  const valid = add !== null && remove !== null && !removeError;
  useUnsavedGuard(
    Boolean(draft && view.data && (draft.enabled !== view.data.enabled || draft.renewals !== view.data.count_renewals || draft.add.trim() !== "0" || draft.remove.trim() !== "0")),
  );

  const submit = async () => {
    if (!form || !valid) return;
    const result = await action.run("POST", `/api/admin/inventory/${id}`, {
      enabled: form.enabled,
      count_renewals: form.enabled && form.renewals,
      add_units: add,
      ...(remove ? { remove_units: remove } : {}),
    });
    if (result.ok) {
      setConfirming(false);
      setDraft(null);
      view.reload();
      history.reload();
    }
  };

  return (
    <>
      <BackLink href="/inventory">بازگشت به موجودی</BackLink>
      <LoadGate status={view.status === "ready" && !view.data ? "loading" : view.status} onRetry={view.reload}>
        {view.data && form ? (
          <div className="stack">
            <h1>{product.data?.name ?? "موجودی پلن"}</h1>
            <section className="card">
              <dl className="facts">
                <dt>نوع موجودی</dt><dd>{view.data.enabled ? <Badge>محدود</Badge> : <Badge>نامحدود</Badge>}</dd>
                <dt>قابل فروش</dt><dd>{view.data.available.toLocaleString("fa-IR-u-nu-latn")}</dd>
                <dt>در حال رزرو</dt><dd>{view.data.reserved.toLocaleString("fa-IR-u-nu-latn")}</dd>
                <dt>مصرف‌شده</dt><dd>{view.data.consumed.toLocaleString("fa-IR-u-nu-latn")}</dd>
              </dl>
            </section>
            {canManage ? (
              <form className="card stack" onSubmit={(event) => { event.preventDefault(); if (valid) setConfirming(true); }}>
                <h2>تنظیم و شارژ موجودی</h2>
                <label className="check">
                  <input type="checkbox" checked={form.enabled} onChange={(e) => setDraft({ ...form, enabled: e.target.checked })} />
                  موجودی محدود
                </label>
                <Field label="افزودن به موجودی" hint="شارژ مجدد؛ هر تغییر در تاریخچه ثبت می‌شود." help={{ title: "شارژ موجودی", text: "این عدد به موجودی قابل‌فروش اضافه می‌شود." }}>
                  <input dir="ltr" inputMode="numeric" value={form.add} onChange={(e) => setDraft({ ...form, add: e.target.value })} />
                </Field>
                <Field label="کاهش موجودی (اصلاح شمارش)" hint="فقط از موجودی قابل‌فروش کم می‌شود؛ رزرو و فروخته‌شده دست نمی‌خورد." help={{ title: "اصلاح موجودی", text: "اگر موجودی بیشتر از واقعیت وارد شده، این مقدار از موجودی قابل‌فروش کم می‌شود و در تاریخچه با علامت منفی ثبت می‌شود." }}>
                  <input dir="ltr" inputMode="numeric" value={form.remove} onChange={(e) => setDraft({ ...form, remove: e.target.value })} />
                </Field>
                {removeError ? <Notice>{removeError}</Notice> : null}
                <label className="check">
                  <input type="checkbox" checked={form.enabled && form.renewals} disabled={!form.enabled} onChange={(e) => setDraft({ ...form, renewals: e.target.checked })} />
                  تمدید هم از موجودی کم کند
                </label>
                <p className="muted">پیش‌فرض خاموش است: فقط خرید جدید (و ساخت سرویس رایگان) یک واحد مصرف می‌کند. در صورت روشن‌بودن، تمدید عادی، هدیه و خودکار هم می‌شمارند.</p>
                <button type="submit" className="btn" disabled={!valid || action.busy}>بررسی و ثبت</button>
              </form>
            ) : null}
            <section className="card list">
              <h2>تاریخچهٔ موجودی</h2>
              <ul>
                {history.data?.map((event) => (
                  <li key={event.id}>
                    <strong>{KINDS[event.kind] ?? event.kind}{event.added ? ` (${event.added > 0 ? "+" : "−"}${Math.abs(event.added).toLocaleString("fa-IR-u-nu-latn")})` : ""}</strong>
                    <span className="muted">قابل فروش {event.available.toLocaleString("fa-IR-u-nu-latn")} · رزرو {event.reserved.toLocaleString("fa-IR-u-nu-latn")} · مصرف {event.consumed.toLocaleString("fa-IR-u-nu-latn")}</span>
                    <time dateTime={event.created_at}>{dateTime(event.created_at)}</time>
                  </li>
                ))}
              </ul>
              {history.data && history.data.length === 0 ? <p className="muted">رویدادی ثبت نشده است.</p> : null}
            </section>
          </div>
        ) : null}
      </LoadGate>
      {confirming && form && valid ? (
        <ConfirmDialog
          title="ثبت تنظیمات موجودی"
          summary={
            <>
              <p>{form.enabled ? `موجودی محدود${add ? ` و ${add.toLocaleString("fa-IR-u-nu-latn")} واحد به موجودی اضافه می‌شود` : ""}${remove ? ` و ${remove.toLocaleString("fa-IR-u-nu-latn")} واحد از موجودی قابل‌فروش کم می‌شود` : ""}.` : "موجودی نامحدود می‌شود و شمارش انجام نمی‌شود."}</p>
              <p>{form.enabled && form.renewals ? "تمدیدها هم از موجودی کم می‌کنند." : "تمدیدها از موجودی کم نمی‌کنند."}</p>
            </>
          }
          confirmLabel="ثبت"
          busy={action.busy}
          error={action.error}
          onConfirm={() => void submit()}
          onCancel={() => { setConfirming(false); action.clear(); }}
        />
      ) : null}
    </>
  );
}
