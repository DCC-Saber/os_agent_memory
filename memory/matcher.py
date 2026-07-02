from __future__ import annotations

from difflib import SequenceMatcher
from typing import Any

from evaluation.preference_eval import get_field, normalize_text
from evaluation.retrieval_eval import memory_key
from memory.events import Event, EventBus, ForgetCommandParsedEvent, MemoryMatchedEvent
from memory.forgetter import ForgetCommand, MatchResult, MatchSource
from memory.storage import MemoryStore


class MemoryMatcher:
    """Event-driven candidate matcher.

    It reads MemoryStore and publishes MemoryMatchedEvent. It never mutates memory.
    """

    def __init__(
        self,
        event_bus: EventBus,
        memory_store: MemoryStore,
        retriever: Any = None,
        retrieval_top_k: int = 100,
        fuzzy_threshold: float = 0.55,
    ) -> None:
        self.event_bus = event_bus
        self.memory_store = memory_store
        self.retriever = retriever
        self.retrieval_top_k = retrieval_top_k
        self.fuzzy_threshold = fuzzy_threshold
        event_bus.subscribe(ForgetCommandParsedEvent(payload={}, trace_id="bootstrap").event_type, self.handle_command)

    def handle_command(self, event: Event) -> None:
        command = event.payload["command"]
        match_results = self.match(command)
        self.event_bus.publish(
            MemoryMatchedEvent(
                trace_id=event.trace_id,
                payload={
                    "command": command,
                    "match_results": match_results,
                    "memory_ids": [result.memory_id for result in match_results],
                },
            )
        )

    def match(self, command: ForgetCommand) -> list[MatchResult]:
        if self._is_empty_query(command):
            return []
        if self.retriever is not None:
            return self._match_with_retriever(command)
        return self._match_with_full_scan(command)

    def _match_with_retriever(self, command: ForgetCommand) -> list[MatchResult]:
        query = command.query or " ".join(command.query_terms) or command.instruction
        try:
            retrieval_results = self.retriever.retrieve(
                query=query,
                top_k=self.retrieval_top_k,
                scenario=command.scenario,
                memory_types=command.memory_types or None,
            )
        except TypeError:
            retrieval_results = self.retriever.retrieve(query, top_k=self.retrieval_top_k)

        results: list[MatchResult] = []
        for retrieval_result in retrieval_results or []:
            memory = get_field(retrieval_result, "memory", retrieval_result)
            if get_field(memory, "deleted", False):
                continue
            if not self._matches_memory_type(memory, command.memory_types):
                continue
            if command.sensitive_only and not self._is_sensitive(memory):
                continue
            if not self._matches_terms(memory, command.query_terms):
                continue
            matched_fields = self._matched_fields(memory, command.query_terms)
            score = get_field(retrieval_result, "score", get_field(memory, "score", 1.0))
            results.append(
                MatchResult(
                    memory_id=memory_key(memory),
                    score=float(score or 1.0),
                    reason=self._match_reason(command, matched_fields),
                    source=MatchSource.RETRIEVER,
                    matched_fields=matched_fields,
                    vector_id=self._vector_id(memory),
                    memory=memory,
                )
            )
        return results

    def _match_with_full_scan(self, command: ForgetCommand) -> list[MatchResult]:
        results: list[MatchResult] = []
        for memory in self.memory_store.list_active_memories():
            if not self._matches_memory_type(memory, command.memory_types):
                continue
            if command.sensitive_only and not self._is_sensitive(memory):
                continue
            if not self._matches_terms(memory, command.query_terms):
                continue
            matched_fields = self._matched_fields(memory, command.query_terms)
            results.append(
                MatchResult(
                    memory_id=memory_key(memory),
                    score=float(get_field(memory, "score", 1.0) or 1.0),
                    reason=self._match_reason(command, matched_fields),
                    source=MatchSource.FULL_SCAN,
                    matched_fields=matched_fields,
                    vector_id=self._vector_id(memory),
                    memory=memory,
                )
            )
        return results

    def _matches_memory_type(self, memory: Any, memory_types: list[str]) -> bool:
        if not memory_types:
            return True
        actual_type = normalize_text(get_field(memory, "memory_type", get_field(memory, "type", "")))
        expected_types = {normalize_text(memory_type) for memory_type in memory_types}
        return actual_type in expected_types

    def _is_sensitive(self, memory: Any) -> bool:
        if bool(get_field(memory, "sensitive", False)) or bool(get_field(memory, "is_sensitive", False)):
            return True
        memory_type = normalize_text(get_field(memory, "memory_type", get_field(memory, "type", "")))
        if memory_type in {"sensitive", "secret", "credential"}:
            return True
        return any(term in self._memory_text(memory) for term in ("password", "secret", "token", "credential", "密码"))

    def _matches_terms(self, memory: Any, query_terms: list[str]) -> bool:
        if not query_terms:
            return True
        content = self._memory_text(memory)
        for term in query_terms:
            normalized_term = normalize_text(term)
            if normalized_term and normalized_term in content:
                return True
            if normalized_term and SequenceMatcher(None, normalized_term, content).ratio() >= self.fuzzy_threshold:
                return True
        return False

    def _matched_fields(self, memory: Any, query_terms: list[str]) -> list[str]:
        if not query_terms:
            return ["content", "text", "summary", "title", "metadata"]
        matched_fields: list[str] = []
        for field_name in ("content", "text", "summary", "title", "metadata"):
            normalized_value = normalize_text(str(get_field(memory, field_name, "")))
            if any(normalize_text(term) in normalized_value for term in query_terms if term):
                matched_fields.append(field_name)
        return matched_fields or ["fuzzy_text"]

    def _match_reason(self, command: ForgetCommand, matched_fields: list[str]) -> str:
        if command.sensitive_only:
            return "matched sensitive forget scope"
        if command.memory_types:
            return f"matched memory_types={command.memory_types} fields={matched_fields}"
        return f"matched query_terms={command.query_terms} fields={matched_fields}"

    def _memory_text(self, memory: Any) -> str:
        fields = [
            get_field(memory, "content", ""),
            get_field(memory, "text", ""),
            get_field(memory, "summary", ""),
            get_field(memory, "title", ""),
            get_field(memory, "metadata", {}),
        ]
        return normalize_text(" ".join(str(field) for field in fields if field))

    def _vector_id(self, memory: Any) -> str | None:
        vector_id = get_field(memory, "vector_id")
        if vector_id is not None:
            return str(vector_id)
        metadata = get_field(memory, "metadata", {})
        if isinstance(metadata, dict) and metadata.get("vector_id") is not None:
            return str(metadata["vector_id"])
        return None

    def _is_empty_query(self, command: ForgetCommand) -> bool:
        return not normalize_text(command.query) and not [
            term for term in command.query_terms if normalize_text(term)
        ]
