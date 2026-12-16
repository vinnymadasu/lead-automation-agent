"""Lead status flow, enforced in code (never in a prompt).

    NEW -> QUALIFYING -> AWAITING_REPLY -> QUALIFYING (reply) / SCORED (timeout)
                      -> SCORED -> FOLLOW_UP_SENT -> MEETING_BOOKED -> CLOSED
                                -> NURTURE
                                -> HANDED_OVER -> CLOSED
                                -> CLOSED (parked)
    any active state -> OPTED_OUT (terminal) | HANDED_OVER (sensitive / failure)
"""
from __future__ import annotations

from enum import Enum


class Status(str, Enum):
    NEW = "new"
    QUALIFYING = "qualifying"
    AWAITING_REPLY = "awaiting_reply"
    SCORED = "scored"
    FOLLOW_UP_SENT = "follow_up_sent"
    MEETING_BOOKED = "meeting_booked"
    NURTURE = "nurture"
    HANDED_OVER = "handed_over"
    CLOSED = "closed"
    OPTED_OUT = "opted_out"


_ACTIVE_EXITS = {Status.HANDED_OVER, Status.OPTED_OUT}

ALLOWED_TRANSITIONS: dict[Status, set[Status]] = {
    Status.NEW: {Status.QUALIFYING} | _ACTIVE_EXITS,
    Status.QUALIFYING: {Status.AWAITING_REPLY, Status.SCORED} | _ACTIVE_EXITS,
    Status.AWAITING_REPLY: {Status.QUALIFYING, Status.SCORED} | _ACTIVE_EXITS,
    Status.SCORED: {Status.FOLLOW_UP_SENT, Status.NURTURE, Status.CLOSED, Status.QUALIFYING} | _ACTIVE_EXITS,
    Status.FOLLOW_UP_SENT: {Status.MEETING_BOOKED, Status.QUALIFYING, Status.CLOSED} | _ACTIVE_EXITS,
    Status.NURTURE: {Status.QUALIFYING, Status.CLOSED} | _ACTIVE_EXITS,
    Status.MEETING_BOOKED: {Status.CLOSED, Status.QUALIFYING} | _ACTIVE_EXITS,
    Status.HANDED_OVER: {Status.CLOSED, Status.OPTED_OUT},
    Status.CLOSED: {Status.QUALIFYING, Status.OPTED_OUT},
    Status.OPTED_OUT: set(),
}


class InvalidTransition(Exception):
    pass


def check_transition(current: str, new: str) -> None:
    cur, nxt = Status(current), Status(new)
    if cur == nxt:
        return
    if nxt not in ALLOWED_TRANSITIONS[cur]:
        raise InvalidTransition(f"Illegal status change {cur.value} -> {nxt.value}")


def is_automation_allowed(status: str) -> bool:
    """Automated outbound messages are never sent once a human owns the lead or it opted out."""
    return Status(status) not in {Status.HANDED_OVER, Status.OPTED_OUT}
