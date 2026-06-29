import uuid
from typing import Literal

from pydantic import BaseModel, Field

from tools.base import Tool, ToolInvocation, ToolKind, ToolResult


class TodosParams(BaseModel):
    action: Literal["add", "complete", "list", "clear"] = Field(
        ...,
        description="The action to perform: 'add', 'complete', 'list', or 'clear'.",
    )
    id: str | None = Field(
        None, description="Todo id to complete. Required for the 'complete' action."
    )
    content: str | None = Field(
        None, description="Todo text. Required for the 'add' action."
    )


class TodosTool(Tool):
    name = "todos"
    description = (
        "Manage a task list for the current session to track progress on multi-step work. "
        "Actions: 'add' (provide content), 'complete' (provide id), 'list', 'clear'."
    )
    kind = ToolKind.MEMORY
    schema = TodosParams

    def __init__(self, config) -> None:
        super().__init__(config)
        self._todos: dict[str, str] = {}

    async def execute(self, invocation: ToolInvocation) -> ToolResult:
        params = TodosParams(**invocation.params)
        actions = params.action.lower()

        if actions == "add":
            if not params.content:
                return ToolResult.error_result("'content' is required to add a todo.")
            todo_id = str(uuid.uuid4())[:8]
            self._todos[todo_id] = params.content
            return ToolResult.success_result(
                f"Added todo [{todo_id}]: {params.content}\n\n{self._render()}",
                metadata={"id": todo_id, "count": len(self._todos)},
            )

        elif actions == "complete":
            if not params.id:
                return ToolResult.error_result("'id' is required to complete a todo.")
            removed = self._todos.pop(params.id, None)
            if removed is None:
                return ToolResult.error_result(f"No todo with id: {params.id}")
            return ToolResult.success_result(
                f"Completed [{params.id}]: {removed}\n\n{self._render()}",
                metadata={"count": len(self._todos)},
            )

        elif actions == "clear":
            count = len(self._todos)
            self._todos.clear()
            return ToolResult.success_result(
                f"Cleared {count} todo(s).", metadata={"cleared": count}
            )

        elif actions == "list":
            return ToolResult.success_result(
                self._render(), metadata={"count": len(self._todos)}
            )

        else:
            return ToolResult.error_result(f"Unknown action: {actions}")

    def _render(self) -> str:
        if not self._todos:
            return "Todos: (none)"
        lines = ["Todos:"]
        for todo_id, content in self._todos.items():
            lines.append(f"  [{todo_id}] {content}")
        return "\n".join(lines)
