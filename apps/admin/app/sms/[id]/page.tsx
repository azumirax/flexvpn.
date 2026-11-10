"use client";

import { useParams } from "next/navigation";

import { BackLink, Money } from "../../../components/finance";
import { useLoad } from "../../../components/hooks";
import { Badge, LoadGate, Notice } from "../../../components/ui";
import { PARSER_KEYS, PARSER_MODE, REVIEW_REASONS, SMS_CATEGORY, SMS_OUTCOMES } from "../../../lib/finance";
import { dateTime, label } from "../../../lib/format";

interface SmsDetail {
  event_id: string;
  is_test: boolean;
  mode: string;
  sender: string | null;
  device_received_at: string | null;
  ingested_at: string;
  signature_at: string;
  parser: { parser_key?: string; parser_version?: number; category?: string; reason?: string; amount_rial?: number | null } | null;
  candidates: string[];
  outcome: string;
  reasons: string[];
}

export default function SmsDetailPage() {
  const { id } = useParams<{ id: string }>();
  const { status, data, reload } = useLoad<SmsDetail>(`/api/admin/payments/sms/${id}`);
  return (
    <>
      <BackLink href="/sms">بازگشت به پیامک بانکی</BackLink>
      <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
        {data ? (
          <div className="stack">
            <div className="section-head">
              <h1>پیامک {label(SMS_CATEGORY, data.parser?.category ?? "UNKNOWN")}</h1>
              <span className="row">
                {data.is_test ? <Badge>آزمایشی</Badge> : null}
                <Badge tone={data.outcome === "SETTLED" ? "good" : "neutral"}>{label(SMS_OUTCOMES, data.outcome)}</Badge>
              </span>
            </div>
            {data.is_test ? <Notice tone="warn">پیامک آزمایشی هرگز سفارشی را تسویه نمی‌کند و برای پرداخت قابل انتخاب نیست.</Notice> : null}
            <section className="card">
              <dl className="facts">
                <dt>فرستنده</dt><dd dir="ltr">{data.sender ?? "—"}</dd>
                <dt>دریافت در گوشی</dt><dd>{dateTime(data.device_received_at)}</dd>
                <dt>دریافت در سرور</dt><dd>{dateTime(data.ingested_at)}</dd>
                <dt>حالت هنگام دریافت</dt><dd>{label(PARSER_MODE, data.mode)}</dd>
                <dt>قالب</dt><dd>{data.parser?.parser_key ? `${label(PARSER_KEYS, data.parser.parser_key)} (نسخهٔ ${data.parser.parser_version ?? 1})` : "—"}</dd>
                <dt>نوع تشخیص‌داده‌شده</dt><dd>{label(SMS_CATEGORY, data.parser?.category ?? "UNKNOWN")}</dd>
                <dt>مبلغ</dt><dd>{typeof data.parser?.amount_rial === "number" ? <Money rial={data.parser.amount_rial} /> : "—"}</dd>
                <dt>سفارش‌های هم‌خوان</dt><dd>{data.candidates.length.toLocaleString("fa-IR-u-nu-latn")}</dd>
                <dt>علت‌ها</dt><dd>{data.reasons.length ? data.reasons.map((reason) => label(REVIEW_REASONS, reason)).join("، ") : "—"}</dd>
              </dl>
              <p className="muted">متن خام پیامک در فضای خصوصی نگهداری می‌شود و در این صفحه نمایش داده نمی‌شود.</p>
            </section>
          </div>
        ) : null}
      </LoadGate>
    </>
  );
}
