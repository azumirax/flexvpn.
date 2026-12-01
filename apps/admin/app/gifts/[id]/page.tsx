"use client";

import Link from "next/link";
import { useParams } from "next/navigation";

import { Facts, Masthead, Pill, Region } from "../../../components/console";
import { Money, useCan } from "../../../components/finance";
import { useLoad } from "../../../components/hooks";
import { LoadGate } from "../../../components/ui";
import { ORDER_KIND, ORDER_STATUS, REFUND_STATES } from "../../../lib/finance";
import { dateTime, label, telegramLabel } from "../../../lib/format";
import { GIFT_FULFILLMENT, giftTone, type GiftRow } from "../../../lib/gifts";
import { formatBytes } from "../../../lib/money";

// G13: one gift (GET gifts/{order_id}) with links to the order, both customers and the service.
export default function GiftDetail() {
  const { id } = useParams<{ id: string }>();
  const can = useCan();
  const { status, data, reload } = useLoad<GiftRow>(`/api/admin/gifts/${id}`);
  return (
    <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
      {data ? (
        <div className="stack">
          <Masthead
            title={<>هدیهٔ <Money rial={data.amount_rial} /></>}
            meta={
              <>
                <Pill tone={giftTone(data.fulfillment_status)}>{label(GIFT_FULFILLMENT, data.fulfillment_status)}</Pill>
                <Pill>{label(ORDER_STATUS, data.payment_status)}</Pill>
                {data.refund_status ? <Pill tone="warn">{label(REFUND_STATES, data.refund_status)}</Pill> : null}
              </>
            }
          />
          <Region title="جزئیات هدیه">
            <Facts
              columns={3}
              items={[
                ["نوع", label(ORDER_KIND, data.kind)],
                ["حجم و مدت", <><bdi dir="ltr">{formatBytes(data.traffic_bytes)}</bdi> · <bdi dir="ltr">{data.duration_days}</bdi> روز</>],
                ["تأیید هدیه", dateTime(data.confirmed_at)],
                ["گیرنده (تلگرام)", <bdi key="r" dir="ltr">{telegramLabel(data.recipient.username, data.recipient.telegram_id)}</bdi>],
                ["وضعیت پرداخت", label(ORDER_STATUS, data.payment_status)],
                ["بازپرداخت", data.refund_status ? label(REFUND_STATES, data.refund_status) : "ندارد"],
              ]}
            />
          </Region>
          <Region title="پیوندها">
            <div className="form-actions">
              {can("orders.read") ? <Link className="btn ghost sm" href={`/orders/${data.order_id}`}>سفارش</Link> : null}
              {can("users.read") ? <Link className="btn ghost sm" href={`/customers/${data.purchaser_user_id}`}>خریدار</Link> : null}
              {can("users.read") ? <Link className="btn ghost sm" href={`/customers/${data.beneficiary_user_id}`}>گیرنده</Link> : null}
              {data.subscription_id && can("subscriptions.read") ? <Link className="btn ghost sm" href={`/services/${data.subscription_id}`}>سرویس تحویل‌شده</Link> : null}
              {can("users.read") ? <Link className="btn quiet sm" href={`/orders?purchaser=${data.purchaser_user_id}#gifts`}>هدیه‌های دیگر این خریدار</Link> : null}
            </div>
          </Region>
        </div>
      ) : null}
    </LoadGate>
  );
}
