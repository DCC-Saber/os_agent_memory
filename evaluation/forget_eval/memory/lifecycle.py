from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from math import exp
from typing import Any, Optional
from uuid import uuid4

from memory.events import (
    Event,
    EventBus,
    LifecycleScanRequestedEvent,
    MemoryArchiveRequestedEvent,
    MemoryConsolidationRequestedEvent,
    MemoryDecayRequestedEvent,
    ConsolidationCompletedEvent,
    ConsolidationFailedEvent,
)
from memory.consolidation import ConsolidationConfig, ConsolidationLock
from memory.storage import MemoryStore


def _parse_datetime(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None
    return None


@dataclass
class DecayScore:
    memory_id: str
    retention_score: float
    action: str
    reasons: list[str]


class DecayScorer:
    """Computes retention_score without mutating memory."""

    def __init__(self, half_life_days: float = 30.0) -> None:
        self.half_life_days = half_life_days

    def score_memory(self, memory: dict[str, Any], now: datetime | None = None) -> DecayScore:
        now = now or datetime.utcnow()
        memory_id = str(memory["memory_id"])
        if memory.get("user_pinned", False):
            return DecayScore(memory_id, 1.0, "keep", ["user_pinned"])

        ttl_expires_at = _parse_datetime(memory.get("ttl_expires_at"))
        if ttl_expires_at is not None and ttl_expires_at <= now:
            return DecayScore(memory_id, 0.0, "archive", ["ttl_expired"])

        created_at = _parse_datetime(memory.get("created_at")) or now
        last_accessed_at = _parse_datetime(memory.get("last_accessed_at")) or created_at
        age_days = max((now - created_at).days, 0)
        idle_days = max((now - last_accessed_at).days, 0)

        recency = exp(-idle_days / max(self.half_life_days, 1.0))
        age_penalty = exp(-age_days / max(self.half_life_days * 4, 1.0))
        importance = float(memory.get("importance", 0.5) or 0.5)
        confidence = float(memory.get("confidence", 1.0) or 1.0)
        access_count = int(memory.get("access_count", 0) or 0)
        access_score = min(access_count / 10.0, 1.0)

        retention_score = (
            importance * 0.35
            + confidence * 0.20
            + access_score * 0.20
            + recency * 0.20
            + age_penalty * 0.05
        )
        action = self.map_score_to_action(retention_score)
        return DecayScore(
            memory_id=memory_id,
            retention_score=round(retention_score, 4),
            action=action,
            reasons=[
                f"importance={importance:.2f}",
                f"confidence={confidence:.2f}",
                f"access_score={access_score:.2f}",
                f"recency={recency:.2f}",
            ],
        )

    def map_score_to_action(self, retention_score: float) -> str:
        if retention_score >= 0.7:
            return "keep"
        if retention_score >= 0.4:
            return "decay"
        return "archive"


class LifecycleScheduler:
    """Publishes lifecycle scan requests."""

    def __init__(
        self,
        event_bus: EventBus,
        config: ConsolidationConfig | None = None,
        consolidation_lock: ConsolidationLock | None = None,
    ) -> None:
        self.event_bus = event_bus
        self.config = config or ConsolidationConfig()
        self.consolidation_lock = consolidation_lock or ConsolidationLock()
        event_bus.subscribe(ConsolidationCompletedEvent(payload={}, trace_id="bootstrap").event_type, self.handle_consolidation_completed)
        event_bus.subscribe(ConsolidationFailedEvent(payload={}, trace_id="bootstrap").event_type, self.handle_consolidation_failed)

    def run_once(self, trace_id: str | None = None, force: bool = True) -> str:
        trace_id = trace_id or str(uuid4())
        self.event_bus.publish(LifecycleScanRequestedEvent(trace_id=trace_id, payload={"force": force}))
        return trace_id

    def run_scheduled(self, session_count: int, trace_id: str | None = None) -> str | None:
        now = datetime.utcnow()
        if session_count < self.config.min_sessions:
            return None
        if not self.consolidation_lock.can_scan(now, self.config):
            return None
        if not self.consolidation_lock.try_acquire(now):
            return None
        trace_id = trace_id or str(uuid4())
        self.event_bus.publish(
            LifecycleScanRequestedEvent(
                trace_id=trace_id,
                payload={"force": False, "session_count": session_count},
            )
        )
        return trace_id

    def handle_consolidation_completed(self, event: Event) -> None:
        self.consolidation_lock.complete(datetime.utcnow())

    def handle_consolidation_failed(self, event: Event) -> None:
        self.consolidation_lock.rollback()


class MemoryLifecycleManager:
    """Event-driven lifecycle manager.

    It emits action requests only; mutation is handled by policy/execution layers.
    """

    def __init__(self, event_bus: EventBus, memory_store: MemoryStore, decay_scorer: DecayScorer | None = None) -> None:
        self.event_bus = event_bus
        self.memory_store = memory_store
        self.decay_scorer = decay_scorer or DecayScorer()
        event_bus.subscribe(LifecycleScanRequestedEvent(payload={}, trace_id="bootstrap").event_type, self.handle_scan)

    def handle_scan(self, event: Event) -> None:
        scored = [self.decay_scorer.score_memory(memory) for memory in self.memory_store.list_active_memories()]
        low_score_ids = [score.memory_id for score in scored if score.action == "archive"]
        if len(low_score_ids) >= 2:
            self.event_bus.publish(
                MemoryConsolidationRequestedEvent(
                    trace_id=event.trace_id,
                    payload={
                        "memory_ids": low_score_ids,
                        "reason": "multiple_low_retention_memories",
                    },
                )
            )
            return

        for score in scored:
            payload = {
                "memory_id": score.memory_id,
                "retention_score": score.retention_score,
                "reasons": score.reasons,
            }
            if score.action == "decay":
                self.event_bus.publish(MemoryDecayRequestedEvent(trace_id=event.trace_id, payload=payload))
            elif score.action == "archive":
                self.event_bus.publish(MemoryArchiveRequestedEvent(trace_id=event.trace_id, payload=payload))
