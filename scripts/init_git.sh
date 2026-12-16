#!/usr/bin/env bash
# Creates the repository history in logical, reviewable commits using YOUR git identity.
# Usage (from the repo root):  bash scripts/init_git.sh
# Then:  git remote add origin https://github.com/<you>/lead-automation-agent.git && git push -u origin main
set -euo pipefail
cd "$(dirname "$0")/.."

if [ -d .git ]; then
  echo "A .git folder already exists; nothing to do." >&2
  exit 1
fi
git init -q -b main

commit() { local msg="$1"; shift; git add -- "$@"; git commit -q -m "$msg"; echo "  ✓ $msg"; }

commit "chore: project scaffolding, config via environment, requirements" \
  .gitignore .env.example requirements.txt Makefile leadflow/__init__.py leadflow/config.py
commit "feat(capture): normalise Instagram DM/comment/lead-form and website payloads with idempotency keys" \
  leadflow/schemas.py leadflow/capture.py
commit "feat(guardrails): injection stripping, sensitive-case and opt-out detection, PII masking" \
  leadflow/guardrails.py
commit "feat(llm): OpenAI-compatible client, offline fallback model, schema-validated output with repair/retry/fallback" \
  leadflow/llm
commit "feat(prompts): versioned qualification prompts v1/v2 with trust boundary and grounding check" \
  leadflow/prompts.py leadflow/qualify.py prompts/qualify_v1.md prompts/qualify_v2.md
commit "feat(crm): SQLite CRM with identity resolution, status machine, outbox, audit log and error queue" \
  leadflow/crm
commit "feat(scoring): deterministic Hot/Warm/Cold rubric v1 and v2 with confidence and signals" \
  leadflow/scoring.py
commit "feat(actions): routing policy, approved templates, booking flow, rate-limited idempotent delivery" \
  leadflow/actions
commit "feat(pipeline): orchestrate capture-qualify-store-score-act with handover, tick and dead-letter replay" \
  leadflow/pipeline.py
commit "feat(api): FastAPI webhooks with Meta verification and signatures, CLI and HTML dashboard" \
  leadflow/server.py leadflow/cli.py leadflow/dashboard.py
commit "test: unit, pipeline and server tests for reliability, guardrails and status flow" \
  tests/__init__.py tests/conftest.py tests/test_capture_and_guardrails.py tests/test_llm_layer.py \
  tests/test_scoring_and_status.py tests/test_pipeline.py tests/test_server.py
commit "eval: labelled 40-scenario synthetic dataset with dev/holdout split" \
  eval/__init__.py eval/dataset
commit "eval: harness with confusion matrix, field/routing/dedup metrics, perturbation and fault injection" \
  eval/run_eval.py eval/metrics.py eval/report.py eval/report_template.md tests/test_eval_regression.py
commit "eval: results and iteration history" eval/results
commit "docs: workflow diagram, scoring rubric, prompt pack notes and outbound templates" \
  docs/workflow.md docs/workflow.mmd docs/workflow.png docs/workflow.svg docs/scoring_rubric.md \
  prompts/README.md prompts/qualification.schema.json prompts/outbound_templates.md
commit "docs: evaluation report, mini PRD, reflection and demo script" \
  docs/evaluation_report.md docs/mini_prd.md docs/reflection.md docs/demo_script.md
commit "feat(demo): narrated demo and webhook simulator" scripts
commit "docs: README with setup, architecture, assumptions and AI-assistant disclosure" README.md

git add -A && git diff --cached --quiet || git commit -q -m "chore: remaining files"
echo "Done: $(git rev-list --count HEAD) commits on branch main."
