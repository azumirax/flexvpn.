"""Payment benchmark v2 entry point (fixture 2026-10-21.1; not part of the default suite).

    BENCH_OUT=<raw-dir> uv run pytest -q tests/bench_payment_auto_v2.py
    uv run python tests/payment_benchmark_v2_report.py summary <raw-dir> <label> <out-dir>

As for v1, a run "passes" whenever the harness worked; only the scorer applies the oracle.
"""

import json
import os
from pathlib import Path

import pytest
from payment_benchmark_v2 import SCENARIOS, run_scenario
from test_orders_wallet import data  # noqa: F401
from test_payments import setup  # noqa: F401


@pytest.mark.parametrize("scenario_id", [scenario.id for scenario in SCENARIOS])
def test_payment_benchmark_v2(engine, setup, data, phase2_owner, monkeypatch, scenario_id):  # noqa: F811
    observation = run_scenario(engine, setup, data, phase2_owner, monkeypatch, scenario_id)
    out = Path(os.environ.get("BENCH_OUT", "benchmark-out-v2"))
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{scenario_id}.json").write_text(json.dumps(observation, indent=1, default=str))
    assert "harness_error" not in observation, observation.get("harness_error")
