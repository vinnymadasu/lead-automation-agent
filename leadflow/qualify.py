"""Step 2 - Qualify: the LLM agent that turns free text into validated fields.

After the model answers, `ground()` checks its claims against the source text
(code, not prompt): a budget or company that does not appear in what the lead
actually wrote is dropped. This is the second line of defence against both
hallucination and injected "facts" (e.g. a hidden comment claiming a 50 lakh budget).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Sequence

from .config import Settings
from .llm.base import LLMClient
from .llm.structured import StructuredResult, generate_structured
from .prompts import render
from .schemas import Qualification


@dataclass
class QualifyOutcome:
    qualification: Qualification
    result: StructuredResult
    grounding_flags: list[str] = field(default_factory=list)
    lead_text: str = ""


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip().lower()


def ground(q: Qualification, source_text: str) -> tuple[Qualification, list[str]]:
    src = _norm(source_text)
    src_digits = re.sub(r"[,\s]", "", src)
    flags: list[str] = []
    data = q.model_dump()

    if q.budget_inr is not None:
        text = _norm(q.budget_text or "")
        digits = re.findall(r"\d+(?:\.\d+)?", text.replace(",", ""))
        supported = bool(text) and (text in src or (digits and all(d in src_digits for d in digits)))
        if not supported:
            data.update(budget_inr=None, budget_text=None, budget_is_monthly=False)
            flags.append("ungrounded_budget_dropped")
    elif q.budget_text and _norm(q.budget_text) not in src:
        data["budget_text"] = None
        flags.append("ungrounded_budget_text_dropped")

    if q.company and _norm(q.company) not in src:
        data["company"] = None
        flags.append("ungrounded_company_dropped")
    if q.location and _norm(q.location) not in src and not _location_alias_in(src, q.location):
        data["location"] = None
        flags.append("ungrounded_location_dropped")
    return Qualification(**data), flags


def _location_alias_in(src: str, location: str) -> bool:
    aliases = {"bangalore": ["bengaluru", "banglore", "blr"], "gurugram": ["gurgaon"], "visakhapatnam": ["vizag"],
               "kochi": ["cochin"], "mysuru": ["mysore"]}
    return any(a in src for a in aliases.get(location.lower(), []))


def qualify(
    lead_text: str,
    *,
    clients: Sequence[LLMClient],
    settings: Settings,
    today: str,
    prompt_version: str,
) -> QualifyOutcome:
    system, user = render(
        prompt_version,
        lead_text=lead_text,
        today=today,
        business_name=settings.business_name,
        usd_to_inr=settings.usd_to_inr,
    )
    result = generate_structured(
        clients,
        system,
        user,
        Qualification,
        timeout=settings.llm_timeout_s,
        max_attempts=settings.llm_max_attempts,
        backoff_base_s=settings.llm_backoff_base_s,
        sleep=settings.retry_sleep,
    )
    grounded, flags = ground(result.value, lead_text)  # type: ignore[arg-type]
    return QualifyOutcome(grounded, result, flags, lead_text)
