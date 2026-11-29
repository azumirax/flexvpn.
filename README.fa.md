<h1 align="center">FlexVPN</h1>

<p align="center" dir="rtl">
  <strong>سامانهٔ خودمیزبان تلگرامی برای فروش و مدیریت اشتراک VPN</strong><br>
  ربات بومی تلگرام · مینی‌اپ فقط پرداخت · برنامهٔ مدیریت Flex OS · اتصال به PasarGuard
</p>

<p align="center">
  <a href="https://github.com/azumirax/flexvpn./actions/workflows/ci.yml"><img alt="Foundation CI" src="https://github.com/azumirax/flexvpn./actions/workflows/ci.yml/badge.svg?branch=main"></a>
  <a href="https://github.com/azumirax/flexvpn./actions/workflows/installer.yml"><img alt="Installer CI" src="https://github.com/azumirax/flexvpn./actions/workflows/installer.yml/badge.svg?branch=main"></a>
</p>

<p align="center"><a href="README.md">English</a> · <strong>فارسی</strong></p>

---

FlexVPN کسب‌وکار فروش اشتراک VPN را از داخل تلگرام اداره می‌کند. مشتریان خرید، تمدید و مدیریت
سرویس‌های خود را در گفتگوی معمولی تلگرام انجام می‌دهند؛ پرداخت در یک مینی‌اپ کوچک و «فقط پرداخت»
انجام می‌شود؛ و مالک و مدیران مجاز همه چیز را در **Flex OS**، یک مینی‌اپ تلگرامی فارسی و
راست‌به‌چپ، مدیریت می‌کنند. هر نصب روی سرور یک نمونهٔ مستقل است با ربات، مالک، پایگاه داده،
کارت‌های پرداخت، اطلاعات سرویس‌دهنده، دامنه‌ها و پشتیبان‌های مخصوص خودش — نه یک سرویس اشتراکی SaaS.

> **وضعیت انتشار: پیش از انتشار.** مخزن عمومی است، اما هنوز هیچ نسخهٔ پایدار یا مجوزی (License)
> منتشر نشده است. تصمیم انتشار نسخه و انتخاب مجوز با مالک است ([آمادگی انتشار](#آمادگی-انتشار) را ببینید).
> هیچ بخشی از این مخزن روی سرور عملیاتی تأیید نشده است؛ بررسی‌های زندهٔ تلگرام، بانک و PasarGuard
> برعهدهٔ مالک است.

## فهرست

[امکانات](#امکانات) · [ساختار کلی](#ساختار-کلی) · [شروع سریع](#شروع-سریع) ·
[مدیریت سرور](#مدیریت-سرور) · [امنیت](#امنیت-و-حریم-خصوصی) · [مستندات](#مستندات) ·
[توسعه](#توسعه) · [آمادگی انتشار](#آمادگی-انتشار) · [مجوز](#مجوز)

## امکانات

**ربات تلگرام (مشتریان)**
- خوش‌آمدگویی در نخستین شروع و سپس داشبورد با تصویر زنده: موجودی کیف پول، سرویس‌های فعال و
  تعداد زیرمجموعه‌ها.
- فروشگاه بر اساس دسته ← پلن؛ سفارش خرید، هدیه و تمدید؛ در تمدید حجم مصرف‌نشده منتقل می‌شود و
  زمان با مدت پلن جدید جایگزین می‌شود.
- سرویس‌های من: مصرف، تاریخ انقضا، لینک اشتراک و QR، آموزش اتصال، نام دلخواه، تعویض لینک،
  حذف دائمی و تمدید خودکار اختیاری.
- کیف پول با موجودی نقدی و هدیه، شارژ کارت‌به‌کارت، پاداش پله‌ای اختیاری و انتقال نقدی با شناسهٔ
  عددی تلگرام (همه تا زمان تنظیم خاموش).
- زیرمجموعه‌گیری یک‌سطحی، کانفیگ تست رایگان، تیکت پشتیبانی، کانال‌های اجباری و حالت نگهداری.

**مینی‌اپ فقط پرداخت** — مبلغ یکتا و دقیق و کارت مقصد با کپی یک‌لمسی، شمارش معکوس، بارگذاری
رسید، وضعیت بررسی، مسیر پرداخت خارج از زمان و انتقال به پشتیبانی. عمداً هیچ داشبورد حساب، کیف
پول یا سرویسی ندارد.

**Flex OS (پنل مدیریت)** — ورود با مینی‌اپ تلگرام، نقش‌ها و مجوزهای دقیق، صف بررسی پرداخت،
تطبیق پیامکی (درگاه پیامک اندروید)، بازپرداخت، کاتالوگ، موجودی، اتصال PasarGuard، مشتریان، صندوق
پشتیبانی، پیام همگانی، گزارش‌ها با سود خالص، محتوا، ایموجی‌ها و پشتیبان‌گیری.

**پول و ایمنی** — حسابداری با ریال صحیح و دفتر کل تغییرناپذیر و متوازن؛ بررسی پرداخت فقط یک‌بار
قابل تصمیم؛ رزرو مبلغ یکتا؛ ساخت سرویس بدون تکرار؛ تغییرات در سرویس‌دهنده تا زمان فعال‌سازی شما
خاموش.

**بهره‌برداری** — نصب‌کنندهٔ راهنما که ابتدا سرور را بررسی می‌کند و هرگز به سرویس‌های دیگر دست
نمی‌زند، و ابزار مدیریت `flexvpn` (با رابط انگلیسی) برای وضعیت، گزارش‌ها، عیب‌یابی، پشتیبان،
بازگردانی، به‌روزرسانی، تعمیر و حذف.

<p align="center">
  <img src="docs/assets/installation/admin-dashboard-desktop.png" width="720" alt="داشبورد پنل مدیریت Flex OS با داده‌های ساختگی"><br>
  <sub>داشبورد Flex OS (نسخهٔ واقعی، داده‌های ساختگی)</sub>
</p>

## ساختار کلی

![معماری: reverse proxy با HTTPS در جلوی یک پروژهٔ مستقل Docker Compose شامل admin، payment، api، bot، worker، PostgreSQL و Redis](docs/assets/installation/architecture.svg)

| بخش | فناوری |
| --- | --- |
| API، ربات، worker | Python 3.12، FastAPI، aiogram 3، Celery با beat، SQLAlchemy 2، Alembic |
| داده | PostgreSQL 17، Redis 8 |
| Flex OS و مینی‌اپ پرداخت | Next.js، TypeScript، فارسی راست‌به‌چپ، طراحی London Blue |
| استقرار | Docker Compose، یک پروژه برای هر نمونه؛ Caddy یا Nginx در جلو؛ پورت‌های میزبان فقط روی 127.0.0.1 |
| ابزارهای سرور | کتابخانهٔ استاندارد Python (Python 3.10 به بالای سیستم)، اسکریپت‌های Bash |
| سرویس‌دهندهٔ VPN | آداپتور PasarGuard Panel v5.4.1 ([قرارداد](docs/PASARGUARD_CONTRACT.md)) |

## شروع سریع

**پیش‌نیازها:** Ubuntu 22.04 یا 24.04 LTS (amd64)، ۲ گیگابایت حافظه (۴ گیگابایت توصیه می‌شود)،
۱۰ گیگابایت فضای آزاد، دسترسی `sudo`، دو نام DNS برای پنل مدیریت و پرداخت، رباتی ساخته‌شده در
@BotFather و شناسهٔ عددی تلگرام شما. اگر Docker و Compose نصب نباشند، نصب‌کننده — فقط با اجازهٔ
شما — آن‌ها را نصب می‌کند.

1. **در تلگرام:** ربات را در @BotFather بسازید، **آن را با حساب مالک باز کنید و START را بزنید** و
   شناسهٔ عددی خود را یادداشت کنید. ربات نمی‌تواند به کسی که آن را شروع نکرده پیام بدهد.
2. **روی سرور:**

   ```sh
   git clone https://github.com/azumirax/flexvpn..git
   cd flexvpn.
   sudo bash scripts/preflight.sh      # اختیاری: بررسی فقط‌خواندنی سرور
   sudo bash scripts/install.sh
   ```

   نام مخزن با نقطه تمام می‌شود. مخزن عمومی است: دریافت و به‌روزرسانی‌های بعدی به حساب، توکن یا
   کلید SSH گیت‌هاب نیاز ندارند.
3. **پرسش‌ها را دنبال کنید.** نصب‌کننده سرور را بررسی می‌کند، نرم‌افزارهای لازم را فهرست می‌کند،
   توکن (پنهان)، شناسهٔ مالک، دامنه‌ها و روش HTTPS را می‌پرسد، خلاصه‌ای بدون اطلاعات محرمانه نشان
   می‌دهد و تا تأیید شما هیچ تغییری نمی‌دهد. اگر نصب قطع شد:
   `sudo bash scripts/install.sh --resume <instance>`.
4. **بررسی:** `sudo flexvpn status`، سپس به ربات خود `/start` بفرستید و پنل مدیریت را از داخل
   ربات باز کنید.

راهنمای کامل تصویری: **[فارسی](docs/installation/README.fa.md)** ·
**[English](docs/installation/README.md)**

چک‌لیست گام‌به‌گام نخستین نصب واقعی: **[نصب روی Ubuntu 24.04](docs/installation/FIRST_INSTALL_UBUNTU_24.04.fa.md)**

### سرورهای دارای سرویس‌های دیگر

اگر روی سرور Xray/3x-ui، PasarGuard/Marzban، Nginx، Caddy، Traefik، PostgreSQL یا کانتینرهای دیگر
دارید، نصب‌کننده دقیقاً برای همین ساخته شده است: دقیقاً اعلام می‌کند کدام پورت، دامنه، پروژه یا حجم
داده مشترک می‌شود، جایگزین آزاد پیشنهاد می‌دهد، به Caddy یا Nginx موجود فقط یک فایل جداگانه پس از
اعتبارسنجی اضافه می‌کند، وقتی 443 اشغال است روی پورت HTTPS دیگری کار می‌کند و هرگز چیزی را که
خودش نساخته متوقف، حذف یا بازپیکربندی نمی‌کند. بخش
[نصب روی سرور شلوغ](docs/installation/README.fa.md#۱۵-نصب-روی-سرور-شلوغ) را ببینید.

## مدیریت سرور

فرمان `sudo flexvpn` یک منوی انگلیسی برای نمونهٔ نصب‌شده باز می‌کند؛ هر گزینه یک فرمان مستقل هم
هست:

```text
sudo flexvpn status | doctor | logs [service] [--follow|--errors]
sudo flexvpn start|stop|restart [service]
sudo flexvpn config show | set-ports | proxy-apply | set-pasarguard | provider-mutations enable
sudo flexvpn bot status | check | test-message | open | close | rotate-token | switch-bot
sudo flexvpn backup create | list | verify | export     sudo flexvpn restore <id>
sudo flexvpn update --check | --dry-run                 sudo flexvpn repair
sudo flexvpn uninstall [--purge] [--dry-run]
```

<p align="center">
  <img src="docs/assets/installation/terminal-manager-menu.svg" width="560" alt="منوی تعاملی flexvpn">
</p>

- **پشتیبان‌ها** شامل کل پایگاه داده، رسیدها، پیکربندی ربات و تنظیمات خصوصی هستند و با checksum و
  `pg_restore --list` بررسی می‌شوند. بازگردانی هرگز خودکار نیست و یک نسخهٔ ایمنی نگه می‌دارد.
  ← [پشتیبان‌گیری و بازگردانی](docs/installation/README.fa.md#۱۲-پشتیبانگیری-و-بازگردانی)
- **به‌روزرسانی** فقط از مخزن رسمی و فقط رو به جلو است و پیش از آن یک پشتیبان بررسی‌شده گرفته
  می‌شود و سلامت نسخهٔ جدید سنجیده می‌شود. ← [به‌روزرسانی](docs/installation/README.fa.md#۱۳-بهروزرسانی)
- **حذف نصب** به‌طور پیش‌فرض فقط برنامه را حذف و داده‌ها را نگه می‌دارد؛ پاک‌سازی کامل به تایپ نام
  نمونه نیاز دارد. ← [حذف نصب](docs/installation/README.fa.md#۱۴-حذف-نصب)

## امنیت و حریم خصوصی

- اطلاعات محرمانه فقط روی سرور نگه‌داری می‌شود: `instance.env` (دسترسی 0600)، حجم خصوصی پیکربندی
  و فضای فایل خصوصی — هرگز در Git، خط فرمان یا گزارش‌ها. مخزن فقط مقادیر نمونه دارد.
- کارت‌های بانکی، رسیدها و دادهٔ مشتریان روی سرور شما می‌ماند؛ ابزار مدیریت فقط شمارش و مقادیر
  پوشانده‌شده نشان می‌دهد.
- PostgreSQL و Redis هرگز منتشر نمی‌شوند؛ API فقط برای `/webhooks/sms/*` عمومی است.
- دسترسی مدیریتی یعنی هویت تأییدشدهٔ تلگرام به‌همراه نقش‌های سمت سرور؛ نام کاربری چیزی را ثابت نمی‌کند.
- تغییرات سرویس‌دهنده، شارژ کیف پول، پاداش و انتقال تا وقتی خودتان فعال نکنید خاموش‌اند.

گزارش آسیب‌پذیری را به‌صورت خصوصی بفرستید: [SECURITY.md](SECURITY.md).

## مستندات

| موضوع | فارسی | English |
| --- | --- | --- |
| راهنمای نصب | [docs/installation/README.fa.md](docs/installation/README.fa.md) | [docs/installation/README.md](docs/installation/README.md) |
| عیب‌یابی | [docs/TROUBLESHOOTING.fa.md](docs/TROUBLESHOOTING.fa.md) | [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) |
| پرسش‌های متداول | [docs/FAQ.fa.md](docs/FAQ.fa.md) | [docs/FAQ.md](docs/FAQ.md) |
| مرجع پیکربندی | | [docs/CONFIGURATION.md](docs/CONFIGURATION.md) |
| فهرست مستندات | | [docs/README.md](docs/README.md) |
| مشخصات محصول | | [FLEXVPN_SPEC.md](FLEXVPN_SPEC.md) |
| معماری | | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| وضعیت پیاده‌سازی | | [docs/IMPLEMENTATION_STATUS.md](docs/IMPLEMENTATION_STATUS.md) |
| نصب دستی بدون نصب‌کننده | | [docs/DEPLOYMENT_MANUAL.md](docs/DEPLOYMENT_MANUAL.md) |

## توسعه

```sh
docker compose up -d --build --wait db redis api worker admin payment   # محیط محلی
cd backend && uv sync --frozen && uv run pytest -q                        # آزمون‌های بک‌اند
npm ci && npm run lint && npm run typecheck && npm run build              # برنامه‌های وب
python3 -m pytest -q scripts/installer/tests                             # ابزارهای سرور
```

فایل Compose محلی فقط برای توسعه است (گذرواژهٔ ثابت محلی و پورت‌های loopback). راهنمای کامل —
پایگاه دادهٔ آزمایشی یک‌بارمصرف، migrationها، بررسی‌ها، آزمون مرورگر و قراردادها — در
[docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) و [CONTRIBUTING.md](CONTRIBUTING.md) آمده است (به
انگلیسی). مشارکت‌کنندگان باید [AGENTS.md](AGENTS.md) و [مشخصات محصول](FLEXVPN_SPEC.md) را بخوانند.

## آمادگی انتشار

| مورد | وضعیت |
| --- | --- |
| امکانات محدودهٔ توافق‌شده | پیاده‌سازی و به‌صورت محلی تأیید شده؛ بررسی‌های زنده باقی است ([گزارش فاز ۶](docs/PHASE6_CHECKPOINT.md)) |
| نصب‌کننده، بررسی پیش از نصب، ابزار `flexvpn` | پیاده‌سازی شده؛ در محیط‌های یک‌بارمصرف و CI تأیید شده ([گزارش](docs/PUBLIC_RELEASE_CHECKPOINT.md)) |
| نسخهٔ پایدار / تگ | هنوز منتشر نشده |
| وضعیت دیده‌شدن مخزن | عمومی |
| مجوز | **هنوز انتخاب نشده** (تصمیم مالک) |

تغییرات: [CHANGELOG.md](CHANGELOG.md) · پشتیبانی: [SUPPORT.md](SUPPORT.md) ·
مشارکت: [CONTRIBUTING.md](CONTRIBUTING.md)

## مجوز

هنوز هیچ مجوزی صادر نشده است. تا وقتی مالک مجوزی منتشر نکند، همهٔ حقوق محفوظ است و توزیع دوبارهٔ
کد مجاز نیست. متن پیشنهادی بخش «About» گیت‌هاب و موضوع‌ها در
[docs/PUBLIC_RELEASE_CHECKPOINT.md](docs/PUBLIC_RELEASE_CHECKPOINT.md) آمده است.
