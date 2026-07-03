# OpenDev Architecture & Design Notes

This document provides a detailed breakdown of the OpenDev agent architecture, detailing the interactions between the LLM client, context manager, tool registry, and the iterative agent loop.

---

## 1. High-Level Architecture Overview

The system is decoupled into logical layers to isolate networking, state, execution, and UI rendering:

```mermaid
graph TD
    Loader[loader.py ConfigLoader] --> |Config| CLI[main.py CLI / TUI]
    CLI <--> |Yields AgentEvents| Agent[agent.py Agent]
    Agent --> |Drives Turns| Session[session.py Session]
    Session <--> |Messages & Tool Results| Context[manager.py ContextManager]
    Session <--> |Schemas & Execute| Registry[registry.py ToolRegistry]
    Session --> |chat_completion| Client[llm_client.py LLMClient]
    Client <--> |Unified StreamEvents| Session
    Session --> |discovery_all| Discovery[discovery.py ToolDiscoveryManager]
    Discovery --> |Registers Discovered Tools| Registry
    Session --> |initialize| MCP[mcp_manager.py MCPManager]
    MCP --> |connects & queries| MCPClient[tools/mcp/client.py MCPClient]
    MCP --> |registers MCPTool| Registry
    Registry --> |Execute| Builtins[tools/builtin/ read_file, etc.]
    Registry --> |Execute| SubAgent[subagents/subagents.py SubAgent]
    Registry --> |Execute| MCPTool[tools/mcp/mcp_tool.py MCPTool]
    SubAgent --> |Spawns & Runs| Agent
    MCPTool --> |calls tool| MCPClient
    Builtins --> |Verify Command| Safety[safety/commands.py Safety]
    Context --> |get_system_prompt| Prompts[prompts/system.py PromptManager]
    Agent --> |compress on overflow| Compactor[context/compaction.py ChatCompactor]
    Agent --> |record & check actions| Loop[context/loop_detector.py LoopDetector]
    Agent --> |before/after agent, on_error| Hooks[hooks/hook_system.py HookSystem]
    Registry --> |gate mutating tools| Approval[safety/approval.py ApprovalManager]
    Registry --> |before/after tool| Hooks
    CLI --> |save / resume / checkpoint| Persistence[agent/persistence.py PersistenceManager]
    Persistence <--> |SessionSnapshot JSON| Context
```

- **TUI/CLI Layer (`main.py`, `ui/tui.py`)**: Responsible for presenting colored console output. It consumes high-level `AgentEvent` objects and is entirely agnostic of the underlying LLM schemas, JSON parsing, or network calls.
- **Configuration Layer ([config.py](file:///d:/Projects/OpenDev/config/config.py), `config/loader.py`)**: Loads TOML configurations from user-level and project-local directories, merges profiles, automatically reads workspace system instructions from `AGENTS.md`, and enforces Pydantic-based validation.
- **Agent Layer (`agent.py`, `agent/events.py`)**: The central coordinator. It runs the main lifecycle loop (the agentic loop), driving the turns of the conversation within the given `Session`, and translating low-level streaming events into high-level agent events.
- **Session Layer (`agent/session.py`)**: Encapsulates the runtime state of a single conversation session. It contains references to the client connection pool, conversation history context manager, and tool registry. It also tracks the unique session ID, start/update timestamps, and the aggregate token usage.
- **LLM Client Layer (`client/llm_client.py`, `client/response.py`)**: Manages the API connection pool, enforces unified streaming contracts, parses incoming raw delta tokens, statefully accumulates streaming tool arguments, and handles request retries.
- **Context Layer (`context/manager.py`)**: Stateful store for conversation history, system prompts, and token counts.
- **Prompt Layer ([system.py](file:///d:/Projects/OpenDev/prompts/system.py))**: Dynamically constructs the system prompt supplied to the LLM. It maps the dynamic list of active tools (including custom discovered tools and sub-agents) to generate an **Available Tools** manifest, and appends persistent preferences retrieved from **User Memory** (`load_user_memory_text()`) to personalize model behavior.
- **Tool Registry Layer ([registry.py](file:///d:/Projects/OpenDev/tools/registry.py), `tools/base.py`)**: Discovers, registers, validates, and runs python tools safely, converting their schemas to the structure expected by the OpenAI API.
- **Subagents Layer ([subagents.py](file:///d:/Projects/OpenDev/subagents/subagents.py))**: Implements specialized assistant agents running recursively under isolated environments, enabling task delegation with restricted tool subsets and strict limits (e.g., codebase investigation and code review).
- **Custom Tool Discovery Layer ([discovery.py](file:///d:/Projects/OpenDev/tools/discovery.py))**: Scans project-local (`.opendev/tools`) and user-global config directories for Python classes subclassing `Tool`, dynamically importing and namespacing them to prevent naming collisions.
- **Model Context Protocol (MCP) Layer ([mcp_manager.py](file:///d:/Projects/OpenDev/tools/mcp/mcp_manager.py), `tools/mcp/client.py`, `tools/mcp/mcp_tool.py`)**: Establishes dynamic stdio and SSE-based connections to Model Context Protocol servers, auto-registering their tools as subclassed `Tool` wrappers.
- **Safety Layer (`safety/`)**: Two responsibilities. (1) `commands.py` centrally detects destructive shell commands using precompiled regexes (avoiding substring evasion like flag reordering or extra spaces) and classifies known read-only commands as safe. (2) `approval.py` (`ApprovalManager`) is the policy engine that gates *mutating* tool calls before they run — approve / reject / ask — driven by `config.approval_policy`.
- **Hooks Layer (`hooks/hook_system.py`)**: Runs user-declared shell commands/scripts at lifecycle points (before/after agent, before/after tool, on_error), passing context via `AI_AGENT_*` environment variables. Fire-and-forget: it observes and reacts but cannot veto a call.
- **Persistence Layer (`agent/persistence.py`)**: Serializes a conversation to a `SessionSnapshot` JSON under the platform data dir — `sessions/` (save/resume) and `checkpoints/` (snapshot/restore). Conversation state only; it does not snapshot the filesystem.
- **Utility Layer (`utils/`)**: Provides path resolution and directory validation (`paths.py`), token counting and text truncation (`text.py`), and unified agent/config exception wrappers (`errors.py`).

---

## 2. The Unified LLM Client Streaming Contract

### The Challenge
Usually, streaming (`stream=True`) and non-streaming (`stream=False`) API endpoints return completely different return types (an async iterator yielding delta frames vs. a single completed chat object). This forces the caller to write duplicate logic.

### Our Solution: `AsyncGenerator[StreamEvent, None]`
Both streaming and non-streaming calls are wrapped by `LLMClient.chat_completion(...)`. No matter the mode, it always returns an `AsyncGenerator` yielding `StreamEvent` envelopes:

- **Streaming Mode (`stream=True`)**:
  - Yields multiple `StreamEvent`s of type `TEXT_DELTA` (for text answers) or `TOOL_CALL_START` / `TOOL_CALL_DELTA` (for tool call parameters) as they arrive.
  - Yields a final `StreamEvent` of type `MESSAGE_COMPLETE` containing token usage, finish reasons, etc.
- **Non-Streaming Mode (`stream=False`)**:
  - Performs a single API call, blocks until done, and yields a single `MESSAGE_COMPLETE` event containing the pre-assembled text or tool calls.

---

## 3. The Anatomy of a Streaming Tool Call

### How LLMs Stream Tool Calls
When an LLM decides to call a tool, it streams the arguments token-by-token. The structure returned by the provider looks like this in successive packets:

1. **First Chunk**:
   ```json
   { "index": 0, "id": "call_abc123", "function": { "name": "read_file", "arguments": "" } }
   ```
2. **Subsequent Chunks**:
   ```json
   { "index": 0, "function": { "arguments": "{\"pa" } }
   ```
   ```json
   { "index": 0, "function": { "arguments": "th\":\"req\"}" } }
   ```

Note that the `name` and `id` are only sent in the first chunk. Subsequent chunks only send the `index` and delta `arguments`.

### Stateful Reconstruction
Because the arguments stream chunk-by-chunk, the `LLMClient` must statefully reconstruct them. We maintain a local dictionary mapping the tool index to the collected content:

```python
tool_calls: dict[int, dict[str, Any]] = {}
```

As the chunks arrive, the client executes the following logic:
1. If the index is new, initialize a dictionary tracking the tool's `id`, `name`, and accumulated `arguments` buffer, and yield a `TOOL_CALL_START` event.
2. For every chunk (including the first), if `function.arguments` is present, append it to the accumulated string buffer and yield a `TOOL_CALL_DELTA` carrying the delta chunk.
3. Once the stream ends, iterate over all reconstructed tool definitions, parse the arguments buffer from a JSON string to a Python dictionary, and yield a `TOOL_CALL_COMPLETE` carrying the fully assembled `ToolCall` object.

---

## 4. The Agentic Loop & Multi-Turn Tool Execution

The agent operates in a recursive loop until the model is finished calling tools:

```
  ┌──────────────────────────────────────────────────────────┐
  │                                                          │
  ▼                                                          │
Query LLM Client ──► Are Tool Calls Requested? ──► [No] ──► End Turn
                         │
                       [Yes]
                         │
                         ▼
                 Execute Tool(s)
                         │
                         ▼
            Append Results as Tool Messages ─────────┘
```

### The Code Loop (`agent.py`)
`Agent.run(message)` first fires the `before_agent` hook, appends the user message, then drains `_agentic_loop()`, and finally fires the `after_agent` hook (or `on_error` if the loop raised). `_agentic_loop()` is a stateful `while True:` structure:

1. **Turn guard**: Increment the turn count; break with an `agent_error` if `iterations > config.max_turns`.
2. **Compaction check**: If `context_manager.needs_compression()` (latest usage > 80% of the window), call `chat_compactor.compress()` → `replace_with_summary()` and emit a `COMPACTED` event *before* querying (see §13).
3. **Query LLM**: Call `chat_completion` with the current messages + tool schemas.
4. **Accumulate Events**: Stream `TEXT_DELTA` / `TOOL_CALL_START` / `TOOL_CALL_DELTA` to the UI, collect completed `ToolCall`s, and on `MESSAGE_COMPLETE` mirror usage into **both** `session._total_usage` (for the UI gauge) and `context_manager.set_latest_usage/add_usage` (so the *next* turn's compaction check has fresh numbers).
5. **Save History**: Record the assistant message (with any tool calls). If there was text, record it in the `loop_detector` as a `response` action.
6. **Exit Check**: If no tool calls were requested, run a final `prune_tool_outputs()` and break.
7. **Tool Execution**: For each call: record a `tool_call` action in the `loop_detector`, then `await session.tool_registry.invoke(name, args, cwd, approval_manager=…, hook_system=…)`. The registry runs the **approval gate**, fires **before/after tool hooks**, executes, and returns a `ToolResult`, which is stored as a `"role": "tool"` message.
8. **Loop-break check**: `loop_detector.check_for_loop()` — if a repeat/cycle is detected, inject `create_loop_breaker_prompt(reason)` as a user message and emit a `LOOP_DETECTED` event.
9. **Prune**: `prune_tool_outputs()` clears stale large tool outputs (protecting the most recent 40k tokens).
10. **Recurse**: Loop back to step 1 so the LLM can inspect tool results and decide the next step.

> **Interview framing**: the loop has *four* independent guardrails — a hard `max_turns` cap (runaway cost), signature-based loop detection (semantic stuck-loops), token-budget compaction (context overflow), and rolling prune (tool-output bloat) — plus two cross-cutting concerns woven into `invoke` (approval + hooks). Keeping approval/hooks inside `ToolRegistry.invoke` (not the agent loop) means sub-agents and any future caller get them for free.

### Interactive CLI Loop ([main.py](file:///d:/Projects/OpenDev/main.py))
To allow users to carry out multi-turn conversations with the agent interactively in the terminal, the `run_interactive()` loop supports concurrent input reading and sequential command execution:
- **TTY Concurrency Loop (`_interactive_tty()`)**: Decouples terminal input reading from processing using an asynchronous queue (`_msg_queue`). A background reader processes input events so the user can queue subsequent messages while the agent or a sub-agent is actively running.
- **Plain Mode Fallback (`_interactive_plain()`)**: A sequential fallback mode for non-TTY pipelines (e.g. CI environments, stdin redirection) that runs synchronously.
- **Command & Interrupt Handling**:
  - Exit requests via `/exit` or `/quit` or `Ctrl+D` (EOF) terminate the session cleanly.
  - A single `Ctrl+C` interrupt cancels the currently running task, drains any queued inputs (`_drain_queue()`), and keeps the interactive session alive.
  - If no task is active, a single `Ctrl+C` arms the exit notice, and a second `Ctrl+C` exits immediately.
- **Slash-command router (`_handle_command`)**: any submitted line starting with `/` is routed to a local handler *before* it becomes an agent message. Covers `/help /tools /mcp /clear /compact /context /stats /model /approval /config` and the persistence commands `/save /sessions /resume /checkpoint /checkpoints /restore`. Returns `True` when it handled the line so the REPL `continue`s.
- **Interactive approval prompt**: because the reader thread already owns the keyboard, approval can't use a blocking `input()`. Instead the async confirmation callback (`CLI._confirm`) renders the approval panel and `await`s an `asyncio.Future`; the input loop, seeing a pending `_approval_future`, routes the next keystroke line (`a`/`d`) to `_resolve_approval()` instead of enqueuing it as a message. In non-TTY/one-shot mode it falls back to a blocking prompt.

---

## 5. Context Manager & Message Formats

The context manager translates python-level objects to standard OpenAI API schemas:

### Assistant Message with Tool Calls
When the assistant requests tool calls, we store them as part of the assistant message:
```json
{
  "role": "assistant",
  "content": null,
  "tool_calls": [
    {
      "id": "call_abc123",
      "type": "function",
      "function": {
        "name": "read_file",
        "arguments": "{\"path\": \"requirements.txt\"}"
      }
    }
  ]
}
```

### Tool Response Message
The result of each tool invocation is appended to the message history:
```json
{
  "role": "tool",
  "tool_call_id": "call_abc123",
  "name": "read_file",
  "content": "openai\ndotenv\nclick"
}
```

---

## 6. Python Gotchas & Advanced Concepts

### 1. `@dataclass` vs `Enum`
Do not decorate an `Enum` with `@dataclass`. Enums are constant lookups governed by the metaclass `EnumMeta`, whereas `@dataclass` generates class lifecycle code (`__init__`, etc.) which conflicts with how Enum members are instantiated.
- **Rule**: Use `Enum` for categories (like `StreamEventType`) and `@dataclass` for payloads (like `ToolCall`).

### 2. Operator Overloading (`__add__`)
We overload the `+` operator on `TokenUsage` to aggregate usage statistics across multiple completion steps easily:
```python
def __add__(self, other: TokenUsage) -> TokenUsage:
    return TokenUsage(
        prompt_tokens=self.prompt_tokens + other.prompt_tokens,
        completion_tokens=self.completion_tokens + other.completion_tokens,
        ...
    )
```

### 3. Stream Continuation on Retry
If a streaming request fails halfway, retrying the whole prompt from scratch duplicates the output. 
- **Continuation Pattern**: We catch retryable errors, save whatever assistant text was yielded so far, append it as a temporary `assistant` response to the message history, and request a retry starting from that midpoint.

### 4. `from __future__ import annotations`
Postpones evaluation of type annotations, enabling methods inside a class to reference their own class type (e.g. `def check(self) -> MyClass`) before the class definition is completed. 
- **Rule**: This must be the very first line of any python file. If placed after regular imports, it raises a `SyntaxError`.

### 5. `raise NotImplemented` vs `raise NotImplementedError`
`NotImplemented` is a special constant value returned by binary operators to signal that they do not support a given type. It is **not** an exception class. Raising it raises a `TypeError` at runtime.
- **Rule**: Always raise `NotImplementedError` to denote abstract or incomplete methods.

### 6. Signature Argument Ordering & Optional Defaults
When defining function signatures in utilities that might be called with positional arguments (like `truncate_text`), placing optional arguments with default values *before* non-default arguments raises a `SyntaxError`.
- **Takeaway**: Always place positional/non-default arguments first, followed by optional parameters with defaults. If a parameter becomes optional later (e.g. `model`), reorder the signature or supply defaults appropriately to avoid breaking existing positional invocations.

### 7. Structured File Diffing (`FileDiff`)
Instead of each write/edit tool implementing ad-hoc and redundant unified diff rendering strings, we introduce a structured `FileDiff` dataclass in the base tool definitions.
- **Benefits**: Simplifies file tools, standardizes truncation bounds (max 400 lines), and encapsulates new file vs deletion states (represented with `/dev/null`). Exposes `diff` directly as a structured property of `ToolResult` for IDEs or TUIs to inspect and render.

---

## 7. Multi-Turn Run Safeguards, Usage Aggregation, and Provider-Agnostic Parsing

### 1. Agentic Iteration Limits (Loop Guardrails)
Since agents run in a `while True:` loop executing tools and feeding responses back to the LLM, they are susceptible to "infinite loop traps" if the model hallucinates arguments, attempts recursive self-correction, or falls into a validation cycle.
- **Hard cap**: The loop tracks an iteration count and yields an `agent_error` once it exceeds `config.max_turns` (default **50** for the main agent; sub-agents default to 20/lower). This is a blunt ceiling that prevents runaway cost and rate-limit exhaustion.
- **Soft guardrail**: Complementing the hard cap, the `LoopDetector` (§13) catches *semantic* stuck-loops (the same tool call repeated, or a short A/B cycle) much earlier and nudges the model to change approach rather than killing the run. The two are independent: one bounds total work, the other detects non-progress.

### 2. Usage Aggregation across Multiple Completion Turns
Each agent cycle query to the LLM (e.g., tool requests, followed by the final text summary) counts as a distinct completion query with its own token usage payload. To calculate the *actual* total cost of the agent request, usage must be aggregated over all loops.
- **Solution**: We listen for the client's `StreamEventType.MESSAGE_COMPLETE` events, extract the usage from each completion turn, and accumulate it to `self.session._total_usage` using our overloaded `+` operator. The aggregated usage is finally yielded to the user in `AgentEvent.agent_end`.

### 3. Provider-Agnostic Usage Parsing (Safe Attribute Extraction)
Different LLM providers (and different models behind OpenRouter) return varying JSON structures for token statistics. For example, some models return `prompt_tokens_details` as `null` or omit it entirely, which raises an `AttributeError` when trying to read `.cached_tokens`.
- **Solution**: We isolate the usage construction in a static helper `_build_usage(usage: Any) -> TokenUsage`, using `getattr(details, "cached_tokens", 0) or 0` to safely access nested parameters with default fallbacks. This guarantees that model/provider changes do not crash the agent stream parser.

---

## 8. Configuration Management & Workspace Customization

OpenDev supports a flexible, multi-tiered configuration system leveraging Pydantic schemas, TOML files, and automatic rules discovery.

### Hierarchical Settings Merging
Settings are loaded and resolved in order of precedence:
1. **User Global Config**: Loaded from the standard OS configuration directory (e.g. `%APPDATA%\opendev\config.toml` on Windows) via `platformdirs`.
2. **Project Local Config**: Loaded from `.opendev/config.toml` within the current workspace. This overrides global configuration values.
3. **Environment Variables**: Managed using `dotenv`. Credentials like `API_KEY` and `BASE_URL` are kept in `.env` and read dynamically.
4. **Command Line Options**: Flags like `--cwd` or `-c` override the target directory.

### Persistent Application Data Directory & User Memory
OpenDev uses a standard platform-specific data directory for storing persistent runtime artifacts:
- **Location**: Resolved via `platformdirs.user_data_dir("opendev")` (e.g. `%LOCALAPPDATA%\opendev` on Windows).
- **Storage**: Stores user preferences and facts in `user_memory.json` (managed via the `memory` tool).
- **System Prompt Injection**: On session startup, the persistent memory is loaded via `load_user_memory_text()` and formatted as list elements. If memory items exist, they are automatically injected into the LLM's system prompt under a `# Remembered Context` section, ensuring personalized agent behavior across sessions.

### Automatic Rules Discovery (`AGENTS.md`)
If no developer instructions are explicitly defined in the TOML configuration files, OpenDev automatically looks for a project-scoped `AGENTS.md` file in the current working directory. The file contents are loaded and appended to the LLM system prompt.

### Pydantic Validation & Custom Error Handling
- **`Config` Schema**: Built using Pydantic `BaseModel`. Ensures type safety, provides default values (e.g., maximum turns limit, context windows, default model name, temperature range limits `0.0 <= temp <= 2.0`, and `allowed_tools` list filter), and resolves fields at construction. Supports serialization via `.to_dict()`.
- **Custom Exceptions (`utils/errors.py`)**:
  - `AgentError`: Custom base exception that prints key-value diagnostic metadata and traces the root cause.
  - `ConfigError`: Specialised exception for tracking broken TOML syntax, unreadable config paths, or validation failures, ensuring clean diagnostic output to the terminal without raw tracebacks.

### Subprocess Shell Environment Policy
To prevent inadvertent leakage of API keys, authentication tokens, passwords, and sensitive credentials to subprocesses launched by the `shell` tool:
- **`ShellEnvironmentPolicy`**: A Pydantic sub-model of the core `Config` that controls environment variables inheritance.
- **Default Exclusions**: Variables matching patterns like `*KEY*`, `*TOKEN*`, `*SECRET*`, or `*PASSWORD*` are automatically stripped.
- **Custom Variables**: Supports adding or overriding specific environment variables inside `set_vars`.

---

## 9. Built-in Tools Reference

OpenDev comes with a collection of standard tools registered by default in the system:

| Tool Name | Class | Kind | Description |
|---|---|---|---|
| `read_file` | `ReadFileTool` | `READ` | Reads a file's content (supports line range slicing, token counts, and auto-truncation). |
| `write_file` | `WriteFileTool` | `WRITE` | Writes full content to a file, creating directories if needed. Returns a `FileDiff`. |
| `edit` | `EditTool` | `WRITE` | Replaces a unique substring in an existing file. Returns a `FileDiff`. |
| `shell` | `ShellTool` | `SHELL` | Runs shell commands with a 120s timeout. Sanitises environment variables and blocks destructive commands. |
| `list_dir` | `ListDirTool` | `READ` | Lists contents of a directory (directories first). |
| `grep` | `GrepTool` | `READ` | Recursively searches for regex patterns within file contents. |
| `glob` | `GlobTool` | `READ` | Finds files matching a glob pattern (e.g. `**/*.py`). |
| `web_search` | `WebSearchTool` | `NETWORK` | Performs search engine queries using the `ddgs` (DuckDuckGo Search) library. |
| `web_fetch` | `WebFetchTool` | `NETWORK` | Fetches webpage contents via HTTP/HTTPS text requests. |
| `todos` | `TodosTool` | `MEMORY` | Manages a task checklist to monitor agent progress in multi-step sessions. |
| `memory` | `MemoryTool` | `MEMORY` | Stores and retrieves persistent memories (e.g. user preferences, notes) in `user_memory.json`. |
| `subagent_codebase_investigator` | `SubAgent` | `READ` | Specialized sub-agent that investigates codebase structure and patterns (read_file, grep, glob, list_dir). |
| `subagent_code_reviewer` | `SubAgent` | `READ` | Specialized sub-agent that reviews code changes and provides feedback (read_file, glob, grep, list_dir). |

---

## 10. Subagents Architecture & Recursive Execution

OpenDev supports task delegation through recursively spawned sub-agents. 

### Concept
A sub-agent is a specialized assistant configured to accomplish a specific sub-task or goal. From the perspective of the main agent, a sub-agent acts like a standard tool. The main agent invokes it by specifying a `goal` string parameter.

### Core Implementation ([subagents.py](file:///d:/Projects/OpenDev/subagents/subagents.py))
- **`SubAgentDefinition`**: A dataclass encapsulating the configuration parameters for a sub-agent, including:
  - `name`: Identifier (prefixed with `subagent_` for tool registration).
  - `description`: Decides the tool's description.
  - `goal_prompt`: The specialized system prompt/persona instructions for the sub-agent.
  - `allowed_tools`: Optional list of tools the sub-agent is permitted to invoke.
  - `max_turns`: Maximum number of turns (defaults to 20).
  - `timeout_seconds`: Timeout limit in seconds (defaults to 600).
- **`SubAgent` class**: Inherits from `Tool` (imported from [base.py](file:///d:/Projects/OpenDev/tools/base.py)). It implements the schema `SubagentParams` (accepting a `goal: str`).
  - When executed, `SubAgent.execute` spawns a new isolated `Agent` instance using a cloned config dict via `config.to_dict()`.
  - The sub-agent's prompt is dynamically built, combining the sub-agent's specialized `goal_prompt` with the specific target `goal` task.
  - The sub-agent executes asynchronously by consuming the `Agent.run()` generator event stream.
  - It tracks deadlines, listens to progress/completion events (`AgentEventType.TOOL_CALL_START`, `AgentEventType.TEXT_COMPLETE`, `AgentEventType.AGENT_END`), catches errors, and formats the summary result into a structured text report returned as a `ToolResult`.

### User-defined Sub-agents & Overriding
In addition to the built-in defaults (`codebase_investigator` and `code_reviewer`), OpenDev supports user-defined custom sub-agents loaded from disk (via [loader.py](file:///d:/Projects/OpenDev/subagents/loader.py)).

#### File Locations
Sub-agents are loaded from two directories (lowest precedence first):
1. **Global**: `<user_config_dir>/agents/*.md` (shared across all projects, e.g. `%APPDATA%/opendev/agents/` on Windows).
2. **Project-Local**: `<cwd>/.opendev/agents/*.md` (project-scoped, overrides global configurations).

Later definitions with the same `name` replace earlier ones, meaning a project-local agent will override a global one or a built-in default if it shares the same name.

#### File Format & Frontmatter Configuration
Custom sub-agents are declared as Markdown (`.md`) files with a small YAML-style frontmatter block at the top:
```markdown
---
name: security_auditor
description: Audits code for security vulnerabilities and unsafe patterns
tools: read_file, grep, glob, list_dir
max_turns: 15
timeout_seconds: 400
---
You are a meticulous application-security reviewer. Investigate the code for
injection, authz, secret-handling, and unsafe-deserialization issues, and
report each finding with a concrete `path:line` and a suggested fix.
```

- **Frontmatter Fields**:
  - `name` (required): Unique identifier (prefixed with `subagent_` during registration).
  - `description` (optional): Short explanation of what the sub-agent does.
  - `tools` or `allowed_tools` (optional): Comma-separated list of permitted tools. If omitted or set to `all` / `*`, the sub-agent has access to all tools.
  - `max_turns` (optional): Maximum number of iterations before self-termination (defaults to 20).
  - `timeout_seconds` (optional): Execution time limit in seconds (defaults to 600).
- **Body Prompt**: Everything after the closing `---` fence becomes the sub-agent's `goal_prompt` (system prompt). If the frontmatter fence is omitted, the entire file content is treated as the prompt.


### Step Tracking and Progress Metadata
To give the caller insight into recursive sub-agent runs, the `SubAgent` tracks its execution history:
- **Step Accumulation**: The sub-agent listens for `TOOL_RUN_COMPLETE` events, recording the name, arguments, and outcome of every inner tool call.
- **Summary Helpers**: It uses `_step_arg()` to extract the single most meaningful parameter (e.g., path, command, query) and `_step_summary()` to parse a brief, one-line status summary from the `ToolResult`.
- **Result Metadata**: The parsed execution log is packed into the `ToolResult`'s `metadata` dictionary:
  ```json
  {
    "subagent_name": "codebase_investigator",
    "subagent_steps": [
      { "name": "grep", "arg": "AgentEventType", "summary": "12 matches" },
      { "name": "read_file", "arg": "subagents/subagents.py", "summary": "154 lines" }
    ],
    "subagent_final": "... final text response ...",
    "subagent_termination": "goal"
  }
  ```

### Sub-agent Isolation and Restrictions
To ensure safe and predictable delegation, sub-agents are strictly bounded:
1. **Tool Restriction**: If `allowed_tools` is defined, the tool registry filters and restricts the sub-agent to only those tools, preventing access to potentially destructive/unneeded tools like `shell` or `edit`.
2. **Turn Limits**: Sub-agents default to a lower `max_turns` limit (typically 20 or 10 turns) than the main agent (default 50) to prevent infinite loops.
3. **Timeout Guardrails**: Sub-agents monitor elapsed execution time and self-terminate if they exceed their timeout limit.

### TUI Integration ([tui.py](file:///d:/Projects/OpenDev/ui/tui.py))
The Text User Interface (TUI) includes visual and structural support for sub-agent runs:
- **Visual Markers**: Spawning a sub-agent prints a distinct `⟂ spawned subagent <name>` message in `amber` color, noting the transition to the sub-agent's isolated context.
- **Dynamic Tool Labels**: When a sub-agent runs, the TUI dynamically renders the tool label as `Agent` rather than displaying standard tool names.
- **Primary Argument Resolution**: The sub-agent's `goal` parameter is prioritized in `_primary_arg()` to extract and display the target task directly in the TUI tool run line.
- **Color Accent**: Sub-agent related logs and events are styled with `amber` accents for clear visual distinction.
- **Expandable Step Details**: The TUI reads the `subagent_steps` metadata to render an expandable activity view of the sub-agent's execution history, displaying all inner steps taken by the sub-agent to reach its final response.

---

## 11. Custom Tool Discovery

OpenDev supports automatic discovery and loading of custom Python tools dynamically from project and global directories, allowing developers to extend the agent's capabilities without modifying the core codebase.

### Core Implementation ([discovery.py](file:///d:/Projects/OpenDev/tools/discovery.py))
- **`ToolDiscoveryManager`**: Constructed in `Session.__init__`, but its `discovery_all()` scan runs later in the async `Session.initialize()` (the two-phase init — see §13) so it lands *after* MCP tools are registered and *before* the system prompt is assembled. It discovers and loads Python files containing subclasses of `Tool`.
- **Search Directories**: The discovery manager scans two locations:
  1. **Project-Local**: `<cwd>/.opendev/tools/*.py`
  2. **Global**: `<user_config_dir>/tools/*.py` (e.g. `%APPDATA%/opendev/tools/` on Windows).
- **Dynamic Importing**: 
  - Each Python tool file is loaded dynamically using standard `importlib.util` modules.
  - To prevent name clashes in `sys.modules` when two different directories contain a file with the same name (e.g. a global tool and project-local tool both named `foo.py`), modules are registered under a unique namespace hash: `discovered_tool_<filename>_<hash>`. The hash is a truncated MD5 checksum of the file's absolute path.
- **Registration**: 
  - Once imported, the discovery manager inspects the module elements using `inspect.isclass()`.
  - Any subclass of `Tool` (excluding the base `Tool` itself) is instantiated with the active configuration and registered into the `ToolRegistry`.
- **Fault Tolerance**: Tool discovery handles errors gracefully. If a custom tool file is corrupted or raises an exception during import, a warning is logged with detailed tracebacks (`logger.warning(..., exc_info=True)`), and the manager continues loading the remaining tools.

---

## 12. Model Context Protocol (MCP) Integration

OpenDev supports the Model Context Protocol (MCP), enabling dynamic connection to local processes or remote servers that expose tools, resources, and prompts under a standardized protocol.

### Core Implementation ([mcp_manager.py](file:///d:/Projects/OpenDev/tools/mcp/mcp_manager.py))
- **`MCPManager`**: Manages the lifecycles of all configured MCP server clients. It reads the `mcp_servers` configuration from the system settings and initializes connections.
- **`MCPClient` ([client.py](file:///d:/Projects/OpenDev/tools/mcp/client.py))**: Handles low-level transport using the `fastmcp` client package:
  - **Stdio Transport**: Spawns local processes with custom process arguments (`args`), environment variables (`env`), and working directories (`cwd`).
  - **SSE Transport**: Connects to remote servers over HTTP/SSE via URLs.
  - Implements `connect()`, `disconnect()`, and `call_tool()` methods, and parses dynamic tool outputs safely.
- **`MCPTool` ([mcp_tool.py](file:///d:/Projects/OpenDev/tools/mcp/mcp_tool.py))**: An adapter class inheriting from the base `Tool`. It dynamically translates the MCP tool's `input_schema` into standard tool JSON schemas, and redirects execution requests to the server client's `call_tool()`.

### Concurrent Initialization & Fault Isolation
To keep start times short and connections resilient, MCP manager features:
- **Concurrent Connections**: Establishing connections to all enabled MCP servers in parallel using `asyncio.gather`.
- **Startup Timeouts**: Enforces timeouts using `asyncio.wait_for` so that a hanging handshake does not block the agent's startup.
- **Fault Tolerance**: Connection errors on a single server do not crash the agent's initialization. The manager logs a warning and proceeds to register tools from any successfully connected servers.

### Tool Namespacing & Registration
When a connection is successfully established, the server's tools are dynamically registered into the `ToolRegistry` (`register_mcp_tool`). To prevent naming collisions between different MCP servers or built-in tools, every registered MCP tool is namespaced using the pattern:
```text
{server_name}__{tool_name}
```

### TUI Integration ([tui.py](file:///d:/Projects/OpenDev/ui/tui.py))
- **Startup Connection Badge**: Renders a status light and connection count (e.g. `● mcp · 2/2 server(s) connected`) in the main UI console during start.
- **Inspector Command (`/mcp`)**: Opens a panel displaying a detailed breakdown of configured servers, showing their connection statuses (connected/connecting/error/disconnected) and registered tool counts.

---

## 13. Context, Safety, Persistence & Hooks

These subsystems were ported from an upstream reference agent and adapted to OpenDev's
architecture. Two adaptation points recur and are worth remembering for interview:
1. **Two-phase `Session` init.** `Session.__init__` is synchronous and builds every manager
   (client, registry, discovery, MCP, compactor, loop detector, approval, hooks) but leaves
   `context_manager = None`. The async `Session.initialize()` then (a) connects MCP + registers
   its tools, (b) runs tool discovery, and only then (c) builds the `ContextManager`. **Why:**
   the system prompt is a one-time snapshot that must list *all* tools (built-in + MCP +
   discovered), so it can't be built until async work finishes. `Agent` is an
   `async with` context manager whose `__aenter__` calls `initialize()` and `__aexit__` closes
   the client + shuts MCP down.
2. **Cross-cutting concerns live in `ToolRegistry.invoke`, not the agent loop.** Approval and
   hooks are optional keyword args (`approval_manager=None`, `hook_system=None`), so the change
   is backward-compatible and every caller — including sub-agents — inherits them for free.

### 13.1 Context Management — Compaction & Pruning ([context/](file:///d:/Projects/OpenDev/context))

**The problem.** A long agentic run accumulates huge tool outputs and eventually overflows the
model's context window. Two orthogonal pressures: *total* size (needs summarization) and
*stale bulk* (old tool dumps nobody needs anymore).

**Compaction (whole-history summarize).**
- `ContextManager` stores the latest `TokenUsage`; `needs_compression()` returns true when
  `latest_usage.total_tokens > context_window * 0.8`. It reads *reported* usage (from the API),
  not a re-count, so it reflects the real prompt size including the system prompt and tools.
- When triggered (top of a turn, before the query), `ChatCompactor.compress()` formats the
  transcript (truncating individual tool outputs to ~2k chars so the summarizer itself doesn't
  overflow), sends it with `get_compression_prompt()` as a **non-streaming** call, and returns
  `(summary, usage)`.
- `replace_with_summary(summary)` wipes `_messages` and injects a 3-message restoration stub:
  a `user` message with the structured summary under a "COMPLETED ACTIONS — DO NOT REPEAT"
  header, an `assistant` acknowledgement, and a `user` "continue" nudge. This preserves the
  user/assistant alternation the API expects while collapsing thousands of tokens to a few.

**Pruning (targeted, non-LLM).**
- `prune_tool_outputs()` walks messages newest-first, keeps the most recent
  `PRUNE_PROTECT_TOKENS = 40_000` of tool output intact, and only prunes older tool messages if
  the reclaimable amount exceeds `PRUNE_MINIMUM_TOKENS = 20_000`. Pruned messages have their
  content replaced with `"[Old tool result content cleared]"` and a `pruned_at` timestamp (so a
  second pass stops at the already-pruned boundary). Runs after every tool-using turn.
- **Compaction vs. pruning**: compaction is an LLM round-trip that rewrites *everything* when the
  window is nearly full; pruning is free and continuous, dropping only *old, large tool outputs*
  while keeping the reasoning/text intact. They compose.

### 13.2 Loop Detection ([context/loop_detector.py](file:///d:/Projects/OpenDev/context/loop_detector.py))
- Keeps a bounded `deque(maxlen=20)` of **action signatures**. A `tool_call` signature is
  `tool_name` + sorted `k=v` args; a `response` signature is the text. Sorting args makes the
  signature order-independent.
- `check_for_loop()` flags two patterns: **exact repeat** (the last 3 signatures identical) or a
  short **cycle** (the last `2*n` signatures form an A…A repetition for cycle length ≤ 3).
- On a hit, the agent injects `create_loop_breaker_prompt(reason)` as a user message — a *nudge*,
  not a hard stop — and emits a `LOOP_DETECTED` event. Cleared by `/clear`.

### 13.3 Approval System ([safety/approval.py](file:///d:/Projects/OpenDev/safety/approval.py))
- `ApprovalManager.check_approval(ctx)` returns `APPROVED / REJECTED / NEEDS_CONFIRMATION`.
  Logic: non-mutating → approve; `yolo` → approve everything; **dangerous command → reject**
  (reuses `safety.commands`); safe command → approve; unknown command → ask; write **inside**
  cwd → approve; write **outside** cwd → ask. Policy (`config.approval_policy`) tunes the
  command branch: `auto`/`auto-edit`/`on-failure` auto-approve commands, `never` rejects
  anything not explicitly safe.
- `ToolRegistry.invoke` builds the `ApprovalContext` (extracts `command` for `shell`,
  `path`/`file_path` for writes), calls `check_approval`, and on `NEEDS_CONFIRMATION` asks via
  `request_confirmation` → the async confirmation callback. `REJECTED`/denied returns an error
  `ToolResult` the model can read and react to.
- **Port-and-fix**: the reference dropped a command's `NEEDS_CONFIRMATION` and silently
  auto-approved unknown commands; OpenDev tracks a `needs_confirmation` flag so it can't be lost.
  Also fixed the reference's `ApprovalPolicy.AUTO_EDIT = "auto-edut"` typo.
- **Approval ≠ hooks.** Approval is the *enforcement* seam (can block); hooks are the
  *observation* seam (can't). This split is deliberate.

### 13.4 Session & Checkpoint Persistence ([agent/persistence.py](file:///d:/Projects/OpenDev/agent/persistence.py))
- `SessionSnapshot` (dataclass, `to_dict`/`from_dict`) captures `session_id`, timestamps,
  `turn_count`, `messages`, and `total_usage`. `PersistenceManager` writes JSON under the
  platform data dir: `sessions/<id>.json` and `checkpoints/<id>_<timestamp>[_name].json`
  (best-effort `0o600`/`0o700` perms — a no-op on Windows).
- The conversation is snapshotted with `ContextManager.export_messages()` (all messages **except**
  the system prompt) and rebuilt with `import_messages()` (reconstructs `MessageItem`s and
  recomputes token counts). The system prompt is regenerated fresh on the new session.
- Resume/restore constructs a **new** `Session`, `await initialize()`s it, re-attaches the
  approval callback, imports the messages, restores ids/usage, then swaps `agent.session` and
  tears down the old session's client + MCP.
- **Sessions vs. checkpoints**: same snapshot format; sessions are keyed by session id (one file,
  overwritten), checkpoints are timestamp-suffixed (many, immutable). **Conversation state only**
  — restoring does *not* revert file edits (no git/fs snapshot). Fixed the reference's undefined
  `checkpoint_id` bug and added the missing `/checkpoints` list command.

### 13.5 Hooks ([hooks/hook_system.py](file:///d:/Projects/OpenDev/hooks/hook_system.py))
- Five triggers — `before_agent`, `after_agent`, `before_tool`, `after_tool`, `on_error` — run
  matching hooks as subprocesses (`asyncio.create_subprocess_shell`, with `asyncio.wait_for`
  timeout). Context is passed via env: `AI_AGENT_TRIGGER`, `AI_AGENT_CWD`, `AI_AGENT_TOOL_NAME`,
  `AI_AGENT_TOOL_PARAMS` (JSON), `AI_AGENT_TOOL_RESULT`, `AI_AGENT_USER_MESSAGE`,
  `AI_AGENT_RESPONSE`, `AI_AGENT_ERROR`.
- Config: `hooks_enabled = true` + `[[hooks]]` tables (`name`, `trigger`, `command` **or** inline
  `script`, `timeout_sec`, `enabled`). Parsed through the same `Config(**toml)` path as
  `mcp_servers`.
- Wiring: `Agent.run` fires before/after-agent and on_error; `ToolRegistry.invoke` fires
  before/after-tool. `HookSystem` early-returns when no hook matches a trigger (zero overhead
  when unused).
- **Fire-and-forget**: hooks observe and react (format-on-write, run tests after a turn, audit
  logging, notifications, pre-mutation backups) but **cannot veto** a tool — that's approval's job.
- **Windows adaptation**: `start_new_session`/`os.killpg` are guarded behind
  `sys.platform != "win32"`; inline scripts are written as `.cmd` on Windows, `.sh` (with a
  shebang, `chmod 755`) elsewhere; `tool_result` is read via `result.output or result.error`
  (OpenDev has no `to_model_output`).

### 13.6 TUI Slash Commands ([main.py](file:///d:/Projects/OpenDev/main.py) `_handle_command`)
- Router handles `/help /tools /mcp /clear /compact /context /stats /model /approval /config`
  and persistence commands `/save /sessions /resume /checkpoint /checkpoints /restore`. `/help`
  lists only wired commands; `SLASH_HINTS` shows a short subset in the footer as a reminder.
- Renderers (`show_help`, `show_tools`, `show_stats`, `show_saved`, `show_mcp_servers`,
  `show_approval`, `show_compaction`, `show_loop`) all emit either into the Live transcript
  (`_add` + `_refresh`) when a TTY, or `console.print` otherwise, so commands work in pipes too.

---

## 14. Testing Strategy

There is no `pytest` dependency; tests are **self-contained assertion scripts** under `test/`,
each of which resolves the repo root from `__file__`, `chdir`s there, prints `PASS`/`FAIL`
lines and a summary, and exits non-zero on any failure. `python test/run_all.py` runs all 15
suites (**~273 checks**).

| Area | Suite | Notes |
|---|---|---|
| Command safety | `test_safety.py` | dangerous/safe/neutral classification |
| Paths & text | `test_utils.py` | resolve_path, is_binary_file, count/truncate |
| Event schema | `test_client.py` | `TokenUsage.__add__`, arg parsing, `StreamEvent` |
| Config | `test_config.py` | validators, merge, layered `load_config`, `validate()` |
| Context | `test_context.py` | message accumulation, OpenAI-shaped `get_messages` |
| Registry | `test_registry.py` | register/filter/validate/dispatch |
| Built-in tools | `test_tools.py` | each tool's `execute()` against a temp dir |
| Subagents | `test_subagents.py` | frontmatter parse, project-overrides-global, defaults |
| Discovery | `test_discovery.py` | real tool, skip/broken/collision cases |
| Compaction/loop | `test_phase1.py` | thresholds, prune, summary collapse, cycle detection |
| Approval | `test_phase2.py` | decision logic (all policies) + `invoke` gate |
| Commands/approval UI | `test_phase2_ui.py` | router + approval future (allow/deny) |
| Persistence | `test_phase3.py` | export/import + full `/save`→`/resume` |
| Hooks | `test_phase4.py` | five triggers, env vars, scripts, enable/disable |
| MCP (integration) | `test_mcp.py` | dummy stdio server: connect→register→invoke→shutdown |

**Techniques worth citing**: fake `LLMClient` (an async generator yielding a canned
`MESSAGE_COMPLETE`) to test compaction without the network; monkeypatching `get_data_dir` /
`get_config_dir` to redirect persistence, memory, and global-agent lookups to temp dirs; a real
in-process `fastmcp` server (`test/mcp_dummy_server.py`) for the MCP round-trip; and forcing
`token_count` on messages to make pruning-threshold tests deterministic without huge inputs.

---

## 15. Interview Cheat-Sheet — Key Design Decisions & Likely Questions

**One-liners you should be able to defend:**
- *Unified streaming contract* — `chat_completion` always returns `AsyncGenerator[StreamEvent]`
  so callers never branch on `stream`. New output kinds become new `EventType`s, not new return
  types.
- *Two event vocabularies* — low-level `StreamEvent` (client↔session) vs. high-level `AgentEvent`
  (agent↔UI). The UI never sees provider JSON.
- *Retry with stream continuation* — on a mid-stream failure, append the partial assistant text
  and resume, rather than restarting (which would duplicate output).
- *Two-phase `Session` init* — sync `__init__` + async `initialize()` because the system prompt
  must enumerate MCP + discovered tools that only exist after async setup.
- *Cross-cutting concerns in `invoke`* — approval + hooks are optional kwargs on
  `ToolRegistry.invoke`, so they're backward-compatible and sub-agents inherit them.
- *Four loop guardrails* — `max_turns` (hard cap), `LoopDetector` (semantic non-progress),
  compaction (context overflow), pruning (tool-output bloat).
- *Approval vs. hooks* — approval *enforces* (can block); hooks *observe* (can't).
- *Sub-agent = a Tool* — recursion via `SubAgent(Tool)` spawning a child `Agent` with its own
  `allowed_tools`/`max_turns`/timeout and an isolated context.
- *MCP tool namespacing* — `server__tool` to avoid collisions; discovery uses hash-suffixed
  module names for the same reason.

**Likely questions & short answers:**
- *How do you stop the agent looping forever?* Four layers (above); the hard `max_turns` cap
  guarantees termination even if detection misses.
- *What happens when context fills up?* `needs_compression()` at 80% → LLM summary replaces
  history; independently, `prune_tool_outputs()` clears old tool dumps each turn.
- *How does approval interact with the non-blocking TUI?* Async callback + `asyncio.Future`
  resolved by the input loop, since the reader thread owns the keyboard (can't call `input()`).
- *Can a user extend the agent without touching core code?* Yes — three seams: custom tools
  (`.opendev/tools/*.py`), custom sub-agents (`.opendev/agents/*.md`), MCP servers, and hooks.
- *What does a checkpoint restore — and not?* Conversation state (messages/usage/turns); **not**
  files on disk. Undo of edits would need a git/fs snapshot (out of scope).
- *Why regex (not substring) for dangerous commands?* To resist evasion via flag reordering /
  extra whitespace (e.g. `rm  -fr  /`); patterns are precompiled and also matched against a
  whitespace-stripped variant for fork bombs.

**Known limitations (be honest about scope):**
- Hooks can't veto a call; the approval panel shows the path but not yet a full edit **diff**;
  checkpoints don't snapshot the filesystem; `llm_client` retry/streaming has no mocked unit test
  (only the higher layers are covered); the "Feedback loop" FeatureList item is not implemented.
