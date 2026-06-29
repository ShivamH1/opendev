from pydantic import BaseModel, Field

from tools.base import Tool, ToolInvocation, ToolKind, ToolResult
from utils.paths import resolve_path

MAX_RESULTS = 1000


class GlobParams(BaseModel):
    pattern: str = Field(
        ...,
        description="Glob pattern to match, e.g. '**/*.py'. Supports '**' for recursive matching.",
    )
    path: str = Field(
        ".",
        description="Directory to search from (relative or absolute). Defaults to '.'.",
    )


class GlobTool(Tool):
    name = "glob"
    description = (
        "Find files matching a glob pattern. Supports '**' for recursive matching. Returns up "
        "to 1000 file paths, relative to the working directory when possible."
    )
    kind = ToolKind.READ
    schema = GlobParams

    async def execute(self, invocation: ToolInvocation) -> ToolResult:
        params = GlobParams(**invocation.params)
        search_path = resolve_path(invocation.cwd, params.path)

        if not search_path.exists():
            return ToolResult.error_result(f"Path not found: {search_path}")
        if not search_path.is_dir():
            return ToolResult.error_result(f"Path is not a directory: {search_path}")

        try:
            matches = [p for p in search_path.glob(params.pattern) if p.is_file()]
        except (ValueError, NotImplementedError) as e:
            return ToolResult.error_result(f"Invalid glob pattern: {e}")

        matches.sort()
        total = len(matches)
        limited = matches[:MAX_RESULTS]

        if total == 0:
            return ToolResult.success_result(
                f"No files match pattern: {params.pattern}",
                metadata={"matches": 0},
            )

        lines = []
        for p in limited:
            try:
                lines.append(str(p.relative_to(invocation.cwd)))
            except ValueError:
                lines.append(str(p))

        output = "\n".join(lines)
        truncated = total > MAX_RESULTS
        if truncated:
            output += f"\n... (limited to {MAX_RESULTS} of {total} results)"

        return ToolResult.success_result(
            output=output,
            truncated=truncated,
            metadata={"matches": total},
        )
