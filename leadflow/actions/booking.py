"""Consultation booking for Hot leads.

Slots come from configuration (the team's bookable hours), never from the
model, so the agent cannot promise availability that does not exist.
`SimulatedCalendar` stands in for Google Calendar / Microsoft Graph: it
records the booking and returns an id; a real adapter would create the
Google Meet or Teams event and return the join link.
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

IST = timezone(timedelta(hours=5, minutes=30))


def available_slots(now: datetime, slot_times: str, days_ahead: int, count: int = 3) -> list[str]:
    """Next `count` business-hour slots, starting tomorrow, skipping weekends."""
    times = [t.strip() for t in slot_times.split(",") if t.strip()]
    local = now.astimezone(IST)
    slots: list[str] = []
    day = local.date() + timedelta(days=1)
    checked = 0
    while len(slots) < count and checked < days_ahead + 7:
        if day.weekday() < 5:
            for t in times:
                hour, minute = (int(x) for x in t.split(":"))
                slot = datetime(day.year, day.month, day.day, hour, minute, tzinfo=IST)
                slots.append(slot.strftime("%a %d %b, %I:%M %p"))
                if len(slots) == count:
                    break
        day += timedelta(days=1)
        checked += 1
    return slots


_WORDS = {"first": 1, "second": 2, "third": 3, "1st": 1, "2nd": 2, "3rd": 3, "one": 1, "two": 2, "three": 3}


def parse_slot_choice(text: str) -> Optional[int]:
    """'2', 'option 2', 'slot #3', 'the first one works' -> slot number. None if unclear."""
    low = (text or "").strip().lower()
    m = re.match(r"^(?:slot|option|no\.?)?\s*#?\s*([1-3])\b", low)
    if m:
        return int(m.group(1))
    m = re.search(r"\b(?:slot|option)\s*#?\s*([1-3])\b", low)
    if m:
        return int(m.group(1))
    m = re.search(r"\b(first|second|third|1st|2nd|3rd)\b", low)
    if m and len(low) <= 60:
        return _WORDS[m.group(1)]
    return None


class SimulatedCalendar:
    def __init__(self, platform: str = "Google Meet"):
        self.platform = platform
        self.events: list[dict] = []

    def create_meeting(self, lead_id: str, slot: str) -> dict:
        event = {
            "id": "SIM-MEET-" + uuid.uuid4().hex[:8],
            "lead_id": lead_id,
            "slot": slot,
            "platform": self.platform,
            "join_link": None,  # a real adapter returns the Meet/Teams link here
        }
        self.events.append(event)
        return event
