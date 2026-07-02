import asyncio
from tools.base import ToolResult
from tools.base import ToolInvocation
from typing import Any
from pydantic import Field
from pydantic import BaseModel
from config.config import Config
from dataclasses import dataclass
from tools.base import Tool


def _step_arg(arguments: Any) -> str:
    """The single most meaningful argument to show for an inner tool step."""
    if not isinstance(arguments, dict) or not arguments:
        return ""
    for key in (
        "path", "file_path", "command", "query",
        "pattern", "url", "goal", "name", "key", "action",
    ):
        if arguments.get(key):
            return " ".join(str(arguments[key]).split())
    return " ".join(str(next(iter(arguments.values()))).split())


def _step_summary(result: ToolResult | None) -> str:
    """A short one-line outcome for an inner tool step."""
    if result is None:
        return ""
    if not result.success:
        msg = (str(result.error or "failed").splitlines() or ["failed"])[0]
        return msg[:48]
    meta = getattr(result, "metadata", {}) or {}
    for key in ("lines", "entries", "matches", "results", "count", "replaced_count"):
        if key in meta:
            return f"{meta[key]} {key}"
    if result.exit_code is not None:
        return f"exit {result.exit_code}"
    first = (result.output or "").strip().splitlines()
    if first:
        return first[0][:48]
    return "done"


class SubagentParams(BaseModel):
    goal: str = Field(
        ..., description="The specific task or goal for the subagent to accomplish"
    )


@dataclass
class SubAgentDefinition:
    name: str
    description: str
    goal_prompt: str
    allowed_tools: list[str] | None = None
    max_turns: int = 20
    timeout_seconds: float = 600


class SubAgent(Tool):
    def __init__(self, config: Config, definition: SubAgentDefinition):
        super().__init__(config)
        self.definition = definition

    @property
    def name(self) -> str:
        return f"subagent_{self.definition.name}"

    @property
    def description(self) -> str:
        return f"subagent_{self.definition.description}"

    schema = SubagentParams

    def is_mutating(self, params: dict[str, Any]) -> bool:
        return True

    async def execute(self, invocation: ToolInvocation) -> ToolResult:
        from agent.agent import Agent
        from agent.events import AgentEventType

        params = SubagentParams(**invocation.params)

        if not params.goal:
            return ToolResult.error_result("No goal specified for sub-agent")

        config_dict = self.config.to_dict()

        config_dict["max_turns"] = self.definition.max_turns
        if self.definition.allowed_tools:
            config_dict["allowed_tools"] = self.definition.allowed_tools

        subagent_config = Config(**config_dict)

        prompt = f"""You are a specialized sub-agent with a specific task to complete.

        {self.definition.goal_prompt}

        YOUR TASK:
        {params.goal}

        IMPORTANT:
        - Focus only on completing the specified task
        - Do not engage in unrelated actions
        - Once you have completed the task or have the answer, provide your final response
        - Be concise and direct in your output
        """

        steps: list[dict[str, str]] = []
        final_response = None
        error = None
        terminate_response = "goal"

        try:
            async with Agent(subagent_config) as agent:
                deadline = (
                    asyncio.get_running_loop().time() + self.definition.timeout_seconds
                )

                async for event in agent.run(prompt):
                    if asyncio.get_running_loop().time() > deadline:
                        terminate_response = "timeout"
                        final_response = "Sub-agent timed out"
                        break

                    if event.type == AgentEventType.TOOL_RUN_COMPLETE:
                        tc = event.data.get("tool_call")
                        res = event.data.get("result")
                        if tc is not None:
                            steps.append(
                                {
                                    "name": tc.name,
                                    "arg": _step_arg(getattr(tc, "arguments", None)),
                                    "summary": _step_summary(res),
                                }
                            )
                    elif event.type == AgentEventType.TEXT_COMPLETE:
                        final_response = event.data.get("text_complete")
                    elif event.type == AgentEventType.AGENT_END:
                        if final_response is None:
                            final_response = event.data.get("response")
                    elif event.type == AgentEventType.AGENT_ERROR:
                        terminate_response = "error"
                        error = event.data.get("error", "Unknown")
                        final_response = f"Sub-agent error: {error}"
                        break
        except Exception as e:
            terminate_response = "error"
            error = str(e)
            final_response = f"Sub-agent failed: {e}"

        tool_names = [s["name"] for s in steps]
        result = f"""Sub-agent '{self.definition.name}' completed.
        Termination: {terminate_response}
        Tools called: {', '.join(tool_names) if tool_names else 'None'}

        Result:
        {final_response or 'No response'}
        """

        # The parent TUI reads these to render the expandable activity view.
        metadata = {
            "subagent_name": self.definition.name,
            "subagent_steps": steps,
            "subagent_final": final_response or "",
            "subagent_termination": terminate_response,
        }

        if error:
            return ToolResult.error_result(result, metadata=metadata)

        return ToolResult.success_result(result, metadata=metadata)


CODEBASE_INVESTIGATOR = SubAgentDefinition(
    name="codebase_investigator",
    description="Investigates the codebase to answer questions about code structure, patterns, and implementations",
    goal_prompt="""You are a codebase investigation specialist.
Your job is to explore and understand code to answer questions.
Use read_file, grep, glob, and list_dir to investigate.
Do NOT modify any files.""",
    allowed_tools=["read_file", "grep", "glob", "list_dir"],
)

CODE_REVIEWER = SubAgentDefinition(
    name="code_reviewer",
    description="Reviews code changes and provides feedback on quality, bugs, and improvements",
    goal_prompt="""You are a code review specialist.
Your job is to review code and provide constructive feedback.
Look for bugs, code smells, security issues, and improvement opportunities.
Use read_file, list_dir, glob and grep to examine the code.
Do NOT modify any files.""",
    allowed_tools=["read_file", "glob", "grep", "list_dir"],
    max_turns=10,
    timeout_seconds=300,
)


def get_default_subagent_definitions() -> list[SubAgentDefinition]:
    return [
        CODEBASE_INVESTIGATOR,
        CODE_REVIEWER,
    ]
