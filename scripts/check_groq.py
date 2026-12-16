"""Checks the Groq key in .env and lists the chat models it can use (never prints the key)."""
from pathlib import Path

import httpx
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent.parent
key = (dotenv_values(ROOT / ".env").get("GROQ_API_KEY") or "").strip()
print(f".env found: {(ROOT / '.env').exists()} · key present: {bool(key)} · starts with gsk_: {key.startswith('gsk_')}")
r = httpx.get("https://api.groq.com/openai/v1/models", timeout=20, headers={"Authorization": f"Bearer {key}"})
print(f"GET /models: HTTP {r.status_code}")
if r.status_code == 200:
    rows = sorted(r.json().get("data", []), key=lambda m: m["id"])
    for m in rows:
        if any(x in m["id"] for x in ("whisper", "tts", "guard", "playai", "orpheus")):
            continue
        print(f"  {m['id']:<48} owner={m.get('owned_by', '')[:18]:<18} ctx={m.get('context_window', '')} active={m.get('active', '')}")
else:
    print(r.text[:300])
