"""Detection of destructive shell commands.

Regex-based (not substring) so variations in spacing and flags are still caught.
Used by the shell tool to refuse running commands that could damage the host.
"""

import re

# Patterns that indicate a destructive or host-endangering command.
DANGEROUS_PATTERNS: list[str] = [
    # Filesystem destruction
    r"rm\s+(-[a-z]*r[a-z]*f?|-[a-z]*f[a-z]*r?|--recursive)\s+(-[a-z]+\s+)*[/~]",
    r"rm\s+-[a-z]*r[a-z]*f?\s+\*",
    r"rmdir\s+[/~]",
    # Disk / partition operations
    r"\bdd\s+if=",
    r"\bmkfs\b",
    r"\bfdisk\b",
    r"\bparted\b",
    r">\s*/dev/sd[a-z]",
    # System power state
    r"\bshutdown\b",
    r"\breboot\b",
    r"\bhalt\b",
    r"\bpoweroff\b",
    r"\binit\s+[06]\b",
    # Permission / ownership changes on root or home
    r"chmod\s+(-R\s+)?777\s+[/~]",
    r"chown\s+-R\s+\S+\s+[/~]",
    # Code execution piped from the network
    r"(curl|wget)\s+.*\|\s*(bash|sh|zsh)\b",
    # Network listener that opens a shell
    r"\bnc\s+-l",
    r"\bnetcat\s+-l",
    # Fork bomb
    r":\s*\(\s*\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:",
    # Windows full-disk format
    r"\bformat\s+[a-z]:",
]

# Read-only / obviously-safe commands that can be auto-approved without asking.
SAFE_PATTERNS: list[str] = [
    r"^(ls|dir|pwd|cd|echo|cat|head|tail|less|more|wc)(\s|$)",
    r"^(find|locate|which|whereis|file|stat)(\s|$)",
    r"^git\s+(status|log|diff|show|branch|remote|tag)(\s|$)",
    r"^(npm|yarn|pnpm)\s+(list|ls|outdated)(\s|$)",
    r"^pip\s+(list|show|freeze)(\s|$)",
    r"^cargo\s+(tree|search)(\s|$)",
    r"^(grep|awk|sed|cut|sort|uniq|tr|diff|comm)(\s|$)",
    r"^(date|cal|uptime|whoami|id|groups|hostname|uname)(\s|$)",
    r"^(env|printenv|set)$",
    r"^(ps|top|htop|pgrep)(\s|$)",
]

_COMPILED = [re.compile(p, re.IGNORECASE) for p in DANGEROUS_PATTERNS]
_COMPILED_SAFE = [re.compile(p, re.IGNORECASE) for p in SAFE_PATTERNS]


def find_dangerous_pattern(command: str) -> str | None:
    """Return the first dangerous pattern the command matches, or None."""
    # Collapse the fork-bomb's whitespace variants so they can't slip past.
    candidates = (command, command.replace(" ", ""))
    for regex, source in zip(_COMPILED, DANGEROUS_PATTERNS):
        if any(regex.search(c) for c in candidates):
            return source
    return None


def is_dangerous_command(command: str) -> bool:
    return find_dangerous_pattern(command) is not None


def is_safe_command(command: str) -> bool:
    """Return True if the command matches a known read-only/safe pattern."""
    return any(regex.search(command) for regex in _COMPILED_SAFE)
