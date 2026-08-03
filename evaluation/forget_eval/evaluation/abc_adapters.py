from __future__ import annotations

import time
from typing import Any, Callable, Iterable, Optional

from evaluation.memory_trajectory import (
    ConflictTrajectory,
    MemoryRun,
    PreferenceTrajectory,
    RetrievalTrajectory,
    TrajectoryStep,
)


def get_field(obj: Any, field_name: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(field_name, default)
    return getattr(obj, field_name, default)


def normalize_name(value: Any) -> str:
    return str(value).strip().lower()


def event_kind(event: Any) -> str:
    event_type = get_field(event, "event_type", "")
    source = get_field(event, "source", "")
    return f"{normalize_name(event_type)} {normalize_name(source)}"


def call_with_latency(operation: Callable[[], Any]) -> tuple[Any, float]:
    started_at = time.perf_counter()
    result = operation()
    elapsed_ms = (time.perf_counter() - started_at) * 1000
    return result, elapsed_ms


class MemoryEvaluationAdapter:
    """Adapter layer for Phase 1 A/B/C outputs without importing or modifying them."""

    @classmethod
    def build_preference_trajectory(
        cls,
        input_events: Iterable[Any],
        gold_preferences: Optional[Iterable[Any]] = None,
        predicted_preferences: Optional[Iterable[Any]] = None,
        extractor: Any = None,
        include_implicit: bool = True,
        context: Optional[dict[str, Any]] = None,
    ) -> PreferenceTrajectory:
        events = list(input_events)
        predicted = list(predicted_preferences or [])
        extraction_steps: list[TrajectoryStep] = []

        if extractor is not None and predicted_preferences is None:
            event_predictions, event_steps = cls._extract_preferences_from_events(extractor, events)
            predicted.extend(event_predictions)
            extraction_steps.extend(event_steps)

            if include_implicit and hasattr(extractor, "extract_implicit_preference"):
                implicit, elapsed_ms = call_with_latency(
                    lambda: extractor.extract_implicit_preference(events)
                )
                implicit_list = list(implicit or [])
                predicted.extend(implicit_list)
                extraction_steps.append(
                    TrajectoryStep(
                        step_id=f"preference_implicit_{len(extraction_steps) + 1}",
                        name="extract_implicit_preference",
                        input_data={"input_count": len(events)},
                        output_data={"output_count": len(implicit_list)},
                        latency_ms=elapsed_ms,
                    )
                )

        return PreferenceTrajectory(
            input_events=events,
            steps=extraction_steps,
            predicted_preferences=predicted,
            gold_preferences=list(gold_preferences or []),
            context=context or {},
        )

    @classmethod
    def build_retrieval_trajectory(
        cls,
        query: str,
        relevant_results: Iterable[Any],
        retrieved_results: Optional[Iterable[Any]] = None,
        retriever: Any = None,
        top_k: int = 5,
        ranking_context: Optional[dict[str, Any]] = None,
        **retrieve_kwargs: Any,
    ) -> RetrievalTrajectory:
        steps: list[TrajectoryStep] = []
        if retrieved_results is None:
            if retriever is None or not hasattr(retriever, "retrieve"):
                raise ValueError("retrieved_results or retriever.retrieve() is required")
            retrieved, elapsed_ms = call_with_latency(
                lambda: cls._retrieve_with_fallbacks(
                    retriever,
                    query=query,
                    top_k=top_k,
                    retrieve_kwargs=retrieve_kwargs,
                )
            )
            retrieved_results = retrieved
            steps.append(
                TrajectoryStep(
                    step_id="retrieval_1",
                    name="retrieve",
                    input_data={"query": query, "top_k": top_k, **retrieve_kwargs},
                    output_data={"retriever": type(retriever).__name__},
                    latency_ms=elapsed_ms,
                )
            )

        context = dict(ranking_context or {})
        context.setdefault("top_k", top_k)
        context.update(retrieve_kwargs)

        return RetrievalTrajectory(
            query=query,
            steps=steps,
            retrieved_results=list(retrieved_results or []),
            relevant_results=list(relevant_results or []),
            ranking_context=context,
        )

    @classmethod
    def build_conflict_trajectory(
        cls,
        gold_conflicts: Iterable[Any],
        predicted_conflicts: Optional[Iterable[Any]] = None,
        conflict_detector: Any = None,
        candidate_memory: Any = None,
        existing_memories: Optional[Iterable[Any]] = None,
        resolution_context: Optional[dict[str, Any]] = None,
        **detect_kwargs: Any,
    ) -> ConflictTrajectory:
        existing = list(existing_memories or [])
        steps: list[TrajectoryStep] = []

        if predicted_conflicts is None:
            predicted_conflicts, steps = cls._detect_conflicts(
                conflict_detector=conflict_detector,
                candidate_memory=candidate_memory,
                existing_memories=existing,
                detect_kwargs=detect_kwargs,
            )

        return ConflictTrajectory(
            candidate_memory=candidate_memory,
            existing_memories=existing,
            steps=steps,
            predicted_conflicts=list(predicted_conflicts or []),
            gold_conflicts=list(gold_conflicts or []),
            resolution_context=resolution_context or {},
        )

    @classmethod
    def build_memory_run(
        cls,
        run_id: str,
        task_id: str,
        preference_trajectory: Optional[PreferenceTrajectory] = None,
        retrieval_trajectory: Optional[RetrievalTrajectory] = None,
        conflict_trajectory: Optional[ConflictTrajectory] = None,
        latency_events: Optional[Iterable[Any]] = None,
        status: str = "completed",
        error: Optional[str] = None,
        metadata: Optional[dict[str, Any]] = None,
    ) -> MemoryRun:
        return MemoryRun(
            run_id=run_id,
            task_id=task_id,
            status=status,
            error=error,
            preference_trajectory=preference_trajectory,
            retrieval_trajectory=retrieval_trajectory,
            conflict_trajectory=conflict_trajectory,
            latency_events=list(latency_events or []),
            metadata=metadata or {},
        )

    @classmethod
    def _extract_preferences_from_events(
        cls,
        extractor: Any,
        events: list[Any],
    ) -> tuple[list[Any], list[TrajectoryStep]]:
        predicted: list[Any] = []
        steps: list[TrajectoryStep] = []
        for event in events:
            method_name = cls._preference_method_for_event(extractor, event)
            if method_name is None:
                continue
            method = getattr(extractor, method_name)
            if method_name == "extract_explicit_preference":
                content = get_field(event, "content", "")
                result, elapsed_ms = call_with_latency(
                    lambda method=method, content=content: method(content)
                )
            else:
                result, elapsed_ms = call_with_latency(lambda method=method, event=event: method(event))
            result_list = list(result or [])
            predicted.extend(result_list)
            steps.append(
                TrajectoryStep(
                    step_id=f"preference_event_{len(steps) + 1}",
                    name=method_name,
                    input_data={"event_id": get_field(event, "event_id", get_field(event, "id"))},
                    output_data={"output_count": len(result_list)},
                    latency_ms=elapsed_ms,
                )
            )
        return predicted, steps

    @staticmethod
    def _preference_method_for_event(extractor: Any, event: Any) -> Optional[str]:
        kind = event_kind(event)
        if "tool_result" in kind and hasattr(extractor, "extract_from_tool_result"):
            return "extract_from_tool_result"
        if "conversation" in kind and hasattr(extractor, "extract_from_conversation"):
            return "extract_from_conversation"
        content = get_field(event, "content")
        if content is not None and hasattr(extractor, "extract_explicit_preference"):
            return "extract_explicit_preference"
        return None

    @classmethod
    def _detect_conflicts(
        cls,
        conflict_detector: Any,
        candidate_memory: Any,
        existing_memories: list[Any],
        detect_kwargs: dict[str, Any],
    ) -> tuple[list[Any], list[TrajectoryStep]]:
        if conflict_detector is None:
            raise ValueError("predicted_conflicts or conflict_detector is required")

        for method_name in ("detect_conflicts", "resolve_conflicts", "detect", "resolve", "compare"):
            if hasattr(conflict_detector, method_name):
                method = getattr(conflict_detector, method_name)
                result, elapsed_ms = call_with_latency(
                    lambda method=method: method(
                        candidate_memory=candidate_memory,
                        existing_memories=existing_memories,
                        **detect_kwargs,
                    )
                )
                return list(result or []), [
                    TrajectoryStep(
                        step_id="conflict_1",
                        name=method_name,
                        input_data={
                            "candidate_memory": candidate_memory,
                            "existing_count": len(existing_memories),
                            **detect_kwargs,
                        },
                        output_data={"detector": type(conflict_detector).__name__},
                        latency_ms=elapsed_ms,
                    )
                ]

        raise ValueError("conflict_detector has no supported conflict method")

    @staticmethod
    def _retrieve_with_fallbacks(
        retriever: Any,
        *,
        query: str,
        top_k: int,
        retrieve_kwargs: dict[str, Any],
    ) -> Any:
        attempts = (
            lambda: retriever.retrieve(query=query, top_k=top_k, **retrieve_kwargs),
            lambda: retriever.retrieve(query, top_k=top_k, **retrieve_kwargs),
            lambda: retriever.retrieve(query=query, k=top_k, **retrieve_kwargs),
            lambda: retriever.retrieve(query, k=top_k, **retrieve_kwargs),
            lambda: retriever.retrieve(query=query, limit=top_k, **retrieve_kwargs),
            lambda: retriever.retrieve(query, limit=top_k, **retrieve_kwargs),
        )
        errors: list[TypeError] = []
        for attempt in attempts:
            try:
                return attempt()
            except TypeError as exc:
                errors.append(exc)
        raise TypeError(
            "retriever.retrieve could not be called with supported query/top_k signatures"
        ) from errors[-1]
