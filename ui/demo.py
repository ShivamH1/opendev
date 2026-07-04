from ui.tui import TUI, get_console
from tools.base import FileDiff
from pathlib import Path

console = get_console()


def run_demo() -> None:
    """Render the styled placeholders + a sample transcript to preview the UI."""
    from tools.base import FileDiff

    tui = TUI(console=console)
    tui.set_status(
        model="openrouter/free",
        session_id="a1b2c3",
        ctx_total=64000,
        cwd=str(Path.cwd()),
        approval="on-request",
        temperature=0.7,
        max_turns=50,
    )
    tui._ctx_used = 41000

    tui._add(tui._user_block("refactor the retry logic and add tests"))
    tui._append_assistant(
        "I'll examine the client logic and add exponential backoff with tests."
    )
    tui._assistant = None

    class _Call:
        def __init__(self, name, call_id, arguments):
            self.name, self.call_id, self.arguments = name, call_id, arguments

    class _Res:
        def __init__(self, **kw):
            self.success = kw.get("success", True)
            self.output = kw.get("output", "")
            self.error = kw.get("error")
            self.metadata = kw.get("metadata", {})
            self.exit_code = kw.get("exit_code")
            self.diff = kw.get("diff")

    tui._finish_tool(
        _Call("read_file", "1", {"path": "client/llm_client.py"}),
        _Res(output="...", metadata={"lines": 166}),
    )
    diff = FileDiff(
        path=Path("client/llm_client.py"),
        old_content="def retry(self):\n    pass\n",
        new_content="def retry_with_backoff(self, attempt):\n    time.sleep(2 ** attempt)\n",
    )
    tui._finish_tool(
        _Call("edit", "2", {"path": "client/llm_client.py"}),
        _Res(output="edited", diff=diff),
    )
    tui._start_tool(_Call("shell", "3", {"command": "pytest -q"}))
    tui.show_subagent("test-writer")
    tui.show_compaction("context compacted · pruned 12 old tool outputs, ~8k reclaimed")
    tui.show_loop("repeated tool call detected — pausing to re-plan")
    tui.set_mcp(2, 2)
    tui.show_mcp_badge(2, 2)
    tui.show_mcp_servers(
        [
            {"name": "filesystem", "status": "connected", "tools": 8},
            {"name": "github", "status": "error", "tools": 0},
        ]
    )
    tui.show_approval(
        "client/llm_client.py",
        ["+def retry_with_backoff(self, attempt):", "-def retry(self):"],
    )

    if tui.is_tty:
        import readchar

        tui.start()
        try:
            readchar.readkey()  # hold the full-screen view until a key is pressed
        finally:
            tui.stop()
    else:
        tui.print_blocks()
