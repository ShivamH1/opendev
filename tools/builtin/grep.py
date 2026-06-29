import re

from pydantic import BaseModel, Field

from tools.base import Tool, ToolInvocation, ToolKind, ToolResult
from utils.paths import is_binary_file, resolve_path
from utils.text import count_tokens, truncate_text

SKIP_DIRS = {"node_modules", "__pycache__", ".git", ".venv", "venv", ".mypy_cache"}
MAX_FILES = 500
MAX_OUTPUT_TOKENS = 20000


class GrepParams(BaseModel):
    pattern: str = Field(..., description="Regular expression to search for.")
    path: str = Field(
        ".",
        description="File or directory to search (relative or absolute). Defaults to '.'.",
    )
    case_insensitive: bool = Field(
        False, description="Perform a case-insensitive search. Defaults to false."
    )


class GrepTool(Tool):
    name = "grep"
    description = (
        "Search for a regular expression in file contents. Returns matching lines grouped by "
        "file with line numbers. Recurses into directories, skipping binary, hidden, and common "
        "dependency/build directories."
    )
    kind = ToolKind.READ
    schema = GrepParams

    async def execute(self, invocation: ToolInvocation) -> ToolResult:
        params = GrepParams(**invocation.params)

        try:
            regex = re.compile(params.pattern, re.IGNORECASE if params.case_insensitive else 0)
        except re.error as e:
            return ToolResult.error_result(f"Invalid regex pattern: {e}")

        path = resolve_path(invocation.cwd, params.path)
        if not path.exists():
            return ToolResult.error_result(f"Path not found: {path}")

        if path.is_file():
            files = [path]
        else:
            files = self._find_files(path)

        sections: list[str] = []
        total_matches = 0
        files_searched = 0

        for file in files:
            files_searched += 1
            matches = self._search_file(file, regex)
            if matches:
                total_matches += len(matches)
                try:
                    display = file.relative_to(invocation.cwd)
                except ValueError:
                    display = file
                body = "\n".join(f"{ln}:{text}" for ln, text in matches)
                sections.append(f"=== {display} ===\n{body}")

        if total_matches == 0:
            return ToolResult.success_result(
                f"No matches for pattern: {params.pattern}",
                metadata={"matches": 0, "files_searched": files_searched},
            )

        output = "\n\n".join(sections)
        truncated = False
        if count_tokens(output) > MAX_OUTPUT_TOKENS:
            output = truncate_text(
                output,
                MAX_OUTPUT_TOKENS,
                suffix=f"\n... [truncated, {total_matches} total matches]",
            )
            truncated = True

        return ToolResult.success_result(
            output=output,
            truncated=truncated,
            metadata={"matches": total_matches, "files_searched": files_searched},
        )

    def _find_files(self, root) -> list:
        found = []
        for p in root.rglob("*"):
            if len(found) >= MAX_FILES:
                break
            if any(part in SKIP_DIRS for part in p.parts):
                continue
            if p.name.startswith("."):
                continue
            if not p.is_file():
                continue
            found.append(p)
        return found

    def _search_file(self, file, regex) -> list[tuple[int, str]]:
        try:
            if is_binary_file(file):
                return []
            try:
                content = file.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                content = file.read_text(encoding="latin-1")
        except (OSError, IOError):
            return []

        matches: list[tuple[int, str]] = []
        for i, line in enumerate(content.splitlines(), start=1):
            if regex.search(line):
                matches.append((i, line.rstrip()))
        return matches
