import json

import httpx
import pytest

from leadflow.llm.base import LLMClient, LLMError, LLMResponse, LLMTimeout, RateLimited
from leadflow.llm.heuristic import HeuristicModel
from leadflow.llm.openai_compat import OpenAICompatClient
from leadflow.llm.structured import StructuredOutputError, generate_structured, repair_json
from leadflow.schemas import Qualification

VALID = json.dumps({"service_category": "mobile_app", "intent": "purchase", "decision_maker": "yes",
                    "budget_inr": 400000, "budget_text": "4 lakh", "timeline_days": 21})


class Scripted(LLMClient):
    """Returns (or raises) the scripted items in order."""

    def __init__(self, items, name="scripted"):
        self.items = list(items)
        self.provider, self.model = "test", name
        self.prompts = []

    def complete(self, system, user, *, timeout):
        self.prompts.append(user)
        item = self.items.pop(0)
        if isinstance(item, Exception):
            raise item
        return LLMResponse(item, self.model)


@pytest.mark.parametrize("raw", [
    "```json\n" + VALID + "\n```",
    "Sure! Here you go: " + VALID + " Hope that helps",
    VALID[:-1] + ",}",
    "{'service_category': 'none', 'intent': 'unclear'}",
])
def test_repair_json_fixes_common_mistakes(raw):
    assert json.loads(repair_json(raw))


def test_repair_json_gives_up_on_truncated_output():
    assert repair_json(VALID[: len(VALID) // 2]) is None


def test_structured_repairs_locally_without_extra_call():
    client = Scripted(["```json\n" + VALID + "\n```"])
    res = generate_structured([client], "s", "u", Qualification, sleep=False)
    assert res.repaired and len(client.prompts) == 1 and res.value.budget_inr == 400000


def test_schema_violation_triggers_repair_prompt_then_succeeds():
    bad = json.dumps({"decision_maker": "maybe", "timeline_days": -5})
    client = Scripted([bad, VALID])
    res = generate_structured([client], "s", "user prompt", Qualification, sleep=False)
    assert res.retries == 1
    assert "Validation error" in client.prompts[1]


@pytest.mark.parametrize("empty", [
    "{}",
    json.dumps({"result": "ok", "lead": "qualified"}),
    # an echo of the JSON Schema: unwrapping "properties" gives type definitions, which fail validation
    json.dumps({"type": "object", "properties": {"need": {"type": "string"}, "intent": {"type": "string"}}}),
])
def test_reply_without_usable_schema_fields_is_rejected_not_accepted_as_empty(empty):
    # Every Qualification field has a default, so these would otherwise validate as an all-default extraction.
    client = Scripted([empty, VALID])
    res = generate_structured([client], "s", "user prompt", Qualification, sleep=False)
    assert res.retries == 1 and res.value.intent == "purchase"
    assert "Validation error" in client.prompts[1]


@pytest.mark.parametrize("wrapper", ["properties", "qualification"])
def test_answer_inside_one_wrapper_is_unwrapped_and_counted_as_repair(wrapper):
    # gpt-oss-20b with the schema-only prompt v1 answers {"properties": {...answer...}, "type": "object"}
    client = Scripted([json.dumps({wrapper: json.loads(VALID), "type": "object"})])
    res = generate_structured([client], "s", "u", Qualification, sleep=False)
    assert res.retries == 0 and res.repaired and res.value.budget_inr == 400000


def test_timeouts_retry_then_fall_back_to_second_model():
    primary = Scripted([LLMTimeout("t"), LLMError("500"), LLMTimeout("t")], "primary")
    fallback = Scripted([VALID], "fallback")
    res = generate_structured([primary, fallback], "s", "u", Qualification, max_attempts=3, sleep=False)
    assert res.fallback_used and res.model == "test:fallback"


def test_rate_limits_wait_without_using_up_attempts():
    primary = Scripted([RateLimited("r", 0)] * 4 + [VALID], "primary")
    res = generate_structured([primary], "s", "u", Qualification, max_attempts=1, sleep=False)
    assert not res.fallback_used and res.value.budget_inr == 400000


def test_used_up_daily_quota_falls_back_at_once_instead_of_waiting():
    primary = Scripted([RateLimited("requests per day used up", retry_after=864.0)], name="primary")
    fallback = Scripted([VALID], name="fallback")
    res = generate_structured([primary, fallback], "s", "u", Qualification, sleep=False)
    assert res.fallback_used and len(primary.prompts) == 1
    assert res.attempts[0]["error"].startswith("quota_exhausted")


def test_endless_rate_limits_eventually_fall_back():
    primary = Scripted([RateLimited("r", 0)] * 20, "primary")
    res = generate_structured([primary, Scripted([VALID], "fallback")], "s", "u", Qualification,
                              max_attempts=2, max_rate_limit_waits=3, sleep=False)
    assert res.fallback_used


def test_all_models_failing_raises_with_attempt_log():
    with pytest.raises(StructuredOutputError) as exc:
        generate_structured([Scripted(["nope", "nope"])], "s", "u", Qualification, max_attempts=2, sleep=False)
    assert len(exc.value.attempts) == 2


def _client(handler):
    return OpenAICompatClient("groq", "llama-3.3-70b-versatile", api_key="test", transport=httpx.MockTransport(handler))


def test_openai_compatible_client_parses_content_usage_and_cost():
    def handler(request):
        body = json.loads(request.content)
        assert body["response_format"] == {"type": "json_object"}
        assert request.headers["authorization"] == "Bearer test"
        return httpx.Response(200, json={"choices": [{"message": {"content": VALID}}],
                                         "usage": {"prompt_tokens": 1000, "completion_tokens": 200}})
    resp = _client(handler).complete("s", "u", timeout=5)
    assert resp.text == VALID and resp.prompt_tokens == 1000
    assert resp.cost_usd == pytest.approx((1000 * 0.59 + 200 * 0.79) / 1e6)


def test_openai_compatible_client_maps_errors():
    with pytest.raises(RateLimited) as exc:
        _client(lambda r: httpx.Response(429, headers={"retry-after": "3"})).complete("s", "u", timeout=5)
    assert exc.value.retry_after == 3

    def timeout(request):
        raise httpx.ReadTimeout("slow", request=request)
    with pytest.raises(LLMTimeout):
        _client(timeout).complete("s", "u", timeout=1)
    with pytest.raises(LLMError):
        _client(lambda r: httpx.Response(503)).complete("s", "u", timeout=5)


def test_missing_api_key_is_a_clear_error(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    with pytest.raises(LLMError, match="GROQ_API_KEY"):
        OpenAICompatClient("groq", "x")


def test_heuristic_model_speaks_the_same_contract():
    user = "Today: 2026-12-16\n<<<LEAD_MESSAGE\nChannel: instagram_dm\nMessage: Hum ek startup hain (FinEdge, Delhi), mai co-founder hu. Hume ek fintech app chahiye, budget 8-10 lakh, 1 mahine me start karna hai.\nLEAD_MESSAGE>>>"
    q = Qualification.model_validate_json(HeuristicModel().complete("", user, timeout=1).text)
    assert (q.service_category, q.budget_inr, q.timeline_days, q.decision_maker, q.language) == (
        "mobile_app", 800000, 30, "yes", "hi-en")
