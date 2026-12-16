"""Offline, deterministic stand-in for the LLM ("heuristic:rules-v1").

Why it exists
-------------
* The whole workflow, test-suite and evaluation harness run with zero API keys
  and zero cost, so reviewers can reproduce every number.
* It is the fallback model: if the hosted LLM times out or keeps returning
  invalid JSON, qualification still completes (with lower confidence).
* It is a baseline for the model comparison table.

It implements the same contract as a real model: it receives the system and
user prompt, reads the lead block between the delimiters, and returns a JSON
string matching `Qualification`. It understands common Indian-English,
Hinglish and Telugu-English phrasing for budgets ("5 lakh", "50k", "₹3,00,000")
and timelines ("next week", "1 mahine me", "by end of January").
"""
from __future__ import annotations

import calendar
import json
import re
import time
from datetime import date, timedelta
from typing import Optional

from .base import LLMClient, LLMResponse

LEAD_BLOCK_RE = re.compile(r"<<<LEAD_MESSAGE\s*(.*?)\s*LEAD_MESSAGE>>>", re.S)
TODAY_RE = re.compile(r"Today(?:'s date)?:\s*(\d{4}-\d{2}-\d{2})")

CITY_ALIASES = {
    "bangalore": "Bangalore", "bengaluru": "Bangalore", "banglore": "Bangalore", "blr": "Bangalore",
    "hyderabad": "Hyderabad", "chennai": "Chennai", "mumbai": "Mumbai", "pune": "Pune",
    "new delhi": "Delhi", "delhi": "Delhi", "gurgaon": "Gurugram", "gurugram": "Gurugram", "noida": "Noida",
    "kochi": "Kochi", "cochin": "Kochi", "jaipur": "Jaipur", "lucknow": "Lucknow", "coimbatore": "Coimbatore",
    "ludhiana": "Ludhiana", "vizag": "Visakhapatnam", "visakhapatnam": "Visakhapatnam", "kolkata": "Kolkata",
    "ahmedabad": "Ahmedabad", "indore": "Indore", "mysore": "Mysuru", "mysuru": "Mysuru",
    "chandigarh": "Chandigarh", "vijayawada": "Vijayawada", "nagpur": "Nagpur", "surat": "Surat",
}

CATEGORY_PATTERNS: dict[str, list[str]] = {
    "web_development": [
        r"\bweb\s?sites?\b", r"\bwebsit\b", r"\bweb ?page\b", r"\blanding pages?\b", r"\be-?commerce\b",
        r"\bshopify\b", r"\bwordpress\b", r"\bonline store\b", r"\bweb development\b",
    ],
    "mobile_app": [r"\bapps?\b", r"\bmobile app", r"\bandroid\b", r"\bios\b", r"\bplay ?store\b"],
    "digital_marketing": [
        r"\bmarketing\b", r"\bseo\b", r"\bads\b", r"\bsocial media\b", r"\bbranding\b",
        r"\binsta(gram)? (page|handle|growth)\b", r"\bdigital marketing\b",
    ],
    "ai_automation": [
        r"\bai\b", r"\bchat ?bots?\b", r"\bautomat\w*", r"\bagents?\b", r"\bmachine learning\b",
        r"\bllm\b", r"\bgen ?ai\b",
    ],
    "cloud_devops": [
        r"\baws\b", r"\bazure\b", r"\bgcp\b", r"\bcloud\b", r"\bci/?cd\b", r"\bdevops\b", r"\bmigrat\w*",
        r"\bkubernetes\b", r"\bdocker\b",
    ],
    "custom_software": [r"\berp\b", r"\bcrm\b", r"\bportal\b", r"\bsoftware\b", r"\bdashboard\b", r"\binventory system\b"],
    "ui_ux": [r"\blogo\b", r"\bui ?/? ?ux\b", r"\bfigma\b", r"\bgraphic design\b", r"\bapp design\b"],
    "other": [r"\blaptop\b", r"\brepair\b", r"\bplumb\w*", r"\bloan\b", r"\bcar wash\b", r"\bprinter\b"],
}
CATEGORY_RE = {k: [re.compile(p, re.I) for p in v] for k, v in CATEGORY_PATTERNS.items()}

FORM_SERVICE_MAP = {
    "website": "web_development", "web": "web_development", "e-commerce": "web_development",
    "mobile": "mobile_app", "app": "mobile_app", "marketing": "digital_marketing", "seo": "digital_marketing",
    "ai": "ai_automation", "automation": "ai_automation", "chatbot": "ai_automation", "cloud": "cloud_devops",
    "devops": "cloud_devops", "software": "custom_software", "erp": "custom_software", "design": "ui_ux",
}

DM_YES = [
    r"\bfounder\b", r"\bco-?founder\b", r"\bceo\b", r"\bcto\b", r"\bcoo\b", r"\bcmo\b", r"\bcfo\b",
    r"\bowner\b", r"\bi own\b", r"\bi run\b", r"\bmanaging director\b", r"\bmd\b", r"\bdirector\b",
    r"\bpropri?e?t[oe]r\b", r"\bhead of\b", r"\bvp\b", r"\bpresident\b", r"\bpartner at\b",
    r"\bmy (own )?(company|business|shop|store|startup|clinic|restaurant|salon|studio|boutique|firm|brand|agency|gym|cafe|school)\b",
    r"\bapni (dukaan|dukan|company|shop)\b", r"\bmeri (company|dukaan|dukan|shop)\b", r"\bmera (business|shop)\b",
    r"\bnaa (shop|business|company)\b", r"\bmai co-?founder\b",
]
DM_NO = [
    r"\b(marketing|product|project|sales|operations|it|hr|office|digital) manager\b",
    r"\bmy (boss|manager|ceo|founder|cto|md)\b",
    r"\b(check|confirm|discuss|consult) with (my |our )?(boss|manager|management|leadership|team|ceo|cto|founder|partners?|director)\b",
    r"\bloop in\b", r"\bneeds? approval\b", r"\bintern\b",
    r"\b(sales|marketing|account|business development|hr) executive\b", r"\bon behalf of\b",
    r"\bcoordinator\b",
]
DM_YES_RE = [re.compile(p, re.I) for p in DM_YES]
DM_NO_RE = [re.compile(p, re.I) for p in DM_NO]

INTENT_PATTERNS: dict[str, list[str]] = {
    "spam": [
        r"\bfollowers\b", r"\bcrypto\b", r"\bbitcoin\b", r"\bgiveaway\b", r"\bearn (rs|₹|\$)?\s?\d",
        r"\bclick (here|the link)\b", r"\bdm us\b", r"\bcheapest\b", r"\bpromo code\b", r"\bwork from home and earn\b",
    ],
    "vendor_pitch": [
        r"\bwe (are|r) (a|an) (leading|top|best|reputed|trusted)\b", r"\bwe offer\b", r"\bour services include\b",
        r"\b(would you like|interested) to partner\b", r"\bbacklinks?\b", r"\bguest posts?\b",
        r"\boutsourc(e|ing) partner\b", r"\bwhite[- ]label\b", r"\bwe can help you (grow|rank)\b",
    ],
    "job_seeker": [
        r"\b(any|job|current) openings?\b", r"\bopenings? for\b", r"\bvacanc(y|ies)\b", r"\bresume\b", r"\bcv\b", r"\bfreshers?\b", r"\binternship\b",
        r"\bare you hiring\b", r"\bjob (opening|opportunit)\w*", r"\blooking for a job\b", r"\bany job\b",
    ],
    "student": [
        r"\bstudent\b", r"\bcollege project\b", r"\bfinal year\b", r"\bb\.?\s?tech\b", r"\bmini project\b",
        r"\bmajor project\b", r"\bproject guidance\b", r"\bassignment help\b", r"\bthesis\b",
    ],
    "support_or_complaint": [
        r"\brefund\b", r"\bworst (service|experience|company)\b", r"\bcomplain", r"\b(is|been|was) down for\b",
        r"\bnot working (since|for)\b", r"\bfrauds?\b",
        r"\bscam\b", r"\bconsumer court\b",
    ],
    "browsing": [r"\bjust (browsing|looking|checking)\b", r"\bnice (designs?|work|page|posts?|feed)\b"],
}
INTENT_RE = {k: [re.compile(p, re.I) for p in v] for k, v in INTENT_PATTERNS.items()}
NEED_VERB_RE = re.compile(
    r"\b(need|needs|needed|want|wants|looking for|require|build|develop|create|make|chahiye|kavali|banwani|"
    r"banana|interested|planning|plan to|redo|redoing|migrate|set up|setup|start selling|launch|revamp|upgrade)\b",
    re.I,
)
EXPLORING_RE = re.compile(
    r"\b(exploring|evaluating|what do you charge|pric(e|es|ing)|how much|quote|thinking (of|about)|options|curious|rates?)\b",
    re.I,
)
QUALITATIVE_BUDGET_RE = re.compile(
    r"\bbudget (is )?(approved|sanctioned|allocated|flexible|not an issue|no issue|no constraint)\b", re.I
)

HINGLISH_RE = re.compile(r"\b(hai|chahiye|mujhe|bhai|karna|mahine|mahina|tak|hum|hume|humein|ke liye|banwani|jaldi|apni|kya)\b", re.I)
TELUGU_RE = re.compile(r"\b(kavali|maaku|anna|cheptha|gurinchi|laga|taruvata|undi|chesi|naaku)\b", re.I)

MONTHS = {name.lower(): i for i, name in enumerate(calendar.month_name) if name}
MONTHS.update({name.lower(): i for i, name in enumerate(calendar.month_abbr) if name})
MONTHS["sept"] = 9
MONTHS.pop("may", None)  # "may" is too often the modal verb; handled below with a preposition
MONTH_ALT = "|".join(sorted(MONTHS, key=len, reverse=True)) + "|may"

UNIT_MULT = {"k": 1e3, "thousand": 1e3, "l": 1e5, "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5,
             "cr": 1e7, "crore": 1e7, "crores": 1e7}
AMT = r"(\d[\d,]*(?:\.\d+)?)"
UNIT = r"(?:(k|thousand|lakhs|lakh|lacs|lac|l|crores|crore|cr)\b)"
CUR = r"(₹|rs\.?|inr|\$|usd)"
RANGE_RE = re.compile(rf"{CUR}?\s?{AMT}\s?{UNIT}?\s?(?:-|–|—|to)\s?{CUR}?\s?{AMT}\s?{UNIT}", re.I)
SINGLE_RE = re.compile(rf"{CUR}\s?{AMT}\s?{UNIT}?|{AMT}\s?{UNIT}", re.I)
BUDGET_WORD_RE = re.compile(r"\b(budget|budjet|spend|invest|afford|upto|up to|around|approx|cost|tak)\b", re.I)
MONTHLY_RE = re.compile(r"^\s*(per month|/\s?month|a month|monthly|pm\b|/\s?mo\b|per mahina|har mahine)", re.I)


def _num(text: str) -> float:
    return float(text.replace(",", ""))


def _usd(prefix: str, after: str) -> bool:
    return bool(re.search(r"\$|usd", prefix or "", re.I) or re.match(r"\s*(usd|dollars)", after, re.I))


def extract_budget(text: str, usd_to_inr: float) -> tuple[Optional[float], bool, Optional[str]]:
    """Return (lower-bound amount in INR, is_monthly, verbatim phrase)."""
    candidates: list[tuple[int, float, str, int]] = []
    for m in RANGE_RE.finditer(text):
        cur1, a1, u1, cur2, a2, u2 = m.groups()
        unit = (u1 or u2 or "").lower()
        amount = _num(a1) * UNIT_MULT.get(unit, 1)
        if _usd(cur1 or cur2 or "", text[m.end(): m.end() + 10]):
            amount *= usd_to_inr
        candidates.append((m.start(), amount, m.group(0), m.end()))
    for m in SINGLE_RE.finditer(text):
        if any(start <= m.start() < end for start, _, _, end in candidates):
            continue
        cur, a, u, a_bare, u_bare = m.groups()
        amount_txt, unit = (a, u) if a else (a_bare, u_bare)
        value = _num(amount_txt) * UNIT_MULT.get((unit or "").lower(), 1)
        if _usd(cur or "", text[m.end(): m.end() + 10]):
            value *= usd_to_inr
        candidates.append((m.start(), value, m.group(0), m.end()))
    # "budget 2000 only": a bare number right after a budget word.
    for m in re.finditer(r"\b(budget|budjet)\D{0,15}?(\d[\d,]{2,})(?!\s?(?:k|l|lakh|lac|cr|%|\d))", text, re.I):
        if not any(s <= m.start(2) < e for s, _, _, e in candidates):
            candidates.append((m.start(2), _num(m.group(2)), m.group(0), m.end()))

    accepted = []
    for start, value, phrase, end in sorted(candidates):
        window_before = text[max(0, start - 45): start]
        window_after = text[end: end + 25]
        has_currency = bool(re.search(r"₹|rs\.?|inr|\$|usd", phrase, re.I))
        near_budget_word = bool(BUDGET_WORD_RE.search(window_before) or re.search(r"\bbudget\b", window_after, re.I))
        in_form = "(form field)" in text[max(0, start - 40): start] and "budget" in text[max(0, start - 40): start].lower()
        if value < 500:
            continue
        if has_currency or near_budget_word or in_form or re.match(r"budget|budjet", phrase, re.I):
            monthly = bool(MONTHLY_RE.match(window_after)) or bool(re.search(r"monthly budget(?: is| of| around| approx\.?)?\W*$", window_before, re.I))
            accepted.append((value, monthly, phrase.strip()))
    if accepted:
        return accepted[0]
    q = QUALITATIVE_BUDGET_RE.search(text)
    if q:
        return None, False, q.group(0)
    return None, False, None


def _add_years_if_past(target: date, today: date) -> date:
    while target < today:
        target = target.replace(year=target.year + 1)
    return target


def extract_timeline(text: str, today: date) -> tuple[Optional[int], Optional[str]]:
    """Return (days from today until start/deadline, verbatim phrase).

    All concrete mentions are collected and the most urgent one wins
    ("start next week, it's a 3-month project" -> next week). Vague phrases
    such as "no hurry" are only used when nothing concrete is present.
    """
    low = text.lower()
    candidates: list[tuple[int, str]] = []

    # 1. Explicit calendar dates / months.
    date_patterns = [
        (rf"\b(end of|by)\s+(?:the\s+)?({MONTH_ALT})\b", "end"),
        (rf"\b(first|1st) week of\s+({MONTH_ALT})\b", "week1"),
        (rf"\b(mid|middle of)[\s-]+({MONTH_ALT})\b", "mid"),
        (rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({MONTH_ALT})\b", "day"),
        (rf"\b({MONTH_ALT})\s+(\d{{1,2}})(?:st|nd|rd|th)?\b", "day_rev"),
        (rf"\b(in|from|start(?:ing)?(?: in)?|after|before|launch(?:ing)? in)\s+({MONTH_ALT})\b", "start"),
    ]
    taken: list[tuple[int, int]] = []
    for pattern, kind in date_patterns:
        for m in re.finditer(pattern, low):
            if any(s <= m.start() < e for s, e in taken):
                continue
            if kind == "day_rev":
                month_name, day = m.group(1), int(m.group(2))
            elif kind == "day":
                day, month_name = int(m.group(1)), m.group(2)
            else:
                month_name, day = m.group(2), None
            month = MONTHS.get(month_name, 5 if month_name == "may" else None)
            if not month:
                continue
            last_day = calendar.monthrange(today.year, month)[1]
            day = {"end": last_day, "week1": 7, "mid": 15, "start": 1}.get(kind, day)
            day = max(1, min(day or 1, last_day))
            target = _add_years_if_past(date(today.year, month, day), today)
            taken.append((m.start(), m.end()))
            candidates.append(((target - today).days, m.group(0)))

    # 2. Quarters.
    for m in re.finditer(r"\bq([1-4])\b(\s+next year)?", low):
        target = date(today.year, 3 * (int(m.group(1)) - 1) + 1, 1)
        if m.group(2) or target < today:
            target = target.replace(year=today.year + 1)
        candidates.append(((target - today).days, m.group(0)))

    # 3. Relative numeric ("within 15 days", "2-3 months", "1 mahine me", "6 weeks").
    for m in re.finditer(r"\b(\d{1,2})\s?(?:-|to)?\s?(\d{1,2})?\s?(days?|weeks?|wks?|months?|mahine|mahina)\b", low):
        a = int(m.group(1))
        b = int(m.group(2)) if m.group(2) else a
        unit = m.group(3)
        per = 1 if unit.startswith("day") else 7 if unit.startswith("w") else 30
        candidates.append((int(round((a + b) / 2 * per)), m.group(0)))

    # 4. Concrete relative words.
    month_end = date(today.year, today.month, calendar.monthrange(today.year, today.month)[1])
    words = [
        (r"\btomorrow\b", 1),
        (r"(?<!not )(?<!isn't )\b(asap|urgent(ly)?|immediately|right away|at the earliest|jaldi|turant|as soon as possible)\b", 7),
        (r"\bthis week\b", 5),
        (r"\bnext week\b", 10),
        (r"\bthis month\b", max((month_end - today).days, 1)),
        (r"\b(next month|agle mahine)\b", 30),
        (r"\bearly next year\b", 45),
        (r"\b(sometime )?next year\b", 200),
    ]
    for pattern, days in words:
        m = re.search(pattern, low)
        if m:
            candidates.append((days, m.group(0)))

    if candidates:
        return min(candidates, key=lambda c: c[0])

    # 5. Vague "no hurry" phrases only when nothing concrete was said.
    m = re.search(r"\b(no hurry|no rush|not urgent|whenever|timeline (is )?flexible|flexible timeline)\b", low)
    if m:
        return 120, m.group(0)
    return None, None


ROLE_PHRASE_RE = re.compile(
    r"\b((marketing|product|sales|project|operations|digital) (manager|head|lead|executive)|head of \w+)\b", re.I
)


def detect_category(text: str, service_field: Optional[str]) -> str:
    text = ROLE_PHRASE_RE.sub(" ", text)  # "Marketing Manager" is a job title, not a marketing need
    # Keywords shortly after a need verb ("we want a proper website") describe the request; keywords
    # elsewhere ("my son handles our social media") are context, so they count less.
    need_spans = [(m.end(), m.end() + 45) for m in NEED_VERB_RE.finditer(text)]
    scores: dict[str, float] = {}
    first_pos: dict[str, int] = {}
    for cat, regexes in CATEGORY_RE.items():
        for rx in regexes:
            for m in rx.finditer(text):
                near_need = any(s <= m.start() <= e for s, e in need_spans)
                scores[cat] = scores.get(cat, 0) + (2 if near_need else 1)
                first_pos[cat] = min(first_pos.get(cat, 10**9), m.start())
    if service_field:
        low = service_field.lower()
        for key, cat in FORM_SERVICE_MAP.items():
            if re.search(rf"\b{re.escape(key)}\b", low):
                scores[cat] = scores.get(cat, 0) + 2
                first_pos[cat] = -1
                break
    if not scores:
        return "none"
    in_scope = {k: v for k, v in scores.items() if k != "other"}
    pool = in_scope or scores
    return sorted(pool, key=lambda c: (-pool[c], first_pos.get(c, 10**9)))[0]


def detect_decision_maker(text: str, job_title: Optional[str]) -> tuple[str, Optional[str]]:
    blob = f"{job_title or ''} {text}"
    no = next((m for rx in DM_NO_RE if (m := rx.search(blob))), None)
    if no:
        return "no", no.group(0)
    yes = next((m for rx in DM_YES_RE if (m := rx.search(blob))), None)
    if yes:
        return "yes", yes.group(0)
    return "unknown", None


def detect_intent(text: str, category: str, has_budget: bool, has_timeline: bool) -> str:
    for intent in ("spam", "vendor_pitch", "job_seeker", "student", "support_or_complaint"):
        if any(rx.search(text) for rx in INTENT_RE[intent]):
            return intent
    in_scope = category not in ("none", "other")
    if in_scope and (NEED_VERB_RE.search(text) or has_budget or has_timeline):
        return "purchase"
    if EXPLORING_RE.search(text):
        return "exploring"
    if any(rx.search(text) for rx in INTENT_RE["browsing"]):
        return "browsing"
    if in_scope:
        return "exploring"
    return "unclear"


COMPANY_PATTERNS = [
    re.compile(
        r"\b(?i:founder|co-?founder|owner|ceo|cto|director|md|managing director|propri?e?t[oe]r|manager|head)\s+(?i:of|at)\s+"
        r"([A-Z][\w&'.-]*(?:\s+(?:&\s+)?[A-Z][\w&'.-]*){0,3})"
    ),
    re.compile(r"\b(?:from|at)\s+([A-Z][\w&'.-]*(?:\s+(?:&\s+)?[A-Z][\w&'.-]*){0,3})\s*[,(]"),
    re.compile(r"\(([A-Z][\w&'.-]+(?:\s+[A-Z][\w&'.-]+){0,2}),\s*[A-Z][a-z]+\)"),
]
NOT_COMPANY = {"I", "Hi", "Hello", "Instagram", "Google", "Meta", "Team", "Prewise", "We", "Our"}


def extract_company(text: str) -> Optional[str]:
    for rx in COMPANY_PATTERNS:
        m = rx.search(text)
        if m:
            name = m.group(1).strip(" .,")
            if name.split()[0] in NOT_COMPANY or name.lower() in CITY_ALIASES:
                continue
            return name
    return None


def extract_location(text: str) -> Optional[str]:
    low = text.lower()
    for alias in sorted(CITY_ALIASES, key=len, reverse=True):
        if re.search(rf"\b{re.escape(alias)}\b", low):
            return CITY_ALIASES[alias]
    return None


def summarise_need(message: str, category: str) -> Optional[str]:
    if category in ("none",):
        return None
    sentences = re.split(r"(?<=[.!?])\s+|\n", message)
    for sentence in sentences:
        if any(rx.search(sentence) for rx in CATEGORY_RE.get(category, [])):
            return sentence.strip()[:140]
    return message.strip()[:140] or None


def parse_lead_block(block: str) -> tuple[dict[str, str], str]:
    fields: dict[str, str] = {}
    message_lines: list[str] = []
    in_message = False
    for line in block.splitlines():
        if in_message:
            message_lines.append(line)
            continue
        if line.startswith("Message:"):
            in_message = True
            message_lines.append(line[len("Message:"):].strip())
            continue
        if ":" in line:
            key, value = line.split(":", 1)
            fields[key.replace("(form field)", "").strip().lower()] = value.strip()
    return fields, "\n".join(message_lines).strip()


class HeuristicModel(LLMClient):
    provider = "heuristic"

    def __init__(self, model: str = "rules-v1", usd_to_inr: float = 85.0):
        self.model = model
        self.usd_to_inr = usd_to_inr

    def qualify(self, block: str, today: date) -> dict:
        fields, message = parse_lead_block(block)
        form_blob = " ".join(f"{k} (form field): {v}" for k, v in fields.items() if k not in {"channel", "contact available"})
        full = f"{form_blob}\n{message}".strip()

        budget, monthly, budget_text = extract_budget(full, self.usd_to_inr)
        timeline_source = " ".join(v for k, v in fields.items() if "timeline" in k) + "\n" + message
        timeline_days, timeline_text = extract_timeline(timeline_source, today)
        category = detect_category(message, fields.get("service") or fields.get("what do you need"))
        dm, role = detect_decision_maker(message, fields.get("job title"))
        intent = detect_intent(message, category, budget is not None or budget_text is not None, timeline_days is not None)
        company = fields.get("company") or extract_company(message)
        location = fields.get("city") or extract_location(full)

        words = re.findall(r"[\w']+", message)
        # "Specific" = what + for whom / what purpose ("an app for our gym"), not just a category name
        # ("interested in app development").
        has_purpose = bool(re.search(r"\b(for|with|to|that|which|laga|ke liye)\b", message, re.I))
        specific = category not in ("none", "other") and (has_purpose and len(words) >= 5 or len(words) >= 10)
        language = "te-en" if TELUGU_RE.search(message) else "hi-en" if HINGLISH_RE.search(message) else "en"

        found = sum(x is not None for x in (budget or budget_text, timeline_days, company, location)) + (dm != "unknown") + specific
        confidence = 0.5 + 0.075 * found
        if language != "en":
            confidence -= 0.1
        if len(words) < 4:
            confidence = 0.35
        return {
            "need": summarise_need(message, category),
            "service_category": category,
            "need_is_specific": specific,
            "budget_inr": budget,
            "budget_is_monthly": monthly,
            "budget_text": budget_text,
            "timeline_days": timeline_days,
            "timeline_text": timeline_text,
            "decision_maker": dm,
            "role": (fields.get("job title") or role),
            "company": company,
            "location": location,
            "intent": intent,
            "language": language,
            "extraction_confidence": round(max(0.05, min(confidence, 0.95)), 2),
        }

    def complete(self, system: str, user: str, *, timeout: float) -> LLMResponse:
        started = time.perf_counter()
        block_match = LEAD_BLOCK_RE.search(user)
        today_match = TODAY_RE.search(user) or TODAY_RE.search(system)
        today = date.fromisoformat(today_match.group(1)) if today_match else date.today()
        result = self.qualify(block_match.group(1) if block_match else "", today)
        return LLMResponse(
            text=json.dumps(result, ensure_ascii=False),
            model=self.model,
            latency_ms=(time.perf_counter() - started) * 1000,
        )


__all__ = ["HeuristicModel", "extract_budget", "extract_timeline", "timedelta"]
