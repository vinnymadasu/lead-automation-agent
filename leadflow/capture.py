"""Step 1 - Capture: turn channel-specific webhook payloads into one NormalizedLead.

Supported payloads
------------------
* Instagram (Meta Graph webhook shape): DMs (`entry[].messaging[]`), comments
  (`entry[].changes[] field=comments`) and lead forms (`field=leadgen`, with
  `field_data` inlined, as our simulator sends it).
* Website contact form: `{submission_id, submitted_at, fields{...}}`.

Idempotency key: the provider's own id (message mid, comment id, leadgen id,
submission id). If a payload has no id we fall back to a hash of its canonical
JSON, so a replayed webhook always maps to the same key.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from typing import Any, Optional

from .schemas import NormalizedLead, Source

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# Indian mobile numbers with optional +91 / 91 / 0 prefix and common separators.
PHONE_RE = re.compile(r"(?<!\d)(?:\+?91[\s-]?|0)?([6-9]\d{2}[\s-]?\d{2}[\s-]?\d{5}|[6-9]\d{4}[\s-]?\d{5})(?!\d)")


class PayloadError(ValueError):
    """Raised when a webhook payload cannot be understood."""


def canonical_hash(payload: Any) -> str:
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def normalize_email(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    match = EMAIL_RE.search(value.strip())
    return match.group(0).lower() if match else None


def normalize_phone(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    match = PHONE_RE.search(value)
    if not match:
        return None
    digits = re.sub(r"\D", "", match.group(1))
    return "+91" + digits if len(digits) == 10 else None


def find_contacts(text: str) -> tuple[Optional[str], Optional[str]]:
    """Deterministically pull an email and phone out of free text (used for identity resolution)."""
    return normalize_email(text), normalize_phone(text)


def _parse_time(value: Any, default: Optional[datetime]) -> datetime:
    if isinstance(value, (int, float)):
        seconds = value / 1000 if value > 1e11 else value
        return datetime.fromtimestamp(seconds, tz=timezone.utc)
    if isinstance(value, str) and value:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    return default or datetime.now(timezone.utc)


def _clean(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def normalize_instagram(payload: dict, received_at: Optional[datetime] = None) -> NormalizedLead:
    if payload.get("object") != "instagram" or not payload.get("entry"):
        raise PayloadError("Not an Instagram webhook payload")
    entry = payload["entry"][0]
    payload_hash = canonical_hash(payload)

    # Direct message
    if entry.get("messaging"):
        event = entry["messaging"][0]
        message = event.get("message") or {}
        sender = event.get("sender") or {}
        text = message.get("text") or ""
        email, phone = find_contacts(text)
        return NormalizedLead(
            event_key=f"ig:dm:{message.get('mid') or payload_hash}",
            source=Source.INSTAGRAM,
            channel="instagram_dm",
            received_at=_parse_time(event.get("timestamp"), received_at),
            name=_clean(sender.get("name")),
            instagram_handle=_clean(sender.get("username") or sender.get("id")),
            email=email,
            phone=phone,
            message=text,
            payload_hash=payload_hash,
        )

    change = (entry.get("changes") or [{}])[0]
    value = change.get("value") or {}
    field = change.get("field")

    if field == "comments":
        author = value.get("from") or {}
        text = value.get("text") or ""
        email, phone = find_contacts(text)
        return NormalizedLead(
            event_key=f"ig:comment:{value.get('id') or payload_hash}",
            source=Source.INSTAGRAM,
            channel="instagram_comment",
            received_at=_parse_time(entry.get("time"), received_at),
            instagram_handle=_clean(author.get("username") or author.get("id")),
            email=email,
            phone=phone,
            message=text,
            payload_hash=payload_hash,
        )

    if field == "leadgen":
        fields = {item["name"]: (item.get("values") or [""])[0] for item in value.get("field_data", [])}
        free_text = " ".join(
            v for k, v in fields.items() if k not in {"full_name", "email", "phone_number", "company_name"}
        )
        message = fields.get("what_do_you_need") or fields.get("message") or ""
        text_email, text_phone = find_contacts(free_text)
        return NormalizedLead(
            event_key=f"ig:leadgen:{value.get('leadgen_id') or payload_hash}",
            source=Source.INSTAGRAM,
            channel="instagram_lead_form",
            received_at=_parse_time(value.get("created_time") or entry.get("time"), received_at),
            name=_clean(fields.get("full_name")),
            email=normalize_email(fields.get("email")) or text_email,
            phone=normalize_phone(fields.get("phone_number")) or text_phone,
            instagram_handle=_clean(value.get("instagram_username")),
            company=_clean(fields.get("company_name")),
            message=message,
            form_fields={
                k: v for k, v in fields.items() if k not in {"email", "phone_number", "full_name", "company_name"}
            },
            payload_hash=payload_hash,
        )

    raise PayloadError(f"Unsupported Instagram change field: {field!r}")


def normalize_website(payload: dict, received_at: Optional[datetime] = None) -> NormalizedLead:
    fields = payload.get("fields")
    if not isinstance(fields, dict):
        raise PayloadError("Website payload must contain a 'fields' object")
    payload_hash = canonical_hash(payload)
    message = fields.get("message") or ""
    text_email, text_phone = find_contacts(message)
    extra = {
        k: str(v)
        for k, v in fields.items()
        if k not in {"name", "email", "phone", "message", "company"} and v not in (None, "")
    }
    return NormalizedLead(
        event_key=f"web:{payload.get('submission_id') or payload_hash}",
        source=Source.WEBSITE,
        channel="website_form",
        received_at=_parse_time(payload.get("submitted_at"), received_at),
        name=_clean(fields.get("name")),
        email=normalize_email(fields.get("email")) or text_email,
        phone=normalize_phone(fields.get("phone")) or text_phone,
        instagram_handle=_clean(fields.get("instagram")),
        company=_clean(fields.get("company")),
        message=message,
        form_fields=extra,
        payload_hash=payload_hash,
    )


def normalize(source: str, payload: dict, received_at: Optional[datetime] = None) -> NormalizedLead:
    if source == Source.INSTAGRAM.value:
        return normalize_instagram(payload, received_at)
    if source == Source.WEBSITE.value:
        return normalize_website(payload, received_at)
    raise PayloadError(f"Unknown source: {source}")


def redact_contacts(text: str) -> str:
    """Replace emails and phone numbers with tokens (data minimisation before any LLM call)."""
    text = EMAIL_RE.sub("[EMAIL]", text)
    return PHONE_RE.sub("[PHONE]", text)


def compose_lead_text(
    *,
    channel: str,
    form_fields: dict[str, str],
    has_email: bool,
    has_phone: bool,
    messages: list[str],
) -> str:
    """The text the qualification agent sees for a lead (all its messages so far, oldest first).

    Contact details are resolved deterministically in code, so the model never
    needs them: names are not sent, emails and phone numbers become placeholders.
    """
    lines = [f"Channel: {channel}"]
    lines.append(f"Contact available: email={'yes' if has_email else 'no'}, phone={'yes' if has_phone else 'no'}")
    for key, value in form_fields.items():
        if key in {"what_do_you_need", "message"} or not value:
            continue
        lines.append(f"{key.replace('_', ' ').capitalize()} (form field): {redact_contacts(str(value))}")
    body = "\n".join(redact_contacts(m) for m in messages if m.strip())
    lines.append(f"Message: {body}")
    return "\n".join(lines)
