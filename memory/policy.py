from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from memory.events import (
    Event,
    EventBus,
    MemoryArchiveRequestedEvent,
    MemoryConsolidatedEvent,
    MemoryConsolidationRequestedEvent,
    MemoryDecayRequestedEvent,
    MemoryMatchedEvent,
    PolicyDecisionEvent,
)
from memory.forgetter import DeletionMode, RiskLevel, SafetyDecisionType


LOW_CONFIDENCE_THRESHOLD = 0.5


_RISK_ORDER = {
    RiskLevel.LOW: 0,
    RiskLevel.MEDIUM: 1,
    RiskLevel.HIGH: 2,
    RiskLevel.CRITICAL: 3,
}


@dataclass
class PolicyDecision:
    """Unified policy decision for forget, lifecycle, and consolidation actions."""

    decision: SafetyDecisionType = SafetyDecisionType.ALLOW
    risk_level: RiskLevel = RiskLevel.LOW
    allowed_memory_ids: list[str] = field(default_factory=list)
    blocked_memory_ids: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    action_type: str = "forget"
    target_state: str = "deleted"
    metadata: dict = field(default_factory=dict)

    @property
    def requires_confirmation(self) -> bool:
        return self.decision == SafetyDecisionType.REQUIRE_CONFIRMATION

    def as_dict(self) -> dict:
        return {
            "decision": self.decision.value,
            "risk_level": self.risk_level.value,
            "allowed_memory_ids": self.allowed_memory_ids,
            "blocked_memory_ids": self.blocked_memory_ids,
            "reasons": self.reasons,
            "action_type": self.action_type,
            "target_state": self.target_state,
            "metadata": self.metadata,
        }


class Policy(Protocol):
    def evaluate(self, event: Event) -> PolicyDecision | None:
        ...


class ForgetPolicy:
    def evaluate(self, event: Event) -> PolicyDecision | None:
        if event.event_type != MemoryMatchedEvent(payload={}, trace_id="bootstrap").event_type:
            return None
        command = event.payload["command"]
        memory_ids = [str(memory_id) for memory_id in event.payload.get("memory_ids", [])]
        deletion_mode = getattr(command.deletion_mode, "value", command.deletion_mode)
        target_state = "archived" if deletion_mode == DeletionMode.ARCHIVE.value else "deleted"
        if deletion_mode in {DeletionMode.HARD.value, DeletionMode.REDACT.value}:
            return PolicyDecision(
                decision=SafetyDecisionType.DENY,
                risk_level=RiskLevel.CRITICAL,
                blocked_memory_ids=memory_ids,
                reasons=["unsupported_deletion_mode"],
                action_type="forget",
                target_state=target_state,
                metadata={"command": command, "status": "unsupported_deletion_mode"},
            )
        if self._is_empty_query(command):
            return PolicyDecision(
                decision=SafetyDecisionType.DENY,
                risk_level=RiskLevel.CRITICAL,
                blocked_memory_ids=memory_ids,
                reasons=["empty_query_requires_explicit_scope"],
                action_type="forget",
                target_state=target_state,
                metadata={"command": command, "status": "requires_explicit_scope"},
            )
        if not memory_ids:
            return PolicyDecision(
                decision=SafetyDecisionType.DENY,
                risk_level=RiskLevel.LOW,
                reasons=["no_candidate_memories"],
                action_type="forget",
                target_state=target_state,
                metadata={"command": command, "status": "no_match"},
            )
        if self._confidence(command) < LOW_CONFIDENCE_THRESHOLD:
            return PolicyDecision(
                decision=SafetyDecisionType.REQUIRE_CONFIRMATION,
                risk_level=RiskLevel.HIGH,
                allowed_memory_ids=memory_ids,
                reasons=["low_confidence_requires_confirmation"],
                action_type="forget",
                target_state=target_state,
                metadata={"command": command},
            )
        return PolicyDecision(
            decision=SafetyDecisionType.ALLOW,
            risk_level=RiskLevel.LOW,
            allowed_memory_ids=memory_ids,
            reasons=["forget_policy_allow"],
            action_type="forget",
            target_state=target_state,
            metadata={"command": command},
        )

    def _is_empty_query(self, command) -> bool:
        return not str(getattr(command, "query", "")).strip() and not [
            term for term in getattr(command, "query_terms", []) if str(term).strip()
        ]

    def _confidence(self, command) -> float:
        try:
            return max(0.0, min(1.0, float(getattr(command, "confidence", 0.0))))
        except (TypeError, ValueError):
            return 0.0


class LifecyclePolicy:
    def evaluate(self, event: Event) -> PolicyDecision | None:
        if event.event_type == MemoryDecayRequestedEvent(payload={}, trace_id="bootstrap").event_type:
            memory_ids = [str(event.payload["memory_id"])]
            return PolicyDecision(
                decision=SafetyDecisionType.ALLOW,
                risk_level=RiskLevel.LOW,
                allowed_memory_ids=memory_ids,
                reasons=["lifecycle_decay_allow"],
                action_type="decay",
                target_state="active",
                metadata={"patch": {"retention_score": event.payload.get("retention_score")}},
            )
        if event.event_type == MemoryArchiveRequestedEvent(payload={}, trace_id="bootstrap").event_type:
            memory_ids = [str(event.payload["memory_id"])]
            return PolicyDecision(
                decision=SafetyDecisionType.ALLOW,
                risk_level=RiskLevel.MEDIUM,
                allowed_memory_ids=memory_ids,
                reasons=["lifecycle_archive_allow"],
                action_type="archive",
                target_state="archived",
            )
        return None


class ConsolidationPolicy:
    def evaluate(self, event: Event) -> PolicyDecision | None:
        if event.event_type == MemoryConsolidationRequestedEvent(payload={}, trace_id="bootstrap").event_type:
            return None
        if event.event_type == MemoryConsolidatedEvent(payload={}, trace_id="bootstrap").event_type:
            memory_ids = [str(memory_id) for memory_id in event.payload.get("source_memory_ids", [])]
            return PolicyDecision(
                decision=SafetyDecisionType.ALLOW,
                risk_level=RiskLevel.MEDIUM,
                allowed_memory_ids=memory_ids,
                reasons=["consolidation_completed_supersede_sources"],
                action_type="consolidate",
                target_state="superseded",
                metadata={"summary_memory_id": event.payload.get("summary_memory_id")},
            )
        return None


class SensitiveDataPolicy:
    def evaluate(self, event: Event) -> PolicyDecision | None:
        if event.event_type != MemoryMatchedEvent(payload={}, trace_id="bootstrap").event_type:
            return None
        command = event.payload["command"]
        if not getattr(command, "sensitive_only", False):
            return None
        return PolicyDecision(
            decision=SafetyDecisionType.REQUIRE_CONFIRMATION,
            risk_level=RiskLevel.HIGH,
            allowed_memory_ids=[str(memory_id) for memory_id in event.payload.get("memory_ids", [])],
            reasons=["sensitive_scope_requires_confirmation"],
            action_type="forget",
            target_state="deleted",
            metadata={"command": command},
        )


class StateTransitionPolicy:
    def evaluate(self, event: Event) -> PolicyDecision | None:
        return None


class PolicyEngine:
    """Event-driven plugin policy engine."""

    def __init__(self, event_bus: EventBus, policies: list[Policy] | None = None) -> None:
        self.event_bus = event_bus
        self.policies = policies or [
            ForgetPolicy(),
            LifecyclePolicy(),
            ConsolidationPolicy(),
            SensitiveDataPolicy(),
            StateTransitionPolicy(),
        ]
        for event_type in (
            MemoryMatchedEvent(payload={}, trace_id="bootstrap").event_type,
            MemoryDecayRequestedEvent(payload={}, trace_id="bootstrap").event_type,
            MemoryArchiveRequestedEvent(payload={}, trace_id="bootstrap").event_type,
            MemoryConsolidationRequestedEvent(payload={}, trace_id="bootstrap").event_type,
            MemoryConsolidatedEvent(payload={}, trace_id="bootstrap").event_type,
        ):
            event_bus.subscribe(event_type, self.handle_event)

    def handle_event(self, event: Event) -> None:
        decisions = [decision for policy in self.policies if (decision := policy.evaluate(event)) is not None]
        if not decisions:
            return
        decision = self._merge(decisions)
        self.event_bus.publish(
            PolicyDecisionEvent(
                trace_id=event.trace_id,
                payload={
                    "source_event": event,
                    "policy_decision": decision,
                    "policy_decision_dict": decision.as_dict(),
                },
            )
        )

    def _merge(self, decisions: list[PolicyDecision]) -> PolicyDecision:
        decision = decisions[0]
        for current in decisions[1:]:
            if current.decision == SafetyDecisionType.DENY:
                decision.decision = SafetyDecisionType.DENY
            elif current.decision == SafetyDecisionType.REQUIRE_CONFIRMATION and decision.decision != SafetyDecisionType.DENY:
                decision.decision = SafetyDecisionType.REQUIRE_CONFIRMATION
            if _RISK_ORDER[current.risk_level] > _RISK_ORDER[decision.risk_level]:
                decision.risk_level = current.risk_level
            decision.allowed_memory_ids = sorted(set(decision.allowed_memory_ids) | set(current.allowed_memory_ids))
            decision.blocked_memory_ids = sorted(set(decision.blocked_memory_ids) | set(current.blocked_memory_ids))
            decision.reasons.extend(current.reasons)
            decision.metadata.update(current.metadata)
        return decision
