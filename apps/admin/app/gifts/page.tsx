"use client";

import { useEffect, useState } from "react";

import { EmptyLine, Fig, Ledger, Masthead, Pill, Row } from "../../components/console";
import { Money, useCan } from "../../components/finance";
import { useAdmin } from "../../components/session";
import { useLoad } from "../../components/hooks";
import { Icon } from "../../components/icons";
import { Field, LoadGate, Notice } from "../../components/ui";
import { ORDER_KIND, REFUND_STATES } from "../../lib/finance";
import { dateTime, label, telegramLabel } from "../../lib/format";
import { EMPTY_GIFT_FILTERS, GIFT_FULFILLMENT, GIFT_PAGE_SIZE, giftFiltersFrom, giftsPath, giftTone, type GiftFilters, type GiftRow } from "../../lib/gifts";
import { routeFor } from "../../lib/routes";
import { telegramIdValue } from "../../lib/customers";

interface CustomerHit { user_id: string; telegram_id: number; username: string | null }

// Resolve a Telegram ID to the customer's user id through the existing customer search.
function CustomerFilter({ title, value, onChange }: { title: string; value: string; onChange: (userId: string) => void }) {
  const { api } = useAdmin();
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const shown = useLoad<CustomerHit>(value ? `/api/admin/customers/${value}` : null);
  const lookup = async () => {
    const id = telegramIdValue(text);
    if (id === null) return setProblem("شناسهٔ عددی تلگرام را درست وارد کنید.");
    setBusy(true);
    setProblem(null);
    const result = await api<{ items: CustomerHit[] }>(`/api/admin/customers?page=1&page_size=25&telegram_id=${id}`);
    setBusy(false);
    const hit = result.ok ? result.data.items[0] : undefined;
    if (!hit) return setProblem("کاربری با این شناسه پیدا نشد.");
    setText("");
    onChange(hit.user_id);
  };
  return (
    <div className="stack tight">
      {value ? (
        <div className="row">
          <Pill tone="info">{title}: {shown.data ? <bdi dir="ltr">{telegramLabel(shown.data.username, shown.data.telegram_id)}</bdi> : "کاربر انتخاب‌شده"}</Pill>
          <button type="button" className="btn quiet sm" onClick={() => onChange("")}>برداشتن فیلتر {title}</button>
        </div>
      ) : (
        <form className="row" onSubmit={(event) => { event.preventDefault(); void lookup(); }}>
          <Field label={`شناسهٔ تلگرام ${title}`}>
            <input dir="ltr" inputMode="numeric" autoComplete="off" value={text} onChange={(event) => setText(event.target.value)} />
          </Field>
          <button type="submit" className="btn ghost sm" disabled={busy || !text.trim()}>فیلتر {title}</button>
        </form>
      )}
      {problem ? <Notice tone="warn">{problem}</Notice> : null}
    </div>
  );
}

export default function Gifts() {
  const can = useCan();
  const [filters, setFilters] = useState<GiftFilters>(EMPTY_GIFT_FILTERS);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- deep link from the customer page
    setFilters(giftFiltersFrom(new URLSearchParams(window.location.search)));
  }, []);
  const { status, data, reload } = useLoad<GiftRow[]>(giftsPath(filters));
  const help = routeFor("/gifts")?.help;
  const more = (data?.length ?? 0) === GIFT_PAGE_SIZE;
  return (
    <>
      <Masthead title="سفارش‌های هدیه" help={help} lede="هدیه‌هایی که کاربران برای دیگران خریده‌اند، با خریدار، گیرنده و وضعیت پرداخت، تحویل و بازپرداخت." />
      <div className="filters">
        <div className="field-grid">
          <CustomerFilter title="خریدار" value={filters.purchaser} onChange={(purchaser) => setFilters({ ...filters, purchaser, page: 1 })} />
          <CustomerFilter title="گیرنده" value={filters.beneficiary} onChange={(beneficiary) => setFilters({ ...filters, beneficiary, page: 1 })} />
        </div>
      </div>
      <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
        {data && data.length === 0 ? (
          <EmptyLine glyph="dot">{filters.purchaser || filters.beneficiary ? "با این فیلتر هدیه‌ای پیدا نشد." : "هنوز هدیه‌ای ثبت نشده است."}</EmptyLine>
        ) : data ? (
          <>
            <Ledger label="سفارش‌های هدیه" busy={status === "loading"}>
              {data.map((gift) => (
                <Row
                  key={gift.order_id}
                  href={`/gifts/${gift.order_id}`}
                  tone={giftTone(gift.fulfillment_status) === "warn" || giftTone(gift.fulfillment_status) === "bad" ? "attention" : undefined}
                  lead={<Icon name="orders" size={18} />}
                  title={<Money rial={gift.amount_rial} />}
                  sub={<>{label(ORDER_KIND, gift.kind)} · گیرنده <bdi dir="ltr">{telegramLabel(gift.recipient.username, gift.recipient.telegram_id)}</bdi> · {dateTime(gift.confirmed_at)}</>}
                  status={
                    <>
                      <Pill tone={giftTone(gift.fulfillment_status)}>{label(GIFT_FULFILLMENT, gift.fulfillment_status)}</Pill>
                      {gift.refund_status ? <Pill tone="warn">{label(REFUND_STATES, gift.refund_status)}</Pill> : null}
                    </>
                  }
                />
              ))}
            </Ledger>
            <div className="pager">
              <button type="button" className="btn ghost sm" disabled={filters.page <= 1 || status === "loading"} onClick={() => setFilters({ ...filters, page: filters.page - 1 })}>قبلی</button>
              <span>صفحهٔ <Fig>{filters.page}</Fig></span>
              <button type="button" className="btn ghost sm" disabled={!more || status === "loading"} onClick={() => setFilters({ ...filters, page: filters.page + 1 })}>بعدی</button>
            </div>
          </>
        ) : null}
      </LoadGate>
      {!can("users.read") ? <p className="muted">برای فیلتر با شناسهٔ تلگرام، دسترسی مشاهدهٔ کاربران لازم است.</p> : null}
    </>
  );
}
