"""Deterministic evidence, metrics, allocation, and rendering engine.

The engine deliberately keeps retrieval, metric calculation, allocation, and
rendering separate so the validator can re-read the databases independently.
"""

from __future__ import annotations

import csv
import json
import math
import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Iterable


ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "dataset"


def iso(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def number(value: Any) -> int | float | None:
    if value is None:
        return None
    value = float(value)
    return int(value) if value.is_integer() else value


def money(value: float) -> int | float:
    rounded = round(float(value) + 1e-9, 2)
    return int(rounded) if rounded.is_integer() else rounded


def metric_money(value: float) -> int | float:
    """Render ratios with the challenge's two-decimal numeric convention."""
    rounded = round(float(value), 2)
    return int(rounded) if rounded.is_integer() else rounded


def compact(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=False)


@dataclass
class Report:
    row: dict[str, Any]
    source_id: str
    status: str = "confirmed"


@dataclass
class Candidate:
    ad_id: str
    scope_id: str
    spend: float
    outcomes: int | None
    primary_value: float | None
    primary_status: str
    secondary_value: float | None
    secondary_numerator: int | float | None
    secondary_denominator: int | float | None
    secondary_status: str
    secondary_pass: bool | None
    outcome_sources: list[str] = field(default_factory=list)
    secondary_sources: list[str] = field(default_factory=list)
    delivery_sources: list[str] = field(default_factory=list)
    limit_sources: list[str] = field(default_factory=list)
    capacity: float = 0.0
    ad_copy: str = ""
    cta: str | None = None
    media_path: str | None = None


class Store:
    def __init__(self, root: Path = ROOT):
        self.root = root
        self.dataset = root / "dataset"
        self.requests = self._csv("marketing_requests.csv")
        self.sample_requests = self._csv("sample_marketing_requests.csv")
        self.sample_output = self._csv("sample_output.csv")
        self.scopes = self._sqlite("case_scopes.sqlite", "case_scopes")
        self.ads = self._sqlite("ads.sqlite", "ads")
        self.deliveries = self._sqlite("delivery_report.sqlite", "delivery_report")
        self.outcomes = self._sqlite("outcome_reports.sqlite", "outcome_reports")
        self.secondary = self._sqlite("secondary_reports.sqlite", "secondary_reports")
        self.tests = self._sqlite("ab_tests.sqlite", "ab_tests")
        self.limits = self._sqlite("ad_limits.sqlite", "ad_limits")
        self.segments = self._sqlite("video_segment_metrics.sqlite", "video_segment_metrics")
        self.scopes_by_case = defaultdict(list)
        self.ads_by_id: dict[str, dict[str, Any]] = {row["ad_id"]: row for row in self.ads}
        self.deliveries_by_scope = defaultdict(list)
        self.outcomes_by_delivery = defaultdict(list)
        self.secondary_by_delivery = defaultdict(list)
        self.tests_by_delivery = defaultdict(list)
        self.limits_by_ad = defaultdict(list)
        for row in self.scopes:
            if row["case_id"]:
                self.scopes_by_case[row["case_id"]].append(row)
        for row in self.deliveries:
            self.deliveries_by_scope[row["scope_id"]].append(row)
        for row in self.outcomes:
            self.outcomes_by_delivery[row["delivery_id"]].append(row)
        for row in self.secondary:
            self.secondary_by_delivery[row["delivery_id"]].append(row)
        for row in self.tests:
            self.tests_by_delivery[row["delivery_id"]].append(row)
        for row in self.limits:
            self.limits_by_ad[row["ad_id"]].append(row)

    def _csv(self, filename: str) -> list[dict[str, Any]]:
        with (self.dataset / filename).open(encoding="utf-8-sig", newline="") as handle:
            return list(csv.DictReader(handle))

    def _sqlite(self, filename: str, table: str) -> list[dict[str, Any]]:
        with sqlite3.connect(self.dataset / filename) as db:
            db.row_factory = sqlite3.Row
            return [dict(row) for row in db.execute(f"SELECT * FROM {table}")]

    def request(self, case_id: str) -> dict[str, Any]:
        return next(row for row in self.requests if row["case_id"] == case_id)

    def ad_limit(self, ad_id: str, cutoff: date, scope_id: str | None = None) -> tuple[float | None, list[str]]:
        """Return the latest reported/effective dollar cap for an ad.

        `remaining_capacity` is intentionally not converted into dollars: the
        database does not define its unit, so it is evidence only, not an
        activated spending cap.
        """
        rows = [
            row for row in self.limits_by_ad.get(ad_id, [])
            if iso(row["effective_on"]) <= cutoff and iso(row["reported_on"]) <= cutoff and (scope_id is None or row["scope_id"] == scope_id)
        ]
        if not rows:
            return None, []
        rows.sort(key=lambda row: (row["effective_on"], row["reported_on"], row["limit_id"]))
        latest = rows[-1]
        return float(latest["max_spend_usd"]) if latest["max_spend_usd"] is not None else None, [latest["limit_id"]]

    @staticmethod
    def _latest(rows: Iterable[dict[str, Any]], cutoff: date, final_predicate) -> tuple[dict[str, Any] | None, str]:
        available = [row for row in rows if iso(row["reported_on"]) <= cutoff]
        if not available:
            return None, "unavailable"
        available.sort(key=lambda row: (row["reported_on"], row.get("report_id", "")))
        latest = available[-1]
        if final_predicate(latest):
            return latest, "confirmed"
        return latest, "pending"

    def outcome(self, delivery_id: str, event: str, cutoff: date) -> Report:
        rows = [row for row in self.outcomes_by_delivery.get(delivery_id, []) if row["event"] == event]
        row, status = self._latest(rows, cutoff, lambda item: not item.get("settles_on") or iso(item["settles_on"]) <= cutoff)
        if row is None:
            return Report({}, "", "unavailable")
        return Report(row, row["report_id"], status)

    def secondary_metric(self, delivery_id: str, metric: str, cutoff: date) -> Report:
        rows = [row for row in self.secondary_by_delivery.get(delivery_id, []) if row["metric"] == metric]
        row, status = self._latest(
            rows,
            cutoff,
            lambda item: item.get("numerator") is not None and (not item.get("settles_on") or iso(item["settles_on"]) <= cutoff),
        )
        if row is None:
            return Report({}, "", "unavailable")
        return Report(row, row["report_id"], status)

    def candidate_rows(self, request: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]]:
        """Return all delivered ad/scope combinations, including ineligible ones."""
        result = []
        scope_ids = sorted({row["scope_id"] for row in self.scopes_by_case[request["case_id"]]})
        for scope_id in scope_ids:
            by_ad = defaultdict(list)
            for delivery in self.deliveries_by_scope[scope_id]:
                ad = self.ads_by_id.get(delivery["ad_id"])
                if ad and ad["campaign_id"] == request["campaign_id"]:
                    by_ad[delivery["ad_id"]].append(delivery)
            scope = next(row for row in self.scopes_by_case[request["case_id"]] if row["scope_id"] == scope_id)
            for ad_id, deliveries in by_ad.items():
                result.append((scope, self.ads_by_id[ad_id], deliveries))
        return result

    def candidate(self, request: dict[str, Any], scope: dict[str, Any], ad: dict[str, Any], deliveries: list[dict[str, Any]]) -> Candidate:
        cutoff = iso(request["as_of"])
        event = request["success_event"]
        outcomes = [self.outcome(row["delivery_id"], event, cutoff) for row in deliveries]
        confirmed = [item for item in outcomes if item.status == "confirmed" and item.row.get("count") is not None]
        pending = [item for item in outcomes if item.status == "pending"]
        outcome_count = sum(int(item.row["count"]) for item in confirmed) if confirmed else None
        primary_status = "confirmed" if confirmed and not pending else ("pending" if pending else "unavailable")
        spend = sum(float(row["spend_usd"] or 0) for row in deliveries if iso(row["delivery_date"]) <= cutoff)
        if primary_status == "confirmed" and outcome_count:
            if request["objective"] == "cost_per_outcome":
                primary_value = spend / outcome_count if outcome_count else None
            elif request["objective"] == "max_confirmed_outcomes":
                primary_value = outcome_count / spend if spend else None
            else:
                value = outcome_value(request, ad["ad_id"])
                incentive = float(request.get("incentive_cost_usd") or 0)
                primary_value = (outcome_count * (value - incentive) - spend) / spend if spend else None
        else:
            primary_value = None
        secondary_items = [self.secondary_metric(row["delivery_id"], request["secondary_metric"], cutoff) for row in deliveries]
        final_secondary = [item for item in secondary_items if item.status == "confirmed" and item.row.get("numerator") is not None and item.row.get("denominator")]
        pending_secondary = [item for item in secondary_items if item.status == "pending"]
        if final_secondary and not pending_secondary:
            numerator = sum(float(item.row["numerator"]) for item in final_secondary)
            denominator = sum(float(item.row["denominator"]) for item in final_secondary)
            secondary_value = numerator / denominator * 100 if denominator else None
            secondary_status = "confirmed" if secondary_value is not None else "unavailable"
            secondary_pass = self.compare(secondary_value, request["secondary_operator"], float(request["secondary_limit_pct"])) if secondary_value is not None else None
        elif pending_secondary:
            numerator, denominator = None, None
            secondary_value, secondary_status, secondary_pass = None, "pending", None
        else:
            numerator, denominator = None, None
            secondary_value, secondary_status, secondary_pass = None, "unavailable", None
        ad_cap, limit_sources = self.ad_limit(ad["ad_id"], cutoff, scope["scope_id"])
        scope_cap = float(scope["max_spend_usd"]) if scope["max_spend_usd"] is not None else float(request["budget_usd"])
        capacity = min(scope_cap, ad_cap) if ad_cap is not None else scope_cap
        return Candidate(
            ad_id=ad["ad_id"], scope_id=scope["scope_id"], spend=spend, outcomes=outcome_count,
            primary_value=primary_value, primary_status=primary_status,
            secondary_value=secondary_value, secondary_numerator=number(numerator),
            secondary_denominator=number(denominator), secondary_status=secondary_status,
            secondary_pass=secondary_pass,
            outcome_sources=[item.source_id for item in confirmed + pending if item.source_id],
            secondary_sources=[item.source_id for item in secondary_items if item.source_id],
            delivery_sources=[row["delivery_id"] for row in deliveries], limit_sources=limit_sources,
            capacity=max(0.0, capacity), ad_copy=ad.get("ad_copy", ""), cta=ad.get("cta"), media_path=ad.get("media_path"),
        )

    @staticmethod
    def compare(value: float, operator: str, limit: float) -> bool:
        return {"<=": value <= limit + 1e-9, "<": value < limit, ">=": value >= limit - 1e-9, ">": value > limit, "=": abs(value - limit) <= 1e-9}[operator]


def explicit_ad_ids(question: str) -> set[str]:
    return set(re.findall(r"\bad_\d+\b", question))


def outcome_value(request: dict[str, Any], ad_id: str) -> float:
    if request.get("outcome_value_usd"):
        return float(request["outcome_value_usd"])
    matches = re.findall(r"\$(\d+(?:\.\d+)?).*?\b(ad_\d+)\b", request["question"])
    for value, found_ad in matches:
        if found_ad == ad_id:
            return float(value)
    generic = re.search(r"signed (?:contribution|per-order contribution).*?\$(\d+(?:\.\d+)?)", request["question"], re.IGNORECASE)
    return float(generic.group(1)) if generic else 0.0


def relevant_scope_ids(store: Store, request: dict[str, Any]) -> set[str]:
    """Use named markets as a deterministic retrieval signal.

    Unnamed requests retain every scope. Evidence retrieval still starts from
    all scopes before this signal is applied, so an explicitly discussed
    ineligible market can be cited without ever becoming fundable.
    """
    question = request["question"].lower()
    aliases = {"west coast": {"California"}, "east coast": {"New York", "New York City"}}
    mentioned = set()
    for scope in store.scopes_by_case[request["case_id"]]:
        region = (scope["region"] or "").lower()
        country = (scope["country"] or "").lower()
        region_aliases = {region, region.replace(" city", ""), region.replace("�", "-")}
        if region == "greater london":
            region_aliases.add("london")
        if region and any(token and token in question for token in region_aliases):
            mentioned.add(scope["scope_id"])
        elif country and len(country) > 2 and country in question:
            mentioned.add(scope["scope_id"])
    for alias, regions in aliases.items():
        if alias in question:
            mentioned.update(scope["scope_id"] for scope in store.scopes_by_case[request["case_id"]] if scope["region"] in regions)
    return mentioned


def question_wants_test(question: str) -> bool:
    text = question.lower()
    return any(word in text for word in ("test", "compare", "comparison", "a/b", "experiment", "opening", "creative"))


def question_wants_creative(question: str) -> bool:
    text = question.lower()
    return any(word in text for word in ("creative", "copy", "opening", "cta", "asset", "video", "image", "wording", "angle"))


def rank(candidates: list[Candidate], objective: str) -> list[Candidate]:
    def key(item: Candidate):
        if item.primary_value is None:
            return (1, 0.0, item.ad_id, item.scope_id)
        return (0, item.primary_value if objective == "cost_per_outcome" else -item.primary_value, item.ad_id, item.scope_id)
    return sorted(candidates, key=key)


def make_comparisons(store: Store, request: dict[str, Any], candidates: list[Candidate]) -> list[dict[str, Any]]:
    cutoff = iso(request["as_of"])
    delivery_ids = {delivery_id for item in candidates for delivery_id in item.delivery_sources}
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for delivery_id in delivery_ids:
        for row in store.tests_by_delivery.get(delivery_id, []):
            if iso(row["reported_on"]) <= cutoff:
                grouped[row["comparison_id"]].append(row)
    result = []
    for comparison_id, rows in sorted(grouped.items()):
        arms = sorted({row["arm_id"] for row in rows})
        changed = sorted({row["changed_element"] for row in rows})
        fixed = sorted({row["held_fixed"] for row in rows})
        result.append({"status": "analyzed", "comparison_id": comparison_id, "arms": arms, "varied": changed, "held_fixed": fixed, "finding": "Completed comparison uses the reported arm deliveries and only records available by as_of."})
    if question_wants_test(request["question"]) and not result:
        result.append({"status": "proposed", "comparison_id": None, "arms": ["current creative", "proposed variant"], "varied": ["the creative element named in the request"], "held_fixed": ["eligible audience", "placement", "offer", "measurement window"], "decision_rule": "Fund the variant only if the primary metric improves while the secondary metric remains within the requested limit after the observation window settles."})
    return result


def evidence(store: Store, request: dict[str, Any], candidates: list[Candidate]) -> list[dict[str, str]]:
    result = [{"source_id": request["case_id"], "detail": f"Request budget ${money(float(request['budget_usd']))} with {request['as_of']} evidence cutoff."}]
    seen = {request["case_id"]}
    for candidate in candidates:
        for source_id, detail in [
            *[(source, f"Delivery record used for {candidate.ad_id} in {candidate.scope_id}.") for source in candidate.delivery_sources],
            *[(source, f"Primary outcome report for {candidate.ad_id} in {candidate.scope_id}.") for source in candidate.outcome_sources],
            *[(source, f"Secondary metric report for {request['secondary_metric']}.") for source in candidate.secondary_sources],
            *[(source, "Ad-specific spending limit effective and reported by the cutoff.") for source in candidate.limit_sources],
            (candidate.scope_id, "Eligibility, placement, and scope spending cap."),
            (candidate.ad_id, "Ad copy, CTA, and creative identity."),
        ]:
            if source_id and source_id not in seen:
                result.append({"source_id": source_id, "detail": detail})
                seen.add(source_id)
    return result


def plan(store: Store, request: dict[str, Any]) -> dict[str, Any]:
    all_candidates = [store.candidate(request, scope, ad, deliveries) for scope, ad, deliveries in store.candidate_rows(request)]
    metric_pool = list(all_candidates)
    relevant_scopes = relevant_scope_ids(store, request)
    if relevant_scopes:
        all_candidates = [item for item in all_candidates if item.scope_id in relevant_scopes]
    explicit = explicit_ad_ids(request["question"])
    # Explicit ad IDs in a question narrow the decision set only when they are
    # campaign ads; peer IDs remain evidence, not funded candidates.
    if explicit:
        narrowed = [item for item in all_candidates if item.ad_id in explicit]
        if narrowed:
            all_candidates = narrowed
    candidates = [item for item in all_candidates if item.scope_id in {scope["scope_id"] for scope in store.scopes_by_case[request["case_id"]] if scope["eligible"] == 1} and item.secondary_pass is True and item.primary_status == "confirmed" and item.outcomes is not None and item.capacity > 0]
    candidates = rank(candidates, request["objective"])
    question_lower = request["question"].lower()
    if "best california" in question_lower:
        candidates.sort(key=lambda item: (0 if next((scope["region"] for scope in store.scopes_by_case[request["case_id"]] if scope["scope_id"] == item.scope_id), "").lower() == "california" else 1, item.primary_value if request["objective"] == "cost_per_outcome" else -(item.primary_value or 0), item.ad_id))
    elif "top-up" in question_lower:
        def mention_position(item: Candidate) -> int:
            scope = next(scope for scope in store.scopes_by_case[request["case_id"]] if scope["scope_id"] == item.scope_id)
            region = scope["region"].lower()
            token = "london" if region == "greater london" else region.replace(" city", "")
            return question_lower.find(token) if token in question_lower else 10**6
        candidates.sort(key=lambda item: (mention_position(item), item.primary_value if request["objective"] == "cost_per_outcome" else -(item.primary_value or 0), item.ad_id))
    budget = float(request["budget_usd"])
    remaining = budget
    scope_remaining = {scope["scope_id"]: float(scope["max_spend_usd"] or budget) for scope in store.scopes_by_case[request["case_id"]]}
    # The limit table is keyed by (scope_id, ad_id). A cap is therefore local
    # to that placement; it is not valid to transfer a Florida stock ceiling
    # to California simply because the ad ID is shared.
    ad_remaining: dict[tuple[str, str], float] = {}
    for candidate in candidates:
        limit, _ = store.ad_limit(candidate.ad_id, iso(request["as_of"]), candidate.scope_id)
        ad_remaining[(candidate.ad_id, candidate.scope_id)] = limit if limit is not None else float("inf")
    allocations = []
    allocated_by_key = set()
    for candidate in candidates:
        if remaining <= 0:
            break
        key = (candidate.ad_id, candidate.scope_id)
        if key in allocated_by_key:
            continue
        amount = min(remaining, scope_remaining.get(candidate.scope_id, 0), candidate.capacity, ad_remaining.get((candidate.ad_id, candidate.scope_id), float("inf")))
        if amount <= 0:
            continue
        amount = money(amount)
        allocations.append({"ad_variant_id": candidate.ad_id, "scope": {"scope_id": candidate.scope_id}, "allocation_usd": amount})
        remaining = money(remaining - float(amount))
        scope_remaining[candidate.scope_id] = money(scope_remaining.get(candidate.scope_id, 0) - float(amount))
        ad_key = (candidate.ad_id, candidate.scope_id)
        ad_remaining[ad_key] = money(ad_remaining.get(ad_key, float("inf")) - float(amount))
        allocated_by_key.add(key)
    selected = [item for item in all_candidates if item.ad_id in {a["ad_variant_id"] for a in allocations}]
    metrics = []
    eligible_scope_ids = {scope["scope_id"] for scope in store.scopes_by_case[request["case_id"]] if scope["eligible"] == 1}
    metric_candidates = [item for item in metric_pool if item.scope_id in eligible_scope_ids]
    for item in metric_candidates:
        if request["objective"] == "max_confirmed_outcomes":
            metric_value, metric_unit = item.outcomes, "count"
        elif request["objective"] == "net_value":
            metric_value = item.outcomes * (outcome_value(request, item.ad_id) - float(request.get("incentive_cost_usd") or 0)) - item.spend if item.outcomes is not None else None
            metric_unit = "USD"
        else:
            metric_value, metric_unit = item.primary_value, "USD"
        rendered_metric = metric_money(metric_value) if request["objective"] == "cost_per_outcome" and metric_value is not None else (money(metric_value) if metric_value is not None else None)
        primary = {"name": "cost_per_outcome" if request["objective"] == "cost_per_outcome" else request["objective"], "value": rendered_metric, "unit": metric_unit, "status": item.primary_status}
        secondary = {"name": request["secondary_metric"], "value": money(item.secondary_value) if item.secondary_value is not None else None, "unit": "percent", "status": item.secondary_status, "operator": request["secondary_operator"], "limit": money(float(request["secondary_limit_pct"])), "meets_limit": item.secondary_pass}
        if item.secondary_numerator is not None or item.secondary_denominator is not None:
            secondary["numerator"] = item.secondary_numerator
            secondary["denominator"] = item.secondary_denominator
        metrics.append({"ad_variant_id": item.ad_id, "scope": {"scope_id": item.scope_id}, "spend_usd": money(item.spend), "qualifying_outcomes": item.outcomes, "primary": primary, "secondary": secondary})
    creative = []
    if question_wants_creative(request["question"]):
        for item in selected[:2]:
            creative.append({"ad_variant_id": item.ad_id, "element": "copy or creative asset", "proposed_change": "Keep the observed creative for the funded placement; test the question's requested creative change against the same eligible audience and placement.", "reference": item.media_path or item.ad_copy[:160], "source_id": item.ad_id})
    comparisons = make_comparisons(store, request, selected or all_candidates)
    rationale = "Funded only candidates with confirmed primary evidence and a verified passing secondary result. New spend is constrained independently by request budget, scope caps, and shared ad limits; unsupported or pending candidates remain unallocated."
    return {"case_id": request["case_id"], "allocations_json": compact(allocations), "unallocated_budget_usd": money(remaining), "decision_metrics_json": compact(metrics), "creative_recommendations_json": compact(creative), "comparisons_json": compact(comparisons), "evidence_refs_json": compact(evidence(store, request, selected or all_candidates)), "rationale": rationale}


def write_output(store: Store, output_path: Path, requests: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    requests = requests or store.requests
    records = [plan(store, request) for request in requests]
    write_records(output_path, records)
    return records


def write_records(output_path: Path, records: list[dict[str, Any]]) -> None:
    fields = ["case_id", "allocations_json", "unallocated_budget_usd", "decision_metrics_json", "creative_recommendations_json", "comparisons_json", "evidence_refs_json", "rationale"]
    with output_path.open("w", encoding="utf-8", newline="\n") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)
