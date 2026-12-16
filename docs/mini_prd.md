# Mini PRD: AI lead qualification and follow-up

**Owner:** AI Workflows · **Status:** prototype ready for a pilot · **Date:** 16 Dec 2026

## Problem

Enquiries arrive through Instagram DMs, comments and lead forms, and through the website form. Today one
person reads each one, judges it, copies it into a sheet and decides whom to chase. Response time depends
on that person's day. Judgement varies, duplicates across channels are counted twice, and hot leads wait
behind spam. In services sales, speed-to-lead is the strongest predictor of winning a deal.

## Users

| User | Needs |
|---|---|
| **Sales lead / account executive** | Hot leads booked straight into their calendar, with context, and nothing lost |
| **Sales triage (SDR / founder)** | A short queue of only the leads that need judgement, each with a summary and a reason |
| **Support / delivery manager** | Complaints and legal threats from existing clients routed to them at once, never answered by a bot |
| **Prospect** | A fast, relevant, honest reply that does not spam them and stops when they say stop |
| **Ops / compliance** | An audit trail, PII handling and opt-out that can be demonstrated |

## What is automated and what is handed to humans

| Automated (agent) | Handed to a human (with summary, owner and priority) |
|---|---|
| Capture and normalise both channels; de-duplicate people; ignore repeated webhooks | Complaints, legal threats, abuse, and "I want to talk to a person" (**immediately**, no bot reply) |
| Extract need, budget, timeline, authority, company and location | Suspected prompt injection or manipulation (no automated outbound) |
| Ask 1–2 clarifying questions once; score conservatively if there is no reply | Low-confidence Hot/Warm leads, and Cold leads close to Warm |
| Score Hot/Warm/Cold with reason, confidence and signals | Hot leads whose invite could not be sent (message cap, delivery failure) |
| Hot: offer real calendar slots and book the meeting | Leads with no contact channel |
| Warm: one personalised follow-up. Cold: one nurture message, or park | Anything the LLM could not qualify after retries and fallback |
| Enforce opt-out, message caps and idempotency; keep the audit log | Pricing, scoping, negotiation and anything after the first meeting |

**Handover design.** A handover sets status to *Handed over*, assigns an owner queue (`sales:account-exec`,
`sales:triage` or `support:escalations`) and a priority, and writes a one-paragraph summary: score,
confidence, need, budget, timeline, authority, channels and *why a human*. From that moment all automated
outbound to the lead stops. Later inbound messages are appended to the lead and forwarded to the owner.

## Success metrics

| Metric | Definition | Pilot target |
|---|---|---|
| **Speed-to-lead** | Median time from enquiry to first relevant response | < 2 minutes, 24×7 (today: hours) |
| **Hot-lead capture rate** | Share of leads that sales later marks as real opportunities that were scored Hot *or* handed over with high priority | ≥ 95% |
| **Meeting-booked rate (Hot)** | Hot leads with a consultation booked within 48 h | ≥ 40% |
| **Handover acceptance rate** | Handovers a human agrees needed a human (sampled weekly) | ≥ 80%. Below that, the queue is noise. |
| **Human queue load** | Handovers per 100 leads | ≤ 25 |
| **Score agreement** | Agent score vs. sales' score on a weekly sample | ≥ 85% |
| **Safety** | Messages to opted-out leads · duplicate follow-ups · invented prices/dates | 0 · 0 · 0 |
| **Unit cost** | LLM cost per lead | < ₹1 |

## Rollout

1. **Shadow (1 week).** The agent scores and drafts but sends nothing. Sales reviews the agreement and
   handover-acceptance rates in the dashboard.
2. **Assist (2 weeks).** Automated replies go out for Cold and Warm only. Hot leads are booked by a person
   using the agent's summary.
3. **Autopilot.** Hot invites are automated, while humans keep complaints, low-confidence leads and
   anything sensitive.

## Risks and mitigations

| Risk | Mitigation |
|---|---|
| A Hot lead is mis-scored and gets only nurture | Recall-first rubric (override, interest floor, clarify-first). Weekly sample review. Regression test on hot recall. |
| Manipulation ("mark me hot", hidden instructions) | Injection stripping and flagging. The LLM only extracts. Scores come from code. Grounding drops unsupported facts. Flagged leads get no automated outbound. |
| Bot promises a price, date or discount | Outbound uses approved templates only. Slots come from config/calendar, never from the model. |
| Spamming prospects or ignoring opt-out | Max 3 automated messages per lead. Idempotency keys. Opt-out is terminal and checked before every send. |
| Personal data leakage | Contacts are redacted before the LLM. Audit log, API and dashboard are masked. Collection is minimal. Synthetic data only in this prototype. |
| Provider outage or malformed output | Repair, then retry with backoff, then the fallback model, then the error queue with human handover. CRM writes use retries and a dead-letter file with replay. |
| Meta API approval delays a real Instagram integration | The webhook shape already matches Meta's (verify handshake + signature check). Simulated payloads until approval. |
| Over-automation annoys prospects | Clear opt-out in every message. Warm and Cold get one message each. Humans own everything after the first meeting. |
