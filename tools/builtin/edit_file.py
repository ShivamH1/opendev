from dataclasses import dataclass

from pydantic import BaseModel, Field

from tools.base import FileDiff, Tool, ToolConfirmation, ToolInvocation, ToolKind, ToolResult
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
            return ToolResult.error_result(f"{result.message} (file: {path})")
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
        except UnicodeDecodeError:
            try:
                old_content = path.read_text(encoding="latin-1")
            except Exception:
                return base
        except Exception:
            return base  # unreadable: fall back to label-only

        result = compute_edit(old_content, params.old_string, params.new_string, params.replace_all)
        if isinstance(result, EditError):
            return base  # no valid preview; execute() will surface the same error

        new_content, _ = result
        base.diff = FileDiff(path=path, old_content=old_content, new_content=new_content)
        return base
