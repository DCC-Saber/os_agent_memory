from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, DefaultDict
from uuid import uuid4


EventHandler = Callable[["Event"], None]


@dataclass
class Event:
    """Base event object for MemoryOS event-driven orchestration."""

    payload: dict[str, Any]
    trace_id: str
    event_type: str = field(init=False, default="event")
    event_id: str = field(default_factory=lambda: str(uuid4()))
    timestamp: datetime = field(default_factory=datetime.utcnow)

    def __post_init__(self) -> None:
        if not self.trace_id:
            raise ValueError("trace_id is required for every event")

    def as_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "event_type": self.event_type,
            "timestamp": self.timestamp.isoformat(),
            "trace_id": self.trace_id,
            "payload": self.payload,
        }


@dataclass
class UserInputEvent(Event):
    event_type: str = field(init=False, default="user.input")


@dataclass
class ForgetCommandParsedEvent(Event):
    event_type: str = field(init=False, default="forget.command.parsed")


@dataclass
class MemoryMatchRequestedEvent(Event):
    event_type: str = field(init=False, default="memory.match.requested")


@dataclass
class MemoryMatchedEvent(Event):
    event_type: str = field(init=False, default="memory.matched")


@dataclass
class PolicyEvaluationRequestedEvent(Event):
    event_type: str = field(init=False, default="policy.evaluation.requested")


@dataclass
class PolicyDecisionEvent(Event):
    event_type: str = field(init=False, default="policy.decision")


@dataclass
class ExecutionRequestedEvent(Event):
    event_type: str = field(init=False, default="execution.requested")


@dataclass
class ExecutionBlockedEvent(Event):
    event_type: str = field(init=False, default="execution.blocked")


@dataclass
class MemoryMutationRequestedEvent(Event):
    event_type: str = field(init=False, default="memory.mutation.requested")


@dataclass
class MemoryMutationAuthorizedEvent(Event):
    event_type: str = field(init=False, default="memory.mutation.authorized")


@dataclass
class MemoryMutationRejectedEvent(Event):
    event_type: str = field(init=False, default="memory.mutation.rejected")


@dataclass
class MemoryStateChangedEvent(Event):
    event_type: str = field(init=False, default="memory.state.changed")


@dataclass
class LifecycleScanRequestedEvent(Event):
    event_type: str = field(init=False, default="lifecycle.scan.requested")


@dataclass
class MemoryDecayRequestedEvent(Event):
    event_type: str = field(init=False, default="memory.decay.requested")


@dataclass
class MemoryArchiveRequestedEvent(Event):
    event_type: str = field(init=False, default="memory.archive.requested")


@dataclass
class MemoryConsolidationRequestedEvent(Event):
    event_type: str = field(init=False, default="memory.consolidation.requested")


@dataclass
class MemoryConsolidatedEvent(Event):
    event_type: str = field(init=False, default="memory.consolidated")


@dataclass
class ConsolidationCompletedEvent(Event):
    event_type: str = field(init=False, default="consolidation.completed")


@dataclass
class ConsolidationFailedEvent(Event):
    event_type: str = field(init=False, default="consolidation.failed")


class EventBus:
    """Synchronous in-process event bus.

    This keeps Phase 1+ simple while enforcing event-driven module boundaries.
    """

    def __init__(self) -> None:
        self._handlers: DefaultDict[str, list[EventHandler]] = defaultdict(list)
        self.published_events: list[Event] = []

    def subscribe(self, event_type: str, handler: EventHandler) -> None:
        self._handlers[event_type].append(handler)

    def publish(self, event: Event) -> None:
        self.published_events.append(event)
        for handler in list(self._handlers.get(event.event_type, [])):
            handler(event)
        for handler in list(self._handlers.get("*", [])):
            handler(event)
