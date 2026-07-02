from __future__ import annotations

import pytest

from evaluation.conflict_eval import ConflictEvaluator
from evaluation.latency_eval import LatencyEvaluator
from evaluation.preference_eval import EvaluationResult, PreferenceEvaluator
from evaluation.retrieval_eval import RetrievalEvaluator


def test_preference_evaluator_precision_recall_f1():
    gold = [
        {"candidate_id": "p1", "content": "export pdf"},
        {"candidate_id": "p2", "content": "short answer"},
    ]
    predicted = [
        {"candidate_id": "p1", "content": "export pdf"},
        {"candidate_id": "p3", "content": "dark mode"},
    ]

    result = PreferenceEvaluator().evaluate(extracted=predicted, golden=gold)

    assert isinstance(result, EvaluationResult)
    assert result.metric_name == "preference_extraction"
    assert result.details["precision"] == pytest.approx(0.5)
    assert result.details["recall"] == pytest.approx(0.5)
    assert result.details["f1"] == pytest.approx(0.5)
    assert result.score == pytest.approx(0.5)


def test_preference_evaluator_confidence_calibration_and_type_breakdown():
    gold = [
        {"candidate_id": "p1", "preference_type": "format"},
        {"candidate_id": "p2", "preference_type": "tone"},
    ]
    predicted = [
        {"candidate_id": "p1", "preference_type": "format", "confidence": 0.9},
        {"candidate_id": "p3", "preference_type": "format", "confidence": 0.8},
        {"candidate_id": "p2", "preference_type": "tone", "confidence": 0.6},
    ]

    result = PreferenceEvaluator().evaluate(extracted=predicted, golden=gold)

    calibration = result.details["confidence_calibration"]
    assert calibration["accuracy"] == pytest.approx(2 / 3)
    assert calibration["avg_confidence"] == pytest.approx((0.9 + 0.8 + 0.6) / 3)
    assert calibration["calibration_error"] >= 0.0
    assert calibration["buckets"]
    assert result.details["by_type"]["format"]["precision"] == pytest.approx(0.5)
    assert result.details["by_type"]["format"]["recall"] == pytest.approx(1.0)
    assert result.details["by_type"]["tone"]["f1"] == pytest.approx(1.0)


def test_preference_evaluator_alias_matching_supports_canonical_contract():
    gold = [{"canonical_id": "pref_pdf", "content": "export reports as PDF"}]
    predicted = [{"candidate_id": "generated_pdf_pref", "content": "PDF report export"}]

    default_result = PreferenceEvaluator().evaluate(extracted=predicted, golden=gold)
    alias_result = PreferenceEvaluator(
        alias_map={"generated_pdf_pref": "pref_pdf"}
    ).evaluate(extracted=predicted, golden=gold)

    assert default_result.score == pytest.approx(0.0)
    assert alias_result.score == pytest.approx(1.0)
    assert alias_result.details["matching"]["alias_count"] == 1


def test_preference_evaluator_comparator_hook_supports_semantic_matching():
    gold = [{"content": "user prefers concise answers"}]
    predicted = [{"content": "short answers are preferred"}]

    result = PreferenceEvaluator(
        comparator=lambda predicted_item, gold_item: (
            "short" in predicted_item["content"]
            and "concise" in gold_item["content"]
        )
    ).evaluate(extracted=predicted, golden=gold)

    assert result.score == pytest.approx(1.0)
    assert result.details["matching"]["mode"] == "comparator"


def test_retrieval_evaluator_ranking_metrics():
    relevant = [
        {"memory_id": "m1", "relevance": 3},
        {"memory_id": "m2", "relevance": 2},
    ]
    retrieved = [
        {"memory_id": "m3"},
        {"memory_id": "m2"},
        {"memory_id": "m1"},
    ]

    result = RetrievalEvaluator().evaluate(
        query="pdf export preference",
        retrieved_results=retrieved,
        relevant_results=relevant,
    )

    assert result.metric_name == "memory_retrieval"
    assert result.details["recall_at_1"] == pytest.approx(0.0)
    assert result.details["recall_at_3"] == pytest.approx(1.0)
    assert result.details["recall_at_5"] == pytest.approx(1.0)
    assert result.details["mrr"] == pytest.approx(0.5)
    assert 0.0 < result.details["ndcg"] <= 1.0


def test_retrieval_evaluator_precision_and_custom_k_values():
    relevant = [
        {"memory_id": "m1", "relevance": 3},
        {"memory_id": "m2", "relevance": 2},
    ]
    retrieved = [
        {"memory_id": "m1"},
        {"memory_id": "m3"},
        {"memory_id": "m4"},
        {"memory_id": "m5"},
        {"memory_id": "m6"},
        {"memory_id": "m7"},
        {"memory_id": "m8"},
        {"memory_id": "m9"},
        {"memory_id": "m10"},
        {"memory_id": "m2"},
    ]

    result = RetrievalEvaluator().evaluate(
        retrieved,
        relevant,
        "pdf export preference",
        k_values=(1, 10),
    )

    assert result.details["precision_at_1"] == pytest.approx(1.0)
    assert result.details["precision_at_10"] == pytest.approx(0.2)
    assert result.details["recall_at_10"] == pytest.approx(1.0)
    assert 0.0 < result.details["ndcg_at_10"] <= 1.0
    assert result.details["k_values"] == [1, 3, 5, 10]


def test_conflict_evaluator_actions():
    gold = [
        {"existing_memory_id": "m1", "candidate_id": "c1", "action": "duplicate"},
        {"existing_memory_id": "m2", "candidate_id": "c2", "action": "conflict"},
        {"existing_memory_id": "m3", "candidate_id": "c3", "action": "merge"},
    ]
    predicted = [
        {"existing_memory_id": "m1", "candidate_id": "c1", "action": "duplicate"},
        {"existing_memory_id": "m2", "candidate_id": "c2", "action": "update"},
        {"existing_memory_id": "m4", "candidate_id": "c4", "action": "new"},
    ]

    result = ConflictEvaluator().evaluate(gold, predicted)

    assert result.metric_name == "conflict_detection"
    assert result.details["precision"] == pytest.approx(1 / 3)
    assert result.details["recall"] == pytest.approx(1 / 3)
    assert result.details["f1"] == pytest.approx(1 / 3)
    assert result.details["accuracy"] == pytest.approx(1 / 3)
    assert set(result.details["supported_actions"]) == {
        "duplicate",
        "merge",
        "conflict",
        "update",
        "new",
    }


def test_conflict_evaluator_detection_resolution_and_false_positive_rate():
    gold = [
        {"existing_memory_id": "m1", "candidate_id": "c1", "action": "conflict"},
        {"existing_memory_id": "m2", "candidate_id": "c2", "action": "merge"},
    ]
    detected = [
        {"existing_memory_id": "m1", "candidate_id": "c1", "action": "update"},
        {"existing_memory_id": "m3", "candidate_id": "c3", "action": "new"},
    ]

    result = ConflictEvaluator().evaluate_conflict_detection(detected, gold)

    assert result.details["detection_accuracy"] == pytest.approx(0.5)
    assert result.details["resolution_accuracy"] == pytest.approx(0.0)
    assert result.details["false_positive_rate"] == pytest.approx(1.0)


def test_latency_evaluator_percentiles_and_avg():
    result = LatencyEvaluator().evaluate([10, 20, 30, 40, 50])

    assert result.metric_name == "latency"
    assert result.score == pytest.approx(0.525)
    assert result.details["p50"] == pytest.approx(30)
    assert result.details["p90"] == pytest.approx(46)
    assert result.details["p95"] == pytest.approx(48)
    assert result.details["p99"] == pytest.approx(49.6)
    assert result.details["avg"] == pytest.approx(30)
    assert result.details["count"] == 5
    assert result.details["sla_score"] == pytest.approx(1.0)
    assert result.details["sample_confidence"] == pytest.approx(0.525)
    assert result.details["score_mode"] == "sla_p95_p99_ratio"


def test_latency_evaluator_sla_score_decays_after_threshold():
    result = LatencyEvaluator(
        target_p95_ms=100,
        target_p99_ms=100,
        min_sample_size=1,
    ).evaluate([100, 200])

    assert 0.0 < result.score < 1.0
    assert result.details["p95_pass"] is False
    assert result.details["p99_pass"] is False


def test_latency_evaluator_tiny_sample_is_not_perfect_score():
    result = LatencyEvaluator().evaluate([9])

    assert result.details["sla_score"] == pytest.approx(1.0)
    assert result.details["sample_size_pass"] is False
    assert result.score == pytest.approx(0.505)


def test_empty_preference_gold_can_be_scored_as_success_with_opt_in():
    default_result = PreferenceEvaluator().evaluate(extracted=[], golden=[])
    opt_in_result = PreferenceEvaluator(empty_gold_is_success=True).evaluate(extracted=[], golden=[])

    assert default_result.score == pytest.approx(0.0)
    assert opt_in_result.score == pytest.approx(1.0)


def test_empty_conflict_gold_can_be_scored_as_success_with_opt_in():
    default_result = ConflictEvaluator().evaluate(gold_conflicts=[], predicted_conflicts=[])
    opt_in_result = ConflictEvaluator(empty_gold_is_success=True).evaluate(
        gold_conflicts=[],
        predicted_conflicts=[],
    )

    assert default_result.score == pytest.approx(0.0)
    assert opt_in_result.score == pytest.approx(1.0)
    assert opt_in_result.details["accuracy"] == pytest.approx(1.0)


def test_latency_evaluator_measure_latency_and_extended_stats():
    calls = []

    def operation():
        calls.append("called")

    result = LatencyEvaluator().measure_latency(operation, iterations=3)

    assert len(calls) == 3
    assert result.metric_name == "latency"
    assert result.details["iterations"] == 3
    assert result.details["count"] == 3
    assert result.details["min"] <= result.details["avg"] <= result.details["max"]
    assert result.details["std"] >= 0.0
    assert isinstance(result.details["p99_pass"], bool)
    assert result.details["sample_size_pass"] is False
    assert result.details["success"] is True
    assert result.details["success_count"] == 3
    assert result.details["error_count"] == 0


def test_latency_evaluator_measure_latency_records_errors_without_raising():
    calls = []

    def operation():
        calls.append("called")
        if len(calls) == 2:
            raise ValueError("temporary failure")

    result = LatencyEvaluator().measure_latency(operation, iterations=3)

    assert len(calls) == 3
    assert result.details["success"] is False
    assert result.details["success_count"] == 2
    assert result.details["error_count"] == 1
    assert "ValueError" in result.details["errors"][0]


def test_latency_evaluator_measure_latency_raises_on_error():
    calls = []

    def operation():
        calls.append("called")
        raise RuntimeError("stop now")

    with pytest.raises(RuntimeError, match="stop now"):
        LatencyEvaluator().measure_latency(operation, iterations=3, raise_on_error=True)

    assert len(calls) == 1
