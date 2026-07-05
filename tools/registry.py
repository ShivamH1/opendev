from __future__ import annotations
from subagents.subagents import SubAgent
from subagents.subagents import get_default_subagent_definitions
from subagents.loader import load_user_subagent_definitions
from tools.builtin import get_all_builtin_tools
from tools.base import ToolInvocation
from tools.base import ToolResult
from pathlib import Path
from typing import TYPE_CHECKING, Any
import logging
from tools.base import Tool

if TYPE_CHECKING:
    from config.config import Config
    from safety.approval import ApprovalManager, ApprovalContext
    from hooks.hook_system import HookSystem

logger = logging.getLogger(__name__)


class ToolRegistry:
    def __init__(self, config: Config):
        self._tools: dict[str, Tool] = {}
        self._mcp_tools: dict[str, Tool] = {}
        self.config: Config = config

    def register_tool(self, tool: Tool) -> None:
        if tool.name in self._tools:
            logger.warning(f"Overwriting existing tool; {tool.name}")

        self._tools[tool.name] = tool
        logger.info(f"Registered tool: {tool.name}")

    def register_mcp_tool(self, tool: Tool) -> None:
        if tool.name in self._mcp_tools:
            logger.warning(f"Overwriting existing MCP tool; {tool.name}")

        self._mcp_tools[tool.name] = tool
        logger.info(f"Registered MCP tool: {tool.name}")

    def unregister_tool(self, name: str) -> bool:
        if name in self._tools:
            del self._tools[name]
            return True

        return False

    def get(self, name: str) -> Tool | None:
        if name in self._tools:
            return self._tools[name]
        elif name in self._mcp_tools:
            return self._mcp_tools[name]

        return None

    def get_tools(self) -> list[Tool]:
        tools: list[Tool] = []
        for tool in self._tools.values():
            tools.append(tool)

        for mcp_tool in self._mcp_tools.values():
            tools.append(mcp_tool)

        if self.config.allowed_tools:
            allowed_set = set(self.config.allowed_tools)
            tools = [t for t in tools if t.name in allowed_set]

        return tools

    def get_schemas(self) -> list[dict[str, Any]]:
        return [tool.to_openai_schema() for tool in self.get_tools()]

    async def invoke(
        self,
        name: str,
        params: dict[str, Any],
        cwd: Path | None,
        approval_manager: "ApprovalManager | None" = None,
        hook_system: "HookSystem | None" = None,
    ):
        tool = self.get(name)

        if tool is None:
            return ToolResult.error_result(
                f"Unknown Tool: {name}", metadata={"tool_name": name}
            )

        validation_errors = tool.validate_params(params)
        if validation_errors:
            result = ToolResult.error_result(
                f"Invalid parameters: {'; '.join(validation_errors)}",
                metadata={
                    "tool_name": name,
                    "validation_errors": validation_errors,
                },
            )
            return result

        invocation = ToolInvocation(params=params, cwd=cwd)

        # Approval gate for mutating tools (optional — omitted callers behave as
        # before, i.e. auto-approve).
        if approval_manager is not None and tool.is_mutating(params):
            from safety.approval import ApprovalDecision

            context = self._build_approval_context(tool, params, cwd)
            decision = await approval_manager.check_approval(context)

            if decision == ApprovalDecision.REJECTED:
                return ToolResult.error_result(
                    f"Blocked by approval policy: {name} was not allowed to run.",
                    metadata={"tool_name": name, "approval": "rejected"},
                )
            if decision == ApprovalDecision.NEEDS_CONFIRMATION:
                confirmation = await tool.get_confirmation(invocation)
                if confirmation is not None:
                    approved = await approval_manager.request_confirmation(confirmation)
                    if not approved:
                        return ToolResult.error_result(
                            f"Denied by user: {name} was not run.",
                            metadata={"tool_name": name, "approval": "denied"},
                        )

        if hook_system is not None:
            await hook_system.trigger_before_tool(name, params)

        try:
            result = await tool.execute(invocation)
        except Exception as e:
            logger.exception(f"The tool {name} caused an error.")
            result = ToolResult.error_result(
                f"Internal error: {str(e)}", metadata={"tool_name": name}
            )

        if hook_system is not None:
            await hook_system.trigger_after_tool(name, params, result)

        return result

    def _build_approval_context(
        self, tool: Tool, params: dict[str, Any], cwd: Path | None
    ) -> "ApprovalContext":
        """Extract the command / affected paths an approval decision needs."""
        from safety.approval import ApprovalContext
        from utils.paths import resolve_path

        base = cwd or self.config.cwd
        command = params.get("command") if tool.name == "shell" else None

        affected_paths: list[Path] = []
        for key in ("path", "file_path"):
            raw = params.get(key)
            if isinstance(raw, str) and raw:
                try:
                    affected_paths.append(resolve_path(base, raw))
                except Exception:
                    pass

        return ApprovalContext(
            tool_name=tool.name,
            params=params,
            is_mutating=tool.is_mutating(params),
            affected_paths=affected_paths,
            command=command,
        )


def create_default_registry(config: Config) -> ToolRegistry:
    registry = ToolRegistry(config)

    for tool_class in get_all_builtin_tools():
        registry.register_tool(tool_class(config))

    # Built-in defaults first, then user/project-defined agents. A user agent
    # that reuses a default's name overrides it (register_tool overwrites).
    definitions = list(get_default_subagent_definitions())
    try:
        definitions += load_user_subagent_definitions(config.cwd)
    except Exception:
        logger.exception("Failed to load user-defined sub-agents; using defaults only")

    for subagent_def in definitions:
        registry.register_tool(SubAgent(config, subagent_def))

    return registry
