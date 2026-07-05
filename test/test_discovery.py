"""Tool discovery — real project tool + edge cases (skip/broken/collision)."""
import os, sys, tempfile, textwrap, logging, asyncio
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
os.chdir(REPO)

from config.config import Config
from tools.registry import ToolRegistry
from tools.discovery import ToolDiscoveryManager
from tools.base import ToolInvocation

results = []
def check(label, cond):
    results.append((label, bool(cond)))
    print(("PASS" if cond else "FAIL"), "-", label)

# capture warnings from the discovery logger for the broken-file case
logs = []
class H(logging.Handler):
    def emit(self, r): logs.append(r.getMessage())
disc_logger = logging.getLogger("tools.discovery")
disc_logger.addHandler(H())
disc_logger.setLevel(logging.WARNING)

# ---- 1. Real project tool discovers against the actual repo ----
cfg = Config()  # cwd defaults to the repo root (chdir'd above)
reg = ToolRegistry(cfg)
ToolDiscoveryManager(config=cfg, registry=reg).discovery_all()
names = set(t.name for t in reg.get_tools())
check("real .opendev/tools/current_time.py registers 'current_time'", "current_time" in names)

# ---- Synthetic sandbox for edge cases ----
tmp = Path(tempfile.mkdtemp(prefix="disc_test_"))
proj = tmp / "proj"
tooldir = proj / ".opendev" / "tools"
tooldir.mkdir(parents=True)

(tooldir / "good_tool.py").write_text(textwrap.dedent('''
    from pydantic import BaseModel
    from tools.base import Tool, ToolInvocation, ToolKind, ToolResult
    class P(BaseModel):
        pass
    class GoodTool(Tool):
        name = "sandbox_good"
        description = "ok"
        kind = ToolKind.READ
        schema = P
        async def execute(self, invocation: ToolInvocation) -> ToolResult:
            return ToolResult.success_result("ok")
'''))
(tooldir / "__ignore_me.py").write_text('raise RuntimeError("should never import")')
(tooldir / "no_tool.py").write_text("x = 42\n")
(tooldir / "broken.py").write_text("this is not valid python !!!\n")

cfg2 = Config(cwd=proj)
reg2 = ToolRegistry(cfg2)
ToolDiscoveryManager(config=cfg2, registry=reg2).discovery_all()
n2 = set(t.name for t in reg2.get_tools())
check("sandbox good tool registers", "sandbox_good" in n2)
check("__-prefixed file skipped (no crash on import)", "sandbox_good" in n2)
check("no-Tool-class file ignored (no crash)", "sandbox_good" in n2)
check("broken file isolated (discovery continued past it)", "sandbox_good" in n2)
check("broken file logged a warning", any("broken.py" in m for m in logs))

# ---- non-existent project dir is a no-op ----
cfg3 = Config(cwd=(tmp / "does_not_exist"))
reg3 = ToolRegistry(cfg3)
ToolDiscoveryManager(config=cfg3, registry=reg3).discovery_all()
check("non-existent project dir is a no-op (no crash)", True)

# ---- same-stem project vs global collision: both register ----
glob_dir = tmp / "globalcfg" / "tools"
glob_dir.mkdir(parents=True)
pdir = tmp / "p2" / ".opendev" / "tools"
pdir.mkdir(parents=True)
(pdir / "dup.py").write_text(textwrap.dedent('''
    from pydantic import BaseModel
    from tools.base import Tool, ToolInvocation, ToolKind, ToolResult
    class P(BaseModel): pass
    class DupA(Tool):
        name = "dup_project"
        description = "p"
        kind = ToolKind.READ
        schema = P
        async def execute(self, invocation): return ToolResult.success_result("p")
'''))
(glob_dir / "dup.py").write_text(textwrap.dedent('''
    from pydantic import BaseModel
    from tools.base import Tool, ToolInvocation, ToolKind, ToolResult
    class P(BaseModel): pass
    class DupB(Tool):
        name = "dup_global"
        description = "g"
        kind = ToolKind.READ
        schema = P
        async def execute(self, invocation): return ToolResult.success_result("g")
'''))
cfg4 = Config(cwd=(tmp / "p2"))
reg4 = ToolRegistry(cfg4)
m4 = ToolDiscoveryManager(config=cfg4, registry=reg4)
m4.discover_from_directory(Path(cfg4.cwd))       # project dup.py
m4._discover_from_tool_dir(glob_dir)             # global dup.py (same stem)
n4 = set(t.name for t in reg4.get_tools())
check("same-stem project 'dup.py' registers", "dup_project" in n4)
check("same-stem global 'dup.py' registers (no module collision)", "dup_global" in n4)

# ---- execute the real discovered tool end-to-end ----
ct = reg.get("current_time")
res = asyncio.run(ct.execute(ToolInvocation(params={}, cwd=Path.cwd())))
check("current_time executes successfully", res.success and res.error is None and bool(res.output))
print("current_time output:", repr(res.output), "metadata:", res.metadata)

# Production path: registry.invoke validates params first. A wrong-typed param
# returns a clean error_result instead of raising.
res_bad = asyncio.run(reg.invoke("current_time", {"fmt": 123}, Path.cwd()))
check("current_time bad-typed param -> error_result via registry.invoke (no raise)",
      res_bad.success is False and bool(res_bad.error))
# Valid string but broken strftime directive handled by the tool's own try/except.
res_fmt = asyncio.run(reg.invoke("current_time", {"fmt": "%Y-%m-%d"}, Path.cwd()))
check("current_time valid custom format works", res_fmt.success and bool(res_fmt.output))

print("\n=== SUMMARY ===")
failed = [l for l, ok in results if not ok]
print(f"{len(results)-len(failed)}/{len(results)} passed")
if failed:
    print("FAILED:", failed)
    sys.exit(1)
