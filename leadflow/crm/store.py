"""Step 3 - Store: a small CRM on SQLite.

Tables
------
leads         one row per real person (after de-duplication)
identities    (kind, value) -> lead_id; email / phone / instagram handle, normalised
events        processed webhook keys (idempotency)
inbound       every inbound message, sanitised, per lead
activities    status changes and notable events (the lead's history)
outbox        outbound messages with a UNIQUE idempotency key
meetings      consultations booked by the agent
handovers     work items for humans, with a summary
audit_log     input, model output, decision, action, model and prompt version (PII-masked)
error_queue   failed LLM calls, CRM writes and deliveries, for replay

SQLite keeps the project zero-setup; `crm/supabase_schema.sql` holds the same
schema for Postgres/Supabase. The repository is the only module that talks to
the database, so swapping the backend means re-implementing this class.
"""
from __future__ import annotations

import json
import random
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path
from typing import Any, Iterable, Optional

from ..guardrails import mask_obj
from .status import Status, check_transition

SCHEMA = """
CREATE TABLE IF NOT EXISTS leads (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    source TEXT NOT NULL,
    channels TEXT NOT NULL DEFAULT '[]',
    last_channel TEXT,
    name TEXT, email TEXT, phone TEXT, instagram_handle TEXT,
    company TEXT, location TEXT,
    form_fields TEXT NOT NULL DEFAULT '{}',
    need TEXT, service_category TEXT, budget_inr REAL, budget_is_monthly INTEGER,
    timeline_days INTEGER, decision_maker TEXT, intent TEXT,
    extracted TEXT,
    score TEXT, score_points INTEGER, reason TEXT, confidence REAL, signals TEXT,
    status TEXT NOT NULL,
    owner TEXT NOT NULL DEFAULT 'ai-agent',
    priority TEXT NOT NULL DEFAULT 'normal',
    last_route TEXT,
    flags TEXT NOT NULL DEFAULT '[]',
    clarification_asked INTEGER NOT NULL DEFAULT 0,
    clarification_asked_at TEXT,
    no_reply_scored INTEGER NOT NULL DEFAULT 0,
    messages_sent INTEGER NOT NULL DEFAULT 0,
    pending_slots TEXT,
    model TEXT, prompt_version TEXT, rubric_version TEXT,
    opted_out_at TEXT
);
CREATE TABLE IF NOT EXISTS identities (
    kind TEXT NOT NULL, value TEXT NOT NULL, lead_id TEXT NOT NULL REFERENCES leads(id),
    PRIMARY KEY (kind, value)
);
CREATE TABLE IF NOT EXISTS events (
    event_key TEXT PRIMARY KEY, lead_id TEXT, status TEXT NOT NULL,
    payload_hash TEXT, received_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS inbound (
    id INTEGER PRIMARY KEY AUTOINCREMENT, lead_id TEXT NOT NULL, event_key TEXT NOT NULL,
    channel TEXT NOT NULL, text TEXT NOT NULL, received_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS activities (
    id INTEGER PRIMARY KEY AUTOINCREMENT, lead_id TEXT NOT NULL, at TEXT NOT NULL,
    type TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS outbox (
    id TEXT PRIMARY KEY, lead_id TEXT NOT NULL, idempotency_key TEXT NOT NULL UNIQUE,
    channel TEXT NOT NULL, template_id TEXT NOT NULL, body TEXT NOT NULL,
    status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT,
    created_at TEXT NOT NULL, sent_at TEXT
);
CREATE TABLE IF NOT EXISTS meetings (
    id TEXT PRIMARY KEY, lead_id TEXT NOT NULL, slot TEXT NOT NULL, platform TEXT NOT NULL,
    status TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS handovers (
    id INTEGER PRIMARY KEY AUTOINCREMENT, lead_id TEXT NOT NULL, created_at TEXT NOT NULL,
    reason TEXT NOT NULL, priority TEXT NOT NULL, owner TEXT NOT NULL, summary TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open'
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, lead_id TEXT, event_key TEXT,
    step TEXT NOT NULL, input TEXT, output TEXT, decision TEXT, action TEXT,
    model TEXT, prompt_version TEXT, latency_ms REAL
);
CREATE TABLE IF NOT EXISTS error_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, kind TEXT NOT NULL,
    lead_id TEXT, event_key TEXT, error TEXT NOT NULL, payload TEXT,
    attempts INTEGER NOT NULL DEFAULT 0, resolved INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_leads_status ON leads(status);
CREATE INDEX IF NOT EXISTS idx_activities_lead ON activities(lead_id);
CREATE INDEX IF NOT EXISTS idx_inbound_lead ON inbound(lead_id);
"""

JSON_COLUMNS = {"channels", "form_fields", "extracted", "signals", "flags", "pending_slots"}


class CRMWriteError(Exception):
    pass


def _now_iso(clock=None) -> str:
    return (clock() if clock else datetime.now(timezone.utc)).isoformat()


def with_retry(method):
    """Retry a write on transient SQLite errors (and injected faults)."""

    @wraps(method)
    def wrapper(self: "Repository", *args, **kwargs):
        last: Optional[Exception] = None
        for attempt in range(1, self.max_attempts + 1):
            try:
                self._maybe_fail()
                return method(self, *args, **kwargs)
            except sqlite3.OperationalError as exc:
                last = exc
                self.retry_count += 1
                if self.retry_sleep:
                    time.sleep(0.05 * attempt)
        raise CRMWriteError(f"{method.__name__} failed after {self.max_attempts} attempts: {last}")

    return wrapper


class Repository:
    def __init__(
        self,
        db_path: str = ":memory:",
        *,
        clock=None,
        max_attempts: int = 3,
        retry_sleep: bool = True,
        write_failure_rate: float = 0.0,
        seed: int = 11,
    ):
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(db_path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL" if db_path != ":memory:" else "PRAGMA journal_mode=MEMORY")
        self.conn.executescript(SCHEMA)
        self._lock = threading.RLock()
        self.clock = clock
        self.max_attempts = max_attempts
        self.retry_sleep = retry_sleep
        self.write_failure_rate = write_failure_rate
        self._rng = random.Random(seed)
        self.retry_count = 0
        self.injected_failures = 0

    # ------------------------------------------------------------------ utils
    def _maybe_fail(self) -> None:
        if self.write_failure_rate and self._rng.random() < self.write_failure_rate:
            self.injected_failures += 1
            raise sqlite3.OperationalError("[injected] simulated CRM write failure")

    @contextmanager
    def tx(self):
        with self._lock:
            self.conn.execute("BEGIN")
            try:
                yield self.conn
                self.conn.execute("COMMIT")
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    def now(self) -> str:
        return _now_iso(self.clock)

    @staticmethod
    def _row_to_dict(row: Optional[sqlite3.Row]) -> Optional[dict]:
        if row is None:
            return None
        data = dict(row)
        for key in JSON_COLUMNS & data.keys():
            if data[key] is not None:
                data[key] = json.loads(data[key])
        return data

    # ----------------------------------------------------------------- events
    def get_event(self, event_key: str) -> Optional[dict]:
        row = self.conn.execute("SELECT * FROM events WHERE event_key = ?", (event_key,)).fetchone()
        return dict(row) if row else None

    @with_retry
    def mark_event(self, event_key: str, status: str, lead_id: Optional[str] = None, payload_hash: str = "") -> None:
        now = self.now()
        with self.tx() as c:
            c.execute(
                """INSERT INTO events(event_key, lead_id, status, payload_hash, received_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(event_key) DO UPDATE SET status=excluded.status,
                   lead_id=COALESCE(excluded.lead_id, events.lead_id), updated_at=excluded.updated_at""",
                (event_key, lead_id, status, payload_hash, now, now),
            )

    # ------------------------------------------------------------------ leads
    def find_lead_by_identities(self, identities: Iterable[tuple[str, Optional[str]]]) -> Optional[str]:
        matches: list[tuple[str, str]] = []
        for kind, value in identities:
            if not value:
                continue
            row = self.conn.execute(
                "SELECT i.lead_id, l.created_at FROM identities i JOIN leads l ON l.id = i.lead_id "
                "WHERE i.kind = ? AND i.value = ?",
                (kind, value),
            ).fetchone()
            if row:
                matches.append((row["created_at"], row["lead_id"]))
        return sorted(matches)[0][1] if matches else None

    @with_retry
    def upsert_lead_from_event(self, lead, identities: list[tuple[str, Optional[str]]], sanitized_text: str) -> tuple[str, bool]:
        """Create the lead or merge the event into the existing one. One transaction."""
        now = self.now()
        event_fields = dict(lead.form_fields)
        if lead.company:
            event_fields["company"] = lead.company
        with self.tx() as c:
            # Identity lookup inside the transaction so two concurrent events cannot both create the lead.
            existing_id = self.find_lead_by_identities(identities)
            if existing_id is None:
                lead_id = "L-" + uuid.uuid4().hex[:10]
                c.execute(
                    """INSERT INTO leads(id, created_at, updated_at, source, channels, last_channel, name, email,
                       phone, instagram_handle, company, form_fields, status)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        lead_id, now, now, lead.source.value, json.dumps([lead.channel]), lead.channel, lead.name,
                        lead.email, lead.phone, lead.instagram_handle, lead.company,
                        json.dumps(event_fields), Status.NEW.value,
                    ),
                )
                c.execute(
                    "INSERT INTO activities(lead_id, at, type, detail) VALUES (?,?,?,?)",
                    (lead_id, now, "created", json.dumps({"source": lead.source.value, "channel": lead.channel})),
                )
                is_new = True
            else:
                lead_id = existing_id
                row = self._row_to_dict(c.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone())
                channels = row["channels"]
                if lead.channel not in channels:
                    channels.append(lead.channel)
                form_fields = {**row["form_fields"], **event_fields}
                c.execute(
                    """UPDATE leads SET updated_at=?, channels=?, last_channel=?, name=COALESCE(name, ?),
                       email=COALESCE(email, ?), phone=COALESCE(phone, ?),
                       instagram_handle=COALESCE(instagram_handle, ?), company=COALESCE(?, company),
                       form_fields=? WHERE id=?""",
                    (
                        now, json.dumps(channels), lead.channel, lead.name, lead.email, lead.phone,
                        lead.instagram_handle, lead.company, json.dumps(form_fields), lead_id,
                    ),
                )
                c.execute(
                    "INSERT INTO activities(lead_id, at, type, detail) VALUES (?,?,?,?)",
                    (lead_id, now, "merged_event", json.dumps({"channel": lead.channel, "event_key": lead.event_key})),
                )
                is_new = False
            for kind, value in identities:
                if value:
                    c.execute(
                        "INSERT OR IGNORE INTO identities(kind, value, lead_id) VALUES (?,?,?)", (kind, value, lead_id)
                    )
            # A replayed (previously failed) event must not duplicate the lead's message history.
            c.execute(
                """INSERT INTO inbound(lead_id, event_key, channel, text, received_at)
                   SELECT ?,?,?,?,? WHERE NOT EXISTS (SELECT 1 FROM inbound WHERE event_key = ?)""",
                (lead_id, lead.event_key, lead.channel, sanitized_text, lead.received_at.isoformat(), lead.event_key),
            )
            c.execute(
                """INSERT INTO events(event_key, lead_id, status, payload_hash, received_at, updated_at)
                   VALUES (?,?,?,?,?,?) ON CONFLICT(event_key) DO UPDATE SET status='processing',
                   lead_id=excluded.lead_id, updated_at=excluded.updated_at""",
                (lead.event_key, lead_id, "processing", lead.payload_hash, now, now),
            )
        return lead_id, is_new

    def get_lead(self, lead_id: str) -> Optional[dict]:
        return self._row_to_dict(self.conn.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone())

    def list_leads(self) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM leads ORDER BY created_at").fetchall()
        return [self._row_to_dict(r) for r in rows]

    def inbound_texts(self, lead_id: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT channel, text, received_at FROM inbound WHERE lead_id = ? ORDER BY id", (lead_id,)
        ).fetchall()
        return [dict(r) for r in rows]

    @with_retry
    def update_lead(self, lead_id: str, **fields: Any) -> None:
        if not fields:
            return
        fields["updated_at"] = self.now()
        cols, vals = [], []
        for key, value in fields.items():
            cols.append(f"{key} = ?")
            vals.append(json.dumps(value) if key in JSON_COLUMNS and value is not None else value)
        with self.tx() as c:
            c.execute(f"UPDATE leads SET {', '.join(cols)} WHERE id = ?", (*vals, lead_id))

    @with_retry
    def transition(self, lead_id: str, new_status: str, why: str = "", **extra_fields: Any) -> None:
        """Validated status change + history entry (+ optional field updates), atomically."""
        with self.tx() as c:
            row = c.execute("SELECT status FROM leads WHERE id = ?", (lead_id,)).fetchone()
            current = row["status"]
            check_transition(current, new_status)
            if current == new_status and not extra_fields:
                return
            now = self.now()
            sets = ["status = ?", "updated_at = ?"]
            vals: list[Any] = [new_status, now]
            for key, value in extra_fields.items():
                sets.append(f"{key} = ?")
                vals.append(json.dumps(value) if key in JSON_COLUMNS and value is not None else value)
            c.execute(f"UPDATE leads SET {', '.join(sets)} WHERE id = ?", (*vals, lead_id))
            if current != new_status:
                c.execute(
                    "INSERT INTO activities(lead_id, at, type, detail) VALUES (?,?,?,?)",
                    (lead_id, now, "status_change", json.dumps({"from": current, "to": new_status, "reason": why})),
                )

    @with_retry
    def add_activity(self, lead_id: str, type_: str, detail: Optional[dict] = None) -> None:
        with self.tx() as c:
            c.execute(
                "INSERT INTO activities(lead_id, at, type, detail) VALUES (?,?,?,?)",
                (lead_id, self.now(), type_, json.dumps(mask_obj(detail or {}))),
            )

    def activities(self, lead_id: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT at, type, detail FROM activities WHERE lead_id = ? ORDER BY id", (lead_id,)
        ).fetchall()
        return [{"at": r["at"], "type": r["type"], "detail": json.loads(r["detail"])} for r in rows]

    # ----------------------------------------------------------------- outbox
    def get_message_by_key(self, key: str) -> Optional[dict]:
        row = self.conn.execute("SELECT * FROM outbox WHERE idempotency_key = ?", (key,)).fetchone()
        return dict(row) if row else None

    @with_retry
    def enqueue_message(self, lead_id: str, key: str, channel: str, template_id: str, body: str) -> str:
        msg_id = "M-" + uuid.uuid4().hex[:10]
        with self.tx() as c:
            c.execute(
                """INSERT INTO outbox(id, lead_id, idempotency_key, channel, template_id, body, status, created_at)
                   VALUES (?,?,?,?,?,?, 'queued', ?)""",
                (msg_id, lead_id, key, channel, template_id, body, self.now()),
            )
        return msg_id

    @with_retry
    def mark_message(self, msg_id: str, status: str, attempts: int, error: Optional[str] = None) -> None:
        with self.tx() as c:
            c.execute(
                "UPDATE outbox SET status=?, attempts=?, last_error=?, sent_at=CASE WHEN ?='sent' THEN ? ELSE sent_at END WHERE id=?",
                (status, attempts, error, status, self.now(), msg_id),
            )
            if status == "sent":
                lead_id = c.execute("SELECT lead_id FROM outbox WHERE id=?", (msg_id,)).fetchone()["lead_id"]
                c.execute("UPDATE leads SET messages_sent = messages_sent + 1 WHERE id = ?", (lead_id,))

    def messages(self, lead_id: Optional[str] = None) -> list[dict]:
        if lead_id:
            rows = self.conn.execute("SELECT * FROM outbox WHERE lead_id=? ORDER BY created_at", (lead_id,)).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM outbox ORDER BY created_at").fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------- meetings/handover
    @with_retry
    def add_meeting(self, lead_id: str, meeting_id: str, slot: str, platform: str) -> None:
        with self.tx() as c:
            c.execute(
                "INSERT INTO meetings(id, lead_id, slot, platform, status, created_at) VALUES (?,?,?,?, 'booked', ?)",
                (meeting_id, lead_id, slot, platform, self.now()),
            )

    @with_retry
    def add_handover(self, lead_id: str, reason: str, priority: str, owner: str, summary: str) -> None:
        with self.tx() as c:
            c.execute(
                "INSERT INTO handovers(lead_id, created_at, reason, priority, owner, summary) VALUES (?,?,?,?,?,?)",
                (lead_id, self.now(), reason, priority, owner, summary),
            )

    def handovers(self) -> list[dict]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM handovers ORDER BY id").fetchall()]

    def meetings(self) -> list[dict]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM meetings ORDER BY created_at").fetchall()]

    # ------------------------------------------------------------ audit/errors
    def audit(
        self,
        *,
        step: str,
        lead_id: Optional[str] = None,
        event_key: Optional[str] = None,
        input: Any = None,
        output: Any = None,
        decision: Any = None,
        action: Any = None,
        model: Optional[str] = None,
        prompt_version: Optional[str] = None,
        latency_ms: Optional[float] = None,
    ) -> None:
        """Append-only audit trail. Everything is PII-masked before it is written.

        Audit writes are best-effort: a failing audit insert must not block the lead,
        so errors here are swallowed after one retry and counted.
        """
        def enc(v):
            if v is None:
                return None
            return json.dumps(mask_obj(v), ensure_ascii=False, default=str)

        for _ in range(2):
            try:
                with self.tx() as c:
                    c.execute(
                        """INSERT INTO audit_log(at, lead_id, event_key, step, input, output, decision, action, model,
                           prompt_version, latency_ms) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                        (self.now(), lead_id, event_key, step, enc(input), enc(output), enc(decision), enc(action),
                         model, prompt_version, latency_ms),
                    )
                return
            except sqlite3.OperationalError:
                self.retry_count += 1

    def audit_entries(self, lead_id: Optional[str] = None) -> list[dict]:
        if lead_id:
            rows = self.conn.execute("SELECT * FROM audit_log WHERE lead_id=? ORDER BY id", (lead_id,)).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM audit_log ORDER BY id").fetchall()
        return [dict(r) for r in rows]

    def add_error(self, kind: str, error: str, *, lead_id: Optional[str] = None, event_key: Optional[str] = None,
                  payload: Any = None, attempts: int = 0) -> None:
        try:
            with self.tx() as c:
                c.execute(
                    "INSERT INTO error_queue(at, kind, lead_id, event_key, error, payload, attempts) VALUES (?,?,?,?,?,?,?)",
                    (self.now(), kind, lead_id, event_key, error[:500],
                     json.dumps(payload, ensure_ascii=False, default=str) if payload is not None else None, attempts),
                )
        except sqlite3.OperationalError:
            pass  # the caller also writes the dead-letter file

    def errors(self, unresolved_only: bool = True) -> list[dict]:
        sql = "SELECT * FROM error_queue" + (" WHERE resolved = 0" if unresolved_only else "") + " ORDER BY id"
        return [dict(r) for r in self.conn.execute(sql).fetchall()]

    def resolve_error(self, error_id: int) -> None:
        with self.tx() as c:
            c.execute("UPDATE error_queue SET resolved = 1 WHERE id = ?", (error_id,))

    def leads_awaiting_reply(self) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM leads WHERE status = ?", (Status.AWAITING_REPLY.value,)).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def stats(self) -> dict:
        by_status = {r[0]: r[1] for r in self.conn.execute("SELECT status, COUNT(*) FROM leads GROUP BY status")}
        by_score = {r[0]: r[1] for r in self.conn.execute("SELECT score, COUNT(*) FROM leads GROUP BY score")}
        return {
            "leads": sum(by_status.values()),
            "by_status": by_status,
            "by_score": by_score,
            "messages_sent": self.conn.execute("SELECT COUNT(*) FROM outbox WHERE status='sent'").fetchone()[0],
            "open_handovers": self.conn.execute("SELECT COUNT(*) FROM handovers WHERE status='open'").fetchone()[0],
            "errors_open": self.conn.execute("SELECT COUNT(*) FROM error_queue WHERE resolved=0").fetchone()[0],
        }
