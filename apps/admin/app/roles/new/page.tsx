"use client";

import Link from "next/link";

import { RoleEditor } from "../../../components/role-editor";

export default function NewRole() {
  return (
    <>
      <p><Link href="/roles" className="muted">→ بازگشت به نقش‌ها</Link></p>
      <h1>نقش جدید</h1>
      <RoleEditor role={null} />
    </>
  );
}
