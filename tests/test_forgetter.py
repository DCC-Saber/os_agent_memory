from __future__ import annotations

from datetime import datetime

from memory.forgetter import DeletionMode, ExecutionMode, MemoryForgetter


class FakeMemoryStore:
    def __init__(self, memories):
        self.memories = {memory["memory_id"]: memory for memory in memories}

    def list_memories(self):
        return list(self.memories.values())


class FakeVectorStore:
    def __init__(self):
        self.deleted_ids = []

    def delete(self, memory_ids):
        self.deleted_ids.append(list(memory_ids))


class FakeAuditStore:
    def __init__(self):
        self.logs = []

    def append_audit_log(self, audit_log):
        self.logs.append(audit_log)


def _sample_memories():
    return [
        {
            "memory_id": "mem_pdf_1",
            "memory_type": "preference",
            "content": "User prefers PDF export for reports.",
        },
        {
            "memory_id": "mem_pdf_2",
            "memory_type": "preference",
            "content": "Default export format should be PDF.",
        },
        {
            "memory_id": "mem_project_1",
            "memory_type": "knowledge",
            "content": "Project Atlas uses nightly sync jobs.",
        },
    ]


def test_forget_soft_delete():
    memory_store = FakeMemoryStore(_sample_memories())
    vector_store = FakeVectorStore()
    audit_store = FakeAuditStore()
    forgetter = MemoryForgetter(
        memory_store=memory_store,
        vector_store=vector_store,
        audit_store=audit_store,
    )

    command = forgetter.parse_forget_command("forget all PDF export preferences")
    result = forgetter.execute_forget(command)

    assert result.success is True
    assert result.errors == []
    assert result.matched_memory_ids == ["mem_pdf_1", "mem_pdf_2"]
    assert result.deleted_memory_ids == ["mem_pdf_1", "mem_pdf_2"]
    assert result.invalidated_memory_ids == ["mem_pdf_1", "mem_pdf_2"]
    assert vector_store.deleted_ids == [["mem_pdf_1", "mem_pdf_2"]]

    assert set(memory_store.memories) == {"mem_pdf_1", "mem_pdf_2", "mem_project_1"}
    assert memory_store.memories["mem_pdf_1"]["deleted"] is True
    assert memory_store.memories["mem_pdf_2"]["deleted"] is True
    assert isinstance(memory_store.memories["mem_pdf_1"]["deleted_at"], datetime)
    assert isinstance(memory_store.memories["mem_pdf_2"]["deleted_at"], datetime)
    assert "deleted" not in memory_store.memories["mem_project_1"]
    assert "deleted_at" not in memory_store.memories["mem_project_1"]


def test_forget_audit_log():
    memory_store = FakeMemoryStore(_sample_memories())
    vector_store = FakeVectorStore()
    audit_store = FakeAuditStore()
    forgetter = MemoryForgetter(
        memory_store=memory_store,
        vector_store=vector_store,
        audit_store=audit_store,
        actor="privacy_admin",
    )

    command = forgetter.parse_forget_command("forget all PDF export preferences")
    result = forgetter.execute_forget(command)

    assert result.audit_log is not None
    assert audit_store.logs == [result.audit_log]

    audit_log = result.audit_log
    assert audit_log.action == "forget"
    assert audit_log.command is command
    assert audit_log.actor == "privacy_admin"
    assert audit_log.memory_ids == ["mem_pdf_1", "mem_pdf_2"]
    assert isinstance(audit_log.created_at, datetime)
    assert audit_log.metadata["matched_count"] == 2

    audit_dict = result.as_dict()["audit_log"]
    assert audit_dict["action"] == "forget"
    assert audit_dict["actor"] == "privacy_admin"
    assert audit_dict["memory_ids"] == ["mem_pdf_1", "mem_pdf_2"]
    assert audit_dict["command"]["scope"] == "preference"
    assert audit_dict["metadata"]["matched_count"] == 2
    assert isinstance(audit_dict["created_at"], str)


def test_preview_forget_does_not_delete_memories():
    memory_store = FakeMemoryStore(_sample_memories())
    vector_store = FakeVectorStore()
    forgetter = MemoryForgetter(
        memory_store=memory_store,
        vector_store=vector_store,
    )

    command = forgetter.parse_forget_command("forget all PDF export preferences")
    command.execution_mode = ExecutionMode.PREVIEW
    result = forgetter.execute_forget(command)

    assert result.status == "preview"
    assert result.success is True
    assert result.matched_memory_ids == ["mem_pdf_1", "mem_pdf_2"]
    assert result.deleted_memory_ids == []
    assert vector_store.deleted_ids == []
    assert "deleted" not in memory_store.memories["mem_pdf_1"]


def test_empty_forget_command_requires_explicit_scope_even_when_confirmed():
    memory_store = FakeMemoryStore(_sample_memories())
    vector_store = FakeVectorStore()
    forgetter = MemoryForgetter(
        memory_store=memory_store,
        vector_store=vector_store,
    )

    command = forgetter.parse_forget_command("forget memory")
    command.confirmed = True
    result = forgetter.execute_forget(command)

    assert result.status == "requires_explicit_scope"
    assert result.success is False
    assert result.safety_decision is not None
    assert result.deleted_memory_ids == []
    assert vector_store.deleted_ids == []
    assert "deleted" not in memory_store.memories["mem_pdf_1"]
    assert "deleted" not in memory_store.memories["mem_pdf_2"]
    assert "deleted" not in memory_store.memories["mem_project_1"]


def test_no_candidate_memories_returns_no_match():
    memory_store = FakeMemoryStore(_sample_memories())
    vector_store = FakeVectorStore()
    forgetter = MemoryForgetter(
        memory_store=memory_store,
        vector_store=vector_store,
    )

    command = forgetter.parse_forget_command("forget gamma")
    result = forgetter.execute_forget(command)

    assert result.status == "no_match"
    assert result.success is False
    assert result.matched_memory_ids == []
    assert result.deleted_memory_ids == []
    assert vector_store.deleted_ids == []


def test_low_confidence_command_requires_confirmation():
    memory_store = FakeMemoryStore(_sample_memories())
    vector_store = FakeVectorStore()
    forgetter = MemoryForgetter(
        memory_store=memory_store,
        vector_store=vector_store,
    )

    command = forgetter.parse_forget_command("forget all PDF export preferences")
    command.confidence = 0.01
    result = forgetter.execute_forget(command)

    assert result.status == "requires_confirmation"
    assert result.success is False
    assert result.deleted_memory_ids == []
    assert vector_store.deleted_ids == []
    assert "deleted" not in memory_store.memories["mem_pdf_1"]


def test_hard_delete_mode_is_not_silently_soft_deleted():
    memory_store = FakeMemoryStore(_sample_memories())
    vector_store = FakeVectorStore()
    forgetter = MemoryForgetter(
        memory_store=memory_store,
        vector_store=vector_store,
    )

    command = forgetter.parse_forget_command("forget all PDF export preferences")
    command.deletion_mode = DeletionMode.HARD
    command.confirmed = True
    result = forgetter.execute_forget(command)

    assert result.status == "unsupported_deletion_mode"
    assert result.success is False
    assert result.deleted_memory_ids == []
    assert vector_store.deleted_ids == []
    assert "deleted" not in memory_store.memories["mem_pdf_1"]
