"""Benchmark-only instrumentation, loaded by Python at start-up when this directory is on
PYTHONPATH (the bench compose override does that; installed instances never do).

With BENCH_SERVICE and BENCH_COUNT=1 set, every process of that container counts:
- calls of the public `flexvpn.brand_guard` functions, nested calls included, and the thread
  CPU time spent in the outermost brand_guard call;
- searches of the brand_guard regular expressions (match/search/finditer/sub calls);
- SQL statements sent through SQLAlchemy;
and writes them every two seconds to $BENCH_OUT_DIR/<service>-<pid>.json.

With BENCH_TELEGRAM_BASE set (the bot container), aiogram talks to that mock Bot API server
instead of api.telegram.org, so no request leaves the benchmark network.
"""

from __future__ import annotations

import json
import os
import threading
import time

SERVICE = os.environ.get("BENCH_SERVICE")


def _install() -> None:  # noqa: C901 - one-off instrumentation
    import re

    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    from flexvpn import brand_guard

    counts: dict[str, int] = {}
    state = {"cpu_ns": 0, "sql": 0}
    local = threading.local()
    lock = threading.Lock()

    def bump(key: str, amount: int = 1) -> None:
        with lock:
            counts[key] = counts.get(key, 0) + amount

    def wrap(name: str, function):  # type: ignore[no-untyped-def]
        def wrapper(*args, **kwargs):  # type: ignore[no-untyped-def]
            bump(f"call.{name}")
            depth = getattr(local, "depth", 0)
            local.depth = depth + 1
            started = time.thread_time_ns() if depth == 0 else 0
            try:
                return function(*args, **kwargs)
            finally:
                local.depth = depth
                if depth == 0:
                    with lock:
                        state["cpu_ns"] += time.thread_time_ns() - started

        wrapper.__wrapped__ = function  # type: ignore[attr-defined]
        return wrapper

    for name in dir(brand_guard):
        value = getattr(brand_guard, name)
        if callable(value) and not isinstance(value, type) and not name.startswith("__"):
            if getattr(value, "__module__", None) == "flexvpn.brand_guard":
                setattr(brand_guard, name, wrap(name, value))

    class CountingPattern:
        def __init__(self, name: str, pattern: re.Pattern[str]) -> None:
            self._name = name
            self._pattern = pattern

        def __getattr__(self, attribute: str):  # type: ignore[no-untyped-def]
            value = getattr(self._pattern, attribute)
            if attribute in ("search", "match", "fullmatch", "finditer", "findall", "sub", "subn"):

                def counted(*args, **kwargs):  # type: ignore[no-untyped-def]
                    bump(f"regex.{self._name}")
                    return value(*args, **kwargs)

                return counted
            return value

    for name in dir(brand_guard):
        value = getattr(brand_guard, name)
        if isinstance(value, re.Pattern):
            setattr(brand_guard, name, CountingPattern(name, value))

    @event.listens_for(Engine, "before_cursor_execute")
    def _sql(*_args, **_kwargs):  # type: ignore[no-untyped-def]
        with lock:
            state["sql"] += 1

    out = os.environ.get("BENCH_OUT_DIR", "/bench-out")

    def dump_forever() -> None:
        while True:
            time.sleep(2)
            with lock:
                payload = {
                    "service": SERVICE,
                    "pid": os.getpid(),
                    "at": time.time(),
                    "brand_guard_cpu_ns": state["cpu_ns"],
                    "sql_statements": state["sql"],
                    "counts": dict(counts),
                }
            path = os.path.join(out, f"{SERVICE}-{os.getpid()}.json")
            try:
                with open(path + ".tmp", "w") as handle:
                    json.dump(payload, handle)
                os.replace(path + ".tmp", path)
            except OSError:
                pass

    def start() -> None:
        threading.Thread(target=dump_forever, name="bench-dump", daemon=True).start()

    def after_fork() -> None:
        with lock:
            counts.clear()
            state["cpu_ns"] = 0
            state["sql"] = 0
        start()

    os.register_at_fork(after_in_child=after_fork)
    start()


def _telegram() -> None:
    base = os.environ.get("BENCH_TELEGRAM_BASE")
    if not base:
        return
    from aiogram.client.session.base import BaseSession
    from aiogram.client.telegram import TelegramAPIServer

    server = TelegramAPIServer.from_base(base)
    original = BaseSession.__init__

    def init(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        original(self, *args, **kwargs)
        self.api = server

    BaseSession.__init__ = init  # type: ignore[method-assign]


if SERVICE:
    try:
        # Counting adds a wrapper per call: CPU runs leave it off, count runs turn it on.
        if os.environ.get("BENCH_COUNT") == "1":
            _install()
        _telegram()
    except Exception as error:  # noqa: BLE001 - instrumentation must never stop a service
        print(f"bench instrumentation disabled: {error!r}", flush=True)
