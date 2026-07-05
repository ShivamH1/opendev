"""config/ — model validators, merging, layered loading, validation."""
import os, sys, tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
os.chdir(REPO)

import config.loader as loader
from config.loader import _merge_dicts, load_config
from config.config import (
    Config, MCPServerConfig, HookConfig, HookTrigger, ApprovalPolicy,
)
from pydantic import ValidationError

results = []
def check(label, cond):
    results.append((label, bool(cond)))
    print(("PASS" if cond else "FAIL"), "-", label)

def _raises(fn) -> bool:
    try:
        fn()
        return False
    except Exception:
        return True

# ---- _merge_dicts (project overrides system, nested merge) ----
base = {"a": 1, "model": {"name": "x", "temperature": 1.0}}
override = {"a": 2, "model": {"temperature": 0.5}}
merged = _merge_dicts(base, override)
check("merge overrides scalar", merged["a"] == 2)
check("merge deep-merges nested", merged["model"] == {"name": "x", "temperature": 0.5})

# ---- MCPServerConfig xor validator ----
check("mcp needs command or url",
      _raises(lambda: MCPServerConfig(enabled=True)))
check("mcp rejects both command and url",
      _raises(lambda: MCPServerConfig(enabled=True, command="x", url="http://y")))
check("mcp accepts command only",
      MCPServerConfig(enabled=True, command="x").command == "x")

# ---- HookConfig validator ----
check("hook needs command or script",
      _raises(lambda: HookConfig(name="h", trigger=HookTrigger.BEFORE_TOOL)))
check("hook accepts command", HookConfig(name="h", trigger=HookTrigger.BEFORE_TOOL, command="echo").command == "echo")

# ---- ApprovalPolicy value (typo fixed) ----
check("approval auto-edit value", ApprovalPolicy("auto-edit") == ApprovalPolicy.AUTO_EDIT)
check("approval rejects bad value", _raises(lambda: ApprovalPolicy("auto-edut")))

# ---- Config.validate() flags a bad cwd ----
bad = Config(cwd=Path("Z:/definitely/not/here_xyz"))
errs = bad.validate()
check("validate returns a list", isinstance(errs, list))
check("validate flags missing cwd", any("does not exist" in e for e in errs))

# ---- load_config: project .opendev/config.toml is read & merged ----
proj = Path(tempfile.mkdtemp(prefix="opendev_cfg_"))
(proj / ".opendev").mkdir()
(proj / ".opendev" / "config.toml").write_text(
    "max_turns = 7\napproval_policy = \"yolo\"\n", encoding="utf-8"
)
# Isolate from any real system config on this machine.
loader.get_system_config_path = lambda: proj / "no_such_system_config.toml"
cfg = load_config(proj)
check("load_config reads project max_turns", cfg.max_turns == 7)
check("load_config reads project approval_policy", cfg.approval_policy == ApprovalPolicy.YOLO)
check("load_config sets cwd", Path(cfg.cwd).resolve() == proj.resolve())

# ---- AGENTS.md becomes developer_instructions ----
(proj / "AGENTS.md").write_text("Follow the house style.", encoding="utf-8")
cfg2 = load_config(proj)
check("AGENTS.md -> developer_instructions",
      cfg2.developer_instructions == "Follow the house style.")

print("\n=== SUMMARY ===")
failed = [l for l, ok in results if not ok]
print(f"{len(results)-len(failed)}/{len(results)} passed")
if failed:
    print("FAILED:", failed)
sys.exit(1 if failed else 0)
