"use client";

import Link from "next/link";
import { useState } from "react";

import { useAction, useLoad, usePersistedState } from "../../components/hooks";
import { useAdmin } from "../../components/session";
import { Badge, ConfirmDialog, Field, HelpTip, LoadGate, Notice } from "../../components/ui";

interface Role { id: string; name: string; version: number; is_system: boolean; permission_count: number; admin_count: number; archived_at: string | null }

// G4 (Stage 6 item 4, built in Issue #78): archive an unassigned role, restore an archived one.
function RoleState({ role, onDone }: { role: Role; onDone: () => void }) {
  const action = useAction();
  const [open, setOpen] = useState(false);
  const archived = Boolean(role.archived_at);
  const submit = async () => {
    const result = await action.run("POST", `/api/admin/roles/${role.id}/${archived ? "restore" : "archive"}`, { expected_version: role.version });
    if (result.ok || (result.reason === "conflict" && result.code === "stale")) {
      setOpen(false);
      onDone();
    }
  };
  return (
    <>
      <button type="button" className={`button ghost small${archived ? "" : " danger"}`} disabled={!archived && role.admin_count > 0} title={!archived && role.admin_count > 0 ? "ابتدا نقش را از ادمین‌هایش بگیرید" : undefined} onClick={() => { action.clear(); setOpen(true); }}>
        {archived ? "بازیابی" : "بایگانی"}
      </button>
      {open ? (
        <ConfirmDialog
          title={`${archived ? "بازیابی" : "بایگانی"} نقش «${role.name}»`}
          summary={archived ? "نقش با همان نام و دسترسی‌ها برمی‌گردد و دوباره قابل انتخاب می‌شود." : "نقش از انتخابگرها برداشته می‌شود و قابل ویرایش یا اعطا نیست؛ نام و دسترسی‌هایش حفظ می‌شود و بعداً قابل بازیابی است."}
          confirmLabel={archived ? "بازیابی" : "بایگانی شود"}
          danger={!archived}
          busy={action.busy}
          error={action.error}
          onConfirm={() => void submit()}
          onCancel={() => setOpen(false)}
        />
      ) : null}
    </>
  );
}

export default function Roles() {
  const { profile } = useAdmin();
  const [filter, setFilter] = usePersistedState<"current" | "archived">("roles-archive", "current");
  const { status, data, reload } = useLoad<Role[]>(`/api/admin/roles${filter === "archived" ? "?include_archived=true" : ""}`);
  const manage = profile.permissions.includes("roles.manage");
  const rows = data?.filter((role) => (filter === "archived") === Boolean(role.archived_at)) ?? null;
  return (
    <>
      <div className="section-head">
        <h1>نقش‌ها <HelpTip title="نقش" text="هر نقش مجموعه‌ای از دسترسی‌هاست. می‌توانید دسترسی را به «همهٔ کاربران» یا «فقط کاربران من» محدود کنید. نقشی که به هیچ ادمینی داده نشده قابل بایگانی است." /></h1>
        {manage ? <Link className="button small" href="/roles/new">نقش جدید</Link> : null}
      </div>
      <div className="card filters">
        <div className="field-grid">
          <Field label="نمایش">
            <select value={filter} onChange={(e) => setFilter(e.target.value as "current" | "archived")}>
              <option value="current">نقش‌های فعال</option>
              <option value="archived">بایگانی</option>
            </select>
          </Field>
        </div>
      </div>
      <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
        <section className="card list">
          {rows?.length === 0 ? <p className="muted">{filter === "archived" ? "نقش بایگانی‌شده‌ای نیست." : "نقشی ثبت نشده است."}</p> : null}
          <ul>
            {rows?.map((role) => (
              <li key={role.id} className="row-item">
                <Link className="item-link" href={`/roles/${role.id}`}>
                  <strong>{role.name}</strong>
                </Link>
                <span>{role.permission_count.toLocaleString("fa-IR-u-nu-latn")} دسترسی</span>
                <span>{role.admin_count.toLocaleString("fa-IR-u-nu-latn")} ادمین</span>
                <span>{role.is_system ? <Badge tone="warn">سیستمی</Badge> : role.archived_at ? <Badge>بایگانی</Badge> : null}</span>
                {manage && !role.is_system ? <RoleState role={role} onDone={reload} /> : null}
              </li>
            ))}
          </ul>
          {rows?.some((role) => !role.archived_at && role.admin_count > 0) && manage ? <Notice tone="warn">نقشی که به ادمینی داده شده تا گرفتن آن از ادمین‌ها بایگانی نمی‌شود.</Notice> : null}
        </section>
      </LoadGate>
    </>
  );
}
