# Parallel READ-tool execution — Design

> **Roadmap item:** `product-v2.md` v1.8 §5 ("Parallel execution of `READ`-kind tools
> only"). First of v1.8's three independent items to ship (prompt caching and cheap-model
> compaction are separate, un-scheduled specs).

## Problem

`agent/agent.py`'s tool-dispatch loop executes every tool call in a turn strictly
sequentially, awaiting each `ToolRegistry.invoke(...)` before starting the next
(`agent/agent.py:135-168`). A read-heavy turn — e.g. `grep` followed by four `read_file`
calls, a common pattern when the model is orienting itself in a codebase — pays the full
latency of every call summed, even though none of those calls have any data dependency on
each other (the model requested all of them before seeing any of their results; it only
sees results in the next turn).

## Goal

When a turn contains a run of `ToolKind.READ` calls, execute that run concurrently
(bounded), so wall-clock cost approaches the slowest single call instead of the sum.

## Non-goals

- No change to the `Tool` ABC (`parallel_safe` as a declared per-tool property is v2.3's
  generalization — out of scope here).
- No new config surface. Concurrency is bounded by a hardcoded constant.
- No parallelization of write/shell/network/memory/mcp tool calls, or of reads that are
  *not* contiguous with each other (see Design — ordering).
- No UI redesign. Existing per-call `tool_run_start`/`tool_run_complete` events are reused
  unchanged; only their timing changes (start events for a batch arrive together, then
  complete events arrive together instead of trickling one at a time).

## Design

### Batching: contiguous runs only

Partition a turn's `tool_calls` list into maximal contiguous runs sharing the same
"is READ-kind" predicate:

```python
def _is_read_kind(tc: ToolCall, registry: ToolRegistry) -> bool:
    tool = registry.get(tc.name)
    return (
        tool is not None
        and tool.kind == ToolKind.READ
        and not tool.is_mutating(tc.arguments or {})
    )
```

The `is_mutating` check excludes tools that merely default to `ToolKind.READ` but are
actually write-capable — `SubAgent` is the concrete case: it inherits the `READ` default
but `is_mutating()` always returns `True` (a subagent can have `write_file`/`edit`/`shell`
access), so two subagent calls in a row must never be batched.

- A run where the predicate is `True` (length ≥ 1) executes as a batch via
  `asyncio.gather`, bounded by an instance-scoped `asyncio.Semaphore(4)` (per-`Agent`, set
  in `__init__` — avoids any cross-instance/cross-event-loop sharing hazard).
- Any other call — write/shell/network/memory/mcp, or an unknown tool name (predicate
  `False`) — executes exactly as today: one at a time, via the existing per-call code path,
  unchanged.

**Why contiguous runs only, not "all reads in the turn regardless of position":** calls
within one turn have no *visible* data dependency (the model can't see any result until the
whole turn's calls have all completed and the next completion is requested), but they can
have a *real-world* dependency via the filesystem — e.g. `read_file(x)` →
`write_file(x)` → `read_file(x)` to verify the write. Only preserving strict relative order
around non-read calls keeps that semantics intact: reads before a write still finish before
the write starts, and reads after a write still start after it finishes. Globally hoisting
every read to the front would break the verify-after-write pattern.

### Execution and event ordering

For a read-kind run:

1. Emit `AgentEvent.tool_run_start(tc)` for every call in the run, in original order, and
   call `loop_detector.record_action(...)` for each — same bookkeeping the sequential path
   does today, just performed up front instead of interleaved with results.
2. Launch all calls in the run via `asyncio.gather`, each wrapped in the semaphore and the
   same try/except around `tool_registry.invoke(...)` that the sequential path already uses
   (`agent.py:142-158`), so a raised exception becomes a `ToolResult.error_result` for that
   call only — it does not cancel or fail siblings in the batch.
3. After `gather` resolves, append tool-result messages to the context manager and emit
   `AgentEvent.tool_run_complete(tc, result)` **in original call order**, never completion
   order — keeps conversation history and `tool_call_id` pairing deterministic regardless
   of which read actually finished first over the wire.

Every builtin READ tool is synchronous blocking I/O with no real await point, so each
batched call's invoke chain (hooks + `tool.execute`) runs via `asyncio.to_thread` on a
thread-local event loop rather than directly on the main loop — this is what makes the
batching deliver an actual wall-clock win instead of just restructuring already-sequential
execution.

For a non-read run, behavior is byte-identical to today's loop: start event, invoke,
append result, complete event, one call at a time.

### Interrupt / pending-call bookkeeping

`self._pending_tool_calls` is already populated with the full turn's calls before dispatch
begins (`agent.py:123`) and `reconcile_interrupt()` fills in synthetic "interrupted" results
for whatever remains in that list if a run is cancelled mid-flight. Under batched execution,
removal from `_pending_tool_calls` still happens per-call, just in a burst after `gather`
resolves instead of one at a time — `reconcile_interrupt()`'s correctness is unchanged, the
granularity of what counts as "in flight" at cancellation time is simply the whole batch
rather than a single call. This is an acceptable, harmless behavior shift since the calls
being batched are reads only.

### Concurrency bound

`asyncio.Semaphore(4)`, instance-scoped on `Agent` (set in `__init__`, one semaphore per
`Agent` instance). Not configurable. A 20-read batch runs in waves of 4; a 3-read batch runs
fully concurrently. Instance-scoped rather than module-level: each `Agent` gets its own
bounded budget, avoiding any cross-instance or cross-event-loop sharing hazard.

## Error handling

| Situation | Behavior |
| --- | --- |
| One call in a read batch raises | Caught inside that call's wrapped coroutine, becomes `ToolResult.error_result` for that call only; siblings unaffected |
| One call in a read batch times out (tool-level) | Same as above — tool-level timeout handling is unchanged, isolated per call |
| Unknown tool name inside what would be a read run | Predicate returns `False` (registry `get` returns `None`), so it is *not* batched — falls through to the existing sequential "Unknown Tool" error path unchanged |
| User interrupts mid-batch | `reconcile_interrupt()` synthesizes "interrupted" results for whatever is still in `_pending_tool_calls` at that point — same mechanism as today, batch-granular |

## Testing

New assertions in `test/test_parallel_reads.py` (dedicated test file for this feature):

1. **Wall-clock reduction:** fake read tools with `asyncio.sleep` delays; a 4-call read
   batch completes in roughly `max(delays)` time, not `sum(delays)`.
2. **Order preservation:** randomize completion order (e.g. reverse-order `sleep` delays)
   and assert tool-result messages are appended, and `tool_run_complete` events emitted, in
   original call order.
3. **Error isolation:** one read call raises; assert its sibling calls in the same batch
   still produce successful results.
4. **Mixed-turn ordering:** `tool_calls = [read, read, write, read]` — assert the write
   executes only after both leading reads complete, and the trailing read only after the
   write completes (i.e. still three effective phases: batch, singleton, singleton).
5. **Regression:** a turn with no read-kind calls, or a single read-kind call, produces
   identical event sequence and message content to the current (pre-change) sequential loop.

## Files touched

**Changed:** `agent/agent.py` (dispatch loop), `test/test_parallel_reads.py` (new assertions).

Nothing else — no changes to `tools/base.py`, `tools/registry.py`, `config/config.py`, or
any `tools/builtin/*` tool.

## Breaking changes

None. Public event sequence, message content, and per-call semantics are unchanged for
every existing test; only the wall-clock timing and the batching of `tool_run_start` events
for contiguous read runs changes.
