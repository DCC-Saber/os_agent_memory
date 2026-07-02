from __future__ import annotations

from uuid import uuid4

from memory.aggregator import ResultAggregator
from memory.events import EventBus, UserInputEvent
from memory.forgetter import ExecutionMode, ForgetPreview, ForgetResult


class MemoryForgetterAPI:
    """Synchronous facade over the event-driven forget flow."""

    def __init__(self, event_bus: EventBus, result_aggregator: ResultAggregator) -> None:
        self.event_bus = event_bus
        self.result_aggregator = result_aggregator

    def execute_forget(self, instruction: str, **kwargs) -> ForgetResult:
        trace_id = str(kwargs.pop("trace_id", "") or uuid4())
        self.event_bus.publish(
            UserInputEvent(
                trace_id=trace_id,
                payload={"instruction": instruction, **kwargs},
            )
        )
        return self.result_aggregator.get_result(trace_id)

    def preview_forget(self, instruction: str) -> ForgetPreview:
        result = self.execute_forget(instruction, execution_mode=ExecutionMode.PREVIEW)
        if result.preview is None:
            raise RuntimeError("preview result was not produced")
        return result.preview

