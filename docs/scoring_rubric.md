# Scoring rubric (v2): Hot / Warm / Cold

The rubric is implemented in code (`leadflow/scoring.py`), not in a prompt. The LLM only extracts facts.
Points come from those facts, so every score is reproducible, explainable and immune to "mark me hot".

## Signals and weights (100 points)

| Signal | Points | How it is measured |
|---|---|---|
| **Need fit** | 20 specific in-scope · 10 vague in-scope · 0 none or out of scope | In scope: web, app, marketing, AI/automation, cloud/DevOps, custom software, UI/UX. "Specific" = what + for whom/why. |
| **Budget** (engagement value) | 30 ≥ ₹5L · 24 ₹1–5L · 10 ₹25k–1L · 3 < ₹25k · 12 "approved", no figure · 0 unknown | Lower bound of a range. USD × 85. Monthly retainers × 3 (typical minimum engagement). |
| **Timeline** | 20 ≤ 30 days · 10 31–90 days · 3 > 90 days · 0 unknown | The sooner of start date and deadline. |
| **Authority** | 15 decision-maker · 5 unknown · 4 not the decision-maker | Founder, owner, CXO, MD, director or proprietor = yes. "Check with my boss" or a manager role = no. |
| **Company + reachability** | 5 company named · 5 email/phone (2 if Instagram only) | Contact comes from code, not the LLM. |
| **Intent** | 5 purchase · 2 exploring | |

## Categories

| Score | Rule | What happens next |
|---|---|---|
| **Hot** | ≥ 75 points, **or** the hot-recall override: in-scope purchase, budget ≥ ₹1L and timeline ≤ 30 days | Automated conversation to book a 30-min consultation on Google Meet / Teams. A low-confidence Hot goes to a person with high priority. |
| **Warm** | 35–74 points, **or** the genuine-interest floor: specific in-scope need plus purchase or exploring intent | One personalised follow-up that asks for the single most useful missing fact (budget, then timeline, then authority). |
| **Cold** | < 35 points, **or** a disqualifier | Low-touch nurture (one message) if it is a real prospect. Parked (no message) for spam, job seekers, students, vendors and out-of-scope requests. |

**Disqualifiers (always Cold):** spam · vendor pitch · job seeker · student project · complaint about an existing
project (goes to support) · out of scope · budget below the minimum engagement (₹25k).

## Confidence (0–1)

`0.40 × coverage + 0.35 × margin + 0.25 × extraction confidence`, minus penalties.

* **Coverage** is the share of five critical facts that are known: need, budget, timeline, authority and direct contact.
* **Margin** is the distance from the nearest threshold, divided by 15 and capped at 1.
* **Penalties:** suspected injection −0.20, no reply to a clarifying question −0.10, repaired model output −0.05,
  fallback model −0.05.

Below **0.50**, Hot and Warm leads go to human review. So do Cold leads with ≥ 25 points. A Cold "hi 👋"
with no reply goes to nurture instead, so the queue does not fill with noise.

## Why this fits a small technology-services business

* **Budget and urgency dominate (50 of 100).** A services firm sells people-time. The scarce resource is
  senior consultation slots, and those should go to funded, near-term work. A ₹30k website with "no hurry"
  is a good Warm lead, not a reason to book an architect's hour.
* **Retainers are valued over a quarter.** Marketing and support work is sold monthly, so ₹2L/month is a
  ₹6L engagement, not a ₹2L one.
* **Authority is weighted but not required.** In Indian SMEs the person writing is often the owner. When
  it is a manager, the deal is still real but slower, which makes it Warm with an "anyone else involved?"
  follow-up.
* **Asymmetric costs are built in.** Missing a Hot lead loses a project. Over-calling one costs a 30-minute
  call. The override, the floor and the "Hot never dies silently" handover all lean towards recall.
* **Sales can tune it without touching prompts.** Thresholds and minimum engagement are environment
  variables. Weights live in one dataclass, and the evaluation harness shows the effect of any change.
