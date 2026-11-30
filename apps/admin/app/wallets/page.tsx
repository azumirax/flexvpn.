"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { CustomerName, Money, useCan, type CustomerRef } from "../../components/finance";
import { useLoad, usePersistedState } from "../../components/hooks";
import { useAdmin } from "../../components/session";
import { Field, HelpTip, LoadGate, Notice, StateCard } from "../../components/ui";
import { normalizeDigits } from "../../lib/money";
import WalletActivity from "../../components/pages/wallet-activity";
import WalletSettings from "../../components/pages/wallet-settings";
import { Sections, useSection } from "../../components/sections";

interface WalletRow {
  user_id: string;
  cash_rial: number;
  promotional_rial: number;
  cash_held_rial: number;
  promotional_held_rial: number;
  customer: CustomerRef;
}

function WalletList() {
  const router = useRouter();
  const { api } = useAdmin();
  // Cursor pagination: each page starts after the last user of the previous one.
  const [view, setView] = usePersistedState<{ search: string; cursors: string[] }>("wallets", { search: "", cursors: [] });
  const [draft, setDraft] = useState(view.search);
  const [lookup, setLookup] = useState("");
  const [lookupError, setLookupError] = useState<string | null>(null);
  const after = view.cursors.at(-1);
  const query = new URLSearchParams({ limit: "25" });
  if (view.search) query.set("search", view.search);
  if (after) query.set("after", after);
  const { status, data, reload } = useLoad<WalletRow[]>(`/api/admin/wallets?${query.toString()}`);
  const username = draft.trim().replace(/^@/, "");
  const usernameOk = /^\w{0,64}$/.test(username);

  const open = async () => {
    const id = normalizeDigits(lookup);
    if (!/^\d{1,18}$/.test(id)) return setLookupError("شناسهٔ عددی تلگرام معتبر نیست.");
    const result = await api<{ user_id: string }>(`/api/admin/wallets/resolve?telegram_id=${id}`);
    if (result.ok) router.push(`/wallets/${result.data.user_id}`);
    else setLookupError(result.reason === "not_found" ? "کاربری با این شناسه ربات را شروع نکرده است." : "جست‌وجو انجام نشد.");
  };

  return (
    <>
      <h1>
        کیف پول کاربران{" "}
        <HelpTip title="کیف پول" text="موجودی نقدی و اعتبار هدیه از دفتر کل محاسبه می‌شود و مستقیم قابل ویرایش نیست؛ هر تغییر یک سند حسابداری با دلیل ثبت می‌کند." />
      </h1>
      <form className="card filters" onSubmit={(event) => { event.preventDefault(); void open(); }}>
        <Field label="باز کردن کیف پول با شناسهٔ عددی تلگرام">
          <input dir="ltr" inputMode="numeric" value={lookup} onChange={(e) => { setLookup(e.target.value); setLookupError(null); }} />
        </Field>
        {lookupError ? <Notice>{lookupError}</Notice> : null}
        <div className="row"><button type="submit" className="btn sm">باز کردن</button></div>
      </form>
      <form className="card filters" onSubmit={(event) => { event.preventDefault(); if (usernameOk) setView({ search: username, cursors: [] }); }}>
        <Field label="جست‌وجو در کیف‌پول‌های دارای موجودی (نام کاربری یا شناسه)">
          <input dir="ltr" value={draft} onChange={(e) => setDraft(e.target.value)} />
        </Field>
        <div className="row">
          <button type="submit" className="btn sm" disabled={!usernameOk}>جست‌وجو</button>
          <button type="button" className="btn ghost sm" onClick={() => { setDraft(""); setView({ search: "", cursors: [] }); }}>پاک‌کردن</button>
        </div>
      </form>
      <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
        {data && data.length === 0 ? (
          <StateCard title="کیف پول دارای موجودی پیدا نشد" text="برای کاربر بدون موجودی از جست‌وجوی شناسهٔ عددی بالا استفاده کنید." />
        ) : data ? (
          <section className="card list" aria-busy={status === "loading"}>
            <ul>
              {data.map((row) => (
                <li key={row.user_id} className="row-item">
                  <Link className="item-link" href={`/wallets/${row.user_id}`}>
                    <strong>نقدی: <Money rial={row.cash_rial} /></strong>
                    <span className="muted">هدیه: <Money rial={row.promotional_rial} /></span>
                  </Link>
                  <span><CustomerName customer={row.customer} /></span>
                  <span className="muted">رزرو: <Money rial={row.cash_held_rial + row.promotional_held_rial} /></span>
                  <span />
                </li>
              ))}
            </ul>
            <div className="pager">
              <button type="button" className="btn ghost" disabled={!view.cursors.length} onClick={() => setView({ ...view, cursors: view.cursors.slice(0, -1) })}>قبلی</button>
              <span>صفحهٔ {(view.cursors.length + 1).toLocaleString("fa-IR-u-nu-latn")}</span>
              <button
                type="button"
                className="btn ghost"
                disabled={data.length < 25}
                onClick={() => setView({ ...view, cursors: [...view.cursors, data[data.length - 1].user_id] })}
              >
                بعدی
              </button>
            </div>
          </section>
        ) : null}
      </LoadGate>
    </>
  );
}

export default function WalletsPage() {
  const can = useCan();
  const allowed = useSection();
  return (
    <Sections
      sections={[
        { key: "wallets", title: "کیف پول کاربران", allowed: can("wallet_admin.read"), render: () => <WalletList /> },
        { key: "activity", title: "فعالیت‌ها", allowed: allowed("/wallet-activity"), render: () => <WalletActivity /> },
        { key: "settings", title: "تنظیمات", allowed: allowed("/wallet-settings"), render: () => <WalletSettings /> },
      ]}
    />
  );
}
