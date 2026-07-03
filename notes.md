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
    Registry --> |Execute| Builtins[tools/builtin/ read_file, etc.]
    Registry --> |Execute| SubAgent[subagents/subagents.py SubAgent]
    SubAgent --> |Spawns & Runs| Agent
    Builtins --> |Verify Command| Safety[safety/commands.py Safety]
    Context --> |get_system_prompt| Prompts[prompts/system.py PromptManager]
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
- **Safety Layer (`safety/`)**: Centrally detects destructive or host-endangering shell commands using precompiled regular expressions (avoiding basic substring evasion like flag reordering or extra spaces).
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
To enable this behavior, the `_agentic_loop()` uses a stateful `while True:` structure:

1. **Increment Turn**: Increment the session's turn count and update the update timestamp (`session.increment_count()`).
2. **Query LLM**: Call `chat_completion` using the session's context manager.
3. **Accumulate Events**:
   - Stream `TEXT_DELTA` (answering text) or `TOOL_CALL_START` / `TOOL_CALL_DELTA` (arguments) to the UI.
   - Accumulate any completed `ToolCall`s in a local list.
4. **Save History**: Once completion finishes, record the assistant message (along with any tool calls) in the `session.context_manager`.
5. **Exit Check**: If no tool calls were requested in this turn, the conversation is finished. Break the loop.
6. **Tool Execution**:
   - For each requested tool call, run `session.tool_registry.invoke(name, arguments, cwd)`.
   - Record the outcome in `session.context_manager` as a `"role": "tool"` message containing the matching `tool_call_id`.
7. **Recurse**: Loop back to step 1. The next completion call will contain the tool results, allowing the LLM to inspect the output and either call another tool or generate its final response.

### Interactive CLI Loop ([main.py](file:///d:/Projects/OpenDev/main.py))
To allow users to carry out multi-turn conversations with the agent interactively in the terminal, the `run_interactive()` loop supports concurrent input reading and sequential command execution:
- **TTY Concurrency Loop (`_interactive_tty()`)**: Decouples terminal input reading from processing using an asynchronous queue (`_msg_queue`). A background reader processes input events so the user can queue subsequent messages while the agent or a sub-agent is actively running.
- **Plain Mode Fallback (`_interactive_plain()`)**: A sequential fallback mode for non-TTY pipelines (e.g. CI environments, stdin redirection) that runs synchronously.
- **Command & Interrupt Handling**:
  - Exit requests via `/exit` or `/quit` or `Ctrl+D` (EOF) terminate the session cleanly.
  - A single `Ctrl+C` interrupt cancels the currently running task, drains any queued inputs (`_drain_queue()`), and keeps the interactive session alive.
  - If no task is active, a single `Ctrl+C` arms the exit notice, and a second `Ctrl+C` exits immediately.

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
- **Solution**: Define a static `MAX_ITERATIONS = 25` limit inside `Agent`. Track the iteration count and yield an `agent_error` if it is exceeded, preventing runaway execution cost and API rate limit exhaustion.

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
- **`ToolDiscoveryManager`**: Instantiated during session startup (`Session.__init__`), it discovers and loads Python files containing subclasses of `Tool`.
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
