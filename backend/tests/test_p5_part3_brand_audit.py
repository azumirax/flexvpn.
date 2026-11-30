"""Issue #93 source audit (supersedes the P5-U14 allow-list): no visible internal-name text.

The owner's directive: the project's internal name, in any case, spacing, hyphenation, Unicode
look-alike or Persian spelling, never appears in anything a customer, an admin or the owner can
see. There is no allow-list for visible copy any more, also not for examples, help texts, test
messages, defaults or error messages.

Scope (source; rendered output is tested in test_issue93_bot_crawl.py and
test_issue93_brand_guard.py):
- every string constant of the backend package (docstrings and comments are never shown);
- every non-comment line of the Admin and payment Mini App code, and CSS `content:` values;
- every Telegram message text the server installer and manager send.

Detection is `brand_guard.contains_internal(strict=True)`. The only exemptions are technical
identifiers that are never rendered (`TECHNICAL`): HTTP header and cookie names, environment
variables, npm workspace names, lowercase module paths, Redis/ownership keys, SQL identifiers,
file paths, the stored backup-archive prefix, three named browser storage keys and the Celery
application name (first argument of `Celery(...)`, it names task routes). They are
lowercase or joined identifier shapes only; `test_exemptions_never_hide_a_visible_spelling`
proves that no brand-like spelling can pass through them.
"""

import ast
import json
import re
from pathlib import Path
from types import SimpleNamespace

from flexvpn import brand_guard

ROOT = Path(__file__).resolve().parents[2]
VECTORS = json.loads((Path(__file__).parent / "internal_name_vectors.json").read_text("utf-8"))
TECHNICAL = re.compile(
    r"X-FlexVPN-[A-Za-z-]+|x-flexvpn-[a-z-]+"  # HTTP headers
    r"|__Host-flexvpn_[a-z_]+"  # cookie names
    r"|FLEXVPN_[A-Z0-9_]*"  # environment variables
    r"|@flexvpn/[a-z-]+"  # npm workspace names
    r"|(?<![A-Za-z])flexvpn(?=[._:/-])"  # modules, keys, paths, archive prefix
    r"|(?<=[._:/@-])flexvpn(?![A-Za-z])"  # path and URL segments, DB names
    r"|flexvpn_[a-z0-9_]+"  # SQL functions, channels, DB roles
    # Browser storage keys of the Admin (history state, theme); never rendered.
    r"|\"flexLayer\"|\"flexIndex\"|\"flexos:theme\""
)
WEB = [
    *ROOT.glob("apps/admin/app/**/*.ts"),
    *ROOT.glob("apps/admin/app/**/*.tsx"),
    *ROOT.glob("apps/admin/components/**/*.tsx"),
    *ROOT.glob("apps/admin/components/**/*.ts"),
    *ROOT.glob("apps/admin/lib/**/*.ts"),
    *ROOT.glob("apps/payment/app/**/*.ts"),
    *ROOT.glob("apps/payment/app/**/*.tsx"),
]
CSS = [*ROOT.glob("apps/admin/app/**/*.css"), *ROOT.glob("apps/payment/app/**/*.css")]
COMMENT = re.compile(r"^\s*(//|\*|/\*|\{/\*)")


def _visible(value: str) -> bool:
    return brand_guard.contains_internal(TECHNICAL.sub(" ", value), strict=True)


def _docstrings(tree: ast.AST) -> set[int]:
    found = set()
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if (
            isinstance(node, ast.Module | ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
            and body
            and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
        ):
            found.add(id(body[0].value))
    return found


def _celery_names(tree: ast.AST) -> set[int]:
    return {
        id(node.args[0])
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "Celery"
        and node.args
    }


def _python_strings(path: Path) -> list[tuple[int, str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    skipped = _docstrings(tree) | _celery_names(tree)
    return [
        (node.lineno, node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in skipped
    ]


def test_detector_agrees_with_the_shared_vectors():
    for vector in VECTORS["vectors"]:
        text = vector["text"]
        assert brand_guard.contains_internal(text) is vector["word"], text
        assert brand_guard.contains_internal(text, strict=True) is vector["strict"], text


def test_backend_string_constants_never_name_the_project():
    found = [
        f"{path.relative_to(ROOT)}:{line}: {value[:100]!r}"
        for path in sorted((ROOT / "backend/src/flexvpn").rglob("*.py"))
        for line, value in _python_strings(path)
        if _visible(value)
    ]
    assert found == []


def test_admin_and_payment_code_never_name_the_project():
    found = []
    for path in sorted(WEB):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if COMMENT.match(line):
                continue  # comments are never rendered
            code = re.sub(r"(?<![:\"'`])//\s.*$", "", line)  # trailing comment, not a URL
            if _visible(code):
                found.append(f"{path.relative_to(ROOT)}:{number}: {line.strip()[:120]}")
    assert found == []
    assert len(WEB) > 100  # the globs really cover both apps


def test_css_generated_content_never_names_the_project():
    content = re.compile(r"\bcontent:\s*([\"'])(.*?)\1")
    found = [
        f"{path.relative_to(ROOT)}: {match.group(2)}"
        for path in CSS
        for match in content.finditer(path.read_text(encoding="utf-8"))
        if _visible(match.group(2))
    ]
    assert found == []


def _module_constants(tree: ast.Module) -> dict[str, str]:
    return {
        target.id: node.value.value
        for node in tree.body
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
        for target in node.targets
        if isinstance(target, ast.Name) and isinstance(node.value.value, str)
    }


def test_every_server_manager_telegram_message_is_neutral():
    """Issue #93 screenshot 2: `bot test-message`/`switch-bot` sent the internal name."""
    package = ROOT / "scripts/installer/flexvpn_ops"
    messages = []
    for path in sorted(package.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        constants = _module_constants(tree)
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "send_message"
            ):
                continue
            text = node.args[2] if len(node.args) > 2 else None
            if isinstance(text, ast.Constant) and isinstance(text.value, str):
                messages.append((path.name, text.value))
            elif isinstance(text, ast.Name) and text.id in constants:
                messages.append((path.name, constants[text.id]))
            elif path.name == "cli.py" and isinstance(text, ast.Name) and text.id == "text":
                # Issue #102: `flexvpn watch` sends only watch.MESSAGES, reviewed below
                messages.append(("watch", None))
            else:  # a computed text must be reviewed and added to this audit
                raise AssertionError(f"{path.name}:{node.lineno}: unreviewed Telegram text")
    assert {name for name, _ in messages} == {"cli.py", "install.py", "watch"}
    assert len(messages) == 4  # owner test message, switch-bot test, installation test, watch
    for name, text in messages:
        assert text is None or not brand_guard.contains_internal(text, strict=True), (name, text)
    watch = _watch_module()
    samples = {
        "used": 91, "label": "backups", "free": "1.0", "name": "worker", "state": "exited",
        "count": 3, "age": "never", "minutes": 15, "depth": 9, "wait": 5, "text": "x",
    }  # fmt: skip
    for key, template in watch.MESSAGES.items():
        assert not brand_guard.contains_internal(template.format(**samples), strict=True), key
    for label in watch.DISK_LABELS:
        assert not brand_guard.contains_internal(label, strict=True), label
    # the server label falls back to a neutral one when the instance name is not neutral
    named = SimpleNamespace(name="Flex" + "VPN")
    assert watch.server_label(named) == "this server"


def _watch_module():  # type: ignore[no-untyped-def]
    import importlib
    import sys

    sys.path.insert(0, str(ROOT / "scripts/installer"))
    try:
        return importlib.import_module("flexvpn_ops.watch")
    finally:
        sys.path.remove(str(ROOT / "scripts/installer"))


def test_exemptions_never_hide_a_visible_spelling():
    brand_like = [v["text"] for v in VECTORS["vectors"] if v["word"]]
    assert len(brand_like) > 40
    for text in brand_like:
        assert _visible(text), text
    # The reported leaks themselves.
    for text in ("مثلاً «Flex»", "تست FlexVPN", "FlexVPN server manager test message"):
        assert _visible(text), text
