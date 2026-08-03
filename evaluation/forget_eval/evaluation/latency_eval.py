from __future__ import annotations

import math
import time
from statistics import mean, pstdev
from typing import Any, Callable, Iterable

from evaluation.preference_eval import EvaluationResult, get_field

LatencyStats = EvaluationResult


def latency_value(item: Any) -> float:
    if isinstance(item, (int, float)):
        return float(item)
    for field_name in ("latency_ms", "duration_ms", "elapsed_ms", "latency", "duration"):
        value = get_field(item, field_name)
        if value is not None:
            return float(value)
    raise ValueError(f"Cannot read latency value from {item!r}")


def percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * q
    lower = math.floor(rank)
    upper = math.ceil(rank)
    if lower == upper:
        return ordered[int(rank)]
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (rank - lower)


class LatencyEvaluator:
    """Evaluate runtime latency distribution in milliseconds."""

    def __init__(
        self,
        target_p95_ms: float = 500.0,
        target_p99_ms: float = 500.0,
        min_sample_size: int = 100,
    ) -> None:
        self.target_p95_ms = float(target_p95_ms)
        self.target_p99_ms = float(target_p99_ms)
        self.min_sample_size = int(min_sample_size)

    def measure_latency(
        self,
        operation: Callable[[], Any],
        iterations: int = 1000,
        raise_on_error: bool = False,
    ) -> LatencyStats:
        values: list[float] = []
        errors: list[str] = []
        for _ in range(iterations):
            started_at = time.perf_counter()
            try:
                operation()
            except Exception as exc:  # pragma: no cover - exercised by callers when needed.
                if raise_on_error:
                    raise
                errors.append(repr(exc))
            finally:
                elapsed_ms = (time.perf_counter() - started_at) * 1000
                values.append(elapsed_ms)

        result = self.evaluate(values)
        error_count = len(errors)
        result.details["iterations"] = iterations
        result.details["errors"] = errors
        result.details["error_count"] = error_count
        result.details["success_count"] = iterations - error_count
        result.details["success"] = error_count == 0
        return result

    def evaluate(self, latency_logs: Iterable[Any]) -> EvaluationResult:
        values = [latency_value(item) for item in latency_logs]
        p95 = percentile(values, 0.95)
        p99 = percentile(values, 0.99)
        details = {
            "p50": percentile(values, 0.50),
            "p90": percentile(values, 0.90),
            "p95": p95,
            "p99": p99,
            "avg": mean(values) if values else 0.0,
            "min": min(values) if values else 0.0,
            "max": max(values) if values else 0.0,
            "std": pstdev(values) if values else 0.0,
            "count": len(values),
            "sample_size_pass": len(values) >= self.min_sample_size,
            "p95_pass": p95 <= self.target_p95_ms if values else False,
            "p99_pass": p99 <= self.target_p99_ms if values else False,
            "target_p95_ms": self.target_p95_ms,
            "target_p99_ms": self.target_p99_ms,
            "min_sample_size": self.min_sample_size,
            "sample_confidence": _sample_confidence(len(values), self.min_sample_size),
            "score_mode": "sla_p95_p99_ratio",
        }
        sla_score = (
            (
                _sla_ratio_score(p95, self.target_p95_ms)
                + _sla_ratio_score(p99, self.target_p99_ms)
            )
            / 2
            if values
            else 0.0
        )
        score = sla_score * details["sample_confidence"]
        details["sla_score"] = sla_score
        return EvaluationResult(
            metric_name="latency",
            score=score,
            details=details,
        )


def _sla_ratio_score(observed_ms: float, target_ms: float) -> float:
    if target_ms <= 0:
        return 0.0
    if observed_ms <= target_ms:
        return 1.0
    return max(0.0, min(1.0, target_ms / observed_ms))


def _sample_confidence(count: int, min_sample_size: int) -> float:
    if count <= 0:
        return 0.0
    if min_sample_size <= 1 or count >= min_sample_size:
        return 1.0
    return 0.5 + 0.5 * (count / min_sample_size)
