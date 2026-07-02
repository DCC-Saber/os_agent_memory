from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from typing import Any, Iterable, Optional

from memory.events import Event, EventBus, MemoryStateChangedEvent


class MemoryStore:
    """In-memory MemoryRecord store used by MemoryOS demos and tests."""

    def __init__(self, memories: Optional[Iterable[dict[str, Any]]] = None) -> None:
        self.memories: dict[str, dict[str, Any]] = {}
        for memory in memories or []:
            self.upsert(memory)

    def upsert(self, memory: dict[str, Any]) -> None:
        memory_id = str(memory["memory_id"])
        record = deepcopy(memory)
        record.setdefault("state", "active")
        record.setdefault("deleted", False)
        record.setdefault("archived", False)
        self.memories[memory_id] = record

    def get_memory(self, memory_id: str) -> Optional[dict[str, Any]]:
        memory = self.memories.get(memory_id)
        return memory

    def list_memories(self) -> list[dict[str, Any]]:
        return list(self.memories.values())

    def list_active_memories(self) -> list[dict[str, Any]]:
        return [
            memory
            for memory in self.memories.values()
            if memory.get("state", "active") == "active"
            and not memory.get("deleted", False)
            and not memory.get("archived", False)
        ]

    def update_memory(self, memory_id: str, patch: dict[str, Any]) -> None:
        if memory_id not in self.memories:
            raise KeyError(f"memory not found: {memory_id}")
        self.memories[memory_id].update(patch)
        self.memories[memory_id]["updated_at"] = datetime.utcnow()


class VectorStore:
    """Mock vector store updated from state-change events."""

    def __init__(self, event_bus: EventBus | None = None) -> None:
        self.deleted_ids: list[str] = []
        self.updated_ids: list[str] = []
        if event_bus is not None:
            event_bus.subscribe(MemoryStateChangedEvent(payload={}, trace_id="bootstrap").event_type, self.handle_state_changed)

    def add(self, memory_ids: list[str], vectors: list[list[float]] | None = None) -> None:
        self.updated_ids.extend(memory_ids)

    def delete(self, memory_ids: list[str]) -> None:
        self.deleted_ids.extend(memory_ids)

    def handle_state_changed(self, event: Event) -> None:
        changed = event.payload.get("changed_memory_ids", [])
        target_state = event.payload.get("target_state")
        if target_state in {"deleted", "archived", "superseded"}:
            self.delete([str(memory_id) for memory_id in changed])
        else:
            self.updated_ids.extend(str(memory_id) for memory_id in changed)


class AuditStore:
    """Append-only audit sink for event logs."""

    def __init__(self, event_bus: EventBus | None = None) -> None:
        self.logs: list[dict[str, Any]] = []
        if event_bus is not None:
            event_bus.subscribe("*", self.handle_event)

    def append_audit_log(self, log: Any) -> None:
        if hasattr(log, "as_dict"):
            self.logs.append(self._serialize(log.as_dict()))
        else:
            self.logs.append(self._serialize(dict(log)))

    def handle_event(self, event: Event) -> None:
        record = event.as_dict()
        record["payload"] = self._serialize(record["payload"])
        self.logs.append(record)

    def _serialize(self, value: Any) -> Any:
        if hasattr(value, "as_dict"):
            return self._serialize(value.as_dict())
        if isinstance(value, dict):
            return {str(key): self._serialize(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self._serialize(item) for item in value]
        if isinstance(value, tuple):
            return [self._serialize(item) for item in value]
        if hasattr(value, "value"):
            return value.value
        if isinstance(value, (str, int, float, bool)) or value is None:
            return value
        return str(value)
