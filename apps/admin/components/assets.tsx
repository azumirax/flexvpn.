"use client";

import { useState } from "react";

import { CONTENT_ERRORS, MAX_ASSET_BYTES } from "../lib/b3";
import { useToast } from "./toast";
import { Field, Notice } from "./ui";

// Private image upload through the byte-sniffing BFF relay; the backend re-validates everything.
export function AssetUploader({ purpose, onUploaded }: { purpose: "banner" | "bank_icon"; onUploaded: () => void }) {
  const [label, setLabel] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const toast = useToast();
  const upload = async () => {
    if (!file || !label.trim() || busy) return;
    if (file.size > MAX_ASSET_BYTES) {
      setError(CONTENT_ERRORS.asset_too_large);
      return;
    }
    setBusy(true);
    setError(null);
    const form = new FormData();
    form.set("file", file);
    form.set("purpose", purpose);
    form.set("label", label.trim());
    try {
      const response = await fetch("/api/assets", { method: "POST", body: form, headers: { "Idempotency-Key": crypto.randomUUID() } });
      if (response.ok) {
        toast("تصویر بارگذاری و بررسی شد.", "good");
        setFile(null);
        setLabel("");
        onUploaded();
      } else {
        const detail = (await response.json().catch(() => null)) as { code?: string } | null;
        setError(CONTENT_ERRORS[detail?.code ?? ""] ?? (response.status === 403 ? "برای این کار دسترسی ندارید." : "بارگذاری انجام نشد."));
      }
    } catch {
      setError("ارتباط برقرار نشد.");
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="stack tight">
      <div className="field-grid">
        <Field label="عنوان تصویر"><input value={label} maxLength={200} onChange={(e) => setLabel(e.target.value)} /></Field>
        <Field label="فایل (PNG، JPEG یا WebP)">
          <input type="file" accept="image/png,image/jpeg,image/webp" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
        </Field>
      </div>
      {error ? <Notice>{error}</Notice> : null}
      <div className="row"><button type="button" className="button ghost" disabled={!file || !label.trim() || busy} onClick={() => void upload()}>{busy ? "در حال بارگذاری…" : "بارگذاری"}</button></div>
    </div>
  );
}

