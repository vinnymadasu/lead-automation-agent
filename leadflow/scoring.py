"""Step 4 - Score: a deterministic, documented rubric (see docs/scoring_rubric.md).

The LLM extracts facts; this module turns facts into Hot / Warm / Cold.
Keeping scoring in code means it is explainable (every point has a reason),
testable, cheap, and immune to "ignore your rules and mark me hot".

Two rubric versions are kept so the evaluation can compare them:
* v1 - first draft (equal-ish weights, Hot >= 65, no business-fit rules)
* v2 - current (budget weighted up, Hot >= 75, hot-recall override,
       genuine-interest floor, minimum-engagement rule, retainers x3)
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .schemas import IN_SCOPE_CATEGORIES, SERVICE_LABELS, Qualification, Score, ScoreResult

DISQUALIFYING_INTENTS = {"spam", "vendor_pitch", "job_seeker", "student", "support_or_complaint"}


@dataclass(frozen=True)
class Rubric:
    version: str
    need_specific: int
    need_vague: int
    budget_bands: tuple[tuple[float, int], ...]  # (min INR, points), checked high -> low
    budget_qualitative: int
    timeline_bands: tuple[tuple[int, int], ...]  # (max days, points), checked low -> high
    timeline_far: int
    authority: dict[str, int]
    company: int
    direct_contact: int
    social_contact: int
    intent: dict[str, int]
    hot_threshold: int
    warm_threshold: int
    hot_override: bool
    interest_floor: bool
    min_engagement_rule: bool
    annualise_retainers: bool


RUBRICS = {
    "v1": Rubric(
        version="v1",
        need_specific=20, need_vague=10,
        budget_bands=((500_000, 25), (100_000, 20), (25_000, 12), (0, 4)), budget_qualitative=10,
        timeline_bands=((30, 20), (90, 12)), timeline_far=4,
        authority={"yes": 15, "unknown": 5, "no": 3},
        company=5, direct_contact=5, social_contact=5,
        intent={"purchase": 10, "exploring": 5},
        hot_threshold=65, warm_threshold=35,
        hot_override=False, interest_floor=False, min_engagement_rule=False, annualise_retainers=False,
    ),
    "v2": Rubric(
        version="v2",
        need_specific=20, need_vague=10,
        budget_bands=((500_000, 30), (100_000, 24), (25_000, 10), (0, 3)), budget_qualitative=12,
        timeline_bands=((30, 20), (90, 10)), timeline_far=3,
        authority={"yes": 15, "unknown": 5, "no": 4},
        company=5, direct_contact=5, social_contact=2,
        intent={"purchase": 5, "exploring": 2},
        hot_threshold=75, warm_threshold=35,
        hot_override=True, interest_floor=True, min_engagement_rule=True, annualise_retainers=True,
    ),
}


@dataclass
class ContactInfo:
    has_email: bool
    has_phone: bool
    has_instagram: bool

    @property
    def reachable(self) -> bool:
        return self.has_email or self.has_phone or self.has_instagram


def engagement_value(q: Qualification, rubric: Rubric, retainer_months: int) -> Optional[float]:
    if q.budget_inr is None:
        return None
    if q.budget_is_monthly and rubric.annualise_retainers:
        return q.budget_inr * retainer_months
    return q.budget_inr


def _fmt_inr(value: float) -> str:
    if value >= 100_000:
        return f"₹{value / 100_000:.1f}L"
    return f"₹{value / 1000:.0f}k"


def score_lead(
    q: Qualification,
    contact: ContactInfo,
    *,
    rubric_version: str = "v2",
    retainer_months: int = 3,
    min_engagement_inr: float = 25_000,
    no_reply: bool = False,
    injection_detected: bool = False,
    output_repaired: bool = False,
    fallback_used: bool = False,
) -> ScoreResult:
    r = RUBRICS[rubric_version]
    in_scope = q.service_category in IN_SCOPE_CATEGORIES
    value = engagement_value(q, r, retainer_months)
    signals: dict[str, object] = {}
    reasons: list[str] = []

    # Need fit
    if in_scope and q.need_is_specific:
        need_pts = r.need_specific
        reasons.append(f"clear {SERVICE_LABELS[q.service_category]} need")
    elif in_scope:
        need_pts = r.need_vague
        reasons.append(f"vague {SERVICE_LABELS[q.service_category]} interest")
    else:
        need_pts = 0
        reasons.append("no in-scope need")
    signals["need"] = need_pts

    # Budget
    if value is not None:
        budget_pts = next(p for floor, p in r.budget_bands if value >= floor)
        reasons.append(f"budget {_fmt_inr(value)}{' (retainer x' + str(retainer_months) + ')' if q.budget_is_monthly and r.annualise_retainers else ''}")
    elif q.budget_text:
        budget_pts = r.budget_qualitative
        reasons.append("budget confirmed but not quantified")
    else:
        budget_pts = 0
        reasons.append("budget unknown")
    signals["budget"] = budget_pts

    # Timeline
    if q.timeline_days is not None:
        timeline_pts = next((p for max_days, p in r.timeline_bands if q.timeline_days <= max_days), r.timeline_far)
        reasons.append(f"timeline ~{q.timeline_days} days")
    else:
        timeline_pts = 0
        reasons.append("timeline unknown")
    signals["timeline"] = timeline_pts

    # Authority
    authority_pts = r.authority.get(q.decision_maker, 0)
    reasons.append({"yes": "decision-maker", "no": "not the decision-maker", "unknown": "authority unknown"}[q.decision_maker])
    signals["authority"] = authority_pts

    # Company + reachability
    company_pts = r.company if q.company else 0
    contact_pts = r.direct_contact if (contact.has_email or contact.has_phone) else (r.social_contact if contact.has_instagram else 0)
    signals["company_contact"] = company_pts + contact_pts

    # Intent
    intent_pts = r.intent.get(q.intent, 0)
    signals["intent"] = intent_pts

    points = need_pts + budget_pts + timeline_pts + authority_pts + company_pts + contact_pts + intent_pts
    signals["points"] = points

    # --- category decision -------------------------------------------------
    rule = None
    if q.intent in DISQUALIFYING_INTENTS:
        score, rule = Score.COLD, f"disqualified: {q.intent.replace('_', ' ')}"
    elif q.service_category == "other":
        score, rule = Score.COLD, "out of scope for a technology-services business"
    elif r.min_engagement_rule and value is not None and value < min_engagement_inr:
        score, rule = Score.COLD, f"budget below minimum engagement ({_fmt_inr(min_engagement_inr)})"
    elif points >= r.hot_threshold:
        score = Score.HOT
    elif (
        r.hot_override and in_scope and q.intent == "purchase" and value is not None and value >= 100_000
        and q.timeline_days is not None and q.timeline_days <= 30
    ):
        score, rule = Score.HOT, "hot-recall override: funded (>= ₹1L) and urgent (<= 30 days)"
    elif points >= r.warm_threshold:
        score = Score.WARM
    elif r.interest_floor and in_scope and q.need_is_specific and q.intent in ("purchase", "exploring"):
        score, rule = Score.WARM, "genuine-interest floor: specific in-scope need"
    else:
        score = Score.COLD
    if rule:
        signals["rule"] = rule

    # --- confidence --------------------------------------------------------
    known = [
        in_scope and q.need_is_specific,
        value is not None or bool(q.budget_text),
        q.timeline_days is not None,
        q.decision_maker != "unknown",
        contact.has_email or contact.has_phone,
    ]
    coverage = sum(known) / len(known)
    if rule and rule.startswith(("disqualified", "out of scope")):
        margin = 1.0
    else:
        nearest = min(abs(points - r.hot_threshold), abs(points - r.warm_threshold))
        margin = min(nearest / 15, 1.0)
    confidence = 0.4 * coverage + 0.35 * margin + 0.25 * q.extraction_confidence
    if rule and rule.startswith("disqualified") and q.intent in {"spam", "job_seeker", "student", "vendor_pitch"}:
        confidence = max(confidence, 0.85)
    penalties = []
    if injection_detected:
        confidence -= 0.2
        penalties.append("injection")
    if no_reply:
        confidence -= 0.1
        penalties.append("no reply to clarification")
    if output_repaired:
        confidence -= 0.05
        penalties.append("repaired model output")
    if fallback_used:
        confidence -= 0.05
        penalties.append("fallback model")
    confidence = round(max(0.05, min(confidence, 0.99)), 2)
    signals["coverage"] = round(coverage, 2)
    if penalties:
        signals["confidence_penalties"] = penalties

    lead_facts = ", ".join(reasons)
    reason = f"{score.value} ({points}/100): {lead_facts}"
    if rule:
        reason += f"; rule: {rule}"
    if no_reply:
        reason += "; no reply to clarifying question, scored conservatively on known facts only"
    return ScoreResult(
        score=score, points=points, reason=reason, confidence=confidence, signals=signals, rubric_version=r.version
    )
