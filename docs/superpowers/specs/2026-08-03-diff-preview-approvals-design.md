# Diff preview in approval prompts — design

> **Status:** Approved by user 2026-08-03. First feature off the `product-v2.md` v1.7
> "trust polish" bucket.
> **Branch:** `feature/diff-preview-approvals`

## Problem

`write_file` and `edit` only construct a `FileDiff` *after* writing the file — inside
`execute()`. The approval prompt fires *before* `execute()` runs (in
`ToolRegistry.invoke`, when `ApprovalManager.check_approval` returns
`NEEDS_CONFIRMATION`), so today the user is asked to approve a change they cannot see:
`main.py::_approval_view` always returns `diff=None`, and the prompt shows only
`edit → path/to/file`.

This is the exact failure mode `product-v2.md` §"v1.7 — Trust polish" names: *"approving a
change you cannot see trains users to press `a` reflexively — the same as having no gate."*

The rendering side is not the gap. `ui/tui.py::_approval_panel()` already accepts and
renders `diff_lines` (green `+`, red `-`) — it is simply never fed real data, because
nothing upstream computes a diff before execution.

## Goal

When a mutating file-write tool (`write_file`, `edit`) needs human confirmation, show the
user the diff it is about to apply — in both the interactive TUI card and the plain-text
(non-tty) fallback — computed without writing anything to disk.

## Non-goals

- No change to *when* confirmation is required (that's `ApprovalManager`'s decision logic,
  untouched here).
- No change to `shell`'s confirmation (it already shows the full command text; there is no
  file diff to compute for a shell invocation).
- No persistent/cumulative diff (`/diff`, from the same v1.7 bucket) — that's a separate
  feature, deliberately out of scope for this branch.
- No change to `FileDiff.MAX_LINES` (400), which caps the diff placed into `ToolResult`
  output for the model — this feature adds a separate, smaller cap for the on-screen
  approval card only.

## Design

### 1. `tools/base.py` — `ToolConfirmation` gains a `diff` field

```python
@dataclass
class ToolConfirmation:
    tool_name: str
    params: dict[str, Any]
    description: str
    diff: FileDiff | None = None
```

Default `None` preserves current behavior for every tool that doesn't override
`get_confirmation()` (shell, memory, and any third-party/discovered/MCP tool).

### 2. `tools/builtin/edit_file.py` — shared pure compute function + `get_confirmation()` override

Extract the current inline match/replace logic in `execute()` into a module-level pure
function:

```python
@dataclass
class EditError:
    message: str

def compute_edit(
    old_content: str, old_string: str, new_string: str, replace_all: bool
) -> tuple[str, int] | EditError:
    """Returns (new_content, replaced_count) or an EditError. No I/O."""
```

This covers the existing checks: identical strings, zero matches (with the "similar lines"
hint), ambiguous match without `replace_all`. `execute()` is refactored to call
`compute_edit()` and then write; behavior is unchanged, this is a pure extraction.

`get_confirmation()` override:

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
        # New-file creation via edit, same shape as write_file's new-file case.
        base.diff = FileDiff(path=path, old_content="", new_content=params.new_string, is_new_file=True)
        return base

    if not path.exists() or not path.is_file():
        return base  # execute() will error: not found / not a file
    try:
        old_content = path.read_text(encoding="utf-8")
    except Exception:
        return base  # unreadable: fall back to label-only, unchanged from today
    result = compute_edit(old_content, params.old_string, params.new_string, params.replace_all)
    if isinstance(result, EditError):
        return base  # no valid preview; execute() will surface the same error
    new_content, _ = result
    base.diff = FileDiff(path=path, old_content=old_content, new_content=new_content)
    return base
```

### 3. `tools/builtin/write_file.py` — `get_confirmation()` override

No shared match logic needed — `write_file` always replaces the whole file:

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
    base.diff = FileDiff(path=path, old_content=old_content, new_content=params.content, is_new_file=not existed)
    return base
```

### 4. `main.py::_approval_view` — consume the diff

```python
def _approval_view(self, confirmation) -> tuple[str, list[str] | None]:
    name = confirmation.tool_name
    params = confirmation.params or {}
    if name == "shell":
        return f"run shell command: {params.get('command', '')}", None
    path = params.get("path") or params.get("file_path") or ""
    label = f"{name} → {path}"
    if confirmation.diff is not None:
        lines = confirmation.diff.to_diff().splitlines()
        lines = _cap_preview_lines(lines, limit=60)
        return label, lines
    return label, None
```

`_cap_preview_lines` is a small new helper: if `len(lines) > limit`, truncate and append
`f"... [{n} more lines, full diff in the tool result]"`. This cap is independent of and
smaller than `FileDiff.MAX_LINES` (400), because the approval card is a small on-screen
element, not scrollback the user is expected to page through.

### 5. `main.py::_confirm` — non-tty fallback also prints the diff

Currently the non-tty branch only formats `f"Allow {label}? [a\\d]: "`. It gains: if
`diff_lines` is non-empty, print them (plain, no color codes needed since it's already a
plain-text path) before the `input()` prompt.

### Data flow (unchanged control flow, new payload)

```
registry.invoke()
  → decision == NEEDS_CONFIRMATION
  → tool.get_confirmation(invocation)     # now reads the file + computes FileDiff
  → ToolConfirmation(diff=...)
  → approval_manager.request_confirmation(confirmation)
  → main.py._confirm(confirmation)
      → main.py._approval_view(confirmation)   # extracts + caps diff_lines
      → tui.show_approval(label, diff_lines)   # unchanged, already renders this
```

### Error handling

| Case | Behavior |
| --- | --- |
| File unreadable (binary/encoding/permissions) | `get_confirmation()` catches, returns `diff=None` — identical to today's label-only prompt |
| `edit`: no match / ambiguous match | `diff=None` — nothing valid to preview; `execute()` still surfaces its normal error if approved |
| `edit`: `old_string=""` and file doesn't exist (new-file creation) | Diff shown, same shape as `write_file`'s new-file case |
| `edit`: `old_string=""` and file already exists | `diff=None` — `execute()` will error ("file already exists") |
| `edit`: `old_string` non-empty but path doesn't exist / isn't a file | `diff=None` — `execute()` will error (not found / not a file) |
| File changes between preview read and execute-time read (TOCTOU) | Accepted, not handled — local single-user tool, no concurrent external writer is assumed anywhere else in the codebase |
| Diff longer than the approval-card cap (60 lines) | Truncated with a count note; full diff still appears in the tool's own output after execution, capped separately at 400 lines |

## Testing

Extend `test/test_tools.py`:

1. `compute_edit()` unit tests: identical-strings error, zero-match error (with hint text),
   ambiguous-match error, successful single and `replace_all` replacements — this is mostly
   a relocation of assertions that already exist against `EditTool.execute()`.
2. `EditTool.get_confirmation()` returns a `FileDiff` whose `new_content` matches what
   `execute()` subsequently produces, for a normal in-scope edit.
3. `EditTool.get_confirmation()` returns a correct new-file `FileDiff`
   (`is_new_file=True`, `old_content=""`) when `old_string=""` and the path doesn't exist —
   mirroring `write_file`'s new-file case.
4. `EditTool.get_confirmation()` returns `diff=None` for: no-match, ambiguous-match,
   `old_string=""` when the file already exists, a non-empty `old_string` against a missing
   path, and an unreadable file — and does not raise in any case.
5. `WriteFileTool.get_confirmation()` returns a correct `FileDiff` for both a new file
   (`is_new_file=True`, `old_content=""`) and an overwrite of an existing file.
6. `main.py`-level (or a small `test_approval_view` unit): `_approval_view` caps a long
   diff at 60 lines with a trailing count note, and passes through short diffs unchanged.

## Files touched

- `tools/base.py` — `ToolConfirmation.diff` field
- `tools/builtin/edit_file.py` — `compute_edit()` extraction, `execute()` refactor to use it,
  new `get_confirmation()`
- `tools/builtin/write_file.py` — new `get_confirmation()`
- `main.py` — `_approval_view` reads `confirmation.diff` + caps it, `_confirm` prints diff
  in the non-tty fallback
- `test/test_tools.py` — new/extended assertions per above

## Breaking changes

None. `ToolConfirmation.diff` defaults to `None`; every other tool's confirmation flow is
byte-identical to today.
