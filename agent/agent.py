from __future__ import annotations
from agent.session import Session
from client.response import ToolCall, StreamEventType
from tools.base import ToolResult
from agent.events import AgentEvent, AgentEventType
from config.config import Config
from typing import AsyncGenerator, Any


class Agent:
    def __init__(self, config: Config):
        self.config = config
        self.session: Session | None = Session(config)
        self._pending_tool_calls: list[ToolCall] = []

    async def run(self, message: str):
        yield AgentEvent.agent_start(message)

        self.session.context_manager.add_user_message(message)
        self.session._total_usage = None
        self._pending_tool_calls = []

        final_response: str | None = None
        async for event in self._agentic_loop():
            yield event

            if event.type == AgentEventType.TEXT_COMPLETE:
                final_response = event.data.get("text_complete")

        yield AgentEvent.agent_end(final_response, usage=self.session._total_usage)

    async def _agentic_loop(self) -> AsyncGenerator[AgentEvent, None]:
        cwd = self.config.cwd
        iterations = 0

        while True:
            self.session.increment_count()
            iterations += 1
            if iterations > self.config.max_turns:
                yield AgentEvent.agent_error(
                    f"Maximum turns ({self.config.max_turns}) reached "
                    "without completing the request."
                )
                break

            response_text = ""
            tools_schemas = self.session.tool_registry.get_schemas()
            tool_calls: list[ToolCall] = []

            async for event in self.session.client.chat_completion(
                messages=self.session.context_manager.get_messages(),
                tools=tools_schemas if tools_schemas else None,
                stream=True,
            ):
                if event.type == StreamEventType.TEXT_DELTA:
                    if event.text_delta:
                        content = event.text_delta.content
                        response_text += content
                        yield AgentEvent.text_delta(content or "")
                elif event.type == StreamEventType.TOOL_CALL_START:
                    if event.tool_call_delta:
                        yield AgentEvent.tool_call_start(
                            call_id=event.tool_call_delta.call_id,
                            name=event.tool_call_delta.name or "",
                        )
                elif event.type == StreamEventType.TOOL_CALL_DELTA:
                    if event.tool_call_delta:
                        yield AgentEvent.tool_call_delta(
                            call_id=event.tool_call_delta.call_id,
                            arguments_delta=event.tool_call_delta.arguments_delta or "",
                        )
                elif event.type == StreamEventType.TOOL_CALL_COMPLETE:
                    if event.tool_call:
                        tool_calls.append(event.tool_call)
                        yield AgentEvent.tool_call_complete(event.tool_call)
                elif event.type == StreamEventType.MESSAGE_COMPLETE:
                    if event.usage:
                        self.session._total_usage = (
                            event.usage
                            if self.session._total_usage is None
                            else self.session._total_usage + event.usage
                        )
                elif event.type == StreamEventType.ERROR:
                    yield AgentEvent.agent_error(event.error or "Unknown error occured")

            self.session.context_manager.add_assistant_message(
                content=response_text or None,
                tool_calls=tool_calls or None,
            )
            self._pending_tool_calls = list(tool_calls)

            if response_text:
                yield AgentEvent.text_complete(response_text)

            if not tool_calls:
                break

            for tc in tool_calls:
                yield AgentEvent.tool_run_start(tc)
                try:
                    result = await self.session.tool_registry.invoke(
                        tc.name, tc.arguments or {}, cwd=cwd
                    )
                    content = (
                        result.output
                        if result.success
                        else (result.error or "Unknown tool error")
                    )
                except Exception as e:
                    error_msg = f"Tool execution failed: {str(e)}"
                    result = ToolResult.error_result(error=error_msg, output=error_msg)
                    content = error_msg

                self.session.context_manager.add_tool_message(
                    tool_call_id=tc.call_id,
                    name=tc.name,
                    content=content,
                )
                self._pending_tool_calls = [
                    t for t in self._pending_tool_calls if t.call_id != tc.call_id
                ]
                yield AgentEvent.tool_run_complete(tc, result)

    def reconcile_interrupt(self) -> None:
        """Make the conversation valid again after an interrupted run.

        If the model asked for tools that never ran (the user cancelled mid
        request), the assistant message has tool_calls with no matching tool
        results — which most APIs reject on the next turn. Fill those with a
        synthetic 'interrupted' result so the session can keep going.
        """
        if not self.session:
            return
        for tc in self._pending_tool_calls:
            self.session.context_manager.add_tool_message(
                tool_call_id=tc.call_id,
                name=tc.name,
                content="Tool call interrupted by the user before it completed.",
            )
        self._pending_tool_calls = []

    async def __aenter__(self) -> Agent:
        await self.session.initialize()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: Any | None,
    ) -> None:
        if self.session and self.session.client and self.session.mcp_manager:
            await self.session.client.close()
            await self.session.mcp_manager.shutdown()
            self.session = None
