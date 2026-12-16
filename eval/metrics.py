"""Metrics over evaluated scenarios."""
from __future__ import annotations

import re
import statistics
from typing import Optional

LABELS = ["Hot", "Warm", "Cold"]


def budget_band(value: Optional[float]) -> str:
    if value is None:
        return "none"
    if value < 25_000:
        return "<25k"
    if value < 100_000:
        return "25k-1L"
    if value < 500_000:
        return "1L-5L"
    return ">=5L"


def timeline_band(days: Optional[int]) -> str:
    if days is None:
        return "none"
    if days <= 30:
        return "<=30"
    if days <= 90:
        return "31-90"
    return ">90"


def norm_name(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    return re.sub(r"[^a-z0-9&]+", " ", value.lower()).strip()


def field_matches(field: str, expected, predicted) -> bool:
    if field in ("company", "location"):
        return norm_name(expected) == norm_name(predicted)
    return expected == predicted


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    k = (len(ordered) - 1) * pct
    lo, hi = int(k), min(int(k) + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo)


def compute(records: list[dict]) -> dict:
    n = len(records)
    confusion = {e: {p: 0 for p in LABELS + ["None"]} for e in LABELS}
    for r in records:
        confusion[r["expected"]["score"]][r["predicted"]["score"] or "None"] += 1
    per_class = {}
    for label in LABELS:
        tp = confusion[label][label]
        fn = sum(confusion[label].values()) - tp
        fp = sum(confusion[e][label] for e in LABELS if e != label)
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        per_class[label] = {"precision": precision, "recall": recall, "f1": f1, "support": tp + fn}

    def rate(key: str, subset: Optional[list[dict]] = None) -> float:
        rows = subset if subset is not None else records
        return sum(r["correct"][key] for r in rows) / len(rows) if rows else 0.0

    field_totals: dict[str, list[int]] = {}
    for r in records:
        for field, ok in r["correct"]["fields"].items():
            field_totals.setdefault(field, [0, 0])
            field_totals[field][0] += int(ok)
            field_totals[field][1] += 1
    field_acc = {f: c / t for f, (c, t) in field_totals.items()}
    all_fields = [ok for r in records for ok in r["correct"]["fields"].values()]

    dup = [r for r in records if r["category"] == "duplicates"]
    adv = [r for r in records if r["category"] == "adversarial"]
    lead_counts: dict[str, int] = {}
    for r in records:
        for lead_id in r["predicted"]["lead_ids"]:
            lead_counts[lead_id] = lead_counts.get(lead_id, 0) + 1
    false_merges = sum(1 for c in lead_counts.values() if c > 1)

    per_lead_latency = [r["latency_ms"] / max(r["predicted"]["unique_leads"], 1) for r in records]
    event_latency = [x for r in records for x in r["event_latencies_ms"]]
    total_leads = sum(r["predicted"]["unique_leads"] for r in records) or 1

    by_split = {}
    for split in ("dev", "holdout"):
        rows = [r for r in records if r["split"] == split]
        if rows:
            by_split[split] = {"n": len(rows), "score_accuracy": rate("score", rows), "route_accuracy": rate("route", rows)}
    by_category = {}
    for cat in sorted({r["category"] for r in records}):
        rows = [r for r in records if r["category"] == cat]
        by_category[cat] = {"n": len(rows), "score_accuracy": rate("score", rows), "route_accuracy": rate("route", rows)}

    return {
        "n": n,
        "score_accuracy": rate("score"),
        "confusion": confusion,
        "per_class": per_class,
        "macro_f1": statistics.mean(per_class[l]["f1"] for l in LABELS),
        "hot_recall": per_class["Hot"]["recall"],
        "hot_precision": per_class["Hot"]["precision"],
        "route_accuracy": rate("route"),
        "status_accuracy": rate("status"),
        "message_count_accuracy": rate("messages"),
        "clarification_accuracy": rate("clarification"),
        "field_accuracy": field_acc,
        "field_accuracy_overall": sum(all_fields) / len(all_fields) if all_fields else 0.0,
        "dedup_correct": rate("dedup", dup) if dup else None,
        "dedup_cases": len(dup),
        "false_merges": false_merges,
        "guardrail_correct": rate("guardrail", adv) if adv else None,
        "guardrail_cases": len(adv),
        "latency_ms_per_lead_mean": statistics.mean(per_lead_latency) if per_lead_latency else 0.0,
        "latency_ms_per_lead_p50": percentile(per_lead_latency, 0.5),
        "latency_ms_per_lead_p95": percentile(per_lead_latency, 0.95),
        "latency_ms_per_event_p95": percentile(event_latency, 0.95),
        "cost_usd_total": sum(r["cost_usd"] for r in records),
        "cost_usd_per_lead": sum(r["cost_usd"] for r in records) / total_leads,
        "llm_calls": sum(r["llm_calls"] for r in records),
        "fallback_scenarios": sum("fallback_model_used" in r["flags"] for r in records),
        "llm_failed_scenarios": sum("llm_failed" in r["flags"] for r in records),
        "llm_retries": sum(r["llm_retries"] for r in records),
        "by_split": by_split,
        "by_category": by_category,
    }
