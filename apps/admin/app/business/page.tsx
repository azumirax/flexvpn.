"use client";

import Link from "next/link";
import { useState } from "react";

import { useAction, useLoad } from "../../components/hooks";
import { useAdmin } from "../../components/session";
import { ConfirmDialog, Field, LoadGate, Notice, PageHeader, Pager, StateCard, StatusChip } from "../../components/ui";
import {
  buildExpense, change, dayText, EXPENSE_KINDS, EXPENSE_LINKS, expenseForm, seriesLabel, signedBars, TOP_PERIODS, toman, uncertainty,
  type Dashboard, type Expense, type ExpenseForm, type ExpenseLink, type ExpenseList, type Period, type Series, type SeriesPoint, type TopCustomers,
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
        <Kpi label="فروش تسویه‌شده (تعداد)" value={fa(sales.count)} delta={change(sales.count, compare.sales.count)} />
        <Kpi label="مبلغ خالص سرویس" value={toman(sales.net_service_rial)} delta={change(sales.net_service_rial, compare.sales.net_service_rial)} />
        <Kpi label="خرید / تمدید" value={ratio(sales.purchases, sales.renewals)} hint={sales.gifts ? `${fa(sales.gifts)} مورد هدیه (به نام خریدار)` : "بدون خرید هدیه"} />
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
            <button type="button" role="tab" aria-selected={granularity === "day"} onClick={() => setGranularity("day")}>30 روز</button>
            <button type="button" role="tab" aria-selected={granularity === "month"} onClick={() => setGranularity("month")}>12 ماه شمسی</button>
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
  const loss = p.net_profit_rial < 0;
  const doubt = uncertainty(p);
  return (
    <section className="card stack">
      <div className="section-head">
        <h2>{title}</h2>
        <span className="row">
          {p.certain ? null : <StatusChip tone="warn">غیرقطعی</StatusChip>}
          <span className="stamp">مقایسه با {compareLabel}</span>
        </span>
      </div>
      <div className="kpi-grid">
        <Kpi label={loss ? "زیان" : "سود خالص"} value={toman(p.net_profit_rial)} delta={compare.profit.net_profit_rial > 0 ? change(p.net_profit_rial, compare.profit.net_profit_rial) : null} hint={loss ? "هزینه‌ها از درآمد این دوره بیشتر بوده" : undefined} />
        <Kpi label="درآمد خالص" value={toman(p.net_revenue_rial)} delta={change(p.net_revenue_rial, compare.profit.net_revenue_rial)} />
        <Kpi label="کل هزینه‌ها" value={toman(p.total_cost_rial)} delta={change(p.total_cost_rial, compare.profit.total_cost_rial)} />
        <Kpi label="هزینه‌های ثابت و یک‌باره" value={toman(p.fixed_expense_rial + p.one_time_expense_rial)} hint="سهم همین دوره از هزینه‌های ثبت‌شده" />
      </div>
      {doubt ? <Notice tone="warn">{doubt}</Notice> : null}
      <dl className="facts stacked">
        {line("فروش پس از تخفیف (زمان تسویه)", p.recognized_revenue_rial, "+")}
        {line("بازپرداخت تأییدشده در این دوره", p.refunds_rial)}
        {line("هزینهٔ حجم فروخته‌شده (هزینهٔ هر گیگِ ثبت‌شده در سفارش)", p.cogs_rial)}
        {line("برگشت هزینهٔ حجم سرویس‌های هرگز تحویل‌نشده", p.cogs_reversed_rial, "+")}
        {line("پورسانت معرفی", p.commission_rial)}
        {line("پورسانت برگشتی در بازپرداخت", p.commission_recovered_rial, "+")}
        {line("اعتبار هدیه، پاداش شارژ و اعتبار دستی (خالص اعطا و انقضا)", p.credit_expense_rial)}
        {line("هزینه‌های ثابت ماهانه (سهم روزهای این دوره)", p.fixed_expense_rial)}
        {line("هزینه‌های یک‌باره", p.one_time_expense_rial)}
        <dt><strong>{loss ? "زیان" : "سود خالص"}</strong></dt>
        <dd><strong className="money">{toman(p.net_profit_rial)}</strong></dd>
      </dl>
      {p.cogs_covered_rial ? (
        <p className="muted">
          هزینهٔ حجم <span className="money">{toman(p.cogs_covered_rial)}</span> داخل هزینهٔ ثابتِ «شامل ترافیک» است و دوباره کم نشده است.
        </p>
      ) : null}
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
        <span className="stamp">ماه‌های شمسی؛ ماه جاری تا امروز</span>
      </div>
      <LoadGate status={load.status === "ready" && !load.data ? "loading" : load.status} onRetry={load.reload}>
        <div className="table-scroll">
          <table className="data-table">
            <thead><tr><th>ماه</th><th>درآمد خالص</th><th>کل هزینه‌ها</th><th>سود / زیان</th><th>وضعیت</th></tr></thead>
            <tbody>
              {points.map((point) => (
                <tr key={point.key}>
                  <td>{seriesLabel(point, "month")}</td>
                  <td className="num money">{toman(point.net_revenue_rial)}</td>
                  <td className="num money">{toman(point.total_cost_rial)}</td>
                  <td className={`num money${point.net_profit_rial < 0 ? " bad" : ""}`}>{toman(point.net_profit_rial)}</td>
                  <td>{point.certain ? <StatusChip tone="good">قطعی</StatusChip> : <StatusChip tone="warn">غیرقطعی</StatusChip>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </LoadGate>
    </section>
  );
}

function ExpenseTarget({ expense }: { expense: Expense }) {
  const kind = expense.provider_connection_id ? "پنل" : expense.product_id ? "محصول" : expense.server_name ? "سرور" : null;
  if (!kind) return <>{EXPENSE_LINKS.business}</>;
  return <>{expense.target_name ?? "—"}<div className="muted">{kind}</div></>;
}

function ExpenseEditor({ list, editing, onDone }: { list: ExpenseList; editing: Expense | null; onDone: () => void }) {
  const [form, setForm] = useState<ExpenseForm>(() => expenseForm(list.today, editing ?? undefined));
  const save = useAction();
  const built = buildExpense(form, editing !== null);
  const set = (patch: Partial<ExpenseForm>) => setForm({ ...form, ...patch });
  const monthly = form.kind === "monthly";
  const startedBefore = editing !== null && editing.kind === "monthly" && editing.starts_on < list.today;
  const submit = async () => {
    if (!built.ok) return;
    const result = await save.run("POST", editing ? `/api/admin/business/expenses/${editing.id}` : "/api/admin/business/expenses", built.payload);
    if (result.ok) onDone();
  };
  return (
    <form className="card stack" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
      <h3>{editing ? `ویرایش «${editing.title}»` : "ثبت هزینهٔ جدید"}</h3>
      <div className="field-grid">
        <Field label="عنوان" hint="مثال: پنل آلمان، ترافیک اضافه، IP، سرور"><input value={form.title} maxLength={200} onChange={(e) => set({ title: e.target.value })} /></Field>
        <Field label="نوع هزینه">
          <select value={form.kind} onChange={(e) => set({ kind: e.target.value as ExpenseForm["kind"] })}>
            <option value="monthly">{EXPENSE_KINDS.monthly}</option>
            <option value="one_time">{EXPENSE_KINDS.one_time}</option>
          </select>
        </Field>
        <Field label={monthly ? "مبلغ هر ماه (تومان)" : "مبلغ (تومان)"} hint={monthly ? "به نسبت روزهای واقعی هر ماه شمسی تقسیم می‌شود." : undefined}>
          <input dir="ltr" inputMode="numeric" value={form.amountToman} disabled={form.unknownAmount} onChange={(e) => set({ amountToman: e.target.value })} />
        </Field>
        <label className="check"><input type="checkbox" checked={form.unknownAmount} onChange={(e) => set({ unknownAmount: e.target.checked })} /> مبلغ هنوز مشخص نیست</label>
        <Field label={monthly ? "از تاریخ" : "تاریخ"} hint={dayText(form.startsOn)}>
          <input type="date" dir="ltr" value={form.startsOn} onChange={(e) => set({ startsOn: e.target.value })} />
        </Field>
        {monthly ? (
          <Field label="تا تاریخ (اختیاری)" hint={form.endsOn ? dayText(form.endsOn) : "خالی یعنی ادامه دارد"}>
            <input type="date" dir="ltr" value={form.endsOn} onChange={(e) => set({ endsOn: e.target.value })} />
          </Field>
        ) : null}
        <Field label="مربوط به">
          <select value={form.link} onChange={(e) => set({ link: e.target.value as ExpenseLink })}>
            {(Object.keys(EXPENSE_LINKS) as ExpenseLink[]).map((key) => <option key={key} value={key}>{EXPENSE_LINKS[key]}</option>)}
          </select>
        </Field>
        {form.link === "panel" ? (
          <Field label="پنل">
            <select value={form.panelId} onChange={(e) => set({ panelId: e.target.value })}>
              <option value="">انتخاب کنید…</option>
              {list.panels.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
            </select>
          </Field>
        ) : form.link === "product" ? (
          <Field label="محصول">
            <select value={form.productId} onChange={(e) => set({ productId: e.target.value })}>
              <option value="">انتخاب کنید…</option>
              {list.products.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
            </select>
          </Field>
        ) : form.link === "server" ? (
          <Field label="نام سرور"><input value={form.serverName} maxLength={200} onChange={(e) => set({ serverName: e.target.value })} /></Field>
        ) : null}
        <Field label="توضیح (اختیاری)"><input value={form.note} maxLength={1000} onChange={(e) => set({ note: e.target.value })} /></Field>
        {startedBefore && monthly ? (
          <Field label="تغییر مبلغ یا ارتباط از تاریخ" hint={`${dayText(form.effectiveFrom)} — روزهای قبل از این تاریخ با مبلغ قبلی می‌مانند. برای اصلاح اشتباه، تاریخ شروع هزینه را بگذارید.`}>
            <input type="date" dir="ltr" value={form.effectiveFrom} onChange={(e) => set({ effectiveFrom: e.target.value })} />
          </Field>
        ) : null}
      </div>
      {monthly && form.link !== "server" ? (
        <label className="check">
          <input type="checkbox" checked={form.includesTraffic} onChange={(e) => set({ includesTraffic: e.target.checked })} />
          <span>
            ترافیک داخل همین هزینه است
            <span className="muted"> — هزینهٔ هر گیگ فروش‌های {form.link === "business" ? "همهٔ پلن‌ها" : form.link === "panel" ? "این پنل" : "این محصول"} دوباره کم نمی‌شود</span>
          </span>
        </label>
      ) : null}
      {!built.ok && form.title ? <p className="muted">{built.error}</p> : null}
      {save.error ? <Notice>{save.error}</Notice> : null}
      <div className="row">
        <button type="submit" className="btn" disabled={!built.ok || save.busy}>{editing ? "ذخیرهٔ تغییرات" : "ثبت هزینه"}</button>
        <button type="button" className="btn ghost" onClick={onDone} disabled={save.busy}>انصراف</button>
      </div>
    </form>
  );
}

function Expenses({ onChange }: { onChange: () => void }) {
  const load = useLoad<ExpenseList>("/api/admin/business/expenses");
  const [editing, setEditing] = useState<Expense | "new" | null>(null);
  const [removing, setRemoving] = useState<Expense | null>(null);
  const remove = useAction();
  const list = load.data;
  const done = () => { setEditing(null); load.reload(); onChange(); };
  return (
    <section className="card stack">
      <div className="section-head">
        <h2>هزینه‌ها</h2>
        {list?.can_manage && editing === null ? <button type="button" className="btn sm" onClick={() => setEditing("new")}>ثبت هزینه</button> : null}
      </div>
      <LoadGate status={load.status === "ready" && !list ? "loading" : load.status} onRetry={load.reload}>
        {list ? (
          <>
            {editing !== null ? <ExpenseEditor key={editing === "new" ? "new" : editing.id} list={list} editing={editing === "new" ? null : editing} onDone={done} /> : null}
            {list.items.length === 0 ? (
              <StateCard title="هنوز هزینه‌ای ثبت نشده" text="تا هزینه‌های ثابت (مثل پنل و سرور) ثبت نشوند، سود فقط با هزینهٔ هر گیگ پلن‌ها محاسبه می‌شود." />
            ) : (
              <div className="table-scroll">
                <table className="data-table">
                  <thead><tr><th>عنوان</th><th>مبلغ</th><th>زمان</th><th>مربوط به</th>{list.can_manage ? <th /> : null}</tr></thead>
                  <tbody>
                    {list.items.map((item) => (
                      <tr key={item.id}>
                        <td>
                          {item.title}
                          {item.includes_traffic ? <span className="muted"> · شامل ترافیک</span> : null}
                          {item.note ? <div className="muted">{item.note}</div> : null}
                        </td>
                        <td className="num">
                          {item.amount_rial === null ? <StatusChip tone="warn">نامشخص</StatusChip> : <span className="money">{toman(item.amount_rial)}</span>}
                          <div className="muted">{EXPENSE_KINDS[item.kind]}</div>
                        </td>
                        <td>{item.kind === "one_time" ? dayText(item.starts_on) : `از ${dayText(item.starts_on)}${item.ends_on ? ` تا ${dayText(item.ends_on)}` : ""}`}</td>
                        <td><ExpenseTarget expense={item} /></td>
                        {list.can_manage ? (
                          <td className="row">
                            <button type="button" className="btn ghost sm" onClick={() => setEditing(item)}>ویرایش</button>
                            <button type="button" className="btn sm risk" onClick={() => setRemoving(item)}>حذف</button>
                          </td>
                        ) : null}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </>
        ) : null}
      </LoadGate>
      {removing ? (
        <ConfirmDialog
          title={`حذف هزینهٔ «${removing.title}»`}
          summary="این هزینه کاملاً حذف می‌شود و از محاسبهٔ سود همهٔ دوره‌ها کنار می‌رود. برای هزینه‌ای که فقط تمام شده، به‌جای حذف «تا تاریخ» را بگذارید."
          confirmLabel="حذف"
          danger
          busy={remove.busy}
          error={remove.error}
          onCancel={() => { setRemoving(null); remove.clear(); }}
          onConfirm={async () => {
            const result = await remove.run("POST", `/api/admin/business/expenses/${removing.id}/remove`);
            if (result.ok) { setRemoving(null); done(); }
          }}
        />
      ) : null}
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
  const [chartKey, setChartKey] = useState(0);
  const data = load.data;
  return (
    <>
      <PageHeader
        title="داشبورد کسب‌وکار"
        help={routeFor("/business")?.help}
        subtitle="فروش، هزینه و سود از رکوردهای قطعی سفارش، تسویه، بازپرداخت و دفتر کل، به‌همراه هزینه‌هایی که خودتان ثبت می‌کنید. صف‌های پرداخت و سرویس‌های رو به اتمام در «مرکز عملیات» هستند."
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
            <ProfitStatement title="سود و زیان امروز" period={data.today} compare={data.yesterday} compareLabel="کل دیروز" />
            <ProfitStatement title="سود و زیان ماه جاری" period={data.month} compare={data.previous_month_same_span} compareLabel="همین تعداد روز از ماه قبل" />
            <section className="card stack">
              <div className="section-head">
                <h2>روش محاسبهٔ سود</h2>
                <StatusChip tone="good">مصوب مالک</StatusChip>
              </div>
              <p className="muted">
                سود = فروش پس از تخفیف − بازپرداخت − هزینهٔ حجم − پورسانت − اعتبار هدیه و پاداش − هزینه‌های ثابت و یک‌باره. درآمد در زمان تسویه
                شناسایی می‌شود و شارژ کیف پول فروش نیست. هزینهٔ حجم فقط برای حجم تازهٔ هر سفارش و با هزینهٔ هر گیگِ ثبت‌شده در همان سفارش است؛ اگر
                هزینهٔ ثابت پنل «شامل ترافیک» باشد، هزینهٔ هر گیگ فروش‌های آن دوباره کم نمی‌شود. هزینهٔ ماهانه به نسبت روزهای واقعی هر ماه شمسی تقسیم
                می‌شود و تغییر مبلغ از یک تاریخ، روزهای قبل را عوض نمی‌کند. هزینهٔ نامشخص صفر حساب نمی‌شود: سود آن دوره «غیرقطعی» است. بازپرداخت و
                پورسانت برگشتی در دورهٔ تأیید بازپرداخت حساب می‌شوند. افزایش یکتای پرداخت جزو درآمد نیست. مالیات بر ارزش افزوده کسر نمی‌شود (فرض فعلی
                گزارش، نه ادعای معافیت).
              </p>
              <dl className="facts stacked">
                <dt>مانده اعتبار هدیهٔ کاربران (بدهی؛ هنگام اعطا هزینه شده)</dt>
                <dd><span className="money">{toman(data.profit.promotional_liability_rial)}</span></dd>
              </dl>
            </section>
            <Expenses onChange={() => { load.reload(); setChartKey((value) => value + 1); }} />
            <PeriodComparison key={`compare-${chartKey}`} />
            <SalesChart key={`chart-${chartKey}`} />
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
