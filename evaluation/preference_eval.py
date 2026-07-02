from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Iterable


@dataclass
class EvaluationResult:
    metric_name: str
    score: float
    details: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "metric_name": self.metric_name,
            "score": self.score,
            "details": self.details,
        }


def get_field(obj: Any, field_name: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(field_name, default)
    return getattr(obj, field_name, default)


def normalize_text(value: Any) -> str:
    return " ".join(str(value).strip().lower().split())


def candidate_key(candidate: Any) -> str:
    for field_name in ("canonical_id", "candidate_id", "memory_id", "record_id", "id", "key"):
        value = get_field(candidate, field_name)
        if value is not None:
            return str(value)
    return normalize_text(get_field(candidate, "content", candidate))


PreferenceEvalResult = EvaluationResult


def safe_div(numerator: float, denominator: float) -> float:
    return numerator / denominator if denominator else 0.0


def precision_recall_f1(predicted: Iterable[Any], golden: Iterable[Any]) -> dict[str, float]:
    predicted_keys = {candidate_key(item) for item in predicted}
    golden_keys = {candidate_key(item) for item in golden}

    true_positive = len(predicted_keys & golden_keys)
    false_positive = len(predicted_keys - golden_keys)
    false_negative = len(golden_keys - predicted_keys)

    precision = safe_div(true_positive, true_positive + false_positive)
    recall = safe_div(true_positive, true_positive + false_negative)
    f1 = safe_div(2 * precision * recall, precision + recall)

    return {
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "true_positive": true_positive,
        "false_positive": false_positive,
        "false_negative": false_negative,
    }


def precision_recall_f1_with_matching(
    predicted: Iterable[Any],
    golden: Iterable[Any],
    *,
    key_fn: Callable[[Any], str] = candidate_key,
    comparator: Callable[[Any, Any], bool] | None = None,
) -> dict[str, float]:
    predicted_items = list(predicted)
    golden_items = list(golden)
    matched_gold_indexes: set[int] = set()
    true_positive = 0

    for predicted_item in predicted_items:
        match_index = None
        for index, gold_item in enumerate(golden_items):
            if index in matched_gold_indexes:
                continue
            if comparator is not None:
                matched = comparator(predicted_item, gold_item)
            else:
                matched = key_fn(predicted_item) == key_fn(gold_item)
            if matched:
                match_index = index
                break
        if match_index is not None:
            matched_gold_indexes.add(match_index)
            true_positive += 1

    false_positive = len(predicted_items) - true_positive
    false_negative = len(golden_items) - true_positive
    precision = safe_div(true_positive, true_positive + false_positive)
    recall = safe_div(true_positive, true_positive + false_negative)
    f1 = safe_div(2 * precision * recall, precision + recall)
    return {
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "true_positive": true_positive,
        "false_positive": false_positive,
        "false_negative": false_negative,
    }


def preference_type(candidate: Any) -> str:
    for field_name in ("preference_type", "memory_type", "type", "category"):
        value = get_field(candidate, field_name)
        if value is not None:
            normalized = normalize_text(value)
            if normalized:
                return normalized
    return "unknown"


def confidence(candidate: Any) -> float | None:
    value = get_field(candidate, "confidence")
    if value is None:
        return None
    return max(0.0, min(1.0, float(value)))


def confidence_calibration(
    predicted: Iterable[Any],
    golden: Iterable[Any],
    bucket_count: int = 5,
) -> dict[str, Any]:
    predicted_items = list(predicted)
    golden_keys = {candidate_key(item) for item in golden}
    rows: list[tuple[float, float]] = []
    for item in predicted_items:
        item_confidence = confidence(item)
        if item_confidence is None:
            continue
        correctness = 1.0 if candidate_key(item) in golden_keys else 0.0
        rows.append((item_confidence, correctness))

    if not rows:
        return {
            "calibration_error": 0.0,
            "avg_confidence": 0.0,
            "accuracy": 0.0,
            "confidence_accuracy_gap": 0.0,
            "bucket_count": bucket_count,
            "buckets": [],
        }

    buckets: list[dict[str, Any]] = []
    total = len(rows)
    calibration_error = 0.0
    for index in range(bucket_count):
        lower = index / bucket_count
        upper = (index + 1) / bucket_count
        if index == bucket_count - 1:
            bucket_rows = [(conf, ok) for conf, ok in rows if lower <= conf <= upper]
        else:
            bucket_rows = [(conf, ok) for conf, ok in rows if lower <= conf < upper]
        bucket_confidence = safe_div(sum(conf for conf, _ in bucket_rows), len(bucket_rows))
        bucket_accuracy = safe_div(sum(ok for _, ok in bucket_rows), len(bucket_rows))
        bucket_error = abs(bucket_confidence - bucket_accuracy)
        calibration_error += (len(bucket_rows) / total) * bucket_error
        buckets.append(
            {
                "range": [lower, upper],
                "count": len(bucket_rows),
                "avg_confidence": bucket_confidence,
                "accuracy": bucket_accuracy,
                "gap": bucket_error,
            }
        )

    avg_confidence = safe_div(sum(conf for conf, _ in rows), total)
    accuracy = safe_div(sum(ok for _, ok in rows), total)
    return {
        "calibration_error": calibration_error,
        "avg_confidence": avg_confidence,
        "accuracy": accuracy,
        "confidence_accuracy_gap": abs(avg_confidence - accuracy),
        "bucket_count": bucket_count,
        "buckets": buckets,
    }


def metrics_by_type(predicted: Iterable[Any], golden: Iterable[Any]) -> dict[str, dict[str, float]]:
    predicted_items = list(predicted)
    golden_items = list(golden)
    type_names = {
        preference_type(item)
        for item in predicted_items + golden_items
    }
    return {
        type_name: precision_recall_f1(
            [item for item in predicted_items if preference_type(item) == type_name],
            [item for item in golden_items if preference_type(item) == type_name],
        )
        for type_name in sorted(type_names)
    }


class PreferenceEvaluator:
    """Evaluate MemoryCandidate preference extraction outputs."""

    def __init__(
        self,
        empty_gold_is_success: bool = False,
        alias_map: dict[str, str] | None = None,
        comparator: Callable[[Any, Any], bool] | None = None,
    ) -> None:
        self.empty_gold_is_success = empty_gold_is_success
        self.alias_map = {
            normalize_text(key): normalize_text(value)
            for key, value in (alias_map or {}).items()
        }
        self.comparator = comparator

    def evaluate(
        self,
        extracted: Iterable[Any] | None = None,
        golden: Iterable[Any] | None = None,
        *,
        gold_preferences: Iterable[Any] | None = None,
        predicted_preferences: Iterable[Any] | None = None,
    ) -> EvaluationResult:
        if gold_preferences is not None:
            golden = gold_preferences
        if predicted_preferences is not None:
            extracted = predicted_preferences
        gold = list(golden or [])
        predicted = list(extracted or [])

        metrics = precision_recall_f1_with_matching(
            predicted,
            gold,
            key_fn=self._match_key,
            comparator=self.comparator,
        )
        if self.empty_gold_is_success and not gold and not predicted:
            metrics = {
                "precision": 1.0,
                "recall": 1.0,
                "f1": 1.0,
                "true_positive": 0,
                "false_positive": 0,
                "false_negative": 0,
            }
        return EvaluationResult(
            metric_name="preference_extraction",
            score=metrics["f1"],
            details={
                "precision": metrics["precision"],
                "recall": metrics["recall"],
                "f1": metrics["f1"],
                "true_positive": metrics["true_positive"],
                "false_positive": metrics["false_positive"],
                "false_negative": metrics["false_negative"],
                "confidence_calibration": confidence_calibration(predicted, gold),
                "by_type": metrics_by_type(predicted, gold),
                "matching": {
                    "mode": "comparator" if self.comparator is not None else "canonical_key",
                    "alias_count": len(self.alias_map),
                },
            },
        )

    def _match_key(self, candidate: Any) -> str:
        key = normalize_text(candidate_key(candidate))
        return self.alias_map.get(key, key)
