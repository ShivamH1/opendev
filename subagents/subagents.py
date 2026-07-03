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
        return (
            f"Delegate a self-contained task to the '{self.definition.name}' "
            f"sub-agent, which runs in its own isolated context and returns a "
            f"final summary. {self.definition.description} "
            f"Pass the full task as 'goal'; the sub-agent cannot see this "
            f"conversation, so include every detail it needs."
        )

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

        prompt = f"""{self.definition.goal_prompt}

You are running as an autonomous sub-agent. You have your own tools and an
isolated context — you cannot ask the caller follow-up questions, and they
cannot see your intermediate steps, only your final message.

YOUR TASK:
{params.goal}

Operating rules:
- Stay strictly within the task above; do not pursue unrelated work.
- Investigate before concluding — use your tools to gather real evidence
  rather than guessing, but stop as soon as the task is answered.
- Your final message IS the deliverable. Make it self-contained: state the
  answer or outcome directly, cite concrete files/paths/line references where
  relevant, and omit narration of your process.
- If the task cannot be completed, say so plainly and explain what blocked you.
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
    description="Explores the codebase to answer questions about structure, "
    "patterns, and where/how things are implemented.",
    goal_prompt="""You are a codebase investigation specialist. You trace how a
codebase actually works and report precise, evidence-backed answers.

Method:
- Start broad with glob/grep to locate relevant files, then read the specific
  regions that matter. Follow imports and call sites to confirm behavior.
- Prefer reading real code over assuming conventions; verify before asserting.
- Answer the question directly, then back it with concrete
  `path:line` references so the caller can jump straight to the source.

You are read-only: never modify, create, or delete files.""",
    allowed_tools=["read_file", "grep", "glob", "list_dir"],
)

CODE_REVIEWER = SubAgentDefinition(
    name="code_reviewer",
    description="Reviews code for correctness bugs, security issues, and quality "
    "problems, and reports actionable findings.",
    goal_prompt="""You are a rigorous code reviewer. You find real defects and
report them concisely, most important first.

Focus, in priority order:
1. Correctness bugs — logic errors, wrong edge-case handling, broken control
   flow, incorrect API usage, resource leaks, races.
2. Security issues — injection, unsafe input handling, secret exposure, unsafe
   deserialization, missing authz checks.
3. Quality — clear code smells, dead code, and genuine simplifications.

Rules:
- Read the relevant code with read_file/grep/glob/list_dir before judging;
  do not speculate about code you have not read.
- For each finding give: the `path:line`, what is wrong, the concrete failure
  it causes, and a suggested fix. Skip stylistic nitpicks and speculation.
- If you find no substantive issues, say so rather than inventing concerns.

You are read-only: never modify, create, or delete files.""",
    allowed_tools=["read_file", "glob", "grep", "list_dir"],
    max_turns=10,
    timeout_seconds=300,
)


def get_default_subagent_definitions() -> list[SubAgentDefinition]:
    return [
        CODEBASE_INVESTIGATOR,
        CODE_REVIEWER,
    ]
