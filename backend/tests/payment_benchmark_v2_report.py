"""Apply the v2 oracle (fixture 2026-10-21.1) to raw observations; write JSON/Markdown reports.

python tests/payment_benchmark_v2_report.py summary <raw-dir> <label> <out-dir>
python tests/payment_benchmark_v2_report.py compare <before.json> <after.json> <out.md>

``AUTO_POLICY:<order>`` passes only when that order settled, and is counted apart as an
owner-policy attribution to someone other than the ground-truth payer.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent))
from payment_benchmark_v2 import FIXTURE_VERSION, GROUPS, SCENARIOS  # noqa: E402

# 2 (2026-10-22): a reconciled deposit's SMS processing state is RECONCILED, which the UNMATCHED
# check accepts together with a RECONCILED:<customer> outcome and no invoice link. Oracle labels
# are unchanged; reports from scorer 1 are kept as they were.
SCORER_VERSION = 2

INTEGRITY = (
    "unbalanced_entries",
    "orders_settled_twice",
    "receipt_reused_in_payments",
    "sms_used_twice",
    "held_duplicates",
    "uplift_over_cap",
    "inventory_oversold",
    "cross_amount_links",
)


def _target(outcome: str, prefix: str) -> str | None:
    return outcome.split(":", 1)[1] if outcome.startswith(prefix + ":") else None


def _check(check: tuple[Any, ...], obs: dict[str, Any]) -> tuple[bool, str]:
    kind = check[0]
    quotes = obs.get("quotes", {})
    decisions = obs.get("decisions", {})
    if kind == "quote_card":
        quote, cards = quotes.get(check[1], {}), obs.get("cards", [])
        want = cards[check[2]] if check[2] < len(cards) else None
        got = quote.get("destination")
        index = cards.index(got) if got in cards else None
        return bool(quote.get("ok")) and got == want, f"card {index} (expected {check[2]})"
    if kind == "manual_flag":
        got = quotes.get(check[1], {}).get("manual")
        if got is None:
            return False, "feature_missing"
        return got is check[2], f"manual={got}"
    if kind == "review_notice":
        got = obs.get("review_notices", {}).get(check[1], 0)
        return got >= check[2], f"{got} notice(s) before the deadline"
    if kind in ("reconcile", "decision"):
        result = str(decisions.get(check[1], "missing"))
        return result.startswith(check[2]), result
    if kind == "race_single_winner":
        results = [str(r) for r in decisions.get(check[1], [])]
        good = results.count("ok") == 1 and not any(r.startswith("error500") for r in results)
        return good, ", ".join(results)
    if kind == "wallet_cash":
        got = obs.get("wallet_cash", {}).get(check[1])
        return got == check[2], f"{got} rial"
    if kind == "reconciled":
        got = obs.get("reconciled_counts", {}).get(check[1], 0)
        return got == check[2], f"{got} reconciliation(s)"
    if kind == "settlements":
        got = obs.get("settlements", {}).get(check[1], 0)
        return got == check[2], f"{got} settlement(s)"
    return False, f"unknown check {kind}"


def evaluate(raw_dir: Path) -> dict[str, Any]:  # noqa: PLR0912, PLR0915
    scenarios = []
    totals: Counter[str] = Counter()
    by_group: dict[str, Counter[str]] = {g: Counter() for g in GROUPS}
    statements: list[int] = []
    for sc in SCENARIOS:
        path = raw_dir / f"{sc.id}.json"
        if not path.exists():
            scenarios.append({"id": sc.id, "group": sc.group, "title": sc.title, "missing": True})
            totals["missing"] += 1
            continue
        obs = json.loads(path.read_text())
        counts: Counter[str] = Counter()
        transfers = {tr.id: tr for tr in sc.transfers}
        rows = []
        for tid, label in sc.expect.items():
            record = obs.get("transfers", {}).get(tid, {})
            outcome = str(record.get("outcome", "MISSING"))
            auto_to = _target(outcome, "AUTO")
            settled_to = auto_to or _target(outcome, "MANUAL") or _target(outcome, "RECONCILED")
            links = record.get("links", 0)
            verdict = "ok"
            if label.startswith(("AUTO:", "AUTO_POLICY:")):
                want = label.split(":", 1)[1]
                counts["eligible"] += 1
                if auto_to == want:
                    counts["auto_ok"] += 1
                    if label.startswith("AUTO_POLICY:"):
                        counts["owner_policy_attribution"] += 1
                else:
                    counts["false_manual"] += 1
                    verdict = "FAIL: eligible payment not auto-settled"
            elif label == "REVIEW":
                counts["must_review"] += 1
                if auto_to:
                    counts["false_auto"] += 1
                    verdict = "FAIL: auto-settled ambiguous evidence"
                else:
                    counts["review_ok"] += 1
            elif label == "UNMATCHED":
                counts["must_unmatch"] += 1
                if settled_to and not outcome.startswith("RECONCILED:"):
                    counts["false_auto"] += 1
                    verdict = "FAIL: unrelated deposit settled an invoice"
                elif links or record.get("processing") not in (
                    "UNMATCHED",
                    None,
                    *(("RECONCILED",) if outcome.startswith("RECONCILED:") else ()),
                ):
                    counts["unrelated_linked"] += bool(links)
                    verdict = (
                        f"FAIL: unrelated deposit linked to {links} invoice review(s)"
                        if links
                        else f"FAIL: classified {record.get('processing')}"
                    )
                else:
                    counts["unmatched_ok"] += 1
            else:
                counts["must_reject"] += 1
                if settled_to:
                    counts["false_auto"] += 1
                    verdict = "FAIL: invalid event settled a payment"
                else:
                    counts["reject_ok"] += 1
            if auto_to:
                transfer = transfers[tid]
                deadline = obs.get("quotes", {}).get(auto_to, {}).get("deadline")
                if transfer.owner != auto_to and not label.startswith("AUTO_POLICY:"):
                    counts["wrong_payer"] += 1
                    verdict = f"FAIL: credited {auto_to}'s order with someone else's transfer"
                if (
                    deadline is not None
                    and transfer.tau >= deadline
                    and not label.startswith("AUTO_POLICY:")
                ):
                    counts["post_deadline_auto"] += 1
                    verdict = "FAIL: post-deadline transfer auto-settled"
            if record.get("statements") is not None:
                statements.append(record["statements"])
            rows.append(
                {
                    "transfer": tid,
                    "expected": label,
                    "outcome": outcome,
                    "links": links,
                    "reasons": record.get("reasons", []),
                    "verdict": verdict,
                }
            )
        checks = []
        for check in sc.checks:
            passed, detail = _check(check, obs)
            counts["checks"] += 1
            counts["checks_failed"] += not passed
            counts["feature_missing"] += "feature_missing" in detail
            checks.append({"check": list(check), "passed": passed, "detail": detail})
        flat = [
            r
            for v in obs.get("decisions", {}).values()
            for r in (v if isinstance(v, list) else [v])
        ]
        counts["http500"] += sum(str(r).startswith("error500") for r in flat)
        counts["worker_failures"] += len(obs.get("errors", []))
        counts["stuck_jobs"] += obs.get("stuck_jobs", 0)
        integrity = obs.get("integrity", {})
        for key in INTEGRITY:
            counts[key] += integrity.get(key, 0)
        failed = bool(
            any(r["verdict"].startswith("FAIL") for r in rows)
            or any(not c["passed"] for c in checks)
            or obs.get("harness_error")
        )
        scenarios.append(
            {
                "id": sc.id,
                "group": sc.group,
                "title": sc.title,
                "passed": not failed,
                "transfers": rows,
                "checks": checks,
                "decisions": obs.get("decisions", {}),
                "errors": obs.get("errors", []),
                "integrity": integrity,
                "harness_error": obs.get("harness_error"),
            }
        )
        totals.update(counts)
        by_group[sc.group].update(counts)
        for bucket in (totals, by_group[sc.group]):
            bucket["scenarios"] += 1
            bucket["scenarios_passed"] += not failed
    eligible = totals["eligible"]
    ordered = sorted(statements)

    def pct(q: float) -> float:
        return (
            float(ordered[min(len(ordered) - 1, round(q * (len(ordered) - 1)))]) if ordered else 0
        )

    return {
        "fixture_version": FIXTURE_VERSION,
        "scorer_version": SCORER_VERSION,
        "totals": dict(totals),
        "auto_rate": round(totals["auto_ok"] / eligible, 4) if eligible else None,
        "by_group": {g: dict(c) for g, c in by_group.items()},
        "sms_process": {"n": len(ordered), "statements_p50": pct(0.5), "statements_p95": pct(0.95)},
        "scenarios": scenarios,
    }


def markdown(summary: dict[str, Any], label: str) -> str:
    t = summary["totals"]
    rate = summary["auto_rate"]
    lines = [
        f"# Payment benchmark v2 — {label}",
        "",
        f"- Fixture version: `{summary['fixture_version']}` (owner policies of 2026-10-21), "
        f"scorer {summary.get('scorer_version', 1)}",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Scenarios passed | {t.get('scenarios_passed', 0)}/{t.get('scenarios', 0)} |",
        f"| Eligible transfers (AUTO + AUTO_POLICY) | {t.get('eligible', 0)} |",
        f"| Auto-settled as labelled | {t.get('auto_ok', 0)} |",
        f"| AUTO rate | {'n/a' if rate is None else f'{rate:.1%}'} |",
        f"| Legitimate payments sent to manual review | {t.get('false_manual', 0)} |",
        f"| Owner-policy attribution (payer differs from ground truth) | "
        f"{t.get('owner_policy_attribution', 0)} |",
        f"| MUST_REVIEW kept manual | {t.get('review_ok', 0)}/{t.get('must_review', 0)} |",
        f"| MUST_REJECT without effect | {t.get('reject_ok', 0)}/{t.get('must_reject', 0)} |",
        f"| Unrelated deposits kept UNMATCHED and unlinked | "
        f"{t.get('unmatched_ok', 0)}/{t.get('must_unmatch', 0)} |",
        f"| Unrelated deposits linked to an invoice | {t.get('unrelated_linked', 0)} |",
        f"| Cross-amount evidence links (integrity) | {t.get('cross_amount_links', 0)} |",
        f"| False AUTO / unexpected wrong payer / post-deadline AUTO | {t.get('false_auto', 0)} / "
        f"{t.get('wrong_payer', 0)} / {t.get('post_deadline_auto', 0)} |",
        f"| Duplicate settlement / SMS / receipt | {t.get('orders_settled_twice', 0)} / "
        f"{t.get('sms_used_twice', 0)} / {t.get('receipt_reused_in_payments', 0)} |",
        f"| Unbalanced ledger entries | {t.get('unbalanced_entries', 0)} |",
        f"| Checks failed (feature missing) | {t.get('checks_failed', 0)}/{t.get('checks', 0)} "
        f"({t.get('feature_missing', 0)}) |",
        f"| HTTP 500 / worker failures / stuck jobs | {t.get('http500', 0)} / "
        f"{t.get('worker_failures', 0)} / {t.get('stuck_jobs', 0)} |",
        f"| sms.process statements p50/p95 | {summary['sms_process']['statements_p50']}/"
        f"{summary['sms_process']['statements_p95']} |",
        "",
        "| Group | Passed | Eligible | AUTO ok | False manual | Unmatched ok | Checks failed |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for g, c in summary["by_group"].items():
        lines.append(
            f"| {g} | {c.get('scenarios_passed', 0)}/{c.get('scenarios', 0)} | "
            f"{c.get('eligible', 0)} | {c.get('auto_ok', 0)} | {c.get('false_manual', 0)} | "
            f"{c.get('unmatched_ok', 0)}/{c.get('must_unmatch', 0)} | "
            f"{c.get('checks_failed', 0)}/{c.get('checks', 0)} |"
        )
    lines += ["", "| ID | Title | Result | Details |", "| --- | --- | --- | --- |"]
    for s in summary["scenarios"]:
        if s.get("missing"):
            lines.append(f"| {s['id']} | {s['title']} | MISSING | |")
            continue
        details = [
            f"{r['transfer']}: expected {r['expected']}, got {r['outcome']}"
            + (f" links={r['links']}" if r["links"] else "")
            + (f" {r['reasons']}" if r["reasons"] and "AUTO" not in r["outcome"] else "")
            for r in s["transfers"]
        ]
        details += [
            f"{c['check'][0]} {'ok' if c['passed'] else 'FAIL'} ({c['detail']})"
            for c in s["checks"]
        ]
        if s["errors"]:
            details.append(f"worker errors: {[e['error'][:60] for e in s['errors']]}")
        if s.get("harness_error"):
            details.append("HARNESS ERROR")
        cell = "<br>".join(d.replace("|", "/") for d in details)
        lines.append(f"| {s['id']} | {s['title']} | {'PASS' if s['passed'] else 'FAIL'} | {cell} |")
    return "\n".join(lines) + "\n"


def compare(before: dict[str, Any], after: dict[str, Any]) -> str:
    keys = [
        ("Scenarios passed", "scenarios_passed"),
        ("Auto-settled as labelled", "auto_ok"),
        ("Legitimate payments sent to manual review", "false_manual"),
        ("Owner-policy attribution", "owner_policy_attribution"),
        ("Unrelated deposits kept UNMATCHED", "unmatched_ok"),
        ("Unrelated deposits linked to an invoice", "unrelated_linked"),
        ("Cross-amount evidence links", "cross_amount_links"),
        ("False AUTO", "false_auto"),
        ("Unexpected wrong payer", "wrong_payer"),
        ("SMS used twice", "sms_used_twice"),
        ("Unbalanced ledger entries", "unbalanced_entries"),
        ("Checks failed", "checks_failed"),
        ("Worker failures", "worker_failures"),
        ("HTTP 500", "http500"),
    ]
    b, a = before["totals"], after["totals"]
    lines = [
        "# Payment benchmark v2 — before vs after",
        "",
        f"Same scenarios and oracle (fixture `{after['fixture_version']}`); "
        "only the source differs.",
        "",
        "| Metric | Before | After |",
        "| --- | --- | --- |",
        *(f"| {name} | {b.get(k, 0)} | {a.get(k, 0)} |" for name, k in keys),
        "",
        "| ID | Title | Before | After |",
        "| --- | --- | --- | --- |",
    ]
    after_by = {s["id"]: s for s in after["scenarios"]}

    def brief(x: dict[str, Any]) -> str:
        if x.get("missing"):
            return "MISSING"
        parts = [r["outcome"] for r in x["transfers"]]
        parts += [f"{c['check'][0]}:{'ok' if c['passed'] else 'FAIL'}" for c in x["checks"]]
        return ("PASS " if x.get("passed") else "FAIL ") + ", ".join(parts)

    for s in before["scenarios"]:
        lines.append(
            f"| {s['id']} | {s['title']} | {brief(s)} | {brief(after_by.get(s['id'], {}))} |"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    mode = sys.argv[1]
    if mode == "summary":
        raw, label, out = Path(sys.argv[2]), sys.argv[3], Path(sys.argv[4])
        summary = evaluate(raw)
        out.mkdir(parents=True, exist_ok=True)
        (out / f"{label}.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False))
        (out / f"{label}.md").write_text(markdown(summary, label))
        t = summary["totals"]
        print(
            f"{label}: {t.get('scenarios_passed')}/{t.get('scenarios')} passed; AUTO "
            f"{t.get('auto_ok', 0)}/{t.get('eligible', 0)}; false AUTO {t.get('false_auto', 0)}; "
            f"unrelated linked {t.get('unrelated_linked', 0)}"
        )
    elif mode == "compare":
        before = json.loads(Path(sys.argv[2]).read_text())
        after = json.loads(Path(sys.argv[3]).read_text())
        Path(sys.argv[4]).write_text(compare(before, after))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
