"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  BACK_TO_BOT,
  MANUAL_NOTE,
  RECEIPT_ACCEPT,
  RECEIPT_HINT,
  safeAmountView,
  exactAmountWarning,
  submittedCopy,
} from "./amounts";
import { watchResume } from "./resume";

type Acknowledgement = {
  required: boolean;
  seconds: number;
  remaining_seconds: number;
  acknowledged: boolean;
};

type Checkout = {
  brand_name?: string;
  status: string;
  purpose: string;
  title: string;
  rejection_reason: string | null;
  late_claimed: boolean;
  bank_icon_available: boolean;
  acknowledgement: Acknowledgement;
  bank_name: string;
  destination_kind: string;
  recipient_name: string;
  destination_copy_value: string;
  // The only amount the page uses: rial display, toman equivalent and the copied value.
  payable_amount_rial: number;
  deadline: string;
  server_now: string;
  normal_receipt_allowed: boolean;
  late_payment_applicable: boolean;
  // No bank-SMS approval is possible for this card; the receipt goes straight to an admin.
  manual_verification: boolean;
};

type WebApp = {
  initData?: string;
  ready?: () => void;
  expand?: () => void;
  close?: () => void;
  openTelegramLink?: (url: string) => void;
  onEvent?: (type: string, listener: () => void) => void;
  offEvent?: (type: string, listener: () => void) => void;
  HapticFeedback?: { notificationOccurred?: (kind: "success" | "error" | "warning") => void };
};

const PENDING = ["awaiting_evidence", "evidence_submitted"];

declare global {
  interface Window {
    Telegram?: { WebApp?: WebApp };
  }
}

const PURPOSE: Record<string, string> = {
  purchase: "خرید سرویس",
  renewal: "تمدید سرویس",
  gift: "خرید هدیه",
  topup: "شارژ کیف پول",
};

type Tone = "info" | "ok" | "wait" | "bad";

const STATUS: Record<string, { title: string; tone: Tone; note: string }> = {
  awaiting_evidence: {
    title: "منتظر واریز شما",
    tone: "info",
    note: "مبلغ دقیق را به کارت زیر واریز کنید و سپس رسید را بفرستید.",
  },
  evidence_submitted: {
    title: "رسید دریافت شد",
    tone: "wait",
    note: "پرداخت در حال بررسی است و نتیجه در ربات اطلاع داده می‌شود. نیازی به پرداخت دوباره نیست.",
  },
  accepted: { title: "پرداخت تأیید شد", tone: "ok", note: "نتیجه در ربات هم اطلاع داده شده است." },
  cash_credited: {
    title: "مبلغ به کیف پول واریز شد",
    tone: "ok",
    note: "مبلغ واریزی پس از بررسی به موجودی نقدی کیف پول شما اضافه شد.",
  },
  rejected: { title: "رسید تأیید نشد", tone: "bad", note: "برای پیگیری یا پرداخت دوباره به ربات برگردید یا با پشتیبانی در تماس باشید." },
  expired: { title: "مهلت پرداخت تمام شد", tone: "bad", note: "این مبلغ دیگر برای واریز معتبر نیست." },
  cancelled: { title: "این پرداخت بسته شده است", tone: "bad", note: "برای ادامه به ربات برگردید." },
};

const persian = new Intl.NumberFormat("fa-IR");

function groupDestination(value: string, kind: string): string {
  return kind === "card" && /^\d{16}$/.test(value) ? value.replace(/(\d{4})(?=\d)/g, "$1 ") : value;
}

const timeOfDay = new Intl.DateTimeFormat("fa-IR", {
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hour12: false,
  timeZone: "Asia/Tehran",
});

function clock(seconds: number): string {
  const whole = Math.max(0, Math.floor(seconds));
  const text = `${String(Math.floor(whole / 60)).padStart(2, "0")}:${String(whole % 60).padStart(2, "0")}`;
  return text.replace(/\d/g, (digit) => persian.format(Number(digit)));
}

// The payment session is short-lived; reopening from the bot issues a fresh one for the
// same payment (same amount and deadline while the window is open).
const SESSION_EXPIRED =
  "زمان نشست امن پرداخت تمام شده است. به ربات برگردید و دکمهٔ پرداخت همین سفارش یا شارژ را دوباره بزنید.";

class SessionExpired extends Error {
  constructor() {
    super(SESSION_EXPIRED);
  }
}

async function ensureOk(response: Response, fallback: string): Promise<void> {
  if (response.status === 401) throw new SessionExpired();
  if (!response.ok) throw new Error(await responseError(response, fallback));
}

async function responseError(response: Response, fallback: string): Promise<string> {
  try {
    const payload = (await response.json()) as { error?: string };
    return payload.error || fallback;
  } catch {
    return fallback;
  }
}

function haptic(kind: "success" | "error" | "warning") {
  try {
    window.Telegram?.WebApp?.HapticFeedback?.notificationOccurred?.(kind);
  } catch {}
}

export default function Home() {
  const [checkout, setCheckout] = useState<Checkout | null>(null);
  const [error, setError] = useState("");
  const [toast, setToast] = useState("");
  const [actionError, setActionError] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [offset, setOffset] = useState(0);
  const [now, setNow] = useState(() => Date.now());
  const [readLeft, setReadLeft] = useState(0);
  // Set after this page sent a receipt (normal or late): «پرداخت شما ثبت شد».
  const [submitted, setSubmitted] = useState(false);
  const botName = useRef<string | null>(null);
  // initData is single-use server-side; never exchange it twice (e.g. a re-run effect).
  const launched = useRef(false);
  const fileInput = useRef<HTMLInputElement>(null);

  const refresh = useCallback(async () => {
    const response = await fetch("/api/checkout", { cache: "no-store" });
    await ensureOk(response, "وضعیت پرداخت در دسترس نیست.");
    const next = (await response.json()) as Checkout;
    setOffset(new Date(next.server_now).getTime() - Date.now());
    setCheckout(next);
    if (next.acknowledgement.required && !next.acknowledgement.acknowledged) {
      // The server timer is authoritative; this only paces the button.
      setReadLeft(next.acknowledgement.remaining_seconds);
    }
  }, []);

  useEffect(() => {
    if (launched.current) return;
    launched.current = true;
    const launch = async () => {
      try {
        const webApp = window.Telegram?.WebApp;
        webApp?.ready?.();
        webApp?.expand?.();
        const params = new URLSearchParams(window.location.search);
        const bot = params.get("bot");
        if (bot && /^[A-Za-z0-9_]{5,32}$/.test(bot)) {
          botName.current = bot;
          try {
            sessionStorage.setItem("flexvpn-bot", bot);
          } catch {}
        } else {
          try {
            botName.current = sessionStorage.getItem("flexvpn-bot");
          } catch {}
        }
        const order = params.get("checkout");
        if (!order) {
          await refresh();
          return;
        }
        const initData = webApp?.initData;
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

  // One clock drives the payment countdown and the reading timer.
  useEffect(() => {
    const timer = window.setInterval(() => {
      setNow(Date.now());
      setReadLeft((value) => (value > 0 ? value - 1 : 0));
    }, 1000);
    return () => window.clearInterval(timer);
  }, []);

  // Pending states refresh quietly so a review result appears without user action, and at
  // once (throttled) when the customer returns, e.g. from a banking app (P5-X10). Only the
  // server's verified state is shown; returning to the page proves nothing.
  const checkoutStatus = checkout?.status;
  useEffect(() => {
    if (!checkoutStatus || !PENDING.includes(checkoutStatus)) return;
    const quiet = () =>
      refresh().catch((caught) => {
        if (caught instanceof SessionExpired) setError(caught.message);
      });
    const timer = window.setInterval(() => {
      if (!document.hidden) void quiet();
    }, 20000);
    const stop = watchResume({
      refresh: quiet,
      isVisible: () => !document.hidden,
      windowTarget: window,
      documentTarget: document,
      telegram: window.Telegram?.WebApp,
    });
    return () => {
      window.clearInterval(timer);
      stop();
    };
  }, [checkoutStatus, refresh]);

  const remaining = useMemo(() => {
    if (!checkout) return 0;
    return (new Date(checkout.deadline).getTime() - (now + offset)) / 1000;
  }, [checkout, now, offset]);

  const windowShare = useMemo(() => {
    if (!checkout) return 0;
    const total = (new Date(checkout.deadline).getTime() - new Date(checkout.server_now).getTime()) / 1000;
    return total > 0 ? Math.max(0, Math.min(1, remaining / Math.max(total, remaining))) : 0;
  }, [checkout, remaining]);

  const flash = (message: string) => {
    setToast(message);
    window.setTimeout(() => setToast(""), 2200);
  };

  const copy = async (value: string, label: string) => {
    try {
      await navigator.clipboard.writeText(value);
      haptic("success");
      flash(`${label} کپی شد`);
    } catch {
      flash("کپی خودکار در دسترس نیست؛ مقدار را دستی کپی کنید.");
    }
  };

  const run = async (task: () => Promise<void>) => {
    setBusy(true);
    setActionError("");
    try {
      await task();
    } catch (caught) {
      haptic("error");
      if (caught instanceof SessionExpired) setError(caught.message);
      else setActionError(caught instanceof Error ? caught.message : "انجام نشد؛ دوباره تلاش کنید.");
    } finally {
      setBusy(false);
    }
  };

  const post = async (path: string, fallback: string) => {
    const response = await fetch(path, { method: "POST" });
    await ensureOk(response, fallback);
    return response.json() as Promise<Record<string, unknown>>;
  };

  const acknowledge = () =>
    run(async () => {
      await post("/api/acknowledge", "کمی صبر کنید و دوباره تلاش کنید.");
      await refresh();
    });

  const lateClaim = () =>
    run(async () => {
      await post("/api/late-claim", "مهلت واریز خارج از زمان به پایان رسیده است.");
      await refresh();
    });

  const support = () =>
    run(async () => {
      const result = await post("/api/support", "اتصال به پشتیبانی انجام نشد.");
      const reference = typeof result.reference === "string" ? result.reference : "";
      const webApp = window.Telegram?.WebApp;
      if (botName.current && reference && webApp?.openTelegramLink) {
        webApp.openTelegramLink(`https://t.me/${botName.current}?start=pay_${reference}`);
        webApp.close?.();
      } else {
        flash("به ربات برگردید و از «پشتیبانی» تیکت پرداخت ثبت کنید.");
      }
    });

  const submitReceipt = (file: File, late: boolean) =>
    run(async () => {
      const response = await fetch(late ? "/api/late-receipt" : "/api/receipt", {
        method: "POST",
        headers: {
          "Content-Type": file.type || "application/octet-stream",
          "Idempotency-Key": crypto.randomUUID(),
        },
        body: file,
      });
      await ensureOk(response, "رسید ارسال نشد.");
      haptic("success");
      setSubmitted(true);
      flash("پرداخت شما ثبت شد");
      await refresh();
    });

  const backToBot = () => window.Telegram?.WebApp?.close?.();

  const manual = Boolean(checkout?.manual_verification);
  const base = checkout ? (STATUS[checkout.status] ?? STATUS.evidence_submitted) : null;
  // After a receipt the customer always sees that the payment was recorded, with the status
  // that fits the payment mode; the backend alone decides the outcome.
  const recorded = Boolean(
    checkout &&
      (checkout.status === "evidence_submitted" ||
        (submitted && checkout.status === "expired" && checkout.late_claimed)),
  );
  const status = base && recorded ? { ...base, ...submittedCopy(manual), tone: "wait" as Tone } : base;
  const amount = checkout ? safeAmountView(checkout.payable_amount_rial) : null;
  const gate = Boolean(
    checkout?.normal_receipt_allowed &&
      checkout.acknowledgement.required &&
      !checkout.acknowledgement.acknowledged,
  );
  const showDetails = Boolean(
    checkout &&
      !gate &&
      (["awaiting_evidence", "evidence_submitted"].includes(checkout.status) ||
        (checkout.status === "rejected" && checkout.normal_receipt_allowed)),
  );
  const canUpload = Boolean(checkout?.normal_receipt_allowed && !gate);
  const lateUpload = Boolean(
    checkout?.status === "expired" && checkout.late_claimed && checkout.late_payment_applicable,
  );

  return (
    <main className={canUpload || lateUpload ? "with-action" : undefined}>
      <header className="brand">
        <span className="brand-mark" aria-hidden="true">
          <svg viewBox="0 0 24 24">
            <path d="M12 2 4 5v6c0 5 3.4 9.3 8 11 4.6-1.7 8-6 8-11V5l-8-3Z" />
          </svg>
        </span>
        <div>
          <strong>{checkout?.brand_name ?? "پرداخت"}</strong>
          <small>پرداخت امن کارت‌به‌کارت</small>
        </div>
        {checkout && <span className="chip">{PURPOSE[checkout.purpose] ?? "پرداخت"}</span>}
      </header>

      {loading && (
        <section className="glass skeleton" aria-busy="true">
          <span />
          <span />
          <span />
        </section>
      )}
      {error && (
        <section className="glass state bad" role="alert">
          <h1>پرداخت در دسترس نیست</h1>
          <p>{error}</p>
          <button className="ghost" onClick={backToBot}>بازگشت به ربات</button>
        </section>
      )}

      {checkout && status && !error && (
        <>
          <section className={`glass state ${status.tone}`} aria-live="polite">
            <div className="state-head">
              <span className={`dot ${status.tone}`} aria-hidden="true" />
              <h1>{status.title}</h1>
            </div>
            <p className="title">{checkout.title}</p>
            {manual && !recorded && (
              <p className="manual" role="note">
                {MANUAL_NOTE}
              </p>
            )}
            {status.note && <p>{status.note}</p>}
            {PENDING.includes(checkout.status) && (
              <p className="checked">آخرین بررسی: {timeOfDay.format(new Date(checkout.server_now))}</p>
            )}
            {checkout.status === "rejected" && checkout.rejection_reason && (
              <p className="reason">دلیل: {checkout.rejection_reason}</p>
            )}
            {recorded && (
              <button className="primary" onClick={backToBot}>
                {BACK_TO_BOT}
              </button>
            )}
            {checkout.status === "awaiting_evidence" && remaining > 0 && (
              <div className="countdown" role="timer" aria-label="زمان باقی‌مانده">
                <div className="bar">
                  <span style={{ width: `${windowShare * 100}%` }} />
                </div>
                <b>{clock(remaining)}</b>
              </div>
            )}
          </section>

          {gate && (
            <section className="glass notice">
              <h2>پیش از پرداخت بخوانید</h2>
              <ul>
                <li>{exactAmountWarning(manual)}</li>
                <li>
                  بررسی واریزهای غیردقیق ممکن است <b>تا ۲۴ ساعت</b> طول بکشد.
                </li>
                <li>پس از واریز، {RECEIPT_HINT} را در همین صفحه بفرستید. رسید به‌تنهایی تأیید پرداخت نیست.</li>
                <li>پس از پایان مهلت، به این کارت واریز نکنید.</li>
              </ul>
              <button className="primary" disabled={readLeft > 0 || busy} onClick={() => void acknowledge()}>
                {readLeft > 0 ? `متوجه شدم (${persian.format(readLeft)})` : "متوجه شدم"}
              </button>
            </section>
          )}

          {showDetails && amount && (
            <section className="glass pay">
              <div className="amount">
                <small>مبلغ دقیق قابل واریز</small>
                <b>
                  <bdi>{amount.rial}</bdi> <span>ریال</span>
                </b>
                <small className="equivalent">
                  معادل <bdi>{amount.toman}</bdi> تومان
                </small>
                <button className="copy" onClick={() => void copy(amount.copy, "مبلغ")}>
                  کپی مبلغ
                </button>
              </div>
              <div className="destination">
                <div className="bank">
                  {checkout.bank_icon_available ? (
                    // eslint-disable-next-line @next/next/no-img-element
                    <img src="/api/bank-icon" alt="" width={40} height={40} />
                  ) : (
                    <span className="bank-fallback" aria-hidden="true">
                      <svg viewBox="0 0 24 24">
                        <path d="M3 10h18L12 4 3 10Zm2 2h2v6H5v-6Zm4 0h2v6H9v-6Zm4 0h2v6h-2v-6Zm4 0h2v6h-2v-6ZM3 20h18v2H3v-2Z" />
                      </svg>
                    </span>
                  )}
                  <div>
                    <b>{checkout.bank_name}</b>
                    <small>به نام {checkout.recipient_name}</small>
                  </div>
                </div>
                <button
                  className="number"
                  dir="ltr"
                  onClick={() => void copy(checkout.destination_copy_value, "شماره کارت")}
                >
                  {groupDestination(checkout.destination_copy_value, checkout.destination_kind)}
                  <span>کپی</span>
                </button>
              </div>
            </section>
          )}

          {checkout.status === "expired" && (
            <section className="glass">
              {checkout.late_payment_applicable && !checkout.late_claimed && (
                <>
                  <h2>پیش از پایان مهلت واریز کرده‌اید؟</h2>
                  <p>رسید را برای بررسی دستی بفرستید. این مبلغ دوباره رزرو نمی‌شود و تأیید آن خودکار نیست.</p>
                  <button className="primary" disabled={busy} onClick={() => void lateClaim()}>
                    واریز خارج از زمان
                  </button>
                </>
              )}
              {lateUpload && <p>درخواست واریز خارج از زمان ثبت شد. رسید را با دکمه پایین صفحه بفرستید.</p>}
              <h2>پرداخت جدید</h2>
              <p>برای پرداخت دوباره به ربات برگردید و از وضعیت همین پرداخت، دکمهٔ پرداخت را بزنید تا مبلغ و مهلت تازه بگیرید.</p>
              <button className="ghost" onClick={backToBot}>بازگشت به ربات</button>
            </section>
          )}

          {(checkout.status === "accepted" || checkout.status === "cash_credited") && (
            <section className="glass">
              <button className="primary" onClick={backToBot}>{BACK_TO_BOT}</button>
            </section>
          )}

          {actionError && (
            <section className="glass state bad" role="alert">
              <p>{actionError}</p>
            </section>
          )}

          <div className="links">
            <button className="ghost" disabled={busy} onClick={() => void run(refresh)}>
              بررسی دوباره وضعیت
            </button>
            <button className="ghost" disabled={busy} onClick={() => void support()}>
              مشکل در پرداخت؟ ارتباط با پشتیبانی
            </button>
          </div>

          {(canUpload || lateUpload) && (
            <footer className="action">
              <input
                ref={fileInput}
                type="file"
                accept={RECEIPT_ACCEPT}
                disabled={busy}
                onChange={(event) => {
                  const file = event.target.files?.[0];
                  event.target.value = "";
                  if (file) void submitReceipt(file, lateUpload && !canUpload);
                }}
              />
              <button className="primary" disabled={busy} onClick={() => fileInput.current?.click()}>
                {busy ? "در حال ارسال…" : lateUpload && !canUpload ? "ارسال رسید برای بررسی دستی" : "ارسال رسید واریز"}
              </button>
              <small>{RECEIPT_HINT}</small>
            </footer>
          )}
        </>
      )}
      {toast && (
        <p className="toast" role="status">
          {toast}
        </p>
      )}
    </main>
  );
}
