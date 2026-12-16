"""Approved outbound templates (Step 5 - Act).

Follow-ups are *constrained generation*: fixed, reviewed text with slots that
are filled only from validated CRM fields (first name, service label) and from
configuration (business name, meeting platform, calendar slots). Nothing in a
message is generated freely by the LLM, so the agent cannot invent prices,
discounts, delivery dates or availability. Every message carries an opt-out line.
"""
from __future__ import annotations

import re
from typing import Optional

from ..schemas import SERVICE_LABELS

OPT_OUT_LINE = "Reply STOP to opt out."

TEMPLATES = {
    "clarify_v1": (
        "Hi {first_name}, thanks for reaching out to {business}! To connect you with the right team, "
        "could you tell us {questions} {opt_out}"
    ),
    "book_meeting_v1": (
        "Hi {first_name}, thanks for sharing the details of your {service} requirement. "
        "Our solutions team would like to set up a 30-minute consultation on {platform}. "
        "Available slots (IST):\n{slots}\nReply with 1, 2 or 3 to confirm, or suggest a time that suits you. {opt_out}"
    ),
    "booking_confirmed_v1": (
        "Hi {first_name}, your consultation with {business} is confirmed for {slot} IST on {platform}. "
        "The meeting invite will follow from our team. {opt_out}"
    ),
    "warm_follow_up_v1": (
        "Hi {first_name}, thanks for your interest in {service} with {business}. {question}"
        "If you'd like, reply with a day that suits you and our team will set up a short call. {opt_out}"
    ),
    "nurture_v1": (
        "Hi {first_name}, thanks for reaching out to {business}! If you have a project in mind later, "
        "just reply here and we'll pick it up. {opt_out}"
    ),
}

QUESTION_BANK = {
    "need": "what you'd like us to help with (for example a website, app, marketing or automation)",
    "budget": "roughly what budget you have in mind",
    "timeline": "when you'd like to get started",
}

WARM_QUESTION = {
    "budget": "Could you share a rough budget range so we can suggest the right scope? ",
    "timeline": "When are you hoping to get started? ",
    "authority": "Will anyone else be involved in choosing a partner? ",
}


def first_name(name: Optional[str]) -> str:
    if not name:
        return "there"
    token = re.sub(r"[^A-Za-zऀ-ॿఀ-౿'-]", "", name.split()[0])
    return token[:20] or "there"


def join_questions(keys: list[str]) -> str:
    parts = [QUESTION_BANK[k] for k in keys]
    if len(parts) == 1:
        return parts[0] + "?"
    return ", and ".join(parts) + "?"


def render(template_id: str, **slots: str) -> str:
    slots.setdefault("opt_out", OPT_OUT_LINE)
    return TEMPLATES[template_id].format(**slots)


def service_label(category: Optional[str]) -> str:
    return SERVICE_LABELS.get(category or "none", "our services")
