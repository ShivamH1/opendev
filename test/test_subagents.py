"""subagents/ — markdown frontmatter parsing, loading, defaults, tool facade."""
import os, sys, tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
os.chdir(REPO)

import subagents.loader as loader
from subagents.loader import (
    _split_frontmatter, _parse_list, _definition_from_file, _sanitize_name,
    load_user_subagent_definitions,
)
from subagents.subagents import (
    SubAgent, SubAgentDefinition, get_default_subagent_definitions,
)
from config.config import Config

results = []
def check(label, cond):
    results.append((label, bool(cond)))
    print(("PASS" if cond else "FAIL"), "-", label)

# ---- _split_frontmatter ----
fm, body = _split_frontmatter("---\nname: foo\ntools: a, b\n---\nHello body")
check("frontmatter parsed to dict", fm.get("name") == "foo" and fm.get("tools") == "a, b")
check("body extracted after fence", body == "Hello body")

fm2, body2 = _split_frontmatter("no fence here")
check("no fence -> empty fm, whole body", fm2 == {} and body2 == "no fence here")

fm3, body3 = _split_frontmatter("---\nname: x\nno closing fence")
check("malformed (no closing) -> treated as body", fm3 == {})

# ---- _parse_list ----
check("list comma", _parse_list("a, b, c") == ["a", "b", "c"])
check("list brackets+quotes", _parse_list("[ 'x', \"y\" ]") == ["x", "y"])
check("list 'all' -> None", _parse_list("all") is None)
check("list empty -> None", _parse_list("") is None)

# ---- _sanitize_name ----
check("sanitize lowercases + underscores", _sanitize_name("Security Auditor!") == "security_auditor")

# ---- _definition_from_file ----
tmp = Path(tempfile.mkdtemp(prefix="opendev_agents_"))
md = tmp / "Sec Auditor.md"
md.write_text(
    "---\n"
    "name: Sec Auditor\n"
    "description: Finds vulns\n"
    "tools: read_file, grep\n"
    "max_turns: 12\n"
    "timeout_seconds: 300\n"
    "---\n"
    "You are a security reviewer.\n",
    encoding="utf-8",
)
d = _definition_from_file(md)
check("definition name sanitized", d.name == "sec_auditor")
check("definition description", d.description == "Finds vulns")
check("definition allowed_tools", d.allowed_tools == ["read_file", "grep"])
check("definition max_turns", d.max_turns == 12)
check("definition timeout", d.timeout_seconds == 300.0)
check("definition goal_prompt = body", d.goal_prompt == "You are a security reviewer.")

# ---- load_user_subagent_definitions: project overrides global by name ----
gtmp = Path(tempfile.mkdtemp(prefix="opendev_global_"))
(gtmp / "agents").mkdir()
(gtmp / "agents" / "dup.md").write_text(
    "---\nname: dup\n---\nGLOBAL version", encoding="utf-8"
)
loader.get_config_dir = lambda: gtmp  # redirect the "global" dir

proj = Path(tempfile.mkdtemp(prefix="opendev_proj_"))
(proj / ".opendev" / "agents").mkdir(parents=True)
(proj / ".opendev" / "agents" / "dup.md").write_text(
    "---\nname: dup\n---\nPROJECT version", encoding="utf-8"
)
(proj / ".opendev" / "agents" / "only_proj.md").write_text(
    "---\nname: only_proj\n---\nproject-only agent", encoding="utf-8"
)

defs = load_user_subagent_definitions(proj)
by_name = {d.name: d for d in defs}
check("loads project + global agents", {"dup", "only_proj"} <= set(by_name))
check("project overrides global for same name", by_name["dup"].goal_prompt == "PROJECT version")

# ---- default definitions ----
defaults = get_default_subagent_definitions()
names = {d.name for d in defaults}
check("defaults include codebase_investigator + code_reviewer",
      "codebase_investigator" in names and "code_reviewer" in names)
check("defaults are SubAgentDefinition", all(isinstance(d, SubAgentDefinition) for d in defaults))

# ---- SubAgent facade ----
sa = SubAgent(Config(), SubAgentDefinition(name="foo", description="does foo", goal_prompt="be foo"))
check("SubAgent.name is namespaced", sa.name == "subagent_foo")
check("SubAgent.description mentions delegation + the agent",
      "Delegate" in sa.description and "foo" in sa.description)
check("SubAgent is mutating", sa.is_mutating({}) is True)

print("\n=== SUMMARY ===")
failed = [l for l, ok in results if not ok]
print(f"{len(results)-len(failed)}/{len(results)} passed")
if failed:
    print("FAILED:", failed)
sys.exit(1 if failed else 0)
