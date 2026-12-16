"""Provider-agnostic LLM interface."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional


@dataclass
class LLMResponse:
    text: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: float = 0.0
    cost_usd: float = 0.0


class LLMError(Exception):
    """Non-retryable or exhausted provider error."""


class LLMTimeout(LLMError):
    """The provider did not answer within the timeout."""


class RateLimited(LLMError):
    def __init__(self, message: str, retry_after: Optional[float] = None):
        super().__init__(message)
        self.retry_after = retry_after


class LLMClient(ABC):
    """A chat model that is asked to return a single JSON object."""

    provider: str = "unknown"
    model: str = "unknown"

    @property
    def name(self) -> str:
        return f"{self.provider}:{self.model}"

    @abstractmethod
    def complete(self, system: str, user: str, *, timeout: float) -> LLMResponse:
        raise NotImplementedError
