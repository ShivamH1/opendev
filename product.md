# OpenDev — Product & Engineering Plan

> **Document type:** Product design + phased delivery plan
> **Author perspective:** Product Engineer (build-from-scratch planning exercise)
> **Status:** Living document — this is how I would plan OpenDev if I were starting on day zero,
> with nothing but an empty repo and the intent to ship an agentic coding CLI.

---

## Table of contents

**Part I — Product definition**
1. [Problem statement & vision](#1-problem-statement--vision)
2. [Users, personas & jobs-to-be-done](#2-users-personas--jobs-to-be-done)
3. [Competitive landscape & differentiation](#3-competitive-landscape--differentiation)
4. [Product principles](#4-product-principles)
5. [Explicit non-goals](#5-explicit-non-goals)
6. [Success metrics](#6-success-metrics)
7. [Risk register](#7-risk-register)

**Part II — Architecture blueprint**
8. [Layer map & dependency rules](#8-layer-map--dependency-rules)
9. [The five load-bearing contracts](#9-the-five-load-bearing-contracts)
10. [Data & control flow](#10-data--control-flow)
11. [Invariants that must never break](#11-invariants-that-must-never-break)

**Part III — Phased delivery plan**
- [Phase 0 — Foundations & product framing](#phase-0--foundations--product-framing)
- [Phase 1 — LLM transport layer](#phase-1--llm-transport-layer)
- [Phase 2 — Configuration system](#phase-2--configuration-system)
- [Phase 3 — Tool framework & the first tools](#phase-3--tool-framework--the-first-tools)
- [Phase 4 — The agentic loop](#phase-4--the-agentic-loop)
- [Phase 5 — Safety, approvals & the trust model](#phase-5--safety-approvals--the-trust-model)
- [Phase 6 — Context management](#phase-6--context-management)
- [Phase 7 — The terminal UI](#phase-7--the-terminal-ui)
- [Phase 8 — Extensibility surfaces](#phase-8--extensibility-surfaces)
- [Phase 9 — Persistence & session lifecycle](#phase-9--persistence--session-lifecycle)
- [Phase 10 — Hooks & workflow automation](#phase-10--hooks--workflow-automation)
- [Phase 11 — Quality, testing & observability](#phase-11--quality-testing--observability)
- [Phase 12 — Packaging, docs & launch](#phase-12--packaging-docs--launch)
- [Phase 13 — Post-v1 roadmap](#phase-13--post-v1-roadmap)

**Part IV — Appendices**
- [A. Sequencing rationale](#appendix-a--sequencing-rationale)
- [B. Decision log (ADR seeds)](#appendix-b--decision-log-adr-seeds)
- [C. Target repository layout](#appendix-c--target-repository-layout)
- [D. Glossary](#appendix-d--glossary)

---

# Part I — Product definition

## 1. Problem statement & vision

### The problem

A developer working in a terminal has a request that spans many small mechanical steps:
*"refactor the auth module and run the tests."* Today they either do it by hand, or they
paste code into a chat window and paste the answer back. Both are slow, and both break the
moment the task needs to **read a file they didn't think to paste**, **run a command and
react to its output**, or **iterate more than once**.

The chat-window model fails because it has no *agency*: it cannot act, observe, and
re-plan. The gap is not model quality — it is the absence of a **loop** that gives a model
tools, feeds results back, and keeps going until the job is done.

### The vision

> **OpenDev is a coding agent that lives in your terminal, works in your repo, and is
> yours to extend.**

Three commitments derive from that sentence, and they drive nearly every decision below:

| Commitment | What it means concretely |
| --- | --- |
| **In your terminal** | No IDE dependency, no browser, no daemon. `python main.py` in a repo and you are working. The TUI must never block your keyboard. |
| **In your repo** | It reads and writes real files, runs real commands, and its output is a real diff. Not a suggestion engine — a participant. |
| **Yours to extend** | Model-agnostic (any OpenAI-compatible endpoint), tool-extensible (drop a file in `.opendev/tools/`), and protocol-open (MCP). No vendor lock-in at any seam. |

### The one-line positioning

*An open, provider-neutral agentic coding CLI with a first-class extension model — the
parts you'd otherwise have to fork someone else's agent to change are configuration here.*

---

## 2. Users, personas & jobs-to-be-done

### Primary persona — "Maya", the terminal-native senior engineer

- Lives in tmux + nvim. Has strong opinions about her toolchain.
- Wants the agent to do the mechanical 80% (find the callers, rename them, run the tests)
  while she keeps judgment over the 20%.
- **Will abandon the product** if it edits files she didn't expect, if it's slow to first
  token, or if it can't be pointed at her own model endpoint.

**JTBD:** *When I have a multi-file mechanical change, I want to describe it once and
review a diff, so that I don't spend an hour on find-and-replace archaeology.*

### Secondary persona — "Dev", the tinkerer / agent builder

- Came for the agent, stayed for the architecture. Wants to add a tool for his internal
  deploy system and a sub-agent that reviews migrations.
- Judges the product by *how little of the core he has to touch* to add something.

**JTBD:** *When my workflow needs a capability the agent doesn't ship with, I want to add
it in one file without forking, so that the agent grows with my stack.*

### Tertiary persona — "Priya", the platform/DevEx lead

- Evaluating whether a team of 30 can use this. Cares about: what can it destroy, what
  does it send over the wire, can I set org-wide policy, can I audit it.

**JTBD:** *When I roll an agent out to my team, I want enforceable safety policy and a
readable audit trail, so that I can say yes without owning the blast radius.*

### The anti-persona (who this is explicitly not for)

The developer who wants a fully autonomous "build me an app" button and does not intend to
review the output. Every safety and UX decision below assumes **a human in the loop who
reads diffs**. Designing for the anti-persona would force us to over-invest in sandboxing
and under-invest in transparency — the opposite of our bet.

---

## 3. Competitive landscape & differentiation

| Category | Examples | Their strength | Our wedge |
| --- | --- | --- | --- |
| Vendor CLIs | Claude Code, Codex CLI, Gemini CLI | Deep model integration, polish | We are provider-neutral: point `BASE_URL` anywhere, including local models |
| IDE copilots | Cursor, Copilot Workspace | Rich UI, inline edits | We are terminal-native, scriptable, SSH-friendly, no editor lock-in |
| Agent frameworks | LangChain, CrewAI, AutoGen | Library flexibility | We are a *product*, not a kit — batteries included, opinionated loop |
| Autonomous agents | Devin-class | Long-horizon autonomy | We optimize the human-in-the-loop path: fast turns, visible diffs, approvals |

**The defensible position:** the intersection of *provider-neutral*, *terminal-native*, and
*extensible in four independent seams* is currently unoccupied. That intersection is the
product. Any feature that weakens one of those three should be viewed with suspicion.

---

## 4. Product principles

These are tie-breakers. When two designs are otherwise equal, the one that better serves a
higher-numbered principle wins.

1. **The loop is the product.** Everything else — UI, tools, config — exists to make the
   observe→act→observe cycle faster and more trustworthy. Never let a subsystem compromise
   loop correctness for its own convenience.
2. **One interface per concept.** Streaming and non-streaming responses are one type.
   Built-in, discovered, MCP, and sub-agent tools are one type. New capability = new
   *variant* of an existing contract, not a new parallel path. This is the single highest-leverage
   architectural rule in the document.
3. **The user is never surprised by a write.** Reads are free; mutations are visible and,
   by default, gated. Surprise is the failure mode that loses the user permanently.
4. **Extension without modification.** Four seams — custom tools, sub-agents, MCP servers,
   hooks — must each work without editing a core file. If adding a capability requires a
   core edit, the seam is wrong.
5. **Degrade, never crash.** A failed tool, a rate limit, a dead MCP server, a truncated
   stream: each becomes an event the agent can reason about, not a traceback that kills the
   session. The agent should be able to *read its own errors*.
6. **Local-first and private by default.** No telemetry, no cloud state. Credentials live in
   the environment and are stripped from subprocess environments.
7. **Latency is a feature.** Time-to-first-token and keyboard responsiveness are treated as
   correctness requirements, not polish.

---

## 5. Explicit non-goals

Writing these down early is what keeps a v1 shippable.

| Non-goal | Why | Revisit when |
| --- | --- | --- |
| Filesystem sandboxing / containerization | Massive scope; the approval gate covers the realistic threat model for a local dev tool | Team/enterprise adoption (Phase 13) |
| Filesystem checkpoint & rollback | Git already does this well; conversation-only checkpoints are honest and cheap | Users report losing work despite git |
| Multi-user / server mode | Contradicts "local-first"; different product | Never, without a separate product decision |
| Fine-tuning / model hosting | We are a client. Provider-neutrality is the point | Never |
| GUI or web UI | Contradicts "terminal-native" | Never (a separate product could wrap the core) |
| Automatic PR creation / git write operations | Git actions belong to the human; the `shell` tool covers it if they want | Post-v1, behind explicit opt-in |

**Non-goal discipline:** each of these should be answerable in one sentence when a user
asks "why doesn't it…". If a non-goal starts costing us the primary persona, it gets
re-litigated as a formal scope change — not quietly built.

---

## 6. Success metrics

### North star

**Weekly Completed Agent Tasks per Active User (WCAT)** — a task counts when the user sends
a prompt and the resulting turn ends without cancellation, error, or turn-limit exhaustion.
It captures usage *and* quality in a single number: a bad agent gets cancelled.

### Supporting metrics (measured locally / opt-in; see privacy note)

| Layer | Metric | v1 target | Why it matters |
| --- | --- | --- | --- |
| Performance | Time to first token | < 1.5 s p50 | Perceived responsiveness |
| Performance | TUI input latency while streaming | < 50 ms p99 | The non-blocking promise |
| Correctness | Turns per completed task | < 8 p50 | Loop efficiency; rising = model or prompt regression |
| Correctness | Tool error rate | < 5% | Schema and prompt quality |
| Correctness | Loop-detector trigger rate | < 2% of turns | If high, the loop-breaker prompt is masking a real problem |
| Safety | Unintended-write reports | 0 | The trust metric. Any non-zero is a P0 |
| Safety | Approval prompt fatigue (denials / prompts) | < 10% | High denials = the policy defaults are wrong |
| Context | Compaction events per session | < 1 p50 | Compaction is lossy; frequent = pruning is too weak |
| Extensibility | % of active users with ≥1 custom tool/agent/MCP server | > 25% | Validates the whole extensibility bet |
| Adoption | D7 / D30 retention | 40% / 25% | Terminal tools retain hard or not at all |

> **Privacy note:** OpenDev collects nothing by default (Principle 6). These metrics come
> from an explicitly opt-in local stats file (`/stats`) plus qualitative channels (issues,
> Discord, user interviews). We accept weaker measurement in exchange for trust — that is a
> deliberate product trade, not an oversight.

### Quality bar for "v1 is done"

- A cold user can go from `git clone` to a completed multi-file refactor in under 5 minutes.
- A 30-turn session with 50+ tool calls never corrupts conversation state.
- Every mutating action is either approved, auto-approved by explicit policy, or blocked.
- Adding a custom tool requires touching exactly one new file.

---

## 7. Risk register

| # | Risk | Likelihood | Impact | Mitigation | Owning phase |
| --- | --- | --- | --- | --- | --- |
| R1 | Provider API drift breaks streaming/tool-call parsing | High | High | All vendor contact isolated in one module behind our own event schema; contract tests with recorded fixtures | 1 |
| R2 | Model destroys user work via `shell` or `write_file` | Medium | Critical | Deny-list + approval gate + path-scoped confirmation + diff preview | 5 |
| R3 | Context overflow mid-task loses the plan | High | High | Usage-driven compaction at 80% + tool-output pruning that protects recent turns | 6 |
| R4 | Model loops on the same failing action, burning tokens | High | Medium | Action-signature loop detector + injected loop-breaker prompt + `max_turns` ceiling | 4, 6 |
| R5 | Interrupted turn leaves orphan `tool_calls`, so every later request 400s | High | High | Explicit interrupt reconciliation with synthetic tool results | 4 |
| R6 | A hanging MCP server blocks startup | Medium | Medium | Per-server timeout, non-fatal failure, degraded-mode status in the UI | 8 |
| R7 | Streaming retry duplicates already-emitted text | Medium | Medium | Accumulate emitted text; on retry append it as an assistant message so the model continues | 1 |
| R8 | Extension seams leak: a custom tool bypasses approval | Medium | High | Approval and hooks live inside `ToolRegistry.invoke`, so *every* caller inherits them | 3, 5 |
| R9 | Credentials leak into subprocess environments | Medium | High | `ShellEnvironmentPolicy` strips `*KEY*`/`*TOKEN*`/`*SECRET*`/`*PASSWORD*` by default | 2, 5 |
| R10 | Scope creep delays v1 indefinitely | High | High | Documented non-goals + phase exit criteria as hard gates | All |
| R11 | Tool schemas confuse the model → high tool-error rate | Medium | Medium | Pydantic schemas with per-field descriptions; treat descriptions as prompt engineering | 3 |
| R12 | Sub-agents inherit parent context and blow the budget | Medium | Medium | Sub-agents get isolated context and return only a summary | 8 |

---

# Part II — Architecture blueprint

## 8. Layer map & dependency rules

```
┌──────────────────────────────────────────────────────────────────────┐
│  ui/          Rich TUI · rendering · input loop · slash commands     │
├──────────────────────────────────────────────────────────────────────┤
│  agent/       Agent loop · Session · AgentEvent · persistence        │
├───────────────┬───────────────┬──────────────┬───────────────────────┤
│  context/     │  tools/       │  safety/     │  hooks/  subagents/   │
│  manager      │  base         │  commands    │  hook_system          │
│  compaction   │  registry     │  approval    │  loader               │
│  loop_detector│  discovery    │              │                       │
│               │  builtin/ mcp/│              │                       │
├───────────────┴───────────────┴──────────────┴───────────────────────┤
│  client/      LLMClient (vendor I/O) · response.py (typed events)    │
├──────────────────────────────────────────────────────────────────────┤
│  config/      Pydantic Config · layered loader     utils/  prompts/  │
└──────────────────────────────────────────────────────────────────────┘
```

### Dependency rules (enforced by review, ideally by an import-lint check)

1. **Dependencies point downward only.** `ui` → `agent` → subsystems → `client` → `config`.
   No upward imports, ever.
2. **`client/response.py` has zero I/O and zero vendor imports.** It is the schema everyone
   agrees on. `client/llm_client.py` is the *only* module that imports the vendor SDK.
3. **`config` imports nothing from the app.** It is a leaf.
4. **`tools/base.py` is a leaf too** (except a `TYPE_CHECKING`-only import of `Config`).
   Tools depend on the base; the base depends on nothing.
5. **The agent loop never touches a vendor type.** It consumes our event enum only.
6. **Everything crossing the tool boundary goes through `ToolRegistry.invoke`.** No
   exceptions — that call site is where validation, approval, hooks, and truncation live.

**Why this matters:** R1 (provider drift) and R8 (seam leaks) are both *contained* by these
rules. A vendor change touches one file. A new tool source cannot bypass safety. The rules
are the mitigation.

---

## 9. The five load-bearing contracts

These are the interfaces to design *first* and change *last*. Everything else is
replaceable.

### Contract 1 — The unified streaming envelope

```python
async def chat_completion(
    messages: list[dict],
    tools: list[dict] | None = None,
    stream: bool = True,
) -> AsyncGenerator[StreamEvent, None]
```

**Rule:** returns an async generator *regardless of `stream`*. Callers always write the
same loop:

```python
async for event in client.chat_completion(messages, stream=...):
    ...
```

- `stream=True` → many `TEXT_DELTA` / `TOOL_CALL_*` events, then one `MESSAGE_COMPLETE`
  carrying `finish_reason` + `usage`.
- `stream=False` → exactly one `MESSAGE_COMPLETE` with the full content and usage.

`StreamEvent` is a single envelope type with a `StreamEventType` enum discriminator
(`TEXT_DELTA`, `TOOL_CALL_START`, `TOOL_CALL_DELTA`, `TOOL_CALL_COMPLETE`,
`MESSAGE_COMPLETE`, `ERROR`) and optional payload fields.

**Extension rule (Principle 2):** a new kind of model output — reasoning traces, citations,
images — becomes a *new enum member plus an optional field*, never a new return type. This
is what keeps the loop from sprouting parallel code paths as the ecosystem evolves.

### Contract 2 — The tool interface

```python
class Tool(abc.ABC):
    name: str
    description: str
    kind: ToolKind                              # READ | WRITE | SHELL | NETWORK | MEMORY | MCP
    schema: type[BaseModel] | dict              # Pydantic model preferred
    async def execute(self, invocation: ToolInvocation) -> ToolResult: ...
```

`ToolResult` carries `success`, `output`, `error`, `metadata`, `truncated`, an optional
`FileDiff`, and an optional `exit_code`.

**Why `kind` exists:** it is the input to the safety policy. `READ` is free; everything else
is mutating by default and routes through approval. Getting `kind` right on a new tool is
the single most important thing an extension author does.

**Why `FileDiff` is on the result, not printed by the tool:** the tool describes *what
changed*; the UI decides *how to show it* and the approval layer decides *whether to allow
it*. Separating those three lets us later add diff previews to approval prompts without
touching a single tool.

### Contract 3 — The agent event stream

```python
async def run(self, message: str) -> AsyncGenerator[AgentEvent, None]
```

`AgentEvent` is the UI's *only* view into the agent: `agent_start`, `text_delta`,
`text_complete`, `tool_call_start/delta/complete`, `tool_run_start/complete`, `compacting`,
`compacted`, `loop_detected`, `agent_error`, `agent_end`.

**Why:** the agent must be drivable headlessly (one-shot mode, tests, future integrations)
and by a TUI with identical semantics. An event stream is the only interface that satisfies
both without duplicated logic. It also makes the UI trivially testable — feed it a scripted
list of events.

### Contract 4 — The Session as composition root

`Session` owns exactly one of everything (client, registry, context manager, approval
manager, hook system, MCP manager, loop detector, compactor) and uses **two-phase
initialization**:

- `__init__` (sync) — construct managers. Cheap, no I/O, always succeeds.
- `async initialize()` — connect MCP servers, run tool discovery, **then** build the
  context manager and system prompt.

**Why two phases and why that order:** the system prompt must enumerate every available
tool. MCP and discovered tools aren't known until after I/O completes. Building the prompt
before the registry is populated is the single easiest way to ship an agent that "doesn't
know it has tools" — a bug that presents as model stupidity and costs days to diagnose.
The ordering is load-bearing; it deserves a comment in the code and a test.

### Contract 5 — The layered configuration resolution

Later layers override earlier ones:

```
1. Defaults (Pydantic field defaults)
2. System config     <user_config_dir>/opendev/config.toml
3. Project config    <cwd>/.opendev/config.toml
4. AGENTS.md         <cwd>/AGENTS.md  → developer_instructions
5. .env              credentials (API_KEY, BASE_URL, MODEL_NAME)
6. CLI flags         --cwd, --model, ...
```

`Config.validate()` returns a **list** of human-readable problems (never raises), so the CLI
can print all of them at once and exit — rather than making the user fix one at a time.

---

## 10. Data & control flow

### A single turn, end to end

```
User types  ──▶ TUI input loop (never blocks)
                 │
                 ▼
            Agent.run(message)
                 │  trigger_before_agent hook
                 ▼
            ┌── agentic loop (while True) ──────────────────────────┐
            │ 1. turn++ ; if turn > max_turns → error event, break  │
            │ 2. if context_manager.needs_compression():            │
            │       compact → replace_with_summary → emit events    │
            │ 3. client.chat_completion(messages, tools, stream)    │
            │       → TEXT_DELTA*    → yield to UI (live render)    │
            │       → TOOL_CALL_*    → accumulate                   │
            │       → MESSAGE_COMPLETE → accumulate usage           │
            │ 4. append assistant message (text + tool_calls)       │
            │ 5. if no tool_calls: prune ; break        ◀── EXIT     │
            │ 6. for each tool_call:                                │
            │       record signature in loop detector               │
            │       registry.invoke(...)  ── validate               │
            │                             ── before_tool hook       │
            │                             ── APPROVAL GATE          │
            │                             ── execute                │
            │                             ── truncate output        │
            │                             ── after_tool hook        │
            │       append tool result message                      │
            │ 7. if loop detected: inject loop-breaker prompt       │
            │ 8. prune stale tool outputs                           │
            └───────────────────────────────────────────────────────┘
                 │  trigger_after_agent hook
                 ▼
            agent_end(final_response, usage)
```

### Why the exit condition is "no tool calls"

The loop terminates when the model produces text without requesting a tool. That is the
model saying "I'm done." Everything else — `max_turns`, loop detection, cancellation — is a
*safety net around* that condition, not an alternative to it. Confusing the two produces
agents that stop early or never stop.

### Context assembly per request

```
[ system prompt: role + env + tool inventory + developer_instructions (AGENTS.md)
                 + user_instructions + persistent memory ]
[ ...conversation history (possibly a compaction summary + recent turns)... ]
[ tool result messages, older large ones pruned to a placeholder ]
```

---

## 11. Invariants that must never break

Violating any of these produces a bug that is *expensive to diagnose* because it presents as
model misbehavior rather than a crash. Each gets an explicit test.

| # | Invariant | Failure symptom if broken |
| --- | --- | --- |
| I1 | Every assistant message with `tool_calls` is followed by exactly one tool result per call id | API 400 on the *next* request; looks random |
| I2 | An interrupted turn is reconciled with synthetic tool results before the next turn | Same as I1, but only after the user hits Ctrl+C |
| I3 | The system prompt is built *after* all tool sources are registered | Agent "forgets" it has tools; looks like a dumb model |
| I4 | Retry after partial stream continues, never restarts | Duplicated paragraphs in output |
| I5 | Every tool invocation passes through `ToolRegistry.invoke` | Approval/hooks silently bypassed for some tool source |
| I6 | Compaction preserves the most recent turns verbatim | Agent loses the thread mid-task |
| I7 | Pruning never removes a tool result that is still in the protected recent window | Agent re-reads files it just read; turn count balloons |
| I8 | Tool output is truncated *before* entering history | One `cat` of a big file blows the whole window |
| I9 | The TUI input loop never awaits the agent | Keyboard freezes during streaming |
| I10 | Credentials are stripped from subprocess env unless explicitly allowed | Key leaks into a shell command's environment |

---

# Part III — Phased delivery plan

**Reading guide.** Each phase has: **Goal** · **Why here** (sequencing rationale) ·
**Steps** · **Deliverables** · **Exit criteria** (hard gate) · **Risks addressed** ·
**Rough effort**.

Effort is expressed in *engineer-weeks for one experienced engineer*, assuming full-time
focus. Treat them as relative weights, not commitments.

**Phase grouping:**
- **Phases 0–4 = the walking skeleton.** At the end of Phase 4 you have a real agent. This
  is the critical path; nothing here can be parallelized away.
- **Phases 5–7 = the product.** Safety, context, and UI turn a demo into something a person
  will use daily.
- **Phases 8–10 = the moat.** Extensibility is the differentiation.
- **Phases 11–12 = shippability.**

---

## Phase 0 — Foundations & product framing

**Goal:** Eliminate ambiguity about *what we're building and how we'll know it works*
before writing production code. Set up the repo so every later phase is cheap.

**Why here:** The most expensive bugs in an agent are architectural (contract sprawl,
bypassed safety). One week of framing prevents a month of rework. This phase also produces
the artifacts (`FeatureList`, HLD, workflow diagrams) that keep a solo builder honest.

### Steps

1. **Write the product one-pager.** Vision, primary persona, the one sentence positioning.
   Test: can you explain the product in 20 seconds without saying "like X but"?
2. **Define personas and JTBD** (§2). Name the anti-persona explicitly — it is what lets you
   say no to sandboxing in v1.
3. **Write the non-goals list** (§5) with a "revisit when" trigger for each. A non-goal
   without a revisit condition becomes dogma.
4. **Draft the feature list and cut it into v1 / v1.x / v2.** Draw it as a diagram
   (`public/FeatureList.png`) — visual scope is harder to quietly expand than a bulleted list.
5. **Draw the HLD** (`public/HLD.png`): layers, dependency arrows, the composition root.
6. **Draw the turn workflow** (`public/Workflow.png`): the loop from §10. This diagram is the
   spec for Phase 4 — draw it before you code it.
7. **Choose the technical baseline and write down *why*:**
   - Python 3.11+ — `asyncio.TaskGroup`, `X | None` unions, exception groups.
   - `asyncio` throughout — the workload is I/O bound (network + subprocess); threads would
     buy nothing and cost cancellation semantics.
   - OpenAI-compatible SDK against a configurable `BASE_URL` — one integration, every
     provider (OpenRouter, local llama.cpp, vLLM, vendor endpoints).
   - Pydantic for all schemas — one library for config validation *and* tool schemas *and*
     JSON-schema generation for the model. Three jobs, one dependency.
   - Rich for the TUI — mature, no curses, works on Windows terminals.
8. **Set up the repo skeleton:** package directories per §8 with `__init__.py`,
   `requirements.txt`, `.gitignore` (`.env`, `__pycache__`, `.opendev/data`), `README` stub.
9. **Establish the dependency rules** (§8) in `CONTRIBUTING`/`CLAUDE.md`. Rules written
   after the violation are archaeology; written before, they're design.
10. **Define the invariant list** (§11) and open a tracking issue per invariant. Each will
    get a test in Phase 11.
11. **Set up the smallest possible test harness.** Assertion scripts with a `run_all.py`
    aggregator — zero framework dependencies, runs anywhere, no excuse not to add a test.

### Deliverables
`README` stub · `requirements.txt` · package skeleton · 4 architecture diagrams ·
non-goals doc · invariant issue list · `test/run_all.py` harness.

### Exit criteria
- [ ] Vision explainable in 20 seconds without competitor comparison.
- [ ] Every v1 feature traces to a persona JTBD.
- [ ] Dependency rules and invariants are written down.
- [ ] `python test/run_all.py` runs (and passes, with zero tests).

**Risks addressed:** R10 (scope creep).
**Effort:** ~1 week.

---

## Phase 1 — LLM transport layer

**Goal:** A single module that turns *any* OpenAI-compatible endpoint into our typed event
stream — reliably, with retries, and with zero vendor types escaping.

**Why here:** This is the foundation everything sits on and the highest-churn external
dependency (R1). Building it first, in isolation, with its own test script, means every
later phase consumes a stable interface. Building it *inside* the agent loop instead — the
tempting shortcut — is how vendor types leak into six modules.

### Steps

1. **Design `client/response.py` first, with no I/O.** Types: `StreamEventType` enum,
   `TextDelta`, `ToolCallDelta`, `ToolCall`, `TokenUsage`, `StreamEvent`.
   Write this file completely before opening the SDK docs — it forces the schema to reflect
   *our* domain rather than the vendor's wire format.
2. **Give `TokenUsage` an `__add__`.** Usage arrives per-chunk and per-turn and must be
   summed at three different levels. A dataclass with `__add__` makes every accumulation
   site a one-liner and removes a whole class of "did I add prompt tokens twice" bugs.
3. **Make `StreamEvent` a single envelope** with a `type` discriminator plus optional
   payload fields, and constructor classmethods (`StreamEvent.text_delta(...)`) so call
   sites read as intent, not struct-building.
4. **Implement `LLMClient` with a lazily-created `AsyncOpenAI` client.** Lazy because
   constructing a connection pool at import time makes the module untestable and makes
   `--help` slow. Expose `get_client()` and an explicit `async close()`.
5. **Implement the non-streaming path first.** One request → one `MESSAGE_COMPLETE`. Prove
   the envelope works when it's boring.
6. **Implement the streaming path.** Parse text deltas; parse tool-call deltas (which arrive
   fragmented — the id and name in the first chunk, arguments as a JSON string accumulated
   across many). Emit `TOOL_CALL_START` → `TOOL_CALL_DELTA*` → `TOOL_CALL_COMPLETE` with
   parsed arguments.
   > **Trap:** tool-call argument JSON is only valid once *complete*. Parse at
   > `TOOL_CALL_COMPLETE`, never on each delta. Streaming UIs that try to parse partial JSON
   > produce flickering garbage.
7. **Implement `_build_tools`:** wrap each `to_openai_schema()` into the provider's
   function-tool envelope. Keeping this here — and not in the registry — means the tool
   layer never learns the provider's format.
8. **Implement retry with backoff.** Retry `RateLimitError` and `APIConnectionError` up to 3
   times with `2**attempt` backoff. `APIError` (4xx semantics) is non-retryable — retrying a
   malformed request just wastes the user's time and money.
9. **Implement stream continuation (the non-obvious part).** If a stream already emitted
   text before failing, restarting from scratch duplicates output (R7). Instead: accumulate
   emitted text, and on retry rebuild the request with the partial text appended as an
   `assistant` message so the model *continues*.
10. **Clear accumulated state in a `finally`.** It must run on `GeneratorExit` too — i.e.
    when a caller `break`s out of the loop mid-stream, which the TUI does on cancellation.
    Without this, the next request inherits stale partial text.
11. **Normalize errors into `ERROR` events** rather than raising into the loop (Principle 5).
12. **Write `test/test_client.py`:** envelope shape, usage addition, both stream modes
    against a fake, retry/backoff behavior, continuation-not-duplication.

### Deliverables
`client/response.py` · `client/llm_client.py` · `test/test_client.py`.

### Exit criteria
- [ ] Identical consumer code works for `stream=True` and `stream=False`.
- [ ] Zero vendor imports outside `llm_client.py`.
- [ ] A mid-stream failure resumes without duplicating text.
- [ ] `await close()` releases the pool; no "unclosed session" warnings.

**Risks addressed:** R1, R7.
**Effort:** ~1.5 weeks.

---

## Phase 2 — Configuration system

**Goal:** One typed `Config` object, assembled from layered sources, threaded through
everything.

**Why here:** Every later subsystem needs settings. Retrofitting configuration is
death-by-a-thousand-parameters — you end up with functions taking eleven keyword arguments
because there was no object to put them on.

### Steps

1. **Model the config as Pydantic classes,** nested by concern: `ModelConfig`,
   `ShellEnvironmentPolicy`, `MCPServerConfig`, `HookConfig`, and the root `Config`.
   Nested models mean the TOML structure and the Python structure match — no mapping layer.
2. **Include settings for features you haven't built yet** (`mcp_servers`, `hooks`,
   `approval_policy`, `allowed_tools`). Cheap now, and it prevents the config schema from
   churning in every later phase.
3. **Resolve environment-derived defaults with `default_factory`, not at import time.**
   `MODEL_NAME` must be read *after* `.env` loads. A module-level `os.getenv` here is a
   classic and maddening bug: the value is always empty and nothing looks wrong.
4. **Expose credentials as properties reading `os.environ`,** never as stored fields. They
   then never appear in `to_dict()`, never get serialized into a session snapshot, and never
   land in a log.
5. **Add convenience properties with setters** (`model_name`, `temperature`,
   `context_window`) that proxy to the nested model — so `/model gpt-x` at runtime is one
   assignment.
6. **Write `Config.validate() -> list[str]`.** Returns problems; does not raise. The CLI
   prints all of them and exits 1. Users fix everything in one pass.
7. **Implement `config/loader.py:load_config()`** with the §5 layering. `.env` first (so
   defaults can read it), then system TOML, then project TOML, then `AGENTS.md` into
   `developer_instructions`, then CLI flags.
8. **Add cross-field validators:** an MCP server must have `command` XOR `url`; a hook must
   have `command` or `script`. Catch these at load time with a clear message rather than at
   use time with an `AttributeError`.
9. **Default `ShellEnvironmentPolicy.exclude_patterns` to `["*KEY*", "*TOKEN*", "*SECRET*",
   "*PASSWORD*"]`.** Secure by default (I10, R9); users can opt out explicitly.
10. **Make config discoverable:** `/config` shows the resolved values, and the TOML example
    in the README covers every field. An undiscoverable option doesn't exist.
11. **Write `test/test_config.py`:** precedence ordering, validators, validate() messages,
    credential redaction in `to_dict()`.

### Deliverables
`config/config.py` · `config/loader.py` · documented example TOML · `test/test_config.py`.

### Exit criteria
- [ ] Project config demonstrably overrides system config; CLI flags override both.
- [ ] Missing credentials produce a complete, actionable list — not a traceback.
- [ ] Secrets never appear in `to_dict()` output.

**Risks addressed:** R9, R10.
**Effort:** ~0.5 week.

---

## Phase 3 — Tool framework & the first tools

**Goal:** The abstraction that makes every capability — built-in, custom, MCP, sub-agent —
look identical to the agent, plus the tools that make an agent useful in a codebase.

**Why here:** The tool contract determines what the agent *can do*, and the registry's
`invoke` is where safety will later be enforced (I5). Both must exist before the loop.

### Steps

1. **Define `tools/base.py`:** `ToolKind`, `ToolInvocation`, `ToolResult`, `FileDiff`,
   `ToolConfirmation`, and the abstract `Tool`.
2. **Make `schema` a Pydantic model class.** One declaration gives you runtime validation,
   IDE types, and JSON Schema for the model. Also allow a raw dict — MCP servers hand us
   JSON Schema directly and shouldn't need a synthesized model.
3. **Implement `to_openai_schema()`** on the base: extract `properties` and `required` from
   the generated JSON schema. Every tool gets provider-format export for free.
4. **Implement `validate_params()`** returning human-readable strings like
   `Parameter 'path' : field required`. These strings go *back to the model* as the tool
   result — a good message lets the model self-correct in one turn; a raw
   `ValidationError` repr costs three (R11).
5. **Implement `is_mutating()`** defaulting to "anything that isn't `READ`". Fail closed.
6. **Add `FileDiff` with unified-diff rendering and a line cap** (~400 lines + a truncation
   marker). Uncapped diffs destroy both the terminal and the context window.
7. **Build `ToolRegistry`** with `register`, `get_tools`, `get_schemas`, and the single
   dispatch point `invoke(name, params, cwd, ...)`. Design `invoke` now as the chokepoint —
   even though approval and hooks arrive in later phases, the *shape* (optional
   `approval_manager=`, `hook_system=`) should exist from the start so adding them is not a
   refactor.
8. **Implement `create_default_registry(config)`** — one registry per session, honoring
   `config.allowed_tools`.
9. **Build the read tools first:** `read_file` (with line ranges), `list_dir`, `glob`,
   `grep`. Read tools are safe, so you can exercise the whole pipeline with zero risk while
   the safety layer doesn't exist yet. This ordering is deliberate.
10. **Build `utils/paths.py:resolve_path`** — relative-to-cwd resolution, `~` expansion,
    absolute normalization. Every tool uses it; path handling implemented per-tool is how
    you get seven subtly different bugs.
11. **Build the write tools:** `write_file` (full replace) and `edit` (exact string match →
    replace). Both return a `FileDiff`.
    > **Design note:** `edit` should require an *exact, unique* match and fail loudly on
    > ambiguity. A fuzzy edit tool that guesses will eventually guess wrong, silently, in a
    > file the user didn't review. Loud failure costs one turn; a wrong edit costs trust (R2).
12. **Build `shell`** with a timeout, captured stdout/stderr, exit code, and env filtering
    per `ShellEnvironmentPolicy`.
13. **Build the network tools:** `web_search` (DuckDuckGo via `ddgs` — no API key required,
    which matters for zero-config onboarding) and `web_fetch` (httpx + HTML→text).
14. **Build the stateful tools:** `todos` (session-scoped task list — this is as much a
    *prompting* device as a feature; it makes the model plan explicitly and gives the user a
    visible plan) and `memory` (persistent user preferences across sessions).
15. **Enforce output truncation at the registry**, capped by `config.max_tool_output`,
    setting `ToolResult.truncated` (I8). At the registry, not per-tool, so no tool can forget.
16. **Write descriptions as prompt engineering.** The `description` and every field
    description are read by the model on every request. Say when *not* to use the tool, and
    what good arguments look like. Budget real time here; it moves the tool-error rate more
    than any code change (R11).
17. **Write `test/test_tools.py` and `test/test_registry.py`:** per-tool happy/error paths,
    schema export shape, validation messages, truncation, `allowed_tools` filtering.

### Deliverables
`tools/base.py` · `tools/registry.py` · 12 built-in tools · `utils/paths.py` · two test suites.

### Exit criteria
- [ ] A new tool requires exactly one new file plus one registration line.
- [ ] Every tool round-trips: schema → model-format → validate → execute → result.
- [ ] Bad params yield a message the model can act on, not a traceback.
- [ ] Oversized output is truncated and flagged before it can reach history.

**Risks addressed:** R8, R11, partially R2.
**Effort:** ~2.5 weeks.

---

## Phase 4 — The agentic loop

**Goal:** The product's core. Multi-turn reason → act → observe, with an event stream out.

**Why here:** Everything before this was scaffolding; this is the first phase that produces
*the thing*. It comes after tools because a loop with nothing to call is untestable.

### Steps

1. **Define `agent/events.py`** — `AgentEventType` + `AgentEvent` with constructor
   classmethods. Design the full vocabulary now, including events for features not yet
   built (`compacting`, `loop_detected`): the UI can ignore unknown events, but adding an
   event type later means touching the UI *and* the loop.
2. **Build `agent/session.py` as the composition root** with two-phase init (§9, Contract 4).
   Guard the ordering with a comment naming the failure mode (I3).
3. **Give `Session` identity:** `session_id` (uuid), `created_at`, `updated_at`, turn count,
   accumulated `TokenUsage`. Persistence (Phase 9) needs all of it; adding it now is free.
4. **Implement `Agent.run(message)`** as an async generator: fire `before_agent`, emit
   `agent_start`, append the user message, run the loop, emit `agent_end` with total usage.
5. **Implement `_agentic_loop()`** exactly as diagrammed in §10.
6. **Enforce `max_turns`** at the top of each iteration, emitting an error event rather than
   raising — the user should see *why* it stopped and still be able to continue the session.
7. **Accumulate the streamed response:** text into a buffer (yielding deltas as they arrive
   for live rendering), tool calls into a list.
8. **Append the assistant message with both text and tool calls** before executing anything.
   Ordering matters: if a tool raises, history is already valid (I1).
9. **Track pending tool calls in `self._pending_tool_calls`,** removing each as it completes.
   This list is exactly what interrupt reconciliation needs.
10. **Execute tool calls in order,** appending a tool result message per call id — including
    on exception, where you synthesize an error result. *Every* tool call gets a result. No
    exceptions, ever (I1).
11. **Mirror usage into the context manager** on `MESSAGE_COMPLETE` so it can decide about
    compaction (the seam for Phase 6).
12. **Implement `reconcile_interrupt()`:** for each pending tool call, append a synthetic
    "interrupted by user" result. Without this, the *next* request 400s with an error about
    a message that looks fine — the single most confusing bug in this class of application
    (R5, I2).
13. **Set the exit condition: no tool calls → prune → break.** Nothing else.
14. **Wire lifecycle hooks and error hooks** as fire-and-forget seams (filled in Phase 10).
15. **Implement `__aenter__`/`__aexit__`** so `async with Agent(config) as agent:` guarantees
    the client pool and MCP subprocesses are cleaned up even on exception.
16. **Build `prompts/system.py`:** assemble role, environment (cwd, platform, date), the tool
    inventory, `developer_instructions` from `AGENTS.md`, user instructions, and memory.
    Keep it a *function of the session*, not a constant — it must reflect the registry after
    discovery (I3).
17. **Build a minimal headless CLI** (`python main.py "prompt"`) that consumes the event
    stream and prints. Proves the agent works before any UI exists, and becomes the
    scripting interface permanently.
18. **Write `test/test_phase1.py`-style loop tests** against a scripted fake client: single
    turn, multi-turn with tools, tool error, max-turns, interrupt reconciliation.

### Deliverables
`agent/agent.py` · `agent/session.py` · `agent/events.py` · `prompts/system.py` ·
headless `main.py` · loop tests.

### Exit criteria
- [ ] "Read file X, change Y, run the tests" completes end-to-end in one prompt.
- [ ] Every assistant `tool_calls` message has a matching result (I1) — asserted in a test.
- [ ] Ctrl+C mid-tool-call leaves a session that can continue (I2).
- [ ] `max_turns` degrades gracefully with a visible reason.

**Risks addressed:** R4 (partially), R5.
**Effort:** ~2 weeks.

---

## Phase 5 — Safety, approvals & the trust model

**Goal:** Make it impossible to be *surprised* by a destructive action (Principle 3), without
making the agent annoying to use.

**Why here:** The moment the loop can call `shell` autonomously, the blast radius is real.
This is the last phase that can ship before anyone else touches the tool.

> **The product insight for this phase:** approval friction and trust trade off against each
> other *non-linearly*. Too few prompts and one bad event destroys trust permanently. Too
> many and users set `yolo` on day two — which is worse than having no gate, because it's
> off for *everything*. The design target is therefore: **prompt rarely, but always for the
> things that would actually hurt.** Metric R-Safety: denials/prompts < 10%.

### Steps

1. **Build `safety/commands.py`:** a deny-list of catastrophic shell patterns —
   `rm -rf /`, disk writes (`dd of=/dev/…`), `mkfs`, fork bombs, `chmod -R 777 /`, piping a
   remote script into a shell. These are **rejected outright**, not prompted: there is no
   context in which the correct answer is "yes".
2. **Classify commands into three buckets:** *known-safe* (read-only: `ls`, `git status`,
   `cat`), *known-dangerous* (rejected), *unknown* (prompt). Explicit three-way classification
   is what lets the safe majority run silently.
3. **Define the policy ladder** (`ApprovalPolicy`) — each is a coherent user story, not a
   knob:
   - `on-request` (default) — prompt for mutations. The safe default for a new user.
   - `on-failure` — auto-run; prompt only after something fails. For semi-trusted flows.
   - `auto` — auto-approve known-safe operations; prompt for the rest.
   - `auto-edit` — file edits are free, shell commands prompt. **This is the power-user
     sweet spot:** edits are reviewable after the fact via diff and git; shell side effects
     are not.
   - `never` — no prompts; mutations denied. Read-only exploration mode.
   - `yolo` — everything auto-approved. Documented as intended for disposable containers.
4. **Build `ApprovalManager(policy, cwd)`** with the decision function
   `(tool, params, policy) → ALLOW | DENY | PROMPT`.
5. **Scope by path:** writes inside `cwd` are ordinary; writes *outside* `cwd` always prompt
   regardless of policy (except `yolo`). Escaping the project directory is the highest-signal
   danger indicator available without deep analysis.
6. **Make confirmation an async callback (`ConfirmationCallback`)** injected by the caller.
   The manager decides *whether* to ask; the UI decides *how*. This is what lets the same
   manager serve the TUI, the headless CLI (auto-deny), and tests (scripted answers).
7. **Wire the gate inside `ToolRegistry.invoke`, not the agent loop.** Consequence: sub-agents,
   MCP tools, and discovered tools inherit it automatically and cannot bypass it (I5, R8).
   This single placement decision is worth more than any amount of policy code.
8. **Surface *what* is being approved:** tool name, target path or full command, and — for
   edits — the diff. An approval prompt the user can't evaluate trains them to hit `a`
   reflexively, which is the same as having no gate.
9. **Return denials to the model as tool results,** phrased so it can adapt ("the user
   denied writing to /etc/hosts"). A denial is information, not a crash (Principle 5).
10. **Implement env filtering in `shell`** per `ShellEnvironmentPolicy` (I10, R9).
11. **Enforce the shell timeout** and return partial output plus a timeout marker.
12. **Make the policy switchable at runtime** (`/approval <mode>`) — trust is task-dependent,
    and forcing a restart to change it pushes users toward `yolo` permanently.
13. **Write `test/test_safety.py`:** deny-list coverage (including obfuscated variants),
    each policy's decision matrix, out-of-cwd prompting, denial-as-result, env stripping.

### Deliverables
`safety/commands.py` · `safety/approval.py` · gated `ToolRegistry.invoke` ·
`/approval` command · `test/test_safety.py`.

### Exit criteria
- [ ] No mutating tool executes without an approval decision, from *any* call path.
- [ ] Catastrophic commands are rejected without a prompt.
- [ ] Every policy behaves as documented, verified by a decision-matrix test.
- [ ] A denial produces a useful model-visible message, not an exception.

**Risks addressed:** R2, R8, R9.
**Effort:** ~1.5 weeks.

---

## Phase 6 — Context management

**Goal:** Long sessions stay coherent and affordable. The agent should never "forget the
plan" halfway through a task.

**Why here:** It's only a real problem once sessions are long, and it needs the loop and
tools to exist to be tunable. But it must land before heavy daily use — R3 is the top
*quality* complaint for agentic tools.

### Steps

1. **Build `ContextManager`** owning message history, per-message token accounting,
   `latest_usage`, and cumulative usage. Constructed with config, tool inventory, and user
   memory (Phase 3's `memory` tool).
2. **Track tokens from real usage, not estimates.** The API reports actual prompt tokens
   every turn — that's ground truth. Local tokenizer estimates drift per provider and are a
   maintenance tax for worse data. (Estimate only as a pre-first-response fallback.)
3. **Implement `needs_compression()`** — `latest_usage.prompt_tokens > 0.8 *
   config.context_window`. The 80% threshold leaves room for the *next* response plus its
   tool results; waiting until 95% means compaction itself can overflow.
4. **Build `ChatCompactor`** (`context/compaction.py`): a separate LLM call that summarizes
   history into a structured brief — what was asked, what was learned, what files were
   touched, what's left. Structured beats prose: a prose summary loses file paths, and file
   paths are what the next turn needs.
5. **Implement `replace_with_summary()`:** keep the system prompt, insert the summary, keep
   the most recent N turns verbatim (I6). The recent window is what preserves *task
   continuity* — the summary preserves *history*.
6. **Count the compaction call's own usage** into the session totals. Otherwise `/stats`
   under-reports cost and the user's mental model of spend is wrong.
7. **Implement `prune_tool_outputs()`** — replace old, large tool outputs with a placeholder
   (`[output pruned — re-read if needed]`), while protecting the most recent ~40k tokens
   (I7). Rationale: a 200-line file read from 15 turns ago is dead weight; the same read
   from 2 turns ago is the model's working memory.
8. **Run pruning after every tool-using turn** and before the loop exits. Cheap, lossless-ish,
   and it reduces how often expensive lossy compaction is needed. Prune early, compact late.
9. **Emit `compacting` / `compacted` events.** Compaction can take seconds; unexplained
   silence reads as a hang.
10. **Build `LoopDetector`** (`context/loop_detector.py`): hash each action into a signature
    (tool name + normalized args, or a response fingerprint), keep a ring buffer, and detect
    (a) exact immediate repeats and (b) short cycles (A→B→A→B).
11. **On detection, inject `create_loop_breaker_prompt(reason)`** as a user-role message
    naming the repetition and demanding a different approach. Injecting as *user* rather
    than *system* matters: models weight recent user instructions more strongly.
12. **Emit `loop_detected`** so the UI can show it — a silent intervention looks like the
    agent randomly changing its mind.
13. **Add `/compact` and `/context`** for manual control. Users often know a context boundary
    is coming ("now let's do the frontend") before the heuristic does.
14. **Write `test/test_context.py`:** threshold math, summary replacement preserving recent
    turns, pruning respecting the protected window, exact-repeat and cycle detection.

### Deliverables
`context/manager.py` · `context/compaction.py` · `context/loop_detector.py` ·
`/compact`, `/context` · `test/test_context.py`.

### Exit criteria
- [ ] A 50-turn session with large file reads never exceeds the window.
- [ ] After compaction the agent still knows the current task and recent file paths.
- [ ] A deliberately looping model is interrupted within 4 repetitions.
- [ ] Pruning never touches a result inside the protected window (I7).

**Risks addressed:** R3, R4.
**Effort:** ~2 weeks.

---

## Phase 7 — The terminal UI

**Goal:** Make the agent *feel* fast, transparent, and interruptible. This is where the
product stops being an engine and starts being a tool people like.

**Why here:** All the semantics exist; the UI is a pure consumer of `AgentEvent`. Building
it earlier means rebuilding it as event types change.

> **The core UX bet:** the terminal must **never freeze**. The user should be able to type,
> queue a follow-up, cancel, or inspect while the agent streams. Most CLI agents block the
> prompt during a turn; that single difference is what makes a tool feel like a peer rather
> than a batch job (I9).

### Steps

1. **Design the frame:** a header (model · cwd · MCP status · context meter), a scrolling
   transcript, and a persistent input line pinned to the bottom.
2. **Make the context meter always visible.** Context pressure is invisible state that
   directly affects output quality; surfacing it teaches users *why* the agent behaves
   differently late in a session.
3. **Separate the render loop from the input loop.** Two independent async tasks. The input
   loop must never `await` agent work (I9).
4. **Consume `AgentEvent` and nothing else.** The UI must not import `agent` internals — that
   coupling is how a UI ends up needing a refactor for every loop change.
5. **Stream text deltas into a live-updating block** with markdown rendering. Re-render on a
   frame budget (~10–20 fps), not per token — per-token re-render burns CPU and *looks*
   slower on high-latency terminals.
6. **Render each tool call as a compact, collapsible line:** name, key argument, status
   (running/ok/failed), duration. The default view should let a user follow along without
   scrolling; details on demand.
7. **Render diffs with syntax coloring and a line cap.** For write/edit results, the diff is
   the single most important thing on screen — it's the artifact the user actually reviews.
8. **Implement message queueing:** typing during a run enqueues; the queue drains when the
   turn ends. This is the highest-value UX feature in the phase — it lets the user think
   ahead instead of waiting.
9. **Implement `Ctrl+C` semantics:** during a run → cancel the turn, then call
   `reconcile_interrupt()`; when idle → arm exit, second press quits. Cancellation *must*
   route through reconciliation or the session is silently corrupted (I2).
10. **Implement the approval prompt inline:** show the action + diff/command, accept `a`/`d`.
    Resolve the `ConfirmationCallback` future from the input loop — the same loop that's
    already running, so approvals never block rendering.
11. **Implement `Ctrl+O`** to expand the last sub-agent's activity (Phase 8 fills this in).
    Sub-agents are opaque by design; one keystroke to see inside preserves trust.
12. **Build the slash-command router** (`_handle_command`): `/help`, `/tools`, `/mcp`,
    `/clear`, `/compact`, `/context`, `/stats`, `/model`, `/approval`, `/config`, `/exit`.
    `/help` is generated from the command table so it can never drift.
13. **Build a `--demo` mode** that renders sample content with no API calls. Pays for itself
    immediately: UI iteration without burning tokens or waiting on the network, plus a
    zero-credential way for a prospective user to see the product.
14. **Handle terminal realities:** resize, narrow widths, no-color/dumb terminals, Windows
    consoles. The primary persona is on tmux over SSH; the secondary is often on Windows.
15. **Write `test/test_phase2_ui.py`:** feed scripted event sequences and assert on rendered
    output, queue behavior, and cancellation paths.

### Deliverables
`ui/tui.py` · `ui/demo.py` · slash-command router in `main.py` · UI tests.

### Exit criteria
- [ ] Typing stays responsive (<50 ms) while tokens stream (I9).
- [ ] Ctrl+C cancels cleanly and the session remains usable.
- [ ] Every mutation shows a reviewable diff or command line.
- [ ] `--demo` renders the full UI with zero credentials.

**Risks addressed:** R2 (via visibility), R5 (via correct cancellation).
**Effort:** ~2.5 weeks.

---

## Phase 8 — Extensibility surfaces

**Goal:** Three of the four extension seams — custom tools, sub-agents, MCP servers — each
usable without touching core code. This is the differentiation (§3).

**Why here:** The internal contracts are proven by six phases of use. Opening a seam before
its contract is stable means breaking third-party extensions later, which is much worse than
shipping the seam a month late.

### 8A — Dynamic tool discovery

1. **Define the convention:** any `Tool` subclass in `.opendev/tools/*.py` is auto-registered.
   Convention over configuration — a discovered tool needs *zero* config lines.
2. **Implement `ToolDiscoveryManager`:** scan, import by file path (importlib), find `Tool`
   subclasses (excluding the base), instantiate with config, register.
3. **Fail per-file, not per-scan.** One broken custom tool must not prevent the other five
   from loading. Report the error in the UI and continue (Principle 5).
4. **Run discovery inside `Session.initialize()` before the system prompt is built** (I3).
5. **Document the seam with a complete copy-pasteable example** in the README. An extension
   point without a working example has an adoption rate near zero.

### 8B — Sub-agents

6. **Define the concept:** a child agent with its own **isolated context**, a restricted tool
   subset, and its own turn limit, which returns a *summary* to the parent (R12). Isolation
   is the entire point: a codebase investigation might read 40 files, and the parent should
   receive the 20-line answer, not the 40 files.
7. **Implement `SubAgent`** reusing the same loop and registry machinery — so approval, hooks,
   and truncation are inherited automatically (I5).
8. **Expose each sub-agent as a normal tool** (`subagent_codebase_investigator`,
   `subagent_code_reviewer`). Consequence: the model needs no new concept, the UI needs no
   new event type, and safety needs no new gate. One contract, again (Principle 2).
9. **Ship two useful built-ins:** *codebase investigator* (read-only: read/grep/glob/list) and
   *code reviewer* (read-only, review-shaped prompt). Both read-only by design — delegation
   plus write access multiplies blast radius with no supervising human.
10. **Support markdown-defined custom sub-agents** in `.opendev/agents/*.md` with YAML
    frontmatter (`name`, `description`, `tools`, `max_turns`) and the body as the system
    prompt. Markdown because defining an agent is *prompt authoring*, not programming — the
    barrier should be a text editor.
11. **Stream sub-agent activity to the UI** in collapsed form, expandable with `Ctrl+O`.

### 8C — MCP integration

12. **Implement `MCPClient`** supporting stdio (subprocess) and HTTP/SSE transports.
13. **Implement `MCPManager`:** connect all enabled servers concurrently at
    `Session.initialize()`, honoring `startup_time` per server.
14. **Make failures non-fatal** (R6). A dead server logs a warning and the session continues
    degraded. Show `● mcp 1/2` in the header so degradation is *visible*, not silent.
15. **Implement `MCPTool`** — an adapter wrapping a remote tool in our `Tool` interface, with
    the server's JSON Schema passed through (this is why `schema` accepts a raw dict) and
    `kind = MCP`. From the registry's perspective it is an ordinary tool.
16. **Namespace tool names** to avoid collisions between servers and built-ins.
17. **Shut down subprocesses in `Session.__aexit__`.** Orphaned MCP processes are a
    genuinely nasty, hard-to-attribute user complaint.
18. **Add `/mcp`** to show per-server status and tool counts.
19. **Write `test/test_discovery.py`, `test/test_subagents.py`, `test/test_mcp.py`** plus a
    dummy MCP server (`test/mcp_dummy_server.py`) so MCP is testable offline.

### Deliverables
`tools/discovery.py` · `subagents/` · `tools/mcp/` · `.opendev/` example tool and agent ·
three test suites + dummy server.

### Exit criteria
- [ ] Dropping a file in `.opendev/tools/` makes the tool available next launch — no config.
- [ ] A markdown file in `.opendev/agents/` becomes a callable sub-agent tool.
- [ ] MCP tools are indistinguishable from built-ins to the agent and the safety layer.
- [ ] A dead MCP server degrades visibly and does not block startup (R6).

**Risks addressed:** R6, R8, R12.
**Effort:** ~3 weeks.

---

## Phase 9 — Persistence & session lifecycle

**Goal:** Work survives closing the terminal. Mistakes are recoverable at the conversation
level.

**Why here:** It needs stable session state (Phase 4) and a UI to drive it (Phase 7). It's
also a *retention* feature more than an acquisition one — right for late-v1.

### Steps

1. **Build `PersistenceManager`** writing JSON snapshots under a platform data dir:
   `/sessions` and `/checkpoints`.
2. **Serialize conversation state only** — messages, usage, session metadata, model. Never
   credentials (Phase 2's property-based design makes this automatic).
3. **Version the snapshot format** from day one. Adding a version field costs one line;
   retrofitting it after users have snapshots costs a migration.
4. **Implement `/save`, `/sessions`, `/resume <id>`** — explicit save, list with a preview
   line, restore into a live session.
5. **Implement `/checkpoint [name]`, `/checkpoints`, `/restore <id>`** — lightweight
   in-session rewind for "that went sideways, back up three turns."
6. **Validate on restore** and reconcile any dangling tool calls before continuing (I1) — a
   snapshot taken mid-turn must not resurrect an invalid conversation.
7. **Be loudly honest that checkpoints do not revert file edits.** State it in `/help`, in
   the restore confirmation, and in the README. An over-promised undo is worse than no undo:
   the user stops making their own backups.
8. **Auto-save on clean exit** so a forgotten `/save` doesn't lose the session.
9. **Write `test/test_phase4.py`:** round-trip fidelity, version handling, restore
   reconciliation, no credentials in the snapshot.

### Deliverables
`agent/persistence.py` · six slash commands · `test/test_phase4.py`.

### Exit criteria
- [ ] Save → quit → resume yields a session that continues correctly.
- [ ] Snapshots contain zero secrets.
- [ ] Restoring a mid-turn snapshot produces a valid conversation.

**Risks addressed:** R5 (recovery path).
**Effort:** ~1 week.

---

## Phase 10 — Hooks & workflow automation

**Goal:** The fourth extension seam — let users wire the agent into their existing
toolchain (formatters, linters, notifications, backups, audit logs).

**Why here:** It's the least load-bearing seam and depends on stable lifecycle events. It's
also the primary answer to Priya's audit-trail JTBD.

### Steps

1. **Define the trigger vocabulary:** `before_agent`, `after_agent`, `before_tool`,
   `after_tool`, `on_error`. Five points cover the realistic use cases; more triggers means
   more surface to keep stable across refactors.
2. **Implement `HookSystem`** running configured commands or inline scripts with a per-hook
   timeout.
3. **Pass context via `AI_AGENT_*` environment variables** (`AI_AGENT_TOOL_NAME`,
   `AI_AGENT_TOOL_PARAMS`, `AI_AGENT_RESPONSE`, …). Env vars because hooks are shell
   commands in any language; a stdin protocol would force parsing on the user.
4. **Make hooks strictly fire-and-forget — they cannot veto a tool call.** This is a
   deliberate boundary: blocking hooks would create a *second* authorization mechanism
   competing with the approval system, and two policy engines mean one of them is wrong.
   Document it prominently; it's the most likely user misunderstanding.
5. **Never let a hook failure break a turn.** Log it, surface it, continue (Principle 5).
6. **Gate the whole subsystem behind `hooks_enabled`** — arbitrary shell execution on
   lifecycle events is off by default.
7. **Wire `before_tool`/`after_tool` inside `ToolRegistry.invoke`** alongside approval, so
   every tool source is covered (I5).
8. **Ship recipes in the docs:** format-on-write, run-tests-after-agent, desktop
   notification, git-stash backup before an agent run, and an audit log of every tool call.
   Recipes are the actual product here; the mechanism is trivial.

### Deliverables
`hooks/hook_system.py` · hook config schema · documented recipes.

### Exit criteria
- [ ] A `format-on-write` hook works end-to-end.
- [ ] A failing/timing-out hook does not break the turn.
- [ ] Hooks fire for built-in, discovered, MCP, and sub-agent tools alike.

**Risks addressed:** R8 (uniform coverage).
**Effort:** ~1 week.

---

## Phase 11 — Quality, testing & observability

**Goal:** Make the system verifiable and debuggable so it can be changed with confidence.

**Why here:** Tests are written *per phase* throughout; this phase is about **coverage of
the invariants**, the integration paths, and the debugging story — the things you can only
do once the parts exist.

### Steps

1. **Adopt a zero-friction harness:** self-contained assertion scripts that resolve the repo
   root themselves, plus `test/run_all.py`. No framework, runs from anywhere, so there is
   never a reason not to add a test. (Target: ~270+ checks across ~15 suites.)
2. **Write one explicit test per invariant in §11.** Name each test after its invariant.
   These are the tests that pay for themselves — every one of them corresponds to a bug that
   would otherwise present as "the model is being weird."
3. **Build a scripted fake LLM client** that replays event sequences. This is the single most
   valuable test asset in the repo: deterministic, offline, free, and able to reproduce
   pathological model behavior (loops, malformed tool calls, mid-stream failure) on demand.
4. **Add integration tests** covering multi-turn tool use, compaction mid-task, approval
   denial, interrupt/resume, and MCP tool invocation against the dummy server.
5. **Add contract tests for the streaming layer** with recorded provider fixtures — the early
   warning system for R1.
6. **Test the failure paths deliberately:** dead MCP server, broken custom tool, hook
   timeout, denied approval, rate limit, mid-stream disconnect, oversized tool output. In an
   agent, the failure paths *are* the product — the model has to reason about them.
7. **Add a `--debug` mode** dumping raw requests/responses, token accounting per message, and
   timing per phase. When a user reports "it did something dumb," this is how you find out
   whether it was the prompt, the context, or the model.
8. **Add structured local logging** (opt-in) of tool calls with timing — the audit trail
   Priya needs and a profiling source for the latency metrics in §6.
9. **Instrument `/stats`:** tokens by category (prompt/completion/compaction), turns, tool
   call counts, session duration.
10. **Do a latency pass:** measure time-to-first-token, lazy-load heavy imports, ensure MCP
    connects concurrently, and confirm the render loop isn't CPU-bound. Ship against the §6
    targets.
11. **Run adversarial prompt testing:** prompt-injection content in a fetched web page or a
    read file attempting to trigger a destructive tool call. Verify the approval gate holds —
    this is the threat model the deny-list actually exists for.
12. **Set up CI** running `run_all.py` on Linux, macOS, and Windows. Path handling and
    subprocess behavior diverge; the primary persona is on Unix and the secondary is often
    on Windows.

### Deliverables
~15 test suites · fake client harness · `--debug` · structured logging · `/stats` ·
CI workflow.

### Exit criteria
- [ ] Every §11 invariant has a named test.
- [ ] The full suite runs offline in under 60 seconds.
- [ ] Green on all three platforms.
- [ ] A reported misbehavior is diagnosable from `--debug` output alone.

**Risks addressed:** R1, R5, all invariants.
**Effort:** ~2 weeks.

---

## Phase 12 — Packaging, docs & launch

**Goal:** A stranger goes from discovery to a successful first task in under five minutes.

**Why here:** Last, because docs written before the product stabilizes get rewritten.

### Steps

1. **Write the README as a funnel:** one-line pitch → screenshot/GIF → install → first
   command → features → configuration → extending → architecture. Optimize ruthlessly for
   *time to first success*.
2. **Record a demo video/GIF of a real task.** For a terminal product this is the single
   highest-converting asset — text cannot convey the streaming, the diffs, and the
   non-blocking input.
3. **Write the configuration reference** with a complete annotated `config.toml` covering
   every field. Undocumented options don't exist.
4. **Write the extension guide** with a working example for each of the four seams. Each
   example must be copy-pasteable and actually run.
5. **Write `CLAUDE.md`/`AGENTS.md` for the repo itself** — the agent should be able to work
   on its own codebase. Strong dogfooding signal and a genuine productivity multiplier.
6. **Write architecture notes** (the "why" behind the streaming contract, the loop, context
   management, sub-agents). This is what converts a curious reader into Dev, the extender.
7. **Package properly:** `pyproject.toml`, a console entry point (`opendev`) so the
   run-from-repo-root constraint disappears, pinned dependency ranges, Python 3.11+ classifier.
8. **Smoke-test onboarding on a clean machine.** Every friction point found here is
   multiplied by every future user.
9. **Write the status & limitations section honestly:** hooks can't veto; checkpoints don't
   revert files; no sandboxing; network tools need network. Stated limitations build more
   trust than they cost — and they preempt the issues you'd otherwise triage.
10. **Prepare launch collateral:** a "why I built this" post, the architecture deep-dive, and
    a good `CONTRIBUTING.md`.
11. **Set up issue templates** — bug reports should ask for model, provider, and `--debug`
    output, because the first question is always "which model?"

### Deliverables
README · config reference · extension guide · architecture notes · `pyproject.toml` ·
demo GIF · contribution docs.

### Exit criteria
- [ ] Clean-machine install → first successful task in < 5 minutes.
- [ ] Every configuration field is documented.
- [ ] Each of the four extension seams has a working, tested example.
- [ ] Limitations are stated up front, not discovered.

**Risks addressed:** R10.
**Effort:** ~1 week.

---

## Phase 13 — Post-v1 roadmap

Ordered by expected value, not by ease. Each is a hypothesis with a validation signal.

| Priority | Item | Hypothesis | Validation signal |
| --- | --- | --- | --- |
| P0 | **Diff preview inside approval prompts** | Approving without seeing the change is the weakest link in the trust model | Approval denials rise then fall as users gain real oversight |
| P0 | **Provider-specific optimizations** (prompt caching, reasoning-model support) | Cost and latency are adoption blockers at scale | TTFT and $/task drop measurably |
| P1 | **Filesystem checkpoints (git-backed)** | Users want undo for edits, not just conversation | Repeated requests despite the documented limitation |
| P1 | **Parallel tool execution** | Independent reads dominate turn latency | Turn wall-clock drops on read-heavy tasks |
| P1 | **Plan mode** (propose a plan, get approval, then execute) | Large tasks fail from wrong direction, not wrong edits | Turns-per-task falls on large tasks |
| P2 | **Team/org policy config** | Priya's persona needs enforceable, non-overridable policy | Enterprise inbound |
| P2 | **Sandboxed execution** (container/seccomp) | Removes the last blocker for untrusted autonomy | Requests for `yolo`-in-a-box |
| P2 | **Tool-use fine-tuning / few-shot library** | Small local models fail at tool calls | Local-model tool-error rate |
| P3 | **Multi-agent orchestration** (parallel sub-agents) | Some tasks decompose cleanly | Sub-agent usage patterns show manual fan-out |
| P3 | **Editor integration** (LSP-ish bridge) | Meet users where diffs are reviewed | Requests from IDE-resident users |

**Deliberately still out:** GUI, hosted service, model hosting. Each contradicts a
Part I principle, and shipping them would make OpenDev a different product.

---

# Part IV — Appendices

## Appendix A — Sequencing rationale

Why this order and not another:

1. **Transport before loop.** The loop consumes events; a stable event schema means the loop
   never gets rewritten for vendor reasons. Inverting this leaks vendor types everywhere.
2. **Config before subsystems.** Every subsystem needs settings. Retrofitting config produces
   functions with eleven keyword arguments and no single source of truth.
3. **Tools before loop.** A loop with nothing to call cannot be tested end-to-end. Read tools
   first, specifically, so the pipeline is exercised while writes are still impossible.
4. **Safety immediately after the loop.** The first moment the agent can autonomously run
   `shell` is the first moment it can hurt someone. Safety is not a hardening pass.
5. **Context after safety.** Context management only becomes a real problem once sessions are
   long, and tuning thresholds requires realistic sessions.
6. **UI after semantics.** The UI is a pure consumer of `AgentEvent`. Building it while the
   event vocabulary churns means building it twice.
7. **Extensibility after the core is proven.** Publishing a seam is a compatibility promise.
   Six phases of internal use is the evidence that the contract is right.
8. **Persistence and hooks late.** Both are retention/integration features that depend on
   stable session state and lifecycle events.
9. **Testing throughout, hardening at the end.** Per-phase tests catch regressions; the
   invariant and integration sweep catches the emergent bugs that only exist once all parts
   interact.
10. **Docs last.** Written earlier, they'd be rewritten.

**The critical path** is 0 → 1 → 3 → 4. Phase 2 can overlap Phase 1. Phases 5–7 can partly
overlap with more than one engineer (safety and UI touch different files, though both touch
`ToolRegistry.invoke` and the event vocabulary — coordinate those two interfaces explicitly).
Phase 8's three sub-phases (8A/8B/8C) are independent and parallelize cleanly.

**Total v1 estimate:** ~21 engineer-weeks (~5 months solo, ~2.5–3 months for two engineers
with the parallelization above).

---

## Appendix B — Decision log (ADR seeds)

Each of these deserves a short ADR. The decision is cheap to record now and expensive to
reconstruct later.

| # | Decision | Alternative rejected | Reason |
| --- | --- | --- | --- |
| ADR-1 | Single `StreamEvent` envelope for streaming and non-streaming | Separate return types per mode | One consumer loop; new output kinds are additive (Principle 2) |
| ADR-2 | OpenAI-compatible SDK against configurable `BASE_URL` | Per-provider adapters | One integration reaches every provider; provider-neutrality is the wedge |
| ADR-3 | Retry continues from partial text | Restart the request | Prevents duplicated output (R7) |
| ADR-4 | Pydantic models as tool schemas | Hand-written JSON Schema | Validation + types + JSON Schema from one declaration |
| ADR-5 | Approval enforced in `ToolRegistry.invoke` | Enforced in the agent loop | Sub-agents/MCP/discovered tools inherit it; no bypass (I5) |
| ADR-6 | Hooks cannot veto tool calls | Blocking hooks with veto | Avoids two competing authorization systems |
| ADR-7 | Sub-agents exposed as ordinary tools | A separate delegation mechanism | Zero new concepts for the model, UI, or safety layer |
| ADR-8 | Token accounting from API-reported usage | Local tokenizer estimates | Ground truth; no per-provider tokenizer maintenance |
| ADR-9 | Two-phase `Session` init | Single async constructor | The system prompt must be built after all tool sources register (I3) |
| ADR-10 | Conversation-only checkpoints | Filesystem snapshots | Git already solves file rollback; over-promising undo is worse than none |
| ADR-11 | Markdown-defined sub-agents | Python-defined only | Defining an agent is prompt authoring; the barrier should be a text editor |
| ADR-12 | Prune early, compact late | Compaction only | Pruning is cheap and near-lossless; compaction is expensive and lossy |
| ADR-13 | No telemetry by default | Anonymous opt-out analytics | Trust is the moat for a tool with filesystem access (Principle 6) |
| ADR-14 | `asyncio` end to end | Threads | Workload is I/O bound; async gives clean cancellation semantics |

---

## Appendix C — Target repository layout

```
opendev/
├── agent/            Agent loop, Session (composition root), events, persistence
├── client/           LLMClient (only vendor imports) + typed StreamEvent schema
├── config/           Pydantic Config + layered TOML/env loader
├── context/          ContextManager, ChatCompactor, LoopDetector
├── hooks/            HookSystem (lifecycle shell hooks)
├── prompts/          System-prompt assembly (function of the session)
├── safety/           Dangerous-command detection + ApprovalManager
├── subagents/        SubAgent + markdown loader
├── tools/
│   ├── base.py       Tool ABC, ToolResult, FileDiff, ToolKind
│   ├── registry.py   Registration + invoke (validation · approval · hooks · truncation)
│   ├── discovery.py  .opendev/tools/*.py auto-registration
│   ├── builtin/      read_file, write_file, edit, shell, list_dir, grep, glob,
│   │                 web_search, web_fetch, todos, memory
│   └── mcp/          MCP client, manager, tool adapter
├── ui/               Rich TUI + demo mode
├── utils/            paths, text, errors
├── test/             Self-contained assertion suites + run_all.py + dummy MCP server
├── public/           Architecture diagrams
├── .opendev/         Example custom tool + example sub-agent (dogfooding the seams)
├── main.py           CLI entry point + slash-command router
├── pyproject.toml
└── README.md
```

---

## Appendix D — Glossary

| Term | Meaning |
| --- | --- |
| **Agentic loop** | The `while` loop that calls the model, executes requested tools, feeds results back, and repeats until the model responds without requesting tools |
| **Turn** | One iteration of the agentic loop: one model call plus any tool executions it requests |
| **Tool call** | A model-generated request to execute a named tool with JSON arguments |
| **Compaction** | LLM-generated summarization of conversation history when the context window approaches its limit (lossy, expensive) |
| **Pruning** | Replacing stale large tool outputs with placeholders while protecting recent turns (cheap, near-lossless) |
| **Approval policy** | The rule set deciding whether a mutating tool runs, is denied, or prompts the user |
| **Sub-agent** | A child agent with isolated context and a restricted tool set, exposed to the parent as an ordinary tool |
| **MCP** | Model Context Protocol — a standard for exposing tools/resources from external servers |
| **Hook** | A user-configured shell command run on a lifecycle event; observes and reacts, cannot veto |
| **Seam** | An extension point that adds capability without modifying core code |
| **Invariant** | A property that must always hold; breaking one produces bugs that present as model misbehavior |
| **Stream continuation** | Resuming a failed stream by appending already-emitted text as an assistant message, rather than restarting |

---

*End of document.*
