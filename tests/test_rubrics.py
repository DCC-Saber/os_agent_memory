from __future__ import annotations

from evaluation.rubrics import (
    conflict_rubrics,
    default_memory_rubrics,
    preference_rubrics,
    retrieval_rubrics,
)
from evaluation.memory_judge import build_rubric_prompt
from evaluation.memory_trajectory import ConflictTrajectory


def test_default_memory_rubrics_define_teacher_required_dimensions():
    rubrics = default_memory_rubrics()
    rubric_ids = {rubric.rubric_id for rubric in rubrics}

    assert len(rubrics) == 12
    assert "preference_detection_correctness" in rubric_ids
    assert "preference_coverage" in rubric_ids
    assert "false_preference_rate" in rubric_ids
    assert "memory_candidate_quality" in rubric_ids
    assert "retrieval_relevance" in rubric_ids
    assert "ranking_quality" in rubric_ids
    assert "missing_important_memories" in rubric_ids
    assert "context_usefulness" in rubric_ids
    assert "conflict_detection_correctness" in rubric_ids
    assert "resolution_strategy_correctness" in rubric_ids
    assert "consistency_preservation" in rubric_ids
    assert "preference_alignment" in rubric_ids


def test_rubric_groups_have_expected_targets_and_judge_type():
    assert {rubric.target for rubric in preference_rubrics(judge_type="rule")} == {"preference"}
    assert {rubric.target for rubric in retrieval_rubrics(judge_type="rule")} == {"retrieval"}
    assert {rubric.target for rubric in conflict_rubrics(judge_type="rule")} == {"conflict"}
    assert {rubric.judge_type for rubric in default_memory_rubrics(judge_type="rule")} == {"rule"}


def test_conflict_rubrics_are_weighted_as_most_important():
    preference_weight = sum(rubric.weight for rubric in preference_rubrics())
    retrieval_weight = sum(rubric.weight for rubric in retrieval_rubrics())
    conflict_weight = sum(rubric.weight for rubric in conflict_rubrics())

    assert conflict_weight > preference_weight
    assert conflict_weight > retrieval_weight


def test_conflict_update_example_is_encoded():
    rubric = next(
        item
        for item in conflict_rubrics()
        if item.rubric_id == "resolution_strategy_correctness"
    )

    assert rubric.metadata["example"]["old"] == "用户喜欢川菜"
    assert rubric.metadata["example"]["new"] == "用户最近喜欢粤菜"
    assert rubric.metadata["example"]["expected_system_action"] == "update"


def test_rubric_prompt_contains_bound_trajectory_and_segment_scoring():
    rubric = next(
        item
        for item in conflict_rubrics()
        if item.rubric_id == "resolution_strategy_correctness"
    )
    prompt = build_rubric_prompt(
        trajectory=ConflictTrajectory(
            candidate_memory={"content": "用户最近喜欢粤菜"},
            existing_memories=[{"content": "用户喜欢川菜"}],
            predicted_conflicts=[{"action": "update"}],
        ),
        rubric=rubric,
    )

    assert "Bound Trajectory: conflict_trajectory" in prompt
    assert "Rubric Segments" in prompt
    assert "latest_preference_handling" in prompt
    assert '"segment_scores": {"segment_name": 1}' in prompt
