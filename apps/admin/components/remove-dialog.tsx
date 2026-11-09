"use client";

// Issue #78 (spec §6.4): the one delete/archive dialog. It loads the backend's removal plan,
// says in Persian whether the row is deleted for good or archived with its history, lists what
// else changes, asks for the reason and confirms with the outcome it showed (`expected_outcome`):
// a different outcome now is refused as `stale` and the plan is reloaded.

import { useState, type ReactNode } from "react";

import { useAction, useLoad } from "./hooks";
import { ConfirmDialog, Field, Notice } from "./ui";
import {
  ARCHIVE_FILTERS, BLOCKER_TEXT, OUTCOME_TEXT, countLines, effectLines, reasonProblem, type ArchiveFilter, type RemovalPlan,
} from "../lib/removal";

export function RemoveDialog({
  title,
  subject,
  planPath,
  removePath,
  reasonRequired = true,
  confirmText,
  onDone,
  onCancel,
}: {
  title: string;
  subject: ReactNode;
  planPath: string;
  removePath: string;
  reasonRequired?: boolean;
  // A phrase the admin must type before an archive that has wide effects (e.g. a provider).
  confirmText?: (plan: RemovalPlan) => string | null;
  onDone: (outcome: "deleted" | "archived") => void;
  onCancel: () => void;
}) {
  const plan = useLoad<RemovalPlan>(planPath);
  const action = useAction();
  const [reason, setReason] = useState("");
  const [typed, setTyped] = useState("");
  const [changed, setChanged] = useState(false);
  const current = plan.status === "ready" ? plan.data : null;
  const phrase = current && confirmText ? confirmText(current) : null;
  const problem = reasonProblem(reason, reasonRequired);
  const blocked = Boolean(current?.blocker);
  const ready = Boolean(current) && !blocked && problem === null && (phrase === null || typed.trim() === phrase);
  const submit = async () => {
    if (!current || !ready) return;
    const result = await action.run<{ outcome: "deleted" | "archived" }>("POST", removePath, {
      expected_outcome: current.outcome,
      reason: reason.trim() || "—",
    });
    if (result.ok) onDone(result.data.outcome);
    else if (result.reason === "conflict" && result.code === "stale") {
      setChanged(true);
      plan.reload();
    }
  };
  return (
    <ConfirmDialog
      title={title}
      summary={
        <>
          <p>{subject}</p>
          {plan.status === "loading" ? <p className="muted">در حال بررسی وابستگی‌ها…</p> : null}
          {plan.status === "error" || plan.status === "forbidden" || plan.status === "missing" ? (
            <Notice>بررسی حذف ممکن نشد. صفحه را تازه کنید.</Notice>
          ) : null}
          {current ? (
            <>
              {changed ? <Notice tone="warn">وضعیت این مورد در این فاصله تغییر کرد؛ نتیجهٔ تازه را ببینید و دوباره تأیید کنید.</Notice> : null}
              {current.blocker ? (
                <Notice>{BLOCKER_TEXT[current.blocker] ?? "حذف این مورد اکنون ممکن نیست."}</Notice>
              ) : (
                <Notice tone={current.outcome === "delete" ? "bad" : "warn"}>{OUTCOME_TEXT[current.outcome]}</Notice>
              )}
              {countLines(current).length ? <p className="muted">سوابق: {countLines(current).join("، ")}</p> : null}
              {effectLines(current).length ? (
                <ul className="list-plain">
                  {effectLines(current).map((line) => <li key={line}>{line}</li>)}
                </ul>
              ) : null}
            </>
          ) : null}
        </>
      }
      confirmLabel={current?.outcome === "archive" ? "بایگانی شود" : "حذف شود"}
      danger
      busy={action.busy}
      disabled={!ready}
      error={action.error}
      onConfirm={() => void submit()}
      onCancel={onCancel}
    >
      {current && !blocked ? (
        <>
          <Field label={reasonRequired ? "دلیل (الزامی)" : "دلیل (اختیاری)"}>
            <textarea rows={2} maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} />
          </Field>
          {phrase ? (
            <Field label={`برای تأیید، دقیقاً بنویسید: ${phrase}`}>
              <input value={typed} onChange={(e) => setTyped(e.target.value)} />
            </Field>
          ) : null}
        </>
      ) : null}
    </ConfirmDialog>
  );
}

// Restore an archived row with a reason; what "restored" means is stated by the caller.
export function RestoreDialog({
  title,
  summary,
  path,
  reasonRequired = true,
  extra,
  body,
  valid = true,
  onDone,
  onCancel,
}: {
  title: string;
  summary: ReactNode;
  path: string;
  reasonRequired?: boolean;
  extra?: ReactNode;
  body?: Record<string, unknown>;
  valid?: boolean;
  onDone: () => void;
  onCancel: () => void;
}) {
  const action = useAction();
  const [reason, setReason] = useState("");
  const problem = reasonProblem(reason, reasonRequired);
  const submit = async () => {
    if (problem !== null || !valid) return;
    const result = await action.run("POST", path, { ...(body ?? {}), reason: reason.trim() || undefined });
    if (result.ok) onDone();
  };
  return (
    <ConfirmDialog
      title={title}
      summary={summary}
      confirmLabel="بازیابی"
      busy={action.busy}
      disabled={problem !== null || !valid}
      error={action.error}
      onConfirm={() => void submit()}
      onCancel={onCancel}
    >
      {extra}
      <Field label={reasonRequired ? "دلیل (الزامی)" : "دلیل (اختیاری)"}>
        <textarea rows={2} maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} />
      </Field>
    </ConfirmDialog>
  );
}

export function ArchiveFilterSelect({ value, onChange, label = "نمایش" }: { value: ArchiveFilter; onChange: (value: ArchiveFilter) => void; label?: string }) {
  return (
    <div className="field filter-field">
      <span className="field-label">{label}</span>
      <div className="segmented" role="tablist" aria-label={label}>
        {ARCHIVE_FILTERS.map(([key, text]) => (
          <button key={key} type="button" role="tab" aria-selected={value === key} onClick={() => onChange(key)}>{text}</button>
        ))}
      </div>
    </div>
  );
}
