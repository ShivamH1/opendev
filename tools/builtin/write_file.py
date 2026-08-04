from pydantic import BaseModel, Field

from tools.base import FileDiff, Tool, ToolConfirmation, ToolInvocation, ToolKind, ToolResult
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

        file_diff = FileDiff(
            path=path,
            old_content=old_content,
            new_content=params.content,
            is_new_file=not existed,
        )
        diff_text = file_diff.to_diff()
        line_count = len(params.content.splitlines())
        byte_count = len(params.content.encode("utf-8"))

        verb = "Created" if not existed else "Updated"
        output = f"{verb} {path} ({line_count} lines, {byte_count} bytes)"
        if diff_text:
            output += f"\n\n{diff_text}"

        return ToolResult.success_result(
            output=output,
            diff=file_diff,
            metadata={
                "path": str(path),
                "created": not existed,
                "lines": line_count,
                "bytes": byte_count,
            },
        )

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
            except UnicodeDecodeError:
                try:
                    old_content = path.read_text(encoding="latin-1")
                except Exception:
                    return base
            except Exception:
                return base  # unreadable: fall back to label-only

        base.diff = FileDiff(
            path=path, old_content=old_content, new_content=params.content, is_new_file=not existed
        )
        return base
