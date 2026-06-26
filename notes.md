# OpenDev Architecture & Design Notes

This document provides a detailed breakdown of the OpenDev agent architecture, detailing the interactions between the LLM client, context manager, tool registry, and the iterative agent loop.

---

## 1. High-Level Architecture Overview

The system is decoupled into logical layers to isolate networking, state, execution, and UI rendering:

```mermaid
graph TD
    CLI[main.py CLI / TUI] <--> |Yields AgentEvents| Agent[agent.py Agent]
    Agent <--> |Messages & Tool Results| Context[manager.py ContextManager]
    Agent <--> |Schemas & Execute| Registry[registry.py ToolRegistry]
    Agent --> |chat_completion| Client[llm_client.py LLMClient]
    Client <--> |Unified StreamEvents| Agent
    Registry --> |Execute| Builtins[tools/builtin/ read_file, etc.]
```

- **TUI/CLI Layer (`main.py`, `ui/tui.py`)**: Responsible for presenting colored console output. It consumes high-level `AgentEvent` objects and is entirely agnostic of the underlying LLM schemas, JSON parsing, or network calls.
- **Agent Layer (`agent.py`)**: The central coordinator. It runs the main lifecycle loop, translates low-level network packets to high-level events, executes tool invocations, and updates the conversation history.
- **LLM Client Layer (`client/llm_client.py`, `client/response.py`)**: Manages the API connection pool, enforces unified streaming contracts, parses incoming raw delta tokens, statefully accumulates streaming tool arguments, and handles request retries.
- **Context Layer (`context/manager.py`)**: Stateful store for conversation history, system prompts, and token counts.
- **Tool Registry Layer (`tools/registry.py`, `tools/base.py`)**: Discovers, registers, validates, and runs python tools safely, converting their schemas to the structure expected by the OpenAI API.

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

1. **Query LLM**: Call `chat_completion` using the current conversation history.
2. **Accumulate Events**:
   - Stream `TEXT_DELTA` (answering text) or `TOOL_CALL_START` / `TOOL_CALL_DELTA` (arguments) to the UI.
   - Accumulate any completed `ToolCall`s in a local list.
3. **Save History**: Once completion finishes, record the assistant message (along with any tool calls) in the `ContextManager`.
4. **Exit Check**: If no tool calls were requested in this turn, the conversation is finished. Break the loop.
5. **Tool Execution**:
   - For each requested tool call, run `tool_registry.invoke(name, arguments, cwd)`.
   - Record the outcome in `ContextManager` as a `"role": "tool"` message containing the matching `tool_call_id`.
6. **Recurse**: Loop back to step 1. The next completion call will contain the tool results, allowing the LLM to inspect the output and either call another tool or generate its final response.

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
