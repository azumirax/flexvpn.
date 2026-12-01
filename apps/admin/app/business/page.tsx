"use client";

import Link from "next/link";
import { useState } from "react";

import { useAction, useLoad } from "../../components/hooks";
import { useAdmin } from "../../components/session";
import { Field, LoadGate, Notice, PageHeader, Pager, StateCard, StatusChip } from "../../components/ui";
import {
  buildExpenses, change, EXPENSE_FIELDS, expenseForm, missingText, profitComplete, REPORT_KINDS, seriesLabel, signedBars, TOP_PERIODS, toman,
  type Dashboard, type ExpenseForm, type ExpensesView, type Period, type ReportKind, type ReportSettingsView, type Series, type SeriesPoint, type TopCustomers,
} from "../../lib/b3";
import { dateTime, ratio, telegramLabel } from "../../lib/format";
import { routeFor } from "../../lib/routes";

const fa = (value: number) => value.toLocaleString("fa-IR-u-nu-latn");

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
        <Kpi label="تعداد فروش پرداخت‌شده" value={fa(sales.count)} delta={change(sales.count, compare.sales.count)} />
        <Kpi label="فروش پس از تخفیف" value={toman(sales.net_service_rial)} delta={change(sales.net_service_rial, compare.sales.net_service_rial)} />
        <Kpi label="خرید جدید / تمدید" value={ratio(sales.purchases, sales.renewals)} hint={sales.gifts ? `${fa(sales.gifts)} خرید هدیه (به نام خریدار)` : "بدون خرید هدیه"} />
        <Kpi label="تخفیف داده‌شده" value={toman(sales.discount_rial)} hint={`قیمت پیش از تخفیف: ${toman(sales.gross_list_rial)}`} />
      </div>
      <dl className="facts stacked">
        <dt>پرداخت‌شده از موجودی نقدی کیف پول</dt>
        <dd><span className="money">{toman(sales.wallet_cash_rial)}</span> (که ثابت شده از واریز بانکی آمده: <span className="money">{toman(sales.wallet_cash_real_money_rial)}</span>)</dd>
        <dt>پرداخت‌شده از اعتبار هدیه</dt><dd><span className="money">{toman(sales.promotional_rial)}</span></dd>
        <dt>پرداخت‌شده با کارت‌به‌کارت</dt><dd><span className="money">{toman(sales.bank_rial)}</span></dd>
        <dt>مبلغ اضافهٔ یکتاسازی واریز (جزو فروش نیست)</dt><dd><span className="money">{toman(sales.uplift_rial)}</span></dd>
        <dt>بازپرداخت تأییدشده</dt>
        <dd>
          {fa(period.refunds.count)} مورد · نقدی <span className="money">{toman(period.refunds.cash_rial)}</span> · هدیه{" "}
          <span className="money">{toman(period.refunds.promotional_rial)}</span> · بانکی <span className="money">{toman(period.refunds.bank_rial)}</span>
        </dd>
        <dt>پورسانت معرفی</dt><dd>{fa(period.commissions.count)} مورد · <span className="money">{toman(period.commissions.amount_rial)}</span></dd>
      </dl>
      {sales.unattributed_rial ? <Notice tone="warn">برای {toman(sales.unattributed_rial)} از فروش این دوره مشخص نیست از کیف پول، اعتبار هدیه یا کارت‌به‌کارت پرداخت شده است.</Notice> : null}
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
  const incomplete = metric === "profit" && points.some((p) => !p.expenses_complete || p.zero_cost_orders > 0);
  return (
    <section className="card stack">
      <div className="section-head">
        <h2>{metric === "sales" ? "روند فروش پس از تخفیف" : "روند سود براساس هزینه‌های ثبت‌شده"}</h2>
        <div className="row">
          <div className="tabs" role="tablist" aria-label="شاخص نمودار">
            <button type="button" role="tab" aria-selected={metric === "sales"} onClick={() => setMetric("sales")}>فروش</button>
            <button type="button" role="tab" aria-selected={metric === "profit"} onClick={() => setMetric("profit")}>سود</button>
          </div>
          <div className="tabs" role="tablist" aria-label="بازهٔ نمودار">
            <button type="button" role="tab" aria-selected={granularity === "day"} onClick={() => setGranularity("day")}>30 روز</button>
            <button type="button" role="tab" aria-selected={granularity === "month"} onClick={() => setGranularity("month")}>12 ماه شمسی</button>
          </div>
        </div>
      </div>
      <LoadGate status={load.status === "ready" && !points.length ? "loading" : load.status} onRetry={load.reload}>
        {empty ? (
          <StateCard title="در این بازه فروشی نبوده" text="نمودار فقط فروش‌هایی را نشان می‌دهد که پرداختشان تأیید شده است." />
        ) : (
          <>
            <svg className="chart" viewBox={`0 0 ${width} 130`} role="img" aria-label={metric === "sales" ? "نمودار ستونی فروش" : "نمودار ستونی سود"} preserveAspectRatio="none">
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
              {metric === "profit" && granularity === "day" ? " سود هر روز با سهم تقریبی هزینه‌های ماه (به نسبت روزهای ماه) حساب شده است." : ""}
            </p>
            {incomplete ? <Notice tone="warn">در بعضی از این دوره‌ها هزینه‌ها کامل وارد نشده یا فروشی با هزینهٔ هر گیگ صفر هست؛ سود آن‌ها ممکن است بیشتر از واقعیت باشد.</Notice> : null}
          </>
        )}
      </LoadGate>
    </section>
  );
}

function ProfitStatement({ title, period, compare, compareLabel }: { title: string; period: Period; compare: Period; compareLabel: string }) {
  const p = period.profit;
  const line = (label: string, rial: number, sign: "+" | "−" = "−") => (
    <>
      <dt>{label}</dt>
      <dd><span className="money">{sign} {toman(rial)}</span></dd>
    </>
  );
  const loss = p.net_profit_rial < 0;
  // Profits are compared only when both periods have complete cost information.
  const comparable = profitComplete(p) && profitComplete(compare.profit);
  const expenses = p.expenses_approximate ? "سهم تقریبی هزینه‌های ماهانهٔ ثبت‌شده" : "هزینه‌های ماهانهٔ ثبت‌شده (کل ماه)";
  return (
    <section className="card stack">
      <div className="section-head">
        <h2>{title}</h2>
        <span className="stamp">مقایسه با {compareLabel}</span>
      </div>
      <div className="kpi-grid">
        <Kpi
          label={loss ? "زیان براساس هزینه‌های ثبت‌شده" : "سود براساس هزینه‌های ثبت‌شده"}
          value={toman(p.net_profit_rial)}
          delta={comparable ? change(p.net_profit_rial, compare.profit.net_profit_rial) : null}
          hint={comparable ? undefined : "مقایسه نمی‌شود: اطلاعات هزینهٔ یکی از دو دوره کامل نیست"}
        />
        <Kpi label="درآمد پس از بازپرداخت" value={toman(p.net_revenue_rial)} delta={change(p.net_revenue_rial, compare.profit.net_revenue_rial)} />
        <Kpi label="جمع هزینه‌ها" value={toman(p.total_cost_rial)} delta={change(p.total_cost_rial, compare.profit.total_cost_rial, { lowerIsBetter: true })} />
        <Kpi label={p.expenses_approximate ? "سهم تقریبی هزینه‌های ماه" : "هزینه‌های ماهانهٔ ثبت‌شده"} value={toman(p.expenses_rial)} hint={p.expenses_approximate ? "به نسبت تعداد روزهای ماه شمسی" : "کل هزینه‌های ثبت‌شدهٔ ماه"} />
      </div>
      {p.zero_cost_orders ? (
        <Notice tone="warn">{fa(p.zero_cost_orders)} فروش این دوره هزینهٔ هر گیگ ندارد (صفر ثبت شده)؛ هزینهٔ آن‌ها کم نشده و سود ممکن است بیشتر از واقعیت باشد.</Notice>
      ) : null}
      {p.missing_expenses.length ? (
        <Notice tone="warn">وارد نشده و در این سود حساب نشده: {missingText(p.missing_expenses)}. خالی یعنی واردنشده، نه صفر.</Notice>
      ) : null}
      <dl className="facts stacked">
        {line("فروش پس از تخفیف (زمان ثبت نهایی فروش)", p.recognized_revenue_rial, "+")}
        {line("بازپرداخت تأییدشده در این دوره", p.refunds_rial)}
        {line("هزینهٔ سرویس‌های فروخته‌شده (هزینهٔ هر گیگ پلن)", p.cogs_rial)}
        {line("برگشت هزینهٔ سرویس‌هایی که هرگز تحویل نشدند", p.cogs_reversed_rial, "+")}
        {line("پورسانت معرفی", p.commission_rial)}
        {line("پورسانت پس‌گرفته در بازپرداخت", p.commission_recovered_rial, "+")}
        {line("اعتبار هدیه، پاداش شارژ و شارژ دستی کیف پول (پس از کسر موارد منقضی)", p.credit_expense_rial)}
        {line(expenses, p.expenses_rial)}
        <dt><strong>{loss ? "زیان" : "سود"} براساس هزینه‌های ثبت‌شده</strong></dt>
        <dd><strong className="money">{toman(p.net_profit_rial)}</strong></dd>
      </dl>
    </section>
  );
}

function PeriodComparison() {
  const load = useLoad<Series>("/api/admin/business/sales-series?granularity=month&length=6");
  const points = load.data?.granularity === "month" ? [...load.data.points].reverse() : [];
  return (
    <section className="card stack">
      <div className="section-head">
        <h2>مقایسهٔ ماه‌ها</h2>
        <span className="stamp">ماه‌های شمسی؛ ماه جاری تا امروز با کل هزینه‌های ثبت‌شدهٔ ماه</span>
      </div>
      <LoadGate status={load.status === "ready" && !load.data ? "loading" : load.status} onRetry={load.reload}>
        <div className="table-scroll">
          <table className="data-table">
            <thead><tr><th>ماه</th><th>درآمد پس از بازپرداخت</th><th>هزینه‌های ماهانهٔ ثبت‌شده</th><th>جمع هزینه‌ها</th><th>سود یا زیان</th></tr></thead>
            <tbody>
              {points.map((point) => (
                <tr key={point.key}>
                  <td>{seriesLabel(point, "month")}</td>
                  <td className="num money">{toman(point.net_revenue_rial)}</td>
                  <td className="num">{point.expenses_complete && point.zero_cost_orders === 0 ? <span className="money">{toman(point.expenses_rial)}</span> : <><span className="money">{toman(point.expenses_rial)}</span> <StatusChip tone="warn">ناقص</StatusChip></>}</td>
                  <td className="num money">{toman(point.total_cost_rial)}</td>
                  <td className="num money">{toman(point.net_profit_rial)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="muted">«ناقص» یعنی بعضی هزینه‌های آن ماه وارد نشده‌اند یا فروشی با هزینهٔ هر گیگ صفر دارد؛ سود آن ماه ممکن است بیشتر از واقعیت باشد.</p>
      </LoadGate>
    </section>
  );
}

function MonthlyExpenses({ onSaved }: { onSaved: () => void }) {
  const load = useLoad<ExpensesView>("/api/admin/business/expenses");
  const view = load.data;
  const [stale, setStale] = useState(false);
  return (
    <section className="card stack">
      <div className="section-head">
        <h2>هزینه‌های ماهانه</h2>
        {view ? <span className="stamp">ماه جاری: {view.current.label}</span> : null}
      </div>
      <LoadGate status={load.status === "ready" && !view ? "loading" : load.status} onRetry={load.reload}>
        {view ? (
          <>
            {stale ? <Notice tone="warn">ماه جدید شروع شده است و مبالغ ذخیره نشدند. فرم ماه جدید باز شد؛ هزینه‌های این ماه را وارد کنید.</Notice> : null}
            {view.can_edit ? (
              <ExpenseEditor
                key={JSON.stringify(view.current)}
                view={view}
                onSaved={() => { setStale(false); load.reload(); onSaved(); }}
                onStale={() => { setStale(true); load.reload(); onSaved(); }}
              />
            ) : (
              <dl className="facts stacked">
                {EXPENSE_FIELDS.flatMap(([key, text]) => [
                  <dt key={`${key}-t`}>{text}</dt>,
                  <dd key={`${key}-v`}>{view.current[key] === null ? "واردنشده" : <span className="money">{toman(view.current[key])}</span>}</dd>,
                ])}
                <dt>جمع</dt><dd><span className="money">{toman(view.current.total_rial)}</span></dd>
              </dl>
            )}
            {view.history.length ? (
              <div className="table-scroll">
                <table className="data-table">
                  <thead><tr><th>ماه</th>{EXPENSE_FIELDS.map(([key, text]) => <th key={key}>{text}</th>)}<th>جمع</th></tr></thead>
                  <tbody>
                    {view.history.map((month) => (
                      <tr key={month.month}>
                        <td>{month.label}</td>
                        {EXPENSE_FIELDS.map(([key]) => <td key={key} className="num">{month[key] === null ? "واردنشده" : <span className="money">{toman(month[key])}</span>}</td>)}
                        <td className="num money">{toman(month.total_rial)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : null}
          </>
        ) : null}
      </LoadGate>
    </section>
  );
}

function ExpenseEditor({ view, onSaved, onStale }: { view: ExpensesView; onSaved: () => void; onStale: () => void }) {
  const [form, setForm] = useState<ExpenseForm>(() => expenseForm(view.current));
  const save = useAction();
  const built = buildExpenses(form);
  const entered = built.ok ? EXPENSE_FIELDS.reduce((sum, [key]) => sum + (built.payload[key] ?? 0), 0) : null;
  return (
    <form
      className="stack"
      onSubmit={async (event) => {
        event.preventDefault();
        if (!built.ok) return;
        // The form's month goes along: the server refuses it once a new month has started.
        const result = await save.run("POST", "/api/admin/business/expenses", { ...built.payload, month: view.current.month });
        if (result.ok) onSaved();
        else if (result.reason === "conflict" && result.code === "expense_month_changed") onStale();
      }}
    >
      <p className="muted">جمع هزینه‌های ماه جاری را به تومان وارد کنید و هر وقت لازم شد تغییر دهید. خالی یعنی «هنوز وارد نشده»، نه صفر. با شروع ماه بعد فرم خالی می‌شود و ماه‌های قبل همان‌طور که ذخیره شده‌اند می‌مانند.</p>
      <div className="field-grid">
        {EXPENSE_FIELDS.map(([key, text]) => (
          <Field key={key} label={`${text} (تومان)`}>
            <input dir="ltr" inputMode="numeric" placeholder="واردنشده" value={form[key]} onChange={(e) => setForm({ ...form, [key]: e.target.value })} />
          </Field>
        ))}
      </div>
      <fieldset className="stack">
        <legend>هزینهٔ سرویس‌های فروخته‌شده چطور حساب شود؟</legend>
        <label className="check">
          <input type="radio" name="per-gb" checked={form.perGbCost} onChange={() => setForm({ ...form, perGbCost: true })} />
          <span>هزینهٔ هر گیگ پلن‌ها هم کم شود <span className="muted">— هزینهٔ ترافیکی که با هزینهٔ هر گیگ حساب می‌شود را در فیلدهای بالا وارد نکنید</span></span>
        </label>
        <label className="check">
          <input type="radio" name="per-gb" checked={!form.perGbCost} onChange={() => setForm({ ...form, perGbCost: false })} />
          <span>فقط همین هزینه‌های ماهانه <span className="muted">— هزینهٔ هر گیگ پلن‌ها کم نمی‌شود، چون همهٔ هزینه‌ها (از جمله سرویس‌های رایگان و تست) در فیلدهای بالا آمده است</span></span>
        </label>
      </fieldset>
      <p>جمع هزینه‌های واردشده: <strong className="money">{entered === null ? "—" : toman(entered)}</strong></p>
      {!built.ok ? <p className="muted">{built.error}</p> : null}
      {save.error ? <Notice>{save.error}</Notice> : null}
      <div className="row">
        <button type="submit" className="btn" disabled={!built.ok || save.busy}>ذخیرهٔ هزینه‌های این ماه</button>
      </div>
    </form>
  );
}

function TelegramReports() {
  const load = useLoad<ReportSettingsView>("/api/admin/business/report-settings");
  const save = useAction();
  const view = load.data;
  const update = async (kind: ReportKind, enabled: boolean, adminIds: string[]) => {
    const result = await save.run("POST", "/api/admin/business/report-settings", { kind, enabled, admin_ids: adminIds });
    if (result.ok) load.reload();
  };
  return (
    <section className="card stack">
      <div className="section-head">
        <h2>ارسال خودکار گزارش فروش در تلگرام</h2>
      </div>
      <p className="muted">گزارش فقط برای مدیرانی فرستاده می‌شود که اینجا انتخاب شده‌اند و هنگام ارسال هنوز فعال‌اند و اجازهٔ دیدن داشبورد کسب‌وکار را دارند. اعداد همان اعداد این صفحه‌اند.</p>
      {save.error ? <Notice>{save.error}</Notice> : null}
      <LoadGate status={load.status === "ready" && !view ? "loading" : load.status} onRetry={load.reload}>
        {view ? (
          view.reports.map((report) => (
            <fieldset key={report.kind} className="stack" disabled={save.busy}>
              <legend>{REPORT_KINDS[report.kind].title}</legend>
              <label className="check">
                <input type="checkbox" checked={report.enabled} onChange={(e) => update(report.kind, e.target.checked, report.admin_ids)} />
                <span>ارسال {REPORT_KINDS[report.kind].title} <span className="muted">— {REPORT_KINDS[report.kind].when}</span></span>
              </label>
              {view.admins.length ? (
                <div className="row">
                  {view.admins.map((admin) => {
                    const checked = report.admin_ids.includes(admin.admin_id);
                    const next = checked ? report.admin_ids.filter((id) => id !== admin.admin_id) : [...report.admin_ids, admin.admin_id];
                    return (
                      <label key={admin.admin_id} className="check">
                        <input type="checkbox" checked={checked} onChange={() => update(report.kind, report.enabled, next)} />
                        <span dir="auto">{admin.label}</span>
                      </label>
                    );
                  })}
                </div>
              ) : (
                <p className="muted">هیچ مدیر فعالی اجازهٔ دیدن داشبورد کسب‌وکار را ندارد.</p>
              )}
              {report.enabled && !report.admin_ids.length ? <Notice tone="warn">هیچ مدیری انتخاب نشده؛ این گزارش برای کسی فرستاده نمی‌شود.</Notice> : null}
            </fieldset>
          ))
        ) : null}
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
        <h2>مشتریان با بیشترین خرید</h2>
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
  const [version, setVersion] = useState(0);
  const data = load.data;
  return (
    <>
      <PageHeader
        title="داشبورد کسب‌وکار"
        help={routeFor("/business")?.help}
        subtitle="فروش، هزینه‌ها و سود براساس هزینه‌های ثبت‌شده، از سفارش‌های پرداخت‌شده، بازپرداخت‌ها، دفتر حساب‌ها و هزینه‌های ماهانه‌ای که مالک وارد می‌کند. پرداخت‌های منتظر بررسی و سرویس‌های رو به پایان در «مرکز عملیات» هستند."
        actions={<button type="button" className="btn ghost" onClick={load.reload} disabled={load.status === "loading"}>به‌روزرسانی</button>}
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
            <PeriodBreakdown title={`ماه جاری ${data.month.label}`} period={data.month} compare={data.previous_month_same_span} compareLabel="همین تعداد روز از ماه قبل" />
            <ProfitStatement title="سود یا زیان امروز (تقریبی)" period={data.today} compare={data.yesterday} compareLabel="کل دیروز" />
            <ProfitStatement title="سود یا زیان ماه جاری" period={data.month} compare={data.previous_month_same_span} compareLabel="همین تعداد روز از ماه قبل با کل هزینه‌های آن ماه" />
            <section className="card stack">
              <div className="section-head">
                <h2>روش محاسبهٔ سود</h2>
                <StatusChip tone="good">تأییدشده توسط مالک</StatusChip>
              </div>
              <p className="muted">
                سود براساس هزینه‌های ثبت‌شده = فروش پس از تخفیف − بازپرداخت − هزینهٔ سرویس‌های فروخته‌شده − پورسانت معرفی − اعتبار هدیه، پاداش شارژ
                و شارژ دستی کیف پول − هزینه‌های ماهانهٔ ثبت‌شده. فروش در زمان ثبت نهایی فروش حساب می‌شود و شارژ کیف پول فروش نیست. هزینهٔ سرویس‌های
                فروخته‌شده از هزینهٔ هر گیگ پلن، فقط برای حجم تازهٔ هر سفارش است و اگر برای آن ماه «فقط همین هزینه‌های ماهانه» انتخاب شده باشد کم
                نمی‌شود تا هیچ هزینه‌ای دو بار حساب نشود. ماه جاری با کل هزینه‌های ثبت‌شدهٔ همان ماه حساب می‌شود؛ یک روز با سهم تقریبی آن (به نسبت
                تعداد روزهای ماه شمسی). هزینه‌ای که وارد نشده صفر حساب نمی‌شود و جدا نشان داده می‌شود. مبلغ اضافهٔ یکتاسازی واریز جزو فروش نیست.
                مالیات بر ارزش افزوده کم نمی‌شود (فرض فعلی گزارش، نه ادعای معافیت).
              </p>
              <dl className="facts stacked">
                <dt>اعتبار هدیهٔ مصرف‌نشدهٔ مشتریان (بدهی؛ هنگام دادن به مشتری هزینه حساب شده)</dt>
                <dd><span className="money">{toman(data.profit.promotional_liability_rial)}</span></dd>
              </dl>
            </section>
            <MonthlyExpenses onSaved={() => { load.reload(); setVersion((value) => value + 1); }} />
            {profile.is_owner ? <TelegramReports /> : null}
            <PeriodComparison key={`compare-${version}`} />
            <SalesChart key={version} />
            <TopSpenders />
            {profile.permissions.includes("reports.export") || profile.is_owner ? (
              <p className="muted">برای جزئیات و دریافت فایل Excel یا CSV به <Link href="/reports">گزارش‌ها و خروجی‌ها</Link> بروید.</p>
            ) : null}
          </div>
        ) : null}
      </LoadGate>
    </>
  );
}
