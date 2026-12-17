"""Show the raw replies a hosted model gives to each prompt version for a few dataset leads.

A debugging aid for the prompt comparison: it prints exactly what came back, how it parsed, and which
schema fields the reply actually contained. Output goes to data/probe_llm_<model>.txt (git-ignored).

    python scripts/probe_llm.py groq:openai/gpt-oss-20b H1 W1 C1
"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from leadflow.capture import compose_lead_text, normalize  # noqa: E402
from leadflow.config import Settings  # noqa: E402
from leadflow.llm import build_client  # noqa: E402
from leadflow.prompts import render  # noqa: E402
from leadflow.schemas import Qualification  # noqa: E402


def lead_text(event: dict) -> str:
    """Exactly what the pipeline sends the model for a first message (contacts redacted)."""
    lead = normalize(event["source"], event["payload"])
    return compose_lead_text(channel=lead.channel, form_fields=lead.form_fields, has_email=bool(lead.email),
                             has_phone=bool(lead.phone), messages=[lead.message])


def main(argv: list[str]) -> None:
    spec = argv[0] if argv else "groq:openai/gpt-oss-20b"
    ids = argv[1:] or ["H1", "W1", "C1"]
    settings = Settings()
    client = build_client(spec, settings)
    rows = {}
    for line in (ROOT / "eval" / "dataset" / "leads.jsonl").read_text(encoding="utf-8").splitlines():
        rec = json.loads(line)
        rows[rec["id"]] = rec
    out = [f"model: {spec}", ""]
    known = set(Qualification.model_fields)
    for sid in ids:
        text = lead_text(rows[sid]["events"][0])
        for prompt in ("qualify_v1", "qualify_v2"):
            system, user = render(prompt, lead_text=text, today=date.today().isoformat(),
                                  business_name=settings.business_name, usd_to_inr=settings.usd_to_inr)
            try:
                resp = client.complete(system, user, timeout=60)
                raw = resp.text or ""
            except Exception as exc:  # noqa: BLE001 - a probe reports everything
                raw = f"<error: {exc}> retry_after={getattr(exc, 'retry_after', None)}"
            try:
                data = json.loads(raw)
                keys = sorted(data) if isinstance(data, dict) else type(data).__name__
                matched = sorted(known & set(data)) if isinstance(data, dict) else []
            except ValueError:
                keys, matched = "not JSON", []
            out += [f"=== {sid} · {prompt}", f"top-level keys: {keys}", f"schema fields present: {matched}",
                    raw[:1500], ""]
            print(f"{sid} {prompt}: {len(matched)} schema fields present", flush=True)
    path = ROOT / "data" / f"probe_llm_{spec.split('/')[-1].replace(':', '_')}.txt"
    path.parent.mkdir(exist_ok=True)
    path.write_text("\n".join(out), encoding="utf-8")
    print(f"wrote {path}")


if __name__ == "__main__":
    main(sys.argv[1:])
