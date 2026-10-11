"use client";

import Link from "next/link";
import { useState } from "react";

import { useLoad } from "../../components/hooks";
import { useAdmin } from "../../components/session";
import { LoadGate, Notice, PageHeader, Pager, StateCard, StatusChip } from "../../components/ui";
import {
  change, seriesLabel, signedBars, TOP_PERIODS, toman,
  type Dashboard, type Period, type Series, type SeriesPoint, type TopCustomers,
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
        <dt>سهم کیف پول نقدی</dt>
        <dd><span className="money">{toman(sales.wallet_cash_rial)}</span> (اثبات‌شده از واریز بانکی: <span className="money">{toman(sales.wallet_cash_real_money_rial)}</span>)</dd>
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
  const [metric, setMetric] = useState<"sales" | "profit">("sales");
  const length = granularity === "day" ? 30 : 12;
  const load = useLoad<Series>(`/api/admin/business/sales-series?granularity=${granularity}&length=${length}`);
  const points = load.data?.granularity === granularity ? load.data.points : [];
  const value = (p: SeriesPoint) => (metric === "sales" ? p.net_service_rial : p.net_profit_rial);
  const geometry = signedBars(points.map(value), 120);
  const width = Math.max(points.length, 1) * 16;
  const total = points.reduce((sum, p) => sum + value(p), 0);
  const empty = points.every((p) => p.count === 0 && p.net_profit_rial === 0);
  return (
    <section className="card stack">
      <div className="section-head">
        <h2>{metric === "sales" ? "روند فروش خالص" : "روند سود خالص"}</h2>
        <div className="row">
          <div className="tabs" role="tablist" aria-label="شاخص نمودار">
            <button type="button" role="tab" aria-selected={metric === "sales"} onClick={() => setMetric("sales")}>فروش</button>
            <button type="button" role="tab" aria-selected={metric === "profit"} onClick={() => setMetric("profit")}>سود</button>
          </div>
          <div className="tabs" role="tablist" aria-label="بازهٔ نمودار">
            <button type="button" role="tab" aria-selected={granularity === "day"} onClick={() => setGranularity("day")}>۳۰ روز</button>
            <button type="button" role="tab" aria-selected={granularity === "month"} onClick={() => setGranularity("month")}>۱۲ ماه شمسی</button>
          </div>
        </div>
      </div>
      <LoadGate status={load.status === "ready" && !points.length ? "loading" : load.status} onRetry={load.reload}>
        {empty ? (
          <StateCard title="فروشی در این بازه ثبت نشده" text="نمودار فقط رکوردهای تسویه‌شده و قطعی را نشان می‌دهد." />
        ) : (
          <>
            <svg className="chart" viewBox={`0 0 ${width} 130`} role="img" aria-label={metric === "sales" ? "نمودار ستونی فروش خالص" : "نمودار ستونی سود خالص"} preserveAspectRatio="none">
              <line x1="0" y1={geometry.baseline} x2={width} y2={geometry.baseline} />
              {points.map((point, index) => (
                <rect
                  key={point.key}
                  className={geometry.bars[index].negative ? "bar negative" : "bar"}
                  tabIndex={0}
                  x={width - (index + 1) * 16 + 3}
                  y={geometry.bars[index].y}
                  width={10}
                  height={geometry.bars[index].h}
                  rx={2}
                >
                  <title>{`${seriesLabel(point, granularity)}: فروش ${toman(point.net_service_rial)} · سود ${toman(point.net_profit_rial)} · ${fa(point.count)} فروش`}</title>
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

function ProfitStatement({ title, period, compare, compareLabel }: { title: string; period: Period; compare: Period; compareLabel: string }) {
  const p = period.profit;
  const line = (label: string, rial: number, sign: "+" | "−" | "=" = "−") => (
    <>
      <dt>{label}</dt>
      <dd><span className="money">{sign === "=" ? "" : `${sign} `}{toman(rial)}</span></dd>
    </>
  );
  return (
    <section className="card stack">
      <div className="section-head">
        <h2>{title}</h2>
        <span className="stamp">مقایسه با {compareLabel}</span>
      </div>
      <div className="kpi-grid">
        <Kpi label="سود خالص" value={toman(p.net_profit_rial)} delta={compare.profit.net_profit_rial > 0 ? change(p.net_profit_rial, compare.profit.net_profit_rial) : null} hint={p.net_profit_rial < 0 ? "زیان در این دوره" : undefined} />
        <Kpi label="درآمد خالص" value={toman(p.net_revenue_rial)} hint="فروش پس از تخفیف منهای بازپرداخت" />
        <Kpi label="هزینهٔ حجم فروخته‌شده" value={toman(p.net_cogs_rial)} hint="فقط حجم تازه؛ حجم منتقل‌شده دوباره حساب نمی‌شود" />
        <Kpi label="پورسانت و اعتبار هدیه" value={toman(p.net_commission_rial + p.credit_expense_rial)} />
      </div>
      <dl className="facts stacked">
        {line("درآمد شناسایی‌شده (زمان تسویه، پس از تخفیف)", p.recognized_revenue_rial, "+")}
        {line("بازپرداخت تأییدشده در این دوره", p.refunds_rial)}
        {line("هزینهٔ حجم تازهٔ فروخته‌شده (نسخهٔ ثبت‌شده)", p.cogs_rial)}
        {line("برگشت هزینهٔ سرویس‌های هرگز تحویل‌نشده", p.cogs_reversed_rial, "+")}
        {line("پورسانت معرفی", p.commission_rial)}
        {line("پورسانت برگشتی در بازپرداخت", p.commission_recovered_rial, "+")}
        {line("هزینهٔ اعتبار هدیه/دستی (خالص اعطا و انقضا)", p.credit_expense_rial)}
        <dt><strong>سود خالص</strong></dt>
        <dd><strong className="money">{toman(p.net_profit_rial)}</strong></dd>
      </dl>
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
        subtitle="فروش و سود از رکوردهای قطعی و تغییرناپذیر سفارش، تسویه، بازپرداخت و دفتر کل. صف‌های پرداخت و سرویس‌های رو به اتمام در «مرکز عملیات» هستند."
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
            <ProfitStatement title="سود و زیان امروز" period={data.today} compare={data.yesterday} compareLabel="کل دیروز" />
            <ProfitStatement title="سود و زیان ماه جاری" period={data.month} compare={data.previous_month_same_span} compareLabel="همین تعداد روز از ماه قبل" />
            <section className="card stack">
              <div className="section-head">
                <h2>روش محاسبهٔ سود</h2>
                <StatusChip tone="good">مصوب مالک</StatusChip>
              </div>
              <p className="muted">
                درآمد در زمان تسویه و پس از تخفیف شناسایی می‌شود؛ هزینه فقط برای حجم تازهٔ خریداری‌شده و با هزینهٔ هر گیگِ ثبت‌شده در همان سفارش
                (گرد به نزدیک‌ترین ریال)؛ بازپرداخت، پورسانت برگشتی و هزینهٔ سرویس هرگز تحویل‌نشده در دورهٔ تأیید بازپرداخت؛ اعتبار هدیه هنگام اعطا هزینه
                و هنگام انقضا برگشت می‌خورد. افزایش یکتای پرداخت جزو درآمد نیست. مالیات بر ارزش افزوده کسر نمی‌شود (فرض فعلی گزارش، نه ادعای معافیت).
              </p>
              <dl className="facts stacked">
                <dt>مانده اعتبار هدیهٔ کاربران (بدهی؛ هنگام اعطا هزینه شده)</dt>
                <dd><span className="money">{toman(data.profit.promotional_liability_rial)}</span></dd>
              </dl>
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
