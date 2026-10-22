"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { Fragment, useState } from "react";

import { BackLink, CustomerName, Money, ShortId, useCan, type CustomerRef } from "../../../components/finance";
import { useAction, useLoad } from "../../../components/hooks";
import { useDirtyGuard } from "../../../components/studio";
import { Badge, ConfirmDialog, Field, HelpTip, LoadGate, Notice } from "../../../components/ui";
import { ATTEMPT_STATUS, DECISIONS, DEVICE_HEALTH, ORDER_KIND, REVIEW_REASONS, SMS_CATEGORY, buildDecision, type DecisionForm } from "../../../lib/finance";
import { dateTime, label } from "../../../lib/format";
import { exactTomanToRials, formatTomanExact, wholeToman } from "../../../lib/money";

interface SmsEvidence {
  event_id: string;
  sender: string | null;
  device_received_at: string | null;
  ingested_at: string;
  bank_at?: string | null;
  is_test: boolean;
  parsed: { category?: string; amount_rial?: number | null; reason?: string } | null;
  mode: string;
  consumed?: boolean;
  // A genuine, unspent bank credit that this decision may use.
  selectable?: boolean;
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
  reason_seen_at?: Record<string, string>;
  attempt_status?: string;
  attempt_created_at?: string | null;
  receipt_types?: string[];
  receipt_reused?: string[];
  receipt_exclusions?: { receipt_id: string; reason: string; created_at: string }[];
  device_health?: string[];
  unlinked_credits?: number;
  // Credits of another amount on this card: context only, never this invoice's evidence.
  other_credits?: { event_id: string; amount_rial: number | null; bank_at: string | null; ingested_at: string; consumed: boolean; linked_by_old_rule: boolean }[];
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
  // Only genuine unspent bank credits can fund a decision; used, test or non-credit SMS never
  // force a choice, so an independently verified no-SMS decision stays possible.
  const usable = review.sms.filter((sms) => sms.selectable);
  const reused = review.receipt_reused ?? [];
  const [form, setForm] = useState<DecisionForm>({
    action: allowed[0]?.action ?? "REJECT", note: "", amount: "", smsEventId: usable.length === 1 ? usable[0].event_id : "",
    bankReference: "", overrideReason: "", excludedReceipts: [], exclusionReason: "",
  });
  const [confirm, setConfirm] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  useDirtyGuard(form);
  if (!allowed.length) return <Notice tone="warn">برای تصمیم‌گیری دربارهٔ این پرداخت دسترسی ندارید.</Notice>;

  const whole = wholeToman(form.amount);
  const enteredRial = form.action === "ACCEPT" ? exactTomanToRials(form.amount) : whole === null ? null : whole * 10;
  const selected = usable.find((sms) => sms.event_id === form.smsEventId);
  const credits = usable.filter((sms) => typeof sms.parsed?.amount_rial === "number");
  const noSms = form.action !== "REJECT" && (!usable.length || form.smsEventId === "none");
  const mismatch =
    form.action === "ACCEPT"
      ? typeof selected?.parsed?.amount_rial === "number" && selected.parsed.amount_rial !== enteredRial
      : form.action === "CASH_CREDIT" && enteredRial !== null && credits.some((sms) => sms.parsed?.amount_rial !== enteredRial);
  const needsSms = form.action !== "REJECT" && usable.length > 0;
  const needsReason = mismatch || (needsSms && form.smsEventId === "none");
  const excluded = form.excludedReceipts ?? [];
  const choice = allowed.find((item) => item.action === form.action)!;
  const payloadForm = (): DecisionForm => ({
    ...form,
    smsEventId: form.smsEventId === "none" ? "" : form.smsEventId,
    excludedReceipts: form.action === "REJECT" ? [] : excluded,
  });
  const toggleExcluded = (id: string) =>
    setForm({ ...form, excludedReceipts: excluded.includes(id) ? excluded.filter((item) => item !== id) : [...excluded, id] });

  const open = () => {
    const built = buildDecision(payloadForm(), review.expected_amount_rial);
    if (!built.ok) return setProblem(built.error);
    if (needsSms && !form.smsEventId) return setProblem("پیامک بانکی مرتبط را انتخاب کنید، یا «بدون پیامک» را برگزینید؛ هر پیامک فقط یک‌بار قابل استفاده است.");
    if (needsReason && !form.overrideReason.trim())
      return setProblem(mismatch ? "مبلغ با پیامک بانکی متفاوت است؛ دلیل نادیده‌گرفتن را بنویسید." : "بنویسید چرا پیامک‌های پیوست‌شده مربوط به این واریز نیست و واریز را چگونه در حساب بانکی بررسی کردید.");
    setProblem(null);
    setConfirm(true);
  };
  const submit = async () => {
    const built = buildDecision(payloadForm(), review.expected_amount_rial);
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
  const caution = noSms ? " بدون پیامک بانکی: فقط اگر همین واریز را مستقیم در حساب بانکی دیده‌اید تأیید کنید." : "";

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
          {usable.length ? (
            <Field label="پیامک بانکی مرتبط">
              <select value={form.smsEventId} onChange={(e) => setForm({ ...form, smsEventId: e.target.value })}>
                <option value="">انتخاب کنید</option>
                {usable.map((sms) => (
                  <option key={sms.event_id} value={sms.event_id}>
                    {label(SMS_CATEGORY, sms.parsed?.category)} · {typeof sms.parsed?.amount_rial === "number" ? formatTomanExact(sms.parsed.amount_rial) : "بدون مبلغ"} · {dateTime(sms.device_received_at ?? sms.ingested_at)}
                  </option>
                ))}
                <option value="none">بدون پیامک — واریز را مستقیم در حساب بانکی دیده‌ام</option>
              </select>
            </Field>
          ) : null}
          {noSms ? <Notice tone="warn">پیامک بانکی برای این تصمیم استفاده نمی‌شود؛ رسید به‌تنهایی اثبات پرداخت نیست. فقط اگر همین واریز را مستقیم در حساب بانکی دیده‌اید ادامه دهید.</Notice> : null}
          {needsReason ? (
            <Field label={mismatch ? "دلیل پذیرش با وجود اختلاف با پیامک (لازم)" : "چرا پیامک‌های پیوست‌شده مربوط به این واریز نیست؟ (لازم)"}>
              <input value={form.overrideReason} maxLength={2000} onChange={(e) => setForm({ ...form, overrideReason: e.target.value })} />
            </Field>
          ) : null}
          {reused.length ? (
            <fieldset className="stack">
              <legend>رسید تکراری</legend>
              <Notice tone="warn">فایل این رسید قبلاً برای پرداخت دیگری استفاده شده است. فقط اگر واریز جداگانهٔ همین سفارش را مستقیم در حساب بانکی دیده‌اید، رسید تکراری را کنار بگذارید و دلیل را بنویسید؛ سابقهٔ رسید حذف نمی‌شود.</Notice>
              {reused.map((id) => {
                const index = review.receipt_ids.indexOf(id);
                return (
                  <label key={id} className="row">
                    <input type="checkbox" checked={excluded.includes(id)} onChange={() => toggleExcluded(id)} />
                    <span>کنار گذاشتن رسید ارسال‌شده در {dateTime(review.receipt_times[index])}</span>
                  </label>
                );
              })}
              {excluded.length ? (
                <Field label="دلیل کنار گذاشتن رسید تکراری (لازم، دست‌کم ۱۰ نویسه)">
                  <input value={form.exclusionReason ?? ""} maxLength={2000} onChange={(e) => setForm({ ...form, exclusionReason: e.target.value })} />
                </Field>
              ) : null}
            </fieldset>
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
          summary={summary + caution}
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
                    <dt>علت ثبت‌شده <HelpTip title="سابقهٔ علت" text="هر علت با زمانی که نخستین بار ثبت شد نمایش داده می‌شود و بعداً تغییر نمی‌کند؛ وضعیت فعلی جداگانه در زیر آمده است." /></dt>
                    <dd>
                      {data.reasons.length ? (
                        <ul className="list-plain">
                          {data.reasons.map((reason) => (
                            <li key={reason}>
                              {label(REVIEW_REASONS, reason)}
                              {data.reason_seen_at?.[reason] ? <span className="muted"> · {dateTime(data.reason_seen_at[reason])}</span> : null}
                            </li>
                          ))}
                        </ul>
                      ) : "بررسی دستی"}
                    </dd>
                  </dl>
                </section>
                <section className="card">
                  <h2>وضعیت فعلی</h2>
                  <dl className="facts">
                    {data.attempt_created_at ? (<><dt>ثبت سفارش پرداخت</dt><dd>{dateTime(data.attempt_created_at)}</dd></>) : null}
                    {data.attempt_status ? (<><dt>وضعیت پرداخت</dt><dd>{label(ATTEMPT_STATUS, data.attempt_status)}</dd></>) : null}
                    <dt>گوشی پیامک این کارت</dt>
                    <dd>{data.device_health?.length ? data.device_health.map((health) => label(DEVICE_HEALTH, health)).join("، ") : "گوشی‌ای به این کارت متصل نیست"}</dd>
                  </dl>
                  {data.unlinked_credits ? (
                    <Notice tone="warn">{data.unlinked_credits} پیامک واریز با همین مبلغ روی همین کارت در بازهٔ این پرداخت رسیده که به این بررسی پیوست نشده است؛ پیش از تصمیم، صفحهٔ پیامک‌ها را بررسی کنید.</Notice>
                  ) : null}
                </section>
                <section className="card stack">
                  <h2>
                    پیامک‌های بانکی هم‌مبلغ <HelpTip title="شواهد پیامک" text="فقط واریز واقعی با دقیقاً همین مبلغ روی همین کارت شاهد این پرداخت است. پیامک به‌تنهایی اثبات پرداخت نیست؛ برداشت، خرید، رمز، موجودی و پیامک آزمایشی هرگز قابل استفاده نیستند." />
                  </h2>
                  {data.sms.length === 0 ? <p className="muted">پیامک هم‌مبلغی به این مورد پیوست نشده است.</p> : null}
                  <ul className="list-plain">
                    {data.sms.map((sms) => (
                      <li key={sms.event_id} className="row">
                        <Badge tone={sms.is_test ? "neutral" : sms.parsed?.category === "CREDIT" ? "good" : "bad"}>
                          {sms.is_test ? "آزمایشی" : label(SMS_CATEGORY, sms.parsed?.category)}
                        </Badge>
                        {sms.consumed ? <Badge tone="neutral">استفاده‌شده</Badge> : null}
                        <span>{typeof sms.parsed?.amount_rial === "number" ? formatTomanExact(sms.parsed.amount_rial) : "بدون مبلغ"}</span>
                        {sms.bank_at ? <span className="muted">زمان بانک: {dateTime(sms.bank_at)}</span> : null}
                        <span className="muted">رسیدن: {dateTime(sms.device_received_at ?? sms.ingested_at)}</span>
                        {can("sms.read") ? <Link href={`/sms/${sms.event_id}`}>جزئیات</Link> : null}
                      </li>
                    ))}
                  </ul>
                </section>
                {data.other_credits?.length ? (
                  <section className="card stack">
                    <h2>
                      واریزهای دیگر همین کارت (مبلغ متفاوت) <HelpTip title="فقط برای آگاهی" text="این واریزها مبلغ این سفارش را ندارند، پس شاهد آن نیستند و قابل انتخاب نیستند. اگر یکی از آن‌ها پول همین مشتری است، پس از بررسی حساب بانکی از صفحهٔ «واریزهای بدون سفارش همخوان» به کیف پول نقدی او واریز کنید." />
                    </h2>
                    <Notice tone="warn">فقط‌خواندنی؛ هیچ‌کدام برای تصمیم این سفارش قابل استفاده نیست.</Notice>
                    <ul className="list-plain">
                      {data.other_credits.map((credit) => (
                        <li key={credit.event_id} className="row">
                          <span><Money rial={credit.amount_rial} /></span>
                          {credit.bank_at ? <span className="muted">زمان بانک: {dateTime(credit.bank_at)}</span> : null}
                          <span className="muted">رسیدن: {dateTime(credit.ingested_at)}</span>
                          {credit.consumed ? <Badge tone="neutral">استفاده‌شده</Badge> : null}
                          {credit.linked_by_old_rule ? <Badge tone="warn">پیوست‌شده با قاعدهٔ قدیمی</Badge> : null}
                          {can("sms.read") ? <Link href="/unmatched-credits">واریزهای بدون سفارش</Link> : null}
                        </li>
                      ))}
                    </ul>
                  </section>
                ) : null}
                {data.decision ? (
                  <section className="card">
                    <h2>تصمیم ثبت‌شده</h2>
                    <dl className="facts">
                      <dt>نتیجه</dt><dd>{label(DECISIONS, data.decision)}</dd>
                      <dt>زمان</dt><dd>{dateTime(data.decided_at)}</dd>
                      {data.actual_amount_rial ? (<><dt>مبلغ</dt><dd><Money rial={data.actual_amount_rial} /></dd></>) : null}
                      {data.note ? (<><dt>توضیح</dt><dd>{data.note}</dd></>) : null}
                      <dt>ثبت‌کننده</dt><dd>{data.actor_admin_id ? "ادمین" : "سیستم"}</dd>
                      {data.receipt_exclusions?.map((item) => (
                        <Fragment key={item.receipt_id}>
                          <dt>رسید تکراری کنارگذاشته</dt>
                          <dd>{item.reason} <span className="muted">· {dateTime(item.created_at)}</span></dd>
                        </Fragment>
                      ))}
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
                  <div key={receipt} className="stack">
                    {data.receipt_reused?.includes(receipt) ? <Badge tone="bad">فایل تکراری: قبلاً برای پرداخت دیگری استفاده شده</Badge> : null}
                    {data.receipt_types?.[index] === "late" ? <Badge tone="warn">رسید دیرهنگام</Badge> : null}
                    <ReceiptPreview reviewId={data.id} receiptId={receipt} at={data.receipt_times[index]} />
                  </div>
                ))}
              </section>
            </div>
          </div>
        ) : null}
      </LoadGate>
    </>
  );
}
