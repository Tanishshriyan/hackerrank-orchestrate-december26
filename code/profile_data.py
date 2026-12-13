"""Read-only profiling for the supplied campaign databases."""

from __future__ import annotations

import csv
import sqlite3
from collections import Counter
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "dataset"


def rows(path: Path, query: str, params: tuple = ()) -> list[sqlite3.Row]:
    with sqlite3.connect(path) as db:
        db.row_factory = sqlite3.Row
        return list(db.execute(query, params))


def profile_table(filename: str, table: str, query: str) -> None:
    path = DATASET / filename
    with sqlite3.connect(path) as db:
        db.row_factory = sqlite3.Row
        print(f"\n[{filename}:{table}]")
        for row in db.execute(query):
            print(dict(row))


def main() -> None:
    requests = list(csv.DictReader((DATASET / "marketing_requests.csv").open(encoding="utf-8-sig")))
    samples = list(csv.DictReader((DATASET / "sample_marketing_requests.csv").open(encoding="utf-8-sig")))
    print("request_count", len(requests), "sample_count", len(samples))
    print("objectives", Counter(row["objective"] for row in requests))
    print("secondary_metrics", Counter(row["secondary_metric"] for row in requests))
    print("request_date_range", min(row["as_of"] for row in requests), max(row["as_of"] for row in requests))

    profile_table("case_scopes.sqlite", "case_scopes", "SELECT * FROM case_scopes ORDER BY case_id, scope_id LIMIT 8")
    profile_table("ads.sqlite", "ads", "SELECT * FROM ads ORDER BY campaign_id, ad_id LIMIT 8")
    profile_table("delivery_report.sqlite", "delivery_report", "SELECT * FROM delivery_report ORDER BY delivery_id LIMIT 8")
    profile_table("outcome_reports.sqlite", "outcome_reports", "SELECT * FROM outcome_reports ORDER BY report_id LIMIT 12")
    profile_table("secondary_reports.sqlite", "secondary_reports", "SELECT * FROM secondary_reports ORDER BY report_id LIMIT 12")
    profile_table("ab_tests.sqlite", "ab_tests", "SELECT * FROM ab_tests ORDER BY comparison_id, arm_id LIMIT 12")
    profile_table("ad_limits.sqlite", "ad_limits", "SELECT * FROM ad_limits ORDER BY limit_id LIMIT 12")
    profile_table("video_segment_metrics.sqlite", "video_segment_metrics", "SELECT * FROM video_segment_metrics ORDER BY segment_report_id LIMIT 8")

    for filename, table, column in [
        ("outcome_reports.sqlite", "outcome_reports", "stage"),
        ("outcome_reports.sqlite", "outcome_reports", "event"),
        ("secondary_reports.sqlite", "secondary_reports", "metric"),
        ("ab_tests.sqlite", "ab_tests", "assignment_method"),
        ("ab_tests.sqlite", "ab_tests", "changed_element"),
    ]:
        with sqlite3.connect(DATASET / filename) as db:
            values = [row[0] for row in db.execute(f"SELECT DISTINCT {column} FROM {table} ORDER BY {column}")]
        print(f"distinct {filename}:{table}.{column}", values)


if __name__ == "__main__":
    main()
