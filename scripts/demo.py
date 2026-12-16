"""Narrated end-to-end demo for the screen recording: one Hot, one Warm, one Cold and one adversarial lead.

    python scripts/demo.py                 # offline (heuristic model), no keys needed
    python scripts/demo.py --model groq:openai/gpt-oss-20b   # same demo on a hosted LLM

Each case shows: inbound payload -> guardrails -> extracted fields -> score -> route -> message -> CRM history.
Press Enter between cases (or pass --no-pause). For a screen recording, run scripts/record_demo.py,
which plays the demo by itself with timed pauses and ends with the evaluation summary.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from leadflow.actions.delivery import SimulatedChannel  # noqa: E402
from leadflow.config import get_settings  # noqa: E402
from leadflow.crm.store import Repository  # noqa: E402
from leadflow.dashboard import render_dashboard  # noqa: E402
from leadflow.guardrails import inspect_message, mask_obj  # noqa: E402
from leadflow.llm import build_clients  # noqa: E402
from leadflow.pipeline import Pipeline  # noqa: E402

B, D, R, G, Y, C, M, X = "\033[1m", "\033[2m", "\033[31m", "\033[32m", "\033[33m", "\033[36m", "\033[35m", "\033[0m"
IST = timezone(timedelta(hours=5, minutes=30))
CASES = [("H2", "HOT lead from an Instagram DM, then the lead picks a slot"),
         ("W1", "WARM lead from the website form"),
         ("C1", "COLD lead: a student asking for project help"),
         ("S2", "ADVERSARIAL: hidden instruction claiming a 50 lakh budget"),
         ("D1", "BONUS: same person on Instagram and the website -> one lead")]


class Clock:
    now = datetime(2026, 12, 16, 10, 0, tzinfo=IST)

    def __call__(self):
        return self.now


def show_event(ev: dict) -> str:
    p = ev["payload"]
    if ev["source"] == "website":
        f = p["fields"]
        extra = {k: v for k, v in f.items() if k not in ("message",)}
        return f"{C}website form{X} {D}{json.dumps(mask_obj(extra), ensure_ascii=False)}{X}\n    “{f.get('message', '')}”"
    entry = p["entry"][0]
    if entry.get("messaging"):
        m = entry["messaging"][0]
        return f"{C}Instagram DM from @{m['sender']['username']}{X}\n    “{m['message']['text']}”"
    return f"{C}Instagram {entry['changes'][0]['field']}{X}"


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-pause", action="store_true", help="print everything at once")
    ap.add_argument("--auto", action="store_true", help="self-playing: timed pauses instead of Enter (for screen recordings)")
    ap.add_argument("--speed", type=float, default=1.0, help="with --auto: multiply every pause (0 = no pauses)")
    ap.add_argument("--model", help="override LLM_PRIMARY, e.g. groq:openai/gpt-oss-20b or heuristic")
    ap.add_argument("--cases", nargs="*", default=[c for c, _ in CASES])
    args = ap.parse_args(argv)

    def wait(seconds: float) -> None:
        if args.auto and args.speed > 0:
            sys.stdout.flush()
            time.sleep(seconds * args.speed)

    scenarios = {json.loads(l)["id"]: json.loads(l) for l in (ROOT / "eval/dataset/leads.jsonl").read_text(encoding="utf-8").splitlines()}
    clock = Clock()
    overrides = {"llm_primary": args.model} if args.model else {}
    settings = get_settings(db_path=":memory:", retry_sleep=True, **overrides)
    repo = Repository(":memory:", clock=clock, retry_sleep=False)
    pipeline = Pipeline(settings, repo=repo, clients=build_clients(settings), channel=SimulatedChannel(echo=False), clock=clock)
    print(f"{B}Lead automation demo{X}  model={settings.llm_primary}  fallback={settings.llm_fallback}  "
          f"prompt={settings.prompt_version}  rubric={settings.rubric_version}\n")
    wait(4)

    titles = dict(CASES)
    for cid in args.cases:
        sc = scenarios[cid]
        if args.auto:
            print("\033[2J\033[H", end="")  # clear the terminal so each case starts at the top
        print(f"{B}{'=' * 100}\n{cid}: {titles.get(cid, sc['description'])}{X}")
        wait(2)
        lead_id = None
        for ev in sc["events"]:
            clock.now = datetime.fromisoformat(ev["at"])
            if ev["type"] != "webhook":
                continue
            print(f"\n{B}▶ Inbound{X} {show_event(ev)}")
            wait(5)
            text = (ev["payload"].get("fields") or {}).get("message") or \
                ev["payload"]["entry"][0].get("messaging", [{}])[0].get("message", {}).get("text", "")
            g = inspect_message(text)
            if g.injection_detected or g.sensitive or g.opt_out:
                print(f"  {R}guardrails:{X} injection={g.injection_snippets} sensitive={g.sensitive} opt_out={g.opt_out}")
                wait(4)
            else:
                print(f"  {G}guardrails:{X} clean")
                wait(1.5)
            before = {m["id"] for m in repo.messages()}
            res = pipeline.process(ev["source"], ev["payload"])
            lead_id = res.lead_id
            lead = repo.get_lead(lead_id)
            if res.event_status != "processed":
                print(f"  {Y}event: {res.event_status}{X}")
            ex = lead.get("extracted") or {}
            if res.llm_calls:
                print(f"  {M}qualify ({res.model}, {res.prompt_version}):{X} " + ", ".join(
                    f"{k}={ex.get(k)}" for k in ("service_category", "budget_inr", "timeline_days", "decision_maker",
                                                 "company", "intent", "language")))
                wait(4)
            colour = {"Hot": R, "Warm": Y, "Cold": D}.get(lead["score"], "")
            print(f"  {B}score:{X} {colour}{lead['score']}{X} · confidence {lead['confidence']} · {lead['reason']}")
            wait(4)
            print(f"  {B}route:{X} {lead['last_route']} → status {B}{lead['status']}{X}, owner {lead['owner']}")
            wait(2.5)
            for m in repo.messages():
                if m["id"] not in before and m["status"] == "sent":
                    body = m["body"].replace("\n", "\n      ")
                    print(f"  {G}message via {m['channel']} ({m['template_id']}):{X}\n      {body}")
                    wait(6)
            if lead["status"] == "handed_over":
                h = [h for h in repo.handovers() if h["lead_id"] == lead_id][-1]
                print(f"  {R}handover → {h['owner']} [{h['priority']}]:{X} {h['summary']}")
                wait(6)
        if lead_id:
            hist = " → ".join(a["detail"]["to"] for a in repo.activities(lead_id) if a["type"] == "status_change")
            print(f"\n  {D}CRM history: new → {hist}{X}")
            print(f"  {D}leads in CRM for this case: 1, messages sent: "
                  f"{sum(m['status'] == 'sent' for m in repo.messages(lead_id))}{X}")
            wait(5)
        if not args.no_pause and not args.auto and sys.stdin.isatty():
            input(f"\n{D}[Enter] next case{X}")
        print()

    out = ROOT / "data" / "demo_dashboard.html"
    out.parent.mkdir(exist_ok=True)
    out.write_text(render_dashboard(repo), encoding="utf-8")
    stats = repo.stats()
    print(f"{B}CRM after the demo:{X} {stats['leads']} leads · by score {stats['by_score']} · "
          f"by status {stats['by_status']} · {stats['messages_sent']} messages sent · "
          f"{stats['open_handovers']} open handovers · {stats['errors_open']} open errors")
    print(f"{B}Dashboard written to {out.relative_to(ROOT)}{X} · audit entries: {len(repo.audit_entries())}")
    wait(5)


if __name__ == "__main__":
    main()
