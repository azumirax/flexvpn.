"""Persian labels for payment review reasons, shared by Telegram notices and quick review.

The Admin Web keeps the same map in apps/admin/lib/finance.ts; tests keep the two identical.
"""

REVIEW_REASON_LABELS: dict[str, str] = {
    "AMOUNT_MISMATCH": "مبلغ پیامک با مبلغ سفارش برابر نیست",
    "ATTEMPT_EXPIRED": "مهلت پرداخت تمام شده بود",
    "BANK_TIME_AT_CREATION": "واریز در همان دقیقهٔ ثبت سفارش؛ شاید پیش از سفارش بوده",
    "BANK_TIME_AT_DEADLINE": "واریز در دقیقهٔ پایان مهلت و پیامک پس از مهلت رسید",
    "BANK_TIME_INCONSISTENT": "زمان واریز پیامک با زمان دریافت آن هم‌خوان نیست",
    "BANK_TIME_MISSING": "زمان واریز در پیامک بانک نیست",
    "BANK_TIME_OUTSIDE_WINDOW": "زمان واریز خارج از مهلت پرداخت",
    "DESTINATION_AMBIGUOUS": "حساب مقصد مبهم",
    "DEVICE_DISABLED": "گوشی پیامک پیش از بررسی این پیامک توسط مدیر غیرفعال شد",
    "NO_SMS_ROUTE": "کارت این پرداخت مسیر کامل پیامک بانکی ندارد؛ رسید فوراً بررسی دستی می‌شود",
    "DEVICE_OFFLINE": "گوشی پیامک آفلاین شناخته شد (قاعدهٔ قبلی؛ دیگر مانع تأیید نیست)",
    "LATE_CLAIM": "اعلام واریز بعد از پایان مهلت",
    "MANUAL_MODE": "حالت بررسی دستی",
    "MULTIPLE_CANDIDATES": "چند سفارش هم‌زمان با همین مبلغ",
    "NO_CANDIDATE": "سفارش هم‌خوان پیدا نشد",
    "NO_SMS": "پیامک واریز دریافت نشد؛ واریز را مستقیم در حساب بانکی بررسی کنید",
    "NO_VALID_RECEIPT": "رسید به‌موقع ارسال نشده است",
    "ORDER_CLOSED": "سفارش بسته شده بود",
    "PARSER_DRIFT": "الگوی خواندن پیامک معلق است",
    "PARSER_SHADOW_MODE": "الگوی خواندن پیامک در حالت آزمایشی",
    "PLAN_SOLD_OUT": "موجودی پلن تمام شده است",
    "PRIOR_HOLDER_MAY_HAVE_PAID": "خریدار قبلی همین مبلغ ممکن است دیرتر واریز کرده باشد",
    "RECEIPT_LATE": "رسید یا ادعای پرداخت پس از مهلت",
    "RECEIPT_REUSED": "فایل رسید قبلاً برای پرداخت دیگری استفاده شده",
    "RESERVATION_REUSED": "مبلغ رزرو قبلاً استفاده شده (قاعدهٔ قدیمی)",
    "REVIEW_FINALIZED": "بررسی قبلاً بسته شده بود",
    "SENDER_OR_BANK_OFF": "فرستنده یا بانک غیرفعال",
    "SETTLEMENT_BLOCKED": "تسویهٔ خودکار ممکن نشد",
    "SMS_LATE": "پیامک پس از مهلت مجاز رسید",
    "UNSUPPORTED_SMS_FORMAT": "پیامک واریز قابل‌خواندن نیست",
}


def reason_label(code: str) -> str:
    return REVIEW_REASON_LABELS.get(code, code)


# Machine codes of rejected review decisions (payment_review.DecisionConflict, SoldOut,
# ReceiptAlreadyUsed). Admin Web keeps the same texts in apps/admin/lib/permissions.ts.
DECISION_ERRORS: dict[str, str] = {
    "already_decided": "برای این پرداخت قبلاً تصمیم گرفته شده است؛ تصمیم شما اعمال نشد.",
    "amount_mismatch": "مبلغ با پیامک بانکی متفاوت است؛ دلیل پذیرش اختلاف لازم است.",
    "bank_reference_conflict": "این شمارهٔ پیگیری قبلاً روی همین حساب ثبت شده است.",
    "cash_amount_invalid": "مبلغ را به تومان و بدون اعشار وارد کنید.",
    "evidence_consumed": "این پیامک بانکی قبلاً برای پرداخت دیگری استفاده شده است.",
    "evidence_required": "پیامک بانکی مرتبط را انتخاب کنید، یا «بدون پیامک» را با نوشتن دلیل "
    "بررسی مستقیم حساب بانکی انتخاب کنید.",
    "evidence_unavailable": "فقط پیامک واریز واقعی و استفاده‌نشدهٔ همین بررسی قابل انتخاب است.",
    "exact_amount_required": "مبلغ باید دقیقاً برابر مبلغ سفارش باشد؛ برای مبلغ متفاوت "
    "«واریز به کیف پول نقدی» را انتخاب کنید.",
    "order_already_paid": "این سفارش قبلاً با پرداخت دیگری تسویه شده است؛ برای این واریز "
    "«واریز به کیف پول نقدی» یا «رد» را انتخاب کنید.",
    "exclusion_reason_required": "برای کنار گذاشتن رسید تکراری، دلیل (دست‌کم ۱۰ نویسه) لازم است.",
    "plan_sold_out": "موجودی این پلن تمام شده است و سفارش تسویه نشد. موجودی را افزایش دهید و "
    "دوباره تأیید کنید، یا مبلغ را به کیف پول نقدی مشتری واریز کنید.",
    "receipt_already_used": "فایل رسید این پرداخت قبلاً برای پرداخت دیگری استفاده شده است. پس از "
    "بررسی مستقیم حساب بانکی، رسید تکراری را با ذکر دلیل از پنل وب کنار بگذارید.",
    "receipt_not_excludable": "فقط رسیدی که قبلاً برای پرداخت دیگری استفاده شده "
    "قابل کنار گذاشتن است.",
    "receipt_required": "دست‌کم یک رسید استفاده‌نشده لازم است؛ همهٔ رسیدها را نمی‌توان کنار گذاشت.",
    # Reconciliation of a bank credit without a matching invoice (sms_reconciliation).
    "not_unmatched": "این واریز سفارش هم‌مبلغ دارد؛ آن را از بررسی پرداخت همان سفارش "
    "تعیین تکلیف کنید.",
    "not_a_credit": "این پیامک واریز بانکی نیست.",
    "test_evidence": "پیامک آزمایشی هرگز اثر مالی ندارد.",
    "destination_unknown": "کارت مقصد این واریز معلوم نیست؛ "
    "ابتدا اتصال پیامک به کارت را بررسی کنید.",
    "bank_verification_required": "پیش از واریز به کیف پول، واریز را مستقیم در حساب بانکی "
    "پیدا و تأیید کنید.",
    "customer_not_found": "مشتری با این شناسه پیدا نشد یا غیرفعال است.",
}

# One-tap Telegram decisions only (payment_review.quick_decide, Stage 3A). A case one tap
# cannot decide safely fails closed and names the guarded path that can.
QUICK_DECISION_ERRORS: dict[str, str] = {
    "quick_evidence_consumed": "پیامک بانکی هم‌مبلغ این پرداخت قبلاً برای پرداخت دیگری استفاده "
    "شده است؛ ممکن است همان واریز باشد. تأیید یک‌لمسی ممکن نیست؛ از «جزئیات» یا پنل وب، "
    "پس از بررسی مستقیم حساب بانکی تصمیم بگیرید.",
    "quick_evidence_ambiguous": "چند پیامک بانکی هم‌مبلغ یا پیامکی مشترک با سفارش دیگری برای "
    "این پرداخت هست. تأیید یک‌لمسی ممکن نیست؛ از «جزئیات» یا پنل وب پیامک درست را انتخاب کنید.",
    "quick_receipt_missing": "برای این پرداخت رسیدی ثبت نشده است؛ تأیید یک‌لمسی ممکن نیست. از "
    "«جزئیات» یا پنل وب بررسی کنید.",
    "reason_invalid": "دلیل رد باید بین ۳ تا ۵۰۰ نویسه باشد؛ دوباره بنویسید.",
}
