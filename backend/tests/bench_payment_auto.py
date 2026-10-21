"""Before/after payment benchmark entry point (not part of the default suite).

    BENCH_OUT=../docs/payment-auto-approval-benchmark/raw/after \
        uv run pytest -q tests/bench_payment_auto.py
    uv run python tests/payment_benchmark_report.py summary <raw-dir> <label> <out-dir>

Each scenario writes its raw observation; the oracle is applied only by the report script, so a
run "passes" whenever the harness itself worked, whatever the payment code decided.
"""

import json
import os
from pathlib import Path

import pytest
from payment_benchmark import SCENARIOS, run_scenario
from test_orders_wallet import data  # noqa: F401
from test_payments import setup  # noqa: F401


@pytest.mark.parametrize("scenario_id", [scenario.id for scenario in SCENARIOS])
def test_payment_benchmark(engine, setup, data, phase2_owner, monkeypatch, scenario_id):  # noqa: F811
    observation = run_scenario(engine, setup, data, phase2_owner, monkeypatch, scenario_id)
    out = Path(os.environ.get("BENCH_OUT", "benchmark-out"))
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{scenario_id}.json").write_text(json.dumps(observation, indent=1, default=str))
    assert "harness_error" not in observation, observation.get("harness_error")
