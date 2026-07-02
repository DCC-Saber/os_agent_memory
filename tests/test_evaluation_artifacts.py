from __future__ import annotations

import json

import pytest

from evaluation.artifacts import load_eval_artifacts, write_eval_artifacts
from evaluation.memory_judge import MemoryJudge
from evaluation.memory_task import MemoryTask
from evaluation.memory_trajectory import MemoryRun, RetrievalTrajectory
from evaluation.replay import replay_eval_artifact


def _sample_task_and_run():
    task = MemoryTask(task_id="task_artifact", description="artifact round trip")
    run = MemoryRun(
        run_id="run_artifact",
        task_id="task_artifact",
        retrieval_trajectory=RetrievalTrajectory(
            query="pdf preference",
            retrieved_results=[{"memory_id": "m_pdf"}],
            relevant_results=[{"memory_id": "m_pdf", "relevance": 3}],
        ),
        latency_events=[{"latency_ms": 12}],
        metadata={"agent_config": {"model": "fake"}},
    )
    return task, run


def test_eval_artifacts_write_read_and_replay(tmp_path):
    task, run = _sample_task_and_run()
    score = MemoryJudge().evaluate_memory_run(task, run)

    paths = write_eval_artifacts(
        tmp_path,
        task=task,
        run=run,
        score=score,
        errors=[{"stage": "none", "message": ""}],
    )

    assert paths["trajectory"].exists()
    assert paths["score"].exists()
    assert paths["summary"].exists()

    loaded = load_eval_artifacts(tmp_path)
    replayed = replay_eval_artifact(tmp_path)

    assert loaded["schema_version"] == "memory-eval-artifact-v1"
    assert loaded["task"].task_id == task.task_id
    assert loaded["run"].run_id == run.run_id
    assert loaded["trajectory_rows"][0]["type"] == "retrieval_trajectory"
    assert loaded["errors"][0]["stage"] == "none"
    assert replayed.overall_score == pytest.approx(score.overall_score)


def test_eval_artifact_score_json_is_report_friendly(tmp_path):
    task, run = _sample_task_and_run()
    score = MemoryJudge().evaluate_memory_run(task, run)

    write_eval_artifacts(tmp_path, task=task, run=run, score=score)

    payload = json.loads((tmp_path / "score.json").read_text(encoding="utf-8"))
    assert payload["score"]["overall_score"] == pytest.approx(score.overall_score)
    assert "metric_scores" in payload["score"]
    assert "metric_coverage" in payload["score"]["breakdown"]
