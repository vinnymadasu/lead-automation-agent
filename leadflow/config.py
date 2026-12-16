"""Runtime configuration.

Every tunable lives here and can be overridden with an environment variable,
so thresholds and limits are explicit, reviewable and never hidden in prompts.
No secrets are hard-coded: API keys are read from the environment only.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

try:  # .env is optional; real environment variables always win
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env", override=False)
except ImportError:  # pragma: no cover
    pass


def _env_float(name: str, default: float) -> float:
    value = os.getenv(name)
    return float(value) if value not in (None, "") else default


def _env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    return int(value) if value not in (None, "") else default


def _env_str(name: str, default: str) -> str:
    value = os.getenv(name)
    return value if value not in (None, "") else default


@dataclass
class Settings:
    # Storage
    db_path: str = field(default_factory=lambda: _env_str("LEADFLOW_DB", str(ROOT / "data" / "leads.db")))
    dead_letter_path: str = field(
        default_factory=lambda: _env_str("LEADFLOW_DEAD_LETTER", str(ROOT / "data" / "dead_letter.jsonl"))
    )

    # LLM selection. Format: "<provider>:<model>", e.g. "groq:openai/gpt-oss-120b" or "heuristic".
    llm_primary: str = field(default_factory=lambda: _env_str("LLM_PRIMARY", "heuristic"))
    llm_fallback: str = field(default_factory=lambda: _env_str("LLM_FALLBACK", "heuristic"))
    prompt_version: str = field(default_factory=lambda: _env_str("PROMPT_VERSION", "qualify_v2"))
    rubric_version: str = field(default_factory=lambda: _env_str("RUBRIC_VERSION", "v2"))
    llm_timeout_s: float = field(default_factory=lambda: _env_float("LLM_TIMEOUT_S", 20.0))
    llm_max_attempts: int = field(default_factory=lambda: _env_int("LLM_MAX_ATTEMPTS", 3))
    llm_backoff_base_s: float = field(default_factory=lambda: _env_float("LLM_BACKOFF_BASE_S", 1.0))
    llm_min_interval_s: float = field(default_factory=lambda: _env_float("LLM_MIN_INTERVAL_S", 0.0))

    # Scoring / routing policy
    low_confidence_threshold: float = field(default_factory=lambda: _env_float("LOW_CONFIDENCE_THRESHOLD", 0.5))
    usd_to_inr: float = field(default_factory=lambda: _env_float("USD_TO_INR", 85.0))
    min_engagement_inr: float = field(default_factory=lambda: _env_float("MIN_ENGAGEMENT_INR", 25_000))
    retainer_months_assumed: int = field(default_factory=lambda: _env_int("RETAINER_MONTHS_ASSUMED", 3))

    # Follow-up rules
    max_automated_messages_per_lead: int = field(default_factory=lambda: _env_int("MAX_MESSAGES_PER_LEAD", 3))
    clarification_timeout_hours: float = field(default_factory=lambda: _env_float("CLARIFICATION_TIMEOUT_HOURS", 24))
    max_clarifying_questions: int = field(default_factory=lambda: _env_int("MAX_CLARIFYING_QUESTIONS", 2))

    # Delivery / CRM retries
    delivery_max_attempts: int = field(default_factory=lambda: _env_int("DELIVERY_MAX_ATTEMPTS", 3))
    crm_max_attempts: int = field(default_factory=lambda: _env_int("CRM_MAX_ATTEMPTS", 3))
    retry_sleep: bool = field(default_factory=lambda: os.getenv("LEADFLOW_RETRY_SLEEP", "1") == "1")

    # Meetings
    meeting_platform: str = field(default_factory=lambda: _env_str("MEETING_PLATFORM", "Google Meet"))
    meeting_slot_times: str = field(default_factory=lambda: _env_str("MEETING_SLOT_TIMES", "11:00,16:00"))
    meeting_days_ahead: int = field(default_factory=lambda: _env_int("MEETING_DAYS_AHEAD", 3))
    business_name: str = field(default_factory=lambda: _env_str("BUSINESS_NAME", "Prewise Digital"))

    # Webhooks
    meta_verify_token: str = field(default_factory=lambda: _env_str("META_VERIFY_TOKEN", ""))
    meta_app_secret: str = field(default_factory=lambda: _env_str("META_APP_SECRET", ""))


# Per-million-token prices (USD) used for cost-per-lead reporting.
# Edit to match your provider's current price sheet; unknown models report cost 0.
MODEL_PRICES_PER_MTOK: dict[str, tuple[float, float]] = {
    "openai/gpt-oss-20b": (0.075, 0.30),
    "openai/gpt-oss-120b": (0.15, 0.60),
    "qwen/qwen3.8-27b": (0.29, 0.59),
    "llama-3.3-70b-versatile": (0.59, 0.79),
    "llama-3.1-8b-instant": (0.05, 0.08),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4.1-mini": (0.40, 1.60),
    "gemini-2.0-flash": (0.10, 0.40),
    "gemini-2.5-flash": (0.30, 2.50),
}

# OpenAI-compatible endpoints. Any provider that speaks /chat/completions works.
PROVIDERS: dict[str, dict[str, str]] = {
    "groq": {"base_url": "https://api.groq.com/openai/v1", "key_env": "GROQ_API_KEY"},
    "openai": {"base_url": "https://api.openai.com/v1", "key_env": "OPENAI_API_KEY"},
    "gemini": {"base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "key_env": "GEMINI_API_KEY"},
    "openrouter": {"base_url": "https://openrouter.ai/api/v1", "key_env": "OPENROUTER_API_KEY"},
    "ollama": {"base_url": "http://localhost:11434/v1", "key_env": "OLLAMA_API_KEY"},
}


def get_settings(**overrides) -> Settings:
    settings = Settings()
    for key, value in overrides.items():
        if not hasattr(settings, key):
            raise AttributeError(f"Unknown setting: {key}")
        setattr(settings, key, value)
    return settings
