"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";

import { BackLink, CustomerName, Money, ShortId, useCan, type CustomerRef } from "../../../components/finance";
import { useAction, useLoad } from "../../../components/hooks";
import { useDirtyGuard } from "../../../components/studio";
import { Badge, ConfirmDialog, Field, HelpTip, LoadGate, Notice } from "../../../components/ui";
import { DECISIONS, ORDER_KIND, REVIEW_REASONS, SMS_CATEGORY, buildDecision, type DecisionForm } from "../../../lib/finance";
import { dateTime, label } from "../../../lib/format";
import { exactTomanToRials, formatTomanExact, wholeToman } from "../../../lib/money";

interface SmsEvidence {
  event_id: string;
  sender: string | null;
  device_received_at: string | null;
  ingested_at: string;
  is_test: boolean;
  parsed: { category?: string; amount_rial?: number | null; reason?: string } | null;
  mode: string;
}
interface Review {
  id: string;
  order_id: string | null;
  topup_id: string | null;
  customer_id: string;
  expected_amount_rial: number;
  deadline: string;
  receipt_ids: string[];
  receipt_times: string[];
  sms: SmsEvidence[];
  late_claim_at: string | null;
  reasons: string[];
  decision: string | null;
  actor_admin_id: string | null;
  note: string | null;
  actual_amount_rial: number | null;
  decided_at: string | null;
}
interface OrderContext {
  kind: string;
  product_name: string | null;
  purchaser: CustomerRef;
  status: string;
  service_amount_rial: number;
}
type Action = DecisionForm["action"];

const ACTIONS: { action: Action; permission: string; title: string; text: string }[] = [
  { action: "ACCEPT", permission: "payment_review.accept", title: "تأیید پرداخت برای سفارش", text: "مبلغ دقیق سفارش واریز شده است؛ سفارش تسویه و سرویس تحویل می‌شود." },
  { action: "CASH_CREDIT", permission: "payment_review.cash_credit", title: "واریز دستی به کیف پول نقدی", text: "مبلغ واقعی واریزشده به کیف پول نقدی اضافه می‌شود؛ سفارش تسویه نمی‌شود." },
  { action: "REJECT", permission: "payment_review.reject", title: "رد / نامرتبط", text: "رسید یا پیامک به این سفارش مربوط نیست؛ هیچ اثر مالی ایجاد نمی‌شود." },
];

function ReceiptPreview({ reviewId, receiptId, at }: { reviewId: string; receiptId: string; at: string }) {
  const [image, setImage] = useState(true);
  const src = `/api/receipts/${reviewId}/${receiptId}`;
  return (
    <figure className="receipt-frame">
      {/* Private evidence must not pass through the cached next/image optimizer. */}
      {/* eslint-disable-next-line @next/next/no-img-element */}
      {image ? <img src={src} alt={`رسید ارسال‌شده در ${dateTime(at)}`} onError={() => setImage(false)} /> : null}
      <figcaption className="row">
        <span className="muted">{dateTime(at)}</span>
        <a className="button ghost small" href={src} target="_blank" rel="noopener noreferrer">باز کردن فایل</a>
      </figcaption>
    </figure>
  );
}

// A wallet top-up uses the same three decisions; acceptance credits the exact amount to cash.
const TOPUP_TEXT: Partial<Record<Action, { title: string; text: string }>> = {
  ACCEPT: { title: "تأیید شارژ کیف پول", text: "مبلغ دقیق واریز شده است؛ همین مبلغ به کیف پول نقدی و پاداش ثبت‌شده (در صورت وجود) به اعتبار هدیه اضافه می‌شود." },
  CASH_CREDIT: { title: "واریز مبلغ واقعی به کیف پول نقدی", text: "مبلغ واریزی با مبلغ درخواست متفاوت است؛ مبلغ واقعی بدون پاداش به کیف پول نقدی اضافه می‌شود." },
  REJECT: { title: "رد / نامرتبط", text: "رسید یا پیامک به این شارژ مربوط نیست؛ هیچ اثر مالی ایجاد نمی‌شود. دلیل رد به مشتری نمایش داده می‌شود." },
};

function DecisionPanel({ review, onDone }: { review: Review; onDone: (chosen: Action) => void }) {
  const can = useCan();
  const action = useAction();
  const allowed = ACTIONS.filter((item) => can(item.permission)).map((item) =>
    review.topup_id ? { ...item, ...TOPUP_TEXT[item.action] } : item,
  );
  const production = review.sms.filter((sms) => !sms.is_test);
  const [form, setForm] = useState<DecisionForm>({
    action: allowed[0]?.action ?? "REJECT", note: "", amount: "", smsEventId: production.length === 1 ? production[0].event_id : "",
    bankReference: "", overrideReason: "",
  });
  const [confirm, setConfirm] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  useDirtyGuard(form);
  if (!allowed.length) return <Notice tone="warn">برای تصمیم‌گیری دربارهٔ این پرداخت دسترسی ندارید.</Notice>;

  const whole = wholeToman(form.amount);
  const enteredRial = form.action === "ACCEPT" ? exactTomanToRials(form.amount) : whole === null ? null : whole * 10;
  const selected = production.find((sms) => sms.event_id === form.smsEventId);
  const credits = production.filter((sms) => sms.parsed?.category === "CREDIT" && typeof sms.parsed.amount_rial === "number");
  const mismatch =
    form.action === "ACCEPT"
      ? typeof selected?.parsed?.amount_rial === "number" && selected.parsed.category === "CREDIT" && selected.parsed.amount_rial !== enteredRial
      : form.action === "CASH_CREDIT" && enteredRial !== null && credits.some((sms) => sms.parsed?.amount_rial !== enteredRial);
  const needsSms = form.action !== "REJECT" && review.sms.length > 0;
  const choice = allowed.find((item) => item.action === form.action)!;

  const open = () => {
    const built = buildDecision(form, review.expected_amount_rial);
    if (!built.ok) return setProblem(built.error);
    if (needsSms && !form.smsEventId) return setProblem("پیامک بانکی مرتبط را انتخاب کنید؛ هر پیامک فقط یک‌بار قابل استفاده است.");
    if (mismatch && !form.overrideReason.trim()) return setProblem("مبلغ با پیامک بانکی متفاوت است؛ دلیل نادیده‌گرفتن را بنویسید.");
    setProblem(null);
    setConfirm(true);
  };
  const submit = async () => {
    const built = buildDecision(form, review.expected_amount_rial);
    if (!built.ok) return;
    const result = await action.run("POST", `/api/admin/payments/reviews/${review.id}/decision`, built.payload);
    if (result.ok) {
      setConfirm(false);
      onDone(form.action);
    }
  };
  const summary =
    form.action === "ACCEPT" && review.topup_id
      ? `مبلغ ${formatTomanExact(review.expected_amount_rial)} به کیف پول نقدی مشتری اضافه می‌شود. این تصمیم قطعی است.`
      : form.action === "ACCEPT"
      ? `سفارش با مبلغ ${formatTomanExact(review.expected_amount_rial)} تسویه می‌شود. این تصمیم قطعی است.`
      : form.action === "CASH_CREDIT"
        ? `مبلغ ${enteredRial !== null ? formatTomanExact(enteredRial) : "—"} به کیف پول نقدی مشتری اضافه می‌شود و سفارش تسویه نمی‌شود. این تصمیم قطعی است.`
        : "این مورد رد می‌شود و هیچ مبلغی جابه‌جا نمی‌شود.";

  return (
    <section className="card stack">
      <h2>تصمیم</h2>
      <div className="choice-grid" role="radiogroup" aria-label="نوع تصمیم">
        {allowed.map((item) => (
          <label key={item.action} className="choice" data-selected={form.action === item.action}>
            <input type="radio" name="decision" checked={form.action === item.action} onChange={() => { setForm({ ...form, action: item.action, amount: "", overrideReason: "" }); setProblem(null); }} />
            <span><strong>{item.title}</strong><span className="muted">{item.text}</span></span>
          </label>
        ))}
      </div>
      {form.action !== "REJECT" ? (
        <>
          <Field
            label={form.action === "ACCEPT" ? "مبلغ دقیق دیده‌شده در حساب (تومان)" : "مبلغ واقعی واریزشده (تومان، بدون اعشار)"}
            help={{
              title: "ورود دستی مبلغ",
              text: form.action === "ACCEPT"
                ? "مبلغ را از حساب بانکی خود بخوانید و وارد کنید؛ باید دقیقاً برابر مبلغ سفارش باشد."
                : "مبلغ را از حساب بانکی خود وارد کنید. این مقدار به ریال تبدیل و به کیف پول نقدی اضافه می‌شود.",
              warning: "مبلغ پیامک به‌صورت خودکار پر نمی‌شود.",
            }}
          >
            <input dir="ltr" inputMode="decimal" autoComplete="off" value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value })} />
          </Field>
          {production.length ? (
            <Field label="پیامک بانکی مرتبط">
              <select value={form.smsEventId} onChange={(e) => setForm({ ...form, smsEventId: e.target.value })}>
                <option value="">انتخاب کنید</option>
                {production.map((sms) => (
                  <option key={sms.event_id} value={sms.event_id}>
                    {label(SMS_CATEGORY, sms.parsed?.category)} · {typeof sms.parsed?.amount_rial === "number" ? formatTomanExact(sms.parsed.amount_rial) : "بدون مبلغ"} · {dateTime(sms.device_received_at ?? sms.ingested_at)}
                  </option>
                ))}
              </select>
            </Field>
          ) : null}
          {mismatch ? (
            <Field label="دلیل پذیرش با وجود اختلاف با پیامک (لازم)">
              <input value={form.overrideReason} maxLength={2000} onChange={(e) => setForm({ ...form, overrideReason: e.target.value })} />
            </Field>
          ) : null}
          <Field label="شمارهٔ پیگیری بانکی (اختیاری)" help={{ title: "شمارهٔ پیگیری", text: "در صورت ثبت، همان شماره برای پرداخت دیگری روی همین حساب قابل استفاده نیست." }}>
            <input dir="ltr" value={form.bankReference} maxLength={200} onChange={(e) => setForm({ ...form, bankReference: e.target.value })} />
          </Field>
        </>
      ) : null}
      <Field label={form.action === "REJECT" ? "دلیل رد (لازم؛ به مشتری نمایش داده می‌شود)" : "توضیح بررسی (لازم)"}>
        <textarea value={form.note} maxLength={2000} rows={2} onChange={(e) => setForm({ ...form, note: e.target.value })} />
      </Field>
      {problem ? <Notice>{problem}</Notice> : null}
      <div className="row">
        <button type="button" className={`button${form.action === "REJECT" ? " danger" : ""}`} disabled={action.busy} onClick={open}>
          {choice.title}
        </button>
      </div>
      {confirm ? (
        <ConfirmDialog
          title={choice.title}
          summary={summary}
          confirmLabel="ثبت قطعی تصمیم"
          danger={form.action === "REJECT"}
          busy={action.busy}
          error={action.error}
          onConfirm={() => void submit()}
          onCancel={() => { setConfirm(false); action.clear(); }}
        />
      ) : null}
    </section>
  );
}

export default function ReviewDetail() {
  const { id } = useParams<{ id: string }>();
  const can = useCan();
  const { status, data, reload } = useLoad<Review>(`/api/admin/payments/reviews/${id}`);
  // Order context is a separate permission (orders.read); review decisions never depend on it.
  const order = useLoad<OrderContext>(
    data?.order_id && can("orders.read") ? `/api/admin/orders/${data.order_id}` : null,
  );
  const [chosen, setChosen] = useState<Action | null>(null);
  const finishedByOther = chosen && data?.decision && data.decision !== chosen;
  return (
    <>
      <BackLink href="/payments">بازگشت به بررسی پرداخت‌ها</BackLink>
      <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
        {data ? (
          <div className="stack">
            <div className="section-head">
              <h1>بررسی پرداخت <Money rial={data.expected_amount_rial} /></h1>
              {data.decision ? <Badge tone={data.decision === "REJECT" ? "neutral" : "good"}>{label(DECISIONS, data.decision)}</Badge> : <Badge tone="warn">در انتظار تصمیم</Badge>}
            </div>
            {finishedByOther ? <Notice tone="warn">این مورد پیش‌تر با تصمیم «{label(DECISIONS, data.decision)}» بسته شده بود؛ تصمیم شما اعمال نشد.</Notice> : null}
            {chosen && !finishedByOther ? <Notice tone="good">تصمیم ثبت شد.</Notice> : null}
            <div className="split">
              <div className="stack">
                <section className="card">
                  <dl className="facts">
                    <dt>مشتری</dt><dd>
                      {order.data ? <CustomerName customer={order.data.purchaser} /> : can("users.read") ? <Link href={`/customers/${data.customer_id}`}>مشاهدهٔ کاربر</Link> : <ShortId id={data.customer_id} />}
                    </dd>
                    <dt>{data.topup_id ? "نوع" : "سفارش"}</dt>
                    <dd>
                      {data.topup_id ? (
                        <Badge tone="neutral">شارژ کیف پول</Badge>
                      ) : data.order_id && can("orders.read") ? (
                        <Link href={`/orders/${data.order_id}`}>{order.data ? `${label(ORDER_KIND, order.data.kind)} · ${order.data.product_name ?? ""}` : "مشاهدهٔ سفارش"}</Link>
                      ) : data.order_id ? <ShortId id={data.order_id} /> : null}
                    </dd>
                    <dt>مبلغ دقیق مورد انتظار</dt><dd><strong><Money rial={data.expected_amount_rial} /></strong></dd>
                    <dt>مهلت پرداخت</dt><dd>{dateTime(data.deadline)}</dd>
                    {data.late_claim_at ? (<><dt>ادعای دیرهنگام</dt><dd>{dateTime(data.late_claim_at)}</dd></>) : null}
                    <dt>علت بررسی</dt>
                    <dd>{data.reasons.length ? data.reasons.map((reason) => label(REVIEW_REASONS, reason)).join("، ") : "بررسی دستی"}</dd>
                  </dl>
                </section>
                <section className="card stack">
                  <h2>
                    پیامک‌های بانکی <HelpTip title="شواهد پیامک" text="پیامک به‌تنهایی اثبات پرداخت نیست. فقط واریز (نه برداشت، خرید، رمز یا موجودی) و فقط پیامک واقعی (نه آزمایشی) قابل استفاده است." />
                  </h2>
                  {data.sms.length === 0 ? <p className="muted">پیامکی به این مورد پیوست نشده است.</p> : null}
                  <ul className="list-plain">
                    {data.sms.map((sms) => (
                      <li key={sms.event_id} className="row">
                        <Badge tone={sms.is_test ? "neutral" : sms.parsed?.category === "CREDIT" ? "good" : "bad"}>
                          {sms.is_test ? "آزمایشی" : label(SMS_CATEGORY, sms.parsed?.category)}
                        </Badge>
                        <span>{typeof sms.parsed?.amount_rial === "number" ? formatTomanExact(sms.parsed.amount_rial) : "بدون مبلغ"}</span>
                        <span className="muted">{dateTime(sms.device_received_at ?? sms.ingested_at)}</span>
                        {can("sms.read") ? <Link href={`/sms/${sms.event_id}`}>جزئیات</Link> : null}
                      </li>
                    ))}
                  </ul>
                </section>
                {data.decision ? (
                  <section className="card">
                    <h2>تصمیم ثبت‌شده</h2>
                    <dl className="facts">
                      <dt>نتیجه</dt><dd>{label(DECISIONS, data.decision)}</dd>
                      <dt>زمان</dt><dd>{dateTime(data.decided_at)}</dd>
                      {data.actual_amount_rial ? (<><dt>مبلغ</dt><dd><Money rial={data.actual_amount_rial} /></dd></>) : null}
                      {data.note ? (<><dt>توضیح</dt><dd>{data.note}</dd></>) : null}
                      <dt>ثبت‌کننده</dt><dd>{data.actor_admin_id ? "ادمین" : "سیستم"}</dd>
                    </dl>
                  </section>
                ) : (
                  <DecisionPanel review={data} onDone={(action) => { setChosen(action); reload(); }} />
                )}
              </div>
              <section className="card stack">
                <h2>رسیدهای ارسالی</h2>
                {data.receipt_ids.length === 0 ? <p className="muted">رسیدی ارسال نشده است.</p> : null}
                {data.receipt_ids.map((receipt, index) => (
                  <ReceiptPreview key={receipt} reviewId={data.id} receiptId={receipt} at={data.receipt_times[index]} />
                ))}
              </section>
            </div>
          </div>
        ) : null}
      </LoadGate>
    </>
  );
}
