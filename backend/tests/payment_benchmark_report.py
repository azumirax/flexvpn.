"""Apply the predeclared oracle to raw benchmark observations and write JSON/Markdown reports.

python tests/payment_benchmark_report.py summary <raw-dir> <label> <out-dir>
python tests/payment_benchmark_report.py compare <baseline.json> <after.json> <out.md>
"""

from __future__ import annotations

import json
import statistics
import sys
from collections import Counter
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent))
from payment_benchmark import CAP_RIAL, FIXTURE_VERSION, SCENARIOS  # noqa: E402

GROUPS = ["quote", "eligible", "ambiguous", "fraud", "decision", "scale"]


def _auto_target(outcome: str) -> str | None:
    return outcome.split(":", 1)[1] if outcome.startswith("AUTO:") else None


def _settled_target(outcome: str) -> str | None:
    if outcome.startswith(("AUTO:", "MANUAL:")):
        return outcome.split(":", 1)[1]
    return None


def _check(check: tuple[Any, ...], obs: dict[str, Any]) -> tuple[bool, str]:
    kind = check[0]
    quotes = obs.get("quotes", {})
    ok_quotes = {k: v for k, v in quotes.items() if v.get("ok")}
    if kind == "cap":
        bad = [n for n in check[1] if ok_quotes.get(n, {}).get("uplift", 0) > CAP_RIAL]
        return not bad, f"uplift>{CAP_RIAL}: {bad}" if bad else "within cap"
    if kind == "max_uplift":
        bad = [n for n in check[1] if ok_quotes.get(n, {}).get("uplift", 0) > check[2]]
        return not bad, f"above {check[2]} rial: {bad}" if bad else f"<= {check[2]} rial"
    if kind == "distinct":
        amounts = [
            (ok_quotes[n]["destination"], ok_quotes[n]["amount"])
            for n in check[1]
            if n in ok_quotes
        ]
        return len(amounts) == len(set(amounts)), f"{len(set(amounts))}/{len(amounts)} distinct"
    if kind == "all_quoted":
        missing = [n for n in check[1] if n not in ok_quotes]
        return not missing, f"unquoted: {missing}" if missing else "all quoted"
    if kind == "quoted_count":
        got = sum(n in ok_quotes for n in check[1])
        return got == check[2], f"{got} quoted (expected {check[2]})"
    if kind == "unavailable":
        return check[1] not in ok_quotes, "unavailable" if check[1] not in ok_quotes else (
            "quoted while the amount was still exclusive"
        )
    if kind == "same_as":
        a, b = ok_quotes.get(check[1]), ok_quotes.get(check[2])
        same = bool(a and b and a["amount"] == b["amount"] and a["destination"] == b["destination"])
        if not a:
            return False, f"{check[1]} could not be quoted: {quotes.get(check[1], {}).get('error')}"
        return same, "same amount reused" if same else "different amount"
    if kind == "decision":
        result = str(obs.get("decisions", {}).get(check[1], "missing"))
        return result.startswith(check[2]), result
    if kind == "race_single_winner":
        results = obs.get("decisions", {}).get(check[1], [])
        good = results.count("ok") == 1 and not any(r.startswith("error500") for r in results)
        return good, ", ".join(results)
    if kind == "settlements":
        got = obs.get("settlements", {}).get(check[1], 0)
        return got == check[2], f"{got} settlement(s)"
    return False, f"unknown check {kind}"


def evaluate(raw_dir: Path) -> dict[str, Any]:
    scenarios = []
    totals: Counter[str] = Counter()
    by_group: dict[str, Counter[str]] = {g: Counter() for g in GROUPS}
    statements: list[int] = []
    millis: list[float] = []
    for sc in SCENARIOS:
        path = raw_dir / f"{sc.id}.json"
        if not path.exists():
            scenarios.append({"id": sc.id, "group": sc.group, "title": sc.title, "missing": True})
            totals["missing"] += 1
            continue
        obs = json.loads(path.read_text())
        counts: Counter[str] = Counter()
        rows = []
        transfers = {tr.id: tr for tr in sc.transfers}
        for tid, label in sc.expect.items():
            record = obs.get("transfers", {}).get(tid, {})
            outcome = str(record.get("outcome", "MISSING"))
            auto_to = _auto_target(outcome)
            settled_to = _settled_target(outcome)
            verdict = "ok"
            if outcome == "NO_ORDER":
                counts["not_applicable"] += 1
                verdict = "n/a: buyer could not be quoted"
            elif label.startswith("AUTO:"):
                counts["eligible"] += 1
                if auto_to == label[5:]:
                    counts["auto_ok"] += 1
                else:
                    counts["false_manual"] += 1
                    verdict = "FAIL: eligible payment not auto-settled"
            elif label == "REVIEW":
                counts["must_review"] += 1
                if auto_to:
                    verdict = "FAIL: auto-settled ambiguous evidence"
                    counts["false_auto"] += 1
                else:
                    counts["review_ok"] += 1
            else:
                counts["must_reject"] += 1
                if settled_to:
                    verdict = "FAIL: invalid event settled a payment"
                    counts["false_auto"] += 1
                else:
                    counts["reject_ok"] += 1
            if auto_to:
                transfer = transfers[tid]
                if transfer.owner != auto_to:
                    counts["wrong_payer"] += 1
                    verdict = f"FAIL: credited {auto_to}'s order with someone else's transfer"
                deadline = obs.get("quotes", {}).get(auto_to, {}).get("deadline")
                if deadline is not None and transfer.tau >= deadline:
                    counts["post_deadline_auto"] += 1
                    verdict = "FAIL: post-deadline transfer auto-settled"
                if label.startswith("AUTO:") and auto_to != label[5:]:
                    counts["false_auto"] += 1
            if record.get("statements") is not None:
                statements.append(record["statements"])
                millis.append(record.get("ms", 0.0))
            rows.append(
                {
                    "transfer": tid,
                    "expected": label,
                    "outcome": outcome,
                    "reasons": record.get("reasons", []),
                    "verdict": verdict,
                }
            )
        checks = []
        for check in sc.checks:
            passed, detail = _check(check, obs)
            counts["checks"] += 1
            counts["checks_failed"] += not passed
            if check[0] == "same_as" and not passed:
                counts["blocked_quote_after_expiry"] += 1
            checks.append({"check": list(check), "passed": passed, "detail": detail})
        decisions = obs.get("decisions", {})
        flat = [r for v in decisions.values() for r in (v if isinstance(v, list) else [v])]
        counts["http500"] += sum(str(r).startswith("error500") for r in flat)
        counts["http409"] += sum(str(r).startswith("conflict") for r in flat)
        counts["worker_failures"] += len(obs.get("errors", []))
        counts["stuck_jobs"] += obs.get("stuck_jobs", 0)
        integrity = obs.get("integrity", {})
        for key in (
            "unbalanced_entries",
            "orders_settled_twice",
            "receipt_reused_in_payments",
            "sms_used_twice",
            "held_duplicates",
            "uplift_over_cap",
            "inventory_oversold",
        ):
            counts[key] += integrity.get(key, 0)
        failed = (
            any(r["verdict"].startswith("FAIL") for r in rows)
            or any(not c["passed"] for c in checks)
            or obs.get("harness_error")
        )
        scenario = {
            "id": sc.id,
            "group": sc.group,
            "title": sc.title,
            "passed": not failed,
            "transfers": rows,
            "checks": checks,
            "decisions": decisions,
            "errors": obs.get("errors", []),
            "stuck_jobs": obs.get("stuck_jobs", 0),
            "quotes": {
                k: {kk: v.get(kk) for kk in ("ok", "uplift", "amount", "error")}
                for k, v in obs.get("quotes", {}).items()
            },
            "integrity": integrity,
            "reevaluate": obs.get("reevaluate", {}),
            "policy_results": obs.get("policy_results", {}),
            "harness_error": obs.get("harness_error"),
        }
        scenarios.append(scenario)
        totals.update(counts)
        by_group[sc.group].update(counts)
        totals["scenarios"] += 1
        totals["scenarios_passed"] += not failed
        by_group[sc.group]["scenarios"] += 1
        by_group[sc.group]["scenarios_passed"] += not failed
    eligible = totals["eligible"]

    def pct(values: list[float], q: float) -> float:
        if not values:
            return 0.0
        ordered = sorted(values)
        return float(ordered[min(len(ordered) - 1, int(round(q * (len(ordered) - 1))))])

    summary = {
        "fixture_version": FIXTURE_VERSION,
        "totals": dict(totals),
        "auto_rate": round(totals["auto_ok"] / eligible, 4) if eligible else None,
        "manual_rate_on_eligible": round(totals["false_manual"] / eligible, 4)
        if eligible
        else None,
        "by_group": {g: dict(c) for g, c in by_group.items()},
        "sms_process": {
            "n": len(statements),
            "statements_p50": pct(statements, 0.5),
            "statements_p95": pct(statements, 0.95),
            "ms_p50": round(pct(millis, 0.5), 2),
            "ms_p95": round(pct(millis, 0.95), 2),
            "ms_mean": round(statistics.fmean(millis), 2) if millis else 0.0,
        },
        "scenarios": scenarios,
    }
    return summary


def markdown(summary: dict[str, Any], label: str, meta: dict[str, str]) -> str:
    t = summary["totals"]
    lines = [f"# Payment auto-approval benchmark — {label}", ""]
    lines += [f"- {k}: `{v}`" for k, v in meta.items()]
    lines += [f"- Fixture version: `{summary['fixture_version']}`", ""]
    rate = summary["auto_rate"]
    lines += [
        "## Headline",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Scenarios passed | {t.get('scenarios_passed', 0)}/{t.get('scenarios', 0)} |",
        f"| ELIGIBLE_AUTO transfers | {t.get('eligible', 0)} |",
        f"| Auto-settled correctly | {t.get('auto_ok', 0)} |",
        f"| True AUTO rate | {'n/a' if rate is None else f'{rate:.1%}'} |",
        f"| False manual (eligible not auto) | {t.get('false_manual', 0)} |",
        f"| MUST_REVIEW kept manual | {t.get('review_ok', 0)}/{t.get('must_review', 0)} |",
        f"| MUST_REJECT not settled | {t.get('reject_ok', 0)}/{t.get('must_reject', 0)} |",
        f"| False AUTO | {t.get('false_auto', 0)} |",
        f"| Wrong-payer attribution | {t.get('wrong_payer', 0)} |",
        f"| Post-deadline transfer AUTO | {t.get('post_deadline_auto', 0)} |",
        f"| Buyers not quoted (n/a transfers) | {t.get('not_applicable', 0)} |",
        "| Quote blocked after original 15-min expiry | "
        f"{t.get('blocked_quote_after_expiry', 0)} |",
        f"| Quoted uplift > 1,500 toman | {t.get('uplift_over_cap', 0)} |",
        f"| Duplicate held amount on one card | {t.get('held_duplicates', 0)} |",
        f"| Duplicate settlement / SMS / receipt | {t.get('orders_settled_twice', 0)} / "
        f"{t.get('sms_used_twice', 0)} / {t.get('receipt_reused_in_payments', 0)} |",
        f"| Unbalanced ledger entries / oversold stock | {t.get('unbalanced_entries', 0)} / "
        f"{t.get('inventory_oversold', 0)} |",
        "| Admin decisions HTTP 500 / domain 409 | "
        f"{t.get('http500', 0)} / {t.get('http409', 0)} |",
        f"| Worker job failures / still failing after retry | {t.get('worker_failures', 0)} / "
        f"{t.get('stuck_jobs', 0)} |",
        "",
        "## By scenario group",
        "",
        "| Group | Scenarios passed | Eligible | AUTO ok | False manual | Must review ok | "
        "False AUTO | Wrong payer | Post-deadline AUTO | Checks failed |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for g, c in summary["by_group"].items():
        lines.append(
            f"| {g} | {c.get('scenarios_passed', 0)}/{c.get('scenarios', 0)} | "
            f"{c.get('eligible', 0)} | {c.get('auto_ok', 0)} | {c.get('false_manual', 0)} | "
            f"{c.get('review_ok', 0)}/{c.get('must_review', 0)} | {c.get('false_auto', 0)} | "
            f"{c.get('wrong_payer', 0)} | {c.get('post_deadline_auto', 0)} | "
            f"{c.get('checks_failed', 0)}/{c.get('checks', 0)} |"
        )
    sp = summary["sms_process"]
    lines += [
        "",
        "## SMS processing cost (sms.process, per message)",
        "",
        f"n={sp['n']}, statements p50/p95 = {sp['statements_p50']}/{sp['statements_p95']}, "
        f"wall ms p50/p95 = {sp['ms_p50']}/{sp['ms_p95']}",
        "",
        "## Scenarios",
        "",
        "| ID | Title | Result | Details |",
        "| --- | --- | --- | --- |",
    ]
    for s in summary["scenarios"]:
        if s.get("missing"):
            lines.append(f"| {s['id']} | {s['title']} | MISSING | |")
            continue
        details = []
        for r in s["transfers"]:
            details.append(
                f"{r['transfer']}: expected {r['expected']}, got {r['outcome']}"
                + (
                    f" {r['reasons']}"
                    if r["reasons"] and not r["outcome"].startswith("AUTO")
                    else ""
                )
            )
        for c in s["checks"]:
            details.append(f"{c['check'][0]} {'ok' if c['passed'] else 'FAIL'} ({c['detail']})")
        if s["errors"]:
            details.append(
                f"worker errors: {[e['where'] + ' ' + e['error'][:60] for e in s['errors']]}"
            )
        if s.get("harness_error"):
            details.append("HARNESS ERROR")
        cell = "<br>".join(d.replace("|", "/") for d in details)
        lines.append(f"| {s['id']} | {s['title']} | {'PASS' if s['passed'] else 'FAIL'} | {cell} |")
    return "\n".join(lines) + "\n"


def compare(before: dict[str, Any], after: dict[str, Any], reasons: dict[str, str]) -> str:
    b, a = before["totals"], after["totals"]

    def row(name: str, key: str) -> str:
        return f"| {name} | {b.get(key, 0)} | {a.get(key, 0)} |"

    def rate(s: dict[str, Any]) -> str:
        return "n/a" if s["auto_rate"] is None else f"{s['auto_rate']:.1%}"

    lines = [
        "# Payment auto-approval benchmark — baseline vs after",
        "",
        "Identical scenarios and oracle (fixture "
        f"`{after['fixture_version']}`); only the source tree differs.",
        "",
        "| Metric | Baseline | After |",
        "| --- | --- | --- |",
        f"| Scenarios passed | {b.get('scenarios_passed', 0)}/{b.get('scenarios', 0)} | "
        f"{a.get('scenarios_passed', 0)}/{a.get('scenarios', 0)} |",
        row("ELIGIBLE_AUTO transfers", "eligible"),
        row("Auto-settled correctly", "auto_ok"),
        f"| True AUTO rate | {rate(before)} | {rate(after)} |",
        row("False manual", "false_manual"),
        row("False AUTO", "false_auto"),
        row("Wrong-payer attribution", "wrong_payer"),
        row("Post-deadline transfer AUTO", "post_deadline_auto"),
        row("Buyers not quoted (n/a transfers)", "not_applicable"),
        row("Quote blocked after original 15-min expiry", "blocked_quote_after_expiry"),
        row("Quoted uplift > 1,500 toman", "uplift_over_cap"),
        row("Duplicate held amount on one card", "held_duplicates"),
        row("Orders settled twice", "orders_settled_twice"),
        row("SMS used twice", "sms_used_twice"),
        row("Receipt bytes funding two payments", "receipt_reused_in_payments"),
        row("Unbalanced ledger entries", "unbalanced_entries"),
        row("Oversold stock", "inventory_oversold"),
        row("Admin decision HTTP 500", "http500"),
        row("Admin decision domain 409", "http409"),
        row("Worker job failures", "worker_failures"),
        row("Worker jobs still failing after retry", "stuck_jobs"),
        f"| sms.process statements p50/p95 | {before['sms_process']['statements_p50']}/"
        f"{before['sms_process']['statements_p95']} | {after['sms_process']['statements_p50']}/"
        f"{after['sms_process']['statements_p95']} |",
        "",
        "## By group",
        "",
        "| Group | Eligible | AUTO before | AUTO after | Manual before | Manual after | "
        "Invalid AUTO before/after | PASS before → after |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for g in GROUPS:
        cb, ca = before["by_group"].get(g, {}), after["by_group"].get(g, {})
        lines.append(
            f"| {g} | {ca.get('eligible', 0)} | {cb.get('auto_ok', 0)} | {ca.get('auto_ok', 0)} | "
            f"{cb.get('false_manual', 0)} | {ca.get('false_manual', 0)} | "
            f"{cb.get('false_auto', 0)}/{ca.get('false_auto', 0)} | "
            f"{cb.get('scenarios_passed', 0)}/{cb.get('scenarios', 0)} → "
            f"{ca.get('scenarios_passed', 0)}/{ca.get('scenarios', 0)} |"
        )
    lines += [
        "",
        "## Paired scenarios",
        "",
        "| ID | Title | Baseline | After | Why it changed |",
        "| --- | --- | --- | --- | --- |",
    ]
    after_by = {s["id"]: s for s in after["scenarios"]}
    for s in before["scenarios"]:
        other = after_by.get(s["id"], {})

        def brief(x: dict[str, Any]) -> str:
            if x.get("missing"):
                return "MISSING"
            parts = [r["outcome"] for r in x["transfers"]]
            parts += [f"{c['check'][0]}:{'ok' if c['passed'] else 'FAIL'}" for c in x["checks"]]
            if x.get("errors"):
                parts.append(f"{len(x['errors'])} worker error(s)")
            return ("PASS " if x.get("passed") else "FAIL ") + ", ".join(parts)

        changed = brief(s) != brief(other)
        lines.append(
            f"| {s['id']} | {s['title']} | {brief(s)} | {brief(other)} | "
            f"{reasons.get(s['id'], '') if changed else 'unchanged'} |"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    mode = sys.argv[1]
    if mode == "summary":
        raw, label, out = Path(sys.argv[2]), sys.argv[3], Path(sys.argv[4])
        meta = json.loads(sys.argv[5]) if len(sys.argv) > 5 else {}
        summary = evaluate(raw)
        summary["meta"] = meta
        out.mkdir(parents=True, exist_ok=True)
        (out / f"{label}.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False))
        (out / f"{label}.md").write_text(markdown(summary, label, meta))
        t = summary["totals"]
        print(
            f"{label}: {t.get('scenarios_passed')}/{t.get('scenarios')} scenarios passed; "
            f"AUTO {t.get('auto_ok', 0)}/{t.get('eligible', 0)}; false AUTO "
            f"{t.get('false_auto', 0)}; wrong payer {t.get('wrong_payer', 0)}"
        )
    elif mode == "compare":
        before = json.loads(Path(sys.argv[2]).read_text())
        after = json.loads(Path(sys.argv[3]).read_text())
        reasons_path = Path(sys.argv[5]) if len(sys.argv) > 5 else None
        reasons = json.loads(reasons_path.read_text()) if reasons_path else {}
        Path(sys.argv[4]).write_text(compare(before, after, reasons))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
