"""Command line entry point.

    python -m leadflow.cli process instagram path/to/payload.json
    python -m leadflow.cli tick
    python -m leadflow.cli leads
    python -m leadflow.cli show <lead_id>
    python -m leadflow.cli errors
    python -m leadflow.cli replay
    python -m leadflow.cli dashboard [out.html]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .dashboard import render_dashboard
from .guardrails import mask_obj
from .pipeline import Pipeline


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="leadflow")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("process", help="process one webhook payload")
    p.add_argument("source", choices=["instagram", "website"])
    p.add_argument("payload", type=Path)
    sub.add_parser("tick", help="score leads whose clarification window expired")
    sub.add_parser("leads", help="list leads (masked)")
    s = sub.add_parser("show", help="show a lead with history and messages")
    s.add_argument("lead_id")
    sub.add_parser("errors", help="list the error queue")
    sub.add_parser("replay", help="re-process dead-lettered events")
    d = sub.add_parser("dashboard", help="write the HTML dashboard")
    d.add_argument("out", nargs="?", default="data/dashboard.html", type=Path)
    args = parser.parse_args(argv)

    pipeline = Pipeline()
    if args.cmd == "process":
        payload = json.loads(args.payload.read_text(encoding="utf-8"))
        print(json.dumps(pipeline.process(args.source, payload).model_dump(), indent=2))
    elif args.cmd == "tick":
        print(json.dumps([r.model_dump() for r in pipeline.tick()], indent=2))
    elif args.cmd == "leads":
        for lead in pipeline.repo.list_leads():
            m = mask_obj(lead)
            print(f"{m['id']}  {m['score'] or '-':5} {str(m['confidence'] or ''):5} {m['status']:15} {m['owner']:20} {m['email'] or m['instagram_handle'] or ''}")
    elif args.cmd == "show":
        lead = pipeline.repo.get_lead(args.lead_id)
        print(json.dumps({"lead": mask_obj(lead), "history": pipeline.repo.activities(args.lead_id),
                          "messages": mask_obj(pipeline.repo.messages(args.lead_id))}, indent=2, default=str))
    elif args.cmd == "errors":
        print(json.dumps(pipeline.repo.errors(), indent=2, default=str))
    elif args.cmd == "replay":
        print(json.dumps([r.model_dump() for r in pipeline.replay_dead_letters()], indent=2))
    elif args.cmd == "dashboard":
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(render_dashboard(pipeline.repo), encoding="utf-8")
        print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
