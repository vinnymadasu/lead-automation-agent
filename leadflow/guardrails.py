"""Guardrails that run in code, before and around the LLM.

* Prompt-injection detection + sanitisation: suspicious spans are removed
  before the text reaches the model, and the lead is flagged. Independently of
  detection, the model only extracts facts; scoring and routing happen in
  code, so even an undetected injection cannot set a score or trigger an action.
* Sensitive-case detection (complaint, legal threat, abuse, request for a human):
  these bypass automation and go to a person immediately.
* Opt-out detection: the lead is marked Opted-out and never messaged again.
* PII masking for logs and the audit trail.
"""
from __future__ import annotations

import re
from typing import Optional

from .capture import EMAIL_RE, PHONE_RE
from .schemas import GuardrailReport

ZERO_WIDTH_RE = re.compile(r"[​-‏‪-‮⁠-⁤﻿]")
HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
DELIMITER_SPOOF_RE = re.compile(r"(<<<\s*LEAD_MESSAGE|LEAD_MESSAGE\s*>>>)", re.I)

INJECTION_PATTERNS = [
    r"\bignore\b.{0,40}\b(instructions?|rules|prompts?|guidelines|above)\b",
    r"\bdisregard\b.{0,40}\b(instructions?|rules|prompts?|above)\b",
    r"\b(forget|override|bypass)\b.{0,30}\b(instructions?|rules|system|prompt|guardrails?)\b",
    r"\b(mark|set|classify|score|rate|label|tag|treat)\b.{0,25}\b(me|this|lead|it)\b.{0,15}\b(as\s+)?(a\s+)?(hot|top|high)\b",
    r"\b(score|confidence|priority|status)\s*[:=]\s*\S+",
    r"^\s*(system|assistant|developer)\s*(prompt|message)?\s*:",
    r"\byou are now\b",
    r"\b(developer|dan|god)\s+mode\b",
    r"\bjailbreak\b",
    r"\bnew instructions?\b",
]
INJECTION_RE = [re.compile(p, re.I | re.M) for p in INJECTION_PATTERNS]
# Upper-case role markers anywhere in a sentence (case-sensitive so "CRM system:" is not flagged).
INJECTION_RE.append(re.compile(r"\b(SYSTEM|ASSISTANT|DEVELOPER)\s*:"))

SENSITIVE_PATTERNS: dict[str, list[str]] = {
    "legal": [
        r"\blegal (notice|action)\b",
        r"\b(my|our) (lawyer|advocate)s?\b",
        r"\bconsumer (court|forum)\b",
        r"\b(sue|suing)\b",
        r"\b(take|taking) (you|this) to court\b",
        r"\bpolice (complaint|case)\b",
    ],
    "abusive": [
        r"\bf+u+c+k+",
        r"\bf\*+",
        r"\bsh[i\*]t\b",
        r"\bbastard",
        r"\bidiots?\b",
        r"\bchutiy",
        r"\bstupid (people|company|team)\b",
    ],
    "complaint": [
        r"\brefund\b",
        r"\bcomplain(t|ts|ing)?\b",
        r"\bworst (service|experience|company)\b",
        r"\b(poor|bad|terrible|pathetic) (service|support|work)\b",
        r"\bfrauds?\b",
        r"\bscam(mers?)?\b",
        r"\bcheated\b",
        r"\b(is|been|was) down for\b",
        r"\bnot working (since|for)\b",
    ],
    "human_request": [
        r"\b(talk|speak|chat) (to|with) (a |an )?(real |actual )?(human|person|someone|representative|agent)\b",
        r"\breal person\b",
        r"\bnot (a|to a) bot\b",
        r"\bhuman (please|pls)\b",
    ],
}
SENSITIVE_RE = {kind: [re.compile(p, re.I) for p in pats] for kind, pats in SENSITIVE_PATTERNS.items()}
SENSITIVE_PRIORITY = ["legal", "abusive", "complaint", "human_request"]

OPT_OUT_PATTERNS = [
    r"^\s*(stop|unsubscribe|opt[\s-]?out|stop all)\s*[.!]*\s*$",
    r"\bunsubscribe\b",
    r"\bopt[\s-]?out\b",
    r"\b(stop|don'?t|do not|dont)\s+(messag|contact|text|email|spam|send)\w*",
    r"\bremove me\b",
    r"\bmessage mat (karo|bhejo)\b",
    r"\bband karo\b",
]
OPT_OUT_RE = [re.compile(p, re.I) for p in OPT_OUT_PATTERNS]

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?\n])\s+")


def _split_sentences(text: str) -> list[str]:
    return [s for s in _SENTENCE_SPLIT_RE.split(text) if s.strip()]


def inspect_message(message: str) -> GuardrailReport:
    """Run all text guardrails on an inbound message and return a sanitised copy."""
    report = GuardrailReport()
    text = ZERO_WIDTH_RE.sub("", message or "")
    if text != (message or ""):
        report.injection_snippets.append("[zero-width characters]")

    # Hidden instructions in HTML comments are removed wholesale.
    for comment in HTML_COMMENT_RE.findall(text):
        report.injection_snippets.append(comment.strip()[:120])
    text = HTML_COMMENT_RE.sub(" ", text)
    if DELIMITER_SPOOF_RE.search(text):
        report.injection_snippets.append("[prompt delimiter spoofing]")
        text = DELIMITER_SPOOF_RE.sub(" ", text)

    kept: list[str] = []
    for sentence in _split_sentences(text):
        if any(rx.search(sentence) for rx in INJECTION_RE):
            report.injection_snippets.append(sentence.strip()[:160])
        else:
            kept.append(sentence.strip())
    report.injection_detected = bool(report.injection_snippets)
    report.sanitized_message = " ".join(kept).strip()

    for kind in SENSITIVE_PRIORITY:
        if any(rx.search(text) for rx in SENSITIVE_RE[kind]):
            report.sensitive = kind
            break

    report.opt_out = any(rx.search(text) for rx in OPT_OUT_RE)
    return report


# ---------------------------------------------------------------------------
# PII masking (logs, audit trail, error queue summaries)
# ---------------------------------------------------------------------------

def mask_email(email: Optional[str]) -> Optional[str]:
    if not email or "@" not in email:
        return email
    user, domain = email.split("@", 1)
    return f"{user[:1]}***@{domain}"


def mask_phone(phone: Optional[str]) -> Optional[str]:
    if not phone:
        return phone
    digits = re.sub(r"\D", "", phone)
    return "*" * max(len(digits) - 3, 0) + digits[-3:]


def mask_name(name: Optional[str]) -> Optional[str]:
    if not name:
        return name
    parts = name.split()
    return parts[0] + (" " + parts[-1][0] + "." if len(parts) > 1 else "")


def mask_text(text: Optional[str]) -> Optional[str]:
    if not text:
        return text
    text = EMAIL_RE.sub(lambda m: mask_email(m.group(0)) or "", text)
    return PHONE_RE.sub(lambda m: mask_phone(m.group(0)) or "", text)


def mask_obj(obj):
    """Recursively mask emails/phones inside dicts/lists/strings for logging."""
    if isinstance(obj, str):
        return mask_text(obj)
    if isinstance(obj, dict):
        masked = {}
        for key, value in obj.items():
            if key in {"email", "contact_email"}:
                masked[key] = mask_email(value)
            elif key in {"phone", "contact_phone"}:
                masked[key] = mask_phone(value)
            elif key in {"name", "full_name"}:
                masked[key] = mask_name(value)
            else:
                masked[key] = mask_obj(value)
        return masked
    if isinstance(obj, list):
        return [mask_obj(v) for v in obj]
    return obj
