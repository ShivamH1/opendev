# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview

OpenDev is a Python agentic coding CLI. It wraps the OpenAI SDK against an
OpenRouter endpoint and drives a multi-turn agent loop (`agent/agent.py`) with a built-in
tool suite (`tools/builtin/`), per-session state (`agent/session.py`), and a layered config
system (`config/`). The diagrams in `public/` (HLD, Workflow, Subagents, ToolDiscovery,
ContextFlow, FeatureList) describe the system. Most of the FeatureList is now built:
subagents, MCP integration (`tools/mcp/`), dynamic tool discovery (`tools/discovery.py`),
context compaction + pruning (`context/`), loop detection (`context/loop_detector.py`),
an approval system (`safety/approval.py`), lifecycle hooks (`hooks/`), TUI slash-commands,
and session/checkpoint persistence (`agent/persistence.py`).

## Subsystems (wired through `Session` + the `agent/agent.py` loop)

- **Context management** — `context/manager.py` tracks per-message token counts; when the
  latest usage exceeds 80% of the context window (`needs_compression`), `ChatCompactor`
  (`context/compaction.py`) summarizes the history and `replace_with_summary` collapses it.
  `prune_tool_outputs` clears stale large tool outputs (protecting the most recent 40k tokens).
- **Loop detection** — `LoopDetector` (`context/loop_detector.py`) records action signatures;
  on an exact repeat or short cycle the loop injects `create_loop_breaker_prompt`.
- **Approval** — `ApprovalManager` (`safety/approval.py`) gates mutating tools in
  `ToolRegistry.invoke` (optional `approval_manager=` arg). Policies: on-request, on-failure,
  auto, auto-edit, never, yolo (`config.approval_policy`). Interactive confirmation is an
  async callback resolved by the TUI input loop (type `a`/`d`).
- **Hooks** — `HookSystem` (`hooks/hook_system.py`) runs shell commands/scripts on
  before/after agent, before/after tool, and on_error, passing context via `AI_AGENT_*`
  env vars. Configured via `hooks_enabled` + `[[hooks]]` in config.toml. Fire-and-forget
  (cannot veto a tool call).
- **Persistence** — `PersistenceManager` (`agent/persistence.py`) saves/loads conversation
  snapshots (JSON) under the data dir: `/sessions` (`/save`, `/sessions`, `/resume`) and
  `/checkpoints` (`/checkpoint`, `/checkpoints`, `/restore`). Conversation state only —
  restoring does not revert file edits.
- **TUI commands** — `main.py:_handle_command` routes slash commands; `/help` lists them.

## Commands

```bash
# Install deps (declared in requirements.txt: openai, dotenv)
pip install -r requirements.txt

# Run the demo entrypoint (streams a chat completion to stdout)
python main.py
```

There is no test suite, linter, or build step configured yet.

`main.py` must be run from the repo root — imports are package-qualified (`from client.llm_client import ...`), so the root must be on `sys.path`.

## Configuration

Configuration is assembled by `config/loader.py:load_config`, which loads `.env` (via
`python-dotenv`) and then layers, in increasing precedence: a system `config.toml` (in the
platform config dir), a project `.OpenDev/config.toml`, and an `AGENTS.md` file in the cwd
(read into `developer_instructions`). The result is a `config.Config` (pydantic) threaded
through `CLI → Agent → LLMClient + ContextManager`.

Credentials are read from the environment (populated by `.env`, gitignored). Required
variables:

- `API_KEY`
- `BASE_URL`
- `MODEL_NAME` (the model passed to `chat_completion`; `temperature` is sent from config)

`Config.validate()` returns a list of missing/invalid preconditions; `main.py` prints them
and exits 1 before starting the agent.

## Architecture

Two modules under `client/`, deliberately split to decouple vendor/network integration
from data structures:

- **`client/response.py`** — typed event schema, no I/O. `StreamEvent` is the single
  "envelope" type returned for both streaming and non-streaming calls; its `type` field is
  an `EventType` enum (`TEXT_DELTA`, `MESSAGE_COMPLETE`, `ERROR`). `TextDelta` holds a text
  chunk. `TokenUsage` is a dataclass with `__add__` so usage across chunks can be summed.
- **`client/llm_client.py`** — `LLMClient` owns a lazily-created `AsyncOpenAI` connection
  pool (`get_client`) that must be shut down with `await close()`.

### The unified streaming contract

`chat_completion(messages, stream=True)` is an `AsyncGenerator[StreamEvent, None]` regardless
of `stream`. Callers always consume it the same way:

```python
async for event in client.chat_completion(messages, stream=...):
    ...
```

- `stream=True`: yields many `TEXT_DELTA` events as tokens arrive, then a final
  `MESSAGE_COMPLETE` carrying `finish_reason` and `usage`.
- `stream=False`: yields a single `MESSAGE_COMPLETE` with the full content and usage.

When adding a new kind of output, model it as a new `EventType` + optional `StreamEvent`
field rather than a separate return type, to preserve this single-interface contract.

### Retry with stream continuation

`chat_completion` retries up to `self._max_retries` (3) on `RateLimitError` and
`APIConnectionError` with exponential backoff (`2**attempt`); `APIError` is non-retryable.
The non-obvious part: if a stream already yielded text before failing, it does **not** restart
from scratch (which would duplicate output). It accumulates yielded text and rebuilds the retry
request by appending the partial text as an `assistant` message, so the model continues from
where it stopped. A `try/finally` clears the accumulated state on exit (including `GeneratorExit`
when a caller breaks early).

`notes.md` contains the author's detailed design rationale for these decisions.

## Tools

Built-in tools live under `tools/builtin/`, each subclassing `Tool` ([base.py](file:///d:/Projects/OpenDev/tools/base.py)) with a
Pydantic params model as `schema`, an `async execute(invocation) -> ToolResult`, and a
`ToolKind` (READ/WRITE/SHELL/NETWORK/MEMORY). They are registered in
`tools/builtin/__init__.py::get_all_builtin_tools` and instantiated by
`create_default_registry()` (one registry per `Session`). The registry validates params against
the schema and dispatches via `invoke(name, params, cwd)`; `LLMClient._build_tools` wraps each
`to_openai_schema()` into the OpenAI function-tool format.

Available tools: `read_file`, `write_file`, `edit`, `shell`, `list_dir`, `grep`, `glob`,
`web_search` (DuckDuckGo via `ddgs`), `web_fetch` (`httpx`), `todos` (session-scoped task
list), `memory` (persistent preferences), and sub-agents (`subagent_codebase_investigator`,
`subagent_code_reviewer`). `shell` blocks a hardcoded set of destructive commands and enforces a
timeout. Mutating tools now pass through the approval gate in `ToolRegistry.invoke` (see the
Approval subsystem above): dangerous commands are rejected, writes outside cwd / unknown commands
prompt the user, and the policy is set by `config.approval_policy`. Path resolution uses
`utils/paths.py::resolve_path` (no sandboxing). To add a tool, mirror `tools/builtin/read_file.py`
and register it.

