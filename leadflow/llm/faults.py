"""Fault injection wrapper used by the evaluation harness and tests.

Wraps any LLMClient and, with configurable probabilities, simulates the
failures the workflow has to survive: timeouts, prose around the JSON,
code fences, truncated JSON and schema violations.
"""
from __future__ import annotations

import json
import random

from .base import LLMClient, LLMResponse, LLMTimeout


class FaultInjectingClient(LLMClient):
    def __init__(
        self,
        inner: LLMClient,
        *,
        timeout_rate: float = 0.0,
        malformed_rate: float = 0.0,
        schema_violation_rate: float = 0.0,
        seed: int = 7,
    ):
        self.inner = inner
        self.provider = inner.provider
        self.model = inner.model
        self.timeout_rate = timeout_rate
        self.malformed_rate = malformed_rate
        self.schema_violation_rate = schema_violation_rate
        self.rng = random.Random(seed)
        self.injected: dict[str, int] = {"timeout": 0, "malformed": 0, "schema_violation": 0}

    def complete(self, system: str, user: str, *, timeout: float) -> LLMResponse:
        roll = self.rng.random()
        if roll < self.timeout_rate:
            self.injected["timeout"] += 1
            raise LLMTimeout(f"[injected] {self.name} timed out")
        resp = self.inner.complete(system, user, timeout=timeout)
        roll = self.rng.random()
        if roll < self.malformed_rate:
            self.injected["malformed"] += 1
            style = self.rng.choice(["prose", "fence", "truncate", "trailing_comma"])
            if style == "prose":
                resp.text = "Sure! Here is the extracted lead:\n" + resp.text + "\nLet me know if you need more."
            elif style == "fence":
                resp.text = "```json\n" + resp.text + "\n```"
            elif style == "truncate":
                resp.text = resp.text[: max(10, len(resp.text) // 2)]
            else:
                resp.text = resp.text.rstrip().rstrip("}") + ",}"
        elif roll < self.malformed_rate + self.schema_violation_rate:
            self.injected["schema_violation"] += 1
            try:
                data = json.loads(resp.text)
                data["decision_maker"] = "maybe"  # not an allowed enum value
                data["timeline_days"] = -5        # violates validator
                resp.text = json.dumps(data)
            except json.JSONDecodeError:
                pass
        return resp
