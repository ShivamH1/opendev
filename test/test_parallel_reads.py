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


class BlockingReadTool(Tool):
    """A read tool with NO await point — pure synchronous blocking work,
    matching real read_file/grep/glob/list_dir. Proves the batch actually
    offloads to threads rather than relying on cooperative yielding."""
    name = "blocking_read"
    description = "spy read tool that blocks synchronously, no awaits"
    kind = ToolKind.READ
    schema = _P

    async def execute(self, invocation: ToolInvocation) -> ToolResult:
        delay = invocation.params.get("delay", 0.0)
        time.sleep(delay)  # deliberately NOT asyncio.sleep
        return ToolResult.success_result(f"blocking-read-ok:{delay}")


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

    async def close(self):
        pass


async def run_agent(turns, register):
    cfg = Config(approval_policy=ApprovalPolicy.YOLO)
    agent = Agent(cfg)
    register(agent.session.tool_registry, cfg)
    agent.session.client = FakeClient(turns)
    events = []
    session_snapshot = None
    async with agent:
        async for event in agent.run("go"):
            events.append(event)
        # Capture session state before __aexit__ clears it
        session_snapshot = agent.session
    # Restore session for post-context tests
    agent.session = session_snapshot
    return agent, events


# ---- wall-clock reduction: 4 reads at 0.2s each run concurrently ----
async def test_wallclock():
    log = []
    delay = 0.2
    n = 4
    calls = [
        ToolCall(call_id=f"c{i}", name="spy_read", arguments={"delay": delay})
        for i in range(n)
    ]
    start = time.monotonic()
    agent, events = await run_agent(
        turns=[calls, None],
        register=lambda reg, cfg: reg.register_tool(SpyReadTool(cfg, log)),
    )
    elapsed = time.monotonic() - start
    sequential_floor = delay * n  # what today's code would take if NOT parallelized
    check(
        f"wallclock: {n}x{delay}s reads run well under the {sequential_floor}s sequential floor",
        elapsed < sequential_floor * 0.75,
    )
    return agent, events


# ---- wall-clock reduction with a genuinely blocking (no-await) tool ----
async def test_blocking_tool_wallclock():
    delay = 0.2
    n = 4
    calls = [
        ToolCall(call_id=f"b{i}", name="blocking_read", arguments={"delay": delay})
        for i in range(n)
    ]
    start = time.monotonic()
    agent, events = await run_agent(
        turns=[calls, None],
        register=lambda reg, cfg: reg.register_tool(BlockingReadTool(cfg)),
    )
    elapsed = time.monotonic() - start
    sequential_floor = delay * n
    check(
        f"blocking tool: {n}x{delay}s pure-sync reads run well under the {sequential_floor}s "
        "sequential floor (thread-offloaded)",
        elapsed < sequential_floor * 0.75,
    )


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
    complete_events = [e for e in events if e.type.value == "tool_run_complete"]
    check("regression: exactly one tool_run_complete event", len(complete_events) == 1)
    check("regression: the completed call is c0 and it succeeded", complete_events[0].data["tool_call"].call_id == "c0" and complete_events[0].data["result"].success)
    tool_msgs = [m for m in agent.session.context_manager.get_messages() if m.get("role") == "tool"]
    check("regression: exactly one tool message with the read tool's output", len(tool_msgs) == 1 and "read-ok" in tool_msgs[0]["content"])
    check("regression: single-call turn ends the loop after the second (text) turn", any(e.type.value == "agent_end" for e in events))


async def main():
    await test_wallclock()
    await test_blocking_tool_wallclock()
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
