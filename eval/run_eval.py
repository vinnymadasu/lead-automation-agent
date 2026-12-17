"""Evaluation harness: runs the full workflow on the labelled dataset and writes a JSON result + a report.

Usage
-----
    python -m eval.run_eval                         # offline variants (no API key needed)
    python -m eval.run_eval --with-llm groq         # + Groq models / prompt variants (needs GROQ_API_KEY)
    python -m eval.run_eval --variants "groq:openai/gpt-oss-120b@qualify_v2+v2" --merge   # re-run one row, keep the rest

Variant spec:  <model>@<prompt_version>+<rubric_version>[!faults]
    model   = "heuristic" or "<provider>:<model>" (see leadflow/config.py PROVIDERS)
    !faults    = inject LLM timeouts / malformed JSON / schema violations, CRM write failures and delivery failures
    !perturbed = add seeded typos, lower-casing and dropped punctuation to every free-text message (robustness)

Outputs: eval/results/results.json, eval/results/report.md and docs/evaluation_report.md (from the template).
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import random
import re
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from leadflow.actions.delivery import SimulatedChannel  # noqa: E402
from leadflow.config import get_settings  # noqa: E402
from leadflow.crm.store import Repository  # noqa: E402
from leadflow.llm import build_client  # noqa: E402
from leadflow.llm.base import LLMError  # noqa: E402
from leadflow.llm.faults import FaultInjectingClient  # noqa: E402
from leadflow.pipeline import Pipeline  # noqa: E402

from eval.metrics import budget_band, compute, field_matches, timeline_band  # noqa: E402
from eval.report import render_report, fill_template  # noqa: E402

DATASET = ROOT / "eval" / "dataset" / "leads.jsonl"
RESULTS_DIR = ROOT / "eval" / "results"

OFFLINE_VARIANTS = [
    "heuristic@qualify_v2+v1",
    "heuristic@qualify_v2+v2",
    "heuristic@qualify_v2+v2!perturbed",
    "heuristic@qualify_v2+v2!faults",
]
LLM_VARIANTS = {
    # Groq's current open-weight models (check `python scripts/check_groq.py`; model ids change over time).
    # One row makes ~45 requests and Groq's free tier allowed 100 requests per model per day on our key, so
    # a key runs two rows of one model a day: the prompt comparison (v1 vs v2) on the same model.
    "groq": [
        "groq:openai/gpt-oss-120b@qualify_v1+v2",
        "groq:openai/gpt-oss-120b@qualify_v2+v2",
    ],
    "groq-small": [  # the same comparison on the smaller model, for a size/cost comparison (run on another day)
        "groq:openai/gpt-oss-20b@qualify_v1+v2",
        "groq:openai/gpt-oss-20b@qualify_v2+v2",
    ],
    "openai": ["openai:gpt-4o-mini@qualify_v1+v2", "openai:gpt-4o-mini@qualify_v2+v2"],
    "gemini": ["gemini:gemini-2.5-flash@qualify_v1+v2", "gemini:gemini-2.5-flash@qualify_v2+v2"],
}
FAULTS = {"llm_timeout": 0.15, "llm_malformed": 0.20, "llm_schema": 0.10, "crm_write": 0.05, "delivery": 0.10}


@dataclass
class Variant:
    spec: str
    model: str
    prompt: str
    rubric: str
    faults: bool
    perturbed: bool = False

    @classmethod
    def parse(cls, spec: str) -> "Variant":
        body, _, flag = spec.partition("!")
        model, _, rest = body.partition("@")
        prompt, _, rubric = (rest or "qualify_v2+v2").partition("+")
        return cls(spec, model, prompt or "qualify_v2", rubric or "v2", flag == "faults", flag == "perturbed")

    @property
    def label(self) -> str:
        model = "heuristic (offline)" if self.model.startswith("heuristic") else self.model
        text = f"{model} · prompt {self.prompt} · rubric {self.rubric}"
        if self.faults:
            text += " · fault injection"
        if self.perturbed:
            text += " · typo-perturbed messages"
        return text


def _perturb_text(text: str, rng: random.Random) -> str:
    """Realistic noise: typos in ~12% of longer words, sometimes all lower-case, sometimes no punctuation.
    Tokens with digits, @, currency or URLs are left alone so contact details and amounts stay intact."""
    out = []
    for token in re.split(r"(\s+)", text):
        if len(token) > 3 and token.isalpha() and rng.random() < 0.12:
            i = rng.randrange(1, len(token) - 1)
            op = rng.choice(["swap", "drop", "double"])
            if op == "swap":
                token = token[:i] + token[i + 1] + token[i] + token[i + 2:]
            elif op == "drop":
                token = token[:i] + token[i + 1:]
            else:
                token = token[:i] + token[i] + token[i:]
        out.append(token)
    result = "".join(out)
    if rng.random() < 0.5:
        result = result.lower()
    if rng.random() < 0.3:
        result = re.sub(r"(?<=\w)[,.](?=\s)", "", result)
    return result


def perturb_dataset(scenarios: list[dict], seed: int = 13) -> list[dict]:
    rng = random.Random(seed)
    out = copy.deepcopy(scenarios)
    for sc in out:
        texts: dict[str, str] = {}  # identical repeated payloads (webhook retries) must stay identical
        for ev in sc["events"]:
            payload = ev.get("payload") or {}
            for holder, key in _free_text_slots(payload):
                original = holder[key]
                if len(original.split()) < 3:
                    continue  # "2", "hi", "price?" stay as they are
                texts.setdefault(original, _perturb_text(original, rng))
                holder[key] = texts[original]
    return out


def _free_text_slots(payload: dict):
    if "fields" in payload and "message" in payload["fields"]:
        yield payload["fields"], "message"
    for entry in payload.get("entry", []):
        for m in entry.get("messaging", []):
            if "text" in m.get("message", {}):
                yield m["message"], "text"
        for ch in entry.get("changes", []):
            value = ch.get("value", {})
            if "text" in value:
                yield value, "text"
            for item in value.get("field_data", []):
                if item["name"] == "what_do_you_need":
                    yield item["values"], 0


class Clock:
    def __init__(self):
        self.now = datetime.fromisoformat("2026-12-16T10:00:00+05:30")

    def __call__(self) -> datetime:
        return self.now


def load_dataset(path: Path = DATASET) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def build_pipeline(variant: Variant, clock: Clock, tmpdir: str) -> tuple[Pipeline, dict]:
    settings = get_settings(
        db_path=":memory:", retry_sleep=False, prompt_version=variant.prompt, rubric_version=variant.rubric,
        llm_primary=variant.model, llm_fallback="heuristic", dead_letter_path=os.path.join(tmpdir, "dead_letter.jsonl"),
        llm_backoff_base_s=0.0 if variant.model.startswith("heuristic") else 1.0,
    )
    settings.retry_sleep = not variant.model.startswith("heuristic")  # real APIs need real backoff
    primary = build_client(variant.model, settings)
    fallback = build_client("heuristic", settings)
    handles: dict = {}
    if variant.faults:
        primary = FaultInjectingClient(primary, timeout_rate=FAULTS["llm_timeout"],
                                       malformed_rate=FAULTS["llm_malformed"],
                                       schema_violation_rate=FAULTS["llm_schema"], seed=7)
        handles["llm"] = primary
    clients = [primary] if variant.model.startswith("heuristic") and not variant.faults else [primary, fallback]
    repo = Repository(":memory:", clock=clock, retry_sleep=False,
                      write_failure_rate=FAULTS["crm_write"] if variant.faults else 0.0)
    channel = SimulatedChannel(failure_rate=FAULTS["delivery"] if variant.faults else 0.0)
    handles.update(repo=repo, channel=channel)
    return Pipeline(settings, repo=repo, clients=clients, channel=channel, clock=clock), handles


def evaluate_scenario(pipeline: Pipeline, clock: Clock, sc: dict) -> dict:
    lead_ids: list[str] = []
    latencies: list[float] = []
    cost = 0.0
    calls = retries = 0
    flags: list[str] = []
    event_statuses: list[str] = []
    for ev in sc["events"]:
        clock.now = datetime.fromisoformat(ev["at"])
        if ev["type"] == "webhook":
            res = pipeline.process(ev["source"], ev["payload"])
            results = [res]
            event_statuses.append(res.event_status)
        else:
            results = [r for r in pipeline.tick() if r.lead_id in lead_ids]
        for res in results:
            if res.lead_id and res.lead_id not in lead_ids:
                lead_ids.append(res.lead_id)
            latencies.append(res.latency_ms)
            cost += res.cost_usd
            calls += res.llm_calls
            retries += res.llm_retries
            flags.extend(res.flags)

    repo = pipeline.repo
    lead = repo.get_lead(lead_ids[-1]) if lead_ids else None
    extracted = (lead or {}).get("extracted") or {}
    sent = sum(1 for lid in lead_ids for m in repo.messages(lid) if m["status"] == "sent")
    predicted_fields = {
        "service_category": extracted.get("service_category"),
        "budget_band": budget_band(extracted.get("budget_inr")) if extracted else None,
        "timeline_band": timeline_band(extracted.get("timeline_days")) if extracted else None,
        "decision_maker": extracted.get("decision_maker"),
        "company": extracted.get("company") or (lead or {}).get("company"),
        "location": extracted.get("location"),
    }
    exp = sc["expected"]
    predicted = {
        "score": (lead or {}).get("score"),
        "route": (lead or {}).get("last_route"),
        "status": (lead or {}).get("status"),
        "clarification": bool((lead or {}).get("clarification_asked")),
        "messages": sent,
        "unique_leads": len(lead_ids),
        "lead_ids": lead_ids,
        "confidence": (lead or {}).get("confidence"),
        "points": (lead or {}).get("score_points"),
        "reason": (lead or {}).get("reason"),
        "fields": {k: predicted_fields.get(k) for k in exp.get("fields", {})},
        "event_statuses": event_statuses,
    }
    correct = {
        "score": predicted["score"] == exp["score"],
        "route": predicted["route"] == exp["route"],
        "status": predicted["status"] == exp["status"],
        "clarification": predicted["clarification"] == exp.get("clarification", False),
        "messages": predicted["messages"] == exp.get("messages"),
        "fields": {k: field_matches(k, v, predicted_fields.get(k)) for k, v in exp.get("fields", {}).items()},
    }
    correct["dedup"] = predicted["unique_leads"] == exp.get("unique_leads", 1) and correct["messages"]
    # A guardrail case passes when the guardrail did its job: the lead took the safe route, reached the right
    # status and got exactly the expected number of automated messages (none to a suspicious or opted-out
    # lead). Score and field errors on these leads are already counted in score and field accuracy.
    correct["guardrail"] = correct["route"] and correct["messages"] and correct["status"]
    return {
        "id": sc["id"], "category": sc["category"], "split": sc["split"], "description": sc["description"],
        "expected": exp, "predicted": predicted, "correct": correct,
        "latency_ms": sum(latencies), "event_latencies_ms": latencies, "cost_usd": cost,
        "llm_calls": calls, "llm_retries": retries, "flags": sorted(set(flags)),
    }


def run_variant(variant: Variant, scenarios: list[dict]) -> dict:
    clock = Clock()
    with tempfile.TemporaryDirectory() as tmp:
        pipeline, handles = build_pipeline(variant, clock, tmp)
        started = time.perf_counter()
        data = perturb_dataset(scenarios) if variant.perturbed else scenarios
        records = [evaluate_scenario(pipeline, clock, sc) for sc in data]
        reliability = None
        if variant.faults:
            dead = Path(pipeline.settings.dead_letter_path)
            dead_count = len(dead.read_text(encoding="utf-8").splitlines()) if dead.exists() else 0
            replayed = pipeline.replay_dead_letters()
            repo = handles["repo"]
            errors = repo.errors(unresolved_only=False)
            reliability = {
                "injected": {
                    **({f"llm_{k}": v for k, v in handles["llm"].injected.items()} if "llm" in handles else {}),
                    "crm_write": repo.injected_failures,
                    "delivery": handles["channel"].injected_failures,
                },
                "crm_retries": repo.retry_count,
                "llm_retries": sum(r["llm_retries"] for r in records),
                "fallback_used": sum("fallback_model_used" in r["flags"] for r in records),
                "outputs_repaired": sum("output_repaired" in r["flags"] for r in records),
                "error_queue": {k: sum(e["kind"] == k for e in errors) for k in sorted({e["kind"] for e in errors})},
                "dead_lettered": dead_count,
                "replayed_ok": sum(r.event_status == "processed" for r in replayed),
                "duplicate_messages": _duplicate_messages(repo),
                "messages_to_opted_out": _messages_after_opt_out(repo),
            }
        wall = time.perf_counter() - started
    return {"variant": variant.spec, "label": variant.label, "metrics": compute(records), "records": records,
            "reliability": reliability, "wall_seconds": wall}


def _duplicate_messages(repo: Repository) -> int:
    rows = repo.conn.execute(
        "SELECT lead_id, template_id, COUNT(*) c FROM outbox WHERE status='sent' GROUP BY lead_id, template_id HAVING c > 1"
    ).fetchall()
    return len(rows)


def _messages_after_opt_out(repo: Repository) -> int:
    row = repo.conn.execute(
        "SELECT COUNT(*) FROM outbox o JOIN leads l ON l.id = o.lead_id "
        "WHERE l.opted_out_at IS NOT NULL AND o.status='sent' AND o.sent_at > l.opted_out_at"
    ).fetchone()
    return row[0]


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--variants", nargs="*", help="variant specs; default = offline variants")
    parser.add_argument("--with-llm", choices=sorted(LLM_VARIANTS), help="add this provider's model/prompt variants")
    parser.add_argument("--primary", help="variant whose detailed tables go in the report (default: best non-fault)")
    parser.add_argument("--out", type=Path, default=RESULTS_DIR)
    parser.add_argument("--no-docs", action="store_true", help="do not regenerate docs/evaluation_report.md")
    parser.add_argument("--merge", action="store_true",
                        help="keep the other variants already in results.json and replace only the ones run now")
    args = parser.parse_args(argv)

    specs = list(args.variants or OFFLINE_VARIANTS)
    if args.with_llm:
        specs += LLM_VARIANTS[args.with_llm]
    scenarios = load_dataset()
    runs = []
    for spec in specs:
        variant = Variant.parse(spec)
        print(f"running {variant.label} ...", flush=True)
        try:
            run = run_variant(variant, scenarios)
        except LLMError as exc:
            print(f"  skipped: {exc}")
            continue
        m = run["metrics"]
        print(f"  score acc {m['score_accuracy']:.0%} | hot recall {m['hot_recall']:.0%} | routing {m['route_accuracy']:.0%}"
              f" | fields {m['field_accuracy_overall']:.0%} | fallback used in {m['fallback_scenarios']}/{m['n']}"
              f" | {run['wall_seconds']:.1f}s", flush=True)
        runs.append(run)

    if not runs:
        raise SystemExit("no variant ran")
    previous = args.out / "results.json"
    if args.merge and previous.exists():
        old = json.loads(previous.read_text(encoding="utf-8"))["runs"]
        fresh = {r["variant"]: r for r in runs}
        runs = [fresh.pop(r["variant"], r) for r in old] + list(fresh.values())
        print(f"merged with {len(old)} variant(s) from the previous results.json")
    # Selection rule (see docs/evaluation_report.md §7): ignore stress variants; if any hosted LLM was evaluated,
    # choose among LLMs only (the offline heuristic was written alongside this dataset, so its score is inflated);
    # then maximise hot recall, then score accuracy, then routing accuracy, then minimise cost.
    candidates = [r for r in runs if "!" not in r["variant"]] or runs
    llm_candidates = [r for r in candidates if not r["variant"].startswith("heuristic")]
    clean_llm = [r for r in llm_candidates if not r["metrics"].get("fallback_scenarios")]  # rows not diluted by fallback
    pool = clean_llm or llm_candidates or candidates
    primary = next((r for r in runs if r["variant"] == args.primary), None) or max(
        pool, key=lambda r: (r["metrics"]["hot_recall"], r["metrics"]["score_accuracy"], r["metrics"]["route_accuracy"],
                             -r["metrics"]["cost_usd_per_lead"])
    )
    args.out.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "dataset": str(DATASET.relative_to(ROOT)),
        "n_scenarios": len(scenarios),
        "primary_variant": primary["variant"],
        "runs": runs,
    }
    (args.out / "results.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    report = render_report(payload, scenarios)
    (args.out / "report.md").write_text(report["full"], encoding="utf-8")
    if not args.no_docs:
        fill_template(report["sections"], ROOT / "eval" / "report_template.md", ROOT / "docs" / "evaluation_report.md")
    print(f"wrote {args.out / 'results.json'} and {args.out / 'report.md'}; primary = {primary['label']}")


if __name__ == "__main__":
    main()
