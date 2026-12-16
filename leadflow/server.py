"""Webhook server (FastAPI).

    POST /webhooks/instagram   Meta-style Instagram webhook (DMs, comments, lead forms)
    GET  /webhooks/instagram   Meta verification handshake (hub.challenge)
    POST /webhooks/website     website contact-form submissions
    POST /jobs/tick            run periodic work (clarification timeouts)
    GET  /leads, /leads/{id}   CRM views (PII masked)
    GET  /dashboard            simple HTML dashboard

Run: uvicorn leadflow.server:app --reload
"""
from __future__ import annotations

import hashlib
import hmac
import json

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse

from .config import get_settings
from .dashboard import render_dashboard
from .guardrails import mask_obj
from .pipeline import Pipeline

settings = get_settings()
pipeline = Pipeline(settings)
app = FastAPI(title="Lead automation agent", version="1.0")


def _verify_meta_signature(body: bytes, header: str | None) -> None:
    if not settings.meta_app_secret:
        return  # signature checking is enabled once META_APP_SECRET is set
    if not header or not header.startswith("sha256="):
        raise HTTPException(status_code=401, detail="missing signature")
    expected = hmac.new(settings.meta_app_secret.encode(), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, header.split("=", 1)[1]):
        raise HTTPException(status_code=401, detail="bad signature")


@app.get("/webhooks/instagram", response_class=PlainTextResponse)
def instagram_verify(request: Request) -> str:
    params = request.query_params
    if params.get("hub.mode") == "subscribe" and params.get("hub.verify_token") == settings.meta_verify_token:
        return params.get("hub.challenge", "")
    raise HTTPException(status_code=403, detail="verification failed")


@app.post("/webhooks/instagram")
async def instagram_webhook(request: Request) -> dict:
    body = await request.body()
    _verify_meta_signature(body, request.headers.get("x-hub-signature-256"))
    result = pipeline.process("instagram", json.loads(body))
    return result.model_dump()


@app.post("/webhooks/website")
async def website_webhook(request: Request) -> dict:
    result = pipeline.process("website", await request.json())
    return result.model_dump()


@app.post("/jobs/tick")
def tick() -> list[dict]:
    return [r.model_dump() for r in pipeline.tick()]


@app.get("/leads")
def leads() -> list[dict]:
    return [mask_obj(l) for l in pipeline.repo.list_leads()]


@app.get("/leads/{lead_id}")
def lead(lead_id: str) -> dict:
    row = pipeline.repo.get_lead(lead_id)
    if not row:
        raise HTTPException(status_code=404, detail="not found")
    return {
        "lead": mask_obj(row),
        "history": pipeline.repo.activities(lead_id),
        "messages": mask_obj(pipeline.repo.messages(lead_id)),
    }


@app.get("/dashboard", response_class=HTMLResponse)
def dashboard() -> str:
    return render_dashboard(pipeline.repo)
