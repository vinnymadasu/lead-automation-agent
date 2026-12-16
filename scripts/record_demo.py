"""Self-playing demo for a screen recording: run it with one click (VS Code ▷ "Run Python File").

It needs no keyboard input: the demo advances on timed pauses, then prints the evaluation summary
from eval/results/results.json. Start your screen recorder, run this file, stop the recorder at the end.

Edit MODEL / SPEED below if needed:
    MODEL = "groq:openai/gpt-oss-20b"     # hosted LLM (needs GROQ_API_KEY in .env)
    MODEL = "heuristic"                   # offline, deterministic, no key
    SPEED = 1.0                           # 0 = no pauses (quick preview), 1.5 = slower
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

MODEL = "groq:openai/gpt-oss-20b"
SPEED = 1.0

B, D, G, Y, R, C, X = "\033[1m", "\033[2m", "\033[32m", "\033[33m", "\033[31m", "\033[36m", "\033[0m"


def pause(seconds: float) -> None:
    if SPEED > 0:
        sys.stdout.flush()
        time.sleep(seconds * SPEED)


def intro() -> None:
    print("\033[2J\033[H", end="")
    print(f"{B}Agentic lead automation: Capture → Qualify → Store → Score → Act{X}")
    print(f"{D}AI Engineer (AI Workflows) take-home · live run of scripts/demo.py on the real pipeline{X}\n")
    print("  Cases:  1 HOT (Instagram DM → meeting booked)   2 WARM (website form → follow-up)")
    print("          3 COLD (student → parked)               4 ADVERSARIAL (hidden instruction → human)")
    print("          5 DUPLICATE (Instagram + website → one lead)\n")
    print(f"{D}  The LLM only extracts facts. Scoring, routing, status flow and every message are code.{X}\n")
    pause(9)


def pct(x) -> str:
    return "n/a" if x is None else f"{x * 100:.0f}%"


def evaluation_summary() -> None:
    path = ROOT / "eval" / "results" / "results.json"
    if not path.exists():
        return
    data = json.loads(path.read_text(encoding="utf-8"))
    print("\033[2J\033[H", end="")
    print(f"{B}Evaluation harness{X}  python -m eval.run_eval  ·  {data['n_scenarios']} labelled scenarios "
          f"(hot, warm, cold, ambiguous, duplicates, adversarial, noisy) through the real pipeline\n")
    pause(3)
    header = f"  {'variant':<72} {'score':>6} {'hot rec':>8} {'hot prec':>9} {'routing':>8} {'fields':>7} {'fallback':>9}"
    print(B + header + X)
    for run in data["runs"]:
        m = run["metrics"]
        mark = f"{G}*{X}" if run["variant"] == data["primary_variant"] else " "
        print(f" {mark}{run['label'][:72]:<72} {pct(m['score_accuracy']):>6} {pct(m['hot_recall']):>8} "
              f"{pct(m['hot_precision']):>9} {pct(m['route_accuracy']):>8} {pct(m['field_accuracy_overall']):>7} "
              f"{str(m.get('fallback_scenarios', 0)) + '/' + str(m['n']):>9}")
        pause(1.2)
    primary = next(r for r in data["runs"] if r["variant"] == data["primary_variant"])
    cm = primary["metrics"]["confusion"]
    print(f"\n  {B}Confusion matrix{X} ({primary['label']}; rows = label)")
    print(f"  {'':>8} {'Hot':>6} {'Warm':>6} {'Cold':>6}")
    for e in ("Hot", "Warm", "Cold"):
        print(f"  {e:>8} {cm[e]['Hot']:>6} {cm[e]['Warm']:>6} {cm[e]['Cold']:>6}")
    pause(6)
    faults = next((r for r in data["runs"] if r["variant"].endswith("!faults")), None)
    if faults and faults.get("reliability"):
        rel, inj = faults["reliability"], faults["reliability"]["injected"]
        print(f"\n  {B}Fault injection{X}: {inj.get('llm_timeout', 0)} LLM timeouts, {inj.get('llm_malformed', 0)} malformed JSON, "
              f"{inj.get('llm_schema_violation', 0)} schema violations, {inj.get('crm_write', 0)} CRM write failures, "
              f"{inj.get('delivery', 0)} delivery failures")
        print(f"  → {G}{rel['duplicate_messages']} duplicate messages, {rel['messages_to_opted_out']} messages after opt-out, "
              f"hot recall {pct(faults['metrics']['hot_recall'])}{X}")
        pause(7)
    print(f"\n  {D}Full report with confusion matrices, per-class precision/recall, model and prompt comparison and "
          f"failure analysis: docs/evaluation_report.md{X}")
    pause(8)


def main() -> None:
    import demo  # scripts/demo.py

    intro()
    demo.main(["--auto", "--speed", str(SPEED), "--model", MODEL])
    evaluation_summary()
    print(f"\n{B}End of demo.{X}")


if __name__ == "__main__":
    main()
