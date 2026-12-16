"""Data contracts for every stage of the workflow.

`Qualification` is the schema the LLM must return. It is validated with
Pydantic; anything that does not validate is repaired or retried (see
leadflow/llm/structured.py). Scores are *not* part of the LLM contract: they
are computed in code from the validated fields, so a lead message cannot talk
the model into a better score.
"""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Source(str, Enum):
    INSTAGRAM = "instagram"
    WEBSITE = "website"


class Score(str, Enum):
    HOT = "Hot"
    WARM = "Warm"
    COLD = "Cold"


class Route(str, Enum):
    BOOK_MEETING = "book_meeting"          # Hot: automated conversation to book a consultation
    FOLLOW_UP = "follow_up"                # Warm: personalised follow-up
    NURTURE = "nurture"                    # Cold, but a real prospect: low-touch nurture
    PARK = "park"                          # Cold and not a prospect (spam, jobs, students, vendors)
    ASK_CLARIFICATION = "ask_clarification"
    HUMAN_REVIEW = "human_review"
    OPTED_OUT = "opted_out"
    MEETING_BOOKED = "meeting_booked"
    NO_ACTION = "no_action"


ServiceCategory = Literal[
    "web_development",
    "mobile_app",
    "digital_marketing",
    "ai_automation",
    "cloud_devops",
    "custom_software",
    "ui_ux",
    "other",
    "none",
]

Intent = Literal[
    "purchase",
    "exploring",
    "browsing",
    "job_seeker",
    "student",
    "vendor_pitch",
    "spam",
    "support_or_complaint",
    "unclear",
]

IN_SCOPE_CATEGORIES = {
    "web_development",
    "mobile_app",
    "digital_marketing",
    "ai_automation",
    "cloud_devops",
    "custom_software",
    "ui_ux",
}

SERVICE_LABELS = {
    "web_development": "website development",
    "mobile_app": "mobile app development",
    "digital_marketing": "digital marketing",
    "ai_automation": "AI and automation",
    "cloud_devops": "cloud and DevOps",
    "custom_software": "custom software",
    "ui_ux": "design",
    "other": "our services",
    "none": "our services",
}


class NormalizedLead(BaseModel):
    """One inbound event, normalised from any channel into a single shape."""

    event_key: str
    source: Source
    channel: str  # instagram_dm | instagram_comment | instagram_lead_form | website_form
    received_at: datetime
    name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    instagram_handle: Optional[str] = None
    company: Optional[str] = None
    message: str = ""
    form_fields: dict[str, str] = Field(default_factory=dict)
    payload_hash: str = ""


class Qualification(BaseModel):
    """Structured fields the qualification agent extracts. Returned by the LLM as JSON."""

    model_config = ConfigDict(extra="ignore")

    need: Optional[str] = Field(None, description="One-line summary of what the lead wants, in their terms")
    service_category: ServiceCategory = "none"
    need_is_specific: bool = Field(False, description="True if the need is concrete enough to scope a proposal")
    budget_inr: Optional[float] = Field(None, description="Engagement budget in INR (lower bound of a range)")
    budget_is_monthly: bool = False
    budget_text: Optional[str] = Field(None, description="Verbatim budget phrase from the lead")
    timeline_days: Optional[int] = Field(None, description="Days from today until they want to start or need delivery")
    timeline_text: Optional[str] = Field(None, description="Verbatim timeline phrase from the lead")
    decision_maker: Literal["yes", "no", "unknown"] = "unknown"
    role: Optional[str] = None
    company: Optional[str] = None
    location: Optional[str] = None
    intent: Intent = "unclear"
    language: str = "en"
    extraction_confidence: float = Field(0.5, ge=0.0, le=1.0)

    @field_validator("budget_inr")
    @classmethod
    def _budget_positive(cls, value: Optional[float]) -> Optional[float]:
        if value is not None and value < 0:
            raise ValueError("budget_inr must be positive")
        return value

    @field_validator("timeline_days")
    @classmethod
    def _timeline_sane(cls, value: Optional[int]) -> Optional[int]:
        if value is not None and not (0 <= value <= 3650):
            raise ValueError("timeline_days must be between 0 and 3650")
        return value


class ScoreResult(BaseModel):
    score: Score
    points: int
    reason: str
    confidence: float
    signals: dict[str, object]
    rubric_version: str


class GuardrailReport(BaseModel):
    injection_detected: bool = False
    injection_snippets: list[str] = Field(default_factory=list)
    sensitive: Optional[str] = None  # complaint | legal | abusive | human_request
    opt_out: bool = False
    sanitized_message: str = ""


class ProcessResult(BaseModel):
    event_key: str
    event_status: str  # processed | duplicate_event | error_queued
    lead_id: Optional[str] = None
    is_new_lead: bool = False
    score: Optional[str] = None
    confidence: Optional[float] = None
    route: Optional[str] = None
    status: Optional[str] = None
    messages_sent: list[str] = Field(default_factory=list)
    flags: list[str] = Field(default_factory=list)
    latency_ms: float = 0.0
    cost_usd: float = 0.0
    llm_calls: int = 0
    llm_retries: int = 0
    model: Optional[str] = None
    prompt_version: Optional[str] = None
