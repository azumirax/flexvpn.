"use client";

// Flex Studio foundations: reusable editor/preview layout, sticky save/cancel bar and an
// unsaved-change guard. TASK 2 builds the notification-template Studio on these; they carry no
// business settings of their own.

import { useEffect, useId, useState, type ReactNode } from "react";

import { usePlatform } from "./platform";

// Warns before losing unsaved edits: browser unload, Telegram close (when supported) and in-app
// link navigation. Browser Back inside the SPA is not blocked; the form state is simply kept
// until the page unmounts.
export function useUnsavedGuard(dirty: boolean, message = "تغییرات ذخیره نشده‌اند. از این صفحه خارج می‌شوید؟") {
  const { guardClosing } = usePlatform();
  useEffect(() => {
    if (!dirty) return;
    guardClosing(true);
    const unload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    const click = (event: MouseEvent) => {
      const anchor = (event.target as HTMLElement | null)?.closest?.("a[href]");
      if (!anchor || event.defaultPrevented || anchor.getAttribute("target") === "_blank") return;
      const href = anchor.getAttribute("href") ?? "";
      if (!href.startsWith("/") || href === window.location.pathname) return;
      if (!window.confirm(message)) {
        event.preventDefault();
        event.stopPropagation();
      }
    };
    window.addEventListener("beforeunload", unload);
    document.addEventListener("click", click, true);
    return () => {
      guardClosing(false);
      window.removeEventListener("beforeunload", unload);
      document.removeEventListener("click", click, true);
    };
  }, [dirty, guardClosing, message]);
}

// Form + live preview. Desktop: two columns. Phone: a segmented switch between the two panes so
// neither is squeezed; the form keeps its state while the preview is shown.
export function EditorLayout({ form, preview, previewLabel = "پیش‌نمایش" }: { form: ReactNode; preview?: ReactNode; previewLabel?: string }) {
  const [pane, setPane] = useState<"form" | "preview">("form");
  const id = useId();
  if (!preview) return <div className="editor">{form}</div>;
  return (
    <div className="editor with-preview">
      <div className="tabs editor-tabs" role="tablist" aria-label="ویرایش و پیش‌نمایش">
        <button type="button" role="tab" id={`${id}-f`} aria-controls={`${id}-fp`} aria-selected={pane === "form"} onClick={() => setPane("form")}>
          ویرایش
        </button>
        <button type="button" role="tab" id={`${id}-p`} aria-controls={`${id}-pp`} aria-selected={pane === "preview"} onClick={() => setPane("preview")}>
          {previewLabel}
        </button>
      </div>
      <div id={`${id}-fp`} role="tabpanel" aria-labelledby={`${id}-f`} data-pane="form" data-hidden-mobile={pane !== "form"}>
        {form}
      </div>
      <div id={`${id}-pp`} role="tabpanel" aria-labelledby={`${id}-p`} data-pane="preview" data-hidden-mobile={pane !== "preview"}>
        <PreviewPane label={previewLabel}>{preview}</PreviewPane>
      </div>
    </div>
  );
}

export function PreviewPane({ label, children }: { label: string; children: ReactNode }) {
  return (
    <section className="editor-preview" aria-label={label}>
      <span className="preview-label">{label} — نمایش تقریبی؛ ظاهر نهایی به برنامهٔ کاربر بستگی دارد.</span>
      {children}
    </section>
  );
}

// Save/cancel bar that stays reachable on long forms; flows inline while a keyboard is open.
export function StickyActions({
  dirty,
  busy,
  saveLabel = "ذخیره",
  onCancel,
  disabled,
}: {
  dirty: boolean;
  busy?: boolean;
  saveLabel?: string;
  onCancel?: () => void;
  disabled?: boolean;
}) {
  return (
    <div className="sticky-actions">
      {dirty ? (
        <span className="dirty" role="status">
          <span className="dirty-dot" aria-hidden="true" />
          تغییرات ذخیره نشده
        </span>
      ) : null}
      {onCancel ? (
        <button type="button" className="button ghost" onClick={onCancel} disabled={busy || !dirty}>
          بازگردانی
        </button>
      ) : null}
      <button type="submit" className="button" disabled={busy || disabled || !dirty} aria-busy={busy || undefined}>
        {busy ? <><span className="spinner" aria-hidden="true" />در حال ذخیره…</> : saveLabel}
      </button>
    </div>
  );
}

// Field-level validation message wired to its input through aria-describedby.
export function FieldError({ id, message }: { id: string; message: string | null | undefined }) {
  if (!message) return null;
  return (
    <span id={id} className="field-error" role="alert">
      {message}
    </span>
  );
}
