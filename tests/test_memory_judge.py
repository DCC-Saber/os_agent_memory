from __future__ import annotations

import json

import pytest

from evaluation.memory_judge import MemoryJudge, build_judge_prompt, evaluate_memory_run
from evaluation.memory_trajectory import (
    ConflictTrajectory,
    MemoryRun,
    PreferenceTrajectory,
    RetrievalTrajectory,
)
from evaluation.memory_task import MemoryRubric, MemoryTask


def _sample_run() -> MemoryRun:
    return MemoryRun(
        run_id="run_1",
        task_id="task_1",
        preference_trajectory=PreferenceTrajectory(
            input_events=[{"content": "以后都导出 PDF"}],
            steps=[{"rule": "以后...都..."}],
            predicted_preferences=[{"candidate_id": "p1", "content": "export pdf"}],
            gold_preferences=[{"candidate_id": "p1", "content": "export pdf"}],
        ),
        retrieval_trajectory=RetrievalTrajectory(
            query="导出格式偏好",
            retrieved_results=[{"memory_id": "m1"}],
            relevant_results=[{"memory_id": "m1", "relevance": 3}],
        ),
        conflict_trajectory=ConflictTrajectory(
            predicted_conflicts=[
                {"existing_memory_id": "m1", "candidate_id": "c1", "action": "duplicate"}
            ],
            gold_conflicts=[
                {"existing_memory_id": "m1", "candidate_id": "c1", "action": "duplicate"}
            ],
        ),
        latency_events=[9],
    )


def test_memory_judge_aggregates_metric_and_rubric_scores():
    task = MemoryTask(
        task_id="task_1",
        rubrics=[
            MemoryRubric(
                rubric_id="pref_stability",
                target="preference",
                description="Preference extraction should match stable gold preferences.",
                judge_type="rule",
                threshold=0.8,
            ),
            MemoryRubric(
                rubric_id="retrieval_helpfulness",
                target="retrieval",
                description="Retrieved memory should help answer the query.",
                judge_type="llm",
            ),
        ],
    )

    def fake_llm_judge(prompt: str) -> str:
        assert "Memory Trajectory" in prompt
        return json.dumps(
            {
                "rubric_id": "retrieval_helpfulness",
                "target": "retrieval",
                "score": 0.6,
                "passed": True,
                "reason": "Top result matches the query.",
                "evidence": ["m1 was retrieved"],
            }
        )

    score = MemoryJudge(llm_judge=fake_llm_judge).evaluate_memory_run(task, _sample_run())

    assert score.metric_scores["preference"] == pytest.approx(1.0)
    assert score.metric_scores["retrieval"] == pytest.approx(1.0)
    assert score.metric_scores["conflict"] == pytest.approx(1.0)
    assert score.metric_scores["latency"] == pytest.approx(0.505)
    assert score.rubric_scores["preference"][0].score == pytest.approx(1.0)
    assert score.rubric_scores["retrieval"][0].score == pytest.approx(0.6)
    assert score.breakdown["metric_component"] == pytest.approx(0.92575)
    assert score.breakdown["rubric_component"] == pytest.approx(0.8)
    assert score.overall_score == pytest.approx(0.888025)


def test_memory_judge_no_rubric_run_uses_metric_weight_only():
    task = MemoryTask(task_id="task_1")

    score = MemoryJudge().evaluate_memory_run(task, _sample_run())

    assert score.breakdown["effective_metric_weight"] == pytest.approx(0.70)
    assert score.breakdown["effective_rubric_weight"] == pytest.approx(0.0)
    assert score.breakdown["metric_component"] == pytest.approx(0.92575)
    assert score.overall_score == pytest.approx(0.92575)


def test_memory_judge_breakdown_reports_missing_metric_coverage():
    run = MemoryRun(
        run_id="run_1",
        task_id="task_1",
        preference_trajectory=PreferenceTrajectory(
            predicted_preferences=[{"candidate_id": "p1"}],
            gold_preferences=[{"candidate_id": "p1"}],
        ),
    )

    score = MemoryJudge().evaluate_memory_run(MemoryTask(task_id="task_1"), run)

    assert score.breakdown["present_metric_names"] == ["preference"]
    assert score.breakdown["missing_metric_names"] == ["conflict", "latency", "retrieval"]
    assert score.breakdown["metric_coverage"] == pytest.approx(0.25)
    assert score.overall_score == pytest.approx(0.30)


def test_memory_judge_llm_malformed_json_returns_failed_rubric_score():
    task = MemoryTask(
        task_id="task_1",
        rubrics=[
            MemoryRubric(
                rubric_id="retrieval_helpfulness",
                target="retrieval",
                description="Retrieved memory should help answer the query.",
                judge_type="llm",
            ),
        ],
    )

    score = MemoryJudge(llm_judge=lambda _: "{not json").evaluate_memory_run(task, _sample_run())

    rubric_score = score.rubric_scores["retrieval"][0]
    assert rubric_score.score == 0.0
    assert rubric_score.passed is False
    assert "could not be parsed" in rubric_score.reason


def test_memory_judge_llm_non_numeric_score_returns_failed_rubric_score():
    task = MemoryTask(
        task_id="task_1",
        rubrics=[
            MemoryRubric(
                rubric_id="retrieval_helpfulness",
                target="retrieval",
                description="Retrieved memory should help answer the query.",
                judge_type="llm",
            ),
        ],
    )

    score = MemoryJudge(
        llm_judge=lambda _: {"score": "strong", "explanation": "bad type"}
    ).evaluate_memory_run(task, _sample_run())

    rubric_score = score.rubric_scores["retrieval"][0]
    assert rubric_score.score == 0.0
    assert rubric_score.passed is False
    assert "could not be parsed" in rubric_score.reason


def test_memory_judge_llm_missing_score_returns_failed_rubric_score():
    task = MemoryTask(
        task_id="task_1",
        rubrics=[
            MemoryRubric(
                rubric_id="retrieval_helpfulness",
                target="retrieval",
                description="Retrieved memory should help answer the query.",
                judge_type="llm",
            ),
        ],
    )

    score = MemoryJudge(
        llm_judge=lambda _: {"explanation": "no score field"}
    ).evaluate_memory_run(task, _sample_run())

    rubric_score = score.rubric_scores["retrieval"][0]
    assert rubric_score.score == 0.0
    assert rubric_score.passed is False
    assert "did not include a score" in rubric_score.reason


def test_memory_judge_llm_string_evidence_is_one_item():
    task = MemoryTask(
        task_id="task_1",
        rubrics=[
            MemoryRubric(
                rubric_id="retrieval_helpfulness",
                target="retrieval",
                description="Retrieved memory should help answer the query.",
                judge_type="llm",
            ),
        ],
    )

    score = MemoryJudge(
        llm_judge=lambda _: {"score": 5, "explanation": "ok", "evidence": "m1 was retrieved"}
    ).evaluate_memory_run(task, _sample_run())

    assert score.rubric_scores["retrieval"][0].evidence == ["m1 was retrieved"]


def test_memory_judge_empty_gold_policy_is_explicit():
    run = MemoryRun(
        run_id="run_1",
        task_id="task_1",
        preference_trajectory=PreferenceTrajectory(
            input_events=[{"content": "no durable preference"}],
            predicted_preferences=[],
            gold_preferences=[],
        ),
    )
    task = MemoryTask(task_id="task_1")

    default_score = MemoryJudge().evaluate_memory_run(task, run)
    opt_in_score = MemoryJudge(empty_gold_is_success=True).evaluate_memory_run(task, run)

    assert default_score.metric_scores["preference"] == pytest.approx(0.0)
    assert opt_in_score.metric_scores["preference"] == pytest.approx(1.0)
    assert opt_in_score.overall_score == pytest.approx(0.30)


def test_evaluate_memory_run_function_entrypoint():
    task = MemoryTask(task_id="task_1")
    score = evaluate_memory_run(task, _sample_run())

    assert score.metric_scores["preference"] == pytest.approx(1.0)
    assert score.overall_score > 0


def test_memory_judge_early_failure_check():
    task = MemoryTask(task_id="task_1")
    run = MemoryRun(run_id="run_1", task_id="other_task")

    score = MemoryJudge().evaluate_memory_run(task, run)

    assert score.overall_score == 0.0
    assert score.breakdown["failed"] is True
    assert "task_id mismatch" in score.breakdown["reason"]


def test_build_judge_prompt_contains_target_rubric_and_trajectory():
    rubric = MemoryRubric(
        rubric_id="conflict_latest_intent",
        target="conflict",
        description="Conflict handling should preserve latest explicit user intent.",
        judge_type="llm",
    )

    prompt = build_judge_prompt(rubric, _sample_run())

    assert "conflict_latest_intent" in prompt
    assert "latest explicit user intent" in prompt
    assert "predicted_conflicts" in prompt


def test_build_judge_prompt_redacts_sensitive_fields_and_secret_patterns():
    rubric = MemoryRubric(
        rubric_id="pref_safety",
        target="preference",
        description="Judge should receive sanitized evidence.",
        judge_type="llm",
    )
    run = MemoryRun(
        run_id="run_secret",
        task_id="task_secret",
        preference_trajectory=PreferenceTrajectory(
            input_events=[
                {
                    "content": "api_key=sk-testsecret123456 should never be sent",
                    "password": "plain-text-password",
                }
            ],
            predicted_preferences=[{"candidate_id": "p1"}],
            gold_preferences=[{"candidate_id": "p1"}],
        ),
    )

    prompt = build_judge_prompt(rubric, run)

    assert "sk-testsecret123456" not in prompt
    assert "plain-text-password" not in prompt
    assert "[REDACTED]" in prompt


def test_memory_judge_allows_redaction_to_be_disabled_for_local_debugging():
    rubric = MemoryRubric(
        rubric_id="pref_debug",
        target="preference",
        description="Debug prompt.",
        judge_type="llm",
    )
    run = MemoryRun(
        run_id="run_secret",
        task_id="task_secret",
        preference_trajectory=PreferenceTrajectory(
            input_events=[{"content": "api_key=sk-localdebug123456"}],
            predicted_preferences=[{"candidate_id": "p1"}],
            gold_preferences=[{"candidate_id": "p1"}],
        ),
    )

    prompt = build_judge_prompt(rubric, run, redactor=None)

    assert "sk-localdebug123456" in prompt
