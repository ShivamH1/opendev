"""tools/registry — registration, lookup, filtering, validation, dispatch."""
import os, sys, asyncio
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
os.chdir(REPO)

from config.config import Config
from tools.registry import ToolRegistry, create_default_registry
from tools.base import Tool, ToolKind, ToolResult, ToolInvocation
from pydantic import BaseModel

results = []
def check(label, cond):
    results.append((label, bool(cond)))
    print(("PASS" if cond else "FAIL"), "-", label)


class _P(BaseModel):
    pass


class FakeTool(Tool):
    name = "fake_tool"
    description = "fake"
    kind = ToolKind.READ
    schema = _P
    async def execute(self, invocation):
        return ToolResult.success_result("faked")


async def main():
    reg = create_default_registry(Config())

    # ---- builtins present ----
    for name in ("read_file", "write_file", "edit", "shell", "grep", "glob", "list_dir"):
        check(f"builtin registered: {name}", reg.get(name) is not None)
    check("unknown tool -> None", reg.get("does_not_exist") is None)
    check("default subagents registered",
          any(t.name.startswith("subagent_") for t in reg.get_tools()))

    # ---- register / unregister ----
    reg.register_tool(FakeTool(Config()))
    check("registered custom tool", reg.get("fake_tool") is not None)
    check("unregister returns True", reg.unregister_tool("fake_tool") is True)
    check("unregister missing returns False", reg.unregister_tool("fake_tool") is False)

    # ---- allowed_tools filter ----
    reg2 = create_default_registry(Config(allowed_tools=["read_file", "grep"]))
    names = {t.name for t in reg2.get_tools()}
    check("allowed_tools filters to the allow-list", names == {"read_file", "grep"})

    # ---- get_schemas shape ----
    schemas = reg.get_schemas()
    check("schemas are dicts with name+parameters",
          all("name" in s and "parameters" in s for s in schemas))

    # ---- invoke: unknown tool ----
    res = await reg.invoke("nope", {}, REPO)
    check("invoke unknown -> error_result", res.success is False and "Unknown" in res.error)

    # ---- invoke: param validation error (read_file needs 'path') ----
    res2 = await reg.invoke("read_file", {}, REPO)
    check("invoke invalid params -> validation error",
          res2.success is False and "Invalid parameters" in res2.error)

    print("\n=== SUMMARY ===")
    failed = [l for l, ok in results if not ok]
    print(f"{len(results)-len(failed)}/{len(results)} passed")
    if failed:
        print("FAILED:", failed)
    return 1 if failed else 0


sys.exit(asyncio.run(main()))
