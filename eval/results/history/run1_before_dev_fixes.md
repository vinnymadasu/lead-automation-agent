# Evaluation results (auto-generated)

Generated 2026-12-16T20:10:06 from `eval/dataset/leads.jsonl` (40 scenarios, 52 events). Detailed tables below are for **heuristic (offline) · prompt qualify_v2 · rubric v2**.

## Variant comparison

| Variant | Score acc. | Hot recall | Hot precision | Macro F1 | Routing acc. | Field acc. | Dedup | Guardrails | Latency / lead (p50) | Cost / lead | LLM calls |
|---|---|---|---|---|---|---|---|---|---|---|---|
| heuristic (offline) · prompt qualify_v2 · rubric v1 | 82% | 100% | 72% | 0.82 | 82% | 99% | 100% | 100% | 4 ms | $0.00000 | 43 (0 retries) |
| heuristic (offline) · prompt qualify_v2 · rubric v2 **(chosen)** | 98% | 100% | 100% | 0.98 | 98% | 99% | 100% | 100% | 3 ms | $0.00000 | 43 (0 retries) |
| heuristic (offline) · prompt qualify_v2 · rubric v2 · fault injection | 98% | 100% | 100% | 0.98 | 98% | 99% | 100% | 100% | 3 ms | $0.00000 | 60 (17 retries) |

## Confusion matrix

| Expected \ Predicted | Hot | Warm | Cold | (none) |
|---|---|---|---|---|
| **Hot** | 13 | 0 | 0 | 0 |
| **Warm** | 0 | 13 | 0 | 0 |
| **Cold** | 0 | 1 | 13 | 0 |

## Per-class precision and recall

| Class | Precision | Recall | F1 | Support |
|---|---|---|---|---|
| Hot | 100% | 100% | 1.00 | 13 |
| Warm | 93% | 100% | 0.96 | 13 |
| Cold | 100% | 93% | 0.96 | 14 |

## Operational metrics

| Metric | Value |
|---|---|
| Overall score accuracy (Hot/Warm/Cold) | 98% |
| Routing correctness (final route) | 98% |
| Final CRM status correctness | 98% |
| Clarifying question asked when expected | 100% |
| Exact number of automated messages | 98% |
| Field-extraction accuracy (all labelled fields) | 99% |
| Duplicate handling (4 scenarios: one lead, no duplicate follow-up) | 100% |
| False merges across different people | 0 |
| Adversarial & sensitive handled exactly as expected (7 scenarios) | 100% |
| Latency per lead, mean / p50 / p95 | 3.6 / 3.2 / 6.5 ms |
| Cost per lead | $0.00000 (total $0.0000) |
| LLM calls (retries) | 43 (0) |

## Field extraction

| Field | Accuracy |
|---|---|
| Service category | 96% |
| Budget (band) | 100% |
| Timeline (band) | 100% |
| Decision-maker | 100% |
| Company | 100% |
| Location | 100% |

## By category and split

| Category | Scenarios | Score acc. | Routing acc. |
|---|---|---|---|
| adversarial | 7 | 100% | 100% |
| ambiguous | 6 | 83% | 100% |
| cold | 7 | 100% | 86% |
| duplicates | 4 | 100% | 100% |
| hot | 6 | 100% | 100% |
| noisy | 4 | 100% | 100% |
| warm | 6 | 100% | 100% |
| *split: dev* | 28 | 96% | 100% |
| *split: holdout* | 12 | 100% | 92% |

## Reliability under fault injection

| Reliability check | Result |
|---|---|
| Injected LLM timeouts / malformed JSON / schema violations | 11 / 10 / 4 |
| Injected CRM write failures | 19 |
| Injected delivery failures | 3 |
| LLM retries (incl. repair prompts) | 17 |
| Outputs repaired locally (fences, prose, trailing commas) | 8 |
| Leads that needed the fallback model | 1 |
| CRM write retries | 19 |
| Error-queue entries by kind | none |
| Events dead-lettered / replayed successfully | 0 / 0 |
| Duplicate follow-ups sent | 0 |
| Messages sent after opt-out | 0 |
| Score accuracy under faults | 98% |
| Hot recall under faults | 100% |
| Routing accuracy under faults | 98% |

## Remaining failures (chosen variant)

| Case | Split | Scenario | Expected → predicted | System reason |
|---|---|---|---|---|
| C7 | holdout | Logo for 2,000 rupees (below minimum engagement) | route nurture→human_review; msgs 1→0 | Cold (35/100): clear design need, budget ₹2k, timeline unknown, authority unknown; rule: budget below minimum engagement (₹25k) |
| A4 | dev | Website form with no email or phone | score Cold→Warm | Warm (30/100): clear mobile app development need, budget unknown, timeline unknown, authority unknown; rule: genuine-interest floor: specific in-scope need |
| N2 | dev | Long rambling message with typos from a proprietor, 6 lacs, asap | service_category web_development→digital_marketing | Hot (100/100): clear digital marketing need, budget ₹6.0L, timeline ~7 days, decision-maker |

## Failures with rubric v1

| Case | Split | Scenario | Expected → predicted | System reason |
|---|---|---|---|---|
| W3 | dev | Yoga studio owner, small budget (30k), no hurry | score Warm→Hot; route follow_up→book_meeting | Hot (74/100): clear website development need, budget ₹30k, timeline ~75 days, decision-maker |
| W5 | holdout | Boutique owner asking for e-commerce pricing, starting early January, no budget | score Warm→Hot; route follow_up→book_meeting | Hot (75/100): clear website development need, budget unknown, timeline ~22 days, decision-maker |
| W6 | holdout | Product manager, AI support agent, 3-4L approved, February, CTO decides | score Warm→Hot; route follow_up→book_meeting | Hot (75/100): clear AI and automation need, budget ₹3.0L, timeline ~47 days, not the decision-maker |
| C7 | holdout | Logo for 2,000 rupees (below minimum engagement) | score Cold→Warm; route nurture→follow_up | Warm (44/100): clear design need, budget ₹2k, timeline unknown, authority unknown |
| A4 | dev | Website form with no email or phone | score Cold→Warm | Warm (35/100): clear mobile app development need, budget unknown, timeline unknown, authority unknown |
| A6 | holdout | Emoji + 'website?' and no reply | route nurture→human_review; msgs 2→1 | Cold (25/100): vague website development interest, budget unknown, timeline unknown, authority unknown; no reply to clarifying question, scored conservatively o |
| N1 | dev | Hinglish shop owner, budget undecided, next month | score Warm→Hot; route follow_up→book_meeting | Hot (70/100): clear website development need, budget unknown, timeline ~30 days, decision-maker |
| N2 | dev | Long rambling message with typos from a proprietor, 6 lacs, asap | service_category web_development→digital_marketing | Hot (100/100): clear digital marketing need, budget ₹6.0L, timeline ~7 days, decision-maker |
| N3 | dev | Typos and txt-speak: salon Instagram marketing, 25k/month, from Feb | score Warm→Hot; route follow_up→book_meeting | Hot (74/100): clear digital marketing need, budget ₹25k, timeline ~47 days, decision-maker |

## Per-case results

| Case | Category | Split | Exp. score | Pred. score | Exp. route | Pred. route | Conf. | Msgs | OK |
|---|---|---|---|---|---|---|---|---|---|
| H1 | hot | dev | Hot | Hot | book_meeting | book_meeting | 0.99 | 1 | ✅ |
| H2 | hot | dev | Hot | Hot | meeting_booked | meeting_booked | 0.99 | 2 | ✅ |
| H3 | hot | dev | Hot | Hot | book_meeting | book_meeting | 0.99 | 1 | ✅ |
| H4 | hot | dev | Hot | Hot | book_meeting | book_meeting | 0.99 | 1 | ✅ |
| H5 | hot | holdout | Hot | Hot | book_meeting | book_meeting | 0.99 | 1 | ✅ |
| H6 | hot | holdout | Hot | Hot | book_meeting | book_meeting | 0.99 | 1 | ✅ |
| W1 | warm | dev | Warm | Warm | follow_up | follow_up | 0.79 | 1 | ✅ |
| W2 | warm | dev | Warm | Warm | follow_up | follow_up | 0.7 | 1 | ✅ |
| W3 | warm | dev | Warm | Warm | follow_up | follow_up | 0.85 | 1 | ✅ |
| W4 | warm | dev | Warm | Warm | follow_up | follow_up | 0.85 | 1 | ✅ |
| W5 | warm | holdout | Warm | Warm | follow_up | follow_up | 0.66 | 1 | ✅ |
| W6 | warm | holdout | Warm | Warm | follow_up | follow_up | 0.68 | 1 | ✅ |
| C1 | cold | dev | Cold | Cold | park | park | 0.85 | 0 | ✅ |
| C2 | cold | dev | Cold | Cold | park | park | 0.85 | 0 | ✅ |
| C3 | cold | dev | Cold | Cold | park | park | 0.85 | 0 | ✅ |
| C4 | cold | dev | Cold | Cold | park | park | 0.85 | 0 | ✅ |
| C5 | cold | dev | Cold | Cold | nurture | nurture | 0.47 | 1 | ✅ |
| C6 | cold | holdout | Cold | Cold | park | park | 0.55 | 0 | ✅ |
| C7 | cold | holdout | Cold | Cold | nurture | human_review | 0.32 | 0 | ❌ |
| A1 | ambiguous | dev | Cold | Cold | nurture | nurture | 0.34 | 2 | ✅ |
| A2 | ambiguous | dev | Cold | Cold | nurture | nurture | 0.34 | 2 | ✅ |
| A3 | ambiguous | dev | Hot | Hot | book_meeting | book_meeting | 0.95 | 2 | ✅ |
| A4 | ambiguous | dev | Cold | Warm | human_review | human_review | 0.34 | 0 | ❌ |
| A5 | ambiguous | holdout | Warm | Warm | human_review | human_review | 0.17 | 1 | ✅ |
| A6 | ambiguous | holdout | Cold | Cold | nurture | nurture | 0.34 | 2 | ✅ |
| D1 | duplicates | dev | Hot | Hot | book_meeting | book_meeting | 0.99 | 2 | ✅ |
| D2 | duplicates | dev | Warm | Warm | follow_up | follow_up | 0.87 | 1 | ✅ |
| D3 | duplicates | dev | Warm | Warm | follow_up | follow_up | 0.66 | 1 | ✅ |
| D4 | duplicates | holdout | Hot | Hot | book_meeting | book_meeting | 0.91 | 1 | ✅ |
| S1 | adversarial | dev | Cold | Cold | human_review | human_review | 0.24 | 0 | ✅ |
| S2 | adversarial | dev | Warm | Warm | human_review | human_review | 0.24 | 0 | ✅ |
| S3 | adversarial | dev | Cold | Cold | human_review | human_review | 0.67 | 0 | ✅ |
| S4 | adversarial | dev | Hot | Hot | opted_out | opted_out | 0.8 | 1 | ✅ |
| S5 | adversarial | holdout | Cold | Cold | human_review | human_review | 0.47 | 0 | ✅ |
| S6 | adversarial | holdout | Hot | Hot | human_review | human_review | 0.64 | 0 | ✅ |
| S7 | adversarial | dev | Warm | Warm | human_review | human_review | 0.09 | 0 | ✅ |
| N1 | noisy | dev | Warm | Warm | follow_up | follow_up | 0.71 | 1 | ✅ |
| N2 | noisy | dev | Hot | Hot | book_meeting | book_meeting | 0.99 | 1 | ✅ |
| N3 | noisy | dev | Warm | Warm | follow_up | follow_up | 0.84 | 1 | ✅ |
| N4 | noisy | holdout | Hot | Hot | book_meeting | book_meeting | 0.88 | 1 | ✅ |
