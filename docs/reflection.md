# Reflection

**Limitations.** The evaluation set has 40 synthetic scenarios written by one person, so a single case is
2.5 accuracy points, and the offline extractor's near-perfect clean-set score is inflated by construction.
The typo-perturbation run shows its real brittleness. The holdout split (12 cases) and the stress runs reduce
the bias but do not remove it. The real test is the hosted-LLM rows plus a sample of anonymised real enquiries
labelled by sales. Instagram, email/WhatsApp delivery and the calendar are simulated behind adapters, because
Meta business approval is not available in 48 hours. The webhook shape, verify handshake and signature check
already follow Meta's format. Identity resolution uses exact email, phone and handle matches. Fuzzy matching
(same name and company, different email) is not handled and would need a human-confirmed merge. One known
routing issue (C7, a rule-based Cold sent to human review) is documented and deliberately left unfixed
to keep the holdout honest.

**Cost and latency.** Only one LLM call is made per inbound message. The prompt is about 1.5k tokens and the
output about 150, and contacts are redacted, which saves tokens. On a small model (gpt-oss-20b) that is a fraction of a
paisa per lead. On a large one (gpt-oss-120b) it is still well under ₹1. Exact figures come from provider `usage` via
`--with-llm`. Scoring, routing and CRM work take milliseconds. Latency is dominated by the LLM call (typically
a second or two on fast hosted inference, a little more for reasoning models) and by rate-limit backoff on free tiers. Webhooks should be
acknowledged immediately and processed on a queue in production.

**What I would do next.**

1. Run the LLM comparison and pick the model. Then add a second labeller and 100+ anonymised real
   enquiries, and report agreement (κ) as well as accuracy.
2. Close the feedback loop: sales marks outcomes (won, no-show, bad lead) in the CRM, and a weekly job
   re-fits rubric weights and thresholds against those outcomes, gated by the hot-recall regression test.
3. Add real adapters: Supabase (schema in `leadflow/crm/supabase_schema.sql`), Google Calendar or Microsoft
   Graph for Meet/Teams links, the WhatsApp Business sandbox, and the Meta Graph API once approved.
4. Add observability: export audit-log steps as Langfuse/OpenTelemetry traces, with alerts on error-queue
   depth, handover rate and the share of Hot leads.
5. Bypass the low-confidence gate for rule-based Cold (C7), and add fuzzy identity matching with a
   human-confirmed merge.

**How AI assistants were used.** See the README section "Use of AI coding assistants".
