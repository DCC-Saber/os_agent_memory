from __future__ import annotations

from typing import Any, Protocol

from memory.events import Event, EventBus, ForgetCommandParsedEvent, UserInputEvent
from memory.forgetter import DeletionMode, ExecutionMode, ForgetCommand, ForgetScope, MatchMode, MemoryForgetter


class LLMClient(Protocol):
    def parse_forget_instruction(self, instruction: str) -> dict[str, Any]:
        ...


class LLMForgetCommandParser:
    """Parses user forget instructions into ForgetCommand.

    If no LLM client is provided, this uses the existing rule parser in
    MemoryForgetter to preserve Phase 1 compatibility.
    """

    def __init__(self, event_bus: EventBus | None = None, llm_client: LLMClient | None = None) -> None:
        self.event_bus = event_bus
        self.llm_client = llm_client
        self.fallback_forgetter = MemoryForgetter()
        if event_bus is not None:
            event_bus.subscribe(UserInputEvent(payload={}, trace_id="bootstrap").event_type, self.handle_user_input)

    def parse_instruction(self, instruction: str) -> ForgetCommand:
        if self.llm_client is None:
            return self.fallback_forgetter.parse_forget_command(instruction)

        parsed = self.validate_structured_output(self.llm_client.parse_forget_instruction(instruction))
        return ForgetCommand(
            instruction=instruction,
            query=parsed.get("query", ""),
            scope=ForgetScope(parsed.get("scope", ForgetScope.GENERIC.value)),
            query_terms=list(parsed.get("query_terms", [])),
            memory_types=list(parsed.get("memory_types", [])),
            sensitive_only=bool(parsed.get("sensitive_only", False)),
            metadata={"parser": "llm", "parser_warnings": list(parsed.get("parser_warnings", []))},
            match_mode=MatchMode(parsed.get("match_mode", MatchMode.HYBRID.value)),
            deletion_mode=DeletionMode(parsed.get("deletion_mode", DeletionMode.SOFT.value)),
            execution_mode=ExecutionMode(parsed.get("execution_mode", ExecutionMode.EXECUTE.value)),
            requires_confirmation=bool(parsed.get("requires_confirmation", False)),
            confidence=float(parsed.get("confidence", 0.7)),
        )

    def validate_structured_output(self, output: dict[str, Any]) -> dict[str, Any]:
        output = dict(output or {})
        warnings: list[str] = []
        output.setdefault("scope", ForgetScope.GENERIC.value)
        output.setdefault("query_terms", [])
        output.setdefault("memory_types", [])
        output.setdefault("match_mode", MatchMode.HYBRID.value)
        output.setdefault("deletion_mode", DeletionMode.SOFT.value)
        output.setdefault("execution_mode", ExecutionMode.EXECUTE.value)
        output.setdefault("confidence", 0.7)
        if output["scope"] not in {item.value for item in ForgetScope}:
            output["scope"] = ForgetScope.GENERIC.value
            warnings.append("invalid_scope_fallback")
        if output["match_mode"] not in {item.value for item in MatchMode}:
            output["match_mode"] = MatchMode.HYBRID.value
            warnings.append("invalid_match_mode_fallback")
        if output["deletion_mode"] not in {item.value for item in DeletionMode}:
            output["deletion_mode"] = DeletionMode.SOFT.value
            warnings.append("invalid_deletion_mode_fallback")
        if output["execution_mode"] not in {item.value for item in ExecutionMode}:
            output["execution_mode"] = ExecutionMode.EXECUTE.value
            warnings.append("invalid_execution_mode_fallback")
        try:
            output["confidence"] = max(0.0, min(1.0, float(output["confidence"])))
        except (TypeError, ValueError):
            output["confidence"] = 0.0
            warnings.append("invalid_confidence_fallback")
        output["parser_warnings"] = warnings
        return output

    def handle_user_input(self, event: Event) -> None:
        instruction = str(event.payload["instruction"])
        command = self.parse_instruction(instruction)
        self._apply_event_overrides(command, event.payload)
        if self.event_bus is not None:
            self.event_bus.publish(
                ForgetCommandParsedEvent(
                    trace_id=event.trace_id,
                    payload={"instruction": instruction, "command": command},
                )
            )

    def _apply_event_overrides(self, command: ForgetCommand, payload: dict[str, Any]) -> None:
        if "confirmed" in payload:
            command.confirmed = bool(payload["confirmed"])
        if "execution_mode" in payload:
            command.execution_mode = self._coerce_execution_mode(payload["execution_mode"])
        if "confidence" in payload:
            command.confidence = self._coerce_confidence(payload["confidence"])
        if "metadata" in payload and isinstance(payload["metadata"], dict):
            command.metadata.update(payload["metadata"])
        if "actor" in payload:
            command.metadata["actor"] = payload["actor"]

    def _coerce_execution_mode(self, value: Any) -> ExecutionMode:
        if isinstance(value, ExecutionMode):
            return value
        return ExecutionMode(str(value))

    def _coerce_confidence(self, value: Any) -> float:
        try:
            return max(0.0, min(1.0, float(value)))
        except (TypeError, ValueError):
            return 0.0
