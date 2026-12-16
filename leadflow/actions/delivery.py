"""Outbound delivery with idempotency, rate limits, opt-out enforcement and retries.

Rules enforced here (in code, before any channel is touched):
1. Never message an opted-out lead, or a lead a human has taken over.
2. At most `max_automated_messages_per_lead` automated messages per lead.
3. One message per idempotency key: a replayed webhook cannot cause a second follow-up.
4. Delivery failures are retried; persistent failures go to the error queue.
"""
from __future__ import annotations

import random
import time
from dataclasses import dataclass, field
from typing import Optional

from ..crm.status import is_automation_allowed
from ..crm.store import Repository
from ..guardrails import mask_text


class DeliveryError(Exception):
    pass


class SimulatedChannel:
    """Logs messages instead of sending them (Instagram DM / email / WhatsApp stand-in)."""

    def __init__(self, failure_rate: float = 0.0, seed: int = 5, echo: bool = False):
        self.failure_rate = failure_rate
        self.rng = random.Random(seed)
        self.sent: list[dict] = []
        self.injected_failures = 0
        self.echo = echo

    def send(self, *, lead_id: str, channel: str, to: Optional[str], body: str) -> None:
        if self.failure_rate and self.rng.random() < self.failure_rate:
            self.injected_failures += 1
            raise DeliveryError(f"[injected] {channel} provider unavailable")
        self.sent.append({"lead_id": lead_id, "channel": channel, "to": to, "body": body})
        if self.echo:
            print(f"    -> [{channel} to {mask_text(to or '-')}] {body}")


@dataclass
class SendOutcome:
    sent: bool
    reason: str
    message_id: Optional[str] = None
    attempts: int = 0
    flags: list[str] = field(default_factory=list)


def pick_channel(lead: dict, inbound_channel: Optional[str]) -> tuple[str, Optional[str]]:
    channel = inbound_channel or lead.get("last_channel") or ""
    if channel.startswith("instagram") and lead.get("instagram_handle"):
        return "instagram_dm", lead["instagram_handle"]
    if lead.get("email"):
        return "email", lead["email"]
    if lead.get("phone"):
        return "whatsapp", lead["phone"]
    if lead.get("instagram_handle"):
        return "instagram_dm", lead["instagram_handle"]
    return "none", None


def send_message(
    repo: Repository,
    channel_adapter: SimulatedChannel,
    lead_id: str,
    *,
    template_id: str,
    body: str,
    idempotency_key: str,
    max_messages: int,
    max_attempts: int = 3,
    inbound_channel: Optional[str] = None,
    retry_sleep: bool = True,
) -> SendOutcome:
    lead = repo.get_lead(lead_id)
    if lead is None:
        return SendOutcome(False, "lead_not_found")
    if lead["status"] == "opted_out" or lead.get("opted_out_at"):
        repo.add_activity(lead_id, "message_suppressed", {"reason": "opted_out", "template": template_id})
        return SendOutcome(False, "opted_out")
    if not is_automation_allowed(lead["status"]):
        repo.add_activity(lead_id, "message_suppressed", {"reason": "human_owned", "template": template_id})
        return SendOutcome(False, "human_owned")
    existing = repo.get_message_by_key(idempotency_key)
    if existing and existing["status"] in ("sent", "queued"):
        repo.add_activity(lead_id, "message_deduplicated", {"key": idempotency_key})
        return SendOutcome(False, "duplicate", existing["id"])
    if lead["messages_sent"] >= max_messages:
        repo.add_activity(lead_id, "message_suppressed", {"reason": "rate_limit", "template": template_id})
        return SendOutcome(False, "rate_limited")

    channel, to = pick_channel(lead, inbound_channel)
    if channel == "none":
        return SendOutcome(False, "no_channel")
    msg_id = existing["id"] if existing else repo.enqueue_message(lead_id, idempotency_key, channel, template_id, body)

    last_error = ""
    for attempt in range(1, max_attempts + 1):
        try:
            channel_adapter.send(lead_id=lead_id, channel=channel, to=to, body=body)
            repo.mark_message(msg_id, "sent", attempt)
            repo.add_activity(lead_id, "message_sent", {"template": template_id, "channel": channel})
            return SendOutcome(True, "sent", msg_id, attempt)
        except DeliveryError as exc:
            last_error = str(exc)
            if retry_sleep:
                time.sleep(0.2 * attempt)
    repo.mark_message(msg_id, "failed", max_attempts, last_error)
    repo.add_error("delivery", last_error, lead_id=lead_id, payload={"message_id": msg_id, "template": template_id},
                   attempts=max_attempts)
    return SendOutcome(False, "delivery_failed", msg_id, max_attempts, ["delivery_failed"])
