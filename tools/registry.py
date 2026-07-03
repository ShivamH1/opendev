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

    async def invoke(self, name: str, params: dict[str, Any], cwd: Path | None):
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
        try:
            result = await tool.execute(invocation)
            return result
        except Exception as e:
            logger.exception(f"The tool {name} caused an error.")
            return ToolResult.error_result(
                f"Internal error: {str(e)}", metadata={"tool_name": name}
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
