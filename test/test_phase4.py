"""Phase 4 — Lifecycle hooks (Windows-adapted marker-file hooks)."""
import os, sys, asyncio, tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
os.chdir(REPO)

from config.config import Config, HookConfig, HookTrigger
from hooks.hook_system import HookSystem
from tools.registry import create_default_registry
from tools.base import ToolResult

results = []
def check(label, cond):
    results.append((label, bool(cond)))
    print(("PASS" if cond else "FAIL"), "-", label)

tmp = Path(tempfile.mkdtemp(prefix="opendev_hooks_"))

# echo semantics differ on POSIX vs Windows cmd; pick the right env-var syntax.
IS_WIN = sys.platform == "win32"
def _echo(var, out):
    ref = f"%{var}%" if IS_WIN else f"${var}"
    return f"echo {ref} > {out}"
def _echo_lit(text, out):
    return f"echo {text} > {out}"


def read(name):
    p = tmp / name
    return p.read_text(encoding="utf-8", errors="replace") if p.exists() else None


async def main():
    hooks = [
        HookConfig(name="bt", trigger=HookTrigger.BEFORE_TOOL,
                   command=_echo("AI_AGENT_TOOL_NAME", "before_tool.txt")),
        HookConfig(name="at", trigger=HookTrigger.AFTER_TOOL,
                   command=_echo_lit(("done_%AI_AGENT_TOOL_NAME%" if IS_WIN
                                      else "done_$AI_AGENT_TOOL_NAME"), "after_tool.txt")),
        HookConfig(name="ba", trigger=HookTrigger.BEFORE_AGENT,
                   command=_echo("AI_AGENT_USER_MESSAGE", "before_agent.txt")),
        HookConfig(name="oe", trigger=HookTrigger.ON_ERROR,
                   command=_echo("AI_AGENT_ERROR", "on_error.txt")),
    ]
    cfg = Config(cwd=tmp, hooks_enabled=True, hooks=hooks)
    hs = HookSystem(cfg)
    check("HookSystem loaded 4 enabled hooks", len(hs.hooks) == 4)

    # ---- direct triggers ----
    await hs.trigger_before_tool("read_file", {"path": "x"})
    check("before_tool marker written", "read_file" in (read("before_tool.txt") or ""))

    await hs.trigger_after_tool("read_file", {"path": "x"},
                                ToolResult.success_result("ignored"))
    check("after_tool fired (tool name)", "done_read_file" in (read("after_tool.txt") or ""))

    # AI_AGENT_TOOL_RESULT is passed through (verified with a clean value).
    cfg_res = Config(cwd=tmp, hooks_enabled=True, hooks=[
        HookConfig(name="res", trigger=HookTrigger.AFTER_TOOL,
                   command=_echo("AI_AGENT_TOOL_RESULT", "result_env.txt")),
    ])
    await HookSystem(cfg_res).trigger_after_tool("t", {}, ToolResult.success_result("HELLO_RESULT"))
    check("after_tool captured AI_AGENT_TOOL_RESULT", "HELLO_RESULT" in (read("result_env.txt") or ""))

    await hs.trigger_before_agent("do the thing")
    check("before_agent captured user message", "do the thing" in (read("before_agent.txt") or ""))

    await hs.trigger_on_error(RuntimeError("boom-error"))
    check("on_error captured error text", "boom-error" in (read("on_error.txt") or ""))

    # ---- registry.invoke fires before+after around a real tool ----
    for f in ("before_tool.txt", "after_tool.txt"):
        (tmp / f).unlink(missing_ok=True)
    reg = create_default_registry(cfg)
    await reg.invoke("list_dir", {}, tmp, hook_system=hs)
    check("invoke fired before_tool hook", "list_dir" in (read("before_tool.txt") or ""))
    check("invoke fired after_tool hook", read("after_tool.txt") is not None)

    # ---- inline script hook ----
    cfg_s = Config(cwd=tmp, hooks_enabled=True, hooks=[
        HookConfig(name="script", trigger=HookTrigger.BEFORE_TOOL,
                   script=_echo_lit("scripted", "script_marker.txt")),
    ])
    await HookSystem(cfg_s).trigger_before_tool("t", {})
    check("inline script hook runs", "scripted" in (read("script_marker.txt") or ""))

    # ---- disabled -> no-op ----
    (tmp / "before_tool.txt").unlink(missing_ok=True)
    cfg_off = Config(cwd=tmp, hooks_enabled=False, hooks=hooks)
    hs_off = HookSystem(cfg_off)
    check("hooks_enabled=False loads no hooks", len(hs_off.hooks) == 0)
    await hs_off.trigger_before_tool("read_file", {})
    check("disabled hooks write nothing", read("before_tool.txt") is None)

    # ---- per-hook enabled flag respected ----
    cfg_mixed = Config(cwd=tmp, hooks_enabled=True, hooks=[
        HookConfig(name="off", trigger=HookTrigger.BEFORE_AGENT,
                   command=_echo_lit("x", "should_not_exist.txt"), enabled=False),
    ])
    await HookSystem(cfg_mixed).trigger_before_agent("hi")
    check("disabled individual hook skipped", read("should_not_exist.txt") is None)

    print("\n=== SUMMARY ===")
    failed = [l for l, ok in results if not ok]
    print(f"{len(results)-len(failed)}/{len(results)} passed")
    if failed:
        print("FAILED:", failed)
    return 1 if failed else 0


sys.exit(asyncio.run(main()))
