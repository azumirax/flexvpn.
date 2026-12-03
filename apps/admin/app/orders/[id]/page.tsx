"use client";

import Link from "next/link";
import { useParams } from "next/navigation";

import { BackLink, CustomerName, Money, ShortId, useCan, type CustomerRef } from "../../../components/finance";
import { useLoad } from "../../../components/hooks";
import { Badge, HelpTip, LoadGate } from "../../../components/ui";
import {
  ATTEMPT_STATUS, DECISIONS, FULFILLMENT, FUNDING_MODE, HOLD_STATUS, ORDER_KIND, ORDER_STATUS,
  PAYMENT_PURPOSE, PROVENANCE, orderTone,
} from "../../../lib/finance";
import { dateTime, label } from "../../../lib/format";
import { formatBytes, formatDuration } from "../../../lib/money";

interface Attempt {
  id: string;
  status: string;
  bank_name: string;
  destination_kind: string;
  base_remainder_rial: number;
  uplift_rial: number;
  expected_amount_rial: number;
  created_at: string;
  deadline: string;
  sms_grace_seconds: number;
  late_window_seconds: number;
  evidence_submitted_at: string | null;
  closed_at: string | null;
  receipt_count: number;
  late_claim_at: string | null;
  review_id: string | null;
  review_decision: string | null;
}
interface OrderDetail {
  id: string;
  kind: string;
  status: string;
  purchaser: CustomerRef;
  beneficiary: CustomerRef;
  product_name: string | null;
  product_version_id: string;
  traffic_bytes: number;
  duration_days: number;
  selling_price_rial: number;
  price_policy: string;
  discount_amount_rial: number;
  discount_code: string | null;
  service_amount_rial: number;
  subscription_id: string | null;
  created_at: string;
  closed_at: string | null;
  funding: { mode: string; cash_rial: number; promotional_rial: number; bank_base_rial: number } | null;
  holds: { source: string; amount_rial: number; status: string }[];
  attempts: Attempt[];
  settlement: {
    created_at: string;
    journal_entry_id: string;
    payment: { id: string; amount_rial: number; purpose: string; provenance: string; journal_entry_id: string } | null;
  } | null;
  fulfillment: { state: string; first_problem_at: string | null } | null;
}

export default function OrderDetailPage() {
  const { id } = useParams<{ id: string }>();
  const can = useCan();
  const { status, data, reload } = useLoad<OrderDetail>(`/api/admin/orders/${id}`);
  return (
    <>
      <BackLink href="/orders">بازگشت به سفارش‌ها</BackLink>
      <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
        {data ? (
          <div className="stack">
            <div className="section-head">
              <h1>{data.product_name ?? "سفارش"}</h1>
              <Badge tone={orderTone(data.status)}>{label(ORDER_STATUS, data.status)}</Badge>
            </div>
            <section className="card">
              <dl className="facts">
                <dt>شناسه</dt><dd><ShortId id={data.id} /></dd>
                <dt>نوع</dt><dd>{label(ORDER_KIND, data.kind)}{data.purchaser.user_id !== data.beneficiary.user_id ? " (هدیه)" : ""}</dd>
                <dt>خریدار</dt><dd><CustomerName customer={data.purchaser} /></dd>
                {data.purchaser.user_id !== data.beneficiary.user_id ? (<><dt>گیرنده</dt><dd><CustomerName customer={data.beneficiary} /></dd></>) : null}
                <dt>حجم و مدت ثبت‌شده</dt><dd>{formatBytes(data.traffic_bytes)} · {formatDuration(data.duration_days * 86400)}</dd>
                <dt>
                  قیمت پلن <HelpTip title="قیمت ثبت‌شده" text="قیمت و مشخصات نسخهٔ پلن هنگام ساخت سفارش ثبت شده و با تغییر بعدی قیمت عوض نمی‌شود." />
                </dt>
                <dd>
                  <Money rial={data.selling_price_rial} />
                  {data.price_policy === "reseller_price" ? <> · <Badge>قیمت نماینده</Badge></> : null}
                </dd>
                {data.discount_amount_rial ? (<><dt>تخفیف</dt><dd><Money rial={data.discount_amount_rial} />{data.discount_code ? <> · <code dir="ltr">{data.discount_code}</code></> : null}</dd></>) : null}
                <dt>مبلغ سرویس</dt><dd><Money rial={data.service_amount_rial} /></dd>
                <dt>ثبت</dt><dd>{dateTime(data.created_at)}</dd>
                {data.subscription_id && can("subscriptions.read") ? (<><dt>سرویس</dt><dd><Link href={`/services/${data.subscription_id}`}>مشاهدهٔ سرویس</Link></dd></>) : null}
                {data.fulfillment ? (<><dt>تحویل</dt><dd>{label(FULFILLMENT, data.fulfillment.state)}</dd></>) : null}
              </dl>
            </section>
            {data.funding ? (
              <section className="card">
                <h2>
                  ترکیب پرداخت <HelpTip title="ترتیب تأمین" text="قیمت پلن ← تخفیف ← اعتبار هدیه ← کیف پول نقدی ← باقی‌ماندهٔ بانکی. مبلغ اضافهٔ یکتاسازی واریز جدا و فقط برای تطبیق است." />
                </h2>
                <dl className="facts">
                  <dt>روش</dt><dd>{label(FUNDING_MODE, data.funding.mode)}</dd>
                  <dt>اعتبار هدیه</dt><dd><Money rial={data.funding.promotional_rial} /></dd>
                  <dt>کیف پول نقدی</dt><dd><Money rial={data.funding.cash_rial} /></dd>
                  <dt>باقی‌ماندهٔ بانکی</dt><dd><Money rial={data.funding.bank_base_rial} /></dd>
                </dl>
                {data.holds.length ? (
                  <ul className="list-plain">
                    {data.holds.map((hold, index) => (
                      <li key={index} className="muted">
                        {hold.source === "cash" ? "نقدی" : "هدیه"}: <Money rial={hold.amount_rial} /> · {label(HOLD_STATUS, hold.status)}
                      </li>
                    ))}
                  </ul>
                ) : null}
              </section>
            ) : null}
            <section className="card list">
              <h2>تلاش‌های پرداخت بانکی</h2>
              {data.attempts.length === 0 ? <p className="muted">تلاش پرداخت بانکی ندارد.</p> : null}
              <ul>
                {data.attempts.map((attempt) => (
                  <li key={attempt.id} className="stack">
                    <div className="row">
                      <Badge tone={attempt.status === "accepted" ? "good" : attempt.status === "expired" || attempt.status === "cancelled" ? "neutral" : "warn"}>
                        {label(ATTEMPT_STATUS, attempt.status)}
                      </Badge>
                      <strong><Money rial={attempt.expected_amount_rial} /></strong>
                      <span className="muted">{attempt.bank_name}</span>
                    </div>
                    <dl className="facts">
                      <dt>مبلغ پایه</dt><dd><Money rial={attempt.base_remainder_rial} /></dd>
                      <dt>
                        مبلغ اضافهٔ یکتاسازی <HelpTip title="مبلغ اضافهٔ یکتاسازی" text="مبلغ کوچکی که فقط برای یکتاکردن مبلغ واریز اضافه می‌شود و جزو قیمت سرویس نیست." />
                      </dt>
                      <dd><Money rial={attempt.uplift_rial} /></dd>
                      <dt>مهلت پرداخت</dt><dd>{dateTime(attempt.deadline)}</dd>
                      <dt>مهلت اضافهٔ پیامک</dt><dd>{formatDuration(attempt.sms_grace_seconds)}</dd>
                      <dt>رسید</dt><dd>{attempt.receipt_count.toLocaleString("fa-IR-u-nu-latn")} فایل{attempt.evidence_submitted_at ? ` · ${dateTime(attempt.evidence_submitted_at)}` : ""}</dd>
                      {attempt.late_claim_at ? (<><dt>اعلام واریز بعد از پایان مهلت</dt><dd>{dateTime(attempt.late_claim_at)}</dd></>) : null}
                      {attempt.review_id ? (
                        <>
                          <dt>بررسی</dt>
                          <dd>
                            {can("payment_review.read") ? <Link href={`/payments/${attempt.review_id}`}>{attempt.review_decision ? label(DECISIONS, attempt.review_decision) : "در انتظار تصمیم"}</Link> : label(DECISIONS, attempt.review_decision)}
                          </dd>
                        </>
                      ) : null}
                    </dl>
                  </li>
                ))}
              </ul>
            </section>
            {data.settlement ? (
              <section className="card">
                <h2>تسویه</h2>
                <dl className="facts">
                  <dt>زمان</dt><dd>{dateTime(data.settlement.created_at)}</dd>
                  {data.settlement.payment ? (
                    <>
                      <dt>پرداخت بانکی</dt>
                      <dd><Money rial={data.settlement.payment.amount_rial} /> · {label(PROVENANCE, data.settlement.payment.provenance)} · {label(PAYMENT_PURPOSE, data.settlement.payment.purpose)}</dd>
                    </>
                  ) : (<><dt>پرداخت بانکی</dt><dd>ندارد (کیف پول)</dd></>)}
                  {can("wallet_admin.read") ? (<><dt>سند حسابداری</dt><dd><Link href={`/finance/journal/${data.settlement.journal_entry_id}`}>مشاهدهٔ سند</Link></dd></>) : null}
                </dl>
              </section>
            ) : null}
          </div>
        ) : null}
      </LoadGate>
    </>
  );
}
