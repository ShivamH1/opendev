import json
from typing import Any
from prompts.system import get_system_prompt
from dataclasses import dataclass
from utils.text import count_tokens
from client.response import ToolCall
from config.config import Config
from tools.base import Tool


@dataclass
class MessageItem:
    role: str
    content: str | None = None
    tool_calls: list[dict[str, Any]] | None = None
    tool_call_id: str | None = None
    name: str | None = None
    token_count: int | None = None

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {"role": self.role}

        if self.content is not None:
            result["content"] = self.content
        elif self.role == "assistant" and self.tool_calls is not None:
            result["content"] = None

        if self.tool_calls is not None:
            result["tool_calls"] = self.tool_calls

        if self.tool_call_id is not None:
            result["tool_call_id"] = self.tool_call_id

        if self.name is not None and self.role != "tool":
            result["name"] = self.name

        return result


class ContextManager:
    def __init__(
        self,
        config: Config,
        user_memory: str | None = None,
        tools: list[Tool] | None = None,
    ) -> None:
        self._config = config
        self._system_prompt = get_system_prompt(
            config, user_memory=user_memory, tools=tools
        )
        self._model = config.model_name
        self._messages: list[MessageItem] = []

    def add_user_message(self, content: str) -> None:
        item = MessageItem(
            role="user", content=content, token_count=count_tokens(content, self._model)
        )
        self._messages.append(item)

    def add_assistant_message(
        self, content: str | None, tool_calls: list[ToolCall] | None = None
    ) -> None:
        formatted_tool_calls = None
        if tool_calls:
            formatted_tool_calls = [
                {
                    "id": tc.call_id,
                    "type": "function",
                    "function": {
                        "name": tc.name,
                        "arguments": (
                            json.dumps(tc.arguments)
                            if isinstance(tc.arguments, dict)
                            else (tc.arguments or "{}")
                        ),
                    },
                }
                for tc in tool_calls
            ]

        count_text = content or ""
        if formatted_tool_calls:
            count_text += json.dumps(formatted_tool_calls)

        item = MessageItem(
            role="assistant",
            content=content,
            tool_calls=formatted_tool_calls,
            token_count=count_tokens(count_text, self._model),
        )
        self._messages.append(item)

    def add_tool_message(self, tool_call_id: str, name: str, content: str) -> None:
        item = MessageItem(
            role="tool",
            tool_call_id=tool_call_id,
            name=name,
            content=content,
            token_count=count_tokens(content, self._model),
        )
        self._messages.append(item)

    def get_messages(self) -> list[dict[str, Any]]:
        messages = []

        if self._system_prompt:
            messages.append({"role": "system", "content": self._system_prompt})

        for item in self._messages:
            messages.append(item.to_dict())

        return messages
