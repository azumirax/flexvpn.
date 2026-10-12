"""Connection-guide platforms shared by the guides menu and the service link screen (P6-9)."""

from flexvpn.customer_controls import GuideConfiguration

PLATFORM_NAMES = {"android": "اندروید", "ios": "آیفون (iOS)", "windows": "ویندوز", "macos": "مک"}
# Owner-approved client apps, shown until the Admin configures that platform's guide. Download
# links are never invented: the customer installs from the official store.
BUILTIN_GUIDE_APPS = {
    "android": ("v2rayNG", "HAPP"),
    "ios": ("Streisand", "HAPP"),
    "windows": ("NetMod",),
    "macos": ("Streisand", "HAPP"),
}


def guide_platforms(config: GuideConfiguration) -> list[str]:
    """Enabled Admin guides first; platforms the Admin never configured use the built-in apps."""
    configured = sorted(config.platforms, key=lambda item: (item.display_order, item.platform))
    named = {item.platform for item in config.platforms}
    return [item.platform for item in configured if item.enabled] + [
        platform for platform in PLATFORM_NAMES if platform not in named
    ]


def builtin_guide_text(platform: str, *, with_link: bool = True) -> str:
    apps = BUILTIN_GUIDE_APPS[platform]
    link = (
        "۲. لینک اتصال را با دکمهٔ زیر کپی کنید.\n"
        if with_link
        else "۲. از «سرویس‌های من» › سرویس › «لینک اتصال»، لینک را کپی کنید.\n"
    )
    return (
        f"<b>{PLATFORM_NAMES[platform]} — {' یا '.join(apps)}</b>\n"
        f"۱. یکی از برنامه‌های {'، '.join(apps)} را از فروشگاه رسمی دستگاه خود نصب کنید.\n"
        + link
        + "۳. در برنامه، گزینهٔ افزودن یا وارد کردن لینک از کلیپ‌بورد را بزنید.\n"
        "۴. سرویس افزوده‌شده را انتخاب و متصل کنید."
    )
