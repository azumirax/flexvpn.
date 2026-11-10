# P5 Part 3 — commercial brand audit (P5-U14)

Mechanical search for `FlexVPN`, `FLEXVPN`, `Flex OS`, `Flex 360`, `Flex` and `فلکس` over the backend
package, the Admin app and the payment Mini App. Every hit is classified below; the same allow-list
is enforced by `backend/tests/test_p5_part3_brand_audit.py`, so a new visible literal fails CI.

## Replaced by the per-installation brand (visible commercial copy)
| Where | Before | Now |
| --- | --- | --- |
| Bot Home title (`bot_content.TEXTS["dashboard_title"]`) | «داشبورد FlexVPN» | «داشبورد {{brand}}» (Admin-editable) |
| Home PNG title (`telegram_bot/dashboard.py`) | baked «FLEXVPN» | the brand name (Persian or Latin) drawn with Vazirmatn since 2026-11-10 (spec §1.5); an internal or undrawable name shows «داشبورد»; cache key includes the brand |
| Notification templates | — | `{brand}` variable in every template |
| Admin shell (`components/shell.tsx`) | «Flex OS», «مرکز عملیات FlexVPN», «Flex OS FlexVPN» | brand from `/admin/me` |
| Admin page title (`app/layout.tsx`) | «Flex OS · مدیریت فلکس وی‌پی‌ان» | «<brand> · مدیریت» (per request) |
| Payment Mini App header and title | «FlexVPN», «پرداخت فلکس وی‌پی‌ان» | checkout `brand_name`, «پرداخت <brand>» |
| Admin sign-in notices (`components/ui.tsx`) | «ربات FlexVPN» | «ربات تلگرام فروشگاه» (no brand known before sign-in) |
| Admin hints (admins, new service, Pulse) | «ربات FlexVPN», «در FlexVPN» | «ربات فروشگاه», «در این سامانه» |
| Customer 360 link (`support-inbox.tsx`) | «Flex 360» | «نمای ۳۶۰» |
| Telegram bot display name / descriptions | set in BotFather («Flex») | owner-confirmed sync from the Brand page (read back) |

## Intentionally unchanged (internal, not commercial copy)
- Identifiers: `flexvpn` package/CLI, `FLEXVPN_*` environment variables, `X-FlexVPN-*` headers, database names, `flexvpn:<uuid>` ownership markers, Compose project names, backup archive names, session cookie names.
- Defaults that *are* the brand when nothing is configured: `branding.DEFAULT_NAME/DEFAULT_WORDMARK`, the fallback in the Admin shell, `brand-server.ts`, renderer default arguments.
- Payment Mini App (Issue #89): never shows an internal name. Without a valid configured brand, or when the backend returns its internal default, the page and its title use the neutral «پرداخت» (`apps/payment/app/brand-name.ts`; its `INTERNAL_BRANDS` detector is the only literal).
- Bot Home image (spec §1.5, 2026-11-10): the same rule; `telegram_bot/dashboard.py` `INTERNAL_BRANDS` mirrors the payment detector and the image falls back to «داشبورد».
- Operator surfaces: English server installer/manager ("FlexVPN installer"), bootstrap CLI help, the FastAPI OpenAPI title (docs are not served to customers), the caption of archives sent to the operator's private backup chat.
- Comments and docstrings ("Flex OS", "Flex Studio", "Flex Spotlight" are internal design-system names).
- The Brand page's own explanations that name the old title («مثلاً «Flex»», «FlexVPN/فلکس»).

## Owner-customized texts
Texts the owner already edited are never rewritten automatically. The Brand page lists those that still spell FlexVPN/فلکس and replaces them with the placeholder only after a per-text confirmation; the previous version stays in the content history.

## Not covered (outside the Bot API / this repository)
- The bot `@username` (BotFather only) and the profile photo (not changed by the sync).
- Messages already in customers' chats.
- VPN client subscription/host "remarks" (removed from Part 3 scope by the owner).
