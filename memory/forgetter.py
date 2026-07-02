from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from difflib import SequenceMatcher
from enum import Enum
import re
from typing import Any, Iterable, Optional

from evaluation.preference_eval import get_field, normalize_text
from evaluation.retrieval_eval import memory_key


def _enum_value(value: Any) -> Any:
    return value.value if isinstance(value, Enum) else value


LOW_CONFIDENCE_THRESHOLD = 0.5


class ForgetScope(str, Enum):
    """Supported natural-language forget command scopes."""

    PREFERENCE = "preference"
    KNOWLEDGE = "knowledge"
    SENSITIVE = "sensitive"
    GENERIC = "generic"


class MatchMode(str, Enum):
    """How a forget command should match candidate memories."""

    EXACT = "exact"
    KEYWORD = "keyword"
    SEMANTIC = "semantic"
    HYBRID = "hybrid"


class DeletionMode(str, Enum):
    """How strongly a forget operation should remove memory."""

    SOFT = "soft"
    HARD = "hard"
    ARCHIVE = "archive"
    REDACT = "redact"


class ExecutionMode(str, Enum):
    """Whether a forget request is previewed, simulated, or executed."""

    PREVIEW = "preview"
    SIMULATE = "simulate"
    EXECUTE = "execute"


class SafetyDecisionType(str, Enum):
    """Programmatic outcomes from forget safety checks."""

    ALLOW = "allow"
    DENY = "deny"
    REQUIRE_CONFIRMATION = "require_confirmation"
    PARTIAL = "partial"


class RiskLevel(str, Enum):
    """Risk level assigned before a forget operation is executed."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class ConsistencyState(str, Enum):
    """Cross-store consistency state after a forget operation."""

    CONSISTENT = "consistent"
    EVENTUAL_PENDING = "eventual_pending"
    INCONSISTENT = "inconsistent"


class MatchSource(str, Enum):
    """Where a forget candidate match came from."""

    KEYWORD = "keyword"
    SEMANTIC = "semantic"
    HYBRID = "hybrid"
    MANUAL = "manual"
    FULL_SCAN = "full_scan"
    RETRIEVER = "retriever"


@dataclass
class ForgetCommand:
    """Structured representation of a natural-language forget instruction."""

    instruction: str
    # query 面向 retriever.retrieve()，query_terms 面向本模块的本地二次过滤。
    query: str = ""
    scope: ForgetScope = ForgetScope.GENERIC
    query_terms: list[str] = field(default_factory=list)
    memory_types: list[str] = field(default_factory=list)
    sensitive_only: bool = False
    scenario: Optional[Any] = None
    metadata: dict[str, Any] = field(default_factory=dict)
    match_mode: MatchMode = MatchMode.HYBRID
    deletion_mode: DeletionMode = DeletionMode.SOFT
    execution_mode: ExecutionMode = ExecutionMode.EXECUTE
    priority: str = "normal"
    urgency: str = "normal"
    requires_confirmation: bool = False
    confidence: float = 1.0
    confirmed: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "instruction": self.instruction,
            "query": self.query,
            "scope": self.scope.value,
            "query_terms": self.query_terms,
            "memory_types": self.memory_types,
            "sensitive_only": self.sensitive_only,
            "scenario": self.scenario,
            "metadata": self.metadata,
            "match_mode": _enum_value(self.match_mode),
            "deletion_mode": _enum_value(self.deletion_mode),
            "execution_mode": _enum_value(self.execution_mode),
            "priority": self.priority,
            "urgency": self.urgency,
            "requires_confirmation": self.requires_confirmation,
            "confidence": self.confidence,
            "confirmed": self.confirmed,
        }


@dataclass
class MatchResult:
    """Normalized candidate returned by MemoryMatcher-like logic."""

    memory_id: str
    score: float = 1.0
    reason: str = ""
    source: MatchSource = MatchSource.FULL_SCAN
    matched_fields: list[str] = field(default_factory=list)
    vector_id: Optional[str] = None
    memory: Optional[Any] = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "memory_id": self.memory_id,
            "score": self.score,
            "reason": self.reason,
            "source": _enum_value(self.source),
            "matched_fields": self.matched_fields,
            "vector_id": self.vector_id,
        }


@dataclass
class SafetyDecision:
    """Programmatic safety output that can drive final execution gates."""

    decision: SafetyDecisionType = SafetyDecisionType.ALLOW
    risk_level: RiskLevel = RiskLevel.LOW
    reasons: list[str] = field(default_factory=list)
    allowed_memory_ids: list[str] = field(default_factory=list)
    blocked_memory_ids: list[str] = field(default_factory=list)
    requires_confirmation: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "decision": _enum_value(self.decision),
            "risk_level": _enum_value(self.risk_level),
            "reasons": self.reasons,
            "allowed_memory_ids": self.allowed_memory_ids,
            "blocked_memory_ids": self.blocked_memory_ids,
            "requires_confirmation": self.requires_confirmation,
        }


@dataclass
class ForgetPreview:
    """Preview of a forget operation before mutation."""

    command: ForgetCommand
    match_results: list[MatchResult] = field(default_factory=list)
    candidate_memory_ids: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    risk_level: RiskLevel = RiskLevel.LOW
    requires_confirmation: bool = False
    safety_decision: Optional[SafetyDecision] = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "command": self.command.as_dict(),
            "match_results": [result.as_dict() for result in self.match_results],
            "candidate_memory_ids": self.candidate_memory_ids,
            "reasons": self.reasons,
            "risk_level": _enum_value(self.risk_level),
            "requires_confirmation": self.requires_confirmation,
            "safety_decision": self.safety_decision.as_dict() if self.safety_decision else None,
        }


@dataclass
class AuditLog:
    """Audit record for a forget command execution."""

    action: str
    command: ForgetCommand
    actor: str = "system"
    memory_ids: list[str] = field(default_factory=list)
    created_at: datetime = field(default_factory=datetime.utcnow)
    metadata: dict[str, Any] = field(default_factory=dict)
    event_id: str = ""
    trace_id: str = ""
    event_type: str = "forget"
    before_state: dict[str, Any] = field(default_factory=dict)
    after_state: dict[str, Any] = field(default_factory=dict)
    reason: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "command": self.command.as_dict(),
            "actor": self.actor,
            "memory_ids": self.memory_ids,
            "created_at": self.created_at.isoformat(),
            "metadata": self.metadata,
            "event_id": self.event_id,
            "trace_id": self.trace_id,
            "event_type": self.event_type,
            "before_state": self.before_state,
            "after_state": self.after_state,
            "reason": self.reason,
        }


@dataclass
class ForgetResult:
    """Result returned by MemoryForgetter.execute_forget."""

    command: ForgetCommand
    # 分开记录三个阶段，便于评审时发现“匹配、删除、索引失效”是否存在数量漂移。
    matched_memory_ids: list[str] = field(default_factory=list)
    deleted_memory_ids: list[str] = field(default_factory=list)
    invalidated_memory_ids: list[str] = field(default_factory=list)
    audit_log: Optional[AuditLog] = None
    success: bool = True
    errors: list[str] = field(default_factory=list)
    status: str = "success"
    failed_memory_ids: list[str] = field(default_factory=list)
    pending_vector_deletion_ids: list[str] = field(default_factory=list)
    audit_event_id: str = ""
    consistency_state: ConsistencyState = ConsistencyState.CONSISTENT
    match_results: list[MatchResult] = field(default_factory=list)
    safety_decision: Optional[SafetyDecision] = None
    preview: Optional[ForgetPreview] = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "command": self.command.as_dict(),
            "matched_memory_ids": self.matched_memory_ids,
            "deleted_memory_ids": self.deleted_memory_ids,
            "invalidated_memory_ids": self.invalidated_memory_ids,
            "audit_log": self.audit_log.as_dict() if self.audit_log is not None else None,
            "success": self.success,
            "errors": self.errors,
            "status": self.status,
            "failed_memory_ids": self.failed_memory_ids,
            "pending_vector_deletion_ids": self.pending_vector_deletion_ids,
            "audit_event_id": self.audit_event_id,
            "consistency_state": _enum_value(self.consistency_state),
            "match_results": [result.as_dict() for result in self.match_results],
            "safety_decision": self.safety_decision.as_dict() if self.safety_decision else None,
            "preview": self.preview.as_dict() if self.preview else None,
        }


class MemoryForgetter:
    """Parse and execute natural-language memory forgetting commands."""

    def __init__(
        self,
        memory_store: Any = None,
        vector_store: Any = None,
        retriever: Any = None,
        audit_store: Any = None,
        actor: str = "system",
        fuzzy_threshold: float = 0.55,
        retrieval_top_k: int = 100,
    ) -> None:
        # 通过依赖注入对接 A 组 Memory Store、C 组 Retriever/Vector Store，
        # forgetter 只负责遗忘流程编排，不直接拥有存储或检索实现。
        self.memory_store = memory_store
        self.vector_store = vector_store or get_field(memory_store, "vector_store")
        self.retriever = retriever or get_field(memory_store, "retriever")
        self.audit_store = audit_store or get_field(memory_store, "audit_store")
        self.actor = actor
        self.fuzzy_threshold = fuzzy_threshold
        self.retrieval_top_k = retrieval_top_k
        self._last_matched_memories: dict[str, Any] = {}
        self._last_deleted_memory_ids: list[str] = []
        self._last_invalidated_memory_ids: list[str] = []
        self._last_match_results: list[MatchResult] = []
        self._last_safety_decision: Optional[SafetyDecision] = None
        self._last_preview: Optional[ForgetPreview] = None

    def parse_forget_command(self, instruction: str) -> ForgetCommand:
        """Convert a natural-language instruction into a ForgetCommand."""
        normalized = normalize_text(instruction)
        metadata: dict[str, Any] = {}

        # 功能点 1：解析“忘记所有 PDF 导出的偏好”。
        # 识别 PDF/导出 + 偏好关键词，并限制 memory_type=preference，降低误删范围。
        if self._contains_any(normalized, ("pdf", "\u5bfc\u51fa", "export")) and self._contains_any(
            normalized,
            ("\u504f\u597d", "preference", "prefer"),
        ):
            return ForgetCommand(
                instruction=instruction,
                query="pdf export preference",
                scope=ForgetScope.PREFERENCE,
                query_terms=["pdf", "\u5bfc\u51fa", "export"],
                memory_types=["preference"],
                metadata={"parser": "keyword_rule"},
            )

        project_name = self._extract_project_name(instruction)
        # 功能点 1：解析“删除关于项目 X 的知识”。
        # 先抽取项目名，再限制 memory_type=knowledge，表示只遗忘该项目相关知识。
        if project_name and self._contains_any(normalized, ("\u77e5\u8bc6", "knowledge")):
            metadata["project"] = project_name
            return ForgetCommand(
                instruction=instruction,
                query=project_name,
                scope=ForgetScope.KNOWLEDGE,
                query_terms=[
                    project_name,
                    f"\u9879\u76ee {project_name}",
                    f"project {project_name}",
                ],
                memory_types=["knowledge"],
                metadata={**metadata, "parser": "keyword_rule"},
            )

        # 功能点 1：解析“清除所有密码相关的记忆”。
        # 命中密码、token、凭证等敏感关键词时，开启 sensitive_only 安全过滤。
        if self._contains_any(
            normalized,
            ("\u5bc6\u7801", "password", "secret", "token", "\u51ed\u8bc1", "credential"),
        ):
            return ForgetCommand(
                instruction=instruction,
                query="password secret credential",
                scope=ForgetScope.SENSITIVE,
                query_terms=[
                    "\u5bc6\u7801",
                    "password",
                    "secret",
                    "token",
                    "\u51ed\u8bc1",
                    "credential",
                ],
                sensitive_only=True,
                metadata={"parser": "keyword_rule"},
            )

        # 通用兜底：未知命令不直接失败，而是提取关键词构造 GENERIC 遗忘命令。
        query_terms = self._keywords_from_instruction(instruction)
        return ForgetCommand(
            instruction=instruction,
            query=" ".join(query_terms),
            scope=ForgetScope.GENERIC,
            query_terms=query_terms,
            metadata={"parser": "keyword_rule"},
        )

    def preview_forget(self, command: ForgetCommand) -> ForgetPreview:
        """Build a non-mutating preview for a forget command."""
        matched_memories = self._match_memories(command)
        match_results = self._build_match_results(command, matched_memories)
        safety_decision = self._evaluate_safety(command, match_results)
        preview = ForgetPreview(
            command=command,
            match_results=match_results,
            candidate_memory_ids=[result.memory_id for result in match_results],
            reasons=list(safety_decision.reasons),
            risk_level=safety_decision.risk_level,
            requires_confirmation=safety_decision.requires_confirmation,
            safety_decision=safety_decision,
        )
        self._last_matched_memories = {
            result.memory_id: result.memory for result in match_results if result.memory is not None
        }
        self._last_match_results = match_results
        self._last_safety_decision = safety_decision
        self._last_preview = preview
        return preview

    def execute_forget(self, command: ForgetCommand) -> ForgetResult:
        """Match memories, soft-delete them, invalidate indices, and write audit."""
        errors: list[str] = []
        preview = self.preview_forget(command)
        safety_decision = preview.safety_decision or SafetyDecision()
        all_memory_ids = [result.memory_id for result in preview.match_results]
        memory_ids = list(safety_decision.allowed_memory_ids)
        allowed_set = set(memory_ids)
        self._last_matched_memories = {
            memory_id: memory
            for memory_id, memory in self._last_matched_memories.items()
            if memory_id in allowed_set
        }

        gate_result = self._final_execution_gate(command, safety_decision)
        if gate_result is not None:
            command.metadata["result_status"] = gate_result
            audit_log: Optional[AuditLog] = None
            try:
                audit_log = self.audit_forget(command)
            except Exception:
                audit_log = None
            return ForgetResult(
                command=command,
                matched_memory_ids=all_memory_ids,
                audit_log=audit_log,
                success=gate_result in {"preview", "simulate"},
                status=gate_result,
                match_results=list(preview.match_results),
                safety_decision=safety_decision,
                preview=preview,
                audit_event_id=audit_log.event_id if audit_log is not None else "",
            )

        try:
            self.soft_delete(memory_ids)
        except Exception as exc:  # pragma: no cover - defensive integration guard
            errors.append(f"soft_delete failed: {exc}")

        try:
            self.invalidate_indices(list(self._last_deleted_memory_ids))
        except Exception as exc:  # pragma: no cover - defensive integration guard
            errors.append(f"invalidate_indices failed: {exc}")

        audit_log: Optional[AuditLog] = None
        command.metadata["result_status"] = self._result_status(errors, set(self._last_deleted_memory_ids))
        try:
            audit_log = self.audit_forget(command)
        except Exception as exc:  # pragma: no cover - defensive integration guard
            errors.append(f"audit_forget failed: {exc}")

        deleted_ids = set(self._last_deleted_memory_ids)
        invalidated_ids = set(self._last_invalidated_memory_ids)
        pending_vector_ids = sorted(deleted_ids - invalidated_ids)
        status = self._result_status(errors, deleted_ids)
        consistency_state = self._consistency_state(
            deleted_ids=deleted_ids,
            invalidated_ids=invalidated_ids,
            errors=errors,
        )

        return ForgetResult(
            command=command,
            matched_memory_ids=all_memory_ids,
            deleted_memory_ids=list(self._last_deleted_memory_ids),
            invalidated_memory_ids=list(self._last_invalidated_memory_ids),
            audit_log=audit_log,
            success=not errors,
            errors=errors,
            status=status,
            failed_memory_ids=sorted(allowed_set - deleted_ids),
            pending_vector_deletion_ids=pending_vector_ids,
            audit_event_id=audit_log.event_id if audit_log is not None else "",
            consistency_state=consistency_state,
            match_results=list(preview.match_results),
            safety_decision=safety_decision,
            preview=preview,
        )

    def soft_delete(self, memory_ids: list[str]) -> None:
        """Soft-delete memories without physically removing them from storage."""
        deleted_at = datetime.utcnow()
        deleted_ids: list[str] = []

        for memory_id in memory_ids:
            memory = self._last_matched_memories.get(memory_id)
            # 功能点 3：软删除优先复用 A 组 Memory Store 的原生接口。
            # 如果 store 已实现 mark_deleted/update_memory，就不在这里重复造存储逻辑。
            if self._mark_deleted_with_store(memory_id, memory, deleted_at):
                deleted_ids.append(memory_id)
                continue
            if memory is None:
                memory = self._get_memory(memory_id)
            if memory is None:
                continue
            # 兜底软删除：不物理删除，只标记 deleted/deleted_at，保证数据可审计、可恢复。
            self._set_field(memory, "deleted", True)
            self._set_field(memory, "deleted_at", deleted_at)
            self._persist_memory(memory_id, memory)
            deleted_ids.append(memory_id)

        self._last_deleted_memory_ids = deleted_ids

    def invalidate_indices(self, memory_ids: list[str]) -> None:
        """Invalidate vector indices for deleted memories using the configured vector store."""
        self._last_invalidated_memory_ids = []
        if not memory_ids or self.vector_store is None:
            return

        # 功能点 4：删除 Memory 后必须同步删除向量索引，避免被遗忘内容仍被召回。
        # C-03 约定 delete(memory_ids)，其他方法名用于兼容不同向量存储适配层。
        for method_name in ("delete", "delete_memory", "delete_embeddings", "remove", "remove_embeddings"):
            method = getattr(self.vector_store, method_name, None)
            if method is None:
                continue
            if method_name == "delete_memory":
                for memory_id in memory_ids:
                    method(memory_id)
                self._last_invalidated_memory_ids = list(memory_ids)
                return
            try:
                method(memory_ids)
            except TypeError:
                method(ids=memory_ids)
            self._last_invalidated_memory_ids = list(memory_ids)
            return

    def audit_forget(self, command: ForgetCommand) -> AuditLog:
        """Create and persist an audit log for the most recent forget execution."""
        # 功能点 5：审计日志记录 who/when/what，满足隐私、合规和误删追踪需求。
        audit_log = AuditLog(
            action="forget",
            command=command,
            actor=str(command.metadata.get("actor", self.actor)),
            memory_ids=list(self._last_deleted_memory_ids),
            metadata={
                "matched_count": len(self._last_matched_memories),
                "instruction": command.instruction,
                "matched_memory_ids": [result.memory_id for result in self._last_match_results],
                "allowed_memory_ids": list(self._last_safety_decision.allowed_memory_ids)
                if self._last_safety_decision is not None
                else [],
                "blocked_memory_ids": list(self._last_safety_decision.blocked_memory_ids)
                if self._last_safety_decision is not None
                else [],
                "deleted_memory_ids": list(self._last_deleted_memory_ids),
                "policy_reasons": list(self._last_safety_decision.reasons)
                if self._last_safety_decision is not None
                else [],
                "actor": str(command.metadata.get("actor", self.actor)),
                "trace_id": str(command.metadata.get("trace_id", "")),
                "status": str(command.metadata.get("result_status", "")),
                "safety_decision": self._last_safety_decision.as_dict()
                if self._last_safety_decision is not None
                else None,
            },
            event_id=f"forget-{datetime.utcnow().strftime('%Y%m%d%H%M%S%f')}",
            trace_id=str(command.metadata.get("trace_id", "")),
            event_type="memory_forget",
            before_state={"matched_memory_ids": [result.memory_id for result in self._last_match_results]},
            after_state={"deleted_memory_ids": list(self._last_deleted_memory_ids)},
            reason="; ".join(self._last_safety_decision.reasons)
            if self._last_safety_decision is not None
            else "",
        )
        target = self.audit_store or self.memory_store
        if target is not None:
            for method_name in ("append_audit_log", "add_audit_log", "audit", "log"):
                method = getattr(target, method_name, None)
                if method is not None:
                    method(audit_log)
                    break
        return audit_log

    def _build_match_results(self, command: ForgetCommand, memories: list[Any]) -> list[MatchResult]:
        source = MatchSource.RETRIEVER if self.retriever is not None else MatchSource.FULL_SCAN
        results: list[MatchResult] = []
        for memory in memories:
            matched_fields = self._matched_fields(memory, command.query_terms)
            results.append(
                MatchResult(
                    memory_id=memory_key(memory),
                    score=float(get_field(memory, "score", 1.0) or 1.0),
                    reason=self._match_reason(command, matched_fields),
                    source=source,
                    matched_fields=matched_fields,
                    vector_id=self._vector_id(memory),
                    memory=memory,
                )
            )
        return results

    def _evaluate_safety(self, command: ForgetCommand, match_results: list[MatchResult]) -> SafetyDecision:
        memory_ids = [result.memory_id for result in match_results]
        reasons: list[str] = []
        risk_level = RiskLevel.LOW
        decision = SafetyDecisionType.ALLOW
        requires_confirmation = bool(command.requires_confirmation)

        if self._is_empty_query(command):
            reasons.append("empty_query_requires_explicit_scope")
            risk_level = RiskLevel.CRITICAL
            decision = SafetyDecisionType.DENY
            requires_confirmation = False

        if self._unsupported_legacy_deletion_mode(command):
            reasons.append("unsupported_deletion_mode")
            risk_level = RiskLevel.CRITICAL
            decision = SafetyDecisionType.DENY
            requires_confirmation = False

        if self._confidence(command) < LOW_CONFIDENCE_THRESHOLD and decision != SafetyDecisionType.DENY:
            reasons.append("low_confidence_requires_confirmation")
            risk_level = self._max_risk(risk_level, RiskLevel.HIGH)
            decision = SafetyDecisionType.REQUIRE_CONFIRMATION
            requires_confirmation = True

        if len(memory_ids) > int(command.metadata.get("confirmation_threshold", 20)):
            reasons.append("large_candidate_set")
            risk_level = self._max_risk(risk_level, RiskLevel.HIGH)
            if decision != SafetyDecisionType.DENY:
                decision = SafetyDecisionType.REQUIRE_CONFIRMATION
                requires_confirmation = True

        if command.sensitive_only:
            reasons.append("sensitive_memory_scope")
            risk_level = self._max_risk(risk_level, RiskLevel.HIGH)
            if decision != SafetyDecisionType.DENY:
                decision = SafetyDecisionType.REQUIRE_CONFIRMATION
                requires_confirmation = True

        if not memory_ids:
            reasons.append("no_candidate_memories")
            if decision != SafetyDecisionType.DENY:
                decision = SafetyDecisionType.DENY

        if not reasons:
            reasons.append("matched_candidates_passed_safety_policy")

        return SafetyDecision(
            decision=decision,
            risk_level=risk_level,
            reasons=reasons,
            allowed_memory_ids=memory_ids,
            blocked_memory_ids=[],
            requires_confirmation=requires_confirmation,
        )

    def _final_execution_gate(
        self,
        command: ForgetCommand,
        safety_decision: SafetyDecision,
    ) -> Optional[str]:
        execution_mode = _enum_value(command.execution_mode)
        if execution_mode == ExecutionMode.PREVIEW.value:
            return "preview"
        if execution_mode == ExecutionMode.SIMULATE.value:
            return "simulate"
        if "unsupported_deletion_mode" in safety_decision.reasons:
            return "unsupported_deletion_mode"
        if "empty_query_requires_explicit_scope" in safety_decision.reasons:
            return "requires_explicit_scope"
        if "no_candidate_memories" in safety_decision.reasons:
            return "no_match"
        if safety_decision.decision == SafetyDecisionType.DENY:
            return "denied"
        if safety_decision.requires_confirmation and not command.confirmed:
            return "requires_confirmation"
        return None

    def _result_status(self, errors: list[str], deleted_ids: set[str]) -> str:
        if not errors:
            return "success"
        if deleted_ids:
            return "partial_success"
        return "failed"

    def _consistency_state(
        self,
        deleted_ids: set[str],
        invalidated_ids: set[str],
        errors: list[str],
    ) -> ConsistencyState:
        if errors:
            return ConsistencyState.INCONSISTENT
        if self.vector_store is not None and deleted_ids - invalidated_ids:
            return ConsistencyState.EVENTUAL_PENDING
        return ConsistencyState.CONSISTENT

    def _match_memories(self, command: ForgetCommand) -> list[Any]:
        # 功能点 2：优先使用 C 组 Retriever 召回候选记忆；
        # 如果检索模块尚未接入，则回退到 memory_store 全量扫描，方便并行开发和 mock 测试。
        if self._is_empty_query(command):
            return []
        if self.retriever is not None and hasattr(self.retriever, "retrieve"):
            return self._match_with_retriever(command)

        memories = []
        for memory in self._iter_memories():
            # 已软删除的记忆不再参与后续遗忘匹配。
            if get_field(memory, "deleted", False):
                continue
            if not self._matches_memory_type(memory, command.memory_types):
                continue
            if command.sensitive_only and not self._is_sensitive(memory):
                continue
            if self._matches_terms(memory, command.query_terms):
                memories.append(memory)
        return memories

    def _match_with_retriever(self, command: ForgetCommand) -> list[Any]:
        query = command.query or " ".join(command.query_terms) or command.instruction
        try:
            # 对接 C-04 HybridRetriever.retrieve(query, top_k, scenario, memory_types)。
            results = self.retriever.retrieve(
                query=query,
                top_k=self.retrieval_top_k,
                scenario=command.scenario,
                memory_types=command.memory_types or None,
            )
        except TypeError:
            results = self.retriever.retrieve(query, top_k=self.retrieval_top_k)

        memories = []
        for result in results or []:
            memory = get_field(result, "memory", result)
            # Retriever 负责提高召回率；forgetter 仍要做删除前安全过滤，避免误删。
            if get_field(memory, "deleted", False):
                continue
            if not self._matches_memory_type(memory, command.memory_types):
                continue
            if command.sensitive_only and not self._is_sensitive(memory):
                continue
            if self._matches_terms(memory, command.query_terms):
                memories.append(memory)
        return memories

    def _iter_memories(self) -> Iterable[Any]:
        if self.memory_store is None:
            return []

        for method_name in ("list_memories", "all_memories", "get_all_memories", "get_all", "list", "all"):
            method = getattr(self.memory_store, method_name, None)
            if method is not None:
                return list(method() or [])

        for field_name in ("memories", "records", "items"):
            value = get_field(self.memory_store, field_name)
            if value is None:
                continue
            if isinstance(value, dict):
                return list(value.values())
            return list(value)

        if isinstance(self.memory_store, dict):
            return list(self.memory_store.values())
        if isinstance(self.memory_store, list):
            return list(self.memory_store)
        return []

    def _matches_memory_type(self, memory: Any, memory_types: list[str]) -> bool:
        if not memory_types:
            return True
        # memory_type 过滤用于把“偏好遗忘”和“知识遗忘”等不同范围隔离开。
        actual_type = normalize_text(get_field(memory, "memory_type", get_field(memory, "type", "")))
        expected_types = {normalize_text(memory_type) for memory_type in memory_types}
        return actual_type in expected_types

    def _is_sensitive(self, memory: Any) -> bool:
        # sensitive_only 场景下，既支持显式敏感字段，也支持按类型和内容关键词判断。
        if bool(get_field(memory, "sensitive", False)) or bool(get_field(memory, "is_sensitive", False)):
            return True
        memory_type = normalize_text(get_field(memory, "memory_type", get_field(memory, "type", "")))
        if memory_type in {"sensitive", "secret", "credential"}:
            return True
        content = self._memory_text(memory)
        return self._contains_any(
            content,
            ("\u5bc6\u7801", "password", "secret", "token", "credential", "\u51ed\u8bc1"),
        )

    def _matches_terms(self, memory: Any, query_terms: list[str]) -> bool:
        if not query_terms:
            return True
        content = self._memory_text(memory)
        for term in query_terms:
            normalized_term = normalize_text(term)
            if normalized_term and normalized_term in content:
                return True
            # 功能点 2：模糊匹配用于覆盖改写、大小写、格式差异导致的非完全一致文本。
            if normalized_term and SequenceMatcher(None, normalized_term, content).ratio() >= self.fuzzy_threshold:
                return True
        return False

    def _matched_fields(self, memory: Any, query_terms: list[str]) -> list[str]:
        if not query_terms:
            return ["content", "text", "summary", "title", "metadata"]

        matched_fields: list[str] = []
        for field_name in ("content", "text", "summary", "title", "metadata"):
            value = get_field(memory, field_name, "")
            normalized_value = normalize_text(str(value))
            if any(normalize_text(term) in normalized_value for term in query_terms if term):
                matched_fields.append(field_name)
        return matched_fields or ["fuzzy_text"]

    def _match_reason(self, command: ForgetCommand, matched_fields: list[str]) -> str:
        if command.sensitive_only:
            return "matched sensitive forget scope"
        if command.memory_types:
            return f"matched memory_types={command.memory_types} fields={matched_fields}"
        return f"matched query_terms={command.query_terms} fields={matched_fields}"

    def _vector_id(self, memory: Any) -> Optional[str]:
        vector_id = get_field(memory, "vector_id")
        if vector_id is not None:
            return str(vector_id)
        metadata = get_field(memory, "metadata", {})
        if isinstance(metadata, dict) and metadata.get("vector_id") is not None:
            return str(metadata["vector_id"])
        return None

    def _memory_text(self, memory: Any) -> str:
        # 将不同 MemoryRecord 可能使用的文本字段合并，统一作为匹配文本。
        fields = [
            get_field(memory, "content", ""),
            get_field(memory, "text", ""),
            get_field(memory, "summary", ""),
            get_field(memory, "title", ""),
            get_field(memory, "metadata", {}),
        ]
        return normalize_text(" ".join(str(field) for field in fields if field))

    def _mark_deleted_with_store(self, memory_id: str, memory: Any, deleted_at: datetime) -> bool:
        if self.memory_store is None:
            return False
        mark_deleted = getattr(self.memory_store, "mark_deleted", None)
        if mark_deleted is not None:
            # A-07 测试任务要求 test_mark_deleted；这里优先适配该原始接口。
            try:
                mark_deleted(memory_id=memory_id, deleted_at=deleted_at)
            except TypeError:
                mark_deleted(memory_id)
            return True

        update_memory = getattr(self.memory_store, "update_memory", None)
        if update_memory is not None:
            # 兼容部分 store 以 update_memory 形式暴露软删除更新。
            try:
                update_memory(memory_id, deleted=True, deleted_at=deleted_at)
            except TypeError:
                update_memory(memory_id, {"deleted": True, "deleted_at": deleted_at})
            return True

        update = getattr(self.memory_store, "update", None)
        if update is not None and not isinstance(self.memory_store, dict):
            update(memory_id, {"deleted": True, "deleted_at": deleted_at})
            return True

        if memory is None:
            return False
        return False

    def _persist_memory(self, memory_id: str, memory: Any) -> None:
        if self.memory_store is None:
            return
        save = getattr(self.memory_store, "save", None)
        if save is not None:
            # 对象式 store 的兜底持久化入口。
            save(memory)
            return
        upsert = getattr(self.memory_store, "upsert", None)
        if upsert is not None:
            # 支持 upsert 型存储，避免 forgetter 关心具体数据库实现。
            upsert(memory)
            return
        if isinstance(self.memory_store, dict):
            self.memory_store[memory_id] = memory

    def _get_memory(self, memory_id: str) -> Any:
        if self.memory_store is None:
            return None
        for method_name in ("get_memory", "get", "find"):
            method = getattr(self.memory_store, method_name, None)
            if method is not None:
                return method(memory_id)
        if isinstance(self.memory_store, dict):
            return self.memory_store.get(memory_id)
        return None

    @staticmethod
    def _set_field(memory: Any, field_name: str, value: Any) -> None:
        if isinstance(memory, dict):
            memory[field_name] = value
        else:
            setattr(memory, field_name, value)

    @staticmethod
    def _contains_any(text: str, keywords: tuple[str, ...]) -> bool:
        return any(keyword in text for keyword in keywords)

    @staticmethod
    def _extract_project_name(instruction: str) -> Optional[str]:
        # 从“项目 X”或“project X”中提取项目名，供知识类遗忘使用。
        patterns = (
            r"\u9879\u76ee\s*([A-Za-z0-9_\-\u4e00-\u9fff]+)",
            r"project\s+([A-Za-z0-9_\-]+)",
        )
        for pattern in patterns:
            match = re.search(pattern, instruction, flags=re.IGNORECASE)
            if match:
                return match.group(1)
        return None

    @staticmethod
    def _keywords_from_instruction(instruction: str) -> list[str]:
        # 通用命令的简单关键词提取：去掉遗忘动作词，保留可用于检索的实体词。
        tokens = re.findall(r"[A-Za-z0-9_\-\u4e00-\u9fff]+", instruction)
        stopwords = {
            "\u5fd8\u8bb0",
            "\u5220\u9664",
            "\u6e05\u9664",
            "\u6240\u6709",
            "\u5173\u4e8e",
            "\u7684",
            "\u8bb0\u5fc6",
            "memory",
            "forget",
            "delete",
        }
        return [token for token in tokens if normalize_text(token) not in stopwords]

    @staticmethod
    def _is_empty_query(command: ForgetCommand) -> bool:
        return not normalize_text(command.query) and not [
            term for term in command.query_terms if normalize_text(term)
        ]

    @staticmethod
    def _confidence(command: ForgetCommand) -> float:
        try:
            return max(0.0, min(1.0, float(command.confidence)))
        except (TypeError, ValueError):
            return 0.0

    @staticmethod
    def _unsupported_legacy_deletion_mode(command: ForgetCommand) -> bool:
        return _enum_value(command.deletion_mode) in {
            DeletionMode.HARD.value,
            DeletionMode.REDACT.value,
            DeletionMode.ARCHIVE.value,
        }

    @staticmethod
    def _max_risk(current: RiskLevel, candidate: RiskLevel) -> RiskLevel:
        order = {
            RiskLevel.LOW: 0,
            RiskLevel.MEDIUM: 1,
            RiskLevel.HIGH: 2,
            RiskLevel.CRITICAL: 3,
        }
        return candidate if order[candidate] > order[current] else current
