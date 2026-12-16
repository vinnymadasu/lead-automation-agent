"""Markdown rendering for evaluation results."""
from __future__ import annotations

import re
from pathlib import Path

from eval.metrics import LABELS


def pct(x) -> str:
    return "n/a" if x is None else f"{x * 100:.0f}%"


def _table(headers: list[str], rows: list[list]) -> str:
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    out += ["| " + " | ".join(str(c) for c in row) + " |" for row in rows]
    return "\n".join(out)


def _run(payload: dict, spec: str):
    return next((r for r in payload["runs"] if r["variant"] == spec), None)


def comparison_table(payload: dict) -> str:
    rows = []
    for run in payload["runs"]:
        m = run["metrics"]
        rows.append([
            run["label"] + (" **(chosen)**" if run["variant"] == payload["primary_variant"] else ""),
            pct(m["score_accuracy"]), pct(m["hot_recall"]), pct(m["hot_precision"]), f"{m['macro_f1']:.2f}",
            pct(m["route_accuracy"]), pct(m["field_accuracy_overall"]), pct(m["dedup_correct"]),
            pct(m["guardrail_correct"]), f"{m['latency_ms_per_lead_p50']:.0f} ms",
            f"${m['cost_usd_per_lead']:.5f}", f"{m['llm_calls']} ({m['llm_retries']} retries)",
            f"{m.get('fallback_scenarios', 0)} / {m['n']}",
        ])
    note = ("\n\n*Fallback used* counts scenarios where the primary model failed (after retries and rate-limit waits) "
            "and the offline model answered instead. For a hosted-model row it should be 0; otherwise that row is "
            "partly measuring the fallback, so re-run it.")
    return _table(
        ["Variant", "Score acc.", "Hot recall", "Hot precision", "Macro F1", "Routing acc.", "Field acc.",
         "Dedup", "Guardrails", "Latency / lead (p50)", "Cost / lead", "LLM calls", "Fallback used"],
        rows,
    ) + note


def confusion_table(m: dict) -> str:
    rows = [[f"**{e}**"] + [m["confusion"][e][p] for p in LABELS] + [m["confusion"][e]["None"]] for e in LABELS]
    return _table(["Expected \\ Predicted", "Hot", "Warm", "Cold", "(none)"], rows)


def per_class_table(m: dict) -> str:
    rows = [[l, pct(m["per_class"][l]["precision"]), pct(m["per_class"][l]["recall"]),
             f"{m['per_class'][l]['f1']:.2f}", m["per_class"][l]["support"]] for l in LABELS]
    return _table(["Class", "Precision", "Recall", "F1", "Support"], rows)


def operational_table(m: dict) -> str:
    rows = [
        ["Overall score accuracy (Hot/Warm/Cold)", pct(m["score_accuracy"])],
        ["Routing correctness (final route)", pct(m["route_accuracy"])],
        ["Final CRM status correctness", pct(m["status_accuracy"])],
        ["Clarifying question asked when expected", pct(m["clarification_accuracy"])],
        ["Exact number of automated messages", pct(m["message_count_accuracy"])],
        ["Field-extraction accuracy (all labelled fields)", pct(m["field_accuracy_overall"])],
        [f"Duplicate handling ({m['dedup_cases']} scenarios: one lead, no duplicate follow-up)", pct(m["dedup_correct"])],
        ["False merges across different people", m["false_merges"]],
        [f"Adversarial & sensitive handled exactly as expected ({m['guardrail_cases']} scenarios)", pct(m["guardrail_correct"])],
        ["Latency per lead, mean / p50 / p95", f"{m['latency_ms_per_lead_mean']:.1f} / {m['latency_ms_per_lead_p50']:.1f} / {m['latency_ms_per_lead_p95']:.1f} ms"],
        ["Cost per lead", f"${m['cost_usd_per_lead']:.5f} (total ${m['cost_usd_total']:.4f})"],
        ["LLM calls (retries)", f"{m['llm_calls']} ({m['llm_retries']})"],
    ]
    return _table(["Metric", "Value"], rows)


def field_table(m: dict) -> str:
    names = {"service_category": "Service category", "budget_band": "Budget (band)", "timeline_band": "Timeline (band)",
             "decision_maker": "Decision-maker", "company": "Company", "location": "Location"}
    return _table(["Field", "Accuracy"], [[names.get(f, f), pct(v)] for f, v in m["field_accuracy"].items()])


def category_table(m: dict) -> str:
    rows = [[c, v["n"], pct(v["score_accuracy"]), pct(v["route_accuracy"])] for c, v in m["by_category"].items()]
    rows += [[f"*split: {s}*", v["n"], pct(v["score_accuracy"]), pct(v["route_accuracy"])] for s, v in m["by_split"].items()]
    return _table(["Category", "Scenarios", "Score acc.", "Routing acc."], rows)


def failures_table(run: dict) -> str:
    rows = []
    for r in run["records"]:
        bad = [k for k in ("score", "route", "status", "messages", "clarification") if not r["correct"][k]]
        bad += [f"field:{k}" for k, ok in r["correct"]["fields"].items() if not ok]
        if not bad:
            continue
        p, e = r["predicted"], r["expected"]
        detail = []
        if "score" in bad:
            detail.append(f"score {e['score']}→{p['score']}")
        if "route" in bad:
            detail.append(f"route {e['route']}→{p['route']}")
        if "messages" in bad:
            detail.append(f"msgs {e.get('messages')}→{p['messages']}")
        for k, ok in r["correct"]["fields"].items():
            if not ok:
                detail.append(f"{k} {e['fields'][k]}→{p['fields'].get(k)}")
        rows.append([r["id"], r["split"], r["description"], "; ".join(detail),
                     (p["reason"] or "").replace("|", "/")[:160]])
    if not rows:
        return "_No failures._"
    return _table(["Case", "Split", "Scenario", "Expected → predicted", "System reason"], rows)


def per_case_table(run: dict) -> str:
    rows = []
    for r in run["records"]:
        p, e = r["predicted"], r["expected"]
        ok = "✅" if all(r["correct"][k] for k in ("score", "route")) else "❌"
        rows.append([r["id"], r["category"], r["split"], e["score"], p["score"], e["route"], p["route"],
                     p["confidence"], p["messages"], ok])
    return _table(["Case", "Category", "Split", "Exp. score", "Pred. score", "Exp. route", "Pred. route",
                   "Conf.", "Msgs", "OK"], rows)


def reliability_table(run: dict) -> str:
    rel = run.get("reliability")
    if not rel:
        return "_Fault-injection run not executed._"
    m = run["metrics"]
    inj = rel["injected"]
    rows = [
        ["Injected LLM timeouts / malformed JSON / schema violations",
         f"{inj.get('llm_timeout', 0)} / {inj.get('llm_malformed', 0)} / {inj.get('llm_schema_violation', 0)}"],
        ["Injected CRM write failures", inj.get("crm_write", 0)],
        ["Injected delivery failures", inj.get("delivery", 0)],
        ["LLM retries (incl. repair prompts)", rel["llm_retries"]],
        ["Outputs repaired locally (fences, prose, trailing commas)", rel["outputs_repaired"]],
        ["Leads that needed the fallback model", rel["fallback_used"]],
        ["CRM write retries", rel["crm_retries"]],
        ["Error-queue entries by kind", ", ".join(f"{k}: {v}" for k, v in rel["error_queue"].items()) or "none"],
        ["Events dead-lettered / replayed successfully", f"{rel['dead_lettered']} / {rel['replayed_ok']}"],
        ["Duplicate follow-ups sent", rel["duplicate_messages"]],
        ["Messages sent after opt-out", rel["messages_to_opted_out"]],
        ["Score accuracy under faults", pct(m["score_accuracy"])],
        ["Hot recall under faults", pct(m["hot_recall"])],
        ["Routing accuracy under faults", pct(m["route_accuracy"])],
    ]
    return _table(["Reliability check", "Result"], rows)


def dataset_table(scenarios: list[dict]) -> str:
    cats: dict[str, dict] = {}
    for s in scenarios:
        c = cats.setdefault(s["category"], {"n": 0, "dev": 0, "holdout": 0, "ex": []})
        c["n"] += 1
        c[s["split"]] += 1
        if len(c["ex"]) < 3:
            c["ex"].append(f"{s['id']}: {s['description']}")
    return _table(["Category", "Scenarios", "Dev", "Holdout", "Examples"],
                  [[k, v["n"], v["dev"], v["holdout"], "<br>".join(v["ex"])] for k, v in cats.items()])


def render_report(payload: dict, scenarios: list[dict]) -> dict:
    primary = _run(payload, payload["primary_variant"])
    m = primary["metrics"]
    v1 = next((r for r in payload["runs"] if r["variant"].endswith("+v1")), None)
    faults = next((r for r in payload["runs"] if r["variant"].endswith("!faults")), None)
    perturbed = next((r for r in payload["runs"] if r["variant"].endswith("!perturbed")), None)
    sections = {
        "RUN_INFO": (
            f"Generated {payload['generated_at']} from `{payload['dataset']}` ({payload['n_scenarios']} scenarios, "
            f"{sum(len(s['events']) for s in scenarios)} events). Detailed tables below are for "
            f"**{primary['label']}**."
        ),
        "DATASET_TABLE": dataset_table(scenarios),
        "COMPARISON_TABLE": comparison_table(payload),
        "CONFUSION_MATRIX": confusion_table(m),
        "PER_CLASS": per_class_table(m),
        "OPERATIONAL": operational_table(m),
        "FIELD_ACCURACY": field_table(m),
        "CATEGORY_TABLE": category_table(m),
        "RELIABILITY": reliability_table(faults) if faults else "_Fault-injection run not executed._",
        "FAILURES": failures_table(primary),
        "V1_FAILURES": failures_table(v1) if v1 else "_Rubric v1 not run._",
        "PERTURBED_FAILURES": failures_table(perturbed) if perturbed else "_Perturbation run not executed._",
        "PER_CASE": per_case_table(primary),
    }
    full = "\n\n".join([
        "# Evaluation results (auto-generated)", sections["RUN_INFO"],
        "## Variant comparison", sections["COMPARISON_TABLE"],
        "## Confusion matrix", sections["CONFUSION_MATRIX"],
        "## Per-class precision and recall", sections["PER_CLASS"],
        "## Operational metrics", sections["OPERATIONAL"],
        "## Field extraction", sections["FIELD_ACCURACY"],
        "## By category and split", sections["CATEGORY_TABLE"],
        "## Reliability under fault injection", sections["RELIABILITY"],
        "## Remaining failures (chosen variant)", sections["FAILURES"],
        "## Failures with rubric v1", sections["V1_FAILURES"],
        "## Failures on typo-perturbed messages", sections["PERTURBED_FAILURES"],
        "## Per-case results", sections["PER_CASE"],
    ]) + "\n"
    return {"full": full, "sections": sections}


def fill_template(sections: dict, template: Path, out: Path) -> None:
    if not template.exists():
        return
    text = template.read_text(encoding="utf-8")
    text = re.sub(r"\{\{(\w+)\}\}", lambda mt: sections.get(mt.group(1), mt.group(0)), text)
    out.write_text(text, encoding="utf-8")
