"""Compare deterministic planner results with the reference sample pack."""

from __future__ import annotations

import csv
import json
from collections import Counter
from math import isclose

from engine import ROOT, Store, plan


def main() -> None:
    store = Store(ROOT)
    with (ROOT / "dataset" / "sample_marketing_requests.csv").open(encoding="utf-8-sig", newline="") as handle:
        requests = list(csv.DictReader(handle))
    with (ROOT / "dataset" / "sample_output.csv").open(encoding="utf-8-sig", newline="") as handle:
        expected = {row["case_id"]: row for row in csv.DictReader(handle)}
    records = [plan(store, request) for request in requests]
    exact_allocations = 0
    equivalent_allocations = 0
    budget_matches = 0
    exact_metrics = 0
    tolerant_metrics = 0
    metric_differences = []
    differences = []
    for record in records:
        reference = expected[record["case_id"]]
        actual_allocations = json.loads(record["allocations_json"])
        reference_allocations = json.loads(reference["allocations_json"])
        if actual_allocations == reference_allocations:
            exact_allocations += 1
        canonical = lambda value: sorted(value, key=lambda item: (item["ad_variant_id"], item["scope"]["scope_id"], item["allocation_usd"]))
        if canonical(actual_allocations) == canonical(reference_allocations):
            equivalent_allocations += 1
        if float(record["unallocated_budget_usd"]) == float(reference["unallocated_budget_usd"]):
            budget_matches += 1
        actual_metrics = json.loads(record["decision_metrics_json"])
        reference_metrics = json.loads(reference["decision_metrics_json"])
        metric_key = lambda item: (item.get("ad_variant_id", ""), item.get("scope", {}).get("scope_id", ""))
        actual_metrics = sorted(actual_metrics, key=metric_key)
        reference_metrics = sorted(reference_metrics, key=metric_key)
        def shared(actual, expected):
            if isinstance(expected, dict) and isinstance(actual, dict):
                return {key: shared(actual[key], expected[key]) for key in expected if key in actual}
            if isinstance(expected, list) and isinstance(actual, list):
                return [shared(a, e) for a, e in zip(actual, expected)]
            return actual
        actual_metrics = shared(actual_metrics, reference_metrics)
        if actual_metrics == reference_metrics:
            exact_metrics += 1
        def close(a, b):
            if isinstance(a, (int, float)) and isinstance(b, (int, float)):
                return isclose(float(a), float(b), rel_tol=0, abs_tol=0.01)
            if isinstance(a, list) and isinstance(b, list):
                return len(a) == len(b) and all(close(x, y) for x, y in zip(a, b))
            if isinstance(a, dict) and isinstance(b, dict):
                return set(a) == set(b) and all(close(a[k], b[k]) for k in a)
            return a == b
        if close(actual_metrics, reference_metrics):
            tolerant_metrics += 1
        else:
            metric_differences.append((record["case_id"], reference_metrics, actual_metrics))
        if actual_allocations != reference_allocations:
            differences.append((record["case_id"], reference_allocations, actual_allocations))
    print("sample_cases", len(records))
    print("exact_allocation_matches", exact_allocations)
    print("order_insensitive_allocation_matches", equivalent_allocations)
    print("unallocated_budget_matches", budget_matches)
    print("exact_metric_matches", exact_metrics)
    print("metric_matches_with_0.01_tolerance", tolerant_metrics)
    print("metric_differences", len(metric_differences))
    for difference in metric_differences[:5]:
        print("metric_difference", difference)
    print("allocation_mismatches", len(differences))
    for difference in differences[:20]:
        print(difference)
    print("reference_headers", list(expected[next(iter(expected))]))


if __name__ == "__main__":
    main()
