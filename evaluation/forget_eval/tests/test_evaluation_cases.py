from __future__ import annotations

import json
from pathlib import Path

import pytest

from evaluation.conflict_eval import ConflictEvaluator
from evaluation.forgetting_eval import ForgettingEvaluator
from evaluation.latency_eval import LatencyEvaluator
from evaluation.preference_eval import PreferenceEvaluator
from evaluation.retrieval_eval import RetrievalEvaluator


CASES_PATH = Path(__file__).parent / "fixtures" / "evaluation_cases.json"


def _load_cases() -> list[dict]:
    return json.loads(CASES_PATH.read_text(encoding="utf-8"))


def _evaluate_case(case: dict):
    kind = case["kind"]
    if kind == "preference":
        return PreferenceEvaluator().evaluate(
            extracted=case["predicted"],
            golden=case["gold"],
        )
    if kind == "preference_empty_success":
        return PreferenceEvaluator(empty_gold_is_success=True).evaluate(
            extracted=case["predicted"],
            golden=case["gold"],
        )
    if kind == "retrieval":
        return RetrievalEvaluator().evaluate(
            query=case["query"],
            retrieved_results=case["retrieved"],
            relevant_results=case["relevant"],
        )
    if kind == "conflict":
        return ConflictEvaluator().evaluate(
            gold_conflicts=case["gold"],
            predicted_conflicts=case["predicted"],
        )
    if kind == "forgetting":
        return ForgettingEvaluator().evaluate(
            expected_forget_memories=case["expected_forget"],
            expected_retain_memories=case["expected_retain"],
            forget_result=case["forget_result"],
            retrieved_after_forget=case["retrieved_after_forget"],
        )
    if kind == "latency":
        return LatencyEvaluator(
            target_p95_ms=case["target_p95_ms"],
            target_p99_ms=case["target_p99_ms"],
        ).evaluate(case["latencies_ms"])
    raise AssertionError(f"Unknown case kind: {kind}")


def test_initial_evaluation_case_count_is_ten():
    cases = _load_cases()

    assert len(cases) == 10
    assert len({case["id"] for case in cases}) == 10


@pytest.mark.parametrize("case", _load_cases(), ids=lambda case: case["id"])
def test_initial_evaluation_cases_score_within_expected_bounds(case):
    result = _evaluate_case(case)

    if "min_score" in case:
        assert result.score + 1e-9 >= case["min_score"]
    if "max_score" in case:
        assert result.score <= case["max_score"] + 1e-9
    assert 0.0 <= result.score <= 1.0


def test_representative_cases_expose_expected_metric_details():
    cases = {case["id"]: case for case in _load_cases()}

    retrieval = _evaluate_case(cases["retrieval_late_hit_penalty"])
    assert retrieval.details["recall_at_1"] == pytest.approx(0.0)
    assert retrieval.details["recall_at_3"] == pytest.approx(1.0)
    assert retrieval.details["mrr"] == pytest.approx(1 / 3)

    forgetting = _evaluate_case(cases["forgetting_leak_and_false_delete"])
    assert forgetting.details["forget_success_rate"] == pytest.approx(0.0)
    assert forgetting.details["false_delete_rate"] == pytest.approx(1.0)
    assert forgetting.details["leakage_rate"] == pytest.approx(1.0)

    latency = _evaluate_case(cases["latency_sla_violation"])
    assert latency.details["p95"] > cases["latency_sla_violation"]["target_p95_ms"]
    assert latency.details["p99"] > cases["latency_sla_violation"]["target_p99_ms"]
    assert latency.details["sample_confidence"] < 1.0
