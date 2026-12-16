import pytest

from leadflow.crm.status import InvalidTransition, check_transition
from leadflow.qualify import ground
from leadflow.schemas import Qualification, Score
from leadflow.scoring import ContactInfo, score_lead

REACHABLE = ContactInfo(has_email=True, has_phone=False, has_instagram=False)


def q(**kw):
    base = dict(service_category="web_development", need_is_specific=True, intent="purchase",
                decision_maker="yes", extraction_confidence=0.8)
    base.update(kw)
    return Qualification(**base)


def test_clear_hot_lead():
    r = score_lead(q(budget_inr=800_000, timeline_days=14, company="X"), REACHABLE)
    assert r.score == Score.HOT and r.points == 100 and r.confidence > 0.9


def test_small_budget_no_hurry_owner_is_warm_not_hot():
    r = score_lead(q(budget_inr=30_000, timeline_days=75), REACHABLE)
    assert r.score == Score.WARM


def test_below_minimum_engagement_is_cold():
    r = score_lead(q(service_category="ui_ux", budget_inr=2_000), REACHABLE)
    assert r.score == Score.COLD and "minimum engagement" in r.reason


def test_hot_recall_override_for_funded_urgent_vague_need():
    r = score_lead(q(need_is_specific=False, decision_maker="unknown", budget_inr=150_000, timeline_days=10),
                   ContactInfo(False, False, True))
    assert r.score == Score.HOT and "override" in r.reason


def test_genuine_interest_floor_keeps_specific_need_warm():
    r = score_lead(q(decision_maker="unknown"), ContactInfo(False, False, True), no_reply=True)
    assert r.score == Score.WARM and "floor" in r.reason


@pytest.mark.parametrize("intent", ["spam", "job_seeker", "student", "vendor_pitch", "support_or_complaint"])
def test_disqualifying_intents_are_cold_even_with_budget(intent):
    assert score_lead(q(intent=intent, budget_inr=900_000, timeline_days=5), REACHABLE).score == Score.COLD


def test_injection_flag_lowers_confidence_but_never_changes_the_score():
    clean = score_lead(q(budget_inr=40_000), REACHABLE)
    flagged = score_lead(q(budget_inr=40_000), REACHABLE, injection_detected=True)
    assert clean.score == flagged.score and clean.points == flagged.points
    assert flagged.confidence < clean.confidence


def test_monthly_retainer_counts_three_months():
    r = score_lead(q(service_category="digital_marketing", budget_inr=200_000, budget_is_monthly=True,
                     timeline_days=10, company="P"), REACHABLE)
    assert r.signals["budget"] == 30


def test_grounding_drops_budget_and_company_not_in_source():
    model_output = q(budget_inr=5_000_000, budget_text="50 lakh", company="Google")
    grounded, flags = ground(model_output, "Message: We need a website for our school. Budget not decided yet.")
    assert grounded.budget_inr is None and grounded.company is None
    assert "ungrounded_budget_dropped" in flags


@pytest.mark.parametrize("cur,new", [("new", "meeting_booked"), ("opted_out", "follow_up_sent"),
                                     ("handed_over", "follow_up_sent"), ("closed", "meeting_booked")])
def test_illegal_status_changes_raise(cur, new):
    with pytest.raises(InvalidTransition):
        check_transition(cur, new)


@pytest.mark.parametrize("cur,new", [("new", "qualifying"), ("qualifying", "awaiting_reply"),
                                     ("awaiting_reply", "scored"), ("follow_up_sent", "meeting_booked"),
                                     ("scored", "handed_over"), ("nurture", "opted_out")])
def test_legal_status_changes(cur, new):
    check_transition(cur, new)
