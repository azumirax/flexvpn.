"use client";

import Link from "next/link";
import { useState } from "react";

import { useAction, useLoad } from "../../components/hooks";
import { Panel } from "../../components/layers";
import { useAdmin } from "../../components/session";
import { useDirtyGuard } from "../../components/studio";
import { Badge, ConfirmDialog, Field, HelpTip, LoadGate, Notice, StateCard } from "../../components/ui";
import { AVAILABILITY, label } from "../../lib/format";
import { NOTES, REASONS, sortOrder } from "../../lib/catalog";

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
        <button type="submit" className="button small" disabled={action.busy || !name.trim() || sortOrder(order) === null}>ذخیره</button>
        <button type="button" className="button ghost small" onClick={onCancel}>انصراف</button>
      </div>
    </form>
  );
}

function StateControl({ path, name, state, kind, onDone }: { path: string; name: string; state: string; kind: "دسته" | "پلن"; onDone: () => void }) {
  const action = useAction();
  const [target, setTarget] = useState<string | null>(null);
  const options = ["available", "disabled", "archived"].filter((value) => value !== state);
  const submit = async () => {
    if (!target || action.busy) return;
    // expected_state: a stale screen or a second submit gets a conflict, never a silent change.
    const result = await action.run("POST", path, kind === "پلن" ? { state: target, expected_state: state } : { state: target });
    if (result.ok) {
      setTarget(null);
      onDone();
    }
  };
  if (state === "archived") return <span className="muted">بایگانی دائمی است</span>;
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
function CategoryBlock({ category, canManage, readiness, onChanged, onReadiness }: { category: Category; canManage: boolean; readiness: Record<string, Readiness>; onChanged: () => void; onReadiness: () => void }) {
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState(false);
  const [adding, setAdding] = useState(false);
  const [name, setName] = useState("");
  const products = useLoad<Product[]>(open ? `/api/admin/catalog/categories/${category.id}/products?include_unavailable=true` : null);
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
    <section className="card stack">
      <div className="section-head">
        <button type="button" className="tabs-toggle" aria-expanded={open} onClick={() => setOpen(!open)}>
          <strong>{category.name}</strong> <Badge tone={tone(category.state)}>{label(AVAILABILITY, category.state)}</Badge>
        </button>
        {canManage ? (
          <div className="row">
            <button type="button" className="button ghost small" onClick={() => setEditing(true)}>ویرایش</button>
            <StateControl path={`/api/admin/catalog/categories/${category.id}/state`} name={category.name} state={category.state} kind="دسته" onDone={onChanged} />
          </div>
        ) : null}
      </div>
      {editing ? (
        <Panel onClose={() => setEditing(false)}>
          <CategoryForm initial={category} onSaved={() => { setEditing(false); onChanged(); }} onCancel={() => setEditing(false)} />
        </Panel>
      ) : null}
      {open ? (
        <LoadGate status={products.status === "ready" && !products.data ? "loading" : products.status} onRetry={products.reload}>
          <ul className="list-plain">
            {products.data?.map((product) => (
              <li key={product.id} className="stack product-row">
                <div className="row">
                  <Link href={`/catalog/products/${product.id}`}><strong>{product.name}</strong></Link>
                  <Badge tone={tone(product.state)}>{label(AVAILABILITY, product.state)}</Badge>
                  {readiness[product.id]?.sellable ? <Badge tone="good">در ربات قابل خرید</Badge> : null}
                  {canManage ? (
                    <StateControl
                      path={`/api/admin/catalog/products/${product.id}/state`}
                      name={product.name}
                      state={product.state}
                      kind="پلن"
                      onDone={() => { products.reload(); onReadiness(); }}
                    />
                  ) : null}
                </div>
                {readiness[product.id] && !readiness[product.id].sellable && product.state !== "archived" ? (
                  <Notice tone="warn">در ربات دیده نمی‌شود: {readiness[product.id].reasons.map((code) => REASONS[code] ?? code).join("؛ ")}</Notice>
                ) : null}
                {readiness[product.id]?.notes.map((code) => <p key={code} className="muted">{NOTES[code] ?? code}</p>)}
              </li>
            ))}
          </ul>
          {products.data && products.data.length === 0 ? <p className="muted">پلنی در این دسته نیست.</p> : null}
          {canManage ? (
            adding ? (
              <form className="row" onSubmit={(event) => { event.preventDefault(); void addProduct(); }}>
                <Field label="نام پلن (نمایش به مشتری)"><input value={name} maxLength={200} onChange={(e) => setName(e.target.value)} /></Field>
                <button type="submit" className="button small" disabled={action.busy || !name.trim()}>افزودن</button>
                <button type="button" className="button ghost small" onClick={() => setAdding(false)}>انصراف</button>
              </form>
            ) : (
              <button type="button" className="button ghost small" onClick={() => setAdding(true)}>پلن جدید</button>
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
  const categories = useLoad<Category[]>("/api/admin/catalog/categories?include_unavailable=true");
  const readiness = useLoad<Readiness[]>("/api/admin/catalog/readiness");
  const [creating, setCreating] = useState(false);
  const canManage = profile.permissions.includes("catalog.manage");
  // Diagnostics are advisory: an older backend or unexpected body never breaks the catalog.
  const byProduct = Object.fromEntries((Array.isArray(readiness.data) ? readiness.data : []).map((item) => [item.product_id, item]));
  const reload = () => { categories.reload(); readiness.reload(); };
  return (
    <>
      <div className="section-head">
        <h1>
          پلن‌ها و قیمت{" "}
          <HelpTip title="دسته و پلن" text="هر پلن به یک دسته تعلق دارد. برای نمایش در ربات: دسته «در دسترس»، پلن «در دسترس» و یک نسخهٔ فعلی قابل‌فروش با پروفایل سرویس‌دهندهٔ معتبر لازم است. پلن تازه غیرفعال ساخته می‌شود. شرایط تجاری (حجم، مدت، قیمت) با انتشار «نسخهٔ جدید» تغییر می‌کند و نسخه‌های قبلی ثابت می‌مانند." />
        </h1>
        {canManage ? <button type="button" className="button small" onClick={() => setCreating(true)}>دستهٔ جدید</button> : null}
      </div>
      {creating ? (
        <Panel onClose={() => setCreating(false)}>
          <CategoryForm onSaved={() => { setCreating(false); reload(); }} onCancel={() => setCreating(false)} />
        </Panel>
      ) : null}
      <LoadGate status={categories.status === "ready" && !categories.data ? "loading" : categories.status} onRetry={categories.reload}>
        {categories.data && categories.data.length === 0 ? (
          <StateCard title="هنوز دسته‌ای ساخته نشده" text={canManage ? "با «دستهٔ جدید» شروع کنید." : "دسته‌ای ثبت نشده است."} />
        ) : (
          <div className="stack">
            {categories.data?.map((category) => (
              <CategoryBlock key={category.id} category={category} canManage={canManage} readiness={byProduct} onChanged={reload} onReadiness={readiness.reload} />
            ))}
          </div>
        )}
      </LoadGate>
    </>
  );
}
