"""Schema-validated generation with retry, repair and model fallback.

Order of defences for one call:
1. Ask the model for JSON only (response_format=json_object where supported).
2. Validate with Pydantic.
3. If parsing fails, repair locally (strip fences/prose, fix trailing commas,
   single quotes, Python literals) and validate again.
4. If it still fails, re-ask the same model with the validation errors
   (a "repair prompt"), up to `max_attempts` per model.
5. Timeouts, 5xx and 429 are retried with exponential backoff (honouring Retry-After). A 429 whose
   Retry-After is longer than `max_rate_limit_wait_s` (a used-up daily quota) skips to the next model.
6. When the primary model is exhausted, the fallback model is tried.
7. If everything fails, StructuredOutputError is raised; the pipeline then
   puts the lead in the error queue and hands it to a human.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Optional, Sequence, Type, TypeVar

from pydantic import BaseModel, ValidationError

from .base import LLMClient, LLMError, LLMTimeout, RateLimited

T = TypeVar("T", bound=BaseModel)


class StructuredOutputError(Exception):
    def __init__(self, message: str, attempts: list[dict]):
        super().__init__(message)
        self.attempts = attempts


@dataclass
class StructuredResult:
    value: BaseModel
    model: str
    raw_text: str
    attempts: list[dict] = field(default_factory=list)
    repaired: bool = False
    fallback_used: bool = False
    latency_ms: float = 0.0
    cost_usd: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def retries(self) -> int:
        return max(len(self.attempts) - 1, 0)


_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.S | re.I)
_TRAILING_COMMA_RE = re.compile(r",\s*([}\]])")


def _extract_json_object(text: str) -> Optional[str]:
    """Return the first balanced {...} block in text, if any."""
    start = text.find("{")
    if start < 0:
        return None
    depth, in_str, escaped = 0, False, False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : i + 1]
    return None


def repair_json(text: str) -> Optional[str]:
    """Best-effort local repair of common LLM JSON mistakes. Returns None if hopeless."""
    if not text:
        return None
    candidate = text.strip()
    fence = _FENCE_RE.search(candidate)
    if fence:
        candidate = fence.group(1).strip()
    block = _extract_json_object(candidate)
    if block is None:
        return None
    block = _TRAILING_COMMA_RE.sub(r"\1", block)
    block = re.sub(r"\bNone\b", "null", block)
    block = re.sub(r"\bTrue\b", "true", block)
    block = re.sub(r"\bFalse\b", "false", block)
    try:
        json.loads(block)
        return block
    except json.JSONDecodeError:
        pass
    # Single-quoted keys/strings -> double quotes (only if no double quotes present).
    if '"' not in block:
        swapped = block.replace("'", '"')
        try:
            json.loads(swapped)
            return swapped
        except json.JSONDecodeError:
            return None
    return None


def _validate(schema: Type[T], text: str) -> tuple[T, bool]:
    """Parse and validate one reply. Returns (value, unwrapped).

    Every field of the schema has a default, so Pydantic alone would accept `{}` or a wrapper such as
    `{"properties": {...}}` as an all-default (empty) extraction, and the lead would silently look like an
    empty enquiry. So the reply must have at least one schema field at the top level. One wrapper object
    around a real answer is unwrapped and counted as a repair; an echo of the JSON Schema itself still fails
    validation (its values are type definitions, not answers) and goes to the repair prompt.
    """
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError(f"expected one JSON object, got {type(data).__name__}")
    known = set(schema.model_fields)
    if known & data.keys():
        return schema.model_validate(data), False
    inner = [v for v in data.values() if isinstance(v, dict) and known & v.keys()]
    if len(inner) != 1:
        raise ValueError(
            "none of the schema fields are at the top level of the reply "
            f"(got keys: {sorted(data)[:8]}); return the field values themselves, not the schema or a wrapper"
        )
    return schema.model_validate(inner[0]), True


def _repair_prompt(user: str, bad_output: str, error: str) -> str:
    return (
        f"{user}\n\n"
        "Your previous reply could not be used.\n"
        f"Validation error: {error[:800]}\n"
        f"Previous reply (truncated): {bad_output[:600]}\n"
        "Return ONLY one corrected JSON object that matches the schema. No prose, no code fences."
    )


def generate_structured(
    clients: Sequence[LLMClient],
    system: str,
    user: str,
    schema: Type[T],
    *,
    timeout: float = 20.0,
    max_attempts: int = 3,
    backoff_base_s: float = 1.0,
    sleep: bool = True,
    max_rate_limit_waits: int = 10,
    max_rate_limit_wait_s: float = 120.0,
) -> StructuredResult:
    attempts: list[dict] = []
    total_cost = 0.0
    total_latency = 0.0
    p_tokens = c_tokens = 0
    for idx, client in enumerate(clients):
        prompt = user
        attempt = 0
        waits = 0
        while attempt < max_attempts:
            attempt += 1
            record = {"model": client.name, "attempt": attempt}
            try:
                resp = client.complete(system, prompt, timeout=timeout)
            except RateLimited as exc:
                if exc.retry_after is not None and exc.retry_after > max_rate_limit_wait_s:
                    # A daily quota is used up ("try again in 14m"). Waiting would hold the lead for minutes,
                    # so go straight to the next model; speed-to-lead matters more than which model answers.
                    record["error"] = f"quota_exhausted (retry after {exc.retry_after:.0f}s)"
                    attempts.append(record)
                    break
                # A short 429 says "not now", not "wrong": wait as told and retry without using up an attempt.
                record["error"] = "rate_limited"
                attempts.append(record)
                waits += 1
                if waits <= max_rate_limit_waits:
                    attempt -= 1
                if sleep:
                    time.sleep(min(exc.retry_after or backoff_base_s * (2 ** min(waits, 5)), 60))
                continue
            except LLMTimeout:
                record["error"] = "timeout"
                attempts.append(record)
                if sleep:
                    time.sleep(backoff_base_s * (2 ** (attempt - 1)))
                continue
            except LLMError as exc:
                record["error"] = f"provider_error: {exc}"[:200]
                attempts.append(record)
                if sleep:
                    time.sleep(backoff_base_s * (2 ** (attempt - 1)))
                continue

            total_cost += resp.cost_usd
            total_latency += resp.latency_ms
            p_tokens += resp.prompt_tokens
            c_tokens += resp.completion_tokens
            repaired = False
            text = resp.text
            try:
                value, repaired = _validate(schema, text)
            except (ValidationError, ValueError) as first_error:
                fixed = repair_json(text)
                value = None
                error_msg = str(first_error)
                if fixed is not None:
                    try:
                        value, _ = _validate(schema, fixed)
                        repaired = True
                        text = fixed
                    except (ValidationError, ValueError) as second_error:
                        error_msg = str(second_error)
                if value is None:
                    record["error"] = "invalid_output"
                    attempts.append(record)
                    prompt = _repair_prompt(user, resp.text, error_msg)
                    continue

            record["ok"] = True
            record["repaired"] = repaired
            attempts.append(record)
            return StructuredResult(
                value=value,
                model=client.name,
                raw_text=text,
                attempts=attempts,
                repaired=repaired,
                fallback_used=idx > 0,
                latency_ms=total_latency,
                cost_usd=total_cost,
                prompt_tokens=p_tokens,
                completion_tokens=c_tokens,
            )
    raise StructuredOutputError("All models failed to return valid structured output", attempts)
