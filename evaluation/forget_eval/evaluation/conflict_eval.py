from __future__ import annotations

from typing import Any, Iterable

from evaluation.preference_eval import (
    EvaluationResult,
    get_field,
    normalize_text,
    precision_recall_f1,
    safe_div,
)


SUPPORTED_ACTIONS = {"duplicate", "merge", "conflict", "update", "new"}
ConflictEvalResult = EvaluationResult


def conflict_action(item: Any) -> str:
    for field_name in ("action", "relation", "conflict_type", "type", "label", "status"):
        value = get_field(item, field_name)
        if value is not None:
            normalized = normalize_text(value)
            if normalized in SUPPORTED_ACTIONS:
                return normalized
    return "new"


def conflict_subject(item: Any) -> str:
    existing_id = (
        get_field(item, "existing_memory_id")
        or get_field(item, "old_memory_id")
        or get_field(item, "source_memory_id")
    )
    candidate_id = (
        get_field(item, "candidate_id")
        or get_field(item, "new_memory_id")
        or get_field(item, "target_memory_id")
    )
    if existing_id is not None or candidate_id is not None:
        return f"{existing_id or ''}->{candidate_id or ''}"

    for field_name in ("conflict_id", "memory_id", "record_id", "id", "key"):
        value = get_field(item, field_name)
        if value is not None:
            return str(value)
    return normalize_text(get_field(item, "content", item))


def conflict_key(item: Any) -> str:
    return f"{conflict_subject(item)}::{conflict_action(item)}"


class ConflictEvaluator:
    """Evaluate duplicate/merge/conflict/update/new decisions."""

    def __init__(self, empty_gold_is_success: bool = False) -> None:
        self.empty_gold_is_success = empty_gold_is_success

    def evaluate_conflict_detection(
        self,
        detected: Iterable[Any],
        golden: Iterable[Any],
    ) -> ConflictEvalResult:
        return self.evaluate(
            gold_conflicts=golden,
            predicted_conflicts=detected,
        )

    def evaluate(
        self,
        gold_conflicts: Iterable[Any] | None = None,
        predicted_conflicts: Iterable[Any] | None = None,
        *,
        detected: Iterable[Any] | None = None,
        golden: Iterable[Any] | None = None,
    ) -> EvaluationResult:
        if golden is not None:
            gold_conflicts = golden
        if detected is not None:
            predicted_conflicts = detected
        gold = list(gold_conflicts or [])
        predicted = list(predicted_conflicts or [])
        empty_success = self.empty_gold_is_success and not gold and not predicted

        metrics = precision_recall_f1(
            [conflict_key(item) for item in predicted],
            [conflict_key(item) for item in gold],
        )
        if empty_success:
            metrics = {
                "precision": 1.0,
                "recall": 1.0,
                "f1": 1.0,
                "true_positive": 0,
                "false_positive": 0,
                "false_negative": 0,
            }
        accuracy = self._accuracy(gold, predicted)
        detection_accuracy = self._detection_accuracy(gold, predicted)
        resolution_accuracy = self._resolution_accuracy(gold, predicted)
        if empty_success:
            accuracy = 1.0
            detection_accuracy = 1.0
            resolution_accuracy = 1.0
        false_positive_rate = safe_div(
            metrics["false_positive"],
            metrics["true_positive"] + metrics["false_positive"],
        )

        return EvaluationResult(
            metric_name="conflict_detection",
            score=metrics["f1"],
            details={
                "precision": metrics["precision"],
                "recall": metrics["recall"],
                "f1": metrics["f1"],
                "accuracy": accuracy,
                "detection_accuracy": detection_accuracy,
                "resolution_accuracy": resolution_accuracy,
                "false_positive_rate": false_positive_rate,
                "supported_actions": sorted(SUPPORTED_ACTIONS),
                "true_positive": metrics["true_positive"],
                "false_positive": metrics["false_positive"],
                "false_negative": metrics["false_negative"],
            },
        )

    @staticmethod
    def _accuracy(gold: list[Any], predicted: list[Any]) -> float:
        if not gold:
            return 0.0
        predicted_by_subject = {
            conflict_subject(item): conflict_action(item)
            for item in predicted
        }
        correct = 0
        for item in gold:
            subject = conflict_subject(item)
            if predicted_by_subject.get(subject) == conflict_action(item):
                correct += 1
        return safe_div(correct, len(gold))

    @staticmethod
    def _detection_accuracy(gold: list[Any], predicted: list[Any]) -> float:
        if not gold:
            return 0.0
        predicted_subjects = {conflict_subject(item) for item in predicted}
        gold_subjects = {conflict_subject(item) for item in gold}
        return safe_div(len(gold_subjects & predicted_subjects), len(gold_subjects))

    @staticmethod
    def _resolution_accuracy(gold: list[Any], predicted: list[Any]) -> float:
        predicted_by_subject = {
            conflict_subject(item): conflict_action(item)
            for item in predicted
        }
        comparable = [
            item
            for item in gold
            if conflict_subject(item) in predicted_by_subject
        ]
        if not comparable:
            return 0.0
        correct = sum(
            1
            for item in comparable
            if predicted_by_subject[conflict_subject(item)] == conflict_action(item)
        )
        return safe_div(correct, len(comparable))
