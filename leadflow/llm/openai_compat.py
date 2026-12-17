"""Client for any OpenAI-compatible /chat/completions endpoint (Groq, OpenAI, Gemini, OpenRouter, Ollama)."""
from __future__ import annotations

import os
import threading
import time
from typing import Optional

import httpx

from ..config import MODEL_PRICES_PER_MTOK, PROVIDERS
from .base import LLMClient, LLMError, LLMResponse, LLMTimeout, RateLimited


class OpenAICompatClient(LLMClient):
    def __init__(
        self,
        provider: str,
        model: str,
        *,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        min_interval_s: float = 0.0,
        transport: Optional[httpx.BaseTransport] = None,
        temperature: float = 0.0,
    ):
        if provider not in PROVIDERS and base_url is None:
            raise ValueError(f"Unknown provider {provider!r}; known: {sorted(PROVIDERS)}")
        conf = PROVIDERS.get(provider, {})
        self.provider = provider
        self.model = model
        self.base_url = (base_url or conf["base_url"]).rstrip("/")
        key_env = conf.get("key_env", "")
        self.api_key = api_key if api_key is not None else os.getenv(key_env, "")
        if not self.api_key and provider != "ollama":
            raise LLMError(f"Missing API key: set {key_env} in your environment (.env)")
        self.temperature = temperature
        self.min_interval_s = min_interval_s
        self._last_call = 0.0
        self._lock = threading.Lock()
        self._http = httpx.Client(transport=transport) if transport else httpx.Client()

    def _throttle(self) -> None:
        if self.min_interval_s <= 0:
            return
        with self._lock:
            wait = self.min_interval_s - (time.monotonic() - self._last_call)
            if wait > 0:
                time.sleep(wait)
            self._last_call = time.monotonic()

    def complete(self, system: str, user: str, *, timeout: float) -> LLMResponse:
        self._throttle()
        body = {
            "model": self.model,
            "temperature": self.temperature,
            "max_tokens": 600,  # the JSON answer is ~150-250 tokens; a cap also keeps rate-limit budgets predictable
            "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }
        if "gpt-oss" in self.model:
            # Reasoning models spend completion tokens on hidden reasoning first: keep it short and leave room.
            body["reasoning_effort"] = "low"
            body["max_tokens"] = 2000
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        started = time.perf_counter()
        try:
            resp = self._http.post(f"{self.base_url}/chat/completions", json=body, headers=headers, timeout=timeout)
        except httpx.TimeoutException as exc:
            raise LLMTimeout(f"{self.name} timed out after {timeout}s") from exc
        except httpx.HTTPError as exc:
            raise LLMError(f"{self.name} transport error: {exc}") from exc
        latency_ms = (time.perf_counter() - started) * 1000

        if resp.status_code == 429:
            retry_after = resp.headers.get("retry-after")
            try:  # providers say which limit was hit (per minute or per day); keep it for the error queue and logs
                detail = str(resp.json().get("error", {}).get("message", ""))[:240]
            except ValueError:
                detail = ""
            raise RateLimited(f"{self.name} rate limited" + (f": {detail}" if detail else ""),
                              float(retry_after) if retry_after else None)
        if resp.status_code >= 500:
            raise LLMError(f"{self.name} server error {resp.status_code}")
        if resp.status_code >= 400:
            raise LLMError(f"{self.name} request rejected {resp.status_code}: {resp.text[:300]}")

        data = resp.json()
        try:
            text = data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError(f"{self.name} returned an unexpected body") from exc
        usage = data.get("usage") or {}
        p_tok = int(usage.get("prompt_tokens", 0))
        c_tok = int(usage.get("completion_tokens", 0))
        price_in, price_out = MODEL_PRICES_PER_MTOK.get(self.model, (0.0, 0.0))
        cost = (p_tok * price_in + c_tok * price_out) / 1_000_000
        return LLMResponse(text, self.model, p_tok, c_tok, latency_ms, cost)
