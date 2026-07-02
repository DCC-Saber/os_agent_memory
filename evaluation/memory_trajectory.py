from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class TrajectoryStep:
    """Step-level record that makes a memory evaluation decision reproducible."""

    step_id: str
    name: str
    input_data: Any = None
    output_data: Any = None
    latency_ms: Optional[float] = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "step_id": self.step_id,
            "name": self.name,
            "input_data": self.input_data,
            "output_data": self.output_data,
            "latency_ms": self.latency_ms,
            "metadata": self.metadata,
        }


@dataclass
class PreferenceTrajectory:
    """Trajectory for preference extraction evaluation."""

    input_events: list[Any] = field(default_factory=list)
    steps: list[TrajectoryStep] = field(default_factory=list)
    predicted_preferences: list[Any] = field(default_factory=list)
    gold_preferences: list[Any] = field(default_factory=list)
    context: dict[str, Any] = field(default_factory=dict)

    @property
    def extraction_steps(self) -> list[Any]:
        return self.steps

    def is_empty(self) -> bool:
        return not self.input_events and not self.predicted_preferences and not self.gold_preferences

    def as_dict(self) -> dict[str, Any]:
        return {
            "input_events": self.input_events,
            "steps": [step.as_dict() if hasattr(step, "as_dict") else step for step in self.steps],
            "predicted_preferences": self.predicted_preferences,
            "gold_preferences": self.gold_preferences,
            "context": self.context,
        }


@dataclass
class RetrievalTrajectory:
    """Trajectory for memory retrieval evaluation."""

    query: str = ""
    steps: list[TrajectoryStep] = field(default_factory=list)
    retrieved_results: list[Any] = field(default_factory=list)
    relevant_results: list[Any] = field(default_factory=list)
    ranking_context: dict[str, Any] = field(default_factory=dict)

    @property
    def retrieval_steps(self) -> list[Any]:
        return self.steps

    def is_empty(self) -> bool:
        return not self.query and not self.retrieved_results and not self.relevant_results

    def as_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "steps": [step.as_dict() if hasattr(step, "as_dict") else step for step in self.steps],
            "retrieved_results": self.retrieved_results,
            "relevant_results": self.relevant_results,
            "ranking_context": self.ranking_context,
        }


@dataclass
class ConflictTrajectory:
    """Trajectory for conflict detection and resolution evaluation."""

    candidate_memory: Any = None
    existing_memories: list[Any] = field(default_factory=list)
    steps: list[TrajectoryStep] = field(default_factory=list)
    predicted_conflicts: list[Any] = field(default_factory=list)
    gold_conflicts: list[Any] = field(default_factory=list)
    resolution_context: dict[str, Any] = field(default_factory=dict)

    @property
    def comparison_steps(self) -> list[Any]:
        return self.steps

    def is_empty(self) -> bool:
        return (
            self.candidate_memory is None
            and not self.existing_memories
            and not self.predicted_conflicts
            and not self.gold_conflicts
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "candidate_memory": self.candidate_memory,
            "existing_memories": self.existing_memories,
            "steps": [step.as_dict() if hasattr(step, "as_dict") else step for step in self.steps],
            "predicted_conflicts": self.predicted_conflicts,
            "gold_conflicts": self.gold_conflicts,
            "resolution_context": self.resolution_context,
        }


@dataclass
class MemoryRun:
    """Complete trajectory record for one memory-system evaluation run."""

    task_id: str
    run_id: str = ""
    status: str = "completed"
    error: Optional[str] = None
    preference_trajectory: Optional[PreferenceTrajectory] = None
    retrieval_trajectory: Optional[RetrievalTrajectory] = None
    conflict_trajectory: Optional[ConflictTrajectory] = None
    latency_events: list[Any] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def has_any_trajectory(self) -> bool:
        return any(
            trajectory is not None
            for trajectory in (
                self.preference_trajectory,
                self.retrieval_trajectory,
                self.conflict_trajectory,
            )
        )

    def has_any_events(self) -> bool:
        trajectories = [
            self.preference_trajectory,
            self.retrieval_trajectory,
            self.conflict_trajectory,
        ]
        has_trajectory_events = any(
            trajectory is not None and not trajectory.is_empty()
            for trajectory in trajectories
        )
        return has_trajectory_events or bool(self.latency_events)

    def as_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "task_id": self.task_id,
            "status": self.status,
            "error": self.error,
            "preference_trajectory": (
                self.preference_trajectory.as_dict()
                if self.preference_trajectory is not None
                else None
            ),
            "retrieval_trajectory": (
                self.retrieval_trajectory.as_dict()
                if self.retrieval_trajectory is not None
                else None
            ),
            "conflict_trajectory": (
                self.conflict_trajectory.as_dict()
                if self.conflict_trajectory is not None
                else None
            ),
            "latency_events": self.latency_events,
            "metadata": self.metadata,
        }
