from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from memory.events import (
    ConsolidationCompletedEvent,
    ConsolidationFailedEvent,
    Event,
    EventBus,
    MemoryConsolidatedEvent,
    MemoryConsolidationRequestedEvent,
)
from memory.storage import MemoryStore


class Summarizer(Protocol):
    def summarize(self, memories: list[dict[str, Any]]) -> str:
        ...


class DeterministicSummarizer:
    """Stable summarizer for tests and local demos."""

    def summarize(self, memories: list[dict[str, Any]]) -> str:
        snippets = [str(memory.get("content", "")).strip() for memory in memories if memory.get("content")]
        if not snippets:
            return "Consolidated memory summary."
        return " | ".join(snippets)


@dataclass
class ConsolidationPromptBuilder:
    """Builds a compact prompt for future LLM-backed consolidation."""

    max_items: int = 20

    def build_prompt(self, memories: list[dict[str, Any]]) -> str:
        lines = [
            "# Memory Consolidation",
            "Synthesize durable memory from the following records.",
            "Resolve contradictions, remove stale details, and keep the result compact.",
            "",
        ]
        for memory in memories[: self.max_items]:
            lines.append(f"- {memory.get('memory_id')}: {memory.get('content', '')}")
        return "\n".join(lines)


@dataclass
class ConsolidationConfig:
    min_hours: float = 24.0
    min_sessions: int = 5
    scan_interval_seconds: float = 600.0


class ConsolidationLock:
    """In-memory consolidation lock for Phase 1+ demos/tests."""

    def __init__(self) -> None:
        self.locked = False
        self.last_consolidated_at: datetime | None = None
        self.last_scan_at: datetime | None = None

    def can_scan(self, now: datetime, config: ConsolidationConfig, force: bool = False) -> bool:
        if force:
            return True
        if self.last_scan_at is not None:
            elapsed = (now - self.last_scan_at).total_seconds()
            if elapsed < config.scan_interval_seconds:
                return False
        if self.last_consolidated_at is None:
            return True
        hours_since = (now - self.last_consolidated_at).total_seconds() / 3600.0
        return hours_since >= config.min_hours

    def try_acquire(self, now: datetime) -> bool:
        if self.locked:
            return False
        self.locked = True
        self.last_scan_at = now
        return True

    def complete(self, now: datetime) -> None:
        self.last_consolidated_at = now
        self.locked = False

    def rollback(self) -> None:
        self.locked = False


class MemoryConsolidator:
    """Creates summary memories from consolidation requests.

    It does not mutate source memory state. Superseding originals is delegated
    to policy/execution after MemoryConsolidatedEvent.
    """

    def __init__(
        self,
        event_bus: EventBus,
        memory_store: MemoryStore,
        summarizer: Summarizer | None = None,
        prompt_builder: ConsolidationPromptBuilder | None = None,
    ) -> None:
        self.event_bus = event_bus
        self.memory_store = memory_store
        self.summarizer = summarizer or DeterministicSummarizer()
        self.prompt_builder = prompt_builder or ConsolidationPromptBuilder()
        event_bus.subscribe(MemoryConsolidationRequestedEvent(payload={}, trace_id="bootstrap").event_type, self.handle_request)

    def handle_request(self, event: Event) -> None:
        memory_ids = [str(memory_id) for memory_id in event.payload.get("memory_ids", [])]
        memories = [memory for memory_id in memory_ids if (memory := self.memory_store.get_memory(memory_id)) is not None]
        if not memories:
            self.event_bus.publish(
                ConsolidationFailedEvent(
                    trace_id=event.trace_id,
                    payload={
                        "source_memory_ids": memory_ids,
                        "reason": "no_source_memories",
                    },
                )
            )
            return

        try:
            summary_memory_id = self._summary_memory_id(memory_ids)
            summary = self.summarizer.summarize(memories)
            prompt = self.prompt_builder.build_prompt(memories)
            summary_memory = {
                "memory_id": summary_memory_id,
                "memory_type": "summary",
                "content": summary,
                "source_memory_ids": memory_ids,
                "created_at": datetime.utcnow(),
                "state": "active",
                "metadata": {
                    "consolidation_reason": event.payload.get("reason", ""),
                    "prompt": prompt,
                },
            }
            self.memory_store.upsert(summary_memory)
            self.event_bus.publish(
                MemoryConsolidatedEvent(
                    trace_id=event.trace_id,
                    payload={
                        "source_memory_ids": memory_ids,
                        "summary_memory_id": summary_memory_id,
                        "summary_memory": summary_memory,
                    },
                )
            )
            self.event_bus.publish(
                ConsolidationCompletedEvent(
                    trace_id=event.trace_id,
                    payload={
                        "source_memory_ids": memory_ids,
                        "summary_memory_id": summary_memory_id,
                    },
                )
            )
        except Exception as exc:  # pragma: no cover - defensive event boundary
            self.event_bus.publish(
                ConsolidationFailedEvent(
                    trace_id=event.trace_id,
                    payload={
                        "source_memory_ids": memory_ids,
                        "reason": str(exc),
                    },
                )
            )

    def _summary_memory_id(self, source_memory_ids: list[str]) -> str:
        joined = "-".join(source_memory_ids)
        return f"summary_{abs(hash(joined))}"
