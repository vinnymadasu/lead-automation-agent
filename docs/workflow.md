# Workflow diagram

![Workflow](workflow.png)

Source: [`workflow.mmd`](workflow.mmd) (Mermaid). [`workflow.svg`](workflow.svg) is the vector version.
Regenerate with `mmdc -i docs/workflow.mmd -o docs/workflow.png -w 1600 -b white -s 2`.

## Reading the diagram

| Stage | Code | AI or code? |
|---|---|---|
| 1 · Capture: Instagram DM, comment and lead-form webhooks, website form | `leadflow/capture.py`, `leadflow/server.py` | code |
| Idempotency: event key = provider id, or a hash of the payload | `crm/store.py` `events` table | code |
| Guardrails: injection stripping, sensitive-case and opt-out detection | `leadflow/guardrails.py` | code |
| 3 · Store: identity resolution (email, E.164 phone, IG handle), CRM upsert, history | `leadflow/crm/store.py` | code |
| 2 · Qualify: schema-validated extraction with repair, retry and fallback, plus a grounding check | `leadflow/qualify.py`, `leadflow/llm/*` | **LLM** |
| 4 · Score: rubric v2 producing Hot/Warm/Cold, reason, confidence and signals | `leadflow/scoring.py` | code |
| 5 · Route and act: clarify, book, follow up, nurture, park or hand over | `leadflow/actions/router.py`, `pipeline.py` | code |
| Outbound guard: opt-out, human-owned, message cap, idempotency key, retries | `leadflow/actions/delivery.py` | code |
| Failure paths: error queue, dead-letter file and replay, human handover | `pipeline.py`, `cli.py replay` | code |
| Audit: input, model output, decision, action, model and prompt version, PII-masked | `audit_log` table | code |

## Status flow (enforced in `leadflow/crm/status.py`)

```mermaid
stateDiagram-v2
    [*] --> new
    new --> qualifying
    qualifying --> awaiting_reply: missing info, ask once
    awaiting_reply --> qualifying: lead replies
    awaiting_reply --> scored: 24 h, no reply
    qualifying --> scored
    scored --> follow_up_sent: Hot invite / Warm follow-up
    scored --> nurture: Cold prospect
    scored --> closed: parked
    follow_up_sent --> meeting_booked: picks a slot
    follow_up_sent --> qualifying: new info
    nurture --> qualifying: writes again
    scored --> handed_over
    qualifying --> handed_over: sensitive or LLM failed
    follow_up_sent --> handed_over
    meeting_booked --> closed
    handed_over --> closed
    new --> opted_out
    follow_up_sent --> opted_out
    nurture --> opted_out
    handed_over --> opted_out
    opted_out --> [*]
```

Any active state can move to `handed_over` or `opted_out`. `opted_out` is terminal. An illegal change,
for example `opted_out → follow_up_sent`, raises `InvalidTransition`. Tests cover both legal and illegal moves.
