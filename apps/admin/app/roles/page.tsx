"use client";

import Link from "next/link";

import { useLoad } from "../../components/hooks";
import { useAdmin } from "../../components/session";
import { Badge, HelpTip, LoadGate } from "../../components/ui";

interface Role { id: string; name: string; version: number; is_system: boolean; permission_count: number; admin_count: number }

export default function Roles() {
  const { profile } = useAdmin();
  const { status, data, reload } = useLoad<Role[]>("/api/admin/roles");
  return (
    <>
      <div className="section-head">
        <h1>نقش‌ها <HelpTip title="نقش" text="هر نقش مجموعه‌ای از دسترسی‌هاست. می‌توانید دسترسی را به «همهٔ کاربران» یا «فقط کاربران من» محدود کنید." /></h1>
        {profile.permissions.includes("roles.manage") ? <Link className="button small" href="/roles/new">نقش جدید</Link> : null}
      </div>
      <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
        <section className="card list">
          <ul>
            {data?.map((role) => (
              <li key={role.id} className="row-item">
                <Link className="item-link" href={`/roles/${role.id}`}>
                  <strong>{role.name}</strong>
                </Link>
                <span>{role.permission_count.toLocaleString("fa-IR")} دسترسی</span>
                <span>{role.admin_count.toLocaleString("fa-IR")} ادمین</span>
                <span>{role.is_system ? <Badge tone="warn">سیستمی</Badge> : null}</span>
              </li>
            ))}
          </ul>
        </section>
      </LoadGate>
    </>
  );
}
