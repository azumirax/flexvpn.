"use client";

import Link from "next/link";
import { useState } from "react";

import { useLoad } from "../../components/hooks";
import { Badge, HelpTip, LoadGate, Pager, StateCard } from "../../components/ui";

interface Row {
  product_id: string;
  plan_name: string;
  category_name: string;
  product_state: string;
  limited: boolean;
  count_renewals: boolean;
  available: number;
  reserved: number;
  consumed: number;
}
interface Page { items: Row[]; page: number; page_size: number; total: number }

export default function Inventory() {
  const [page, setPage] = useState(1);
  const { status, data, reload } = useLoad<Page>(`/api/admin/inventory?page=${page}&page_size=25`);
  return (
    <>
      <h1>
        موجودی پلن‌ها{" "}
        <HelpTip title="موجودی" text="موجودی محدود با هر خرید جدید یک واحد کم می‌شود. «نامحدود» یعنی شمارش موجودی انجام نمی‌شود. وضعیت فروش پلن جداگانه در بخش پلن‌ها تنظیم می‌شود." />
      </h1>
      <LoadGate status={status === "ready" && !data ? "loading" : status} onRetry={reload}>
        {data && data.items.length === 0 ? (
          <StateCard title="پلنی وجود ندارد" text="ابتدا در بخش پلن‌ها یک پلن بسازید." />
        ) : data ? (
          <section className="card list" aria-busy={status === "loading"}>
            <ul>
              {data.items.map((row) => (
                <li key={row.product_id} className="row-item">
                  <Link className="item-link" href={`/inventory/${row.product_id}`}>
                    <strong>{row.plan_name}</strong>
                    <span className="muted">{row.category_name}</span>
                  </Link>
                  <span>
                    {row.limited ? (
                      <Badge tone={row.available === 0 ? "bad" : "good"}>{row.available === 0 ? "تمام شده" : `موجود: ${row.available.toLocaleString("fa-IR-u-nu-latn")}`}</Badge>
                    ) : (
                      <Badge>نامحدود</Badge>
                    )}
                  </span>
                  <span className="muted">رزرو {row.reserved.toLocaleString("fa-IR-u-nu-latn")} · مصرف‌شده {row.consumed.toLocaleString("fa-IR-u-nu-latn")}</span>
                  <span className="muted">{row.limited && row.count_renewals ? "تمدید هم می‌شمارد" : ""}</span>
                </li>
              ))}
            </ul>
            <Pager page={data.page} total={data.total} pageSize={data.page_size} busy={status === "loading"} onPage={setPage} />
          </section>
        ) : null}
      </LoadGate>
    </>
  );
}
