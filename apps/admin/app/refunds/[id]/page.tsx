"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";

import { EmptyLine, Region } from "../../../components/console";
import { BackLink, Money, useCan } from "../../../components/finance";
import { useAction, useLoad } from "../../../components/hooks";
import { useUnsavedGuard } from "../../../components/studio";
import { Badge, ConfirmDialog, Field, HelpTip, LoadGate, Notice } from "../../../components/ui";
import { REFUND_CATEGORY, REFUND_EFFECTS, REFUND_REASONS, REFUND_STATES, refundTone } from "../../../lib/finance";
import { actionLabel } from "../../../lib/audit";
import { dateTime, label } from "../../../lib/format";
import { formatBytes, formatDuration, formatTomanExact } from "../../../lib/money";

interface RefundDetail {
  id: string;
  order_id: string;
  user_id: string;
  subscription_id: string | null;
  state: string;
  category: string;
  cash_rial: number;
  promo_rial: number;
  bank_rial: number;
  created_at: string;
  decided_at: string | null;
  rejection_reason: string | null;
  claimed_card_masked: string | null;
  eligibility: {
    eligible?: boolean; reason?: string; evaluated_at?: string; settled_at?: string; time_seconds?: number;
    traffic_limit_bytes?: number; consumed_bytes?: number; subscription_state?: string | null;
  };
  list_price_rial: number;
  discount_rial: number;
  effects: { kind: string; amount_rial: number; journal_entry_id: string | null }[];
  audit: { action: string; created_at: string }[];
  payout: { reference: string | null; note: string | null; created_at: string } | null;
}

function Review({ refund, onDone }: { refund: RefundDetail; onDone: () => void }) {
  const action = useAction();
  const [mode, setMode] = useState<"approve" | "reject" | null>(null);
  const [reason, setReason] = useState("");
  useUnsavedGuard(mode === "reject" && Boolean(reason.trim()));
  const submit = async () => {
    if (mode === "reject" && !reason.trim()) return;
    const result = await action.run("POST", `/api/admin/refunds/${refund.id}/review`, {
      approve: mode === "approve", reason: mode === "reject" ? reason.trim() : null,
    });
    if (result.ok) {
      setMode(null);
      onDone();
    }
  };
  const total = refund.cash_rial + refund.promo_rial + refund.bank_rial;
  return (
    <section className="card stack">
      <h2>بررسی درخواست</h2>
      <div className="row">
        <button type="button" className="btn sm" onClick={() => setMode("approve")}>تأیید بازپرداخت</button>
        <button type="button" className="btn sm risk" onClick={() => setMode("reject")}>رد درخواست</button>
      </div>
      {mode ? (
        <ConfirmDialog
          title={mode === "approve" ? "تأیید بازپرداخت" : "رد درخواست بازپرداخت"}
          summary={
            mode === "approve"
              ? refund.bank_rial
                ? `بخش کیف پول (${formatTomanExact(refund.cash_rial + refund.promo_rial)}) فوراً اصلاح می‌شود و ${formatTomanExact(refund.bank_rial)} در انتظار واریز دستی بانکی قرار می‌گیرد. سرویس مرتبط پس از تأیید غیرفعال می‌ماند.`
                : `مبلغ ${formatTomanExact(total)} به منابع کیف پول بازگردانده می‌شود. این تصمیم قطعی است.`
              : "درخواست رد می‌شود، هیچ اثر مالی ندارد و سرویس از حالت تعلیق خارج می‌شود."
          }
          confirmLabel={mode === "approve" ? "تأیید قطعی" : "رد درخواست"}
          danger={mode === "approve"}
          busy={action.busy}
          error={action.error}
          onConfirm={() => void submit()}
          onCancel={() => { setMode(null); action.clear(); }}
        >
          {mode === "reject" ? (
            <Field label="دلیل رد (برای مشتری نمایش داده می‌شود)">
              <input value={reason} maxLength={1000} onChange={(e) => setReason(e.target.value)} />
            </Field>
          ) : null}
        </ConfirmDialog>
      ) : null}
    </section>
  );
}

function Payout({ refund, onDone }: { refund: RefundDetail; onDone: () => void }) {
  const action = useAction();
  const [open, setOpen] = useState(false);
  const [reference, setReference] = useState("");
  const [note, setNote] = useState("");
  const submit = async () => {
    const result = await action.run("POST", `/api/admin/refunds/${refund.id}/payout-paid`, {
      reference: reference.trim() || null, note: note.trim() || null,
    });
    if (result.ok) {
      setOpen(false);
      onDone();
    }
  };
  return (
    <section className="card stack">
      <h2>واریز بانکی</h2>
      <p>مبلغ <strong><Money rial={refund.bank_rial} /></strong> باید دستی و خارج از سامانه به کارت مبدأ تأییدشده واریز شود.</p>
      <div className="row"><button type="button" className="btn sm" onClick={() => setOpen(true)}>ثبت انجام واریز</button></div>
      {open ? (
        <ConfirmDialog
          title="ثبت واریز بانکی بازپرداخت"
          summary={`تأیید می‌کنید ${formatTomanExact(refund.bank_rial)} به کارت مبدأ واریز شده است. پس از ثبت، پرونده بسته می‌شود و قابل بازگشت نیست.`}
          confirmLabel="ثبت قطعی"
          danger
          busy={action.busy}
          error={action.error}
          onConfirm={() => void submit()}
          onCancel={() => { setOpen(false); action.clear(); }}
        >
          <Field label="شمارهٔ پیگیری (اختیاری)"><input dir="ltr" value={reference} maxLength={200} onChange={(e) => setReference(e.target.value)} /></Field>
          <Field label="یادداشت (اختیاری)"><input value={note} maxLength={1000} onChange={(e) => setNote(e.target.value)} /></Field>
        </ConfirmDialog>
      ) : null}
    </section>
  );
}

function ClaimedCard({ refundId }: { refundId: string }) {
  const action = useAction();
  const [open, setOpen] = useState(false);
  const [card, setCard] = useState<string | null>(null);
  const reveal = async () => {
    const result = await action.run<{ claimed_card: string }>("POST", `/api/admin/refunds/${refundId}/claimed-card`, {});
    if (result.ok) {
      setCard(result.data.claimed_card);
      setOpen(false);
    }
  };
  if (card) return <code dir="ltr">{card}</code>;
  return (
    <>
      <button type="button" className="btn ghost sm" onClick={() => setOpen(true)}>نمایش کامل کارت</button>
      {open ? (
        <ConfirmDialog
          title="نمایش شمارهٔ کامل کارت"
          summary="شمارهٔ کارت مبدأ اعلامی مشتری فقط برای تطبیق دستی نمایش داده می‌شود و مشاهدهٔ آن در سوابق فعالیت‌ها ثبت می‌شود."
          confirmLabel="نمایش"
          busy={action.busy}
          error={action.error}
          onConfirm={() => void reveal()}
          onCancel={() => { setOpen(false); action.clear(); }}
        />
      ) : null}
    </>
  );
}

// G12: the refunded order's original payment receipts, through the private no-store relay
// (/api/refund-receipts/…; the backend requires refunds.read and payment_review.read and that the
// receipt belongs to this refund's order).
function ReceiptImage({ refundId, receiptId, index }: { refundId: string; receiptId: string; index: number }) {
  const [image, setImage] = useState(true);
  const src = `/api/refund-receipts/${refundId}/${receiptId}`;
  return (
    <figure className="receipt-view">
      {/* Private evidence must not pass through the cached next/image optimizer. */}
      {/* eslint-disable-next-line @next/next/no-img-element */}
      {image ? <img src={src} alt={`رسید پرداخت ${index + 1} این سفارش`} onError={() => setImage(false)} /> : <p className="muted">پیش‌نمایش تصویری ندارد (مثلاً PDF).</p>}
      <figcaption>
        <span>رسید <bdi dir="ltr">{index + 1}</bdi></span>
        <a className="btn ghost sm" href={src} target="_blank" rel="noopener noreferrer">باز کردن فایل</a>
      </figcaption>
    </figure>
  );
}

function RefundReceipts({ refundId }: { refundId: string }) {
  const receipts = useLoad<string[]>(`/api/admin/refunds/${refundId}/receipts`);
  if (receipts.status === "forbidden") return null;
  return (
    <Region title="رسیدهای پرداخت این سفارش" help={{ title: "رسیدهای اصلی", text: "رسیدهایی که مشتری هنگام پرداخت همین سفارش فرستاده بود؛ فقط برای بررسی بازپرداخت و بدون ذخیره در مرورگر نمایش داده می‌شوند." }}>
      <LoadGate status={receipts.status === "ready" && !receipts.data ? "loading" : receipts.status} onRetry={receipts.reload}>
        {receipts.data?.length === 0 ? <EmptyLine glyph="dot">برای پرداخت این سفارش رسیدی ثبت نشده است (مثلاً پرداخت از کیف پول یا تأیید با پیامک).</EmptyLine> : null}
        {receipts.data?.length ? (
          <div className="receipt-grid">
            {receipts.data.map((receipt, index) => <ReceiptImage key={receipt} refundId={refundId} receiptId={receipt} index={index} />)}
          </div>
        ) : null}
      </LoadGate>
    </Region>
  );
}

export default function RefundPage() {
  const { id } = useParams<{ id: string }>();
  const can = useCan();
  const { status, data, reload } = useLoad<RefundDetail>(`/api/admin/refunds/${id}`);
  const e = data?.eligibility;
  return (
    <>
      <BackLink href="/refunds">بازگشت به بازپرداخت‌ها</BackLink>
      <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
        {data ? (
          <div className="stack">
            <div className="section-head">
              <h1>بازپرداخت <Money rial={data.cash_rial + data.promo_rial + data.bank_rial} /></h1>
              <Badge tone={refundTone(data.state)}>{label(REFUND_STATES, data.state)}</Badge>
            </div>
            <div className="split">
              <section className="card">
                <dl className="facts">
                  <dt>نوع</dt><dd>{label(REFUND_CATEGORY, data.category)}</dd>
                  <dt>سفارش</dt><dd>{can("orders.read") ? <Link href={`/orders/${data.order_id}`}>مشاهدهٔ سفارش</Link> : "—"}</dd>
                  <dt>مشتری</dt><dd>{can("users.read") ? <Link href={`/customers/${data.user_id}`}>مشاهدهٔ مشتری</Link> : "—"}</dd>
                  {data.subscription_id && can("subscriptions.read") ? (<><dt>سرویس</dt><dd><Link href={`/services/${data.subscription_id}`}>مشاهدهٔ سرویس</Link></dd></>) : null}
                  <dt>قیمت پلن / تخفیف</dt><dd><Money rial={data.list_price_rial} /> / <Money rial={data.discount_rial} /></dd>
                  <dt>از اعتبار هدیه</dt><dd><Money rial={data.promo_rial} /></dd>
                  <dt>از کیف پول نقدی</dt><dd><Money rial={data.cash_rial} /></dd>
                  <dt>از بانک</dt><dd><Money rial={data.bank_rial} /></dd>
                  {data.claimed_card_masked ? (
                    <><dt>کارت مبدأ اعلامی</dt><dd className="row"><span dir="ltr">{data.claimed_card_masked}</span>{can("refunds.review") ? <ClaimedCard refundId={data.id} /> : null}</dd></>
                  ) : null}
                  <dt>ثبت</dt><dd>{dateTime(data.created_at)}</dd>
                  {data.decided_at ? (<><dt>تصمیم</dt><dd>{dateTime(data.decided_at)}</dd></>) : null}
                  {data.rejection_reason ? (<><dt>دلیل رد</dt><dd>{data.rejection_reason}</dd></>) : null}
                </dl>
              </section>
              <section className="card">
                <h2>شرایط هنگام درخواست <HelpTip title="شرایط ثبت‌شده" text="شرایط با سیاست همان زمان ارزیابی و ثبت شده است و با تغییر بعدی سیاست تغییر نمی‌کند." /></h2>
                <dl className="facts">
                  <dt>نتیجه</dt><dd>{e?.eligible ? <Badge tone="good">واجد شرایط</Badge> : <Badge tone="bad">{label(REFUND_REASONS, e?.reason)}</Badge>}</dd>
                  <dt>تسویهٔ سفارش</dt><dd>{dateTime(e?.settled_at)}</dd>
                  <dt>ارزیابی</dt><dd>{dateTime(e?.evaluated_at)}</dd>
                  {typeof e?.time_seconds === "number" ? (<><dt>مهلت سیاست</dt><dd>{formatDuration(e.time_seconds)}</dd></>) : null}
                  {typeof e?.traffic_limit_bytes === "number" ? (<><dt>سقف مصرف سیاست</dt><dd>{formatBytes(e.traffic_limit_bytes)}</dd></>) : null}
                  {typeof e?.consumed_bytes === "number" ? (<><dt>مصرف ثبت‌شده</dt><dd>{formatBytes(e.consumed_bytes)}</dd></>) : null}
                </dl>
              </section>
            </div>
            {can("refunds.read") && can("payment_review.read") ? <RefundReceipts refundId={data.id} /> : null}
            {data.state === "PENDING_REVIEW" && can("refunds.review") ? <Review refund={data} onDone={reload} /> : null}
            {data.state === "BANK_PAYOUT_PENDING" && can("refunds.payout") ? <Payout refund={data} onDone={reload} /> : null}
            {data.payout ? (
              <section className="card">
                <h2>واریز انجام‌شده</h2>
                <dl className="facts">
                  <dt>زمان</dt><dd>{dateTime(data.payout.created_at)}</dd>
                  <dt>پیگیری</dt><dd dir="ltr">{data.payout.reference ?? "—"}</dd>
                  <dt>یادداشت</dt><dd>{data.payout.note ?? "—"}</dd>
                </dl>
              </section>
            ) : null}
            {data.effects.length ? (
              <section className="card list">
                <h2>اثرهای مالی ثبت‌شده</h2>
                <ul className="list-plain">
                  {data.effects.map((effect, index) => (
                    <li key={index} className="row">
                      <strong>{label(REFUND_EFFECTS, effect.kind)}</strong>
                      <Money rial={effect.amount_rial} />
                      {effect.journal_entry_id && can("wallet_admin.read") ? <Link href={`/finance/journal/${effect.journal_entry_id}`}>سند</Link> : null}
                    </li>
                  ))}
                </ul>
              </section>
            ) : null}
            <section className="card list">
              <h2>سابقه</h2>
              {data.audit.length === 0 ? <p className="muted">سابقه‌ای ثبت نشده است.</p> : null}
              <ul className="list-plain">
                {data.audit.map((entry, index) => (
                  <li key={index} className="row"><span>{actionLabel(entry.action)}</span><span className="muted">{dateTime(entry.created_at)}</span></li>
                ))}
              </ul>
              {data.state === "PENDING_REVIEW" && !can("refunds.review") ? <Notice tone="warn">برای تصمیم دربارهٔ این درخواست دسترسی ندارید.</Notice> : null}
            </section>
          </div>
        ) : null}
      </LoadGate>
    </>
  );
}
