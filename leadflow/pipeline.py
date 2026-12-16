"""The orchestrator: Capture -> Qualify -> Store -> Score -> Act, with a human handover point.

AI is used for exactly one step (turning unstructured text into validated
fields). Everything that must be reliable - identity resolution, idempotency,
status transitions, scoring, routing, rate limits, opt-out - is plain code.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional, Sequence

from .actions import templates
from .actions.booking import IST, SimulatedCalendar, available_slots, parse_slot_choice
from .actions.delivery import SendOutcome, SimulatedChannel, send_message
from .actions.router import RouteDecision, decide_route
from .capture import PayloadError, compose_lead_text, normalize
from .config import Settings, get_settings
from .crm.status import Status
from .crm.store import CRMWriteError, Repository
from .guardrails import inspect_message, mask_obj
from .llm import build_clients
from .llm.base import LLMClient
from .llm.structured import StructuredOutputError
from .qualify import qualify
from .schemas import GuardrailReport, NormalizedLead, ProcessResult, Qualification, Route, Score, ScoreResult
from .scoring import ContactInfo, score_lead


class Pipeline:
    def __init__(
        self,
        settings: Optional[Settings] = None,
        *,
        repo: Optional[Repository] = None,
        clients: Optional[Sequence[LLMClient]] = None,
        channel: Optional[SimulatedChannel] = None,
        calendar: Optional[SimulatedCalendar] = None,
        clock: Optional[Callable[[], datetime]] = None,
    ):
        self.settings = settings or get_settings()
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.repo = repo or Repository(
            self.settings.db_path,
            clock=self.clock,
            max_attempts=self.settings.crm_max_attempts,
            retry_sleep=self.settings.retry_sleep,
        )
        self.clients = list(clients) if clients else build_clients(self.settings)
        self.channel = channel or SimulatedChannel()
        self.calendar = calendar or SimulatedCalendar(self.settings.meeting_platform)

    # ------------------------------------------------------------------ entry
    def process(self, source: str, payload: dict) -> ProcessResult:
        started = time.perf_counter()
        try:
            lead = normalize(source, payload, received_at=self.clock())
        except PayloadError as exc:
            self.repo.add_error("bad_payload", str(exc), payload=mask_obj(payload))
            return ProcessResult(event_key="invalid", event_status="rejected", flags=["bad_payload"])
        return self.process_normalized(lead, raw_payload={"source": source, "payload": payload}, started=started)

    def process_normalized(
        self, lead: NormalizedLead, *, raw_payload: Optional[dict] = None, started: Optional[float] = None
    ) -> ProcessResult:
        started = started or time.perf_counter()
        result = ProcessResult(event_key=lead.event_key, event_status="processed")

        # Idempotency: a webhook we already processed is acknowledged and ignored.
        event = self.repo.get_event(lead.event_key)
        if event and event["status"] == "processed":
            existing = self.repo.get_lead(event["lead_id"]) if event["lead_id"] else None
            result.event_status = "duplicate_event"
            if existing:
                self._fill_result(result, existing)
            self.repo.audit(step="idempotency", lead_id=event["lead_id"], event_key=lead.event_key,
                            decision="duplicate_event", action="ignored")
            result.latency_ms = (time.perf_counter() - started) * 1000
            return result

        guard = inspect_message(lead.message)
        if guard.injection_detected:
            result.flags.append("injection_suspected")
        if guard.sensitive:
            result.flags.append(f"sensitive:{guard.sensitive}")
        if guard.opt_out:
            result.flags.append("opt_out")

        identities = [
            ("email", lead.email),
            ("phone", lead.phone),
            ("instagram", lead.instagram_handle.lower() if lead.instagram_handle else None),
        ]
        try:
            lead_id, is_new = self.repo.upsert_lead_from_event(lead, identities, guard.sanitized_message)
        except CRMWriteError as exc:
            self._dead_letter(lead, raw_payload, f"crm_write: {exc}")
            result.event_status = "error_queued"
            result.flags.append("crm_write_failed")
            result.latency_ms = (time.perf_counter() - started) * 1000
            return result

        result.lead_id, result.is_new_lead = lead_id, is_new
        self.repo.audit(
            step="capture", lead_id=lead_id, event_key=lead.event_key,
            input={"channel": lead.channel, "message": lead.message, "form_fields": lead.form_fields},
            decision={"new_lead": is_new, "injection": guard.injection_snippets, "sensitive": guard.sensitive,
                      "opt_out": guard.opt_out},
        )
        try:
            self._handle(lead, lead_id, is_new, guard, result)
            self.repo.mark_event(lead.event_key, "processed", lead_id, lead.payload_hash)
        except CRMWriteError as exc:
            try:
                self.repo.mark_event(lead.event_key, "failed", lead_id, lead.payload_hash)
            except CRMWriteError:
                pass
            self._dead_letter(lead, raw_payload, f"crm_write: {exc}")
            result.event_status = "error_queued"
            result.flags.append("crm_write_failed")

        latest = self.repo.get_lead(lead_id)
        if latest:
            self._fill_result(result, latest)
        result.latency_ms = (time.perf_counter() - started) * 1000
        return result

    # --------------------------------------------------------------- handling
    def _handle(self, lead: NormalizedLead, lead_id: str, is_new: bool, guard: GuardrailReport,
                result: ProcessResult) -> None:
        row = self.repo.get_lead(lead_id)
        status = row["status"]
        if guard.injection_detected and "injection_suspected" not in row["flags"]:
            self.repo.update_lead(lead_id, flags=row["flags"] + ["injection_suspected"])

        if status == Status.OPTED_OUT.value:
            self.repo.add_activity(lead_id, "inbound_after_opt_out", {"event_key": lead.event_key})
            return

        if guard.opt_out:
            extra = {"opted_out_at": self.clock().isoformat(), "last_route": Route.OPTED_OUT.value}
            if row["score"] is None:
                extra.update(score=Score.COLD.value, score_points=0, confidence=0.99,
                             reason="Cold: opted out on first contact; not processed further (data minimisation)")
            self.repo.transition(lead_id, Status.OPTED_OUT.value, "lead opted out", **extra)
            if guard.sensitive in ("complaint", "legal", "abusive"):
                # Opting out of messages does not make a complaint go away: a person still looks at it.
                self.repo.add_handover(lead_id, f"sensitive: {guard.sensitive} (lead also opted out)", "high",
                                       "support:escalations", "Opted out together with a complaint; do not message, review only.")
            self.repo.audit(step="route", lead_id=lead_id, event_key=lead.event_key,
                            decision={"route": "opted_out"}, action="all automation stopped")
            return

        if status == Status.HANDED_OVER.value:
            self.repo.add_activity(lead_id, "inbound_while_with_human",
                                   {"event_key": lead.event_key, "owner": row["owner"]})
            self.repo.audit(step="route", lead_id=lead_id, event_key=lead.event_key,
                            decision={"route": "human_review"}, action=f"forwarded to {row['owner']}")
            return

        # A reply to the booking invite ("2", "option 3") books the meeting.
        if (
            status == Status.FOLLOW_UP_SENT.value and row.get("pending_slots")
            and not guard.sensitive and not guard.injection_detected
        ):
            choice = parse_slot_choice(guard.sanitized_message)
            if choice and choice <= len(row["pending_slots"]):
                self._book(row, choice, lead.channel, lead.event_key, result)
                return

        self.repo.transition(lead_id, Status.QUALIFYING.value, "new inbound information")
        row = self.repo.get_lead(lead_id)
        lead_text = compose_lead_text(
            channel=lead.channel,
            form_fields=row["form_fields"],
            has_email=bool(row["email"]),
            has_phone=bool(row["phone"]),
            messages=[m["text"] for m in self.repo.inbound_texts(lead_id)],
        )
        today = self.clock().astimezone(IST).date().isoformat()
        try:
            outcome = qualify(lead_text, clients=self.clients, settings=self.settings, today=today,
                              prompt_version=self.settings.prompt_version)
        except StructuredOutputError as exc:
            result.flags.append("llm_failed")
            self.repo.add_error("llm", str(exc), lead_id=lead_id, event_key=lead.event_key,
                                payload={"attempts": exc.attempts}, attempts=len(exc.attempts))
            self.repo.audit(step="qualify", lead_id=lead_id, event_key=lead.event_key, input=lead_text,
                            output={"error": str(exc), "attempts": exc.attempts},
                            prompt_version=self.settings.prompt_version)
            result.llm_calls += len(exc.attempts)
            self._handover(lead_id, "qualification failed after retries and fallback", "sales:triage", "normal",
                           None, None, from_status=Status.QUALIFYING.value)
            return

        res = outcome.result
        result.llm_calls += len(res.attempts)
        result.llm_retries += res.retries
        result.cost_usd += res.cost_usd
        result.model = res.model
        result.prompt_version = self.settings.prompt_version
        if res.repaired:
            result.flags.append("output_repaired")
        if res.fallback_used:
            result.flags.append("fallback_model_used")
        result.flags.extend(outcome.grounding_flags)
        self.repo.audit(
            step="qualify", lead_id=lead_id, event_key=lead.event_key, input=lead_text,
            output=outcome.qualification.model_dump(),
            decision={"attempts": res.attempts, "repaired": res.repaired, "fallback": res.fallback_used,
                      "grounding": outcome.grounding_flags},
            model=res.model, prompt_version=self.settings.prompt_version, latency_ms=res.latency_ms,
        )

        q = outcome.qualification
        contact = self._contact(row)
        score = score_lead(
            q, contact,
            rubric_version=self.settings.rubric_version,
            retainer_months=self.settings.retainer_months_assumed,
            min_engagement_inr=self.settings.min_engagement_inr,
            injection_detected=guard.injection_detected,
            output_repaired=res.repaired,
            fallback_used=res.fallback_used,
        )
        decision = decide_route(
            q, score, guard, contact,
            clarification_allowed=not row["clarification_asked"],
            low_confidence_threshold=self.settings.low_confidence_threshold,
            max_questions=self.settings.max_clarifying_questions,
        )
        self._apply(lead_id, q, score, decision, lead.channel, lead.event_key, result,
                    model=res.model, from_status=Status.QUALIFYING.value)

    # ------------------------------------------------------------- execution
    def _score_fields(self, q: Qualification, score: ScoreResult, model: Optional[str]) -> dict:
        return {
            "need": q.need, "service_category": q.service_category, "budget_inr": q.budget_inr,
            "budget_is_monthly": int(q.budget_is_monthly), "timeline_days": q.timeline_days,
            "decision_maker": q.decision_maker, "intent": q.intent, "extracted": q.model_dump(),
            "score": score.score.value, "score_points": score.points, "reason": score.reason,
            "confidence": score.confidence, "signals": score.signals, "model": model,
            "prompt_version": self.settings.prompt_version, "rubric_version": score.rubric_version,
            "location": q.location,
        }

    def _apply(self, lead_id: str, q: Qualification, score: ScoreResult, decision: RouteDecision,
               inbound_channel: Optional[str], event_key: Optional[str], result: ProcessResult, *,
               model: Optional[str], from_status: str, no_reply: bool = False) -> None:
        fields = self._score_fields(q, score, model)
        if no_reply:
            fields["no_reply_scored"] = 1
        row = self.repo.get_lead(lead_id)
        if q.company and not row["company"]:
            fields["company"] = q.company
        route = decision.route
        outcome: Optional[SendOutcome] = None
        self.repo.audit(step="score", lead_id=lead_id, event_key=event_key, output=score.model_dump(mode="json"),
                        decision={"rubric": score.rubric_version})

        if route == Route.ASK_CLARIFICATION:
            body = templates.render("clarify_v1", first_name=templates.first_name(row["name"]),
                                    business=self.settings.business_name,
                                    questions=templates.join_questions(decision.questions))
            outcome = self._send(lead_id, "clarify_v1", body, f"{lead_id}:clarify", inbound_channel, result)
            if outcome.sent or outcome.reason == "duplicate":
                self.repo.transition(lead_id, Status.AWAITING_REPLY.value, decision.reason,
                                     clarification_asked=1, clarification_asked_at=self.clock().isoformat(),
                                     last_route=route.value, owner="ai-agent", **fields)
                self._audit_route(lead_id, event_key, decision, outcome)
                return
            # Could not ask (rate limit / delivery failure): score on what we know instead.
            decision = decide_route(q, score, GuardrailReport(), self._contact(row), clarification_allowed=False,
                                    low_confidence_threshold=self.settings.low_confidence_threshold)
            route = decision.route

        self.repo.transition(lead_id, Status.SCORED.value, "scored", **fields)

        if route == Route.HUMAN_REVIEW:
            self._handover(lead_id, decision.reason, decision.owner, decision.priority, q, score,
                           from_status=Status.SCORED.value)
        elif route == Route.PARK:
            self.repo.transition(lead_id, Status.CLOSED.value, f"parked: {decision.reason}",
                                 last_route=route.value, owner="none", priority="low")
        elif route == Route.BOOK_MEETING:
            slots = available_slots(self.clock(), self.settings.meeting_slot_times, self.settings.meeting_days_ahead)
            body = templates.render(
                "book_meeting_v1", first_name=templates.first_name(row["name"]),
                service=templates.service_label(q.service_category), platform=self.settings.meeting_platform,
                slots="\n".join(f"{i}) {s}" for i, s in enumerate(slots, 1)),
            )
            outcome = self._send(lead_id, "book_meeting_v1", body, f"{lead_id}:book_meeting", inbound_channel, result)
            if outcome.sent or outcome.reason == "duplicate":
                pending = slots if outcome.sent else (row.get("pending_slots") or slots)
                self.repo.transition(lead_id, Status.FOLLOW_UP_SENT.value, "consultation invite sent",
                                     pending_slots=pending, last_route=route.value, owner=decision.owner,
                                     priority=decision.priority)
            else:
                # Never lose a hot lead because a message could not go out.
                self._handover(lead_id, f"hot lead, invite not sent ({outcome.reason})", "sales:account-exec",
                               "high", q, score, from_status=Status.SCORED.value)
                route = Route.HUMAN_REVIEW
        elif route == Route.FOLLOW_UP:
            question = templates.WARM_QUESTION.get(decision.questions[0], "") if decision.questions else ""
            body = templates.render(
                "warm_follow_up_v1", first_name=templates.first_name(row["name"]),
                service=templates.service_label(q.service_category), business=self.settings.business_name,
                question=question,
            )
            outcome = self._send(lead_id, "warm_follow_up_v1", body, f"{lead_id}:follow_up", inbound_channel, result)
            if outcome.sent or outcome.reason == "duplicate":
                self.repo.transition(lead_id, Status.FOLLOW_UP_SENT.value, "warm follow-up sent",
                                     last_route=route.value, owner="ai-agent", priority="normal")
            else:
                self.repo.update_lead(lead_id, last_route=route.value)
        elif route == Route.NURTURE:
            body = templates.render("nurture_v1", first_name=templates.first_name(row["name"]),
                                    business=self.settings.business_name)
            outcome = self._send(lead_id, "nurture_v1", body, f"{lead_id}:nurture", inbound_channel, result)
            self.repo.transition(lead_id, Status.NURTURE.value, "added to nurture", last_route=route.value,
                                 owner="ai-agent", priority="low")
        self._audit_route(lead_id, event_key, decision, outcome, route)

    def _send(self, lead_id: str, template_id: str, body: str, key: str, inbound_channel: Optional[str],
              result: Optional[ProcessResult]) -> SendOutcome:
        outcome = send_message(
            self.repo, self.channel, lead_id, template_id=template_id, body=body, idempotency_key=key,
            max_messages=self.settings.max_automated_messages_per_lead,
            max_attempts=self.settings.delivery_max_attempts, inbound_channel=inbound_channel,
            retry_sleep=self.settings.retry_sleep,
        )
        if result is not None:
            if outcome.sent:
                result.messages_sent.append(template_id)
            elif outcome.reason not in ("duplicate",):
                result.flags.append(f"message_{outcome.reason}")
        return outcome

    def _handover(self, lead_id: str, reason: str, owner: str, priority: str, q: Optional[Qualification],
                  score: Optional[ScoreResult], *, from_status: str = "") -> None:
        row = self.repo.get_lead(lead_id)
        self.repo.transition(lead_id, Status.HANDED_OVER.value, reason, owner=owner, priority=priority,
                             last_route=Route.HUMAN_REVIEW.value)
        parts = []
        if score:
            parts.append(f"{score.score.value} ({score.points}/100, confidence {score.confidence})")
        if q:
            parts.append(f"need: {q.need or '-'}")
            budget = "unknown" if q.budget_inr is None else f"₹{q.budget_inr:,.0f}" + ("/month" if q.budget_is_monthly else "")
            parts.append(f"budget: {budget}")
            parts.append(f"timeline: {'unknown' if q.timeline_days is None else f'~{q.timeline_days} days'}")
            parts.append(f"decision-maker: {q.decision_maker}")
        parts.append(f"channels: {', '.join(row['channels'])}")
        summary = "; ".join(parts) + f". Why a human: {reason}."
        self.repo.add_handover(lead_id, reason, priority, owner, summary)

    def _book(self, row: dict, choice: int, channel: str, event_key: str, result: ProcessResult) -> None:
        lead_id = row["id"]
        slot = row["pending_slots"][choice - 1]
        meeting = self.calendar.create_meeting(lead_id, slot)
        self.repo.add_meeting(lead_id, meeting["id"], slot, meeting["platform"])
        body = templates.render("booking_confirmed_v1", first_name=templates.first_name(row["name"]),
                                business=self.settings.business_name, slot=slot, platform=meeting["platform"])
        outcome = self._send(lead_id, "booking_confirmed_v1", body, f"{lead_id}:booking_confirmed", channel, result)
        self.repo.transition(lead_id, Status.MEETING_BOOKED.value, f"consultation booked for {slot}",
                             pending_slots=None, last_route=Route.MEETING_BOOKED.value)
        self.repo.audit(step="route", lead_id=lead_id, event_key=event_key,
                        decision={"route": "meeting_booked", "slot": slot},
                        action={"meeting_id": meeting["id"], "confirmation": outcome.reason})

    def _audit_route(self, lead_id: str, event_key: Optional[str], decision: RouteDecision,
                     outcome: Optional[SendOutcome], route: Optional[Route] = None) -> None:
        self.repo.audit(
            step="route", lead_id=lead_id, event_key=event_key,
            decision={"route": (route or decision.route).value, "reason": decision.reason, "owner": decision.owner,
                      "priority": decision.priority},
            action={"message": outcome.reason if outcome else "none"},
        )

    # ---------------------------------------------------------- scheduled work
    def tick(self, now: Optional[datetime] = None) -> list[ProcessResult]:
        """Run periodic work: leads that did not answer a clarifying question are scored conservatively."""
        now = now or self.clock()
        results = []
        for row in self.repo.leads_awaiting_reply():
            asked_at = datetime.fromisoformat(row["clarification_asked_at"])
            if now - asked_at < timedelta(hours=self.settings.clarification_timeout_hours):
                continue
            started = time.perf_counter()
            result = ProcessResult(event_key=f"tick:{row['id']}", event_status="processed", lead_id=row["id"])
            q = Qualification(**row["extracted"])
            contact = self._contact(row)
            score = score_lead(
                q, contact, rubric_version=self.settings.rubric_version,
                retainer_months=self.settings.retainer_months_assumed,
                min_engagement_inr=self.settings.min_engagement_inr, no_reply=True,
            )
            decision = decide_route(q, score, GuardrailReport(), contact, clarification_allowed=False,
                                    low_confidence_threshold=self.settings.low_confidence_threshold)
            self.repo.add_activity(row["id"], "clarification_timeout", {"hours": self.settings.clarification_timeout_hours})
            try:
                self._apply(row["id"], q, score, decision, row["last_channel"], None, result,
                            model=row["model"], from_status=Status.AWAITING_REPLY.value, no_reply=True)
            except CRMWriteError as exc:
                self.repo.add_error("crm_write", str(exc), lead_id=row["id"], payload={"tick": True})
                result.flags.append("crm_write_failed")
            self._fill_result(result, self.repo.get_lead(row["id"]))
            result.latency_ms = (time.perf_counter() - started) * 1000
            results.append(result)
        return results

    def replay_dead_letters(self, path: Optional[str] = None) -> list[ProcessResult]:
        path = Path(path or self.settings.dead_letter_path)
        if not path.exists():
            return []
        lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        path.write_text("", encoding="utf-8")
        return [self.process(item["raw"]["source"], item["raw"]["payload"]) for item in lines if item.get("raw")]

    # ---------------------------------------------------------------- helpers
    @staticmethod
    def _contact(row: dict) -> ContactInfo:
        return ContactInfo(bool(row["email"]), bool(row["phone"]), bool(row["instagram_handle"]))

    def _dead_letter(self, lead: NormalizedLead, raw: Optional[dict], error: str) -> None:
        record = {"at": self.clock().isoformat(), "event_key": lead.event_key, "error": error, "raw": raw}
        path = Path(self.settings.dead_letter_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        self.repo.add_error("crm_write", error, event_key=lead.event_key, payload={"dead_letter": str(path)})

    @staticmethod
    def _fill_result(result: ProcessResult, row: dict) -> None:
        result.lead_id = row["id"]
        result.score = row["score"]
        result.confidence = row["confidence"]
        result.route = row["last_route"]
        result.status = row["status"]
