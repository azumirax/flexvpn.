"use client";

import Link from "next/link";
import { useState } from "react";

import { useLoad } from "../../components/hooks";
import { useAdmin } from "../../components/session";
import { Badge, Field, HelpTip, LoadGate, Pager } from "../../components/ui";
import { telegramLabel } from "../../lib/format";

interface Item { id: string; telegram_id: number; username: string | null; is_active: boolean; is_owner: boolean; roles: { id: string; name: string }[]; removed_at?: string | null }
interface Page { items: Item[]; page: number; page_size: number; total: number }

export default function Admins() {
  const { profile } = useAdmin();
  const [page, setPage] = useState(1);
  // Issue #78 R11: removed admins appear only under «حذف‌شده» (`state=removed`).
  const [removed, setRemoved] = useState(false);
  const { status, data, reload } = useLoad<Page>(`/api/admin/admins?page=${page}&page_size=25${removed ? "&state=removed" : ""}`);
  return (
    <>
      <div className="section-head">
        <h1>ادمین‌ها <HelpTip title="ادمین" text="افزودن ادمین فقط برای کسی ممکن است که قبلاً ربات فروشگاه را استارت کرده باشد؛ شناسهٔ عددی به‌تنهایی احراز هویت نیست." /></h1>
        {profile.permissions.includes("admins.manage") ? <Link className="button small" href="/admins/new">افزودن ادمین</Link> : null}
      </div>
      <div className="card filters">
        <div className="field-grid">
          <Field label="نمایش">
            <select value={removed ? "removed" : "current"} onChange={(e) => { setRemoved(e.target.value === "removed"); setPage(1); }}>
              <option value="current">ادمین‌های فعلی</option>
              <option value="removed">حذف‌شده</option>
            </select>
          </Field>
        </div>
      </div>
      <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
        {data ? (
          <section className="card list" aria-busy={status === "loading"}>
            <ul>
              {data.items.map((admin) => (
                <li key={admin.id} className="row-item">
                  <Link className="item-link" href={`/admins/${admin.id}`}>
                    <strong dir="ltr">{telegramLabel(admin.username, admin.telegram_id)}</strong>
                    <span className="muted" dir="ltr">{admin.telegram_id}</span>
                  </Link>
                  <span>{admin.roles.map((role) => role.name).join("، ") || "بدون نقش"}</span>
                  <span>{admin.removed_at ? <Badge>حذف‌شده</Badge> : admin.is_active ? <Badge tone="good">فعال</Badge> : <Badge tone="bad">غیرفعال</Badge>}</span>
                  <span>{admin.is_owner ? <Badge tone="warn">مالک</Badge> : null}</span>
                </li>
              ))}
            </ul>
            {data.items.length === 0 ? <p className="muted">{removed ? "ادمین حذف‌شده‌ای نیست." : "ادمینی ثبت نشده است."}</p> : null}
            <Pager page={data.page} total={data.total} pageSize={data.page_size} busy={status === "loading"} onPage={setPage} />
          </section>
        ) : null}
      </LoadGate>
    </>
  );
}
