from __future__ import annotations

from datetime import datetime, timedelta

from memory.events import EventBus
from memory.consolidation import MemoryConsolidator
from memory.execution import DeletionAuthority, ExecutionController, MemoryMutationService
from memory.lifecycle import LifecycleScheduler, MemoryLifecycleManager
from memory.policy import PolicyEngine
from memory.storage import AuditStore, MemoryStore, VectorStore


def build_lifecycle_demo_system() -> tuple[EventBus, MemoryStore, VectorStore, AuditStore, LifecycleScheduler]:
    event_bus = EventBus()
    now = datetime.utcnow()
    memory_store = MemoryStore(
        [
            {
                "memory_id": "mem_hot",
                "memory_type": "knowledge",
                "content": "Frequently used workflow template.",
                "created_at": now - timedelta(days=5),
                "last_accessed_at": now - timedelta(days=1),
                "importance": 0.9,
                "confidence": 0.95,
                "access_count": 8,
                "state": "active",
            },
            {
                "memory_id": "mem_stale_1",
                "memory_type": "knowledge",
                "content": "Old temporary task note.",
                "created_at": now - timedelta(days=180),
                "last_accessed_at": now - timedelta(days=160),
                "importance": 0.1,
                "confidence": 0.4,
                "access_count": 0,
                "state": "active",
            },
            {
                "memory_id": "mem_stale_2",
                "memory_type": "preference",
                "content": "Old low confidence preference.",
                "created_at": now - timedelta(days=120),
                "last_accessed_at": now - timedelta(days=100),
                "importance": 0.1,
                "confidence": 0.3,
                "access_count": 0,
                "state": "active",
            },
        ]
    )
    vector_store = VectorStore(event_bus)
    audit_store = AuditStore(event_bus)

    PolicyEngine(event_bus)
    ExecutionController(event_bus)
    DeletionAuthority(event_bus)
    MemoryMutationService(event_bus, memory_store)
    MemoryLifecycleManager(event_bus, memory_store)
    MemoryConsolidator(event_bus, memory_store)
    scheduler = LifecycleScheduler(event_bus)

    return event_bus, memory_store, vector_store, audit_store, scheduler


def run_lifecycle_flow() -> None:
    event_bus, memory_store, vector_store, audit_store, scheduler = build_lifecycle_demo_system()
    trace_id = scheduler.run_once()

    print("trace_id:", trace_id)
    print("memory states:", {memory_id: memory["state"] for memory_id, memory in memory_store.memories.items()})
    print("deleted vectors:", vector_store.deleted_ids)
    print("event types:", [event.event_type for event in event_bus.published_events])
    print("audit events:", len(audit_store.logs))


if __name__ == "__main__":
    run_lifecycle_flow()
