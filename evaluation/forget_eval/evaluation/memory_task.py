from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class RubricSegment:
    """Fine-grained scoring segment inside a MemoryRubric."""

    name: str
    description: str
    weight: float = 1.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "weight": self.weight,
        }


@dataclass
class MemoryRubric:
    """Rubric definition for trajectory-level memory evaluation."""

    rubric_id: str
    target: str
    description: str
    weight: float = 1.0
    judge_type: str = "rule"
    threshold: float = 0.8
    bound_trajectory: str = ""
    segments: list[RubricSegment] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.bound_trajectory:
            self.bound_trajectory = f"{self.target}_trajectory"

    def as_dict(self) -> dict[str, Any]:
        return {
            "rubric_id": self.rubric_id,
            "target": self.target,
            "description": self.description,
            "weight": self.weight,
            "judge_type": self.judge_type,
            "threshold": self.threshold,
            "bound_trajectory": self.bound_trajectory,
            "segments": [segment.as_dict() for segment in self.segments],
            "metadata": self.metadata,
        }


@dataclass
class MemoryTask:
    """Task-level configuration for a Memory Agent evaluation run."""

    task_id: str
    description: str = ""
    rubrics: list[MemoryRubric] = field(default_factory=list)
    gold_data: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "description": self.description,
            "rubrics": [rubric.as_dict() for rubric in self.rubrics],
            "gold_data": self.gold_data,
            "metadata": self.metadata,
        }
