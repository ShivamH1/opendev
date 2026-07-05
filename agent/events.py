from __future__ import annotations
from client.response import TokenUsage, ToolCall
from tools.base import ToolResult
from typing import Any
from dataclasses import dataclass, field
from enum import Enum


class AgentEventType(str, Enum):
    AGENT_START = "agent_start"
    AGENT_END = "agent_end"
    AGENT_ERROR = "agent_error"

    TEXT_DELTA = "text_delta"
    TEXT_COMPLETE = "text_complete"

    TOOL_CALL_START = "tool_call_start"
    TOOL_CALL_DELTA = "tool_call_delta"
    TOOL_CALL_COMPLETE = "tool_call_complete"
    TOOL_RUN_START = "tool_run_start"
    TOOL_RUN_COMPLETE = "tool_run_complete"

    COMPACTING = "compacting"
    COMPACTED = "compacted"
    LOOP_DETECTED = "loop_detected"


@dataclass
class AgentEvent:
    type: AgentEventType
    data: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def agent_start(cls, message: str) -> AgentEvent:
        return cls(
            type=AgentEventType.AGENT_START,
            data={"message": message},
        )

    @classmethod
    def agent_end(
        cls, response: str | None = None, usage: TokenUsage | None = None
    ) -> AgentEvent:
        return cls(
            type=AgentEventType.AGENT_END,
            data={"response": response, "usage": usage.__dict__ if usage else None},
        )

    @classmethod
    def agent_error(
        cls, error: str, details: dict[str, Any] | None = None
    ) -> AgentEvent:
        return cls(
            type=AgentEventType.AGENT_ERROR,
            data={"error": error, "details": details or {}},
        )

    @classmethod
    def text_delta(cls, content: str) -> AgentEvent:
        return cls(
            type=AgentEventType.TEXT_DELTA,
            data={"content": content},
        )

    @classmethod
    def text_complete(cls, text_complete: str) -> AgentEvent:
        return cls(
            type=AgentEventType.TEXT_COMPLETE,
            data={"text_complete": text_complete},
        )

    @classmethod
    def tool_call_start(cls, call_id: str, name: str) -> AgentEvent:
        return cls(
            type=AgentEventType.TOOL_CALL_START,
            data={"call_id": call_id, "name": name},
        )

    @classmethod
    def tool_call_delta(cls, call_id: str, arguments_delta: str) -> AgentEvent:
        return cls(
            type=AgentEventType.TOOL_CALL_DELTA,
            data={"call_id": call_id, "arguments_delta": arguments_delta},
        )

    @classmethod
    def tool_call_complete(cls, tool_call: ToolCall) -> AgentEvent:
        return cls(
            type=AgentEventType.TOOL_CALL_COMPLETE,
            data={"tool_call": tool_call},
        )

    @classmethod
    def tool_run_start(cls, tool_call: ToolCall) -> AgentEvent:
        return cls(
            type=AgentEventType.TOOL_RUN_START,
            data={"tool_call": tool_call},
        )

    @classmethod
    def tool_run_complete(cls, tool_call: ToolCall, result: ToolResult) -> AgentEvent:
        return cls(
            type=AgentEventType.TOOL_RUN_COMPLETE,
            data={"tool_call": tool_call, "result": result},
        )

    @classmethod
    def compacting(cls, note: str) -> AgentEvent:
        return cls(type=AgentEventType.COMPACTING, data={"note": note})

    @classmethod
    def compacted(cls, note: str, summary: str | None = None) -> AgentEvent:
        return cls(
            type=AgentEventType.COMPACTED, data={"note": note, "summary": summary}
        )

    @classmethod
    def loop_detected(cls, reason: str) -> AgentEvent:
        return cls(type=AgentEventType.LOOP_DETECTED, data={"reason": reason})
