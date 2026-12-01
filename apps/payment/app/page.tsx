"use client";

import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import {
  ACK_LABEL,
  BACK_TO_BOT,
  MANUAL_NOTE,
  RECEIPT_ACCEPT,
  RECEIPT_HINT,
  grouped,
  latinDigits,
  safeAmountView,
  submittedCopy,
  WARNING_TITLE,
} from "./amounts";
import { displayBrand, visibleText } from "./brand-name";
import { watchDeadline, windowClosing } from "./deadline";
import { watchResume } from "./resume";
import { BrandMark, DotRow, Glyph, Icon, type GlyphName } from "./signal";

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
  platform?: string;
  colorScheme?: "light" | "dark";
  ready?: () => void;
  expand?: () => void;
  close?: () => void;
  isVersionAtLeast?: (version: string) => boolean;
  setHeaderColor?: (color: string) => void;
  setBackgroundColor?: (color: string) => void;
  setBottomBarColor?: (color: string) => void;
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

type Tone = "ok" | "wait" | "bad" | "muted";

type Outcome = { glyph: GlyphName; tone: Tone; title: string; note: string; pill?: string };

// Final and closed states; the open payment («منتظر واریزت هستیم») has its own layout.
const OUTCOME: Record<string, Outcome> = {
  accepted: {
    glyph: "check",
    tone: "ok",
    title: "پرداختت تأیید شد!",
    note: "مبلغ واریزی بررسی و تأیید شد. می‌تونی برای دیدن وضعیت سفارشت به ربات برگردی.",
    pill: "تأییدشده",
  },
  cash_credited: {
    glyph: "check",
    tone: "ok",
    title: "مبلغ به کیف پولت اضافه شد",
    note: "واریزت بررسی شد و مبلغش به موجودی نقدی کیف پولت اضافه شد.",
    pill: "واریزشده به کیف پول",
  },
  rejected: { glyph: "cross", tone: "bad", title: "رسیدی که فرستادی تأیید نشد", note: "", pill: "تأییدنشده" },
  expired: {
    glyph: "clock",
    tone: "muted",
    title: "مهلت پرداخت تموم شد",
    note: "این مبلغ دیگه برای واریز معتبر نیست.",
  },
  cancelled: {
    glyph: "cross",
    tone: "muted",
    title: "این پرداخت بسته شده",
    note: "برای ادامه به ربات برگرد.",
  },
  // Any status this page does not know yet: honest and neutral, the bot has the result.
  unknown: {
    glyph: "hourglass",
    tone: "wait",
    title: "پرداختت در حال بررسیه",
    note: "نتیجه رو توی ربات بهت خبر می‌دیم؛ لازم نیست دوباره واریز کنی.",
  },
};

function groupDestination(value: string, kind: string): string {
  return kind === "card" && /^\d{16}$/.test(value) ? value.replace(/(\d{4})(?=\d)/g, "$1 ") : value;
}

// Latin digits everywhere (spec §1.4): times and timers are ASCII, never fa-IR.
const timeOfDay = new Intl.DateTimeFormat("en-US", {
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hourCycle: "h23",
  timeZone: "Asia/Tehran",
});

function clock(seconds: number): string {
  const whole = Math.max(0, Math.floor(seconds));
  return `${String(Math.floor(whole / 60)).padStart(2, "0")}:${String(whole % 60).padStart(2, "0")}`;
}

const DOT_MINUTES = 20;

function spokenClock(seconds: number): string {
  const whole = Math.max(0, Math.floor(seconds));
  return `${Math.floor(whole / 60)} دقیقه و ${whole % 60} ثانیه`;
}

function fileSize(bytes: number): string {
  return bytes >= 1024 * 1024
    ? `${(bytes / (1024 * 1024)).toFixed(1)} مگابایت`
    : `${grouped(Math.max(1, Math.round(bytes / 1024)))} کیلوبایت`;
}

// Telegram owns the scheme inside Telegram; outside it the system scheme applies (CSS).
const THEME_BG = { light: "#FAF9F6", dark: "#151515" } as const;

function applyTelegramTheme(webApp: WebApp | undefined) {
  if (!webApp || !webApp.platform || webApp.platform === "unknown") return;
  const scheme = webApp.colorScheme === "dark" ? "dark" : "light";
  document.documentElement.dataset.theme = scheme;
  try {
    if (webApp.isVersionAtLeast?.("6.9")) {
      webApp.setHeaderColor?.(THEME_BG[scheme]);
      webApp.setBackgroundColor?.(THEME_BG[scheme]);
    }
    if (webApp.isVersionAtLeast?.("7.10")) webApp.setBottomBarColor?.(THEME_BG[scheme]);
  } catch {}
}

// The payment session is short-lived; reopening from the bot issues a fresh one for the
// same payment (same amount and deadline while the window is open).
const SESSION_EXPIRED =
  "زمان ورود امن به پرداخت تموم شده. به ربات برگرد و دکمهٔ پرداخت همین سفارش یا شارژ رو دوباره بزن.";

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
    return typeof payload.error === "string" && payload.error ? latinDigits(payload.error) : fallback;
  } catch {
    return fallback;
  }
}

// Latin digits on every visible value the backend sends (spec §1.4). Digit shapes only: the
// card number stays the same number, so its copy value is still the exact ASCII digits.
function forDisplay(next: Checkout): Checkout {
  return {
    ...next,
    brand_name: typeof next.brand_name === "string" ? latinDigits(next.brand_name) : next.brand_name,
    title: latinDigits(next.title ?? ""),
    rejection_reason: next.rejection_reason ? latinDigits(next.rejection_reason) : next.rejection_reason,
    bank_name: latinDigits(next.bank_name ?? ""),
    recipient_name: latinDigits(next.recipient_name ?? ""),
    destination_copy_value: latinDigits(next.destination_copy_value ?? ""),
  };
}

function haptic(kind: "success" | "error" | "warning") {
  try {
    window.Telegram?.WebApp?.HapticFeedback?.notificationOccurred?.(kind);
  } catch {}
}

type Copied = "amount" | "card" | null;
type Upload = { kind: string; size: number } | null;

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
  const [copied, setCopied] = useState<Copied>(null);
  const [upload, setUpload] = useState<Upload>(null);
  // Set after this page sent a receipt (normal or late): «رسیدت با موفقیت ثبت شد».
  const [submitted, setSubmitted] = useState(false);
  // A status refresh at the deadline failed; retries continue (watchDeadline).
  const [deadlineTrouble, setDeadlineTrouble] = useState(false);
  const offsetRef = useRef(0);
  const botName = useRef<string | null>(null);
  // initData is single-use server-side; never exchange it twice (e.g. a re-run effect).
  const launched = useRef(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const sheetTitle = useRef<HTMLHeadingElement>(null);
  const slipRef = useRef<HTMLElement>(null);
  const toastTimer = useRef(0);
  const copiedTimer = useRef(0);

  const refresh = useCallback(async () => {
    const response = await fetch("/api/checkout", { cache: "no-store" });
    await ensureOk(response, "وضعیت پرداخت در دسترس نیست.");
    const next = forDisplay((await response.json()) as Checkout);
    const skew = new Date(next.server_now).getTime() - Date.now();
    offsetRef.current = skew;
    setOffset(skew);
    setDeadlineTrouble(false);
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
        if (!initData) throw new Error("این صفحه باید از دکمهٔ پرداخت داخل ربات باز بشه.");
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

  // Follow Telegram's light/dark scheme, live.
  useEffect(() => {
    const webApp = window.Telegram?.WebApp;
    const sync = () => applyTelegramTheme(webApp);
    sync();
    webApp?.onEvent?.("themeChanged", sync);
    return () => webApp?.offEvent?.("themeChanged", sync);
  }, []);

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

  // At the deadline the last server answer may be stale: stop presenting the window as open
  // (`closing`) and ask the server once, retrying with bounded backoff on failure. Started once
  // per deadline value, so a stale or unchanged answer can never cause a refresh loop.
  const deadline = checkout?.deadline;
  const offered = Boolean(checkout && (checkout.normal_receipt_allowed || checkout.status === "awaiting_evidence"));
  useEffect(() => {
    if (!deadline || !offered) return;
    return watchDeadline({
      msUntilDeadline: new Date(deadline).getTime() - (Date.now() + offsetRef.current),
      refresh,
      isFatal: (caught) => caught instanceof SessionExpired,
      onAttemptFailed: (_attempt, caught) => {
        if (caught instanceof SessionExpired) setError(caught.message);
        else setDeadlineTrouble(true);
      },
    });
  }, [deadline, offered, refresh]);
  const closing = Boolean(
    checkout &&
      windowClosing({
        status: checkout.status,
        normal_receipt_allowed: checkout.normal_receipt_allowed,
        remainingSeconds: remaining,
      }),
  );
  // Evaluated at the moment of an action (a file picked after the deadline passed).
  const closedNow = () =>
    Boolean(
      checkout &&
        windowClosing({
          status: checkout.status,
          normal_receipt_allowed: checkout.normal_receipt_allowed,
          remainingSeconds: (new Date(checkout.deadline).getTime() - (Date.now() + offsetRef.current)) / 1000,
        }),
    );

  const flash = (message: string) => {
    setToast(message);
    window.clearTimeout(toastTimer.current);
    toastTimer.current = window.setTimeout(() => setToast(""), 2200);
  };

  const copy = async (value: string, label: string) => {
    try {
      await navigator.clipboard.writeText(value);
      haptic("success");
      setCopied(label === "مبلغ" ? "amount" : "card");
      window.clearTimeout(copiedTimer.current);
      copiedTimer.current = window.setTimeout(() => setCopied(null), 2200);
      flash(`${label} کپی شد`);
    } catch {
      flash("کپی خودکار کار نکرد؛ مقدار رو دستی کپی کن.");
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
      else setActionError(caught instanceof Error ? caught.message : "انجام نشد؛ دوباره امتحان کن.");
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
      try {
        await post("/api/acknowledge", "یه کم صبر کن و دوباره امتحان کن.");
      } catch (caught) {
        // e.g. a fast device clock: re-read the server's remaining time so the button waits again.
        if (!(caught instanceof SessionExpired)) await refresh().catch(() => undefined);
        throw caught;
      }
      await refresh();
    });

  const lateClaim = () =>
    run(async () => {
      await post("/api/late-claim", "مهلت اعلام واریز بعد از پایان مهلت تموم شده.");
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
        flash("به ربات برگرد و از «پشتیبانی» تیکت پرداخت ثبت کن.");
      }
    });

  const submitReceipt = (file: File, late: boolean) =>
    run(async () => {
      setUpload({ kind: (file.type.split("/")[1] || "image").toUpperCase().replace("JPEG", "JPG"), size: file.size });
      try {
        const response = await fetch(late ? "/api/late-receipt" : "/api/receipt", {
          method: "POST",
          headers: {
            "Content-Type": file.type || "application/octet-stream",
            "Idempotency-Key": crypto.randomUUID(),
          },
          body: file,
        });
        await ensureOk(response, "رسیدت ارسال نشد؛ اتصالت رو بررسی کن و دوباره امتحان کن.");
        haptic("success");
        setSubmitted(true);
        flash("رسیدت با موفقیت ثبت شد");
        await refresh();
      } finally {
        setUpload(null);
      }
    });

  const backToBot = () => window.Telegram?.WebApp?.close?.();

  const manual = Boolean(checkout?.manual_verification);
  // After a receipt the customer always sees that the payment was recorded, with the status
  // that fits the payment mode; the backend alone decides the outcome.
  const recorded = Boolean(
    checkout &&
      (checkout.status === "evidence_submitted" ||
        (submitted && checkout.status === "expired" && checkout.late_claimed)),
  );
  const amount = checkout ? safeAmountView(checkout.payable_amount_rial) : null;
  const gate = Boolean(
    !error &&
      !closing &&
      checkout?.normal_receipt_allowed &&
      checkout.acknowledgement.required &&
      !checkout.acknowledgement.acknowledged,
  );
  const showDetails = Boolean(
    checkout &&
      !gate &&
      !closing &&
      (checkout.status === "awaiting_evidence" ||
        (checkout.status === "rejected" && checkout.normal_receipt_allowed)),
  );
  const canUpload = Boolean(checkout?.normal_receipt_allowed && !gate && !closing);
  const lateUpload = Boolean(
    checkout?.status === "expired" && checkout.late_claimed && checkout.late_payment_applicable,
  );
  const lateOnly = lateUpload && !canUpload;
  // The sticky receipt bar is the page's one action while the payment is open; once a receipt
  // is recorded, «برگشت به ربات» leads and another receipt is a quiet secondary option.
  const stickyUpload = (canUpload || lateUpload) && !recorded && !error;
  const open = checkout?.status === "awaiting_evidence";
  const showTimer = Boolean(checkout?.normal_receipt_allowed && remaining > 0 && !recorded);

  // The warning is modal: the page behind is inert and does not scroll; focus moves into the
  // sheet, then to the payment details once the server accepts the acknowledgement.
  const wasGated = useRef(false);
  useEffect(() => {
    if (gate) {
      document.body.style.overflow = "hidden";
      sheetTitle.current?.focus();
    } else {
      document.body.style.overflow = "";
      if (wasGated.current) slipRef.current?.focus();
    }
    wasGated.current = gate;
  }, [gate]);

  const pickReceipt = () => fileInput.current?.click();

  const timer = showTimer && (
    <div
      className={`timer${remaining < 120 ? " low" : ""}`}
      role="timer"
      aria-label={`زمان باقی‌مانده تا پایان مهلت: ${spokenClock(remaining)}`}
    >
      <span className="digits dots" aria-hidden="true">
        {clock(remaining)}
      </span>
      <span className="label" aria-hidden="true">
        تا پایان مهلت واریز
      </span>
      {/* One dot per remaining minute (up to 20): the row drains honestly as time passes. */}
      <DotRow className="dotrow" total={DOT_MINUTES} on={Math.min(DOT_MINUTES, Math.ceil(remaining / 60))} />
    </div>
  );

  const slip = showDetails && checkout && amount && (
    <section className="slip" aria-label="اطلاعات واریز" ref={slipRef} tabIndex={-1}>
      <div className="amount">
        <span className="caption">مبلغ دقیق واریز</span>
        <div className="value">
          <b>
            <bdi>{amount.rial}</bdi>
          </b>
          <span>ریال</span>
        </div>
        <span className="sub">
          معادل <bdi>{amount.toman}</bdi> تومان
        </span>
        <div className="row">
          <button className={`copy${copied === "amount" ? " done" : ""}`} type="button" onClick={() => void copy(amount.copy, "مبلغ")}>
            <Icon name={copied === "amount" ? "check" : "copy"} />
            {copied === "amount" ? "مبلغ کپی شد" : "کپی مبلغ"}
          </button>
        </div>
      </div>
      <div className="perf" aria-hidden="true" />
      <div className="dest">
        <div className="bank">
          <span className="logo">
            {checkout.bank_icon_available ? (
              // eslint-disable-next-line @next/next/no-img-element
              <img src="/api/bank-icon" alt="" width={40} height={40} />
            ) : (
              <Icon name="bank" />
            )}
          </span>
          <div>
            <b>{checkout.bank_name}</b>
            <small>به نام {checkout.recipient_name}</small>
          </div>
        </div>
        <div className="cardno">
          <span
            className={`digits${checkout.destination_copy_value.length > 19 ? " long" : ""}`}
            dir="ltr"
            aria-label={checkout.destination_kind === "card" ? "شماره کارت" : "شماره حساب مقصد"}
          >
            {groupDestination(checkout.destination_copy_value, checkout.destination_kind)}
          </span>
        </div>
        <div className="row">
          <button
            className={`copy${copied === "card" ? " done" : ""}`}
            type="button"
            onClick={() => void copy(checkout.destination_copy_value, "شماره کارت")}
          >
            <Icon name={copied === "card" ? "check" : "copy"} />
            {copied === "card" ? "شماره کارت کپی شد" : "کپی شماره کارت"}
          </button>
        </div>
      </div>
    </section>
  );

  // The deadline passed on screen: the amount and card are no longer presented for a transfer
  // while the server's answer is pending.
  const closingPanel = closing && (
    <div className="closing" role="status">
      <Glyph name="clock" className="closing-mark" />
      <div>
        <b>دیگه به این کارت واریز نکن.</b>
        <p>داریم آخرین وضعیت پرداختت رو بررسی می‌کنیم…</p>
        {deadlineTrouble && (
          <p className="trouble">اتصال برقرار نشد؛ خودمون دوباره امتحان می‌کنیم. «بررسی دوباره وضعیت» رو هم می‌تونی بزنی.</p>
        )}
      </div>
    </div>
  );

  const locked = gate && (
    <div className="locked">
      <span className="bars" aria-hidden="true">
        <i />
        <i />
      </span>
      <span>مبلغ و کارت بعد از «{ACK_LABEL}» نشون داده می‌شه</span>
    </div>
  );

  const alert = actionError && !gate && (
    <p className="alert" role="alert">
      {actionError}
    </p>
  );

  const routes = (
    <nav className="routes" aria-label="کمک">
      <button className="link-btn" type="button" disabled={busy} onClick={() => void run(refresh)}>
        <Icon name="refresh" />
        بررسی دوباره وضعیت
        <Icon name="chev" className="chev" />
      </button>
      <button className="link-btn" type="button" disabled={busy} onClick={() => void support()}>
        <Icon name="chat" />
        مشکل در پرداخت؟ ارتباط با پشتیبانی
        <Icon name="chev" className="chev" />
      </button>
    </nav>
  );

  const outcomeHead = (outcome: Outcome, extra?: ReactNode) => (
    <section className="outcome" aria-live="polite">
      <span className={`tone-${outcome.tone}`}>
        <Glyph name={outcome.glyph} />
      </span>
      <h1>{outcome.title}</h1>
      {outcome.note && <p>{outcome.note}</p>}
      {extra}
    </section>
  );

  const pill = (tone: "ok" | "warn" | "bad", text: string) => <span className={`pill ${tone}`}>{text}</span>;

  let body: ReactNode = null;
  if (checkout && !error) {
    const lastCheck = (
      <span>
        آخرین بررسی: <bdi>{timeOfDay.format(new Date(checkout.server_now))}</bdi>
      </span>
    );
    if (recorded) {
      const copyText = submittedCopy();
      body = (
        <>
          {outcomeHead(
            { glyph: "hourglass", tone: "wait", title: copyText.title, note: "" },
            <>
              <p>
                {copyText.note} <strong>{copyText.reassurance}</strong>
              </p>
              <p className="status-line">
                {pill("warn", copyText.pill)}
                {PENDING.includes(checkout.status) && lastCheck}
              </p>
            </>,
          )}
          {amount && (
            <dl className="facts">
              <dt>مبلغ واریز</dt>
              <dd>
                <bdi>{amount.rial}</bdi> ریال
              </dd>
              <dt>کارت مقصد</dt>
              <dd>
                {checkout.bank_name} · <bdi>•••• {checkout.destination_copy_value.slice(-4)}</bdi>
              </dd>
            </dl>
          )}
          {alert}
          <div className="stack">
            <button className="btn primary block" type="button" onClick={backToBot}>
              {BACK_TO_BOT}
            </button>
            {(canUpload || lateUpload) && (
              <button className="btn secondary block" type="button" disabled={busy} onClick={pickReceipt}>
                {upload ? "در حال ارسال رسید…" : "فرستادن یه رسید دیگه"}
              </button>
            )}
          </div>
          {routes}
        </>
      );
    } else if (open) {
      body = (
        <>
          <div className="head">
            <h1>{closing ? "مهلت واریز تموم شد" : "اطلاعات پرداخت آماده‌ست"}</h1>
            <p>
              {closing
                ? "اگه قبل از پایان مهلت واریز کردی، نگران نباش؛ وضعیتش رو همین الان بررسی می‌کنیم."
                : gate
                  ? "اول نکته‌های پرداخت رو بخون؛ بعد مبلغ دقیق و کارت مقصد نشون داده می‌شه."
                  : "مبلغ رو دقیقاً به کارت زیر واریز کن و بعد عکس رسیدت رو همین‌جا بفرست."}
            </p>
          </div>
          {manual && !closing && (
            <p className="manual-note" role="note">
              {MANUAL_NOTE}
            </p>
          )}
          {timer}
          {closingPanel}
          {locked}
          {slip}
          {!gate && alert}
          {routes}
          <p className="checked">{lastCheck}</p>
        </>
      );
    } else if (checkout.status === "rejected") {
      body = (
        <>
          {outcomeHead(
            OUTCOME.rejected,
            <>
              <p>
                {checkout.rejection_reason ? "دلیلش رو پایین می‌بینی. " : ""}
                {checkout.normal_receipt_allowed
                  ? "اگه مبلغ رو واریز کردی، می‌تونی رسید درست رو دوباره بفرستی یا از پشتیبانی کمک بگیری."
                  : "اگه مبلغ رو واریز کردی، از پشتیبانی کمک بگیر تا پیگیریش کنیم؛ برای ادامه هم می‌تونی به ربات برگردی."}
              </p>
              <p className="status-line">{pill("bad", OUTCOME.rejected.pill ?? "")}</p>
            </>,
          )}
          {checkout.rejection_reason && (
            <div className="reason">
              <small>دلیل</small>
              <p>{checkout.rejection_reason}</p>
            </div>
          )}
          {checkout.normal_receipt_allowed ? (
            <>
              {timer}
              {closingPanel}
              {locked}
              {slip}
              {alert}
              {routes}
            </>
          ) : (
            <>
              {alert}
              <div className="stack">
                <button className="btn primary block" type="button" disabled={busy} onClick={() => void support()}>
                  <Icon name="chat" />
                  ارتباط با پشتیبانی
                </button>
                <button className="btn secondary block" type="button" onClick={backToBot}>
                  {BACK_TO_BOT}
                </button>
              </div>
            </>
          )}
        </>
      );
    } else if (checkout.status === "expired") {
      body = (
        <>
          {outcomeHead(
            OUTCOME.expired,
            <p>
              <strong>به این کارت واریز نکن.</strong>
            </p>,
          )}
          {checkout.late_payment_applicable && !checkout.late_claimed && (
            <section className="part">
              <h2>قبل از تموم شدن مهلت واریز کردی؟</h2>
              <p>عکس رسیدت رو بفرست تا دستی بررسی بشه. این مبلغ دوباره رزرو نمی‌شه و تأییدش خودکار نیست.</p>
              <button className="btn secondary block" type="button" disabled={busy} onClick={() => void lateClaim()}>
                واریز بعد از پایان مهلت
              </button>
            </section>
          )}
          {lateUpload && (
            <section className="part">
              <h2>اعلام واریز بعد از پایان مهلت ثبت شد</h2>
              <p>عکس رسیدت رو با دکمهٔ پایین صفحه بفرست تا دستی بررسی بشه؛ نتیجه رو توی ربات بهت خبر می‌دیم.</p>
            </section>
          )}
          <section className="part">
            <h2>پرداخت جدید</h2>
            <p>اگه هنوز واریز نکردی، به ربات برگرد و از وضعیت همین پرداخت دکمهٔ پرداخت رو بزن تا مبلغ و مهلت تازه بگیری.</p>
            <button className={`btn ${lateUpload ? "secondary" : "primary"} block`} type="button" onClick={backToBot}>
              {BACK_TO_BOT}
            </button>
          </section>
          {alert}
          {routes}
        </>
      );
    } else {
      const outcome = OUTCOME[checkout.status] ?? OUTCOME.unknown;
      const done = checkout.status === "accepted" || checkout.status === "cash_credited";
      body = (
        <>
          {outcomeHead(
            checkout.status === "accepted" && checkout.purpose === "topup"
              ? { ...outcome, note: "مبلغ واریزی بررسی و تأیید شد. می‌تونی برای دیدن موجودی کیف پولت به ربات برگردی." }
              : outcome,
            outcome.pill && <p className="status-line">{pill("ok", outcome.pill)}</p>,
          )}
          {done && (
            <dl className="facts">
              <dt>برای</dt>
              <dd>{PURPOSE[checkout.purpose] ?? visibleText(checkout.title)}</dd>
              {amount && (
                <>
                  <dt>مبلغ</dt>
                  <dd>
                    <bdi>{amount.rial}</bdi> ریال
                  </dd>
                </>
              )}
            </dl>
          )}
          {alert}
          <button className="btn primary block" type="button" onClick={backToBot}>
            {BACK_TO_BOT}
          </button>
          {routes}
        </>
      );
    }
  }

  const waiting = readLeft > 0;
  const ackSeconds = Math.max(1, checkout?.acknowledgement.seconds ?? 1);
  const ackDots = Math.min(ackSeconds, 10);

  return (
    <>
      <main
        className={`pay${stickyUpload ? " with-action" : ""}`}
        inert={gate}
        aria-hidden={gate || undefined}
        aria-busy={loading || undefined}
      >
        <header className="brandbar">
          <BrandMark />
          <strong>{displayBrand(checkout?.brand_name)}</strong>
          {checkout && <span className="purpose">{PURPOSE[checkout.purpose] ?? "پرداخت"}</span>}
        </header>

        {loading && (
          <div className="skeleton">
            <span className="sr">در حال باز کردن پرداخت…</span>
            <i />
            <i />
            <i className="block" />
            <i className="slab" />
          </div>
        )}

        {error &&
          outcomeHead(
            { glyph: "cross", tone: "bad", title: "پرداخت در دسترس نیست", note: error },
            <button className="btn secondary block" type="button" onClick={backToBot}>
              {BACK_TO_BOT}
            </button>,
          )}

        {body}
      </main>

      {gate && checkout && (
        <>
          <div className="scrim" aria-hidden="true" />
          <section className="sheet" role="dialog" aria-modal="true" aria-labelledby="warn-title">
            <div className="sheet-head">
              <Glyph name="bang" className="warn-mark" />
              <h2 id="warn-title" ref={sheetTitle} tabIndex={-1}>
                {WARNING_TITLE}
              </h2>
            </div>
            <ul>
              <li>
                برای اینکه پرداختت راحت‌تر بررسی بشه، <strong>مبلغ رو دقیقاً همون‌طور که نوشته شده واریز کن.</strong>
              </li>
              <li>
                اگه مبلغ متفاوت باشه، بررسی ممکنه{" "}
                <strong>
                  تا <bdi>24</bdi> ساعت
                </strong>{" "}
                زمان ببره.
              </li>
              <li>
                <strong>بعد از واریز، عکس رسید رو همین‌جا بفرست.</strong> رسیدت ثبت می‌شه و نتیجه بررسی رو توی ربات
                بهت خبر می‌دیم.
              </li>
              <li>
                ارسال رسید به معنی تأیید نهایی نیست. <strong>بعد از تموم‌شدن مهلت هم به این کارت واریز نکن.</strong>
              </li>
            </ul>
            {actionError && (
              <p className="alert" role="alert">
                {actionError}
              </p>
            )}
            <div className="ack">
              <button
                className="btn primary"
                type="button"
                aria-disabled={waiting || busy}
                aria-describedby="ack-wait"
                onClick={() => {
                  if (!waiting && !busy) void acknowledge();
                }}
              >
                {busy ? "یه لحظه…" : ACK_LABEL}
                {waiting && (
                  <span className="count" aria-hidden="true">
                    {readLeft}
                  </span>
                )}
              </button>
              <p className="hint" id="ack-wait">
                {waiting ? (
                  <>
                    <DotRow
                      className="progress"
                      total={ackDots}
                      on={Math.round(((ackSeconds - readLeft) / ackSeconds) * ackDots)}
                    />
                    <span>
                      دکمه تا <bdi>{readLeft}</bdi> ثانیهٔ دیگه فعال می‌شه
                    </span>
                  </>
                ) : (
                  <span>بعدش مبلغ و شماره کارت رو می‌بینی.</span>
                )}
              </p>
            </div>
          </section>
        </>
      )}

      {(canUpload || lateUpload) && (
        <input
          ref={fileInput}
          className="file"
          type="file"
          accept={RECEIPT_ACCEPT}
          disabled={busy}
          tabIndex={-1}
          aria-hidden="true"
          onChange={(event) => {
            const file = event.target.files?.[0];
            event.target.value = "";
            if (!file) return;
            // The window may have closed while the picker was open: never send a normal receipt
            // on stale eligibility; ask the server instead (late receipts are unaffected).
            if (!lateOnly && closedNow()) {
              flash("مهلت واریز تموم شد؛ داریم وضعیت رو بررسی می‌کنیم.");
              void run(refresh);
              return;
            }
            void submitReceipt(file, lateOnly);
          }}
        />
      )}

      {stickyUpload && (
        <footer className="action">
          <div>
            {upload ? (
              <>
                <div className="sending" role="status">
                  <span className="thumb" aria-hidden="true">
                    <i />
                    <i />
                    <i />
                    <i />
                  </span>
                  <span className="meta">
                    <b>در حال ارسال رسید…</b>
                    <span>
                      تصویر رسید · <bdi>{upload.kind}</bdi> · <bdi>{fileSize(upload.size)}</bdi>
                    </span>
                  </span>
                  <DotRow className="loader" total={3} on={0} />
                </div>
                <button className="btn primary block" type="button" aria-disabled="true">
                  در حال ارسال…
                </button>
              </>
            ) : (
              <>
                <button className="btn primary block" type="button" disabled={busy} onClick={pickReceipt}>
                  <Icon name="upload" />
                  {lateOnly ? "ارسال رسید برای بررسی دستی" : "ارسال رسید واریز"}
                </button>
                <small>{RECEIPT_HINT}</small>
              </>
            )}
          </div>
        </footer>
      )}

      {toast && (
        <p className={`toast${stickyUpload ? " lifted" : ""}`} role="status">
          {toast}
        </p>
      )}
    </>
  );
}
