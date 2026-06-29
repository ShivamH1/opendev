from pydantic import BaseModel, Field

from tools.base import Tool, ToolInvocation, ToolKind, ToolResult
from utils.paths import resolve_path


class ListDirParams(BaseModel):
    path: str = Field(
        ".",
        description="Directory to list (relative to working directory or absolute). Defaults to '.'.",
    )
    include_hidden: bool = Field(
        False,
        description="Include entries starting with '.'. Defaults to false.",
    )


class ListDirTool(Tool):
    name = "list_dir"
    description = (
        "List the contents of a directory. Directories are listed first and suffixed with '/'. "
        "Hidden entries are omitted unless include_hidden is true."
    )
    kind = ToolKind.READ
    schema = ListDirParams

    async def execute(self, invocation: ToolInvocation) -> ToolResult:
        params = ListDirParams(**invocation.params)
        path = resolve_path(invocation.cwd, params.path)

        if not path.exists():
            return ToolResult.error_result(f"Directory not found: {path}")
        if not path.is_dir():
            return ToolResult.error_result(f"Path is not a directory: {path}")

        try:
            entries = list(path.iterdir())
        except Exception as e:
            return ToolResult.error_result(f"Failed to list directory: {e}")

        if not params.include_hidden:
            entries = [p for p in entries if not p.name.startswith(".")]

        entries.sort(key=lambda p: (not p.is_dir(), p.name.lower()))

        if not entries:
            return ToolResult.success_result(
                "(empty directory)", metadata={"path": str(path), "entries": 0}
            )

        lines = [f"{p.name}/" if p.is_dir() else p.name for p in entries]
        output = "\n".join(lines)

        return ToolResult.success_result(
            output=output,
            metadata={"path": str(path), "entries": len(entries)},
        )
