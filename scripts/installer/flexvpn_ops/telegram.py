"""Operator-consented, non-destructive Telegram Bot API checks.

Only getMe, getWebhookInfo and (with explicit consent) sendMessage are used. getUpdates is never
called: it would steal or acknowledge updates of a bot that is already running elsewhere.
"""

from __future__ import annotations

import json
import os
import ssl
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

from flexvpn_ops import visible_text

DEFAULT_API = "https://api.telegram.org"


def api_base() -> str:
    # Test hook: only a loopback fake server may replace the real API.
    override = os.environ.get("FLEXVPN_OPS_TELEGRAM_API", "")
    if override.startswith(("http://127.0.0.1:", "http://localhost:")):
        return override.rstrip("/")
    return DEFAULT_API


@dataclass
class Result:
    ok: bool
    kind: str  # ok | unauthorized | forbidden | not_found | unreachable | error
    detail: str
    data: dict[str, Any]


def _call(token: str, method: str, params: dict[str, Any] | None = None) -> Result:
    url = f"{api_base()}/bot{token}/{method}"
    body = urllib.parse.urlencode(params or {}).encode() if params else None
    request = urllib.request.Request(url, data=body, method="POST" if body else "GET")
    try:
        with urllib.request.urlopen(request, timeout=15) as response:  # noqa: S310
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        try:
            payload = json.loads(error.read().decode("utf-8"))
        except (ValueError, OSError):
            payload = {}
        description = str(payload.get("description", ""))[:200].replace(token, "[REDACTED]")
        kind = {401: "unauthorized", 403: "forbidden", 400: "not_found", 409: "conflict"}.get(error.code, "error")
        return Result(False, kind, description or f"HTTP {error.code}", {})
    except (TimeoutError, urllib.error.URLError, ssl.SSLError, OSError, ValueError) as error:
        reason = getattr(error, "reason", error)
        return Result(False, "unreachable", type(reason).__name__, {})
    if not isinstance(payload, dict) or not payload.get("ok"):
        return Result(False, "error", "Unexpected Bot API response", {})
    result = payload.get("result")
    return Result(True, "ok", "", result if isinstance(result, dict) else {"value": result})


def get_me(token: str) -> Result:
    return _call(token, "getMe")


def webhook_info(token: str) -> Result:
    return _call(token, "getWebhookInfo")


class InternalNameError(ValueError):
    """Issue #93: a Telegram message of the server tools named the internal project."""


def send_message(token: str, chat_id: int, text: str) -> Result:
    # Every Telegram message the installer and manager send passes here; the project's internal
    # name (any spelling) never reaches a chat. A developer mistake fails loudly, nothing is sent.
    if visible_text.contains_internal(text, strict=True):
        raise InternalNameError("Refusing to send a Telegram message that names the internal project.")
    return _call(token, "sendMessage", {"chat_id": chat_id, "text": text})


def explain(result: Result, *, action: str) -> str:
    if result.kind == "unauthorized":
        return f"{action}: Telegram rejected the token (revoked or mistyped)."
    if result.kind == "forbidden":
        return f"{action}: Telegram refused. The owner has not pressed START in this bot yet, or has blocked it."
    if result.kind == "not_found":
        return f"{action}: chat not found. The owner has probably not started this bot yet."
    if result.kind == "unreachable":
        return f"{action}: api.telegram.org is not reachable from this server ({result.detail})."
    return f"{action}: {result.detail or 'unexpected error'}"
