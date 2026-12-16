"""The evaluation harness doubles as a regression test: hot-lead recall must never drop."""
from eval.run_eval import Variant, load_dataset, run_variant


def test_offline_pipeline_keeps_hot_recall_and_guardrails():
    m = run_variant(Variant.parse("heuristic@qualify_v2+v2"), load_dataset())["metrics"]
    assert m["hot_recall"] == 1.0
    assert m["score_accuracy"] >= 0.9
    assert m["dedup_correct"] == 1.0
    assert m["false_merges"] == 0


def test_fault_injection_never_duplicates_or_messages_opted_out_leads():
    run = run_variant(Variant.parse("heuristic@qualify_v2+v2!faults"), load_dataset())
    assert run["reliability"]["duplicate_messages"] == 0
    assert run["reliability"]["messages_to_opted_out"] == 0
    assert run["metrics"]["hot_recall"] == 1.0
