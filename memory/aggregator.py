from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Optional

from memory.events import (
    Event,
    EventBus,
    ExecutionBlockedEvent,
    MemoryMatchedEvent,
    MemoryMutationRejectedEvent,
    MemoryStateChangedEvent,
    PolicyDecisionEvent,
)
from memory.forgetter import ConsistencyState, ForgetCommand, ForgetPreview, ForgetResult, RiskLevel, SafetyDecision


@dataclass
class _TraceResult:
    command: Optional[ForgetCommand] = None
    match_results: list[Any] = field(default_factory=list)
    matched_memory_ids: list[str] = field(default_factory=list)
    changed_memory_ids: list[str] = field(default_factory=list)
    deleted_memory_ids: list[str] = field(default_factory=list)
    invalidated_memory_ids: list[str] = field(default_factory=list)
    failed_memory_ids: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    status: str = "pending"
    success: bool = False
    safety_decision: Optional[SafetyDecision] = None
    preview: Optional[ForgetPreview] = None
    consistency_state: ConsistencyState = ConsistencyState.CONSISTENT
    completed: bool = False


class ResultAggregator:
    """Aggregates event-driven forget flow results by trace_id."""

    def __init__(self, event_bus: EventBus) -> None:
        self.event_bus = event_bus
        self.results: dict[str, _TraceResult] = {}
        event_bus.subscribe(MemoryMatchedEvent(payload={}, trace_id="bootstrap").event_type, self.handle_matched)
        event_bus.subscribe(PolicyDecisionEvent(payload={}, trace_id="bootstrap").event_type, self.handle_policy_decision)
        event_bus.subscribe(ExecutionBlockedEvent(payload={}, trace_id="bootstrap").event_type, self.handle_blocked)
        event_bus.subscribe(MemoryStateChangedEvent(payload={}, trace_id="bootstrap").event_type, self.handle_state_changed)
        event_bus.subscribe(MemoryMutationRejectedEvent(payload={}, trace_id="bootstrap").event_type, self.handle_rejected)

    def handle_matched(self, event: Event) -> None:
        result = self._trace(event.trace_id)
        command = event.payload.get("command")
        if command is not None:
            result.command = command
        result.match_results = list(event.payload.get("match_results", []) or [])
        result.matched_memory_ids = [str(memory_id) for memory_id in event.payload.get("memory_ids", [])]

    def handle_policy_decision(self, event: Event) -> None:
        result = self._trace(event.trace_id)
        policy_decision = event.payload.get("policy_decision")
        if policy_decision is None:
            return
        result.safety_decision = self._to_safety_decision(policy_decision)
        if result.command is None:
            result.command = self._command_from_event(event.payload.get("source_event"))
        if result.command is not None:
            result.preview = self._build_preview(result)

    def handle_blocked(self, event: Event) -> None:
        result = self._trace(event.trace_id)
        result.status = str(event.payload.get("status", "blocked"))
        result.success = result.status in {"preview", "simulate"}
        policy_decision = event.payload.get("policy_decision")
        if policy_decision is not None:
            result.safety_decision = self._to_safety_decision(policy_decision)
        if result.command is None:
            result.command = self._command_from_event(event.payload.get("source_event"))
        if result.command is not None:
            result.preview = self._build_preview(result)
        result.completed = True

    def handle_state_changed(self, event: Event) -> None:
        result = self._trace(event.trace_id)
        changed_ids = [str(memory_id) for memory_id in event.payload.get("changed_memory_ids", [])]
        result.changed_memory_ids.extend(
            memory_id for memory_id in changed_ids if memory_id not in result.changed_memory_ids
        )
        target_state = event.payload.get("target_state")
        if target_state == "deleted":
            result.deleted_memory_ids.extend(memory_id for memory_id in changed_ids if memory_id not in result.deleted_memory_ids)
            result.invalidated_memory_ids.extend(
                memory_id for memory_id in changed_ids if memory_id not in result.invalidated_memory_ids
            )
        self._derive_completion_status(result)
        result.completed = True

    def handle_rejected(self, event: Event) -> None:
        result = self._trace(event.trace_id)
        memory_id = event.payload.get("memory_id")
        if memory_id is not None:
            result.failed_memory_ids.append(str(memory_id))
        reason = str(event.payload.get("reason", "mutation_rejected"))
        result.errors.append(reason)
        self._derive_completion_status(result)
        result.completed = True

    def get_result(self, trace_id: str, timeout: float = 5.0) -> ForgetResult:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            result = self.results.get(trace_id)
            if result is not None and result.completed:
                return self._to_forget_result(result)
            time.sleep(0.01)
        result = self.results.get(trace_id)
        if result is None:
            raise TimeoutError(f"no events observed for trace_id={trace_id}")
        result.status = "timeout"
        result.success = False
        result.errors.append("result_aggregation_timeout")
        return self._to_forget_result(result)

    def _trace(self, trace_id: str) -> _TraceResult:
        if trace_id not in self.results:
            self.results[trace_id] = _TraceResult()
        return self.results[trace_id]

    def _to_forget_result(self, result: _TraceResult) -> ForgetResult:
        command = result.command or ForgetCommand(instruction="")
        if result.command is not None:
            result.preview = self._build_preview(result)
        return ForgetResult(
            command=command,
            matched_memory_ids=list(result.matched_memory_ids),
            deleted_memory_ids=list(result.deleted_memory_ids),
            invalidated_memory_ids=list(result.invalidated_memory_ids),
            success=result.success,
            errors=list(result.errors),
            status=result.status,
            failed_memory_ids=list(result.failed_memory_ids),
            consistency_state=result.consistency_state,
            match_results=list(result.match_results),
            safety_decision=result.safety_decision,
            preview=result.preview,
        )

    def _build_preview(self, result: _TraceResult) -> ForgetPreview:
        command = result.command or ForgetCommand(instruction="")
        safety_decision = result.safety_decision
        return ForgetPreview(
            command=command,
            match_results=list(result.match_results),
            candidate_memory_ids=list(result.matched_memory_ids),
            reasons=list(safety_decision.reasons if safety_decision is not None else []),
            risk_level=safety_decision.risk_level if safety_decision is not None else RiskLevel.LOW,
            requires_confirmation=bool(safety_decision.requires_confirmation if safety_decision is not None else False),
            safety_decision=safety_decision,
        )

    def _to_safety_decision(self, policy_decision: Any) -> SafetyDecision:
        return SafetyDecision(
            decision=policy_decision.decision,
            risk_level=policy_decision.risk_level,
            reasons=list(policy_decision.reasons),
            allowed_memory_ids=list(policy_decision.allowed_memory_ids),
            blocked_memory_ids=list(policy_decision.blocked_memory_ids),
            requires_confirmation=bool(policy_decision.requires_confirmation),
        )

    def _command_from_event(self, event: Any) -> Optional[ForgetCommand]:
        current = event
        while current is not None:
            payload = getattr(current, "payload", None)
            if isinstance(payload, dict):
                command = payload.get("command")
                if command is not None:
                    return command
                current = payload.get("source_event")
                continue
            return None
        return None

    def _derive_completion_status(self, result: _TraceResult) -> None:
        if result.errors or result.failed_memory_ids:
            if result.deleted_memory_ids or result.changed_memory_ids:
                result.status = "partial_success"
                result.consistency_state = ConsistencyState.INCONSISTENT
            else:
                result.status = "failed"
                result.consistency_state = ConsistencyState.INCONSISTENT
            result.success = False
            return
        result.status = "success"
        result.success = True
        result.consistency_state = ConsistencyState.CONSISTENT
