from __future__ import annotations

from pathlib import Path
from typing import Any

from evaluation.artifacts import load_eval_artifacts
from evaluation.memory_judge import MemoryJudge
from evaluation.memory_score import MemoryScore


def replay_eval_artifact(input_dir: str | Path, **judge_kwargs: Any) -> MemoryScore:
    artifact = load_eval_artifacts(input_dir)
    return MemoryJudge(**judge_kwargs).evaluate_memory_run(
        task=artifact["task"],
        run=artifact["run"],
    )
