# عیب‌یابی

[English](TROUBLESHOOTING.md) · **فارسی**

با دو فرمان فقط‌خواندنی زیر شروع کنید؛ بیشتر مشکلات را توضیح می‌دهند. همهٔ راه‌حل‌های این صفحه
امن هستند: هیچ‌کدام سرویس دیگری را متوقف نمی‌کند، داده‌ای را حذف نمی‌کند یا محافظتی را ضعیف
نمی‌کند. پیام‌هایی که به شکل `monospace` آمده‌اند متن واقعی خروجی نصب‌کننده و ابزار مدیریت هستند
(این ابزارها به‌عمد انگلیسی‌اند).

```sh
sudo flexvpn doctor            # پیش از نصب: sudo bash scripts/preflight.sh
sudo flexvpn status
sudo flexvpn logs --errors --tail 2000
```

گزارش خود ابزار مدیریت در `/opt/flexvpn/<instance>/state/flexvpn-ops.log` است (اطلاعات محرمانه
پوشانده می‌شود).

## نصب

### سیستم‌عامل یا پردازندهٔ پشتیبانی‌نشده
- **نشانه:** `Operating system ... (unsupported)` یا `(not verified)`؛ `CPU architecture ... FAIL`.
- **علت:** فقط Ubuntu 22.04 و 24.04 روی amd64 آزموده شده‌اند. نسخه‌های دیگر Ubuntu/Debian هشدار
  می‌گیرند و پیش‌نیازها خودکار نصب نمی‌شوند؛ سیستم‌های دیگر پذیرفته نمی‌شوند.
- **راه‌حل:** از Ubuntu 22.04 یا 24.04 LTS استفاده کنید. روی سیستم آزموده‌نشده، ابتدا Docker Engine و
  افزونهٔ Compose (نسخهٔ 2.24.4 یا جدیدتر) را خودتان نصب کنید؛ سپس نصب با هشدار ادامه می‌یابد.
- **بررسی:** در بخش *Platform* خروجی `sudo bash scripts/preflight.sh` هیچ FAIL نباشد.

### پیش‌نیاز موجود نیست یا نصب نمی‌شود
- **نشانه:** `Another package operation is running (unattended-upgr)` یا
  `dpkg reports an interrupted installation`.
- **بررسی:** `ps aux | grep -E 'apt|dpkg'` و `sudo dpkg --audit`.
- **راه‌حل:** صبر کنید تا به‌روزرسانی خودکار تمام شود؛ نصب ناتمام dpkg را طبق راهنمای
  `dpkg --audit` اصلاح کنید. هرگز فایل‌های قفل apt را پاک نکنید.
- **نشانه:** `Docker signing key fingerprint mismatch` ← متوقف شوید: فایل دریافتی کلید رسمی نبوده
  است. DNS یا پروکسی رهگیر را بررسی کنید و به کلید اعتماد نکنید.
- **نشانه:** `Python 3 is required` ← `sudo apt-get install -y python3`. `Git is required` ←
  `sudo apt-get install -y git`.

### سرویس Docker در دسترس نیست
- **نشانه:** `Docker daemon: ... connect: no such file or directory` یا بلافاصله پس از نصب
  `Docker is still not ready`.
- **بررسی:** `sudo systemctl status docker` و `sudo docker info`.
- **راه‌حل:** `sudo systemctl enable --now docker` و سپس اجرای دوبارهٔ نصب‌کننده (یا
  `--resume <instance>`). در کانتینر/LXC بدون systemd، Docker به پشتیبانی nesting از سوی
  سرویس‌دهندهٔ سرور نیاز دارد.
- **نشانه:** `Docker context ... FAIL` ← خط فرمان Docker به ماشین دیگری اشاره می‌کند:
  `docker context use default` و `unset DOCKER_HOST`.

### Docker Compose قدیمی است یا وجود ندارد
- **نشانه:** `Docker Compose ... Compose v2.24.4 or newer ... is required`.
- **راه‌حل:** بسته به روش نصب Docker، نصب‌کننده `docker-compose-plugin` (مخزن Docker) یا
  `docker-compose-v2` (مخزن Ubuntu) را پیشنهاد می‌کند. Docker نصب‌شده از Snap تغییر داده نمی‌شود؛
  به‌جای آن Docker Engine را از مخزن apt خود Docker نصب کنید.
- **بررسی:** `docker compose version`.

### پورت اشغال است
- **نشانه:** `Loopback port for api (127.0.0.1:18000): in use by ...`.
- **راه‌حل:** پورت آزادی را که جادوگر پیشنهاد می‌دهد بپذیرید یا پورت دیگری انتخاب کنید. پس از نصب:
  `sudo flexvpn config set-ports --api 18100 --admin 13101 --payment 13102`.
- اشغال بودن پورت‌های **5432، 6379، 8000، 3001 و 3002** روی میزبان تداخل *نیست*: FlexVPN این پورت‌ها
  را فقط داخل شبکهٔ Docker خودش استفاده می‌کند
  (`No conflict: FlexVPN uses this port only inside...`).

### پورت‌های 80/443 در اختیار Nginx، Caddy، Traefik، Xray یا یک پنل است
- **بررسی:** بخش *Reverse proxy* در گزارش بررسی پیش از نصب، صاحب پورت و پیشنهاد را نام می‌برد.
- **راه‌حل:** Caddy یا Nginx میزبان ← همان حالت را انتخاب کنید (یک فایل جداگانه اضافه و
  اعتبارسنجی می‌شود). 443 در اختیار Xray/REALITY است و 80 آزاد است یا Caddy شما آن را دارد ←
  Caddy روی 8443. Traefik، HAProxy، تونل‌ها و پروکسی‌های داکری ← حالت *manual*؛ سه مسیر را از
  `/opt/flexvpn/<instance>/proxy/` اضافه کنید. هرگز برنامهٔ دیگر را برای آزاد کردن پورت متوقف نکنید.
- **نشانه:** سایت مدیریت یا پرداخت باز نمی‌شود با اینکه نصب‌کننده Caddy را پیکربندی‌شده گزارش
  کرده و راهنمای قدیمی `sudo chmod 755 /etc/caddy/flexvpn.d` را پیشنهاد می‌کرد. علت: پوشهٔ
  `/etc/caddy/flexvpn.d` برای حساب `caddy` خواندنی نبود (umask محدود یا سخت‌سازی بعدی) و Caddy بی‌صدا
  هیچ سایت FlexVPN را بارگذاری نمی‌کرد. از فاز P4، نصب، `sudo flexvpn repair` و `sudo flexvpn update`
  فقط همان پوشهٔ FlexVPN (0755) و فایل‌های سایت FlexVPN (0644) را اصلاح می‌کنند و پیکربندی را *با
  حساب خود Caddy* پیش از بارگذاری مجدد بررسی می‌کنند. `sudo flexvpn doctor` آن را با عنوان
  «Caddy access to the FlexVPN site file» گزارش می‌کند. نیازی به chmod دستی نیست؛ اگر پوشهٔ والدی مثل
  خود `/etc/caddy` برای حساب `caddy` بسته باشد، نصب‌کننده آن را نام می‌برد و بیرون از پوشهٔ خودش چیزی
  را تغییر نمی‌دهد.
- **نشانه:** `Caddy rejected the combined configuration; all FlexVPN changes were rolled back`
  ← Caddyfile فعلی شما شکلی دارد که سایت اضافه نمی‌پذیرد (مثلاً فایل تک‌سایتی بدون آکولاد). از حالت
  دستی استفاده کنید یا Caddyfile را خودتان به شکل بلوک‌های سایت درآورید.
- **نشانه:** `Nginx does not include /etc/nginx/conf.d/*.conf` ← از حالت دستی استفاده کنید یا آن مسیر
  را include کنید.

### نام نمونه، پروژه یا حجم‌های داده از قبل وجود دارد
- **نشانه:** `Instance name 'main' already installed`، `Compose project 'flexvpn-main' already exists`،
  `Docker volume ... does not belong to this instance`.
- **علت:** نصب قبلی یا پروژهٔ دیگری با همان نام.
- **راه‌حل:** نمونهٔ موجود را با `sudo flexvpn --instance main ...` مدیریت کنید، با `--resume main`
  ادامه دهید، یا با نام جدید نصب کنید. نصب‌کننده هرگز حجم داده‌ای را که مالکیتش ثابت نشده برنمی‌دارد
  یا حذف نمی‌کند.

### نصب نیمه‌کاره ماند
- **نشانه:** `Progress was saved. Resume with: sudo bash scripts/install.sh --resume <instance>`.
- **راه‌حل:** علت گزارش‌شده را برطرف کنید و دقیقاً همان فرمان را اجرا کنید (اگر ساخت مالک تمام نشده
  باشد، توکن ربات دوباره پرسیده می‌شود). `sudo flexvpn repair` هم همین کار را می‌کند.

### گذرواژهٔ پایگاه داده با حجم موجود نمی‌خواند
- **نشانه:** API آماده نیست و در گزارش‌ها `password authentication failed` دیده می‌شود؛ یا
  نصب‌کننده می‌گوید `A database volume exists but its password is unknown`.
- **علت:** PostgreSQL مقدار `POSTGRES_PASSWORD` را فقط هنگام ساخت اولیهٔ حجم اعمال می‌کند؛
  `instance.env` تغییرکرده یا گم‌شده دیگر با آن یکی نیست.
- **راه‌حل:** فایل اصلی `instance.env` را از پشتیبان سرور (`instance/instance.env` داخل پشتیبان)
  بازگردانید. حجم داده را حذف نکنید و گذرواژه را با ویرایش فایل «بازنشانی» نکنید.

### شکست migration
- **هنگام نصب:** `Database revision X is not the code head` یا شکست اجرای `migrate`. خروجی
  `sudo flexvpn logs migrate --tail 200` را ببینید. پایگاه داده‌ای که با نسخهٔ پیش از انتشار
  migration شمارهٔ 0024 ساخته شده باید از نو ساخته شود (فقط محیط توسعه).
- **هنگام به‌روزرسانی:** بخش [شکست به‌روزرسانی](#شکست-بهروزرسانی) را ببینید.

### کمبود فضای دیسک
- **پیش از نصب:** ۱۰ گیگابایت فضای آزاد لازم است (ایمیج‌ها روی سرور ساخته می‌شوند).
- **پس از نصب:** `doctor` زیر ۲ گیگابایت خطا و زیر ۵ گیگابایت هشدار می‌دهد.
- **راه‌حل:** `sudo flexvpn repair --images` ایمیج‌های قدیمی همین نمونه را حذف می‌کند؛ پشتیبان‌های
  دستی قدیمی را با `sudo flexvpn backup prune --keep 5` کم کنید؛ پشتیبان‌ها را به بیرون منتقل کنید
  (`backup export`). فرمان `docker system prune --volumes` را اجرا نکنید: ممکن است دادهٔ پروژه‌های
  دیگر را پاک کند.

### دسترسی نادرست فایل‌ها
- **نشانه:** `Permissions of instance.env: 0o644 FAIL` یا `... is writable by other users`.
- **راه‌حل:**
  `sudo chmod 600 /opt/flexvpn/<instance>/instance.env /opt/flexvpn/<instance>/state/manifest.json`.
  manifest، فایل env یا فایل پروکسی که symlink باشد عمداً پذیرفته نمی‌شود.

## تلگرام

### توکن نادرست
- **نشانه:** `Token check: Telegram rejected the token (revoked or mistyped)` یا در گزارش ربات
  `TelegramUnauthorizedError`.
- **راه‌حل:** توکن را دوباره از @BotFather کپی کنید. پس از نصب، توکن جدیدِ همان ربات:
  `sudo flexvpn bot rotate-token`. توکن ربات *دیگر* پذیرفته نمی‌شود (گفتگوهای مشتریان متعلق به
  ربات نصب‌شده است).

### شناسهٔ مالک نادرست
- **نشانه:** ورودی پنل مدیریت را در ربات نمی‌بینید؛ پیام آزمایشی با `chat not found` شکست می‌خورد.
- **علت:** مقدار واردشده شناسهٔ عددی کاربر شما نیست (مثلاً @username، شناسهٔ کانال یا شناسهٔ خود ربات).
- **راه‌حل:** مالکیت پس از نصب قابل تغییر نیست (عمدی). اگر روی نصب تازه و بدون داده شناسهٔ اشتباه
  وارد شده، پاک‌سازی و نصب دوباره کنید: `sudo flexvpn uninstall --purge` و سپس نصب مجدد.

### مالک START را نزده است
- **نشانه:** `Test message: Telegram refused. The owner has not pressed START in this bot yet, or has blocked it.`
- **راه‌حل:** ربات را با حساب مالک باز کنید، START را بزنید (اگر مسدود شده، رفع انسداد کنید) و سپس
  `sudo flexvpn bot test-message`.

### پیام «no polling confirmation in recent logs» در حالی که ربات پاسخ می‌دهد
- پیش از P5 بخش ۳ این بررسی فقط خط شروع aiogram را در ۳۰ دقیقهٔ آخر گزارش‌ها جست‌وجو می‌کرد؛
  رباتی که بیش از ۳۰ دقیقه کار کرده بود با وجود سالم‌بودن چنین گزارش می‌شد. نسخهٔ جدید هر ۱۰ دقیقه
  `Polling heartbeat for bot @…` ثبت می‌کند و پس از `sudo flexvpn update` این هشدار برطرف می‌شود.
  اگر ماند، `sudo flexvpn logs bot --since 30m` را بخوانید.

### برنامهٔ دیگری از همین ربات استفاده می‌کند (webhook یا polling)
- **نشانه:** هشدار نصب‌کننده `A webhook is set for this bot`؛ گزارش `doctor --telegram` با
  `a webhook is set`؛ وضعیت ربات `another process is polling this bot token (duplicate consumer)`.
- **راه‌حل:** برنامهٔ دیگر را متوقف و webhook آن را همان‌جا حذف کنید (فرمان `deleteWebhook` در
  Bot API). FlexVPN هرگز webhook یا برنامهٔ دیگری را حذف یا متوقف نمی‌کند. در این فاصله ربات FlexVPN را
  متوقف نگه دارید: `sudo flexvpn stop bot`؛ سپس `sudo flexvpn start bot`.
- نمونهٔ دوم FlexVPN روی همان سرور نمی‌تواند از همان ربات استفاده کند
  (`This bot is already used by FlexVPN instance ...`).

### ربات به تلگرام دسترسی ندارد یا مدام راه‌اندازی دوباره می‌شود
- **نشانه:** `the bot cannot reach api.telegram.org (DNS, routing or egress filtering)` و
  `the bot container restarted N times`.
- **بررسی:** `curl -sS https://api.telegram.org` روی سرور.
- **علت:** مسدود بودن ارتباط خروجی، DNS یا مسیریابی. فرایند فعلی ربات وقتی هنگام شروع به تلگرام
  دسترسی ندارد خارج می‌شود و Docker آن را دوباره اجرا می‌کند که پردازنده مصرف می‌کند.
- **راه‌حل:** اتصال را درست کنید؛ تا آن زمان `sudo flexvpn stop bot`. سپس `sudo flexvpn start bot`
  و `sudo flexvpn bot status`.

## HTTPS، دامنه‌ها و مینی‌اپ‌ها

### خطای گواهی یا DNS
- **نشانه:** `https-admin: ... not reachable`، `TLS certificate not valid yet`،
  `DNS for ... no A/AAAA record found`.
- **بررسی:** `dig +short admin.your-domain.com`، `sudo flexvpn logs proxy`، `sudo ufw status`.
- **علت:** DNS هنوز به سرور اشاره نمی‌کند، پورت 80/443 (یا پورت HTTPS شما) در فایروال یا نزد
  سرویس‌دهنده بسته است، یک CDN در جلو قرار دارد، یا از نام‌های رزروشدهٔ example استفاده شده است.
- **راه‌حل:** DNS را درست کنید؛ پورت‌ها را خودتان باز کنید (نصب‌کننده هرگز قوانین فایروال را تغییر
  نمی‌دهد)؛ سپس `sudo flexvpn config proxy-apply` و `sudo flexvpn doctor`.
- `reached a server, but not the FlexVPN app` ← دامنه را سایت یا vhost دیگری پاسخ می‌دهد؛ مسیرهای
  پروکسی را بررسی کنید.

### مینی‌اپ در تلگرام باز نمی‌شود
- **بررسی:** آدرس `https://pay.your-domain.com/health` را در مرورگر باز کنید — باید با گواهی معتبر
  `{"status":"ok","component":"payment"}` برگرداند.
- **علت:** گواهی نامعتبر، آدرس نادرست، HTTP به‌جای HTTPS یا پورتی که تلگرام به آن دسترسی ندارد.
- **راه‌حل:** ابتدا HTTPS را درست کنید. آدرس‌ها هنگام نصب ثابت شده‌اند و باید دقیقاً همان چیزی باشند
  که پروکسی ارائه می‌دهد (اگر `:8443` دارید، همراه آن).

### پنل مدیریت خطای origin یا ورود نشان می‌دهد
- **علت:** پنل مدیریت باید از داخل ربات باز شود (تلگرام نشست را امضا می‌کند)؛ باز کردن آدرس در
  مرورگر معمولی نمی‌تواند وارد شود. کوکی‌ها فقط از origin دقیق پنل مدیریت پذیرفته می‌شوند.
- **بررسی:** `sudo flexvpn config show` (آدرس پنل) و اینکه پروکسی دقیقاً همان origin را ارائه کند.
- **انقضای نشست:** پنل را دوباره از ربات باز کنید. نشست پرداخت به‌طور پیش‌فرض ۱۰ دقیقه است
  (`sudo flexvpn config set-session-lifetime`، بین ۶۰ تا ۹۰۰ ثانیه)؛ مشتری پرداخت را دوباره از
  ربات باز می‌کند.

## پرداخت، پیامک و سرویس‌دهنده

### پرداخت گیر کرده یا در حال بررسی است
- **بررسی:** `sudo flexvpn payments` (فقط شمارش) و صف بررسی پرداخت در پنل مدیریت.
- **علت:** حالت بررسی دستی، مبلغ نادقیق، پیامک گم‌شده یا مبهم، رسید دیرهنگام.
- **راه‌حل:** در پنل مدیریت بررسی کنید. هرگز خارج از روند بررسی پول اعتبار ندهید.

### درگاه پیامک قطع است یا وب‌هوک‌ها گم شده‌اند
- **نشانه:** وضعیت دستگاه `STALE/OFFLINE` در `sudo flexvpn payments`؛ پیام `400 HTTPS required` برای
  وب‌هوک‌ها در گزارش API.
- **راه‌حل:** گوشی، برنامه و شبکهٔ آن را بررسی کنید. آدرس وب‌هوک
  `https://<admin-domain>/webhooks/sms/<device-id>` است. اگر API متوقف بوده (به‌روزرسانی یا
  راه‌اندازی دوباره)، برنامهٔ درگاه پیامک را باز کنید و پیام‌های ناموفق یا در انتظار را دوباره ارسال
  کنید — ابزار مدیریت پس از به‌روزرسانی بازهٔ زمانی دقیق را چاپ می‌کند. `400 HTTPS required` پشت
  پروکسی سفارشی یعنی سرآیند `X-Forwarded-Proto: https` فرستاده نمی‌شود.

### تغییرات سرویس‌دهنده انجام نمی‌شود
- **علت:** تغییرات سرویس‌دهنده به‌طور پیش‌فرض خاموش است (`Provider mutations: disabled`).
- **راه‌حل:** ابتدا یک نود آزمایشی را بررسی کنید، سپس `sudo flexvpn config provider-mutations enable`.

### PasarGuard در دسترس نیست یا اطلاعات اتصال رد می‌شود
- **بررسی:** `sudo flexvpn provider --check-connection`.
- **علت:** پنل خاموش یا در دسترس نیست، یا آدرس اتصال در پنل مدیریت با تنظیم سرور فرق دارد
  (`... differs from the server setting; provider calls will be refused`)، یا مرجع رمز
  `secret://pasarguard/e2-test` نیست.
- **راه‌حل:** هر دو آدرس را یکسان کنید: `sudo flexvpn config set-pasarguard --origin <url>`.

### پاسارگارد به‌روزرسانی شد: سازگاری، به‌روزرسانی گروه‌ها یا «نوشتن تأییدنشده»
- **بررسی:** پنل مدیریت ← سرویس‌دهنده ← «سازگاری پنل» همان اتصال ← «بررسی سازگاری» (فقط خواندنی:
  نسخه، گروه‌ها، یک گروه و یک حساب ساخته‌شده توسط FlexVPN؛ هیچ کاربری ساخته یا تغییر داده نمی‌شود).
  نسخهٔ گزارش‌شده، آخرین تلاش و آخرین موفقیت و وضعیت هر قابلیت خواندن/نوشتن نمایش داده می‌شود.
- **شمارهٔ نسخه فقط اطلاعات است.** نسخهٔ جدید به‌تنهایی خواندن را متوقف نمی‌کند؛ هر خواندن با
  اعتبارسنجی پاسخ خودش سنجیده می‌شود. نوشتن (ساخت، تمدید، تغییر حجم/زمان، غیرفعال/فعال، تعویض لینک،
  حذف) فقط برای نسخه‌های تأییدشده ارسال می‌شود (`docs/PASARGUARD_CONTRACT.md`، بخش
  «Version compatibility»)؛ در غیر این صورت با `write_unverified` منتظر می‌ماند و هیچ درخواستی
  فرستاده نمی‌شود: فروش جدید پیش از پرداخت بسته است، سفارش پرداخت‌شده پولش حفظ می‌شود و به بررسی
  مدیر می‌رود، و سرویس‌های فعلی و VPN مشتریان کار می‌کنند.
- **کدها:** `missing_scope` — کلید API یک مجوز (`system.read`، `groups.read`، `users.read` …) را
  ندارد؛ در پاسارگارد اضافه کنید، FlexVPN آن را دور نمی‌زند. نبود `system.read` به‌تنهایی مانع
  به‌روزرسانی گروه‌ها نیست ولی نوشتن را تأییدنشده نگه می‌دارد (نسخه معلوم نیست).
  `auth_configuration` — کلید رد شد یا نشانی/اسلات سرور یکی نیست (بالا را ببینید)؛ در پاسارگارد ۵٫۶
  به بعد سقف `max_requests` کلید را هم بررسی کنید. `schema_incompatible` / `endpoint_not_found` /
  `unexpected_status` — پاسخ با قرارداد تأییدشده یکی نیست (یا پراکسی به‌جای پنل پاسخ می‌دهد)؛ دادهٔ
  ذخیره‌شده تغییر نمی‌کند. `rate_limited` — پنل یا پراکسی محدودیت درخواست گذاشته؛ FlexVPN با فاصله
  (و با رعایت `Retry-After`) دوباره تلاش می‌کند. `panel_unreachable` — مهلت، شبکه، TLS/DNS یا خطای
  ۵xx: نامشخص است، نه ناسازگار؛ بعداً دوباره تلاش کنید.
- **گروه‌ها با برچسب «ذخیره‌شده، تأییدنشده»:** آخرین به‌روزرسانی ناموفق بوده یا قبل از نسخهٔ جدید
  است؛ فهرست آخرین وضعیت ذخیره‌شده است. علت را رفع و «به‌روزرسانی گروه‌ها» را بزنید.
- **مجاز کردن نوشتن برای نسخهٔ جدید** فقط با تغییر کد بازبینی‌شده پس از آزمون ایزولهٔ تأییدشده
  (غیرعملیاتی) روی همان نسخه انجام می‌شود — هرگز با تنظیمات و هرگز روی پنل عملیاتی.

## به‌روزرسانی، پشتیبان و حذف

### شکست به‌روزرسانی
- `Build failed` یا شکست پشتیبان ← هیچ چیزی تغییر نکرده و نسخهٔ قبلی کار می‌کند.
- `The migration failed and PostgreSQL rolled it back; the schema is unchanged` ← نسخهٔ قبلی خودکار
  دوباره اجرا شده است؛ مشکل را گزارش کنید.
- `The migration stopped at revision X ... services stay stopped` یا `The new version is not healthy`
  ← نسخهٔ قدیمی را روی ساختار جدید پایگاه داده اجرا **نکنید**. اصلاح رو به جلو (نسخهٔ جدیدتر) ترجیح
  دارد. پشتیبان پیش از به‌روزرسانی فقط با فرمان صریح شما (`sudo flexvpn restore <id>`) بازگردانده
  می‌شود.
- `Could not reach the GitHub repository` ← مشکل شبکه، یا مخزن خصوصی است و `git` کاربر root به
  اعتبارنامه نیاز دارد.
- `No stable release has been published on GitHub yet` ← تا انتشار نسخه‌ها طبیعی است؛
  `--channel main` فقط با درخواست صریح شاخهٔ توسعه را دنبال می‌کند.

### پشتیبان‌گیری یا بازگردانی رد شد
- `Not enough free space` ← فضا آزاد کنید یا پشتیبان‌های قدیمی را صادر و منتقل کنید.
- `... is corrupted (checksum mismatch)` یا `cannot be read by pg_restore` ← آن پشتیبان را بازنگردانید؛
  از پشتیبان دیگری استفاده کنید.
- `The backup's database schema ... is newer than or unknown` ← ابتدا FlexVPN را به‌روز کنید.
- `This backup belongs to another instance` ← فقط برای انتقال سرور: `--allow-other-instance` (نمونه
  دامنه‌ها، مالک و ربات پشتیبان را برمی‌دارد).
- پس از بازگردانی، پایگاه دادهٔ قبلی با نام `flexvpn_before_restore_<time>` می‌ماند؛ فقط پس از
  اطمینان حذفش کنید: `sudo flexvpn restore --drop-retained <name>`.

### بازیابی پس از حذف نصب
- برنامه حذف شده (داده‌ها مانده‌اند): `sudo flexvpn repair` آن را دوباره می‌سازد و اجرا می‌کند.
- پاک‌سازی کامل انجام شده: داده‌ها از بین رفته‌اند؛ از پشتیبانی که پیش‌تر صادر کرده‌اید بازگردانید
  (نصب دوباره، `backup import`، `restore <id> --allow-other-instance`).
- `SKIP ... ownership marker missing` ← فایل یا کانتینری برچسب شناسهٔ این نمونه را نداشته و برای
  بررسی دستی شما باقی مانده است.

### چند نمونه
- `Several instances are installed; choose one with --instance NAME` ← `--instance <name>` را اضافه کنید.
- هر نمونه ربات، دامنه‌ها و پورت‌های loopback مخصوص خودش را لازم دارد.
