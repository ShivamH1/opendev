import difflib

from pydantic import BaseModel, Field

from tools.base import Tool, ToolInvocation, ToolKind, ToolResult
from utils.paths import ensure_parent_directory, resolve_path


class WriteFileParams(BaseModel):
    path: str = Field(
        ...,
        description="Path to the file to write (relative to working directory or absolute)",
    )
    content: str = Field(
        ...,
        description="The full content to write to the file. Overwrites existing content.",
    )
    create_directories: bool = Field(
        True,
        description="Create parent directories if they do not exist. Defaults to true.",
    )


class WriteFileTool(Tool):
    name = "write_file"
    description = (
        "Write content to a file. Creates the file if it does not exist, or overwrites "
        "it completely if it does. Returns a unified diff of the change. Use the edit tool "
        "for small, targeted changes to an existing file."
    )
    kind = ToolKind.WRITE
    schema = WriteFileParams

    MAX_DIFF_LINES = 400

    async def execute(self, invocation: ToolInvocation) -> ToolResult:
        params = WriteFileParams(**invocation.params)
        path = resolve_path(invocation.cwd, params.path)

        if path.exists() and path.is_dir():
            return ToolResult.error_result(f"Path is a directory, not a file: {path}")

        old_content = ""
        existed = path.exists()
        if existed:
            try:
                old_content = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                old_content = path.read_text(encoding="latin-1")
            except Exception as e:
                return ToolResult.error_result(f"Failed to read existing file: {e}")

        try:
            if params.create_directories:
                ensure_parent_directory(path)
            path.write_text(params.content, encoding="utf-8")
        except Exception as e:
            return ToolResult.error_result(f"Failed to write file: {e}")

        diff = self._make_diff(old_content, params.content, str(path))
        line_count = len(params.content.splitlines())
        byte_count = len(params.content.encode("utf-8"))

        verb = "Created" if not existed else "Updated"
        output = f"{verb} {path} ({line_count} lines, {byte_count} bytes)"
        if diff:
            output += f"\n\n{diff}"

        return ToolResult.success_result(
            output=output,
            metadata={
                "path": str(path),
                "created": not existed,
                "lines": line_count,
                "bytes": byte_count,
                "diff": diff,
            },
        )

    def _make_diff(self, old: str, new: str, path: str) -> str:
        if old == new:
            return ""
        diff_lines = list(
            difflib.unified_diff(
                old.splitlines(),
                new.splitlines(),
                fromfile=f"a/{path}",
                tofile=f"b/{path}",
                lineterm="",
            )
        )
        if len(diff_lines) > self.MAX_DIFF_LINES:
            shown = diff_lines[: self.MAX_DIFF_LINES]
            shown.append(
                f"... [diff truncated, {len(diff_lines) - self.MAX_DIFF_LINES} more lines]"
            )
            diff_lines = shown
        return "\n".join(diff_lines)
