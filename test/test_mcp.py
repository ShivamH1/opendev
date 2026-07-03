"""MCP integration — connect to a dummy stdio server, register + invoke tools.

Requires `fastmcp` (pip install -r requirements.txt).
"""
import os, sys, asyncio, logging
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
os.chdir(REPO)
logging.basicConfig(level=logging.WARNING)

SERVER = str(REPO / "test" / "mcp_dummy_server.py")

from config.config import Config, MCPServerConfig
from agent.session import Session
from tools.base import ToolInvocation

results = []
def check(label, cond):
    results.append((label, bool(cond)))
    print(("PASS" if cond else "FAIL"), "-", label)


async def main():
    # 0. Whole app imports now (was ModuleNotFoundError before)
    check("agent.session imports", True)

    # Config carries an MCP server over stdio pointing at our dummy server.
    cfg = Config(
        mcp_servers={
            "dummy": MCPServerConfig(
                enabled=True,
                command=sys.executable,
                args=[SERVER],
            )
        }
    )
    check("Config exposes mcp_servers", hasattr(cfg, "mcp_servers"))

    session = Session(cfg)
    # Two-phase init (what Agent.__aenter__ does).
    await session.initialize()
    check("session.initialize() completes without raising", True)
    check("context_manager built after initialize", session.context_manager is not None)

    # Server connected and its tools registered under server__tool names.
    servers = session.mcp_manager.get_all_servers()
    print("  servers:", servers)
    check("dummy server connected", any(s["name"] == "dummy" and s["status"] == "connected" for s in servers))

    names = {t.name for t in session.tool_registry.get_tools()}
    check("MCP tool 'dummy__add' registered", "dummy__add" in names)
    check("MCP tool 'dummy__boom' registered", "dummy__boom" in names)

    # Schemas are well-formed (no duplicate function names, add has params).
    schemas = session.tool_registry.get_schemas()
    schema_names = [s["name"] for s in schemas]
    check("no duplicate tool schema names", len(schema_names) == len(set(schema_names)))
    add_schema = next(s for s in schemas if s["name"] == "dummy__add")
    print("  dummy__add params:", add_schema["parameters"])
    check("dummy__add schema exposes a,b", set(add_schema["parameters"]["properties"]) == {"a", "b"})

    # Invoke through the registry (the real production path).
    res = await session.tool_registry.invoke("dummy__add", {"a": 2, "b": 40}, Path.cwd())
    print("  add(2,40) ->", repr(res.output), "success=", res.success)
    check("dummy__add returns 42", res.success and res.output.strip() == "42")

    # Error path: the failing tool comes back as a failed ToolResult, not a raise.
    res_err = await session.tool_registry.invoke("dummy__boom", {}, Path.cwd())
    print("  boom() -> success=", res_err.success, "error=", repr(res_err.error), "output=", repr(res_err.output))
    check("dummy__boom surfaces failure as error_result (no raise)", res_err.success is False)

    # Clean shutdown (what Agent.__aexit__ does).
    await session.mcp_manager.shutdown()
    check("mcp shutdown completes", session.mcp_manager._clients == {})

    print("\n=== SUMMARY ===")
    failed = [l for l, ok in results if not ok]
    print(f"{len(results)-len(failed)}/{len(results)} passed")
    if failed:
        print("FAILED:", failed)
        return 1
    return 0


sys.exit(asyncio.run(main()))
