from __future__ import annotations

from ..config import Settings
from .base import LLMClient, LLMError, LLMResponse, LLMTimeout, RateLimited
from .heuristic import HeuristicModel
from .openai_compat import OpenAICompatClient


def build_client(spec: str, settings: Settings) -> LLMClient:
    """'heuristic' | 'heuristic:rules-v1' | '<provider>:<model>' (e.g. 'groq:openai/gpt-oss-120b')."""
    provider, _, model = spec.partition(":")
    if provider == "heuristic":
        return HeuristicModel(model or "rules-v1", usd_to_inr=settings.usd_to_inr)
    if not model:
        raise ValueError(f"Model spec must look like provider:model, got {spec!r}")
    return OpenAICompatClient(provider, model, min_interval_s=settings.llm_min_interval_s)


def build_clients(settings: Settings) -> list[LLMClient]:
    primary = build_client(settings.llm_primary, settings)
    clients = [primary]
    if settings.llm_fallback and settings.llm_fallback != settings.llm_primary:
        clients.append(build_client(settings.llm_fallback, settings))
    return clients


__all__ = [
    "LLMClient", "LLMError", "LLMResponse", "LLMTimeout", "RateLimited", "HeuristicModel",
    "OpenAICompatClient", "build_client", "build_clients",
]
