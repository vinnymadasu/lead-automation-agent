"""Routing policy: which action a scored lead gets. Pure function, evaluated in priority order.

 1. Opt-out                              -> stop, never message again
 2. Sensitive (complaint/legal/abuse/
    asks for a human)                    -> human immediately
 3. Suspected prompt injection           -> human review, no automated outbound
 4. No way to contact the lead           -> human review
 5. Not a prospect (spam, job seeker,
    student, vendor, out of scope)       -> park
 6. Critical info missing, not yet asked -> ask 1-2 clarifying questions
 7. Hot                                  -> book a consultation (low confidence -> human, high priority)
 8. Low confidence                       -> human review
 9. Warm                                 -> personalised follow-up
10. Cold                                 -> low-touch nurture
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from ..schemas import IN_SCOPE_CATEGORIES, GuardrailReport, Qualification, Route, Score, ScoreResult
from ..scoring import ContactInfo

PARK_INTENTS = {"spam", "vendor_pitch", "job_seeker", "student"}


@dataclass
class RouteDecision:
    route: Route
    reason: str
    owner: str = "ai-agent"
    priority: str = "normal"
    questions: list[str] = field(default_factory=list)


def missing_critical(q: Qualification) -> list[str]:
    """Which clarifying questions are worth asking, most important first."""
    missing = []
    if q.service_category not in IN_SCOPE_CATEGORIES or not q.need_is_specific:
        missing.append("need")
    if q.budget_inr is None and not q.budget_text:
        missing.append("budget")
    if q.timeline_days is None:
        missing.append("timeline")
    return missing


def needs_clarification(q: Qualification, missing: list[str]) -> bool:
    """Ask only when the answer could change the outcome: no clear need, or neither budget nor timeline."""
    if q.intent not in ("purchase", "exploring", "unclear"):
        return False
    return "need" in missing or ("budget" in missing and "timeline" in missing)


def decide_route(
    q: Optional[Qualification],
    score: Optional[ScoreResult],
    guard: GuardrailReport,
    contact: ContactInfo,
    *,
    clarification_allowed: bool,
    low_confidence_threshold: float,
    max_questions: int = 2,
) -> RouteDecision:
    if guard.opt_out:
        return RouteDecision(Route.OPTED_OUT, "lead asked not to be contacted")
    if guard.sensitive:
        owner = "sales:triage" if guard.sensitive == "human_request" else "support:escalations"
        return RouteDecision(Route.HUMAN_REVIEW, f"sensitive: {guard.sensitive}", owner, "high")
    if guard.injection_detected:
        return RouteDecision(
            Route.HUMAN_REVIEW, "suspected prompt injection; automated outbound blocked", "sales:triage", "normal"
        )
    assert q is not None and score is not None
    if not contact.reachable:
        return RouteDecision(Route.HUMAN_REVIEW, "no contact channel available", "sales:triage", "normal")
    if q.intent in PARK_INTENTS or q.service_category == "other":
        return RouteDecision(Route.PARK, score.signals.get("rule", "not a sales prospect"), "none", "low")

    missing = missing_critical(q)
    if clarification_allowed and score.score != Score.HOT and needs_clarification(q, missing):
        return RouteDecision(
            Route.ASK_CLARIFICATION, f"missing: {', '.join(missing)}", "ai-agent", "normal", missing[:max_questions]
        )

    if score.score == Score.HOT:
        if score.confidence >= low_confidence_threshold:
            return RouteDecision(Route.BOOK_MEETING, "hot lead", "sales:account-exec", "high")
        return RouteDecision(Route.HUMAN_REVIEW, "hot but low confidence", "sales:triage", "high")
    # Low confidence goes to a person when a wrong call is costly (Warm, or Cold but close to Warm).
    # A Cold lead we know almost nothing about ("hi", no reply) goes to nurture instead of flooding the queue.
    near_warm = score.points >= 25
    if score.confidence < low_confidence_threshold and (score.score != Score.COLD or near_warm):
        return RouteDecision(Route.HUMAN_REVIEW, f"low confidence ({score.confidence})", "sales:triage", "normal")
    if score.score == Score.WARM:
        question = next((m for m in ("budget", "timeline") if m in missing), None)
        if question is None and q.decision_maker == "no":
            question = "authority"
        return RouteDecision(Route.FOLLOW_UP, "warm lead", "ai-agent", "normal", [question] if question else [])
    return RouteDecision(Route.NURTURE, "cold but reachable prospect", "ai-agent", "low")
