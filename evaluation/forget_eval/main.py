from __future__ import annotations

from memory.aggregator import ResultAggregator
from memory.api import MemoryForgetterAPI
from memory.events import EventBus
from memory.execution import DeletionAuthority, ExecutionController, MemoryMutationService
from memory.llm_parser import LLMForgetCommandParser
from memory.matcher import MemoryMatcher
from memory.policy import PolicyEngine
from memory.storage import AuditStore, MemoryStore, VectorStore


def build_demo_system(retriever=None) -> tuple[MemoryForgetterAPI, MemoryStore, VectorStore, AuditStore]:
    event_bus = EventBus()
    memory_store = MemoryStore(
        [
            {
                "memory_id": "mem_pdf_1",
                "memory_type": "preference",
                "content": "User prefers PDF export for reports.",
                "state": "active",
            },
            {
                "memory_id": "mem_pdf_2",
                "memory_type": "preference",
                "content": "Default export format should be PDF.",
                "state": "active",
            },
            {
                "memory_id": "mem_project_1",
                "memory_type": "knowledge",
                "content": "Project Atlas uses nightly sync jobs.",
                "state": "active",
            },
        ]
    )
    vector_store = VectorStore(event_bus)
    audit_store = AuditStore(event_bus)

    LLMForgetCommandParser(event_bus)
    MemoryMatcher(event_bus, memory_store, retriever=retriever)
    PolicyEngine(event_bus)
    ExecutionController(event_bus)
    DeletionAuthority(event_bus)
    MemoryMutationService(event_bus, memory_store)
    result_aggregator = ResultAggregator(event_bus)
    api = MemoryForgetterAPI(event_bus, result_aggregator)

    return api, memory_store, vector_store, audit_store


def run_forget_flow() -> None:
    api, memory_store, vector_store, audit_store = build_demo_system()
    result = api.execute_forget("forget all PDF export preferences")

    print("success:", result.success)
    print("status:", result.status)
    print("deleted_memory_ids:", result.deleted_memory_ids)
    print("memory states:", {memory_id: memory["state"] for memory_id, memory in memory_store.memories.items()})
    print("deleted vectors:", vector_store.deleted_ids)
    print("audit events:", len(audit_store.logs))


if __name__ == "__main__":
    run_forget_flow()
