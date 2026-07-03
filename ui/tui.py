from __future__ import annotations

import asyncio
import random
import threading
import time
from typing import TYPE_CHECKING, Any

from rich import box
from rich.console import Console, Group, RenderableType
from rich.layout import Layout
from rich.live import Live
from rich.padding import Padding
from rich.panel import Panel
from rich.rule import Rule
from rich.segment import Segment
from rich.spinner import Spinner
from rich.table import Table
from rich.text import Text
from rich.theme import Theme

if TYPE_CHECKING:
    from agent.events import AgentEvent


# ── code.html palette ────────────────────────────────────────────────────────
PALETTE = {
    "bg": "#0E0E10",
    "panel": "#141418",
    "raised": "#1A1A20",
    "card": "#16161B",
    "border": "#26262E",
    "border2": "#33333D",
    "ink": "#E7E4DF",
    "dim": "#8E8A83",
    "faint": "#56524C",
    "amber": "#FFB86C",
    "amber2": "#E0A45A",
    "cyan": "#7FD1DE",
    "green": "#5BD675",
    "blue": "#8FB6EC",
    "red": "#FF7E7E",
}

AGENT_THEME = Theme(
    {
        # General
        "info": PALETTE["cyan"],
        "warning": PALETTE["amber2"],
        "error": f"bold {PALETTE['red']}",
        "success": PALETTE["green"],
        "dim": PALETTE["dim"],
        "faint": PALETTE["faint"],
        "muted": PALETTE["faint"],
        "ink": PALETTE["ink"],
        "border": PALETTE["border"],
        "border2": PALETTE["border2"],
        "details": PALETTE["dim"],
        "highlight": f"bold {PALETTE['cyan']}",
        # Roles
        "user": f"bold {PALETTE['ink']}",
        "assistant": PALETTE["ink"],
        # Accents
        "amber": PALETTE["amber"],
        "amber2": PALETTE["amber2"],
        "cyan": PALETTE["cyan"],
        "green": PALETTE["green"],
        "blue": PALETTE["blue"],
        "red": PALETTE["red"],
        # Tools (accent by kind)
        "tool": f"bold {PALETTE['amber']}",
        "tool.read": PALETTE["cyan"],
        "tool.write": PALETTE["amber"],
        "tool.shell": PALETTE["blue"],
        "tool.network": PALETTE["blue"],
        "tool.memory": PALETTE["green"],
        "tool.mcp": PALETTE["cyan"],
        "code": PALETTE["ink"],
    }
)

# Map tool name -> theme accent style (TUI has no registry reference).
_TOOL_ACCENT = {
    "read_file": "tool.read",
    "list_dir": "tool.read",
    "grep": "tool.read",
    "glob": "tool.read",
    "write_file": "tool.write",
    "edit": "tool.write",
    "shell": "tool.shell",
    "web_search": "tool.network",
    "web_fetch": "tool.network",
    "todos": "tool.memory",
    "memory": "tool.memory",
}

# Short, fixed-width display labels so compact tool rows stay column-aligned.
_TOOL_LABEL = {
    "read_file": "Read",
    "write_file": "Write",
    "edit": "Edit",
    "shell": "Bash",
    "list_dir": "List",
    "grep": "Grep",
    "glob": "Glob",
    "web_search": "Search",
    "web_fetch": "Fetch",
    "todos": "Todos",
    "memory": "Memory",
}

SLASH_HINTS = ["/help", "/tools", "/mcp", "/compact", "/approval"]

# Claude Code-style "thinking" indicator.
_STAR_FRAMES = ["✶", "✸", "✹", "✺", "✹", "✷"]
_THINK_VERBS = [
    "Thinking",
    "Working",
    "Pondering",
    "Cooking",
    "Crunching",
    "Reasoning",
    "Brewing",
]

_console: Console | None = None


def get_console() -> Console:
    global _console
    if _console is None:
        # Ensure UTF-8 output so the UI's box/braille/glyph characters survive
        # even when stdout is redirected on Windows (defaults to cp1252).
        import sys

        for stream in (sys.stdout, sys.stderr):
            try:
                stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
            except (AttributeError, ValueError):
                pass
        _console = Console(theme=AGENT_THEME, highlight=False)
    return _console


def _accent(name: str) -> str:
    if name.startswith("subagent_"):
        return "amber"
    return _TOOL_ACCENT.get(name, "cyan")


def _shorten(s: str, n: int) -> str:
    s = s.strip()
    return s if len(s) <= n else s[: n - 1] + "…"


# ── scrolling body ───────────────────────────────────────────────────────────
class _ScrollBody:
    """Renders a window into the growing transcript. Anchored to the bottom
    (newest content) by default; `tui._scroll_offset` lifts the window upward so
    the user can scroll back through history inside the fixed Layout region."""

    def __init__(self, tui: "TUI"):
        self.tui = tui

    def __rich_console__(self, console: Console, options):
        blocks = self.tui._render_blocks()
        spaced: list[RenderableType] = []
        for i, b in enumerate(blocks):
            if i:
                spaced.append(Text(""))
            spaced.append(b)
        group = Group(*spaced) if spaced else Text("")

        height = options.height or console.height
        lines = console.render_lines(group, options.update(height=None), pad=False)

        max_off = max(0, len(lines) - height)
        self.tui._max_scroll = max_off
        off = min(max(0, self.tui._scroll_offset), max_off)
        end = len(lines) - off
        start = max(0, end - height)
        visible = lines[start:end]

        # top-pad so short transcripts stick to the bottom of the region
        for _ in range(max(0, height - len(visible))):
            yield Segment.line()
        for line in visible:
            yield from line
            yield Segment.line()


# ── the screen renderable (rebuilt each refresh for live header/footer/body) ──
class _Screen:
    def __init__(self, tui: "TUI"):
        self.tui = tui

    def __rich_console__(self, console: Console, options):
        yield self.tui._compose()


class TUI:
    def __init__(self, console: Console | None = None):
        self.console = console or get_console()
        self._is_tty = self.console.is_terminal

        self._blocks: list[RenderableType] = []
        self._assistant: Text | None = None
        self._running: dict[str, int] = {}  # call_id -> block index
        self._running_calls: dict[str, Any] = {}  # call_id -> tool_call (for interrupt)

        # Subagent activity (expandable with ^o).
        self._subagents: dict[str, int] = {}  # call_id -> block index
        self._subagent_data: dict[str, dict] = {}  # call_id -> captured activity
        self._subagent_order: list[str] = []  # call_ids in arrival order
        self._expanded: set[str] = set()  # call_ids currently expanded
        self._turn_had_output = False  # to flag an empty turn (no text/tools)

        self._model = ""
        self._session_id = ""
        self._cwd = ""
        self._ctx_used = 0
        self._ctx_total = 0
        self._mcp_connected = 0
        self._mcp_total = 0
        self._busy = False

        self._input_buffer = ""
        self._input_active = False
        self._notice: str | None = None  # transient footer hint (e.g. exit prompt)
        self._tick = 0

        # Persistent key reader (runs for the whole session so the user can type
        # while the agent is working). Posts ('submit'|'interrupt'|'eof', str)
        # events onto this queue for the main loop to consume.
        self._input_queue: asyncio.Queue[tuple[str, str]] | None = None
        self._reader_started = False

        self._thinking = False
        self._thinking_since = 0.0
        self._thinking_verb = _THINK_VERBS[0]

        self._scroll_offset = 0
        self._max_scroll = 0

        self._live: Live | None = None
        self._scroll = _ScrollBody(self)

    @property
    def is_tty(self) -> bool:
        return self._is_tty

    def print_blocks(self) -> None:
        """Flush the accumulated transcript to the console (single-shot mode)."""
        for i, block in enumerate(self._blocks):
            if i:
                self.console.print()
            self.console.print(block)

    # ── lifecycle ─────────────────────────────────────────────────────────
    def set_status(
        self,
        model: str | None = None,
        session_id: str | None = None,
        ctx_total: int | None = None,
        cwd: str | None = None,
    ) -> None:
        if model is not None:
            self._model = model
        if session_id is not None:
            self._session_id = session_id
        if ctx_total is not None:
            self._ctx_total = ctx_total
        if cwd is not None:
            self._cwd = cwd

    def set_mcp(self, connected: int, total: int) -> None:
        """Record MCP server counts for the persistent header badge."""
        self._mcp_connected = connected
        self._mcp_total = total

    def set_notice(self, message: str | None) -> None:
        """Show a transient hint on the footer (e.g. 'press ctrl+c again to exit')."""
        self._notice = message
        self._refresh()

    def clear_notice(self) -> None:
        if self._notice is not None:
            self._notice = None
            self._refresh()

    def start(self) -> None:
        if not self._is_tty or self._live is not None:
            return
        self._live = Live(
            _Screen(self),
            console=self.console,
            screen=True,
            refresh_per_second=20,
            transient=False,
        )
        self._live.start()

    def stop(self) -> None:
        if self._live is not None:
            self._live.stop()
            self._live = None

    def __enter__(self) -> "TUI":
        self.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.stop()

    def _refresh(self) -> None:
        if self._live is not None:
            self._live.refresh()

    # ── input ─────────────────────────────────────────────────────────────
    async def read_input(self) -> str:
        # Non-interactive / piped path only: plain blocking read, no Live.
        return await asyncio.to_thread(self._fallback_input)

    def _fallback_input(self) -> str:
        try:
            return input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            return "/exit"

    def _page(self) -> int:
        return max(1, (self.console.size.height - 8) // 2)

    def start_input_reader(self) -> None:
        """Begin reading keystrokes on a daemon thread for the whole session.

        The reader runs continuously — including while the agent is working — so
        the user can type (and submit) at any time. Completed lines and control
        keys are handed to the event loop as ('submit'|'interrupt'|'eof', text)
        items; the caller consumes them with ``next_input``. Live's own
        auto-refresh repaints the echoed buffer, so the thread never touches the
        renderer directly.
        """
        if self._reader_started or not self._is_tty:
            return
        self._reader_started = True
        self._input_active = True
        self._input_queue = asyncio.Queue()
        loop = asyncio.get_running_loop()
        queue = self._input_queue

        def post(kind: str, payload: str = "") -> None:
            loop.call_soon_threadsafe(queue.put_nowait, (kind, payload))

        thread = threading.Thread(
            target=self._reader_loop, args=(post,), name="tui-input", daemon=True
        )
        thread.start()

    async def next_input(self) -> tuple[str, str]:
        """Await the next input event from the reader thread."""
        assert self._input_queue is not None, "start_input_reader() not called"
        return await self._input_queue.get()

    def _reader_loop(self, post) -> None:
        import readchar

        buf: list[str] = []

        def sync_buffer() -> None:
            # Only a plain string assignment — safe to read from the render
            # thread; the visible echo updates on the next auto-refresh.
            self._input_buffer = "".join(buf)

        while True:
            try:
                key = readchar.readkey()
            except KeyboardInterrupt:
                # Some platforms surface ^C as an exception even in raw mode.
                buf.clear()
                sync_buffer()
                post("interrupt")
                continue
            if key in (readchar.key.ENTER, "\r", "\n"):
                line = "".join(buf).strip()
                buf.clear()
                sync_buffer()
                self._scroll_offset = 0  # jump back to the latest on submit
                post("submit", line)
            elif key in (readchar.key.BACKSPACE, "\x7f", "\x08"):
                if buf:
                    buf.pop()
                sync_buffer()
            elif key == readchar.key.PAGE_UP:
                self._scroll_offset = min(
                    self._scroll_offset + self._page(), self._max_scroll
                )
            elif key == readchar.key.PAGE_DOWN:
                self._scroll_offset = max(0, self._scroll_offset - self._page())
            elif key == readchar.key.UP:
                self._scroll_offset = min(self._scroll_offset + 1, self._max_scroll)
            elif key == readchar.key.DOWN:
                self._scroll_offset = max(0, self._scroll_offset - 1)
            elif key == readchar.key.CTRL_C:
                if buf:
                    # First, ^C just cancels the line being typed.
                    buf.clear()
                    sync_buffer()
                else:
                    # Empty line: interrupt a running turn, or arm exit.
                    post("interrupt")
            elif key == readchar.key.CTRL_D:
                post("eof")
                return
            elif key in ("\x0f", getattr(readchar.key, "CTRL_O", "\x0f")):
                # Expand/collapse the most recent subagent's activity.
                self._toggle_last_subagent()
            elif len(key) == 1 and key.isprintable():
                buf.append(key)
                self.clear_notice()  # any typing dismisses the exit hint
                sync_buffer()

    # ── event handling ──────────────────────────────────────────────────────
    def handle_event(self, event: "AgentEvent") -> None:
        from agent.events import AgentEventType as E

        t = event.type
        d = event.data

        if not self._is_tty:
            self._handle_event_plain(t, d)
            return

        if t == E.AGENT_START:
            self._busy = True
            self._assistant = None
            self._turn_had_output = False
            self._scroll_offset = 0  # follow the new turn
            self._add(self._user_block(d.get("message", "")))
            self._start_thinking()  # waiting on the first model response
        elif t == E.TEXT_DELTA:
            self._stop_thinking()  # tokens are streaming — that's the activity now
            if d.get("content"):
                self._turn_had_output = True
            self._append_assistant(d.get("content", ""))
        elif t == E.TEXT_COMPLETE:
            self._assistant = None  # close current paragraph
        elif t == E.TOOL_RUN_START:
            self._stop_thinking()  # the RUNNING card is the activity now
            self._turn_had_output = True
            self._start_tool(d.get("tool_call"))
        elif t == E.TOOL_RUN_COMPLETE:
            self._finish_tool(d.get("tool_call"), d.get("result"))
            self._start_thinking()  # model is called again to decide the next step
        elif t == E.COMPACTED:
            self.show_compaction(d.get("note", "context compacted"))
        elif t == E.LOOP_DETECTED:
            self.show_loop(f"loop detected — {d.get('reason', '')}")
        elif t == E.AGENT_ERROR:
            self._stop_thinking()
            self._assistant = None
            self._turn_had_output = True
            self._add(self._error_block(d.get("error", "Unknown error"), d.get("details")))
        elif t == E.AGENT_END:
            self._busy = False
            self._stop_thinking()
            if not self._turn_had_output:
                self._add(Text("· (no response)", style="faint"))
            self._update_ctx(d.get("usage"))
        self._refresh()

    def _handle_event_plain(self, t, d) -> None:
        """Fallback renderer for non-TTY (pipes/CI) — no Live, plain prints."""
        from agent.events import AgentEventType as E

        c = self.console
        if t == E.AGENT_START:
            c.print(f"[user]> {d.get('message','')}[/user]")
        elif t == E.TEXT_DELTA:
            c.print(d.get("content", ""), end="", markup=False)
        elif t == E.TEXT_COMPLETE:
            c.print()
        elif t == E.TOOL_RUN_START:
            tc = d.get("tool_call")
            if tc:
                if tc.name.startswith("subagent_"):
                    c.print(
                        f"[dim]⟂ spawned subagent[/dim] "
                        f"{tc.name[len('subagent_'):]}"
                    )
                c.print(f"[info]· running {tc.name}…[/info]")
        elif t == E.TOOL_RUN_COMPLETE:
            tc, res = d.get("tool_call"), d.get("result")
            if tc and res:
                if res.success:
                    c.print(f"[success]✔ {tc.name}[/success]")
                else:
                    c.print(f"[error]× {tc.name}: {res.error}[/error]")
        elif t == E.COMPACTED:
            c.print(f"[dim]⚙ {d.get('note','context compacted')}[/dim]")
        elif t == E.LOOP_DETECTED:
            c.print(f"[amber2]⚠ loop detected — {d.get('reason','')}[/amber2]")
        elif t == E.AGENT_ERROR:
            c.print(f"[error]Error: {d.get('error','')}[/error]")

    def handle_interrupt(self) -> None:
        """Reset live state after the user cancels an in-flight request."""
        self._stop_thinking()
        self._busy = False
        self._assistant = None
        self.clear_notice()

        # Freeze any still-running tool rows into a static 'interrupted' state
        # so their spinners stop animating.
        for call_id, idx in list(self._running.items()):
            tc = self._running_calls.get(call_id)
            if tc is not None and 0 <= idx < len(self._blocks):
                arg = self._primary_arg(getattr(tc, "arguments", None))
                self._blocks[idx] = self._tool_row(
                    tc.name, arg, Text("interrupted", style="amber2"),
                    bar_style="amber2",
                )
        self._running.clear()
        self._running_calls.clear()

        if self._is_tty:
            self._add(Text.assemble(("⊘ ", "amber2"), ("interrupted", "amber2")))
            self._refresh()
        else:
            self.console.print("[amber2]⊘ interrupted[/amber2]")

    # ── thinking indicator ──────────────────────────────────────────────────
    def _start_thinking(self) -> None:
        if not self._thinking:
            self._thinking = True
            self._thinking_since = time.monotonic()
            self._thinking_verb = random.choice(_THINK_VERBS)

    def _stop_thinking(self) -> None:
        self._thinking = False

    def _thinking_line(self) -> RenderableType:
        star = _STAR_FRAMES[(self._tick // 3) % len(_STAR_FRAMES)]
        elapsed = int(time.monotonic() - self._thinking_since)
        line = Text()
        line.append(f"{star} ", style="amber")
        line.append(f"{self._thinking_verb}… ", style="amber")
        line.append(f"({elapsed}s · ctrl+c to interrupt)", style="faint")
        return line

    def _render_blocks(self) -> list[RenderableType]:
        """Transcript blocks, plus the live thinking line while the model runs."""
        if self._thinking:
            return [*self._blocks, self._thinking_line()]
        return self._blocks

    # ── block helpers ───────────────────────────────────────────────────────
    def _add(self, block: RenderableType) -> int:
        self._blocks.append(block)
        return len(self._blocks) - 1

    def _append_assistant(self, content: str) -> None:
        if not content:
            return
        if self._assistant is None:
            self._assistant = Text(style="assistant")
            self._add(self._assistant)
        self._assistant.append(content)

    def _user_block(self, message: str) -> RenderableType:
        return Text.assemble(("> ", "amber bold"), (message, "user"))

    def _tool_row(
        self,
        name: str,
        arg: RenderableType | None,
        summary: RenderableType | None,
        *,
        bar_style: str,
    ) -> RenderableType:
        """A single compact tool line: ▌ Name  primary-arg … right-summary."""
        if name.startswith("subagent_"):
            label = "Agent"
        else:
            label = _TOOL_LABEL.get(name, name[:6].title())
        accent = _accent(name)
        grid = Table.grid(expand=True, padding=(0, 1))
        grid.add_column(width=1, no_wrap=True)  # status bar
        grid.add_column(width=6, no_wrap=True)  # tool label
        grid.add_column(ratio=1, no_wrap=True, overflow="ellipsis")  # primary arg
        grid.add_column(justify="right", no_wrap=True)  # summary
        grid.add_row(
            Text("▌", style=bar_style),
            Text(label, style=f"bold {accent}"),
            arg or Text(""),
            summary or Text(""),
        )
        return grid

    def _start_tool(self, tool_call) -> None:
        if tool_call is None:
            return
        self._assistant = None
        name = tool_call.name
        if name.startswith("subagent_"):
            self._add(self._subagent_marker(name[len("subagent_"):]))
        arg = self._primary_arg(getattr(tool_call, "arguments", None))
        spinner = Spinner("dots", text=Text(" running…", style="blue"), style="blue")
        row = self._tool_row(name, arg, spinner, bar_style="blue")
        idx = self._add(row)
        self._running[tool_call.call_id] = idx
        self._running_calls[tool_call.call_id] = tool_call

    def _finish_tool(self, tool_call, result) -> None:
        if tool_call is None or result is None:
            return
        name = tool_call.name
        ok = bool(result.success)
        arg = self._primary_arg(getattr(tool_call, "arguments", None))

        if name.startswith("subagent_"):
            self._finish_subagent(tool_call.call_id, arg, result)
            return

        diff = getattr(result, "diff", None)
        summary = self._result_summary(name, result, diff)
        row = self._tool_row(name, arg, summary, bar_style="green" if ok else "red")

        idx = self._running.pop(tool_call.call_id, None)
        self._running_calls.pop(tool_call.call_id, None)
        if idx is not None and 0 <= idx < len(self._blocks):
            self._blocks[idx] = row
        else:
            self._add(row)

        if diff is not None:
            self._add(self._diff_block(diff))
        elif name == "todos" and ok:
            self._add(self._todos_block(result.output))

    # ── subagent activity (expandable) ────────────────────────────────────
    def _finish_subagent(self, call_id: str, arg, result) -> None:
        meta = getattr(result, "metadata", {}) or {}
        self._subagent_data[call_id] = {
            "arg": arg,
            "ok": bool(result.success),
            "steps": meta.get("subagent_steps") or [],
            "final": meta.get("subagent_final") or "",
        }
        if call_id not in self._subagent_order:
            self._subagent_order.append(call_id)

        block = self._subagent_block(call_id)
        idx = self._running.pop(call_id, None)
        self._running_calls.pop(call_id, None)
        if idx is not None and 0 <= idx < len(self._blocks):
            self._blocks[idx] = block
        else:
            idx = self._add(block)
        self._subagents[call_id] = idx

    def _subagent_block(self, call_id: str) -> RenderableType:
        data = self._subagent_data.get(call_id, {})
        steps = data.get("steps", [])
        n = len(steps)
        expanded = call_id in self._expanded

        summary = Text()
        summary.append(f"{n} step{'' if n == 1 else 's'}", style="dim")
        summary.append("  ")
        summary.append("▾ " if expanded else "▸ ", style="amber2")
        summary.append(f"^o {'collapse' if expanded else 'expand'}", style="amber2")

        row = self._tool_row(
            "subagent_", data.get("arg"), summary,
            bar_style="green" if data.get("ok", True) else "red",
        )
        if not expanded:
            return row
        return Group(row, self._subagent_nested(call_id))

    def _subagent_nested(self, call_id: str) -> RenderableType:
        data = self._subagent_data.get(call_id, {})
        steps = data.get("steps", [])
        text = Text()
        if not steps:
            text.append("│ ", style="border2")
            text.append("(no tool activity)\n", style="dim")
        for s in steps:
            nm = s.get("name", "") or ""
            label = _TOOL_LABEL.get(nm, nm[:6].title() if nm else "?")
            text.append("│ ", style="border2")
            text.append(f"{label:<6} ", style="dim")
            arg = s.get("arg", "")
            if arg:
                text.append(_shorten(arg, 40), style="faint")
                text.append("  ")
            summ = s.get("summary", "")
            if summ:
                text.append(summ, style="dim")
            text.append("\n")
        final = data.get("final", "")
        if final:
            text.append("│ ", style="border2")
            text.append("→ ", style="faint")
            text.append(_shorten(" ".join(final.split()), 100) + "\n", style="dim")
        return Padding(text, (0, 0, 0, 4))

    def _toggle_subagent(self, call_id: str) -> None:
        """Expand/collapse a specific subagent's activity block."""
        if call_id not in self._subagents:
            return
        if call_id in self._expanded:
            self._expanded.discard(call_id)
        else:
            self._expanded.add(call_id)
        idx = self._subagents.get(call_id)
        if idx is not None and 0 <= idx < len(self._blocks):
            self._blocks[idx] = self._subagent_block(call_id)
        self._refresh()

    def _toggle_last_subagent(self) -> None:
        """Expand/collapse the most recent subagent's activity block (^o)."""
        if self._subagent_order:
            self._toggle_subagent(self._subagent_order[-1])

    # ── content formatting ────────────────────────────────────────────────
    def _primary_arg(self, arguments) -> Text | None:
        """The single most meaningful argument to show on a tool row."""
        if not isinstance(arguments, dict) or not arguments:
            return None
        for key in (
            "path", "file_path", "command", "query",
            "pattern", "url", "goal", "name", "key", "action",
        ):
            if arguments.get(key):
                val = str(arguments[key])
                break
        else:
            val = str(next(iter(arguments.values())))
        return Text(" ".join(val.split()), style="dim")

    def _diff_counts(self, file_diff) -> tuple[int, int]:
        adds = dels = 0
        for line in file_diff.to_diff().splitlines():
            if line.startswith("+") and not line.startswith("+++"):
                adds += 1
            elif line.startswith("-") and not line.startswith("---"):
                dels += 1
        return adds, dels

    def _result_summary(self, name: str, result, diff=None) -> Text | None:
        if not result.success:
            msg = (str(result.error or "failed").splitlines() or ["failed"])[0]
            return Text(msg[:40] + ("…" if len(msg) > 40 else ""), style="red")
        if diff is not None:
            adds, dels = self._diff_counts(diff)
            t = Text()
            t.append(f"+{adds}", style="green")
            t.append(" ")
            t.append(f"-{dels}", style="red")
            return t
        if result.exit_code is not None:
            style = "green" if result.exit_code == 0 else "red"
            return Text(f"exit {result.exit_code}", style=style)
        meta = getattr(result, "metadata", {}) or {}
        for key in ("lines", "entries", "matches", "results", "count", "replaced_count"):
            if key in meta:
                return Text(f"{meta[key]} {key}", style="dim")
        first = (result.output or "").strip().splitlines()
        if first:
            line = first[0]
            return Text(line[:48] + ("…" if len(line) > 48 else ""), style="dim")
        return Text("done", style="dim")

    def _diff_block(self, file_diff) -> RenderableType:
        text = Text()
        for line in file_diff.to_diff().splitlines():
            if line.startswith("+++") or line.startswith("---"):
                continue  # drop file headers — the tool row already names the file
            if line.startswith("@@"):
                style = "faint"
            elif line.startswith("+"):
                style = "green"
            elif line.startswith("-"):
                style = "red"
            else:
                style = "dim"
            text.append("│ ", style="border2")
            text.append(line.rstrip("\n") + "\n", style=style)
        if not len(text):
            return Text("")
        return Padding(text, (0, 0, 0, 4))

    def _todos_block(self, output: str) -> RenderableType:
        text = Text()
        for ln in (output or "").splitlines():
            stripped = ln.strip()
            if not stripped or stripped.lower().startswith("todos"):
                continue
            content = stripped
            if stripped.startswith("[") and "]" in stripped:
                content = stripped.split("]", 1)[1].strip()
            text.append("○ ", style="faint")
            text.append(content + "\n", style="ink")
        if not len(text):
            text = Text("(no todos)\n", style="dim")
        return Padding(text, (0, 0, 0, 4))

    def _error_block(self, error: str, details: dict | None) -> RenderableType:
        text = Text()
        lines = str(error).splitlines() or [str(error)]
        for line in lines:
            text.append("│ ", style="red")
            text.append(line + "\n", style="error")
        if details:
            text.append("│ ", style="red")
            text.append(str(details), style="dim")
        return Padding(text, (0, 0, 0, 2))

    def _update_ctx(self, usage: dict | None) -> None:
        if isinstance(usage, dict):
            total = usage.get("total_tokens")
            if total is None:
                total = (usage.get("prompt_tokens") or 0) + (
                    usage.get("completion_tokens") or 0
                )
            if total:
                self._ctx_used = total

    # ── chrome (header / footer) ──────────────────────────────────────────
    def _short_cwd(self) -> str:
        import os

        p = self._cwd or ""
        if not p:
            return ""
        home = os.path.expanduser("~")
        if home and p.lower().startswith(home.lower()):
            p = "~" + p[len(home):]
        return p.replace("\\", "/")

    def _ctx_label(self) -> str:
        def k(n: int) -> str:
            return f"{n // 1000}k" if n >= 1000 else str(n)

        if self._ctx_total:
            return f"{k(self._ctx_used)}/{k(self._ctx_total)}"
        return k(self._ctx_used)

    def _header(self) -> RenderableType:
        left = Text()
        left.append("◆ ", style="amber")
        left.append("OpenDev", style="bold ink")
        if self._model:
            left.append("  ·  ", style="faint")
            left.append(self._model, style="dim")
        cwd = self._short_cwd()
        if cwd:
            left.append("  ·  ", style="faint")
            left.append(cwd, style="faint")
        if self._mcp_total:
            ok = self._mcp_connected == self._mcp_total
            dot = "green" if ok else ("amber2" if self._mcp_connected else "red")
            left.append("  ·  ", style="faint")
            left.append("● ", style=dot)
            left.append(f"mcp {self._mcp_connected}/{self._mcp_total}", style="dim")

        right = Text()
        if self._ctx_total:
            pct = min(1.0, self._ctx_used / self._ctx_total)
            filled = int(pct * 12)
            right.append("ctx ", style="faint")
            right.append("█" * filled, style="amber")
            right.append("░" * (12 - filled), style="border2")
            right.append(f" ~{int(pct * 100)}%", style="dim")

        grid = Table.grid(expand=True)
        grid.add_column(justify="left", ratio=1)
        grid.add_column(justify="right")
        grid.add_row(left, right)
        return Group(grid, Rule(style="border", characters="─"))

    def _footer(self) -> RenderableType:
        prompt = Text()
        prompt.append("> ", style="amber bold")
        cursor = (self._tick // 8) % 2 == 0
        if self._input_buffer:
            # Whatever the user is typing — shown even while the agent works.
            prompt.append(self._input_buffer, style="ink")
            if cursor:
                prompt.append("▌", style="amber")
        elif self._busy:
            prompt.append("working… ", style="dim")
            prompt.append("· type to queue a message", style="faint")
        else:
            prompt.append("type a message, or / for commands", style="faint")
        editor = Panel(
            prompt,
            box=box.ROUNDED,
            border_style="border2",
            style=f"on {PALETTE['raised']}",
            padding=(0, 1),
        )

        left = Text()
        for h in SLASH_HINTS:
            left.append(h + "  ", style="dim")

        right = Text()
        if self._notice:
            right.append(self._notice, style="amber2")
        elif self._scroll_offset > 0:
            right.append("↑ scrolled · PgDn/↓ latest", style="amber2")
        else:
            if self._model:
                right.append(self._model, style="dim")
                right.append(" · ", style="faint")
            right.append(self._ctx_label(), style="dim")
            right.append(" · ", style="faint")
            right.append("^c", style="amber")
            right.append(" ^c quit", style="faint")

        status = Table.grid(expand=True)
        status.add_column(justify="left", ratio=1)
        status.add_column(justify="right")
        status.add_row(left, right)
        return Group(editor, status)

    def _compose(self) -> RenderableType:
        self._tick += 1
        layout = Layout()
        layout.split_column(
            Layout(self._header(), name="header", size=2),
            Layout(name="body", ratio=1),
            Layout(self._footer(), name="footer", size=4),
        )
        layout["body"].update(self._scroll)
        return layout

    # ── styled placeholders for not-yet-wired features ──────────────────────
    def show_approval(self, path: str, diff_lines: list[str] | None = None) -> None:
        body = Text()
        body.append("Allow edit to ", style="ink")
        body.append(path, style="amber")
        body.append("?\n\n")
        for ln in diff_lines or []:
            style = "green" if ln.startswith("+") else "red" if ln.startswith("-") else "dim"
            body.append(ln + "\n", style=style)
        body.append("\n")
        body.append("a", style="bold amber2")
        body.append(" allow once    ", style="amber2")
        body.append("A", style="bold dim")
        body.append(" always    ", style="dim")
        body.append("d", style="bold red")
        body.append(" deny", style="red")
        self._add(
            Panel(
                body,
                box=box.ROUNDED,
                border_style="amber2",
                style=f"on {PALETTE['card']}",
                title=Text("✎ edit · AWAITING APPROVAL", style="amber2"),
                title_align="left",
                padding=(1, 1),
            )
        )
        self._refresh()

    def show_mcp_badge(self, connected: int, total: int) -> None:
        """One-line transcript note of MCP connectivity at startup."""
        if not total:
            return
        ok = connected == total
        dot = "green" if ok else ("amber2" if connected else "red")
        self._add(
            Text.assemble(
                ("● ", dot),
                (f"mcp · {connected}/{total} server(s) connected", "dim"),
            )
        )
        self._refresh()

    def show_mcp_servers(self, servers: list[dict[str, Any]]) -> None:
        """Render the /mcp panel: one row per server with status + tool count."""
        if not servers:
            body: RenderableType = Text(
                "No MCP servers configured. Add [mcp_servers.<name>] to "
                ".opendev/config.toml.",
                style="dim",
            )
        else:
            body = Text()
            for i, s in enumerate(servers):
                status = str(s.get("status", "unknown"))
                ok = status == "connected"
                dot = "green" if ok else "red"
                body.append("● ", style=dot)
                body.append(str(s.get("name", "")), style="ink")
                body.append(f"  {status}", style="green" if ok else "red")
                body.append(f"  ·  {s.get('tools', 0)} tools", style="faint")
                if i < len(servers) - 1:
                    body.append("\n")
        panel = Panel(
            body,
            box=box.ROUNDED,
            border_style="border2",
            style=f"on {PALETTE['card']}",
            title=Text("mcp servers", style="cyan"),
            title_align="left",
            padding=(1, 1),
        )
        if self._is_tty:
            self._add(panel)
            self._refresh()
        else:
            self.console.print(panel)

    def _emit_panel(self, body: RenderableType, title: str) -> None:
        panel = Panel(
            body,
            box=box.ROUNDED,
            border_style="border2",
            style=f"on {PALETTE['card']}",
            title=Text(title, style="cyan"),
            title_align="left",
            padding=(1, 1),
        )
        if self._is_tty:
            self._add(panel)
            self._refresh()
        else:
            self.console.print(panel)

    # Only advertise commands that are actually wired.
    _COMMANDS = [
        ("/help", "show this help"),
        ("/tools", "list available tools"),
        ("/mcp", "show MCP server status"),
        ("/clear", "clear the conversation"),
        ("/compact", "summarize & shrink the context now"),
        ("/context", "show message count in context"),
        ("/stats", "show token usage & turns"),
        ("/model <name>", "switch the model"),
        ("/approval <mode>", "on-request | auto | auto-edit | never | yolo"),
        ("/config", "show current config"),
        ("/save", "save the current session"),
        ("/sessions", "list saved sessions"),
        ("/resume <id>", "resume a saved session"),
        ("/checkpoint [name]", "snapshot the conversation"),
        ("/checkpoints", "list checkpoints"),
        ("/restore <id>", "restore a checkpoint (conversation only)"),
        ("/exit", "quit"),
    ]

    def show_help(self) -> None:
        body = Text()
        for i, (cmd, desc) in enumerate(self._COMMANDS):
            body.append(cmd, style="amber")
            body.append(" " * max(2, 18 - len(cmd)), style="")
            body.append(desc, style="dim")
            if i < len(self._COMMANDS) - 1:
                body.append("\n")
        self._emit_panel(body, "commands")

    def show_tools(self, tools: list) -> None:
        if not tools:
            self._emit_panel(Text("No tools registered.", style="dim"), "tools")
            return
        body = Text()
        ordered = sorted(tools, key=lambda t: t.name)
        for i, tool in enumerate(ordered):
            desc = (getattr(tool, "description", "") or "").split("\n")[0][:70]
            body.append("• ", style="faint")
            body.append(tool.name, style="ink")
            body.append(f"  {desc}", style="dim")
            if i < len(ordered) - 1:
                body.append("\n")
        self._emit_panel(body, f"tools · {len(tools)}")

    def show_saved(self, items: list, title: str) -> None:
        if not items:
            self._emit_panel(Text(f"No {title}.", style="dim"), title)
            return
        body = Text()
        for i, it in enumerate(items):
            body.append("• ", style="faint")
            body.append(str(it.get("id", "")), style="ink")
            body.append(
                f"  turns {it.get('turn_count', 0)} · {it.get('updated_at', '')}",
                style="dim",
            )
            if i < len(items) - 1:
                body.append("\n")
        self._emit_panel(body, title)

    def show_stats(self, turns: int, usage) -> None:
        body = Text()
        body.append(f"turns: {turns}\n", style="dim")
        if usage is not None:
            body.append(
                f"tokens: {getattr(usage, 'total_tokens', 0)} "
                f"(prompt {getattr(usage, 'prompt_tokens', 0)}, "
                f"completion {getattr(usage, 'completion_tokens', 0)})",
                style="dim",
            )
        else:
            body.append("tokens: n/a", style="faint")
        self._emit_panel(body, "session stats")

    def _subagent_marker(self, display_name: str) -> Text:
        return Text.assemble(
            ("⟂ ", "amber"),
            ("spawned subagent ", "dim"),
            (display_name, "amber"),
            ("  · isolated context", "faint"),
        )

    def show_subagent(self, name: str) -> None:
        self._add(self._subagent_marker(name))
        self._refresh()

    def show_queued(self, message: str) -> None:
        """Note a message the user submitted while the agent was still working."""
        line = Text.assemble(
            ("⋯ ", "amber2"),
            ("queued", "amber2"),
            ("  ", ""),
            (_shorten(" ".join(message.split()), 80), "dim"),
        )
        if self._is_tty:
            self._add(line)
            self._refresh()
        else:
            self.console.print(line)

    def show_compaction(self, note: str) -> None:
        self._add(Text.assemble(("⚙ ", "faint"), (note, "faint")))
        self._refresh()

    def show_loop(self, message: str) -> None:
        self._add(
            Panel(
                Text.assemble(("⚠ ", "amber2"), (message, "amber2")),
                box=box.ROUNDED,
                border_style="amber2",
                style=f"on {PALETTE['card']}",
                padding=(0, 1),
            )
        )
        self._refresh()

    # ── legacy streaming API (kept for compatibility) ──────────────────────
    def begin_assistant(self) -> None:
        if not self._is_tty:
            self.console.print()

    def end_assistant(self) -> None:
        if not self._is_tty:
            self.console.print()

    def stream_assistant_delta(self, content: str) -> None:
        if not self._is_tty:
            self.console.print(content, end="", markup=False)
        else:
            self._append_assistant(content)
            self._refresh()
