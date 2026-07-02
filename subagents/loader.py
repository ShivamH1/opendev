"""Discovery and parsing of user-defined sub-agents.

Sub-agents are declared as Markdown files with a small YAML-style frontmatter
block, mirroring the ergonomics of Claude Code's `.claude/agents/*.md`:

    ---
    name: security_auditor
    description: Audits code for security vulnerabilities and unsafe patterns
    tools: read_file, grep, glob, list_dir
    max_turns: 15
    timeout_seconds: 400
    ---
    You are a meticulous application-security reviewer. Investigate the code for
    injection, authz, secret-handling and unsafe-deserialization issues...

The body (everything after the closing `---`) becomes the sub-agent's
`goal_prompt`. Only `name` is meaningful as a minimum; every other field has a
sensible default. Files live in two places, lowest precedence first:

    <user_config_dir>/agents/*.md      (global, shared across projects)
    <cwd>/.opendev/agents/*.md         (project-local, overrides global)

Later definitions with the same `name` replace earlier ones, so a project can
override a global agent by reusing its name. No third-party YAML dependency is
required — the frontmatter grammar we support is a deliberately small subset.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from config.loader import get_config_dir
from subagents.subagents import SubAgentDefinition

logger = logging.getLogger(__name__)

AGENTS_DIR_NAME = "agents"

# Frontmatter keys we understand; unknown keys are ignored (forward-compatible).
_LIST_KEYS = {"tools", "allowed_tools"}
_INT_KEYS = {"max_turns"}
_FLOAT_KEYS = {"timeout_seconds"}

_NAME_SANITIZE = re.compile(r"[^a-z0-9_]+")


def get_agents_dirs(cwd: Path) -> list[Path]:
    """Agent search directories, lowest precedence first (global, then project)."""
    return [
        get_config_dir() / AGENTS_DIR_NAME,
        cwd.resolve() / ".opendev" / AGENTS_DIR_NAME,
    ]


def _sanitize_name(name: str) -> str:
    """Reduce a raw name to a tool-safe identifier (``subagent_<name>``)."""
    slug = _NAME_SANITIZE.sub("_", name.strip().lower()).strip("_")
    return slug


def _split_frontmatter(text: str) -> tuple[dict[str, str], str]:
    """Return (frontmatter-lines-as-dict, body).

    A document with no leading ``---`` fence is treated as pure body with empty
    frontmatter, so a bare prompt file still yields a usable agent.
    """
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text

    fm_lines: list[str] = []
    body_start = len(lines)
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            body_start = i + 1
            break
        fm_lines.append(lines[i])
    else:
        # No closing fence — malformed; treat the whole thing as body.
        return {}, text

    raw: dict[str, str] = {}
    for line in fm_lines:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition(":")
        if not sep:
            continue
        raw[key.strip().lower()] = value.strip()

    body = "\n".join(lines[body_start:]).strip()
    return raw, body


def _parse_list(value: str) -> list[str] | None:
    """Parse ``a, b, c`` or ``[a, b, c]`` into a list; None means 'all tools'."""
    value = value.strip()
    if not value or value.lower() in {"all", "*"}:
        return None
    value = value.strip("[]")
    items = [v.strip().strip("'\"") for v in value.split(",")]
    items = [v for v in items if v]
    return items or None


def _definition_from_file(path: Path) -> SubAgentDefinition | None:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        logger.warning("Skipping unreadable agent file %s: %s", path, e)
        return None

    raw, body = _split_frontmatter(text)

    name = _sanitize_name(raw.get("name") or path.stem)
    if not name:
        logger.warning("Skipping agent file with empty name: %s", path)
        return None

    goal_prompt = body or raw.get("description") or f"You are the {name} sub-agent."

    kwargs: dict = {
        "name": name,
        "description": raw.get("description")
        or f"User-defined sub-agent '{name}'.",
        "goal_prompt": goal_prompt,
    }

    tools_value = raw.get("tools", raw.get("allowed_tools"))
    if tools_value is not None:
        kwargs["allowed_tools"] = _parse_list(tools_value)

    if "max_turns" in raw:
        try:
            kwargs["max_turns"] = int(raw["max_turns"])
        except ValueError:
            logger.warning("Invalid max_turns in %s: %r", path, raw["max_turns"])

    if "timeout_seconds" in raw:
        try:
            kwargs["timeout_seconds"] = float(raw["timeout_seconds"])
        except ValueError:
            logger.warning(
                "Invalid timeout_seconds in %s: %r", path, raw["timeout_seconds"]
            )

    return SubAgentDefinition(**kwargs)


def load_user_subagent_definitions(cwd: Path) -> list[SubAgentDefinition]:
    """Discover user/project sub-agents from disk.

    Project definitions override global ones (and any built-in default) that
    share the same name. Returns definitions in a stable order: earlier-defined
    (lower precedence) first, with overridden duplicates removed.
    """
    by_name: dict[str, SubAgentDefinition] = {}
    for directory in get_agents_dirs(cwd):
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob("*.md")):
            definition = _definition_from_file(path)
            if definition is not None:
                by_name[definition.name] = definition
                logger.info("Loaded sub-agent '%s' from %s", definition.name, path)

    return list(by_name.values())
