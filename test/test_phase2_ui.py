"""Phase 2 — Slash-command router + interactive approval future."""
import os, sys, asyncio, io, contextlib
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
os.chdir(REPO)

from config.config import Config, ApprovalPolicy
from agent.agent import Agent
from main import CLI
from tools.base import ToolConfirmation, FileDiff

results = []
def check(label, cond):
    results.append((label, bool(cond)))
    print(("PASS" if cond else "FAIL"), "-", label)


async def main():
    cli = CLI(Config())
    async with Agent(cli.config, confirmation_callback=cli._confirm) as agent:
        cli.agent = agent
        session = agent.session

        # ---- ToolConfirmation.diff field ----
        conf_no_diff = ToolConfirmation("write_file", {"path": "x"}, "d")
        check("ToolConfirmation.diff defaults to None", conf_no_diff.diff is None)
        fd = FileDiff(path=Path("x"), old_content="a\n", new_content="b\n")
        conf_with_diff = ToolConfirmation("write_file", {"path": "x"}, "d", diff=fd)
        check("ToolConfirmation.diff can be set", conf_with_diff.diff is fd)

        # ---- command router ----
        check("/help handled", await cli._handle_command("/help") is True)
        check("/tools handled", await cli._handle_command("/tools") is True)
        check("/stats handled", await cli._handle_command("/stats") is True)
        check("non-command ignored", await cli._handle_command("hello") is False)

        await cli._handle_command("/approval yolo")
        check("/approval updates config", cli.config.approval_policy == ApprovalPolicy.YOLO)
        check("/approval updates session manager",
              session.approval_manager.approval_policy == ApprovalPolicy.YOLO)

        await cli._handle_command("/approval bogus")  # invalid -> unchanged
        check("/approval invalid keeps policy", cli.config.approval_policy == ApprovalPolicy.YOLO)

        await cli._handle_command("/model gpt-test")
        check("/model updates config", cli.config.model_name == "gpt-test")

        session.context_manager.add_user_message("x")
        await cli._handle_command("/clear")
        check("/clear empties context", session.context_manager.message_count == 0)

        # ---- approval future flow (simulate interactive TTY) ----
        cli.tui._is_tty = True
        cli.tui._reader_started = True

        async def approve_after():
            # let _confirm create the future, then answer 'a'
            await asyncio.sleep(0.05)
            cli._resolve_approval("a")
        conf = ToolConfirmation("write_file", {"path": "out.txt"}, "write out.txt")
        allow_task = asyncio.create_task(cli._confirm(conf))
        asyncio.create_task(approve_after())
        allowed = await allow_task
        check("approval: 'a' -> allowed", allowed is True)
        check("approval: future cleared after", cli._approval_future is None)

        async def deny_after():
            await asyncio.sleep(0.05)
            cli._resolve_approval("d")
        deny_task = asyncio.create_task(cli._confirm(conf))
        asyncio.create_task(deny_after())
        denied = await deny_task
        check("approval: 'd' -> denied", denied is False)

        # ---- _cap_preview_lines ----
        from main import _cap_preview_lines
        short = ["a", "b", "c"]
        check("_cap_preview_lines passes through under the limit",
              _cap_preview_lines(short, limit=60) == short)
        long_lines = [f"line{i}" for i in range(65)]
        capped = _cap_preview_lines(long_lines, limit=60)
        check("_cap_preview_lines truncates over the limit", len(capped) == 61)
        check("_cap_preview_lines appends a count note",
              "5 more lines" in capped[-1])

        # ---- _approval_view surfaces a capped diff ----
        fd_short = FileDiff(path=Path("a.txt"), old_content="x\n", new_content="y\n")
        conf_short = ToolConfirmation("write_file", {"path": "a.txt"}, "d", diff=fd_short)
        label, lines = cli._approval_view(conf_short)
        check("_approval_view returns a label with the path", "a.txt" in label)
        check("_approval_view returns diff lines when diff is set",
              lines is not None and any(ln.startswith("+y") for ln in lines))

        conf_none = ToolConfirmation("write_file", {"path": "a.txt"}, "d")
        _, lines_none = cli._approval_view(conf_none)
        check("_approval_view returns None diff_lines when diff is unset", lines_none is None)

        conf_shell = ToolConfirmation("shell", {"command": "ls"}, "d")
        label_shell, lines_shell = cli._approval_view(conf_shell)
        check("_approval_view: shell label unaffected", "ls" in label_shell)
        check("_approval_view: shell has no diff lines", lines_shell is None)

        # ---- non-tty fallback prints the diff before prompting ----
        cli.tui._is_tty = False
        fd_nontty = FileDiff(path=Path("b.txt"), old_content="old\n", new_content="new\n")
        conf_nontty = ToolConfirmation("write_file", {"path": "b.txt"}, "d", diff=fd_nontty)
        buf = io.StringIO()
        with patch("builtins.input", return_value="a"):
            with contextlib.redirect_stdout(buf):
                allowed_nontty = await cli._confirm(conf_nontty)
        check("non-tty confirm prints the diff", "+new" in buf.getvalue())
        check("non-tty confirm still returns the allow decision", allowed_nontty is True)
        cli.tui._is_tty = True

    print("\n=== SUMMARY ===")
    failed = [l for l, ok in results if not ok]
    print(f"{len(results)-len(failed)}/{len(results)} passed")
    if failed:
        print("FAILED:", failed)
    return 1 if failed else 0


sys.exit(asyncio.run(main()))
