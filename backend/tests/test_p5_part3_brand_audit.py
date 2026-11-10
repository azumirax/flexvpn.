"""P5-U14 mechanical brand audit: no hard-coded commercial "FlexVPN/Flex" in customer- or
Admin-visible copy. Every remaining literal is listed here with the reason it is not commercial
copy; a new one fails this test until it is classified (docs/P5_PART3_BRAND_AUDIT.md)."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LITERAL = re.compile(r"FlexVPN|FLEXVPN(?!_)|Flex OS|Flex 360|\bFlex\b|فلکس")
SOURCES = [
    *ROOT.glob("backend/src/flexvpn/**/*.py"),
    *ROOT.glob("apps/admin/app/**/*.tsx"),
    *ROOT.glob("apps/admin/app/**/*.ts"),
    *ROOT.glob("apps/admin/components/*.tsx"),
    *ROOT.glob("apps/admin/lib/*.ts"),
    *ROOT.glob("apps/payment/app/**/*.ts*"),
]
# (relative path, fragment of the line): internal identifiers, comments, defaults and the
# brand page's own explanations. Header names (X-FlexVPN-*) and env vars (FLEXVPN_*) never match.
ALLOWED = {
    ("backend/src/flexvpn/__init__.py", '"""FlexVPN modular application package."""'),
    ("backend/src/flexvpn/bot.py", "native FlexVPN customer bot"),
    ("backend/src/flexvpn/link_rotation.py", "FlexVPN persists only SHA-256"),
    ("backend/src/flexvpn/operations_api.py", '"""Flex OS read-only operations adapters'),
    ("backend/src/flexvpn/admin_directory.py", "Existing verified FlexVPN Telegram identities"),
    ("backend/src/flexvpn/service_labels.py", "Durable FlexVPN-only service labels"),
    ("backend/src/flexvpn/identity.py", "An existing active verified FlexVPN user is required"),
    ("backend/src/flexvpn/api.py", 'FastAPI(title="FlexVPN"'),  # OpenAPI title, not served UI
    ("backend/src/flexvpn/bootstrap.py", "FlexVPN first-install wizard"),  # English server CLI
    ("backend/src/flexvpn/bootstrap.py", 'None keeps "FlexVPN"'),
    ("backend/src/flexvpn/backups.py", "FlexVPN backup"),  # operator's private backup chat
    ("backend/src/flexvpn/branding.py", "FlexVPN"),  # the default brand itself
    ("backend/src/flexvpn/branding.py", "FLEXVPN"),
    ("backend/src/flexvpn/branding.py", "flex"),
    ("backend/src/flexvpn/bot_content.py", 'brand: str = "FlexVPN"'),
    # Home image: the detector that keeps internal names out of the drawn title.
    ("backend/src/flexvpn/telegram_bot/dashboard.py", "INTERNAL_BRANDS = re.compile("),
    ("backend/src/flexvpn/telegram_bot/dashboard.py", 'brand: str = "FlexVPN"'),
    ("apps/admin/components/shell.tsx", 'profile.brand || "FlexVPN"'),
    ("apps/admin/lib/brand-server.ts", 'DEFAULT_BRAND = "FlexVPN"'),
    # Issue #89: the payment Mini App's detector that keeps internal names away from customers.
    ("apps/payment/app/brand-name.ts", "const INTERNAL_BRANDS = "),
    ("apps/admin/app/branding/page.tsx", "(مثلاً «Flex»)"),
    ("apps/admin/app/branding/page.tsx", "FlexVPN/فلکس"),
}


def _comment(line: str) -> bool:
    stripped = line.strip()
    return stripped.startswith(("#", "//", "/*", "*")) or stripped.startswith('"""')


def test_no_unclassified_commercial_brand_literal():
    unexpected = []
    for path in SOURCES:
        relative = path.relative_to(ROOT).as_posix()
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not LITERAL.search(line.replace("X-FlexVPN", "")):
                continue
            if _comment(line) and "fastapi" not in line.lower():
                continue  # comments and docstrings are never shown to anyone
            if any(relative == file and fragment in line for file, fragment in ALLOWED):
                continue
            unexpected.append(f"{relative}:{number}: {line.strip()[:120]}")
    assert unexpected == []


def test_every_allowance_still_exists():
    for file, fragment in ALLOWED:
        assert fragment in (ROOT / file).read_text(encoding="utf-8"), (file, fragment)
