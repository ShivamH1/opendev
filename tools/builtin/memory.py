from config.loader import get_data_dir
import json
from typing import Literal
from pydantic import BaseModel, Field
from tools.base import Tool, ToolInvocation, ToolKind, ToolResult


class MemoryParams(BaseModel):
    action: Literal["set", "get", "delete", "list", "clear"] = Field(
        ...,
        description="The action to perform: 'set', 'get', 'delete', 'list', 'clear'.",
    )
    key: str | None = Field(
        None,
        description="Memory Key to set, get, or delete. Required for the `set`, `get`, `delete` actions.",
    )
    value: str | None = Field(
        None, description="Memory Value to store. Required for the `set` action."
    )


class MemoryTool(Tool):
    name = "memory"
    description = "Store and Retrieve persistent memory. Use this to remember user preferences. Important context or notes."
    kind = ToolKind.MEMORY
    schema = MemoryParams

    def _load_memory(self) -> dict:
        data_dir = get_data_dir()
        data_dir.mkdir(parents=True, exist_ok=True)
        path = data_dir / "user_memory.json"

        if not path.exists():
            return {"entries": {}}

        try:
            content = path.read_text(encoding="utf-8")
            return json.loads(content)
        except json.JSONDecodeError:
            return {"entries": {}}
        except Exception as e:
            print(f"Error loading memory: {e}")
            return {"entries": {}}

    def _save_memory(self, memory: dict):
        data_dir = get_data_dir()
        data_dir.mkdir(parents=True, exist_ok=True)
        path = data_dir / "user_memory.json"

        try:
            path.write_text(
                json.dumps(memory, indent=4, ensure_ascii=False), encoding="utf-8"
            )
        except Exception as e:
            print(f"Error saving memory: {e}")

    async def execute(self, invocation: ToolInvocation) -> ToolResult:
        params = MemoryParams(**invocation.params)
        action = params.action.lower()

        if action == "set":
            if not params.key or not params.value:
                return ToolResult.error_result(
                    "`key` and `value` are required to set a memory."
                )
            memory = self._load_memory()
            memory["entries"][params.key] = params.value

            self._save_memory(memory)

            return ToolResult.success_result(f"Set memory: {params.key}")

        elif action == "get":
            if not params.key:
                return ToolResult.error_result("`key` is required to get a memory.")

            memory = self._load_memory()
            value = memory.get("entries", {}).get(params.key)

            if value is None:
                return ToolResult.error_result(
                    f"Memory not found for key: {params.key}"
                )

            return ToolResult.success_result(f"Memory found for {params.key}: {value}")

        elif action == "delete":
            if not params.key:
                return ToolResult.error_result("`key` is required to delete a memory.")

            memory = self._load_memory()
            if params.key not in memory.get("entries", {}):
                return ToolResult.error_result(
                    f"Memory not found for key: {params.key}"
                )

            del memory["entries"][params.key]
            self._save_memory(memory)

            return ToolResult.success_result(f"Deleted memory: {params.key}")

        elif action == "list":
            memory = self._load_memory()
            entries = memory.get("entries", {})

            if not entries:
                return ToolResult.success_result("No memories found.")

            message = "Current Memories:\n\n"
            for key, value in entries.items():
                message += f"- {key}: {value}\n"

            return ToolResult.success_result(message)

        elif action == "clear":
            memory = self._load_memory()
            count = len(memory.get("entries", {}))
            memory["entries"] = {}
            self._save_memory(memory)
            return ToolResult.success_result(f"Cleared {count} memories.")

        else:
            return ToolResult.error_result(f"Unknown action: {params.action}")
