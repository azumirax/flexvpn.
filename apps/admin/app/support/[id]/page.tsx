"use client";

import { useParams } from "next/navigation";

import { SupportWorkspace } from "../../../components/support-inbox";
import { StateCard } from "../../../components/ui";
import { isUuid } from "../../../lib/proxy";

export default function SupportConversation() {
  const { id } = useParams<{ id: string }>();
  if (!isUuid(id)) return <StateCard title="تیکت پیدا نشد" text="نشانی این تیکت معتبر نیست." />;
  return <SupportWorkspace ticketId={id} />;
}
