# Reflection

**Limitations.** The 40 synthetic scenarios were written by one person, so one case is 2.5 points and the
offline extractor's clean-set score is inflated by construction. The hosted model (`gpt-oss-120b`, prompt v2)
reached 97.5% with 100% hot recall, but on synthetic text; real enquiries labelled by sales are the real test.
Instagram, delivery and the calendar are simulated behind adapters (Meta business approval takes longer than
48 hours), though the webhook format and signature check follow Meta's. Identity resolution is exact-match,
so the same person with a new email needs a human-confirmed merge. The first hosted run exposed a silent
failure: every schema field has a default, so a wrapped reply looked like an empty lead. The validator now
rejects that. C7 is left unfixed to keep the holdout honest.

**Cost and latency.** One LLM call per inbound message, with contacts redacted first: **$0.0004 per lead
(₹0.03)** on `gpt-oss-120b`, retries included. Scoring, routing and CRM work take milliseconds. The measured
8.7 s per lead is free-tier wall time, mostly spacing and rate-limit waits; in production the webhook is
acknowledged at once and qualification runs on a queue. The binding constraint was the free tier's daily
request cap, so production needs a paid tier; when a quota runs out the pipeline now falls back to the
offline extractor at once instead of waiting.

**What I would do next.**

1. Run prompt v2 on the cheaper `gpt-oss-20b`, then label 100+ anonymised real enquiries with a second labeller.
2. Feed sales outcomes back into the rubric weights, gated by the hot-recall regression test.
3. Replace the simulated adapters: Supabase, Calendar/Graph for Meet or Teams links, WhatsApp, Meta Graph API.
4. Export the audit log as Langfuse/OpenTelemetry traces, with alerts on error-queue depth and handover rate.

**How AI assistants were used:** see the README section "Use of AI coding assistants".
