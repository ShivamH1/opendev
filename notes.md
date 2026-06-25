# Notes (Concise Version)

## 1. Python `@dataclass` vs `Enum`

- **The Problem:** Don't apply `@dataclass` to an `Enum` class.
- **Why?**
  - **`Enum`**: A fixed set of constants. Managed by `EnumMeta` which controls member instantiation and values.
  - **`@dataclass`**: Generates boilerplate methods (`__init__`, `__repr__`) for data storage.
  - **Conflict**: The enum metaclass conflicts with the dataclass generation process.
- **Takeaway:** Use `Enum` for static categories (e.g., event types) and `@dataclass` for data transfer objects (e.g., payloads).

---

## 2. Operator Overloading (`__add__`)

- **Concept:** Overloading Python's `+` operator via `__add__` on the `TokenUsage` class.
- **Why?**
  - **Readability**: Allows clean code like `total_usage = chunk1_usage + chunk2_usage`.
  - **Encapsulation**: Keeps math logic inside the data model instead of scattering it in client loops.

---

## 3. Streaming vs. Non-Streaming Response Handling

- **Streaming (`stream=True`)**:
  - Emits multiple partial `StreamEvent`s of type `TEXT_DELTA` as tokens arrive from the provider.
  - Emits a final `StreamEvent` of type `MESSAGE_COMPLETE` containing completion details (e.g., `finish_reason`, `usage`).
- **Non-Streaming (`stream=False`)**:
  - Performs a single API call, blocks until completion, and yields a single `StreamEvent` of type `MESSAGE_COMPLETE` containing the full message content and token usage.

---

## 4. Why We Need `AsyncGenerator`, `StreamEvent`, and `TokenUsage`

- **`AsyncGenerator[StreamEvent, None]`**:
  - **Why**: Allows yielding events asynchronously. Callers consume both streaming and non-streaming APIs using one unified, non-blocking interface (`async for event in completion`).
- **`StreamEvent`**:
  - **Why**: A unified "envelope" type. Standardizes the output structure (containing `type`, `text_delta`, `error`, `usage`, `finish_reason`) regardless of whether the provider is streaming or not.
- **`TokenUsage`**:
  - **Why**: A structured object representing input, output, cached, and total tokens. Prevents dictionary lookup errors and allows easy aggregation (via `__add__`).
- **`TextDelta`**:
  - **Why**: Specifically represents chunked textual updates. Separating this makes it clear when the event contains raw text chunks vs. metadata.

---

## 5. Separating Types into `response.py`

- **Why separate schemas from client logic (`llm_client.py`)?**
  - **Separation of Concerns**: Decouples network/vendor integration from the data structures. We can swap OpenAI for another provider without changing the event structures.
  - **Strong Typing**: Enables IDE autocompletion and static verification.
  - **Classmethods as Factory Constructors**: Creating dedicated constructor helpers (e.g., `StreamEvent.stream_error(error)`) encapsulates instantiation logic for specific states. This ensures DRY code and prevents bugs from manual initialization of common states (like error types) across different parts of the application.

---

## 6. Python Advanced Typing & Lifecycle Details

- **`from __future__ import annotations`**:
  - **Why**: Postpones evaluation of type annotations. Enables class methods (like `__add__`) to reference their own class type (`TokenUsage`) before the class definition is complete (avoids name resolution errors).
- **`__str__` in `TextDelta`**:
  - **Why**: Overriding `__str__` allows casting the object to a string (`str(text_delta)`) or printing it directly, yielding only the actual content string.
- **Connection Lifecycle Management (`close` method)**:
  - **Why**: Under the hood, `AsyncOpenAI` maintains a connection pool (HTTP client). The `close()` method cleanly shuts down these active sockets, preventing connection leakage and warnings during application shutdown.
- **Generator Cleanup & `GeneratorExit`**:
  - **Why**: Wrapping generator logic in `try...finally` guarantees that memory cleanup (e.g., clearing accumulated strings/lists) runs even if the caller breaks out of the loop early. When a loop is broken early, Python raises `GeneratorExit` inside the generator frame, which triggers the `finally` block.
- **Asynchronous Context Managers (`__aenter__` and `__aexit__`)**:
  - **Why**: Used to manage async setup/teardown (like closing client connections automatically).
  - **Protocol**: `__aexit__` **must** accept 4 arguments: `self`, `exc_type`, `exc_val`, and `exc_tb` to handle exceptions occurring inside the `async with` block. Omitting them causes a `TypeError` on exit.

---

## 7. Intelligent Retry & Continuation in Asynchronous Streams

- **The Problem:**
  - Retrying a stream from scratch mid-way duplicates previously yielded text.
  - Simply failing/aborting mid-way leaves the user with an incomplete response.
- **Our Hybrid Continuation Solution:**
  - **No prior yield:** If the initial request fails, safe to retry using the original messages.
  - **Mid-stream failure:** Accumulate yielded text (`accumulated_text`). Upon a retryable error, construct the retry request by appending the partial text as an `assistant` message to the request history:
    ```python
    current_messages = list(messages) + [{"role": "assistant", "content": accumulated_text}]
    ```
- **Takeaway:** By combining pre-fill injection with stateful tracking of yields, we achieve the best of both worlds: complete responses without duplicate output or broken rendering.

---

## 8. Agent Event System & Layered Architecture

- **Concept:** Decoupling raw LLM streaming events (`StreamEvent`) from agent-level events (`AgentEvent`).
- **Why?**
  - **Abstraction**: The agent loop yields high-level states (e.g., `AGENT_START`, `AGENT_END`, `AGENT_ERROR`, `TEXT_COMPLETE`) instead of exposing raw provider-specific completion chunks.
  - **Flexibility**: Allows adding future agent phases (e.g., tool execution, subagent delegation) without modifying the terminal rendering code.
- **`AgentEvent` Design Pattern**:
  - **Generic Schema**: Uses a single `@dataclass` with a `type` and a generic `data: dict` payload, rather than creating separate subclass objects. This simplifies serialization and client parsing.
  - **Factory Classmethods**: Implements clean constructors (`agent_start`, `agent_end`, `agent_error`, `text_delta`) to guarantee structured and validated dictionaries in the `data` payload.
- **TUI & CLI Separation**:
  - **TUI (Terminal User Interface)**: Encapsulates all console aesthetics (drawing rule lines, headers, colored labels, and raw token print flows).
  - **Rich Theme Customization**: Custom color palettes and formatting rules (e.g., `[error]`, `[warning]`, `[assistant]`, `[border]`) are centralized in a single `AGENT_THEME` object. This makes UI customization and dark/light mode switches trivial without touching operational logic.

---

## 9. Conversation History & Context Management (`ContextManager`)

- **Concept:** Encapsulating stateful chat history in a dedicated `ContextManager`.
- **Why?**
  - **Decoupling**: Separates raw history tracking from the `Agent`'s business/decision-making logic.
  - **Payload Formatting**: Formats a clean list of message dicts (injecting system prompt at the beginning) for model input.
  - **Token Tracking**: Pairs each message with its token count upon insertion for precise tracking.

---

## 10. Local Token Counting (`tiktoken`)

- **Concept:** Measuring prompt/completion length locally using `tiktoken`.
- **Why?**
  - **Context-Window Guarding**: Essential for truncating or summarizing history when approaching context limits.
  - **Robust Fallbacks**: Resolves model encoding dynamically (e.g. falling back to `cl100k_base` or character-based heuristics if the network/model resolution fails).
- **Takeaway:** Avoids redundant API calls and preserves context limits client-side.

---

## 11. Dynamic System Prompt Generation

- **Concept:** Dynamically building the system prompt from modular components (identity, operational rules, security instructions).
- **Why?**
  - **Maintainability**: Breaking down massive system prompts into clean helper functions prevents monolithic configuration files.
  - **Context Injection**: Allows dynamic runtime variables (like OS, directory, time) to be easily injected into specific system instructions.
