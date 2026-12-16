import hashlib
import hmac
import importlib
import json

from fastapi.testclient import TestClient

from tests.conftest import HOT_DM, WARM_WEB, ig_dm, web


def load_app(tmp_path, monkeypatch, **env):
    monkeypatch.setenv("LEADFLOW_DB", str(tmp_path / "leads.db"))
    monkeypatch.setenv("LEADFLOW_DEAD_LETTER", str(tmp_path / "dl.jsonl"))
    monkeypatch.setenv("LEADFLOW_RETRY_SLEEP", "0")
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    import leadflow.server as server
    return TestClient(importlib.reload(server).app)


def test_webhooks_leads_and_dashboard(tmp_path, monkeypatch):
    client = load_app(tmp_path, monkeypatch, META_VERIFY_TOKEN="tok")
    assert client.get("/webhooks/instagram", params={"hub.mode": "subscribe", "hub.verify_token": "tok",
                                                     "hub.challenge": "42"}).text == "42"
    assert client.get("/webhooks/instagram", params={"hub.mode": "subscribe", "hub.verify_token": "bad"}).status_code == 403

    hot = client.post("/webhooks/instagram", json=ig_dm("m1", "spice", HOT_DM)).json()
    warm = client.post("/webhooks/website", json=web("s1", **WARM_WEB)).json()
    assert hot["score"] == "Hot" and warm["score"] == "Warm"

    leads = client.get("/leads").json()
    assert len(leads) == 2 and all("suresh@example.com" != l["email"] for l in leads)
    detail = client.get(f"/leads/{warm['lead_id']}").json()
    assert detail["history"][0]["type"] == "created"
    assert "Lead pipeline" in client.get("/dashboard").text


def test_meta_signature_is_enforced_when_secret_set(tmp_path, monkeypatch):
    client = load_app(tmp_path, monkeypatch, META_APP_SECRET="s3cret")
    body = json.dumps(ig_dm("m9", "x", "hi")).encode()
    assert client.post("/webhooks/instagram", content=body).status_code == 401
    sig = "sha256=" + hmac.new(b"s3cret", body, hashlib.sha256).hexdigest()
    ok = client.post("/webhooks/instagram", content=body, headers={"x-hub-signature-256": sig})
    assert ok.status_code == 200
