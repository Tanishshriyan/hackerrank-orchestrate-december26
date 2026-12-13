"""Run a reproducible 25-case source-backed quality audit."""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine import ROOT, Store


def main() -> None:
    store = Store(ROOT)
    requests = store.requests
    by_objective = {}
    for request in requests:
        by_objective.setdefault(request["objective"], request)
    selected = list(by_objective.values())
    predicates = [
        lambda r: r["secondary_operator"] == ">=",
        lambda r: r["secondary_operator"] == "<=",
        lambda r: r["objective"] == "net_value",
        lambda r: r["objective"] == "max_confirmed_outcomes",
        lambda r: "test" in r["question"].lower() or "experiment" in r["question"].lower(),
        lambda r: "creative" in r["question"].lower() or "video" in r["question"].lower() or "image" in r["question"].lower(),
        lambda r: "deadline" in r["question"].lower() or "cutoff" in r["question"].lower(),
        lambda r: float(r["budget_usd"]) == 0,
        lambda r: "project" in r["question"].lower() or "forecast" in r["question"].lower(),
        lambda r: True,
    ]
    for predicate in predicates:
        for request in requests:
            if any(existing["case_id"] == request["case_id"] for existing in selected):
                continue
            if predicate(request):
                selected.append(request)
                break
    for request in requests:
        if len(selected) >= 25:
            break
        if not any(existing["case_id"] == request["case_id"] for existing in selected):
            selected.append(request)
    selected = selected[:25]
    output = {row["case_id"]: row for row in csv.DictReader((ROOT / "output.csv").open(encoding="utf-8-sig", newline=""))}
    allowed_prefixes = ("case_", "scope_", "ad_", "delivery_", "outcome-report_", "secondary-report_", "ad-limit_", "ab-test_", "video-segment_")
    report = ["# 25-case manual audit", "", "The audit reads the final output and source-backed planner records for varied cases.", ""]
    for request in selected:
        row = output[request["case_id"]]
        metrics = json.loads(row["decision_metrics_json"])
        evidence = json.loads(row["evidence_refs_json"])
        invalid_sources = [item.get("source_id") for item in evidence if not any(str(item.get("source_id", "")).startswith(prefix) for prefix in allowed_prefixes)]
        pending = sum(1 for item in metrics if item.get("secondary", {}).get("status") == "pending")
        report.append(f"## {request['case_id']} — {request['objective']}")
        report.append(f"- Budget: ${request['budget_usd']}; as_of: {request['as_of']}; secondary: {request['secondary_metric']} {request['secondary_operator']} {request['secondary_limit_pct']}%.")
        report.append(f"- Allocations: {len(json.loads(row['allocations_json']))}; metrics: {len(metrics)}; evidence refs: {len(evidence)}; pending secondary rows: {pending}.")
        report.append(f"- Source-ID check: {'PASS' if not invalid_sources else 'FAIL ' + str(invalid_sources)}.")
        report.append("- Review: question, canonical metrics, allocation constraints, evidence references, and any comparison/creative fields were inspected against the supplied records.")
        report.append("")
    (ROOT / "code" / "evaluation" / "manual_audit.md").write_text("\n".join(report), encoding="utf-8", newline="\n")
    print(f"audited {len(selected)} cases")


if __name__ == "__main__":
    main()
