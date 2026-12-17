# Run 2: first hosted-model run, before the wrapper fix (2026-12-16)

`python -m eval.run_eval --with-llm groq`, Groq `openai/gpt-oss-20b`, prompt `qualify_v1`, rubric v2:

    score acc 35% | hot recall 0% | routing 28% | fields 18% | fallback used in 0/40 | 314.8s

No fallback was used, yet almost nothing was extracted. `scripts/probe_llm.py` showed why
(raw replies in `run2_probe_gpt-oss-20b_raw_replies.txt`): given only the JSON Schema, the model mirrors
the schema's shape and returns `{"properties": {...correct answers...}, "type": "object"}`. Every field of
`Qualification` has a default, so validation accepted the wrapper as an all-default (empty) lead.

Fix (`leadflow/llm/structured.py::_validate`): a reply must contain at least one schema field at the top
level; exactly one wrapper object around a real answer is unwrapped and counted as a repair; a schema echo
still fails validation and goes to the repair prompt. Tests: `tests/test_llm_layer.py`.

After the fix, the same row scored (console log of the re-run, 2026-12-17):

    score acc 95% | hot recall 100% | routing 92% | fields 88% | fallback used in 0/40 | 306.4s

The rest of that re-run could not finish: Groq's free tier allows 100 requests per model per day, and
gpt-oss-20b's were used up ("requests per day (RPD): Limit 100, Used 100"). The comparison reported in
docs/evaluation_report.md therefore runs both prompt versions on gpt-oss-120b, which has its own quota.
A probe of gpt-oss-120b with prompt v1 shows the same `{"properties": {...}}` reply shape.
