"""Stage 5.5 (Issue #86) synthetic UI previews: the real bot screens as Telegram-like images.

Each screen is produced by the real handler (or renderer) with synthetic data, exactly as the
tests do, then drawn as an approximate Telegram chat bubble with its inline keyboard and
official button styles. Rich screens are drawn from the actual `InputRichMessage` blocks. This
is NOT a Telegram client: fonts, spacing and colours are approximations, and real-device
rendering remains unverified.

    cd backend && uv run python tests/stage55_previews.py ../docs/assets/telegram/stage55

Needs the pre-installed Playwright (`node -e "require('playwright')"`); no database or network.
"""

import asyncio
import base64
import html
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from aiogram.types import InlineKeyboardMarkup

from flexvpn.customer_history import HistoryItem
from flexvpn.customer_wallet import AccountSummary
from flexvpn.telegram_bot import presentation as p
from flexvpn.telegram_bot.callbacks import pack_uuid
from flexvpn.telegram_bot.dashboard import DashboardStats, render_png
from flexvpn.telegram_bot.domain import (
    CheckoutOfferView,
    DashboardView,
    PlanView,
    ServicePage,
    ServiceView,
    TestOfferView,
)
from flexvpn.telegram_bot.routers import commerce, customer, history, services, start, wallet
from flexvpn.telegram_bot.routers.common import (
    MAIN_MENU_EMOJI_KEYS,
    home_caption,
    main_menu_rows,
)
from flexvpn.telegram_bot.ui import button, keyboard

ACTOR = SimpleNamespace(user_id=uuid4())
WIDTHS = (320, 375, 414)
STYLE_COLOURS = {"primary": "#3390ec", "success": "#31b545", "danger": "#e53935", None: "#5b6b7a"}
WORDMARK = "AZUMI VPN"  # synthetic brand; the bot draws the installation's configured one


def _service(**values) -> ServiceView:
    base = dict(
        id=uuid4(),
        label="سرویس اصلی",
        kind="paid",
        state="active",
        plan_name="ماهانه ۵۰ گیگ",
        remaining_bytes=32 * 1024**3,
        purchased_bytes=50 * 1024**3,
        expiry_at=datetime(2026, 12, 6, 18, 0, tzinfo=UTC),
        auto_renew_enabled=False,
        auto_renew_state=None,
        auto_renew_reason=None,
        remaining_seconds=26 * 86400,
        checked_at=datetime(2026, 11, 8, 18, 30, tzinfo=UTC),
    )
    base.update(values)
    return ServiceView(**base)


class Capture:
    """Records the last screen a handler sent through `edit_or_send`."""

    def __init__(self) -> None:
        self.text = ""
        self.markup: InlineKeyboardMarkup | None = None
        self.rich: p.Screen | None = None

    async def __call__(self, _event, text, markup, **kwargs):
        self.text, self.markup, self.rich = text, markup, kwargs.get("rich")


def _run(module, coroutine_factory) -> Capture:
    capture = Capture()
    with (
        patch.object(module, "edit_or_send", capture),
        patch.object(
            module, "ensure_current_membership", AsyncMock(return_value=True), create=True
        ),
    ):
        asyncio.run(coroutine_factory())
    return capture


def _day(day: int) -> datetime:
    return datetime(2026, 11, day, tzinfo=UTC)


def _callback(data: str) -> SimpleNamespace:
    return SimpleNamespace(id=str(uuid4()), data=data, answer=AsyncMock(), message=None)


def _rich() -> SimpleNamespace:
    return SimpleNamespace(rich=AsyncMock(return_value=True))


# ---------------------------------------------------------------- HTML drawing


def _keyboard_html(markup: InlineKeyboardMarkup | None) -> str:
    if markup is None:
        return ""
    rows = []
    for row in markup.inline_keyboard:
        cells = []
        for item in row:
            colour = STYLE_COLOURS.get(getattr(item, "style", None), STYLE_COLOURS[None])
            cells.append(
                f'<div class="key" style="background:{colour}">{html.escape(item.text)}</div>'
            )
        rows.append(f'<div class="row">{"".join(cells)}</div>')
    return f'<div class="keyboard">{"".join(rows)}</div>'


def _rich_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return html.escape(value).replace("\n", "<br>")
    if isinstance(value, list):
        return "".join(_rich_text(item) for item in value)
    kind = getattr(value, "type", "")
    inner = _rich_text(getattr(value, "text", ""))
    if kind == "bold":
        return f"<b>{inner}</b>"
    if kind == "italic":
        return f"<i>{inner}</i>"
    if kind == "code":
        return f"<code>{inner}</code>"
    if kind == "custom_emoji":
        return html.escape(value.alternative_text)
    return inner


def _rich_html(content: p.Screen) -> str:
    out = []
    for block in content.rich().blocks:
        kind = block.type
        if kind == "heading":
            tag = "h2" if block.size <= 2 else "h4"
            out.append(f"<{tag}>{_rich_text(block.text)}</{tag}>")
        elif kind == "paragraph":
            out.append(f"<p>{_rich_text(block.text)}</p>")
        elif kind == "table":
            rows = "".join(
                "<tr>" + "".join(f"<td>{_rich_text(cell.text)}</td>" for cell in row) + "</tr>"
                for row in block.cells
            )
            out.append(f"<table>{rows}</table>")
        elif kind == "blockquote":
            inner = "".join(f"<p>{_rich_text(b.text)}</p>" for b in block.blocks)
            out.append(f"<blockquote>{inner}</blockquote>")
        elif kind == "expandable_blockquote":
            out.append(f"<blockquote>{_rich_text(block.text)}</blockquote>")
    return "".join(out)


def _bubble(
    *,
    text: str = "",
    rich: p.Screen | None = None,
    image: bytes | None = None,
    markup: InlineKeyboardMarkup | None = None,
    label: str = "",
) -> str:
    body = (
        f'<div class="rich">{_rich_html(rich)}</div>'
        if rich is not None
        else f'<div class="text">{p.without_custom_emoji(text)}</div>'
    )
    picture = (
        f'<img src="data:image/png;base64,{base64.b64encode(image).decode()}">' if image else ""
    )
    tag = f'<div class="tag">{html.escape(label)}</div>' if label else ""
    return f'<div class="bubble">{tag}{body}{picture}</div>{_keyboard_html(markup)}'


CSS = "".join(
    (
        "body{margin:0;background:#cfd8c4;color:#111;",
        'font:15px/1.45 "Vazirmatn","Noto Sans Arabic","DejaVu Sans",sans-serif}',
        ".chat{padding:12px 10px}",
        ".banner{font:11px sans-serif;direction:ltr;text-align:center;color:#334;",
        "background:#fff9;border-radius:8px;padding:4px;margin-bottom:8px}",
        ".bubble{background:#fff;border-radius:14px;padding:8px 11px;margin-bottom:4px;",
        "box-shadow:0 1px 1px #0002}",
        ".tag{font-size:11px;color:#2a7;margin-bottom:4px}",
        ".text{white-space:pre-wrap}",
        ".text blockquote,.rich blockquote{margin:4px 0;padding:3px 9px;",
        "border-right:3px solid #3390ec;background:#3390ec14;border-radius:4px;",
        "white-space:pre-wrap}",
        "code{background:#eef;padding:0 3px;border-radius:3px;direction:ltr;unicode-bidi:isolate}",
        ".bubble img{width:100%;border-radius:10px;margin-top:6px;display:block}",
        ".rich h2{font-size:18px;margin:2px 0 6px}",
        ".rich h4{font-size:15px;margin:8px 0 4px}",
        ".rich p{margin:4px 0}",
        ".rich table{border-collapse:collapse;width:100%;margin:4px 0}",
        ".rich td{border:1px solid #dde;padding:3px 6px}",
        ".rich tr:nth-child(even){background:#f4f6fa}",
        ".keyboard{margin-bottom:12px}",
        ".row{display:flex;gap:4px;margin-top:4px}",
        ".key{flex:1;color:#fff;text-align:center;border-radius:8px;padding:8px 4px;",
        "font-size:14px;",
        "white-space:nowrap;overflow:hidden;text-overflow:ellipsis}",
    )
)
BANNER = "Synthetic preview of a real bot screen (Stage 5.5) — not a Telegram client"
PAGE = (
    '<!doctype html><html lang="fa" dir="rtl"><head><meta charset="utf-8">'
    "<style>" + CSS + '</style></head><body><div class="chat">'
    '<div class="banner">' + BANNER + "</div>{content}</div></body></html>"
)


# ---------------------------------------------------------------- screens


def screens() -> dict[str, str]:
    emoji = p.appearance.snapshot(MAIN_MENU_EMOJI_KEYS)
    stats = DashboardStats(1_250_005, 2, 7)
    view = DashboardView(stats, False, False, topup_enabled=True, wordmark=WORDMARK)
    admin = DashboardView(stats, False, True, True, "https://admin.example.test", True, WORDMARK)
    out: dict[str, str] = {}
    caption = home_caption(view, {"dashboard_title": "داشبورد", "welcome": ""}, first=False)
    out["home"] = _bubble(
        text=caption,
        image=render_png(stats, WORDMARK),
        markup=keyboard(main_menu_rows(view, emoji)),
    )
    for name, dash in (("more-customer", view), ("more-admin", admin)):
        domain = SimpleNamespace(dashboard=MagicMock(return_value=dash))
        shot = _run(
            customer, lambda d=domain: customer.more_screen(_callback("menu:more"), ACTOR, d)
        )
        out[name] = _bubble(text=shot.text, markup=shot.markup)

    summary = AccountSummary(
        987654321, "sample_user", datetime(2026, 1, 3, tzinfo=UTC), 4_750_005, 2, 1, 5, 9, 7
    )
    domain = SimpleNamespace(
        account_summary=MagicMock(return_value=summary),
        texts=MagicMock(return_value={"terms": "x", "privacy": "x"}),
    )
    shot = _run(customer, lambda: customer.account_screen(_callback("menu:account"), ACTOR, domain))
    out["account-classic"] = _bubble(text=shot.text, markup=shot.markup)
    shot = _run(
        customer, lambda: customer.account_screen(_callback("menu:account"), ACTOR, domain, _rich())
    )
    out["account-rich"] = _bubble(rich=shot.rich, markup=shot.markup, label="Rich")

    offer = TestOfferView(uuid4(), "تست یک‌روزه", "", 1024**3, 86400)
    for name, value in (
        ("test-available", ([offer], "available")),
        ("test-used", ([], "used")),
        ("test-unavailable", ([], "unavailable")),
    ):
        domain = SimpleNamespace(test_offer_status=MagicMock(return_value=value))
        shot = _run(
            customer,
            lambda d=domain: customer.test_offers_screen(
                _callback("menu:test"), object(), ACTOR, d
            ),
        )
        out[name] = _bubble(text=shot.text, markup=shot.markup)

    listings = {
        "services-empty": ServicePage([], 0, 1),
        "services-list": ServicePage(
            [
                _service(),
                _service(label="سرویس دوم", state="expired", remaining_seconds=0),
                _service(label="تست", kind="trial", state="on_hold"),
                _service(label="پنل قبلی", renewal_closed=True),
            ],
            0,
            1,
        ),
    }
    for name, listing in listings.items():
        domain = SimpleNamespace(services_page=MagicMock(return_value=listing))
        shot = _run(
            services, lambda d=domain: services.services_list(_callback("menu:services"), ACTOR, d)
        )
        out[name] = _bubble(text=shot.text, markup=shot.markup)

    for name, item, rich in (
        ("service-active", _service(), False),
        ("service-active-rich", _service(), True),
        ("service-expired", _service(state="expired", remaining_seconds=0), False),
        ("service-legacy-expired", _service(state="expired", renewal_closed=True), False),
        ("service-exhausted", _service(remaining_bytes=0), False),
    ):
        domain = SimpleNamespace(service_detail=MagicMock(return_value=(item, 0)))
        presentation = _rich() if rich else None
        shot = _run(
            services,
            lambda d=domain, s=item, r=presentation: services.service_detail(
                _callback(f"svc:{pack_uuid(s.id)}"), ACTOR, d, r
            ),
        )
        out[name] = (
            _bubble(rich=shot.rich, markup=shot.markup, label="Rich")
            if rich
            else _bubble(text=shot.text, markup=shot.markup)
        )
    item = _service(auto_renew_enabled=True)
    domain = SimpleNamespace(service=MagicMock(return_value=item))
    shot = _run(
        services,
        lambda: services.service_settings(
            _callback(f"svc-set:{pack_uuid(item.id)}"), ACTOR, domain
        ),
    )
    out["service-settings"] = _bubble(text=shot.text, markup=shot.markup)

    plan = PlanView(uuid4(), "ماهانه ۵۰ گیگ", 50 * 1024**3, 30, 3_500_005)
    for name, cash in (("checkout-no-balance", 0), ("checkout-low-balance", 1_000_000)):
        offer_view = CheckoutOfferView(uuid4(), None, plan.price_rial, cash, 0, False)
        domain = SimpleNamespace(
            purchase_offer=MagicMock(return_value=(plan, offer_view)),
            quick_access=MagicMock(return_value=None),
        )
        shot = _run(
            commerce,
            lambda d=domain: commerce._purchase_screen(_callback("plan:x"), ACTOR, d, plan.id),
        )
        out[name] = _bubble(text=shot.text, markup=shot.markup)

    from flexvpn.customer_controls import SupportConfiguration
    from flexvpn.telegram_bot.wallet_domain import WalletOverview

    overview = WalletOverview(
        1_250_005,
        300_000,
        0,
        True,
        100_000,
        50_000_000,
        (500_000, 1_000_000),
        False,
        True,
        987654321,
        SupportConfiguration(),
    )
    domain = SimpleNamespace(wallet_overview=MagicMock(return_value=overview))
    shot = _run(
        wallet,
        lambda: wallet.wallet_screen(_callback("menu:wallet"), ACTOR, domain, AsyncMock()),
    )
    out["wallet"] = _bubble(text=shot.text, markup=shot.markup)

    items = [
        HistoryItem(
            uuid4(), "order", "purchase", 3_500_005, datetime(2026, 11, 8, tzinfo=UTC), "unpaid"
        ),
        HistoryItem(
            uuid4(), "order", "renewal", 3_500_005, datetime(2026, 11, 2, tzinfo=UTC), "paid"
        ),
        HistoryItem(
            uuid4(), "topup", "topup", 1_000_000, datetime(2026, 10, 30, tzinfo=UTC), "paid"
        ),
    ]
    domain = SimpleNamespace(history_page=MagicMock(return_value=(items, True)))
    shot = _run(
        history, lambda: history.render_list(_callback("menu:history"), ACTOR, domain, "a", 0)
    )
    out["history"] = _bubble(text=shot.text, markup=shot.markup)

    buy = keyboard([[button("خرید سرویس", callback_data="menu:buy", style="primary")]])
    from flexvpn.referrals import commission_detail, invite_detail

    out["notice-invite-1"] = _bubble(text=html.escape("👥 " + invite_detail(1)))
    out["notice-invite-3"] = _bubble(text=html.escape("👥 " + invite_detail(3)), label="edited")
    out["notice-commission-1"] = _bubble(
        text=html.escape("👥 " + commission_detail(count=1, total_rial=350_000, rate_bps=1000)),
        markup=buy,
    )
    out["notice-commission-2"] = _bubble(
        text=html.escape("👥 " + commission_detail(count=2, total_rial=700_005)),
        markup=buy,
        label="edited",
    )
    out["rich-preview"] = _bubble(rich=start.RICH_PREVIEW, label="Rich sample") + _bubble(
        text=start.PREVIEW_QUESTION.html(), markup=start._preview_markup()
    )
    shot = Capture()
    with (
        patch.object(commerce, "edit_or_send", shot),
        patch.object(commerce, "answer", AsyncMock()),
    ):
        asyncio.run(commerce.session_expired(_callback("co:x")))
    out["error-session-expired"] = _bubble(text=shot.text, markup=shot.markup)
    return out


SHOOT = """
const { chromium } = require('playwright');
(async () => {
  const jobs = JSON.parse(process.argv[1]);
  const browser = await chromium.launch();
  for (const job of jobs) {
    const viewport = { width: job.width, height: 200 };
    const page = await browser.newPage({ viewport, deviceScaleFactor: 1 });
    await page.goto('file://' + job.html);
    await page.screenshot({ path: job.png, fullPage: true });
    await page.close();
  }
  await browser.close();
})();
"""


def main(target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    work = target / ".html"
    work.mkdir(exist_ok=True)
    jobs = []
    for name, content in screens().items():
        source = work / f"{name}.html"
        source.write_text(PAGE.replace("{content}", content), encoding="utf-8")
        widths = WIDTHS if name in ("home", "more-admin", "service-active") else (375,)
        for width in widths:
            suffix = "" if width == 375 else f"-{width}"
            jobs.append(
                {"html": str(source), "png": str(target / f"{name}{suffix}.png"), "width": width}
            )
    subprocess.run(["node", "-e", SHOOT, json.dumps(jobs)], check=True)
    for file in work.iterdir():
        file.unlink()
    work.rmdir()


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
