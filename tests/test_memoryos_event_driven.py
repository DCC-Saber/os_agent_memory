from __future__ import annotations

from memory.aggregator import ResultAggregator
from memory.api import MemoryForgetterAPI
from memory.events import EventBus, MemoryMutationRejectedEvent, MemoryStateChangedEvent
from memory.execution import DeletionAuthority, ExecutionController, MemoryMutationService
from memory.forgetter import ConsistencyState, DeletionMode, MatchSource, MemoryForgetter
from memory.llm_parser import LLMForgetCommandParser
from memory.matcher import MemoryMatcher
from memory.policy import PolicyEngine
from memory.storage import MemoryStore, VectorStore
from main import build_demo_system
from lifecycle_demo import build_lifecycle_demo_system


def test_event_driven_forget_flow_deletes_only_matched_memories():
    api, memory_store, vector_store, audit_store = build_demo_system()
    result = api.execute_forget("forget all PDF export preferences", trace_id="trace-forget-test")

    assert result.success is True
    assert result.status == "success"
    assert result.matched_memory_ids == ["mem_pdf_1", "mem_pdf_2"]
    assert result.deleted_memory_ids == ["mem_pdf_1", "mem_pdf_2"]
    assert memory_store.memories["mem_pdf_1"]["state"] == "deleted"
    assert memory_store.memories["mem_pdf_2"]["state"] == "deleted"
    assert memory_store.memories["mem_project_1"]["state"] == "active"
    assert vector_store.deleted_ids == ["mem_pdf_1", "mem_pdf_2"]
    assert [event.event_type for event in api.event_bus.published_events] == [
        "user.input",
        "forget.command.parsed",
        "memory.matched",
        "policy.decision",
        "memory.mutation.requested",
        "memory.mutation.authorized",
        "memory.state.changed",
    ]
    assert len(audit_store.logs) == 7


def test_event_driven_lifecycle_flow_consolidates_low_retention_memories():
    event_bus, memory_store, vector_store, audit_store, scheduler = build_lifecycle_demo_system()

    scheduler.run_once(trace_id="trace-lifecycle-test")

    summary_ids = [
        memory_id
        for memory_id, memory in memory_store.memories.items()
        if memory.get("memory_type") == "summary"
    ]
    assert len(summary_ids) == 1
    summary_memory = memory_store.memories[summary_ids[0]]
    assert summary_memory["state"] == "active"
    assert summary_memory["source_memory_ids"] == ["mem_stale_1", "mem_stale_2"]
    assert memory_store.memories["mem_hot"]["state"] == "active"
    assert memory_store.memories["mem_stale_1"]["state"] == "superseded"
    assert memory_store.memories["mem_stale_2"]["state"] == "superseded"
    assert vector_store.deleted_ids == ["mem_stale_1", "mem_stale_2"]
    event_types = [event.event_type for event in event_bus.published_events]
    assert event_types.index("memory.consolidation.requested") < event_types.index("memory.consolidated")
    assert event_types.index("memory.consolidated") < event_types.index("memory.state.changed")
    assert "consolidation.completed" in event_types
    assert len(audit_store.logs) == len(event_bus.published_events)


def test_api_preview_forget_does_not_mutate_memory():
    api, memory_store, vector_store, _audit_store = build_demo_system()

    preview = api.preview_forget("forget all PDF export preferences")

    assert preview.candidate_memory_ids == ["mem_pdf_1", "mem_pdf_2"]
    assert memory_store.memories["mem_pdf_1"]["state"] == "active"
    assert memory_store.memories["mem_pdf_2"]["state"] == "active"
    assert vector_store.deleted_ids == []


def test_api_confirmed_sensitive_forget_passes_confirmation_gate():
    api, memory_store, vector_store, _audit_store = build_demo_system()
    memory_store.upsert(
        {
            "memory_id": "mem_secret_1",
            "memory_type": "sensitive",
            "content": "The password token is abc123.",
            "sensitive": True,
            "state": "active",
        }
    )

    blocked = api.execute_forget("clear all password related memories")
    assert blocked.status == "requires_confirmation"
    assert memory_store.memories["mem_secret_1"]["state"] == "active"

    confirmed = api.execute_forget("clear all password related memories", confirmed=True)
    assert confirmed.success is True
    assert "mem_secret_1" in confirmed.deleted_memory_ids
    assert "mem_secret_1" in vector_store.deleted_ids


def test_event_driven_empty_query_requires_explicit_scope_even_when_confirmed():
    api, memory_store, vector_store, _audit_store = build_demo_system()

    result = api.execute_forget("forget memory", confirmed=True)

    assert result.status == "requires_explicit_scope"
    assert result.success is False
    assert result.deleted_memory_ids == []
    assert vector_store.deleted_ids == []
    assert {memory["state"] for memory in memory_store.memories.values()} == {"active"}


def test_blocked_forget_flow_writes_audit_evidence():
    api, _memory_store, _vector_store, audit_store = build_demo_system()

    result = api.execute_forget(
        "forget memory",
        confirmed=True,
        trace_id="trace-blocked-audit",
        actor="privacy_admin",
    )

    blocked_events = [log for log in audit_store.logs if log["event_type"] == "execution.blocked"]
    user_events = [log for log in audit_store.logs if log["event_type"] == "user.input"]

    assert result.status == "requires_explicit_scope"
    assert blocked_events[-1]["trace_id"] == "trace-blocked-audit"
    assert blocked_events[-1]["payload"]["status"] == "requires_explicit_scope"
    assert "empty_query_requires_explicit_scope" in blocked_events[-1]["payload"]["policy_decision_dict"]["reasons"]
    assert user_events[-1]["payload"]["instruction"] == "forget memory"
    assert user_events[-1]["payload"]["actor"] == "privacy_admin"


def test_legacy_and_event_driven_no_match_semantics_are_consistent():
    api, _memory_store, _vector_store, _audit_store = build_demo_system()
    legacy_store = type("LegacyStore", (), {})()
    legacy_store.memories = {
        "mem_pdf_1": {
            "memory_id": "mem_pdf_1",
            "memory_type": "preference",
            "content": "User prefers PDF export for reports.",
        }
    }
    legacy_store.list_memories = lambda: list(legacy_store.memories.values())
    legacy_forgetter = MemoryForgetter(memory_store=legacy_store)

    legacy_result = legacy_forgetter.execute_forget(legacy_forgetter.parse_forget_command("forget gamma"))
    event_result = api.execute_forget("forget gamma")

    assert event_result.status == legacy_result.status == "no_match"
    assert event_result.success == legacy_result.success is False
    assert event_result.matched_memory_ids == legacy_result.matched_memory_ids == []
    assert event_result.deleted_memory_ids == legacy_result.deleted_memory_ids == []


class LowConfidenceLLM:
    def parse_forget_instruction(self, instruction):
        return {
            "query": "pdf export preference",
            "scope": "preference",
            "query_terms": ["pdf", "export"],
            "memory_types": ["preference"],
            "confidence": 0.01,
        }


class HardDeleteLLM:
    def parse_forget_instruction(self, instruction):
        return {
            "query": "pdf export preference",
            "scope": "preference",
            "query_terms": ["pdf", "export"],
            "memory_types": ["preference"],
            "deletion_mode": "hard",
            "confidence": 0.99,
        }


def _build_llm_system(llm_client):
    event_bus = EventBus()
    memory_store = MemoryStore(
        [
            {
                "memory_id": "mem_pdf_1",
                "memory_type": "preference",
                "content": "User prefers PDF export for reports.",
                "state": "active",
            }
        ]
    )
    vector_store = VectorStore(event_bus)
    LLMForgetCommandParser(event_bus, llm_client=llm_client)
    MemoryMatcher(event_bus, memory_store)
    PolicyEngine(event_bus)
    ExecutionController(event_bus)
    DeletionAuthority(event_bus)
    MemoryMutationService(event_bus, memory_store)
    aggregator = ResultAggregator(event_bus)
    return MemoryForgetterAPI(event_bus, aggregator), memory_store, vector_store


def test_low_confidence_llm_output_cannot_delete_directly():
    api, memory_store, vector_store = _build_llm_system(LowConfidenceLLM())

    result = api.execute_forget("forget PDF export preferences")

    assert result.status == "requires_confirmation"
    assert result.success is False
    assert result.deleted_memory_ids == []
    assert memory_store.memories["mem_pdf_1"]["state"] == "active"
    assert vector_store.deleted_ids == []


def test_event_driven_hard_delete_mode_is_unsupported():
    api, memory_store, vector_store = _build_llm_system(HardDeleteLLM())

    result = api.execute_forget("forget PDF export preferences", confirmed=True)

    assert result.status == "unsupported_deletion_mode"
    assert result.success is False
    assert result.deleted_memory_ids == []
    assert memory_store.memories["mem_pdf_1"]["state"] == "active"
    assert vector_store.deleted_ids == []


def test_chinese_sensitive_terms_require_confirmation():
    api, memory_store, vector_store, _audit_store = build_demo_system()
    memory_store.upsert(
        {
            "memory_id": "mem_secret_cn",
            "memory_type": "sensitive",
            "content": "用户的密码和凭证需要保密。",
            "sensitive": True,
            "state": "active",
        }
    )

    result = api.execute_forget("清除所有密码和凭证相关记忆")

    assert result.status == "requires_confirmation"
    assert result.success is False
    assert result.deleted_memory_ids == []
    assert memory_store.memories["mem_secret_cn"]["state"] == "active"
    assert vector_store.deleted_ids == []


class FakeRetriever:
    def __init__(self, memories):
        self.memories = memories
        self.calls = []

    def retrieve(self, query, top_k=5, scenario=None, memory_types=None):
        self.calls.append(
            {
                "query": query,
                "top_k": top_k,
                "scenario": scenario,
                "memory_types": memory_types,
            }
        )
        return [{"memory": memory, "score": 0.91} for memory in self.memories]


class FallbackSignatureRetriever:
    def __init__(self, memories):
        self.memories = memories
        self.calls = []

    def retrieve(self, query, top_k=5):
        self.calls.append({"query": query, "top_k": top_k})
        return [{"memory": memory, "score": 0.88} for memory in self.memories]


def test_matcher_uses_retriever_when_configured():
    retriever_memory = {
        "memory_id": "mem_pdf_1",
        "memory_type": "preference",
        "content": "User prefers PDF export for reports.",
        "state": "active",
    }
    retriever = FakeRetriever([retriever_memory])
    api, _memory_store, _vector_store, _audit_store = build_demo_system(retriever=retriever)

    result = api.execute_forget("forget all PDF export preferences")

    assert retriever.calls
    assert result.deleted_memory_ids == ["mem_pdf_1"]
    assert result.match_results[0].source == MatchSource.RETRIEVER


def test_matcher_filters_irrelevant_retriever_results():
    irrelevant_memory = {
        "memory_id": "mem_project_1",
        "memory_type": "knowledge",
        "content": "Project Atlas uses nightly sync jobs.",
        "state": "active",
    }
    retriever = FakeRetriever([irrelevant_memory])
    api, memory_store, vector_store, _audit_store = build_demo_system(retriever=retriever)

    result = api.execute_forget("forget all PDF export preferences")

    assert retriever.calls
    assert result.status == "no_match"
    assert result.matched_memory_ids == []
    assert memory_store.memories["mem_project_1"]["state"] == "active"
    assert vector_store.deleted_ids == []


def test_matcher_retriever_signature_fallback():
    retriever_memory = {
        "memory_id": "mem_pdf_2",
        "memory_type": "preference",
        "content": "Default export format should be PDF.",
        "state": "active",
    }
    retriever = FallbackSignatureRetriever([retriever_memory])
    api, _memory_store, _vector_store, _audit_store = build_demo_system(retriever=retriever)

    result = api.execute_forget("forget all PDF export preferences")

    assert retriever.calls
    assert result.deleted_memory_ids == ["mem_pdf_2"]


def test_result_aggregator_collects_mutation_rejection():
    event_bus = EventBus()
    aggregator = ResultAggregator(event_bus)

    event_bus.publish(
        MemoryMutationRejectedEvent(
            trace_id="trace-rejected",
            payload={"memory_id": "missing_memory", "reason": "memory_not_found"},
        )
    )
    result = aggregator.get_result("trace-rejected")

    assert result.success is False
    assert result.status == "failed"
    assert result.failed_memory_ids == ["missing_memory"]
    assert result.errors == ["memory_not_found"]


def test_result_aggregator_reports_partial_success():
    event_bus = EventBus()
    aggregator = ResultAggregator(event_bus)

    event_bus.publish(
        MemoryStateChangedEvent(
            trace_id="trace-partial",
            payload={"changed_memory_ids": ["deleted_memory"], "target_state": "deleted"},
        )
    )
    event_bus.publish(
        MemoryMutationRejectedEvent(
            trace_id="trace-partial",
            payload={"memory_id": "missing_memory", "reason": "memory_not_found"},
        )
    )
    result = aggregator.get_result("trace-partial")

    assert result.status == "partial_success"
    assert result.success is False
    assert result.deleted_memory_ids == ["deleted_memory"]
    assert result.failed_memory_ids == ["missing_memory"]
    assert result.errors == ["memory_not_found"]
    assert result.consistency_state == ConsistencyState.INCONSISTENT


def test_lifecycle_scheduler_session_gate_blocks_scan_when_under_threshold():
    event_bus, _memory_store, _vector_store, _audit_store, scheduler = build_lifecycle_demo_system()

    trace_id = scheduler.run_scheduled(session_count=0, trace_id="trace-blocked-scan")

    assert trace_id is None
    assert event_bus.published_events == []


def test_lifecycle_scheduler_records_consolidation_completion():
    event_bus, _memory_store, _vector_store, _audit_store, scheduler = build_lifecycle_demo_system()

    trace_id = scheduler.run_scheduled(session_count=5, trace_id="trace-scheduled-scan")

    assert trace_id == "trace-scheduled-scan"
    assert scheduler.consolidation_lock.locked is False
    assert scheduler.consolidation_lock.last_consolidated_at is not None
    assert "consolidation.completed" in [event.event_type for event in event_bus.published_events]
