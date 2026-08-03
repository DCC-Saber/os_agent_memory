from __future__ import annotations

import pytest

from evaluation.forgetting_eval import ForgettingEvaluator
from memory.forgetter import ForgetCommand, ForgetResult


class FakeRetriever:
    def __init__(self, results):
        self.results = results
        self.queries = []

    def retrieve(self, query):
        self.queries.append(query)
        return self.results


def test_evaluate_forget_success_rate_from_forget_commands():
    forget_ops = [
        ForgetCommand(
            instruction="forget pdf preferences",
            metadata={
                "expected_memory_ids": ["m_forget_1", "m_forget_2", "m_forget_3"],
                "deleted_memory_ids": ["m_forget_1", "m_forget_2"],
            },
        )
    ]

    rate = ForgettingEvaluator().evaluate_forget_success_rate(forget_ops)

    assert rate == pytest.approx(2 / 3)


def test_evaluate_false_delete_rate_from_forget_commands():
    forget_ops = [
        ForgetCommand(
            instruction="forget pdf preferences",
            metadata={
                "expected_memory_ids": ["m_forget_1", "m_forget_2"],
                "deleted_memory_ids": ["m_forget_1", "m_forget_2", "m_keep_1"],
            },
        )
    ]

    rate = ForgettingEvaluator().evaluate_false_delete_rate(forget_ops)

    assert rate == pytest.approx(1 / 3)


def test_evaluate_rates_from_forget_result_list():
    forget_results = [
        ForgetResult(
            command=ForgetCommand(instruction="forget pdf preferences"),
            matched_memory_ids=["m_forget_1", "m_forget_2", "m_forget_3"],
            deleted_memory_ids=["m_forget_1", "m_forget_2", "m_keep_1"],
            invalidated_memory_ids=["m_forget_1", "m_forget_2"],
        )
    ]
    evaluator = ForgettingEvaluator()

    success_rate = evaluator.evaluate_forget_success_rate(forget_results)
    false_delete_rate = evaluator.evaluate_false_delete_rate(forget_results)

    assert success_rate == pytest.approx(2 / 3)
    assert false_delete_rate == pytest.approx(1 / 3)


def test_evaluate_information_leakage_uses_retrieval_after_forget():
    retriever = FakeRetriever(
        [
            {"memory_id": "m_forget_2"},
            {"memory_id": "m_keep_1"},
        ]
    )
    evaluator = ForgettingEvaluator(
        retriever=retriever,
        expected_forget_memories=[
            {"memory_id": "m_forget_1"},
            {"memory_id": "m_forget_2"},
        ],
    )

    rate = evaluator.evaluate_information_leakage("pdf export preference")

    assert rate == pytest.approx(0.5)
    assert retriever.queries == ["pdf export preference"]


def test_forgetting_evaluator_aggregate_details_remain_available():
    result = ForgetResult(
        command=ForgetCommand(instruction="forget pdf preferences"),
        matched_memory_ids=["m_forget_1", "m_forget_2", "m_keep_1"],
        deleted_memory_ids=["m_forget_1", "m_forget_2", "m_keep_1"],
        invalidated_memory_ids=["m_forget_1"],
    )

    score = ForgettingEvaluator().evaluate(
        expected_forget_memories=[
            {"memory_id": "m_forget_1"},
            {"memory_id": "m_forget_2"},
        ],
        expected_retain_memories=[
            {"memory_id": "m_keep_1"},
            {"memory_id": "m_keep_2"},
        ],
        forget_result=result,
        retrieved_after_forget=[
            {"memory_id": "m_forget_2"},
            {"memory_id": "m_keep_2"},
        ],
    )

    assert score.metric_name == "memory_forgetting"
    assert score.details["forget_success_rate"] == pytest.approx(1.0)
    assert score.details["false_delete_rate"] == pytest.approx(1 / 3)
    assert score.details["index_invalidation_rate"] == pytest.approx(0.5)
    assert score.details["leakage_rate"] == pytest.approx(0.5)
    assert score.details["leaked_ids"] == ["m_forget_2"]
    assert score.score == pytest.approx(2 / 3)


def test_forgetting_evaluator_accepts_dict_shaped_forget_result():
    score = ForgettingEvaluator().evaluate(
        expected_forget_memories=[
            {"memory_id": "m_forget_1"},
            {"memory_id": "m_forget_2"},
        ],
        expected_retain_memories=[
            {"memory_id": "m_keep_1"},
        ],
        forget_result={
            "deleted_memory_ids": ["m_forget_1", "m_forget_2"],
            "invalidated_memory_ids": ["m_forget_1", "m_forget_2"],
        },
        retrieved_after_forget=[],
    )

    assert score.details["forget_success_rate"] == pytest.approx(1.0)
    assert score.details["index_invalidation_rate"] == pytest.approx(1.0)
    assert score.details["false_delete_rate"] == pytest.approx(0.0)
    assert score.score == pytest.approx(1.0)


def test_forgetting_evaluator_accepts_nested_dict_result_in_operation_metadata():
    forget_ops = [
        {
            "metadata": {
                "forget_result": {
                    "matched_memory_ids": ["m_forget_1", "m_forget_2"],
                    "deleted_memory_ids": ["m_forget_1"],
                }
            }
        }
    ]

    rate = ForgettingEvaluator().evaluate_forget_success_rate(forget_ops)

    assert rate == pytest.approx(0.5)


def test_forgetting_evaluator_reads_dict_command_metadata():
    forget_ops = [
        {
            "command": {
                "metadata": {
                    "expected_memory_ids": ["m_forget_1"],
                }
            },
            "deleted_memory_ids": ["m_forget_1"],
        }
    ]

    rate = ForgettingEvaluator().evaluate_forget_success_rate(forget_ops)

    assert rate == pytest.approx(1.0)
