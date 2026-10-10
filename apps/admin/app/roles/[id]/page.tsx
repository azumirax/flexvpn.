"use client";

import Link from "next/link";
import { useParams } from "next/navigation";

import { useLoad } from "../../../components/hooks";
import { RoleEditor, type RoleData } from "../../../components/role-editor";
import { LoadGate } from "../../../components/ui";

export default function RolePage() {
  const { id } = useParams<{ id: string }>();
  const { status, data, reload } = useLoad<RoleData>(`/api/admin/roles/${id}`);
  return (
    <>
      <p><Link href="/roles" className="muted">→ بازگشت به نقش‌ها</Link></p>
      <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
        {data ? (
          <>
            <h1>{data.name}</h1>
            <RoleEditor key={`${data.id}:${data.version}`} role={data} />
          </>
        ) : null}
      </LoadGate>
    </>
  );
}
