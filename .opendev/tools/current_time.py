"""Example project-local tool, auto-discovered from .opendev/tools/.

Drop any `*.py` here that defines one or more `Tool` subclasses and OpenDev
registers them at session start alongside the built-ins.
"""

from datetime import datetime

from pydantic import BaseModel, Field

from tools.base import Tool, ToolInvocation, ToolKind, ToolResult


class CurrentTimeParams(BaseModel):
    fmt: str = Field(
        default="%Y-%m-%d %H:%M:%S",
        description="strftime format string for the returned timestamp.",
    )


class CurrentTimeTool(Tool):
    name = "current_time"
    description = "Return the current local date and time, formatted with an optional strftime format string."
    kind = ToolKind.READ
    schema = CurrentTimeParams

    async def execute(self, invocation: ToolInvocation) -> ToolResult:
        params = CurrentTimeParams(**invocation.params)
        try:
            now = datetime.now().strftime(params.fmt)
        except (ValueError, TypeError) as e:
            return ToolResult.error_result(f"Invalid time format {params.fmt!r}: {e}")
        return ToolResult.success_result(now, metadata={"format": params.fmt})
