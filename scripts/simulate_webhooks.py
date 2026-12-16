"""Webhook simulator: replays dataset payloads against a running server, like Meta or the website would.

    uvicorn leadflow.server:app --port 8000          # terminal 1
    python scripts/simulate_webhooks.py H2 W1 S2      # terminal 2 (scenario ids; default: all)
    python scripts/simulate_webhooks.py --tick        # run the clarification-timeout job

With META_APP_SECRET set, Instagram payloads are signed (X-Hub-Signature-256) exactly as Meta does.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from leadflow.config import get_settings  # noqa: E402  (loads .env)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("ids", nargs="*")
    ap.add_argument("--url", default=os.getenv("LEADFLOW_URL", "http://127.0.0.1:8000"))
    ap.add_argument("--tick", action="store_true")
    args = ap.parse_args()
    secret = get_settings().meta_app_secret

    with httpx.Client(base_url=args.url, timeout=60) as client:
        if args.tick:
            print(json.dumps(client.post("/jobs/tick").json(), indent=2))
            return
        scenarios = [json.loads(l) for l in (ROOT / "eval/dataset/leads.jsonl").read_text(encoding="utf-8").splitlines()]
        for sc in scenarios:
            if args.ids and sc["id"] not in args.ids:
                continue
            for ev in sc["events"]:
                if ev["type"] != "webhook":
                    continue
                body = json.dumps(ev["payload"]).encode()
                headers = {"content-type": "application/json"}
                if ev["source"] == "instagram" and secret:
                    headers["x-hub-signature-256"] = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
                res = client.post(f"/webhooks/{ev['source']}", content=body, headers=headers).json()
                print(f"{sc['id']:3} {ev['source']:9} -> {res.get('event_status'):15} {res.get('score') or '-':5} "
                      f"{res.get('route') or '-':18} {res.get('status') or '-':15} msgs={res.get('messages_sent')}")


if __name__ == "__main__":
    main()
