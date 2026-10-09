"use client";

import { useCallback, useEffect, useState } from "react";

type Checkout = {
  status: string;
  bank_name: string;
  destination_kind: string;
  recipient_name: string;
  destination_copy_value: string;
  payable_amount_rial: number;
  exact_amount_toman: string;
  toman_copy_value: string;
  deadline: string;
  server_now: string;
  normal_receipt_allowed: boolean;
};

declare global {
  interface Window {
    Telegram?: { WebApp?: { initData?: string; ready?: () => void; expand?: () => void } };
  }
}

const statusText: Record<string, string> = {
  awaiting_evidence: "در انتظار پرداخت و رسید",
  evidence_submitted: "رسید دریافت شد و در حال بررسی است",
  accepted: "پرداخت تأیید شد",
  expired: "مهلت پرداخت به پایان رسیده است",
  cancelled: "این پرداخت لغو شده است",
};

async function responseError(response: Response, fallback: string): Promise<string> {
  try {
    const payload = (await response.json()) as { error?: string; detail?: string };
    return payload.error || payload.detail || fallback;
  } catch {
    return fallback;
  }
}

export default function Home() {
  const [checkout, setCheckout] = useState<Checkout | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [actionError, setActionError] = useState("");
  const [loading, setLoading] = useState(true);
  const [uploading, setUploading] = useState(false);

  const refresh = useCallback(async () => {
    const response = await fetch("/api/checkout", { cache: "no-store" });
    if (!response.ok) throw new Error(await responseError(response, "وضعیت پرداخت در دسترس نیست."));
    setCheckout((await response.json()) as Checkout);
  }, []);

  useEffect(() => {
    const launch = async () => {
      try {
        const webApp = window.Telegram?.WebApp;
        webApp?.ready?.();
        webApp?.expand?.();
        const initData = webApp?.initData;
        const order = new URLSearchParams(window.location.search).get("checkout");
        if (!order) {
          await refresh();
          return;
        }
        if (!initData) throw new Error("این صفحه باید از دکمه پرداخت داخل ربات باز شود.");
        const session = await fetch("/api/session", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ init_data: initData, checkout: order }),
        });
        if (!session.ok) throw new Error(await responseError(session, "ورود امن به پرداخت انجام نشد."));
        window.history.replaceState({}, "", window.location.pathname);
        await refresh();
      } catch (caught) {
        setError(caught instanceof Error ? caught.message : "پرداخت در دسترس نیست.");
      } finally {
        setLoading(false);
      }
    };
    void launch();
  }, [refresh]);

  const copy = async (value: string) => {
    try {
      await navigator.clipboard.writeText(value);
      setNotice("کپی شد.");
    } catch {
      setNotice("کپی خودکار در دسترس نیست؛ مقدار را دستی کپی کنید.");
    }
  };

  // Action failures stay beside the checkout so the customer can retry; only a failed
  // launch replaces the whole page.
  const recheck = async () => {
    setActionError("");
    try {
      await refresh();
    } catch (caught) {
      setActionError(caught instanceof Error ? caught.message : "وضعیت پرداخت در دسترس نیست.");
    }
  };

  const submitReceipt = async (file: File) => {
    setUploading(true);
    setNotice("");
    setActionError("");
    try {
      const response = await fetch("/api/receipt", {
        method: "POST",
        headers: {
          "Content-Type": file.type || "application/octet-stream",
          "Idempotency-Key": crypto.randomUUID(),
        },
        body: file,
      });
      if (!response.ok) throw new Error(await responseError(response, "رسید ارسال نشد."));
      setNotice("رسید دریافت شد؛ نتیجه پس از بررسی اعلام می‌شود.");
      await refresh();
    } catch (caught) {
      setActionError(caught instanceof Error ? caught.message : "رسید ارسال نشد.");
    } finally {
      setUploading(false);
    }
  };

  return (
    <main>
      <header>
        <span className="brand-mark">F</span>
        <div><strong>FlexVPN</strong><small>پرداخت امن سفارش</small></div>
      </header>
      {loading && <section className="panel center">در حال بررسی سفارش…</section>}
      {error && <section className="panel error">{error}</section>}
      {checkout && !error && (
        <>
          <section className="panel status">
            <small>وضعیت فعلی</small>
            <h1>{statusText[checkout.status] || "در حال بررسی"}</h1>
            <p>
              {checkout.status === "expired" || checkout.status === "cancelled"
                ? "برای پرداخت دوباره، در ربات روی «پرداخت» همین سفارش بزنید."
                : "نتیجه فقط بر اساس تأیید سامانه نمایش داده می‌شود."}
            </p>
          </section>
          <section className="panel details">
            <h2>اطلاعات پرداخت</h2>
            <div><span>مبلغ دقیق</span><b>{checkout.exact_amount_toman} تومان</b></div>
            <button onClick={() => void copy(checkout.toman_copy_value)}>کپی مبلغ</button>
            <div><span>{checkout.bank_name}</span><b>{checkout.recipient_name}</b></div>
            <div className="destination"><span>مقصد واریز</span><b dir="ltr">{checkout.destination_copy_value}</b></div>
            <button onClick={() => void copy(checkout.destination_copy_value)}>کپی مقصد</button>
          </section>
          {checkout.normal_receipt_allowed && (
            <section className="panel receipt">
              <h2>ارسال رسید</h2>
              <p>تصویر PNG یا JPEG، یا فایل PDF رسید را انتخاب کنید.</p>
              <label className={uploading ? "disabled" : "primary"}>
                {uploading ? "در حال ارسال…" : "انتخاب و ارسال رسید"}
                <input
                  type="file"
                  accept="image/png,image/jpeg,application/pdf"
                  disabled={uploading}
                  onChange={(event) => {
                    const file = event.target.files?.[0];
                    event.target.value = "";
                    if (file) void submitReceipt(file);
                  }}
                />
              </label>
            </section>
          )}
          {actionError && <section className="panel error">{actionError}</section>}
          <button className="refresh" onClick={() => void recheck()}>بررسی دوباره وضعیت</button>
          {notice && <p className="notice">{notice}</p>}
        </>
      )}
    </main>
  );
}
