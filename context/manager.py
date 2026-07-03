import json
from datetime import datetime
from typing import Any
from prompts.system import get_system_prompt
from dataclasses import dataclass
from utils.text import count_tokens
from client.response import ToolCall, TokenUsage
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
    pruned_at: datetime | None = None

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
    # Keep this much recent tool output untouched; only prune older outputs, and
    # only when doing so reclaims at least PRUNE_MINIMUM_TOKENS.
    PRUNE_PROTECT_TOKENS = 40_000
    PRUNE_MINIMUM_TOKENS = 20_000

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
        self._latest_usage = TokenUsage()
        self.total_usage = TokenUsage()

    @property
    def message_count(self) -> int:
        return len(self._messages)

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

    # ── usage tracking ──────────────────────────────────────────────────────
    def set_latest_usage(self, usage: TokenUsage) -> None:
        self._latest_usage = usage

    def add_usage(self, usage: TokenUsage) -> None:
        self.total_usage += usage

    def needs_compression(self) -> bool:
        context_limit = self._config.model.context_window
        current_tokens = self._latest_usage.total_tokens
        return current_tokens > (context_limit * 0.8)

    # ── compaction ──────────────────────────────────────────────────────────
    def replace_with_summary(self, summary: str) -> None:
        """Collapse the whole history into a compacted-summary continuation."""
        self._messages = []

        continuation_content = f"""# Context Restoration (Previous Session Compacted)

The previous conversation was compacted due to context length limits. Below is a detailed summary of the work done so far.

**CRITICAL: Actions listed under "COMPLETED ACTIONS" are already done. DO NOT repeat them.**

---

{summary}

---

Resume work from where we left off. Focus ONLY on the remaining tasks."""

        self._messages.append(
            MessageItem(
                role="user",
                content=continuation_content,
                token_count=count_tokens(continuation_content, self._model),
            )
        )

        ack_content = """I've reviewed the context from the previous session. I understand:
- The original goal and what was requested
- Which actions are ALREADY COMPLETED (I will NOT repeat these)
- The current state of the project
- What still needs to be done

I'll continue with the REMAINING tasks only, starting from where we left off."""
        self._messages.append(
            MessageItem(
                role="assistant",
                content=ack_content,
                token_count=count_tokens(ack_content, self._model),
            )
        )

        continue_content = (
            "Continue with the REMAINING work only. Do NOT repeat any completed "
            "actions. Proceed with the next step as described in the context above."
        )
        self._messages.append(
            MessageItem(
                role="user",
                content=continue_content,
                token_count=count_tokens(continue_content, self._model),
            )
        )

    # ── pruning ─────────────────────────────────────────────────────────────
    def prune_tool_outputs(self) -> int:
        """Clear stale, large tool outputs while protecting the most recent ones.

        Walks messages newest-first, keeping the most recent
        ``PRUNE_PROTECT_TOKENS`` of tool output intact, and only prunes older
        outputs if the reclaimable amount exceeds ``PRUNE_MINIMUM_TOKENS``.
        """
        user_message_count = sum(1 for msg in self._messages if msg.role == "user")
        if user_message_count < 2:
            return 0

        total_tokens = 0
        pruned_tokens = 0
        to_prune: list[MessageItem] = []

        for msg in reversed(self._messages):
            if msg.role == "tool" and msg.tool_call_id:
                if msg.pruned_at:
                    break

                tokens = msg.token_count or count_tokens(
                    msg.content or "", self._model
                )
                total_tokens += tokens

                if total_tokens > self.PRUNE_PROTECT_TOKENS:
                    pruned_tokens += tokens
                    to_prune.append(msg)

        if pruned_tokens < self.PRUNE_MINIMUM_TOKENS:
            return 0

        for msg in to_prune:
            msg.content = "[Old tool result content cleared]"
            msg.token_count = count_tokens(msg.content, self._model)
            msg.pruned_at = datetime.now()

        return len(to_prune)

    def clear(self) -> None:
        self._messages = []

    # ── persistence ─────────────────────────────────────────────────────────
    def export_messages(self) -> list[dict[str, Any]]:
        """Serialize the conversation (without the system prompt) for snapshots."""
        return [item.to_dict() for item in self._messages]

    def import_messages(self, messages: list[dict[str, Any]]) -> None:
        """Rebuild the conversation from exported dicts (system prompt excluded)."""
        self._messages = []
        for m in messages:
            if m.get("role") == "system":
                continue
            content = m.get("content")
            self._messages.append(
                MessageItem(
                    role=m.get("role", "user"),
                    content=content,
                    tool_calls=m.get("tool_calls"),
                    tool_call_id=m.get("tool_call_id"),
                    name=m.get("name"),
                    token_count=count_tokens(content or "", self._model),
                )
            )
