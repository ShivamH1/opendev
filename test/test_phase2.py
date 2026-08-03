"""Phase 2 — Approval system decision logic + registry.invoke gate."""
import os, sys, asyncio
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
os.chdir(REPO)

from config.config import Config, ApprovalPolicy
from safety.approval import ApprovalManager, ApprovalContext, ApprovalDecision
from safety.commands import is_safe_command, is_dangerous_command
from tools.registry import ToolRegistry, create_default_registry
from tools.base import ToolConfirmation

results = []
def check(label, cond):
    results.append((label, bool(cond)))
    print(("PASS" if cond else "FAIL"), "-", label)

CWD = REPO

def ctx(**kw):
    base = dict(tool_name="t", params={}, is_mutating=True, affected_paths=[], command=None)
    base.update(kw)
    return ApprovalContext(**base)

async def main():
    # ---- safe / dangerous helpers ----
    check("is_safe_command('ls -la')", is_safe_command("ls -la"))
    check("is_dangerous_command('rm -rf /')", is_dangerous_command("rm -rf /"))

    # ---- on-request policy ----
    m = ApprovalManager(ApprovalPolicy.ON_REQUEST, CWD)
    check("non-mutating -> APPROVED",
          await m.check_approval(ctx(is_mutating=False)) == ApprovalDecision.APPROVED)
    check("dangerous cmd -> REJECTED",
          await m.check_approval(ctx(command="rm -rf /")) == ApprovalDecision.REJECTED)
    check("safe cmd -> APPROVED",
          await m.check_approval(ctx(command="git status")) == ApprovalDecision.APPROVED)
    check("unknown cmd -> NEEDS_CONFIRMATION (fix vs ref)",
          await m.check_approval(ctx(command="python deploy.py")) == ApprovalDecision.NEEDS_CONFIRMATION)
    check("write inside cwd -> APPROVED",
          await m.check_approval(ctx(affected_paths=[CWD / "a.py"])) == ApprovalDecision.APPROVED)
    check("write outside cwd -> NEEDS_CONFIRMATION",
          await m.check_approval(ctx(affected_paths=[Path(r"C:\Windows\x.py")])) == ApprovalDecision.NEEDS_CONFIRMATION)

    # ---- yolo approves everything (even dangerous) ----
    my = ApprovalManager(ApprovalPolicy.YOLO, CWD)
    check("yolo: dangerous -> APPROVED",
          await my.check_approval(ctx(command="rm -rf /")) == ApprovalDecision.APPROVED)

    # ---- never: safe approved, others rejected ----
    mn = ApprovalManager(ApprovalPolicy.NEVER, CWD)
    check("never: safe cmd -> APPROVED",
          await mn.check_approval(ctx(command="ls")) == ApprovalDecision.APPROVED)
    check("never: unknown cmd -> REJECTED",
          await mn.check_approval(ctx(command="python deploy.py")) == ApprovalDecision.REJECTED)

    # ---- request_confirmation delegates to callback ----
    calls = []
    async def cb(conf: ToolConfirmation) -> bool:
        calls.append(conf.tool_name)
        return False
    mc = ApprovalManager(ApprovalPolicy.ON_REQUEST, CWD, confirmation_callback=cb)
    denied = await mc.request_confirmation(ToolConfirmation("write_file", {}, "d"))
    check("callback invoked", calls == ["write_file"])
    check("callback denial propagates", denied is False)
    # no callback -> approve (headless)
    m2 = ApprovalManager(ApprovalPolicy.ON_REQUEST, CWD)
    check("no callback -> approve", await m2.request_confirmation(ToolConfirmation("x", {}, "d")) is True)

    # ---- registry.invoke gate: shell dangerous rejected without executing ----
    reg = create_default_registry(Config())
    mgr = ApprovalManager(ApprovalPolicy.ON_REQUEST, CWD)
    res = await reg.invoke("shell", {"command": "rm -rf /"}, CWD, approval_manager=mgr)
    check("invoke: dangerous shell blocked", res.success is False and (res.metadata or {}).get("approval") == "rejected")

    # ---- registry.invoke gate: unknown cmd asks; callback deny -> denied ----
    async def deny_cb(conf): return False
    mgr2 = ApprovalManager(ApprovalPolicy.ON_REQUEST, CWD, confirmation_callback=deny_cb)
    res2 = await reg.invoke("shell", {"command": "python deploy.py"}, CWD, approval_manager=mgr2)
    check("invoke: denied cmd not run", res2.success is False and (res2.metadata or {}).get("approval") == "denied")

    # ---- yolo lets a write through (auto-approve path) ----
    mgr3 = ApprovalManager(ApprovalPolicy.YOLO, CWD)
    res3 = await reg.invoke("shell", {"command": "echo hi"}, CWD, approval_manager=mgr3)
    check("invoke: yolo echo runs", res3.success is True and "hi" in res3.output)

    # ---- backward compat: no approval_manager still works ----
    res4 = await reg.invoke("shell", {"command": "echo compat"}, CWD)
    check("invoke: no approval_manager still runs", res4.success is True and "compat" in res4.output)

    # ---- registry.invoke plumbs a diff into the confirmation (wiring test) ----
    from tools.builtin.write_file import WriteFileTool
    import tempfile

    outside_tmp = Path(tempfile.mkdtemp(prefix="opendev_outside_"))
    reg_wf = ToolRegistry(Config())
    reg_wf.register_tool(WriteFileTool(Config()))
    seen = {}

    async def cap_cb(conf):
        seen["diff"] = conf.diff
        return False  # deny — we only care that the diff was plumbed through

    mgr_wf = ApprovalManager(ApprovalPolicy.ON_REQUEST, CWD, confirmation_callback=cap_cb)
    await reg_wf.invoke(
        "write_file",
        {"path": str(outside_tmp / "x.txt"), "content": "new\n"},
        CWD,
        approval_manager=mgr_wf,
    )
    check("registry.invoke plumbs a diff into the confirmation",
          seen.get("diff") is not None and seen["diff"].new_content == "new\n")

    print("\n=== SUMMARY ===")
    failed = [l for l, ok in results if not ok]
    print(f"{len(results)-len(failed)}/{len(results)} passed")
    if failed:
        print("FAILED:", failed)
    return 1 if failed else 0

sys.exit(asyncio.run(main()))
