"use client";

import Link from "next/link";
import { useState } from "react";

import { EmptyLine, Ledger, Masthead, Pill, Row } from "../../components/console";
import { useAction, useLoad, usePersistedState } from "../../components/hooks";
import { Icon } from "../../components/icons";
import { Panel } from "../../components/layers";
import { ArchiveFilterSelect, RemoveDialog, RestoreDialog } from "../../components/remove-dialog";
import { useAdmin } from "../../components/session";
import { useDirtyGuard } from "../../components/studio";
import { ConfirmDialog, Field, LoadGate, Notice, StateCard } from "../../components/ui";
import { AVAILABILITY, label } from "../../lib/format";
import { NOTES, REASONS, sortOrder } from "../../lib/catalog";
import { archiveQuery, matchesArchiveFilter, type ArchiveFilter } from "../../lib/removal";

interface Category { id: string; name: string; description: string | null; display_order: number; state: string }
interface Product { id: string; name: string; state: string }
interface Readiness { product_id: string; sellable: boolean; reasons: string[]; notes: string[] }

function tone(state: string): "good" | "warn" | "neutral" {
  return state === "available" ? "good" : state === "disabled" ? "warn" : "neutral";
}

function CategoryForm({ initial, onSaved, onCancel }: { initial?: Category; onSaved: () => void; onCancel: () => void }) {
  const action = useAction();
  const [name, setName] = useState(initial?.name ?? "");
  const [description, setDescription] = useState(initial?.description ?? "");
  const [order, setOrder] = useState(String(initial?.display_order ?? 0));
  useDirtyGuard({ name, description, order });
  const submit = async () => {
    const display_order = sortOrder(order);
    if (!name.trim() || display_order === null) return;
    const result = await action.run(
      "POST",
      initial ? `/api/admin/catalog/categories/${initial.id}/details` : "/api/admin/catalog/categories",
      { name: name.trim(), description: description.trim() || null, display_order },
    );
    if (result.ok) onSaved();
  };
  return (
    <form className="card stack" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
      <Field label="نام دسته"><input value={name} maxLength={200} onChange={(e) => setName(e.target.value)} /></Field>
      <Field label="توضیح (اختیاری)"><input value={description} maxLength={2000} onChange={(e) => setDescription(e.target.value)} /></Field>
      <Field label="ترتیب نمایش" help={{ title: "ترتیب نمایش", text: "عدد کمتر زودتر در ربات نمایش داده می‌شود." }}>
        <input dir="ltr" inputMode="numeric" value={order} onChange={(e) => setOrder(e.target.value)} />
      </Field>
      {action.error ? <Notice>{action.error}</Notice> : null}
      <div className="row">
        <button type="submit" className="btn sm" disabled={action.busy || !name.trim() || sortOrder(order) === null}>ذخیره</button>
        <button type="button" className="btn ghost sm" onClick={onCancel}>انصراف</button>
      </div>
    </form>
  );
}

function StateControl({ path, name, state, kind, onDone }: { path: string; name: string; state: string; kind: "دسته" | "پلن"; onDone: () => void }) {
  const action = useAction();
  const [target, setTarget] = useState<string | null>(null);
  // Issue #78: archiving goes through «حذف», which deletes a record without history instead.
  const options = ["available", "disabled"].filter((value) => value !== state);
  const submit = async () => {
    if (!target || action.busy) return;
    // expected_state: a stale screen or a second submit gets a conflict, never a silent change.
    const result = await action.run("POST", path, kind === "پلن" ? { state: target, expected_state: state } : { state: target });
    if (result.ok) {
      setTarget(null);
      onDone();
    }
  };
  if (state === "archived") return null;
  return (
    <>
      <select aria-label={`تغییر وضعیت ${kind} ${name}`} value="" onChange={(e) => setTarget(e.target.value || null)}>
        <option value="">تغییر وضعیت…</option>
        {options.map((value) => <option key={value} value={value}>{label(AVAILABILITY, value)}</option>)}
      </select>
      {target ? (
        <ConfirmDialog
          title={`تغییر وضعیت ${kind} «${name}»`}
          summary={
            target === "archived"
              ? `${kind} «${name}» برای همیشه بایگانی می‌شود و دیگر فعال نخواهد شد. تاریخچهٔ سفارش‌ها و سرویس‌ها حفظ می‌شود.`
              : target === "disabled"
                ? `${kind} «${name}» از فروش و نمایش در ربات خارج می‌شود؛ سرویس‌های فعلی کاربران تغییر نمی‌کند.`
                : kind === "پلن"
                  ? `پلن «${name}» در دسترس می‌شود و اگر دسته‌اش فعال و نسخهٔ فعلی‌اش قابل‌فروش با پروفایل معتبر باشد، در ربات نمایش داده می‌شود. سرور این شرایط را دوباره بررسی می‌کند.`
                  : `${kind} «${name}» دوباره در دسترس می‌شود.`
          }
          confirmLabel="ثبت تغییر"
          danger={target === "archived"}
          busy={action.busy}
          error={action.error}
          onConfirm={() => void submit()}
          onCancel={() => { setTarget(null); action.clear(); }}
        />
      ) : null}
    </>
  );
}

// onChanged reloads the category list (category edits); onReadiness only re-reads why plans are
// (not) in the shop, so a product change keeps this block open with its result visible.
// R7: move a plan to another (not archived) category; orders and versions stay as they are.
function MoveProduct({ product, category, categories, onDone, onCancel }: { product: Product; category: Category; categories: Category[]; onDone: () => void; onCancel: () => void }) {
  const action = useAction();
  const targets = categories.filter((item) => item.id !== category.id && item.state !== "archived");
  const [target, setTarget] = useState(targets[0]?.id ?? "");
  const submit = async () => {
    if (!target) return;
    const result = await action.run("POST", `/api/admin/catalog/products/${product.id}/category`, { category_id: target, expected_category_id: category.id });
    if (result.ok || (result.reason === "conflict" && result.code === "stale")) onDone();
  };
  return (
    <ConfirmDialog
      title={`تغییر دستهٔ پلن «${product.name}»`}
      summary="فقط جای نمایش پلن در ربات عوض می‌شود؛ نسخه‌ها، قیمت‌ها، سفارش‌ها و سرویس‌های قبلی تغییری نمی‌کنند."
      confirmLabel="انتقال"
      busy={action.busy}
      disabled={!target}
      error={action.error}
      onConfirm={() => void submit()}
      onCancel={onCancel}
    >
      {targets.length ? (
        <Field label="دستهٔ جدید">
          <select value={target} onChange={(e) => setTarget(e.target.value)}>
            {targets.map((item) => <option key={item.id} value={item.id}>{item.name} ({label(AVAILABILITY, item.state)})</option>)}
          </select>
        </Field>
      ) : <Notice tone="warn">دستهٔ دیگری (غیربایگانی) وجود ندارد.</Notice>}
    </ConfirmDialog>
  );
}

function CategoryBlock({ category, categories, canManage, readiness, onChanged, onReadiness }: { category: Category; categories: Category[]; canManage: boolean; readiness: Record<string, Readiness>; onChanged: () => void; onReadiness: () => void }) {
  // In the catalog desk one category is shown at a time, so its plans load right away.
  const open = true;
  const [editing, setEditing] = useState(false);
  const [adding, setAdding] = useState(false);
  const [name, setName] = useState("");
  const [filter, setFilter] = useState<ArchiveFilter>("current");
  const [removing, setRemoving] = useState<{ kind: "category" | "product"; id: string; name: string } | null>(null);
  const [restoring, setRestoring] = useState<{ kind: "category" | "product"; id: string; name: string } | null>(null);
  const [moving, setMoving] = useState<Product | null>(null);
  const products = useLoad<Product[]>(open ? `/api/admin/catalog/categories/${category.id}/products?include_unavailable=true${archiveQuery(filter).replace("?", "&")}` : null);
  const shown = products.data?.filter((product) => matchesArchiveFilter(filter, { archived: product.state === "archived", active: product.state === "available" })) ?? null;
  const archived = category.state === "archived";
  const action = useAction();
  const addProduct = async () => {
    if (!name.trim()) return;
    const result = await action.run("POST", `/api/admin/catalog/categories/${category.id}/products`, { name: name.trim() });
    if (result.ok) {
      setName("");
      setAdding(false);
      products.reload();
      onReadiness();
    }
  };
  return (
    <section className="stack" role="tabpanel" aria-label={category.name}>
      <div className="bank-head">
        <h2>{category.name}</h2>
        <div className="idband-pills">
          <Pill tone={tone(category.state)}>{label(AVAILABILITY, category.state)}</Pill>
          {category.description ? <span className="muted" style={{ fontSize: 13 }}>{category.description}</span> : null}
        </div>
        {canManage ? (
          <div className="form-actions">
            {archived ? (
              <button type="button" className="btn ghost sm" onClick={() => setRestoring({ kind: "category", id: category.id, name: category.name })}>بازیابی</button>
            ) : (
              <>
                <button type="button" className="btn ghost sm" onClick={() => setEditing(true)}>ویرایش</button>
                <StateControl path={`/api/admin/catalog/categories/${category.id}/state`} name={category.name} state={category.state} kind="دسته" onDone={onChanged} />
                <button type="button" className="btn sm risk" onClick={() => setRemoving({ kind: "category", id: category.id, name: category.name })}>حذف</button>
              </>
            )}
          </div>
        ) : null}
      </div>
      {removing ? (
        <RemoveDialog
          title={`حذف ${removing.kind === "category" ? "دسته" : "پلن"} «${removing.name}»`}
          subject={removing.kind === "category" ? "دسته‌ای که محصولی ندارد حذف می‌شود؛ دستهٔ دارای محصول بایگانی می‌شود و محصولاتش جداگانه حذف یا بایگانی می‌شوند." : "پلنی که نسخه، سفارش یا سابقه‌ای ندارد حذف می‌شود؛ در غیر این صورت بایگانی می‌شود."}
          planPath={`/api/admin/catalog/${removing.kind === "category" ? "categories" : "products"}/${removing.id}/removal`}
          removePath={`/api/admin/catalog/${removing.kind === "category" ? "categories" : "products"}/${removing.id}/remove`}
          reasonRequired={false}
          onDone={() => { const kind = removing.kind; setRemoving(null); if (kind === "category") onChanged(); else { products.reload(); onReadiness(); } }}
          onCancel={() => setRemoving(null)}
        />
      ) : null}
      {restoring ? (
        <RestoreDialog
          title={`بازیابی ${restoring.kind === "category" ? "دسته" : "پلن"} «${restoring.name}»`}
          summary={`${restoring.kind === "category" ? "دسته" : "پلن"} به حالت «غیرفعال» برمی‌گردد، نه مستقیم به فروش؛ برای فروش وضعیت را جداگانه «در دسترس» کنید.${restoring.kind === "product" ? " پلنِ دستهٔ بایگانی‌شده فقط پس از بازیابی دسته برمی‌گردد." : ""}`}
          path={`/api/admin/catalog/${restoring.kind === "category" ? "categories" : "products"}/${restoring.id}/restore`}
          reasonRequired={false}
          onDone={() => { const kind = restoring.kind; setRestoring(null); if (kind === "category") onChanged(); else { products.reload(); onReadiness(); } }}
          onCancel={() => setRestoring(null)}
        />
      ) : null}
      {moving ? (
        <MoveProduct product={moving} category={category} categories={categories} onDone={() => { setMoving(null); products.reload(); onChanged(); }} onCancel={() => setMoving(null)} />
      ) : null}
      {editing ? (
        <Panel onClose={() => setEditing(false)}>
          <CategoryForm initial={category} onSaved={() => { setEditing(false); onChanged(); }} onCancel={() => setEditing(false)} />
        </Panel>
      ) : null}
      {open ? (
        <LoadGate status={products.status === "ready" && !products.data ? "loading" : products.status} onRetry={products.reload}>
          <div className="bank-tools"><ArchiveFilterSelect value={filter} onChange={setFilter} label="پلن‌ها" /></div>
          {shown?.length ? (
            <Ledger label={`پلن‌های ${category.name}`}>
              {shown.map((product) => {
                const ready = readiness[product.id];
                return (
                  <Row
                    key={product.id}
                    tone={product.state === "archived" ? "quiet" : undefined}
                    lead={<Icon name="catalog" size={18} />}
                    title={<Link href={`/catalog/products/${product.id}`}>{product.name}</Link>}
                    sub={ready && !ready.sellable && product.state !== "archived" ? <>در ربات دیده نمی‌شود: {ready.reasons.map((code) => REASONS[code] ?? code).join("؛ ")}</> : ready?.notes.length ? ready.notes.map((code) => NOTES[code] ?? code).join("؛ ") : null}
                    status={
                      <>
                        <Pill tone={tone(product.state)}>{label(AVAILABILITY, product.state)}</Pill>
                        {ready?.sellable ? <Pill tone="good">در ربات قابل خرید</Pill> : null}
                        {ready && !ready.sellable && product.state !== "archived" ? <Pill tone="warn">در ربات دیده نمی‌شود</Pill> : null}
                      </>
                    }
                    trail={
                      canManage ? (
                        product.state === "archived" ? (
                          <button type="button" className="btn ghost sm" onClick={() => setRestoring({ kind: "product", id: product.id, name: product.name })}>بازیابی</button>
                        ) : (
                          <>
                            <StateControl
                              path={`/api/admin/catalog/products/${product.id}/state`}
                              name={product.name}
                              state={product.state}
                              kind="پلن"
                              onDone={() => { products.reload(); onReadiness(); }}
                            />
                            <button type="button" className="btn ghost sm" onClick={() => setMoving(product)}>تغییر دسته</button>
                            <button type="button" className="btn sm risk" onClick={() => setRemoving({ kind: "product", id: product.id, name: product.name })}>حذف</button>
                          </>
                        )
                      ) : null
                    }
                  />
                );
              })}
            </Ledger>
          ) : null}
          {shown && shown.length === 0 ? <EmptyLine glyph="dot">پلنی در این فیلتر نیست.</EmptyLine> : null}
          {canManage && !archived ? (
            adding ? (
              <form className="row" onSubmit={(event) => { event.preventDefault(); void addProduct(); }}>
                <Field label="نام پلن (نمایش به مشتری)"><input value={name} maxLength={200} onChange={(e) => setName(e.target.value)} /></Field>
                <button type="submit" className="btn sm" disabled={action.busy || !name.trim()}>افزودن</button>
                <button type="button" className="btn ghost sm" onClick={() => setAdding(false)}>انصراف</button>
              </form>
            ) : (
              <button type="button" className="btn ghost sm" onClick={() => setAdding(true)}>پلن جدید</button>
            )
          ) : null}
          {action.error ? <Notice>{action.error}</Notice> : null}
        </LoadGate>
      ) : null}
    </section>
  );
}

export default function Catalog() {
  const { profile } = useAdmin();
  const [filter, setFilter] = usePersistedState<ArchiveFilter>("catalog-archive", "current");
  const categories = useLoad<Category[]>(`/api/admin/catalog/categories?include_unavailable=true${archiveQuery(filter).replace("?", "&")}`);
  const shown = categories.data?.filter((category) => matchesArchiveFilter(filter, { archived: category.state === "archived", active: category.state === "available" })) ?? null;
  const readiness = useLoad<Readiness[]>("/api/admin/catalog/readiness");
  const [creating, setCreating] = useState(false);
  const [selected, setSelected] = usePersistedState<string | null>("catalog-selected", null);
  const canManage = profile.permissions.includes("catalog.manage");
  // Diagnostics are advisory: an older backend or unexpected body never breaks the catalog.
  const byProduct = Object.fromEntries((Array.isArray(readiness.data) ? readiness.data : []).map((item) => [item.product_id, item]));
  const reload = () => { categories.reload(); readiness.reload(); };
  const selectedCategory = shown?.find((category) => category.id === selected) ?? shown?.[0];
  return (
    <>
      <Masthead
        title="پلن‌ها و قیمت"
        help={{ title: "دسته و پلن", text: "هر پلن به یک دسته تعلق دارد. برای نمایش در ربات: دسته «در دسترس»، پلن «در دسترس» و یک نسخهٔ فعلی قابل‌فروش با پروفایل سرویس‌دهندهٔ معتبر لازم است. پلن تازه غیرفعال ساخته می‌شود. شرایط تجاری (حجم، مدت، قیمت) با انتشار «نسخهٔ جدید» تغییر می‌کند و نسخه‌های قبلی ثابت می‌مانند." }}
        lede="دسته‌ها و پلن‌های فروش ربات. یک دسته را انتخاب کنید؛ پلن‌های آن با وضعیت و دلیل نمایش‌نیافتن در ربات کنارش آمده‌اند."
        actions={canManage ? <button type="button" className="btn" onClick={() => setCreating(true)}><Icon name="plus" size={18} />دستهٔ جدید</button> : null}
      />
      {creating ? (
        <Panel onClose={() => setCreating(false)}>
          <CategoryForm onSaved={() => { setCreating(false); reload(); }} onCancel={() => setCreating(false)} />
        </Panel>
      ) : null}
      <LoadGate status={categories.status === "ready" && !categories.data ? "loading" : categories.status} onRetry={categories.reload}>
        <div className="bankdesk">
          <div className="stack tight">
            <ArchiveFilterSelect value={filter} onChange={setFilter} label="دسته‌ها" />
            {shown && shown.length ? (
              <div className="bank-index" role="tablist" aria-label="دسته‌های فروش">
                {shown.map((category) => (
                  <button key={category.id} type="button" role="tab" className="bank-tab" aria-selected={category.id === selectedCategory?.id} onClick={() => setSelected(category.id)}>
                    <strong><span className={`state-dot${category.state === "available" ? "" : " off"}`} aria-hidden="true" />{category.name}</strong>
                    <small>{label(AVAILABILITY, category.state)}</small>
                  </button>
                ))}
              </div>
            ) : null}
          </div>
          {shown && shown.length === 0 ? (
            filter === "current" ? <StateCard title="هنوز دسته‌ای ساخته نشده" text={canManage ? "با «دستهٔ جدید» شروع کنید." : "دسته‌ای ثبت نشده است."} /> : <StateCard title="دسته‌ای در این فیلتر نیست" />
          ) : selectedCategory ? (
            <CategoryBlock key={selectedCategory.id} category={selectedCategory} categories={categories.data ?? []} canManage={canManage} readiness={byProduct} onChanged={reload} onReadiness={readiness.reload} />
          ) : null}
        </div>
      </LoadGate>
    </>
  );
}
