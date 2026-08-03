from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class RubricScore:
    rubric_id: str
    target: str
    score: float
    passed: bool
    reason: str
    judge_type: str
    evidence: list[str] = field(default_factory=list)
    raw_score: Optional[float] = None
    weight: float = 1.0
    segment_scores: dict[str, float] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "rubric_id": self.rubric_id,
            "target": self.target,
            "score": self.score,
            "passed": self.passed,
            "reason": self.reason,
            "judge_type": self.judge_type,
            "evidence": self.evidence,
            "raw_score": self.raw_score,
            "weight": self.weight,
            "segment_scores": self.segment_scores,
        }


@dataclass
class MemoryScore:
    overall_score: float = 0.0
    preference_score: float = 0.0
    retrieval_score: float = 0.0
    conflict_score: float = 0.0
    latency_score: float = 0.0
    rubric_scores: dict[str, list[RubricScore]] = field(default_factory=dict)
    metric_scores: dict[str, float] = field(default_factory=dict)
    judge_details: dict[str, Any] = field(default_factory=dict)
    breakdown: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "overall_score": self.overall_score,
            "preference_score": self.preference_score,
            "retrieval_score": self.retrieval_score,
            "conflict_score": self.conflict_score,
            "latency_score": self.latency_score,
            "metric_scores": self.metric_scores,
            "rubric_scores": {
                target: [score.as_dict() for score in scores]
                for target, scores in self.rubric_scores.items()
            },
            "judge_details": self.judge_details,
            "breakdown": self.breakdown,
        }
