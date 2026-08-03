from __future__ import annotations

import math
from typing import Any, Iterable

from evaluation.preference_eval import EvaluationResult, get_field, normalize_text, safe_div

RetrievalEvalResult = EvaluationResult


def memory_key(item: Any) -> str:
    for field_name in ("memory_id", "record_id", "candidate_id", "id", "key"):
        value = get_field(item, field_name)
        if value is not None:
            return str(value)
    memory = get_field(item, "memory")
    if memory is not None:
        return memory_key(memory)
    return normalize_text(get_field(item, "content", item))


def relevance(item: Any) -> float:
    return float(get_field(item, "relevance", get_field(item, "score", 1.0)))


def recall_at_k(retrieved_results: list[Any], relevant_results: list[Any], k: int) -> float:
    relevant_ids = {memory_key(item) for item in relevant_results}
    if not relevant_ids:
        return 0.0
    retrieved_ids = {memory_key(item) for item in retrieved_results[:k]}
    return len(retrieved_ids & relevant_ids) / len(relevant_ids)


def precision_at_k(retrieved_results: list[Any], relevant_results: list[Any], k: int) -> float:
    if k <= 0:
        return 0.0
    relevant_ids = {memory_key(item) for item in relevant_results}
    retrieved_ids = [memory_key(item) for item in retrieved_results[:k]]
    if not retrieved_ids:
        return 0.0
    return len(set(retrieved_ids) & relevant_ids) / k


def mrr(retrieved_results: list[Any], relevant_results: list[Any]) -> float:
    relevant_ids = {memory_key(item) for item in relevant_results}
    if not relevant_ids:
        return 0.0
    for index, item in enumerate(retrieved_results, start=1):
        if memory_key(item) in relevant_ids:
            return 1.0 / index
    return 0.0


def ndcg(retrieved_results: list[Any], relevant_results: list[Any], k: int = 5) -> float:
    relevance_by_id = {memory_key(item): relevance(item) for item in relevant_results}
    if not relevance_by_id:
        return 0.0

    def dcg(values: list[float]) -> float:
        return sum((2**value - 1) / math.log2(rank + 2) for rank, value in enumerate(values))

    actual = [relevance_by_id.get(memory_key(item), 0.0) for item in retrieved_results[:k]]
    ideal = sorted(relevance_by_id.values(), reverse=True)[:k]
    return safe_div(dcg(actual), dcg(ideal))


class RetrievalEvaluator:
    """Evaluate RetrievalResult ranking quality for a query."""

    def evaluate(
        self,
        query: Any = "",
        retrieved_results: Iterable[Any] | None = None,
        relevant_results: Iterable[Any] | None = None,
        *,
        retrieved: Iterable[Any] | None = None,
        golden: Iterable[Any] | None = None,
        k_values: Iterable[int] = (1, 3, 5, 10),
    ) -> EvaluationResult:
        if not isinstance(query, str) and isinstance(relevant_results, str):
            query, retrieved_results, relevant_results = (
                relevant_results,
                query,
                retrieved_results,
            )
        if retrieved is not None:
            retrieved_results = retrieved
        if golden is not None:
            relevant_results = golden
        retrieved_items = list(retrieved_results or [])
        relevant = list(relevant_results or [])
        requested_k_values = {int(k) for k in k_values if int(k) > 0}
        ordered_k_values = sorted(requested_k_values | {1, 3, 5})

        details = {
            "query": query,
            "k_values": ordered_k_values,
            "mrr": mrr(retrieved_items, relevant),
        }
        for k in ordered_k_values:
            details[f"precision_at_{k}"] = precision_at_k(retrieved_items, relevant, k)
            details[f"recall_at_{k}"] = recall_at_k(retrieved_items, relevant, k)
            details[f"ndcg_at_{k}"] = ndcg(retrieved_items, relevant, k)
        details["ndcg"] = details.get("ndcg_at_5", ndcg(retrieved_items, relevant, 5))

        score = sum(
            details[name]
            for name in ("recall_at_1", "recall_at_3", "recall_at_5", "mrr", "ndcg")
        ) / 5
        return EvaluationResult(
            metric_name="memory_retrieval",
            score=score,
            details=details,
        )
