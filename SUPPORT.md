# Getting help

[English](#english) · [فارسی](#فارسی)

## English

1. **Read the guides first:** [installation guide](docs/installation/README.md),
   [troubleshooting](docs/TROUBLESHOOTING.md) and [FAQ](docs/FAQ.md).
2. **Collect diagnostics** on the server:

   ```sh
   sudo flexvpn status
   sudo flexvpn doctor
   sudo flexvpn logs --errors
   ```

   These commands mask secrets, but read the output before sharing it and remove domains,
   IDs or anything else you consider private.
3. **Open an issue** using the bug report or feature request template. Include your Ubuntu
   version, the FlexVPN commit (`flexvpn status` shows it), what you expected and what happened.

Never post bot tokens, passwords, API keys, bank card or account numbers, receipts, SMS text,
customer data or backup files. Security problems: follow [SECURITY.md](SECURITY.md) instead.

FlexVPN is self-hosted: each operator runs and is responsible for their own installation,
Telegram bot, payments and VPN provider. Support is best-effort.

## فارسی

<div dir="rtl">

۱. **ابتدا راهنماها را بخوانید:** [راهنمای نصب](docs/installation/README.fa.md)،
[رفع اشکال](docs/TROUBLESHOOTING.fa.md) و [پرسش‌های متداول](docs/FAQ.fa.md).

۲. **اطلاعات عیب‌یابی را روی سرور جمع کنید:**

```sh
sudo flexvpn status
sudo flexvpn doctor
sudo flexvpn logs --errors
```

این دستورها اسرار را پنهان می‌کنند، اما پیش از اشتراک‌گذاری خروجی را بخوانید و دامنه‌ها، شناسه‌ها
یا هر چیزی را که خصوصی می‌دانید حذف کنید.

۳. **یک issue باز کنید** و از قالب گزارش اشکال یا درخواست قابلیت استفاده کنید. نسخهٔ Ubuntu، کامیت
FlexVPN (که `flexvpn status` نشان می‌دهد)، رفتار مورد انتظار و آنچه رخ داد را بنویسید.

هرگز توکن ربات، رمز عبور، کلید API، شمارهٔ کارت یا حساب بانکی، رسید، متن پیامک، دادهٔ مشتری یا
فایل پشتیبان را منتشر نکنید. برای مشکلات امنیتی [SECURITY.md](SECURITY.md) را دنبال کنید.

FlexVPN خودمیزبان است: هر اپراتور مسئول نصب، ربات تلگرام، پرداخت‌ها و سرویس‌دهندهٔ VPN خودش است.
پشتیبانی بر اساس بهترین تلاش است.

</div>
