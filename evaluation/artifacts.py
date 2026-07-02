from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

from evaluation.memory_score import MemoryScore
from evaluation.memory_task import MemoryRubric, MemoryTask, RubricSegment
from evaluation.memory_trajectory import (
    ConflictTrajectory,
    MemoryRun,
    PreferenceTrajectory,
    RetrievalTrajectory,
    TrajectoryStep,
)


SCHEMA_VERSION = "memory-eval-artifact-v1"


def write_eval_artifacts(
    output_dir: str | Path,
    *,
    task: MemoryTask,
    run: MemoryRun,
    score: MemoryScore,
    errors: Iterable[Any] = (),
) -> dict[str, Path]:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    task_path = output_path / "task.json"
    run_path = output_path / "run.json"
    trajectory_path = output_path / "trajectory.jsonl"
    score_path = output_path / "score.json"
    errors_path = output_path / "errors.jsonl"
    summary_path = output_path / "summary.md"

    _write_json(task_path, {"schema_version": SCHEMA_VERSION, "task": task.as_dict()})
    _write_json(run_path, {"schema_version": SCHEMA_VERSION, "run": run.as_dict()})
    _write_json(score_path, {"schema_version": SCHEMA_VERSION, "score": score.as_dict()})
    _write_jsonl(trajectory_path, _trajectory_rows(run))
    _write_jsonl(errors_path, errors)
    summary_path.write_text(_summary_markdown(task, run, score), encoding="utf-8")

    return {
        "task": task_path,
        "run": run_path,
        "trajectory": trajectory_path,
        "score": score_path,
        "errors": errors_path,
        "summary": summary_path,
    }


def load_eval_artifacts(input_dir: str | Path) -> dict[str, Any]:
    input_path = Path(input_dir)
    task_payload = _read_json(input_path / "task.json")
    run_payload = _read_json(input_path / "run.json")
    score_payload = _read_json(input_path / "score.json")
    return {
        "schema_version": task_payload.get("schema_version", SCHEMA_VERSION),
        "task": memory_task_from_dict(task_payload["task"]),
        "run": memory_run_from_dict(run_payload["run"]),
        "score": score_payload.get("score", {}),
        "trajectory_rows": list(_read_jsonl(input_path / "trajectory.jsonl")),
        "errors": list(_read_jsonl(input_path / "errors.jsonl")),
    }


def memory_task_from_dict(data: dict[str, Any]) -> MemoryTask:
    return MemoryTask(
        task_id=data["task_id"],
        description=data.get("description", ""),
        rubrics=[
            MemoryRubric(
                rubric_id=rubric["rubric_id"],
                target=rubric["target"],
                description=rubric.get("description", ""),
                weight=rubric.get("weight", 1.0),
                judge_type=rubric.get("judge_type", "rule"),
                threshold=rubric.get("threshold", 0.8),
                bound_trajectory=rubric.get("bound_trajectory", ""),
                segments=[
                    RubricSegment(
                        name=segment["name"],
                        description=segment.get("description", ""),
                        weight=segment.get("weight", 1.0),
                    )
                    for segment in rubric.get("segments", [])
                ],
                metadata=rubric.get("metadata", {}),
            )
            for rubric in data.get("rubrics", [])
        ],
        gold_data=data.get("gold_data", {}),
        metadata=data.get("metadata", {}),
    )


def memory_run_from_dict(data: dict[str, Any]) -> MemoryRun:
    return MemoryRun(
        task_id=data["task_id"],
        run_id=data.get("run_id", ""),
        status=data.get("status", "completed"),
        error=data.get("error"),
        preference_trajectory=_preference_from_dict(data.get("preference_trajectory")),
        retrieval_trajectory=_retrieval_from_dict(data.get("retrieval_trajectory")),
        conflict_trajectory=_conflict_from_dict(data.get("conflict_trajectory")),
        latency_events=data.get("latency_events", []),
        metadata=data.get("metadata", {}),
    )


def _preference_from_dict(data: dict[str, Any] | None) -> PreferenceTrajectory | None:
    if data is None:
        return None
    return PreferenceTrajectory(
        input_events=data.get("input_events", []),
        steps=_steps_from_dicts(data.get("steps", [])),
        predicted_preferences=data.get("predicted_preferences", []),
        gold_preferences=data.get("gold_preferences", []),
        context=data.get("context", {}),
    )


def _retrieval_from_dict(data: dict[str, Any] | None) -> RetrievalTrajectory | None:
    if data is None:
        return None
    return RetrievalTrajectory(
        query=data.get("query", ""),
        steps=_steps_from_dicts(data.get("steps", [])),
        retrieved_results=data.get("retrieved_results", []),
        relevant_results=data.get("relevant_results", []),
        ranking_context=data.get("ranking_context", {}),
    )


def _conflict_from_dict(data: dict[str, Any] | None) -> ConflictTrajectory | None:
    if data is None:
        return None
    return ConflictTrajectory(
        candidate_memory=data.get("candidate_memory"),
        existing_memories=data.get("existing_memories", []),
        steps=_steps_from_dicts(data.get("steps", [])),
        predicted_conflicts=data.get("predicted_conflicts", []),
        gold_conflicts=data.get("gold_conflicts", []),
        resolution_context=data.get("resolution_context", {}),
    )


def _steps_from_dicts(items: Iterable[Any]) -> list[TrajectoryStep]:
    steps: list[TrajectoryStep] = []
    for item in items:
        if isinstance(item, TrajectoryStep):
            steps.append(item)
        elif isinstance(item, dict) and "step_id" in item and "name" in item:
            steps.append(
                TrajectoryStep(
                    step_id=item["step_id"],
                    name=item["name"],
                    input_data=item.get("input_data"),
                    output_data=item.get("output_data"),
                    latency_ms=item.get("latency_ms"),
                    metadata=item.get("metadata", {}),
                )
            )
        else:
            steps.append(
                TrajectoryStep(
                    step_id=f"legacy_step_{len(steps) + 1}",
                    name="legacy_step",
                    output_data=item,
                )
            )
    return steps


def _trajectory_rows(run: MemoryRun) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for name in ("preference_trajectory", "retrieval_trajectory", "conflict_trajectory"):
        trajectory = getattr(run, name)
        if trajectory is not None:
            rows.append({"run_id": run.run_id, "task_id": run.task_id, "type": name, "payload": trajectory.as_dict()})
    for index, event in enumerate(run.latency_events):
        rows.append({"run_id": run.run_id, "task_id": run.task_id, "type": "latency", "index": index, "payload": event})
    return rows


def _summary_markdown(task: MemoryTask, run: MemoryRun, score: MemoryScore) -> str:
    missing = ", ".join(score.breakdown.get("missing_metric_names", [])) or "none"
    return (
        f"# Memory Evaluation Summary\n\n"
        f"- task_id: `{task.task_id}`\n"
        f"- run_id: `{run.run_id}`\n"
        f"- status: `{run.status}`\n"
        f"- overall_score: `{score.overall_score:.4f}`\n"
        f"- metric_coverage: `{score.breakdown.get('metric_coverage', 0.0):.4f}`\n"
        f"- missing_metrics: `{missing}`\n"
    )


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_jsonl(path: Path, rows: Iterable[Any]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")


def _read_jsonl(path: Path) -> Iterable[Any]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]
