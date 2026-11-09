"use client";

import Link from "next/link";
import { useState } from "react";

import { BackLink } from "../../../components/finance";
import { useAction, useLoad } from "../../../components/hooks";
import { useLayers } from "../../../components/layers";
import { useUnsavedGuard } from "../../../components/studio";
import { Badge, ConfirmDialog, Field, Notice } from "../../../components/ui";
import { telegramIdValue } from "../../../lib/customers";
import { normalizeDigits } from "../../../lib/money";
import { telegramLabel } from "../../../lib/format";

interface Identity { user_id: string; telegram_id: number; username: string | null; admin_id: string | null; admin_active: boolean | null; admin_removed?: boolean }
interface Role { id: string; name: string; is_system: boolean }

export default function NewAdmin() {
  const layers = useLayers();
  const lookup = useAction();
  const create = useAction();
  const roles = useLoad<Role[]>("/api/admin/roles");
  const [telegram, setTelegram] = useState("");
  const [identity, setIdentity] = useState<Identity | null>(null);
  const [missing, setMissing] = useState(false);
  const [picked, setPicked] = useState<string[]>([]);
  const [confirming, setConfirming] = useState(false);
  const digits = normalizeDigits(telegram);

  const resolve = async () => {
    setIdentity(null);
    setMissing(false);
    const telegramId = telegramIdValue(digits);
    if (telegramId === null) return;
    const result = await lookup.run<Identity>("POST", "/api/admin/admins/resolve", { telegram_id: telegramId });
    if (result.ok) setIdentity(result.data);
    else if (result.reason === "not_found") setMissing(true);
  };
  const submit = async () => {
    if (!identity) return;
    const result = await create.run<{ id: string }>("POST", "/api/admin/admins", {
      telegram_id: identity.telegram_id,
      user_id: identity.user_id,
      role_ids: picked,
    });
    if (result.ok) layers.navigate(`/admins/${result.data.id}`, { force: true });
  };
  useUnsavedGuard(Boolean(telegram.trim() || picked.length), "افزودن ادمین تکمیل نشده است. بدون ذخیره خارج می‌شوید؟");

  return (
    <>
      <BackLink href="/admins">بازگشت به ادمین‌ها</BackLink>
      <h1>افزودن ادمین</h1>
      <div className="stack">
        <section className="card stack">
          <h2>1. شناسایی کاربر</h2>
          <form className="row" onSubmit={(event) => { event.preventDefault(); void resolve(); }}>
            <Field label="شناسهٔ عددی تلگرام">
              <input dir="ltr" inputMode="numeric" value={telegram} onChange={(e) => { setTelegram(e.target.value); setIdentity(null); setMissing(false); }} />
            </Field>
            <button type="submit" className="button small" disabled={lookup.busy || telegramIdValue(digits) === null}>بررسی</button>
          </form>
          {missing ? <Notice tone="warn">این شناسه در ربات ثبت نشده است. از فرد بخواهید ابتدا ربات فروشگاه را در تلگرام استارت کند، سپس دوباره تلاش کنید.</Notice> : null}
          {lookup.error ? <Notice>{lookup.error}</Notice> : null}
          {identity ? (
            <div className="notice good">
              <strong dir="ltr">{telegramLabel(identity.username, identity.telegram_id)}</strong>{" "}
              <span className="muted" dir="ltr">{identity.telegram_id}</span>
              <p>
                {identity.admin_removed
                  ? <Badge tone="warn">این کاربر قبلاً ادمین بوده و حذف شده است؛ افزودن دوباره فقط نقش‌هایی را می‌دهد که اکنون انتخاب کنید.</Badge>
                  : identity.admin_id ? <Badge tone="warn">این کاربر قبلاً ادمین است</Badge> : "حساب تأییدشدهٔ تلگرام پیدا شد. شناسه را با فرد موردنظر تطبیق دهید."}
              </p>
              {identity.admin_id && !identity.admin_removed ? <Link href={`/admins/${identity.admin_id}`}>مشاهدهٔ ادمین</Link> : null}
            </div>
          ) : null}
        </section>
        {identity && (!identity.admin_id || identity.admin_removed) ? (
          <section className="card stack">
            <h2>2. نقش‌ها</h2>
            {roles.status === "forbidden" ? <p className="muted">برای انتخاب نقش به دسترسی «مشاهدهٔ نقش‌ها» نیاز است؛ ادمین بدون نقش ساخته می‌شود.</p> : null}
            {roles.data?.filter((role) => !role.is_system).map((role) => (
              <label key={role.id} className="check">
                <input type="checkbox" checked={picked.includes(role.id)} onChange={(e) => setPicked(e.target.checked ? [...picked, role.id] : picked.filter((id) => id !== role.id))} />
                {role.name}
              </label>
            ))}
            <button type="button" className="button" onClick={() => setConfirming(true)}>بررسی و تأیید</button>
          </section>
        ) : null}
      </div>
      {confirming && identity ? (
        <ConfirmDialog
          title="اعطای دسترسی ادمین"
          summary={`حساب ${telegramLabel(identity.username, identity.telegram_id)} (${identity.telegram_id}) به‌عنوان ادمین با ${picked.length.toLocaleString("fa-IR-u-nu-latn")} نقش مجاز می‌شود. ورود او همچنان فقط از طریق تلگرام انجام می‌شود.`}
          confirmLabel="مجاز شود"
          busy={create.busy}
          error={create.error}
          onConfirm={() => void submit()}
          onCancel={() => { setConfirming(false); create.clear(); }}
        />
      ) : null}
    </>
  );
}
