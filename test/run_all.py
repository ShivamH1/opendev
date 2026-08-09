"""Run every test script in this folder and print a combined summary.

Usage:
    python test/run_all.py
"""
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

# Ordered; mcp is last because it depends on the optional `fastmcp` package.
TESTS = [
    # per-part unit suites
    "test_safety.py",
    "test_utils.py",
    "test_client.py",
    "test_config.py",
    "test_context.py",
    "test_registry.py",
    "test_parallel_reads.py",
    "test_tools.py",
    "test_subagents.py",
    "test_discovery.py",
    # feature-phase suites
    "test_phase1.py",
    "test_phase2.py",
    "test_phase2_ui.py",
    "test_phase3.py",
    "test_phase4.py",
    # integration (needs fastmcp)
    "test_mcp.py",
]


def main() -> int:
    failures = []
    for name in TESTS:
        path = HERE / name
        if not path.exists():
            continue
        print(f"\n{'=' * 60}\n>>> {name}\n{'=' * 60}")
        proc = subprocess.run([sys.executable, str(path)])
        if proc.returncode != 0:
            failures.append(name)

    print(f"\n{'#' * 60}")
    if failures:
        print(f"FAILED SUITES: {', '.join(failures)}")
        return 1
    print("ALL SUITES PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
