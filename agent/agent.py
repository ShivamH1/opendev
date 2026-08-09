from __future__ import annotations
from agent.session import Session
from client.response import ToolCall, StreamEventType
from tools.base import ToolResult, ToolKind
from agent.events import AgentEvent, AgentEventType
from config.config import Config
from prompts.system import create_loop_breaker_prompt
from safety.approval import ConfirmationCallback
from typing import AsyncGenerator, Any
import asyncio


class Agent:
    _READ_BATCH_CONCURRENCY = 4

    def __init__(
        self,
        config: Config,
        confirmation_callback: ConfirmationCallback | None = None,
    ):
        self.config = config
        self.session: Session | None = Session(config)
        self.session.approval_manager.confirmation_callback = confirmation_callback
        self._pending_tool_calls: list[ToolCall] = []
        self._read_batch_semaphore = asyncio.Semaphore(self._READ_BATCH_CONCURRENCY)

    async def run(self, message: str):
        await self.session.hook_system.trigger_before_agent(message)
        yield AgentEvent.agent_start(message)

        self.session.context_manager.add_user_message(message)
        self.session._total_usage = None
        self._pending_tool_calls = []

        final_response: str | None = None
        try:
            async for event in self._agentic_loop():
                yield event

                if event.type == AgentEventType.TEXT_COMPLETE:
                    final_response = event.data.get("text_complete")
        except Exception as e:
            await self.session.hook_system.trigger_on_error(e)
            raise

        await self.session.hook_system.trigger_after_agent(message, final_response)
        yield AgentEvent.agent_end(final_response, usage=self.session._total_usage)

    def _group_tool_calls(self, tool_calls: list[ToolCall]) -> list[list[ToolCall]]:
        """Partition a turn's calls into groups: a maximal contiguous run of
        ToolKind.READ calls becomes one group; every other call (or an unknown
        tool name) is always its own single-call group."""
        groups: list[list[ToolCall]] = []
        read_run: list[ToolCall] = []
        for tc in tool_calls:
            tool = self.session.tool_registry.get(tc.name)
            is_read = (
                tool is not None
                and tool.kind == ToolKind.READ
                and not tool.is_mutating(tc.arguments or {})
            )
            if is_read:
                read_run.append(tc)
                continue
            if read_run:
                groups.append(read_run)
                read_run = []
            groups.append([tc])
        if read_run:
            groups.append(read_run)
        return groups

    async def _invoke_tool_call(self, tc: ToolCall, cwd) -> ToolResult:
        try:
            return await self.session.tool_registry.invoke(
                tc.name,
                tc.arguments or {},
                cwd=cwd,
                approval_manager=self.session.approval_manager,
                hook_system=self.session.hook_system,
            )
        except Exception as e:
            error_msg = f"Tool execution failed: {str(e)}"
            return ToolResult.error_result(error=error_msg, output=error_msg)

    def _invoke_tool_call_in_thread(self, tc: ToolCall, cwd) -> ToolResult:
        """Runs the full invoke chain (hooks + tool.execute) on a fresh,
        thread-local event loop, so a blocking READ tool's file I/O doesn't
        stall the main loop. Safe because HookSystem holds no shared asyncio
        primitives and the batch semaphore is acquired/released on the main
        loop, never inside this thread."""
        return asyncio.run(self._invoke_tool_call(tc, cwd))

    async def _invoke_read_bounded(self, tc: ToolCall, cwd) -> ToolResult:
        async with self._read_batch_semaphore:
            return await asyncio.to_thread(self._invoke_tool_call_in_thread, tc, cwd)

    def _finalize_tool_result(self, tc: ToolCall, result: ToolResult) -> AgentEvent:
        content = (
            result.output
            if result.success
            else (result.error or "Unknown tool error")
        )
        self.session.context_manager.add_tool_message(
            tool_call_id=tc.call_id,
            name=tc.name,
            content=content,
        )
        self._pending_tool_calls = [
            t for t in self._pending_tool_calls if t.call_id != tc.call_id
        ]
        return AgentEvent.tool_run_complete(tc, result)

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

            # Compact the history before it overflows the context window.
            if self.session.context_manager.needs_compression():
                yield AgentEvent.compacting("context approaching limit")
                summary, usage = await self.session.chat_compactor.compress(
                    self.session.context_manager
                )
                if summary:
                    self.session.context_manager.replace_with_summary(summary)
                    if usage:
                        self.session.context_manager.set_latest_usage(usage)
                        self.session.context_manager.add_usage(usage)
                    yield AgentEvent.compacted(
                        "context compacted · summarized prior work to free space",
                        summary,
                    )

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
                        # Mirror usage into the context manager so it can decide
                        # when the window is nearly full and needs compaction.
                        self.session.context_manager.set_latest_usage(event.usage)
                        self.session.context_manager.add_usage(event.usage)
                elif event.type == StreamEventType.ERROR:
                    yield AgentEvent.agent_error(event.error or "Unknown error occured")

            self.session.context_manager.add_assistant_message(
                content=response_text or None,
                tool_calls=tool_calls or None,
            )
            self._pending_tool_calls = list(tool_calls)

            if response_text:
                yield AgentEvent.text_complete(response_text)
                self.session.loop_detector.record_action(
                    "response", text=response_text
                )

            if not tool_calls:
                self.session.context_manager.prune_tool_outputs()
                break

            for group in self._group_tool_calls(tool_calls):
                for tc in group:
                    yield AgentEvent.tool_run_start(tc)
                    self.session.loop_detector.record_action(
                        "tool_call", tool_name=tc.name, args=tc.arguments or {}
                    )

                if len(group) > 1:
                    group_results = await asyncio.gather(
                        *(self._invoke_read_bounded(tc, cwd) for tc in group)
                    )
                else:
                    group_results = [await self._invoke_tool_call(group[0], cwd)]

                for tc, result in zip(group, group_results):
                    yield self._finalize_tool_result(tc, result)

            # If the model is stuck repeating actions, nudge it to change course.
            loop_reason = self.session.loop_detector.check_for_loop()
            if loop_reason:
                self.session.context_manager.add_user_message(
                    create_loop_breaker_prompt(loop_reason)
                )
                yield AgentEvent.loop_detected(loop_reason)

            # Reclaim space from stale tool outputs after each tool-using turn.
            self.session.context_manager.prune_tool_outputs()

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
