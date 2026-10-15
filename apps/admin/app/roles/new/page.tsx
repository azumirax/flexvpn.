"use client";


import { BackLink } from "../../../components/finance";
import { RoleEditor } from "../../../components/role-editor";

export default function NewRole() {
  return (
    <>
      <BackLink href="/roles">بازگشت به نقش‌ها</BackLink>
      <h1>نقش جدید</h1>
      <RoleEditor role={null} />
    </>
  );
}
