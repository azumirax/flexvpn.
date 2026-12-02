// Persian labels for permission codes (presentation only; the backend owns the registry).

export const PERMISSION_LABELS: Record<string, string> = {
  "users.read": "مشاهدهٔ کاربران", "users.manage": "مدیریت کاربران", "users.block": "مسدودسازی کاربران",
  "subscriptions.read": "مشاهدهٔ سرویس‌ها", "subscriptions.manage": "مدیریت سرویس‌ها و ساخت سرویس رایگان",
  "subscriptions.manual_free": "ساخت سرویس رایگان از ربات تلگرام",
  "catalog.read": "مشاهدهٔ دسته‌ها و پلن‌ها", "catalog.manage": "مدیریت دسته‌ها و پلن‌ها",
  "pricing.read": "مشاهدهٔ قیمت‌ها", "pricing.manage": "انتشار قیمت و نسخهٔ پلن",
  "inventory.read": "مشاهدهٔ موجودی", "inventory.manage": "مدیریت موجودی",
  "providers.read": "مشاهدهٔ سرویس‌دهنده", "providers.manage": "مدیریت سرویس‌دهنده و پروفایل",
  "trials.read": "مشاهدهٔ تست‌ها", "trials.manage": "مدیریت تست‌های رایگان و فعال‌سازی مجدد آن‌ها",
  "admins.read": "مشاهدهٔ ادمین‌ها", "admins.manage": "مدیریت ادمین‌ها",
  "roles.read": "مشاهدهٔ نقش‌ها", "roles.manage": "مدیریت نقش‌ها",
  "audit.read": "مشاهدهٔ سوابق فعالیت‌ها",
  "orders.read": "مشاهدهٔ سفارش‌ها", "resellers.read": "مشاهدهٔ نمایندگان و قیمت ویژه",
  "resellers.manage": "مدیریت نمایندگان و قیمت ویژه",
  "payment_review.read": "مشاهدهٔ بررسی پرداخت", "payment_review.accept": "تأیید پرداخت",
  "payment_review.reject": "رد پرداخت", "payment_review.cash_credit": "شارژ نقدی",
  "sms.read": "مشاهدهٔ پیامک", "sms.manage": "مدیریت پیامک", "parsers.manage": "مدیریت الگوی خواندن پیامک بانک",
  "payments.manage": "مدیریت پرداخت", "wallet_admin.read": "مشاهدهٔ کیف پول",
  "wallet_admin.adjust": "تعدیل کیف پول", "discounts.read": "مشاهدهٔ تخفیف‌ها",
  "discounts.manage": "مدیریت تخفیف‌ها", "promotional.read": "مشاهدهٔ اعتبار هدیه",
  "promotional.grant": "اعطای اعتبار هدیه", "referral.read": "مشاهدهٔ معرفی", "referral.manage": "مدیریت معرفی",
  "broadcasts.manage": "پیام همگانی", "channels.manage": "کانال‌ها", "guides.manage": "راهنماها",
  "support.manage": "تنظیمات پشتیبانی", "support_tickets.read": "مشاهدهٔ تیکت‌ها",
  "support_tickets.manage": "مدیریت تیکت‌ها", "gifts.read": "مشاهدهٔ هدیه‌ها",
  "auto_renew.read": "مشاهدهٔ تمدید خودکار", "auto_renew.manage": "مدیریت تمدید خودکار",
  "notification_settings.read": "مشاهدهٔ اعلان‌ها", "notification_settings.manage": "مدیریت اعلان‌ها",
  "bot_appearance.manage": "ظاهر ربات",
  "business_dashboard.read": "داشبورد کسب‌وکار و گزارش فروش", "reports.export": "خروجی گرفتن از گزارش‌ها",
  "backups.read": "مشاهدهٔ وضعیت پشتیبان‌گیری", "backups.manage": "مدیریت و دانلود پشتیبان",
  "backups.restore": "اعتبارسنجی پشتیبان برای بازیابی", "maintenance.manage": "حالت نگهداری ربات",
  "content.manage": "متن‌ها و بنرهای ربات",
  "wallet_settings.manage": "تنظیمات شارژ و پاداش کیف پول",
  "branding.manage": "برند فروشگاه (نام تجاری این نصب)",
};

export function permissionLabel(code: string): string {
  return PERMISSION_LABELS[code] ?? code;
}

export type Scope = "global" | "own";

export interface RegistryItem { code: string; scopable: boolean }
export interface GrantHolder { is_owner: boolean; permissions: string[]; scopes?: Record<string, string> }

// R10 (Issue #78): the widest scope this admin may grant for a code, or null when the code is
// not theirs to grant. A code held only as "own" (the admin's own account) is granted as "own"
// (scopable codes only). The backend (`_holds`) still refuses any escalation; this only picks what is allowed.
export function grantableScope(holder: GrantHolder, item: RegistryItem): Scope | null {
  if (holder.is_owner) return "global";
  const held = holder.scopes?.[item.code];
  if (held === "global") return "global";
  if (held === "own") return item.scopable ? "own" : null;
  if (!holder.permissions.includes(item.code)) return null;
  return item.scopable ? "own" : "global";
}

// «انتخاب همه»: adds every grantable code of `items` with its grantable scope; codes already
// picked keep the scope chosen for them.
export function selectAllGrants(holder: GrantHolder, items: RegistryItem[], picked: Record<string, string>): Record<string, string> {
  const next = { ...picked };
  for (const item of items) {
    const scope = grantableScope(holder, item);
    if (scope !== null && !(item.code in next)) next[item.code] = scope;
  }
  return next;
}

// «لغو همه»: removes every code of `items` from the selection.
export function clearGrants(items: RegistryItem[], picked: Record<string, string>): Record<string, string> {
  const next = { ...picked };
  for (const item of items) delete next[item.code];
  return next;
}

export function selectedCount(picked: Record<string, string>, items: RegistryItem[]): string {
  const total = items.length;
  const chosen = items.filter((item) => item.code in picked).length;
  return `${chosen.toLocaleString("fa-IR-u-nu-latn")} مجوز از ${total.toLocaleString("fa-IR-u-nu-latn")} انتخاب شده`;
}

export function scopeLabel(scope: string): string {
  return scope === "own" ? "فقط حساب خود ادمین" : "همهٔ کاربران";
}

export const SCOPE_HELP =
  "«همهٔ کاربران» یعنی برای هر مشتری؛ «فقط حساب خود ادمین» یعنی ادمین فقط برای حساب تلگرام خودش سرویس رایگان می‌سازد.";

// Management errors the backend may report as short codes → Persian messages.
const MESSAGES: Record<string, string> = {
  stale: "اطلاعات در این فاصله تغییر کرده است. صفحه را تازه کنید و دوباره تلاش کنید.",
  not_found: "مورد درخواستی پیدا نشد.",
  forbidden: "برای این کار دسترسی ندارید.",
  exceeds_authority: "شما نمی‌توانید دسترسی بیش از دسترسی خودتان بدهید یا ادمین قوی‌تر از خودتان را مدیریت کنید.",
  owner_protected: "حساب مالک سامانه قابل تغییر نیست.",
  owner_role_protected: "نقش مالک سامانه قابل ایجاد یا ویرایش نیست.",
  self_change: "تغییر حساب خودتان از اینجا ممکن نیست؛ از ادمین دیگری بخواهید.",
  already_admin: "این کاربر قبلاً ادمین شده است.",
  name_taken: "این نام قبلاً استفاده شده است.",
  scope_not_applicable: "این دسترسی فقط به‌صورت «همهٔ کاربران» قابل تعریف است.",
  duplicate_permission: "یک دسترسی دو بار انتخاب شده است.",
  identity_inactive: "حساب این کاربر غیرفعال است.",
  unavailable: "این عملیات در وضعیت فعلی ممکن نیست.",
  report_recipient_not_allowed: "این مدیر فعال نیست یا اجازهٔ دیدن داشبورد کسب‌وکار را ندارد و گزارش برایش فرستاده نمی‌شود.",
  expense_month_changed: "ماه جدید شروع شده است؛ هزینه‌ها برای ماه قبل ذخیره نشدند. فرم ماه جدید را پر کنید.",
  conflict: "این عملیات با اطلاعات موجود هم‌خوان نیست.",
  invalid: "اطلاعات واردشده معتبر نیست.",
  // Issue #93: a new visible name or text that names the project is refused by the backend.
  internal_name: "این نام یا متن، نام داخلی پروژه را دارد و در بخش‌های قابل‌مشاهده مجاز نیست. نام تجاری خود فروشگاه را بنویسید؛ در متن‌های ربات از {{brand}} و در قالب اعلان‌ها از {brand} استفاده کنید.",
  reseller_price_above_list: "قیمت نماینده نمی‌تواند از قیمت عادی همان نسخهٔ پلن بیشتر باشد.",
  reseller_discount_unavailable: "کد تخفیف روی قیمت ویژهٔ نمایندگان اعمال نمی‌شود.",
  ticket_closed: "این تیکت بسته شده است؛ برای پاسخ ابتدا آن را دوباره باز کنید.",
  attachment_rejected: "فایل پذیرفته نشد. فقط تصویر JPEG/PNG/WebP یا PDF تا 10 مگابایت مجاز است.",
  idempotency_conflict: "این درخواست با درخواست قبلی هم‌خوان نیست. صفحه را تازه کنید.",
  in_progress: "درخواست قبلی هنوز در حال انجام است. چند لحظه بعد دوباره بررسی کنید.",
  mandatory_template: "این اعلان اجباری است و غیرفعال نمی‌شود.",
  invalid_placeholder: "متن شامل متغیر یا قالب‌بندی غیرمجاز است.",
  busy: "درخواست قبلی هنوز در حال انجام است.",
  export_too_large: "تعداد ردیف‌ها از سقف خروجی بیشتر است؛ بازهٔ تاریخ را کوچک‌تر کنید.",
  asset_type_unsupported: "فقط تصویر PNG، JPEG یا WebP پذیرفته می‌شود.",
  asset_too_large: "حجم تصویر بیش از حد مجاز است.",
  asset_dimensions_invalid: "ابعاد تصویر مناسب نیست.",
  asset_in_use: "این تصویر در حال استفاده است؛ اول جایگزینش کنید.",
  asset_unavailable: "این تصویر برای این کار قابل استفاده نیست.",
  confirmation_mismatch: "نام فایل واردشده با پشتیبان انتخاب‌شده یکسان نیست.",
  insufficient_space: "فضای دیسک برای پشتیبان‌گیری کافی نیست.",
  // Provider (PasarGuard) failures relayed with their machine code.
  auth_configuration: "پنل پاسارگارد ورود را نپذیرفت یا تنظیمات سرور با این اتصال یکی نیست. نشانی اتصال باید دقیقاً همان نشانی ثبت‌شده با فرمان «config set-pasarguard» در مدیر سرور باشد و کلید API روی سرور معتبر باشد.",
  timeout: "پنل سرویس‌دهنده در زمان مجاز پاسخ نداد. اتصال سرور به پنل را بررسی و دوباره تلاش کنید.",
  network: "سرور به پنل سرویس‌دهنده دسترسی ندارد (شبکه، DNS یا گواهی HTTPS). دوباره تلاش کنید.",
  provider_unavailable: "پنل سرویس‌دهنده در دسترس نیست یا خطای داخلی داد.",
  malformed_response: "پاسخ پنل سرویس‌دهنده قابل اعتماد نبود؛ نسخهٔ پنل را بررسی کنید.",
  retryable_read: "خواندن از پنل موقتاً ممکن نشد؛ کمی بعد دوباره تلاش کنید.",
  unsupported: "این کار با قرارداد پنل انجام‌پذیر نیست. «بررسی سازگاری API» را بزنید تا علت دقیق دیده شود.",
  // Issue #83: one specific, sanitized cause per provider failure (never panel text or keys).
  missing_scope: "کلید API پنل برای این بخش مجوز ندارد (403). مجوز کلید را در پاسارگارد بررسی کنید؛ محدودیت کلید دور زده نمی‌شود.",
  permission_denied: "کلید API پنل برای این کار مجوز ندارد. مجوزهای کلید را در پاسارگارد بررسی کنید.",
  schema_incompatible: "ساختار پاسخ پنل با قرارداد یکی نیست (احتمالاً پس از به‌روزرسانی پاسارگارد). برای حفظ امنیت از آن استفاده نشد.",
  unexpected_status: "پنل پاسخ غیرمنتظره داد (مثلاً تغییر مسیر یا درخواست نامعتبر). نشانی پنل و پراکسی جلوی آن را بررسی کنید.",
  endpoint_not_found: "این بخش API در پنل پیدا نشد (404). نسخهٔ پنل یا نشانی آن را بررسی کنید.",
  identity_mismatch: "حساب نمونهٔ پنل با اطلاعات ثبت‌شده در ربات یکی نیست؛ چیزی تغییر داده نشد.",
  rate_limited: "پنل یا پراکسی جلوی آن محدودیت تعداد درخواست اعمال کرد (429)؛ کمی بعد دوباره تلاش کنید. بررسی خودکار هم با فاصله تکرار می‌شود.",
  panel_unreachable: "پنل در دسترس نبود یا پاسخ نداد (شبکه، DNS، گواهی HTTPS یا خطای داخلی). این به‌معنای ناسازگاری نیست؛ دوباره تلاش کنید.",
  version_changed: "نسخهٔ گزارش‌شدهٔ پنل تغییر کرده است؛ نتایج قبلی تا بررسی دوباره قدیمی حساب می‌شوند.",
  capability_restricted: "این عملیات روی همین پنل پس از یک خطای واقعی موقتاً متوقف است؛ درخواستی فرستاده نشد. سایر عملیات و پنل‌ها عادی کار می‌کنند.",
  capability_not_restricted: "این عملیات محدود نیست؛ چیزی برای برداشتن وجود ندارد.",
  unknown_capability: "عملیات انتخاب‌شده شناخته‌شده نیست.",
  compatibility_check_in_progress: "بررسی سازگاری این اتصال در حال انجام است؛ چند لحظه بعد صفحه را تازه کنید.",
  compatibility_check_too_soon: "این اتصال همین الان بررسی شد؛ نتیجهٔ فعلی معتبر است. کمی بعد دوباره تلاش کنید.",
  provider_configuration_changed: "تنظیمات اتصال در حین بررسی تغییر کرد؛ نتیجه ذخیره نشد. دوباره بررسی کنید.",
  // Payment review decisions (same texts as backend flexvpn/payment_reasons.py DECISION_ERRORS).
  already_decided: "برای این پرداخت قبلاً تصمیم گرفته شده است؛ تصمیم شما اعمال نشد.",
  amount_mismatch: "مبلغ با پیامک بانکی متفاوت است؛ دلیل پذیرش اختلاف لازم است.",
  bank_reference_conflict: "این شمارهٔ پیگیری قبلاً روی همین حساب ثبت شده است.",
  cash_amount_invalid: "مبلغ را به تومان و بدون اعشار وارد کنید.",
  evidence_consumed: "این پیامک بانکی قبلاً برای پرداخت دیگری استفاده شده است.",
  evidence_required: "پیامک بانکی مرتبط را انتخاب کنید، یا «بدون پیامک» را با نوشتن دلیل بررسی مستقیم حساب بانکی انتخاب کنید.",
  evidence_unavailable: "فقط پیامک واریز واقعی و استفاده‌نشدهٔ همین بررسی قابل انتخاب است.",
  exact_amount_required: "مبلغ باید دقیقاً برابر مبلغ سفارش باشد؛ برای مبلغ متفاوت «واریز به کیف پول نقدی» را انتخاب کنید.",
  // Byte-identical to backend payment_reasons.DECISION_ERRORS (tests/test_payment_decisions.py);
  // the display layer (components/latin-digits.tsx) shows its digits as 0-9.
  exclusion_reason_required: "برای کنار گذاشتن رسید تکراری، دلیل (دست‌کم ۱۰ نویسه) لازم است.", // backend-exact
  order_already_paid: "این سفارش قبلاً با پرداخت دیگری تسویه شده است؛ برای این واریز «واریز به کیف پول نقدی» یا «رد» را انتخاب کنید.",
  plan_sold_out: "موجودی این پلن تمام شده است و سفارش تسویه نشد. موجودی را افزایش دهید و دوباره تأیید کنید، یا مبلغ را به کیف پول نقدی مشتری واریز کنید.",
  receipt_already_used: "فایل رسید این پرداخت قبلاً برای پرداخت دیگری استفاده شده است. پس از بررسی مستقیم حساب بانکی، رسید تکراری را با ذکر دلیل از پنل وب کنار بگذارید.",
  receipt_not_excludable: "فقط رسیدی که قبلاً برای پرداخت دیگری استفاده شده قابل کنار گذاشتن است.",
  receipt_required: "دست‌کم یک رسید استفاده‌نشده لازم است؛ همهٔ رسیدها را نمی‌توان کنار گذاشت.",
  not_unmatched: "این واریز سفارش هم‌مبلغ دارد؛ آن را از بررسی پرداخت همان سفارش تعیین تکلیف کنید.",
  not_a_credit: "این پیامک واریز بانکی نیست.",
  test_evidence: "پیامک آزمایشی هرگز اثر مالی ندارد.",
  destination_unknown: "کارت مقصد این واریز معلوم نیست؛ ابتدا اتصال پیامک به کارت را بررسی کنید.",
  bank_verification_required: "پیش از واریز به کیف پول، واریز را مستقیم در حساب بانکی پیدا و تأیید کنید.",
  customer_not_found: "مشتری با این شناسه پیدا نشد یا غیرفعال است.",
  decision_unavailable: "این تصمیم در وضعیت فعلی قابل اعمال نیست؛ بررسی را تازه کنید.",
  unchanged: "این مورد از قبل در همین وضعیت است؛ صفحه را تازه کنید.",
  already_stopped: "این ارسال همگانی قبلاً متوقف شده است.",
  remove_exceeds_available: "بیش از موجودی قابل‌فروش نمی‌توان کم کرد؛ واحدهای رزروشده و فروخته‌شده دست نمی‌خورند.",
  // Cards and SMS routes (G1, G2; Stage 6 items 1–3).
  card_format: "شمارهٔ کارت باید دقیقاً 16 رقم باشد (شمارهٔ موبایل، حساب یا شبا پذیرفته نمی‌شود).",
  card_checksum: "رقم کنترل شمارهٔ کارت درست نیست؛ شماره را دوباره بررسی کنید.",
  same_number: "این همان شمارهٔ کارت فعلی است؛ برای تغییر نام صاحب کارت از «اصلاح نام صاحب کارت» استفاده کنید.",
  already_replaced: "این کارت قبلاً جایگزین شده است.",
  destination_exists: "کارتی با این شماره از قبل ثبت شده است.",
  sms_format_conflict: "این بانک از قبل قالب پیامک دیگری دارد و کارت ثبت نشد. قالب پیامک بانک را فقط از بخش «قالب‌ها و فرستنده‌ها» تغییر دهید.",
  destination_receiving: "کارت قبلی هنوز ممکن است پرداخت دریافت کند (پرداخت باز، مهلت پیامک، واریز بعد از پایان مهلت یا بررسی تصمیم‌نگرفته). ابتدا پرداخت جدید روی آن را متوقف کنید، بررسی‌های بازش را تعیین تکلیف کنید و پس از پایان پرداخت‌هایش دوباره تلاش کنید.",
  mapping_bank_mismatch: "کارت مقصد باید از همان بانک باشد.",
  details_unavailable: "مشخصات ذخیره‌شدهٔ این کارت قابل خواندن نیست؛ با پشتیبانی فنی تماس بگیرید.",
  move_required: "برای کارت دیگر فقط «انتقال» ممکن است، نه کپی.",
  mapping_conflict: "اتصال فعال دیگری همین حساب را روی همین گوشی و سیم‌کارت به کارت دیگری می‌برد؛ ابتدا آن را غیرفعال کنید.",
  destination_replaced: "این کارت جایگزین شده و دیگر مقصد پیامک نمی‌شود.",
  // Issue #78: delete, archive and restore (spec §6.4).
  destination_archived: "این کارت در بایگانی است؛ برای استفادهٔ دوباره ابتدا آن را از بایگانی بازیابی کنید.",
  device_archived: "این گوشی در بایگانی است؛ آن را با «ثبت دوباره با کلید جدید» برگردانید.",
  mapping_archived: "این اتصال بایگانی است؛ برای بازیابی، همان کارت، گوشی، سیم و حساب را دوباره ثبت کنید.",
  parser_shadow_required: "الگوی خواندن پیامک بایگانی‌شده فقط در حالت «آزمایشی» یا «خاموش» برمی‌گردد.",
  signing_key_reused: "کلید جدید باید با کلید قبلی گوشی فرق داشته باشد.",
  removal_dependency: "این مورد سابقه‌ای دارد که حذفش را ناممکن می‌کند؛ صفحه را تازه کنید تا گزینهٔ بایگانی پیشنهاد شود.",
  already_archived: "این مورد از قبل بایگانی است.",
  not_archived: "این مورد در بایگانی نیست.",
  // G4 roles and R11 admins (Issue #78).
  role_assigned: "این نقش هنوز به ادمینی داده شده است؛ ابتدا نقش را از آن ادمین‌ها بگیرید.",
  role_archived: "این نقش بایگانی است و قابل انتخاب نیست.",
  admin_removed: "این ادمین حذف شده است؛ برای برگرداندن، او را از «افزودن ادمین» دوباره با نقش‌های جدید اضافه کنید.",
  // Issue #78 R9: PasarGuard connections, cutover and delivery review.
  panel_identity_unproven: "این پنل همان پنل قبلی تشخیص داده نشد؛ اگر پنل جدید است از «افزودن اتصال دیگر (پنل جدید)» استفاده کنید.",
  slot_origin_mismatch: "آدرس واردشده با آدرس ذخیره‌شده برای این اسلات روی سرور یکی نیست؛ ابتدا روی سرور آن را با فرمان config set-pasarguard در مدیر سرور تنظیم کنید.",
  endpoint_change_requires_verification: "نشانی اتصالی که سرویس یا گروه دارد فقط با «تغییر آدرس پنل» و بررسی همان‌بودن پنل عوض می‌شود.",
  secret_slot_in_use: "این اسلات کلید را اتصال فعال دیگری استفاده می‌کند؛ برای هر پنل اسلات جداگانه‌ای روی سرور تنظیم کنید.",
  secret_slot_unconfigured: "اسلات کلید این پنل روی سرور تنظیم نشده است.",
  // Issue #110: addresses that recognize customers' subscription links.
  subscription_base_invalid: "نشانی پایهٔ اشتراک معتبر نیست؛ مثلاً https://sub.example.com:2096/sub/ — بدون نام کاربری، پارامتر، # یا نویسهٔ کدشده.",
  subscription_base_overlap: "این نشانی با نشانی دیگری (در همین اتصال یا اتصال دیگر) هم‌پوشانی دارد و تشخیص لینک را مبهم می‌کند.",
  connection_not_primary: "این پنل برای سرویس‌های جدید انتخاب نشده است.",
  connection_primary: "این اتصال برای سرویس‌های جدید انتخاب شده است؛ ابتدا پنل دیگری را انتخاب کنید.",
  connection_unavailable: "این اتصال خاموش یا بایگانی است.",
  connection_archived: "این اتصال بایگانی است؛ ابتدا آن را بازیابی کنید.",
  already_primary: "این اتصال هم‌اکنون برای سرویس‌های جدید انتخاب شده است.",
  no_sellable_plan: "این پنل هنوز پلن آمادهٔ فروشی ندارد؛ ابتدا پلن‌ها را به آن کپی و فعال کنید.",
  hold_decided: "برای این سفارش قبلاً تصمیم گرفته شده است.",
  order_not_paid: "این سفارش پرداخت‌شده نیست.",
  customer_confirmation_required: "شرایط تحویل با سفارش اصلی فرق دارد؛ ابتدا رضایت مشتری را بگیرید و تأیید را بزنید.",
  already_copied: "این پلن قبلاً به همین پروفایل کپی شده است.",
  same_connection: "این پلن همین حالا روی همین پنل است.",
  no_current_version: "این پلن نسخهٔ فعلی ندارد.",
  legacy_renewal_closed: "پلن فعلی دیگر قابل تمدید نیست؛ لطفاً از پلن‌های جدید خرید کنید.",
  category_archived: "دستهٔ این پلن بایگانی است؛ ابتدا دسته را بازیابی کنید یا دستهٔ دیگری انتخاب کنید.",
  product_archived: "این پلن بایگانی است؛ ابتدا آن را بازیابی کنید.",
  // G5: refused wallet-credit reversals.
  already_reversed: "این اعتبار قبلاً برگشت خورده است.",
  grant_expired: "این اعتبار منقضی شده است و قابل برگشت نیست.",
  grant_used: "بخشی از این اعتبار خرج یا برای سفارشی رزرو شده است؛ برگشت کامل ممکن نیست.",
  insufficient_balance: "موجودی فعلی برای برگشت کامل این اعتبار کافی نیست.",
  adjustment_unavailable: "این مورد شارژ یا هدیهٔ دستیِ قابل برگشت نیست.",
  // Telegram profile sync: why Telegram refused or could not be reached (no secrets, item 15).
  bot_not_configured: "تنظیمات ربات روی سرور خوانده نشد؛ نصب ربات را با ابزار مدیریت سرور بررسی کنید.",
  telegram_unreachable: "ارتباط سرور با تلگرام برقرار نشد؛ اینترنت یا پروکسی سرور را بررسی و دوباره تلاش کنید.",
  telegram_unauthorized: "تلگرام توکن ربات را نپذیرفت؛ توکن ربات را با ابزار مدیریت سرور دوباره ثبت کنید.",
  telegram_identity_mismatch: "توکن ثبت‌شده متعلق به ربات این نصب نیست؛ توکن درست را با ابزار مدیریت سرور ثبت کنید.",
  telegram_flood: "تلگرام تغییر پروفایل را موقتاً محدود کرده است؛ چند دقیقه بعد دوباره تلاش کنید.",
  telegram_rejected: "تلگرام مقدار را نپذیرفت؛ طول یا قالب متن را بررسی کنید.",
  telegram_failed: "تلگرام درخواست را انجام نداد؛ چند دقیقه بعد دوباره تلاش کنید.",
  // G9: media library.
  asset_label_invalid: "عنوان تصویر باید 1 تا 200 نویسه باشد.",
};

export function errorMessage(code: string | undefined, fallback = "عملیات انجام نشد. دوباره تلاش کنید."): string {
  return (code && MESSAGES[code]) || fallback;
}
