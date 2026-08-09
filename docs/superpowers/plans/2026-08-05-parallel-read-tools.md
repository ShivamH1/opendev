# Parallel READ-tool execution Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** When a model turn requests a contiguous run of `ToolKind.READ` tool calls (e.g. `grep` + several `read_file`s), execute that run concurrently instead of one at a time, so wall-clock cost approaches the slowest call instead of their sum.

**Architecture:** `agent/agent.py`'s tool-dispatch loop partitions a turn's `tool_calls` into groups — a maximal contiguous run of `ToolKind.READ` calls becomes one group dispatched via `asyncio.gather` (bounded by a per-`Agent` `asyncio.Semaphore(4)`); every other call (write/shell/network/memory/mcp, or unknown) stays its own single-call group, dispatched exactly as today. Results are appended to context and events emitted in original call order regardless of completion order.

**Tech Stack:** Python `asyncio` (stdlib only — no new dependency).

## Global Constraints

- No changes to the `Tool` ABC, `tools/registry.py`, `tools/base.py`, `config/config.py`, or any `tools/builtin/*` tool. Only `agent/agent.py` changes production code.
- Concurrency bound is a hardcoded `4` (`asyncio.Semaphore(4)`), not configurable.
- Only `ToolKind.READ` calls batch, and only when contiguous with each other in the turn's `tool_calls` list. A write/shell/network/memory/mcp call, or an unknown tool name, always breaks the run and always executes alone.
- Tool-result messages and `tool_run_complete` events must be produced in the original `tool_calls` order, never completion order.
- Follow this repo's existing test convention exactly: a flat script with a `results = []` / `check(label, cond)` helper and `sys.exit(1 if failed else 0)` (see `test/test_registry.py`, `test/test_phase1.py`) — not pytest classes or fixtures.

---

### Task 1: Parallel dispatch in the agent loop

**Files:**
- Modify: `agent/agent.py:1-21` (imports, `__init__`), `agent/agent.py:135-168` (dispatch loop)
- Create: `test/test_parallel_reads.py`
- Modify: `test/run_all.py:20-21` (register the new suite)

**Interfaces:**
- Consumes: `tools.base.ToolKind`, `tools.base.ToolResult`, `tools.registry.ToolRegistry.get(name) -> Tool | None`, `client.response.ToolCall(call_id, name, arguments)`, `agent.events.AgentEvent.tool_run_start(tc)` / `.tool_run_complete(tc, result)`, `session.context_manager.add_tool_message(tool_call_id, name, content)`, `session.loop_detector.record_action(...)`, `session.tool_registry.invoke(name, args, cwd, approval_manager, hook_system)` — all pre-existing, unchanged signatures.
- Produces: `Agent._group_tool_calls(tool_calls: list[ToolCall]) -> list[list[ToolCall]]`, `Agent._invoke_tool_call(tc, cwd) -> ToolResult`, `Agent._invoke_read_bounded(tc, cwd) -> ToolResult`, `Agent._finalize_tool_result(tc, result) -> AgentEvent` — all private helpers used only within `agent.py`; no other task depends on them.

- [ ] **Step 1: Write the failing test file**

Create `test/test_parallel_reads.py`:

```python
"""Parallel READ-tool execution in the agent dispatch loop."""
import os, sys, asyncio, time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
os.chdir(REPO)

from config.config import Config
from safety.approval import ApprovalPolicy
from client.response import ToolCall, StreamEvent, StreamEventType, TextDelta, TokenUsage
from tools.base import Tool, ToolKind, ToolResult, ToolInvocation
from pydantic import BaseModel
from agent.agent import Agent

results = []
def check(label, cond):
    results.append((label, bool(cond)))
    print(("PASS" if cond else "FAIL"), "-", label)


class _P(BaseModel):
    delay: float = 0.0


class SpyReadTool(Tool):
    name = "spy_read"
    description = "spy read tool with an artificial delay"
    kind = ToolKind.READ
    schema = _P

    def __init__(self, config, log):
        super().__init__(config)
        self._log = log

    async def execute(self, invocation: ToolInvocation) -> ToolResult:
        delay = invocation.params.get("delay", 0.0)
        await asyncio.sleep(delay)
        self._log.append(("start_or_end", self.name, delay))
        return ToolResult.success_result(f"read-ok:{delay}")


class FailingReadTool(Tool):
    name = "spy_read_fail"
    description = "spy read tool that always raises"
    kind = ToolKind.READ
    schema = _P

    async def execute(self, invocation: ToolInvocation) -> ToolResult:
        raise RuntimeError("boom")


class SpyWriteTool(Tool):
    name = "spy_write"
    description = "spy write tool, runs sequentially"
    kind = ToolKind.WRITE
    schema = _P

    def __init__(self, config, log):
        super().__init__(config)
        self._log = log

    async def execute(self, invocation: ToolInvocation) -> ToolResult:
        self._log.append(("write", self.name, 0.0))
        return ToolResult.success_result("write-ok")


class FakeClient:
    """Yields one scripted turn per call: a list of ToolCalls, or None to end."""

    def __init__(self, turns):
        self._turns = list(turns)

    async def chat_completion(self, messages, tools=None, stream=True):
        turn = self._turns.pop(0)
        if turn is None:
            yield StreamEvent(
                type=StreamEventType.MESSAGE_COMPLETE,
                text_delta=TextDelta(content="done"),
                finish_reason="stop",
                usage=TokenUsage(total_tokens=1),
            )
            return
        for tc in turn:
            yield StreamEvent(type=StreamEventType.TOOL_CALL_COMPLETE, tool_call=tc)
        yield StreamEvent(
            type=StreamEventType.MESSAGE_COMPLETE,
            finish_reason="tool_calls",
            usage=TokenUsage(total_tokens=1),
        )


async def run_agent(turns, register):
    cfg = Config(approval_policy=ApprovalPolicy.YOLO)
    agent = Agent(cfg)
    register(agent.session.tool_registry, cfg)
    agent.session.client = FakeClient(turns)
    events = []
    async with agent:
        async for event in agent.run("go"):
            events.append(event)
    return agent, events


# ---- wall-clock reduction: 4 reads at 0.2s each run concurrently ----
async def test_wallclock():
    log = []
    calls = [
        ToolCall(call_id=f"c{i}", name="spy_read", arguments={"delay": 0.2})
        for i in range(4)
    ]
    start = time.monotonic()
    agent, events = await run_agent(
        turns=[calls, None],
        register=lambda reg, cfg: reg.register_tool(SpyReadTool(cfg, log)),
    )
    elapsed = time.monotonic() - start
    check("wallclock: 4x0.2s reads run under 0.5s (parallel, not 0.8s summed)", elapsed < 0.5)
    return agent, events


# ---- order preservation despite randomized completion ----
async def test_order():
    log = []
    calls = [
        ToolCall(call_id="c0", name="spy_read", arguments={"delay": 0.15}),
        ToolCall(call_id="c1", name="spy_read", arguments={"delay": 0.01}),
        ToolCall(call_id="c2", name="spy_read", arguments={"delay": 0.1}),
    ]
    agent, events = await run_agent(
        turns=[calls, None],
        register=lambda reg, cfg: reg.register_tool(SpyReadTool(cfg, log)),
    )
    complete_ids = [
        e.data["tool_call"].call_id
        for e in events
        if e.type.value == "tool_run_complete"
    ]
    check("order: tool_run_complete emitted in original call order", complete_ids == ["c0", "c1", "c2"])
    msgs = [m for m in agent.session.context_manager.get_messages() if m.get("role") == "tool"]
    check(
        "order: tool result messages appended in original call order",
        [m["tool_call_id"] for m in msgs] == ["c0", "c1", "c2"],
    )


# ---- error isolation: one failing read doesn't affect its siblings ----
async def test_error_isolation():
    log = []
    calls = [
        ToolCall(call_id="c0", name="spy_read", arguments={"delay": 0.0}),
        ToolCall(call_id="c1", name="spy_read_fail", arguments={}),
        ToolCall(call_id="c2", name="spy_read", arguments={"delay": 0.0}),
    ]

    def register(reg, cfg):
        reg.register_tool(SpyReadTool(cfg, log))
        reg.register_tool(FailingReadTool(cfg))

    agent, events = await run_agent(turns=[calls, None], register=register)
    results_by_id = {
        e.data["tool_call"].call_id: e.data["result"]
        for e in events
        if e.type.value == "tool_run_complete"
    }
    check("error isolation: c0 succeeds", results_by_id["c0"].success is True)
    check("error isolation: c1 fails without killing the batch", results_by_id["c1"].success is False)
    check("error isolation: c2 (after the failure) still succeeds", results_by_id["c2"].success is True)


# ---- mixed turn: read, read, write, read -> write waits for leading reads,
#      trailing read waits for the write ----
async def test_mixed_turn():
    log = []
    calls = [
        ToolCall(call_id="c0", name="spy_read", arguments={"delay": 0.0}),
        ToolCall(call_id="c1", name="spy_read", arguments={"delay": 0.0}),
        ToolCall(call_id="c2", name="spy_write", arguments={}),
        ToolCall(call_id="c3", name="spy_read", arguments={"delay": 0.0}),
    ]

    def register(reg, cfg):
        reg.register_tool(SpyReadTool(cfg, log))
        reg.register_tool(SpyWriteTool(cfg, log))

    agent, events = await run_agent(turns=[calls, None], register=register)
    complete_ids = [
        e.data["tool_call"].call_id
        for e in events
        if e.type.value == "tool_run_complete"
    ]
    check("mixed turn: all four calls complete in original order", complete_ids == ["c0", "c1", "c2", "c3"])
    write_index = next(i for i, (kind, name, _) in enumerate(log) if kind == "write")
    check("mixed turn: write recorded after the two leading reads", write_index == 2)


# ---- regression: a single-call turn behaves exactly as before ----
async def test_single_call_regression():
    log = []
    calls = [ToolCall(call_id="c0", name="spy_read", arguments={"delay": 0.0})]
    agent, events = await run_agent(
        turns=[calls, None],
        register=lambda reg, cfg: reg.register_tool(SpyReadTool(cfg, log)),
    )
    types = [e.type.value for e in events]
    check("regression: single-call turn still emits start then complete", "tool_run_start" in types and "tool_run_complete" in types)
    check("regression: single-call turn ends the loop after the second (text) turn", "agent_end" in types)


async def main():
    await test_wallclock()
    await test_order()
    await test_error_isolation()
    await test_mixed_turn()
    await test_single_call_regression()

    print("\n=== SUMMARY ===")
    failed = [l for l, ok in results if not ok]
    print(f"{len(results) - len(failed)}/{len(results)} passed")
    if failed:
        print("FAILED:", failed)
    return 1 if failed else 0


sys.exit(asyncio.run(main()))
```

- [ ] **Step 2: Run the test file to verify it fails**

Run: `python test/test_parallel_reads.py`
Expected: the `wallclock` check FAILs (today's fully sequential loop takes ~0.8s for four 0.2s reads, not under 0.5s). Other checks may already pass by coincidence since today's loop is sequential and therefore already order-preserving — that is fine, the suite's overall exit code is 1 either way.

- [ ] **Step 3: Add the parallel-safe imports and the batch semaphore**

In `agent/agent.py`, update the top imports (currently lines 1-9) and `__init__` (currently lines 12-21):

```python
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
    def __init__(
        self,
        config: Config,
        confirmation_callback: ConfirmationCallback | None = None,
    ):
        self.config = config
        self.session: Session | None = Session(config)
        self.session.approval_manager.confirmation_callback = confirmation_callback
        self._pending_tool_calls: list[ToolCall] = []
        self._read_batch_semaphore = asyncio.Semaphore(4)
```

(Only two changes: `ToolKind` added to the `tools.base` import, `import asyncio` added, and the new `self._read_batch_semaphore` line.)

- [ ] **Step 4: Add the grouping and dispatch helper methods**

In `agent/agent.py`, add these methods to the `Agent` class, directly above `_agentic_loop` (currently starting at line 45):

```python
    def _group_tool_calls(self, tool_calls: list[ToolCall]) -> list[list[ToolCall]]:
        """Partition a turn's calls into groups: a maximal contiguous run of
        ToolKind.READ calls becomes one group; every other call (or an unknown
        tool name) is always its own single-call group."""
        groups: list[list[ToolCall]] = []
        read_run: list[ToolCall] = []
        for tc in tool_calls:
            tool = self.session.tool_registry.get(tc.name)
            is_read = tool is not None and tool.kind == ToolKind.READ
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

    async def _invoke_read_bounded(self, tc: ToolCall, cwd) -> ToolResult:
        async with self._read_batch_semaphore:
            return await self._invoke_tool_call(tc, cwd)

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
```

- [ ] **Step 5: Replace the sequential dispatch loop**

In `agent/agent.py`, replace the current dispatch loop (currently lines 135-168 — the `for tc in tool_calls:` block) with:

```python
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
```

Everything below this block (the loop-detector check and `prune_tool_outputs()` call, currently lines 170-179) is unchanged.

- [ ] **Step 6: Run the test file to verify it passes**

Run: `python test/test_parallel_reads.py`
Expected: `5/5 passed` (all `check()` calls across all five test functions PASS).

- [ ] **Step 7: Register the new suite in `run_all.py`**

In `test/run_all.py`, add `"test_parallel_reads.py"` to the `TESTS` list, directly after `"test_registry.py"` (currently line 20):

```python
    "test_registry.py",
    "test_parallel_reads.py",
    "test_tools.py",
```

- [ ] **Step 8: Run the full suite to confirm no regressions**

Run: `python test/run_all.py`
Expected: `ALL SUITES PASSED`.

- [ ] **Step 9: Commit**

```bash
git add agent/agent.py test/test_parallel_reads.py test/run_all.py
git commit -m "feat: parallel-execute contiguous read-kind tool calls in the agent loop"
```
