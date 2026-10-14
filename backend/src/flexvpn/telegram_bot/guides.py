"""Connection-guide platforms shared by the guides menu and the service link screen (P6-9)."""

from flexvpn.customer_controls import GuideConfiguration, PlatformGuide
from flexvpn.telegram_bot import presentation as p

PLATFORM_NAMES = {"android": "اندروید", "ios": "آیفون (iOS)", "windows": "ویندوز", "macos": "مک"}
# Owner-approved client apps, shown until the Admin configures that platform's guide. Download
# links are never invented: the customer installs from the official store.
BUILTIN_GUIDE_APPS = {
    "android": ("v2rayNG", "HAPP"),
    "ios": ("Streisand", "HAPP"),
    "windows": ("NetMod",),
    "macos": ("Streisand", "HAPP"),
}
# Long Admin instructions collapse into an expandable quote instead of a wall of text.
EXPAND_AFTER = 500


def guide_platforms(config: GuideConfiguration) -> list[str]:
    """Enabled Admin guides first; platforms the Admin never configured use the built-in apps."""
    configured = sorted(config.platforms, key=lambda item: (item.display_order, item.platform))
    named = {item.platform for item in config.platforms}
    return [item.platform for item in configured if item.enabled] + [
        platform for platform in PLATFORM_NAMES if platform not in named
    ]


def builtin_guide(platform: str, *, with_link: bool = True) -> p.Screen:
    apps = BUILTIN_GUIDE_APPS[platform]
    link = (
        "لینک اتصال را با دکمهٔ «کپی لینک اتصال» کپی کنید."
        if with_link
        else "از «سرویس‌های من» › سرویس › «لینک اتصال»، لینک را کپی کنید."
    )
    return p.screen(
        p.Title("device", f"{PLATFORM_NAMES[platform]} — {' یا '.join(apps)}"),
        p.quote(
            f"1. یکی از برنامه‌های {'، '.join(apps)} را از فروشگاه رسمی دستگاه خود نصب کنید.",
            f"2. {link}",
            "3. در برنامه، گزینهٔ افزودن یا وارد کردن لینک از کلیپ‌بورد را بزنید.",
            "4. سرویس افزوده‌شده را انتخاب و متصل کنید.",
        ),
    )


def builtin_guide_text(platform: str, *, with_link: bool = True) -> str:
    return builtin_guide(platform, with_link=with_link).html()


def configured_guide(guide: PlatformGuide, *, steps: bool = False) -> p.Screen:
    """An Admin-configured guide: recommended app first, then alternatives' own notes."""
    value = p.screen(
        p.Title("device", f"{PLATFORM_NAMES[guide.platform]} — {guide.recommended.name}")
    )
    if steps:
        value.add(
            p.quote(
                "1. برنامه را نصب کنید.",
                "2. لینک اتصال را کپی کنید.",
                "3. طبق راهنمای زیر لینک را در برنامه وارد کنید.",
            )
        )
    # Telegram messages hold 4096 characters; Admin notes share a budget below that.
    budget = 3200
    for name, notes in [(None, guide.recommended.instructions)] + [
        (app.name, app.instructions) for app in guide.alternatives
    ]:
        notes = notes.strip()
        if not notes or budget <= 0:
            continue
        if len(notes) > budget:
            notes = notes[:budget].rstrip() + " …"
        budget -= len(notes)
        value.add(
            p.Section("guide", "راهنمای نصب") if name is None else p.Section("download", name),
            p.quote(*notes.splitlines(), expandable=len(notes) > EXPAND_AFTER),
        )
    return value
