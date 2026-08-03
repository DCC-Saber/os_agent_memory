from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any

from memory.events import (
    Event,
    EventBus,
    ExecutionBlockedEvent,
    MemoryMutationAuthorizedEvent,
    MemoryMutationRejectedEvent,
    MemoryMutationRequestedEvent,
    MemoryStateChangedEvent,
    PolicyDecisionEvent,
)
from memory.forgetter import ExecutionMode, SafetyDecisionType
from memory.policy import PolicyDecision
from memory.storage import MemoryStore


class MemoryState(str, Enum):
    ACTIVE = "active"
    DELETED = "deleted"
    ARCHIVED = "archived"
    SUPERSEDED = "superseded"


@dataclass
class StateTransition:
    memory_id: str
    from_state: MemoryState
    to_state: MemoryState


class MemoryStateMachine:
    """Validates canonical MemoryRecord state transitions."""

    VALID_TRANSITIONS = {
        MemoryState.ACTIVE: {MemoryState.ACTIVE, MemoryState.DELETED, MemoryState.ARCHIVED, MemoryState.SUPERSEDED},
        MemoryState.ARCHIVED: {MemoryState.ARCHIVED, MemoryState.DELETED, MemoryState.SUPERSEDED},
        MemoryState.SUPERSEDED: {MemoryState.SUPERSEDED, MemoryState.DELETED, MemoryState.ARCHIVED},
        MemoryState.DELETED: {MemoryState.DELETED},
    }

    def current_state(self, memory: dict[str, Any]) -> MemoryState:
        if memory.get("deleted", False):
            return MemoryState.DELETED
        if memory.get("archived", False):
            return MemoryState.ARCHIVED
        return MemoryState(str(memory.get("state", MemoryState.ACTIVE.value)))

    def can_transition(self, current: MemoryState, target: MemoryState) -> bool:
        return target in self.VALID_TRANSITIONS[current]

    def build_patch(self, target: MemoryState, extra_patch: dict[str, Any] | None = None) -> dict[str, Any]:
        now = datetime.utcnow()
        patch: dict[str, Any] = {"state": target.value, "updated_at": now}
        if target == MemoryState.DELETED:
            patch.update({"deleted": True, "deleted_at": now, "archived": False})
        elif target == MemoryState.ARCHIVED:
            patch.update({"archived": True, "archived_at": now, "deleted": False})
        elif target == MemoryState.SUPERSEDED:
            patch.update({"superseded_at": now, "deleted": False, "archived": False})
        elif target == MemoryState.ACTIVE:
            patch.update({"deleted": False, "archived": False})
        if extra_patch:
            patch.update(extra_patch)
        return patch


class ExecutionController:
    """Consumes policy decisions and emits mutation requests or blocked events."""

    def __init__(self, event_bus: EventBus) -> None:
        self.event_bus = event_bus
        event_bus.subscribe(PolicyDecisionEvent(payload={}, trace_id="bootstrap").event_type, self.handle_policy_decision)

    def handle_policy_decision(self, event: Event) -> None:
        decision: PolicyDecision = event.payload["policy_decision"]
        source_event: Event = event.payload["source_event"]
        command = self._command_from_source(source_event)
        execution_mode = getattr(command, "execution_mode", ExecutionMode.EXECUTE) if command is not None else ExecutionMode.EXECUTE
        confirmed = bool(getattr(command, "confirmed", False)) if command is not None else True

        if execution_mode in {ExecutionMode.PREVIEW, ExecutionMode.SIMULATE}:
            self._publish_blocked(event, decision, execution_mode.value)
            return
        if decision.decision == SafetyDecisionType.DENY:
            self._publish_blocked(event, decision, str(decision.metadata.get("status", "denied")))
            return
        if decision.decision == SafetyDecisionType.REQUIRE_CONFIRMATION and not confirmed:
            self._publish_blocked(event, decision, "requires_confirmation")
            return

        self.event_bus.publish(
            MemoryMutationRequestedEvent(
                trace_id=event.trace_id,
                payload={
                    "policy_decision": decision,
                    "source_event": source_event,
                    "memory_ids": decision.allowed_memory_ids,
                    "action_type": decision.action_type,
                    "target_state": decision.target_state,
                    "patch": decision.metadata.get("patch", {}),
                },
            )
        )

    def _publish_blocked(self, event: Event, decision: PolicyDecision, status: str) -> None:
        self.event_bus.publish(
            ExecutionBlockedEvent(
                trace_id=event.trace_id,
                payload={
                    "status": status,
                    "policy_decision": decision,
                    "policy_decision_dict": decision.as_dict(),
                    "source_event": event.payload.get("source_event"),
                },
            )
        )

    def _command_from_source(self, source_event: Event) -> Any:
        if "command" in source_event.payload:
            return source_event.payload["command"]
        return None


class DeletionAuthority:
    """Single authorization entry point for state-changing memory mutations."""

    def __init__(self, event_bus: EventBus) -> None:
        self.event_bus = event_bus
        event_bus.subscribe(MemoryMutationRequestedEvent(payload={}, trace_id="bootstrap").event_type, self.handle_request)

    def handle_request(self, event: Event) -> None:
        memory_ids = [str(memory_id) for memory_id in event.payload.get("memory_ids", [])]
        if not memory_ids:
            self.event_bus.publish(
                MemoryMutationRejectedEvent(
                    trace_id=event.trace_id,
                    payload={"reason": "empty_memory_ids", "source_event": event},
                )
            )
            return
        self.event_bus.publish(
            MemoryMutationAuthorizedEvent(
                trace_id=event.trace_id,
                payload={
                    "memory_ids": memory_ids,
                    "action_type": event.payload.get("action_type"),
                    "target_state": event.payload.get("target_state"),
                    "patch": event.payload.get("patch", {}),
                    "source_event": event,
                },
            )
        )


class MemoryMutationService:
    """The only service that writes MemoryStore state."""

    def __init__(self, event_bus: EventBus, memory_store: MemoryStore, state_machine: MemoryStateMachine | None = None) -> None:
        self.event_bus = event_bus
        self.memory_store = memory_store
        self.state_machine = state_machine or MemoryStateMachine()
        event_bus.subscribe(MemoryMutationAuthorizedEvent(payload={}, trace_id="bootstrap").event_type, self.handle_authorized)

    def handle_authorized(self, event: Event) -> None:
        target_state = MemoryState(str(event.payload["target_state"]))
        extra_patch = dict(event.payload.get("patch", {}) or {})
        changed: list[str] = []
        rejected: list[dict[str, str]] = []
        transitions: list[dict[str, str]] = []

        for memory_id in event.payload.get("memory_ids", []):
            memory = self.memory_store.get_memory(str(memory_id))
            if memory is None:
                rejected.append({"memory_id": str(memory_id), "reason": "memory_not_found"})
                continue
            current_state = self.state_machine.current_state(memory)
            if not self.state_machine.can_transition(current_state, target_state):
                rejected.append(
                    {
                        "memory_id": str(memory_id),
                        "reason": f"invalid_transition:{current_state.value}->{target_state.value}",
                    }
                )
                continue
            patch = self.state_machine.build_patch(target_state, extra_patch)
            self.memory_store.update_memory(str(memory_id), patch)
            changed.append(str(memory_id))
            transitions.append(
                {
                    "memory_id": str(memory_id),
                    "from_state": current_state.value,
                    "to_state": target_state.value,
                }
            )

        if changed:
            self.event_bus.publish(
                MemoryStateChangedEvent(
                    trace_id=event.trace_id,
                    payload={
                        "changed_memory_ids": changed,
                        "target_state": target_state.value,
                        "transitions": transitions,
                        "source_event": event,
                    },
                )
            )
        for rejected_item in rejected:
            self.event_bus.publish(
                MemoryMutationRejectedEvent(
                    trace_id=event.trace_id,
                    payload={**rejected_item, "source_event": event},
                )
            )
