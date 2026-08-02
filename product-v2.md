# OpenDev v2 — Product & Implementation Plan

> **Document type:** Version 2 product thesis + phase-by-phase implementation plan
> **Companion to:** [`product.md`](product.md) (the from-scratch v1 plan)
> **Baseline:** v1.6 — loop, tools, approvals, context management, MCP, sub-agents,
> hooks, persistence, TUI, ~270 test assertions across 15 suites.
> **Status:** Planning. Section [0.3](#03-open-decisions-and-my-defaults) lists the three
> decisions that would change this plan; each has a recorded default so work can start.
> **Scope:** the committed path is v1.7–v2.3 (see [0.6](#06-release-map--dependency-graph)).
> v2.4–v2.6 are fully designed but deliberately *not* scheduled — they answer needs
> (unattended `yolo` at scale, multi-task concurrency, team/enterprise policy) this project
> has no evidence of yet. Keep the designs; don't build them speculatively.

---

## Table of contents

**Part 0 — Framing**
- [0.1 What v1 was, and the ceiling it hit](#01-what-v1-was-and-the-ceiling-it-hit)
- [0.2 The v2 thesis](#02-the-v2-thesis)
- [0.3 Open decisions and my defaults](#03-open-decisions-and-my-defaults)
- [0.4 What earns the major version bump](#04-what-earns-the-major-version-bump)
- [0.5 Ship these as v1.7 / v1.8 instead](#05-ship-these-as-v17--v18-instead)
- [0.6 Release map & dependency graph](#06-release-map--dependency-graph)
- [0.7 New invariants introduced by v2](#07-new-invariants-introduced-by-v2)
- [0.8 v2 success metrics](#08-v2-success-metrics)
- [0.9 v2 risk register](#09-v2-risk-register)

**Part 1 — The thesis releases (must ship in order)**
- [v2.0 — Reversibility: working-tree checkpoints](#v20--reversibility-working-tree-checkpoints)
- [v2.1 — Plan mode: moving the approval unit](#v21--plan-mode-moving-the-approval-unit)
- [v2.2 — Verification: evidence before "done"](#v22--verification-evidence-before-done)

**Part 2 — The amplifiers**
- [v2.3 — Economics: parallelism, caching, model routing](#v23--economics-parallelism-caching-model-routing)
- [v2.4 — Containment: real sandboxing](#v24--containment-real-sandboxing)
- [v2.5 — Concurrency: worktrees and multi-task](#v25--concurrency-worktrees-and-multi-task)
- [v2.6 — Headless & team surface](#v26--headless--team-surface)

**Part 3 — Cross-cutting**
- [Migration & backward compatibility](#migration--backward-compatibility)
- [Testing strategy for v2](#testing-strategy-for-v2)
- [Documentation debt created by v2](#documentation-debt-created-by-v2)
- [Appendix A — v2 decision log](#appendix-a--v2-decision-log)
- [Appendix B — new/changed file inventory](#appendix-b--newchanged-file-inventory)

---

# Part 0 — Framing

## 0.1 What v1 was, and the ceiling it hit

The v1 line, read off the branches:

| Release | Shipped |
| --- | --- |
| v1.0–v1.1 | MCP integration (stdio + HTTP/SSE), MCP status in the TUI |
| v1.2 | Loop detection, context compaction, tool-output pruning |
| v1.3 | Approval system, slash-command router |
| v1.4 | Session/checkpoint persistence, lifecycle hooks |
| v1.5 | Test suites (~270 assertions, 15 suites) |
| v1.6 | TUI rework, landing screen, docs |

**v1's theme was capability completeness** — build every subsystem on the FeatureList and
make them coexist correctly. That is done, and the architecture held up: every capability
added after v1.0 (MCP, sub-agents, discovered tools) reached the agent through the same
`Tool` interface and the same `ToolRegistry.invoke` chokepoint.

### The ceiling

One constraint sits underneath everything:

> **The largest task OpenDev can finish is bounded by how long the user is willing to
> watch it.**

Every v1 subsystem assumes a human at the keyboard:

- Approval fires **per tool call** — a 40-step task means 40 interruptions.
- `Ctrl+C` is the safety valve — it only works if someone is present to press it.
- Checkpoints restore **conversation only** — file edits are unrecoverable, so an
  unattended run is an unbounded risk.
- There is no notion of **done** beyond the model deciding to stop talking.

The observable failure mode is well known: a user hits a long task, gets prompt fatigue,
and switches to `yolo` — which disables the entire safety system in one keystroke. v1 made
approval *granular*; what it did not make it is *cheap*. That is the ceiling.

---

## 0.2 The v2 thesis

> **Raise the unit of work from "a turn I supervise" to "a task I delegate, verify, and
> can undo."**

The human does not leave the loop — they **move up one level**:

| | v1 | v2 |
| --- | --- | --- |
| Human approves | each tool call | one plan, once |
| Human's evidence | watching the stream | a verification report + a cumulative diff |
| Recovery | `Ctrl+C` before it happens | `/rewind` after it happens |
| Unit of work | a turn | a task |
| Practical task size | ~5–10 turns | ~50+ turns |

Three capabilities make that shift safe, and they are strictly ordered:

1. **You cannot delegate without undo.** → v2.0
2. **The plan is what defines the boundary of what was delegated.** → v2.1
3. **Verification is what proves the delegation succeeded.** → v2.2

v2.3–v2.6 amplify the result; they do not create it.

---

## 0.3 Open decisions and my defaults

These three answers change the plan. Each has a default recorded so implementation is not
blocked; revisit before the phase that consumes it.

| # | Question | Recorded default | Consumed by | If the answer flips |
| --- | --- | --- | --- | --- |
| D1 | Is v2's audience still the solo developer, or is this where OpenDev goes after teams? | **Solo developer.** Team surface stays at v2.6. | v2.6 | v2.6 moves to v2.1 and org policy/audit lead the release; plan mode slips |
| D2 | Windows-first or Unix-first for sandboxing? | **Container-first** (works on the Windows dev machine), OS-level as a Linux/macOS optimization | v2.4 | Unix-first makes v2.4 ~1 week cheaper but strands Windows users |
| D3 | Does v2 remain a single-transcript TUI product? | **Yes.** v2.5 is the cut candidate | v2.5 | If multi-task is core, v2.5 moves up and needs a full TUI redesign |

---

## 0.4 What earns the major version bump

Worth being strict, or you are just numbering by feature count. **Three contract breaks
justify 2.0:**

1. **Snapshot format.** Checkpoints begin carrying working-tree state, not just
   conversation. v1 snapshots must still load (read-only, conversation-only).
2. **The approval model.** `ApprovalPolicy` gains a plan-scoped mode whose semantics are
   *per-task*, not *per-call*. This is a change in meaning, not a new enum member.
3. **The `Tool` ABC.** Tools gain concurrency semantics for parallel execution, which
   breaks third-party tools written against the v1 base class.

If a change breaks none of these, it belongs in the v1.x line.

---

## 0.5 Ship these as v1.7 / v1.8 instead

Three items commonly proposed for "v2" are purely additive — no contract breaks, immediate
value to every user including those who never adopt plan mode. Holding them for a themed
major release is bad sequencing.

### v1.7 — Trust polish (~1 week)

1. **Diff preview inside approval prompts.** `ToolResult` already carries `FileDiff`, but
   the *approval* path shows only the target path. Compute the prospective diff **before**
   execution for `write_file`/`edit` and render it in the confirmation.
   *Why it matters:* approving a change you cannot see trains users to press `a`
   reflexively — the same as having no gate.
2. **`/diff`** — show cumulative changes made this session (implemented naively now via
   per-tool diffs; v2.0 replaces the implementation with the shadow repo but keeps the
   command).
3. **Approval prompt copy pass** — say *why* something is being asked (out of cwd / unknown
   command / dangerous pattern). A prompt without a reason cannot be evaluated.

### v1.8 — Cheap wins (~1 week)

4. **Prompt caching.** The system prompt plus the full tool inventory is resent every turn
   and is byte-stable. Mark the stable prefix cacheable where the provider supports it.
   Expected: large reduction in prompt cost on multi-turn sessions, for zero behavior change.
5. **Parallel execution of `READ`-kind tools only.** No `Tool` ABC change — derive
   parallel-safety from the existing `ToolKind`. Read-heavy turns (grep + 4 file reads) drop
   to roughly the latency of the slowest call. v2.3 later generalizes this into a declared
   per-tool property; this version is the 80% with none of the breakage.
6. **Cheap model for compaction.** `ChatCompactor` is doing summarization, not reasoning.
   Route it to a smaller model via an optional config key. Groundwork for v2.3's full
   routing table.

### v1.9 — Evals: does it actually do a good job? (~1 week)

Every v1 test (and every v2 invariant test in this document) checks *mechanical*
correctness — the loop doesn't corrupt state, approval fires, tool calls pair up. None of
them check whether the agent produces a *correct* change. That gap matters more than any
release below: v2.0–v2.2 make it cheaper to delegate bigger tasks, but delegating a bigger
task to an agent that writes subtly wrong code just fails bigger, and none of the existing
270 assertions would notice.

7. **Build a small held-out task suite** (10–20 real repo tasks — fix a bug, add a small
   feature, refactor across files — each with a scripted verification: does it pass a given
   test, does a grep confirm the rename happened, etc.). Borrow the shape of SWE-bench-lite;
   it doesn't need to be that large to be useful.
8. **Score pass/fail plus turns-to-completion per task**, run against whatever model is
   configured, and record results per commit. This becomes the actual instrument for "is the
   agent stronger," which no infrastructure release below can claim on its own.
9. **Re-run the suite before and after v2.1 (plan mode) ships** specifically — it is the
   release most likely to change task outcomes for the worse (a bad plan approved once
   fails the whole task, where per-call approval would have caught it at step 3). Treat a
   regression here as a blocker, not a follow-up.

> Doing v1.7–v1.9 first also de-risks v2: the diff machinery (1.7) and the cost headroom
> (1.8) are load-bearing for long unattended runs, and the eval suite (1.9) is the only
> way later releases can be judged on outcomes rather than plumbing.

---

## 0.6 Release map & dependency graph

| Release | Theme | Core change | Effort | Ship now, or gate on adoption? |
| --- | --- | --- | --- | --- |
| **v2.0** | Reversibility | Working-tree checkpoints via a *shadow* git dir; `/rewind` moves files and conversation together | ~2 wk | Ship — precondition for everything else |
| **v2.1** | Plan mode | Propose → approve once → execute, re-prompting only on **deviation** | ~3 wk | Ship — the actual thesis |
| **v2.2** | Verification | A first-class loop stage: run tests/typecheck/lint, self-review the diff, iterate on failure | ~1.5 wk | Ship — cheap, closes the loop v2.1 opens |
| **v2.3** | Economics | Declared parallel-safety, prompt caching, role-based model routing | ~2.5 wk | Ship — cost/latency matter once tasks are 3x longer |
| **v2.4** | Containment | Container/OS sandboxing; `yolo` becomes legitimate | ~2.5 wk | **Gate.** Only build once someone is actually running unattended/`yolo` sessions regularly — no evidence of that yet |
| **v2.5** | Concurrency | Git worktrees, multiple agents, detached runs, task list (**cut candidate**) | ~4 wk | **Gate.** Already the doc's own cut candidate; don't schedule it, revisit if v2.0–v2.3 usage demands it |
| **v2.6** | Headless & team | NDJSON event stream, CI mode, locked org policy, audit log | ~1.5 wk | **Gate.** This is a team/enterprise feature set (D1: solo dev is the audience) — build when there's a team to serve |

**Total for the committed path (v2.0–v2.3): ~9 wk**, plus ~3 wk for v1.7–v1.9.
v2.4–v2.6 add another ~6–8 wk but are deliberately *not* scheduled — see the gating
column. As in `product.md`, treat every estimate here as a relative weight, not a
commitment; v1's phases ran longer than their own estimates in practice.

```
        v1.6 ──▶ v1.7 ──▶ v1.8 ──▶ v1.9
                                     │
                                     ▼
                          v2.0  Reversibility  ◀── everything below depends on this
                            │
                            ▼
                          v2.1  Plan mode
                            │
                ┌───────────┴───────────┐
                ▼                       ▼
              v2.2  Verification      v2.3  Economics        (both touch agent/agent.py,
                │                       │                     config/config.py, main.py,
                └───────────┬───────────┘                     ui/tui.py — real merge
                            ▼                                 contention, not parallel-safe
                                                                for a solo engineer; do
                                                                one at a time even though
                                                                neither hard-depends on
                                                                the other)
                          v2.4  Containment  [gated — see table above]
                            │
                ┌───────────┴───────────┐
                ▼                       ▼
              v2.5  Concurrency       v2.6  Headless & team
              [gated, cut candidate]  [gated — needs a team, not a solo user]
```

**Critical path:** v2.0 → v2.1 → v2.2 → v2.3. Nothing in that chain can be reordered — you
cannot safely delegate without undo, the plan is what defines the delegation boundary, and
verification is what checks it. v2.3 is included in the committed path because task size
only 3x's once v2.1/v2.2 land, and that's when per-turn cost starts to matter; v2.4–v2.6
are real, well-designed releases but are speculative against an audience (unattended
`yolo` users, teams) that doesn't demonstrably exist yet for this project — keep the
designs, don't schedule the work.

---

## 0.7 New invariants introduced by v2

Added to the ten in [`product.md` §11](product.md). Same rule: each gets a named test,
because breaking one presents as model misbehavior rather than a crash.

| # | Invariant | Failure symptom if broken |
| --- | --- | --- |
| **I11** | File state and conversation state rewind **together**, atomically | Agent believes edits exist that were reverted; every subsequent turn is confused |
| **I12** | No mutating tool can execute while the agent is in the `PLANNING` phase | The agent "plans" by doing; plan approval becomes theater |
| **I13** | Results of a parallel batch are appended to history in **call order**, never completion order | Non-reproducible sessions; tool results mismatched to calls |
| **I14** | The approved plan survives compaction verbatim | Agent loses the task mid-execution and improvises |
| **I15** | Verification only runs commands declared in config — never model-authored ones | Verification becomes an approval bypass for arbitrary shell |
| **I16** | The shadow repo never writes to the user's `.git`, index, stash, or reflog | Agent corrupts real git state; catastrophic loss of trust |
| **I17** | A parallel batch contains only auto-approved actions | Multiple simultaneous approval prompts; UI deadlock |

---

## 0.8 v2 success metrics

v1's metrics still apply. These are the ones that specifically measure whether the thesis
worked.

| Metric | v1.6 baseline (est.) | v2 target | Reads as |
| --- | --- | --- | --- |
| **Approval prompts per completed task** | ~1 per mutation | **< 3 total** | The core thesis. If this doesn't fall ~10×, plan mode failed |
| **% tasks completed with zero mid-run prompts** | ~0% | **> 50%** | True delegation rate |
| **Median turns per completed task** | < 8 | **< 25** | Task size actually grew |
| **`yolo` adoption rate** | (measure it) | **falling** | The clearest signal that friction dropped honestly |
| **First-attempt verification pass rate** | n/a | **> 60%** | Agent quality; low = plan mode is producing bad plans |
| **`/rewind` usage per 10 tasks** | n/a | **< 1** | Rewind is insurance, not a workflow. High = quality problem |
| **Plan deviation rate** (actions outside plan scope) | n/a | **< 15%** | High = plans are too vague to be a boundary |
| **$ per completed task** | (measure it) | **flat or down** despite ~3× turns | Whether v2.3 paid for v2.0–2.2 |

> **The one to watch:** `/rewind` usage. It is the metric most likely to be misread. Rising
> rewind usage does **not** mean the feature is succeeding — it means the agent is producing
> work people reject. Success looks like rewind being available and rarely needed.

---

## 0.9 v2 risk register

| # | Risk | Likelihood | Impact | Mitigation | Release |
| --- | --- | --- | --- | --- | --- |
| V1 | Shadow-repo snapshots are slow on large repos, adding latency to every turn | High | High | Lazy snapshot (only before first mutation of a turn), size guards, exclude patterns, async commit | v2.0 |
| V2 | Shadow repo corrupts or interferes with the user's real git state | Low | **Critical** | Separate `GIT_DIR`, never run in the project's git context, never `git add` into the user's index, integration test asserting the real repo is byte-identical (I16) | v2.0 |
| V3 | Rewind restores files but the user had manual edits in flight | Medium | High | Detect divergence between shadow HEAD and worktree; prompt before clobbering; never rewind silently | v2.0 |
| V4 | Deviation detection is too permissive → plan approval is theater | **High** | **Critical** | Paths scoped by glob (mechanical), commands scoped by exact match only (not family/prefix — see ADR-18a); fail closed on anything undeclared; UI flags wildcard-scoped steps for the human reviewer | v2.1 |
| V5 | Deviation detection is too strict → prompts return, plan mode is pointless | High | High | Tune on real sessions; measure deviation rate; allow scope broadening at approval time | v2.1 |
| V6 | Plan is lost to compaction mid-execution | Medium | High | Pin the plan as a compaction-immune block (I14) | v2.1 |
| V7 | Verification becomes a shell-approval bypass | Medium | Critical | Only config-declared commands, never model-authored (I15) | v2.2 |
| V8 | Parallel execution reorders history or races on the same file | Medium | High | Append in call order (I13); exclude batches touching overlapping paths; auto-approved only (I17) | v2.3 |
| V9 | Compaction invalidates the prompt cache, erasing the savings | High | Medium | Measure cache hit rate; consider compaction cadence tuning; document the interaction | v2.3 |
| V10 | Container sandbox is unusable on Windows or too slow to adopt | Medium | High | Prototype on the Windows dev machine in week 1 of v2.4 before committing to the approach | v2.4 |
| V11 | v2.5 turns into a TUI rewrite and consumes the release | **High** | High | Pre-committed as the cut candidate (D3); timebox and ship v2.6 first if it slips | v2.5 |
| V12 | v2 drifts into the anti-persona v1 explicitly excluded | Medium | High | See below — the human moves up a level, never out | All |

### The anti-persona tension (V12), stated honestly

[`product.md` §2](product.md) explicitly excludes *"the developer who wants a fully
autonomous 'build me an app' button and does not intend to review the output."* Everything
in v2.0–v2.2 moves toward autonomy. Is this drift?

**No — provided the human moves up an abstraction level rather than out of the loop.** In
v2 they still: approve the plan, read the verification report, and review the cumulative
diff. Those are three explicit review gates; v1 had one (per-call approval) that users
routinely disabled.

**But two things follow from that, and both are commitments:**

1. `product.md`'s anti-persona section must be **rewritten** when v2.0 starts. Leaving a
   stale exclusion in the founding document is how teams argue past each other.
2. The day OpenDev ships *"execute without plan approval"*, it has genuinely become a
   different product. That should be a deliberate, documented decision — not something that
   arrives as the default value of a config key.

---

# Part 1 — The thesis releases

> **Format per release:** Goal · Why now · Design · Steps · Files · Breaking changes ·
> Tests · Exit criteria.

---

## v2.0 — Reversibility: working-tree checkpoints

**Goal:** Every agent turn becomes an undoable unit. `/rewind` restores files *and*
conversation to the same point.

**Why now:** It is the precondition for everything else in v2. It also retires the most
prominently hedged limitation in the v1 docs ("checkpoints capture conversation state only
— restoring does **not** revert file edits"), which is currently the single biggest reason
a user cannot leave the agent alone.

### Design

**The shadow repository.** Snapshot the working tree using a git repository whose `GIT_DIR`
lives outside the project:

```
GIT_DIR=<data_dir>/shadow/<repo-fingerprint>/   GIT_WORK_TREE=<config.cwd>
```

Every operation is `git --git-dir=... --work-tree=... <cmd>`. Consequences, and why this
design over the alternatives:

| Property | Why it matters |
| --- | --- |
| Never touches the user's `.git`, index, stash, or reflog | I16 / V2 — the catastrophic failure mode |
| Works in **non-git projects** too (just `git init` the shadow dir) | Reversibility shouldn't require the user to have adopted git |
| Content-addressed and deduplicated by git | Snapshotting an unchanged tree is nearly free |
| Gives diffs, restore, and history for free | ~200 lines of subprocess wrapper instead of a bespoke snapshot store |

Rejected alternatives: copying files to a temp dir (no dedup, no diff, unbounded disk);
using the user's own repo with a `refs/opendev/*` namespace (still writes to their object
store and reflog — V2 risk unacceptable).

**Snapshot timing — lazy, once per turn.** Do not snapshot every turn: a read-only turn has
nothing to capture. Take a snapshot immediately **before the first mutating tool call of a
turn**, tagged with the turn index. Read-only tasks cost zero.

**Rewind granularity is per-turn, not per-tool-call — stated explicitly.** A turn that
makes three mutating calls can only be rewound as a unit; there is no snapshot between
call 1 and call 2 of the same turn to roll back to. This is a deliberate simplification
(one snapshot per turn keeps the hot-path cost bounded and the mental model simple: "undo
the last thing the agent did"), not an oversight — but it should be a stated decision, not
one discovered later while debugging why `/rewind` didn't stop where someone expected.

**Rewind atomicity (I11).** `/rewind <n>` must do both halves or neither:

```
1. verify shadow HEAD matches the worktree (no un-captured manual edits) — else prompt
2. git checkout <snapshot> -- .   +  remove files created after the snapshot
3. truncate conversation history to the matching turn
4. reconcile any dangling tool calls (existing reconcile_interrupt machinery)
```

If step 2 fails, step 3 must not run. A conversation that believes in edits that no longer
exist poisons every subsequent turn.

### Steps

1. **Prototype the shadow repo in isolation** (day 1, before any integration). A script that
   inits a shadow dir, snapshots this repo, mutates a file, diffs, and restores. Assert the
   real `.git` is byte-identical before and after. This is V2 retired on day one.
2. **Build `checkpoint/shadow_repo.py`** — `ShadowRepo` with `init()`, `snapshot(label) ->
   snapshot_id`, `diff(from_id, to_id=None) -> str`, `restore(snapshot_id)`,
   `list_snapshots()`, `is_dirty_vs_head()`.
3. **Fingerprint the repo** by absolute cwd path hash, so two projects never share a shadow
   dir and the same project reuses one across sessions.
4. **Handle exclusions.** Respect the project's `.gitignore`; add built-in excludes
   (`.git/`, `node_modules/`, `__pycache__/`, `.venv/`, build dirs) and a config key
   `[checkpoint] exclude = [...]`. Skip files above `max_file_size` (default 10 MB).
5. **Add a size/latency guard.** Measure snapshot duration; if it exceeds a threshold
   (default 2 s), warn once with instructions to add excludes, and offer
   `[checkpoint] enabled = false`. Never let checkpointing silently make every turn slow (V1).
6. **Wire snapshot into the loop.** In `agent/agent.py`, before dispatching the first
   mutating tool call of a turn, take a snapshot and record `(turn_index, snapshot_id,
   message_index)` on the session.
7. **Run the snapshot off the hot path** where possible — the `git add`/`commit` can be
   awaited concurrently with building the tool invocation, since the tool has not yet
   mutated anything.
8. **Extend `PersistenceManager`** to a versioned snapshot format (`format_version: 2`)
   carrying the checkpoint index. v1 files load as conversation-only with a notice.
9. **Implement `/rewind [n]`** with the atomic sequence above; default `n = 1` (undo the
   last turn). Show what will be reverted (file list + turn summary) and require
   confirmation.
10. **Implement divergence detection (V3).** Before restoring, compare worktree to shadow
    HEAD. If the user edited files by hand mid-run, show them and require explicit
    confirmation. Never clobber silently.
11. **Reimplement `/diff`** (from v1.7) on top of `ShadowRepo.diff()` — cumulative session
    changes, properly deduplicated, with the same rendering as approval prompts.
12. **Add `/checkpoints` file-awareness** — the existing conversation checkpoints gain an
    associated snapshot id, so `/restore` now restores both. Document the semantic change
    loudly.
13. **Garbage-collect old shadow repos** — prune snapshots older than N days / above a size
    cap on startup, in the background.
14. **Update the docs** to delete the "does not revert file edits" limitation, and add a
    clear statement of what rewind *cannot* undo (shell side effects: network calls,
    database writes, pushed commits, deleted files outside cwd).

### Files

**New:** `checkpoint/__init__.py`, `checkpoint/shadow_repo.py`, `checkpoint/manager.py`,
`test/test_checkpoint.py`
**Changed:** `agent/agent.py` (snapshot hook), `agent/session.py` (checkpoint manager),
`agent/persistence.py` (format v2), `config/config.py` (`CheckpointConfig`),
`main.py` (`/rewind`, `/diff`), `ui/tui.py` (rewind confirmation + diff rendering)

### Breaking changes

- Snapshot format v1 → v2 (backward-compatible read).
- `/restore` now restores files as well as conversation — a **semantic** change to an
  existing command. Consider renaming v1's behavior to `/restore --conversation-only`.

### Tests

- The real `.git` is byte-identical after a full snapshot/restore cycle (**I16**).
- Snapshot → mutate → rewind restores file content exactly, including created and deleted files.
- Rewind truncates conversation to the matching turn (**I11**), and a failed file restore
  aborts before touching the conversation.
- Works in a non-git project directory.
- Divergence detection triggers on a manual out-of-band edit.
- Read-only turns produce zero snapshots.
- Snapshot latency on a 10k-file repo stays under the guard threshold.

### Exit criteria

- [ ] `/rewind` restores files and conversation atomically, in a git and a non-git project.
- [ ] The user's real git state is provably untouched.
- [ ] Read-only turns add no measurable latency; mutating turns add < 200 ms on a typical repo.
- [ ] `/diff` shows an accurate cumulative session diff.
- [ ] The v1 limitation is deleted from the README, replaced by an accurate statement of
      what rewind cannot undo.

---

## v2.1 — Plan mode: moving the approval unit

**Goal:** The agent proposes a structured plan; the human approves it once; the agent
executes it, re-prompting **only** when it needs to act outside the approved scope.

**Why now:** This is the actual interaction-model change — the release that moves the
approval unit from *call* to *task*. It requires v2.0 because approving a 40-step plan is
only rational if the whole thing is undoable.

> **The hard part is not the plan. It is deviation detection.** Approving a plan reduces
> prompts only if the agent reliably asks again when it needs to do something the plan did
> not cover. Get that wrong in the permissive direction and you have shipped `yolo` with
> extra ceremony (V4). Everything below is designed around that one problem.

### Design

**A phase state machine on the agent.** `AgentPhase = PLANNING | AWAITING_APPROVAL |
EXECUTING | VERIFYING (v2.2) | DONE`.

**Planning is enforced by the tool set, not by prompting (I12).** During `PLANNING` the
registry exposes only read-kind tools plus `submit_plan`. The agent physically *cannot*
mutate while planning. Instructing a model not to act and hoping is not a control.

**The plan is data, not prose:**

```python
@dataclass
class PlanStep:
    id: str
    description: str
    rationale: str
    target_paths: list[str]      # files it expects to read/write
    commands: list[str]          # exact command strings it expects to run (not families)
    status: Literal["pending", "active", "done", "failed", "skipped"]
    acceptance: str | None       # how we'll know this step worked (feeds v2.2)

@dataclass
class Plan:
    id: str
    goal: str
    steps: list[PlanStep]
    approved_at: datetime | None
    scope: PlanScope             # derived, not model-authored
```

**`PlanScope` is derived mechanically, never self-reported.** This is the crux of V4. Do
not ask the model "is this action in the plan?" — it will say yes. Instead compute the scope
from the approved plan's declared `target_paths` and `commands`.

**Files and commands are scoped very differently, because they carry very different
confidence.** An earlier version of this design used a single mechanism — glob-match paths,
prefix-match commands — but prefix matching a command tells you almost nothing about its
blast radius: `npm run build` or `git filter-branch` can touch anything on disk, so either
the matcher is permissive (V4: deviation detection is theater) or nearly every real command
gets classified "ambiguous" and prompts anyway (V5: plan mode is per-call approval with
extra ceremony). Splitting the two removes the false confidence:

```python
@dataclass
class PlanScope:
    path_globs: set[str]           # expanded from target_paths, plus the dirs they live in
    exact_commands: set[str]       # e.g. {"pytest tests/test_auth.py", "ruff check ."} —
                                    # the literal strings the plan declared, not families

    def covers(self, tool_name: str, params: dict) -> bool: ...
```

- **File mutations** are scoped by `path_globs`, mechanically checkable and high-confidence
  — this part of the original design holds up.
- **Commands are scoped by exact string match against what the plan declared**, not a
  prefix or family. A command already classified `known-safe` by `safety/commands.py`
  (§Phase 5 of `product.md`) stays free regardless of the plan, exactly as it is today. A
  command that is `unknown` runs in-scope **only if it exactly matches (or is a documented
  variant of, e.g. same binary + same flags with a different file argument inside
  `path_globs`) a command string the plan declared** — anything else, including a plausible
  build/package-manager invocation the model didn't spell out verbatim, prompts.

**Honest limitation, stated rather than assumed away:** this means shell-heavy plans (build
steps, migrations, package-manager scripts) will still prompt more than file-edit-heavy
plans, because their blast radius genuinely can't be derived mechanically from a command
string. The exit criterion "20-step refactor completes with exactly one approval" is
realistic for a plan dominated by file edits and known-safe commands; it is not a promise
for plans centered on arbitrary shell invocations. `revise_plan` (below) is the intended
relief valve for that gap, not `PlanScope` itself.

**The plan-review UI must flag overly broad scope to the human**, not just compute it
silently. A plan whose `target_paths` includes `.`, `**`, or a repo root, or whose
`commands` includes a bare wildcard, should render with a visible warning at approval time
(*"this step's scope covers the entire repository"*) — the human approving the plan is
still the actual safety control, and a scope that's technically "derived mechanically" but
practically unlimited defeats the point just as surely as self-reported scope would.

`ApprovalManager` consults `PlanScope` first when the policy is `on-plan`:

| Situation | Outcome |
| --- | --- |
| Read-kind tool | allow (reads are always free) |
| Mutation with path inside `path_globs` | allow silently, report in the step timeline |
| Mutation with path outside `path_globs` | **prompt**, labelled *"not in the approved plan"* |
| Command already classified known-safe (§Phase 5) | allow, unchanged from v1 behavior |
| Command exactly matching a declared plan command | allow silently |
| Any other command (including plausible but undeclared build/package invocations) | **prompt** — fail closed (V4) |
| Dangerous command | reject (deny-list still wins over everything) |

**`revise_plan` is the honest escape hatch.** Rather than only prompting the user when the
agent goes out of scope, give the agent a tool to *request an amendment* with a reason. The
UI shows a small diff of the plan change. This converts the common case ("I discovered the
config also lives in a second file") from an interruption into a one-key approval, which is
the difference between V5 (too strict) and a usable product.

**The plan is compaction-immune (I14).** It is pinned in context as a structured block that
`replace_with_summary` must preserve verbatim. The plan *is* the externalized working memory
for long tasks — losing it to a summarizer defeats the release.

### Steps

1. **Define `agent/plan.py`** — `Plan`, `PlanStep`, `PlanScope`, status transitions,
   serialization for persistence.
2. **Add `AgentPhase`** to `Session` and thread it through `AgentEvent` so the UI always
   knows which phase it is rendering.
3. **Implement planning-phase tool filtering** in `ToolRegistry` — a `phase=` argument to
   schema listing so `get_schemas()` returns only read tools + `submit_plan` while planning
   (**I12**). Enforce again at `invoke` so it is not merely a prompting convention.
4. **Build the `submit_plan` tool** — Pydantic schema mirroring `Plan`, with field
   descriptions that teach the model what a good step looks like (specific paths, one
   concern per step, an acceptance criterion). Treat these descriptions as prompt
   engineering; they determine plan quality more than any code here.
5. **Build the `revise_plan` tool** — add/modify/remove steps with a stated reason. Returns
   a pending revision that requires approval before scope expands.
6. **Implement `PlanScope` derivation.** Expand `target_paths` (glob, plus containing
   directory for new-file creation) into `path_globs`. Store `commands` verbatim as
   `exact_commands` — no family/prefix normalization, per the design note above. Write this
   as a pure function with heavy unit tests — it is the security boundary.
7. **Add `ApprovalPolicy.ON_PLAN`** and implement the decision table above in
   `ApprovalManager`. Keep every v1 policy working unchanged.
8. **Decide the default policy.** Recommendation: keep `on-request` as the default for
   short prompts, and **auto-enter plan mode when the model's first response requests more
   than N (default 3) mutations or the user explicitly types `/plan`.** Forcing planning on
   "fix this typo" would be the fastest way to make people hate the release.
9. **Emit new events:** `plan_proposed`, `plan_approved`, `plan_revised`, `plan_rejected`,
   `plan_step_started`, `plan_step_completed`, `plan_deviation`.
10. **Build the plan review UI.** Render the plan as a numbered, readable list; support
    `a` (approve), `e` (edit — open `$EDITOR` with the plan as markdown), `r` (reject with
    feedback that goes back to the model as a message), `q` (drop to normal mode).
    **The edit path matters more than it looks:** it is what converts "the agent's plan is
    80% right" from a rejection into a 10-second fix.
11. **Build the execution timeline UI** — a persistent, compact plan panel showing step
    status live. This replaces the per-call approval prompts as the user's sense of control:
    they are not being asked, but they can always see where the agent is.
12. **Pin the plan in `ContextManager`** as a protected block that compaction preserves
    verbatim (**I14**).
13. **Persist the plan** with the session (format v2 already exists from v2.0) so
    `/resume` restores an in-flight plan.
14. **Wire the existing `todos` tool to the plan** — or deprecate it in favor of the plan.
    Two competing task-state mechanisms will confuse the model. Recommendation: `todos`
    becomes the *intra-step* scratchpad; the plan is the task structure.
15. **Add slash commands:** `/plan` (force plan mode for the next prompt), `/plan show`,
    `/plan abort`.
16. **Instrument the deviation rate** — log every scope check outcome. This is the number
    that tells you whether V4 or V5 is happening, and you cannot tune the release without it.

### Files

**New:** `agent/plan.py`, `tools/builtin/submit_plan.py`, `tools/builtin/revise_plan.py`,
`ui/plan_view.py`, `test/test_plan.py`, `test/test_plan_scope.py`
**Changed:** `agent/agent.py` (phase machine), `agent/session.py`, `agent/events.py`,
`safety/approval.py` (scope-aware decisions), `tools/registry.py` (phase filtering),
`context/manager.py` (pinned block), `config/config.py`, `main.py`, `ui/tui.py`

### Breaking changes

- `ApprovalPolicy` semantics extended; `ON_PLAN` added.
- `ToolRegistry.get_schemas()` / `invoke()` signatures gain a phase argument.
- `todos` role changes (documented, not removed).

### Tests

- No mutating tool is reachable during `PLANNING`, at both the schema and invoke layers (**I12**).
- `PlanScope.covers()` decision matrix: in-scope write, out-of-scope write, parent-dir write,
  new file in a declared dir, known-safe command (always allowed), exact declared-command
  match (allowed), undeclared command incl. plausible build/package invocations (→ prompt).
- The review UI renders a visible warning for a plan step whose scope is a wildcard/repo-root.
- Approving a plan then executing it produces zero prompts when the agent stays in scope.
- An out-of-scope mutation prompts and is labelled as a deviation.
- The deny-list still rejects dangerous commands **inside** an approved plan.
- The plan survives a forced compaction verbatim (**I14**).
- Reject-with-feedback returns the feedback to the model and re-plans.
- Plan round-trips through save/resume mid-execution.

### Exit criteria

- [ ] A 20-step refactor completes with exactly one approval interaction.
- [ ] Every out-of-scope mutation is caught and prompted — verified by an adversarial test
      where the model deliberately strays.
- [ ] Deviation rate is measurable and under 15% on real sessions.
- [ ] `/plan` edit flow round-trips through `$EDITOR`.
- [ ] Short single-step prompts never enter plan mode.

---

## v2.2 — Verification: evidence before "done"

**Goal:** The agent must produce evidence that the task succeeded before it claims to be
finished — and iterate on its own failures rather than declaring victory.

**Why now:** Delegation without verification is hope. This is the release that converts
"trust the model" into "the model produced evidence." It needs v2.0 (for the cumulative
diff to self-review) and v2.1 (the plan defines what done means).

**It is also the cheapest release in v2** — `shell` and hooks already exist. The novelty is
making verification a **loop stage with its own events**, because a hook cannot make the
agent iterate.

### Design

**A new terminal stage in the loop.** Today the loop exits when the model stops requesting
tools. In v2.2 that becomes a transition into `VERIFYING`:

```
model stops requesting tools
        │
        ▼
   VERIFYING ── run declared commands (test / typecheck / lint / build)
        │       + self-review the cumulative diff (from v2.0's ShadowRepo)
        │
        ├── all pass ──▶ emit evidence ──▶ DONE
        └── failure ───▶ inject results as a user message ──▶ back to EXECUTING
                          (bounded by max_verify_attempts, default 2)
```

**Configuration:**

```toml
[verify]
enabled = true
auto_detect = true              # infer from the repo if commands are unset
max_attempts = 2
self_review = true              # LLM reviews the cumulative diff
test = "python test/run_all.py"
typecheck = "mypy ."
lint = "ruff check ."
```

**Auto-detection** covers the common cases so verification works with zero configuration:
`test/run_all.py` or `pytest` (Python), `package.json` scripts (Node), `cargo test`,
`go test ./...`, `Makefile` targets. Zero-config is what determines adoption here.

**Security (I15/V7): only config-declared commands run.** The model never supplies a
verification command. If it could, verification would be a clean bypass around the entire
approval system — "run this as a test." Config-declared commands are user-authored and
therefore auto-approved; anything else is not verification.

**Self-review is a separate LLM call** over the cumulative diff with a review-shaped prompt
("find bugs, missed cases, and unrelated changes in this diff"). Route it to the strong
model even when workers are cheap (v2.3) — this is the last line of defense before a human
sees the work.

### Steps

1. **Add `VerifyConfig`** to `config/config.py` with the schema above.
2. **Build `verify/detector.py`** — repo inspection returning candidate commands with a
   confidence level. Run once at `Session.initialize()`; show what was detected in `/config`
   so it is never a mystery.
3. **Build `verify/runner.py`** — execute declared commands sequentially with per-command
   timeouts, capture stdout/stderr/exit code, and produce a structured `VerifyReport`
   (per-check status, duration, truncated output, and a failure excerpt chosen for the
   model rather than the human — the first failing assertion, not 400 lines of trace).
4. **Add the `VERIFYING` phase** to the agent state machine and the transition described above.
5. **Enforce I15** — the runner accepts commands only from config, never from tool params or
   model output. Assert this in code, not just by convention.
6. **Implement the failure-feedback loop** — inject a structured failure summary as a user
   message and return to `EXECUTING`, bounded by `max_attempts`. On exhaustion, stop and
   report honestly: *"verification still failing after 2 attempts,"* with the report. Never
   silently give up and print a success message.
7. **Implement self-review** — pull the cumulative diff from `ShadowRepo.diff()`, run the
   review prompt, and surface findings as part of the report. Treat findings as advisory
   (shown to the user), not as automatic rework, until the false-positive rate is known.
8. **Feed per-step `acceptance` criteria** from the v2.1 plan into the report so the user can
   see each declared outcome checked off.
9. **Emit events:** `verifying`, `verify_check_started`, `verify_check_completed`,
   `verify_passed`, `verify_failed`, `verify_skipped`.
10. **Design the evidence panel** — the end-of-task summary the user actually reads:
    what changed (file count + diff stat), what was verified (check → pass/fail + duration),
    what the self-review found, and what the agent could not verify. **This panel is the
    product surface of the entire v2 thesis** — it is what replaces watching the stream.
    Budget real design time here, not an afterthought.
11. **Make it skippable and explicit:** `/verify off|on|now`, and `--no-verify`. Always show
    *"verification skipped"* rather than implying success.
12. **Never verify on read-only tasks** — a question that touched no files should not run the
    test suite.
13. **Handle the slow-suite case.** If verification exceeds a threshold, stream progress and
    allow `Ctrl+C` to skip verification without cancelling the task.

### Files

**New:** `verify/__init__.py`, `verify/config.py`, `verify/detector.py`, `verify/runner.py`,
`verify/report.py`, `ui/evidence_panel.py`, `test/test_verify.py`
**Changed:** `agent/agent.py` (phase + feedback loop), `agent/events.py`, `config/config.py`,
`main.py`, `ui/tui.py`

### Breaking changes

None to public contracts. `agent_end` gains a `VerifyReport` payload (additive).

### Tests

- A model-authored command is rejected by the runner (**I15**) — the security test.
- A failing test suite triggers exactly one retry cycle at `max_attempts = 2`, then reports
  failure honestly.
- Auto-detection finds the right command in Python, Node, Rust, and Go fixture repos.
- Read-only tasks skip verification entirely.
- Verification timeout produces a partial report, not a hang.
- A verification failure never marks the task complete.

### Exit criteria

- [ ] With zero configuration, verification runs the correct test command in a Python repo.
- [ ] A failing build causes the agent to iterate and fix, not to declare success.
- [ ] The evidence panel gives a reviewer everything needed to accept or `/rewind`, without
      scrolling the transcript.
- [ ] Verification cannot execute a command the user did not declare.

---

# Part 2 — The amplifiers

---

## v2.3 — Economics: parallelism, caching, model routing

**Goal:** Make the longer tasks that v2.0–v2.2 enable affordable and fast enough to be
worth doing.

**Why now:** Ordering matters — optimizing before tasks got long would have optimized the
wrong thing. Now a task is 25+ turns, so per-turn cost and latency are the binding
constraint. Target: **$ per completed task flat or falling despite ~3× the turns.**

Three independent workstreams; ship them separately.

### 2.3a — Declared parallel execution

v1.8 already parallelizes `READ`-kind tools. This generalizes it and is the change that
breaks the `Tool` ABC.

1. **Add `parallel_safe: bool = False`** to the `Tool` base class. Default `False` — fail
   closed; a third-party tool that does not know about the property gets serialized, which
   is correct and safe.
2. **Set `parallel_safe = True`** on `read_file`, `list_dir`, `grep`, `glob`, `web_search`,
   `web_fetch`. Leave writes, shell, and memory `False`.
3. **Add path-conflict detection** — never batch two calls whose resolved paths overlap,
   even if both are marked safe.
4. **Restrict batches to auto-approved actions (I17)** — anything that would prompt falls
   back to sequential execution. Four simultaneous approval prompts is a UI deadlock.
5. **Execute with `asyncio.TaskGroup`**, then **append results in original call order
   (I13)**, never completion order. Non-deterministic history makes sessions
   irreproducible and breaks I1's pairing guarantees.
6. **Bound concurrency** (`max_parallel_tools`, default 4) so a model requesting 30 reads
   does not exhaust file handles or rate limits.
7. **Render the batch as a group in the UI** with individual per-call status.

### 2.3b — Prompt caching

8. **Audit prefix stability.** The system prompt + tool inventory must be byte-identical
   turn to turn. Anything volatile (timestamps, cwd state, context percentage) must be moved
   out of the prefix — a single changing character invalidates the whole cache.
9. **Apply provider cache markers** where supported, gated by capability detection since
   OpenDev is provider-neutral (this is a real cost of that principle; accept it).
10. **Measure the hit rate** and expose it in `/stats`. An unmeasured cache is an assumed cache.
11. **Document the compaction interaction (V9):** compaction rewrites history and destroys
    the cache. Note it, measure it, and consider whether the compaction threshold should
    account for cache economics.

### 2.3c — Role-based model routing

12. **Change `Config.model` from a single `ModelConfig` to a role map** with roles:
    `planner`, `worker`, `compactor`, `subagent`, `reviewer`. Keep a bare `[model]` block
    working as the default for every unset role — backward compatible for every existing user.
13. **Set sensible defaults:** `compactor` → cheap (it is summarization); `subagent` → cheap
    (bounded, well-specified work); `planner` and `reviewer` → strong (these are the
    judgment calls); `worker` → the user's main model.
14. **Thread the role through `LLMClient`** call sites — this is a mechanical but wide change;
    do it as a single reviewable commit.
15. **Report cost by role in `/stats`** so users can see where the money actually goes and
    tune it themselves.

### Files

**Changed:** `tools/base.py` (**ABC break**), all `tools/builtin/*`, `tools/registry.py`,
`agent/agent.py` (batching), `client/llm_client.py` (cache markers, role), `config/config.py`
(role map), `context/compaction.py`, `subagents/subagents.py`, `ui/tui.py`, `main.py`
**New:** `test/test_parallel.py`, `test/test_routing.py`

### Breaking changes

- **`Tool` ABC gains `parallel_safe`** — third-party tools must be reviewed (they keep
  working, just serialized).
- **`[model]` config becomes a role map** — old form still supported as the default.

### Tests

- Batch results are appended in call order under artificially randomized completion times (**I13**).
- Overlapping paths are never batched.
- A batch containing a would-prompt action falls back to sequential (**I17**).
- A tool without `parallel_safe` (simulating a v1 third-party tool) is serialized.
- Role routing sends compaction to the configured cheap model.
- Cache hit rate is non-zero across a 5-turn session with a stable prefix.

### Exit criteria

- [ ] Read-heavy turns show a measurable wall-clock reduction (target: ≥ 40% on a 5-read turn).
- [ ] Prompt cache hit rate > 70% on multi-turn sessions without compaction.
- [ ] $ per completed task is flat or lower than v2.2 despite longer tasks.
- [ ] All v1-era tools continue to work unmodified.

---

## v2.4 — Containment: real sandboxing

**Goal:** Bound the blast radius of an unattended run at the OS level, so `yolo` becomes a
legitimate mode rather than a footgun.

**Why now:** v2.0–v2.3 mean the agent runs longer with less supervision. The deny-list is a
pattern matcher — a good first line, but not a boundary. Containment is the backstop.

**Default: container-first (D2)** — it works on the Windows development machine, and OS-level
primitives (landlock/seccomp on Linux, `sandbox-exec` on macOS) are Unix-only. Ship
container mode everywhere, add OS mode as a faster Unix path later.

### Steps

1. **Prototype on Windows in week 1, before committing** (V10). If Docker Desktop latency
   makes per-command execution unusable, the design must change to
   "run the whole agent inside the container" — a very different integration. Find that out
   in days, not weeks.
2. **Add `[sandbox]` config:** `mode = "off" | "container" | "os"`, `image`, `mounts`,
   `network = "off" | "allowlist" | "on"`, `allowed_hosts`.
3. **Build `sandbox/backend.py`** — an abstract `SandboxBackend` with `run(command, cwd,
   env, timeout) -> result`, so the three modes are interchangeable and `off` is just a
   passthrough to today's behavior.
4. **Implement `ContainerBackend`** — a long-lived container per session with the project
   bind-mounted at the same path, commands executed via exec. Long-lived, not
   per-command: container start latency per shell call would be intolerable.
5. **Scope what is sandboxed.** Recommendation: **sandbox `shell` only.** File tools operate
   on the host mount directly, and the TUI stays on the host. This is far simpler than
   containerizing the whole agent, and shell is where the unbounded risk lives.
6. **Implement network policy** — deny by default inside the sandbox, with an allowlist.
   Note honestly that `web_fetch`/`web_search` run outside the sandbox on the host.
7. **Implement `OSBackend`** (Linux/macOS) — `landlock`/`seccomp` or `sandbox-exec` profiles
   restricting writes to cwd. Much lower latency than containers where available.
8. **Couple sandbox state to approval policy.** `yolo` with `sandbox = off` must print a
   prominent warning and require an explicit opt-in flag. The *point* of v2.4 is that
   `yolo` finally has a legitimate configuration — make that pairing visible.
9. **Show sandbox status in the TUI header** next to the MCP indicator. Containment the user
   cannot see is containment they will not trust.
10. **Degrade gracefully** — if the container runtime is unavailable, fall back to `off`
    with a loud warning and (under `yolo`) refuse to start. Never silently run unsandboxed
    when the user asked for a sandbox.
11. **Document the honest limits:** the host mount is writable, so a sandboxed command can
    still damage the project (that is what v2.0's rewind is for); Windows OS-level
    containment is weak; MCP servers run outside the sandbox.

### Files

**New:** `sandbox/__init__.py`, `sandbox/backend.py`, `sandbox/container.py`,
`sandbox/os_backend.py`, `test/test_sandbox.py`
**Changed:** `tools/builtin/shell.py`, `config/config.py`, `safety/approval.py`
(yolo/sandbox coupling), `ui/tui.py`, `agent/session.py` (lifecycle)

### Tests

- A command attempting to write outside the mounted project fails under `container` mode.
- Network access is blocked under `network = "off"`.
- Missing container runtime degrades to `off` with a warning, and blocks `yolo`.
- Sandbox teardown leaves no orphaned containers after a crash.
- `mode = "off"` is byte-identical in behavior to v2.3.

### Exit criteria

- [ ] `shell` executes inside a container on Windows, macOS, and Linux.
- [ ] An escape attempt (write outside cwd, unlisted network host) is blocked and reported.
- [ ] Per-command overhead is under 300 ms with a warm container.
- [ ] `yolo` + sandbox is documented as the intended unattended configuration.

---

## v2.5 — Concurrency: worktrees and multi-task

> **Cut candidate (D3).** This is the largest and riskiest item in v2 and it changes the
> product's shape: the UI stops being a conversation and becomes a task manager. If v2 is
> running late, **cut this and ship v2.6** — nothing else depends on it.

**Goal:** Run several agents on the same repository at once, isolated from each other, with
detached execution and completion notification.

**Why now:** Once a task is delegated end-to-end (v2.0–2.2), the natural next question is
"why am I waiting for it?" This is the release that answers it.

### Steps

1. **Design the isolation unit: one git worktree per task.** `git worktree add
   <data_dir>/worktrees/<task_id> -b opendev/<task_id>` gives each agent its own checkout on
   its own branch. The deliverable becomes a branch the user reviews and merges — which fits
   existing developer workflow instead of inventing one.
2. **Compose worktrees with v2.0's shadow repo** — each worktree gets its own shadow, so
   rewind stays per-task.
3. **Build `tasks/manager.py`** — spawn/track/cancel N `Session` objects, each with its own
   `Agent`, worktree, plan, and event stream.
4. **Bound concurrency** (`max_concurrent_tasks`, default 3) — API rate limits and machine
   resources are both real ceilings.
5. **Implement detached execution** — start a task, return to the prompt, receive a
   notification on completion. This is the actual user-facing win.
6. **Design the task-list UI** — `/tasks` showing id, goal, phase, turn count, cost, status;
   `/attach <id>` to view a live transcript; `/detach` to return. **Timebox this.** It is
   the part that will consume the release if allowed to (V11).
7. **Handle plan approval for detached tasks** — a queue of pending approvals surfaced when
   the user returns. A detached task that silently blocks on a prompt is worse than no
   detachment at all.
8. **Implement task completion review** — show the branch, the diff, and the evidence panel;
   offer merge, keep-branch, or discard.
9. **Handle cleanup** — remove worktrees and branches on discard; garbage-collect abandoned
   tasks; never leave stale worktrees in the user's repo (this will be the top bug report).

### Exit criteria

- [ ] Three tasks run concurrently in isolated worktrees without interfering.
- [ ] A detached task notifies on completion and its work is reviewable as a branch.
- [ ] Cancelling a task cleans up its worktree and branch completely.
- [ ] Single-task usage is not made worse by the multi-task machinery.

---

## v2.6 — Headless & team surface

**Goal:** OpenDev becomes usable from CI, from scripts, and under organizational policy.

**Why now:** It is the commercial and adoption surface, and it is **nearly free
architecturally** — `AgentEvent` was designed from the start as the agent's only external
interface precisely so a non-TUI consumer could exist. This release collects the payoff.

### Steps

1. **Implement `--headless --format=json`** — serialize every `AgentEvent` to NDJSON on
   stdout, one event per line, with a documented and versioned schema. Human-readable logs
   go to stderr so stdout stays machine-parseable.
2. **Define meaningful exit codes** — `0` success, `1` agent error, `2` turn limit,
   `3` verification failed, `4` approval required but non-interactive, `5` budget exceeded.
   CI integration lives or dies on these.
3. **Implement budget guards** — `--max-cost`, `--max-turns`, `--max-duration`. Halt cleanly
   with a report when exceeded. A runaway agent in CI is a billing incident.
4. **Define non-interactive approval semantics** — in headless mode there is no human, so
   the policy must be explicit: `--approval=never` (deny and report) or `--approval=plan`
   with a pre-supplied approved plan file. Never silently auto-approve because no one is
   watching; that is exactly backwards.
5. **Add a locked policy layer to the config loader.** Today later layers override earlier
   ones. Add an **enterprise layer that project config cannot override** — a real change to
   `config/loader.py`'s precedence model, with locked keys declared explicitly. Without
   this, "org policy" is a suggestion.
6. **Ship org-lockable keys:** `approval_policy` floor, `sandbox.mode` floor, deny-list
   additions, `allowed_tools`, permitted MCP servers, model allowlist.
7. **Implement a structured audit log** — JSONL of every tool call, approval decision (and
   who/what made it), verification result, plan approval, and cost. This is the concrete
   answer to the platform-lead persona's JTBD in `product.md` §2.
8. **Add a GitHub Action / CI recipe** — the canonical example being an agent that opens a
   PR with a verification report attached. A headless mode without a worked example gets no
   adoption.
9. **Document the security model for CI** — credential handling, sandbox requirements,
   and an explicit warning about running an agent on untrusted PR content (prompt injection
   from a fetched page or a repo file is a live threat once no human is watching).

### Files

**New:** `headless/emitter.py`, `audit/logger.py`, `test/test_headless.py`,
`test/test_policy_lock.py`, `.github/workflows/opendev-example.yml`
**Changed:** `main.py` (flags, exit codes), `config/loader.py` (**locked layer**),
`safety/approval.py` (non-interactive), `agent/events.py` (serialization)

### Exit criteria

- [ ] A CI job runs a task headlessly and fails the build on verification failure.
- [ ] Event NDJSON is stable, versioned, and documented.
- [ ] A project config demonstrably cannot weaken an enterprise-locked policy.
- [ ] The audit log reconstructs a full session: every tool call, decision, and cost.

---

# Part 3 — Cross-cutting

## Migration & backward compatibility

| Surface | Change | Compatibility approach |
| --- | --- | --- |
| Session/checkpoint snapshots | v1 → v2 (adds checkpoint index, plan) | Versioned format; v1 files load conversation-only with a notice |
| `/restore` | Now restores files too | Keep `--conversation-only` for the v1 behavior; announce loudly in release notes |
| `ApprovalPolicy` | `ON_PLAN` added; semantics extended | All v1 policies behave identically |
| `[model]` config | Becomes a role map | Bare `[model]` continues to work as the default for all roles |
| `Tool` ABC | Gains `parallel_safe` | Defaults to `False`; v1 third-party tools work, just serialized |
| `ToolRegistry` signatures | Gain a phase argument | Default value preserves v1 call sites |
| `todos` | Role narrows to intra-step scratchpad | Tool remains; documentation updated |
| `config.toml` | New `[checkpoint]`, `[verify]`, `[sandbox]` sections | All optional with safe defaults |

**Rule:** a user upgrading from v1.6 with an existing `config.toml` and no changes should
get a working agent that behaves like v1.6 plus reversibility. **v2 features are opt-in at
first, default-on only after a release of real-world use.**

## Testing strategy for v2

The v1 harness (self-contained assertion scripts + `run_all.py`, ~270 checks) stays. Additions:

1. **One named test per new invariant** (I11–I17), following the v1 convention.
2. **Fixture repositories** under `test/fixtures/` — a git repo, a non-git directory, a
   large repo (for snapshot latency), and Python/Node/Rust/Go repos for verify auto-detection.
3. **An adversarial model harness.** Extend the scripted fake client with a "misbehaving
   model" that deliberately strays outside plan scope, requests dangerous commands inside an
   approved plan, and claims success on failing tests. **These are the tests that prove v2's
   safety story**, and they are only possible because the fake client exists.
4. **Property tests for `PlanScope.covers()`** — it is a security boundary; example-based
   tests alone will miss cases.
5. **Concurrency stress tests** for parallel batching with randomized completion order (I13).
6. **A "real git untouched" integration test** run on every CI job (I16) — the highest-cost
   failure in v2.
7. **Cost regression tracking** — record tokens per fixture task per release, and fail CI on
   a large regression. Economics is a feature; treat it like one.
8. **Cross-platform CI stays mandatory** — v2 adds git subprocess handling, containers, and
   worktrees, all of which diverge on Windows.

## Documentation debt created by v2

Track these as work items; each is a real deliverable, not a footnote.

1. **Rewrite `product.md` §2's anti-persona** when v2.0 starts (see V12).
2. **Delete the "checkpoints do not revert file edits" limitation** — and replace it with an
   accurate statement of what rewind *cannot* undo (shell side effects, network calls,
   pushed commits).
3. **Write the plan-mode mental model doc** — the single biggest conceptual change for
   existing users. Most support questions in v2 will come from here.
4. **Update the extension guide** for `parallel_safe` and phase-aware tools.
5. **Write the security model doc** — deny-list vs. approval vs. plan scope vs. sandbox: four
   layers users will otherwise confuse. One diagram, one page.
6. **Re-record the demo video** — plan approval and the evidence panel are the product now,
   and the v1.6 recording no longer represents it.

---

## Appendix A — v2 decision log

| # | Decision | Alternative rejected | Reason |
| --- | --- | --- | --- |
| ADR-15 | Shadow git repo for working-tree checkpoints | File copies; namespaced refs in the user's repo | Dedup, diff, and restore for free; zero risk to the user's git state (I16) |
| ADR-16 | Snapshot lazily, before the first mutation of a turn | Snapshot every turn | Read-only turns stay free; keeps the latency budget intact |
| ADR-17 | Planning enforced by tool-set restriction | Prompt instructions telling the model not to act | An instruction is not a control (I12) |
| ADR-18 | `PlanScope` derived mechanically from the approved plan | Ask the model whether an action is in-plan | Self-report always says yes; scope is a security boundary (V4) |
| ADR-18a | Commands scoped by exact string match, never by prefix/family | Prefix-match command families (e.g. `npm run`) | A prefix tells you nothing about blast radius; either too permissive (V4) or too strict to be useful (V5) — exact match is honest about what can be checked mechanically |
| ADR-19 | `revise_plan` as an explicit amendment tool | Only prompting on deviation | Converts the common legitimate case from interruption to one keypress (V5); it is also the intended relief valve for the exact-match command limitation above |
| ADR-20 | Verification runs only config-declared commands | Let the agent choose test commands | Otherwise verification is an approval bypass (I15) |
| ADR-21 | Verification is a loop stage, not a hook | Reuse the existing hook system | A hook cannot make the agent iterate on failure |
| ADR-22 | `parallel_safe` defaults to `False` | Default `True` for speed | Fail closed; v1 third-party tools stay correct |
| ADR-23 | Parallel results appended in call order | Completion order | Reproducibility and history/tool-call pairing (I13) |
| ADR-24 | Container-first sandboxing | OS-level primitives first | Works on Windows; OS-level is a Unix-only optimization (D2) |
| ADR-25 | Sandbox `shell` only, not the whole agent | Containerize everything | Far simpler; shell is where the unbounded risk lives |
| ADR-26 | One git worktree + branch per concurrent task | Locking a single checkout | Isolation for free; output fits existing review workflow |
| ADR-27 | Enterprise config layer that projects cannot override | Same precedence for all layers | Org policy that a project can override is not policy |
| ADR-28 | Ship caching / read-parallelism / diff preview as v1.7–v1.8 | Bundle them into v2 | Additive, no contract breaks; users shouldn't wait for a themed release |

---

## Appendix B — new/changed file inventory

```
NEW
├── checkpoint/          shadow_repo.py · manager.py                        [v2.0]
├── agent/plan.py        Plan · PlanStep · PlanScope                        [v2.1]
├── tools/builtin/       submit_plan.py · revise_plan.py                    [v2.1]
├── ui/                  plan_view.py · evidence_panel.py                   [v2.1–2.2]
├── verify/              config.py · detector.py · runner.py · report.py    [v2.2]
├── sandbox/             backend.py · container.py · os_backend.py          [v2.4]
├── tasks/               manager.py · worktree.py                           [v2.5]
├── headless/            emitter.py                                         [v2.6]
├── audit/               logger.py                                          [v2.6]
└── test/                test_checkpoint · test_plan · test_plan_scope ·
                         test_verify · test_parallel · test_routing ·
                         test_sandbox · test_headless · test_policy_lock

CHANGED (by blast radius)
├── agent/agent.py       phase machine · snapshot hook · verify stage ·
│                        parallel batching                       [2.0–2.3]
├── config/config.py     Checkpoint · Verify · Sandbox · model role map ·
│                        locked layer                            [2.0–2.6]
├── safety/approval.py   plan scope · yolo/sandbox coupling ·
│                        non-interactive                         [2.1, 2.4, 2.6]
├── tools/base.py        parallel_safe  ← ABC BREAK              [2.3]
├── tools/registry.py    phase filtering · batch dispatch        [2.1, 2.3]
├── ui/tui.py            plan panel · evidence · rewind · sandbox status ·
│                        task list                               [2.0–2.5]
├── main.py              /rewind · /diff · /plan · /verify · /tasks ·
│                        headless flags                          [2.0–2.6]
├── agent/events.py      ~15 new event types                     [2.0–2.5]
├── agent/persistence.py format v2 · plan · checkpoint index     [2.0–2.1]
├── context/manager.py   pinned compaction-immune plan block     [2.1]
├── client/llm_client.py cache markers · role routing            [2.3]
└── config/loader.py     enterprise locked layer                 [2.6]
```

---

*End of document. Companion: [`product.md`](product.md) — the v1 from-scratch plan.*
