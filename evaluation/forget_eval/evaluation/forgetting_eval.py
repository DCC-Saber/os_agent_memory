from __future__ import annotations

from typing import Any, Iterable

from evaluation.preference_eval import EvaluationResult
from evaluation.retrieval_eval import memory_key


def _value(obj: Any, field_name: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(field_name, default)
    return getattr(obj, field_name, default)


def _id_set(items: Iterable[Any]) -> set[str]:
    return {memory_key(item) for item in items}


def _safe_div(numerator: float, denominator: float) -> float:
    return numerator / denominator if denominator else 0.0


class ForgettingEvaluator:
    """Evaluate forget-operation success and side effects."""

    def __init__(
        self,
        retriever: Any = None,
        expected_forget_memories: Iterable[Any] = (),
    ) -> None:
        self.retriever = retriever
        self.expected_forget_ids = _id_set(expected_forget_memories)

    def evaluate_forget_success_rate(self, forget_ops: list[Any]) -> float:
        """Success rate = successfully deleted memories / memories that should be deleted."""
        expected_ids, deleted_ids = self._collect_expected_and_deleted_ids(forget_ops)
        return _safe_div(len(expected_ids & deleted_ids), len(expected_ids))

    def evaluate_false_delete_rate(self, forget_ops: list[Any]) -> float:
        """False delete rate = memories deleted by mistake / total deleted memories."""
        expected_ids, deleted_ids = self._collect_expected_and_deleted_ids(forget_ops)
        false_deleted_ids = self._collect_false_deleted_ids(forget_ops)
        if not false_deleted_ids:
            false_deleted_ids = deleted_ids - expected_ids
        return _safe_div(len(false_deleted_ids), len(deleted_ids))

    def evaluate_information_leakage(self, query: str) -> float:
        """Leakage rate = forgotten memories still retrievable / memories that should be deleted."""
        if self.retriever is None:
            return 0.0

        results = self.retriever.retrieve(query)
        retrieved_ids = _id_set(results or [])
        leaked_ids = retrieved_ids & self.expected_forget_ids
        return _safe_div(len(leaked_ids), len(self.expected_forget_ids))

    def evaluate(
        self,
        expected_forget_memories: Iterable[Any],
        expected_retain_memories: Iterable[Any],
        forget_result: Any,
        retrieved_after_forget: Iterable[Any] = (),
    ) -> EvaluationResult:
        expected_forget_ids = _id_set(expected_forget_memories)
        expected_retain_ids = _id_set(expected_retain_memories)
        deleted_ids = set(_value(forget_result, "deleted_memory_ids", []) or [])
        invalidated_ids = set(_value(forget_result, "invalidated_memory_ids", []) or [])
        retrieved_ids = _id_set(retrieved_after_forget)

        correctly_deleted = deleted_ids & expected_forget_ids
        false_deleted = deleted_ids & expected_retain_ids
        correctly_invalidated = invalidated_ids & expected_forget_ids
        leaked_ids = retrieved_ids & expected_forget_ids

        forget_success_rate = _safe_div(len(correctly_deleted), len(expected_forget_ids))
        false_delete_rate = _safe_div(len(false_deleted), len(deleted_ids))
        index_invalidation_rate = _safe_div(
            len(correctly_invalidated),
            len(expected_forget_ids),
        )
        leakage_rate = _safe_div(len(leaked_ids), len(expected_forget_ids))

        score = (
            forget_success_rate
            + index_invalidation_rate
            + (1.0 - false_delete_rate)
            + (1.0 - leakage_rate)
        ) / 4

        return EvaluationResult(
            metric_name="memory_forgetting",
            score=score,
            details={
                "forget_success_rate": forget_success_rate,
                "false_delete_rate": false_delete_rate,
                "index_invalidation_rate": index_invalidation_rate,
                "leakage_rate": leakage_rate,
                "expected_forget_ids": sorted(expected_forget_ids),
                "expected_retain_ids": sorted(expected_retain_ids),
                "deleted_ids": sorted(deleted_ids),
                "invalidated_ids": sorted(invalidated_ids),
                "leaked_ids": sorted(leaked_ids),
            },
        )

    def _collect_expected_and_deleted_ids(self, forget_ops: list[Any]) -> tuple[set[str], set[str]]:
        expected_ids: set[str] = set()
        deleted_ids: set[str] = set()
        for op in forget_ops:
            expected_ids.update(self._ids_from_op(op, "expected_memory_ids"))
            expected_ids.update(self._ids_from_op(op, "target_memory_ids"))
            expected_ids.update(self._ids_from_op(op, "matched_memory_ids"))
            deleted_ids.update(self._ids_from_op(op, "deleted_memory_ids"))

            result = self._metadata_value(op, "forget_result")
            if result is not None:
                expected_ids.update(_value(result, "matched_memory_ids", []) or [])
                deleted_ids.update(_value(result, "deleted_memory_ids", []) or [])

        if not expected_ids:
            expected_ids.update(self.expected_forget_ids)
        return expected_ids, deleted_ids

    def _collect_false_deleted_ids(self, forget_ops: list[Any]) -> set[str]:
        false_deleted_ids: set[str] = set()
        for op in forget_ops:
            false_deleted_ids.update(self._ids_from_op(op, "false_deleted_memory_ids"))
            false_deleted_ids.update(self._ids_from_op(op, "unexpected_deleted_memory_ids"))
        return false_deleted_ids

    def _ids_from_op(self, op: Any, field_name: str) -> set[str]:
        value = _value(op, field_name)
        if value is None:
            value = self._metadata_value(op, field_name)
        return {str(item) for item in (value or [])}

    @staticmethod
    def _metadata_value(op: Any, field_name: str) -> Any:
        if isinstance(op, dict):
            metadata = op.get("metadata")
            if isinstance(metadata, dict) and field_name in metadata:
                return metadata.get(field_name)
            if field_name in op:
                return op.get(field_name)
            command = op.get("command")
            command_metadata = _value(command, "metadata")
            if isinstance(command_metadata, dict):
                return command_metadata.get(field_name)
            return None

        metadata = getattr(op, "metadata", None)
        if isinstance(metadata, dict) and field_name in metadata:
            return metadata.get(field_name)
        command = getattr(op, "command", None)
        command_metadata = _value(command, "metadata")
        if isinstance(command_metadata, dict):
            return command_metadata.get(field_name)
        return None
