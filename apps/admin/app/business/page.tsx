"use client";

import Link from "next/link";
import { useState } from "react";

import { useLoad } from "../../components/hooks";
import { useAdmin } from "../../components/session";
import { LoadGate, Notice, PageHeader, Pager, StateCard, StatusChip } from "../../components/ui";
import {
  bars, change, seriesLabel, TOP_PERIODS, toman,
  type Dashboard, type Period, type Series, type TopCustomers,
} from "../../lib/b3";
import { dateTime, telegramLabel } from "../../lib/format";
import { routeFor } from "../../lib/routes";

const fa = (value: number) => value.toLocaleString("fa-IR");

function Kpi({ label, value, hint, delta }: { label: string; value: string; hint?: string; delta?: ReturnType<typeof change> }) {
  return (
    <div className="kpi">
      <span>{label}</span>
      <strong className="money">{value}</strong>
      {delta ? <small className={delta.tone}>{delta.text} نسبت به دورهٔ مقایسه</small> : hint ? <small>{hint}</small> : null}
    </div>
  );
}

function PeriodBreakdown({ title, period, compare, compareLabel }: { title: string; period: Period; compare: Period; compareLabel: string }) {
  const sales = period.sales;
  return (
    <section className="card stack">
      <div className="section-head">
        <h2>{title}</h2>
        <span className="stamp">مقایسه با {compareLabel}</span>
      </div>
      <div className="kpi-grid">
        <Kpi label="فروش تسویه‌شده (تعداد)" value={fa(sales.count)} delta={change(sales.count, compare.sales.count)} />
        <Kpi label="مبلغ خالص سرویس" value={toman(sales.net_service_rial)} delta={change(sales.net_service_rial, compare.sales.net_service_rial)} />
        <Kpi label="خرید / تمدید" value={`${fa(sales.purchases)} / ${fa(sales.renewals)}`} hint={sales.gifts ? `${fa(sales.gifts)} مورد هدیه (به نام خریدار)` : "بدون خرید هدیه"} />
        <Kpi label="تخفیف داده‌شده" value={toman(sales.discount_rial)} hint={`قیمت فهرست: ${toman(sales.gross_list_rial)}`} />
      </div>
      <dl className="facts stacked">
        <dt>سهم کیف پول نقدی</dt><dd><span className="money">{toman(sales.wallet_cash_rial)}</span></dd>
        <dt>سهم اعتبار هدیه</dt><dd><span className="money">{toman(sales.promotional_rial)}</span></dd>
        <dt>سهم پرداخت بانکی</dt><dd><span className="money">{toman(sales.bank_rial)}</span></dd>
        <dt>افزایش یکتای پرداخت (جدا از فروش)</dt><dd><span className="money">{toman(sales.uplift_rial)}</span></dd>
        <dt>بازپرداخت تأییدشده</dt>
        <dd>
          {fa(period.refunds.count)} مورد · نقدی <span className="money">{toman(period.refunds.cash_rial)}</span> · هدیه{" "}
          <span className="money">{toman(period.refunds.promotional_rial)}</span> · بانکی <span className="money">{toman(period.refunds.bank_rial)}</span>
        </dd>
        <dt>پورسانت معرفی</dt><dd>{fa(period.commissions.count)} مورد · <span className="money">{toman(period.commissions.amount_rial)}</span></dd>
      </dl>
      {sales.unattributed_rial ? <Notice tone="warn">{toman(sales.unattributed_rial)} از فروش این دوره تفکیک منبع پرداخت ثبت‌شده ندارد.</Notice> : null}
    </section>
  );
}

function SalesChart() {
  const [granularity, setGranularity] = useState<"day" | "month">("day");
  const length = granularity === "day" ? 30 : 12;
  const load = useLoad<Series>(`/api/admin/business/sales-series?granularity=${granularity}&length=${length}`);
  const points = load.data?.granularity === granularity ? load.data.points : [];
  const heights = bars(points.map((p) => p.net_service_rial), 120);
  const width = Math.max(points.length, 1) * 16;
  const total = points.reduce((sum, p) => sum + p.net_service_rial, 0);
  return (
    <section className="card stack">
      <div className="section-head">
        <h2>روند فروش خالص</h2>
        <div className="tabs" role="tablist" aria-label="بازهٔ نمودار">
          <button type="button" role="tab" aria-selected={granularity === "day"} onClick={() => setGranularity("day")}>۳۰ روز</button>
          <button type="button" role="tab" aria-selected={granularity === "month"} onClick={() => setGranularity("month")}>۱۲ ماه شمسی</button>
        </div>
      </div>
      <LoadGate status={load.status === "ready" && !points.length ? "loading" : load.status} onRetry={load.reload}>
        {total === 0 ? (
          <StateCard title="فروشی در این بازه ثبت نشده" text="نمودار فقط فروش‌های تسویه‌شده را نشان می‌دهد." />
        ) : (
          <>
            <svg className="chart" viewBox={`0 0 ${width} 140`} role="img" aria-label="نمودار ستونی فروش خالص" preserveAspectRatio="none">
              <line x1="0" y1="130" x2={width} y2="130" />
              {points.map((point, index) => (
                <rect
                  key={point.key}
                  className="bar"
                  tabIndex={0}
                  x={width - (index + 1) * 16 + 3}
                  y={130 - heights[index]}
                  width={10}
                  height={heights[index]}
                  rx={2}
                >
                  <title>{`${seriesLabel(point, granularity)}: ${toman(point.net_service_rial)} · ${fa(point.count)} فروش`}</title>
                </rect>
              ))}
            </svg>
            <p className="muted">
              جمع بازه: <span className="money">{toman(total)}</span> · روزها و ماه‌ها به وقت تهران · راست‌ترین ستون قدیمی‌ترین دوره است. روی ستون‌ها نگه دارید تا مقدار دقیق را ببینید.
            </p>
          </>
        )}
      </LoadGate>
    </section>
  );
}

function TopSpenders() {
  const [period, setPeriod] = useState<"all" | "month" | "30d">("all");
  const [page, setPage] = useState(1);
  const load = useLoad<TopCustomers>(`/api/admin/business/top-customers?period=${period}&page=${page}&page_size=10`);
  return (
    <section className="card stack">
      <div className="section-head">
        <h2>پرخریدترین مشتریان</h2>
        <select aria-label="بازهٔ رتبه‌بندی" value={period} onChange={(e) => { setPeriod(e.target.value as typeof period); setPage(1); }}>
          {TOP_PERIODS.map((item) => <option key={item.key} value={item.key}>{item.label}</option>)}
        </select>
      </div>
      <LoadGate status={load.status === "ready" && !load.data ? "loading" : load.status} onRetry={load.reload}>
        {load.data && load.data.items.length === 0 ? (
          <StateCard title="هنوز خریدی ثبت نشده" text="رتبه‌بندی بر اساس خرید خالص خریدار پس از کسر بازپرداخت‌های تأییدشده است." />
        ) : load.data ? (
          <>
            <div className="table-scroll">
              <table className="data-table">
                <thead><tr><th>رتبه</th><th>مشتری</th><th>خرید خالص</th><th>تعداد</th><th>بازپرداخت</th><th>آخرین خرید</th></tr></thead>
                <tbody>
                  {load.data.items.map((item) => (
                    <tr key={item.user_id}>
                      <td className="num">{fa(item.rank)}</td>
                      <td>
                        {load.data?.can_open_profile ? (
                          <Link href={`/customers/${item.user_id}`}>{telegramLabel(item.username, item.telegram_id)}</Link>
                        ) : telegramLabel(item.username, item.telegram_id)}
                      </td>
                      <td className="num money">{toman(item.net_spend_rial)}</td>
                      <td className="num">{fa(item.orders)}</td>
                      <td className="num money">{item.refunded_rial ? toman(item.refunded_rial) : "—"}</td>
                      <td>{dateTime(item.last_settled_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pager page={load.data.page} total={load.data.total} pageSize={load.data.page_size} busy={load.status === "loading"} onPage={setPage} />
          </>
        ) : null}
      </LoadGate>
    </section>
  );
}

export default function BusinessDashboard() {
  const { profile } = useAdmin();
  const load = useLoad<Dashboard>("/api/admin/business/dashboard");
  const data = load.data;
  return (
    <>
      <PageHeader
        title="داشبورد کسب‌وکار"
        help={routeFor("/business")?.help}
        subtitle="فقط فروش‌های تسویه‌شده با مبلغ ثبت‌شده در خود سفارش. صف‌های پرداخت و سرویس‌های رو به اتمام در «مرکز عملیات» هستند."
        actions={<button type="button" className="button ghost" onClick={load.reload} disabled={load.status === "loading"}>به‌روزرسانی</button>}
      />
      <LoadGate status={load.status === "ready" && !data ? "loading" : load.status} onRetry={load.reload}>
        {data ? (
          <div className="stack">
            <section className="card stack">
              <div className="section-head">
                <h2>مشتریان</h2>
                <span className="stamp">به‌روز: {dateTime(data.generated_at)} · آخرین تسویه: {dateTime(data.latest_settlement_at)}</span>
              </div>
              <div className="kpi-grid">
                <Kpi label="مشتری با سرویس فعال" value={fa(data.customers.with_active_service)} hint="سرویس فعال، منقضی‌نشده و بدون تعلیق بازپرداخت" />
                <Kpi label="در انتظار اولین اتصال" value={fa(data.customers.awaiting_first_connection)} hint="خریده‌اند ولی هنوز وصل نشده‌اند" />
                <Kpi label="خریدار" value={fa(data.customers.buyers)} hint="حداقل یک خرید تسویه‌شده" />
                <Kpi label="کاربر ثبت‌شده" value={fa(data.customers.registered)} hint="وضعیت آنلاین قابل‌اثبات نیست و نمایش داده نمی‌شود" />
              </div>
            </section>
            <PeriodBreakdown title="امروز (به وقت تهران)" period={data.today} compare={data.yesterday} compareLabel="کل دیروز" />
            <PeriodBreakdown title={`ماه جاری ${data.month.label.replace(/\d/g, (d) => "۰۱۲۳۴۵۶۷۸۹"[Number(d)])}`} period={data.month} compare={data.previous_month_same_span} compareLabel="همین تعداد روز از ماه قبل" />
            <section className="card stack">
              <div className="section-head">
                <h2>سود خالص</h2>
                <StatusChip tone="warn">در انتظار تصمیم مالک</StatusChip>
              </div>
              <p>
                سود خالص نمایش داده نمی‌شود چون روش رسمی محاسبه هنوز تأیید نشده است: هزینهٔ هر گیگ بر اساس حجم فروخته‌شده یا مصرف‌شده،
                حجم انتقالی تمدید، تقسیم درآمد در طول مدت سرویس، اثر بازپرداخت و مالیات. مبالغ بالا «فروش» هستند، نه «سود».
              </p>
            </section>
            <SalesChart />
            <TopSpenders />
            {profile.permissions.includes("reports.export") || profile.is_owner ? (
              <p className="muted">برای جزئیات و خروجی Excel/CSV به <Link href="/reports">گزارش‌ها و خروجی‌ها</Link> بروید.</p>
            ) : null}
          </div>
        ) : null}
      </LoadGate>
    </>
  );
}
