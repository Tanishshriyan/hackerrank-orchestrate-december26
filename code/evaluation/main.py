"""Independent validator for the generated output.csv.

This module deliberately does not import the planner's candidate objects. It
re-reads the release CSV and SQLite files and recomputes allocation constraints.
"""

from __future__ import annotations

import csv
import json
import operator
import sqlite3
from collections import defaultdict
from datetime import date
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
DATASET = ROOT / "dataset"
OUTPUT = ROOT / "output.csv"
FIELDS = ["case_id", "allocations_json", "unallocated_budget_usd", "decision_metrics_json", "creative_recommendations_json", "comparisons_json", "evidence_refs_json", "rationale"]
OPS = {"<=": operator.le, "<": operator.lt, ">=": operator.ge, ">": operator.gt, "=": operator.eq}


def d(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def load_db(filename: str, table: str) -> list[dict]:
    with sqlite3.connect(DATASET / filename) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute(f"SELECT * FROM {table}")]


def latest(rows: list[dict], cutoff: date, complete) -> dict | None:
    available = [row for row in rows if d(row["reported_on"]) <= cutoff]
    available.sort(key=lambda row: (row["reported_on"], row.get("report_id", "")))
    complete_rows = [row for row in available if complete(row)]
    return complete_rows[-1] if complete_rows else None


def main() -> None:
    requests = {row["case_id"]: row for row in csv.DictReader((DATASET / "marketing_requests.csv").open(encoding="utf-8-sig", newline=""))}
    scopes = load_db("case_scopes.sqlite", "case_scopes")
    ads = {row["ad_id"]: row for row in load_db("ads.sqlite", "ads")}
    deliveries = load_db("delivery_report.sqlite", "delivery_report")
    outcomes = load_db("outcome_reports.sqlite", "outcome_reports")
    secondary = load_db("secondary_reports.sqlite", "secondary_reports")
    limits = load_db("ad_limits.sqlite", "ad_limits")
    scopes_by_case = defaultdict(dict)
    for row in scopes:
        if row["case_id"]:
            scopes_by_case[row["case_id"]][row["scope_id"]] = row
    deliveries_by_scope = defaultdict(list)
    outcomes_by_delivery = defaultdict(list)
    secondary_by_delivery = defaultdict(list)
    for row in deliveries:
        deliveries_by_scope[row["scope_id"]].append(row)
    for row in outcomes:
        outcomes_by_delivery[row["delivery_id"]].append(row)
    for row in secondary:
        secondary_by_delivery[row["delivery_id"]].append(row)
    with OUTPUT.open(encoding="utf-8-sig", newline="") as handle:
        output_rows = list(csv.DictReader(handle))
    verdicts = []
    errors = 0
    if output_rows and list(output_rows[0]) != FIELDS:
        raise SystemExit(f"header mismatch: {list(output_rows[0])}")
    if len(output_rows) != len(requests):
        raise SystemExit(f"row count mismatch: {len(output_rows)} != {len(requests)}")
    for output in output_rows:
        case_id = output["case_id"]
        request = requests.get(case_id)
        reasons = []
        if request is None:
            reasons.append("case_id is not in the release request file")
            verdicts.append((case_id, "FAIL", reasons))
            errors += 1
            continue
        try:
            allocations = json.loads(output["allocations_json"])
            for field in FIELDS[3:7]:
                value = json.loads(output[field])
                if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
                    reasons.append(f"{field} is not an array of objects")
        except (json.JSONDecodeError, TypeError) as exc:
            reasons.append(f"invalid JSON: {exc}")
            allocations = []
        try:
            budget = float(request["budget_usd"])
            spent = 0.0
            by_scope = defaultdict(float)
            by_scope_ad = defaultdict(float)
            for allocation in allocations:
                ad_id = allocation["ad_variant_id"]
                scope_id = allocation["scope"]["scope_id"]
                amount = float(allocation["allocation_usd"])
                spent += amount
                by_scope[scope_id] += amount
                by_scope_ad[(scope_id, ad_id)] += amount
                scope = scopes_by_case[case_id].get(scope_id)
                if scope is None:
                    reasons.append(f"unknown scope {scope_id}")
                elif not scope["eligible"]:
                    reasons.append(f"ineligible scope funded: {scope_id}")
                if ad_id not in ads or ads[ad_id]["campaign_id"] != request["campaign_id"]:
                    reasons.append(f"ad {ad_id} is not a client ad for {request['campaign_id']}")
            if spent > budget + 1e-6:
                reasons.append("allocation exceeds request budget")
            for scope_id, amount in by_scope.items():
                cap = scopes_by_case[case_id][scope_id].get("max_spend_usd")
                if cap is not None and amount > float(cap) + 1e-6:
                    reasons.append(f"scope cap exceeded: {scope_id}")
            cutoff = d(request["as_of"])
            for (scope_id, ad_id), amount in by_scope_ad.items():
                versions = [row for row in limits if row["scope_id"] == scope_id and row["ad_id"] == ad_id and d(row["effective_on"]) <= cutoff and d(row["reported_on"]) <= cutoff]
                if versions:
                    versions.sort(key=lambda row: (row["effective_on"], row["reported_on"], row["limit_id"]))
                    cap = versions[-1]["max_spend_usd"]
                    if cap is not None and amount > float(cap) + 1e-6:
                        reasons.append(f"ad/scope cap exceeded: {ad_id}/{scope_id}")
            for allocation in allocations:
                ad_id = allocation["ad_variant_id"]
                scope_id = allocation["scope"]["scope_id"]
                delivery_rows = [row for row in deliveries_by_scope[scope_id] if row["ad_id"] == ad_id and d(row["delivery_date"]) <= cutoff]
                secondary_rows = []
                for delivery in delivery_rows:
                    secondary_rows.extend(row for row in secondary_by_delivery[delivery["delivery_id"]] if row["metric"] == request["secondary_metric"])
                report = latest(secondary_rows, cutoff, lambda row: row["numerator"] is not None and (not row["settles_on"] or d(row["settles_on"]) <= cutoff))
                if report is None:
                    reasons.append(f"no independently verified passing secondary report for {ad_id}/{scope_id}")
                else:
                    value = float(report["numerator"]) / float(report["denominator"]) * 100 if report["denominator"] else None
                    if value is None or not OPS[request["secondary_operator"]](value, float(request["secondary_limit_pct"])):
                        reasons.append(f"secondary limit failed for {ad_id}/{scope_id}")
        except (KeyError, TypeError, ValueError) as exc:
            reasons.append(f"allocation shape error: {exc}")
        verdict = "PASS" if not reasons else "FAIL"
        errors += verdict == "FAIL"
        verdicts.append((case_id, verdict, reasons))
    evaluation_path = Path(__file__).resolve().parent / "evaluation.md"
    with evaluation_path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write("# Independent evaluation\n\n")
        handle.write("This report re-reads the original request CSV and SQLite databases; it does not trust planner metric objects.\n\n")
        handle.write(f"- Cases checked: {len(verdicts)}\n- Failures: {errors}\n\n")
        for case_id, verdict, reasons in verdicts:
            handle.write(f"## {case_id}: {verdict}\n")
            handle.write("Reasons: " + ("; ".join(reasons) if reasons else "budget, eligibility, scope/ad limits, JSON shape, and secondary evidence checks passed") + "\n\n")
    print(f"validated {len(verdicts)} cases; failures={errors}")
    raise SystemExit(1 if errors else 0)


if __name__ == "__main__":
    main()
