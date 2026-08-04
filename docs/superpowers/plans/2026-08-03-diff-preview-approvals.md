# Diff Preview in Approval Prompts Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Show the user a real diff — not just a file path — when `write_file` or `edit`
needs approval, in both the interactive TUI card and the plain-text fallback, computed
without writing anything to disk.

**Architecture:** `write_file`/`edit` gain a `get_confirmation()` override that computes a
`FileDiff` by reading the current file and reusing the same content-computation logic
`execute()` uses (extracted into a pure `compute_edit()` for `edit`). `ToolConfirmation`
carries the diff through to `main.py`, which caps it for display and renders it in both the
TUI card (already supports this) and the non-tty fallback (currently doesn't).

**Tech Stack:** Python 3.11+, no test framework — this repo's suites are self-contained
scripts using a `check(label, cond)` helper that prints `PASS`/`FAIL` per assertion and
exits non-zero on any failure (see `test/test_tools.py`, `test/test_phase2_ui.py`,
aggregated by `test/run_all.py`). Tasks below follow that pattern, not pytest.

## Global Constraints

- No behavior change for any tool other than `write_file`/`edit`: `ToolConfirmation.diff`
  defaults to `None`.
- `edit`'s `compute_edit()` must be a **pure function** — no filesystem I/O, no `self`,
  callable identically from `execute()` and `get_confirmation()`.
- The approval-card diff display is capped at 60 lines, independent of and smaller than
  `FileDiff.MAX_LINES` (400, which caps `ToolResult.output` shown to the model).
- Every step's test run uses `python test/<file>.py` directly (no pytest, no test
  filtering by name — each `check()` call prints its own PASS/FAIL line).
- Branch: work happens on `feature/diff-preview-approvals` (already created). Commit after
  every task, per the user's standing preference for granular per-todo commit history.

---

### Task 1: Add `diff` field to `ToolConfirmation`

**Files:**
- Modify: `tools/base.py:84-88` (the `ToolConfirmation` dataclass)
- Test: `test/test_phase2_ui.py`

**Interfaces:**
- Produces: `ToolConfirmation(tool_name, params, description, diff: FileDiff | None = None)`
  — every later task relies on this field existing with this default.

- [ ] **Step 1: Write the failing test**

In `test/test_phase2_ui.py`, change the import line (currently `from tools.base import
ToolConfirmation`) to also pull in `FileDiff`:

```python
from tools.base import ToolConfirmation, FileDiff
```

Then add this near the top of `main()`, before the `# ---- command router ----` section:

```python
        # ---- ToolConfirmation.diff field ----
        conf_no_diff = ToolConfirmation("write_file", {"path": "x"}, "d")
        check("ToolConfirmation.diff defaults to None", conf_no_diff.diff is None)
        fd = FileDiff(path=Path("x"), old_content="a\n", new_content="b\n")
        conf_with_diff = ToolConfirmation("write_file", {"path": "x"}, "d", diff=fd)
        check("ToolConfirmation.diff can be set", conf_with_diff.diff is fd)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python test/test_phase2_ui.py`
Expected: crashes before printing any PASS/FAIL lines, with
`TypeError: ToolConfirmation.__init__() got an unexpected keyword argument 'diff'`.

- [ ] **Step 3: Implement the field**

In `tools/base.py`, change:

```python
@dataclass
class ToolConfirmation:
    tool_name: str
    params: dict[str, Any]
    description: str
```

to:

```python
@dataclass
class ToolConfirmation:
    tool_name: str
    params: dict[str, Any]
    description: str
    diff: "FileDiff | None" = None
```

(`FileDiff` is already defined earlier in the same file, at line 27 — no new import
needed.)

- [ ] **Step 4: Run test to verify it passes**

Run: `python test/test_phase2_ui.py`
Expected: `PASS - ToolConfirmation.diff defaults to None`, `PASS - ToolConfirmation.diff can
be set`, and the full suite still reports all-passed (this file also exercises `/help`,
`/approval`, etc. — those must be unaffected).

- [ ] **Step 5: Commit**

```bash
git add tools/base.py test/test_phase2_ui.py
git commit -m "feat: add diff field to ToolConfirmation"
```

---

### Task 2: Extract `compute_edit()` as a pure function in `edit_file.py`

**Files:**
- Modify: `tools/builtin/edit_file.py` (full rewrite of the class body below the imports)
- Test: `test/test_tools.py`

**Interfaces:**
- Consumes: nothing new (stdlib `dataclasses.dataclass` only).
- Produces: `EditError(message: str)` (dataclass) and
  `compute_edit(old_content: str, old_string: str, new_string: str, replace_all: bool) ->
  tuple[str, int] | EditError` — Task 3 calls this directly from `get_confirmation()`.

**Note on behavior:** the current ambiguous-match error text is
`f"old_string matches {count} times in {path}. ..."`. Because `compute_edit()` is pure and
takes no `path`, that message drops the embedded path (the model already knows which file
it called `edit` on from its own tool arguments). No existing test asserts on that exact
string — confirmed by grep before writing this plan — so this is a safe, minor text change,
not a behavior break.

- [ ] **Step 1: Write the failing tests**

Add this new section to `test/test_tools.py`, right after the existing `# ---- edit: no
match ----` block (after the line `check("edit no-match -> error", ...)`):

```python
    # ---- edit_file.compute_edit (pure function, no I/O) ----
    from tools.builtin.edit_file import compute_edit, EditError

    result = compute_edit("alpha\nbeta\n", "alpha", "ALPHA", False)
    check("compute_edit replaces unique string", result == ("ALPHA\nbeta\n", 1))

    result = compute_edit("a b b\n", "b", "B", True)
    check("compute_edit replace_all replaces every occurrence", result == ("a B B\n", 2))

    result = compute_edit("same\n", "same\n", "same\n", False)
    check("compute_edit identical strings -> EditError",
          isinstance(result, EditError) and "identical" in result.message)

    result = compute_edit("hello\n", "zzz", "x", False)
    check("compute_edit no match -> EditError",
          isinstance(result, EditError) and "not found" in result.message.lower())

    result = compute_edit("b b\n", "b", "B", False)
    check("compute_edit ambiguous match -> EditError",
          isinstance(result, EditError) and "matches 2 times" in result.message)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python test/test_tools.py`
Expected: crashes with `ImportError: cannot import name 'compute_edit' from
'tools.builtin.edit_file'`.

- [ ] **Step 3: Implement `compute_edit()` and refactor `execute()` to use it**

Replace the full contents of `tools/builtin/edit_file.py` with:

```python
from dataclasses import dataclass

from pydantic import BaseModel, Field

from tools.base import FileDiff, Tool, ToolInvocation, ToolKind, ToolResult
from utils.paths import ensure_parent_directory, is_binary_file, resolve_path


class EditParams(BaseModel):
    path: str = Field(
        ...,
        description="Path to the file to edit (relative to working directory or absolute)",
    )
    old_string: str = Field(
        "",
        description=(
            "The exact text to find and replace, including all whitespace and indentation. "
            "Leave empty to create a new file with new_string as its content."
        ),
    )
    new_string: str = Field(
        ...,
        description="The replacement text. Can be empty to delete the matched text.",
    )
    replace_all: bool = Field(
        False,
        description=(
            "Replace every occurrence of old_string. If false (default), old_string must "
            "match exactly once."
        ),
    )


@dataclass
class EditError:
    """A pure computation failure from compute_edit — no I/O has happened."""

    message: str


def _no_match_hint(content: str, old_string: str) -> str:
    msg = (
        "old_string not found in the file. The match must be exact, including whitespace, "
        "indentation, and line breaks."
    )
    terms = old_string.split()
    if terms:
        term = terms[0]
        similar = [line for line in content.splitlines() if term in line][:3]
        if similar:
            preview = "\n".join(f"  {line}" for line in similar)
            msg += f"\n\nLines containing '{term}':\n{preview}"
    return msg


def compute_edit(
    old_content: str, old_string: str, new_string: str, replace_all: bool
) -> tuple[str, int] | EditError:
    """Compute the result of an edit without touching disk.

    Returns (new_content, replaced_count) on success, or an EditError describing why
    the edit can't be applied. Pure — safe to call for a confirmation preview as well
    as for real execution.
    """
    if old_string == new_string:
        return EditError("old_string and new_string are identical; nothing to change.")

    count = old_content.count(old_string)
    if count == 0:
        return EditError(_no_match_hint(old_content, old_string))
    if count > 1 and not replace_all:
        return EditError(
            f"old_string matches {count} times. Add surrounding context to make it "
            "unique, or set replace_all=true to replace every occurrence."
        )

    if replace_all:
        return old_content.replace(old_string, new_string), count
    return old_content.replace(old_string, new_string, 1), 1


class EditTool(Tool):
    name = "edit"
    description = (
        "Edit a file by replacing an exact string. old_string must match the file content "
        "exactly (including whitespace and indentation) and must be unique unless replace_all "
        "is true. To create a new file, leave old_string empty. Returns a unified diff."
    )
    kind = ToolKind.WRITE
    schema = EditParams

    async def execute(self, invocation: ToolInvocation) -> ToolResult:
        params = EditParams(**invocation.params)
        path = resolve_path(invocation.cwd, params.path)

        if params.old_string == "" and not path.exists():
            try:
                ensure_parent_directory(path)
                path.write_text(params.new_string, encoding="utf-8")
            except Exception as e:
                return ToolResult.error_result(f"Failed to create file: {e}")

            file_diff = FileDiff(
                path=path,
                old_content="",
                new_content=params.new_string,
                is_new_file=True,
            )
            diff_text = file_diff.to_diff()
            return ToolResult.success_result(
                output=f"Created {path}\n\n{diff_text}" if diff_text else f"Created {path}",
                diff=file_diff,
                metadata={"path": str(path), "created": True},
            )

        if not path.exists():
            return ToolResult.error_result(f"File not found: {path}")
        if not path.is_file():
            return ToolResult.error_result(f"Path is not a file: {path}")
        if is_binary_file(path):
            return ToolResult.error_result(f"Cannot edit binary file: {path.name}")

        if params.old_string == "":
            return ToolResult.error_result(
                f"File already exists: {path}. Provide a non-empty old_string to edit it, "
                "or use write_file to overwrite it."
            )

        try:
            old_content = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            old_content = path.read_text(encoding="latin-1")
        except Exception as e:
            return ToolResult.error_result(f"Failed to read file: {e}")

        result = compute_edit(old_content, params.old_string, params.new_string, params.replace_all)
        if isinstance(result, EditError):
            return ToolResult.error_result(result.message)
        new_content, replaced = result

        try:
            path.write_text(new_content, encoding="utf-8")
        except Exception as e:
            return ToolResult.error_result(f"Failed to write file: {e}")

        file_diff = FileDiff(path=path, old_content=old_content, new_content=new_content)
        diff_text = file_diff.to_diff()
        line_delta = len(new_content.splitlines()) - len(old_content.splitlines())
        output = f"Edited {path} ({replaced} replacement(s), {line_delta:+d} lines)"
        if diff_text:
            output += f"\n\n{diff_text}"

        return ToolResult.success_result(
            output=output,
            diff=file_diff,
            metadata={
                "path": str(path),
                "replaced_count": replaced,
                "line_delta": line_delta,
            },
        )
```

This drops the old private `_no_match_error` method (now the module-level `_no_match_hint`)
and the inline identical/count/ambiguous checks (now inside `compute_edit`). Control flow
order is otherwise unchanged from the current file.

- [ ] **Step 4: Run test to verify it passes**

Run: `python test/test_tools.py`
Expected: all `PASS`, including the 3 pre-existing edit checks (`edit creates new file`,
`edit replaces unique string`, `edit no-match -> error`) and the 5 new `compute_edit`
checks — `N/N passed` with no failures listed.

Also run: `python test/run_all.py` to confirm nothing elsewhere regressed from the file
rewrite (in particular `test_registry.py`, which exercises `edit` through the approval
gate).

- [ ] **Step 5: Commit**

```bash
git add tools/builtin/edit_file.py test/test_tools.py
git commit -m "refactor: extract compute_edit() as a pure function from EditTool.execute()"
```

---

### Task 3: `EditTool.get_confirmation()` — preview diff before writing

**Files:**
- Modify: `tools/builtin/edit_file.py` (add a method to `EditTool`)
- Test: `test/test_tools.py`

**Interfaces:**
- Consumes: `compute_edit`, `EditError` (Task 2); `ToolConfirmation.diff` (Task 1);
  `Tool.get_confirmation(self, invocation) -> ToolConfirmation | None` (base class,
  `tools/base.py:133-143`) — returns `None` if the tool call isn't mutating, otherwise a
  `ToolConfirmation(tool_name=self.name, params=invocation.params,
  description=f"Execute {self.name}")`.
- Produces: `EditTool.get_confirmation()` returning a `ToolConfirmation` whose `.diff` is
  populated when a valid preview exists, `None` (unchanged from base) otherwise.

- [ ] **Step 1: Write the failing tests**

Add this section to `test/test_tools.py`, right after the `compute_edit` section from
Task 2 (need `FileDiff` and `ToolInvocation` already imported — `ToolInvocation` already
is; add `FileDiff` to the existing `from tools.base import ToolInvocation` import line,
making it `from tools.base import ToolInvocation, FileDiff`):

```python
    # ---- edit_file.EditTool.get_confirmation (diff preview, no write) ----
    before = (tmp / "note.txt").read_text()  # "ALPHA\nbeta\n" from the edit test above

    conf = await ed.get_confirmation(inv(path="note.txt", old_string="ALPHA", new_string="OMEGA"))
    check("get_confirmation returns a diff for an in-scope edit",
          conf is not None and conf.diff is not None
          and conf.diff.new_content == "OMEGA\nbeta\n")
    check("get_confirmation does not write the file",
          (tmp / "note.txt").read_text() == before)

    conf = await ed.get_confirmation(inv(path="brand_new.txt", old_string="", new_string="hi\n"))
    check("get_confirmation shows a new-file diff for edit-as-create",
          conf is not None and conf.diff is not None
          and conf.diff.is_new_file and conf.diff.old_content == "")
    check("get_confirmation new-file preview does not create the file",
          not (tmp / "brand_new.txt").exists())

    conf = await ed.get_confirmation(inv(path="note.txt", old_string="", new_string="x"))
    check("get_confirmation: old_string='' on existing file -> no diff",
          conf is not None and conf.diff is None)

    conf = await ed.get_confirmation(inv(path="does_not_exist.txt", old_string="a", new_string="b"))
    check("get_confirmation: missing path -> no diff",
          conf is not None and conf.diff is None)

    conf = await ed.get_confirmation(inv(path="note.txt", old_string="zzz_no_match", new_string="x"))
    check("get_confirmation: no-match -> no diff", conf is not None and conf.diff is None)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python test/test_tools.py`
Expected: `FAIL - get_confirmation returns a diff for an in-scope edit` (and the new-file
one) — the inherited base `get_confirmation()` always returns `diff=None`, so these two
checks fail cleanly; the "no diff" checks already pass trivially against the base
implementation. Confirm the two expected FAILs appear and nothing crashes.

- [ ] **Step 3: Implement `get_confirmation()`**

Add this method to `EditTool` in `tools/builtin/edit_file.py`, after `execute()`:

```python
    async def get_confirmation(self, invocation: ToolInvocation) -> ToolConfirmation | None:
        base = await super().get_confirmation(invocation)
        if base is None:
            return None

        params = EditParams(**invocation.params)
        path = resolve_path(invocation.cwd, params.path)

        if params.old_string == "":
            if path.exists():
                return base  # execute() will error: "file already exists"
            base.diff = FileDiff(
                path=path, old_content="", new_content=params.new_string, is_new_file=True
            )
            return base

        if not path.exists() or not path.is_file() or is_binary_file(path):
            return base  # execute() will error: not found / not a file / binary

        try:
            old_content = path.read_text(encoding="utf-8")
        except Exception:
            return base  # unreadable: fall back to label-only

        result = compute_edit(old_content, params.old_string, params.new_string, params.replace_all)
        if isinstance(result, EditError):
            return base  # no valid preview; execute() will surface the same error

        new_content, _ = result
        base.diff = FileDiff(path=path, old_content=old_content, new_content=new_content)
        return base
```

This requires `ToolConfirmation` in the import line from `tools.base` — update the top of
`tools/builtin/edit_file.py` to:

```python
from tools.base import FileDiff, Tool, ToolConfirmation, ToolInvocation, ToolKind, ToolResult
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python test/test_tools.py`
Expected: all `PASS`, `N/N passed`, no failures.

- [ ] **Step 5: Commit**

```bash
git add tools/builtin/edit_file.py test/test_tools.py
git commit -m "feat: preview diff in EditTool.get_confirmation before writing"
```

---

### Task 4: `WriteFileTool.get_confirmation()` — preview diff before writing

**Files:**
- Modify: `tools/builtin/write_file.py`
- Test: `test/test_tools.py`

**Interfaces:**
- Consumes: `Tool.get_confirmation()` base behavior (same as Task 3); `ToolConfirmation.diff`
  (Task 1).
- Produces: `WriteFileTool.get_confirmation()` returning a populated `FileDiff` for both new
  and existing files.

- [ ] **Step 1: Write the failing tests**

Add this section to `test/test_tools.py`, right after the `# ---- write_file ----` block:

```python
    # ---- write_file.WriteFileTool.get_confirmation (diff preview, no write) ----
    conf = await wf.get_confirmation(inv(path="hello.py", content="print('bye')\n"))
    check("get_confirmation shows diff for overwrite",
          conf is not None and conf.diff is not None
          and conf.diff.old_content == "print('hi')\n"
          and conf.diff.new_content == "print('bye')\n"
          and conf.diff.is_new_file is False)
    check("get_confirmation overwrite preview does not touch the file",
          (tmp / "hello.py").read_text() == "print('hi')\n")

    conf = await wf.get_confirmation(inv(path="brand_new_wf.py", content="x = 1\n"))
    check("get_confirmation shows new-file diff",
          conf is not None and conf.diff is not None
          and conf.diff.old_content == "" and conf.diff.is_new_file is True)
    check("get_confirmation new-file preview does not create the file",
          not (tmp / "brand_new_wf.py").exists())
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python test/test_tools.py`
Expected: `FAIL - get_confirmation shows diff for overwrite` and `FAIL - get_confirmation
shows new-file diff` (inherited base returns `diff=None`); nothing crashes.

- [ ] **Step 3: Implement `get_confirmation()`**

Add this method to `WriteFileTool` in `tools/builtin/write_file.py`, after `execute()`, and
update the import line at the top from
`from tools.base import FileDiff, Tool, ToolInvocation, ToolKind, ToolResult` to
`from tools.base import FileDiff, Tool, ToolConfirmation, ToolInvocation, ToolKind,
ToolResult`:

```python
    async def get_confirmation(self, invocation: ToolInvocation) -> ToolConfirmation | None:
        base = await super().get_confirmation(invocation)
        if base is None:
            return None

        params = WriteFileParams(**invocation.params)
        path = resolve_path(invocation.cwd, params.path)

        old_content = ""
        existed = path.exists()
        if existed:
            try:
                old_content = path.read_text(encoding="utf-8")
            except Exception:
                return base  # unreadable: fall back to label-only

        base.diff = FileDiff(
            path=path, old_content=old_content, new_content=params.content, is_new_file=not existed
        )
        return base
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python test/test_tools.py`
Expected: all `PASS`, `N/N passed`.

Also run: `python test/run_all.py` — full-suite checkpoint now that both file tools are
done.

- [ ] **Step 5: Commit**

```bash
git add tools/builtin/write_file.py test/test_tools.py
git commit -m "feat: preview diff in WriteFileTool.get_confirmation before writing"
```

---

### Task 5: `main.py` — cap and surface the diff in `_approval_view`

**Files:**
- Modify: `main.py` (add a module-level helper near line 15; modify `_approval_view` at
  `main.py:233-239`)
- Test: `test/test_phase2_ui.py`

**Interfaces:**
- Consumes: `ToolConfirmation.diff` (Task 1), `FileDiff.to_diff()` (existing, unchanged,
  `tools/base.py:38-56`).
- Produces: `_cap_preview_lines(lines: list[str], limit: int) -> list[str]` — a module-level
  function in `main.py`, usable standalone; `CLI._approval_view` now returns real
  `diff_lines` instead of always `None` for file tools.

- [ ] **Step 1: Write the failing tests**

Add this section to `test/test_phase2_ui.py`, after the `# ---- approval future flow
----` section (before the final `print("\n=== SUMMARY ===")`):

```python
        # ---- _cap_preview_lines ----
        from main import _cap_preview_lines
        short = ["a", "b", "c"]
        check("_cap_preview_lines passes through under the limit",
              _cap_preview_lines(short, limit=60) == short)
        long_lines = [f"line{i}" for i in range(65)]
        capped = _cap_preview_lines(long_lines, limit=60)
        check("_cap_preview_lines truncates over the limit", len(capped) == 61)
        check("_cap_preview_lines appends a count note",
              "5 more lines" in capped[-1])

        # ---- _approval_view surfaces a capped diff ----
        fd_short = FileDiff(path=Path("a.txt"), old_content="x\n", new_content="y\n")
        conf_short = ToolConfirmation("write_file", {"path": "a.txt"}, "d", diff=fd_short)
        label, lines = cli._approval_view(conf_short)
        check("_approval_view returns a label with the path", "a.txt" in label)
        check("_approval_view returns diff lines when diff is set",
              lines is not None and any(ln.startswith("+y") for ln in lines))

        conf_none = ToolConfirmation("write_file", {"path": "a.txt"}, "d")
        _, lines_none = cli._approval_view(conf_none)
        check("_approval_view returns None diff_lines when diff is unset", lines_none is None)

        conf_shell = ToolConfirmation("shell", {"command": "ls"}, "d")
        label_shell, lines_shell = cli._approval_view(conf_shell)
        check("_approval_view: shell label unaffected", "ls" in label_shell)
        check("_approval_view: shell has no diff lines", lines_shell is None)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python test/test_phase2_ui.py`
Expected: crashes with `ImportError: cannot import name '_cap_preview_lines' from 'main'`.

- [ ] **Step 3: Implement**

In `main.py`, add this module-level function right after the `_SHUTDOWN` sentinel
(currently line 15, before `console = get_console()`):

```python
def _cap_preview_lines(lines: list[str], limit: int) -> list[str]:
    """Cap a diff's on-screen line count for the approval card.

    Independent of and smaller than FileDiff.MAX_LINES (400), which caps what the
    model sees in ToolResult.output — the approval card is a small on-screen element,
    not scrollback the user is expected to page through.
    """
    if len(lines) <= limit:
        return lines
    extra = len(lines) - limit
    return lines[:limit] + [f"... [{extra} more lines, full diff in the tool result]"]
```

Then replace `_approval_view` (currently `main.py:233-239`):

```python
    def _approval_view(self, confirmation) -> tuple[str, list[str] | None]:
        name = confirmation.tool_name
        params = confirmation.params or {}
        if name == "shell":
            return f"run shell command: {params.get('command', '')}", None
        path = params.get("path") or params.get("file_path") or ""
        return f"{name} → {path}", None
```

with:

```python
    def _approval_view(self, confirmation) -> tuple[str, list[str] | None]:
        name = confirmation.tool_name
        params = confirmation.params or {}
        if name == "shell":
            return f"run shell command: {params.get('command', '')}", None
        path = params.get("path") or params.get("file_path") or ""
        label = f"{name} → {path}"
        if confirmation.diff is not None:
            lines = _cap_preview_lines(confirmation.diff.to_diff().splitlines(), limit=60)
            return label, lines
        return label, None
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python test/test_phase2_ui.py`
Expected: all `PASS`, `N/N passed`.

- [ ] **Step 5: Commit**

```bash
git add main.py test/test_phase2_ui.py
git commit -m "feat: surface capped diff preview in CLI._approval_view"
```

---

### Task 6: Non-tty fallback prints the diff; final full regression

**Files:**
- Modify: `main.py:241-270` (`CLI._confirm`)
- Test: `test/test_phase2_ui.py`

**Interfaces:**
- Consumes: `_approval_view` (Task 5), unchanged non-tty control flow in `_confirm`.
- Produces: no new public interface — this is the last piece of behavior wiring.

- [ ] **Step 1: Write the failing test**

Add this section to `test/test_phase2_ui.py`, after the `_approval_view` checks from Task
5 (needs `import io, contextlib` and `from unittest.mock import patch` added to the file's
top-of-file imports):

```python
        # ---- non-tty fallback prints the diff before prompting ----
        cli.tui._is_tty = False
        fd_nontty = FileDiff(path=Path("b.txt"), old_content="old\n", new_content="new\n")
        conf_nontty = ToolConfirmation("write_file", {"path": "b.txt"}, "d", diff=fd_nontty)
        buf = io.StringIO()
        with patch("builtins.input", return_value="a"):
            with contextlib.redirect_stdout(buf):
                allowed_nontty = await cli._confirm(conf_nontty)
        check("non-tty confirm prints the diff", "+new" in buf.getvalue())
        check("non-tty confirm still returns the allow decision", allowed_nontty is True)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python test/test_phase2_ui.py`
Expected: `FAIL - non-tty confirm prints the diff` (the diff text never gets printed today);
`non-tty confirm still returns the allow decision` should already `PASS` since that
behavior is unchanged.

- [ ] **Step 3: Implement**

In `main.py`, `_confirm` currently has this non-tty branch (`main.py:264-270`):

```python
        try:
            ans = (
                await asyncio.to_thread(input, f"Allow {label}? [a\d]: ")
            ).strip().lower()
        except (EOFError, KeyboardInterrupt):
            return False
        return ans in ("a", "y", "yes", "allow", "")
```

Change it to print the diff (if any) before prompting:

```python
        if diff:
            for ln in diff:
                print(ln)
        try:
            ans = (
                await asyncio.to_thread(input, f"Allow {label}? [a\d]: ")
            ).strip().lower()
        except (EOFError, KeyboardInterrupt):
            return False
        return ans in ("a", "y", "yes", "allow", "")
```

(`label, diff = self._approval_view(confirmation)` already runs earlier in `_confirm`, at
the top of the method — `diff` is already in scope here.)

- [ ] **Step 4: Run test to verify it passes**

Run: `python test/test_phase2_ui.py`
Expected: all `PASS`, `N/N passed`.

Then run the full regression: `python test/run_all.py`
Expected: `ALL SUITES PASSED`.

- [ ] **Step 5: Commit**

```bash
git add main.py test/test_phase2_ui.py
git commit -m "feat: print diff preview in the non-tty approval fallback"
```

---

## Self-Review Notes

- **Spec coverage:** all 5 design-doc components (§1 `ToolConfirmation.diff`, §2 `edit`
  preview + shared `compute_edit`, §3 `write_file` preview, §4 `_approval_view`, §5 `_confirm`
  non-tty) map onto Tasks 1–6 (edit's shared extraction split into its own task, 2, since it's
  independently reviewable/testable from the confirmation override itself, 3).
- **Placeholder scan:** no TBD/TODO; every step has literal code, not a description.
- **Type consistency:** `compute_edit` signature, `EditError`, and `ToolConfirmation.diff`
  are used identically across Tasks 2–6; `_cap_preview_lines(lines, limit)` name and
  signature match between definition (Task 5) and every call site.
- **Behavior-preserving check:** confirmed via grep before writing this plan that no
  existing test asserts on the ambiguous-edit error message's exact text (which loses its
  embedded path in the pure-function refactor) — safe to change.
