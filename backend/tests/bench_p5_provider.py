"""Opt-in P5 provider-latency benchmark (not collected by default; synthetic data only).

Run: FLEXVPN_BENCH=1 uv run pytest -q -s tests/bench_p5_provider.py

1. Trial end to end: claim committed -> ops executor -> verified PasarGuard account ->
   `customer.test_ready` handed to a fake Telegram sender by the urgent delivery lane. The
   deterministic v5.4.1 panel answers every request after BENCH_PANEL_RTT seconds (default
   0 = application time only). Reports p50/p95 wall time and process CPU per trial.
2. Connection reuse: the six requests of one provisioning against a real HTTPS server on a
   local non-loopback address (BENCH_TLS_HOST, e.g. the container IP), per-request clients
   (pre-P5) versus the ops service's pooled client. Loopback has no network RTT, so this
   measures handshake CPU and connection counts; every avoided connection also saves at
   least two network round trips (TCP + TLS 1.3) on a real link.

These are local measurements, not production or capacity evidence.
"""

# ruff: noqa: F811
import asyncio
import os
import ssl
import statistics
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy.orm import Session
from test_p5_ops import operation_of, ready  # noqa: F401
from test_test_offers import claim, foundation  # noqa: F401

from flexvpn import ops, test_offers
from flexvpn import telegram_delivery as delivery
from flexvpn.providers import pasarguard
from flexvpn.providers.pasarguard import PasarGuardAdapter, pooled_client

pytestmark = pytest.mark.skipif(
    os.environ.get("FLEXVPN_BENCH") != "1", reason="Set FLEXVPN_BENCH=1 to run the benchmark"
)
RTT = float(os.environ.get("BENCH_PANEL_RTT", "0"))
SAMPLES = int(os.environ.get("BENCH_SAMPLES", "20"))
TLS_HOST = os.environ.get("BENCH_TLS_HOST", "")


def percentiles(values: list[float]) -> str:
    ordered = sorted(values)
    p95 = ordered[min(len(ordered) - 1, round(0.95 * (len(ordered) - 1)))]
    return f"p50={statistics.median(ordered):.3f}s p95={p95:.3f}s max={ordered[-1]:.3f}s"


class Recorder:
    def __init__(self) -> None:
        self.sent: dict[int, float] = {}

    async def send(self, chat_id, item):
        self.sent[len(self.sent)] = time.perf_counter()
        return 1000 + len(self.sent)


def test_trial_end_to_end_latency(engine, ready, phase2_owner):
    panel, user, offers = ready

    async def handle(request):
        if RTT:
            await asyncio.sleep(RTT)
        return panel.handle(request)

    def factory(endpoint, secret_ref):
        return PasarGuardAdapter(
            endpoint,
            secret_ref,
            lambda _: SecretStr("k" * 32),
            transport=httpx.MockTransport(handle),
            attempts=1,
        )

    wall, verified, cpu = [], [], []

    async def main():
        stopping = asyncio.Event()
        sender = Recorder()
        executor = asyncio.create_task(ops.run(engine, factory, mutations=True, stopping=stopping))
        lanes = asyncio.create_task(delivery.run_forever(engine, sender))
        await asyncio.sleep(1)  # LISTEN established, like a running deployment
        for index in range(SAMPLES):
            if index:
                with Session(engine) as s, s.begin():
                    test_offers.reset(
                        s,
                        phase2_owner.principal,
                        user,
                        offer_id=offers[0],
                        reason="bench",
                        key=str(uuid4()),
                    )
            before, cpu_before = len(sender.sent), time.process_time()
            started = time.perf_counter()
            grant = await asyncio.to_thread(claim, engine, user, offers[0])
            while (op := operation_of(engine, grant)) is None or op.status != "succeeded":
                await asyncio.sleep(0.002)
            verified.append(time.perf_counter() - started)
            while len(sender.sent) == before:
                await asyncio.sleep(0.002)
            wall.append(sender.sent[before] - started)
            cpu.append(time.process_time() - cpu_before)
        stopping.set()
        await executor
        lanes.cancel()
        await asyncio.gather(lanes, return_exceptions=True)

    asyncio.run(main())
    print(f"\nP5 trial, panel RTT {RTT * 1000:.0f} ms/request, n={SAMPLES}")
    print(f"  claim -> verified account:          {percentiles(verified)}")
    print(f"  claim -> test_ready sent (Telegram): {percentiles(wall)}")
    print(f"  process CPU per trial:              {percentiles(cpu)} (includes polling)")
    assert panel.posts == SAMPLES


SEQUENCE = (
    "/api/system/resources",
    "/api/group/9",
    "/api/user/by-username/abcd1234",
    "/api/group/9",
    "/api/user/by-id/1",
    "/api/user/by-id/1",
)


@pytest.mark.skipif(not TLS_HOST, reason="Set BENCH_TLS_HOST to a local non-loopback IP")
def test_connection_reuse_against_real_tls(monkeypatch):
    import uvicorn

    workdir = Path(tempfile.mkdtemp())
    cert, key = workdir / "cert.pem", workdir / "key.pem"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            f"/CN={TLS_HOST}",
            "-addext",
            f"subjectAltName=IP:{TLS_HOST}",
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        check=True,
        capture_output=True,
    )
    clients: set[tuple[str, int]] = set()
    user = {
        "id": 1,
        "username": "abcd1234",
        "group_ids": [9],
        "note": "flexvpn:x",
        "status": "on_hold",
        "used_traffic": 0,
        "lifetime_used_traffic": 0,
        "data_limit": 1,
        "data_limit_reset_strategy": "no_reset",
        "expire": None,
        "created_at": "2026-01-01T00:00:00+00:00",
        "online_at": None,
        "on_hold_expire_duration": 60,
        "on_hold_timeout": None,
        "subscription_url": "https://sub.example.test/x",
    }

    async def app(scope, receive, send):
        if scope["type"] != "http":
            return
        clients.add(tuple(scope["client"]))
        path = scope["path"]
        body = (
            b'{"version":"5.4.1","uptime_seconds":1}'
            if path.endswith("resources")
            else b'{"id":9,"name":"Test","is_disabled":false}'
            if "/group/" in path
            else httpx.Response(200, json=user).content
        )
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"application/json")],
            }
        )
        await send({"type": "http.response.body", "body": body})

    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host=TLS_HOST,
            port=8443,
            ssl_certfile=str(cert),
            ssl_keyfile=str(key),
            log_level="error",
            timeout_keep_alive=5,
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.05)
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(name, TLS_HOST)  # never through an outbound proxy
    trust = ssl.create_default_context(cafile=str(cert))
    monkeypatch.setattr(pasarguard, "_tls", trust)
    origin = f"https://{TLS_HOST}:8443"

    async def sequence(adapter):
        for path in SEQUENCE:
            await adapter._read(
                path,
                pasarguard._Health
                if "resources" in path
                else (pasarguard._Group if "/group/" in path else pasarguard._User),
            )

    async def measure(pooled: bool):
        pool = pooled_client() if pooled else None  # built after trust is installed
        times, cpu = [], []
        clients.clear()
        for _ in range(SAMPLES):
            adapter = PasarGuardAdapter(
                origin, "secret://bench", lambda _: SecretStr("k" * 16), client=pool
            )
            start, cpu_start = time.perf_counter(), time.process_time()
            await sequence(adapter)
            times.append(time.perf_counter() - start)
            cpu.append(time.process_time() - cpu_start)
        if pool is not None:
            await pool.aclose()
        return times, cpu, len(clients)

    try:
        for pooled in (False, True):
            times, cpu, connections = asyncio.run(measure(pooled))
            label = "pooled client (P5 ops)" if pooled else "per-request client (pre-P5)"
            print(f"\n{label}: {len(SEQUENCE)} requests x {SAMPLES} provisionings")
            print(f"  wall {percentiles(times)}; CPU {percentiles(cpu)}")
            print(f"  TCP+TLS connections opened: {connections}")
    finally:
        server.should_exit = True
        thread.join(5)
